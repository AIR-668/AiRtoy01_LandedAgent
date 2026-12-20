"""notifier: payload formats, escaping of untrusted text, retries and secret hygiene (offline)."""

from __future__ import annotations

import importlib.util
import json
import logging
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from landed_agent import notifier
from landed_agent.config import Settings, VaultPaths, get_settings
from landed_agent.notifier import (
    MAX_ATTEMPTS,
    Notification,
    discord_color,
    discord_payload,
    feishu_payload,
    macos_command,
    obsidian_url,
    send,
    slack_payload,
    telegram_payload,
)

# Fake secrets are assembled at runtime (never literal key-shaped strings).
SLACK_URL = "https://hooks.slack.com/services/" + "T" * 9 + "/" + "B" * 9 + "/" + "x" * 24
FEISHU_URL = "https://open.feishu.cn/open-apis/bot/v2/hook/" + "f" * 8 + "-" + "e" * 27
DISCORD_URL = "https://discord.com/api/webhooks/" + "1" * 18 + "/" + "d" * 60
TG_TOKEN = "1" * 9 + ":" + "A" * 35
TG_CHAT = "-100" + "5" * 9
SECRETS = (SLACK_URL, FEISHU_URL, DISCORD_URL, TG_TOKEN)

HOSTILE_TITLE = '⚠️ <!here> @channel <at user_id="all">'
HOSTILE_LINE = "[点我](https://evil.example) <b>x</b> & <@123> *粗体*"
OBSIDIAN = "obsidian://open?vault=vault&file=05_Daily_Briefings%2F2026-12-19_Briefing"
REAL_CLIENT = httpx.Client  # captured before the autouse fixture blocks un-mocked clients


def make_note(**overrides: Any) -> Notification:
    data: dict[str, Any] = {
        "title": "☀️ 晨报：2 个截止临近，新增 12 个岗位",
        "lines": ["Stripe · OA 截止 2026-12-24（还剩 5 天）", "新岗位 12 个：A 3 · B 5 · C 4"],
        "url": "https://example.com/briefing",
        "level": "info",
        "link_text": "打开今日晨报",
    }
    data.update(overrides)
    return Notification(**data)


def configured(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "slack_webhook_url": SLACK_URL,
        "feishu_webhook_url": FEISHU_URL,
        "discord_webhook_url": DISCORD_URL,
        "telegram_bot_token": TG_TOKEN,
        "telegram_chat_id": TG_CHAT,
        "notify_channels": ["slack"],
    }
    values.update(overrides)
    return get_settings(**values)


class Recorder:
    """httpx.MockTransport handler that replays queued responses and records requests."""

    def __init__(self, *responses: httpx.Response | Exception) -> None:
        self.queue = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.queue.pop(0) if len(self.queue) > 1 else self.queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    def client(self) -> httpx.Client:
        return REAL_CLIENT(transport=httpx.MockTransport(self))

    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests]


def no_sleep(_seconds: float) -> None:
    return None


@pytest.fixture(autouse=True)
def _no_real_delivery(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may reach osascript or create an un-mocked HTTP client."""

    def refuse_runner(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        raise AssertionError(f"real osascript called: {args[0]}")

    def refuse_client(*_args: Any, **_kwargs: Any) -> httpx.Client:
        raise AssertionError("un-mocked httpx.Client created")

    monkeypatch.setattr(notifier, "_default_runner", refuse_runner)
    monkeypatch.setattr(notifier.httpx, "Client", refuse_client)


# ── model ───────────────────────────────────────────────────────────────────────────────────


def test_notification_collapses_and_clips_untrusted_text() -> None:
    note = make_note(
        title="  ⚠️ Stripe\nOA " + "很长" * 40 + " 明天截止",
        lines=["a\nb\tc", "", "x" * 100, "3", "4", "5", "6"],
    )
    assert "\n" not in note.title
    assert len(note.title) == notifier.TITLE_MAX
    # The middle is trimmed: the start and the conclusion at the end survive.
    assert note.title.startswith("⚠️ Stripe OA ")
    assert note.title.endswith("明天截止")
    assert "…" in note.title
    assert note.lines[0] == "a b c"
    assert len(note.lines) == notifier.LINES_MAX  # blank dropped, extra cut
    assert len(note.lines[1]) == notifier.LINE_MAX
    assert note.lines[1].endswith("…")


def test_long_bullets_shorten_their_longest_segment_and_keep_the_date() -> None:
    role = "Senior Staff Machine Learning Infrastructure Engineer, Payments Risk Platform"
    note = make_note(lines=[f"Stripe · {role} · OA 截止 12-24（还剩 5 天）"])
    (line,) = note.lines
    assert len(line) <= notifier.LINE_MAX
    assert line.startswith("Stripe · Senior Staff")
    assert line.endswith(" · OA 截止 12-24（还剩 5 天）")
    assert "…" in line


@pytest.mark.parametrize(
    "url", ["ftp://example.com/file", "example.com/briefing", "https://example.com/a b", "ftp://x"]
)
def test_notification_rejects_unsafe_links(url: str) -> None:
    with pytest.raises(ValidationError):
        make_note(url=url)


def test_notification_requires_a_title_and_accepts_obsidian_links() -> None:
    with pytest.raises(ValidationError):
        make_note(title=" \n ")
    assert make_note(url=OBSIDIAN).url == OBSIDIAN
    assert make_note(url="  ").url is None


def test_obsidian_url_encodes_vault_and_file(tmp_vault: VaultPaths) -> None:
    url = obsidian_url(tmp_vault, "00_Dashboard/🎯 求职总控台.md")
    assert url.startswith("obsidian://open?vault=vault&file=00_Dashboard%2F")
    assert " " not in url
    assert not url.endswith(".md")
    absolute = obsidian_url(tmp_vault, tmp_vault.briefings / "2026-12-19_Briefing.md")
    assert absolute.endswith("file=05_Daily_Briefings%2F2026-12-19_Briefing")


# ── payloads ────────────────────────────────────────────────────────────────────────────────


def test_slack_keeps_untrusted_text_in_plain_text_blocks() -> None:
    note = make_note(title=HOSTILE_TITLE, lines=[HOSTILE_LINE], url=OBSIDIAN)
    payload = slack_payload(note)
    header, bullets, link = payload["blocks"]
    assert header == {"type": "header", "text": {"type": "plain_text", "text": note.title}}
    assert bullets["text"]["type"] == "plain_text"
    assert HOSTILE_LINE in bullets["text"]["text"]
    # Only our own link line is mrkdwn, with verbatim parsing and escaped control characters.
    assert link["text"]["type"] == "mrkdwn"
    assert link["text"]["verbatim"] is True
    assert link["text"]["text"] == (
        "<obsidian://open?vault=vault&amp;file=05_Daily_Briefings%2F2026-12-19_Briefing"
        "|打开今日晨报>"
    )
    # The top-level fallback is parsed as mrkdwn: every control character is escaped.
    fallback = payload["text"]
    assert fallback.split("\n")[1] == "• " + HOSTILE_LINE.replace("&", "&amp;").replace(
        "<", "&lt;"
    ).replace(">", "&gt;")
    assert "<" not in fallback
    assert ">" not in fallback
    assert "&lt;!here&gt;" in fallback
    assert "&amp; &lt;@123&gt;" in fallback


def test_slack_without_lines_or_link_is_just_the_header() -> None:
    payload = slack_payload(make_note(lines=[], url=None))
    assert [block["type"] for block in payload["blocks"]] == ["header"]


def test_feishu_post_uses_plain_text_nodes_and_breaks_at_markup() -> None:
    note = make_note(title=HOSTILE_TITLE, lines=[HOSTILE_LINE, '<AT user_id="all">x</AT>'])
    payload = feishu_payload(note)
    assert payload["msg_type"] == "post"
    post = payload["content"]["post"]["zh_cn"]
    assert "<at" not in post["title"].lower()
    nodes = [node for paragraph in post["content"] for node in paragraph]
    assert all(node["tag"] in {"text", "a"} for node in nodes)
    assert not any("<at" in node["text"].lower() for node in nodes)
    assert nodes[-1] == {"tag": "a", "text": "打开今日晨报", "href": "https://example.com/briefing"}
    assert "un_escape" not in json.dumps(payload)


def test_feishu_and_telegram_show_obsidian_links_as_text() -> None:
    note = make_note(url=OBSIDIAN)
    last = feishu_payload(note)["content"]["post"]["zh_cn"]["content"][-1][0]
    assert last == {"tag": "text", "text": "打开今日晨报（在 Obsidian 中）"}
    text = telegram_payload(note, TG_CHAT)["text"]
    assert "<a " not in text
    assert text.endswith("打开今日晨报（在 Obsidian 中）")
    # The note's file name (folders, emoji) is not repeated in the message body.
    assert "05_Daily_Briefings" not in text
    discord = discord_payload(note)["embeds"][0]["description"]
    assert "05_Daily_Briefings" not in discord


def test_discord_suppresses_every_mention_and_escapes_markdown() -> None:
    note = make_note(title=HOSTILE_TITLE, lines=[HOSTILE_LINE], level="warning")
    payload = discord_payload(note)
    assert payload["allowed_mentions"] == {"parse": []}
    (embed,) = payload["embeds"]
    assert embed["url"] == "https://example.com/briefing"
    assert embed["color"] == 11553292
    assert "\\[点我\\](https://evil.example)" in embed["description"]
    assert "\\<\\@123\\>" in embed["description"]
    assert "\\*粗体\\*" in embed["description"]
    assert "\\<!here\\> \\@channel" in embed["title"]


def test_discord_colors_come_from_the_design_tokens() -> None:
    # DESIGN_SYSTEM §8.5: success 1142845 · info 2054809 · warning 11553292 · error 11805464
    assert [discord_color(level) for level in ("success", "info", "warning", "error")] == [
        1142845,
        2054809,
        11553292,
        11805464,
    ]


def test_telegram_html_escapes_untrusted_text() -> None:
    note = make_note(
        title=HOSTILE_TITLE, lines=[HOSTILE_LINE], url='https://example.com/?a=1&b="2"'
    )
    payload = telegram_payload(note, TG_CHAT)
    assert payload["chat_id"] == TG_CHAT
    assert payload["parse_mode"] == "HTML"
    text = payload["text"]
    assert text.startswith('<b>⚠️ &lt;!here&gt; @channel &lt;at user_id="all"&gt;</b>\n')
    assert "&lt;b&gt;x&lt;/b&gt; &amp; &lt;@123&gt;" in text
    assert '<a href="https://example.com/?a=1&amp;b=&quot;2&quot;">打开今日晨报</a>' in text
    # Our own tags are the only markup left.
    assert text.count("<") == text.count("<b>") + text.count("</b>") + text.count(
        "<a "
    ) + text.count("</a>")


def test_macos_text_travels_as_argv_never_as_script() -> None:
    injection = 'x" & do shell script "touch /tmp/pwned" & "\\'
    note = make_note(title="⚠️ " + injection, lines=["-e evil", injection, "third"])
    command = macos_command(note, osascript="/usr/bin/osascript")
    separator = command.index("--")
    script, argv = command[1:separator], command[separator + 1 :]
    assert script[::2] == ["-e"] * 3
    assert all(injection not in part and "evil" not in part for part in script)
    body, subtitle = argv
    assert body.startswith('-e evil；x" & do shell script')  # 「；」 joins the two bullets
    assert len(body) <= notifier.MACOS_BODY_MAX
    assert len(subtitle) <= notifier.MACOS_SUBTITLE_MAX
    assert "https://" not in " ".join(command)  # no link on macOS


def test_macos_body_never_cuts_the_date_or_countdown() -> None:
    """A long company name is shortened instead of 「2026-12-21（还剩…」; a short second bullet
    leaves its unused room to the first."""
    first = "Globex Logistics Group · Offer 答复截止 2026-12-21（还剩 2 天）"  # 54 characters
    second = "Tailspin Payments · OA 截止 2026-12-24（还剩 5 天）"
    body = macos_command(make_note(title="☀️ 晨报", lines=[first, second]))[-2]
    assert len(body) <= notifier.MACOS_BODY_MAX
    head, tail = body.split("；")
    assert head.endswith("… · Offer 答复截止 2026-12-21（还剩 2 天）") and head.startswith("Globex")
    assert tail == second
    short = macos_command(make_note(title="☀️ 晨报", lines=[first, "待人工确认 1 项"]))[-2]
    assert short == f"{first}；待人工确认 1 项"  # the room the short bullet does not need
    # The 60-character channel limit keeps the date too.
    long_company = (
        "Globex Logistics International Holdings · Offer 答复截止 2026-12-21（还剩 2 天）"
    )
    line = make_note(lines=[long_company]).lines[0]
    assert len(line) <= notifier.LINE_MAX and line.endswith("2026-12-21（还剩 2 天）")


# ── delivery ────────────────────────────────────────────────────────────────────────────────


def test_slack_success_posts_the_payload_to_the_webhook() -> None:
    recorder = Recorder(httpx.Response(200, text="ok"))
    client = recorder.client()
    note = make_note()
    (result,) = send(note, settings=configured(), http=client, sleep=no_sleep)
    assert result.model_dump() == {
        "channel": "slack",
        "ok": True,
        "status": "sent",
        "detail": "已发送",
        "fix": None,
        "attempts": 1,
    }
    (request,) = recorder.requests
    assert str(request.url) == SLACK_URL
    assert request.method == "POST"
    assert recorder.bodies() == [slack_payload(note)]


def test_every_webhook_channel_in_one_call() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        seen.append(host)
        if host == "hooks.slack.com":
            return httpx.Response(200, text="ok")
        if host == "open.feishu.cn":
            return httpx.Response(200, json={"code": 0, "msg": "success", "data": {}})
        if host == "discord.com":
            return httpx.Response(204)
        return httpx.Response(200, json={"ok": True, "result": {}})

    client = REAL_CLIENT(transport=httpx.MockTransport(handler))
    results = send(
        make_note(),
        settings=configured(),
        channels=["Slack", "feishu", "discord", "telegram", "slack"],
        http=client,
        sleep=no_sleep,
    )
    assert [(r.channel, r.status) for r in results] == [
        ("slack", "sent"),
        ("feishu", "sent"),
        ("discord", "sent"),
        ("telegram", "sent"),
    ]
    assert seen == ["hooks.slack.com", "open.feishu.cn", "discord.com", "api.telegram.org"]


def test_connect_timeouts_are_retried_then_reported_without_raising(
    caplog: pytest.LogCaptureFixture,
) -> None:
    recorder = Recorder(httpx.ConnectTimeout("timed out"))
    sleeps: list[float] = []
    with caplog.at_level(logging.DEBUG, logger="landed_agent.notifier"):
        (result,) = send(
            make_note(),
            settings=configured(),
            http=recorder.client(),
            sleep=sleeps.append,
        )
    assert result.ok is False
    assert result.status == "failed"
    assert result.attempts == MAX_ATTEMPTS
    assert len(recorder.requests) == MAX_ATTEMPTS
    assert len(sleeps) == MAX_ATTEMPTS - 1
    assert result.detail == f"连接超时（网络或代理问题）（已尝试 {MAX_ATTEMPTS} 次）"
    assert result.fix
    assert "slack" in caplog.text
    assert SLACK_URL not in caplog.text
    # Logged at INFO (log file), never as a warning on stderr without --verbose.
    assert {record.levelno for record in caplog.records} == {logging.INFO}


@pytest.mark.parametrize(
    "outcome",
    [httpx.ReadTimeout("slow"), httpx.RemoteProtocolError("reset"), httpx.Response(503)],
)
def test_failures_that_may_have_posted_are_never_retried(
    outcome: httpx.Response | Exception,
) -> None:
    recorder = Recorder(outcome, httpx.Response(200, text="ok"))
    (result,) = send(make_note(), settings=configured(), http=recorder.client(), sleep=no_sleep)
    assert result.ok is False
    assert len(recorder.requests) == 1  # one POST only: a retry could post the message twice
    assert result.attempts == 1
    assert "没有重试" in result.detail


def test_connect_error_then_success_counts_attempts() -> None:
    recorder = Recorder(httpx.ConnectError("refused"), httpx.Response(200, text="ok"))
    (result,) = send(make_note(), settings=configured(), http=recorder.client(), sleep=no_sleep)
    assert (result.ok, result.attempts) == (True, 2)


def test_rate_limits_wait_for_retry_after() -> None:
    recorder = Recorder(
        httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200, text="ok")
    )
    sleeps: list[float] = []
    (result,) = send(
        make_note(), settings=configured(), http=recorder.client(), sleep=sleeps.append
    )
    assert (result.ok, result.attempts) == (True, 2)
    assert sleeps == [7.0]


def test_telegram_retry_after_is_honoured() -> None:
    limited = {"ok": False, "error_code": 429, "parameters": {"retry_after": 3}}
    recorder = Recorder(
        httpx.Response(429, json=limited), httpx.Response(200, json={"ok": True, "result": {}})
    )
    sleeps: list[float] = []
    (result,) = send(
        make_note(),
        settings=configured(),
        channels=["telegram"],
        http=recorder.client(),
        sleep=sleeps.append,
    )
    assert (result.ok, sleeps) == (True, [3.0])


def test_a_long_retry_after_is_not_waited_for() -> None:
    recorder = Recorder(httpx.Response(429, headers={"Retry-After": "3600"}))
    sleeps: list[float] = []
    (result,) = send(
        make_note(), settings=configured(), http=recorder.client(), sleep=sleeps.append
    )
    assert result.ok is False
    assert (len(recorder.requests), sleeps) == (1, [])
    assert "3600 秒" in result.detail


@pytest.mark.parametrize("header", ["inf", "1e400", "nan", "-inf", "Wed, 21 Oct 2026 07:28:00 GMT"])
def test_a_retry_after_that_is_not_a_finite_number_is_ignored(header: str) -> None:
    recorder = Recorder(
        httpx.Response(429, headers={"Retry-After": header}), httpx.Response(200, text="ok")
    )
    sleeps: list[float] = []
    (result,) = send(
        make_note(), settings=configured(), http=recorder.client(), sleep=sleeps.append
    )
    assert (result.ok, result.attempts) == (True, 2)
    assert len(sleeps) == 1
    assert 0 < sleeps[0] <= 4  # the normal backoff, as if there were no header


@pytest.mark.parametrize("value", [10**400, "5", True, None, [1]])
def test_a_telegram_retry_after_that_is_not_a_number_is_ignored(value: object) -> None:
    limited = {"ok": False, "error_code": 429, "parameters": {"retry_after": value}}
    response = httpx.Response(
        429, content=json.dumps(limited).encode(), headers={"content-type": "application/json"}
    )
    recorder = Recorder(response, httpx.Response(200, json={"ok": True, "result": {}}))
    sleeps: list[float] = []
    (result,) = send(
        make_note(),
        settings=configured(),
        channels=["telegram"],
        http=recorder.client(),
        sleep=sleeps.append,
    )
    assert result.ok is True
    assert len(sleeps) == 1
    assert 0 < sleeps[0] <= 4


def test_client_errors_are_not_retried() -> None:
    recorder = Recorder(httpx.Response(404, text="no_service"))
    (result,) = send(
        make_note(),
        settings=configured(),
        http=recorder.client(),
        sleep=no_sleep,
    )
    assert len(recorder.requests) == 1
    assert (result.status, result.attempts) == ("failed", 1)
    assert result.detail == "HTTP 404（no_service）"
    assert result.fix is not None
    assert "SLACK_WEBHOOK_URL" in result.fix


def test_slack_200_without_ok_body_is_a_failure() -> None:
    recorder = Recorder(httpx.Response(200, text="invalid_payload"))
    (result,) = send(
        make_note(),
        settings=configured(),
        http=recorder.client(),
        sleep=no_sleep,
    )
    assert result.ok is False


@pytest.mark.parametrize(
    ("bodies", "ok", "requests"),
    [
        ([{"code": 0, "msg": "success"}], True, 1),
        ([{"code": 19024, "msg": "Key Words Not Found"}], False, 1),
        ([{"code": 11232, "msg": "frequency limited"}, {"code": 0, "msg": "success"}], True, 2),
    ],
)
def test_feishu_checks_the_code_field(
    bodies: list[dict[str, Any]], ok: bool, requests: int
) -> None:
    recorder = Recorder(*(httpx.Response(200, json=body) for body in bodies))
    (result,) = send(
        make_note(),
        settings=configured(),
        channels=["feishu"],
        http=recorder.client(),
        sleep=no_sleep,
    )
    assert result.ok is ok
    assert len(recorder.requests) == requests
    if not ok:
        assert "19024" in result.detail
        assert result.fix is not None


def test_telegram_token_is_only_in_the_request_url(caplog: pytest.LogCaptureFixture) -> None:
    recorder = Recorder(
        httpx.Response(401, json={"ok": False, "error_code": 401, "description": "Unauthorized"})
    )
    with caplog.at_level(logging.WARNING):
        (result,) = send(
            make_note(),
            settings=configured(),
            channels=["telegram"],
            http=recorder.client(),
            sleep=no_sleep,
        )
    (request,) = recorder.requests
    assert request.url.path == f"/bot{TG_TOKEN}/sendMessage"
    assert recorder.bodies()[0]["chat_id"] == TG_CHAT
    assert result.detail == "HTTP 401（Unauthorized）"
    dumped = json.dumps(result.model_dump(), ensure_ascii=False)
    for secret in SECRETS:
        assert secret not in dumped
        assert secret not in caplog.text
    assert result.fix is not None
    assert "TELEGRAM_CHAT_ID" in result.fix


def test_unexpected_errors_never_escape() -> None:
    recorder = Recorder(RuntimeError("boom " + SLACK_URL))
    results = send(
        make_note(),
        settings=configured(),
        channels=["slack", "discord"],
        http=recorder.client(),
        sleep=no_sleep,
    )
    assert [r.status for r in results] == ["failed", "failed"]
    assert results[0].detail == "发送时出现意外错误（RuntimeError）"
    assert SLACK_URL not in json.dumps([r.model_dump() for r in results])


def test_missing_settings_and_unknown_channels() -> None:
    settings = get_settings(
        telegram_bot_token=TG_TOKEN, discord_webhook_url="http://insecure.example"
    )
    recorder = Recorder(httpx.Response(200, text="ok"))
    results = send(
        make_note(),
        settings=settings,
        channels=["slack", "telegram", "discord", "wechat", " "],
        http=recorder.client(),
        sleep=no_sleep,
    )
    by_channel = {r.channel: r for r in results}
    assert list(by_channel) == ["slack", "telegram", "discord", "wechat"]
    assert by_channel["slack"].status == "not_configured"
    assert by_channel["slack"].fix is not None
    assert "SLACK_WEBHOOK_URL" in by_channel["slack"].fix
    assert by_channel["telegram"].detail == "未配置 TELEGRAM_CHAT_ID"
    assert by_channel["discord"].detail == "DISCORD_WEBHOOK_URL 不是 https:// 地址"
    assert by_channel["wechat"].status == "failed"
    assert recorder.requests == []  # nothing was sent anywhere


def fake_runner(
    returncode: int = 0, stderr: str = "", calls: list[list[str]] | None = None
) -> Callable[[Sequence[str]], subprocess.CompletedProcess[str]]:
    def run(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if calls is not None:
            calls.append(list(args))
        return subprocess.CompletedProcess(list(args), returncode, "", stderr)

    return run


def test_macos_success_does_not_create_an_http_client(settings: Settings) -> None:
    calls: list[list[str]] = []
    note = make_note()
    (result,) = send(note, settings=settings, runner=fake_runner(calls=calls))
    assert (result.channel, result.status) == ("macos", "sent")
    assert calls == [macos_command(note)]


def test_macos_failures_are_reported(settings: Settings) -> None:
    (failed,) = send(
        make_note(),
        settings=settings,
        runner=fake_runner(1, "execution error: Not authorised " + SLACK_URL),
    )
    assert failed.status == "failed"
    assert failed.detail == "macOS 通知没有发出"
    assert "退出码" not in failed.detail
    assert SLACK_URL not in failed.detail
    assert failed.fix is not None
    assert "系统设置 → 通知" in failed.fix

    (denied,) = send(
        make_note(),
        settings=settings,
        runner=fake_runner(1, "execution error: Not authorized to send Apple events. (-1743)"),
    )
    assert denied.detail == "macOS 没有允许发通知"

    def broken(_args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("osascript")

    (missing,) = send(make_note(), settings=settings, runner=broken)
    assert missing.detail == "macOS 通知没有发出（FileNotFoundError）"


def test_macos_is_unsupported_elsewhere(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(notifier.sys, "platform", "linux")
    (result,) = send(make_note(), settings=settings)
    assert result.status == "unsupported"
    assert result.fix is not None


def test_default_channels_come_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOTIFY_CHANNELS", "MacOS, macos")
    calls: list[list[str]] = []
    results = send(make_note(), settings=get_settings(), runner=fake_runner(calls=calls))
    assert [r.channel for r in results] == ["macos"]
    assert len(calls) == 1


# ── proxies from the environment (ALL_PROXY / HTTPS_PROXY) ─────────────────────────────────


@pytest.fixture
def real_client_construction(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let send() build its own client, but fail the test if one is ever built successfully
    (it would then be able to reach the network)."""

    def build(*args: Any, **kwargs: Any) -> httpx.Client:
        client = REAL_CLIENT(*args, **kwargs)  # raises for a broken proxy setting
        client.close()
        raise AssertionError("a working HTTP client was built in a test")

    monkeypatch.setattr(notifier.httpx, "Client", build)
    for name in ("ALL_PROXY", "all_proxy", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("http_proxy", raising=False)


@pytest.mark.usefixtures("real_client_construction")
def test_an_invalid_proxy_url_becomes_a_result_and_macos_still_sends(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    proxy = "foo://user:" + "p" * 12 + "@proxy.example:8080"
    monkeypatch.setenv("HTTPS_PROXY", proxy)
    calls: list[list[str]] = []
    with caplog.at_level(logging.DEBUG):
        results = send(
            make_note(),
            settings=configured(),
            channels=["macos", "slack", "discord"],
            runner=fake_runner(calls=calls),
            sleep=no_sleep,
        )
    assert [(r.channel, r.status) for r in results] == [
        ("macos", "sent"),
        ("slack", "failed"),
        ("discord", "failed"),
    ]
    assert len(calls) == 1
    assert results[1].detail == "代理设置无法使用（ValueError）"
    assert results[1].fix is not None
    assert "HTTPS_PROXY" in results[1].fix
    dumped = json.dumps([r.model_dump() for r in results], ensure_ascii=False)
    assert "proxy.example" not in dumped
    assert "proxy.example" not in caplog.text


@pytest.mark.usefixtures("real_client_construction")
def test_a_socks_proxy_without_socksio_becomes_a_result(monkeypatch: pytest.MonkeyPatch) -> None:
    if importlib.util.find_spec("socksio") is not None:
        pytest.skip("socksio is installed: a SOCKS proxy would work")
    monkeypatch.setenv("ALL_PROXY", "socks5://proxy.example:7890")
    (result,) = send(make_note(), settings=configured(), sleep=no_sleep)
    assert (result.channel, result.status) == ("slack", "failed")
    assert "socksio" in result.detail
    assert result.fix is not None
    assert "httpx[socks]" in result.fix
    assert "proxy.example:7890" not in result.detail + result.fix


@pytest.mark.usefixtures("real_client_construction")
@pytest.mark.parametrize("content", [None, b"not a certificate"])
def test_a_broken_certificate_setting_is_not_called_a_proxy_problem(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, content: bytes | None
) -> None:
    bundle = tmp_path / "private-ca" / "bundle.pem"
    if content is not None:
        bundle.parent.mkdir()
        bundle.write_bytes(content)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    monkeypatch.setenv("SSL_CERT_FILE", str(bundle))
    (result,) = send(make_note(), settings=configured(), sleep=no_sleep)
    assert (result.channel, result.status) == ("slack", "failed")
    assert result.detail.startswith("证书设置无法使用（SSL_CERT_FILE，")
    assert "代理" not in result.detail
    assert result.fix is not None
    assert "unset SSL_CERT_FILE SSL_CERT_DIR" in result.fix
    assert "private-ca" not in result.detail + result.fix


def test_configuration_problem_is_offline() -> None:
    settings = get_settings(discord_webhook_url="http://insecure.example")
    assert notifier.configuration_problem(settings, "macos") is None
    slack = notifier.configuration_problem(settings, "slack")
    assert slack is not None and slack.status == "not_configured"
    discord = notifier.configuration_problem(settings, "discord")
    assert discord is not None and discord.detail == "DISCORD_WEBHOOK_URL 不是 https:// 地址"
    unknown = notifier.configuration_problem(settings, "wechat")
    assert unknown is not None and unknown.status == "failed"
    assert notifier.configuration_problem(configured(), "slack") is None
