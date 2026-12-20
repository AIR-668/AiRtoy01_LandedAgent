"""OpenAI wrapper with structured output, a local usage ledger and a hard daily budget.

* No key (and no injected client) → :class:`~landed_agent.errors.LLMUnavailableError`; callers
  fall back to the Claude backend.
* Before each attempt (retries included) the worst-case cost is reserved in the ledger inside one
  ``BEGIN IMMEDIATE`` transaction; if ``spent_today (incl. reservations) + estimate`` would
  exceed ``LLM_DAILY_BUDGET_USD`` a :class:`~landed_agent.errors.BudgetExceededError` is
  raised and **that request is not sent**. Safe across threads and processes.
* After each attempt the reservation is settled: actual usage on success; on failure ``ok=0``
  at the estimate (possibly billed) or at $0 (a rejected 4xx request).
* Prompts, responses and keys are never logged.

CLI: ``landed llm usage [--day YYYY-MM-DD]`` and ``landed llm budget``.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any, Generic, TypeVar

import typer
from pydantic import BaseModel, ValidationError
from rich.table import Table
from rich.text import Text
from tenacity import (
    RetryCallState,
    Retrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)
from tenacity.wait import wait_base

from landed_agent import db, ui
from landed_agent.config import Settings, get_settings, today
from landed_agent.errors import (
    BudgetExceededError,
    ExternalServiceError,
    LandedError,
    LLMUnavailableError,
)

__all__ = [
    "DEFAULT_EMBEDDING_MODEL",
    "OK_PENDING",
    "PRICES_PER_1M",
    "UNKNOWN_MODEL_PRICE",
    "LLMClient",
    "LLMResult",
    "UsageLedger",
    "estimate_cost",
    "llm_app",
    "price_for",
]

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

#: USD per 1M tokens (input, output). Verified on the OpenAI pricing page, 2026-12-19.
PRICES_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-6-luna": (0.10, 0.50),
    "gpt-6-sol": (2.00, 10.00),
    "gpt-6-astra": (10.00, 50.00),
    "gpt-5.4-mini": (0.75, 4.50),
    "gpt-5.4-nano": (0.20, 1.25),
    "text-embedding-3-small": (0.02, 0.0),
    "text-embedding-3-large": (0.13, 0.0),
}
#: Conservative price used for models missing from :data:`PRICES_PER_1M`.
UNKNOWN_MODEL_PRICE: tuple[float, float] = (10.00, 50.00)
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"

#: Rough characters-per-token ratio used for the pre-call upper bound.
CHARS_PER_TOKEN = 3
RETRY_ATTEMPTS = 3
REQUEST_TIMEOUT_S = 30.0
_RETRY_WAIT: wait_base = wait_exponential(multiplier=1, min=1, max=20)
_RETRYABLE_NAMES = frozenset({"RateLimitError", "APITimeoutError", "APIConnectionError"})
_TRUNCATION_NAMES = frozenset(
    {"ValidationError", "LengthFinishReasonError", "ContentFilterFinishReasonError"}
)
_TOKENS_PER_MILLION = 1_000_000
_ASCII_MAX = 127
_SCHEMA_FALLBACK_TOKENS = 1000
_HTTP_CLIENT_ERROR = 400
_HTTP_SERVER_ERROR = 500
#: ``llm_usage.ok`` of a reservation whose call is still in flight.
OK_PENDING = -1


# ── pricing ─────────────────────────────────────────────────────────────────────────────────


def price_for(model: str) -> tuple[float, float]:
    """Return ``(input, output)`` USD per 1M tokens for ``model``.

    Exact names match first, then the longest known prefix (e.g. dated snapshots such as
    ``gpt-6-luna-2026-11-01``). Unknown models get :data:`UNKNOWN_MODEL_PRICE` and a warning.
    """
    if model in PRICES_PER_1M:
        return PRICES_PER_1M[model]
    matches = [name for name in PRICES_PER_1M if model.startswith(name)]
    if matches:
        return PRICES_PER_1M[max(matches, key=len)]
    logger.warning(
        "No price known for model %r; budgeting with the conservative default "
        "$%.2f / $%.2f per 1M tokens.",
        model,
        *UNKNOWN_MODEL_PRICE,
    )
    return UNKNOWN_MODEL_PRICE


def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """USD cost of ``prompt_tokens`` input and ``completion_tokens`` output tokens on ``model``."""
    price_in, price_out = price_for(model)
    cost = (prompt_tokens * price_in + completion_tokens * price_out) / _TOKENS_PER_MILLION
    return round(cost, 8)


def _estimate_tokens(text: str) -> int:
    """Worst-case token count: ASCII at ~3 chars/token, every non-ASCII char (CJK…) = 1 token."""
    non_ascii = sum(1 for ch in text if ord(ch) > _ASCII_MAX)
    ascii_chars = len(text) - non_ascii
    return max(1, -(-ascii_chars // CHARS_PER_TOKEN) + non_ascii)


def _schema_tokens(schema: type[BaseModel]) -> int:
    """Tokens of the JSON schema that ``text_format`` sends along with the prompt."""
    try:
        text = json.dumps(schema.model_json_schema(), ensure_ascii=False)
    except Exception:  # a schema pydantic cannot export: assume a large one
        return _SCHEMA_FALLBACK_TOKENS
    return _estimate_tokens(text)


def _budget_error(
    *, spent: float, budget: float, estimate: float, model: str, purpose: str, day: date
) -> BudgetExceededError:
    return BudgetExceededError(
        f"今天已花费 {ui.usd(spent)}，每日上限 {ui.usd(budget)}；这次「{purpose}」调用"
        f"（`{model}`）最多可能花费 {ui.usd(estimate)}，请求没有发送。",
        why="预算护栏会在每次调用（包括重试）之前估算最坏情况的花费，防止意外扣费。",
        fix="· 明天（本地时间 00:00）自动恢复；或\n"
        "· 在 `.env` 中调高 LLM_DAILY_BUDGET_USD 后重跑；\n"
        "· 另外建议在 OpenAI 控制台设置用量上限。",
        details={
            "day": day.isoformat(),
            "spent_usd": spent,
            "budget_usd": budget,
            "estimate_usd": estimate,
            "model": model,
            "purpose": purpose,
        },
    )


# ── usage ledger ────────────────────────────────────────────────────────────────────────────


class LLMResult(BaseModel, Generic[T]):
    """A parsed structured response plus its token usage and cost."""

    data: T
    model: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float


def _empty_totals() -> dict[str, Any]:
    return {
        "calls": 0,
        "failed_calls": 0,
        "pending_calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cost_usd": 0.0,
    }


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class UsageLedger:
    """SQLite-backed record of every LLM call (table ``llm_usage``, see :mod:`landed_agent.db`).

    ``ok`` is 1 (success), 0 (failed) or :data:`OK_PENDING` (-1: a call in flight, costed at
    its worst-case estimate). :meth:`reserve` checks the budget and inserts the pending row in
    one ``BEGIN IMMEDIATE`` transaction, so concurrent threads *and* processes can never
    overspend; :meth:`settle` then writes the actual usage. A crashed process leaves its pending
    row at the estimate, which keeps the budget conservative.

    The database is created lazily on the first write; reading a ledger that does not exist yet
    returns zeros without touching the disk.
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path).expanduser()
        self._migrated = False

    def _connect(self) -> sqlite3.Connection:
        conn = db.connect(self.db_path)
        if not self._migrated:
            db.migrate(conn)
            self._migrated = True
        return conn

    def record(
        self,
        *,
        model: str,
        purpose: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        ok: bool = True,
        day: date | None = None,
    ) -> None:
        """Append one settled usage row. ``day`` defaults to :func:`landed_agent.config.today`."""
        day = day or today()
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO llm_usage (ts, day, model, purpose, prompt_tokens, "
                "completion_tokens, cost_usd, ok) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    _now(),
                    day.isoformat(),
                    model,
                    purpose,
                    int(prompt_tokens),
                    int(completion_tokens),
                    float(cost_usd),
                    int(ok),
                ),
            )

    def reserve(
        self,
        *,
        model: str,
        purpose: str,
        estimate_usd: float,
        budget_usd: float,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        day: date | None = None,
    ) -> int:
        """Atomically check the budget and insert a pending row costed at ``estimate_usd``.

        Returns the row id to pass to :meth:`settle`.

        Raises:
            BudgetExceededError: ``spent (incl. pending) + estimate_usd > budget_usd``; nothing
                is written.
        """
        day = day or today()
        with closing(self._connect()) as conn:
            conn.isolation_level = None  # explicit BEGIN IMMEDIATE: one writer at a time
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage WHERE day = ?",
                    (day.isoformat(),),
                ).fetchone()
                spent = round(float(row[0]), 8)
                if round(spent + estimate_usd, 8) > round(budget_usd, 8):
                    raise _budget_error(
                        spent=spent,
                        budget=budget_usd,
                        estimate=estimate_usd,
                        model=model,
                        purpose=purpose,
                        day=day,
                    )
                cursor = conn.execute(
                    "INSERT INTO llm_usage (ts, day, model, purpose, prompt_tokens, "
                    "completion_tokens, cost_usd, ok) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _now(),
                        day.isoformat(),
                        model,
                        purpose,
                        int(prompt_tokens),
                        int(completion_tokens),
                        float(estimate_usd),
                        OK_PENDING,
                    ),
                )
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
        return int(cursor.lastrowid or 0)

    def settle(
        self,
        row_id: int,
        *,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        ok: bool,
    ) -> None:
        """Replace a reservation's estimate with the actual usage (may be called again)."""
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "UPDATE llm_usage SET ts = ?, prompt_tokens = ?, completion_tokens = ?, "
                "cost_usd = ?, ok = ? WHERE id = ?",
                (
                    _now(),
                    int(prompt_tokens),
                    int(completion_tokens),
                    float(cost_usd),
                    int(ok),
                    int(row_id),
                ),
            )

    def _rows(self, day: date) -> list[sqlite3.Row]:
        if not self.db_path.exists():
            return []
        with closing(self._connect()) as conn:
            return list(
                conn.execute(
                    "SELECT model, purpose, prompt_tokens, completion_tokens, cost_usd, ok "
                    "FROM llm_usage WHERE day = ? ORDER BY id",
                    (day.isoformat(),),
                )
            )

    def spent_on(self, day: date) -> float:
        """Total USD recorded for ``day`` (pending reservations count at their estimate)."""
        return round(float(sum(float(row["cost_usd"]) for row in self._rows(day))), 8)

    def summary(self, day: date) -> dict[str, Any]:
        """Totals for ``day`` overall, per purpose and per model.

        Returns ``{"day", "calls", "failed_calls", "pending_calls", "prompt_tokens",
        "completion_tokens", "cost_usd", "by_purpose": {purpose: totals},
        "by_model": {model: totals}}``. Every attempt (retries included) is one call.
        """
        total = _empty_totals()
        by_purpose: dict[str, dict[str, Any]] = {}
        by_model: dict[str, dict[str, Any]] = {}
        for row in self._rows(day):
            for bucket in (
                total,
                by_purpose.setdefault(row["purpose"], _empty_totals()),
                by_model.setdefault(row["model"], _empty_totals()),
            ):
                bucket["calls"] += 1
                bucket["failed_calls"] += 1 if row["ok"] == 0 else 0
                bucket["pending_calls"] += 1 if row["ok"] == OK_PENDING else 0
                bucket["prompt_tokens"] += int(row["prompt_tokens"])
                bucket["completion_tokens"] += int(row["completion_tokens"])
                bucket["cost_usd"] = round(bucket["cost_usd"] + float(row["cost_usd"]), 8)
        return {"day": day.isoformat(), **total, "by_purpose": by_purpose, "by_model": by_model}


# ── client ──────────────────────────────────────────────────────────────────────────────────


def _class_names(exc: BaseException) -> set[str]:
    return {cls.__name__ for cls in type(exc).__mro__}


def _is_retryable(exc: BaseException) -> bool:
    """Retry only rate limits, timeouts and connection errors (matched by class name so the
    package works without the ``openai`` extra and tests can use fake exception classes)."""
    return bool(_class_names(exc) & _RETRYABLE_NAMES) or isinstance(
        exc, TimeoutError | ConnectionError
    )


def _is_unbilled(exc: BaseException) -> bool:
    """True only for errors OpenAI does not bill: a 4xx ``APIStatusError`` (rejected request).

    Everything else (timeouts, dropped connections, 5xx, a ``ValidationError`` raised while
    parsing a truncated answer) may have consumed tokens and is booked at the estimate.
    """
    status = getattr(exc, "status_code", None)
    return (
        "APIStatusError" in _class_names(exc)
        and isinstance(status, int)
        and _HTTP_CLIENT_ERROR <= status < _HTTP_SERVER_ERROR
    )


def _log_retry(state: RetryCallState) -> None:
    exc = state.outcome.exception() if state.outcome else None
    logger.warning(
        "OpenAI call failed (%s); retrying (attempt %d of %d).",
        type(exc).__name__ if exc else "unknown error",
        state.attempt_number + 1,
        RETRY_ATTEMPTS,
    )


def _service_error(exc: BaseException, *, model: str) -> ExternalServiceError:
    name = type(exc).__name__
    if name in {"AuthenticationError", "PermissionDeniedError"}:
        why = "OpenAI 拒绝了这个 API Key，或者它没有权限使用这个模型。"
        fix = "检查 `.env` 中的 OPENAI_API_KEY 是否有效、是否已被撤销。"
    elif name in _RETRYABLE_NAMES or isinstance(exc, TimeoutError | ConnectionError):
        why = f"重试 {RETRY_ATTEMPTS} 次后仍然超时、连接失败或触发了速率限制。"
        fix = "检查网络连接和 OpenAI 的速率限制，稍后重试。"
    elif name in {"NotFoundError", "BadRequestError"}:
        why = f"OpenAI 不接受这个请求，常见原因是模型名 `{model}` 不存在。"
        fix = "检查 `.env` 中的模型名（OPENAI_MODEL_CHEAP / OPENAI_EMBEDDING_MODEL）是否正确。"
    elif name in _TRUNCATION_NAMES:
        why = "模型的回复不完整或不是合法的 JSON，常见原因是被 `max_output_tokens` 截断。"
        fix = "调大 `max_output_tokens` 后重试，或换用更强的模型。"
    else:
        why = f"模型 `{model}` 没有返回可用的结果。"
        fix = "稍后重试；加 `--verbose` 重跑可以看到详细信息。"
    return ExternalServiceError(
        f"OpenAI 请求失败（{name}），这次调用没有产生结果；可能产生的花费已按预估记账。",
        why=why,
        fix=fix,
        details={"exception": name, "model": model},
        title="OpenAI 请求失败",
    )


class LLMClient:
    """Budget-guarded OpenAI client.

    Every attempt (retries included) first reserves its worst-case cost in the ledger
    (:meth:`UsageLedger.reserve`), so the daily budget holds across retries, threads and
    processes; the reservation is then settled with the actual usage.

    Args:
        settings: Runtime settings (key, models, daily budget, time zone).
        ledger: Usage ledger; defaults to one at ``settings.db_path``.
        client: An injected OpenAI-compatible client (tests pass fakes). When omitted, an
            ``openai.OpenAI`` client is created lazily on first use.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        ledger: UsageLedger | None = None,
        client: Any = None,
    ) -> None:
        self.settings = settings
        self.ledger = ledger or UsageLedger(settings.db_path)
        self._client = client

    @property
    def available(self) -> bool:
        """True when an OpenAI key is configured or a client was injected."""
        return self._client is not None or self.settings.openai_api_key is not None

    # internal helpers --------------------------------------------------------------------

    @staticmethod
    def _unavailable() -> LLMUnavailableError:
        return LLMUnavailableError(
            "没有配置 OpenAI API Key。",
            why="OPENAI_API_KEY 为空，无法使用 OpenAI 后端。",
            fix="在 `.env` 中填写 OPENAI_API_KEY，或改用 `--backend claude`。",
        )

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        key = self.settings.openai_api_key
        if key is None:
            raise self._unavailable()
        try:
            import openai  # noqa: PLC0415 - optional `llm` extra, imported on first use
        except ImportError as exc:  # pragma: no cover - the dev environment has the extra
            raise LLMUnavailableError(
                "没有安装 OpenAI SDK。",
                why="缺少可选依赖 `llm`（`openai` 包）。",
                fix="运行 `uv sync --extra llm`（或 `uv sync --all-extras`），"
                "或改用 `--backend claude`。",
            ) from exc
        self._client = openai.OpenAI(
            api_key=key.get_secret_value(), timeout=REQUEST_TIMEOUT_S, max_retries=0
        )
        return self._client

    def _run(
        self,
        fn: Callable[[], Any],
        *,
        model: str,
        purpose: str,
        estimate: float,
        est_prompt: int,
        est_completion: int,
    ) -> tuple[int, Any]:
        """Run ``fn`` with retries; reserve before and settle failures after every attempt.

        Returns ``(reservation row id, response)``; the caller settles the successful row.
        """
        day = today(self.settings)
        budget = self.settings.llm_daily_budget_usd

        def attempt() -> tuple[int, Any]:
            row_id = self.ledger.reserve(
                model=model,
                purpose=purpose,
                estimate_usd=estimate,
                budget_usd=budget,
                prompt_tokens=est_prompt,
                completion_tokens=est_completion,
                day=day,
            )
            try:
                return row_id, fn()
            except Exception as exc:
                billed = not _is_unbilled(exc)
                self.ledger.settle(
                    row_id,
                    prompt_tokens=est_prompt if billed else 0,
                    completion_tokens=est_completion if billed else 0,
                    cost_usd=estimate if billed else 0.0,
                    ok=False,
                )
                raise

        retrying = Retrying(
            stop=stop_after_attempt(RETRY_ATTEMPTS),
            wait=_RETRY_WAIT,
            retry=retry_if_exception(_is_retryable),
            before_sleep=_log_retry,
            reraise=True,
        )
        try:
            result: tuple[int, Any] = retrying(attempt)
        except LandedError:
            raise
        except Exception as exc:
            raise _service_error(exc, model=model) from exc
        return result

    # public API --------------------------------------------------------------------------

    def complete_json(
        self,
        *,
        system: str,
        user: str,
        schema: type[T],
        purpose: str,
        model: str | None = None,
        max_output_tokens: int = 1200,
    ) -> LLMResult[T]:
        """Ask the model for a JSON answer parsed into ``schema`` (OpenAI Responses API).

        Raises:
            LLMUnavailableError: no key / SDK.
            BudgetExceededError: the worst-case cost of the next attempt would exceed today's
                budget (that attempt is not sent).
            ExternalServiceError: the request failed after retries, or the answer was missing
                or did not match ``schema``. The usage is booked in every case.
        """
        if not self.available:
            raise self._unavailable()
        model = model or self.settings.openai_model_cheap
        est_prompt = _estimate_tokens(system) + _estimate_tokens(user) + _schema_tokens(schema)
        estimate = estimate_cost(model, est_prompt, max_output_tokens)
        client = self._get_client()
        row_id, resp = self._run(
            lambda: client.responses.parse(
                model=model,
                instructions=system,
                input=user,
                text_format=schema,
                max_output_tokens=max_output_tokens,
            ),
            model=model,
            purpose=purpose,
            estimate=estimate,
            est_prompt=est_prompt,
            est_completion=max_output_tokens,
        )

        usage = getattr(resp, "usage", None)
        if usage is not None:
            prompt_tokens = int(getattr(usage, "input_tokens", 0) or 0)
            completion_tokens = int(getattr(usage, "output_tokens", 0) or 0)
        else:  # no usage reported: book the worst case so the budget stays honest
            logger.warning("OpenAI response has no usage data; recording the estimated cost.")
            prompt_tokens, completion_tokens = est_prompt, max_output_tokens
        cost = estimate_cost(model, prompt_tokens, completion_tokens)
        parsed = getattr(resp, "output_parsed", None)

        def settle(ok: bool) -> None:
            self.ledger.settle(
                row_id,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost,
                ok=ok,
            )

        settle(parsed is not None)  # book the usage before anything else can fail
        if parsed is None:
            raise ExternalServiceError(
                "模型没有返回结构化结果，这次调用的花费已记账。",
                why="回复为空、被拒绝，或者在 JSON 写完之前被截断。",
                fix="重试一次；如果反复出现，调大 `max_output_tokens` 或换用更强的模型。",
                details={"model": model, "purpose": purpose},
                title="模型没有给出可用的结果",
            )
        try:
            data = parsed if isinstance(parsed, schema) else schema.model_validate(parsed)
        except ValidationError as exc:
            settle(False)
            raise ExternalServiceError(
                "模型返回的结果不符合预期的结构，这次调用的花费已记账。",
                why=f"返回的 JSON 有 {exc.error_count()} 处缺少字段或类型不对。",
                fix="重试一次；如果反复出现，把 `.env` 里的 OPENAI_MODEL_CHEAP 改成更强的模型。",
                details={"model": model, "purpose": purpose, "errors": exc.error_count()},
                title="模型没有给出可用的结果",
            ) from exc
        logger.info(
            "LLM %s on %s: %d in / %d out tokens, $%.6f",
            purpose,
            model,
            prompt_tokens,
            completion_tokens,
            cost,
        )
        return LLMResult(
            data=data,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost,
        )

    def embed(
        self, texts: list[str], *, purpose: str, model: str | None = None
    ) -> list[list[float]]:
        """Return one embedding vector per text (same order).

        Raises the same errors as :meth:`complete_json`.
        """
        if not texts:
            return []
        if not self.available:
            raise self._unavailable()
        model = model or self.settings.openai_embedding_model or DEFAULT_EMBEDDING_MODEL
        est_prompt = sum(_estimate_tokens(text) for text in texts)
        estimate = estimate_cost(model, est_prompt, 0)
        client = self._get_client()
        row_id, resp = self._run(
            lambda: client.embeddings.create(model=model, input=texts),
            model=model,
            purpose=purpose,
            estimate=estimate,
            est_prompt=est_prompt,
            est_completion=0,
        )
        usage = getattr(resp, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0) if usage else est_prompt
        self.ledger.settle(
            row_id,
            prompt_tokens=prompt_tokens,
            completion_tokens=0,
            cost_usd=estimate_cost(model, prompt_tokens, 0),
            ok=True,
        )
        items = sorted(resp.data, key=lambda item: getattr(item, "index", 0))
        return [list(item.embedding) for item in items]


# ── CLI ─────────────────────────────────────────────────────────────────────────────────────

llm_app = typer.Typer(
    help="LLM 用量与每日预算。LLM usage and daily budget.",
    no_args_is_help=True,
)


def _parse_day(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise typer.BadParameter(
            "日期格式应为 YYYY-MM-DD，例如 2026-12-19。", param_hint="--day"
        ) from exc


def _budget_data(settings: Settings, ledger: UsageLedger) -> dict[str, Any]:
    day = today(settings)
    spent = ledger.spent_on(day)
    budget = settings.llm_daily_budget_usd
    return {
        "day": day.isoformat(),
        "budget_usd": budget,
        "spent_usd": spent,
        "remaining_usd": round(max(budget - spent, 0.0), 8),
        "used_pct": round(spent / budget * 100, 1) if budget > 0 else 100.0,
        "openai_configured": settings.openai_api_key is not None,
        "model": settings.openai_model_cheap,
    }


def _totals_table(title: str, first_column: str, groups: dict[str, dict[str, Any]]) -> Table:
    table = ui.make_table(title)
    table.add_column(first_column, no_wrap=True)
    for column in ("调用", "失败", "输入 Token", "输出 Token", "花费"):
        table.add_column(column, justify="right", no_wrap=True)
    for name, totals in groups.items():
        table.add_row(
            Text(name),  # user data: never parsed as Rich markup
            f"{totals['calls']:,}",
            f"{totals['failed_calls']:,}",
            f"{totals['prompt_tokens']:,}",
            f"{totals['completion_tokens']:,}",
            ui.usd(totals["cost_usd"]),
        )
    return table


@llm_app.command("usage", help="查看某天的 LLM 调用次数、Token 与花费。Show LLM usage for a day.")
def usage_command(
    ctx: typer.Context,
    day: Annotated[
        str | None,
        typer.Option("--day", help="要查看的日期，默认今天。Day to report."),
    ] = None,
) -> None:
    """Show LLM calls, tokens and cost for a day (default: today)."""
    app_ctx = ui.app_context(ctx)
    settings = get_settings()
    the_day = _parse_day(day) or today(settings)
    summary = UsageLedger(settings.db_path).summary(the_day)
    data = {**summary, "budget_usd": settings.llm_daily_budget_usd}

    def human() -> None:
        console = ui.get_console()
        if not summary["calls"]:
            console.print(
                Text(
                    f"{the_day.isoformat()} 没有 LLM 调用记录。需要 OpenAI 的步骤运行后，"
                    "会在这里看到花费。",
                    style="ld.muted",
                )
            )
            return
        console.print(
            _totals_table(f"LLM 用量 · {the_day.isoformat()}", "用途", summary["by_purpose"])
        )
        console.print(_totals_table("按模型", "模型", summary["by_model"]))
        console.print(
            Text.assemble(
                "合计 ",
                (ui.usd(summary["cost_usd"]), "ld.num"),
                f" / 每日上限 {ui.usd(settings.llm_daily_budget_usd)} · ",
                (f"{summary['calls']:,}", "ld.num"),
                " 次调用",
            )
        )

    ui.emit(data, json_mode=app_ctx.json, human=human)


@llm_app.command("budget", help="查看今日花费与每日预算 LLM_DAILY_BUDGET_USD。Show today's budget.")
def budget_command(ctx: typer.Context) -> None:
    """Show today's spend against ``LLM_DAILY_BUDGET_USD``."""
    app_ctx = ui.app_context(ctx)
    settings = get_settings()
    data = _budget_data(settings, UsageLedger(settings.db_path))

    def human() -> None:
        console = ui.get_console()
        console.print(
            Text.assemble(
                f"今天（{data['day']}）已花费 ",
                (ui.usd(data["spent_usd"]), "ld.num"),
                f" / {ui.usd(data['budget_usd'])} · 剩余 {ui.usd(data['remaining_usd'])}"
                f" · 已用 {data['used_pct']:.1f}%",
            )
        )
        if not data["openai_configured"]:
            ui.print_warning(
                "未配置 OPENAI_API_KEY，需要 OpenAI 的步骤会改用 Claude。",
                fix="在 `.env` 中填写 OPENAI_API_KEY 即可启用，并在 OpenAI 控制台设置用量上限。",
            )
        elif data["remaining_usd"] <= 0:
            ui.print_warning(
                "今日预算已用完，明天（本地时间 00:00）之前不会再调用 OpenAI。",
                fix="确实需要时，在 `.env` 中调高 LLM_DAILY_BUDGET_USD。",
            )

    ui.emit(data, json_mode=app_ctx.json, human=human)
