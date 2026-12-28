"""`landed resume …` end to end on a copy of the example vault (offline)."""

from __future__ import annotations

import json
import shlex
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

import pytest
import typer
from openpyxl import load_workbook
from typer.testing import CliRunner, Result

from landed_agent import board, cli_resume, resume_engine, vault_io
from landed_agent.cli import LandedGroup, main
from landed_agent.config import VaultPaths, get_settings, reset_settings_cache
from landed_agent.excel_exporter import COLUMNS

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
    out = vault.state_dir / "resume" / "bank.json"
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
    assert "无法追溯的内容" in human.stderr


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

    png = vault.state_dir / "preview.png"
    prev, info = run_json("resume", "preview", str(pdf), "--out", str(png))
    assert prev.exit_code == 0 and info["pages"] == 1
    assert png.read_bytes()[:4] == b"\x89PNG"


@needs_renderer
@pytest.mark.pdf
def test_build_without_job_writes_next_to_json(vault: VaultPaths, tmp_path: Path) -> None:
    draft = tailored_for(tmp_path, TAILSPIN_ID)
    path = vault.state_dir / "tailored" / draft.name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(draft.read_bytes())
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
    assert result.exit_code == 2
    assert data["error"]["code"] == "path_not_allowed"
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
    assert result.exit_code == 2 and data["error"]["code"] == "path_not_allowed"
    assert "符号链接" in data["error"]["why"]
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
    assert data["excel_refreshed"] is False and data["excel_warning"].startswith("Excel 没有更新")
    assert data["board_refreshed"] is True  # the board does not depend on the tracker


def test_build_with_job_refreshes_the_board_and_the_tracker(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path]
) -> None:
    result, data = run_json(
        "resume", "build", str(tailored_for(tmp_path, LITWARE_ID)), "--job", LITWARE_ID
    )
    assert result.exit_code == 0, result.output
    assert data["board_refreshed"] is True and data["excel_refreshed"] is True
    assert data["board_warning"] is None and data["excel_warning"] is None
    record = vault_io.find_job(vault, LITWARE_ID)
    board_text = board.board_path(vault).read_text(encoding="utf-8")
    tailored_lane = board_text.split(f"## {board.lane_title(record.job.status)}\n", 1)[1]
    assert board.card_line(record) in tailored_lane.split("\n## ", 1)[0]
    sheet = load_workbook(vault.tracker_xlsx, read_only=True)["岗位总表"]
    status_col = [spec.key for spec in COLUMNS].index("status")
    rows = [row for row in sheet.iter_rows(values_only=True) if LITWARE_ID in row]
    assert [row[status_col] for row in rows] == ["Tailored"]


def own_master(vault: VaultPaths) -> None:
    """The user replaced the example résumé (here: an address of their own, still fictional)."""
    text = vault.master_resume.read_text(encoding="utf-8")
    vault.master_resume.write_text(text.replace("@example.com", "@example.org"), encoding="utf-8")


EXAMPLE_WARNING = (
    "Master_Resume.md 仍是示例内容（虚构候选人）：简历和评分用的是示例里虚构候选人的经历"
)


def test_facts_warn_while_the_master_is_the_example(vault: VaultPaths) -> None:
    result, data = run_json("resume", "facts")
    assert result.exit_code == 0, result.output  # a warning, never an error
    assert data["example_resume"] is True
    assert data["warnings"][0].startswith(EXAMPLE_WARNING)
    assert "换成你自己的经历和事实" in data["warnings"][0]
    human = run("resume", "facts").stdout
    assert EXAMPLE_WARNING in human and "`01_Profile_Base/Master_Resume.md`" in human

    own_master(vault)
    result, data = run_json("resume", "facts")
    assert result.exit_code == 0 and data["example_resume"] is False
    assert not any("Master_Resume.md" in w for w in data["warnings"])
    assert EXAMPLE_WARNING not in run("resume", "facts").stdout


@pytest.mark.parametrize("own", [False, True])
def test_build_warns_while_the_master_is_the_example(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path], own: bool
) -> None:
    def own_contact(d: dict[str, Any]) -> None:  # contact lines are copied from the master
        d["contact"]["email"] = d["contact"]["email"].replace("@example.com", "@example.org")

    if own:
        own_master(vault)
    path = tailored_for(tmp_path, LITWARE_ID, mutate=own_contact if own else None)
    result, data = run_json("resume", "build", str(path), "--job", LITWARE_ID)
    assert result.exit_code == 0, result.output
    assert data["status"] == "Tailored" and data["example_resume"] is not own
    assert any(w.startswith(EXAMPLE_WARNING) for w in data["warnings"]) is not own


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


SUFFIX, OUTSIDE, PROFILE = "invalid_output_path", "path_not_allowed", "vault_error"


@pytest.mark.parametrize(
    ("args", "code"),
    [
        (("resume", "facts", "--out", "{master}"), SUFFIX),
        (("resume", "facts", "--out", "{vault}/02_Jobs/note.json"), OUTSIDE),
        (("resume", "build", "{draft}", "--out", "{master}"), SUFFIX),
        (("resume", "build", "{draft}", "--job", "{job}", "--out", "{master}"), SUFFIX),
        (("resume", "build", "{draft}", "--job", "{job}", "--out", "{vault}/x.pdf"), OUTSIDE),
        (("resume", "preview", "{pdf}", "--out", "{vault}/02_Jobs/note.md"), SUFFIX),
        (("resume", "preview", "{pdf}", "--out", "{profile}/shot.png"), PROFILE),
        (("resume", "preview", "{pdf}", "--out", "{vault}/02_Jobs/shot.png"), OUTSIDE),
    ],
)
def test_outputs_never_clobber_notes_or_the_master(
    vault: VaultPaths,
    tmp_path: Path,
    fake_render: list[Path],
    args: tuple[str, ...],
    code: str,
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
        "job": LITWARE_ID,
    }
    result, data = run_json(*(a.format(**values) for a in args))
    assert result.exit_code == (2 if code == OUTSIDE else 1), result.output
    assert data["error"]["code"] == code
    assert master.read_bytes() == before
    assert not fake_render
    assert not (vault.root / "02_Jobs" / "note.json").exists()


# ── workflow state is never an output (review round 4) ─────────────────────────────────────


@pytest.mark.parametrize(
    ("args", "where"),
    [
        (("resume", "facts", "--out", "{apply}/session.json"), "apply"),
        (("resume", "facts", "--out", "{apply}/packet.json"), "apply"),
        (("resume", "facts", "--out", "{apply}/new/state.json"), "apply"),
        (("resume", "facts", "--out", "{upper}/session.json"), "apply"),
        (("resume", "facts", "--out", "{apply}/./session.json"), "apply"),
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
    # the fix names this command's own folders, never "outside the vault" (scout's wording)
    assert "vault 之外" not in error["fix"]
    filename = {"facts": "facts.json", "preview": "x.png", "build": "x.pdf"}[args[1]]
    assert f"例如 `--out {vault_io.cli_path(vault.state_dir / filename)}`" in error["fix"]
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
        ("resume", "preview", "{pdf}", "--out", "{receipts}/./{job}/receipt.png"),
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
    assert "vault 之外" not in error["fix"]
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


def test_outputs_next_to_the_receipts_folder_are_refused_as_outside(vault: VaultPaths) -> None:
    """Next to Receipts/ is not Receipts/ (no receipts message), but it is not an output folder."""
    attachments = vault.receipts.parent
    for out in (attachments / "facts.json", attachments / "Receipts-old" / "facts.json"):
        result, data = run_json("resume", "facts", "--out", str(out))
        assert result.exit_code == 2, result.output
        assert (
            data["error"]["what"]
            == f"输出文件只能放在 vault/.landed/resume/ 或 vault/.landed/facts*.json 里：{out.name}"
        )
        assert not out.exists()


@pytest.mark.parametrize(
    ("args", "folders"),
    [
        (("resume", "facts"), "vault/.landed/resume/ 或 vault/.landed/facts*.json"),
        (("resume", "build", "{draft}"), "vault/99_Attachments/Resumes/ 或 vault/.landed/"),
        (("resume", "preview", "{pdf}"), "vault/99_Attachments/Resumes/ 或 vault/.landed/"),
    ],
    ids=["facts", "build", "preview"],
)
def test_a_refused_profile_output_names_the_allowed_folders(
    vault: VaultPaths,
    tmp_path: Path,
    fake_render: list[Path],
    args: tuple[str, ...],
    folders: str,
) -> None:
    """01_Profile_Base/ is refused with the same fix as any other wrong place: only the command's
    own folders, never 「vault 之外」."""
    pdf = tmp_path / "cv.pdf"
    pdf.write_bytes(b"%PDF-1.7 stub")
    values = {"pdf": str(pdf), "draft": str(tailored_for(tmp_path, LITWARE_ID))}
    suffix = {"facts": ".json", "build": ".pdf", "preview": ".png"}[args[1]]
    out = vault.master_resume.parent / f"generated{suffix}"
    result, data = run_json(*(a.format(**values) for a in args), "--out", str(out))
    assert result.exit_code == 1, result.output  # a VaultError, as before
    error = data["error"]
    assert error["what"] == "不能把生成的文件写进 01_Profile_Base/"
    name = "facts.json" if args[1] == "facts" else f"x{suffix}"
    drop = (
        "或去掉 --out，只在终端列出事实、不写文件"
        if args[1] == "facts"
        else "或去掉 --out 用默认位置"
    )
    example = vault_io.cli_path(vault.state_dir / name)
    assert error["fix"] == f"换成 {folders}，例如 `--out {example}`；{drop}。"
    assert "vault 之外" not in error["fix"]
    assert not out.exists() and not fake_render


def test_outputs_elsewhere_in_dot_landed_still_work(vault: VaultPaths) -> None:
    out = vault.state_dir / "facts.json"
    result, _ = run_json("resume", "facts", "--out", str(out))
    assert result.exit_code == 0, result.output
    assert json.loads(out.read_text(encoding="utf-8"))["facts"]
    lookalike = vault.state_dir / "resume" / "applying" / "facts.json"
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
    loop.symlink_to(loop, target_is_directory=True)
    pdf = tmp_path / "cv.pdf"
    pdf.write_bytes(b"%PDF-1.7 stub")
    suffix = ".json" if command == "facts" else ".png"
    args = ["resume", command] + ([str(pdf)] if command == "preview" else [])
    result, data = run_json(*args, "--out", str(loop / f"x{suffix}"))
    assert result.exit_code == 2, result.output
    assert data["error"]["code"] == "path_not_allowed"
    assert "无法解析" in data["error"]["what"]


# ── review round s9: confined outputs, one PDF per job, coverage, audit list, overflow ────────

LITWARE_NOTE = "2026-12-19_Litware-Cloud_Software-Engineer-II-Storage-Services"
WOODGROVE_ID = "woodgrove-bank-senior-software-engineer-core-banking-20261215"


def run_at(columns: int, *args: str) -> Result:
    return CliRunner().invoke(APP, list(args), env={"COLUMNS": str(columns), "NO_COLOR": "1"})


def test_facts_out_never_replaces_a_file_outside_the_vault(
    vault: VaultPaths, tmp_path: Path
) -> None:
    """`resume` is pre-approved for the agent: `--out` must not reach ~/.claude/settings.json."""
    settings = tmp_path / "home" / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"permissions": {"allow": []}}', encoding="utf-8")
    before = settings.read_bytes()
    result, data = run_json("resume", "facts", "--out", str(settings))
    assert result.exit_code == 2, result.output
    assert data["error"]["code"] == "path_not_allowed"
    assert (
        data["error"]["what"]
        == "输出文件只能放在 vault/.landed/resume/ 或 vault/.landed/facts*.json 里：settings.json"
    )
    example = vault_io.cli_path(vault.state_dir / "facts.json")
    assert f"`--out {example}`；或去掉 --out，只在终端列出事实、不写文件。" in data["error"]["fix"]
    assert "默认位置" not in data["error"]["fix"]  # `facts` without --out writes no file
    assert settings.read_bytes() == before

    human = run("resume", "facts", "--out", str(settings))
    assert human.exit_code == 2
    assert "vault/.landed/resume/" in human.stderr and "为什么" in human.stderr


@pytest.mark.parametrize(
    "where",
    [
        "{tmp}/bank.json",
        "{vault}/bank.json",
        "{vault}/99_Attachments/Resumes/bank.json",
        "{vault}/.landed/bank.json",  # .landed/ itself holds other state
        "{vault}/.landed/tailored/" + LITWARE_ID + ".json",  # another job's draft
        "{vault}/.landed/scout/facts.json",
    ],
)
def test_facts_out_is_confined_to_its_own_files(
    vault: VaultPaths, tmp_path: Path, where: str
) -> None:
    out = Path(where.format(tmp=tmp_path, vault=vault.root))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text('{"keep": true}', encoding="utf-8")
    result, data = run_json("resume", "facts", "--out", str(out))
    assert result.exit_code == 2, result.output
    assert data["error"]["code"] == "path_not_allowed"
    assert data["error"]["details"]["allowed"] == [
        "vault/.landed/resume/",
        "vault/.landed/facts*.json",
    ]
    assert out.read_text(encoding="utf-8") == '{"keep": true}'


@pytest.mark.parametrize("name", ["facts.json", "resume/facts.json", "facts-2026-12-19.json"])
def test_facts_out_into_its_own_files_works(vault: VaultPaths, name: str) -> None:
    out = vault.state_dir / name
    result, _ = run_json("resume", "facts", "--out", str(out))
    assert result.exit_code == 0, result.output
    assert json.loads(out.read_text(encoding="utf-8"))["facts"]


def test_the_out_example_is_typed_from_the_current_folder(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review: the example was always `vault/.landed/x.pdf`, which only works from the vault's
    parent folder; it is now relative to the current folder (absolute when the vault is not
    below it), and the default-location fix names the allowed folders."""
    draft = tailored_for(tmp_path, TAILSPIN_ID)
    monkeypatch.chdir(tmp_path)  # the vault is tmp_path/vault
    _result, data = run_json("resume", "build", str(draft))
    assert data["error"]["fix"] == (
        "默认位置在输入文件旁边，不在 vault/99_Attachments/Resumes/ 或 vault/.landed/ 里："
        "用 `--out vault/.landed/x.pdf` 指定输出位置。"
    )
    monkeypatch.chdir(vault.root / "02_Jobs")
    _result, data = run_json("resume", "build", str(draft))
    expected = shlex.quote(str(vault.state_dir.resolve() / "x.pdf"))
    assert f"`--out {expected}`" in data["error"]["fix"]
    assert not fake_render


def test_facts_out_relative_to_the_vault_still_works(
    vault: VaultPaths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)  # the vault is tmp_path/vault
    result, _ = run_json("resume", "facts", "--out", "vault/.landed/facts.json")
    assert result.exit_code == 0, result.output
    assert json.loads((vault.state_dir / "facts.json").read_text(encoding="utf-8"))["facts"]


@pytest.fixture
def fake_preview(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    written: list[Path] = []

    def preview(pdf: Path, out: Path, *, page: int = 0, scale: float = 2.0) -> Path:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"\x89PNG stub")
        written.append(out)
        return out

    check = resume_engine.PageCheck(
        pages=1, fits=True, overflow_lines=0, overflow_height_pt=0.0, page_height_pt=792.0
    )
    monkeypatch.setattr(resume_engine, "preview_png", preview)
    monkeypatch.setattr(resume_engine, "check_pages", lambda *_: check)
    return written


def test_preview_out_is_confined(
    vault: VaultPaths, tmp_path: Path, fake_preview: list[Path]
) -> None:
    outside_pdf = tmp_path / "cv.pdf"
    outside_pdf.write_bytes(b"%PDF-1.7 stub")
    result, data = run_json("resume", "preview", str(outside_pdf), "--out", str(tmp_path / "a.png"))
    assert result.exit_code == 2 and data["error"]["code"] == "path_not_allowed"
    assert data["error"]["details"]["allowed"] == [
        "vault/99_Attachments/Resumes/",
        "vault/.landed/",
    ]
    # the default (next to a PDF outside the vault) is refused too, with a fix that works
    result, data = run_json("resume", "preview", str(outside_pdf))
    assert result.exit_code == 2 and data["error"]["code"] == "path_not_allowed"
    assert data["error"]["fix"] == (
        "默认位置在输入文件旁边，不在 vault/99_Attachments/Resumes/ 或 vault/.landed/ 里："
        f"用 `--out {vault_io.cli_path(vault.state_dir / 'x.png')}` 指定输出位置。"
    )
    assert "去掉 --out" not in data["error"]["fix"]
    assert not fake_preview and not outside_pdf.with_suffix(".png").exists()

    shot = vault.state_dir / "shot.png"
    result, _ = run_json("resume", "preview", str(outside_pdf), "--out", str(shot))
    assert result.exit_code == 0, result.output
    vault.resumes.mkdir(parents=True, exist_ok=True)
    inside = vault.resumes / "cv.pdf"
    inside.write_bytes(b"%PDF-1.7 stub")
    result, data = run_json("resume", "preview", str(inside))
    assert result.exit_code == 0, result.output
    assert fake_preview == [shot, inside.with_suffix(".png")]


def test_build_out_is_confined(vault: VaultPaths, tmp_path: Path, fake_render: list[Path]) -> None:
    draft = tailored_for(tmp_path, TAILSPIN_ID)
    result, data = run_json("resume", "build", str(draft), "--out", str(tmp_path / "cv.pdf"))
    assert result.exit_code == 2 and data["error"]["code"] == "path_not_allowed"
    result, data = run_json("resume", "build", str(draft))  # default: next to an outside draft
    example = vault_io.cli_path(vault.state_dir / "x.pdf")
    assert result.exit_code == 2 and f"--out {example}`" in data["error"]["fix"]
    assert not fake_render
    for out in (vault.state_dir / "cv.pdf", vault.resumes / "cv.pdf"):
        result, data = run_json("resume", "build", str(draft), "--out", str(out))
        assert result.exit_code == 0, result.output
        assert Path(data["pdf"]) == out
    assert fake_render == [vault.state_dir / "cv.pdf", vault.resumes / "cv.pdf"]


def _second_litware(vault: VaultPaths) -> str:
    """A second Litware job of the same day: the vault names its note ``…-2.md``."""
    note = vault.root / "02_Jobs" / f"{LITWARE_NOTE}.md"
    twin_id = f"{LITWARE_ID}-2"
    text = note.read_text(encoding="utf-8").replace(LITWARE_ID, twin_id)
    (note.parent / f"{LITWARE_NOTE}-2.md").write_text(text, encoding="utf-8")
    return twin_id


def test_two_jobs_of_one_day_get_their_own_pdf(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path]
) -> None:
    twin_id = _second_litware(vault)
    first, one = run_json(
        "resume", "build", str(tailored_for(tmp_path, LITWARE_ID)), "--job", LITWARE_ID
    )
    assert first.exit_code == 0, first.output
    second, two = run_json(
        "resume", "build", str(tailored_for(tmp_path, twin_id)), "--job", twin_id
    )
    assert second.exit_code == 0, second.output
    assert Path(one["pdf"]) == vault.resumes / f"{LITWARE_NOTE}.pdf"
    assert Path(two["pdf"]) == vault.resumes / f"{LITWARE_NOTE}-2.pdf"
    assert vault_io.find_job(vault, LITWARE_ID).job.resume_pdf == (
        f"[[99_Attachments/Resumes/{LITWARE_NOTE}.pdf]]"
    )
    assert vault_io.find_job(vault, twin_id).job.resume_pdf == (
        f"[[99_Attachments/Resumes/{LITWARE_NOTE}-2.pdf]]"
    )


def test_build_never_overwrites_another_jobs_pdf(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path]
) -> None:
    # Woodgrove (Tailored) already links its résumé; Litware (Discovered) must not replace it
    vault.resumes.mkdir(parents=True, exist_ok=True)
    woodgrove = vault_io.find_job(vault, WOODGROVE_ID)
    theirs = vault.root / wikilink_path(woodgrove.job.resume_pdf)
    theirs.write_bytes(b"%PDF-1.7 woodgrove")
    draft = str(tailored_for(tmp_path, LITWARE_ID))

    result, data = run_json("resume", "build", draft, "--job", LITWARE_ID, "--out", str(theirs))
    assert result.exit_code == 1, result.output
    assert data["error"]["code"] == "vault_error"
    assert data["error"]["details"]["owner"] == WOODGROVE_ID
    assert theirs.read_bytes() == b"%PDF-1.7 woodgrove" and not fake_render

    # a note pointing at the name Litware would use by default (older naming): a _v2 file
    note = woodgrove.path.read_text(encoding="utf-8")
    woodgrove.path.write_text(note.replace(theirs.name, f"{LITWARE_NOTE}.pdf"), encoding="utf-8")
    taken = vault.resumes / f"{LITWARE_NOTE}.pdf"
    taken.write_bytes(b"%PDF-1.7 woodgrove")
    result, data = run_json("resume", "build", draft, "--job", LITWARE_ID)
    assert result.exit_code == 0, result.output
    assert Path(data["pdf"]) == vault.resumes / f"{LITWARE_NOTE}_v2.pdf"
    assert taken.read_bytes() == b"%PDF-1.7 woodgrove"


def wikilink_path(link: str | None) -> str:
    assert link
    return link.removeprefix("[[").removesuffix("]]")


def test_every_coverage_figure_uses_one_half_up_formatter(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """5/8 before and 3/8 after: the table, the note and `resume ats` all say 63% → 38%."""
    eight = ["Go", "Kafka", "PostgreSQL", "Java", "Raft", "Rust", "C++", "Paxos"]
    monkeypatch.setattr(cli_resume, "extract_keywords", lambda *_, **__: list(eight))
    draft = str(tailored_for(tmp_path, LITWARE_ID))
    built = run("resume", "build", draft, "--job", LITWARE_ID)
    assert built.exit_code == 0, built.output
    assert "ATS 关键词覆盖  63% → 38%" in built.stdout
    note = vault_io.read_note(vault_io.find_job(vault, LITWARE_ID).path).content
    assert "覆盖率 63% → 38%" in note
    ats = run("resume", "ats", "--job", LITWARE_ID)
    assert "ATS 关键词覆盖  63% → 38%" in ats.stdout
    assert "62%" not in built.stdout + note + ats.stdout


def test_ats_uses_the_keyword_set_of_build(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path]
) -> None:
    draft = str(tailored_for(tmp_path, LITWARE_ID))
    built, data = run_json("resume", "build", draft, "--job", LITWARE_ID)
    assert built.exit_code == 0, built.output
    ats, report = run_json("resume", "ats", "--job", LITWARE_ID)
    assert ats.exit_code == 0, ats.output
    assert report["keywords"] == data["ats"]["keywords"]
    assert {"retries", "design reviews"} <= set(report["keywords"])  # the draft's target words
    assert report["coverage_after"] == data["ats"]["coverage_after"]


def test_a_coverage_drop_is_a_warning(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path]
) -> None:
    draft = str(tailored_for(tmp_path, LITWARE_ID))
    built, data = run_json("resume", "build", draft, "--job", LITWARE_ID)
    assert built.exit_code == 0, built.output
    assert data["ats"]["lost"] and "Java" in data["ats"]["lost"]
    assert any(w.startswith("ATS 关键词覆盖率下降：67% → 17%") for w in data["warnings"])
    human = run("resume", "build", draft, "--job", LITWARE_ID)
    assert "! ATS 关键词覆盖率下降：67% → 17%（定制后少了 " in human.stdout
    note = vault_io.read_note(vault_io.find_job(vault, LITWARE_ID).path).content
    assert "! ATS 关键词覆盖率下降：67% → 17%" in note
    _, report = run_json("resume", "ats", "--job", LITWARE_ID)
    assert report["warnings"] and report["warnings"][0].startswith("ATS 关键词覆盖率下降")
    assert "! ATS 关键词覆盖率下降" in run("resume", "ats", "--job", LITWARE_ID).stdout


def test_a_failed_audit_lists_every_problem_in_full(vault: VaultPaths, tmp_path: Path) -> None:
    def fabricate(d: dict[str, Any]) -> None:
        bullets = d["sections"][0]["entries"][0]["bullets"]
        bullets[0]["text"] = "Cut p99 latency by 97% with Rust across every storage service."

    bad = str(tailored_for(tmp_path, TAILSPIN_ID, mutate=fabricate))
    _, data = run_json("resume", "audit", bad)
    violations = data["error"]["details"]["violations"]
    assert violations
    human = run_at(80, "resume", "audit", bad)
    assert human.exit_code == 4
    assert human.stdout == ""
    err = human.stderr
    assert err.lstrip().startswith("✗ "), err  # the result first, then the list
    assert err.index("✗ ") < err.index("无法追溯的内容") < err.index("1. ")
    flat = "".join(err.split())
    for v in violations:
        assert v["kind"] not in err  # codes stay in --json
        assert "".join(v["detail"].split()) in flat  # the whole sentence, wrapped not cut
        assert "".join(v["location"].split()) in flat
    assert "数字无出处" in err
    assert "…" not in err
    assert all(not line.endswith(" ") for line in err.splitlines())


def test_a_two_page_no_fit_build_is_a_warning_result(
    vault: VaultPaths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def render(tailored: Any, out: Path, **_: Any) -> resume_engine.RenderResult:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"%PDF-1.7 stub")
        check = resume_engine.PageCheck(
            pages=2, fits=False, overflow_lines=7, overflow_height_pt=90.0, page_height_pt=792.0
        )
        return resume_engine.RenderResult(
            pdf_path=out, renderer="chromium", template="modern_clean", density=0, check=check
        )

    layer = resume_engine.TextLayerReport(ok=True, missing=[], order_ok=True, chars=100)

    def fit(tailored: Any, out: Path, **kw: Any) -> resume_engine.FitResult:
        return resume_engine.FitResult(
            tailored=tailored, render=render(tailored, out, **kw), actions=[]
        )

    monkeypatch.setattr(resume_engine, "render_pdf", render)
    monkeypatch.setattr(resume_engine, "fit_to_one_page", fit)
    monkeypatch.setattr(resume_engine, "verify_text_layer", lambda *a, **k: layer)
    draft = str(tailored_for(tmp_path, TAILSPIN_ID))
    out = str(vault.state_dir / "cv.pdf")
    human = run("resume", "build", draft, "--no-fit", "--out", out)
    assert human.exit_code == 0, human.output
    first = human.stdout.splitlines()[0]
    assert first.startswith("! 简历已生成，但超过一页：2 页"), human.stdout
    assert "✓" not in human.stdout
    assert "vault/.landed/cv.pdf" in human.stdout
    assert "--no-fit" in human.stdout  # the fix says how to get one page
    _, data = run_json("resume", "build", draft, "--no-fit", "--out", out)
    assert data["fits"] is False and data["pages"] == 2
    assert any("超过一页" in w for w in data["warnings"])
    # fitted and still too long: the fix does not suggest dropping --no-fit
    fitted, data = run_json("resume", "build", draft, "--out", out)
    assert fitted.exit_code == 0, fitted.output
    assert data["fits"] is False
    assert not any("--no-fit" in w for w in data["warnings"])


@pytest.mark.parametrize("columns", [100, 80, 60, 40])
def test_templates_show_the_whole_sample_path(vault: VaultPaths, columns: int) -> None:
    result = run_at(columns, "resume", "templates")
    assert result.exit_code == 0, result.output
    assert result.stdout.count("（默认）") == 1  # on the name only, not in the description too
    lines = result.stdout.splitlines()
    for name in resume_engine.TEMPLATES:
        # whole, on one line: a short project-relative path, never cut or folded
        assert any(f"docs/assets/resume_{name}.png" in line for line in lines), result.stdout
    assert "…" not in result.stdout
    assert all(len(line.rstrip()) <= columns for line in lines if "docs/assets/" not in line)
    assert not any(line.lstrip().startswith(("，", "。", "、")) for line in lines)
    if columns == 80:
        assert any("说明" in line and "示例图" in line for line in lines)  # still one table
    _, data = run_json("resume", "templates")
    assert data["templates"][0]["sample"].endswith(".png")  # absolute in JSON
    assert data["templates"][0]["sample_rel"].startswith("docs/assets/")


# ── review round s9 (second pass) ───────────────────────────────────────────────────────────


def test_a_shortest_path_link_still_owns_its_pdf(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path]
) -> None:
    """``[[x.pdf]]`` (Obsidian's shortest-path link) points at 99_Attachments/Resumes/x.pdf."""
    vault.resumes.mkdir(parents=True, exist_ok=True)
    woodgrove = vault_io.find_job(vault, WOODGROVE_ID)
    note = woodgrove.path.read_text(encoding="utf-8")
    old = wikilink_path(woodgrove.job.resume_pdf)
    woodgrove.path.write_text(note.replace(old, f"{LITWARE_NOTE}.pdf"), encoding="utf-8")
    theirs = vault.resumes / f"{LITWARE_NOTE}.pdf"
    theirs.write_bytes(b"%PDF-1.7 woodgrove")
    draft = str(tailored_for(tmp_path, LITWARE_ID))

    result, data = run_json("resume", "build", draft, "--job", LITWARE_ID, "--out", str(theirs))
    assert result.exit_code == 1 and data["error"]["details"]["owner"] == WOODGROVE_ID
    result, data = run_json("resume", "build", draft, "--job", LITWARE_ID)
    assert result.exit_code == 0, result.output
    assert Path(data["pdf"]).name == f"{LITWARE_NOTE}_v2.pdf"
    assert theirs.read_bytes() == b"%PDF-1.7 woodgrove"


def test_the_next_step_never_splits_the_pdf_path(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)  # the vault is ./vault: the path is relative
    draft = str(tailored_for(tmp_path, LITWARE_ID))
    result = run_at(90, "resume", "build", draft, "--job", LITWARE_ID)
    assert result.exit_code == 0, result.output
    name = f"{LITWARE_NOTE}.pdf"
    lines = result.stdout.splitlines()
    step = next(i for i, line in enumerate(lines) if "下一步" in line)
    assert any(
        f"landed resume preview vault/99_Attachments/Resumes/{name}" in line
        for line in lines[step : step + 2]
    )


def test_an_over_one_page_build_shows_the_path_before_the_fix(
    vault: VaultPaths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def render(tailored: Any, out: Path, **_: Any) -> resume_engine.RenderResult:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"%PDF-1.7 stub")
        check = resume_engine.PageCheck(
            pages=2, fits=False, overflow_lines=7, overflow_height_pt=90.0, page_height_pt=792.0
        )
        return resume_engine.RenderResult(
            pdf_path=out, renderer="chromium", template="modern_clean", density=0, check=check
        )

    layer = resume_engine.TextLayerReport(ok=True, missing=[], order_ok=True, chars=100)
    monkeypatch.setattr(resume_engine, "render_pdf", render)
    monkeypatch.setattr(resume_engine, "verify_text_layer", lambda *a, **k: layer)
    out = str(vault.state_dir / "cv.pdf")
    human = run(
        "resume", "build", str(tailored_for(tmp_path, TAILSPIN_ID)), "--no-fit", "--out", out
    )
    lines = human.stdout.splitlines()
    assert lines[0].startswith("! 简历已生成，但超过一页")
    assert lines[1].strip() == "vault/.landed/cv.pdf"
    assert lines[2].lstrip().startswith("修复：")


# ── review round s9 (third pass) ──────────────────────────────────────────────────────────────


def test_the_next_step_path_works_from_the_current_folder(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """User-guide repro: with LANDED_VAULT_PATH=<tmp>/vault the step said
    `landed resume preview vault/…`, which fails with 找不到 PDF from any other folder."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    draft = str(tailored_for(tmp_path, LITWARE_ID))
    result = run_at(400, "resume", "build", draft, "--job", LITWARE_ID)
    assert result.exit_code == 0, result.output
    step = next(line for line in result.stdout.splitlines() if "下一步" in line)
    assert step.startswith("  下一步：landed resume preview ") and "`" not in step, step
    shown = shlex.split(step.split("landed resume preview ", 1)[1].rsplit(" 生成预览图", 1)[0])[0]
    assert Path(shown).is_absolute() and Path(shown).is_file(), step
    assert Path(shown).resolve() == fake_render[-1].resolve()


def test_missing_pdfs_have_their_own_error_titles(vault: VaultPaths, tmp_path: Path) -> None:
    """User-guide repro: both errors were titled 「简历 PDF 生成失败」 (nothing was generated)."""
    preview = run("resume", "preview", str(tmp_path / "missing.pdf"))
    assert preview.exit_code == 1
    assert "找不到要预览的 PDF" in preview.output and "生成失败" not in preview.output
    ats = run("resume", "ats", "--job", LITWARE_ID)
    assert ats.exit_code == 1
    assert "还没有可对比的简历 PDF" in ats.output and "生成失败" not in ats.output


def test_ats_says_which_keyword_set_it_used(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path]
) -> None:
    draft = str(tailored_for(tmp_path, LITWARE_ID))
    assert run("resume", "build", draft, "--job", LITWARE_ID).exit_code == 0
    same = run("resume", "ats", "--job", LITWARE_ID)
    assert f"{LITWARE_ID}.final.json 的 target_keywords，与 `resume build` 相同" in same.stdout
    _, data = run_json("resume", "ats", "--job", LITWARE_ID)
    assert data["keyword_draft"].endswith(f"{LITWARE_ID}.final.json")
    (vault.state_dir / "tailored" / f"{LITWARE_ID}.final.json").unlink()
    jd_only = run("resume", "ats", "--job", LITWARE_ID)
    assert "关键词来源：只有 JD" in jd_only.stdout
    _, data = run_json("resume", "ats", "--job", LITWARE_ID)
    assert data["keyword_draft"] is None


# ── review round s9 (fourth pass) ─────────────────────────────────────────────────────────────


def test_a_missing_ats_pdf_path_says_to_check_the_path(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review: `resume ats --pdf missing.pdf` said to rebuild; the typed path is what is wrong."""
    monkeypatch.chdir(tmp_path)
    result, data = run_json("resume", "ats", "--job", LITWARE_ID, "--pdf", "missing.pdf")
    assert result.exit_code == 1
    assert "检查 --pdf 的路径" in data["error"]["fix"]
    assert "resume build" not in data["error"]["fix"]
    assert str(tmp_path) in data["error"]["why"]
    # a note whose resume_pdf file is gone still says to rebuild
    draft = str(tailored_for(tmp_path, LITWARE_ID))
    assert run("resume", "build", draft, "--job", LITWARE_ID).exit_code == 0
    fake_render[-1].unlink()
    result, data = run_json("resume", "ats", "--job", LITWARE_ID)
    assert result.exit_code == 1
    assert "resume build" in data["error"]["fix"]


def test_ats_json_paths_are_both_absolute(
    vault: VaultPaths, tmp_path: Path, fake_render: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review: `pdf` echoed the typed --pdf (relative) while `keyword_draft` was absolute."""
    draft = str(tailored_for(tmp_path, LITWARE_ID))
    assert run("resume", "build", draft, "--job", LITWARE_ID).exit_code == 0
    monkeypatch.chdir(fake_render[-1].parent)
    _, data = run_json("resume", "ats", "--job", LITWARE_ID, "--pdf", fake_render[-1].name)
    for key in ("pdf", "keyword_draft"):
        assert Path(data[key]).is_absolute(), data[key]
        assert Path(data[key]) == Path(data[key]).resolve()
    assert Path(data["pdf"]) == fake_render[-1].resolve()


def test_ats_notes_wrap_under_their_text(
    vault: VaultPaths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review: the long `i 关键词来源` / `仍未覆盖` lines wrapped back to column 0."""
    pdf = tmp_path / "cv.pdf"
    pdf.write_bytes(b"%PDF-1.4 placeholder")
    monkeypatch.setattr(resume_engine, "extract_text", lambda _path: "Python")
    result = run_at(48, "resume", "ats", "--job", LITWARE_ID, "--pdf", str(pdf))
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    for label in ("关键词来源", "仍未覆盖"):
        start = next(i for i, line in enumerate(lines) if line.startswith(f"i {label}"))
        rest = lines[start + 1 :]
        assert rest and rest[0].startswith("  ") and rest[0].strip(), lines


# ── docs accuracy pass (s10) ─────────────────────────────────────────────────────────────────


def test_the_missing_pdf_fix_is_a_command_that_can_be_pasted(
    vault: VaultPaths, tmp_path: Path
) -> None:
    """Docs pass: the fix said `landed resume build …`, a literal "…" (pasted, it is a draft
    file called "…"). It names the arguments like the other `resume build` fixes, with the one
    unquoted placeholder last."""
    from tests.test_cli import placeholder_problem

    result, data = run_json("resume", "preview", str(tmp_path / "missing.pdf"))
    assert result.exit_code == 1
    fix = data["error"]["fix"]
    command = "landed resume build --job <job_id> <草稿.json>"
    assert fix == f"先运行 `{command}`，或照它「下一步」里的命令复制路径。"
    assert "…" not in fix
    assert placeholder_problem(command) is None
