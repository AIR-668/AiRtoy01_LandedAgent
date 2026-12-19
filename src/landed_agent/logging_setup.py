"""Logging configuration with PII / secret redaction.

Every handler installed by :func:`configure_logging` carries a :class:`RedactingFilter`, so log
lines never contain email addresses, phone numbers, API keys, tokens or webhook URLs, no matter
which library emitted them.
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
    """Replace emails, phone numbers and keys/tokens in ``text`` with placeholders.

    Emails become ``<email>``, phone numbers ``<phone>``; registered secret values (see
    :func:`register_secrets`) and every secret family (OpenAI, GitHub, Slack, Telegram, Google,
    Tavily, ``Bearer`` tokens, Slack/Discord/Feishu webhook URLs) become ``<secret>``.
    """
    if not text:
        return text
    for value in sorted(_registered_secrets, key=len, reverse=True):
        text = text.replace(value, SECRET)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(SECRET, text)
    text = _BEARER.sub(lambda m: f"{m.group(1)} {SECRET}", text)
    text = _EMAIL_RE.sub(EMAIL, text)
    for pattern in _PHONE_PATTERNS:
        text = pattern.sub(_phone_sub, text)
    return text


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
