"""star_matcher: loading STAR notes, value frameworks, keyword / embedding matching, gaps."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from landed_agent.errors import BudgetExceededError, ConfigError
from landed_agent.schemas import CompanyNote
from landed_agent.star_matcher import (
    VALUE_FRAMEWORKS,
    CompanyValue,
    StarStory,
    load_stories,
    match_stories,
    normalize_key,
    resolve_framework,
    values_for,
)

STORIES = Path(__file__).resolve().parent.parent / "vault_template/01_Profile_Base/STAR_Stories"


def write_story(directory: Path, name: str, front: str, body: str = "") -> Path:
    path = directory / f"{name}.md"
    path.write_text(f"---\n{front}\n---\n\n{body}", encoding="utf-8")
    return path


def company(**fields: object) -> CompanyNote:
    return CompanyNote.model_validate({"name": "Fabrikam AI", **fields})


# ── loading ─────────────────────────────────────────────────────────────────────────────────


def test_load_template_stories_skips_the_template() -> None:
    stories = load_stories(STORIES)
    names = [s.name for s in stories]
    assert len(stories) == 4
    assert "STAR_Template" not in names
    assert names == sorted(names)
    story = next(s for s in stories if s.name == "STAR_幂等协议分歧")
    assert story.competencies[0] == "have-backbone"
    assert story.link == "[[STAR_幂等协议分歧]]"
    assert {"conflict", "cross-team"} <= story.tag_keys
    assert story.situation and story.action and story.result
    assert story.source_fact_ids == ["exp.northwind.2023.2"]


def test_load_stories_cleans_and_skips(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    write_story(
        tmp_path,
        "STAR_A",
        "type: star\ncompetencies: Ownership, Dive Deep\ntags: ''",
        "## Situation\nContext <!-- hidden --> here %% secret %%\n\n## Action\nI fixed it.\n",
    )
    write_story(tmp_path, "_draft", "type: star")
    write_story(tmp_path, "Other", "type: job")
    (tmp_path / "Broken.md").write_text("---\ntype: [unclosed\n---\n", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        stories = load_stories(tmp_path)
    assert [s.name for s in stories] == ["STAR_A"]
    story = stories[0]
    assert story.title == "STAR_A"
    assert story.keys == {"ownership", "dive-deep"}
    assert story.tags == []
    assert story.situation == "Context  here"
    assert "Broken.md" in caplog.text
    assert load_stories(tmp_path / "missing") == []


@pytest.mark.parametrize(
    ("raw", "key"),
    [
        ("Dive Deep", "dive-deep"),
        ("Earn Trust & Respect", "earn-trust-and-respect"),
        ("Bias for Action ", "bias-for-action"),
        ("Don't Settle", "dont-settle"),
    ],
)
def test_normalize_key(raw: str, key: str) -> None:
    assert normalize_key(raw) == key


# ── frameworks ──────────────────────────────────────────────────────────────────────────────


def test_value_frameworks_are_complete() -> None:
    assert len(VALUE_FRAMEWORKS["amazon_lp"]) == 16
    assert {v.key for v in VALUE_FRAMEWORKS["google"]} >= {"googleyness", "leadership"}
    assert len(VALUE_FRAMEWORKS["meta"]) == 6
    for values in VALUE_FRAMEWORKS.values():
        for value in values:
            assert value.keywords
            assert value.story_idea
            assert normalize_key(value.key) in value.match_keys


@pytest.mark.parametrize(
    ("note", "framework", "expected"),
    [
        (None, None, "generic"),
        (None, "Amazon", "amazon_lp"),
        (None, "LP", "amazon_lp"),
        ("google", None, "google"),
        ("google", "meta", "meta"),
        ("made-up", None, "generic"),
    ],
)
def test_resolve_framework(note: str | None, framework: str | None, expected: str) -> None:
    company_note = company(values_framework=note) if note else None
    assert resolve_framework(company_note, framework) == expected


@pytest.mark.parametrize(
    ("fields", "origin"),
    [
        ({}, "default_no_field"),
        ({"values_framework": "generic"}, "company_framework"),  # written: not 「没有写」
        ({"values_framework": "google"}, "company_framework"),
        ({"values_framework": "made-up"}, "default_unknown"),
    ],
)
def test_framework_origin_tells_a_written_generic_from_a_missing_field(
    fields: dict[str, object], origin: str
) -> None:
    from landed_agent.star_matcher import FRAMEWORK_SOURCE_LABELS, framework_origin

    assert framework_origin(company(**fields)) == origin
    if fields.get("values_framework") == "generic":
        assert "没有写" not in FRAMEWORK_SOURCE_LABELS[origin]


def test_resolve_framework_unknown_explicit() -> None:
    with pytest.raises(ConfigError) as caught:
        resolve_framework(None, "netflix")
    assert caught.value.code == "unknown_framework"
    assert "amazon_lp" in caught.value.details["choices"]


def test_custom_values_reuse_known_keywords() -> None:
    note = company(
        values=[
            "Customer Obsession",
            {"name": "Radical Candor", "keywords": ["feedback", "坦诚"]},
            {"description": "no name"},
            "Ship Weekly",
        ]
    )
    assert resolve_framework(note) == "custom"
    values = values_for(note)
    assert [v.name for v in values] == ["Customer Obsession", "Radical Candor", "Ship Weekly"]
    customer = values[0]
    assert customer.key == "customer-obsession"
    assert customer.keywords == list(
        next(v for v in VALUE_FRAMEWORKS["amazon_lp"] if v.key == "customer-obsession").keywords
    )
    assert values[1].keywords == ["feedback", "坦诚"]
    assert values[1].story_idea == "一次能体现「Radical Candor」的经历"
    assert values[2].keywords == ["ship", "weekly"]
    assert values_for(note, "meta") == list(VALUE_FRAMEWORKS["meta"])


# ── matching ────────────────────────────────────────────────────────────────────────────────


def test_match_google_framework_has_no_gaps() -> None:
    mapping = match_stories(load_stories(STORIES), values_for(company(values_framework="google")))
    assert mapping.method == "keyword"
    assert mapping.total == 4
    assert mapping.covered == 4
    assert mapping.gaps == []
    leadership = next(m for m in mapping.matches if m.value_key == "leadership")
    assert leadership.stories[0].story == "STAR_结算账本重构"
    assert leadership.stories[0].hint.startswith("重点讲：")
    assert "突出" not in leadership.stories[0].hint
    assert "用结果收尾" in leadership.stories[0].hint
    assert len(leadership.stories) <= 2


def test_match_amazon_reports_gaps_with_suggestions() -> None:
    values = values_for(None, "amazon_lp")
    mapping = match_stories(load_stories(STORIES), values, framework="amazon_lp")
    assert mapping.framework == "amazon_lp"
    assert mapping.total == 16
    assert mapping.gaps
    assert mapping.covered + len(mapping.gaps) == 16
    gap = mapping.gaps[0]
    assert gap.suggestion.startswith("补写一次")
    assert f"在 competencies 里写上 {gap.value_key}" in gap.suggestion
    assert "「STAR_Template.md」" in gap.suggestion
    assert "`" not in gap.suggestion
    assert "：：" not in gap.suggestion
    backbone = next(m for m in mapping.matches if m.value_key == "have-backbone")
    assert backbone.stories[0].story == "STAR_幂等协议分歧"
    assert any("能力标签" in r for r in backbone.stories[0].reasons)


def test_scores_direct_alias_tag_and_threshold(tmp_path: Path) -> None:
    value = CompanyValue(
        key="ownership", name="Ownership", keywords=["owned", "on-call"], aliases=["owner"]
    )
    stories = [
        StarStory(path=tmp_path / "direct.md", title="d", competencies=["Ownership"]),
        StarStory(path=tmp_path / "alias.md", title="a", competencies=["owner"]),
        StarStory(path=tmp_path / "tag.md", title="t", tags=["ownership"]),
        StarStory(path=tmp_path / "words.md", title="w", action="I owned the on-call rota."),
        StarStory(path=tmp_path / "none.md", title="n", action="Nothing relevant."),
    ]
    mapping = match_stories(stories, [value], top_k=5, min_score=0.1)
    scores = {m.story: m.score for m in mapping.matches[0].stories}
    assert scores["direct"] == pytest.approx(0.65)
    assert scores["alias"] == pytest.approx(0.52)
    assert scores["tag"] == pytest.approx(0.39)
    assert 0.17 <= scores["words"] <= 0.18
    assert "none" not in scores
    direct = mapping.matches[0].stories[0]
    assert direct.story == "direct"
    assert direct.hint == "讲清楚这个故事怎样体现 Ownership"
    words = next(m for m in mapping.matches[0].stories if m.story == "words")
    assert words.hint == "重点讲：I owned the on-call rota"
    default = match_stories(stories, [value])
    assert "words" not in {m.story for m in default.matches[0].stories}


def test_gap_when_no_story_and_empty_vault() -> None:
    value = CompanyValue(key="frugality", name="Frugality", keywords=["cost"], story_idea="")
    mapping = match_stories([], [value])
    assert mapping.covered == 0
    assert mapping.gaps[0].suggestion.startswith("补写一次能体现这个价值观的经历。")
    assert any("STAR_Template.md" in note for note in mapping.notes)
    assert mapping.stories == 0


def test_embeddings_blend_into_the_score() -> None:
    stories = load_stories(STORIES)
    values = values_for(None, "google")
    calls: list[int] = []

    def embed(texts: list[str]) -> list[list[float]]:
        calls.append(len(texts))
        return [[1.0, 0.0] if i % 2 else [0.0, 1.0] for i in range(len(texts))]

    mapping = match_stories(stories, values, embed=embed)
    assert mapping.method == "keyword+embedding"
    assert calls == [len(stories) + len(values)]
    reasons = mapping.matches[0].stories[0].reasons
    assert any(r.startswith("语义相似度") for r in reasons)


@pytest.mark.parametrize(
    "failure",
    [
        BudgetExceededError("今天的 LLM 预算已用完。"),
        ValueError("bad"),
        "short",
        "zero",
    ],
)
def test_embedding_failure_falls_back_to_keywords(failure: object) -> None:
    stories = load_stories(STORIES)
    values = values_for(None, "google")

    def embed(texts: list[str]) -> list[list[float]]:
        if isinstance(failure, Exception):
            raise failure
        if failure == "short":
            return [[1.0]]
        return [[0.0, 0.0] for _ in texts]

    mapping = match_stories(stories, values, embed=embed)
    if failure == "zero":
        assert mapping.method == "keyword+embedding"  # zero vectors → similarity 0, still valid
        return
    assert mapping.method == "keyword"
    assert mapping.notes and mapping.notes[0].startswith("向量匹配不可用")
    assert mapping.covered == 4
