"""``landed resume …`` — fact bank, fact audit, PDF build, ATS report, preview (INTERFACES §4).

Registered in ``cli.py`` with ``app.add_typer(cli_resume.app, name="resume")``.

Iron rule 1 lives in :func:`resume_engine.render_pdf`: the fact audit runs first and no PDF is
written unless it passes. ``build --job`` then wires the result into the vault: the PDF goes to
``99_Attachments/Resumes/``, the job note gets ``resume_pdf`` and an ATS block in 匹配度诊断, a
Discovered job moves to Tailored, and the Kanban board and the Excel tracker are regenerated
(:func:`landed_agent.views.refresh_views`). ``facts`` and ``build`` warn while
``Master_Resume.md`` is still the example (:func:`landed_agent.doctor.example_resume_warning`).
"""

from __future__ import annotations

import json
import logging
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer
from pydantic import ValidationError
from rich.cells import cell_len
from rich.padding import Padding
from rich.text import Text

from landed_agent import doctor, resume_engine, ui, vault_io, views
from landed_agent.ats import AtsReport, ats_report, extract_keywords
from landed_agent.config import VaultPaths, get_settings
from landed_agent.dedup_store import DedupStore
from landed_agent.errors import (
    ConfirmationRequired,
    FactAuditError,
    LandedError,
    ResumeRenderError,
    SchemaValidationError,
    VaultError,
)
from landed_agent.fact_audit import KIND_LABELS, AuditReport, audit
from landed_agent.fact_bank import FactBank, load_master_resume, save_fact_bank
from landed_agent.protected_paths import OutputPathError, check_not_protected, is_inside
from landed_agent.resume_models import TailoredResume
from landed_agent.schemas import JobRecord, JobStatus, wikilink_target

__all__ = ["ATS_END", "ATS_START", "app", "load_tailored", "upsert_ats_block"]

logger = logging.getLogger(__name__)

ATS_START = "<!-- landed:ats:start -->"
ATS_END = "<!-- landed:ats:end -->"
TEMPLATE_INFO = {
    "modern_clean": "现代简洁：单栏、品牌蓝小标题、留白充足，适合大多数岗位",
    "compact_pro": "紧凑专业：信息密度更高、页边距更小，适合经历较多的候选人",
}
REPO_ROOT = Path(__file__).resolve().parents[2]
REPO_ASSETS = REPO_ROOT / "docs" / "assets"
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


_FACTS_FILES = "vault/.landed/facts*.json"


def _output_folders(vault: VaultPaths, *, facts: bool) -> list[tuple[Path, str]]:
    """``(folder, shown)`` where a ``--out`` of this command may go.

    The fact bank (JSON) only goes into ``.landed/resume/`` (or ``.landed/facts*.json``, see
    :func:`_is_facts_file`), never over other ``.landed/`` state such as ``tailored/<id>.json``;
    PDFs and PNGs into ``99_Attachments/Resumes/`` or ``.landed/``.
    """
    if facts:
        return [(vault.state_dir / "resume", "vault/.landed/resume/")]
    return [(vault.resumes, "vault/99_Attachments/Resumes/"), (vault.state_dir, "vault/.landed/")]


def _is_facts_file(path: Path, vault: VaultPaths) -> bool:
    """``vault/.landed/facts*.json`` (``/tailor`` writes ``facts.json``; CLAUDE.md, §6.3)."""
    state = vault.state_dir.resolve()
    try:
        parent = path.resolve().parent
    except (OSError, RuntimeError):  # a symlink loop: check_not_protected reports it
        return False
    return parent == state and path.name.lower().startswith("facts")


def _check_output(
    path: Path, suffix: str, vault: VaultPaths, *, facts: bool = False, explicit: bool = True
) -> Path:
    """Refuse output paths that could clobber notes, the user's profile, workflow state or any
    file outside the vault.

    The file must carry the command's own suffix (so no ``.md`` note can be overwritten) and may
    not resolve into ``01_Profile_Base/`` — the Master Résumé is the user's record of facts
    (iron rule 1) and nothing generated belongs next to it — nor into ``.landed/apply/``,
    ``.landed/intel/`` or ``99_Attachments/Receipts/`` (exit 2, ``path_not_allowed``). It must
    also lie in one of :func:`_output_folders` (with ``facts``: ``.landed/resume/`` or
    ``.landed/facts*.json``), really inside the vault (exit 2 otherwise): ``resume`` is
    pre-approved for the agent, and a free ``--out`` could replace ``~/.claude/settings.json``,
    another job's draft or any other file. ``explicit`` is False for a default path (next to
    the input file): the fix then asks for an ``--out``.
    """
    folders = _output_folders(vault, facts=facts)
    allowed = [name for _, name in folders] + ([_FACTS_FILES] if facts else [])
    shown = " 或 ".join(allowed)
    # typed from the current folder (relative when the vault is below it, else absolute)
    example = vault_io.code_span(
        f"--out {vault_io.cli_path(vault.state_dir / ('facts.json' if facts else f'x{suffix}'))}"
    )
    # `facts` without --out writes no file; build / preview write next to their input
    drop = "或去掉 --out，只在终端列出事实、不写文件" if facts else "或去掉 --out 用默认位置"
    # every refusal names the only places this command writes (never "outside the vault")
    fix = f"换成 {shown}，例如 {example}；{drop}。"
    if not explicit:
        fix = f"默认位置在输入文件旁边，不在 {shown} 里：用 {example} 指定输出位置。"
    if path.suffix.lower() != suffix:
        raise LandedError(
            f"输出文件必须以 {suffix} 结尾：{path.name}",
            why="这样生成的文件不会覆盖 vault 里的笔记或其他资料。",
            fix=f"换一个以 {suffix} 结尾的文件名，{drop}。",
            code="invalid_output_path",
            title="输出路径不可用",
        )
    if is_inside(path, vault.master_resume.parent):
        raise VaultError(
            "不能把生成的文件写进 01_Profile_Base/",
            why="母版简历和个人资料只能由你本人编辑，生成的文件不能放在那里或覆盖它们。",
            fix=fix,
        )
    checked = check_not_protected(path, vault, fix=fix)
    root = vault.root.resolve()
    inside = vault.state_dir.resolve().is_relative_to(root)
    if not any(
        folder.resolve().is_relative_to(root) and is_inside(path, folder) for folder, _ in folders
    ) and not (facts and inside and _is_facts_file(path, vault)):
        state = "、.landed/ 里的工作流状态（例如 tailored/<job_id>.json）" if facts else ""
        raise OutputPathError(
            f"输出文件只能放在 {shown} 里：{path.name}",
            why="resume 命令可以不经确认直接运行，所以它只写 vault 里给生成文件留的位置，"
            f"不会覆盖 vault 之外的文件（例如 ~/.claude/settings.json）{state}或你的笔记。"
            "这些目录本身指向 vault 之外（符号链接）时也不行。",
            fix=fix,
            details={"path": str(path), "allowed": allowed},
        )
    return checked


def _print_path(where: str, path: Path) -> None:
    """The result path under a ``!`` result line (as ``print_success`` shows it under ``✓``)."""
    text = Text(ui.escape_controls(where), style="ld.path")
    if path.is_absolute() and path.exists():
        text.stylize(f"link {path.as_uri()}")
    ui.get_console().print(Text.assemble("  ", text), soft_wrap=True, crop=False)


def _print_fix(fix: str) -> None:
    """The ``修复：`` line of :func:`ui.print_warning`, for a warning with a path in between."""
    lead = Text.assemble("    ", (ui.FIX_LABEL, "ld.muted"))
    shown = Text(ui.escape_controls(fix, keep_newlines=True))
    ui.print_hanging(lead, shown, indent=4 + cell_len(ui.FIX_LABEL))


def _print_note(message: str) -> None:
    """``i message`` (as :func:`ui.print_info`), a long one wrapped under its text, not under
    the ``i``."""
    token = ui.LEVEL_TOKENS["info"]
    prefix = Text.assemble((ui.glyph(token), token.rich_style), " ")
    ui.print_hanging(prefix, Text(ui.escape_controls(message), style=token.rich_style), indent=2)


def _next_step(command: str, after: str = "") -> None:
    """``下一步：<command><after>`` (``ui.print_next_step``): the command is ``ld.cmd``, never
    split (the path in it included) and printed without backticks."""
    ui.print_next_step(Text.assemble((ui.escape_controls(command), "ld.cmd"), after))


def _example_warning(vault: VaultPaths) -> tuple[str, str] | None:
    """``(what, fix)`` while ``Master_Resume.md`` is still the example (``landed doctor``'s
    rule, :func:`landed_agent.doctor.example_resume_warning`): a warning, never an error."""
    return doctor.example_resume_warning(vault.master_resume)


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
        fix="把每一处无法追溯的内容改写或删除，再运行 `landed resume audit`；不会生成 PDF。",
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


def _fail_audit(report: AuditReport, flags: ui.AppContext) -> NoReturn:
    """Exit 4 for a failed fact audit.

    ``--json``: the usual error object (each violation with its ``kind`` code). Human: the
    ``✗`` result first, then one block per violation — a Chinese label for the problem, the
    line it is on, the full explanation wrapped (never cut) and the cited fact IDs.
    """
    err = _audit_error(report)
    if flags.json:
        raise err
    ui.print_error(err, verbose=flags.verbose)
    console = ui.get_console(stderr=True)
    console.print(Text("  无法追溯的内容", style="ld.title"))
    for number, v in enumerate(report.violations, start=1):
        lead = f"  {number}. "
        indent = cell_len(lead)
        label = KIND_LABELS.get(v.kind, v.kind)
        # the location and the explanation quote the draft: never let it steer the terminal
        where = ui.escape_controls(v.location)
        head = Text.assemble((label, "ld.level.error"), ("  ", ""), (where, "ld.muted"))
        detail = Text(ui.escape_controls(v.detail))
        ui.print_hanging(Text(lead), head, indent=indent, console=console)
        ui.print_hanging(Text(" " * indent), detail, indent=indent, console=console)
        if v.fact_ids:
            ids = ui.escape_controls("、".join(v.fact_ids))
            cited = Text.assemble(("引用事实  ", "ld.muted"), ids)
            ui.print_hanging(Text(" " * indent), cited, indent=indent, console=console)
    raise typer.Exit(code=err.exit_code)


def _ats_table(report: AtsReport) -> None:
    table = ui.make_table(f"ATS 关键词覆盖  {report.coverage_text}")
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
    """Parse ``Master_Resume.md`` into the fact bank used by /tailor and the fact audit.

    While the file is still the example (``landed doctor``'s rule) the first ``warnings``
    entry says to replace it with the user's own facts; the bank is still listed.
    """
    flags = ui.app_context(ctx)
    vault = get_settings().paths
    bank = _load_bank(vault)
    example = _example_warning(vault)
    if out is not None:
        save_fact_bank(bank, _check_output(out, ".json", vault, facts=True))
    by_kind: dict[str, int] = {}
    for fact in bank.facts.values():
        by_kind[fact.kind] = by_kind.get(fact.kind, 0) + 1
    data: dict[str, Any] = {
        "source": _rel(vault.master_resume, vault),
        "source_sha256": bank.source_sha256,
        "entries": len(bank.entries),
        "facts": len(bank.facts),
        "by_kind": by_kind,
        "example_resume": example is not None,
        "warnings": ([f"{example[0]}。{example[1]}"] if example else []) + bank.warnings,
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
        if example is not None:
            ui.print_warning(example[0], fix=example[1])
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
        _fail_audit(report, flags)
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
) -> tuple[JobRecord, views.ViewsRefresh]:
    """Write resume_pdf + ATS block, move Discovered → Tailored, then refresh the board and
    ``tracker.xlsx`` (:func:`landed_agent.views.refresh_views`: a failure is only a warning —
    the PDF and the note are already written)."""
    settings = get_settings()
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
    return record, views.refresh_views(vault)


def _inside_vault(path: Path, vault: VaultPaths) -> bool:
    return path.resolve().is_relative_to(vault.root.resolve())


def _link_target(link: str | None, vault: VaultPaths) -> Path | None:
    """The file a ``resume_pdf`` wikilink points at (inside the vault), else None.

    A bare file name (Obsidian's "shortest path" link, ``[[x.pdf]]``) is resolved like
    Obsidian does for a unique name: the vault root if the file is there, else
    ``99_Attachments/Resumes/`` — where every résumé PDF lives — so the overwrite protection
    also sees those links.
    """
    if not link:
        return None
    target = link.strip().removeprefix("[[").removesuffix("]]").split("|", 1)[0].strip()
    target = target.split("#", 1)[0].strip()
    if not target:
        return None
    root = vault.root.resolve()
    path = (vault.root / target).resolve()
    if "/" not in target.replace("\\", "/") and not path.exists():
        path = (vault.resumes / target).resolve()
    return path if path.is_relative_to(root) else None


def _pdf_owners(vault: VaultPaths, record: JobRecord) -> dict[str, str]:
    """``normalised path → job_id`` of the résumé PDFs that *other* job notes point at."""
    owners: dict[str, str] = {}
    for other in vault_io.list_jobs(vault):
        if other.job.job_id == record.job.job_id or other.path == record.path:
            continue
        target = _link_target(other.job.resume_pdf, vault)
        if target is not None:
            owners[_path_key(target)] = other.job.job_id
    return owners


def _path_key(path: Path) -> str:
    # macOS file systems ignore case: two spellings of one PDF must count as the same file
    return str(path.resolve()).casefold()


def _check_job_target(
    record: JobRecord, out: Path, vault: VaultPaths, *, replace: bool, explicit: bool
) -> Path:
    """Where the job's PDF may go: ``99_Attachments/Resumes/``, never over a submitted résumé
    and never over a PDF that another job note's ``resume_pdf`` points at.

    The default name is the job note's own name, so every job has its own file; when another job
    already owns that file (an older naming scheme, a copied note), ``_v2`` … is used instead.
    An explicit ``--out`` onto another job's PDF is refused.
    """
    resumes = vault.resumes.resolve()
    if not _inside_vault(resumes, vault) or not out.resolve().is_relative_to(resumes):
        raise VaultError(
            "带 --job 时 PDF 必须保存在 99_Attachments/Resumes/ 里",
            why=f"{out} 不在简历文件夹里（或经过了指向 vault 外部的符号链接）。",
            fix="去掉 --out（默认存到 99_Attachments/Resumes/），或换成该文件夹里的文件名。",
        )
    owners = _pdf_owners(vault, record)
    owner = owners.get(_path_key(out))
    if owner is not None and explicit:
        raise VaultError(
            f"{out.name} 是岗位 {owner} 的简历，不能覆盖",
            why=f"岗位笔记 {owner} 的 resume_pdf 指向这个文件；覆盖后那个岗位就对不上"
            "当时生成（可能已经投出）的简历了。",
            fix="去掉 --out，用这个岗位自己的默认文件名；或换一个新文件名。",
            details={"pdf": str(out), "owner": owner},
        )
    sent = record.job.status not in _DRAFT_STATUSES
    if sent and not replace:
        raise ConfirmationRequired(
            f"这个岗位已经是「{record.job.status.value}」状态，简历可能已经投出",
            why="重新生成会把笔记里的 resume_pdf 换成新文件，之后就看不出当时投的是哪一版。",
            fix="确认要换成新简历时加 --replace（旧 PDF 会保留，新文件另存一份）。",
            details={"status": record.job.status.value, "resume_pdf": record.job.resume_pdf},
        )

    def taken(path: Path) -> bool:
        return _path_key(path) in owners or (sent and path.exists())

    candidate, n = out, 2
    while taken(candidate):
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
    """The PDF path: ``--out`` or the default, checked before anything is rendered.

    With a job the default is ``99_Attachments/Resumes/<job note name>.pdf`` (one file per job,
    also for same-day ``-2`` notes); without one, next to the draft.
    """
    explicit = out is not None
    if out is None:
        if record is not None:
            out = vault.resumes / resume_engine.job_pdf_name(record.path)
        else:
            out = tailored_path.with_suffix(".pdf")
    out = _check_output(out, ".pdf", vault, explicit=explicit)
    if record is not None:
        out = _check_job_target(record, out, vault, replace=replace, explicit=explicit)
    return out


_OVERFLOW_FIX = (
    "在定制简历草稿里把次要要点的优先级 `priority` 设为 3（最先省略），或删掉一段较早的经历"
)
_COVERAGE_FIX = (
    "在定制简历草稿里把这些关键词所在要点的优先级 `priority` 设为 1（始终保留），"
    "或换回含有它们的要点，再重新生成。"
)


def _overflow_fix(*, fit: bool) -> str:
    """How to get back to one page (``--no-fit`` builds are also told about the fitter)."""
    return _OVERFLOW_FIX + ("。" if fit else "；去掉 --no-fit 会自动收紧。")


def _overflow_warning(result: resume_engine.RenderResult, *, fit: bool) -> str:
    return (
        f"PDF 有 {result.check.pages} 页，超过一页（溢出约 {result.check.overflow_lines} 行）："
        + _overflow_fix(fit=fit)
    )


def _render_warnings(
    result: resume_engine.RenderResult, layer: resume_engine.TextLayerReport, *, fit: bool
) -> list[str]:
    warnings: list[str] = []
    if not result.check.fits:
        warnings.append(_overflow_warning(result, fit=fit))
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
    """Audit → render → page/text-layer check; with ``--job`` also update the vault.

    While ``Master_Resume.md`` is still the example, ``warnings`` (and the human output) say
    to replace it first: the PDF is the fictional candidate's.
    """
    flags = ui.app_context(ctx)
    settings = get_settings()
    vault = settings.paths
    bank = _load_bank(vault)
    example = _example_warning(vault)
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
        _fail_audit(report, flags)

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
    warnings = _render_warnings(result, layer, fit=fit)
    # what the human output prints below the result line (the overflow is the result line)
    notes: list[tuple[str, str | None]] = [
        (w, None) for w in warnings if result.check.fits or w != _overflow_warning(result, fit=fit)
    ]
    if example is not None:
        warnings.insert(0, f"{example[0]}。{example[1]}")
        notes.insert(0, example)

    ats: AtsReport | None = None
    refresh = views.NOT_REFRESHED
    if record is not None:
        stored = _store_tailored(final, vault)
        logger.debug("Tailored résumé stored at %s", stored)
        ats = ats_report(
            _keywords(record, final, []),
            _master_text(bank),
            resume_engine.extract_text(result.pdf_path),
        )
        record, refresh = _attach_to_job(record, result.pdf_path, ats, vault)
        warnings += refresh.warnings(vault)  # the board backup is printed after the notes
        notes += [(problem.what, problem.fix) for problem in refresh.problems]
        drop = ats.drop_warning()
        if drop:
            warnings.append(f"{drop}：{_COVERAGE_FIX}")
            notes.append((drop, _COVERAGE_FIX))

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
        "example_resume": example is not None,
        **refresh.json_fields(vault),
        "warnings": warnings,
    }

    def human() -> None:
        _print_build(
            result,
            vault,
            checked=report.checked_bullets,
            fit=fit,
            actions=actions,
            job=(record, ats) if record is not None and ats is not None else None,
            notes=notes,
            board_backup=refresh.board_backup_path,
        )

    ui.emit(data, json_mode=flags.json, human=human)


def _print_build(
    result: resume_engine.RenderResult,
    vault: VaultPaths,
    *,
    checked: int,
    fit: bool,
    actions: list[str],
    job: tuple[JobRecord, AtsReport] | None,
    notes: list[tuple[str, str | None]],
    board_backup: Path | None = None,
) -> None:
    """Human output of ``resume build``: the result line (``!`` when over one page), the fit
    actions, the ATS table and job status, then the warnings (the board backup last) and the
    next step."""
    console = ui.get_console()
    where = _rel(result.pdf_path, vault)
    details = f"模板 {result.template} · {result.renderer} · 事实审计通过（{checked} 条）"
    if result.check.fits:
        ui.print_success(f"简历已生成：{result.check.pages} 页 · {details}", where=where)
    else:  # --no-fit, or still too long after fitting: a warning result, never ✓
        ui.print_warning(f"简历已生成，但超过一页：{result.check.pages} 页 · {details}")
        _print_path(where, result.pdf_path)  # the path under the result line, then the fix
        _print_fix(_overflow_fix(fit=fit))
    for action in actions:
        console.print(Padding(Text.assemble(("调整  ", "ld.muted"), action), (0, 0, 0, 2)))
    if job is not None:
        record, ats = job
        _ats_table(ats)
        status = ui.status_text(record.job.status.value)
        console.print(Padding(Text.assemble(("岗位  ", "ld.muted"), status), (0, 0, 0, 2)))
    for message, fix in notes:
        ui.print_warning(message, fix=fix)
    views.print_board_backup(board_backup, vault)
    _next_step(f"landed resume preview {vault_io.cli_path(result.pdf_path)}", " 生成预览图")


# ── ats ─────────────────────────────────────────────────────────────────────────────────────


def _stored_draft(record: JobRecord, vault: VaultPaths) -> tuple[TailoredResume, Path] | None:
    """The draft behind the job's PDF, for its ``target_keywords`` (the keyword set of ``build``).

    ``<job_id>.final.json`` is what ``build`` rendered; the drafter's ``<job_id>.json`` is the
    fallback. A missing or unreadable draft only means no extra keywords (the output says so).
    """
    folder = vault.state_dir / "tailored"
    for name in (f"{record.job.job_id}.final.json", f"{record.job.job_id}.json"):
        path = folder / name
        if path.is_file():
            try:
                return load_tailored(path), path
            except LandedError as err:
                logger.debug("Draft %s not used for ATS keywords (%s).", path.name, err.code)
                return None
    return None


def _resume_pdf_path(record: JobRecord, vault: VaultPaths) -> Path:
    link = record.job.resume_pdf
    if not link:
        raise ResumeRenderError(
            "这个岗位还没有定制简历 PDF",
            why="ATS 报告需要对比母版简历和定制后的 PDF。",
            fix=f"先运行 `/tailor {record.job.job_id}`，或用 --pdf 指定一个 PDF。",
            title="还没有可对比的简历 PDF",
        )
    path = _link_target(link, vault)
    if path is None:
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
    if not target.is_file() and pdf:  # a path the user typed: a typo, not a missing build
        raise ResumeRenderError(
            f"找不到简历 PDF：{pdf}",
            why=f"--pdf 指定的文件不存在（相对路径从当前文件夹 {Path.cwd()} 算起）。",
            fix="检查 --pdf 的路径：从当前文件夹写相对路径，或者写绝对路径。",
            title="找不到要检查的简历 PDF",
        )
    if not target.is_file():
        raise ResumeRenderError(
            f"找不到简历 PDF：{target.name}",
            why="笔记里的 resume_pdf 指向的文件不存在。",
            fix=f"重新运行 `landed resume build --job {record.job.job_id} {_DRAFT}`。",
            title="找不到要检查的简历 PDF",
        )
    stored = _stored_draft(record, vault)
    report = ats_report(
        _keywords(record, stored[0] if stored else None, _split_csv(keywords)),
        _master_text(bank),
        resume_engine.extract_text(target),
    )
    # say which keyword set was used: `build` adds the draft's target_keywords to the JD's
    source = (
        f"JD + 草稿 {stored[1].name} 的 target_keywords，与 `resume build` 相同"
        if stored
        else "只有 JD：.landed/tailored/ 里没有这个岗位的草稿，少了草稿的 target_keywords，"
        "覆盖率可能和 `resume build` 显示的不同"
    )
    if write:
        _write_ats(record, report)
    drop = report.drop_warning()
    data = {
        "job_id": record.job.job_id,
        "pdf": str(target.resolve()),
        "written": write,
        "keyword_draft": str(stored[1].resolve()) if stored else None,
        **report.model_dump(),
        "warnings": [f"{drop}：{_COVERAGE_FIX}"] if drop else [],
    }

    def human() -> None:
        if not report.keywords:
            ui.print_warning(
                "没有从 JD 里识别出技术关键词。",
                fix="确认笔记的「原始 JD 归档」里有职位描述，或用 --keywords 指定。",
            )
            return
        _ats_table(report)
        _print_note(f"关键词来源：{source}")
        if drop:
            ui.print_warning(drop, fix=_COVERAGE_FIX)
        if report.missing:
            _print_note(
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
            why="preview 需要一个已生成的 PDF（相对路径从当前目录算起）。",
            # spelled out (not `{_DRAFT}`), so the placeholder scan of tests/test_cli.py reads it
            fix="先运行 `landed resume build --job <job_id> <草稿.json>`，"
            "或照它「下一步」里的命令复制路径。",
            title="找不到要预览的 PDF",
        )
    target = _check_output(
        out or pdf.with_suffix(".png"), ".png", get_settings().paths, explicit=out is not None
    )
    resume_engine.preview_png(pdf, target, page=page - 1)
    check = resume_engine.check_pages(pdf)
    data = {"png": str(target), "pdf": str(pdf), "page": page, "pages": check.pages}

    def human() -> None:
        ui.print_success(f"预览图已生成（第 {page} / {check.pages} 页）", where=str(target))

    ui.emit(data, json_mode=flags.json, human=human)


_DESCRIPTION_MIN = 12  # cells the 说明 column keeps before the sample paths leave the table
_GAP = 3  # cells between two columns of ui.make_table (padding + the blank divider)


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
                "sample_rel": sample.relative_to(REPO_ROOT).as_posix()
                if sample.is_file()
                else None,
            }
        )
    data = {"templates": rows, "renderers": renderers}

    def human() -> None:
        console = ui.get_console()
        shown = [str(row["sample_rel"] or "—") for row in rows]
        labels, paths = [], []
        for row, sample in zip(rows, shown, strict=True):
            label = Text(str(row["name"]), style="ld.title" if row["default"] else "")
            if row["default"]:
                label.append("（默认）", style="ld.muted")
            path = Text(sample, style="ld.path")
            if row["sample"]:
                path.stylize(f"link {Path(str(row['sample'])).as_uri()}")
            labels.append(label)
            paths.append(path)
        # The sample path is never cut or wrapped (DESIGN_SYSTEM §8.1): the description wraps;
        # when even that leaves it too little room, the paths move under the table.
        name_width = max(cell_len("模板"), *(cell_len(label.plain) for label in labels))
        path_width = max(cell_len("示例图"), *map(cell_len, shown))
        room = console.width - 2 - name_width - _GAP  # cells left for 说明 (and 示例图)
        with_paths = room - _GAP - path_width >= _DESCRIPTION_MIN
        if with_paths:
            room -= _GAP + path_width
        room = max(room, _DESCRIPTION_MIN)
        table = ui.make_table("简历模板")
        table.add_column("模板", no_wrap=True)
        table.add_column("说明", overflow="fold", width=room)
        if with_paths:
            table.add_column("示例图", no_wrap=True, min_width=path_width)
        for row, label, path in zip(rows, labels, paths, strict=True):
            # pre-wrapped by the house rules (no 「，」 at a line start)
            about = Text("\n").join(ui.wrap_text(str(row["description"]), room))
            table.add_row(label, about, *([path] if with_paths else []))
        console.print(Padding(table, (0, 0, 0, 2)))
        if not with_paths:
            console.print(Text("  示例图", style="ld.th"))
            width = max(len(str(row["name"])) for row in rows)
            for row, path in zip(rows, paths, strict=True):
                lead = Text(f"  {row['name']!s:<{width}}  ")
                if cell_len(lead.plain) + path.cell_len > console.width:
                    console.print(Text(f"  {row['name']}"))  # the path on a line of its own
                    lead = Text("    ")
                console.print(Text.assemble(lead, path), soft_wrap=True, crop=False)
        if renderers:
            ui.print_info("可用渲染器：" + "、".join(renderers))
        else:
            ui.print_warning(
                "没有可用的 PDF 渲染器。", fix="运行 `uv run playwright install chromium`。"
            )

    ui.emit(data, json_mode=flags.json, human=human)
