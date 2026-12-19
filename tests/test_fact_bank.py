"""Fact Bank parser and normalisers (INTERFACES §2.3 / §4)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from landed_agent.errors import SchemaValidationError, VaultError
from landed_agent.fact_bank import (
    FactBank,
    extract_dates,
    extract_numbers,
    extract_proper_nouns,
    load_master_resume,
    normalize_text,
    parse_master_resume,
    save_fact_bank,
    split_skill_fact,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = REPO_ROOT / "vault_template" / "01_Profile_Base" / "Master_Resume.example.md"

FRONT = """---
type: master_resume
name: "Test Person"
email: "test.person@example.com"
---
"""


def _doc(body: str, front: str = FRONT) -> str:
    return front + body


def _error(text: str) -> SchemaValidationError:
    with pytest.raises(SchemaValidationError) as info:
        parse_master_resume(text)
    return info.value


@pytest.fixture(scope="module")
def bank() -> FactBank:
    return load_master_resume(EXAMPLE)


# ── the example Master_Resume ───────────────────────────────────────────────────────────────


def test_example_counts_and_no_warnings(bank: FactBank) -> None:
    assert len(bank.entries) == 6
    assert len(bank.facts) == 25
    assert bank.warnings == []  # the %% … %% rules block is ignored entirely
    kinds = [f.kind for f in bank.facts.values()]
    assert kinds.count("summary") == 2
    assert kinds.count("bullet") == 18
    assert kinds.count("skill") == 4
    assert kinds.count("certification") == 1


def test_example_contact(bank: FactBank) -> None:
    c = bank.contact
    assert c.name == "Avery Lin"
    assert c.headline == "Backend Engineer · Payments & Distributed Systems"
    assert c.email == "avery.lin@example.com"
    assert c.phone == "+1 (555) 010-0142"
    assert c.location == "Seattle, WA"
    assert [link.label for link in c.links] == ["LinkedIn", "GitHub"]
    assert c.work_authorization == "H-1B holder, requires transfer sponsorship"


def test_example_source_hash_and_path(bank: FactBank) -> None:
    raw = EXAMPLE.read_text(encoding="utf-8")
    assert bank.source_sha256 == hashlib.sha256(raw.encode("utf-8")).hexdigest()
    assert bank.source_path == str(EXAMPLE)


def test_example_entries(bank: FactBank) -> None:
    nw = bank.entries["exp.northwind.2023"]
    assert (nw.section, nw.title, nw.org) == (
        "Experience",
        "Senior Software Engineer",
        "Northwind Payments",
    )
    assert (nw.location, nw.start, nw.end) == ("Seattle, WA", "2023-03", "Present")
    assert nw.tags == ["payments", "distributed-systems", "go", "kafka", "postgresql"]
    assert nw.bullet_ids == [f"exp.northwind.2023.{i}" for i in range(1, 7)]
    edu = bank.entries["edu.lakeside.2019"]
    assert (edu.section, edu.org, edu.start, edu.end, edu.tags) == (
        "Education",
        "Lakeside Institute of Technology",
        "2017-09",
        "2019-06",
        [],
    )
    assert bank.entries["proj.retrykit.2024"].section == "Projects"


def test_example_fact_tokens(bank: FactBank) -> None:
    f1 = bank.facts["exp.northwind.2023.1"]
    assert (f1.kind, f1.section, f1.entry_id) == ("bullet", "Experience", "exp.northwind.2023")
    assert f1.numbers == ["38%", "420ms", "260ms"]
    assert {"Go", "PostgreSQL", "Kafka"} <= set(f1.proper_nouns)
    f3 = bank.facts["exp.northwind.2023.3"]
    assert f3.numbers == ["4200", "18000", "0"]
    assert f3.dates == ["2025"]
    assert {"TPS", "Black Friday", "Kafka"} <= set(f3.proper_nouns)
    assert bank.facts["exp.contoso.2020.2"].numbers == ["30", "27%", "$310000"]
    assert bank.facts["exp.northwind.2023.5"].numbers == ["$2.1B", "3d", "4h"]
    skills = bank.facts["skills.languages"]
    assert (skills.kind, skills.entry_id) == ("skill", None)
    assert skills.proper_nouns == ["Go", "Java", "Python", "SQL", "TypeScript"]
    cert = bank.facts["cert.lakeside.2022"]
    assert cert.dates == ["2022"]
    assert "Lakeside Institute Extension" in cert.proper_nouns


# ── comments, warnings, lenient bits ────────────────────────────────────────────────────────


def test_comments_are_ignored_and_line_numbers_kept() -> None:
    text = _doc(
        "%% a note\n"
        "- [bogus.1] inside a comment\n"
        "%%\n"
        "<!-- html\n"
        "comment -->\n"
        "## Summary\n"
        "- [summary.1] Engineer with 5 years %% inline %% of Go.\n"
        "## Sumary\n"
    )
    err = _error(text)
    # the unknown section is on line 13 (frontmatter = 5 lines, comments keep their lines)
    assert "第 13 行" in err.why
    clean = parse_master_resume(text.replace("## Sumary\n", ""))
    assert list(clean.facts) == ["summary.1"]
    assert clean.facts["summary.1"].text == "Engineer with 5 years  of Go."
    assert clean.warnings == []


def test_lines_without_ids_become_warnings() -> None:
    bank = parse_master_resume(
        _doc(
            "# Test Person\n"
            "Some free text.\n"
            "---\n"
            "## Summary\n"
            "- no id here\n"
            "- [ ] a task\n"
            "> a quote\n"
            "#### deeper heading\n"
            "## Experience\n"
            "### [exp.acme.2020] Engineer | Acme Corp\n"
            "- [exp.acme.2020.1] Built things for 3 teams.\n"
            "> Remote | 2020 – 2021\n"
            "> second quote\n"
        )
    )
    joined = "\n".join(bank.warnings)
    assert "第 6 行" in joined  # "# Test Person"
    assert "第 7 行" in joined
    assert "第 10 行" in joined and "任务清单" in joined
    assert "第 12 行" in joined and "引用行" in joined
    assert "第 13 行" in joined
    assert "第 18 行" in joined
    assert len(bank.warnings) == 7
    entry = bank.entries["exp.acme.2020"]
    assert (entry.location, entry.start, entry.end) == ("Remote", "2020", "2021")


def test_entry_without_meta_warns_and_type_mismatch_warns() -> None:
    front = FRONT.replace("type: master_resume", "type: job")
    bank = parse_master_resume(
        _doc(
            "## Projects\n### [proj.x.2020] Tool | Personal project\n- [proj.x.2020.1] Wrote it.\n",
            front,
        )
    )
    assert any("type" in w for w in bank.warnings)
    assert any("proj.x.2020" in w and "元信息" in w for w in bank.warnings)
    entry = bank.entries["proj.x.2020"]
    assert (entry.location, entry.start, entry.end) == (None, None, None)


@pytest.mark.parametrize(
    ("meta", "expected"),
    [
        ("> Seattle, WA | 2020-07 - 2023-02", ("Seattle, WA", "2020-07", "2023-02")),
        ("> Seattle, WA | 2020-07—2023-02", ("Seattle, WA", "2020-07", "2023-02")),
        ("> Seattle, WA | 2019 – present", ("Seattle, WA", "2019", "Present")),
        ("> 2019-06", (None, None, "2019-06")),
        ("> Remote", ("Remote", None, None)),
        ("> | 2018 – 2019 | tags: a, b", (None, "2018", "2019")),
    ],
)
def test_meta_line_variants(meta: str, expected: tuple[str | None, ...]) -> None:
    bank = parse_master_resume(_doc(f"## Education\n### [edu.x.2019] B.S. | X U\n{meta}\n"))
    e = bank.entries["edu.x.2019"]
    assert (e.location, e.start, e.end) == expected


def test_contact_optional_fields_and_scalars() -> None:
    front = '---\nname: "Test Person"\nphone: 5550100\nheadline: ""\n---\n'
    bank = parse_master_resume(_doc("## Summary\n- [summary.1] Engineer.\n", front))
    assert bank.contact.phone == "5550100"
    assert bank.contact.headline is None
    assert bank.contact.links == []


def test_split_skill_fact() -> None:
    label, items = split_skill_fact(
        "Practices: Event sourcing, observability (Prometheus, OpenTelemetry), on-call"
    )
    assert label == "Practices"
    assert items == [
        "Event sourcing",
        "observability (Prometheus, OpenTelemetry)",
        "observability",
        "Prometheus",
        "OpenTelemetry",
        "on-call",
    ]
    assert split_skill_fact("Go, Java") == (None, ["Go", "Java"])


# ── malformed input → SchemaValidationError with the line number ────────────────────────────

ENTRY = "## Experience\n### [exp.acme.2020] Engineer | Acme Corp\n> Remote | 2020-01 – 2021-02\n"


@pytest.mark.parametrize(
    ("body", "line", "needle"),
    [
        (ENTRY + "- [exp.acme.2020.1] One.\n- [exp.acme.2020.1] Two.\n", 10, "重复"),
        (ENTRY + "- [exp.other.2020.1] Misplaced.\n", 9, "不属于条目"),
        (
            "## Experience\n### [exp.acme.2020] Engineer | Acme\n> Remote | 2023-13 – Present\n",
            8,
            "不存在",
        ),
        (
            "## Experience\n### [exp.acme.2020] Engineer | Acme\n> Remote | March 2023 – Present\n",
            8,
            "无法识别",
        ),
        ("## Experience\n### [exp.a.2020] E | A\n> Remote | 2022-01 – 2021-01\n", 8, "早于"),
        ("## Experience\n### [exp.a.2020] E | A\n> Remote | Present – 2021-01\n", 8, "Present"),
        ("## Experience\n### [exp.a.2020] E | A\n> X | 2020 – 2021 | Y | Z\n", 8, "元信息行"),
        ("## Work History\n- [w.1] Something.\n", 6, "章节"),
        ("## Experience\n### Engineer | Acme Corp\n", 7, "缺少 ID"),
        ("## Experience\n### [exp.a.2020] Engineer at Acme\n", 7, "职位 | 组织"),
        ("## Skills\n### [skills.x] Languages | Go\n", 7, "不能有 ### 条目"),
        ("## Experience\n- [exp.a.2020.1] Orphan bullet.\n", 7, "条目标题"),
        ("- [summary.1] Before any section.\n", 6, "章节下面"),
        ("### [exp.a.2020] Engineer | Acme\n", 6, "章节下面"),
        ("## Summary\n- [Summary.One] Upper case.\n", 7, "格式不对"),
        ("## Summary\n- [summary.1]   \n", 7, "内容是空的"),
        ("## Summary\n%% never closed\n- [summary.1] x\n", 7, "注释没有闭合"),
    ],
)
def test_malformed_body(body: str, line: int, needle: str) -> None:
    err = _error(_doc(body))
    assert err.code == "schema_invalid"
    assert err.exit_code == 4
    assert f"第 {line} 行" in err.why
    assert needle in err.why
    assert any(e["line"] == line for e in err.details["errors"])
    assert "landed resume facts" in err.fix


@pytest.mark.parametrize(
    ("text", "line", "needle"),
    [
        ("## Summary\n- [summary.1] x\n", 1, "frontmatter"),
        ("---\nname: X\n## Summary\n", 1, "闭合"),
        ('---\nname: "X\nemail: [\n---\n', 3, "YAML"),
        ("---\n- a\n- b\n---\n", 1, "字典"),
        ("---\nemail: a@example.com\n---\n", 1, "name"),
        ('---\nname: X\nlinks: "https://example.com"\n---\n', 3, "links"),
        ('---\nname: X\nlinks:\n  - "https://example.com"\n---\n', 3, "label"),
        ("---\nname: X\nemail: [a, b]\n---\n", 3, "email"),
    ],
)
def test_malformed_frontmatter(text: str, line: int, needle: str) -> None:
    err = _error(text)
    assert f"第 {line} 行" in err.why
    assert needle in err.why


def test_multiple_errors_are_reported_together() -> None:
    err = _error(_doc("## Bogus\n## Summary\n- [summary.1] a\n- [summary.1] b\n"))
    assert "2 处" in err.what
    assert [e["line"] for e in err.details["errors"]] == [6, 9]


def test_empty_frontmatter_reports_missing_name() -> None:
    err = _error("---\n---\n## Summary\n")
    assert "name" in err.why


# ── load / save ─────────────────────────────────────────────────────────────────────────────


def test_load_missing_file(tmp_path: Path) -> None:
    with pytest.raises(VaultError) as info:
        load_master_resume(tmp_path / "Master_Resume.md")
    assert "Master_Resume.example.md" in info.value.fix


def test_load_not_utf8(tmp_path: Path) -> None:
    path = tmp_path / "Master_Resume.md"
    path.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(SchemaValidationError):
        load_master_resume(path)


def test_load_unreadable(tmp_path: Path) -> None:
    with pytest.raises(VaultError):
        load_master_resume(tmp_path)  # a directory


def test_save_round_trip(bank: FactBank, tmp_path: Path) -> None:
    out = tmp_path / ".landed" / "facts.json"
    save_fact_bank(bank, out)
    assert FactBank.model_validate_json(out.read_text(encoding="utf-8")) == bank
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["facts"]["exp.northwind.2023.1"]["numbers"] == ["38%", "420ms", "260ms"]
    assert "→" in out.read_text(encoding="utf-8")  # non-ASCII kept literal
    assert [p.name for p in out.parent.iterdir()] == ["facts.json"]


def test_save_failure_cleans_up(
    bank: FactBank, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_fsync(fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", broken_fsync)
    out_dir = tmp_path / "out"
    with pytest.raises(VaultError) as info:
        save_fact_bank(bank, out_dir / "facts.json")
    assert "No space left" in info.value.why
    assert list(out_dir.iterdir()) == []


def test_save_into_a_file_path_fails(bank: FactBank, tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(VaultError):
        save_fact_bank(bank, blocker / "facts.json")


# ── normalisers ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("variants", "expected"),
    [
        (["38%", "38 %", "38 percent", "38 per cent", "38 pct"], "38%"),
        (["420 ms", "420ms", "420-ms", "420 milliseconds"], "420ms"),
        (["$2.1B", "$2.1 billion", "$2.1bn", "$2,100,000,000"], "$2.1B"),
        (["18,000", "18000", "18k", "18K", "18 thousand", "eighteen thousand"], "18000"),
        (["3x", "3×", "3X", "three-fold", "threefold", "tripled"], "3x"),
        (["1.2B", "1.2 billion", "1,200,000,000"], "1.2B"),
        (["$310k", "$310,000"], "$310000"),
        (["$1.2M", "$1.2 million", "$1,200,000"], "$1.2M"),
        (["6 years", "six years", "6-year", "6 yrs", "6+ years"], "6yr"),
        (["25 min", "25 minutes", "25-minute", "twenty-five minutes", "25m"], "25min"),
        (["4 hours", "4 h", "4hrs", "four hours"], "4h"),
        (["3 days", "three days"], "3d"),
        (["200+", "200", "two hundred"], "200"),
        (["5 GB", "5GB", "5gb"], "5gb"),
        (["4.0", "4"], "4"),
        (["zero", "0"], "0"),
        (["a dozen", "12"], "12"),
        (["twice", "doubled", "2x"], "2x"),
        (["halved", "50%"], "50%"),
        (["one hour", "1 hour"], "1h"),
    ],
)
def test_number_normalisation(variants: list[str], expected: str) -> None:
    for variant in variants:
        assert extract_numbers(f"cut it by {variant} overall") == [expected], variant


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("cut p99 latency 38% (420 ms → 260 ms)", ["38%", "420ms", "260ms"]),
        ("from 28 to 9 minutes", ["28min", "9min"]),
        ("10–20% faster", ["10%", "20%"]),
        ("GPA 3.9/4.0", ["3.9", "4"]),
        ("Black Friday 2025", []),
        ("p99 on EC2 for H-1B and F-1 via IPv6 and S3", []),
        ("one of the teams", []),
        ("2,025 users", ["2025"]),
        ("in the 2023-03 release", []),
        ("the 4,200 to 18,000 TPS path", ["4200", "18000"]),
    ],
)
def test_extract_numbers(text: str, expected: list[str]) -> None:
    assert extract_numbers(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ahead of Black Friday 2025 using Kafka", ["2025"]),
        ("since 2023-03", ["2023-03"]),
        ("on 2023-03-15", ["2023-03-15"]),
        ("in March 2023 and Sept. 2024", ["2023-03", "2024-09"]),
        ("in Mar 2023", ["2023-03"]),
        ("by 03/2022", ["2022-03"]),
        ("2019–2021", ["2019", "2021"]),
        ("$2025 budget and 2025 TPS", ["2025"]),
        ("may 2023 lower-case month is not parsed", ["2023"]),
        ("no dates here, 18,000 TPS", []),
    ],
)
def test_extract_dates(text: str, expected: list[str]) -> None:
    assert extract_dates(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Led the redesign on Go, PostgreSQL and Kafka, cutting p99 latency 38%.",
            ["Go", "PostgreSQL", "Kafka", "p99"],
        ),
        ("Scaled to 18,000 TPS ahead of Black Friday 2025.", ["TPS", "Black Friday"]),
        ("Shipped services on AWS with CI and SQL.", ["AWS", "CI", "SQL"]),
        ("Wrote C++, C#, Node.js and .NET code.", ["C++", "C#", "Node.js", ".NET"]),
        ("Studied at Lakeside Institute of Technology.", ["Lakeside Institute of Technology"]),
        ("Kafka consumers were partitioned.", []),  # plain sentence-initial word
        ("Northwind Payments adopted it.", ["Northwind Payments"]),
        ("Designed payment APIs for the API team.", []),
        ("Built a Redis-backed limiter on GitHub.", ["Redis", "GitHub"]),
        ("Holds an H-1B visa; uses gRPC and iOS.", ["H-1B", "gRPC", "iOS"]),
        ("Uses 2FA, CI/CD and Go/Java.", ["2FA", "CI/CD", "Go", "Java"]),
        ("Shipped in March 2023 at Contoso Cloud.", ["Contoso Cloud"]),
        ("Dean's List for 6 of 8 semesters.", ["Dean's List"]),
    ],
)
def test_extract_proper_nouns(text: str, expected: list[str]) -> None:
    assert extract_proper_nouns(text) == expected


# ── adversarial review regressions: quantities, text hygiene, Markdown edge cases ───────────


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("led a hundred engineers", ["100"]),
        ("serving a million merchants", ["1M"]),
        ("used by thousands of merchants", ["~1000"]),
        ("tens of thousands of users", ["~10000"]),
        ("several hundred services", ["~100"]),
        ("cut latency in half", ["50%"]),
        ("cut latency by half", ["50%"]),
        ("an order of magnitude faster", ["10x"]),
        ("ranked first in the hackathon", ["#1"]),
        ("won 1st place", ["#1"]),
        ("took third prize", ["#3"]),
        ("the #1 seller", ["#1"]),
        ("the first RFC", []),
    ],
)
def test_vague_and_spelled_out_quantities_are_numbers(text: str, expected: list[str]) -> None:
    assert extract_numbers(text) == expected


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("４５%", "45%"),
        ("𝟒𝟓%", "45%"),
        ("10⁴ merchants", "104 merchants"),
        ("by ½", "by 1/2"),
        ("a ⑧-engineer squad", "a 8-engineer squad"),
        ("420 μs", "420 μs"),
        ("café Ελληνικά 使用Go开发", "café Ελληνικά 使用Go开发"),
        ("tab\tand\nnewline", "tab\tand\nnewline"),
    ],
)
def test_normalize_text_maps_lookalikes(raw: str, clean: str) -> None:
    assert normalize_text(raw) == clean


@pytest.mark.parametrize(
    "raw",
    [
        "4\u200b5 engineers",  # zero-width space
        "3\u00ad9%",  # soft hyphen
        "\u202e38\u202c%",  # right-to-left override
        "G\u043e\u043egle",  # Cyrillic o
        "kubern\u0435tes",  # Cyrillic e
        "3\ufe0f8%",  # variation selector
        "bell\x07",  # control character
        "x\ue000",  # private use
    ],
)
def test_normalize_text_rejects_invisible_and_homoglyph_text(raw: str) -> None:
    with pytest.raises(ValueError, match=r"U\+|混用"):
        normalize_text(raw)


def test_master_text_is_normalised_like_the_draft() -> None:
    bank = parse_master_resume(_doc(ENTRY + "- [exp.acme.2020.1] Cut latency ４５%\n"))
    fact = bank.facts["exp.acme.2020.1"]
    assert (fact.text, fact.numbers) == ("Cut latency 45%", ["45%"])


def test_invisible_character_in_the_master_is_an_error() -> None:
    err = _error(_doc(ENTRY + "- [exp.acme.2020.1] Cut latency \u202e38\u202c%\n"))
    assert "第 9 行" in err.why and "U+202E" in err.why


def test_homoglyph_in_the_frontmatter_is_an_error() -> None:
    err = _error(_doc("## Summary\n- [summary.1] Hi\n", FRONT.replace("Person", "P\u0435rson")))
    assert "第 3 行" in err.why and "CYRILLIC" in err.why


def test_bom_and_crlf_are_accepted(tmp_path: Path) -> None:
    text = _doc(ENTRY + "- [exp.acme.2020.1] Led 6 engineers\n")
    assert list(parse_master_resume("\ufeff" + text).facts) == ["exp.acme.2020.1"]
    crlf = parse_master_resume(text.replace("\n", "\r\n"))
    assert crlf.facts["exp.acme.2020.1"].text == "Led 6 engineers"
    path = tmp_path / "Master_Resume.md"
    path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    assert list(load_master_resume(path).facts) == ["exp.acme.2020.1"]


def test_code_fences_are_not_facts() -> None:
    bank = parse_master_resume(
        _doc(ENTRY + "```md\n- [exp.acme.2020.9] fake in code\n```\n- [exp.acme.2020.1] real\n")
    )
    assert list(bank.facts) == ["exp.acme.2020.1"]
    assert bank.warnings == ["第 9 行：代码块里的内容不算事实，已忽略。"]


def test_unclosed_code_fence_is_an_error() -> None:
    err = _error(_doc(ENTRY + "~~~\n- [exp.acme.2020.1] hidden\n"))
    assert "第 9 行" in err.why and "代码块" in err.why


def test_wrapped_fact_lines_are_joined() -> None:
    bank = parse_master_resume(
        _doc(
            ENTRY + "- [exp.acme.2020.1] Led 6 engineers and\n"
            "  cut cost 40%\n"
            "lazy tail\n"
            "  - nested item\n"
            "- [exp.acme.2020.2] next\n"
            "\n"
            "after blank\n"
        )
    )
    first = bank.facts["exp.acme.2020.1"]
    assert first.text == "Led 6 engineers and cut cost 40% lazy tail"
    assert first.numbers == ["6", "40%"]
    assert bank.facts["exp.acme.2020.2"].text == "next"
    assert [w.split("：")[0] for w in bank.warnings] == ["第 12 行", "第 15 行"]


def test_percent_signs_glued_to_digits_are_text() -> None:
    bank = parse_master_resume(
        _doc(
            ENTRY + "- [exp.acme.2020.1] Grew share 10%% then 20%% later\n"
            "- [exp.acme.2020.2] Kept %% hidden %% text\n"
        )
    )
    assert bank.facts["exp.acme.2020.1"].text == "Grew share 10%% then 20%% later"
    assert bank.facts["exp.acme.2020.2"].text == "Kept  text"
    err = _error(_doc(ENTRY + "- [exp.acme.2020.1] Grew 10%%\n%% open\n"))
    assert "第 10 行" in err.why and "注释没有闭合" in err.why
