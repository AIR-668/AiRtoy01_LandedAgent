"""Shared checks for ``landed … --help``: readable placeholders, nothing cut (DESIGN_SYSTEM §8.1).

Every help test uses :func:`help_problems`, so one place says what a broken help page looks like:

* a line wider than the terminal, or a help text cut with "…";
* a Python-style placeholder (``<bool>``, ``<list[str]>``, ``<int range> [x>=1]``,
  ``<%Y-%m-%d>``, ``{ref}``…);
* a line that starts with closing punctuation (。，、）…);
* a line holding only one or two Chinese characters while the sentence goes on below (the rest
  of the run jumped to the next line instead of filling this one);
* a widow: a paragraph's last line holding only one or two Chinese characters (``知。``);
* a ``<placeholder>`` split across two lines (``<岗位文`` / ``件>``);
* a Latin word split across two lines (``Manua`` / ``l``) — this one needs the same page
  rendered wide as ``reference``, to know which words exist.
"""

from __future__ import annotations

import re

import typer
from rich.cells import cell_len
from typer.testing import CliRunner, Result

# Typer / Click placeholders that name a Python type or format instead of what to type.
PYTHON_METAVAR = re.compile(
    r"<(?:bool|str|int|float|date|datetime|path|uuid|choice|list\[[^>]*\]|[a-z]+ range)>"
    r"|<%[A-Za-z]"
    r"|\[(?:x|[\d.]+<=x)[<>]=?"
    r"|\{[a-z_]+\}"
    r"|(?<![\w=])(?:TEXT|INTEGER|FLOAT|BOOLEAN|FILENAME|DIRECTORY|CHANNEL)\b"
)
CLOSING_PUNCTUATION = frozenset("、。，．：；！？）」』】〕〉》”’…％")
WIDE_RENDER = 1000
_CHUNK = re.compile(r"\S+(?: \S+)*")  # cell texts: separated by two spaces or more
_SHORT_CHINESE = re.compile("[\u4e00-\u9fff]{1,2}")
_PUNCTUATION_CLASS = re.escape("".join(sorted(CLOSING_PUNCTUATION)))
_WIDOW = re.compile(f"[\u4e00-\u9fff]{{1,2}}[{_PUNCTUATION_CLASS}]*")
_OPEN_PLACEHOLDER = re.compile(r"<[^<>\s]*$")
_CLOSE_PLACEHOLDER = re.compile(r"^[^<>\s]*>")
_LATIN_TAIL = re.compile(r"[A-Za-z]+$")
_LATIN_HEAD = re.compile(r"^[A-Za-z]+")


def command_paths(app: typer.Typer) -> list[tuple[str, ...]]:
    """Every group and command of ``app`` as argv prefixes: ``()``, ``("vault",)``, …"""
    paths: list[tuple[str, ...]] = []

    def walk(command: object, path: tuple[str, ...]) -> None:
        paths.append(path)
        for name, sub in sorted(getattr(command, "commands", {}).items()):
            walk(sub, (*path, name))

    walk(typer.main.get_command(app), ())
    return paths


def render_help(app: typer.Typer, path: tuple[str, ...], width: int) -> Result:
    """``landed <path> --help`` in a terminal ``width`` columns wide, without colour."""
    return CliRunner().invoke(
        app,
        [*path, "--help"],
        env={"NO_COLOR": "1", "COLUMNS": str(width)},
        terminal_width=width,
    )


def _chunks(line: str) -> list[tuple[int, str]]:
    """The texts of a help line with the cell column each starts at (panel edges ignored)."""
    if any(corner in line for corner in "╭╰"):
        return []
    body = line.replace("│", " ")
    return [(cell_len(body[: m.start()]), m.group()) for m in _CHUNK.finditer(body)]


def help_problems(output: str, width: int, *, reference: str | None = None) -> list[str]:
    """What is wrong with a help page rendered ``width`` columns wide (``[]`` when nothing).

    ``reference`` is the same page rendered :data:`WIDE_RENDER` columns wide; without it the
    split-word check is skipped.
    """
    words = set(re.findall(r"[A-Za-z]+", reference)) if reference else set()
    lines = output.splitlines()
    problems: list[str] = []
    previous: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        if cell_len(line) > width:
            problems.append(f"wider than {width}: {line}")
        if "…" in line:
            problems.append(f"cut: {line}")
        if found := PYTHON_METAVAR.search(line):
            problems.append(f"placeholder {found.group()!r}: {line}")
        chunks = _chunks(line)
        problems.extend(
            f"punctuation starts a line: {line}"
            for _, text in chunks
            if text[0] in CLOSING_PUNCTUATION
        )
        if (
            chunks
            and previous
            and previous[-1][0] == chunks[0][0]
            and _WIDOW.fullmatch(chunks[0][1])
        ):
            problems.append(f"widow {chunks[0][1]!r}: {line}")  # it continues the line above
        previous = chunks
        following = _chunks(lines[i + 1]) if i + 1 < len(lines) else []
        if not chunks or not following or following[0][0] != chunks[-1][0]:
            continue  # the next line does not continue this line's last cell
        last, continued = chunks[-1][1], following[0][1]
        if _SHORT_CHINESE.fullmatch(last):
            problems.append(f"{last!r} alone on a line: {line}")
        if _OPEN_PLACEHOLDER.search(last) and _CLOSE_PLACEHOLDER.match(continued):
            problems.append(f"placeholder split: {line}")
        left, right = _LATIN_TAIL.search(last), _LATIN_HEAD.match(continued)
        if (
            left
            and right
            and (left.group() + right.group()) in words
            and not {left.group(), right.group()} <= words
        ):
            problems.append(f"word split {left.group()}|{right.group()}: {line}")
    return problems


def check_help(app: typer.Typer, path: tuple[str, ...], width: int) -> tuple[Result, list[str]]:
    """Render ``path``'s help at ``width`` and return it with :func:`help_problems`."""
    result = render_help(app, path, width)
    reference = render_help(app, path, WIDE_RENDER).output
    return result, help_problems(result.output, width, reference=reference)


def flat(output: str) -> str:
    """Help output without box lines and spaces, so a wrapped help text reads as one string."""
    return re.sub(r"[\s│╭╮╰╯─]", "", output)
