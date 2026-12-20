"""``/sync-gmail``: read job e-mails, match them to job notes, move statuses (INTERFACES §6).

Pipeline, oldest message first: list the IDs of every query and drop those already handled
(``processed_emails``) before fetching anything → local pre-filter → classify (rules; the cheap
LLM only when unsure and only the first time a message is seen) → match to a job note → decide.

**Evidence.** A status may change only on strong evidence:

* the Gmail thread is the job's ``gmail_thread_id`` (only ever stored from a strong match) and
  the sender is the company (a domain in its note) or a recruiting system, or
* the sender domain is listed in the company note's ``domains``, or
* an ATS sender (:data:`ATS_SENDER_DOMAINS` minus job boards) names the *full* company in its
  display name or subject, and the role matches or that company has a single live application.

A company name that merely appears in the text never changes anything (the e-mail goes to
待人工确认). Moves to Rejected and moves out of Offer need the thread, the company domain or ATS
+ role. Only a rule-confirmed category moves a status: the LLM alone never does. **Offer is never
set by sync**: an offer (rules or LLM) goes to 待人工确认 with the command that sets it (dated the
mail's day; for a job not at Onsite yet, the Onsite step first), because the rules cannot tell
whose offer it is. A pending item never suggests a command the state machine refuses. An e-mail
dated before the job was
discovered goes to 待人工确认; one older than the job's latest status change, or implying an
illegal transition, only adds a timeline line.

Pre-filtered mail (newsletters, promotions, your own mail) is recorded as processed and not
fetched again. **Writes** (never in a dry run): the timeline line (DESIGN_SYSTEM §8.2, e.g.
``状态 Applied → OA：收到 OA 邀请（HackerRank，截止 2026-12-24，90 分钟）``), then the
frontmatter (``status``, ``applied_date``, ``last_email_date``, ``next_deadline`` /
``next_deadline_label``, ``gmail_thread_id``), then the status history; then the message is
recorded in ``processed_emails``. Summaries are built from extracted facts, never from e-mail text.

**待人工确认.** Offers and unmatched, ambiguous, weak-evidence, low-confidence and suspicious
e-mails are listed in a ``[!question]`` callout under ``## 待人工确认`` of today's briefing. They
are never recorded as processed, so every sync evaluates them again (a new job note may match
them now) until the user ticks the item in a briefing; the next sync then records them as
resolved.
"""

from __future__ import annotations

import logging
import re
import shlex
from collections import deque
from collections.abc import Collection, Sequence
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Literal, TypeAlias

from pydantic import BaseModel, Field, ValidationError

from landed_agent import vault_io
from landed_agent.config import Settings, VaultPaths
from landed_agent.config import today as config_today
from landed_agent.dedup_store import DedupStore
from landed_agent.email_classifier import (
    CATEGORY_LABELS,
    LLM_UNCONFIRMED_REASON,
    EmailCategory,
    EmailClassification,
    classify,
)
from landed_agent.email_rules import find_company_names, name_in_text, prefilter
from landed_agent.errors import LandedError, SchemaValidationError, VaultError
from landed_agent.gmail_client import (
    ATS_SENDER_DOMAINS,
    JOB_BOARD_DOMAINS,
    MAX_PER_QUERY,
    EmailMessage,
    MessageSource,
    build_queries,
    domain_matches,
    fold_quotes,
    get_reader,
)
from landed_agent.llm import LLMClient
from landed_agent.logging_setup import RedactingFilter
from landed_agent.schemas import CompanyNote, JobRecord, JobStatus, TimelineEntry
from landed_agent.state_machine import ALLOWED_TRANSITIONS, allowed_targets, can_transition

__all__ = [
    "CATEGORY_TO_STATUS",
    "FILTERED_CATEGORY",
    "OFFER_REASON",
    "PENDING_CALLOUT",
    "PENDING_SECTION",
    "RESOLVED_CATEGORY",
    "CandidateNote",
    "JobUpdate",
    "MatchResult",
    "PendingItem",
    "SyncAction",
    "SyncReport",
    "briefing_marks",
    "load_companies",
    "match_email",
    "open_pending",
    "summarize",
    "sync_gmail",
    "write_pending",
]

logger = logging.getLogger(__name__)
logger.addFilter(RedactingFilter())

#: Status an e-mail of each category moves its job to (interview invites → Onsite when onsite).
CATEGORY_TO_STATUS: MappingProxyType[EmailCategory, JobStatus | None] = MappingProxyType(
    {
        "confirmation": JobStatus.APPLIED,
        "oa_invite": JobStatus.OA,
        "interview_invite": JobStatus.SCREEN,
        "rejection": JobStatus.REJECTED,
        "offer": JobStatus.OFFER,
        "recruiter_outreach": None,
        "other": None,
    }
)

#: ``date`` under another name, for annotations in models that have a field called ``date``.
Day: TypeAlias = date
#: How the job of an e-mail was found (only the first three are strong evidence).
Evidence: TypeAlias = Literal["thread", "domain", "ats", "name", "none"]

PENDING_SECTION = "待人工确认"
#: Title of the callout this module owns inside ``## 待人工确认`` (count appended).
PENDING_CALLOUT = "邮件待确认"
#: ``processed_emails.category`` of a pending e-mail the user ticked off in a briefing.
RESOLVED_CATEGORY = "resolved"
#: ``processed_emails.category`` of an e-mail the pre-filter dropped (newsletter, promotion, …).
FILTERED_CATEGORY = "filtered"
#: Reason of an offer e-mail: sync never sets Offer, and the mail may announce someone else's.
OFFER_REASON = (
    "看起来和 Offer 有关（也可能是 Offer 给了别人）：Offer 不会自动改状态，请你看过邮件后确认"
)
HISTORY_SOURCE = "gmail"
_INVITES = frozenset({"oa_invite", "interview_invite"})
#: A job that has (or is about to have) an application in progress.
_LIVE = frozenset(
    {
        JobStatus.TAILORED,
        JobStatus.APPLIED,
        JobStatus.OA,
        JobStatus.SCREEN,
        JobStatus.ONSITE,
        JobStatus.OFFER,
    }
)
_FINAL = frozenset({JobStatus.OFFER, JobStatus.REJECTED, JobStatus.GHOSTED})
#: Targets that end a process: they need the thread, the company domain or ATS + role.
_DECISIVE = frozenset({JobStatus.REJECTED, JobStatus.OFFER})
_STRONG = frozenset({"thread", "domain", "ats"})
_RECRUITING_ATS = ATS_SENDER_DOMAINS - JOB_BOARD_DOMAINS
_BASE_CONFIDENCE: dict[str, float] = {"thread": 0.98, "domain": 0.9, "ats": 0.85, "name": 0.6}
_ROLE_CONFIDENCE = 0.9
_LIVE_CONFIDENCE = 0.8
_AMBIGUOUS_CONFIDENCE = 0.4
_ROLE_MIN = 0.5
_ROLE_MARGIN = 0.2
_ROLE_STOP = frozenset(
    {
        "senior", "sr", "staff", "principal", "lead", "junior", "jr", "engineer", "engineering",
        "software", "developer", "the", "and", "of", "for", "with", "ii", "iii", "iv", "i",
        "remote", "team",
    }
)  # fmt: skip
_STATUS_LINE = re.compile(r"状态 \w+ → \w+")
_SUBJECT_IN_BRIEFING = 80
_MARKER = "<!-- landed:gmail:{} -->"
_TASK_RE = re.compile(
    r"^(?:>\s*)*- \[(?P<mark>[ xX])\] .*<!-- landed:gmail:(?P<id>[A-Za-z0-9_-]+) -->\s*$",
    re.MULTILINE,
)
_CALLOUT_RE = re.compile(r"^>\s*\[!question\][-+]?\s*" + PENDING_CALLOUT)
_CALLOUT_HINT = (
    "> 勾选表示已处理，之后的同步不再列出；需要改状态时，运行该条给出的命令，或按该条的说明自己改。"
)
#: Categories a rule conflict is between (the other kind: a rejection / offer seen only inside
#: a condition, next to an ordinary e-mail).
_DECISIONS = frozenset({"rejection", "offer", "oa_invite", "interview_invite"})
_TEXT_UNSAFE = re.compile(r"[\[\]|*_`<>#^]")
_LINK_UNSAFE = re.compile(r"[\[\]|`<>#^]")
#: Statuses a suggested way to another status never passes through.
_EXITS = frozenset({JobStatus.REJECTED, JobStatus.GHOSTED})
#: The day of a status the user records first, on the way to the e-mail's status: a placeholder
#: the user replaces (the real day is not in the e-mail), never a made-up date. These are the
#: only steps :func:`_route` takes (Discovered → Applied needs no Tailored, Applied → Onsite no
#: OA or Screen).
_STEP_DAY: MappingProxyType[JobStatus, str] = MappingProxyType(
    {
        JobStatus.APPLIED: "<投递那天>",
        JobStatus.ONSITE: "<面试那天>",
    }
)
#: Happy-path order (a job at Onsite is already past Applied, OA and Screen).
_STAGE = MappingProxyType(
    {
        JobStatus.DISCOVERED: 0,
        JobStatus.TAILORED: 1,
        JobStatus.APPLIED: 2,
        JobStatus.OA: 3,
        JobStatus.SCREEN: 3,
        JobStatus.ONSITE: 4,
        JobStatus.OFFER: 5,
    }
)


# ── models ──────────────────────────────────────────────────────────────────────────────────


class MatchResult(BaseModel):
    """Which job note an e-mail belongs to (``job_id`` None = no confident single match).

    ``evidence`` says how the company was found; only ``thread``, ``domain`` and ``ats`` may
    change a status. ``role_match`` = the job's role is named in the e-mail.
    """

    job_id: str | None
    confidence: float
    method: Literal["thread", "company+role", "company", "none"]
    candidates: list[str] = Field(default_factory=list)
    evidence: Evidence = "none"
    role_match: bool = False

    @property
    def strong(self) -> bool:
        """A single job found through strong evidence."""
        return self.job_id is not None and self.evidence in _STRONG


class SyncAction(BaseModel):
    """What one matched e-mail did (or, in a dry run, would do) to its job note.

    ``wrote`` = the note changed (False: the e-mail was already recorded, e.g. by hand).
    """

    message_id: str
    job_id: str
    company: str
    role: str
    date: date
    category: EmailCategory
    confidence: float
    method: Literal["rules", "llm"]
    match: str
    evidence: str
    from_status: JobStatus
    to_status: JobStatus | None
    changed: bool
    wrote: bool = True
    blocked: str | None = None
    summary: str
    deadline: Day | None = None
    deadline_label: str | None = None
    stage: str | None = None
    platform: str | None = None


class JobUpdate(BaseModel):
    """One job touched by this sync: its status before the first e-mail and after the last.

    ``changed`` = the status changed; ``updated`` = the note changed at all.
    """

    job_id: str
    company: str
    role: str
    from_status: JobStatus
    to_status: JobStatus
    changed: bool
    updated: bool = True
    deadline: Day | None = None
    deadline_label: str | None = None
    emails: int = 1
    summary: str
    blocked: list[str] = Field(default_factory=list)
    stage: str | None = None
    invite_date: Day | None = None


class CandidateNote(BaseModel):
    """A job note an unresolved e-mail may belong to (for the briefing link)."""

    job_id: str
    note: str
    role: str


class PendingItem(BaseModel):
    """An e-mail the user has to look at (it changed nothing).

    ``action``: the command to run once checked (``landed …``), or a sentence with its commands
    in code spans when the job cannot go straight to the e-mail's status (see
    :func:`_pending_action`); None when there is nothing to suggest.
    """

    message_id: str
    date: date
    sender_domain: str
    subject: str
    category: EmailCategory
    confidence: float
    reason: str
    candidates: list[str] = Field(default_factory=list)
    company: str | None = None
    candidate_notes: list[CandidateNote] = Field(default_factory=list)
    action: str | None = None
    seen_before: bool = False


class SyncReport(BaseModel):
    """Result of :func:`sync_gmail`.

    ``already_processed`` = handled by an earlier sync (not fetched again); ``still_pending`` =
    pending items already listed in a briefing; ``resolved`` = pending items the user ticked;
    ``open_pending`` = unticked e-mail items in today's briefing after this sync;
    ``capped_queries`` = queries that hit :data:`MAX_PER_QUERY`.
    """

    scanned: int = 0
    prefiltered_out: int = 0
    already_processed: int = 0
    resolved: int = 0
    still_pending: int = 0
    actions: list[SyncAction] = Field(default_factory=list)
    pending: list[PendingItem] = Field(default_factory=list)
    jobs: list[JobUpdate] = Field(default_factory=list)
    new_interviews: list[str] = Field(default_factory=list)
    dry_run: bool = False
    cost_usd: float = 0.0
    briefing_path: str | None = None
    open_pending: int = 0
    queries: int = 0
    capped_queries: int = 0
    lookback_days: int = 0
    warnings: list[str] = Field(default_factory=list)

    @property
    def changed_jobs(self) -> int:
        """Number of jobs whose status changed."""
        return sum(1 for job in self.jobs if job.changed)

    @property
    def updated_jobs(self) -> int:
        """Number of job notes this sync changed (or, in a dry run, would change)."""
        return sum(1 for job in self.jobs if job.updated)

    @property
    def new_pending(self) -> int:
        """Pending e-mails not listed in any briefing before this sync."""
        return sum(1 for item in self.pending if not item.seen_before)


# ── companies and matching ──────────────────────────────────────────────────────────────────


def load_companies(vault: VaultPaths) -> list[CompanyNote]:
    """Valid company notes ``03_Companies/*.md`` (templates and broken notes skipped)."""
    companies: list[CompanyNote] = []
    if not vault.companies.is_dir():
        return companies
    for path in sorted(vault.companies.glob("*.md")):
        if path.name.startswith(("_", ".")) or not path.is_file():
            continue
        try:
            companies.append(CompanyNote.model_validate(vault_io.read_note(path).metadata))
        except (ValidationError, VaultError, SchemaValidationError):
            logger.warning("Skipping invalid company note %s", path.name)
    return companies


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9+#]+", text.lower()))


def _role_score(role: str, text: str) -> float:
    if name_in_text(role, text):
        return 1.0
    tokens = {w for w in _words(role) if w not in _ROLE_STOP and len(w) > 1}
    if not tokens:
        return 0.0
    return len(tokens & _words(text)) / len(tokens)


def _company_pool(
    msg: EmailMessage,
    cls: EmailClassification,
    jobs: Sequence[JobRecord],
    companies: Sequence[CompanyNote],
) -> tuple[list[JobRecord], Evidence]:
    thread = [r for r in jobs if r.job.gmail_thread_id and r.job.gmail_thread_id == msg.thread_id]
    if thread:
        return thread, "thread"
    # names and mail compared with straight quotes on both sides ("O’Reilly" = "O'Reilly")
    names = list(
        dict.fromkeys(
            fold_quotes(n)
            for n in [*(r.job.company_name for r in jobs), *(c.name for c in companies)]
        )
    )
    evidence: Evidence = "domain"
    keys = {
        fold_quotes(c.name).casefold()
        for c in companies
        if domain_matches(msg.sender_domain, c.domains)
    }
    if not keys and domain_matches(msg.sender_domain, _RECRUITING_ATS):
        header = fold_quotes(f"{msg.sender}\n{msg.subject}")  # the full name, where the ATS puts it
        keys = {name.casefold() for name in names if name_in_text(name, header)}
        evidence = "ats"
    if not keys:
        text = "\n".join((msg.sender, msg.subject, msg.snippet, cls.company_guess or ""))
        keys = {name.casefold() for name in find_company_names(names, fold_quotes(text))}
        evidence = "name"
    return [r for r in jobs if fold_quotes(r.job.company_name).casefold() in keys], evidence


def match_email(
    msg: EmailMessage,
    cls: EmailClassification,
    jobs: Sequence[JobRecord],
    companies: Sequence[CompanyNote],
) -> MatchResult:
    """Find the job note an e-mail is about, and how strong the evidence is.

    The company comes from, in order: the Gmail thread (``gmail_thread_id``, 0.98); the sender
    domain in a company note's ``domains`` (0.9); an ATS sender naming the full company in its
    display name or subject (0.85); a company name — full or its distinctive first word —
    anywhere in the e-mail or the classifier's guess (0.6, weak evidence: never acted on).
    Within the company the role named in the e-mail decides (0.9); else the only live
    application (0.8); else no match, with the candidates listed (0.4). An ATS e-mail is only
    matched when the role matches or the company has a single live application.
    """
    pool, evidence = _company_pool(msg, cls, jobs, companies)
    if not pool:
        return MatchResult(job_id=None, confidence=0.0, method="none")
    role_text = f"{msg.sender}\n{msg.subject}\n{msg.snippet}\n{cls.role_guess or ''}"
    scored = sorted(
        ((_role_score(r.job.role, role_text), i, r) for i, r in enumerate(pool)),
        key=lambda item: (-item[0], item[1]),
    )
    candidates = [r.job.job_id for _, _, r in scored]
    best_score, _, best = scored[0]
    runner_up = scored[1][0] if len(scored) > 1 else 0.0
    base = _BASE_CONFIDENCE[evidence]
    by_company: Literal["thread", "company"] = "thread" if evidence == "thread" else "company"
    if best_score >= _ROLE_MIN and best_score - runner_up >= _ROLE_MARGIN:
        return MatchResult(
            job_id=best.job.job_id,
            confidence=base if evidence in {"thread", "name"} else max(base, _ROLE_CONFIDENCE),
            method="thread" if evidence == "thread" else "company+role",
            candidates=candidates,
            evidence=evidence,
            role_match=True,
        )
    if len(pool) == 1 and evidence != "ats":
        return MatchResult(
            job_id=best.job.job_id,
            confidence=base,
            method=by_company,
            candidates=candidates,
            evidence=evidence,
        )
    live = [r for r in pool if r.job.status in _LIVE]
    if len(live) == 1:
        return MatchResult(
            job_id=live[0].job.job_id,
            confidence=min(base, _LIVE_CONFIDENCE),
            method=by_company,
            candidates=candidates,
            evidence=evidence,
        )
    return MatchResult(
        job_id=None,
        confidence=_AMBIGUOUS_CONFIDENCE,
        method=by_company,
        candidates=candidates,
        evidence=evidence,
    )


# ── summaries ───────────────────────────────────────────────────────────────────────────────


def _target_status(cls: EmailClassification) -> JobStatus | None:
    target = CATEGORY_TO_STATUS[cls.category]
    if target is JobStatus.SCREEN and cls.onsite:
        return JobStatus.ONSITE
    return target


def _interview_kind(cls: EmailClassification) -> str:
    if cls.onsite:
        return "Onsite 面试"
    return "电话面试" if cls.phone_screen else "面试"


def summarize(cls: EmailClassification) -> str:
    """One timeline line for an e-mail, built only from extracted facts (never e-mail text).

    E.g. ``收到 OA 邀请（HackerRank，截止 2026-12-24，90 分钟）`` (DESIGN_SYSTEM §8.2).
    """
    details: list[str] = []
    if cls.platform:
        details.append(cls.platform)
    if cls.category == "oa_invite":
        head = "收到 OA 邀请"
        if cls.deadline:
            details.append(f"截止 {cls.deadline.isoformat()}")
    elif cls.category == "interview_invite":
        kind = _interview_kind(cls)
        gap = " " if kind[0].isascii() else ""  # "收到 Onsite 面试邀请" / "收到电话面试邀请"
        head = f"收到{gap}{kind}邀请"
        if cls.interview_date:
            details.append(f"面试日 {cls.interview_date.isoformat()}")
    elif cls.category == "offer":
        head = "收到 Offer"
        if cls.deadline:
            details.append(f"答复截止 {cls.deadline.isoformat()}")
    else:
        return {
            "confirmation": "收到申请确认邮件",
            "rejection": "收到拒信",
            "recruiter_outreach": "收到招聘方主动联系",
        }.get(cls.category, "收到相关邮件")
    if cls.duration_minutes and cls.category in _INVITES:
        details.append(f"{cls.duration_minutes} 分钟")
    return f"{head}（{'，'.join(details)}）" if details else head


def _deadline(cls: EmailClassification) -> tuple[date | None, str | None]:
    if cls.category == "oa_invite" and cls.deadline:
        return cls.deadline, "OA 截止"
    if cls.category == "interview_invite" and cls.interview_date:
        return cls.interview_date, _interview_kind(cls)
    if cls.category == "offer" and cls.deadline:
        return cls.deadline, "Offer 答复截止"
    return None, None


def _stage(cls: EmailClassification) -> str | None:
    if cls.category == "oa_invite":
        return "OA"
    if cls.category == "interview_invite":
        return "Onsite" if cls.onsite else "Screen"
    return None


def _conflict_statuses(cls: EmailClassification) -> list[str]:
    """The statuses the two readings of a rule conflict would set (only those that exist)."""
    if cls.conflict is None:
        return []
    other = cls.model_copy(update={"category": cls.conflict, "conflict": None})
    targets = (_target_status(cls), _target_status(other))
    return list(dict.fromkeys(t.value for t in targets if t is not None))


def _route(current: JobStatus, target: JobStatus) -> list[JobStatus] | None:
    """The statuses to record before ``target`` (``[]``: straight there; None: no legal way).

    The shortest way through the state machine, never through Rejected / Ghosted: Screen →
    Offer needs Onsite first, Discovered → OA needs Applied (a confirmation for a Discovered job
    goes straight to Applied); Onsite → OA has none.
    """
    if can_transition(current, target):
        return []
    steps: dict[JobStatus, list[JobStatus]] = {current: []}
    queue = deque([current])
    while queue:
        status = queue.popleft()
        for following in allowed_targets(status):  # canonical order: one answer
            if following == target:
                return steps[status]
            if following not in steps and following not in _EXITS:
                steps[following] = [*steps[status], following]
                queue.append(following)
    return None


def _step_commands(job_id: str, steps: Sequence[JobStatus]) -> str:
    """「运行 `…` 补记 Onsite」: the commands that record ``steps`` for ``job_id``, each dated by
    a placeholder as its last word (pasted unchanged, the line is a parse error: nothing runs)."""
    quoted = shlex.quote(job_id)
    commands = "、".join(
        f"`landed vault set-status {quoted} {step.value} --date {_STEP_DAY.get(step, '<那天>')}`"
        for step in steps
    )
    names = "、".join(step.value for step in steps)
    return f"{'依次' if len(steps) > 1 else ''}运行 {commands} 补记 {names}"


def _only_from(target: JobStatus) -> str:
    """「（Offer 只能从 Onsite 或 Ghosted 改过来）」: every status ``target`` may follow, from the
    state machine (「（OA 只能从 Applied、Screen 或 Ghosted 改过来）」)."""
    names = [s.value for s, nxt in ALLOWED_TRANSITIONS.items() if target in nxt and s != target]
    listed = names[0] if len(names) == 1 else f"{'、'.join(names[:-1])} 或 {names[-1]}"
    return f"（{target.value} 只能从 {listed} 改过来）"


def _past(current: JobStatus, target: JobStatus) -> bool:
    """Whether a job at ``current`` is already past ``target`` on the way to an offer."""
    return current in _STAGE and target in _STAGE and _STAGE[target] < _STAGE[current]


def _no_way(current: JobStatus, target: JobStatus) -> str:
    """Why a job at ``current`` cannot get to ``target`` at all (no command)."""
    if _past(current, target):
        return f"已经过了 {target.value} 这一步，状态不用改"
    return f"不能再改成 {target.value}（状态检查不允许）"


def _one_action(current: JobStatus, target: JobStatus, job_id: str, final: str) -> str:
    """The action of one job at ``current``: ``final`` when it may go straight to ``target``,
    else the steps it needs first, or why it cannot get there / need not (no command)."""
    if current == target:  # `set-status … Applied` for a job at Applied changes nothing
        return f"岗位已经是「{current.value}」，状态不用改"
    steps = _route(current, target)
    if steps == []:
        return final
    if steps is None:
        return f"岗位现在是「{current.value}」，{_no_way(current, target)}"
    return (
        f"岗位现在是「{current.value}」，不能直接改成 {target.value}{_only_from(target)}："
        f"确认后先{_step_commands(job_id, steps)}，再运行 `{final}`"
    )


def _several_action(candidates: Sequence[JobRecord], target: JobStatus, final: str) -> str:
    """The action when the job is one of ``candidates``: ``final`` (with the ``'<job_id>'``
    placeholder), plus, for each candidate that cannot go straight to ``target``, the steps it
    needs first, that it cannot get there, or that it is there already. With no command at all
    the lead-in is true of every candidate: 「候选岗位都不用改成 X」 (there already, or past it),
    「…都不能改成 X」 (no way there) or 「…都不用或不能改成 X」 (some of each)."""
    if all(record.job.status == target for record in candidates):
        return f"候选岗位都已经是「{target.value}」，状态不用改"
    notes: list[str] = []
    reachable = False
    need_not = cannot = False
    for record in candidates:
        current, job_id = record.job.status, record.job.job_id  # a slug: safe in the briefing
        if current == target:
            need_not = True
            notes.append(f"`{job_id}` 已经是「{current.value}」，状态不用改")
            continue
        steps = _route(current, target)
        if steps == []:
            reachable = True
            continue
        job = f"`{job_id}`（现在是「{current.value}」）"
        if steps is None:
            if _past(current, target):
                need_not = True
            else:
                cannot = True
            notes.append(f"{job}{_no_way(current, target)}")
        else:
            reachable = True
            notes.append(f"如果是 {job}，要先{_step_commands(job_id, steps)}")
    if not notes:
        return final
    if not reachable:
        verb = "不用或不能" if need_not and cannot else "不用" if need_not else "不能"
        return f"候选岗位都{verb}改成 {target.value}：{'；'.join(notes)}"
    return f"确认是哪个岗位后运行 `{final}`；{'；'.join(notes)}"


def _identified(match: MatchResult) -> bool:
    """Whether ``match`` names its job on evidence sync itself would act on: the Gmail thread,
    or the role named in a mail from the company's domain or a recruiting system that names
    the company. Not the only live application at 0.8, not a company name alone (0.6)."""
    if match.job_id is None:
        return False
    return match.evidence == "thread" or (match.role_match and match.evidence in {"domain", "ats"})


def _pending_action(
    cls: EmailClassification, candidates: Sequence[JobRecord], *, day: date, today: date
) -> str | None:
    """What the user does once they have checked the e-mail themselves.

    Usually the command to run. No ``--note`` (a placeholder would land in the timeline
    verbatim); ``--date`` is the e-mail's day, so the timeline shows when the mail arrived, and is
    left out for a mail dated after ``today`` (clock skew) — the command then dates the change the
    day it is run. None for a rule conflict: one ready-made command would pick a side (the reason
    names both statuses instead).

    Never a command the state machine refuses: when the job cannot go straight to the e-mail's
    status, a sentence instead, with the commands in code spans: 「岗位现在是「Screen」，不能直接
    改成 Offer（Offer 只能从 Onsite 或 Ghosted 改过来）：确认后先运行 `… Onsite --date <面试那天>`
    补记 Onsite，再运行 `… Offer`」 (the interview day is not in the mail: a placeholder, last), or
    that the job is there already (「岗位已经是「Applied」，状态不用改」), already past that status
    or cannot get there (no command).
    """
    if cls.suspicious or cls.conflict is not None:
        return None
    target = _target_status(cls)
    status = target.value if target is not None else "<状态>"
    # options first, so an unquoted <…> placeholder is always the last word: pasted as is, the
    # command is a shell parse error (`<状态> --date …` would redirect into a file `--date`)
    command = "landed vault set-status" + (f" --date {day.isoformat()}" if day <= today else "")
    if len(candidates) == 1:
        job = candidates[0].job
        final = f"{command} {shlex.quote(job.job_id)} {status}"
        return final if target is None else _one_action(job.status, target, job.job_id, final)
    if candidates:
        if target is None:
            return f"{command} <job_id> <状态>"
        # the job is the one placeholder before a known status: quoted, it is a job ID that does
        # not exist (`<job_id> Offer` would redirect into a file `Offer`)
        return _several_action(candidates, target, f"{command} {shlex.quote('<job_id>')} {status}")
    if cls.category in {"confirmation", "recruiter_outreach", "oa_invite", "interview_invite"}:
        # unquoted placeholders, like <job_id>: pasted as is, the shell refuses them (`"…"` would
        # create a job called "…")
        return "landed vault new-job --company <公司> --role <岗位>"
    return None


# ── briefing ────────────────────────────────────────────────────────────────────────────────


def _subject_span(text: str) -> str:
    """Untrusted subject as inline code behind a fixed ``主题:`` prefix.

    The prefix keeps Dataview from reading ``= …`` / ``$= …`` as a query; the fence is longer
    than any run of backticks inside, so the subject cannot close the span; ``<`` / ``>`` are
    replaced so no HTML (or fake marker) can come from an e-mail.
    """
    cleaned = " ".join(text.split()).replace("<", "‹").replace(">", "›")
    if len(cleaned) > _SUBJECT_IN_BRIEFING:
        cleaned = cleaned[: _SUBJECT_IN_BRIEFING - 1] + "…"
    body = f"主题: {cleaned or '（无）'}"
    fence = "`" * (max((len(run) for run in re.findall(r"`+", body)), default=0) + 1)
    pad = " " if body.endswith("`") else ""
    return f"{fence}{body}{pad}{fence}"


def _plain(text: str, unsafe: re.Pattern[str] = _TEXT_UNSAFE) -> str:
    return " ".join(unsafe.sub("", text).split())


def _pending_line(item: PendingItem) -> str:
    lead = f"**{_plain(item.company)}？**" if item.company else "**未匹配岗位？**"
    parts = [
        f"{lead} {item.reason}",
        f"{_subject_span(item.subject)}（{item.sender_domain or 'unknown'} · "
        f"{item.date.isoformat()}）",
    ]
    if item.candidate_notes:
        links = (
            f"[[{_plain(c.note, _LINK_UNSAFE)}|{_plain(c.role) or c.job_id}]]"
            for c in item.candidate_notes
        )
        parts.append("候选 " + "、".join(links))
    if item.action:  # a command, or a sentence with its commands in code spans
        command = item.action.startswith("landed ")
        parts.append(f"确认后 `{item.action}`" if command else item.action)
    return f"> - [ ] {' · '.join(parts)} {_MARKER.format(item.message_id)}"


def _merge_callout(section: str, items: Sequence[PendingItem]) -> tuple[str, int]:
    """``section`` with ``items`` added to this module's ``[!question]`` callout (new ones only)."""
    rows = section.splitlines()
    start = next((i for i, row in enumerate(rows) if _CALLOUT_RE.match(row)), None)
    tasks: list[str] = []
    before, after = rows, []
    if start is not None:
        end = start + 1
        while end < len(rows) and rows[end].startswith(">"):
            end += 1
        tasks = [row for row in rows[start + 1 : end] if _TASK_RE.match(row)]
        before, after = rows[:start], rows[end:]
    listed = {match["id"] for match in _TASK_RE.finditer(section)}
    added = 0
    for item in items:
        if item.message_id not in listed:
            listed.add(item.message_id)
            tasks.append(_pending_line(item))
            added += 1
    unticked = sum(1 for row in tasks if (m := _TASK_RE.match(row)) and m["mark"] == " ")
    block = [f"> [!question] {PENDING_CALLOUT}（{unticked}）", _CALLOUT_HINT, *tasks]
    while before and not before[-1].strip():
        before.pop()
    while after and not after[0].strip():
        after.pop(0)
    merged = [*before, *([""] if before else []), *block, *([""] if after else []), *after]
    return "\n".join(merged) + "\n", added


def write_pending(vault: VaultPaths, day: date, items: Sequence[PendingItem]) -> Path:
    """Add ``items`` to ``## 待人工确认`` of ``05_Daily_Briefings/<day>_Briefing.md``.

    The items live in a ``> [!question] 邮件待确认（N）`` callout (DESIGN_SYSTEM §8.2; N = items
    not yet ticked); other content of the section is kept. Each item is a task line led by the
    job, with the reason, the subject (see :func:`_subject_span`), sender domain and date,
    links to the candidate notes and the command to run once checked, ending in a hidden
    ``<!-- landed:gmail:<message_id> -->`` marker, so an item is never listed twice. The briefing
    is created (frontmatter ``type: briefing`` + ``date``) when missing.
    """
    path = vault.briefings / f"{day.isoformat()}_Briefing.md"
    if not path.exists():
        body, _added = _merge_callout("", items)
        note = vault_io.Note(
            path=path,
            metadata={"type": "briefing", "date": day},
            content=f"\n# 晨报 · {day.isoformat()}\n\n## {PENDING_SECTION}\n\n{body}",
        )
        try:
            vault_io.create_new_text(path, vault_io.render_note(note))
        except FileExistsError:  # created a moment ago by another run: merge below
            pass
        else:
            return path
    note = vault_io.read_note(path)
    current = vault_io.get_section(note.content, PENDING_SECTION) or ""
    body, added = _merge_callout(current, items)
    if added:
        note.content = vault_io.set_section(note.content, PENDING_SECTION, body)
        vault_io.write_note(note)
    return path


def _briefing_day(path: Path) -> date | None:
    try:
        return date.fromisoformat(path.name[:10])
    except ValueError:
        return None


def briefing_marks(vault: VaultPaths, *, since: date) -> tuple[set[str], set[str]]:
    """``(listed, ticked)`` message IDs of e-mail items in briefings dated ``since`` or later."""
    listed: set[str] = set()
    ticked: set[str] = set()
    if not vault.briefings.is_dir():
        return listed, ticked
    for path in sorted(vault.briefings.glob("*_Briefing.md")):
        day = _briefing_day(path)
        if day is None or day < since:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for match in _TASK_RE.finditer(text):
            listed.add(match["id"])
            if match["mark"] != " ":
                ticked.add(match["id"])
    return listed, ticked


def open_pending(path: Path, *, resolved: Collection[str] = ()) -> int:
    """Unticked e-mail items in one briefing, minus those ticked elsewhere (``resolved``)."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return 0
    return sum(1 for m in _TASK_RE.finditer(text) if m["mark"] == " " and m["id"] not in resolved)


# ── sync ────────────────────────────────────────────────────────────────────────────────────


class _Run:
    """State of one sync run (jobs are updated in memory as messages are applied)."""

    def __init__(
        self,
        settings: Settings,
        *,
        store: DedupStore | None,
        llm: LLMClient | None,
        dry_run: bool,
        today: date,
        min_confidence: float,
        lookback_days: int,
    ) -> None:
        self.settings = settings
        self.vault = settings.paths
        self.store = store
        self.llm = llm
        self.dry_run = dry_run
        self.today = today
        self.min_confidence = min_confidence
        records, invalid = vault_io.scan_jobs(self.vault)
        self.jobs: dict[str, JobRecord] = {r.job.job_id: r for r in records}
        self.companies = load_companies(self.vault)
        self._domains: dict[str, list[str]] = {}
        for company in self.companies:
            self._domains.setdefault(company.name.casefold(), []).extend(company.domains)
        self.report = SyncReport(dry_run=dry_run, lookback_days=lookback_days)
        self.listed, self.ticked = briefing_marks(
            self.vault, since=today - timedelta(days=lookback_days)
        )
        self._last_change: dict[str, date | None] = {}
        self._invites: dict[str, SyncAction] = {}
        if invalid:
            self.report.warnings.append(
                f"{len(invalid)} 篇岗位笔记格式有误，已跳过匹配；"
                "运行 `landed vault validate` 查看。"
            )

    @property
    def company_names(self) -> list[str]:
        names = [r.job.company_name for r in self.jobs.values()] + [c.name for c in self.companies]
        return list(dict.fromkeys(names))

    @property
    def prefilter_names(self) -> list[str]:
        """:attr:`company_names` with straight quotes, as the pre-filter reads the mail (see
        :meth:`handle`): "O’Reilly" in the vault matches "O'Reilly" in the mail and back."""
        return list(dict.fromkeys(fold_quotes(n) for n in self.company_names))

    @property
    def company_domains(self) -> list[str]:
        return list(dict.fromkeys(d for c in self.companies for d in c.domains))

    # reading -----------------------------------------------------------------------------

    def collect(self, reader: MessageSource, queries: Sequence[str]) -> list[EmailMessage]:
        """Unprocessed messages of all queries, oldest first (processed IDs are not fetched)."""
        report = self.report
        ids: dict[str, None] = {}
        for query in queries:
            found, capped = reader.list_ids(query, max_results=MAX_PER_QUERY)
            report.capped_queries += int(capped)
            for message_id in found:
                ids.setdefault(message_id, None)
        report.queries = len(queries)
        report.scanned = len(ids)
        if report.capped_queries:
            report.warnings.append(
                f"{report.capped_queries} 条 Gmail 查询达到每条 {MAX_PER_QUERY} 封的上限，"
                "更早的邮件这次没有读取；用 `--days` 缩短回溯天数后再同步一次。"
            )
        fresh: list[EmailMessage] = []
        for message_id in ids:
            if self.store is not None and self.store.is_email_processed(message_id):
                report.already_processed += 1
            else:
                fresh.append(reader.get(message_id))
        return sorted(fresh, key=lambda m: (m.date, m.message_id))

    # deciding ----------------------------------------------------------------------------

    def _mark(self, msg: EmailMessage, category: str, job_id: str | None) -> None:
        if self.dry_run or self.store is None:
            return
        self.store.mark_email_processed(
            msg.message_id, thread_id=msg.thread_id, job_id=job_id, category=category
        )

    def _day(self, msg: EmailMessage) -> date:
        return msg.date.astimezone(self.settings.tz).date()

    def handle(self, msg: EmailMessage) -> None:
        report = self.report
        # the sender with straight quotes too (subject and snippet already are: msg.text)
        straight = msg.model_copy(update={"sender": fold_quotes(msg.sender)})
        keep, reason = prefilter(
            straight, company_domains=self.company_domains, company_names=self.prefilter_names
        )
        if not keep:
            report.prefiltered_out += 1
            logger.debug("Message %s dropped by the pre-filter (%s).", msg.message_id, reason)
            self._mark(msg, FILTERED_CATEGORY, None)
            return
        if msg.message_id in self.ticked:
            report.resolved += 1
            self._mark(msg, RESOLVED_CATEGORY, None)
            return
        seen = msg.message_id in self.listed
        llm = None if seen else self.llm  # a listed item is re-checked by the rules only (free)
        cls = classify(
            msg, llm=llm, today=self.today, threshold=self.min_confidence, tz=self.settings.tz
        )
        report.cost_usd = round(report.cost_usd + cls.cost_usd, 8)
        match = match_email(msg, cls, list(self.jobs.values()), self.companies)
        record = self.jobs.get(match.job_id) if match.job_id else None
        why = self._pending_reason(msg, cls, match, record)
        if why is not None or record is None:
            self._pend(msg, cls, match, why or "没有找到对应的岗位笔记", seen=seen)
            return
        try:
            self._apply(msg, cls, match, record)
        except LandedError as err:  # e.g. a note became invalid: retried on the next run
            report.warnings.append(f"邮件 {msg.message_id} 没有写入岗位 {match.job_id}：{err.what}")
            return
        self._mark(msg, cls.category, match.job_id)

    def _pending_reason(  # noqa: PLR0911 - one return per reason
        self,
        msg: EmailMessage,
        cls: EmailClassification,
        match: MatchResult,
        record: JobRecord | None,
    ) -> str | None:
        label = CATEGORY_LABELS.get(cls.category, cls.category)
        if cls.suspicious:
            return "疑似提示注入：内容像是写给 AI 的指令，没有交给模型，也没有改动任何岗位"
        if cls.conflict is not None:
            other = CATEGORY_LABELS.get(cls.conflict, cls.conflict)
            statuses = " 或 ".join(_conflict_statuses(cls))
            then = f"，再用 `landed vault set-status` 改成 {statuses}" if statuses else ""
            if cls.category not in _DECISIONS:  # the rejection / offer only inside a condition
                hidden = _conflict_statuses(cls)[-1:]
                then = "".join(f"；如果是，再用 `landed vault set-status` 改成 {s}" for s in hidden)
                example = (
                    "「如果你通过终面，我们会发 offer」"
                    if cls.conflict == "offer"
                    else "「如果…，我们将不再推进」"
                )
                return (
                    f"规则冲突：这封邮件可能是{other}（这种说法只出现在条件句里，例如{example}），"
                    f"没有改状态；打开邮件确认是不是{other}{then}"
                )
            return (
                f"规则冲突：这封邮件既像「{label}」又像「{other}」，没有改状态；"
                f"打开邮件确认是哪一种{then}"
            )
        if cls.confidence < self.min_confidence:
            if LLM_UNCONFIRMED_REASON in cls.reasons:
                return f"只有模型判断为「{label}」（{cls.confidence:.0%}），本地规则没有佐证"
            return f"分类把握不足（{cls.confidence:.0%}），请确认这是哪类邮件"
        if record is None:
            return _unmatched_reason(cls, match, label)
        if match.evidence == "name":
            domain = msg.sender_domain or "unknown"
            if domain_matches(domain, _RECRUITING_ATS):
                return (
                    f"{label}：招聘系统 {domain} 发来的邮件只在内容里提到这家公司"
                    "（发件人和主题都没有公司全称），没有改动岗位"
                )
            return (
                f"{label}：只凭邮件里出现的公司名匹配（发件域名 {domain} 不是公司或招聘系统的"
                "域名），没有改动岗位"
            )
        if match.confidence < self.min_confidence:
            return f"{label}：岗位匹配把握不足（{match.confidence:.0%}）"
        day = self._day(msg)
        discovered = record.job.discovered_date
        if discovered is not None and day < discovered:
            return f"{label}：邮件日期 {day.isoformat()} 早于岗位发现日期 {discovered.isoformat()}"
        why = self._change_reason(msg, cls, match, record, label)
        if why is None and cls.category == "offer":
            # the rules cannot tell whose offer it is ("the formal offer went to a teammate; we'll
            # keep you in mind"): a human sets Offer, with the command of the pending item
            return OFFER_REASON
        return why

    def _change_reason(
        self,
        msg: EmailMessage,
        cls: EmailClassification,
        match: MatchResult,
        record: JobRecord,
        label: str,
    ) -> str | None:
        """Why the status change this e-mail implies needs a human (None = none / allowed)."""
        target = _target_status(cls)
        current = record.job.status
        if target is None or target == current:
            return None
        if not cls.rule_confirmed:
            return f"只有模型判断为「{label}」，本地规则没有佐证，没有改状态"
        if match.evidence == "thread" and not self._known_sender(msg, record):
            return (
                f"{label}：同一线程里的邮件来自 {msg.sender_domain or 'unknown'}，"
                "不是公司或招聘系统的域名，没有改状态"
            )
        decisive = target in _DECISIVE or current is JobStatus.OFFER
        if decisive and not (match.evidence in {"thread", "domain"} or match.role_match):
            return (
                f"{label}：改为 {target.value} 需要原邮件线程、公司域名或岗位名称佐证，没有改状态"
            )
        return None

    def _known_sender(self, msg: EmailMessage, record: JobRecord) -> bool:
        """The sender is the job's company (its note's ``domains``) or a recruiting system."""
        domains = self._domains.get(record.job.company_name.casefold(), [])
        return bool(
            domain_matches(msg.sender_domain, domains)
            or domain_matches(msg.sender_domain, _RECRUITING_ATS)
        )

    def _pend(
        self,
        msg: EmailMessage,
        cls: EmailClassification,
        match: MatchResult,
        reason: str,
        *,
        seen: bool,
    ) -> None:
        # a job found by strong evidence is that job (its ID in the command, its link only);
        # a guess (the only live application, a company name, a recruiting system that names
        # no role) keeps every job of the company as a candidate, with `'<job_id>'`. So does an
        # item with no command (a rule conflict, a suspicious mail): it may be about any of them
        narrow = _identified(match) and cls.conflict is None and not cls.suspicious
        matched = self.jobs.get(match.job_id or "") if narrow else None
        if matched is not None:
            candidates = [matched]
        else:
            candidates = [self.jobs[j] for j in match.candidates if j in self.jobs]
        companies = {r.job.company_name for r in candidates}
        self.report.pending.append(
            PendingItem(
                message_id=msg.message_id,
                date=self._day(msg),
                sender_domain=msg.sender_domain,
                subject=msg.subject,
                category=cls.category,
                confidence=cls.confidence,
                reason=reason,
                candidates=[matched.job.job_id] if matched is not None else match.candidates,
                company=companies.pop() if len(companies) == 1 else None,
                candidate_notes=[
                    CandidateNote(job_id=r.job.job_id, note=r.path.stem, role=r.job.role)
                    for r in candidates
                ],
                action=_pending_action(cls, candidates, day=self._day(msg), today=self.today),
                seen_before=seen,
            )
        )
        if seen:
            self.report.still_pending += 1

    # writing -----------------------------------------------------------------------------

    def _last_change_day(self, record: JobRecord) -> date | None:
        job_id = record.job.job_id
        if job_id not in self._last_change:
            entries = vault_io.timeline_entries(vault_io.read_note(record.path).content)
            days = [e.day for e in entries if _STATUS_LINE.search(e.text)]
            self._last_change[job_id] = max(days, default=None)
        return self._last_change[job_id]

    def _blocked(self, record: JobRecord, target: JobStatus | None, day: date) -> str | None:
        """Why a status change to ``target`` must not happen (None = it may, or none is due)."""
        current = record.job.status
        if target is None or target == current:
            return None
        last = self._last_change_day(record)
        if last is not None and day < last:
            return f"邮件早于最近一次状态变更 {last.isoformat()}"
        if not can_transition(current, target):
            return f"{current.value} 不能直接改为 {target.value}"
        return None

    def _apply(
        self, msg: EmailMessage, cls: EmailClassification, match: MatchResult, record: JobRecord
    ) -> None:
        job = record.job
        day = self._day(msg)
        target = _target_status(cls)
        summary = summarize(cls)
        blocked = self._blocked(record, target, day)
        changed = blocked is None and target is not None and target != job.status
        fields: dict[str, object] = {}
        if job.last_email_date is None or day > job.last_email_date:
            fields["last_email_date"] = day
        if not job.gmail_thread_id:  # only strong matches get here
            fields["gmail_thread_id"] = msg.thread_id
        deadline, label = _deadline(cls)
        if (
            blocked is None
            and (changed or deadline is not None)
            and (deadline != job.next_deadline or label != job.next_deadline_label)
        ):
            fields["next_deadline"] = deadline
            fields["next_deadline_label"] = label
        if changed and target is not None:
            fields["status"] = target
            if target is JobStatus.APPLIED and job.applied_date is None:
                fields["applied_date"] = day
            text = f"状态 {job.status.value} → {target.value}：{summary}"
            self._last_change[job.job_id] = day
        else:
            text = f"{summary}；状态未改（{blocked}）" if blocked else summary
        entries = vault_io.timeline_entries(vault_io.read_note(record.path).content)
        add_line = changed or not any(e.day == day and summary in e.text for e in entries)
        wrote = add_line or bool(fields)
        if self.dry_run or not wrote:
            updated = JobRecord(path=record.path, job=job.model_copy(update=fields))
        else:
            entry = TimelineEntry(day=day, text=text) if add_line else None
            updated = self._write(record, entry=entry, summary=summary, fields=fields)
        self.jobs[job.job_id] = updated
        action = SyncAction(
            message_id=msg.message_id,
            job_id=job.job_id,
            company=job.company_name,
            role=job.role,
            date=day,
            category=cls.category,
            confidence=cls.confidence,
            method=cls.method,
            match=match.method,
            evidence=match.evidence,
            from_status=job.status,
            to_status=target,
            changed=changed,
            wrote=wrote,
            blocked=blocked,
            summary=summary,
            deadline=deadline,
            deadline_label=label,
            stage=_stage(cls),
            platform=cls.platform,
        )
        self.report.actions.append(action)
        if cls.category in _INVITES and blocked is None and (changed or not job.prep_doc):
            self._invites[job.job_id] = action

    def _history_at(self, day: date) -> datetime | None:
        if day == self.today:
            return None
        return datetime.combine(day, time(12), tzinfo=self.settings.tz)

    def _write(
        self,
        record: JobRecord,
        *,
        entry: TimelineEntry | None,
        summary: str,
        fields: dict[str, object],
    ) -> JobRecord:
        """Timeline first (idempotent), then the frontmatter, then the status history.

        A crash between the steps is repaired by the next run: the message is not yet marked,
        the same timeline entry is not added twice, and the status is then written.
        """
        path = record.path
        if entry is not None:
            vault_io.append_timeline(path, entry)
        updated = vault_io.update_job(self.vault, str(path), **fields) if fields else record
        changed = "status" in fields
        if changed and self.store is not None:
            job = record.job
            try:
                self.store.record_status(
                    job.job_id,
                    job.status.value,
                    updated.job.status.value,
                    note=summary,
                    source=HISTORY_SOURCE,
                    at=self._history_at(entry.day if entry else self.today),
                )
            except Exception as exc:  # the note is already right; say so instead of crashing
                self.report.warnings.append(
                    f"{job.job_id} 的状态已改为 {updated.job.status.value} 并写入笔记，"
                    f"但本地状态历史没有记录（{type(exc).__name__}）；不需要重试。"
                )
        return updated

    # finishing ---------------------------------------------------------------------------

    def finish(self) -> None:
        """Per-job summary, ``new_interviews`` and today's briefing."""
        report = self.report
        grouped: dict[str, list[SyncAction]] = {}
        for action in report.actions:
            grouped.setdefault(action.job_id, []).append(action)
        for job_id, actions in grouped.items():
            final = self.jobs[job_id].job
            invite = self._invites.get(job_id)
            first = actions[0].from_status
            report.jobs.append(
                JobUpdate(
                    job_id=job_id,
                    company=final.company_name,
                    role=final.role,
                    from_status=first,
                    to_status=final.status,
                    changed=final.status != first,
                    updated=any(a.wrote for a in actions),
                    deadline=final.next_deadline,
                    deadline_label=final.next_deadline_label,
                    emails=len(actions),
                    summary=actions[-1].summary,
                    blocked=[a.blocked for a in actions if a.blocked],
                    stage=invite.stage if invite else None,
                    invite_date=invite.deadline if invite else None,
                )
            )
        upcoming: list[tuple[date, int, str]] = []
        for order, (job_id, invite) in enumerate(self._invites.items()):
            if self.jobs[job_id].job.status in _FINAL:
                continue
            if invite.deadline is not None and invite.deadline < self.today:
                continue
            upcoming.append((invite.deadline or date.max, order, job_id))
        report.new_interviews = [job_id for _, _, job_id in sorted(upcoming)]
        path = self.vault.briefings / f"{self.today.isoformat()}_Briefing.md"
        if report.pending and not self.dry_run:
            try:
                write_pending(self.vault, self.today, report.pending)
            except LandedError as err:
                report.warnings.append(
                    f"待人工确认没有写入今日晨报：{err.what}（这些邮件下次同步会重新列出）"
                )
        report.open_pending = open_pending(path, resolved=self.ticked)
        if report.open_pending:
            report.briefing_path = str(path)


def _unmatched_reason(cls: EmailClassification, match: MatchResult, label: str) -> str:
    if match.candidates and match.evidence == "ats":
        return f"{label}：招聘系统邮件没有写明是哪个岗位（{len(match.candidates)} 个候选）"
    if match.candidates:
        return f"{label}：同一家公司有 {len(match.candidates)} 个岗位，无法确定是哪一个"
    if cls.category == "recruiter_outreach":
        return "猎头 / 招聘方主动联系的新机会，vault 里没有对应岗位"
    return f"{label}：没有找到对应的岗位笔记"


def sync_gmail(
    settings: Settings,
    *,
    reader: MessageSource | None = None,
    store: DedupStore | None = None,
    llm: LLMClient | None = None,
    lookback_days: int | None = None,
    dry_run: bool = False,
    today: date | None = None,
    min_confidence: float = 0.75,
    use_llm: bool = True,
) -> SyncReport:
    """Sync the last ``lookback_days`` (default ``GMAIL_LOOKBACK_DAYS``) of job mail into the vault.

    Args:
        settings: Runtime settings (vault, database, token, time zone, OpenAI key).
        reader: Message source; defaults to :func:`gmail_client.get_reader` (needs a token).
        store: Processed-e-mail ledger and status history; defaults to one at ``settings.db_path``
            (a dry run without an existing database uses none, so nothing is created).
        llm: Classifier fallback; defaults to an :class:`LLMClient` when ``OPENAI_API_KEY`` is
            set. Never used in a dry run.
        lookback_days: Search window in days.
        dry_run: Compute the same report without writing anything.
        today: "Today" for the briefing date, deadlines that have passed and date fallbacks.
        min_confidence: Classification and match confidence needed to touch a job note.
        use_llm: False keeps the run fully offline (rules only), e.g. with ``--fixture``.

    Raises:
        VaultError: the vault does not exist.
        MissingCredentialError: no Gmail token (``fix``: ``landed setup gmail``).
        ExternalServiceError: Gmail failed after retries (nothing is applied: every message is
            fetched before the first one is handled).
    """
    days = lookback_days or settings.gmail_lookback_days
    day = today or config_today(settings)
    own_store = store is None and (not dry_run or settings.db_path.exists())
    if own_store:
        store = DedupStore(settings.db_path)
    try:
        if dry_run or not use_llm:
            llm = None
        elif llm is None and settings.openai_api_key is not None:
            llm = LLMClient(settings)
        run = _Run(
            settings,
            store=store,
            llm=llm,
            dry_run=dry_run,
            today=day,
            min_confidence=min_confidence,
            lookback_days=days,
        )
        queries = build_queries(
            companies=run.company_names, domains=run.company_domains, lookback_days=days
        )
        source = reader if reader is not None else get_reader(settings)
        for msg in run.collect(source, queries):
            run.handle(msg)
        run.finish()
        report = run.report
        logger.info(
            "Gmail sync: %d scanned, %d actions, %d pending, %d already processed.",
            report.scanned,
            len(report.actions),
            len(report.pending),
            report.already_processed,
        )
        return report
    finally:
        if own_store and store is not None:
            store.close()
