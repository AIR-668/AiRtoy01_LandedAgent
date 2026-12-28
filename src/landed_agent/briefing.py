"""☀️ Morning brief: today's briefing note and the read-only morning run that feeds it.

:func:`build_briefing` writes ``05_Daily_Briefings/<date>_Briefing.md`` from the vault (the job
notes are the single source of truth) plus what this morning's run reported:

* a ``[!summary]`` callout with the conclusion and 3–5 bullets in a fixed priority order
  (deadlines, failed steps, 待人工确认, a missing prep doc, new jobs, status changes, cost; the
  same lines, as plain text, go to the notification), a ``[!danger]`` callout when a step failed;
* ``## 新岗位`` (top A/B jobs discovered today), ``## 状态变化`` (timeline transitions since
  yesterday), ``## 今日截止`` (overdue / due today), ``## 面试倒计时`` (the next 7 days, plus
  interviews further out), ``## 昨日 LLM 花费`` (the usage ledger, opened read-only) and
  ``## 运行记录`` (one line per step, with the fix when one failed or was skipped);
* ``## 待人工确认`` is owned by :func:`landed_agent.email_sync.write_pending` and kept
  byte-for-byte; ``## 我的笔记`` (and everything after it) and any other section the user added
  survive every regeneration. When the generated text was edited by hand (``landed_hash`` no
  longer matches) the old file is copied to ``vault/.landed/brief/backup/`` first.

:func:`run_morning_brief` is the unattended morning run: Gmail sync → scout → a heuristic
``prep run`` per new OA / interview invite → Excel + Kanban board → the briefing → one
notification. It never applies, never opens the job-search Chrome, never fills a form and never
modifies Gmail. Every step is
isolated: a failure is recorded in the briefing and the next step still runs; missing Gmail /
search credentials make that step *skipped* with the fix. Results are kept per day in
``vault/.landed/brief/<date>_steps.json``, so a later rebuild (``--skip-gmail --skip-scout``, e.g.
after Claude scored the scout packet) still shows this morning's Gmail and scout results.

Every string that came from a posting or an e-mail (company, role, location, deadline label) is
untrusted (iron rule 9): it goes through :func:`landed_agent.board.safe_label`, so it can never
close a link or a table cell, start a tag, a task field or a Dataview / Templater expression.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
import shlex
import sqlite3
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from landed_agent import board, db, doctor, notifier, ui, vault_io
from landed_agent.config import Settings, VaultPaths
from landed_agent.config import today as config_today
from landed_agent.email_sync import PENDING_SECTION, SyncReport, sync_gmail
from landed_agent.errors import (
    ConfirmationRequired,
    LandedError,
    MissingCredentialError,
    SchemaValidationError,
    VaultError,
)
from landed_agent.excel_exporter import export_tracker
from landed_agent.logging_setup import redact
from landed_agent.prep_builder import PrepReport, countdown_text, run_prep, safe_inline
from landed_agent.runtime import is_headless
from landed_agent.schemas import JobRecord, JobStatus, Tier
from landed_agent.scout import (
    EXAMPLE_PREFERENCES,
    ScoutReport,
    failed_text,
    ingest_command,
    note_failures,
    retry_text,
    run_scout,
)
from landed_agent.search_client import no_key_fix, prep_fix
from landed_agent.state_machine import allowed_targets

__all__ = [
    "BRIEF_STATE_DIR",
    "CSS_CLASSES",
    "DEFAULT_STEPS",
    "GENERATED_SECTIONS",
    "MY_NOTES",
    "STEP_LABELS",
    "STEP_LEVELS",
    "BriefRunners",
    "Briefing",
    "CostSummary",
    "MorningBrief",
    "StepResult",
    "briefing_path",
    "build_briefing",
    "fix_lines",
    "read_costs",
    "run_morning_brief",
    "step_level",
]

logger = logging.getLogger(__name__)

StepStatus = Literal["ok", "attention", "skipped", "failed"]
Level = Literal["success", "info", "warning", "error"]

DEFAULT_STEPS: frozenset[str] = frozenset({"gmail", "scout", "prep"})
"""Steps :func:`run_morning_brief` runs by default (Excel and the board always run)."""
STEP_LABELS: dict[str, str] = {
    "gmail": "Gmail 同步",
    "scout": "岗位雷达",
    "prep": "面试准备",
    "excel": "Excel 导出",
    "board": "投递进度看板",
}
SECTION_NEW = "新岗位"
SECTION_CHANGES = "状态变化"
SECTION_DUE = "今日截止"
SECTION_COUNTDOWN = "面试倒计时"
SECTION_COST = "昨日 LLM 花费"
SECTION_RUNS = "运行记录"
MY_NOTES = "我的笔记"
GENERATED_SECTIONS: tuple[str, ...] = (
    SECTION_NEW,
    SECTION_CHANGES,
    SECTION_DUE,
    SECTION_COUNTDOWN,
    SECTION_COST,
    SECTION_RUNS,
)
"""H2 sections rebuilt on every run (``待人工确认`` and ``我的笔记`` are never rebuilt)."""
_ORDER: tuple[str, ...] = (
    SECTION_NEW,
    SECTION_CHANGES,
    SECTION_DUE,
    SECTION_COUNTDOWN,
    PENDING_SECTION,
    SECTION_COST,
    SECTION_RUNS,
)
BRIEF_STATE_DIR = "brief"
"""Sub-directory of ``vault/.landed/`` for the per-day step log and backups."""
CSS_CLASSES = ("landed-note", "landed-briefing")
"""``cssclasses`` of the note: shared ``landed.css`` note styles + the briefing's tables."""

TOP_N = 5
UPCOMING_DAYS = 7
SOON_DAYS = 3
_ROLE_MAX = 40
_STATE_VERSION = 1
_INTERVIEWS = frozenset({JobStatus.OA, JobStatus.SCREEN, JobStatus.ONSITE})
# Only ended applications drop their date: an Offer keeps its reply deadline (Offer 答复截止).
_ENDED = frozenset({JobStatus.REJECTED, JobStatus.GHOSTED})
_STATUS_CHANGE = re.compile(r"状态\s*(\w+)\s*→\s*(\w+)")
_EMPTY_MARK = "<!-- landed:brief:empty -->"
_PENDING_HINT = f"Gmail 同步遇到需要你判断的邮件时，会列在这一节。{_EMPTY_MARK}"
_NOTES_HINT = "（在这里写今天的计划和想法；重新生成晨报时，这一节和它后面的内容原样保留。）"
_OPEN_TASK = re.compile(r"^(?:>\s*)*[-*+] \[ \] ", re.MULTILINE)
_FENCE = re.compile(r"^ {0,3}(?P<fence>`{3,}|~{3,})")
_H2 = re.compile(r"^ {0,3}## +(?P<title>.*?)(?:\s+#+)?\s*$")
_WIKILINK_TARGET = re.compile(r"\[\[([^\[\]|#^\n]+)")
# Our own fixes name commands / paths in backticks; safe_inline escapes every backtick, so those
# spans are turned back into inline code (see _code_span: never one Dataview would run).
_CODE_SPAN = re.compile(r"\\`([^`\\\n]{1,160}?)\\`")
# A fix line naming a test fixture is for developers, never for the user (Stage 6 / 4 / 5 texts).
_DEV_ONLY = "tests/fixtures"
_SHORT_RELATIVE = {"今天截止": "今天", "明天截止": "明天"}
_PREP_STAGE = {JobStatus.OA: "OA", JobStatus.SCREEN: "Screen", JobStatus.ONSITE: "Onsite"}
_NEAR_BUDGET = 0.8
_CURATED = "curated_prep_exists"
_BOARD_LINK = "[[📋 投递进度看板|投递进度看板]]"
_JOB_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,120}")
_ERROR_TITLE = "❌ 晨报未完成"
# A title fits the macOS subtitle (30 characters) whole, so no channel cuts it in the middle.
_TITLE_CAUSE_MAX = notifier.MACOS_SUBTITLE_MAX - len(_ERROR_TITLE) - 1
_FILE_NAME = re.compile(r"\s*[\w.-]+\.(?:md|xlsx|json|db|csv|txt|pdf)\b")
_BRIEFING_FILE = "晨报文件"  # stands in for a file name in a notification title
_NOT_WRITTEN = "晨报没有写入"

_PURPOSES: dict[str, str] = {
    "scout_scoring": "岗位评分",
    "email_classify": "邮件分类",
    "star_match": "STAR 匹配",
    "apply_open_questions": "申请问答",
    "apply_browser_use": "浏览器填表",
}
STEP_LEVELS: dict[str, str] = {  # step status → ui.LEVEL_TOKENS key
    "ok": "success",
    "attention": "warning",
    "skipped": "info",
    "failed": "error",
}
_DEFAULT_EVENT: dict[JobStatus, str] = {
    JobStatus.OA: "OA 截止",
    JobStatus.SCREEN: "面试",
    JobStatus.ONSITE: "终面",
}


# ── models ──────────────────────────────────────────────────────────────────────────────────


class StepResult(BaseModel):
    """One step of the morning run (also a line of ``## 运行记录``).

    ``status``: ``ok`` · ``attention`` (done, but something needs a look: a scoring packet
    waiting, sync warnings) · ``skipped`` (by request, nothing to do, or missing credentials —
    then ``fix`` says how to enable it) · ``failed`` (``what`` / ``why`` / ``fix`` from the
    error). ``requested`` marks a step skipped by a flag or with nothing to do: an earlier
    result of the same day wins over it. ``data`` holds machine-readable counts.
    """

    model_config = ConfigDict(extra="ignore")

    name: str
    label: str
    status: StepStatus
    summary: str
    what: str | None = None
    why: str | None = None
    fix: str | None = None
    code: str | None = None
    at: str | None = None
    requested: bool = False
    earlier: bool = False
    data: dict[str, Any] = Field(default_factory=dict)


class CostSummary(BaseModel):
    """LLM spend read from ``llm_usage`` (read-only). ``error`` is set when it could not be read."""

    day: date
    total_usd: float = 0.0
    calls: int = 0
    failed_calls: int = 0
    by_purpose: list[tuple[str, float, int]] = Field(default_factory=list)
    month_usd: float = 0.0
    budget_usd: float = 0.0
    error: str | None = None


class Briefing(BaseModel):
    """What :func:`build_briefing` produced (``written`` is False in a dry run).

    ``summary_lines`` are the summary bullets as plain text (terminal, ``--json``);
    ``notify_lines`` the same bullets fitted for a notification (a long command is replaced
    by a pointer to the briefing). ``llm_cost_yesterday`` is None when the usage ledger could
    not be read (the cost is unknown, never $0).
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    markdown: str
    summary_lines: list[str]
    notify_lines: list[str] = Field(default_factory=list)
    path: Path
    headline: str
    title: str
    level: Level = "info"
    written: bool = False
    backup_path: Path | None = None
    counts: dict[str, int] = Field(default_factory=dict)
    llm_cost_yesterday: float | None = None


class MorningBrief(BaseModel):
    """What :func:`run_morning_brief` did (the ``landed brief run --json`` body, roughly)."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    day: date
    briefing: Briefing
    steps: list[StepResult]
    new_interviews: list[str] = Field(default_factory=list)
    prep_docs: list[str] = Field(default_factory=list)
    scout: dict[str, Any] | None = None
    notifications: list[notifier.ChannelResult] = Field(default_factory=list)
    notified: bool = False
    dry_run: bool = False
    headless: bool = False


# ── injectable runners ──────────────────────────────────────────────────────────────────────


def _gmail(settings: Settings, day: date, dry_run: bool) -> SyncReport:
    return sync_gmail(settings, today=day, dry_run=dry_run)


def _scout(settings: Settings, day: date, dry_run: bool) -> ScoutReport:
    # the brief regenerates the board and tracker.xlsx itself, once, as its own steps
    return run_scout(settings, today=day, dry_run=dry_run, backend="auto", refresh_views=False)


def _prep(
    settings: Settings, ref: str, stage: str | None, interview_date: date | None, day: date
) -> PrepReport:
    return run_prep(settings, ref=ref, stage=stage, interview_date=interview_date, today=day)


def _excel(vault: VaultPaths, day: date) -> Path:
    return export_tracker(vault, today=day).path


def _board(vault: VaultPaths, moment: datetime) -> board.BoardResult:
    return board.refresh_board(vault, now=moment)


def _send(notification: notifier.Notification, settings: Settings) -> list[notifier.ChannelResult]:
    return notifier.send(notification, settings=settings)


@dataclass(frozen=True)
class BriefRunners:
    """The external steps of the morning run; tests pass fakes (no network, no OS calls)."""

    gmail: Callable[[Settings, date, bool], SyncReport] = _gmail
    scout: Callable[[Settings, date, bool], ScoutReport] = _scout
    prep: Callable[[Settings, str, str | None, date | None, date], PrepReport] = _prep
    excel: Callable[[VaultPaths, date], Path] = _excel
    board: Callable[[VaultPaths, datetime], Path | board.BoardResult] = _board
    send: Callable[[notifier.Notification, Settings], list[notifier.ChannelResult]] = _send


# ── small helpers ───────────────────────────────────────────────────────────────────────────


def briefing_path(vault: VaultPaths, day: date) -> Path:
    """``vault/05_Daily_Briefings/<YYYY-MM-DD>_Briefing.md`` (the name ``email_sync`` uses)."""
    return vault.briefings / f"{day.isoformat()}_Briefing.md"


def _state_path(vault: VaultPaths, day: date) -> Path:
    return vault.state_dir / BRIEF_STATE_DIR / f"{day.isoformat()}_steps.json"


def _code_span(match: re.Match[str]) -> str:
    """An escaped span back to inline code, unless Dataview could run it."""
    inner = match.group(1)
    if not inner.strip() or inner.lstrip().startswith(("=", "$")):
        return match.group(0)
    return f"`{inner}`"


def _diagnostic(text: str) -> str:
    """One line of our own diagnostics for the note (commands kept as inline code).

    A span whose text starts with ``=`` or ``$`` (after any spaces) stays escaped: Dataview
    would run it as an inline query (``=…``) or as inline DataviewJS (``$=…``).
    """
    return _CODE_SPAN.sub(_code_span, safe_inline(text, limit=300))


def _clean_fix(text: str | None) -> str | None:
    """``text`` without lines naming a test fixture (developer-only advice); None when empty."""
    if not text:
        return None
    kept = [line for line in text.splitlines() if line.strip() and _DEV_ONLY not in line]
    return "\n".join(kept) or None


def fix_lines(step: StepResult) -> list[str]:
    """The fix of a failed / skipped / attention step, one entry per line (none for ``ok``).

    Lines naming a test fixture are dropped: a fixture is never advice for the user.
    """
    if step.status == "ok":
        return []
    cleaned = _clean_fix(step.fix)
    return cleaned.splitlines() if cleaned else []


def _missing_prep(step: StepResult) -> bool:
    """A prep step that ended without a prep doc (not one kept on purpose, not one written)."""
    return (
        step.name.startswith("prep:")
        and step.status in {"skipped", "attention"}
        and not step.data.get("path")
        and step.code != _CURATED
    )


def step_level(step: StepResult) -> str:
    """The ``ui.LEVEL_TOKENS`` key of a step; a missing prep doc is a warning, not info."""
    return "warning" if _missing_prep(step) else STEP_LEVELS[step.status]


def _job_label(record: JobRecord) -> str:
    job = record.job
    return f"{board.safe_label(job.company_name)} · {board.safe_label(job.role, limit=_ROLE_MAX)}"


def _job_link(record: JobRecord, *, table: bool = False) -> str:
    """``[[stem|Company · Role]]`` (``\\|`` inside a table cell); see :func:`board.note_link`."""
    return board.note_link(record.path, _job_label(record), table=table)


def _status_label(status: JobStatus) -> str:
    return ui.STATUS_TOKENS[status.value].full_label


def _tier_label(tier: Tier) -> str:
    return f"{ui.TIER_TOKENS[tier.value].emoji} {tier.value}"


def _event(record: JobRecord, *, plain: bool = False) -> str:
    """The dated event (``OA 截止``, ``电话面试`` …); ``plain`` for a notification line."""
    job = record.job
    if job.next_deadline_label:
        clean = board.plain_label if plain else board.safe_label
        label = clean(job.next_deadline_label, limit=24)
        if label:
            return label
    return _DEFAULT_EVENT.get(job.status, "截止")


def _is_deadline(record: JobRecord) -> bool:
    """Deadline wording (已逾期) for applications, OAs and offers; plain dates for interviews."""
    job = record.job
    return job.status not in {JobStatus.SCREEN, JobStatus.ONSITE} or "截止" in (
        job.next_deadline_label or ""
    )


def _relative(record: JobRecord, today: date) -> str:
    """``还剩 3 天`` · ``今天`` · ``明天`` · ``已逾期 2 天`` (deadline) / ``已过去 2 天``."""
    deadline = record.job.next_deadline
    assert deadline is not None  # noqa: S101 - callers only pass dated jobs
    text = countdown_text(deadline, today, deadline=_is_deadline(record))
    return _SHORT_RELATIVE.get(text, text)


def _when(record: JobRecord, today: date) -> str:
    """``2026-12-22（还剩 3 天）``: the date, then the relative day in brackets (§7.6)."""
    deadline = record.job.next_deadline
    assert deadline is not None  # noqa: S101 - callers only pass dated jobs
    return f"{deadline.isoformat()}（{_relative(record, today)}）"


def _when_cell(record: JobRecord, today: date) -> str:
    """:func:`_when` for a table cell: two unbreakable parts (``landed.css`` ``.ld-nowrap``), so
    a narrow table wraps between the date and the countdown, never inside them."""
    deadline = record.job.next_deadline
    assert deadline is not None  # noqa: S101 - callers only pass dated jobs
    return (
        f'<span class="ld-nowrap">{deadline.isoformat()}</span>'
        f'<span class="ld-nowrap">（{_relative(record, today)}）</span>'
    )


def _usd(value: float) -> str:
    return f"${value:,.2f}"


def _clock(moment: datetime) -> str:
    return moment.strftime("%H:%M")


def _norm(text: str) -> str:
    """Text for the hash: trailing spaces and blank lines ignored."""
    return "\n".join(line.rstrip() for line in text.splitlines() if line.strip())


def _hash(parts: Iterable[str]) -> str:
    digest = hashlib.sha256("\n".join(_norm(part) for part in parts).encode("utf-8"))
    return digest.hexdigest()[:16]


# ── vault data ──────────────────────────────────────────────────────────────────────────────


@dataclass
class _Change:
    day: date
    record: JobRecord
    old: JobStatus
    new: JobStatus
    preview: bool = False


@dataclass
class _Data:
    """Everything the briefing shows, computed once from the vault."""

    today: date
    records: list[JobRecord]
    new_today: list[JobRecord]
    changes: list[_Change]
    overdue: list[JobRecord]
    due_today: list[JobRecord]
    upcoming: list[JobRecord]
    passed: list[JobRecord] = field(default_factory=list)
    invalid: list[Path] = field(default_factory=list)
    pending: int = 0

    @property
    def soon(self) -> list[JobRecord]:
        """Upcoming dates within :data:`UPCOMING_DAYS` (interviews further out excluded)."""
        return [r for r in self.upcoming if _days(r, self.today) <= UPCOMING_DAYS]

    def record(self, job_id: str) -> JobRecord | None:
        return next((r for r in self.records if r.job.job_id == job_id), None)

    @property
    def new_ab(self) -> list[JobRecord]:
        ranked = [r for r in self.new_today if r.job.tier in {Tier.A, Tier.B}]
        return sorted(ranked, key=lambda r: (-(r.job.match_score or 0), r.job.job_id))

    def tier_counts(self) -> dict[str, int]:
        counts = {tier.value: 0 for tier in (Tier.A, Tier.B, Tier.C)}
        for record in self.new_today:
            if record.job.tier.value in counts:
                counts[record.job.tier.value] += 1
        return counts


def _timeline_changes(records: Iterable[JobRecord], since: date) -> list[_Change]:
    changes: list[_Change] = []
    for record in records:
        try:
            content = vault_io.read_note(record.path).content
        except LandedError:
            continue
        for entry in vault_io.timeline_entries(content):
            if entry.day < since:
                continue
            for match in _STATUS_CHANGE.finditer(entry.text):
                try:
                    old, new = JobStatus(match.group(1)), JobStatus(match.group(2))
                except ValueError:
                    continue
                changes.append(_Change(entry.day, record, old, new))
    return changes


def _preview_changes(sync: SyncReport, records: list[JobRecord], today: date) -> list[_Change]:
    """In a dry run the sync wrote nothing: show what it *would* change, marked 预览."""
    by_id = {record.job.job_id: record for record in records}
    return [
        _Change(today, by_id[job.job_id], job.from_status, job.to_status, preview=True)
        for job in sync.jobs
        if job.changed and job.job_id in by_id
    ]


def _collect(vault: VaultPaths, today: date, sync: SyncReport | None) -> _Data:
    records, invalid = vault_io.scan_jobs(vault)
    visible = [r for r in records if r.job.tier is not Tier.SKIP]
    changes = _timeline_changes(visible, today - timedelta(days=1))
    if sync is not None and sync.dry_run:
        changes += _preview_changes(sync, visible, today)
    changes.sort(key=lambda c: (c.day, c.record.job.job_id), reverse=True)
    dated = [r for r in visible if r.job.next_deadline is not None and r.job.status not in _ENDED]

    def by_date(items: list[JobRecord]) -> list[JobRecord]:
        return sorted(items, key=lambda r: (r.job.next_deadline or date.max, r.job.job_id))

    def days_left(record: JobRecord) -> int:
        deadline = record.job.next_deadline
        return (deadline - today).days if deadline is not None else 10**6

    upcoming = [
        r
        for r in dated
        if 0 < days_left(r) <= UPCOMING_DAYS or (days_left(r) > 0 and r.job.status in _INTERVIEWS)
    ]
    past = [r for r in dated if days_left(r) < 0]
    return _Data(
        today=today,
        records=visible,
        new_today=[r for r in visible if r.job.discovered_date == today],
        changes=changes,
        # Only a real deadline is overdue; a passed interview only needs its status updated.
        overdue=by_date([r for r in past if _is_deadline(r)]),
        due_today=by_date([r for r in dated if days_left(r) == 0]),
        upcoming=by_date(upcoming),
        passed=by_date([r for r in past if not _is_deadline(r)]),
        invalid=list(invalid),
    )


def read_costs(db_path: Path, day: date, *, today: date, budget_usd: float = 0.0) -> CostSummary:
    """LLM spend of ``day`` by purpose + the month to ``today``, without changing the database.

    No migration and no write (unlike ``UsageLedger``): a missing file, a 0-byte file or a
    database without ``llm_usage`` is $0 (nothing was spent yet). The database is opened with
    :func:`landed_agent.db.open_readonly` (the same opener as ``doctor``). A path that is not a
    regular file, or a database that cannot be read, gives ``error`` (the cost is unknown)
    instead of raising.
    """
    summary = CostSummary(day=day, budget_usd=budget_usd)
    try:
        exists, regular = db_path.exists(), db_path.is_file()
        empty = regular and db_path.stat().st_size == 0
    except OSError as exc:
        return summary.model_copy(update={"error": type(exc).__name__})
    if exists and not regular:
        return summary.model_copy(update={"error": "not_a_file"})
    if not exists or empty:
        return summary
    month = today.replace(day=1).isoformat()
    try:
        with contextlib.closing(db.open_readonly(db_path)) as conn:
            rows = conn.execute(
                "SELECT purpose, COALESCE(SUM(cost_usd), 0), COUNT(*), "
                "COALESCE(SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END), 0) "
                "FROM llm_usage WHERE day = ? GROUP BY purpose ORDER BY 2 DESC, 1",
                (day.isoformat(),),
            ).fetchall()
            month_row = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage WHERE day >= ? AND day <= ?",
                (month, today.isoformat()),
            ).fetchone()
    except (sqlite3.Error, OSError) as exc:  # OSError: replaced or removed since the checks
        if isinstance(exc, sqlite3.Error) and "no such table" in str(exc):
            return summary
        return summary.model_copy(update={"error": type(exc).__name__})
    by_purpose = [(str(p), round(float(c), 8), int(n)) for p, c, n, _ in rows]
    return summary.model_copy(
        update={
            "total_usd": round(sum(cost for _, cost, _ in by_purpose), 8),
            "calls": sum(n for _, _, n in by_purpose),
            "failed_calls": sum(int(f) for *_, f in rows),
            "by_purpose": by_purpose,
            "month_usd": round(float(month_row[0] or 0), 8),
        }
    )


# ── the existing note ───────────────────────────────────────────────────────────────────────


@dataclass
class _Existing:
    metadata: dict[str, Any]
    raw_frontmatter: str | None
    newline: str
    text: str
    preamble: str
    sections: list[tuple[str, str]]  # (title, verbatim text incl. the heading line)
    broken: bool = False  # the frontmatter YAML could not be parsed

    def section(self, title: str) -> str | None:
        return next((text for name, text in self.sections if name == title), None)


def _split_sections(content: str) -> tuple[str, list[tuple[str, str]]]:
    """``(text before the first H2, [(title, section text)])``; fenced code is never split."""
    preamble: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    fence: str | None = None
    for line in content.splitlines(keepends=True):
        match = _FENCE.match(line)
        if fence is not None:
            if match and match.group("fence")[0] == fence[0] and len(match["fence"]) >= len(fence):
                fence = None
        elif match:
            fence = match.group("fence")
        else:
            heading = _H2.match(line.rstrip("\r\n"))
            if heading:
                sections.append((heading.group("title").strip(), [line]))
                continue
        (sections[-1][1] if sections else preamble).append(line)
    return "".join(preamble), [(title, "".join(lines)) for title, lines in sections]


def _read_existing(path: Path) -> _Existing | None:
    if not path.is_file():
        return None
    broken = False
    try:
        note = vault_io.read_note(path)
        metadata, raw, newline = note.metadata, note.raw_frontmatter, note.newline
        text = vault_io.render_note(note)
        content = note.content
    except SchemaValidationError:  # broken YAML: keep the body, rebuild the frontmatter
        text = path.read_text(encoding="utf-8", errors="replace")
        metadata, raw, newline, broken = {}, None, "\n", True
        content = re.sub(r"\A---\r?\n.*?\r?\n---[ \t]*\r?\n", "", text, count=1, flags=re.DOTALL)
    preamble, sections = _split_sections(content.replace("\r\n", "\n"))
    return _Existing(dict(metadata), raw, newline, text, preamble, sections, broken)


def _generated_text(existing: _Existing) -> list[str]:
    return [existing.preamble, *(t for n, t in existing.sections if n in GENERATED_SECTIONS)]


def _hand_edited(existing: _Existing) -> bool:
    """True when the generated part differs from what Landed wrote last time.

    A note whose frontmatter cannot be parsed counts as edited by hand (its ``landed_hash`` is
    unreadable): it is backed up before the frontmatter is rebuilt, never overwritten silently.
    """
    if existing.broken:
        return True
    stored = existing.metadata.get("landed_hash")
    if isinstance(stored, str) and stored:
        return stored != _hash(_generated_text(existing))
    # No hash: a note created by `gmail sync` (H1 + 待人工确认) is fine; anything else is not ours.
    extra = [line for line in existing.preamble.splitlines() if line.strip()]
    own_h1 = len(extra) <= 1 and all(line.startswith("# ") for line in extra)
    return not own_h1 or any(name in GENERATED_SECTIONS for name, _ in existing.sections)


def _backup(vault: VaultPaths, existing: _Existing, path: Path, moment: datetime) -> Path:
    folder = vault.state_dir / BRIEF_STATE_DIR / "backup"
    stamp = moment.strftime("%Y%m%d-%H%M%S")
    for number in range(1, 100):
        suffix = "" if number == 1 else f"-{number}"
        target = folder / f"{path.stem}.{stamp}{suffix}.md"
        try:
            vault_io.create_new_text(target, existing.text)
        except FileExistsError:
            continue
        return target
    raise VaultError(  # pragma: no cover - 99 backups in the same second
        "无法备份旧的晨报。",
        why=f"`{board.vault_rel(folder, vault)}` 里同一秒的备份太多。",
        fix="稍后重试 `landed brief run`。",
    )


def _strip_blank_tail(text: str) -> str:
    return text.rstrip("\n").rstrip() if text.strip() else ""


def _pending_section(existing: _Existing | None) -> str:
    """``## 待人工确认`` verbatim (our empty-state hint dropped once real items exist)."""
    text = existing.section(PENDING_SECTION) if existing else None
    if text is None:
        return f"## {PENDING_SECTION}\n\n{_PENDING_HINT}"
    lines = text.rstrip("\n").split("\n")
    body = [line for line in lines[1:] if line.strip()]
    if any(_EMPTY_MARK not in line for line in body) and any(_EMPTY_MARK in line for line in body):
        lines = [line for line in lines if _EMPTY_MARK not in line]
    return _strip_blank_tail("\n".join(lines))


def _user_sections(existing: _Existing | None) -> tuple[dict[str | None, list[str]], str]:
    """User sections anchored after the preceding known section, and the ``我的笔记`` tail."""
    anchored: dict[str | None, list[str]] = {}
    tail: list[str] = []
    if existing is None:
        return anchored, ""
    anchor: str | None = None
    in_tail = False
    known = set(_ORDER)
    for title, text in existing.sections:
        if title == MY_NOTES:
            in_tail = True
        if title in known:
            anchor = title
            continue
        if in_tail:
            tail.append(_strip_blank_tail(text))
        else:
            anchored.setdefault(anchor, []).append(_strip_blank_tail(text))
    return anchored, "\n\n".join(part for part in tail if part)


# ── rendering ───────────────────────────────────────────────────────────────────────────────


@dataclass
class _ScoutInfo:
    ran: bool = False
    dry_run: bool = False
    by_tier: dict[str, int] | None = None
    unscored: int = 0
    packet_path: str | None = None
    scores_path: str | None = None
    scored: bool = False


def _scout_info(
    scout: ScoutReport | None, steps: Sequence[StepResult], vault: VaultPaths
) -> _ScoutInfo:
    if scout is not None:
        info = _ScoutInfo(
            ran=True,
            dry_run=scout.dry_run,
            by_tier=dict(scout.by_tier),
            unscored=scout.unscored,
            packet_path=scout.packet_path,
            scores_path=scout.scores_path,
        )
    else:
        step = next((s for s in steps if s.name == "scout" and not s.requested), None)
        if step is None:
            return _ScoutInfo()
        data = step.data
        info = _ScoutInfo(
            ran=step.status != "failed" and not data.get("not_run"),
            by_tier=data.get("by_tier"),
            unscored=int(data.get("unscored") or 0),
            packet_path=data.get("packet_path"),
            scores_path=data.get("scores_path"),
        )
    if info.packet_path and info.scores_path and info.unscored:
        info.scored = (vault.root / info.scores_path).is_file()
    return info


def _tiers_text(counts: dict[str, int]) -> str:
    """``A 3 · B 5 · C 4`` (tiers without a job left out; no emoji, DESIGN_SYSTEM §8.5)."""
    tiers = ("A", "B", "C", "Skip")
    return " · ".join(f"{tier} {counts[tier]}" for tier in tiers if counts.get(tier))


def _new_count(data: _Data) -> tuple[int, str]:
    """The one "new jobs" number (job notes discovered today, Skip excluded) and its tiers."""
    counts = data.tier_counts()
    return sum(counts.values()), _tiers_text(counts)


def _new_jobs(data: _Data, scout: _ScoutInfo, top_n: int) -> str:
    total, tiers = _new_count(data)
    lines: list[str] = []
    ranked = data.new_ab
    if total == 0:
        lead = "今天没有新岗位。" if scout.ran else "今天没有新岗位（岗位雷达今天没有运行）。"
        lines.append(lead + "想现在找，在 Claude Code 里运行 `/scout`。")
    elif not ranked:
        lines.append(f"新岗位 {total} 个（{tiers}），没有 A / B 岗位。")
    else:
        lines.append(f"新岗位 {total} 个（{tiers}），A / B 按匹配分排序：")
        lines += ["", "| # | 岗位 | 匹配分 | 评级 | 地点 |", "| --: | :-- | --: | :-- | :-- |"]
        for rank, record in enumerate(ranked[:top_n], start=1):
            job = record.job
            score = "—" if job.match_score is None else str(job.match_score)
            where = board.safe_label(job.location or "—", limit=30) or "—"
            lines.append(
                f"| {rank} | {_job_link(record, table=True)} | {score} | "
                f"{_tier_label(job.tier)} | {where} |"
            )
        if len(ranked) > top_n:
            lines += ["", f"另有 {len(ranked) - top_n} 个 A / B 岗位，见 [[🎯 求职总控台]]。"]
    c_jobs = sorted(
        (r for r in data.new_today if r.job.tier is Tier.C),
        key=lambda r: (-(r.job.match_score or 0), r.job.job_id),
    )
    if c_jobs:
        lines += ["", "C 级：" + "、".join(_job_link(record) for record in c_jobs)]
    if scout.by_tier and (scout.by_tier.get("Skip") or scout.by_tier.get("C")):
        skipped = scout.by_tier.get("C", 0) + scout.by_tier.get("Skip", 0)
        lines += [
            "",
            f"岗位雷达还评了 {skipped} 个 C / Skip 岗位：只标记为已处理，不建笔记，不算新岗位。",
        ]
    if scout.unscored and scout.packet_path:
        lines += ["", f"> [!info] 待评分岗位（{scout.unscored}）"]
        if scout.scored:
            lines.append("> Claude 已写好评分，导入后新岗位会出现在上面的表里。")
        else:
            lines.append(
                f"> 岗位雷达抓到 {scout.unscored} 个岗位，还没有评分（没有配置 OpenAI Key）。"
            )
            lines.append("> 在 Claude Code 里运行 `/morning-brief`，由 Claude 评分并导入。")
    return "\n".join(lines)


def _changes(data: _Data) -> str:
    if not data.changes:
        return "昨天到现在没有状态变化。"
    lines = []
    for change in data.changes:
        note = "（预览，尚未写入）" if change.preview else ""
        lines.append(
            f"- **{change.day.isoformat()}** {_job_link(change.record)}："
            f"{_status_label(change.old)} → {_status_label(change.new)}{note}"
        )
    return "\n".join(lines)


def _due_line(record: JobRecord, today: date) -> str:
    return (
        f"> - {_job_link(record)} · {_event(record)} {_when(record, today)} · "
        f"{_status_label(record.job.status)}"
    )


def _today_title(records: Sequence[JobRecord]) -> str:
    kinds = {_is_deadline(record) for record in records}
    if kinds == {True}:
        return "今天截止"
    return "今天面试" if kinds == {False} else "今天截止 / 面试"


def _status_hint(record: JobRecord) -> str:
    """``记得更新状态：`landed vault set-status <job_id> <状态>``` with the options (the
    callout title and the date already say the interview is over)."""
    job = record.job
    options = " / ".join(status.value for status in allowed_targets(job.status))
    return f"记得更新状态：`landed vault set-status {job.job_id} <状态>`（<状态> 可选 {options}）"


def _due(data: _Data) -> str:
    blocks: list[str] = []
    if data.overdue:
        rows = [_due_line(r, data.today) for r in data.overdue]
        blocks.append("\n".join([f"> [!danger] 已逾期（{len(rows)}）", *rows]))
    if data.due_today:
        rows = [_due_line(r, data.today) for r in data.due_today]
        title = _today_title(data.due_today)
        blocks.append("\n".join([f"> [!warning] {title}（{len(rows)}）", *rows]))
    if not blocks:
        soon = data.soon
        line = "今天没有截止事项。"
        if soon:
            line += f"7 天内还有 {len(soon)} 项，见「{SECTION_COUNTDOWN}」。"
        else:
            line += "未来 7 天也没有。"
        blocks.append(line)
    if data.passed:
        rows = [
            f"> - {_job_link(r)} · {_event(r)} {_when(r, data.today)}：{_status_hint(r)}"
            for r in data.passed
        ]
        blocks.append("\n".join([f"> [!info] 面试已过（{len(rows)}）", *rows]))
    return "\n\n".join(blocks)


def _days(record: JobRecord, today: date) -> int:
    deadline = record.job.next_deadline
    return (deadline - today).days if deadline is not None else 10**6


def _prep_cell(record: JobRecord, fresh: set[str]) -> str:
    """The prep doc link for a table cell (via ``board.note_link``: risky names URL-encoded)."""
    job = record.job
    match = _WIKILINK_TARGET.search(job.prep_doc or "")
    if match:
        target = match.group(1).strip().removesuffix(".md")
        # Obsidian link targets always use forward slashes, even on Windows.
        doc = PurePosixPath(f"{target}.md")
        label = "备战手册（今天新生成）" if doc.stem in fresh else "备战手册"
        return board.note_link(doc, label, table=True)
    return "待生成" if job.status in _INTERVIEWS else "—"


def _countdown_table(data: _Data, fresh: set[str]) -> str:
    if not data.upcoming:
        nothing = f"未来 {UPCOMING_DAYS} 天没有截止或面试。"
        if not data.records:
            return nothing + "先在 Claude Code 里运行 `/scout` 找岗位。"
        return nothing + f"去 {_BOARD_LINK} 挑一个 A 级岗位运行 `/tailor`。"
    lines = [
        "| 截止/面试日 | 岗位 | 事项 | 状态 | 备战手册 |",
        "| :-- | :-- | :-- | :-- | :-- |",
    ]
    for record in data.upcoming:
        when = _when_cell(record, data.today)
        if _days(record, data.today) <= SOON_DAYS:
            when = f"**{when}**"
        lines.append(
            f"| {when} | {_job_link(record, table=True)} | {_event(record)} | "
            f"{_status_label(record.job.status)} | {_prep_cell(record, fresh)} |"
        )
    return "\n".join(lines)


def _costs(costs: CostSummary) -> str:
    day = costs.day.isoformat()
    if costs.error:  # unknown is never $0.00, and a month total would be just as wrong
        return (
            f"- 花费未知：读不到 {day} 的用量记录（{costs.error}）。"
            "运行 `landed doctor` 检查数据库。"
        )
    if not costs.calls:
        first = f"- 昨日（{day}）没有 LLM 调用，花费 $0.00。"
    else:
        parts = " · ".join(
            f"{_PURPOSES.get(p, board.safe_label(p, limit=24))} {_usd(c)}（{n} 次）"
            for p, c, n in costs.by_purpose
        )
        failed = f"（失败 {costs.failed_calls} 次）" if costs.failed_calls else ""
        total = _usd(costs.total_usd)
        first = f"- 昨日（{day}）合计 **{total}**，{costs.calls} 次调用{failed}：{parts}"
    second = f"- 本月累计 {_usd(costs.month_usd)}（截至今天） · 每日预算 {_usd(costs.budget_usd)}"
    return f"{first}\n{second}"


def _run_lines(steps: Sequence[StepResult], invalid: Sequence[Path] = ()) -> str:
    lines = []
    for step in steps:
        token = ui.LEVEL_TOKENS[step_level(step)]
        when = f" {step.at}" if step.at else ""
        label = safe_inline(step.label, limit=80)
        line = f"- {token.emoji} **{label}**{when} · {_diagnostic(step.summary)}"
        fixes = [_diagnostic(part) for part in fix_lines(step)]
        if fixes:  # one continuation line per line of the fix (the list item keeps them together)
            line += "\n  修复：" + "\n  ".join(fixes)
        lines.append(line)
    if invalid:
        token = ui.LEVEL_TOKENS["warning"]
        lines.append(
            f"- {token.emoji} **岗位笔记** · {len(invalid)} 篇格式有误，这份晨报没有算上它们\n"
            "  修复：运行 `landed vault validate` 查看并修复"
        )
    if not lines:
        return "今天还没有运行同步步骤，这份晨报只根据 vault 生成。"
    return "\n".join(lines)


def _failures(steps: Sequence[StepResult]) -> str:
    failed = [s for s in steps if s.status == "failed"]
    if not failed:
        return ""
    rows = [f"> [!danger] 运行出错（{len(failed)}）"]
    for step in failed:
        label = safe_inline(step.label, limit=80)
        row = f"> - **{label}**：{_diagnostic(step.what or step.summary).rstrip('。')}"
        fixes = fix_lines(step)
        if fixes:
            row += f"。修复：{_diagnostic(fixes[0])}"
        rows.append(row)
    return "\n".join(rows)


@dataclass(frozen=True)
class _Line:
    """One summary bullet: ``md`` for the ``[!summary]`` callout, ``plain`` for the terminal and
    ``--json``, ``short`` for a notification when ``plain`` would not fit (empty: use ``plain``)."""

    md: str
    plain: str
    short: str = ""

    @property
    def notify(self) -> str:
        return self.short or self.plain


def _same(text: str) -> _Line:
    """A bullet made only of our own words and numbers (identical in every form)."""
    return _Line(text, text)


def _deadline_line(record: JobRecord, today: date) -> _Line:
    when = _when(record, today)
    company = record.job.company_name
    return _Line(
        f"{board.safe_label(company, limit=24)} · {_event(record)} {when}",
        f"{board.plain_label(company, limit=24)} · {_event(record, plain=True)} {when}",
    )


def _iso_day(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _prep_line(missing: Sequence[StepResult], data: _Data) -> _Line | None:
    """The bullet for prep docs that could not be written for a live interview (with the
    real ``/prep`` command; never a placeholder or a test fixture)."""
    live: list[tuple[StepResult, JobRecord | None, str]] = []
    for step in missing:
        job_id = str(step.data.get("job_id") or step.name.split(":", 1)[1])
        job_id = job_id if _JOB_ID.fullmatch(job_id) else ""
        record = data.record(job_id) if job_id else None
        if record is not None and (
            record.job.status not in _INTERVIEWS or _days(record, data.today) < 0
        ):
            continue  # the interview is over or the job moved on: nothing to prepare
        live.append((step, record, job_id))
    if not live:
        return None
    if len(live) > 1:
        return _Line(
            f"{len(live)} 个面试的备战手册没有生成，命令见[[#{SECTION_RUNS}|{SECTION_RUNS}]]",
            f"{len(live)} 个面试的备战手册没有生成，命令见晨报的运行记录",
        )
    step, record, job_id = live[0]
    name = record.job.company_name if record else step.label.split(" · ", 1)[-1]
    stage = step.data.get("stage") or (_PREP_STAGE.get(record.job.status) if record else None)
    when = _iso_day(step.data.get("date")) or (record.job.next_deadline if record else None)
    command = prep_fix(job_id or None, str(stage) if stage else None, when)
    company_md, company = board.safe_label(name, limit=24), board.plain_label(name, limit=24)
    plain = f"{company} 的备战手册没有生成：在 Claude Code 里运行 {command}"
    short = f"{company} 的备战手册没有生成：运行 /prep（命令见晨报）"
    return _Line(
        f"{company_md} 的备战手册没有生成：在 Claude Code 里运行 `{command}`",
        plain,
        "" if len(plain) <= notifier.LINE_MAX else short,
    )


def _passed_line(data: _Data) -> _Line | None:
    """「<公司> 面试已过 N 天：记得更新状态」, linked to the 面试已过 callout in 今日截止."""
    if not data.passed:
        return None
    if len(data.passed) > 1:
        text = f"{len(data.passed)} 个面试已过：记得更新状态"
        return _Line(f"[[#{SECTION_DUE}|{text}]]", text)
    record = data.passed[0]
    days = -_days(record, data.today)
    name = record.job.company_name
    tail = f" 面试已过 {days} 天：记得更新状态"
    return _Line(
        f"[[#{SECTION_DUE}|{board.safe_label(name, limit=24)}{tail}]]",
        f"{board.plain_label(name, limit=24)}{tail}",
    )


def _cost_line(costs: CostSummary) -> _Line | None:
    """Last bullet, only when the cost is unknown, above $0 or near the daily budget."""
    if costs.error:
        return _same("昨日花费未知（读不到用量记录）")
    total, budget = costs.total_usd, costs.budget_usd
    if budget > 0 and total >= budget:
        return _same(f"昨日花费 {_usd(total)}，超过每日预算 {_usd(budget)}")
    if budget > 0 and total >= _NEAR_BUDGET * budget:
        return _same(f"昨日花费 {_usd(total)}，接近每日预算 {_usd(budget)}")
    return _same(f"昨日花费 {_usd(total)}") if total > 0 else None


def _fillers(data: _Data, scout: _ScoutInfo, *, urgent: bool, new: bool) -> list[_Line]:
    """Bullets for a quiet day (the summary always has at least 3, ending with a next step;
    a passed interview's 「记得更新状态」 bullet is that next step, so `/tailor` is left out)."""
    lines: list[_Line] = []
    if not urgent:
        lines.append(_same(f"未来 {UPCOMING_DAYS} 天没有截止或面试"))
    if not new:
        lines.append(_same("今天没有新岗位" if scout.ran else "今天没有新岗位（岗位雷达没有运行）"))
    if data.passed:
        return lines
    if not data.records:
        lines.append(
            _Line(
                "下一步：在 Claude Code 里运行 `/scout` 找第一批岗位",
                "下一步：在 Claude Code 里运行 /scout 找第一批岗位",
            )
        )
    else:
        lines.append(
            _Line(
                f"下一步：去 {_BOARD_LINK} 挑一个 A 级岗位运行 `/tailor`",
                "下一步：去投递进度看板挑一个 A 级岗位运行 /tailor",
            )
        )
    return lines


def _summary_lines(
    data: _Data, steps: Sequence[StepResult], scout: _ScoutInfo, costs: CostSummary
) -> list[_Line]:
    """At most 5 bullets in a fixed priority order (DESIGN_SYSTEM §8.5): deadlines (≤ 2),
    failed steps, 待人工确认, a missing prep doc, a passed interview, new jobs, status changes,
    then the cost. New jobs rank above status changes only when they include an A or B job."""
    lines: list[_Line] = []
    urgent = [*data.overdue, *data.due_today, *data.soon]
    lines += [_deadline_line(r, data.today) for r in urgent[:2]]
    failed = [
        STEP_LABELS.get(s.name.split(":", 1)[0]) or board.plain_label(s.label, limit=20)
        for s in steps
        if s.status == "failed"
    ]
    if failed:
        kinds = "、".join(dict.fromkeys(failed))
        lines.append(
            _Line(
                f"{len(failed)} 步出错：{board.safe_label(kinds)}"
                f"（见[[#{SECTION_RUNS}|{SECTION_RUNS}]]）",
                f"{len(failed)} 步出错：{kinds}（见运行记录）",
            )
        )
    if data.pending:
        text = f"待人工确认 {data.pending} 项：需要你决定"
        lines.append(_Line(f"[[#{PENDING_SECTION}|{text}]]", text))
    prep = _prep_line([s for s in steps if _missing_prep(s)], data)
    if prep is not None:
        lines.append(prep)
    passed = _passed_line(data)
    if passed is not None:
        lines.append(passed)
    total, tiers = _new_count(data)
    news: list[_Line] = []
    if total:
        news.append(_same(f"新岗位 {total} 个：{tiers}"))
    elif scout.unscored and not scout.scored:
        news.append(_same(f"{scout.unscored} 个抓到的岗位等待 Claude 评分"))
    changes: list[_Line] = []
    real = [c for c in data.changes if not c.preview]
    if real:
        first = real[0]
        name, new = first.record.job.company_name, ui.STATUS_TOKENS[first.new.value].label_zh
        more = f" 等 {len(real)} 个" if len(real) > 1 else ""
        changes.append(
            _Line(
                f"状态变化：{board.safe_label(name, limit=20)} → {new}{more}",
                f"状态变化：{board.plain_label(name, limit=20)} → {new}{more}",
            )
        )
    lines += [*news, *changes] if data.new_ab else [*changes, *news]
    cost = _cost_line(costs)
    room = 3 - len(lines) - (cost is not None)
    if room > 0:
        lines += _fillers(data, scout, urgent=bool(urgent), new=bool(total))[-room:]
    if cost is not None:
        lines.append(cost)
    return lines[: notifier.LINES_MAX]


def _headline(data: _Data) -> str:
    """The conclusion: the two most urgent facts (待人工确认 before new jobs), never "nothing
    urgent" while items wait for the user."""
    parts: list[str] = []
    if data.overdue:
        parts.append(f"{len(data.overdue)} 项已逾期")
    if data.due_today:
        parts.append(f"{len(data.due_today)} 项{_today_title(data.due_today)}")
    if data.soon:
        parts.append(f"7 天内 {len(data.soon)} 项截止或面试")
    if data.pending:
        parts.append(f"待人工确认 {data.pending} 项")
    total, _tiers = _new_count(data)
    if total:
        parts.append(f"新岗位 {total} 个")
    if not parts:
        return "今天没有紧急事项"
    return "，".join(parts[:2])


def _summary_callout(headline: str, lines: Sequence[_Line], moment: datetime) -> str:
    rows = ["> [!summary] 今日重点", f"> **{headline}**"]
    rows += [f"> - {line.md}" for line in lines]
    rows += [
        ">",
        f"> 更新于 {moment.strftime('%Y-%m-%d %H:%M')} · 数据来自 02_Jobs 与今天的运行记录 · "
        f"[[🎯 求职总控台|求职总控台]] · {_BOARD_LINK}",
    ]
    return "\n".join(rows)


# ── build ───────────────────────────────────────────────────────────────────────────────────


def build_briefing(
    settings: Settings,
    *,
    today: date,
    sync: SyncReport | None = None,
    scout: ScoutReport | None = None,
    prep_paths: Sequence[str | Path] = (),
    steps: Sequence[StepResult] = (),
    now: datetime | None = None,
    write: bool = True,
    top_n: int = TOP_N,
) -> Briefing:
    """Render (and unless ``write`` is False, write) today's briefing.

    ``sync`` / ``scout`` are this morning's reports (a dry-run sync adds its would-be status
    changes, marked 预览); ``prep_paths`` are the prep docs generated today; ``steps`` fill
    ``## 运行记录``. ``待人工确认``, ``我的笔记`` and user sections of an existing briefing are
    kept; a hand-edited generated part is backed up first.

    Raises:
        VaultError: the vault is missing or the briefing cannot be written.
    """
    vault = settings.paths
    moment = now or datetime.now(settings.tz)
    path = briefing_path(vault, today)
    data = _collect(vault, today, sync)
    existing = _read_existing(path)
    pending = _pending_section(existing)
    data.pending = len(_OPEN_TASK.findall(pending))
    scout_info = _scout_info(scout, steps, vault)
    costs = read_costs(
        settings.db_path,
        today - timedelta(days=1),
        today=today,
        budget_usd=settings.llm_daily_budget_usd,
    )
    fresh = {Path(str(p)).name.removesuffix(".md") for p in prep_paths}
    headline = _headline(data)
    lines = _summary_lines(data, steps, scout_info, costs)
    failed = any(s.status == "failed" for s in steps)
    preamble_parts = [f"# ☀️ 晨报 · {today.isoformat()}", _summary_callout(headline, lines, moment)]
    if failed:
        preamble_parts.append(_failures(steps))
    preamble = "\n" + "\n\n".join(preamble_parts) + "\n\n"
    bodies = {
        SECTION_NEW: _new_jobs(data, scout_info, top_n),
        SECTION_CHANGES: _changes(data),
        SECTION_DUE: _due(data),
        SECTION_COUNTDOWN: _countdown_table(data, fresh),
        SECTION_COST: _costs(costs),
        SECTION_RUNS: _run_lines(steps, data.invalid),
    }
    generated = {title: f"## {title}\n\n{body}" for title, body in bodies.items()}
    anchored, tail = _user_sections(existing)
    blocks: list[str] = [*anchored.get(None, [])]
    for title in _ORDER:
        blocks.append(pending if title == PENDING_SECTION else generated[title])
        blocks += anchored.get(title, [])
    blocks.append(tail or f"## {MY_NOTES}\n\n{_NOTES_HINT}")
    content = preamble + "\n\n".join(block for block in blocks if block) + "\n"
    digest = _hash([preamble, *generated.values()])
    counts: dict[str, int] = {
        "new_jobs": _new_count(data)[0],
        "status_changes": len([c for c in data.changes if not c.preview]),
        "overdue": len(data.overdue),
        "due_today": len(data.due_today),
        "upcoming": len(data.upcoming),
        "within_7d": len(data.overdue) + len(data.due_today) + len(data.soon),
        "passed_interviews": len(data.passed),
        "pending": data.pending,
        "invalid_notes": len(data.invalid),
    }
    cost = None if costs.error else round(costs.total_usd, 4)
    metadata = _metadata(existing, today, moment, counts, cost=cost, digest=digest)
    note = vault_io.Note(
        path=path,
        metadata=metadata,
        content=content,
        raw_frontmatter=existing.raw_frontmatter if existing else None,
        newline=existing.newline if existing else "\n",
    )
    markdown = vault_io.render_note(note)
    level: Level = "warning" if failed or data.overdue else "info"
    emoji = "⚠️" if level == "warning" else "☀️"
    title = f"{emoji} 晨报：{headline}"
    if failed:
        title = f"⚠️ 晨报部分完成：{headline}"
    briefing = Briefing(
        markdown=markdown,
        summary_lines=[line.plain for line in lines],
        notify_lines=[line.notify for line in lines],
        path=path,
        headline=headline,
        title=title,
        level=level,
        counts=counts,
        llm_cost_yesterday=cost,
    )
    if not write:
        return briefing
    backup = None
    if existing is not None and _hand_edited(existing):
        backup = _backup(vault, existing, path, moment)
    vault_io.atomic_write_text(path, markdown)
    return briefing.model_copy(update={"written": True, "backup_path": backup})


def _metadata(
    existing: _Existing | None,
    today: date,
    moment: datetime,
    counts: dict[str, int],
    *,
    cost: float | None,
    digest: str,
) -> dict[str, Any]:
    old = existing.metadata if existing else {}
    classes = old.get("cssclasses")
    css = list(classes) if isinstance(classes, list) else []
    css += [c for c in CSS_CLASSES if c not in css]
    ours: dict[str, Any] = {
        "type": "briefing",
        "date": today,
        "cssclasses": css,
        "generated": moment.strftime("%Y-%m-%d %H:%M"),
        "new_jobs": counts["new_jobs"],
        "status_changes": counts["status_changes"],
        "deadlines_7d": counts["within_7d"],
        "pending": counts["pending"],
        "llm_cost_yesterday": cost,  # null: the usage ledger could not be read
        "landed_hash": digest,
    }
    for key, value in old.items():
        ours.setdefault(key, value)
    return ours


# ── the morning run ─────────────────────────────────────────────────────────────────────────


def _load_state(vault: VaultPaths, day: date) -> list[StepResult]:
    path = _state_path(vault, day)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        return [StepResult.model_validate(item) for item in doc.get("steps", [])]
    except (OSError, ValueError, ValidationError, AttributeError):
        return []


def _save_state(vault: VaultPaths, day: date, steps: Sequence[StepResult]) -> None:
    doc = {
        "version": _STATE_VERSION,
        "date": day.isoformat(),
        "steps": [step.model_dump(mode="json", exclude={"earlier"}) for step in steps],
    }
    vault_io.atomic_write_text(
        _state_path(vault, day), json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    )


def _step_rank(step: StepResult) -> tuple[int, str]:
    base = step.name.split(":", 1)[0]
    order = ("gmail", "scout", "prep", "excel", "board")
    return (order.index(base) if base in order else len(order), step.name)


def _merge_steps(earlier: Sequence[StepResult], current: Sequence[StepResult]) -> list[StepResult]:
    """This run's results, except steps it skipped by request: those keep today's earlier result."""
    merged: dict[str, StepResult] = {
        s.name: s.model_copy(update={"earlier": True}) for s in earlier
    }
    for step in current:
        if step.requested and step.name in merged and not merged[step.name].requested:
            continue
        merged[step.name] = step
    if any(name.startswith("prep:") for name in merged):
        merged.pop("prep", None)
    return sorted(merged.values(), key=_step_rank)


def _error_step(name: str, label: str, err: LandedError, at: str, **extra: Any) -> StepResult:
    missing = isinstance(err, MissingCredentialError)
    return StepResult(
        name=name,
        label=label,
        status="skipped" if missing else "failed",
        summary=f"已跳过：{err.what}" if missing else f"出错：{err.what}",
        what=err.what,
        why=err.why or None,
        fix=_clean_fix(err.fix),
        code=err.code,
        at=at,
        **extra,
    )


def _preferences_step(settings: Settings, err: LandedError, at: str) -> StepResult | None:
    """The radar did not scrape because ``Job_Preferences.md`` is missing or still the example
    (a fictional candidate's searches): a warning (!) with ``landed doctor``'s cause and fix —
    for a missing file the same ``cp -n`` copy of the example — and the rest of the brief runs.
    ``None`` for any other error (a step that failed)."""
    path = settings.paths.job_preferences
    fix: str | None = err.fix
    if err.code == EXAMPLE_PREFERENCES:  # the reason is doctor.example_reason's
        summary = "已跳过：" + err.what.replace("`", "").removesuffix("。")
    elif (
        isinstance(err, VaultError) and err.details.get("path") == str(path) and not path.is_file()
    ):
        summary = f"已跳过：未找到 {path.name}，没有抓取新岗位"
        command = doctor.copy_example_command(path)
        if command:
            fix = (
                f"复制示例（不覆盖已有文件）：`{command}`\n"
                "再把关键词和城市改成你自己的，然后运行 `landed doctor` 确认。"
            )
    else:
        return None
    return StepResult(
        name="scout",
        label=STEP_LABELS["scout"],
        status="attention",
        summary=summary,
        what=err.what,
        why=err.why or None,
        fix=_clean_fix(fix),
        code=err.code,
        at=at,
        data={"not_run": True},
    )


def _crash_step(name: str, label: str, exc: Exception, at: str) -> StepResult:
    logger.warning("Morning brief step %s crashed (%s)", name, type(exc).__name__)
    what = f"意外错误 {type(exc).__name__}"
    return StepResult(
        name=name,
        label=label,
        status="failed",
        summary=f"出错：{what}",
        what=what,
        why=redact(str(exc))[:200] or None,
        fix="加 `--verbose` 重新运行 `landed brief run` 查看详情，或运行 `landed doctor`。",
        code="unexpected_error",
        at=at,
    )


def _skipped(name: str, reason: str, at: str) -> StepResult:
    return StepResult(
        name=name,
        label=STEP_LABELS[name],
        status="skipped",
        summary=reason,
        at=at,
        requested=True,
    )


def _gmail_step(report: SyncReport, at: str) -> StepResult:
    parts = [f"扫描 {report.scanned} 封"]
    if report.changed_jobs:
        parts.append(f"{report.changed_jobs} 个岗位改了状态")
    if report.new_pending:
        parts.append(f"{report.new_pending} 封待你确认")
    if report.new_interviews:
        parts.append(f"{len(report.new_interviews)} 个新的 OA / 面试邀请")
    if report.dry_run:
        parts.append("预览，未写入")
    status: StepStatus = "attention" if report.warnings else "ok"
    summary = "，".join(parts)
    if report.warnings:
        summary += f"；{len(report.warnings)} 条提示：{report.warnings[0]}"
    return StepResult(
        name="gmail",
        label=STEP_LABELS["gmail"],
        status=status,
        summary=summary,
        at=at,
        data={
            "scanned": report.scanned,
            "changed": report.changed_jobs,
            "new_pending": report.new_pending,
            "new_interviews": list(report.new_interviews),
            "dry_run": report.dry_run,
        },
    )


def _scout_step(report: ScoutReport, at: str) -> StepResult:
    # 「新岗位」 is reserved for the briefing's one number (job notes of today); the radar counts
    # postings it had not seen before.
    tiers = _tiers_text(dict(report.by_tier))
    known = len(report.tracked) + report.in_vault  # postings with a note in the vault
    if report.dry_run:
        summary = f"预览：{report.new} 个没见过的岗位（未评分、未建笔记）"
    elif report.packet_path and report.unscored:
        summary = f"{report.unscored} 个没见过的岗位等待 Claude 评分"
        if report.created:
            summary = f"新建 {len(report.created)} 篇岗位笔记；" + summary
    elif known and not report.scored and not report.failed:
        # every posting it found already has a note (yours, or one /scout filed before the seen
        # state was lost), as `scout` says it
        summary = f"找到的 {known} 个岗位都已有你的笔记，没有改动"
    elif report.new:
        scored = f"评了 {report.new} 个没见过的岗位" + (f"（{tiers}）" if tiers else "")
        # 「新建 0 篇岗位笔记」 is left out when the notes failed: the failure below says it
        made = report.created or not report.failed
        summary = scored + (f"，新建 {len(report.created)} 篇岗位笔记" if made else "")
        if known:
            summary += f"；{known} 个已有你的笔记，没有改动"
    else:
        summary = "没有抓到没见过的岗位"
    what = None  # the first note that failed (never a silent daily failure: read-only 03_Companies)
    if failures := note_failures(report):
        more = len(failures) - 1
        what = failures[0] + (f"（另有 {more} 个同样没写成）" if more else "")
    if report.failed:  # the reason is shown with it: the run lines show summary + fix only
        tail = f"：{what}" if what else "，下次运行会重试"
        summary += f"；{failed_text(report.failed, report.incomplete)}{tail}"
    problem = report.scoring_error or report.errors or report.warnings or report.failed
    status: StepStatus = "attention" if (problem or report.unscored) else "ok"
    fix = None
    if report.packet_path and report.unscored and not report.dry_run:
        fix = "在 Claude Code 里运行 `/morning-brief`（Claude 评分后导入）"
    if report.scoring_error:
        fix = str(report.scoring_error.get("fix") or fix or "") or None
    if what:
        which, then = retry_text(report.failed, report.incomplete)
        retry = (
            f"按上面的提示处理后重新运行 `landed scout run`，{which}{then}（明天的晨报也会重试）"
        )
        fix = "\n".join(line for line in (retry, fix) if line)
    return StepResult(
        name="scout",
        label=STEP_LABELS["scout"],
        status=status,
        summary=summary,
        what=what,
        fix=fix,
        at=at,
        data={
            "new": report.new,
            "created": list(report.created),
            "by_tier": dict(report.by_tier),
            "unscored": report.unscored,
            "packet_path": report.packet_path,
            "scores_path": report.scores_path,
            "dry_run": report.dry_run,
        },
    )


def _ingest_command(packet: str, scores: str | None) -> str:
    """``uv run landed --json scout ingest --packet …`` (quoted by ``scout.ingest_command``);
    ``--scores`` only when ingest cannot find the scores file by itself."""
    command = "uv run landed --json " + ingest_command(packet).removeprefix("landed ")
    if scores and not scores.startswith(".landed/"):
        command += f" --scores {shlex.quote(scores)}"
    return command


def _notification(
    settings: Settings, briefing: Briefing, vault: VaultPaths
) -> notifier.Notification:
    title = briefing.title
    if len(title) > notifier.MACOS_SUBTITLE_MAX and "，" in briefing.headline:
        # Keep the most urgent fact whole rather than letting a channel cut the title.
        title = title.removesuffix(briefing.headline) + briefing.headline.split("，", 1)[0]
    return notifier.Notification(
        title=title,
        lines=briefing.notify_lines or briefing.summary_lines,
        url=notifier.obsidian_url(vault, briefing.path),
        level=briefing.level,
        link_text="打开今日晨报",
    )


# A path inside an error message (absolute, ~, a Windows drive, or relative with a folder), with
# its backticks or quotes; "/prep" or "A / B" are not paths. Notifications never carry them (8A).
_PATH_PART = r"[^\s/\\`'\"，。；：、（）()]"
_QUOTED_PATHS = (
    # A path in backticks may hold spaces: the whole span is one path (`/prep x` is not one:
    # it needs a second separator before the first space).
    re.compile(r"`(?:(?:~|[A-Za-z]:)?[/\\][^\s`/\\]*[/\\]|[\w.-]+[/\\])[^`\n]*`"),
    # The same in quotes ('…' as in an OSError message, "…").
    re.compile(r"(['\"])(?:(?:~|[A-Za-z]:)?[/\\][^\s'\"/\\]*[/\\]|[\w.-]+[/\\])[^'\"\n]*\1"),
)
# An unquoted path may go on after a single space ("/Users/me/My Vault"): the next word belongs
# to it unless it starts with CJK / full-width text, the path so far ends in a known file
# extension, or the word ends a sentence (its trailing ".,;:!?" stays visible).
_CJK = "\u2e80-\u9fff\uf900-\ufaff\ufe30-\ufe4f\uff00-\uffef"
_NEXT_WORD = re.compile(rf" (?![{_CJK}])({_PATH_PART}+(?:[/\\]{_PATH_PART}*)*)")
# (pattern, separators a match needs before it may take in the words after it)
_BARE_PATHS = (
    # ~/x or C:\x: a path from its first segment on
    (re.compile(rf"(?<![\w.])(?:~|[A-Za-z]:)[/\\]{_PATH_PART}+(?:[/\\]{_PATH_PART}*)*"), 1),
    (re.compile(rf"`?(?<![\w.])[/\\](?:{_PATH_PART}+[/\\])+{_PATH_PART}*`?"), 2),
    # "/My Vault/x": one top folder, then a spaced word with a separator ("/prep x" is no path)
    (re.compile(rf"(?<![\w.])[/\\]{_PATH_PART}+(?= (?![{_CJK}]){_PATH_PART}+[/\\])"), 1),
    (re.compile(rf"`?(?<![\w/.~])[\w.-]+(?:[/\\]{_PATH_PART}+)+`?"), 2),  # A/B stays as it is
)
_FILE_EXT = re.compile(
    r"\.(?:md|json|jsonl|db|sqlite3?|xlsx?|csv|txt|pdf|log|html?|ya?ml|toml|plist|py|sh|png"
    r"|jpe?g|docx?|zip|env|ics|eml|lock|ini|cfg)(?:-wal|-shm|-journal)?$",
    re.IGNORECASE,
)
_SENTENCE_END = ".,;:!?"
_STOP = _SENTENCE_END + "`"
_HIDDEN_PATH = "（路径已隐藏）"


def _path_end(text: str, end: int) -> int:
    """Where a bare path that ends at ``end`` really ends, single spaces included."""
    while not _FILE_EXT.search(text, max(0, end - 16), end) and text[end - 1] not in _STOP:
        word = _NEXT_WORD.match(text, end)
        if word is None:
            break
        token = word.group(1)
        kept = token.rstrip(_SENTENCE_END)
        if not kept:
            break
        end = word.start(1) + len(kept)
        if kept != token:  # "…/My Vault." ends the sentence
            break
    return end


def _hide_bare(text: str, pattern: re.Pattern[str], separators: int) -> str:
    parts: list[str] = []
    pos = 0
    while (match := pattern.search(text, pos)) is not None:
        end = match.end()
        if len(re.findall(r"[/\\]", match.group(0))) >= separators:
            end = _path_end(text, end)
        parts += [text[pos : match.start()], _HIDDEN_PATH]
        pos = end
    parts.append(text[pos:])
    return "".join(parts)


def _scrub_paths(text: str, vault: VaultPaths | None = None) -> str:
    """``text`` without file paths: a notification never carries the user's folders.

    Paths in backticks or quotes are hidden whole. An unquoted path that holds single spaces
    (``/Users/me/My Vault``) is hidden up to the first CJK text, sentence end or known file
    extension (:func:`_path_end`), so its last word never leaks; English words right after an
    unquoted folder may be hidden with it (the safe side).
    """
    if vault is not None:
        for root in sorted({str(vault.root.resolve()), str(vault.root)}, key=len, reverse=True):
            text = text.replace(root, "vault")
    for pattern in _QUOTED_PATHS:
        text = pattern.sub(_HIDDEN_PATH, text)
    for pattern, separators in _BARE_PATHS:
        text = _hide_bare(text, pattern, separators)
    # Two paths in a row (or one split at a double space): one placeholder.
    return re.sub(rf"{_HIDDEN_PATH}(?:\s+{_HIDDEN_PATH})+", _HIDDEN_PATH, text)


def _missing_vault(vault: VaultPaths) -> VaultError:
    """The same error every vault command gives for a missing vault (``vault_io``'s wording)."""
    return vault_io.missing_vault_error(vault)


def _error_notification(err: LandedError, vault: VaultPaths | None = None) -> notifier.Notification:
    """``❌ 晨报未完成：<cause>``: what happened plus a fixed next step, no local paths and no
    Markdown (the details stay in the terminal and the log). No 「为什么」 on purpose: the
    reason can quote exception text and paths (DESIGN_SYSTEM §8.5). Lines end without 「。」,
    because macOS joins them with 「；」."""
    plain = _scrub_paths(err.what, vault).replace("`", "")
    what = board.plain_label(plain, limit=120).rstrip("。") or _NOT_WRITTEN
    first = re.split(r"[，。；：]", what, maxsplit=1)[0] or what  # the first clause: the cause
    if len(first) > _TITLE_CAUSE_MAX:  # the file is named in the line; the title says which
        first = _FILE_NAME.sub(_BRIEFING_FILE, first).strip()
    if _HIDDEN_PATH in first or not first:  # a title never carries the placeholder
        first = _NOT_WRITTEN
    cause = board.plain_label(first, limit=_TITLE_CAUSE_MAX)
    return notifier.Notification(
        title=f"{_ERROR_TITLE}：{cause}",
        lines=[f"发生了什么：{what}", "下一步：在终端运行 landed brief run 查看原因和修复方法"],
        level="error",
    )


def _derived_views(
    run: BriefRunners,
    vault: VaultPaths,
    day: date,
    moment: datetime,
    progress: Callable[[str], None],
) -> list[StepResult]:
    """Re-export ``tracker.xlsx`` and re-render the Kanban board (each step isolated; a board
    backup is stamped with the brief's own clock)."""
    results: list[StepResult] = []
    at = _clock(moment)
    for name in ("excel", "board"):
        label = STEP_LABELS[name]
        if name == "excel" and not vault.jobs.is_dir():  # a new vault: nothing to export yet
            results.append(_skipped(name, "还没有岗位笔记（没有 02_Jobs），跳过 Excel", at))
            continue
        progress(f"正在更新{label}")
        try:
            target = run.excel(vault, day) if name == "excel" else run.board(vault, moment)
        except LandedError as err:
            results.append(_error_step(name, label, err, at))
        except Exception as exc:  # one broken step never stops the brief
            results.append(_crash_step(name, label, exc, at))
        else:
            backup = target.backup_path if isinstance(target, board.BoardResult) else None
            target = target.path if isinstance(target, board.BoardResult) else target
            summary = f"已刷新 {board.vault_rel(target, vault)}"
            if backup is None:
                results.append(
                    StepResult(name=name, label=label, status="ok", summary=summary, at=at)
                )
                continue
            results.append(
                StepResult(
                    name=name,
                    label=label,
                    status="attention",
                    summary=summary + "；旧看板里有手动加的内容，已另存一份",
                    fix=f"手动内容已另存为：`{board.vault_rel(backup, vault)}`。"
                    "以后写进晨报的「我的笔记」，看板每次都会重新生成。\n"
                    f"{board.HIDDEN_FOLDER_HINT}。",
                    at=at,
                    data={"backup_path": board.vault_rel(backup, vault)},
                )
            )
    return results


def run_morning_brief(  # noqa: PLR0912, PLR0915 - one linear pipeline, every step isolated
    settings: Settings,
    *,
    steps: Collection[str] = DEFAULT_STEPS,
    notify: bool = True,
    today: date | None = None,
    now: datetime | None = None,
    dry_run: bool = False,
    runners: BriefRunners | None = None,
    on_step: Callable[[str], None] | None = None,
) -> MorningBrief:
    """Gmail sync → scout → prep for new interviews → Excel + board → briefing → notification.

    ``steps`` picks the optional steps (``gmail``, ``scout``, ``prep``); Excel and the board
    always run (they are cheap derived views). Never applies, never opens the job-search Chrome,
    never fills a form, never writes Gmail. A failing step is recorded and the next one still
    runs; the day's step log is saved before the briefing is written (so a failed write keeps
    it). ``dry_run``: Gmail and scout preview only, no prep / Excel / board / briefing write /
    notification. ``notified`` is True when at least one channel accepted the notification.

    Raises:
        ValueError: an unknown step name.
        VaultError: the vault folder does not exist (checked first: no step runs, no step
            list), or the briefing itself could not be written (``details["steps"]`` lists the
            steps that ran). Either way a ``❌`` notification without local paths is sent
            first when ``notify`` (and not ``dry_run``).
    """
    unknown = set(steps) - DEFAULT_STEPS
    if unknown:
        msg = f"unknown morning brief steps: {sorted(unknown)}"
        raise ValueError(msg)
    run = runners or BriefRunners()
    vault = settings.paths
    if not vault.root.is_dir():  # one cause, one error: no step would find anything to read
        missing = _missing_vault(vault)
        if notify and not dry_run:
            run.send(_error_notification(missing, vault), settings)
        raise missing
    day = today or config_today(settings)
    moment = now or datetime.now(settings.tz)
    at = _clock(moment)
    results: list[StepResult] = []
    sync: SyncReport | None = None
    scout: ScoutReport | None = None
    prep_docs: list[str] = []

    def progress(label: str) -> None:
        if on_step is not None:
            on_step(label)

    # 1. Gmail (read-only)
    if "gmail" in steps:
        progress("正在同步 Gmail（只读）")
        try:
            sync = run.gmail(settings, day, dry_run)
            results.append(_gmail_step(sync, at))
        except LandedError as err:
            results.append(_error_step("gmail", STEP_LABELS["gmail"], err, at))
        except Exception as exc:  # one broken step never stops the brief
            results.append(_crash_step("gmail", STEP_LABELS["gmail"], exc, at))
    else:
        results.append(_skipped("gmail", "已跳过（--skip-gmail）", at))

    # 2. Scout
    if "scout" in steps:
        progress("正在抓取新岗位")
        try:
            scout = run.scout(settings, day, dry_run)
            results.append(_scout_step(scout, at))
        except LandedError as err:
            skipped = _preferences_step(settings, err, at)
            results.append(skipped or _error_step("scout", STEP_LABELS["scout"], err, at))
        except Exception as exc:
            results.append(_crash_step("scout", STEP_LABELS["scout"], exc, at))
    else:
        results.append(_skipped("scout", "已跳过（--skip-scout）", at))

    # 3. Prep for each new OA / interview invite (heuristic; never --force)
    new_interviews = list(sync.new_interviews) if sync is not None else []
    if not new_interviews:
        results.append(_skipped("prep", "没有新的 OA / 面试邀请", at))
    elif "prep" not in steps:
        results.append(_skipped("prep", "已跳过", at))
    elif dry_run:
        results.append(
            _skipped("prep", f"预览：会为 {len(new_interviews)} 个新邀请生成备战手册", at)
        )
    else:
        updates = {job.job_id: job for job in sync.jobs} if sync is not None else {}
        for job_id in new_interviews:
            update = updates.get(job_id)
            company = board.safe_label(update.company if update else job_id, limit=30)
            name, label = f"prep:{job_id}", f"{STEP_LABELS['prep']} · {company}"
            stage = update.stage if update else None
            when = update.invite_date if update else None
            progress(f"正在为 {company} 生成备战手册")
            try:
                report = run.prep(settings, job_id, stage, when, day)
            except MissingCredentialError as err:  # no search key: a live interview, no doc
                results.append(
                    StepResult(
                        name=name,
                        label=label,
                        status="attention",
                        summary=f"没有生成备战手册：{err.what}",
                        what=err.what,
                        why=err.why or None,
                        fix=no_key_fix(job_id, stage, when),
                        code=err.code,
                        at=at,
                        data={
                            "job_id": job_id,
                            "stage": stage,
                            "date": when.isoformat() if when else None,
                            "missing_doc": True,
                        },
                    )
                )
            except ConfirmationRequired as err:
                results.append(
                    StepResult(
                        name=name,
                        label=label,
                        status="skipped",
                        summary="已有人工整理的备战手册，没有覆盖",
                        what=err.what,
                        fix=_clean_fix(err.fix),
                        code=err.code,
                        at=at,
                        data={"job_id": job_id, "kept": True},
                    )
                )
            except LandedError as err:
                results.append(_error_step(name, label, err, at, data={"job_id": job_id}))
            except Exception as exc:
                results.append(_crash_step(name, label, exc, at))
            else:
                prep_docs.append(report.path)
                verb = "已生成" if report.created else "已更新"
                results.append(
                    StepResult(
                        name=name,
                        label=label,
                        status="attention" if report.warnings else "ok",
                        summary=f"{verb}备战手册 {report.path}",
                        at=at,
                        data={"job_id": job_id, "path": report.path, "stage": report.stage},
                    )
                )

    # 4. Derived views (Excel tracker, Kanban board)
    if not dry_run:
        results.extend(_derived_views(run, vault, day, moment, progress))

    # 5. Today's step log (first: a failed briefing write must not lose it), then the briefing
    merged = _merge_steps(_load_state(vault, day), results)
    if not dry_run and vault.root.is_dir():  # never create a missing vault for the log
        try:
            _save_state(vault, day, merged)
        except LandedError as err:
            logger.warning("Morning brief step log not saved (%s)", err.code)
    progress("正在写今日晨报")
    try:
        briefing = build_briefing(
            settings,
            today=day,
            sync=sync,
            scout=scout,
            prep_paths=prep_docs,
            steps=merged,
            now=moment,
            write=not dry_run,
        )
    except LandedError as err:
        err.details["steps"] = [
            step.model_dump(mode="json", exclude={"requested", "data"}) for step in merged
        ]
        if notify and not dry_run:
            run.send(_error_notification(err, vault), settings)
        raise

    # 6. Notification
    sent: list[notifier.ChannelResult] = []
    if notify and not dry_run:
        progress("正在推送通知")
        sent = run.send(_notification(settings, briefing, vault), settings)

    scout_info = _scout_info(scout, merged, vault)
    scout_json: dict[str, Any] | None = None
    if scout_info.packet_path:
        scout_json = {
            "packet_path": scout_info.packet_path,
            "scores_path": scout_info.scores_path,
            "unscored": scout_info.unscored,
            "scored": scout_info.scored,
            "ingest_command": _ingest_command(scout_info.packet_path, scout_info.scores_path),
        }
    return MorningBrief(
        day=day,
        briefing=briefing,
        steps=merged,
        new_interviews=new_interviews,
        prep_docs=prep_docs,
        scout=scout_json,
        notifications=sent,
        notified=any(item.ok for item in sent),
        dry_run=dry_run,
        headless=is_headless(),
    )
