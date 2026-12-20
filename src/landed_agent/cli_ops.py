"""``landed notify …``, ``landed schedule …`` and ``landed doctor`` (INTERFACES §9).

Registered in ``cli.py``::

    app.add_typer(cli_ops.notify_app, name="notify")
    app.add_typer(cli_ops.schedule_app, name="schedule")
    app.command("doctor", help=cli_ops.DOCTOR_HELP)(cli_ops.doctor_command)

* ``notify test [--channel C]…`` — sends one test message (no job data) to ``NOTIFY_CHANNELS``
  or the given channels; exit 1 when any channel did not deliver.
* ``schedule install [--time 08:00]`` / ``uninstall`` / ``status`` — the daily read-only
  morning brief LaunchAgent. ``install`` / ``uninstall`` refuse to run headless.
* ``doctor`` — the environment checklist; exit 1 when any check is an error.

Layout (DESIGN_SYSTEM §8.1): result line, details indented 2, fix commands indented 6 and
printed with :func:`landed_agent.ui.print_hanging` so a command or path is never split.
"""

from __future__ import annotations

import contextlib
import shlex
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.cells import cell_len
from rich.text import Text

from landed_agent import cli_help, doctor, notifier, runtime, scheduler, ui
from landed_agent.config import VaultPaths, get_settings, project_root
from landed_agent.errors import ConfigError, ConfirmationRequired, ExternalServiceError, LandedError

__all__ = [
    "DOCTOR_HELP",
    "HEADLESS_ENV",
    "doctor_command",
    "is_headless",
    "notify_app",
    "schedule_app",
]

HEADLESS_ENV = scheduler.HEADLESS_ENV
# Help texts keep every run of CJK text short: rich wraps help only at spaces, so a long run
# without spaces is cut off with "…" at 60–80 columns.
DOCTOR_HELP = "一键自检，每项给出修复命令。Diagnose the installation."
_NEXT = "下一步"
_ENABLE_LABEL = "启用："
_CD_LABEL = "先进入仓库根目录："
_FIX_INDENT = 6
_ROW_INDENT = 4
_DASHBOARD_FILE = "00_Dashboard/🎯 求职总控台.md"
#: The legend uses the tally's words (正常 / 可选未启用 / 警告 / 需要修复).
_LEGEND = "✓ 正常  i 可选未启用  ! 警告（能用，但有限制）  ✗ 需要修复"

notify_app = typer.Typer(
    help="发送通知（macOS / Slack / 飞书 / Discord / Telegram）。Notifications.",
    no_args_is_help=True,
)
schedule_app = typer.Typer(
    help="定时晨报（只读，不会投递）。Daily brief schedule.",
    no_args_is_help=True,
)


# ── helpers ─────────────────────────────────────────────────────────────────────────────────


def _short_path(path: Path | str) -> str:
    """Relative inside the repository, ``~/…`` under home (no user name on screen), else the
    resolved absolute path (the same rule as doctor's details)."""
    target = Path(path).expanduser()
    with contextlib.suppress(ValueError, OSError, RuntimeError):
        return target.resolve().relative_to(project_root().resolve()).as_posix()
    with contextlib.suppress(ValueError, OSError, RuntimeError):
        return "~/" + target.resolve().relative_to(Path.home().resolve()).as_posix()
    with contextlib.suppress(OSError, RuntimeError):
        return str(target.resolve())
    return str(target)


def _path_text(path: Path | str) -> Text:
    target = Path(path).expanduser()
    text = Text(_short_path(target))
    text.stylize("ld.path")  # a span, so the wrapper keeps the path whole
    if target.exists():
        text.stylize(f"link {target.resolve().as_uri()}")
    return text


def _glyph(level: str) -> Text:
    token = ui.LEVEL_TOKENS[level]
    return Text(ui.glyph(token), style=token.rich_style)


def _result_line(level: str, message: str, *, indent: int = 0) -> None:
    """``✓ / i / ! / ✗ message`` wrapped under the message (never an orphaned glyph)."""
    token = ui.LEVEL_TOKENS[level]
    prefix = Text.assemble(" " * indent, (ui.glyph(token), token.rich_style), " ")
    ui.print_hanging(prefix, Text(message, style=token.rich_style), indent=indent + 2)


def _fix_lines(fix: str, hint: str | None, *, label: str = ui.FIX_LABEL) -> None:
    """``修复：<command>`` (unbreakable, ``ld.cmd``) + the muted hint aligned under it."""
    lead = Text.assemble(" " * _FIX_INDENT, (label, "ld.muted"))
    ui.print_hanging(lead, _command(fix), indent=_FIX_INDENT + cell_len(label))
    if hint:
        pad = Text(" " * (_FIX_INDENT + cell_len(label)))
        ui.print_hanging(pad, Text(hint, style="ld.muted"), indent=cell_len(pad.plain))


def _prose_fix(fix: str) -> None:
    """A fix sentence with `` `commands` `` (kept whole by the wrapper)."""
    lead = Text.assemble(" " * _FIX_INDENT, (ui.FIX_LABEL, "ld.muted"))
    ui.print_hanging(lead, Text(fix), indent=_FIX_INDENT + cell_len(ui.FIX_LABEL))


def _cd_command() -> str | None:
    """``cd <repository>`` when the shell is somewhere else (fix commands are repo-relative).

    The path is quoted and written as ``"$HOME"/…`` under the home directory (no user name).
    """
    root = project_root().resolve()
    with contextlib.suppress(OSError):
        if Path.cwd().resolve() == root:
            return None
    with contextlib.suppress(ValueError):
        return 'cd "$HOME"/' + shlex.quote(root.relative_to(Path.home().resolve()).as_posix())
    return "cd " + shlex.quote(str(root))


def _cd_line() -> None:
    """``  先进入仓库根目录：cd …`` (nothing when already there)."""
    command = _cd_command()
    if command:
        lead = Text.assemble("  ", (_CD_LABEL, "ld.muted"))
        ui.print_hanging(lead, _command(command), indent=2 + cell_len(_CD_LABEL))


def _next_step(
    command: str, hint: str | None = None, *, context: str | None = None, cd: bool = True
) -> None:
    """``  下一步：<command>`` — the line holds only the command (safe to copy whole); the
    explanation goes on a muted line under it, the context into the label."""
    if cd:
        _cd_line()
    label = f"{_NEXT}（{context}）：" if context else f"{_NEXT}："
    lead = Text.assemble("  ", (label, "ld.muted"))
    indent = 2 + cell_len(label)
    ui.print_hanging(lead, _command(command), indent=indent)
    if hint:
        ui.print_hanging(Text(" " * indent), Text(hint, style="ld.muted"), indent=indent)


def _command(text: str) -> Text:
    """``text`` styled ``ld.cmd`` as a span: :func:`ui.wrap_text` only locks styled spans."""
    return Text.assemble((text, "ld.cmd"))


def _rows(rows: list[tuple[str, Text]], *, indent: int = _ROW_INDENT) -> None:
    """``label  value`` lines with aligned values and no trailing padding."""
    width = max((cell_len(label) for label, _ in rows), default=0)
    for label, value in rows:
        pad = " " * (width - cell_len(label) + 2)
        prefix = Text.assemble(" " * indent, (label, "ld.muted"), pad)
        ui.print_hanging(prefix, value, indent=indent + width + 2)


def is_headless() -> bool:
    """``LANDED_HEADLESS`` is set to anything but ``0/false/no/off`` (fail safe).

    Same rule as :func:`landed_agent.runtime.is_headless` and the guard hook
    (``.claude/hooks/guard.py``); ``run_daily.sh`` sets it to ``1``.
    """
    return runtime.is_headless()


def _refuse_headless(action: str, command: str) -> None:
    if is_headless():
        raise ConfirmationRequired(
            f"无人值守（定时任务）模式下不能{action}。",
            why=f"这一步会修改你的系统设置，需要你本人运行；{HEADLESS_ENV} 已设置时不会执行。",
            fix=f"在你自己的终端里运行 `{command}`（不要设置 {HEADLESS_ENV}）。",
            code="headless_not_allowed",
            title="需要你本人操作",
        )


# ── notify ──────────────────────────────────────────────────────────────────────────────────


def _label(channel: str) -> str:
    return notifier.CHANNEL_LABELS.get(channel, channel)


def _validate_channels(values: list[str] | None) -> list[str] | None:
    if not values:
        return None
    names = notifier.normalize_channels(values)
    unknown = [name for name in names if name not in notifier.CHANNELS]
    if unknown:
        raise typer.BadParameter(
            f"不认识的渠道 {', '.join(unknown)}；可选：{', '.join(notifier.CHANNELS)}。"
        )
    return names


def _test_notification(channels: list[str], paths: VaultPaths) -> notifier.Notification:
    now = datetime.now().astimezone()
    return notifier.Notification(
        title="✅ 测试通知：Landed Agent 可以给你发消息",
        lines=[
            "这是一条测试消息，不含任何求职数据",
            "渠道：" + "、".join(_label(channel) for channel in channels),
            f"发送时间：{now:%Y-%m-%d %H:%M}",
            "修改渠道：编辑 .env 里的 NOTIFY_CHANNELS",
        ],
        url=notifier.obsidian_url(paths, _DASHBOARD_FILE),
        level="success",
        link_text="打开求职总控台",
    )


_RERUN_HINT = "按上面每个渠道的「修复」处理后重新运行"


def _rerun_command(channels: list[str] | None) -> str:
    flags = "".join(f" --channel {shlex.quote(channel)}" for channel in channels or [])
    return f"uv run landed notify test{flags}"


def _results_failure(results: list[notifier.ChannelResult], rerun: str) -> ExternalServiceError:
    failed = [r for r in results if not r.ok]
    return ExternalServiceError(
        f"有 {len(failed)} 个通知渠道没有发出（共 {len(results)} 个）。",
        why="；".join(f"{_label(r.channel)}：{r.detail}" for r in failed),
        fix=f"按每个渠道的 fix 处理（见 details.results），然后运行 `{rerun}`。",
        code="notify_failed",
        title="通知没有全部发出",
        details={"results": [r.model_dump(mode="json") for r in results]},
    )


@notify_app.command("test", help="发一条测试消息（不含求职数据）。Send a test notification.")
def notify_test_command(
    ctx: typer.Context,
    channel: Annotated[
        list[str] | None,
        typer.Option(
            "--channel",
            "-c",
            metavar="<渠道>",
            help="只测试这些渠道，可重复；默认 NOTIFY_CHANNELS。Channels to test.\n\n"
            f"{cli_help.CHOICES_LEAD}macos / slack / feishu / discord / telegram",
            callback=_validate_channels,
        ),
    ] = None,
) -> None:
    """Send one test message to ``NOTIFY_CHANNELS`` (or ``--channel``) and report each result."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    channels = channel or notifier.normalize_channels(settings.notify_channels)
    if not channels:
        raise ConfigError(
            "没有可以测试的通知渠道。",
            why="通知已关闭：`.env` 里的 NOTIFY_CHANNELS 是空的或 none。",
            fix="运行 `uv run landed notify test --channel macos`，或在 `.env` 中设置 "
            "NOTIFY_CHANNELS=macos（可加 slack,feishu,discord,telegram）。",
            code="notify_no_channels",
            title="没有通知渠道",
        )
    results = notifier.send(
        _test_notification(channels, settings.paths), settings=settings, channels=channels
    )
    sent = sum(1 for r in results if r.ok)
    data = {
        "channels": channels,
        "sent": sent,
        "failed": len(results) - sent,
        "results": [r.model_dump(mode="json") for r in results],
    }
    # retry only the channels that failed, so the ones that worked don't get a second message
    rerun = _rerun_command([r.channel for r in results if not r.ok])
    if sent < len(results):
        if flags.json:
            raise _results_failure(results, rerun)
        failed = len(results) - sent
        _print_results(results, "error", f"有 {failed} 个渠道没有发出（共 {len(results)} 个）")
        _next_step(rerun, _RERUN_HINT)
        raise typer.Exit(ExternalServiceError.exit_code)

    def human() -> None:
        _print_results(
            results, "success", f"测试通知已发到 {sent} 个渠道，请查看手机或电脑上的消息"
        )

    ui.emit(data, json_mode=flags.json, human=human)


def _print_results(results: list[notifier.ChannelResult], level: str, verdict: str) -> None:
    """Title, the result line first (DESIGN_SYSTEM §8.1), then one row per channel."""
    console = ui.get_console()
    console.print(Text("通知测试", style="ld.title"))
    _result_line(level, verdict)
    width = max(cell_len(_label(r.channel)) for r in results)
    for result in results:
        row_level = "success" if result.ok else "error"  # every non-delivery is a failure here
        label = _label(result.channel)
        pad = " " * (width - cell_len(label) + 2)
        prefix = Text.assemble("  ", _glyph(row_level), " ", label, pad)
        ui.print_hanging(prefix, Text(result.detail), indent=cell_len(prefix.plain))
        if result.fix and not result.ok:
            _prose_fix(result.fix)


# ── schedule ────────────────────────────────────────────────────────────────────────────────


def _when(moment: datetime | None) -> str:
    return f"{moment:%Y-%m-%d %H:%M}" if moment else "—"


def _status_rows(state: scheduler.ScheduleStatus) -> list[tuple[str, Text]]:
    rows: list[tuple[str, Text]] = [("配置文件", _path_text(state.plist_path))]
    rows.append(("日志", _path_text(state.log_dir)))
    if state.last_run_at is not None:
        outcome = ""
        if state.last_exit_code is not None:
            outcome = " · " + doctor.run_outcome(state.last_exit_code)
        rows.append(("上次运行", Text(_when(state.last_run_at) + outcome)))
    if state.next_run_at is not None:
        rows.append(("下次运行", Text(_when(state.next_run_at))))
    return rows


_UNINSTALL = "uv run landed schedule uninstall"


@schedule_app.command(
    "install",
    help="安装每日晨报，默认 08:00。Install the daily brief.",
)
def schedule_install_command(
    ctx: typer.Context,
    at: Annotated[
        str,
        typer.Option(
            "--time",
            "-t",
            metavar=cli_help.TIME,
            help="每天运行的本地时间，24 小时制。Local time, 24h.",
        ),
    ] = scheduler.DEFAULT_TIME,
) -> None:
    """Write and load ``~/Library/LaunchAgents/com.landedagent.daily.plist``."""
    flags = ui.app_context(ctx)
    hour, minute = scheduler.parse_time(at)  # InvalidTimeError: exit 2, value echoed
    at = f"{hour:02d}:{minute:02d}"
    _refuse_headless("安装定时任务", f"uv run landed schedule install --time {at}")
    change = scheduler.install(at=at)
    state = change.status
    check = doctor.schedule_check(state)
    data = {"action": change.action, **state.model_dump(mode="json")}

    def human() -> None:
        verb = "已更新" if change.action == "reinstalled" else "已安装"
        rows = [*_status_rows(state), ("取消", _command(_UNINSTALL))]
        if state.loaded and not state.problem and state.repo_matches:
            ui.print_success(f"{verb}每日晨报：每天 {at} 运行（只读，不会投递）")
            _rows(rows, indent=2)
            _next_step(
                "bash scripts/run_daily.sh --dry-run", "预览定时任务会运行的命令（不会真的运行）"
            )
            return
        _result_line(check.level, check.detail)
        _rows(rows, indent=2)
        if check.fix:
            _next_step(check.fix, check.hint)

    ui.emit(data, json_mode=flags.json, human=human)


@schedule_app.command("uninstall", help="卸载每日晨报。Remove the daily brief.")
def schedule_uninstall_command(ctx: typer.Context) -> None:
    """Unload the LaunchAgent and delete its plist."""
    flags = ui.app_context(ctx)
    _refuse_headless("卸载定时任务", _UNINSTALL)
    change = scheduler.uninstall()
    data = {"action": change.action, **change.status.model_dump(mode="json")}

    def human() -> None:
        if change.action == "not_installed":
            ui.print_info("每日晨报没有安装，不需要卸载。")
            return
        ui.print_success("已卸载每日晨报，之后不会再自动运行。")
        _next_step("uv run landed schedule install", "想恢复每天自动运行时用这条命令")

    ui.emit(data, json_mode=flags.json, human=human)


@schedule_app.command("status", help="查看每日晨报的状态。Show the daily brief schedule.")
def schedule_status_command(ctx: typer.Context) -> None:
    """Show whether the LaunchAgent is installed and loaded, and when it runs next."""
    flags = ui.app_context(ctx)
    state = scheduler.status()
    check = doctor.schedule_check(state)
    data = {**state.model_dump(mode="json"), "level": check.level, "summary": check.detail}
    data["fix"], data["hint"] = check.fix, check.hint

    def human() -> None:
        console = ui.get_console()
        console.print(Text("每日晨报（定时任务）", style="ld.title"))
        _result_line(check.level, check.detail, indent=2)
        if state.installed:
            _rows(_status_rows(state))
        if check.fix:
            _next_step(check.fix, check.hint)

    ui.emit(data, json_mode=flags.json, human=human)


# ── doctor ──────────────────────────────────────────────────────────────────────────────────


def _doctor_error(summary: dict[str, Any]) -> LandedError:
    fix = summary["next_fix"]
    return LandedError(
        f"自检发现 {summary['errors']} 项失败。",
        why="失败的项目会让对应的功能无法运行（详见清单）。",
        fix=f"先运行 `{fix}`，再运行 `uv run landed doctor`。"
        if fix
        else "按清单里每一项的「修复」命令处理后重新运行 `uv run landed doctor`。",
        code="doctor_failed",
        title="环境自检未通过",
    )


def _verdict(summary: dict[str, Any]) -> tuple[str, str]:
    if summary["errors"]:
        return "error", f"有 {summary['errors']} 项需要修复，对应的功能暂时用不了"
    if summary["warnings"]:
        return "warning", f"可以使用，有 {summary['warnings']} 项警告"
    return "success", "一切就绪"


def _tally(summary: dict[str, Any]) -> Text:
    """``结果：N 项正常 · N 项可选未启用 · N 项警告 · N 项需要修复`` (the legend's words).

    Only 「结果：」 and the separators are muted (as spans: a base style would dim the
    numbers too); a non-zero count takes its level color, a zero count stays plain.
    """
    parts: list[tuple[int, str, str]] = [
        (summary["passed"], "项正常", "success"),
        (summary["optional"], "项可选未启用", "info"),
        (summary["warnings"], "项警告", "warning"),
        (summary["errors"], "项需要修复", "error"),
    ]
    text = Text.assemble(("结果：", "ld.muted"))
    for number, (count, label, level) in enumerate(parts):
        if number:
            text.append(" · ", style="ld.muted")
        text.append(f"{count} {label}", style=ui.LEVEL_TOKENS[level].rich_style if count else "")
    return text


def _next_context(checks: list[doctor.Check], summary: dict[str, Any]) -> str | None:
    """「简历母版等 3 项」: the first item to fix and how many share the same command."""
    first = next((c for c in checks if c.key == summary["next_check"]), None)
    if first is None:
        return None
    same = [c for c in checks if c.level in {"error", "warning"} and c.fix == first.fix]
    return first.name if len(same) <= 1 else f"{first.name}等 {len(same)} 项"


def _print_checks(checks: list[doctor.Check], summary: dict[str, Any]) -> None:
    console = ui.get_console()
    now = datetime.now().astimezone()
    console.print(
        Text.assemble(
            ("Landed Agent 环境自检", "ld.title"), "  ", (f"{now:%Y-%m-%d %H:%M}", "ld.muted")
        )
    )
    _result_line(*_verdict(summary))
    name_width = max((cell_len(check.name) for check in checks), default=0)
    for group, label in doctor.GROUPS.items():
        items = [check for check in checks if check.group == group]
        if not items:
            continue
        console.print(Text(f"{label} {group}", style="ld.th"))
        for check in items:  # every row prints its own command and hint (never 「同上」)
            pad = " " * (name_width - cell_len(check.name) + 2)
            prefix = Text.assemble("  ", _glyph(check.level), " ", check.name, pad)
            ui.print_hanging(prefix, Text(check.detail), indent=cell_len(prefix.plain))
            if check.fix and check.level != "success":
                hint_label = _ENABLE_LABEL if check.level == "info" else ui.FIX_LABEL
                _fix_lines(check.fix, check.hint, label=hint_label)
    console.print(_tally(summary))
    console.print(Text(_LEGEND, style="ld.muted"), soft_wrap=True, crop=False)
    _cd_line()
    if summary["next_fix"]:
        _next_step(summary["next_fix"], context=_next_context(checks, summary), cd=False)


def doctor_command(ctx: typer.Context) -> None:
    """一键自检，每项给出修复命令。Diagnose the installation (exit 1 when a check fails)."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    checks = doctor.run_checks(settings)
    summary = doctor.summarize(checks)
    data: dict[str, Any] = {
        "checks": [check.model_dump(mode="json") for check in checks],
        "summary": summary,
    }
    if summary["healthy"]:
        ui.emit(data, json_mode=flags.json, human=lambda: _print_checks(checks, summary))
        return
    err = _doctor_error(summary)
    ui.emit(
        {"ok": False, **data, "error": err.to_dict()},
        json_mode=flags.json,
        human=lambda: _print_checks(checks, summary),
    )
    raise typer.Exit(err.exit_code)
