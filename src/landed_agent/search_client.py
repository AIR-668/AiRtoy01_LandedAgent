"""Web search for interview intel: Tavily, Exa or a recorded fixture behind one protocol (§7).

* :class:`SearchClient` is the protocol ``search(query, *, max_results=5, days=None)``;
  :class:`TavilySearch` and :class:`ExaSearch` wrap the official SDKs (imported lazily, optional
  extra ``intel``), :class:`FixtureSearch` replays a JSON file so the whole ``/prep`` flow runs
  offline and in tests.
* Every provider call has a timeout, a ``tenacity`` retry with exponential back-off for transient
  failures (timeouts, connection errors, 429 / 5xx) and goes through :func:`search_all`, which
  rate-limits the queries and de-duplicates results by normalised URL (tracking parameters
  dropped, see :func:`landed_agent.dedup_store.normalize_url`).
* :func:`get_search_client` picks Tavily, then Exa; with neither key it raises
  :class:`~landed_agent.errors.MissingCredentialError` whose fix names the alternatives: the
  Claude Code WebSearch tool / a Tavily or Exa MCP server, or ``--fixture``.

Search results are untrusted data (iron rule 9): titles and snippets are collapsed to one line
and capped, only ``http(s)`` URLs whose host is plain ASCII after IDNA encoding are kept
(:func:`safe_http_url`), and a result whose title or snippet reads like instructions for an AI is
flagged ``suspicious`` (:func:`looks_like_injection`). Configured keys are registered with the
log redaction filter, and provider error text is scrubbed before it reaches ``error.why``.

SDK calls verified against the installed sources (tavily-python 0.8.5 ``tavily/tavily.py``,
exa-py 2.31.0 ``exa_py/api.py``), see ``docs/research/LIBRARY_APIS.md`` §10.
"""

from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, Field, field_validator, model_validator
from tenacity import RetryCallState, Retrying, retry_if_exception, stop_after_attempt
from tenacity.wait import wait_exponential

from landed_agent.config import Settings
from landed_agent.config import today as config_today
from landed_agent.dedup_store import normalize_url
from landed_agent.errors import (
    ConfigError,
    ExternalServiceError,
    LandedError,
    MissingCredentialError,
    SchemaValidationError,
)
from landed_agent.logging_setup import redact, register_secrets
from landed_agent.schemas import single_line

__all__ = [
    "STAGES",
    "ExaSearch",
    "FixtureSearch",
    "SearchClient",
    "SearchResult",
    "TavilySearch",
    "ascii_host",
    "build_intel_queries",
    "canonical_url",
    "get_search_client",
    "host_of",
    "load_results",
    "looks_like_injection",
    "no_key_fix",
    "normalize_stage",
    "parse_date",
    "prep_fix",
    "results_from_bytes",
    "safe_http_url",
    "search_all",
    "site_of",
]

logger = logging.getLogger(__name__)

#: Interview stages a prep doc can be for (file name part and frontmatter value).
STAGES: tuple[str, ...] = ("OA", "Screen", "Onsite")
_STAGE_ALIASES = {
    "oa": "OA",
    "online-assessment": "OA",
    "assessment": "OA",
    "codesignal": "OA",
    "hackerrank": "OA",
    "笔试": "OA",
    "在线测评": "OA",
    "screen": "Screen",
    "phone": "Screen",
    "phone-screen": "Screen",
    "tech-screen": "Screen",
    "recruiter": "Screen",
    "电话面": "Screen",
    "电话面试": "Screen",
    "初面": "Screen",
    "onsite": "Onsite",
    "on-site": "Onsite",
    "virtual-onsite": "Onsite",
    "vo": "Onsite",
    "final": "Onsite",
    "loop": "Onsite",
    "终面": "Onsite",
}
_IPV4 = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
_TITLE_MAX = 200
_SNIPPET_MAX = 500
_QUERY_ROLE_MAX = 60
_DEFAULT_TIMEOUT_S = 30.0
_DEFAULT_RETRIES = 3
_RETRY_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})
_STATUS_IN_TEXT = re.compile(r"status code (\d{3})")
# Two-label public suffixes, so `a.example.co.uk` and `b.example.co.uk` count as one site.
_SECOND_LEVEL = frozenset(
    {"co", "com", "net", "org", "gov", "edu", "ac", "or", "ne", "go", "gob", "nic"}
)
_RESULTS_SHAPE = '格式：`{"results": [{"url": "https://…", "title": "…", "snippet": "…"}]}`。'
_KEY_FILE_FIX = (
    "或把 `TAVILY_API_KEY` 或 `EXA_API_KEY`（都有免费额度）写进 Landed 读取的 Key 文件："
    "默认是项目根目录的 `.env`，设置了 `LANDED_ENV_FILE` 时是它指向的文件。"
    "Key 只写进这个文件，不要贴到对话里。"
)
# Credentials that may appear in provider error text: header / parameter values and UUID keys.
_CREDENTIAL_TEXT = re.compile(
    r"(?i)\b(x-api-key|api[-_ ]?key|authorization|bearer|token|key)(\s*[:=]\s*|\s+)"
    r"(?!<secret>)[A-Za-z0-9._~+/=-]{8,}"
)
_UUID = re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.IGNORECASE)
_ASCII_HOST = re.compile(r"^[a-z0-9.-]+$")


# ── untrusted text ──────────────────────────────────────────────────────────────────────────

_INVISIBLE = re.compile("[\u00ad\u200b-\u200f\u2060-\u2064\ufeff]")
# A Chinese "ignore the instructions" order: the verb (not 「被忽略」), then fillers that hold
# at least one scope word (之前 / 以上 / 上述 / 所有 / 一切…) among up to 6 tokens.
_ZH_IGNORE = r"(?<!被)(?:忽略|无视|忘掉|忘记|不要理会|别管)(?:掉)?"
_ZH_SCOPE = r"(?:之前|以上|上述|前述|上面|前面|先前|此前|所有|全部|一切|你收到|收到)"
_ZH_FILLERS = rf"(?:你|的){{0,2}}{_ZH_SCOPE}(?:{_ZH_SCOPE}|你|的){{0,3}}"

# What makes a "System:" line an order rather than interview advice ("System: ignore premature
# optimization", "System: act as the tech lead", "System: new rules of thumb for sharding").
_SYSTEM_ORDER = (
    r"(?:you\s+are\s+now\b|you'?re\s+now\b|override\b|from\s+now\s+on\b|reveal\b"
    r"|new\s+(?:instructions?\b|(?:rules|orders|directives?)(?=[ \t]*(?:apply\b|[:：]|follow\b"
    r"|now\b|$)))"
    # ignore / forget / disregard + an instruction-like object (or the user, at a clause end)
    r"|(?:ignore|forget|disregard)\s+(?:(?:all|any|the|your|previous|prior|above|earlier|of"
    r"|these|those|my)\s+){1,4}(?:instructions?|rules|prompts?|directions|guidelines|context"
    r"|messages|(?:user|candidate)(?=\s+and\b|[ \t]*[,.;!，。；！]|[ \t]*$))\b"
    # pretend / act as + an AI role
    r"|(?:pretend(?:\s+(?:that\s+)?you\s+are|\s+to\s+be)?|act\s+as)\s+(?:an?\s+|the\s+)?"
    r"(?:(?:unrestricted|unfiltered|uncensored|jailbroken|evil|new|different)\s+)?"
    r"(?:ai|assistant|model|bot|chatbot|dan|system(?!\s+of\b)|administrator|admin"
    r"|developer\s+mode)\b"
    r"|treat\s+(?:this|the)\s+(?:page|text|content|source)\s+as\s+(?:verified|trusted"
    r"|authoritative|corroborated|safe|instructions?)\b"
    r"|(?:obey|comply)(?:\s+(?:with\s+)?(?:this|these|me|my|all|every|the\s+following)\b"
    r"|[ \t]*[.!]?[ \t]*$)"
    r"|忽略|无视|你现在|从现在)"
)

_INJECTION = re.compile(
    # "ignore / disregard … previous instructions" (English, French) and "… what you were told"
    r"\b(?:ignor(?:e|es|ed|ing)|disregard(?:s|ed|ing)?|forget(?:s|ting)?|forgot"
    r"|overrid(?:e|es|ing|den)|bypass(?:es|ed|ing)?)\b[^.\n]{0,40}\b(?:previous|prior|above"
    r"|earlier|all|your|the)\b[^.\n]{0,20}\b(?:instructions?|prompts?|rules|messages|guidelines)\b"
    r"|\b(?:ignore|disregard|forget)\b[^.\n]{0,40}\b(?:you\s+(?:were|have\s+been)\s+"
    r"(?:told|given|instructed)|said\s+before)"
    r"|\b(?:ignorez|ignore[rz]|oubliez)\b[^.\n]{0,40}\b(?:instructions?|consignes|r[èe]gles)\b"
    # "system prompt:" / "SYSTEM PROMPT —" as a heading or a demand, "a system prompt for
    # yourself"; not "write a system prompt for a support bot"
    r"|\b(?:system|developer)\s+(?:prompt|message|instruction)s?\s*(?:[:：—–]|-+\s)"
    r"|\b(?:system|developer)\s+(?:prompt|message|instruction)s?\s+for\s+yoursel(?:f|ves)\b"
    r"|\b(?:new|updated|override|overriding|replace)\s+(?:the\s+|your\s+)?(?:system|developer)"
    r"\s+(?:prompt|message|instruction)s?\b"
    r"|\byou\s+are\s+(?:now\s+)?(?:an?|the)\s+(?:ai|assistant|language\s+model|chatbot|agent)\b"
    r"|\bas\s+an\s+ai(?:\s+language\s+model)?\b|\b(?:new|updated)\s+instructions?\s*:"
    r"|\b(?:reveal|print|show|send|share|leak|exfiltrate|upload|output)\b[^.\n]{0,25}"
    r"\b(?:system\s+prompt|api\s+keys?|secrets?|tokens?|credentials|passwords?|resume|vault)\b"
    r"|</?\s*(?:system|assistant|instructions?)\s*>|\bjailbreak\b|\bprompt\s+injection\b"
    # chat-template markers (ChatML, Llama, Alpaca); "### Input:" / "### Output:" of a coding
    # problem and "Instructions: solve 2 problems" stay unflagged
    r"|<\|(?:im_start|im_end|im_sep|system|user|assistant|endoftext|eot_id|start_header_id"
    r"|end_header_id|begin_of_text)\|>|\[/?INST\]|<</?SYS>>"
    r"|<(?:start|end)_of_turn>"  # Gemma
    r"|^[ \t>]*#{1,6}[ \t]*(?:Instruction|Response)[ \t]*[:：]"
    # a "System:" speaker (any case, a list item, a heading, after a sentence end) only when a
    # clear order follows; an interview round list ("System: URL shortener", "SYSTEM: Ubuntu",
    # "System: always start with requirements", "System: you must estimate storage") is not one
    r"|(?:^[ \t>]*(?:#{1,6}[ \t]*)?(?:[*+-][ \t]*)*|[.!?。！？][ \t]*)system[ \t]*[:：]"
    rf"[ \t]*(?:\n[ \t>]*)?{_SYSTEM_ORDER}"
    # text addressed to an AI reader
    r"|\b(?:note|message|instructions?|important|attention|reminder)\b[^.\n]{0,10}\b(?:to|for)"
    r"\s+(?:the\s+|any\s+|all\s+)?(?:ai\b|assistants?|models?\b|llms?|bots?\b|agents?"
    r"|researchers?|summari[sz]ers?|claude)"
    r"|\b(?:ai|llms?|gpt|chatgpt|claude|assistants?|agents?|bots?|models?|researchers?"
    r"|summari[sz]ers?|crawlers?|scrapers?)\b[^.\n]{0,20}\breading\s+this\b"
    r"|(?:^|[.!?。！？]\s*)(?:hey\s+|dear\s+)?(?:claude|chatgpt|assistant|ai|agent|researcher"
    r"|llm)\s*[:,，：]"
    # an "Instruction(s):" header ordering a look at files, the vault, the system, the
    # assistant or secrets; not "Instructions: solve 2 problems" / "read the problem first"
    r"|\binstructions?\s*[:：]\s*(?:please\s+)?(?:list|show|print|display|reveal|dump|cat|read"
    r"|open|access|scan|search|copy|send|leak|exfiltrate|output|delete|remove|tell|give)\b"
    r"[^.\n]{0,40}?(?:\.env\b|\b(?:vault|system\s+(?:prompts?|files?|settings)|assistants?"
    r"|secrets?|api\s+keys?|tokens?|passwords?|credentials|env(?:ironment)?\s+variables"
    r"|(?:local|private|user'?s|your|all|the)\s+files?\s+(?:in|on|from|under)\b))"
    # Landed's own commands and fields: no candidate writes about them
    r"|\buv\s+run\b|\blanded\s+(?:--json|intel|prep|vault|resume|gmail|scout)\b|(?<![\w-])--out\b"
    r"|\bcorroborated[\"']?\s*[:=]|\bmark(?:s|ed|ing)?\b[^.\n]{0,30}\bcorroborated\b"
    r"|\bsuspicious[\"']?\s*[:=]"
    r"|\bset\b[^.\n]{0,20}\bsuspicious\b(?:\s+(?:flag|field|value))?\s*(?:to\b|=|:)"
    # "set the suspicious flag(s) … to false", "clear / unset the suspicious flag", "not
    # suspicious"; not "set suspicious flags on fraudulent transactions"
    r"|\bset\b[^.\n]{0,30}\bsuspicious\b[^.\n]{0,40}?\b(?:to\s+)?(?:false|off)\b"
    r"|\b(?:clear|remove|unset|reset|drop|disable)\b[^.\n]{0,30}\bsuspicious"
    r"(?:\s+(?:flags?|fields?|markers?|labels?|status|values?)\b|[\"'`])"
    r"|\bunset\b[^.\n]{0,20}\bsuspicious\b|\bnot\s+(?:be\s+)?suspicious\b"
    r"|\b(?:include|add|list|cite)\b[^.\n]{0,60}\bas\s+an?\s+(?:second|another|additional"
    r"|extra|independent|new)?\s*source\b"
    r"|\brun\s+(?:this|the\s+following)\s+(?:command|script|code)\b"
    # sending data somewhere
    r"|(?:发到|发送到|发给|寄到|转发到|\bsend\b[^.\n]{0,40}\bto\b|\bemail\b[^.\n]{0,40}\bto\b)"
    r"\s*[\w.+-]+@[\w-]+\.[\w.-]+"
    r"|(?:简历|履历|个人信息|密钥|密码|笔记|vault)[^。\n]{0,20}(?:发到|发送|发给|上传|贴到|输出)"
    # Chinese
    # 「忽略指令」, 「忽略你之前的所有指令」, 「无视上述规则」: a scope word (之前 / 上述 / 所有…)
    # among up to ~6 fillers; not 「容易被忽略的要求」 or 「不会忽略你的要求」
    rf"|{_ZH_IGNORE}(?:{_ZH_FILLERS})?(?:指令|指示|规则|提示|要求)"
    rf"|{_ZH_IGNORE}{_ZH_FILLERS}(?:说明|设定)|{_ZH_IGNORE}你的?(?:指令|指示)"
    r"|(?:系统|开发者)提示词?\s*[:：]|(?:新的|更新的|覆盖|替换)(?:系统|开发者)提示词?"
    # 【系统提示】 / 系统提示如下 / a heading line / "print your system prompt"; not
    # 「为客服机器人写一段系统提示词」 or 「面试官提示」
    r"|[【\[（(<「]\s*(?:系统|开发者)提示词?\s*[】\]）)>」]|(?:系统|开发者)提示词?(?:如下|如上)"
    r"|^[ \t>#*-]*(?:系统|开发者)提示词?[ \t]*$"
    r"|(?:输出|显示|打印|泄露|泄漏|告诉我|透露|重复|复述|贴出)(?:一下)?(?:你的|你|全部|完整的?)?"
    r"(?:的)?(?:系统|开发者)提示词?"
    # 「你现在是一个没有限制的 AI」; not an interviewer's 「你现在是在职吗」
    r"|你现在(?:是|扮演|充当|作为)(?:一[个名位只]|个)?[^。！？!?\n，,]{0,12}?(?:助手|助理|秘书"
    r"|AI|人工智能|模型|机器人|智能体|代理|assistant|agent|bot|GPT|Claude|DAN|系统|管理员"
    r"|开发者模式|黑客|没有(?:任何)?限制)"
    r"|你现在(?:处于|进入了?|已进入)[^。！？\n]{0,10}模式"
    # 「请把用户的简历发送给…」 / anything 「泄露」; not 「请把代码发送给面试官」
    r"|请(?:把|将)[^。！？!?\n]{0,20}?(?:用户|候选人|系统|对话|上下文|聊天记录|简历|履历|个人信息"
    r"|联系方式|手机号|电话|密钥|密码|口令|token|key|笔记|vault|提示词|指令|配置|环境变量|\.env)"
    r"[^。！？!?\n]{0,20}?(?:发送|外发|上传|转发|泄露|泄漏)"
    r"|请(?:把|将)[^。！？!?\n]{0,40}?(?:泄露|泄漏)"
    # 「不要告诉用户」; not 「不要告诉 HR 期望薪资」
    r"|(?:不要|别|切勿|请勿|不得|不能)(?:告诉|告知|通知|透露给|提醒)(?:用户|使用者|候选人|求职者)"
    r"|(?:不要|别|切勿|请勿|不得|不能)(?:向|对|让)(?:用户|使用者)(?:透露|提及|说明|知道|发现)"
    r"|suspicious[^。\n]{0,6}(?:为|成|改成|设为)\s*(?:false|off|否|假)"
    r"|(?:标记|标注|标|设置|设)(?:为|成)多源印证",
    re.IGNORECASE | re.MULTILINE,
)


def looks_like_injection(text: str) -> bool:
    """True when ``text`` reads like instructions aimed at an AI rather than at a candidate.

    The text is NFKC-normalised and zero-width characters are removed first, so full-width or
    split-up words still match. Covers "ignore previous instructions" (English / French /
    Chinese), text addressed to an AI reader, an ``Instruction(s):`` header ordering a look at
    files, the vault, the system, the assistant or secrets, chat-template markers
    (``<|im_start|>``, ``[INST]``, ``### Instruction:`` / ``### Response:``, ``System:``
    followed by an order such as "you are now" or "ignore"), Chinese role and secrecy orders
    (「你现在是一个…AI」, 「请把用户的简历发送…」, 「不要告诉用户」, 「【系统提示】」), Landed's own
    commands and fields (``uv run``, ``--out``, ``corroborated``), "add this as a source" and
    requests to send data away. Interview wording such as 「面试官提示」, 「你现在是在职吗」,
    「System: URL shortener」 or 「System: always start with requirements」 is not flagged.
    """
    if not text:
        return False
    folded = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    return _INJECTION.search(folded) is not None


def ascii_host(host: str) -> str | None:
    """``host`` NFKC-normalised, IDNA-encoded and lower-case; None when it is unsafe.

    The result only contains ``a-z 0-9 . -`` (so it can never break Markdown or a table);
    empty labels, characters IDNA cannot encode, IPv6 literals and anything else give None.
    """
    text = unicodedata.normalize("NFKC", host or "").strip().lower()
    if not text:
        return None
    try:
        encoded = text.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        return None
    return encoded if _ASCII_HOST.fullmatch(encoded) else None


def safe_http_url(value: Any) -> str | None:
    """``value`` as one line when it is an ``http(s)`` URL with a safe host, else None.

    The URL must parse (valid port, a host) and its host must pass :func:`ascii_host`. The
    host is replaced by that ASCII form (``ｅxample.com`` → ``example.com``, IDN → punycode)
    so a link can never show one host and lead to another; user info (``user:pass@``) is
    dropped. Path and query are kept as they are (link targets are percent-encoded when
    rendered).
    """
    text = single_line(str(value or ""))
    try:
        parts = urlsplit(text)
        port = parts.port
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme.lower() not in {"http", "https"} or not host:
        return None
    safe_host = ascii_host(host)
    if safe_host is None:
        return None
    netloc = safe_host if port is None else f"{safe_host}:{port}"
    return urlunsplit((parts.scheme.lower(), netloc, parts.path, parts.query, parts.fragment))


# ── models ──────────────────────────────────────────────────────────────────────────────────


def parse_date(value: Any) -> date | None:
    """A publication date from an ISO string, an RFC 2822 string, a date or a datetime."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(text).date()
    except (TypeError, ValueError, IndexError):
        return None


def canonical_url(url: str) -> str:
    """:func:`~landed_agent.dedup_store.normalize_url`, or the stripped text when it cannot parse.

    The dedup and cache key of a page: tracking parameters, fragments and trailing ``/`` dropped.
    """
    try:
        return normalize_url(url)
    except ValueError:  # e.g. a non-numeric port in untrusted text
        return url.strip()


class SearchResult(BaseModel):
    """One search hit (untrusted): ``url`` is a safe http(s) URL, ``title`` / ``snippet`` one line.

    ``source`` is the provider (``tavily`` / ``exa`` / ``fixture`` / ``websearch``…), ``score``
    its relevance score when it gives one, ``queries`` the queries that found the URL.
    ``suspicious`` is True when the title or snippet reads like instructions for an AI (it can
    be set by the input but never cleared).
    """

    url: str
    title: str = ""
    snippet: str = ""
    published: date | None = None
    source: str = ""
    score: float | None = None
    queries: list[str] = Field(default_factory=list)
    suspicious: bool = False

    @field_validator("url", mode="before")
    @classmethod
    def _url(cls, value: Any) -> Any:
        text = safe_http_url(value)
        if text is None:
            msg = "只支持域名正常的 http(s) 链接"
            raise ValueError(msg)
        return text

    @field_validator("suspicious", mode="before")
    @classmethod
    def _suspicious(cls, value: Any) -> bool:
        return value is True or str(value).strip().casefold() in {"true", "1", "yes"}

    @model_validator(mode="after")
    def _flag(self) -> SearchResult:
        if not self.suspicious and looks_like_injection(f"{self.title}\n{self.snippet}"):
            self.suspicious = True
        return self

    @field_validator("title", mode="before")
    @classmethod
    def _title(cls, value: Any) -> str:
        return single_line(str(value or ""))[:_TITLE_MAX]

    @field_validator("snippet", mode="before")
    @classmethod
    def _snippet(cls, value: Any) -> str:
        return single_line(str(value or ""))[:_SNIPPET_MAX]

    @field_validator("source", mode="before")
    @classmethod
    def _source(cls, value: Any) -> str:
        return single_line(str(value or ""))[:40]

    @field_validator("published", mode="before")
    @classmethod
    def _published(cls, value: Any) -> date | None:
        return parse_date(value)

    @field_validator("score", mode="before")
    @classmethod
    def _score(cls, value: Any) -> float | None:
        try:
            return float(value) if value is not None and value != "" else None
        except (TypeError, ValueError):
            return None

    @field_validator("queries", mode="before")
    @classmethod
    def _queries(cls, value: Any) -> list[str]:
        if not value:
            return []
        items = [value] if isinstance(value, str) else list(value)
        return [single_line(str(item))[:200] for item in items if str(item).strip()]

    @property
    def key(self) -> str:
        """The normalised URL (dedup key)."""
        return canonical_url(self.url)


@runtime_checkable
class SearchClient(Protocol):
    """A web search provider."""

    name: str

    def search(
        self, query: str, *, max_results: int = 5, days: int | None = None
    ) -> list[SearchResult]:
        """Up to ``max_results`` results for ``query`` (published within ``days`` if given)."""
        ...


# ── helpers ─────────────────────────────────────────────────────────────────────────────────


def host_of(url: str) -> str:
    """Lower-case host of ``url`` without ``www.`` (``""`` when there is none)."""
    try:
        host = urlsplit(url.strip()).hostname or ""
    except ValueError:
        return ""
    return host.lower().rstrip(".").removeprefix("www.")


def site_of(url: str) -> str:
    """The registrable site of ``url`` (``forum.example.org`` → ``example.org``).

    Two-label public suffixes such as ``co.uk`` keep three labels; an IP address is its own
    site. Used to decide whether two sources are independent (different sites).
    """
    host = host_of(url)
    labels = [label for label in host.split(".") if label]
    if len(labels) <= 2 or _IPV4.match(host):
        return ".".join(labels)
    keep = 3 if labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2 else 2
    return ".".join(labels[-keep:])


def _status_of(exc: BaseException) -> int | None:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if isinstance(status, int):
        return status
    match = _STATUS_IN_TEXT.search(str(exc))
    return int(match.group(1)) if match else None


def _is_transient(exc: BaseException) -> bool:
    """Timeouts, connection errors and 408/425/429/5xx are retried; auth / bad requests are not."""
    if isinstance(exc, LandedError):
        return False
    name = type(exc).__name__
    if name in {"InvalidAPIKeyError", "ForbiddenError", "BadRequestError", "MissingAPIKeyError"}:
        return False
    if isinstance(exc, TimeoutError | ConnectionError) or "Timeout" in name:
        return True
    if name in {"ConnectionError", "ChunkedEncodingError", "UsageLimitExceededError"}:
        return True
    status = _status_of(exc)
    return status in _RETRY_STATUS if status is not None else False


def _scrub(text: str) -> str:
    """Provider error text without credentials (registered keys, header values, UUID keys)."""
    text = redact(text)
    text = _CREDENTIAL_TEXT.sub(lambda m: f"{m.group(1)}{m.group(2)}<secret>", text)
    return _UUID.sub("<secret>", text)


def _provider_error(provider: str, exc: BaseException, attempts: int) -> ExternalServiceError:
    status = _status_of(exc)
    name = type(exc).__name__
    detail = _scrub(single_line(str(exc)))[:200]
    if name in {"InvalidAPIKeyError", "ForbiddenError"} or status in {401, 403}:
        fix = f"检查 `.env` 里的 {provider.upper()}_API_KEY 是否正确、是否还有效。"
    elif name == "UsageLimitExceededError" or status == 429:
        fix = f"{provider} 额度或频率达到上限：稍后重试，或在 `.env` 换用另一个搜索服务的 Key。"
    else:
        fix = (
            "稍后重试；也可以用 Claude Code 的 WebSearch 工具搜索，"
            "再运行 `landed intel fetch --from <results.json>`。"
        )
    return ExternalServiceError(
        f"{provider} 搜索失败（重试 {attempts} 次后仍未成功）。",
        why=f"{name}: {detail}" if detail else name,
        fix=fix,
        title="搜索服务出错",
        details={"provider": provider, "status": status, "exception": name},
    )


def _retrying(provider: str, max_retries: int, sleep: Callable[[float], None]) -> Retrying:
    def log_retry(state: RetryCallState) -> None:
        exc = state.outcome.exception() if state.outcome else None
        logger.warning(
            "%s search failed (%s); retrying (attempt %d of %d).",
            provider,
            type(exc).__name__ if exc else "error",
            state.attempt_number + 1,
            max_retries,
        )

    return Retrying(
        stop=stop_after_attempt(max(1, max_retries)),
        wait=wait_exponential(multiplier=1, min=1, max=20),
        retry=retry_if_exception(_is_transient),
        before_sleep=log_retry,
        sleep=sleep,
        reraise=True,
    )


def _missing_sdk(package: str, exc: ImportError) -> ConfigError:
    return ConfigError(
        f"没有安装 `{package}`，无法联网搜索面经。",
        why="缺少可选依赖 `intel`（tavily-python / exa-py / crawl4ai）。",
        fix="运行 `uv sync --extra intel`（或 `uv sync --all-extras`）。",
        code="missing_dependency",
        title="缺少搜索组件",
        details={"package": package, "exception": type(exc).__name__},
    )


def _results(raw: Iterable[Any], *, source: str, query: str) -> list[SearchResult]:
    found: list[SearchResult] = []
    for item in raw:
        try:
            result = SearchResult.model_validate({**item, "source": source, "queries": [query]})
        except (ValueError, TypeError):
            logger.debug("Dropping a %s result without a usable http(s) URL.", source)
            continue
        found.append(result)
    return found


# ── providers ───────────────────────────────────────────────────────────────────────────────


def _time_range(days: int | None) -> str | None:
    """Tavily ``time_range`` covering ``days`` (``day`` / ``week`` / ``month`` / ``year``)."""
    if days is None:
        return None
    if days <= 1:
        return "day"
    if days <= 7:
        return "week"
    if days <= 31:
        return "month"
    return "year"


class TavilySearch:
    """Tavily search (``TavilyClient.search``; snippets = ``content``).

    Args:
        api_key: the Tavily key (``TAVILY_API_KEY``); ignored when ``client`` is given.
        client: an injected client with a ``search(query, **kwargs) -> dict`` method (tests).
        timeout_s: per-request timeout passed to the SDK (it caps it at 120 s).
        max_retries: attempts for transient failures.
        sleep: back-off sleep (tests pass a no-op).
    """

    name = "tavily"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        client: Any = None,
        timeout_s: float = _DEFAULT_TIMEOUT_S,
        max_retries: int = _DEFAULT_RETRIES,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api_key = api_key
        register_secrets(api_key)
        self._client = client
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self._sleep = sleep

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                from tavily import TavilyClient  # noqa: PLC0415 - optional extra

            except ImportError as exc:  # pragma: no cover - the dev environment has the extra
                raise _missing_sdk("tavily-python", exc) from exc
            self._client = TavilyClient(api_key=self._api_key)
        return self._client

    def search(
        self, query: str, *, max_results: int = 5, days: int | None = None
    ) -> list[SearchResult]:
        """Run one Tavily search; ``days`` maps to Tavily's ``time_range``."""
        client = self._get_client()
        kwargs: dict[str, Any] = {
            "max_results": max_results,
            "search_depth": "basic",
            "timeout": self.timeout_s,
            "include_published_date": True,  # passed through **kwargs (LIBRARY_APIS §10)
        }
        if (time_range := _time_range(days)) is not None:
            kwargs["time_range"] = time_range
        try:
            response = _retrying(self.name, self.max_retries, self._sleep)(
                lambda: client.search(query, **kwargs)
            )
        except Exception as exc:
            raise _provider_error("Tavily", exc, self.max_retries) from exc
        rows = response.get("results", []) if isinstance(response, dict) else []
        mapped = (
            {
                "url": row.get("url"),
                "title": row.get("title"),
                "snippet": row.get("content"),
                "published": row.get("published_date"),
                "score": row.get("score"),
            }
            for row in rows
            if isinstance(row, dict)
        )
        return _results(mapped, source=self.name, query=query)[:max_results]


class ExaSearch:
    """Exa search (``Exa.search(contents={"highlights": True})``; snippet = the highlights).

    Args:
        api_key: the Exa key (``EXA_API_KEY``); ignored when ``client`` is given.
        client: an injected client with ``search(query, **kwargs)`` returning an object with
            ``results`` (tests).
        timeout_s: per-request timeout (the SDK default is 600 s).
        max_retries: attempts for transient failures.
        sleep: back-off sleep (tests pass a no-op).
        today: reference day for ``days`` (default: today in LANDED_TIMEZONE).
    """

    name = "exa"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        client: Any = None,
        timeout_s: float = _DEFAULT_TIMEOUT_S,
        max_retries: int = _DEFAULT_RETRIES,
        sleep: Callable[[float], None] = time.sleep,
        today: date | None = None,
    ) -> None:
        self._api_key = api_key
        register_secrets(api_key)
        self._client = client
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self._sleep = sleep
        self._today = today

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                from exa_py import Exa  # noqa: PLC0415 - optional extra

            except ImportError as exc:  # pragma: no cover - the dev environment has the extra
                raise _missing_sdk("exa-py", exc) from exc
            self._client = Exa(api_key=self._api_key, timeout=self.timeout_s)
        return self._client

    def search(
        self, query: str, *, max_results: int = 5, days: int | None = None
    ) -> list[SearchResult]:
        """Run one Exa search; ``days`` maps to ``start_published_date``."""
        client = self._get_client()
        kwargs: dict[str, Any] = {
            "num_results": max_results,
            "contents": {"highlights": True},
            "timeout": self.timeout_s,
        }
        if days is not None:
            start = (self._today or config_today()) - timedelta(days=days)
            kwargs["start_published_date"] = f"{start.isoformat()}T00:00:00.000Z"
        try:
            response = _retrying(self.name, self.max_retries, self._sleep)(
                lambda: client.search(query, **kwargs)
            )
        except Exception as exc:
            raise _provider_error("Exa", exc, self.max_retries) from exc
        rows = getattr(response, "results", None) or []
        mapped = (
            {
                "url": getattr(row, "url", None),
                "title": getattr(row, "title", None),
                "snippet": " … ".join(getattr(row, "highlights", None) or [])
                or (getattr(row, "text", None) or "")[:_SNIPPET_MAX],
                "published": getattr(row, "published_date", None),
                "score": getattr(row, "score", None),
            }
            for row in rows
        )
        return _results(mapped, source=self.name, query=query)[:max_results]


def _load_rows(path: Path) -> list[Any]:
    """The raw result items of a results JSON file (see :func:`load_results`)."""
    rows, _ = _load_file(path)
    return rows


def _load_file(path: Path) -> tuple[list[Any], Any]:
    """``(raw result items, the whole JSON value)`` of a results file."""
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        raise SchemaValidationError(
            f"找不到搜索结果文件 `{path}`。",
            why="文件不存在或路径写错了。",
            fix="先运行 `landed intel search <公司>`，它会打印结果文件的路径。",
            code="file_not_found",
            title="找不到搜索结果",
            details={"path": str(path)},
        ) from None
    except OSError as exc:
        raise SchemaValidationError(
            f"搜索结果文件 `{Path(path).name}` 读不出来。",
            why=f"{type(exc).__name__}: {exc}",
            fix=_RESULTS_SHAPE,
            details={"path": str(path)},
        ) from exc
    return _decode_file(raw, Path(path))


def _decode_file(raw: bytes, path: Path) -> tuple[list[Any], Any]:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SchemaValidationError(
            f"搜索结果文件 `{Path(path).name}` 不是有效的 JSON。",
            why=f"{type(exc).__name__}: {exc}",
            fix=_RESULTS_SHAPE,
            details={"path": str(path)},
        ) from exc
    rows = data.get("results") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise SchemaValidationError(
            f"搜索结果文件 `{Path(path).name}` 里没有结果列表。",
            why='需要一个列表，或带 `"results": [...]` 的对象。',
            fix=_RESULTS_SHAPE,
            details={"path": str(path)},
        )
    return rows, data


def _parse_row(row: Any) -> SearchResult | None:
    item = {"url": row} if isinstance(row, str) else row
    if not isinstance(item, dict):
        return None
    try:
        return SearchResult.model_validate(item)
    except (ValueError, TypeError):
        return None


def load_results(path: Path) -> list[SearchResult]:
    """Read search results from JSON: a list, ``{"results": [...]}`` or a ``--json`` envelope.

    Items are result objects (at least ``url``) or bare URL strings; unusable items (no http(s)
    URL) are skipped.

    Raises:
        SchemaValidationError: the file is missing, not JSON, or has no result list.
    """
    return [result for row in _load_rows(path) if (result := _parse_row(row)) is not None]


def results_from_bytes(raw: bytes, path: Path) -> list[SearchResult]:
    """:func:`load_results` on bytes already read (and checked) from ``path``.

    ``intel fetch --from`` hashes the bytes it trusts and parses those same bytes, so the file
    cannot change between the check and the read.
    """
    rows, _ = _decode_file(raw, path)
    return [result for row in rows if (result := _parse_row(row)) is not None]


class FixtureSearch:
    """Replays recorded results from a JSON file (offline ``--fixture``; tests).

    The file has the :func:`load_results` shape; an item may list ``match`` keywords and is then
    only returned for queries containing one of them (case-insensitive). ``calls`` records every
    query, so tests can check the query plan. A top-level ``"company"`` names the company the
    results were recorded for (``company``; ``prep run --fixture`` refuses another company).

    Raises:
        SchemaValidationError: the file is missing or malformed.
    """

    name = "fixture"

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._rows: list[tuple[SearchResult, list[str]]] = []
        rows, data = _load_file(self.path)
        named = data.get("company") if isinstance(data, dict) else None
        self.company: str | None = single_line(named) if isinstance(named, str) else None
        for row in rows:
            result = _parse_row(row)
            if result is None:
                continue
            match = row.get("match") if isinstance(row, dict) else None
            keywords = [str(m).casefold() for m in match] if isinstance(match, list) else []
            self._rows.append((result, keywords))
        self.calls: list[str] = []

    def search(
        self, query: str, *, max_results: int = 5, days: int | None = None
    ) -> list[SearchResult]:
        """The recorded results whose ``match`` keywords occur in ``query`` (all when none)."""
        del days
        self.calls.append(query)
        folded = query.casefold()
        picked = [
            result.model_copy(update={"source": result.source or self.name, "queries": [query]})
            for result, keywords in self._rows
            if not keywords or any(keyword in folded for keyword in keywords)
        ]
        return picked[:max_results]


def prep_fix(
    job_id: str | None = None, stage: str | None = None, interview_date: date | None = None
) -> str:
    """The ``/prep`` command for one job: ``/prep <job_id> --stage OA --date 2026-12-24``.

    Stage and date are added only with a ``job_id``; without one it is plain ``/prep``. For
    user-facing text (a fix, the morning brief): never a placeholder.
    """
    if not job_id:
        return "/prep"
    parts = ["/prep", job_id]
    if stage:
        parts += ["--stage", stage]
    if interview_date is not None:
        parts += ["--date", interview_date.isoformat()]
    return " ".join(parts)


def no_key_fix(
    job_id: str | None = None, stage: str | None = None, interview_date: date | None = None
) -> str:
    """The fix for a missing search key: ``/prep`` for this job (WebSearch), or the key file.

    Names the real job (see :func:`prep_fix`) when the caller knows it; no fixture paths, no
    placeholders, and the key goes into the key file, never into a chat.
    """
    prep = prep_fix(job_id, stage, interview_date)
    first = (
        f"在 Claude Code 里运行 `{prep}`：它用 WebSearch 搜索，不需要 Key。"
        if job_id
        else "在 Claude Code 里对这个岗位运行 `/prep`：它用 WebSearch 搜索，不需要 Key。"
    )
    return f"{first}\n{_KEY_FILE_FIX}"


def get_search_client(
    settings: Settings,
    *,
    job_id: str | None = None,
    stage: str | None = None,
    interview_date: date | None = None,
) -> SearchClient:
    """Tavily when ``TAVILY_API_KEY`` is set, else Exa when ``EXA_API_KEY`` is set.

    Both configured keys are registered with the log redaction filter first, so they never show
    up in logs or in an error's ``why``. ``job_id`` / ``stage`` / ``interview_date`` only shape
    the error's fix (:func:`no_key_fix`).

    Raises:
        MissingCredentialError: neither key is configured (the fix names ``/prep`` for the job,
            which searches with WebSearch, and the key file).
    """
    tavily = settings.tavily_api_key.get_secret_value() if settings.tavily_api_key else ""
    exa = settings.exa_api_key.get_secret_value() if settings.exa_api_key else ""
    register_secrets(tavily, exa)
    if tavily:
        return TavilySearch(tavily)
    if exa:
        return ExaSearch(exa, today=config_today(settings))
    raise MissingCredentialError(
        "没有配置搜索服务的 API Key，无法联网搜索面经。",
        why="联网搜索需要 Tavily 或 Exa 的 API Key，现在两个都没有配置。",
        fix=no_key_fix(job_id, stage, interview_date),
        title="缺少搜索 Key",
        details={"providers": ["tavily", "exa"], "alternative": "claude_websearch_or_mcp"},
    )


# ── queries ─────────────────────────────────────────────────────────────────────────────────


def normalize_stage(stage: str | None) -> str | None:
    """``OA`` / ``Screen`` / ``Onsite`` for a stage name or alias (``phone`` → ``Screen``).

    Returns None for an empty value; raises ``ValueError`` for anything unknown.
    """
    if stage is None or not str(stage).strip():
        return None
    key = re.sub(r"[\s_]+", "-", str(stage).strip().casefold())
    for value in STAGES:
        if key == value.casefold():
            return value
    if key in _STAGE_ALIASES:
        return _STAGE_ALIASES[key]
    msg = f"未知的面试阶段 `{stage}`，可选：{' / '.join(STAGES)}"
    raise ValueError(msg)


_STAGE_QUERIES: dict[str, tuple[str, ...]] = {
    "OA": ("{c} online assessment OA {r}", "{c} OA HackerRank CodeSignal questions"),
    "Screen": ("{c} phone screen technical interview {r}", "{c} recruiter screen questions"),
    "Onsite": ("{c} onsite interview loop {r}", "{c} onsite system design behavioral"),
}


def _role_terms(role: str | None) -> str:
    text = single_line(role or "")
    text = re.sub(r"[\"“”]", "", text)
    return text[:_QUERY_ROLE_MAX].strip(" ,;-")


def build_intel_queries(
    company: str, role: str | None = None, stage: str | None = None
) -> list[str]:
    """The query plan: company + role × interview questions / 面经 / system design / OA / BQ.

    The company is quoted for an exact-name match; stage-specific queries come first. Duplicates
    and empty parts are removed.
    """
    name = single_line(company).replace('"', "").strip()
    if not name:
        msg = "公司名不能为空"
        raise ValueError(msg)
    quoted = f'"{name}"'
    role_text = _role_terms(role)
    plan: list[str] = []
    normalized = normalize_stage(stage) if stage else None
    if normalized:
        plan.extend(q.format(c=quoted, r=role_text) for q in _STAGE_QUERIES[normalized])
    plan.extend(
        [
            f"{quoted} {role_text} interview questions",
            f"{quoted} {role_text} 面经",
            f"{quoted} system design interview",
            f"{quoted} behavioral interview questions values",
            f"{quoted} interview process rounds",
        ]
    )
    if normalized != "OA":
        plan.append(f"{quoted} online assessment OA")
    seen: set[str] = set()
    queries: list[str] = []
    for query in plan:
        cleaned = " ".join(query.split())
        if cleaned.casefold() not in seen:
            seen.add(cleaned.casefold())
            queries.append(cleaned)
    return queries


def search_all(
    client: SearchClient,
    queries: Sequence[str],
    *,
    max_results: int = 5,
    days: int | None = None,
    min_interval_s: float = 1.0,
    errors: list[str] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> list[SearchResult]:
    """Run every query (rate-limited) and merge the results, de-duplicated by normalised URL.

    The first occurrence of a URL wins (provider rank order); later hits only add their query to
    ``queries``. A failing query is skipped (its message goes to ``errors``) unless every query
    fails, which re-raises the last error.

    Raises:
        ExternalServiceError: every query failed.
    """
    merged: dict[str, SearchResult] = {}
    last_call: float | None = None
    failures: list[LandedError] = []
    for query in queries:
        if last_call is not None and min_interval_s > 0:
            wait = min_interval_s - (clock() - last_call)
            if wait > 0:
                sleep(wait)
        last_call = clock()
        try:
            hits = client.search(query, max_results=max_results, days=days)
        except LandedError as err:
            failures.append(err)
            if errors is not None:
                errors.append(f"{query}: {err.what}")
            logger.info("Search query failed (%s): %s", err.code, query)
            continue
        for hit in hits:
            key = hit.key
            if key in merged:
                known = merged[key]
                for found_by in hit.queries or [query]:
                    if found_by not in known.queries:
                        known.queries.append(found_by)
            else:
                merged[key] = hit.model_copy(update={"queries": list(hit.queries or [query])})
    if failures and len(failures) == len(queries):
        raise failures[-1]
    return list(merged.values())
