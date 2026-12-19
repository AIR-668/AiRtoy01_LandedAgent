"""Logging configuration with PII / secret redaction.

Every handler installed by :func:`configure_logging` carries a :class:`RedactingFilter`, so log
lines never contain email addresses, phone numbers, US SSNs, messenger accounts (WeChat, QQ,
Telegram), API keys, tokens or webhook URLs, no matter which library emitted them.
"""

from __future__ import annotations

import logging
import re
import sys
from pathlib import Path
from typing import TextIO

from pydantic import SecretStr
from rich.logging import RichHandler

__all__ = [
    "RedactingFilter",
    "clear_registered_secrets",
    "configure_logging",
    "redact",
    "register_secrets",
]

EMAIL = "<email>"
PHONE = "<phone>"
SSN = "<ssn>"
HANDLE = "<handle>"
SECRET = "<secret>"  # noqa: S105 - placeholder text, not a credential

_URL_TAIL = r"[^\s\"'<>)\]]+"

# Order matters: whole secret-bearing URLs first, then tokens, then emails, then phone numbers
# (a Telegram bot token or a key could otherwise be half-eaten by the phone pattern).
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Slack / Discord / Feishu (Lark) incoming-webhook URLs: the path is the credential.
    re.compile(r"https?://hooks\.slack\.com/(?:services|workflows|triggers)/" + _URL_TAIL),
    re.compile(
        r"https?://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/" + _URL_TAIL,
    ),
    re.compile(
        r"https?://open\.(?:feishu\.cn|larksuite\.com)/open-apis/bot/v2/hook/" + _URL_TAIL,
    ),
    # OpenAI-style keys: sk-..., sk-proj-...
    re.compile(r"(?<![\w-])sk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{16,}"),
    # GitHub tokens.
    re.compile(r"(?<!\w)(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
    re.compile(r"(?<!\w)github_pat_[A-Za-z0-9_]{20,}"),
    # Slack tokens.
    re.compile(r"(?<!\w)xox[abprs]-[A-Za-z0-9-]{10,}"),
    # Telegram bot token (may sit inside https://api.telegram.org/bot<token>/...).
    re.compile(r"(?<!\d)\d{8,10}:[\w-]{35}(?![\w-])"),
    # Google OAuth access / refresh tokens.
    re.compile(r"(?<![\w.])ya29\.[A-Za-z0-9._-]{10,}"),
    re.compile(r"(?<![\w/])1//[A-Za-z0-9_-]{20,}"),
    # Tavily keys.
    re.compile(r"(?<![\w-])tvly-[A-Za-z0-9_-]{16,}"),
    # Google OAuth client secrets (credentials.json, Stage 5).
    re.compile(r"(?<![\w-])GOCSPX-[A-Za-z0-9_-]{20,}"),
)

_BEARER = re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]{8,}")

_EMAIL_RE = re.compile(r"(?<![\w.%+-])[\w.%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")

# Phone numbers. Each pattern only proposes candidates; _phone_sub keeps those with 10–15
# digits that are not IPv4 addresses. Lookarounds keep dates (2026-12-19), ISO timestamps,
# versions, ports, hex digests, job IDs (…-20261210), token counts and $ amounts untouched.
# Not glued to a word, version, amount or job ID, nor to "hh:" of a time ("tel:" is fine).
_NOT_BEFORE = r"(?<![\w+.$-])(?<!\d:)"
_NOT_AFTER = r"(?![\w:]|[.,-]\d)"  # not followed by more of a date / version / time
# re.ASCII: \w means [A-Za-z0-9_], so numbers glued to CJK text (手机 + digits) still match.
_PHONE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # International / E.164: "+", country code, then digit groups (optional separators)
    re.compile(
        r"(?<![\w+])\+\d{1,3}[\s.-]?(?:\(\d{1,4}\)|\d{1,4})(?:[\s.-]?\d{2,5}){1,4}(?![\w:])",
        re.ASCII,
    ),
    # North America with separators: 3-3-4 digits, area code optionally in parentheses
    re.compile(_NOT_BEFORE + r"\(?\d{3}\)?[\s.-]?\d{3}[\s.-]\d{4}" + _NOT_AFTER, re.ASCII),
    # Chinese mobile: 1[3-9] + 9 digits, contiguous or grouped 3-4-4
    re.compile(_NOT_BEFORE + r"1[3-9]\d(?:[\s.-]?\d{4}){2}" + _NOT_AFTER, re.ASCII),
    # Generic: 3–6 groups of 2–5 digits split by space / dot / dash (European formats)
    re.compile(_NOT_BEFORE + r"\d{2,5}(?:[\s.-]\d{2,5}){2,5}" + _NOT_AFTER, re.ASCII),
    # Bare 10-digit North American number (area code starts 2–9, so epoch seconds don't match)
    re.compile(_NOT_BEFORE + r"[2-9]\d{9}(?![\w:.,])", re.ASCII),
)
_IPV4 = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}", re.ASCII)
# US Social Security numbers: AAA-GG-SSSS without the never-issued 000 / 666 / 9xx areas, 00
# groups or 0000 serials. Dates (2026-12-19) are 4-2-2 and never match.
_SSN_RE = re.compile(
    r"(?<![\w+.$-])(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?![\w-]|[.,]\d)", re.ASCII
)
# A 7-digit local number (555-0123, 555 0123): the exchange starts with 2–9 and the two groups
# are split by one dash or space. Not glued to a word, an amount (¥ $ € £), a version, a job ID,
# a path or "hh:" of a time; not followed by more digits of a date, a time or a percentage.
_LOCAL_PHONE_RE = re.compile(
    r"(?<![\w+.$¥€£#/-])(?<!\d:)[2-9]\d{2}[ -]\d{4}(?![\w:%/]|[.,-]\d)", re.ASCII
)
# ... unless it reads as a range (the second group has no leading 0 and is larger than the first)
# with a unit after it or a salary word before it: "300-5000元", "800-1500 美元", "300-5000 per
# month", "503 2048 bytes", "501-1000 employees", "501-1000人", "月薪 800-1500", "salary: 300-5000".
# One-character units count only when they touch the number (a touching k / w never matches
# _LOCAL_PHONE_RE at all; 万 / 千 / 人 here), so "555-2345 K. Lee", "555-2345 万先生" and
# "555-2345人力资源部" stay phone numbers; no time words (hours, days) or "pay", which sit next to
# phone numbers on contact lines.
_UNIT_AFTER = re.compile(
    r"(?:[万千]|人(?![\u4e00-\u9fff])|人(?:以上|以下|左右|规模|团队))"
    r"|[ \t]?(?:[元块刀円]|美元|美金|欧元|英镑|港币|港元|日元|人民币|字节"
    r"|/(?:月|年|天|周|小时)|(?i:/(?:h|hr|mo|month|yr|year|day|week)(?![A-Za-z]))"
    r"|(?i:usd|rmb|cny|hkd|eur|gbp|jpy|dollars?|yuan|per|a\s+(?:month|year)|bytes?|kb|mb|gb"
    r"|employees?)(?![A-Za-z]))"
)
_SALARY_BEFORE = re.compile(
    r"(?:薪资|薪水|月薪|年薪|底薪|时薪|日薪|工资|预算"
    r"|(?i:salary|wages?|compensation|budget|pay\s+(?:range|band)))[ \t]*[:：]?[ \t]*\Z"
)
_LOCAL_GROUPS = re.compile(r"(\d{3})[ -](\d{4})", re.ASCII)


# Messenger accounts. The label stays ("微信：<handle>"); only the account is replaced.
_HANDLE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # WeChat internal IDs, anywhere.
    re.compile(r"(?<![A-Za-z0-9_])wxid_[A-Za-z0-9_-]{4,}"),
    # 微信：xxx / 微信号: xxx / WeChat ID: xxx / VX：xxx (the account starts with an ASCII
    # letter or digit, so "微信：同手机号" is left alone).
    re.compile(
        r"(?P<label>(?:微信号?|(?<![A-Za-z])(?:WeChat|Weixin|VX|WX)(?:\s*ID)?)\s*[：:]\s*)"
        r"[A-Za-z0-9][-_A-Za-z0-9]{3,40}",
        re.IGNORECASE,
    ),
    # QQ：12345678 / QQ号 12345678 / QQ群：… (5–11 digits, so "QQ 2026" stays a year).
    # (\s*(?:[：:]\s*)? rather than \s*[：:]?\s*: two adjacent \s* backtrack quadratically.)
    re.compile(r"(?P<label>(?<![A-Za-z])QQ(?:号|群)?\s*(?:[：:]\s*)?)[1-9]\d{4,10}(?!\d)"),
    # Telegram: an @handle right after 「Telegram」 / 「TG」 / 「电报」, and t.me links.
    re.compile(
        r"(?P<label>(?<![A-Za-z])(?:Telegram|TG|电报)(?:\s*(?:ID|账号|号))?\s*(?:[：:]\s*)?)"
        r"@[A-Za-z][A-Za-z0-9_]{3,31}(?![A-Za-z0-9_])",
        re.IGNORECASE,
    ),
    re.compile(r"(?<![\w.])t\.me/(?:\+|joinchat/)?[A-Za-z0-9_-]{5,}"),
)

_MIN_PHONE_DIGITS = 10
_MAX_PHONE_DIGITS = 15
_MIN_REGISTERED_LEN = 8
_registered_secrets: set[str] = set()


def _phone_sub(match: re.Match[str]) -> str:
    candidate = match.group(0)
    digits = sum(ch.isdigit() for ch in candidate)
    if _MIN_PHONE_DIGITS <= digits <= _MAX_PHONE_DIGITS and not _IPV4.fullmatch(candidate):
        return PHONE
    return candidate


def _local_phone_sub(match: re.Match[str]) -> str:
    """``<phone>`` unless the 3+4 digits are a range with a unit or a salary word next to it."""
    groups = _LOCAL_GROUPS.fullmatch(match.group(0))
    low, high = (groups.group(1), groups.group(2)) if groups else ("", "0")
    is_range = not high.startswith("0") and int(high) > int(low or 0)
    text = match.string
    if is_range and (
        _UNIT_AFTER.match(text, match.end())
        or _SALARY_BEFORE.search(text, max(0, match.start() - 16), match.start())
    ):
        return match.group(0)
    return PHONE


def _handle_sub(match: re.Match[str]) -> str:
    label = match.groupdict().get("label") or ""
    return f"{label}{HANDLE}"


def register_secrets(*values: str | None) -> None:
    """Redact these exact values everywhere from now on (configured keys, client secrets…).

    Values shorter than 8 characters are ignored so ordinary words are never redacted.
    """
    for value in values:
        if value and len(value.strip()) >= _MIN_REGISTERED_LEN:
            _registered_secrets.add(value.strip())


def clear_registered_secrets() -> None:
    """Forget every value passed to :func:`register_secrets` (tests)."""
    _registered_secrets.clear()


def _register_settings_secrets() -> None:
    """Register the value of every ``SecretStr`` setting; silently skip unloadable settings."""
    try:
        from landed_agent.config import get_settings  # noqa: PLC0415 - config imports ui → us

        settings = get_settings()
    except Exception:  # invalid .env: the command itself will report it
        logging.getLogger(__name__).debug("Settings unavailable; no secret values registered.")
        return
    for name in type(settings).model_fields:
        value = getattr(settings, name)
        if isinstance(value, SecretStr):
            register_secrets(value.get_secret_value())


def redact(text: str) -> str:
    """Replace emails, phone numbers, IDs, messenger accounts and keys/tokens with placeholders.

    Emails become ``<email>``; phone numbers (international, North American, Chinese mobile,
    European, 7-digit local such as ``555-0123``) ``<phone>``; US SSNs ``<ssn>``; WeChat
    (``wxid_…``, ``微信：…``), QQ (``QQ：…``) and Telegram (``@handle`` after 「Telegram」 / 「TG」,
    ``t.me/…``) accounts ``<handle>`` (the label is kept). Registered secret values (see
    :func:`register_secrets`) and every secret family (OpenAI, GitHub, Slack, Telegram, Google,
    Tavily, ``Bearer`` tokens, Slack/Discord/Feishu webhook URLs) become ``<secret>``. Dates,
    times, versions, job IDs, amounts and ranges with a unit or a salary word (``300-5000元``,
    ``月薪 800-1500``, ``503 2048 bytes``) are left alone. Every pattern runs in linear time.
    """
    if not text:
        return text
    for value in sorted(_registered_secrets, key=len, reverse=True):
        text = text.replace(value, SECRET)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(SECRET, text)
    text = _BEARER.sub(lambda m: f"{m.group(1)} {SECRET}", text)
    text = _EMAIL_RE.sub(EMAIL, text)
    for pattern in _HANDLE_PATTERNS:
        text = pattern.sub(_handle_sub, text)
    text = _SSN_RE.sub(SSN, text)
    for pattern in _PHONE_PATTERNS:
        text = pattern.sub(_phone_sub, text)
    return _LOCAL_PHONE_RE.sub(_local_phone_sub, text)


class RedactingFilter(logging.Filter):
    """Logging filter that redacts the message, its ``args`` and any exception / stack text.

    The final message is rendered eagerly (``record.getMessage()``), redacted and stored back in
    ``record.msg`` with ``record.args`` cleared, so non-string arguments whose ``str()`` contains
    a secret are covered too. Exception tracebacks are pre-rendered into ``record.exc_text`` and
    ``exc_info`` is dropped, so no handler can re-render the raw exception message.
    """

    _formatter = logging.Formatter()

    def filter(self, record: logging.LogRecord) -> bool:
        """Redact ``record`` in place; always keeps the record."""
        try:
            message = record.getMessage()
        except Exception:  # malformed %-args: keep the raw template, never crash logging
            message = str(record.msg)
        record.msg = redact(message)
        record.args = None
        if record.exc_info:
            if not record.exc_text:
                record.exc_text = self._formatter.formatException(record.exc_info)
            record.exc_info = None
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        return True


class _LazyStderrHandler(logging.StreamHandler[TextIO]):
    """StreamHandler that always writes to the *current* ``sys.stderr``.

    Test runners swap ``sys.stderr``; binding the stream at emit time avoids writing into a
    closed buffer after the swap is undone.
    """

    def emit(self, record: logging.LogRecord) -> None:
        self.stream = sys.stderr
        super().emit(record)


_MARKER = "_landed_handler"
_NOISY_LIBRARIES = (
    "httpx",
    "httpx2",
    "httpcore",
    "openai",
    "urllib3",
    "asyncio",
    "googleapiclient",
)
_FILE_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def _mark(handler: logging.Handler) -> logging.Handler:
    setattr(handler, _MARKER, True)
    handler.addFilter(RedactingFilter())
    return handler


def configure_logging(*, verbose: bool = False, log_file: Path | None = None) -> None:
    """Install redacting log handlers on the root logger (idempotent).

    Args:
        verbose: Show ``landed_agent`` DEBUG logs on stderr (default: warnings and errors only).
        log_file: Also append INFO+ (DEBUG+ when verbose) logs to this file; parent directories
            are created.

    Third-party HTTP/SDK loggers are capped at WARNING even in verbose mode so request bodies
    (which may contain prompts) are never logged. The value of every configured secret setting
    is registered for redaction (skipped when the settings cannot be loaded).
    """
    _register_settings_secrets()
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _MARKER, False):
            root.removeHandler(handler)
            handler.close()

    console_level = logging.DEBUG if verbose else logging.WARNING
    stderr_handler: logging.Handler
    if sys.stderr.isatty():
        from landed_agent.ui import get_console  # noqa: PLC0415 - ui imports this module

        stderr_handler = RichHandler(
            console=get_console(stderr=True),
            show_path=verbose,
            show_time=verbose,
            markup=False,
            rich_tracebacks=False,
        )
    else:
        stderr_handler = _LazyStderrHandler()
        stderr_handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    stderr_handler.setLevel(console_level)
    root.addHandler(_mark(stderr_handler))

    if log_file is not None:
        log_file = log_file.expanduser()
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setFormatter(logging.Formatter(_FILE_FORMAT))
        file_handler.setLevel(logging.DEBUG if verbose else logging.INFO)
        root.addHandler(_mark(file_handler))

    if root.level == logging.NOTSET or root.level > logging.WARNING:
        root.setLevel(logging.WARNING)
    logging.getLogger("landed_agent").setLevel(logging.DEBUG if verbose else logging.INFO)
    for name in _NOISY_LIBRARIES:
        logging.getLogger(name).setLevel(logging.WARNING)
