"""Read-only Gmail client (INTERFACES §6, ADR 0003).

Iron rule 3 lives here: the only OAuth scope ever requested is ``gmail.readonly`` and the only
API calls made are ``users().messages().list`` and ``users().messages().get`` with
``format="metadata"`` and an explicit ``metadataHeaders`` list, so message bodies are never
downloaded, plus ``users().getProfile`` (the mailbox address, shown masked so the user can check
which account was authorised). Nothing in this package sends, deletes, labels, archives or marks
mail.

* **OAuth.** :func:`authorize` runs Google's Desktop ("installed app") flow on a random local port
  and writes ``token.json`` atomically with mode 600. :func:`load_credentials` refuses tokens that
  carry any other scope, repairs a group/world-readable token file (with a warning) and refreshes
  an expired access token.
* **Reading.** :class:`GmailReader` wraps an injectable ``googleapiclient`` service: paging, a small
  rate limit, and exponential back-off on 429 / 5xx / rate-limit 403s (tenacity).
* **Offline.** :class:`FixtureReader` serves recorded messages through the same ``list_ids`` /
  ``get`` calls, so ``landed gmail sync --fixture`` and the tests never touch the network.
* **Privacy.** Subjects, snippets and addresses are never logged at INFO; every record of this
  module also passes the redaction filter.

Google API facts used here are verified against the installed sources (LIBRARY_APIS §9):
``InstalledAppFlow.run_local_server(port=0, open_browser=..., timeout_seconds=..., **kwargs)``
forwards ``kwargs`` to ``authorization_url`` (which already defaults ``access_type="offline"``);
``Credentials.from_authorized_user_info(info, scopes)`` ignores the stored scopes when ``scopes``
is given (so they are checked here first); ``build(..., static_discovery=None)`` uses the bundled
discovery document (no network); ``messages.list`` accepts ``maxResults`` ≤ 500 and drops
``None`` arguments; ``HttpError.resp.status`` is the HTTP status.
"""

from __future__ import annotations

import contextlib
import email.header
import email.utils
import html
import json
import logging
import os
import re
import stat
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from tenacity import RetryCallState, Retrying, retry_if_exception, stop_after_attempt
from tenacity.wait import wait_exponential

from landed_agent.config import Settings
from landed_agent.errors import (
    ConfigError,
    ExternalServiceError,
    LandedError,
    MissingCredentialError,
    SchemaValidationError,
)
from landed_agent.logging_setup import RedactingFilter
from landed_agent.schemas import single_line

__all__ = [
    "ATS_SENDER_DOMAINS",
    "JOB_BOARD_DOMAINS",
    "MAX_PER_QUERY",
    "METADATA_HEADERS",
    "PROMOTIONS_LABEL",
    "SCOPES",
    "SETUP_COMMAND",
    "USER_GUIDE_REF",
    "CredentialStatus",
    "EmailMessage",
    "FixtureReader",
    "GmailReader",
    "MessageSource",
    "authorize",
    "build_queries",
    "check_client_secrets",
    "credential_status",
    "domain_matches",
    "fold_quotes",
    "get_reader",
    "load_credentials",
    "load_messages",
    "mask_email",
    "parse_message",
    "secure_token_file",
    "write_token",
]

logger = logging.getLogger(__name__)
logger.addFilter(RedactingFilter())

#: The one and only OAuth scope Landed Agent ever requests (iron rule 3).
SCOPES: tuple[str, ...] = ("https://www.googleapis.com/auth/gmail.readonly",)

#: Job boards: they send many alerts, so their query terms go into a query of their own.
JOB_BOARD_DOMAINS: frozenset[str] = frozenset(
    {"linkedin.com", "indeed.com", "wellfound.com", "glassdoor.com", "ziprecruiter.com"}
)

#: Applicant-tracking, assessment and interview platforms that send mail for employers.
ATS_SENDER_DOMAINS: frozenset[str] = frozenset(
    {
        # applicant tracking systems
        "greenhouse.io",
        "greenhouse-mail.io",
        "lever.co",
        "hire.lever.co",
        "myworkday.com",
        "workday.com",
        "myworkdayjobs.com",
        "ashbyhq.com",
        "smartrecruiters.com",
        "icims.com",
        "jobvite.com",
        "taleo.net",
        "successfactors.com",
        "bamboohr.com",
        "workable.com",
        "recruitee.com",
        "teamtailor.com",
        # assessment and interview platforms
        "hackerrank.com",
        "hackerrankforwork.com",
        "codesignal.com",
        "codility.com",
        "coderpad.io",
        "karat.com",
        "hirevue.com",
        "testgorilla.com",
        # job boards
        *JOB_BOARD_DOMAINS,
    }
)

#: Headers fetched with ``format="metadata"``; the body is never downloaded.
METADATA_HEADERS: tuple[str, ...] = ("From", "Subject", "Date")

TOKEN_MODE = 0o600
#: Message IDs read per query; a query that hits it is reported (older mail is not read).
MAX_PER_QUERY = 200
#: Gmail's Promotions tab: excluded from every query and dropped by the pre-filter.
PROMOTIONS_LABEL = "CATEGORY_PROMOTIONS"
_NOT_PROMOTIONS = "-category:promotions"
LIST_PAGE_MAX = 500  # messages.list maxResults upper bound (discovery document)
DEFAULT_PAGE_SIZE = 100
DEFAULT_MIN_INTERVAL_S = 0.05  # ≤ 20 requests/s, far below the per-user quota
OAUTH_TIMEOUT_S = 300
#: Where the OAuth redirect server listens: this machine only (never a LAN address).
OAUTH_REDIRECT_HOST = "localhost"
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
_HTTP_UNAUTHORIZED = 401
_HTTP_FORBIDDEN = 403
_RATE_LIMIT_REASONS = ("ratelimitexceeded", "userratelimitexceeded", "quotaexceeded")
_SUBJECT_MAX = 300
_SNIPPET_MAX = 600
_SENDER_MAX = 200
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
#: ’ ‘ ʼ ′ ‛ → ' and “ ” „ ″ ‟ → " (see :attr:`EmailMessage.text`)
_QUOTE_FOLD = str.maketrans(
    {
        **dict.fromkeys("\u2019\u2018\u02bc\u2032\u201b", "'"),
        **dict.fromkeys("\u201c\u201d\u201e\u2033\u201f", '"'),
    }
)
_DOMAIN_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_DOMAIN_RE = re.compile(rf"(?:{_DOMAIN_LABEL}\.)*{_DOMAIN_LABEL}")
_DOMAIN_MAX = 253
_QUERY_UNSAFE = re.compile(r'["(){}\[\]\\]')
_EXPIRY_SKEW = timedelta(minutes=5)
#: Where the OAuth set-up is explained (the deploy guide's credentials appendix).
USER_GUIDE_REF = "docs/DEPLOY_GUIDE.md「附录 B 配置凭证」"
SETUP_COMMAND = "landed setup gmail"
_SETUP_FIX = f"运行 `{SETUP_COMMAND}` 重新授权（步骤见 {USER_GUIDE_REF}）。"
_GMAIL_TITLE = "无法读取 Gmail"


# ── messages ────────────────────────────────────────────────────────────────────────────────


_MASK_DOMAIN_RE = re.compile(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,63}")
_MASK_DOMAIN_MAX = 253  # longest DNS name
_MASK_SHORT, _MASK_LONG = 3, 8  # local-part lengths where 1+1 / 2+2 characters are shown


def mask_email(address: str) -> str:
    """``chloe.lee@example.com`` → ``ch…ee@example.com``: enough to tell accounts apart.

    At most about a third of the local part is shown (first character only below 3 characters,
    1 + 1 below 8, 2 + 2 from 8); anything that is not ``local@hostname`` becomes ``…``.
    """
    local, sep, domain = single_line(address).strip().rpartition("@")
    if (
        not sep
        or not local
        or len(domain) > _MASK_DOMAIN_MAX
        or not _MASK_DOMAIN_RE.fullmatch(domain)
    ):
        return "…"
    if len(local) < _MASK_SHORT:
        shown = f"{local[0]}…"
    elif len(local) < _MASK_LONG:
        shown = f"{local[0]}…{local[-1]}"
    else:
        shown = f"{local[:2]}…{local[-2:]}"
    return f"{shown}@{domain.lower()}"


def _clip(text: str, limit: int) -> str:
    text = single_line(text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _decode_header(value: str) -> str:
    """Decode RFC 2047 words (``=?utf-8?…?=``) when Gmail left any in a header value."""
    if "=?" not in value:
        return value
    try:
        return str(email.header.make_header(email.header.decode_header(value)))
    except (ValueError, LookupError, UnicodeError):  # malformed encoded word: keep it raw
        return value


def _clean_domain(value: str) -> str:
    """``value`` as a lower-case ASCII host name, or ``""`` when it is not one.

    A domain with any character outside ``a-z 0-9 . -`` (after lower-casing) is invalid as a
    whole, and an empty domain is no domain evidence: a zero-width space, a Cyrillic ``а`` or a
    full-width ``ａ`` must never turn a look-alike such as ``acme<U+200B>.com`` into the
    company's ``acme.com``. Characters are never deleted or normalised (NFKC would map
    full-width letters to ASCII), so such a domain cannot equal a company domain. One trailing
    root dot is dropped. The ASCII check comes before lower-casing: ``str.lower`` maps the
    Kelvin sign ``K`` (U+212A) to an ASCII ``k``.
    """
    raw = value.strip()
    if not raw.isascii():
        return ""
    raw = raw.lower()
    raw = raw.removesuffix(".") if raw.endswith(".") and not raw.endswith("..") else raw
    if not raw or len(raw) > _DOMAIN_MAX or not _DOMAIN_RE.fullmatch(raw):
        return ""
    return raw


def domain_matches(domain: str, candidates: Iterable[str]) -> str | None:
    """The candidate that ``domain`` equals or is a sub-domain of (``us.greenhouse-mail.io``)."""
    domain = _clean_domain(domain)
    if not domain:
        return None
    for candidate in candidates:
        cand = _clean_domain(candidate)
        if cand and (domain == cand or domain.endswith("." + cand)):
            return cand
    return None


class EmailMessage(BaseModel):
    """The metadata of one Gmail message (never the body).

    Every text field is collapsed to one line (control / bidi characters removed) and capped, so a
    crafted subject cannot forge Markdown structure wherever it is shown. ``sender_email`` and
    ``sender_domain`` are derived from ``sender`` when only a ``From`` value is given.
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    message_id: str
    thread_id: str
    sender: str = ""
    sender_email: str = ""
    sender_domain: str = ""
    subject: str = ""
    snippet: str = ""
    date: datetime
    labels: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _derive_sender(cls, data: Any) -> Any:
        if not isinstance(data, Mapping):
            return data
        values = dict(data)
        values.setdefault("thread_id", values.get("message_id"))
        sender = str(values.get("sender") or "")
        if not values.get("sender_email") and sender:
            name, addr = email.utils.parseaddr(sender)
            if "@" in addr:
                values["sender_email"] = addr
                values["sender"] = name or addr
        address = str(values.get("sender_email") or "")
        if not values.get("sender_domain") and "@" in address:
            values["sender_domain"] = address.rsplit("@", 1)[1]
        return values

    @field_validator("message_id", "thread_id", mode="before")
    @classmethod
    def _check_id(cls, value: Any) -> Any:
        if isinstance(value, int):
            value = str(value)
        if isinstance(value, str):
            value = value.strip()
            if not _ID_RE.match(value):
                msg = "Gmail message / thread ID 只能包含字母、数字、- 和 _"
                raise ValueError(msg)
        return value

    @field_validator("sender", mode="before")
    @classmethod
    def _sender(cls, value: Any) -> Any:
        return _clip(_decode_header(value), _SENDER_MAX) if isinstance(value, str) else value

    @field_validator("sender_email", mode="before")
    @classmethod
    def _address(cls, value: Any) -> Any:
        return _clip(value, 254).lower() if isinstance(value, str) else value

    @field_validator("sender_domain", mode="before")
    @classmethod
    def _domain(cls, value: Any) -> Any:
        return _clean_domain(value) if isinstance(value, str) else value

    @field_validator("subject", mode="before")
    @classmethod
    def _subject(cls, value: Any) -> Any:
        return _clip(_decode_header(value), _SUBJECT_MAX) if isinstance(value, str) else value

    @field_validator("snippet", mode="before")
    @classmethod
    def _snippet(cls, value: Any) -> Any:
        return _clip(value, _SNIPPET_MAX) if isinstance(value, str) else value

    @field_validator("date")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)

    @field_validator("labels", mode="before")
    @classmethod
    def _labels(cls, value: Any) -> Any:
        if value is None:
            return []
        if isinstance(value, list | tuple):
            return [single_line(str(item)) for item in value if str(item).strip()]
        return value

    @property
    def text(self) -> str:
        """Subject and snippet, the only text the classifier ever looks at.

        Curly apostrophes and quotes are folded to straight ones (one character for one, so
        offsets stay valid): ``html.unescape`` turns ``&rsquo;`` into ``’`` and every rule
        writes ``won't``.
        """
        return fold_quotes(f"{self.subject}\n{self.snippet}")


def fold_quotes(text: str) -> str:
    """``text`` with curly apostrophes and quotes made straight, one character for one
    ("O’Reilly" → "O'Reilly"); what :attr:`EmailMessage.text` does, for the other side of a
    comparison (company names from the vault)."""
    return text.translate(_QUOTE_FOLD)


def _message_date(raw: Mapping[str, Any], headers: Mapping[str, str]) -> datetime:
    internal = raw.get("internalDate")
    if internal is not None:
        with contextlib.suppress(TypeError, ValueError, OverflowError, OSError):
            return datetime.fromtimestamp(int(internal) / 1000, tz=UTC)
    header = headers.get("date", "")
    if header:
        with contextlib.suppress(TypeError, ValueError, IndexError):
            parsed = email.utils.parsedate_to_datetime(header)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return datetime.now(UTC)


def parse_message(raw: Mapping[str, Any]) -> EmailMessage:
    """Build an :class:`EmailMessage` from a ``messages.get(format="metadata")`` response.

    Uses ``id``, ``threadId``, ``labelIds``, ``snippet`` (HTML entities decoded), ``internalDate``
    (epoch ms as a string; the ``Date`` header is the fallback) and the ``From`` / ``Subject``
    headers of ``payload.headers``.
    """
    payload = raw.get("payload") or {}
    headers: dict[str, str] = {}
    for header in payload.get("headers") or []:
        if isinstance(header, Mapping) and isinstance(header.get("name"), str):
            headers[header["name"].lower()] = str(header.get("value") or "")
    sender_raw = _decode_header(headers.get("from", ""))
    name, address = email.utils.parseaddr(sender_raw)
    return EmailMessage(
        message_id=str(raw.get("id") or ""),
        thread_id=str(raw.get("threadId") or raw.get("id") or ""),
        sender=name or address or sender_raw,
        sender_email=address if "@" in address else "",
        subject=headers.get("subject", ""),
        snippet=html.unescape(str(raw.get("snippet") or "")),
        date=_message_date(raw, headers),
        labels=list(raw.get("labelIds") or []),
    )


def load_messages(path: Path) -> list[EmailMessage]:
    """Read recorded messages (``--fixture`` / ``gmail classify``) from a JSON file.

    The file holds a list (or ``{"messages": [...]}``) of either simplified
    :class:`EmailMessage` objects or raw ``messages.get`` responses (recognised by ``payload``).

    Raises:
        LandedError: the file does not exist.
        SchemaValidationError: it is not valid JSON or an item does not fit either shape.
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise LandedError(
            f"找不到邮件文件 `{path}`",
            why="`--fixture` 和 `landed gmail classify` 需要一个 JSON 邮件列表。",
            fix="检查路径是否写对；要读取真实邮件不需要这个文件：运行 `landed gmail sync --dry-run`"
            "（第一次使用先运行 `landed setup gmail`）。",
            code="file_not_found",
            title="找不到文件",
        ) from exc
    except json.JSONDecodeError as exc:
        raise SchemaValidationError(
            f"邮件文件不是合法的 JSON：{Path(path).name}",
            why=f"第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}",
            fix='修好 JSON 后重试（顶层是邮件列表或 `{"messages": [...]}`）；'
            "要读取真实邮件，运行 `landed gmail sync --dry-run`。",
        ) from exc
    items = data.get("messages") if isinstance(data, Mapping) else data
    if not isinstance(items, list):
        raise SchemaValidationError(
            f"邮件文件的结构不对：{Path(path).name}",
            why='顶层应该是邮件列表，或 `{"messages": [...]}`。',
            fix='把顶层改成邮件列表或 `{"messages": [...]}` 后重试；'
            "要读取真实邮件，运行 `landed gmail sync --dry-run`。",
        )
    messages: list[EmailMessage] = []
    for index, item in enumerate(items):
        try:
            if isinstance(item, Mapping) and "payload" in item:
                messages.append(parse_message(item))
            else:
                messages.append(EmailMessage.model_validate(item))
        except ValidationError as exc:
            first = exc.errors()[0]
            field = ".".join(str(part) for part in first.get("loc", ())) or "item"
            raise SchemaValidationError(
                f"邮件文件第 {index + 1} 封邮件的格式不对：{Path(path).name}",
                why=f"{field}：{first.get('msg', 'invalid')}",
                fix="每封邮件至少要有 message_id 和 date（ISO 8601，如 `2026-12-19T09:30:00Z`），"
                "补上后重试。",
                details={"index": index, "field": field},
            ) from exc
    return messages


# ── token file ──────────────────────────────────────────────────────────────────────────────


def _fsync_dir(directory: Path) -> None:
    with contextlib.suppress(OSError):
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write_token(path: Path, text: str) -> None:
    """Write the OAuth token atomically; the file is mode 600 from the first byte.

    ``tempfile.mkstemp`` creates the temp file with mode 600 in the target directory; it is
    fsynced, chmod-ed to 600 again (umask-proof) and ``os.replace``-d over ``path``.

    Raises:
        ConfigError: the token could not be written (the old file, if any, is untouched).
    """
    path = Path(path)
    tmp: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        tmp = Path(name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.chmod(TOKEN_MODE)
        os.replace(tmp, path)  # noqa: PTH105 - explicit atomic rename
        tmp = None
    except OSError as exc:
        raise ConfigError(
            f"无法写入 Gmail 授权文件 `{path.name}`。",
            why=f"{type(exc).__name__}: {exc.strerror or exc}",
            fix=f"确认 `{path.parent}` 存在且有写权限，然后重新运行 `landed setup gmail`。",
            title="无法保存 Gmail 授权",
            details={"path": str(path)},
        ) from exc
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink()
    _fsync_dir(path.parent)


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def secure_token_file(path: Path) -> bool:
    """Make sure only the owner can read the token; return True when its mode had to be fixed.

    A token readable by the group or by others is chmod-ed to 600 and a warning is logged.
    On Windows this is skipped (always False, no warning).

    Raises:
        ConfigError: the mode is unsafe and cannot be fixed (e.g. the file belongs to another
            user), so the token is not loaded.
    """
    if sys.platform == "win32":
        # Windows has no group / other permission bits: st_mode is always 666 (444 when
        # read-only) and chmod only toggles the read-only flag, so the check would "fix" every
        # token and still protect nothing. Access is decided by the file's ACL, inherited from
        # its folder: a checkout inside the user's profile (C:\Users\<name>) is private to them.
        return False
    mode = _mode(path)
    if not mode & 0o077:
        return False
    try:
        path.chmod(TOKEN_MODE)
    except OSError as exc:
        raise ConfigError(
            f"Gmail 授权文件 `{path.name}` 其他用户也能读取，已拒绝使用。",
            why=f"文件权限是 {mode:o}，应为 600；自动修复失败（{type(exc).__name__}）。",
            fix=f"运行 `chmod 600 {path}`，或删除它后运行 `landed setup gmail` 重新授权。",
            title="Gmail 授权文件权限不安全",
            details={"path": str(path), "mode": f"{mode:o}"},
        ) from exc
    logger.warning(
        "Gmail token %s was readable by other users (mode %o); changed it to 600.", path.name, mode
    )
    return True


def _no_token_error(token_path: Path) -> MissingCredentialError:
    return MissingCredentialError(
        f"没有找到 Gmail 授权文件 `{token_path.name}`。",
        why="第一次使用需要在本机完成一次只读（gmail.readonly）的 Google 授权。",
        fix=f"运行 `{SETUP_COMMAND}`（步骤见 {USER_GUIDE_REF}）。",
        title=_GMAIL_TITLE,
        details={"token_path": str(token_path)},
    )


def _bad_token_error(token_path: Path, why: str) -> MissingCredentialError:
    return MissingCredentialError(
        f"Gmail 授权文件 `{token_path.name}` 无法使用。",
        why=why,
        fix=f"删除 `{token_path}` 后运行 `landed setup gmail` 重新授权。",
        title=_GMAIL_TITLE,
        details={"token_path": str(token_path)},
    )


def _read_token_info(token_path: Path) -> dict[str, Any]:
    try:
        info = json.loads(token_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _bad_token_error(
            token_path, f"文件不是合法的 JSON（{type(exc).__name__}）。"
        ) from exc
    if not isinstance(info, dict):
        raise _bad_token_error(token_path, "文件内容不是一个 JSON 对象。")
    return info


def _scope_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [part for part in value.split() if part]
    if isinstance(value, list | tuple | set | frozenset):
        return [str(part) for part in value if str(part).strip()]
    return []


def _extra_scopes(scopes: Iterable[str]) -> list[str]:
    return sorted(set(scopes) - set(SCOPES))


def _scope_error(extra: Sequence[str], where: str) -> ConfigError:
    return ConfigError(
        f"{where}包含只读以外的 Gmail 权限，已拒绝使用。",
        why="Landed Agent 只允许 gmail.readonly（铁律 3：Gmail 只读）；多余的权限："
        + "、".join(extra),
        fix="在 https://myaccount.google.com/permissions 撤销这个应用的访问权限，"
        "删除 token 文件，然后运行 `landed setup gmail`，只勾选 gmail.readonly。",
        title="Gmail 权限范围不是只读",
        details={"extra_scopes": list(extra)},
    )


def _google_credentials() -> Any:
    try:
        from google.oauth2.credentials import Credentials  # noqa: PLC0415 - optional extra
    except ImportError as exc:  # pragma: no cover - the dev environment has the extra
        raise _missing_extra() from exc
    return Credentials


def _missing_extra() -> ConfigError:
    return ConfigError(
        "没有安装 Gmail 相关依赖。",
        why="缺少可选依赖 `gmail`（google-api-python-client / google-auth-oauthlib）。",
        fix="运行 `uv sync --all-extras` 后重试。",
        code="missing_dependency",
        title="缺少依赖",
    )


def _class_names(exc: BaseException) -> set[str]:
    return {cls.__name__ for cls in type(exc).__mro__}


def load_credentials(token_path: Path, *, refresh: bool = True, request: Any = None) -> Any:
    """Load the saved OAuth token (``google.oauth2.credentials.Credentials``).

    The token file's mode is checked first (see :func:`secure_token_file`) and its stored scopes
    must be exactly ``gmail.readonly``. With ``refresh`` an expired access token is refreshed
    (``request`` defaults to ``google.auth.transport.requests.Request()``) and saved back.

    Raises:
        MissingCredentialError: no token, an unreadable token, or a refresh token that Google no
            longer accepts (apps in "Testing" status get refresh tokens that expire after 7
            days); ``fix`` is always ``landed setup gmail``.
        ConfigError: the token has other scopes, or its permissions cannot be made safe.
        ExternalServiceError: the refresh failed because Google could not be reached.
    """
    token_path = Path(token_path)
    if not token_path.is_file():
        raise _no_token_error(token_path)
    secure_token_file(token_path)
    info = _read_token_info(token_path)
    scopes = _scope_list(info.get("scopes"))
    if not scopes:
        raise MissingCredentialError(
            f"Gmail 授权文件 `{token_path.name}` 没有记录授权范围，已拒绝使用。",
            why="无法确认这个 token 只有只读权限（gmail.readonly）。",
            fix=f"重新运行 `{SETUP_COMMAND}`（会覆盖这个文件）。",
            title=_GMAIL_TITLE,
            details={"token_path": str(token_path)},
        )
    extra = _extra_scopes(scopes)
    if extra:
        raise _scope_error(extra, "Gmail 授权文件")
    credentials_cls = _google_credentials()
    try:
        creds = credentials_cls.from_authorized_user_info(info, list(SCOPES))
    except (ValueError, TypeError) as exc:
        raise _bad_token_error(
            token_path, "文件缺少 refresh_token / client_id / client_secret 等字段。"
        ) from exc
    if creds.valid or not refresh:
        return creds
    if request is None:
        try:
            from google.auth.transport.requests import Request  # noqa: PLC0415 - optional
        except ImportError as exc:  # pragma: no cover - the dev environment has the extra
            raise _missing_extra() from exc
        request = Request()
    try:
        creds.refresh(request)
    except Exception as exc:
        names = _class_names(exc)
        if "RefreshError" in names:
            raise MissingCredentialError(
                "Gmail 授权已过期或已被撤销。",
                why="Google 不再接受保存的 refresh token。OAuth 应用处于「Testing（测试）」"
                "状态时，refresh token 7 天后失效；在 Google 账号里撤销授权也会这样。",
                fix=_SETUP_FIX,
                title=_GMAIL_TITLE,
                details={"exception": type(exc).__name__},
            ) from exc
        raise ExternalServiceError(
            "刷新 Gmail 授权时连不上 Google。",
            why=f"{type(exc).__name__}：网络不可用或 Google 暂时不可用。",
            fix="检查网络连接后重试 `landed gmail sync`。",
            title=_GMAIL_TITLE,
            details={"exception": type(exc).__name__},
        ) from exc
    write_token(token_path, creds.to_json())
    logger.info("Gmail access token refreshed.")
    return creds


# ── OAuth (landed setup gmail) ──────────────────────────────────────────────────────────────


def check_client_secrets(path: Path) -> str:
    """Validate ``credentials.json``: it must exist and be a Desktop (``installed``) client.

    Returns the client type (``"installed"``).

    Raises:
        MissingCredentialError: the file is missing.
        ConfigError: it is not JSON, is a Web-application client, or has no client ID / secret.
    """
    path = Path(path)
    if not path.is_file():
        raise MissingCredentialError(
            f"没有找到 Google OAuth 客户端文件 `{path.name}`。",
            why="首次使用要在 Google Cloud 创建一个只读（gmail.readonly）的 Desktop OAuth 客户端，"
            "并把下载的 JSON 保存为这个文件。",
            fix=f"按 {USER_GUIDE_REF}创建并下载到 Landed Agent 文件夹（命名为 "
            f"`{path.name}`），然后运行 `landed setup gmail`。",
            title=_GMAIL_TITLE,
            details={"credentials_path": str(path)},
        )
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfigError(
            f"`{path.name}` 不是合法的 JSON。",
            why=f"{type(exc).__name__}：文件可能没有下载完整，或被编辑过。",
            fix="在 Google Cloud 控制台重新下载 OAuth 客户端 JSON，覆盖这个文件。",
            title="OAuth 客户端文件无效",
        ) from exc
    if not isinstance(config, dict) or "installed" not in config:
        kind = "Web 应用" if isinstance(config, dict) and "web" in config else "未知类型"
        raise ConfigError(
            f"`{path.name}` 不是 Desktop app（桌面应用）类型的 OAuth 客户端。",
            why=f"这个文件是「{kind}」客户端；本地授权流程只支持 Desktop app。",
            fix="在 Google Cloud →「API 和服务」→「凭据」新建 OAuth 客户端 ID，"
            "应用类型选「桌面应用（Desktop app）」，下载 JSON 后覆盖这个文件。",
            title="OAuth 客户端类型不对",
            details={"client_type": kind},
        )
    installed = config["installed"]
    if not isinstance(installed, dict) or not (
        installed.get("client_id") and installed.get("client_secret")
    ):
        raise ConfigError(
            f"`{path.name}` 缺少 client_id 或 client_secret。",
            why="文件不完整。",
            fix="在 Google Cloud 控制台重新下载 OAuth 客户端 JSON，覆盖这个文件。",
            title="OAuth 客户端文件无效",
        )
    return "installed"


_AUTH_PROMPT = "如果浏览器没有自动打开，请复制下面的链接到浏览器中完成授权：\n{url}\n"
_AUTH_PROMPT_NO_BROWSER = "请复制下面的链接，在浏览器中打开并完成授权：\n{url}\n"
_AUTH_SUCCESS = (
    "授权完成，可以关闭这个页面，回到终端。Authorization complete; you can close this tab."
)


def authorize(
    credentials_path: Path,
    token_path: Path,
    *,
    flow_factory: Callable[..., Any] | None = None,
    open_browser: bool = True,
    port: int = 0,
    timeout_seconds: int = OAUTH_TIMEOUT_S,
) -> Any:
    """Run the Desktop OAuth flow for ``gmail.readonly`` and save the token (mode 600).

    ``flow_factory(credentials_path, scopes=[...])`` defaults to
    ``InstalledAppFlow.from_client_secrets_file``. The local redirect server listens on
    ``localhost`` (``port=0`` = a random free port) and gives up after ``timeout_seconds``.
    ``prompt="consent"`` makes Google return a refresh token every time.

    Raises:
        MissingCredentialError / ConfigError: see :func:`check_client_secrets`; ConfigError also
            when Google granted any scope other than ``gmail.readonly`` (nothing is saved).
        ExternalServiceError: the flow failed, timed out or was cancelled in the browser.
    """
    check_client_secrets(credentials_path)
    if flow_factory is None:
        try:
            from google_auth_oauthlib.flow import InstalledAppFlow  # noqa: PLC0415 - optional
        except ImportError as exc:  # pragma: no cover - the dev environment has the extra
            raise _missing_extra() from exc
        flow_factory = InstalledAppFlow.from_client_secrets_file
    flow = flow_factory(str(credentials_path), scopes=list(SCOPES))
    try:
        creds = flow.run_local_server(
            host=OAUTH_REDIRECT_HOST,
            port=port,
            open_browser=open_browser,
            timeout_seconds=timeout_seconds,
            authorization_prompt_message=_AUTH_PROMPT if open_browser else _AUTH_PROMPT_NO_BROWSER,
            success_message=_AUTH_SUCCESS,
            prompt="consent",
        )
    except LandedError:
        raise
    except Exception as exc:
        timed_out = "WSGITimeoutError" in _class_names(exc)
        raise ExternalServiceError(
            "Gmail 授权没有完成。" if not timed_out else "等待浏览器授权超时，授权没有完成。",
            why=f"{type(exc).__name__}：浏览器里取消了授权、超过 {timeout_seconds} 秒没有完成，"
            "或者本机端口被占用。",
            fix="重新运行 `landed setup gmail`，在浏览器里选择你的账号并点击「继续」完成授权。",
            title="Gmail 授权失败",
            details={"exception": type(exc).__name__},
        ) from exc
    granted = _scope_list(getattr(creds, "granted_scopes", None)) or _scope_list(
        getattr(creds, "scopes", None)
    )
    extra = _extra_scopes(granted)
    if extra:
        raise _scope_error(extra, "Google 返回的授权")
    write_token(token_path, creds.to_json())
    logger.info("Gmail authorization saved (scope gmail.readonly).")
    return creds


# ── status (no network, no Google libraries needed) ─────────────────────────────────────────


class CredentialStatus(BaseModel):
    """What ``landed gmail status`` reports; computed without any network call."""

    credentials_path: str
    credentials_exists: bool
    credentials_ok: bool
    credentials_problem: str | None = None
    token_path: str
    token_exists: bool
    token_mode: str | None = None
    token_mode_fixed: bool = False
    token_problem: str | None = None
    scopes: list[str] = Field(default_factory=list)
    readonly: bool = False
    expired: bool | None = None
    expiry: datetime | None = None
    has_refresh_token: bool = False

    @property
    def authorized(self) -> bool:
        """A usable read-only token is present (it may need a refresh)."""
        return self.token_exists and self.token_problem is None and self.readonly


def _parse_expiry(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    with contextlib.suppress(ValueError):
        parsed = datetime.fromisoformat(value.strip().removesuffix("Z").split(".")[0])
        return parsed.replace(tzinfo=UTC)
    return None


def credential_status(settings: Settings, *, now: datetime | None = None) -> CredentialStatus:
    """Inspect ``credentials.json`` and ``token.json`` (fixing an unsafe token mode)."""
    cred_path, token_path = settings.gmail_credentials_path, settings.gmail_token_path
    status = CredentialStatus(
        credentials_path=str(cred_path),
        credentials_exists=cred_path.is_file(),
        credentials_ok=False,
        token_path=str(token_path),
        token_exists=token_path.is_file(),
    )
    if status.credentials_exists:
        try:
            check_client_secrets(cred_path)
            status.credentials_ok = True
        except LandedError as err:
            status.credentials_problem = err.what
    if not status.token_exists:
        return status
    try:
        status.token_mode_fixed = secure_token_file(token_path)
        status.token_mode = f"{_mode(token_path):o}"
        info = _read_token_info(token_path)
    except LandedError as err:
        status.token_problem = err.what
        return status
    status.scopes = _scope_list(info.get("scopes"))
    status.readonly = bool(status.scopes) and not _extra_scopes(status.scopes)
    if not status.readonly:
        status.token_problem = "token 的权限范围不是只读 gmail.readonly"  # noqa: S105 - message
    status.has_refresh_token = bool(info.get("refresh_token"))
    status.expiry = _parse_expiry(info.get("expiry"))
    current = now or datetime.now(UTC)
    status.expired = status.expiry is None or status.expiry - _EXPIRY_SKEW <= current
    return status


# ── reading ─────────────────────────────────────────────────────────────────────────────────


class MessageSource(Protocol):
    """Where sync reads mail from (:class:`GmailReader`, :class:`FixtureReader`).

    IDs are listed first, so already-processed messages are never fetched.
    """

    def list_ids(self, query: str, *, max_results: int = MAX_PER_QUERY) -> tuple[list[str], bool]:
        """``(message IDs, capped)``; ``capped`` = more messages matched than ``max_results``."""
        ...

    def get(self, message_id: str) -> EmailMessage:
        """One message's metadata."""
        ...


def _status_of(exc: BaseException) -> int | None:
    status = getattr(getattr(exc, "resp", None), "status", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def _is_rate_limited_403(exc: BaseException) -> bool:
    detail = f"{getattr(exc, 'reason', '')} {getattr(exc, 'error_details', '')}".lower()
    return any(reason in detail for reason in _RATE_LIMIT_REASONS)


def _is_retryable(exc: BaseException) -> bool:
    """429, 5xx, rate-limit 403s, timeouts and dropped connections are retried."""
    status = _status_of(exc)
    if status is not None:
        return status in RETRY_STATUSES or (status == _HTTP_FORBIDDEN and _is_rate_limited_403(exc))
    return isinstance(exc, TimeoutError | ConnectionError)


def _gmail_error(exc: BaseException, what: str, attempts: int) -> LandedError:
    status = _status_of(exc)
    name = type(exc).__name__
    details: dict[str, Any] = {"exception": name, "status": status, "request": what}
    if "RefreshError" in _class_names(exc) or status == _HTTP_UNAUTHORIZED:
        return MissingCredentialError(
            "Gmail 拒绝了保存的授权。",
            why="授权已过期或已被撤销（测试状态的 OAuth 应用 7 天后需要重新授权）。",
            fix=_SETUP_FIX,
            title=_GMAIL_TITLE,
            details=details,
        )
    if status == _HTTP_FORBIDDEN and not _is_rate_limited_403(exc):
        return ExternalServiceError(
            "Gmail 拒绝了这次只读请求（403）。",
            why="常见原因：Google Cloud 项目里还没有启用 Gmail API，"
            "或授权时没有勾选 gmail.readonly。",
            fix="在 Google Cloud 控制台启用 Gmail API，然后运行 `landed setup gmail --force` "
            "重新授权。",
            title=_GMAIL_TITLE,
            details=details,
        )
    if _is_retryable(exc):
        why = f"重试 {attempts} 次后仍然失败（{name}{f' {status}' if status else ''}）："
        why += "Gmail 限流、暂时不可用或网络中断。"
        fix = "稍后重试 `landed gmail sync`；已经处理的邮件不会重复处理。"
    else:
        why = f"{name}{f' {status}' if status else ''}：Gmail 返回了无法处理的结果。"
        fix = "稍后重试；加 `--verbose` 重跑可以看到详细信息。"
    return ExternalServiceError(
        "读取 Gmail 失败，这次同步没有完成。", why=why, fix=fix, title=_GMAIL_TITLE, details=details
    )


def _bind(method: Callable[..., Any], kwargs: Mapping[str, Any]) -> Callable[[], Any]:
    """``method(**kwargs)`` as a zero-argument request builder (re-run on every retry)."""
    frozen = dict(kwargs)
    return lambda: method(**frozen)


class GmailReader:
    """Read-only access to one mailbox through an injected ``googleapiclient`` Gmail service.

    Only ``service.users().messages().list(...)``, ``.get(..., format="metadata",
    metadataHeaders=[...])`` and ``service.users().getProfile(userId="me")`` are ever called.

    Args:
        service: ``googleapiclient.discovery.build("gmail", "v1", credentials=...)`` or a fake.
        max_retries: Attempts per request (429 / 5xx / rate-limit 403 / network errors).
        sleep: Back-off sleeper (tests pass a no-op).
        min_interval_s: Minimum delay between two requests (simple rate limit).
        page_size: ``maxResults`` per ``messages.list`` page (≤ 500).
    """

    def __init__(
        self,
        service: Any,
        *,
        max_retries: int = 3,
        sleep: Callable[[float], None] = time.sleep,
        min_interval_s: float = DEFAULT_MIN_INTERVAL_S,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> None:
        self._service = service
        self.max_retries = max(1, max_retries)
        self._sleep = sleep
        self._min_interval = max(0.0, min_interval_s)
        self._page_size = max(1, min(page_size, LIST_PAGE_MAX))
        self._last_call: float | None = None

    def _messages(self) -> Any:
        return self._service.users().messages()

    def _throttle(self) -> None:
        if self._min_interval and self._last_call is not None:
            wait = self._min_interval - (time.monotonic() - self._last_call)
            if wait > 0:
                self._sleep(wait)
        self._last_call = time.monotonic()

    def _log_retry(self, state: RetryCallState) -> None:
        exc = state.outcome.exception() if state.outcome else None
        logger.warning(
            "Gmail request failed (%s %s); retrying (attempt %d of %d).",
            type(exc).__name__ if exc else "error",
            _status_of(exc) if exc else "",
            state.attempt_number + 1,
            self.max_retries,
        )

    def _execute(self, build_request: Callable[[], Any], what: str) -> Any:
        def attempt() -> Any:
            self._throttle()
            return build_request().execute()

        retrying = Retrying(
            stop=stop_after_attempt(self.max_retries),
            wait=wait_exponential(multiplier=1, min=1, max=30),
            retry=retry_if_exception(_is_retryable),
            before_sleep=self._log_retry,
            sleep=self._sleep,
            reraise=True,
        )
        try:
            return retrying(attempt)
        except LandedError:
            raise
        except Exception as exc:
            raise _gmail_error(exc, what, self.max_retries) from exc

    def list_ids(self, query: str, *, max_results: int = MAX_PER_QUERY) -> tuple[list[str], bool]:
        """``(IDs, capped)`` for ``query``: newest first, de-duplicated, at most ``max_results``.

        ``capped`` is True when Gmail had more matching messages than that (older ones are not
        listed).
        """
        ids: list[str] = []
        seen: set[str] = set()
        page_token: str | None = None
        capped = False
        while len(ids) < max_results:
            kwargs: dict[str, Any] = {
                "userId": "me",
                "q": query,
                "maxResults": min(self._page_size, max_results - len(ids)),
            }
            if page_token:
                kwargs["pageToken"] = page_token
            response = self._execute(_bind(self._messages().list, kwargs), "list") or {}
            for item in response.get("messages") or []:
                message_id = str(item.get("id") or "")
                if message_id and message_id not in seen:
                    seen.add(message_id)
                    ids.append(message_id)
            page_token = response.get("nextPageToken")
            if not page_token:
                break
            capped = len(ids) >= max_results  # stopped by the cap with another page waiting
        if len(ids) > max_results:
            capped = True
        return ids[:max_results], capped

    def get(self, message_id: str) -> EmailMessage:
        """One message's metadata (``format="metadata"``: headers + snippet, never the body)."""
        raw = self._execute(
            lambda: self._messages().get(
                userId="me",
                id=message_id,
                format="metadata",
                metadataHeaders=list(METADATA_HEADERS),
            ),
            "get",
        )
        try:
            return parse_message(raw or {})
        except ValidationError as exc:
            raise ExternalServiceError(
                "Gmail 返回了一封无法解析的邮件。",
                why=f"邮件 {message_id} 缺少 ID 或日期。",
                fix="稍后重试；如果反复出现，加 `--verbose` 重跑并提交 issue。",
                title=_GMAIL_TITLE,
                details={"message_id": message_id},
            ) from exc

    def account_email(self) -> str:
        """The authorised mailbox's address (``users.getProfile``; allowed by gmail.readonly).

        Callers show it through :func:`mask_email` and never log it.
        """
        profile = self._execute(lambda: self._service.users().getProfile(userId="me"), "getProfile")
        if not isinstance(profile, Mapping):
            return ""
        return str(profile.get("emailAddress") or "").strip()

    def search(self, query: str, *, max_results: int = MAX_PER_QUERY) -> list[EmailMessage]:
        """Messages matching ``query`` (Gmail search syntax), metadata only."""
        ids, _capped = self.list_ids(query, max_results=max_results)
        messages = [self.get(message_id) for message_id in ids]
        logger.debug("Gmail query returned %d message(s).", len(messages))
        return messages


class FixtureReader:
    """Offline :class:`MessageSource`: returns every recorded message for any query.

    The Gmail query and the date window are deliberately ignored, so a fixture behaves the same
    on any day.
    """

    def __init__(self, messages: Sequence[EmailMessage]) -> None:
        self.messages = list(messages)
        self._by_id = {m.message_id: m for m in self.messages}
        self.queries: list[str] = []
        self.fetched: list[str] = []

    def list_ids(self, query: str, *, max_results: int = MAX_PER_QUERY) -> tuple[list[str], bool]:
        """Record ``query``; every recorded ID (at most ``max_results``) and whether it capped."""
        self.queries.append(query)
        ids = list(self._by_id)
        return ids[:max_results], len(ids) > max_results

    def get(self, message_id: str) -> EmailMessage:
        """The recorded message ``message_id``."""
        self.fetched.append(message_id)
        return self._by_id[message_id]

    def search(self, query: str, *, max_results: int = MAX_PER_QUERY) -> list[EmailMessage]:
        """Record ``query`` and return the recorded messages (at most ``max_results``)."""
        ids, _capped = self.list_ids(query, max_results=max_results)
        return [self.get(message_id) for message_id in ids]


# ── queries ─────────────────────────────────────────────────────────────────────────────────


def _domain_term(domain: str) -> str | None:
    cleaned = _clean_domain(domain)
    return f"from:{cleaned}" if cleaned and "." in cleaned else None


def _name_term(name: str) -> str | None:
    cleaned = " ".join(_QUERY_UNSAFE.sub(" ", single_line(name)).split()).lstrip("-")
    return f'"{cleaned}"' if len(cleaned) >= 2 else None  # Gmail phrase syntax


def _pack(prefix: str, terms: Sequence[str], max_len: int) -> list[str]:
    queries: list[str] = []
    current: list[str] = []

    def render(items: Sequence[str]) -> str:
        return f"{prefix} ({' OR '.join(items)})"

    for term in terms:
        if current and len(render([*current, term])) > max_len:
            queries.append(render(current))
            current = []
        current.append(term)
    if current:
        queries.append(render(current))
    return queries


def build_queries(
    *,
    companies: Sequence[str],
    domains: Sequence[str],
    lookback_days: int,
    max_len: int = 1400,
) -> list[str]:
    """Gmail search queries covering ATS senders, company domains and company names.

    Each query is ``newer_than:<N>d -category:promotions (from:<ats> OR from:<domain> OR
    "<Company>" …)`` and at most
    ``max_len`` characters (a single over-long term still gets a query of its own). Job-board
    domains go into separate queries so their alerts cannot crowd out ATS mail. Terms are
    de-duplicated case-insensitively; quotes and brackets are stripped from company names.
    """
    prefix = f"newer_than:{max(1, int(lookback_days))}d {_NOT_PROMOTIONS}"
    seen: set[str] = set()

    def unique(items: Iterable[str | None]) -> list[str]:
        result = []
        for item in items:
            if item and item.casefold() not in seen:
                seen.add(item.casefold())
                result.append(item)
        return result

    boards = unique(_domain_term(d) for d in sorted(JOB_BOARD_DOMAINS))
    main = unique(
        [
            *(_domain_term(d) for d in sorted(ATS_SENDER_DOMAINS - JOB_BOARD_DOMAINS)),
            *(_domain_term(d) for d in domains),
            *(_name_term(n) for n in companies),
        ]
    )
    return _pack(prefix, main, max_len) + _pack(prefix, boards, max_len)


def _quiet_google_loggers() -> None:
    """``googleapiclient`` logs request URLs (queries, message IDs) at DEBUG; cap it."""
    for name in ("googleapiclient", "google_auth_oauthlib", "google.auth"):
        logging.getLogger(name).setLevel(logging.WARNING)


def get_reader(settings: Settings) -> GmailReader:
    """A :class:`GmailReader` for the authorised mailbox (``GMAIL_TOKEN_PATH``).

    Raises:
        MissingCredentialError: no usable token (``fix``: ``landed setup gmail``).
        ConfigError / ExternalServiceError: see :func:`load_credentials`.
    """
    creds = load_credentials(settings.gmail_token_path)
    try:
        from googleapiclient.discovery import build  # noqa: PLC0415 - optional extra
    except ImportError as exc:  # pragma: no cover - the dev environment has the extra
        raise _missing_extra() from exc
    _quiet_google_loggers()
    service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    return GmailReader(service)
