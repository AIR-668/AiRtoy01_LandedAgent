"""Tests for landed_agent.llm with fake clients (no network, no openai calls)."""

from __future__ import annotations

import logging
import sys
import threading
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError
from tenacity import wait_none

from landed_agent import llm
from landed_agent.config import Settings, get_settings, reset_settings_cache, today
from landed_agent.errors import BudgetExceededError, ExternalServiceError, LLMUnavailableError
from landed_agent.llm import LLMClient, UsageLedger, estimate_cost, price_for


class Fit(BaseModel):
    score: int
    reasons: list[str]


# Fakes with the same class names / attributes as the openai SDK exceptions.
class APIStatusError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class RateLimitError(APIStatusError):
    def __init__(self, message: str = "slow down") -> None:
        super().__init__(message, 429)


class AuthenticationError(APIStatusError):
    def __init__(self, message: str = "bad key") -> None:
        super().__init__(message, 401)


class InternalServerError(APIStatusError):
    def __init__(self, message: str = "oops") -> None:
        super().__init__(message, 500)


class FakeResponses:
    def __init__(self, outcomes: list[Any], pending: threading.Barrier | None = None) -> None:
        self.outcomes = outcomes
        self.pending = pending
        self.calls: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def parse(self, **kwargs: Any) -> Any:
        with self._lock:
            self.calls.append(kwargs)
            outcome = self.outcomes.pop(0) if self.outcomes else ok_response()
        if self.pending is not None:
            self.pending.wait()
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class FakeEmbeddings:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return self.response


class FakeClient:
    def __init__(
        self,
        outcomes: list[Any] | None = None,
        embeddings: Any = None,
        pending: threading.Barrier | None = None,
    ) -> None:
        self.responses = FakeResponses(outcomes or [], pending)
        self.embeddings = FakeEmbeddings(embeddings)


def ok_response(input_tokens: int = 1000, output_tokens: int = 200, parsed: Any = None) -> Any:
    return SimpleNamespace(
        output_parsed=parsed if parsed is not None else Fit(score=92, reasons=["go", "payments"]),
        usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens),
    )


def truncated_json_error() -> ValidationError:
    try:
        Fit.model_validate_json('{"score": 9')
    except ValidationError as exc:
        return exc
    raise AssertionError("expected a ValidationError")


def worst_case(system: str, user: str, max_output_tokens: int, model: str = "gpt-6-luna") -> float:
    tokens = llm._estimate_tokens(system) + llm._estimate_tokens(user) + llm._schema_tokens(Fit)
    return estimate_cost(model, tokens, max_output_tokens)


@pytest.fixture(autouse=True)
def _no_retry_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm, "_RETRY_WAIT", wait_none())


@pytest.fixture
def ledger(settings: Settings) -> UsageLedger:
    return UsageLedger(settings.db_path)


def make_client(settings: Settings, ledger: UsageLedger, fake: FakeClient) -> LLMClient:
    return LLMClient(settings, ledger=ledger, client=fake)


def ask(client: LLMClient, **kwargs: Any) -> Any:
    params: dict[str, Any] = {"system": "s", "user": "u", "schema": Fit, "purpose": "score"}
    return client.complete_json(**{**params, **kwargs})


# ── pricing & estimates ──────────────────────────────────────────────────────────────────────


def test_prices_and_prefix_matching() -> None:
    assert price_for("gpt-6-luna") == (0.10, 0.50)
    assert price_for("gpt-6-luna-2026-11-01") == (0.10, 0.50)
    assert price_for("gpt-5.4-nano") == (0.20, 1.25)
    assert price_for("text-embedding-3-large") == (0.13, 0.0)
    assert estimate_cost("gpt-6-sol", 1_000_000, 1_000_000) == pytest.approx(12.0)
    assert estimate_cost("gpt-6-luna", 1000, 200) == pytest.approx(0.0002)


def test_unknown_model_is_conservative(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="landed_agent.llm"):
        assert price_for("mystery-model") == llm.UNKNOWN_MODEL_PRICE
    assert "mystery-model" in caplog.text


def test_token_estimate_counts_cjk_and_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    assert llm._estimate_tokens("abcdef") == 2
    assert llm._estimate_tokens("你好世界") == 4  # one token per non-ASCII character
    assert llm._estimate_tokens("ab你好") == 3
    assert llm._estimate_tokens("") == 1
    assert llm._schema_tokens(Fit) > 10

    class Weird(BaseModel):
        value: int

    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise TypeError("cannot export")

    monkeypatch.setattr(Weird, "model_json_schema", broken)
    assert llm._schema_tokens(Weird) == llm._SCHEMA_FALLBACK_TOKENS


# ── ledger ───────────────────────────────────────────────────────────────────────────────────


def test_ledger_reads_without_creating_db(tmp_path: Path) -> None:
    ledger = UsageLedger(tmp_path / "nope" / "landed.db")
    assert ledger.spent_on(date(2026, 12, 19)) == 0.0
    assert ledger.summary(date(2026, 12, 19))["calls"] == 0
    assert not (tmp_path / "nope").exists()


def test_ledger_expands_user(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("USERPROFILE" if sys.platform == "win32" else "HOME", str(tmp_path))
    ledger = UsageLedger(Path("~/state/landed.db"))
    assert ledger.db_path == tmp_path / "state" / "landed.db"
    day = date(2026, 12, 19)
    ledger.record(
        model="m", purpose="p", prompt_tokens=1, completion_tokens=1, cost_usd=0.7, day=day
    )
    assert ledger.spent_on(day) == pytest.approx(0.7)  # reads the file it wrote


def test_ledger_record_and_summary(ledger: UsageLedger) -> None:
    day = date(2026, 12, 19)
    ledger.record(
        model="gpt-6-luna",
        purpose="score",
        prompt_tokens=100,
        completion_tokens=10,
        cost_usd=0.01,
        day=day,
    )
    ledger.record(
        model="gpt-6-sol", purpose="score", prompt_tokens=50, completion_tokens=5, cost_usd=0.02,
        day=day,
    )  # fmt: skip
    ledger.record(
        model="gpt-6-luna", purpose="classify", prompt_tokens=0, completion_tokens=0,
        cost_usd=0.0, ok=False, day=day,
    )  # fmt: skip
    ledger.record(
        model="gpt-6-luna", purpose="score", prompt_tokens=1, completion_tokens=1, cost_usd=5.0,
        day=day - timedelta(days=1),
    )  # fmt: skip
    ledger.reserve(model="gpt-6-luna", purpose="tailor", estimate_usd=0.5, budget_usd=9, day=day)
    assert ledger.spent_on(day) == pytest.approx(0.53)  # pending reservation counts
    summary = ledger.summary(day)
    assert summary["day"] == "2026-12-19"
    assert (summary["calls"], summary["failed_calls"], summary["pending_calls"]) == (4, 1, 1)
    assert summary["prompt_tokens"] == 150
    assert summary["by_purpose"]["score"]["calls"] == 2
    assert summary["by_purpose"]["classify"]["failed_calls"] == 1
    assert summary["by_purpose"]["tailor"]["pending_calls"] == 1
    assert summary["by_model"]["gpt-6-sol"]["cost_usd"] == pytest.approx(0.02)


def test_ledger_record_defaults_to_today(ledger: UsageLedger) -> None:
    ledger.record(model="m", purpose="p", prompt_tokens=1, completion_tokens=1, cost_usd=0.5)
    assert ledger.spent_on(today()) == pytest.approx(0.5)


def test_reserve_and_settle(ledger: UsageLedger) -> None:
    day = date(2026, 12, 19)
    row = ledger.reserve(
        model="m", purpose="p", estimate_usd=1.5, budget_usd=2.0, prompt_tokens=9, day=day
    )
    with pytest.raises(BudgetExceededError) as info:
        ledger.reserve(model="m", purpose="p", estimate_usd=0.6, budget_usd=2.0, day=day)
    assert info.value.details["spent_usd"] == pytest.approx(1.5)
    ledger.settle(row, prompt_tokens=10, completion_tokens=2, cost_usd=0.1, ok=True)
    assert ledger.spent_on(day) == pytest.approx(0.1)
    ledger.reserve(model="m", purpose="p", estimate_usd=1.9, budget_usd=2.0, day=day)
    assert ledger.summary(day)["calls"] == 2  # the rejected reservation wrote nothing


# ── complete_json ────────────────────────────────────────────────────────────────────────────


def test_complete_json_parses_and_records_cost(settings: Settings, ledger: UsageLedger) -> None:
    fake = FakeClient([ok_response(1000, 200)])
    client = make_client(settings, ledger, fake)
    assert client.available
    result = ask(client, system="You score jobs.", user="JD text", max_output_tokens=300)
    assert result.data == Fit(score=92, reasons=["go", "payments"])
    assert (result.model, result.prompt_tokens, result.completion_tokens) == (
        "gpt-6-luna",
        1000,
        200,
    )
    assert result.cost_usd == pytest.approx(estimate_cost("gpt-6-luna", 1000, 200))
    assert fake.responses.calls[0] == {
        "model": "gpt-6-luna",
        "instructions": "You score jobs.",
        "input": "JD text",
        "text_format": Fit,
        "max_output_tokens": 300,
    }
    summary = ledger.summary(today(settings))
    assert (summary["calls"], summary["failed_calls"], summary["pending_calls"]) == (1, 0, 0)
    assert summary["cost_usd"] == pytest.approx(result.cost_usd)


def test_complete_json_validates_dict_output(settings: Settings, ledger: UsageLedger) -> None:
    fake = FakeClient([ok_response(parsed={"score": 70, "reasons": []})])
    result = ask(make_client(settings, ledger, fake), model="gpt-6-sol")
    assert result.data.score == 70
    assert result.model == "gpt-6-sol"


def test_invalid_parsed_output_is_booked_then_wrapped(
    settings: Settings, ledger: UsageLedger
) -> None:
    fake = FakeClient([ok_response(10, 5, parsed={"score": "not a number"})])
    with pytest.raises(ExternalServiceError) as info:
        ask(make_client(settings, ledger, fake))
    assert "结构" in info.value.what
    assert info.value.details["errors"] == 2
    summary = ledger.summary(today(settings))
    assert (summary["failed_calls"], summary["prompt_tokens"]) == (1, 10)
    assert summary["cost_usd"] == pytest.approx(estimate_cost("gpt-6-luna", 10, 5))


def test_missing_usage_books_the_estimate(settings: Settings, ledger: UsageLedger) -> None:
    response = SimpleNamespace(output_parsed=Fit(score=1, reasons=[]), usage=None)
    result = ask(
        make_client(settings, ledger, FakeClient([response])),
        system="abc",
        user="def",
        max_output_tokens=100,
    )
    assert result.prompt_tokens == 2 + llm._schema_tokens(Fit)
    assert result.completion_tokens == 100


def test_budget_exceeded_raises_before_calling(settings: Settings, ledger: UsageLedger) -> None:
    ledger.record(
        model="gpt-6-luna", purpose="score", prompt_tokens=0, completion_tokens=0,
        cost_usd=1.9999, day=today(settings),
    )  # fmt: skip
    fake = FakeClient([ok_response()])
    with pytest.raises(BudgetExceededError) as info:
        ask(make_client(settings, ledger, fake), user="u" * 3000, model="gpt-6-astra",
            max_output_tokens=4000)  # fmt: skip
    assert fake.responses.calls == []
    err = info.value
    assert err.exit_code == 3
    assert "LLM_DAILY_BUDGET_USD" in err.fix
    assert "OpenAI 控制台" in err.fix
    assert err.details["budget_usd"] == 2.0
    assert ledger.summary(today(settings))["calls"] == 1  # nothing new recorded


def test_cjk_prompt_is_not_underestimated(settings: Settings, ledger: UsageLedger) -> None:
    # 300k CJK characters ≈ 300k tokens ≈ $3 on gpt-6-astra: over the $2 budget.
    fake = FakeClient([ok_response()])
    with pytest.raises(BudgetExceededError):
        ask(make_client(settings, ledger, fake), user="职" * 300_000, model="gpt-6-astra")
    assert fake.responses.calls == []


def test_zero_budget_blocks_everything(tmp_vault: Any) -> None:
    settings = get_settings(llm_daily_budget_usd=0)
    fake = FakeClient([ok_response()])
    with pytest.raises(BudgetExceededError):
        ask(LLMClient(settings, client=fake))
    assert fake.responses.calls == []


def test_unavailable_without_key(settings: Settings) -> None:
    client = LLMClient(settings)
    assert not client.available
    with pytest.raises(LLMUnavailableError) as info:
        ask(client)
    assert "OPENAI_API_KEY" in info.value.fix
    assert "--backend claude" in info.value.fix
    with pytest.raises(LLMUnavailableError):
        client.embed(["x"], purpose="match")


def test_real_client_is_built_lazily_without_network(
    monkeypatch: pytest.MonkeyPatch, tmp_vault: Any
) -> None:
    import openai

    monkeypatch.setenv("OPENAI_API_KEY", "sk-" + "x" * 40)
    reset_settings_cache()
    client = LLMClient(get_settings())
    assert client.available
    built = client._get_client()
    assert isinstance(built, openai.OpenAI)
    assert built.max_retries == 0
    assert client._get_client() is built


# ── retries & failure accounting ─────────────────────────────────────────────────────────────


def test_rate_limits_are_retried_and_cost_nothing(settings: Settings, ledger: UsageLedger) -> None:
    fake = FakeClient([RateLimitError(), RateLimitError(), ok_response(100, 10)])
    result = ask(make_client(settings, ledger, fake))
    assert result.data.score == 92
    assert len(fake.responses.calls) == 3
    summary = ledger.summary(today(settings))
    assert (summary["calls"], summary["failed_calls"]) == (3, 2)
    assert summary["cost_usd"] == pytest.approx(estimate_cost("gpt-6-luna", 100, 10))


def test_timeouts_are_booked_at_the_estimate_per_attempt(
    settings: Settings, ledger: UsageLedger
) -> None:
    fake = FakeClient([TimeoutError(), TimeoutError(), TimeoutError(), ok_response()])
    with pytest.raises(ExternalServiceError) as info:
        ask(make_client(settings, ledger, fake), max_output_tokens=500)
    assert len(fake.responses.calls) == 3
    assert info.value.details["exception"] == "TimeoutError"
    summary = ledger.summary(today(settings))
    assert (summary["calls"], summary["failed_calls"], summary["pending_calls"]) == (3, 3, 0)
    assert summary["cost_usd"] == pytest.approx(3 * worst_case("s", "u", 500))


def test_budget_is_checked_before_every_retry(tmp_vault: Any) -> None:
    one_attempt = worst_case("s", "u", 2000, model="gpt-6-astra")
    settings = get_settings(llm_daily_budget_usd=one_attempt * 2.5)
    ledger = UsageLedger(settings.db_path)
    fake = FakeClient([TimeoutError(), TimeoutError(), ok_response()])
    with pytest.raises(BudgetExceededError):
        ask(make_client(settings, ledger, fake), model="gpt-6-astra", max_output_tokens=2000)
    assert len(fake.responses.calls) == 2  # the third attempt was never sent
    assert ledger.spent_on(today(settings)) == pytest.approx(2 * one_attempt)


def test_truncated_json_from_parse_is_billed(settings: Settings, ledger: UsageLedger) -> None:
    fake = FakeClient([truncated_json_error(), ok_response()])
    with pytest.raises(ExternalServiceError) as info:
        ask(make_client(settings, ledger, fake), max_output_tokens=800)
    assert len(fake.responses.calls) == 1  # not retried
    assert "max_output_tokens" in info.value.fix
    summary = ledger.summary(today(settings))
    assert summary["failed_calls"] == 1
    assert summary["cost_usd"] == pytest.approx(worst_case("s", "u", 800))


def test_auth_errors_are_not_retried_or_billed(settings: Settings, ledger: UsageLedger) -> None:
    fake = FakeClient([AuthenticationError(), ok_response()])
    with pytest.raises(ExternalServiceError) as info:
        ask(make_client(settings, ledger, fake))
    assert len(fake.responses.calls) == 1
    assert "OPENAI_API_KEY" in info.value.fix
    summary = ledger.summary(today(settings))
    assert (summary["failed_calls"], summary["cost_usd"]) == (1, 0.0)


def test_server_errors_are_booked(settings: Settings, ledger: UsageLedger) -> None:
    with pytest.raises(ExternalServiceError):
        ask(make_client(settings, ledger, FakeClient([InternalServerError()])))
    assert ledger.spent_on(today(settings)) == pytest.approx(worst_case("s", "u", 1200))


@pytest.mark.parametrize("name", ["NotFoundError", "SomethingElse"])
def test_other_errors_have_a_fix(name: str, settings: Settings, ledger: UsageLedger) -> None:
    exc_cls = type(name, (Exception,), {})
    with pytest.raises(ExternalServiceError) as info:
        ask(make_client(settings, ledger, FakeClient([exc_cls("nope")])))
    assert info.value.fix


def test_no_parsed_output_is_an_error_but_cost_is_booked(
    settings: Settings, ledger: UsageLedger
) -> None:
    response = SimpleNamespace(
        output_parsed=None, usage=SimpleNamespace(input_tokens=10, output_tokens=5)
    )
    with pytest.raises(ExternalServiceError):
        ask(make_client(settings, ledger, FakeClient([response])))
    summary = ledger.summary(today(settings))
    assert summary["failed_calls"] == 1
    assert summary["prompt_tokens"] == 10


def test_concurrent_calls_cannot_overspend(tmp_vault: Any) -> None:
    """8 threads (separate ledgers/connections) with budget for one call → exactly one call."""
    one_call = worst_case("s", "u", 5000, model="gpt-6-astra")
    settings = get_settings(llm_daily_budget_usd=one_call * 1.5)
    # Keep the first reservation pending until every contender has attempted to reserve.
    # A fixed sleep can expire while a slower filesystem is still opening connections.
    pending = threading.Barrier(8, timeout=30)
    fake = FakeClient(pending=pending)
    barrier = threading.Barrier(8, timeout=30)
    outcomes: list[str] = []
    lock = threading.Lock()

    def worker() -> None:
        client = LLMClient(settings, ledger=UsageLedger(settings.db_path), client=fake)
        barrier.wait()
        try:
            ask(client, model="gpt-6-astra", max_output_tokens=5000)
            outcome = "ok"
        except BudgetExceededError:
            pending.wait()
            outcome = "budget"
        with lock:
            outcomes.append(outcome)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(outcomes) == ["budget"] * 7 + ["ok"]
    assert len(fake.responses.calls) == 1


def test_prompts_are_never_logged(
    settings: Settings, ledger: UsageLedger, caplog: pytest.LogCaptureFixture
) -> None:
    fake = FakeClient([RateLimitError(), ok_response()])
    with caplog.at_level(logging.DEBUG):
        ask(
            make_client(settings, ledger, fake),
            system="SYSTEM-PROMPT-MARKER",
            user="USER-PROMPT-MARKER",
        )
    assert "PROMPT-MARKER" not in caplog.text
    assert "retrying" in caplog.text


# ── embed ────────────────────────────────────────────────────────────────────────────────────


def test_embed_orders_vectors_and_records(settings: Settings, ledger: UsageLedger) -> None:
    response = SimpleNamespace(
        data=[
            SimpleNamespace(index=1, embedding=[0.0, 1.0]),
            SimpleNamespace(index=0, embedding=[1.0, 0.0]),
        ],
        usage=SimpleNamespace(prompt_tokens=8),
    )
    fake = FakeClient(embeddings=response)
    client = make_client(settings, ledger, fake)
    assert client.embed([], purpose="match") == []
    assert client.embed(["a", "b"], purpose="match") == [[1.0, 0.0], [0.0, 1.0]]
    assert fake.embeddings.calls == [{"model": "text-embedding-3-small", "input": ["a", "b"]}]
    summary = ledger.summary(today(settings))
    assert summary["by_model"]["text-embedding-3-small"]["prompt_tokens"] == 8
    assert summary["pending_calls"] == 0


def test_embed_failure_is_recorded(settings: Settings, ledger: UsageLedger) -> None:
    class Boom:
        def create(self, **_kwargs: Any) -> Any:
            raise ConnectionError("down")

    fake = FakeClient()
    fake.embeddings = Boom()  # type: ignore[assignment]
    with pytest.raises(ExternalServiceError):
        make_client(settings, ledger, fake).embed(
            ["a"], purpose="match", model="text-embedding-3-large"
        )
    summary = ledger.summary(today(settings))
    assert (summary["calls"], summary["failed_calls"]) == (3, 3)  # retried, each booked


def test_embed_without_usage_uses_estimate(settings: Settings, ledger: UsageLedger) -> None:
    response = SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[0.5])], usage=None)
    make_client(settings, ledger, FakeClient(embeddings=response)).embed(["abcdef"], purpose="m")
    assert ledger.summary(today(settings))["prompt_tokens"] == 2
