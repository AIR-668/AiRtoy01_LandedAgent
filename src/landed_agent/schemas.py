"""Shared data schemas.

Stage 1 defines the canonical enums; Stage 2 adds the pydantic models for vault notes
(INTERFACES §2 file formats, §3 models). Enum values are the canonical English labels used in
frontmatter, Excel and the terminal.

Models are deliberately tolerant on input (bare company names become wikilinks, ``""`` dates become
``None``, status / tier are matched case-insensitively) and strict on meaning (scores in range,
``job_id`` a lower-case slug). Unknown frontmatter keys written by the user are kept
(``extra="allow"``).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum, StrEnum
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

__all__ = [
    "NOTE_CSSCLASSES",
    "CompanyNote",
    "InterviewPrep",
    "JobNote",
    "JobRecord",
    "JobStatus",
    "StatusHistorySink",
    "Tier",
    "TimelineEntry",
    "clean_company_name",
    "company_link",
    "plain_value",
    "salary_display",
    "single_line",
    "to_wikilink",
    "wikilink_target",
    "windows_safe_name",
]


class JobStatus(StrEnum):
    """Lifecycle status of a job application (see INTERFACES §2.2 for the state machine)."""

    DISCOVERED = "Discovered"
    TAILORED = "Tailored"
    APPLIED = "Applied"
    OA = "OA"
    SCREEN = "Screen"
    ONSITE = "Onsite"
    OFFER = "Offer"
    REJECTED = "Rejected"
    GHOSTED = "Ghosted"


class Tier(StrEnum):
    """Priority tier derived from the match score."""

    A = "A"
    B = "B"
    C = "C"
    SKIP = "Skip"


# ── wikilinks ───────────────────────────────────────────────────────────────────────────────

_WIKILINK = re.compile(r"^\[\[(?P<target>[^\[\]|]*)(?:\|(?P<alias>[^\[\]]*))?\]\]$")


def wikilink_target(value: str) -> str:
    """Return the note name a wikilink points to.

    ``"[[Tailspin Payments|Tailspin]]"`` → ``"Tailspin Payments"``; inside a wikilink, headings
    (``#…``), folders (``03_Companies/``) and a ``.md`` suffix are dropped. Bare names are only
    stripped of whitespace and stray brackets.
    """
    text = str(value).strip()
    match = _WIKILINK.match(text)
    if match is None:
        return text.strip("[]").strip()  # a bare name: "/" and "|" are part of it
    target = match.group("target").split("#", 1)[0]
    target = target.rsplit("/", 1)[-1].strip()
    return target.removesuffix(".md").strip()


def to_wikilink(value: str) -> str:
    """Wrap a bare name in ``[[…]]``; an existing wikilink (alias included) is kept as is."""
    text = str(value).strip()
    match = _WIKILINK.match(text)
    if match and match.group("target").strip():
        return text
    inner = text.strip("[]").strip()
    return f"[[{inner}]]" if inner else ""


# ── untrusted one-line text and company names ───────────────────────────────────────────────

# C0 / C1 control characters, DEL, Unicode line separators and bidi overrides: none of them belong
# in a one-line field, and a newline there could forge Markdown structure in the note body.
_UNSAFE_CHARS = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")
_COMPANY_SEPARATORS = re.compile(r"[\\/|]")
# Backticks and ``%`` too: in a note's H1 they would start inline code (a live Dataview query
# such as `= this.file.name`) or a ``%%`` comment.
_COMPANY_REMOVE = re.compile(r'[:*?"<>#^\[\]`%]')
# Zero-width space, LRM / RLM / ALM, word joiner, BOM: invisible in a file name (ZWNJ / ZWJ stay).
_COMPANY_INVISIBLE = re.compile("[\u061c\u200b\u200e\u200f\u2060\ufeff]")
COMPANY_NAME_MAX_BYTES = 120
"""UTF-8 budget of a company name: ``03_Companies/<name>.md`` stays far below the 255-byte limit."""
# Windows device names: a file called ``CON.md`` or ``nul.ai.md`` cannot be created there (the
# name opens the device), whatever the case and whatever follows the first dot.
_WINDOWS_RESERVED = re.compile(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", re.IGNORECASE)


def single_line(value: str) -> str:
    """Collapse untrusted text into one line.

    Newlines, tabs, control and bidi characters become spaces and runs of whitespace one space, so
    a scraped role such as ``"SWE\n## 时间线"`` can never start a heading in the note body.
    """
    return " ".join(_UNSAFE_CHARS.sub(" ", str(value)).split())


def _trim_utf8(text: str, limit: int) -> str:
    return text.encode("utf-8")[:limit].decode("utf-8", errors="ignore")


def windows_safe_name(name: str) -> str:
    """``name`` with ``_`` after a Windows reserved device name, otherwise unchanged.

    ``CON`` → ``CON_``, ``nul.ai`` → ``nul_.ai``, ``Aux Labs`` / ``Console`` stay as they are.
    Applied on every platform, so a vault made on a Mac still opens and syncs on Windows.
    Idempotent: the result is never reserved itself.
    """
    stem, dot, rest = name.partition(".")
    base = stem.rstrip(" ")  # Windows ignores spaces before the extension too ("CON .md")
    if not _WINDOWS_RESERVED.fullmatch(base):
        return name
    return f"{base}_{stem[len(base) :]}{dot}{rest}"


def clean_company_name(value: str) -> str:
    """The one company name used for both the ``[[wikilink]]`` and ``03_Companies/<name>.md``.

    ``/``, backslash and ``|`` become spaces; characters that are illegal in file names or break a
    wikilink (``:*?"<>#^[]``) and the inline-code / comment marks (backtick, ``%``) are removed;
    ``.`` / ``..`` path segments and leading ``._`` are dropped; a Windows device name gets a
    ``_`` (:func:`windows_safe_name`: ``"CON"`` → ``"CON_"``); the result is capped at
    :data:`COMPANY_NAME_MAX_BYTES`. ``"a/b"`` → ``"a b"``, ``"./Acme/Labs"`` → ``"Acme Labs"``,
    ``"Acme`= this.file.name` %%x"`` → ``"Acme= this.file.name x"``. Returns ``""`` when nothing
    usable is left.
    """
    text = unicodedata.normalize("NFC", single_line(value))
    text = _COMPANY_REMOVE.sub("", _COMPANY_SEPARATORS.sub(" ", text))
    text = _COMPANY_INVISIBLE.sub("", text)
    text = " ".join(word for word in text.split() if word.strip("."))
    text = windows_safe_name(text.lstrip("._ ").rstrip(". "))  # the `_` sits before the cap
    return _trim_utf8(text, COMPANY_NAME_MAX_BYTES).rstrip(". ")


def company_link(value: str) -> str:
    """``[[<clean name>]]`` for a bare name or a wikilink (an alias is kept); ``""`` if unusable.

    Folders and headings inside an existing link are dropped (``[[03_Companies/X#概览]]`` →
    ``[[X]]``), so the link always names the file :func:`clean_company_name` produces.
    """
    text = single_line(value)
    name = clean_company_name(wikilink_target(text))
    if not name:
        return ""
    match = _WIKILINK.match(text)
    alias = (match.group("alias") or "").strip() if match else ""
    return f"[[{name}|{alias}]]" if alias else f"[[{name}]]"


# ── shared coercion helpers (used by the "before" validators) ───────────────────────────────


def _blank_to_none(value: Any) -> Any:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return value


def _number_to_str(value: Any) -> Any:
    """YAML turns unquoted ``12345`` into an int; text fields accept it as text."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return str(value)
    return value


def _to_date(value: Any) -> Any:
    """``""`` → None, datetime → date, ``"2026-12-26 10:00"`` → date; everything else as is."""
    value = _blank_to_none(value)
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        text = value.strip()
        try:
            return (
                datetime.fromisoformat(text).date() if len(text) > 10 else date.fromisoformat(text)
            )
        except ValueError:
            return text  # let pydantic report it
    return value


def _to_str_list(value: Any) -> Any:
    """None → [], ``"a, b"`` → ["a", "b"], numbers → text; leading ``#`` of tags dropped."""
    if value is None:
        return []
    if isinstance(value, str):
        value = [part for part in re.split(r"[,\s]+", value) if part]
    if isinstance(value, list | tuple):
        return [
            single_line(str(_number_to_str(item))).lstrip("#")
            if isinstance(item, str | int | float)
            else item
            for item in value
            if item is not None and str(item).strip()
        ]
    return value


#: Optional keys :meth:`JobNote.to_frontmatter` leaves out when they are ``None``.
_OMIT_WHEN_NONE = frozenset({"cssclasses"})
#: ``cssclasses`` of the job and company notes Landed creates (like the briefing / prep docs).
NOTE_CSSCLASSES: tuple[str, ...] = ("landed-note",)


def _css_list(value: Any) -> Any:
    """``cssclasses``: absent stays ``None``; otherwise a list of strings like ``tags``."""
    return None if value is None else _to_str_list(value)


def _enum_lookup(enum: type[StrEnum], value: Any, default: StrEnum) -> Any:
    value = _blank_to_none(value)
    if value is None:
        return default
    if isinstance(value, str):
        folded = value.strip().casefold()
        for member in enum:
            if member.value.casefold() == folded:
                return member
    return value


def plain_value(value: Any) -> Any:
    """Convert a value into YAML-safe plain data (enums → value, tuples → lists, paths → str)."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {key: plain_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [plain_value(item) for item in value]
    return value


_AMOUNT = r"(?:[$€£¥][ \t]?)?\d[\d,]*(?:\.\d+)?(?:[ \t]?[kKmM])?"
_SALARY_RANGE = re.compile(
    rf"(?P<low>{_AMOUNT})[ \t]*(?:-|–|—|~|～|\bto\b)[ \t]*(?P<high>{_AMOUNT})(?![\w.,])"
)
_AMOUNT_PARTS = re.compile(
    r"(?P<sign>[$€£¥]?)[ \t]?(?P<number>\d[\d,]*(?:\.\d+)?)(?:[ \t]?(?P<unit>[kKmM]))?"
)
#: ``(suffix, size, step, lowest)``: an amount is shown in a unit only when it is a multiple of
#: ``step`` (``$1.25M``, ``$185.5k``); the larger end picks the unit and both ends use it. M only
#: when the low end is at least ``lowest`` (``$50,000 - $1,500,000`` is left as written).
_SALARY_UNITS = (("M", 1_000_000, 10_000, 100_000), ("k", 1_000, 100, 0))


def _scaled(sign: str, value: int, size: int, suffix: str) -> str:
    if value == 0:
        return f"{sign}0"
    return f"{sign}{f'{value / size:,.2f}'.rstrip('0').rstrip('.')}{suffix}"


def _range_display(low: str, high: str) -> str | None:
    """``$180,000`` / ``$235,000`` → ``$180k–$235k``; ``None`` when it cannot be shown cleanly."""
    lo, hi = (_AMOUNT_PARTS.fullmatch(part.strip()) for part in (low, high))
    if lo is None or hi is None:
        return None
    ends = (lo, hi)
    sign = lo["sign"] or hi["sign"]
    if not sign and not (lo["unit"] or hi["unit"]):
        return None  # two bare numbers (a year range, a count): not a salary range
    if lo["unit"] and hi["unit"]:  # written with units already (`$900k–$1.2M`): kept, k lowered
        return "–".join(
            f"{sign}{end['number']}{'k' if end['unit'] in 'kK' else 'M'}" for end in ends
        )
    if lo["unit"] or hi["unit"] or "." in lo["number"] + hi["number"]:
        return None  # `$180k - 235,000`, `$45.50 - $60`: left as written
    return _one_unit(sign, [end["number"] for end in ends])


def _one_unit(sign: str, numbers: list[str]) -> str | None:
    """Whole amounts (``180,000``) in the larger end's unit; ``None`` when one is not clean."""
    values = [int(number.replace(",", "")) for number in numbers]
    for suffix, size, step, lowest in _SALARY_UNITS:
        if max(values) >= size:
            if any(value % step for value in values) or min(values) < lowest:
                return None  # `$180,050 - $200,000`: no one clean unit for both ends
            return "–".join(_scaled(sign, value, size, suffix) for value in values)
    return "–".join(f"{sign}{number}" for number in numbers)  # `$45 - $60` → `$45–$60`


def salary_display(text: str | None) -> str | None:
    """A note's ``salary_range`` as shown, DESIGN_SYSTEM §7.6: ``$185k–$240k``.

    Display only (the stored text is never changed). A range of two amounts uses an en dash
    without spaces and one unit on both ends: ``$180k - $235k`` → ``$180k–$235k``,
    ``$180,000 - $235,000`` → ``$180k–$235k``, ``$1,000,000 - $2,000,000`` → ``$1M–$2M``; the
    currency sign is repeated on the upper end. A range that cannot be shown cleanly that way
    (``$180,050 - $200,000``) and any other text are shown as written.
    """
    if text is None:
        return None

    def dash(match: re.Match[str]) -> str:
        return _range_display(match["low"], match["high"]) or match[0]

    return _SALARY_RANGE.sub(dash, text.strip())


# ── job note (INTERFACES §2.1) ──────────────────────────────────────────────────────────────

_JOB_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_JOB_TEXT_FIELDS = (
    "location",
    "salary_range",
    "source",
    "apply_url",
    "next_deadline_label",
    "resume_pdf",
    "prep_doc",
    "gmail_thread_id",
    "receipt",
)
_JOB_DATE_FIELDS = ("discovered_date", "applied_date", "last_email_date", "next_deadline")
_JOB_SCORE_FIELDS = ("match_score", "score_skill", "score_visa", "score_salary")


class JobNote(BaseModel):
    """Frontmatter of a job note ``02_Jobs/<YYYY-MM-DD>_<Company>_<Role>.md``.

    Field order is the contract key order of INTERFACES §2.1 (used by :meth:`to_frontmatter`).
    """

    model_config = ConfigDict(extra="allow", validate_assignment=True)

    type: Literal["job"] = "job"
    job_id: str
    company: str
    role: str
    location: str | None = None
    salary_range: str | None = None
    source: str | None = None
    apply_url: str | None = None
    match_score: int | None = Field(default=None, ge=0, le=100)
    score_skill: int | None = Field(default=None, ge=1, le=5)
    score_visa: int | None = Field(default=None, ge=1, le=5)
    score_salary: int | None = Field(default=None, ge=1, le=5)
    tier: Tier = Tier.C
    status: JobStatus = JobStatus.DISCOVERED
    discovered_date: date | None = None
    applied_date: date | None = None
    last_email_date: date | None = None
    next_deadline: date | None = None
    next_deadline_label: str | None = None
    resume_pdf: str | None = None
    prep_doc: str | None = None
    gmail_thread_id: str | None = None
    receipt: str | None = None
    tags: list[str] = Field(default_factory=list)
    #: Obsidian CSS classes (``[landed-note]`` on notes Landed creates); optional, left out of
    #: :meth:`to_frontmatter` when absent so older notes keep their keys.
    cssclasses: list[str] | None = None

    @field_validator("type", mode="before")
    @classmethod
    def _default_type(cls, value: Any) -> Any:
        return "job" if _blank_to_none(value) is None else value

    @field_validator("job_id", mode="before")
    @classmethod
    def _check_job_id(cls, value: Any) -> Any:
        value = _number_to_str(value)
        if isinstance(value, str):
            value = value.strip()
            if not _JOB_ID.match(value):
                msg = "job_id 只能由小写字母、数字和 - 组成"
                raise ValueError(msg)
        return value

    @field_validator("company", mode="before")
    @classmethod
    def _wrap_company(cls, value: Any) -> Any:
        value = _number_to_str(value)
        if isinstance(value, str):
            link = company_link(value)
            if not link:
                msg = "公司名不能为空（或只剩下不能用在文件名里的字符）"
                raise ValueError(msg)
            return link
        return value

    @field_validator("role", mode="before")
    @classmethod
    def _check_role(cls, value: Any) -> Any:
        value = _number_to_str(value)
        if isinstance(value, str):
            value = single_line(value)
            if not value:
                msg = "岗位名不能为空"
                raise ValueError(msg)
        return value

    @field_validator(*_JOB_TEXT_FIELDS, mode="before")
    @classmethod
    def _text(cls, value: Any) -> Any:
        value = _number_to_str(value)
        return single_line(value) if isinstance(value, str) else value

    @field_validator(*_JOB_SCORE_FIELDS, mode="before")
    @classmethod
    def _score(cls, value: Any) -> Any:
        return _blank_to_none(value)

    @field_validator(*_JOB_DATE_FIELDS, mode="before")
    @classmethod
    def _date(cls, value: Any) -> Any:
        return _to_date(value)

    @field_validator("tier", mode="before")
    @classmethod
    def _tier(cls, value: Any) -> Any:
        return _enum_lookup(Tier, value, Tier.C)

    @field_validator("status", mode="before")
    @classmethod
    def _status(cls, value: Any) -> Any:
        return _enum_lookup(JobStatus, value, JobStatus.DISCOVERED)

    @field_validator("tags", mode="before")
    @classmethod
    def _tags(cls, value: Any) -> Any:
        return _to_str_list(value)

    @field_validator("cssclasses", mode="before")
    @classmethod
    def _cssclasses(cls, value: Any) -> Any:
        return _css_list(value)

    @property
    def company_name(self) -> str:
        """The company note name: ``"[[Tailspin Payments|Tailspin]]"`` → ``"Tailspin Payments"``."""
        return wikilink_target(self.company)

    def to_frontmatter(self) -> dict[str, Any]:
        """Frontmatter mapping: contract keys in §2.1 order, then extra keys in their order.

        Enums become their string value; dates stay :class:`datetime.date` (written unquoted, so
        Dataview reads them as dates).
        """
        data: dict[str, Any] = {
            name: plain_value(getattr(self, name))
            for name in type(self).model_fields
            if not (name in _OMIT_WHEN_NONE and getattr(self, name) is None)
        }
        for key, value in (self.__pydantic_extra__ or {}).items():
            data[key] = plain_value(value)
        return data


_TIMELINE_LINE = re.compile(
    r"^\s*[-*+]\s+\*\*(?P<day>\d{4}-\d{2}-\d{2})\*\*\s*[：:]?\s*(?P<text>.*?)\s*$"
)


class TimelineEntry(BaseModel):
    """One line of the ``## 邮件与状态时间线`` section: ``- **YYYY-MM-DD**：<text>``."""

    model_config = ConfigDict(frozen=True)

    day: date
    text: str

    @field_validator("text", mode="before")
    @classmethod
    def _one_line(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = single_line(value)
            if not value:
                msg = "时间线内容不能为空"
                raise ValueError(msg)
        return value

    def render(self) -> str:
        """The Markdown line, e.g. ``- **2026-12-20**：收到 OA 邀请``."""
        return f"- **{self.day.isoformat()}**：{self.text}"

    @classmethod
    def parse(cls, line: str) -> TimelineEntry | None:
        """Parse a timeline line (half-width ``:`` or no colon also accepted); None if not one."""
        match = _TIMELINE_LINE.match(line)
        if match is None or not match.group("text"):
            return None
        try:
            day = date.fromisoformat(match.group("day"))
        except ValueError:
            return None
        return cls(day=day, text=match.group("text"))


# ── company note (INTERFACES §2.7) ──────────────────────────────────────────────────────────


class CompanyNote(BaseModel):
    """Frontmatter of a company note ``03_Companies/<Company>.md``."""

    model_config = ConfigDict(extra="allow", validate_assignment=True)

    type: Literal["company"] = "company"
    name: str
    domains: list[str] = Field(default_factory=list)
    careers_url: str | None = None
    ats: str | None = None
    values_framework: str = "generic"
    tags: list[str] = Field(default_factory=list)
    cssclasses: list[str] | None = None

    @field_validator("type", mode="before")
    @classmethod
    def _default_type(cls, value: Any) -> Any:
        return "company" if _blank_to_none(value) is None else value

    @field_validator("name", mode="before")
    @classmethod
    def _check_name(cls, value: Any) -> Any:
        value = _number_to_str(value)
        if isinstance(value, str):
            value = clean_company_name(wikilink_target(single_line(value)))
            if not value:
                msg = "公司名不能为空"
                raise ValueError(msg)
        return value

    @field_validator("careers_url", "ats", mode="before")
    @classmethod
    def _text(cls, value: Any) -> Any:
        return single_line(value) if isinstance(value, str) else value

    @field_validator("domains", mode="before")
    @classmethod
    def _domains(cls, value: Any) -> Any:
        items = _to_str_list(value)
        if isinstance(items, list):
            return [item.lower() if isinstance(item, str) else item for item in items]
        return items

    @field_validator("tags", mode="before")
    @classmethod
    def _tags(cls, value: Any) -> Any:
        return _to_str_list(value)

    @field_validator("cssclasses", mode="before")
    @classmethod
    def _cssclasses(cls, value: Any) -> Any:
        return _css_list(value)

    @field_validator("values_framework", mode="before")
    @classmethod
    def _framework(cls, value: Any) -> Any:
        if _blank_to_none(value) is None:
            return "generic"
        return single_line(value) if isinstance(value, str) else value


# ── interview prep (INTERFACES §2.8) ────────────────────────────────────────────────────────


class InterviewPrep(BaseModel):
    """Frontmatter of ``04_Interviews/<YYYY-MM-DD>_<Company>_<Stage>_Prep.md``.

    ``sources`` is the number of sources or, as in the example vault, the list of source URLs.
    """

    model_config = ConfigDict(extra="allow")

    type: Literal["interview_prep"] = "interview_prep"
    company: str
    job_id: str
    stage: str
    interview_date: date | None = None
    generated: date
    sources: int | list[str] = 0

    @field_validator("company", mode="before")
    @classmethod
    def _wrap_company(cls, value: Any) -> Any:
        return company_link(value) if isinstance(value, str) else value

    @field_validator("interview_date", "generated", mode="before")
    @classmethod
    def _date(cls, value: Any) -> Any:
        return _to_date(value)


# ── records and sinks ───────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class JobRecord:
    """A job note on disk: its path and its validated frontmatter."""

    path: Path
    job: JobNote


class StatusHistorySink(Protocol):
    """Receives every status change written by ``vault_io.set_status`` (``DedupStore`` is one)."""

    def record_status(
        self,
        job_id: str,
        from_status: str,
        to_status: str,
        *,
        note: str = "",
        source: str = "manual",
        at: datetime | None = None,
    ) -> None:
        """Append one status change."""
        ...
