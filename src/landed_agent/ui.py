"""Design tokens → code: Rich theme, status / tier / level styling and CLI output helpers.

This is the only Python module allowed to contain color values; they mirror
``docs/DESIGN_SYSTEM.md`` §3.2 (palette) and §8.1 (terminal) one-to-one. Change colors there
first, then here.

Terminal rules (DESIGN_SYSTEM §6.2, §8.1): glyphs instead of emoji (ASCII fallback when
``LANDED_ASCII=1`` or the stream is not UTF-8); theme from ``LANDED_THEME=auto|dark|light|ansi|
none``; no styling with ``NO_COLOR`` / non-TTY; ``--json`` bypasses Rich entirely.
"""

from __future__ import annotations

import json
import os
import re
import sys
import traceback
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from enum import Enum
from pathlib import Path
from typing import Any, Literal, TextIO

import typer
from pydantic import BaseModel, SecretStr
from rich import box
from rich.cells import cell_len
from rich.console import Console
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

from landed_agent.errors import LandedError
from landed_agent.logging_setup import redact
from landed_agent.schemas import JobStatus, Tier

__all__ = [
    "ANSI_THEME",
    "ERROR_LABELS",
    "KEEP_STYLE",
    "LEVEL_TOKENS",
    "NEXT_LABEL",
    "PALETTE",
    "STATUS_TOKENS",
    "THEME",
    "TIER_TOKENS",
    "UNBREAKABLE_STYLES",
    "AppContext",
    "Token",
    "app_context",
    "break_offsets",
    "build_theme",
    "detect_theme_mode",
    "emit",
    "emit_error",
    "exists_mark",
    "get_console",
    "glyph",
    "make_table",
    "no_style",
    "print_error",
    "print_hanging",
    "print_info",
    "print_level",
    "print_next_step",
    "print_success",
    "print_warning",
    "status_text",
    "styled_value",
    "tier_text",
    "usd",
    "use_ascii",
    "wrap_text",
]

ThemeMode = Literal["dark", "light", "ansi", "none"]


# ── CLI context ─────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class AppContext:
    """Global CLI flags, stored in ``ctx.obj`` by the root callback."""

    json: bool = False
    verbose: bool = False


def app_context(ctx: typer.Context) -> AppContext:
    """Return the :class:`AppContext` of a Typer context (defaults when run standalone)."""
    obj = ctx.obj
    return obj if isinstance(obj, AppContext) else AppContext()


# ── tokens (DESIGN_SYSTEM §3.2) ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Token:
    """One semantic design token: label + icon + color, always used together.

    ``rich_style`` is the name of the theme style (resolved by :data:`THEME` / :func:
    `build_theme`), so the same token works in dark, light and ANSI terminals. Colors are
    ``#RRGGBB``; Excel colors are ``RRGGBB`` (prefix ``FF`` for openpyxl aRGB); ``excel_fill``
    is ``None`` when the cell must not be filled.
    """

    key: str
    label_en: str
    label_zh: str
    emoji: str
    glyph: str
    ascii_glyph: str
    rich_style: str
    light_fg: str
    light_bg: str
    dark_fg: str
    dark_bg: str
    excel_fill: str | None
    excel_font: str

    @property
    def full_label(self) -> str:
        """Complete display ``<emoji> <中文> <English>`` (Kanban, legends, notifications).

        The English is left out when the Chinese label already holds it (``🛬 已获 Offer``)."""
        if self.label_en in self.label_zh:
            return f"{self.emoji} {self.label_zh}"
        return f"{self.emoji} {self.label_zh} {self.label_en}"


def _token(  # noqa: PLR0917 - table-like constructor for the token tables
    group: str,
    key: str,
    label_zh: str,
    emoji: str,
    glyph_: str,
    ascii_: str,
    colors: tuple[str, str, str, str],
    *,
    label_en: str | None = None,
    excel_fill: bool = True,
) -> Token:
    light_fg, light_bg, dark_fg, dark_bg = colors
    key = str(key)
    return Token(
        key=key,
        label_en=label_en or key,
        label_zh=label_zh,
        emoji=emoji,
        glyph=glyph_,
        ascii_glyph=ascii_,
        rich_style=f"ld.{group}.{key.lower()}",
        light_fg=light_fg,
        light_bg=light_bg,
        dark_fg=dark_fg,
        dark_bg=dark_bg,
        excel_fill=light_bg.removeprefix("#") if excel_fill else None,
        excel_font=light_fg.removeprefix("#"),
    )


# key: (light_fg, light_bg, dark_fg, dark_bg) — DESIGN_SYSTEM §8.1 PALETTE, verbatim.
PALETTE: dict[str, tuple[str, str, str, str]] = {
    "status.discovered": ("#4B5563", "#EEF1F5", "#B8C0CC", "#2A2F37"),
    "status.tailored": ("#5B3CC4", "#F1EDFF", "#C4B5FD", "#2D2650"),
    "status.applied": ("#1D5BBF", "#E8F1FD", "#8EBBFF", "#162E4F"),
    "status.oa": ("#0B6E80", "#E2F4F7", "#6DD3E3", "#0E3640"),
    "status.screen": ("#875A00", "#FCF2D4", "#F0C35A", "#3A2E0F"),
    "status.onsite": ("#A01D74", "#FCEAF5", "#F39BCF", "#431A3A"),
    "status.offer": ("#11703D", "#E3F4E9", "#6FD69A", "#123A25"),
    "status.rejected": ("#B42318", "#FDECEA", "#FF9B91", "#47201D"),
    "status.ghosted": ("#6A5D53", "#F2EFEC", "#CBBDB1", "#35302B"),
    "tier.a": ("#FFFFFF", "#1F5A99", "#FFFFFF", "#2B64A3"),
    "tier.b": ("#1F5A99", "#E6EFF8", "#9CC3EE", "#1A2D44"),
    "tier.c": ("#4B5563", "#F3F4F6", "#C2C8D0", "#2C3036"),
    "tier.skip": ("#6B7280", "#FFFFFF", "#9AA1AC", "#1E1E1E"),
    "level.success": ("#11703D", "#E3F4E9", "#6FD69A", "#123A25"),
    "level.info": ("#1F5A99", "#E6EFF8", "#9CC3EE", "#1A2D44"),
    "level.warning": ("#B04A0C", "#FEF0E6", "#FDB27D", "#43260F"),
    "level.error": ("#B42318", "#FDECEA", "#FF9B91", "#47201D"),
}

STATUS_TOKENS: dict[str, Token] = {
    t.key: t
    for t in (
        _token(
            "status", JobStatus.DISCOVERED, "已发现", "🆕", "○", "o", PALETTE["status.discovered"]
        ),
        _token("status", JobStatus.TAILORED, "已定制", "📄", "✎", "~", PALETTE["status.tailored"]),
        _token("status", JobStatus.APPLIED, "已投递", "📤", "→", ">", PALETTE["status.applied"]),
        _token("status", JobStatus.OA, "在线测评", "💻", "#", "#", PALETTE["status.oa"]),
        _token("status", JobStatus.SCREEN, "初面", "📞", "☎", "@", PALETTE["status.screen"]),
        _token("status", JobStatus.ONSITE, "终面", "🤝", "◉", "*", PALETTE["status.onsite"]),
        _token("status", JobStatus.OFFER, "已获 Offer", "🛬", "★", "$", PALETTE["status.offer"]),
        _token("status", JobStatus.REJECTED, "未通过", "🚫", "×", "-", PALETTE["status.rejected"]),
        _token("status", JobStatus.GHOSTED, "无回音", "🔇", "…", ".", PALETTE["status.ghosted"]),
    )
}

TIER_TOKENS: dict[str, Token] = {
    t.key: t
    for t in (
        _token("tier", Tier.A, "必投精改", "🥇", "[A]", "[A]", PALETTE["tier.a"]),
        _token("tier", Tier.B, "常规投递", "🥈", "[B]", "[B]", PALETTE["tier.b"]),
        _token("tier", Tier.C, "备选", "🥉", "[C]", "[C]", PALETTE["tier.c"]),
        _token(
            "tier",
            Tier.SKIP,
            "忽略",
            "⏭️",
            "[-]",
            "[-]",
            PALETTE["tier.skip"],
            excel_fill=False,
        ),
    )
}

LEVEL_TOKENS: dict[str, Token] = {
    t.key: t
    for t in (
        _token(
            "level", "success", "成功", "✅", "✓", "+", PALETTE["level.success"], label_en="Success"
        ),
        _token("level", "info", "提示", "ℹ️", "i", "i", PALETTE["level.info"], label_en="Info"),
        _token(
            "level",
            "warning",
            "注意",
            "⚠️",
            "!",
            "!",
            PALETTE["level.warning"],
            label_en="Warning",
        ),
        _token("level", "error", "错误", "❌", "✗", "x", PALETTE["level.error"], label_en="Error"),
    )
}


# ── themes (DESIGN_SYSTEM §8.1) ─────────────────────────────────────────────────────────────

BASE: dict[str, dict[str, str]] = {
    "dark": {
        "ld.brand": "bold #8CB4E0",
        "ld.accent": "#5EC7B7",
        "ld.cmd": "bold #5EC7B7",
        "ld.muted": "#A3ACB9",
        "ld.border": "#4B5563",
        "ld.path": "#8CB4E0",
        "ld.title": "bold",
        "ld.th": "bold",
        "ld.num": "bold",
    },
    "light": {
        "ld.brand": "bold #1F5A99",
        "ld.accent": "#0F766E",
        "ld.cmd": "bold #0F766E",
        "ld.muted": "#6B7280",
        "ld.border": "#C3CAD4",
        "ld.path": "#1F5A99",
        "ld.title": "bold",
        "ld.th": "bold",
        "ld.num": "bold",
    },
}
PLAIN = frozenset({"tier.c", "tier.skip", "level.info"})  # not bold
SOLID = frozenset({"tier.a"})  # solid badge


def build_theme(mode: Literal["dark", "light"]) -> Theme:
    """Build the ``ld.*`` theme for a dark or light terminal (``ld.<key>`` + ``.badge``)."""
    i = 0 if mode == "light" else 2
    styles = dict(BASE[mode])
    for key, pal in PALETTE.items():
        fg, bg = pal[i], pal[i + 1]
        if key in SOLID:
            styles[f"ld.{key}"] = f"bold {fg} on {bg}"
        else:
            styles[f"ld.{key}"] = fg if key in PLAIN else f"bold {fg}"
        styles[f"ld.{key}.badge"] = f"{fg} on {bg}"
    brand = BASE[mode]["ld.brand"].removeprefix("bold ")
    styles |= {
        "bar.complete": brand,
        "bar.pulse": brand,
        "progress.spinner": brand,
        "bar.finished": PALETTE["level.success"][i],
        "progress.percentage": "bold",
        "progress.elapsed": BASE[mode]["ld.muted"],
        "progress.remaining": BASE[mode]["ld.muted"],
    }
    return Theme(styles)


_ANSI_STYLES: dict[str, str] = {
    "ld.brand": "bold blue",
    "ld.accent": "cyan",
    "ld.cmd": "bold cyan",
    "ld.muted": "dim",
    "ld.border": "dim",
    "ld.path": "blue",
    "ld.title": "bold",
    "ld.th": "bold",
    "ld.num": "bold",
    "ld.status.discovered": "bold",
    "ld.status.tailored": "bold magenta",
    "ld.status.applied": "bold blue",
    "ld.status.oa": "bold cyan",
    "ld.status.screen": "bold yellow",
    "ld.status.onsite": "bold bright_magenta",
    "ld.status.offer": "bold green",
    "ld.status.rejected": "bold red",
    "ld.status.ghosted": "dim",
    "ld.tier.a": "bold reverse",
    "ld.tier.b": "bold",
    "ld.tier.c": "none",
    "ld.tier.skip": "dim",
    "ld.level.success": "bold green",
    "ld.level.info": "blue",
    "ld.level.warning": "bold yellow",
    "ld.level.error": "bold red",
}
#: Follows the terminal's own palette; ``.badge`` variants equal the base styles.
ANSI_THEME = Theme(
    {
        **_ANSI_STYLES,
        **{f"{name}.badge": style for name, style in _ANSI_STYLES.items() if name.count(".") == 2},
    }
)

_THEMES: dict[str, Theme] = {
    "dark": build_theme("dark"),
    "light": build_theme("light"),
    "ansi": ANSI_THEME,
    "none": ANSI_THEME,
}
_DARK_BACKGROUNDS = frozenset({0, 1, 2, 3, 4, 5, 6, 8})


def detect_theme_mode() -> ThemeMode:
    """Pick the terminal theme from ``LANDED_THEME`` (default ``auto``).

    ``auto`` reads the last field of ``COLORFGBG``: 0–6 or 8 → dark, other numbers → light,
    unreadable → ``ansi`` (the terminal's own colors, the safest choice).
    """
    requested = os.environ.get("LANDED_THEME", "auto").strip().lower()
    if requested in {"dark", "light", "ansi", "none"}:
        return requested  # type: ignore[return-value]
    background = os.environ.get("COLORFGBG", "").rsplit(";", 1)[-1].strip()
    if background.isdigit():
        return "dark" if int(background) in _DARK_BACKGROUNDS else "light"
    return "ansi"


#: Theme selected at import time (``get_console`` re-detects on every call).
THEME: Theme = _THEMES[detect_theme_mode()]


def no_style() -> bool:
    """True when output must carry no styling at all: ``NO_COLOR`` (any value) or
    ``LANDED_THEME=none`` (DESIGN_SYSTEM §8.1, §9). No colour, and no bold or dim either.

    A non-TTY stream is unstyled too, but Rich detects that by itself (``color_system="auto"``).
    """
    return detect_theme_mode() == "none" or bool(os.environ.get("NO_COLOR"))


def get_console(*, stderr: bool = False) -> Console:
    """Return a Rich console with the Landed theme bound to the current stdout / stderr."""
    return Console(
        theme=_THEMES[detect_theme_mode()],
        stderr=stderr,
        highlight=False,
        emoji=False,
        color_system=None if no_style() else "auto",
    )


def _is_utf8(stream: TextIO | None) -> bool:
    encoding = (getattr(stream, "encoding", None) or "utf-8").lower().replace("-", "")
    return encoding.startswith("utf8")


def use_ascii(stream: TextIO | None = None) -> bool:
    """True when glyphs must fall back to ASCII (``LANDED_ASCII=1`` or a non-UTF-8 stream)."""
    if os.environ.get("LANDED_ASCII", "").strip() == "1":
        return True
    return not _is_utf8(stream if stream is not None else sys.stdout)


def glyph(token: Token) -> str:
    """The terminal glyph for ``token`` (ASCII fallback when needed)."""
    return token.ascii_glyph if use_ascii() else token.glyph


def _lookup(tokens: Mapping[str, Token], value: str) -> Token | None:
    value = str(value)
    if value in tokens:
        return tokens[value]
    folded = value.strip().casefold()
    return next((t for k, t in tokens.items() if k.casefold() == folded), None)


def status_text(status: str) -> Text:
    """Compact status display: glyph + English label in the status color, e.g. ``# OA``."""
    token = _lookup(STATUS_TOKENS, status)
    if token is None:
        return Text.assemble(("?", "ld.muted"), " ", (str(status), "ld.muted"))
    return Text.assemble((glyph(token), token.rich_style), " ", (token.label_en, token.rich_style))


def tier_text(tier: str) -> Text:
    """Compact tier display: tier A is a solid `` A `` badge, others their glyph (``[B]``).

    The badge needs a styled terminal: with ``NO_COLOR``, ``LANDED_THEME=none``, a non-TTY stdout
    or ``LANDED_ASCII=1`` tier A falls back to ``[A]`` like the others (a bare `` A `` would be
    invisible as a badge).
    """
    token = _lookup(TIER_TOKENS, tier)
    if token is None:
        return Text(f"[{tier}]", style="ld.muted")
    isatty = getattr(sys.stdout, "isatty", None)
    styled = not no_style() and callable(isatty) and bool(isatty())
    if token.key == Tier.A and styled and not use_ascii():
        return Text(f" {token.key} ", style=token.rich_style)
    return Text(glyph(token), style=token.rich_style)


# ── messages ────────────────────────────────────────────────────────────────────────────────

#: Labels of the three error lines (DESIGN_SYSTEM §7.3).
ERROR_LABELS: tuple[str, str, str] = ("发生了什么", "为什么", "下一步")
#: Label in front of a warning's fix (DESIGN_SYSTEM §8.1, `landed doctor`).
FIX_LABEL = "修复："
#: Label in front of a result's next step (DESIGN_SYSTEM §7.4; §8.1 output skeleton, step 5):
#: always 「下一步：」 with a full-width colon. The error layout's aligned 「下一步」 column
#: (§7.3, :data:`ERROR_LABELS`) is the only other form.
NEXT_LABEL = "下一步："
_CENT = 0.01


def usd(amount: float) -> str:
    """Format an LLM amount (DESIGN_SYSTEM §7.6): ``$1.23``; below one cent ``<$0.01``."""
    if 0 < amount < _CENT:
        return "<$0.01"
    return f"${amount:,.2f}"


# ── untrusted text (DESIGN_SYSTEM §8.1: control characters are shown, never sent) ─────────

_BIDI = "\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069"
#: Terminal control characters (C0, DEL, C1) and the bidi controls that reorder a line.
_CONTROLS = re.compile(f"[\x00-\x1f\x7f-\x9f{_BIDI}]")
_CONTROLS_BUT_NEWLINE = re.compile(f"[\x00-\x09\x0b-\x1f\x7f-\x9f{_BIDI}]")
#: What ``json.dumps(ensure_ascii=False)`` leaves raw (it escapes C0 itself): DEL, C1, bidi.
_JSON_RAW_CONTROLS = re.compile(f"[\x7f-\x9f{_BIDI}]")


def _written_out(match: re.Match[str]) -> str:
    code = ord(match.group())
    return f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}"


def escape_controls(text: str, *, keep_newlines: bool = False) -> str:
    """``text`` with its control characters written out: ESC → ``\\x1b``, U+202E → ``\\u202e``.

    Text that came from outside (arguments typed or built by an agent from posting and e-mail
    text, file contents, exception messages) reaches the terminal through this, so it cannot
    clear the screen, recolour it or reorder the line. ``keep_newlines`` keeps ``\\n`` (an error
    part's line break) and escapes every other control character.
    """
    return (_CONTROLS_BUT_NEWLINE if keep_newlines else _CONTROLS).sub(_written_out, text)


def _path_text(where: str, link: str | Path | None = None) -> Text:
    text = Text(escape_controls(where), style="ld.path")
    path = Path(link if link is not None else where).expanduser()
    if path.is_absolute() and path.exists():
        text.stylize(f"link {path.as_uri()}")
    return text


# ── wrapping (CJK-aware; commands, paths and ids never break) ──────────────────────────────

#: A span style with no colour that only keeps a short label on one line (``单一来源 · 同一网站``):
#: CJK text otherwise breaks between any two characters. Not in the theme; rich renders an
#: unknown span style as no style.
KEEP_STYLE = "ld.keep"
#: Text (a span, or a whole ``Text`` by its base style) in these styles is never broken
#: across lines: a command, a path, an id, a kept label.
UNBREAKABLE_STYLES = frozenset({"ld.cmd", "ld.path", KEEP_STYLE})
_CJK = re.compile("[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef\u3000-\u303f]")
_CODE_SPAN = re.compile(r"`[^`\n]+`")
# A short 「…」 quote (a file or section name) stays on one line.
_SHORT_QUOTE = re.compile(r"「[^「」\n]{1,16}」")
#: A ``<placeholder>`` (``<job_id>``, ``<草稿.json>``) is one unit even when it holds Chinese.
_PLACEHOLDER = re.compile(r"<[^<>\s]+>")
#: The full display of a status without its emoji (§3.1: ``未通过 Rejected``, ``已获 Offer``)
#: stays on one line, so 「未」 never ends a line with 「通过」 on the next.
_STATUS_LABEL = re.compile(
    "|".join(
        re.escape(label)
        for label in sorted(
            (
                t.label_zh if t.label_en in t.label_zh else f"{t.label_zh} {t.label_en}"
                for t in STATUS_TOKENS.values()
            ),
            key=len,
            reverse=True,
        )
    )
)
#: A line holds at least this many Chinese units (no 「知。」 or 「3 项」 alone on a line).
_WIDOW_MIN = 3
#: A number glued to the Chinese unit after it (``3 项``, ``1,234 个``).
_DIGITS_THEN_CJK = re.compile("\\d[\\d,.]* *[\u2e80-\u9fff]")
# Punctuation that may not start a line / end a line (kinsoku). Closing CJK punctuation is
# carried down with the character before it even across a space; ASCII punctuation only when
# glued to it ("a ." before a path is a separate word).
_CJK_CLOSING = frozenset("，。、；：？！）」』】》〉〕］｝〗〙”’…％·")
_NO_LINE_START = _CJK_CLOSING | frozenset(",.;:?!)]}%")
_NO_LINE_END = frozenset("（「『【《〈〔［｛〖〘“‘([{")
# A comparison sign stays with the number after it, even across a space ("≤ 2 分钟").
_MATH_LEAD = frozenset("≤≥≈<>=~")


def _unbreakable(style: object) -> bool:
    """Whether ``style`` (a style name such as ``"ld.cmd bold"``) marks unbreakable text."""
    return any(part in UNBREAKABLE_STYLES for part in str(style or "").split())


def _locked(text: Text, fit: int | None = None) -> list[bool]:
    """Which characters belong to an unbreakable unit.

    Commands, paths, kept labels (by style) and ``<placeholders>`` are always locked. Backtick
    code, a short 「…」 quote and a full status label are locked only when they fit in ``fit``
    cells (``None``: always), so a narrow help column still breaks them between words instead
    of folding them inside one.
    """
    plain = text.plain
    if _unbreakable(text.style):  # Text(cmd, style="ld.cmd"): the whole text is one unit
        return [True] * len(plain)
    locked = [False] * len(plain)
    ranges = [(m.start(), m.end()) for m in _PLACEHOLDER.finditer(plain)]
    ranges += [
        (m.start(), m.end())
        for pattern in (_CODE_SPAN, _SHORT_QUOTE, _STATUS_LABEL)
        for m in pattern.finditer(plain)
        if fit is None or cell_len(m.group()) <= fit
    ]
    ranges += [(span.start, span.end) for span in text.spans if _unbreakable(span.style)]
    for start, end in ranges:
        for index in range(max(0, start), min(len(plain), end)):
            locked[index] = True
    return locked


def _tokens(text: Text, fit: int | None = None) -> list[tuple[int, int]]:
    """Break units: one CJK character, one English word, or one unbreakable span (+ spaces)."""
    plain = text.plain
    locked = _locked(text, fit)
    tokens: list[tuple[int, int]] = []
    index, size = 0, len(plain)
    while index < size:
        start = index
        if locked[index]:
            while index < size and locked[index]:
                index += 1
        elif plain[index] == " ":
            pass
        elif _CJK.match(plain[index]):
            index += 1
        else:
            while (
                index < size
                and plain[index] != " "
                and not locked[index]
                and not _CJK.match(plain[index])
            ):
                index += 1
        while index < size and plain[index] == " ":
            index += 1
        tokens.append((start, index))
    merged: list[tuple[int, int]] = []
    for start, end in tokens:
        previous = plain[merged[-1][0] : merged[-1][1]] if merged else ""
        shown = previous.rstrip(" ")
        glue = (
            bool(previous)
            and (
                plain[start] in _CJK_CLOSING
                or (plain[start] in _NO_LINE_START and not previous.endswith(" "))
                or previous[-1] in _NO_LINE_END
                # a free comparison sign (not the ">" closing a <placeholder>)
                or (shown[-1:] in _MATH_LEAD and not locked[merged[-1][0] + len(shown) - 1])
                or (shown.isdigit() and bool(_CJK.match(plain[start])))
            )
        )
        if glue:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def _reads_chinese(plain: str, token: tuple[int, int], locked: list[bool]) -> bool:
    """A unit that reads as Chinese: a CJK character (with its punctuation) or a number glued
    to one (``3 项``). Locked units (commands, quotes, labels) never count."""
    start, end = token
    piece = plain[start:end].rstrip(" ")
    if not piece or any(locked[start:end]):
        return False
    return bool(_CJK.match(piece[0])) or bool(_DIGITS_THEN_CJK.match(piece))


def _is_widow(plain: str, tokens: Sequence[tuple[int, int]], locked: list[bool]) -> bool:
    """A line of only one or two Chinese units (``知。``, ``全）``, ``3 项``)."""
    return 0 < len(tokens) < _WIDOW_MIN and all(_reads_chinese(plain, t, locked) for t in tokens)


def _without_widows(
    plain: str,
    tokens: list[tuple[int, int]],
    locked: list[bool],
    offsets: list[int],
    width: int,
) -> list[int]:
    """``offsets`` with a break moved back wherever a line is a Chinese widow.

    A widow pulls Chinese units down from the line above until it holds :data:`_WIDOW_MIN`, as
    many as it can: a Latin word, a locked unit or a space stops the pull (a space only lets a
    number through: 「确认 3 项」), and so does leaving the line above empty or a widow itself.
    A widow still short after that takes the Latin word or locked unit it stopped at along
    (「`landed doctor` 确认。」 rather than 「确认。」 alone) when the two fit on one line.
    Only the start of the short line moves, so the lines after it stay as they are.
    """
    index = {start: i for i, (start, _end) in enumerate(tokens)}
    moved = list(offsets)
    for line in range(len(moved)):
        above_start = moved[line - 1] if line else 0
        after = moved[line + 1] if line + 1 < len(moved) else len(plain)
        if not {above_start, moved[line]} <= index.keys() or (
            after != len(plain) and after not in index
        ):
            continue  # a line starts inside a folded long word
        above, first = index[above_start], index[moved[line]]
        stop = index.get(after, len(tokens))
        if not _is_widow(plain, tokens[first:stop], locked):
            continue
        pulled = first
        while stop - pulled < _WIDOW_MIN and pulled - 1 > above:
            start, end = tokens[pulled - 1]
            spaced = plain[start:end] != plain[start:end].rstrip(" ")
            number_next = plain[tokens[pulled][0]].isdigit()
            if not _reads_chinese(plain, tokens[pulled - 1], locked) or (
                spaced and not number_next
            ):
                break
            if _is_widow(plain, tokens[above : pulled - 1], locked):
                break
            pulled -= 1
        starts = [pulled]
        if (
            stop - pulled < _WIDOW_MIN
            and pulled - 1 > above
            and plain[tokens[pulled - 1][0]] != " "
            and not _reads_chinese(plain, tokens[pulled - 1], locked)
            and not _is_widow(plain, tokens[above : pulled - 1], locked)
        ):
            starts.insert(0, pulled - 1)  # the code span / word before it comes along
        last_start, last_end = tokens[stop - 1]
        visible_end = last_start + len(plain[last_start:last_end].rstrip(" "))
        for start in starts:
            if start < first and cell_len(plain[tokens[start][0] : visible_end]) <= width:
                moved[line] = tokens[start][0]
                break
    return moved


def break_offsets(text: Text | str, width: int, *, fold: bool = False) -> list[int]:
    """Where the lines of one paragraph start when it is wrapped to ``width`` cells.

    The one set of line-breaking rules for every Landed text (results, errors, ``--help``):
    a line may break between two Chinese characters or between Chinese and a Latin word, never
    inside a Latin word, a ``<placeholder>``, backtick code, a command or path span, a short
    「…」 quote or a full status label (``未通过 Rejected``); closing punctuation never starts a
    line and opening punctuation never ends one; a number stays with the Chinese unit after it
    (``3 项``) and a comparison sign with its number (``≤ 2``); no line holds only one or two
    Chinese units (``全）`` pulls characters down from the line above).

    A unit wider than ``width`` stays whole on its own line, or with ``fold`` (help tables,
    which would otherwise cut it) is folded between characters; backtick code, quotes and status
    labels wider than ``width`` are broken between their words in ``fold`` mode.
    """
    body = text if isinstance(text, Text) else Text(text)
    plain = body.plain
    width = max(1, width)
    fit = width if fold else None
    tokens = _tokens(body, fit)
    locked = _locked(body, fit)
    offsets: list[int] = []
    column = 0
    for start, end in tokens:
        piece = plain[start:end]
        visible = piece.rstrip(" ")
        size = cell_len(visible)
        if column and column + size > width:
            offsets.append(start)
            column = 0
        if fold and size > width:  # wider than a whole line (a long path): fold it
            for index in range(start, start + len(visible)):
                char_width = cell_len(plain[index])
                if column and column + char_width > width:
                    offsets.append(index)
                    column = 0
                column += char_width
            column += cell_len(piece[len(visible) :])
        else:
            column += cell_len(piece)
    return _without_widows(plain, tokens, locked, offsets, width)


def wrap_text(text: Text | str, width: int) -> list[Text]:
    """Wrap ``text`` to ``width`` cells with the rules of :func:`break_offsets`.

    Backtick spans, ``<placeholders>``, short ``「…」`` quotes (≤ 16 characters), full status
    labels and text styled ``ld.cmd`` / ``ld.path`` / :data:`KEEP_STYLE` (a span, or the whole
    ``Text`` by its base style) are never broken; a comparison sign (``≤``, ``≥`` …) stays with
    what follows. One that does not fit starts a new line, and one wider than ``width`` stays
    whole on its own line (print it with ``soft_wrap=True``). ``\n`` starts a new line;
    trailing spaces are removed.
    """
    body = text if isinstance(text, Text) else Text(text)
    width = max(1, width)
    lines: list[Text] = []
    for paragraph in body.split("\n", allow_blank=True):
        if not paragraph.plain:
            lines.append(Text(""))
            continue
        for line in paragraph.divide(break_offsets(paragraph, width)):
            line.rstrip()
            lines.append(line)
    return lines


def print_hanging(
    prefix: Text | str,
    body: Text | str,
    *,
    indent: int,
    console: Console | None = None,
) -> None:
    """``prefix`` + ``body`` wrapped with :func:`wrap_text`; continuation lines start at ``indent``.

    Printed line by line without padding (no trailing spaces); a long command or path is
    never split (it may run past the right edge instead).
    """
    out = console or get_console()
    lead = prefix if isinstance(prefix, Text) else Text(prefix)
    width = max(20, out.width - max(indent, cell_len(lead.plain)))
    for number, line in enumerate(wrap_text(body, width)):
        start = lead if number == 0 else Text(" " * indent)
        out.print(Text.assemble(start, line), soft_wrap=True, crop=False)


def print_level(
    level: str,
    message: Text | str,
    *,
    indent: int = 0,
    keep_newlines: bool = True,
    console: Console | None = None,
) -> None:
    """``✓ / i / ! / ✗ message`` (a result line) wrapped under the message, never back to the
    glyph's column. A ``str`` message goes through :func:`escape_controls` (``keep_newlines``
    as there); a ``Text`` is printed as built (whoever built it escaped its parts)."""
    token = LEVEL_TOKENS[level]
    prefix = Text.assemble(" " * indent, (glyph(token), token.rich_style), " ")
    body = (
        message
        if isinstance(message, Text)
        else Text(escape_controls(message, keep_newlines=keep_newlines), style=token.rich_style)
    )
    print_hanging(prefix, body, indent=indent + 2, console=console)


def print_next_step(
    body: Text | str,
    *,
    hints: Sequence[Text | str] = (),
    indent: int = 2,
    context: str | None = None,
    console: Console | None = None,
) -> None:
    """``下一步：<body>`` (DESIGN_SYSTEM §7.4) indented ``indent``; wrapped lines and each muted
    ``hint`` line up after the label. A ``str`` body or hint is plain text in which backtick
    code stays whole; style command parts ``ld.cmd`` in a ``Text`` so they are never split.
    ``context`` names what the step is for in the label: ``下一步（简历母版等 2 项）：``.

    When a command of the body or a hint is too wide for the space after the label but fits two
    columns in, the label stands alone and the body and hints start on the next lines there
    (§8.1: a command gets a line of its own, whole and copyable). When it does not fit there
    either, the label stays and the command overflows whole on its own line.
    """
    out = console or get_console()
    label = (
        NEXT_LABEL
        if context is None
        else f"{NEXT_LABEL.removesuffix('：')}（{escape_controls(context)}）："
    )
    lead = Text.assemble(" " * indent, (label, "ld.muted"))
    column = indent + cell_len(label)
    shown = body if isinstance(body, Text) else Text(escape_controls(body))
    muted = [
        Text.assemble(hint, style="ld.muted")
        if isinstance(hint, Text)
        else Text(escape_controls(hint), style="ld.muted")
        for hint in hints
    ]
    texts = [shown, *muted]
    if _overflows(texts, out.width - column) and not _overflows(texts, out.width - indent - 2):
        out.print(lead, soft_wrap=True, crop=False)
        column = indent + 2
        lead = Text(" " * column)
    print_hanging(lead, shown, indent=column, console=out)
    for hint in muted:
        print_hanging(Text(" " * column), hint, indent=column, console=out)


def _overflows(texts: Sequence[Text], width: int) -> bool:
    """Whether a line of ``texts`` wrapped to ``width`` is wider than ``width`` (an unbreakable
    command that does not fit)."""
    if width < 1:
        return True
    return any(cell_len(line.plain) > width for text in texts for line in wrap_text(text, width))


def print_success(
    message: str, *, where: str | None = None, link: str | Path | None = None
) -> None:
    """``✓ message`` (+ the result path on the next line, as a clickable link when possible).

    A long message wraps with a two-space hanging indent (never back to column 0, no trailing
    spaces). ``where`` is the text shown (e.g. vault-relative); ``link`` the absolute path
    behind the ``file://`` link (defaults to ``where``).
    """
    console = get_console()
    print_level("success", message, console=console)
    if where:
        console.print(Text.assemble("  ", _path_text(where, link)), soft_wrap=True, crop=False)


def print_info(message: str) -> None:
    """``i message`` in the info style (wrapped with a two-space hanging indent)."""
    print_level("info", message, keep_newlines=False)


def print_warning(message: str, *, fix: str | None = None) -> None:
    """``! message`` (+ an indented ``修复：fix`` line)."""
    console = get_console()
    print_level("warning", message, console=console)
    if fix:
        lead = Text.assemble("    ", (FIX_LABEL, "ld.muted"))
        shown = Text(escape_controls(fix, keep_newlines=True))
        print_hanging(lead, shown, indent=4 + cell_len(FIX_LABEL), console=console)


def print_error(err: LandedError, *, verbose: bool = False) -> None:
    """Render ``err`` on stderr in the DESIGN_SYSTEM §7.3 layout.

    A ``✗ <title>`` result line, then the indented, aligned parts 发生了什么 / 为什么 / 下一步
    (empty parts are omitted; ``\n`` in a part starts a new aligned line). ``verbose`` adds the
    error code, details and the traceback. Every part goes through :func:`escape_controls`:
    an error often quotes what the user typed or what a file contained.
    """
    console = get_console(stderr=True)
    print_level("error", err.title, keep_newlines=False, console=console)
    rows = [
        (label, value)
        for label, value in zip(ERROR_LABELS, (err.what, err.why, err.fix), strict=True)
        if value
    ]
    if rows:
        width = max(cell_len(label) for label, _ in rows)
        for label, value in rows:
            pad = " " * (width - cell_len(label) + 2)
            prefix = Text.assemble("  ", (label, "ld.muted"), pad)
            shown = Text(escape_controls(value, keep_newlines=True))
            print_hanging(prefix, shown, indent=width + 4, console=console)
    if verbose:
        console.print(Text(f"  code: {escape_controls(err.code)}", style="ld.muted"))
        if err.details:  # _dumps already writes every control character as \uXXXX
            console.print(Text(f"  details: {_dumps(err.details)}", style="ld.muted"))
        source: BaseException = err
        if err.__traceback__ is None and err.__cause__ is not None:
            source = err.__cause__  # wrapped unexpected error: show the original traceback
        if source.__traceback__ is not None:
            text = "".join(traceback.format_exception(source))
            console.print(Text(escape_controls(redact(text), keep_newlines=True), style="ld.muted"))


def styled_value(value: str) -> Text:
    """A settings value, muted when it is ``(not set)``."""
    return Text(value, style="ld.muted" if value == "(not set)" else "")


def exists_mark(exists: bool) -> Text:
    """``✓`` when a path exists, ``✗`` when it does not."""
    token = LEVEL_TOKENS["success" if exists else "error"]
    return Text(glyph(token), style=token.rich_style)


# box.SIMPLE_HEAD with an ASCII rule under the header (``LANDED_ASCII=1``).
_ASCII_SIMPLE_HEAD = box.Box(
    "    \n    \n -- \n    \n    \n    \n    \n    \n",
    ascii=True,
)


def make_table(title: str | None = None) -> Table:
    """A table in the house style (DESIGN_SYSTEM §8.1); an ASCII header rule when needed."""
    return Table(
        title=title,
        title_justify="left",
        title_style="ld.title",
        box=_ASCII_SIMPLE_HEAD if use_ascii() else box.SIMPLE_HEAD,
        header_style="ld.th",
        show_edge=False,
        pad_edge=False,
    )


# ── emit ────────────────────────────────────────────────────────────────────────────────────


def _json_default(value: Any) -> Any:  # noqa: PLR0911 - one branch per type
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, SecretStr):
        return "(set)" if value.get_secret_value() else "(not set)"
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, set | frozenset | tuple):
        return list(value)
    return str(value)


def _dumps(data: Any) -> str:
    """JSON with Chinese kept readable and no control character left raw.

    ``ensure_ascii=False`` keeps 中文 as is; ``json.dumps`` escapes C0 itself, and DEL, C1 and
    the bidi controls are rewritten as ``\\uXXXX``. That is safe on the dumped string: outside
    strings JSON holds only ASCII, so these characters can only be inside a string.
    """
    dumped = json.dumps(data, ensure_ascii=False, default=_json_default)
    return _JSON_RAW_CONTROLS.sub(lambda match: f"\\u{ord(match.group()):04x}", dumped)


def _write_json(payload: Mapping[str, Any]) -> None:
    sys.stdout.write(_dumps(payload) + "\n")
    sys.stdout.flush()


def emit(
    data: Mapping[str, Any], *, json_mode: bool, human: Callable[[], None] | None = None
) -> None:
    """Output a command result.

    JSON mode prints exactly one JSON object on stdout (``{"ok": true, ...data}``, dates in ISO
    format, no styling). Human mode calls ``human()``, or prints ``data`` as a key/value table
    when no renderer is given.
    """
    if json_mode:
        body = dict(data)
        ok = body.pop("ok", True)
        _write_json({"ok": ok, **body})
        return
    if human is not None:
        human()
        return
    table = make_table()
    table.add_column("Key", style="ld.muted", no_wrap=True)
    table.add_column("Value", overflow="fold")
    for key, value in data.items():
        shown = escape_controls(value) if isinstance(value, str) else _dumps(value)
        table.add_row(Text(escape_controls(str(key))), Text(shown))
    get_console().print(table)


def emit_error(err: LandedError, *, json_mode: bool, verbose: bool = False) -> None:
    """Output an error: ``{"ok": false, "error": {...}}`` on stdout, or the panel on stderr."""
    if json_mode:
        _write_json({"ok": False, "error": err.to_dict()})
    else:
        print_error(err, verbose=verbose)
