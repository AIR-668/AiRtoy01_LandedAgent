"""Tests for the morning briefing (`landed_agent.briefing`): build, preserve, run, notify.

Everything runs on a copy of `vault_template` with fakes for Gmail / scout / prep / the notifier;
the real `sync_gmail` and `run_scout` run against the recorded fixtures (no network).
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import sys
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

from landed_agent import board, briefing, doctor, notifier, search_client, vault_io
from landed_agent.briefing import BriefRunners, StepResult, build_briefing, run_morning_brief
from landed_agent.config import Settings, VaultPaths, get_settings, reset_settings_cache
from landed_agent.email_sync import (
    PENDING_SECTION,
    PendingItem,
    SyncReport,
    sync_gmail,
    write_pending,
)
from landed_agent.errors import (
    ConfirmationRequired,
    ExternalServiceError,
    MissingCredentialError,
    VaultError,
)
from landed_agent.gmail_client import FixtureReader, load_messages
from landed_agent.llm import UsageLedger
from landed_agent.prep_builder import PrepReport
from landed_agent.schemas import JobNote
from landed_agent.scout import ScoutReport, run_scout
from tests.scout_support import FakeJobspy

REPO = Path(__file__).resolve().parents[1]
TEMPLATE = REPO / "vault_template"
GMAIL_FIXTURE = REPO / "tests" / "fixtures" / "gmail" / "messages.json"
SCOUT_FIXTURE = REPO / "tests" / "fixtures" / "scout" / "jobspy_rows.json"
TODAY = date(2026, 12, 19)
FABRIKAM = "fabrikam-ai-senior-software-engineer-ml-platform-20261208"
WOODGROVE = "woodgrove-bank-senior-software-engineer-core-banking-20261215"
GLOBEX = "globex-logistics-backend-engineer-routing-platform-20261211"
TEMPLATE_TASKS = [
    "- [ ] Woodgrove Bank：签证担保政策不明，确认后再点击投递",
    "- [ ] Litware Cloud：是否值得为 C 档岗位定制简历",
    "- [ ] Fabrikam AI：电话面试前补充 `Ray` 经验的如实说法",
]


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """A copy of vault_template (with Job_Preferences.md for scout); the DB lives next to it."""
    root = tmp_path / "vault"
    shutil.copytree(TEMPLATE, root)
    profile = root / "01_Profile_Base"
    shutil.copyfile(profile / "Job_Preferences.example.md", profile / "Job_Preferences.md")
    shutil.copyfile(profile / "Master_Resume.example.md", profile / "Master_Resume.md")
    monkeypatch.setenv("LANDED_VAULT_PATH", str(root))
    monkeypatch.setenv("LANDED_DB_PATH", str(tmp_path / "landed.db"))
    reset_settings_cache()
    return get_settings()


def now(settings: Settings, hour: int = 8, minute: int = 2) -> datetime:
    return datetime(2026, 12, 19, hour, minute, tzinfo=settings.tz)


def build(settings: Settings, **kwargs: Any) -> briefing.Briefing:
    kwargs.setdefault("now", now(settings))
    return build_briefing(settings, today=TODAY, **kwargs)


def path_of(settings: Settings) -> Path:
    return briefing.briefing_path(settings.paths, TODAY)


def text_of(settings: Settings) -> str:
    return path_of(settings).read_text(encoding="utf-8")


def section(settings: Settings, title: str) -> str:
    found = vault_io.get_section(text_of(settings), title)
    assert found is not None, title
    return found


def h2_titles(text: str) -> list[str]:
    return re.findall(r"^## (.+)$", text, flags=re.MULTILINE)


def edit_job(settings: Settings, stem_prefix: str, **changes: Any) -> Path:
    path = next(settings.paths.jobs.glob(f"{stem_prefix}*.md"))
    note = vault_io.read_note(path)
    note.metadata.update(changes)
    vault_io.write_note(note)
    return path


def gmail_runner(settings: Settings, day: date, dry_run: bool) -> SyncReport:
    reader = FixtureReader(load_messages(GMAIL_FIXTURE))
    return sync_gmail(settings, reader=reader, today=day, dry_run=dry_run, use_llm=False)


def scout_runner(settings: Settings, day: date, dry_run: bool) -> ScoutReport:
    return run_scout(
        settings,
        fixture=SCOUT_FIXTURE,
        backend="claude",
        today=day,
        dry_run=dry_run,
        sleep=lambda _s: None,
    )


class Recorder:
    """Fake prep + notifier that record their calls."""

    def __init__(self) -> None:
        self.prep_calls: list[tuple[str, str | None, date | None]] = []
        self.sent: list[notifier.Notification] = []
        self.prep_outcome: dict[str, Exception] = {}

    def prep(
        self, settings: Settings, ref: str, stage: str | None, when: date | None, day: date
    ) -> PrepReport:
        self.prep_calls.append((ref, stage, when))
        if ref in self.prep_outcome:
            raise self.prep_outcome[ref]
        return PrepReport(
            vault=str(settings.paths.root),
            path=f"04_Interviews/{when}_{ref[:8]}_{stage}_Prep.md",
            prep_doc=f"[[04_Interviews/{when}_{ref[:8]}_{stage}_Prep]]",
            created=True,
            company=ref.split("-", maxsplit=1)[0].title(),
            job_id=ref,
            stage=stage or "Screen",
            generated=day,
        )

    def send(
        self, notification: notifier.Notification, settings: Settings
    ) -> list[notifier.ChannelResult]:
        self.sent.append(notification)
        return [notifier.ChannelResult(channel="slack", ok=True, status="sent", attempts=1)]


def runners(recorder: Recorder, **overrides: Callable[..., Any]) -> BriefRunners:
    base: dict[str, Callable[..., Any]] = {
        "gmail": gmail_runner,
        "scout": scout_runner,
        "prep": recorder.prep,
        "send": recorder.send,
    }
    base.update(overrides)
    return BriefRunners(**base)


def table_cells(row: str) -> list[str]:
    """Cells of a Markdown table row, splitting only on unescaped pipes."""
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", row.strip())[1:-1]]


def when_cell(day: str, relative: str) -> str:
    """A countdown-table date cell: date and countdown as two unbreakable parts."""
    return f'<span class="ld-nowrap">{day}</span><span class="ld-nowrap">（{relative}）</span>'


# ── build: content ─────────────────────────────────────────────────────────────────────────


def test_build_on_the_example_vault(env: Settings) -> None:
    result = build(env)
    assert result.written and result.path == path_of(env)
    text = text_of(env)
    assert result.markdown.encode("utf-8") == result.path.read_bytes()
    note = vault_io.read_note(result.path)
    assert note.metadata["type"] == "briefing" and note.metadata["date"] == TODAY
    assert note.metadata["cssclasses"] == ["landed-note", "landed-briefing"]
    assert note.metadata["generated"] == "2026-12-19 08:02"
    assert note.metadata["deadlines_7d"] == 2 and note.metadata["pending"] == 3
    assert re.fullmatch(r"[0-9a-f]{16}", note.metadata["landed_hash"])
    assert "# ☀️ 晨报 · 2026-12-19" in text
    assert h2_titles(text) == [
        "新岗位",
        "状态变化",
        "今日截止",
        "面试倒计时",
        PENDING_SECTION,
        "昨日 LLM 花费",
        "运行记录",
        "我的笔记",
    ]
    assert result.headline == "7 天内 2 项截止或面试，待人工确认 3 项"
    assert result.title == "☀️ 晨报：7 天内 2 项截止或面试，待人工确认 3 项"
    assert result.level == "info"
    # Fixed priority: deadlines, (failed steps), 待人工确认, (prep), changes, then C-only new jobs.
    assert result.summary_lines == [
        "Fabrikam AI · 电话面试 2026-12-22（还剩 3 天）",
        "Tailspin Payments · OA 截止 2026-12-24（还剩 5 天）",
        "待人工确认 3 项：需要你决定",
        "状态变化：Fabrikam AI → 初面",
        "新岗位 1 个：C 1",
    ]
    assert result.notify_lines == result.summary_lines
    assert result.counts["new_jobs"] == 1 and isinstance(result.counts["pending"], int)
    assert result.llm_cost_yesterday == 0.0
    summary = text.split("## ", 1)[0]
    assert "> [!summary] 今日重点\n> **7 天内 2 项截止或面试，待人工确认 3 项**" in summary
    assert "> - [[#待人工确认|待人工确认 3 项：需要你决定]]" in summary
    assert "> 更新于 2026-12-19 08:02" in summary and "[!danger]" not in summary
    assert "[[📋 投递进度看板|投递进度看板]]" in summary
    new = section(env, "新岗位")
    assert new.startswith("新岗位 1 个（C 1），没有 A / B 岗位。")
    assert "C 级：[[2026-12-19_Litware-Cloud_Software-Engineer-II-Storage-Services|" in new
    changes = section(env, "状态变化")
    assert "📤 已投递 Applied → 📞 初面 Screen" in changes and "Tailspin" not in changes
    assert section(env, "今日截止").startswith("今天没有截止事项。7 天内还有 2 项")
    rows = [r for r in section(env, "面试倒计时").splitlines() if r.startswith("| ")]
    assert table_cells(rows[0]) == ["截止/面试日", "岗位", "事项", "状态", "备战手册"]
    assert table_cells(rows[2]) == [
        f"**{when_cell('2026-12-22', '还剩 3 天')}**",
        "[[2026-12-08_Fabrikam-AI_Senior-Software-Engineer-ML-Platform\\|"
        "Fabrikam AI · Senior Software Engineer, ML Platform]]",
        "电话面试",
        "📞 初面 Screen",
        "待生成",
    ]
    assert table_cells(rows[3])[0] == when_cell("2026-12-24", "还剩 5 天")
    assert table_cells(rows[3])[-1] == "[[2026-12-24_Tailspin-Payments_OA_Prep\\|备战手册]]"
    assert [r for r in section(env, PENDING_SECTION).splitlines() if r.strip()] == TEMPLATE_TASKS
    assert "没有 LLM 调用" in section(env, "昨日 LLM 花费")
    assert "只根据 vault 生成" in section(env, "运行记录")
    assert "原样保留" in section(env, "我的笔记")


def test_template_example_briefing_is_generated_output(env: Settings) -> None:
    """The example in vault_template carries a valid hash: rebuilding it needs no backup."""
    meta = vault_io.read_note(path_of(env)).metadata
    assert isinstance(meta.get("landed_hash"), str)
    assert build(env).backup_path is None


def test_rebuild_keeps_pending_my_notes_and_user_sections(env: Settings) -> None:
    build(env)
    text = text_of(env)
    text = text.replace("- [ ] Litware Cloud", "- [x] Litware Cloud")
    text = text.replace(
        "## 今日截止", "## 面试复盘\n\n今天和 Fabrikam 的招聘官聊得不错。\n\n## 今日截止", 1
    )
    text = text.replace("（在这里写今天的计划", "上午刷 2 道题。\n\n（在这里写今天的计划")
    text += "\n## 杂记\n\n- 记得给推荐人发感谢信\n"
    path_of(env).write_text(text, encoding="utf-8")
    pending_before = section(env, PENDING_SECTION)
    again = build(env, now=now(env, 9, 30))
    assert again.backup_path is None
    after = text_of(env)
    assert section(env, PENDING_SECTION) == pending_before
    assert "- [x] Litware Cloud" in after
    assert "上午刷 2 道题。" in section(env, "我的笔记")
    assert section(env, "杂记").strip() == "- 记得给推荐人发感谢信"
    titles = h2_titles(after)
    assert titles.index("面试复盘") == titles.index("状态变化") + 1
    assert titles[-2:] == ["我的笔记", "杂记"]
    assert "> 更新于 2026-12-19 09:30" in after
    assert after.count("## 面试复盘") == 1 and after.count("## 我的笔记") == 1


def test_hand_edited_generated_text_is_backed_up(env: Settings) -> None:
    build(env)
    edited = text_of(env).replace("没有 A / B 岗位", "我改过这里")
    path_of(env).write_text(edited, encoding="utf-8")
    result = build(env, now=now(env, 9, 0))
    assert result.backup_path is not None
    assert result.backup_path.parent == env.paths.state_dir / "brief" / "backup"
    assert result.backup_path.name == "2026-12-19_Briefing.20261219-090000.md"
    assert result.backup_path.read_text(encoding="utf-8") == edited
    assert "我改过这里" not in text_of(env)
    second = build(env, now=now(env, 9, 0))  # nothing edited since: no second backup
    assert second.backup_path is None


def test_unknown_briefing_without_hash_is_backed_up(env: Settings) -> None:
    path_of(env).write_text("# 我自己的晨报\n\n随手记了点东西\n", encoding="utf-8")
    result = build(env)
    assert result.backup_path is not None
    assert "随手记了点东西" in result.backup_path.read_text(encoding="utf-8")


def test_broken_frontmatter_is_rebuilt_and_backed_up(env: Settings) -> None:
    text = text_of(env).replace("type: briefing", "type: [briefing", 1)
    path_of(env).write_text(text, encoding="utf-8")
    result = build(env)
    assert result.backup_path is not None
    assert vault_io.read_note(path_of(env)).metadata["type"] == "briefing"
    assert [r for r in section(env, PENDING_SECTION).splitlines() if r.strip()] == TEMPLATE_TASKS


def test_gmail_pending_items_survive_and_replace_the_empty_hint(env: Settings) -> None:
    path_of(env).unlink()
    build(env)
    assert "<!-- landed:brief:empty -->" in section(env, PENDING_SECTION)
    item = PendingItem(
        message_id="m-test-1",
        date=TODAY,
        sender_domain="mail.example",
        subject="Hello",
        category="other",
        confidence=0.3,
        reason="分类把握不足（30%）",
    )
    write_pending(env.paths, TODAY, [item])
    result = build(env, now=now(env, 10))
    assert result.backup_path is None  # write_pending only touched 待人工确认
    pending = section(env, PENDING_SECTION)
    assert "<!-- landed:gmail:m-test-1 -->" in pending
    assert "landed:brief:empty" not in pending
    assert result.counts["pending"] == 1


def test_briefing_created_by_gmail_sync_is_adopted(env: Settings) -> None:
    path_of(env).unlink()
    item = PendingItem(
        message_id="m-test-2",
        date=TODAY,
        sender_domain="mail.example",
        subject="Hi",
        category="other",
        confidence=0.2,
        reason="分类把握不足（20%）",
    )
    write_pending(env.paths, TODAY, [item])
    result = build(env)
    assert result.backup_path is None
    text = text_of(env)
    assert "# 晨报 · 2026-12-19" not in text and "# ☀️ 晨报 · 2026-12-19" in text
    assert "landed:gmail:m-test-2" in section(env, PENDING_SECTION)


def test_dry_build_writes_nothing(env: Settings) -> None:
    before = path_of(env).read_bytes()
    result = build(env, write=False)
    assert not result.written and result.backup_path is None
    assert path_of(env).read_bytes() == before
    assert result.markdown.splitlines()[:2] == ["---", "type: briefing"]


def test_overdue_and_due_today(env: Settings) -> None:
    edit_job(
        env, "2026-12-11_Globex", next_deadline=date(2026, 12, 17), next_deadline_label="补充材料"
    )
    edit_job(env, "2026-12-15_Woodgrove", next_deadline=TODAY)
    result = build(env)
    due = section(env, "今日截止")
    assert "> [!danger] 已逾期（1）" in due
    assert "补充材料 2026-12-17（已逾期 2 天） · 📤 已投递 Applied" in due
    assert "> [!warning] 今天截止（1）" in due and "截止 2026-12-19（今天） · " in due
    assert result.headline == "1 项已逾期，1 项今天截止"
    assert result.level == "warning" and result.title.startswith("⚠️ 晨报：")
    assert result.summary_lines[0] == "Globex Logistics · 补充材料 2026-12-17（已逾期 2 天）"


def test_ended_and_skip_jobs_are_not_counted(env: Settings) -> None:
    edit_job(env, "2026-12-08_Fabrikam", status="Rejected")
    edit_job(env, "2026-12-10_Tailspin", tier="Skip")
    result = build(env)
    assert result.headline == "待人工确认 3 项，新岗位 1 个"
    assert section(env, "面试倒计时") == (
        "未来 7 天没有截止或面试。"
        "去 [[📋 投递进度看板|投递进度看板]] 挑一个 A 级岗位运行 `/tailor`。"
    )


def test_offer_reply_deadline_is_kept(env: Settings) -> None:
    """Only Rejected / Ghosted lose their date: an Offer reply deadline is a real deadline."""
    edit_job(
        env,
        "2026-12-08_Fabrikam",
        status="Offer",
        next_deadline=date(2026, 12, 21),
        next_deadline_label="Offer 答复截止",
    )
    result = build(env)
    assert result.summary_lines[0] == "Fabrikam AI · Offer 答复截止 2026-12-21（还剩 2 天）"
    rows = [r for r in section(env, "面试倒计时").splitlines() if "Fabrikam" in r]
    assert table_cells(rows[0])[0] == f"**{when_cell('2026-12-21', '还剩 2 天')}**"
    assert table_cells(rows[0])[2:4] == ["Offer 答复截止", "🛬 已获 Offer"]
    edit_job(env, "2026-12-08_Fabrikam", next_deadline=date(2026, 12, 18))
    build(env)
    assert "Offer 答复截止 2026-12-18（已逾期 1 天）" in section(env, "今日截止")


def test_headline_names_pending_items_before_saying_nothing_is_urgent(env: Settings) -> None:
    for prefix in ("2026-12-08_Fabrikam", "2026-12-10_Tailspin"):
        edit_job(env, prefix, next_deadline=None)
    edit_job(env, "2026-12-19_Litware", discovered_date=date(2026, 12, 18))
    result = build(env)
    assert result.headline == "待人工确认 3 项"  # never "今天没有紧急事项" while items wait
    assert result.summary_lines[0] == "待人工确认 3 项：需要你决定"
    text = text_of(env).replace("- [ ] ", "- [x] ")
    path_of(env).write_text(text, encoding="utf-8")
    quiet = build(env)
    assert quiet.headline == "今天没有紧急事项"
    # A quiet day still gets 3 bullets, ending with a next step.
    assert quiet.summary_lines == [
        "状态变化：Fabrikam AI → 初面",
        "今天没有新岗位（岗位雷达没有运行）",
        "下一步：去投递进度看板挑一个 A 级岗位运行 /tailor",
    ]
    assert "> - 下一步：去 [[📋 投递进度看板|投递进度看板]] 挑一个 A 级岗位运行 `/tailor`" in (
        text_of(env)
    )
    assert section(env, "新岗位") == (
        "今天没有新岗位（岗位雷达今天没有运行）。想现在找，在 Claude Code 里运行 `/scout`。"
    )


def test_interviews_beyond_seven_days_are_listed(env: Settings) -> None:
    edit_job(env, "2026-12-08_Fabrikam", next_deadline=date(2027, 1, 6), next_deadline_label=None)
    build(env)
    rows = [r for r in section(env, "面试倒计时").splitlines() if "Fabrikam" in r]
    assert table_cells(rows[0])[:3] == [
        when_cell("2027-01-06", "还剩 18 天"),
        table_cells(rows[0])[1],
        "面试",
    ]


def test_top_new_jobs_table(env: Settings) -> None:
    for number in range(7):
        job = JobNote(
            job_id=f"contoso-swe-{number}-20261219",
            company="Contoso",
            role=f"SWE {number}",
            match_score=70 + number,
            tier="A" if number > 3 else "B",
            discovered_date=TODAY,
            location="Remote (US)",
        )
        vault_io.create_job_note(env.paths, job, today=TODAY)
    result = build(env, top_n=5)
    new = section(env, "新岗位")
    assert new.startswith("新岗位 8 个（A 3 · B 4 · C 1），A / B 按匹配分排序：")
    rows = [r for r in new.splitlines() if r.startswith("| ") and "Contoso" in r]
    assert len(rows) == 5
    assert table_cells(rows[0])[2:] == ["76", "🥇 A", "Remote (US)"]
    assert "另有 2 个 A / B 岗位" in new
    assert result.summary_lines[3] == "新岗位 8 个：A 3 · B 4 · C 1"
    assert result.counts["new_jobs"] == 8 and result.headline.endswith("待人工确认 3 项")


def test_untrusted_text_cannot_break_the_note(env: Settings) -> None:
    hostile = "Evil]] | `= this.file.name` #tag <%tp.date%> %%x%% 📅 2026-01-01 [[x]]"
    job = JobNote(
        job_id="acme-staff-20261219",
        company="Acme",
        role=f"Staff {hostile}",
        match_score=95,
        tier="A",
        status="OA",
        discovered_date=TODAY,
        location=f"Remote {hostile}",
        next_deadline=date(2026, 12, 21),
        next_deadline_label=f"OA {hostile}",
    )
    vault_io.create_job_note(env.paths, job, today=TODAY)
    build(env)
    for title in ("新岗位", "面试倒计时"):
        body = section(env, title)
        rows = [r for r in body.splitlines() if r.startswith("| ") and "Acme" in r]
        assert rows, title
        header = next(r for r in body.splitlines() if r.startswith("| "))
        for row in rows:
            cells = table_cells(row)
            assert len(cells) == len(table_cells(header))
            joined = "".join(cells)
            for bad in ("`", "<%", "%%", "#tag", "📅", "]] |"):
                assert bad not in joined, (bad, row)
            assert "](02_Jobs/2026-12-19_Acme_Staff-Evil-%60%3D-this.file.name%60" in joined
    summary = text_of(env).split("## ", 1)[0]
    assert "`" not in summary.split("更新于")[0]


# ── LLM cost (read-only) ───────────────────────────────────────────────────────────────────


def ledger(settings: Settings) -> Path:
    db_path = settings.db_path
    book = UsageLedger(db_path)
    rows = [
        (date(2026, 12, 18), "scout_scoring", 0.03, True),
        (date(2026, 12, 18), "scout_scoring", 0.0, False),
        (date(2026, 12, 18), "email_classify", 0.01, True),
        (date(2026, 12, 18), "custom_thing", 0.004, True),
        (date(2026, 12, 2), "scout_scoring", 1.3, True),
        (date(2026, 11, 30), "scout_scoring", 9.0, True),
    ]
    for day, purpose, cost, ok in rows:
        book.record(
            model="gpt-test",
            purpose=purpose,
            prompt_tokens=10,
            completion_tokens=5,
            cost_usd=cost,
            ok=ok,
            day=day,
        )
    return db_path


def test_costs_are_read_without_touching_the_database(env: Settings) -> None:
    db_path = ledger(env)
    for suffix in ("-wal", "-shm"):
        db_path.with_name(db_path.name + suffix).unlink(missing_ok=True)
    before = db_path.read_bytes()
    costs = briefing.read_costs(db_path, date(2026, 12, 18), today=TODAY, budget_usd=2.0)
    assert costs.total_usd == pytest.approx(0.044) and costs.calls == 4
    assert costs.failed_calls == 1 and costs.month_usd == pytest.approx(1.344)
    assert costs.by_purpose[0][0] == "scout_scoring"
    assert db_path.read_bytes() == before
    assert not db_path.with_name(db_path.name + "-wal").exists()
    build(env)
    cost = section(env, "昨日 LLM 花费")
    assert "合计 **$0.04**，4 次调用（失败 1 次）：岗位评分 $0.03（2 次）" in cost
    assert "邮件分类 $0.01（1 次）" in cost and "custom_thing" in cost
    assert "本月累计 $1.34（截至今天） · 每日预算 $2.00" in cost


def test_costs_through_an_open_wal(env: Settings) -> None:
    db_path = ledger(env)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        wal = db_path.with_name(db_path.name + "-wal")
        conn.execute("INSERT INTO llm_usage (ts, day, model, purpose, cost_usd) "
                     "VALUES ('t', '2026-12-18', 'm', 'star_match', 0.5)")  # fmt: skip
        conn.commit()
        assert wal.exists()
        costs = briefing.read_costs(db_path, date(2026, 12, 18), today=TODAY)
    assert costs.total_usd == pytest.approx(0.544)


def test_costs_degrade_gracefully(env: Settings, tmp_path: Path) -> None:
    missing = briefing.read_costs(tmp_path / "none.db", TODAY, today=TODAY)
    assert missing.total_usd == 0 and missing.error is None
    empty = tmp_path / "empty.db"
    empty.touch()
    assert briefing.read_costs(empty, TODAY, today=TODAY).error is None
    no_table = tmp_path / "other.db"
    with sqlite3.connect(no_table) as conn:
        conn.execute("CREATE TABLE x (a)")
    assert briefing.read_costs(no_table, TODAY, today=TODAY).error is None
    garbage = tmp_path / "garbage.db"
    garbage.write_bytes(b"not a database at all" * 100)
    assert briefing.read_costs(garbage, TODAY, today=TODAY).error == "DatabaseError"
    folder = tmp_path / "folder.db"
    folder.mkdir()
    assert briefing.read_costs(folder, TODAY, today=TODAY).error == "not_a_file"
    env.db_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(garbage, env.db_path)
    edit_job(env, "2026-12-19_Litware", discovered_date=date(2026, 12, 18))  # room for the cost
    result = build(env)
    cost = section(env, "昨日 LLM 花费")
    assert cost == (
        "- 花费未知：读不到 2026-12-18 的用量记录（DatabaseError）。"
        "运行 `landed doctor` 检查数据库。"
    )  # unknown is never $0.00, and no month line
    assert result.llm_cost_yesterday is None
    assert result.summary_lines[-1] == "昨日花费未知（读不到用量记录）"
    assert vault_io.read_note(path_of(env)).metadata["llm_cost_yesterday"] is None


def test_cost_line_only_when_spent_or_near_the_budget(env: Settings) -> None:
    ledger(env)  # $0.044 yesterday, daily budget $2.00: shown last, plainly
    result = build(env)
    assert result.summary_lines[-1] != "昨日花费 $0.04"  # 5 more urgent bullets win
    edit_job(env, "2026-12-19_Litware", discovered_date=date(2026, 12, 18))
    edit_job(env, "2026-12-08_Fabrikam", next_deadline=None)
    assert build(env).summary_lines[-1] == "昨日花费 $0.04"
    monkey = env.model_copy(update={"llm_daily_budget_usd": 0.05})
    assert build(monkey).summary_lines[-1] == "昨日花费 $0.04，接近每日预算 $0.05"
    over = env.model_copy(update={"llm_daily_budget_usd": 0.04})
    assert build(over).summary_lines[-1] == "昨日花费 $0.04，超过每日预算 $0.04"


# ── the morning run ────────────────────────────────────────────────────────────────────────


def test_full_morning_run_with_fixtures(env: Settings) -> None:
    rec = Recorder()
    rec.prep_outcome[WOODGROVE] = ConfirmationRequired(
        "已有 Claude 整理的备战手册。", fix="确认后加 `--force`。", code="curated_prep_exists"
    )
    rec.prep_outcome[GLOBEX] = MissingCredentialError(
        "没有配置搜索 Key。",
        fix="在 `.env` 里填 `TAVILY_API_KEY`。\n"
        "或加 `--fixture tests/fixtures/intel/x.json` 试跑。",
    )
    result = run_morning_brief(env, today=TODAY, now=now(env), runners=runners(rec))
    status = {step.name: step.status for step in result.steps}
    assert status == {
        "gmail": "ok",
        "scout": "attention",
        f"prep:{FABRIKAM}": "ok",
        f"prep:{GLOBEX}": "attention",  # a live interview without a prep doc: a warning
        f"prep:{WOODGROVE}": "skipped",
        "excel": "ok",
        "board": "ok",
    }
    assert [call[0] for call in rec.prep_calls] == [FABRIKAM, WOODGROVE, GLOBEX]
    assert rec.prep_calls[0][1:] == ("Screen", date(2026, 12, 22))
    assert result.new_interviews == [FABRIKAM, WOODGROVE, GLOBEX]
    assert result.prep_docs == ["04_Interviews/2026-12-22_fabrikam_Screen_Prep.md"]
    assert result.scout is not None and result.scout["unscored"] == 5
    assert result.scout["ingest_command"] == (
        "uv run landed --json scout ingest --packet .landed/scout/2026-12-19_packet.json"
    )
    assert result.notified and not result.dry_run and not result.headless
    note = rec.sent[0]
    assert note.title == result.briefing.title and len(note.title) <= notifier.TITLE_MAX
    assert note.url is not None and note.url.startswith("obsidian://open?vault=vault&file=")
    assert note.link_text == "打开今日晨报" and 3 <= len(note.lines) <= 5
    text = text_of(env)
    assert "> [!info] 待评分岗位（5）" in section(env, "新岗位")
    runs = section(env, "运行记录")
    assert "✅ **Gmail 同步** 08:02 · 扫描 13 封" in runs
    assert "**面试准备 · Woodgrove Bank** 08:02 · 已有人工整理的备战手册，没有覆盖" in runs
    # The fix names the real job (Stage 6 helper), never a placeholder or a test fixture.
    command = search_client.prep_fix(GLOBEX, *rec.prep_calls[2][1:])
    assert command == f"/prep {GLOBEX} --stage Onsite --date 2027-01-06"
    assert "⚠️ **面试准备 · Globex Logistics** 08:02 · 没有生成备战手册：没有配置搜索 Key。" in runs
    assert f"修复：在 Claude Code 里运行 `{command}`：它用 WebSearch 搜索" in runs
    assert "tests/fixtures" not in text and "<job_id>" not in runs
    globex = next(s for s in result.steps if s.name == f"prep:{GLOBEX}")
    assert briefing.step_level(globex) == "warning" and "tests/fixtures" not in (globex.fix or "")
    assert f"Globex Logistics 的备战手册没有生成：在 Claude Code 里运行 {command}" in (
        result.briefing.summary_lines
    )
    assert "Globex Logistics 的备战手册没有生成：运行 /prep（命令见晨报）" in note.lines
    assert "> [!question] 邮件待确认（5）" in section(env, PENDING_SECTION)
    assert all(task in text for task in TEMPLATE_TASKS)
    state = json.loads((env.paths.state_dir / "brief" / "2026-12-19_steps.json").read_text())
    assert [s["name"] for s in state["steps"]][:2] == ["gmail", "scout"]
    board_text = (env.paths.dashboard / "📋 投递进度看板.md").read_text(encoding="utf-8")
    assert board_text.count("- [ ]") == 6 + 1  # six jobs + the explanation card


def test_missing_gmail_token_is_a_skipped_step(env: Settings) -> None:
    rec = Recorder()
    real_gmail = runners(rec, gmail=briefing.BriefRunners().gmail)
    result = run_morning_brief(env, today=TODAY, now=now(env), runners=real_gmail)
    gmail = result.steps[0]
    assert (gmail.name, gmail.status, gmail.code) == ("gmail", "skipped", "missing_credential")
    assert gmail.fix is not None and "landed setup gmail" in gmail.fix
    assert result.steps[1].name == "scout" and result.steps[1].status == "attention"
    assert len(rec.sent[0].lines) == notifier.LINES_MAX
    runs = section(env, "运行记录")
    assert "ℹ️ **Gmail 同步** 08:02 · 已跳过：" in runs and "`landed setup gmail`" in runs


def test_example_preferences_skip_the_radar_with_a_warning(env: Settings) -> None:
    """`env` holds the untouched example Job_Preferences.md: the real radar refuses to scrape
    (nothing is requested), the step is a warning with the fix, the brief is still written."""
    rec = Recorder()
    fake = FakeJobspy()

    def real_scout(settings: Settings, day: date, dry_run: bool) -> ScoutReport:
        return run_scout(settings, today=day, dry_run=dry_run, scrape_fn=fake, backend="claude")

    result = run_morning_brief(
        env, today=TODAY, now=now(env), runners=runners(rec, scout=real_scout)
    )
    scout_step = next(step for step in result.steps if step.name == "scout")
    assert scout_step.status == "attention" and scout_step.code == "example_preferences"
    # the cause in landed doctor's words (doctor.example_reason)
    assert scout_step.summary == (
        "已跳过：Job_Preferences.md 仍用示例的关键词和城市（虚构候选人），没有抓取新岗位"
    )
    assert briefing.step_level(scout_step) == "warning"
    assert scout_step.fix is not None and "Job_Preferences.md" in scout_step.fix
    assert fake.calls == [] and result.scout is None
    assert result.briefing.written
    assert not briefing._scout_info(None, result.steps, env.paths).ran  # "没有运行", not "没找到"
    runs = section(env, "运行记录")
    assert "**岗位雷达** 08:02 · 已跳过：Job_Preferences.md 仍用示例的关键词和城市" in runs


def test_missing_preferences_skip_the_radar_like_doctor(env: Settings) -> None:
    """No Job_Preferences.md (setup.sh leaves it out): a warning, as in `landed doctor`, never a
    failed step; the fix is doctor's `cp -n` copy of the example, then edit it."""
    env.paths.job_preferences.unlink()
    fake = FakeJobspy()

    def real_scout(settings: Settings, day: date, dry_run: bool) -> ScoutReport:
        return run_scout(settings, today=day, dry_run=dry_run, scrape_fn=fake, backend="claude")

    result = run_morning_brief(
        env, today=TODAY, now=now(env), runners=runners(Recorder(), scout=real_scout)
    )
    step = next(step for step in result.steps if step.name == "scout")
    assert step.status == "attention" and briefing.step_level(step) == "warning"
    assert step.summary == "已跳过：未找到 Job_Preferences.md，没有抓取新岗位"
    command = doctor.copy_example_command(env.paths.job_preferences)
    prefix = "if (-not (Test-Path -LiteralPath " if sys.platform == "win32" else "cp -n "
    assert command is not None and command.startswith(prefix)
    assert briefing.fix_lines(step) == [
        f"复制示例（不覆盖已有文件）：`{command}`",
        "再把关键词和城市改成你自己的，然后运行 `landed doctor` 确认。",
    ]
    assert fake.calls == [] and step.data == {"not_run": True}
    assert not any(s.status == "failed" for s in result.steps)
    assert "**岗位雷达** 08:02 · 已跳过：未找到 Job_Preferences.md" in section(env, "运行记录")


HALF_WRITTEN = (
    "「Contoso Payments · Senior Backend Engineer, Payments」的岗位笔记已写入 "
    "`02_Jobs/2026-12-19_Contoso-Payments_Senior-Backend-Engineer-Payments.md`，"
    "公司笔记没写成：磁盘已满。"
)


@pytest.mark.parametrize(
    ("report", "summary"),
    [
        pytest.param(
            ScoutReport(new=2, tracked={"contoso-x": "02_Jobs/x.md"}, in_vault=1),
            "找到的 2 个岗位都已有你的笔记，没有改动",
            id="only-tracked",  # one of yours + one /scout filed before the seen DB was lost
        ),
        pytest.param(
            ScoutReport(
                new=3,
                scored=2,
                created=["tailspin-x"],
                by_tier={"A": 0, "B": 1, "C": 1, "Skip": 0},
                tracked={"contoso-x": "02_Jobs/x.md"},
            ),
            "评了 3 个没见过的岗位（B 1 · C 1），新建 1 篇岗位笔记；1 个已有你的笔记，没有改动",
            id="some-tracked",
        ),
    ],
)
def test_the_radar_says_when_postings_already_have_your_notes(
    report: ScoutReport, summary: str
) -> None:
    step = briefing._scout_step(report, "08:02")
    assert step.summary == summary and step.status == "ok"


def test_a_note_the_radar_could_not_finish_says_what_and_how_to_retry() -> None:
    report = ScoutReport(
        new=3,
        scored=2,
        created=["tailspin-x"],
        by_tier={"A": 0, "B": 1, "C": 1, "Skip": 0},
        failed=2,
        incomplete=2,
        warnings=[
            HALF_WRITTEN,
            HALF_WRITTEN.replace("Contoso", "Fabrikam"),
            "技能分只能参考搜索关键词。",
        ],
    )
    step = briefing._scout_step(report, "08:02")
    assert step.status == "attention"
    assert step.what == HALF_WRITTEN + "（另有 1 个同样没写成）"
    assert step.summary.endswith(f"；2 个 A/B 岗位的笔记没写完：{step.what}")
    assert step.fix == (
        "按上面的提示处理后重新运行 `landed scout run`，没写完的笔记会接着写完"
        "（明天的晨报也会重试）"
    )


def test_no_note_filed_is_said_without_zero_new_notes() -> None:
    never = "没有为「Contoso Payments · Senior Backend Engineer, Payments」创建笔记：磁盘已满。"
    report = ScoutReport(
        new=3, scored=1, by_tier={"A": 0, "B": 0, "C": 1, "Skip": 0}, failed=2, warnings=[never]
    )
    step = briefing._scout_step(report, "08:02")
    assert step.summary == f"评了 3 个没见过的岗位（C 1）；2 个 A/B 岗位没能建笔记：{never}"
    assert "新建 0" not in step.summary
    assert step.fix is not None and "没建成笔记的岗位会重试" in step.fix


def test_postings_the_seen_store_knew_are_not_called_your_notes() -> None:
    """`already_seen` (the seen store knew them; C / Skip have no note) is not 「已有你的笔记」."""
    step = briefing._scout_step(ScoutReport(new=2, already_seen=2), "08:02")
    assert "已有你的笔记" not in step.summary


def test_a_crashing_step_never_stops_the_others(env: Settings) -> None:
    rec = Recorder()

    def scout_crash(_s: Settings, _d: date, _dry: bool) -> ScoutReport:
        raise RuntimeError("token sk-" + "x" * 40 + " leaked?")

    def excel_fails(_v: VaultPaths, _d: date) -> Path:
        raise ExternalServiceError(
            "Excel 文件被占用。", fix="关闭 Excel 后运行 `landed export excel`。"
        )

    result = run_morning_brief(
        env,
        today=TODAY,
        now=now(env),
        runners=runners(rec, scout=scout_crash, excel=excel_fails),
    )
    by_name = {step.name: step for step in result.steps}
    assert by_name["scout"].status == "failed" and by_name["scout"].code == "unexpected_error"
    assert "sk-xxxx" not in (by_name["scout"].why or "")
    assert by_name["excel"].status == "failed" and by_name["board"].status == "ok"
    assert by_name["gmail"].status == "ok"
    assert result.briefing.level == "warning"
    assert result.briefing.title.startswith("⚠️ 晨报部分完成：")
    assert "2 步出错：岗位雷达、Excel 导出（见运行记录）" in result.briefing.summary_lines
    danger = text_of(env).split("## ", 1)[0]
    assert "> [!danger] 运行出错（2）" in danger
    assert (
        "**Excel 导出**：Excel 文件被占用。修复：关闭 Excel 后运行 `landed export excel`。"
        in danger
    )


def test_rebuild_keeps_this_mornings_results(env: Settings) -> None:
    rec = Recorder()
    first = run_morning_brief(env, today=TODAY, now=now(env), runners=runners(rec))
    assert first.scout is not None and not first.scout["scored"]
    scores = env.paths.root / first.scout["scores_path"]
    scores.write_text("{}", encoding="utf-8")
    second = run_morning_brief(
        env, steps=set(), notify=False, today=TODAY, now=now(env, 9, 0), runners=runners(rec)
    )
    by_name = {step.name: step for step in second.steps}
    assert by_name["gmail"].earlier and by_name["gmail"].status == "ok"
    assert by_name["scout"].earlier and by_name[f"prep:{FABRIKAM}"].earlier
    assert not by_name["excel"].earlier and by_name["excel"].at == "09:00"
    assert "prep" not in by_name
    assert second.scout is not None and second.scout["scored"] is True
    assert "Claude 已写好评分" in section(env, "新岗位")
    assert len(rec.sent) == 1 and not second.notified
    assert "08:02 · 扫描 13 封" in section(env, "运行记录")


def test_skipped_steps_without_earlier_results(env: Settings) -> None:
    rec = Recorder()
    result = run_morning_brief(env, steps={"prep"}, today=TODAY, now=now(env), runners=runners(rec))
    summaries = [(s.name, s.status, s.summary) for s in result.steps[:3]]
    assert summaries == [
        ("gmail", "skipped", "已跳过（--skip-gmail）"),
        ("scout", "skipped", "已跳过（--skip-scout）"),
        ("prep", "skipped", "没有新的 OA / 面试邀请"),
    ]
    assert result.scout is None and rec.prep_calls == []
    no_prep = run_morning_brief(env, steps=set(), today=TODAY, runners=runners(rec), notify=False)
    assert next(s for s in no_prep.steps if s.name == "prep").summary == "没有新的 OA / 面试邀请"


def test_dry_run_changes_nothing(env: Settings) -> None:
    rec = Recorder()
    root = env.paths.root
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    result = run_morning_brief(env, today=TODAY, now=now(env), dry_run=True, runners=runners(rec))
    after = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert after == before
    assert rec.sent == [] and rec.prep_calls == [] and not result.notified
    assert not result.briefing.written and result.dry_run
    assert "预览：会为 3 个新邀请生成备战手册" in result.briefing.markdown
    assert "（预览，尚未写入）" in result.briefing.markdown
    assert {s.name for s in result.steps} == {"gmail", "scout", "prep"}


def test_briefing_write_failure_sends_an_error_notification(
    env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = Recorder()

    def fail(*_a: Any, **_k: Any) -> briefing.Briefing:
        raise VaultError(
            "晨报写不进去。", why="磁盘满了。", fix="清理磁盘后运行 `landed brief run`。"
        )

    monkeypatch.setattr(briefing, "build_briefing", fail)
    with pytest.raises(VaultError) as caught:
        run_morning_brief(env, steps=set(), today=TODAY, runners=runners(rec))
    assert rec.sent[0].title == "❌ 晨报未完成：晨报写不进去" and rec.sent[0].level == "error"
    assert rec.sent[0].lines == [
        "发生了什么：晨报写不进去",
        "下一步：在终端运行 landed brief run 查看原因和修复方法",
    ]
    # The steps that ran are kept: in the error (terminal / --json) and in today's step log.
    names = [step["name"] for step in caught.value.details["steps"]]
    assert names == ["gmail", "scout", "prep", "excel", "board"]
    state = env.paths.state_dir / "brief" / "2026-12-19_steps.json"
    assert [s["name"] for s in json.loads(state.read_text(encoding="utf-8"))["steps"]] == names


def test_error_notification_never_carries_local_paths(env: Settings) -> None:
    root = env.paths.root
    err = VaultError(
        f"无法写入 `{root}/05_Daily_Briefings/2026-12-19_Briefing.md`：/Users/someone/x.md 只读",
        why=f"`{root}` 没有写权限。",
    )
    sent = briefing._error_notification(err, env.paths)
    text = " ".join([sent.title, *sent.lines])
    assert str(root) not in text and "/Users/" not in text and "05_Daily_Briefings" not in text
    assert "没有写权限" not in text  # why is not sent (it often names a folder)
    assert sent.lines[0] == "发生了什么：无法写入 （路径已隐藏）：（路径已隐藏） 只读"
    assert len(sent.title) <= notifier.TITLE_MAX
    keep = briefing._error_notification(VaultError("运行 /prep 或 A / B 时出错。"))
    assert keep.lines[0] == "发生了什么：运行 /prep 或 A / B 时出错"
    spaced = briefing._error_notification(
        VaultError("无法写入 `/Users/someone/My Vault/x.md`：/Users/a b/c.md 只读。")
    )
    assert spaced.lines[0] == "发生了什么：无法写入 （路径已隐藏）：（路径已隐藏） 只读"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Stage 9: an unquoted path with spaces no longer leaks its last word.
        ("无法打开 /Users/someone/My Vault", "无法打开 （路径已隐藏）"),
        ("无法打开 /Users/someone/My Vault 只读", "无法打开 （路径已隐藏） 只读"),
        ("无法打开 /Users/someone/My Vault，请检查", "无法打开 （路径已隐藏），请检查"),
        ("Cannot open /Users/someone/My Vault.", "Cannot open （路径已隐藏）."),
        ("文件 /Users/someone/Job Search 2026/tracker.xlsx 被占用", "文件 （路径已隐藏） 被占用"),
        ("/Users/someone/My Vault/x.md is read-only", "（路径已隐藏） is read-only"),
        ("~/My Vault 不存在", "（路径已隐藏） 不存在"),
        ("~/My Vault/05 Daily/x.md 不存在", "（路径已隐藏） 不存在"),
        ("/My Vault/x.md 只读", "（路径已隐藏） 只读"),
        ("C:\\Users\\someone\\My Docs\\x.md 只读", "（路径已隐藏） 只读"),
        ("vault/02_Jobs/My Note.md 损坏", "（路径已隐藏） 损坏"),
        (
            "[Errno 2] No such file: '/Users/someone/My Vault'",
            "[Errno 2] No such file: （路径已隐藏）",
        ),
        ('打不开 "/Users/someone/My  Vault/x.md"', "打不开 （路径已隐藏）"),
        # Not paths: unchanged.
        ("运行 /prep 或 A / B 时出错。", "运行 /prep 或 A / B 时出错。"),
        ("运行 /prep x 时出错", "运行 /prep x 时出错"),
        ("~ is the home folder", "~ is the home folder"),
        # "A/B" is hidden as before, but the words after it are not taken in.
        ("A/B testing failed", "（路径已隐藏） testing failed"),
    ],
)
def test_scrub_paths_hides_unquoted_paths_with_spaces(text: str, expected: str) -> None:
    assert briefing._scrub_paths(text) == expected
    assert "someone" not in briefing._scrub_paths(text)


def test_scrub_paths_limits() -> None:
    """Known limits: a spaced word in CJK after a folder stays visible (CJK ends a path)."""
    assert briefing._scrub_paths("/Users/someone/My 文档 只读") == "（路径已隐藏） 文档 只读"


def test_error_notification_title_fits_the_macos_subtitle(env: Settings) -> None:
    """The cause is shortened before a channel would cut it; macOS joins lines with 「；」."""
    err = VaultError("无法写入 `2026-12-19_Briefing.md`，原文件没有被修改。")
    sent = briefing._error_notification(err, env.paths)
    assert sent.title == "❌ 晨报未完成：无法写入晨报文件"  # the file named, not cut off
    assert len(sent.title) <= notifier.MACOS_SUBTITLE_MAX
    assert sent.lines[0] == "发生了什么：无法写入 2026-12-19_Briefing.md，原文件没有被修改"
    body = notifier.macos_command(sent)[-2]
    assert "。；" not in body and "；下一步：" in body


def test_error_notification_title_never_shows_the_path_placeholder(env: Settings) -> None:
    """A cause that only names a hidden path falls back to 「晨报没有写入」."""
    err = VaultError("无法写入 `/Users/someone/My Vault/05_Daily_Briefings/2026-12-19.md`")
    sent = briefing._error_notification(err, env.paths)
    assert sent.title == "❌ 晨报未完成：晨报没有写入"
    assert "（路径已隐藏）" in sent.lines[0] and "someone" not in " ".join(sent.lines)


def test_missing_vault_fails_once_before_any_step(env: Settings, tmp_path: Path) -> None:
    """One cause, one error: no step runs, no step list, one ❌ notification without paths."""
    missing = env.model_copy(update={"landed_vault_path": tmp_path / "nowhere"})
    assert not missing.paths.root.exists()
    rec = Recorder()

    def never(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("no step may run without a vault")

    fakes = runners(rec, gmail=never, scout=never, excel=never, board=never)
    with pytest.raises(VaultError) as caught:
        run_morning_brief(missing, today=TODAY, runners=fakes)
    # The same wording as every other vault command (vault_io), which is never changed here.
    with pytest.raises(VaultError) as plain:
        vault_io.scan_jobs(missing.paths)
    assert (caught.value.what, caught.value.why, caught.value.fix) == (
        plain.value.what,
        plain.value.why,
        plain.value.fix,
    )
    assert caught.value.what.startswith("vault 目录不存在：`")
    assert caught.value.why and caught.value.fix and "steps" not in caught.value.details
    assert not rec.prep_calls and not missing.paths.root.exists()
    assert [n.title for n in rec.sent] == ["❌ 晨报未完成：vault 目录不存在"]
    assert str(tmp_path) not in " ".join(rec.sent[0].lines)


def test_board_step_says_when_hand_written_lines_were_saved(env: Settings) -> None:
    """The brief's board refresh keeps a copy of hand-written lines and says where it is."""
    path = board.board_path(env.paths)
    path.write_text(path.read_text(encoding="utf-8") + "\n## 我的列\n\n- [ ] 周末整理\n", "utf-8")
    result = run_morning_brief(
        env, steps=set(), notify=False, today=TODAY, now=now(env), runners=runners(Recorder())
    )
    step = next(s for s in result.steps if s.name == "board")
    assert step.status == "attention" and "已另存一份" in step.summary
    saved = str(step.data["backup_path"])
    assert saved == ".landed/board/backup/📋 投递进度看板.20261219-080200.md"  # the brief's clock
    assert briefing.fix_lines(step) == [
        f"手动内容已另存为：`{saved}`。以后写进晨报的「我的笔记」，看板每次都会重新生成。",
        f"{board.HIDDEN_FOLDER_HINT}。",
    ]
    assert "周末整理" in (env.paths.root / saved).read_text(encoding="utf-8")
    assert "周末整理" not in path.read_text(encoding="utf-8")


def test_excel_step_is_skipped_in_a_vault_without_job_notes(env: Settings) -> None:
    """A new vault without 02_Jobs: an info line, not an error with an absolute path."""
    shutil.rmtree(env.paths.jobs)
    result = run_morning_brief(
        env, steps=set(), notify=False, today=TODAY, now=now(env), runners=runners(Recorder())
    )
    step = next(s for s in result.steps if s.name == "excel")
    assert step.status == "skipped" and briefing.step_level(step) == "info"
    assert step.summary == "还没有岗位笔记（没有 02_Jobs），跳过 Excel"
    assert str(env.paths.root) not in step.model_dump_json()


def test_readonly_briefings_folder_keeps_the_step_log(
    env: Settings, readonly_folder: Callable[[Path], AbstractContextManager[None]]
) -> None:
    """A folder write failure raises an error, sends a notification and saves the steps."""
    rec = Recorder()
    with readonly_folder(env.paths.briefings), pytest.raises(VaultError) as caught:
        run_morning_brief(env, steps=set(), today=TODAY, runners=runners(rec))
    assert rec.sent and rec.sent[0].title.startswith("❌ 晨报未完成：")
    assert str(env.paths.root) not in " ".join(rec.sent[0].lines)
    assert "`" not in rec.sent[0].title + " ".join(rec.sent[0].lines)
    assert caught.value.details["steps"][0]["name"] == "gmail"
    assert (env.paths.state_dir / "brief" / "2026-12-19_steps.json").is_file()


def test_notified_only_when_a_channel_accepted_it(env: Settings) -> None:
    def refused(_n: notifier.Notification, _s: Settings) -> list[notifier.ChannelResult]:
        return [notifier.ChannelResult(channel="slack", ok=False, status="failed")]

    rec = Recorder()
    result = run_morning_brief(
        env, steps=set(), today=TODAY, runners=runners(rec, send=refused), now=now(env)
    )
    assert result.notifications[0].status == "failed" and result.notified is False
    ok = run_morning_brief(env, steps=set(), today=TODAY, runners=runners(rec), now=now(env))
    assert ok.notified is True


def test_headless_flag_and_unknown_steps(env: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANDED_HEADLESS", "1")
    rec = Recorder()
    result = run_morning_brief(env, steps=set(), today=TODAY, runners=runners(rec), notify=False)
    assert result.headless is True
    with pytest.raises(ValueError, match="unknown morning brief steps"):
        run_morning_brief(env, steps={"apply"}, today=TODAY, runners=runners(rec))


def test_default_runners_and_progress(env: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """The default runners call the real modules; notifier.send is replaced (no OS calls)."""
    sent: list[notifier.Notification] = []

    def fake_send(notification: notifier.Notification, **_kw: Any) -> list[notifier.ChannelResult]:
        sent.append(notification)
        return []

    monkeypatch.setattr(notifier, "send", fake_send)
    seen: list[str] = []
    result = run_morning_brief(env, steps={"gmail"}, today=TODAY, on_step=seen.append)
    assert result.steps[0].code == "missing_credential"
    assert {s.name: s.status for s in result.steps}["excel"] == "ok"
    assert (env.paths.exports / "tracker.xlsx").is_file()
    assert seen[0] == "正在同步 Gmail（只读）" and "正在推送通知" in seen
    assert len(sent) == 1


def test_state_file_problems_are_ignored(env: Settings) -> None:
    state = env.paths.state_dir / "brief" / "2026-12-19_steps.json"
    state.parent.mkdir(parents=True)
    state.write_text("{not json", encoding="utf-8")
    rec = Recorder()
    result = run_morning_brief(env, steps=set(), today=TODAY, runners=runners(rec), notify=False)
    assert not any(step.earlier for step in result.steps)
    assert json.loads(state.read_text(encoding="utf-8"))["version"] == 1


def test_step_result_round_trip() -> None:
    step = StepResult(name="scout", label="岗位雷达", status="ok", summary="没有新岗位")
    assert StepResult.model_validate(step.model_dump(mode="json")) == step
    assert briefing.STEP_LEVELS["attention"] == "warning"


# ── review round 2: priorities, links, edge cases ──────────────────────────────────────────


@pytest.mark.parametrize(
    "raw",
    [
        '邮件 ` $=dv.el("b","hi") ` 没有写入',
        "公司「\\` =this.file.name \\`」",
        "`$=dv.el('b','x')`",
        "`=this.file.name`",
        "`  =x`",
    ],
)
def test_diagnostic_never_restores_a_dataview_span(raw: str) -> None:
    """A span that Dataview would run (``=…`` / ``$=…``, after spaces) stays escaped text."""
    from markdown_it import MarkdownIt

    out = briefing._diagnostic(raw)
    html = MarkdownIt("commonmark").renderInline(out)
    assert "<code>" not in html, (out, html)


def test_diagnostic_keeps_our_commands_as_code() -> None:
    out = briefing._diagnostic("运行 `landed doctor`，或 `/prep x --stage OA`。")
    assert out == "运行 `landed doctor`，或 `/prep x --stage OA`。"


@pytest.mark.parametrize(
    ("prep_doc", "expected"),
    [
        ("[[04_Interviews/2026-12-24_X_OA_Prep]]", "[[2026-12-24_X_OA_Prep\\|备战手册]]"),
        ("[[04_Interviews/Evil\\]]", "[备战手册](04_Interviews/Evil%5C)"),
        (
            "[[04_Interviews/`$=dv.el('b','x')`]]",
            "[备战手册](04_Interviews/%60%24%3Ddv.el%28%27b%27%2C%27x%27%29%60)",
        ),
    ],
)
def test_prep_cell_link_cannot_break_the_table(prep_doc: str, expected: str) -> None:
    job = JobNote(job_id="x-oa-20261219", company="X", role="R", status="OA", prep_doc=prep_doc)
    record = briefing.JobRecord(path=Path("/v/02_Jobs/x.md"), job=job)
    cell = briefing._prep_cell(record, set())
    assert cell == expected
    assert "`" not in cell and cell.count("|") <= 1


def test_passed_interview_is_not_overdue(env: Settings) -> None:
    edit_job(env, "2026-12-08_Fabrikam", next_deadline=date(2026, 12, 15))
    result = build(env)
    due = section(env, "今日截止")
    assert "已逾期" not in due and result.counts["overdue"] == 0
    assert result.counts["passed_interviews"] == 1 and "已逾期" not in result.headline
    assert "> [!info] 面试已过（1）" in due
    assert "电话面试 2026-12-15（已过去 4 天）：记得更新状态：" in due
    assert due.count("面试已过") == 1  # the callout title says it once
    assert f"`landed vault set-status {FABRIKAM} <状态>`（<状态> 可选 OA / Onsite / " in due
    assert result.level == "info"


def test_mixed_today_title(env: Settings) -> None:
    edit_job(env, "2026-12-08_Fabrikam", next_deadline=TODAY)
    edit_job(env, "2026-12-10_Tailspin", next_deadline=TODAY)
    result = build(env)
    assert "> [!warning] 今天截止 / 面试（2）" in section(env, "今日截止")
    assert result.headline.startswith("2 项今天截止 / 面试")
    edit_job(env, "2026-12-10_Tailspin", next_deadline=None)
    assert build(env).headline.startswith("1 项今天面试")


def test_broken_yaml_without_hash_is_backed_up(env: Settings) -> None:
    """A briefing written by `gmail sync` (no landed_hash) whose YAML was broken by hand."""
    path_of(env).write_text(
        "---\ntype: [briefing\ndate: 2026-12-19\n---\n\n# 晨报 · 2026-12-19\n\n"
        f"## {PENDING_SECTION}\n\n- [ ] 手写的待办\n",
        encoding="utf-8",
    )
    result = build(env)
    assert result.backup_path is not None
    assert "type: [briefing" in result.backup_path.read_text(encoding="utf-8")
    assert "- [ ] 手写的待办" in section(env, PENDING_SECTION)


def test_invalid_job_notes_are_reported_in_the_run_log(env: Settings) -> None:
    broken = next(env.paths.jobs.glob("2026-12-11_Globex*.md"))
    broken.write_text("---\nstatus: [\n---\n", encoding="utf-8")
    result = build(env)
    runs = section(env, "运行记录")
    assert "⚠️ **岗位笔记** · 1 篇格式有误，这份晨报没有算上它们" in runs
    assert "修复：运行 `landed vault validate` 查看并修复" in runs
    assert result.counts["invalid_notes"] == 1


def test_priority_order_with_a_failed_step_and_a_missing_prep(env: Settings) -> None:
    """The reviewer's case: a failed step and a skipped prep (legacy step without data)."""
    steps = [
        StepResult(
            name="excel",
            label="Excel 导出",
            status="failed",
            summary="出错：无法写入 tracker.xlsx",
            what="无法写入 tracker.xlsx",
            fix="关闭 Excel 后重试",
            at="08:02",
        ),
        StepResult(
            name=f"prep:{FABRIKAM}",
            label="面试准备 · Fabrikam AI",
            status="skipped",
            summary="已跳过：没有配置搜索服务的 API Key",
            fix="或用录制的数据离线试跑：加 `--fixture tests/fixtures/intel/search_results.json`。",
            at="08:02",
        ),
    ]
    result = build(env, steps=steps, write=False)
    assert result.title == "⚠️ 晨报部分完成：7 天内 2 项截止或面试，待人工确认 3 项"
    # Over the macOS subtitle (30): the notification keeps only the most urgent fact, whole.
    title = briefing._notification(env, result, env.paths).title
    assert title == "⚠️ 晨报部分完成：7 天内 2 项截止或面试"
    assert result.summary_lines == [
        "Fabrikam AI · 电话面试 2026-12-22（还剩 3 天）",
        "Tailspin Payments · OA 截止 2026-12-24（还剩 5 天）",
        "1 步出错：Excel 导出（见运行记录）",
        "待人工确认 3 项：需要你决定",
        "Fabrikam AI 的备战手册没有生成：在 Claude Code 里运行 "
        f"/prep {FABRIKAM} --stage Screen --date 2026-12-22",
    ]
    assert briefing.step_level(steps[1]) == "warning"
    assert briefing.fix_lines(steps[1]) == []  # the fixture line is developer-only
    assert "tests/fixtures" not in result.markdown
    assert "- ⚠️ **面试准备 · Fabrikam AI** 08:02 · 已跳过" in result.markdown


def test_new_jobs_rank_above_status_changes_only_with_an_a_or_b_job(env: Settings) -> None:
    """A C-only 「新岗位」 bullet comes after the status changes; with an A job it comes first."""
    c_only = build(env, write=False).summary_lines
    assert c_only.index("状态变化：Fabrikam AI → 初面") < c_only.index("新岗位 1 个：C 1")
    edit_job(env, "2026-12-19_Litware", tier="A")
    with_a = build(env, write=False).summary_lines
    assert with_a.index("新岗位 1 个：A 1") < with_a.index("状态变化：Fabrikam AI → 初面")


def test_passed_interview_reaches_the_summary_and_the_notification(env: Settings) -> None:
    """「<公司> 面试已过 N 天：记得更新状态」 right after the prep bullet, linked to 今日截止."""
    edit_job(env, "2026-12-08_Fabrikam", next_deadline=date(2026, 12, 15))
    result = build(env)
    line = "Fabrikam AI 面试已过 4 天：记得更新状态"
    lines = result.summary_lines
    assert line in lines and line in result.notify_lines
    assert lines.index("待人工确认 3 项：需要你决定") < lines.index(line)
    assert lines.index(line) < lines.index("状态变化：Fabrikam AI → 初面")
    assert f"> - [[#今日截止|{line}]]" in result.markdown
    # Two passed interviews: one bullet with the count.
    edit_job(
        env,
        "2026-12-10_Tailspin",
        status="Onsite",
        next_deadline=date(2026, 12, 17),
        next_deadline_label="终面",
    )
    assert "2 个面试已过：记得更新状态" in build(env, write=False).summary_lines


def test_passed_interview_is_the_next_step_on_a_quiet_day(env: Settings) -> None:
    """With nothing else to do, the status update replaces the `/tailor` filler."""
    for note in env.paths.jobs.glob("2*.md"):
        if not note.name.startswith("2026-12-08_Fabrikam"):
            note.unlink()
    briefing.briefing_path(env.paths, TODAY).unlink()
    edit_job(env, "2026-12-08_Fabrikam", next_deadline=date(2026, 12, 15))
    lines = build(env, write=False).summary_lines
    assert lines[0] == "Fabrikam AI 面试已过 4 天：记得更新状态"
    assert len(lines) >= 3 and not any("/tailor" in item for item in lines)
    assert "今天没有截止或面试" not in lines[0]


def test_no_prep_line_once_the_interview_is_over(env: Settings) -> None:
    edit_job(env, "2026-12-08_Fabrikam", status="Rejected")
    step = StepResult(
        name=f"prep:{FABRIKAM}",
        label="面试准备 · Fabrikam AI",
        status="attention",
        summary="没有生成备战手册",
        data={"job_id": FABRIKAM, "missing_doc": True},
    )
    lines = build(env, steps=[step], write=False).summary_lines
    assert not any("备战手册" in line for line in lines)
    other = step.model_copy(update={"name": "prep:x", "data": {}})
    many = build(env, steps=[other, other.model_copy(update={"name": "prep:y"})], write=False)
    assert "2 个面试的备战手册没有生成，命令见晨报的运行记录" in many.summary_lines


def test_plain_notification_lines_have_no_markdown_escapes(env: Settings) -> None:
    edit_job(env, "2026-12-08_Fabrikam", company="[[Fab~~~rikam]]")
    result = build(env)
    assert result.summary_lines[0].startswith("Fab~~~rikam · 电话面试")
    assert "\\" not in "".join(result.summary_lines + result.notify_lines)
    summary = result.markdown.split("## ", 1)[0]
    assert "> - Fab~~~rikam" not in summary and "\\~" in summary  # escaped in the note only
