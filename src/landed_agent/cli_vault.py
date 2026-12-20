"""``landed vault`` — validate, list, show, create and move job notes (INTERFACES §3 CLI).

Registered in ``cli.py`` with ``app.add_typer(cli_vault.app, name="vault")``. Every command
honours the global ``--json`` flag; errors are :class:`~landed_agent.errors.LandedError` subclasses
rendered by the root group (``vault validate`` exits with 4 when a note is invalid).
"""

from __future__ import annotations

import contextlib
import errno
import fnmatch
import os
import stat
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, ClassVar, Literal

import typer
from pydantic import ValidationError
from rich.cells import cell_len
from rich.console import Console, ConsoleOptions, RenderableType, RenderResult
from rich.measure import Measurement
from rich.padding import Padding
from rich.segment import Segment
from rich.table import Table
from rich.text import Text

from landed_agent import board, cli_help, ui, vault_io
from landed_agent.config import (
    Settings,
    VaultPaths,
    env_file_path,
    get_settings,
    parts_within,
    project_root,
)
from landed_agent.config import today as config_today
from landed_agent.dedup_store import DedupStore
from landed_agent.errors import LandedError, SchemaValidationError
from landed_agent.schemas import (
    JobNote,
    JobRecord,
    JobStatus,
    Tier,
    clean_company_name,
    salary_display,
)
from landed_agent.state_machine import can_transition, status_label
from landed_agent.vault_io import ValidationIssue

__all__ = ["VaultUsageError", "app"]

app = typer.Typer(
    help="管理岗位笔记：校验、列表、详情、新建、改状态、看板。Manage job notes.",
    no_args_is_help=True,
)

_FIX = "修复："
_NEXT = "下一步："
_DATE_FORMATS = ["%Y-%m-%d"]
_REF_HELP = "job_id、文件名或路径。Job ID or path."
#: Status values: `<状态>` in the help, the values listed under it (case-insensitive).
_STATUS = "<状态>"


# ── shared helpers ──────────────────────────────────────────────────────────────────────────


class VaultUsageError(LandedError):
    """A ``landed vault`` argument or option value that is refused (usage error, exit 2).

    Nothing was written. Rendered like every other Landed error (what / why / fix).
    """

    code = "usage_error"
    exit_code: ClassVar[int] = 2
    title = "命令参数有误"


def _rel(path: Path, vault: VaultPaths) -> str:
    """``vault/02_Jobs/…`` (relative to the vault's parent) or the absolute path."""
    return board.display_path(path, vault)


def _path_text(path: Path, vault: VaultPaths) -> Text:
    text = Text(_rel(path, vault), style="ld.path")
    if path.exists():
        text.stylize(f"link {path.resolve().as_uri()}")
    return text


def _countdown(deadline: date, today: date) -> str:
    days = (deadline - today).days
    if days == 0:
        return "今天截止"
    if days == 1:
        return "明天截止"
    if days < 0:
        return f"已逾期 {-days} 天"
    return f"还剩 {days} 天"


def _deadline_text(job: JobNote, today: date, *, label: bool = False) -> str:
    if job.next_deadline is None:
        return ""
    shown = job.next_deadline.isoformat()
    if label and job.next_deadline_label:
        shown += f" {job.next_deadline_label}"
    return f"{shown}（{_countdown(job.next_deadline, today)}）"


def _label(job: JobNote) -> str:
    return f"{job.company_name} · {job.role}"


def _job_summary(record: JobRecord, vault: VaultPaths) -> dict[str, Any]:
    job = record.job
    return {
        "job_id": job.job_id,
        "company": job.company_name,
        "role": job.role,
        "status": job.status.value,
        "tier": job.tier.value,
        "match_score": job.match_score,
        "location": job.location,
        "source": job.source,
        "discovered_date": job.discovered_date,
        "applied_date": job.applied_date,
        "next_deadline": job.next_deadline,
        "next_deadline_label": job.next_deadline_label,
        "path": _rel(record.path, vault),
    }


def _issue_json(issue: ValidationIssue, vault: VaultPaths) -> dict[str, str]:
    return {
        "path": _rel(issue.path, vault),
        "field": issue.field,
        "message": issue.message,
        "fix": issue.fix,
    }


def _print_issues(issues: list[ValidationIssue], vault: VaultPaths, level: str) -> None:
    console = ui.get_console()
    token = ui.LEVEL_TOKENS[level]
    for issue in issues:
        console.print(
            Text.assemble(
                "  ",
                (ui.glyph(token), token.rich_style),
                " ",
                _path_text(issue.path, vault),
                (f" · {issue.field}", "ld.muted"),
            )
        )
        console.print(Padding(Text(issue.message), (0, 0, 0, 4)))
        console.print(Padding(Text.assemble((_FIX, "ld.muted"), issue.fix), (0, 0, 0, 4)))


def _next_step(text: str) -> None:
    ui.get_console().print(Padding(Text.assemble((_NEXT, "ld.muted"), text), (0, 0, 0, 2)))


def _board_next(console: Console, command: str, hint: str | None = None) -> None:
    """``下一步：<command>`` (+ a muted hint below), printed without padding."""
    indent = 2 + cell_len(_NEXT)
    lead = Text.assemble("  ", (_NEXT, "ld.muted"))
    ui.print_hanging(lead, Text(command, style="ld.cmd"), indent=indent, console=console)
    if hint:
        body = Text(hint, style="ld.muted")
        ui.print_hanging(Text(" " * indent), body, indent=indent, console=console)


def _day(value: datetime | None) -> date:
    return value.date() if value is not None else config_today()


def _backup_rel(backup: Path | None, vault: VaultPaths) -> str | None:
    """A board backup for ``--json``: vault-relative, never an absolute path."""
    return board.vault_rel(backup, vault) if backup is not None else None


def _print_board_backup(backup: Path | None, vault: VaultPaths) -> None:
    """The one warning every board refresh prints when it saved hand-written lines first."""
    if backup is None:
        return
    ui.print_warning(
        f"旧看板里有手动加的卡片或列，刷新前已另存为 `{board.display_path(backup, vault)}`",
        fix="看板每次都会重新生成；要留的内容写进晨报的「我的笔记」。",
    )
    indent = 4 + cell_len(ui.FIX_LABEL)  # under the fix text: where to find the hidden folder
    hint = Text(f"{board.HIDDEN_FOLDER_HINT}。", style="ld.muted")
    ui.print_hanging(Text(" " * indent), hint, indent=indent, console=ui.get_console())


# ── validate ────────────────────────────────────────────────────────────────────────────────


@app.command(
    "validate",
    help="校验全部岗位笔记和公司笔记，有错误时退出码 4。Validate job and company notes.",
)
def validate_command(ctx: typer.Context) -> None:
    """Validate every job and company note; exit code 4 when any note is invalid."""
    flags = ui.app_context(ctx)
    vault = get_settings().paths
    report = vault_io.validate_vault(vault)
    data: dict[str, Any] = {
        "checked": report.checked,
        "errors": [_issue_json(issue, vault) for issue in report.errors],
        "warnings": [_issue_json(issue, vault) for issue in report.warnings],
    }
    if report.ok:

        def human() -> None:
            extra = f"，{len(report.warnings)} 条提醒" if report.warnings else ""
            ui.print_success(f"vault 校验通过：检查了 {report.checked} 篇笔记{extra}")
            _print_issues(report.warnings, vault, "warning")

        ui.emit({"ok": True, **data}, json_mode=flags.json, human=human)
        return
    if not flags.json:
        _print_issues(report.errors, vault, "error")
        _print_issues(report.warnings, vault, "warning")
    files = len({issue.path for issue in report.errors})
    where = "details.errors 里" if flags.json else "上面"
    raise SchemaValidationError(
        f"{files} 篇笔记共有 {len(report.errors)} 个问题（共检查 {report.checked} 篇）。",
        why="格式不对的岗位笔记会被跳过：列表、导出和改状态都看不到它们。",
        fix=f"按{where}每一条的「修复」修改笔记，然后重新运行 `landed vault validate`。",
        title="vault 校验未通过",
        details=data,
    )


# Columns of `vault list`. job_id is never dropped or cut: when a job_id column would squeeze
# 公司 / 岗位 below their natural width, each id moves onto its own muted line under its row, and
# the other columns follow DESIGN_SYSTEM §8.1's drop order 评级 → 匹配分 (公司 / 岗位 / 状态 /
# 截止日 always stay). 状态 and the countdown are never cut either: 公司 / 岗位 give way first
# (down to _FLEX_FLOOR), then 截止/面试日 takes two lines (date, then countdown), and only on a
# very narrow terminal do 状态 / 截止/面试日 wrap.
_LIST_COLUMNS = ("公司", "岗位", "评级", "匹配分", "状态", "截止/面试日")
_LIST_DROP_ORDER = ("评级", "匹配分")
_FLEX_MIN = {"公司": 10, "岗位": 16}
_FLEX_FLOOR = {"公司": 4, "岗位": 4}
_DEADLINE = "截止/面试日"
_COLUMN_GAP = 3  # padding + divider + padding between two columns (SIMPLE_HEAD, no edge pad)
_UNLIMITED = 10_000
_ID_INDENT = 2


class _RowsWithIds:
    """The `vault list` table with each row followed by its job_id on a line of its own.

    The header and every row are separate tables with the same fixed column widths, so the
    columns line up and a row may take several lines with its id still right under it.
    """

    def __init__(self, header: Table, rows: list[Table], job_ids: list[str]) -> None:
        self.header = header
        self.rows = rows
        self.job_ids = job_ids

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        new_line = Segment.line()
        for line in console.render_lines(self.header, options, pad=False):
            yield from line
            yield new_line
        for row, job_id in zip(self.rows, self.job_ids, strict=True):
            for line in console.render_lines(row, options, pad=False):
                yield from line
                yield new_line
            # Indented under its row; wider than the terminal it folds (never cut).
            ident = Text(job_id, style="ld.muted", overflow="fold")
            yield from console.render(Padding(ident, (0, 0, 0, _ID_INDENT)), options)


def _deadline_lines(job: JobNote, today: date) -> str:
    """截止/面试日 on two lines (date, then countdown): each part stays whole."""
    if job.next_deadline is None:
        return ""
    return f"{job.next_deadline.isoformat()}\n（{_countdown(job.next_deadline, today)}）"


def _list_total(widths: dict[str, int]) -> int:
    return sum(widths.values()) + _COLUMN_GAP * (len(widths) - 1)


def _min_widths(columns: list[str], natural: dict[str, int]) -> dict[str, int]:
    """Natural widths, with 公司 / 岗位 at ``_FLEX_MIN`` (or less when their text is shorter)."""
    widths = {name: natural[name] for name in columns}
    widths.update({name: min(least, natural[name]) for name, least in _FLEX_MIN.items()})
    return widths


def _list_widths(
    columns: list[str], natural: dict[str, int], two_lines: int, width: int
) -> tuple[dict[str, int], bool, bool]:
    """``(column widths, 截止/面试日 on two lines, 状态 / 截止 may wrap)`` for ``width`` cells."""
    widths = _min_widths(columns, natural)
    stacked = wrap = False
    if _list_total(widths) > width:
        # 公司 / 岗位 share what is left (2 : 3, as the spare below), never under the floor
        flex = width - (_list_total(widths) - widths["公司"] - widths["岗位"])
        floor = {name: min(least, natural[name]) for name, least in _FLEX_FLOOR.items()}
        widths["公司"] = max(floor["公司"], min(widths["公司"], flex * 2 // 5))
        widths["岗位"] = max(floor["岗位"], min(widths["岗位"], flex - widths["公司"]))
        stacked = _list_total(widths) > width
        if stacked:
            widths[_DEADLINE] = two_lines
        wrap = _list_total(widths) > width
    if wrap:  # very narrow: 状态 / 截止/面试日 share what is left and wrap (never cut)
        room = max(2, width - (_list_total(widths) - widths["状态"] - widths[_DEADLINE]))
        status = natural["状态"]
        if room - status < len("2026-12-24"):
            status = max(1, room * status // (status + two_lines))
        widths["状态"], widths[_DEADLINE] = status, max(1, room - status)
    spare = max(width - _list_total(widths), 0)
    grow_company = min(natural["公司"] - widths["公司"], spare * 2 // 5)
    widths["公司"] += grow_company
    widths["岗位"] += min(natural["岗位"] - widths["岗位"], spare - grow_company)
    return widths, stacked, wrap


def _jobs_table(records: list[JobRecord], today: date, console: Console) -> RenderableType:
    """The `vault list` table fitted to the console, with every job_id shown whole."""
    rows: list[dict[str, str | Text]] = [
        {
            "公司": _one_line(record.job.company_name),
            "岗位": _one_line(record.job.role),
            "评级": ui.tier_text(record.job.tier.value),
            "匹配分": "" if record.job.match_score is None else str(record.job.match_score),
            "状态": ui.status_text(record.job.status.value),
            _DEADLINE: _deadline_text(record.job, today),
            "job_id": record.job.job_id,
        }
        for record in records
    ]
    natural = {
        name: max([cell_len(name)] + [cell_len(str(row[name])) for row in rows])
        for name in (*_LIST_COLUMNS, "job_id")
    }
    unlimited = console.options.update(width=_UNLIMITED)
    full = ui.make_table(f"岗位（{len(records)}）")
    for name in (*_LIST_COLUMNS, "job_id"):
        justify: Literal["left", "right"] = "right" if name == "匹配分" else "left"
        style = "ld.muted" if name == "job_id" else ""
        full.add_column(name, no_wrap=True, justify=justify, style=style)
    for row in rows:
        full.add_row(*(row[name] for name in (*_LIST_COLUMNS, "job_id")))
    if Measurement.get(console, unlimited, full).maximum <= console.width:
        return full  # nothing squeezed: job_id is a column like the others

    columns = list(_LIST_COLUMNS)
    two_lines = max(
        [cell_len(_DEADLINE)]
        + [cell_len(part) for r in records for part in _deadline_lines(r.job, today).split("\n")]
    )
    for drop in _LIST_DROP_ORDER:  # §8.1: drop 评级, then 匹配分, before squeezing 公司 / 岗位
        if _list_total(_min_widths(columns, natural)) <= console.width:
            break
        columns.remove(drop)
    widths, stacked, wrap = _list_widths(columns, natural, two_lines, console.width)

    def table(*, header: bool) -> Table:
        built = ui.make_table(f"岗位（{len(records)}）" if header else None)
        built.show_header = header
        for name in columns:
            folds = wrap and name in {"状态", _DEADLINE}
            built.add_column(
                name,
                width=widths[name],
                no_wrap=not folds,
                overflow="fold" if folds else "ellipsis",
                justify="right" if name == "匹配分" else "left",
            )
        return built

    lines: list[Table] = []
    for row, record in zip(rows, records, strict=True):
        line = table(header=False)
        cells = {**row, _DEADLINE: _deadline_lines(record.job, today)} if stacked else row
        line.add_row(*(cells[name] for name in columns))
        lines.append(line)
    return _RowsWithIds(table(header=True), lines, [record.job.job_id for record in records])


def _one_line(text: str) -> str:
    """A table cell on one line, so each row renders as exactly one terminal line."""
    return " ".join(text.split())


# ── list ────────────────────────────────────────────────────────────────────────────────────


@app.command("list", help="列出岗位，可按状态、评级筛选。List job notes.")
def list_command(
    ctx: typer.Context,
    status: Annotated[
        list[JobStatus] | None,
        typer.Option(
            "--status",
            "-s",
            case_sensitive=False,
            metavar=_STATUS,
            help="按状态筛选，可重复。Filter by status.",
        ),
    ] = None,
    tier: Annotated[
        list[Tier] | None,
        typer.Option(
            "--tier",
            "-t",
            case_sensitive=False,
            help="按评级筛选，可重复，不分大小写。Filter by tier.",
        ),
    ] = None,
) -> None:
    """List job notes (newest first), optionally filtered by status and tier."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    vault = settings.paths
    records, invalid = vault_io.scan_jobs(vault)
    shown = vault_io.filter_jobs(records, status=status, tier=tier)
    shown.sort(key=lambda r: (r.job.discovered_date or date.min, r.path.name), reverse=True)
    today = config_today(settings)
    data = {
        "count": len(shown),
        "jobs": [_job_summary(record, vault) for record in shown],
        "skipped_invalid": [_rel(path, vault) for path in invalid],
    }

    def human() -> None:
        console = ui.get_console()
        if not shown:
            filtered = bool(status or tier)
            console.print(
                Text(
                    "没有符合条件的岗位。" if filtered else "vault 里还没有岗位。", style="ld.muted"
                )
            )
            _next_step(
                "去掉筛选条件再试一次。"
                if filtered
                else "运行 `landed vault new-job --company … --role …` 新建一个，或用 /scout 搜索。"
            )
        else:
            console.print(_jobs_table(shown, today, console))
            console.print(
                Text(f"共 {len(shown)} 个岗位，按发现日期从新到旧排列。", style="ld.muted")
            )
        if invalid:
            ui.print_warning(
                f"{len(invalid)} 篇笔记格式有误，没有列出。",
                fix="运行 `landed vault validate` 查看原因。",
            )

    ui.emit(data, json_mode=flags.json, human=human)


# ── show ────────────────────────────────────────────────────────────────────────────────────


def _score_text(job: JobNote) -> str:
    if job.match_score is None:
        return ""
    parts = [
        f"{name} {value}"
        for name, value in (
            ("技能", job.score_skill),
            ("签证", job.score_visa),
            ("薪资", job.score_salary),
        )
        if value is not None
    ]
    return f"{job.match_score}（{' · '.join(parts)}）" if parts else str(job.match_score)


def _linked_path(link: str | None, vault: VaultPaths) -> Path | None:
    """The vault file a ``[[wikilink]]`` field (``resume_pdf``, ``prep_doc``) points at.

    ``[[path|alias]]`` and ``[[path#heading]]`` count as ``path``; a link without an extension
    is a note (``.md``), as in Obsidian. ``None`` for an empty field.
    """
    target = (link or "").strip()
    if target.startswith("[[") and target.endswith("]]"):
        target = target[2:-2]
    target = target.split("|", 1)[0].split("#", 1)[0].strip()
    if not target:
        return None
    path = vault.root / target
    note = path.with_name(path.name + ".md")
    if not path.suffix or (not path.exists() and note.exists()):
        return note
    return path


@app.command("show", help="显示一个岗位的详情和时间线。Show one job note.")
def show_command(
    ctx: typer.Context,
    ref: Annotated[str, typer.Argument(metavar=cli_help.JOB_ID, help=_REF_HELP)],
) -> None:
    """Show a job's frontmatter summary, its timeline and whether the JD is archived."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    vault = settings.paths
    record = vault_io.find_job(vault, ref)
    note = vault_io.read_note(record.path)
    timeline = vault_io.timeline_entries(note.content)
    jd_archived = bool(vault_io.get_section(note.content, vault_io.SECTION_JD))
    has_diagnosis = bool(vault_io.get_section(note.content, vault_io.SECTION_DIAGNOSIS))
    job = record.job
    data = {
        "job": job.to_frontmatter(),
        "path": _rel(record.path, vault),
        "timeline": [{"day": entry.day, "text": entry.text} for entry in timeline],
        "jd_archived": jd_archived,
        "has_diagnosis": has_diagnosis,
    }

    def human() -> None:
        console = ui.get_console()
        today = config_today(settings)
        console.print(Text(f"{job.role} @ {job.company_name}", style="ld.title"))
        rows: list[tuple[str, str | Text | None]] = [
            ("job_id", job.job_id),
            ("状态", ui.status_text(job.status.value)),
            ("评级", ui.tier_text(job.tier.value)),
            ("匹配分", _score_text(job)),
            ("地点", job.location),
            ("薪资", salary_display(job.salary_range)),
            ("来源", job.source),
            ("投递链接", job.apply_url),
            ("发现日期", job.discovered_date.isoformat() if job.discovered_date else None),
            ("投递日期", job.applied_date.isoformat() if job.applied_date else None),
            ("最后邮件", job.last_email_date.isoformat() if job.last_email_date else None),
            ("截止/面试日", _deadline_text(job, today, label=True)),
        ]
        # Files last, as paths (never `[[wikilinks]]`), each on its own hanging line so a long
        # path is never folded in the middle of a name (it may run past the edge instead).
        files = [
            (name, path)
            for name, path in (
                ("简历", _linked_path(job.resume_pdf, vault)),
                ("面试准备", _linked_path(job.prep_doc, vault)),
                ("笔记", record.path),
            )
            if path is not None
        ]
        label_width = max(cell_len(name) for name, _ in [*rows, *files])
        grid = Table.grid(padding=(0, 2))
        grid.add_column(style="ld.muted", no_wrap=True, min_width=label_width)
        grid.add_column(overflow="fold")
        for name, value in rows:
            if value:
                grid.add_row(name, value)
        console.print(Padding(grid, (0, 0, 0, 2)))
        for name, path in files:
            gap = " " * (label_width - cell_len(name) + 2)
            lead = Text.assemble("  ", (name, "ld.muted"), gap)
            body = _path_text(path, vault)
            ui.print_hanging(lead, body, indent=2 + label_width + 2, console=console)
        console.print(Text(f"时间线（{len(timeline)}）", style="ld.title"))
        if timeline:
            lines = Table.grid(padding=(0, 2))
            lines.add_column(style="ld.muted", no_wrap=True)
            lines.add_column(overflow="fold")
            for entry in timeline:
                lines.add_row(entry.day.isoformat(), entry.text)
            console.print(Padding(lines, (0, 0, 0, 2)))
        else:
            console.print(Padding(Text("时间线还是空的。", style="ld.muted"), (0, 0, 0, 2)))
        if jd_archived:
            ui.print_success("原始 JD 已归档")
        else:
            ui.print_warning(
                "原始 JD 还没有归档。",
                fix=f"把 JD 原文粘贴到笔记的 `## {vault_io.SECTION_JD}` 一节；"
                "定制简历和面试准备都会用到它。",
            )

    ui.emit(data, json_mode=flags.json, human=human)


# ── new-job ─────────────────────────────────────────────────────────────────────────────────


#: A JD is a few KB of text; a bigger ``--jd-file`` is not one (and would bloat the note).
JD_MAX_BYTES = 1024 * 1024
#: File names a JD never has: keys, credentials, key stores and databases (refused even in the
#: JD folder). Whole-name patterns, compared case-insensitively.
_SECRET_NAMES = (
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    "id_xmss*",
    "client_secret*.json",
    "service-account*.json",
    "secrets.y*ml",
    "*netrc",
    "*.env",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.ppk",
    "*.jks",
    "*.keystore",
    "*.keychain-db",
    "*.kdbx",
    "*.db",
    "*.db-*",
    "*.sqlite*",
)
#: Token and credential names, except for Markdown (``design-token.md``, ``credentials.md`` and
#: ``credentials-engineer.md`` are ordinary notes; ``gmail_token.json`` is not).
_SECRET_NAMES_BUT_MARKDOWN = (
    "credentials",
    "credentials.*",
    "*[-_.]credentials",
    "*[-_.]credentials.*",
    "token",
    "token.*",
    "*[-_.]token",
    "*[-_.]token.*",
    "*kubeconfig*",
)
_MARKDOWN_SUFFIXES = frozenset({".md", ".markdown"})
#: The copy command is only suggested for a file that looks like a saved JD.
_JD_SUFFIXES = frozenset({".md", ".markdown", ".txt", ".text", ".html", ".htm"})
#: Text that is never a JD: a private key block, an OAuth token or client file, AWS keys.
_SECRET_MARKERS = (
    ("PRIVATE KEY-----", "私钥"),
    ('"refresh_token"', "OAuth 令牌（`refresh_token`）"),
    ('"client_secret"', "OAuth 客户端密钥（`client_secret`）"),
    ("aws_secret_access_key", "AWS 密钥（`aws_secret_access_key`）"),
)
#: ``--jd-file`` reads only files in ``<vault>/.landed/<JD_STATE_FOLDER>/`` (:func:`jd_folder`).
JD_STATE_FOLDER = "jd"
_JD_FIX = (
    "把 JD 原文另存为 `vault/.landed/jd/` 里的普通文本 / Markdown 文件（例如 `vault/.landed/jd/"
    "<公司>.md`），再用 `--jd-file` 传入；也可以不传，之后把 JD 粘贴进笔记。"
)
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_NO_LINK_ERRNOS = frozenset({errno.ELOOP, errno.ENOTDIR, errno.EMLINK})


def jd_folder(vault: VaultPaths) -> Path:
    """``<vault>/.landed/jd/``: the one folder ``vault new-job --jd-file`` reads from."""
    return vault.state_dir / JD_STATE_FOLDER


def _secret_name(name: str) -> bool:
    folded = name.casefold()
    patterns: tuple[str, ...] = _SECRET_NAMES
    if Path(folded).suffix not in _MARKDOWN_SUFFIXES:
        patterns += _SECRET_NAMES_BUT_MARKDOWN
    return any(fnmatch.fnmatchcase(folded, pattern) for pattern in patterns)


def _hidden(part: str) -> bool:
    """``.ssh``, ``.env``: a hidden file or folder (``.`` and ``..`` are not)."""
    return part.startswith(".") and part not in {".", ".."}


def _linked_jd_folder(vault: VaultPaths) -> Path | None:
    """``.landed`` or ``.landed/jd`` when it exists but is a symlink (or not a folder)."""
    for folder in (vault.state_dir, jd_folder(vault)):
        try:
            info = folder.lstat()
        except OSError:
            return None  # missing: `mkdir -p` creates it
        if not stat.S_ISDIR(info.st_mode):  # lstat: a symlink is not a folder here
            return folder
    return None


def _may_copy(path: Path, settings: Settings) -> bool:
    """Whether the copy command may be suggested for ``path``: the copy would pass every rule.

    Only for a regular file (resolved) with one link and a JD-like extension
    (:data:`_JD_SUFFIXES`), outside the JD folder (``path`` itself and its target), with no
    hidden part anywhere in its path, no secret name, not a file the settings name for secrets
    and not an /apply receipt, at most :data:`JD_MAX_BYTES`, and a path that prints as a
    one-line command. Otherwise the refusal names no command: it would hand over the very file
    it refused (a prompt-injected agent reads the JSON fix too).
    """
    vault = settings.paths
    folder = jd_folder(vault)
    given = path.absolute()
    try:
        resolved = path.resolve(strict=True)
        info = resolved.stat()
        inside = any(
            parts_within(where, area) is not None
            for where, area in (
                (resolved, folder),
                (given.parent, folder),
                (resolved, vault.receipts),
            )
        )
    except (OSError, RuntimeError):
        return False
    shown = f"{given}{resolved}{folder}"
    return not (
        inside
        or any(_hidden(part) for part in (*resolved.parts, *given.parts))
        or any(
            Path(name).suffix.casefold() not in _JD_SUFFIXES for name in (resolved.name, path.name)
        )
        or _secret_name(resolved.name)
        or _secret_name(path.name)
        or not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or info.st_size > JD_MAX_BYTES
        or (info.st_dev, info.st_ino) in _secret_files(settings)
        or "`" in shown
        or vault_io.has_control_characters(shown)
    )


def _copy_fix(path: Path, settings: Settings) -> str:
    """The exact commands that put ``path`` where ``--jd-file`` reads it, each on its own line;
    the generic advice when a copy would be wrong (:func:`_may_copy`)."""
    vault = settings.paths
    linked = _linked_jd_folder(vault)
    if linked is not None:
        return (
            f"`{linked}` 是符号链接（或不是文件夹），JD 文件夹里不能有链接：先把它换成普通文件夹，"
            "再把 JD 原文存进 `vault/.landed/jd/`。"
        )
    if not _may_copy(path, settings):
        return _JD_FIX
    folder = jd_folder(vault)
    if os.path.lexists(folder / path.name):  # `cp` would overwrite it, or write through a link
        return (
            f"JD 文件夹里已经有一个 `{path.name}`（文件或链接），复制会覆盖它：把 JD 原文另存为 "
            "`vault/.landed/jd/` 里一个新名字的文件，再用 `--jd-file` 传入。"
        )
    quote = vault_io.shell_quote
    return (
        "先复制到 vault 的 JD 文件夹：\n"
        f"`mkdir -p {quote(folder)} && cp {quote(path.absolute())} {quote(f'{folder}/')}`\n"
        "再改用复制后的文件：\n"
        f"`--jd-file {quote(folder / path.name)}`\n"
        "也可以不传 `--jd-file`，之后把 JD 粘贴进笔记。"
    )


def _jd_refused(
    path: Path, why: str, *, fix: str = _JD_FIX, code: str = "jd_file_not_allowed"
) -> VaultUsageError:
    return VaultUsageError(
        f"不能读取 JD 文件 `{path}`，什么都没有创建",
        why=why,
        fix=fix,
        code=code,
        details={"path": str(path)},
    )


def _jd_parts(path: Path, settings: Settings) -> tuple[str, ...]:
    """The parts of the resolved ``--jd-file`` below :func:`jd_folder`, when a JD may have them.

    Only files in ``<vault>/.landed/jd/`` (symlinks count where they point; the folder is found
    by device and inode, so another case on a case-insensitive disk is the same folder).
    Refused: anything else (with the copy command as the fix), hidden files and folders
    (``.ssh``, ``.env``, ``.git``) and key, token and database names.

    Raises:
        VaultUsageError: exit 2, ``jd_file_not_allowed``.
    """
    folder = jd_folder(settings.paths)
    try:
        parts = parts_within(path, folder)
    except (OSError, RuntimeError):
        parts = None
    if not parts:
        link = ""
        with contextlib.suppress(OSError, RuntimeError):
            if path.is_symlink() and parts_within(path.absolute().parent, folder) is not None:
                link = f"`{path}` 是符号链接，指向 JD 文件夹外面；"
        raise _jd_refused(
            path,
            f"{link}`--jd-file` 只读 vault 的 JD 文件夹 `{folder}/` 里的文件（符号链接按它指向的"
            "位置算）；别处的文件可能是私密文件（例如 `~/.ssh` 里的密钥），不会被存进笔记。",
            fix=_copy_fix(path, settings),
        )
    hidden = [part for part in parts if _hidden(part)]
    if hidden:
        raise _jd_refused(
            path,
            f"路径里有隐藏的文件夹或文件 `{hidden[0]}`：那里通常放密钥和设置，不会是 JD。",
        )
    if _secret_name(parts[-1]):
        raise _jd_refused(
            path, f"`{parts[-1]}` 是密钥、登录凭据或数据库这类文件，不会是 JD，也不该进笔记。"
        )
    return parts


def _open_jd(parts: tuple[str, ...], vault: VaultPaths) -> int:
    """Open ``<vault>/.landed/jd/<parts>`` one folder at a time, never following a link.

    Each folder below the vault root (``.landed``, ``jd``, then ``parts``) and the file itself are
    opened with ``O_NOFOLLOW`` relative to the folder before (``dir_fd``), so a folder swapped
    for a symlink after :func:`_jd_parts` is refused, not followed. The folder descriptors are
    closed again.

    Raises:
        OSError: ``ELOOP`` / ``ENOTDIR`` / ``EMLINK`` for a link on the way, or any open error.
    """
    opened: list[int] = []
    try:
        opened.append(os.open(vault.root.resolve(), _DIR_FLAGS))
        for name in (".landed", JD_STATE_FOLDER, *parts[:-1]):
            opened.append(os.open(name, _DIR_FLAGS | os.O_NOFOLLOW, dir_fd=opened[-1]))
        file_flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
        return os.open(parts[-1], file_flags, dir_fd=opened[-1])
    finally:
        for fd in opened:
            os.close(fd)


def _secret_files(settings: Settings) -> set[tuple[int, int]]:
    """``(st_dev, st_ino)`` of the files the settings name for secrets (any spelling or link)."""
    found: set[tuple[int, int]] = set()
    for secret in (
        settings.gmail_credentials_path,
        settings.gmail_token_path,
        env_file_path(),
        project_root() / ".env",
        settings.db_path,
    ):
        with contextlib.suppress(OSError):
            info = secret.stat()
            found.add((info.st_dev, info.st_ino))
    return found


def _jd_file_problem(info: os.stat_result, settings: Settings) -> tuple[str, str] | None:
    """``(why, code)`` when the opened file may not be read as a JD."""
    if not stat.S_ISREG(info.st_mode):
        return "它不是普通文件。", "jd_file_not_allowed"
    if (info.st_dev, info.st_ino) in _secret_files(settings):
        return (
            "这是设置里的登录凭据、令牌、`.env` 或数据库文件（同一个文件，只是换了名字或大小写），"
            "不会是 JD，也不该进笔记。",
            "jd_file_not_allowed",
        )
    if info.st_nlink > 1:
        return (
            "这个文件有硬链接（同一份内容在别处还有名字，可能是密钥或登录凭据），为安全起见不读取；"
            "把 JD 另存为一个新文件再传入。",
            "jd_file_not_allowed",
        )
    if info.st_size > JD_MAX_BYTES:
        return (
            f"文件有 {info.st_size:,} 字节，超过 1 MB：JD 原文通常只有几 KB。",
            "jd_file_too_large",
        )
    return None


def _link_refused(path: Path, parts: tuple[str, ...], vault: VaultPaths) -> VaultUsageError:
    """The refusal when :func:`_open_jd` met a link: it names the link while it is there."""
    base = vault.root.resolve()
    names = (".landed", JD_STATE_FOLDER, *parts)
    for depth in range(1, len(names) + 1):
        here = base.joinpath(*names[:depth])
        try:
            info = here.lstat()
        except OSError:
            break
        folder_expected = depth < len(names)
        if stat.S_ISLNK(info.st_mode) or (folder_expected and not stat.S_ISDIR(info.st_mode)):
            shown = vault.root.joinpath(*names[:depth])
            fix = (
                f"先把 `{shown}` 换成普通文件夹，再把 JD 原文存进 `vault/.landed/jd/`。"
                if depth <= 2  # .landed or jd itself
                else _JD_FIX
            )
            return _jd_refused(
                path, f"`{shown}` 是符号链接，JD 文件夹里不能有链接；读取不会跟随链接。", fix=fix
            )
    return _jd_refused(
        path,
        "读取时路径里出现了符号链接（文件或文件夹在检查之后被换掉了），读取不会跟随链接。",
    )


def _jd_unreadable(path: Path, exc: Exception) -> LandedError:
    return LandedError(
        f"无法读取 JD 文件 `{path}`。",
        why=f"{type(exc).__name__}: {exc}",
        fix="确认文件存在、可读并且是 UTF-8 编码的文本或 Markdown。",
        code="jd_file_unreadable",
        title="无法读取 JD 文件",
    )


def _read_jd(path: Path | None, settings: Settings) -> str:
    """The ``--jd-file`` text ("" without one).

    The location is checked first (:func:`_jd_parts`: only ``<vault>/.landed/jd/``); then the
    file is opened folder by folder without following a link (:func:`_open_jd`) and the open
    descriptor is checked: a regular file, not one of the secret files the settings name
    (compared by device and inode, so a case variant or another link name is caught), no other
    hard link, at most :data:`JD_MAX_BYTES`.

    Raises:
        VaultUsageError: the file may not be read (exit 2, ``jd_file_not_allowed`` /
            ``jd_file_too_large``).
        LandedError: ``jd_file_unreadable`` — not UTF-8 text, or no access (exit 1).
    """
    if path is None:
        return ""
    parts = _jd_parts(path, settings)
    try:
        fd = _open_jd(parts, settings.paths)
    except OSError as exc:
        if exc.errno in _NO_LINK_ERRNOS:  # a link on the way (there all along, or swapped in)
            raise _link_refused(path, parts, settings.paths) from exc
        raise _jd_unreadable(path, exc) from exc
    with os.fdopen(fd, "rb") as handle:
        problem = _jd_file_problem(os.fstat(handle.fileno()), settings)
        if problem is not None:
            raise _jd_refused(path, problem[0], code=problem[1])
        try:
            raw = handle.read(JD_MAX_BYTES + 1)
        except OSError as exc:
            raise _jd_unreadable(path, exc) from exc
    if len(raw) > JD_MAX_BYTES:  # grew after the check
        raise _jd_refused(path, "文件超过 1 MB：JD 原文通常只有几 KB。", code="jd_file_too_large")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _jd_unreadable(path, exc) from exc
    folded = text.casefold()
    for marker, kind in _SECRET_MARKERS:
        if marker.casefold() in folded:
            raise _jd_refused(
                path,
                f"文件内容里有{kind}：这是密钥或登录凭据，不会是 JD，也不该存进笔记。",
            )
    return text.replace("\r\n", "\n").replace("\r", "\n")  # as text-mode reading does


@app.command("new-job", help="新建岗位笔记（公司页不存在时一并创建）。Create a job note.")
def new_job_command(  # noqa: PLR0917 - Typer maps parameters to CLI options
    ctx: typer.Context,
    company: Annotated[str, typer.Option("--company", "-c", help="公司名。Company name.")],
    role: Annotated[str, typer.Option("--role", "-r", help="岗位名称。Job title.")],
    url: Annotated[str | None, typer.Option("--url", help="投递链接。Apply URL.")] = None,
    location: Annotated[str | None, typer.Option("--location", help="地点。Location.")] = None,
    source: Annotated[
        str,
        typer.Option("--source", help="来源，例如 LinkedIn / Indeed / Referral / Manual。Source."),
    ] = "Manual",
    tier: Annotated[
        Tier, typer.Option("--tier", case_sensitive=False, help="评级，不分大小写。Tier.")
    ] = Tier.C,
    score: Annotated[
        int | None, typer.Option("--score", min=0, max=100, help="匹配分。Match score.")
    ] = None,
    jd_file: Annotated[
        Path | None,
        typer.Option(
            "--jd-file",
            exists=True,
            dir_okay=False,
            readable=True,
            help="JD 原文（文本或 Markdown，只读 vault/.landed/jd/ 里的文件，最大 1 MB），"
            "归档进笔记。JD file in vault/.landed/jd/.",
        ),
    ] = None,
    day: Annotated[
        datetime | None,
        typer.Option("--date", formats=_DATE_FORMATS, help="发现日，默认今天。Date found."),
    ] = None,
) -> None:
    """Create a job note (and the company note when it does not exist yet).

    The company name is cleaned once (:func:`~landed_agent.schemas.clean_company_name`) and that
    one value names both the ``[[wikilink]]`` and ``03_Companies/<name>.md``. The company note is
    resolved first: when it cannot be written nothing has been created yet, so re-running the
    command never leaves a ``-2`` duplicate job behind.
    """
    flags = ui.app_context(ctx)
    settings = get_settings()
    vault = settings.paths
    when = _day(day)
    jd = _read_jd(jd_file, settings)
    name = clean_company_name(company)
    if not name:
        raise SchemaValidationError(
            "无法新建岗位：公司名无效。",
            why='去掉文件名里不能用的字符（\\ / : * ? " < > | # ^ [ ]）后，公司名什么也没剩下。',
            fix='传入真实的公司名，例如 `--company "Tailspin Payments"`。',
            title="无法新建岗位",
            details={"field": "company"},
        )
    base_id = vault_io.make_job_id(name, role, when)
    job_id = vault_io.make_job_id(name, role, when, vault_io.existing_job_ids(vault))
    try:
        job = JobNote(
            job_id=job_id,
            company=name,
            role=role,
            location=location,
            source=source,
            apply_url=url,
            match_score=score,
            tier=tier,
            discovered_date=when,
        )
    except ValidationError as exc:
        raise SchemaValidationError(
            "无法新建岗位：参数不符合格式。",
            why="；".join(str(error.get("msg", "")) for error in exc.errors(include_url=False)),
            fix="检查 `--company` 和 `--role` 是否为空，然后重试。",
            title="无法新建岗位",
        ) from None
    companies_before = set(vault.companies.glob("*.md")) if vault.companies.is_dir() else set()
    company_path = vault_io.ensure_company_note(vault, job.company)
    company_created = company_path not in companies_before
    path = vault_io.create_job_note(vault, job, jd_markdown=jd, today=when)
    refresh = board.try_refresh_board(vault)
    data = {
        "job_id": job.job_id,
        "path": _rel(path, vault),
        "company_note": _rel(company_path, vault),
        "company_note_created": company_created,
        "jd_archived": bool(jd.strip()),
        "duplicate_of": base_id if job_id != base_id else None,
        "job": vault_io.load_job(path).to_frontmatter(),  # as written (cssclasses included)
        "board_refreshed": refresh.warning is None,
        "board_warning": refresh.warning,
        "board_backup_path": _backup_rel(refresh.backup_path, vault),
    }

    def human() -> None:
        console = ui.get_console()
        ui.print_success(f"已新建岗位笔记：{_label(job)}")
        console.print(Padding(_path_text(path, vault), (0, 0, 0, 2)))
        console.print(Padding(Text.assemble(("job_id  ", "ld.muted"), job.job_id), (0, 0, 0, 2)))
        if company_created:
            console.print(
                Padding(
                    Text.assemble(("已创建公司页  ", "ld.muted"), _path_text(company_path, vault)),
                    (0, 0, 0, 2),
                )
            )
        if job_id != base_id:
            ui.print_warning(
                f"已经有 job_id 为 `{base_id}` 的岗位，新笔记的 job_id 加了后缀。",
                fix=f"如果是重复创建，删除 `{_rel(path, vault)}` 即可。",
            )
        if refresh.warning:
            ui.print_warning(refresh.warning, fix="稍后运行 `landed vault board` 重新生成看板。")
        _print_board_backup(refresh.backup_path, vault)
        _next_step(f"/tailor {job.job_id}")

    ui.emit(data, json_mode=flags.json, human=human)


# ── set-status ──────────────────────────────────────────────────────────────────────────────


@app.command(
    "set-status",
    help="修改岗位状态：按状态机校验，写入时间线和状态历史。Change a job's status.",
)
def set_status_command(  # noqa: PLR0917 - Typer maps parameters to CLI options
    ctx: typer.Context,
    ref: Annotated[str, typer.Argument(metavar=cli_help.JOB_ID, help=_REF_HELP)],
    status: Annotated[
        JobStatus,
        typer.Argument(case_sensitive=False, metavar=_STATUS, help="新状态。New status."),
    ],
    note: Annotated[str, typer.Option("--note", "-n", help="写进时间线的备注。Note.")] = "",
    day: Annotated[
        datetime | None,
        typer.Option("--date", formats=_DATE_FORMATS, help="时间线日期，默认今天。Timeline date."),
    ] = None,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="手动纠错：跳过状态机校验，时间线会注明 manual override。Manual override.",
        ),
    ] = False,
) -> None:
    """Move a job to a new status (timeline entry + status history in the local database).

    Raises:
        VaultUsageError: ``future_date`` — ``--date`` after today in ``LANDED_TIMEZONE`` (exit 2).
    """
    flags = ui.app_context(ctx)
    settings = get_settings()
    vault = settings.paths
    today = config_today()
    if day is not None and day.date() > today:
        raise VaultUsageError(
            f"`--date {day.date().isoformat()}` 还没到，状态没有修改",
            why=f"时间线日期是这次变化发生的那一天，不能晚于今天（{today.isoformat()}，"
            f"时区 {settings.landed_timezone}）。",
            fix="写实际发生的那一天，或去掉 `--date` 用今天；将来的面试或截止日写进笔记的 "
            "`next_deadline`。",
            code="future_date",
            details={"date": day.date().isoformat(), "today": today.isoformat()},
        )
    before = vault_io.find_job(vault, ref)
    old = before.job.status
    when = _day(day)
    backdate = day.date() if day is not None else None  # None: today, history stamped "now"
    changed = old != status
    if changed and (force or can_transition(old, status)):
        with DedupStore(settings.db_path) as store:
            record = vault_io.set_status(
                vault,
                str(before.path),
                status,
                note=note,
                day=backdate,
                force=force,
                history=store,
            )
    else:  # no-op, or an illegal transition that set_status rejects with the full explanation
        record = vault_io.set_status(vault, str(before.path), status, note=note, day=backdate)
    forced = changed and not can_transition(old, status)
    prefix = f"状态 {old.value} → {status.value}"
    entry = next(
        (
            e
            for e in vault_io.timeline_entries(vault_io.read_note(record.path).content)
            if e.day == when and e.text.startswith(prefix)
        ),
        None,
    )
    job = record.job
    refresh = board.try_refresh_board(vault) if changed else board.BoardRefresh()
    data = {
        "job_id": job.job_id,
        "from": old.value,
        "to": job.status.value,
        "changed": changed,
        "forced": forced,
        "applied_date": job.applied_date,
        "timeline_entry": entry.render() if (changed and entry) else None,
        "path": _rel(record.path, vault),
        "board_refreshed": changed and refresh.warning is None,
        "board_warning": refresh.warning,
        "board_backup_path": _backup_rel(refresh.backup_path, vault),
    }

    def human() -> None:
        console = ui.get_console()
        if not changed:
            ui.print_info(f"「{_label(job)}」的状态已经是 {status_label(old)}，没有做任何修改。")
            return
        ui.print_success(
            f"已把「{_label(job)}」从 {status_label(old)} 改为 {status_label(job.status)}"
        )
        console.print(Padding(_path_text(record.path, vault), (0, 0, 0, 2)))
        if entry is not None:
            console.print(
                Padding(Text.assemble(("时间线  ", "ld.muted"), entry.render()), (0, 0, 0, 2))
            )
        if job.applied_date and before.job.applied_date is None:
            console.print(
                Padding(
                    Text.assemble(("投递日期  ", "ld.muted"), job.applied_date.isoformat()),
                    (0, 0, 0, 2),
                )
            )
        if forced:
            ui.print_warning("这次修改跳过了状态机校验，时间线已标记 (manual override)。")
        if refresh.warning:
            ui.print_warning(refresh.warning, fix="稍后运行 `landed vault board` 重新生成看板。")
        _print_board_backup(refresh.backup_path, vault)
        _next_step(f"`landed vault show {job.job_id}` 查看完整时间线")

    ui.emit(data, json_mode=flags.json, human=human)


# ── board ───────────────────────────────────────────────────────────────────────────────────


@app.command(
    "board",
    help="重新生成投递进度看板（不改岗位笔记）。Regenerate the Kanban board.",
)
def board_command(ctx: typer.Context) -> None:
    """Regenerate ``00_Dashboard/📋 投递进度看板.md`` from the job notes (a derived view).

    ``--json`` paths are vault-relative POSIX (``vault`` is the absolute vault root).
    """
    flags = ui.app_context(ctx)
    vault = get_settings().paths
    result = board.refresh_board(vault)
    data = {
        "vault": str(vault.root),
        "path": board.vault_rel(result.path, vault),
        "changed": result.changed,
        "cards": int(result.cards),
        "by_status": {status: int(count) for status, count in result.by_status.items()},
        "hidden_skip": int(result.hidden_skip),
        "invalid": [board.vault_rel(path, vault) for path in result.invalid],
        "backup_path": _backup_rel(result.backup_path, vault),
    }

    def human() -> None:
        console = ui.get_console()
        lanes = sum(1 for count in result.by_status.values() if count)
        detail = f"{result.cards} 张卡片，分布在 {lanes} 列"
        if result.hidden_skip:
            detail += f"（{result.hidden_skip} 个 Skip 岗位不上看板）"
        if not result.cards:
            detail = "02_Jobs 里还没有可以上看板的岗位笔记"
            if result.hidden_skip:
                detail += f"（{result.hidden_skip} 个 Skip 岗位不上看板）"
            ui.print_info(f"看板是空的：{detail}")
        elif result.changed:
            ui.print_success(f"已重新生成投递进度看板：{detail}")
        else:
            ui.print_info(f"投递进度看板已是最新：{detail}")
        ui.print_hanging(Text("  "), _path_text(result.path, vault), indent=2, console=console)
        _print_board_backup(result.backup_path, vault)
        if result.invalid:
            ui.print_warning(
                f"{len(result.invalid)} 篇岗位笔记格式有误，没有放进看板。",
                fix="运行 `landed vault validate` 查看并修复。",
            )
            _board_next(console, "landed vault validate")
        elif not result.cards:
            _board_next(
                console, "/scout", "在 Claude Code 里运行 `/scout`，找到的 A / B 岗位会出现在看板上"
            )

    ui.emit(data, json_mode=flags.json, human=human)
