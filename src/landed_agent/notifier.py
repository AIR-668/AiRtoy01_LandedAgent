"""Push one short message to macOS, Slack, Feishu, Discord and Telegram (INTERFACES §9).

Message layout (DESIGN_SYSTEM §8.5): a one-sentence conclusion title that starts with one emoji,
3–5 bullet lines and one link that says where it goes. Payload formats are documented in
``docs/research/LIBRARY_APIS.md`` §17 (verified against the official pages).

Safety rules:

* :func:`send` never raises: every failure (missing configuration, a broken proxy setting,
  timeout, HTTP error, bad response) becomes a :class:`ChannelResult` and one INFO log line
  (the CLI shows the results itself; stderr stays quiet without ``--verbose``).
* Webhook URLs and the Telegram token are secrets: they are registered with the redaction filter,
  never logged and never put into a result; error details are built from status codes only.
* Titles and bullets carry untrusted text (job titles, e-mail subjects). It is sent as plain text
  or escaped for each channel, so it can never become a mention (``@channel``, ``<!here>``,
  ``<at user_id="all">``) or markup (Telegram HTML, Slack links, Discord markdown links).
* macOS notifications pass the text to ``osascript`` as ``argv`` items (argument list, no shell,
  no AppleScript string concatenation), so quotes and backslashes cannot inject code.
* One request per channel per call, 10 s timeout. Only failures where the message cannot have
  been delivered are retried (connect errors, connect / pool timeouts, HTTP 429 and Feishu's rate
  limit), at most 3 attempts, waiting ``Retry-After`` / Telegram ``retry_after`` up to 30 s. A
  read timeout or a 5xx is never retried: the platform may already have posted the message.
* Clipping keeps the meaning: a bullet shortens its longest `` · `` segment first (usually the
  role), a title keeps its start and end. Callers keep job titles out of the title.
"""

from __future__ import annotations

import html
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from tenacity import (
    RetryCallState,
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from landed_agent import ui
from landed_agent.config import Settings, VaultPaths
from landed_agent.logging_setup import redact, register_secrets
from landed_agent.schemas import single_line

__all__ = [
    "CHANNELS",
    "CHANNEL_LABELS",
    "WHERE_TO_GET",
    "ChannelResult",
    "Level",
    "Notification",
    "configuration_problem",
    "discord_color",
    "discord_payload",
    "feishu_payload",
    "macos_command",
    "normalize_channels",
    "obsidian_url",
    "send",
    "slack_payload",
    "telegram_payload",
]

logger = logging.getLogger(__name__)

Level = Literal["success", "info", "warning", "error"]
Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]

#: Every supported channel, in the order results are reported.
CHANNELS: tuple[str, ...] = ("macos", "slack", "feishu", "discord", "telegram")
#: How each channel is named on screen.
CHANNEL_LABELS: dict[str, str] = {
    "macos": "macOS",
    "slack": "Slack",
    "feishu": "飞书",
    "discord": "Discord",
    "telegram": "Telegram",
}

TITLE_MAX = 40
LINE_MAX = 60
LINES_MAX = 5
LINK_TEXT_MAX = 20
MACOS_SUBTITLE_MAX = 30
MACOS_BODY_MAX = 90
MACOS_BODY_LINES = 2
HTTP_TIMEOUT_S = 10.0
OSASCRIPT_TIMEOUT_S = 10.0
MAX_ATTEMPTS = 3
RETRY_AFTER_MAX_S = 30.0
_DETAIL_MAX = 120
_HTTP_OK = 200
_HTTP_NO_CONTENT = 204
_HTTP_TOO_MANY = 429
_HTTP_SERVER_ERROR = 500
_FEISHU_RATE_LIMITED = 11232
_LINK_SCHEMES = frozenset({"http", "https", "obsidian"})
_WEB_SCHEMES = frozenset({"http", "https"})
_ELLIPSIS = "…"
_BULLET = "• "
_SEGMENT = " · "
_MIN_SEGMENT = 6
_DATED = re.compile(r"\d{2}-\d{2}")  # a segment holding a date is never shortened
_MACOS_JOINER = "；"
_TITLE_HEAD_SHARE = 0.6
# The request cannot have reached the platform: safe to send again.
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
_APP_NAME = "Landed Agent"
# argv items 1 (body) and 2 (subtitle); the script itself never contains user text.
_APPLESCRIPT = (
    "on run argv",
    f'display notification (item 1 of argv) with title "{_APP_NAME}" subtitle (item 2 of argv)',
    "end run",
)
_SETTING_FOR = {
    "slack": "SLACK_WEBHOOK_URL",
    "feishu": "FEISHU_WEBHOOK_URL",
    "discord": "DISCORD_WEBHOOK_URL",
    "telegram": "TELEGRAM_BOT_TOKEN",
}
#: Where each channel's secret comes from (shown in fixes).
WHERE_TO_GET = {
    "slack": "Slack 应用设置 → Incoming Webhooks → Add New Webhook",
    "feishu": "飞书群设置 → 群机器人 → 添加自定义机器人",
    "discord": "Discord 频道设置 → 整合 → Webhook → 新 Webhook",
    "telegram": "Telegram 里和 @BotFather 对话创建机器人",
}
# Discord markdown characters that can format text or build masked links / mentions.
_DISCORD_SPECIAL = re.compile(r"([\\*_~`|<>\[\]@])")
_FEISHU_AT = re.compile(r"<(?=\s*/?\s*at\b)", re.IGNORECASE)


def _clip(text: str, limit: int) -> str:
    """``text`` cut to ``limit`` characters, ending with ``…`` when it was cut."""
    return text if len(text) <= limit else text[: limit - 1].rstrip() + _ELLIPSIS


def _fit(text: str, limit: int) -> str:
    """``text`` in ``limit`` characters, shortening the longest `` · `` segment first.

    ``"Acme · Senior Data Analyst, Payments Platform · 截止 12-20"`` keeps the company and the
    date and shortens the role; a segment with a date (and its countdown) is never shortened,
    so ``"Globex Logistics · Offer 答复截止 2026-12-21（还剩 2 天）"`` shortens the company.
    Text without segments is cut at the end.
    """
    if len(text) <= limit:
        return text
    parts = text.split(_SEGMENT)
    while len(parts) > 1 and len(_SEGMENT.join(parts)) > limit:
        undated = [index for index in range(len(parts)) if not _DATED.search(parts[index])]
        if not undated:
            break
        longest = max(undated, key=lambda index: len(parts[index]))
        excess = len(_SEGMENT.join(parts)) - limit
        target = max(len(parts[longest]) - excess, _MIN_SEGMENT)
        if target >= len(parts[longest]):
            break
        parts[longest] = _clip(parts[longest], target)
    return _clip(_SEGMENT.join(parts), limit)


def _clip_middle(text: str, limit: int) -> str:
    """``text`` in ``limit`` characters, keeping its start and its end (the conclusion)."""
    if len(text) <= limit:
        return text
    head = int((limit - 1) * _TITLE_HEAD_SHARE)
    tail = limit - 1 - head
    return text[:head].rstrip() + _ELLIPSIS + text[len(text) - tail :].lstrip()


# ── message model ───────────────────────────────────────────────────────────────────────────


class Notification(BaseModel):
    """One notification: conclusion title + bullet lines + one link (DESIGN_SYSTEM §8.5).

    Text is collapsed to a single line (no newlines / control characters) and clipped: title
    ≤ 40 characters (start and end kept), at most 5 lines of ≤ 60 characters (the longest
    `` · `` segment is shortened first). Put job titles in the lines, not in the title.
    ``url`` must be ``http(s)://`` or ``obsidian://``; ``link_text`` says where it goes
    (「打开今日晨报」).
    """

    model_config = ConfigDict(frozen=True)

    title: str = Field(min_length=1)
    lines: list[str] = Field(default_factory=list)
    url: str | None = None
    level: Level = "info"
    link_text: str = "打开详情"

    @field_validator("title")
    @classmethod
    def _title(cls, value: str) -> str:
        text = single_line(value)
        if not text:
            raise ValueError("title must not be empty")
        return _clip_middle(text, TITLE_MAX)

    @field_validator("lines")
    @classmethod
    def _lines(cls, value: list[str]) -> list[str]:
        cleaned = [single_line(line) for line in value]
        return [_fit(line, LINE_MAX) for line in cleaned if line][:LINES_MAX]

    @field_validator("link_text")
    @classmethod
    def _link_text(cls, value: str) -> str:
        return _clip(single_line(value), LINK_TEXT_MAX) or "打开详情"

    @field_validator("url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        url = value.strip()
        if any(ch.isspace() for ch in url) or urlsplit(url).scheme.lower() not in _LINK_SCHEMES:
            raise ValueError("url must be an http(s):// or obsidian:// link without spaces")
        return url


class ChannelResult(BaseModel):
    """What happened on one channel. ``detail`` never contains a URL, token or message text."""

    channel: str
    ok: bool
    status: Literal["sent", "failed", "not_configured", "unsupported"]
    detail: str = ""
    fix: str | None = None
    attempts: int = 0


def obsidian_url(paths: VaultPaths, file: Path | str) -> str:
    """``obsidian://open?vault=<vault folder>&file=<path inside the vault, no .md>``."""
    target = Path(file)
    if target.is_absolute():
        target = target.relative_to(paths.root)
    relative = target.as_posix().removesuffix(".md")
    return (
        f"obsidian://open?vault={quote(paths.root.name, safe='')}&file={quote(relative, safe='')}"
    )


def _web_url(url: str | None) -> bool:
    return url is not None and urlsplit(url).scheme.lower() in _WEB_SCHEMES


def _link_as_text(notification: Notification) -> str | None:
    """Text form of the link for channels that only make ``http(s)`` links clickable.

    An ``obsidian://`` link becomes 「打开今日晨报（在 Obsidian 中）」: the note's file name
    (emoji, folders) is not repeated in the message.
    """
    url = notification.url
    if url is None:
        return None
    if urlsplit(url).scheme.lower() == "obsidian":
        return f"{notification.link_text}（在 Obsidian 中）"
    return f"{notification.link_text}：{url}"


# ── payloads (pure functions, unit-tested) ──────────────────────────────────────────────────


def _slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def slack_payload(notification: Notification) -> dict[str, Any]:
    """Incoming-webhook body: header + bullets as ``plain_text`` (never parsed), link as mrkdwn."""
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": notification.title}},
    ]
    if notification.lines:
        bullets = "\n".join(_BULLET + line for line in notification.lines)
        blocks.append({"type": "section", "text": {"type": "plain_text", "text": bullets}})
    if notification.url:
        url = _slack_escape(notification.url).replace("|", "%7C")
        link = f"<{url}|{_slack_escape(notification.link_text)}>"
        blocks.append(
            {"type": "section", "text": {"type": "mrkdwn", "text": link, "verbatim": True}}
        )
    fallback = "\n".join([notification.title, *(_BULLET + line for line in notification.lines)])
    return {"text": _slack_escape(fallback), "blocks": blocks}


def _feishu_text(text: str) -> str:
    # `<at user_id="all">` is only documented for msg_type "text"; break it here anyway.
    return _FEISHU_AT.sub("<\u200b", text)


def feishu_payload(notification: Notification) -> dict[str, Any]:
    """Custom-bot ``post`` body: every line is a plain ``text`` node (``un_escape`` stays off)."""
    paragraphs: list[list[dict[str, str]]] = [
        [{"tag": "text", "text": _feishu_text(_BULLET + line)}] for line in notification.lines
    ]
    if notification.url and _web_url(notification.url):
        paragraphs.append([{"tag": "a", "text": notification.link_text, "href": notification.url}])
    elif notification.url:
        paragraphs.append(
            [{"tag": "text", "text": _feishu_text(_link_as_text(notification) or "")}]
        )
    return {
        "msg_type": "post",
        "content": {
            "post": {"zh_cn": {"title": _feishu_text(notification.title), "content": paragraphs}}
        },
    }


def _discord_escape(text: str) -> str:
    return _DISCORD_SPECIAL.sub(r"\\\1", text)


def discord_color(level: Level) -> int:
    """Embed color = the level's light foreground from the design tokens (DESIGN_SYSTEM §8.5)."""
    return int(ui.LEVEL_TOKENS[level].light_fg.removeprefix("#"), 16)


def discord_payload(notification: Notification) -> dict[str, Any]:
    """Webhook body: one embed, markdown escaped, every mention suppressed (``parse: []``)."""
    lines = [_BULLET + _discord_escape(line) for line in notification.lines]
    embed: dict[str, Any] = {
        "title": _discord_escape(notification.title),
        "color": discord_color(notification.level),
    }
    if notification.url and _web_url(notification.url):
        embed["url"] = notification.url
    elif notification.url:
        lines.append(_discord_escape(_link_as_text(notification) or ""))
    if lines:
        embed["description"] = "\n".join(lines)
    return {"embeds": [embed], "allowed_mentions": {"parse": []}}


def telegram_payload(notification: Notification, chat_id: str) -> dict[str, Any]:
    """``sendMessage`` body with ``parse_mode=HTML``; all text is HTML-escaped (``& < >``)."""

    def esc(text: str) -> str:
        return html.escape(text, quote=False)

    parts = [f"<b>{esc(notification.title)}</b>"]
    parts += [esc(_BULLET + line) for line in notification.lines]
    if notification.url and _web_url(notification.url):
        href = html.escape(notification.url, quote=True)
        parts.append(f'<a href="{href}">{esc(notification.link_text)}</a>')
    elif notification.url:
        parts.append(esc(_link_as_text(notification) or ""))
    return {
        "chat_id": chat_id,
        "text": "\n".join(parts),
        "parse_mode": "HTML",
    }


def macos_command(notification: Notification, *, osascript: str = "osascript") -> list[str]:
    """``osascript`` argument list: subtitle = title (≤ 30), body = 2 bullets joined (≤ 90).

    The bullets are joined with 「；」 (a bullet may contain `` · `` itself) and each one is
    shortened like the bullets. The text travels as ``argv`` items after ``--``; it is never part
    of the AppleScript source. macOS notifications carry no link (clicking would only open
    Script Editor).
    """
    subtitle = _clip_middle(notification.title, MACOS_SUBTITLE_MAX)
    lines = notification.lines[:MACOS_BODY_LINES]
    left = MACOS_BODY_MAX - len(_MACOS_JOINER) * max(len(lines) - 1, 0)
    rooms = [0] * len(lines)
    for done, index in enumerate(sorted(range(len(lines)), key=lambda i: len(lines[i]))):
        # A short bullet takes only what it needs; the room it leaves goes to the longer one.
        rooms[index] = min(len(lines[index]), left // (len(lines) - done))
        left -= rooms[index]
    fitted = (_fit(line, room) for line, room in zip(lines, rooms, strict=True))
    body = _MACOS_JOINER.join(fitted) or notification.title
    command = [osascript]
    for statement in _APPLESCRIPT:
        command += ["-e", statement]
    return [*command, "--", _clip(body, MACOS_BODY_MAX), subtitle]


# ── delivery ────────────────────────────────────────────────────────────────────────────────


class _RetryableError(Exception):
    """A response that was certainly not delivered (429 / Feishu rate limit): retry it."""

    def __init__(self, detail: str, *, retry_after: float | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.retry_after = retry_after


class _DeliveryError(Exception):
    """A definitive failure (bad webhook, rejected payload, retries used up…)."""

    def __init__(self, detail: str, fix: str | None = None, *, attempts: int = 1) -> None:
        super().__init__(detail)
        self.detail = detail
        self.fix = fix
        self.attempts = attempts


def _short_body(response: httpx.Response) -> str:
    """The platform's own error text: Telegram ``description``, Discord ``message`` or the body."""
    body = _json_body(response)
    text = body.get("description") or body.get("message") or body.get("msg")
    if not isinstance(text, str):
        try:
            text = response.text
        except Exception:  # undecodable body: the status code is enough
            return ""
    return _clip(single_line(redact(text)), 60)


def _json_body(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _fix_for(channel: str) -> str:
    if channel == "telegram":
        return (
            "检查 `.env` 中的 TELEGRAM_BOT_TOKEN 和 TELEGRAM_CHAT_ID，"
            "先在 Telegram 里给机器人发一条消息，"
            "然后运行 `uv run landed notify test --channel telegram`。"
        )
    return (
        f"检查 `.env` 中的 {_SETTING_FOR[channel]} 是否完整、Webhook 是否仍然有效，然后运行 "
        f"`uv run landed notify test --channel {channel}`。"
    )


def _seconds(value: object) -> float | None:
    """A finite, non-negative number of seconds, or ``None`` (``inf``, ``nan``, text, bool)."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        seconds = float(value)
    except (ValueError, OverflowError):
        return None
    return max(seconds, 0.0) if math.isfinite(seconds) else None


def _retry_after(response: httpx.Response) -> float | None:
    """Seconds to wait: ``Retry-After`` (seconds form) or Telegram ``parameters.retry_after``.

    A value that is not a finite number (``inf``, ``1e400``, ``nan``, an HTTP date) counts as
    no header at all.
    """
    header = _seconds(response.headers.get("retry-after", "").strip())
    if header is not None:
        return header
    parameters = _json_body(response).get("parameters")
    value = parameters.get("retry_after") if isinstance(parameters, dict) else None
    return None if isinstance(value, str) else _seconds(value)


def _status_error(channel: str, response: httpx.Response) -> Exception:
    code = response.status_code
    test = f"`uv run landed notify test --channel {channel}`"
    if code == _HTTP_TOO_MANY:
        wait = _retry_after(response)
        if wait is not None and wait > RETRY_AFTER_MAX_S:
            return _DeliveryError(
                f"被平台限流，需要等 {round(wait)} 秒", f"{round(wait)} 秒后运行 {test}。"
            )
        return _RetryableError("被平台限流（HTTP 429）", retry_after=wait)
    if code >= _HTTP_SERVER_ERROR:
        return _DeliveryError(
            f"平台暂时出错（HTTP {code}），为免重复发送没有重试",
            f"稍后运行 {test}；先看看消息是否其实已经到了。",
        )
    body = _short_body(response)
    return _DeliveryError(f"HTTP {code}" + (f"（{body}）" if body else ""), _fix_for(channel))


def _check_slack(response: httpx.Response) -> None:
    if response.status_code == _HTTP_OK and response.text.strip() == "ok":
        return
    raise _status_error("slack", response)


def _check_discord(response: httpx.Response) -> None:
    if response.status_code in {_HTTP_OK, _HTTP_NO_CONTENT}:
        return
    raise _status_error("discord", response)


def _check_feishu(response: httpx.Response) -> None:
    if response.status_code != _HTTP_OK:
        raise _status_error("feishu", response)
    body = _json_body(response)
    code = body.get("code", body.get("StatusCode"))
    if code == 0:
        return
    if code == _FEISHU_RATE_LIMITED:
        raise _RetryableError(f"飞书限流（code {code}）")
    message = _clip(single_line(redact(str(body.get("msg", "")))), 60)
    raise _DeliveryError(
        f"飞书拒绝了消息（code {code}" + (f"：{message}" if message else "") + "）",
        "检查飞书机器人的安全设置：设置了自定义关键词时，关键词要出现在消息里；"
        "本工具不支持「签名校验」和「IP 白名单」，请关闭这两项后运行 "
        "`uv run landed notify test --channel feishu`。",
    )


def _check_telegram(response: httpx.Response) -> None:
    body = _json_body(response)
    if response.status_code == _HTTP_OK and body.get("ok") is True:
        return
    if response.status_code == _HTTP_OK:
        raise _DeliveryError("Telegram 返回了无法识别的响应", _fix_for("telegram"))
    raise _status_error("telegram", response)


_CHECKS: dict[str, Callable[[httpx.Response], None]] = {
    "slack": _check_slack,
    "feishu": _check_feishu,
    "discord": _check_discord,
    "telegram": _check_telegram,
}


def _transport_detail(exc: httpx.TransportError) -> str:
    if isinstance(exc, httpx.ConnectTimeout | httpx.PoolTimeout):
        return "连接超时（网络或代理问题）"
    if isinstance(exc, httpx.ConnectError):
        return "无法连接（网络或代理问题）"
    if isinstance(exc, httpx.ProxyError):
        return "代理拒绝了连接"
    if isinstance(exc, httpx.TimeoutException):
        return "等待回应超时（消息可能已经发出，为免重复没有重试）"
    return f"网络错误（{type(exc).__name__}，为免重复没有重试）"


_BACKOFF = wait_exponential(multiplier=0.5, min=0.5, max=4)


def _wait(state: RetryCallState) -> float:
    """``Retry-After`` when the platform gave one (≤ 30 s), else exponential backoff."""
    exc = state.outcome.exception() if state.outcome is not None else None
    if isinstance(exc, _RetryableError) and exc.retry_after is not None:
        return min(exc.retry_after, RETRY_AFTER_MAX_S)
    return float(_BACKOFF(state))


def _post(
    client: httpx.Client,
    url: str,
    payload: Mapping[str, Any],
    check: Callable[[httpx.Response], None],
    *,
    sleep: Callable[[float], None],
) -> int:
    """POST ``payload`` (only not-delivered failures are retried); returns the attempts used.

    Raises:
        _DeliveryError: the message was not delivered; its text never contains ``url``.
    """
    attempts = 0

    def attempt() -> None:
        nonlocal attempts
        attempts += 1
        check(client.post(url, json=dict(payload), timeout=HTTP_TIMEOUT_S))

    retrying = Retrying(
        stop=stop_after_attempt(MAX_ATTEMPTS),
        wait=_wait,
        retry=retry_if_exception_type((*_NOT_SENT, _RetryableError)),
        sleep=sleep,
        reraise=True,
    )
    tried = "（已尝试 {} 次）"
    try:
        retrying(attempt)
    except _RetryableError as exc:
        raise _DeliveryError(
            exc.detail + tried.format(attempts),
            "平台限流，稍后运行 `uv run landed notify test` 重试。",
            attempts=attempts,
        ) from None
    except httpx.TransportError as exc:
        raise _DeliveryError(
            _transport_detail(exc) + tried.format(attempts),
            "检查网络或代理后运行 `uv run landed notify test`。",
            attempts=attempts,
        ) from None
    except _DeliveryError as exc:
        exc.attempts = attempts
        raise
    return attempts


def _secret(value: SecretStr | None) -> str | None:
    if value is None:
        return None
    return value.get_secret_value().strip() or None


def _not_configured(channel: str, missing: str) -> ChannelResult:
    return ChannelResult(
        channel=channel,
        ok=False,
        status="not_configured",
        detail=f"未配置 {missing}",
        fix=f"在 `.env` 中填写 {missing}（{WHERE_TO_GET[channel]}）；"
        "不需要这个渠道就把它从 NOTIFY_CHANNELS 中去掉。",
    )


def _webhook_url(settings: Settings, channel: str) -> str | ChannelResult:
    """The endpoint for a webhook channel, or the reason it cannot be used."""
    if channel == "telegram":
        token = _secret(settings.telegram_bot_token)
        if not token:
            return _not_configured(channel, "TELEGRAM_BOT_TOKEN")
        if not (settings.telegram_chat_id or "").strip():
            return _not_configured(channel, "TELEGRAM_CHAT_ID")
        return f"https://api.telegram.org/bot{token}/sendMessage"
    secret: SecretStr | None = getattr(settings, f"{channel}_webhook_url")
    url = _secret(secret)
    if not url:
        return _not_configured(channel, _SETTING_FOR[channel])
    if urlsplit(url).scheme.lower() != "https":
        return ChannelResult(
            channel=channel,
            ok=False,
            status="failed",
            detail=f"{_SETTING_FOR[channel]} 不是 https:// 地址",
            fix=f"把 `.env` 中的 {_SETTING_FOR[channel]} 换成平台给出的完整 "
            "https:// Webhook 地址。",
        )
    return url


def configuration_problem(settings: Settings, channel: str) -> ChannelResult | None:
    """Why ``channel`` cannot be used with ``settings`` (offline: nothing is sent), or ``None``.

    The same checks :func:`send` makes before posting: the secret is set, a webhook URL is
    ``https://``, the channel name is known. ``macos`` is never a problem here.
    """
    if channel == "macos":
        return None
    if channel not in _CHECKS:
        return _unknown(channel)
    endpoint = _webhook_url(settings, channel)
    return endpoint if isinstance(endpoint, ChannelResult) else None


def _payload(channel: str, notification: Notification, settings: Settings) -> dict[str, Any]:
    if channel == "slack":
        return slack_payload(notification)
    if channel == "feishu":
        return feishu_payload(notification)
    if channel == "discord":
        return discord_payload(notification)
    return telegram_payload(notification, (settings.telegram_chat_id or "").strip())


def _send_webhook(
    channel: str,
    notification: Notification,
    settings: Settings,
    client: httpx.Client,
    sleep: Callable[[float], None],
) -> ChannelResult:
    url = _webhook_url(settings, channel)
    if isinstance(url, ChannelResult):
        return url
    try:
        attempts = _post(
            client, url, _payload(channel, notification, settings), _CHECKS[channel], sleep=sleep
        )
    except _DeliveryError as exc:
        return ChannelResult(
            channel=channel,
            ok=False,
            status="failed",
            detail=_clip(redact(exc.detail), _DETAIL_MAX),
            fix=exc.fix,
            attempts=exc.attempts,
        )
    return ChannelResult(
        channel=channel, ok=True, status="sent", detail="已发送", attempts=attempts
    )


def _default_runner(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed argument list, no shell
        list(args), capture_output=True, text=True, timeout=OSASCRIPT_TIMEOUT_S, check=False
    )


_MACOS_FIX = (
    "打开「系统设置 → 通知 → 脚本编辑器」，打开「允许通知」，然后运行 "
    "`uv run landed notify test --channel macos`。"
)
# errAEEventNotPermitted: the user (or MDM) has not allowed this app to send the event.
_MACOS_NOT_ALLOWED = "-1743"
# httpx builds its TLS context from these when they are set (httpx/_config.py).
_CERT_SETTINGS = ("SSL_CERT_FILE", "SSL_CERT_DIR")


def _send_macos(notification: Notification, runner: Runner | None) -> ChannelResult:
    osascript = "osascript"
    if runner is None:
        found = shutil.which("osascript")
        if sys.platform != "darwin" or found is None:
            return ChannelResult(
                channel="macos",
                ok=False,
                status="unsupported",
                detail="只有 macOS 支持系统通知",
                fix="在 `.env` 的 NOTIFY_CHANNELS 中去掉 macos，改用 slack / feishu / discord / "
                "telegram。",
            )
        osascript, runner = found, _default_runner
    try:
        completed = runner(macos_command(notification, osascript=osascript))
    except (OSError, subprocess.SubprocessError) as exc:
        return ChannelResult(
            channel="macos",
            ok=False,
            status="failed",
            detail=f"macOS 通知没有发出（{type(exc).__name__}）",
            fix=_MACOS_FIX,
            attempts=1,
        )
    if completed.returncode != 0:
        stderr = single_line(redact(completed.stderr or ""))
        logger.debug("osascript failed (%s): %s", completed.returncode, stderr[:200])
        denied = _MACOS_NOT_ALLOWED in stderr
        return ChannelResult(
            channel="macos",
            ok=False,
            status="failed",
            detail="macOS 没有允许发通知" if denied else "macOS 通知没有发出",
            fix=_MACOS_FIX,
            attempts=1,
        )
    return ChannelResult(channel="macos", ok=True, status="sent", detail="已发送", attempts=1)


def _unknown(channel: str) -> ChannelResult:
    return ChannelResult(
        channel=channel,
        ok=False,
        status="failed",
        detail=f"不认识的通知渠道「{_clip(single_line(channel), 20)}」",
        fix=f"在 `.env` 中把 NOTIFY_CHANNELS 改成 {', '.join(CHANNELS)} "
        "中的一个或几个（逗号分隔）。",
    )


def _register_settings_secrets(settings: Settings) -> None:
    register_secrets(
        _secret(settings.slack_webhook_url),
        _secret(settings.feishu_webhook_url),
        _secret(settings.discord_webhook_url),
        _secret(settings.telegram_bot_token),
    )


def _client_problem(exc: Exception) -> ChannelResult:
    """Why no HTTP client could be built: a proxy or certificate setting (values not shown)."""
    if isinstance(exc, ImportError):
        detail = "SOCKS 代理需要 socksio，但它没有安装"
        fix = (
            "安装 SOCKS 支持（`uv add 'httpx[socks]'`）或取消 ALL_PROXY（`unset ALL_PROXY`），"
            "然后运行 `uv run landed notify test`。"
        )
    elif isinstance(exc, OSError):  # FileNotFoundError / ssl.SSLError from the CA bundle
        setting = next(
            (name for name in _CERT_SETTINGS if os.environ.get(name)), " / ".join(_CERT_SETTINGS)
        )
        detail = f"证书设置无法使用（{setting}，{type(exc).__name__}）"
        fix = (
            f"检查 {setting} 指向的证书文件是否存在、内容是否正确，"
            f"或取消它（`unset {' '.join(_CERT_SETTINGS)}`），"
            "然后运行 `uv run landed notify test`。"
        )
    else:
        detail = f"代理设置无法使用（{type(exc).__name__}）"
        fix = (
            "检查 HTTPS_PROXY / HTTP_PROXY / ALL_PROXY"
            "（需要 http://、https:// 或 socks5:// 开头），"
            "或取消它们（`unset HTTPS_PROXY HTTP_PROXY ALL_PROXY`），"
            "然后运行 `uv run landed notify test`。"
        )
    return ChannelResult(channel="", ok=False, status="failed", detail=detail, fix=fix)


def normalize_channels(channels: Sequence[str]) -> list[str]:
    """Lower-cased channel names without blanks or duplicates (order kept)."""
    return list(dict.fromkeys(name.strip().lower() for name in channels if name.strip()))


def send(
    notification: Notification,
    *,
    settings: Settings,
    channels: Sequence[str] | None = None,
    http: httpx.Client | None = None,
    runner: Runner | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[ChannelResult]:
    """Send ``notification`` to ``channels`` (default ``NOTIFY_CHANNELS``). Never raises.

    Args:
        notification: The message.
        settings: Webhook URLs, Telegram token / chat ID and the default channel list.
        channels: Channel names (case-insensitive, duplicates ignored); unknown names fail.
        http: An ``httpx.Client`` to use (tests pass one with ``httpx.MockTransport``); by
            default a private client with a 10 s timeout is created and closed.
        runner: Runs the ``osascript`` argument list (tests pass a fake); default
            ``subprocess.run`` without a shell, only on macOS.
        sleep: Wait between retries (tests pass a no-op).

    Returns:
        One :class:`ChannelResult` per requested channel, in request order. Failures are also
        logged as one redacted INFO line each (log file only unless ``--verbose``).
    """
    wanted = normalize_channels(settings.notify_channels if channels is None else channels)
    _register_settings_secrets(settings)
    owned: httpx.Client | None = None
    client_problem: ChannelResult | None = None
    if http is None and any(channel in _CHECKS for channel in wanted):
        try:  # proxies come from ALL_PROXY / HTTPS_PROXY…, read here: a bad one must not raise
            owned = httpx.Client(timeout=HTTP_TIMEOUT_S, follow_redirects=False)
        except Exception as exc:  # any client error becomes a result, never a raise
            client_problem = _client_problem(exc)
    client = http or owned
    results: list[ChannelResult] = []
    try:
        for channel in wanted:
            try:
                if channel == "macos":
                    result = _send_macos(notification, runner)
                elif channel in _CHECKS and client is not None:
                    result = _send_webhook(channel, notification, settings, client, sleep)
                elif channel in _CHECKS and client_problem is not None:
                    result = client_problem.model_copy(update={"channel": channel})
                else:
                    result = _unknown(channel)
            except Exception as exc:  # never let a notification break the caller
                result = ChannelResult(
                    channel=channel,
                    ok=False,
                    status="failed",
                    detail=f"发送时出现意外错误（{type(exc).__name__}）",
                    fix="加 `--verbose` 运行 `uv run landed --verbose notify test` 查看详情。",
                )
            if not result.ok:
                logger.info("通知渠道 %s 未发送：%s", channel, result.detail)
            results.append(result)
    finally:
        if owned is not None:
            owned.close()
    return results
