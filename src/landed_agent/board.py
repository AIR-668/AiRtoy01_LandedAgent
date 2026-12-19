"""📋 投递进度看板: the Obsidian Kanban board, regenerated from the job notes (a derived view).

The job notes' frontmatter is the single source of truth; this module only ever *writes the board*
(``00_Dashboard/📋 投递进度看板.md``) and never touches a job note. The file uses the Kanban
plugin's own Markdown format (obsidian-kanban 2.0.51, ``src/parsers/formats/list.ts`` and
``src/parsers/common.ts``; see ``docs/research/LIBRARY_APIS.md`` §18.2):

* the frontmatter ``kanban-plugin: board`` (the plugin refuses a file without it),
* a leading ``## ℹ️ 只读看板`` lane (no status) whose one card says that dragging a card does
  not change the job's status and names the command that does — the plugin drops any text
  outside a lane when it re-saves the file, so this notice has to be a lane,
* one ``## <emoji> <Status> · <中文>`` heading per status, in state-machine order, followed by
  the lane's cards as ``- [ ] …`` list items (``<br>`` is a line break inside a card),
* the ``%% kanban:settings`` JSON footer (one ``list-collapse`` flag per lane: Rejected /
  Ghosted collapsed; the date format pinned to ``YYYY-MM-DD`` so ``@{2026-12-24}`` is read as
  a date on every machine).

A card has three lines (DESIGN_SYSTEM §8.2): ``- [ ] [[<note stem>|<Company>]]<br><Role≤32>
<br>匹配 92 · A @{2026-12-24}``; no emoji, tags or salary; the date (shown by the plugin in the
card footer) only while the job is not Rejected / Ghosted — an Offer keeps its reply deadline.
Every refresh rewrites the whole file from the notes, so a card dragged to another lane is put
back. When the old file holds lines the generator would not write (a card or lane typed by hand,
a ticked card; the Kanban settings block, which changes when a lane is collapsed, does not count),
it is copied to ``vault/.landed/board/backup/<stem>.<YYYYMMDD-HHMMSS>.md`` first
(``BoardResult.backup_path``, stamped in ``LANDED_TIMEZONE``). A board that cannot be read (no
permission, not UTF-8) or that is a symbolic link is never read through, backed up or replaced:
:func:`refresh_board` raises :class:`~landed_agent.errors.VaultError` and leaves it as it is.
One-line headings: ``🛬 已获 Offer`` (the English is not repeated when the Chinese holds it).
Company and role are untrusted (scraped postings): :func:`safe_label` turns every character that
could close the link, start a tag, a block reference, a Kanban date, a Dataview / Templater
expression or a Tasks field into a harmless look-alike before ``vault_io.neutralize_markdown``.
Templates (``_*.md``) are skipped by ``vault_io.scan_jobs``; tier Skip jobs are left off the board.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import re
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from landed_agent import ui, vault_io
from landed_agent.config import VaultPaths, get_settings
from landed_agent.errors import LandedError, VaultError
from landed_agent.schemas import JobNote, JobRecord, JobStatus, Tier, single_line

__all__ = [
    "BACKUP_DIR",
    "BOARD_FILE",
    "COLLAPSED_LANES",
    "HIDDEN_FOLDER_HINT",
    "INFO_LANE",
    "LANES",
    "ROLE_MAX",
    "BoardRefresh",
    "BoardResult",
    "board_path",
    "build_board",
    "card_line",
    "display_path",
    "foreign_lines",
    "lane_title",
    "note_link",
    "plain_label",
    "refresh_board",
    "render_board",
    "safe_label",
    "try_refresh_board",
    "vault_rel",
]

logger = logging.getLogger(__name__)

BOARD_FILE = "📋 投递进度看板.md"
"""File name of the board inside ``00_Dashboard/``."""
LANES: tuple[JobStatus, ...] = tuple(JobStatus)
"""Lanes in state-machine order (INTERFACES §2.2)."""
COLLAPSED_LANES = frozenset({JobStatus.REJECTED, JobStatus.GHOSTED})
"""Lanes the board opens collapsed (DESIGN_SYSTEM §8.2)."""
ROLE_MAX = 32
"""A card shows at most this many characters of the role (``…`` included)."""
INFO_LANE = "ℹ️ 只读看板"
"""Title of the leading explanation lane (it maps to no status)."""
BACKUP_DIR = Path("board") / "backup"
"""Where (under ``vault/.landed/``) a board with hand-written lines is copied before a refresh."""
HIDDEN_FOLDER_HINT = "备份在隐藏的 .landed 文件夹里：访达里按 ⌘⇧. 显示"
"""How to see a backup (``.landed`` is hidden in Finder and in Obsidian)."""

_ENDED = frozenset({JobStatus.REJECTED, JobStatus.GHOSTED})
_FRONTMATTER = "---\n\nkanban-plugin: board\n\n---\n\n"
_INFO_CARD = (
    "- [ ] 拖动卡片不会修改岗位状态<br>改状态：`landed vault set-status <job_id> <状态>`"
    "<br>卡片和列在刷新时按岗位笔记重写，自己的内容请写进晨报的「我的笔记」"
)
# The shape of every job card this module writes (whatever the job): a line of the old board
# that is neither one of the new board's lines nor this shape was written by someone else.
# Trade-off: the role line accepts any text, so a card that is only stale (the job was renamed,
# moved on or deleted) is not mistaken for a hand-written one; the price is that text typed into
# a generated card (its role line, say) is overwritten without a backup. The info card says so.
_CARD_SHAPE = re.compile(
    r"- \[ \] (?:\[\[[^\[\]\n]+\]\]|\[[^\[\]\n]*\]\([^()\s]*\))<br>[^<>\n]*<br>"
    r"匹配 (?:\d{1,3}|—) · [ABC](?: @\{\d{4}-\d{2}-\d{2}\})?"
)
_SETTINGS: dict[str, object] = {
    "kanban-plugin": "board",
    "list-collapse": [False, *(status in COLLAPSED_LANES for status in LANES)],
    "hide-card-count": False,
    "show-checkboxes": False,
    "date-trigger": "@",
    "date-format": "YYYY-MM-DD",
    "date-display-format": "YYYY-MM-DD",
}

# Characters with a meaning in a wikilink alias, a Kanban card, Dataview, Templater or Tasks are
# swapped for a look-alike (never deleted silently, so "C#" stays readable as "C＃").
_LABEL_MAP = str.maketrans(
    {
        "[": "(",
        "]": ")",
        "{": "(",
        "}": ")",
        "|": "/",
        "\\": "/",
        "#": "＃",
        "^": "＾",
        "`": "'",
        "<": "‹",
        ">": "›",
        "%": "％",
        "$": "＄",
        "=": "＝",
    }
)
# Tasks signifiers (and the 📆 / 🗓️ due-date variants Dataview reads) would turn a card into a
# dated or prioritised task in every Tasks / Dataview query.
_TASK_SIGNIFIERS = re.compile(
    "[\U0001f4c5\U0001f4c6\U0001f5d3⏳\U0001f6eb✅➕❌\U0001f501\U0001f53a⏫\U0001f53c\U0001f53d⏬"
    "\U0001f194⛔\U0001f3c1]\ufe0f?"
)
_INVISIBLE = re.compile("[\u200b\u200e\u200f\u2060\ufeff]")
_TRAILING_PUNCT = " ,;:·-/–—、，；："
_STEM_UNSAFE = re.compile(r"[\[\]|#^]")
# File names keep a few characters (`` ` `` ``%`` ``$`` ``=`` ``{}`` ``~`` …) that must not appear
# raw inside a link: such notes get a Markdown link with a URL-encoded destination instead.
_STEM_RISKY = re.compile(r"[`%$={}<>~\\\x00-\x1f\x7f]|::")


class BoardResult(BaseModel):
    """What :func:`refresh_board` wrote (the ``landed vault board --json`` body, paths aside)."""

    model_config = ConfigDict(frozen=True)

    path: Path
    cards: int
    by_status: dict[str, int] = Field(default_factory=dict)
    hidden_skip: int = 0
    invalid: list[Path] = Field(default_factory=list)
    changed: bool = True
    backup_path: Path | None = None


class BoardRefresh(BaseModel):
    """What :func:`try_refresh_board` reports: ``warning`` when the board was not refreshed,
    ``backup_path`` when hand-written lines were saved before the refresh."""

    model_config = ConfigDict(frozen=True)

    warning: str | None = None
    backup_path: Path | None = None


# ── text ────────────────────────────────────────────────────────────────────────────────────


def _cut(text: str, limit: int) -> str:
    """``text`` capped at ``limit`` characters (``…`` included), at a word boundary if possible."""
    if limit <= 1 or len(text) <= limit:
        return text if len(text) <= limit else "…"
    head = text[: limit - 1]
    if text[limit - 1] != " ":
        space = head.rfind(" ")
        if space >= limit // 3:
            head = head[:space]
    return head.rstrip(_TRAILING_PUNCT) + "…"


def safe_label(text: str, *, limit: int | None = None) -> str:
    """Untrusted text as one harmless line for a link alias, a card or a table cell.

    The result has no line break, no ``[`` / ``]`` / ``|`` (cannot close a wikilink or a table
    cell), no ``#`` tag, no ``^`` block id, no ``{`` (no Kanban ``@{date}``), no backtick or
    ``=`` (no Dataview inline query), no ``<`` / ``%`` (no HTML, Templater or ``%%`` comment) and no
    Tasks signifier emoji. ``vault_io.neutralize_markdown`` then defangs URI schemes, ``::`` and
    ``~~~`` runs. ``limit`` caps the length (``…`` at a word boundary).
    """
    plain = _INVISIBLE.sub("", single_line(str(text)))
    plain = _TASK_SIGNIFIERS.sub("", plain).translate(_LABEL_MAP).replace("::", "：")
    plain = " ".join(plain.split())
    if limit is not None:
        plain = _cut(plain, limit)
    return vault_io.neutralize_markdown(plain)


def plain_label(text: str, *, limit: int | None = None) -> str:
    """Untrusted text as one plain line for a notification or the terminal.

    Line breaks, control / bidi characters and invisible marks are removed and whitespace
    collapsed. Nothing is escaped: notification channels and the terminal show text, not
    Markdown, so ``\\~`` or ``＃`` look-alikes would only be noise there. ``limit`` caps the
    length (``…`` at a word boundary).
    """
    plain = " ".join(_INVISIBLE.sub("", single_line(str(text))).split())
    return _cut(plain, limit) if limit is not None else plain


def vault_rel(path: Path, vault: VaultPaths) -> str:
    """``path`` relative to the vault root as POSIX text (``--json``, notes); absolute when
    outside the vault."""
    try:
        return path.resolve().relative_to(vault.root.resolve()).as_posix()
    except ValueError:
        return str(path)


def display_path(path: Path, vault: VaultPaths) -> str:
    """``vault/02_Jobs/…`` for humans: the vault folder name + :func:`vault_rel`."""
    inside = vault_rel(path, vault)
    return str(path) if inside == str(path) else f"{vault.root.name}/{inside}"


def lane_title(status: JobStatus) -> str:
    """``📤 Applied · 已投递`` (DESIGN_SYSTEM §8.2); ``🛬 已获 Offer`` when the Chinese label
    already holds the English one (it is never repeated)."""
    token = ui.STATUS_TOKENS[status.value]
    if status.value in token.label_zh:
        return f"{token.emoji} {token.label_zh}"
    return f"{token.emoji} {status.value} · {token.label_zh}"


def note_link(path: Path, label: str, *, table: bool = False) -> str:
    """A link to the note at ``path`` showing ``label`` (already made safe with
    :func:`safe_label`).

    Normally ``[[stem|label]]`` (``\\|`` inside a table cell). A file name holding characters
    that could start code, a Dataview query or a Templater tag inside the link gets the Markdown
    form ``[label](<folder>/<URL-encoded stem>)`` instead (the destination is URL-encoded and
    starts at the vault root, as Obsidian's link docs require; LIBRARY_APIS §18.4).
    """
    stem = path.stem
    if _STEM_RISKY.search(stem) or _STEM_UNSAFE.search(stem):
        target = quote(f"{path.parent.name}/{stem}", safe="/-_.")
        return f"[{label}]({target})"
    bar = "\\|" if table else "|"
    return f"[[{stem}{bar}{label}]]"


def card_line(record: JobRecord) -> str:
    """One card, three lines: ``- [ ] [[stem|Company]]<br>Role…<br>匹配 92 · A @{2026-12-24}``."""
    job = record.job
    company = safe_label(job.company_name) or "—"
    role = safe_label(job.role, limit=ROLE_MAX) or "—"
    score = "—" if job.match_score is None else str(job.match_score)
    line = f"- [ ] {note_link(record.path, company)}<br>{role}<br>匹配 {score} · {job.tier.value}"
    if job.next_deadline is not None and job.status not in _ENDED:
        line += f" @{{{job.next_deadline.isoformat()}}}"
    return line


def _sort_key(record: JobRecord) -> tuple[date, int, str, str, str]:
    job = record.job
    return (
        job.next_deadline or date.max,
        -(job.match_score if job.match_score is not None else -1),
        job.company_name.casefold(),
        job.role.casefold(),
        job.job_id,
    )


def _visible(job: JobNote) -> bool:
    return job.tier is not Tier.SKIP


def build_board(records: Iterable[JobRecord]) -> str:
    """The whole board file for ``records`` (Skip jobs left out), byte-for-byte deterministic."""
    lanes: dict[JobStatus, list[JobRecord]] = {status: [] for status in LANES}
    for record in records:
        if _visible(record.job):
            lanes[record.job.status].append(record)
    parts = [_FRONTMATTER, "\n".join([f"## {INFO_LANE}", "", _INFO_CARD, "", "", ""])]
    for status in LANES:
        cards = [card_line(record) for record in sorted(lanes[status], key=_sort_key)]
        parts.append("\n".join([f"## {lane_title(status)}", "", *cards, "", "", ""]))
    settings = json.dumps(_SETTINGS, ensure_ascii=False, separators=(",", ":"))
    parts.append("\n".join(["", "", "%% kanban:settings", "```", settings, "```", "%%", ""]))
    return "".join(parts)


# ── files ───────────────────────────────────────────────────────────────────────────────────


def board_path(vault: VaultPaths) -> Path:
    """``vault/00_Dashboard/📋 投递进度看板.md``."""
    return vault.dashboard / BOARD_FILE


def refresh_board(vault: VaultPaths, *, now: datetime | None = None) -> BoardResult:
    """Regenerate the board from every job note; the file is only rewritten when it changed.

    ``now`` stamps a backup (default: the current time in ``LANDED_TIMEZONE``).

    Raises:
        VaultError: the vault is missing; the board is a symbolic link or cannot be read (it is
            left untouched); or it cannot be written (atomic write: the old board stays intact).
    """
    records, invalid = vault_io.scan_jobs(vault)
    text = build_board(records)
    path = board_path(vault)
    current = _read_board(path, vault)
    changed = current != text
    backup = None
    if changed and current is not None and foreign_lines(current, text):
        backup = _backup(vault, path, current, now)
        # Callers show it (cli_vault, the brief): only --verbose repeats it.
        logger.info("Board had hand-written lines; saved a copy as %s", vault_rel(backup, vault))
    if changed:
        vault_io.atomic_write_text(path, text)
    shown = [record for record in records if _visible(record.job)]
    by_status = {status.value: 0 for status in LANES}
    for record in shown:
        by_status[record.job.status.value] += 1
    return BoardResult(
        path=path,
        cards=len(shown),
        by_status=by_status,
        hidden_skip=len(records) - len(shown),
        invalid=invalid,
        changed=changed,
        backup_path=backup,
    )


def _read_board(path: Path, vault: VaultPaths) -> str | None:
    """The board as it is now (``None`` when there is none yet), never through a symlink.

    Raises:
        VaultError: the board is a symbolic link, or it exists but cannot be read as UTF-8 text.
    """
    rel = f"{vault_rel(path.parent, vault)}/{path.name}"  # never resolved through a link
    if path.is_symlink():  # reading would copy the target into the backup, writing would drop it
        raise VaultError(
            f"投递进度看板是一个符号链接：`{rel}`",
            why="看板每次刷新都会整份重写；跟着链接读写会把链接指向的文件复制进备份，"
            "再把链接换成普通文件。",
            fix=f"删掉这个链接（`{rel}`），再运行 `landed vault board` 生成新的看板。",
            details={"path": rel},
        )
    if not path.exists():
        return None
    try:
        # O_NOFOLLOW: a link swapped in after the check above is refused too (ELOOP).
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as handle:
            data = handle.read()
        return data.decode("utf-8")
    except UnicodeDecodeError:
        why = "文件不是 UTF-8 文本（可能被别的程序改过或已经损坏）；直接重写会丢掉里面的内容。"
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            why = "读取时它变成了一个符号链接：跟着链接读写会把别的文件复制进备份，所以没有刷新。"
        else:
            why = (
                f"读取时出错（{type(exc).__name__}）：没有读取权限、是个文件夹，"
                "或者正被别的程序占用。"
            )
    raise VaultError(
        f"读不了投递进度看板：`{rel}`",
        why=why,
        fix=f"检查 `{rel}` 的读写权限，或把它移到别处保存，再运行 `landed vault board`。",
        details={"path": rel},
    )


def _settings_block(lines: list[str]) -> set[int]:
    """Indexes of the ``%% kanban:settings`` … ``%%`` lines (the Kanban plugin rewrites them,
    for example when a lane is collapsed)."""
    inside, found = False, set()
    for index, line in enumerate(lines):
        if line.strip() == "%% kanban:settings":
            inside = True
        if inside:
            found.add(index)
            if line.strip() == "%%":
                inside = False
    return found


def foreign_lines(current: str, text: str) -> list[str]:
    """Lines of the board ``current`` that the generator would not write next to ``text``:
    hand-typed cards or lanes, ticked cards (blank lines and the Kanban settings block ignored).

    Anything else the generator stopped writing counts too, so a change to the generated wording
    (a lane title, the info card) backs up every existing board once, on its next refresh.
    """
    ours = set(text.splitlines())
    lines = current.splitlines()
    settings = _settings_block(lines)
    return [
        line
        for index, line in enumerate(lines)
        if line.strip()
        and index not in settings
        and line not in ours
        and not _CARD_SHAPE.fullmatch(line)
    ]


def _backup(vault: VaultPaths, path: Path, text: str, now: datetime | None) -> Path:
    folder = vault.state_dir / BACKUP_DIR
    moment = now or datetime.now(get_settings().tz)  # the configured clock, like the briefing's
    stamp = moment.strftime("%Y%m%d-%H%M%S")
    for number in range(1, 100):
        suffix = "" if number == 1 else f"-{number}"
        target = folder / f"{path.stem}.{stamp}{suffix}.md"
        try:
            vault_io.create_new_text(target, text)
        except FileExistsError:
            continue
        return target
    raise VaultError(  # pragma: no cover - 99 backups in the same second
        "无法备份旧的投递进度看板。",
        why=f"`{vault_rel(folder, vault)}` 里同一秒的备份太多。",
        fix="稍后重试 `landed vault board`。",
    )


def render_board(vault: VaultPaths) -> Path:
    """Regenerate the board (INTERFACES §9 contract) and return its path."""
    return refresh_board(vault).path


def try_refresh_board(vault: VaultPaths, *, now: datetime | None = None) -> BoardRefresh:
    """Best-effort refresh after a status change: never raises.

    Used where the board is a side effect (``vault set-status``, ``vault new-job``): a broken
    board must never fail the command that changed the job note. ``warning`` is a one-line
    reason when the board was not refreshed; ``backup_path`` is set when hand-written lines were
    saved first (the caller shows both).
    """
    try:
        result = refresh_board(vault, now=now)
    except LandedError as err:
        logger.warning("Board refresh failed (%s)", err.code)
        return BoardRefresh(warning=f"看板没有刷新：{err.what}")
    except OSError as err:
        logger.warning("Board refresh failed (%s)", type(err).__name__)
        return BoardRefresh(warning=f"看板没有刷新：{type(err).__name__}")
    return BoardRefresh(backup_path=result.backup_path)
