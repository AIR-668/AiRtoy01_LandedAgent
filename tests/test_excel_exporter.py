from __future__ import annotations

import re
import shutil
from datetime import date
from pathlib import Path

import pytest
from openpyxl import load_workbook

from landed_agent import ui, vault_io
from landed_agent.config import VaultPaths
from landed_agent.errors import VaultError
from landed_agent.excel_exporter import COLUMNS, export_tracker

TEMPLATE = Path(__file__).resolve().parents[1] / "vault_template"


@pytest.fixture
def vault(tmp_path: Path) -> VaultPaths:
    root = tmp_path / "vault"
    shutil.copytree(TEMPLATE, root)
    return VaultPaths.from_root(root)


def test_exports_every_job_note_with_header_and_order(vault: VaultPaths) -> None:
    result = export_tracker(vault, today=date(2026, 12, 19))
    assert result.path == vault.tracker_xlsx
    assert result.path.is_file()
    job_files = [p for p in vault.jobs.glob("*.md") if not p.name.startswith("_")]
    assert result.rows == len(job_files) == 6
    assert sum(result.by_status.values()) == 6
    assert set(result.by_status) >= {"Discovered", "Offer", "Ghosted"}  # zero rows included

    wb = load_workbook(result.path)
    assert wb.sheetnames == ["岗位总表", "漏斗统计"]
    ws = wb["岗位总表"]
    assert [c.value for c in ws[1]] == [spec.header for spec in COLUMNS]
    assert ws.freeze_panes == "C2"
    assert ws.auto_filter.ref == "A1:N7"
    assert ws["A1"].fill.start_color.rgb.endswith("174A80")
    # sorted by deadline ascending (None last): the Screen job (12-22) precedes the OA job (12-24)
    deadlines = [ws.cell(row=r, column=6).value for r in range(2, 8)]
    with_dates = [d for d in deadlines if d is not None]
    assert with_dates == sorted(with_dates)
    assert deadlines[: len(with_dates)] == with_dates


def test_status_and_tier_conditional_formats_use_design_tokens(vault: VaultPaths) -> None:
    ws = load_workbook(export_tracker(vault).path)["岗位总表"]
    rules = {
        str(rng.sqref): list(rule_list)
        for rng, rule_list in ws.conditional_formatting._cf_rules.items()
    }
    status_rules = rules["E2:E7"]
    formulas = {r.formula[0] for r in status_rules}
    assert {f'"{s}"' for s in ui.STATUS_TOKENS} == formulas
    oa = next(r for r in status_rules if r.formula[0] == '"OA"')
    assert oa.dxf.fill.fgColor.rgb.endswith(ui.STATUS_TOKENS["OA"].excel_fill or "")
    assert any(r.type == "dataBar" for r in rules["D2:D7"])
    assert len(rules["F2:F7"]) == 3 and all("TODAY()" in r.formula[0] for r in rules["F2:F7"])
    assert {r.formula[0] for r in rules["C2:C7"]} == {'"A"', '"B"', '"C"', '"Skip"'}


def test_offer_reply_deadline_is_highlighted_like_any_deadline(vault: VaultPaths) -> None:
    """An Offer row with a deadline in 2 days falls under the 3-day (warning) rule; only
    Rejected / Ghosted rows are left out of the deadline highlight."""
    note = next(vault.jobs.glob("*Globex*.md"))
    text = note.read_text(encoding="utf-8")
    for key, value in (
        ("status", "Offer"),
        ("next_deadline", "2026-12-21"),
        ("next_deadline_label", '"Offer 答复截止"'),
    ):
        text = re.sub(rf"^{key}:.*$", f"{key}: {value}", text, count=1, flags=re.MULTILINE)
    note.write_text(text, encoding="utf-8")
    ws = load_workbook(export_tracker(vault, today=date(2026, 12, 19)).path)["岗位总表"]
    row = next(r for r in range(2, 8) if ws.cell(row=r, column=5).value == "Offer")
    assert ws.cell(row=row, column=6).value.date() == date(2026, 12, 21)
    rules = {
        str(rng.sqref): list(rule_list)
        for rng, rule_list in ws.conditional_formatting._cf_rules.items()
    }
    warning = next(r for r in rules["F2:F7"] if "<=3)" in r.formula[0])
    assert '<>"Offer"' not in warning.formula[0]
    assert '$E2<>"Rejected"' in warning.formula[0] and '$E2<>"Ghosted"' in warning.formula[0]
    assert warning.dxf.fill.fgColor.rgb.endswith(ui.LEVEL_TOKENS["warning"].light_bg[1:])


def test_links_and_labels(vault: VaultPaths) -> None:
    ws = load_workbook(export_tracker(vault).path)["岗位总表"]
    note_links = [ws.cell(row=r, column=13).hyperlink.target for r in range(2, 8)]
    assert all(t.startswith("obsidian://open?vault=vault&file=02_Jobs%2F") for t in note_links)
    apply_cells = [ws.cell(row=r, column=12) for r in range(2, 8)]
    assert all(c.value == "打开" and c.hyperlink.target.startswith("https://") for c in apply_cells)
    comments = [ws.cell(row=r, column=6).comment for r in range(2, 8)]
    assert any(c is not None and "OA" in c.text for c in comments)


def test_salary_is_shown_like_everywhere_else_and_notes_stay_untouched(vault: VaultPaths) -> None:
    """DESIGN_SYSTEM §7.6: `$155k - $195k` in a note is `$155k–$195k` in the 薪资 column; the
    tracker is a read-only derivative, so the notes keep what they say."""
    before = {p: p.read_bytes() for p in vault.jobs.glob("*.md")}
    ws = load_workbook(export_tracker(vault).path)["岗位总表"]
    column = next(n for n, spec in enumerate(COLUMNS, start=1) if spec.key == "salary_range")
    shown = {ws.cell(row=r, column=column).value for r in range(2, 8)} - {None}
    assert "$155k–$195k" in shown and "$180k–$235k" in shown
    assert not any(" - " in str(value) for value in shown)
    assert {p: p.read_bytes() for p in vault.jobs.glob("*.md")} == before


def test_funnel_sheet_counts_furthest_stage(vault: VaultPaths) -> None:
    result = export_tracker(vault)
    funnel = result.funnel
    assert funnel["Discovered"] == 6
    assert funnel["Discovered"] >= funnel["Tailored"] >= funnel["Applied"] >= funnel["Offer"]
    ws = load_workbook(result.path)["漏斗统计"]
    assert ws["A1"].value == "投递漏斗"
    assert "只读派生" in ws["A2"].value
    assert [ws.cell(row=r, column=1).value for r in range(5, 12)] == [
        "Discovered",
        "Tailored",
        "Applied",
        "OA",
        "Screen",
        "Onsite",
        "Offer",
    ]
    assert len(ws._charts) == 1


def test_empty_vault_and_missing_jobs_dir(vault: VaultPaths) -> None:
    for note in vault.jobs.glob("*.md"):
        if not note.name.startswith("_"):
            note.unlink()
    result = export_tracker(vault)
    assert result.rows == 0
    shutil.rmtree(vault.jobs)
    with pytest.raises(VaultError) as info:
        export_tracker(vault)
    assert "setup.sh" in info.value.fix


def test_never_reads_existing_workbook(vault: VaultPaths, monkeypatch: pytest.MonkeyPatch) -> None:
    vault.tracker_xlsx.parent.mkdir(parents=True, exist_ok=True)
    vault.tracker_xlsx.write_bytes(b"not an xlsx")

    import openpyxl

    def _boom(*_a: object, **_k: object) -> None:
        raise AssertionError("exporter must never read the workbook back")

    monkeypatch.setattr(openpyxl, "load_workbook", _boom)
    result = export_tracker(vault)
    assert result.path.read_bytes()[:2] == b"PK"  # replaced with a real xlsx
    assert not list(result.path.parent.glob(".tracker-*"))


def test_untrusted_text_never_becomes_a_formula(vault: VaultPaths) -> None:
    from landed_agent import vault_io

    note = next(vault.jobs.glob("2026-12-19_*.md"))
    text = note.read_text(encoding="utf-8")
    text = text.replace('location: "', 'location: "=SUM(A1:A3) ', 1)
    text = text.replace('apply_url: "', 'apply_url: "ftp://example.com/file#', 1)
    note.write_text(text, encoding="utf-8")
    vault_io.update_job(vault, str(note), role="=1+2\x0b role")
    path = export_tracker(vault).path
    ws = load_workbook(path)["岗位总表"]
    cells = [c for row in ws.iter_rows() for c in row]
    assert not [c.coordinate for c in cells if c.data_type == "f"]
    roles = [c.value for c in cells if isinstance(c.value, str) and c.value.startswith("=1+2")]
    assert roles == ["=1+2 role"]  # stored as text, control character stripped
    assert not [c.hyperlink.target for c in cells if c.hyperlink and "ftp:" in c.hyperlink.target]


def test_out_path_must_be_xlsx_and_outside_notes(vault: VaultPaths, tmp_path: Path) -> None:
    with pytest.raises(VaultError):
        export_tracker(vault, out=tmp_path / "tracker.csv")
    with pytest.raises(VaultError):
        export_tracker(vault, out=vault.jobs / "x.xlsx")
    assert export_tracker(vault, out=tmp_path / "elsewhere.xlsx").path.is_file()


def test_invalid_notes_are_reported_as_skipped(vault: VaultPaths) -> None:
    broken = vault.jobs / "2026-12-30_Broken_Note.md"
    broken.write_text("---\ntype: job\nstatus: Nope\n---\n", encoding="utf-8")
    result = export_tracker(vault)
    assert broken in result.skipped


def test_a_tracker_open_in_excel_on_windows_is_explained(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows: Excel locks the tracker it shows, so os.replace raises PermissionError. After a
    few quick retries the user is told to close it; the old tracker and no temp file remain."""
    export_tracker(vault)
    before = vault.tracker_xlsx.read_bytes()
    sleeps: list[float] = []

    def locked(src: object, dst: object) -> None:
        raise PermissionError(13, "The process cannot access the file")

    monkeypatch.setattr(vault_io.sys, "platform", "win32")
    monkeypatch.setattr(vault_io.os, "replace", locked)
    monkeypatch.setattr(vault_io, "sleep", sleeps.append)
    with pytest.raises(VaultError) as info:
        export_tracker(vault)
    assert info.value.code == "file_in_use"
    assert "tracker.xlsx" in info.value.what and "Excel" in info.value.what
    assert "关闭" in info.value.fix
    assert len(sleeps) == vault_io.REPLACE_ATTEMPTS - 1
    assert vault.tracker_xlsx.read_bytes() == before
    assert [p.name for p in vault.tracker_xlsx.parent.glob(".tracker-*")] == []
