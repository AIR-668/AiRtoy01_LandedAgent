"""``/scout`` pipeline: scrape → filter → dedupe → score → ingest (INTERFACES §5).

* :func:`run_scout` runs everything. ``backend="auto"`` scores with OpenAI when a key is configured
  (or a client is injected), otherwise it writes a scoring **packet** for Claude Code
  (``vault/.landed/scout/<date>_packet.json``) and returns its path — no OpenAI call is made.
* When OpenAI scoring stops half-way (daily budget, API failure) the jobs scored so far are still
  ingested and the rest go into a packet, so ``/scout`` can finish them with the Claude backend.
* :func:`ingest` files A/B jobs as ``02_Jobs/`` notes (diagnosis + quoted JD) and links them to
  ``03_Companies/<Company>.md``; **every** scored job (A/B/C/Skip) is marked seen in the dedup
  store, so it is not scored again. Jobs already seen are skipped (re-ingesting is a no-op).
* ``dry_run=True`` never writes a note, a packet or a seen mark and never calls an LLM: it reports
  what was fetched, filtered and deduped and which jobs would be scored.

Paths in a :class:`ScoutReport` are relative to the vault root (``02_Jobs/…``, ``.landed/…``),
or absolute when a file lies outside the vault; ``ScoutReport.vault`` is the absolute root.

Posting text is untrusted: :func:`landed_agent.vault_io.neutralize_markdown` strips what could run
or load something in Obsidian, both for the quoted JD and for every LLM reason in the diagnosis.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import unicodedata
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from itertools import combinations
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qsl, urlsplit

from pydantic import BaseModel, Field, ValidationError

from landed_agent import doctor, ui, vault_io, views
from landed_agent.config import Settings, VaultPaths
from landed_agent.config import today as config_today
from landed_agent.dedup_store import DedupStore, fingerprint, normalize_url, url_hash
from landed_agent.errors import (
    BudgetExceededError,
    ExternalServiceError,
    LandedError,
    LLMUnavailableError,
    SchemaValidationError,
    VaultError,
)
from landed_agent.llm import LLMClient
from landed_agent.logging_setup import redact
from landed_agent.preferences import (
    DEFAULT_WEIGHTS,
    SCORE_DIMENSIONS,
    JobPreferences,
    load_preferences,
)
from landed_agent.protected_paths import check_not_protected, resolve_out
from landed_agent.schemas import (
    JobNote,
    JobRecord,
    JobStatus,
    Tier,
    TimelineEntry,
    clean_company_name,
    wikilink_target,
)
from landed_agent.schemas import single_line as _single_line
from landed_agent.scoring import (
    PACKET_TYPE,
    ScoredJob,
    apply_claude_scores,
    build_claude_packet,
    detect_injection,
    iter_score_with_openai,
    parse_claude_scores,
    rank,
    visa_signal,
)
from landed_agent.scraper_jobs import (
    SOURCE_LABELS,
    ProgressFn,
    RawJob,
    Rejected,
    ScrapeFn,
    ScrapeResult,
    apply_filters,
    dedupe,
    dump_raw_jobs,
    format_salary,
    load_fixture,
    load_raw_jobs,
    scrape,
)

__all__ = [
    "EXAMPLE_PREFERENCES",
    "Backend",
    "CreatedNote",
    "IngestResult",
    "JobBrief",
    "Packet",
    "ScoutReport",
    "build_profile_text",
    "clean_jd",
    "diagnosis_markdown",
    "failed_text",
    "ingest",
    "ingest_command",
    "ingest_packet",
    "ingest_scored",
    "load_packet",
    "note_failures",
    "require_own_preferences",
    "resolve_backend",
    "retry_text",
    "run_scout",
    "score_file",
]

logger = logging.getLogger(__name__)

Backend = Literal["auto", "openai", "claude"]
_INGEST_TIERS = frozenset({Tier.A, Tier.B})
_TOP_N = 5
_JD_MAX = 20_000
_PROFILE_MAX = 8000
_INLINE_MAX = 300
_UNIQUE_MAX = 1000
_SCOUT_DIR = "scout"
_LLM_ERRORS = (BudgetExceededError, ExternalServiceError, LLMUnavailableError)
_TRAILING_PUNCT = "。．.；;，,！!？?、 "
#: Error code of :func:`require_own_preferences` (``brief run`` skips its scout step on it).
EXAMPLE_PREFERENCES = "example_preferences"


# ── models ──────────────────────────────────────────────────────────────────────────────────


class JobBrief(BaseModel):
    """A compact view of a job (dry-run candidates, filter / dedupe reasons)."""

    key: str
    company: str
    title: str
    location: str | None = None
    is_remote: bool | None = None
    source: str
    url: str
    salary: str | None = None
    reason: str | None = None
    rule: str | None = None

    @classmethod
    def of(cls, job: RawJob, rejected: Rejected | None = None) -> JobBrief:
        """Brief of ``job`` (with the rejection reason when given)."""
        return cls(
            key=job.key,
            company=job.company,
            title=job.title,
            location=job.location,
            is_remote=job.is_remote,
            source=job.source,
            url=job.url,
            salary=format_salary(job),
            reason=rejected.reason if rejected else None,
            rule=rejected.rule if rejected else None,
        )


class CreatedNote(BaseModel):
    """A job note written by :func:`ingest_scored`."""

    key: str
    job_id: str
    path: Path
    company_note: Path
    company_created: bool = False
    tier: Tier


class IngestResult(BaseModel):
    """Everything :func:`ingest_scored` did.

    ``tracked`` maps the job ID of every note the user already keeps for a posting found again
    (``vault new-job``, or a note moved past Discovered) to its path: marked seen, never changed,
    and left out of ``created`` / ``scored``. ``incomplete`` holds the keys in ``failed`` whose job
    note was written although a later write (timeline, company note) failed. ``in_vault`` holds
    the keys the seen store did not know but whose finished ``/scout`` note is in the vault (the
    seen store was lost): marked seen again, the note unchanged; ``already_seen`` only the keys
    the seen store knew.
    """

    created: list[CreatedNote] = Field(default_factory=list)
    scored: list[ScoredJob] = Field(default_factory=list)
    marked_seen: int = 0
    already_seen: list[str] = Field(default_factory=list)
    in_vault: list[str] = Field(default_factory=list)
    tracked: dict[str, Path] = Field(default_factory=dict)
    failed: list[str] = Field(default_factory=list)
    incomplete: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _zero_tiers() -> dict[str, int]:
    return {tier.value: 0 for tier in Tier}


class ScoutReport(BaseModel):
    """Result of :func:`run_scout`, :func:`ingest_packet` and :func:`score_file`.

    Paths are vault-relative POSIX paths (``02_Jobs/…``, ``.landed/scout/…``), absolute only
    outside the vault; ``vault`` is the absolute vault root. Funnel counts a command does not
    know are None (``ingest`` never scrapes). ``created`` holds the job IDs of new notes,
    ``companies`` every company note they link to (``companies_created`` the new ones) and
    ``skipped`` the Skip jobs with their reason (``hard_stop``). ``failed`` counts the A/B jobs
    whose note could not be written (each one has a warning; not marked seen, so the next run
    retries them), ``incomplete`` those of them whose job note is written but not finished, and
    ``tracked`` the notes the user already keeps for a posting found again (job ID → note path;
    marked seen, never changed, not counted in ``by_tier`` or ``top``). ``already_seen`` counts
    the jobs the seen store knew, ``in_vault`` those it did not know whose finished ``/scout``
    note was found in the vault (see :class:`IngestResult`). ``example_resume``: the scoring
    profile came from the example ``Master_Resume.md`` (a ``warnings`` entry says to replace
    it). ``board_refreshed`` / ``excel_refreshed``: the Kanban board / ``tracker.xlsx`` were
    regenerated after new notes (:func:`landed_agent.views.refresh_views`; a failure is a
    ``warnings`` entry with its fix).
    """

    dry_run: bool = False
    backend: str = "claude"
    vault: str = ""
    queries: int | None = 0
    fetched: int | None = 0
    filtered_out: int | None = 0
    duplicates: int | None = 0
    new: int = 0
    scored: int = 0
    unscored: int = 0
    created: list[str] = Field(default_factory=list)
    notes: dict[str, str] = Field(default_factory=dict)  # job_id → vault-relative note path
    companies: list[str] = Field(default_factory=list)
    companies_created: list[str] = Field(default_factory=list)
    by_tier: dict[str, int] = Field(default_factory=_zero_tiers)
    top: list[ScoredJob] = Field(default_factory=list)
    skipped: list[ScoredJob] = Field(default_factory=list)
    rejected: list[JobBrief] = Field(default_factory=list)
    candidates: list[JobBrief] = Field(default_factory=list)
    already_seen: int = 0
    in_vault: int = 0
    tracked: dict[str, str] = Field(default_factory=dict)  # job_id → vault-relative note path
    failed: int = 0
    incomplete: int = 0
    errors: dict[str, str] = Field(default_factory=dict)
    scoring_error: dict[str, Any] | None = None
    example_resume: bool = False
    board_refreshed: bool = False
    excel_refreshed: bool = False
    warnings: list[str] = Field(default_factory=list)
    cost_usd: float = 0.0
    model: str | None = None
    packet_path: str | None = None
    scores_path: str | None = None
    raw_path: str | None = None


class Packet(BaseModel):
    """A loaded scoring packet (see :func:`~landed_agent.scoring.build_claude_packet`)."""

    path: Path
    jobs: list[RawJob]
    scores_path: Path | None = None
    raw_path: Path | None = None
    created: str | None = None


# ── helpers ─────────────────────────────────────────────────────────────────────────────────


def _rel(path: Path | str, vault: VaultPaths) -> str:
    """Vault-relative POSIX path (``02_Jobs/…``), or the absolute path outside the vault."""
    path = Path(path)
    try:
        return path.resolve().relative_to(vault.root.resolve()).as_posix()
    except ValueError:
        return str(path)


def ingest_command(packet: str) -> str:
    """The command that ingests ``packet`` (a path as shown in the report)."""
    return f"landed scout ingest --packet {_shell_quote(packet)}"


def _shell_quote(text: str) -> str:
    return text if re.fullmatch(r"[\w./@:+-]+", text) else "'" + text.replace("'", "'\\''") + "'"


def resolve_backend(
    backend: Backend, settings: Settings, llm: LLMClient | None = None, *, scrapes: bool = False
) -> Literal["openai", "claude"]:
    """``auto`` → ``openai`` when a key is configured (or ``llm`` is available), else ``claude``.

    ``scrapes``: the caller scrapes after this check (``scout run`` without a fixture), so the
    error says nothing was scraped yet; otherwise (``scout score``, a fixture) that nothing was
    written.

    Raises:
        LLMUnavailableError: ``backend="openai"`` without a key or client.
    """
    available = llm.available if llm is not None else settings.openai_api_key is not None
    if backend == "claude":
        return "claude"
    if backend == "openai" and not available:
        raise LLMUnavailableError(
            "选择了 `--backend openai`，但没有配置 OpenAI API Key。",
            why="OPENAI_API_KEY 为空，无法用 OpenAI 评分；"
            + ("还没有开始抓取。" if scrapes else "没有写入任何文件。"),
            fix="在 `.env` 中填写 OPENAI_API_KEY，或改用 `--backend claude`"
            "（由 Claude Code 在 /scout 里评分，不花 OpenAI 额度）。",
        )
    return "openai" if available else "claude"


_COMMENT = re.compile(r"%%.*?%%", re.DOTALL)


def build_profile_text(settings: Settings, prefs: JobPreferences) -> tuple[str, list[str]]:
    """Candidate profile for scoring: Master Résumé body (no contact frontmatter) + notes.

    E-mails and phone numbers are redacted (the text may be sent to OpenAI). Returns the text and
    warnings (missing / unreadable résumé, or still the example:
    :func:`landed_agent.doctor.example_resume_warning`, the first entry).
    """
    warnings: list[str] = []
    parts: list[str] = []
    path = settings.paths.master_resume
    try:
        note = vault_io.read_note(path) if path.is_file() else None
    except LandedError as err:
        note = None
        warnings.append(f"无法读取 Master_Resume.md（{err.what}），技能分只能参考搜索关键词。")
    if note is not None:
        example = doctor.example_resume_warning(path)
        if example is not None:
            warnings.append(f"{example[0]}。{example[1]}")
        headline = note.metadata.get("headline")
        if headline:
            parts.append(f"Headline: {_single_line(str(headline))}")
        parts.append(_COMMENT.sub("", note.content).strip())
    elif not warnings:
        warnings.append("没有找到 Master_Resume.md，技能分只能参考搜索关键词。")
    parts.append("Target roles: " + ", ".join(prefs.search.keywords))
    if prefs.notes:
        parts.append("Candidate notes:\n" + prefs.notes)
    text = redact("\n\n".join(part for part in parts if part))
    return text[:_PROFILE_MAX], warnings


def _example_resume(settings: Settings) -> bool:
    """The scoring profile comes from the example ``Master_Resume.md`` (doctor's rule)."""
    return doctor.example_resume_warning(settings.paths.master_resume) is not None


def _inline(text: str | None, limit: int = _INLINE_MAX) -> str:
    """One neutralised line (LLM reasons, titles) for a note body."""
    line = _single_line(vault_io.neutralize_markdown(text or ""))
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def _item(text: str) -> str:
    """A strength / gap without its trailing sentence punctuation (they are joined with ；)."""
    return _inline(text).rstrip(_TRAILING_PUNCT)


def clean_jd(job: RawJob, *, day: date | None = None) -> str:
    """The JD as archived in a note: a short source header + the description (≤ 20,000 chars).

    ``vault_io.create_job_note`` neutralises it and quotes every line inside a folded
    ``[!quote]-`` callout.
    """
    text = job.description.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > _JD_MAX:
        text = text[:_JD_MAX].rstrip() + "\n\n…（JD 过长，已截断）"
    header = [f"**来源**：{_single_line(job.source)} · {_single_line(job.url)}"]
    if job.date_posted or day:
        header.append(f"**发布 / 抓取**：{job.date_posted or '未知'} / {day or '未知'}")
    return "\n".join([*header, "", text or "（抓取结果没有 JD 正文）"])


def _weights_text(weights: Mapping[str, float] | None) -> str:
    usable = {name: max(0.0, float((weights or {}).get(name, 0.0))) for name in SCORE_DIMENSIONS}
    if sum(usable.values()) <= 0:
        usable = dict(DEFAULT_WEIGHTS)
    total = sum(usable.values())
    share = {name: round(100 * value / total) for name, value in usable.items()}
    return f"技能 {share['skill']}% · 签证 {share['visa']}% · 薪资 {share['salary']}%"


def diagnosis_markdown(item: ScoredJob, *, weights: Mapping[str, float] | None = None) -> str:
    """The 匹配度诊断 section: a summary callout, strengths / gaps, sub-scores and weights."""
    scores = item.scores
    label = ui.TIER_TOKENS[item.tier.value].label_zh
    lines = [f"> [!summary] 匹配分 {item.match_score} · 评级 {item.tier.value}（{label}）"]
    if summary := _inline(scores.summary):
        lines.append(f"> {summary}")
    lines.append("")
    if strengths := [s for s in (_item(x) for x in scores.strengths) if s]:
        lines.append("- **优势**：" + "；".join(strengths))
    if gaps := [g for g in (_item(x) for x in scores.gaps) if g]:
        lines.append("- **缺口**：" + "；".join(gaps))
    lines += [
        f"- **技能 {scores.skill}/5**：{_inline(scores.skill_reason) or '—'}",
        f"- **签证 {scores.visa}/5**：{_inline(scores.visa_reason) or '—'}",
        f"- **薪资 {scores.salary}/5**：{_inline(scores.salary_reason) or '—'}",
    ]
    if item.hard_stop:
        lines.append(f"- **硬性门槛**：{_inline(item.hard_stop)}，评级记为 Skip")
    lines.append(f"- **权重**：{_weights_text(weights)}")
    if detect_injection(item.job.description):
        lines += [
            "",
            "> [!warning] JD 中有疑似写给 AI 的指令",
            "> 已当作普通文本处理，不影响评分；投递前请人工核对这份 JD。",
        ]
    lines += ["", "*由 /scout 自动评分，理由来自 JD，仅供参考。*"]
    return "\n".join(lines)


def _tags(item: ScoredJob) -> list[str]:
    tags = ["scout", f"tier-{item.tier.value}"]
    if item.job.is_remote:
        tags.append("remote")
    return tags


@contextmanager
def _store_for(
    settings: Settings, store: DedupStore | None, *, dry_run: bool
) -> Iterator[DedupStore | None]:
    """The injected store, or one opened on ``settings.db_path`` (closed afterwards).

    A dry run never creates the database: without one there is simply nothing seen yet.
    """
    if store is not None:
        yield store
        return
    if dry_run and not settings.db_path.exists():
        yield None
        return
    opened = DedupStore(settings.db_path)
    try:
        yield opened
    finally:
        opened.close()


def _scout_dir(settings: Settings) -> Path:
    return settings.paths.state_dir / _SCOUT_DIR


def _run_files(directory: Path, day: date) -> tuple[Path, Path, Path]:
    """``(packet, scores, raw)`` of one run: ``<date>_packet[-N].json`` … none of them existing."""
    for number in range(1, _UNIQUE_MAX + 1):
        suffix = "" if number == 1 else f"-{number}"
        names = (f"{day.isoformat()}_{kind}{suffix}.json" for kind in ("packet", "scores", "raw"))
        packet, scores, raw = (directory / name for name in names)
        if not (packet.exists() or scores.exists() or raw.exists()):
            return packet, scores, raw
    msg = f"too many scout packets in {directory}"  # pragma: no cover - 1000 runs in one day
    raise RuntimeError(msg)  # pragma: no cover


def _json_text(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _write_new(path: Path, data: Any) -> None:
    """Write JSON to a file that must not exist yet (never overwrites anything)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        vault_io.create_new_text(path, _json_text(data))
    except FileExistsError:
        raise VaultError(
            f"`{path.name}` 已经存在，没有覆盖。",
            why="评分包和评分文件只写新文件，避免覆盖其他文件。",
            fix="换一个新的文件名，或去掉 `--out` 使用默认位置（vault/.landed/scout/）。",
            details={"path": str(path)},
        ) from None


def _digest(jobs: Sequence[RawJob]) -> str:
    keys = "\n".join(sorted(job.key for job in jobs))
    return hashlib.sha256(keys.encode("utf-8")).hexdigest()[:16]


def _own_packet(path: Path, digest: str) -> bool:
    """True when ``path`` is a packet this tool wrote earlier for the same jobs."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    return (
        isinstance(data, dict)
        and data.get("type") == PACKET_TYPE
        and data.get("input_digest") == digest
    )


def _check_out(target: Path, vault: VaultPaths) -> Path:
    """``--out`` rules: a ``.json`` file, and inside the vault only under ``.landed/`` — but
    never in ``.landed/apply/``, ``.landed/intel/`` or ``99_Attachments/Receipts/`` (exit 2,
    ``path_not_allowed``; see :mod:`landed_agent.protected_paths`)."""
    target = target.expanduser()
    if target.suffix.lower() != ".json":
        raise VaultError(
            f"评分包文件必须以 .json 结尾：{target.name}",
            why="`--out` 只写 JSON 评分包，避免误覆盖笔记或其他文件。",
            fix="换一个以 .json 结尾的路径，或去掉 `--out` 使用默认位置（vault/.landed/scout/）。",
        )
    check_not_protected(target, vault)
    resolved = resolve_out(target)
    root, state = vault.root.resolve(), vault.state_dir.resolve()
    if resolved.is_relative_to(root) and not resolved.is_relative_to(state):
        raise VaultError(
            "不能把评分包写到 vault 的这个位置。",
            why="vault 里只有 `.landed/` 存放程序生成的文件，其他目录是你的笔记。",
            fix="去掉 `--out`（默认 vault/.landed/scout/），或选 vault 之外的路径。",
            details={"path": str(target)},
        )
    return target


def _scores_for(packet: Path) -> Path:
    """``x_packet.json`` → ``x_scores.json``; any other name → ``<stem>_scores.json``."""
    stem = packet.stem
    name = stem.replace("packet", "scores") if "packet" in stem else f"{stem}_scores"
    return packet.with_name(name + ".json")


def _write_packet(
    jobs: Sequence[RawJob],
    *,
    settings: Settings,
    prefs: JobPreferences,
    profile_text: str,
    day: date,
    raw_path: Path,
    packet_path: Path | None = None,
    scores_path: Path | None = None,
) -> tuple[Path, Path, bool]:
    """Write the packet; returns ``(packet, scores, overwritable)``.

    A packet is always a new file, except our own earlier packet for the same jobs (``--out``
    run twice): only then may it, and its scores file, be replaced (``overwritable``).
    """
    vault = settings.paths
    digest = _digest(jobs)
    if packet_path is None:
        packet_path, default_scores, _ = _run_files(_scout_dir(settings), day)
        scores_path = scores_path or default_scores
    else:
        packet_path = _check_out(packet_path, vault)
        scores_path = scores_path or _check_out(_scores_for(packet_path), vault)
    overwritable = packet_path.exists() and _own_packet(packet_path, digest)
    if packet_path.exists() and not overwritable:
        raise VaultError(
            f"`{packet_path.name}` 已经存在，而且不是这批岗位的评分包，没有覆盖。",
            why="`--out` 不会覆盖其他文件（包括笔记）。",
            fix="换一个新的 .json 文件名，或去掉 `--out` 使用默认位置（vault/.landed/scout/）。",
            details={"path": str(packet_path)},
        )
    if scores_path.exists() and not overwritable:
        raise VaultError(
            f"评分文件 `{scores_path.name}` 已经存在，没有覆盖。",
            why="评分包旁边的同名评分文件属于别的评分包。",
            fix="换一个新的 .json 文件名，或去掉 `--out` 使用默认位置（vault/.landed/scout/）。",
            details={"path": str(scores_path)},
        )
    packet = build_claude_packet(jobs, prefs=prefs, profile_text=profile_text, created=day)
    packet["scores_path"] = str(scores_path.resolve())
    packet["raw_path"] = str(raw_path.resolve())
    packet["input_digest"] = digest
    if overwritable:
        vault_io.atomic_write_text(packet_path, _json_text(packet))
    else:
        _write_new(packet_path, packet)
    return packet_path, scores_path, overwritable


def _refresh_views(report: ScoutReport, vault: VaultPaths) -> None:
    """Regenerate the board and ``tracker.xlsx`` after new notes (never fails the run: a
    problem is a warning with its fix, the notes stay written)."""
    refresh = views.refresh_views(vault)
    report.board_refreshed = refresh.board_refreshed
    report.excel_refreshed = refresh.excel_refreshed
    report.warnings.extend(refresh.warnings(vault))


def _scoring_error(err: LandedError) -> dict[str, Any]:
    return {"code": err.code, "what": err.what, "why": err.why, "fix": err.fix}


# ── ingest ──────────────────────────────────────────────────────────────────────────────────


def _company_overview(item: ScoredJob, *, day: date, note: Path) -> str:
    job = item.job
    alias = re.sub(r"[\[\]|#^]", " ", _inline(job.title, 120)).strip()
    return "\n".join(
        [
            f"- **首次发现**：{day.isoformat()} · /scout（来源 {_inline(job.source, 40)}）",
            f"- **岗位**：[[{note.stem}|{alias or note.stem}]]",
            f"- **签证**：{visa_signal(job)}",
        ]
    )


def _company_exists(vault: VaultPaths, name: str) -> bool:
    folded = name.casefold()
    return vault.companies.is_dir() and any(
        path.stem.casefold() == folded for path in vault.companies.glob("*.md")
    )


@dataclass
class NoteIndex:
    """Every readable job note by the ``url_hash`` of its ``apply_url`` and by its company +
    title fingerprint (see :func:`_note_for`)."""

    by_url: dict[str, list[JobRecord]] = field(default_factory=dict)
    by_fingerprint: dict[str, list[JobRecord]] = field(default_factory=dict)


def _url_keys(*urls: str | None) -> list[str]:
    """``url_hash`` of each URL that normalises to something (``n/a`` never matches)."""
    return list(dict.fromkeys(url_hash(url) for url in urls if url and normalize_url(url)))


def _note_index(vault: VaultPaths) -> NoteIndex:
    """Index every readable job note, with or without an ``apply_url``.

    A note that does not load is left out quietly (it cannot be the one to reuse; ``landed vault
    list`` reports it), so an ingest prints nothing extra.
    """
    index = NoteIndex()
    for path in vault_io.iter_job_files(vault):
        try:
            note = vault_io.load_job(path)
        except LandedError:
            continue
        record = JobRecord(path=path, job=note)
        for key in _url_keys(note.apply_url):
            index.by_url.setdefault(key, []).append(record)
        print_ = fingerprint(note.company, note.role)
        index.by_fingerprint.setdefault(print_, []).append(record)
    return index


def _note_names(job: RawJob) -> tuple[str, str]:
    """``(company, role)`` as the job note writes them (company ``""``: no usable note name)."""
    return clean_company_name(job.company.replace("`", "")), _inline(job.title, 200) or job.title


#: Query keys that name one job (Greenhouse ``gh_jid``, Indeed ``jk``, LinkedIn ``currentJobId``
#: …), casefolded. Paging, location and search keys (``page``, ``location``, ``geoId``, ``q`` …)
#: never do.
_JOB_ID_KEYS = frozenset({"gh_jid", "jk", "currentjobid", "jobid", "id", "req"})
#: Seniority and role abbreviations a title may use (``Sr.`` = ``Senior``).
_TITLE_ABBREVIATIONS: dict[str, tuple[str, ...]] = {
    "sr": ("senior",),
    "jr": ("junior",),
    "eng": ("engineer",),
    "engr": ("engineer",),
    "mgr": ("manager",),
    "swe": ("software", "engineer"),
}
_TITLE_STOPWORDS = frozenset({"a", "an", "and", "at", "for", "in", "of", "the", "to", "with"})
_LEGAL_SUFFIXES = frozenset(
    {"inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "co", "gmbh", "plc"}
)
#: Shared words / all words of two titles at or above which they name the same job.
_CLOSE_TITLES = 0.6
_WORD = re.compile(r"[^\W_]+")
#: A job ID in a path segment: a run of at least three digits (``/req/1001``, ``…_JR-1234``);
#: ``/careersection/2/``, ``/en-us/2/``, ``/v2/`` are site parts, not IDs.
_ID_DIGITS = re.compile(r"\d{3,}")
#: Path segments that list jobs: an ID segment before one of them is a site, not a job
#: (Oracle ``/sites/CX_1001/requisitions``).
_LISTING_SEGMENTS = frozenset(
    {"careers", "jobs", "jobsearch", "openings", "positions", "requisitions", "results", "search"}
)


def _words(text: str) -> list[str]:
    return _WORD.findall(unicodedata.normalize("NFKC", text).casefold())


def _title_words(title: str) -> frozenset[str]:
    expanded = (word for raw in _words(title) for word in _TITLE_ABBREVIATIONS.get(raw, (raw,)))
    return frozenset(word for word in expanded if word not in _TITLE_STOPWORDS)


def _close_titles(first: str, second: str) -> bool:
    """Whether two titles name the same job once abbreviations are expanded: the words of one
    are all in the other, and at least :data:`_CLOSE_TITLES` of all their words are shared
    (``Sr. Backend Eng.`` = ``Senior Backend Engineer``; ``Payments engineer (senior)`` =
    ``Senior Backend Engineer, Payments``). Titles that each have a word the other lacks are two
    jobs (``…, Payments`` ≠ ``…, Platform``; ``…, Backend`` ≠ ``…, Frontend``)."""
    one, two = _title_words(first), _title_words(second)
    if not one or not two:
        return one == two
    nested = one <= two or two <= one
    return nested and len(one & two) / len(one | two) >= _CLOSE_TITLES


def _same_company(first: str, second: str) -> bool:
    """The same company, or one name inside the other (``Contoso`` / ``Contoso Payments``)."""
    one, two = (set(_words(wikilink_target(name))) - _LEGAL_SUFFIXES for name in (first, second))
    return bool(one and two) and (one <= two or two <= one)


def _same_job(first: tuple[str, str], second: tuple[str, str]) -> bool:
    """``(company, title)`` pairs that are one job: :func:`_same_company` and
    :func:`_close_titles`."""
    return _same_company(first[0], second[0]) and _close_titles(first[1], second[1])


def _job_page(url: str | None) -> bool:
    """Whether ``url`` (normalised) can name one job: a job-ID query key whose value has a digit
    (``?jk=fab23``, ``?gh_jid=4012345``) or, below the first path segment, a segment with a run
    of three digits (``/req/1001``, ``/jobs/view/3912345678``) that no listing segment follows.
    A site root, a listing or a search never does: ``https://careers.x.com/``,
    ``https://jobs.lever.co/contoso``, ``/en-US/ContosoExternalCareerSite``,
    ``/careers/current-openings``, ``?location=98101``, ``/jobs/search?geoId=…``,
    ``?id=engineering``, Oracle ``/sites/CX_1001/requisitions``, Taleo
    ``/careersection/2/jobsearch.ftl``, ``/en-us/2/jobs``, ``/careers/v2/search``, or ``/apply``
    once ``?ref=JR-1`` (a tracking parameter) is dropped. When in doubt it is not: the posting
    is then filed (a duplicate note is better than a lost job)."""
    normal = normalize_url(url or "")
    if not normal:
        return False
    parts = urlsplit(normal)
    query = parse_qsl(parts.query)
    if any(key.casefold() in _JOB_ID_KEYS and any(c.isdigit() for c in v) for key, v in query):
        return True
    segments = [segment for segment in parts.path.split("/") if segment][1:]
    ids = [at for at, segment in enumerate(segments) if _ID_DIGITS.search(segment)]
    if not ids:
        return False
    after = segments[ids[-1] + 1 :]
    return not any(seg.casefold().split(".")[0] in _LISTING_SEGMENTS for seg in after)


def _shared_urls(items: Sequence[ScoredJob]) -> frozenset[str]:
    """URL keys that two postings of one batch share although they are different jobs (not
    :func:`_same_job`): a listing or careers page, so they never tie a posting to a note."""
    names: dict[str, list[tuple[str, str]]] = {}
    for item in items:
        for key in _url_keys(item.job.url, item.job.apply_url):
            names.setdefault(key, []).append(_note_names(item.job))
    return frozenset(
        key
        for key, found in names.items()
        if any(not _same_job(one, two) for one, two in combinations(found, 2))
    )


def _note_for(
    index: NoteIndex, job: RawJob, *, shared: frozenset[str] = frozenset()
) -> tuple[JobRecord, bool] | None:
    """The job note that already exists for this posting, and whether its URL is the same.

    Same posting = the same company + title fingerprint (any city, any URL or none; the dedupe
    of ``scout run`` and the seen store go by it too). A note matching that and a URL comes
    first. Without the fingerprint, a URL ties a posting to a note only when it names one job:
    a job page (:func:`_job_page`), not shared by different jobs in this batch (``shared``),
    and every note behind it the same job as the posting (:func:`_same_job`: one company name
    inside the other, close titles). The listing URL is tried before the apply URL. When in
    doubt the posting gets a note of its own: a duplicate note is better than a lost job.
    """
    name, role = _note_names(job)
    same_job = index.by_fingerprint.get(fingerprint(name, role), [])
    keys = set(_url_keys(job.url, job.apply_url))
    for record in same_job:
        if set(_url_keys(record.job.apply_url)) & keys:
            return record, True
    if same_job:
        return same_job[0], False
    for url in (job.url, job.apply_url):
        if not url or not _job_page(url) or url_hash(url) in shared:
            continue
        records = index.by_url.get(url_hash(url), [])
        if records and all(_same_job((name, role), (r.job.company, r.job.role)) for r in records):
            return records[0], False
    return None


def _note_progress(record: JobRecord, vault: VaultPaths) -> tuple[bool, bool]:
    """``(has its /scout timeline entry, its company note exists)``.

    Both true for an :func:`_untouched` note: ``/scout`` filed it completely before (the seen
    store was lost since, or it came from another site), so it counts as seen and is left alone.
    ``ensure_company_note`` only ever writes a missing company note, so a missing one is what an
    interrupted ingest leaves (a job link is only seeded into a new company note).
    """
    try:
        content = vault_io.read_note(record.path).content
    except LandedError:
        return False, False
    timeline = vault_io.get_section(content, vault_io.SECTION_TIMELINE) or ""
    return _SCOUT_ENTRY in timeline, _company_exists(vault, wikilink_target(record.job.company))


def _untouched(record: JobRecord) -> bool:
    """A note as ``/scout`` files it and the user has not moved on: still Discovered, still tier
    A/B, with a match score."""
    note = record.job
    return (
        note.status == JobStatus.DISCOVERED
        and note.tier in _INGEST_TIERS
        and note.match_score is not None
    )


def _reusable(record: JobRecord, item: ScoredJob) -> bool:
    """Whether ``record`` (same URL and fingerprint) is the note an earlier, interrupted
    ``/scout`` ingest wrote for this A/B job: :func:`_untouched` and from the same source. Any
    other note is the user's (``vault new-job``, one already tailored / applied, or one whose
    tier the user changed) and is never touched."""
    return (
        item.tier in _INGEST_TIERS
        and _untouched(record)
        and (record.job.source or "").casefold() == item.job.source.casefold()
    )


#: Start of the timeline entry a /scout ingest writes into each job note.
_SCOUT_ENTRY = "/scout 发现岗位"
#: How the warnings of :func:`ingest_scored` for jobs it did not file begin / read.
_NOT_FILED = "没有为「"
_HALF_WRITTEN = "」的岗位笔记已写入 `"


def note_failures(report: ScoutReport) -> list[str]:
    """The warnings about A/B jobs that were not filed (``failed``), in order."""
    return [w for w in report.warnings if w.startswith(_NOT_FILED) or _HALF_WRITTEN in w]


class _UnfinishedNoteError(Exception):
    """The job note is on disk but a later write failed (``part``: 时间线 / 公司笔记).

    Not marked seen, so the retry finds the note (:func:`_note_for`) and finishes it.
    """

    def __init__(self, path: Path, part: str, error: LandedError) -> None:
        super().__init__(error.what)
        self.path, self.part, self.error = path, part, error


def failed_text(failed: int, incomplete: int) -> str:
    """How the A/B jobs that were not filed read in a headline (``scout`` and ``brief``)."""
    if incomplete >= failed:
        return f"{failed} 个 A/B 岗位的笔记没写完"
    if incomplete:
        return f"{failed} 个 A/B 岗位的笔记没建成或没写完"
    return f"{failed} 个 A/B 岗位没能建笔记"


def retry_text(failed: int, incomplete: int) -> tuple[str, str]:
    """``(which notes, what a rerun does)`` for the jobs of :func:`failed_text`, e.g.
    ``("没写完的笔记", "会接着写完")`` (the retry step of ``scout`` and ``brief``)."""
    if incomplete >= failed:
        return "没写完的笔记", "会接着写完"
    if incomplete:
        return "没建成或没写完的笔记", "会重试并写完"
    return "没建成笔记的岗位", "会重试"


def _create_note(
    vault: VaultPaths,
    item: ScoredJob,
    *,
    day: date,
    existing: set[str],
    weights: Mapping[str, float] | None,
    earlier: JobRecord | None = None,
    has_entry: bool = False,
) -> CreatedNote:
    """Write the job note, its 时间线 entry and the company note for one A/B job.

    Idempotent: when an earlier run wrote the job note but failed before the company note or
    before marking the job seen, the caller passes that note as ``earlier`` (:func:`_note_for`,
    :func:`_reusable`) and it is finished instead of writing a second one; the timeline entry
    keeps the day it was found and is not written again when the note has it (``has_entry``).

    Raises:
        LandedError: the job note could not be written.
        _UnfinishedNoteError: the job note is written, its timeline entry or company note is not.
    """
    job = item.job
    name, role = _note_names(job)
    if not name:
        raise VaultError(
            f"公司名「{_inline(job.company, 40)}」无法用作笔记名。",
            why="去掉文件名里不能用的字符后什么也没剩下。",
            fix="这条岗位已跳过。",
        )
    if earlier is not None:
        path, job_id = earlier.path, earlier.job.job_id
        found = earlier.job.discovered_date or day
    else:
        path, job_id = _write_job_note(
            vault, item, name=name, role=role, day=day, existing=existing, weights=weights
        )
        found = day
    entry = TimelineEntry(
        day=found,
        text=f"{_SCOUT_ENTRY}（来源 {job.source}），匹配分 {item.match_score}，"
        f"评级 {item.tier.value}",
    )
    try:
        if not has_entry:
            vault_io.append_timeline(path, entry)
    except LandedError as err:
        raise _UnfinishedNoteError(path, "时间线", err) from None
    created = not _company_exists(vault, name)
    try:
        company_note = vault_io.ensure_company_note(
            vault, name, overview=_company_overview(item, day=found, note=path), job_id=job_id
        )
    except LandedError as err:
        raise _UnfinishedNoteError(path, "公司笔记", err) from None
    return CreatedNote(
        key=item.key,
        job_id=job_id,
        path=path,
        company_note=company_note,
        company_created=created,
        tier=item.tier,
    )


def _write_job_note(
    vault: VaultPaths,
    item: ScoredJob,
    *,
    name: str,
    role: str,
    day: date,
    existing: set[str],
    weights: Mapping[str, float] | None,
) -> tuple[Path, str]:
    """Create the job note for ``item``; returns ``(path, job_id)``."""
    job = item.job
    job_id = vault_io.make_job_id(name, role, day, existing)
    try:
        note = JobNote(
            job_id=job_id,
            company=name,
            role=role,
            location=_inline(job.location, 200) or None,
            salary_range=format_salary(job),
            source=job.source,
            apply_url=job.apply_url or job.url,
            match_score=item.match_score,
            score_skill=item.scores.skill,
            score_visa=item.scores.visa,
            score_salary=item.scores.salary,
            tier=item.tier,
            status=JobStatus.DISCOVERED,
            discovered_date=day,
            tags=_tags(item),
        )
    except ValidationError as exc:
        raise SchemaValidationError(
            f"「{_inline(job.company, 60)} · {_inline(job.title, 60)}」的字段不符合岗位笔记格式。",
            why="；".join(str(e.get("msg", "")) for e in exc.errors(include_url=False)),
            fix="这条岗位已跳过；下次运行 /scout 会重试。",
        ) from None
    path = vault_io.create_job_note(
        vault,
        note,
        diagnosis=diagnosis_markdown(item, weights=weights),
        jd_markdown=clean_jd(job, day=day),
        today=day,
    )
    return path, job_id


def ingest_scored(
    scored: Sequence[ScoredJob],
    *,
    settings: Settings,
    store: DedupStore,
    today: date | None = None,
    weights: Mapping[str, float] | None = None,
) -> IngestResult:
    """File scored jobs: A/B → job note + company note; every job → marked seen.

    Jobs the store has already seen are skipped (no second note). A posting that already has a
    job note the user keeps (:func:`_note_for`; ``vault new-job`` never marks a job seen) is
    marked seen with that note's job ID and left untouched, in ``tracked`` only. A job whose
    note cannot be written is reported in ``failed`` / ``warnings`` (and ``incomplete`` when the
    job note itself is on disk) and **not** marked seen, so the next run retries it — and reuses
    the note the failed attempt wrote (:func:`_reusable`). ``weights`` are only quoted in the
    diagnosis (defaults 50 / 30 / 20).
    """
    vault = settings.paths
    day = today or config_today(settings)
    result = IngestResult()
    existing: set[str] = set()
    index: NoteIndex | None = None
    shared = _shared_urls(scored)
    for item in rank(scored):
        job = item.job
        if store.is_seen(url=job.url, company=job.company, title=job.title):
            result.already_seen.append(item.key)
            continue
        if index is None:  # read the vault once, and only when something is to be filed
            existing, index = vault_io.existing_job_ids(vault), _note_index(vault)
        found = _note_for(index, job, shared=shared)
        earlier: JobRecord | None = None
        has_entry = False
        if found is not None:
            note, same_url = found
            has_entry, has_company = _note_progress(note, vault)
            if has_entry and has_company and _untouched(note):
                # filed by /scout before (the seen store was lost since): seen, left alone
                result.in_vault.append(item.key)
            elif same_url and _reusable(note, item):
                earlier = note  # an interrupted ingest: finish this note
            else:  # the user's own note for this posting: never touched
                result.tracked[note.job.job_id] = note.path
            if earlier is None:
                _mark_seen(store, item, note.job.job_id)
                result.marked_seen += 1
                continue
        current = item
        if item.tier in _INGEST_TIERS:
            try:
                created = _create_note(
                    vault,
                    item,
                    day=day,
                    existing=existing,
                    weights=weights,
                    earlier=earlier,
                    has_entry=has_entry,
                )
            except _UnfinishedNoteError as err:
                result.failed.append(item.key)
                result.incomplete.append(item.key)
                result.warnings.append(
                    f"「{_inline(job.company, 60)} · {_inline(job.title, 60)}{_HALF_WRITTEN}"
                    f"{_rel(err.path, vault)}`，{err.part}没写成：{err.error.what}"
                )
                continue
            except LandedError as err:
                result.failed.append(item.key)
                result.warnings.append(
                    f"{_NOT_FILED}{_inline(job.company, 60)} · {_inline(job.title, 60)}」创建笔记："
                    f"{err.what}"
                )
                continue
            existing.add(created.job_id)
            result.created.append(created)
            current = item.model_copy(
                update={"job_id": created.job_id, "note_path": _rel(created.path, vault)}
            )
        _mark_seen(store, item, current.job_id)
        result.marked_seen += 1
        result.scored.append(current)
    return result


def _mark_seen(store: DedupStore, item: ScoredJob, job_id: str | None) -> None:
    job = item.job
    store.mark_seen(
        url=job.url, company=job.company, title=job.title, source=job.source, job_id=job_id
    )


def ingest(
    scored: Sequence[ScoredJob],
    *,
    settings: Settings,
    store: DedupStore,
    today: date | None = None,
) -> list[Path]:
    """INTERFACES §5 entry point: :func:`ingest_scored`, returning the created note paths."""
    return [
        c.path for c in ingest_scored(scored, settings=settings, store=store, today=today).created
    ]


def _apply_ingest(
    report: ScoutReport, result: IngestResult, vault: VaultPaths, *, refresh: bool = True
) -> None:
    """Add ``result`` to ``report``; with ``refresh``, new notes regenerate the board and the
    tracker (:func:`_refresh_views`)."""
    for created in result.created:
        report.created.append(created.job_id)
        report.notes[created.job_id] = _rel(created.path, vault)
        company = _rel(created.company_note, vault)
        if company not in report.companies:
            report.companies.append(company)
        if created.company_created and company not in report.companies_created:
            report.companies_created.append(company)
    report.already_seen += len(result.already_seen)
    report.in_vault += len(result.in_vault)
    report.tracked.update({job_id: _rel(path, vault) for job_id, path in result.tracked.items()})
    report.failed += len(result.failed)
    report.incomplete += len(result.incomplete)
    report.warnings.extend(result.warnings)
    if result.created and refresh:
        _refresh_views(report, vault)


def _summarise_scores(
    report: ScoutReport, scored: Sequence[ScoredJob], ingested: IngestResult | None = None
) -> None:
    """Counts per tier, the Top 5 (non-Skip) and the Skip list.

    With ``ingested``, only the jobs it filed count (they carry job_id / note_path): every A / B
    with its note, every C / Skip marked seen. Jobs seen before, the user's own notes
    (``tracked``) and notes that failed (``failed``) are left out, so the A / B counts always
    match the notes created and re-ingesting reports nothing new.
    """
    items = list(ingested.scored) if ingested is not None else list(scored)
    report.scored += len(items)
    for item in items:
        report.by_tier[item.tier.value] = report.by_tier.get(item.tier.value, 0) + 1
    merged = {item.key: item for item in [*report.top, *items]}
    ranked = rank(list(merged.values()))
    report.top = [item for item in ranked if item.tier != Tier.SKIP][:_TOP_N]
    skipped = {item.key: item for item in [*report.skipped, *items] if item.tier == Tier.SKIP}
    report.skipped = rank(list(skipped.values()))


# ── run ─────────────────────────────────────────────────────────────────────────────────────


def _site_label(site: str) -> str:
    return SOURCE_LABELS.get(site, site)


def _site_errors(result: ScrapeResult) -> dict[str, str]:
    """``{site: message}`` with how many searches failed / were skipped."""
    errors: dict[str, str] = {}
    for site, message in result.errors.items():
        failed = result.failed_searches.get(site, 0)
        skipped = result.skipped_searches.get(site, 0)
        extra = [f"{failed} 次搜索失败"] if failed > 1 else []
        if skipped:
            extra.append(f"其余 {skipped} 次已跳过")
        errors[site] = message + (f"（{'，'.join(extra)}）" if extra else "")
    return errors


def _all_failed(result: ScrapeResult) -> ExternalServiceError:
    groups: dict[str, list[str]] = {}
    for site, message in result.errors.items():
        groups.setdefault(message, []).append(_site_label(site))
    parts = [
        f"{'、'.join(names)} 都返回「{message}」"
        if len(names) > 1
        else f"{names[0]} 返回「{message}」"
        for message, names in groups.items()
    ]
    return ExternalServiceError(
        "所有站点都抓取失败，没有拿到任何岗位。",
        why="；".join(parts) + "（失败的搜索都已自动重试过）。",
        fix="· 稍后再试（招聘网站可能限流或要求验证）；\n"
        "· 减少 `search.sites` 或 `results_per_search`，必要时配置 `search.proxies`；\n"
        "· 检查 `Job_Preferences.md` 的关键词和城市，再用 "
        "`landed scout run --dry-run --limit 5` 小范围试一次。",
        title="抓取失败",
        details={"errors": _site_errors(result)},
    )


def _fetch(
    report: ScoutReport,
    prefs: JobPreferences,
    *,
    fixture: Path | None,
    limit: int | None,
    scrape_fn: ScrapeFn | None,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    on_progress: ProgressFn | None,
    min_interval_s: float,
) -> list[RawJob]:
    if fixture is not None:
        jobs = load_fixture(fixture)
        return jobs[:limit] if limit is not None else jobs
    result = scrape(
        prefs,
        limit=limit,
        scrape_fn=scrape_fn,
        min_interval_s=min_interval_s,
        sleep=sleep,
        clock=clock,
        on_progress=on_progress,
    )
    report.queries = result.queries
    report.errors.update(_site_errors(result))
    report.warnings.extend(result.warnings)
    if not result.jobs and result.errors and set(prefs.search.sites) <= set(result.errors):
        raise _all_failed(result)
    return result.jobs


def _score_openai(
    report: ScoutReport,
    jobs: Sequence[RawJob],
    *,
    prefs: JobPreferences,
    profile_text: str,
    llm: LLMClient,
) -> list[ScoredJob]:
    """Score with OpenAI; an LLM failure stops scoring but keeps the batches done so far."""
    scored: list[ScoredJob] = []
    try:
        for batch in iter_score_with_openai(jobs, prefs=prefs, profile_text=profile_text, llm=llm):
            scored.extend(batch.scored)
            report.cost_usd = round(report.cost_usd + batch.cost_usd, 8)
            report.model = batch.model or report.model
    except _LLM_ERRORS as err:
        report.scoring_error = _scoring_error(err)
        report.errors["scoring"] = err.what
        logger.info("OpenAI scoring stopped: %s", err.code)
    return scored


def require_own_preferences(settings: Settings) -> None:
    """Refuse to scrape while ``Job_Preferences.md`` is still the example (a fictional candidate).

    Uses ``landed doctor``'s detection (:func:`landed_agent.doctor.example_reason`): the file
    still searches like the fictional candidate of ``vault_template`` (the same keywords and
    locations, however the rest was edited).

    Raises:
        LandedError: code :data:`EXAMPLE_PREFERENCES`; ``fix`` says what to edit.
    """
    path = settings.paths.job_preferences
    reason = doctor.example_reason(path)
    if reason is None:
        return
    raise LandedError(
        f"`Job_Preferences.md` {reason}，没有抓取新岗位。",
        why="搜索用的关键词和城市、评分标准都来自这个文件；用示例内容只会抓到虚构候选人要的岗位。",
        fix="在 Obsidian 里打开 `01_Profile_Base/Job_Preferences.md`，把关键词和城市换成你自己的，"
        "再运行 `landed doctor` 确认。",
        code=EXAMPLE_PREFERENCES,
        title="求职偏好还是示例内容",
        details={"path": str(path)},
    )


def run_scout(
    settings: Settings,
    *,
    dry_run: bool = False,
    limit: int | None = None,
    fixture: Path | None = None,
    backend: Backend = "auto",
    scrape_fn: ScrapeFn | None = None,
    llm: LLMClient | None = None,
    store: DedupStore | None = None,
    today: date | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    on_progress: ProgressFn | None = None,
    min_interval_s: float = 2.0,
    refresh_views: bool = True,
) -> ScoutReport:
    """Scrape (or load ``fixture``) → filter → dedupe → score → ingest.

    New notes regenerate the Kanban board and ``tracker.xlsx`` unless ``refresh_views`` is
    False (the morning brief refreshes them as its own steps).

    Raises:
        VaultError / SchemaValidationError: ``Job_Preferences.md`` is missing or invalid.
        LandedError: ``Job_Preferences.md`` is still the example (code
            :data:`EXAMPLE_PREFERENCES`, see :func:`require_own_preferences`); not with
            ``fixture``, which scrapes nothing.
        LLMUnavailableError: ``backend="openai"`` without a key (checked before scraping).
        ExternalServiceError: every site failed.
        ConfigError: python-jobspy is missing or rejected the search arguments.
    """
    vault = settings.paths
    day = today or config_today(settings)
    prefs = load_preferences(vault.job_preferences)
    if fixture is None:  # a recorded fixture scrapes nothing
        require_own_preferences(settings)
    resolved = resolve_backend(backend, settings, llm, scrapes=fixture is None)
    report = ScoutReport(dry_run=dry_run, backend=resolved, vault=str(vault.root))
    jobs = _fetch(
        report,
        prefs,
        fixture=fixture,
        limit=limit,
        scrape_fn=scrape_fn,
        sleep=sleep,
        clock=clock,
        on_progress=on_progress,
        min_interval_s=min_interval_s,
    )
    report.fetched = len(jobs)
    filtered = apply_filters(jobs, prefs)
    report.filtered_out = len(filtered.rejected)
    report.rejected = [JobBrief.of(r.job, r) for r in filtered.rejected]
    with _store_for(settings, store, dry_run=dry_run) as seen:
        deduped = dedupe(filtered.kept, seen)
        report.duplicates = len(deduped.duplicates)
        report.new = len(deduped.new)
        pending: list[RawJob] = list(deduped.new)
        if dry_run or not pending:
            report.unscored = len(pending) if dry_run else 0
            report.candidates = [JobBrief.of(job) for job in pending]
            return report
        assert seen is not None  # noqa: S101 - only a dry run goes without a store
        packet_path, scores_path, raw = _run_files(_scout_dir(settings), day)
        raw = dump_raw_jobs(pending, raw)
        report.raw_path = _rel(raw, vault)
        profile_text, profile_warnings = build_profile_text(settings, prefs)
        report.warnings.extend(profile_warnings)
        report.example_resume = _example_resume(settings)
        if resolved == "openai":
            client = llm or LLMClient(settings)
            scored = _score_openai(
                report, pending, prefs=prefs, profile_text=profile_text, llm=client
            )
            done = {item.key for item in scored}
            pending = [job for job in pending if job.key not in done]
            if pending and report.scoring_error is None:
                report.warnings.append(f"模型没有给 {len(pending)} 个岗位评分，已放进评分包。")
            ingested = ingest_scored(
                scored, settings=settings, store=seen, today=day, weights=prefs.scoring.weights
            )
            _summarise_scores(report, scored, ingested)
            _apply_ingest(report, ingested, vault, refresh=refresh_views)
        if pending:
            packet, scores, _ = _write_packet(
                pending,
                settings=settings,
                prefs=prefs,
                profile_text=profile_text,
                day=day,
                raw_path=raw,
                packet_path=packet_path,
                scores_path=scores_path,
            )
            report.packet_path, report.scores_path = _rel(packet, vault), _rel(scores, vault)
            report.candidates = [JobBrief.of(job) for job in pending]
        report.unscored = len(pending)
    return report


# ── packets: load / ingest / score a raw file ───────────────────────────────────────────────


def _read_json(path: Path, what: str, *, missing: tuple[str, str] | None = None) -> Any:
    """``path`` parsed as JSON; ``missing`` = ``(why, fix)`` when it does not exist."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        why, fix = missing or (
            "路径可能写错了，或者文件已经被移动。",
            "检查路径；`landed scout run` / `scout score` 的输出里有评分包的路径。",
        )
        raise LandedError(
            f"找不到{what} `{path}`。",
            why=why,
            fix=fix,
            code="file_not_found",
            title="找不到文件",
            details={"path": str(path)},
        ) from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SchemaValidationError(
            f"{what} `{Path(path).name}` 不是合法的 JSON。",
            why=f"{type(exc).__name__}: {exc}",
            fix="修好 JSON 后重试；评分包可以用 `landed scout score <raw.json>` 重新生成。",
            title="文件格式不对",
            details={"path": str(path)},
        ) from exc


def _optional_path(value: Any) -> Path | None:
    return Path(value) if isinstance(value, str) and value else None


def load_packet(path: Path) -> Packet:
    """Read a scoring packet written by ``scout run`` / ``scout score``.

    Raises:
        SchemaValidationError: not a Landed scout packet, or a job entry is invalid.
    """
    data = _read_json(path, "评分包")
    if not isinstance(data, dict) or data.get("type") != PACKET_TYPE:
        raise SchemaValidationError(
            f"`{Path(path).name}` 不是 /scout 的评分包。",
            why=f'评分包的 `type` 必须是 "{PACKET_TYPE}"。',
            fix="传入 `landed scout run` 或 `landed scout score` 输出的 `packet_path`。",
            title="评分包格式不对",
            details={"path": str(path)},
        )
    try:
        jobs = [RawJob.model_validate(entry["job"]) for entry in data.get("jobs") or []]
    except (ValidationError, KeyError, TypeError) as exc:
        raise SchemaValidationError(
            f"评分包 `{Path(path).name}` 里的岗位数据损坏。",
            why=f"{type(exc).__name__}",
            fix="重新运行 `landed scout score --backend claude <raw.json>` 生成评分包。",
            title="评分包格式不对",
            details={"path": str(path)},
        ) from None
    return Packet(
        path=Path(path),
        jobs=jobs,
        scores_path=_optional_path(data.get("scores_path")),
        raw_path=_optional_path(data.get("raw_path")),
        created=data.get("created") if isinstance(data.get("created"), str) else None,
    )


def _inside(path: Path, directory: Path) -> bool:
    try:
        path.resolve().relative_to(directory.resolve())
    except ValueError:
        return False
    return True


def _full_jobs(packet: Packet, warnings: list[str]) -> list[RawJob]:
    """The packet's jobs with their full JD from the run's raw file (the packet caps it)."""
    if packet.raw_path is None or not packet.raw_path.is_file():
        if any(job.description.endswith("…（截断）") for job in packet.jobs):
            warnings.append("找不到这次抓取的原始岗位文件，较长的 JD 只归档了前 6,000 字。")
        return packet.jobs
    try:
        full = {job.key: job for job in load_raw_jobs(packet.raw_path)}
    except LandedError:
        warnings.append("原始岗位文件读不出来，较长的 JD 只归档了前 6,000 字。")
        return packet.jobs
    return [full.get(job.key, job) for job in packet.jobs]


def ingest_packet(
    settings: Settings,
    *,
    packet: Path,
    scores: Path | None = None,
    store: DedupStore | None = None,
    today: date | None = None,
    refresh_views: bool = True,
) -> ScoutReport:
    """Apply Claude's scores to a packet and ingest the result (``landed scout ingest``).

    ``scores`` defaults to the packet's ``scores_path`` (only when it lies inside
    ``vault/.landed/``). Jobs without a score stay unscored and are not marked seen. New notes
    regenerate the Kanban board and ``tracker.xlsx`` unless ``refresh_views`` is False.

    Raises:
        SchemaValidationError: packet or scores are malformed (exit 4).
    """
    vault = settings.paths
    day = today or config_today(settings)
    loaded = load_packet(packet)
    command = ingest_command(_rel(loaded.path, vault))
    if scores is None:
        if loaded.scores_path is None or not _inside(loaded.scores_path, vault.state_dir):
            raise LandedError(
                "没有指定评分文件。",
                why="评分包里没有可用的 `scores_path`（或它不在 `vault/.landed/` 下）。",
                fix=f"加上 `--scores <评分文件>` 重新运行 `{command}`。",
                code="scores_missing",
                title="缺少评分文件",
            )
        scores = loaded.scores_path
    else:
        command += f" --scores {_shell_quote(_rel(scores, vault))}"
    missing = (
        "评分文件要先由 Claude Code 按评分包打分后写出；还没有打分，或写到了别的地方。",
        f"先在 Claude Code 里让它给评分包打分，写到 `{_rel(scores, vault)}`，"
        f"再运行 `{command}`；评分文件在别处时加 `--scores <评分文件>`。",
    )
    data = _read_json(scores, "评分文件", missing=missing)
    breakdowns = parse_claude_scores(data, retry_command=command)
    prefs = load_preferences(vault.job_preferences)
    report = ScoutReport(
        backend="claude",
        vault=str(vault.root),
        queries=None,
        fetched=None,
        filtered_out=None,
        duplicates=None,
        packet_path=_rel(loaded.path, vault),
        scores_path=_rel(scores, vault),
    )
    deduped = dedupe(_full_jobs(loaded, report.warnings), None)
    jobs = list(deduped.new)
    if deduped.duplicates:  # a packet written before `scout score` deduped its input
        report.warnings.append(
            f"评分包里有 {len(deduped.duplicates)} 个重复岗位（同一链接，或同公司同职位），"
            "每个只处理了一次。"
        )
    known = {job.key for job in jobs}
    unknown = sorted(set(breakdowns) - known)
    if unknown:
        report.warnings.append(f"评分文件里有 {len(unknown)} 个不在评分包中的 key，已忽略。")
    scored = apply_claude_scores(jobs, breakdowns, prefs=prefs)
    report.new = len(jobs)
    report.unscored = len(jobs) - len(scored)
    report.candidates = [JobBrief.of(job) for job in jobs if job.key not in breakdowns]
    with _store_for(settings, store, dry_run=False) as seen:
        assert seen is not None  # noqa: S101 - _store_for opens one outside a dry run
        ingested = ingest_scored(
            scored, settings=settings, store=seen, today=day, weights=prefs.scoring.weights
        )
    _summarise_scores(report, scored, ingested)
    _apply_ingest(report, ingested, vault, refresh=refresh_views)
    return report


def score_file(
    settings: Settings,
    raw: Path,
    *,
    backend: Backend = "auto",
    out: Path | None = None,
    llm: LLMClient | None = None,
    today: date | None = None,
) -> ScoutReport:
    """Score a raw jobs file (``landed scout score``) without touching the vault notes.

    The jobs are deduped first, with the batch rules of ``scout run`` (same normalised URL, or
    same company + title): ``duplicates`` counts the dropped ones and ``new`` the rest. Always
    writes a packet (``out`` or ``vault/.landed/scout/<date>_packet.json``); with the OpenAI
    backend it also writes the matching scores file, so both backends finish with
    ``landed scout ingest --packet P`` (the Claude backend after ``/scout`` wrote the scores).
    ``out`` must be a ``.json`` file outside the vault or under ``.landed/``, and is never an
    existing file (except this tool's own earlier packet for the same jobs).

    Raises:
        VaultError: ``out`` is not allowed (see above).
    """
    vault = settings.paths
    day = today or config_today(settings)
    loaded = load_raw_jobs(raw)
    deduped = dedupe(loaded, None)
    jobs = list(deduped.new)
    prefs = load_preferences(vault.job_preferences)
    resolved = resolve_backend(backend, settings, llm)
    report = ScoutReport(
        backend=resolved,
        vault=str(vault.root),
        queries=None,
        fetched=len(loaded),
        filtered_out=None,
        duplicates=len(deduped.duplicates),
        new=len(jobs),
    )
    profile_text, warnings = build_profile_text(settings, prefs)
    report.warnings.extend(warnings)
    report.example_resume = _example_resume(settings)
    packet, scores, overwritable = _write_packet(
        jobs,
        settings=settings,
        prefs=prefs,
        profile_text=profile_text,
        day=day,
        raw_path=Path(raw),
        packet_path=out,
    )
    report.packet_path, report.scores_path = _rel(packet, vault), _rel(scores, vault)
    report.raw_path = _rel(raw, vault)
    if resolved == "openai" and jobs:
        scored = _score_openai(
            report, jobs, prefs=prefs, profile_text=profile_text, llm=llm or LLMClient(settings)
        )
        data = {item.key: item.scores.model_dump(mode="json") for item in scored}
        if overwritable:
            vault_io.atomic_write_text(scores, _json_text(data))
        else:
            _write_new(scores, data)
        _summarise_scores(report, scored)
        done = {item.key for item in scored}
        report.unscored = len([job for job in jobs if job.key not in done])
    else:
        report.unscored = len(jobs)
    return report
