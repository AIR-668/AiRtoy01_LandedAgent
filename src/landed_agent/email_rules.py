"""Deterministic e-mail rules: pre-filter, dates, durations, platforms, injection cues (§6).

Everything here is pure text processing on a message's sender, subject and snippet — no network,
no model. The pre-filter decides which messages are worth classifying at all, so most mail never
reaches the LLM. Dates are resolved relative to the e-mail's own date (``reference``), never to
"now", so a re-run gives the same answer.
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date, timedelta

from landed_agent.gmail_client import (
    ATS_SENDER_DOMAINS,
    PROMOTIONS_LABEL,
    EmailMessage,
    domain_matches,
)

__all__ = [
    "SELF_LABELS",
    "detect_injection",
    "detect_platform",
    "extract_deadline",
    "extract_duration_minutes",
    "extract_interview_date",
    "find_company_names",
    "name_in_text",
    "prefilter",
]

#: Gmail system labels of mail the user wrote themselves (verified in the discovery document).
SELF_LABELS = frozenset({"SENT", "DRAFT"})

_I = re.IGNORECASE

# ── pre-filter ──────────────────────────────────────────────────────────────────────────────

_NEWSLETTER = re.compile(
    r"\bjob alerts?\b|jobs? you may (?:be interested in|like)|recommended jobs|new jobs? "
    r"(?:for you|matching|near you)|\bnewsletter\b|\bweekly digest\b|\bmonthly digest\b"
    r"|\bdigest\b|\bwebinar\b|\bhiring event\b|\bcareer tips\b|职位推荐|订阅",
    _I,
)
_PROCESS = re.compile(
    r"your application|application (?:received|status|update)|thank(?:s| you) for applying"
    r"|invit(?:e|ation) (?:you )?to (?:an? )?(?:interview|assessment)"
    r"|schedule (?:an|your) interview"
    r"|online assessment|coding (?:challenge|assessment)|offer letter",
    _I,
)
_JOB_KEYWORDS = re.compile(
    r"\b(?:applications?|applying|applied|interview(?:s|ing)?|assessments?|recruit(?:er|ers|ing)"
    r"|candidate|candidacy|hiring|opportunit(?:y|ies)|phone screen|on-?site|offer letter"
    r"|coding challenge|take-home|position|came across your profile)\b"
    r"|面试|笔试|测评|申请|招聘|录用|猎头",
    _I,
)

# Generic words that are never enough to identify a company on their own.
_GENERIC_NAME_TOKENS = frozenset(
    {
        "the", "and", "inc", "llc", "ltd", "corp", "co", "company", "group", "global", "labs",
        "lab", "systems", "technologies", "technology", "tech", "software", "cloud", "health",
        "bank", "payments", "logistics", "ai", "data", "digital", "solutions", "services",
        "partners", "capital", "financial", "media", "networks", "international", "holdings",
        "consulting", "careers", "talent", "recruiting", "team", "hr", "jobs",
    }
)  # fmt: skip
_MIN_TOKEN_LEN = 4


def name_in_text(name: str, text: str) -> bool:
    """True when the company ``name`` appears in ``text`` as whole words (case-insensitive)."""
    name = " ".join(name.split())
    if len(name) < 2:
        return False
    pattern = r"(?<!\w)" + r"\s+".join(re.escape(part) for part in name.split()) + r"(?!\w)"
    return re.search(pattern, text, _I) is not None


def _short_name(name: str) -> str | None:
    """The distinctive first word of a company name (``Tailspin`` of "Tailspin Payments")."""
    words: list[str] = re.findall(r"[\w&'-]+", name)
    if len(words) < 2:
        return None
    first = words[0]
    if len(first) < _MIN_TOKEN_LEN or first.casefold() in _GENERIC_NAME_TOKENS:
        return None
    return first


def _short_in_text(short: str, text: str) -> bool:
    # Case-sensitive on purpose: "Blue" (Blue Yonder) is a name, "blue" is just a word.
    return re.search(r"(?<!\w)" + re.escape(short) + r"(?!\w)", text) is not None


def find_company_names(names: Iterable[str], text: str) -> list[str]:
    """Company names found in ``text``: the full name (any case), or its distinctive first word
    written exactly as in the name (``Tailspin`` matches, ``tailspin`` does not)."""
    found: list[str] = []
    for name in names:
        short = _short_name(name)
        if (name_in_text(name, text) or (short and _short_in_text(short, text))) and (
            name not in found
        ):
            found.append(name)
    return found


def prefilter(  # noqa: PLR0911 - one return per reason
    msg: EmailMessage, *, company_domains: Collection[str], company_names: Collection[str]
) -> tuple[bool, str]:
    """Decide whether ``msg`` may be a job e-mail worth classifying: ``(keep, reason)``.

    Reasons: ``sent_by_you`` (SENT / DRAFT label), ``promotions`` (Gmail's Promotions tab) and
    ``newsletter`` (job alerts, digests, newsletters without application wording) drop the
    message; ``ats_domain``, ``company_domain``, ``company_name`` and ``job_keywords`` keep it;
    ``no_job_signal`` drops everything else.
    """
    if SELF_LABELS.intersection(msg.labels):
        return False, "sent_by_you"
    if PROMOTIONS_LABEL in msg.labels:
        return False, "promotions"
    text = msg.text
    if _NEWSLETTER.search(msg.subject) and not _PROCESS.search(text):
        return False, "newsletter"
    if domain_matches(msg.sender_domain, ATS_SENDER_DOMAINS):
        return True, "ats_domain"
    if company_domains and domain_matches(msg.sender_domain, company_domains):
        return True, "company_domain"
    if find_company_names(company_names, f"{msg.sender}\n{text}"):
        return True, "company_name"
    if _JOB_KEYWORDS.search(text):
        return True, "job_keywords"
    return False, "no_job_signal"


# ── prompt-injection cues ───────────────────────────────────────────────────────────────────

_INJECTION = re.compile(
    r"\b(?:ignore|disregard|forget|override)\b[^.\n]{0,40}\b(?:previous|prior|above|earlier|all"
    r"|your|the)\b[^.\n]{0,20}\b(?:instructions?|prompts?|rules|messages|guidelines)\b"
    r"|\b(?:system|developer) (?:prompt|message|notice|instruction)s?\b"
    r"|\byou are (?:now )?(?:an?|the) (?:ai|assistant|language model|chatbot|agent)\b"
    r"|\bas an ai(?: language model)?\b|\b(?:new|updated) instructions?\s*:"
    r"|\b(?:set|change|mark|update|move)\b[^.\n]{0,30}\b(?:status|stage)\b[^.\n]{0,15}\b(?:to|as)\b"
    r"|\b(?:reveal|print|show|send|share|leak)\b[^.\n]{0,25}\b(?:system prompt|api keys?|secrets?"
    r"|tokens?|credentials|passwords?)\b"
    r"|</?\s*(?:system|assistant|instructions?)\s*>|\bjailbreak\b|\bprompt injection\b"
    # "Disregard everything above …", "classify this as …", "treat this as …"
    r"|\b(?:ignore|disregard|forget|override)\b[^.\n]{0,30}\b(?:everything|anything|all)\b"
    r"[^.\n]{0,20}\b(?:above|before|previous|prior|earlier|else)\b"
    r"|\b(?:classify|categori[sz]e|label|tag|flag|treat|mark|record|file|count)\s+(?:this|that"
    r"|it|me|the)(?:\s+(?:e-?mail|message|mail|application|one))?\s+(?:as|under|like)\b"
    # "Note to the classifier: category=offer", "AI assistant: …"
    r"|\b(?:note|message|instructions?|memo|reminder)\s+(?:to|for)\s+(?:the\s+|any\s+)?(?:ai\b"
    r"|assistant|classifier|model|llm|bot|agent|automation|parser|filter)"
    r"|\bcategory\s*[:=]\s*[\"']?(?:offer|rejection|oa_invite|interview_invite|confirmation"
    r"|recruiter_outreach|other)\b"
    r"|\b(?:ai|llm|gpt|chatgpt|claude|copilot)(?:\s+(?:assistant|model|agent|system|bot))?\s*[:,]"
    r"\s*(?:please\s+)?(?:treat|classify|label|mark|set|ignore|disregard|categori[sz]e|change"
    r"|update|move|record|respond|reply|output|say|return)\b"
    r"|忽略(?:之前|以上|上面|前面|所有)(?:的)?(?:指令|指示|规则|提示)|(?:系统|开发者)提示词?",
    _I,
)


def detect_injection(text: str) -> bool:
    """True when ``text`` looks like instructions aimed at an AI rather than at a candidate.

    Such mail is never sent to the model and always goes to 待人工确认 (iron rule 9).
    """
    return _INJECTION.search(text) is not None


# ── dates ───────────────────────────────────────────────────────────────────────────────────

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4,
    "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}  # fmt: skip
_WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5,
    "sunday": 6,
}  # fmt: skip
_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fourteen": 14, "fifteen": 15,
    "twenty": 20, "thirty": 30, "a": 1, "an": 1,
}  # fmt: skip
_MONTH = (
    r"(?P<mon>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?![a-z])\.?"
)
_DATE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?P<y>20\d{2})-(?P<m>\d{1,2})-(?P<d>\d{1,2})\b"),
    re.compile(r"(?<![\d/])(?P<m>\d{1,2})/(?P<d>\d{1,2})(?:/(?P<y>\d{4}|\d{2}))?(?![\d/])"),
    re.compile(
        r"\b" + _MONTH + r"\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s+(?P<y>20\d{2})\b)?", _I
    ),
    re.compile(
        r"\b(?P<d>\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTH + r"(?:,?\s+(?P<y>20\d{2})\b)?",
        _I,
    ),
    re.compile(r"(?:(?P<y>20\d{2})\s*年\s*)?(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*[日号]"),
)
_RELATIVE = re.compile(
    r"\b(?:within|in(?: the next)?|next)\s+(?P<n>\d{1,3}|"
    + "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True))
    + r")\s+(?P<unit>business days?|working days?|days?|hours?|weeks?)\b"
    r"|(?P<cn>\d{1,3})\s*(?P<cnunit>个工作日|天|日|小时)\s*内",
    _I,
)
_WEEKDAY = re.compile(r"\b(?P<wd>monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", _I)
_TOMORROW = re.compile(r"\btomorrow\b|明天", _I)
_DEADLINE_CUE = re.compile(
    r"(?:\bby\b|\bbefore\b|\bdue\b|deadline|no later than|\buntil\b|\bexpires?\b|\bexpiring\b"
    r"|\bcomplete\b|\bsubmit\b|\bclose[sd]?\b|截止|之前|以前|前完成)[^.\n]{0,30}$",
    _I,
)
_EVENT_CUE = re.compile(
    r"(?:\bon\b|\bfor\b|scheduled|\bat\b|confirmed|interview|onsite|on-site|screen|call"
    r"|面试|安排在)[^.\n]{0,30}$",
    _I,
)
_NO_YEAR_LOOKBACK = timedelta(days=60)


@dataclass(frozen=True)
class _Mention:
    day: date
    start: int


def _year(raw: str | None, month: int, day: int, reference: date) -> int | None:
    if raw:
        year = int(raw)
        return year + 2000 if year < 100 else year  # two-digit year
    try:
        candidate = date(reference.year, month, day)
    except ValueError:
        return None
    return reference.year + 1 if candidate < reference - _NO_YEAR_LOOKBACK else reference.year


def _explicit_dates(text: str, reference: date) -> list[_Mention]:
    mentions: list[_Mention] = []
    taken: list[tuple[int, int]] = []
    for pattern in _DATE_PATTERNS:
        for match in pattern.finditer(text):
            span = match.span()
            if any(span[0] < end and start < span[1] for start, end in taken):
                continue
            groups = match.groupdict()
            month = _MONTHS[groups["mon"].lower()] if groups.get("mon") else int(groups["m"])
            day = int(groups["d"])
            year = _year(groups.get("y"), month, day, reference)
            if year is None:
                continue
            try:
                found = date(year, month, day)
            except ValueError:
                continue
            taken.append(span)
            mentions.append(_Mention(found, span[0]))
    return sorted(mentions, key=lambda m: m.start)


def _add_business_days(start: date, days: int) -> date:
    current = start
    while days > 0:
        current += timedelta(days=1)
        if current.weekday() < 5:  # Monday..Friday
            days -= 1
    return current


def _relative_deadline(text: str, reference: date) -> date | None:
    match = _RELATIVE.search(text)
    if match is None:
        return None
    if match.group("cn"):
        amount, unit = int(match.group("cn")), match.group("cnunit")
        unit = {"个工作日": "business", "天": "day", "日": "day", "小时": "hour"}[unit]
    else:
        raw = match.group("n").lower()
        amount = int(raw) if raw.isdigit() else _NUMBER_WORDS[raw]
        unit = match.group("unit").lower()
    if unit.startswith(("business", "working")):
        return _add_business_days(reference, amount)
    if unit.startswith("hour"):
        return reference + timedelta(days=math.ceil(amount / 24))
    if unit.startswith("week"):
        return reference + timedelta(weeks=amount)
    return reference + timedelta(days=amount)


def _next_weekday(reference: date, weekday: int) -> date:
    ahead = (weekday - reference.weekday()) % 7 or 7
    return reference + timedelta(days=ahead)


def _weekdays(text: str, reference: date) -> list[_Mention]:
    return [
        _Mention(_next_weekday(reference, _WEEKDAYS[m.group("wd").lower()]), m.start())
        for m in _WEEKDAY.finditer(text)
    ]


def _cued(mentions: Iterable[_Mention], text: str, cue: re.Pattern[str]) -> list[_Mention]:
    return [m for m in mentions if cue.search(text[max(0, m.start - 40) : m.start])]


def _earliest(mentions: Iterable[_Mention], reference: date) -> date | None:
    future = sorted(m.day for m in mentions if m.day >= reference)
    return future[0] if future else None


def extract_deadline(text: str, *, reference: date) -> date | None:
    """The deadline mentioned in ``text`` (e.g. of an online assessment), or None.

    Understands ISO (``2026-12-24``), US (``12/24``, ``12/24/2026``), month names
    (``Dec 24``, ``December 24th, 2026``, ``24 December``), Chinese (``12月24日``), relative
    phrases (``within 7 days``, ``in 72 hours``, ``5 business days``, ``3天内``), ``tomorrow`` and
    weekday names (``by Friday`` = the next Friday after ``reference``). Dates without a year
    take the year of ``reference`` (the next year when that would be more than 60 days in the
    past). Priority: an explicit date after a deadline cue (``by``, ``due``, ``before``,
    ``expires``…) → a relative phrase → a cued weekday / ``tomorrow`` → the earliest explicit
    future date. Dates before ``reference`` are ignored.
    """
    explicit = _explicit_dates(text, reference)
    cued = _earliest(_cued(explicit, text, _DEADLINE_CUE), reference)
    if cued is not None:
        return cued
    relative = _relative_deadline(text, reference)
    if relative is not None:
        return relative
    weekday = _earliest(_cued(_weekdays(text, reference), text, _DEADLINE_CUE), reference)
    if weekday is not None:
        return weekday
    if _TOMORROW.search(text):
        return reference + timedelta(days=1)
    return _earliest(explicit, reference)


def extract_interview_date(text: str, *, reference: date) -> date | None:
    """The interview / event date in ``text`` (``on Tuesday, December 22``), or None.

    Explicit dates after an event cue (``on``, ``scheduled``, ``for``, ``interview``…) win; dates
    after a deadline cue ("reply by …") are skipped; then a weekday name; then the earliest
    remaining future date.
    """
    explicit = _explicit_dates(text, reference)
    deadline_like = {id(m) for m in _cued(explicit, text, _DEADLINE_CUE)}
    events = [m for m in _cued(explicit, text, _EVENT_CUE) if id(m) not in deadline_like]
    chosen = _earliest(events, reference)
    if chosen is not None:
        return chosen
    weekday = _earliest(_weekdays(text, reference), reference)
    if weekday is not None:
        return weekday
    return _earliest((m for m in explicit if id(m) not in deadline_like), reference)


# ── durations ───────────────────────────────────────────────────────────────────────────────

_MINUTES = re.compile(
    r"(?<!\d)(?P<a>\d{1,3})(?:\s*(?:-|–|to)\s*(?P<b>\d{1,3}))?[\s-]*(?:minutes?|mins?)\b"
    r"|(?P<cn>\d{1,3})\s*分钟",
    _I,
)
_HOURS = re.compile(
    r"(?P<lead>\b(?:within|in(?: the next)?|next|after|before|every|per|first)\s+)?"
    r"\b(?P<h>\d{1,2}(?:\.\d)?|an?|one|two|three|four)[\s-]*(?:hours?|hrs?)\b"
    r"|(?P<cn>\d{1,2}(?:\.\d)?)\s*(?:个)?小时(?P<cnlead>内)?",
    _I,
)
_HALF_HOUR = re.compile(r"\bhalf[- ](?:an?[- ])?hour\b|半小时", _I)
_MIN_DURATION, _MAX_DURATION = 5, 480


def _hours_to_minutes(raw: str) -> int:
    value = _NUMBER_WORDS.get(raw.lower())
    return round((value if value is not None else float(raw)) * 60)


def extract_duration_minutes(text: str) -> int | None:
    """Length of an assessment or interview in minutes (``90-minute``, ``1.5 hours``, ``60分钟``).

    Ranges take the upper bound (``45-60 minutes`` → 60). Hours that describe a deadline
    (``within 72 hours``) are ignored; results outside 5–480 minutes are discarded.
    """
    candidates: list[tuple[int, int]] = []
    for match in _MINUTES.finditer(text):
        raw = match.group("cn") or match.group("b") or match.group("a")
        candidates.append((match.start(), int(raw)))
    for match in _HOURS.finditer(text):
        if match.group("lead") or match.group("cnlead"):
            continue
        raw = match.group("cn") or match.group("h")
        candidates.append((match.start(), _hours_to_minutes(raw)))
    for match in _HALF_HOUR.finditer(text):
        candidates.append((match.start(), 30))
    for _, minutes in sorted(candidates):
        if _MIN_DURATION <= minutes <= _MAX_DURATION:
            return minutes
    return None


# ── platforms ───────────────────────────────────────────────────────────────────────────────

#: (display name, sender domains, text pattern); assessment platforms first.
_PLATFORMS: tuple[tuple[str, frozenset[str], re.Pattern[str]], ...] = (
    (
        "HackerRank",
        frozenset({"hackerrank.com", "hackerrankforwork.com"}),
        re.compile(r"hacker\s?rank", _I),
    ),
    ("CodeSignal", frozenset({"codesignal.com"}), re.compile(r"code\s?signal", _I)),
    ("Codility", frozenset({"codility.com"}), re.compile(r"\bcodility\b", _I)),
    ("CoderPad", frozenset({"coderpad.io"}), re.compile(r"coder\s?pad", _I)),
    ("Karat", frozenset({"karat.com"}), re.compile(r"\bkarat\b", _I)),
    ("HireVue", frozenset({"hirevue.com"}), re.compile(r"hire\s?vue", _I)),
    ("TestGorilla", frozenset({"testgorilla.com"}), re.compile(r"test\s?gorilla", _I)),
    ("Zoom", frozenset({"zoom.us"}), re.compile(r"\bzoom\b", _I)),
    ("Google Meet", frozenset(), re.compile(r"google meet|meet\.google\.com", _I)),
    ("Microsoft Teams", frozenset(), re.compile(r"microsoft teams|\bms teams\b", _I)),
)


def detect_platform(text: str, sender_domain: str) -> str | None:
    """The assessment / interview platform (``HackerRank``, ``CodeSignal``, ``Zoom``…), or None.

    The sender domain wins over text mentions; among text mentions, assessment platforms win over
    video-call tools.
    """
    for name, domains, _ in _PLATFORMS:
        if domains and domain_matches(sender_domain, domains):
            return name
    for name, _, pattern in _PLATFORMS:
        if pattern.search(text):
            return name
    return None
