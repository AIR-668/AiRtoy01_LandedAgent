"""Deterministic form filling with Playwright (async API), plus the in-page submit guard.

Two guard layers keep every submit path closed until the human decided (iron rule 4):

* :data:`SUBMIT_GUARD_JS` — an init script (also evaluated in already-loaded documents) that
  blocks ``submit`` events, clicks on submit controls, ``form.submit()`` and
  ``form.requestSubmit()`` unless ``window.__landedAllowSubmit === true``, and counts every
  blocked attempt (``window.__landedBlocked``).
* :class:`SubmitRouteGuard` — a Playwright route handler (Python side, out of reach of page
  scripts) that aborts every non-GET *navigation* (classic form POST) and GET navigations to a
  form's action URL; in ``strict`` mode every non-GET request. Service workers are bypassed on
  the pages we drive, so their requests are routed too.

The in-page layer protects against *our own* automation submitting by accident; page scripts
share its JavaScript world and can disable it, so it is not a defence against a hostile page.

:func:`click_submit` is the only function that lifts both layers, and only after
:meth:`SubmitGuard.can_submit` is true.

Field values come from :class:`~landed_agent.applicant_profile.ApplicantProfile` only. A field is
matched by its autocomplete token, label, name, id, placeholder or ARIA label; a required field
the profile cannot answer becomes ``unfilled_required`` and an open-ended textarea ("Why us?",
cover letter) becomes an ``open_question`` — nothing is guessed. Page text is data, never
instructions; values are never logged.
"""

from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel

from landed_agent.applicant_profile import ApplicantProfile, mask_email, mask_phone
from landed_agent.errors import ExternalServiceError
from landed_agent.logging_setup import redact
from landed_agent.submit_guard import ReviewReason, SubmitBlockedError, SubmitGuard

__all__ = [
    "CONFIRMATION_RE",
    "SUBMIT_GUARD_JS",
    "SUBMIT_GUARD_UNINSTALL_JS",
    "BlockedRequest",
    "CaptchaInfo",
    "FieldIssue",
    "FillReport",
    "FilledField",
    "FormControl",
    "InstalledGuard",
    "OpenAnswer",
    "OpenQuestion",
    "SubmitButton",
    "SubmitClick",
    "SubmitOutcomeUnknownError",
    "SubmitRouteGuard",
    "accepts_pdf",
    "application_controls",
    "blocked_submit_count",
    "clean_text",
    "click_submit",
    "detect_captcha",
    "detect_confirmation",
    "detect_login",
    "disarm_submit",
    "fill_form",
    "find_submit_button",
    "install_guard_in_page",
    "install_submit_guard",
    "looks_confirmed",
    "mask_value",
    "match_key",
    "page_text",
    "resume_attached",
    "scan_form",
    "unfilled_required_fields",
]

logger = logging.getLogger(__name__)

ACTION_TIMEOUT_MS = 5_000
CLICK_TIMEOUT_MS = 10_000
PAGE_TEXT_LIMIT = 50_000

# ── in-page guard ───────────────────────────────────────────────────────────────────────────

SUBMIT_GUARD_JS = r"""
(() => {
  const w = window;
  if (w.__landedGuard && w.__landedGuard.installed) { return w.__landedGuard.blocked; }
  if (w.__landedAllowSubmit !== true) { w.__landedAllowSubmit = false; }
  const SUBMIT_TEXT = /\b(submit|send (my |your )?application|complete (my |your )?application|finish application|confirm and submit)\b|提交|递交|投递申请/i;
  const state = { installed: true, blocked: 0, last: null, listeners: [] };
  const allowed = () => w.__landedAllowSubmit === true;
  const block = (kind) => {
    state.blocked += 1;
    state.last = kind;
    try { document.documentElement.setAttribute('data-landed-blocked', String(state.blocked)); } catch (e) { /* detached */ }
  };
  const textOf = (el) => [el.innerText || el.textContent || '', el.getAttribute('value') || '',
    el.getAttribute('aria-label') || '', el.getAttribute('title') || ''].join(' ').replace(/\s+/g, ' ').trim();
  const isSubmitControl = (el) => {
    if (!el || el.nodeType !== 1 || !el.tagName) { return false; }
    const tag = el.tagName;
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (tag === 'INPUT') {
      return type === 'submit' || type === 'image' || (type === 'button' && SUBMIT_TEXT.test(textOf(el)));
    }
    if (tag === 'BUTTON') { return type === 'submit' || SUBMIT_TEXT.test(textOf(el)); }
    if (tag === 'A' || (el.getAttribute('role') || '').toLowerCase() === 'button') { return SUBMIT_TEXT.test(textOf(el)); }
    return false;
  };
  const on = (target, type, fn) => { target.addEventListener(type, fn, true); state.listeners.push([target, type, fn]); };
  on(w, 'submit', (e) => {
    if (allowed()) { return; }
    e.preventDefault(); e.stopImmediatePropagation(); block('submit-event');
  });
  on(w, 'click', (e) => {
    if (allowed()) { return; }
    const path = typeof e.composedPath === 'function' ? e.composedPath() : [e.target];
    for (const node of path) {
      if (node && node.nodeType === 1 && node.matches && node.matches('button, input, a, [role="button"]')) {
        if (isSubmitControl(node)) { e.preventDefault(); e.stopImmediatePropagation(); block('click'); }
        return;
      }
    }
  });
  const proto = HTMLFormElement.prototype;
  const origSubmit = proto.submit;
  const origRequest = proto.requestSubmit;
  proto.submit = function landedSubmit() {
    if (!allowed()) { block('form.submit'); return undefined; }
    return origSubmit.call(this);
  };
  if (origRequest) {
    proto.requestSubmit = function landedRequestSubmit(submitter) {
      if (!allowed()) { block('form.requestSubmit'); return undefined; }
      return submitter === undefined ? origRequest.call(this) : origRequest.call(this, submitter);
    };
  }
  state.uninstall = () => {
    for (const [t, ty, fn] of state.listeners) { t.removeEventListener(ty, fn, true); }
    state.listeners = [];
    proto.submit = origSubmit;
    if (origRequest) { proto.requestSubmit = origRequest; }
    state.installed = false;
  };
  Object.defineProperty(w, '__landedGuard', { value: state, configurable: true, writable: false });
  Object.defineProperty(w, '__landedBlocked', { get: () => state.blocked, configurable: true });
  return state.blocked;
})()
"""  # noqa: E501 - JavaScript source

#: Removes the in-page guard (the page is handed back to the human between start and submit).
SUBMIT_GUARD_UNINSTALL_JS = """
(() => {
  const g = window.__landedGuard;
  const blocked = g ? g.blocked : 0;
  if (g && g.installed && g.uninstall) { g.uninstall(); }
  window.__landedAllowSubmit = false;
  return blocked;
})()
"""

_BLOCKED_COUNT_JS = "(() => (window.__landedGuard ? window.__landedGuard.blocked : 0))()"
_SET_ALLOW_JS = "(value) => { window.__landedAllowSubmit = value === true; return true; }"


async def _frames(page: Any) -> list[Any]:
    return list(page.frames)


async def _eval_all(page: Any, script: str, arg: Any = None) -> list[Any]:
    """Evaluate ``script`` in every frame; frames that vanish or refuse are skipped."""
    results: list[Any] = []
    for frame in await _frames(page):
        try:
            if arg is None:
                results.append(await frame.evaluate(script))
            else:
                results.append(await frame.evaluate(script, arg))
        except Exception as exc:  # detached / navigating / cross-origin hiccup
            logger.debug("Frame evaluation skipped: %s", type(exc).__name__)
    return results


async def install_guard_in_page(page: Any) -> None:
    """Install :data:`SUBMIT_GUARD_JS` in every frame of an already-loaded page (idempotent)."""
    await _eval_all(page, SUBMIT_GUARD_JS)


async def blocked_submit_count(page: Any) -> int:
    """Submit attempts the in-page guard blocked in the current documents of ``page``."""
    return sum(int(v or 0) for v in await _eval_all(page, _BLOCKED_COUNT_JS))


class BlockedRequest(BaseModel):
    """A request the route guard aborted (no query string: it may carry personal data)."""

    method: str
    host: str
    path: str
    resource_type: str


_FORM_TARGETS_JS = r"""
() => {
  const out = [];
  for (const f of document.forms) { try { out.push(new URL(f.getAttribute('action') || '', document.baseURI).href); } catch (e) { /* bad URL */ } }
  for (const el of document.querySelectorAll('[formaction]')) { try { out.push(new URL(el.getAttribute('formaction'), document.baseURI).href); } catch (e) { /* bad URL */ } }
  return out;
}
"""  # noqa: E501 - JavaScript source


def _target(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    return (parts.hostname or "").lower(), parts.path or "/"


def _without_fragment(url: str) -> str:
    return url.split("#", 1)[0]


class SubmitRouteGuard:
    """Playwright route handler that aborts submissions while ``allow`` is False.

    Non-GET navigations (classic ``<form method=post>`` submits) are always blocked, and so are
    GET navigations to a form's ``action`` / ``formaction`` URL (a GET form submit or a script
    navigating there), except reloading the page itself. With ``strict`` every non-GET request
    is blocked (XHR / fetch too). The flags live in Python, so page scripts cannot lift them.
    """

    SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

    def __init__(self, *, strict: bool = False) -> None:
        self.allow = False
        self.strict = strict
        self.blocked: list[BlockedRequest] = []
        self.form_targets: set[tuple[str, str]] = set()
        self.page_urls: set[str] = set()

    def add_form_targets(self, urls: Sequence[str], *, page_url: str) -> None:
        """Block GET navigations to these form actions (``page_url`` itself may still reload)."""
        for url in urls:
            if url.startswith(("http://", "https://")):
                self.form_targets.add(_target(url))
        self.page_urls.add(_without_fragment(page_url))

    def should_block(
        self, method: str, *, navigation: bool, resource_type: str, url: str = ""
    ) -> bool:
        """The routing decision (pure, for tests)."""
        if self.allow:
            return False
        if method.upper() in self.SAFE_METHODS:
            return (
                method.upper() == "GET"
                and (navigation or resource_type == "document")
                and bool(url)
                and _target(url) in self.form_targets
                and _without_fragment(url) not in self.page_urls
            )
        return navigation or resource_type == "document" or self.strict

    async def handle(self, route: Any, request: Any) -> None:
        """Route handler: abort blocked requests, hand everything else to the next handler."""
        method = str(request.method)
        try:
            navigation = bool(request.is_navigation_request())
        except Exception:  # service-worker requests cannot tell
            navigation = False
        resource_type = str(request.resource_type)
        url = str(request.url)
        if self.should_block(method, navigation=navigation, resource_type=resource_type, url=url):
            parts = urlsplit(url)
            self.blocked.append(
                BlockedRequest(
                    method=method.upper(),
                    host=parts.hostname or "",
                    path=parts.path[:120],
                    resource_type=resource_type,
                )
            )
            logger.info("Blocked a %s %s request before the human decision", method, resource_type)
            if navigation:
                # 204 No Content: the browser stays on the form (an abort would replace the
                # page with an error page and lose what was typed).
                await route.fulfill(status=204, body="")
            else:
                await route.abort("blockedbyclient")
            return
        await route.fallback()


@dataclass
class InstalledGuard:
    """Both guard layers on one browser context; :meth:`release` hands the page to the human.

    The in-page layer only stops *our own automation* from submitting by accident (a stray
    click or Enter while filling): page scripts share its JavaScript world and can switch it
    off. The route layer runs in Python and cannot be lifted by the page, but it only sees
    navigations (and, in strict mode, every non-GET request). Service workers are bypassed on
    every page we drive so their requests reach the route layer too.
    """

    context: Any
    route_guard: SubmitRouteGuard
    _script: Any = None
    _blocked_js: int = 0
    _installed: bool = False
    _sessions: list[Any] = field(default_factory=list)
    _protected: set[int] = field(default_factory=set)
    _watched: list[Any] = field(default_factory=list)

    async def install(self) -> None:
        """Add the init script, the route handler and the guard in every open document."""
        if self._installed:
            return
        self._script = await self.context.add_init_script(script=SUBMIT_GUARD_JS)
        await self.context.route("**/*", self.route_guard.handle)
        self.context.on("page", self._on_page)
        for page in list(self.context.pages):
            await install_guard_in_page(page)
            await self._bypass_service_workers(page)
            await self._collect_targets(page)
            self._watch(page)
        self._installed = True

    def _watch(self, page: Any) -> None:
        page.on("domcontentloaded", self._collect_targets)
        self._watched.append(page)

    async def _on_page(self, page: Any) -> None:
        self._watch(page)
        await self._bypass_service_workers(page)

    async def _collect_targets(self, page: Any) -> None:
        targets: list[str] = []
        for value in await _eval_all(page, _FORM_TARGETS_JS):
            targets.extend(str(v) for v in value or [])
        self.route_guard.add_form_targets(targets, page_url=str(page.url))

    async def _bypass_service_workers(self, page: Any) -> None:
        if id(page) in self._protected:
            return
        self._protected.add(id(page))
        try:
            session = await self.context.new_cdp_session(page)
            await session.send("Network.enable")
            await session.send("Network.setBypassServiceWorker", {"bypass": True})
            self._sessions.append(session)
        except Exception as exc:  # not a Chromium target / page closing
            logger.info("Service workers not bypassed: %s", type(exc).__name__)

    async def protect_page(self, page: Any) -> None:
        """Call after loading ``page``: bypass its service workers, block its GET form actions."""
        await self._bypass_service_workers(page)
        await self._collect_targets(page)

    async def blocked_total(self) -> int:
        """Blocked attempts so far (in-page counters + route guard)."""
        live = 0
        for page in list(self.context.pages):
            live += await blocked_submit_count(page)
        return self._blocked_js + live + len(self.route_guard.blocked)

    async def release(self) -> None:
        """Remove both layers (nothing of ours stays attached while the human reviews)."""
        if not self._installed:
            return
        try:
            self.context.remove_listener("page", self._on_page)
            for page in self._watched:
                page.remove_listener("domcontentloaded", self._collect_targets)
        except Exception as exc:
            logger.debug("Page listener not removed: %s", type(exc).__name__)
        self._watched.clear()
        if self._script is not None:
            close = getattr(self._script, "close", None)
            if close is not None:
                try:
                    await close()
                except Exception as exc:
                    logger.debug("Init script not removed: %s", type(exc).__name__)
        try:
            await self.context.unroute("**/*", self.route_guard.handle)
        except Exception as exc:
            logger.debug("Route not removed: %s", type(exc).__name__)
        for page in list(self.context.pages):
            for value in await _eval_all(page, SUBMIT_GUARD_UNINSTALL_JS):
                self._blocked_js += int(value or 0)
        for session in self._sessions:
            try:
                await session.detach()
            except Exception as exc:
                logger.debug("CDP session not detached: %s", type(exc).__name__)
        self._sessions.clear()
        self._protected.clear()
        self._installed = False


async def install_submit_guard(context: Any, *, strict: bool = False) -> InstalledGuard:
    """Install :data:`SUBMIT_GUARD_JS` and a :class:`SubmitRouteGuard` on ``context``."""
    guard = InstalledGuard(context=context, route_guard=SubmitRouteGuard(strict=strict))
    await guard.install()
    return guard


# ── models ──────────────────────────────────────────────────────────────────────────────────

ControlKind = Literal[
    "text", "textarea", "select", "radio", "checkbox", "checkbox_group", "file", "combobox"
]
FieldSource = Literal["profile", "screening", "answer", "draft", "page"]
IssueReason = Literal[
    "no_profile_value",
    "no_matching_option",
    "ambiguous_question",
    "consent",
    "unsupported_widget",
    "cover_letter_file",
    "file_type",
    "unknown",
]


class Option(BaseModel):
    """One ``<option>`` or radio button."""

    ref: str = ""
    value: str = ""
    label: str = ""
    selected: bool = False
    disabled: bool = False
    default_selected: bool = False


class FormControl(BaseModel):
    """One logical form field (a radio group is one control)."""

    frame: int
    ref: str
    kind: ControlKind
    form: int = -1
    in_marked_form: bool | None = None
    frame_marked: bool = False
    accept: str = ""
    selected_index: int = -1
    input_type: str = ""
    name: str = ""
    element_id: str = ""
    autocomplete: str = ""
    placeholder: str = ""
    label: str = ""
    question: str = ""
    required: bool = False
    visible: bool = True
    value: str = ""
    checked: bool = False
    options: list[Option] = []
    max_length: int | None = None
    filled_marker: str = ""
    file_count: int = 0
    file_name: str = ""

    @property
    def display_label(self) -> str:
        """The best human-readable name of the field (asterisks stripped)."""
        text = self.question or self.label or self.placeholder or self.name or self.element_id
        return re.sub(r"\s*[*✱]+\s*$", "", text).strip() or "(未命名字段)"

    @property
    def is_empty(self) -> bool:
        """True when the field holds no answer."""
        if self.kind in ("radio", "checkbox_group"):
            return not any(o.selected for o in self.options)
        if self.kind == "checkbox":
            return not self.checked
        if self.kind == "file":
            return self.file_count == 0
        if self.kind == "select":
            chosen = next((o for o in self.options if o.selected), None)
            return chosen is None or _is_placeholder(chosen)
        return not self.value.strip()


class FilledField(BaseModel):
    """A field that holds an answer after filling (values masked where personal)."""

    ref: str
    key: str | None
    label: str
    value: str
    source: FieldSource
    kind: ControlKind
    required: bool = False


class FieldIssue(BaseModel):
    """A field left empty, and why."""

    ref: str
    label: str
    kind: ControlKind
    required: bool
    reason: IssueReason
    key: str | None = None


class OpenQuestion(BaseModel):
    """An open-ended question that needs a human-approved answer."""

    key: str
    ref: str
    label: str
    required: bool
    kind: Literal["why_company", "cover_letter", "other"]
    max_length: int | None = None
    answered: bool = False


#: Terminal escape sequences (CSI, OSC incl. OSC 8 links, other ESC + one char) and every other
#: C0 / C1 control character. Page text reaches the review screen the human decides on.
_ESCAPE_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"  # CSI … final byte
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?"  # OSC … BEL / ST
    r"|\x1b[PX^_][^\x1b]*(?:\x1b\\)?"  # DCS / SOS / PM / APC … ST
    r"|\x1b.?"
    r"|\x9b[0-?]*[ -/]*[@-~]"  # 8-bit CSI
    r"|[\x9d\x90\x98\x9e\x9f][^\x07\x1b\x9c]*[\x07\x9c]?"  # 8-bit OSC / DCS / SOS / PM / APC
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_CONTROL_NO_NL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


_LINE_SEPARATORS = {0x2028: "\n", 0x2029: "\n"}  # LINE / PARAGRAPH SEPARATOR


def clean_text(text: str, *, keep_newlines: bool = False) -> str:
    """``text`` without terminal escapes or control characters (page text is untrusted).

    Escape sequences are removed whole (``ESC[2K``, OSC 8 links, …); any other C0 / C1
    character is dropped, and so is every Unicode format character (category ``Cf``: bidi
    overrides and isolates that reorder what the human reads, zero-width spaces, …).
    Newlines (and tabs) are kept only with ``keep_newlines`` (textarea values, multi-line
    answers; U+2028 / U+2029 become a newline); otherwise every whitespace run becomes one
    space.
    """
    if not text:
        return text
    text = _ESCAPE_RE.sub("", text)
    if not text.isascii():
        text = "".join(char for char in text if unicodedata.category(char) != "Cf")
    if keep_newlines:
        text = text.replace("\r\n", "\n").replace("\r", "\n").translate(_LINE_SEPARATORS)
        return _CONTROL_RE.sub("", text)
    return " ".join(_CONTROL_NO_NL_RE.sub(" ", text).split())


class OpenAnswer(BaseModel):
    """The full text that sits in an open question when the form would be submitted."""

    key: str
    label: str
    text: str
    source: FieldSource
    ref: str = ""
    method: str | None = None  # "template" / "llm" for an approved draft (source "draft")


class CaptchaInfo(BaseModel):
    """A CAPTCHA widget on the page."""

    kind: str
    solved: bool = False


class FillReport(BaseModel):
    """Result of :func:`fill_form` (INTERFACES §8, plus diagnostics)."""

    fields: list[FilledField] = []
    unfilled_required: list[FieldIssue] = []
    open_questions: list[OpenQuestion] = []
    file_uploaded: bool = False
    captcha_detected: bool = False
    login_detected: bool = False
    account_creation_detected: bool = False
    captcha_kind: str | None = None
    resume_field: str | None = None
    resume_input: bool = False
    skipped: list[FieldIssue] = []
    open_answers: list[OpenAnswer] = []
    controls: int = 0

    @property
    def ambiguous(self) -> list[FieldIssue]:
        """Optional questions left unanswered because their meaning was not clear-cut."""
        return [issue for issue in self.skipped if issue.reason == "ambiguous_question"]

    def review_reasons(self) -> list[ReviewReason]:
        """The SubmitGuard reasons this report raises (FINAL_SUBMIT is the caller's)."""
        reasons: list[ReviewReason] = []
        if self.captcha_detected:
            reasons.append(ReviewReason.CAPTCHA)
        if self.account_creation_detected:
            reasons.append(ReviewReason.ACCOUNT_CREATION)
        elif self.login_detected:
            reasons.append(ReviewReason.LOGIN_REQUIRED)
        if any(not q.answered for q in self.open_questions) or self.ambiguous:
            reasons.append(ReviewReason.OPEN_QUESTION)
        if self.unfilled_required:
            reasons.append(ReviewReason.UNKNOWN_REQUIRED_FIELD)
        if self.resume_input and not self.file_uploaded:
            reasons.append(ReviewReason.UPLOAD_FAILED)
        return reasons


class SubmitButton(BaseModel):
    """The final submit control found on the page."""

    frame: int
    ref: str
    label: str
    score: float
    order: int = 0
    in_marked_form: bool | None = None
    frame_marked: bool = False


class SubmitClick(BaseModel):
    """What :func:`click_submit` clicked."""

    label: str
    frame: int
    url_before: str


# ── page scanning ───────────────────────────────────────────────────────────────────────────

_COLLECT_JS = r"""
(frameNo) => {
  const clean = (t) => (t || '').replace(/\s+/g, ' ').trim();
  const textOf = (el) => clean(el ? (el.innerText || el.textContent || '') : '');
  const visible = (el) => {
    if (!el.isConnected) { return false; }
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden') { return false; }
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const ownLabel = (el) => {
    const parts = [];
    if (el.labels) { for (const l of el.labels) { const t = textOf(l); if (t) { parts.push(t); } } }
    const lb = el.getAttribute('aria-labelledby');
    if (lb) { for (const id of lb.split(/\s+/)) { const n = document.getElementById(id); if (n) { parts.push(textOf(n)); } } }
    if (!parts.length && el.getAttribute('aria-label')) { parts.push(clean(el.getAttribute('aria-label'))); }
    return clean(parts.join(' '));
  };
  const nearText = (el) => {
    const fs = el.closest('fieldset');
    if (fs) { const lg = fs.querySelector('legend'); if (lg && textOf(lg)) { return textOf(lg); } }
    const g = el.closest('[role="radiogroup"], [role="group"]');
    if (g) {
      const l = g.getAttribute('aria-labelledby');
      if (l) { const n = document.getElementById(l.split(/\s+/)[0]); if (n && textOf(n)) { return textOf(n); } }
      if (g.getAttribute('aria-label')) { return clean(g.getAttribute('aria-label')); }
    }
    let node = el.parentElement;
    for (let depth = 0; node && depth < 3 && !['FORM', 'BODY'].includes(node.tagName); depth += 1, node = node.parentElement) {
      for (const child of node.children) {
        if (child.contains(el)) { break; }
        if (child.matches('label, legend, p, span, div, h1, h2, h3, h4, h5, h6, strong, b')
            && !child.querySelector('input, select, textarea, button')) {
          const t = textOf(child);
          if (t) { return t; }
        }
      }
    }
    return '';
  };
  if (typeof window.__landedFieldSeq !== 'number') { window.__landedFieldSeq = 0; }
  if (!window.__landedRefPrefix) { window.__landedRefPrefix = 'r' + Math.random().toString(36).slice(2, 8); }
  const formOf = (el) => { const f = el.form || el.closest('form'); return f ? [...document.forms].indexOf(f) : -1; };
  const MARK = '[data-landed-filled], [data-landed-resume]';
  const inMarked = (el) => { const f = el.form || el.closest('form'); return f ? !!f.querySelector(MARK) : null; };
  const frameMarked = !!document.querySelector(MARK);
  const out = [];
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const tag = el.tagName.toLowerCase();
    const type = tag === 'input' ? (el.getAttribute('type') || 'text').toLowerCase() : tag;
    if (['hidden', 'submit', 'button', 'image', 'reset', 'password', 'search', 'color', 'range'].includes(type)) { continue; }
    if (el.disabled || el.readOnly) { continue; }
    let ref = el.getAttribute('data-landed-field');
    if (!ref) { window.__landedFieldSeq += 1; ref = window.__landedRefPrefix + '-' + window.__landedFieldSeq; el.setAttribute('data-landed-field', ref); }
    const options = tag === 'select'
      ? [...el.options].map((o) => ({ value: o.value, label: clean(o.label || o.textContent), selected: o.selected, disabled: o.disabled, default_selected: o.defaultSelected }))
      : [];
    const role = (el.getAttribute('role') || '').toLowerCase();
    out.push({
      frame: frameNo, ref, tag, type, role, form: formOf(el), inMarked: inMarked(el), frameMarked,
      accept: (el.getAttribute('accept') || '').toLowerCase(),
      selectedIndex: tag === 'select' ? el.selectedIndex : -1,
      defaultChecked: !!el.defaultChecked,
      name: el.getAttribute('name') || '', id: el.id || '',
      autocomplete: (el.getAttribute('autocomplete') || '').toLowerCase(),
      placeholder: clean(el.getAttribute('placeholder')), label: ownLabel(el), near: nearText(el),
      required: !!(el.required || el.getAttribute('aria-required') === 'true'),
      visible: visible(el), value: type === 'file' ? '' : (el.value || ''), checked: !!el.checked,
      multiple: !!el.multiple, options,
      autocompleteList: (el.getAttribute('aria-autocomplete') || '').toLowerCase() === 'list',
      maxLength: el.maxLength > 0 ? el.maxLength : null,
      filled: el.getAttribute('data-landed-filled') || '',
      files: type === 'file' && el.files ? el.files.length : 0,
      fileName: type === 'file' && el.files && el.files.length ? el.files[0].name : '',
    });
  }
  return out;
}
"""  # noqa: E501 - JavaScript source

_REQUIRED_MARK = re.compile(r"[*✱]\s*$|\(required\)|（必填）|必填")


def _is_required_text(text: str) -> bool:
    return bool(_REQUIRED_MARK.search(text or ""))


_TEXT_KEYS = ("label", "near", "name", "id", "placeholder", "autocomplete", "accept", "fileName")


def _clean_item(item: Mapping[str, Any]) -> dict[str, Any]:
    """A raw element with every page-derived string cleaned (:func:`clean_text`)."""
    cleaned = dict(item)
    for key in _TEXT_KEYS:
        if isinstance(cleaned.get(key), str):
            cleaned[key] = clean_text(cleaned[key])
    if isinstance(cleaned.get("value"), str):
        multiline = cleaned.get("tag") == "textarea"
        cleaned["value"] = clean_text(cleaned["value"], keep_newlines=multiline)
    options = cleaned.get("options")
    if isinstance(options, list):
        cleaned["options"] = [
            {k: clean_text(v) if isinstance(v, str) else v for k, v in option.items()}
            if isinstance(option, Mapping)
            else option
            for option in options
        ]
    return cleaned


def _build_controls(raw: Sequence[Mapping[str, Any]]) -> list[FormControl]:
    """Group raw elements into logical controls (radio groups, checkbox groups).

    Every page-derived string is cleaned first: no terminal escape or control character
    reaches the review screen.
    """
    raw = [_clean_item(item) for item in raw]
    controls: list[FormControl] = []
    groups: dict[tuple[int, str, str], FormControl] = {}
    checkbox_names: dict[tuple[int, str], int] = {}
    for item in raw:
        if item.get("type") == "checkbox" and item.get("name"):
            key = (int(item["frame"]), str(item["name"]))
            checkbox_names[key] = checkbox_names.get(key, 0) + 1
    for item in raw:
        frame = int(item["frame"])
        typ = str(item.get("type", "text"))
        name = str(item.get("name", ""))
        label = str(item.get("label", ""))
        near = str(item.get("near", ""))
        required = bool(item.get("required")) or _is_required_text(label or near)
        grouped = typ == "radio" or (
            typ == "checkbox" and name and checkbox_names.get((frame, name), 0) > 1
        )
        if grouped:
            gkey = (frame, typ, name or f"_{item['ref']}")
            control = groups.get(gkey)
            option = Option(
                ref=str(item["ref"]),
                value=str(item.get("value", "")),
                label=label or str(item.get("value", "")),
                selected=bool(item.get("checked")),
                default_selected=bool(item.get("defaultChecked")),
            )
            if control is None:
                control = FormControl(
                    frame=frame,
                    ref=str(item["ref"]),
                    kind="radio" if typ == "radio" else "checkbox_group",
                    form=int(item.get("form", -1)),
                    in_marked_form=item.get("inMarked"),
                    frame_marked=bool(item.get("frameMarked")),
                    input_type=typ,
                    name=name,
                    element_id=str(item.get("id", "")),
                    question=near,
                    required=bool(item.get("required")) or _is_required_text(near),
                    visible=bool(item.get("visible", True)),
                    filled_marker=str(item.get("filled", "")),
                )
                groups[gkey] = control
                controls.append(control)
            control.options.append(option)
            control.visible = control.visible or bool(item.get("visible", True))
            control.required = control.required or bool(item.get("required"))
            if item.get("filled"):
                control.filled_marker = str(item["filled"])
            continue
        tag = str(item.get("tag", "input"))
        kind: ControlKind
        if tag == "select":
            kind = "select"
        elif tag == "textarea":
            kind = "textarea"
        elif typ == "file":
            kind = "file"
        elif typ == "checkbox":
            kind = "checkbox"
        elif item.get("role") == "combobox" or item.get("autocompleteList"):
            kind = "combobox"
        else:
            kind = "text"
        controls.append(
            FormControl(
                frame=frame,
                ref=str(item["ref"]),
                kind=kind,
                form=int(item.get("form", -1)),
                in_marked_form=item.get("inMarked"),
                frame_marked=bool(item.get("frameMarked")),
                accept=str(item.get("accept", "")),
                selected_index=int(item.get("selectedIndex", -1)),
                input_type=typ,
                name=name,
                element_id=str(item.get("id", "")),
                autocomplete=str(item.get("autocomplete", "")),
                placeholder=str(item.get("placeholder", "")),
                label=label,
                question="" if label else near,
                required=required,
                visible=bool(item.get("visible", True)),
                value=str(item.get("value", "")),
                checked=bool(item.get("checked")),
                options=[Option.model_validate(o) for o in item.get("options", [])],
                max_length=item.get("maxLength"),
                filled_marker=str(item.get("filled", "")),
                file_count=int(item.get("files", 0) or 0),
                file_name=str(item.get("fileName", "")),
            )
        )
    return controls


async def scan_form(page: Any) -> list[FormControl]:
    """Every fillable control in every frame of ``page`` (passwords and hidden inputs excluded)."""
    raw: list[Mapping[str, Any]] = []
    for index, frame in enumerate(await _frames(page)):
        try:
            items = await frame.evaluate(_COLLECT_JS, index)
        except Exception as exc:
            logger.debug("Frame %d not scanned: %s", index, type(exc).__name__)
            continue
        raw.extend(items or [])
    return _build_controls(raw)


async def _find(page: Any, ref: str, *, frame: int = -1, attr: str = "data-landed-field") -> Any:
    """The element tagged ``ref`` (refs are unique across frames, so frames may reorder).

    Raises:
        LookupError: no frame holds the element any more (the page changed).
    """
    frames = list(page.frames)
    order = ([frames[frame]] if 0 <= frame < len(frames) else []) + frames
    selector = f'[{attr}="{ref}"]'
    for candidate in order:
        try:
            locator = candidate.locator(selector)
            if await locator.count():
                return locator.first
        except Exception as exc:  # detached frame
            logger.debug("Frame not searched: %s", type(exc).__name__)
    raise LookupError("form element no longer on the page")


# ── matching ────────────────────────────────────────────────────────────────────────────────


def _norm(text: str) -> str:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text or "")
    text = text.casefold().replace("'", "").replace("’", "")
    return " ".join(re.sub(r"[^\w]+", " ", text).replace("_", " ").split())


_AUTOCOMPLETE: dict[str, str] = {
    "given-name": "first_name",
    "family-name": "last_name",
    "name": "full_name",
    "nickname": "preferred_name",
    "email": "email",
    "tel": "phone",
    "tel-national": "phone",
    "address-level2": "city",
    "address-level1": "state",
    "country": "country",
    "country-name": "country",
    "postal-code": "postal_code",
    "organization": "current_company",
    "organization-title": "current_title",
}

#: (key, pattern on the normalised text) in priority order.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (key, re.compile(pattern))
    for key, pattern in (
        ("preferred_name", r"\bpreferred (first )?name\b|\bnick ?name\b"),
        ("first_name", r"\bfirst name\b|\bgiven name\b|\bfname\b|\bfirstname\b|名字"),
        ("last_name", r"\blast name\b|\bfamily name\b|\bsurname\b|\blname\b|\blastname\b|姓氏"),
        ("full_name", r"^(your |full |legal )?name$|\bfull name\b|\blegal name\b|姓名"),
        ("email", r"\be ?mail\b|邮箱"),
        ("phone", r"\bphone\b|\bmobile\b|\btelephone\b|\bcell\b|电话|手机"),
        ("linkedin", r"\blinked ?in\b"),
        ("github", r"\bgit ?hub\b"),
        ("portfolio", r"\bportfolio\b|\bpersonal (web ?site|site|page)\b|\bweb ?site\b|\bblog\b"),
        ("requires_sponsorship", r"\bsponsor(ship)?\b|\bh ?1 ?b\b"),
        (
            "authorized_us",
            r"\b(legally )?(authori[sz]ed|eligible|permitted) to work\b"
            r"|\bwork authori[sz]ation\b|\bright to work\b",
        ),
        ("visa_status", r"\bvisa (status|type)\b|\bimmigration status\b|\bcurrent visa\b"),
        # anchored like "state": "Country of origin" / "Home country" are someone else's
        (
            "country",
            r"^(your |current |address |location )?(country|country (or )?region"
            r"|country of residence|residence country)$|^国家( 地区)?$",
        ),
        ("postal_code", r"\bzip\b|\bpostal\b|\bpost ?code\b|邮编"),
        ("city", r"\bcity\b|\btown\b|城市"),
        (
            "state",
            r"^(state|province|region)(( or)? (province|region|territory|state))?$"
            r"|^(state|province) of residence$",
        ),
        ("location", r"\blocation\b|\bwhere are you (located|based)\b|所在地"),
        ("years_experience", r"\byears? of (professional |relevant |work )?experience\b"),
        (
            "current_company",
            r"\bcurrent (company|employer)\b|\bemployer\b|\bcompany name\b|^company$|现公司",
        ),
        (
            "current_title",
            r"\bcurrent (job )?title\b|\bjob title\b|\bcurrent (role|position)\b|^title$",
        ),
        ("school", r"\bschool\b|\buniversity\b|\bcollege\b|\binstitution\b|学校"),
        ("degree", r"\bdegree\b|学位"),
        ("field_of_study", r"\bfield of study\b|\bmajor\b|\bdiscipline\b|\barea of study\b|专业"),
        ("graduation", r"\bgraduat(ion|ed|e)\b|毕业"),
        ("willing_to_relocate", r"\brelocat"),
        (
            "earliest_start",
            r"\b(earliest )?start date\b|\bwhen can you start\b|\bavailab(le|ility) to start\b",
        ),
        ("salary_expectation", r"\bsalary\b|\bcompensation\b|\bpay expectations?\b|期望薪资"),
        ("gender", r"\bgender\b|\bsex\b|性别"),
        ("race", r"\brace\b|\bethnicity\b|\bethnic\b"),
        ("veteran", r"\bveteran\b"),
        ("disability", r"\bdisabilit"),
    )
)
_BOOL_KEYS = frozenset({"authorized_us", "requires_sponsorship", "willing_to_relocate"})
_SENSITIVE_KEYS = frozenset({"email", "phone"})
_AMBIGUOUS = (frozenset({"authorized_us", "requires_sponsorship"}),)
_US_KEYS = frozenset({"authorized_us", "requires_sponsorship", "visa_status"})
#: A negated statement ("I do not require sponsorship") flips the meaning of a yes/no answer.
_NEGATION_RE = re.compile(
    r"\b(no|not|never|no longer|without|cannot|cant|dont|doesnt|didnt|isnt|arent|wasnt|werent"
    r"|wont|wouldnt|couldnt|shouldnt|havent|hasnt|neither|nor|unwilling|unable|unauthori[sz]ed"
    r"|ineligible|refuse|decline|against|out of the question|other than|except|excluding"
    r"|besides|apart from)\b"
)
_YES_NO_RE = re.compile(r"\b(yes|y) (or )?(no|n)\b")
#: Work-authorisation questions about another country cannot be answered from ``authorized_us``.
_FOREIGN_RE = re.compile(
    r"\b(canada|canadian|uk|u k|united kingdom|britain|british|england|scotland|wales|ireland"
    r"|eu|e u|european union|europe|eea|germany|france|netherlands|spain|italy|portugal"
    r"|belgium|switzerland|austria|sweden|norway|denmark|finland|poland|czech|australia"
    r"|new zealand|india|china|japan|korea|singapore|hong kong|taiwan|israel|mexico|brazil"
    r"|argentina|chile|colombia|south africa|uae|united arab emirates|philippines|vietnam"
    r"|indonesia|malaysia|thailand|any other country|another country|other countries"
    r"|country where (the|this) (job|role|position)|(your|the) country of residence"
    r"|(country|location|city|state|office) (of|for) (the|this) (job|role|position))\b"
)
#: Questions about someone or something other than the applicant's own current data: the
#: profile value of the same kind would be a wrong answer ("Country of citizenship" is not the
#: location country, "Emergency contact phone" is not the applicant's phone).
_OTHER_SUBJECT_RE = re.compile(
    r"\b(citizen|citizens|citizenship|nationality|nationalities|national of|birth|born"
    r"|birthplace|passport|emergency|next of kin|previous|former|prior|past (employer|company"
    r"|title|job)|last (employer|company|job|title|position)|reference|references|referee"
    r"|spouse|spouses|spousal|parent|parents|guardian|guardians|origin|home country"
    r"|(country|location|city|state|office) (of|for) (the|this) (job|role|position)"
    r"|(job|role|position) (country|location))\b"
)
#: Contact details of another person ("Manager email", "Supervisor's phone") or a second one
#: ("Alternate phone"): the applicant's own phone / e-mail / name would be a wrong answer.
_OTHER_CONTACT_RE = re.compile(
    r"\b(supervisor|supervisors|manager|managers|recruiter|recruiters|hiring|referrer|boss"
    r"|alternate|alternative|secondary|additional|backup)\b"
)
_CONTACT_KEYS = frozenset(
    {"email", "phone", "first_name", "last_name", "full_name", "preferred_name"}
)
#: "Your manager's name at current employer" is about another person, not the employer field.
_WORK_KEYS = frozenset({"current_company", "current_title"})
#: "Current title (e.g. Engineering Manager)": an example names no other person.
_EXAMPLE_RE = re.compile(r"\b(e ?g|for example|for instance|such as|i e)\b.*$")
#: Where the applicant would like to work is a preference, not their address.
_PLACE_KEYS = frozenset({"city", "state", "country", "location", "postal_code"})
_PREFERENCE_RE = re.compile(
    r"\b(would like|like|want|wish|prefer|hope|plan|intend) to (work|be based|be located|live)\b"
    r"|\b(desired|preferred|target|ideal) (work |job |office )?(city|location|office|country"
    r"|state|region|town)\b"
)
#: "Phone country code" / "Phone extension" is a part of the number, not the number itself
#: ("Phone number (with country code)" still is).
_PHONE_PART_RE = re.compile(
    r"^(?!.*\b(with|including|include|incl|plus)\b)"
    r".*\b((country|area|dial|dialing|dialling|calling|international) code|ext|extension"
    r"|prefix)$"
)
#: A trailing "(required)" / "(optional)" mark is not part of an anchored label ("Country").
_FIELD_MARK_RE = re.compile(r"( (required|optional|必填|选填))+$")
#: "Have you ever been terminated by an employer?" — a yes/no question a text value (the
#: current company) must never answer.
_YES_NO_QUESTION_RE = re.compile(
    r"^(have|has|are|is|do|does|did|will|would|can|could|were|was|should|shall|may)"
    r" (you|your)\b"
)
_EEO_KEYS = frozenset({"gender", "race", "veteran", "disability"})
#: Questions that ask for prose: never answered from a profile value.
_OPEN_ENDED_RE = re.compile(
    r"^(why|describe|tell (us|me)|explain|share|what makes|in your own words|how would you"
    r"|how do you|how have you|what (would|do|did|are|is) you|please (describe|explain|tell"
    r"|share|state|list|provide|elaborate|summari[sz]e)|briefly|give (us )?an example)\b"
)
#: "How did you hear about us (LinkedIn, Indeed, …)?" names sites, it does not ask for a URL.
_REFERRAL_RE = re.compile(
    r"\bhow did you (hear|learn|find out)\b|\bwhere did you (hear|see|find|learn)\b"
    r"|\breferr(al|ed)( source| by)?\b|\b(application|candidate|lead) source\b"
    r"|\bsource of (application|referral)\b|\bwho referred you\b"
)
_STATE_IDENT_RE = re.compile(r"(address |home |current )?(state|province|region)( code)?")
_COUNTRY_IDENT_RE = re.compile(r"(address |current |residence )?country( code| name| region)?")
_MAX_TEXTAREA_KEY_WORDS = 4
_RESUME_RE = re.compile(r"\b(resume|résumé|cv|curriculum vitae)\b|简历", re.IGNORECASE)
_COVER_RE = re.compile(r"\bcover( |-)?letter\b|\bmotivation letter\b|求职信", re.IGNORECASE)
_WHY_RE = re.compile(
    r"\bwhy (do you want|are you interested|us\b|this (company|role|position)|join|work)"
    r"|\bwhat (excites|interests|attracts) you\b|\bmotivat|为什么",
    re.IGNORECASE,
)
_CONSENT_RE = re.compile(
    r"\b(i agree|i consent|i acknowledge|i certify|i confirm|i have read|privacy|terms)\b|同意",
    re.IGNORECASE,
)


def _haystacks(control: FormControl) -> tuple[str, str]:
    primary = _norm(control.question or control.label)
    secondary = _norm(
        " ".join((control.placeholder, control.name, control.element_id, control.label))
    )
    return primary, secondary


def _matches(text: str) -> list[str]:
    return [key for key, pattern in _PATTERNS if text and pattern.search(text)]


def match_key(  # noqa: PLR0911 - one early return per rule keeps the order readable
    control: FormControl, screening: Mapping[str, str] | None = None
) -> tuple[str | None, bool]:
    """The profile key answering ``control`` and whether the question is ambiguous.

    Order: ``screening:<key>`` (user-written answers, matched by key phrase), the autocomplete
    token, then the label / question text, then name / id / placeholder. Prose questions
    ("Why …", "Describe …", "Please state …"), "How did you hear about us?" and long textarea
    labels get no key: they are open questions. A question that matches two keys that must not
    be mixed (e.g. "authorized to work … without sponsorship"), a negated yes/no statement
    ("I do not require sponsorship", "Are you unwilling to relocate?"), a work-authorisation
    question about another country and a question about someone or something else
    (citizenship, nationality, birth, passport, emergency contact, previous / former employer)
    are ambiguous: never answered automatically. A single checkbox only takes a yes/no key and
    a yes/no question ("Have you ever been terminated by an employer?") never a text value.
    """
    primary, secondary = _haystacks(control)
    for key in screening or {}:
        phrase = _norm(key)
        if phrase and (phrase in primary or (not primary and phrase in secondary)):
            return f"screening:{key}", False
    token = control.autocomplete.split()[-1] if control.autocomplete else ""
    if token in _AUTOCOMPLETE:
        return _AUTOCOMPLETE[token], False
    if _OPEN_ENDED_RE.search(primary) or _REFERRAL_RE.search(primary):
        return None, False
    if control.kind == "textarea" and len(primary.split()) > _MAX_TEXTAREA_KEY_WORDS:
        return None, False
    if _OTHER_SUBJECT_RE.search(primary or secondary):
        return None, True
    for index, raw in enumerate((primary, secondary)):
        # "Country (required)", "Phone extension (optional)": the mark is not part of the label
        text = _FIELD_MARK_RE.sub("", raw)
        found = _matches(text)
        if not found and index == 1:
            found = _ident_keys(control)
        if not found:
            continue
        if any(pair <= set(found) for pair in _AMBIGUOUS):
            return None, True
        key = found[0]
        refused = _refusal(key, text, control)
        return refused if refused is not None else (key, False)
    return None, False


def _refusal(key: str, text: str, control: FormControl) -> tuple[None, bool] | None:
    """Why the matched ``key`` must not answer ``control`` (``None``: it may).

    ``(None, True)``: the wording could flip the answer or asks about someone / somewhere else
    (another person's details, where the applicant would like to work). ``(None, False)``: the
    field is not this value's kind (a yes/no box, a phone number's country code / extension).
    """
    if _is_unsafe_yes_no(key, text, control) or _other_contact(key, text):
        return None, True
    if key in _PLACE_KEYS and _PREFERENCE_RE.search(text):
        return None, True
    if key == "phone" and _PHONE_PART_RE.search(text):
        return None, False
    if not _fits_control(key, text, control):
        return None, False
    return None


def _fits_control(key: str, text: str, control: FormControl) -> bool:
    """A single checkbox takes only a yes/no key; a yes/no question never a text value."""
    if key in _BOOL_KEYS:
        return True
    if control.kind == "checkbox":  # "Email me about future job openings" is not the e-mail
        return False
    if control.kind in ("radio", "select", "checkbox_group") and key not in _EEO_KEYS:
        return not _YES_NO_QUESTION_RE.search(text)
    return True


def _ident_keys(control: FormControl) -> list[str]:
    """``name`` or ``id`` that is exactly a state / country field ("address_state", "countryCode").

    The anchored label patterns cannot see these when only the identifiers describe the field.
    """
    for key, pattern in (("state", _STATE_IDENT_RE), ("country", _COUNTRY_IDENT_RE)):
        if any(pattern.fullmatch(_norm(ident)) for ident in (control.name, control.element_id)):
            return [key]
    return []


def _other_contact(key: str, text: str) -> bool:
    """Another person's contact details or work, or a second set ("Manager email", "Alternate
    phone", "Your manager's name at current employer").

    Only for the work keys an example clause is ignored ("Current title (e.g. Engineering
    Manager)" names a title, not a person); a contact field keeps its whole text ("Phone
    number, e.g. your supervisor's direct line" is someone else's number).
    """
    if key in _CONTACT_KEYS:
        return bool(_OTHER_CONTACT_RE.search(text))
    if key in _WORK_KEYS:
        return bool(_OTHER_CONTACT_RE.search(_EXAMPLE_RE.sub("", text)))
    return False


def _is_unsafe_yes_no(key: str, text: str, control: FormControl) -> bool:
    """A yes/no answer whose meaning the wording could flip (negation, another country)."""
    if (key in _BOOL_KEYS or control.kind == "checkbox") and _NEGATION_RE.search(
        _YES_NO_RE.sub(" ", text)
    ):
        return True
    return key in _US_KEYS and bool(_FOREIGN_RE.search(text))


def _profile_value(key: str, profile: ApplicantProfile) -> str | bool | None:
    if key.startswith("screening:"):
        return profile.screening_answers.get(key.split(":", 1)[1]) or None
    edu = profile.latest_education
    values: dict[str, str | bool | float | None] = {
        "first_name": profile.first_name,
        "last_name": profile.last_name,
        "preferred_name": profile.preferred_name or profile.first_name,
        "full_name": profile.full_name,
        "email": profile.email,
        "phone": profile.phone,
        "linkedin": profile.links.linkedin,
        "github": profile.links.github,
        "portfolio": profile.links.portfolio,
        "city": profile.location.city,
        "state": profile.location.state,
        "country": profile.location.country,
        "postal_code": profile.location.postal_code,
        "location": profile.location_text,
        "current_company": profile.employment.current_company,
        "current_title": profile.employment.current_title,
        "years_experience": profile.employment.years_experience,
        "authorized_us": profile.work_authorization.authorized_us,
        "requires_sponsorship": profile.work_authorization.requires_sponsorship,
        "visa_status": profile.work_authorization.visa_status,
        "school": edu.school if edu else None,
        "degree": edu.degree if edu else None,
        "field_of_study": edu.field if edu else None,
        "graduation": edu.graduation if edu else None,
        "willing_to_relocate": profile.preferences.willing_to_relocate,
        "earliest_start": profile.preferences.earliest_start,
        "salary_expectation": profile.preferences.salary_expectation,
        "gender": profile.eeo.gender,
        "race": profile.eeo.race,
        "veteran": profile.eeo.veteran,
        "disability": profile.eeo.disability,
    }
    value = values.get(key)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else str(value)
    return value


# ── option matching ─────────────────────────────────────────────────────────────────────────

_PLACEHOLDER_RE = re.compile(r"^(select|choose|please (select|choose)|pick|none selected|请选择)\b")
_DECLINE_RE = re.compile(
    r"\b(decline|prefer not|do not wish|dont wish|not wish to|choose not|rather not"
    r"|not to (answer|say|disclose|self identify))\b"
)
_YES_RE = re.compile(r"^(yes|y|true|是)\b")
_NO_RE = re.compile(r"^(no|n|false|否)\b")
_RANGE_RE = re.compile(r"(\d+)\s*(?:-|–|to)\s*(\d+)")
_PLUS_RE = re.compile(r"(\d+)\s*\+|(\d+) or more|more than (\d+)")
_US_STATES: dict[str, str] = {
    "al": "alabama", "ak": "alaska", "az": "arizona", "ar": "arkansas", "ca": "california",
    "co": "colorado", "ct": "connecticut", "de": "delaware", "dc": "district of columbia",
    "fl": "florida", "ga": "georgia", "hi": "hawaii", "id": "idaho", "il": "illinois",
    "in": "indiana", "ia": "iowa", "ks": "kansas", "ky": "kentucky", "la": "louisiana",
    "me": "maine", "md": "maryland", "ma": "massachusetts", "mi": "michigan", "mn": "minnesota",
    "ms": "mississippi", "mo": "missouri", "mt": "montana", "ne": "nebraska", "nv": "nevada",
    "nh": "new hampshire", "nj": "new jersey", "nm": "new mexico", "ny": "new york",
    "nc": "north carolina", "nd": "north dakota", "oh": "ohio", "ok": "oklahoma", "or": "oregon",
    "pa": "pennsylvania", "ri": "rhode island", "sc": "south carolina", "sd": "south dakota",
    "tn": "tennessee", "tx": "texas", "ut": "utah", "vt": "vermont", "va": "virginia",
    "wa": "washington", "wv": "west virginia", "wi": "wisconsin", "wy": "wyoming",
}  # fmt: skip
_COUNTRY_SYNONYMS = frozenset(
    {"us", "usa", "u s", "u s a", "united states", "united states of america", "america"}
)


def _is_placeholder(option: Option) -> bool:
    label = _norm(option.label)
    return (
        (not option.value.strip() and not label)
        or bool(_PLACEHOLDER_RE.match(label))
        or (not option.value.strip() and label in {"", "none", "n a"})
    )


def _degree(text: str) -> str | None:
    squashed = re.sub(r"[^a-z]", "", text.casefold())
    if squashed.startswith(("phd", "doctor")) or "doctorate" in squashed:
        return "doctor"
    if squashed.startswith(("master", "ms", "msc", "ma", "meng", "mba")) or "master" in squashed:
        return "master"
    if squashed.startswith(("bachelor", "bs", "bsc", "ba", "beng")) or "bachelor" in squashed:
        return "bachelor"
    if "associate" in squashed:
        return "associate"
    return None


def _match_option(  # noqa: PLR0911, PLR0912
    value: str | bool, options: Sequence[Option], *, key: str | None = None
) -> Option | None:
    """The option that represents ``value``; ``None`` when no option is a confident match."""
    usable = [o for o in options if not o.disabled and not _is_placeholder(o)]
    if isinstance(value, bool):
        want = _YES_RE if value else _NO_RE
        hits = [o for o in usable if want.match(_norm(o.label)) or want.match(_norm(o.value))]
        return hits[0] if len(hits) == 1 else None
    wanted = _norm(value)
    if not wanted:
        return None
    exact = [o for o in usable if wanted in (_norm(o.label), _norm(o.value))]
    if exact:
        return exact[0]
    if _DECLINE_RE.search(wanted):
        hits = [o for o in usable if _DECLINE_RE.search(_norm(o.label))]
        return hits[0] if hits else None
    if key == "state":
        full = _US_STATES.get(wanted, wanted)
        abbr = next((a for a, n in _US_STATES.items() if n == wanted), wanted)
        hits = [o for o in usable if {_norm(o.label), _norm(o.value)} & {full, abbr}]
        if hits:
            return hits[0]
    if key == "country" and wanted in _COUNTRY_SYNONYMS:
        hits = [
            o
            for o in usable
            if _norm(o.label) in _COUNTRY_SYNONYMS or _norm(o.value) in _COUNTRY_SYNONYMS
        ]
        if hits:
            return hits[0]
    if key == "degree" and _degree(value):
        hits = [o for o in usable if _degree(o.label) == _degree(value)]
        return hits[0] if len(hits) == 1 else None
    if key == "years_experience" and wanted.isdigit():
        years = int(wanted)
        for o in usable:
            text = _norm(o.label).replace(" ", "")
            rng = _RANGE_RE.search(o.label)
            plus = _PLUS_RE.search(o.label)
            if rng and int(rng.group(1)) <= years <= int(rng.group(2)):
                return o
            if plus and years >= int(next(g for g in plus.groups() if g)):
                return o
            if text == wanted:
                return o
        return None
    pattern = re.compile(rf"\b{re.escape(wanted)}\b")
    contains = [
        o
        for o in usable
        if pattern.search(_norm(o.label))
        or (_norm(o.label) and re.search(rf"\b{re.escape(_norm(o.label))}\b", wanted))
    ]
    return contains[0] if len(contains) == 1 else None


# ── filling ─────────────────────────────────────────────────────────────────────────────────


def _marker(value: str) -> str:
    """A short hash written to ``data-landed-filled`` (no personal data in the DOM attribute)."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def _is_email_like(key: str | None, input_type: str) -> bool:
    return key == "email" or input_type == "email"


def mask_value(key: str | None, value: str, *, input_type: str = "") -> str:
    """The value as packets / JSON / logs may show it: e-mail and phone masked, PII redacted.

    Masking goes by the matched key *and* the input type (``type=email`` / ``type=tel``), and
    every value also passes :func:`~landed_agent.logging_setup.redact`, so an e-mail or phone
    number in an unexpected field ("Login ID", "Contact number") is never shown in full.
    """
    if _is_email_like(key, input_type) and "@" in value:
        return mask_email(value)
    if key == "phone" or input_type == "tel":
        return mask_phone(value)
    return redact(value)


def _display(key: str | None, value: str, *, input_type: str = "") -> str:
    shown = mask_value(key, value, input_type=input_type)
    return shown if len(shown) <= 120 else shown[:119] + "…"


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", _norm(text)).strip("_")
    return slug[:60] or "question"


def _question_kind(text: str) -> Literal["why_company", "cover_letter", "other"]:
    if _COVER_RE.search(text):
        return "cover_letter"
    if _WHY_RE.search(text):
        return "why_company"
    return "other"


_PDF_ACCEPT = frozenset({".pdf", "application/pdf", "*/*", "*", "application/*"})
_PHOTO_RE = re.compile(r"\b(photo|picture|headshot|avatar|image|portrait)\b|照片|头像", re.I)


def accepts_pdf(accept: str) -> bool:
    """Whether a file input with this ``accept`` attribute takes a PDF (empty: anything)."""
    tokens = {t.strip().lower() for t in accept.split(",") if t.strip()}
    return not tokens or bool(tokens & _PDF_ACCEPT)


def _file_text(control: FormControl) -> str:
    return " ".join((control.label, control.question, control.name, control.element_id))


def _is_cover_input(control: FormControl) -> bool:
    return bool(_COVER_RE.search(_file_text(control)))


def _is_resume_input(control: FormControl, candidates: Sequence[FormControl]) -> bool:
    """A résumé input: labelled as one, or the only file input that is not a cover letter."""
    if _is_cover_input(control):
        return False
    text = _file_text(control)
    if _RESUME_RE.search(text):
        return True
    return (
        len(candidates) == 1
        and candidates[0].ref == control.ref
        and not _PHOTO_RE.search(text)
        and accepts_pdf(control.accept)
    )


def _primary_group(
    controls: Sequence[FormControl], profile: ApplicantProfile
) -> tuple[int, int] | None:
    """``(frame, form)`` of the application form: the one with the résumé input or most matches.

    Other forms on the page (a footer newsletter, a site search) are never filled.
    """
    scores: dict[tuple[int, int], int] = {}
    file_inputs = [c for c in controls if c.kind == "file" and not _is_cover_input(c)]
    for control in controls:
        group = (control.frame, control.form)
        scores.setdefault(group, 0)
        if control.kind == "file" and _is_resume_input(control, file_inputs):
            scores[group] += 3
        elif control.visible and control.kind != "file":
            key, _ = match_key(control, profile.screening_answers)
            if key is not None:
                scores[group] += 1
    if not scores:
        return None
    return max(scores, key=lambda g: scores[g])


@dataclass
class _Filler:
    page: Any
    profile: ApplicantProfile
    resume_pdf: Path | None
    answers: Mapping[str, str]
    draft_methods: Mapping[str, str] = field(default_factory=dict)
    report: FillReport = field(default_factory=FillReport)
    uploaded_resume: bool = False
    file_inputs: list[FormControl] = field(default_factory=list)

    async def _el(self, control: FormControl, ref: str | None = None) -> Any:
        return await _find(self.page, ref or control.ref, frame=control.frame)

    async def _set_marker(self, control: FormControl, ref: str, value: str) -> None:
        await (await self._el(control, ref)).evaluate(
            "(el, v) => el.setAttribute('data-landed-filled', v)", _marker(value)
        )

    def _changed_by_human(self, control: FormControl, current: str) -> bool:
        return bool(control.filled_marker) and control.filled_marker != _marker(current)

    def _record(
        self,
        control: FormControl,
        key: str | None,
        value: str,
        source: FieldSource,
    ) -> None:
        self.report.fields.append(
            FilledField(
                ref=control.ref,
                key=key,
                label=control.display_label,
                value=_display(key, value, input_type=control.input_type),
                source=source,
                kind=control.kind,
                required=control.required,
            )
        )

    def _issue(
        self, control: FormControl, reason: IssueReason, key: str | None = None
    ) -> FieldIssue:
        return FieldIssue(
            ref=control.ref,
            label=control.display_label,
            kind=control.kind,
            required=control.required,
            reason=reason,
            key=key,
        )

    def _leave(self, control: FormControl, reason: IssueReason, key: str | None = None) -> None:
        issue = self._issue(control, reason, key)
        if control.required:
            self.report.unfilled_required.append(issue)
        else:
            self.report.skipped.append(issue)

    async def run(self, controls: Sequence[FormControl]) -> FillReport:
        primary = _primary_group(controls, self.profile)
        if primary is not None:
            frame, form = primary
            mine = [c for c in controls if c.frame == frame and c.form in (form, -1)]
            if len(mine) != len(controls):
                logger.info("Ignoring %d fields of other forms", len(controls) - len(mine))
            controls = mine
        self.report.controls = len(controls)
        self.file_inputs = [c for c in controls if c.kind == "file" and not _is_cover_input(c)]
        for control in controls:
            try:
                await self._fill_one(control)
            except Exception as exc:  # one stubborn widget must not stop the rest
                logger.info("Field not filled (%s): %s", control.kind, type(exc).__name__)
                if control.is_empty:
                    self._leave(control, "unsupported_widget")
        return self.report

    async def _fill_one(self, control: FormControl) -> None:  # noqa: PLR0911, PLR0912
        if control.kind == "file":
            await self._fill_file(control)
            return
        if not control.visible:
            return
        key, ambiguous = match_key(control, self.profile.screening_answers)
        if (
            control.kind in ("textarea", "text")
            and key is None
            and not ambiguous
            and await self._fill_open_question(control)
        ):
            return
        if ambiguous:
            self._leave_or_page(control, "ambiguous_question")
            return
        if control.kind == "combobox":
            self._leave_or_page(control, "unsupported_widget", key)
            return
        if control.kind == "checkbox_group":
            self._leave_or_page(control, "no_profile_value" if key is None else "unknown", key)
            return
        if key is None:
            reason: IssueReason = "unknown"
            if control.kind == "checkbox" and _CONSENT_RE.search(control.display_label):
                reason = "consent"
            self._leave_or_page(control, reason)
            return
        value = _profile_value(key, self.profile)
        if value is None or value == "":
            self._leave_or_page(control, "no_profile_value", key)
            return
        source: FieldSource = "screening" if key.startswith("screening:") else "profile"
        if control.kind in {"text", "textarea"}:
            await self._fill_text(control, key, value, source)
        elif control.kind == "select":
            await self._fill_select(control, key, value, source)
        elif control.kind == "radio":
            await self._fill_radio(control, key, value, source)
        elif control.kind == "checkbox":
            await self._fill_checkbox(control, key, value, source)

    def _leave_or_page(
        self, control: FormControl, reason: IssueReason, key: str | None = None
    ) -> None:
        """Keep an answer the page (or the human) already gave; otherwise report the gap."""
        if not control.is_empty:
            self._record(control, key, self._current_text(control), "page")
            return
        self._leave(control, reason, key)

    @staticmethod
    def _current_text(control: FormControl) -> str:
        if control.kind in ("radio", "checkbox_group", "select"):
            chosen = [o.label for o in control.options if o.selected]
            return ", ".join(chosen)
        if control.kind == "checkbox":
            return "已勾选" if control.checked else ""
        return control.value

    async def _fill_text(
        self, control: FormControl, key: str, value: str | bool, source: FieldSource
    ) -> None:
        text = ("Yes" if value else "No") if isinstance(value, bool) else str(value)
        if control.input_type == "date" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            self._leave_or_page(control, "no_profile_value", key)
            return
        if control.input_type == "month" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            text = text[:7]
        if control.value.strip():
            # Already answered: by us in an earlier run (marker matches) or by the page/human.
            ours = bool(control.filled_marker) and control.filled_marker == _marker(control.value)
            self._record(control, key, control.value, source if ours else "page")
            return
        await (await self._el(control)).fill(text, timeout=ACTION_TIMEOUT_MS)
        await self._set_marker(control, control.ref, text)
        self._record(control, key, text, source)

    @staticmethod
    def _preset_by_page(control: FormControl, current: Option | None) -> bool:
        """A choice we never made: the page's default or the human's own pick (no marker)."""
        if current is None or control.filled_marker or _is_placeholder(current):
            return False
        if control.kind == "radio":
            return True
        return current.default_selected or control.selected_index > 0

    async def _fill_select(
        self, control: FormControl, key: str, value: str | bool, source: FieldSource
    ) -> None:
        current = next((o for o in control.options if o.selected), None)
        if current is not None and (
            self._changed_by_human(control, current.value) or self._preset_by_page(control, current)
        ):
            self._record(control, key, current.label, "page")
            return
        option = _match_option(value, control.options, key=key)
        if option is None:
            self._leave_or_page(control, "no_matching_option", key)
            return
        if current is None or current.value != option.value or not control.filled_marker:
            await (await self._el(control)).select_option(
                value=option.value, timeout=ACTION_TIMEOUT_MS
            )
            await self._set_marker(control, control.ref, option.value)
        self._record(control, key, option.label, source)

    async def _fill_radio(
        self, control: FormControl, key: str, value: str | bool, source: FieldSource
    ) -> None:
        current = next((o for o in control.options if o.selected), None)
        if current is not None and (
            self._changed_by_human(control, current.value) or self._preset_by_page(control, current)
        ):
            self._record(control, key, current.label, "page")
            return
        option = _match_option(value, control.options, key=key)
        if option is None:
            self._leave_or_page(control, "no_matching_option", key)
            return
        if not option.selected:
            await (await self._el(control, option.ref)).check(timeout=ACTION_TIMEOUT_MS)
        for opt in control.options:
            await self._set_marker(control, opt.ref, option.value)
        self._record(control, key, option.label, source)

    async def _fill_checkbox(
        self, control: FormControl, key: str, value: str | bool, source: FieldSource
    ) -> None:
        if not isinstance(value, bool):
            self._leave_or_page(control, "no_matching_option", key)
            return
        state = "1" if control.checked else "0"
        if control.filled_marker:
            if control.filled_marker != _marker(state):  # the human changed our tick
                self._record(control, key, "Yes" if control.checked else "No", "page")
                return
        elif control.checked:  # ticked by the page or the human before we came
            self._record(control, key, "Yes", "page")
            return
        elif value:
            await (await self._el(control)).check(timeout=ACTION_TIMEOUT_MS)
            await self._set_marker(control, control.ref, "1")
        else:
            await self._set_marker(control, control.ref, "0")
        self._record(control, key, "Yes" if value else "No", source)

    def _answer(self, control: FormControl, key: str, text: str, source: FieldSource) -> None:
        self._record(control, None, text, source)
        self.report.open_answers.append(
            OpenAnswer(
                key=key,
                label=control.display_label,
                text=redact(text),
                source=source,
                ref=control.ref,
                method=self.draft_methods.get(key) if source == "draft" else None,
            )
        )

    async def _fill_open_question(self, control: FormControl) -> bool:
        """Textareas (and long free-text inputs) nobody can answer from the profile."""
        is_long = control.kind == "textarea" or (control.max_length or 0) > 300
        if not is_long:
            return False
        text = control.display_label
        key = _slug(control.name or control.element_id or text)
        answer = self.answers.get(key)
        question = OpenQuestion(
            key=key,
            ref=control.ref,
            label=text,
            required=control.required,
            kind=_question_kind(text + " " + control.name),
            max_length=control.max_length,
        )
        if answer and answer.strip():
            answer = answer.strip()
            if control.max_length:
                answer = answer[: control.max_length]
            if not control.value.strip() or not self._changed_by_human(control, control.value):
                await (await self._el(control)).fill(answer, timeout=ACTION_TIMEOUT_MS)
                await self._set_marker(control, control.ref, answer)
                source: FieldSource = "draft" if key in self.draft_methods else "answer"
                self._answer(control, key, answer, source)
            else:
                self._answer(control, key, control.value, "page")
            question.answered = True
        elif control.value.strip():
            # Text an earlier run typed (its marker still matches) is our own answer coming
            # back, not something the page or the human wrote: it keeps the "answer" source.
            ours = bool(control.filled_marker) and control.filled_marker == _marker(control.value)
            self._answer(control, key, control.value, "answer" if ours else "page")
            question.answered = True
        self.report.open_questions.append(question)
        return True

    async def _fill_file(self, control: FormControl) -> None:
        if _is_cover_input(control):
            if control.file_count == 0:
                self._leave(control, "cover_letter_file")
            return
        if not _is_resume_input(control, self.file_inputs) or self.uploaded_resume:
            if control.file_count == 0:
                self._leave(control, "unknown")
            return
        self.report.resume_input = True
        if control.file_count > 0:
            self.uploaded_resume = True
            self.report.file_uploaded = True
            self.report.resume_field = control.display_label
            self._record(control, "resume", control.file_name, "page")
            return
        if not accepts_pdf(control.accept):
            self._leave(control, "file_type", "resume")
            return
        if self.resume_pdf is None:
            self._leave(control, "no_profile_value", "resume")
            return
        locator = await self._el(control)
        await locator.set_input_files(str(self.resume_pdf), timeout=ACTION_TIMEOUT_MS)
        name = await locator.evaluate(
            "(el) => { el.setAttribute('data-landed-resume', '1');"
            " return el.files && el.files.length ? el.files[0].name : ''; }"
        )
        if name == self.resume_pdf.name:
            self.uploaded_resume = True
            self.report.file_uploaded = True
            self.report.resume_field = control.display_label
            self._record(control, "resume", str(name), "profile")
        else:
            self._leave(control, "unsupported_widget", "resume")


async def fill_form(
    page: Any,
    profile: ApplicantProfile,
    resume_pdf: Path | None,
    *,
    answers: Mapping[str, str] | None = None,
    draft_methods: Mapping[str, str] | None = None,
) -> FillReport:
    """Fill the application form of ``page`` from the profile; report the rest.

    Only the form that holds the résumé input (or most profile matches) is filled; other forms
    on the page (newsletter, search) are left alone. Fields that already hold a value
    (prefilled by the site, chosen by the human, or edited after an earlier run — detected
    through a hash marker) are kept. ``answers`` maps :attr:`OpenQuestion.key` to a
    human-approved answer (``draft_methods`` marks the keys whose text is an approved draft,
    ``"template"`` / ``"llm"``: their source is ``"draft"``); open questions without one are
    only reported. Yes/no questions whose
    wording could flip the answer (negations, another country) are left for the human. Nothing
    is submitted: the guard must already be installed by the caller.
    """
    controls = await scan_form(page)
    filler = _Filler(
        page=page,
        profile=profile,
        resume_pdf=resume_pdf,
        answers=answers or {},
        draft_methods=draft_methods or {},
    )
    report = await filler.run(controls)
    captcha = await detect_captcha(page)
    report.captcha_detected = captcha is not None and not captcha.solved
    report.captcha_kind = captcha.kind if captcha else None
    login = await detect_login(page)
    report.login_detected = login is not None
    report.account_creation_detected = login == "account_creation"
    logger.info(
        "Filled %d of %d fields (%d required left, %d open questions)",
        len([f for f in report.fields if f.source != "page"]),
        report.controls,
        len(report.unfilled_required),
        len(report.open_questions),
    )
    return report


async def application_controls(page: Any) -> list[FormControl]:
    """The controls of the form we filled (marked by :func:`fill_form`); all when none is."""
    controls = await scan_form(page)
    if any(c.frame_marked for c in controls):
        controls = [c for c in controls if c.frame_marked and c.in_marked_form is not False]
    return controls


async def unfilled_required_fields(page: Any) -> list[FieldIssue]:
    """Required fields of the application form that are still empty (re-checked at submit)."""
    issues: list[FieldIssue] = []
    for control in await application_controls(page):
        if control.required and (control.visible or control.kind == "file") and control.is_empty:
            issues.append(
                FieldIssue(
                    ref=control.ref,
                    label=control.display_label,
                    kind=control.kind,
                    required=True,
                    reason="unknown",
                )
            )
    return issues


async def resume_attached(page: Any) -> bool | None:
    """True when the résumé input holds a file, False when it is empty, None without one."""
    files = [c for c in await application_controls(page) if c.kind == "file"]
    candidates = [c for c in files if not _is_cover_input(c)]
    resume_inputs = [c for c in candidates if _is_resume_input(c, candidates)]
    if not resume_inputs:
        return None
    return any(c.file_count > 0 for c in resume_inputs)


# ── detection ───────────────────────────────────────────────────────────────────────────────

_CAPTCHA_JS = r"""
() => {
  const q = (s) => document.querySelector(s);
  const filled = (s) => [...document.querySelectorAll(s)].some((e) => (e.value || '').length > 0);
  if (q('iframe[src*="recaptcha"][src*="anchor"]:not([src*="size=invisible"]), iframe[src*="recaptcha"][src*="bframe"], .g-recaptcha:not([data-size="invisible"])')) {
    return { kind: 'recaptcha', solved: filled('[name="g-recaptcha-response"]') };
  }
  if (q('iframe[src*="hcaptcha.com"], .h-captcha')) {
    return { kind: 'hcaptcha', solved: filled('[name="h-captcha-response"], [name="g-recaptcha-response"]') };
  }
  if (q('iframe[src*="challenges.cloudflare.com"], .cf-turnstile')) {
    return { kind: 'turnstile', solved: filled('[name="cf-turnstile-response"]') };
  }
  if (q('iframe[src*="arkoselabs"], iframe[src*="funcaptcha"], #FunCaptcha')) {
    return { kind: 'arkose', solved: false };
  }
  if (q('img[alt*="captcha" i], input[name*="captcha" i], input[id*="captcha" i], #captcha')) {
    return { kind: 'captcha', solved: false };
  }
  const text = (document.body ? document.body.innerText : '').slice(0, 20000);
  if (/verify (that )?you('re| are) (a )?human|i'?m not a robot|are you a robot|press and hold/i.test(text)) {
    return { kind: 'challenge', solved: false };
  }
  return null;
}
"""  # noqa: E501 - JavaScript source

_LOGIN_JS = r"""
() => {
  const visible = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden'; };
  const pw = [...document.querySelectorAll('input[type="password"]')].filter(visible);
  if (!pw.length) { return null; }
  if (pw.length >= 2 || pw.some((el) => (el.getAttribute('autocomplete') || '').toLowerCase() === 'new-password')) {
    return 'account_creation';
  }
  const CREATE = /create (an |your )?account|^\s*(sign up|register)\b|confirm (your )?password|注册/i;
  const headings = [...document.querySelectorAll('h1, h2, h3, legend, button, input[type="submit"], [role="button"], [role="heading"]')]
    .filter((el) => el.tagName !== 'A' && !el.closest('a') && visible(el))
    .map((el) => (el.innerText || el.textContent || el.getAttribute('value') || '').replace(/\s+/g, ' ').trim());
  return headings.some((t) => CREATE.test(t)) ? 'account_creation' : 'login';
}
"""  # noqa: E501 - JavaScript source


async def detect_captcha(page: Any) -> CaptchaInfo | None:
    """The first CAPTCHA widget found in any frame (``solved`` from its response field)."""
    for value in await _eval_all(page, _CAPTCHA_JS):
        if value:
            return CaptchaInfo.model_validate(value)
    return None


async def detect_login(page: Any) -> Literal["login", "account_creation"] | None:
    """``"login"`` / ``"account_creation"`` when a visible password field asks for it."""
    found: Literal["login", "account_creation"] | None = None
    for value in await _eval_all(page, _LOGIN_JS):
        if value == "account_creation":
            return "account_creation"
        if value == "login":
            found = "login"
    return found


async def page_text(page: Any, *, limit: int = PAGE_TEXT_LIMIT) -> str:
    """Visible text of the main frame (untrusted data), capped at ``limit`` characters."""
    try:
        text = await page.inner_text("body", timeout=ACTION_TIMEOUT_MS)
    except Exception as exc:
        logger.debug("No page text: %s", type(exc).__name__)
        return ""
    return clean_text(str(text), keep_newlines=True)[:limit]


CONFIRMATION_RE = re.compile(
    r"thank(s| you),? for (applying|your application|submitting|your interest in joining)"
    r"|application (has been |was )?(submitted|received|sent|complete)\b"
    r"|we(’|')?ve received your application|we have received your application"
    r"|successfully (submitted|applied)|申请已(提交|收到)|感谢(您|你)的申请|投递成功",
    re.IGNORECASE,
)
_CONFIRM_URL_WORDS = frozenset(
    {
        "thank",
        "thanks",
        "thankyou",
        "confirmation",
        "confirmed",
        "success",
        "successful",
        "submitted",
        "applied",
    }
)


def _url_words(url: str) -> set[str]:
    parts = urlsplit(url)
    words = re.findall(r"[a-z]+", f"{parts.path} {parts.fragment}".lower())
    return {w for w in words if w in _CONFIRM_URL_WORDS}


def looks_confirmed(url: str, text: str, *, url_before: str = "", text_before: str = "") -> bool:
    """Confirmation signal: confirmation words that are *new* in the URL or in the page text.

    A URL counts only when its path / fragment gained a confirmation word the URL before the
    click did not have (``/jobs/applied-scientist/apply`` → ``/applied-scientist/submit`` does
    not count; ``/apply`` → ``/apply/thank-you`` does).
    """
    if url != url_before and _url_words(url) - _url_words(url_before):
        return True
    return bool(CONFIRMATION_RE.search(text)) and not CONFIRMATION_RE.search(text_before)


async def detect_confirmation(page: Any) -> bool:
    """True when the page looks like an application confirmation (text or URL)."""
    return looks_confirmed(str(page.url), await page_text(page, limit=20_000))


_SUBMIT_FIND_JS = r"""
(frameNo) => {
  const SUBMIT_TEXT = /\b(submit|send (my |your )?application|complete (my |your )?application|finish application|confirm and submit)\b|提交|递交|投递申请/i;
  const FINAL_TYPED = /\b(submit|apply|send|finish|complete)\b|提交|投递/i;
  const STEP_TEXT = /^\s*(next|continue|back|previous|cancel|下一步|继续|返回|取消)\b/i;
  const SAVE_TEXT = /^\s*(save|保存)\b/i;
  const MARK = '[data-landed-filled], [data-landed-resume]';
  const visible = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden'; };
  const textOf = (el) => [el.innerText || el.textContent || '', el.getAttribute('value') || '',
    el.getAttribute('aria-label') || ''].join(' ').replace(/\s+/g, ' ').trim();
  if (typeof window.__landedSubmitSeq !== 'number') { window.__landedSubmitSeq = 0; }
  if (!window.__landedRefPrefix) { window.__landedRefPrefix = 'r' + Math.random().toString(36).slice(2, 8); }
  const frameMarked = !!document.querySelector(MARK);
  const found = [];
  let order = 0;
  for (const el of document.querySelectorAll('button, input[type="submit"], input[type="image"], input[type="button"], a, [role="button"]')) {
    if (el.disabled || !visible(el)) { continue; }
    const type = (el.getAttribute('type') || '').toLowerCase();
    const text = textOf(el);
    if (STEP_TEXT.test(text) || (SAVE_TEXT.test(text) && !SUBMIT_TEXT.test(text))) { continue; }
    const typed = (el.tagName === 'BUTTON' && type === 'submit') || (el.tagName === 'INPUT' && (type === 'submit' || type === 'image'));
    let score = 0;
    if (SUBMIT_TEXT.test(text)) { score += 2; }
    if (typed && (FINAL_TYPED.test(text) || !text)) { score += 1; }
    if (score === 0) { continue; }
    const form = el.form || el.closest('form');
    const inMarked = form ? !!form.querySelector(MARK) : null;
    let ref = el.getAttribute('data-landed-submit');
    if (!ref) { window.__landedSubmitSeq += 1; ref = window.__landedRefPrefix + '-s' + window.__landedSubmitSeq; el.setAttribute('data-landed-submit', ref); }
    order += 1;
    found.push({ frame: frameNo, ref, label: text.slice(0, 80), score, order, in_marked_form: inMarked, frame_marked: frameMarked });
  }
  return found;
}
"""  # noqa: E501 - JavaScript source


async def find_submit_button(page: Any) -> SubmitButton | None:
    """The final submit control of the application form (the form :func:`fill_form` filled).

    Buttons of other forms (a footer newsletter "Submit") and of frames without our form are
    ignored once a filled form exists; among the rest the highest score wins, the first one in
    the page on a tie. "Next" / "Continue" / plain "Save" buttons are never the final submit,
    so a multi-step form gives ``None`` until its last step.
    """
    candidates: list[SubmitButton] = []
    for index, frame in enumerate(await _frames(page)):
        try:
            items = await frame.evaluate(_SUBMIT_FIND_JS, index)
        except Exception as exc:
            logger.debug("Frame %d not searched: %s", index, type(exc).__name__)
            continue
        for item in items or []:
            button = SubmitButton.model_validate(item)
            candidates.append(button.model_copy(update={"label": clean_text(button.label)}))
    if any(b.frame_marked for b in candidates):
        candidates = [b for b in candidates if b.frame_marked and b.in_marked_form is not False]
    best: SubmitButton | None = None
    for button in candidates:
        rank = (button.score + (1 if button.in_marked_form else 0), -button.frame, -button.order)
        if best is None or rank > (
            best.score + (1 if best.in_marked_form else 0),
            -best.frame,
            -best.order,
        ):
            best = button
    return best


async def _set_allow(page: Any, value: bool) -> None:
    await _eval_all(page, _SET_ALLOW_JS, value)


async def disarm_submit(page: Any, route_guard: SubmitRouteGuard | None = None) -> None:
    """Close both guard layers again after a submit attempt."""
    if route_guard is not None:
        route_guard.allow = False
    await _set_allow(page, False)


class SubmitOutcomeUnknownError(ExternalServiceError):
    """The real click on the final submit button raised: the form may have been sent."""


async def click_submit(
    page: Any,
    guard: SubmitGuard,
    *,
    route_guard: SubmitRouteGuard | None = None,
    button: SubmitButton | None = None,
    on_armed: Callable[[], None] | None = None,
) -> SubmitClick:
    """Click the final submit button — only when ``guard.can_submit()`` is true.

    A trial click (Playwright's actionability checks, nothing is clicked) runs first; only then
    does the guard move to SUBMITTING. ``on_armed`` runs right then, before anything is
    clicked (the caller persists SUBMITTING, so a killed process leaves a record); if it
    raises, the guard goes back to REVIEW_REQUIRED and nothing is clicked. Then both guard
    layers lift and the real click happens. The caller waits for the confirmation, records the
    result with ``guard.mark_submitted`` and then calls :func:`disarm_submit`.

    Raises:
        SubmitBlockedError: the guard does not allow submitting, no submit button was found,
            or the button cannot be clicked (nothing was clicked; the guard is unchanged).
        SubmitOutcomeUnknownError: the real click raised. The guard stays SUBMITTING and the
            caller must record the attempt as unconfirmed (it may have been sent).
    """
    if not guard.can_submit():
        guard.begin_submit()  # raises SubmitBlockedError / HeadlessApplyError with the reason
    button = button or await find_submit_button(page)
    retry = f"在 Chrome 里检查页面后重新运行 `landed apply start {guard.job_id or '<job_id>'}`。"
    if button is None:
        raise SubmitBlockedError(
            "页面上没有找到最终的提交按钮，所以没有提交",
            why="可能是多步表单还没到最后一步，或者页面已经变了。",
            fix=retry,
        )
    try:
        locator = await _find(page, button.ref, frame=button.frame, attr="data-landed-submit")
        await locator.click(trial=True, timeout=CLICK_TIMEOUT_MS)
    except Exception as exc:
        raise SubmitBlockedError(
            "提交按钮现在点不了，申请没有提交",
            why=f"按钮可能被遮挡、被禁用或已经从页面上消失（{type(exc).__name__}）。",
            fix=retry,
        ) from exc
    guard.begin_submit()
    if on_armed is not None:
        try:
            on_armed()
        except Exception as exc:
            guard.require_review(ReviewReason.FINAL_SUBMIT, note="submit record not saved")
            raise SubmitBlockedError(
                "没能保存提交记录，所以没有提交",
                why=f"提交前要先把「正在提交」写进投递记录（{type(exc).__name__}）。",
                fix=retry,
            ) from exc
    url_before = str(page.url)
    if route_guard is not None:
        route_guard.allow = True
    await _set_allow(page, True)
    try:
        await locator.click(timeout=CLICK_TIMEOUT_MS)
    except Exception as exc:
        await disarm_submit(page, route_guard)
        raise SubmitOutcomeUnknownError(
            "点击提交按钮时出错，申请可能已经发出",
            why=f"点击过程中出现 {type(exc).__name__}，无法确定招聘网站是否收到了申请。",
            fix="在 Chrome 里或邮箱里确认是否投递成功，再决定是否重新申请。",
        ) from exc
    logger.info("Clicked the final submit button after the human decision")
    return SubmitClick(label=button.label, frame=button.frame, url_before=url_before)
