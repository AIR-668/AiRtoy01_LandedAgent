"""Tests for landed_agent.logging_setup. Every fake secret is assembled at runtime."""

from __future__ import annotations

import io
import logging
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from landed_agent import logging_setup
from landed_agent.logging_setup import RedactingFilter, configure_logging, redact

ALNUM = "Ab1Cd2Ef3Gh4"


def _secrets() -> dict[str, str]:
    """One fake value per secret family (built at runtime, never literal)."""
    return {
        "openai": "sk-" + ALNUM * 3,
        "openai_project": "sk-" + "proj-" + ALNUM * 4,
        "github_classic": "gh" + "p_" + ALNUM * 3,
        "github_oauth": "gh" + "o_" + ALNUM * 3,
        "github_pat": "github" + "_pat_" + ALNUM * 3,
        "slack_token": "xo" + "xb-" + "1234567890-" + ALNUM,
        "slack_webhook": "https://hooks.slack.com/" + "services/T00/B00/" + ALNUM * 2,
        "discord_webhook": "https://discord.com/api/" + "webhooks/123456/" + ALNUM * 3,
        "feishu_webhook": "https://open.feishu.cn/open-apis/bot/v2/" + "hook/" + ALNUM * 3,
        "telegram": "123456789" + ":" + ("AAH" + ALNUM * 3)[:35],
        "google_access": "ya" + "29." + ALNUM * 3,
        "google_refresh": "1/" + "/" + ALNUM * 3,
        "tavily": "tv" + "ly-" + ALNUM * 2,
    }


@pytest.mark.parametrize("family", sorted(_secrets()))
def test_redacts_every_secret_family(family: str) -> None:
    value = _secrets()[family]
    out = redact(f"before {value} after")
    assert value not in out
    assert out == "before <secret> after"


def test_redacts_bearer_tokens() -> None:
    token = "eyJ" + ALNUM * 3
    assert redact(f"Authorization: Bearer {token}") == "Authorization: Bearer <secret>"
    assert redact(f"authorization: bearer {token}") == "authorization: bearer <secret>"


def test_redacts_telegram_token_inside_url() -> None:
    url = "https://api.telegram.org/bot" + _secrets()["telegram"] + "/sendMessage"
    assert redact(url) == "https://api.telegram.org/bot<secret>/sendMessage"


@pytest.mark.parametrize(
    "email",
    ["avery.lin@example.com", "first.last+tag@example.com", "UPPER_case@" + "EXAMPLE.com"],
)
def test_redacts_emails(email: str) -> None:
    assert redact(f"from {email}.") == "from <email>."


@pytest.mark.parametrize(
    "phone",
    [
        "+1 (555) 010-0142",
        "(555) 010-0142",
        "555-010-0142",
        "555.010.0142",
        "+15550100142",
        "+44 20 " + "7946 0958",  # assembled: international formats
        "+86 138 " + "0013 8000",
    ],
)
def test_redacts_phones(phone: str) -> None:
    assert redact(f"call {phone} now") == "call <phone> now"


@pytest.mark.parametrize(
    "text",
    [
        "2026-12-19 10:22:33",
        "job 20261218 scored 92",
        "epoch 1734567890",
        "version 1.0.0a0",
        "thread 18c9f3a2b10e4d12",
        "cost $0.0042 for 1,234 tokens",
        "port 127.0.0.1:9222",
        "+12345",
    ],
)
def test_leaves_ordinary_text_alone(text: str) -> None:
    assert redact(text) == text


def test_redact_empty() -> None:
    assert redact("") == ""


# ── filter ───────────────────────────────────────────────────────────────────────────────────


def _record(msg: str, *args: object, exc: bool = False) -> logging.LogRecord:
    exc_info = None
    if exc:
        try:
            raise RuntimeError("token " + _secrets()["openai"])
        except RuntimeError:
            exc_info = sys.exc_info()
    return logging.LogRecord("landed_agent.x", logging.WARNING, __file__, 1, msg, args, exc_info)


def test_filter_redacts_args_and_exception_text() -> None:
    secret = _secrets()["openai"]
    record = _record("user %s key %s obj %r", "avery@example.com", secret, {"k": secret}, exc=True)
    assert RedactingFilter().filter(record) is True
    formatted = logging.Formatter("%(message)s").format(record)
    assert secret not in formatted
    assert "avery@example.com" not in formatted
    assert "user <email> key <secret> obj {'k': '<secret>'}" in formatted
    assert "RuntimeError: token <secret>" in formatted
    assert record.args is None
    assert record.exc_info is None


def test_filter_handles_stack_info_and_bad_args() -> None:
    record = _record("broken %d", "not-a-number")
    record.stack_info = "Stack: avery@example.com"
    RedactingFilter().filter(record)
    assert record.msg == "broken %d"
    assert record.stack_info == "Stack: <email>"


# ── configure_logging ────────────────────────────────────────────────────────────────────────


@pytest.fixture
def clean_root() -> Iterator[logging.Logger]:
    root = logging.getLogger()
    saved_handlers, saved_level = list(root.handlers), root.level
    yield root
    for handler in list(root.handlers):
        if handler not in saved_handlers:
            root.removeHandler(handler)
            handler.close()
    root.setLevel(saved_level)


def _landed_handlers(root: logging.Logger) -> list[logging.Handler]:
    return [h for h in root.handlers if getattr(h, "_landed_handler", False)]


def test_configure_logging_is_idempotent_and_redacts(
    clean_root: logging.Logger, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    log_file = tmp_path / "logs" / "landed.log"
    configure_logging(log_file=log_file)
    configure_logging(log_file=log_file)
    handlers = _landed_handlers(clean_root)
    assert len(handlers) == 2
    assert all(any(isinstance(f, RedactingFilter) for f in h.filters) for h in handlers)

    fake_err = io.StringIO()
    monkeypatch.setattr(sys, "stderr", fake_err)
    log = logging.getLogger("landed_agent.test")
    log.info("info to file only %s", "avery@example.com")
    log.warning("key %s", _secrets()["openai"])
    for handler in handlers:
        handler.flush()
    content = log_file.read_text(encoding="utf-8")
    assert "info to file only <email>" in content
    assert "key <secret>" in content
    assert "key <secret>" in fake_err.getvalue()
    assert "info to file only" not in fake_err.getvalue()
    assert logging.getLogger("openai").level == logging.WARNING


def test_configure_logging_verbose_shows_debug(
    clean_root: logging.Logger, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_logging(verbose=True)
    fake_err = io.StringIO()
    monkeypatch.setattr(sys, "stderr", fake_err)
    logging.getLogger("landed_agent.test").debug("debug line")
    assert "debug line" in fake_err.getvalue()
    assert logging.getLogger("landed_agent").level == logging.DEBUG


def test_configure_logging_uses_rich_on_tty(
    clean_root: logging.Logger, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Tty(io.StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(sys, "stderr", _Tty())
    configure_logging()
    (handler,) = _landed_handlers(clean_root)
    assert isinstance(handler, logging_setup.RichHandler)
