"""Interview prep: intel summary → ``04_Interviews`` prep doc + company note + job link (§7).

Pipeline (``run_prep``, offline-capable with injected clients):

1. :func:`~landed_agent.search_client.build_intel_queries` + ``search_all`` (Tavily / Exa /
   fixture), 2. :func:`~landed_agent.scraper_intel.fetch_markdown` (7-day cache), 3.
   :func:`summarize_heuristic` (offline fallback; ``/prep`` lets Claude write the summary
   instead and calls ``landed prep build``), 4. STAR mapping
   (:mod:`landed_agent.star_matcher`), 5. :func:`write_prep_report`.

The summary is checked before anything is written (:func:`finalize_summary`): every item needs
at least one http(s) source link (items without one are dropped), every cited page is looked up
in the intel cache (a page that was never fetched is *unverified*; a cached page that reads like
prompt injection is *suspicious*, whatever the summary says), and ``corroborated`` is recomputed:
True only when the counted sources (neither suspicious nor unverified) span ≥ 2 independent sites
(registrable domains). A summary's own claim is never trusted.

The prep doc follows DESIGN_SYSTEM §8.2: one H1, a ``[!summary]`` overview, a table of contents,
question tables with source links and 多源印证 / 单一来源 per row, verbatim excerpts in a folded
``[!quote]-`` callout, the STAR table and ``[!tip]`` hints, gaps in ``[!warning]``, a
``[!todo]`` countdown plan of Tasks-plugin lines (``- [ ] … %% task:<id> %% 📅 YYYY-MM-DD``)
counting back from the interview date, and an ``[!info]`` source list with publication and fetch
dates.

Regenerating never loses the user's work: ``## 我的笔记`` and everything after it is kept
verbatim, H2 sections the user added are carried over in place, ticked tasks stay ticked (matched
by task id, then text; ticks the new plan has no task for are kept as they were), and unknown
frontmatter keys, tags and cssclasses are merged. The frontmatter ``landed_hash`` fingerprints
the generated part; when it does not match (the user edited generated text, or the doc predates
the hash) the old file is copied to ``vault/.landed/prep/backup/`` first and the report says so.
The doc for a job + stage is found again through the job's ``prep_doc`` (or the frontmatter),
so a changed interview date renames the file instead of creating a second one.

All page-derived text is untrusted (iron rule 9): it goes through :func:`safe_inline`
(``vault_io.neutralize_markdown`` once, Tasks signifiers and table pipes escaped), so it can
never run code, embed notes, fake a due date or break the layout. URLs must have a plain ASCII
host (:func:`~landed_agent.search_client.safe_http_url`) and are percent-encoded as link targets.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    computed_field,
    field_validator,
    model_validator,
)

from landed_agent import vault_io
from landed_agent.config import Settings, VaultPaths, get_settings
from landed_agent.config import today as config_today
from landed_agent.errors import (
    ConfirmationRequired,
    LandedError,
    SchemaValidationError,
    VaultError,
)
from landed_agent.logging_setup import redact
from landed_agent.schemas import (
    CompanyNote,
    InterviewPrep,
    JobNote,
    JobRecord,
    JobStatus,
    TimelineEntry,
    clean_company_name,
    plain_value,
    single_line,
    wikilink_target,
)
from landed_agent.scraper_intel import (
    Fetcher,
    IntelDoc,
    cached_doc,
    fetch_markdown,
    intel_cache_dir,
)
from landed_agent.search_client import (
    SearchClient,
    SearchResult,
    build_intel_queries,
    canonical_url,
    get_search_client,
    host_of,
    looks_like_injection,
    normalize_stage,
    parse_date,
    prep_fix,
    safe_http_url,
    search_all,
    site_of,
)
from landed_agent.star_matcher import (
    FRAMEWORK_SOURCE_LABELS,
    METHOD_LABELS,
    STRENGTH_LEGEND,
    Embedder,
    StarMapping,
    StarStory,
    framework_label,
    framework_origin,
    load_stories,
    match_stories,
    normalize_key,
    resolve_framework,
    strength_text,
    values_for,
)

__all__ = [
    "CATEGORIES",
    "CATEGORY_LABELS",
    "INJECTION_MARK",
    "MY_NOTES",
    "STAGE_SOURCE_LABELS",
    "STAR_HINTS_IGNORED",
    "UNDATED",
    "UNFETCHED_MARK",
    "IntelSummary",
    "PlanTask",
    "PrepContext",
    "PrepReport",
    "QuestionItem",
    "SourceRef",
    "conclusion_line",
    "countdown_plan",
    "countdown_text",
    "date_line",
    "finalize_summary",
    "interview_detail",
    "load_summary",
    "past_date_note",
    "past_task",
    "prep_filename",
    "render_prep_doc",
    "run_prep",
    "safe_inline",
    "stage_for",
    "star_line",
    "star_mapping",
    "summarize_heuristic",
    "task_prefix",
    "today_tasks",
    "with_detail",
    "write_prep",
    "write_prep_report",
]

logger = logging.getLogger(__name__)

Category = Literal["coding", "system_design", "behavioral", "oa", "process"]
CATEGORIES: tuple[str, ...] = ("coding", "system_design", "behavioral", "oa", "process")
CATEGORY_LABELS: dict[str, str] = {
    "coding": "Coding",
    "system_design": "System Design",
    "behavioral": "BQ",
    "oa": "OA",
    "process": "流程",
}
_CATEGORY_ALIASES = {
    "bq": "behavioral",
    "behavior": "behavioral",
    "behaviour": "behavioral",
    "behavioural": "behavioral",
    "system-design": "system_design",
    "systemdesign": "system_design",
    "sd": "system_design",
    "design": "system_design",
    "online-assessment": "oa",
    "assessment": "oa",
    "algorithm": "coding",
    "algorithms": "coding",
    "leetcode": "coding",
    "流程": "process",
    "interview-process": "process",
}
#: Where the prep stage came from (``PrepReport.stage_source``).
STAGE_SOURCE_LABELS: dict[str, str] = {
    "option": "按 --stage 指定",
    "job_status": "按岗位状态",
    "default": "默认：岗位还没进入面试阶段",
}
MY_NOTES = "我的笔记"
SECTION_TOC = "目录"
SECTION_PROCESS = "流程概览"
SECTION_QUESTIONS = "高频题"
SECTION_STAR = "STAR 映射表"
SECTION_GAPS = "缺口建议"
SECTION_PLAN = "倒计时计划"
SECTION_SOURCES = "来源"
_TOC = (
    SECTION_PROCESS,
    SECTION_QUESTIONS,
    SECTION_STAR,
    SECTION_GAPS,
    SECTION_PLAN,
    SECTION_SOURCES,
    MY_NOTES,
)
_GENERATED_SECTIONS = frozenset({SECTION_TOC, *_TOC[:-1]})
_PRESERVE_LINE = (
    "> 重新运行 /prep 时，这一节、你自己加的章节和已勾选的任务都会保留；"
    "手册里其他地方的改动会先备份到 `.landed/prep/backup/`。"
)
_MY_NOTES_PLACEHOLDER = "%% 记录面试官、真实题目和反馈。 %%"
#: The one wording of the prompt-injection flag (search results, fetched pages, the doc).
INJECTION_MARK = "（疑似提示注入，不计入多源印证）"
#: A cited page the CLI never fetched.
UNFETCHED_MARK = "（没有抓取记录，不计入多源印证）"
#: The 来源 line of a doc built from recorded pages (``prep build --offline``, ``prep run``
#: with ``--fixture``).
OFFLINE_SOURCES = "来源是录制的离线示例数据，不是联网抓取的网页"
#: The warning for a summary that carries ``star_hints`` (they are never shown).
STAR_HINTS_IGNORED = "summary 里的 star_hints 已忽略，STAR 提示只根据你的故事原文生成"
_CORROBORATED = "多源印证"
_SINGLE = "单一来源"
_SAME_SITE = "单一来源 · 同一网站"
_LEGEND = (
    "说明：多源印证 = 至少两个不同网站都提到；"
    "单一来源 = 只有一个网站提到（同一网站的多个页面算一个）。"
    "标着「疑似提示注入」或「没有抓取记录」的页面不计入。"
)
_TEXT_MAX = 300
_QUOTE_MAX = 240
_PER_CATEGORY = 8
_PROCESS_MAX = 6
_DEFAULT_HORIZON_DAYS = 7
_SHORT_PLAN_DAYS = 1
#: File-name date part of a prep doc whose interview date is not known yet.
UNDATED = "undated"
_TODAY_SHOWN = 3
_TOP_REPORTED = 5
_INTERVIEW_STATUSES = frozenset({JobStatus.OA, JobStatus.SCREEN, JobStatus.ONSITE})
_OWN_FRONTMATTER = frozenset({"intel_method", "intel_offline", "landed_hash", "cssclasses", "tags"})
_SUMMARY_SHAPE = (
    "按 `/prep` 第 4 步的汇总格式修改；或在 Claude Code 里重新运行 `/prep`，让它按格式写汇总。"
)

#: ``lookup(url) -> cached page or None`` (see :func:`~landed_agent.scraper_intel.cached_doc`).
Lookup = Callable[[str], IntelDoc | None]


# ── untrusted text → safe Markdown ──────────────────────────────────────────────────────────

# Tasks-plugin signifiers (due, scheduled, start, done, created, cancelled, recurrence,
# priorities, id, depends-on, on-completion): untrusted text must not set task fields.
_TASK_SIGNIFIERS = re.compile(
    "[\U0001f4c5⏳\U0001f6eb✅➕❌\U0001f501⏫\U0001f53c\U0001f53d⏬\U0001f194⛔\U0001f3c1]️?"
)
# Invisible marks that can hide or reorder text: zero-width space, LRM / RLM, word joiner, BOM
# (ZWNJ / ZWJ stay: scripts and emoji need them).
_INVISIBLE = re.compile("[\u061c\u200b\u200e\u200f\u2060\ufeff]")
# Linear-time: bodies never scan past the next bracket / parenthesis.
_MD_LINK_TEXT = re.compile(
    r"!?\[([^\[\]\n]*(?:\[[^\[\]\n]*\][^\[\]\n]*)*)\]\([^()\n]*(?:\([^()\n]*\)[^()\n]*)*\)"
)
_EMPHASIS = re.compile(r"(\*\*|__)")
_ALIAS_UNSAFE = re.compile(r"[\[\]|#^\\`<>%*]")
_URL_SAFE = ":/?#@!$&'*+,;=%~-._"
_BAD_PERCENT = re.compile(r"%(?![0-9A-Fa-f]{2})")
_LONE_BRACKET = re.compile(r"(?<!\\)([\[\]])")
_WORD_CHAR = re.compile(r"[A-Za-z0-9]")
# ``[ ]`` / ``[x]``: a Tasks checkbox wherever the text lands at the start of a list item.
_CHECKBOX_LIKE = re.compile(r"(?<!\\)\[(.)\]")
# A list / quote / ordered-list marker at the very start (the text may begin a line).
_BLOCK_START = re.compile(r"^(?:[>*+-]|\d{1,9}(?=[.)]))")


def _cut(text: str, limit: int) -> str:
    """``text`` capped at ``limit`` characters with ``…``, never in the middle of a word."""
    if len(text) <= limit:
        return text
    head = text[: limit - 1]
    if _WORD_CHAR.match(text[limit - 1]) and _WORD_CHAR.match(head[-1:] or " "):
        space = head.rfind(" ")
        if space >= limit * 0.6:
            head = head[:space]
    return head.rstrip(" ,;:，；：、") + "…"


def safe_inline(text: str, *, limit: int = _TEXT_MAX) -> str:
    """One line of untrusted text, safe inside a note, a table cell or a task line.

    Collapses to one line, drops invisible marks (zero-width space, LRM / RLM, BOM), every
    backslash, Tasks signifier emoji and link targets (sources are linked separately), then
    applies ``vault_io.neutralize_markdown`` exactly once
    and escapes ``|``, ``#`` (no tags), ``%%`` (no hidden comments), checkbox-like ``[ ]`` and a
    leading list / quote marker (no fake task or callout when the text starts a line). Capped
    at ``limit`` (cut at a word boundary).
    """
    plain = _INVISIBLE.sub("", single_line(str(text))).replace("\\", "")
    plain = _TASK_SIGNIFIERS.sub("", plain)
    plain = _MD_LINK_TEXT.sub(lambda m: m.group(1), plain)
    plain = _cut(_EMPHASIS.sub("", plain).strip(), limit)
    safe = vault_io.neutralize_markdown(plain)
    safe = safe.replace("|", "\\|").replace("#", "\\#").replace("%%", "\\%\\%")
    safe = _CHECKBOX_LIKE.sub(r"\\[\1\\]", " ".join(safe.split()))
    return _BLOCK_START.sub(_escape_block_start, safe, count=1)


def _escape_block_start(match: re.Match[str]) -> str:
    marker = match.group()
    return marker + "\\" if marker[0].isdigit() else "\\" + marker


# Our own diagnostics name commands / paths in backticks; safe_inline escapes every backtick,
# so these known spans are turned back into inline code (they cannot start a Dataview query).
_CODE_SPAN = re.compile(r"\\`((?:landed |\.landed/|--|values_framework)[^`\\\n]{0,160}?)\\`")


def _diagnostic(text: str) -> str:
    """A warning line for the doc: :func:`safe_inline` with our command / path spans as code."""
    return _CODE_SPAN.sub(r"`\1`", safe_inline(text, limit=400))


def _link_text(text: str, limit: int = 80) -> str:
    """Untrusted text for inside ``[…]`` of a link: :func:`safe_inline` + every bracket escaped.

    Brackets ``neutralize_markdown`` already escaped (``\\[\\[``) are not escaped twice.
    """
    return _LONE_BRACKET.sub(r"\\\1", safe_inline(text, limit=limit))


def _alias(text: str, limit: int = 80) -> str:
    """Text for a wikilink alias: no brackets, pipes, backslashes or markup characters."""
    return _ALIAS_UNSAFE.sub("", single_line(str(text)))[:limit].strip()


def _href(url: str) -> str:
    """A link target that cannot break Markdown or a table.

    Spaces, parentheses, brackets, pipes, backticks and ``<>`` are percent-encoded, and so is a
    ``%`` that does not start a valid escape (``%%`` would open an Obsidian comment).
    """
    return quote(_BAD_PERCENT.sub("%25", url), safe=_URL_SAFE)


def _host(url: str) -> str:
    """Host without ``www.``, Markdown-safe (``https://www.example.com/x`` → ``example.com``)."""
    return safe_inline(host_of(url) or site_of(url) or "link", limit=80) or "link"


def _site_link(url: str, link: str | None = None) -> str:
    """``[host](link)``: the host of the normalised ``url``, the target as given (``link``)."""
    return f"[{_host(url)}]({_href(link or url)})"


def _note_link(name: str, alias: str | None = None) -> str:
    """``[[name|alias]]`` for a vault note name, or plain safe text when the name is unusable."""
    if not name or _ALIAS_UNSAFE.search(name):
        return safe_inline(alias or name)
    shown = _alias(alias) if alias else ""
    return f"[[{name}|{shown}]]" if shown else f"[[{name}]]"


# ── summary models ──────────────────────────────────────────────────────────────────────────


def _http_url(value: Any) -> str | None:
    """The normalised form of a safe http(s) URL (see ``safe_http_url``), else None."""
    text = safe_http_url(value)
    if text is None:
        return None
    url = canonical_url(text)
    return url if safe_http_url(url) is not None else None


def _untracked(link: str) -> str:
    """``link`` without the tracking parameters (``utm_*``, ``fbclid``, ``gclid``, ``mc_eid`` …).

    A parameter is kept only when :func:`canonical_url` keeps it, so the rules are the ones of
    :func:`landed_agent.dedup_store.normalize_url`; the order of the rest and the fragment stay.
    """
    parts = urlsplit(link)
    kept = set(parse_qsl(urlsplit(canonical_url(link)).query))
    pairs = [pair for pair in parse_qsl(parts.query) if pair in kept]
    return urlunsplit(parts._replace(query=urlencode(pairs)))


class SourceRef(BaseModel):
    """One source page: URL (http(s), normalised), title, publication and fetch dates.

    ``url`` is the normalised form used for matching (cache, de-duplication); ``link`` is the
    URL as the summary gave it (same page, safe host) minus tracking parameters, the one shown
    in the doc.

    ``suspicious`` can be set by a summary but only ever turned on by Landed; ``verified``
    (True = the page is in the intel cache) is never read from input — :func:`finalize_summary`
    sets it when it has a cache lookup.
    """

    model_config = ConfigDict(extra="ignore")

    url: str
    link: str = ""
    title: str = ""
    snippet: str = ""
    published: date | None = None
    fetched: date | None = Field(
        default=None, validation_alias=AliasChoices("fetched", "fetched_at", "fetch_date")
    )
    source: str = ""
    suspicious: bool = False
    verified: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def _keep_link(cls, data: Any) -> Any:
        if isinstance(data, dict) and not data.get("link"):
            return {**data, "link": data.get("url")}
        return data

    @field_validator("url", mode="before")
    @classmethod
    def _url(cls, value: Any) -> str:
        url = _http_url(value)
        if url is None:
            msg = "来源必须是域名正常的 http(s) 链接"
            raise ValueError(msg)
        return url

    @field_validator("link", mode="before")
    @classmethod
    def _link(cls, value: Any) -> str:
        return safe_http_url(value) or ""

    @model_validator(mode="after")
    def _link_is_the_url(self) -> SourceRef:
        if not self.link or _http_url(self.link) != self.url:
            self.link = self.url
        else:
            self.link = _untracked(self.link)
        return self

    @field_validator("title", "source", mode="before")
    @classmethod
    def _line(cls, value: Any) -> str:
        return single_line(str(value or ""))[:200]

    @field_validator("snippet", mode="before")
    @classmethod
    def _snippet(cls, value: Any) -> str:
        return single_line(str(value or ""))[:500]

    @field_validator("published", "fetched", mode="before")
    @classmethod
    def _date(cls, value: Any) -> date | None:
        return parse_date(value)

    @field_validator("suspicious", mode="before")
    @classmethod
    def _suspicious(cls, value: Any) -> bool:
        return value is True or str(value).strip().casefold() in {"true", "1", "yes"}

    @field_validator("verified", mode="before")
    @classmethod
    def _verified(cls, value: Any) -> None:
        del value  # never trusted from input

    @property
    def site(self) -> str:
        """Registrable site (``forum.example.org`` → ``example.org``)."""
        return site_of(self.url)

    @property
    def counted(self) -> bool:
        """Whether the page counts toward 多源印证 (not suspicious, not known to be unfetched)."""
        return not self.suspicious and self.verified is not False


class QuestionItem(BaseModel):
    """One interview question or process fact, with the URLs that report it."""

    model_config = ConfigDict(extra="ignore")

    category: Category
    text: str
    sources: list[str] = Field(default_factory=list)
    corroborated: bool = False
    quote: str = ""
    quote_source: str = ""
    #: normalised URL → the URL as given (filled from ``sources``; not written to JSON)
    links: dict[str, str] = Field(default_factory=dict, exclude=True)

    @model_validator(mode="before")
    @classmethod
    def _keep_links(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        raw = data.get("sources")
        items = [raw] if isinstance(raw, str | dict) else list(raw or [])
        links: dict[str, str] = {}
        for item in [*items, data.get("quote_source")]:
            given = item.get("url") if isinstance(item, dict) else item
            url, shown = _http_url(given), safe_http_url(given)
            if url and shown:
                links.setdefault(url, shown)
        return {**data, "links": links}

    @field_validator("category", mode="before")
    @classmethod
    def _category(cls, value: Any) -> Any:
        key = normalize_key(str(value or ""))
        return _CATEGORY_ALIASES.get(key, key.replace("-", "_"))

    @field_validator("text", mode="before")
    @classmethod
    def _text(cls, value: Any) -> str:
        text = single_line(str(value or ""))[:_TEXT_MAX]
        if not text:
            msg = "题目不能为空"
            raise ValueError(msg)
        return text

    @field_validator("quote", mode="before")
    @classmethod
    def _quote(cls, value: Any) -> str:
        return single_line(str(value or ""))[:_QUOTE_MAX]

    @field_validator("quote_source", mode="before")
    @classmethod
    def _quote_source(cls, value: Any) -> str:
        return _http_url(value) or ""

    @field_validator("sources", mode="before")
    @classmethod
    def _sources(cls, value: Any) -> list[str]:
        items = [value] if isinstance(value, str | dict) else list(value or [])
        urls: list[str] = []
        for item in items:
            raw = item.get("url") if isinstance(item, dict) else item
            url = _http_url(raw)
            if url and url not in urls:
                urls.append(url)
        return urls


class IntelSummary(BaseModel):
    """Interview intel for one company / role / stage (the ``prep build --summary`` input).

    ``process`` items may be plain strings (category ``process`` is implied); ``method`` is
    ``heuristic`` (offline) or ``summary`` (Claude / manual). ``star_hints`` is still accepted
    (older summaries) but never rendered: STAR tips come only from the user's own stories
    (iron rule 1), and a summary that has them gets the :data:`STAR_HINTS_IGNORED` warning.
    """

    model_config = ConfigDict(extra="ignore")

    company: str
    role: str = ""
    stage: str = ""
    process: list[QuestionItem] = Field(default_factory=list)
    questions: list[QuestionItem] = Field(default_factory=list)
    sources: list[SourceRef] = Field(default_factory=list)
    notes: str = ""
    star_hints: dict[str, str] = Field(default_factory=dict)
    method: str = "summary"

    @field_validator("company", "role", "stage", "method", mode="before")
    @classmethod
    def _line(cls, value: Any) -> str:
        return single_line(str(value or ""))[:200]

    @field_validator("process", mode="before")
    @classmethod
    def _process(cls, value: Any) -> list[Any]:
        items = list(value or [])
        result: list[Any] = []
        for item in items:
            if isinstance(item, str):
                result.append({"category": "process", "text": item, "sources": []})
            elif isinstance(item, dict):
                result.append({**item, "category": "process"})
            else:
                result.append(item)
        return result

    @field_validator("sources", mode="before")
    @classmethod
    def _sources(cls, value: Any) -> list[Any]:
        items = list(value or [])
        return [{"url": item} if isinstance(item, str) else item for item in items]

    @field_validator("notes", mode="before")
    @classmethod
    def _notes(cls, value: Any) -> str:
        if isinstance(value, list):
            value = "\n".join(str(item) for item in value)
        return str(value or "")[:2000]

    @field_validator("star_hints", mode="before")
    @classmethod
    def _hints(cls, value: Any) -> dict[str, str]:
        if not isinstance(value, Mapping):
            return {}
        return {normalize_key(str(k)): single_line(str(v))[:200] for k, v in value.items() if v}


_ERROR_MESSAGES = {
    "missing": "缺少这一项",
    "string_type": "应该是一段文字",
    "list_type": "应该是列表 [...]",
    "dict_type": "应该是对象 {...}",
    "literal_error": "只能是 coding / system_design / behavioral / oa / process 之一",
    "model_type": "应该是对象 {...}",
    "bool_type": "应该是 true 或 false",
}


def _error_path(loc: Sequence[Any]) -> str:
    path = ""
    for part in loc:
        path += f"[{part}]" if isinstance(part, int) else (f".{part}" if path else str(part))
    return path or "（整个文件）"


def _error_message(error: Mapping[str, Any]) -> str:
    kind = str(error.get("type", ""))
    if kind in _ERROR_MESSAGES:
        return _ERROR_MESSAGES[kind]
    message = str(error.get("msg", ""))
    return message.removeprefix("Value error, ") or kind


def load_summary(path: Path) -> IntelSummary:
    """Read an :class:`IntelSummary` JSON file (a ``{"summary": …}`` wrapper is accepted).

    Raises:
        SchemaValidationError: missing file, invalid JSON or a summary that does not validate
            (``details.errors`` lists the fields; the message names the first five in Chinese).
    """
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SchemaValidationError(
            f"找不到情报汇总文件 {path.name}。",
            why="landed prep build 需要 /prep 第 2 步写出的汇总 JSON。",
            fix="在 Claude Code 里重新运行 `/prep`，它会写出这个文件；"
            "或对这个岗位运行 `landed prep run`，用离线启发式汇总自动生成。",
            code="file_not_found",
            title="找不到情报汇总",
            details={"path": str(path)},
        ) from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        where = (
            f"（第 {exc.lineno} 行第 {exc.colno} 列）"
            if isinstance(exc, json.JSONDecodeError)
            else ""
        )
        raise SchemaValidationError(
            f"情报汇总 {path.name} 不是有效的 JSON{where}。",
            why="常见原因：多了或少了逗号、引号没有成对、文件不是 UTF-8。",
            fix=_SUMMARY_SHAPE,
            details={"path": str(path), "exception": type(exc).__name__},
        ) from exc
    if isinstance(data, dict) and isinstance(data.get("summary"), dict):
        data = data["summary"]
    try:
        return IntelSummary.model_validate(data)
    except ValidationError as exc:
        errors = [
            {"field": _error_path(error.get("loc", ())), "message": _error_message(error)}
            for error in exc.errors(include_url=False, include_input=False)
        ]
        shown = "；".join(f"{e['field']}：{e['message']}" for e in errors[:5])
        prefix = f"共 {len(errors)} 处，前 5 处：" if len(errors) > 5 else ""
        raise SchemaValidationError(
            f"情报汇总 {path.name} 的格式不对。",
            why=prefix + shown,
            fix=_SUMMARY_SHAPE,
            details={"path": str(path), "errors": errors},
        ) from None


# ── checking a summary ──────────────────────────────────────────────────────────────────────


def _norm_text(text: str) -> str:
    return re.sub(r"[\W_]+", " ", single_line(text).casefold()).strip()


def _merge_items(
    items: Iterable[QuestionItem], sources: dict[str, SourceRef]
) -> tuple[list[QuestionItem], list[str], list[str]]:
    """``(kept items, texts dropped for having no source, texts dropped as personal data)``.

    Duplicate items are merged; a quote that carries personal data is removed.
    """
    merged: list[QuestionItem] = []
    unsourced: list[str] = []
    personal: list[str] = []
    for item in items:
        if not item.sources:
            unsourced.append(item.text)
            continue
        if _personal(item.text):
            personal.append(item.text)
            continue
        for url in item.sources:
            sources.setdefault(url, SourceRef(url=item.links.get(url, url)))
        twin = next(
            (
                m
                for m in merged
                if m.category == item.category and _norm_text(m.text) == _norm_text(item.text)
            ),
            None,
        )
        if twin is not None:
            twin.sources.extend(u for u in item.sources if u not in twin.sources)
            twin.corroborated = twin.corroborated or item.corroborated
            continue
        merged.append(item.model_copy(deep=True))
    for item in merged:
        if item.quote_source not in item.sources:
            item.quote_source = item.sources[0]
        if item.quote and _personal(item.quote):
            item.quote = ""
    return merged, unsourced, personal


def _corroborate(items: Iterable[QuestionItem], sources: Mapping[str, SourceRef]) -> list[str]:
    """Recompute ``corroborated`` (≥ 2 sites among counted pages); return withdrawn claims."""
    withdrawn: list[str] = []
    for item in items:
        sites = {site_of(url) for url in item.sources if sources[url].counted}
        actual = len(sites) >= 2
        if item.corroborated and not actual:
            withdrawn.append(item.text)
        item.corroborated = actual
    return withdrawn


def _default_tz() -> tzinfo:
    return get_settings().tz


def _verify(sources: Mapping[str, SourceRef], lookup: Lookup, zone: tzinfo) -> dict[str, IntelDoc]:
    """Fill ``verified`` / ``suspicious`` / fetch date / title of each source from the cache.

    Returns the cached pages by URL.
    """
    found: dict[str, IntelDoc] = {}
    for url, ref in sources.items():
        doc = lookup(url)
        if doc is None:
            ref.verified = False
            continue
        found[url] = doc
        ref.verified = True
        ref.suspicious = ref.suspicious or doc.suspicious
        if ref.fetched is None:
            ref.fetched = doc.fetched_at.astimezone(zone).date()
        if not ref.title:
            ref.title = doc.title
    return found


def _page_words(markdown: str) -> str:
    """Page text as :func:`_norm_text` words, link targets and emphasis removed."""
    text = _MD_LINK_TEXT.sub(lambda m: m.group(1), markdown.replace("\\", ""))
    return " " + _norm_text(_EMPHASIS.sub("", text)) + " "


def _check_quotes(
    items: Iterable[QuestionItem], sources: Mapping[str, SourceRef], pages: Mapping[str, IntelDoc]
) -> list[str]:
    """Remove each quote that is not on its cached page (or comes from a suspicious one).

    Returns the removed quotes.
    """
    words: dict[str, str] = {}
    removed: list[str] = []
    for item in items:
        if not item.quote:
            continue
        url = item.quote_source
        page = pages.get(url)
        found = False
        if page is not None and not sources[url].suspicious:
            if url not in words:
                words[url] = _page_words(page.markdown)
            found = f" {_norm_text(item.quote)} " in words[url]
        if not found:
            removed.append(item.quote)
            item.quote = ""
    return removed


def _hosts(refs: Iterable[SourceRef], limit: int = 4) -> str:
    names = list(dict.fromkeys(host_of(ref.url) or ref.site for ref in refs))
    more = "等" if len(names) > limit else ""
    return "、".join(names[:limit]) + more


def _example(texts: Sequence[str]) -> str:
    """``（例如「<first>」）`` naming the first affected item (cut at a word boundary, ``…``)."""
    return f"（例如「{_cut(single_line(texts[0]), 60)}」）" if texts else ""


def finalize_summary(
    summary: IntelSummary, *, lookup: Lookup | None = None, tz: tzinfo | None = None
) -> tuple[IntelSummary, list[str]]:
    """Check a summary before it is written: ``(clean summary, warnings in Chinese)``.

    Sources are de-duplicated by normalised URL (cited URLs missing from ``sources`` are
    added); items without a source link and items carrying contact details or other personal
    data are dropped; duplicate items are merged. With a ``lookup`` (the intel cache) every
    source is verified: a page that was never fetched is unverified, a cached page that reads
    like prompt injection is suspicious, missing fetch dates (in ``tz``) and titles are filled
    in, and a quote must appear (normalised) on its cached, non-suspicious page or it is
    removed. ``corroborated`` is then recomputed: ≥ 2 independent sites among the pages that
    are neither suspicious nor unverified. Each warning names its first affected item.
    """
    sources: dict[str, SourceRef] = {}
    for ref in summary.sources:
        known = sources.get(ref.url)
        if known is None:
            sources[ref.url] = ref.model_copy()
        elif ref.suspicious:
            known.suspicious = True
    # Process facts filed under ``questions`` are moved to ``process``.
    process, unsourced_p, personal_p = _merge_items(
        [*summary.process, *(q for q in summary.questions if q.category == "process")], sources
    )
    questions, unsourced_q, personal_q = _merge_items(
        [q for q in summary.questions if q.category != "process"], sources
    )
    quotes: list[str] = []
    if lookup is not None:
        pages = _verify(sources, lookup, tz or _default_tz())
        quotes = _check_quotes([*process, *questions], sources, pages)
    withdrawn = _corroborate([*process, *questions], sources)
    warnings: list[str] = []
    unsourced = [*unsourced_p, *unsourced_q]
    if unsourced:
        warnings.append(
            f"已忽略 {len(unsourced)} 条没有来源链接的条目{_example(unsourced)}："
            "每条结论都必须带来源。"
        )
    personal = [*personal_p, *personal_q]
    if personal:
        warnings.append(f"已忽略 {len(personal)} 条含联系方式或个人信息的条目。")
    if withdrawn:
        warnings.append(
            f"{len(withdrawn)} 条标为「{_CORROBORATED}」的条目实际只有一个独立且可信的来源，"
            f"已改为「{_SINGLE}」{_example(withdrawn)}。"
        )
    if quotes:
        warnings.append(
            f"已删除 {len(quotes)} 条原文摘录{_example(quotes)}：在抓取的网页里找不到这段原话"
            "（或那个网页没有抓取记录、疑似提示注入）。"
        )
    suspicious = [ref for ref in sources.values() if ref.suspicious]
    if suspicious:
        warnings.append(
            f"{len(suspicious)} 个页面疑似提示注入（{_hosts(suspicious)}）：不计入多源印证；"
            "只有这些页面提到的题目不会排进「优先准备」和练习任务。"
        )
    unverified = [ref for ref in sources.values() if ref.verified is False]
    if unverified:
        warnings.append(
            f"{len(unverified)} 个来源没有抓取记录（{_hosts(unverified)}），不计入多源印证："
            "先用 `landed intel fetch` 抓取这些网址再生成。"
        )
    undated = [ref for ref in sources.values() if ref.published is None and ref.fetched is None]
    if undated:
        warnings.append(
            f"{len(undated)} 个来源没有发布日期也没有抓取日期，无法判断新旧（{_hosts(undated)}）。"
        )
    clean = summary.model_copy(
        update={"process": process, "questions": questions, "sources": list(sources.values())}
    )
    return clean, warnings


# ── heuristic summary (offline fallback) ────────────────────────────────────────────────────

_LIST_MARKER = re.compile(r"^\s*(?:[-*+]|\d{1,3}[.)])\s+")
_HEADING = re.compile(r"^\s*#{1,6}\s+(?P<text>.+?)\s*#*\s*$")
_QUOTE_MARKER = re.compile(r"^\s*(?:>\s*)+")
_LABEL = re.compile(
    r"^(?P<label>coding|algorithms?|system\s+design|design|behaviou?ral|bq|oa|online\s+assessment"
    r"|process|interview\s+process|流程|算法|系统设计|行为面)\s*[:：]\s*",
    re.IGNORECASE,
)
_LABEL_CATEGORY = {
    "coding": "coding",
    "algorithm": "coding",
    "algorithms": "coding",
    "算法": "coding",
    "system design": "system_design",
    "design": "system_design",
    "系统设计": "system_design",
    "behavioral": "behavioral",
    "behavioural": "behavioral",
    "bq": "behavioral",
    "行为面": "behavioral",
    "oa": "oa",
    "online assessment": "oa",
    "process": "process",
    "interview process": "process",
    "流程": "process",
}
_CUES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "behavioral",
        re.compile(
            r"tell me about|describe a (?:time|situation)|a time (?:when|you)|\bbehaviou?ral\b"
            r"|\bbq\b|leadership principle|why do you want|讲一次|讲一个|举例|行为面",
            re.IGNORECASE,
        ),
    ),
    (
        "oa",
        re.compile(
            r"online assessment|\boa\b|hackerrank|codesignal|codility|take-home|在线测评|笔试",
            re.IGNORECASE,
        ),
    ),
    (
        "system_design",
        re.compile(
            r"system design|\bdesign (?:a|an|the)\b|设计一个|系统设计|architecture|feature store"
            r"|exactly-once|streaming pipeline|distributed system"
            r"|how would you (?:design|build|scale|schedule)",
            re.IGNORECASE,
        ),
    ),
    (
        "coding",
        re.compile(
            r"leetcode|algorithm|\bimplement\b|given (?:a|an)\b|\barray|\bstring|linked list"
            r"|binary|\btree|\bgraph|\bheap|hash ?map|dynamic programming|\bdp\b|sliding window"
            r"|\bsort|\bmerge|interval|\blru\b|\bcoding question|算法|数组|链表|二叉树",
            re.IGNORECASE,
        ),
    ),
)
_PROCESS_CUE = re.compile(
    r"\brounds?\b|recruiter|phone screen|onsite|on-site|hiring manager|team match"
    r"|interview process|timeline|\d+\s*(?:min|mins|minutes|分钟)\b|轮|流程|电话面|终面",
    re.IGNORECASE,
)
_PROCESS_HEADING = re.compile(r"process|timeline|流程|rounds?|overview|stages?", re.IGNORECASE)
_STOP_WORDS_TEXT = (
    "a an the of to and or in on for with by you your how what would about me tell time is "
    "are be that this using then discuss we look it its at as from was were do does did can "
    "could should will one i my our their they he she them"
)
_STOP_WORDS = frozenset(_STOP_WORDS_TEXT.split())
_CJK = re.compile(r"[㐀-鿿]")
_SIMILAR = 0.5
# Lines no interview question needs: contact details, links, shell commands, requests for
# credentials or personal data (phishing-style text on scraped pages).
_UNWANTED_LINE = re.compile(
    r"(?<![\w.+-])[\w.+-]+@[\w-]+\.[\w.-]+|https?://|\bwww\.[\w-]+\."
    r"|\b(?:curl|wget|sudo|chmod|powershell|iex)\b|\|\s*(?:ba|z)?sh\b|\brm\s+-rf\b"
    r"|\b(?:send|provide|enter|share|submit|e-?mail|upload|give|confirm|verify)\b[^.\n]{0,40}"
    r"\b(?:ssn|social\s+security|passwords?|passcodes?|bank\s+(?:account|details|login)"
    r"|routing\s+number|credit\s+card|iban|passport|date\s+of\s+birth|login\s+details"
    r"|(?:phone|mobile|cell)\s+number|home\s+address)\b"
    r"|\byour\s+(?:ssn|social\s+security|passwords?|bank\s+account|passport|credit\s+card"
    r"|(?:phone|mobile|cell)\s+number|home\s+address)\b"
    r"|(?:提供|发送|填写|上传|告诉|发给)[^。\n]{0,20}"
    r"(?:身份证|银行卡|银行账号|密码|护照|社保号|手机号|电话号码|住址|家庭地址)",
    re.IGNORECASE,
)
# "jane dot doe at example dot com", "jane [at] example (dot) com": a spelled-out e-mail.
_AT = r"(?:\s+at\s+|\s*[(\[{]\s*at\s*[)\]}]\s*)"
_DOT = r"(?:\s+dot\s+|\s*[(\[{]\s*dot\s*[)\]}]\s*)"
_SPELLED_EMAIL = (
    rf"[\w-]{_AT}[\w-]+(?:{_DOT}[\w-]+){{0,3}}{_DOT}"
    r"(?:com|org|net|io|edu|gov|cn|co|uk|de|ai|dev|me|info)\b"
)
# Personal data beyond logging_setup.redact (which replaces labelled 7-digit local numbers, US
# SSNs and WeChat / QQ / Telegram accounts): any 3-4 or 3-2-4 digit group, even one redact keeps
# (a never-issued SSN shape, a number followed by a unit), the mere mention of a messenger or an
# SSN, spelled-out e-mails and "reach me / my name is / I'm Jane Doe" lines (a page about one
# named person).
_PII_LINE = re.compile(
    r"(?<![\w.-])\d{3}-\d{4}(?![\w-]|[.,]\d)|(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])"
    r"|\b(?:ssn|social\s+security\s+(?:number|no))\b"
    r"|\b(?:wechat|weixin|whatsapp|telegram|kakaotalk|line\s+id|qq)\b|微信|手机号"
    r"|\b(?:reach|ping|contact|dm|text|e-?mail)\s+(?:me|her|him|them|us)\b|\bcall\s+me\b"
    r"|\bmy\s+name\s+is\b|我叫"
    rf"|{_SPELLED_EMAIL}"
    r"|\bI(?:'|’|\s+a)m\s+(?-i:[A-Z][a-z]+\s+[A-Z][a-z]+)\b",
    re.IGNORECASE,
)


def _personal(text: str) -> bool:
    """Whether ``text`` carries contact details or other personal data (never shown)."""
    return redact(text) != text or bool(_PII_LINE.search(text))


def _tokens(text: str) -> frozenset[str]:
    folded = text.casefold()
    words = set()
    for raw in re.findall(r"[a-z0-9][a-z0-9+#-]*", folded):
        if raw in _STOP_WORDS or (len(raw) < 2 and not raw.isdigit()):
            continue
        plural = len(raw) > 3 and raw.endswith("s") and not raw.endswith("ss")
        words.add(raw[:-1] if plural else raw)
    cjk = "".join(_CJK.findall(folded))
    words.update(cjk[i : i + 2] for i in range(len(cjk) - 1))
    return frozenset(words)


def _similar(a: frozenset[str], b: frozenset[str]) -> bool:
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= _SIMILAR


def _cue_category(text: str) -> str | None:
    for category, pattern in _CUES:
        if pattern.search(text):
            return category
    return None


def _heading_category(text: str) -> str | None:
    if _PROCESS_HEADING.search(text) and not _cue_category(text):
        return "process"
    return _cue_category(text)


def _classify(text: str, label: str | None, context: str | None) -> str | None:
    if label:
        category: str | None = label
    elif context == "process":
        # Under a process heading only an actual question may be a question; facts stay process.
        asked = text.endswith(("?", "？"))
        category = (_cue_category(text) if asked else None) or "process"
    else:
        category = _cue_category(text) or context
        if category is None and _PROCESS_CUE.search(text):
            category = "process"
    if context == "oa" and category in {"coding", None}:
        category = "oa"
    return category


class _Candidate(BaseModel):
    category: str
    text: str
    url: str
    tokens: frozenset[str]


def _candidates(doc: IntelDoc) -> tuple[list[_Candidate], int]:
    """Question / process candidates of one page + the number of lines ignored as injection."""
    found: list[_Candidate] = []
    suppressed = 0
    context: str | None = None
    for raw_line in doc.markdown.split("\n"):
        line = _QUOTE_MARKER.sub("", raw_line).replace("\\", "").strip()
        if not line:
            continue
        heading = _HEADING.match(line)
        if heading:
            context = _heading_category(heading.group("text"))
            continue
        listed = bool(_LIST_MARKER.match(line))
        text = _LIST_MARKER.sub("", line)
        text = _EMPHASIS.sub("", _MD_LINK_TEXT.sub(lambda m: m.group(1), text)).strip()
        label_match = _LABEL.match(text)
        label = None
        if label_match:
            label = _LABEL_CATEGORY.get(re.sub(r"\s+", " ", label_match.group("label").casefold()))
            text = text[label_match.end() :].strip()
        if not 8 <= len(text) <= _TEXT_MAX:  # first: the line checks are not linear-time
            continue
        if looks_like_injection(text) or _UNWANTED_LINE.search(text) or _personal(text):
            suppressed += 1
            continue
        if not (listed or label or text.endswith(("?", "？"))):
            continue
        category = _classify(text, label, context)
        if category is None:
            continue
        found.append(_Candidate(category=category, text=text, url=doc.url, tokens=_tokens(text)))
    return found, suppressed


def _group(candidates: Sequence[_Candidate]) -> list[list[_Candidate]]:
    groups: list[list[_Candidate]] = []
    for candidate in candidates:
        for group in groups:
            if group[0].category == candidate.category and any(
                _similar(candidate.tokens, member.tokens) for member in group
            ):
                group.append(candidate)
                break
        else:
            groups.append([candidate])
    return groups


def summarize_heuristic(
    docs: Sequence[IntelDoc],
    *,
    company: str,
    role: str = "",
    stage: str = "",
    results: Sequence[SearchResult] = (),
    tz: tzinfo | None = None,
) -> IntelSummary:
    """An offline :class:`IntelSummary` from fetched pages (no LLM).

    List items, labelled lines (``Coding: …``) and questions (``…?``) are classified by the
    heading above them and by keyword cues into Coding / System Design / BQ / OA / process;
    similar items (token Jaccard ≥ 0.5, same category) from different pages are merged with all
    their source URLs. Lines that look like prompt injection, contain an e-mail address, a URL
    or a shell command, or ask for credentials / personal data are ignored. A page is
    suspicious when its text, title, or the search result that found it reads like prompt
    injection. Fetch dates are calendar days in ``tz`` (default LANDED_TIMEZONE). Up to 8 items
    per category (6 process facts), most-corroborated first.
    """
    zone = tz or _default_tz()
    by_url = {result.key: result for result in results}
    sources: list[SourceRef] = []
    candidates: list[_Candidate] = []
    suppressed_total = 0
    failed = 0
    for doc in docs:
        if not doc.ok:
            failed += 1
            continue
        found, suppressed = _candidates(doc)
        candidates.extend(found)
        suppressed_total += suppressed
        hit = by_url.get(doc.url) or by_url.get(canonical_url(doc.requested_url or doc.url))
        sources.append(
            SourceRef(
                url=doc.url,
                title=doc.title or (hit.title if hit else ""),
                snippet=hit.snippet if hit else "",
                published=hit.published if hit else None,
                fetched=doc.fetched_at.astimezone(zone).date(),
                source=hit.source if hit else "web",
                suspicious=doc.suspicious or bool(hit and hit.suspicious),
            )
        )
    suspicious = {ref.url for ref in sources if ref.suspicious}
    items: list[tuple[int, QuestionItem]] = []
    for order, group in enumerate(_group(candidates)):
        urls = list(dict.fromkeys(member.url for member in group))
        sites = {site_of(url) for url in urls if url not in suspicious}
        # Another page's wording of the same question (the item text is the first page's).
        variant = next((m for m in group[1:] if m.url != group[0].url), None)
        items.append(
            (
                order,
                QuestionItem(
                    category=group[0].category,
                    text=_capital(group[0].text),
                    sources=urls,
                    corroborated=len(sites) >= 2,
                    quote=variant.text if variant else "",
                    quote_source=variant.url if variant else "",
                ),
            )
        )
    items.sort(key=lambda pair: (not pair[1].corroborated, -len(pair[1].sources), pair[0]))
    process = [item for _, item in items if item.category == "process"][:_PROCESS_MAX]
    questions: list[QuestionItem] = []
    for category in CATEGORIES[:-1]:
        questions.extend([item for _, item in items if item.category == category][:_PER_CATEGORY])
    ok = len(docs) - failed
    notes = [f"离线启发式汇总（没有经过 Claude 判断）：从 {ok} 个页面提取了 {len(items)} 条信息。"]
    if failed:
        notes.append(f"{failed} 个页面没有抓取成功。")
    if suppressed_total:
        notes.append(f"{suppressed_total} 行疑似提示注入或含联系方式、命令的文字已忽略。")
    return IntelSummary(
        company=company,
        role=role,
        stage=stage,
        process=process,
        questions=questions,
        sources=sources,
        notes="".join(notes),
        method="heuristic",
    )


# ── countdown plan ──────────────────────────────────────────────────────────────────────────


class PlanTask(BaseModel):
    """One Tasks-plugin line of the countdown plan (``text`` is already Markdown-safe).

    ``task_id`` (a short stable key such as ``practice``) is written as an Obsidian comment
    before the due date, so a tick survives a reworded task. ``box`` is the checkbox
    character the user set in Obsidian (Tasks statuses: ``x`` done, ``-`` cancelled, ``/`` in
    progress …; not part of the JSON, which has ``status`` in words); ``done`` is ``x``.
    ``raw`` is a ticked line kept from the previous doc that the new plan has no task for; it
    is written back as it was (not part of the JSON).
    """

    text: str
    due: date | None = None
    done: bool = False
    done_on: date | None = None
    task_id: str = ""
    box: str = Field(default=" ", exclude=True)
    raw: str = Field(default="", exclude=True)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def status(self) -> Literal["done", "open", "cancelled", "in_progress"]:
        """``done`` / ``cancelled`` (``[-]``) / ``in_progress`` (``[/]``) / ``open``."""
        if self.done:
            return "done"
        if self.box == "-":
            return "cancelled"
        return "in_progress" if self.box == "/" else "open"

    @property
    def open(self) -> bool:
        """Still to do: neither done nor cancelled, and not a line kept as it was."""
        return not self.done and self.box != "-" and not self.raw

    def render(self) -> str:
        """``- [ ] text %% task:<id> %% 📅 YYYY-MM-DD`` (``- [x] … ✅ YYYY-MM-DD`` when done)."""
        if self.raw:
            return self.raw
        box = "x" if self.done else (self.box if len(self.box) == 1 else " ")
        line = f"- [{box}] {self.text}"
        if self.task_id:
            line += f" %% task:{self.task_id} %%"
        if self.due is not None:
            line += f" \U0001f4c5 {self.due.isoformat()}"
        if self.done_on is not None and (self.done or self.box == "-"):
            line += f" {'✅' if self.done else '❌'} {self.done_on.isoformat()}"
        return line


_TASK_LINE = re.compile(r"^\s*(?:>\s?)*[-*+] \[(?P<box>[^\]])\] (?P<body>.*)$")
_QUOTE_PREFIX = re.compile(r"^\s*(?:>\s?)*")
_TASK_ID = re.compile(r"\s*%% task:(?P<id>[a-z0-9-]{1,40}) %%")
_DUE = re.compile(r"\s*\U0001f4c5\s*(?P<due>\d{4}-\d{2}-\d{2})")
_DONE_ON = re.compile(r"\s*[✅❌]\s*(?P<done>\d{4}-\d{2}-\d{2})")  # done / cancelled date


def _old_tasks(lines: Iterable[str]) -> list[PlanTask]:
    """The task lines among ``lines`` with a status the user set (``[x]``, ``[-]``, ``[/]`` …)."""
    found: list[PlanTask] = []
    for line in lines:
        match = _TASK_LINE.match(line.rstrip("\r"))
        if match is None or not match.group("box").strip():
            continue
        box = match.group("box")
        body = match.group("body")
        task_id = _TASK_ID.search(body)
        due = _DUE.search(body)
        done_on = _DONE_ON.search(body)
        text = _DONE_ON.sub("", _DUE.sub("", _TASK_ID.sub("", body))).strip()
        found.append(
            PlanTask(
                text=text,
                due=parse_date(due.group("due")) if due else None,
                done=box in {"x", "X"},
                done_on=parse_date(done_on.group("done")) if done_on else None,
                task_id=task_id.group("id") if task_id else "",
                box="x" if box in {"x", "X"} else box,
                raw=_QUOTE_PREFIX.sub("", line.rstrip()),
            )
        )
    return found


def _trusted(item: QuestionItem, refs: Mapping[str, SourceRef]) -> bool:
    """Whether at least one source of ``item`` was fetched by the CLI and is not flagged.

    Only such items become 优先准备, ``top_questions`` or the practice task: a page that was
    never fetched (or reads like prompt injection) cannot pick what the user practises.
    """
    return any(url in refs and refs[url].counted for url in item.sources)


def _sorted(
    items: Iterable[QuestionItem], refs: Mapping[str, SourceRef] | None = None
) -> list[QuestionItem]:
    """Most credible first: corroborated, then more sources; untrusted items last."""
    known = refs or {}
    return sorted(
        items, key=lambda q: (not _trusted(q, known), not q.corroborated, -len(q.sources))
    )


def _picks(summary: IntelSummary, category: str | None = None) -> list[QuestionItem]:
    """Questions worth preparing first (see :func:`_trusted`), best first."""
    refs = _refs(summary)
    items = [q for q in summary.questions if category is None or q.category == category]
    return [q for q in _sorted(items, refs) if _trusted(q, refs)]


def _top(summary: IntelSummary, category: str, count: int) -> list[str]:
    return [safe_inline(q.text) for q in _picks(summary, category)[:count]]


def task_prefix(company: str, stage: str) -> str:
    """``<Company> <Stage>：`` — the start of every task line (``""`` without a company)."""
    return f"{safe_inline(company, limit=40)} {stage}：" if company else ""


_CHECKS = {
    "OA": "检查网络、电脑和 OA 平台的登录",
    "Onsite": "确认地点或视频链接，检查网络、设备和摄像头",
}
_SCREEN_CHECK = "检查网络、耳机和安静的环境"
_INTRO = "准备 2 分钟自我介绍和 3 个反问问题"
_MOCKS = {
    "OA": "模拟一次限时 OA（计时、不切换标签页）",
    "Onsite": "模拟一轮完整面试：Coding + System Design + BQ",
}


def countdown_plan(
    *,
    stage: str,
    interview_date: date | None,
    today: date,
    summary: IntelSummary,
    mapping: StarMapping,
    company: str = "",
) -> list[PlanTask]:
    """Review tasks with due dates counting back from ``interview_date``.

    Preparation steps (read the doc, write missing stories, the top questions per category,
    rehearse the mapped stories, a stage-specific mock) are spread evenly from ``today`` to the
    day before; then the logistics check the day before and the interview itself. With one day
    or less left the plan keeps the essentials: read, top questions, STAR rehearsal, the
    self-introduction (not for an OA), the logistics check and the interview. Without a date
    the plan covers the next 7 days and has no interview task; a past date gives no plan.
    Questions only reported by injection-flagged pages are never practice tasks. Every task
    starts with ``<Company> <Stage>：`` so it reads well in a vault-wide Tasks query and has a
    stable ``task_id``.
    """
    target = interview_date or today + timedelta(days=_DEFAULT_HORIZON_DAYS)
    if target < today:
        return []
    span = (target - today).days
    short = interview_date is not None and span <= _SHORT_PLAN_DAYS
    prefix = task_prefix(company, stage)
    steps: list[tuple[str, str]] = [("read", "通读本手册和来源，标出不熟的题")]
    if mapping.gaps and not short:
        names = "、".join(safe_inline(g.value_name, limit=40) for g in mapping.gaps[:2])
        steps.append(("gaps", f"补写 STAR 故事：{names}"))
    coding = (_top(summary, "oa", 2) if stage == "OA" else []) or _top(summary, "coding", 2)
    steps.append(
        (
            "practice",
            "练习高频题：" + "；".join(coding)
            if coding
            else "限时练 3 道与岗位相关的 Coding 题（每道 ≤ 45 分钟）",
        )
    )
    if stage != "OA" and not short:
        design = _top(summary, "system_design", 1)
        steps.append(
            (
                "design",
                f"练 1 道系统设计并讲清取舍：{design[0]}"
                if design
                else "练 1 道系统设计（需求 → 估算 → 架构 → 取舍）",
            )
        )
    stories = list(dict.fromkeys(s.story for m in mapping.matches for s in m.stories))[:4]
    if stories:
        names = "、".join(safe_inline(name, limit=40) for name in stories)
        steps.append(("stories", f"复习 STAR 故事，各讲一遍（每个 ≤ 2 分钟）：{names}"))
    if stage == "Screen":
        steps.append(("mock", _INTRO))
    elif not short:
        steps.append(("mock", _MOCKS.get(stage, _INTRO)))
    elif stage != "OA":
        steps.append(("intro", _INTRO))
    prep_days = [today + timedelta(days=offset) for offset in range(span)] or [today]
    tasks: list[PlanTask] = []
    for index, (key, step) in enumerate(steps):
        slot = round(index * (len(prep_days) - 1) / max(1, len(steps) - 1))
        tasks.append(PlanTask(text=prefix + step, due=prep_days[slot], task_id=key))
    if interview_date is not None:
        check = _CHECKS.get(stage, _SCREEN_CHECK)
        if span >= 1:
            check, due = check + "；早睡", target - timedelta(days=1)
        else:
            check, due = ("开始前" if stage == "OA" else "面试前 30 分钟") + check, target
        tasks.append(PlanTask(text=prefix + check, due=due, task_id="check"))
        final = "完成 OA" if stage == "OA" else "参加面试"
        tasks.append(PlanTask(text=prefix + final, due=target, task_id="interview"))
    return tasks


def _apply_done(tasks: Sequence[PlanTask], old_plan: Iterable[str]) -> list[PlanTask]:
    """Carry statuses from the previous plan: by ``task_id``, then by text; keep the rest."""
    old = _old_tasks(old_plan)
    used: set[int] = set()
    result: list[PlanTask] = []
    for task in tasks:
        match = next(
            (
                i
                for i, o in enumerate(old)
                if i not in used and task.task_id and o.task_id == task.task_id
            ),
            None,
        )
        if match is None:
            match = next(
                (i for i, o in enumerate(old) if i not in used and o.text == task.text), None
            )
        if match is None:
            result.append(task)
            continue
        used.add(match)
        previous = old[match]
        result.append(
            task.model_copy(
                update={
                    "done": previous.done,
                    "done_on": previous.done_on,
                    "box": previous.box,
                }
            )
        )
    carried = [task for i, task in enumerate(old) if i not in used]
    return [*carried, *result]


# ── rendering ───────────────────────────────────────────────────────────────────────────────


class PrepContext(BaseModel):
    """What the prep doc is for: company, role, job note, stage and dates."""

    company: str
    role: str = ""
    job_id: str = ""
    job_note: str | None = None
    stage: str = "Screen"
    interview_date: date | None = None
    date_label: str | None = None
    #: time and format of the interview from the job's timeline, e.g. ``10:00 PT，30 分钟``
    date_detail: str | None = None
    today: date

    @property
    def deadline(self) -> bool:
        """Whether the date is a deadline (an OA) rather than an appointment."""
        return self.stage == "OA"

    @property
    def label(self) -> str:
        """``电话面试`` (the job's label), else ``OA 截止`` / ``面试日期``."""
        return safe_inline(self.date_label or "", limit=20) or (
            "OA 截止" if self.deadline else "面试日期"
        )


def countdown_text(target: date, today: date, *, deadline: bool = False) -> str:
    """Relative wording of DESIGN_SYSTEM §3.4 / §7.6.

    Deadlines (OA): ``今天截止`` / ``明天截止`` / ``还剩 N 天`` / ``已逾期 N 天``; interviews:
    ``今天`` / ``明天`` / ``还剩 N 天`` / ``已过去 N 天``.
    """
    days = (target - today).days
    if days < 0:
        return f"已逾期 {-days} 天" if deadline else f"已过去 {-days} 天"
    if days == 0:
        return "今天截止" if deadline else "今天"
    if days == 1:
        return "明天截止" if deadline else "明天"
    return f"还剩 {days} 天"


def conclusion_line(questions: int, process: int, corroborated: int) -> str:
    """``11 条结论（题目 8 · 流程 3）：多源印证 3 · 单一来源 8`` (zero parts left out)."""
    total = questions + process
    if total == 0:
        return "还没有结论"
    kinds = " · ".join(
        part
        for part in (f"题目 {questions}" * bool(questions), f"流程 {process}" * bool(process))
        if part
    )
    single = total - corroborated
    trust = " · ".join(
        part
        for part in (
            f"{_CORROBORATED} {corroborated}" * bool(corroborated),
            f"{_SINGLE} {single}" * bool(single),
        )
        if part
    )
    return f"{total} 条结论（{kinds}）：{trust}"


def _counts(summary: IntelSummary) -> tuple[int, int, int]:
    """``(questions, process facts, corroborated conclusions)``."""
    corroborated = sum(1 for q in (*summary.questions, *summary.process) if q.corroborated)
    return len(summary.questions), len(summary.process), corroborated


def _refs(summary: IntelSummary) -> dict[str, SourceRef]:
    return {ref.url: ref for ref in summary.sources}


def _credibility(item: QuestionItem) -> str:
    if item.corroborated:
        return _CORROBORATED
    if len(item.sources) > 1 and len({site_of(url) for url in item.sources}) == 1:
        return _SAME_SITE
    return _SINGLE


def _source_link(url: str, refs: Mapping[str, SourceRef]) -> str:
    ref = refs.get(url)
    mark = ""
    if ref is not None and ref.suspicious:
        mark = INJECTION_MARK
    elif ref is not None and ref.verified is False:
        mark = UNFETCHED_MARK
    return _site_link(url, ref.link if ref is not None else None) + mark


def _links(item: QuestionItem, refs: Mapping[str, SourceRef]) -> str:
    return "、".join(_source_link(url, refs) for url in item.sources)


def star_line(mapping: StarMapping) -> str:
    """``4/4 个价值观有故事（Google 风格 · 按关键词匹配），缺口 0 个`` (doc and terminal)."""
    method = METHOD_LABELS.get(mapping.method, mapping.method)
    return (
        f"{mapping.covered}/{mapping.total} 个价值观有故事"
        f"（{framework_label(mapping.framework)} · {method}），缺口 {len(mapping.gaps)} 个"
    )


def date_line(context: PrepContext) -> str:
    """``2026-12-22（还剩 3 天）10:00 PT · 30 分钟`` (DESIGN_SYSTEM §7.6) or 未定."""
    if context.interview_date is None:
        return f"未定（按 {_DEFAULT_HORIZON_DAYS} 天安排复习；确定后加 `--date` 重新生成）"
    left = countdown_text(context.interview_date, context.today, deadline=context.deadline)
    return with_detail(f"{context.interview_date.isoformat()}（{left}）", context.date_detail)


def with_detail(dated: str, detail: str | None) -> str:
    """``2026-12-22（还剩 3 天）`` + ``10:00 PT · 30 分钟``: the countdown stays by the date.

    A detail without a time of day gets a `` · `` first: ``2026-12-24（还剩 5 天）· 限时 90 分钟``.
    """
    if not detail:
        return dated
    if _TIME.match(detail):
        return dated + detail
    return dated + ("· " if dated.endswith("）") else " · ") + detail


def past_task(context: PrepContext) -> str | None:
    """``面试已结束：在「我的笔记」记下题目和反馈`` (OA: ``OA 已截止：…``) once the date passed."""
    when = context.interview_date
    if when is None or when >= context.today:
        return None
    done = "OA 已截止" if context.deadline else "面试已结束"
    return f"{done}：在「{MY_NOTES}」记下题目和反馈"


def today_tasks(plan: Sequence[PlanTask], context: PrepContext) -> list[str]:
    """What is due today, in full: the open tasks due by today, or the past-date task."""
    past = past_task(context)
    if past:
        return [past]
    prefix = task_prefix(context.company, context.stage)
    return [
        t.text.removeprefix(prefix)
        for t in plan
        if t.open and (t.due is None or t.due <= context.today)
    ]


def _today_line(plan: Sequence[PlanTask], context: PrepContext) -> str | None:
    """The first 1–3 open tasks due by today (else the next one), for the overview."""
    past = past_task(context)
    if past:
        return past
    prefix = task_prefix(context.company, context.stage)
    open_tasks = [t for t in plan if t.open]
    if not plan:
        return None
    if not open_tasks:
        return "复习任务都完成了。"
    due = [t for t in open_tasks if t.due is None or t.due <= context.today]
    shown = "；".join(t.text.removeprefix(prefix) for t in due[:_TODAY_SHOWN])
    if due:
        extra = len(due) - _TODAY_SHOWN
        more = f"（另有 {extra} 项，见「倒计时计划」）" if extra > 0 else ""
        return shown + more
    nxt = open_tasks[0]
    when = nxt.due.isoformat() if nxt.due else ""
    return f"今天没有到期的任务；下一项（{when}）：{nxt.text.removeprefix(prefix)}"


def _overview(
    context: PrepContext,
    summary: IntelSummary,
    mapping: StarMapping,
    plan: Sequence[PlanTask],
    notes: int,
    *,
    alerts: Sequence[str] = (),
    offline: bool = False,
) -> list[str]:
    if context.job_note:
        job = _note_link(context.job_note, context.role or context.job_note)
    else:
        job = safe_inline(context.role) or "（未关联岗位笔记）"
    lines = [
        "> [!summary] 一页速览",
        *(f"> - **注意**：{_diagnostic(alert)}" for alert in alerts),
        f"> - **岗位**：{job}",
        f"> - **{context.label}**：{date_line(context)}",
    ]
    today = _today_line(plan, context)
    if today:
        lines.append(f"> - **今天要做**：{today}")
    top = _picks(summary)[:1]
    if top:
        lines.append(f"> - **优先准备**：{safe_inline(top[0].text)}（{_credibility(top[0])}）")
    fetched = max((ref.fetched for ref in summary.sources if ref.fetched), default=None)
    fetched_text = f"，最近抓取于 {fetched.isoformat()}" if fetched else ""
    if offline:
        fetched_text = "（录制的离线示例数据）"
    lines += [
        f"> - **情报**：{conclusion_line(*_counts(summary))}；{len(summary.sources)} 个来源"
        f"{fetched_text}",
        f"> - **STAR**：{star_line(mapping)}",
    ]
    if notes:
        lines.append(f"> - **提示**：{notes} 条情报质量提示，见 [[#{SECTION_SOURCES}]]")
    return lines


def _process_section(summary: IntelSummary) -> list[str]:
    if not summary.process:
        return ["暂无流程信息。面试前可以直接问招聘官：一共几轮、每轮多长、考什么。"]
    refs = _refs(summary)
    return [
        f"- {safe_inline(item.text)}（{_credibility(item)}：{_links(item, refs)}）"
        for item in _sorted(summary.process, refs)
    ]


def question_order(stage: str) -> tuple[str, ...]:
    """The 高频题 categories in doc order (terminal too): OA first in an OA doc."""
    if stage == "OA":
        return ("oa", "coding", "system_design", "behavioral")
    return ("coding", "system_design", "behavioral", "oa")


def _questions_section(summary: IntelSummary, context: PrepContext) -> list[str]:
    stage = context.stage
    refs = _refs(summary)
    lines: list[str] = []
    for category in question_order(stage):
        items = _sorted((q for q in summary.questions if q.category == category), refs)
        if not items:
            continue
        lines += [
            "",
            f"### {CATEGORY_LABELS[category]}",
            "| 题目 | 来源 | 可信度 |",
            "| :-- | :-- | :-- |",
        ]
        lines += [
            f"| {safe_inline(q.text)} | {_links(q, refs)} | {_credibility(q)} |" for q in items
        ]
    if not lines:
        return [
            "还没有找到可靠的题目。下一步：在 Claude Code 里运行 "
            f"`{prep_fix(context.job_id, stage, context.interview_date)}`（会用 WebSearch 补充），"
            "或在 Key 文件里配置 `TAVILY_API_KEY` / `EXA_API_KEY` 后重新生成。"
        ]
    lines = [_LEGEND, *lines]
    quotes = [
        q
        for q in [*summary.questions, *summary.process]
        if q.quote and _norm_text(q.quote) != _norm_text(q.text)
    ]
    if quotes:
        lines += ["", f"> [!quote]- 原文摘录（{len(quotes)}）", "> 网页原话，仅供参考。"]
        lines += [
            f"> - 「{safe_inline(q.quote, limit=_QUOTE_MAX)}」 — "
            f"{_source_link(q.quote_source or q.sources[0], refs)}"
            for q in quotes
        ]
    return lines


def _capital(text: str) -> str:
    """``tell me about…`` → ``Tell me about…`` (heuristic items start with a capital)."""
    return text[:1].upper() + text[1:] if text[:1].islower() else text


def _star_section(mapping: StarMapping, notes: Sequence[str] = ()) -> list[str]:
    """The STAR table and tips; every tip is generated from the user's own story text."""
    origin = FRAMEWORK_SOURCE_LABELS.get(mapping.framework_source, mapping.framework_source)
    lines = [
        f"价值观框架：{framework_label(mapping.framework)}（{origin}）· "
        f"{METHOD_LABELS.get(mapping.method, mapping.method)}",
        "",
    ]
    if not mapping.matches:
        return [*lines, "还没有价值观列表。"]
    lines += [
        f"{STRENGTH_LEGEND}。",
        "",
        "| 公司价值观 | 推荐故事 | 匹配度 |",
        "| :-- | :-- | :-- |",
    ]
    # Values sharing a story and a hint share one tip line.
    groups: dict[tuple[str, str], list[str]] = {}
    for match in mapping.matches:
        name = safe_inline(match.value_name, limit=60)
        if not match.stories:
            lines.append(f"| {name} | — | — |")
            continue
        stories = "、".join(_note_link(story.story) for story in match.stories)
        best = match.stories[0]
        lines.append(f"| {name} | {stories} | {strength_text(best.score)} |")
        groups.setdefault((best.story, best.hint), []).append(name)
    if groups:
        lines += ["", "> [!tip] STAR 话术建议"]
        for (story, hint), names in groups.items():
            shown = "、".join(f"**{name}**" for name in names)
            lines.append(f"> - {shown} → {_note_link(story)}：{safe_inline(hint, limit=200)}")
    if notes:
        lines += ["", f"> [!note]- STAR 提示（{len(notes)}）"]
        lines += [f"> - {_diagnostic(note)}" for note in notes]
    if mapping.stories == 0:
        lines += [
            "",
            "还没有 STAR 故事：复制 `01_Profile_Base/STAR_Stories/STAR_Template.md` 开始写。",
        ]
    return lines


def _gaps_section(mapping: StarMapping) -> list[str]:
    if not mapping.gaps:
        return ["每个价值观都至少有一个故事。面试前把每个故事按 STAR 顺序各讲一遍。"]
    lines = [f"> [!warning] 缺少故事的价值观（{len(mapping.gaps)}）"]
    lines += [
        f"> - **{safe_inline(gap.value_name, limit=60)}**：{safe_inline(gap.suggestion, limit=300)}"
        for gap in mapping.gaps
    ]
    return lines


def past_date_note(context: PrepContext) -> str | None:
    """``OA 截止 2026-12-01（已逾期 18 天）：…`` when the date has passed, else None."""
    when = context.interview_date
    if when is None or when >= context.today:
        return None
    left = countdown_text(when, context.today, deadline=context.deadline)
    return (
        f"{context.label} {when.isoformat()}（{left}）：没有新的复习任务。"
        "用 `--date` 指定新的日期重新生成。"
    )


def _plan_section(plan: Sequence[PlanTask], context: PrepContext) -> list[str]:
    lines: list[str] = []
    past = past_date_note(context)
    if past:
        lines.append(_diagnostic(past))
    if plan:
        if lines:
            lines.append("")
        lines += [f"> [!todo] 倒计时复习计划（{len(plan)}）", *(f"> {t.render()}" for t in plan)]
    return lines or ["没有复习任务。"]


def _sources_section(
    summary: IntelSummary,
    failed: Sequence[tuple[str, str]],
    notes: Sequence[str] = (),
    *,
    offline: bool = False,
) -> list[str]:
    lines: list[str] = []
    recorded = [f"> {OFFLINE_SOURCES}。"] if offline else []
    if summary.sources or failed:
        lines += [
            f"> [!info] 来源（{len(summary.sources)}）",
            *recorded,
            f"> {conclusion_line(*_counts(summary))}。",
        ]
    else:
        lines.append(f"没有来源（{OFFLINE_SOURCES}）。" if offline else "没有来源。")
    for ref in summary.sources:
        title = _link_text(ref.title) if ref.title else ""
        host = _host(ref.url)
        text = f"{host} · {title}" if title else host
        parts = [f"[{text}]({_href(ref.link)})"]
        if ref.published:
            parts.append(f"发布 {ref.published.isoformat()}")
        if ref.suspicious:
            parts.append(INJECTION_MARK.strip("（）"))
        elif ref.verified is False:
            parts.append(UNFETCHED_MARK.strip("（）"))
        if ref.fetched and ref.verified is not False:
            parts.append(f"抓取 {ref.fetched.isoformat()}")
        lines.append("> - " + " · ".join(parts))
    for raw_url, reason in failed:
        url = _http_url(raw_url)
        if url is not None:
            link = _site_link(url, safe_http_url(raw_url))
            lines.append(f"> - 没有抓取成功：{link} · {safe_inline(reason, limit=80)}")
    texts = [safe_inline(line, limit=400) for line in summary.notes.split("\n") if line.strip()]
    texts = [text for text in texts if not _personal(text)]
    if texts and (summary.sources or failed):
        lines += [">", *(f"> {text}" for text in texts)]
    elif texts:
        lines += ["", *texts]
    if notes:
        lines += ["", f"> [!warning]- 情报质量提示（{len(notes)}）"]
        lines += [f"> - {_diagnostic(note)}" for note in notes]
    return lines


_CHECKBOX = re.compile(r"^(\s*(?:>\s?)*[-*+] \[)[^\]](\])")


def _content_hash(lines: Iterable[str]) -> str:
    """Fingerprint of the generated part: blank lines, task statuses and ``✅`` / ``❌`` dates
    ignored."""
    kept: list[str] = []
    for line in lines:
        text = _DONE_ON.sub("", _CHECKBOX.sub(r"\1 \2", line.rstrip("\r"))).rstrip()
        if text.strip(" >"):
            kept.append(text)
    return hashlib.sha256("\n".join(kept).encode("utf-8")).hexdigest()[:16]


def _as_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [part for part in re.split(r"[,\s]+", value) if part]
    if isinstance(value, list | tuple):
        return [str(item) for item in value if str(item).strip()]
    return []


def _merge(ours: Sequence[str], theirs: Any) -> list[str]:
    return list(dict.fromkeys([*ours, *_as_list(theirs)]))


def _strip_blank_tail(lines: Sequence[str]) -> list[str]:
    kept = list(lines)
    while kept and not kept[-1].strip():
        kept.pop()
    return kept


def render_prep_doc(
    context: PrepContext,
    summary: IntelSummary,
    mapping: StarMapping,
    plan: Sequence[PlanTask],
    *,
    warnings: Sequence[str] = (),
    doc_notes: Sequence[str] = (),
    alerts: Sequence[str] = (),
    star_notes: Sequence[str] = (),
    my_notes: str = "",
    extra_frontmatter: Mapping[str, Any] | None = None,
    carried: Sequence[tuple[str | None, Sequence[str]]] = (),
    notes_tail: Sequence[str] | None = None,
    failed: Sequence[tuple[str, str]] = (),
    offline: bool = False,
) -> str:
    """The full prep note (frontmatter + body), DESIGN_SYSTEM §8.2 layout.

    ``summary`` should come from :func:`finalize_summary`; its ``star_hints`` are ignored.
    The first screen is the ``[!summary]`` (date and format, today's tasks, the top question,
    intel and STAR counts); ``warnings`` (intel quality) go into a folded callout under 来源
    and the summary points there, ``star_notes`` under the STAR table, ``doc_notes`` (backup)
    right after the summary and ``alerts`` (a company mismatch pushed past with ``--force``)
    as 注意 lines at the top of the summary. ``extra_frontmatter`` is the old doc's frontmatter:
    its own keys are appended after the contract keys and its ``tags`` / ``cssclasses``
    merged with Landed's. ``carried`` are the user's own H2 sections as ``(generated section
    they followed, lines)``; ``notes_tail`` is the old doc from ``## 我的笔记`` to the end,
    written back verbatim (else ``my_notes`` fills a new 我的笔记 section). ``failed`` lists
    ``(url, reason)`` of pages that could not be fetched. The frontmatter gets ``intel_method``
    and ``landed_hash`` (fingerprint of the generated part, see the module docs). ``offline``
    (sources verified against recorded pages) adds ``intel_offline: true`` and says so in the
    summary's 情报 line and at the top of 来源 (:data:`OFFLINE_SOURCES`).
    """
    title = f"{safe_inline(context.company, limit=80)} · {context.stage} 备战手册"
    generated: list[str] = ["", f"# {title}", ""]
    generated += _overview(
        context, summary, mapping, plan, len(warnings), alerts=alerts, offline=offline
    )
    if doc_notes:
        generated += ["", "> [!note] 这份手册", *(f"> - {_diagnostic(n)}" for n in doc_notes)]
    anchored: dict[str | None, list[list[str]]] = {}
    for anchor, lines in carried:
        anchored.setdefault(anchor, []).append(_strip_blank_tail(lines))
    body = list(generated)

    def add_carried(anchor: str | None) -> None:
        for lines in anchored.pop(anchor, []):
            body.extend(["", *lines])

    add_carried(None)
    sections = (
        (SECTION_TOC, [f"- [[#{name}]]" for name in _TOC]),
        (SECTION_PROCESS, _process_section(summary)),
        (SECTION_QUESTIONS, _questions_section(summary, context)),
        (SECTION_STAR, _star_section(mapping, star_notes)),
        (SECTION_GAPS, _gaps_section(mapping)),
        (SECTION_PLAN, _plan_section(plan, context)),
        (SECTION_SOURCES, _sources_section(summary, failed, warnings, offline=offline)),
    )
    for name, lines in sections:
        part = ["", f"## {name}", *lines]
        generated += part
        body += part
        add_carried(name)
    for anchor in list(anchored):
        add_carried(anchor)
    if notes_tail is not None:
        body += ["", *notes_tail]
    else:
        mine = my_notes.strip() or _MY_NOTES_PLACEHOLDER
        body += ["", f"## {MY_NOTES}", _PRESERVE_LINE, "", mine, ""]
    meta = InterviewPrep(
        company=context.company,
        job_id=context.job_id,
        stage=context.stage,
        interview_date=context.interview_date,
        generated=context.today,
        sources=[ref.link for ref in summary.sources],
    )
    old = dict(extra_frontmatter or {})
    metadata: dict[str, Any] = plain_value(meta.model_dump(exclude={"model_extra"}))
    metadata["cssclasses"] = _merge(["landed-note"], old.get("cssclasses"))
    metadata["tags"] = _merge(["interview-prep", f"stage-{context.stage.lower()}"], old.get("tags"))
    metadata["intel_method"] = "heuristic" if summary.method == "heuristic" else "summary"
    if offline:
        metadata["intel_offline"] = True
    metadata["landed_hash"] = _content_hash(generated)
    contract = {*InterviewPrep.model_fields, *_OWN_FRONTMATTER}
    for key, value in old.items():
        if key not in contract:
            metadata.setdefault(key, value)
    note = vault_io.Note(path=Path("prep.md"), metadata=metadata, content="\n".join(body))
    return vault_io.render_note(note)


# ── the previous doc ────────────────────────────────────────────────────────────────────────

_FENCE = re.compile(r"^[ \t>]*(`{3,}|~{3,})")
_H2_LINE = re.compile(r"^##[ \t]+(?P<title>.+?)[ \t]*#*[ \t]*$")


def _split_h2(content: str) -> list[tuple[str | None, list[str]]]:
    """``content`` cut at every H2 outside code fences: ``(title or None, lines)``."""
    sections: list[tuple[str | None, list[str]]] = [(None, [])]
    fence: str | None = None
    for line in content.split("\n"):
        match = _FENCE.match(line)
        if fence is None and match is not None:
            fence = match.group(1)
        elif (
            fence is not None
            and match is not None
            and match.group(1)[0] == fence[0]
            and len(match.group(1)) >= len(fence)
            and not line[match.end() :].strip()
        ):
            fence = None
        elif fence is None and (heading := _H2_LINE.match(line)) is not None:
            sections.append((heading.group("title").strip(), [line]))
            continue
        sections[-1][1].append(line)
    return sections


@dataclass
class _OldDoc:
    """A previous prep doc, cut into what Landed generated and what the user owns."""

    path: Path
    metadata: dict[str, Any]
    readable: bool
    generated: list[str] = field(default_factory=list)
    carried: list[tuple[str | None, list[str]]] = field(default_factory=list)
    notes_tail: list[str] | None = None
    plan: list[str] = field(default_factory=list)

    @property
    def intact(self) -> bool:
        """The generated part is exactly what Landed wrote (ticks aside)."""
        stored = self.metadata.get("landed_hash")
        return self.readable and isinstance(stored, str) and stored == _content_hash(self.generated)


def _read_old(path: Path) -> _OldDoc:
    try:
        note = vault_io.read_note(path)
        metadata, content, readable = dict(note.metadata), note.content, True
    except LandedError:
        content = path.read_text(encoding="utf-8", errors="replace")
        metadata, readable = {}, False
    old = _OldDoc(path=path, metadata=metadata, readable=readable)
    sections = _split_h2(content)
    anchor: str | None = None
    for index, (title, lines) in enumerate(sections):
        if title == MY_NOTES:
            old.notes_tail = [line for _, part in sections[index:] for line in part]
            break
        if title is None or title in _GENERATED_SECTIONS:
            old.generated += lines
            anchor = title
            if title == SECTION_PLAN:
                old.plan = lines
        else:
            old.carried.append((anchor, lines))
    return old


def _doc_meta(path: Path) -> dict[str, Any] | None:
    try:
        return dict(vault_io.read_note(path).metadata)
    except LandedError:
        return None


def _same_company(a: str, b: str) -> bool:
    """Loose company match: equal after normalising, or one is the other plus more words."""
    x = _norm_text(clean_company_name(a))
    y = _norm_text(clean_company_name(b))
    return bool(x and y) and (x == y or x.startswith(y + " ") or y.startswith(x + " "))


def _belongs(meta: Mapping[str, Any] | None, job_id: str, company: str, stage: str) -> bool:
    """Whether a prep doc's frontmatter is the doc for this job (or company) and stage."""
    if not meta or meta.get("type") != "interview_prep":
        return False
    try:
        if normalize_stage(str(meta.get("stage") or "")) != stage:
            return False
    except ValueError:
        return False
    theirs = str(meta.get("job_id") or "").strip()
    if job_id:
        return theirs == job_id
    named = wikilink_target(str(meta.get("company") or ""))
    return not theirs and clean_company_name(named).casefold() == company.casefold()


def _find_doc(vault: VaultPaths, job: JobNote | None, company: str, stage: str) -> Path | None:
    """The existing doc for this job / company + stage: the job's ``prep_doc``, else a scan."""
    directory = vault.interviews
    if not directory.is_dir():
        return None
    job_id = job.job_id if job is not None else ""
    if job is not None and job.prep_doc:
        stem = wikilink_target(job.prep_doc).split("|", 1)[0].rsplit("/", 1)[-1]
        linked = directory / f"{stem}.md" if stem else None
        if linked is not None and linked.is_file():
            meta = _doc_meta(linked)
            if meta is None or _belongs(meta, job_id, company, stage):
                return linked
    for path in sorted(directory.glob("*.md"), reverse=True):
        if not path.name.startswith("_") and _belongs(_doc_meta(path), job_id, company, stage):
            return path
    return None


def _locate(  # noqa: PLR0917 - the parts of a doc's identity
    vault: VaultPaths,
    job: JobNote | None,
    company: str,
    stage: str,
    when: date | None,
    day: date,
) -> tuple[Path, Path | None]:
    """``(path to write, previous doc or None)``.

    The file name carries the interview date (``undated`` while there is none). An existing
    doc is reused; when the date became known or changed it is renamed. A name taken by another
    doc gets ``-2``, ``-3`` … instead of overwriting it.
    """
    del day
    job_id = job.job_id if job is not None else ""
    wanted = vault.interviews / prep_filename(when, company, stage)
    found = _find_doc(vault, job, company, stage)
    if wanted.is_file() and (
        wanted == found or _belongs(_doc_meta(wanted), job_id, company, stage)
    ):
        return wanted, wanted
    if found is not None and when is None:
        return found, found
    target = wanted
    number = 2
    while target.exists() and target != found and number < 100:
        target = wanted.with_name(f"{wanted.stem}-{number}.md")
        number += 1
    return target, found


def _backup(settings: Settings, path: Path) -> Path:
    """Copy ``path`` byte for byte to ``vault/.landed/prep/backup/<stem>.<YYYYMMDD-HHMMSS>.md``."""
    directory = settings.paths.state_dir / "prep" / "backup"
    stamp = datetime.now(settings.tz).strftime("%Y%m%d-%H%M%S")
    text = path.read_bytes()
    for number in range(1, 100):
        suffix = "" if number == 1 else f"-{number}"
        target = directory / f"{path.stem}.{stamp}{suffix}.md"
        try:
            vault_io.create_new_text(target, text)
        except FileExistsError:
            continue
        return target
    msg = f"too many backups of {path.name} in one second"
    raise VaultError(
        f"没能备份 {path.name}。",
        why=msg,
        fix="稍后重试。",
        code="backup_failed",
        title="备份失败",
    )


def _backup_if_needed(
    settings: Settings, old: _OldDoc | None, method: str
) -> tuple[Path, str] | None:
    """Back the previous doc up when regenerating would lose something: ``(copy, reason)``.

    Reasons: ``unreadable`` frontmatter, ``no_hash`` (hand-written or older), ``edited``
    generated text, or ``curated`` (a Claude summary replaced by a heuristic one).
    """
    if old is None:
        return None
    reason = None
    if not old.readable:
        reason = "unreadable"
    elif "landed_hash" not in old.metadata:
        reason = "no_hash"
    elif not old.intact:
        reason = "edited"
    elif old.metadata.get("intel_method") == "summary" and method == "heuristic":
        reason = "curated"
    if reason is None:
        return None
    return _backup(settings, old.path), reason


def _backup_warning(reason: str, backup: str) -> str:
    return {
        "edited": f"备战手册里有生成的内容被改过：原文件已先备份到 `{backup}`。"
        "「我的笔记」、你加的章节和已勾选的任务已保留，其他改动可以从备份里找回。",
        "no_hash": f"原备战手册没有生成校验记录（手写的或旧版本生成的）：已先备份到 `{backup}`，"
        "「我的笔记」和你加的章节已保留。",
        "unreadable": f"原备战手册的属性区（frontmatter）无法读取：已先备份到 `{backup}`，"
        "再按新内容重写。",
        "curated": f"原备战手册用的是 Claude 整理的情报，这次换成了离线启发式汇总："
        f"原文件已先备份到 `{backup}`。",
    }[reason]


# ── writing ─────────────────────────────────────────────────────────────────────────────────


class PrepReport(BaseModel):
    """What :func:`write_prep_report` / :func:`run_prep` did (the CLI ``--json`` body).

    Paths are vault-relative POSIX; ``vault`` is the absolute vault root. Counts:
    ``conclusions`` = questions + process facts; ``corroborated`` + ``single_source`` =
    ``conclusions``. ``backup_path`` is set when the previous doc was copied to
    ``.landed/prep/backup/`` first; ``renamed_from`` when the doc moved to a new date.
    ``date_label`` (``电话面试``) and ``date_detail`` (``10:00 PT · 30 分钟``, plus
    ``（以招聘邮件为准）`` when the summary gives another length) come from the job note;
    ``today_tasks`` lists, in full, the open tasks due by today (after the date: the
    面试已结束 / OA 已截止 task), what the doc's 今天要做 shows.
    ``top_questions[].sources`` are ``{url, site, counted}``. ``offline`` = the sources were
    verified against recorded pages (``intel_offline: true`` in the doc). ``alerts`` (a company
    mismatch pushed past with ``--force``) are also the first ``warnings``.
    """

    vault: str
    path: str
    prep_doc: str
    created: bool
    company: str
    company_note: str | None = None
    company_note_updated: bool = False
    job_id: str | None = None
    job_status: str | None = None
    role: str = ""
    stage: str
    stage_source: str = "default"
    interview_date: date | None = None
    date_label: str | None = None
    date_detail: str | None = None
    days_left: int | None = None
    today_tasks: list[str] = Field(default_factory=list)
    generated: date
    method: str = "summary"
    offline: bool = False
    questions: dict[str, int] = Field(default_factory=dict)
    conclusions: int = 0
    corroborated: int = 0
    single_source: int = 0
    sources: int = 0
    unverified: int = 0
    suspicious: int = 0
    top_questions: list[dict[str, Any]] = Field(default_factory=list)
    star: dict[str, Any] = Field(default_factory=dict)
    gaps: list[dict[str, str]] = Field(default_factory=list)
    plan: list[PlanTask] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    alerts: list[str] = Field(default_factory=list)
    backup_path: str | None = None
    renamed_from: str | None = None
    summary_path: str | None = None
    search: dict[str, Any] | None = None
    fetch: dict[str, Any] | None = None


def stage_for(job_status: JobStatus | None, stage: str | None = None) -> str:
    """The prep stage: ``stage`` (normalised) or derived from the job status (default Screen).

    Raises:
        SchemaValidationError: ``stage`` is not OA / Screen / Onsite (or an alias).
    """
    if stage:
        try:
            normalized = normalize_stage(stage)
        except ValueError as exc:
            raise SchemaValidationError(
                f"未知的面试阶段 `{stage}`。",
                why=str(exc),
                fix="用 `--stage OA`、`--stage Screen` 或 `--stage Onsite`。",
                code="invalid_stage",
                title="面试阶段不正确",
                details={"stage": stage},
            ) from None
        if normalized:
            return normalized
    if job_status in _INTERVIEW_STATUSES and job_status is not None:
        return str(job_status.value)
    return "Screen"


def _stage_source(job: JobNote | None, stage: str | None) -> str:
    if stage:
        return "option"
    return "job_status" if job is not None and job.status in _INTERVIEW_STATUSES else "default"


_LINK_UNSAFE = re.compile(r"[`%]")


def prep_filename(day: date | None, company: str, stage: str) -> str:
    """``<YYYY-MM-DD>_<Company>_<Stage>_Prep.md`` (INTERFACES §2.8); ``undated_…`` without a date.

    Backticks and ``%`` are dropped as well: the name ends up inside wikilinks, where they
    would start inline code (a Dataview query) or an Obsidian comment.
    """
    part = vault_io.filename_part(_LINK_UNSAFE.sub("", company))
    when = day.isoformat() if day is not None else UNDATED
    return f"{when}_{part}_{vault_io.filename_part(stage, max_len=20)}_Prep.md"


def _rel(path: Path, vault: VaultPaths) -> str:
    try:
        return path.resolve().relative_to(vault.root.resolve()).as_posix()
    except ValueError:
        return str(path)


def _company_note(vault: VaultPaths, name: str) -> tuple[Path | None, CompanyNote | None]:
    directory = vault.companies
    if not directory.is_dir():
        return None, None
    for path in sorted(directory.glob("*.md")):
        if path.stem.casefold() == name.casefold() and not path.name.startswith("_"):
            try:
                return path, CompanyNote.model_validate(vault_io.read_note(path).metadata)
            except (ValidationError, LandedError) as exc:
                logger.warning("Company note %s is invalid (%s).", path.name, type(exc).__name__)
                return path, None
    return None, None


def _intel_block(
    summary: IntelSummary, context: PrepContext, stem: str, *, offline: bool = False
) -> str:
    counts = " · ".join(
        f"{CATEGORY_LABELS[c]} {n}"
        for c in question_order(context.stage)
        if (n := sum(1 for q in summary.questions if q.category == c))
    )
    refs = _refs(summary)
    when = context.interview_date
    kind = "OA 截止" if context.deadline else "面试"
    shown = f"{kind} {when.isoformat()}" if when else "日期未定"
    alias = f"{shown} · 更新于 {context.today.isoformat()}"
    lines = [
        f"> [!info] 面试情报 · {context.stage}",
        f"> - 备战手册：[[04_Interviews/{stem}|{alias}]]",
    ]
    lines += [
        f"> - 流程：{safe_inline(item.text)}（{_credibility(item)}：{_links(item, refs)}）"
        for item in _sorted(summary.process, refs)[:2]
    ]
    if counts:
        lines.append(f"> - 高频题：{counts}")
    recorded = "（录制的离线示例数据）" if offline else ""
    lines.append(
        f"> - 情报：{conclusion_line(*_counts(summary))}；来源 {len(summary.sources)} 个{recorded}"
    )
    top = _picks(summary)[:1]
    if top:
        best = top[0]
        why = f"{_credibility(best)}：{_links(best, refs)}"
        lines.append(f"> - 最值得准备：{safe_inline(best.text)}（{why}）")
    return "\n".join(lines)


def _star_block(mapping: StarMapping, stem: str, today: date) -> str:
    lines = [
        f"> [!tip] STAR 映射 · {framework_label(mapping.framework)}",
        f"> - 更新于 {today.isoformat()}",
    ]
    for match in mapping.matches:
        if match.stories:
            stories = "、".join(_note_link(s.story) for s in match.stories)
            lines.append(f"> - {safe_inline(match.value_name, limit=60)} → {stories}")
    if mapping.gaps:
        names = "、".join(safe_inline(g.value_name, limit=60) for g in mapping.gaps)
        lines.append(f"> - 缺口：{names}（补写建议见 [[04_Interviews/{stem}#缺口建议|备战手册]]）")
    return "\n".join(lines)


def _resolve_target(
    vault: VaultPaths, ref: str | None, company: str | None, summary: IntelSummary
) -> tuple[JobRecord | None, str, str]:
    """``(job record or None, company name, role)`` for ``ref`` or ``company``."""
    record = vault_io.find_job(vault, ref) if ref else None
    if record is not None:
        return record, record.job.company_name, record.job.role
    name = clean_company_name(company or "")
    if not name:
        raise VaultError(
            "没有指定岗位或公司，无法生成备战手册。",
            why="需要一个 job_id（推荐）或公司名。",
            fix="在 `landed prep build` 后面写上岗位的 job_id（`landed vault list` 可查看）；"
            '没有岗位笔记就加 `--company "公司名"`。',
            code="prep_target_missing",
            title="缺少目标岗位",
        )
    return None, name, summary.role


def _check_company(summary: IntelSummary, name: str, *, by_job: bool, force: bool) -> list[str]:
    """Raise when the summary is about another company (unless ``force``: then a warning)."""
    if not summary.company or _same_company(summary.company, name):
        return []
    theirs = single_line(summary.company)[:80]
    target = "岗位的" if by_job else " `--company` 的"
    what = f"情报汇总写的公司是「{theirs}」，与{target}「{name}」不一致。"
    if force:
        return [what + "已按 `--force` 继续生成。"]
    raise SchemaValidationError(
        what,
        why="这份汇总可能是为另一家公司写的；用错会把别家的面经写进备战手册。",
        fix="检查汇总 JSON 里的 `company`；确认没问题再加 `--force` 重新运行。",
        code="company_mismatch",
        title="公司对不上",
        details={"summary_company": theirs, "target_company": name},
    )


def _source_checks(summary: IntelSummary) -> list[str]:
    if len(summary.sources) < 2:
        return ["可用来源少于 2 个，题目只能作参考；面试前可以向招聘官确认流程。"]
    return []


_TIME = re.compile(
    r"(?<![\d:])(?P<time>(?:[01]?\d|2[0-3])[:：][0-5]\d)(?![\d:])"
    r"(?:\s*(?P<ampm>[AaPp]\.?[Mm]\.?))?"
    r"(?:\s*(?P<zone>(?:UTC|GMT)(?:[+-]\d{1,2})?|[A-Z]{1,3}T|北京时间|太平洋时间|东部时间))?"
)
_LENGTH = re.compile(
    r"(?<![\d.])(?P<n>\d{1,3})\s*(?P<unit>分钟|min(?:ute)?s?\b)"
    r"|(?<![\d.])(?P<h>\d(?:\.\d)?)\s*(?:个)?(?:小时|hours?\b|hrs?\b)",
    re.IGNORECASE,
)


def interview_detail(entries: Iterable[TimelineEntry], when: date) -> str | None:
    """``10:00 PT · 30 分钟`` from the newest timeline entry that names ``when``, else None.

    Only the time (with AM/PM and a time-zone abbreviation) and the length are taken from the
    entry; the rest of the e-mail-derived text is never copied.
    """
    names = (when.isoformat(), f"{when.month}月{when.day}日")
    for entry in entries:
        start = min((i for name in names if (i := entry.text.find(name)) >= 0), default=-1)
        if start < 0:
            continue
        rest = entry.text[start : start + 80]
        parts: list[str] = []
        clock = _TIME.search(rest)
        if clock:
            ampm = (clock.group("ampm") or "").replace(".", "").upper()
            parts.append(
                " ".join(
                    p
                    for p in (
                        clock.group("time").replace("：", ":"),
                        ampm,
                        clock.group("zone") or "",
                    )
                    if p
                )
            )
        length = _LENGTH.search(rest)
        if length:
            parts.append(
                f"{length.group('n')} 分钟" if length.group("n") else f"{length.group('h')} 小时"
            )
        if parts:
            return " · ".join(parts)
    return None


def _write_company(  # noqa: PLR0917
    vault: VaultPaths,
    context: PrepContext,
    summary: IntelSummary,
    mapping: StarMapping,
    stem: str,
    existing: Path | None,
    *,
    offline: bool = False,
) -> tuple[str | None, bool, str | None]:
    """Update the company note blocks: ``(relative path, changed, warning)``; never raises."""
    blocks = (
        (
            vault_io.COMPANY_SECTIONS[2],
            f"prep-intel-{context.stage.lower()}",
            _intel_block(summary, context, stem, offline=offline),
        ),
        (
            vault_io.COMPANY_SECTIONS[3],
            "prep-star",
            _star_block(mapping, stem, context.today),
        ),
    )
    try:
        path = vault_io.ensure_company_note(vault, context.company, job_id=context.job_id or None)
        changed = False
        for title, block_id, markdown in blocks:
            changed = vault_io.replace_section_block(path, title, block_id, markdown) or changed
    except LandedError as err:
        shown = existing.name if existing else f"{context.company}.md"
        return None, False, f"公司笔记 {shown} 没有更新：{err.what}"
    return _rel(path, vault), changed, None


def _star_mapping(
    vault: VaultPaths,
    company_note: CompanyNote | None,
    embed: Embedder | None,
    stories: Sequence[StarStory],
) -> StarMapping:
    return match_stories(
        list(stories),
        values_for(company_note),
        embed=embed,
        framework=resolve_framework(company_note),
        framework_source=framework_origin(company_note),
    )


def star_mapping(
    settings: Settings,
    *,
    company: str | None = None,
    framework: str | None = None,
    embed: Embedder | None = None,
) -> StarMapping:
    """Map the vault's STAR stories to a company's values (``landed prep star``).

    The framework is ``framework`` when given, else the company note's ``values`` /
    ``values_framework``, else ``generic``. A company without a note gets the generic values
    and a note saying so.

    Raises:
        ConfigError: unknown ``framework``.
    """
    vault = settings.paths
    name = clean_company_name(company or "")
    note_path, note = _company_note(vault, name) if name else (None, None)
    chosen = resolve_framework(note, framework)
    mapping = match_stories(
        load_stories(vault.star_stories),
        values_for(note, framework),
        embed=embed,
        framework=chosen,
        framework_source=framework_origin(note, framework),
    )
    if name and note_path is None:
        mapping.notes.append(
            f"没有找到公司笔记 03_Companies/{name}.md，按{framework_label(chosen)}匹配；"
            "在公司笔记里写 values_framework 可以换成公司自己的价值观。"
        )
    return mapping


def _report_numbers(summary: IntelSummary) -> dict[str, Any]:
    refs = _refs(summary)
    questions = {c: sum(1 for q in summary.questions if q.category == c) for c in CATEGORIES[:-1]}
    questions["process"] = len(summary.process)
    n_questions, n_process, corroborated = _counts(summary)
    return {
        "questions": questions,
        "conclusions": n_questions + n_process,
        "corroborated": corroborated,
        "single_source": n_questions + n_process - corroborated,
        "sources": len(summary.sources),
        "unverified": sum(1 for ref in summary.sources if ref.verified is False),
        "suspicious": sum(1 for ref in summary.sources if ref.suspicious),
        "top_questions": [
            {
                "category": q.category,
                "text": q.text,
                "corroborated": q.corroborated,
                "credibility": _credibility(q),
                "sources": [
                    {
                        "url": refs[url].link if url in refs else url,
                        "site": site_of(url),
                        "counted": refs[url].counted if url in refs else True,
                    }
                    for url in q.sources
                ],
            }
            for q in _picks(summary)[:_TOP_REPORTED]
        ],
    }


def _interview_day(job: JobNote | None, stage: str, interview_date: date | None) -> date | None:
    """``interview_date``, else the job's ``next_deadline`` when the job is in that stage."""
    if interview_date is not None:
        return interview_date
    if job is not None and job.status.value == stage:
        return job.next_deadline
    return None


def write_prep_report(
    settings: Settings,
    *,
    ref: str | None = None,
    company: str | None = None,
    stage: str | None = None,
    interview_date: date | None = None,
    summary: IntelSummary,
    mapping: StarMapping | None = None,
    today: date | None = None,
    embed: Embedder | None = None,
    warnings: Sequence[str] = (),
    failed: Sequence[tuple[str, str]] = (),
    force: bool = False,
    lookup: Lookup | None = None,
    alerts: Sequence[str] = (),
    offline: bool = False,
) -> PrepReport:
    """Write the prep doc, update the company note and the job's ``prep_doc``; report it all.

    ``ref`` (job_id / file name / path) or ``company`` names the target. The date in the file
    name is the interview / OA date (``interview_date``, else the job's ``next_deadline`` when
    the job's status is the prep stage), else today. The summary's sources are verified against
    the intel cache (``lookup``, default ``vault/.landed/intel``; with ``offline`` only the
    recorded pages in ``vault/.landed/intel/offline``, and the doc says so). An existing doc for
    the same job + stage is regenerated in place (renamed when the date changed), keeping the user's
    work (see the module docs) and backing it up first when its generated part was edited.
    The company note gets Landed-managed blocks in 面试情报 / 价值观与 STAR 映射. ``alerts``
    (and a summary company mismatch pushed past with ``force``) open the doc's ``[!summary]``.

    Raises:
        JobNotFoundError: ``ref`` matches no job. VaultError: neither ``ref`` nor ``company``.
        SchemaValidationError: invalid ``stage``; the summary names another company
            (``company_mismatch``, exit 4) unless ``force``.
    """
    vault = settings.paths
    day = today or config_today(settings)
    record, name, role = _resolve_target(vault, ref, company, summary)
    job = record.job if record is not None else None
    the_stage = stage_for(job.status if job else None, stage or None)
    forced = [*_check_company(summary, name, by_job=job is not None, force=force), *alerts]
    when = _interview_day(job, the_stage, interview_date)
    cache = intel_cache_dir(vault.state_dir, offline=offline)
    clean, checks = finalize_summary(
        summary, lookup=lookup or (lambda url: cached_doc(cache, url)), tz=settings.tz
    )
    company_path, company_note = _company_note(vault, name)
    stories = load_stories(vault.star_stories)
    the_mapping = mapping or _star_mapping(vault, company_note, embed, stories)
    # Iron rule 1: a summary's star_hints are never shown; tips come from the stories only.
    star_notes = [STAR_HINTS_IGNORED] if clean.star_hints else []
    clean = clean.model_copy(update={"star_hints": {}})
    path, previous = _locate(vault, job, name, the_stage, when, day)
    old = _read_old(previous) if previous is not None else None
    backup = _backup_if_needed(settings, old, clean.method)
    doc_notes = [_backup_warning(backup[1], _rel(backup[0], vault))] if backup else []
    intel_notes = [*warnings, *checks, *_source_checks(clean)]
    star_notes += the_mapping.notes
    plan = countdown_plan(
        stage=the_stage,
        interview_date=when,
        today=day,
        summary=clean,
        mapping=the_mapping,
        company=name,
    )
    if old is not None:
        plan = _apply_done(plan, old.plan)
    labelled = job is not None and when is not None and when == job.next_deadline
    context = PrepContext(
        company=name,
        role=role,
        job_id=job.job_id if job else "",
        job_note=record.path.stem if record is not None else None,
        stage=the_stage,
        interview_date=when,
        date_label=job.next_deadline_label if job is not None and labelled else None,
        date_detail=_email_wins(_oa_length(_job_detail(record, when), the_stage), clean, the_stage),
        today=day,
    )
    text = render_prep_doc(
        context,
        clean,
        the_mapping,
        plan,
        warnings=intel_notes,
        doc_notes=doc_notes,
        alerts=forced,
        star_notes=star_notes,
        extra_frontmatter=old.metadata if old else None,
        carried=old.carried if old else (),
        notes_tail=old.notes_tail if old else None,
        failed=failed,
        offline=offline,
    )
    renamed_from = None
    if previous is not None and previous != path:
        path.parent.mkdir(parents=True, exist_ok=True)
        previous.replace(path)
        renamed_from = _rel(previous, vault)
    vault_io.atomic_write_text(path, text)
    company_rel, company_changed, problem = _write_company(
        vault, context, clean, the_mapping, path.stem, company_path, offline=offline
    )
    past = past_date_note(context)
    notes = [*doc_notes, *forced, *intel_notes, *star_notes, *([past] if past else [])]
    if problem:
        notes.append(problem)
    link = f"[[04_Interviews/{path.stem}]]"
    if job is not None:
        vault_io.update_job(vault, job.job_id, prep_doc=link)
    return PrepReport(
        vault=str(vault.root),
        path=_rel(path, vault),
        prep_doc=link,
        created=old is None,
        company=name,
        company_note=company_rel,
        company_note_updated=company_changed,
        job_id=job.job_id if job else None,
        job_status=job.status.value if job else None,
        role=role,
        stage=the_stage,
        stage_source=_stage_source(job, stage),
        interview_date=when,
        date_label=context.date_label,
        date_detail=context.date_detail,
        days_left=(when - day).days if when else None,
        today_tasks=today_tasks(plan, context),
        generated=day,
        method=clean.method,
        offline=offline,
        star={
            "framework": the_mapping.framework,
            "framework_label": framework_label(the_mapping.framework),
            "framework_source": the_mapping.framework_source,
            "method": the_mapping.method,
            "method_label": METHOD_LABELS.get(the_mapping.method, the_mapping.method),
            "covered": the_mapping.covered,
            "total": the_mapping.total,
            "stories": the_mapping.stories,
            "line": star_line(the_mapping),
        },
        gaps=[{"value": g.value_name, "suggestion": g.suggestion} for g in the_mapping.gaps],
        plan=plan,
        warnings=notes,
        alerts=forced,
        backup_path=_rel(backup[0], vault) if backup else None,
        renamed_from=renamed_from,
        **_report_numbers(clean),
    )


_STAGE_WORDS: dict[str, re.Pattern[str]] = {
    "OA": re.compile(r"\bOA\b|online\s+assessment|在线测评|笔试", re.IGNORECASE),
    "Screen": re.compile(r"screen|phone\s+interview|电话面试|初筛|电面", re.IGNORECASE),
    "Onsite": re.compile(r"on-?site|final\s+round|现场|终面", re.IGNORECASE),
}


def _minutes(text: str) -> int | None:
    found = _LENGTH.search(text)
    if found is None:
        return None
    if found.group("n"):
        return int(found.group("n"))
    return round(float(found.group("h")) * 60)


def _email_wins(detail: str | None, summary: IntelSummary, stage: str) -> str | None:
    """``detail`` + ``（以招聘邮件为准）`` when a process item of ``stage`` gives another length."""
    email = _minutes(detail) if detail else None
    words = _STAGE_WORDS.get(stage)
    if email is None or words is None:
        return detail
    for item in summary.process:
        theirs = _minutes(item.text) if words.search(item.text) else None
        if theirs is not None and theirs != email:
            return f"{detail}（以招聘邮件为准）"
    return detail


def _oa_length(detail: str | None, stage: str) -> str | None:
    """An OA's length without a time of day reads ``限时 90 分钟``."""
    if detail and stage == "OA" and not _TIME.match(detail):
        return f"限时 {detail}"
    return detail


def _job_detail(record: JobRecord | None, when: date | None) -> str | None:
    """Interview time / length from the job note's timeline (None without one)."""
    if record is None or when is None:
        return None
    try:
        content = vault_io.read_note(record.path).content
    except LandedError:
        return None
    return interview_detail(vault_io.timeline_entries(content), when)


def write_prep(
    settings: Settings,
    *,
    ref: str | None = None,
    company: str | None = None,
    stage: str | None = None,
    interview_date: date | None = None,
    summary: IntelSummary,
    mapping: StarMapping | None = None,
    today: date | None = None,
) -> Path:
    """Write the prep doc (+ company note sections + job ``prep_doc``); return its path.

    See :func:`write_prep_report` (same behaviour, richer return value).
    """
    report = write_prep_report(
        settings,
        ref=ref,
        company=company,
        stage=stage,
        interview_date=interview_date,
        summary=summary,
        mapping=mapping,
        today=today,
    )
    return Path(report.vault) / report.path


def _summary_path(vault: VaultPaths, key: str) -> Path:
    """Where ``prep run`` saves its heuristic summary (never the curated ``_summary.json``)."""
    slug = vault_io.slugify(key, max_len=80)
    return vault.state_dir / "prep" / f"{slug}_heuristic_summary.json"


def _failed_warning(failed: Sequence[IntelDoc]) -> str:
    shown = "、".join(
        f"{host_of(doc.requested_url or doc.url) or 'link'}"
        f"（{single_line(doc.error or '抓取失败')[:40]}）"
        for doc in failed[:3]
    )
    more = "等" if len(failed) > 3 else ""
    return f"{len(failed)} 个页面没有抓取成功：{shown}{more}；链接见「来源」。"


def _recorded_company(
    client: SearchClient, company: str, *, force: bool, curated: str | None = None
) -> list[str]:
    """Refuse recorded search results (``--fixture``) made for another company.

    ``curated`` is the vault-relative path of a Claude-curated doc ``--force`` would replace.
    """
    recorded = getattr(client, "company", None)
    if not isinstance(recorded, str) or not recorded or _same_company(recorded, company):
        return []
    what = f"录制的搜索结果是「{recorded[:80]}」的，与岗位的公司「{company}」不一致。"
    if force:
        return [what + "已按 `--force` 继续生成。"]
    replaces = (
        f"；注意 `--force` 也会替换 Claude 整理的手册 `{curated}`（原手册会先备份）"
        if curated
        else ""
    )
    raise SchemaValidationError(
        what,
        why="用错会把另一家公司的面经写进这个岗位的备战手册。",
        fix="换成这家公司的录制结果（文件里的 `company` 要写这家公司），或去掉 `--fixture` "
        f"联网搜索；确认没问题再加 `--force`{replaces}。",
        code="company_mismatch",
        title="公司对不上",
        details={"fixture_company": recorded[:80], "target_company": company},
    )


def run_prep(
    settings: Settings,
    *,
    ref: str,
    stage: str | None = None,
    interview_date: date | None = None,
    search: SearchClient | None = None,
    fetcher: Fetcher | None = None,
    embed: Embedder | None = None,
    today: date | None = None,
    max_results: int = 5,
    max_fetch: int = 8,
    days: int | None = None,
    min_interval_s: float = 1.0,
    force: bool = False,
    offline: bool = False,
) -> PrepReport:
    """The whole offline-capable ``/prep``: search → fetch → heuristic summary → STAR → write.

    ``search`` defaults to :func:`get_search_client` (Tavily / Exa key required) and
    ``fetcher`` to crawl4ai. The heuristic summary is saved to
    ``vault/.landed/prep/<job_id>_heuristic_summary.json`` (``summary_path``), never over the
    curated ``<job_id>_summary.json``. ``offline`` (recorded ``search`` and ``fetcher``, the
    CLI's ``--fixture``) caches the pages in ``vault/.landed/intel/offline`` and marks the doc
    as built from recorded data; a live run never reads that folder.

    Raises:
        SchemaValidationError: recorded results (``search.company``) are for another company
            (``company_mismatch``, exit 4) and ``force`` is not set; checked first.
        ConfirmationRequired: the existing doc was built from a Claude / manual summary
            (``intel_method: summary``) and ``force`` is not set — nothing was searched.
        MissingCredentialError: no search client and no search key.
        JobNotFoundError: ``ref`` matches no job.
    """
    vault = settings.paths
    day = today or config_today(settings)
    record = vault_io.find_job(vault, ref)
    job = record.job
    the_stage = stage_for(job.status, stage)
    when = _interview_day(job, the_stage, interview_date)
    _, previous = _locate(vault, job, job.company_name, the_stage, when, day)
    client = search or get_search_client(
        settings, job_id=job.job_id, stage=the_stage, interview_date=when
    )
    curated = None
    if previous is not None and (_doc_meta(previous) or {}).get("intel_method") == "summary":
        curated = _rel(previous, vault)
    # Wrong company first (exit 4): no point asking about replacing the doc with the wrong intel.
    forced = _recorded_company(client, job.company_name, force=force, curated=curated)
    if curated is not None and not force:
        raise ConfirmationRequired(
            f"`{curated}` 是用 Claude 整理的情报生成的；离线启发式汇总会替换掉它。",
            why="离线汇总只靠关键词提取，质量不如 /prep 里 Claude 写的汇总。",
            fix=f"想更新情报：在 Claude Code 里运行 `/prep {job.job_id}`。"
            "确定要用离线汇总替换：加 `--force`（原手册会先备份）。",
            code="curated_prep_exists",
            details={"path": curated},
        )
    warnings: list[str] = []
    queries = build_intel_queries(job.company_name, job.role, the_stage)
    errors: list[str] = []
    results = search_all(
        client,
        queries,
        max_results=max_results,
        days=days,
        min_interval_s=min_interval_s,
        errors=errors,
    )
    picked = results[:max_fetch]
    docs = (
        fetch_markdown(
            [r.url for r in picked],
            cache_dir=intel_cache_dir(vault.state_dir, offline=offline),
            fetcher=fetcher,
        )
        if picked
        else []
    )
    summary = summarize_heuristic(
        docs,
        company=job.company_name,
        role=job.role,
        stage=the_stage,
        results=results,
        tz=settings.tz,
    )
    summary_file = _summary_path(vault, job.job_id)
    vault_io.atomic_write_text(
        summary_file, json.dumps(summary.model_dump(mode="json"), ensure_ascii=False, indent=2)
    )
    if not results:
        warnings.append("搜索没有返回结果；手册只包含 STAR 映射和复习计划。")
    failed = [doc for doc in docs if not doc.ok]
    if failed:
        warnings.append(_failed_warning(failed))
    suspicious_hits = [r for r in results if r.suspicious]
    if suspicious_hits:
        warnings.append(
            f"{len(suspicious_hits)} 条搜索结果的标题或摘要疑似提示注入"
            f"（{_hosts(SourceRef(url=r.url) for r in suspicious_hits)}）：对应页面不计入多源印证。"
        )
    report = write_prep_report(
        settings,
        ref=record.job.job_id,
        stage=the_stage,
        interview_date=interview_date,
        summary=summary,
        today=day,
        embed=embed,
        warnings=warnings,
        failed=[(doc.requested_url or doc.url, doc.error or "抓取失败") for doc in failed],
        force=True,
        alerts=forced,
        offline=offline,
    )
    report.summary_path = _rel(summary_file, vault)
    report.stage_source = _stage_source(job, stage)
    report.search = {
        "provider": getattr(client, "name", type(client).__name__),
        "queries": queries,
        "results": len(results),
        "suspicious_results": len(suspicious_hits),
        "errors": errors,
    }
    report.fetch = {
        "requested": len(picked),
        "ok": sum(1 for doc in docs if doc.ok),
        "cached": sum(1 for doc in docs if doc.ok and doc.from_cache),
        "failed": [{"url": doc.requested_url or doc.url, "error": doc.error} for doc in failed],
    }
    return report
