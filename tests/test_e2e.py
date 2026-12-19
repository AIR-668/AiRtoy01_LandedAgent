"""Stage 9: one rehearsal of the whole daily workflow, end to end, on a fake vault (offline).

One posting travels the whole pipeline: scout (recorded jobspy rows, Claude-scored packet) →
tailor (Fact Bank, a draft that passes the fact audit, a one-page PDF) → apply on the local fake
form (stops before submit; the human's nonce submits) → Gmail sync (an OA invite moves it to
OA) → prep (the 备战手册 from recorded pages) → morning brief (briefing, board, ``vault
validate``) → Excel.

Every step goes through the real ``landed`` CLI with ``--json``, the contract the runtime agent
reads (CLAUDE.md §6). Nothing leaves the machine: jobspy is never called (``scout run
--fixture``), Gmail is the strict read-only fake service, search results and pages are recorded,
the browser is a headless Chromium whose every request is served or aborted by the fake site, and
only loopback sockets are allowed (checked by ``_offline``).
"""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from pypdf import PdfReader

from landed_agent import auto_applier as aa
from landed_agent import board, cli_resume, email_sync, resume_engine, vault_io
from landed_agent.config import Settings, today
from landed_agent.dedup_store import DedupStore
from landed_agent.gmail_client import GmailReader
from landed_agent.schemas import JobNote, JobStatus
from tests.apply_support import CdpChrome, FakeSite, cdp_chrome_session, page_on
from tests.e2e_support import (
    APPLY_HOST,
    APPLY_PATH,
    COMPANY,
    INTEL_PAGES,
    INTEL_RESULTS,
    OA_MESSAGE_ID,
    ROLE,
    fake_gmail,
    lane_cards,
    make_e2e_vault,
    oa_invite,
    run_cli,
    tracker_row,
)
from tests.scout_support import FIXTURE as SCOUT_ROWS
from tests.scout_support import claude_scores

ROOT = Path(__file__).resolve().parents[1]
TAILORED_SAMPLE = ROOT / "tests" / "fixtures" / "resume" / "tailored_sample.json"
APPLY_URL = f"https://{APPLY_HOST}{APPLY_PATH}"
#: Days from today to the OA deadline the invitation names.
OA_DAYS = 5

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.browser,
    pytest.mark.pdf,
    pytest.mark.skipif(not resume_engine.available_renderers(), reason="no PDF renderer installed"),
]


@pytest.fixture(scope="module")
def chrome(tmp_path_factory: pytest.TempPathFactory) -> Iterator[CdpChrome]:
    """Headless Chromium on a 127.0.0.1 CDP port (skips when Playwright Chromium is missing)."""
    yield from cdp_chrome_session(tmp_path_factory)


@pytest.fixture(autouse=True)
def _offline() -> None:
    """Only loopback sockets during the rehearsal.

    The block itself is the conftest ``_isolate`` guard (connect / connect_ex / DNS, every test);
    this fails loudly if it ever stops covering the rehearsal. The Chromium subprocesses are
    kept offline by ``apply_support.OFFLINE_ARGS`` and the fake site's catch-all route.
    """
    with pytest.raises(RuntimeError, match="disabled in tests"):
        socket.create_connection(("192.0.2.1", 443), timeout=0.1)  # TEST-NET-1
    with pytest.raises(RuntimeError, match="disabled in tests"):
        socket.getaddrinfo(APPLY_HOST, 443)


def _job(settings: Settings, job_id: str) -> JobNote:
    return vault_io.find_job(settings.paths, job_id).job


def test_daily_workflow_end_to_end(
    chrome: CdpChrome, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = make_e2e_vault(tmp_path, monkeypatch, chrome)
    day = today(settings)
    deadline = day + timedelta(days=OA_DAYS)
    site = FakeSite(pages={APPLY_PATH: "application_form.html"}, host=APPLY_HOST)
    monkeypatch.setattr(aa, "cdp_connector", chrome.connector(site))
    try:
        job_id = _scout(settings, day)
        pdf = _tailor(settings, job_id)
        _apply(settings, job_id, day=day, pdf=pdf, chrome=chrome, site=site)
        _sync_gmail(settings, job_id, deadline, monkeypatch)
        prep_doc = _prep(settings, job_id, deadline)
        _brief(settings, job_id, day, deadline, prep_doc)
        _export(settings, job_id, day, deadline)
    finally:
        chrome.reset(site)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Contract mismatch: verify_profile() expects <CHROME_PROFILE_DIR>/DevToolsActivePort, "
        "but Chrome writes it only for an ephemeral --remote-debugging-port=0; on the fixed "
        "CHROME_CDP_PORT `landed chrome launch` uses it is never written, so the job-search "
        "Chrome is never confirmed as ours (`ours: null`, a chrome_profile warning in every "
        "`apply preflight`)."
    ),
)
def test_e2e_apply_preflight_confirms_the_job_search_chrome(
    chrome: CdpChrome, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Step 3, preflight: the Chrome on CHROME_CDP_PORT runs on CHROME_PROFILE_DIR → ours."""
    make_e2e_vault(tmp_path, monkeypatch, chrome)
    result, status = run_cli("chrome", "status")
    assert result.exit_code == 0, result.output
    assert status["running"] is True and status["profile_dir"] == str(chrome.profile_dir)
    assert status["ours"] is True, status


# ── 1. scout ────────────────────────────────────────────────────────────────────────────────


def _scout(settings: Settings, day: date) -> str:
    """Recorded rows → funnel → Claude packet → scores → A/B notes; returns the A job's id."""
    vault = settings.paths
    result, run = run_cli("scout", "run", "--fixture", str(SCOUT_ROWS), "--backend", "claude")
    assert result.exit_code == 0, result.output
    assert run["ok"] is True and run["backend"] == "claude"
    assert (run["fetched"], run["filtered_out"], run["duplicates"], run["new"]) == (12, 5, 2, 5)
    assert run["unscored"] == 5 and run["created"] == []  # nothing filed before scoring
    packet = json.loads((vault.root / run["packet_path"]).read_text(encoding="utf-8"))
    (vault.root / run["scores_path"]).write_text(
        json.dumps(claude_scores(packet), ensure_ascii=False), encoding="utf-8"
    )

    result, ingested = run_cli("scout", "ingest", "--packet", run["packet_path"])
    assert result.exit_code == 0, result.output
    assert ingested["by_tier"] == {"A": 1, "B": 2, "C": 1, "Skip": 1}
    assert len(ingested["created"]) == 3
    top = ingested["top"][0]
    assert (top["company"], top["title"], top["tier"], top["match_score"]) == (
        COMPANY,
        ROLE,
        "A",
        100,
    )
    job_id = str(top["job_id"])
    assert job_id == f"contoso-payments-senior-backend-engineer-payments-{day:%Y%m%d}"
    assert job_id == ingested["created"][0]
    assert (vault.root / ingested["notes"][job_id]).is_file()
    job = _job(settings, job_id)
    assert job.status is JobStatus.DISCOVERED and job.discovered_date == day
    assert job.apply_url == APPLY_URL  # the posting's direct link: where /apply goes

    # dedup: the same postings again are all known, nothing new to score
    result, again = run_cli("scout", "run", "--dry-run", "--fixture", str(SCOUT_ROWS))
    assert result.exit_code == 0, result.output
    assert (again["new"], again["candidates"]) == (0, [])
    return job_id


# ── 2. tailor ───────────────────────────────────────────────────────────────────────────────


def _tailor(settings: Settings, job_id: str) -> Path:
    """Fact Bank → a draft citing only its facts → audit → one-page PDF; returns the PDF."""
    vault = settings.paths
    facts_path = vault.state_dir / "facts.json"
    result, facts = run_cli("resume", "facts", "--out", str(facts_path))
    assert result.exit_code == 0, result.output
    assert facts["facts"] > 0 and Path(facts["out"]) == facts_path
    bank = json.loads(facts_path.read_text(encoding="utf-8"))["facts"]

    draft = json.loads(TAILORED_SAMPLE.read_text(encoding="utf-8"))
    draft["job_id"] = job_id
    cited = {
        fact_id
        for line in [
            *draft["summary"],
            *(b for s in draft["sections"] for e in s["entries"] for b in e["bullets"]),
        ]
        for fact_id in line["source_fact_ids"]
    }
    assert cited and cited <= set(bank)  # every line cites the Fact Bank
    draft_path = vault.state_dir / "tailored" / f"{job_id}.json"
    draft_path.parent.mkdir(parents=True, exist_ok=True)
    draft_path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")

    result, audit = run_cli("resume", "audit", str(draft_path))
    assert result.exit_code == 0, result.output
    assert audit["passed"] is True and audit["job_id"] == job_id and audit["checked_bullets"] > 0
    # the gate is live: an invented number fails with exit 4 (iron rule 1)
    bad = json.loads(json.dumps(draft))
    bad["sections"][0]["entries"][0]["bullets"][0]["text"] = "Cut p99 latency by 97% with Rust."
    bad_path = vault.state_dir / "tailored" / f"{job_id}.bad.json"
    bad_path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    result, failed = run_cli("resume", "audit", str(bad_path))
    assert result.exit_code == 4 and failed["error"]["code"] == "fact_audit_failed"
    bad_path.unlink()

    result, built = run_cli("resume", "build", str(draft_path), "--job", job_id)
    assert result.exit_code == 0, result.output
    pdf = Path(built["pdf"])
    assert pdf.parent == vault.resumes and pdf.is_file()
    assert (built["pages"], built["fits"], built["status"]) == (1, True, "Tailored")
    assert built["audit"]["passed"] is True and built["text_layer"]["ok"] is True
    assert len(PdfReader(pdf).pages) == 1
    job = _job(settings, job_id)
    assert job.status is JobStatus.TAILORED
    assert job.resume_pdf == f"[[99_Attachments/Resumes/{pdf.name}]]"
    note = vault_io.read_note(vault_io.find_job(vault, job_id).path)
    diagnosis = vault_io.get_section(note.content, vault_io.SECTION_DIAGNOSIS) or ""
    assert diagnosis.count(cli_resume.ATS_START) == 1  # the ATS table is in 匹配度诊断
    assert (vault.state_dir / "tailored" / f"{job_id}.final.json").is_file()  # for /apply
    return pdf


# ── 3. apply ────────────────────────────────────────────────────────────────────────────────


def _apply(
    settings: Settings, job_id: str, *, day: date, pdf: Path, chrome: CdpChrome, site: FakeSite
) -> None:
    """Preflight → fill and stop before submit → the human finishes → submit with the nonce."""
    vault = settings.paths
    result, plan = run_cli("apply", "preflight", job_id)
    assert result.exit_code == 0, result.output
    assert plan["ok"] is True and plan["mode"] == "assist" and plan["apply_url"] == APPLY_URL
    assert plan["resume_pdf"] == f"99_Attachments/Resumes/{pdf.name}"
    checks = {c["key"]: c for c in plan["checks"]}
    assert {"status", "dedup", "apply_url", "resume", "audit", "profile", "chrome"} <= set(checks)
    # chrome_profile (is it *our* Chrome?) is the known mismatch: see the xfail test above
    assert all(c["ok"] for key, c in checks.items() if key != "chrome_profile"), checks

    result, body = run_cli(
        "apply", "start", job_id, "--no-llm", "--answer", "question_why_us=I build payment APIs."
    )
    assert result.exit_code == 5, result.output  # stops for the human: never submits itself
    assert body["error"]["code"] == "review_required"
    packet = body["error"]["details"]["packet"]
    assert (packet["job_id"], packet["state"], packet["mode"]) == (
        job_id,
        "REVIEW_REQUIRED",
        "assist",
    )
    assert packet["submit_button"] == "Submit Application" and "FINAL_SUBMIT" in packet["reasons"]
    assert packet["file_uploaded"] is True and packet["resume_pdf"].endswith(pdf.name)
    assert packet["nonce"] and packet["nonce"] not in (
        vault.root / packet["packet_path"]
    ).read_text(encoding="utf-8")  # the nonce is never written to disk
    assert site.posts == []
    assert _job(settings, job_id).status is JobStatus.TAILORED

    async def human(context: Any) -> None:  # what the packet asks the user to do in Chrome
        page = page_on(context, APPLY_PATH)
        await page.fill("#color", "R2-D2")
        await page.check("input[name=consent]")

    chrome.run(site, human)
    result, submitted = run_cli("apply", "submit", job_id, "--nonce", packet["nonce"])
    assert result.exit_code == 0, result.output
    assert (submitted["state"], submitted["confirmed"], submitted["status"]) == (
        "SUBMITTED",
        True,
        "Applied",
    )
    assert submitted["applied_date"] == day.isoformat() and submitted["excel_updated"] is True
    assert site.posts == [("POST", "/submit")]
    receipt_txt = vault.root / submitted["receipt_txt"]
    assert (vault.root / submitted["receipt_png"]).is_file()
    assert f"job_id: {job_id}" in receipt_txt.read_text(encoding="utf-8")
    job = _job(settings, job_id)
    assert job.status is JobStatus.APPLIED and job.applied_date == day
    assert job.receipt == submitted["receipt_link"]
    with DedupStore(settings.db_path) as store:
        assert store.is_applied(job_id)
    assert tracker_row(vault.tracker_xlsx, job_id)["status"] == "Applied"

    # never twice: the nonce is spent and preflight refuses (status, dedup store, session)
    result, replay = run_cli("apply", "submit", job_id, "--nonce", packet["nonce"])
    assert result.exit_code == 5 and replay["error"]["code"] == "already_submitted"
    assert site.posts == [("POST", "/submit")]
    result, refused = run_cli("apply", "preflight", job_id)
    assert result.exit_code == 1 and refused["error"]["code"] == "preflight_failed"
    failed = {c["key"] for c in refused["error"]["details"]["checks"] if not c["ok"]}
    assert {"status", "dedup", "submitted"} <= failed


# ── 4. sync-gmail ───────────────────────────────────────────────────────────────────────────


def _sync_gmail(
    settings: Settings, job_id: str, deadline: date, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recorded API messages plus the OA invite → the applied job moves to OA."""
    service = fake_gmail(oa_invite(deadline))
    reader = GmailReader(service, sleep=lambda _seconds: None, min_interval_s=0)
    monkeypatch.setattr(email_sync, "get_reader", lambda _settings: reader)
    result, synced = run_cli("gmail", "sync", "--no-llm")
    assert result.exit_code == 0, result.output
    assert synced["ok"] is True and synced["dry_run"] is False and synced["cost_usd"] == 0.0
    assert synced["scanned"] == 4  # the three recorded API messages + the invite
    action = next(a for a in synced["actions"] if a["message_id"] == OA_MESSAGE_ID)
    assert action["job_id"] == job_id and action["category"] == "oa_invite"
    assert action["evidence"] == "ats" and action["changed"] is True  # a strong match only
    assert (action["from_status"], action["to_status"]) == ("Applied", "OA")
    assert [u["job_id"] for u in synced["jobs"] if u["changed"]] == [job_id]
    assert synced["new_interviews"] == [job_id]
    assert synced["prep_commands"] == [f"/prep {job_id} --stage OA --date {deadline.isoformat()}"]
    job = _job(settings, job_id)
    assert job.status is JobStatus.OA
    assert (job.next_deadline, job.next_deadline_label) == (deadline, "OA 截止")
    assert job.gmail_thread_id == OA_MESSAGE_ID
    # read-only: only messages.list / get were called (the fake refuses anything else)
    assert {kind for kind, _ in service.calls} == {"list", "get"}

    result, again = run_cli("gmail", "sync", "--no-llm")
    assert result.exit_code == 0, result.output
    assert (again["already_processed"], again["actions"], again["changed_jobs"]) == (4, [], 0)


# ── 5. prep ─────────────────────────────────────────────────────────────────────────────────


def _prep(settings: Settings, job_id: str, deadline: date) -> str:
    """The /prep command sync-gmail named, on recorded pages outside the vault → 备战手册."""
    vault = settings.paths
    assert not INTEL_PAGES.resolve().is_relative_to(vault.root.resolve())
    result, prep = run_cli(
        "prep", "run", job_id, "--stage", "OA", "--date", deadline.isoformat(),
        "--fixture", str(INTEL_RESULTS), "--fixture-dir", str(INTEL_PAGES),
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    doc = f"04_Interviews/{deadline.isoformat()}_Contoso-Payments_OA_Prep.md"
    assert (prep["path"], prep["job_id"], prep["company"]) == (doc, job_id, COMPANY)
    assert (prep["stage"], prep["interview_date"], prep["days_left"]) == (
        "OA",
        deadline.isoformat(),
        OA_DAYS,
    )
    assert (prep["method"], prep["offline"], prep["created"]) == ("heuristic", True, True)
    assert prep["sources"] == 2 and prep["unverified"] == 0 and prep["suspicious"] == 0
    assert prep["corroborated"] >= 1 and prep["top_questions"][0]["credibility"] == "多源印证"
    text = (vault.root / doc).read_text(encoding="utf-8")
    assert f'job_id: "{job_id}"' in text and "intel_offline: true" in text  # marked as recorded
    assert "## 高频题" in text and "## 我的笔记" in text
    job = _job(settings, job_id)
    assert job.prep_doc == prep["prep_doc"] == f"[[{doc.removesuffix('.md')}]]"  # linked
    return doc


# ── 6. morning brief ────────────────────────────────────────────────────────────────────────


def _brief(settings: Settings, job_id: str, day: date, deadline: date, prep_doc: str) -> None:
    """Offline brief → briefing lists the OA deadline and the prep doc; board; validate."""
    vault = settings.paths
    result, brief = run_cli("brief", "run", "--skip-gmail", "--skip-scout", "--no-notify")
    assert result.exit_code == 0, result.output
    assert brief["ok"] is True and brief["written"] is True and brief["dry_run"] is False
    assert (brief["notified"], brief["notifications"]) == (False, [])
    assert brief["date"] == day.isoformat()
    assert brief["path"] == f"05_Daily_Briefings/{day.isoformat()}_Briefing.md"
    steps = {s["name"]: s["status"] for s in brief["steps"]}
    assert steps == {
        "gmail": "skipped",
        "scout": "skipped",
        "prep": "skipped",
        "excel": "ok",
        "board": "ok",
    }
    due = f"{COMPANY} · OA 截止 {deadline.isoformat()}（还剩 {OA_DAYS} 天）"
    assert due in brief["summary_lines"]
    briefing = (vault.root / brief["path"]).read_text(encoding="utf-8")
    note_stem = vault_io.find_job(vault, job_id).path.stem
    countdown = [
        line
        for line in briefing.split("## 面试倒计时", 1)[1].split("\n## ", 1)[0].splitlines()
        if note_stem in line
    ]
    assert len(countdown) == 1, briefing
    assert "OA 截止" in countdown[0] and deadline.isoformat() in countdown[0]
    assert f"[[{Path(prep_doc).stem}\\|备战手册]]" in countdown[0]  # the prep doc, linked

    record = vault_io.find_job(vault, job_id)
    board_text = board.board_path(vault).read_text(encoding="utf-8")
    assert board.card_line(record) in lane_cards(board_text, JobStatus.OA)
    assert board_text.count(f"[[{note_stem}|") == 1  # in exactly one lane

    result, validated = run_cli("vault", "validate")
    assert result.exit_code == 0, result.output
    assert validated["ok"] is True and validated["errors"] == [] and validated["checked"] > 0


# ── 7. Excel ────────────────────────────────────────────────────────────────────────────────


def _export(settings: Settings, job_id: str, day: date, deadline: date) -> None:
    """``export excel`` → tracker.xlsx has the job, in OA, with its dates; the note agrees."""
    vault = settings.paths
    result, exported = run_cli("export", "excel")
    assert result.exit_code == 0, result.output
    assert Path(exported["path"]) == vault.tracker_xlsx and exported["by_status"]["OA"] >= 1
    row = tracker_row(vault.tracker_xlsx, job_id)
    assert (row["company"], row["role"], row["status"], row["tier"], row["match_score"]) == (
        COMPANY,
        ROLE,
        "OA",
        "A",
        100,
    )
    assert row["next_deadline"].date() == deadline and row["applied_date"].date() == day

    result, shown = run_cli("vault", "show", job_id)
    assert result.exit_code == 0, result.output
    assert [entry["text"].split("：", 1)[0] for entry in shown["timeline"][:3]] == [
        "状态 Applied → OA",
        "状态 Tailored → Applied（通过 /apply 提交，回执已存档）",
        "状态 Discovered → Tailored（已生成定制简历）",
    ]
