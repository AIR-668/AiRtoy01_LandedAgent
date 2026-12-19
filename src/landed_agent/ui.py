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
import sys
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time
from enum import Enum
from pathlib import Path
from typing import Any, Literal, TextIO

import typer
from pydantic import BaseModel, SecretStr
from rich import box
from rich.console import Console
from rich.padding import Padding
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

from landed_agent.errors import LandedError
from landed_agent.logging_setup import redact
from landed_agent.schemas import JobStatus, Tier

__all__ = [
    "ANSI_THEME",
    "ERROR_LABELS",
    "LEVEL_TOKENS",
    "PALETTE",
    "STATUS_TOKENS",
    "THEME",
    "TIER_TOKENS",
    "AppContext",
    "Token",
    "app_context",
    "build_theme",
    "detect_theme_mode",
    "emit",
    "emit_error",
    "exists_mark",
    "get_console",
    "glyph",
    "make_table",
    "print_error",
    "print_info",
    "print_success",
    "print_warning",
    "status_text",
    "styled_value",
    "tier_text",
    "usd",
    "use_ascii",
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
        """Complete display ``<emoji> <中文> <English>`` (Kanban, legends, notifications)."""
        if self.label_zh == self.label_en:
            return f"{self.emoji} {self.label_en}"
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


def get_console(*, stderr: bool = False) -> Console:
    """Return a Rich console with the Landed theme bound to the current stdout / stderr."""
    mode = detect_theme_mode()
    no_style = mode == "none" or bool(os.environ.get("NO_COLOR"))
    return Console(
        theme=_THEMES[mode],
        stderr=stderr,
        highlight=False,
        emoji=False,
        color_system=None if no_style else "auto",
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
    styled = (
        not os.environ.get("NO_COLOR")
        and detect_theme_mode() != "none"
        and callable(isatty)
        and bool(isatty())
    )
    if token.key == Tier.A and styled and not use_ascii():
        return Text(f" {token.key} ", style=token.rich_style)
    return Text(glyph(token), style=token.rich_style)


# ── messages ────────────────────────────────────────────────────────────────────────────────

#: Labels of the three error lines (DESIGN_SYSTEM §7.3).
ERROR_LABELS: tuple[str, str, str] = ("发生了什么", "为什么", "下一步")
#: Label in front of a warning's fix (DESIGN_SYSTEM §8.1, `landed doctor`).
FIX_LABEL = "修复："
_CENT = 0.01


def usd(amount: float) -> str:
    """Format an LLM amount (DESIGN_SYSTEM §7.6): ``$1.23``; below one cent ``<$0.01``."""
    if 0 < amount < _CENT:
        return "<$0.01"
    return f"${amount:,.2f}"


def _level_line(level: str, message: str) -> Text:
    token = LEVEL_TOKENS[level]
    return Text.assemble((glyph(token), token.rich_style), " ", (message, token.rich_style))


def _path_text(where: str) -> Text:
    text = Text(where, style="ld.path")
    path = Path(where).expanduser()
    if path.is_absolute() and path.exists():
        text.stylize(f"link {path.as_uri()}")
    return text


def print_success(message: str, *, where: str | None = None) -> None:
    """``✓ message`` (+ the result path on the next line, as a clickable link when possible)."""
    console = get_console()
    console.print(_level_line("success", message))
    if where:
        console.print(Padding(_path_text(where), (0, 0, 0, 2)))


def print_info(message: str) -> None:
    """``i message`` in the info style."""
    get_console().print(_level_line("info", message))


def print_warning(message: str, *, fix: str | None = None) -> None:
    """``! message`` (+ an indented ``修复：fix`` line)."""
    console = get_console()
    console.print(_level_line("warning", message))
    if fix:
        console.print(Padding(Text.assemble((FIX_LABEL, "ld.muted"), fix), (0, 0, 0, 4)))


def print_error(err: LandedError, *, verbose: bool = False) -> None:
    """Render ``err`` on stderr in the DESIGN_SYSTEM §7.3 layout.

    A ``✗ <title>`` result line, then the indented, aligned parts 发生了什么 / 为什么 / 下一步
    (empty parts are omitted). ``verbose`` adds the error code, details and the traceback.
    """
    console = get_console(stderr=True)
    console.print(_level_line("error", err.title))
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="ld.muted", no_wrap=True)
    grid.add_column(overflow="fold")
    for label, value in zip(ERROR_LABELS, (err.what, err.why, err.fix), strict=True):
        if value:
            grid.add_row(Text(label), Text(value))
    if grid.row_count:
        console.print(Padding(grid, (0, 0, 0, 2)))
    if verbose:
        console.print(Text(f"  code: {err.code}", style="ld.muted"))
        if err.details:
            console.print(Text(f"  details: {_dumps(err.details)}", style="ld.muted"))
        source: BaseException = err
        if err.__traceback__ is None and err.__cause__ is not None:
            source = err.__cause__  # wrapped unexpected error: show the original traceback
        if source.__traceback__ is not None:
            text = "".join(traceback.format_exception(source))
            console.print(Text(redact(text), style="ld.muted"))


def styled_value(value: str) -> Text:
    """A settings value, muted when it is ``(not set)``."""
    return Text(value, style="ld.muted" if value == "(not set)" else "")


def exists_mark(exists: bool) -> Text:
    """``✓`` when a path exists, ``✗`` when it does not."""
    token = LEVEL_TOKENS["success" if exists else "error"]
    return Text(glyph(token), style=token.rich_style)


def make_table(title: str | None = None) -> Table:
    """A table in the house style (DESIGN_SYSTEM §8.1)."""
    return Table(
        title=title,
        title_justify="left",
        title_style="ld.title",
        box=box.SIMPLE_HEAD,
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
    return json.dumps(data, ensure_ascii=False, default=_json_default)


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
        shown = value if isinstance(value, str) else _dumps(value)
        table.add_row(Text(str(key)), Text(shown))
    get_console().print(table)


def emit_error(err: LandedError, *, json_mode: bool, verbose: bool = False) -> None:
    """Output an error: ``{"ok": false, "error": {...}}`` on stdout, or the panel on stderr."""
    if json_mode:
        _write_json({"ok": False, "error": err.to_dict()})
    else:
        print_error(err, verbose=verbose)
