"""`landed notify test`, `landed schedule …` and `landed doctor` end to end (offline, mocked)."""

from __future__ import annotations

import functools
import json
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest
import typer
from rich.cells import cell_len
from typer.testing import CliRunner, Result

from landed_agent import cli_ops, doctor, notifier, scheduler, ui
from landed_agent.cli import LandedGroup, main
from landed_agent.cli import app as cli_app
from landed_agent.config import reset_settings_cache
from tests.help_support import help_problems, render_help

ROOT = Path(__file__).resolve().parents[1]
ENV = {"COLUMNS": "200", "NO_COLOR": "1"}
SLACK_URL = "https://hooks.slack.com/services/" + "T" * 9 + "/" + "B" * 9 + "/" + "y" * 24
REAL_SEND = notifier.send
REAL_RUN_CHECKS = doctor.run_checks


def make_app() -> typer.Typer:
    root = typer.Typer(cls=LandedGroup, no_args_is_help=True, add_completion=False)
    root.callback()(main)
    root.add_typer(cli_ops.notify_app, name="notify")
    root.add_typer(cli_ops.schedule_app, name="schedule")
    root.command("doctor", help=cli_ops.DOCTOR_HELP)(cli_ops.doctor_command)
    return root


APP = make_app()


def run(*args: str, env: dict[str, str] | None = None) -> Result:
    return CliRunner().invoke(APP, list(args), env={**ENV, **(env or {})})


def run_json(*args: str, env: dict[str, str] | None = None) -> tuple[Result, dict[str, Any]]:
    result = run("--json", *args, env=env)
    return result, json.loads(result.stdout)


class Launchctl:
    def __init__(self) -> None:
        self.loaded = False
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        args = list(args)
        self.calls.append(args)
        if args[0] == "bootstrap":
            self.loaded = True
        elif args[0] == "bootout":
            self.loaded = False
        code = (0 if self.loaded else 113) if args[0] == "print" else 0
        return subprocess.CompletedProcess(args, code, "", "")


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, landed_home: Path) -> dict[str, Any]:
    """Vault copy, fake osascript / HTTP / launchctl; nothing real can be sent or installed."""
    shutil.copytree(ROOT / "vault_template", tmp_path / "vault")
    monkeypatch.setenv("LANDED_VAULT_PATH", str(tmp_path / "vault"))
    monkeypatch.setenv("LANDED_DB_PATH", str(tmp_path / "landed.db"))
    monkeypatch.delenv("LANDED_HEADLESS", raising=False)
    reset_settings_cache()

    osascript_calls: list[list[str]] = []
    requests: list[httpx.Request] = []

    def runner(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        osascript_calls.append(list(args))
        return subprocess.CompletedProcess(list(args), 0, "", "")

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, text="ok")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(
        cli_ops.notifier,
        "send",
        functools.partial(REAL_SEND, runner=runner, http=client, sleep=lambda _s: None),
    )

    # The repository the scheduler sees is $LANDED_HOME (conftest): give it the real scripts.
    (landed_home / "scripts" / "launchd").mkdir(parents=True)
    shutil.copy2(ROOT / "scripts" / "run_daily.sh", landed_home / "scripts" / "run_daily.sh")
    shutil.copy2(ROOT / scheduler.TEMPLATE_RELATIVE, landed_home / scheduler.TEMPLATE_RELATIVE)
    launchctl = Launchctl()
    agents = tmp_path / "LaunchAgents"
    monkeypatch.setattr(scheduler, "run_launchctl", launchctl)
    monkeypatch.setattr(scheduler, "launchd_available", lambda: True)
    monkeypatch.setattr(scheduler, "default_agents_dir", lambda: agents)

    fake_probes = doctor.Probes(
        which=lambda name: f"/usr/local/bin/{name}",
        daily_which=lambda name: f"/usr/local/bin/{name}",
        has_module=lambda _name: True,
        cdp_listening=lambda _port: False,
        renderers=lambda: ["chromium"],
        schedule=functools.partial(scheduler.status, uid=501),  # fake launchd, even without getuid
        developer_tools=lambda: True,
        python_version=(3, 12, 1),
        platform_name="darwin",
    )
    monkeypatch.setattr(
        cli_ops.doctor, "run_checks", functools.partial(REAL_RUN_CHECKS, probes=fake_probes)
    )
    return {
        "osascript": osascript_calls,
        "requests": requests,
        "launchctl": launchctl,
        "agents": agents,
    }


def fill_vault_with_examples(tmp_path: Path) -> None:
    profile = tmp_path / "vault" / "01_Profile_Base"
    for example in profile.glob("*.example.*"):
        shutil.copy2(example, profile / example.name.replace(".example.", "."))


def authorize_gmail(landed_home: Path) -> None:
    info = {
        "token": "fake-access-token",
        "refresh_token": "fake-refresh-token",
        "client_id": "landed-test.apps.googleusercontent.com",
        "client_secret": "fake-" + "client-secret",
        "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
        "expiry": "2099-01-01T00:00:00Z",
    }
    token = landed_home / "token.json"
    token.write_text(json.dumps(info), encoding="utf-8")
    token.chmod(0o600)


# ── notify ──────────────────────────────────────────────────────────────────────────────────


def test_notify_test_sends_to_the_configured_channels(_offline: dict[str, Any]) -> None:
    result, data = run_json(
        "notify", "test", env={"NOTIFY_CHANNELS": "macos,slack", "SLACK_WEBHOOK_URL": SLACK_URL}
    )
    assert result.exit_code == 0, result.output
    assert data["ok"] is True
    assert data["channels"] == ["macos", "slack"]
    assert (data["sent"], data["failed"]) == (2, 0)
    (osascript,) = _offline["osascript"]
    assert osascript[-1].startswith("✅ 测试通知")
    (request,) = _offline["requests"]
    body = json.loads(request.content)
    assert body["blocks"][0]["text"]["text"] == "✅ 测试通知：Landed Agent 可以给你发消息"
    assert "打开求职总控台" in body["blocks"][-1]["text"]["text"]
    assert SLACK_URL not in result.stdout


def test_notify_test_failure_exits_1_with_every_result(_offline: dict[str, Any]) -> None:
    result, data = run_json("notify", "test", "--channel", "macos", "-c", "telegram")
    assert result.exit_code == 1
    assert data["ok"] is False
    error = data["error"]
    assert error["code"] == "notify_failed"
    assert "Telegram：未配置 TELEGRAM_BOT_TOKEN" in error["why"]
    # retry only the failed channel: macOS already worked and must not get a second message
    assert "`uv run landed notify test --channel telegram`" in error["fix"]
    statuses = [(r["channel"], r["status"]) for r in error["details"]["results"]]
    assert statuses == [("macos", "sent"), ("telegram", "not_configured")]
    assert "TELEGRAM_BOT_TOKEN" in error["details"]["results"][1]["fix"]
    # Channel failures are logged to the log file only: stderr stays clean without --verbose.
    assert "通知渠道" not in result.stderr
    assert "WARNING" not in result.stderr


def test_doctor_legend_fits_80_columns() -> None:
    assert cell_len(cli_ops._LEGEND) <= 78


def test_notify_test_human_output_shows_each_channel_and_fix() -> None:
    result = run("notify", "test", "-c", "macos", "-c", "discord")
    assert result.exit_code == 1
    lines = result.stdout.splitlines()
    assert lines[:2] == ["通知测试", "✗ 有 1 个渠道没有发出（共 2 个）"]  # result line first
    assert "  ✓ macOS    已发送" in lines
    assert "  ✗ Discord  未配置 DISCORD_WEBHOOK_URL" in lines  # same ✗ as doctor
    assert "      修复：在 `.env` 中填写 DISCORD_WEBHOOK_URL" in result.stdout
    # 下一步 = a pure command (copyable) + the explanation on its own line
    assert "  下一步：uv run landed notify test --channel discord" in lines
    assert "          按上面每个渠道的「修复」处理后重新运行" in lines
    assert result.stdout.count("DISCORD_WEBHOOK_URL（") == 1  # the fix is not repeated
    assert "通知没有全部发出" not in result.stderr  # no second error block
    assert all(line == line.rstrip() for line in lines)
    ok = run("notify", "test", "--channel", "macos")
    assert ok.exit_code == 0
    assert ok.stdout.splitlines()[:2] == [
        "通知测试",
        "✓ 测试通知已发到 1 个渠道，请查看手机或电脑上的消息",
    ]


def test_notify_test_rejects_unknown_channels(_offline: dict[str, Any]) -> None:
    result = run("notify", "test", "--channel", "wechat")
    assert result.exit_code == 2
    assert _offline["osascript"] == []
    json_result, data = run_json("notify", "test", "--channel", "wechat")
    assert json_result.exit_code == 2
    assert data["error"]["code"] == "usage_error"


@pytest.mark.parametrize("value", [" , ", "", "none"])
def test_notify_test_without_channels_is_a_config_error(value: str) -> None:
    result, data = run_json("notify", "test", env={"NOTIFY_CHANNELS": value})
    assert result.exit_code == 1
    assert data["error"]["code"] == "notify_no_channels"


def test_notify_help_shows_a_readable_metavar() -> None:
    result = run("notify", "test", "--help")
    assert re.search(r"--channel\s+-c\s+<渠道>", result.stdout), result.stdout
    assert "可选：macos / slack / feishu / discord / telegram" in result.stdout
    assert "list[str]" not in result.stdout


@pytest.mark.parametrize("columns", [60, 80])
def test_help_texts_are_never_clipped(columns: int) -> None:
    channel_help = run("notify", "test", "--help", env={"COLUMNS": str(columns)}).stdout
    words = set(re.findall(r"[a-z]+", channel_help))
    for name in ("macos", "slack", "feishu", "discord", "telegram"):
        assert name in words, (name, channel_help)
    for args in (
        (),
        ("notify",),
        ("notify", "test"),
        ("schedule",),
        ("schedule", "install"),
        ("schedule", "uninstall"),
        ("schedule", "status"),
        ("doctor",),
    ):
        result = render_help(APP, args, columns)
        assert result.exit_code == 0, result.output
        assert not help_problems(result.output, columns), result.output


# ── schedule (v1.x: CI only, run with LANDED_ENABLE_V1X=1) ─────────────────────────────────


def test_schedule_group_is_off_and_hidden_in_v1_0() -> None:
    result, data = run_json("schedule", "status")
    assert result.exit_code == 2
    assert data["error"]["code"] == "feature_disabled"
    assert "LANDED_ENABLE_V1X=1" in data["error"]["fix"]
    assert "uv run landed brief run" in data["error"]["fix"]
    root_help = CliRunner().invoke(cli_app, ["--help"], env=ENV).stdout
    for group in ("schedule", "apply", "chrome"):
        assert f"│ {group} " not in root_help
    assert "│ brief " in root_help
    assert run("schedule", "install", "--help").exit_code == 0  # help stays readable


@pytest.mark.v1x
def test_schedule_install_status_uninstall(_offline: dict[str, Any]) -> None:
    agents: Path = _offline["agents"]
    result, data = run_json("schedule", "install", "--time", "07:45")
    assert result.exit_code == 0, result.output
    assert data["action"] == "installed"
    assert (data["loaded"], data["time"], data["repo_matches"]) == (True, "07:45", True)
    plist = plistlib.loads((agents / scheduler.PLIST_NAME).read_bytes())
    assert plist["StartCalendarInterval"] == {"Hour": 7, "Minute": 45}
    assert plist["EnvironmentVariables"] == {"LANDED_HEADLESS": "1"}

    status, state = run_json("schedule", "status")
    assert status.exit_code == 0
    assert (state["installed"], state["loaded"]) == (True, True)
    assert state["next_run_at"] is not None

    human = run("schedule", "status")
    assert "  ✓ 每天 07:45（只读，不会投递）" in human.stdout
    assert "下次运行" in human.stdout

    removed, gone = run_json("schedule", "uninstall")
    assert removed.exit_code == 0
    assert gone["action"] == "uninstalled"
    assert not (agents / scheduler.PLIST_NAME).exists()
    again = run("schedule", "uninstall")
    assert "每日晨报没有安装，不需要卸载" in again.stdout


@pytest.mark.v1x
def test_schedule_uninstall_next_step_is_a_pure_command() -> None:
    assert run("schedule", "install").exit_code == 0
    lines = run("schedule", "uninstall").stdout.splitlines()
    assert "  下一步：uv run landed schedule install" in lines
    assert "          想恢复每天自动运行时用这条命令" in lines


@pytest.mark.v1x
def test_schedule_install_human_output_says_what_it_will_not_do() -> None:
    result = run("schedule", "install")
    assert result.exit_code == 0, result.output
    assert "已安装每日晨报：每天 08:00 运行（只读，不会投递）" in result.stdout
    assert "uv run landed schedule uninstall" in result.stdout
    lines = result.stdout.splitlines()
    assert "  下一步：bash scripts/run_daily.sh --dry-run" in lines  # the command alone
    assert "          预览定时任务会运行的命令（不会真的运行）" in lines
    assert all(line == line.rstrip() for line in lines)
    status = run("schedule", "status")
    assert "下次运行" in status.stdout


@pytest.mark.v1x
def test_schedule_status_warns_when_the_last_run_failed(landed_home: Path) -> None:
    assert run("schedule", "install", "--time", "07:00").exit_code == 0
    logs = landed_home / "logs" / "daily"
    (logs / "2026-12-19.log").write_text(
        "2026-12-19T07:00:01 starting\n2026-12-19T07:30:01 finished with exit code 124\n",
        encoding="utf-8",
    )
    result = run("schedule", "status", env={"COLUMNS": "80"})
    out = result.stdout
    assert "  ! 每天 07:00 · " in out  # the same ! as doctor, never a ✓
    assert re.search(r"· \d{4}-\d\d-\d\d \d\d:\d\d 的运行失败（超时）", out)  # §7.6
    assert "退出码" not in out
    assert "  下一步：tail -n 40 logs/daily/2026-12-19.log" in out
    assert not any(line.strip() in {"!", "✓", "✗", "i"} for line in out.splitlines())
    _, data = run_json("schedule", "status")
    assert (data["level"], data["fix"]) == ("warning", "tail -n 40 logs/daily/2026-12-19.log")


@pytest.mark.v1x
@pytest.mark.parametrize("value", ["7pm", "24:00", "08:61"])
def test_schedule_install_rejects_bad_times(_offline: dict[str, Any], value: str) -> None:
    result = run("schedule", "install", "--time", value)
    assert result.exit_code == 2
    assert _offline["launchctl"].calls == []
    assert "Invalid value" not in result.output  # no English click prefix
    assert f"`--time {value}` 不是有效的时间" in result.stderr
    json_result, data = run_json("schedule", "install", "--time", value)
    assert json_result.exit_code == 2
    error = data["error"]
    assert error["code"] == "invalid_time"
    assert (
        error["fix"]
        == "运行 `uv run landed schedule install --time 08:00`（08:00 换成你想要的时间）。"
    )
    assert "。 " not in error["why"] + error["fix"]


@pytest.mark.v1x
@pytest.mark.parametrize("value", ["1", "true", "yes"])
@pytest.mark.parametrize("command", ["install", "uninstall"])
def test_schedule_changes_are_refused_headless(
    _offline: dict[str, Any], command: str, value: str
) -> None:
    result, data = run_json("schedule", command, env={"LANDED_HEADLESS": value})
    assert result.exit_code == 5
    assert data["error"]["code"] == "headless_not_allowed"
    assert _offline["launchctl"].calls == []
    assert not _offline["agents"].exists()


@pytest.mark.v1x
def test_schedule_status_when_not_installed() -> None:
    result = run("schedule", "status")
    assert result.exit_code == 0
    assert "  i 未安装：不会每天自动生成晨报" in result.stdout
    assert "  下一步：uv run landed schedule install --time 08:00" in result.stdout


# ── doctor ──────────────────────────────────────────────────────────────────────────────────


def test_doctor_json_reports_failures_with_exit_1(tmp_path: Path, landed_home: Path) -> None:
    authorize_gmail(landed_home)
    missing = tmp_path / "missing"
    result, data = run_json("doctor", env={"LANDED_VAULT_PATH": str(missing)})
    assert result.exit_code == 1
    assert data["ok"] is False
    assert data["error"]["code"] == "doctor_failed"
    target = doctor.shell_path(missing, landed_home)
    fix = f"mkdir -p {target} && cp -Rn vault_template/. {target}/"
    assert data["summary"]["next_fix"] == fix
    assert f"`{fix}`" in data["error"]["fix"]
    vault = next(check for check in data["checks"] if check["key"] == "vault")
    assert (vault["ok"], vault["level"], vault["fix"]) == (False, "error", fix)
    assert data["summary"]["errors"] == 1


def test_doctor_human_checklist(tmp_path: Path, landed_home: Path) -> None:
    fill_vault_with_examples(tmp_path)
    authorize_gmail(landed_home)
    result = run("doctor")
    assert result.exit_code == 0, result.output  # warnings only
    out = result.stdout
    assert out.startswith("Landed Agent 环境自检")
    assert out.splitlines()[1].startswith("! 可以使用，有 ")
    for heading in (
        "核心 Core",
        "数据 Data",
        "凭证 Credentials",
        "浏览器 Browser",
        "自动化 Automation",
    ):
        assert heading in out
    assert "  ! 简历母版" in out
    assert "Master_Resume.md 仍是示例内容" in out
    assert "      修复：cp -n .env.example .env && chmod 600 .env" in out
    assert "      启用：uv run landed brief run" in out  # the daily schedule is v1.x
    assert "schedule install" not in out
    assert "求职 Chrome" not in out  # /apply is v1.x: no debugging-port check
    assert re.search(
        r"^结果：\d+ 项正常 · \d+ 项可选未启用 · \d+ 项警告 · \d+ 项需要修复$", out, re.M
    )
    legend = next(line for line in out.splitlines() if line.startswith("✓ 正常"))
    for word in ("正常", "可选未启用", "警告", "需要修复"):  # the tally's words
        assert word in legend
    assert "同上" not in out
    opener = "Start-Process" if sys.platform == "win32" else "open"
    assert f"  下一步（简历母版）：{opener} 'obsidian://" in out
    assert all(line == line.rstrip() for line in out.splitlines())


def test_doctor_every_row_prints_its_own_command_and_hint(
    tmp_path: Path, landed_home: Path
) -> None:
    """No 「同上」: rows sharing a command (all three profile files, the .env rows) each keep
    their own command and their own hint."""
    result = run("doctor", env={"NOTIFY_CHANNELS": "macos,slack,discord", "COLUMNS": "80"})
    _, data = run_json("doctor", env={"NOTIFY_CHANNELS": "macos,slack,discord"})
    out = result.stdout
    fixes = [c for c in data["checks"] if c["level"] != "success" and c["fix"]]
    assert out.count("修复：") + out.count("启用：") == len(fixes)
    for check in fixes:
        assert check["hint"] is None or check["hint"] in out, check
    edit = "notepad .env" if sys.platform == "win32" else "open -e .env"
    shared = [c for c in fixes if c["fix"] == edit]
    assert len(shared) >= 3  # OpenAI, 面经搜索, Slack, Discord
    # the applicant profile is only checked with the v1.x features on (/apply reads it)
    profile = [c for c in fixes if c["key"] in {"master_resume", "applicant_profile"}]
    assert len(profile) == 1
    assert all(c["fix"] for c in profile)
    assert "下一步（" in out


def test_doctor_next_step_names_how_many_items_share_the_command(
    tmp_path: Path, landed_home: Path
) -> None:
    """The repository vault without profile files: setup.sh fixes two of them (the applicant
    profile is checked with the v1.x features on); it never copies the example
    Job_Preferences.md (its searches must be the user's own)."""
    shutil.copytree(tmp_path / "vault", landed_home / "vault")
    env = {"LANDED_VAULT_PATH": str(landed_home / "vault"), "LANDED_ENABLE_V1X": "1"}
    out = run("doctor", env=env).stdout
    assert "  下一步（简历母版等 2 项）：bash scripts/setup.sh" in out.splitlines()
    assert out.count("修复：bash scripts/setup.sh") == 2  # each row still has its command
    example = "vault/01_Profile_Base/Job_Preferences.example.md"
    assert f"修复：cp -n {example} vault/01_Profile_Base/Job_Preferences.md" in out


def test_doctor_says_where_to_run_the_fixes(
    landed_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = run("doctor").stdout.splitlines()
    legend = next(n for n, line in enumerate(lines) if line.startswith("✓ 正常"))
    cd = lines[legend + 1]
    assert cd.startswith("  先进入仓库根目录：cd ")
    assert shlex.split(cd.split("：", 1)[1])[1:] == [str(landed_home.resolve())]
    monkeypatch.chdir(landed_home)
    assert "先进入仓库根目录" not in run("doctor").stdout


def test_tally_dims_only_the_label_and_the_separators() -> None:
    summary = {"passed": 3, "optional": 0, "warnings": 1, "errors": 2}
    text = cli_ops._tally(summary)
    assert text.plain == "结果：3 项正常 · 0 项可选未启用 · 1 项警告 · 2 项需要修复"
    assert not str(text.style)  # no base style: the numbers are not dimmed
    muted = {text.plain[span.start : span.end] for span in text.spans if span.style == "ld.muted"}
    assert muted == {"结果：", " · "}
    styled = {text.plain[s.start : s.end]: str(s.style) for s in text.spans}
    assert styled["2 项需要修复"] == str(ui.LEVEL_TOKENS["error"].rich_style)


def test_doctor_fix_commands_are_never_split(tmp_path: Path, landed_home: Path) -> None:
    """At 80 columns every fix command is printed whole on one line (copyable)."""
    # Extra nesting can exceed Windows MAX_PATH when the fixture already spans 80 columns.
    long_vault = tmp_path / "vault"
    if len(str(long_vault)) < 80:
        long_vault = tmp_path / ("very-long-folder-name-" * 3) / "vault"
        shutil.copytree(tmp_path / "vault", long_vault)
    env = {
        "COLUMNS": "80",
        "LANDED_VAULT_PATH": str(long_vault),
        "NOTIFY_CHANNELS": "macos,slack",
    }
    (long_vault / "01_Profile_Base" / "Master_Resume.md").unlink(missing_ok=True)
    human = run("doctor", env=env)
    _, data = run_json("doctor", env=env)
    lines = human.stdout.splitlines()
    fixes = {c["fix"] for c in data["checks"] if c["level"] != "success" and c["fix"]}
    assert len(fixes) >= 5
    assert any(cell_len(fix) > 80 for fix in fixes)
    for fix in fixes:
        assert any(fix in line for line in lines), fix
    assert all(line == line.rstrip() for line in lines)
    assert not any(line.strip() in {"!", "✓", "✗", "i"} for line in lines)


def test_doctor_json_when_healthy_enough(tmp_path: Path, landed_home: Path) -> None:
    fill_vault_with_examples(tmp_path)
    authorize_gmail(landed_home)
    result, data = run_json("doctor")
    assert result.exit_code == 0
    assert data["ok"] is True
    assert data["summary"]["healthy"] is True
    assert all(check["fix"] for check in data["checks"] if check["level"] != "success")
