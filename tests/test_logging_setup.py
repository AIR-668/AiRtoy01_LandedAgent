"""Tests for landed_agent.logging_setup. Every fake secret is assembled at runtime."""

from __future__ import annotations

import io
import logging
import sys
import time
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
        "port 192.0.2.1:8080",
        "listening on example.com:8080",
        "ip 198.51.100.200",
        "window 10:00-12:00",
        "+12345",
    ],
)
def test_leaves_ordinary_text_alone(text: str) -> None:
    assert redact(text) == text


def test_redact_empty() -> None:
    assert redact("") == ""


# ── 7-digit local numbers, SSNs, messenger accounts (Stage 9, known issue #10) ───────────────

_SSN = "123" + "-45-" + "6789"  # the well-known specimen number, assembled at runtime


@pytest.mark.parametrize("phone", ["555-0123", "555 0123", "555-0199"])
def test_redacts_seven_digit_local_phones(phone: str) -> None:
    assert redact(f"call {phone} now") == "call <phone> now"
    assert redact(f"tel:{phone}") == "tel:<phone>"
    assert redact(f"电话{phone}联系") == "电话<phone>联系"
    assert redact(f"({phone})") == "(<phone>)"


def test_redacts_us_ssns() -> None:
    assert redact(f"SSN {_SSN}.") == "SSN <ssn>."
    assert redact(f"ssn:{_SSN}") == "ssn:<ssn>"
    # Never-issued numbers (area 000 / 666 / 9xx, group 00, serial 0000) are not SSNs; the
    # privacy check would read some of these shapes as phone numbers.
    never_issued = (
        "000-12-3456",  # privacy-allow
        "666-12-3456",  # privacy-allow
        "912-34-5678",  # privacy-allow
        "123-00-4567",  # privacy-allow
        "123-45-0000",  # privacy-allow
    )
    for text in never_issued:
        assert redact(text) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("微信：avery_lin2026", "微信：<handle>"),
        ("微信号: wx-avery-01", "微信号: <handle>"),
        ("WeChat ID: avery-lin", "WeChat ID: <handle>"),
        ("vx：avery2026", "vx：<handle>"),
        ("加我 wxid_ab12cd34ef 聊", "加我 <handle> 聊"),
        ("QQ：12345678", "QQ：<handle>"),
        ("QQ号 123456789，晚上在线", "QQ号 <handle>，晚上在线"),
        ("Telegram: @avery_lin", "Telegram: <handle>"),
        ("TG @avery_lin2026", "TG <handle>"),
        ("tg：@averylin", "tg：<handle>"),
        ("电报 @avery_lin", "电报 <handle>"),
        ("https://t.me/avery_lin", "https://<handle>"),
    ],
)
def test_redacts_messenger_accounts(text: str, expected: str) -> None:
    assert redact(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "2026-12-19",
        "on 2026-12-19 at 10:22",
        "2026-W51",
        "2026-W51-5",
        "acme-backend-20261219",
        "northwind-staff-engineer-20261219-2",
        "$555-0123 budget",
        "¥300-5000 per month",
        "salary 120-1500k",
        "range 100-2000 employees",
        "v2.555-0123",
        "build 2026.12.19",
        "release 2.15.1234",
        "window 10:00-12:00",
        "at 12:30 1000 tokens",
        "progress 555-0123% done",
        "path /tmp/555-0123",
        "issue #555-0123",
        "id 555-01234",
        "QQ 2026",
        "QQ音乐",
        "微信支付",
        "微信：同手机号",
        "Telegram notifications are on",
        "TG 2026 kickoff",
        "Telegram chat id is set",
        "contact @avery_lin on Slack",
        # ranges and counts with a unit after them or a salary word before them
        "300-5000元",
        "月薪 800-1500 美元",
        "salary 300-5000 per month",
        "HTTP 503 2048 bytes",
        "501-1000 employees",
        "规模 501-1000人",
        "预算 300-5000 万",
        "月薪 800-1500",
        "salary: 300-5000",
        "Salary：300-5000",
        "pay 300-5000 USD",
    ],
)
def test_new_patterns_leave_ordinary_text_alone(text: str) -> None:
    assert redact(text) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("拨打 555-0123 转人工", "拨打 <phone> 转人工"),
        ("电话 555-0123人工服务", "电话 <phone>人工服务"),
        ("薪资面议，电话 555-0123", "薪资面议，电话 <phone>"),
        ("call 555-0123 / 555-0199 now", "call <phone> / <phone> now"),
        # review round 2: contact lines the unit / salary guard used to let through
        ("Phone: 555-0123 Hours: 9-5", "Phone: <phone> Hours: 9-5"),
        ("Recruiter: 555-0123 W. Zhang", "Recruiter: <phone> W. Zhang"),
        ("Call 555-0123 K. Lee", "Call <phone> K. Lee"),
        ("电话555-0123人力资源部", "电话<phone>人力资源部"),
        ("电话 555-0123 万先生", "电话 <phone> 万先生"),
        ("Apple Pay: 555-0123", "Apple Pay: <phone>"),
        ("Tel 555-0123 days only", "Tel <phone> days only"),
    ],
)
def test_unit_guard_keeps_phone_numbers_redacted(text: str, expected: str) -> None:
    assert redact(text) == expected


# A local number whose second group is larger than the first (it could read as a range), built
# at runtime: only a unit touching it or a salary word before it keeps it as text.
_RANGE_LIKE = "555-" + "2345"


@pytest.mark.parametrize(
    "template",
    [
        "Phone: {n} Hours: 9-5",
        "Recruiter: {n} W. Zhang",
        "Call {n} K. Lee",
        "电话{n}人力资源部",
        "电话 {n} 万先生",
        "Apple Pay: {n}",
        "Tel {n} days only",
        "Tel {n} Ms. Lee",
    ],
)
def test_range_shaped_phone_numbers_are_still_redacted(template: str) -> None:
    assert redact(template.format(n=_RANGE_LIKE)) == template.format(n="<phone>")


def test_only_ranges_keep_their_unit_guard() -> None:
    # The second group must be larger than the first and must not start with 0.
    assert redact("555-0199元") == "<phone>元"
    assert redact("月薪 800-0500") == "月薪 <phone>"
    assert redact("800-0799 employees") == "<phone> employees"
    assert redact("预算 900-0800") == "预算 <phone>"
    assert redact("月薪 800-1500") == "月薪 800-1500"


@pytest.mark.parametrize(
    "label", ["QQ", "QQ号", "TG", "Telegram", "Telegram ID", "电报", "微信", "WeChat ID", "VX"]
)
@pytest.mark.parametrize("filler", [" ", "\n", "\t"])
def test_redact_is_linear_on_adversarial_whitespace(label: str, filler: str) -> None:
    # Untrusted page text reaches redact (scraper_intel logs, /prep's personal-data filter).
    text = label + filler * 50_000 + "x"
    started = time.perf_counter()
    assert redact(text) == text
    assert time.perf_counter() - started < 0.5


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
