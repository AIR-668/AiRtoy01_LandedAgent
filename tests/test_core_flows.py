"""The v1.0 core flows end to end through the real ``landed`` app, offline.

One tmp vault (a copy of ``vault_template``, :func:`tests.scout_support.make_vault`) goes
through what a first-time user does by hand: file a job (``vault new-job --salary``), scout the
recorded postings (``scout run --fixture`` → the Claude packet scored by the fake of
``tests/scout_support.py`` → ``scout ingest``), tailor a résumé for one of them (``resume facts``
/ ``audit`` / ``build`` with the stub renderer of ``tests/test_cli_resume.py``), record two
applications (``vault set-status``: one straight from Discovered, with a résumé of the user's
own) and an OA deadline (``--deadline``), then regenerate the board and the tracker.

After every write the Kanban board and ``tracker.xlsx`` already show it (each command refreshes
them), so the explicit ``vault board`` at the end has nothing left to change. No browser, no
PDF engine, no network, no local port: the renderer is a stub, scores come from a fake, and
``tests/conftest.py`` blocks every connection.
"""

from __future__ import annotations

import json
import re
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook
from typer.testing import CliRunner

from landed_agent import board, vault_io
from landed_agent.cli import app
from landed_agent.config import Settings, VaultPaths
from landed_agent.config import today as config_today
from landed_agent.excel_exporter import COLUMNS
from landed_agent.schemas import JobRecord, JobStatus
from tests.scout_support import FIXTURE, claude_scores, make_vault
from tests.test_cli_resume import SAMPLE, fake_render  # noqa: F401 - the stub renderer fixture

ENV = {"COLUMNS": "200", "NO_COLOR": "1"}
COMPANY = "Wingtip Analytics"
ROLE = "Platform Engineer"
SALARY = "$150k - $190k"
SHOWN_SALARY = "$150k–$190k"  # how the tracker shows it (salary_display, DESIGN_SYSTEM §7.6)
#: The A-tier posting of the recorded scout rows: the job the résumé is tailored for.
SCOUTED = "Contoso Payments"
OA_DEADLINE = date(2027, 1, 15)

pytestmark = pytest.mark.usefixtures("fake_render")


def landed(*args: str) -> dict[str, Any]:
    """``landed --json <args>`` through the root app; the command must succeed."""
    result = CliRunner().invoke(app, ["--json", *args], env=ENV)
    try:
        data: dict[str, Any] = json.loads(result.stdout)
    except json.JSONDecodeError:
        pytest.fail(f"`landed --json {' '.join(args)}` printed no JSON:\n{result.output}")
    assert result.exit_code == 0 and data["ok"], result.output
    return data


def lane(vault: VaultPaths, status: JobStatus) -> list[str]:
    """The card lines of one lane of the Kanban board."""
    text = board.board_path(vault).read_text(encoding="utf-8")
    match = re.search(
        rf"^## {re.escape(board.lane_title(status))}\n(.*?)(?=^## |^%% kanban:settings|\Z)",
        text,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert match is not None, f"no {status.value} lane on the board"
    return [line for line in match.group(1).splitlines() if line.startswith("- [")]


def tracker_row(vault: VaultPaths, job_id: str) -> dict[str, Any]:
    """The ``岗位总表`` row of ``job_id`` in ``tracker.xlsx``, keyed by column key."""
    # Release the read-only ZIP handle before the next export replaces the workbook.
    with closing(load_workbook(vault.tracker_xlsx, read_only=True)) as workbook:
        rows = list(workbook["岗位总表"].values)
    keys = [spec.key for spec in COLUMNS]
    found = [dict(zip(keys, row, strict=True)) for row in rows[1:] if job_id in row]
    assert len(found) == 1, f"{job_id} is in {len(found)} rows of tracker.xlsx"
    return found[0]


def day_of(cell: Any) -> date:
    """A tracker date cell (openpyxl reads it back as a datetime)."""
    return cell.date() if hasattr(cell, "date") else cell


def assert_views_show(vault: VaultPaths, data: dict[str, Any], record: JobRecord) -> None:
    """The command refreshed both views, and both show ``record`` as it is now."""
    assert (data["board_refreshed"], data["excel_refreshed"]) == (True, True), data["warnings"]
    assert data["board_warning"] is None and data["excel_warning"] is None
    assert board.card_line(record) in lane(vault, record.job.status)
    assert tracker_row(vault, record.job.job_id)["status"] == record.job.status.value


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """The example vault with the user's own job preferences; the Master résumé is still the
    example (the commands that read it say so, and still work)."""
    return make_vault(tmp_path, monkeypatch)


def test_the_core_flows_end_to_end(settings: Settings) -> None:
    vault = settings.paths
    today = config_today(settings)

    # 1. a job found by hand, with its salary range
    filed = landed("vault", "new-job", "--company", COMPANY, "--role", ROLE, "--salary", SALARY)
    own = filed["job"]["job_id"]
    record = vault_io.find_job(vault, own)
    assert record.job.status is JobStatus.DISCOVERED and record.job.salary_range == SALARY
    assert_views_show(vault, filed, record)
    assert tracker_row(vault, own)["salary_range"] == SHOWN_SALARY

    # 2. scout the recorded postings: a Claude packet, scored, then filed
    run = landed("scout", "run", "--fixture", str(FIXTURE), "--backend", "claude")
    assert run["example_resume"] is True  # scoring read the example résumé: said, not refused
    assert any(w.startswith("Master_Resume.md 仍是示例内容") for w in run["warnings"])
    packet = Path(run["vault"]) / run["packet_path"]
    scores = claude_scores(json.loads(packet.read_text(encoding="utf-8")))
    (Path(run["vault"]) / run["scores_path"]).write_text(json.dumps(scores), encoding="utf-8")
    ingested = landed("scout", "ingest", "--packet", run["packet_path"])
    assert ingested["by_tier"]["A"] == 1 and len(ingested["created"]) == 3
    assert (ingested["board_refreshed"], ingested["excel_refreshed"]) == (True, True)
    created = [vault_io.find_job(vault, job_id) for job_id in ingested["created"]]
    for found in created:
        assert board.card_line(found) in lane(vault, JobStatus.DISCOVERED)
        assert tracker_row(vault, found.job.job_id)["status"] == "Discovered"
    [scouted] = [found for found in created if found.job.company == f"[[{SCOUTED}]]"]
    target = scouted.job.job_id

    # 3. /tailor: facts → audit → build (stub renderer), Discovered → Tailored
    facts = landed("resume", "facts", "--out", str(vault.state_dir / "facts.json"))
    assert facts["example_resume"] is True and facts["facts"] > 20
    draft = vault.state_dir / "tailored" / f"{target}.json"
    draft.parent.mkdir(parents=True, exist_ok=True)
    sample = json.loads(SAMPLE.read_text(encoding="utf-8"))
    draft.write_text(json.dumps({**sample, "job_id": target}), encoding="utf-8")
    audit = landed("resume", "audit", str(draft))
    assert audit["passed"] is True
    built = landed("resume", "build", str(draft), "--job", target)
    assert built["status"] == "Tailored" and Path(built["pdf"]).is_file()
    assert Path(built["pdf"]).parent == vault.resumes
    assert any(w.startswith("Master_Resume.md 仍是示例内容") for w in built["warnings"])
    tailored = vault_io.find_job(vault, target)
    assert tailored.job.resume_pdf == f"[[99_Attachments/Resumes/{Path(built['pdf']).name}]]"
    assert_views_show(vault, built, tailored)

    # 4. applied with a résumé of the user's own: Discovered → Applied, no Tailored step
    applied = landed("vault", "set-status", own, "Applied", "--note", "官网投递")
    assert (applied["from"], applied["to"], applied["changed"]) == ("Discovered", "Applied", True)
    mine = vault_io.find_job(vault, own)
    assert mine.job.applied_date == today
    assert_views_show(vault, applied, mine)
    assert day_of(tracker_row(vault, own)["applied_date"]) == today

    # 5. the tailored one is sent, then its OA comes with a deadline
    landed("vault", "set-status", target, "Applied")
    oa = landed(
        "vault", "set-status", target, "OA",
        "--deadline", OA_DEADLINE.isoformat(), "--deadline-label", "OA 截止",
    )  # fmt: skip
    assert (oa["next_deadline"], oa["next_deadline_label"]) == (OA_DEADLINE.isoformat(), "OA 截止")
    at_oa = vault_io.find_job(vault, target)
    assert (at_oa.job.next_deadline, at_oa.job.next_deadline_label) == (OA_DEADLINE, "OA 截止")
    assert_views_show(vault, oa, at_oa)
    assert day_of(tracker_row(vault, target)["next_deadline"]) == OA_DEADLINE

    # 6. the board and the tracker by hand: both agree with what every write already showed
    shown = landed("vault", "board")
    assert shown["changed"] is False  # nothing left to refresh
    assert board.card_line(at_oa) in lane(vault, JobStatus.OA)
    assert board.card_line(mine) in lane(vault, JobStatus.APPLIED)
    exported = landed("export", "excel")
    assert Path(exported["path"]) == vault.tracker_xlsx
    assert exported["by_status"]["OA"] >= 1 and exported["by_status"]["Applied"] >= 1
    assert tracker_row(vault, own)["salary_range"] == SHOWN_SALARY
    assert tracker_row(vault, target)["status"] == "OA"


def test_a_locked_tracker_never_undoes_a_core_write(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`tracker.xlsx` open in Excel (Windows refuses the replace): every write still lands,
    the board still refreshes, and the warning says how to get the tracker back."""
    from landed_agent import excel_exporter

    def locked(_tmp: Path, target: Path) -> None:
        raise vault_io._file_in_use_error(target, PermissionError(13, "in use"))

    vault = settings.paths
    replace_file = excel_exporter.replace_file
    monkeypatch.setattr(excel_exporter, "replace_file", locked)
    filed = landed("vault", "new-job", "--company", COMPANY, "--role", ROLE, "--salary", SALARY)
    own = filed["job"]["job_id"]
    moved = landed("vault", "set-status", own, "Applied")
    for data in (filed, moved):
        assert data["board_refreshed"] is True and data["excel_refreshed"] is False
        assert data["excel_warning"].startswith("Excel 没有更新：`tracker.xlsx` 正被 Excel")
        assert any("关闭显示 `tracker.xlsx` 的 Excel" in w for w in data["warnings"])
    record = vault_io.find_job(vault, own)
    assert record.job.status is JobStatus.APPLIED
    assert board.card_line(record) in lane(vault, JobStatus.APPLIED)
    assert not vault.tracker_xlsx.exists()

    # Excel closed: the command the warning names brings the tracker back
    monkeypatch.setattr(excel_exporter, "replace_file", replace_file)
    landed("export", "excel")
    assert tracker_row(vault, own)["status"] == "Applied"
