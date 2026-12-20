"""``landed resume …`` — fact bank, fact audit, PDF build, ATS report, preview (INTERFACES §4).

Registered in ``cli.py`` with ``app.add_typer(cli_resume.app, name="resume")``.

Iron rule 1 lives in :func:`resume_engine.render_pdf`: the fact audit runs first and no PDF is
written unless it passes. ``build --job`` then wires the result into the vault: the PDF goes to
``99_Attachments/Resumes/``, the job note gets ``resume_pdf`` and an ATS block in 匹配度诊断, a
Discovered job moves to Tailored, and the Excel tracker is re-exported.
"""

from __future__ import annotations

import json
import logging
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

import typer
from pydantic import ValidationError
from rich.padding import Padding
from rich.text import Text

from landed_agent import resume_engine, ui, vault_io
from landed_agent.ats import AtsReport, ats_report, extract_keywords
from landed_agent.config import VaultPaths, get_settings
from landed_agent.config import today as config_today
from landed_agent.dedup_store import DedupStore
from landed_agent.errors import (
    ConfirmationRequired,
    FactAuditError,
    LandedError,
    ResumeRenderError,
    SchemaValidationError,
    VaultError,
)
from landed_agent.fact_audit import AuditReport, audit
from landed_agent.fact_bank import FactBank, load_master_resume, save_fact_bank
from landed_agent.protected_paths import check_not_protected, is_inside
from landed_agent.resume_models import TailoredResume
from landed_agent.schemas import JobRecord, JobStatus, wikilink_target

__all__ = ["ATS_END", "ATS_START", "app", "load_tailored", "upsert_ats_block"]

logger = logging.getLogger(__name__)

ATS_START = "<!-- landed:ats:start -->"
ATS_END = "<!-- landed:ats:end -->"
_NEXT = "下一步  "
TEMPLATE_INFO = {
    "modern_clean": "现代简洁：单栏、品牌蓝小标题、留白充足，适合大多数岗位（默认）",
    "compact_pro": "紧凑专业：信息密度更高、页边距更小，适合经历较多的候选人",
}
REPO_ASSETS = Path(__file__).resolve().parents[2] / "docs" / "assets"
#: Statuses whose résumé is still a draft; later ones were (or may have been) submitted.
_DRAFT_STATUSES = frozenset({JobStatus.DISCOVERED, JobStatus.TAILORED})


class RendererChoice(StrEnum):
    """``--renderer`` values (``auto`` = WeasyPrint when pango is installed, else Chromium)."""

    AUTO = "auto"
    WEASYPRINT = "weasyprint"
    CHROMIUM = "chromium"


_DRAFT = "<草稿.json>"
_DRAFT_HELP = "定制简历草稿 JSON。Tailored résumé JSON."

app = typer.Typer(
    help="简历：事实库、事实审计、生成一页 PDF、ATS 报告。Résumé tools.",
    no_args_is_help=True,
)


# ── helpers ─────────────────────────────────────────────────────────────────────────────────


def _rel(path: Path, vault: VaultPaths) -> str:
    try:
        return (Path(vault.root.name) / path.resolve().relative_to(vault.root.resolve())).as_posix()
    except ValueError:
        return str(path)


def _check_output(path: Path, suffix: str, vault: VaultPaths) -> Path:
    """Refuse ``--out`` paths that could clobber notes, the user's profile or workflow state.

    The file must carry the command's own suffix (so no ``.md`` note can be overwritten) and may
    not resolve into ``01_Profile_Base/`` — the Master Résumé is the user's record of facts
    (iron rule 1) and nothing generated belongs next to it — nor into ``.landed/apply/``,
    ``.landed/intel/`` or ``99_Attachments/Receipts/`` (exit 2, ``path_not_allowed``): ``resume``
    is pre-approved for the agent, and a file written there could replace an application's saved
    state, its screenshot or its receipt.
    """
    if path.suffix.lower() != suffix:
        raise LandedError(
            f"输出文件必须以 {suffix} 结尾：{path.name}",
            why="这样生成的文件不会覆盖 vault 里的笔记或其他资料。",
            fix=f"换一个以 {suffix} 结尾的文件名，或去掉 --out 用默认位置。",
            code="invalid_output_path",
            title="输出路径不可用",
        )
    if is_inside(path, vault.master_resume.parent):
        raise VaultError(
            "不能把生成的文件写进 01_Profile_Base/",
            why="母版简历和个人资料只能由你本人编辑，生成的文件不能放在那里或覆盖它们。",
            fix="去掉 --out 用默认位置，或换到 vault/.landed/ 或 vault 之外的目录。",
        )
    return check_not_protected(path, vault)


def _next_step(text: str) -> None:
    ui.get_console().print(Padding(Text.assemble((_NEXT, "ld.muted"), text), (0, 0, 0, 2)))


def _load_bank(vault: VaultPaths) -> FactBank:
    if not vault.master_resume.is_file():
        raise VaultError(
            "没有找到母版简历 Master_Resume.md",
            why=f"简历的每一行都必须来自 {vault.master_resume.name} 里的事实。",
            fix="运行 `bash scripts/setup.sh` 生成示例，"
            "再按 01_Profile_Base/Master_Resume.example.md 的格式填写你的经历。",
        )
    return load_master_resume(vault.master_resume)


def load_tailored(path: Path) -> TailoredResume:
    """Read and validate a tailored-résumé JSON file."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise LandedError(
            f"找不到定制简历文件 {path}",
            why="build / audit 需要 /tailor 生成的定制简历 JSON。",
            fix="先在 Claude Code 中运行 `/tailor <job_id>`，"
            "它会写入 vault/.landed/tailored/<job_id>.json。",
            code="file_not_found",
            title="找不到文件",
        ) from exc
    except json.JSONDecodeError as exc:
        raise SchemaValidationError(
            f"定制简历不是合法的 JSON：{path.name}",
            why=f"第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}",
            fix="修好 JSON 后重试，或重新运行 `/tailor`。",
        ) from exc
    try:
        return TailoredResume.model_validate(raw)
    except ValidationError as exc:
        errors = [
            {"loc": ".".join(str(p) for p in e["loc"]), "msg": e["msg"]} for e in exc.errors()
        ]
        raise SchemaValidationError(
            f"定制简历的结构不对：{path.name}",
            why=f"共 {len(errors)} 处字段错误，例如 {errors[0]['loc']}：{errors[0]['msg']}",
            fix="对照 docs/dev/INTERFACES.md §4 的 TailoredResume 结构修改，或重新运行 `/tailor`。",
            details={"errors": errors},
        ) from exc


def _audit_error(report: AuditReport) -> FactAuditError:
    return FactAuditError(
        f"事实审计未通过：{len(report.violations)} 处内容无法追溯到母版简历",
        why="简历零编造：每条内容都必须能在 Master_Resume.md 的事实中找到依据。",
        fix="按表格逐条改写或删除，再运行 `landed resume audit`；不会生成 PDF。",
        details={"violations": [v.model_dump() for v in report.violations]},
    )


def _master_text(bank: FactBank) -> str:
    parts: list[str] = [f.text for f in bank.facts.values()]
    parts += [f"{e.title} {e.org}" for e in bank.entries.values()]
    return "\n".join(parts)


def _jd_text(record: JobRecord) -> str:
    """The archived JD without the ``> `` quote prefixes vault_io adds to every line."""
    note = vault_io.read_note(record.path)
    body = vault_io.get_section(note.content, vault_io.SECTION_JD) or ""
    return "\n".join(line.removeprefix(">").removeprefix(" ") for line in body.splitlines())


def upsert_ats_block(section_body: str, block: str) -> str:
    """Insert or replace the ``landed:ats`` block inside the 匹配度诊断 section body."""
    wrapped = f"{ATS_START}\n{block.strip()}\n{ATS_END}"
    start = section_body.find(ATS_START)
    end = section_body.find(ATS_END)
    if start >= 0 and end > start:
        return section_body[:start] + wrapped + section_body[end + len(ATS_END) :]
    body = section_body.rstrip()
    return (body + "\n\n" if body else "") + wrapped + "\n"


def _write_ats(record: JobRecord, report: AtsReport) -> None:
    note = vault_io.read_note(record.path)
    current = vault_io.get_section(note.content, vault_io.SECTION_DIAGNOSIS) or ""
    block = "### ATS 关键词覆盖（简历定制前 → 后）\n\n" + report.to_markdown()
    updated = upsert_ats_block(current, block)
    if updated != current:
        vault_io.replace_section(record.path, vault_io.SECTION_DIAGNOSIS, updated)


def _keywords(record: JobRecord, tailored: TailoredResume | None, extra: list[str]) -> list[str]:
    company = wikilink_target(record.job.company) if record.job.company else ""
    targets = list(tailored.target_keywords) if tailored else []
    return extract_keywords(_jd_text(record), extra=[*targets, *extra], exclude=[company])


def _split_csv(value: str | None) -> list[str]:
    return [k.strip() for k in (value or "").split(",") if k.strip()]


def _violation_table(report: AuditReport) -> None:
    table = ui.make_table("无法追溯的内容")
    table.add_column("位置", style="ld.muted", no_wrap=True)
    table.add_column("问题", no_wrap=True)
    table.add_column("说明")
    for v in report.violations:
        table.add_row(Text(v.location), Text(v.kind), Text(v.detail))
    ui.get_console().print(Padding(table, (0, 0, 0, 2)))


def _ats_table(report: AtsReport) -> None:
    table = ui.make_table(
        f"ATS 关键词覆盖  {report.coverage_before:.0%} → {report.coverage_after:.0%}"
    )
    table.add_column("关键词")
    table.add_column("定制前", justify="center")
    table.add_column("定制后", justify="center")
    for row in report.rows:
        table.add_row(Text(row.keyword), ui.exists_mark(row.before), ui.exists_mark(row.after))
    ui.get_console().print(Padding(table, (0, 0, 0, 2)))


# ── facts ───────────────────────────────────────────────────────────────────────────────────


@app.command("facts", help="解析母版简历，列出事实 ID（可导出 JSON）。Parse the Master Résumé.")
def facts_command(
    ctx: typer.Context,
    out: Annotated[
        Path | None, typer.Option("--out", help="把事实库写成 JSON。Write the fact bank.")
    ] = None,
) -> None:
    """Parse ``Master_Resume.md`` into the fact bank used by /tailor and the fact audit."""
    flags = ui.app_context(ctx)
    vault = get_settings().paths
    bank = _load_bank(vault)
    if out is not None:
        save_fact_bank(bank, _check_output(out, ".json", vault))
    by_kind: dict[str, int] = {}
    for fact in bank.facts.values():
        by_kind[fact.kind] = by_kind.get(fact.kind, 0) + 1
    data: dict[str, Any] = {
        "source": _rel(vault.master_resume, vault),
        "source_sha256": bank.source_sha256,
        "entries": len(bank.entries),
        "facts": len(bank.facts),
        "by_kind": by_kind,
        "warnings": bank.warnings,
        "out": str(out) if out else None,
        "bank": bank.model_dump(mode="json") if flags.json and out is None else None,
    }

    def human() -> None:
        ui.print_success(
            f"母版简历解析完成：{len(bank.entries)} 段经历，{len(bank.facts)} 条事实",
            where=str(out) if out else None,
        )
        table = ui.make_table()
        table.add_column("事实 ID", style="ld.muted", no_wrap=True)
        table.add_column("类型", no_wrap=True)
        table.add_column("内容")
        for fid, fact in bank.facts.items():
            table.add_row(Text(fid), Text(fact.kind), Text(fact.text))
        ui.get_console().print(Padding(table, (0, 0, 0, 2)))
        for warning in bank.warnings:
            ui.print_warning(warning)

    ui.emit(data, json_mode=flags.json, human=human)


# ── audit ───────────────────────────────────────────────────────────────────────────────────


@app.command("audit", help="事实审计：每一行都要能追溯到母版简历。Run the fact audit.")
def audit_command(
    ctx: typer.Context,
    tailored_path: Annotated[Path, typer.Argument(metavar=_DRAFT, help=_DRAFT_HELP)],
) -> None:
    """Exit 0 when every line traces back to the Master Résumé; exit 4 with the table otherwise."""
    flags = ui.app_context(ctx)
    bank = _load_bank(get_settings().paths)
    tailored = load_tailored(tailored_path)
    report = audit(tailored, bank)
    if not report.passed:
        if not flags.json:
            _violation_table(report)
        raise _audit_error(report)
    data = {
        "passed": True,
        "job_id": tailored.job_id,
        "checked_bullets": report.checked_bullets,
        "warnings": report.warnings,
    }

    def human() -> None:
        ui.print_success(f"事实审计通过：{report.checked_bullets} 条内容都能追溯到母版简历")
        for warning in report.warnings:
            ui.print_warning(warning)

    ui.emit(data, json_mode=flags.json, human=human)


# ── build ───────────────────────────────────────────────────────────────────────────────────


def _store_tailored(tailored: TailoredResume, vault: VaultPaths) -> Path:
    """Keep the fitted draft that matches the PDF as ``<job_id>.final.json``.

    The drafter's own ``<job_id>.json`` is never overwritten: fitting may drop bullets, and a
    re-run (other template, edited wording) must start from the full draft again.
    """
    target = vault.state_dir / "tailored" / f"{tailored.job_id}.final.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    vault_io.atomic_write_text(target, tailored.model_dump_json(indent=2) + "\n")
    return target


def _attach_to_job(
    record: JobRecord, pdf: Path, report: AtsReport, vault: VaultPaths
) -> tuple[JobRecord, list[str]]:
    """Write resume_pdf + ATS block, move Discovered → Tailored, re-export Excel."""
    settings = get_settings()
    warnings: list[str] = []
    link = "[[" + pdf.resolve().relative_to(vault.root.resolve()).as_posix() + "]]"
    record = vault_io.update_job(vault, str(record.path), resume_pdf=link)
    _write_ats(record, report)
    if record.job.status == JobStatus.DISCOVERED:
        with DedupStore(settings.db_path) as store:
            record = vault_io.set_status(
                vault,
                str(record.path),
                JobStatus.TAILORED,
                note="已生成定制简历",
                source="resume",
                history=store,
            )
    try:
        from landed_agent.excel_exporter import export_tracker  # noqa: PLC0415 - optional step

        export_tracker(vault)
    except LandedError as err:
        warnings.append(f"Excel 没有更新：{err.what}")
    except OSError as err:  # e.g. tracker.xlsx open in Excel; PDF and note are already written
        warnings.append(
            f"Excel 没有更新（{type(err).__name__}）："
            "关闭 tracker.xlsx 后运行 `landed export excel`"
        )
    return record, warnings


def _inside_vault(path: Path, vault: VaultPaths) -> bool:
    return path.resolve().is_relative_to(vault.root.resolve())


def _check_job_target(record: JobRecord, out: Path, vault: VaultPaths, *, replace: bool) -> Path:
    """Where the job's PDF may go: ``99_Attachments/Resumes/``, never over a submitted résumé."""
    resumes = vault.resumes.resolve()
    if not _inside_vault(resumes, vault) or not out.resolve().is_relative_to(resumes):
        raise VaultError(
            "带 --job 时 PDF 必须保存在 99_Attachments/Resumes/ 里",
            why=f"{out} 不在简历文件夹里（或经过了指向 vault 外部的符号链接）。",
            fix="去掉 --out（默认存到 99_Attachments/Resumes/），或换成该文件夹里的文件名。",
        )
    if record.job.status in _DRAFT_STATUSES:
        return out
    if not replace:
        raise ConfirmationRequired(
            f"这个岗位已经是「{record.job.status.value}」状态，简历可能已经投出",
            why="重新生成会把笔记里的 resume_pdf 换成新文件，之后就看不出当时投的是哪一版。",
            fix="确认要换成新简历时加 --replace（旧 PDF 会保留，新文件另存一份）。",
            details={"status": record.job.status.value, "resume_pdf": record.job.resume_pdf},
        )
    candidate, n = out, 2
    while candidate.exists():
        candidate = out.with_name(f"{out.stem}_v{n}{out.suffix}")
        n += 1
    return candidate


def _build_target(
    out: Path | None,
    tailored_path: Path,
    record: JobRecord | None,
    vault: VaultPaths,
    *,
    replace: bool,
) -> Path:
    """The PDF path: ``--out`` or the default, checked before anything is rendered."""
    if out is None:
        if record is not None:
            name = resume_engine.default_pdf_name(
                config_today(get_settings()), wikilink_target(record.job.company), record.job.role
            )
            out = vault.resumes / name
        else:
            out = tailored_path.with_suffix(".pdf")
    out = _check_output(out, ".pdf", vault)
    if record is not None:
        out = _check_job_target(record, out, vault, replace=replace)
    return out


def _render_warnings(
    result: resume_engine.RenderResult, layer: resume_engine.TextLayerReport
) -> list[str]:
    warnings: list[str] = []
    if not result.check.fits:
        warnings.append(
            f"PDF 有 {result.check.pages} 页（溢出约 {result.check.overflow_lines} 行）："
            "请在定制简历里把次要要点的 priority 设为 3，或删掉一段较早的经历。"
        )
    if not layer.ok:
        problems = []
        if layer.missing:
            problems.append("缺少小标题 " + "、".join(layer.missing))
        if not layer.order_ok:
            problems.append("小标题顺序不对")
        warnings.append("ATS 文本层检查未通过：" + "；".join(problems or ["没有可提取的文字"]))
    return warnings


@app.command("build", help="审计通过后生成一页 PDF；--job 时写回岗位笔记。Build the PDF.")
def build_command(  # noqa: PLR0917 - Typer maps parameters to CLI options
    ctx: typer.Context,
    tailored_path: Annotated[Path, typer.Argument(metavar=_DRAFT, help=_DRAFT_HELP)],
    template: Annotated[
        str | None,
        typer.Option(
            "--template",
            metavar="<模板>",
            help="简历模板，见 `landed resume templates`。Template.",
        ),
    ] = None,
    renderer: Annotated[
        RendererChoice | None,
        typer.Option("--renderer", metavar="<渲染器>", help="PDF 渲染器。PDF renderer."),
    ] = None,
    fit: Annotated[
        bool,
        typer.Option("--fit/--no-fit", help="超出一页时收紧版式、删低优先级要点。Fit to 1 page."),
    ] = True,
    job: Annotated[
        str | None,
        typer.Option("--job", help="PDF 存入这个岗位并更新笔记。Job to attach to."),
    ] = None,
    out: Annotated[Path | None, typer.Option("--out", help="PDF 输出路径。Output path.")] = None,
    replace: Annotated[
        bool,
        typer.Option(
            "--replace", help="已投递的岗位也换成新简历（旧 PDF 保留）。Replace a sent résumé."
        ),
    ] = False,
) -> None:
    """Audit → render → page/text-layer check; with ``--job`` also update the vault."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    vault = settings.paths
    bank = _load_bank(vault)
    tailored = load_tailored(tailored_path)
    record = vault_io.find_job(vault, job) if job else None
    if record is not None and record.job.job_id != tailored.job_id:
        raise LandedError(
            "定制简历和岗位对不上",
            why=f"简历 JSON 的 job_id 是 {tailored.job_id}，--job 指向 {record.job.job_id}。",
            fix="检查 --job 参数，或为这个岗位重新运行 `/tailor`。",
            code="job_mismatch",
            title="岗位不匹配",
        )
    report = audit(tailored, bank)
    if not report.passed:
        if not flags.json:
            _violation_table(report)
        raise _audit_error(report)

    out = _build_target(out, tailored_path, record, vault, replace=replace)
    engine_renderer = renderer.value if renderer else settings.resume_renderer
    actions: list[str] = []
    if fit:
        fitted = resume_engine.fit_to_one_page(
            tailored, out, bank=bank, template=template, renderer=engine_renderer
        )
        result, actions, final = fitted.render, fitted.actions, fitted.tailored
    else:
        result = resume_engine.render_pdf(
            tailored, out, bank=bank, template=template, renderer=engine_renderer
        )
        final = tailored
    layer = resume_engine.verify_text_layer(
        result.pdf_path, expected_sections=resume_engine.expected_sections(final)
    )
    warnings = _render_warnings(result, layer)

    ats: AtsReport | None = None
    if record is not None:
        stored = _store_tailored(final, vault)
        logger.debug("Tailored résumé stored at %s", stored)
        ats = ats_report(
            _keywords(record, final, []),
            _master_text(bank),
            resume_engine.extract_text(result.pdf_path),
        )
        record, more = _attach_to_job(record, result.pdf_path, ats, vault)
        warnings += more

    data: dict[str, Any] = {
        "pdf": str(result.pdf_path),
        "renderer": result.renderer,
        "template": result.template,
        "density": result.density,
        "pages": result.check.pages,
        "fits": result.check.fits,
        "fit_actions": actions,
        "text_layer": layer.model_dump(),
        "audit": {"passed": True, "checked_bullets": report.checked_bullets},
        "job_id": record.job.job_id if record else None,
        "status": record.job.status.value if record else None,
        "ats": ats.model_dump() if ats else None,
        "warnings": warnings,
    }

    def human() -> None:
        console = ui.get_console()
        ui.print_success(
            f"简历已生成：{result.check.pages} 页 · 模板 {result.template} · "
            f"{result.renderer} · 事实审计通过（{report.checked_bullets} 条）",
            where=_rel(result.pdf_path, vault),
        )
        for action in actions:
            console.print(Padding(Text.assemble(("调整  ", "ld.muted"), action), (0, 0, 0, 2)))
        if ats is not None and record is not None:
            _ats_table(ats)
            console.print(
                Padding(
                    Text.assemble(("岗位  ", "ld.muted"), ui.status_text(record.job.status.value)),
                    (0, 0, 0, 2),
                )
            )
        for warning in warnings:
            ui.print_warning(warning)
        _next_step(f"`landed resume preview {_rel(result.pdf_path, vault)}` 生成预览图")

    ui.emit(data, json_mode=flags.json, human=human)


# ── ats ─────────────────────────────────────────────────────────────────────────────────────


def _resume_pdf_path(record: JobRecord, vault: VaultPaths) -> Path:
    link = record.job.resume_pdf
    if not link:
        raise ResumeRenderError(
            "这个岗位还没有定制简历 PDF",
            why="ATS 报告需要对比母版简历和定制后的 PDF。",
            fix=f"先运行 `/tailor {record.job.job_id}`，或用 --pdf 指定一个 PDF。",
        )
    target = link.strip().removeprefix("[[").removesuffix("]]").split("|", 1)[0].strip()
    path = (vault.root / target).resolve()
    if not path.is_relative_to(vault.root.resolve()):
        raise VaultError(
            "resume_pdf 指向了 vault 之外的位置",
            why=f"笔记里写的是 {link}。",
            fix="把 resume_pdf 改成 99_Attachments/Resumes/ 下的文件，或用 --pdf 指定。",
        )
    return path


@app.command("ats", help="ATS 关键词覆盖：母版 → 定制简历。ATS keyword report.")
def ats_command(
    ctx: typer.Context,
    job: Annotated[str, typer.Option("--job", help="要检查的岗位。Job ID.")],
    pdf: Annotated[
        Path | None,
        typer.Option(
            "--pdf", metavar="<PDF>", help="PDF 文件，默认是笔记里的 resume_pdf。Résumé PDF."
        ),
    ] = None,
    keywords: Annotated[
        str | None, typer.Option("--keywords", help="额外关键词，逗号分隔。Extra keywords.")
    ] = None,
    write: Annotated[
        bool,
        typer.Option("--write/--no-write", help="写进笔记的「匹配度诊断」。Write to the note."),
    ] = False,
) -> None:
    """Compare JD keyword coverage before (Master Résumé) and after (tailored PDF)."""
    flags = ui.app_context(ctx)
    vault = get_settings().paths
    bank = _load_bank(vault)
    record = vault_io.find_job(vault, job)
    target = pdf or _resume_pdf_path(record, vault)
    if not target.is_file():
        raise ResumeRenderError(
            f"找不到简历 PDF：{target.name}",
            why="笔记里的 resume_pdf 指向的文件不存在。",
            fix=f"重新运行 `landed resume build <json> --job {record.job.job_id}`。",
        )
    report = ats_report(
        _keywords(record, None, _split_csv(keywords)),
        _master_text(bank),
        resume_engine.extract_text(target),
    )
    if write:
        _write_ats(record, report)
    data = {
        "job_id": record.job.job_id,
        "pdf": str(target),
        "written": write,
        **report.model_dump(),
    }

    def human() -> None:
        if not report.keywords:
            ui.print_warning(
                "没有从 JD 里识别出技术关键词。",
                fix="确认笔记的「原始 JD 归档」里有职位描述，或用 --keywords 指定。",
            )
            return
        _ats_table(report)
        if report.missing:
            ui.print_info(
                "仍未覆盖："
                + "、".join(report.missing)
                + "（只有母版简历里真实存在的经历才能补上，不要编造）"
            )

    ui.emit(data, json_mode=flags.json, human=human)


# ── preview / templates ────────────────────────────────────────────────────────────────────


@app.command("preview", help="把 PDF 第一页渲染成 PNG 预览。Render a PNG preview.")
def preview_command(
    ctx: typer.Context,
    pdf: Annotated[Path, typer.Argument(metavar="<PDF>", help="要预览的 PDF。PDF file.")],
    out: Annotated[Path | None, typer.Option("--out", help="PNG 输出路径。Output.")] = None,
    page: Annotated[int, typer.Option("--page", min=1, help="页码，从 1 开始。Page.")] = 1,
) -> None:
    """Render one page of a PDF to PNG (pypdfium2)."""
    flags = ui.app_context(ctx)
    if not pdf.is_file():
        raise ResumeRenderError(
            f"找不到 PDF：{pdf}",
            why="preview 需要一个已生成的 PDF。",
            fix="先运行 `landed resume build …`。",
        )
    target = _check_output(out or pdf.with_suffix(".png"), ".png", get_settings().paths)
    resume_engine.preview_png(pdf, target, page=page - 1)
    check = resume_engine.check_pages(pdf)
    data = {"png": str(target), "pdf": str(pdf), "page": page, "pages": check.pages}

    def human() -> None:
        ui.print_success(f"预览图已生成（第 {page} / {check.pages} 页）", where=str(target))

    ui.emit(data, json_mode=flags.json, human=human)


@app.command("templates", help="列出可用的简历模板和示例图。List résumé templates.")
def templates_command(ctx: typer.Context) -> None:
    """List bundled templates, the available renderers and the sample previews."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    renderers = resume_engine.available_renderers()
    rows = []
    for name in resume_engine.TEMPLATES:
        sample = REPO_ASSETS / f"resume_{name}.png"
        rows.append(
            {
                "name": name,
                "description": TEMPLATE_INFO.get(name, ""),
                "default": name == settings.resume_template,
                "sample": str(sample) if sample.is_file() else None,
            }
        )
    data = {"templates": rows, "renderers": renderers}

    def human() -> None:
        table = ui.make_table("简历模板")
        table.add_column("模板", no_wrap=True)
        table.add_column("说明")
        table.add_column("示例图", style="ld.path")
        for row in rows:
            label = Text(str(row["name"]), style="ld.title" if row["default"] else "")
            if row["default"]:
                label.append("（默认）", style="ld.muted")
            table.add_row(label, Text(str(row["description"])), Text(str(row["sample"] or "—")))
        ui.get_console().print(Padding(table, (0, 0, 0, 2)))
        if renderers:
            ui.print_info("可用渲染器：" + "、".join(renderers))
        else:
            ui.print_warning(
                "没有可用的 PDF 渲染器。", fix="运行 `uv run playwright install chromium`。"
            )

    ui.emit(data, json_mode=flags.json, human=human)
