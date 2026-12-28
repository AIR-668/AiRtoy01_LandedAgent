"""Tests for landed_agent.preferences (Job_Preferences.md, INTERFACES §2.5)."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

from landed_agent.doctor import copy_example_command
from landed_agent.errors import SchemaValidationError, VaultError
from landed_agent.preferences import (
    DEFAULT_THRESHOLDS,
    DEFAULT_WEIGHTS,
    KNOWN_SITES,
    JobPreferences,
    ScoringPrefs,
    load_preferences,
    same_searches,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "vault_template" / "01_Profile_Base" / "Job_Preferences.example.md"
MINIMAL = 'search:\n  keywords: ["backend engineer"]\n  locations: ["Seattle, WA"]\n'


def write(tmp_path: Path, frontmatter: str, body: str = "") -> Path:
    path = tmp_path / "Job_Preferences.md"
    path.write_text(f"---\n{frontmatter}---\n{body}", encoding="utf-8")
    return path


def error_of(tmp_path: Path, frontmatter: str) -> SchemaValidationError:
    with pytest.raises(SchemaValidationError) as info:
        load_preferences(write(tmp_path, frontmatter))
    return info.value


def test_example_template_parses() -> None:
    prefs = load_preferences(EXAMPLE)
    assert prefs.search.keywords[0] == "backend engineer"
    assert prefs.search.locations == ["Seattle, WA", "Remote"]
    assert prefs.search.sites == ["linkedin", "indeed", "google"]
    assert prefs.search.hours_old == 72 and prefs.search.results_per_search == 25
    assert prefs.filters.blacklist_companies == ["Initech Staffing"]
    assert prefs.filters.exclude_levels == ["intern", "principal", "director"]
    assert prefs.filters.min_salary_usd == 150000
    assert prefs.visa.needs_sponsorship is True
    assert prefs.scoring.weights == {"skill": 0.5, "visa": 0.3, "salary": 0.2}
    assert prefs.scoring.tier_thresholds == {"A": 85, "B": 70, "C": 55}
    # only the "给 Agent 的备注" section, not the field explanations
    assert prefs.notes.startswith("- 优先支付")
    assert "字段说明" not in prefs.notes


def test_minimal_file_gets_defaults(tmp_path: Path) -> None:
    prefs = load_preferences(write(tmp_path, MINIMAL, "自由备注：只看西雅图。\n"))
    assert prefs.search.remote_ok is True
    assert prefs.search.sites == ["linkedin", "indeed", "google"]
    assert prefs.search.country_indeed == "USA" and prefs.search.proxies == []
    assert prefs.filters.blacklist_keywords == [] and prefs.filters.min_salary_usd is None
    assert prefs.visa.needs_sponsorship is False
    assert prefs.scoring.weights == DEFAULT_WEIGHTS
    assert prefs.scoring.tier_thresholds == DEFAULT_THRESHOLDS
    assert prefs.notes == "自由备注：只看西雅图。"  # no notes section → the whole body


def test_lists_are_cleaned_and_sites_normalised(tmp_path: Path) -> None:
    prefs = load_preferences(
        write(
            tmp_path,
            "search:\n  keywords: 'backend engineer,  Backend   Engineer , sre'\n"
            "  locations: []\n  sites: [LinkedIn, ZipRecruiter, zip-recruiter, Glassdoor]\n"
            "filters: null\nvisa:\nscoring:\n  weights: {skill: 1}\n"
            "  tier_thresholds: {a: 90}\n",
        )
    )
    assert prefs.search.keywords == ["backend engineer", "sre"]
    assert prefs.search.locations == []
    assert prefs.search.sites == ["linkedin", "zip_recruiter", "glassdoor"]
    assert prefs.filters.blacklist_companies == []
    assert prefs.scoring.weights == {"skill": 1.0, "visa": 0.0, "salary": 0.0}
    assert prefs.scoring.tier_thresholds == {"A": 90, "B": 70, "C": 55}


def test_unknown_top_level_sections_are_kept(tmp_path: Path) -> None:
    prefs = load_preferences(write(tmp_path, MINIMAL + "apply:\n  mode: assist\n"))
    assert isinstance(prefs, JobPreferences)
    assert prefs.model_extra == {"apply": {"mode": "assist"}}


def test_missing_file_gives_the_copy_line(landed_home: Path) -> None:
    """The suggested command copies the example without overwriting a user's preferences."""
    template = landed_home / "vault_template" / "01_Profile_Base"
    template.mkdir(parents=True)
    shutil.copyfile(EXAMPLE, template / EXAMPLE.name)
    path = landed_home / "vault" / "01_Profile_Base" / "Job_Preferences.md"
    with pytest.raises(VaultError) as info:
        load_preferences(path)
    fix = info.value.fix
    example = "vault_template/01_Profile_Base/Job_Preferences.example.md"
    target = "vault/01_Profile_Base/Job_Preferences.md"
    copy = (
        f"if (-not (Test-Path -LiteralPath '{target}')) {{ "
        f"Copy-Item -LiteralPath '{example}' -Destination '{target}' }}"
        if sys.platform == "win32"
        else f"cp -n {example} {target}"
    )
    assert f"在项目目录运行 `{copy}`" in fix
    assert "setup.sh" not in fix and fix.endswith("，再把关键词和城市改成你自己的。")
    assert fix.count("复制") == 1  # one copy step, one edit step
    assert info.value.details["path"] == str(path)
    path.parent.mkdir(parents=True)
    (path.parent / EXAMPLE.name).write_text("示例\n", encoding="utf-8")
    with pytest.raises(VaultError) as info:
        load_preferences(path)
    assert f"`{copy_example_command(path)}`" in info.value.fix  # the copy next to it first


@pytest.mark.parametrize(
    ("old", "new"),
    [
        # reordered, other case
        (
            '"backend engineer", "software engineer payments", "distributed systems engineer"',
            '"Distributed Systems Engineer", "backend engineer", "software engineer payments"',
        ),
        ('status: "H-1B (requires transfer sponsorship)"', 'status: "F-1 OPT"'),  # visa only
        ("needs_sponsorship: true", "needs_sponsorship: false"),
        ('"backend engineer"', '"ｂａｃｋｅｎｄ engineer"'),  # fullwidth letters
        ('"backend engineer"', '"back\u200bend engineer"'),  # a zero-width space
        ('"Seattle, WA"', '"Seattle,  WA"'),
        ("min_salary_usd: 150000", "min_salary_usd: 90000"),
    ],
    ids=["order-case", "visa-status", "sponsorship", "fullwidth", "zero-width", "spaces", "filter"],
)
def test_the_same_searches_whatever_else_changed(tmp_path: Path, old: str, new: str) -> None:
    text = EXAMPLE.read_text(encoding="utf-8")
    assert text.count(old) == 1
    edited = load_preferences(write_text(tmp_path / "a.md", text.replace(old, new)))
    assert same_searches(edited, load_preferences(EXAMPLE))


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('"distributed systems engineer"', '"platform engineer"'),
        ('["Seattle, WA", "Remote"]', '["Seattle, WA"]'),
    ],
    ids=["keyword", "city"],
)
def test_other_searches(tmp_path: Path, old: str, new: str) -> None:
    text = EXAMPLE.read_text(encoding="utf-8")
    edited = load_preferences(write_text(tmp_path / "b.md", text.replace(old, new)))
    assert not same_searches(edited, load_preferences(EXAMPLE))


def write_text(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_file_without_an_example(tmp_path: Path) -> None:
    with pytest.raises(VaultError) as info:
        load_preferences(tmp_path / "nope.md")
    assert "Job_Preferences.example.md" in info.value.fix and "cp -n" not in info.value.fix
    assert info.value.details["path"].endswith("nope.md")


def test_wrong_type_is_rejected(tmp_path: Path) -> None:
    err = error_of(tmp_path, "type: job\n" + MINIMAL)
    assert err.details["field"] == "type"
    assert err.exit_code == 4


def test_invalid_yaml_is_a_schema_error(tmp_path: Path) -> None:
    err = error_of(tmp_path, "search: [unclosed\n")
    assert err.details["field"] == "frontmatter"


@pytest.mark.parametrize(
    ("frontmatter", "field", "needle"),
    [
        ("search:\n  locations: []\n", "search.keywords", "缺少"),
        ("search:\n  keywords: []\n  locations: []\n", "search.keywords", ""),
        (MINIMAL + "  sites: [monster]\n", "search.sites", "monster"),
        (MINIMAL + "  keyword: typo\n", "search.keyword", "拼写"),
        (MINIMAL + "  hours_old: 0\n", "search.hours_old", ""),
        (MINIMAL + "filters:\n  min_salary_usd: -1\n", "filters.min_salary_usd", ""),
        (MINIMAL + "scoring:\n  weights: {skill: 1, vibes: 2}\n", "scoring.weights", "vibes"),
        (MINIMAL + "scoring:\n  weights: {skill: -1, visa: 2}\n", "scoring.weights", "负数"),
        (MINIMAL + "scoring:\n  weights: {skill: 0, visa: 0}\n", "scoring.weights", "大于 0"),
        (MINIMAL + "scoring:\n  tier_thresholds: {D: 10}\n", "scoring.tier_thresholds", "D"),
        (MINIMAL + "scoring:\n  tier_thresholds: {A: 60, B: 70}\n", "scoring", "A ≥ B ≥ C"),
        (MINIMAL + "scoring:\n  tier_thresholds: {A: 120}\n", "scoring", "0–100"),
        ("{}\n", "search", "缺少"),
    ],
)
def test_field_errors_name_the_field(
    tmp_path: Path, frontmatter: str, field: str, needle: str
) -> None:
    err = error_of(tmp_path, frontmatter)
    assert err.details["field"] == field
    assert needle in err.what + err.why
    assert err.fix  # every error says what to do next
    assert err.details["issues"][0]["field"] == field


def test_known_sites_match_jobspy() -> None:
    model = pytest.importorskip("jobspy.model")
    assert {site.value for site in model.Site} == set(KNOWN_SITES)


def test_scoring_prefs_accepts_none() -> None:
    prefs = ScoringPrefs.model_validate({"weights": None, "tier_thresholds": None})
    assert prefs.weights == DEFAULT_WEIGHTS and prefs.tier_thresholds == DEFAULT_THRESHOLDS


def test_field_errors_speak_chinese_and_fix_each_issue(tmp_path: Path) -> None:
    err = error_of(
        tmp_path,
        MINIMAL
        + "  hours_old: soon\n  results_per_search: 0\n  keyword: typo\n"
        + "filters:\n  min_salary_usd: lots\n",
    )
    assert err.what == "`Job_Preferences.md` 有 4 处需要修改，/scout 没有开始。"
    assert "`search.hours_old` 要写整数" in err.why and "不能小于" in err.why
    assert "（另有 1 处" in err.why  # at most 3 issues in the message, all of them in details
    assert "Input should be" not in err.why  # no English pydantic messages
    assert err.why not in err.what and err.title == "求职偏好格式不对"
    lines = err.fix.splitlines()
    assert len(lines) == 4 and all(line.startswith("· `") for line in lines[:3])
    assert lines[-1] == "改好后运行 `landed scout run --dry-run` 检查。"
    assert len(err.details["issues"]) == 4 and all(i["fix"] for i in err.details["issues"])


def test_invalid_yaml_names_the_line(tmp_path: Path) -> None:
    err = error_of(tmp_path, "search:\n  keywords: [a\n  locations: [b]\n")
    assert err.title == "Job_Preferences.md 的 YAML 写错了（第 4 行）"
    assert err.what == "`Job_Preferences.md` 第 4 行附近的 YAML 写错了，/scout 没有开始。"
    assert "landed scout run --dry-run" in err.fix
