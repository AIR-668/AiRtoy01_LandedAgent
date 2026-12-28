"""Tests for `landed brief run` (Typer CliRunner on a copy of the example vault, fake steps)."""

from __future__ import annotations

import functools
import json
import shutil
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
import typer
from rich.cells import cell_len
from rich.console import Console
from typer.testing import CliRunner, Result

from landed_agent import briefing, cli_brief, notifier
from landed_agent.cli import LandedGroup, main
from landed_agent.config import Settings, VaultPaths, get_settings, reset_settings_cache
from landed_agent.email_sync import SyncReport
from landed_agent.errors import ExternalServiceError, MissingCredentialError
from landed_agent.scout import ScoutReport

TEMPLATE = Path(__file__).resolve().parents[1] / "vault_template"
TODAY = date(2026, 12, 19)


def make_app() -> typer.Typer:
    """A root app like `landed` with only `brief` registered (cli.py registers it for real)."""
    root = typer.Typer(cls=LandedGroup, no_args_is_help=True, add_completion=False)
    root.callback()(main)
    root.add_typer(cli_brief.brief_app, name="brief")
    return root


APP = make_app()


def run(*args: str, columns: int = 80) -> Result:
    return CliRunner().invoke(APP, list(args), env={"COLUMNS": str(columns), "NO_COLOR": "1"})


def run_json(*args: str) -> tuple[Result, dict[str, Any]]:
    result = run("--json", *args)
    return result, json.loads(result.stdout)


class Fakes:
    """Fake steps; `calls` records what `run_morning_brief` was asked to do."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.sent: list[notifier.Notification] = []
        self.gmail_error: Exception | None = None
        self.scout_report = ScoutReport()

    def gmail(self, _s: Settings, _d: date, dry_run: bool) -> SyncReport:
        if self.gmail_error is not None:
            raise self.gmail_error
        return SyncReport(scanned=4, dry_run=dry_run)

    def scout(self, _s: Settings, _d: date, dry_run: bool) -> ScoutReport:
        return self.scout_report.model_copy(update={"dry_run": dry_run})

    def send(
        self, notification: notifier.Notification, _s: Settings
    ) -> list[notifier.ChannelResult]:
        self.sent.append(notification)
        return [
            notifier.ChannelResult(channel="macos", ok=True, status="sent"),
            notifier.ChannelResult(channel="slack", ok=False, status="not_configured"),
        ]


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Fakes:
    root = tmp_path / "vault"
    shutil.copytree(TEMPLATE, root)
    monkeypatch.setenv("LANDED_VAULT_PATH", str(root))
    monkeypatch.setenv("LANDED_DB_PATH", str(tmp_path / "landed.db"))
    reset_settings_cache()
    state = Fakes()
    real = briefing.run_morning_brief

    def fake_run(settings: Settings, **kwargs: Any) -> briefing.MorningBrief:
        state.calls.append(kwargs)
        runners = briefing.BriefRunners(gmail=state.gmail, scout=state.scout, send=state.send)
        moment = datetime(2026, 12, 19, 8, 2, tzinfo=settings.tz)
        return functools.partial(real, runners=runners, today=TODAY, now=moment)(settings, **kwargs)

    monkeypatch.setattr(briefing, "run_morning_brief", fake_run)
    return state


def vault() -> VaultPaths:
    return get_settings().paths


def assert_80_columns(text: str) -> None:
    assert all(cell_len(line) <= 80 for line in text.splitlines()), text


def test_human_output(fakes: Fakes) -> None:
    result = run("brief", "run")
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert out.startswith("✓ 晨报已生成：7 天内 2 项截止或面试，待人工确认 3 项\n")
    assert "  vault/05_Daily_Briefings/2026-12-19_Briefing.md\n" in out
    # The summary bullets come right after the path (what to do today), then the steps.
    assert (
        "  - Fabrikam AI · 电话面试 2026-12-22（还剩 3 天）\n"
        "  - Tailspin Payments · OA 截止 2026-12-24（还剩 5 天）\n"
        "  - 待人工确认 3 项：需要你决定\n"
    ) in out
    assert "    ✓ Gmail 同步    扫描 4 封" in out
    assert "    ✓ 岗位雷达      没有抓到没见过的岗位" in out
    assert "    i 面试准备      没有新的 OA / 面试邀请" in out
    assert "    ✓ 投递进度看板  已刷新 00_Dashboard/📋 投递进度看板.md" in out
    assert "  通知  macOS 已发送 · Slack 未配置" in out
    assert not any(line != line.rstrip() for line in out.splitlines())
    assert out.endswith("  下一步：在 Obsidian 里打开上面这份晨报，逐项处理今天的事\n")
    assert_80_columns(out)
    call = fakes.calls[0]
    assert call["steps"] == {"gmail", "scout", "prep"} and call["notify"] is True
    assert call["dry_run"] is False
    assert len(fakes.sent) == 1


def test_json_output_and_flags(fakes: Fakes) -> None:
    result, data = run_json("brief", "run", "--skip-gmail", "--skip-scout", "--no-notify")
    assert result.exit_code == 0, result.output
    assert data["ok"] is True and data["date"] == "2026-12-19"
    assert data["path"] == "05_Daily_Briefings/2026-12-19_Briefing.md"
    assert Path(data["vault"]) == vault().root
    assert data["written"] is True and data["dry_run"] is False and data["notified"] is False
    assert data["title"] == "☀️ 晨报：7 天内 2 项截止或面试，待人工确认 3 项"
    assert data["summary_lines"][0] == "Fabrikam AI · 电话面试 2026-12-22（还剩 3 天）"
    assert all(isinstance(value, int) for value in data["counts"].values())
    assert data["counts"]["pending"] == 3 and data["llm_cost_yesterday"] == 0.0
    steps = {step["name"]: step for step in data["steps"]}
    assert steps["gmail"]["status"] == "skipped" and steps["gmail"]["summary"] == (
        "已跳过（--skip-gmail）"
    )
    assert set(steps["gmail"]) == {
        "name", "label", "status", "summary", "what", "why", "fix", "code", "at", "earlier",
    }  # fmt: skip
    assert data["notifications"] == [] and data["scout"] is None
    assert "markdown" not in data
    assert fakes.calls[0]["steps"] == {"prep"} and fakes.calls[0]["notify"] is False
    assert fakes.sent == []


def test_dry_run(fakes: Fakes) -> None:
    before = (vault().briefings / "2026-12-19_Briefing.md").read_bytes()
    result = run("brief", "run", "--dry-run", "--skip-scout")
    assert result.exit_code == 0, result.output
    assert result.stdout.startswith("i 晨报预览（没有写入）：")
    assert "通知  预览模式不推送" in result.stdout
    assert "下一步：landed brief run --skip-scout" in result.stdout
    assert "去掉 --dry-run 正式运行：写入晨报并推送" in result.stdout
    assert "联网：Gmail（只读）+ 招聘网站；离线加 --skip-gmail --skip-scout" in result.stdout
    quiet = run("brief", "run", "--dry-run", "--skip-gmail", "--skip-scout", "--no-notify")
    assert "去掉 --dry-run 正式运行：写入晨报\n" in quiet.stdout  # no 并推送 with --no-notify
    assert "联网：" not in quiet.stdout  # offline already
    _, data = run_json("brief", "run", "--dry-run")
    assert data["written"] is False
    assert data["markdown"].splitlines()[:2] == ["---", "type: briefing"]
    assert (vault().briefings / "2026-12-19_Briefing.md").read_bytes() == before
    assert fakes.sent == []


def test_scout_packet_next_step(fakes: Fakes) -> None:
    fakes.scout_report = ScoutReport(
        new=3,
        unscored=3,
        packet_path=".landed/scout/2026-12-19_packet.json",
        scores_path=".landed/scout/2026-12-19_scores.json",
    )
    result = run("brief", "run", "--skip-gmail")
    assert result.exit_code == 0, result.output
    assert "    ! 岗位雷达      3 个没见过的岗位等待 Claude 评分" in result.stdout
    assert "下一步：/morning-brief --skip-gmail" in result.stdout
    assert "Claude 给抓到的 3 个岗位评分并导入" in result.stdout
    assert_80_columns(result.stdout)
    _, data = run_json("brief", "run", "--skip-gmail", "--no-notify")
    assert data["scout"] == {
        "packet_path": ".landed/scout/2026-12-19_packet.json",
        "scores_path": ".landed/scout/2026-12-19_scores.json",
        "unscored": 3,
        "scored": False,
        "ingest_command": (
            "uv run landed --json scout ingest --packet .landed/scout/2026-12-19_packet.json"
        ),
    }


def test_failed_and_skipped_steps(fakes: Fakes) -> None:
    fakes.gmail_error = ExternalServiceError(
        "Gmail 接口暂时不可用。", fix="稍后重新运行 `landed gmail sync`。"
    )
    result = run("brief", "run", "--skip-scout")
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert out.startswith("! 晨报已生成，1 步出错：")
    assert "    ✗ Gmail 同步    出错：Gmail 接口暂时不可用。" in out
    assert "                    修复：稍后重新运行 `landed gmail sync`。" in out
    assert_80_columns(out)
    assert fakes.sent[0].title.startswith("⚠️ 晨报部分完成")
    fakes.gmail_error = MissingCredentialError(
        "没有找到 Gmail 授权文件 `token.json`。", fix="运行 `landed setup gmail`。"
    )
    _, data = run_json("brief", "run", "--skip-scout", "--no-notify")
    gmail = data["steps"][0]
    assert (gmail["status"], gmail["code"]) == ("skipped", "missing_credential")
    assert gmail["fix"] == "运行 `landed setup gmail`。"


def test_backup_warning(fakes: Fakes) -> None:
    run("brief", "run", "--skip-gmail", "--skip-scout", "--no-notify")
    path = vault().briefings / "2026-12-19_Briefing.md"
    path.write_text(path.read_text(encoding="utf-8").replace("没有 A / B", "手改"), "utf-8")
    result = run("brief", "run", "--skip-gmail", "--skip-scout", "--no-notify")
    assert result.exit_code == 0, result.output
    assert "! 晨报里自动生成的部分被手动改过，旧文件已先备份。" in result.stdout
    assert "备份  vault/.landed/brief/backup/2026-12-19_Briefing." in result.stdout
    assert_80_columns(result.stdout)


def test_missing_vault_is_an_error(fakes: Fakes, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANDED_VAULT_PATH", str(vault().root.parent / "nowhere"))
    reset_settings_cache()
    result, data = run_json("brief", "run", "--skip-gmail", "--skip-scout", "--no-notify")
    assert result.exit_code == 1
    assert data["ok"] is False and data["error"]["code"] == "vault_error"
    assert data["error"]["what"].startswith("vault 目录不存在：`")
    assert data["error"]["why"] and "setup.sh" in data["error"]["fix"]
    assert "steps" not in data["error"]["details"]  # checked first: no step ran
    assert not (vault().root).exists()  # nothing creates a missing vault
    human = run("brief", "run", "--skip-gmail", "--skip-scout", "--no-notify")
    assert human.exit_code == 1
    assert human.stderr.count("vault 目录不存在") == 1  # one cause, one error
    assert "已经运行的步骤" not in human.stderr and "Excel 导出" not in human.stderr


def test_steps_fit_sixty_columns() -> None:
    """Long labels get their own line, fixes one per line, aligned; fixture lines are dropped."""
    steps = [
        briefing.StepResult(
            name="scout",
            label="岗位雷达",
            status="attention",
            summary="14 个岗位等待 Claude 评分",
            fix="在 Claude Code 里运行 `/morning-brief`（Claude 评分后导入）",
        ),
        briefing.StepResult(
            name="prep:x",
            label="面试准备 · Fabrikam AI",
            status="skipped",
            summary="已跳过：没有配置搜索服务的 API Key，无法联网搜索面经。",
            fix="在 Claude Code 里运行 `/prep x`：它用 WebSearch 搜索，不需要 Key。\n"
            "或在 `.env` 里设置 `TAVILY_API_KEY`。\n"
            "或用录制的数据离线试跑：加 `--fixture tests/fixtures/intel/search_results.json`。",
        ),
    ]
    console = Console(width=60, record=True, force_terminal=False, color_system=None)
    cli_brief._print_steps(steps, console=console)
    out = console.export_text()
    lines = out.splitlines()
    assert all(cell_len(line) <= 60 for line in lines), out
    assert "tests/fixtures" not in out
    assert lines[0] == "    ! 岗位雷达      14 个岗位等待 Claude 评分"
    assert lines[1].startswith("                    修复：在 Claude Code 里运行")
    prep = lines.index("    ! 面试准备 · Fabrikam AI")  # a warning, not info
    assert lines[prep + 1].startswith("                    已跳过：")
    fixes = [line for line in lines[prep + 1 :] if "修复：" in line]
    assert any(line.startswith("                    修复：") for line in fixes)
    # The second fix line starts aligned after 修复： (column 20 + 6 cells), wrapped lines too.
    second = next(i for i, line in enumerate(lines) if "或在 `.env`" in line)
    assert lines[second].startswith(" " * 26 + "或在 `.env` 里设置")
    assert lines[second + 1].startswith(" " * 26 + "`TAVILY_API_KEY`")


def test_a_long_fix_command_gets_its_own_line() -> None:
    """A command too long for the fix column is printed whole at indent 4 (copyable)."""
    job = "fabrikam-ai-senior-software-engineer-ml-platform-20261208"
    command = f"/prep {job} --stage Screen --date 2026-12-22"
    step = briefing.StepResult(
        name=f"prep:{job}",
        label="面试准备 · Fabrikam AI",
        status="attention",
        summary="没有生成备战手册：没有配置搜索服务的 API Key。",
        fix=f"在 Claude Code 里运行 `{command}`：它用 WebSearch 搜索，不需要 Key。",
    )
    console = Console(width=80, record=True, force_terminal=False, color_system=None)
    cli_brief._print_steps([step], console=console)
    lines = console.export_text().splitlines()
    at = lines.index("    " + command)
    assert lines[at - 1] == " " * 20 + "修复：在 Claude Code 里运行："
    assert lines[at + 1] == " " * 26 + "它用 WebSearch 搜索，不需要 Key。"
    assert all(cell_len(line) <= 80 for i, line in enumerate(lines) if i != at)


def test_only_a_colon_moves_up_with_a_long_command() -> None:
    """「另存为：`…`。以后…」 keeps its colon and drops the 「。」; 「运行 `…`，再…」 does not
    become 「运行，」."""
    path = "`.landed/board/backup/📋 投递进度看板.20261219-080200-and-a-long-tail.md`"
    step = briefing.StepResult(
        name="board",
        label="投递进度看板",
        status="attention",
        summary="已刷新",
        fix=f"手动内容已另存为：{path}。以后写进晨报的「我的笔记」。\n"
        "运行 `landed vault set-status some-very-long-job-id-for-a-test-20261219 Screen`，再刷新。",
    )
    console = Console(width=60, record=True, force_terminal=False, color_system=None)
    cli_brief._print_steps([step], console=console)
    text = console.export_text()
    assert "手动内容已另存为：\n" in text and "\n" + " " * 4 + path.strip("`") + "\n" in text
    assert "。以后" not in text and "以后写进晨报的「我的笔记」。" in text
    assert "运行，" not in text and "运行\n" in text and "再刷新。" in text


def test_help_lists_the_flags() -> None:
    result = run("brief", "run", "--help", columns=120)
    assert result.exit_code == 0
    for flag in ("--skip-gmail", "--skip-scout", "--no-notify", "--dry-run"):
        assert flag in result.stdout
    flags = ("--skip-gmail ", "--skip-scout ", "--no-notify ", "--dry-run ")
    rows = [line for line in result.stdout.splitlines() if line.startswith("│ --")]
    flag_rows = [line for line in rows if line[2:].startswith(flags)]
    assert len(flag_rows) == 4 and not any("<bool>" in line for line in flag_rows)
    narrow = run("brief", "run", "--help", columns=60).stdout
    assert "只预览：仍会联网" in narrow  # the network warning survives a narrow cut
    assert "联网：Gmail（只读）+ 招聘网站" in result.stdout and "--skip-gmail --skip-scout" in (
        result.stdout
    )
    group = run("brief", "--help", columns=120).stdout
    assert "不会投递" in group and "☀" not in group


# ── /morning-brief slash command: narrow, headless-safe permissions ─────────────────────────

REPO = TEMPLATE.parent
COMMAND = REPO / ".claude" / "commands" / "morning-brief.md"
HEADLESS = REPO / "scripts" / "headless.settings.json"


def _frontmatter(path: Path) -> dict[str, str]:
    """`key: value` lines, read the way Claude Code does (values are not YAML-quoted)."""
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    head = text[4 : text.index("\n---\n", 4)]
    return dict(line.split(": ", 1) for line in head.splitlines())


def test_morning_brief_command_permissions_are_narrow() -> None:
    meta = _frontmatter(COMMAND)
    tools = [t.strip() for t in str(meta["allowed-tools"]).split(", ")]
    assert meta["argument-hint"] == "[--skip-gmail] [--skip-scout] [--no-notify]"
    for banned in ("apply", "intel", "chrome", "set-status", "setup", "schedule", "--force"):
        assert not any(banned in tool for tool in tools), banned
    assert "Bash(uv run landed:*)" not in tools
    bash = [t for t in tools if t.startswith("Bash(")]
    assert all(t.startswith("Bash(uv run landed --json ") for t in bash)
    writes = [t for t in tools if t.startswith(("Edit(", "Write(", "MultiEdit("))]
    assert writes and all(t.split("(", 1)[1].startswith("./vault/.landed/") for t in writes)
    reads = [t for t in tools if t.startswith("Read(")]
    assert len(reads) + len(bash) + len(writes) == len(tools)


def test_morning_brief_command_runs_under_the_headless_allow_list() -> None:
    allow = set(json.loads(HEADLESS.read_text(encoding="utf-8"))["permissions"]["allow"])
    tools = [t.strip() for t in str(_frontmatter(COMMAND)["allowed-tools"]).split(", ")]
    for tool in tools:
        if tool.startswith("Bash("):
            assert tool in allow, tool
        elif tool.startswith("Edit("):
            scopes = [a.removesuffix("**)") for a in allow if a.startswith("Edit(./vault/.landed/")]
            assert any(tool.startswith(scope) for scope in scopes), tool
        else:
            assert tool.startswith("Read(./")
            scope = tool.removeprefix("Read(./").split("/", 1)[0]
            assert any(a.startswith(f"Read(./{scope}/") for a in allow), tool


def test_sixty_columns_keep_chinese_units_together(fakes: Fakes) -> None:
    """At 60 columns the headline wraps under itself and 「3 项」 keeps Chinese with it (it was
    alone on the last line)."""
    result = run("brief", "run", "--dry-run", "--skip-scout", columns=60)
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert all(cell_len(line) <= 60 for line in lines), result.stdout
    assert lines[0] == "i 晨报预览（没有写入）：7 天内 2 项截止或面试，待人工", result.stdout
    assert lines[1] == "  确认 3 项", result.stdout  # was 「  3 项」 alone


def test_example_preferences_skip_the_radar_with_a_fix(fakes: Fakes) -> None:
    """With the example Job_Preferences.md the radar is skipped (a warning and its fix), the
    rest of the brief is still written."""
    from landed_agent import scout

    profile = vault().job_preferences.parent
    shutil.copyfile(profile / "Job_Preferences.example.md", vault().job_preferences)
    fakes.scout = functools.partial(  # type: ignore[method-assign]
        lambda settings, day, dry_run: scout.run_scout(settings, today=day, dry_run=dry_run)
    )
    result = run("brief", "run", "--skip-gmail")
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "    ! 岗位雷达      已跳过：Job_Preferences.md 仍用示例的关键词和城市（虚构候选" in out
    assert "01_Profile_Base/Job_Preferences.md" in out and "landed doctor" in out
    assert "Traceback" not in result.output
    _, data = run_json("brief", "run", "--skip-gmail", "--no-notify")
    step = next(step for step in data["steps"] if step["name"] == "scout")
    assert step["status"] == "attention" and step["code"] == "example_preferences"


@pytest.mark.parametrize("columns", [60, 80, 100])
def test_missing_preferences_are_a_warning_with_the_copy_command(
    fakes: Fakes, columns: int
) -> None:
    """No Job_Preferences.md: ! like `landed doctor` (not ✗), with doctor's `cp -n` command whole
    on a line (copyable) and no 「1 步出错」."""
    from landed_agent import doctor, scout

    vault().job_preferences.unlink(missing_ok=True)  # the template has only the example
    fakes.scout = functools.partial(  # type: ignore[method-assign]
        lambda settings, day, dry_run: scout.run_scout(settings, today=day, dry_run=dry_run)
    )
    result = run("brief", "run", "--skip-gmail", columns=columns)
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "    ! 岗位雷达      已跳过：未找到 Job_Preferences.md" in out
    assert "出错" not in out and "✗" not in out
    command = doctor.copy_example_command(vault().job_preferences)
    assert command is not None
    assert any(line.strip() == command for line in out.splitlines()), out
