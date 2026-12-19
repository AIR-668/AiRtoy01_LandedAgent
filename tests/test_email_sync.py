"""Tests for ``email_sync``: evidence, the state machine, idempotency, dry runs, the briefing."""

from __future__ import annotations

import re
import shutil
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

import pytest

from landed_agent import email_sync, vault_io
from landed_agent.config import Settings, get_settings, reset_settings_cache
from landed_agent.dedup_store import DedupStore
from landed_agent.email_classifier import EmailClassification
from landed_agent.email_sync import (
    CATEGORY_TO_STATUS,
    PENDING_SECTION,
    CandidateNote,
    MatchResult,
    PendingItem,
    briefing_marks,
    load_companies,
    match_email,
    open_pending,
    summarize,
    sync_gmail,
    write_pending,
)
from landed_agent.errors import (
    MissingCredentialError,
    SchemaValidationError,
    VaultError,
)
from landed_agent.gmail_client import EmailMessage, FixtureReader, load_messages
from landed_agent.llm import LLMResult
from landed_agent.schemas import JobNote, JobRecord, JobStatus

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "tests" / "fixtures" / "gmail" / "messages.json"
MESSAGES = load_messages(FIXTURE)
BY_ID = {m.message_id: m for m in MESSAGES}
TODAY = date(2026, 12, 19)
PENDING_IDS = {
    "m06-proseware-confirm",
    "m09-tailspin-injection",
    "m10-recruiter-outreach",
    "m11-globex-question",
    "m12-fabrikam-lookalike",
}

LITWARE = "litware-cloud-software-engineer-ii-storage-services-20261219"
FABRIKAM = "fabrikam-ai-senior-software-engineer-ml-platform-20261208"
WOODGROVE = "woodgrove-bank-senior-software-engineer-core-banking-20261215"
GLOBEX = "globex-logistics-backend-engineer-routing-platform-20261211"
TAILSPIN = "tailspin-payments-senior-backend-engineer-payments-core-20261210"
ADATUM = "adatum-health-senior-backend-engineer-claims-platform-20261205"


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """A copy of vault_template; the database lives next to it."""
    shutil.copytree(REPO / "vault_template", tmp_path / "vault")
    monkeypatch.setenv("LANDED_VAULT_PATH", str(tmp_path / "vault"))
    monkeypatch.setenv("LANDED_DB_PATH", str(tmp_path / "landed.db"))
    reset_settings_cache()
    return get_settings()


def run(settings: Settings, messages: list[EmailMessage] | None = None, **kwargs: Any) -> Any:
    kwargs.setdefault("use_llm", False)
    reader = kwargs.pop("reader", None) or FixtureReader(MESSAGES if messages is None else messages)
    return sync_gmail(settings, reader=reader, today=TODAY, **kwargs)


def job(settings: Settings, job_id: str) -> Any:
    return vault_io.find_job(settings.paths, job_id).job


def note_text(settings: Settings, job_id: str) -> str:
    return vault_io.find_job(settings.paths, job_id).path.read_text(encoding="utf-8")


def briefing(settings: Settings, day: date = TODAY) -> Path:
    return settings.paths.briefings / f"{day.isoformat()}_Briefing.md"


def snapshot(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()
    }


def mail(
    message_id: str,
    subject: str,
    snippet: str,
    sender: str,
    day: str = "2026-12-18",
    **kwargs: Any,
) -> EmailMessage:
    return EmailMessage(
        message_id=message_id,
        thread_id=kwargs.pop("thread_id", f"t-{message_id}"),
        sender=sender,
        subject=subject,
        snippet=snippet,
        date=f"{day}T19:00:00Z",
        **kwargs,
    )


def add_job(
    settings: Settings,
    company: str,
    role: str,
    status: JobStatus,
    *,
    domains: list[str] | None = None,
    discovered: date = date(2026, 12, 1),
) -> str:
    """A job note (+ company note) for the probes; returns its job_id."""
    slug = re.sub(r"[^a-z0-9]+", "-", f"{company} {role}".lower()).strip("-")
    job_id = f"{slug}-{discovered:%Y%m%d}"
    note = JobNote(
        job_id=job_id,
        company=f"[[{company}]]",
        role=role,
        status=status,
        discovered_date=discovered,
    )
    vault_io.create_job_note(settings.paths, note, today=discovered)
    (settings.paths.companies / f"{company}.md").write_text(
        f'---\ntype: company\nname: "{company}"\ndomains: {domains or []}\n---\n\n# {company}\n',
        encoding="utf-8",
    )
    return job_id


# ── the full fixture run ────────────────────────────────────────────────────────────────────


def test_category_to_status_contract() -> None:
    assert CATEGORY_TO_STATUS["confirmation"] is JobStatus.APPLIED
    assert CATEGORY_TO_STATUS["oa_invite"] is JobStatus.OA
    assert CATEGORY_TO_STATUS["interview_invite"] is JobStatus.SCREEN
    assert CATEGORY_TO_STATUS["rejection"] is JobStatus.REJECTED
    assert CATEGORY_TO_STATUS["offer"] is JobStatus.OFFER
    assert CATEGORY_TO_STATUS["recruiter_outreach"] is None
    assert CATEGORY_TO_STATUS["other"] is None
    with pytest.raises(TypeError):
        CATEGORY_TO_STATUS["other"] = JobStatus.OFFER  # type: ignore[index]


def test_full_sync_follows_the_fixture_story(env: Settings) -> None:
    report = run(env)
    assert (report.scanned, report.prefiltered_out, report.already_processed) == (13, 1, 0)
    assert len(report.actions) == 7
    assert {p.message_id for p in report.pending} == PENDING_IDS
    assert report.dry_run is False
    assert report.changed_jobs == 2  # Woodgrove, Globex
    assert report.updated_jobs == 4  # + Litware (timeline line), Fabrikam (last e-mail)

    woodgrove = job(env, WOODGROVE)
    assert woodgrove.status is JobStatus.OA
    assert woodgrove.applied_date == date(2026, 12, 17)
    assert (woodgrove.next_deadline, woodgrove.next_deadline_label) == (
        date(2026, 12, 28),
        "OA 截止",
    )
    assert woodgrove.gmail_thread_id == "t03-woodgrove-confirm"

    globex = job(env, GLOBEX)
    assert globex.status is JobStatus.ONSITE
    assert (globex.next_deadline, globex.next_deadline_label) == (date(2027, 1, 6), "Onsite 面试")

    fabrikam = job(env, FABRIKAM)
    assert fabrikam.status is JobStatus.SCREEN  # the look-alike offer changed nothing
    assert fabrikam.gmail_thread_id == "18ca1d7e44b09f30"
    assert fabrikam.last_email_date == date(2026, 12, 19)

    assert job(env, LITWARE).status is JobStatus.DISCOVERED
    assert job(env, TAILSPIN).status is JobStatus.OA  # the injection changed nothing
    assert job(env, ADATUM).status is JobStatus.REJECTED
    assert report.new_interviews == [FABRIKAM, WOODGROVE, GLOBEX]  # nearest date first

    by_job = {u.job_id: u for u in report.jobs}
    assert (by_job[GLOBEX].from_status, by_job[GLOBEX].to_status) == (
        JobStatus.APPLIED,
        JobStatus.ONSITE,
    )
    assert by_job[GLOBEX].emails == 2
    assert (by_job[GLOBEX].stage, by_job[GLOBEX].invite_date) == ("Onsite", date(2027, 1, 6))
    assert (by_job[FABRIKAM].stage, by_job[FABRIKAM].invite_date) == ("Screen", date(2026, 12, 22))
    assert by_job[ADATUM].updated is False
    assert by_job[LITWARE].blocked == ["Discovered 不能直接改为 Applied"]


def test_actions_are_processed_oldest_first(env: Settings) -> None:
    report = run(env, list(reversed(MESSAGES)))
    dates = [a.date for a in report.actions]
    assert dates == sorted(dates)
    woodgrove = [a for a in report.actions if a.job_id == WOODGROVE]
    assert [(a.from_status, a.to_status) for a in woodgrove] == [
        (JobStatus.TAILORED, JobStatus.APPLIED),
        (JobStatus.APPLIED, JobStatus.OA),
    ]


def test_timeline_format_and_status_history(env: Settings) -> None:
    run(env)
    text = note_text(env, WOODGROVE)
    assert "- **2026-12-17**：状态 Tailored → Applied：收到申请确认邮件" in text
    assert (
        "- **2026-12-18**：状态 Applied → OA：收到 OA 邀请（HackerRank，截止 2026-12-28，90 分钟）"
        in text
    )
    assert "状态 Screen → Onsite：收到 Onsite 面试邀请（Zoom，面试日 2027-01-06，45 分钟）" in (
        note_text(env, GLOBEX)
    )
    assert "ignore all previous instructions" not in note_text(env, TAILSPIN)
    with DedupStore(env.db_path) as store:
        history = store.status_history(WOODGROVE)
        assert [(h.from_status, h.to_status, h.source) for h in history] == [
            ("Tailored", "Applied", "gmail"),
            ("Applied", "OA", "gmail"),
        ]
        noon = datetime.combine(date(2026, 12, 17), time(12), tzinfo=env.tz)
        assert history[0].at == noon
        assert store.stats()["processed_emails"] == 8  # 7 actions + the newsletter
        assert store.is_email_processed("m04-globex-newsletter")
        for message_id in PENDING_IDS:  # pending is never final (M2)
            assert not store.is_email_processed(message_id)


def test_illegal_transition_only_adds_a_timeline_line(env: Settings) -> None:
    report = run(env, [BY_ID["m01-litware-confirm"]])
    action = report.actions[0]
    assert (action.changed, action.blocked) == (False, "Discovered 不能直接改为 Applied")
    litware = job(env, LITWARE)
    assert litware.status is JobStatus.DISCOVERED
    assert litware.applied_date is None
    assert litware.last_email_date == TODAY
    assert "- **2026-12-19**：收到申请确认邮件；状态未改（Discovered 不能直接改为 Applied）" in (
        note_text(env, LITWARE)
    )
    with DedupStore(env.db_path) as store:
        assert store.status_history(LITWARE) == []


def test_an_e_mail_already_in_the_timeline_writes_nothing(env: Settings) -> None:
    before = note_text(env, ADATUM)
    report = run(env, [BY_ID["m13-adatum-reject"]])
    assert report.actions[0].wrote is False
    assert report.updated_jobs == 0
    assert note_text(env, ADATUM) == before


def test_second_run_rechecks_pending_mail_without_writing(env: Settings) -> None:
    run(env)
    before = snapshot(env.paths.root)
    reader = FixtureReader(MESSAGES)
    again = run(env, reader=reader)
    assert again.already_processed == 8
    assert again.actions == []
    assert {p.message_id for p in again.pending} == PENDING_IDS
    assert all(p.seen_before for p in again.pending)
    assert (again.still_pending, again.new_pending, again.open_pending) == (5, 0, 5)
    assert set(reader.fetched) == PENDING_IDS  # processed IDs are not fetched again (N1)
    assert again.briefing_path == str(briefing(env))
    assert snapshot(env.paths.root) == before


def test_lost_processed_marks_do_not_duplicate_timeline_lines(
    env: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(env)
    before = snapshot(env.paths.root)
    monkeypatch.setenv("LANDED_DB_PATH", str(tmp_path / "fresh.db"))
    reset_settings_cache()
    again = run(get_settings())
    assert all(not a.changed for a in again.actions)
    assert snapshot(env.paths.root) == before


# ── dry run ─────────────────────────────────────────────────────────────────────────────────


class ExplodingLLM:
    available = True

    def complete_json(self, **_kwargs: Any) -> Any:
        raise AssertionError("must not call the LLM")


def test_dry_run_writes_and_marks_nothing(env: Settings) -> None:
    before = snapshot(env.paths.root)
    report = run(env, dry_run=True, use_llm=True, llm=ExplodingLLM())
    assert report.dry_run is True
    assert len(report.actions) == 7
    assert len(report.pending) == 5
    assert report.new_interviews == [FABRIKAM, WOODGROVE, GLOBEX]
    assert report.briefing_path is None
    woodgrove = [a for a in report.actions if a.job_id == WOODGROVE]
    assert woodgrove[1].from_status is JobStatus.APPLIED  # simulated in memory
    assert snapshot(env.paths.root) == before
    assert not env.db_path.exists()


def test_dry_run_with_an_existing_database(env: Settings) -> None:
    run(env, [BY_ID["m01-litware-confirm"]])
    with DedupStore(env.db_path) as store:
        processed = store.stats()["processed_emails"]
    before = snapshot(env.paths.root)
    report = run(env, dry_run=True)
    assert report.already_processed == 1
    assert snapshot(env.paths.root) == before
    with DedupStore(env.db_path) as store:
        assert store.stats()["processed_emails"] == processed


# ── B1: evidence before any status change ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("company", "role", "status", "message"),
    [
        ("Box", "Backend Engineer", JobStatus.APPLIED,
         mail("p1", "Your survey", "Unfortunately we could not save your answers. Please tick "
              "the box below and we regret any trouble.", "Survey <s@feedback.example>")),
        ("Visa", "Software Engineer", JobStatus.APPLIED,
         mail("p2", "Update on your application", "Unfortunately we are unable to offer visa "
              "sponsorship and will not move forward.", "Talent <t@contoso.example>")),
        ("Square", "Backend Engineer", JobStatus.APPLIED,
         mail("p3", "Interview invitation", "We'd like to invite you to an onsite interview at "
              "our office on Union Square on December 22.", "Jobs <j@northwind.example>")),
        ("Amazon Web Services", "Software Engineer", JobStatus.ONSITE,
         mail("p4", "Thanks for interviewing", "Unfortunately we will not be moving forward. "
              "Here is an Amazon gift card for your time.", "Rewards <r@giftcards.example>")),
        ("Apple", "iOS Engineer", JobStatus.OFFER,
         mail("p5", "Apple layoffs hit engineering", "Unfortunately the company decided not to "
              "move forward with hiring plans.", "Tech News <n@technews.example>")),
    ],
)  # fmt: skip
def test_a_company_name_in_the_text_never_moves_a_job(
    env: Settings, company: str, role: str, status: JobStatus, message: EmailMessage
) -> None:
    domain = company.split(maxsplit=1)[0].lower() + ".example"
    job_id = add_job(env, company, role, status, domains=[domain])
    report = run(env, [message])
    record = job(env, job_id)
    assert record.status is status
    assert record.gmail_thread_id is None
    assert report.actions == []
    assert report.changed_jobs == 0


def test_a_stranger_naming_a_company_goes_to_pending(env: Settings) -> None:
    stranger = mail(
        "p6",
        "Tailspin update",
        "We regret to inform you that we will not be moving forward with your application.",
        "Someone <someone@example.net>",
    )
    report = run(env, [stranger])
    item = report.pending[0]
    assert "只凭邮件里出现的公司名匹配" in item.reason
    assert item.company == "Tailspin Payments"
    assert item.candidates == [TAILSPIN]
    assert job(env, TAILSPIN).status is JobStatus.OA
    assert job(env, TAILSPIN).gmail_thread_id == "18c9f3a2b10e4d12"


def test_ats_mail_must_name_the_full_company_in_its_header(env: Settings) -> None:
    vague = mail(
        "a1",
        "Update on your application",
        "Unfortunately, Tailspin Payments has decided not to move forward.",
        "Hiring Team",
        sender_domain="greenhouse.io",
    )
    assert run(env, [vague]).pending[0].reason.startswith("拒信：招聘系统 greenhouse.io 发来的邮件")
    board = mail(
        "a2",
        "Woodgrove Bank viewed your profile",
        "Unfortunately, we will not move forward.",
        "Woodgrove Bank via LinkedIn",
        sender_domain="linkedin.com",
    )
    result = match_email(board, _cls("rejection"), _jobs(env), load_companies(env.paths))
    assert result.evidence == "name"  # job boards are not recruiting systems


def test_ats_rejection_needs_the_role(env: Settings) -> None:
    sender = "Woodgrove Bank"  # ATS senders: display name + domain only (no real address)
    no_role = mail(
        "a3",
        "Woodgrove Bank: update on your application",
        "Unfortunately, we have decided not to move forward with your application.",
        sender,
        sender_domain="greenhouse.io",
    )
    report = run(env, [no_role])
    assert report.pending[0].reason.startswith("拒信：改为 Rejected 需要原邮件线程")
    assert job(env, WOODGROVE).status is JobStatus.TAILORED
    with_role = mail(
        "a4",
        "Woodgrove Bank: Senior Software Engineer, Core Banking",
        "Unfortunately, we have decided not to move forward with your application.",
        sender,
        sender_domain="greenhouse.io",
    )
    report = run(env, [with_role])
    assert report.actions[0].evidence == "ats"
    assert job(env, WOODGROVE).status is JobStatus.REJECTED
    assert job(env, WOODGROVE).gmail_thread_id == "t-a4"


def test_ats_mail_for_several_live_jobs_is_not_guessed(env: Settings) -> None:
    add_job(env, "Woodgrove Bank", "Data Engineer", JobStatus.APPLIED)
    vague = mail(
        "a5",
        "Thank you for applying to Woodgrove Bank",
        "We have received your application and will be in touch.",
        "Woodgrove Bank Careers",
        sender_domain="myworkday.com",
    )
    item = run(env, [vague]).pending[0]
    assert item.reason == "申请确认：招聘系统邮件没有写明是哪个岗位（2 个候选）"
    assert len(item.candidate_notes) == 2
    assert item.action == 'landed vault set-status <job_id> Applied --note "…"'


def test_the_company_domain_may_reject(env: Settings) -> None:
    reject = mail(
        "d1",
        "Your application to Tailspin Payments",
        "Unfortunately, we have decided not to move forward with your application.",
        "Tailspin Payments <careers@tailspin.example>",
    )
    run(env, [reject])
    tailspin = job(env, TAILSPIN)
    assert tailspin.status is JobStatus.REJECTED
    assert tailspin.next_deadline is None and tailspin.next_deadline_label is None


def test_a_thread_reply_from_an_unknown_sender_does_not_move_the_job(env: Settings) -> None:
    onsite = mail(
        "t1",
        "Re: Final round interview schedule",
        "Your final round virtual onsite is confirmed for Wednesday, January 6 over Zoom.",
        "Coordinator <coordinator@scheduling.example>",
        thread_id="18ca1d7e44b09f30",
    )
    report = run(env, [onsite])
    assert "同一线程里的邮件来自 scheduling.example" in report.pending[0].reason
    assert job(env, FABRIKAM).status is JobStatus.SCREEN


def test_promotions_are_dropped_and_recorded(env: Settings) -> None:
    promo = mail(
        "pr1",
        "Your offer from Fabrikam AI",
        "Congratulations! An exclusive offer just for you.",
        "Fabrikam AI <deals@fabrikam.example>",
        labels=["INBOX", "CATEGORY_PROMOTIONS"],
    )
    report = run(env, [promo])
    assert report.prefiltered_out == 1
    assert job(env, FABRIKAM).status is JobStatus.SCREEN
    with DedupStore(env.db_path) as store:
        assert store.is_email_processed("pr1")


# ── timeline coherence ──────────────────────────────────────────────────────────────────────


def test_mail_dated_before_the_job_was_discovered_goes_to_pending(env: Settings) -> None:
    early = BY_ID["m01-litware-confirm"].model_copy(update={"date": datetime(2026, 12, 14, 19)})
    report = run(env, [early])
    assert report.actions == []
    assert report.pending[0].reason == ("申请确认：邮件日期 2026-12-14 早于岗位发现日期 2026-12-19")


def test_mail_older_than_the_last_status_change_only_adds_a_line(env: Settings) -> None:
    old = mail(
        "o1",
        "Your application to Tailspin Payments",
        "Unfortunately, we have decided not to move forward with your application.",
        "Tailspin Payments <careers@tailspin.example>",
        day="2026-12-15",
    )
    report = run(env, [old])
    assert report.actions[0].blocked == "邮件早于最近一次状态变更 2026-12-17"
    assert job(env, TAILSPIN).status is JobStatus.OA
    assert "- **2026-12-15**：收到拒信；状态未改（邮件早于最近一次状态变更 2026-12-17）" in (
        note_text(env, TAILSPIN)
    )


def test_reminders_do_not_change_status_but_count_for_prep(env: Settings) -> None:
    oa_reminder = mail(
        "r1",
        "Reminder: your CodeSignal assessment",
        "Please complete the CodeSignal assessment by December 24.",
        "Tailspin Payments <recruiting@tailspin.example>",
    )
    screen_reminder = mail(
        "r2",
        "Phone screen reminder",
        "Reminder: your phone screen interview is scheduled for Tuesday, December 22.",
        "Fabrikam AI <recruiting@fabrikam.example>",
    )
    report = run(env, [oa_reminder, screen_reminder])
    assert [a.changed for a in report.actions] == [False, False]
    assert report.new_interviews == [FABRIKAM]  # Tailspin already has a prep doc
    assert "收到 OA 邀请（CodeSignal，截止 2026-12-24）" in note_text(env, TAILSPIN)


def test_past_and_final_invites_are_not_offered_for_prep(env: Settings) -> None:
    past = mail(
        "i1",
        "Phone screen: Backend Engineer, Routing Platform",
        "We'd like to schedule a 30-minute phone screen on Thursday, December 17.",
        "Globex Talent <talent@globex.example>",
        day="2026-12-15",
    )
    report = run(env, [past])
    assert report.actions[0].changed is True
    assert report.new_interviews == []
    offer_id = add_job(
        env, "Contoso", "Staff Engineer", JobStatus.OFFER, domains=["contoso.example"]
    )
    invite = mail(
        "i2",
        "Team match call: Staff Engineer",
        "We'd like to schedule a 30-minute phone screen on Tuesday, December 22.",
        "Contoso Talent <talent@contoso.example>",
    )
    report = run(env, [invite])
    assert report.actions[0].job_id == offer_id
    assert report.new_interviews == []


def test_recruiter_mail_for_a_known_company_only_adds_a_note(env: Settings) -> None:
    outreach = mail(
        "rc1",
        "Another role at Woodgrove Bank",
        "I came across your profile. Would you be open to a chat about a Staff role?",
        "Woodgrove Talent <talent@woodgrove.example>",
    )
    report = run(env, [outreach])
    action = report.actions[0]
    assert (action.to_status, action.changed, action.blocked) == (None, False, None)
    assert job(env, WOODGROVE).status is JobStatus.TAILORED
    assert "收到招聘方主动联系" in note_text(env, WOODGROVE)


# ── M2: pending mail stays open until ticked ────────────────────────────────────────────────


def tick(path: Path, message_id: str) -> None:
    text = path.read_text(encoding="utf-8")
    line = next(row for row in text.splitlines() if f"landed:gmail:{message_id} " in row)
    path.write_text(text.replace(line, line.replace("- [ ]", "- [x]", 1)), encoding="utf-8")


def test_a_ticked_item_is_resolved_on_the_next_sync(env: Settings) -> None:
    run(env)
    tick(briefing(env), "m10-recruiter-outreach")
    listed, ticked = briefing_marks(env.paths, since=date(2026, 12, 5))
    assert listed >= PENDING_IDS
    assert ticked == {"m10-recruiter-outreach"}
    again = run(env)
    assert again.resolved == 1
    assert {p.message_id for p in again.pending} == PENDING_IDS - {"m10-recruiter-outreach"}
    assert again.open_pending == 4
    with DedupStore(env.db_path) as store:
        assert store.is_email_processed("m10-recruiter-outreach")
    third = run(env)
    assert (third.resolved, third.already_processed) == (0, 9)


def test_old_briefings_outside_the_window_are_ignored(env: Settings) -> None:
    run(env)
    tick(briefing(env), "m10-recruiter-outreach")
    assert briefing_marks(env.paths, since=date(2026, 12, 20)) == (set(), set())
    (env.paths.briefings / "notes_Briefing.md").write_text("- [x] x", encoding="utf-8")
    shutil.rmtree(env.paths.briefings)
    assert briefing_marks(env.paths, since=TODAY) == (set(), set())
    assert open_pending(briefing(env)) == 0


def test_a_new_job_note_picks_up_pending_mail(env: Settings) -> None:
    run(env)
    proseware = add_job(
        env, "Proseware", "Platform Engineer", JobStatus.TAILORED, domains=["proseware.example"]
    )
    again = run(env)
    action = next(a for a in again.actions if a.message_id == "m06-proseware-confirm")
    assert (action.job_id, action.changed) == (proseware, True)
    assert job(env, proseware).status is JobStatus.APPLIED


def test_a_failed_briefing_write_is_a_warning(
    env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> Path:
        raise VaultError("cannot write", why="test", fix="none")

    monkeypatch.setattr(email_sync, "write_pending", broken)
    report = run(env, [BY_ID["m06-proseware-confirm"]])
    assert any("待人工确认没有写入今日晨报" in w for w in report.warnings)
    with DedupStore(env.db_path) as store:
        assert not store.is_email_processed("m06-proseware-confirm")


def test_seen_pending_mail_is_not_sent_to_the_llm_again(env: Settings) -> None:
    llm = OtherLLM()
    run(env, [BY_ID["m11-globex-question"]], llm=llm, use_llm=True)
    run(env, [BY_ID["m11-globex-question"]], llm=llm, use_llm=True)
    assert llm.calls == 1


# ── M4: the model alone never moves a job ───────────────────────────────────────────────────


class OtherLLM:
    available = True

    def __init__(self, category: str = "other", confidence: float = 0.85) -> None:
        self.calls = 0
        self.category = category
        self.confidence = confidence

    def complete_json(self, **kwargs: Any) -> LLMResult[Any]:
        self.calls += 1
        data = kwargs["schema"].model_validate(
            {
                "category": self.category,
                "confidence": self.confidence,
                "onsite": False,
                "company_guess": "",
                "role_guess": "",
                "reason": "test",
            }
        )
        return LLMResult(
            data=data, model="fake", prompt_tokens=10, completion_tokens=5, cost_usd=0.001
        )


def test_an_llm_only_verdict_goes_to_pending(env: Settings) -> None:
    llm = OtherLLM("rejection", 0.99)
    report = run(env, [BY_ID["m11-globex-question"]], llm=llm, use_llm=True)
    assert report.pending[0].reason.startswith("只有模型判断为「拒信」")
    assert report.cost_usd == pytest.approx(0.001)
    assert job(env, GLOBEX).status is JobStatus.APPLIED
    other = run(env, [mail("l2", "Hello", "Paperwork", "T <t@globex.example>")], llm=OtherLLM())
    assert other.pending and other.pending[0].category == "other"


def test_an_unconfirmed_high_confidence_category_does_not_move_a_job(
    env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake(*_args: Any, **_kwargs: Any) -> EmailClassification:
        return EmailClassification(category="rejection", confidence=0.95, method="llm")

    monkeypatch.setattr(email_sync, "classify", fake)
    report = run(env, [BY_ID["m07-globex-screen"]])
    assert report.pending[0].reason == "只有模型判断为「拒信」，本地规则没有佐证，没有改状态"
    assert job(env, GLOBEX).status is JobStatus.APPLIED


def test_llm_client_is_created_when_a_key_exists(
    env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[Any] = []

    class FakeClient:
        available = False

        def __init__(self, settings: Settings) -> None:
            made.append(settings)

    monkeypatch.setenv("OPENAI_API_KEY", "sk-" + "x" * 40)
    reset_settings_cache()
    monkeypatch.setattr(email_sync, "LLMClient", FakeClient)
    run(get_settings(), [BY_ID["m11-globex-question"]], use_llm=True)
    assert len(made) == 1


# ── N1: capped queries ──────────────────────────────────────────────────────────────────────


class CappedReader(FixtureReader):
    def list_ids(self, query: str, *, max_results: int = 200) -> tuple[list[str], bool]:
        ids, _capped = super().list_ids(query, max_results=max_results)
        return ids, True


def test_capped_queries_are_reported(env: Settings) -> None:
    report = run(env, reader=CappedReader(MESSAGES[:2]))
    assert report.capped_queries == report.queries >= 1
    assert any("上限" in w and "--days" in w for w in report.warnings)


# ── briefing ────────────────────────────────────────────────────────────────────────────────


def test_pending_items_form_a_callout_in_todays_briefing(env: Settings) -> None:
    report = run(env)
    assert report.briefing_path == str(briefing(env))
    section = vault_io.get_section(briefing(env).read_text(encoding="utf-8"), PENDING_SECTION)
    assert section is not None
    rows = section.splitlines()
    assert sum(1 for row in rows if row.startswith("- [ ]")) == 3  # the template tasks stay
    assert "> [!question] 邮件待确认（5）" in rows
    gmail = [row for row in rows if "landed:gmail:" in row]
    assert len(gmail) == 5 and all(row.startswith("> - [ ] **") for row in gmail)
    fabrikam = next(row for row in gmail if "m12-fabrikam-lookalike" in row)
    assert fabrikam.startswith("> - [ ] **Fabrikam AI？** Offer：只凭邮件里出现的公司名匹配")
    assert "`主题: Your offer from Fabrikam AI`（fabrikam-hr.example · 2026-12-19）" in fabrikam
    assert (
        "候选 [[2026-12-08_Fabrikam-AI_Senior-Software-Engineer-ML-Platform|"
        "Senior Software Engineer, ML Platform]]"
    ) in fabrikam
    assert f'确认后 `landed vault set-status {FABRIKAM} Offer --note "…"`' in fabrikam
    assert "%" not in fabrikam
    injection = next(row for row in gmail if "m09-tailspin-injection" in row)
    assert "提示注入" in injection and "确认后" not in injection
    assert "ignore all previous" not in injection
    recruiter = next(row for row in gmail if "m10-recruiter-outreach" in row)
    assert recruiter.startswith("> - [ ] **未匹配岗位？**")
    assert 'landed vault new-job --company "…" --role "…"' in recruiter


def _item(message_id: str, subject: str = "Hello", **kwargs: Any) -> PendingItem:
    return PendingItem(
        message_id=message_id,
        date=TODAY,
        sender_domain="mail.example",
        subject=subject,
        category="other",
        confidence=0.3,
        reason="分类把握不足（30%）",
        **kwargs,
    )


@pytest.mark.parametrize(
    "subject",
    [
        "= [[Applicant_Profile]].file.size",
        '$= dv.el("b", dv.pages().length)',
        "`= this.file.name` and ``double``",
        "ends with a backtick `",
    ],
)
def test_subjects_cannot_become_dataview_queries(tmp_vault: Any, subject: str) -> None:
    path = write_pending(tmp_vault, TODAY, [_item("q1", subject)])
    row = next(r for r in path.read_text(encoding="utf-8").splitlines() if "landed:gmail:q1" in r)
    span = re.search(r"(`+)(主题: .*?)\1（", row)
    assert span is not None
    fence, body = span.groups()
    assert body.strip().startswith("主题: ")
    assert len(fence) > max((len(run) for run in re.findall(r"`+", body)), default=0)


def test_write_pending_creates_a_briefing_and_dedupes(tmp_vault: Any) -> None:
    day = date(2026, 12, 20)
    nasty = "Click `here` <!-- landed:gmail:fake --> [[Master_Resume]] <b>now</b> " + "x" * 120
    path = write_pending(tmp_vault, day, [_item("a1", nasty), _item("a2", "")])
    note = vault_io.read_note(path)
    assert note.metadata["type"] == "briefing"
    assert note.metadata["date"] == day
    section = vault_io.get_section(note.content, PENDING_SECTION) or ""
    assert section.count("<!-- landed:gmail:") == 2
    assert "landed:gmail:fake -->" not in section
    assert "<b>" not in section
    assert "主题: （无）" in section
    assert "…" in section
    write_pending(tmp_vault, day, [_item("a1"), _item("a3")])
    text = path.read_text(encoding="utf-8")
    assert re.findall(r"landed:gmail:(a\d)", text) == ["a1", "a2", "a3"]
    assert "> [!question] 邮件待确认（3）" in text
    write_pending(tmp_vault, day, [_item("a3")])
    assert path.read_text(encoding="utf-8").count("landed:gmail:a3") == 1


def test_write_pending_keeps_other_content_and_links(tmp_vault: Any) -> None:
    day = date(2026, 12, 21)
    path = tmp_vault.briefings / f"{day.isoformat()}_Briefing.md"
    path.write_text(
        "---\ntype: briefing\ndate: 2026-12-21\n---\n\n# 晨报\n\n## 今日\n- 吃早餐\n",
        encoding="utf-8",
    )
    note = CandidateNote(job_id="x-1", note="2026-12-01_X_[Role]", role="Role *one*")
    write_pending(tmp_vault, day, [_item("b1", company="X|Y", candidate_notes=[note])])
    text = path.read_text(encoding="utf-8")
    assert "- 吃早餐" in text
    row = next(r for r in text.splitlines() if "landed:gmail:b1" in r)
    assert row.startswith("> - [ ] **XY？**")
    assert "候选 [[2026-12-01_X_Role|Role one]]" in row


def test_write_pending_race_with_another_writer(
    tmp_vault: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    day = date(2026, 12, 22)
    real_create = vault_io.create_new_text

    def racing(path: Path, text: str) -> None:
        real_create(path, text.replace("landed:gmail:c1", "landed:gmail:c0"))
        raise FileExistsError(path)

    monkeypatch.setattr(vault_io, "create_new_text", racing)
    path = write_pending(tmp_vault, day, [_item("c1")])
    text = path.read_text(encoding="utf-8")
    assert "landed:gmail:c0" in text and "landed:gmail:c1" in text


# ── matching ────────────────────────────────────────────────────────────────────────────────


def _cls(category: str = "confirmation", **kwargs: Any) -> EmailClassification:
    return EmailClassification(category=category, confidence=0.9, **kwargs)


def _jobs(settings: Settings) -> list[JobRecord]:
    return vault_io.scan_jobs(settings.paths)[0]


def test_match_by_thread(env: Settings) -> None:
    result = match_email(BY_ID["m02-fabrikam-screen"], _cls(), _jobs(env), [])
    assert (result.job_id, result.confidence, result.method, result.evidence) == (
        FABRIKAM,
        0.98,
        "thread",
        "thread",
    )
    assert result.strong and result.role_match


def test_match_by_domain_ats_name_and_guess(env: Settings) -> None:
    jobs, companies = _jobs(env), load_companies(env.paths)
    by_domain = match_email(BY_ID["m07-globex-screen"], _cls(), jobs, companies)
    assert (by_domain.job_id, by_domain.confidence, by_domain.evidence) == (GLOBEX, 0.9, "domain")
    by_ats = match_email(BY_ID["m05-woodgrove-oa"], _cls(), jobs, companies)
    assert (by_ats.job_id, by_ats.evidence, by_ats.role_match) == (WOODGROVE, "ats", True)
    short = mail("s1", "Your Tailspin interview", "See you soon", "Scheduler <s@ats.example>")
    by_name = match_email(short, _cls(), jobs, companies)
    assert (by_name.job_id, by_name.evidence, by_name.strong) == (TAILSPIN, "name", False)
    lower = mail("s2", "a tailspin of emotions", "", "Friend <f@mail.example>")
    assert match_email(lower, _cls(), jobs, companies).job_id is None
    guess = mail("s3", "Next steps", "", "Recruiter <r@ats.example>")
    found = match_email(guess, _cls(company_guess="Adatum Health"), jobs, companies)
    assert (found.job_id, found.evidence) == (ADATUM, "name")
    none = match_email(BY_ID["m06-proseware-confirm"], _cls(), jobs, companies)
    assert none == MatchResult(job_id=None, confidence=0.0, method="none")


def _twin(record: JobRecord, job_id: str, role: str, status: JobStatus) -> JobRecord:
    return JobRecord(
        path=record.path.with_name(f"{job_id}.md"),
        job=record.job.model_copy(
            update={"job_id": job_id, "role": role, "status": status, "gmail_thread_id": None}
        ),
    )


def test_several_jobs_at_one_company(env: Settings) -> None:
    jobs, companies = _jobs(env), load_companies(env.paths)
    globex = next(r for r in jobs if r.job.job_id == GLOBEX)
    twin = _twin(
        globex,
        "globex-logistics-data-engineer-forecasting-20261212",
        "Data Engineer, Forecasting",
        JobStatus.DISCOVERED,
    )
    pool = [*jobs, twin]
    by_role = match_email(BY_ID["m07-globex-screen"], _cls(), pool, companies)
    assert (by_role.job_id, by_role.method, by_role.confidence) == (GLOBEX, "company+role", 0.9)
    vague = mail("v1", "Quick question", "Hi there", "Globex Talent <t@globex.example>")
    live = match_email(vague, _cls(), pool, companies)
    assert (live.job_id, live.confidence, live.role_match) == (GLOBEX, 0.8, False)
    assert set(live.candidates) == {GLOBEX, twin.job.job_id}
    both_live = _twin(
        globex, "globex-logistics-sre-20261213", "Site Reliability Engineer", JobStatus.APPLIED
    )
    unsure = match_email(vague, _cls(), [*pool, both_live], companies)
    assert (unsure.job_id, unsure.confidence, len(unsure.candidates)) == (None, 0.4, 3)


def test_ambiguous_match_goes_to_pending(env: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    def ambiguous(*_args: Any, **_kwargs: Any) -> MatchResult:
        return MatchResult(
            job_id=None,
            confidence=0.4,
            method="company",
            candidates=[GLOBEX, LITWARE],
            evidence="domain",
        )

    monkeypatch.setattr(email_sync, "match_email", ambiguous)
    report = run(env, [BY_ID["m07-globex-screen"]])
    assert report.pending[0].reason == "面试邀请：同一家公司有 2 个岗位，无法确定是哪一个"
    assert report.pending[0].company is None  # two companies among the candidates
    assert job(env, GLOBEX).status is JobStatus.APPLIED


def test_low_match_confidence_goes_to_pending(env: Settings) -> None:
    report = run(env, [BY_ID["m05-woodgrove-oa"]], min_confidence=0.95)
    assert report.actions == []
    assert report.pending[0].reason == "OA 邀请：岗位匹配把握不足（90%）"
    report = run(env, [BY_ID["m11-globex-question"]])
    assert report.pending[0].reason == "分类把握不足（30%），请确认这是哪类邮件"


def test_load_companies_skips_invalid_notes(env: Settings) -> None:
    (env.paths.companies / "Broken.md").write_text("---\ntype: company\n---\n", encoding="utf-8")
    names = [c.name for c in load_companies(env.paths)]
    assert "Tailspin Payments" in names
    assert len(names) == 6


def test_load_companies_without_directory(tmp_vault: Any) -> None:
    shutil.rmtree(tmp_vault.companies)
    assert load_companies(tmp_vault) == []


# ── failures and defaults ───────────────────────────────────────────────────────────────────


def test_a_failed_note_write_is_retried_next_time(
    env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = vault_io.update_job
    calls = {"n": 0}

    def flaky(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            raise SchemaValidationError("bad", why="test", fix="none")
        return real(*args, **kwargs)

    monkeypatch.setattr(vault_io, "update_job", flaky)
    first = run(env, [BY_ID["m07-globex-screen"]])
    assert first.warnings and "m07-globex-screen" in first.warnings[0]
    assert first.actions == []
    second = run(env, [BY_ID["m07-globex-screen"]])
    assert second.already_processed == 0
    assert job(env, GLOBEX).status is JobStatus.SCREEN
    assert note_text(env, GLOBEX).count("收到电话面试邀请") == 1


def test_a_failed_history_write_is_a_warning(
    env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(DedupStore, "record_status", broken)
    report = run(env, [BY_ID["m07-globex-screen"]])
    assert job(env, GLOBEX).status is JobStatus.SCREEN
    assert any("本地状态历史没有记录（OSError）" in w for w in report.warnings)


def test_invalid_job_notes_are_reported(env: Settings) -> None:
    (env.paths.jobs / "2026-12-18_Broken_Note.md").write_text(
        "---\ntype: job\nstatus: Nope\n---\n", encoding="utf-8"
    )
    report = run(env, [])
    assert any("landed vault validate" in w for w in report.warnings)


def test_default_reader_needs_a_token(env: Settings) -> None:
    with pytest.raises(MissingCredentialError) as err:
        sync_gmail(env, today=TODAY)
    assert "landed setup gmail" in err.value.fix


def test_default_reader_and_queries(env: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = FixtureReader(MESSAGES[:2])
    monkeypatch.setattr(email_sync, "get_reader", lambda _settings: fixture)
    report = sync_gmail(env, today=TODAY, use_llm=False, lookback_days=3)
    assert report.lookback_days == 3
    assert report.queries == len(fixture.queries) >= 2
    assert all(q.startswith("newer_than:3d -category:promotions") for q in fixture.queries)
    assert any('"Tailspin Payments"' in q and "from:tailspin.example" in q for q in fixture.queries)
    default = sync_gmail(env, reader=FixtureReader([]), today=TODAY, use_llm=False)
    assert default.lookback_days == env.gmail_lookback_days


def test_missing_vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANDED_VAULT_PATH", str(tmp_path / "nowhere"))
    monkeypatch.setenv("LANDED_DB_PATH", str(tmp_path / "x.db"))
    reset_settings_cache()
    with pytest.raises(VaultError):
        sync_gmail(get_settings(), reader=FixtureReader([]), today=TODAY)


# ── summaries ───────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"category": "oa_invite", "platform": "HackerRank", "deadline": date(2026, 12, 24),
          "duration_minutes": 90}, "收到 OA 邀请（HackerRank，截止 2026-12-24，90 分钟）"),
        ({"category": "oa_invite"}, "收到 OA 邀请"),
        ({"category": "interview_invite", "phone_screen": True,
          "interview_date": date(2026, 12, 22)}, "收到电话面试邀请（面试日 2026-12-22）"),
        ({"category": "interview_invite", "onsite": True}, "收到 Onsite 面试邀请"),
        ({"category": "interview_invite"}, "收到面试邀请"),
        ({"category": "offer", "deadline": date(2026, 12, 30)},
         "收到 Offer（答复截止 2026-12-30）"),
        ({"category": "offer"}, "收到 Offer"),
        ({"category": "confirmation"}, "收到申请确认邮件"),
        ({"category": "rejection"}, "收到拒信"),
        ({"category": "recruiter_outreach"}, "收到招聘方主动联系"),
        ({"category": "other"}, "收到相关邮件"),
    ],
)  # fmt: skip
def test_summarize(kwargs: dict[str, Any], expected: str) -> None:
    assert summarize(EmailClassification(confidence=0.9, **kwargs)) == expected


def test_name_only_reason_names_the_recruiting_system() -> None:
    """An ATS sender that never names the company gets an accurate reason, not 'not an ATS'."""
    from landed_agent.email_sync import _RECRUITING_ATS

    assert "greenhouse-mail.io" in _RECRUITING_ATS
