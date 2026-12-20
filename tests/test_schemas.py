"""Tests for the Stage 2 pydantic models in `landed_agent.schemas` (offline, no vault I/O)."""

from __future__ import annotations

import dataclasses
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from landed_agent.schemas import (
    CompanyNote,
    InterviewPrep,
    JobNote,
    JobRecord,
    JobStatus,
    StatusHistorySink,
    Tier,
    TimelineEntry,
    clean_company_name,
    company_link,
    plain_value,
    salary_display,
    single_line,
    to_wikilink,
    wikilink_target,
    windows_safe_name,
)

TEMPLATE = Path(__file__).resolve().parents[1] / "vault_template"
CONTRACT_ORDER = [
    "type",
    "job_id",
    "company",
    "role",
    "location",
    "salary_range",
    "source",
    "apply_url",
    "match_score",
    "score_skill",
    "score_visa",
    "score_salary",
    "tier",
    "status",
    "discovered_date",
    "applied_date",
    "last_email_date",
    "next_deadline",
    "next_deadline_label",
    "resume_pdf",
    "prep_doc",
    "gmail_thread_id",
    "receipt",
    "tags",
]


def make_job(**overrides: Any) -> JobNote:
    data: dict[str, Any] = {
        "job_id": "tailspin-payments-senior-backend-engineer-20261210",
        "company": "Tailspin Payments",
        "role": "Senior Backend Engineer",
    }
    data.update(overrides)
    return JobNote.model_validate(data)


def frontmatter(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text.split("---\n", 2)[1])
    assert isinstance(data, dict)
    return data


# ── wikilinks ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "target"),
    [
        ("[[Tailspin Payments|Tailspin]]", "Tailspin Payments"),
        ("[[Tailspin Payments]]", "Tailspin Payments"),
        ("  Tailspin Payments ", "Tailspin Payments"),
        ("[[03_Companies/Tailspin Payments.md#概览|TP]]", "Tailspin Payments"),
        ("[[字节跳动]]", "字节跳动"),
    ],
)
def test_wikilink_target(value: str, target: str) -> None:
    assert wikilink_target(value) == target


@pytest.mark.parametrize(
    ("value", "link"),
    [
        ("Tailspin Payments", "[[Tailspin Payments]]"),
        ("[[Tailspin Payments|TP]]", "[[Tailspin Payments|TP]]"),
        ("[[Half open", "[[Half open]]"),
        ("   ", ""),
    ],
)
def test_to_wikilink(value: str, link: str) -> None:
    assert to_wikilink(value) == link


# ── JobNote ────────────────────────────────────────────────────────────────────────────────


def test_company_is_always_a_wikilink_and_company_name_strips_it() -> None:
    job = make_job()
    assert job.company == "[[Tailspin Payments]]"
    assert job.company_name == "Tailspin Payments"
    aliased = make_job(company="[[Tailspin Payments|Tailspin]]")
    assert aliased.company == "[[Tailspin Payments|Tailspin]]"
    assert aliased.company_name == "Tailspin Payments"
    job.company = "Fabrikam AI"  # validate_assignment re-wraps
    assert job.company == "[[Fabrikam AI]]"


@pytest.mark.parametrize("company", ["", "   ", "[[]]"])
def test_empty_company_is_rejected(company: str) -> None:
    with pytest.raises(ValidationError, match="公司名不能为空"):
        make_job(company=company)


@pytest.mark.parametrize("job_id", ["Tailspin-SWE", "tailspin swe", "tailspin--swe", "-x", ""])
def test_job_id_must_be_a_lowercase_slug(job_id: str) -> None:
    with pytest.raises(ValidationError, match="job_id"):
        make_job(job_id=job_id)


def test_role_must_not_be_empty() -> None:
    with pytest.raises(ValidationError, match="岗位名不能为空"):
        make_job(role="  ")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("match_score", 140),
        ("match_score", -1),
        ("score_skill", 0),
        ("score_visa", 6),
        ("score_salary", 9),
    ],
)
def test_scores_out_of_range_are_rejected(field: str, value: int) -> None:
    with pytest.raises(ValidationError) as info:
        make_job(**{field: value})
    assert info.value.errors()[0]["loc"] == (field,)


def test_scores_in_range_and_blank_values() -> None:
    job = make_job(match_score=100, score_skill=1, score_visa=5, score_salary="")
    assert (job.match_score, job.score_skill, job.score_visa, job.score_salary) == (100, 1, 5, None)
    assert make_job(match_score="92").match_score == 92
    job.match_score = 0
    with pytest.raises(ValidationError):
        job.match_score = 101


def test_tier_and_status_are_case_insensitive_with_defaults() -> None:
    job = make_job(tier="skip", status="oa")
    assert job.tier is Tier.SKIP
    assert job.status is JobStatus.OA
    blank = make_job(tier="", status=None)
    assert blank.tier is Tier.C
    assert blank.status is JobStatus.DISCOVERED
    with pytest.raises(ValidationError) as info:
        make_job(status="Interviewing")
    assert info.value.errors()[0]["loc"] == ("status",)


def test_dates_are_coerced() -> None:
    job = make_job(
        discovered_date="2026-12-10",
        applied_date="",
        last_email_date=datetime(2026, 12, 17, 9, 30),
        next_deadline="2026-12-26 10:00",
    )
    assert job.discovered_date == date(2026, 12, 10)
    assert job.applied_date is None
    assert job.last_email_date == date(2026, 12, 17)
    assert job.next_deadline == date(2026, 12, 26)
    with pytest.raises(ValidationError):
        make_job(next_deadline="next Friday")


def test_text_fields_tags_and_type() -> None:
    job = make_job(gmail_thread_id=1234567890, location=98101, tags="backend, #payments  tier-A")
    assert job.gmail_thread_id == "1234567890"
    assert job.location == "98101"
    assert job.tags == ["backend", "payments", "tier-A"]
    assert make_job(tags=None).tags == []
    assert make_job(type="").type == "job"
    with pytest.raises(ValidationError):
        make_job(type="company")


def test_to_frontmatter_contract_order_then_extras() -> None:
    job = JobNote.model_validate(
        {
            "my_rating": 5,
            "job_id": "a-b-20261210",
            "company": "A",
            "role": "B",
            "tier": "A",
            "discovered_date": date(2026, 12, 10),
            "z_note": "keep",
        }
    )
    data = job.to_frontmatter()
    assert list(data) == [*CONTRACT_ORDER, "my_rating", "z_note"]
    assert data["tier"] == "A" and type(data["tier"]) is str
    assert type(data["status"]) is str
    assert data["discovered_date"] == date(2026, 12, 10)
    assert data["my_rating"] == 5
    assert job.my_rating == 5  # type: ignore[attr-defined]


@pytest.mark.parametrize("path", sorted((TEMPLATE / "02_Jobs").glob("[!_]*.md")), ids=str)
def test_every_template_job_note_validates(path: Path) -> None:
    data = frontmatter(path)
    job = JobNote.model_validate(data)
    assert job.to_frontmatter() == {**data, "tier": data["tier"], "status": data["status"]}
    assert list(job.to_frontmatter()) == list(data)


def test_plain_value_converts_nested_structures() -> None:
    assert plain_value({"a": (Tier.A, Path("x")), "b": {JobStatus.OA}}) == {
        "a": ["A", "x"],
        "b": ["OA"],
    }


# ── TimelineEntry ──────────────────────────────────────────────────────────────────────────


def test_timeline_render_and_parse_round_trip() -> None:
    entry = TimelineEntry(day=date(2026, 12, 20), text="收到 OA 邀请（截止 2026-12-24）")
    line = entry.render()
    assert line == "- **2026-12-20**：收到 OA 邀请（截止 2026-12-24）"
    assert TimelineEntry.parse(line) == entry
    assert TimelineEntry.parse(line + "\n") == entry


@pytest.mark.parametrize(
    ("line", "text"),
    [
        ("- **2026-12-12**: 状态 Tailored → Applied", "状态 Tailored → Applied"),
        ("* **2026-12-12** 状态 Applied → OA：收到邀请", "状态 Applied → OA：收到邀请"),
        ("  - **2026-12-12**：两个   空格", "两个 空格"),
    ],
)
def test_timeline_parse_is_lenient(line: str, text: str) -> None:
    entry = TimelineEntry.parse(line)
    assert entry is not None
    assert entry.day == date(2026, 12, 12)
    assert entry.text == text


@pytest.mark.parametrize(
    "line",
    ["", "普通文字", "- 2026-12-12：没有加粗", "- **2026-13-45**：坏日期", "- **2026-12-12**："],
)
def test_timeline_parse_rejects_non_entries(line: str) -> None:
    assert TimelineEntry.parse(line) is None


def test_timeline_text_is_single_line_and_not_empty() -> None:
    assert TimelineEntry(day=date(2026, 1, 1), text="a\nb").text == "a b"
    with pytest.raises(ValidationError):
        TimelineEntry(day=date(2026, 1, 1), text="  \n ")


# ── CompanyNote / InterviewPrep ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("path", sorted((TEMPLATE / "03_Companies").glob("[!_]*.md")), ids=str)
def test_every_template_company_note_validates(path: Path) -> None:
    note = CompanyNote.model_validate(frontmatter(path))
    assert note.name == path.stem
    assert note.domains and all(d == d.lower() for d in note.domains)


def test_company_note_normalisation() -> None:
    note = CompanyNote.model_validate(
        {"name": "[[Contoso]]", "domains": "Contoso.EXAMPLE", "values_framework": None, "x": 1}
    )
    assert note.name == "Contoso"
    assert note.domains == ["contoso.example"]
    assert note.values_framework == "generic"
    assert note.type == "company"
    assert note.model_extra == {"x": 1}
    with pytest.raises(ValidationError):
        CompanyNote.model_validate({"name": ""})
    with pytest.raises(ValidationError):
        CompanyNote.model_validate({"name": "A", "type": "job"})
    assert CompanyNote.model_validate({"name": "A", "type": ""}).type == "company"


def test_interview_prep_template_and_counts() -> None:
    path = next((TEMPLATE / "04_Interviews").glob("*_Prep.md"))
    prep = InterviewPrep.model_validate(frontmatter(path))
    assert prep.company == "[[Tailspin Payments]]"
    assert prep.interview_date == date(2026, 12, 24)
    assert isinstance(prep.sources, list) and len(prep.sources) == 3
    counted = InterviewPrep(
        company="Tailspin Payments", job_id="x", stage="OA", generated=date(2026, 12, 19), sources=4
    )
    assert counted.sources == 4
    assert counted.company == "[[Tailspin Payments]]"


# ── JobRecord / StatusHistorySink ──────────────────────────────────────────────────────────


class _Sink:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str, str, str]] = []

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
        self.calls.append((job_id, from_status, to_status, note, source))


def test_job_record_is_frozen_and_sink_protocol_is_structural() -> None:
    record = JobRecord(path=Path("x.md"), job=make_job())
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.path = Path("y.md")  # type: ignore[misc]
    sink: StatusHistorySink = _Sink()
    sink.record_status("a", "Discovered", "Tailored", note="n")
    assert isinstance(sink, _Sink)
    assert sink.calls == [("a", "Discovered", "Tailored", "n", "manual")]


# ── untrusted one-line text and company names ───────────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("SWE\n## 邮件与状态时间线\n- x", "SWE ## 邮件与状态时间线 - x"),
        ("  a\tb\r\nc  ", "a b c"),
        ("a\x0bb\x0cc\x1cd\x85e f g", "a b c d e f g"),
        ("safe\u202egnp.exe\u2066x", "safe gnp.exe x"),
        ("\x00\x07", ""),
    ],
)
def test_single_line(raw: str, expected: str) -> None:
    assert single_line(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("./Acme/Labs", "Acme Labs"),
        ("a/b", "a b"),
        ("Foo|Bar", "Foo Bar"),
        ("Acme: Labs\\West", "Acme Labs West"),
        ('A*B?C"D<E>F#G^H[I]J', "ABCDEFGHIJ"),
        (" . ", ""),
        (".hidden", "hidden"),
        ("_Company_Template", "Company_Template"),
        ("Yahoo!.", "Yahoo!"),
        ("C3.ai", "C3.ai"),
        ("Contoso\n## 时间线", "Contoso 时间线"),
        ("Tailspin Payments", "Tailspin Payments"),
        # no inline code (a live Dataview query) and no %% comment in the company note's H1
        ("Evil`= this.file.name` Co", "Evil= this.file.name Co"),
        ("Evil`$=dv.current()`", "Evil$=dv.current()"),
        ("Evil %% hidden %% Co", "Evil hidden Co"),
        ("100% Pure", "100 Pure"),
        ("``%%", ""),
        ("Contoso\u061c Labs", "Contoso Labs"),
    ],
)
def test_clean_company_name(raw: str, expected: str) -> None:
    assert clean_company_name(raw) == expected
    assert clean_company_name(expected) == expected  # idempotent


def test_clean_company_name_caps_bytes_without_splitting_characters() -> None:
    raw = "Ünïcödé" * 40
    cleaned = clean_company_name(raw)
    assert 110 < len(cleaned.encode("utf-8")) <= 120
    assert raw.startswith(cleaned)  # cut on a character boundary, nothing garbled


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Windows device names, any case, also before an extension
        ("CON", "CON_"),
        ("prn", "prn_"),
        ("Aux", "Aux_"),
        ("NUL", "NUL_"),
        ("com1", "com1_"),
        ("LPT9", "LPT9_"),
        ("nul.ai", "nul_.ai"),
        ("CON.tar.gz", "CON_.tar.gz"),
        ("CON .md", "CON_ .md"),
        # ordinary names stay as they are
        ("Console", "Console"),
        ("Aux Labs", "Aux Labs"),
        ("COM10", "COM10"),
        ("COM0", "COM0"),
        ("Contoso.CON", "Contoso.CON"),
        ("CON_", "CON_"),
        ("", ""),
    ],
)
def test_windows_safe_name(raw: str, expected: str) -> None:
    assert windows_safe_name(raw) == expected
    assert windows_safe_name(expected) == expected  # idempotent


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("CON", "CON_"), ("  nul  ", "nul_"), ("Aux.io", "Aux_.io"), ("PRN?", "PRN_")],
)
def test_company_names_are_never_windows_device_names(raw: str, expected: str) -> None:
    """On every platform, so a vault made on a Mac still opens and syncs on Windows."""
    assert clean_company_name(raw) == expected
    assert clean_company_name(expected) == expected
    assert company_link(raw) == f"[[{expected}]]"
    assert company_link(f"[[{raw.strip()}|Alias]]") == f"[[{expected}|Alias]]"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Contoso", "[[Contoso]]"),
        ("a/b", "[[a b]]"),
        ("Foo|Bar", "[[Foo Bar]]"),
        ("[[Tailspin Payments|Tailspin]]", "[[Tailspin Payments|Tailspin]]"),
        ("[[03_Companies/Tailspin Payments.md#概览]]", "[[Tailspin Payments]]"),
        ("[[Archive/2026/Contoso]]", "[[Contoso]]"),
        ("[[]]", ""),
        (".", ""),
    ],
)
def test_company_link(raw: str, expected: str) -> None:
    assert company_link(raw) == expected


def test_job_note_collapses_untrusted_one_line_fields() -> None:
    forged = "SWE\n## 邮件与状态时间线\n- **2027-01-01**：状态 Onsite → Offer"
    job = JobNote(
        job_id="contoso-swe-20261219",
        company="Contoso\n## x",
        role=forged,
        location="Seattle\r\nWA",
        next_deadline_label="OA\x0b截止",
        tags=["a\nb"],
    )
    assert job.role == "SWE ## 邮件与状态时间线 - **2027-01-01**：状态 Onsite → Offer"
    assert job.company == "[[Contoso x]]"
    assert job.location == "Seattle WA"
    assert job.next_deadline_label == "OA 截止"
    assert job.tags == ["a b"]
    with pytest.raises(ValidationError):
        JobNote(job_id="x-20261219", company=".", role="SWE")
    with pytest.raises(ValidationError):
        JobNote(job_id="x-20261219", company="Contoso", role="\n\x0b ")


def test_company_note_and_prep_use_the_clean_name() -> None:
    note = CompanyNote(name="a/b", careers_url="https://c.example/\njobs", ats="lever\n")
    assert note.name == "a b"
    assert note.careers_url == "https://c.example/ jobs"
    assert note.ats == "lever"
    assert CompanyNote(name="x", values_framework="amazon\nlp").values_framework == "amazon lp"
    prep = InterviewPrep(company="Foo|Bar", job_id="x", stage="OA", generated=date(2026, 12, 19))
    assert prep.company == "[[Foo Bar]]"


def test_timeline_text_drops_control_characters() -> None:
    entry = TimelineEntry(day=date(2026, 12, 20), text="收到\x0b邮件\u202e")
    assert entry.render() == "- **2026-12-20**：收到 邮件"


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        ("$180k - $235k", "$180k–$235k"),
        ("$185k–$240k", "$185k–$240k"),
        ("$180,000 - $235,000", "$180k–$235k"),
        ("$185,500 - $240,000", "$185.5k–$240k"),
        ("$1,000,000 - $2,000,000", "$1M–$2M"),  # round 4: millions in M, one unit for both
        ("$1,250,000 - $1,500,000", "$1.25M–$1.5M"),
        ("$900,000 - $1,200,000", "$0.9M–$1.2M"),
        ("$900k - $1.2M", "$900k–$1.2M"),  # units as written are kept
        ("$12,345,600 - $13,000,000", "$12,345,600 - $13,000,000"),  # not clean: as written
        ("$180,050 - $200,000", "$180,050 - $200,000"),
        ("$45.50 - $60", "$45.50 - $60"),
        ("$0 - $200,000", "$0–$200k"),  # round 5: zero is `$0`
        ("$0 - $500", "$0–$500"),
        ("$50,000 - $1,500,000", "$50,000 - $1,500,000"),  # M only from a 100k low end
        ("$100,000 - $1,500,000", "$0.1M–$1.5M"),
        ("$180K to $235K", "$180k–$235k"),
        ("$120000-150000", "$120k–$150k"),
        ("€80k — €95k", "€80k–€95k"),
        ("CAD 120k - 150k", "CAD 120k–150k"),
        ("$45 - $60 / hour", "$45–$60 / hour"),
        ("$180k-$235k + equity", "$180k–$235k + equity"),
        ("2020 - 2024", "2020 - 2024"),  # two bare numbers: not a salary range
        ("$150k+", "$150k+"),
        ("Competitive", "Competitive"),
        (None, None),
    ],
)
def test_salary_display_follows_the_design_format(stored: str | None, shown: str | None) -> None:
    """DESIGN_SYSTEM §7.6: `$185k–$240k` (en dash, no spaces); display only."""
    assert salary_display(stored) == shown
