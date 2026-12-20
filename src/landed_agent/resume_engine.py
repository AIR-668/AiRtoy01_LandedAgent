"""Render tailored résumés to one-page, ATS-readable PDFs (INTERFACES §4).

Pipeline: :class:`TailoredResume` → **fact audit** (iron rule 1: no PDF without a passing audit)
→ Jinja2 HTML (``templates/resume/<name>/``) → PDF with WeasyPrint, or Playwright Chromium when
WeasyPrint's system libraries (pango) are missing → page check / text-layer check with pypdf.
"""

from __future__ import annotations

import base64
import contextlib
import functools
import io
import json
import logging
import math
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from jinja2 import Environment, FileSystemLoader, StrictUndefined, TemplateNotFound
from pydantic import BaseModel, ConfigDict
from pypdf import PdfReader

from landed_agent.errors import FactAuditError, LandedError, ResumeRenderError
from landed_agent.fact_audit import audit
from landed_agent.fact_bank import FactBank
from landed_agent.resume_models import TailoredResume
from landed_agent.vault_io import replace_file

__all__ = [
    "TEMPLATES",
    "TEMPLATE_DIR",
    "FitResult",
    "PageCheck",
    "RenderResult",
    "TextLayerReport",
    "available_renderers",
    "check_pages",
    "extract_text",
    "fit_to_one_page",
    "preview_png",
    "render_html",
    "render_pdf",
    "verify_text_layer",
]

logger = logging.getLogger(__name__)

TEMPLATE_DIR = Path(__file__).parent / "templates" / "resume"
TEMPLATES: tuple[str, ...] = ("modern_clean", "compact_pro")
MAX_DENSITY = 3
_DENSITY_NAMES = ("标准", "稍紧", "紧凑", "最紧凑")  # user-facing name of each density level
STANDARD_SECTIONS = ("Summary", "Experience", "Projects", "Education", "Skills")
_FONT_FORMATS = {".woff2": "woff2", ".woff": "woff", ".ttf": "truetype", ".otf": "opentype"}
_FONT_MIME = {".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf", ".otf": "font/otf"}
_LINE_PT = 12.0  # approximate body line height used to express overflow in lines

Renderer = Literal["weasyprint", "chromium"]


class PageCheck(BaseModel):
    """Page count and overflow of a rendered PDF."""

    pages: int
    fits: bool
    overflow_lines: int
    overflow_height_pt: float
    page_height_pt: float


class RenderResult(BaseModel):
    """A rendered PDF and its page check."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    pdf_path: Path
    renderer: Renderer
    template: str
    density: int
    check: PageCheck


class TextLayerReport(BaseModel):
    """Whether an ATS parser can read the PDF's text layer."""

    ok: bool
    missing: list[str]
    order_ok: bool
    chars: int


class FitResult(BaseModel):
    """Outcome of :func:`fit_to_one_page`."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    tailored: TailoredResume
    render: RenderResult
    actions: list[str]


# ── renderers ───────────────────────────────────────────────────────────────────────────────


@functools.cache
def _weasyprint_ok() -> bool:
    # WeasyPrint prints an installation banner to stdout when pango is missing; swallow it so
    # ``--json`` output stays parseable.
    sink = io.StringIO()
    try:
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            import weasyprint  # noqa: F401, PLC0415 - optional, needs system pango
    except (ImportError, OSError) as exc:
        logger.debug("WeasyPrint unavailable: %s", type(exc).__name__)
        return False
    return True


@functools.cache
def _chromium_ok() -> bool:
    try:
        from playwright.sync_api import sync_playwright  # noqa: PLC0415 - optional extra
    except ImportError:
        return False
    try:
        with sync_playwright() as p:
            return Path(p.chromium.executable_path).exists()
    except Exception as exc:  # any failure means "not usable"
        logger.debug("Playwright Chromium unavailable: %s", type(exc).__name__)
        return False


def available_renderers() -> list[str]:
    """Return the usable PDF renderers in preference order."""
    out: list[str] = []
    if _weasyprint_ok():
        out.append("weasyprint")
    if _chromium_ok():
        out.append("chromium")
    return out


def _pick_renderer(requested: str) -> Renderer:
    if requested == "weasyprint":
        if _weasyprint_ok():
            return "weasyprint"
        raise ResumeRenderError(
            "WeasyPrint 无法使用",
            why="WeasyPrint 需要系统库 pango，本机未安装。",
            fix="运行 `brew install pango`，"
            "或改用 `--renderer chromium`（RESUME_RENDERER=chromium）。",
        )
    if requested == "chromium":
        if _chromium_ok():
            return "chromium"
        raise ResumeRenderError(
            "Chromium 渲染器无法使用",
            why="没有找到 Playwright 的 Chromium 浏览器。",
            fix="运行 `uv run playwright install chromium`。",
        )
    for candidate in available_renderers():
        return candidate  # type: ignore[return-value]
    raise ResumeRenderError(
        "没有可用的 PDF 渲染器",
        why="WeasyPrint 缺少 pango，且未安装 Playwright Chromium。",
        fix="运行 `uv run playwright install chromium`（最快），或 `brew install pango`。",
    )


# Fonts and CSS are inlined, so rendering never needs anything but ``data:`` URIs. Blocking every
# other scheme keeps a résumé build offline even if a template or a user string ever carried a
# remote or file:// reference.
_ALLOWED_SCHEMES = frozenset({"data"})


def _write_pdf_weasyprint(html: str, out: Path) -> None:
    from weasyprint import HTML  # noqa: PLC0415 - optional dependency
    from weasyprint.urls import URLFetcher  # noqa: PLC0415 - optional dependency

    fetcher = URLFetcher(allowed_protocols=_ALLOWED_SCHEMES, allow_redirects=False)
    HTML(string=html, base_url=str(TEMPLATE_DIR), url_fetcher=fetcher).write_pdf(str(out))


def _offline_route(route: Any) -> None:
    if route.request.url.split(":", 1)[0].lower() in _ALLOWED_SCHEMES:
        route.continue_()
    else:
        logger.debug("Blocked a résumé render request to %s", route.request.url[:80])
        route.abort()


def _write_pdf_chromium(html: str, out: Path) -> None:
    from playwright.sync_api import sync_playwright  # noqa: PLC0415 - optional dependency

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            context = browser.new_context(offline=True, java_script_enabled=False)
            context.route("**/*", _offline_route)
            page = context.new_page()
            page.set_content(html, wait_until="load")
            page.emulate_media(media="print")
            page.pdf(path=str(out), prefer_css_page_size=True, print_background=True)
        finally:
            browser.close()


# ── HTML ────────────────────────────────────────────────────────────────────────────────────


@functools.cache
def _environment() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )


@functools.cache
def _font_faces() -> str:
    manifest = TEMPLATE_DIR / "fonts" / "fonts.json"
    if not manifest.is_file():
        return ""
    rules: list[str] = []
    for entry in json.loads(manifest.read_text(encoding="utf-8")):
        font = TEMPLATE_DIR / "fonts" / str(entry["file"])
        suffix = font.suffix.lower()
        if not font.is_file() or suffix not in _FONT_FORMATS:
            logger.warning("Skipping missing or unsupported font file %s", font.name)
            continue
        data = base64.b64encode(font.read_bytes()).decode("ascii")
        rules.append(
            "@font-face {"
            f' font-family: "{entry["family"]}";'
            f" src: url(data:{_FONT_MIME[suffix]};base64,{data})"
            f' format("{_FONT_FORMATS[suffix]}");'
            f" font-weight: {int(entry.get('weight', 400))};"
            f" font-style: {entry.get('style', 'normal')};"
            " }"
        )
    return "\n".join(rules)


def _check_template(template: str) -> str:
    if template not in TEMPLATES:
        raise ResumeRenderError(
            f"未知的简历模板：{template}",
            why=f"可用模板：{'、'.join(TEMPLATES)}。",
            fix="运行 `landed resume templates` 查看示例，或去掉 --template 使用默认模板。",
        )
    return template


def render_html(
    tailored: TailoredResume, *, template: str = "modern_clean", density: int = 0
) -> str:
    """Render the résumé HTML (fonts and CSS inlined; no external resources)."""
    name = _check_template(template)
    density = max(0, min(MAX_DENSITY, int(density)))
    try:
        tpl = _environment().get_template(f"{name}/resume.html.j2")
    except TemplateNotFound as exc:
        raise ResumeRenderError(
            f"模板文件缺失：{name}/resume.html.j2",
            why="安装包不完整。",
            fix="重新运行 `uv sync --all-extras`。",
        ) from exc
    css = (TEMPLATE_DIR / name / "style.css").read_text(encoding="utf-8")
    return tpl.render(
        resume=tailored.model_dump(mode="json"),
        density=density,
        css=css,
        font_faces=_font_faces(),
    )


# ── PDF ─────────────────────────────────────────────────────────────────────────────────────


def _atomic_pdf(write: Any, html: str, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".resume-", suffix=".pdf", dir=out.parent)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        write(html, tmp)
        # Windows: a PDF viewer showing the old résumé locks it; retried, then "close it" error.
        replace_file(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)


def render_pdf(
    tailored: TailoredResume,
    out: Path,
    *,
    bank: FactBank,
    template: str | None = None,
    renderer: str = "auto",
    density: int = 0,
) -> RenderResult:
    """Audit, render and page-check a tailored résumé.

    Raises:
        FactAuditError: the draft cites missing facts or contains content not found in the Fact
            Bank. **No PDF is written** in that case (iron rule 1).
        ResumeRenderError: no renderer is available or rendering failed.
        VaultError: ``file_in_use`` — Windows, another program has ``out`` open.
    """
    report = audit(tailored, bank)
    if not report.passed:
        raise FactAuditError(
            f"事实审计未通过：{len(report.violations)} 处内容无法追溯到母版简历",
            why="简历零编造：每条内容都必须能在 Master_Resume.md 的事实中找到依据。",
            fix="按下表逐条改写或删除，"
            "然后重新运行 `landed resume audit` 与 `landed resume build`。",
            details={"violations": [v.model_dump() for v in report.violations]},
        )
    name = _check_template(template or tailored.template)
    engine = _pick_renderer(renderer)
    html = render_html(tailored, template=name, density=density)
    writer = _write_pdf_weasyprint if engine == "weasyprint" else _write_pdf_chromium
    try:
        _atomic_pdf(writer, html, out)
    except LandedError:  # already says what / why / fix (e.g. `file_in_use` on Windows)
        raise
    except Exception as exc:
        raise ResumeRenderError(
            "生成 PDF 失败",
            why=f"{engine} 渲染出错：{type(exc).__name__}",
            fix="加 --verbose 查看详情；也可以换一个渲染器（--renderer chromium / weasyprint）。",
        ) from exc
    return RenderResult(
        pdf_path=out,
        renderer=engine,
        template=name,
        density=max(0, min(MAX_DENSITY, density)),
        check=check_pages(out),
    )


def _text_extent(page: Any) -> tuple[float, float] | None:
    """Return (min_y, max_y) of visible text on a pypdf page, CTM-aware."""
    ys: list[float] = []

    def visitor(text: str, cm: Sequence[float], tm: Sequence[float], *_: Any) -> None:
        if text.strip():
            ys.append(tm[5] * cm[3] + tm[4] * cm[1] + cm[5])

    page.extract_text(visitor_text=visitor)
    if not ys:
        return None
    return min(ys), max(ys)


def check_pages(pdf: Path) -> PageCheck:
    """Count pages and measure how much content spills beyond page one."""
    reader = PdfReader(str(pdf))
    pages = len(reader.pages)
    height = float(reader.pages[0].mediabox.height) if pages else 792.0
    overflow_lines = 0
    overflow_height = 0.0
    for page in reader.pages[1:]:
        text = page.extract_text() or ""
        overflow_lines += sum(1 for line in text.splitlines() if line.strip())
        extent = _text_extent(page)
        if extent:
            overflow_height += (extent[1] - extent[0]) + _LINE_PT
    return PageCheck(
        pages=pages,
        fits=pages == 1,
        overflow_lines=overflow_lines,
        overflow_height_pt=round(overflow_height, 1),
        page_height_pt=height,
    )


def extract_text(pdf: Path) -> str:
    """Return the PDF's text layer (what an ATS sees)."""
    reader = PdfReader(str(pdf))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def verify_text_layer(pdf: Path, *, expected_sections: Sequence[str]) -> TextLayerReport:
    """Check that every expected section title is extractable and in order."""
    text = extract_text(pdf)
    # Headings must be whole lines: "projects" inside a summary sentence does not count.
    lines = [" ".join(line.split()).casefold() for line in text.splitlines()]
    positions: list[int] = []
    missing: list[str] = []
    for section in expected_sections:
        wanted = section.casefold()
        idx = next((i for i, line in enumerate(lines) if line == wanted), -1)
        if idx < 0:
            missing.append(section)
        else:
            positions.append(idx)
    order_ok = positions == sorted(positions)
    return TextLayerReport(
        ok=not missing and order_ok and len(text.strip()) > 0,
        missing=missing,
        order_ok=order_ok,
        chars=len(text),
    )


def expected_sections(tailored: TailoredResume) -> list[str]:
    """Section titles the rendered PDF must contain, in template order."""
    present = {s.name for s in tailored.sections if s.entries or s.items}
    titles = ["Summary"] if tailored.summary else []
    titles += [s for s in ("Experience", "Projects", "Education") if s in present]
    if tailored.skills:
        titles.append("Skills")
    titles += [s for s in ("Certifications", "Awards") if s in present]
    return titles


# ── fitting ─────────────────────────────────────────────────────────────────────────────────


def _drop_candidates(tailored: TailoredResume) -> list[tuple[int, int, int, int]]:
    """(priority, section index, entry index, bullet index) of droppable bullets, best first.

    Lower-value bullets go first: priority 3 before 2 (1 is never dropped); within a priority,
    later sections/entries (older roles) first and the last bullet of an entry first; an entry
    always keeps at least one bullet.
    """
    out: list[tuple[int, int, int, int]] = []
    for si, section in enumerate(tailored.sections):
        for ei, entry in enumerate(section.entries):
            if len(entry.bullets) <= 1:
                continue
            for bi, bullet in enumerate(entry.bullets):
                if bullet.priority >= 2:
                    out.append((bullet.priority, si, ei, bi))
    out.sort(key=lambda c: (-c[0], -c[1], -c[2], -c[3]))
    return out


def _drop_bullets(tailored: TailoredResume, count: int) -> tuple[TailoredResume, list[str]]:
    draft = tailored.model_copy(deep=True)
    dropped: list[str] = []
    for _ in range(count):
        candidates = _drop_candidates(draft)
        if not candidates:
            break
        _prio, si, ei, bi = candidates[0]
        entry = draft.sections[si].entries[ei]
        bullet = entry.bullets.pop(bi)
        dropped.append(
            f"省略了 {entry.org} 的一条要点（优先级 {bullet.priority}，"
            f"来源 {'、'.join(bullet.source_fact_ids)}）"
        )
    return draft, dropped


def fit_to_one_page(
    tailored: TailoredResume,
    out: Path,
    *,
    bank: FactBank,
    template: str | None = None,
    renderer: str = "auto",
    max_rounds: int = 3,
) -> FitResult:
    """Render, and if needed tighten spacing / drop low-priority bullets until it fits one page.

    Each round raises the density by one step; once spacing alone cannot absorb the overflow
    (more than ~2 lines left, or density at its maximum) it also drops about one bullet per two
    overflowing lines. Priority-1 bullets are never dropped. At most ``max_rounds`` re-renders.
    """
    actions: list[str] = []
    draft = tailored
    density = 0
    result = render_pdf(draft, out, bank=bank, template=template, renderer=renderer, density=0)
    for _ in range(max_rounds):
        if result.check.fits:
            break
        overflow = max(1, result.check.overflow_lines)
        if density < MAX_DENSITY:
            density += 1
            actions.append(f"版式收紧：{_DENSITY_NAMES[density - 1]} → {_DENSITY_NAMES[density]}")
        if overflow > 2 or density == MAX_DENSITY:
            draft, dropped = _drop_bullets(draft, math.ceil(overflow / 2))
            actions.extend(dropped)
        result = render_pdf(
            draft, out, bank=bank, template=template, renderer=renderer, density=density
        )
    return FitResult(tailored=draft, render=result, actions=actions)


# ── preview ─────────────────────────────────────────────────────────────────────────────────


def preview_png(pdf: Path, out: Path, *, page: int = 0, scale: float = 2.0) -> Path:
    """Render one PDF page to PNG (pypdfium2) for quick visual review."""
    try:
        import pypdfium2 as pdfium  # noqa: PLC0415 - optional [resume] extra
    except ImportError as exc:
        raise ResumeRenderError(
            "无法生成预览图",
            why="缺少 pypdfium2。",
            fix="运行 `uv sync --all-extras`。",
        ) from exc
    document = pdfium.PdfDocument(str(pdf))
    try:
        if not 0 <= page < len(document):
            raise ResumeRenderError(
                f"PDF 没有第 {page + 1} 页",
                why=f"文件只有 {len(document)} 页。",
                fix="去掉 --page 或换一个页码。",
            )
        image = document[page].render(scale=scale).to_pil()
        out.parent.mkdir(parents=True, exist_ok=True)
        image.save(str(out))
    finally:
        document.close()
    return out


def job_pdf_name(note: Path) -> str:
    """The résumé PDF name of the job whose note is ``note``: ``<note name>.pdf``.

    Job note names are unique in ``02_Jobs/`` (``2026-12-19_Contoso_SWE.md``, a second job of the
    same day ``2026-12-19_Contoso_SWE-2.md``), so two jobs never share — and overwrite — one PDF.
    """
    return f"{note.stem}.pdf"
