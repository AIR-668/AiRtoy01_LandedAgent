"""Deterministic fact audit — iron rule 1: every fabrication fails, honest rewording passes."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest
from pydantic import ValidationError

from landed_agent import fact_audit
from landed_agent.fact_audit import KIND_LABELS, AuditReport, Violation, audit
from landed_agent.fact_bank import (
    FactBank,
    Link,
    load_master_resume,
    parse_master_resume,
    split_skill_fact,
)
from landed_agent.resume_models import (
    TailoredBullet,
    TailoredEntry,
    TailoredResume,
    TailoredSection,
    TailoredSkillGroup,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = REPO_ROOT / "vault_template" / "01_Profile_Base" / "Master_Resume.example.md"
NW = "exp.northwind.2023"
CONTOSO = "exp.contoso.2020"


@pytest.fixture(scope="module")
def bank() -> FactBank:
    return load_master_resume(EXAMPLE)


# ── helpers: build TailoredResume objects from the parsed example bank ─────────────────────


def entry_of(
    bank: FactBank, entry_id: str, bullets: Sequence[TailoredBullet] = ()
) -> TailoredEntry:
    """A tailored entry whose header is copied verbatim from the master."""
    e = bank.entries[entry_id]
    return TailoredEntry(
        entry_id=e.id,
        title=e.title,
        org=e.org,
        location=e.location,
        start=e.start,
        end=e.end,
        bullets=list(bullets),
    )


def bullet(text: str, *ids: str, priority: int = 2) -> TailoredBullet:
    return TailoredBullet(text=text, source_fact_ids=list(ids), priority=priority)


def faithful(bank: FactBank) -> TailoredResume:
    """Every master fact copied verbatim into the right place — must pass the audit."""
    sections: list[TailoredSection] = []
    for name in ("Experience", "Projects", "Education"):
        entries = [
            entry_of(bank, e.id, [bullet(bank.facts[b].text, b) for b in e.bullet_ids])
            for e in bank.entries.values()
            if e.section == name
        ]
        sections.append(TailoredSection(name=name, entries=entries))  # type: ignore[arg-type]
    certs = [bullet(f.text, f.id) for f in bank.facts.values() if f.kind == "certification"]
    sections.append(TailoredSection(name="Certifications", items=certs))
    skills = []
    for fact in bank.facts.values():
        if fact.kind == "skill":
            label, items = split_skill_fact(fact.text)
            skills.append(
                TailoredSkillGroup(label=label or "Skills", items=items, source_fact_ids=[fact.id])
            )
    return TailoredResume(
        job_id="northwind-swe-20261219",
        contact=bank.contact.model_copy(deep=True),
        headline=bank.contact.headline,
        summary=[bullet(f.text, f.id) for f in bank.facts.values() if f.kind == "summary"],
        sections=sections,
        skills=skills,
    )


def one_bullet(bank: FactBank, text: str, *ids: str, entry_id: str = NW) -> TailoredResume:
    """A résumé with a single entry holding a single bullet."""
    section = bank.entries[entry_id].section
    return TailoredResume(
        job_id="j1",
        contact=bank.contact.model_copy(deep=True),
        sections=[
            TailoredSection(name=section, entries=[entry_of(bank, entry_id, [bullet(text, *ids)])])  # type: ignore[arg-type]
        ],
    )


def kinds(report: AuditReport) -> list[str]:
    return [v.kind for v in report.violations]


def only(report: AuditReport, kind: str) -> Violation:
    assert not report.passed
    assert kinds(report) == [kind], report.violations
    return report.violations[0]


# ── baseline ────────────────────────────────────────────────────────────────────────────────


def test_verbatim_copy_of_every_fact_passes(bank: FactBank) -> None:
    report = audit(faithful(bank), bank)
    assert report.passed, report.violations
    assert report.checked_bullets == 21  # 2 summary + 18 bullets + 1 certification
    assert report.warnings == []
    assert "事实核查通过" in report.to_markdown()


# ── honest rewording must pass ──────────────────────────────────────────────────────────────

HONEST = [
    pytest.param(
        "Cut p99 latency of the settlement ledger by 38% (420 ms → 260 ms) by redesigning it "
        "as an event-sourced Go service on PostgreSQL and Kafka",
        [f"{NW}.1"],
        id="brief-example",
    ),
    pytest.param(
        "Cut p99 latency 38% (420 ms → 260 ms) by leading the redesign of the settlement ledger "
        "into an event-sourced service on Go, PostgreSQL and Kafka.",
        [f"{NW}.1"],
        id="reordered-clauses",
    ),
    pytest.param(
        "Spearheaded the overhaul of the settlement ledger as an event-sourced Go/PostgreSQL/Kafka "
        "service, reducing p99 latency by 38 percent.",
        [f"{NW}.1"],
        id="synonyms",
    ),
    pytest.param(
        "Redesigned the settlement ledger as an event-sourced service, cutting p99 latency 38%.",
        [f"{NW}.1"],
        id="dropped-details",
    ),
    pytest.param(
        "Scaled the ledger write path from 4,200 to 18,000 TPS for Black Friday 2025 and cut p99 "
        "latency 38% with an event-sourced redesign on Go, PostgreSQL and Kafka.",
        [f"{NW}.1", f"{NW}.3"],
        id="two-facts-same-entry",
    ),
    pytest.param(
        "Grew ledger throughput to 18k TPS ahead of Black Friday 2025 with partitioned Kafka "
        "consumers and batched writes, with zero downtime.",
        [f"{NW}.3"],
        id="18k-equals-18000",
    ),
    pytest.param(
        "Built an idempotency-key framework for payment APIs used by fourteen services, "
        "eliminating duplicate charges.",
        [f"{NW}.2"],
        id="number-words",
    ),
    pytest.param(
        "Reconciled $2.1 billion of monthly payment volume against bank files, cutting manual "
        "work from three days to four hours.",
        [f"{NW}.5"],
        id="money-and-durations",
    ),
    pytest.param(
        "Led a squad of six engineers and mentored four; cut pages 45% by redesigning the "
        "On-Call rotation.",
        [f"{NW}.4"],
        id="title-cased-word-from-fact",
    ),
    pytest.param(
        "Rewrote the ledger in Golang on Postgres and Kafka, cutting p99 latency 38%.",
        [f"{NW}.1"],
        id="lexicon-aliases",
    ),
    pytest.param(
        "Shipped the Northwind Payments settlement ledger redesign in Seattle since 2023.",
        [f"{NW}.1"],
        id="entry-header-words-and-year",
    ),
]


@pytest.mark.parametrize(("text", "ids"), HONEST)
def test_honest_rewording_passes(bank: FactBank, text: str, ids: list[str]) -> None:
    report = audit(one_bullet(bank, text, *ids), bank)
    assert report.passed, report.violations


def test_honest_contoso_rewording_passes(bank: FactBank) -> None:
    text = "Moved 30 services from VMs onto k8s, saving about $310k a year (27% lower cost)."
    report = audit(one_bullet(bank, text, f"{CONTOSO}.2", entry_id=CONTOSO), bank)
    assert report.passed, report.violations


def test_summary_may_combine_any_facts(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.summary = [
        bullet(
            "Backend engineer with six years in Go and Java; scaled a ledger to 18,000 TPS at "
            "Northwind Payments.",
            "summary.1",
            f"{NW}.3",
        )
    ]
    assert audit(resume, bank).passed


# ── fabrication must fail (each its own test) ───────────────────────────────────────────────


def test_invented_number_fails(bank: FactBank) -> None:
    text = "Led the redesign of the settlement ledger, cutting p99 latency 45%."
    v = only(audit(one_bullet(bank, text, f"{NW}.1"), bank), "number_not_in_source")
    assert "45%" in v.detail
    assert "38%" in v.detail  # tells the user what the fact really says
    assert v.fact_ids == [f"{NW}.1"]
    assert v.location == f"Experience › {NW} #1"


def test_invented_scale_fails(bank: FactBank) -> None:
    text = "Scaled the ledger write path from 4,200 to 25,000 TPS ahead of Black Friday 2025."
    v = only(audit(one_bullet(bank, text, f"{NW}.3"), bank), "number_not_in_source")
    assert "25,000" in v.detail


def test_changed_unit_fails(bank: FactBank) -> None:
    text = "Cut manual reconciliation from 3 hours to 4 days for $2.1B of volume."
    v = only(audit(one_bullet(bank, text, f"{NW}.5"), bank), "number_not_in_source")
    assert "3 hours" in v.detail and "4 days" in v.detail


def test_invented_technology_fails(bank: FactBank) -> None:
    text = "Rebuilt the settlement ledger using Rust, cutting p99 latency 38%."
    v = only(audit(one_bullet(bank, text, f"{NW}.1"), bank), "proper_noun_not_in_source")
    assert "Rust" in v.detail


def test_invented_technology_at_sentence_start_fails(bank: FactBank) -> None:
    text = "Rust rewrite of the settlement ledger cut p99 latency 38%."
    v = only(audit(one_bullet(bank, text, f"{NW}.1"), bank), "proper_noun_not_in_source")
    assert "Rust" in v.detail


def test_invented_lowercase_technology_fails(bank: FactBank) -> None:
    text = "Deployed the event-sourced settlement ledger on kubernetes."
    v = only(audit(one_bullet(bank, text, f"{NW}.1"), bank), "proper_noun_not_in_source")
    assert "kubernetes" in v.detail


def test_invented_employer_fails(bank: FactBank) -> None:
    text = "Partnered with Stripe engineers to redesign the settlement ledger on Go and Kafka."
    v = only(audit(one_bullet(bank, text, f"{NW}.1"), bank), "proper_noun_not_in_source")
    assert "Stripe" in v.detail


def test_invented_multiword_name_fails(bank: FactBank) -> None:
    text = "Scaled the ledger write path to 18,000 TPS ahead of Cyber Monday."
    v = only(audit(one_bullet(bank, text, f"{NW}.3"), bank), "proper_noun_not_in_source")
    assert "Cyber Monday" in v.detail


def test_changed_metric_identifier_fails(bank: FactBank) -> None:
    text = "Cut p95 latency of the settlement ledger 38%."
    only(audit(one_bullet(bank, text, f"{NW}.1"), bank), "proper_noun_not_in_source")


def test_fact_from_other_employer_fails(bank: FactBank) -> None:
    text = "Built a multi-tenant usage-metering service in Java processing 1.2B events per day."
    v = only(audit(one_bullet(bank, text, f"{CONTOSO}.1"), bank), "cross_entry_source")
    assert CONTOSO in v.detail and NW in v.detail
    assert v.fact_ids == [f"{CONTOSO}.1"]


def test_skill_or_summary_fact_inside_entry_fails(bank: FactBank) -> None:
    text = "Built the settlement ledger in Go."
    report = audit(one_bullet(bank, text, f"{NW}.1", "skills.languages", "summary.1"), bank)
    assert kinds(report) == ["cross_entry_source", "cross_entry_source"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("title", "Staff Software Engineer"),
        ("org", "Northwind Pay"),
        ("location", "New York, NY"),
        ("start", "2022-03"),
        ("end", "2025-12"),
    ],
)
def test_changed_entry_header_fails(bank: FactBank, field: str, value: str) -> None:
    resume = one_bullet(bank, bank.facts[f"{NW}.1"].text, f"{NW}.1")
    setattr(resume.sections[0].entries[0], field, value)
    v = only(audit(resume, bank), "entry_header_mismatch")
    assert v.location == f"Experience › {NW} · {field}"
    assert value in v.detail


def test_entry_in_wrong_section_fails(bank: FactBank) -> None:
    proj = "proj.ledgerlint.2022"
    entry = entry_of(bank, proj, [bullet(bank.facts[f"{proj}.1"].text, f"{proj}.1")])
    resume = TailoredResume(
        job_id="j1",
        contact=bank.contact,
        sections=[TailoredSection(name="Experience", entries=[entry])],
    )
    v = only(audit(resume, bank), "entry_header_mismatch")
    assert "Projects" in v.detail


def test_unknown_entry_fails(bank: FactBank) -> None:
    resume = one_bullet(bank, "Did things.", f"{NW}.1")
    resume.sections[0].entries[0].entry_id = "exp.globex.2021"
    report = audit(resume, bank)
    assert "unknown_entry" in kinds(report)
    assert "cross_entry_source" in kinds(report)


def test_changed_contact_email_fails(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.contact.email = "someone.else@example.com"
    v = only(audit(resume, bank), "contact_mismatch")
    assert v.location == "contact.email"
    assert "example.com" not in v.detail  # contact values are never echoed


@pytest.mark.parametrize("field", ["name", "phone", "location", "work_authorization", "headline"])
def test_changed_contact_field_fails(bank: FactBank, field: str) -> None:
    resume = faithful(bank)
    setattr(resume.contact, field, "Changed")
    assert only(audit(resume, bank), "contact_mismatch").location == f"contact.{field}"


def test_changed_or_added_link_fails(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.contact.links = [
        Link(label="GitHub", url="https://github.com/someone-else"),
        Link(label="Portfolio", url="https://portfolio.example.com"),
    ]
    report = audit(resume, bank)
    assert kinds(report) == ["contact_mismatch", "contact_mismatch"]


def test_omitted_contact_fields_pass(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.contact.phone = None
    resume.contact.work_authorization = None
    resume.contact.links = resume.contact.links[:1]
    resume.headline = None
    assert audit(resume, bank).passed


def test_changed_headline_fails(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.headline = "Principal Engineer · Payments"
    v = only(audit(resume, bank), "headline_mismatch")
    assert "Principal Engineer" in v.detail


def test_skill_not_in_skills_facts_fails(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.skills = [
        TailoredSkillGroup(
            label="Languages", items=["Go", "python", "Rust"], source_fact_ids=["skills.languages"]
        )
    ]
    v = only(audit(resume, bank), "skill_not_in_source")
    assert "Rust" in v.detail and "Go" not in v.detail.split("不在")[0]


def test_skill_sub_items_pass_and_label_is_checked(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.skills = [
        TailoredSkillGroup(
            label="Observability",
            items=["Prometheus", "OpenTelemetry"],
            source_fact_ids=["skills.practices"],
        ),
        TailoredSkillGroup(
            label="Cloud & DevOps", items=["Kubernetes", "AWS"], source_fact_ids=["skills.infra"]
        ),
    ]
    v = only(audit(resume, bank), "skill_not_in_source")
    assert v.location.startswith("Skills #2") and "Cloud & DevOps" in v.detail


def test_skill_group_citing_a_bullet_fails(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.skills = [
        TailoredSkillGroup(label="Data", items=["Kafka"], source_fact_ids=[f"{NW}.1"]),
    ]
    assert kinds(audit(resume, bank)) == ["cross_entry_source", "skill_not_in_source"]


def test_bullet_without_source_fact_ids_fails(bank: FactBank) -> None:
    with pytest.raises(ValidationError):
        TailoredBullet(text="Led the redesign of the settlement ledger.", source_fact_ids=[])
    resume = one_bullet(bank, "x", f"{NW}.1")
    resume.sections[0].entries[0].bullets = [
        TailoredBullet.model_construct(
            text="Led the ledger redesign.", source_fact_ids=[], priority=2
        )
    ]
    v = only(audit(resume, bank), "missing_source")
    assert "source_fact_ids" in v.detail


def test_blank_source_id_fails(bank: FactBank) -> None:
    only(audit(one_bullet(bank, "Led the ledger redesign.", " "), bank), "missing_source")


def test_nonexistent_fact_id_fails(bank: FactBank) -> None:
    v = only(audit(one_bullet(bank, "Led the ledger redesign.", f"{NW}.9"), bank), "unknown_fact")
    assert v.fact_ids == [f"{NW}.9"]


def test_entry_id_cited_as_fact_fails(bank: FactBank) -> None:
    v = only(audit(one_bullet(bank, "Led the ledger redesign.", NW), bank), "unknown_fact")
    assert "条目 ID" in v.detail


def test_invented_year_fails(bank: FactBank) -> None:
    text = "Scaled the ledger write path to 18,000 TPS ahead of Black Friday 2024."
    v = only(audit(one_bullet(bank, text, f"{NW}.3"), bank), "date_not_in_source")
    assert "2024" in v.detail


def test_invented_month_fails(bank: FactBank) -> None:
    text = "Scaled the ledger write path to 18,000 TPS in November 2025."
    only(audit(one_bullet(bank, text, f"{NW}.3"), bank), "date_not_in_source")


def test_entry_start_month_is_allowed(bank: FactBank) -> None:
    text = "Since March 2023, led the redesign of the settlement ledger on Go."
    assert audit(one_bullet(bank, text, f"{NW}.1"), bank).passed


def test_whitespace_text_fails(bank: FactBank) -> None:
    only(audit(one_bullet(bank, "   ", f"{NW}.1"), bank), "empty_text")


def test_invented_number_in_summary_fails(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.summary = [
        bullet("Backend engineer with 8 years building payment systems.", "summary.1")
    ]
    only(audit(resume, bank), "number_not_in_source")


def test_list_section_item_must_cite_its_own_section(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.sections[-1].items = [bullet(bank.facts["summary.1"].text, "summary.1")]
    v = only(audit(resume, bank), "cross_entry_source")
    assert v.location == "Certifications #1"


# ── report output & warnings ────────────────────────────────────────────────────────────────


def test_markdown_table_for_failures(bank: FactBank) -> None:
    resume = one_bullet(bank, "Cut p99 latency 45% | using Rust.", f"{NW}.1")
    report = audit(resume, bank)
    md = report.to_markdown()
    assert "事实核查未通过" in md
    assert "| 位置 | 问题 | 详情 | 引用事实 |" in md
    assert KIND_LABELS["number_not_in_source"] in md
    assert KIND_LABELS["proper_noun_not_in_source"] in md
    assert f"{NW}.1" in md
    rows = [line for line in md.splitlines() if line.startswith("| Experience")]
    assert len(rows) == 2
    assert all(row.count(" | ") == 3 for row in rows)  # no unescaped pipes inside a cell


def test_markdown_lists_warnings(bank: FactBank) -> None:
    text = bank.facts[f"{NW}.1"].text.replace("Led the redesign", "Led the overhaul")
    report = audit(one_bullet(bank, text, f"{NW}.1"), bank)
    assert report.passed, report.violations
    assert "提示" in report.to_markdown() and NW in report.to_markdown()
    assert "overhaul" in report.warnings[0]


def test_duplicate_entry_is_a_violation(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.sections[0].entries.append(resume.sections[0].entries[0])
    v = only(audit(resume, bank), "entry_header_mismatch")
    assert v.location == f"Experience › {NW}" and "不止一次" in v.detail


def test_empty_resume_warns(bank: FactBank) -> None:
    report = audit(TailoredResume(job_id="j", contact=bank.contact, sections=[]), bank)
    assert report.passed and report.checked_bullets == 0
    assert report.warnings == ["定制稿里没有任何要点。"]


def test_violation_without_fact_ids_renders_dash(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.headline = "Something else"
    assert "| — |" in audit(resume, bank).to_markdown()


# ── model strictness ────────────────────────────────────────────────────────────────────────


def test_models_reject_unknown_keys_and_bad_values(bank: FactBank) -> None:
    with pytest.raises(ValidationError):
        TailoredBullet.model_validate({"text": "x", "source_fact_ids": ["a"], "source": "b"})
    with pytest.raises(ValidationError):
        TailoredBullet(text="x", source_fact_ids=["a"], priority=4)
    with pytest.raises(ValidationError):
        TailoredBullet(text="", source_fact_ids=["a"])
    with pytest.raises(ValidationError):
        TailoredSkillGroup(label="Languages", items=[], source_fact_ids=["skills.languages"])
    with pytest.raises(ValidationError):
        TailoredSection.model_validate({"name": "Hobbies"})
    with pytest.raises(ValidationError):
        TailoredResume.model_validate({"job_id": "j", "contact": bank.contact.model_dump()})


def test_tailored_resume_json_round_trip(bank: FactBank) -> None:
    resume = faithful(bank)
    again = TailoredResume.model_validate_json(resume.model_dump_json())
    assert again == resume
    assert again.template == "modern_clean"
    assert audit(again, bank).passed


# ── adversarial review regressions (probes p1–p7): every fabrication must fail ──────────────

N1, N2, N3, N4, N5 = (f"{NW}.{i}" for i in range(1, 6))
C2, C3, C5 = f"{CONTOSO}.2", f"{CONTOSO}.3", f"{CONTOSO}.5"
EDU = "edu.lakeside.2019"
NUM, NAME, CROSS = "number_not_in_source", "proper_noun_not_in_source", "cross_entry_source"

FABRICATED_BULLETS = [
    # numbers: same value, other unit / currency / counted noun
    pytest.param("Led a 45-engineer squad; cut pages 45%.", [N4], NW, NUM, id="count-from-percent"),
    pytest.param(
        "Led a squad of 45 engineers and mentored 4 engineers.", [N4], NW, NUM, id="45-engineers"
    ),
    pytest.param(
        "Led a 14-engineer squad and mentored 4 engineers.", [N4, N2], NW, NUM, id="via-2nd-fact"
    ),
    pytest.param("Managed 420 engineers.", [N1], NW, NUM, id="count-from-ms"),
    pytest.param(
        "Scaled the ledger team to 18,000 engineers ahead of Black Friday 2025.",
        [N3],
        NW,
        NUM,
        id="count-from-tps",
    ),
    pytest.param(
        "Built a reconciliation pipeline for 2.1B users.", [N5], NW, NUM, id="money-to-users"
    ),
    pytest.param(
        "Scaled the ledger for 2,025 merchants ahead of Black Friday 2025.",
        [N3],
        NW,
        NUM,
        id="year-as-count",
    ),
    pytest.param("Led 40 engineers on the ledger rewrite.", [N4], NW, NUM, id="40-engineers"),
    # vague and spelled-out quantities
    pytest.param(
        "Led a hundred engineers and mentored 4 engineers.", [N4], NW, NUM, id="a-hundred"
    ),
    pytest.param(
        "Led the ledger redesign serving a million merchants, cutting p99 latency 38%.",
        [N1],
        NW,
        NUM,
        id="a-million",
    ),
    pytest.param(
        "Led the ledger redesign, cutting p99 latency in half.", [N1], NW, NUM, id="in-half"
    ),
    pytest.param(
        "Led the ledger redesign, ranked first in the company hackathon.",
        [N1],
        NW,
        NUM,
        id="ranked-first",
    ),
    pytest.param(
        "Led the ledger redesign used by thousands of merchants.", [N1], NW, NUM, id="thousands"
    ),
    pytest.param(
        "Scaled the ledger write path by an order of magnitude ahead of Black Friday 2025.",
        [N3],
        NW,
        NUM,
        id="order-of-magnitude",
    ),
    # look-alike digits are normalised before the audit, so they are checked like ASCII
    pytest.param(
        "Led the redesign, cutting p99 latency 38% across 10⁴ merchants.",
        [N1],
        NW,
        NUM,
        id="superscript",
    ),
    pytest.param("Led a squad of ⁸ engineers.", [N4], NW, NUM, id="superscript-count"),
    pytest.param(
        "Led the ledger redesign, cutting p99 latency by ½.", [N1], NW, NUM, id="vulgar-fraction"
    ),
    pytest.param("Led the redesign, cutting p99 latency ４５%.", [N1], NW, NUM, id="fullwidth"),
    pytest.param("Led the redesign, cutting p99 latency 𝟒𝟓%.", [N1], NW, NUM, id="math-digits"),
    pytest.param("Led a ⑧-engineer squad.", [N4], NW, NUM, id="circled-digit"),
    # titles, seniority, degrees and honours
    pytest.param(
        "Promoted to staff engineer; led a 6-engineer squad and mentored 4 engineers.",
        [N4],
        NW,
        NAME,
        id="promoted-lowercase",
    ),
    pytest.param(
        "Promoted to Lead Architect; led a 6-engineer squad and mentored 4 engineers.",
        [N4],
        NW,
        NAME,
        id="promoted-lead-architect",
    ),
    pytest.param(
        "Promoted to Senior Software Engineer; led a 6-engineer squad and mentored 4 engineers.",
        [N4],
        NW,
        NAME,
        id="promoted-to-header-title",
    ),
    pytest.param(
        "Promoted to Principal Engineer; led a 6-engineer squad.",
        [N4],
        NW,
        NAME,
        id="promoted-principal",
    ),
    pytest.param(
        "As Senior Payments Engineer, led a 6-engineer squad.", [N4], NW, NAME, id="title-rebrand"
    ),
    pytest.param(
        "Lead Architect for the API and SDK; led a 6-engineer squad.",
        [N4],
        NW,
        NAME,
        id="generic-caps-title",
    ),
    pytest.param(
        "Thesis: Raft-based store; also earned a phd in computer science.",
        [f"{EDU}.1"],
        EDU,
        NAME,
        id="phd-lowercase",
    ),
    # employers and technologies in any casing
    pytest.param(
        "Led the redesign of the settlement ledger for stripe and google, cutting p99 latency 38%.",
        [N1],
        NW,
        NAME,
        id="employers-lowercase",
    ),
    pytest.param(
        "Led the redesign of the settlement ledger in rust.", [N1], NW, NAME, id="rust-lowercase"
    ),
    pytest.param(
        "Led the redesign of the settlement ledger using machine learning and chaos engineering,"
        " cutting p99 latency 38%.",
        [N1],
        NW,
        NAME,
        id="practices-lowercase",
    ),
    pytest.param(
        "Led the redesign of the settlement ledger with domain-driven design and fraud detection.",
        [N1],
        NW,
        NAME,
        id="practices-lowercase-2",
    ),
    pytest.param(
        "Led the redesign using Machine Learning.", [N1], NW, NAME, id="practice-capitalised"
    ),
    pytest.param(
        "Led the redesign of the settlement ledger on vitess and tigerbeetle.",
        [N1],
        NW,
        NAME,
        id="databases-lowercase",
    ),
    pytest.param(
        "Led the redesign of the settlement ledger on flink and spark and terraform.",
        [N1],
        NW,
        NAME,
        id="flink-lowercase",
    ),
    pytest.param(
        "Built CI/CD with continuous deployment, cutting build time from 28 to 9 minutes.",
        [C5],
        CONTOSO,
        NAME,
        id="ci-is-not-cicd",
    ),
    pytest.param(
        "Stripe engineers adopted the settlement ledger, cutting p99 latency 38%.",
        [N1],
        NW,
        NAME,
        id="sentence-initial-employer",
    ),
    pytest.param(
        "Acme's ledger was redesigned, cutting p99 latency 38%.",
        [N1],
        NW,
        NAME,
        id="sentence-initial-possessive",
    ),
    pytest.param(
        "Northwind engineers adopted the usage-metering service in Java.",
        [f"{CONTOSO}.1"],
        CONTOSO,
        NAME,
        id="other-employer-sentence-initial",
    ),
]


@pytest.mark.parametrize(("text", "ids", "entry_id", "kind"), FABRICATED_BULLETS)
def test_probe_fabrication_fails(
    bank: FactBank, text: str, ids: list[str], entry_id: str, kind: str
) -> None:
    report = audit(one_bullet(bank, text, *ids, entry_id=entry_id), bank)
    assert not report.passed
    assert kind in kinds(report), report.violations


def test_count_detail_explains_the_counted_noun(bank: FactBank) -> None:
    v = only(audit(one_bullet(bank, "Led a 14-engineer squad.", N4, N2), bank), NUM)
    assert "「14」" in v.detail and "所数的对象不同" in v.detail


INVISIBLE_OR_HOMOGLYPH = [
    pytest.param("Led the redesign, cutting p99 latency \u202e38\u202c%.", id="rlo"),
    pytest.param("Mentored 4\u200b5 engineers.", id="zero-width-space"),
    pytest.param("Cut p99 latency 3\u00ad9%.", id="soft-hyphen"),
    pytest.param("Led the redesign at G\u043e\u043egle.", id="cyrillic-o"),
    pytest.param("Ran it on kubern\u0435tes.", id="cyrillic-e"),
    pytest.param("Led the redesign 3\ufe0f8%.", id="variation-selector"),
    pytest.param("Led the redesign\x07.", id="control"),
]


@pytest.mark.parametrize("text", INVISIBLE_OR_HOMOGLYPH)
def test_models_reject_text_that_renders_differently(text: str) -> None:
    with pytest.raises(ValidationError, match=r"U\+|混用"):
        TailoredBullet(text=text, source_fact_ids=[N1])
    with pytest.raises(ValidationError):
        TailoredSkillGroup(label="Languages", items=[text], source_fact_ids=["skills.languages"])


def test_models_normalise_lookalike_digits_and_allow_micro() -> None:
    assert TailoredBullet(text="cut 𝟒𝟓% in ４ wks", source_fact_ids=[N1]).text == "cut 45% in 4 wks"
    assert TailoredBullet(text="420 μs", source_fact_ids=[N1]).text == "420 μs"


@pytest.mark.parametrize(
    ("field", "value"),
    [("job_id", "../facts"), ("job_id", "Tailspin_Job"), ("template", "../x"), ("template", "A")],
)
def test_job_id_and_template_are_path_safe(bank: FactBank, field: str, value: str) -> None:
    data = faithful(bank).model_dump() | {field: value}
    with pytest.raises(ValidationError, match="pattern"):
        TailoredResume.model_validate(data)


def test_contact_with_invisible_characters_is_rejected(bank: FactBank) -> None:
    data = faithful(bank).model_dump()
    data["contact"]["name"] = "Avery Lin\u200b"
    with pytest.raises(ValidationError):
        TailoredResume.model_validate(data)


def test_certificate_honour_must_be_in_source(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.sections[3].items[0].text = (
        "Distributed Systems Professional Certificate with distinction, "
        "Lakeside Institute Extension (2022)"
    )
    v = only(audit(resume, bank), NAME)
    assert "distinction" in v.detail


def test_summary_title_claims_need_a_source(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.summary[0].text = "Former tech lead and engineering manager with 6 years in Go and Java."
    v = only(audit(resume, bank), NAME)
    assert "lead" in v.detail and "manager" in v.detail


# summary scope ---------------------------------------------------------------------------


def summary_only(bank: FactBank, text: str, *ids: str) -> TailoredResume:
    return TailoredResume(
        job_id="j1",
        contact=bank.contact.model_copy(deep=True),
        summary=[bullet(text, *ids)],
        sections=[],
    )


def test_summary_cannot_move_a_claim_to_another_employer(bank: FactBank) -> None:
    text = "At Northwind Payments, migrated 30 services to Kubernetes, reducing cost 27%."
    report = audit(summary_only(bank, text, C2, N1), bank)
    assert CROSS in kinds(report), report.violations


def test_summary_naming_an_employer_uses_only_its_facts(bank: FactBank) -> None:
    text = "Migrated 30 services to Kubernetes at Northwind Payments; cut infra cost 27%."
    report = audit(summary_only(bank, text, C2, "summary.2"), bank)
    v = next(v for v in report.violations if v.kind == CROSS)
    assert "Kubernetes" in v.detail and "30" in v.detail


def test_summary_cannot_tie_a_skills_item_to_years(bank: FactBank) -> None:
    text = "Built Terraform and AWS infrastructure for 6 years."
    report = audit(summary_only(bank, text, "skills.infra", "summary.1"), bank)
    v = only(report, CROSS)
    assert "Terraform" in v.detail


def test_summary_may_list_skills_in_a_clause_without_numbers(bank: FactBank) -> None:
    text = "Backend engineer with 6 years in Go and Java; also works with Terraform and AWS."
    report = audit(summary_only(bank, text, "summary.1", "skills.infra"), bank)
    assert report.passed, report.violations


def test_summary_from_several_entries_without_names_passes(bank: FactBank) -> None:
    text = (
        "Introduced quarterly failover drills for a 3-region deployment and rebuilt a CI pipeline"
        " with remote caching, reducing build time from 28 to 9 minutes."
    )
    report = audit(summary_only(bank, text, f"{NW}.6", C5), bank)
    assert report.passed, report.violations


# citations ---------------------------------------------------------------------------------


def test_blank_id_next_to_a_valid_one_fails(bank: FactBank) -> None:
    report = audit(one_bullet(bank, "Led ledger redesign cutting latency 38%.", "", N1), bank)
    v = only(report, "missing_source")
    assert "空白" in v.detail


def test_more_than_three_citations_fail(bank: FactBank) -> None:
    text = "Led a 6-engineer squad on payment APIs for 14 services, ledgers and reconciliation."
    report = audit(one_bullet(bank, text, N1, N2, N3, N4, N5), bank)
    assert any("最多引用 3 个" in v.detail for v in report.violations)


def test_decorative_citation_fails(bank: FactBank) -> None:
    text = "Cut p99 latency 38% (420 ms → 260 ms)."
    v = only(audit(one_bullet(bank, text, N1, f"{NW}.6"), bank), "missing_source")
    assert f"{NW}.6" in v.detail and v.fact_ids == [f"{NW}.6"]


# skills ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "label",
    [
        "Expert, 10+ yrs",
        "expert-level, certified",
        "Languages (also rust and scala)",
        "certified kubernetes administrator",
    ],
)
def test_skill_label_cannot_smuggle_claims(bank: FactBank, label: str) -> None:
    resume = faithful(bank)
    resume.skills[0].label = label
    v = only(audit(resume, bank), "skill_not_in_source")
    assert label in v.detail


@pytest.mark.parametrize("label", ["Programming Languages", "Languages", "Tooling and platforms"])
def test_generic_or_master_skill_labels_pass(bank: FactBank, label: str) -> None:
    resume = faithful(bank)
    resume.skills[0].label = label
    assert audit(resume, bank).passed


def test_skill_group_must_use_every_cited_fact(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.skills[0].source_fact_ids = ["skills.languages", "skills.data"]
    v = only(audit(resume, bank), "missing_source")
    assert "skills.data" in v.detail


def test_recased_skill_item_only_warns(bank: FactBank) -> None:
    resume = faithful(bank)
    resume.skills[0].items = ["go", "java"]
    report = audit(resume, bank)
    assert report.passed and any("大小写" in w for w in report.warnings)


# laundering through ordinary lower-case words of the cited fact (probe p3) -------------------

LAUNDRY_MD = """---
name: "Pat Doe"
email: "pat@example.com"
---
## Experience
### [exp.a] Software Engineer | Acme Corp
> Remote | 2020-01 – 2022-12
- [exp.a.1] Owned the go-live checklist and scaled the cluster to 40 nodes; the release goes out weekly.
- [exp.a.2] Added guard rails at the helm of a swift rollback process; helped juniors react to incidents and spark ideas in the spring planning cycle.
- [exp.a.3] Wrote a lambda function to trust but verify block storage writes.
## Skills
- [skills.lang] Languages: Python
"""  # noqa: E501


@pytest.fixture(scope="module")
def laundry() -> FactBank:
    return parse_master_resume(LAUNDRY_MD)


@pytest.mark.parametrize(
    ("text", "fact"),
    [
        ("Built the release tooling in Go and scaled the cluster to 40 nodes.", "exp.a.1"),
        ("Built the weekly release in Go.", "exp.a.1"),
        ("Built cluster tooling in Node for 40 nodes.", "exp.a.1"),
        ("Built Ruby on Rails guard rails.", "exp.a.2"),
        ("Added guard rails using Rails.", "exp.a.2"),
        ("Packaged the rollback process with Helm.", "exp.a.2"),
        ("Rebuilt the rollback process in Swift.", "exp.a.2"),
        ("Built incident dashboards in React.", "exp.a.2"),
        ("Ran Spark jobs for planning.", "exp.a.2"),
        ("Built Spring services in the planning cycle.", "exp.a.2"),
        ("Wrote an AWS Lambda function.", "exp.a.3"),
        ("Wrote a Lambda function to verify writes.", "exp.a.3"),
        ("Joined Block to verify block storage writes.", "exp.a.3"),
        ("Made releases 40% faster.", "exp.a.1"),
        ("Led 40 engineers on the go-live checklist.", "exp.a.1"),
    ],
)
def test_names_are_not_laundered_from_common_words(laundry: FactBank, text: str, fact: str) -> None:
    report = audit(one_bullet(laundry, text, fact, entry_id="exp.a"), laundry)
    assert not report.passed


def test_reusing_the_facts_own_common_words_passes(laundry: FactBank) -> None:
    text = "Added guard rails at the helm of a swift rollback process."
    assert audit(one_bullet(laundry, text, "exp.a.2", entry_id="exp.a"), laundry).passed


# honest rewordings from the review that must keep passing (probe p5) -----------------------

HONEST_PROBES = [
    pytest.param("Sped up CI builds from 28 to 9 minutes with remote caching.", C5, id="sped"),
    pytest.param(
        "Spun up remote caching for the CI pipeline, reducing build time from 28 to 9 minutes.",
        C5,
        id="spun",
    ),
    pytest.param("Hit 18k TPS on the ledger write path ahead of Black Friday 2025.", N3, id="hit"),
    pytest.param(
        "Overhauled the CI pipeline with remote caching: builds went from 28 to 9 minutes.",
        C5,
        id="overhauled",
    ),
    pytest.param(
        "Scaled ledger writes 4.3x (4,200 → 18,000 TPS) before Black Friday 2025.",
        N3,
        id="ratio-derived",
    ),
    pytest.param(
        "Cut p95 latency of the billing API 60% (480 ms to 190 ms) through Redis caching.",
        C3,
        id="percent-derived",
    ),
    pytest.param(
        "Redesigned Northwind's settlement ledger, cutting p99 latency 38%.", N1, id="possessive"
    ),
    pytest.param(
        "Rewrote the settlement ledger in Golang on PostgreSQL and Kafka, cutting p99 latency 38%.",
        N1,
        id="golang",
    ),
    pytest.param("Mentored four engineers and led a squad of six engineers.", N4, id="words"),
]


@pytest.mark.parametrize(("text", "fact"), HONEST_PROBES)
def test_probe_honest_rewording_passes(bank: FactBank, text: str, fact: str) -> None:
    entry_id = CONTOSO if fact.startswith(CONTOSO) else NW
    report = audit(one_bullet(bank, text, fact, entry_id=entry_id), bank)
    assert report.passed, report.violations


@pytest.mark.parametrize(
    "text",
    [
        "Pragmatic backend engineer with 6 years in Go and Java.",
        "Hands-on backend engineer with six years in Go and Java.",
        "Seattle-based backend engineer with 6 years building payment systems.",
        "Results-driven backend engineer: 6 years of payment and ledger systems.",
        "Payments engineer with 6 years in Go and Java.",
        "Backend engineer with 6 years of Golang and Java, based in Seattle.",
    ],
)
def test_probe_honest_summary_styles_pass(bank: FactBank, text: str) -> None:
    report = audit(summary_only(bank, text, "summary.1"), bank)
    assert report.passed, report.violations


@pytest.mark.parametrize(
    ("text", "fact", "kind"),
    [
        # deliberate: adds a month the source does not have
        ("Scaled ledger writes to 18,000 TPS before Black Friday (Nov 2025).", N3, "date"),
        # deliberate: the source says CI, not CI/CD
        ("Rebuilt the CI/CD pipeline, cutting build time from 28 to 9 minutes.", C5, "name"),
    ],
)
def test_added_precision_is_rejected(bank: FactBank, text: str, fact: str, kind: str) -> None:
    entry_id = CONTOSO if fact.startswith(CONTOSO) else NW
    report = audit(one_bullet(bank, text, fact, entry_id=entry_id), bank)
    assert [v.kind for v in report.violations] == ["date_not_in_source" if kind == "date" else NAME]


def test_violation_lists_each_unsupported_name_once() -> None:
    """「Rust」 and 「rust」 are one problem, so the reviewer sees it once."""
    assert fact_audit._unique_casefold(["Rust", "rust", "Kafka", "RUST"]) == ["Rust", "Kafka"]
