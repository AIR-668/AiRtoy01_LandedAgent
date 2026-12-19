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
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from landed_agent import ui, vault_io
from landed_agent.config import Settings, VaultPaths
from landed_agent.config import today as config_today
from landed_agent.dedup_store import DedupStore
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
from landed_agent.schemas import JobNote, JobStatus, Tier, TimelineEntry, clean_company_name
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
    "Backend",
    "CreatedNote",
    "IngestResult",
    "JobBrief",
    "Packet",
    "ScoutReport",
    "build_profile_text",
    "clean_jd",
    "diagnosis_markdown",
    "ingest",
    "ingest_command",
    "ingest_packet",
    "ingest_scored",
    "load_packet",
    "resolve_backend",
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
    """Everything :func:`ingest_scored` did."""

    created: list[CreatedNote] = Field(default_factory=list)
    scored: list[ScoredJob] = Field(default_factory=list)
    marked_seen: int = 0
    already_seen: list[str] = Field(default_factory=list)
    failed: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _zero_tiers() -> dict[str, int]:
    return {tier.value: 0 for tier in Tier}


class ScoutReport(BaseModel):
    """Result of :func:`run_scout`, :func:`ingest_packet` and :func:`score_file`.

    Paths are vault-relative POSIX paths (``02_Jobs/…``, ``.landed/scout/…``), absolute only
    outside the vault; ``vault`` is the absolute vault root. Funnel counts a command does not
    know are None (``ingest`` never scrapes). ``created`` holds the job IDs of new notes,
    ``companies`` every company note they link to (``companies_created`` the new ones) and
    ``skipped`` the Skip jobs with their reason (``hard_stop``).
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
    errors: dict[str, str] = Field(default_factory=dict)
    scoring_error: dict[str, Any] | None = None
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
    backend: Backend, settings: Settings, llm: LLMClient | None = None
) -> Literal["openai", "claude"]:
    """``auto`` → ``openai`` when a key is configured (or ``llm`` is available), else ``claude``.

    Raises:
        LLMUnavailableError: ``backend="openai"`` without a key or client.
    """
    available = llm.available if llm is not None else settings.openai_api_key is not None
    if backend == "claude":
        return "claude"
    if backend == "openai" and not available:
        raise LLMUnavailableError(
            "选择了 `--backend openai`，但没有配置 OpenAI API Key。",
            why="OPENAI_API_KEY 为空，无法用 OpenAI 评分；还没有开始抓取。",
            fix="在 `.env` 中填写 OPENAI_API_KEY，或改用 `--backend claude`"
            "（由 Claude Code 在 /scout 里评分，不花 OpenAI 额度）。",
        )
    return "openai" if available else "claude"


_COMMENT = re.compile(r"%%.*?%%", re.DOTALL)


def build_profile_text(settings: Settings, prefs: JobPreferences) -> tuple[str, list[str]]:
    """Candidate profile for scoring: Master Résumé body (no contact frontmatter) + notes.

    E-mails and phone numbers are redacted (the text may be sent to OpenAI). Returns the text and
    warnings (missing / unreadable résumé).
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


def _refresh_tracker(vault: VaultPaths, warnings: list[str]) -> None:
    """Re-export the Excel tracker after new notes (best effort, never fails the run)."""
    try:
        from landed_agent.excel_exporter import export_tracker  # noqa: PLC0415 - optional step

        export_tracker(vault)
    except LandedError as err:
        warnings.append(f"Excel 没有更新：{err.what}")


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


def _create_note(
    vault: VaultPaths,
    item: ScoredJob,
    *,
    day: date,
    existing: set[str],
    weights: Mapping[str, float] | None,
) -> CreatedNote:
    job = item.job
    name = clean_company_name(job.company.replace("`", ""))
    if not name:
        raise VaultError(
            f"公司名「{_inline(job.company, 40)}」无法用作笔记名。",
            why="去掉文件名里不能用的字符后什么也没剩下。",
            fix="这条岗位已跳过。",
        )
    role = _inline(job.title, 200) or job.title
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
    vault_io.append_timeline(
        path,
        TimelineEntry(
            day=day,
            text=f"/scout 发现岗位（来源 {job.source}），匹配分 {item.match_score}，"
            f"评级 {item.tier.value}",
        ),
    )
    created = not _company_exists(vault, name)
    company_note = vault_io.ensure_company_note(
        vault, name, overview=_company_overview(item, day=day, note=path), job_id=job_id
    )
    return CreatedNote(
        key=item.key,
        job_id=job_id,
        path=path,
        company_note=company_note,
        company_created=created,
        tier=item.tier,
    )


def ingest_scored(
    scored: Sequence[ScoredJob],
    *,
    settings: Settings,
    store: DedupStore,
    today: date | None = None,
    weights: Mapping[str, float] | None = None,
) -> IngestResult:
    """File scored jobs: A/B → job note + company note; every job → marked seen.

    Jobs the store has already seen are skipped (no second note). A job whose note cannot be
    written is reported in ``failed`` / ``warnings`` and **not** marked seen, so the next run
    retries it. ``weights`` are only quoted in the diagnosis (defaults 50 / 30 / 20).
    """
    vault = settings.paths
    day = today or config_today(settings)
    result = IngestResult()
    existing: set[str] | None = None
    for item in rank(scored):
        job = item.job
        if store.is_seen(url=job.url, company=job.company, title=job.title):
            result.already_seen.append(item.key)
            continue
        current = item
        if item.tier in _INGEST_TIERS:
            if existing is None:
                existing = vault_io.existing_job_ids(vault)
            try:
                created = _create_note(vault, item, day=day, existing=existing, weights=weights)
            except LandedError as err:
                result.failed.append(item.key)
                result.warnings.append(
                    f"没有为「{_inline(job.company, 60)} · {_inline(job.title, 60)}」创建笔记："
                    f"{err.what}"
                )
                continue
            existing.add(created.job_id)
            result.created.append(created)
            current = item.model_copy(
                update={"job_id": created.job_id, "note_path": _rel(created.path, vault)}
            )
        store.mark_seen(
            url=job.url,
            company=job.company,
            title=job.title,
            source=job.source,
            job_id=current.job_id,
        )
        result.marked_seen += 1
        result.scored.append(current)
    return result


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


def _apply_ingest(report: ScoutReport, result: IngestResult, vault: VaultPaths) -> None:
    for created in result.created:
        report.created.append(created.job_id)
        report.notes[created.job_id] = _rel(created.path, vault)
        company = _rel(created.company_note, vault)
        if company not in report.companies:
            report.companies.append(company)
        if created.company_created and company not in report.companies_created:
            report.companies_created.append(company)
    report.already_seen += len(result.already_seen)
    report.warnings.extend(result.warnings)
    if result.created:
        _refresh_tracker(vault, report.warnings)


def _summarise_scores(
    report: ScoutReport, scored: Sequence[ScoredJob], ingested: IngestResult | None = None
) -> None:
    """Counts per tier, the Top 5 (non-Skip) and the Skip list.

    With ``ingested``, its items (which carry job_id / note_path) replace the scored ones and jobs
    that were already seen before are left out, so re-ingesting a packet reports nothing new.
    """
    updated = {item.key: item for item in ingested.scored} if ingested else {}
    skip = set(ingested.already_seen) if ingested else set()
    items = [updated.get(item.key, item) for item in scored if item.key not in skip]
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
        "· 只想试一遍流程：`landed scout run --dry-run --fixture "
        "tests/fixtures/scout/jobspy_rows.json`。",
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
) -> ScoutReport:
    """Scrape (or load ``fixture``) → filter → dedupe → score → ingest.

    Raises:
        VaultError / SchemaValidationError: ``Job_Preferences.md`` is missing or invalid.
        LLMUnavailableError: ``backend="openai"`` without a key (checked before scraping).
        ExternalServiceError: every site failed.
        ConfigError: python-jobspy is missing or rejected the search arguments.
    """
    vault = settings.paths
    day = today or config_today(settings)
    prefs = load_preferences(vault.job_preferences)
    resolved = resolve_backend(backend, settings, llm)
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
            _apply_ingest(report, ingested, vault)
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


def _read_json(path: Path, what: str) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise LandedError(
            f"找不到{what} `{path}`。",
            why="路径可能写错了，或者文件还没有生成。",
            fix="检查路径；评分包和评分文件都在 `vault/.landed/scout/` 下。",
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
            fix="重新运行 `landed scout score <raw.json> --backend claude` 生成评分包。",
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
) -> ScoutReport:
    """Apply Claude's scores to a packet and ingest the result (``landed scout ingest``).

    ``scores`` defaults to the packet's ``scores_path`` (only when it lies inside
    ``vault/.landed/``). Jobs without a score stay unscored and are not marked seen.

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
    breakdowns = parse_claude_scores(_read_json(scores, "评分文件"), retry_command=command)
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
    jobs = _full_jobs(loaded, report.warnings)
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
    _apply_ingest(report, ingested, vault)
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

    Always writes a packet (``out`` or ``vault/.landed/scout/<date>_packet.json``); with the
    OpenAI backend it also writes the matching scores file, so both backends finish with
    ``landed scout ingest --packet P``. ``out`` must be a ``.json`` file outside the vault or
    under ``.landed/``, and is never an existing file (except this tool's own earlier packet for
    the same jobs).

    Raises:
        VaultError: ``out`` is not allowed (see above).
    """
    vault = settings.paths
    day = today or config_today(settings)
    jobs = load_raw_jobs(raw)
    prefs = load_preferences(vault.job_preferences)
    resolved = resolve_backend(backend, settings, llm)
    report = ScoutReport(
        backend=resolved,
        vault=str(vault.root),
        queries=None,
        fetched=len(jobs),
        filtered_out=None,
        duplicates=None,
        new=len(jobs),
    )
    profile_text, warnings = build_profile_text(settings, prefs)
    report.warnings.extend(warnings)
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
