"""Tests for landed_agent.logging_setup. Every fake secret is assembled at runtime."""

from __future__ import annotations

import io
import logging
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from rich.logging import RichHandler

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


# Phone numbers are assembled at runtime (the privacy gate rejects literal real-looking ones).
_CN = "138" + "1234" + "5678"


@pytest.mark.parametrize(
    "phone",
    [
        "+1 (555) 010-0142",
        "(555) 010-0142",
        "555-010-0142",
        "555.010.0142",
        "+15550100142",
        "555" + "0123456",  # bare 10-digit NANP
        "+44 20 " + "7946 0958",  # international formats
        "+86 138 " + "0013 8000",
        "+86" + _CN,
        _CN,  # CN mobile, contiguous and grouped 3-4-4
        _CN[:3] + "-" + _CN[3:7] + "-" + _CN[7:],
        _CN[:3] + " " + _CN[3:7] + " " + _CN[7:],
        _CN[:3] + "." + _CN[3:7] + "." + _CN[7:],
        "020 " + "7946 " + "0958",  # UK national
        "06 12 " + "34 56 78",  # FR national
        "06.12." + "34.56.78",
        "030 " + "1234 " + "5678",  # DE national
    ],
)
def test_redacts_phones(phone: str) -> None:
    assert redact(f"call {phone} now") == "call <phone> now"
    assert redact(f"tel:{phone}") == "tel:<phone>"


def test_redacts_phones_glued_to_chinese_text() -> None:
    assert redact(f"手机{_CN}联系我") == "手机<phone>联系我"
    assert redact(f"电话：{_CN}。") == "电话：<phone>。"


@pytest.mark.parametrize(
    "text",
    [
        "2026-12-19 10:22:33",
        "2026-12-19T10:22:33Z",
        "2026-12-19T10:22:33.123456+08:00",
        "19.12.2026 and 2026/12/19",
        "job 20261218 scored 92",
        "tailspin-payments-senior-backend-engineer-20261210",
        "acme-staff-engineer-20261210-2",
        "epoch 1734567890",
        "epoch ms 1734567890123",
        "version 1.0.0a0, openai 3.74.1, build 2026.12.19",
        "thread 18c9f3a2b10e4d12",
        "commit " + "4f2a9c1e" * 5,
        "commit 2718281828abcdef",
        "uuid 123e4567-e89b-12d3-a456-" + "426614174000",
        "cost $0.0042 for 1,234 tokens",
        "in 123456 / out 7890 tokens, total 1,234,567",
        "spent $1234567890.12 today",
        "port 127.0.0.1:9222",
        "listening on localhost:8080",
        "ip 192.168.100.200",
        "window 10:00-12:00",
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
    assert isinstance(handler, RichHandler)


# ── registered secret values ─────────────────────────────────────────────────────────────────


def _uuid_like() -> str:
    """An Exa-style key (a UUID), assembled at runtime."""
    return "-".join(["9c1d2e3f", "4a5b", "4c6d", "8e7f", "0a1b2c3d4e5f"])


def test_registered_values_are_redacted() -> None:
    value = _uuid_like()
    assert redact(f"key={value}") == f"key={value}"  # no pattern covers a bare UUID
    logging_setup.register_secrets(value, None, "", "short")
    assert redact(f"key={value}") == "key=<secret>"
    assert redact("short words stay") == "short words stay"  # < 8 chars ignored
    logging_setup.clear_registered_secrets()
    assert redact(f"key={value}") == f"key={value}"


def test_google_client_secret_is_redacted() -> None:
    value = "GOC" + "SPX-" + ALNUM * 2
    assert redact(f"client_secret {value}") == "client_secret <secret>"


def test_configure_logging_registers_settings_secrets(
    clean_root: logging.Logger, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from landed_agent.config import reset_settings_cache

    exa_key = _uuid_like()
    hook = "https://example.com/" + "hooks/" + ALNUM * 2
    monkeypatch.setenv("EXA_API_KEY", exa_key)
    monkeypatch.setenv("SLACK_WEBHOOK_URL", hook)
    monkeypatch.setenv("LANDED_HOME", str(tmp_path))
    reset_settings_cache()
    log_file = tmp_path / "landed.log"
    configure_logging(log_file=log_file)
    logging.getLogger("landed_agent.test").warning("exa %s hook %s", exa_key, hook)
    for handler in _landed_handlers(clean_root):
        handler.flush()
    content = log_file.read_text(encoding="utf-8")
    assert exa_key not in content
    assert hook not in content
    assert "exa <secret> hook <secret>" in content


def test_configure_logging_survives_bad_settings(
    clean_root: logging.Logger, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from landed_agent.config import reset_settings_cache

    monkeypatch.setenv("LANDED_HOME", str(tmp_path))
    monkeypatch.setenv("LANDED_TIMEZONE", "Not/A_Zone")
    reset_settings_cache()
    configure_logging(log_file=tmp_path / "landed.log")
    assert len(_landed_handlers(clean_root)) == 2
    assert redact("sk-" + ALNUM * 3) == "<secret>"  # patterns still apply
