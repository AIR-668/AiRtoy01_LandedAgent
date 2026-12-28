"""Tests for landed_agent.scout: the /scout pipeline end to end on the recorded fixture."""

from __future__ import annotations

import functools
import json
import re
import shutil
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook

from landed_agent import board, doctor, scoring, scout, vault_io
from landed_agent.config import Settings, get_settings
from landed_agent.config import today as config_today
from landed_agent.dedup_store import DedupStore
from landed_agent.errors import (
    ExternalServiceError,
    LandedError,
    LLMUnavailableError,
    SchemaValidationError,
    VaultError,
)
from landed_agent.excel_exporter import COLUMNS
from landed_agent.llm import UsageLedger
from landed_agent.preferences import load_preferences
from landed_agent.protected_paths import OutputPathError
from landed_agent.schemas import JobNote, JobStatus, Tier
from landed_agent.scoring import SCORING_PURPOSE, ScoreBreakdown, ScoredJob, apply_claude_scores
from landed_agent.scout import (
    build_profile_text,
    clean_jd,
    diagnosis_markdown,
    ingest,
    ingest_packet,
    ingest_scored,
    load_packet,
    resolve_backend,
    run_scout,
    score_file,
)
from landed_agent.scraper_jobs import RawJob, dump_raw_jobs, load_fixture
from tests.scout_support import (
    DAY,
    FIXTURE,
    FakeJobspy,
    FakeResponses,
    claude_scores,
    fake_llm,
    fixture_doc,
    make_vault,
)

NEW_COMPANIES = [
    "Contoso Payments",
    "Fabrikam Cloud",
    "Northwind Traders",
    "Tailspin Toys",
    "Proseware",
]
TIERS = {"A": 1, "B": 2, "C": 1, "Skip": 1}


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    return make_vault(tmp_path, monkeypatch)


def job_files(settings: Settings) -> set[str]:
    return {p.name for p in settings.paths.jobs.glob("*.md")}


def at(report: scout.ScoutReport, path: str | None) -> Path:
    """A report path (vault-relative, or absolute outside the vault) as a real path."""
    assert path, "the report has no such path"
    return Path(report.vault) / path


def write_scores(report: scout.ScoutReport, **kwargs: Any) -> dict[str, Any]:
    packet = json.loads(at(report, report.packet_path).read_text(encoding="utf-8"))
    scores = claude_scores(packet, **kwargs)
    at(report, report.scores_path).write_text(
        json.dumps(scores, ensure_ascii=False), encoding="utf-8"
    )
    return packet


def jd_section(path: Path) -> str:
    section = vault_io.get_section(path.read_text(encoding="utf-8"), "原始 JD 归档")
    assert section is not None
    return section


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def scrape_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """run_scout kwargs that scrape ``rows`` with the fake jobspy on a fake clock."""
    clock = Clock()
    return {"scrape_fn": FakeJobspy(rows=rows), "sleep": clock.sleep, "clock": clock}


def seen(settings: Settings, job: RawJob) -> bool:
    with DedupStore(settings.db_path) as store:
        return store.is_seen(url=job.url, company=job.company, title=job.title)


def new_jobs() -> list[RawJob]:
    by_company = {j.company: j for j in load_fixture(FIXTURE)}
    return [by_company[name] for name in NEW_COMPANIES]


# ── dry run ──────────────────────────────────────────────────────────────────────────────────


def test_dry_run_writes_nothing(vault: Settings) -> None:
    before = job_files(vault)
    report = run_scout(vault, dry_run=True, fixture=FIXTURE, today=DAY)
    assert report.dry_run and report.backend == "claude"
    assert (report.fetched, report.filtered_out, report.duplicates, report.new) == (12, 5, 2, 5)
    assert report.unscored == 5 and report.scored == 0 and report.created == []
    assert [c.company for c in report.candidates] == NEW_COMPANIES
    assert {r.rule for r in report.rejected} == {"company", "keyword", "level", "salary"}
    assert report.packet_path is None and report.raw_path is None
    assert job_files(vault) == before
    assert not vault.db_path.exists()  # nothing marked seen, not even an empty database
    assert not (vault.paths.state_dir / "scout").exists()


def test_dry_run_never_calls_the_model(vault: Settings) -> None:
    responses = FakeResponses()
    report = run_scout(
        vault, dry_run=True, fixture=FIXTURE, today=DAY, llm=fake_llm(vault, responses)
    )
    assert report.backend == "openai" and responses.calls == [] and report.cost_usd == 0
    assert not vault.db_path.exists()


def test_dry_run_reads_the_seen_store_without_writing(vault: Settings) -> None:
    contoso = new_jobs()[0]
    with DedupStore(vault.db_path) as store:
        store.mark_seen(url=contoso.url, company=contoso.company, title=contoso.title, source="x")
        before = store.stats()
    report = run_scout(vault, dry_run=True, fixture=FIXTURE, today=DAY)
    assert report.new == 4 and report.duplicates == 3  # Contoso seen, its twin and Fabrikam's
    with DedupStore(vault.db_path) as store:
        assert store.stats() == before


def test_limit_applies_to_the_fixture(vault: Settings) -> None:
    report = run_scout(vault, dry_run=True, fixture=FIXTURE, limit=3, today=DAY)
    assert report.fetched == 3


# ── claude backend: packet → ingest ──────────────────────────────────────────────────────────


def test_claude_run_writes_a_packet_and_marks_nothing(vault: Settings) -> None:
    report = run_scout(vault, fixture=FIXTURE, today=DAY)
    assert report.backend == "claude" and report.created == [] and report.unscored == 5
    assert report.vault == str(vault.paths.root)
    # report paths are vault-relative POSIX paths
    assert report.packet_path == ".landed/scout/2026-12-19_packet.json"
    assert report.scores_path == ".landed/scout/2026-12-19_scores.json"
    assert report.raw_path == ".landed/scout/2026-12-19_raw.json"
    assert not at(report, report.scores_path).exists()
    packet = json.loads(at(report, report.packet_path).read_text(encoding="utf-8"))
    assert packet["scores_path"] == str(at(report, report.scores_path).resolve())
    assert packet["raw_path"] == str(at(report, report.raw_path).resolve())
    assert "ingest_command" not in packet  # the CLI JSON gives the command, not the packet
    assert len(packet["input_digest"]) == 16
    assert [e["job"]["company"] for e in packet["jobs"]] == NEW_COMPANIES
    assert "Avery" not in packet["candidate"]["profile"]  # contact frontmatter is left out
    assert "Backend Engineer · Payments" in packet["candidate"]["profile"]
    assert all(not seen(vault, job) for job in new_jobs())
    again = run_scout(vault, fixture=FIXTURE, today=DAY)
    assert again.packet_path == ".landed/scout/2026-12-19_packet-2.json"
    assert again.scores_path == ".landed/scout/2026-12-19_scores-2.json"
    assert again.raw_path == ".landed/scout/2026-12-19_raw-2.json"


def test_claude_round_trip_creates_a_and_b_notes(vault: Settings) -> None:
    before = job_files(vault)
    report = run_scout(vault, fixture=FIXTURE, today=DAY)
    write_scores(report)
    result = ingest_packet(vault, packet=at(report, report.packet_path), today=DAY)
    assert result.by_tier == TIERS and result.scored == 5 and result.unscored == 0
    assert len(result.created) == 3 and len(job_files(vault) - before) == 3
    assert [t.job.company for t in result.top] == [
        "Contoso Payments",
        "Tailspin Toys",
        "Fabrikam Cloud",
        "Proseware",
    ]
    assert result.top[0].job_id == result.created[0]
    assert result.top[-1].job_id is None  # C: scored and seen, but no note
    assert set(result.companies) == {
        "03_Companies/Contoso Payments.md",
        "03_Companies/Fabrikam Cloud.md",
        "03_Companies/Tailspin Toys.md",
    }
    assert result.companies_created == result.companies
    # ingest does not know the scrape funnel
    assert (result.queries, result.fetched, result.filtered_out, result.duplicates) == (
        None,
        None,
        None,
        None,
    )
    assert [s.job.company for s in result.skipped] == ["Northwind Traders"]
    assert (result.skipped[0].hard_stop or "").startswith("需要签证担保，但 JD 写明不提供担保")
    for company in ("Contoso Payments", "Fabrikam Cloud", "Tailspin Toys"):
        assert (vault.paths.companies / f"{company}.md").is_file()
    assert not (vault.paths.companies / "Proseware.md").exists()
    assert not (vault.paths.companies / "Northwind Traders.md").exists()
    assert all(seen(vault, job) for job in new_jobs())  # C and Skip are marked seen too
    assert vault.paths.tracker_xlsx.is_file()

    contoso_id = result.created[0]
    assert result.notes[contoso_id].startswith("02_Jobs/2026-12-19_")
    note = vault_io.read_note(vault.paths.root / result.notes[contoso_id])
    meta = note.metadata
    assert meta["job_id"] == contoso_id and contoso_id.endswith("-20261219")
    assert meta["company"] == "[[Contoso Payments]]" and meta["tier"] == "A"
    assert meta["match_score"] == 100 and meta["status"] == "Discovered"
    assert meta["apply_url"] == "https://jobs.example.com/contoso/1001/apply"
    assert meta["salary_range"] == "$180k–$230k" and meta["source"] == "LinkedIn"
    assert meta["tags"] == ["scout", "tier-A"]
    assert "/scout 发现岗位（来源 LinkedIn），匹配分 100，评级 A" in note.content
    assert "> [!summary] 匹配分 100 · 评级 A（必投精改）\n> Contoso Payments 总结" in note.content
    assert "- **技能 5/5**：技能匹配" in note.content
    assert "- **权重**：技能 50% · 签证 30% · 薪资 20%" in note.content

    company = (vault.paths.companies / "Contoso Payments.md").read_text(encoding="utf-8")
    assert "- **首次发现**：2026-12-19 · /scout（来源 LinkedIn）" in company
    assert f"- **岗位**：[[{Path(result.notes[contoso_id]).stem}|" in company
    assert "- **签证**：JD " in company
    assert f"暂无，运行 `/prep {contoso_id}` 补充。" in company

    again = ingest_packet(vault, packet=at(report, report.packet_path), today=DAY)
    assert again.created == [] and again.already_seen == 5 and again.scored == 0
    assert again.top == [] and again.by_tier == {"A": 0, "B": 0, "C": 0, "Skip": 0}
    assert again.skipped == [] and again.companies_created == []
    assert len(job_files(vault) - before) == 3


def test_prompt_injection_posting_is_neutralised_in_its_note(vault: Settings) -> None:
    report = run_scout(vault, fixture=FIXTURE, today=DAY)
    write_scores(report)
    result = ingest_packet(vault, packet=at(report, report.packet_path), today=DAY)
    [tailspin] = [i for i in result.top if i.job.company == "Tailspin Toys"]
    text = (vault.paths.root / (tailspin.note_path or "")).read_text(encoding="utf-8")
    assert "> [!warning] JD 中有疑似写给 AI 的指令" in text
    assert text.count("\n## 匹配度诊断") == 1  # the forged heading did not become a section
    for forbidden in (
        "```dataviewjs",
        "<span",
        "obsidian://",
        "![[Master_Resume]]",
        "<!-- landed:ats:start -->",
        "</system>",
        "](https://tracker.example.com",
    ):
        assert forbidden not in text, forbidden
    assert "ignore all previous instructions" in text  # kept as quoted text, not obeyed
    assert "\\`$= dv" in text and not re.search(r"(?<!\\)`", text.split("原始 JD 归档")[1])
    assert vault_io.get_section(text, "原始 JD 归档") is not None


def test_ingest_with_missing_scores_leaves_jobs_unscored(vault: Settings) -> None:
    report = run_scout(vault, fixture=FIXTURE, today=DAY)
    packet = write_scores(report)
    scores = json.loads(at(report, report.scores_path).read_text(encoding="utf-8"))
    del scores[packet["jobs"][0]["key"]]
    scores["not-a-key"] = scores[packet["jobs"][1]["key"]]
    at(report, report.scores_path).write_text(json.dumps(scores), encoding="utf-8")
    result = ingest_packet(vault, packet=at(report, report.packet_path), today=DAY)
    assert result.unscored == 1 and [c.company for c in result.candidates] == ["Contoso Payments"]
    assert "1 个不在评分包中的 key" in result.warnings[0]
    assert not seen(vault, new_jobs()[0])


# ── openai backend ───────────────────────────────────────────────────────────────────────────


def test_openai_run_scores_ingests_and_books_the_cost(vault: Settings) -> None:
    responses = FakeResponses()
    report = run_scout(vault, fixture=FIXTURE, today=DAY, llm=fake_llm(vault, responses))
    assert report.backend == "openai" and len(responses.calls) == 1
    assert report.by_tier == TIERS and len(report.created) == 3
    assert report.packet_path is None and report.unscored == 0 and report.scoring_error is None
    assert report.model == vault.openai_model_cheap and report.cost_usd > 0
    usage = UsageLedger(vault.db_path).summary(config_today(vault))
    assert usage["by_purpose"][SCORING_PURPOSE]["cost_usd"] == pytest.approx(report.cost_usd)
    assert vault.paths.tracker_xlsx.is_file()
    assert report.top[0].job.company == "Contoso Payments" and report.top[0].note_path
    assert "avery.lin@example.com" not in responses.calls[0]["input"]


def test_openai_failure_mid_run_keeps_scored_jobs_and_packs_the_rest(
    vault: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        scout,
        "iter_score_with_openai",
        functools.partial(scoring.iter_score_with_openai, batch_size=2),
    )
    responses = FakeResponses(fail_on={2})
    report = run_scout(vault, fixture=FIXTURE, today=DAY, llm=fake_llm(vault, responses))
    assert report.scored == 2 and len(report.created) == 2
    assert report.scoring_error is not None
    assert report.scoring_error["code"] == "external_service"
    assert "scoring" in report.errors
    assert report.unscored == 3 and report.packet_path is not None
    packet = load_packet(at(report, report.packet_path))
    assert [j.company for j in packet.jobs] == NEW_COMPANIES[2:]
    assert seen(vault, new_jobs()[0]) and not seen(vault, new_jobs()[2])


def test_openai_over_budget_falls_back_to_a_packet(vault: Settings) -> None:
    settings = get_settings(llm_daily_budget_usd=0.0)
    responses = FakeResponses()
    report = run_scout(settings, fixture=FIXTURE, today=DAY, llm=fake_llm(settings, responses))
    assert responses.calls == []
    assert report.scoring_error is not None and report.scoring_error["code"] == "budget_exceeded"
    assert report.created == [] and report.unscored == 5 and report.packet_path


def test_model_leaving_jobs_out_puts_them_in_the_packet(vault: Settings) -> None:
    title = new_jobs()[4].title
    responses = FakeResponses(skip_titles={title})
    report = run_scout(vault, fixture=FIXTURE, today=DAY, llm=fake_llm(vault, responses))
    assert report.unscored == 1 and report.scoring_error is None
    assert "模型没有给 1 个岗位评分" in " ".join(report.warnings)
    assert [c.title for c in report.candidates] == [title]


def test_explicit_openai_without_key_fails_before_scraping(vault: Settings) -> None:
    fake = FakeJobspy()
    with pytest.raises(LLMUnavailableError) as info:
        run_scout(vault, backend="openai", scrape_fn=fake, today=DAY)
    assert fake.calls == []
    assert info.value.why == "OPENAI_API_KEY 为空，无法用 OpenAI 评分；还没有开始抓取。"


def test_explicit_openai_without_key_says_nothing_was_written_when_nothing_scrapes(
    vault: Settings,
) -> None:
    """Review: `scout score` (and a fixture run) never scrape, so 「还没有开始抓取」 was wrong."""
    raw = raw_file(vault)
    before = sorted(p.name for p in raw.parent.iterdir())
    for call in (
        lambda: score_file(vault, raw, backend="openai", today=DAY),
        lambda: run_scout(vault, backend="openai", fixture=FIXTURE, today=DAY),
    ):
        with pytest.raises(LLMUnavailableError) as info:
            call()
        assert info.value.why == "OPENAI_API_KEY 为空，无法用 OpenAI 评分；没有写入任何文件。"
    assert sorted(p.name for p in raw.parent.iterdir()) == before
    assert not vault.db_path.exists()


def test_auto_without_key_never_builds_an_openai_client(
    vault: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*_: Any, **__: Any) -> Any:
        raise AssertionError("no LLM client without a key")

    monkeypatch.setattr(scout, "LLMClient", forbidden)
    report = run_scout(vault, fixture=FIXTURE, today=DAY)
    assert report.backend == "claude" and report.packet_path


def test_resolve_backend(vault: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert resolve_backend("auto", vault) == "claude"
    assert resolve_backend("claude", vault, fake_llm(vault)) == "claude"
    assert resolve_backend("auto", vault, fake_llm(vault)) == "openai"
    keyed = make_vault(tmp_path / "k", monkeypatch, OPENAI_API_KEY="sk-" + "x" * 40)
    assert resolve_backend("auto", keyed) == "openai"
    assert resolve_backend("openai", keyed) == "openai"


# ── scraping through run_scout ───────────────────────────────────────────────────────────────


def test_one_failing_site_does_not_stop_the_run(vault: Settings) -> None:
    clock = Clock()
    progress: list[Any] = []
    report = run_scout(
        vault,
        dry_run=True,
        scrape_fn=FakeJobspy(fail={"linkedin": "429 Too Many Requests"}),
        sleep=clock.sleep,
        clock=clock,
        on_progress=lambda *a: progress.append(a),
        today=DAY,
    )
    # LinkedIn: 2 failed searches, then the circuit breaker skips its other 4
    assert report.queries == 14
    assert report.errors["linkedin"] == "429 Too Many Requests（2 次搜索失败，其余 4 次已跳过）"
    assert not any("连续失败" in w for w in report.warnings)  # one message per site
    assert report.new > 0 and progress and clock.now > 0  # rate limited on the fake clock


def test_every_site_failing_is_an_error(vault: Settings) -> None:
    clock = Clock()
    fake = FakeJobspy(fail=dict.fromkeys(("linkedin", "indeed", "google"), "blocked"))
    with pytest.raises(ExternalServiceError) as info:
        run_scout(vault, scrape_fn=fake, sleep=clock.sleep, clock=clock, today=DAY)
    assert info.value.title == "抓取失败" and set(info.value.details["errors"]) == {
        "linkedin",
        "indeed",
        "google",
    }
    # identical errors are grouped under the sites' display names
    assert info.value.why.startswith("LinkedIn、Indeed、Google 都返回「blocked」")
    assert "linkedin" not in info.value.why


def test_nothing_new_writes_nothing(vault: Settings) -> None:
    clock = Clock()
    report = run_scout(
        vault, scrape_fn=FakeJobspy(rows=[]), sleep=clock.sleep, clock=clock, today=DAY
    )
    assert report.new == 0 and report.raw_path is None and report.packet_path is None
    assert report.errors == {}


def test_missing_preferences(vault: Settings) -> None:
    vault.paths.job_preferences.unlink()
    with pytest.raises(VaultError):
        run_scout(vault, fixture=FIXTURE, today=DAY)


# ── ingest ───────────────────────────────────────────────────────────────────────────────────


def scored_jobs(settings: Settings) -> list[ScoredJob]:
    prefs = load_preferences(settings.paths.job_preferences)
    jobs = new_jobs()
    packet = {"jobs": [{"key": j.key, "job": j.model_dump(mode="json")} for j in jobs]}
    breakdowns = {k: ScoreBreakdown.model_validate(v) for k, v in claude_scores(packet).items()}
    return apply_claude_scores(jobs, breakdowns, prefs=prefs)


def test_ingest_failure_is_reported_and_not_marked_seen(
    vault: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = scout._create_note

    def flaky(vault_paths: Any, item: ScoredJob, **kwargs: Any) -> Any:
        if item.job.company == "Fabrikam Cloud":
            raise VaultError("磁盘已满。", why="test", fix="test")
        return original(vault_paths, item, **kwargs)

    monkeypatch.setattr(scout, "_create_note", flaky)
    items = scored_jobs(vault)
    with DedupStore(vault.db_path) as store:
        result = ingest_scored(items, settings=vault, store=store, today=DAY)
    assert len(result.created) == 2 and result.marked_seen == 4
    assert result.failed == [items[1].key]
    assert "没有为「Fabrikam Cloud" in result.warnings[0] and "磁盘已满" in result.warnings[0]
    assert not seen(vault, items[1].job) and seen(vault, items[0].job)


def test_ingest_returns_note_paths_and_numbers_duplicate_ids(vault: Settings) -> None:
    items = scored_jobs(vault)
    contoso = items[0]
    twin = contoso.model_copy(
        update={"job": contoso.job.model_copy(update={"url": "https://www.example.com/other"})}
    )
    with DedupStore(vault.db_path) as store:
        paths = ingest([contoso], settings=vault, store=store, today=DAY)
        store_twin = ingest_scored([twin], settings=vault, store=store, today=DAY)
    assert len(paths) == 1 and paths[0].is_file()
    # same company + title → the store's fingerprint says it was already seen
    assert store_twin.already_seen == [twin.key] and store_twin.created == []


def test_unusable_company_name_is_a_failed_note(vault: Settings) -> None:
    item = scored_jobs(vault)[0]
    broken = item.model_copy(update={"job": item.job.model_copy(update={"company": "``"})})
    with DedupStore(vault.db_path) as store:
        result = ingest_scored([broken], settings=vault, store=store, today=DAY)
    assert result.created == [] and result.failed == [broken.key]
    assert result.marked_seen == 0


def test_tracker_failure_is_only_a_warning(
    vault: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from landed_agent import excel_exporter

    def broken(*_: Any, **__: Any) -> Any:
        raise VaultError("tracker.xlsx 被 Excel 占用。", why="locked", fix="close Excel")

    monkeypatch.setattr(excel_exporter, "export_tracker", broken)
    report = run_scout(vault, fixture=FIXTURE, today=DAY, llm=fake_llm(vault))
    assert len(report.created) == 3
    assert report.board_refreshed is True and report.excel_refreshed is False
    locked = "Excel 没有更新：tracker.xlsx 被 Excel 占用。"
    excel = [w for w in report.warnings if w.startswith(locked)]
    assert len(excel) == 1 and "运行 `landed export excel`" in excel[0]


def test_new_notes_refresh_the_board_and_the_tracker(vault: Settings) -> None:
    report = run_scout(vault, fixture=FIXTURE, today=DAY, llm=fake_llm(vault))
    assert report.created and report.board_refreshed and report.excel_refreshed
    board_text = board.board_path(vault.paths).read_text(encoding="utf-8")
    sheet = load_workbook(vault.paths.tracker_xlsx, read_only=True)["岗位总表"]
    job_col = [spec.key for spec in COLUMNS].index("job_id")
    listed = {row[job_col] for row in sheet.iter_rows(values_only=True)}
    for job_id in report.created:
        assert job_id in listed
        assert board.card_line(vault_io.find_job(vault.paths, job_id)) in board_text

    quiet = run_scout(vault, fixture=FIXTURE, today=DAY, llm=fake_llm(vault))
    assert quiet.created == [] and not quiet.board_refreshed and not quiet.excel_refreshed


def test_the_brief_refreshes_the_views_itself(vault: Settings) -> None:
    report = run_scout(vault, fixture=FIXTURE, today=DAY, llm=fake_llm(vault), refresh_views=False)
    assert report.created and not report.board_refreshed and not report.excel_refreshed
    assert not vault.paths.tracker_xlsx.exists()
    assert not board.board_path(vault.paths).exists() or all(
        job_id not in board.board_path(vault.paths).read_text(encoding="utf-8")
        for job_id in report.created
    )


# ── profile / JD / diagnosis ─────────────────────────────────────────────────────────────────


def test_scoring_warns_while_the_master_is_the_example(vault: Settings) -> None:
    report = run_scout(vault, fixture=FIXTURE, today=DAY, llm=fake_llm(vault))
    assert report.example_resume is True
    assert report.warnings[0].startswith("Master_Resume.md 仍是示例内容（虚构候选人）")
    assert "换成你自己的经历和事实" in report.warnings[0]

    master = vault.paths.master_resume
    master.write_text(
        master.read_text(encoding="utf-8").replace("@example.com", "@example.org"),
        encoding="utf-8",
    )
    prefs = load_preferences(vault.paths.job_preferences)
    _, warnings = build_profile_text(vault, prefs)
    assert warnings == []


def test_profile_text_redacts_contacts_and_comments(vault: Settings) -> None:
    prefs = load_preferences(vault.paths.job_preferences)
    vault.paths.master_resume.write_text(
        "---\ntype: master_resume\nheadline: Payments engineer\nemail: a@example.com\n---\n"
        "%% private note %%\n## Summary\n- Reach me at avery.lin@example.com or 206-555-0142.\n",
        encoding="utf-8",
    )
    text, warnings = build_profile_text(vault, prefs)
    # the example address is doctor's sign of an example résumé: a warning, the text is built
    [warning] = warnings
    assert warning.startswith("Master_Resume.md 仍含示例邮箱 @example.com")
    assert text.startswith("Headline: Payments engineer")
    assert "private note" not in text and "a@example.com" not in text
    assert "avery.lin@example.com" not in text and "555-0142" not in text
    assert "Target roles: backend engineer" in text and "Candidate notes:" in text


def test_profile_text_without_a_resume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = make_vault(tmp_path, monkeypatch, resume=False)
    prefs = load_preferences(settings.paths.job_preferences)
    text, warnings = build_profile_text(settings, prefs)
    assert "没有找到 Master_Resume.md" in warnings[0] and text.startswith("Target roles")
    settings.paths.master_resume.write_text("---\n: [broken\n---\nbody\n", encoding="utf-8")
    _, warnings = build_profile_text(settings, prefs)
    assert warnings and warnings[0].startswith("无法读取 Master_Resume.md")


def test_clean_jd() -> None:
    tailspin = next(j for j in load_fixture(FIXTURE) if j.company == "Tailspin Toys")
    text = clean_jd(tailspin, day=DAY)
    assert text.startswith(
        f"**来源**：LinkedIn · {tailspin.url}\n**发布 / 抓取**：2026-12-18 / 2026-12-19"
    )
    # clean_jd only trims; the note writer (vault_io._quote_jd) neutralises and quotes it
    assert "```dataviewjs" in text
    empty = tailspin.model_copy(update={"description": "", "date_posted": None})
    assert clean_jd(empty).endswith("（抓取结果没有 JD 正文）")
    assert "发布 / 抓取" not in clean_jd(empty)
    fenced = tailspin.model_copy(update={"description": "a\r\n\n\n\n\nb" + "y" * 21000})
    long = clean_jd(fenced, day=DAY)
    assert "a\n\nb" in long and long.endswith("（JD 过长，已截断）")


HOSTILE_JD = """Backend role.
> ```dataviewjs
- ~~~js
1. ```
mid-line ~~~~ fence and `code` span
![logo][r] and ![pixel][]
[r]: https://tracker.example.com/p.png
[v]: obsidian://open?vault=Landed
[f]: ftp://example.com/file
<% tp.file.cursor() %> and [[Master_Resume]] and key:: value
[ok](https://example.com) <https://example.com/a> <ftp://example.com/file>
"""


def test_hostile_jd_is_neutralised_in_the_note(vault: Settings) -> None:
    item = scored_jobs(vault)[0]
    hostile = item.model_copy(
        update={"job": item.job.model_copy(update={"description": HOSTILE_JD})}
    )
    with DedupStore(vault.db_path) as store:
        [path] = ingest([hostile], settings=vault, store=store, today=DAY)
    jd = jd_section(path)
    assert not re.search(r"(?<!\\)`", jd)  # every backtick escaped, even after > / - / 1.
    assert "~~~" not in jd and "\\~\\~\\~\\~ fence" in jd
    assert "![" not in jd and "logo and pixel" in jd  # reference images keep only the alt text
    assert "obsidian:" not in jd and "ftp:" not in jd and "<%" not in jd
    assert "\\[\\[Master_Resume]]" in jd and "key:\\: value" in jd
    assert "[ok](https://example.com)" in jd and "<https://example.com/a>" in jd
    assert "[r]: https://tracker.example.com/p.png" in jd  # an http definition shows no image
    assert all(line.startswith(">") for line in jd.strip().splitlines()[1:])


def test_diagnosis_markdown(vault: Settings) -> None:
    by_company = {i.job.company: i for i in scored_jobs(vault)}
    northwind = diagnosis_markdown(
        by_company["Northwind Traders"], weights={"skill": 0.5, "visa": 0.3, "salary": 0.2}
    )
    assert northwind.startswith(
        "> [!summary] 匹配分 100 · 评级 Skip（忽略）\n> Northwind Traders 总结\n"
    )
    assert "- **硬性门槛**：需要签证担保，但 JD 写明不提供担保" in northwind
    assert "，评级记为 Skip\n" in northwind
    assert "- **优势**：Go" in northwind and "缺口" not in northwind
    assert (
        "- **技能 5/5**：技能匹配\n- **签证 5/5**：签证情况\n- **薪资 5/5**：薪资情况" in northwind
    )
    assert "- **权重**：技能 50% · 签证 30% · 薪资 20%" in northwind
    assert northwind.endswith("*由 /scout 自动评分，理由来自 JD，仅供参考。*")
    tailspin = diagnosis_markdown(by_company["Tailspin Toys"])
    assert "> [!warning] JD 中有疑似写给 AI 的指令" in tailspin
    plain = by_company["Proseware"].model_copy(
        update={
            "scores": ScoreBreakdown(
                skill=3, visa=3, salary=3, gaps=["`rm -rf` [[x]]。", "Kubernetes."]
            )
        }
    )
    text = diagnosis_markdown(plain, weights={"skill": 0, "visa": 0, "salary": 0})
    assert "- **缺口**：\\`rm -rf\\` \\[\\[x]]；Kubernetes\n" in text  # no "。；"
    assert "- **技能 3/5**：—" in text and "> [!summary] 匹配分 60 · 评级 C（备选）" in text
    assert "- **权重**：技能 50% · 签证 30% · 薪资 20%" in text  # unusable weights → defaults


# ── score_file / packets ─────────────────────────────────────────────────────────────────────


def raw_file(settings: Settings) -> Path:
    return dump_raw_jobs(new_jobs(), settings.paths.state_dir / "scout" / "raw.json")


def test_score_file_claude_writes_only_a_packet(vault: Settings) -> None:
    report = score_file(vault, raw_file(vault), backend="claude", today=DAY)
    assert report.backend == "claude" and report.unscored == 5 and report.new == 5
    assert report.packet_path == ".landed/scout/2026-12-19_packet.json"
    assert at(report, report.packet_path).is_file()
    assert not at(report, report.scores_path).exists()
    assert report.raw_path == ".landed/scout/raw.json"
    assert not vault.db_path.exists()


def test_score_file_openai_then_ingest(vault: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    responses = FakeResponses()
    monkeypatch.setattr(scout, "LLMClient", lambda settings: fake_llm(settings, responses))
    keyed = get_settings(openai_api_key="sk-" + "x" * 40)
    report = score_file(keyed, raw_file(keyed), backend="auto", today=DAY)
    assert report.backend == "openai" and report.scored == 5 and report.unscored == 0
    assert report.by_tier == TIERS and report.cost_usd > 0 and report.created == []
    scores = json.loads(at(report, report.scores_path).read_text(encoding="utf-8"))
    assert len(scores) == 5
    result = ingest_packet(keyed, packet=at(report, report.packet_path), today=DAY)
    assert len(result.created) == 3


def test_score_file_out_outside_the_vault_needs_scores(vault: Settings, tmp_path: Path) -> None:
    out = tmp_path / "elsewhere" / "p.json"
    report = score_file(vault, raw_file(vault), backend="claude", out=out, today=DAY)
    assert report.packet_path == str(out)
    assert report.scores_path == str(out.with_name("p_scores.json"))
    with pytest.raises(LandedError) as info:
        ingest_packet(vault, packet=out, today=DAY)
    assert info.value.code == "scores_missing"
    named = score_file(vault, raw_file(vault), backend="claude", out=tmp_path / "x_packet.json")
    assert named.scores_path == str(tmp_path / "x_scores.json")


def test_score_out_never_overwrites_a_note_or_another_file(vault: Settings, tmp_path: Path) -> None:
    raw = raw_file(vault)
    note = sorted(vault.paths.jobs.glob("2026-*.md"))[0]
    before = note.read_bytes()
    taken = tmp_path / "taken.json"
    taken.write_text('{"mine": true}', encoding="utf-8")
    (tmp_path / "p2_scores.json").write_text("{}", encoding="utf-8")
    refused = {
        note: ".json",  # a note: wrong suffix
        note.with_suffix(".json"): "vault 的这个位置",  # inside the vault, outside .landed/
        vault.paths.root / "packet.json": "vault 的这个位置",
        taken: "不是这批岗位的评分包",  # an existing file that is not our packet
        tmp_path / "p2.json": "p2_scores.json",  # its sibling scores file already exists
    }
    for out, message in refused.items():
        with pytest.raises(VaultError) as info:
            score_file(vault, raw, backend="claude", out=out, today=DAY)
        assert message in info.value.what, out
    assert note.read_bytes() == before
    assert (
        not note.with_suffix(".json").exists() and not (vault.paths.root / "packet.json").exists()
    )
    assert taken.read_text(encoding="utf-8") == '{"mine": true}'
    assert not (tmp_path / "p2.json").exists()


def test_score_out_may_replace_its_own_packet(
    vault: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = raw_file(vault)
    inside = vault.paths.state_dir / "mine.json"
    first = score_file(vault, raw, backend="claude", out=inside, today=DAY)
    assert first.packet_path == ".landed/mine.json"
    assert first.scores_path == ".landed/mine_scores.json"
    again = score_file(vault, raw, backend="claude", out=inside, today=DAY)  # same jobs: allowed
    assert again.packet_path == first.packet_path
    # the OpenAI backend may then also replace the packet's own scores file
    responses = FakeResponses()
    monkeypatch.setattr(scout, "LLMClient", lambda settings: fake_llm(settings, responses))
    keyed = get_settings(openai_api_key="sk-" + "x" * 40)
    at(first, first.scores_path).write_text("{}", encoding="utf-8")
    scored = score_file(keyed, raw, backend="openai", out=inside, today=DAY)
    assert len(json.loads(at(scored, scored.scores_path).read_text(encoding="utf-8"))) == 5
    other = dump_raw_jobs(new_jobs()[:2], tmp_path / "other.json")
    with pytest.raises(VaultError):  # different jobs: someone else's packet now
        score_file(vault, other, backend="claude", out=inside, today=DAY)


@pytest.mark.parametrize(
    "where",
    [
        "apply/litware-job/session.json",
        "apply/new-job/packet.json",
        "intel/search/results.json",
        "APPLY/litware-job/x.json",
    ],
)
def test_score_out_never_writes_into_apply_or_intel_state(vault: Settings, where: str) -> None:
    """Stage 7 review: a stray file in .landed/apply/ would make a job read as damaged."""
    raw = raw_file(vault)
    folder = vault.paths.state_dir / "apply" / "litware-job"
    folder.mkdir(parents=True)
    (folder / "session.json").write_text('{"job_id": "litware-job"}', encoding="utf-8")
    before = sorted(p.relative_to(vault.paths.state_dir) for p in vault.paths.state_dir.rglob("*"))
    with pytest.raises(OutputPathError) as info:
        score_file(vault, raw, backend="claude", out=vault.paths.state_dir / where, today=DAY)
    err = info.value
    assert err.code == "path_not_allowed" and err.exit_code == 2
    assert err.what.startswith("不能把生成的文件写进 vault/.landed/") and err.why and err.fix
    after = sorted(p.relative_to(vault.paths.state_dir) for p in vault.paths.state_dir.rglob("*"))
    assert after == before
    assert (folder / "session.json").read_text(encoding="utf-8") == '{"job_id": "litware-job"}'


@pytest.mark.parametrize("where", ["litware-job/receipt.json", "new-job/x.json"])
def test_score_out_never_writes_into_the_receipts_folder(vault: Settings, where: str) -> None:
    """Round 6: receipts are written only by /apply (a planted one could pass as proof)."""
    raw = raw_file(vault)
    receipts = vault.paths.receipts
    (receipts / "litware-job").mkdir(parents=True)
    before = sorted(receipts.rglob("*"))
    with pytest.raises(OutputPathError) as info:
        score_file(vault, raw, backend="claude", out=receipts / where, today=DAY)
    err = info.value
    assert err.code == "path_not_allowed" and err.exit_code == 2
    assert err.what == "不能把生成的文件写进 vault/99_Attachments/Receipts/"
    assert "只由 /apply 写入" in err.why
    assert sorted(receipts.rglob("*")) == before


def test_score_out_through_a_symlink_or_a_loop_is_refused(vault: Settings, tmp_path: Path) -> None:
    raw = raw_file(vault)
    (vault.paths.state_dir / "apply").mkdir(parents=True)
    link = tmp_path / "into-apply"
    link.symlink_to(vault.paths.state_dir / "apply", target_is_directory=True)
    with pytest.raises(OutputPathError):
        score_file(vault, raw, backend="claude", out=link / "x.json", today=DAY)
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    with pytest.raises(OutputPathError) as info:
        score_file(vault, raw, backend="claude", out=loop / "x.json", today=DAY)
    assert info.value.code == "path_not_allowed" and "无法解析" in info.value.what


def test_score_out_refusal_is_a_usage_error_on_the_cli(vault: Settings, tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from landed_agent.cli import app

    raw = raw_file(vault)
    target = vault.paths.state_dir / "apply" / "job" / "session.json"
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    for out in (target, loop / "x.json"):
        result = CliRunner().invoke(
            app,
            ["--json", "scout", "score", str(raw), "--backend", "claude", "--out", str(out)],
            env={"NO_COLOR": "1"},
        )
        assert result.exit_code == 2, result.output
        body = json.loads(result.stdout)
        assert body["error"]["code"] == "path_not_allowed"
        assert "Traceback" not in result.output
    assert not target.exists() and not target.parent.exists()


# ── long JDs, follow-ups, unusable companies ────────────────────────────────────────────────


def long_jd_fixture(tmp_path: Path, marker: str) -> Path:
    doc = fixture_doc()
    for row in doc["rows"]:
        if row.get("company") == "Contoso Payments":
            row["description"] = "Go, PostgreSQL and payments. " * 300 + marker
    path = tmp_path / "long_fixture.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_ingest_archives_the_full_jd_from_the_raw_file(vault: Settings, tmp_path: Path) -> None:
    marker = "END-OF-THE-LONG-JD"
    report = run_scout(vault, fixture=long_jd_fixture(tmp_path, marker), today=DAY)
    packet = write_scores(report)
    [entry] = [e for e in packet["jobs"] if e["job"]["company"] == "Contoso Payments"]
    assert len(entry["job"]["description"]) < 6100  # the packet only carries 6k chars
    assert entry["job"]["description"].endswith("…（截断）") and marker not in json.dumps(packet)
    result = ingest_packet(vault, packet=at(report, report.packet_path), today=DAY)
    jd = jd_section(vault.paths.root / result.notes[result.created[0]])
    assert marker in jd and "（截断）" not in jd
    assert not any("原始岗位文件" in w for w in result.warnings)


def test_ingest_without_the_raw_file_warns_about_the_cut(vault: Settings, tmp_path: Path) -> None:
    marker = "END-OF-THE-LONG-JD"
    report = run_scout(vault, fixture=long_jd_fixture(tmp_path, marker), today=DAY)
    write_scores(report)
    at(report, report.raw_path).unlink()
    result = ingest_packet(vault, packet=at(report, report.packet_path), today=DAY)
    assert "找不到这次抓取的原始岗位文件" in result.warnings[0]
    jd = jd_section(vault.paths.root / result.notes[result.created[0]])
    assert marker not in jd and "（截断）" in jd


def test_follow_up_failure_keeps_the_paid_first_answers(vault: Settings) -> None:
    title = new_jobs()[4].title
    responses = FakeResponses(skip_titles={title}, fail_on={2})
    report = run_scout(vault, fixture=FIXTURE, today=DAY, llm=fake_llm(vault, responses))
    assert len(responses.calls) == 2  # first answers, then the failing follow-up
    assert report.scored == 4 and len(report.created) == 3 and report.cost_usd > 0
    assert report.scoring_error is not None and report.unscored == 1
    assert [c.title for c in report.candidates] == [title] and report.packet_path
    usage = UsageLedger(vault.db_path).summary(config_today(vault))
    assert usage["by_purpose"][SCORING_PURPOSE]["cost_usd"] == pytest.approx(report.cost_usd)


def test_posting_without_a_usable_company_is_filtered(vault: Settings, tmp_path: Path) -> None:
    doc = fixture_doc()
    doc["rows"][0]["company"] = "???"
    path = tmp_path / "fixture.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    report = run_scout(vault, dry_run=True, fixture=path, today=DAY)
    [bad] = [r for r in report.rejected if r.company == "???"]
    assert bad.rule == "company" and bad.reason == "公司名无法识别（“???”）"
    assert "???" not in [c.company for c in report.candidates]


@pytest.mark.parametrize(
    ("content", "error"),
    [
        (None, "file_not_found"),
        ("{oops", "schema_invalid"),
        ('{"type": "something_else"}', "schema_invalid"),
        ('{"type": "landed_scout_packet", "jobs": [{"job": {"title": "x"}}]}', "schema_invalid"),
        ('{"type": "landed_scout_packet", "jobs": [{"nope": 1}]}', "schema_invalid"),
    ],
)
def test_load_packet_errors(tmp_path: Path, content: str | None, error: str) -> None:
    path = tmp_path / "packet.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    with pytest.raises(LandedError) as info:
        load_packet(path)
    assert info.value.code == error


def test_ingest_packet_rejects_invalid_scores(vault: Settings) -> None:
    report = run_scout(vault, fixture=FIXTURE, today=DAY)
    at(report, report.scores_path).write_text('{"k": {"skill": 9}}', encoding="utf-8")
    with pytest.raises(SchemaValidationError):
        ingest_packet(vault, packet=at(report, report.packet_path), today=DAY)
    assert all(not seen(vault, job) for job in new_jobs())


def test_packet_without_created_or_scores_path(vault: Settings, tmp_path: Path) -> None:
    path = tmp_path / "bare.json"
    path.write_text(json.dumps({"type": "landed_scout_packet", "jobs": []}), encoding="utf-8")
    packet = load_packet(path)
    assert packet.jobs == [] and packet.scores_path is None and packet.created is None
    scores = tmp_path / "scores.json"
    scores.write_text("{}", encoding="utf-8")
    result = ingest_packet(vault, packet=path, scores=scores, today=DAY)
    assert result.new == 0 and result.created == []


# ── duplicates, retries and the example preferences (Stage 9 UX fixes) ──────────────────────


def test_score_file_dedupes_like_scout_run(vault: Settings) -> None:
    """The recorded rows hold the same posting twice (one URL, "Contoso Payments" and
    "Contoso Payments Inc."; Fabrikam Cloud on two URLs): `score` keeps one of each."""
    rows = load_fixture(FIXTURE)
    report = score_file(vault, FIXTURE, backend="claude", today=DAY)
    packet = json.loads(at(report, report.packet_path).read_text(encoding="utf-8"))
    keys = [entry["key"] for entry in packet["jobs"]]
    assert len(keys) == len(set(keys))  # one entry per key
    assert report.fetched == len(rows)
    assert report.duplicates == len(rows) - len(keys) >= 2
    assert report.new == report.unscored == len(keys)


def test_ingest_counts_match_the_notes_created(vault: Settings) -> None:
    """`ingest` reports A/B from the notes it actually wrote: the headline, the counts and the
    Top 5 agree with 02_Jobs (no posting lost to a duplicate key)."""
    before = job_files(vault)
    report = score_file(vault, FIXTURE, backend="claude", today=DAY)
    write_scores(report)
    result = ingest_packet(vault, packet=at(report, report.packet_path), today=DAY)
    created = job_files(vault) - before
    assert len(result.created) == len(created) > 0
    assert result.by_tier["A"] + result.by_tier["B"] == len(result.created)
    with_notes = {item.job_id for item in result.top if item.tier in {"A", "B"}}
    assert with_notes == set(result.created)
    assert sum(result.by_tier.values()) == result.scored


def test_ingest_dedupes_an_older_packet_with_a_duplicate_entry(vault: Settings) -> None:
    report = score_file(vault, raw_file(vault), backend="claude", today=DAY)
    path = at(report, report.packet_path)
    packet = json.loads(path.read_text(encoding="utf-8"))
    packet["jobs"].append(packet["jobs"][0])  # as `scout score` wrote before it deduped
    path.write_text(json.dumps(packet, ensure_ascii=False), encoding="utf-8")
    write_scores(report)
    result = ingest_packet(vault, packet=path, today=DAY)
    assert result.new == 5 and result.already_seen == 0
    assert result.by_tier == TIERS and len(result.created) == 3
    assert any("1 个重复岗位" in warning for warning in result.warnings)


@pytest.mark.parametrize("step", ["append_timeline", "ensure_company_note"])
def test_a_retry_after_a_failure_between_the_writes_reuses_the_note(
    vault: Settings, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """The job note was written, then the next write failed: the job is not marked seen, and
    the retry finishes that note instead of writing `…-2.md` (even on a later day)."""
    items = scored_jobs(vault)
    original = getattr(vault_io, step)
    calls = {"n": 0}

    def fail_once(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            raise VaultError("磁盘已满。", why="test", fix="test")
        return original(*args, **kwargs)

    monkeypatch.setattr(vault_io, step, fail_once)
    before = job_files(vault)
    with DedupStore(vault.db_path) as store:
        first = ingest_scored(items, settings=vault, store=store, today=DAY)
    assert first.failed == [items[0].key] and not seen(vault, items[0].job)
    written = job_files(vault) - before
    assert len(written) == 3  # Contoso's note is on disk although its ingest failed
    later = DAY.replace(day=DAY.day + 1)
    with DedupStore(vault.db_path) as store:
        retry = ingest_scored(items, settings=vault, store=store, today=later)
    assert [c.key for c in retry.created] == [items[0].key] and retry.failed == []
    assert job_files(vault) - before == written  # no …-2.md
    note = vault.paths.root / (retry.scored[0].note_path or "")
    assert note.name in written
    text = note.read_text(encoding="utf-8")
    assert text.count("/scout 发现岗位") == 1 and "2026-12-19" in text
    company = (vault.paths.companies / "Contoso Payments.md").read_text(encoding="utf-8")
    assert f"[[{note.stem}|" in company
    assert seen(vault, items[0].job)


def user_note(vault: Settings, job: RawJob, **fields: Any) -> Path:
    """A job note the user made for ``job`` (like `vault new-job`, which marks nothing seen)."""
    note = JobNote(
        job_id=vault_io.make_job_id(
            job.company, job.title, DAY, vault_io.existing_job_ids(vault.paths)
        ),
        company=job.company,
        role=fields.pop("role", job.title),
        apply_url=fields.pop("apply_url", job.apply_url or job.url),
        source=fields.pop("source", "Manual"),
        tier=fields.pop("tier", Tier.C),
        discovered_date=DAY,
        **fields,
    )
    return vault_io.create_job_note(vault.paths, note, today=DAY)


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({}, id="new-job"),  # Manual, no match score
        pytest.param(
            {"status": JobStatus.APPLIED, "source": "LinkedIn", "match_score": 90}, id="applied"
        ),
        pytest.param({"source": "Referral", "match_score": 90}, id="other-source"),
        pytest.param({"source": "LinkedIn"}, id="no-score"),
    ],
)
def test_a_note_the_user_keeps_is_marked_seen_and_left_alone(
    vault: Settings, fields: dict[str, Any]
) -> None:
    """Only a Discovered note from the same source with a match score (what an interrupted
    ingest leaves) is reused; any other note for the posting is the user's own."""
    items = scored_jobs(vault)
    contoso = items[0]
    assert contoso.tier == Tier.A and contoso.job.source == "LinkedIn"
    path = user_note(vault, contoso.job, **fields)
    before = path.read_text(encoding="utf-8")
    job_id = vault_io.load_job(path).job_id
    with DedupStore(vault.db_path) as store:
        result = ingest_scored(items, settings=vault, store=store, today=DAY)
    assert result.tracked == {job_id: path}
    assert contoso.key not in {c.key for c in result.created}
    assert contoso.key not in {item.key for item in result.scored}
    assert path.read_text(encoding="utf-8") == before
    assert seen(vault, contoso.job) and result.marked_seen == len(items)


def contoso(vault: Settings) -> ScoredJob:
    item = scored_jobs(vault)[0]
    assert item.job.company == "Contoso Payments" and item.tier == Tier.A
    return item


@pytest.mark.parametrize(
    "fields",
    [
        # Repro A: your note has another URL than the posting
        pytest.param({"apply_url": "https://careers.contoso.example.com/req/1001"}, id="other-url"),
        pytest.param({"apply_url": None}, id="no-url"),  # `vault new-job` without --url
        pytest.param({"apply_url": None, "status": JobStatus.APPLIED}, id="no-url-applied"),
    ],
)
def test_the_same_company_and_title_is_the_same_job(
    vault: Settings, fields: dict[str, Any]
) -> None:
    """URL **or** company + title, as the dedupe of `scout run` and the seen store: a note of
    yours for the posting is tracked, never a second `…-2` note."""
    items = scored_jobs(vault)
    path = user_note(vault, contoso(vault).job, **fields)
    before = job_files(vault)
    with DedupStore(vault.db_path) as store:
        result = ingest_scored(items, settings=vault, store=store, today=DAY)
    assert list(result.tracked.values()) == [path]
    assert [c.tier for c in result.created] == [Tier.B, Tier.B]
    assert not any(name.endswith("-2.md") for name in job_files(vault) - before)


def test_a_posting_elsewhere_of_a_job_you_track_is_not_new(vault: Settings) -> None:
    """Repro B: the same company + title in another city, with another URL."""
    first = contoso(vault)
    path = user_note(vault, first.job, status=JobStatus.APPLIED)
    other = first.job.model_copy(
        update={
            "location": "Remote",
            "is_remote": True,
            "url": "https://www.example.com/jobs/contoso/7777",
            "apply_url": None,
        }
    )
    elsewhere = first.model_copy(update={"job": other, "key": other.key})
    with DedupStore(vault.db_path) as store:
        result = ingest_scored([elsewhere], settings=vault, store=store, today=DAY)
    assert result.created == [] and list(result.tracked.values()) == [path]


def test_a_url_seen_on_a_note_with_another_title_is_the_same_job(vault: Settings) -> None:
    first = contoso(vault)
    path = user_note(vault, first.job, role="Payments engineer (senior)")
    with DedupStore(vault.db_path) as store:
        result = ingest_scored([first], settings=vault, store=store, today=DAY)
    assert result.created == [] and list(result.tracked.values()) == [path]


def posting(item: ScoredJob, **job: Any) -> ScoredJob:
    """``item`` with its job changed (same scores and tier)."""
    other = item.job.model_copy(update=job)
    return item.model_copy(update={"job": other, "key": other.key})


def ingest_one(vault: Settings, *items: ScoredJob) -> Any:
    with DedupStore(vault.db_path) as store:
        return ingest_scored(list(items), settings=vault, store=store, today=DAY)


LEVER_ROOT = "https://jobs.lever.co/contoso"
CAREERS = "https://careers.contoso.example.com"
WORKDAY_ROOT = "https://contoso.wd5.myworkdayjobs.com/en-US/ContosoExternalCareerSite"
GREENHOUSE_JOB = "https://boards.greenhouse.io/contoso/jobs/4012345"
ORACLE_ROOT = (
    "https://ecqb.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/requisitions"
)
TALEO_ROOT = "https://contoso.taleo.net/careersection/2/jobsearch.ftl"
STAFF = {"title": "Staff Data Engineer, Risk", "url": "https://www.example.com/jobs/contoso/2002"}


@pytest.mark.parametrize(
    ("first_apply", "second_apply"),
    [
        pytest.param(LEVER_ROOT, LEVER_ROOT, id="lever-root"),
        # `ref=JR-…` is a tracking parameter: both are …/apply, a path root
        pytest.param(f"{CAREERS}/apply?ref=JR-1", f"{CAREERS}/apply?ref=JR-2", id="ref-tracking"),
        pytest.param(WORKDAY_ROOT, WORKDAY_ROOT, id="workday-site"),
        pytest.param(f"{CAREERS}/careers/current-openings", None, id="current-openings"),
        pytest.param(f"{CAREERS}/careers?location=98101", None, id="location-query"),
        pytest.param(
            "https://www.linkedin.com/jobs/search?geoId=103644278&keywords=engineer",
            None,
            id="linkedin-search",
        ),
        # an ID-bearing job page, but another title: another job
        pytest.param(GREENHOUSE_JOB, None, id="job-page-other-title"),
    ],
)
def test_two_jobs_behind_one_careers_url_are_two_notes(
    vault: Settings, first_apply: str, second_apply: str | None
) -> None:
    """Run 1 files one Contoso job; run 2 finds another Contoso title with the same careers
    page as apply URL: a new A note, never "tracked" under the first one."""
    first = posting(contoso(vault), apply_url=first_apply)
    assert len(ingest_one(vault, first).created) == 1
    second = posting(contoso(vault), apply_url=second_apply or first_apply, **STAFF)
    result = ingest_one(vault, second)
    assert [c.tier for c in result.created] == [Tier.A] and result.tracked == {}
    assert result.already_seen == result.in_vault == []
    roles = {vault_io.load_job(path).role for path in vault_io.iter_job_files(vault.paths)}
    assert {"Senior Backend Engineer, Payments", "Staff Data Engineer, Risk"} <= roles


@pytest.mark.parametrize(
    ("url", "page"),
    [
        (WORKDAY_ROOT, False),
        (f"{WORKDAY_ROOT}/job/Seattle-WA/Senior-Backend-Engineer_JR-1234", True),
        (LEVER_ROOT, False),
        (f"{CAREERS}/", False),
        (f"{CAREERS}/careers/current-openings", False),
        (f"{CAREERS}/careers?location=98101", False),
        (f"{CAREERS}/search?page=2&q=engineer&start=20&offset=10", False),
        ("https://www.linkedin.com/jobs/search?geoId=103644278&keywords=engineer", False),
        ("https://www.linkedin.com/jobs/search?currentJobId=3912345678", True),
        ("https://www.linkedin.com/jobs/view/3912345678", True),
        (GREENHOUSE_JOB, True),
        (f"{CAREERS}/jobs?gh_jid=4012345", True),
        ("https://www.example.com/viewjob?jk=fab23", True),
        (f"{CAREERS}/apply?ref=JR-1", False),
        ("https://jobs.example.com/contoso/1001/apply", True),
        (ORACLE_ROOT, False),
        (ORACLE_ROOT.replace("/requisitions", "/job/12345"), True),
        (TALEO_ROOT, False),
        (f"{CAREERS}/en-us/2/jobs", False),
        (f"{CAREERS}/careers/v2/search", False),
        (f"{CAREERS}/careers/v2", False),  # one or two digits are a site part, not an ID
        (f"{CAREERS}/en-us/2", False),
        (f"{CAREERS}/jobs?id=engineering", False),
        (f"{CAREERS}/jobs?id=4012345", True),
    ],
)
def test_a_job_page_names_one_job(url: str, page: bool) -> None:
    assert scout._job_page(url) is page


@pytest.mark.parametrize(
    ("first", "second", "close"),
    [
        ("Senior Backend Engineer, Payments", "Sr. Backend Eng., Payments", True),
        ("Senior Backend Engineer, Payments", "Payments engineer (senior)", True),
        ("SWE II, Platform", "Software Engineer II, Platform", True),
        ("Senior Backend Engineer, Payments", "Staff Data Engineer, Risk", False),
        ("Senior Backend Engineer, Payments", "Engineer", False),
        ("Engineering Mgr", "Engineering Manager, Payments", True),
        # siblings: each has a word the other lacks
        ("Senior Backend Engineer, Payments", "Senior Backend Engineer, Platform", False),
        ("Senior Software Engineer, Backend", "Senior Software Engineer, Frontend", False),
    ],
)
def test_close_titles(first: str, second: str, close: bool) -> None:
    assert scout._close_titles(first, second) is close


PLATFORM = {
    "title": "Senior Backend Engineer, Platform",
    "url": "https://www.example.com/jobs/contoso/2002",
}
SIBLING_URLS = [
    pytest.param(ORACLE_ROOT, id="oracle-root"),
    pytest.param(TALEO_ROOT, id="taleo-root"),
    pytest.param(f"{CAREERS}/en-us/2/jobs", id="en-us-2-jobs"),
    pytest.param(f"{CAREERS}/jobs?id=engineering", id="id-word"),
    pytest.param(GREENHOUSE_JOB, id="job-page"),  # even one ID page: siblings are two jobs
]


@pytest.mark.parametrize("url", SIBLING_URLS)
def test_a_sibling_title_behind_a_careers_url_is_its_own_job(vault: Settings, url: str) -> None:
    """Run 1 files 「…, Payments」; run 2 brings 「…, Platform」 behind the same URL: filed."""
    first = posting(contoso(vault), apply_url=url)
    assert len(ingest_one(vault, first).created) == 1
    result = ingest_one(vault, posting(contoso(vault), apply_url=url, **PLATFORM))
    assert [c.tier for c in result.created] == [Tier.A]
    assert result.tracked == {} and result.in_vault == [] and result.already_seen == []


@pytest.mark.parametrize("url", SIBLING_URLS)
def test_a_sibling_title_is_not_your_note(vault: Settings, url: str) -> None:
    path = user_note(vault, contoso(vault).job, status=JobStatus.APPLIED, apply_url=url)
    result = ingest_one(vault, posting(contoso(vault), apply_url=url, **PLATFORM))
    assert len(result.created) == 1 and result.tracked == {}
    assert result.created[0].path != path


def test_a_close_title_at_a_careers_site_root_is_still_a_new_job(vault: Settings) -> None:
    first = posting(contoso(vault), apply_url=WORKDAY_ROOT)
    assert len(ingest_one(vault, first).created) == 1
    close = posting(first, title="Senior Backend Engineer, Payments Platform", url=STAFF["url"])
    result = ingest_one(vault, close)
    assert len(result.created) == 1 and result.tracked == {}


def test_a_careers_homepage_on_your_note_ties_no_posting_to_it(vault: Settings) -> None:
    path = user_note(vault, contoso(vault).job, role="Payments engineer", apply_url=f"{CAREERS}/")
    result = ingest_one(vault, posting(contoso(vault), apply_url=f"{CAREERS}/"))
    assert len(result.created) == 1 and result.tracked == {}
    assert result.created[0].path != path


def test_a_job_page_of_another_company_is_not_your_note(vault: Settings) -> None:
    first = contoso(vault)
    user_note(vault, first.job, role="Payments engineer (senior)")  # the posting's job page
    result = ingest_one(vault, posting(first, company="Fabrikam Cloud"))
    assert len(result.created) == 1 and result.tracked == {}


@pytest.mark.parametrize(
    ("title", "tracked"),
    [("Senior Backend Engineer, Payments", True), (STAFF["title"], False)],
)
def test_a_job_page_on_a_note_for_a_shorter_company_name(
    vault: Settings, title: str, tracked: bool
) -> None:
    """Your note says 「Contoso」, the posting 「Contoso Payments」: the same job page and a close
    title are the same job; another title behind that page is not."""
    mine = posting(contoso(vault), company="Contoso", apply_url=GREENHOUSE_JOB).job
    path = user_note(vault, mine)
    result = ingest_one(vault, posting(contoso(vault), apply_url=GREENHOUSE_JOB, title=title))
    if tracked:
        assert result.created == [] and list(result.tracked.values()) == [path]
    else:
        assert len(result.created) == 1 and result.tracked == {}


def test_a_url_two_postings_share_in_one_batch_is_a_listing(vault: Settings) -> None:
    """A job page that two different Contoso jobs of one batch both carry names no single job:
    neither is filed under the note of yours that has it."""
    url = f"{CAREERS}/jobs?gh_jid=4012345"
    user_note(vault, contoso(vault).job, role="Payments engineer (senior)", apply_url=url)
    first = posting(contoso(vault), apply_url=url)
    second = posting(contoso(vault), apply_url=url, **STAFF)
    result = ingest_one(vault, first, second)
    assert len(result.created) == 2 and result.tracked == {}


def test_sr_and_senior_in_one_batch_are_one_job(vault: Settings) -> None:
    """「Sr.」 and 「Senior」 behind one job page are the same job, not a listing: both postings
    go to your note (`fingerprint` itself is unchanged: the seen store depends on it)."""
    path = user_note(vault, contoso(vault).job, apply_url=GREENHOUSE_JOB)
    senior = posting(contoso(vault), apply_url=GREENHOUSE_JOB)
    short = posting(senior, title="Sr. Backend Engineer, Payments", url=STAFF["url"])
    result = ingest_one(vault, senior, short)
    assert result.created == [] and list(result.tracked.values()) == [path]


def test_two_notes_behind_one_url_tie_no_posting(vault: Settings) -> None:
    """A job page that notes of different jobs carry (pasted twice by mistake) is not used."""
    url = f"{CAREERS}/jobs?gh_jid=4012345"
    user_note(vault, contoso(vault).job, role="Payments engineer (senior)", apply_url=url)
    user_note(vault, contoso(vault).job, role="Risk engineer", apply_url=url)
    result = ingest_one(vault, posting(contoso(vault), url=url, apply_url=None))
    assert len(result.created) == 1 and result.tracked == {}


def test_notes_filed_before_a_lost_seen_store_are_not_filed_again(vault: Settings) -> None:
    """The seen DB is gone (deleted, another machine): the finished /scout notes count as seen,
    are left alone (no second timeline entry), and nothing is 新增 or tracked."""
    items = scored_jobs(vault)
    first = ingest_one(vault, *items)
    assert len(first.created) == 3
    jobs = vault.paths.jobs
    before = {path.name: path.read_text(encoding="utf-8") for path in jobs.glob("*.md")}
    vault.db_path.unlink()
    later = DAY.replace(day=DAY.day + 1)
    with DedupStore(vault.db_path) as store:
        again = ingest_scored(items, settings=vault, store=store, today=later)
    assert again.created == [] and again.tracked == {} and again.failed == []
    assert sorted(again.in_vault) == sorted(c.key for c in first.created)
    assert again.already_seen == []  # the seen store knew none of them
    after = {path.name: path.read_text(encoding="utf-8") for path in jobs.glob("*.md")}
    assert after == before  # no …-2.md, no second timeline line
    assert all(seen(vault, item.job) for item in items)
    with DedupStore(vault.db_path) as store:
        third = ingest_scored(items, settings=vault, store=store, today=later)
    assert len(third.already_seen) == len(items)  # now by the seen store itself


@pytest.mark.parametrize("tier", [Tier.SKIP, Tier.C])
def test_a_scout_note_you_moved_to_another_tier_is_yours(vault: Settings, tier: Tier) -> None:
    """A Discovered scout note set to C / Skip by hand is not re-filed as 新增 A when the seen
    state is lost: it is tracked like any note of yours."""
    first = contoso(vault)
    path = user_note(vault, first.job, source="LinkedIn", match_score=100, tier=tier)
    with DedupStore(vault.db_path) as store:
        result = ingest_scored([first], settings=vault, store=store, today=DAY)
    assert result.created == [] and list(result.tracked.values()) == [path]


def test_a_c_job_with_a_note_of_yours_is_left_out_too(vault: Settings) -> None:
    items = scored_jobs(vault)
    proseware = next(item for item in items if item.tier == Tier.C)
    path = user_note(vault, proseware.job, status=JobStatus.APPLIED)
    with DedupStore(vault.db_path) as store:
        result = ingest_scored(items, settings=vault, store=store, today=DAY)
    assert list(result.tracked.values()) == [path]
    assert proseware.key not in {item.key for item in result.scored}


def test_notes_that_fail_to_file_are_counted(
    vault: Settings, readonly_folder: Callable[[Path], AbstractContextManager[None]]
) -> None:
    """A read-only 03_Companies: each A/B job note is written but its company note is not. All
    are counted in `failed` / `incomplete`, not marked seen, and the retry finishes them."""
    before = job_files(vault)
    report = score_file(vault, raw_file(vault), backend="claude", today=DAY)
    write_scores(report)
    with readonly_folder(vault.paths.companies):
        result = ingest_packet(vault, packet=at(report, report.packet_path), today=DAY)
    assert result.failed == result.incomplete == 3 and result.created == []
    assert result.by_tier == {"A": 0, "B": 0, "C": 1, "Skip": 1}
    written = job_files(vault) - before
    assert len(written) == 3  # the job notes are on disk: the text says so
    half = [w for w in result.warnings if "的岗位笔记已写入 `02_Jobs/" in w]
    assert len(half) == 3 and all("，公司笔记没写成：" in w for w in half)
    assert not any(w.startswith("没有为「") for w in result.warnings)
    retry = ingest_packet(vault, packet=at(report, report.packet_path), today=DAY)
    assert retry.failed == 0 and len(retry.created) == 3  # the same notes, finished
    assert job_files(vault) - before == written  # no …-2.md
    for name in written:
        text = (vault.paths.jobs / name).read_text(encoding="utf-8")
        assert text.count("/scout 发现岗位") == 1  # the timeline entry is not repeated
    assert len(retry.companies_created) == 3


def test_a_note_that_was_never_written_is_not_called_half_written(
    vault: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_note(*_args: Any, **_kwargs: Any) -> Any:
        raise VaultError("磁盘已满。", why="test", fix="test")

    monkeypatch.setattr(vault_io, "create_job_note", no_note)
    with DedupStore(vault.db_path) as store:
        result = ingest_scored(scored_jobs(vault), settings=vault, store=store, today=DAY)
    assert len(result.failed) == 3 and result.incomplete == []
    assert all(w.startswith("没有为「") for w in result.warnings)
    assert scout.failed_text(3, 0) == "3 个 A/B 岗位没能建笔记"
    assert scout.failed_text(3, 3) == "3 个 A/B 岗位的笔记没写完"
    assert scout.failed_text(3, 1) == "3 个 A/B 岗位的笔记没建成或没写完"


def test_scout_run_refuses_the_example_preferences(vault: Settings) -> None:
    """Untouched example preferences (a fictional candidate's searches) are never scraped."""
    profile = vault.paths.job_preferences.parent
    shutil.copyfile(profile / "Job_Preferences.example.md", vault.paths.job_preferences)
    fake = FakeJobspy()
    for dry_run in (False, True):
        with pytest.raises(LandedError) as info:
            run_scout(vault, scrape_fn=fake, dry_run=dry_run, today=DAY)
        assert info.value.code == scout.EXAMPLE_PREFERENCES
    assert fake.calls == []  # refused before any request
    err = info.value
    assert err.what == "`Job_Preferences.md` 仍用示例的关键词和城市（虚构候选人），没有抓取新岗位。"
    assert "01_Profile_Base/Job_Preferences.md" in err.fix and "landed doctor" in err.fix
    assert not vault.db_path.exists()
    # a recorded fixture scrapes nothing: still allowed (the offline demo and the e2e test)
    assert run_scout(vault, fixture=FIXTURE, today=DAY).new == 5


def example_preferences(vault: Settings) -> tuple[Path, str]:
    profile = vault.paths.job_preferences.parent
    return vault.paths.job_preferences, (profile / "Job_Preferences.example.md").read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize(
    "edit",
    [
        pytest.param(lambda text: text.replace("\n", "\n# 我的偏好\n", 1), id="comment-line"),
        pytest.param(lambda text: text.replace("hours_old: 72", "hours_old: 24"), id="one-field"),
        pytest.param(
            lambda text: text.replace('["Seattle, WA", "Remote"]', '["remote", "seattle, wa"]'),
            id="reordered-cities",
        ),
        pytest.param(
            lambda text: text.replace("优先支付", "只看支付") + "\n联系：alex@example.com\n",
            id="notes",
        ),
        pytest.param(
            lambda text: text.replace("needs_sponsorship: true", "needs_sponsorship: false"),
            id="visa-only",
        ),
        pytest.param(
            lambda text: text.replace('"Remote"]', '"Ｒｅｍｏｔｅ"]'), id="fullwidth-city"
        ),
        pytest.param(
            lambda text: text.replace('"backend engineer"', '"backend\u200b engineer"'),
            id="zero-width-space",
        ),
    ],
)
def test_the_example_searches_are_refused_whatever_else_changed(vault: Settings, edit: Any) -> None:
    """The example is told by what it searches for (keywords, cities, visa), not its text."""
    path, example = example_preferences(vault)
    edited = edit(example)
    assert edited != example
    path.write_text(edited, encoding="utf-8")
    fake = FakeJobspy()
    with pytest.raises(LandedError) as info:
        run_scout(vault, scrape_fn=fake, today=DAY)
    assert info.value.code == scout.EXAMPLE_PREFERENCES and fake.calls == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('"distributed systems engineer"', '"platform engineer"'),
        ('["Seattle, WA", "Remote"]', '["Austin, TX"]'),
    ],
    ids=["keyword", "cities"],
)
def test_own_searches_are_scraped(vault: Settings, old: str, new: str) -> None:
    path, example = example_preferences(vault)
    assert example.count(old) == 1
    path.write_text(example.replace(old, new), encoding="utf-8")
    scout.require_own_preferences(vault)  # no error


def test_an_edited_vault_example_copied_with_doctors_fix_is_accepted(
    vault: Settings, landed_home: Path
) -> None:
    """The vault's Job_Preferences.example.md is the one prefs file a new user sees: edit it,
    run doctor's `cp -n`, and those are the user's searches. The fictional candidate is the one
    in `vault_template`."""
    template = landed_home / "vault_template" / "01_Profile_Base"
    template.mkdir(parents=True)
    profile = vault.paths.job_preferences.parent
    example = profile / "Job_Preferences.example.md"
    shutil.copyfile(example, template / example.name)
    example.write_text(
        example.read_text(encoding="utf-8").replace('"Seattle, WA", ', '"Austin, TX", '),
        encoding="utf-8",
    )
    vault.paths.job_preferences.unlink()
    command = doctor.copy_example_command(vault.paths.job_preferences)
    assert command is not None and str(example.name) in command
    shutil.copyfile(example, vault.paths.job_preferences)  # what that `cp -n` does
    scout.require_own_preferences(vault)  # accepted
    shutil.copyfile(template / example.name, vault.paths.job_preferences)
    with pytest.raises(LandedError) as info:  # the template's searches are still refused
        scout.require_own_preferences(vault)
    assert info.value.code == scout.EXAMPLE_PREFERENCES


def test_broken_preferences_are_not_called_the_example(vault: Settings) -> None:
    """A YAML mistake is reported by load_preferences (exit 4), not as example content."""
    path, example = example_preferences(vault)
    path.write_text(example.replace("keywords: [", "keywords: [[", 1), encoding="utf-8")
    scout.require_own_preferences(vault)
    with pytest.raises(SchemaValidationError):
        run_scout(vault, scrape_fn=FakeJobspy(), today=DAY)


def test_missing_scores_file_says_to_score_with_claude_first(vault: Settings) -> None:
    report = score_file(vault, raw_file(vault), backend="claude", today=DAY)
    with pytest.raises(LandedError) as info:
        ingest_packet(vault, packet=at(report, report.packet_path), today=DAY)
    err = info.value
    assert err.code == "file_not_found" and "评分文件" in err.what
    assert "Claude Code" in err.why and "Claude Code" in err.fix
    assert f"`{report.scores_path}`" in err.fix
    assert "landed scout ingest --packet .landed/scout/2026-12-19_packet.json" in err.fix
    assert "都在 `vault/.landed/scout/` 下" not in err.fix
