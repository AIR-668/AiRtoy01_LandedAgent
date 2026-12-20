"""Deterministic fact audit of a tailored résumé (INTERFACES §4) — iron rule 1, no LLM.

:func:`audit` proves every line of a :class:`~landed_agent.resume_models.TailoredResume` traces
back to the Master Résumé (:class:`~landed_agent.fact_bank.FactBank`):

* every line cites 1–3 existing facts, each of which shares at least one number, technology or
  content word with it; blank IDs are errors (``missing_source`` / ``unknown_fact`` /
  ``empty_text``);
* a bullet inside an entry cites only that entry's facts; skill groups only Skills facts; list
  sections (Certifications, Awards) only their own section's facts; a Summary line may cite any
  fact, but when it cites facts of ≥ 2 entries it must not name an employer / project / school;
  when it names one entry, every number and technology of the *whole line* (a colon, comma or
  sentence break does not end the claim) must come from that entry's facts — the name is only
  ignored when every cited fact belongs to that entry. Entries of one employer (a promotion)
  count as one when the line names that employer; a project named by its title and an entry
  with a generic org label ("Personal project", "Freelance", "Capstone project", "Hackathon",
  个人项目, 课程项目) stay alone. A claim word
  that only one entry's header has ("Staff engineer with 8 years") names that entry. A number
  may not be tied to a technology that only a Skills fact mentions (``cross_entry_source``);
* numbers need a source number with the same value, unit and currency; a bare count also needs
  the same counted noun ("6-engineer squad" never supports "45 engineers" or "6 services"), and
  "4.3x" / "60%" may be derived from a source range ("4,200 → 18,000"). Vague amounts ("a
  hundred", "thousands of", "in half", "ranked first") and word numbers ("a decade", "by a
  third", "two thirds", "half of", "doubled", "twice", "dozens of", "hundreds of", "tens of")
  are numbers too. A number moved inside one fact ("3.9/4.0 GPA" → "4.0/4.0", a reversed
  range, "8 of 8" from "6 of 8", "led a 4-engineer squad" from "led a 6-engineer squad …
  mentored 4") or borrowed from another fact ("mentored 40" from "a 40-engineer organization",
  "p99 latency 45%" from "pages by 45%", "failover recovery time by 45%" when the recovery time
  is "25 min → 6 min") is a violation: the words next to a number (up to a clause joined by
  "and" / "while") must not fit another number of the facts better — one of the same unit, or
  of any unit from another cited fact (that one only with ≥ 2 shared words); a line number
  whose counted noun ("14 services") a source number of the same value also has is compared
  only with source numbers of that noun, and the words right after the previous number's
  counted noun ("(11 in the two prior quarters") are not the next number's context. A
  "respectively" list pairs its numbers with its items in order. Both ends of a range come from
  one fact, also when the two ends have different units ("from 25 min to 260 ms", "from 3 days
  to 6 minutes" cannot join two facts, and "from 4 hours to 3 days" reverses one) and when a
  filler sits around the "to" ("down to", "to just / only / a mere", ", to"); a bound in front
  of a number ("<": under / below / less than / up to / sub-, "~": nearly / about / ~, ">": over
  / more than / at least / 200+ / 200-plus) passes when it is of the class the source number has
  ("under 6 minutes" from "< 6 min") or absent; over a bare source number a "<" or ">" bound is
  a violation ("under 6 min", "more than 18,000", "200+", "18,000-plus" with any dash), while a
  "~" bound and the ambiguous "over" / "up to" / a spaced "plus" up to three words on ("tests
  over 50,000 schedules", "18,000 plus TPS", "45% plus redesigned …") are warnings; a bound of
  another class than the source number's is a violation ("over 6 min" from "< 6 min", "more
  than 18,000" from "~18,000");
  "twice" / "2x" is never 1.6x rounded up. The scale of "3.9/4.0" or "6 of 8" alone ("4.0
  GPA", "Dean's List for 8 semesters") is a violation next to the same words, else a warning;
  "led / managed / mentored / directed / headed / ran / hired / grew / recruited / assembled /
  staffed 40 engineers" and "built / scaled a team of 40" need a fact that leads 40; an org size
  used as another count is a warning. Years are dates, never numbers (``number_not_in_source`` /
  ``date_not_in_source``);
* names: every lexicon technology / practice / company in a line (any casing, aliases equal:
  ``Postgres`` = PostgreSQL) must be named by the cited facts or their entry headers; lower-case
  brand spellings ("in rust", "for stripe") count too. Other capitalised words (mid-sentence,
  special-shaped like ``p99``, possessive, or capitalised elsewhere) must be words of the cited
  facts or headers, matched exactly. Job titles ("Senior Payments Engineer") must appear
  verbatim, and seniority / degree / honour / authorship words ("staff", "principal", "lead",
  "head of", "founding", "promoted", "phd", "distinction", "published", "patent", "award",
  "highest / high honors") must appear in the cited facts or headers. A capitalised first word
  that is not an ordinary English opener ("Globex alum …", "Grammarly veteran …") and is
  written lower-case nowhere in the master (the draft never counts) is checked as a name too;
  "Led", "Spearheaded", "Successfully" stay clean (``proper_noun_not_in_source``). Two first
  words only warn: one whose verb / adjective ending is its only claim to be a word ("Boeing",
  "Notion": 句首的 X 可能是公司名), and one the master capitalises only inside a longer name
  ("Professional" of "… Professional Certificate");
* entry headers equal the master exactly, each entry appears once and sits in its own section
  (``entry_header_mismatch`` / ``unknown_entry``); contact fields equal the master or are left
  out (``contact_mismatch``); the headline equals the master headline or is null
  (``headline_mismatch``); every skill item is an item of a cited skills fact and the group
  label is a master label, an item or a generic label ("Programming Languages")
  (``skill_not_in_source``).

Content words that the cited facts do not contain are reported as ``warnings`` (for the
``resume-auditor`` LLM review), not violations. So is a technology and a number of one
sub-clause (up to a comma, semicolon, "and" or "while") that two different cited facts supply
when no cited fact has both ("Built a Python tool adopted by 9 external repositories" from a
Python fact and a 9-repositories fact) — the warning asks to check that one experience's
number was not put on another's technology (one warning per line; two facts of one project
never warn). User-facing ``detail`` texts are Chinese-first
(DESIGN_SYSTEM §7). Contact values are never echoed in a violation (they may contain a phone
number).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, Field

from landed_agent.ats import LexiconMatch, lowercase_brand, match_terms
from landed_agent.fact_bank import (
    _CLAUSE_END_RE,
    _PROPAGATED_UNITS,
    _STYLE_WORDS,
    _WINDOW_STOPS,
    _WORD_RE,
    GENERIC_WORDS,
    Entry,
    Fact,
    FactBank,
    _iter_pieces,
    _lemma,
    _mask,
    _norm_word,
    _Num,
    _overlaps,
    _phrases,
    _Piece,
    _Scan,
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
    cofounder founding founded cofounded architect fellow distinguished promoted promotion
    intern internship phd ph.d doctorate doctoral mba master bachelor summa magna laude
    distinction honor honour valedictorian award awarded prize scholarship fellowship patent
    patented inventor published publication keynote certified certification certificate
    licensed
    """
_CLAIM_WORDS = frozenset(_lemma(w) for w in _CLAIM_TEXT.split())
# A grade of honours is a claim of its own: "with honors" never supports "with highest honors"
_HONOURS_RE = re.compile(r"\b(?P<grade>highest|high)\s+hono(?:u)?rs?\b", re.IGNORECASE)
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
# Sub-clauses for the "technology and number from two facts" warning ("4,200" keeps its comma)
_SUBCLAUSE_RE = re.compile(r",(?=\s)|;|\b(?:and|while|whereas)\b", re.IGNORECASE)
# Org lines that name no employer: entries with one of them are never grouped together.
_GENERIC_ORG_RE = re.compile(
    r"(?:(?:personal|side|hobby|independent|open[- ]source|academic|course|class|school|capstone"
    r"|research|university|thesis|team|group)\s+)?projects?|hackathons?|open[- ]source"
    r"|freelanc(?:e|er|ing)|self[- ]employed|independent"
    r"(?:\s+(?:contractor|consultant|developer))?|contract(?:or|ing)?|consult(?:ant|ing)"
    r"|个人项目|课程项目|科研项目|毕业设计|个人|自由职业(?:者)?|独立开发(?:者)?|开源项目|兼职|外包",
    re.IGNORECASE,
)
# Clauses for the "Skills item tied to a number" check. A colon does not end a clause: "Built
# Terraform and AWS infrastructure: 6 years" still ties the years to the skills.
_CLAUSE_RE = re.compile(r"[;.!?](?=\s|$)|\s[–—]\s")

# Ordinary English words that open a line or sentence (capitalised there, but not names): résumé
# nouns and adjectives, function words of first-person answers, irregular past tenses, months,
# common adverbs and adjectives. A capitalised first word outside this list,
# :data:`GENERIC_WORDS`, the style words, every word the *master* writes in lower case (never
# the draft: it could plant "globex" to clear "Globex"), and the usual verb / adjective endings
# is checked as a name (``Globex alum…`` → 「Globex」 must be in the cited facts).
_OPENER_TEXT = """
    backend back-end frontend front-end fullstack full stack software hardware firmware system
    systems platform platforms product products data cloud infrastructure infra mobile web
    security site reliability machine learning deep applied research computer science
    distributed payments payment fintech ecommerce commerce enterprise startup startups
    consumer client customer customers user users developer developers engineering technical
    team teams squad org organization open source quality test devops ops sre career former
    junior mid early recent graduate new grad student generalist specialist polyglot bilingual
    multilingual remote hybrid freelance contract contractor independent cross functional
    microservices service services api apis high low large small big global national regional
    local internal external public private primary sole solo first second third last next
    other another same whole full half double triple quarter decade decades dozen dozens
    tens hundreds thousands millions twice thrice once over under nearly almost roughly
    approximately around more less fewer up down front back self hands owner member part
    because although though however therefore thus hence moreover furthermore additionally
    meanwhile overall together further instead rather otherwise still even just yet already
    also too here there today yesterday tomorrow recently previously currently formerly
    what why how who whom whose whether unlike like beyond despite given following prior
    outside inside near yes hi hello dear please thanks thank you your yours me mine us he she
    they them his her hers him theirs ours myself ourselves itself everyone everything
    something someone anything nothing none few lot lots plenty much
    became begun bought brought caught chose came dealt did drew drove fought felt flew forgot
    forgave froze gave got had heard hid laid left lent let lit meant paid quit rang rose said
    sang sank sat slept slid spoke sought stole stuck strove swam swung taught tore told
    thought undertook overcame overtook upheld withdrew withstood woke wore wove outgrew
    outran outsold forecast broadcast bid cast hurt read reread rid shed thrust upset wound
    ground bound fed bled bred fled stung hung clung flung slung strung wrung
    january february march april may june july august september october november december
    monday tuesday wednesday thursday friday saturday sunday
    successfully consistently independently collaboratively proactively rapidly quickly
    effectively efficiently significantly dramatically substantially primarily initially
    ultimately frequently regularly routinely personally jointly directly actively
    continuously repeatedly globally internally publicly originally eventually
    simultaneously concurrently strategically systematically daily weekly monthly quarterly
    annually mostly largely fully partly newly only mainly highly deeply closely heavily
    widely entirely completely officially voluntarily technically academically
    professionally historically typically generally specifically notably critically safely
    reliably seamlessly automatically manually single-handedly handedly cross-functionally
    functionally
    academic analytic strategic scientific economic electronic specific dynamic automatic
    generic basic historic organic domestic pragmatic systematic diplomatic energetic
    critical professional additional analytical functional operational financial
    commercial industrial international digital medical clinical legal practical personal
    original central general special several total annual natural physical logical
    electrical mechanical structural environmental educational experimental computational
    statistical mathematical theoretical political social editorial tactical vertical
    horizontal entrepreneurial
    scalability availability observability community university capacity productivity
    velocity accessibility usability sustainability diversity integrity ability activity
    priority visibility maintainability interoperability connectivity identity utility
    opportunity responsibility
    results result detail mission impact outcome outcomes growth people process metrics goal
    goals starter self-starter problem solver player learner lifelong curious creative
    thoughtful meticulous ambitious talented organized rigorous empathetic enthusiastic
    thorough methodical calm humble friendly fast quick kind warm sharp smart bright bold
    honest fair open clear concise steady patient careful hungry eager keen
    """
# Résumé action verbs: with their verb ending they used to pass silently; listed, they never
# get the "may be a company name" warning that an unknown "-ed" / "-ing" first word gets.
_VERB_TEXT = """
    orchestrated pioneered revamped transformed engineered crafted devised drafted executed
    generated initiated instituted negotiated piloted produced reengineered re-architected
    rearchitected restructured revitalized shaped steered supervised upgraded validated
    verified coached guided directed handled conducted performed prototyped researched
    evaluated assessed audited benchmarked profiled instrumented containerized provisioned
    configured scripted programmed coded tested reviewed triaged recruited interviewed
    liaised advised consulted educated demoed converted decoupled delegated enhanced ensured
    exceeded formulated influenced innovated inspired leveraged lowered minimized maximized
    merged navigated ported reworked rolled scoped sharded slashed solved sourced specified
    sponsored strengthened structured surfaced tracked translated trimmed unblocked wired
    adopted aligned boosted bootstrapped cultivated customized elevated empowered enforced
    engaged evangelized expedited extracted forged fostered gathered incorporated inspected
    installed instructed interpreted invented lifted localized mapped measured modeled
    modelled nurtured obtained operationalized parallelized partitioned prepared
    productionized provided quantified raised rationalized recommended reconciled recovered
    refined reorganized repaired reported represented restored retired revised routed
    scheduled shortened stabilized summarized surpassed sustained synthesized tailored
    targeted transitioned troubleshot updated utilized vetted widened partnered owned
    mitigated remediated centralized centralised headed decommissioned deprecated assembled
    staffed
    """
_OPENER_WORDS = frozenset(_OPENER_TEXT.split()) | frozenset(_VERB_TEXT.split())
# Endings of English verbs, adjectives and abstract nouns ("Orchestrated", "Collaborative",
# "Readiness"): a capitalised first word with one of them is a word, not a name. "-ly", "-ic",
# "-al" and "-ity" are left out on purpose — company names end like that ("Grammarly",
# "Medtronic", "Optimizely"); the ordinary words with those endings are listed above.
_WORDLIKE_ENDINGS = (
    "ed", "ing", "ize", "ise", "izes", "ises", "ive", "ful", "ous", "able", "ible", "ent",
    "ant", "ary", "less", "ness", "ment", "tion", "sion", "ship", "ward",
)  # fmt: skip

# Spelled-out quantities the Fact Bank scanner does not read as numbers (iron rule 1: "over a
# decade", "by a third", "double the throughput" are numbers). Hyphen compounds such as
# "double-entry" or "half-day" are left alone.
_EXTRA_NUM_RE = re.compile(
    r"(?<![^\W\d_])(?<![^\W\d_]-)(?i:"
    r"(?:(?P<dcount>two|three|four|five|six|seven|eight|nine)\s+|(?:a|one)\s+)?(?P<decade>decades?)"
    r"|(?P<frac>(?:by\s+)?(?:a|one)[\s-]+(?:third|quarter)(?=\s+of\b)"
    r"|by\s+(?:a|one)[\s-]+(?:third|quarter)|one[\s-]+third|two[\s-]+thirds"
    r"|three[\s-]+quarters)"
    r"|(?P<half>halving|half)"
    r"|(?P<times>doubling|double|tripling|triple|thrice|quadrupling|quadruple)"
    r")(?![^\W\d_]|-[^\W\d_])"
)
_COUNT_WORDS = dict(
    zip(
        ("two", "three", "four", "five", "six", "seven", "eight", "nine"), range(2, 10), strict=True
    )
)
_TIMES = {"doubl": 2, "tripl": 3, "thrice": 3, "quadrupl": 4}


def _extra_numbers(text: str) -> list[_Num]:
    """The quantities of :data:`_EXTRA_NUM_RE` in ``text`` (dates masked by the caller)."""
    found: list[_Num] = []
    for m in _EXTRA_NUM_RE.finditer(text):
        value: Decimal
        unit = "%"
        if m["decade"]:
            count = _COUNT_WORDS.get((m["dcount"] or "").lower())
            plural = m["decade"].lower().endswith("s")
            value, unit = Decimal(10 * (count or 1)), "~" if plural and not count else "yr"
        elif m["frac"]:  # a third ≈ 33%, two thirds ≈ 67%, a quarter = 25%, three quarters = 75%
            frac = m["frac"].lower()
            plural = frac.endswith("s")
            value = Decimal((67 if plural else 33) if "third" in frac else (75 if plural else 25))
        elif m["half"]:
            value = Decimal(50)
        else:
            word = m["times"].lower()
            value, unit = Decimal(next(v for k, v in _TIMES.items() if word.startswith(k))), "x"
        found.append(_Num(value, unit, "", m.start(), m.end()))
    return found


# "6 of 8 semesters", "3 of the 5 services": a pair like a range or "3.9/4.0"
_OF_GAP_RE = re.compile(r"\s+of\s+(?:the\s+|all\s+)?", re.IGNORECASE)
# What joins the two ends of a range: "to" / "→" / "–", also with a filler around it ("from 25 min
# down to 6 min", "to just 260 ms", "from 25 min, to 6 min"). The Fact Bank pairs plain gaps only;
# :func:`_audit_scan` pairs these too.
_RANGE_JOIN = (
    r"\s*,?\s*(?:(?:down|up|all\s+the\s+way(?:\s+(?:down|up))?)\s+)?(?:to|–|—|-|→|->)"
    r"(?:\s+(?:just|only|about|around|roughly|nearly|under|below|less\s+than|a\s+mere))?\s*"
)
# The gaps of a real range ("from 420 ms to 260 ms", "4,200 → 18,000", "6 of 8"); "38% and 60%"
# is a list, not a range.
_SPAN_GAP_RE = re.compile(rf"{_RANGE_JOIN}|\s+of\s+(?:the\s+|all\s+)?", re.IGNORECASE)


# The gaps of a range ("from 3 days to 4 hours", "from 28 down to 9 minutes"); never "of"
_RANGE_GAP_RE = re.compile(_RANGE_JOIN, re.IGNORECASE)


# A bound in front of a number is part of the claim: "under 6 min" is not "6 min". Three classes.
# A line's bound of the fact's class passes ("under 6 minutes" from "< 6 min"), a line without one
# always passes; over a bare fact number "<" / ">" inflate it (a violation) while "~" only hedges
# and "over" / "up to" usually mean "across" (warnings); two different classes are a violation.
_BOUND_CLASS = {
    **dict.fromkeys(
        ("under", "below", "less than", "fewer than", "at most", "no more than", "up to"), "<"
    ),
    **dict.fromkeys(("<", "<=", "≤", "sub-"), "<"),
    **dict.fromkeys(("nearly", "almost", "about", "around", "roughly", "approximately"), "~"),
    **dict.fromkeys(("approx", "approx.", "~", "≈"), "~"),
    **dict.fromkeys(("over", "above", "more than", "at least", ">", ">=", "≥"), ">"),
}
_BOUND_RE = re.compile(
    r"(?:\b(?P<word>under|below|(?:less|fewer|no\s+more|more)\s+than|at\s+(?:most|least)|up\s+to"
    r"|nearly|almost|about|around|roughly|approximately|approx\.?|over|above)\s+"
    r"|(?P<sym>[<≤~≈>≥]=?)\s*|\b(?P<sub>sub-))$",
    re.IGNORECASE,
)
# Prepositions that only maybe bound: "tests over 50,000 schedules", "over 6 months"
_AMBIGUOUS_BOUNDS = frozenset({"over", "up to"})
# "from 4,200 up to 18,000": "up to" joins a range, it is no bound
_RANGE_UP_RE = re.compile(r"\s*,?\s*(?:all\s+the\s+way\s+)?", re.IGNORECASE)
# The Fact Bank cannot read "sub-200 ms"; :func:`_audit_scan` blanks "sub-" (it is "< 200 ms")
_SUB_RE = re.compile(r"\bsub[-\u2010-\u2015\u2212\ufe63](?=\d)", re.IGNORECASE)
# The bound check reads every dash as "-" ("18,000–plus", "sub‑200 ms") and the full-width "＋"
# as "+"; one character each, so the offsets stay
_DASH_FOLD = str.maketrans(
    {**dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe63", "-"), "\uff0b": "+"}
)
# "18,000-plus TPS" / "18,000 - plus" / "18,000 -plus" is "18,000+"
_DASH_PLUS_RE = re.compile(r"\s*-\s*plus\b", re.IGNORECASE)
# "plus" at most three words after a number: maybe "+", maybe "and" ("50,000 plus randomized
# schedules", "18,000 TPS plus", "45% plus redesigned …"): an ambiguous bound, like "over"
_SPACE_PLUS_RE = re.compile(r"(?:\s+[\w%/'-]+){0,2}?\s+plus\b", re.IGNORECASE)


# "4 plus ordering bugs" / "18,000-plus TPS": the counted noun is the word after "plus", so
# :func:`_audit_scan` blanks it (the bound check still reads it from the line itself)
_PLUS_WORD_RE = re.compile(
    r"(?:(?<=\d)|(?<=\d%)|(?<=\d[kmb]))(?:\s*[-\u2010-\u2015\u2212\ufe63]\s*|\s+)plus\b",
    re.IGNORECASE,
)


def _fold_dashes(text: str) -> str:
    """``text`` with every dash as "-" (same length)."""
    return text.translate(_DASH_FOLD)


def _bound(text: str, num: _Num, prev_end: int | None = None) -> tuple[str, int]:
    """The bound class right before ``num`` ("<" for "under 6 min", "~" for "~18,000", ">" for
    "over 200", "200+" or "6+ min") and where it starts; ``("", num.start)`` without one.
    ``prev_end`` is the end of the number before (so the "up to" of "from 4,200 up to 18,000" is
    no bound)."""
    if num.unit in ("~", "rank"):
        return "", num.start
    text = _fold_dashes(text)
    m = _BOUND_RE.search(text, 0, num.start)
    if m is None:
        return (">", num.start) if _plus(text, num) else ("", num.start)
    word = _squash(m["word"] or m["sym"] or m["sub"])
    if (
        word == "up to"
        and prev_end is not None
        and _RANGE_UP_RE.fullmatch(text, prev_end, m.start())
    ):
        return "", num.start
    return _BOUND_CLASS[word], m.start()


def _plus(text: str, num: _Num) -> str:
    """ "+" for "200+" / "6+ min" / "18,000+TPS" / "18,000-plus" (any dash, spaces around it),
    "plus" for the ambiguous "18,000 plus TPS" / "18,000 TPS plus", "" otherwise. ``text`` has
    its dashes folded (:func:`_fold_dashes`)."""
    if (
        "+" in text[num.start : num.end]
        or text.startswith("+", num.end)
        or _DASH_PLUS_RE.match(text, num.end)
    ):
        return "+"
    return "plus" if _SPACE_PLUS_RE.match(text, num.end) else ""


def _bound_end(text: str, num: _Num) -> int:
    """Where ``num`` ends with its "+" / "-plus" / " plus" suffix ("18,000+TPS", "18,000-plus"),
    if any."""
    text = _fold_dashes(text)
    if text.startswith("+", num.end):
        return num.end + 1
    m = _DASH_PLUS_RE.match(text, num.end) or _SPACE_PLUS_RE.match(text, num.end)
    return m.end() if m else num.end


def _bounds(text: str, scan: _Scan) -> list[tuple[str, int]]:
    """:func:`_bound` of every number of ``scan``."""
    ends = [None, *(n.end for n in scan.numbers)][: len(scan.numbers)]
    return [_bound(text, n, prev) for n, prev in zip(scan.numbers, ends, strict=True)]


def _measured(num: _Num) -> bool:
    """A measurement (time, size, money …), not a percentage, a multiple or a bare count."""
    return bool(num.currency or num.unit) and num.unit not in ("%", "x", "~", "rank")


def _audit_scan(text: str) -> _Scan:
    """:func:`fact_bank._scan` plus the spelled-out quantities of :data:`_EXTRA_NUM_RE`, the
    "N of M" pairs and the ranges of two different units ("from 3 days to 4 hours").

    Spelled-out quantities win where they overlap a Fact Bank number: "two decades" is 20
    years, not 2.
    """
    text = _SUB_RE.sub(lambda m: " " * len(m.group()), text)  # "sub-200 ms": same offsets
    text = _PLUS_WORD_RE.sub(lambda m: " " * len(m.group()), text)
    scan = _scan(text)
    numbered = {(n.start, n.end) for n in scan.numbers}
    dated = [span for span in scan.spans if span not in numbered]
    extra = _extra_numbers(_mask(text, dated))
    if extra:
        taken = [(n.start, n.end) for n in extra]
        kept = [n for n in scan.numbers if not _overlaps(n.start, n.end, taken)]
        scan = _Scan(
            numbers=sorted([*kept, *extra], key=lambda n: n.start),
            dates=scan.dates,
            spans=sorted([*dated, *((n.start, n.end) for n in kept), *taken]),
            pairs=[(a, b) for a, b in scan.pairs if a in kept and b in kept],
        )
    return _more_pairs(text, scan)


def _more_pairs(text: str, scan: _Scan) -> _Scan:
    """``scan`` plus the pairs the Fact Bank does not make: "6 of 8", a range of two units
    ("from 3 days to 4 hours") and a range with a filler word ("from 28 down to 9 minutes",
    "from 4,200 up to 18,000 TPS"). The first end of a filler range gets the unit and the
    counted noun of the second, as the Fact Bank does for "28 to 9 minutes"."""
    index = {id(n): i for i, n in enumerate(scan.numbers)}
    pairs = [(index[id(a)], index[id(b)]) for a, b in scan.pairs]
    taken = {i for pair in pairs for i in pair}
    numbers = list(scan.numbers)
    for i in range(len(numbers) - 1):
        a, b = numbers[i], numbers[i + 1]
        gap = text[a.end : b.start]
        if i in taken:
            continue
        joined = _RANGE_GAP_RE.fullmatch(gap) is not None
        if joined and not a.unit and b.unit in _PROPAGATED_UNITS and a.currency == b.currency:
            a = replace(a, unit=b.unit)
        same_unit = (a.unit, a.currency) == (b.unit, b.currency)
        if same_unit and _OF_GAP_RE.fullmatch(gap):
            pairs.append((i, i + 1))
        elif joined and same_unit and a.unit not in ("~", "rank"):
            filler = {_lemma(w) for w in re.findall(r"[A-Za-z]+", gap)}
            after = tuple(w for w in a.after if w not in filler) or b.after
            before = tuple(w for w in b.before if w not in filler)
            numbers[i], numbers[i + 1] = replace(a, after=after), replace(b, before=before)
            pairs.append((i, i + 1))
        elif joined and not same_unit and _measured(a) and _measured(b):
            # "from 3 days to 4 hours", "25 min → 260 ms": a range of two measurements
            pairs.append((i, i + 1))
    if len(pairs) == len(scan.pairs):
        return scan
    return _Scan(
        numbers=numbers,
        dates=scan.dates,
        spans=scan.spans,
        pairs=[(numbers[i], numbers[j]) for i, j in sorted(pairs)],
    )


def _same(a: _Num, b: _Num) -> bool:
    return (a.value, a.unit, a.currency) == (b.value, b.unit, b.currency)


def _gap_kind(gap: str) -> str:
    """How a pair is joined: a ratio ("3.9/4.0"), "6 of 8", or a range ("420 ms → 260 ms")."""
    if gap.strip() == "/":
        return "/"
    return "of" if _OF_GAP_RE.fullmatch(gap) else "range"


def _context_words(segment: str) -> list[str]:
    return [
        _lemma(w)
        for w, _, _ in _words(segment)
        if w not in GENERIC_WORDS and w not in _WINDOW_STOPS and any(c.isalpha() for c in w)
    ]


def _roles(text: str, scan: _Scan) -> list[frozenset[str]]:
    """The words right next to each number, up to the neighbouring number, date or clause end.

    Unlike the Fact Bank's counted-noun window this stops at a digit number too, so in
    "GPA 3.9/4.0" only 3.9 is next to "GPA" (4.0 is the scale it is measured on).
    """
    roles: list[frozenset[str]] = []
    for num in scan.numbers:
        prev_end = max((e for _, e in scan.spans if e <= num.start), default=0)
        next_start = min((s for s, _ in scan.spans if s >= num.end), default=len(text))
        stops = [m.end() for m in _CLAUSE_END_RE.finditer(text, 0, num.start)]
        after = _CLAUSE_END_RE.search(text, num.end)
        left = max(prev_end, stops[-1] if stops else 0)
        right = min(next_start, after.start() if after else len(text))
        words = _context_words(text[left : num.start])[-3:] + _context_words(text[num.end : right])
        roles.append(frozenset(words[:6]))
    return roles


_NEIGHBOURS = 2  # words on each side that say what a number is about
# Function words never say what a number is about; verbs ("led", "mentored") do.
_FUNCTION_TEXT = """
    a an the and or but nor for with without across over under from to in on of by as at via
    into onto through while after before during within including plus also then this that
    these those each every all both our my its their his her your i we it they them he she
    you since until when where which who whom whose upon among around about alongside between
    against per toward towards throughout along currently later again now other more most
    many some such any no not only than so if is are was were be been being has have had do
    does did up out off down
    """
_FUNCTION_WORDS = frozenset(_FUNCTION_TEXT.split())
# A sentence break or a joined clause ("…, and reduced pages 45%", "while leading …") ends a
# number's neighbourhood; a comma or a parenthesis does not ("(11 in the two prior quarters, 0
# since)").
_SENTENCE_STOP_RE = re.compile(r"[;:!?\[\]→]|[.](?=\s|$)")
_NEAR_END_RE = re.compile(
    rf"{_SENTENCE_STOP_RE.pattern}|\b(?:and|but|while|whereas)\b", re.IGNORECASE
)


def _near_words(segment: str) -> list[str]:
    return [
        _stem(_lemma(w))
        for w, _, _ in _words(segment)
        if w not in _FUNCTION_WORDS and any(c.isalpha() for c in w)
    ]


def _neighbours(text: str, scan: _Scan, *, line: bool = False) -> list[frozenset[str]]:
    """The nearest words on each side of every number (stopping at the neighbouring number or
    date and at a sentence break): "*led* a 6-*engineer squad*", "*mentored* 4 *engineers*".

    Two numbers of one fact are told apart by them, so a line that swaps them ("led a
    4-engineer squad and mentored 6 engineers") is caught. For a ``line`` (not a fact) the
    window also skips the noun the previous number counts ("across 14 *services* (11 in …)").
    """
    out: list[frozenset[str]] = []
    ends = {n.end: n for n in scan.numbers}
    for num in scan.numbers:
        prev_end = max((e for _, e in scan.spans if e <= num.start), default=0)
        next_start = min((s for s, _ in scan.spans if s >= num.end), default=len(text))
        stops = [m.end() for m in _NEAR_END_RE.finditer(text, 0, num.start)]
        after = _NEAR_END_RE.search(text, num.end)
        left = max(prev_end, stops[-1] if stops else 0)
        right = min(next_start, after.start() if after else len(text))
        words = _near_words(text[left : num.start])
        prev = ends.get(left) if line else None
        if prev is not None:  # "14 *services* (11 in …)": the noun 14 counts is not 11's
            counted = {_stem(w) for w in prev.after}
            while words and words[0] in counted:
                words.pop(0)
        before = words[-_NEIGHBOURS:]
        behind = _near_words(text[num.end : right])[:_NEIGHBOURS]
        out.append(frozenset([*before, *behind]))
    return out


_LIST_GAP_RE = re.compile(r"\s*(?:and|or)\s*", re.IGNORECASE)
_RESPECTIVELY_RE = re.compile(r"\brespectively\b|分别", re.IGNORECASE)
_LIST_SPLIT_RE = re.compile(r"\s*,\s*(?:and\s+)?|\s+(?:and|&)\s+|\s*/\s*|、|和|与|及")


def _respective(text: str, scan: _Scan, near: list[frozenset[str]]) -> list[frozenset[str]]:
    """``near`` with the numbers of a "respectively" list paired with their items in order:
    in "cut pages and p99 latency by 38% and 45% respectively" 38% is about pages."""
    out = list(near)
    for m in _RESPECTIVELY_RE.finditer(text):
        stops = [s.end() for s in _SENTENCE_STOP_RE.finditer(text, 0, m.start())]
        start = stops[-1] if stops else 0
        listed = [i for i, n in enumerate(scan.numbers) if start <= n.start < m.start()]
        if len(listed) < 2:
            continue
        head = text[start : scan.numbers[listed[0]].start]
        items = [w for part in _LIST_SPLIT_RE.split(head) if (w := frozenset(_near_words(part)))]
        if len(items) >= len(listed):
            for i, words in zip(listed, items[-len(listed) :], strict=True):
                out[i] = words
    return out


# "a 40-engineer organization": the number counts engineers, but the phrase is about the org
_COMPOUND_RE = re.compile(r"-([^\W\d_]+)\s+([^\W\d_]+)")


def _stem(word: str) -> str:
    """Crude stem for the "word not in source" warnings ("reduced" ~ "reducing")."""
    w = word
    for suffix in ("ing", "ed", "es", "ly", "s"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            w = w[: -len(suffix)]
            break
    return w.rstrip("e") if len(w) > 3 else w


# Leadership words next to a head count: "led 40 engineers" needs a fact that led 40 people.
_LEAD_STEMS = frozenset(
    {"led", "lead", "leader", "manag", "mentor", "supervis", "oversaw", "coach", "direct", "head"}
    | {"ran", "run", "hir", "hire", "grew", "grow", "grown", "recruit", "assembl"}
)
# Building or scaling a *team* of 40 is a team-size claim too ("built a team of 40 engineers",
# "scaled the team to 40 engineers"); building a service for 40 engineers is not.
_TEAM_LEAD_STEMS = frozenset({"built", "build", "rebuilt", "rebuild", "scal"})
_TEAM_STEMS = frozenset({"team", "squad"})
_LEAD_ZH = ("带领", "管理", "指导", "领导")
_PEOPLE_TEXT = """
    engineer developer people person report direct member intern student staff hire employee
    contractor team squad org organization organisation group designer scientist analyst
    """
_PEOPLE_STEMS = frozenset(_stem(_lemma(w)) for w in _PEOPLE_TEXT.split())
_PEOPLE_ZH = ("人", "名", "位", "工程师", "成员", "团队")
# "Orchestrating" is as ordinary as the listed "orchestrated"
_OPENER_STEMS = frozenset(_stem(_lemma(w)) for w in _OPENER_WORDS | GENERIC_WORDS)


def _is_lead(words: Iterable[str]) -> bool:
    found = set(words)
    if found & _TEAM_LEAD_STEMS and found & _TEAM_STEMS:
        return True
    if "staff" in found and (found - {"staff"}) & _PEOPLE_STEMS:
        return True  # "staffed a 40-engineer group"; "supported 40 staff" leads nobody
    return any(
        w in _LEAD_STEMS
        or w.startswith(("lead", "manag", "mentor", "supervis"))
        or any(z in w for z in _LEAD_ZH)
        for w in found
    )


def _has_people(words: Iterable[str]) -> bool:
    return any(
        w in _PEOPLE_STEMS or (not w.isascii() and any(z in w for z in _PEOPLE_ZH)) for w in words
    )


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
    spans = _audit_scan(text).spans
    return {
        _lemma(w)
        for w, s, e in _words(text)
        if w not in GENERIC_WORDS and any(c.isalpha() for c in w) and not _overlaps(s, e, spans)
    }


def _keys(text: str) -> set[str]:
    """What a line and a fact can have in common: content words, numbers, dates, terms."""
    scan = _audit_scan(text)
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
        self.origin: list[int] = []  # per number, the index of the text (fact) it comes from
        self.neighbours: list[frozenset[str]] = []  # per number, see _neighbours
        self.shown: list[str] = []  # per number, as written ("6-engineer squad" → "6")
        self.heads: list[str | None] = []  # per number, the noun a "40-engineer *org*" is about
        self.pairs: list[tuple[_Num, _Num]] = []
        self.ranges: list[tuple[_Num, _Num]] = []  # pairs that are ranges ("420 ms → 260 ms")
        self.sequences: list[list[_Num]] = []  # the numbers of each text, in reading order
        self.pair_texts: list[str] = []  # how each pair is written in its fact
        self.pair_gaps: list[str] = []  # what joins each pair ("/", " of ", " → ")
        # id(number) → its pair as written ("4,200 to 18,000")
        self.pair_shown: dict[int, str] = {}
        # "3.9/4.0", "6 of 8": (numerator, scale, the numerator's role words, the source text)
        self.ratios: list[tuple[_Num, _Num, frozenset[str], str]] = []
        self.dates: set[str] = set()
        self.bounds: list[str] = []  # per number, its bound class (see _bound)
        self.bound_shown: list[str] = []  # per number, as written with its bound ("< 6 min")
        for index, text in enumerate((*texts, *extra)):
            scan = _audit_scan(text)
            self.numbers.extend(scan.numbers)
            for n, (bound, start) in zip(scan.numbers, _bounds(text, scan), strict=True):
                self.bounds.append(bound)
                self.bound_shown.append(text[start : _bound_end(text, n)].strip())
            self.origin.extend(index for _ in scan.numbers)
            self.sequences.append(scan.numbers)
            near = dict(zip((n.start for n in scan.numbers), _neighbours(text, scan), strict=True))
            for a, b in scan.pairs:  # both ends of "4,200 → 18,000 TPS" describe one quantity
                near[a.start] = near[b.start] = near[a.start] | near[b.start]
            self.neighbours.extend(near[n.start] for n in scan.numbers)
            self.shown.extend(text[n.start : n.end].strip() for n in scan.numbers)
            for n in scan.numbers:
                compound = _COMPOUND_RE.match(text, n.end)
                self.heads.append(_lemma(_norm_word(compound[2])) if compound else None)
            self.pairs.extend(scan.pairs)
            self.ranges.extend(
                (a, b)
                for a, b in scan.pairs
                if not _OF_GAP_RE.fullmatch(text[a.end : b.start])
                and (a.unit, a.currency) == (b.unit, b.currency)  # no % from "3 days → 4 hours"
            )
            self.pair_texts.extend(text[a.start : b.end] for a, b in scan.pairs)
            self.pair_gaps.extend(text[a.end : b.start] for a, b in scan.pairs)
            for a, b in scan.pairs:
                self.pair_shown[id(a)] = self.pair_shown[id(b)] = text[a.start : b.end]
            self.dates.update(scan.dates)
            roles = dict(zip((n.start for n in scan.numbers), _roles(text, scan), strict=True))
            self.ratios.extend(
                (a, b, roles[a.start], text[a.start : b.end])
                for a, b in scan.pairs
                if text[a.end : b.start].strip() == "/"
                or _OF_GAP_RE.fullmatch(text[a.end : b.start])
            )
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
    def has_bound(self, num: _Num, bound: str) -> bool:
        """Whether a source number of ``num``'s value has a bound of class ``bound``."""
        return any(
            _same(src, num) and self.bounds[i] == bound for i, src in enumerate(self.numbers)
        )

    def bare(self, num: _Num) -> bool:
        """Whether a source number of ``num``'s value has no bound at all ("6 min")."""
        return self.has_bound(num, "")

    def written(self, num: _Num) -> list[str]:
        """The source numbers of ``num``'s value as written, with their bounds ("< 6 min")."""
        return [self.bound_shown[i] for i, src in enumerate(self.numbers) if _same(src, num)]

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
        """``4.3x`` from "4,200 → 18,000", ``60%`` from "480 ms to 190 ms" (same rounding).

        A whole multiple is never rounded up: 420 ms → 260 ms is 1.6x, not "twice" / "2x".
        """
        places = _decimals(num.value)
        quantum = Decimal(1).scaleb(-places)
        for a, b in self.ranges:
            if a.value <= 0 or b.value <= 0:
                continue
            if num.unit == "x":
                value = max(a.value, b.value) / min(a.value, b.value)
                if not places and value < num.value:
                    continue
            else:
                value = abs(b.value - a.value) / a.value * 100
            if value.quantize(quantum, rounding=ROUND_HALF_UP) == num.value:
                return True
        return False

    def has_range(self, a: _Num, b: _Num) -> bool:
        """Whether both ends of the line's range ``a → b`` come from one fact, in that order.

        "from 11 to 0" may retell "11 in the two prior quarters, 0 since"; "from 480 ms to
        260 ms" may not join "480 ms → 190 ms" and "420 ms → 260 ms" of two facts.
        """
        if any(_same(s1, a) and _same(s2, b) for s1, s2 in self.pairs):
            return True
        for numbers in self.sequences:
            firsts = [i for i, n in enumerate(numbers) if _same(n, a)]
            if firsts and any(_same(n, b) for n in numbers[firsts[0] + 1 :]):
                return True
        return False

    def better_match(
        self,
        num: _Num,
        near: frozenset[str],
        line: Sequence[tuple[_Num, frozenset[str]]] = (),
    ) -> int | None:
        """Index of another source number that the words around ``num`` describe better.

        ``near`` are the line's words next to ``num``. The answer is a number whose own
        neighbours share more of them than any source number of ``num``'s value does — at least
        two, or one when no source number of that value shares any ("mentored 40 engineers"
        when the fact says "mentored 4 engineers … a 40-engineer organization"). Rivals are the
        numbers of the same unit, and the numbers of any unit from another cited fact ("failover
        recovery time by 45%" when the 45% is pages and the recovery time is "25 min → 6 min");
        the other numbers of ``num``'s own fact keep their units ("from 420 ms to 260 ms (38%)").
        A rival of another unit needs two shared words. ``line`` are the line's other numbers
        with their words: a rival the line also uses counts only when that copy sits where
        ``num`` belongs (a swap), not when it is in its own place too.
        """
        if not near:
            return None
        same = [i for i, src in enumerate(self.numbers) if _same(src, num)]
        if not same:
            return None
        best_same = max(len(near & self.neighbours[i]) for i in same)
        chosen = [self.numbers[i] for i in same]
        partners = {
            id(x) for a, b in self.pairs if any(c is a or c is b for c in chosen) for x in (a, b)
        }
        own = {self.origin[i] for i in same}
        mine = frozenset().union(*(self.neighbours[i] for i in same))
        # "incidents across 14 *services*": it still counts what the fact's 14 counts
        counted = bool(num.after) and any(self.numbers[i].after == num.after for i in same)

        def counts(i: int, score: int) -> bool:
            src = self.numbers[i]
            if _same(src, num) or id(src) in partners:  # the other end of its own range
                return False
            if counted and src.after != num.after:
                return False
            alike = (src.unit, src.currency) == (num.unit, num.currency)
            if not alike and (self.origin[i] in own or score < _NEIGHBOURS):
                return False
            if score <= best_same or not (score >= _NEIGHBOURS or not best_same):
                return False
            # the line uses the rival too, in its own place: no swap
            return not any(
                len(words & self.neighbours[i]) > len(words & mine)
                for m, words in line
                if _same(m, src)
            )

        rivals = [
            (score, i)
            for i in range(len(self.numbers))
            if counts(i, score := len(near & self.neighbours[i]))
        ]
        if not rivals:
            return None
        measured = bool(num.unit or num.currency)

        def rank(rival: tuple[int, int]) -> tuple[int, bool, bool]:
            # a written number before a spelled-out one ("0", not the "two" of "two quarters"),
            # a measurement for a measurement ("25 min", not the "3" of "3-region")
            src = self.numbers[rival[1]]
            digits = any(c.isdigit() for c in self.shown[rival[1]])
            return rival[0], digits, bool(src.unit or src.currency) == measured

        return max(rivals, key=rank)[1]

    def shown_at(self, index: int) -> str:
        """Source number ``index`` as written, with the other end of its pair ("4,200 to 18,000
        TPS")."""
        return self.pair_shown.get(id(self.numbers[index]), self.shown[index])

    def leads(self, num: _Num) -> bool:
        """Whether a source number of ``num``'s value is next to a leadership word ("*led* a
        6-engineer squad", "*mentored* 4 engineers")."""
        return any(
            _is_lead(self.neighbours[i]) for i, src in enumerate(self.numbers) if _same(src, num)
        )

    def compound_heads(self, num: _Num) -> list[str]:
        """For a bare count: the nouns its source numbers are part of ("40-engineer *org*").

        Empty when one of the source numbers is a plain count ("40 engineers").
        """
        if num.unit or num.currency:
            return []
        heads = [self.heads[i] for i, src in enumerate(self.numbers) if _same(src, num)]
        if not heads or any(h is None for h in heads):
            return []
        return [h for h in dict.fromkeys(heads) if h]

    def rearranged(self, a: _Num, b: _Num, gap: str) -> str | None:
        """The source pair (as written) that the line pair ``a → b`` reorders or recombines.

        "GPA 4.0/4.0" from "GPA 3.9/4.0", "from 260 ms to 420 ms" from "420 ms → 260 ms": each
        number exists in the source, but not in that position. ``gap`` is what joins the line
        pair; the fact shown is the pair written the same way that shares an end ("4 of 8"
        shows "6 of 8", not "3.9/4.0").
        """
        if any(_same(s1, a) and _same(s2, b) for s1, s2 in self.pairs):
            return None
        if not any(_same(s2, a) or _same(s1, b) for s1, s2 in self.pairs):
            return None
        kind = _gap_kind(gap)

        def rank(index: int) -> tuple[bool, bool, bool]:
            s1, s2 = self.pairs[index]
            same_kind = _gap_kind(self.pair_gaps[index]) == kind
            shares = _same(s1, a) or _same(s2, b) or _same(s2, a) or _same(s1, b)
            return (same_kind and shares, _same(s2, a) or _same(s1, b), same_kind)

        return self.pair_texts[max(range(len(self.pairs)), key=rank)]

    def only_as_scale(self, num: _Num) -> list[tuple[_Num, frozenset[str], str]]:
        """The ratios whose second number ("4.0" of "3.9/4.0") is the only source of ``num``."""
        same = [src for src in self.numbers if _same(src, num)]
        found = [(a, ctx, shown) for a, b, ctx, shown in self.ratios if any(b is s for s in same)]
        scales = {id(b) for _, b, _, _ in self.ratios}
        return found if same and all(id(s) in scales for s in same) else []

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


@dataclass
class _FirstWords:
    """What the first-word check found in one line: starts of the first words taken as names,
    the doubtful ones ("Boeing") and the words the master only has inside a longer name."""

    names: set[int] = field(default_factory=set)
    doubts: list[str] = field(default_factory=list)
    parts: list[tuple[str, str]] = field(default_factory=list)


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
        self.name_parts = self._name_parts()
        self.lower_words = self._lower_words()
        self.lower_stems = {_stem(_lemma(w)) for w in self.lower_words}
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

    def _name_parts(self) -> dict[str, str]:
        """``word → name`` for the capitalised words of :meth:`_proper_words` that the master
        and the draft only write inside a longer name ("Professional" of "Distributed Systems
        Professional Certificate", "Cloud" of "Contoso Cloud"): opening a line, such a word
        may be an ordinary word."""
        texts = [f.text for f in self.bank.facts.values()]
        texts += [b.text for b in self.tailored.summary]
        for section in self.tailored.sections:
            texts += [b.text for e in section.entries for b in e.bullets]
            texts += [b.text for b in section.items]
        alone: set[str] = set()
        parts: dict[str, str] = {}
        for text in texts:
            for phrase in _phrases(text):
                words = [_norm_word(p.text) for p in phrase.pieces if p.capital and not p.generic]
                if len(phrase.pieces) == 1:
                    alone.update(words)
                else:
                    for word in words:
                        parts.setdefault(word, phrase.text)
        for entry in self.bank.entries.values():
            for text in (entry.title, entry.org):
                words = [_norm_word(p.text) for p in _iter_pieces(text) if p.capital]
                if len(words) == 1:
                    alone.update(words)
                else:
                    for word in words:
                        parts.setdefault(word, text)
        return {w: name for w, name in parts.items() if w not in alone}

    def _lower_words(self) -> set[str]:
        """Words the master writes in lower case: ordinary words, not names.

        Only the master counts: a draft that writes "globex" somewhere must not turn its
        "Globex alum …" into an ordinary word.
        """
        words: set[str] = set()
        for text in (f.text for f in self.bank.facts.values()):
            for m in _WORD_RE.finditer(text):
                if m.group()[0].islower():
                    words.update(w for w, _, _ in _words(m.group()))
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
        scan = _audit_scan(text)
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
        self.check_bounds(location, text, scan, source=source, ids=ids, bad=bad)
        self.check_number_roles(location, text, scan, source=source, ids=ids, bad=bad)
        bad_dates = [d for d in scan.dates if not source.has_date(d)]
        if bad_dates:
            self.add(
                "date_not_in_source",
                location,
                f"日期{_quote(dict.fromkeys(bad_dates))}在引用的事实和条目里找不到"
                f"（{source.describe_dates()}）。改回原日期，或删掉。",
                ids,
            )

    def check_bounds(
        self,
        location: str,
        text: str,
        scan: _Scan,
        *,
        source: _Source,
        ids: Sequence[str],
        bad: Sequence[_Num],
    ) -> None:
        """A bound that says more than the fact: "under 6 min" / "more than 18,000" / "200+" from
        a bare "6 min" / "18,000" / "200", or another class than the fact's ("over 18,000" from
        "~18,000"). Over a bare fact, "~" (nearly, about …) and "over" / "up to" only warn; the
        fact's own class, or no bound, passes."""
        shown: list[str] = []
        facts: list[str] = []
        for num, (bound, start) in zip(scan.numbers, _bounds(text, scan), strict=True):
            if not bound or num in bad or source.has_bound(num, bound):
                continue
            written = text[start : _bound_end(text, num)].strip()
            word = _squash(_fold_dashes(text[start : num.start]))
            fact = "」或「".join(dict.fromkeys(source.written(num)))
            ambiguous = word in _AMBIGUOUS_BOUNDS or (
                start == num.start and _plus(_fold_dashes(text), num) == "plus"
            )
            if source.bare(num) and ambiguous:
                value = text[num.start : num.end]
                self.warnings.append(
                    f"{location}：「{written}」可能被读成「超过 / 最多 {value}」；"
                    f"事实写的是「{fact}」，如果不是这个意思就按事实原样写。"
                )
            elif source.bare(num) and bound == "~":
                self.warnings.append(
                    f"{location}：「{written}」是约数的说法，事实写的是「{fact}」。不算违规；"
                    "事实是确数时，可以按事实原样写。"
                )
            else:
                shown.append(written)
                facts.extend(source.written(num))
        if shown:
            self.add(
                "number_not_in_source",
                location,
                f"{_quote(dict.fromkeys(shown))}的限定词和事实对不上（事实里写的是"
                f"{_quote(dict.fromkeys(facts))}）：under / nearly / over / 200+ / 200-plus 这类"
                "写法会把数字变成另一种说法。用事实里同一类的限定词，或去掉限定词。",
                ids,
            )

    def check_number_roles(
        self,
        location: str,
        text: str,
        scan: _Scan,
        *,
        source: _Source,
        ids: Sequence[str],
        bad: Sequence[_Num],
    ) -> None:
        """Numbers that exist in the source but in another role: "GPA 4.0" from "GPA 3.9/4.0",
        a range whose ends come from two facts, two numbers of one fact swapped."""
        unsupported = {n.start for n in bad}
        paired: set[int] = set()
        swapped: list[str] = []
        mixed: list[str] = []
        near = _respective(text, scan, _neighbours(text, scan, line=True))
        at = {n.start: i for i, n in enumerate(scan.numbers)}
        line = list(zip(scan.numbers, near, strict=True))

        def others(*nums: _Num) -> list[tuple[_Num, frozenset[str]]]:
            return [(m, w) for m, w in line if all(m is not n for n in nums)]

        for a, b in scan.pairs:
            if a.start in unsupported or b.start in unsupported:
                paired.update((a.start, b.start))
                continue  # already reported as a number the facts do not have
            gap = text[a.end : b.start]
            shown = text[a.start : b.end]
            clash = source.rearranged(a, b, gap)
            if clash is not None:
                swapped.append(f"「{shown}」（事实：「{clash}」）")
            elif _LIST_GAP_RE.fullmatch(gap):
                continue  # "38% and 45%": a list, each number is checked on its own
            elif _SPAN_GAP_RE.fullmatch(gap) and not source.has_range(a, b):
                mixed.append(f"「{shown}」")
            elif (
                rival := source.better_match(a, near[at[a.start]] | near[at[b.start]], others(a, b))
            ) is not None:
                # both ends exist as a pair, but the words around it are another fact's
                swapped.append(f"「{shown}」（事实里这个位置的数字是「{source.shown_at(rival)}」）")
            paired.update((a.start, b.start))
        roles = _roles(text, scan)
        moved = [
            found
            for num, role, words in zip(scan.numbers, roles, near, strict=True)
            if num.start not in paired and num.start not in unsupported
            for found in [self._moved(location, text, scan, num, role, words, source, others(num))]
            if found
        ]
        if mixed:
            self.add(
                "number_not_in_source",
                location,
                f"范围{'、'.join(mixed)}的两端不来自同一条事实里的同一组数字：每个数都有出处，"
                "但拼在一起就成了事实里没有的变化。按某一条事实原样写这组数字，或分开写。",
                ids,
            )
        if swapped or moved:
            self.add(
                "number_not_in_source",
                location,
                f"数字{'、'.join([*swapped, *moved])}在事实里有，但说的是另一件事："
                "数字被换了位置，或挪到了别的说法旁边（例如把「3.9/4.0」的 4.0 当成 GPA、"
                "把「带 6 人小组、指导 4 人」写成「指导 6 人」）。按事实原样写，或删掉这个数字。",
                ids,
            )

    def _moved(  # noqa: PLR0917 - one number with everything known about it
        self,
        location: str,
        text: str,
        scan: _Scan,
        num: _Num,
        role: frozenset[str],
        words: frozenset[str],
        source: _Source,
        line: Sequence[tuple[_Num, frozenset[str]]],
    ) -> str | None:
        """How the line misplaces ``num`` (for the violation), or None; doubts become warnings.

        The scale of a ratio used as a value ("4.0 GPA" from "3.9/4.0"), a number next to the
        words of another number of the facts ("mentored 6" when the fact mentored 4), a count
        that the facts only use inside "a 40-engineer organization" (a warning).
        """
        shown = text[num.start : num.end].strip()
        ratios = source.only_as_scale(num)
        if ratios and not any(_same(m, a) for m in scan.numbers for a, _, _ in ratios):
            ratio = ratios[0][2]
            if any(role & ctx for _, ctx, _ in ratios):
                return f"「{shown}」（事实：「{ratio}」）"
            self.warnings.append(
                f"{location}：「{shown}」在引用的事实里只作为「{ratio}」的后一个数出现，"
                "请确认这里没有把它当成另一个数字。"
            )
            return None
        rival = source.better_match(num, words, line)
        if rival is not None:
            return f"「{shown}」（事实里这个位置的数字是「{source.shown_at(rival)}」）"
        if (
            not num.unit
            and not num.currency
            and _is_lead(words)
            and _has_people(words)
            and not source.leads(num)
        ):
            return f"「{shown}」（事实里没有带领 / 管理 / 指导 {shown} 人）"
        heads = [h for h in source.compound_heads(num) if h not in _content(text)]
        if heads:
            self.warnings.append(
                f"{location}：「{shown}」在引用的事实里只出现在「{shown}-… {heads[0]}」这样的"
                "说法里（说的是整个组织 / 团队的规模），请确认这里没有把它写成别的数量。"
            )
        return None

    def promoter(
        self,
        terms: Sequence[LexiconMatch],
        source: _Source | None = None,
        first: _FirstWords | None = None,
    ) -> Callable[[_Piece], bool]:
        """Which sentence-initial capitalised words count as names on their own.

        Possessives, lexicon terms and words capitalised mid-sentence on their own somewhere
        always do. With ``source``, so does a first word that is not an ordinary English word
        (see :data:`_OPENER_TEXT`) and appears nowhere in the cited facts (its start goes to
        ``first.names``). Doubts become warnings, not names: a first word with a verb /
        adjective ending the master never writes in lower case ("Boeing", "Notion"), and a word
        the master capitalises only inside a longer name ("Professional" of "… Professional
        Certificate").
        """

        def promote(piece: _Piece) -> bool:
            word = _norm_word(piece.text)
            if piece.possessive or any(
                t.start <= piece.start and piece.end <= t.end for t in terms
            ):
                return True
            part_only = source is not None and word in self.name_parts
            if word in self.proper_words and not part_only:
                return True
            if source is None:
                return False
            kind = self.first_word_kind(piece.text, source)
            if kind == "name":
                if first is not None:
                    first.names.add(piece.start)
                return True
            if first is not None and kind == "doubt":
                first.doubts.append(piece.text)
            elif first is not None and part_only:
                first.parts.append((piece.text, self.name_parts[word]))
            return False

        return promote

    def first_word_kind(self, word: str, source: _Source) -> str:
        """``"name"`` for a capitalised first word that looks like a name the cited facts do
        not have, ``"doubt"`` when only a verb / adjective ending makes it look like a word,
        else ``""``."""
        kinds = {self._name_like(part, source) for part in re.split(r"[-/]", _norm_word(word))}
        return "name" if "name" in kinds else "doubt" if "doubt" in kinds else ""

    def _name_like(self, word: str, source: _Source) -> str:
        if len(word) < 3 or not word.isalpha():  # "An", "At", "Go" are no names
            return ""
        lemma = _lemma(word)
        known = (GENERIC_WORDS, _STYLE_WORDS, _OPENER_WORDS, _ORG_WORDS, _LABEL_WORDS)
        if (
            any(word in words for words in known)
            or lemma in _CLAIM_WORDS
            or word in self.lower_words
            or lemma in self.lower_words
            # "Spearheading" ~ "spearheaded"; never "Optimizely" ~ "optimized"
            or (word.endswith(("ing", "ed")) and _stem(lemma) in self.lower_stems | _OPENER_STEMS)
            or source.knows(word)
        ):
            return ""
        # "Orchestrated", "Collaborative" look like words, but so do "Boeing" and "Notion":
        # only a warning, never cleared silently
        return "doubt" if word.endswith(_WORDLIKE_ENDINGS) else "name"

    def bad_names(
        self, text: str, source: _Source, first: _FirstWords | None = None
    ) -> tuple[list[str], list[str]]:
        """Technologies, companies and proper nouns of ``text`` that ``source`` lacks.

        Returns ``(names, first_words)``: ``first_words`` are the unsupported names that only
        open a sentence (and so may also be an ordinary word the lists do not know). ``first``
        collects the doubtful first words (warnings).

        "sub-" before a number is a bound ("sub-260 ms" is "< 260 ms", checked by
        :meth:`check_numbers`), never a name: it is blanked first, as in :func:`_audit_scan`.
        """
        text = _SUB_RE.sub(lambda m: " " * len(m.group()), text)  # same offsets
        terms = match_terms(text)
        bad = [t.surface for t in terms if not source.has_term(t)]
        first = first if first is not None else _FirstWords()
        first_words: list[str] = []
        for phrase in _phrases(text, promote=self.promoter(terms, source, first)):
            for piece in phrase.pieces:
                covered = any(t.start <= piece.start and piece.end <= t.end for t in terms)
                if piece.candidate and not covered and not source.has_name(piece.text):
                    bad.append(phrase.text)
                    if len(phrase.pieces) == 1 and piece.start in first.names:
                        first_words.append(phrase.text)
                    break
        for word, _, _ in _words(text):
            brand = lowercase_brand(word)
            if brand and brand not in source.canon and word not in source.vocab:
                bad.append(word)
        return _unique_casefold(bad), _unique_casefold(first_words)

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
        for m in _HONOURS_RE.finditer(text):
            grade = re.compile(rf"\b{m['grade'].lower()}\s+hono(?:u)?rs?\b")
            if not any(grade.search(t) for t in source.titles):
                bad.append(m.group())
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
        self.warn_split_sources(location, text, facts)
        first = _FirstWords()
        names, first_words = self.bad_names(text, source, first)
        for word in dict.fromkeys(first.doubts):
            self.warnings.append(
                f"{location}：句首的「{word}」可能是公司名，master 里没有。如果它只是普通单词，"
                "可以不改；如果是公司或产品名，只能照搬引用的事实里的原词。"
            )
        for word, name in dict.fromkeys(first.parts):
            self.warnings.append(
                f"{location}：「{word}」在句首；master 里它只出现在「{name}」这个名字里。"
                "如果这里只是普通单词，可以不改；如果说的是那个名字，引用写着它的事实。"
            )
        if names:
            hint = (
                f"{_quote(first_words)}在句首，母版和引用的事实里都没有这个词：如果它只是普通"
                "英文单词，换一种开头的写法。"
                if first_words
                else ""
            )
            self.add(
                "proper_noun_not_in_source",
                location,
                f"{_quote(names)}没有出现在引用的事实或所属条目的标题里。"
                f"公司、技术、产品和地名只能照搬事实中的原词；换成原词或删掉。{hint}",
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

    def warn_split_sources(self, location: str, text: str, facts: Sequence[Fact]) -> None:
        """Warn when a technology and a number of one clause come from two different facts
        ("Built a Python tool adopted by 9 external repositories" when Python is LedgerLint's
        and the 9 repositories RetryKit's). Only a warning: the facts are both cited. Two facts
        of one project are one piece of work ("a Python tool (410 stars) that found 17 risks");
        two facts of one job are not ("a Java metering service protecting 200+ endpoints" from
        the metering fact and the rate-limiter fact). A line gets one warning."""
        if len(facts) < 2:
            return
        entry_of = {f.id: f.entry_id if f.section == "Projects" else f.id for f in facts}
        singles = [(f.id, _Source([f], [])) for f in facts]
        pairs: list[str] = []
        where: list[str] = []
        for clause in _SUBCLAUSE_RE.split(text):
            numbers = _audit_scan(clause).numbers
            for term in match_terms(clause) if numbers else ():
                term_ids = [i for i, src in singles if src.has_term(term)]
                for num in numbers if term_ids else ():
                    num_ids = [i for i, src in singles if src.has_number(num)]
                    if not num_ids or set(term_ids) & set(num_ids):
                        continue
                    if len({entry_of[i] for i in (*term_ids, *num_ids)}) == 1:
                        continue  # two facts of one project describe one piece of work
                    pairs.append(f"「{term.surface}」和「{clause[num.start : num.end].strip()}」")
                    where.extend((*term_ids, *num_ids))
        if pairs:
            self.warnings.append(
                f"{location}：{'、'.join(dict.fromkeys(pairs))}写在同一句里，但出自不同的事实"
                f"（{'、'.join(dict.fromkeys(where))}）。请确认没有把一段经历的数字安到另一段的"
                "技术上；不是同一件事就拆开写。"
            )

    def warn_unknown(self, location: str, text: str, source: _Source) -> None:
        """Words of ``text`` the cited facts never use. The bound words in front of a number
        ("nearly 6 min") are left to :meth:`check_bounds`, which already judged them."""
        scan = _audit_scan(text)
        bound = [
            span
            for num, (cls, start) in zip(scan.numbers, _bounds(text, scan), strict=True)
            if cls
            for span in ((start, num.start), (num.end, _bound_end(text, num)))
        ]
        skip = [(t.start, t.end) for t in match_terms(text)] + scan.spans + bound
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
    def _name_pattern(self, name: str) -> str:
        return rf"(?<![^\W_]){re.escape(name)}(?![^\W_])"

    def names_entry(self, text: str, entry_id: str) -> bool:
        """Whether ``text`` names the entry (its employer, school or project)."""
        return bool(self._matched_names(text, entry_id))

    def _matched_names(self, text: str, entry_id: str) -> frozenset[str]:
        return frozenset(
            n for n in self.entry_names[entry_id] if re.search(self._name_pattern(n), text)
        )

    def _org_key(self, entry_id: str) -> str:
        """Entries of one employer / school share a key (a promotion is two entries).

        A generic label ("Personal project", "Freelance", 个人项目) is no employer: each such
        entry keeps its own key.
        """
        org = " ".join(self.bank.entries[entry_id].org.casefold().split())
        return entry_id if _GENERIC_ORG_RE.fullmatch(org.strip(" .()（）")) else org

    def _group_key(self, entry_id: str, names: frozenset[str]) -> str:
        """The group of a named entry: its employer when the line names the employer itself
        (or a title of it, ``names`` empty), else the entry alone ("RetryKit" and
        "LedgerLint" are two projects, whatever their org line says)."""
        org = self.bank.entries[entry_id].org
        by_org = not names or any(re.search(self._name_pattern(n), org) for n in names)
        return self._org_key(entry_id) if by_org else entry_id

    def _title_named(self, text: str, facts: Sequence[Fact]) -> dict[str, str]:
        """``entry → claim word`` for the entries a claim word of the line comes from: "Staff
        engineer with 8 years …" when only one employer's entry header says "Staff" (and no
        cited fact text or the headline does)."""
        cited = [f.entry_id for f in facts if f.entry_id]
        plain = _Source(facts, [], self.summary_extra).claims
        named: dict[str, str] = {}
        for m in _WORD_RE.finditer(text):
            lemma = _lemma(m.group())
            if lemma not in _CLAIM_WORDS or lemma in plain:
                continue
            owners = {e for e in cited if lemma in _Source([], [self.bank.entries[e]]).claims}
            if len({self._org_key(e) for e in owners}) == 1:
                for e in owners:
                    named.setdefault(e, m.group())
        return named

    def named_groups(self, text: str, facts: Sequence[Fact]) -> list[tuple[list[str], str]]:
        """``(entries, how)`` for each employer / school / project the line names.

        Entries of one employer (a promotion) form one group when the line names that employer;
        a project named by its title, and an entry with a generic org label ("Personal
        project"), stays alone. A group is left out when every cited fact belongs to it.
        ``how`` is empty for a name, or says which claim word named the entry by its title
        (:meth:`_title_named`).
        """
        matched = {e: self._matched_names(text, e) for e in self.entry_names}
        matched = {e: names for e, names in matched.items() if names}
        # "Contoso Cloud" names Contoso Cloud, not every other entry with "Contoso" in it
        matched = {
            e: names
            for e, names in matched.items()
            if not any(names < other for other in matched.values())
        }
        how = dict.fromkeys(matched, "")
        for e, word in self._title_named(text, facts).items():
            how.setdefault(e, f"用了它的头衔「{word}」")
        groups: dict[str, list[str]] = {}
        for e in how:
            groups.setdefault(self._group_key(e, matched.get(e, frozenset())), []).append(e)
        found: list[tuple[list[str], str]] = []
        for members in groups.values():
            if facts and all(f.entry_id in members for f in facts):
                continue
            found.append((members, "、".join(dict.fromkeys(h for e in members if (h := how[e])))))
        return found

    def check_summary_scope(
        self, location: str, text: str, facts: Sequence[Fact], ids: Sequence[str]
    ) -> None:
        named = self.named_groups(text, facts)
        member_of = {e: i for i, (members, _) in enumerate(named) for e in members}
        cited_entries = list(dict.fromkeys(f.entry_id for f in facts if f.entry_id))
        cited_keys = {member_of.get(e, e) for e in cited_entries}
        if named and len(cited_keys) >= 2:
            shown = "、".join(e for members, _ in named for e in members)
            self.add(
                "cross_entry_source",
                location,
                f"这条 Summary 引用了多个条目（{'、'.join(cited_entries)}）的事实，"
                f"却点名了 {shown}。合并多段经历时不能写公司 / 项目 / 学校名或只属于某一段的"
                "头衔，否则数字和技术会被挪到别人名下。",
                ids,
            )
        elif named:
            numbers = _audit_scan(text).numbers
            terms = match_terms(text)
            for members, how in named:
                entries = [self.bank.entries[e] for e in members]
                # The whole line is about the entry it names (a colon or a full stop does not
                # end that): its numbers and technologies must come from the entry's own facts,
                # or from a cited fact that itself names the entry ("… at Contoso Cloud").
                own_facts = [
                    f
                    for f in facts
                    if f.entry_id in members or any(self.names_entry(f.text, e) for e in members)
                ]
                own = _Source(own_facts, entries)
                moved = [text[n.start : n.end] for n in numbers if not own.has_number(n)]
                moved += [t.surface for t in terms if not own.has_term(t)]
                if not moved:
                    continue
                every = _Source([f for f in self.bank.facts.values() if f.entry_id in members], [])
                uncited = all(
                    every.has_number(n) for n in numbers if text[n.start : n.end] in moved
                ) and all(every.has_term(t) for t in terms if t.surface in moved)
                where = "、".join(members)
                org = entries[0].org
                why = (
                    "在这个条目的事实里有，但这条没有引用那些事实。"
                    if uncited
                    else "不来自这个条目的事实。只能把该条目自己的数字和技术写在它的名下；"
                    "其他经历的内容另写一条，不点名。"
                )
                self.add(
                    "cross_entry_source",
                    location,
                    f"这条 Summary 点名了 {where}（{org}{'，' + how if how else ''}），"
                    f"但{_quote(moved)}{why}"
                    "引用该条目自己的事实 ID，或去掉名字。",
                    ids,
                )
        skills = [f for f in facts if f.kind == "skill"]
        if not skills:
            return
        others = [f for f in facts if f.kind != "skill"]
        plain = _Source(others, self.headers_of(others), self.summary_extra)
        tied: list[str] = []
        for clause in _CLAUSE_RE.split(text):
            if _audit_scan(clause).numbers:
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
