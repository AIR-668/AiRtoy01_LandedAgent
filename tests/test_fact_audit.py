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
            "Backend engineer with six years in Go and Java; scaled a ledger to 18,000 TPS.",
            "summary.1",
            f"{NW}.3",
        )
    ]
    assert audit(resume, bank).passed


def test_summary_naming_an_employer_is_checked_as_a_whole_line(bank: FactBank) -> None:
    """The whole line reads as being about the employer it names, whatever the punctuation."""
    resume = faithful(bank)
    resume.summary = [
        bullet(
            "Backend engineer with six years in Go and Java; scaled a ledger to 18,000 TPS at "
            "Northwind Payments.",
            "summary.1",
            f"{NW}.3",
        )
    ]
    v = only(audit(resume, bank), "cross_entry_source")
    assert "「Go」" in v.detail and "「Java」" in v.detail and "18,000" not in v.detail
    # the same content as two lines passes: only the second one names Northwind
    resume.summary = [
        bullet("Backend engineer with six years in Go and Java.", "summary.1"),
        bullet("Scaled a ledger to 18,000 TPS at Northwind Payments.", f"{NW}.3"),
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
    [("job_id", "jobs/facts"), ("job_id", "Tailspin_Job"), ("template", "x/y"), ("template", "A")],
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


# ── review round s9: summary scope, word numbers, claims, first-word names, swapped numbers ──


def test_summary_colon_cannot_move_numbers_to_the_named_employer(bank: FactBank) -> None:
    """Repro: the colon used to cut the employer off from the numbers it was given."""
    text = (
        "At Contoso Cloud: led a 6-engineer squad that moved a settlement ledger to 18,000 TPS "
        "and cut p99 latency by 38%."
    )
    for line in (text, text.replace(":", ","), text.replace(":", ";"), text.replace(":", ".")):
        v = only(audit(summary_only(bank, line, "summary.2", C3), bank), CROSS)
        assert "exp.contoso.2020" in v.detail
        assert "「6」" in v.detail and "「18,000」" in v.detail and "「38%」" in v.detail


def test_summary_name_in_a_cited_fact_of_another_entry_does_not_hide_it(bank: FactBank) -> None:
    """proj.ledgerlint.2022.2 mentions Contoso Cloud; its numbers may be put under Contoso,
    the Northwind numbers of summary.2 may not."""
    honest = (
        "Ran LedgerLint on 3 internal services at Contoso Cloud and found 17 race-condition risks."
    )
    report = audit(summary_only(bank, honest, "proj.ledgerlint.2022.2"), bank)
    assert report.passed, report.violations
    moved = "At Contoso Cloud, led a 6-engineer squad that moved a ledger to 18,000 TPS."
    v = only(audit(summary_only(bank, moved, "summary.2", "proj.ledgerlint.2022.2"), bank), CROSS)
    assert "「6」" in v.detail and "「18,000」" in v.detail


def test_summary_citing_only_the_named_entry_passes(bank: FactBank) -> None:
    text = "At Contoso Cloud: cut p95 billing API latency from 480 ms to 190 ms with Redis caching."
    report = audit(summary_only(bank, text, C3), bank)
    assert report.passed, report.violations


def test_skills_item_tied_to_years_across_a_colon_fails(bank: FactBank) -> None:
    text = "Built Terraform and AWS infrastructure: 6 years."
    v = only(audit(summary_only(bank, text, "skills.infra", "summary.1"), bank), CROSS)
    assert "Terraform" in v.detail


WORD_NUMBERS = [
    pytest.param("Backend engineer with over a decade in Go and Java.", "a decade", id="decade"),
    pytest.param("Backend engineer with two decades in Go and Java.", "two decades", id="decades"),
    pytest.param(
        "Led a 6-engineer squad that cut p99 latency by a third.", "by a third", id="third"
    ),
    pytest.param(
        "Led a 6-engineer squad that moved two thirds of a settlement ledger.",
        "two thirds",
        id="two-thirds",
    ),
    pytest.param(
        "Led a 6-engineer squad that moved a quarter of a settlement ledger.",
        "a quarter",
        id="quarter",
    ),
    pytest.param("Led a 6-engineer squad that halved p99 latency.", "halved", id="halved"),
    pytest.param("Led a squad that cut half of the p99 latency.", "half", id="half-of"),
    pytest.param("Led a squad that moved half our ledger traffic.", "half", id="half"),
    pytest.param("Led a squad that would double ledger throughput.", "double", id="double"),
    pytest.param("Led a squad that kept doubling ledger throughput.", "doubling", id="doubling"),
    pytest.param("Led a squad that tripled ledger throughput.", "tripled", id="tripled"),
    pytest.param("Led a squad that moved a ledger twice as fast.", "twice", id="twice"),
    pytest.param("Led dozens of engineers on a settlement ledger.", "dozens", id="dozens"),
    pytest.param("Led hundreds of engineers on a settlement ledger.", "hundreds", id="hundreds"),
    pytest.param("Led tens of engineers on a settlement ledger.", "tens", id="tens-of"),
]


@pytest.mark.parametrize(("text", "shown"), WORD_NUMBERS)
def test_spelled_out_quantities_need_a_source(bank: FactBank, text: str, shown: str) -> None:
    ids = ["summary.1"] if "Java" in text else ["summary.2"]
    v = only(audit(summary_only(bank, text, *ids), bank), NUM)
    assert f"「{shown}」" in v.detail


SPELLED_MD = """---
name: "Pat Doe"
email: "pat@example.com"
---
## Experience
### [exp.a] Software Engineer | Contoso Labs
> Remote | 2010-01 – 2022-12
- [exp.a.1] Owned the billing service for over a decade and cut its p99 latency by a third.
- [exp.a.2] Doubled deploy frequency and moved half of the fleet to a double-entry ledger.
- [exp.a.3] Graduated with a GPA of 3.7/4.0 from the night programme.
"""


@pytest.fixture(scope="module")
def spelled() -> FactBank:
    return parse_master_resume(SPELLED_MD)


@pytest.mark.parametrize(
    ("text", "fact"),
    [
        ("Ran the billing service for over a decade.", "exp.a.1"),
        ("Cut billing p99 latency by a third.", "exp.a.1"),
        ("Moved half of the fleet to a double-entry ledger.", "exp.a.2"),
        ("Doubled deploy frequency.", "exp.a.2"),
        ("Built a double-entry ledger.", "exp.a.2"),  # a compound, not "two times"
        ("Graduated from the night programme with a 3.7/4.0 GPA.", "exp.a.3"),
    ],
)
def test_spelled_out_quantities_from_the_fact_pass(spelled: FactBank, text: str, fact: str) -> None:
    report = audit(one_bullet(spelled, text, fact, entry_id="exp.a"), spelled)
    assert report.passed, report.violations


CLAIMS = [
    pytest.param("Founding engineer with 6 years in Go and Java.", "Founding", id="founding"),
    pytest.param("Founded a payments guild; 6 years in Go and Java.", "Founded", id="founded"),
    pytest.param("Published a paper on payment systems in Go and Java.", "Published", id="paper"),
    pytest.param("Principal engineer with 6 years in Go and Java.", "Principal", id="principal"),
    pytest.param("Staff engineer with 6 years in Go and Java.", "Staff", id="staff"),
    pytest.param("Tech lead with 6 years in Go and Java.", "lead", id="lead"),
    pytest.param("Head of payments with 6 years in Go and Java.", "Head", id="head-of"),
    pytest.param("Patent holder with 6 years in Go and Java.", "Patent", id="patent"),
    pytest.param("Award-winning engineer with 6 years in Go and Java.", "Award", id="award"),
]


@pytest.mark.parametrize(("text", "word"), CLAIMS)
def test_title_and_seniority_claims_need_a_source(bank: FactBank, text: str, word: str) -> None:
    v = only(audit(summary_only(bank, text, "summary.1"), bank), NAME)
    assert word.lower() in v.detail.lower()


def test_claim_words_from_the_fact_pass() -> None:
    master = """---
name: "Pat Doe"
email: "pat@example.com"
---
## Experience
### [exp.a] Founding Engineer | Contoso Labs
> Remote | 2019-01 – 2022-12
- [exp.a.1] Published a paper on ledger consistency and led the payments guild.
"""
    bank = parse_master_resume(master)
    text = "Published a paper on ledger consistency as a founding engineer."
    report = audit(one_bullet(bank, text, "exp.a.1", entry_id="exp.a"), bank)
    assert report.passed, report.violations


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("Globex alum: backend engineer with 6 years in Go and Java.", "Globex"),
        ("Zanzibar-style backend engineer with 6 years in Go and Java.", "Zanzibar"),
        ("Ex-Fabrikam backend engineer with 6 years in Go and Java.", "Ex-Fabrikam"),
        ("Backend engineer with 6 years in Go and Java. Tailspin veteran.", "Tailspin"),
    ],
)
def test_unknown_capitalised_first_word_is_a_name(bank: FactBank, text: str, name: str) -> None:
    v = only(audit(summary_only(bank, text, "summary.1"), bank), NAME)
    assert f"「{name}」" in v.detail
    assert "在句首" in v.detail  # tells the agent how to fix an ordinary word, too


@pytest.mark.parametrize(
    "text",
    [
        "Led the redesign of the settlement ledger, cutting p99 latency 38%.",
        "Built an event-sourced settlement ledger on Go, PostgreSQL and Kafka.",
        "Designed an event-sourced settlement ledger on Go, PostgreSQL and Kafka.",
        "Reduced p99 latency 38% by redesigning the settlement ledger.",
        "Orchestrated the settlement ledger redesign, cutting p99 latency 38%.",
        "Spearheaded the settlement ledger redesign, cutting p99 latency 38%.",
        "Pioneered an event-sourced settlement ledger on Go, PostgreSQL and Kafka.",
        "Revamped the settlement ledger, cutting p99 latency 38%.",
        "Taught the team event sourcing while redesigning the settlement ledger.",
        "Spoke for the settlement ledger redesign, cutting p99 latency 38%.",
        "Previously led the settlement ledger redesign, cutting p99 latency 38%.",
        "Together with the team, redesigned the settlement ledger (p99 latency 38% lower).",
        "Owner of the settlement ledger redesign, cutting p99 latency 38%.",
    ],
)
def test_ordinary_first_words_stay_clean(bank: FactBank, text: str) -> None:
    report = audit(one_bullet(bank, text, N1), bank)
    assert report.passed, report.violations


@pytest.mark.parametrize(
    "text",
    [
        "Backend engineer with 6 years in Go and Java.",
        "Backend developer with 6 years building payment and ledger systems in Go and Java.",
        "Platform engineer with 6 years of Go and Java.",
        "Former backend engineer with 6 years in Go and Java.",
        "Full-stack engineer with 6 years in Go and Java.",
        "Distributed-systems engineer with 6 years in Go and Java.",
        "Seattle backend engineer with 6 years in Go and Java.",
    ],
)
def test_ordinary_summary_openers_stay_clean(bank: FactBank, text: str) -> None:
    report = audit(summary_only(bank, text, "summary.1"), bank)
    assert report.passed, report.violations


GPA = "edu.lakeside.2019.2"


@pytest.mark.parametrize(
    "text",
    [
        "Teaching assistant for Distributed Systems (120 students); GPA 4.0/4.0.",
        "Teaching assistant for Distributed Systems; GPA 4.0.",
        "GPA 4.0 as teaching assistant for Distributed Systems.",
    ],
)
def test_number_swapped_inside_one_fact_fails(bank: FactBank, text: str) -> None:
    """The fact says GPA 3.9/4.0: 4.0 is in the fact, but as the scale, not as the GPA."""
    v = only(audit(one_bullet(bank, text, GPA, entry_id=EDU), bank), NUM)
    assert "3.9/4.0" in v.detail


def test_reversed_range_fails(bank: FactBank) -> None:
    text = "Moved p99 latency of the ledger from 260 ms to 420 ms with an event-sourced redesign."
    v = only(audit(one_bullet(bank, text, N1), bank), NUM)
    assert "260 ms to 420 ms" in v.detail and "420 ms → 260 ms" in v.detail


@pytest.mark.parametrize(
    "text",
    [
        "Teaching assistant for Distributed Systems (120 students); GPA 3.9/4.0.",
        "3.9/4.0 GPA; teaching assistant for Distributed Systems with 120 students.",
        "Graduated with a 3.9 GPA; teaching assistant for Distributed Systems.",
    ],
)
def test_numbers_in_their_own_role_pass(bank: FactBank, text: str) -> None:
    report = audit(one_bullet(bank, text, GPA, entry_id=EDU), bank)
    assert report.passed, report.violations
    assert not any("后一个数" in w for w in report.warnings)


def test_scale_number_in_another_role_warns(bank: FactBank) -> None:
    text = "Teaching assistant for 120 students on a 4.0 scale of Distributed Systems courses."
    report = audit(one_bullet(bank, text, GPA, entry_id=EDU), bank)
    assert report.passed, report.violations
    assert any("「4.0」" in w and "3.9/4.0" in w for w in report.warnings)


# ── review round s9 (second pass): moved numbers, mixed ranges, promotions, planted words ────

EV = "edu.eastvale.2017"


@pytest.mark.parametrize(
    ("text", "fact", "entry"),
    [
        pytest.param(
            "Led a 4-engineer squad and mentored 6 engineers.", f"{NW}.4", NW, id="squad-swap"
        ),
        pytest.param(
            "Eliminated duplicate-charge incidents (0 in the two prior quarters, 11 since).",
            f"{NW}.2",
            NW,
            id="quarters-swap",
        ),
        pytest.param("Dean's List for 8 of 8 semesters.", f"{EV}.1", EV, id="n-of-m"),
        pytest.param(
            "Twice cut p99 latency 38% on the settlement ledger.", f"{NW}.1", NW, id="twice"
        ),
    ],
)
def test_a_number_moved_inside_one_fact_fails(
    bank: FactBank, text: str, fact: str, entry: str
) -> None:
    """Review repros: each number exists in the fact, but not where the line puts it."""
    only(audit(one_bullet(bank, text, fact, entry_id=entry), bank), NUM)


@pytest.mark.parametrize(
    ("text", "ids", "shown"),
    [
        pytest.param(
            "Cut API latency from 480 ms to 260 ms.",
            (f"{NW}.1", f"{CONTOSO}.3"),
            "480 ms to 260 ms",
            id="range-of-two-facts",
        ),
        pytest.param(
            "Mentored 40 engineers.", (f"{NW}.4", f"{CONTOSO}.5"), "40", id="org-size-as-mentees"
        ),
        pytest.param(
            "Cut p99 latency by 45%.", (f"{NW}.1", f"{NW}.4"), "45%", id="pages-as-latency"
        ),
    ],
)
def test_a_number_borrowed_from_another_fact_fails(
    bank: FactBank, text: str, ids: tuple[str, ...], shown: str
) -> None:
    v = only(audit(summary_only(bank, text, *ids), bank), NUM)
    assert f"「{shown}」" in v.detail


@pytest.mark.parametrize(
    ("text", "fact", "entry"),
    [
        ("Led a squad of 6 engineers and mentored 4 of them.", f"{NW}.4", NW),
        ("Mentored 4 engineers while leading a 6-engineer squad.", f"{NW}.4", NW),
        ("Reduced on-call pages by 45% by redesigning the alert rules.", f"{NW}.4", NW),
        (
            "Built an idempotency-key framework adopted by 14 services, taking duplicate-charge "
            "incidents from 11 to 0.",
            f"{NW}.2",
            NW,
        ),
        ("Scaled ledger writes 4.3x, from 4,200 to 18,000 TPS.", f"{NW}.3", NW),
        (
            "Cut CI build time from 28 to 9 minutes for a 40-engineer organization.",
            f"{CONTOSO}.5",
            CONTOSO,
        ),
        ("Cut billing API p95 latency 60% (480 ms → 190 ms).", f"{CONTOSO}.3", CONTOSO),
        ("Dean's List for 6 of 8 semesters; graduated with honors.", f"{EV}.1", EV),
    ],
)
def test_numbers_in_their_own_place_pass(bank: FactBank, text: str, fact: str, entry: str) -> None:
    report = audit(one_bullet(bank, text, fact, entry_id=entry), bank)
    assert report.passed, report.violations
    assert not any("请确认这里没有" in w for w in report.warnings), report.warnings


def test_an_org_size_used_as_another_count_warns(bank: FactBank) -> None:
    text = "Rebuilt the CI pipeline with remote caching for 40 engineers."
    report = audit(one_bullet(bank, text, f"{CONTOSO}.5", entry_id=CONTOSO), bank)
    assert report.passed, report.violations
    assert any("「40」" in w and "organization" in w for w in report.warnings), report.warnings


def test_a_named_entry_with_uncited_facts_says_how_to_fix(bank: FactBank) -> None:
    text = "Northwind Payments: led a 6-engineer squad."
    report = audit(summary_only(bank, text, "summary.2"), bank)
    v = next(v for v in report.violations if v.kind == CROSS)
    assert "在这个条目的事实里有，但这条没有引用那些事实" in v.detail
    assert v.detail.endswith("引用该条目自己的事实 ID，或去掉名字。")


PROMOTED_MD = """---
name: "Pat Doe"
email: "pat@example.com"
headline: "Backend Engineer"
---
## Summary
- [summary.1] Backend engineer with 8 years in Go and Java.
## Experience
### [exp.fabrikam.2022] Staff Engineer | Fabrikam Labs
> Remote | 2022-01 – Present
- [exp.fabrikam.2022.1] Cut checkout p99 latency 41% (510 ms → 300 ms) on a Go service.
### [exp.fabrikam.2019] Software Engineer | Fabrikam Labs
> Remote | 2019-01 – 2021-12
- [exp.fabrikam.2019.1] Built a Java billing pipeline processing 2M invoices per month.
### [exp.tailspin.2016] Software Engineer | Tailspin Toys
> Remote | 2016-01 – 2018-12
- [exp.tailspin.2016.1] Migrated 12 services to Kubernetes.
"""


@pytest.fixture(scope="module")
def promoted() -> FactBank:
    return parse_master_resume(PROMOTED_MD)


@pytest.mark.parametrize(
    ("text", "ids"),
    [
        (
            "Fabrikam Labs: cut checkout p99 latency 41% (510 ms → 300 ms).",
            ("exp.fabrikam.2022.1",),
        ),
        (
            "At Fabrikam Labs, cut checkout p99 latency 41% and built a Java billing pipeline "
            "processing 2M invoices per month.",
            ("exp.fabrikam.2022.1", "exp.fabrikam.2019.1"),
        ),
    ],
)
def test_one_employer_with_two_entries_is_one_name(
    promoted: FactBank, text: str, ids: tuple[str, ...]
) -> None:
    """Review repro: a promotion (two entries of Fabrikam Labs) failed and named the wrong one."""
    report = audit(summary_only(promoted, text, *ids), promoted)
    assert report.passed, report.violations


def test_a_promotion_group_still_keeps_other_employers_out(promoted: FactBank) -> None:
    text = "Fabrikam Labs: migrated 12 services to Kubernetes."
    report = audit(summary_only(promoted, text, "exp.tailspin.2016.1"), promoted)
    v = next(v for v in report.violations if v.kind == CROSS)
    assert "exp.fabrikam.2022" in v.detail and "exp.fabrikam.2019" in v.detail


def test_a_title_of_one_entry_names_that_entry(promoted: FactBank) -> None:
    """Review repro: "Staff engineer with 8 years" put the summary's 8 years under Staff."""
    text = "Staff engineer with 8 years in Go and Java."
    report = audit(summary_only(promoted, text, "summary.1", "exp.fabrikam.2022.1"), promoted)
    v = next(v for v in report.violations if v.kind == CROSS)
    assert "「Staff」" in v.detail and "8 years" in v.detail
    plain = "Backend engineer with 8 years in Go and Java."
    assert audit(summary_only(promoted, plain, "summary.1"), promoted).passed


@pytest.mark.parametrize("name", ["Grammarly", "Optimizely", "Medtronic"])
def test_a_company_with_a_word_ending_is_still_a_name(bank: FactBank, name: str) -> None:
    """Review repro: -ly / -ic endings made these first words "ordinary" (a warning only)."""
    text = f"{name} veteran with 6 years in Go and Java."
    v = only(audit(summary_only(bank, text, "summary.1"), bank), NAME)
    assert name in v.detail


def test_a_lower_case_word_in_the_draft_does_not_clear_a_name(bank: FactBank) -> None:
    """Review repro: "globex" written in lower case elsewhere in the draft cleared "Globex"."""
    resume = TailoredResume(
        job_id="j1",
        contact=bank.contact.model_copy(deep=True),
        summary=[
            bullet("Globex alum with 6 years in Go and Java.", "summary.1"),
            bullet("Backend engineer with 6 years in Go and Java, globex style.", "summary.1"),
        ],
        sections=[],
    )
    report = audit(resume, bank)
    assert any(v.kind == NAME and "Globex" in v.detail for v in report.violations)


@pytest.mark.parametrize(
    "opener",
    ["Successfully", "Consistently", "Analytical", "Strategic", "Critical", "Thorough", "Friendly"],
)
def test_ordinary_words_with_those_endings_stay_clean(bank: FactBank, opener: str) -> None:
    text = f"{opener} backend engineer with 6 years building payment and ledger systems in Go."
    report = audit(summary_only(bank, text, "summary.1"), bank)
    assert report.passed, report.violations


# ── review round s9 (third pass) ──────────────────────────────────────────────────────────────

LEDGERLINT, RETRYKIT = "proj.ledgerlint.2022.1", "proj.retrykit.2024.1"


def test_two_projects_with_one_org_label_are_two_names(bank: FactBank) -> None:
    """Review repro: both sample projects say "Personal project"; grouping by that label let
    RetryKit take LedgerLint's stars (develop fails it with cross_entry_source)."""
    text = "RetryKit earned 410 GitHub stars and LedgerLint was adopted by 9 external repositories."
    report = audit(summary_only(bank, text, LEDGERLINT, RETRYKIT), bank)
    assert CROSS in kinds(report), report.violations


@pytest.mark.parametrize(
    ("text", "ids"),
    [
        (
            "Built LedgerLint, a Python static-analysis tool with 410 GitHub stars.",
            (LEDGERLINT,),
        ),
        (
            "Built open-source payment tooling with 410 GitHub stars and adoption by 9 external "
            "repositories.",
            (LEDGERLINT, RETRYKIT),
        ),
    ],
)
def test_projects_named_by_their_own_facts_pass(
    bank: FactBank, text: str, ids: tuple[str, ...]
) -> None:
    assert audit(summary_only(bank, text, *ids), bank).passed


@pytest.mark.parametrize(
    "org",
    [
        "Freelance",
        "Self-employed",
        "Independent",
        "Contract",
        "Capstone project",
        "Course project",
        "Hackathon",
    ],
)
def test_a_generic_org_label_never_groups_entries(org: str) -> None:
    """Two entries under one generic label are two stints, not one employer (a promotion):
    naming the label does not let one entry's numbers pass for the other's."""
    md = f"""---
name: "Pat Doe"
email: "pat@example.com"
---
## Experience
### [exp.alpha.2021] Backend Developer | {org}
> Remote | 2021-01 – 2021-12
- [exp.alpha.2021.1] Wrote a Go job scheduler used by 12 teams.
### [exp.beta.2022] Data Engineer | {org}
> Remote | 2022-01 – 2022-12
- [exp.beta.2022.1] Built a Rust log parser handling 3 TB per day.
"""
    bank = parse_master_resume(md)
    text = f"{org}: a Go job scheduler used by 12 teams and a Rust parser handling 3 TB per day."
    report = audit(summary_only(bank, text, "exp.alpha.2021.1", "exp.beta.2022.1"), bank)
    assert CROSS in kinds(report), report.violations


@pytest.mark.parametrize(
    ("text", "ids", "shown"),
    [
        pytest.param(
            "Shrank ledger write path from 3 days to 4 hours and scaled reconciliation from "
            "4,200 to 18,000 TPS.",
            (f"{NW}.3", N5),
            "3 days to 4 hours",
            id="two-ranges-swapped",
        ),
        pytest.param(
            "Introduced quarterly failover drills for a 3-region deployment, reducing regional "
            "failover recovery time by 45%.",
            (N4, f"{NW}.6"),
            "45%",
            id="pages-as-recovery-time",
        ),
        pytest.param(
            "Cut p99 latency from 25 min to 6 min and regional failover recovery 38%.",
            (N1, f"{NW}.6"),
            "25 min to 6 min",
            id="latency-and-recovery-swapped",
        ),
        pytest.param(
            "Cut pages and p99 latency by 38% and 45% respectively.",
            (N1, N4),
            "38%",
            id="respectively",
        ),
    ],
)
def test_a_number_moved_between_two_cited_facts_fails(
    bank: FactBank, text: str, ids: tuple[str, ...], shown: str
) -> None:
    v = only(audit(summary_only(bank, text, *ids), bank), NUM)
    assert f"「{shown}」" in v.detail


@pytest.mark.parametrize(
    ("text", "ids"),
    [
        ("Cut p99 latency from 420 ms to 260 ms (38%).", (N1,)),
        (
            "Scaled ledger write path from 4,200 to 18,000 TPS and shrank manual reconciliation "
            "from 3 days to 4 hours.",
            (f"{NW}.3", N5),
        ),
        (
            "Cut on-call pages by 45% and regional failover recovery time from 25 min to 6 min.",
            (N4, f"{NW}.6"),
        ),
        (
            "Cut p99 latency 38% and regional failover recovery from 25 min to 6 min.",
            (N1, f"{NW}.6"),
        ),
        ("Cut p99 latency and pages by 38% and 45% respectively.", (N1, N4)),
        (  # the next clause's words are not the range's
            "Ran drills for a 3-region deployment, cutting failover recovery from 25 min to "
            "6 min, and reduced pages 45%.",
            (f"{NW}.6", N4),
        ),
        (
            "Cut p99 latency 38% (420 ms → 260 ms) and scaled writes from 4,200 to 18,000 TPS.",
            (N1, f"{NW}.3"),
        ),
    ],
)
def test_numbers_of_two_facts_in_their_own_place_pass(
    bank: FactBank, text: str, ids: tuple[str, ...]
) -> None:
    report = audit(summary_only(bank, text, *ids), bank)
    assert report.passed, report.violations


@pytest.mark.parametrize(
    "text",
    ["Dean's List for 8 semesters.", "Graduated with honors; Dean's List for all 8 semesters."],
)
def test_the_whole_of_n_of_m_is_not_the_count(bank: FactBank, text: str) -> None:
    """Review repro: "6 of 8 semesters" let "Dean's List for 8 semesters" pass."""
    v = only(audit(one_bullet(bank, text, f"{EV}.1", entry_id=EV), bank), NUM)
    assert "「8」" in v.detail and "6 of 8" in v.detail


def test_a_changed_n_of_m_names_its_own_fact(bank: FactBank) -> None:
    """Review nit: "4 of 8 semesters" pointed at "3.9/4.0" instead of "6 of 8"."""
    text = "Dean's List for 4 of 8 semesters."
    v = only(audit(summary_only(bank, text, f"{EV}.1", GPA), bank), NUM)
    assert "（事实：「6 of 8」）" in v.detail


@pytest.mark.parametrize(
    ("text", "ids"),
    [
        ("Led 40 engineers.", (N4, C5)),
        ("Managed 40 engineers.", (C5,)),
        ("Managed a team of 40 engineers on the CI pipeline.", (C5,)),
    ],
)
def test_leading_an_org_size_is_a_violation(
    bank: FactBank, text: str, ids: tuple[str, ...]
) -> None:
    """Review repro: "Managed 40 engineers" from "a 40-engineer organization" only warned."""
    v = only(audit(summary_only(bank, text, *ids), bank), NUM)
    assert "「40」" in v.detail


@pytest.mark.parametrize(
    "name",
    [
        "Boeing",
        "Indeed",
        "Rippling",
        "Confluent",
        "Betterment",
        "Airtable",
        "Intuitive",
        "Cognizant",
        "Notion",
    ],
)
def test_a_company_with_a_verb_ending_warns(bank: FactBank, name: str) -> None:
    report = audit(
        summary_only(bank, f"{name} veteran with 6 years in Go and Java.", "summary.1"), bank
    )
    assert report.passed, report.violations
    assert any(f"句首的「{name}」可能是公司名，master 里没有" in w for w in report.warnings)


@pytest.mark.parametrize(
    "opener",
    [
        "Orchestrated",
        "Orchestrating",
        "Spearheaded",
        "Pioneered",
        "Spearheading",
        "Streamlining",
        "Mitigated",
        "Remediated",
        "Centralized",
        "Headed",
    ],
)
def test_ordinary_action_verbs_get_no_company_warning(bank: FactBank, opener: str) -> None:
    text = f"{opener} the settlement ledger redesign, cutting p99 latency 38%."
    report = audit(one_bullet(bank, text, N1), bank)
    assert report.passed, report.violations
    assert not any("可能是公司名" in w for w in report.warnings), report.warnings


@pytest.mark.parametrize(
    ("opener", "name"),
    [
        ("Professional", "Distributed Systems Professional Certificate"),
        ("Cloud-native", "Contoso Cloud"),
    ],
)
def test_a_word_of_a_longer_name_opening_a_line_only_warns(
    bank: FactBank, opener: str, name: str
) -> None:
    """Review repro: an honest opener blocked the PDF with exit 4."""
    text = f"{opener} backend engineer with 6 years in Go and Java."
    report = audit(summary_only(bank, text, "summary.1"), bank)
    assert report.passed, report.violations
    assert any("在句首" in w and f"「{name}」" in w for w in report.warnings), report.warnings


@pytest.mark.parametrize("opener", ["Contoso", "Northwind", "Lakeside"])
def test_an_employer_word_opening_a_line_is_still_a_name(bank: FactBank, opener: str) -> None:
    text = f"{opener} alum with 6 years in Go and Java."
    report = audit(summary_only(bank, text, "summary.1"), bank)
    assert any(v.kind == NAME and opener in v.detail for v in report.violations)


# ── review round s9 (fourth pass) ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "ids", "fact_entry"),
    [
        pytest.param(
            "Improved regional failover recovery time from 25 min to 260 ms.",
            (N1, f"{NW}.6"),
            None,
            id="min-to-ms-of-two-facts",
        ),
        pytest.param(
            "Shrank manual reconciliation from 3 days to 6 minutes.",
            (N5, f"{NW}.6"),
            None,
            id="days-to-minutes-of-two-facts",
        ),
        pytest.param("Cut manual reconciliation from 4 hours to 3 days.", (N5,), NW, id="reversed"),
    ],
)
def test_a_range_of_two_units_is_checked_like_any_range(
    bank: FactBank, text: str, ids: tuple[str, ...], fact_entry: str | None
) -> None:
    """Review repro: "from 25 min to 260 ms" joined two facts (only same-unit ranges paired)."""
    resume = (
        one_bullet(bank, text, *ids, entry_id=fact_entry)
        if fact_entry
        else summary_only(bank, text, *ids)
    )
    only(audit(resume, bank), NUM)


def test_a_range_of_two_units_in_its_own_order_passes(bank: FactBank) -> None:
    text = "Shrank manual reconciliation from 3 days to 4 hours."
    report = audit(one_bullet(bank, text, N5), bank)
    assert report.passed, report.violations


@pytest.mark.parametrize(
    ("text", "ids", "entry", "pair"),
    [
        (
            "Built a Python tool adopted by 9 external repositories.",
            (LEDGERLINT, RETRYKIT),
            None,
            "「Python」和「9」",
        ),
        (
            "Wrote a Go library for retries that earned 410 GitHub stars.",
            (LEDGERLINT, RETRYKIT),
            None,
            "「Go」和「410」",
        ),
        (
            "Built a Java metering service protecting 200+ endpoints.",
            (f"{CONTOSO}.1", f"{CONTOSO}.4"),
            CONTOSO,
            "「Java」和「200+」",
        ),
    ],
)
def test_a_technology_and_a_number_of_two_facts_warn(
    bank: FactBank, text: str, ids: tuple[str, ...], entry: str | None, pair: str
) -> None:
    resume = (
        one_bullet(bank, text, *ids, entry_id=entry) if entry else summary_only(bank, text, *ids)
    )
    report = audit(resume, bank)
    assert report.passed, report.violations
    assert any(pair in w and "出自不同的事实" in w for w in report.warnings), report.warnings


def test_a_technology_and_its_own_number_do_not_warn(bank: FactBank) -> None:
    text = "Cut p99 latency 38% on a Go ledger and scaled Kafka consumers to 18,000 TPS."
    report = audit(summary_only(bank, text, N1, f"{NW}.3"), bank)
    assert report.passed, report.violations
    assert not any("出自不同的事实" in w for w in report.warnings), report.warnings


@pytest.mark.parametrize(
    ("text", "ids", "entry"),
    [
        (
            "Designed an idempotency-key framework for payment APIs across 14 services (11 in "
            "the two prior quarters, 0 since).",
            (N2,),
            NW,
        ),
        (
            "Eliminated duplicate-charge incidents across 14 services (11 in the two prior "
            "quarters, 0 since).",
            (N2,),
            NW,
        ),
        (
            "Rebuilt CI with remote caching (28 → 9 minutes) and cut billing API p95 latency "
            "(480 → 190 ms).",
            (C5, C3),
            CONTOSO,
        ),
        ("Scaled the ledger write path to 18,000 TPS with zero downtime.", (f"{NW}.3",), NW),
    ],
)
def test_review_honest_lines_pass(
    bank: FactBank, text: str, ids: tuple[str, ...], entry: str
) -> None:
    """Review: honest lines that the third pass failed."""
    report = audit(one_bullet(bank, text, *ids, entry_id=entry), bank)
    assert report.passed, report.violations


@pytest.mark.parametrize("verb", ["Directed", "Hired", "Headed a team of"])
def test_other_leadership_words_need_a_led_source(bank: FactBank, verb: str) -> None:
    v = only(audit(summary_only(bank, f"{verb} 40 engineers.", C5), bank), NUM)
    assert "「40」" in v.detail


# ── review round s9 (fifth pass) ──────────────────────────────────────────────────────────────

N6 = f"{NW}.6"


@pytest.mark.parametrize(
    ("text", "ids", "fact_entry"),
    [
        pytest.param(
            f"Cut failover recovery time from 25 min {gap} 260 ms.", (N1, N6), None, id=gap
        )
        for gap in (
            "down to",
            "to just",
            "to only",
            "to about",
            "to roughly",
            "to a mere",
            "all the way down to",
            "to less than",
        )
    ]
    + [
        pytest.param(
            "Cut failover recovery time from 25 min, to 260 ms.", (N1, N6), None, id="comma"
        ),
        pytest.param(
            "Cut reconciliation time from 3 days to just 6 minutes.",
            (N5, N6),
            None,
            id="days-to-just-minutes",
        ),
        pytest.param(
            "Shrank manual reconciliation from 4 hours down to 3 days.",
            (N5,),
            NW,
            id="reversed-two-units",
        ),
        pytest.param(
            "Cut p99 latency from 260 ms down to 420 ms.", (N1,), NW, id="reversed-one-unit"
        ),
        pytest.param(
            "Cut API latency from 480 ms down to 260 ms.",
            (N1, f"{CONTOSO}.3"),
            None,
            id="two-facts-one-unit",
        ),
    ],
)
def test_a_range_with_a_filler_word_is_checked_like_any_range(
    bank: FactBank, text: str, ids: tuple[str, ...], fact_entry: str | None
) -> None:
    """Review repros: a filler inside the range ("down to", "to just") skipped every range check."""
    resume = (
        one_bullet(bank, text, *ids, entry_id=fact_entry)
        if fact_entry
        else summary_only(bank, text, *ids)
    )
    report = audit(resume, bank)
    assert not report.passed
    assert set(kinds(report)) == {NUM}, report.violations  # "less than" is also a bound


@pytest.mark.parametrize(
    ("text", "ids", "entry"),
    [
        ("Cut p99 latency from 420 ms down to 260 ms.", (N1,), NW),
        ("Cut p99 latency from 420 ms to just 260 ms.", (N1,), NW),
        ("Shrank manual reconciliation from 3 days down to 4 hours.", (N5,), NW),
        ("Improved regional failover recovery time from 25 min down to 6 min.", (N6,), NW),
        ("Scaled the ledger write path from 4,200 up to 18,000 TPS.", (N3,), NW),
        ("Reduced build time from 28 down to 9 minutes.", (f"{CONTOSO}.5",), CONTOSO),
        ("Cut billing API p95 latency from 480 ms down to 190 ms.", (f"{CONTOSO}.3",), CONTOSO),
    ],
)
def test_a_range_with_a_filler_word_in_its_own_order_passes(
    bank: FactBank, text: str, ids: tuple[str, ...], entry: str
) -> None:
    report = audit(one_bullet(bank, text, *ids, entry_id=entry), bank)
    assert report.passed, report.violations


@pytest.mark.parametrize(
    "text",
    [
        "Recruited 40 engineers.",
        "Built a team of 40 engineers.",
        "Assembled a team of 40 engineers.",
        "Scaled the team to 40 engineers.",
        "Staffed a 40-engineer platform group.",
    ],
)
def test_team_building_claims_need_a_led_source(bank: FactBank, text: str) -> None:
    """Review repros: built from "a 40-engineer organization", these only warned."""
    v = only(audit(summary_only(bank, text, f"{CONTOSO}.5"), bank), NUM)
    assert "「40」" in v.detail


@pytest.mark.parametrize(
    ("text", "fact"),
    [
        ("Rebuilt the CI pipeline with remote caching for a 40-engineer organization.", C5),
        (
            "Built a multi-tenant usage-metering service in Java processing 1.2B events per day.",
            f"{CONTOSO}.1",
        ),
        ("Scaled the ledger write path to 18,000 TPS.", N3),
    ],
)
def test_building_a_system_is_no_team_claim(bank: FactBank, text: str, fact: str) -> None:
    report = audit(summary_only(bank, text, fact), bank)
    assert report.passed, report.violations


def test_one_project_line_gets_no_split_source_warning(bank: FactBank) -> None:
    """Review repro: six warnings on one honest line about one project (LedgerLint .1 + .2)."""
    text = (
        "Built a Python static-analysis tool (410 GitHub stars) that found 17 real "
        "race-condition risks in 3 internal services."
    )
    report = audit(summary_only(bank, text, LEDGERLINT, "proj.ledgerlint.2022.2"), bank)
    assert report.passed, report.violations
    assert not any("出自不同的事实" in w for w in report.warnings), report.warnings


def test_a_line_gets_one_split_source_warning(bank: FactBank) -> None:
    text = "Built a Python static-analysis tool adopted by 9 external repositories."
    report = audit(summary_only(bank, text, LEDGERLINT, RETRYKIT), bank)
    found = [w for w in report.warnings if "出自不同的事实" in w]
    assert len(found) == 1, report.warnings
    assert "「Python」和「9」" in found[0] and "「static-analysis」和「9」" in found[0]


@pytest.mark.parametrize("grade", ["highest honors", "high honors", "high honours"])
def test_a_higher_grade_of_honours_must_be_in_source(bank: FactBank, grade: str) -> None:
    """Review: "with honors" in the master supported "with highest honors"."""
    text = f"Graduated with {grade}; Dean's List for 6 of 8 semesters."
    v = only(audit(one_bullet(bank, text, f"{EV}.1", entry_id=EV), bank), NAME)
    assert grade in v.detail


def test_the_honours_of_the_master_pass(bank: FactBank) -> None:
    text = "Graduated with honors; Dean's List for 6 of 8 semesters."
    report = audit(one_bullet(bank, text, f"{EV}.1", entry_id=EV), bank)
    assert report.passed, report.violations


# ── review round s9 (sixth pass) ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "bound", ["under", "less than", "below", "<", "≤", "more than", "at least", ">", "≥"]
)
def test_a_bound_the_fact_does_not_have_fails(bank: FactBank, bound: str) -> None:
    """Review: "from 25 min to under 6 min" passed (the gap took the word, the pair was the
    fact's own). A '<' or '>' bound over a bare fact number is a claim the fact does not make."""
    text = f"Improved regional failover recovery time from 25 min to {bound} 6 min."
    v = only(audit(one_bullet(bank, text, N6), bank), NUM)
    assert f"「{bound} 6 min」" in v.detail


@pytest.mark.parametrize(
    "bound", ["nearly", "almost", "about", "around", "roughly", "approximately", "~", "≈"]
)
def test_an_approximate_bound_over_a_bare_fact_is_a_warning(bank: FactBank, bound: str) -> None:
    """Policy: a '~' word over a bare fact softens the fact, it does not invent one."""
    text = f"Improved regional failover recovery time from 25 min to {bound} 6 min."
    report = audit(one_bullet(bank, text, N6), bank)
    assert report.passed, report.violations
    assert len(report.warnings) == 1, report.warnings  # not also "「nearly」没有出现"
    assert f"「{bound} 6 min」是约数的说法" in report.warnings[0]


@pytest.mark.parametrize("bound", ["over", "up to", "Over"])
def test_over_or_up_to_over_a_bare_fact_is_a_warning(bank: FactBank, bound: str) -> None:
    """Policy: "over N" / "up to N" can mean "across N" / "as many as N", so they warn."""
    text = f"Improved regional failover recovery time from 25 min to {bound} 6 min."
    report = audit(one_bullet(bank, text, N6), bank)
    assert report.passed, report.violations
    assert len(report.warnings) == 1, report.warnings
    assert f"「{bound} 6 min」可能被读成" in report.warnings[0]
    assert "事实写的是「6 min」" in report.warnings[0]


def test_a_plus_suffix_over_a_bare_fact_fails(bank: FactBank) -> None:
    text = "Improved regional failover recovery time from 25 min to 6+ min."
    v = only(audit(one_bullet(bank, text, N6), bank), NUM)
    assert "6+" in v.detail


def test_a_bound_outside_a_range_fails_too(bank: FactBank) -> None:
    v = only(audit(one_bullet(bank, "Recovered a failed region in under 6 min.", N6), bank), NUM)
    assert "「under 6 min」" in v.detail


@pytest.mark.parametrize("filler", ["just", "only", "a mere"])
def test_a_filler_before_the_fact_number_passes(bank: FactBank, filler: str) -> None:
    text = f"Improved regional failover recovery time from 25 min to {filler} 6 min."
    report = audit(one_bullet(bank, text, N6), bank)
    assert report.passed, report.violations


# ── review round s9 (seventh pass) ────────────────────────────────────────────────────────────

BOUNDS_MD = """---
name: "Pat Doe"
email: "pat@example.com"
headline: "Backend Engineer"
---
## Summary
- [summary.1] Backend engineer with 8 years in Go and Java.
## Experience
### [exp.fabrikam.2022] Staff Engineer | Fabrikam Labs
> Remote | 2022-01 – Present
- [exp.fabrikam.2022.1] Cut regional failover recovery time to < 6 min with quarterly drills.
- [exp.fabrikam.2022.2] Scaled the ledger write path to ~18,000 TPS with Kafka consumers.
- [exp.fabrikam.2022.3] Kept the checkout error rate <1% during peak traffic.
- [exp.fabrikam.2022.4] Delivered sub-200 ms p99 latency for the payments API.
- [exp.fabrikam.2022.5] Cut build time to 9 minutes for a 40-engineer organization.
- [exp.fabrikam.2022.6] Protected 200+ endpoints with a Redis rate limiter.
- [exp.fabrikam.2022.7] Scaled the ingest path from 4,200 to 18,000 events per second.
"""
FAB = "exp.fabrikam.2022"


@pytest.fixture(scope="module")
def bounded() -> FactBank:
    return parse_master_resume(BOUNDS_MD)


@pytest.mark.parametrize(
    ("text", "fact"),
    [
        ("Cut regional failover recovery time to under 6 minutes with quarterly drills.", 1),
        ("Cut regional failover recovery time to 6 min with quarterly drills.", 1),
        ("Scaled the ledger write path to nearly 18,000 TPS with Kafka consumers.", 2),
        ("Scaled the ledger write path to about 18,000 TPS with Kafka consumers.", 2),
        ("Kept the checkout error rate less than 1% during peak traffic.", 3),
        ("Kept the checkout error rate below 1% during peak traffic.", 3),
        ("Delivered under 200 ms p99 latency for the payments API.", 4),
        ("Delivered sub-200 ms p99 latency for the payments API.", 4),
        ("Protected over 200 endpoints with a Redis rate limiter.", 6),
        ("Scaled the ingest path from 4,200 up to 18,000 events per second.", 7),
    ],
)
def test_a_bound_of_the_facts_class_passes(bounded: FactBank, text: str, fact: int) -> None:
    """Review repros: "under 6 minutes" from "< 6 min", "nearly 18,000 TPS" from "~18,000
    TPS", "less than 1%" from "<1%", "under 200 ms" from "sub-200 ms" were violations."""
    report = audit(one_bullet(bounded, text, f"{FAB}.{fact}", entry_id=FAB), bounded)
    assert report.passed, report.violations
    assert not report.warnings


@pytest.mark.parametrize(
    ("text", "fact", "shown"),
    [
        ("Cut build time to < 9 minutes for a 40-engineer organization.", 5, "< 9 minutes"),
        ("Cut build time to well under 9 minutes for a 40-engineer organization.", 5, "under"),
        ("Cut build time to at least 9 minutes for a 40-engineer organization.", 5, "at least"),
        ("Scaled the ingest path from 4,200 to more than 18,000 events per second.", 7, "more"),
        ("Cut regional failover recovery time to over 6 min with quarterly drills.", 1, "over"),
        ("Cut regional failover recovery time to ~6 min with quarterly drills.", 1, "~6 min"),
        ("Kept the checkout error rate around 1% during peak traffic.", 3, "around 1%"),
        ("Kept the checkout error rate over 1% during peak traffic.", 3, "over 1%"),
        (
            "Scaled the ledger write path to more than 18,000 TPS with Kafka consumers.",
            2,
            "more than",
        ),
        (
            "Scaled the ledger write path to over 18,000 TPS with Kafka consumers.",
            2,
            "over",
        ),
        ("Cut regional failover recovery time to nearly 6 min with quarterly drills.", 1, "nearly"),
    ],
)
def test_a_bound_of_another_class_fails(
    bounded: FactBank, text: str, fact: int, shown: str
) -> None:
    """Policy: when the fact has a bound, a line bound of another class always fails, the
    ambiguous "over" and the soft "~" words included."""
    v = only(audit(one_bullet(bounded, text, f"{FAB}.{fact}", entry_id=FAB), bounded), NUM)
    assert shown in v.detail


# ── review round s9 (eighth pass): the bound policy ───────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "fact", "warned"),
    [
        ("Cut build time to ~9 minutes for a 40-engineer organization.", 5, "~9 minutes"),
        ("Cut build time to about 9 minutes for a 40-engineer organization.", 5, "about 9"),
        ("Scaled the ingest path from 4,200 to over 18,000 events per second.", 7, "over 18,000"),
        ("Cut build time to up to 9 minutes for a 40-engineer organization.", 5, "up to 9"),
    ],
)
def test_a_soft_bound_over_a_bare_fact_passes_with_a_warning(
    bounded: FactBank, text: str, fact: int, warned: str
) -> None:
    report = audit(one_bullet(bounded, text, f"{FAB}.{fact}", entry_id=FAB), bounded)
    assert report.passed, report.violations
    assert any(warned in w for w in report.warnings), report.warnings


@pytest.mark.parametrize(
    "text",
    [
        "Cut build time to 9 minutes for a 40-engineer organization.",
        "Scaled the ingest path from 4,200 to 18,000 events per second.",
        "Scaled the ledger write path to 18,000 TPS with Kafka consumers.",
        "Kept the checkout error rate at 1% during peak traffic.",
    ],
)
def test_no_bound_in_the_line_passes_without_a_bound_warning(bounded: FactBank, text: str) -> None:
    fact = {"Cut": 5, "Scaled the in": 7, "Scaled the le": 2, "Kept": 3}
    key = next(k for k in fact if text.startswith(k))
    report = audit(one_bullet(bounded, text, f"{FAB}.{fact[key]}", entry_id=FAB), bounded)
    assert report.passed, report.violations
    assert not any("可能被读成" in w or "约数" in w for w in report.warnings), report.warnings


def test_the_sample_fixture_passes_with_an_over_warning(bank: FactBank) -> None:
    """The shipped sample says "tests over 50,000 randomized failure schedules" over the
    master's bare "50,000": it must audit clean (exit 0), with the ambiguity flagged."""
    data = (REPO_ROOT / "tests" / "fixtures" / "resume" / "tailored_sample.json").read_text(
        encoding="utf-8"
    )
    report = audit(TailoredResume.model_validate_json(data), bank)
    assert report.passed, report.violations
    found = [w for w in report.warnings if "「over 50,000」可能被读成" in w]
    assert len(found) == 1, report.warnings


# ── review round s9 (ninth pass): "-plus" is "+" ──────────────────────────────────────────────

PLUS_MD = """---
name: "Pat Doe"
email: "pat@example.com"
headline: "Backend Engineer"
---
## Summary
- [summary.1] Backend engineer with 8 years in Go and Java.
## Experience
### [exp.fabrikam.2022] Staff Engineer | Fabrikam Labs
> Remote | 2022-01 – Present
- [exp.fabrikam.2022.1] Scaled the ledger write path to 18,000 TPS with Kafka consumers.
- [exp.fabrikam.2022.2] Scaled the ingest path to 18,000+ TPS with Kafka consumers.
- [exp.fabrikam.2022.3] Grew the open-source linter to 410 stars on GitHub.
- [exp.fabrikam.2022.4] Migrated 30 services to Kubernetes.
- [exp.fabrikam.2022.5] Mentored 4 engineers on the platform team.
- [exp.fabrikam.2022.6] Processed 1.2B events per day through the pipeline.
"""


@pytest.fixture(scope="module")
def plussed() -> FactBank:
    return parse_master_resume(PLUS_MD)


@pytest.mark.parametrize(
    ("text", "fact", "shown"),
    [
        ("Scaled the ledger write path to 18,000-plus TPS with Kafka consumers.", 1, "18,000-plus"),
        (
            "Scaled the ledger write path to 18,000\u2013plus TPS with Kafka consumers.",
            1,
            "18,000\u2013plus",
        ),
        (
            "Scaled the ledger write path to 18,000\u2010plus TPS with Kafka consumers.",
            1,
            "18,000\u2010plus",
        ),
        (
            "Scaled the ledger write path to 18,000\u2011plus TPS with Kafka consumers.",
            1,
            "18,000\u2010plus",  # the bullet text is NFKC: U+2011 is U+2010 there
        ),
        (
            "Scaled the ledger write path to 18,000\u2212plus TPS with Kafka consumers.",
            1,
            "18,000\u2212plus",
        ),
        ("Grew the open-source linter to 410-plus stars on GitHub.", 3, "410-plus"),
        ("Migrated 30-plus services to Kubernetes.", 4, "30-plus"),
        ("Mentored 4-plus engineers on the platform team.", 5, "4-plus"),
        ("Processed 1.2B-plus events per day through the pipeline.", 6, "1.2B-plus"),
    ],
)
def test_a_plus_word_over_a_bare_fact_fails(
    plussed: FactBank, text: str, fact: int, shown: str
) -> None:
    """Review repros: "18,000-plus TPS" from a bare "18,000 TPS" passed with no warning; an en
    dash, U+2010 / U+2011 or a minus sign is the same "-plus"."""
    v = only(audit(one_bullet(plussed, text, f"{FAB}.{fact}", entry_id=FAB), plussed), NUM)
    assert f"「{shown}」" in v.detail


@pytest.mark.parametrize(
    "text",
    [
        "Scaled the ingest path to 18,000-plus TPS with Kafka consumers.",
        "Scaled the ingest path to 18,000\u2013plus TPS with Kafka consumers.",
        "Scaled the ingest path to 18,000\u2011plus TPS with Kafka consumers.",
        "Scaled the ingest path to 18,000 plus TPS with Kafka consumers.",
        "Scaled the ingest path to more than 18,000 TPS with Kafka consumers.",
    ],
)
def test_a_plus_word_over_a_plus_fact_passes(plussed: FactBank, text: str) -> None:
    report = audit(one_bullet(plussed, text, f"{FAB}.2", entry_id=FAB), plussed)
    assert report.passed, report.violations
    assert not report.warnings  # "plus" is no unknown word either


@pytest.mark.parametrize("plus", ["-plus", "\u2013plus", " plus"])
def test_a_plus_word_against_another_class_fails(bounded: FactBank, plus: str) -> None:
    text = f"Scaled the ledger write path to 18,000{plus} TPS with Kafka consumers."
    v = only(audit(one_bullet(bounded, text, f"{FAB}.2", entry_id=FAB), bounded), NUM)
    assert f"「18,000{plus}」" in v.detail and "「~18,000」" in v.detail


def test_plus_before_another_number_is_no_bound(plussed: FactBank) -> None:
    text = "Mentored 4 engineers plus 30 services owners on the platform team."
    report = audit(one_bullet(plussed, text, f"{FAB}.5", f"{FAB}.4", entry_id=FAB), plussed)
    assert not any("plus" in v.detail for v in report.violations), report.violations


# ── review round s9 (tenth pass): " plus" is ambiguous ────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "fact", "warned"),
    [
        ("Scaled the ledger write path to 18,000 plus TPS with Kafka consumers.", 1, "18,000 plus"),
        ("Scaled the ledger write path to 18,000 TPS plus.", 1, "18,000 TPS plus"),
        ("Migrated 30 plus services to Kubernetes.", 4, "30 plus"),
    ],
)
def test_a_spaced_plus_over_a_bare_fact_is_a_warning(
    plussed: FactBank, text: str, fact: int, warned: str
) -> None:
    """Policy: " plus" is often "and", so like "over" it only warns over a bare fact."""
    report = audit(one_bullet(plussed, text, f"{FAB}.{fact}", entry_id=FAB), plussed)
    assert report.passed, report.violations
    assert len(report.warnings) == 1, report.warnings
    assert f"「{warned}」可能被读成" in report.warnings[0]


@pytest.mark.parametrize(
    ("text", "fact_id"),
    [
        ("Led a 6-engineer squad and cut pages by 45% plus redesigned the on-call rotation.", N4),
        ("Redesigned the ledger, cutting p99 latency 38% plus moving it to event sourcing.", N1),
        ("Shrank manual reconciliation from 3 days to 4 hours plus removing manual steps.", N5),
        ("Cut infrastructure cost 27% plus migrated 30 services to Kubernetes.", C2),
    ],
)
def test_plus_as_and_after_an_honest_number_passes_with_a_warning(
    bank: FactBank, text: str, fact_id: str
) -> None:
    """Review repros: "45% plus redesigned …" was `number_not_in_source` (exit 4). A spaced
    "plus" only warns (it may be "and"), and the number still matches its fact."""
    entry = fact_id.rsplit(".", 1)[0]
    report = audit(one_bullet(bank, text, fact_id, entry_id=entry), bank)
    assert report.passed, report.violations
    assert any("plus」可能被读成" in w for w in report.warnings), report.warnings


# ── review round s9 (eleventh pass): every "plus" near a number at least warns ────────────────

RK2 = "proj.retrykit.2024.2"


@pytest.mark.parametrize(
    ("text", "warned"),
    [
        (
            "Added property-based tests covering 50,000 plus randomized failure schedules per "
            "run, catching 4 ordering bugs before release.",
            "50,000 plus",
        ),
        (
            "Added property-based tests covering 50,000 randomized failure schedules per run, "
            "catching 4 plus ordering bugs before release.",
            "4 plus",
        ),
    ],
)
def test_plus_before_any_word_warns(bank: FactBank, text: str, warned: str) -> None:
    """Review repros: "covering 50,000 plus randomized …" and "catching 4 plus ordering bugs"
    passed silently; "4 plus ordering bugs" still counts ordering bugs."""
    report = audit(one_bullet(bank, text, RK2, entry_id=RK2.rsplit(".", 1)[0]), bank)
    assert report.passed, report.violations
    assert [w for w in report.warnings if "可能被读成" in w] == [
        w for w in report.warnings if f"「{warned}」可能被读成" in w
    ]
    assert any(f"「{warned}」可能被读成" in w for w in report.warnings), report.warnings


@pytest.mark.parametrize(
    "text",
    [
        "Scaled the ledger write path to 18,000 TPS plus.",
        "Scaled the ledger write path to 18,000 TPS plus",
        "Scaled the ledger write path to 18,000 TPS plus with Kafka consumers.",
    ],
)
def test_plus_after_the_unit_warns(plussed: FactBank, text: str) -> None:
    report = audit(one_bullet(plussed, text, f"{FAB}.1", entry_id=FAB), plussed)
    assert report.passed, report.violations
    assert any("「18,000 TPS plus」可能被读成" in w for w in report.warnings), report.warnings


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        (
            "Scaled the ledger write path to 18,000 - plus TPS with Kafka consumers.",
            "18,000 - plus",
        ),
        ("Scaled the ledger write path to 18,000- plus TPS with Kafka consumers.", "18,000- plus"),
        ("Scaled the ledger write path to 18,000 -plus TPS with Kafka consumers.", "18,000 -plus"),
        ("Scaled the ledger write path to 18,000+TPS with Kafka consumers.", "18,000+"),
        ("Scaled the ledger write path to 18,000\uff0bTPS with Kafka consumers.", "18,000+"),
    ],
)
def test_a_dash_plus_with_spaces_or_a_plus_before_a_word_fails(
    plussed: FactBank, text: str, shown: str
) -> None:
    """A dash on "plus" (spaces or not) and "+" right after the number are ">" and strict. The
    bullet text is NFKC, so the full-width "＋" shows as "+"."""
    v = only(audit(one_bullet(plussed, text, f"{FAB}.1", entry_id=FAB), plussed), NUM)
    assert f"「{shown}」" in v.detail


@pytest.mark.parametrize(
    "text",
    [
        "Scaled the ingest path to 18,000+TPS with Kafka consumers.",
        "Scaled the ingest path to 18,000 - plus TPS with Kafka consumers.",
        "Scaled the ingest path to 18,000 TPS plus.",
    ],
)
def test_every_plus_form_passes_against_a_plus_fact(plussed: FactBank, text: str) -> None:
    report = audit(one_bullet(plussed, text, f"{FAB}.2", entry_id=FAB), plussed)
    assert report.passed, report.violations
    assert not report.warnings


# ── docs accuracy pass (s10): "sub-260 ms" is one violation ──────────────────────────────────


@pytest.mark.parametrize(
    ("text", "fact", "shown"),
    [
        # the fact says "9 minutes": "sub-" is the qualifier violation, nothing else
        ("Cut build time to sub-9 minutes for a 40-engineer organization.", 5, "「sub-9 minutes」"),
        ("Cut build time to SUB-9 minutes for a 40-engineer organization.", 5, "「SUB-9 minutes」"),
        # the fact says "sub-200 ms": the number is the violation, "sub-260" is no name
        ("Delivered sub-260 ms p99 latency for the payments API.", 4, "「260 ms」"),
        ("Delivered sub-260ms p99 latency for the payments API.", 4, "260"),
    ],
)
def test_sub_before_a_number_is_reported_once(
    bounded: FactBank, text: str, fact: int, shown: str
) -> None:
    """Docs pass: 「sub-260 ms」 was reported twice, as the number / qualifier violation and as
    专有名词无出处 「sub-260」. "sub-" before a number is a bound (like "under"), never a name."""
    v = only(audit(one_bullet(bounded, text, f"{FAB}.{fact}", entry_id=FAB), bounded), NUM)
    assert shown in v.detail
    assert "sub-" not in v.detail.lower().replace(shown.lower(), "")
