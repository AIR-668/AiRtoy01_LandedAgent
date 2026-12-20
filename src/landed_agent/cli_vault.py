"""``landed vault`` — validate, list, show, create and move job notes (INTERFACES §3 CLI).

Registered in ``cli.py`` with ``app.add_typer(cli_vault.app, name="vault")``. Every command
honours the global ``--json`` flag; errors are :class:`~landed_agent.errors.LandedError` subclasses
rendered by the root group (``vault validate`` exits with 4 when a note is invalid).
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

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
from landed_agent.config import VaultPaths, get_settings
from landed_agent.config import today as config_today
from landed_agent.dedup_store import DedupStore
from landed_agent.errors import LandedError, SchemaValidationError
from landed_agent.schemas import JobNote, JobRecord, JobStatus, Tier, clean_company_name
from landed_agent.state_machine import can_transition
from landed_agent.vault_io import ValidationIssue

__all__ = ["app"]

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
# 截止日 always stay).
_LIST_COLUMNS = ("公司", "岗位", "评级", "匹配分", "状态", "截止/面试日")
_LIST_DROP_ORDER = ("评级", "匹配分")
_FLEX_MIN = {"公司": 10, "岗位": 16}
_UNLIMITED = 10_000
_ID_INDENT = 2


class _RowsWithIds:
    """A `vault list` table whose rows are each followed by their job_id on a line of its own."""

    def __init__(self, table: Table, job_ids: list[str]) -> None:
        self.table = table
        self.job_ids = job_ids

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        # Every cell is single-line (no_wrap), so the last len(job_ids) lines are the data rows.
        lines = console.render_lines(self.table, options, pad=False)
        head = len(lines) - len(self.job_ids)
        new_line = Segment.line()
        for line in lines[:head]:
            yield from line
            yield new_line
        for line, job_id in zip(lines[head:], self.job_ids, strict=True):
            yield from line
            yield new_line
            # Indented under its row; wider than the terminal it folds (never cut).
            ident = Text(job_id, style="ld.muted", overflow="fold")
            yield from console.render(Padding(ident, (0, 0, 0, _ID_INDENT)), options)


def _jobs_table(records: list[JobRecord], today: date, console: Console) -> RenderableType:
    """The `vault list` table fitted to the console, with every job_id shown whole."""
    rows: list[dict[str, str | Text]] = [
        {
            "公司": _one_line(record.job.company_name),
            "岗位": _one_line(record.job.role),
            "评级": ui.tier_text(record.job.tier.value),
            "匹配分": "" if record.job.match_score is None else str(record.job.match_score),
            "状态": ui.status_text(record.job.status.value),
            "截止/面试日": _deadline_text(record.job, today),
            "job_id": record.job.job_id,
        }
        for record in records
    ]
    natural = {
        name: max([cell_len(name)] + [cell_len(str(row[name])) for row in rows])
        for name in _FLEX_MIN
    }

    def build(names: list[str], caps: dict[str, int]) -> Table:
        table = ui.make_table(f"岗位（{len(records)}）")
        for name in names:
            if name in caps:
                table.add_column(name, no_wrap=True, overflow="ellipsis", max_width=caps[name])
            elif name == "job_id":
                table.add_column(name, style="ld.muted", no_wrap=True)
            else:
                justify: Literal["left", "right"] = "right" if name == "匹配分" else "left"
                table.add_column(name, no_wrap=True, justify=justify)
        for row in rows:
            table.add_row(*(row[name] for name in names))
        return table

    def spare_with(names: list[str]) -> int:
        tight = build(names, dict(_FLEX_MIN))
        return console.width - Measurement.get(console, unlimited, tight).maximum

    unlimited = console.options.update(width=_UNLIMITED)
    full = build([*_LIST_COLUMNS, "job_id"], dict(natural))  # nothing squeezed
    if Measurement.get(console, unlimited, full).maximum <= console.width:
        return full
    columns = list(_LIST_COLUMNS)
    spare = 0
    for drop in (None, *_LIST_DROP_ORDER):
        if drop is not None:
            columns.remove(drop)
        spare = spare_with(columns)
        if spare >= 0:
            break
    spare = max(spare, 0)
    grow_company = min(natural["公司"] - _FLEX_MIN["公司"], spare * 2 // 5)
    grow_role = min(natural["岗位"] - _FLEX_MIN["岗位"], spare - max(grow_company, 0))
    caps = {
        "公司": _FLEX_MIN["公司"] + max(grow_company, 0),
        "岗位": _FLEX_MIN["岗位"] + max(grow_role, 0),
    }
    return _RowsWithIds(build(columns, caps), [record.job.job_id for record in records])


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
        grid = Table.grid(padding=(0, 2))
        grid.add_column(style="ld.muted", no_wrap=True)
        grid.add_column(overflow="fold")
        rows: list[tuple[str, str | Text | None]] = [
            ("job_id", job.job_id),
            ("状态", ui.status_text(job.status.value)),
            ("评级", ui.tier_text(job.tier.value)),
            ("匹配分", _score_text(job)),
            ("地点", job.location),
            ("薪资", job.salary_range),
            ("来源", job.source),
            ("投递链接", job.apply_url),
            ("发现日期", job.discovered_date.isoformat() if job.discovered_date else None),
            ("投递日期", job.applied_date.isoformat() if job.applied_date else None),
            ("最后邮件", job.last_email_date.isoformat() if job.last_email_date else None),
            ("截止/面试日", _deadline_text(job, today, label=True)),
            ("简历", job.resume_pdf),
            ("面试准备", job.prep_doc),
            ("笔记", _path_text(record.path, vault)),
        ]
        for name, value in rows:
            if value:
                grid.add_row(name, value)
        console.print(Padding(grid, (0, 0, 0, 2)))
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


def _read_jd(path: Path | None) -> str:
    if path is None:
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise LandedError(
            f"无法读取 JD 文件 `{path}`。",
            why=f"{type(exc).__name__}: {exc}",
            fix="确认文件存在、可读并且是 UTF-8 编码的文本或 Markdown。",
            code="jd_file_unreadable",
            title="无法读取 JD 文件",
        ) from exc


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
            help="JD 原文（文本或 Markdown），归档进笔记。JD file.",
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
    vault = get_settings().paths
    when = _day(day)
    jd = _read_jd(jd_file)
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
        "job": job.to_frontmatter(),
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
    """Move a job to a new status (timeline entry + status history in the local database)."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    vault = settings.paths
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
            ui.print_info(f"「{_label(job)}」的状态已经是 {old.value}，没有做任何修改。")
            return
        ui.print_success(f"已把「{_label(job)}」从 {old.value} 改为 {job.status.value}")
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
