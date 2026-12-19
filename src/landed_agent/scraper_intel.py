"""Fetch interview-intel pages as clean, inert Markdown with a 7-day cache (INTERFACES §7).

* :func:`fetch_markdown` takes URLs (search results), serves fresh copies from the cache and
  fetches the rest through an injectable ``fetcher``; the default is :class:`Crawl4AIFetcher`
  (crawl4ai ``AsyncWebCrawler`` + ``PruningContentFilter`` → ``fit_markdown``, verified against
  crawl4ai 0.9.6, LIBRARY_APIS §3). :class:`FixtureFetcher` serves recorded pages offline.
* The cache is one ``<url_hash>.md`` (cleaned Markdown) plus one ``<url_hash>.json`` (source URL,
  title, fetch time, status) per page under ``vault/.landed/intel/``; entries older than
  ``ttl_days`` are refetched. Failures are never cached. Recorded pages go to their own root,
  ``vault/.landed/intel/offline/`` (:func:`intel_cache_dir`), which a live fetch never reads;
  every entry names the root it was written for (``"root": "live" | "offline"``) and is ignored
  anywhere else, so entries from before the split (no ``root``) are refetched, never trusted.
* Web pages are untrusted data (iron rule 9). :func:`clean_markdown` removes scripts, iframes,
  styles, forms, every fenced code block (so no ``dataviewjs`` / ``tasks`` / ``query`` block can
  run), images and tracking links, then applies :func:`landed_agent.vault_io.neutralize_markdown`
  (no code spans, embeds, wikilinks, Dataview fields, Templater tags or non-http links) and caps
  the length. Every pattern is linear-time (raw input is cut at 4 × ``max_chars`` first).
* Only public ``http(s)`` URLs are fetched (:func:`check_url`): the host is NFKC / IDNA
  normalised, numeric IPv4 forms (``127.1``, ``0x7f.0.0.1``, ``2130706433``) are parsed the way
  browsers do, IPv6 literals with an embedded IPv4 (mapped, NAT64, 6to4) are checked against it,
  and local names / wildcard-DNS services (``*.nip.io``, ``localtest.me``) are refused. A live
  fetch also resolves the host (injectable ``resolver``) and refuses any non-public address
  before anything is sent. The headless browser runs without JavaScript by default.
* Limits (what is *not* refused): the later hops of a redirect chain and crawl4ai's robots.txt
  GET (its own aiohttp client, which follows redirects) run outside :func:`request_guard`, so
  a blind GET to a local host can still leave when a public page or its robots.txt redirects
  there; Landed only drops the content afterwards (a page whose final URL fails the check is
  never kept). DNS can also change between the check and the fetch (rebinding); the check
  narrows the window, it cannot close it.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import re
import socket
import time
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel

from landed_agent.errors import ConfigError, SchemaValidationError
from landed_agent.logging_setup import redact
from landed_agent.schemas import single_line
from landed_agent.search_client import ascii_host, canonical_url, looks_like_injection
from landed_agent.vault_io import atomic_write_text, neutralize_markdown

__all__ = [
    "DEFAULT_MAX_CHARS",
    "DEFAULT_TTL_DAYS",
    "OFFLINE_DIR",
    "Crawl4AIFetcher",
    "FetchedPage",
    "Fetcher",
    "FixtureFetcher",
    "IntelDoc",
    "Resolver",
    "cached_doc",
    "check_url",
    "clean_markdown",
    "fetch_markdown",
    "html_to_markdown",
    "intel_cache_dir",
    "looks_like_injection",
    "request_guard",
    "system_resolver",
]

logger = logging.getLogger(__name__)

DEFAULT_TTL_DAYS = 7
#: sub-folder of the intel cache that holds recorded (``--fixture-dir``) pages
OFFLINE_DIR = "offline"
DEFAULT_MAX_CHARS = 20_000
_TITLE_MAX = 200
_ERROR_MAX = 200
_TRUNCATED = "…（内容过长，已截断）"
_CODE_OMITTED = "（代码块已省略）"
_RAW_FACTOR = 4  # raw input kept before cleaning: 4 × max_chars
_RAW_MAX = 2_000_000  # characters a live page may hand to the cleaner at most

# ── models ──────────────────────────────────────────────────────────────────────────────────


class FetchedPage(BaseModel):
    """What a fetcher returns for one URL: raw Markdown (cleaned afterwards) or an error."""

    url: str
    markdown: str = ""
    title: str = ""
    ok: bool = True
    error: str | None = None
    status_code: int | None = None
    final_url: str | None = None


#: A fetcher gets the URLs to fetch and returns one :class:`FetchedPage` per URL (any order).
Fetcher = Callable[[Sequence[str]], Sequence[FetchedPage]]


class IntelDoc(BaseModel):
    """One fetched (or cached) page: cleaned Markdown + where and when it came from.

    ``url`` is the normalised source URL (tracking parameters dropped), ``fetched_at`` the time
    the page was downloaded (UTC; for cache hits the original download time). ``suspicious`` is
    True when the page contains text that looks like instructions for an AI (it is still data).
    """

    url: str
    title: str = ""
    markdown: str = ""
    fetched_at: datetime
    from_cache: bool = False
    ok: bool = True
    error: str | None = None
    requested_url: str = ""
    status_code: int | None = None
    chars: int = 0
    suspicious: bool = False
    cache_path: str | None = None
    final_url: str | None = None


# ── untrusted-text helpers ──────────────────────────────────────────────────────────────────

_UNSAFE_CHARS = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)
_DANGEROUS_TAGS = (
    "script|style|iframe|noscript|object|embed|svg|template|canvas|audio|video|form|frameset"
    "|frame|math|head|select|textarea|button"
)
_DANGEROUS_OPEN = re.compile(rf"<(?P<name>{_DANGEROUS_TAGS})\b[^<>]{{0,2000}}>", re.IGNORECASE)
_BLANK_LINE = re.compile(r"\n[ \t]*\n")
_FENCE_OPEN = re.compile(r"^[ \t>]*(?P<fence>`{3,}|~{3,})")
# Link / image patterns never scan past the next bracket or parenthesis (linear time).
_PAREN_BODY = r"[^()\n]*(?:\([^()\n]*\)[^()\n]*)*"
_MD_IMAGE = re.compile(
    rf"!\[[^\[\]\n]*\]\({_PAREN_BODY}\)|!\[\[[^\[\]\n]*\]\]|!\[[^\[\]\n]*\]\[[^\[\]\n]*\]"
)
_MD_LINK = re.compile(
    r"(?<!!)\[(?P<text>[^\[\]\n]*)\]\([ \t]{0,20}<?(?P<url>[^()\s<>]*)>?"
    r"(?:[ \t]{1,20}\"[^\"\n]{0,300}\")?[ \t]{0,20}\)"
)
_BARE_URL = re.compile(r"(?<![(<\w])https?://[^\s<>()\[\]\"'`]+", re.IGNORECASE)
_TRACKER = re.compile(
    r"(?:^|\.)(?:doubleclick\.net|googleadservices\.com|googlesyndication\.com|google-analytics\.com"
    r"|facebook\.com/tr|bit\.ly|t\.co|lnkd\.in|tinyurl\.com|ow\.ly|buff\.ly|mailchi\.mp"
    r"|list-manage\.com|hubspotlinks\.com|sendgrid\.net|mandrillapp\.com)"
    r"|/(?:click|track|tracking|pixel|beacon|redirect|out)(?:[/?.]|$)",
    re.IGNORECASE,
)
_BLANK_RUNS = re.compile(r"\n{3,}")


def _clean_url(url: str) -> str | None:
    """``url`` without tracking parameters; None for trackers / shorteners / non-http links."""
    raw = url.strip()
    try:
        parts = urlsplit(raw)
        host = parts.hostname
    except ValueError:  # e.g. an unbalanced IPv6 bracket in untrusted text
        return None
    if parts.scheme.lower() not in {"http", "https"} or not host:
        return None
    if _TRACKER.search(f"{host}{parts.path}"):
        return None
    return canonical_url(raw)


def _link(match: re.Match[str]) -> str:
    text = match.group("text").strip()
    target = _clean_url(match.group("url"))
    if target is None or not text:
        return text
    return f"[{text}]({target})"


def _bare(match: re.Match[str]) -> str:
    url = match.group(0).rstrip(".,;:!?")
    tail = match.group(0)[len(url) :]
    cleaned = _clean_url(url)
    return (cleaned or "") + tail


def _strip_dangerous(text: str) -> str:
    """Remove script / style / iframe / form / media blocks with their content, in one pass.

    A closed block goes up to its closing tag; a self-closing tag (``<embed … />``) only
    removes itself; a tag that is never closed takes the rest of its paragraph with it. The
    closing-tag search is remembered per tag name, so the scan stays linear on hostile input
    (thousands of unclosed ``<svg>`` tags).
    """
    out: list[str] = []
    pos = 0
    closes: dict[str, tuple[int, re.Match[str] | None]] = {}
    while (match := _DANGEROUS_OPEN.search(text, pos)) is not None:
        out.append(text[pos : match.start()])
        name = match.group("name").lower()
        if match.group(0).endswith("/>"):
            out.append(" ")
            pos = match.end()
            continue
        searched_from, close = closes.get(name, (-1, None))
        stale = searched_from < 0 or searched_from > match.end()
        if stale or (close is not None and close.start() < match.end()):
            pattern = re.compile(rf"</{name}\s*>", re.IGNORECASE)
            close = pattern.search(text, match.end())
            closes[name] = (match.end(), close)
        if close is not None:
            out.append("\n")
            pos = close.end()
            continue
        blank = _BLANK_LINE.search(text, match.end())
        out.append("\n\n")
        pos = blank.end() if blank else len(text)
    out.append(text[pos:])
    return "".join(out)


def _drop_code_blocks(text: str) -> str:
    """Replace every fenced code block (closed or not) with a short placeholder line."""
    out: list[str] = []
    opened: str | None = None
    for line in text.split("\n"):
        match = _FENCE_OPEN.match(line)
        if opened is None:
            if match is not None:
                opened = match.group("fence")
                out.append(_CODE_OMITTED)
            else:
                out.append(line)
        elif (
            match is not None
            and match.group("fence")[0] == opened[0]
            and len(match.group("fence")) >= len(opened)
            and not line[match.end() :].strip()
        ):
            opened = None
    return "\n".join(out)


def _cap(text: str, max_chars: int, *, cut_before: bool = False) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text + ("\n\n" + _TRUNCATED if cut_before else "")
    cut = text.rfind("\n", 0, max_chars)
    if cut < max_chars * 0.8:
        cut = max_chars
    return text[:cut].rstrip() + "\n\n" + _TRUNCATED


def clean_markdown(md: str, *, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """Make scraped Markdown inert and compact for the vault.

    Removes ``<script>`` / ``<style>`` / ``<iframe>`` / form / media blocks with their content,
    replaces every fenced code block with ``（代码块已省略）`` (no ``dataviewjs`` or other plugin
    block can survive), drops images and embeds, strips tracking parameters from links and drops
    tracker / URL-shortener links (their text stays), then applies
    :func:`~landed_agent.vault_io.neutralize_markdown` and escapes Obsidian comments (``%%``).
    Blank-line runs are collapsed and the result is capped at ``max_chars`` (cut at a line
    boundary, ending with ``…（内容过长，已截断）``); input longer than 4 × ``max_chars`` is cut
    before any of this, so hostile pages cannot make the cleaning slow.
    """
    raw_limit = max_chars * _RAW_FACTOR if max_chars > 0 else len(md)
    cut_before = len(md) > raw_limit
    text = md[:raw_limit].replace("\r\n", "\n").replace("\r", "\n")
    text = _UNSAFE_CHARS.sub(" ", text)
    text = _strip_dangerous(text)
    text = _drop_code_blocks(text)
    text = _MD_IMAGE.sub("", text)
    text = _MD_LINK.sub(_link, text)
    text = _BARE_URL.sub(_bare, text)
    text = neutralize_markdown(text)
    text = text.replace("%%", "\\%\\%")
    lines = [line.rstrip() for line in text.split("\n")]
    text = _BLANK_RUNS.sub("\n\n", "\n".join(lines)).strip()
    return _cap(text, max_chars, cut_before=cut_before)


# ── HTML → Markdown (offline fixtures; crawl4ai does this for live pages) ───────────────────

_SKIP_TAGS = frozenset(
    {"script", "style", "iframe", "noscript", "object", "embed", "svg", "template", "head",
     "form", "button", "select", "textarea", "canvas", "audio", "video", "nav", "footer"}
)  # fmt: skip
_BREAK_TAGS = frozenset(
    {"p", "div", "section", "article", "main", "header", "br", "tr", "table", "ul", "ol",
     "blockquote", "hr", "dl", "dt", "dd"}
)  # fmt: skip
_VOID_TAGS = frozenset({"br", "hr", "img", "meta", "link", "input", "source", "wbr", "area"})


class _HtmlToMarkdown(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._skip = 0
        self._in_title = False
        self._links: list[str | None] = []
        self._in_pre = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
            return
        if tag in _SKIP_TAGS:
            if tag not in _VOID_TAGS:
                self._skip += 1
            return
        if self._skip:
            return
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.parts.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag == "pre":
            self._in_pre = True
            self.parts.append("\n```\n")
        elif tag == "code" and not self._in_pre:
            self.parts.append("`")
        elif tag == "a":
            href = dict(attrs).get("href")
            self._links.append(href)
            self.parts.append("[")
        elif tag in {"strong", "b"}:
            self.parts.append("**")
        elif tag in _BREAK_TAGS:
            self.parts.append("\n\n" if tag in {"p", "div", "section", "article"} else "\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
            return
        if tag in _SKIP_TAGS:
            if tag not in _VOID_TAGS:
                self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.parts.append("\n")
        elif tag == "pre":
            self._in_pre = False
            self.parts.append("\n```\n")
        elif tag == "code" and not self._in_pre:
            self.parts.append("`")
        elif tag == "a":
            href = self._links.pop() if self._links else None
            self.parts.append(f"]({href})" if href else "]")
        elif tag in {"strong", "b"}:
            self.parts.append("**")
        elif tag in _BREAK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if self._skip:
            return
        self.parts.append(data if self._in_pre else re.sub(r"\s+", " ", data))


def html_to_markdown(html: str) -> tuple[str, str]:
    """``(title, markdown)`` of an HTML page (stdlib parser; scripts / styles / nav dropped).

    Headings, list items, links, bold, code and paragraphs are kept; everything else becomes
    plain text. Used for the offline fixture pages; live pages are converted by crawl4ai.
    """
    parser = _HtmlToMarkdown()
    parser.feed(html)
    parser.close()
    text = "".join(parser.parts)
    text = re.sub(r"\[[ \t]*\]\([^()\n]*\)", "", text)  # empty links
    lines = [line.strip() if not line.startswith("    ") else line for line in text.split("\n")]
    markdown = _BLANK_RUNS.sub("\n\n", "\n".join(lines)).strip()
    return single_line(parser.title)[:_TITLE_MAX], markdown


# ── URL policy ──────────────────────────────────────────────────────────────────────────────

#: ``resolver(host) -> addresses`` (IP strings); :func:`system_resolver` uses ``getaddrinfo``.
Resolver = Callable[[str], Iterable[str]]

_LOCAL_NAMES = frozenset(
    {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback", "broadcasthost"}
)
_LOCAL_SUFFIXES = (
    ".local", ".localhost", ".localdomain", ".internal", ".lan", ".home", ".corp", ".intranet",
    ".arpa", ".test", ".invalid",
)  # fmt: skip
# Public wildcard-DNS services: `127.0.0.1.nip.io` resolves to 127.0.0.1.
_WILDCARD_DNS = (
    "nip.io", "sslip.io", "xip.io", "traefik.me", "localtest.me", "lvh.me", "vcap.me",
    "localhost.direct", "lacolhost.com",
)  # fmt: skip
_NUMERIC_LABEL = re.compile(r"^(?:0x[0-9a-f]*|[0-9]+)$")
_NAT64 = (ipaddress.IPv6Network("64:ff9b::/96"), ipaddress.IPv6Network("64:ff9b:1::/48"))
_REFUSED_IP = "不抓取本机、内网或保留地址"


def system_resolver(host: str) -> list[str]:
    """Every address ``host`` resolves to (``socket.getaddrinfo``); raises ``OSError``."""
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return [str(info[4][0]) for info in infos]


def _ipv4_literal(host: str) -> ipaddress.IPv4Address | None:
    """The IPv4 address a browser reads in ``host`` (``127.1``, ``0x7f.0.0.1``, ``0177.0.0.1``).

    None when the host does not end in a number (a domain name); ``ValueError`` when it ends in
    a number but is not a valid address (browsers refuse those too).
    """
    labels = host.split(".")
    if not _NUMERIC_LABEL.fullmatch(labels[-1]):
        return None
    if len(labels) > 4 or not all(_NUMERIC_LABEL.fullmatch(label) for label in labels):
        raise ValueError(host)
    numbers = []
    for label in labels:
        if label.startswith("0x"):
            numbers.append(int(label[2:] or "0", 16))
        elif len(label) > 1 and label.startswith("0"):
            numbers.append(int(label, 8))  # ValueError for 08 / 09
        else:
            numbers.append(int(label))
    *head, last = numbers
    if any(number > 255 for number in head) or last >= 256 ** (5 - len(numbers)):
        raise ValueError(host)
    value = last + sum(number * 256 ** (3 - index) for index, number in enumerate(head))
    return ipaddress.IPv4Address(value)


def _ip_reason(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str | None:
    """None for a public address; the refusal otherwise (IPv6 checks an embedded IPv4 too)."""
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if embedded is None and (any(ip in net for net in _NAT64) or int(ip) >> 32 == 0):
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if embedded is not None and not embedded.is_global:
            return _REFUSED_IP
    return None if ip.is_global else _REFUSED_IP


def _resolved_reason(host: str, resolver: Resolver) -> str | None:
    try:
        addresses = [str(address) for address in resolver(host)]
    except (OSError, UnicodeError, ValueError):
        return "域名解析失败"
    if not addresses:
        return "域名解析失败"
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address.split("%", 1)[0])
        except ValueError:
            return "域名解析出了不正确的地址"
        if _ip_reason(ip) is not None:
            return "域名指向本机、内网或保留地址"
    return None


def check_url(url: str, *, resolver: Resolver | None = None) -> str | None:  # noqa: PLR0911
    """None when ``url`` may be fetched, otherwise the reason (Chinese) it may not.

    Only ``http(s)`` URLs without credentials whose host is public: the host is NFKC / IDNA
    normalised; IPv4 in any numeric form and IPv6 literals (with embedded IPv4) must be global
    addresses; ``localhost``, local suffixes (``.local``, ``.internal``, ``.localdomain``…),
    dot-less names and wildcard-DNS services (``*.nip.io``, ``localtest.me``) are refused. With
    a ``resolver`` every address the name resolves to must be public as well.
    """
    try:
        parts = urlsplit(url.strip())
        scheme = parts.scheme.lower()
        parts.port  # noqa: B018 - raises ValueError for a malformed port
        raw_host = parts.hostname or ""
    except ValueError:
        return "链接格式不正确"
    if scheme not in {"http", "https"}:
        return "只抓取 http(s) 链接"
    if not raw_host:
        return "链接里没有域名"
    if parts.username or parts.password:
        return "链接里带有账号密码，不抓取"
    if ":" in raw_host:  # an IPv6 literal
        try:
            return _ip_reason(ipaddress.IPv6Address(raw_host.split("%", 1)[0]))
        except ValueError:
            return "链接格式不正确"
    host = (ascii_host(raw_host) or "").rstrip(".")
    if not host:
        return "链接里的域名含有不支持的字符"
    try:
        ipv4 = _ipv4_literal(host)
    except ValueError:
        return "链接格式不正确"
    if ipv4 is not None:
        return _ip_reason(ipv4)
    if "." not in host or host in _LOCAL_NAMES or host.endswith(_LOCAL_SUFFIXES):
        return "不抓取本机或内网地址"
    if any(host == name or host.endswith("." + name) for name in _WILDCARD_DNS):
        return "不抓取会解析到任意地址的测试域名"
    return _resolved_reason(host, resolver) if resolver is not None else None


# ── cache ───────────────────────────────────────────────────────────────────────────────────


def intel_cache_dir(state_dir: Path, *, offline: bool = False) -> Path:
    """The page cache: ``<state>/intel`` for live fetches, ``<state>/intel/offline`` for
    recorded pages (``--fixture-dir``, ``prep run --fixture``).

    The two never mix. A live fetch reads and writes only the live root, so a recorded page is
    never served as a live fetch, and ``prep build`` verifies sources against the offline root
    only when told the run is offline (``--offline``).
    """
    root = Path(state_dir) / "intel"
    return root / OFFLINE_DIR if offline else root


def _root_kind(cache_dir: Path) -> str:
    """``offline`` for the recorded-pages root, else ``live`` (written into every entry)."""
    return "offline" if Path(cache_dir).name == OFFLINE_DIR else "live"


def _cache_files(cache_dir: Path, url: str) -> tuple[Path, Path]:
    """``<hash>.md`` / ``<hash>.json``; hash = sha256(normalised URL)[:16], as ``url_hash``."""
    key = hashlib.sha256(canonical_url(url).encode("utf-8")).hexdigest()[:16]
    return cache_dir / f"{key}.md", cache_dir / f"{key}.json"


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _read_cache(
    cache_dir: Path, url: str, *, ttl: timedelta | None, now: datetime
) -> IntelDoc | None:
    md_path, meta_path = _cache_files(cache_dir, url)
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        markdown = md_path.read_text(encoding="utf-8")
        fetched_at = _aware(datetime.fromisoformat(str(meta["fetched_at"])))
    except (OSError, ValueError, KeyError, TypeError, UnicodeDecodeError):
        return None
    if not isinstance(meta, dict) or canonical_url(str(meta.get("url", ""))) != url:
        return None
    if meta.get("root") != _root_kind(cache_dir):  # written for the other root, or before the split
        return None
    if ttl is not None and (now - fetched_at >= ttl or fetched_at > now + timedelta(minutes=5)):
        return None
    title = single_line(str(meta.get("title") or ""))[:_TITLE_MAX]
    return IntelDoc(
        url=url,
        title=title,
        markdown=markdown,
        fetched_at=fetched_at,
        from_cache=True,
        requested_url=url,
        status_code=meta.get("status_code") if isinstance(meta.get("status_code"), int) else None,
        chars=len(markdown),
        suspicious=meta.get("suspicious") is True
        or looks_like_injection(markdown)
        or looks_like_injection(title),
        cache_path=str(md_path),
        final_url=meta["final_url"] if isinstance(meta.get("final_url"), str) else None,
    )


def cached_doc(cache_dir: Path, url: str) -> IntelDoc | None:
    """The cached copy of ``url`` regardless of its age (None when it was never fetched).

    ``suspicious`` is recomputed from the cached Markdown and title, so a summary cannot clear
    it. Used to verify the sources a ``prep build`` summary cites.
    """
    if not url:
        return None
    return _read_cache(Path(cache_dir), canonical_url(url), ttl=None, now=datetime.now(UTC))


def _write_cache(cache_dir: Path, doc: IntelDoc) -> str:
    md_path, meta_path = _cache_files(cache_dir, doc.url)
    meta = {
        "url": doc.url,
        "requested_url": doc.requested_url,
        "title": doc.title,
        "fetched_at": doc.fetched_at.isoformat(),
        "status_code": doc.status_code,
        "final_url": doc.final_url,
        "chars": doc.chars,
        "suspicious": doc.suspicious,
        "cleaned": True,
        "root": _root_kind(cache_dir),
    }
    atomic_write_text(md_path, doc.markdown + "\n")
    atomic_write_text(meta_path, json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    return str(md_path)


# ── fetching ────────────────────────────────────────────────────────────────────────────────


def _unique(urls: Iterable[str]) -> list[tuple[str, str]]:
    """``(normalised, original)`` pairs, first occurrence of each normalised URL kept."""
    seen: set[str] = set()
    pairs: list[tuple[str, str]] = []
    for raw in urls:
        text = single_line(str(raw))
        if not text:
            continue
        key = canonical_url(text) if "://" in text else text
        if key not in seen:
            seen.add(key)
            pairs.append((key, text))
    return pairs


def _first_heading(markdown: str) -> str:
    for line in markdown.split("\n"):
        stripped = line.strip()
        if stripped.startswith("#"):
            return single_line(stripped.lstrip("#").replace("\\", ""))[:_TITLE_MAX]
    return ""


def _failed(url: str, requested: str, error: str, now: datetime) -> IntelDoc:
    return IntelDoc(
        url=url,
        requested_url=requested,
        fetched_at=now,
        ok=False,
        error=redact(single_line(error))[:_ERROR_MAX] or "抓取失败",
    )


def fetch_markdown(
    urls: Sequence[str],
    *,
    cache_dir: Path,
    ttl_days: int = DEFAULT_TTL_DAYS,
    fetcher: Fetcher | None = None,
    now: datetime | None = None,
    max_chars: int = DEFAULT_MAX_CHARS,
    refresh: bool = False,
    resolver: Resolver | None = None,
) -> list[IntelDoc]:
    """One :class:`IntelDoc` per distinct URL (input order), from the cache or the ``fetcher``.

    URLs are de-duplicated by normalised form (tracking parameters dropped). A cached copy younger
    than ``ttl_days`` is used unless ``refresh``; everything else is fetched in one ``fetcher``
    call (default :class:`Crawl4AIFetcher`), cleaned with :func:`clean_markdown` and cached.
    Refused URLs (see :func:`check_url`), fetch errors and empty pages come back with
    ``ok=False`` and an ``error`` and are not cached.

    Before a URL is fetched its host is resolved with ``resolver`` (default: the system resolver
    for the live crawl4ai fetcher, none for an injected fetcher) and refused when any address is
    not public. A page whose ``final_url`` (after redirects) fails the same check is dropped:
    the redirect hops themselves were already sent, only their content is discarded.
    """
    resolve = resolver if resolver is not None else (system_resolver if fetcher is None else None)
    moment = _aware(now) if now is not None else datetime.now(UTC)
    ttl = timedelta(days=ttl_days)
    cache_dir = Path(cache_dir)
    docs: dict[str, IntelDoc] = {}
    order: list[str] = []
    to_fetch: list[tuple[str, str]] = []
    for key, original in _unique(urls):
        order.append(key)
        reason = check_url(original)
        if reason is not None:
            docs[key] = _failed(key, original, reason, moment)
            continue
        cached = None if refresh else _read_cache(cache_dir, key, ttl=ttl, now=moment)
        if cached is not None:
            docs[key] = cached
            continue
        reason = check_url(original, resolver=resolve) if resolve is not None else None
        if reason is not None:
            docs[key] = _failed(key, original, reason, moment)
        else:
            to_fetch.append((key, original))
    if to_fetch:
        live = fetcher or Crawl4AIFetcher(resolver=resolve or system_resolver)
        pages = live([original for _, original in to_fetch])
        by_url: dict[str, FetchedPage] = {}
        for fetched in pages:
            by_url.setdefault(canonical_url(fetched.url), fetched)
        for key, original in to_fetch:
            page = by_url.get(key)
            if page is None:
                docs[key] = _failed(key, original, "抓取器没有返回这个网址", moment)
            elif not page.ok:
                docs[key] = _failed(key, original, page.error or "抓取失败", moment)
            elif page.final_url and (moved := check_url(page.final_url, resolver=resolve)):
                docs[key] = _failed(key, original, f"网页跳转到了不允许的地址（{moved}）", moment)
            else:
                docs[key] = _store(
                    cache_dir, page, key=key, original=original, moment=moment, max_chars=max_chars
                )
    return [docs[key] for key in order]


def _store(
    cache_dir: Path,
    page: FetchedPage,
    *,
    key: str,
    original: str,
    moment: datetime,
    max_chars: int,
) -> IntelDoc:
    markdown = clean_markdown(page.markdown, max_chars=max_chars)
    if not markdown.strip():
        return _failed(key, original, "页面没有可用的正文", moment)
    title = single_line(page.title)[:_TITLE_MAX] or _first_heading(markdown)
    doc = IntelDoc(
        url=key,
        title=title,
        markdown=markdown,
        fetched_at=moment,
        requested_url=original,
        status_code=page.status_code,
        chars=len(markdown),
        suspicious=looks_like_injection(markdown) or looks_like_injection(title),
        final_url=page.final_url,
    )
    try:
        doc.cache_path = _write_cache(cache_dir, doc)
    except Exception as exc:  # a read-only cache never blocks the fetch itself
        logger.warning("Could not cache %s (%s).", key, type(exc).__name__)
    return doc


# ── fetchers ────────────────────────────────────────────────────────────────────────────────


class FixtureFetcher:
    """Serves recorded pages from a directory (offline ``--fixture-dir``; tests).

    ``index.json`` maps URLs to files: ``{"pages": {"https://…": "page.md", …}}``. ``.html``
    files are converted with :func:`html_to_markdown`; ``.md`` / ``.txt`` are used as they are
    (a leading ``# heading`` becomes the title). URLs not in the index fail with an error.
    ``calls`` records every batch of URLs requested.
    """

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        index_path = self.directory / "index.json"
        try:
            data = json.loads(index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SchemaValidationError(
                f"离线网页目录 `{self.directory}` 里没有可用的 `index.json`。",
                why=f"{type(exc).__name__}: {exc}",
                fix='在目录里放一个 `index.json`：`{"pages": {"https://…": "page.md"}}`。',
                code="fixture_invalid",
                title="离线数据有误",
                details={"path": str(index_path)},
            ) from exc
        pages = data.get("pages", {}) if isinstance(data, dict) else {}
        self._pages = {canonical_url(str(url)): str(name) for url, name in pages.items()}
        self.calls: list[list[str]] = []

    def __call__(self, urls: Sequence[str]) -> list[FetchedPage]:
        """Return the recorded page for each URL (``ok=False`` when it is not recorded)."""
        self.calls.append(list(urls))
        found: list[FetchedPage] = []
        for url in urls:
            name = self._pages.get(canonical_url(url))
            path = (self.directory / name).resolve() if name else None
            if (
                path is None
                or not path.is_relative_to(self.directory.resolve())
                or not path.is_file()
            ):
                found.append(FetchedPage(url=url, ok=False, error="离线数据里没有这个网址"))
                continue
            text = path.read_text(encoding="utf-8")
            if path.suffix.lower() in {".html", ".htm"}:
                title, markdown = html_to_markdown(text)
            else:
                title, markdown = _first_heading(text), text
            found.append(FetchedPage(url=url, markdown=markdown, title=title, status_code=200))
        return found


_INERT_SCHEMES = frozenset({"data", "blob", "about"})


def request_guard(resolver: Resolver | None = None) -> Callable[..., Any]:
    """A crawl4ai ``on_page_context_created`` hook that blocks requests to non-public hosts.

    crawl4ai 0.9.6 calls ``hook(page, context=context, config=config)`` once a page exists,
    before navigating. The hook routes every request of the browser context
    (``context.route("**/*", handler)``, once per context) through :func:`check_url` with
    ``resolver`` (default: the system resolver): an http(s) request to a local, private or
    look-alike host — or a name resolving to one — is aborted (``blockedbyclient``), as is any
    scheme other than http(s) / ``data:`` / ``blob:`` / ``about:``; allowed requests go on with
    ``route.fallback()`` so crawl4ai's own blocking routes still run. Decisions are cached per
    origin. Playwright hands a handler only the first URL of a redirect chain: later hops are
    sent without passing here (a blind GET can still reach a local host), so the final URL of
    the page is checked again afterwards and its content dropped (:func:`fetch_markdown`).
    crawl4ai's robots.txt check uses its own aiohttp client and never passes here either.
    """
    resolve = resolver or system_resolver
    decided: dict[str, bool] = {}

    def allowed(url: str) -> bool:
        try:
            parts = urlsplit(url)
            scheme = parts.scheme.lower()
            origin = f"{scheme}://{parts.netloc.lower()}"
        except ValueError:
            return False
        if scheme in _INERT_SCHEMES:
            return True
        if origin not in decided:
            decided[origin] = check_url(f"{origin}/", resolver=resolve) is None
        return decided[origin]

    async def handle(route: Any) -> None:
        url = str(route.request.url)
        if await asyncio.to_thread(allowed, url):  # DNS off the event loop
            await route.fallback()  # crawl4ai's own text_mode blocks (images, fonts) still apply
        else:
            logger.info("Blocked a page sub-request to a non-public host.")
            await route.abort("blockedbyclient")

    async def hook(page: Any, context: Any = None, **kwargs: Any) -> Any:
        del kwargs
        target = context if context is not None else page
        if not getattr(target, "_landed_request_guard", False):
            await target.route("**/*", handle)
            target._landed_request_guard = True
        return page

    return hook


class Crawl4AIFetcher:
    """Default fetcher: one headless crawl4ai browser for the whole batch.

    ``BrowserConfig(headless=True, text_mode=True, java_script_enabled=False,
    ignore_https_errors=False)`` (crawl4ai's defaults are JavaScript on and TLS errors
    ignored) and ``CrawlerRunConfig(cache_mode=BYPASS, check_robots_txt=True,
    exclude_all_images=True, remove_forms=True, excluded_tags=[script, style, iframe, …],
    page_timeout=…)`` with a ``DefaultMarkdownGenerator(content_filter=
    PruningContentFilter(threshold=0.48))``; the page text is ``fit_markdown`` (falling back to
    ``raw_markdown``), capped at 2 M characters, and ``redirected_url`` becomes ``final_url``
    (re-checked by :func:`fetch_markdown`).

    Without JavaScript a page can still make the browser load iframes, stylesheets, fonts or a
    meta refresh, so every request the page makes goes through :func:`request_guard`
    (``resolver``): requests to local / private hosts are aborted before they leave, except
    redirect hops and the robots.txt GET (``check_robots_txt=True``: crawl4ai fetches
    ``/robots.txt`` of the already-checked host with aiohttp, which follows redirects), whose
    content is dropped but whose request is sent (see :func:`request_guard`). Requests
    are spaced by ``min_interval_s``; each one is bounded by ``timeout_s`` and retried
    ``retries`` times when it fails without a 4xx status.

    Raises:
        ConfigError: crawl4ai is missing, or its crawler cannot take the request guard.
    """

    def __init__(
        self,
        *,
        timeout_s: float = 30.0,
        min_interval_s: float = 1.0,
        retries: int = 1,
        javascript: bool = False,
        sleep: Callable[[float], Any] = asyncio.sleep,
        resolver: Resolver | None = None,
    ) -> None:
        self.timeout_s = timeout_s
        self.min_interval_s = min_interval_s
        self.retries = retries
        self.javascript = javascript
        self._sleep = sleep
        self.resolver = resolver

    def __call__(self, urls: Sequence[str]) -> list[FetchedPage]:
        """Fetch ``urls`` one after the other in a single browser session."""
        if not urls:
            return []
        return asyncio.run(self._fetch_all(list(urls)))

    async def _fetch_all(self, urls: list[str]) -> list[FetchedPage]:
        try:
            from crawl4ai import (  # noqa: PLC0415 - optional extra, heavy import
                AsyncWebCrawler,
                BrowserConfig,
                CacheMode,
                CrawlerRunConfig,
                DefaultMarkdownGenerator,
                PruningContentFilter,
            )
        except ImportError as exc:  # pragma: no cover - the dev environment has the extra
            raise ConfigError(
                "没有安装 crawl4ai，无法抓取网页。",
                why="缺少可选依赖 `intel`（crawl4ai 包）。",
                fix="运行 `uv sync --extra intel` 和 `crawl4ai-setup`（安装浏览器）。",
                code="missing_dependency",
                title="缺少抓取组件",
            ) from exc
        browser = BrowserConfig(
            headless=True,
            verbose=False,
            text_mode=True,
            java_script_enabled=self.javascript,
            ignore_https_errors=False,
        )
        run_config = CrawlerRunConfig(
            cache_mode=CacheMode.BYPASS,
            page_timeout=int(self.timeout_s * 1000),
            verbose=False,
            check_robots_txt=True,
            exclude_all_images=True,
            remove_forms=True,
            excluded_tags=["script", "style", "iframe", "noscript", "form", "nav", "footer"],
            markdown_generator=DefaultMarkdownGenerator(
                content_filter=PruningContentFilter(threshold=0.48, threshold_type="fixed")
            ),
        )
        pages: list[FetchedPage] = []
        last: float | None = None
        async with AsyncWebCrawler(config=browser) as crawler:
            set_hook = getattr(getattr(crawler, "crawler_strategy", None), "set_hook", None)
            if set_hook is None:
                raise ConfigError(
                    "这个版本的 crawl4ai 不支持拦截网页的子请求，没有抓取。",
                    why="Landed 需要 crawl4ai 的 `on_page_context_created` 钩子来阻止网页访问"
                    "本机或内网地址。",
                    fix="运行 `uv sync --extra intel` 安装锁定的 crawl4ai 版本后重试。",
                    code="unsupported_crawler",
                    title="抓取组件版本不对",
                )
            set_hook("on_page_context_created", request_guard(self.resolver))
            for url in urls:
                for attempt in range(self.retries + 1):
                    if last is not None and self.min_interval_s > 0:
                        wait = self.min_interval_s - (time.monotonic() - last)
                        if wait > 0:
                            await self._sleep(wait)
                    last = time.monotonic()
                    page = await self._fetch_one(crawler, url, run_config)
                    status = page.status_code
                    if page.ok or (status is not None and 400 <= status < 500):
                        break
                    if attempt < self.retries:
                        logger.info("Fetch failed for one page; retrying (%s).", page.error)
                pages.append(page)
        return pages

    async def _fetch_one(self, crawler: Any, url: str, run_config: Any) -> FetchedPage:
        try:
            result = await asyncio.wait_for(
                crawler.arun(url=url, config=run_config), timeout=self.timeout_s + 15
            )
        except TimeoutError:
            return FetchedPage(url=url, ok=False, error=f"超过 {self.timeout_s:.0f} 秒没有响应")
        except Exception as exc:
            return FetchedPage(url=url, ok=False, error=f"{type(exc).__name__}: {exc}")
        status = getattr(result, "status_code", None)
        if not getattr(result, "success", False):
            message = getattr(result, "error_message", None) or "抓取失败"
            return FetchedPage(url=url, ok=False, error=str(message), status_code=status)
        markdown = getattr(result, "markdown", None)
        text = ""
        if markdown is not None:
            text = (
                getattr(markdown, "fit_markdown", None)
                or getattr(markdown, "raw_markdown", None)
                or str(markdown)
            )
        metadata = getattr(result, "metadata", None) or {}
        title = str(metadata.get("title") or "") if isinstance(metadata, dict) else ""
        final = getattr(result, "redirected_url", None)
        return FetchedPage(
            url=url,
            markdown=str(text)[:_RAW_MAX],
            title=title,
            status_code=status,
            final_url=str(final) if final else None,
        )
