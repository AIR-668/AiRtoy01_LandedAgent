"""Read and write the Obsidian vault (INTERFACES §2 formats, §3 ``vault_io``).

Every write into the vault goes through this module:

* **Atomic.** :func:`atomic_write_text` writes a temp file in the same directory, flushes, fsyncs
  and ``os.replace``-s it over the target, so a crash never leaves a half-written note.
* **Round-trip safe.** Reading and writing a note without changes is byte-identical: the body is
  kept verbatim and every frontmatter key whose value did not change is written back from its
  original text (comments included). Changed or new keys are serialised in the vault style:
  strings double-quoted (wikilinks stay quoted), dates unquoted ISO (Dataview reads them as
  dates), ``null`` for empty values, short scalar lists in flow style (``[backend, tier-A]``).
  Key order is preserved; new keys are appended.
* **Validated.** Job and company notes are parsed into :mod:`landed_agent.schemas` models; problems
  become :class:`~landed_agent.errors.SchemaValidationError` with a Chinese fix per field.
* **Untrusted text stays data.** Scraped roles, JDs and LLM diagnoses cannot forge note structure:
  one-line fields are collapsed by the schemas, every JD line is quoted, H1/H2 lines in inserted
  bodies are escaped and an unclosed code fence is closed (:func:`set_section`).

Notes whose file name starts with ``_`` are templates and are ignored everywhere.
"""

from __future__ import annotations

import contextlib
import dataclasses
import difflib
import errno
import hashlib
import logging
import os
import re
import shlex
import stat
import sys
import tempfile
import unicodedata
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from datetime import date, datetime, time
from pathlib import Path
from time import sleep
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError

from landed_agent.config import VaultPaths, get_settings
from landed_agent.config import today as config_today
from landed_agent.errors import (
    InvalidTransitionError,
    JobNotFoundError,
    LandedError,
    SchemaValidationError,
    VaultError,
)
from landed_agent.schemas import (
    NOTE_CSSCLASSES,
    CompanyNote,
    JobNote,
    JobRecord,
    JobStatus,
    StatusHistorySink,
    Tier,
    TimelineEntry,
    clean_company_name,
    plain_value,
    single_line,
    wikilink_target,
)
from landed_agent.state_machine import MANUAL_OVERRIDE, can_transition, check_transition

__all__ = [
    "COMPANY_JOBS_QUERY",
    "COMPANY_SECTIONS",
    "JOB_SECTIONS",
    "SECTION_DIAGNOSIS",
    "SECTION_JD",
    "SECTION_TIMELINE",
    "VAULT_MISSING_FIX",
    "VAULT_MISSING_WHY",
    "Note",
    "ValidationIssue",
    "ValidationReport",
    "append_timeline",
    "atomic_write_text",
    "code_span",
    "create_job_note",
    "create_new_text",
    "dump_frontmatter",
    "ensure_company_note",
    "existing_job_ids",
    "filename_part",
    "filter_jobs",
    "find_job",
    "get_section",
    "has_control_characters",
    "iter_job_files",
    "job_filename",
    "job_heading",
    "list_jobs",
    "load_job",
    "make_job_id",
    "missing_vault_error",
    "neutralize_markdown",
    "plain_label",
    "read_note",
    "render_note",
    "replace_file",
    "replace_section",
    "replace_section_block",
    "safe_label",
    "scan_jobs",
    "section_block_markers",
    "set_section",
    "set_section_block",
    "set_status",
    "shell_quote",
    "slugify",
    "timeline_entries",
    "update_job",
    "validate_vault",
    "vault_missing_what",
    "write_note",
]

logger = logging.getLogger(__name__)

SECTION_DIAGNOSIS = "匹配度诊断"
SECTION_TIMELINE = "邮件与状态时间线"
SECTION_JD = "原始 JD 归档"
#: Body sections of a job note, in contract order (INTERFACES §2.1).
JOB_SECTIONS: tuple[str, ...] = (SECTION_DIAGNOSIS, SECTION_TIMELINE, SECTION_JD)
#: Body sections of a company note, in contract order (INTERFACES §2.7).
COMPANY_SECTIONS: tuple[str, ...] = ("概览", "在招岗位", "面试情报", "价值观与 STAR 映射")
_SECTION_ORDERS: tuple[tuple[str, ...], ...] = (JOB_SECTIONS, COMPANY_SECTIONS)

#: Dataview query of a company note's 在招岗位 section (identical to `_Company_Template.md`).
COMPANY_JOBS_QUERY = (
    "```dataview\n"
    'TABLE role AS "岗位", status AS "状态", tier AS "评级", match_score AS "匹配分", '
    'next_deadline AS "截止/面试日"\n'
    'FROM "02_Jobs"\n'
    "WHERE company = this.file.link\n"
    "SORT discovered_date DESC\n"
    "```"
)

_TEMPLATE_HINT = "`02_Jobs/_Job_Template.md`"
_MAX_NAME_BYTES = 240  # APFS / ext4 allow 255 bytes per file name; keep a margin
_MAX_COPIES = 1000  # `-2` … `-1000` suffixes for same-named job notes
_PART_MAX = 60
_SLUG_MAX = 40


# ── notes ───────────────────────────────────────────────────────────────────────────────────


@dataclasses.dataclass
class Note:
    """A Markdown note: YAML frontmatter (``metadata``) and the body (``content``).

    ``content`` is everything after the closing ``---`` line, byte for byte (usually it starts
    with a blank line). ``raw_frontmatter`` is the original YAML text between the fences (None when
    the file had no frontmatter); :func:`write_note` reuses it for unchanged keys. ``newline`` is
    the file's dominant line ending; lines added by Landed are written with it, so a CRLF note
    stays CRLF.
    """

    path: Path
    metadata: dict[str, Any]
    content: str
    raw_frontmatter: str | None = dataclasses.field(default=None, repr=False, compare=False)
    newline: str = dataclasses.field(default="\n", repr=False, compare=False)


class ValidationIssue(BaseModel):
    """One problem found by :func:`validate_vault` (or carried by a ``SchemaValidationError``)."""

    path: Path
    field: str
    message: str
    fix: str


class ValidationReport(BaseModel):
    """Result of :func:`validate_vault`; ``ok`` is False when there is at least one error."""

    ok: bool
    checked: int
    errors: list[ValidationIssue] = Field(default_factory=list)
    warnings: list[ValidationIssue] = Field(default_factory=list)


# ── atomic writes ───────────────────────────────────────────────────────────────────────────


def _write_error(path: Path, exc: OSError) -> VaultError:
    return VaultError(
        f"无法写入 `{path.name}`，原文件没有被修改。",
        why=f"{type(exc).__name__}: {exc.strerror or exc}",
        fix=f"确认 `{path.parent}` 存在且有写权限、磁盘空间充足，然后重试。",
        title="无法写入 vault",
        details={"path": str(path)},
    )


def _new_file_mode() -> int:
    umask = os.umask(0)
    os.umask(umask)
    return 0o666 & ~umask


def _fsync_dir(directory: Path) -> None:
    with contextlib.suppress(OSError):
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _encoded(data: str | bytes) -> bytes:
    """Text as UTF-8 with newlines untouched; bytes as they are."""
    return data.encode("utf-8") if isinstance(data, str) else data


def _write_temp(path: Path, text: str | bytes, mode: int) -> Path:
    """Write ``text`` to a fsynced temp file next to ``path``; it is removed again on failure."""
    prefix = f".{_trim_bytes(path.name, 100)}."  # the temp name must fit in 255 bytes too
    fd, tmp_name = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(_encoded(text))
            handle.flush()
            os.fsync(handle.fileno())
        tmp.chmod(mode)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    return tmp


#: Windows refuses to replace a file another program holds open (Excel locks the tracker it
#: shows, PDF viewers lock the résumé): :func:`replace_file` tries this often, this far apart.
REPLACE_ATTEMPTS = 3
REPLACE_RETRY_DELAY_S = 0.2


def _replace_blocked_by_open_files() -> bool:
    """True on Windows, where an open file cannot be replaced (a call: tests fake the platform)."""
    return sys.platform == "win32"


def _file_in_use_error(path: Path, exc: OSError) -> VaultError:
    return VaultError(
        f"无法更新 `{path.name}`：文件正被其他程序打开（例如 Excel），原文件没有被修改。",
        why="Windows 不允许替换正被其他程序（Excel、PDF 阅读器等）打开的文件"
        f"（{type(exc).__name__}：{exc.strerror or exc}）。",
        fix=f"关闭正在显示 `{path.name}` 的程序（Excel、PDF 阅读器或文件预览）后，重试同一条命令。",
        code="file_in_use",
        title="文件正被其他程序打开",
        details={"path": str(path)},
    )


def replace_file(tmp: Path, target: Path) -> None:
    """``os.replace(tmp, target)``, retried briefly while Windows reports ``target`` in use.

    On Windows a ``PermissionError`` means another program has ``target`` open (and may close
    it in a moment): up to :data:`REPLACE_ATTEMPTS` tries, :data:`REPLACE_RETRY_DELAY_S` apart.
    ``tmp`` is left in place on failure; the caller removes it.

    Raises:
        VaultError: ``file_in_use`` (Windows) — the file stayed open; it was not changed.
        OSError: any other failure, also a ``PermissionError`` on macOS / Linux (a folder
            without write access, which no retry fixes).
    """
    for attempt in range(1, REPLACE_ATTEMPTS + 1):
        try:
            os.replace(tmp, target)  # noqa: PTH105 - explicit atomic rename
        except PermissionError as exc:
            if not _replace_blocked_by_open_files():
                raise
            if attempt == REPLACE_ATTEMPTS:
                raise _file_in_use_error(target, exc) from exc
            sleep(REPLACE_RETRY_DELAY_S)
        else:
            return


def atomic_write_text(path: Path, text: str) -> None:
    """Write ``text`` (UTF-8, newlines untouched) to ``path`` atomically.

    A temp file is created in the same directory, flushed, fsynced and moved over ``path`` with
    ``os.replace``; on any failure the temp file is removed and the original file is untouched.
    An existing file keeps its permission bits.

    Raises:
        VaultError: the file could not be written (``file_in_use``: Windows, another program
            has it open, see :func:`replace_file`).
    """
    path = Path(path)
    tmp: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else _new_file_mode()
        tmp = _write_temp(path, text, mode)
        replace_file(tmp, path)
    except BaseException as exc:
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink()
        if isinstance(exc, OSError):
            raise _write_error(path, exc) from exc
        raise
    _fsync_dir(path.parent)


# Errors meaning "this file system has no hard links" (exFAT, some network / FUSE mounts).
_NO_HARDLINKS = frozenset(
    {errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV, errno.EMLINK, errno.ENOSYS}
)


def _no_hardlinks(exc: OSError) -> bool:
    """Whether a failed ``hardlink_to`` means "no hard links here" (then O_EXCL is used).

    On Windows exFAT / FAT32 USB drives and network shares report it with assorted Win32 codes
    (``ERROR_INVALID_FUNCTION``, ``ERROR_NOT_SUPPORTED``, an access error …) that map to no
    errno above, so any error but :class:`FileExistsError` falls back there: the exclusive
    create still never overwrites, and a real write problem surfaces from it.
    """
    return exc.errno in _NO_HARDLINKS or sys.platform == "win32"


def _write_new_file(path: Path, text: str | bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, _new_file_mode())
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(_encoded(text))
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        with contextlib.suppress(OSError):
            path.unlink()
        raise


def create_new_text(path: Path, text: str | bytes) -> None:
    """Create ``path`` holding ``text`` (bytes are written as they are); never overwrites.

    The text goes to a fsynced temp file that is then hard-linked to ``path``. Linking refuses to
    replace an existing file, so two concurrent runs cannot overwrite each other's note and a
    reader never sees a half-written one. File systems without hard links fall back to an
    exclusive ``O_CREAT | O_EXCL`` open.

    Raises:
        FileExistsError: ``path`` already exists (nothing was written).
        VaultError: any other write failure.
    """
    path = Path(path)
    tmp: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = _write_temp(path, text, _new_file_mode())
        try:
            path.hardlink_to(tmp)
        except OSError as exc:
            if isinstance(exc, FileExistsError) or not _no_hardlinks(exc):
                raise
            _write_new_file(path, text)
    except OSError as exc:
        if isinstance(exc, FileExistsError):
            raise
        raise _write_error(path, exc) from exc
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink()
    _fsync_dir(path.parent)


# ── frontmatter: parse ──────────────────────────────────────────────────────────────────────

_FRONTMATTER = re.compile(
    r"\A---[ \t]*\r?\n(?P<yaml>.*?)^---[ \t]*(?:\r?\n|\Z)", re.DOTALL | re.MULTILINE
)


def _split_frontmatter(text: str) -> tuple[str | None, str]:
    match = _FRONTMATTER.match(text)
    if match is None:
        return None, text
    return match.group("yaml"), text[match.end() :]


def _bad_value_key(raw: str) -> tuple[str, str, int] | None:
    """``(key, value as written, file line)`` of the top-level key whose value YAML cannot build.

    PyYAML raises a plain ``ValueError`` (no line mark) for a date that does not exist, such
    as ``2026-02-30``. Each top-level block is loaded on its own to find the culprit; the base
    loader (every scalar a string) then gives its key and the text as written.
    """
    grouped = _chunk_lines(raw)
    if grouped is None:
        return None
    line = 2  # the first YAML line is line 2 of the file (after the opening `---`)
    for leading, text in grouped[0]:
        line += leading.count("\n")
        try:
            yaml.safe_load(text)
        except (ValueError, TypeError):
            try:
                shown = yaml.load(text, Loader=yaml.BaseLoader)  # noqa: S506 - only str/list/dict
            except yaml.YAMLError:
                return None
            if isinstance(shown, dict) and len(shown) == 1:
                ((key, value),) = shown.items()
                return str(key), _short(value), line
            return None
        except yaml.YAMLError:
            return None
        line += text.count("\n")
    return None


def _bad_value_error(raw: str, path: Path, exc: Exception) -> SchemaValidationError:
    """The error for a frontmatter value YAML parses but cannot build (an impossible date)."""
    found = _bad_value_key(raw)
    field, value, line = found if found is not None else ("frontmatter", "", 0)
    where = f"第 {line} 行 `{field}: {value}`" if found is not None else "frontmatter 中有一个值"
    example = f"`{field}: 2026-12-19`" if found is not None else "`next_deadline: 2026-12-19`"
    message = f"`{field}` 应为 YYYY-MM-DD 日期，而且这一天要真实存在（{exc}）"
    fix = f"改成真实存在的日期（例如 {example}），没有就写 `null`"
    return SchemaValidationError(
        f"`{path.name}` 的 `{field}` 不是有效日期。",
        why=f"{where}：应为 YYYY-MM-DD，而且这一天要真实存在（{exc}）。",
        fix=fix + "，然后运行 `landed vault validate`。",
        details={
            "file": str(path),
            "field": field,
            "errors": [
                ValidationIssue(path=path, field=field, message=message, fix=fix).model_dump(
                    mode="json"
                )
            ],
        },
    )


def _load_yaml(raw: str, path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(raw) if raw.strip() else {}
    except (ValueError, TypeError) as exc:  # e.g. `next_deadline: 2026-02-30` (no such day)
        raise _bad_value_error(raw, path, exc) from None
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f"第 {mark.line + 2} 行附近" if mark is not None else "frontmatter 中"
        problem = getattr(exc, "problem", None) or type(exc).__name__
        raise SchemaValidationError(
            f"`{path.name}` 的 frontmatter 不是有效的 YAML。",
            why=f"{where}：{problem}",
            fix="检查这一行的冒号、引号和缩进（值里含有 `: ` 或 `#` 时要加双引号），"
            "然后运行 `landed vault validate`。",
            details={"file": str(path), "field": "frontmatter"},
        ) from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise SchemaValidationError(
            f"`{path.name}` 的 frontmatter 不是 `key: value` 形式。",
            why=f"解析结果是 {type(data).__name__}，而不是键值对。",
            fix=f"参照 {_TEMPLATE_HINT} 把 frontmatter 改成每行一个 `key: value`。",
            details={"file": str(path), "field": "frontmatter"},
        )
    return data


def read_note(path: Path) -> Note:
    """Read a note: frontmatter metadata, body bytes kept verbatim.

    Raises:
        VaultError: the file is missing or unreadable.
        SchemaValidationError: the frontmatter is not valid YAML.
    """
    path = Path(path)
    try:
        text = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        raise VaultError(
            f"找不到笔记 `{path}`。",
            why="文件可能被移动、改名或删除了。",
            fix="运行 `landed vault list` 查看现有岗位。",
            details={"path": str(path)},
        ) from None
    except (OSError, UnicodeDecodeError) as exc:
        raise VaultError(
            f"无法读取笔记 `{path.name}`。",
            why=f"{type(exc).__name__}: {exc}",
            fix="确认文件存在、可读并且是 UTF-8 编码。",
            details={"path": str(path)},
        ) from exc
    text = text.removeprefix("\ufeff")
    raw, content = _split_frontmatter(text)
    metadata = _load_yaml(raw, path) if raw is not None else {}
    crlf = text.count("\r\n")
    newline = "\r\n" if crlf > text.count("\n") - crlf else "\n"
    return Note(path=path, metadata=metadata, content=content, raw_frontmatter=raw, newline=newline)


# ── frontmatter: dump ───────────────────────────────────────────────────────────────────────

_YAML_WIDTH = 1 << 20  # never fold long strings
_PLAIN_ITEM = re.compile(r"^\w[\w\-/]*$")
_FLOW_MAX = 80  # longer scalar lists are written one item per line
_STR_TAG = "tag:yaml.org,2002:str"
_SEQ_TAG = "tag:yaml.org,2002:seq"
_MAP_TAG = "tag:yaml.org,2002:map"
#: Top-level keys whose identifier-like string values are written unquoted (``type: job``).
_PLAIN_VALUE_KEYS = frozenset({"type"})


class _PlainStr(str):
    """A string the dumper writes without quotes when YAML allows it (keys, tag items)."""

    __slots__ = ()


class _FlowDict(dict[Any, Any]):
    """A small mapping of scalars written in flow style (``{label: "GitHub", url: "…"}``)."""


class _FrontmatterDumper(yaml.SafeDumper):
    def ignore_aliases(self, data: Any) -> bool:
        return True

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        super().increase_indent(flow, False)  # "  - item" under a key, like the vault templates


def _represent_str(dumper: yaml.SafeDumper, data: str) -> yaml.ScalarNode:
    return dumper.represent_scalar(_STR_TAG, data, style='"')


def _represent_plain(dumper: yaml.SafeDumper, data: _PlainStr) -> yaml.ScalarNode:
    return dumper.represent_scalar(_STR_TAG, str(data))


def _plain_ok(text: str) -> bool:
    """True when ``text`` can be written unquoted and still reads back as the same string."""
    return bool(_PLAIN_ITEM.match(text)) and yaml.safe_load(text) == text


def _is_scalar(value: Any) -> bool:
    return value is None or isinstance(value, str | int | float | bool | date)


def _represent_list(dumper: yaml.SafeDumper, data: list[Any]) -> yaml.SequenceNode:
    if all(_is_scalar(item) for item in data):
        strings = [item for item in data if isinstance(item, str)]
        plain = all(_plain_ok(item) for item in strings)  # quote all items or none
        items = [_PlainStr(item) if plain and isinstance(item, str) else item for item in data]
        short = sum(len(str(item)) + 4 for item in data) <= _FLOW_MAX
        return dumper.represent_sequence(_SEQ_TAG, items, flow_style=short)
    rows = [
        _FlowDict(item)
        if isinstance(item, dict) and all(_is_scalar(v) for v in item.values())
        else item
        for item in data
    ]
    return dumper.represent_sequence(_SEQ_TAG, rows, flow_style=False)


def _keyed(data: dict[Any, Any]) -> dict[Any, Any]:
    return {(_PlainStr(key) if isinstance(key, str) else key): value for key, value in data.items()}


def _represent_dict(dumper: yaml.SafeDumper, data: dict[Any, Any]) -> yaml.MappingNode:
    return dumper.represent_mapping(_MAP_TAG, _keyed(data))


def _represent_flow_dict(dumper: yaml.SafeDumper, data: _FlowDict) -> yaml.MappingNode:
    return dumper.represent_mapping(_MAP_TAG, _keyed(data), flow_style=True)


_FrontmatterDumper.add_representer(str, _represent_str)
_FrontmatterDumper.add_representer(_PlainStr, _represent_plain)
_FrontmatterDumper.add_representer(list, _represent_list)
_FrontmatterDumper.add_representer(dict, _represent_dict)
_FrontmatterDumper.add_representer(_FlowDict, _represent_flow_dict)


def _dump_key(key: Any, value: Any) -> str:
    value = plain_value(value)
    if key in _PLAIN_VALUE_KEYS and isinstance(value, str) and _plain_ok(value):
        value = _PlainStr(value)
    text: str = yaml.dump(
        {key: value},
        Dumper=_FrontmatterDumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=_YAML_WIDTH,
    )
    return text


def _same(a: Any, b: Any) -> bool:
    """Semantic equality that does not confuse ``True`` with ``1`` or a date with a datetime."""
    if isinstance(a, bool) or isinstance(b, bool) or isinstance(a, date) or isinstance(b, date):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict | list) or isinstance(b, dict | list):
        return False
    return bool(a == b)


@dataclasses.dataclass(frozen=True)
class _Block:
    key: Any
    value: Any
    leading: str  # comment / blank lines directly above the key
    text: str


_KEY_START = re.compile(r"^[^\s#\-]")


def _chunk_lines(raw: str) -> tuple[list[tuple[str, str]], str] | None:
    """Group raw YAML lines into ``(leading comments, key block)`` chunks plus trailing lines."""
    chunks: list[tuple[str, str]] = []
    pending: list[str] = []
    current: list[str] | None = None
    leading = ""
    for line in raw.splitlines(keepends=True):
        if _KEY_START.match(line):
            if current is not None:
                chunks.append((leading, "".join(current)))
            leading, pending, current = "".join(pending), [], [line]
        elif not line.strip() or line.startswith("#"):
            pending.append(line)
        elif current is None:
            return None
        else:
            current.extend([*pending, line])
            pending = []
    if current is not None:
        chunks.append((leading, "".join(current)))
    return chunks, "".join(pending)


def _split_blocks(raw: str) -> tuple[dict[Any, _Block], str] | None:
    """Split raw YAML into one text block per top-level key; None when that is not reliable."""
    grouped = _chunk_lines(raw)
    if grouped is None:
        return None
    chunks, tail = grouped
    blocks: dict[Any, _Block] = {}
    try:
        whole = yaml.safe_load(raw)
        for leading, text in chunks:
            parsed = yaml.safe_load(text)
            if not isinstance(parsed, dict) or len(parsed) != 1:
                return None
            ((key, value),) = parsed.items()
            blocks.setdefault(key, _Block(key=key, value=value, leading=leading, text=text))
    except yaml.YAMLError:
        return None
    reliable = (
        isinstance(whole, dict)
        and len(blocks) == len(chunks)
        and list(whole) == list(blocks)
        and all(_same(whole[key], block.value) for key, block in blocks.items())
    )
    return (blocks, tail) if reliable else None


def dump_frontmatter(metadata: Mapping[str, Any], raw: str | None = None) -> str:
    """Serialise ``metadata`` as frontmatter YAML (without the ``---`` fences).

    Keys are written in ``metadata`` order. When ``raw`` (the original YAML) is given, each key
    whose value is unchanged is copied from it verbatim, so untouched lines and comments survive.
    """
    split = _split_blocks(raw) if raw else None
    blocks, tail = split if split is not None else ({}, "")
    parts: list[str] = []
    for key, value in metadata.items():
        plain = plain_value(value)
        block = blocks.get(key)
        if block is not None and _same(block.value, plain):
            parts.append(block.leading + block.text)
        else:
            parts.append((block.leading if block else "") + _dump_key(key, plain))
    parts.append(tail)
    return "".join(parts)


_LONE_LF = re.compile(r"(?<!\r)\n")


def render_note(note: Note) -> str:
    """The full file text of ``note`` (frontmatter fences + YAML + body).

    In a note whose dominant line ending is CRLF, every bare ``\\n`` (lines Landed added) becomes
    ``\\r\\n``; LF notes are left exactly as they are.
    """
    if not note.metadata and note.raw_frontmatter is None:
        text = note.content
    else:
        frontmatter = dump_frontmatter(note.metadata, note.raw_frontmatter)
        text = "---\n" + frontmatter + "---\n" + note.content
    return _LONE_LF.sub("\r\n", text) if note.newline == "\r\n" else text


def write_note(note: Note) -> None:
    """Write ``note`` atomically (YAML: ``sort_keys=False``, ``allow_unicode=True``).

    After writing, ``note.raw_frontmatter`` reflects the new file.
    """
    text = render_note(note)
    atomic_write_text(note.path, text)
    raw, _ = _split_frontmatter(text)
    note.raw_frontmatter = raw


# ── sections ────────────────────────────────────────────────────────────────────────────────

_H2 = re.compile(r"^##[ \t]+(?P<title>.*?)[ \t]*\r?\n?$")
_FENCE = re.compile(r"^[ \t]*(?P<fence>`{3,}|~{3,})(?P<info>[^\r\n]*)")
_HEADING_START = re.compile(r"^(?P<indent>[ \t]{0,3})(?=#{1,2}(?:[ \t]|$))")
# Control / bidi characters other than tab and newline, dropped from inserted Markdown.
_MULTILINE_UNSAFE = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)


def _split_lines(text: str) -> list[str]:
    """Lines with their endings, split on ``\\n`` only.

    ``str.splitlines`` also breaks on ``\\v``, ``\\f``, ``\\x1c``-``\\x1e``, ``\\x85`` and
    ``\\u2028``; Obsidian does not, so such a character in pasted text must not be able to start
    a heading line of its own here.
    """
    lines = text.split("\n")
    result = [line + "\n" for line in lines[:-1]]
    if lines[-1]:
        result.append(lines[-1])
    return result


def _body_start(lines: Sequence[str]) -> int:
    """Index of the first body line (skips a leading frontmatter block, if any)."""
    if lines and lines[0].rstrip() == "---":
        for index in range(1, len(lines)):
            if lines[index].rstrip() == "---":
                return index + 1
    return 0


def _fence_scan(lines: Sequence[str], start: int = 0) -> tuple[set[int], tuple[int, str] | None]:
    """``(indices of lines inside closed fenced code blocks, the unclosed opening fence)``.

    Fence lines are included in the indices. A fence closes with the same character, at least as
    long, and no info string (CommonMark); the second value is ``(index, fence)`` of an opening
    fence that is never closed, or None.
    """
    hidden: set[int] = set()
    opened: tuple[int, str] | None = None
    for index in range(start, len(lines)):
        match = _FENCE.match(lines[index])
        if match is None:
            continue
        fence, info = match.group("fence"), match.group("info")
        if opened is None:
            if not (fence[0] == "`" and "`" in info):
                opened = (index, fence)
        elif fence[0] == opened[1][0] and len(fence) >= len(opened[1]) and not info.strip():
            hidden.update(range(opened[0], index + 1))
            opened = None
    return hidden, opened


def _headings(lines: Sequence[str]) -> list[tuple[int, str]]:
    """H2 headings ``(line index, title)`` outside fenced code blocks.

    Only *closed* fences hide headings: an opening fence that is never closed (a stray ```` ``` ````
    in pasted text) does not swallow the sections that follow it.
    """
    start = _body_start(lines)
    hidden, _ = _fence_scan(lines, start)
    found: list[tuple[int, str]] = []
    for index in range(start, len(lines)):
        match = None if index in hidden else _H2.match(lines[index])
        if match:
            found.append((index, match.group("title")))
    return found


def _find_section(lines: Sequence[str], title: str) -> tuple[int, int, int] | None:
    """``(heading index, first body line, end)`` of the H2 titled exactly ``title``."""
    headings = _headings(lines)
    for position, (index, heading) in enumerate(headings):
        if heading == title.strip():
            end = headings[position + 1][0] if position + 1 < len(headings) else len(lines)
            return index, index + 1, end
    return None


def _trim_blank_lines(text: str) -> str:
    lines = [line.removesuffix("\r") for line in text.split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def _ensure_newline(lines: list[str], index: int) -> None:
    if 0 <= index < len(lines) and not lines[index].endswith("\n"):
        lines[index] += "\n"


def _safe_markdown(markdown: str) -> str:
    """Make (untrusted) Markdown safe to insert as the body of a section.

    Line endings become ``\\n`` and control / bidi characters spaces. H1 / H2 lines outside code
    blocks are escaped (``\\## …`` renders as text and cannot start a section of its own), and an
    unclosed code fence is closed at the end so it cannot hide the sections that follow. H3+
    headings, lists, tables and closed code blocks are kept as they are.
    """
    text = markdown.replace("\r\n", "\n").replace("\r", "\n")
    text = _trim_blank_lines(_MULTILINE_UNSAFE.sub(" ", text))
    if not text:
        return ""
    lines = text.split("\n")
    hidden, opened = _fence_scan(lines)
    stop = opened[0] if opened is not None else len(lines)
    safe = [
        _HEADING_START.sub(r"\g<indent>\\", line) if index < stop and index not in hidden else line
        for index, line in enumerate(lines)
    ]
    if opened is not None:
        safe.append(opened[1])
    return "\n".join(safe)


def _body_lines(body: str, *, followed: bool) -> list[str]:
    result = [line + "\n" for line in body.split("\n")] if body else []
    if followed:
        result.append("\n")
    return result


def _insertion_index(lines: Sequence[str], title: str) -> int | None:
    """Heading index the new section ``title`` must go before (canonical order), or None (EOF)."""
    for order in _SECTION_ORDERS:
        if title in order:
            later = set(order[order.index(title) + 1 :])
            for index, heading in _headings(lines):
                if heading in later:
                    return index
    return None


def get_section(content: str, title: str) -> str | None:
    """Return the body of the H2 section ``title`` (exact match), or None if there is none.

    The body runs until the next H2 or the end of the text; leading and trailing blank lines are
    removed. A leading frontmatter block and fenced code blocks are skipped when looking for H2s.
    """
    lines = _split_lines(content)
    span = _find_section(lines, title)
    if span is None:
        return None
    _, start, end = span
    return _trim_blank_lines("".join(lines[start:end]))


def set_section(content: str, title: str, markdown: str) -> str:
    """Return ``content`` with the body of H2 ``title`` replaced by ``markdown`` (pure).

    A missing section is created: job and company sections go to their canonical position (before
    the next section in INTERFACES order), any other title is appended at the end. ``markdown`` is
    treated as untrusted (see :func:`_safe_markdown`): it cannot add or hide H2 sections.
    """
    lines = _split_lines(content)
    body = _safe_markdown(markdown)
    title = single_line(title)
    span = _find_section(lines, title)
    if span is not None:
        heading, start, end = span
        _ensure_newline(lines, heading)
        lines[start:end] = _body_lines(body, followed=end < len(lines))
        return "".join(lines)
    new = [f"## {title.strip()}\n"]
    position = _insertion_index(lines, title.strip())
    if position is None:
        _ensure_newline(lines, len(lines) - 1)
        if lines and lines[-1].strip():
            lines.append("\n")
        lines.extend(new + _body_lines(body, followed=False))
    else:
        block = new + _body_lines(body, followed=True)
        if position > 0 and lines[position - 1].strip():
            block.insert(0, "\n")
        _ensure_newline(lines, position - 1)
        lines[position:position] = block
    return "".join(lines)


def _same_content(before: str, after: str) -> bool:
    """Generated lines use LF. Compare logical text without rewriting the note's line endings."""
    return before.replace("\r\n", "\n") == after.replace("\r\n", "\n")


def replace_section(path: Path, title: str, markdown: str) -> None:
    """Replace (or create) the H2 section ``title`` of the note at ``path`` (atomic write)."""
    note = read_note(path)
    updated = set_section(note.content, title, markdown)
    if not _same_content(note.content, updated):
        note.content = updated
        write_note(note)


def timeline_entries(content: str) -> list[TimelineEntry]:
    """The entries of the ``## 邮件与状态时间线`` section, in file order (newest first)."""
    section = get_section(content, SECTION_TIMELINE)
    if not section:
        return []
    return [entry for line in section.split("\n") if (entry := TimelineEntry.parse(line))]


def _insert_timeline(content: str, entry: TimelineEntry) -> str | None:
    """``content`` with ``entry`` inserted newest-first; None when (day, text) already exists."""
    lines = _split_lines(content)
    span = _find_section(lines, SECTION_TIMELINE)
    if span is None:
        return set_section(content, SECTION_TIMELINE, entry.render())
    _, start, end = span
    parsed = [
        (index, item)
        for index in range(start, end)
        if (item := TimelineEntry.parse(lines[index])) is not None
    ]
    if any(item.day == entry.day and item.text == entry.text for _, item in parsed):
        return None
    target = next((index for index, item in parsed if item.day <= entry.day), None)
    if target is None:
        if parsed:
            target = parsed[-1][0] + 1
        else:
            filled = [index for index in range(start, end) if lines[index].strip()]
            target = filled[-1] + 1 if filled else start
    _ensure_newline(lines, target - 1)
    lines.insert(target, entry.render() + "\n")
    return "".join(lines)


def append_timeline(path: Path, entry: TimelineEntry) -> bool:
    """Add ``entry`` to the note's timeline (newest first; on top of entries of the same day).

    Idempotent on ``(day, text)``. The section is created at its canonical position when missing;
    other lines in the section are preserved. Returns False when the entry was already there.
    """
    note = read_note(path)
    updated = _insert_timeline(note.content, entry)
    if updated is None:
        return False
    note.content = updated
    write_note(note)
    return True


# ── validation messages ─────────────────────────────────────────────────────────────────────

_STATUS_CHOICES = "、".join(s.value for s in JobStatus)
_TIER_CHOICES = "、".join(t.value for t in Tier)
_DATE_FIELDS = frozenset(
    {"discovered_date", "applied_date", "last_email_date", "next_deadline", "interview_date"}
)
_SUB_SCORES = frozenset({"score_skill", "score_visa", "score_salary"})
_KIND_LABEL = {"job": "岗位笔记", "company": "公司笔记"}


def _short(value: Any) -> str:
    text = str(value)
    return text if len(text) <= 40 else text[:39] + "…"


def _field_hint(field: str, kind: str) -> tuple[str, str]:  # noqa: PLR0911 - one branch per field
    """``(message, fix)`` in Chinese for a bad value of ``field``."""
    if field == "status":
        return "不是有效的状态", f"改成以下之一（注意大小写）：{_STATUS_CHOICES}"
    if field == "tier":
        return "不是有效的评级", f"改成以下之一：{_TIER_CHOICES}"
    if field == "match_score":
        return (
            "应为 0–100 的整数",
            "改成 0–100 之间的整数（例如 `match_score: 85`）；还没评分就写 `null`",
        )
    if field in _SUB_SCORES:
        return "应为 1–5 的整数", f"改成 1–5 之间的整数（例如 `{field}: 4`）；还没评分就写 `null`"
    if field in _DATE_FIELDS:
        return (
            "应为 YYYY-MM-DD 日期",
            f"写成不带引号的日期，例如 `{field}: 2026-12-19`；没有就写 `null`",
        )
    if field == "job_id":
        return (
            "只能由小写字母、数字和 - 组成",
            "改成形如 `tailspin-payments-senior-backend-engineer-20261210` 的 ID；"
            "新建岗位请用 `landed vault new-job`，会自动生成",
        )
    if field == "type":
        expected = "job" if kind == "job" else "company"
        return (
            f"应为 `{expected}`",
            f"改成 `type: {expected}`；如果这不是{_KIND_LABEL[kind]}，把它移出这个目录",
        )
    if field in {"company", "name"}:
        return "公司名不能为空", '写成 wikilink，例如 `company: "[[Tailspin Payments]]"`'
    if field in {"tags", "domains", "cssclasses"}:
        return "应为字符串列表", f"写成 `{field}: [a, b]`"
    return "格式不正确", f"参照 {_TEMPLATE_HINT} 或 `docs/dev/INTERFACES.md` §2 修改这个字段"


def _issues_from_validation(exc: ValidationError, path: Path, kind: str) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for error in exc.errors(include_url=False):
        loc = error.get("loc", ())
        field = str(loc[0]) if loc else "frontmatter"
        shown = field + "".join(f"[{part}]" for part in loc[1:])
        if error.get("type") == "missing":
            message = f"缺少必填字段 `{field}`"
            fix = f"在 frontmatter 里加上 `{field}: …`（格式见 {_TEMPLATE_HINT}）"
        else:
            hint, fix = _field_hint(field, kind)
            message = f"`{shown}` {hint}（当前值：`{_short(error.get('input'))}`）"
        issues.append(ValidationIssue(path=path, field=shown, message=message, fix=fix))
    return issues


def _schema_error(
    path: Path, issues: Sequence[ValidationIssue], kind: str
) -> SchemaValidationError:
    why = "；".join(issue.message for issue in issues)
    if len(issues) == 1:
        fix = issues[0].fix
    else:
        fix = "逐项修改：" + "；".join(f"`{issue.field}` {issue.fix}" for issue in issues)
    return SchemaValidationError(
        f"{_KIND_LABEL[kind]} `{path.name}` 有 {len(issues)} 处格式问题。",
        why=why,
        fix=fix + "。改完后运行 `landed vault validate` 检查。",
        details={
            "file": str(path),
            "field": issues[0].field if issues else "frontmatter",
            "errors": [issue.model_dump(mode="json") for issue in issues],
        },
    )


def _job_issues(note: Note) -> tuple[JobNote | None, list[ValidationIssue]]:
    if note.raw_frontmatter is None:
        issue = ValidationIssue(
            path=note.path,
            field="frontmatter",
            message="没有 frontmatter（文件开头的 `---` 属性块）",
            fix=f"从 {_TEMPLATE_HINT} 复制 frontmatter 到文件开头并填好",
        )
        return None, [issue]
    try:
        return JobNote.model_validate(note.metadata), []
    except ValidationError as exc:
        return None, _issues_from_validation(exc, note.path, "job")


def _job_from_note(note: Note) -> JobNote:
    job, issues = _job_issues(note)
    if job is None:
        raise _schema_error(note.path, issues, "job")
    return job


def load_job(path: Path) -> JobNote:
    """Read and validate a job note's frontmatter.

    Raises:
        SchemaValidationError: invalid frontmatter; ``details`` has ``file``, ``field`` and
            ``errors`` (each with ``field``, ``message``, ``fix``).
        VaultError: the file cannot be read.
    """
    return _job_from_note(read_note(path))


# ── listing ─────────────────────────────────────────────────────────────────────────────────


#: Why a vault command fails when the vault folder is missing (also ``doctor``'s hint).
VAULT_MISSING_WHY = "LANDED_VAULT_PATH 指向的目录还没有创建。"
#: What to do about it (``doctor`` shows the matching shell command).
VAULT_MISSING_FIX = (
    "运行 `bash scripts/setup.sh`（会把 `vault_template/` 复制为 `vault/`），"
    "或在 `.env` 中设置 LANDED_VAULT_PATH，然后运行 `landed config paths` 检查。"
)


def vault_missing_what(shown: Path | str) -> str:
    """「vault 目录不存在：`…`」: the one wording for a missing vault (``shown`` is the path as
    the caller displays it)."""
    return f"vault 目录不存在：`{shown}`"


def missing_vault_error(vault: VaultPaths) -> VaultError:
    """The error every vault command (and the morning brief) raises for a missing vault."""
    return VaultError(
        vault_missing_what(vault.root),
        why=VAULT_MISSING_WHY,
        fix=VAULT_MISSING_FIX,
        details={"vault": str(vault.root)},
    )


def _require_vault(vault: VaultPaths) -> None:
    if not vault.root.is_dir():
        raise missing_vault_error(vault)


def _iter_notes(directory: Path) -> Iterator[Path]:
    if not directory.is_dir():
        return
    for path in sorted(directory.glob("*.md")):
        if not path.name.startswith(("_", ".")) and path.is_file():
            yield path


def iter_job_files(vault: VaultPaths) -> Iterator[Path]:
    """Job notes ``02_Jobs/*.md`` sorted by name (templates ``_*`` and hidden files skipped)."""
    yield from _iter_notes(vault.jobs)


def scan_jobs(vault: VaultPaths) -> tuple[list[JobRecord], list[Path]]:
    """Load every job note: ``(valid records, paths of notes that failed to load)``."""
    _require_vault(vault)
    records: list[JobRecord] = []
    invalid: list[Path] = []
    for path in iter_job_files(vault):
        try:
            records.append(JobRecord(path=path, job=load_job(path)))
        except (SchemaValidationError, VaultError) as err:
            logger.warning("Skipping invalid job note %s (%s)", path.name, err.code)
            invalid.append(path)
    return records, invalid


def filter_jobs(
    records: Iterable[JobRecord],
    *,
    status: Collection[JobStatus] | None = None,
    tier: Collection[Tier] | None = None,
    company: str | None = None,
) -> list[JobRecord]:
    """Keep records matching every given filter (company: case-insensitive note name)."""
    statuses = {JobStatus(s) for s in status} if status else None
    tiers = {Tier(t) for t in tier} if tier else None
    wanted = wikilink_target(company).casefold() if company else None
    return [
        record
        for record in records
        if (statuses is None or record.job.status in statuses)
        and (tiers is None or record.job.tier in tiers)
        and (wanted is None or record.job.company_name.casefold() == wanted)
    ]


def list_jobs(
    vault: VaultPaths,
    *,
    status: Collection[JobStatus] | None = None,
    tier: Collection[Tier] | None = None,
    company: str | None = None,
) -> list[JobRecord]:
    """Valid job notes (sorted by file name) matching the filters; invalid notes are logged and
    skipped (``landed vault validate`` reports them)."""
    records, _ = scan_jobs(vault)
    return filter_jobs(records, status=status, tier=tier, company=company)


def _raw_job_id(path: Path) -> Any:
    """``job_id`` of a note whose frontmatter parses but whose values do not all build (an
    impossible date): read with the base loader, every value a string. ``None`` otherwise."""
    try:
        raw, _ = _split_frontmatter(path.read_bytes().decode("utf-8").removeprefix("\ufeff"))
        data = yaml.load(raw or "", Loader=yaml.BaseLoader)  # noqa: S506 - only str/list/dict
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    return data.get("job_id") if isinstance(data, dict) else None


def _peek_job_id(path: Path) -> str | None:
    """The note's ``job_id``; a note with an impossible date still counts, so ``find_job`` names
    it (and its problem) instead of saying no such job exists."""
    try:
        value = read_note(path).metadata.get("job_id")
    except SchemaValidationError:
        value = _raw_job_id(path)
    except VaultError:
        return None
    if not isinstance(value, str | int) or isinstance(value, bool):
        return None
    return str(value).strip() or None


def _job_id_index(vault: VaultPaths) -> dict[str, list[Path]]:
    index: dict[str, list[Path]] = {}
    for path in iter_job_files(vault):
        job_id = _peek_job_id(path)
        if job_id:
            index.setdefault(job_id, []).append(path)
    return index


def existing_job_ids(vault: VaultPaths) -> set[str]:
    """Every ``job_id`` used in ``02_Jobs`` (also of notes that fail validation)."""
    return set(_job_id_index(vault))


def _path_ref(vault: VaultPaths, ref: str) -> tuple[Path | None, Path | None]:
    """``(file inside 02_Jobs/, file outside it)`` named by a path-like ``ref``; None = no match.

    A file counts as inside when its resolved path (symlinks followed) is under ``02_Jobs/``.
    """
    raw = Path(ref).expanduser()
    candidates = (
        [raw] if raw.is_absolute() else [Path.cwd() / raw, vault.root / raw, vault.jobs / raw]
    )
    if not ref.endswith(".md"):
        candidates += [c.with_name(c.name + ".md") for c in list(candidates)]
    existing = [c for c in candidates if c.is_file()]
    jobs = vault.jobs.resolve()
    inside = next((c for c in existing if c.resolve().is_relative_to(jobs)), None)
    outside = existing[0] if existing and inside is None else None
    return inside, outside


def _suggest(key: str, choices: Mapping[str, str], limit: int = 3) -> list[str]:
    """Up to ``limit`` close names: substring matches first, then difflib (case-insensitive)."""
    folded = key.casefold()
    picked = [name for name in choices if folded in name][:limit]
    for name in difflib.get_close_matches(folded, list(choices), n=limit, cutoff=0.5):
        if name not in picked and len(picked) < limit:
            picked.append(name)
    return [choices[name] for name in picked]


def find_job(vault: VaultPaths, ref: str) -> JobRecord:
    """Find a job by ``job_id``, file stem, file name or path.

    A path must point into the vault's ``02_Jobs/``: Landed never reads or rewrites a file
    outside it, even when asked to by path.

    Raises:
        JobNotFoundError: nothing matches (``fix`` suggests up to 3 close job IDs / file names), or
            the path points outside ``02_Jobs/``.
        VaultError: the vault is missing, or several notes share the ``job_id``.
        SchemaValidationError: the matching note is invalid.
    """
    _require_vault(vault)
    ref = str(ref).strip()
    if not ref:
        raise JobNotFoundError(
            "没有指定岗位。",
            fix="传入 job_id、文件名或路径；运行 `landed vault list` 查看全部岗位。",
        )
    if "/" in ref or "\\" in ref or ref.endswith(".md"):
        direct, outside = _path_ref(vault, ref)
        if direct is not None:
            return JobRecord(path=direct, job=load_job(direct))
        if outside is not None:
            raise JobNotFoundError(
                f"`{ref}` 不在 vault 的 `02_Jobs/` 目录里，没有读取或修改它。",
                why="Landed 只读写 vault 里的岗位笔记，不会改动 vault 之外的文件。",
                fix="把笔记放进 `02_Jobs/`，或改用 job_id；运行 `landed vault list` 查看全部岗位。",
                details={"ref": ref, "path": str(outside)},
            )
    key = Path(ref).name.removesuffix(".md") if ("/" in ref or ref.endswith(".md")) else ref
    files = list(iter_job_files(vault))
    ids = _job_id_index(vault)
    matches = ids.get(key) or ids.get(key.casefold())
    if matches:
        if len(matches) > 1:
            raise VaultError(
                f"有 {len(matches)} 篇笔记使用同一个 job_id `{key}`。",
                why="、".join(f"`{p.name}`" for p in matches),
                fix="保留其中一篇，或把另一篇的 job_id 改成唯一值（例如加 `-2` 后缀），"
                "然后运行 `landed vault validate`。",
                details={"job_id": key, "paths": [str(p) for p in matches]},
            )
        return JobRecord(path=matches[0], job=load_job(matches[0]))
    by_stem = [p for p in files if p.stem == key] or [
        p for p in files if p.stem.casefold() == key.casefold()
    ]
    if by_stem:
        return JobRecord(path=by_stem[0], job=load_job(by_stem[0]))
    choices = {name.casefold(): name for name in [*ids, *(p.stem for p in files)]}
    suggestions = _suggest(key, choices)
    hint = (
        ("你是不是要找：" + "、".join(f"`{s}`" for s in suggestions) + "？") if suggestions else ""
    )
    raise JobNotFoundError(
        f"找不到岗位 `{ref}`。",
        why=f"`02_Jobs/` 的 {len(files)} 篇笔记里，没有 job_id、文件名或路径与它匹配。",
        fix=hint + "运行 `landed vault list` 查看全部岗位的 job_id。",
        details={"ref": ref, "suggestions": suggestions},
    )


# ── names and ids ───────────────────────────────────────────────────────────────────────────

_NAME_SEPARATORS = re.compile(r"[\\/|]")
_NAME_REMOVE = re.compile(r'[*?"<>:#^\[\],;\x00-\x1f\x7f]')


def _trim_bytes(text: str, limit: int) -> str:
    while text and len(text.encode("utf-8")) > limit:
        text = text[:-1]
    return text.rstrip("-.")


def filename_part(text: str, *, max_len: int = _PART_MAX) -> str:
    """One ``_``-separated part of a vault file name (INTERFACES §2.1).

    ``\\/:*?"<>|#^[]`` (and ``,`` ``;``, control characters) are removed — ``/ \\ |`` act as word
    separators — whitespace becomes ``-``, and the result is at most ``max_len`` characters.
    """
    text = unicodedata.normalize("NFC", str(text))
    text = _NAME_REMOVE.sub("", _NAME_SEPARATORS.sub(" ", text))
    text = re.sub(r"\s+", "-", text.strip())
    text = re.sub(r"-{2,}", "-", text).strip("-.")
    if len(text) > max_len:
        text = text[:max_len].rstrip("-.")
    return text or "Untitled"


def job_filename(day: date, company: str, role: str) -> str:
    """``<YYYY-MM-DD>_<Company>_<Role>.md`` (wikilink brackets and aliases dropped)."""
    company_part = filename_part(wikilink_target(company))
    role_part = filename_part(role)
    budget = _MAX_NAME_BYTES - len(f"{day.isoformat()}__.md")
    if len((company_part + role_part).encode("utf-8")) > budget:
        company_part = _trim_bytes(company_part, max(budget - len(role_part.encode()), budget // 2))
        role_part = _trim_bytes(role_part, budget - len(company_part.encode("utf-8")))
    return f"{day.isoformat()}_{company_part}_{role_part or 'Untitled'}.md"


def slugify(text: str, *, max_len: int | None = None) -> str:
    """Lower-case ASCII slug (``unicodedata`` NFKD); text without ASCII → 8-char sha1 slug.

    ``max_len`` cuts at a word boundary when possible.
    """
    ascii_text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    if not slug:
        digest = hashlib.sha1(str(text).strip().encode("utf-8"), usedforsecurity=False)
        slug = digest.hexdigest()[:8]
    if max_len is not None and len(slug) > max_len:
        head = slug[: max_len + 1]
        cut = head.rsplit("-", 1)[0] if "-" in head else ""
        slug = (cut if len(cut) >= max_len // 2 else slug[:max_len]).strip("-")
    return slug


def make_job_id(company: str, role: str, day: date, existing: Collection[str] = ()) -> str:
    """``<company-slug>-<role-slug ≤ 40>-<YYYYMMDD>``; ``-2``, ``-3`` … keep it unique."""
    base = (
        f"{slugify(wikilink_target(company), max_len=_SLUG_MAX)}-"
        f"{slugify(role, max_len=_SLUG_MAX)}-{day:%Y%m%d}"
    )
    taken = set(existing)
    if base not in taken:
        return base
    suffix = 2
    while f"{base}-{suffix}" in taken:
        suffix += 1
    return f"{base}-{suffix}"


def _numbered(name: str, number: int) -> str:
    """``name`` for copy 1, else ``<stem>-<number>.md`` with the stem trimmed to fit the budget."""
    if number == 1:
        return name
    suffix = f"-{number}"
    stem = _trim_bytes(name.removesuffix(".md"), _MAX_NAME_BYTES - len(suffix) - len(".md"))
    return f"{stem}{suffix}.md"


# ── creating and updating job notes ─────────────────────────────────────────────────────────


_HTML_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
# Bracket / parenthesis bodies allow one nesting level and never scan past the next bracket, so
# every pattern below stays linear-time on hostile input (100 KB of `[` or `![`).
_BRACKET_BODY = r"[^\[\]\n]*(?:\[[^\[\]\n]*\][^\[\]\n]*)*"
_PAREN_BODY = r"[^()\n]*(?:\([^()\n]*\)[^()\n]*)*"
_MD_IMAGE = re.compile(rf"!\[({_BRACKET_BODY})\]\({_PAREN_BODY}\)")  # ![alt](url)
# ![alt][ref] / ![alt][] / ![alt] / ![[embed]]
_MD_IMAGE_REF = re.compile(rf"!\[(\[?{_BRACKET_BODY})\](?:\[{_BRACKET_BODY}\])?")
_MD_LINK = re.compile(rf"\[({_BRACKET_BODY})\]\((?![ \t]*https?://){_PAREN_BODY}\)", re.IGNORECASE)
_MD_LINK_DEF = re.compile(
    r"^[ \t]*(?:>[ \t]?)*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?\[[^\]\n]+\]:[ \t]*<?([^\s>]*)>?.*$",
    re.MULTILINE,
)
_AUTOLINK = re.compile(r"<\s*([a-zA-Z][a-zA-Z0-9+.-]*):[^<>\s]*>")
_HTML_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>")
_FENCE_RUN = re.compile(r"~{3,}")
_URI_SCHEME = re.compile(r"(?<![\w+.-])(?!https?:)([A-Za-z][A-Za-z0-9+.-]*):(?=//)", re.IGNORECASE)
_SCRIPT_SCHEME = re.compile(r"\b(javascript|vbscript|data):", re.IGNORECASE)
_HTTP = re.compile(r"https?://", re.IGNORECASE)


def _keep_http_definition(match: re.Match[str]) -> str:
    return match.group(0) if _HTTP.match(match.group(1)) else ""


def _autolink(match: re.Match[str]) -> str:
    return match.group(0) if match.group(1).lower() in {"http", "https"} else ""


def neutralize_markdown(text: str) -> str:
    """Strip what could run, load or link something in Obsidian; keep the readable text.

    For untrusted text (job postings, e-mails, LLM output) that goes into a note:

    * HTML comments and tags are removed, images (inline, reference-style and ``![[embeds]]``)
      keep only their alt text (remote images are trackers);
    * links and link reference definitions to anything but ``http(s)`` lose their target, and
      other URI schemes (``obsidian://``, ``file://``, ``javascript:``) are defanged;
    * every backtick and every run of 3+ ``~`` is escaped, anywhere in a line: no code spans,
      no fences (Dataview ``dataviewjs`` / ``= …`` / ``$= …``), even after ``>`` or list markers;
    * ``[[`` (wikilinks / embeds), ``::`` (Dataview inline fields) and ``<%`` (Templater) are
      escaped.
    """
    text = _HTML_COMMENT.sub(" ", text)
    text = _MD_IMAGE.sub(lambda m: m.group(1), text)
    text = _MD_IMAGE_REF.sub(lambda m: m.group(1), text)
    text = _MD_LINK.sub(lambda m: m.group(1), text)
    text = _MD_LINK_DEF.sub(_keep_http_definition, text)
    text = _AUTOLINK.sub(_autolink, text)
    text = _HTML_TAG.sub("", text)
    text = text.replace("<%", "&lt;%")
    text = text.replace("`", "\\`").replace("[[", "\\[\\[").replace("::", ":\\:")
    text = _FENCE_RUN.sub(lambda m: "\\~" * len(m.group(0)), text)
    text = _URI_SCHEME.sub(r"\1\\:", text)
    return _SCRIPT_SCHEME.sub(r"\1\\:", text)


# ── untrusted one-line labels (cards, briefing lines, headings) ────────────────────────────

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
# A company name with one of these is shown as plain text in a job note's H1 instead of a raw
# ``[[link]]`` (the board switches to a Markdown link for the same characters).
_LINK_TARGET_RISKY = re.compile(r"[`%$={}<>~\\\x00-\x1f\x7f]|::")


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


def cli_path(path: Path) -> str:
    """``path`` as a suggested command types it: relative to the current folder when it is inside
    it, else absolute (``LANDED_VAULT_PATH`` may point anywhere); quoted for the shell when needed.
    """
    resolved = path.resolve()
    try:
        shown = resolved.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        shown = str(resolved)
    return shlex.quote(shown)


def shell_quote(value: str | Path) -> str:
    """``value`` single-quoted for a POSIX shell (also when it has spaces or quotes)."""
    return "'" + str(value).replace("'", "'\\''") + "'"


def has_control_characters(text: str) -> bool:
    """A control or format character (Unicode ``Cc`` / ``Cf``): a newline or tab would break a
    one-line command, a bidi control (U+202E) would reorder it. ``ui.escape_controls`` writes
    these out in the terminal (C0, DEL, C1 and the bidi controls are all ``Cc`` / ``Cf``)."""
    return any(unicodedata.category(char) in {"Cc", "Cf"} for char in text)


def code_span(command: str) -> str:
    """``command`` as an inline code span for a message, on a line of its own.

    The message renderer keeps a backtick span on one line; a command that itself holds a
    backtick (a file name, a note) is shown without the span instead, since its backtick would
    end the span early.
    """
    return command if "`" in command else f"`{command}`"


def safe_label(text: str, *, limit: int | None = None) -> str:
    """Untrusted text as one harmless line for a link alias, a card or a table cell.

    The result has no line break, no ``[`` / ``]`` / ``|`` (cannot close a wikilink or a table
    cell), no ``#`` tag, no ``^`` block id, no ``{`` (no Kanban ``@{date}``), no backtick or
    ``=`` (no Dataview inline query), no ``<`` / ``%`` (no HTML, Templater or ``%%`` comment) and no
    Tasks signifier emoji. :func:`neutralize_markdown` then defangs URI schemes, ``::`` and
    ``~~~`` runs. ``limit`` caps the length (``…`` at a word boundary).
    """
    plain = _INVISIBLE.sub("", single_line(str(text)))
    plain = _TASK_SIGNIFIERS.sub("", plain).translate(_LABEL_MAP).replace("::", "：")
    plain = " ".join(plain.split())
    if limit is not None:
        plain = _cut(plain, limit)
    return neutralize_markdown(plain)


def plain_label(text: str, *, limit: int | None = None) -> str:
    """Untrusted text as one plain line for a notification or the terminal.

    Line breaks, control / bidi characters and invisible marks are removed and whitespace
    collapsed. Nothing is escaped: notification channels and the terminal show text, not
    Markdown, so ``\\~`` or ``＃`` look-alikes would only be noise there. ``limit`` caps the
    length (``…`` at a word boundary).
    """
    plain = " ".join(_INVISIBLE.sub("", single_line(str(text))).split())
    return _cut(plain, limit) if limit is not None else plain


def _quote_jd(markdown: str) -> str:
    """The JD inside a folded ``> [!quote]- 原始 JD`` callout; *every* line is quoted.

    The text is neutralised first (:func:`neutralize_markdown`: no code, fences, embeds, trackers
    or non-http links). Lines that already start with ``>`` get another ``> `` too, so no JD
    line can ever reach column 0 and start a heading or code fence of its own.
    """
    text = markdown.replace("\r\n", "\n").replace("\r", "\n")
    text = neutralize_markdown(_MULTILINE_UNSAFE.sub(" ", text))
    text = _trim_blank_lines(text)
    if not text:
        return ""
    quoted = [f"> {line}".rstrip() if line.strip() else ">" for line in text.split("\n")]
    return "\n".join(["> [!quote]- 原始 JD", *quoted])


def job_heading(job: JobNote) -> str:
    """The text of a new job note's H1: ``<role> @ [[<Company>]]``, both parts neutralised.

    Role and company come from scraped postings (untrusted): the role and a link alias go
    through :func:`safe_label` (no ``[[`` / ``]]`` / ``|``, ``#tag``, backtick, ``$=``, ``<img>``,
    ``%%`` …). The link target is the cleaned company name (``clean_company_name`` already drops
    ``[]|#^`%<>``); a name that still holds a character with a meaning in Dataview, Templater or
    math (`` $ = { } ~ \\ ``) is written as plain neutralised text instead of a link (the
    frontmatter ``company`` keeps the link).
    """
    role = safe_label(job.role) or "—"
    company = job.company.strip()
    inner = company[2:-2] if company.startswith("[[") and company.endswith("]]") else company
    name = wikilink_target(company)
    alias = safe_label(inner.split("|", 1)[1]) if "|" in inner else ""
    if not name or _LINK_TARGET_RISKY.search(name):
        shown = alias or safe_label(name) or "—"
    else:
        shown = f"[[{name}|{alias}]]" if alias else f"[[{name}]]"
    return f"{role} @ {shown}"


def _render_sections(heading: str, sections: Sequence[tuple[str, str]]) -> str:
    """``heading`` must already be safe Markdown (see :func:`job_heading`, :func:`safe_label`)."""
    parts = ["\n", f"# {single_line(heading)}\n", "\n"]
    for position, (title, body) in enumerate(sections):
        parts.append(f"## {title}\n")
        parts.extend(_body_lines(_safe_markdown(body), followed=position + 1 < len(sections)))
    return "".join(parts)


def create_job_note(
    vault: VaultPaths,
    job: JobNote,
    *,
    diagnosis: str = "",
    jd_markdown: str = "",
    exist_ok: bool = False,
    today: date | None = None,
) -> Path:
    """Create ``02_Jobs/<date>_<Company>_<Role>.md`` for ``job`` and return its path.

    The body is ``# <role> @ [[<Company>]]`` (:func:`job_heading`: role and company are
    neutralised, so a scraped name cannot add a link, tag, HTML, comment or Dataview query) then
    匹配度诊断 (``diagnosis``) · 邮件与状态时间线 · 原始 JD 归档 (``jd_markdown``, every line quoted
    inside a folded ``[!quote]-`` callout). Both texts are untrusted: they cannot add H2 sections
    (see :func:`_safe_markdown`). Notes written before Stage 9 keep their H1 as it is.
    ``discovered_date`` defaults to today and dates the file name. The file is created
    exclusively: an existing note of the same name is never overwritten (the new one gets a
    ``-2`` … suffix), even when two runs race.

    Raises:
        VaultError: a note with the same ``job_id`` exists (unless ``exist_ok``: its path is
            returned and nothing is written), the vault is missing, or the file cannot be written.
    """
    _require_vault(vault)
    duplicates = _job_id_index(vault).get(job.job_id)
    if duplicates:
        if exist_ok:
            return duplicates[0]
        raise VaultError(
            f"岗位 `{job.job_id}` 已经存在，没有新建笔记。",
            why=f"`02_Jobs/{duplicates[0].name}` 使用了同一个 job_id。",
            fix=f"运行 `landed vault show {job.job_id}` 查看；如果是另一个岗位，"
            "换一个 job_id（`make_job_id` 会自动加 `-2` 后缀）。",
            details={"job_id": job.job_id, "path": str(duplicates[0])},
        )
    if job.discovered_date is None:
        job = job.model_copy(update={"discovered_date": today or config_today()})
    if job.cssclasses is None:  # Obsidian note styles, as the briefing and prep docs have
        job = job.model_copy(update={"cssclasses": list(NOTE_CSSCLASSES)})
    day = job.discovered_date or (today or config_today())
    name = job_filename(day, job.company, job.role)
    content = _render_sections(
        job_heading(job),
        [
            (SECTION_DIAGNOSIS, diagnosis),
            (SECTION_TIMELINE, ""),
            (SECTION_JD, _quote_jd(jd_markdown)),
        ],
    )
    text = render_note(Note(path=vault.jobs / name, metadata=job.to_frontmatter(), content=content))
    for number in range(1, _MAX_COPIES + 1):
        path = vault.jobs / _numbered(name, number)
        try:
            create_new_text(path, text)
        except FileExistsError:
            continue
        return path
    raise VaultError(
        f"`02_Jobs/` 里已经有 {_MAX_COPIES} 篇同名笔记 `{name}`，没有新建。",
        why="同一天、同一公司、同一岗位的笔记太多，编号用完了。",
        fix="运行 `landed vault list` 检查是否有重复导入，删除多余的笔记后重试。",
        details={"name": name},
    )


def _revalidate(job: JobNote, fields: Mapping[str, Any], path: Path) -> JobNote:
    try:
        return JobNote.model_validate({**job.to_frontmatter(), **fields})
    except ValidationError as exc:
        raise _schema_error(path, _issues_from_validation(exc, path, "job"), "job") from None


def _apply_fields(note: Note, updated: JobNote, keys: Iterable[str]) -> bool:
    """Copy ``keys`` from ``updated`` into ``note.metadata`` (order kept); True if any changed."""
    frontmatter = updated.to_frontmatter()
    changed = False
    for key in keys:
        value = frontmatter[key]
        if key not in note.metadata or not _same(plain_value(note.metadata[key]), value):
            note.metadata[key] = value
            changed = True
    return changed


def update_job(vault: VaultPaths, ref: str, **fields: Any) -> JobRecord:
    """Update frontmatter ``fields`` of a job note (validated; other keys and order untouched).

    Unknown keys are allowed (kept as extras); new keys are appended. Nothing is written when no
    value changes.

    Raises:
        SchemaValidationError: a new value is invalid (the note is not modified).
    """
    record = find_job(vault, ref)
    note = read_note(record.path)
    updated = _revalidate(_job_from_note(note), fields, note.path)
    if _apply_fields(note, updated, fields):
        write_note(note)
    return JobRecord(path=note.path, job=updated)


def _coerce_status(value: JobStatus | str) -> JobStatus:
    folded = str(value).strip().casefold()
    for member in JobStatus:
        if member.value.casefold() == folded:
            return member
    raise InvalidTransitionError(
        f"`{value}` 不是有效的岗位状态。",
        why=f"可用的状态：{_STATUS_CHOICES}",
        fix="从上面的状态里选一个，写成 `landed vault set-status <job_id> <状态>`"
        "（例如把 <状态> 换成 Applied）。",
        details={"to": str(value), "allowed": [s.value for s in JobStatus]},
    )


def _transition_error(
    err: InvalidTransitionError,
    job: JobNote,
    path: Path,
    *,
    note: str = "",
    day: date | None = None,
    extra: Mapping[str, Any] | None = None,
) -> InvalidTransitionError:
    """The state machine's error for this note: two example commands, each on its own line.

    The commands repeat the ``--date``, ``--note`` and ``--deadline`` / ``--deadline-label``
    (from ``extra``) that were given (quoted), so the forced one can be run as it is. A note or
    label that cannot sit in a one-line code span (a backtick, a control character) is left out
    of the commands and named in a last line instead: a placeholder such as ``--note "…"`` would
    be pasted and saved as the note.
    """
    current, target = err.details.get("from", ""), err.details.get("to", "")
    allowed = list(err.details.get("allowed", []))
    command = f"landed vault set-status {job.job_id}"
    given = dict(extra or {})
    options = f" --date {day.isoformat()}" if day is not None else ""
    deadline, label = given.get("next_deadline"), str(given.get("next_deadline_label") or "")
    # a backtick would end the code span early, a control character break or reorder the line
    note_hidden = bool(note) and ("`" in note or has_control_characters(note))
    label_hidden = bool(label) and ("`" in label or has_control_characters(label))
    if note and not note_hidden:
        options += f" --note {shell_quote(note)}"
    if isinstance(deadline, date):
        options += f" --deadline {deadline.isoformat()}"
        if label and not label_hidden:
            options += f" --deadline-label {shell_quote(label)}"
    forced = (
        f"确实要改成 {target}（例如手动纠错）时加上 `--force`，"
        f"时间线会注明「{MANUAL_OVERRIDE}」：\n"
        f"{code_span(f'{command} {target} --force{options}')}"
    )
    fix = (
        f"改成上面列出的状态之一，例如：\n{code_span(f'{command} {allowed[0]}{options}')}\n{forced}"
        if allowed
        else f"这是终态，一般不需要再改。{forced}"
    )
    if note_hidden:
        fix += "\n备注里有反引号或控制字符，没有放进上面的命令：需要时自己加上 --note。"
    if label_hidden:
        fix += (
            "\n截止说明里有反引号或控制字符，没有放进上面的命令：需要时自己加上 --deadline-label。"
        )
    return InvalidTransitionError(
        err.what.rstrip("。") + "，笔记没有做任何修改。",
        why=err.why,
        fix=fix,
        title=f"无法修改「{job.company_name} · {job.role}」的状态",
        details={
            **err.details,
            "from": current,
            "to": target,
            "job_id": job.job_id,
            "path": str(path),
        },
    )


def _backdated(day: date) -> datetime:
    """Noon of ``day`` in LANDED_TIMEZONE: the history time of a back-dated status change.

    Noon, not midnight, so the change stays on that calendar day when shown in UTC or in any
    time zone within ±12 h of LANDED_TIMEZONE.
    """
    return datetime.combine(day, time(12), tzinfo=get_settings().tz)


def set_status(
    vault: VaultPaths,
    ref: str,
    new_status: JobStatus | str,
    *,
    note: str = "",
    day: date | None = None,
    source: str = "manual",
    force: bool = False,
    history: StatusHistorySink | None = None,
    extra: Mapping[str, Any] | None = None,
) -> JobRecord:
    """Move a job to ``new_status`` (state machine checked) and record it in the timeline.

    Writes ``status`` (+ ``applied_date`` = ``day`` when entering Applied and it is empty, + the
    ``extra`` frontmatter fields, e.g. ``next_deadline``) and the timeline entry
    ``状态 Old → New（note）`` — ``状态 Old → New（note；手动改，跳过了状态检查）``
    (:data:`~landed_agent.state_machine.MANUAL_OVERRIDE`) when ``force`` pushed through an
    otherwise illegal transition — in one atomic write, then calls
    ``history.record_status``. The same status is a no-op: nothing is written or recorded
    (``extra`` included: :func:`update_job` writes fields alone).
    ``note`` is passed through :func:`safe_label` for the timeline (one line, no HTML, Dataview,
    Templater or wikilink syntax); the history row keeps the text as given.

    ``day`` (default: today in LANDED_TIMEZONE) dates the timeline entry. The history row gets
    ``at=None`` ("now") for today, and noon of ``day`` in LANDED_TIMEZONE for a back-dated change,
    so ``--date`` backfills land on the right day in the history too.

    Raises:
        InvalidTransitionError: illegal transition without ``force`` (``fix`` lists the allowed
            targets and mentions ``--force``).
    """
    record = find_job(vault, ref)
    doc = read_note(record.path)
    job = _job_from_note(doc)
    current, target = job.status, _coerce_status(new_status)
    if current == target:
        return JobRecord(path=doc.path, job=job)
    try:
        check_transition(current, target, force=force)
    except InvalidTransitionError as err:
        raise _transition_error(err, job, doc.path, note=note, day=day, extra=extra) from None
    overridden = not can_transition(current, target)
    today = config_today()
    when = day or today
    at = None if when == today else _backdated(when)
    fields: dict[str, Any] = {**(extra or {}), "status": target.value}
    if target is JobStatus.APPLIED and job.applied_date is None:
        fields["applied_date"] = when
    updated = _revalidate(job, fields, doc.path)
    _apply_fields(doc, updated, fields)
    text = f"状态 {current.value} → {target.value}"
    shown_note = safe_label(note)  # typed or copied text: no HTML, Dataview or wikilink syntax
    remarks = [part for part in (shown_note, MANUAL_OVERRIDE if overridden else "") if part]
    if remarks:
        text += f"（{'；'.join(remarks)}）"
    content = _insert_timeline(doc.content, TimelineEntry(day=when, text=text))
    if content is not None:
        doc.content = content
    write_note(doc)
    if history is not None:
        history_note = "；".join(
            part for part in (note.strip(), MANUAL_OVERRIDE if overridden else "") if part
        )
        try:
            history.record_status(
                updated.job_id,
                current.value,
                target.value,
                note=history_note,
                source=source,
                at=at,
            )
        except Exception as exc:  # the note is already correct; say so instead of crashing
            raise LandedError(
                f"状态已改为 {target.value} 并写入笔记，但本地状态历史没有记录成功。",
                why=f"{type(exc).__name__}: {exc}",
                fix="笔记是准确的，不需要重试；检查 LANDED_DB_PATH 指向的数据库是否存在且可写"
                "（状态历史只用于统计，之后可以重建）。",
                code="status_history_failed",
                title="状态历史没有记录",
                details={"job_id": updated.job_id, "from": current.value, "to": target.value},
            ) from exc
    logger.info("Status %s: %s -> %s", updated.job_id, current.value, target.value)
    return JobRecord(path=doc.path, job=updated)


# ── validation ──────────────────────────────────────────────────────────────────────────────


def _company_issues(note: Note) -> list[ValidationIssue]:
    if note.raw_frontmatter is None:
        return [
            ValidationIssue(
                path=note.path,
                field="frontmatter",
                message="没有 frontmatter（文件开头的 `---` 属性块）",
                fix="从 `03_Companies/_Company_Template.md` 复制 frontmatter 到文件开头并填好",
            )
        ]
    try:
        CompanyNote.model_validate(note.metadata)
    except ValidationError as exc:
        return _issues_from_validation(exc, note.path, "company")
    return []


def _read_issue(path: Path, err: SchemaValidationError | VaultError) -> list[ValidationIssue]:
    details = err.details.get("errors")
    if isinstance(details, list) and details:
        return [ValidationIssue.model_validate(item) for item in details]
    field = str(err.details.get("field", "file"))
    return [
        ValidationIssue(
            path=path, field=field, message=f"{err.what} {err.why}".strip(), fix=err.fix
        )
    ]


def validate_vault(vault: VaultPaths) -> ValidationReport:
    """Check every job note and company note (templates ``_*.md`` skipped).

    Errors: unreadable files, invalid YAML, schema violations, duplicate ``job_id``. Warnings: a
    job's ``company`` is not a wikilink, its ``03_Companies/<Name>.md`` is missing, or standard
    body sections are missing. Every issue has a Chinese ``fix``.
    """
    _require_vault(vault)
    errors: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []
    checked = 0
    company_files = {p.stem.casefold() for p in _iter_notes(vault.companies)}
    ids: dict[str, list[Path]] = {}
    for path in iter_job_files(vault):
        checked += 1
        try:
            note = read_note(path)
        except (SchemaValidationError, VaultError) as err:
            errors.extend(_read_issue(path, err))
            continue
        job, issues = _job_issues(note)
        errors.extend(issues)
        if job is None:
            continue
        ids.setdefault(job.job_id, []).append(path)
        warnings.extend(_job_warnings(note, job, company_files))
    for job_id, paths in ids.items():
        if len(paths) > 1:
            names = "、".join(f"`{p.name}`" for p in paths)
            errors.extend(
                ValidationIssue(
                    path=p,
                    field="job_id",
                    message=f"job_id `{job_id}` 重复：{names}",
                    fix="给其中一篇换一个唯一的 job_id（例如加 `-2` 后缀）",
                )
                for p in paths
            )
    for path in _iter_notes(vault.companies):
        checked += 1
        try:
            errors.extend(_company_issues(read_note(path)))
        except (SchemaValidationError, VaultError) as err:
            errors.extend(_read_issue(path, err))
    return ValidationReport(ok=not errors, checked=checked, errors=errors, warnings=warnings)


def _job_warnings(note: Note, job: JobNote, company_files: set[str]) -> list[ValidationIssue]:
    warnings: list[ValidationIssue] = []
    raw_company = str(note.metadata.get("company", "")).strip()
    name = job.company_name
    if not (raw_company.startswith("[[") and raw_company.endswith("]]")):
        warnings.append(
            ValidationIssue(
                path=note.path,
                field="company",
                message=f"`company` 不是 wikilink（当前值：`{_short(raw_company)}`）",
                fix=f'写成 `company: "[[{name}]]"`，Dataview 才能把岗位关联到公司页',
            )
        )
    if name.casefold() not in company_files:
        warnings.append(
            ValidationIssue(
                path=note.path,
                field="company",
                message=f"公司页 `03_Companies/{name}.md` 不存在",
                fix=f"复制 `03_Companies/_Company_Template.md` 为 `{name}.md` 并填好；"
                "`landed vault new-job` 会自动创建",
            )
        )
    missing = [title for title in JOB_SECTIONS if get_section(note.content, title) is None]
    if missing:
        warnings.append(
            ValidationIssue(
                path=note.path,
                field="body",
                message="缺少章节：" + "、".join(f"`## {title}`" for title in missing),
                fix="在正文中按顺序加上 H2 标题：" + " → ".join(JOB_SECTIONS),
            )
        )
    return warnings


# ── company notes ───────────────────────────────────────────────────────────────────────────


def _company_path(vault: VaultPaths, stem: str) -> Path:
    """``03_Companies/<stem>.md``; an existing note whose name differs only in case wins."""
    for existing in _iter_notes(vault.companies):
        if existing.stem.casefold() == stem.casefold():
            return existing
    return vault.companies / f"{stem}.md"


def _norm_domains(domains: Iterable[str]) -> list[str]:
    result: list[str] = []
    for domain in domains:
        cleaned = str(domain).strip().lower()
        if cleaned and cleaned not in result:
            result.append(cleaned)
    return result


def _company_body(name: str, *, overview: str = "", job_id: str | None = None) -> str:
    """The §2.7 body; with ``job_id`` the empty sections say how to fill them (``/prep``).

    The H1 is the company name through :func:`safe_label` (it may come from a scraped posting).
    """
    hint = f"暂无，运行 `/prep {single_line(job_id)}` 补充。" if job_id else ""
    return _render_sections(
        safe_label(name) or "—",
        [
            (COMPANY_SECTIONS[0], overview or hint),
            (COMPANY_SECTIONS[1], COMPANY_JOBS_QUERY),
            (COMPANY_SECTIONS[2], hint),
            (COMPANY_SECTIONS[3], hint),
        ],
    )


def ensure_company_note(
    vault: VaultPaths,
    name: str,
    *,
    domains: Collection[str] = (),
    careers_url: str | None = None,
    ats: str | None = None,
    overview: str = "",
    job_id: str | None = None,
) -> Path:
    """Return ``03_Companies/<Name>.md``, creating it (INTERFACES §2.7 shape) when missing.

    ``overview`` (Markdown, treated as untrusted) seeds 概览 and ``job_id`` puts a
    "run ``/prep <job_id>``" hint into the empty sections — both only when the note is created.

    ``<Name>`` is :func:`~landed_agent.schemas.clean_company_name` of ``name`` — the same value
    :class:`~landed_agent.schemas.JobNote` puts in its ``company`` wikilink, so the link always
    resolves. For an existing note, new ``domains`` are merged in (lower-cased, de-duplicated,
    order kept) and empty ``careers_url`` / ``ats`` are filled; nothing the user wrote is
    overwritten. When there is nothing to merge, an existing note is not even read (a broken
    company note never blocks ``new-job``; ``landed vault validate`` reports it).

    Raises:
        VaultError: the name is empty / unusable, or the note cannot be written.
        SchemaValidationError: there is something to merge but the existing note is invalid.
    """
    _require_vault(vault)
    company = clean_company_name(wikilink_target(single_line(name)))
    if not company:
        raise VaultError(
            "公司名为空，无法创建公司页。",
            why=f"`{_short(name)}` 去掉文件名里不能用的字符后什么也没剩下。",
            fix="传入真实的公司名，例如 `Tailspin Payments`。",
            details={"name": str(name)},
        )
    path = _company_path(vault, company)
    new_domains = _norm_domains(domains)
    updates = {
        key: single_line(value)
        for key, value in (("careers_url", careers_url), ("ats", ats))
        if value and single_line(value)
    }
    if not path.exists():
        fields: dict[str, Any] = {"careers_url": None, "ats": "other", **updates}
        model = CompanyNote(
            name=company, domains=new_domains, cssclasses=list(NOTE_CSSCLASSES), **fields
        )
        note = Note(
            path=path,
            metadata=plain_value(model.model_dump()),
            content=_company_body(company, overview=overview, job_id=job_id),
        )
        try:
            create_new_text(path, render_note(note))
        except FileExistsError:  # created by a concurrent run a moment ago: merge into theirs
            pass
        else:
            return path
    if new_domains or updates:
        _merge_company(path, new_domains, updates)
    return path


def _merge_company(path: Path, new_domains: list[str], updates: Mapping[str, str]) -> None:
    note = read_note(path)
    current = note.metadata.get("domains") or []
    current_list = [current] if isinstance(current, str) else list(current)
    known = {str(d).strip().lower() for d in current_list}
    additions = [d for d in new_domains if d not in known]
    changed = False
    if additions:
        note.metadata["domains"] = [*current_list, *additions]
        changed = True
    for key, value in updates.items():
        if not note.metadata.get(key):
            note.metadata[key] = value
            changed = True
    if changed:
        write_note(note)


# ── Landed-managed blocks inside a section (Stage 6: company-note intel / STAR mapping) ──────

_BLOCK_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
# The hint `ensure_company_note` writes into empty company sections (see `_company_body`).
_PREP_HINT = re.compile(r"^暂无，运行 `/prep [^`\n]*` 补充。$")


def section_block_markers(block_id: str) -> tuple[str, str]:
    """``(start, end)`` marker lines of a managed block: ``%% landed:<id> start %%`` / ``end``.

    The markers are Obsidian comments, so they are invisible in reading view.

    Raises:
        ValueError: ``block_id`` is not lower-case ``a-z0-9-`` (≤ 40 characters).
    """
    if not _BLOCK_ID.match(block_id):
        msg = f"invalid block id {block_id!r}"
        raise ValueError(msg)
    return f"%% landed:{block_id} start %%", f"%% landed:{block_id} end %%"


def _block_span(
    lines: Sequence[str], start: int, end: int, markers: tuple[str, str]
) -> tuple[int, int] | None:
    """``(start marker index, end marker index)`` inside ``lines[start:end]`` (outside fences).

    An end marker pairs with the nearest start marker before it, so a stray start marker (a
    block whose end was deleted) is skipped instead of swallowing the text after it.
    """
    hidden, _ = _fence_scan(lines, start)
    begin: int | None = None
    for index in range(start, end):
        if index in hidden:
            continue
        text = lines[index].strip()
        if text == markers[0]:
            begin = index
        elif begin is not None and text == markers[1]:
            return begin, index
    return None


_ANY_BLOCK_MARKER = re.compile(r"^\s*%%\s*landed:")


def _defuse_markers(body: str) -> str:
    """Escape lines of untrusted block text that look like block markers (``%% landed:…``)."""
    return "\n".join(
        line.replace("%%", "\\%\\%") if _ANY_BLOCK_MARKER.match(line) else line
        for line in body.split("\n")
    )


def set_section_block(content: str, title: str, block_id: str, markdown: str) -> str:
    """Return ``content`` with block ``block_id`` of H2 ``title`` set to ``markdown`` (pure).

    The block is the lines between :func:`section_block_markers`; only they are replaced, so the
    user's own text in the section (above or below the block) and every other section stay byte
    for byte. Without a block, one is appended at the end of the section after a blank line, and
    the ``暂无，运行 `/prep …` 补充。`` placeholder of :func:`ensure_company_note` is dropped.
    A missing section is created at its canonical position (see :func:`set_section`).
    ``markdown`` is untrusted: it cannot add or hide H2 sections, and lines in it that look like
    block markers are escaped. A start marker without an end marker is not a block (it is left
    alone and a new block is appended); an end marker pairs with the nearest start before it.

    Raises:
        ValueError: invalid ``block_id``.
    """
    markers = section_block_markers(block_id)
    body = _defuse_markers(_safe_markdown(markdown))
    inner = [line + "\n" for line in body.split("\n")] if body else []
    title = single_line(title).strip()
    lines = _split_lines(content)
    span = _find_section(lines, title)
    if span is None:
        block_text = "\n".join([markers[0], *(body.split("\n") if body else []), markers[1]])
        return set_section(content, title, block_text)
    heading, start, end = span
    _ensure_newline(lines, heading)
    found = _block_span(lines, start, end, markers)
    if found is not None:
        begin, stop = found
        lines[begin + 1 : stop] = inner
        return "".join(lines)
    kept = [line for line in lines[start:end] if not _PREP_HINT.match(line.strip())]
    while kept and not kept[-1].strip():
        kept.pop()
    if kept:
        kept[-1] = kept[-1] if kept[-1].endswith("\n") else kept[-1] + "\n"
        kept.append("\n")
    block = [markers[0] + "\n", *inner, markers[1] + "\n"]
    lines[start:end] = kept + block + (["\n"] if end < len(lines) else [])
    return "".join(lines)


def replace_section_block(path: Path, title: str, block_id: str, markdown: str) -> bool:
    """Set managed block ``block_id`` of section ``title`` in the note at ``path`` (atomic write).

    Returns False when nothing changed (no write). See :func:`set_section_block`.
    """
    note = read_note(path)
    updated = set_section_block(note.content, title, block_id, markdown)
    if _same_content(note.content, updated):
        return False
    note.content = updated
    write_note(note)
    return True
