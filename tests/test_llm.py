"""Tests for landed_agent.llm with fake clients (no network, no openai calls)."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel
from tenacity import wait_none

from landed_agent import llm
from landed_agent.config import Settings, get_settings, reset_settings_cache, today
from landed_agent.errors import BudgetExceededError, ExternalServiceError, LLMUnavailableError
from landed_agent.llm import LLMClient, UsageLedger, estimate_cost, price_for


class Fit(BaseModel):
    score: int
    reasons: list[str]


class RateLimitError(Exception):
    """Fake with the same class name as openai.RateLimitError."""


class AuthenticationError(Exception):
    """Fake with the same class name as openai.AuthenticationError."""


class FakeResponses:
    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = outcomes
        self.calls: list[dict[str, Any]] = []

    def parse(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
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
    def __init__(self, outcomes: list[Any] | None = None, embeddings: Any = None) -> None:
        self.responses = FakeResponses(outcomes or [])
        self.embeddings = FakeEmbeddings(embeddings)


def ok_response(input_tokens: int = 1000, output_tokens: int = 200, parsed: Any = None) -> Any:
    return SimpleNamespace(
        output_parsed=parsed if parsed is not None else Fit(score=92, reasons=["go", "payments"]),
        usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens),
    )


@pytest.fixture(autouse=True)
def _no_retry_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm, "_RETRY_WAIT", wait_none())


@pytest.fixture
def ledger(settings: Settings) -> UsageLedger:
    return UsageLedger(settings.db_path)


def make_client(settings: Settings, ledger: UsageLedger, fake: FakeClient) -> LLMClient:
    return LLMClient(settings, ledger=ledger, client=fake)


# ── pricing ──────────────────────────────────────────────────────────────────────────────────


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


# ── ledger ───────────────────────────────────────────────────────────────────────────────────


def test_ledger_reads_without_creating_db(tmp_path: Path) -> None:
    ledger = UsageLedger(tmp_path / "nope" / "landed.db")
    assert ledger.spent_on(date(2026, 12, 19)) == 0.0
    assert ledger.summary(date(2026, 12, 19))["calls"] == 0
    assert not (tmp_path / "nope").exists()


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
        model="gpt-6-sol",
        purpose="score",
        prompt_tokens=50,
        completion_tokens=5,
        cost_usd=0.02,
        day=day,
    )
    ledger.record(
        model="gpt-6-luna",
        purpose="classify",
        prompt_tokens=0,
        completion_tokens=0,
        cost_usd=0.0,
        ok=False,
        day=day,
    )
    ledger.record(
        model="gpt-6-luna",
        purpose="score",
        prompt_tokens=1,
        completion_tokens=1,
        cost_usd=5.0,
        day=day - timedelta(days=1),
    )
    assert ledger.spent_on(day) == pytest.approx(0.03)
    summary = ledger.summary(day)
    assert summary["day"] == "2026-12-19"
    assert summary["calls"] == 3
    assert summary["failed_calls"] == 1
    assert summary["prompt_tokens"] == 150
    assert summary["by_purpose"]["score"]["calls"] == 2
    assert summary["by_purpose"]["classify"]["failed_calls"] == 1
    assert summary["by_model"]["gpt-6-sol"]["cost_usd"] == pytest.approx(0.02)


def test_ledger_record_defaults_to_today(ledger: UsageLedger) -> None:
    ledger.record(model="m", purpose="p", prompt_tokens=1, completion_tokens=1, cost_usd=0.5)
    assert ledger.spent_on(today()) == pytest.approx(0.5)


# ── complete_json ────────────────────────────────────────────────────────────────────────────


def test_complete_json_parses_and_records_cost(settings: Settings, ledger: UsageLedger) -> None:
    fake = FakeClient([ok_response(1000, 200)])
    client = make_client(settings, ledger, fake)
    assert client.available
    result = client.complete_json(
        system="You score jobs.", user="JD text", schema=Fit, purpose="score", max_output_tokens=300
    )
    assert result.data == Fit(score=92, reasons=["go", "payments"])
    assert (result.model, result.prompt_tokens, result.completion_tokens) == (
        "gpt-6-luna",
        1000,
        200,
    )
    assert result.cost_usd == pytest.approx(estimate_cost("gpt-6-luna", 1000, 200))
    call = fake.responses.calls[0]
    assert call == {
        "model": "gpt-6-luna",
        "instructions": "You score jobs.",
        "input": "JD text",
        "text_format": Fit,
        "max_output_tokens": 300,
    }
    assert ledger.spent_on(today(settings)) == pytest.approx(result.cost_usd)


def test_complete_json_validates_dict_output(settings: Settings, ledger: UsageLedger) -> None:
    fake = FakeClient([ok_response(parsed={"score": 70, "reasons": []})])
    result = make_client(settings, ledger, fake).complete_json(
        system="s", user="u", schema=Fit, purpose="score", model="gpt-6-sol"
    )
    assert result.data.score == 70
    assert result.model == "gpt-6-sol"


def test_missing_usage_books_the_estimate(settings: Settings, ledger: UsageLedger) -> None:
    response = SimpleNamespace(output_parsed=Fit(score=1, reasons=[]), usage=None)
    result = make_client(settings, ledger, FakeClient([response])).complete_json(
        system="abc", user="def", schema=Fit, purpose="score", max_output_tokens=100
    )
    assert result.prompt_tokens == 2  # ceil(6 chars / 3)
    assert result.completion_tokens == 100


def test_budget_exceeded_raises_before_calling(settings: Settings, ledger: UsageLedger) -> None:
    ledger.record(
        model="gpt-6-luna",
        purpose="score",
        prompt_tokens=0,
        completion_tokens=0,
        cost_usd=1.9999,
        day=today(settings),
    )
    fake = FakeClient([ok_response()])
    client = make_client(settings, ledger, fake)
    with pytest.raises(BudgetExceededError) as info:
        client.complete_json(
            system="s",
            user="u" * 3000,
            schema=Fit,
            purpose="score",
            model="gpt-6-astra",
            max_output_tokens=4000,
        )
    assert fake.responses.calls == []
    err = info.value
    assert err.exit_code == 3
    assert "LLM_DAILY_BUDGET_USD" in err.fix
    assert "OpenAI 控制台" in err.fix
    assert err.details["budget_usd"] == 2.0
    assert ledger.summary(today(settings))["calls"] == 1  # nothing new recorded


def test_zero_budget_blocks_everything(monkeypatch: pytest.MonkeyPatch, tmp_vault: Any) -> None:
    settings = get_settings(llm_daily_budget_usd=0)
    fake = FakeClient([ok_response()])
    with pytest.raises(BudgetExceededError):
        LLMClient(settings, client=fake).complete_json(
            system="s", user="u", schema=Fit, purpose="score"
        )
    assert fake.responses.calls == []


def test_unavailable_without_key(settings: Settings) -> None:
    client = LLMClient(settings)
    assert not client.available
    with pytest.raises(LLMUnavailableError) as info:
        client.complete_json(system="s", user="u", schema=Fit, purpose="score")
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
    settings = get_settings()
    client = LLMClient(settings)
    assert client.available
    built = client._get_client()
    assert isinstance(built, openai.OpenAI)
    assert built.max_retries == 0
    assert client._get_client() is built


def test_retries_rate_limit_then_succeeds(settings: Settings, ledger: UsageLedger) -> None:
    fake = FakeClient([RateLimitError("slow down"), RateLimitError("slow down"), ok_response()])
    result = make_client(settings, ledger, fake).complete_json(
        system="s", user="u", schema=Fit, purpose="score"
    )
    assert result.data.score == 92
    assert len(fake.responses.calls) == 3


def test_gives_up_after_three_attempts_and_records_failure(
    settings: Settings, ledger: UsageLedger
) -> None:
    fake = FakeClient([TimeoutError(), TimeoutError(), TimeoutError(), ok_response()])
    with pytest.raises(ExternalServiceError) as info:
        make_client(settings, ledger, fake).complete_json(
            system="s", user="u", schema=Fit, purpose="score"
        )
    assert len(fake.responses.calls) == 3
    assert info.value.details["exception"] == "TimeoutError"
    summary = ledger.summary(today(settings))
    assert (summary["calls"], summary["failed_calls"], summary["cost_usd"]) == (1, 1, 0.0)


def test_does_not_retry_auth_errors(settings: Settings, ledger: UsageLedger) -> None:
    fake = FakeClient([AuthenticationError("bad key"), ok_response()])
    with pytest.raises(ExternalServiceError) as info:
        make_client(settings, ledger, fake).complete_json(
            system="s", user="u", schema=Fit, purpose="score"
        )
    assert len(fake.responses.calls) == 1
    assert "OPENAI_API_KEY" in info.value.fix


@pytest.mark.parametrize("name", ["NotFoundError", "SomethingElse"])
def test_other_errors_have_a_fix(name: str, settings: Settings, ledger: UsageLedger) -> None:
    exc_cls = type(name, (Exception,), {})
    fake = FakeClient([exc_cls("nope")])
    with pytest.raises(ExternalServiceError) as info:
        make_client(settings, ledger, fake).complete_json(
            system="s", user="u", schema=Fit, purpose="score"
        )
    assert info.value.fix


def test_no_parsed_output_is_an_error_but_cost_is_booked(
    settings: Settings, ledger: UsageLedger
) -> None:
    response = SimpleNamespace(
        output_parsed=None, usage=SimpleNamespace(input_tokens=10, output_tokens=5)
    )
    with pytest.raises(ExternalServiceError):
        make_client(settings, ledger, FakeClient([response])).complete_json(
            system="s", user="u", schema=Fit, purpose="score"
        )
    summary = ledger.summary(today(settings))
    assert summary["failed_calls"] == 1
    assert summary["prompt_tokens"] == 10


def test_prompts_are_never_logged(
    settings: Settings, ledger: UsageLedger, caplog: pytest.LogCaptureFixture
) -> None:
    fake = FakeClient([RateLimitError("x"), ok_response()])
    with caplog.at_level(logging.DEBUG):
        make_client(settings, ledger, fake).complete_json(
            system="SYSTEM-PROMPT-MARKER", user="USER-PROMPT-MARKER", schema=Fit, purpose="score"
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
    vectors = client.embed(["a", "b"], purpose="match")
    assert vectors == [[1.0, 0.0], [0.0, 1.0]]
    assert fake.embeddings.calls == [{"model": "text-embedding-3-small", "input": ["a", "b"]}]
    summary = ledger.summary(today(settings))
    assert summary["by_model"]["text-embedding-3-small"]["prompt_tokens"] == 8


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
    assert ledger.summary(today(settings))["failed_calls"] == 1


def test_embed_without_usage_uses_estimate(settings: Settings, ledger: UsageLedger) -> None:
    response = SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[0.5])], usage=None)
    make_client(settings, ledger, FakeClient(embeddings=response)).embed(["abcdef"], purpose="m")
    assert ledger.summary(today(settings))["prompt_tokens"] == 2
