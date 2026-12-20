"""Readable ``--help`` and usage errors for every ``landed`` command (DESIGN_SYSTEM §8.1).

Typer 0.29 prints Python type names as placeholders: ``<bool>`` after every flag (the shared
``--help`` too), ``<list[str]>``, ``<int range> [x>=1]``, ``<%Y-%m-%d>``, and ``{ref}`` in the
usage line. :func:`polish` rewrites how a built command tree *presents* its parameters, once,
before anything is parsed or printed (the root :class:`~landed_agent.cli.LandedGroup` calls it),
so every command follows one placeholder style without repeating ``metavar=`` everywhere:

* a flag has no placeholder: ``--dry-run``;
* a few short fixed values are listed as typed, in their canonical spelling: ``A|B|C|Skip``;
  longer lists get a placeholder (``<值>``, or a named one such as ``<状态>``) and a ``可选：…``
  line under the help text;
* a format is written as the format: ``<YYYY-MM-DD>``, ``<HH:MM>``, ``<KEY=TEXT>``;
* a number is ``<N>``, or its range when it has an upper bound: ``<1–20>``;
* an identifier is its field name: ``<job_id>``;
* anything else is a Chinese noun: ``<文本>``, ``<文件>``, ``<目录>``, ``<路径>``.

An explicit ``metavar=`` always wins (``metavar=""`` keeps a flag bare). Parsing, validation and
``--json`` output are untouched: only the placeholder column, the range hint and the usage line
change. Help text wraps the way Chinese is set (:class:`ReadableHelpCommand`): a line may break
between two Chinese characters or between Chinese and a Latin word, never inside a Latin word,
before closing punctuation (。，、）…) or after opening punctuation, and nothing is cut with "…".

:func:`describe_usage_error` turns Click's English usage errors (a bad value, a missing argument,
an unknown option…) into the 发生了什么 / 为什么 / 下一步 parts of a
:class:`~landed_agent.errors.LandedError` (exit 2); ``details`` uses the keys in
:data:`DETAIL_KEYS` (INTERFACES.md, "Usage errors").
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Any

from pydantic import ValidationError
from rich.cells import cell_len
from rich.console import Console, JustifyMethod, OverflowMethod
from rich.containers import Lines
from rich.highlighter import Highlighter
from rich.text import DEFAULT_JUSTIFY, DEFAULT_OVERFLOW, Text
from typer._click import Command as ClickCommand
from typer._click import Context as ClickContext
from typer._click import HelpFormatter
from typer._click import Parameter as ClickParameter
from typer._click.exceptions import (
    BadOptionUsage,
    BadParameter,
    ClickException,
    MissingParameter,
    NoArgsIsHelpError,
    NoSuchOption,
    UsageError,
)
from typer.core import TyperArgument, TyperCommand, TyperGroup, TyperOption

from landed_agent.ui import escape_controls

__all__ = [
    "CHOICES_INLINE_MAX",
    "CHOICES_LEAD",
    "DATE",
    "DETAIL_KEYS",
    "DIR",
    "FILE",
    "HELP_OPTION_HELP",
    "JOB_ID",
    "JSON_MODE_KEY",
    "NUMBER",
    "PATH",
    "TEXT",
    "TIME",
    "URL",
    "ExtraArgumentsError",
    "ReadableHelpCommand",
    "UsageParts",
    "describe_usage_error",
    "escape_controls",
    "placeholder",
    "polish",
    "spaced",
]

# ── placeholders (DESIGN_SYSTEM §8.1 「命令帮助」) ──────────────────────────────────────────────

JOB_ID = "<job_id>"
DATE = "<YYYY-MM-DD>"
TIME = "<HH:MM>"
NUMBER = "<N>"
TEXT = "<文本>"
FILE = "<文件>"
DIR = "<目录>"
PATH = "<路径>"
URL = "<URL>"
#: A choice parameter whose values are too long to list inline (they go under the help text).
VALUE = "<值>"
#: Fixed values are listed inline (``A|B|C|Skip``) up to this many characters.
CHOICES_INLINE_MAX = 12

#: The shared ``--help`` / ``-h`` option, bilingual like every other option.
HELP_OPTION_HELP = "显示帮助。Show this help."
#: Starts the line that lists a choice parameter's values under its help text.
CHOICES_LEAD = "可选："
#: ``ctx.meta`` key the root group sets when ``--json`` was given (shared by every sub-context).
JSON_MODE_KEY = "landed.json_mode"

# Text options whose name already fixes the format (``llm usage --day`` is a plain ``str``).
_BY_NAME = {"--date": DATE, "--day": DATE, "--time": TIME, "--url": URL, "--job": JOB_ID}
_PATH_KINDS = {"file": FILE, "dir": DIR}
_STRFTIME = {"%Y": "YYYY", "%m": "MM", "%d": "DD", "%H": "HH", "%M": "MM", "%S": "SS"}
_USAGE_EXIT_CODE = 2
_EN_AFTER_STOP = re.compile(r"([。！？])(?=[A-Za-z])")


def _strftime_label(fmt: str) -> str:
    for token, label in _STRFTIME.items():
        fmt = fmt.replace(token, label)
    return fmt


def _element(annotation: Any) -> Any:
    """``list[X]`` → ``X`` (a repeatable option shows the placeholder of one value)."""
    args = getattr(annotation, "__args__", None)
    return args[0] if getattr(annotation, "__origin__", None) is list and args else annotation


def _choice_text(choice: Any) -> str:
    """How a choice is typed: an enum's value, anything else as text (Typer's own rule)."""
    return str(choice.value) if isinstance(choice, Enum) else str(choice)


def choices_of(param: ClickParameter) -> list[str]:
    """The canonical spelling of a choice parameter's values (``[]`` for any other type)."""
    desc = getattr(param, "type_descriptor", None)
    if desc is None or not desc.is_choice:
        return []
    return [_choice_text(choice) for choice in desc.choices or ()]


def _number_range(param: ClickParameter) -> tuple[float | None, float | None]:
    desc = getattr(param, "type_descriptor", None)
    if desc is None or not desc.is_ranged:
        return None, None
    return desc.parameter_info.min, desc.parameter_info.max


def placeholder(param: ClickParameter) -> str:  # noqa: PLR0911 - one branch per kind of value
    """The readable placeholder of ``param`` (``""`` for a flag); an explicit metavar wins."""
    if param.metavar is not None:
        return param.metavar
    if isinstance(param, TyperOption) and (param.is_flag or param.count):
        return ""
    desc = getattr(param, "type_descriptor", None)
    if desc is None:
        return TEXT
    choices = choices_of(param)
    if choices:
        listed = "|".join(choices)
        return listed if len(listed) <= CHOICES_INLINE_MAX else VALUE
    annotation = _element(desc.annotation)
    formats = desc.parameter_info.formats
    if annotation is datetime or annotation is date:
        return "|".join(f"<{_strftime_label(f)}>" for f in formats) if formats else DATE
    if desc.is_ranged:
        low, high = _number_range(param)
        return NUMBER if high is None else f"<{low if low is not None else 0}–{high}>"
    if annotation in {int, float}:
        return NUMBER
    if desc.is_path or desc.is_file:
        return _PATH_KINDS.get(desc.path_type, PATH) if desc.is_path else FILE
    named = next((_BY_NAME[opt] for opt in param.opts if opt in _BY_NAME), None)
    return named or TEXT


# ── the presentation-only parameter and command classes ────────────────────────────────────


class _ReadableOption(TyperOption):
    """A Typer option whose placeholder already carries the range (no ``[x>=1]`` after it)."""

    def _get_number_range_help_str(self) -> str | None:
        return None


class _ReadableArgument(TyperArgument):
    """A Typer argument shown by its placeholder alone: ``<job_id>`` in the usage line."""

    def display_type_rich(self, ctx: ClickContext) -> str | None:
        """Nothing in the type column: the name column already shows the placeholder."""
        return None

    def get_usage_pieces(self, ctx: ClickContext) -> list[str]:
        """``<job_id>`` when required, ``[<job_id>]`` when optional, ``…...`` when repeatable."""
        name = self.display_name_raw
        repeat = self.nargs != 1 and not name.endswith("...")
        if not self.required:
            name = f"[{name}]"
        return [name + ("..." if repeat else "")]

    def _get_number_range_help_str(self) -> str | None:
        return None


def spaced(text: str | None) -> str | None:
    """``中文。English`` → ``中文。 English`` (DESIGN_SYSTEM §7.2).

    Rich breaks lines at spaces first, so with the space the English phrase moves to the next
    line whole instead of being folded in the middle of a word.
    """
    return _EN_AFTER_STOP.sub(r"\1 ", text) if text else text


def _with_choices(param: ClickParameter, help_text: str | None) -> str | None:
    """A choice parameter with a named placeholder (``<状态>``) lists its values in the help."""
    choices = choices_of(param)
    if not choices or "|" in (param.metavar or "") or CHOICES_LEAD in (help_text or ""):
        return help_text
    desc = getattr(param, "type_descriptor", None)
    case = "" if getattr(desc, "case_sensitive", True) else "（不分大小写）"
    values = f"{CHOICES_LEAD}{' / '.join(choices)}{case}"
    return f"{help_text}\n\n{values}" if help_text else values


def _polish_param(param: ClickParameter) -> None:
    """Give ``param`` its readable placeholder, help text and presentation class (idempotent)."""
    if type(param) is TyperOption:
        param.__class__ = _ReadableOption
    elif type(param) is TyperArgument:
        param.__class__ = _ReadableArgument
        if param.nargs != 1 and param.metavar is None:
            param.metavar = placeholder(param) + "..."
    param.metavar = placeholder(param)
    if isinstance(param, (TyperOption, TyperArgument)):
        param.help = _with_choices(param, spaced(param.help))


# ── help text that wraps like Chinese ─────────────────────────────────────────────────────

#: Never at the start of a line: closing punctuation stays with the character before it.
_NO_LINE_START = frozenset("、。，．：；！？）」』】〕〉》”’…％,.:;!?)]}")
#: Never at the end of a line: opening punctuation stays with the character after it.
_NO_LINE_END = frozenset("（「『【〔〈《“‘([{")


def _is_wide(char: str) -> bool:
    return unicodedata.east_asian_width(char) in {"W", "F"}


#: A placeholder (``<草稿.json>``, ``<YYYY-MM-DD>``) is one unit even when it holds Chinese.
_PLACEHOLDER = re.compile(r"<[^<>\s]+>")
#: A paragraph's last line holds at least this many Chinese characters (no "知。" widow).
_WIDOW_MIN = 3


def _units(text: str) -> list[tuple[int, int, int]]:
    """``text`` split into unbreakable units: ``(start, end of the visible part, end)``.

    A Latin word (with the punctuation glued to it) is one unit, every Chinese character is one
    unit, a ``<placeholder>`` is one unit, closing punctuation joins the unit before it and
    opening punctuation the unit after it; the spaces after a unit belong to it.
    """
    inside = {i for m in _PLACEHOLDER.finditer(text) for i in range(m.start() + 1, m.end())}
    units: list[list[int]] = []
    for i, char in enumerate(text):
        last = units[-1] if units else None
        if char.isspace():
            if last is None:
                units.append([0, 0, i + 1])
            else:
                last[2] = i + 1
            continue
        glued = (
            last is not None
            and last[0] < last[1] == last[2]  # a visible unit right before, no space between
            and (
                i in inside
                or char in _NO_LINE_START
                or text[i - 1] in _NO_LINE_END
                or not (_is_wide(char) or _is_wide(text[i - 1]))  # inside a Latin word
            )
        )
        if glued and last is not None:
            last[1] = last[2] = i + 1
        else:
            units.append([i, i + 1, i + 1])
    return [(start, visible, end) for start, visible, end in units]


def _break_offsets(text: str, width: int) -> list[int]:
    """Where the lines of ``text`` start when it is wrapped greedily to ``width`` cells.

    A line of only one or two Chinese characters takes one or two more from the line above
    (see :func:`_without_widows`).
    """
    units = _units(text)
    offsets: list[int] = []
    column = 0
    for start, visible, end in units:
        size = cell_len(text[start:visible])
        if column and column + size > width:
            offsets.append(start)
            column = 0
        if size > width:  # wider than a whole line (a long path): fold it between characters
            for i in range(start, visible):
                char_width = cell_len(text[i])
                if column and column + char_width > width:
                    offsets.append(i)
                    column = 0
                column += char_width
        else:
            column += size
        column += cell_len(text[visible:end])
    return _without_widows(text, units, offsets, width)


def _is_widow(text: str, line: list[tuple[int, int, int]]) -> bool:
    """A line of only one or two Chinese characters (with their punctuation)."""
    return len(line) < _WIDOW_MIN and all(_is_wide(text[start]) for start, _, _ in line)


def _without_widows(
    text: str, units: list[tuple[int, int, int]], offsets: list[int], width: int
) -> list[int]:
    """``offsets`` with a break moved back wherever a line is a Chinese widow.

    A widow (``知。`` at the end of a paragraph, ``重复。`` before an English word that did not
    fit) pulls Chinese characters down from the line above until it holds :data:`_WIDOW_MIN`,
    as many as it can: a Latin word or a space stops the pull, and so does leaving the line
    above empty or a widow itself. Only the start of the short line moves, so the lines after
    it stay as they are.
    """
    index = {start: i for i, (start, _, _) in enumerate(units)}
    moved = list(offsets)
    for line in range(len(moved)):
        above_start = moved[line - 1] if line else 0
        after = moved[line + 1] if line + 1 < len(moved) else len(text)
        if not {above_start, moved[line]} <= index.keys() or (
            after != len(text) and after not in index
        ):
            continue  # a line starts inside a folded long word
        above, first = index[above_start], index[moved[line]]
        stop = index.get(after, len(units))
        if not _is_widow(text, units[first:stop]):
            continue
        pulled = first
        while stop - pulled < _WIDOW_MIN and pulled - 1 > above:
            start, visible, end = units[pulled - 1]
            if not _is_wide(text[start]) or visible != end:  # only Chinese, written without a space
                break
            if _is_widow(text, units[above : pulled - 1]):
                break
            pulled -= 1
        if pulled < first and cell_len(text[units[pulled][0] : units[stop - 1][1]]) <= width:
            moved[line] = units[pulled][0]
    return moved


class _WrappingText(Text):
    """A :class:`~rich.text.Text` that wraps like Chinese (see :func:`_units`), never with "…".

    Rich breaks lines only at spaces: a Chinese run after a Latin word jumped whole onto the next
    line, and one wider than the cell was cut with "…" (or folded inside a Latin word).
    """

    __slots__ = ()

    def wrap(
        self,
        console: Console,
        width: int,
        *,
        justify: JustifyMethod | None = None,
        overflow: OverflowMethod | None = None,
        tab_size: int = 8,
        no_wrap: bool | None = None,
    ) -> Lines:
        """Rich's :meth:`~rich.text.Text.wrap`, with the line breaks of :func:`_break_offsets`."""
        if (no_wrap if no_wrap is not None else self.no_wrap) or overflow == "ignore":
            return super().wrap(
                console, width, justify=justify, overflow=overflow, tab_size=tab_size, no_wrap=True
            )
        wrap_justify = justify or self.justify or DEFAULT_JUSTIFY
        wrap_overflow = overflow or self.overflow or DEFAULT_OVERFLOW
        lines = Lines()
        for line in self.split(allow_blank=True):
            if "\t" in line:
                line.expand_tabs(tab_size)
            new_lines = line.divide(_break_offsets(line.plain, width))
            for new_line in new_lines:
                new_line.rstrip()
            if wrap_justify:
                new_lines.justify(console, width, justify=wrap_justify, overflow=wrap_overflow)
            for new_line in new_lines:
                new_line.truncate(width, overflow=wrap_overflow)
            lines.extend(new_lines)
        return lines


class _WrappingHighlighter(Highlighter):
    """Typer's option highlighter, returning :class:`_WrappingText` for every help text."""

    def __init__(self, inner: Highlighter) -> None:
        self.inner = inner

    def highlight(self, text: Text) -> None:
        self.inner.highlight(text)

    def __call__(self, text: str | Text) -> Text:
        highlighted = super().__call__(text)
        return _WrappingText(
            highlighted.plain,
            style=highlighted.style,
            justify=highlighted.justify,
            overflow="fold",
            no_wrap=highlighted.no_wrap,
            end=highlighted.end,
            tab_size=highlighted.tab_size,
            spans=list(highlighted.spans),
        )


@contextmanager
def _wrapping_help() -> Iterator[None]:
    """Render Typer's help through :class:`_WrappingHighlighter` (its own one restored after).

    ``typer.rich_utils.highlighter`` is the one hook every help text passes through; if a Typer
    upgrade drops it, help falls back to Typer's own wrapping (``tests/test_cli_help.py`` fails).
    """
    from typer import rich_utils  # noqa: PLC0415 - loaded lazily, as Typer does: only help needs it

    original = getattr(rich_utils, "highlighter", None)
    if not isinstance(original, Highlighter):  # pragma: no cover - see the docstring
        yield
        return
    rich_utils.highlighter = _WrappingHighlighter(original)  # type: ignore[assignment]
    try:
        yield
    finally:
        rich_utils.highlighter = original  # type: ignore[assignment]


class ExtraArgumentsError(UsageError):
    """Arguments a command has no place for (Click's "Got unexpected extra argument(s)")."""

    def __init__(self, extra: list[str], given: list[str], ctx: ClickContext) -> None:
        super().__init__(f"Got unexpected extra argument(s) ({' '.join(extra)})", ctx=ctx)
        self.extra = list(extra)
        self.given = list(given)


class ReadableHelpCommand(ClickCommand):
    """Mixin: a bare bilingual ``--help``, help wrapped like Chinese, explained parse errors."""

    def get_help_option(self, ctx: ClickContext) -> TyperOption | None:
        """Click's help option with no ``<bool>`` placeholder and a bilingual help text."""
        option = super().get_help_option(ctx)
        if option is not None and type(option) is TyperOption:
            option.help = HELP_OPTION_HELP
            _polish_param(option)
        return option

    def format_help(self, ctx: ClickContext, formatter: HelpFormatter) -> None:
        """Typer's rich help, wrapped like Chinese (never cut with "…")."""
        with _wrapping_help():
            super().format_help(ctx, formatter)

    def parse_args(self, ctx: ClickContext, args: list[str]) -> list[str]:
        """Click's parsing, with usage errors that know their command and their extra arguments.

        * a parse error (a value missing after ``--status``, ``--force=yes``, an unknown option)
          gets this command's context, so the fix names ``landed vault list --help``;
        * extra arguments raise :class:`ExtraArgumentsError`, which lists them;
        * with ``--json`` a group run without a sub-command raises a plain "Missing command."
          (Typer's NoArgsIsHelpError prints the whole help page to stdout while it is built).
        """
        given = list(args)  # Click's parser consumes the list it is given
        if (
            not args
            and isinstance(self, TyperGroup)
            and self.no_args_is_help
            and ctx.meta.get(JSON_MODE_KEY)
            and not ctx.resilient_parsing
        ):
            raise UsageError("Missing command.", ctx=ctx)
        strict = not ctx.allow_extra_args
        ctx.allow_extra_args = True
        try:
            rest = super().parse_args(ctx, args)
        except UsageError as exc:
            if exc.ctx is None:
                exc.ctx, exc.cmd = ctx, self
            raise
        finally:
            ctx.allow_extra_args = not strict
        if strict and rest and not ctx.resilient_parsing:
            raise ExtraArgumentsError(rest, given, ctx)
        return rest


class _ReadableCommand(ReadableHelpCommand, TyperCommand):
    """A :class:`~typer.core.TyperCommand` with the readable help option."""


class _ReadableGroup(ReadableHelpCommand, TyperGroup):
    """A :class:`~typer.core.TyperGroup` with the readable help option."""


def polish(command: ClickCommand) -> None:
    """Apply the placeholder style to ``command`` and every sub-command (presentation only)."""
    if type(command) is TyperCommand:
        command.__class__ = _ReadableCommand
    elif type(command) is TyperGroup:
        command.__class__ = _ReadableGroup
    command.help = spaced(command.help)
    for param in command.params:
        _polish_param(param)
    for sub in getattr(command, "commands", {}).values():
        polish(sub)


# ── usage errors in the 发生了什么 / 为什么 / 下一步 style ───────────────────────────────────────

#: The keys a usage error's ``details`` may carry; each one is present only when it is known.
DETAIL_KEYS = (
    "param",  # the parameter's name in the code: "status", "max_results"
    "option",  # the option as written on the command line: "--status" (none for an argument)
    "placeholder",  # what the help shows for its value: "<状态>", "<YYYY-MM-DD>"
    "value",  # the refused value, as typed
    "allowed",  # list: the values it accepts
    "extra",  # list: arguments the command has no place for
    "command",  # an unknown sub-command, as typed
    "suggestions",  # list: close matches for an unknown option or sub-command
)


@dataclass(frozen=True)
class UsageParts:
    """What / why / fix (+ machine-readable details) of one usage error."""

    what: str
    why: str
    fix: str
    details: dict[str, Any] = field(default_factory=dict)


_NO_SUCH_COMMAND = re.compile(r"No such command '(?P<name>.+?)'\.")
_EXTRA_ARGS = re.compile(r"Got unexpected extra argument(?:s|\(s\))? \((?P<args>.*)\)")
_PATH_PROBLEMS = (
    (re.compile(r" does not exist\.$"), "找不到这个文件或目录。"),
    (re.compile(r" is a directory\.$"), "这里要一个文件，它是一个目录。"),
    (re.compile(r" is a file\.$"), "这里要一个目录，它是一个文件。"),
    (re.compile(r" is not readable\.$"), "没有读取它的权限。"),
    (re.compile(r" is not writable\.$"), "没有写入它的权限。"),
)
_CJK = re.compile("[\u3400-\u9fff]")
#: The root group's own options: written after a sub-command they are "unknown options".
_GLOBAL_OPTIONS = frozenset({"--json", "--verbose", "-v"})


def _hint(param: ClickParameter) -> str:
    """``--status`` for an option (its long name), ``<job_id>`` for an argument."""
    if isinstance(param, TyperArgument):
        return param.display_name_raw.removesuffix("...")
    longs = [opt for opt in param.opts if opt.startswith("--")]
    return (longs or list(param.opts) or [param.name or "?"])[0]


def _find_option(ctx: ClickContext | None, name: str | None) -> ClickParameter | None:
    """The parameter of ``ctx``'s command that is spelled ``name`` (``--status``, ``-s``)."""
    if ctx is None or not name:
        return None
    return next(
        (p for p in ctx.command.get_params(ctx) if name in p.opts or name in p.secondary_opts),
        None,
    )


def _details(
    param: ClickParameter | None, *, option: str | None = None, **known: Any
) -> dict[str, Any]:
    """A usage error's machine-readable ``details`` (the keys of :data:`DETAIL_KEYS`)."""
    details: dict[str, Any] = {}
    if param is not None:
        if param.name:
            details["param"] = param.name
        if not isinstance(param, TyperArgument):
            details["option"] = option or _hint(param)
        if shown := placeholder(param):
            details["placeholder"] = shown
        if allowed := choices_of(param):
            details["allowed"] = allowed
    elif option:
        details["option"] = option
    details.update({key: value for key, value in known.items() if value is not None})
    return details


def _case_note(param: ClickParameter | None) -> str:
    desc = getattr(param, "type_descriptor", None)
    return (
        "（不分大小写）" if desc is not None and not getattr(desc, "case_sensitive", True) else ""
    )


def _bad_value(exc: BadParameter) -> str | None:
    """The value the user typed, when the error carries it (pydantic keeps the input)."""
    cause = exc.__cause__
    if isinstance(cause, ValidationError):
        errors = cause.errors(include_url=False)
        if errors:
            value = errors[0].get("input")
            if isinstance(value, (list, tuple)) and len(value) == 1:
                value = value[0]
            if isinstance(value, (str, int, float)):
                return str(value)
    return None


def _usage_line(ctx: ClickContext | None, command_path: str) -> str:
    if ctx is None:
        return command_path
    pieces = [piece for piece in ctx.command.collect_usage_pieces(ctx) if piece]
    return " ".join([command_path, *pieces])


def _help_fix(command_path: str) -> str:
    return f"运行 `{command_path} --help` 查看用法。"


def _range_why(param: ClickParameter, *, number: str) -> str:
    low, high = _number_range(param)
    if low is not None and high is not None:
        return f"这里要填 {low:g}–{high:g} 之间的{number}。"
    if low is not None:
        return f"这里要填不小于 {low:g} 的{number}。"
    if high is not None:
        return f"这里要填不大于 {high:g} 的{number}。"
    return f"这里要填一个{number}。"


def _example_number(param: ClickParameter) -> str:
    """The option's default when it is a number, else its lower bound (or 1)."""
    default = param.default
    if isinstance(default, (int, float)) and not isinstance(default, bool):
        return f"{default:g}"
    low, _high = _number_range(param)
    return f"{low if low is not None else 1:g}"


def _hint_names(param_hint: Any) -> list[str]:
    """``param_hint="--submitted / --not-submitted"`` (or a list) → the option names."""
    if not param_hint:
        return []
    hints = [param_hint] if isinstance(param_hint, str) else [str(h) for h in param_hint]
    return [name.strip() for hint in hints for name in hint.split("/") if name.strip()]


def _bad_parameter(exc: BadParameter, command_path: str) -> UsageParts:  # noqa: PLR0911
    param: ClickParameter | None = exc.param
    message = exc.message.removeprefix("Value error, ")
    names = _hint_names(exc.param_hint)
    if param is None and len(names) == 1:  # raised in a command body with param_hint="--day"
        param = _find_option(exc.ctx, names[0])
    if param is None:
        if names:
            shown_names = " / ".join(f"`{name}`" for name in names)
            details = _details(None, option=names[0]) if len(names) == 1 else {}
            return UsageParts(
                f"{shown_names} 用得不对。", message, _help_fix(command_path), details
            )
        return UsageParts("命令参数有误，命令没有执行。", message, _help_fix(command_path), {})
    hint = _hint(param)
    value = _bad_value(exc)
    shown = f"：`{value}`" if value is not None else ""
    details = _details(param, value=value)
    choices = choices_of(param)
    desc = getattr(param, "type_descriptor", None)
    annotation = _element(desc.annotation) if desc is not None else None
    if choices:
        example = f"`{hint} {choices[0]}`" if isinstance(param, TyperOption) else f"`{choices[0]}`"
        return UsageParts(
            f"`{hint}` 的值不对{shown}。",
            f"可选值：{' / '.join(choices)}{_case_note(param)}。",
            f"换成其中一个，例如 {example}；{_help_fix(command_path)}",
            details,
        )
    if annotation is datetime or annotation is date:
        return UsageParts(
            f"`{hint}` 的日期格式不对{shown}。",
            "日期要写成 YYYY-MM-DD，并且是真实存在的日期。",
            f"例如 `{hint} {date.today().isoformat()}`；{_help_fix(command_path)}",
            details,
        )
    if annotation in {int, float}:
        number = "整数" if annotation is int else "数字"
        return UsageParts(
            f"`{hint}` 的值不对{shown}。",
            _range_why(param, number=number),
            f"例如 `{hint} {_example_number(param)}`；{_help_fix(command_path)}",
            details,
        )
    for pattern, why in _PATH_PROBLEMS:
        if pattern.search(exc.message):
            return UsageParts(
                f"`{hint}` 的路径不能用{shown}。",
                why,
                f"检查路径是否写对（相对路径从当前目录算起）；{_help_fix(command_path)}",
                details,
            )
    if getattr(param, "is_flag", False):  # `--apply-fixture` without `--fixture`
        return UsageParts(f"`{hint}` 用得不对。", message, _help_fix(command_path), details)
    if _CJK.search(message):  # our own callbacks already explain in Chinese
        return UsageParts(f"`{hint}` 的值不对。", message, _help_fix(command_path), details)
    return UsageParts(f"`{hint}` 的值不对{shown}。", message, _help_fix(command_path), details)


def _missing(exc: MissingParameter, command_path: str) -> UsageParts:
    param = exc.param
    usage = _usage_line(exc.ctx, command_path)
    if param is None:
        return UsageParts(
            "缺少参数，命令没有执行。", exc.format_message(), _help_fix(command_path), {}
        )
    hint = _hint(param)
    details = _details(param)
    if isinstance(param, TyperArgument):
        return UsageParts(
            f"缺少参数 `{hint}`。",
            f"`{command_path}` 必须写上它才能运行。",
            f"按用法补上再运行：`{usage}`；{_help_fix(command_path)}",
            details,
        )
    example = f"{hint} {placeholder(param)}".rstrip()
    return UsageParts(
        f"缺少必填选项 `{hint}`。",
        f"`{command_path}` 必须写上它才能运行。",
        f"补上 `{example}` 再运行；{_help_fix(command_path)}",
        details,
    )


def _bad_option_usage(exc: BadOptionUsage, command_path: str) -> UsageParts:
    """``--status`` with no value after it, or ``--force=yes`` (a flag given a value)."""
    option = exc.option_name
    param = _find_option(exc.ctx, option)
    details = _details(param, option=option)
    if "does not take a value" in exc.message:
        return UsageParts(
            f"`{option}` 是开关，后面不能跟值。",
            f"写上 `{option}` 就是打开，不写就是关闭。",
            f"去掉 `=` 和后面的值，只写 `{option}`；{_help_fix(command_path)}",
            details,
        )
    allowed: list[str] = details.get("allowed", [])
    if allowed:
        why = f"可选值：{' / '.join(allowed)}{_case_note(param)}。"
        fix = f"例如 `{option} {allowed[0]}`；{_help_fix(command_path)}"
    else:
        shown = details.get("placeholder") or VALUE
        why = f"`{option}` 后面要跟一个值：{shown}。"
        fix = f"补上值再运行：`{option} {shown}`；{_help_fix(command_path)}"
    return UsageParts(f"`{option}` 后面缺少值。", why, fix, details)


def _no_such_option(exc: NoSuchOption, command_path: str) -> UsageParts:
    option = exc.option_name
    if option in _GLOBAL_OPTIONS:  # `landed vault list --json`
        root, _, rest = command_path.partition(" ")
        moved = " ".join(filter(None, (root, option, rest)))
        return UsageParts(
            f"`{option}` 要写在子命令前面。",
            f"`{option}` 是全局选项，只能紧跟在 `{root}` 后面。",
            f"改成 `{moved}` 再运行；全局选项见 `{root} --help`。",
            {"option": option},
        )
    suggestions = sorted(exc.possibilities or ())
    why = (
        f"你是不是想写 {' / '.join(f'`{p}`' for p in suggestions)}？"
        if suggestions
        else f"`{command_path}` 没有这个选项。"
    )
    details: dict[str, Any] = {"option": option}
    if suggestions:
        details["suggestions"] = suggestions
    return UsageParts(
        f"没有 `{option}` 这个选项。",
        why,
        f"运行 `{command_path} --help` 查看可用的选项。",
        details,
    )


def _no_such_command(name: str, ctx: ClickContext | None, command_path: str) -> UsageParts:
    commands = list(getattr(ctx.command, "commands", {})) if ctx is not None else []
    close = difflib.get_close_matches(name, commands)
    why = (
        f"你是不是想写 {' / '.join(f'`{command_path} {c}`' for c in close)}？"
        if close
        else f"`{command_path}` 下面没有叫这个名字的命令。"
    )
    details: dict[str, Any] = {"command": name}
    if close:
        details["suggestions"] = close
    return UsageParts(
        f"没有 `{name}` 这个命令。", why, f"运行 `{command_path} --help` 查看全部命令。", details
    )


def _quote_example(ctx: ClickContext | None, given: list[str], extra: list[str]) -> str | None:
    """```--company "Tailspin Payments"``` when the extra words continue an option's value."""
    for i, word in enumerate(given):
        if word != extra[0] or i == 0:
            continue
        before = given[i - 1]
        if before.startswith("--") and "=" in before:  # --company=Tailspin Payments
            option, _, first = before.partition("=")
        elif i >= 2 and not before.startswith("-"):  # --company Tailspin Payments
            option, first = given[i - 2], before
        else:
            continue
        param = _find_option(ctx, option)
        if param is None or getattr(param, "is_flag", False) or isinstance(param, TyperArgument):
            continue
        words = [first]
        for more in given[i:]:
            if more.startswith("-") or more not in extra:
                break
            words.append(more)
        return f'`{option} "{" ".join(words)}"`'
    return None


def _extra_arguments(
    ctx: ClickContext | None, command_path: str, extra: list[str], given: list[str]
) -> UsageParts:
    example = _quote_example(ctx, given, extra)
    them = "它" if len(extra) == 1 else "它们"
    why = (
        f"`{command_path}` 用不到{them}。{them}像是前一个选项的值：值里有空格时要加引号，"
        f"例如 {example}。"
        if example
        else f"`{command_path}` 只接受用法里写出的参数。"
    )
    return UsageParts(
        f"多了参数：{' '.join(f'`{word}`' for word in extra)}。",
        why,
        f"按用法重新输入：`{_usage_line(ctx, command_path)}`；{_help_fix(command_path)}",
        {"extra": list(extra)},
    )


def describe_usage_error(exc: ClickException, command_path: str) -> UsageParts:
    """What / why / fix for a Click usage error (bad value, missing argument, unknown option…).

    What / why / fix go through :func:`escape_controls` (they quote what the user typed);
    ``details`` keeps the values as typed: JSON escapes them.
    """
    parts = _describe(exc, command_path)
    return UsageParts(
        escape_controls(parts.what),
        escape_controls(parts.why),
        escape_controls(parts.fix),
        parts.details,
    )


def _describe(exc: ClickException, command_path: str) -> UsageParts:  # noqa: PLR0911
    if isinstance(exc, MissingParameter):
        return _missing(exc, command_path)
    if isinstance(exc, BadParameter):
        return _bad_parameter(exc, command_path)
    if isinstance(exc, NoSuchOption):
        return _no_such_option(exc, command_path)
    if isinstance(exc, BadOptionUsage):
        return _bad_option_usage(exc, command_path)
    if isinstance(exc, ExtraArgumentsError):
        return _extra_arguments(exc.ctx, command_path, exc.extra, exc.given)
    ctx = getattr(exc, "ctx", None)
    message = exc.format_message()
    if isinstance(exc, NoArgsIsHelpError) or message == "Missing command.":
        return UsageParts(
            "缺少子命令。",
            f"`{command_path}` 要和一个子命令一起用。",
            f"运行 `{command_path} --help` 查看全部命令。",
        )
    if isinstance(exc, UsageError) and (found := _NO_SUCH_COMMAND.match(message)):
        return _no_such_command(found["name"], ctx, command_path)
    if isinstance(exc, UsageError) and (found := _EXTRA_ARGS.match(message)):
        return _extra_arguments(ctx, command_path, found["args"].split(), [])
    is_usage = getattr(exc, "exit_code", 1) == _USAGE_EXIT_CODE
    return UsageParts(
        "命令参数有误，命令没有执行。" if is_usage else "命令行出错，命令没有执行。",
        message,
        _help_fix(command_path),
        {},
    )
