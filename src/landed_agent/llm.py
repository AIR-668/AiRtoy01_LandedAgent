"""OpenAI wrapper with structured output, a local usage ledger and a hard daily budget.

* No key (and no injected client) → :class:`~landed_agent.errors.LLMUnavailableError`; callers
  fall back to the Claude backend.
* Before each call the worst-case cost is estimated; if ``spent_today + estimate`` would exceed
  ``LLM_DAILY_BUDGET_USD`` a :class:`~landed_agent.errors.BudgetExceededError` is raised and
  **no request is made**.
* After each call the actual usage is recorded in SQLite (failures too, with ``ok=False``).
* Prompts, responses and keys are never logged.

CLI: ``landed llm usage [--day YYYY-MM-DD]`` and ``landed llm budget``.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any, Generic, TypeVar

import typer
from pydantic import BaseModel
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
    LLMUnavailableError,
)

__all__ = [
    "DEFAULT_EMBEDDING_MODEL",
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
_TOKENS_PER_MILLION = 1_000_000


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
    return max(1, -(-len(text) // CHARS_PER_TOKEN))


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
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cost_usd": 0.0,
    }


class UsageLedger:
    """SQLite-backed record of every LLM call (table ``llm_usage``, see :mod:`landed_agent.db`).

    The database is created lazily on the first :meth:`record`; reading a ledger that does not
    exist yet returns zeros without touching the disk.
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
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
        """Append one usage row. ``day`` defaults to :func:`landed_agent.config.today`."""
        day = day or today()
        ts = datetime.now(UTC).isoformat(timespec="seconds")
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO llm_usage (ts, day, model, purpose, prompt_tokens, "
                "completion_tokens, cost_usd, ok) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ts,
                    day.isoformat(),
                    model,
                    purpose,
                    int(prompt_tokens),
                    int(completion_tokens),
                    float(cost_usd),
                    int(ok),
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
        """Total USD recorded for ``day``."""
        return round(float(sum(float(row["cost_usd"]) for row in self._rows(day))), 8)

    def summary(self, day: date) -> dict[str, Any]:
        """Totals for ``day`` overall, per purpose and per model.

        Returns ``{"day", "calls", "failed_calls", "prompt_tokens", "completion_tokens",
        "cost_usd", "by_purpose": {purpose: totals}, "by_model": {model: totals}}``.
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
                bucket["failed_calls"] += 0 if row["ok"] else 1
                bucket["prompt_tokens"] += int(row["prompt_tokens"])
                bucket["completion_tokens"] += int(row["completion_tokens"])
                bucket["cost_usd"] = round(bucket["cost_usd"] + float(row["cost_usd"]), 8)
        return {"day": day.isoformat(), **total, "by_purpose": by_purpose, "by_model": by_model}


# ── client ──────────────────────────────────────────────────────────────────────────────────


def _is_retryable(exc: BaseException) -> bool:
    """Retry only rate limits, timeouts and connection errors (matched by class name so the
    package works without the ``openai`` extra and tests can use fake exception classes)."""
    names = {cls.__name__ for cls in type(exc).__mro__}
    return bool(names & _RETRYABLE_NAMES) or isinstance(exc, TimeoutError | ConnectionError)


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
    else:
        why = f"模型 `{model}` 没有返回可用的结果。"
        fix = "稍后重试；加 `--verbose` 重跑可以看到详细信息。"
    return ExternalServiceError(
        f"OpenAI 请求失败（{name}），这次调用没有产生结果。",
        why=why,
        fix=fix,
        details={"exception": name, "model": model},
        title="OpenAI 请求失败",
    )


class LLMClient:
    """Budget-guarded OpenAI client.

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

    def _check_budget(self, *, model: str, estimate: float, purpose: str) -> date:
        day = today(self.settings)
        spent = self.ledger.spent_on(day)
        budget = self.settings.llm_daily_budget_usd
        if spent + estimate > budget:
            raise BudgetExceededError(
                f"今天已花费 {ui.usd(spent)}，每日上限 {ui.usd(budget)}；这次「{purpose}」调用"
                f"（`{model}`）最多可能花费 {ui.usd(estimate)}，请求没有发送。",
                why="预算护栏会在每次调用前估算最坏情况的花费，防止意外扣费。",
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
        return day

    def _call(self, fn: Callable[[], Any]) -> Any:
        retrying = Retrying(
            stop=stop_after_attempt(RETRY_ATTEMPTS),
            wait=_RETRY_WAIT,
            retry=retry_if_exception(_is_retryable),
            before_sleep=_log_retry,
            reraise=True,
        )
        return retrying(fn)

    def _record_failure(self, *, model: str, purpose: str, day: date) -> None:
        self.ledger.record(
            model=model,
            purpose=purpose,
            prompt_tokens=0,
            completion_tokens=0,
            cost_usd=0.0,
            ok=False,
            day=day,
        )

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
            BudgetExceededError: the worst-case cost would exceed today's budget (no call made).
            ExternalServiceError: the request failed after retries or returned no parsed output.
        """
        if not self.available:
            raise self._unavailable()
        model = model or self.settings.openai_model_cheap
        est_prompt = _estimate_tokens(system + user)
        estimate = estimate_cost(model, est_prompt, max_output_tokens)
        day = self._check_budget(model=model, estimate=estimate, purpose=purpose)
        client = self._get_client()
        try:
            resp = self._call(
                lambda: client.responses.parse(
                    model=model,
                    instructions=system,
                    input=user,
                    text_format=schema,
                    max_output_tokens=max_output_tokens,
                )
            )
        except Exception as exc:
            self._record_failure(model=model, purpose=purpose, day=day)
            raise _service_error(exc, model=model) from exc

        usage = getattr(resp, "usage", None)
        if usage is not None:
            prompt_tokens = int(getattr(usage, "input_tokens", 0) or 0)
            completion_tokens = int(getattr(usage, "output_tokens", 0) or 0)
        else:  # no usage reported: book the worst case so the budget stays honest
            logger.warning("OpenAI response has no usage data; recording the estimated cost.")
            prompt_tokens, completion_tokens = est_prompt, max_output_tokens
        cost = estimate_cost(model, prompt_tokens, completion_tokens)

        parsed = getattr(resp, "output_parsed", None)
        if parsed is None:
            self.ledger.record(
                model=model,
                purpose=purpose,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost,
                ok=False,
                day=day,
            )
            raise ExternalServiceError(
                "模型没有返回结构化结果，这次调用的花费已记账。",
                why="回复为空、被拒绝，或者在 JSON 写完之前被截断。",
                fix="重试一次；如果反复出现，调大 `max_output_tokens` 或换用更强的模型。",
                details={"model": model, "purpose": purpose},
                title="模型没有给出可用的结果",
            )
        data = parsed if isinstance(parsed, schema) else schema.model_validate(parsed)
        self.ledger.record(
            model=model,
            purpose=purpose,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost,
            day=day,
        )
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
        day = self._check_budget(model=model, estimate=estimate, purpose=purpose)
        client = self._get_client()
        try:
            resp = self._call(lambda: client.embeddings.create(model=model, input=texts))
        except Exception as exc:
            self._record_failure(model=model, purpose=purpose, day=day)
            raise _service_error(exc, model=model) from exc

        usage = getattr(resp, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0) if usage else est_prompt
        cost = estimate_cost(model, prompt_tokens, 0)
        self.ledger.record(
            model=model,
            purpose=purpose,
            prompt_tokens=prompt_tokens,
            completion_tokens=0,
            cost_usd=cost,
            day=day,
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
        raise typer.BadParameter("日期格式应为 YYYY-MM-DD，例如 2026-12-19。") from exc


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
            name,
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
        typer.Option("--day", help="日期 YYYY-MM-DD，默认今天。Day to report (default: today)."),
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
