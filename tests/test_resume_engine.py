from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from landed_agent import resume_engine as engine
from landed_agent import vault_io
from landed_agent.errors import FactAuditError, ResumeRenderError, VaultError
from landed_agent.fact_bank import FactBank, load_master_resume
from landed_agent.resume_models import TailoredResume

ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / "vault_template" / "01_Profile_Base" / "Master_Resume.example.md"
FIXTURES = ROOT / "tests" / "fixtures" / "resume"

needs_renderer = pytest.mark.skipif(
    not engine.available_renderers(), reason="no PDF renderer (install Playwright Chromium)"
)


@pytest.fixture(scope="module")
def bank() -> FactBank:
    return load_master_resume(MASTER)


def _load(name: str) -> TailoredResume:
    return TailoredResume.model_validate(json.loads((FIXTURES / name).read_text(encoding="utf-8")))


@pytest.fixture
def sample() -> TailoredResume:
    return _load("tailored_sample.json")


def test_fixtures_pass_the_fact_audit(bank: FactBank) -> None:
    from landed_agent.fact_audit import audit

    for name in ("tailored_sample.json", "tailored_overflow.json"):
        report = audit(_load(name), bank)
        assert report.passed, (name, [v.model_dump() for v in report.violations])


def test_render_html_inlines_css_fonts_and_escapes(sample: TailoredResume) -> None:
    sample.summary[0].text = sample.summary[0].text + " <b>Bold</b> & Co"
    html = engine.render_html(sample, template="modern_clean", density=2)
    assert "<b>Bold</b>" not in html
    assert "&lt;b&gt;Bold&lt;/b&gt; &amp; Co" in html
    assert 'class="density-2"' in html
    assert "@font-face" in html
    assert "base64," in html
    assert sample.contact.name in html
    assert "http://" not in html.replace("http://www.w3.org", "")  # no external resources


def test_density_is_clamped_and_unknown_template_rejected(sample: TailoredResume) -> None:
    assert 'class="density-3"' in engine.render_html(sample, density=99)
    with pytest.raises(ResumeRenderError) as info:
        engine.render_html(sample, template="fancy")
    assert "landed resume templates" in info.value.fix


def test_fabricated_bullet_blocks_pdf(
    tmp_path: Path, sample: TailoredResume, bank: FactBank
) -> None:
    sample.sections[0].entries[0].bullets[0].text = "Cut p99 latency by 97% using Rust."
    out = tmp_path / "out.pdf"
    with pytest.raises(FactAuditError) as info:
        engine.render_pdf(sample, out, bank=bank, renderer="auto")
    assert info.value.details["violations"]
    assert not out.exists()  # iron rule 1: no PDF without a passing audit


def test_drop_candidates_never_touch_priority_one_or_last_bullet(sample: TailoredResume) -> None:
    for prio, si, ei, bi in engine._drop_candidates(sample):
        entry = sample.sections[si].entries[ei]
        assert prio >= 2
        assert len(entry.bullets) > 1
        assert entry.bullets[bi].priority == prio
    priorities = [c[0] for c in engine._drop_candidates(sample)]
    assert priorities == sorted(priorities, reverse=True)


def test_expected_sections_follow_template_order(sample: TailoredResume) -> None:
    titles = engine.expected_sections(sample)
    assert titles[0] == "Summary"
    assert titles.index("Experience") < titles.index("Education") < titles.index("Skills")


@needs_renderer
@pytest.mark.pdf
@pytest.mark.parametrize("template", engine.TEMPLATES)
def test_sample_renders_to_one_readable_page(
    tmp_path: Path, sample: TailoredResume, bank: FactBank, template: str
) -> None:
    result = engine.render_pdf(sample, tmp_path / f"{template}.pdf", bank=bank, template=template)
    assert result.check.pages == 1 and result.check.fits
    assert result.check.overflow_lines == 0
    layer = engine.verify_text_layer(
        result.pdf_path, expected_sections=engine.expected_sections(sample)
    )
    assert layer.ok, layer
    text = engine.extract_text(result.pdf_path)
    assert sample.contact.name in text
    assert sample.contact.email and sample.contact.email in text
    png = engine.preview_png(result.pdf_path, tmp_path / f"{template}.png", scale=1.0)
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


@needs_renderer
@pytest.mark.pdf
def test_overflow_is_reported_and_fit_loop_reaches_one_page(tmp_path: Path, bank: FactBank) -> None:
    long = _load("tailored_overflow.json")
    first = engine.render_pdf(long, tmp_path / "long.pdf", bank=bank)
    assert first.check.pages >= 2
    assert first.check.overflow_lines > 0 and first.check.overflow_height_pt > 0

    fit = engine.fit_to_one_page(long, tmp_path / "fit.pdf", bank=bank, max_rounds=3)
    assert fit.render.check.fits, fit.actions
    assert fit.actions
    kept = [b for s in fit.tailored.sections for e in s.entries for b in e.bullets]
    original = [b for s in long.sections for e in s.entries for b in e.bullets]
    assert {b.text for b in original if b.priority == 1} <= {b.text for b in kept}


def test_fit_actions_say_what_changed_in_plain_words(
    tmp_path: Path, bank: FactBank, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each fit action names the change (layout level, dropped bullet), never ``density 0 → 1``
    or a bare ``priority 3``."""
    long = _load("tailored_overflow.json")
    calls: list[int] = []

    def fake_render(tailored: TailoredResume, out: Path, **kw: Any) -> engine.RenderResult:
        calls.append(kw["density"])
        lines = 6 if len(calls) < 4 else 0  # three overflowing renders, then it fits
        check = engine.PageCheck(
            pages=2 if lines else 1,
            fits=not lines,
            overflow_lines=lines,
            overflow_height_pt=lines * 12.0,
            page_height_pt=792.0,
        )
        return engine.RenderResult(
            pdf_path=out, renderer="weasyprint", template="modern_clean", density=0, check=check
        )

    monkeypatch.setattr(engine, "render_pdf", fake_render)
    fit = engine.fit_to_one_page(long, tmp_path / "fit.pdf", bank=bank, max_rounds=3)
    assert calls == [0, 1, 2, 3]
    tighten = [a for a in fit.actions if a.startswith("版式收紧")]
    assert tighten == ["版式收紧：标准 → 稍紧", "版式收紧：稍紧 → 紧凑", "版式收紧：紧凑 → 最紧凑"]
    dropped = [a for a in fit.actions if a not in tighten]
    assert dropped and all(a.startswith("省略了 ") and "的一条要点（优先级 " in a for a in dropped)
    assert all("（优先级 3，来源 " in a or "（优先级 2，来源 " in a for a in dropped)
    assert not any("density" in a or "priority" in a for a in fit.actions)


def test_preview_rejects_missing_page(tmp_path: Path) -> None:
    pdf = tmp_path / "blank.pdf"
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    with pdf.open("wb") as fh:
        writer.write(fh)
    assert engine.check_pages(pdf).pages == 1
    with pytest.raises(ResumeRenderError):
        engine.preview_png(pdf, tmp_path / "x.png", page=3)


def test_pick_renderer_explains_missing_backends(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, "_weasyprint_ok", lambda: False)
    monkeypatch.setattr(engine, "_chromium_ok", lambda: False)
    with pytest.raises(ResumeRenderError) as weasy:
        engine._pick_renderer("weasyprint")
    assert "pango" in weasy.value.fix
    with pytest.raises(ResumeRenderError) as none:
        engine._pick_renderer("auto")
    assert "playwright install chromium" in none.value.fix
    assert engine.available_renderers() == []


def test_weasyprint_probe_keeps_stdout_clean(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing-pango banner printed on import must not corrupt ``--json`` output."""
    import builtins
    import sys

    real_import = builtins.__import__

    def noisy_import(name: str, *args: object, **kwargs: object) -> object:
        if name == "weasyprint":
            print("WeasyPrint could not import some external libraries.")
            raise OSError("cannot load library 'libpango'")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.delitem(sys.modules, "weasyprint", raising=False)
    monkeypatch.setattr(builtins, "__import__", noisy_import)
    engine._weasyprint_ok.cache_clear()
    try:
        assert engine._weasyprint_ok() is False
    finally:
        engine._weasyprint_ok.cache_clear()
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err == ""


@pytest.mark.pdf
@pytest.mark.skipif(not engine._chromium_ok(), reason="Playwright Chromium not installed")
def test_chromium_render_stays_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remote and local-file references are aborted; only inlined resources may load."""
    seen: list[tuple[str, str]] = []
    original = engine._offline_route

    def spy(route: Any) -> None:
        url = route.request.url
        allowed = url.split(":", 1)[0].lower() in engine._ALLOWED_SCHEMES
        seen.append(("allowed" if allowed else "blocked", url))
        original(route)

    monkeypatch.setattr(engine, "_offline_route", spy)
    secret = tmp_path / "secret.css"
    secret.write_text("body{color:red}", encoding="utf-8")
    html = (
        "<html><head>"
        '<link rel="stylesheet" href="https://tracker.example.com/x.css">'
        f'<link rel="stylesheet" href="{secret.as_uri()}">'
        "</head><body><p>Avery</p>"
        '<img src="https://tracker.example.com/pixel.png">'
        "</body></html>"
    )
    out = tmp_path / "offline.pdf"
    engine._write_pdf_chromium(html, out)
    assert out.read_bytes()[:4] == b"%PDF"
    blocked = {url for verdict, url in seen if verdict == "blocked"}
    assert "https://tracker.example.com/x.css" in blocked
    assert "https://tracker.example.com/pixel.png" in blocked
    assert all(verdict == "blocked" for verdict, _ in seen)


def test_a_resume_open_in_a_pdf_viewer_on_windows_is_explained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sample: TailoredResume, bank: FactBank
) -> None:
    """Windows: a viewer showing the old PDF locks it (os.replace → PermissionError). The user
    is told to close it (not 「生成 PDF 失败」); the old PDF and no temp file remain."""
    out = tmp_path / "Resumes" / "resume.pdf"
    out.parent.mkdir()
    out.write_bytes(b"%PDF-old")

    def fake_writer(html: str, path: Path) -> None:
        path.write_bytes(b"%PDF-new")

    def locked(src: object, dst: object) -> None:
        raise PermissionError(13, "The process cannot access the file")

    monkeypatch.setattr(engine, "_pick_renderer", lambda name: "weasyprint")
    monkeypatch.setattr(engine, "_write_pdf_weasyprint", fake_writer)
    monkeypatch.setattr(vault_io.sys, "platform", "win32")
    monkeypatch.setattr(vault_io.os, "replace", locked)
    monkeypatch.setattr(vault_io, "sleep", lambda seconds: None)
    with pytest.raises(VaultError) as info:
        engine.render_pdf(sample, out, bank=bank, template="modern_clean")
    assert info.value.code == "file_in_use"
    assert "resume.pdf" in info.value.what
    assert "PDF 阅读器" in info.value.fix
    assert out.read_bytes() == b"%PDF-old"
    assert [p.name for p in out.parent.iterdir()] == ["resume.pdf"]


def test_job_pdf_name_follows_the_job_note() -> None:
    """Same-day jobs have notes ``…_SWE.md`` and ``…_SWE-2.md``: their PDFs never collide."""
    first = engine.job_pdf_name(Path("02_Jobs/2026-12-19_Contoso_Software-Engineer.md"))
    second = engine.job_pdf_name(Path("02_Jobs/2026-12-19_Contoso_Software-Engineer-2.md"))
    assert first == "2026-12-19_Contoso_Software-Engineer.pdf"
    assert second == "2026-12-19_Contoso_Software-Engineer-2.pdf"
