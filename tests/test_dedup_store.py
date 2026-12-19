from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from landed_agent.dedup_store import DedupStore, fingerprint, normalize_url, url_hash


@pytest.fixture
def store(tmp_path: Path) -> DedupStore:
    s = DedupStore(tmp_path / "state" / "landed.db")
    yield s  # type: ignore[misc]
    s.close()


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (
            "https://jobs.tailspin.example/listing/123?utm_source=linkedin&utm_medium=x",
            "https://jobs.tailspin.example/listing/123",
        ),
        (
            "HTTP://Jobs.Tailspin.Example/listing/123/#apply",
            "https://jobs.tailspin.example/listing/123",
        ),
        (
            "https://boards.greenhouse.io/fabrikam/jobs/42?gh_src=abc&gh_jid=42",
            "https://boards.greenhouse.io/fabrikam/jobs/42?gh_jid=42",
        ),
        (
            "https://www.linkedin.com/jobs/view/senior-backend-engineer-at-tailspin-4012345678/?trk=x&refId=y",
            "https://linkedin.com/jobs/view/4012345678",
        ),
        (
            "https://www.linkedin.com/jobs/search/?currentJobId=4012345678&keywords=backend",
            "https://www.linkedin.com/jobs/view/4012345678",
        ),
        (
            "jobs.lever.co/litware/abc-def?lever-source=LinkedIn",
            "https://jobs.lever.co/litware/abc-def",
        ),
        ("https://x.example/a?b=2&a=1", "https://x.example/a?a=1&b=2"),
    ],
)
def test_tracking_variants_normalise_to_the_same_hash(a: str, b: str) -> None:
    assert normalize_url(a) == normalize_url(b)
    assert url_hash(a) == url_hash(b)


def test_different_jobs_differ_and_empty_url() -> None:
    assert url_hash("https://x.example/jobs/1") != url_hash("https://x.example/jobs/2")
    assert normalize_url("   ") == ""
    assert normalize_url("https://x.example:8443/j") == "https://x.example:8443/j"


def test_fingerprint_ignores_case_punctuation_and_suffixes_but_keeps_seniority() -> None:
    assert fingerprint("Tailspin Payments, Inc.", "Senior Backend Engineer") == fingerprint(
        "tailspin payments", "senior  backend-engineer"
    )
    assert fingerprint("Tailspin", "Senior Engineer") != fingerprint("Tailspin", "Staff Engineer")
    assert fingerprint("Tailspin", "Engineer", "Seattle") != fingerprint(
        "Tailspin", "Engineer", "Austin"
    )


def test_mark_seen_is_new_once_and_detects_reposts(store: DedupStore) -> None:
    url = "https://jobs.tailspin.example/listing/123?utm_source=x"
    assert not store.is_seen(url=url)
    assert store.mark_seen(
        url=url, company="Tailspin Payments", title="Senior Backend Engineer", source="LinkedIn"
    )
    assert store.is_seen(url="https://jobs.tailspin.example/listing/123")
    # same URL again → not new
    assert not store.mark_seen(
        url=url, company="Tailspin Payments", title="Senior Backend Engineer", source="Indeed"
    )
    # re-post under a new URL is caught by the fingerprint
    assert store.is_seen(
        url="https://other.example/9",
        company="Tailspin Payments Inc",
        title="senior backend engineer",
    )
    assert not store.mark_seen(
        url="https://other.example/9",
        company="Tailspin Payments",
        title="Senior Backend Engineer",
        source="Google",
    )
    assert store.stats()["jobs_seen"] == 2


def test_link_job_and_applied_flag(store: DedupStore) -> None:
    url = "https://jobs.fabrikam.example/7"
    store.mark_seen(url=url, company="Fabrikam AI", title="SWE", source="LinkedIn")
    store.link_job(url=url, job_id="fabrikam-ai-swe-20261208")
    row = store._conn.execute("SELECT job_id FROM jobs_seen").fetchone()
    assert row["job_id"] == "fabrikam-ai-swe-20261208"
    assert not store.is_applied("fabrikam-ai-swe-20261208")
    store.mark_applied("fabrikam-ai-swe-20261208")
    store.mark_applied("fabrikam-ai-swe-20261208")  # idempotent
    assert store.is_applied("fabrikam-ai-swe-20261208")
    assert store.stats()["applications"] == 1


def test_status_history_order_and_filters(store: DedupStore) -> None:
    t0 = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
    store.record_status("job-a", "Discovered", "Tailored", note="tailored", at=t0)
    store.record_status("job-a", "Tailored", "Applied", source="apply", at=t0 + timedelta(hours=2))
    store.record_status("job-b", "Applied", "OA", source="gmail", at=t0 + timedelta(days=1))
    history = store.status_history("job-a")
    assert [(c.from_status, c.to_status) for c in history] == [
        ("Discovered", "Tailored"),
        ("Tailored", "Applied"),
    ]
    assert history[1].source == "apply"
    recent = store.status_history(since=t0 + timedelta(hours=12))
    assert [c.job_id for c in recent] == ["job-b"]
    assert len(store.status_history()) == 3


def test_processed_emails_idempotent(store: DedupStore) -> None:
    assert not store.is_email_processed("m1")
    store.mark_email_processed("m1", thread_id="t1", job_id=None, category="other")
    store.mark_email_processed("m1", thread_id="t1", job_id="x", category="oa_invite")
    assert store.is_email_processed("m1")
    assert store.stats()["processed_emails"] == 1


def test_reopen_keeps_data_and_context_manager(tmp_path: Path) -> None:
    path = tmp_path / "landed.db"
    with DedupStore(path) as s:
        s.mark_seen(url="https://x.example/1", company="A", title="B", source="Manual")
    with DedupStore(path) as s:
        assert s.is_seen(url="https://x.example/1")


def test_jobs_without_url_do_not_collide(store: DedupStore) -> None:
    assert store.mark_seen(url="", company="Contoso", title="Backend Engineer", source="referral")
    assert store.mark_seen(url="", company="Fabrikam", title="Backend Engineer", source="referral")
    assert store.is_seen(company="Fabrikam", title="Backend Engineer")
    assert store.stats()["jobs_seen"] == 2
    store.link_job(url="", company="Fabrikam", title="Backend Engineer", job_id="fab-1")
    assert not store.mark_seen(url="", company="Fabrikam", title="Backend Engineer", source="x")


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (
            "https://careers.example.com/job?position=101",
            "https://careers.example.com/job?position=202",
        ),
        ("https://careers.example.com/job?ref=4711", "https://careers.example.com/job?ref=4712"),
    ],
)
def test_ids_in_generic_params_are_kept_off_linkedin(a: str, b: str) -> None:
    assert normalize_url(a) != normalize_url(b)


def test_board_aliases_and_soft_tracking() -> None:
    assert normalize_url("https://job-boards.greenhouse.io/fabrikam/jobs/42") == normalize_url(
        "https://boards.greenhouse.io/fabrikam/jobs/42"
    )
    assert normalize_url("https://jobs.lever.co/litware/abc-def/apply") == (
        "https://jobs.lever.co/litware/abc-def"
    )
    assert normalize_url("https://careers.example.com/job/9?source=LinkedIn") == (
        "https://careers.example.com/job/9"
    )
    assert normalize_url("https://www.linkedin.com/jobs/search?position=3&pageNum=1") == (
        "https://www.linkedin.com/jobs/search"
    )
