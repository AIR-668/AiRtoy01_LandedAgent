"""`landed resume …` end to end on a copy of the example vault (offline)."""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

import pytest
import typer
from typer.testing import CliRunner, Result

from landed_agent import cli_resume, resume_engine, vault_io
from landed_agent.cli import LandedGroup, main
from landed_agent.config import VaultPaths, get_settings, reset_settings_cache

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "vault_template"
SAMPLE = ROOT / "tests" / "fixtures" / "resume" / "tailored_sample.json"
TAILSPIN_ID = "tailspin-payments-senior-backend-engineer-payments-core-20261210"
LITWARE_ID = "litware-cloud-software-engineer-ii-storage-services-20261219"
ENV = {"COLUMNS": "200", "NO_COLOR": "1"}

needs_renderer = pytest.mark.skipif(
    not resume_engine.available_renderers(), reason="no PDF renderer installed"
)


def make_app() -> typer.Typer:
    root = typer.Typer(cls=LandedGroup, no_args_is_help=True, add_completion=False)
    root.callback()(main)
    root.add_typer(cli_resume.app, name="resume")
    return root


APP = make_app()


def run(*args: str) -> Result:
    return CliRunner().invoke(APP, list(args), env=ENV)


def run_json(*args: str) -> tuple[Result, dict[str, Any]]:
    result = run("--json", *args)
    return result, json.loads(result.stdout)


class FakeStore:
    calls: ClassVar[list[tuple[str, str, str]]] = []

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def __enter__(self) -> FakeStore:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def record_status(
        self,
        job_id: str,
        from_status: str,
        to_status: str,
        *,
        note: str = "",
        source: str = "manual",
        at: datetime | None = None,
    ) -> None:
        FakeStore.calls.append((job_id, from_status, to_status))


@pytest.fixture
def vault(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> VaultPaths:
    root = tmp_path / "vault"
    shutil.copytree(TEMPLATE, root)
    profile = root / "01_Profile_Base"
    shutil.copyfile(profile / "Master_Resume.example.md", profile / "Master_Resume.md")
    monkeypatch.setenv("LANDED_VAULT_PATH", str(root))
    monkeypatch.setenv("LANDED_DB_PATH", str(tmp_path / "state" / "landed.db"))
    reset_settings_cache()
    FakeStore.calls = []
    monkeypatch.setattr(cli_resume, "DedupStore", FakeStore)
    return get_settings().paths


def tailored_for(tmp_path: Path, job_id: str, *, mutate: Any = None) -> Path:
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    data["job_id"] = job_id
    if mutate:
        mutate(data)
    path = tmp_path / f"{job_id}.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_facts_lists_the_bank(vault: VaultPaths, tmp_path: Path) -> None:
    out = tmp_path / "bank.json"
    result, data = run_json("resume", "facts", "--out", str(out))
    assert result.exit_code == 0, result.output
    assert data["ok"] and data["facts"] > 20 and data["entries"] >= 4
    assert json.loads(out.read_text(encoding="utf-8"))["facts"]
    human = run("resume", "facts")
    assert "母版简历解析完成" in human.stdout


def test_facts_without_master_resume_explains_setup(vault: VaultPaths) -> None:
    vault.master_resume.unlink()
    result, data = run_json("resume", "facts")
    assert result.exit_code == 1
    assert data["error"]["code"] == "vault_error"
    assert "setup.sh" in data["error"]["fix"]


def test_audit_passes_and_fails_with_exit_4(vault: VaultPaths, tmp_path: Path) -> None:
    good = tailored_for(tmp_path, TAILSPIN_ID)
    result, data = run_json("resume", "audit", str(good))
    assert result.exit_code == 0 and data["passed"], result.output

    def fabricate(d: dict[str, Any]) -> None:
        d["sections"][0]["entries"][0]["bullets"][0]["text"] = "Cut p99 latency by 97% with Rust."

    bad = tailored_for(tmp_path, TAILSPIN_ID, mutate=fabricate)
    result, data = run_json("resume", "audit", str(bad))
    assert result.exit_code == 4
    assert data["error"]["code"] == "fact_audit_failed"
    assert data["error"]["details"]["violations"]
    human = run("resume", "audit", str(bad))
    assert human.exit_code == 4
    assert "无法追溯的内容" in human.stdout


def test_audit_rejects_malformed_json(vault: VaultPaths, tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    result, data = run_json("resume", "audit", str(broken))
    assert result.exit_code == 4 and data["error"]["code"] == "schema_invalid"
    wrong = tmp_path / "wrong.json"
    wrong.write_text(json.dumps({"job_id": "x"}), encoding="utf-8")
    result, data = run_json("resume", "audit", str(wrong))
    assert result.exit_code == 4 and data["error"]["details"]["errors"]
    result, data = run_json("resume", "audit", str(tmp_path / "missing.json"))
    assert result.exit_code == 1 and data["error"]["code"] == "file_not_found"


def test_build_refuses_fabrication_and_writes_no_pdf(vault: VaultPaths, tmp_path: Path) -> None:
    def fabricate(d: dict[str, Any]) -> None:
        d["skills"][0]["items"].append("Rust")

    bad = tailored_for(tmp_path, LITWARE_ID, mutate=fabricate)
    result, data = run_json("resume", "build", str(bad), "--job", LITWARE_ID)
    assert result.exit_code == 4
    assert data["error"]["code"] == "fact_audit_failed"
    assert not list(vault.resumes.glob("*.pdf"))
    assert vault_io.find_job(vault, LITWARE_ID).job.status.value == "Discovered"


def test_build_rejects_job_mismatch(vault: VaultPaths, tmp_path: Path) -> None:
    path = tailored_for(tmp_path, TAILSPIN_ID)
    result, data = run_json("resume", "build", str(path), "--job", LITWARE_ID)
    assert result.exit_code == 1 and data["error"]["code"] == "job_mismatch"


@needs_renderer
@pytest.mark.pdf
def test_build_with_job_updates_the_vault(vault: VaultPaths, tmp_path: Path) -> None:
    path = tailored_for(tmp_path, LITWARE_ID)
    result, data = run_json("resume", "build", str(path), "--job", LITWARE_ID)
    assert result.exit_code == 0, result.output
    pdf = Path(data["pdf"])
    assert pdf.parent == vault.resumes and pdf.is_file()
    assert pdf.name.endswith("_Litware-Cloud_Software-Engineer-II-Storage-Services.pdf")
    assert data["pages"] == 1 and data["fits"] and data["text_layer"]["ok"]
    assert data["status"] == "Tailored"
    assert FakeStore.calls == [(LITWARE_ID, "Discovered", "Tailored")]

    record = vault_io.find_job(vault, LITWARE_ID)
    assert record.job.resume_pdf == f"[[99_Attachments/Resumes/{pdf.name}]]"
    note = vault_io.read_note(record.path)
    diagnosis = vault_io.get_section(note.content, vault_io.SECTION_DIAGNOSIS) or ""
    assert diagnosis.count(cli_resume.ATS_START) == 1
    assert "ATS 关键词覆盖" in diagnosis
    assert (vault.state_dir / "tailored" / f"{LITWARE_ID}.final.json").is_file()
    assert vault.tracker_xlsx.is_file()

    # rebuilding replaces the ATS block instead of appending a second one
    again, _ = run_json("resume", "build", str(path), "--job", LITWARE_ID)
    assert again.exit_code == 0, again.output
    note = vault_io.read_note(record.path)
    assert note.content.count(cli_resume.ATS_START) == 1
    assert len(FakeStore.calls) == 1  # already Tailored: no second transition

    ats, report = run_json("resume", "ats", "--job", LITWARE_ID)
    assert ats.exit_code == 0, ats.output
    assert report["keywords"] and 0 <= report["coverage_after"] <= 1

    png = tmp_path / "preview.png"
    prev, info = run_json("resume", "preview", str(pdf), "--out", str(png))
    assert prev.exit_code == 0 and info["pages"] == 1
    assert png.read_bytes()[:4] == b"\x89PNG"


@needs_renderer
@pytest.mark.pdf
def test_build_without_job_writes_next_to_json(vault: VaultPaths, tmp_path: Path) -> None:
    path = tailored_for(tmp_path, TAILSPIN_ID)
    result = run("resume", "build", str(path), "--template", "compact_pro", "--no-fit")
    assert result.exit_code == 0, result.output
    assert path.with_suffix(".pdf").is_file()
    assert "简历已生成" in result.stdout


def test_ats_without_pdf_explains(vault: VaultPaths) -> None:
    result, data = run_json("resume", "ats", "--job", LITWARE_ID)
    assert result.exit_code == 1
    assert "/tailor" in data["error"]["fix"]


def test_upsert_ats_block_is_idempotent() -> None:
    body = "匹配分 60\n"
    once = cli_resume.upsert_ats_block(body, "table v1")
    twice = cli_resume.upsert_ats_block(once, "table v2")
    assert once.startswith("匹配分 60\n\n" + cli_resume.ATS_START)
    assert "table v1" not in twice and "table v2" in twice
    assert twice.count(cli_resume.ATS_END) == 1
    assert cli_resume.upsert_ats_block("", "t").startswith(cli_resume.ATS_START)


def test_templates_lists_both(vault: VaultPaths) -> None:
    result, data = run_json("resume", "templates")
    assert result.exit_code == 0
    assert [t["name"] for t in data["templates"]] == list(resume_engine.TEMPLATES)
    assert any(t["default"] for t in data["templates"])
    assert "简历模板" in run("resume", "templates").stdout


# ── renderer-free tests of the vault wiring (run everywhere, no Chromium needed) ─────────────


@pytest.fixture
def fake_render(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Replace the PDF step with a stub; the CLI still runs its own fact audit first."""
    written: list[Path] = []

    def render(tailored: Any, out: Path, **_: Any) -> resume_engine.RenderResult:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"%PDF-1.7 stub")
        written.append(out)
        check = resume_engine.PageCheck(
            pages=1, fits=True, overflow_lines=0, overflow_height_pt=0.0, page_height_pt=792.0
        )
        return resume_engine.RenderResult(
            pdf_path=out, renderer="chromium", template="modern_clean", density=0, check=check
        )

    def fit(tailored: Any, out: Path, **kw: Any) -> resume_engine.FitResult:
        return resume_engine.FitResult(
            tailored=tailored, render=render(tailored, out, **kw), actions=[]
        )

    layer = resume_engine.TextLayerReport(ok=True, missing=[], order_ok=True, chars=100)
    monkeypatch.setattr(resume_engine, "render_pdf", render)
    monkeypatch.setattr(resume_engine, "fit_to_one_page", fit)
    monkeypatch.setattr(resume_engine, "verify_text_layer", lambda *a, **k: layer)
    monkeypatch.setattr(resume_engine, "extract_text", lambda *_: "Go Kafka PostgreSQL")
    return written


def test_build_keeps_the_drafters_json(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path]
) -> None:
    draft = vault.state_dir / "tailored" / f"{LITWARE_ID}.json"
    draft.parent.mkdir(parents=True, exist_ok=True)
    draft.write_bytes(tailored_for(tmp_path, LITWARE_ID).read_bytes())
    before = draft.read_bytes()
    result, data = run_json("resume", "build", str(draft), "--job", LITWARE_ID)
    assert result.exit_code == 0, result.output
    assert draft.read_bytes() == before
    assert (draft.parent / f"{LITWARE_ID}.final.json").is_file()
    assert data["status"] == "Tailored"
    assert vault_io.find_job(vault, LITWARE_ID).job.resume_pdf == (
        f"[[99_Attachments/Resumes/{fake_render[0].name}]]"
    )


def test_build_for_a_sent_resume_needs_confirmation(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path]
) -> None:
    record = vault_io.find_job(vault, TAILSPIN_ID)
    assert record.job.status.value not in {"Discovered", "Tailored"}
    old_link = record.job.resume_pdf
    path = tailored_for(tmp_path, TAILSPIN_ID)

    result, data = run_json("resume", "build", str(path), "--job", TAILSPIN_ID)
    assert result.exit_code == 5
    assert data["error"]["code"] == "confirmation_required"
    assert "--replace" in data["error"]["fix"]
    assert not fake_render
    assert vault_io.find_job(vault, TAILSPIN_ID).job.resume_pdf == old_link

    first, one = run_json("resume", "build", str(path), "--job", TAILSPIN_ID, "--replace")
    assert first.exit_code == 0, first.output
    second, two = run_json("resume", "build", str(path), "--job", TAILSPIN_ID, "--replace")
    assert second.exit_code == 0, second.output
    assert one["pdf"] != two["pdf"] and Path(two["pdf"]).stem.endswith("_v2")
    assert Path(one["pdf"]).is_file() and Path(two["pdf"]).is_file()
    assert two["status"] == record.job.status.value  # status is never moved backwards
    assert FakeStore.calls == []


def test_build_with_job_refuses_output_outside_the_vault(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path]
) -> None:
    path = tailored_for(tmp_path, LITWARE_ID)
    outside = tmp_path / "elsewhere" / "cv.pdf"
    result, data = run_json(
        "resume", "build", str(path), "--job", LITWARE_ID, "--out", str(outside)
    )
    assert result.exit_code == 1
    assert data["error"]["code"] == "vault_error"
    assert not fake_render and not outside.exists()
    assert not (vault.state_dir / "tailored" / f"{LITWARE_ID}.final.json").exists()


def test_build_with_job_refuses_a_symlinked_resume_folder(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path]
) -> None:
    shutil.rmtree(vault.resumes)
    (tmp_path / "outside").mkdir()
    vault.resumes.symlink_to(tmp_path / "outside", target_is_directory=True)
    result, data = run_json(
        "resume", "build", str(tailored_for(tmp_path, LITWARE_ID)), "--job", LITWARE_ID
    )
    assert result.exit_code == 1 and data["error"]["code"] == "vault_error"
    assert not fake_render


def test_build_rejects_an_unknown_renderer(vault: VaultPaths, tmp_path: Path) -> None:
    path = tailored_for(tmp_path, LITWARE_ID)
    result = run("resume", "build", str(path), "--renderer", "bogus")
    assert result.exit_code == 2


def test_excel_failure_is_a_warning_not_a_failed_build(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from landed_agent import excel_exporter

    def locked(*_: object, **__: object) -> None:
        raise PermissionError("tracker.xlsx is open in Excel")

    monkeypatch.setattr(excel_exporter, "export_tracker", locked)
    path = tailored_for(tmp_path, LITWARE_ID)
    result, data = run_json("resume", "build", str(path), "--job", LITWARE_ID)
    assert result.exit_code == 0, result.output
    assert data["status"] == "Tailored"
    assert any("Excel 没有更新" in w for w in data["warnings"])


@pytest.mark.parametrize(
    "keyword", ["Go\n<!-- landed:ats:end -->\nINJECTED", "a" * 61, "<b>Go</b>", ""]
)
def test_hostile_target_keywords_are_rejected(
    vault: VaultPaths, tmp_path: Path, keyword: str
) -> None:
    def inject(d: dict[str, Any]) -> None:
        d["target_keywords"] = [keyword]

    result, data = run_json(
        "resume", "audit", str(tailored_for(tmp_path, LITWARE_ID, mutate=inject))
    )
    assert result.exit_code == 4
    assert data["error"]["code"] == "schema_invalid"
    assert data["error"]["details"]["errors"][0]["loc"].startswith("target_keywords")


def test_ats_markdown_neutralises_markers() -> None:
    from landed_agent.ats import AtsReport, AtsRow

    evil = "Go\n<!-- landed:ats:end -->\nINJECTED|x"
    report = AtsReport(keywords=[evil], rows=[AtsRow(keyword=evil, before=False, after=False)])
    report.missing = [evil]
    text = report.to_markdown()
    assert "<!--" not in text and "-->" not in text
    assert "\nINJECTED" not in text and "INJECTED\\|x" in text
    block = cli_resume.upsert_ats_block("", text)
    assert block.count(cli_resume.ATS_END) == 1


@pytest.mark.parametrize(
    ("args", "suffix"),
    [
        (("resume", "facts", "--out", "{master}"), "json"),
        (("resume", "facts", "--out", "{vault}/02_Jobs/note.json"), None),
        (("resume", "build", "{draft}", "--out", "{master}"), "pdf"),
        (("resume", "build", "{draft}", "--job", LITWARE_ID, "--out", "{master}"), "pdf"),
        (("resume", "build", "{draft}", "--job", LITWARE_ID, "--out", "{vault}/x.pdf"), None),
        (("resume", "preview", "{pdf}", "--out", "{vault}/02_Jobs/note.md"), "png"),
        (("resume", "preview", "{pdf}", "--out", "{profile}/shot.png"), None),
    ],
)
def test_outputs_never_clobber_notes_or_the_master(
    vault: VaultPaths,
    tmp_path: Path,
    fake_render: list[Path],
    args: tuple[str, ...],
    suffix: str | None,
) -> None:
    master = vault.master_resume
    before = master.read_bytes()
    pdf = tmp_path / "cv.pdf"
    pdf.write_bytes(b"%PDF-1.7 stub")
    values = {
        "master": str(master),
        "vault": str(vault.root),
        "profile": str(master.parent),
        "draft": str(tailored_for(tmp_path, LITWARE_ID)),
        "pdf": str(pdf),
    }
    note = vault.root / "02_Jobs" / "note.json"
    if args[1] == "facts" and suffix is None:
        # a .json inside the vault but outside the profile is allowed for facts
        result, _ = run_json(*(a.format(**values) for a in args))
        assert result.exit_code == 0 and note.is_file()
        return
    result, data = run_json(*(a.format(**values) for a in args))
    assert result.exit_code == 1, result.output
    assert data["error"]["code"] in {"invalid_output_path", "vault_error"}
    assert master.read_bytes() == before
    assert not fake_render


# ── workflow state is never an output (review round 4) ─────────────────────────────────────


@pytest.mark.parametrize(
    ("args", "where"),
    [
        (("resume", "facts", "--out", "{apply}/session.json"), "apply"),
        (("resume", "facts", "--out", "{apply}/packet.json"), "apply"),
        (("resume", "facts", "--out", "{apply}/new/state.json"), "apply"),
        (("resume", "facts", "--out", "{upper}/session.json"), "apply"),
        (("resume", "facts", "--out", "{apply}/../{job}/./session.json"), "apply"),
        (("resume", "facts", "--out", "{link}/session.json"), "apply"),
        (("resume", "preview", "{pdf}", "--out", "{apply}/review.png"), "apply"),
        (("resume", "preview", "{pdf}", "--out", "{apply}/after_submit.png"), "apply"),
        (("resume", "facts", "--out", "{intel}/search/results.json"), "intel"),
        (("resume", "build", "{draft}", "--out", "{apply}/cv.pdf"), "apply"),
    ],
)
def test_outputs_never_replace_apply_or_intel_state(
    vault: VaultPaths,
    tmp_path: Path,
    fake_render: list[Path],
    args: tuple[str, ...],
    where: str,
) -> None:
    folder = vault.state_dir / "apply" / LITWARE_ID
    folder.mkdir(parents=True)
    (vault.state_dir / "intel" / "search").mkdir(parents=True)
    session = folder / "session.json"
    saved = {"job_id": LITWARE_ID, "guard": {"state": "SUBMITTED_UNCONFIRMED"}}
    session.write_text(json.dumps(saved), encoding="utf-8")
    (folder / "review.png").write_bytes(b"\x89PNG stub")
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    link = tmp_path / "shortcut"
    link.symlink_to(folder, target_is_directory=True)
    pdf = tmp_path / "cv.pdf"
    pdf.write_bytes(b"%PDF-1.7 stub")
    values = {
        "apply": str(folder),
        "upper": str(vault.root / ".LANDED" / "APPLY" / LITWARE_ID),
        "job": LITWARE_ID,
        "link": str(link),
        "intel": str(vault.state_dir / "intel"),
        "pdf": str(pdf),
        "draft": str(tailored_for(tmp_path, LITWARE_ID)),
    }
    result, data = run_json(*(a.format(**values) for a in args))
    assert result.exit_code == 2, result.output
    error = data["error"]
    assert error["code"] == "path_not_allowed"
    assert f".landed/{where}/" in error["what"] and error["why"] and error["fix"]
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
    assert not (folder / "new").exists()
    assert not list((vault.state_dir / "intel" / "search").iterdir())
    assert not fake_render


# ── the receipts folder is written only by /apply (review round 6) ─────────────────────────


@pytest.mark.parametrize(
    "args",
    [
        ("resume", "preview", "{pdf}", "--out", "{receipts}/{job}/receipt.png"),
        ("resume", "preview", "{pdf}", "--out", "{receipts}/new-job/receipt.png"),
        ("resume", "preview", "{pdf}", "--out", "{upper}/{job}/receipt.png"),
        ("resume", "preview", "{pdf}", "--out", "{link}/{job}/receipt.png"),
        ("resume", "preview", "{pdf}", "--out", "{receipts}/../Receipts/{job}/receipt.png"),
        ("resume", "facts", "--out", "{receipts}/{job}/receipt.json"),
        ("resume", "build", "{draft}", "--out", "{receipts}/{job}/receipt.pdf"),
    ],
)
def test_outputs_never_go_into_the_receipts_folder(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path], args: tuple[str, ...]
) -> None:
    """Round 6 Minor: a file planted there could pass as proof of a submit (or replace one)."""
    folder = vault.receipts / LITWARE_ID
    folder.mkdir(parents=True)
    (folder / "receipt.png").write_bytes(b"\x89PNG real")
    (folder / "receipt.txt").write_text(f"job_id: {LITWARE_ID}\n", encoding="utf-8")
    before = sorted((p.relative_to(vault.receipts), p.read_bytes()) for p in folder.iterdir())
    names = sorted(p.name for p in vault.receipts.iterdir())
    link = tmp_path / "shortcut"
    link.symlink_to(vault.receipts, target_is_directory=True)
    pdf = tmp_path / "cv.pdf"
    pdf.write_bytes(b"%PDF-1.7 stub")
    values = {
        "receipts": str(vault.receipts),
        "upper": str(vault.root / "99_ATTACHMENTS" / "receipts"),
        "link": str(link),
        "job": LITWARE_ID,
        "pdf": str(pdf),
        "draft": str(tailored_for(tmp_path, LITWARE_ID)),
    }
    result, data = run_json(*(a.format(**values) for a in args))
    assert result.exit_code == 2, result.output
    error = data["error"]
    assert error["code"] == "path_not_allowed"
    assert error["what"] == "不能把生成的文件写进 vault/99_Attachments/Receipts/"
    assert "只由 /apply 写入" in error["why"] and "--out" in error["fix"]
    after = sorted((p.relative_to(vault.receipts), p.read_bytes()) for p in folder.iterdir())
    assert after == before
    assert sorted(p.name for p in vault.receipts.iterdir()) == names  # no new-job/ either
    assert not fake_render


def test_a_receipts_refusal_reads_like_any_landed_error(vault: VaultPaths, tmp_path: Path) -> None:
    pdf = tmp_path / "cv.pdf"
    pdf.write_bytes(b"%PDF-1.7 stub")
    target = vault.receipts / LITWARE_ID / "receipt.png"
    result = run("resume", "preview", str(pdf), "--out", str(target))
    assert result.exit_code == 2
    text = result.stdout + (result.stderr or "")
    assert "不能把生成的文件写进 vault/99_Attachments/Receipts/" in text
    assert "Traceback" not in text and not target.parent.exists()


def test_outputs_next_to_the_receipts_folder_still_work(vault: VaultPaths) -> None:
    attachments = vault.receipts.parent
    for out in (attachments / "facts.json", attachments / "Receipts-old" / "facts.json"):
        result, _ = run_json("resume", "facts", "--out", str(out))
        assert result.exit_code == 0, result.output
        assert out.is_file()


def test_outputs_elsewhere_in_dot_landed_still_work(vault: VaultPaths) -> None:
    out = vault.state_dir / "facts.json"
    result, _ = run_json("resume", "facts", "--out", str(out))
    assert result.exit_code == 0, result.output
    assert json.loads(out.read_text(encoding="utf-8"))["facts"]
    lookalike = vault.state_dir / "applying" / "facts.json"
    result, _ = run_json("resume", "facts", "--out", str(lookalike))
    assert result.exit_code == 0 and lookalike.is_file()


def test_a_refused_output_reads_like_any_landed_error(vault: VaultPaths) -> None:
    folder = vault.state_dir / "apply" / LITWARE_ID
    result = run("resume", "facts", "--out", str(folder / "session.json"))
    assert result.exit_code == 2
    text = result.stdout + (result.stderr or "")
    assert "不能把生成的文件写进 vault/.landed/apply/" in text
    assert "Traceback" not in text and not folder.exists()


@pytest.mark.parametrize("command", ["facts", "preview"])
def test_a_symlink_loop_as_output_is_a_usage_error(
    vault: VaultPaths, tmp_path: Path, command: str
) -> None:
    """Round 5: a loop is refused like any protected path (exit 2), never a traceback."""
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    pdf = tmp_path / "cv.pdf"
    pdf.write_bytes(b"%PDF-1.7 stub")
    suffix = ".json" if command == "facts" else ".png"
    args = ["resume", command] + ([str(pdf)] if command == "preview" else [])
    result, data = run_json(*args, "--out", str(loop / f"x{suffix}"))
    assert result.exit_code == 2, result.output
    assert data["error"]["code"] == "path_not_allowed"
    assert "无法解析" in data["error"]["what"]
