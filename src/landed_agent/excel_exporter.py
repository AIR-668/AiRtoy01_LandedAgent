"""Export ``02_Jobs/*.md`` to ``99_Attachments/Exports/tracker.xlsx`` (read-only derivative).

Data flows one way only — vault → Excel (iron rule 5). This module never opens an existing
workbook. Visual spec: ``docs/DESIGN_SYSTEM.md`` §8.4; colors come from :mod:`landed_agent.ui`.
"""

from __future__ import annotations

import os
import re
import tempfile
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

import typer
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, Cell
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.chart.marker import DataPoint
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.comments import Comment
from openpyxl.formatting.rule import CellIsRule, DataBarRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from landed_agent import ui
from landed_agent.config import VaultPaths, get_settings
from landed_agent.errors import VaultError
from landed_agent.schemas import JobRecord, JobStatus, salary_display
from landed_agent.vault_io import SECTION_TIMELINE, get_section, replace_file, scan_jobs

__all__ = ["COLUMNS", "FUNNEL_STAGES", "ColumnSpec", "ExportResult", "export_app", "export_tracker"]

FONT_NAME = "Calibri"
HEADER_FILL = "174A80"
BODY_COLOR = "111827"
MUTED_COLOR = "6B7280"
RULE_COLOR = "DDE2E9"
LINK_COLOR = "1F5A99"
BAR_COLOR = "5F93D0"
FUNNEL_BAR = "1F5A99"
OFFER_BAR = "11703D"
DATE_FORMAT = "yyyy-mm-dd"


@dataclass(frozen=True)
class ColumnSpec:
    """One column of the main sheet."""

    header: str
    key: str
    min_width: float
    max_width: float
    align: str = "left"


COLUMNS: tuple[ColumnSpec, ...] = (
    ColumnSpec("公司", "company", 14, 28),
    ColumnSpec("岗位", "role", 24, 48),
    ColumnSpec("评级", "tier", 6, 6, "center"),
    ColumnSpec("匹配分", "match_score", 8, 8, "right"),
    ColumnSpec("状态", "status", 12, 12, "center"),
    ColumnSpec("截止/面试日", "next_deadline", 12, 12, "center"),
    ColumnSpec("投递日", "applied_date", 12, 12, "center"),
    ColumnSpec("最近邮件", "last_email_date", 12, 12, "center"),
    ColumnSpec("地点", "location", 16, 30),
    ColumnSpec("薪资", "salary_range", 14, 22),
    ColumnSpec("来源", "source", 10, 14),
    ColumnSpec("投递链接", "apply_url", 10, 10, "center"),
    ColumnSpec("笔记", "note", 10, 10, "center"),
    ColumnSpec("job_id", "job_id", 22, 22),
)
_COL = {spec.key: get_column_letter(i) for i, spec in enumerate(COLUMNS, start=1)}

FUNNEL_STAGES: tuple[JobStatus, ...] = (
    JobStatus.DISCOVERED,
    JobStatus.TAILORED,
    JobStatus.APPLIED,
    JobStatus.OA,
    JobStatus.SCREEN,
    JobStatus.ONSITE,
    JobStatus.OFFER,
)
_RANK = {s: i for i, s in enumerate(FUNNEL_STAGES)}
_TRANSITION_RE = re.compile(r"状态\s*(\w+)\s*→\s*(\w+)")


@dataclass
class ExportResult:
    """Outcome of :func:`export_tracker`."""

    path: Path
    rows: int
    by_status: dict[str, int]
    generated_at: datetime
    funnel: dict[str, int] = field(default_factory=dict)
    skipped: list[Path] = field(default_factory=list)  # invalid notes left out of the export


def _fill(hex6: str) -> PatternFill:
    return PatternFill(fill_type="solid", start_color="FF" + hex6, end_color="FF" + hex6)


def _font(color: str = BODY_COLOR, *, bold: bool = False, size: float = 11, **kw: object) -> Font:
    return Font(name=FONT_NAME, size=size, bold=bold, color="FF" + color, **kw)


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_LINK_SCHEMES = ("http://", "https://")


def _clean(value: object) -> object:
    """Strip characters that openpyxl refuses (they would abort the whole export)."""
    if isinstance(value, str):
        return ILLEGAL_CHARACTERS_RE.sub("", value)
    return value


def _set(ws: Worksheet, row: int, column: int, value: object) -> Cell:
    """Write a value; text that looks like a formula is stored as plain text (no evaluation).

    Job notes contain untrusted text from job postings; ``=WEBSERVICE(...)`` in a role or location
    must never become a live formula (CSV/formula injection).
    """
    value = _clean(value)
    cell = ws.cell(row=row, column=column, value=value)
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        cell.data_type = "s"  # shared string: Excel shows the text and never evaluates it
    return cell


def _display_width(text: str) -> float:
    """Approximate Excel column width: CJK / full-width characters count double."""
    return sum(2.0 if unicodedata.east_asian_width(ch) in "WF" else 1.0 for ch in text)


def _obsidian_url(vault: VaultPaths, note: Path) -> str:
    rel = note.relative_to(vault.root).with_suffix("").as_posix()
    return f"obsidian://open?vault={quote(vault.root.name, safe='')}&file={quote(rel, safe='')}"


def _furthest_stage(record: JobRecord) -> JobStatus:
    """Furthest funnel stage a job reached (Rejected/Ghosted jobs keep their history)."""
    job = record.job
    status = JobStatus(job.status)
    if status in _RANK:
        return status
    best = JobStatus.APPLIED if job.applied_date else JobStatus.DISCOVERED
    try:
        body = record.path.read_text(encoding="utf-8")
    except OSError:
        return best
    for _old, new in _TRANSITION_RE.findall(get_section(body, SECTION_TIMELINE) or ""):
        try:
            stage = JobStatus(new)
        except ValueError:
            continue
        if stage in _RANK and _RANK[stage] > _RANK[best]:
            best = stage
    return best


def _sort_key(record: JobRecord) -> tuple[int, date, int]:
    job = record.job
    deadline = job.next_deadline
    return (deadline is None, deadline or date.max, -(job.match_score or 0))


def _write_jobs_sheet(ws: Worksheet, records: Sequence[JobRecord], vault: VaultPaths) -> None:
    ws.title = "岗位总表"
    header_font = _font("FFFFFF", bold=True)
    thin = Side(style="thin", color="FF" + RULE_COLOR)
    border = Border(bottom=thin)
    widths = [_display_width(spec.header) + 2 for spec in COLUMNS]

    for col, spec in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=col, value=spec.header)
        cell.font = header_font
        cell.fill = _fill(HEADER_FILL)
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 24

    for row, record in enumerate(records, start=2):
        job = record.job
        values: dict[str, object] = {
            "company": job.company_name,
            "role": job.role,
            "tier": str(job.tier),
            "match_score": job.match_score,
            "status": str(job.status),
            "next_deadline": job.next_deadline,
            "applied_date": job.applied_date,
            "last_email_date": job.last_email_date,
            "location": job.location,
            "salary_range": salary_display(job.salary_range),  # display only: $185k–$240k
            "source": job.source,
            "apply_url": "打开" if job.apply_url else None,
            "note": "笔记",
            "job_id": job.job_id,
        }
        for col, spec in enumerate(COLUMNS, start=1):
            value = values[spec.key]
            cell = _set(ws, row, col, value)
            cell.font = _font(MUTED_COLOR if spec.key == "job_id" else BODY_COLOR)
            cell.alignment = Alignment(horizontal=spec.align, vertical="center")
            cell.border = border
            if isinstance(value, date):
                cell.number_format = DATE_FORMAT
            if spec.key == "match_score" and value is not None:
                cell.number_format = "0"
            if value is not None and not isinstance(value, date):
                widths[col - 1] = max(widths[col - 1], _display_width(str(value)) + 2)
        url_cell = ws[f"{_COL['apply_url']}{row}"]
        if job.apply_url and job.apply_url.strip().lower().startswith(_LINK_SCHEMES):
            url_cell.hyperlink = _clean(job.apply_url.strip())
            url_cell.font = _font(LINK_COLOR, underline="single")
        elif job.apply_url:  # file:, javascript:, ms-*: … from an untrusted posting: no link
            url_cell.value = _clean(job.apply_url)
            url_cell.data_type = "s"
        note_cell = ws[f"{_COL['note']}{row}"]
        note_cell.hyperlink = _obsidian_url(vault, record.path)
        note_cell.font = _font(LINK_COLOR, underline="single")
        if job.next_deadline and job.next_deadline_label:
            ws[f"{_COL['next_deadline']}{row}"].comment = Comment(
                str(_clean(job.next_deadline_label)), "Landed Agent"
            )

    for col, spec in enumerate(COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(col)].width = min(
            max(widths[col - 1], spec.min_width), spec.max_width
        )

    last = max(len(records) + 1, 2)
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{last}"
    _add_conditional_formats(ws, last)


def _add_conditional_formats(ws: Worksheet, last: int) -> None:
    status_col, tier_col = _COL["status"], _COL["tier"]
    for key, token in ui.STATUS_TOKENS.items():
        if token.excel_fill:
            ws.conditional_formatting.add(
                f"{status_col}2:{status_col}{last}",
                CellIsRule(
                    operator="equal",
                    formula=[f'"{key}"'],
                    fill=_fill(token.excel_fill),
                    font=Font(color="FF" + token.excel_font, bold=True),
                ),
            )
    for key, token in ui.TIER_TOKENS.items():
        rule_kw: dict[str, object] = {"font": Font(color="FF" + token.excel_font, bold=key != "C")}
        if token.excel_fill:
            rule_kw["fill"] = _fill(token.excel_fill)
        ws.conditional_formatting.add(
            f"{tier_col}2:{tier_col}{last}",
            CellIsRule(operator="equal", formula=[f'"{key}"'], **rule_kw),
        )

    score = _COL["match_score"]
    ws.conditional_formatting.add(
        f"{score}2:{score}{last}",
        DataBarRule(
            start_type="num",
            start_value=0,
            end_type="num",
            end_value=100,
            color="FF" + BAR_COLOR,
            showValue=True,
        ),
    )

    s, f = status_col, _COL["next_deadline"]
    # Every job but Rejected / Ghosted: an Offer's reply deadline is as urgent as any other.
    live = f'${s}2<>"Rejected",${s}2<>"Ghosted",ISNUMBER(${f}2)'
    urgency = (
        (f"AND({live},${f}2<TODAY())", "error"),
        (f"AND({live},${f}2>=TODAY(),${f}2-TODAY()<=3)", "warning"),
        (f"AND({live},${f}2-TODAY()>3,${f}2-TODAY()<=7)", "info"),
    )
    for formula, level in urgency:
        token = ui.LEVEL_TOKENS[level]
        ws.conditional_formatting.add(
            f"{f}2:{f}{last}",
            FormulaRule(
                formula=[formula],
                stopIfTrue=True,
                fill=_fill(token.light_bg.removeprefix("#")),
                font=Font(color="FF" + token.excel_font, bold=level != "info"),
            ),
        )


def _add_funnel_chart(ws: Worksheet) -> None:
    chart = BarChart()
    chart.type = "bar"
    chart.title = "投递漏斗（累计到达）"
    chart.legend = None
    chart.gapWidth = 60
    chart.width, chart.height = 16, 8.5
    data = Reference(ws, min_col=3, min_row=4, max_row=4 + len(FUNNEL_STAGES))
    cats = Reference(ws, min_col=2, min_row=5, max_row=4 + len(FUNNEL_STAGES))
    chart.add_data(data, titles_from_data=True)
    chart.set_categories(cats)
    chart.x_axis.scaling.orientation = "maxMin"
    chart.y_axis.majorGridlines = None
    chart.x_axis.delete = False
    chart.y_axis.delete = False
    series = chart.series[0]
    series.graphicalProperties = GraphicalProperties(solidFill=FUNNEL_BAR)
    series.graphicalProperties.line.solidFill = FUNNEL_BAR
    offer_point = DataPoint(idx=len(FUNNEL_STAGES) - 1)
    offer_point.graphicalProperties = GraphicalProperties(solidFill=OFFER_BAR)
    series.dPt.append(offer_point)
    series.dLbls = DataLabelList()
    series.dLbls.showVal = True
    ws.add_chart(chart, "H4")


def _write_funnel_sheet(
    wb: Workbook, records: Sequence[JobRecord], generated_at: datetime
) -> dict[str, int]:
    ws = wb.create_sheet("漏斗统计")
    ws["A1"] = "投递漏斗"
    ws["A1"].font = _font(bold=True, size=14)
    ws["A2"] = (
        f"更新于 {generated_at:%Y-%m-%d %H:%M} · 数据来自 vault/02_Jobs（只读派生，请勿在此编辑）"
    )
    ws["A2"].font = _font(MUTED_COLOR)

    furthest = Counter(_furthest_stage(r) for r in records)
    reached = {
        stage: sum(n for s, n in furthest.items() if _RANK[s] >= _RANK[stage])
        for stage in FUNNEL_STAGES
    }
    headers = ("阶段", "中文", "累计到达", "占已发现", "上一阶段转化率")
    for col, text in enumerate(headers, start=1):
        cell = ws.cell(row=4, column=col, value=text)
        cell.font = _font("FFFFFF", bold=True)
        cell.fill = _fill(HEADER_FILL)
        cell.alignment = Alignment(horizontal="center", vertical="center")
    total = reached[JobStatus.DISCOVERED]
    previous: int | None = None
    for i, stage in enumerate(FUNNEL_STAGES):
        row = 5 + i
        count = reached[stage]
        ws.cell(row=row, column=1, value=stage.value).font = _font(bold=True)
        ws.cell(row=row, column=2, value=ui.STATUS_TOKENS[stage.value].label_zh).font = _font()
        ws.cell(row=row, column=3, value=count).font = _font()
        share = ws.cell(row=row, column=4, value=(count / total) if total else 0)
        share.number_format = "0.0%"
        share.font = _font()
        conv = ws.cell(row=row, column=5, value=(count / previous) if previous else None)
        conv.number_format = "0.0%"
        conv.font = _font()
        previous = count
    exits_row = 5 + len(FUNNEL_STAGES) + 1
    status_counts = Counter(str(r.job.status) for r in records)
    for offset, status in enumerate((JobStatus.REJECTED, JobStatus.GHOSTED)):
        row = exits_row + offset
        ws.cell(row=row, column=1, value=status.value).font = _font(bold=True)
        ws.cell(row=row, column=2, value=ui.STATUS_TOKENS[status.value].label_zh).font = _font()
        ws.cell(row=row, column=3, value=status_counts.get(status.value, 0)).font = _font()
    for letter, width in zip("ABCDE", (14, 12, 12, 12, 16), strict=True):
        ws.column_dimensions[letter].width = width

    _add_funnel_chart(ws)
    return {stage.value: reached[stage] for stage in FUNNEL_STAGES}


def _check_out_path(target: Path, vault: VaultPaths) -> Path:
    """Only ``.xlsx`` files, and inside the vault only under ``99_Attachments/Exports/``.

    The tracker is a derivative: an export must never overwrite a note or other vault data.
    """
    target = target.expanduser()
    if target.suffix.lower() != ".xlsx":
        raise VaultError(
            f"导出文件必须以 .xlsx 结尾：{target.name}",
            why="Excel 导出只写 .xlsx 文件，避免误覆盖笔记或其他文件。",
            fix="换一个以 .xlsx 结尾的路径，或去掉 --out 使用默认位置。",
        )
    resolved = target.resolve()
    root, exports = vault.root.resolve(), vault.exports.resolve()
    if resolved.is_relative_to(root) and not resolved.is_relative_to(exports):
        raise VaultError(
            "不能把 Excel 导出到 vault 的这个位置",
            why="vault 里只有 99_Attachments/Exports/ 用来存放导出文件，其他目录是你的笔记。",
            fix="去掉 --out（默认 99_Attachments/Exports/tracker.xlsx），或选 vault 之外的路径。",
        )
    return target


def export_tracker(
    vault: VaultPaths, *, out: Path | None = None, today: date | None = None
) -> ExportResult:
    """Scan the vault's job notes and write the styled tracker workbook atomically.

    Args:
        vault: Vault paths (``settings.paths``).
        out: Output path; defaults to ``vault.tracker_xlsx``.
        today: Only used for the "updated at" stamp in tests; highlighting uses ``TODAY()``.

    Returns:
        :class:`ExportResult` with the path, row count and counts per status.
    """
    if not vault.jobs.is_dir():
        raise VaultError(
            f"没有找到岗位目录 {vault.jobs}",
            why="导出 Excel 需要读取 vault/02_Jobs/ 下的岗位笔记。",
            fix="先运行 `bash scripts/setup.sh` 初始化 vault，或在 .env 中检查 LANDED_VAULT_PATH。",
        )
    target = _check_out_path(out or vault.tracker_xlsx, vault)
    valid, skipped = scan_jobs(vault)
    records = sorted(valid, key=_sort_key)
    now = datetime.now(get_settings().tz).replace(microsecond=0, tzinfo=None)
    generated_at = datetime.combine(today, now.time()) if today else now

    wb = Workbook()
    ws = wb.active
    if not isinstance(ws, Worksheet):  # a new Workbook always has one worksheet
        ws = wb.create_sheet()
    _write_jobs_sheet(ws, records, vault)
    funnel = _write_funnel_sheet(wb, records, generated_at)
    wb.properties.creator = "Landed Agent"
    wb.properties.title = "Landed Agent tracker (read-only export)"

    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tracker-", suffix=".xlsx", dir=target.parent)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        wb.save(tmp)
        # Windows: Excel locks the tracker it shows; retried, then a clear "close Excel" error.
        replace_file(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)

    by_status = {s.value: 0 for s in JobStatus}
    by_status.update(Counter(str(r.job.status) for r in records))
    return ExportResult(
        path=target,
        rows=len(records),
        by_status=by_status,
        generated_at=generated_at,
        funnel=funnel,
        skipped=skipped,
    )


# ── CLI: landed export … ────────────────────────────────────────────────────────────────────
export_app = typer.Typer(help="导出只读派生报表。Export read-only reports.", no_args_is_help=True)


@export_app.command("excel", help="从 vault 导出 tracker.xlsx（只读派生）。Export the tracker.")
def excel_command(
    ctx: typer.Context,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="输出路径，默认 vault 的 99_Attachments/Exports/。Output."),
    ] = None,
) -> None:
    """Export every job note to the styled Excel tracker."""
    app_ctx = ui.app_context(ctx)
    result = export_tracker(get_settings().paths, out=out)
    data = {
        "path": str(result.path),
        "rows": result.rows,
        "by_status": result.by_status,
        "funnel": result.funnel,
        "generated_at": result.generated_at,
        "skipped": [p.name for p in result.skipped],
    }

    def human() -> None:
        active = {k: v for k, v in result.by_status.items() if v}
        summary = " · ".join(f"{ui.STATUS_TOKENS[k].label_zh} {v}" for k, v in active.items())
        ui.print_success(
            f"已导出 {result.rows} 个岗位（{summary or '暂无岗位'}）", where=str(result.path)
        )
        if result.skipped:
            ui.print_warning(
                f"有 {len(result.skipped)} 个岗位笔记格式不对，没有导出："
                + "、".join(p.name for p in result.skipped[:5]),
                fix="运行 `landed vault validate` 查看具体问题。",
            )

    ui.emit(data, json_mode=app_ctx.json, human=human)
