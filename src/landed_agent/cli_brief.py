"""``landed brief`` — the morning brief (read-only: never applies, never writes Gmail).

* ``brief run [--skip-gmail] [--skip-scout] [--no-notify] [--dry-run]`` — Gmail sync → scout →
  heuristic prep for new OA / interview invites → Excel + Kanban board → today's briefing
  (``05_Daily_Briefings/<date>_Briefing.md``) → one notification. It goes online (Gmail
  read-only, the job sites); ``--skip-gmail --skip-scout`` makes it an offline run.

A failing step is shown (and written into the briefing) but the run goes on; the command exits 0
as long as the briefing was written. When the briefing itself cannot be written, the error comes
with the steps that already ran (``error.details.steps`` with ``--json``). ``--json`` paths are
vault-relative POSIX (``vault`` is the absolute vault root), like ``landed scout``.
"""

from __future__ import annotations

import contextlib
import re
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Annotated, Any

import typer
from rich.cells import cell_len
from rich.console import Console
from rich.text import Text

from landed_agent import board, briefing, notifier, ui
from landed_agent.config import VaultPaths, get_settings
from landed_agent.errors import LandedError

__all__ = ["brief_app"]

brief_app = typer.Typer(
    help="每日晨报（只读，不会投递）。Morning brief.\n\n"
    "同步 Gmail、抓取新岗位、更新备战手册，写今日晨报并推送通知。",
    no_args_is_help=True,
)

_INDENT = 2
_ROW_INDENT = 4
_LABEL_MAX = 12  # cells; a longer step label gets a line of its own (60-column terminals)
_COMMAND_INDENT = 4  # a fix command too long for the fix column gets its own line here
_CODE_SPAN = re.compile(r"`([^`\n]+)`")
_COLON = "：:"  # moves up after 「运行」: 「运行：」, then the command
_LEAD_PUNCT = "，,；;。"  # dropped: the command's own line already ends that clause
#: What to do after a written brief (the path above it is a link to the file).
_OPEN_BRIEF = "在 Obsidian 里打开上面这份晨报，逐项处理今天的事"
_ONLINE = "联网：Gmail（只读）+ 招聘网站；离线加 --skip-gmail --skip-scout"


def _rerun(*, skip_gmail: bool, skip_scout: bool, no_notify: bool) -> str:
    flags = [
        flag
        for flag, on in (
            ("--skip-gmail", skip_gmail),
            ("--skip-scout", skip_scout),
            ("--no-notify", no_notify),
        )
        if on
    ]
    return " ".join(["landed brief run", *flags])


def _step_json(step: briefing.StepResult) -> dict[str, Any]:
    return step.model_dump(mode="json", exclude={"requested", "data"})


def _channel_json(result: notifier.ChannelResult) -> dict[str, Any]:
    return result.model_dump(mode="json")


@contextlib.contextmanager
def _spinner(enabled: bool) -> Iterator[Any]:
    """A transient spinner on stderr (only for a human at a terminal)."""
    if not enabled:
        yield None
        return
    console = ui.get_console(stderr=True)
    with console.status("正在准备晨报…") as status:
        yield status


def _result_line(level: str, message: str) -> None:
    token = ui.LEVEL_TOKENS[level]
    prefix = Text.assemble((ui.glyph(token), token.rich_style), " ")
    ui.print_hanging(prefix, Text(message, style=token.rich_style), indent=2)


def _print_steps(steps: Sequence[briefing.StepResult], *, console: Console | None = None) -> None:
    """One row per step: glyph, label (column capped at :data:`_LABEL_MAX` cells), summary;
    then the fix, one line per line, every wrapped line aligned after ``修复：``."""
    out = console or ui.get_console()
    width = min(max((cell_len(step.label) for step in steps), default=0), _LABEL_MAX)
    column = _ROW_INDENT + 2 + width + 2
    fix_indent = column + cell_len(ui.FIX_LABEL)
    for step in steps:
        token = ui.LEVEL_TOKENS[briefing.step_level(step)]
        mark = Text.assemble(" " * _ROW_INDENT, (ui.glyph(token), token.rich_style), " ")
        summary = Text(step.summary + ("（今天早些时候）" if step.earlier else ""))
        cells = cell_len(step.label)
        if cells <= width:
            prefix = Text.assemble(mark, step.label, " " * (width - cells + 2))
            ui.print_hanging(prefix, summary, indent=column, console=out)
        else:
            ui.print_hanging(mark, Text(step.label), indent=_ROW_INDENT + 2, console=out)
            ui.print_hanging(Text(" " * column), summary, indent=column, console=out)
        for number, line in enumerate(briefing.fix_lines(step)):
            label = ui.FIX_LABEL if number == 0 else " " * cell_len(ui.FIX_LABEL)
            lead = Text.assemble(" " * column, (label, "ld.muted"))
            _print_fix_line(lead, line, indent=fix_indent, console=out)


def _print_fix_line(lead: Text, line: str, *, indent: int, console: Console) -> None:
    """One fix line after ``修复：``; a command too long for the fix column goes on a line of its
    own at :data:`_COMMAND_INDENT` (never split, so it can be copied whole)."""
    span = next(
        (m for m in _CODE_SPAN.finditer(line) if cell_len(m.group(0)) > console.width - indent),
        None,
    )
    if span is None:
        ui.print_hanging(lead, Text(line), indent=indent, console=console)
        return
    before, after = line[: span.start()].rstrip(), line[span.end() :]
    # 「运行 `…`：它…」 → 「运行：」, the command, 「它…」; 「…另存为：`…`。以后…」 keeps its 「：」
    # and drops the 「。」: only a colon moves up, other punctuation would read as a typo there.
    if after[:1] in _COLON and before[-1:] not in _COLON:
        before += after[:1]
    stripped = after.lstrip(_COLON).lstrip(_LEAD_PUNCT)
    ui.print_hanging(lead, Text(before), indent=indent, console=console)
    command = Text.assemble(" " * _COMMAND_INDENT, (span.group(1), "ld.cmd"))
    console.print(command, soft_wrap=True, crop=False)
    if stripped.strip():
        ui.print_hanging(Text(" " * indent), Text(stripped.strip()), indent=indent, console=console)


def _notify_line(result: briefing.MorningBrief, *, no_notify: bool) -> Text:
    if result.dry_run:
        return Text("预览模式不推送", style="ld.muted")
    if no_notify:
        return Text("已关闭（--no-notify）", style="ld.muted")
    if not result.notifications:
        return Text("没有配置通知渠道（NOTIFY_CHANNELS）", style="ld.muted")
    parts: list[Text] = []
    for item in result.notifications:
        name = notifier.CHANNEL_LABELS.get(item.channel, item.channel)
        state = {"sent": "已发送", "not_configured": "未配置", "unsupported": "不支持"}
        parts.append(Text(f"{name} {state.get(item.status, '发送失败')}"))
    return Text(" · ").join(parts)


def _next_step(command: str | Text, *hints: str) -> None:
    """``下一步：`` + a command (a ``str``, never split) or a sentence (a ``Text``), hints below."""
    body = Text(command, style="ld.cmd") if isinstance(command, str) else command
    ui.print_next_step(body, hints=hints, indent=_INDENT)


def _print_failure(err: LandedError, *, verbose: bool) -> None:
    """The error panel, then the steps that ran before the briefing write failed (stderr)."""
    ui.print_error(err, verbose=verbose)
    rows = err.details.get("steps")
    if not isinstance(rows, list) or not rows:
        return
    console = ui.get_console(stderr=True)
    console.print(Text.assemble(" " * _INDENT, ("已经运行的步骤（晨报没有写入）：", "ld.muted")))
    _print_steps([briefing.StepResult.model_validate(row) for row in rows], console=console)


@dataclass(frozen=True)
class _Options:
    skip_gmail: bool
    skip_scout: bool
    no_notify: bool
    dry_run: bool


def _print_result(result: briefing.MorningBrief, vault: VaultPaths, options: _Options) -> None:
    """Result line, briefing path, summary bullets, steps, notification, next step."""
    brief = result.briefing
    dry_run, no_notify = options.dry_run, options.no_notify
    failed = [step for step in result.steps if step.status == "failed"]
    if dry_run:
        _result_line("info", f"晨报预览（没有写入）：{brief.headline}")
    elif failed:
        _result_line("warning", f"晨报已生成，{len(failed)} 步出错：{brief.headline}")
    else:
        _result_line("success", f"晨报已生成：{brief.headline}")
    path = Text(board.display_path(brief.path, vault), style="ld.path")
    if brief.written:
        path.stylize(f"link {brief.path.resolve().as_uri()}")
    ui.print_hanging(Text(" " * _INDENT), path, indent=_INDENT)
    for line in brief.summary_lines:
        ui.print_hanging(Text(" " * _INDENT + "- "), Text(line), indent=_INDENT + 2)
    if brief.backup_path is not None:
        ui.print_warning(
            "晨报里自动生成的部分被手动改过，旧文件已先备份。",
            fix="自己的内容请写在「我的笔记」一节，重新生成时会原样保留。",
        )
        backup = Text(board.display_path(brief.backup_path, vault), style="ld.path")
        lead = Text.assemble(" " * _INDENT, ("备份  ", "ld.muted"))
        ui.print_hanging(lead, backup, indent=_INDENT + 6)
    _print_steps(result.steps)
    lead = Text.assemble(" " * _INDENT, ("通知  ", "ld.muted"))
    ui.print_hanging(lead, _notify_line(result, no_notify=no_notify), indent=_INDENT + 6)
    scout = result.scout
    if dry_run:
        command = _rerun(
            skip_gmail=options.skip_gmail, skip_scout=options.skip_scout, no_notify=no_notify
        )
        hints = ["去掉 --dry-run 正式运行：写入晨报" + ("" if no_notify else "并推送")]
        if not (options.skip_gmail and options.skip_scout):
            hints.append(_ONLINE)
        _next_step(command, *hints)
    elif scout and scout.get("unscored") and not scout.get("scored"):
        _next_step(
            "/morning-brief --skip-gmail",
            f"在 Claude Code 里运行：Claude 给抓到的 {scout['unscored']} 个岗位评分并导入",
        )
    elif brief.written:
        _next_step(Text(_OPEN_BRIEF))


@brief_app.command(
    "run",
    help="运行晨报（只读，不会投递）。联网：Gmail（只读）+ 招聘网站；"
    "离线加 --skip-gmail --skip-scout。Run the morning brief.",
)
def run_command(
    ctx: typer.Context,
    skip_gmail: Annotated[
        bool,
        typer.Option("--skip-gmail", metavar="", help="不同步 Gmail。Skip the Gmail sync."),
    ] = False,
    skip_scout: Annotated[
        bool,
        typer.Option("--skip-scout", metavar="", help="不抓取新岗位。Skip the job radar."),
    ] = False,
    no_notify: Annotated[
        bool,
        typer.Option("--no-notify", metavar="", help="不推送通知。Do not send a notification."),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            metavar="",
            help="只预览：仍会联网，但不写入、不推送。Preview only, write nothing.",
        ),
    ] = False,
) -> None:
    """Run the morning brief and print what each step did."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    vault = settings.paths
    steps = set(briefing.DEFAULT_STEPS)
    if skip_gmail:
        steps.discard("gmail")
    if skip_scout:
        steps.discard("scout")
    interactive = not flags.json and sys.stderr.isatty()
    try:
        with _spinner(interactive) as status:

            def on_step(label: str) -> None:
                if status is not None:
                    status.update(label + "…")

            result = briefing.run_morning_brief(
                settings, steps=steps, notify=not no_notify, dry_run=dry_run, on_step=on_step
            )
    except LandedError as err:
        if flags.json:  # the root group prints {"ok": false, "error": {…, "details": {steps}}}
            raise
        _print_failure(err, verbose=flags.verbose)
        raise typer.Exit(err.exit_code) from err
    brief = result.briefing
    data: dict[str, Any] = {
        "date": result.day,
        "vault": str(vault.root),
        "path": board.vault_rel(brief.path, vault),
        "written": brief.written,
        "backup_path": board.vault_rel(brief.backup_path, vault) if brief.backup_path else None,
        "title": brief.title,
        "headline": brief.headline,
        "level": brief.level,
        "summary_lines": brief.summary_lines,
        "counts": brief.counts,
        "llm_cost_yesterday": brief.llm_cost_yesterday,
        "steps": [_step_json(step) for step in result.steps],
        "new_interviews": result.new_interviews,
        "prep_docs": result.prep_docs,
        "scout": result.scout,
        "notified": result.notified,
        "notifications": [_channel_json(item) for item in result.notifications],
        "dry_run": result.dry_run,
        "headless": result.headless,
    }
    if dry_run:
        data["markdown"] = brief.markdown

    options = _Options(
        skip_gmail=skip_gmail, skip_scout=skip_scout, no_notify=no_notify, dry_run=dry_run
    )
    ui.emit(data, json_mode=flags.json, human=lambda: _print_result(result, vault, options))
