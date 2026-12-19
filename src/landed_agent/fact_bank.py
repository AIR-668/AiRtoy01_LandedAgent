"""Fact Bank: parse ``Master_Resume.md`` into verifiable facts (INTERFACES §2.3, §4).

The Fact Bank is the only source of truth for résumé tailoring (iron rule 1: zero fabrication).
Every entry and every fact carries a stable ID; :mod:`landed_agent.fact_audit` checks a tailored
résumé against it. Besides parsing, this module owns the *normalisers* both sides share:

* :func:`extract_numbers` — ``"38%"``/``"38 %"``/``"38 percent"`` → ``"38%"``;
  ``"420 ms"``/``"420ms"`` → ``"420ms"``; ``"$2.1B"``/``"$2.1 billion"`` → ``"$2.1B"``;
  ``"18,000"``/``"18000"``/``"18k"`` → ``"18000"``; ``"3x"``/``"3×"`` → ``"3x"``; number words
  (``"six years"`` → ``"6yr"``). Four-digit years are dates, not numbers.
* :func:`extract_dates` — ``"2025"``, ``"2023-03"``; ``"Mar 2023"``/``"March 2023"`` →
  ``"2023-03"``.
* :func:`extract_proper_nouns` — CamelCase (PostgreSQL), ALLCAPS (AWS, TPS, CI), tech tokens
  (C++, Node.js, .NET), identifiers (p99, EC2), capitalised words not at sentence start and
  multi-word names (Black Friday, Lakeside Institute of Technology).

Text hygiene (shared with :mod:`landed_agent.resume_models`): every string is NFKC-normalised
(fullwidth / mathematical digits, superscripts and ``½`` become plain ASCII, so the audited text
is the rendered text) and rejected when it contains invisible format characters (zero-width
space, soft hyphen, bidi overrides such as U+202E), private-use characters or a token mixing
Latin with Cyrillic / Greek letters (homoglyphs such as ``Gооgle``) — see :func:`normalize_text`.

Markdown rules of the parser: a leading BOM is ignored; lines inside fenced code blocks are not
facts; an indented or directly following line without its own list marker continues the fact
above it; ``%%`` opens / closes an Obsidian comment only when it is not glued to a letter or
digit (``10%%`` stays text), and HTML ``<!-- … -->`` comments are removed.

The CLI (``landed resume facts``) is wired by the PM on top of this Python API.
"""

from __future__ import annotations

import hashlib
import itertools
import os
import re
import tempfile
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from landed_agent.errors import SchemaValidationError, VaultError

__all__ = [
    "ENTRY_SECTIONS",
    "GENERIC_WORDS",
    "SECTIONS",
    "CleanStr",
    "Contact",
    "Entry",
    "Fact",
    "FactBank",
    "FactKind",
    "Link",
    "extract_dates",
    "extract_numbers",
    "extract_proper_nouns",
    "load_master_resume",
    "normalize_text",
    "parse_master_resume",
    "save_fact_bank",
    "split_skill_fact",
]

SECTIONS: tuple[str, ...] = (
    "Summary",
    "Experience",
    "Projects",
    "Education",
    "Skills",
    "Certifications",
    "Awards",
)
ENTRY_SECTIONS: frozenset[str] = frozenset({"Experience", "Projects", "Education"})

FactKind = Literal["summary", "bullet", "skill", "certification", "award"]
_LIST_KINDS: dict[str, FactKind] = {
    "Summary": "summary",
    "Skills": "skill",
    "Certifications": "certification",
    "Awards": "award",
}

# Generic capitalised words that are never treated as proper nouns: résumé verbs that start a
# bullet (or appear capitalised in an honest rewording), function words and generic acronyms.
# Keep this list small and generic — it must never contain a technology, employer or place.
_GENERIC_TEXT = """
    led leading built build builds building designed design designs designing
    reduced reduce reduces improved improve improves cut cuts owned own owns owning drove drive
    drives driving partnered delivered deliver delivers scaled scale scales
    scaling migrated migrate introduced introduce created create creates implemented implement
    implements mentored mentor mentors mentoring developed develop develops developing wrote
    write writes rewrote ran run runs running grew grow shipped ship ships launched launch
    established automated automate optimized optimised optimize optimise rebuilt rebuild
    redesigned redesign architected spearheaded eliminated increased decreased
    accelerated streamlined consolidated standardized standardised modernized modernised
    refactored replaced added took made set brought helped help helps worked work works
    collaborated collaborate coordinated coordinate managed manage manages managing oversaw
    supported support supports maintained maintain maintains maintaining operated operate
    monitored analyzed analysed published presented taught trained hired onboarded authored
    contributed enabled unified simplified hardened secured integrated deployed tuned shrank
    saved prevented resolved fixed debugged diagnosed investigated identified found caught
    achieved earned won received graduated completed served proposed defined define defines
    documented championed facilitated organized organised prioritized planned expanded
    extended absorbed protected processed used use uses using began kept held sent met put
    a an the and or but for with without across over under from to in on of by as at via into
    through while after before during within including plus also then this that these those
    each every all both our my its their i we it end cross since until when where which upon
    among around about alongside between against per toward towards throughout along
    currently later again now other more most many some such any no not only than so if
    api apis sdk sdks ui ux cli pr prs rfc rfcs kpi kpis sla slas slo slos qa
    sped spun hit split spent sold fed rode drew chose gave got went saw shown showed stood
    struck swept threw understood knew paid rose lost overhauled moved
    cutting reducing improving increasing decreasing eliminating lowering raising boosting
    saving shrinking enabling
    """
GENERIC_WORDS: frozenset[str] = frozenset(_GENERIC_TEXT.split())

# Résumé style adjectives and filler: never a fact on their own. Only the audit's "word not in
# the cited facts" *warnings* skip them; they are not generic for proper nouns or numbers.
_STYLE_TEXT = """
    pragmatic hands-on hands results-driven results driven seasoned experienced versatile
    passionate detail-oriented detail oriented motivated self-motivated dedicated proven
    accomplished collaborative curious reliable analytical strategic innovative dynamic
    energetic focused focus strong solid deep broad skilled proficient comfortable
    end-to-end end-to end background engineer engineers based years year
    ahead than very well highly key core main new several various multiple
    """
_STYLE_WORDS: frozenset[str] = frozenset(_STYLE_TEXT.split())

# ── text hygiene ────────────────────────────────────────────────────────────────────────────

_ALLOWED_CONTROLS = frozenset("\t\n\r")
_FORBIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp"})
_CONFUSABLE_SCRIPTS = ("CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE", "COPTIC")
_MICRO = frozenset("\u00b5\u03bc")  # µ / μ in "μs" is a unit, not a homoglyph
_TOKEN_RE = re.compile(r"[^\W_]+")


def _script(ch: str) -> str:
    name = unicodedata.name(ch, "")
    if name.startswith("LATIN"):
        return "LATIN"
    return next((s for s in _CONFUSABLE_SCRIPTS if name.startswith(s)), "")


def _text_problem(text: str) -> str | None:
    """Why ``text`` (already NFKC-normalised) cannot be audited reliably, or ``None``."""
    for ch in text:
        if ch in _ALLOWED_CONTROLS:
            continue
        category = unicodedata.category(ch)
        if category in _FORBIDDEN_CATEGORIES or 0xFE00 <= ord(ch) <= 0xFE0F:
            name = unicodedata.name(ch, "UNNAMED")
            return (
                f"含有不可见或控制字符 U+{ord(ch):04X}（{name}）：它会让屏幕显示和核查的文字"
                "不一致，请删掉后重试"
            )
    for m in _TOKEN_RE.finditer(text):
        scripts = {_script(c) for c in m.group() if c.isalpha() and c not in _MICRO} - {""}
        if "LATIN" in scripts and len(scripts) > 1:
            return (
                f"「{m.group()}」混用了拉丁字母和 {'/'.join(sorted(scripts - {'LATIN'}))} 字母"
                "（形近字），请全部改用拉丁字母重新输入"
            )
    return None


def _sanitise(text: str) -> str:
    """Drop forbidden characters and confusable letters (only used after reporting an error)."""
    return "".join(
        ch
        for ch in text
        if ch in _ALLOWED_CONTROLS
        or not (
            unicodedata.category(ch) in _FORBIDDEN_CATEGORIES
            or 0xFE00 <= ord(ch) <= 0xFE0F
            or (_script(ch) not in ("", "LATIN") and ch not in _MICRO)
        )
    )


def _nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text).replace("\u2044", "/")


def normalize_text(value: str) -> str:
    """NFKC-normalise ``value`` and reject text whose rendering could differ from its audit.

    ``"４５%"`` / ``"𝟒𝟓%"`` → ``"45%"``, ``"10⁴"`` → ``"104"``, ``"½"`` → ``"1/2"``. Raises
    :class:`ValueError` for zero-width / bidi / soft-hyphen and other format characters, control
    and private-use characters, and tokens that mix Latin with Cyrillic or Greek letters.
    """
    text = _nfkc(value)
    problem = _text_problem(text)
    if problem is not None:
        raise ValueError(problem)
    return text


CleanStr = Annotated[str, AfterValidator(normalize_text)]
"""A ``str`` that passed :func:`normalize_text` (used by every résumé model field)."""

# ── models ──────────────────────────────────────────────────────────────────────────────────


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Link(_Model):
    """A labelled link from the frontmatter (LinkedIn, GitHub, portfolio …)."""

    label: CleanStr
    url: CleanStr


class Contact(_Model):
    """Contact block from the Master_Resume frontmatter."""

    name: CleanStr
    headline: CleanStr | None = None
    email: CleanStr | None = None
    phone: CleanStr | None = None
    location: CleanStr | None = None
    links: list[Link] = Field(default_factory=list)
    work_authorization: CleanStr | None = None


class Entry(_Model):
    """One ``### [id] Title | Org`` block (a job, project or degree)."""

    id: str
    section: str
    title: CleanStr
    org: CleanStr
    location: CleanStr | None = None
    start: str | None = None
    end: str | None = None
    tags: list[CleanStr] = Field(default_factory=list)
    bullet_ids: list[str] = Field(default_factory=list)


class Fact(_Model):
    """One verifiable statement (``- [id] text``) and the tokens the audit compares."""

    id: str
    section: str
    entry_id: str | None = None
    kind: FactKind
    text: CleanStr
    numbers: list[str] = Field(default_factory=list)
    dates: list[str] = Field(default_factory=list)
    proper_nouns: list[str] = Field(default_factory=list)


class FactBank(_Model):
    """The parsed Master Résumé: contact, entries and facts keyed by ID."""

    source_path: str | None = None
    source_sha256: str
    contact: Contact
    entries: dict[str, Entry] = Field(default_factory=dict)
    facts: dict[str, Fact] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


# ── numbers and dates ───────────────────────────────────────────────────────────────────────

_UNIT_ALIASES: dict[str, str] = {
    "%": "%",
    "percent": "%",
    "per cent": "%",
    "pct": "%",
    "ms": "ms",
    "msec": "ms",
    "msecs": "ms",
    "millisecond": "ms",
    "milliseconds": "ms",
    "µs": "us",
    "μs": "us",
    "microsecond": "us",
    "microseconds": "us",
    "s": "s",
    "sec": "s",
    "secs": "s",
    "second": "s",
    "seconds": "s",
    "min": "min",
    "mins": "min",
    "minute": "min",
    "minutes": "min",
    "h": "h",
    "hr": "h",
    "hrs": "h",
    "hour": "h",
    "hours": "h",
    "day": "d",
    "days": "d",
    "wk": "wk",
    "wks": "wk",
    "week": "wk",
    "weeks": "wk",
    "mo": "mo",
    "mos": "mo",
    "month": "mo",
    "months": "mo",
    "yr": "yr",
    "yrs": "yr",
    "year": "yr",
    "years": "yr",
    "x": "x",
    "×": "x",
    "fold": "x",
    "kb": "kb",
    "mb": "mb",
    "gb": "gb",
    "tb": "tb",
    "pb": "pb",
}
_UNIT_RE = "|".join(
    re.escape(u).replace(r"\ ", r"\s?") for u in sorted(_UNIT_ALIASES, key=len, reverse=True)
)
_MULTIPLIERS: dict[str, int] = {
    "k": 10**3,
    "thousand": 10**3,
    "m": 10**6,
    "mn": 10**6,
    "million": 10**6,
    "b": 10**9,
    "bn": 10**9,
    "billion": 10**9,
    "trillion": 10**12,
}

_NUM_RE = re.compile(
    r"(?<![\w.,])(?<![^\W\d_]-)"  # not glued to a word/decimal, not an id such as H-1B
    r"(?P<cur>[$€£¥])?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?P<plus>\+)?"
    r"(?:(?P<mult>[kKMbB]n?|m)(?![^\W\d_])|\s?(?P<multw>(?i:thousand|million|billion|trillion)))?"
    rf"(?:\s?-?\s?(?P<unit>(?i:{_UNIT_RE})))?"
    r"\+?"
    r"(?![^\W_])"
)

_ONES_TEXT = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
)
_TENS_TEXT = "twenty thirty forty fifty sixty seventy eighty ninety"
_ONES: dict[str, int] = {w: i for i, w in enumerate(_ONES_TEXT.split())}
_TENS: dict[str, int] = {w: (i + 2) * 10 for i, w in enumerate(_TENS_TEXT.split())}
_ONES_RE = "|".join(sorted(_ONES, key=len, reverse=True))
_DIGIT_WORDS_RE = "|".join(sorted((w for w in _ONES if 0 < _ONES[w] < 10), key=len, reverse=True))
_WORDNUM_RE = re.compile(
    r"(?<![^\W\d_])(?i:"
    rf"(?P<tens>{'|'.join(_TENS)})(?:[-\s](?P<tones>{_DIGIT_WORDS_RE}))?"
    rf"|(?P<ones>{_ONES_RE})"
    r"|(?P<dozen>(?:a\s+)?dozen))"
    r"(?:\s+(?P<hundred>(?i:hundred)))?"
    r"(?:\s+(?P<multw>(?i:thousand|million|billion)))?"
    rf"(?:\s?-?\s?(?P<unit>(?i:{_UNIT_RE})))?"
    r"(?![^\W\d_])"
)
_SPECIAL_WORDS: dict[str, tuple[int, str]] = {
    "doubled": (2, "x"),
    "twice": (2, "x"),
    "tripled": (3, "x"),
    "quadrupled": (4, "x"),
    "halved": (50, "%"),
}
_SPECIAL_RE = re.compile(rf"(?<![^\W\d_])(?i:{'|'.join(_SPECIAL_WORDS)})(?![^\W\d_])")
_MAGNITUDES: dict[str, int] = {
    "dozen": 12,
    "hundred": 100,
    "thousand": 10**3,
    "million": 10**6,
    "billion": 10**9,
    "trillion": 10**12,
}
_MAG_RE = "|".join(_MAGNITUDES)
_ORDINALS: dict[str, int] = {
    w: i
    for i, w in enumerate(
        [
            "first",
            "second",
            "third",
            "fourth",
            "fifth",
            "sixth",
            "seventh",
            "eighth",
            "ninth",
            "tenth",
        ],
        start=1,
    )
}
_ORD_RE = rf"(?:{'|'.join(_ORDINALS)}|\d+(?:st|nd|rd|th))"
# Vague or spelled-out quantities that still claim a number (each needs a source):
# "a hundred" / "a million" → exact; "thousands of" / "several hundred" → vague (unit "~");
# "in half" → 50%; "an order of magnitude" → 10x; "ranked first" / "1st place" / "#1" → rank.
_PHRASE_NUM_RE = re.compile(
    r"(?<![^\W\d_])(?i:"
    rf"(?P<vague>(?:tens\s+of\s+|hundreds\s+of\s+)?(?:{_MAG_RE})s)"
    rf"|(?P<few>(?:a\s+few|several|many)\s+(?:{_MAG_RE}))"
    rf"|(?:an?|one)\s+(?P<article>{_MAG_RE})"
    r"|(?P<half>(?:in|by)\s+(?:a\s+)?half|half\s+(?:of\s+)?the)"
    r"|(?P<magnitude>(?:an?\s+)?orders?\s+of\s+magnitude)"
    rf"|(?:ranked|placed|finished|came|rated)\s+(?:in\s+)?(?:the\s+)?(?:top\s+)?(?P<rank>{_ORD_RE})"
    rf"|(?P<place>{_ORD_RE})\s+(?:place|prize|position|rank)"
    r")(?![^\W\d_])"
    r"|(?<![\w#])#(?P<hash>\d+)(?![\w.,]\d|[^\W\d_])"
)

_MONTHS: dict[str, int] = {}
for _i, _names in enumerate(
    (
        "Jan January",
        "Feb February",
        "Mar March",
        "Apr April",
        "May",
        "Jun June",
        "Jul July",
        "Aug August",
        "Sep Sept September",
        "Oct October",
        "Nov November",
        "Dec December",
    ),
    start=1,
):
    for _n in _names.split():
        _MONTHS[_n] = _i
_YEAR = r"(?:19[5-9]\d|20\d\d)"
_ISO_DATE_RE = re.compile(
    rf"(?<![\w./-])(?P<y>{_YEAR})[-/.](?P<m>0[1-9]|1[0-2])(?:[-/.](?P<d>0[1-9]|[12]\d|3[01]))?"
    r"(?![\w]|[-/.]\d)"
)
_MONTH_YEAR_RE = re.compile(
    rf"(?<![\w])(?P<mon>{'|'.join(sorted(_MONTHS, key=len, reverse=True))})\.?,?\s+(?P<y>{_YEAR})"
    r"(?![\w])"
)
_NUMERIC_MONTH_YEAR_RE = re.compile(
    rf"(?<![\w./-])(?P<m>0?[1-9]|1[0-2])/(?P<y>{_YEAR})(?![\w]|/\d)"
)
_RANGE_GAP_RE = re.compile(r"\s*(?:to|–|—|-|→|->|and|or|/)\s*", re.IGNORECASE)
_PROPAGATED_UNITS = frozenset(
    {"%", "ms", "us", "s", "min", "h", "d", "wk", "mo", "yr", "x", "kb", "mb", "gb", "tb", "pb"}
)


@dataclass(frozen=True)
class _Num:
    value: Decimal
    unit: str  # "" (a count), "%", "ms" …, "~" (vague: "thousands of"), "rank" ("ranked first")
    currency: str
    start: int
    end: int
    after: tuple[str, ...] = ()  # counted noun(s) right after the number ("45 *engineers*")
    before: tuple[str, ...] = ()  # content words right before it ("team of 45")

    @property
    def canonical(self) -> str:
        if self.unit == "~":
            return f"~{_fmt_decimal(self.value)}"
        if self.unit == "rank":
            return f"#{_fmt_decimal(self.value)}"
        return f"{self.currency}{_fmt_decimal(self.value)}{self.unit}"

    @property
    def context(self) -> tuple[str, ...]:
        """What the number counts: the words after it, else the words before it."""
        return self.after or self.before


@dataclass
class _Scan:
    numbers: list[_Num] = field(default_factory=list)
    dates: list[str] = field(default_factory=list)
    spans: list[tuple[int, int]] = field(default_factory=list)  # every number / date span
    pairs: list[tuple[_Num, _Num]] = field(default_factory=list)  # ranges: "4,200 to 18,000"


def _plain(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _fmt_decimal(value: Decimal) -> str:
    for scale, suffix in ((10**12, "T"), (10**9, "B"), (10**6, "M")):
        if value >= scale:
            q = value / scale
            if q == q.quantize(Decimal("0.001")):
                return _plain(q) + suffix
    return _plain(value)


def _canon_unit(raw: str | None) -> str:
    if not raw:
        return ""
    key = re.sub(r"\s+", " ", raw.strip().lstrip("-").strip().lower())
    return _UNIT_ALIASES.get(key, "")


def _overlaps(start: int, end: int, spans: Iterable[tuple[int, int]]) -> bool:
    return any(start < e and s < end for s, e in spans)


def _mask(text: str, spans: Iterable[tuple[int, int]]) -> str:
    chars = list(text)
    for s, e in spans:
        for i in range(s, e):
            chars[i] = " "
    return "".join(chars)


def _scan_dates(text: str) -> list[tuple[int, int, str]]:
    """ISO dates, "Mar 2023" and "03/2023" (bare years are found by the number scanner)."""
    dated: list[tuple[int, int, str]] = []
    for m in _ISO_DATE_RE.finditer(text):
        day = f"-{m['d']}" if m["d"] else ""
        dated.append((m.start(), m.end(), f"{m['y']}-{m['m']}{day}"))
    for regex in (_MONTH_YEAR_RE, _NUMERIC_MONTH_YEAR_RE):
        for m in regex.finditer(text):
            if not _overlaps(m.start(), m.end(), [(s, e) for s, e, _ in dated]):
                month = _MONTHS[m["mon"]] if "mon" in m.groupdict() else int(m["m"])
                dated.append((m.start(), m.end(), f"{m['y']}-{month:02d}"))
    return dated


def _scan_digits(masked: str, dated: list[tuple[int, int, str]]) -> list[_Num]:
    """Digit numbers; bare four-digit years are appended to ``dated`` instead."""
    found: list[_Num] = []
    for m in _NUM_RE.finditer(masked):
        cur = m["cur"] or ""
        mult_key = (m["mult"] or m["multw"] or "").lower()
        unit = _canon_unit(m["unit"])
        if m["mult"] == "m" and not cur:  # "5m" without a currency means minutes
            mult_key, unit = "", unit or "min"
        if (
            not (cur or mult_key or unit or m["plus"])
            and re.fullmatch(_YEAR, m["num"])
            and not m.group().endswith("+")
        ):
            dated.append((m.start(), m.end(), m["num"]))
            continue
        value = Decimal(m["num"].replace(",", "")) * _MULTIPLIERS.get(mult_key, 1)
        found.append(_Num(value, unit, cur, m.start(), m.end()))
    return found


def _word_value(m: re.Match[str]) -> int | None:
    if m["tens"]:
        value = _TENS[m["tens"].lower()] + (_ONES[m["tones"].lower()] if m["tones"] else 0)
    elif m["dozen"]:
        value = 12
    else:
        value = _ONES[m["ones"].lower()]
        if value == 1 and not (m["unit"] or m["hundred"] or m["multw"]):
            return None  # "one of the…" is not a quantity
    return value * 100 if m["hundred"] else value


def _ordinal(raw: str) -> int:
    word = raw.lower()
    return _ORDINALS[word] if word in _ORDINALS else int(re.sub(r"\D", "", word))


def _scan_phrases(text: str) -> list[_Num]:
    """Vague and spelled-out quantities (see :data:`_PHRASE_NUM_RE`)."""
    found: list[_Num] = []
    for m in _PHRASE_NUM_RE.finditer(text):
        value: int
        unit = ""
        if m["vague"] or m["few"]:
            words = re.split(r"\s+", (m["vague"] or m["few"]).lower())
            scale = {"tens": 10, "hundreds": 100}.get(words[0], 1) if len(words) > 2 else 1
            value, unit = _MAGNITUDES[words[-1].rstrip("s")] * scale, "~"
        elif m["article"]:
            value = _MAGNITUDES[m["article"].lower()]
        elif m["half"]:
            value, unit = 50, "%"
        elif m["magnitude"]:
            value, unit = 10, "x"
        else:
            value, unit = _ordinal(m["rank"] or m["place"] or m["hash"]), "rank"
        found.append(_Num(Decimal(value), unit, "", m.start(), m.end()))
    return found


def _scan_words(masked: str, taken: list[tuple[int, int]]) -> list[_Num]:
    """Number words ("six years", "twenty-five", "a dozen") and "doubled" / "halved"."""
    found: list[_Num] = []
    for m in _WORDNUM_RE.finditer(masked):
        value = _word_value(m)
        if value is not None and not _overlaps(m.start(), m.end(), taken):
            number = Decimal(value) * _MULTIPLIERS.get((m["multw"] or "").lower(), 1)
            found.append(_Num(number, _canon_unit(m["unit"]), "", m.start(), m.end()))
    for m in _SPECIAL_RE.finditer(masked):
        if not _overlaps(m.start(), m.end(), taken):
            val, unit = _SPECIAL_WORDS[m.group().lower()]
            found.append(_Num(Decimal(val), unit, "", m.start(), m.end()))
    return found


def _propagate_units(text: str, found: list[_Num]) -> None:
    """ "28 to 9 minutes" → 28 inherits "min"; "10–20%" → 10 inherits "%" (in place)."""
    for i in range(len(found) - 2, -1, -1):
        a, b = found[i], found[i + 1]
        if (
            not a.unit
            and b.unit in _PROPAGATED_UNITS
            and a.currency == b.currency
            and _RANGE_GAP_RE.fullmatch(text[a.end : b.start])
        ):
            found[i] = _Num(a.value, b.unit, a.currency, a.start, a.end)


# Words that end a counted-noun window although they are not generic ("18,000 TPS *ahead* of").
_WINDOW_STOPS = frozenset({"ahead", "behind", "than", "versus", "vs", "per", "each", "apiece"})
_CLAUSE_END_RE = re.compile(r"[;:!?()\[\]→]|[.,](?=\s|$)|\s[–—-]\s")
_WINDOW = 3


def _lemma(word: str) -> str:
    """Lower-case, drop a possessive and a plural ("engineers" → "engineer"; ≥ 5 letters only)."""
    w = _norm_word(word)
    if len(w) >= 5:
        if w.endswith("ies"):
            return w[:-3] + "y"
        if w.endswith(("sses", "xes", "ches", "shes", "zes")):
            return w[:-2]
        if w.endswith("s") and not w.endswith(("ss", "us", "is")):
            return w[:-1]
    return w


def _window(text: str, spans: list[tuple[int, int]], *, reverse: bool) -> tuple[str, ...]:
    """Content lemmas next to a number, stopping at a generic word, a number or clause end."""
    words: list[str] = []
    tokens = list(_WORD_RE.finditer(text))
    for m in reversed(tokens) if reverse else tokens:
        if _overlaps(m.start(), m.end(), spans):
            break
        word = _norm_word(m.group().rstrip("'’"))
        if word in GENERIC_WORDS or word in _WINDOW_STOPS or not _letters(word):
            break
        words.append(_lemma(word))
        if len(words) == _WINDOW:
            break
    return tuple(reversed(words)) if reverse else tuple(words)


def _with_context(text: str, found: list[_Num], spans: list[tuple[int, int]]) -> list[_Num]:
    out: list[_Num] = []
    for num in found:
        end_m = _CLAUSE_END_RE.search(text, num.end)
        clause_end = end_m.start() if end_m else len(text)
        starts = [m.end() for m in _CLAUSE_END_RE.finditer(text, 0, num.start)]
        clause_start = starts[-1] if starts else 0
        after = _window(text[num.end : clause_end], _shift(spans, -num.end), reverse=False)
        before = _window(text[clause_start : num.start], _shift(spans, -clause_start), reverse=True)
        out.append(_Num(num.value, num.unit, num.currency, num.start, num.end, after, before))
    return out


def _shift(spans: list[tuple[int, int]], by: int) -> list[tuple[int, int]]:
    return [(s + by, e + by) for s, e in spans]


def _range_pairs(text: str, found: list[_Num]) -> list[tuple[_Num, _Num]]:
    """Adjacent numbers joined by "to" / "→" / "–" with the same unit and currency."""
    pairs: list[tuple[_Num, _Num]] = []
    for a, b in itertools.pairwise(found):
        if (
            a.unit == b.unit
            and a.currency == b.currency
            and a.unit not in ("~", "rank")
            and _RANGE_GAP_RE.fullmatch(text[a.end : b.start])
        ):
            pairs.append((a, b))
    return pairs


def _scan(text: str) -> _Scan:
    """Find numbers (normalised) and dates in ``text`` in reading order."""
    dated = _scan_dates(text)
    masked = _mask(text, [(s, e) for s, e, _ in dated])
    found = _scan_phrases(masked)
    masked = _mask(masked, [(n.start, n.end) for n in found])
    found += _scan_digits(masked, dated)
    found += _scan_words(masked, [(n.start, n.end) for n in found])
    found.sort(key=lambda n: n.start)
    _propagate_units(text, found)
    dated.sort()
    spans = sorted([(s, e) for s, e, _ in dated] + [(n.start, n.end) for n in found])
    found = _with_context(text, found, spans)
    pairs = _range_pairs(text, found)
    for i, num in enumerate(found):  # "from 4,200 to 18,000 TPS": 4,200 also counts TPS
        partner = next((b for a, b in pairs if a is num), None)
        if partner is not None and not num.after:
            found[i] = _Num(
                num.value, num.unit, num.currency, num.start, num.end, partner.after, num.before
            )
    pairs = _range_pairs(text, found)
    return _Scan(numbers=found, dates=[d for _, _, d in dated], spans=spans, pairs=pairs)


def _unique(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(items))


def extract_numbers(text: str) -> list[str]:
    """Return the normalised numbers of ``text`` in reading order (years are dates, not numbers).

    Examples: ``"cut p99 latency 38% (420 ms → 260 ms)"`` → ``["38%", "420ms", "260ms"]``;
    ``"$2.1 billion"`` → ``["$2.1B"]``; ``"18k TPS"`` → ``["18000"]``;
    ``"six years"`` → ``["6yr"]``.
    Digits inside identifiers (``p99``, ``EC2``, ``H-1B``) are not numbers.
    """
    return _unique(n.canonical for n in _scan(text).numbers)


def extract_dates(text: str) -> list[str]:
    """Return the dates of ``text`` as ``"YYYY"``, ``"YYYY-MM"`` or ``"YYYY-MM-DD"``.

    ``"Black Friday 2025"`` → ``["2025"]``; ``"Mar 2023"`` → ``["2023-03"]``.
    """
    return _unique(_scan(text).dates)


# ── tokens and proper nouns ─────────────────────────────────────────────────────────────────

_WORD_RE = re.compile(r"(?<![^\W_])\.?[^\W\d_][^\W_]*(?:[.'’&/-][^\W_]+)*(?:\+\+|#)?")
_DIGIT_ID_RE = re.compile(r"(?<![\w.,$€£¥])(?<![^\W\d_]-)\d+[^\W\d_][^\W_]*")
_ALPHA_WORD_RE = re.compile(r"[^\W\d_]+(?:['’&-][^\W\d_]+)*")
_OPENERS = "\"'“‘([{*_`>•·-–— "
_GROUP_GAP_RE = re.compile(r"\s+|\s+(?:of|&)\s+")
_CAMEL_RE = re.compile(r"[a-z][A-Z]")


@dataclass(frozen=True)
class _Piece:
    text: str
    start: int
    end: int
    generic: bool  # a GENERIC_WORDS word (or no letters): never a proper noun
    special: bool  # CamelCase, ALLCAPS, digits + letters, C++ / C# / .NET
    capital: bool
    initial: bool  # first piece of a sentence-initial token

    @property
    def candidate(self) -> bool:
        """Counts as a proper noun on its own."""
        return not self.generic and (self.special or (self.capital and not self.initial))

    @property
    def weak(self) -> bool:
        """Sentence-initial capitalised word: only part of a multi-word name, unless promoted."""
        return not self.generic and not self.special and self.capital and self.initial

    @property
    def possessive(self) -> bool:
        return self.text.lower().replace("’", "'").endswith("'s")


@dataclass(frozen=True)
class _Phrase:
    text: str
    pieces: tuple[_Piece, ...]


def _norm_word(word: str) -> str:
    w = word.lower().replace("’", "'")
    return w[:-2] if w.endswith("'s") else w


def _is_initial(text: str, start: int) -> bool:
    before = text[:start].rstrip(_OPENERS)
    return not before or before[-1] in ".!?"


def _letters(word: str) -> list[str]:
    return [c for c in word if c.isalpha()]


def _is_capitalised(word: str) -> bool:
    w = word.lstrip(".")
    return bool(w) and w[0].isupper()


def _is_special_shape(word: str) -> bool:
    """CamelCase, ALLCAPS, identifiers with digits, or tech tokens with symbols."""
    letters = _letters(word)
    if any(c.isdigit() for c in word):
        return bool(letters)
    if word.endswith(("+", "#")):
        return True
    if len(letters) >= 2 and all(c.isupper() for c in letters):
        return True
    if _CAMEL_RE.search(word) or (word[0].islower() and any(c.isupper() for c in word)):
        return True
    return ("." in word.strip(".") and any(c.isupper() for c in word)) or word.startswith(".")


def _split_token(tok: str, start: int) -> Iterator[tuple[str, int]]:
    """Split a token into the pieces checked as proper nouns (keeps Node.js / H-1B / C++ whole)."""
    if any(c.isdigit() for c in tok) or "." in tok or tok.endswith(("+", "#")):
        yield tok, start
        return
    offset = 0
    for sub in tok.split("/"):
        parts = sub.split("-")
        if len(parts) > 1 and all(p and p[0].isupper() for p in parts):
            yield sub, start + offset
        else:
            inner = 0
            for part in parts:
                if part:
                    yield part, start + offset + inner
                inner += len(part) + 1
        offset += len(sub) + 1


def _iter_pieces(text: str) -> Iterator[_Piece]:
    """Every word piece of ``text`` outside numbers / dates, with its proper-noun features."""
    skip = _scan(text).spans
    tokens = [(m.group(), m.start()) for m in _WORD_RE.finditer(text)]
    tokens += [(m.group(), m.start()) for m in _DIGIT_ID_RE.finditer(text)]
    tokens.sort(key=lambda t: t[1])
    for tok, tok_start in tokens:
        if _overlaps(tok_start, tok_start + len(tok), skip):
            continue
        initial_token = _is_initial(text, tok_start)
        for i, (piece, start) in enumerate(_split_token(tok, tok_start)):
            word = piece.rstrip("'’")
            yield _Piece(
                text=word,
                start=start,
                end=start + len(word),
                generic=_norm_word(word) in GENERIC_WORDS or not _letters(word),
                special=bool(_letters(word)) and _is_special_shape(word),
                capital=_is_capitalised(word),
                initial=initial_token and i == 0,
            )


def _joinable(text: str, prev: _Piece, piece: _Piece) -> bool:
    gap = text[prev.end : piece.start]
    return (
        _is_capitalised(piece.text)
        and _is_capitalised(prev.text)
        and _ALPHA_WORD_RE.fullmatch(piece.text) is not None
        and _ALPHA_WORD_RE.fullmatch(prev.text) is not None
        and _GROUP_GAP_RE.fullmatch(gap) is not None
    ) or (
        gap == "/"
        and piece.text.isupper()
        and prev.text.isupper()
        and len(piece.text) > 1
        and len(prev.text) > 1
    )


def _phrases(text: str, *, promote: Callable[[_Piece], bool] | None = None) -> list[_Phrase]:
    """Group proper-noun pieces into names ("Black Friday", "Lakeside Institute of Technology").

    A sentence-initial capitalised word is only kept at the start of a multi-word name, unless
    ``promote`` says it is a name on its own (the audit promotes lexicon terms, possessives and
    words that are capitalised mid-sentence elsewhere).
    """
    groups: list[list[_Piece]] = []
    current: list[_Piece] = []
    for raw in _iter_pieces(text):
        piece = raw
        if piece.weak and promote is not None and promote(piece):
            piece = _Piece(
                piece.text, piece.start, piece.end, False, piece.special, True, initial=False
            )
        if current and piece.text == "of":
            continue  # connector inside a name ("Institute of Technology"); checked by the gap
        if not (piece.candidate or piece.weak):
            if current:
                groups.append(current)
            current = []
            continue
        if current and (piece.weak or not _joinable(text, current[-1], piece)):
            groups.append(current)
            current = []
        current.append(piece)
    if current:
        groups.append(current)
    out: list[_Phrase] = []
    for raw_group in groups:
        group = raw_group
        while group and group[0].weak and (len(group) == 1 or not group[1].candidate):
            group = group[1:]
        if group and any(p.candidate for p in group):
            out.append(_Phrase(text[group[0].start : group[-1].end], tuple(group)))
    return out


def extract_proper_nouns(text: str) -> list[str]:
    """Return proper nouns and tech tokens of ``text`` (original casing, reading order).

    Includes CamelCase (``PostgreSQL``), ALLCAPS (``AWS``, ``TPS``), tech tokens (``C++``,
    ``Node.js``, ``.NET``), identifiers (``p99``, ``EC2``), capitalised words that are not at a
    sentence start, and multi-word names (``Black Friday``). Generic words such as ``Led`` or
    ``APIs`` (:data:`GENERIC_WORDS`) and month names inside dates are not proper nouns.
    """
    return _unique(p.text for p in _phrases(text))


def _vocabulary(text: str) -> set[str]:
    """Lower-cased word tokens of ``text`` plus their hyphen / slash / dot parts."""
    vocab: set[str] = set()
    for regex in (_WORD_RE, _DIGIT_ID_RE):
        for m in regex.finditer(text):
            word = _norm_word(m.group().rstrip("'’"))
            vocab.add(word)
            vocab.update(p for p in re.split(r"[-/.&]", word) if p)
    return vocab


# ── skills ──────────────────────────────────────────────────────────────────────────────────


def _split_top_level(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in text:
        if ch in "([":
            depth += 1
        elif ch in ")]" and depth:
            depth -= 1
        if ch in ",;" and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


def split_skill_fact(text: str) -> tuple[str | None, list[str]]:
    """Split a skills fact into ``(label, items)``.

    ``"Practices: Event sourcing, observability (Prometheus, OpenTelemetry)"`` →
    ``("Practices", ["Event sourcing", "observability (Prometheus, OpenTelemetry)",
    "observability", "Prometheus", "OpenTelemetry"])`` — a parenthesised group also yields its
    head and its inner items, so each may be listed on its own.
    """
    label: str | None = None
    body = text
    head, sep, rest = text.partition(":")
    if sep and "(" not in head:
        label, body = head.strip() or None, rest
    items: list[str] = []
    for item in _split_top_level(body):
        items.append(item)
        m = re.fullmatch(r"(?P<head>[^()]*?)\s*\((?P<inner>[^()]*)\)", item)
        if m:
            if m["head"].strip():
                items.append(m["head"].strip())
            items.extend(_split_top_level(m["inner"]))
    return label, _unique(items)


# ── parser ──────────────────────────────────────────────────────────────────────────────────

# ``%%`` is an Obsidian comment delimiter only when not glued to a letter / digit ("10%%" is text).
_PCT_COMMENT = r"(?<![^\W_])%%"
_COMMENT_RE = re.compile(rf"{_PCT_COMMENT}.*?{_PCT_COMMENT}|<!--.*?-->", re.DOTALL)
_COMMENT_OPEN_RE = re.compile(rf"{_PCT_COMMENT}|<!--")
_FENCE_RE = re.compile(r"^(?P<fence>`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^(?P<hashes>#{1,6})\s+(?P<text>.*?)\s*#*\s*$")
_ENTRY_HEAD_RE = re.compile(r"^\[(?P<id>[^\]]*)\]\s*(?P<rest>.*)$")
_ITEM_RE = re.compile(r"^(?:[-*+]|\d+[.)])\s+\[(?P<id>[^\]]*)\]\s*(?P<text>.*)$")
_PLAIN_ITEM_RE = re.compile(r"^(?:[-*+]|\d+[.)])\s+")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*(?:\.[a-z0-9][a-z0-9_-]*)*$")
_RULE_RE = re.compile(r"^(?:-{3,}|\*{3,}|_{3,})$")
_DATE_RANGE_RE = re.compile(
    r"^(?P<a>\d{4}(?:-\d{2})?|present)\s*(?:–|—|-)\s*(?P<b>\d{4}(?:-\d{2})?|present)$",
    re.IGNORECASE,
)
_SINGLE_DATE_RE = re.compile(r"^\d{4}(?:-\d{2})?$")
_CONTACT_KEYS = ("headline", "email", "phone", "location", "work_authorization")
_FIX = (
    "按 Master_Resume.md 开头 %% 注释里的 ID 规则修改这些行"
    "（条目 `### [id] 职位 | 组织`，要点 `- [条目id.序号] 事实`），"
    "然后重新运行 `landed resume facts`。"
)


@dataclass
class _Issue:
    line: int
    message: str


def _snippet(text: str, limit: int = 30) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _date_key(value: str, *, end: bool) -> tuple[int, int]:
    year, _, month = value.partition("-")
    return int(year), int(month) if month else (12 if end else 1)


class _Parser:
    def __init__(self, text: str, source: Path | None) -> None:
        self.text = text
        self.source = source
        self.name = source.name if source else "Master_Resume.md"
        self.errors: list[_Issue] = []
        self.warnings: list[str] = []
        self.entries: dict[str, Entry] = {}
        self.facts: dict[str, Fact] = {}
        self.id_lines: dict[str, int] = {}
        self.fm_lines: dict[str, int] = {}
        self.cur_section: str | None = None
        self.section_ok = True
        self.cur_entry: Entry | None = None
        self.entry_line = 0
        self.has_meta = False
        self.pending: tuple[int, str | None, Entry | None, str, str] | None = None
        self.fence: tuple[int, str] | None = None

    # errors ------------------------------------------------------------------------------
    def error(self, line: int, message: str) -> None:
        self.errors.append(_Issue(line, message))

    def warn(self, line: int, message: str) -> None:
        self.warnings.append(f"第 {line} 行：{message}")

    def fail(self) -> SchemaValidationError:
        first = self.errors[0]
        if len(self.errors) == 1:
            what = f"{self.name} 第 {first.line} 行格式有误"
        else:
            what = f"{self.name} 有 {len(self.errors)} 处格式错误（第一处在第 {first.line} 行）"
        why = "\n".join(f"第 {e.line} 行：{e.message}" for e in self.errors)
        return SchemaValidationError(
            what,
            why,
            _FIX,
            details={
                "path": str(self.source) if self.source else None,
                "errors": [{"line": e.line, "message": e.message} for e in self.errors],
            },
        )

    # frontmatter -------------------------------------------------------------------------
    def frontmatter(self, lines: list[str]) -> tuple[dict[str, Any], int]:
        if not lines or lines[0].strip() != "---":
            self.error(
                1, "缺少 YAML frontmatter：文件必须以 `---` 开头，写上 name / email 等联系方式。"
            )
            return {}, 0
        for idx in range(1, len(lines)):
            if lines[idx].strip() in ("---", "..."):
                break
        else:
            self.error(1, "frontmatter 没有闭合：缺少第二个 `---`。")
            return {}, len(lines)
        try:
            meta = yaml.safe_load("\n".join(lines[1:idx]))
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            line = mark.line + 2 if mark is not None else 1
            self.error(line, "frontmatter 不是合法的 YAML（检查引号、冒号和缩进）。")
            return {}, idx + 1
        if meta is None:
            meta = {}
        if not isinstance(meta, dict):
            self.error(1, "frontmatter 必须是 `key: value` 形式的字典。")
            return {}, idx + 1
        self.fm_lines = {
            ln.split(":", 1)[0].strip(): i + 1 for i, ln in enumerate(lines[: idx + 1]) if ":" in ln
        }
        return meta, idx + 1

    def contact(self, meta: dict[str, Any]) -> Contact:
        def line_of(key: str) -> int:
            return self.fm_lines.get(key, 1)

        doc_type = meta.get("type")
        if doc_type is not None and doc_type != "master_resume":
            self.warn(
                line_of("type"), f"frontmatter 的 type 是「{doc_type}」，应为 master_resume。"
            )
        name = meta.get("name")
        if not isinstance(name, str) or not name.strip():
            if meta or not self.errors:
                self.error(line_of("name"), "frontmatter 缺少 name（简历上显示的姓名）。")
            name = ""
        values: dict[str, str | None] = {}
        for key in _CONTACT_KEYS:
            raw = meta.get(key)
            if isinstance(raw, dict | list):
                self.error(line_of(key), f"frontmatter 的 {key} 应该是一段文字。")
                raw = None
            values[key] = str(raw).strip() or None if raw is not None else None
        links: list[Link] = []
        raw_links = meta.get("links") or []
        if not isinstance(raw_links, list):
            self.error(line_of("links"), "frontmatter 的 links 应该是列表。")
            raw_links = []
        for item in raw_links:
            if (
                isinstance(item, dict)
                and isinstance(item.get("label"), str)
                and isinstance(item.get("url"), str)
            ):
                links.append(Link(label=item["label"].strip(), url=item["url"].strip()))
            else:
                self.error(
                    line_of("links"), '每个链接都要写成 {label: "GitHub", url: "https://…"}。'
                )
        return Contact(
            name=name.strip(),
            headline=values["headline"],
            email=values["email"],
            phone=values["phone"],
            location=values["location"],
            links=links,
            work_authorization=values["work_authorization"],
        )

    # body --------------------------------------------------------------------------------
    def strip_comments(self, body: str, first_line: int) -> list[str]:
        out: list[str] = []
        pos = 0
        for m in _COMMENT_RE.finditer(body):
            out.append(body[pos : m.start()])
            out.append("\n" * m.group().count("\n"))
            pos = m.end()
        rest = body[pos:]
        opened = _COMMENT_OPEN_RE.search(rest)
        if opened:
            cut = opened.start()
            line = first_line + body[: pos + cut].count("\n")
            self.error(line, "注释没有闭合：`%%` 或 `<!--` 缺少对应的结束标记。")
            rest = rest[:cut] + "\n" * rest[cut:].count("\n")
        out.append(rest)
        return "".join(out).split("\n")

    def check_id(self, line: int, ident: str) -> bool:
        if not _ID_RE.match(ident):
            self.error(line, f"ID「{ident}」格式不对：只能用小写字母、数字和 `-`，用 `.` 分段。")
            return False
        if ident in self.id_lines:
            self.error(line, f"ID「{ident}」重复（第 {self.id_lines[ident]} 行已经用过）。")
            return False
        self.id_lines[ident] = line
        return True

    def parse_entry(self, line: int, section: str, heading: str) -> Entry | None:
        m = _ENTRY_HEAD_RE.match(heading)
        if not m:
            self.error(line, "条目标题缺少 ID，应写成 `### [id] 职位 | 组织`。")
            return None
        ident = m["id"].strip()
        parts = [p.strip() for p in m["rest"].split("|")]
        if len(parts) != 2 or not all(parts):
            self.error(
                line, f"条目「{ident}」的标题应写成 `### [{ident}] 职位 | 组织`（用一个 | 分隔）。"
            )
            return None
        if not self.check_id(line, ident):
            return None
        entry = Entry(id=ident, section=section, title=parts[0], org=parts[1])
        self.entries[ident] = entry
        return entry

    def parse_dates(self, line: int, raw: str) -> tuple[str | None, str | None]:
        text = raw.strip()
        m = _DATE_RANGE_RE.match(text)
        if m:
            start, end = m["a"], m["b"]
        elif _SINGLE_DATE_RE.match(text):
            start, end = None, text
        else:
            self.error(
                line,
                f"日期「{_snippet(raw)}」无法识别：请写成 `YYYY-MM – YYYY-MM` 或 `YYYY – YYYY`，"
                "结束可以写 Present。",
            )
            return None, None
        values: list[str | None] = []
        for value in (start, end):
            if value is None:
                values.append(None)
            elif value.lower() == "present":
                values.append("Present")
            else:
                year, _, month = value.partition("-")
                if not 1900 <= int(year) <= 2100 or (month and not 1 <= int(month) <= 12):
                    self.error(line, f"日期「{value}」不存在：年份 1900–2100，月份 01–12。")
                    return None, None
                values.append(value)
        start_v, end_v = values
        if start_v == "Present":
            self.error(line, "开始日期不能是 Present。")
            return None, None
        if (
            start_v
            and end_v
            and end_v != "Present"
            and _date_key(end_v, end=True) < _date_key(start_v, end=False)
        ):
            self.error(line, f"结束日期 {end_v} 早于开始日期 {start_v}。")
            return None, None
        return start_v, end_v

    def parse_meta(self, line: int, entry: Entry, raw: str) -> None:
        parts = [p.strip() for p in raw.lstrip(">").split("|")]
        tags: list[str] = []
        others: list[str] = []
        for part in parts:
            if part.lower().startswith("tags:"):
                tags.extend(t.strip() for t in part[5:].split(",") if t.strip())
            else:
                others.append(part)
        location: str | None = None
        dates: str | None = None
        if len(others) > 2:
            self.error(line, "元信息行应写成 `> 地点 | 起 – 止 | tags: a, b`。")
            return
        if len(others) == 2:
            location, dates = others
        elif len(others) == 1:
            if re.search(r"\d|present", others[0], re.IGNORECASE):
                dates = others[0]
            else:
                location = others[0]
        start = end = None
        if dates:
            start, end = self.parse_dates(line, dates)
        entry.location = location or None
        entry.start, entry.end = start, end
        entry.tags = tags

    def close_entry(self) -> None:
        entry = self.cur_entry
        if entry is not None and not self.has_meta:
            self.warn(self.entry_line, f"条目「{entry.id}」缺少 `> 地点 | 起 – 止` 元信息行。")
        self.cur_entry = None

    def on_heading(self, lineno: int, level: int, text: str, line: str) -> None:
        if level == 2:
            self.close_entry()
            name = text.strip()
            canonical = next((s for s in SECTIONS if s.lower() == name.lower()), None)
            self.cur_section, self.section_ok = canonical, canonical is not None
            if canonical is None:
                self.error(
                    lineno, f"章节「{_snippet(name)}」不认识；只能用 {', '.join(SECTIONS)}。"
                )
        elif not self.section_ok:
            return
        elif level == 3:
            self.close_entry()
            section = self.cur_section
            if section is None:
                self.error(lineno, "条目标题必须写在 `## Experience` 等章节下面。")
            elif section not in ENTRY_SECTIONS:
                self.error(lineno, f"「{section}」章节里不能有 ### 条目，直接写 `- [id] …`。")
            else:
                self.cur_entry = self.parse_entry(lineno, section, text)
                self.entry_line, self.has_meta = lineno, False
        else:
            self.warn(lineno, f"标题没有 [id]，已忽略：「{_snippet(line)}」")

    def flush(self) -> None:
        if self.pending is not None:
            self.add_fact(*self.pending)
            self.pending = None

    def on_fence(self, lineno: int, marker: str) -> bool:
        """Track fenced code blocks; return True when ``lineno`` belongs to one."""
        if self.fence is None:
            if marker:
                self.flush()
                self.fence = (lineno, marker[0] * 3)
                self.warn(lineno, "代码块里的内容不算事实，已忽略。")
                return True
            return False
        if marker.startswith(self.fence[1]):
            self.fence = None
        return True

    def on_line(self, lineno: int, line: str, *, continued: bool) -> None:
        if not self.section_ok:
            return
        if (
            continued
            and self.pending is not None
            and not line.startswith(">")
            and not _PLAIN_ITEM_RE.match(line)
        ):
            num, section, entry, ident, text = self.pending
            self.pending = (num, section, entry, ident, f"{text} {line}".strip())
            return
        self.flush()
        if line.startswith(">"):
            if self.cur_entry is not None and not self.has_meta:
                self.parse_meta(lineno, self.cur_entry, line)
                self.has_meta = True
            else:
                self.warn(lineno, f"引用行不是条目元信息，已忽略：「{_snippet(line)}」")
            return
        item = _ITEM_RE.match(line)
        if item is None:
            self.warn(lineno, f"这一行没有 [id]，已忽略：「{_snippet(line)}」")
        elif item["id"].strip().lower() in ("", "x"):
            self.warn(lineno, f"任务清单行不是事实，已忽略：「{_snippet(line)}」")
        else:
            ident, text = item["id"].strip(), item["text"].strip()
            self.pending = (lineno, self.cur_section, self.cur_entry, ident, text)

    def clean_lines(self) -> list[str]:
        """NFKC-normalised lines (BOM dropped); unsafe characters are reported per line."""
        text = _nfkc(self.text.removeprefix("\ufeff"))
        lines = [ln.removesuffix("\r") for ln in text.split("\n")]
        if lines and lines[-1] == "":
            lines.pop()
        for i, line in enumerate(lines, start=1):
            problem = _text_problem(line)
            if problem is not None:
                self.error(i, problem + "。")
                lines[i - 1] = _sanitise(line)  # parsing goes on to report every error
        return lines

    def run(self) -> FactBank:
        lines = self.clean_lines()
        meta, body_start = self.frontmatter(lines)
        contact = self.contact(meta)
        body = "\n".join(lines[body_start:])
        previous_blank = True
        for offset, raw in enumerate(self.strip_comments(body, body_start + 1)):
            lineno = body_start + 1 + offset
            line = raw.strip()
            fence = _FENCE_RE.match(line)
            if self.on_fence(lineno, fence["fence"] if fence else ""):
                previous_blank = False
                continue
            if not line or _RULE_RE.match(line):
                self.flush()
                previous_blank = True
                continue
            heading = _HEADING_RE.match(line)
            if heading:
                self.flush()
                self.on_heading(lineno, len(heading["hashes"]), heading["text"], line)
            else:
                self.on_line(lineno, line, continued=not previous_blank)
            previous_blank = False
        self.flush()
        self.close_entry()
        if self.fence is not None:
            self.error(self.fence[0], "代码块没有闭合：缺少结束的 ``` 。")
        if self.errors:
            raise self.fail()
        return FactBank(
            source_path=str(self.source) if self.source else None,
            source_sha256=hashlib.sha256(self.text.encode("utf-8")).hexdigest(),
            contact=contact,
            entries=self.entries,
            facts=self.facts,
            warnings=self.warnings,
        )

    def add_fact(
        self, lineno: int, section: str | None, entry: Entry | None, ident: str, text: str
    ) -> None:
        if section is None:
            self.error(lineno, f"事实「{ident}」必须写在 `## Summary` 等章节下面。")
            return
        if section in ENTRY_SECTIONS:
            if entry is None:
                self.error(lineno, f"要点「{ident}」上面缺少 `### [id] 职位 | 组织` 条目标题。")
                return
            if not ident.startswith(entry.id + "."):
                self.error(
                    lineno,
                    f"要点 ID「{ident}」不属于条目「{entry.id}」，应以 `{entry.id}.` 开头。",
                )
                return
            kind: FactKind = "bullet"
        else:
            kind = _LIST_KINDS[section]
        if not self.check_id(lineno, ident):
            return
        if not text:
            self.error(lineno, f"事实「{ident}」的内容是空的。")
            return
        scan = _scan(text)
        self.facts[ident] = Fact(
            id=ident,
            section=section,
            entry_id=entry.id if kind == "bullet" and entry is not None else None,
            kind=kind,
            text=text,
            numbers=_unique(n.canonical for n in scan.numbers),
            dates=_unique(scan.dates),
            proper_nouns=extract_proper_nouns(text),
        )
        if kind == "bullet" and entry is not None:
            entry.bullet_ids.append(ident)


# ── public API ──────────────────────────────────────────────────────────────────────────────


def parse_master_resume(text: str, *, source: Path | None = None) -> FactBank:
    """Parse Master_Resume markdown (INTERFACES §2.3) into a :class:`FactBank`.

    Obsidian ``%% … %%`` and HTML ``<!-- … -->`` comments and fenced code blocks are ignored; a
    line directly below a fact without its own list marker continues that fact; lines without
    an ID are reported in ``warnings``. ``%%`` glued to a letter or digit (``10%%``) is text.

    Raises:
        SchemaValidationError: duplicate or malformed IDs, a bullet outside its entry, an unknown
            section, unparsable dates, a broken frontmatter, an unclosed comment / code block or
            an invisible / homoglyph character (see :func:`normalize_text`) — every problem
            with its line number (``details["errors"]``).
    """
    return _Parser(text, source).run()


def load_master_resume(path: Path) -> FactBank:
    """Read and parse ``path`` (UTF-8, with or without a BOM).

    Raises:
        VaultError: the file is missing or unreadable.
        SchemaValidationError: the content is malformed (see :func:`parse_master_resume`).
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise VaultError(
            f"找不到母版简历 {path}",
            "Fact Bank 只能从 Master_Resume.md 生成，所有简历内容都要追溯到它。",
            "把 `vault_template/01_Profile_Base/Master_Resume.example.md` 复制为 "
            "`vault/01_Profile_Base/Master_Resume.md`，换成你自己的经历后重试。",
            details={"path": str(path)},
        ) from exc
    except UnicodeDecodeError as exc:
        raise SchemaValidationError(
            f"{path.name} 不是 UTF-8 文本",
            "Master_Resume.md 必须是 UTF-8 编码的 Markdown。",
            "在 Obsidian 或编辑器里另存为 UTF-8 后重试。",
            details={"path": str(path)},
        ) from exc
    except OSError as exc:
        raise VaultError(
            f"无法读取 {path}",
            f"系统返回：{exc.strerror or exc}",
            "检查文件权限后重试。",
            details={"path": str(path)},
        ) from exc
    return parse_master_resume(text, source=path)


def save_fact_bank(bank: FactBank, path: Path) -> None:
    """Write ``bank`` as JSON to ``path`` atomically (temp file in the same folder + replace).

    Raises:
        VaultError: the folder cannot be created or written.
    """
    data = bank.model_dump_json(indent=2) + "\n"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            Path(tmp).replace(path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    except OSError as exc:
        raise VaultError(
            f"无法写入 Fact Bank：{path}",
            f"系统返回：{exc.strerror or exc}",
            "检查 vault 目录是否存在且可写，然后重新运行 `landed resume facts`。",
            details={"path": str(path)},
        ) from exc
