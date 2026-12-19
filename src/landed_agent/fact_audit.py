"""Deterministic fact audit of a tailored résumé (INTERFACES §4) — iron rule 1, no LLM.

:func:`audit` proves every line of a :class:`~landed_agent.resume_models.TailoredResume` traces
back to the Master Résumé (:class:`~landed_agent.fact_bank.FactBank`):

* every line cites 1–3 existing facts, each of which shares at least one number, technology or
  content word with it; blank IDs are errors (``missing_source`` / ``unknown_fact`` /
  ``empty_text``);
* a bullet inside an entry cites only that entry's facts; skill groups only Skills facts; list
  sections (Certifications, Awards) only their own section's facts; a Summary line may cite any
  fact, but when it cites facts of ≥ 2 entries it must not name an employer / project / school,
  when it names one entry its numbers and technologies must come from that entry, and a number
  may not be tied to a technology that only a Skills fact mentions (``cross_entry_source``);
* numbers need a source number with the same value, unit and currency; a bare count also needs
  the same counted noun ("6-engineer squad" never supports "45 engineers" or "6 services"), and
  "4.3x" / "60%" may be derived from a source range ("4,200 → 18,000"). Vague amounts ("a
  hundred", "thousands of", "in half", "ranked first") are numbers too. Years are dates, never
  numbers (``number_not_in_source`` / ``date_not_in_source``);
* names: every lexicon technology / practice / company in a line (any casing, aliases equal:
  ``Postgres`` = PostgreSQL) must be named by the cited facts or their entry headers; lower-case
  brand spellings ("in rust", "for stripe") count too. Other capitalised words (mid-sentence,
  special-shaped like ``p99``, possessive, or capitalised elsewhere) must be words of the cited
  facts or headers, matched exactly. Job titles ("Senior Payments Engineer") must appear
  verbatim, and seniority / degree / honour words ("staff", "promoted", "phd", "distinction")
  must appear in the cited facts or headers (``proper_noun_not_in_source``);
* entry headers equal the master exactly, each entry appears once and sits in its own section
  (``entry_header_mismatch`` / ``unknown_entry``); contact fields equal the master or are left
  out (``contact_mismatch``); the headline equals the master headline or is null
  (``headline_mismatch``); every skill item is an item of a cited skills fact and the group
  label is a master label, an item or a generic label ("Programming Languages")
  (``skill_not_in_source``).

Content words that the cited facts do not contain are reported as ``warnings`` (for the
``resume-auditor`` LLM review), not violations. User-facing ``detail`` texts are Chinese-first
(DESIGN_SYSTEM §7). Contact values are never echoed in a violation (they may contain a phone
number).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, Field

from landed_agent.ats import LexiconMatch, lowercase_brand, match_terms
from landed_agent.fact_bank import (
    _STYLE_WORDS,
    _WORD_RE,
    GENERIC_WORDS,
    Entry,
    Fact,
    FactBank,
    _iter_pieces,
    _lemma,
    _norm_word,
    _Num,
    _overlaps,
    _phrases,
    _Piece,
    _scan,
    _vocabulary,
    split_skill_fact,
)
from landed_agent.resume_models import (
    TailoredBullet,
    TailoredEntry,
    TailoredResume,
    TailoredSkillGroup,
)

__all__ = ["GENERIC_WORDS", "KIND_LABELS", "AuditReport", "Violation", "ViolationKind", "audit"]

ViolationKind = Literal[
    "missing_source",
    "unknown_fact",
    "cross_entry_source",
    "number_not_in_source",
    "date_not_in_source",
    "proper_noun_not_in_source",
    "entry_header_mismatch",
    "unknown_entry",
    "contact_mismatch",
    "headline_mismatch",
    "skill_not_in_source",
    "empty_text",
]

KIND_LABELS: dict[str, str] = {
    "missing_source": "缺少来源",
    "unknown_fact": "引用了不存在的事实",
    "cross_entry_source": "跨条目引用",
    "number_not_in_source": "数字无出处",
    "date_not_in_source": "日期无出处",
    "proper_noun_not_in_source": "专有名词无出处",
    "entry_header_mismatch": "条目信息被改动",
    "unknown_entry": "未知条目",
    "contact_mismatch": "联系方式被改动",
    "headline_mismatch": "标题被改动",
    "skill_not_in_source": "技能无出处",
    "empty_text": "内容为空",
}

_HEADER_FIELDS: dict[str, str] = {
    "title": "职位",
    "org": "组织",
    "location": "地点",
    "start": "开始日期",
    "end": "结束日期",
}
_CONTACT_FIELDS: dict[str, str] = {
    "headline": "标题",
    "email": "邮箱",
    "phone": "电话",
    "location": "所在地",
    "work_authorization": "工作许可",
}


class Violation(BaseModel):
    """One audit failure: where, what kind, a Chinese explanation and the cited fact IDs."""

    kind: ViolationKind
    location: str
    detail: str
    fact_ids: list[str] = Field(default_factory=list)


class AuditReport(BaseModel):
    """Result of :func:`audit`; ``passed`` is True only when there are no violations."""

    passed: bool
    violations: list[Violation] = Field(default_factory=list)
    checked_bullets: int = 0
    warnings: list[str] = Field(default_factory=list)

    def to_markdown(self) -> str:
        """Render the report for the job note and the terminal (Chinese table)."""
        if self.passed:
            lines = [
                f"**✓ 事实核查通过**：检查了 {self.checked_bullets} 条要点，"
                "每一条都能追溯到 Master_Resume.md。"
            ]
        else:
            lines = [
                f"**✗ 事实核查未通过**：{len(self.violations)} 处问题"
                f"（检查了 {self.checked_bullets} 条要点）。按下表改写或删除后重新运行 "
                "`landed resume audit`。",
                "",
                "| 位置 | 问题 | 详情 | 引用事实 |",
                "| :--- | :--- | :--- | :--- |",
            ]
            for v in self.violations:
                cells = (
                    v.location,
                    KIND_LABELS.get(v.kind, v.kind),
                    v.detail,
                    "、".join(v.fact_ids) or "—",
                )
                lines.append("| " + " | ".join(_cell(c) for c in cells) + " |")
        if self.warnings:
            lines.append("")
            lines.extend(f"- 提示：{w}" for w in self.warnings)
        return "\n".join(lines) + "\n"


def _cell(text: str) -> str:
    return re.sub(r"\s+", " ", text).replace("|", "\\|").strip()


def _unique_casefold(items: Iterable[str]) -> list[str]:
    """Drop repeats that differ only in case, keeping the first spelling (「Rust」 not 「rust」)."""
    seen: dict[str, str] = {}
    for item in items:
        seen.setdefault(item.casefold(), item)
    return list(seen.values())


def _quote(items: Iterable[str]) -> str:
    return "、".join(f"「{i}」" for i in items)


# ── vocabularies ────────────────────────────────────────────────────────────────────────────

_MAX_IDS = 3

# Seniority, title, degree and honour words: a claim on their own, so they must appear in the
# cited facts or entry headers ("Promoted to staff engineer", "earned a phd", "with distinction").
_CLAIM_TEXT = """
    senior sr staff principal lead head manager director vp chief cto ceo cfo coo founder
    cofounder architect fellow distinguished promoted promotion intern internship phd ph.d
    doctorate doctoral mba master bachelor summa magna laude distinction honor honour
    valedictorian award awarded prize scholarship fellowship patent patented certified
    certification certificate licensed
    """
_CLAIM_WORDS = frozenset(_lemma(w) for w in _CLAIM_TEXT.split())
_DEGREE_WORDS: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(("m.s", "ms", "msc", "m.sc", "m.a", "ma", "m.eng", "meng"), ("master",)),
    **dict.fromkeys(("b.s", "bs", "bsc", "b.sc", "b.a", "ba", "b.eng", "beng"), ("bachelor",)),
    **dict.fromkeys(("ph.d", "phd"), ("phd", "doctorate", "doctoral")),
}
_TITLE_NOUNS = (
    "Engineer|Developer|Architect|Manager|Director|Scientist|Analyst|Designer|Consultant|"
    "Officer|Lead|Administrator|Specialist|Intern|Fellow|President|Head|Programmer|Researcher"
)
_TITLE_RE = re.compile(rf"(?<![\w-])(?:[A-Z][\w&+.'-]*\s+){{0,3}}(?:{_TITLE_NOUNS})s?(?![\w-])")
# Skill-group labels that carry no claim of their own.
_LABEL_TEXT = """
    languages language programming infrastructure infra data messaging practices tools tooling
    frameworks libraries platforms databases storage technical skills technologies other core
    and
    """
_LABEL_WORDS = frozenset(_LABEL_TEXT.split())
# Organisation words that do not identify an employer / school on their own.
_ORG_TEXT = """
    payments payment cloud inc corp corporation co company llc ltd labs lab group systems
    software technologies technology tech solutions services partners capital bank health
    university college institute school extension academy personal project projects open source
    data digital global international networks studio studios foundation holdings ventures
    media games engineering research
    """
_ORG_WORDS = frozenset(_ORG_TEXT.split())
_CLAUSE_RE = re.compile(r"[;:.!?](?=\s|$)|\s[–—]\s")


def _stem(word: str) -> str:
    """Crude stem for the "word not in source" warnings ("reduced" ~ "reducing")."""
    w = word
    for suffix in ("ing", "ed", "es", "ly", "s"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            w = w[: -len(suffix)]
            break
    return w.rstrip("e") if len(w) > 3 else w


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _words(text: str) -> Iterable[tuple[str, int, int]]:
    """Normalised word tokens plus their hyphen / slash parts, with the token span."""
    for m in _WORD_RE.finditer(text):
        word = _norm_word(m.group().rstrip("'’"))
        yield word, m.start(), m.end()
        parts = [p for p in re.split(r"[-/]", word) if p]
        if len(parts) > 1:
            for part in parts:
                yield part, m.start(), m.end()


def _content(text: str) -> set[str]:
    """Content lemmas of ``text`` (no generic words, no numbers / dates)."""
    spans = _scan(text).spans
    return {
        _lemma(w)
        for w, s, e in _words(text)
        if w not in GENERIC_WORDS and any(c.isalpha() for c in w) and not _overlaps(s, e, spans)
    }


def _keys(text: str) -> set[str]:
    """What a line and a fact can have in common: content words, numbers, dates, terms."""
    scan = _scan(text)
    return (
        _content(text)
        | {"#" + n.canonical for n in scan.numbers}
        | {"@" + d for d in scan.dates}
        | {"=" + t.canonical for t in match_terms(text)}
    )


def _decimals(value: Decimal) -> int:
    exponent = value.normalize().as_tuple().exponent
    return -exponent if isinstance(exponent, int) and exponent < 0 else 0


# ── source material ─────────────────────────────────────────────────────────────────────────


class _Source:
    """Everything a set of cited facts (plus their entry headers) lets a line say."""

    def __init__(
        self, facts: Sequence[Fact], headers: Sequence[Entry], extra: Sequence[str] = ()
    ) -> None:
        texts = [f.text for f in facts]
        header_texts = [t for e in headers for t in (e.title, e.org, e.location or "") if t]
        self.numbers: list[_Num] = []
        self.pairs: list[tuple[_Num, _Num]] = []
        self.dates: set[str] = set()
        for text in (*texts, *extra):
            scan = _scan(text)
            self.numbers.extend(scan.numbers)
            self.pairs.extend(scan.pairs)
            self.dates.update(scan.dates)
        for entry in headers:
            for value in (entry.start, entry.end):
                if value and value != "Present":
                    self.dates.add(value)
                    self.dates.add(value[:4])
        self.vocab: set[str] = set()
        self.canon: set[str] = set()
        for text in (*texts, *header_texts, *extra):
            self.vocab |= _vocabulary(text)
            self.canon.update(m.canonical for m in match_terms(text))
        self.lemmas = {_lemma(w) for w in self.vocab}
        self.stems = {_stem(w) for w in self.lemmas}
        self.claims = set(self.lemmas)
        for word in self.vocab:
            self.claims.update(_DEGREE_WORDS.get(word, ()))
        self.titles = [_squash(t) for t in (*texts, *(e.title for e in headers), *extra)]

    # numbers -----------------------------------------------------------------------------
    def has_number(self, num: _Num) -> bool:
        for src in self.numbers:
            if (src.value, src.unit, src.currency) != (num.value, num.unit, num.currency):
                continue
            if num.unit or num.currency:
                return True  # the unit / currency says what is counted
            counted, source_side = set(num.context), {*src.after, *src.before}
            if not counted or not source_side or counted & source_side:
                return True
        return num.unit in ("x", "%") and not num.currency and self._derived(num)

    def _derived(self, num: _Num) -> bool:
        """``4.3x`` from "4,200 → 18,000", ``60%`` from "480 ms to 190 ms" (same rounding)."""
        quantum = Decimal(1).scaleb(-_decimals(num.value))
        for a, b in self.pairs:
            if a.value <= 0 or b.value <= 0:
                continue
            if num.unit == "x":
                value = max(a.value, b.value) / min(a.value, b.value)
            else:
                value = abs(b.value - a.value) / a.value * 100
            if value.quantize(quantum, rounding=ROUND_HALF_UP) == num.value:
                return True
        return False

    def counted_elsewhere(self, num: _Num) -> bool:
        """The value exists in the source, but counts something else or has another unit."""
        return any(src.value == num.value for src in self.numbers)

    def has_date(self, date: str) -> bool:
        return date in self.dates or any(d.startswith(date + "-") for d in self.dates)

    # words -------------------------------------------------------------------------------
    def has_name(self, word: str) -> bool:
        w = _norm_word(word)
        if w in GENERIC_WORDS or w in self.vocab:
            return True
        parts = [p for p in w.split("-") if p]
        return len(parts) > 1 and all(p in GENERIC_WORDS or p in self.vocab for p in parts)

    def has_term(self, term: LexiconMatch) -> bool:
        if term.canonical in self.canon:
            return True
        if term.kind != "practice":
            return False
        words = [w for w in re.findall(r"[^\W_]+", term.surface.lower()) if w not in GENERIC_WORDS]
        return bool(words) and all(
            _lemma(w) in self.lemmas or _stem(_lemma(w)) in self.stems for w in words
        )

    def has_title(self, phrase: str) -> bool:
        pattern = rf"(?<![\w-]){re.escape(_squash(phrase))}(?![\w-])"
        return any(re.search(pattern, t) for t in self.titles)

    def knows(self, word: str) -> bool:
        lemma = _lemma(word)
        return lemma in self.lemmas or _stem(lemma) in self.stems

    def describe_numbers(self) -> str:
        values = list(dict.fromkeys(n.canonical for n in self.numbers))
        return f"事实中的数字：{'、'.join(values)}" if values else "引用的事实里没有任何数字"

    def describe_dates(self) -> str:
        values = sorted(self.dates)
        return f"事实和条目中的日期：{'、'.join(values)}" if values else "引用的事实里没有日期"


# ── the audit ───────────────────────────────────────────────────────────────────────────────


class _Auditor:
    def __init__(self, tailored: TailoredResume, bank: FactBank) -> None:
        self.tailored = tailored
        self.bank = bank
        self.violations: list[Violation] = []
        self.warnings: list[str] = []
        self.checked = 0
        self._seen: set[tuple[str, str, str]] = set()
        contact = bank.contact
        self.summary_extra = tuple(t for t in (contact.headline, contact.location) if t)
        self.proper_words = self._proper_words()
        self.entry_names = {e.id: self._entry_names(e) for e in bank.entries.values()}

    def _proper_words(self) -> set[str]:
        """Words written capitalised mid-sentence anywhere (master or draft) or in a header."""
        texts = [f.text for f in self.bank.facts.values()]
        texts += [b.text for b in self.tailored.summary]
        for section in self.tailored.sections:
            texts += [b.text for e in section.entries for b in e.bullets]
            texts += [b.text for b in section.items]
        words = {
            _norm_word(p.text)
            for text in texts
            for p in _iter_pieces(text)
            if p.capital and not p.initial and not p.generic
        }
        for entry in self.bank.entries.values():
            for text in (entry.title, entry.org):
                words.update(_norm_word(p.text) for p in _iter_pieces(text) if p.capital)
        return words

    def _entry_names(self, entry: Entry) -> list[str]:
        """Distinctive capitalised words of an entry's org (and project name)."""
        places = _vocabulary(self.bank.contact.location or "") | _vocabulary(entry.location or "")
        texts = [entry.org] + ([entry.title] if entry.section == "Projects" else [])
        return [
            m.group()
            for text in texts
            for m in re.finditer(r"[^\W\d_][^\W_]*", text)
            if m.group()[0].isupper()
            and len(m.group()) >= 3
            and m.group().lower() not in _ORG_WORDS | GENERIC_WORDS | places
        ]

    def add(
        self, kind: ViolationKind, location: str, detail: str, fact_ids: Sequence[str] = ()
    ) -> None:
        key = (kind, location, detail)
        if key not in self._seen:
            self._seen.add(key)
            self.violations.append(
                Violation(kind=kind, location=location, detail=detail, fact_ids=list(fact_ids))
            )

    # citations ---------------------------------------------------------------------------
    def resolve(self, location: str, ids: Sequence[str]) -> list[Fact] | None:
        """Return the cited facts that exist; ``None`` when the line has no usable citation."""
        cleaned = [i.strip() for i in ids]
        if not any(cleaned):
            self.add(
                "missing_source",
                location,
                "这一条没有 source_fact_ids，无法追溯到 Master_Resume.md 的事实。"
                "补上它改写自哪条事实的 ID，或者删掉这一条。",
            )
            return None
        unique = list(dict.fromkeys(i for i in cleaned if i))
        if len(unique) < len(cleaned) and "" in cleaned:
            self.add(
                "missing_source",
                location,
                "source_fact_ids 里有空白 ID。每个 ID 都必须是母版里真实存在的事实，删掉空白项。",
                unique,
            )
        if len(unique) > _MAX_IDS:
            self.add(
                "missing_source",
                location,
                f"一条最多引用 {_MAX_IDS} 个事实，这里引用了 {len(unique)} 个。"
                "把它拆成几条，每条只改写少数几条事实。",
                unique,
            )
        facts: list[Fact] = []
        for ident in unique:
            fact = self.bank.facts.get(ident)
            if fact is not None:
                facts.append(fact)
            elif ident in self.bank.entries:
                self.add(
                    "unknown_fact",
                    location,
                    f"「{ident}」是条目 ID，不是事实 ID。请引用具体要点，例如 `{ident}.1`。",
                    [ident],
                )
            else:
                self.add(
                    "unknown_fact",
                    location,
                    f"事实 ID「{ident}」在 Master_Resume.md 里不存在。请改成真实存在的 ID，"
                    "或先把这条经历写进母版简历。",
                    [ident],
                )
        return facts

    def headers_of(self, facts: Sequence[Fact]) -> list[Entry]:
        found = {f.entry_id: self.bank.entries[f.entry_id] for f in facts if f.entry_id}
        return list(found.values())

    def check_support(self, location: str, text: str, facts: Sequence[Fact]) -> None:
        """Every cited fact must share something with the line (no decorative citations)."""
        keys = _keys(text)
        for fact in facts:
            if not keys & _keys(fact.text):
                self.add(
                    "missing_source",
                    location,
                    f"引用的事实「{fact.id}」和这一条没有任何共同的数字、技术或关键词，"
                    "不能用来证明它。去掉这个引用，或换成真正改写的那条事实。",
                    [fact.id],
                )

    # text --------------------------------------------------------------------------------
    def check_numbers(self, location: str, text: str, source: _Source, ids: Sequence[str]) -> None:
        scan = _scan(text)
        bad = [n for n in scan.numbers if not source.has_number(n)]
        if bad:
            shown = dict.fromkeys(text[n.start : n.end].strip() for n in bad)
            hint = (
                "同样的数值在事实里有，但单位或所数的对象不同（例如「6 名工程师」不能写成"
                "「6 个服务」）。"
                if any(source.counted_elsewhere(n) for n in bad)
                else ""
            )
            self.add(
                "number_not_in_source",
                location,
                f"数字{_quote(shown)}在引用的事实里找不到（{source.describe_numbers()}）。"
                f"{hint}改回事实中的原数字，或删掉这个数字。",
                ids,
            )
        bad_dates = [d for d in scan.dates if not source.has_date(d)]
        if bad_dates:
            self.add(
                "date_not_in_source",
                location,
                f"日期{_quote(dict.fromkeys(bad_dates))}在引用的事实和条目里找不到"
                f"（{source.describe_dates()}）。改回原日期，或删掉。",
                ids,
            )

    def promoter(self, terms: Sequence[LexiconMatch]) -> Callable[[_Piece], bool]:
        def promote(piece: _Piece) -> bool:
            return (
                piece.possessive
                or _norm_word(piece.text) in self.proper_words
                or any(t.start <= piece.start and piece.end <= t.end for t in terms)
            )

        return promote

    def bad_names(self, text: str, source: _Source) -> list[str]:
        """Technologies, companies and proper nouns of ``text`` that ``source`` lacks."""
        terms = match_terms(text)
        bad = [t.surface for t in terms if not source.has_term(t)]
        for phrase in _phrases(text, promote=self.promoter(terms)):
            for piece in phrase.pieces:
                covered = any(t.start <= piece.start and piece.end <= t.end for t in terms)
                if piece.candidate and not covered and not source.has_name(piece.text):
                    bad.append(phrase.text)
                    break
        for word, _, _ in _words(text):
            brand = lowercase_brand(word)
            if brand and brand not in source.canon and word not in source.vocab:
                bad.append(word)
        return _unique_casefold(bad)

    def bad_claims(self, text: str, source: _Source) -> list[str]:
        """Job titles and seniority / degree / honour words that ``source`` lacks."""
        bad: list[str] = []
        for m in _TITLE_RE.finditer(text):
            words = m.group().split()
            while words and words[0].lower() in GENERIC_WORDS:
                words.pop(0)
            if len(words) >= 2 and not source.has_title(" ".join(words)):
                bad.append(" ".join(words))
        for word, _, _ in _words(text):
            lemma = _lemma(word)
            if lemma in _CLAIM_WORDS and lemma not in source.claims:
                bad.append(word)
        return list(dict.fromkeys(bad))

    def check_text(
        self,
        location: str,
        text: str,
        facts: Sequence[Fact],
        ids: Sequence[str],
        *,
        extra: Sequence[str] = (),
    ) -> None:
        source = _Source(facts, self.headers_of(facts), extra)
        self.check_numbers(location, text, source, ids)
        names = self.bad_names(text, source)
        if names:
            self.add(
                "proper_noun_not_in_source",
                location,
                f"{_quote(names)}没有出现在引用的事实或所属条目的标题里。"
                "公司、技术、产品和地名只能照搬事实中的原词；换成原词或删掉。",
                ids,
            )
        claims = self.bad_claims(text, source)
        if claims:
            self.add(
                "proper_noun_not_in_source",
                location,
                f"职位、级别、学位或荣誉{_quote(claims)}在引用的事实和条目标题里找不到。"
                "头衔和荣誉只能照抄母版；没有就删掉。",
                ids,
            )
        self.warn_unknown(location, text, source)

    def warn_unknown(self, location: str, text: str, source: _Source) -> None:
        skip = [(t.start, t.end) for t in match_terms(text)] + _scan(text).spans
        unknown = [
            w
            for w, s, e in _words(text)
            if len(w) >= 4
            and w.isalpha()
            and w not in GENERIC_WORDS
            and w not in _STYLE_WORDS
            and _lemma(w) not in _CLAIM_WORDS
            and not _overlaps(s, e, skip)
            and not source.knows(w)
        ]
        if unknown:
            words = list(dict.fromkeys(unknown))[:8]
            self.warnings.append(
                f"{location}：{_quote(words)}在引用的事实里没有出现。不算违规，"
                "请确认它们只是措辞，没有带进新的事实。"
            )

    # summary scope -----------------------------------------------------------------------
    def named_entries(self, text: str, facts: Sequence[Fact]) -> list[str]:
        """Entries the line names (unless a cited fact itself contains the name)."""
        cited_text = " ".join(f.text for f in facts)
        named: list[str] = []
        for entry_id, names in self.entry_names.items():
            for name in names:
                pattern = rf"(?<![^\W_]){re.escape(name)}(?![^\W_])"
                if re.search(pattern, text) and not re.search(pattern, cited_text):
                    named.append(entry_id)
                    break
        return named

    def check_summary_scope(
        self, location: str, text: str, facts: Sequence[Fact], ids: Sequence[str]
    ) -> None:
        cited_entries = list(dict.fromkeys(f.entry_id for f in facts if f.entry_id))
        named = self.named_entries(text, facts)
        if named and len(cited_entries) >= 2:
            self.add(
                "cross_entry_source",
                location,
                f"这条 Summary 引用了多个条目（{'、'.join(cited_entries)}）的事实，"
                f"却点名了 {'、'.join(named)}。合并多段经历时不能写公司 / 项目 / 学校名，"
                "否则数字和技术会被挪到别人名下。",
                ids,
            )
        elif named:
            for entry_id in named:
                entry = self.bank.entries[entry_id]
                own = _Source([f for f in facts if f.entry_id == entry_id], [entry])
                moved: list[str] = []
                for clause in _CLAUSE_RE.split(text):  # the clause that names the entry
                    if entry_id not in self.named_entries(clause, facts):
                        continue
                    numbers = _scan(clause).numbers
                    moved += [clause[n.start : n.end] for n in numbers if not own.has_number(n)]
                    moved += [t.surface for t in match_terms(clause) if not own.has_term(t)]
                if moved:
                    self.add(
                        "cross_entry_source",
                        location,
                        f"这条 Summary 点名了 {entry_id}（{entry.org}），但{_quote(moved)}"
                        "不来自这个条目的事实。只能把该条目自己的数字和技术写在它的名下。",
                        ids,
                    )
        skills = [f for f in facts if f.kind == "skill"]
        if not skills:
            return
        others = [f for f in facts if f.kind != "skill"]
        plain = _Source(others, self.headers_of(others), self.summary_extra)
        tied: list[str] = []
        for clause in _CLAUSE_RE.split(text):
            if _scan(clause).numbers:
                tied += [t.surface for t in match_terms(clause) if not plain.has_term(t)]
        if tied:
            self.add(
                "cross_entry_source",
                location,
                f"{_quote(dict.fromkeys(tied))}只出现在 Skills 里，不能和年限、规模等数字写在"
                "同一句里（技能清单不能证明「用 X 做了 N 年」）。拆开写，或引用真正的经历要点。",
                ids,
            )

    def check_bullet(
        self,
        location: str,
        bullet: TailoredBullet,
        *,
        allowed: str,
        entry_id: str | None = None,
        section: str | None = None,
    ) -> None:
        self.checked += 1
        ids = [i for i in bullet.source_fact_ids if i.strip()]
        if not bullet.text.strip():
            self.add("empty_text", location, "这一条内容为空。删掉它，或写上改写后的事实。", ids)
            return
        facts = self.resolve(location, bullet.source_fact_ids)
        if facts is None:
            return
        for fact in facts:
            if allowed == "entry" and fact.entry_id != entry_id:
                where = f"条目 {fact.entry_id}" if fact.entry_id else f"{fact.section} 章节"
                self.add(
                    "cross_entry_source",
                    location,
                    f"这条要点属于条目 {entry_id}，却引用了 {where} 的事实「{fact.id}」。"
                    "经历之间不能挪用事实；只引用本条目下的要点。",
                    [fact.id],
                )
            elif allowed == "section" and (fact.section != section or fact.entry_id is not None):
                self.add(
                    "cross_entry_source",
                    location,
                    f"{section} 章节的条目只能引用该章节自己的事实，"
                    f"「{fact.id}」来自 {fact.section}。",
                    [fact.id],
                )
        if not facts:
            return
        summary = allowed == "any"
        extra = self.summary_extra if summary else ()
        self.check_text(location, bullet.text, facts, ids, extra=extra)
        self.check_support(location, bullet.text, facts)
        if summary:
            self.check_summary_scope(location, bullet.text, facts, ids)

    def check_skill_group(self, location: str, group: TailoredSkillGroup) -> None:
        ids = [i for i in group.source_fact_ids if i.strip()]
        facts = self.resolve(location, group.source_fact_ids)
        if facts is None:
            return
        skill_facts: list[Fact] = []
        for fact in facts:
            if fact.kind == "skill":
                skill_facts.append(fact)
            else:
                self.add(
                    "cross_entry_source",
                    location,
                    f"技能组只能引用 Skills 章节的事实，「{fact.id}」来自 {fact.section}。",
                    [fact.id],
                )
        items_of = {f.id: split_skill_fact(f.text) for f in skill_facts}
        exact = {item for _, items in items_of.values() for item in items}
        available = {_norm_item(item) for item in exact}
        missing = [i for i in group.items if _norm_item(i) not in available]
        if missing:
            cited = "、".join(f.id for f in skill_facts) or "（没有引用技能事实）"
            blank = "存在空白技能项。" if any(not i.strip() for i in missing) else ""
            self.add(
                "skill_not_in_source",
                location,
                f"技能{_quote(i for i in missing if i.strip())}不在引用的技能事实（{cited}）里。"
                "技能必须与 Skills 章节逐项一致；母版里没有的技能请先补进 Master_Resume.md。"
                + blank,
                ids,
            )
        recased = [i for i in group.items if _norm_item(i) in available and i.strip() not in exact]
        if recased:
            self.warnings.append(f"{location}：{_quote(recased)}的大小写或空格与母版不同。")
        for fact in skill_facts:
            own = {_norm_item(item) for item in items_of[fact.id][1]}
            if not any(_norm_item(i) in own for i in group.items):
                self.add(
                    "missing_source",
                    location,
                    f"技能组引用了「{fact.id}」，却没有用到它的任何一项。去掉这个引用。",
                    [fact.id],
                )
        if skill_facts:
            self.check_label(location, group.label, items_of, available, ids)

    def check_label(
        self,
        location: str,
        label: str,
        items_of: dict[str, tuple[str | None, list[str]]],
        available: set[str],
        ids: Sequence[str],
    ) -> None:
        masters = {_norm_item(lbl) for lbl, _ in items_of.values() if lbl}
        norm = _norm_item(label)
        words = re.findall(r"[^\W_]+", norm)
        if norm in masters or norm in available or (words and set(words) <= _LABEL_WORDS):
            return
        known = "、".join(sorted({lbl for lbl, _ in items_of.values() if lbl})) or "无"
        self.add(
            "skill_not_in_source",
            location,
            f"分组名「{label}」既不是母版的分组名（{known}），也不是 Languages、"
            "Infrastructure、Data and messaging 这类通用分组名。分组名不能夹带新信息。",
            ids,
        )

    # headers -----------------------------------------------------------------------------
    def check_contact(self) -> None:
        master, draft = self.bank.contact, self.tailored.contact
        if draft.name != master.name:
            self.add(
                "contact_mismatch", "contact.name", "姓名与 Master_Resume.md 不一致，必须原样照抄。"
            )
        for field_name, label in _CONTACT_FIELDS.items():
            value = getattr(draft, field_name)
            if value is not None and value != getattr(master, field_name):
                self.add(
                    "contact_mismatch",
                    f"contact.{field_name}",
                    f"{label}与 Master_Resume.md 的 frontmatter 不一致。"
                    "联系方式只能原样照抄或留空不写。",
                )
        master_links = {(link.label, link.url) for link in master.links}
        for i, link in enumerate(draft.links):
            if (link.label, link.url) not in master_links:
                self.add(
                    "contact_mismatch",
                    f"contact.links[{i}]",
                    f"链接「{link.label}」不在 Master_Resume.md 的 links 里，或标签 / 网址被改动。",
                )
        headline = self.tailored.headline
        if headline is not None and headline != master.headline:
            self.add(
                "headline_mismatch",
                "headline",
                f"标题「{headline}」与母版不一致（母版：「{master.headline or '无'}」）。"
                "标题只能照抄母版或留空。",
            )

    def check_entry_header(
        self, location: str, section: str, entry_id: str, draft: TailoredEntry
    ) -> Entry | None:
        master = self.bank.entries.get(entry_id)
        if master is None:
            self.add(
                "unknown_entry",
                location,
                f"条目 ID「{entry_id}」在 Master_Resume.md 里不存在。只能使用母版中已有的条目。",
            )
            return None
        if master.section != section:
            self.add(
                "entry_header_mismatch",
                location,
                f"条目属于 {master.section}，不能放进 {section} 章节。",
            )
        for field_name, label in _HEADER_FIELDS.items():
            want, got = getattr(master, field_name), getattr(draft, field_name)
            if want != got:
                self.add(
                    "entry_header_mismatch",
                    f"{location} · {field_name}",
                    f"{label}与母版不一致：母版「{want or '空'}」，定制稿「{got or '空'}」。"
                    "条目的职位、组织、地点和起止日期必须原样照抄。",
                )
        return master

    def run(self) -> AuditReport:
        self.check_contact()
        for i, bullet in enumerate(self.tailored.summary, start=1):
            self.check_bullet(f"Summary #{i}", bullet, allowed="any")
        seen_entries: set[str] = set()
        for section in self.tailored.sections:
            for entry in section.entries:
                loc = f"{section.name} › {entry.entry_id}"
                if entry.entry_id in seen_entries:
                    self.add(
                        "entry_header_mismatch",
                        loc,
                        f"条目 {entry.entry_id} 在定制稿里出现了不止一次；同一段经历只能写一次。",
                    )
                seen_entries.add(entry.entry_id)
                master = self.check_entry_header(loc, section.name, entry.entry_id, entry)
                for j, bullet in enumerate(entry.bullets, start=1):
                    self.check_bullet(
                        f"{loc} #{j}",
                        bullet,
                        allowed="entry",
                        entry_id=master.id if master else entry.entry_id,
                    )
            for k, item in enumerate(section.items, start=1):
                self.check_bullet(
                    f"{section.name} #{k}", item, allowed="section", section=section.name
                )
        for i, group in enumerate(self.tailored.skills, start=1):
            self.check_skill_group(f"Skills #{i}（{group.label}）", group)
        if self.checked == 0:
            self.warnings.append("定制稿里没有任何要点。")
        return AuditReport(
            passed=not self.violations,
            violations=self.violations,
            checked_bullets=self.checked,
            warnings=self.warnings,
        )


def _norm_item(item: str) -> str:
    return re.sub(r"\s+", " ", item).strip().lower()


def audit(tailored: TailoredResume, bank: FactBank) -> AuditReport:
    """Check ``tailored`` against ``bank`` and return every violation (never raises on content).

    The audit is deterministic and offline. Callers that must block on failure (the PDF build,
    ``landed resume audit``) raise :class:`~landed_agent.errors.FactAuditError` when
    ``report.passed`` is False.
    """
    return _Auditor(tailored, bank).run()
