"""Regenerate the example briefing and render a static preview of the example vault (dev tool).

Usage::

    uv run python scripts/obsidian_preview.py example   # vault_template: example briefing + board
    uv run python scripts/obsidian_preview.py render    # docs/assets/obsidian_*_{light,dark}.png
    uv run python scripts/obsidian_preview.py           # both, in that order

``example`` runs the real morning brief (:func:`landed_agent.briefing.run_morning_brief`) on a
temporary copy of ``vault_template``. The Gmail and scout reports and the LLM ledger are
fictional; Excel, the board and the briefing come from the real code; nothing is sent. The
briefing and the board are then copied back into ``vault_template``.

``render`` is a *static preview*, not Obsidian. It renders the dashboard, the board and the
briefing of ``vault_template`` to HTML with ``landed.css`` and runs the dashboard's real
DataviewJS blocks against a small stand-in for the Dataview API (page data computed here from
the notes). Obsidian's own theme, Dataview, Tasks and Kanban are approximated, so every image
carries the banner 「静态预览（非 Obsidian 实际截图）」. Colours come only from ``landed.css`` and
the CSS system colours ``Canvas`` / ``CanvasText`` (DESIGN_SYSTEM: no other colour values).
Nothing here touches the network: the pages are loaded with ``set_content``.
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml
from markdown_it import MarkdownIt

REPO = Path(__file__).resolve().parents[1]
TEMPLATE = REPO / "vault_template"
ASSETS = REPO / "docs" / "assets"
CSS_SNIPPET = TEMPLATE / ".obsidian" / "snippets" / "landed.css"
DASHBOARD = "00_Dashboard/🎯 求职总控台.md"
BOARD = "00_Dashboard/📋 投递进度看板.md"
TODAY = date(2026, 12, 19)
NOW = (2026, 12, 19, 8, 2)
BRIEFING = f"05_Daily_Briefings/{TODAY.isoformat()}_Briefing.md"
FABRIKAM = "fabrikam-ai-senior-software-engineer-ml-platform-20261208"
EXAMPLE_NOTE = "这是一篇示例晨报，所有公司、岗位和数字都是虚构的。"
BANNER = "静态预览（非 Obsidian 实际截图）"
# Fictional spend: yesterday $0.04 (2 scoring calls + 1 e-mail), December so far $1.37.
LEDGER = (
    (date(2026, 12, 18), "scout_scoring", 0.015),
    (date(2026, 12, 18), "scout_scoring", 0.015),
    (date(2026, 12, 18), "email_classify", 0.01),
    (date(2026, 12, 10), "scout_scoring", 0.72),
    (date(2026, 12, 2), "resume_tailor", 0.61),
)
NOTE_WIDTH = 960
BOARD_WIDTH = 2400  # 8 open lanes (info lane included) + 2 collapsed


# ── example: regenerate the example briefing with the real builder ──────────────────────────


def _isolate(root: Path) -> None:
    """Point the settings at a scratch copy; drop every variable `.env.example` knows."""
    names = re.findall(
        r"^\s*#?\s*([A-Z][A-Z0-9_]*)\s*=",
        (REPO / ".env.example").read_text(encoding="utf-8"),
        flags=re.MULTILINE,
    )
    for name in {*names, "LANDED_HEADLESS", "LANDED_THEME"}:
        os.environ.pop(name, None)
    empty = root / "empty.env"
    empty.write_text("", encoding="utf-8")
    os.environ.update(
        {
            "LANDED_VAULT_PATH": str(root / "vault"),
            "LANDED_DB_PATH": str(root / "landed.db"),
            "LANDED_ENV_FILE": str(empty),
            "LANDED_HOME": str(root / "home"),
            "NOTIFY_CHANNELS": "",
        }
    )


def example() -> None:
    """Rewrite the example briefing (and the board) of ``vault_template`` with the real code."""
    # Lazy imports (noqa: PLC0415): `render` must work without them; the settings are read only
    # after `_isolate` below, through `reset_settings_cache()` + `get_settings()`.
    from landed_agent import briefing, search_client  # noqa: PLC0415
    from landed_agent.config import get_settings, reset_settings_cache  # noqa: PLC0415
    from landed_agent.email_sync import JobUpdate, SyncReport  # noqa: PLC0415
    from landed_agent.llm import UsageLedger  # noqa: PLC0415
    from landed_agent.prep_builder import PrepReport  # noqa: PLC0415
    from landed_agent.schemas import JobStatus  # noqa: PLC0415
    from landed_agent.scout import ScoutReport  # noqa: PLC0415

    with tempfile.TemporaryDirectory(prefix="landed-example-") as scratch:
        root = Path(scratch)
        shutil.copytree(TEMPLATE, root / "vault")
        _isolate(root)
        reset_settings_cache()
        settings = get_settings()
        ledger = UsageLedger(settings.db_path)
        for day, purpose, cost in LEDGER:
            ledger.record(
                model="gpt-4o-mini",
                purpose=purpose,
                prompt_tokens=1200,
                completion_tokens=300,
                cost_usd=cost,
                day=day,
            )

        def gmail(_settings: Any, _day: date, dry_run: bool) -> SyncReport:
            update = JobUpdate(
                job_id=FABRIKAM,
                company="Fabrikam AI",
                role="Senior Software Engineer, ML Platform",
                from_status=JobStatus.APPLIED,
                to_status=JobStatus.SCREEN,
                changed=True,
                deadline=date(2026, 12, 22),
                deadline_label="电话面试",
                summary="招聘官邮件确认电话面试",
                stage="Screen",
                invite_date=date(2026, 12, 22),
            )
            return SyncReport(scanned=9, jobs=[update], new_interviews=[FABRIKAM], dry_run=dry_run)

        def scout(_settings: Any, _day: date, dry_run: bool) -> ScoutReport:
            tiers = {"A": 0, "B": 0, "C": 0, "Skip": 2}
            return ScoutReport(fetched=14, new=2, scored=2, by_tier=tiers, dry_run=dry_run)

        def prep(
            _settings: Any, ref: str, stage: str | None, when: date | None, _day: date
        ) -> PrepReport:
            # The real first call of a heuristic prep run: no search key → MissingCredentialError
            # (its fix names this job: `/prep <job_id> --stage … --date …`).
            search_client.get_search_client(settings, job_id=ref, stage=stage, interview_date=when)
            raise RuntimeError("TAVILY_API_KEY / EXA_API_KEY must be unset for the example")

        moment = datetime(*NOW, tzinfo=settings.tz)
        result = briefing.run_morning_brief(
            settings,
            notify=False,
            today=TODAY,
            now=moment,
            runners=briefing.BriefRunners(gmail=gmail, scout=scout, prep=prep),
        )
        path = result.briefing.path
        text = path.read_text(encoding="utf-8")
        hint = "（在这里写今天的计划和想法"
        if hint not in text:
            raise SystemExit("the briefing has no 我的笔记 hint: did briefing.py change?")
        if EXAMPLE_NOTE not in text:  # 我的笔记 is kept: a second run must not add it again
            path.write_text(text.replace(hint, f"{EXAMPLE_NOTE}\n\n{hint}", 1), encoding="utf-8")
        again = briefing.build_briefing(settings, today=TODAY, steps=result.steps, now=moment)
        if again.backup_path is not None or EXAMPLE_NOTE not in again.markdown:
            raise SystemExit("rebuilding the example briefing did not keep 我的笔记")
        for rel in (BRIEFING, BOARD):
            shutil.copyfile(root / "vault" / rel, TEMPLATE / rel)
            print(f"✓ 已更新 vault_template/{rel}")
        for step in result.steps:
            print(f"  {step.status:<9} {step.label}：{step.summary}")


# ── render: notes → HTML ────────────────────────────────────────────────────────────────────

_FENCE = re.compile(r"^(?:\s*>)*\s*(`{3,}|~{3,})")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_LIST_ITEM = re.compile(r"^\s*[-*+] (?:\[(.)\] )?(.*)$")
_OPEN_TASK = re.compile(r"^\s*(?:>\s*)*[-*+] \[ \] (.*)$")
_DUE = re.compile(r"📅\s*(\d{4}-\d{2}-\d{2})")
_WIKILINK = re.compile(r"(!?)\[\[([^\[\]\n]+?)\]\]")
_CODE_SPAN = re.compile(r"(`+)(.+?)\1")
_LINK_VALUE = re.compile(r"^\[\[([^\[\]|]+?)(?:\|([^\[\]]*))?\]\]$")
_BLOCKQUOTE = re.compile(r"<blockquote>\n|</blockquote>\n?")
_CALLOUT_HEAD = re.compile(r"<p>\[!([A-Za-z-]+)\]([+-]?)[ \t]*(.*?)(<br />\n|</p>\n)", re.DOTALL)
_TASK_LI = re.compile(r"<li>(<p>)?\[([ xX])\] ")
_DVJS = re.compile(r'<pre><code class="language-dataviewjs">(.*?)</code></pre>', re.DOTALL)
_TASKS = re.compile(r'<pre><code class="language-tasks">(.*?)</code></pre>', re.DOTALL)
_MD_PUNCT = frozenset("*_`[]~\\<>&|!#")
CALLOUT_ICONS = {
    "info": "ⓘ",
    "todo": "☑",
    "summary": "☰",
    "warning": "⚠",
    "question": "?",
    "danger": "ϟ",
    "success": "✓",
}
_MARKDOWN = MarkdownIt("commonmark", {"breaks": True, "html": True}).enable(
    ["table", "strikethrough"]
)


@dataclass
class VaultFile:
    """One Markdown note of the example vault."""

    rel: str
    text: str
    meta: dict[str, Any]
    body: str
    body_offset: int  # line number of the first body line


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str, int]:
    if not text.startswith("---\n"):
        return {}, text, 0
    end = text.find("\n---\n", 3)
    if end < 0:
        return {}, text, 0
    loaded = yaml.safe_load(text[4:end]) or {}
    meta = loaded if isinstance(loaded, dict) else {}
    head = text[: end + 5]
    return meta, text[end + 5 :], head.count("\n")


def load_vault(root: Path) -> list[VaultFile]:
    """Every note outside dot-folders, sorted by vault-relative path."""
    files = []
    for path in sorted(root.rglob("*.md")):
        rel = path.relative_to(root).as_posix()
        if any(part.startswith(".") for part in rel.split("/")):
            continue
        text = path.read_text(encoding="utf-8")
        meta, body, offset = _split_frontmatter(text)
        files.append(VaultFile(rel, text, meta, body, offset))
    return files


def _outside_fences(lines: list[str]) -> Iterator[tuple[int, str]]:
    fence: str | None = None
    for number, line in enumerate(lines):
        found = _FENCE.match(line)
        if found:
            marker = found.group(1)
            if fence is None:
                fence = marker[0] * 3
            elif marker.startswith(fence):
                fence = None
            continue
        if fence is None:
            yield number, line


def _resolver(files: list[VaultFile]) -> dict[str, str]:
    """Link target (file name or path, without `.md`) → vault-relative path."""
    found: dict[str, str] = {}
    for item in files:
        stem = item.rel.removesuffix(".md")
        found.setdefault(stem.rsplit("/", 1)[-1], item.rel)
        found[stem] = item.rel
    return found


def _value(value: Any, links: dict[str, str]) -> Any:
    """Frontmatter value → JSON for the Dataview stand-in (dates and links tagged)."""
    if isinstance(value, datetime | date):
        return {"$date": value.isoformat()}
    if isinstance(value, str):
        link = _LINK_VALUE.match(value.strip())
        if link:
            target = link.group(1).strip()
            return {"$link": links.get(target, f"{target}.md"), "display": link.group(2)}
        return value
    if isinstance(value, list):
        return [_value(v, links) for v in value]
    if isinstance(value, dict):
        return {str(k): _value(v, links) for k, v in value.items()}
    return value


def page_data(files: list[VaultFile]) -> list[dict[str, Any]]:
    """What ``dv.pages()`` sees: frontmatter fields plus ``file.path / name / folder / lists``."""
    links = _resolver(files)
    pages = []
    for item in files:
        lines = item.text.splitlines()
        heading: str | None = None
        lists = []
        for number, line in _outside_fences(lines):
            if number < item.body_offset:
                continue
            found = _HEADING.match(line)
            if found:
                heading = found.group(2)
                continue
            entry = _LIST_ITEM.match(line)
            if entry:
                lists.append(
                    {
                        "text": entry.group(2),
                        "line": number,
                        "task": entry.group(1) is not None,
                        "section": {"subpath": heading} if heading else None,
                    }
                )
        folder, _, name = item.rel.rpartition("/")
        pages.append(
            {
                "path": item.rel,
                "name": name.removesuffix(".md"),
                "folder": folder,
                "fields": _value(item.meta, links),
                "lists": lists,
            }
        )
    return pages


def _inline_safe(text: str) -> str:
    """Escape text so markdown-it shows it literally (entities are never markup)."""
    return "".join(f"&#{ord(c)};" if c in _MD_PUNCT else c for c in text)


def _wikilink_html(match: re.Match[str], links: dict[str, str]) -> str:
    """``[[target|label]]`` (``\\|`` inside tables) → an internal-link anchor showing ``label``."""
    target, *label = re.split(r"\\?\|", match.group(2), maxsplit=1)
    path = links.get(target.split("#", 1)[0].strip(), "")
    css = "internal-link" if path else "internal-link is-unresolved"
    shown = _inline_safe(label[0] if label else target)
    return f'<a class="{css}" data-href="{html.escape(target)}" href="#">{shown}</a>'


def _convert_links(line: str, links: dict[str, str]) -> str:
    """Wikilinks → anchors, outside inline code spans."""
    out, pos = [], 0
    for code in _CODE_SPAN.finditer(line):
        out.append(_WIKILINK.sub(lambda m: _wikilink_html(m, links), line[pos : code.start()]))
        out.append(code.group(0))
        pos = code.end()
    out.append(_WIKILINK.sub(lambda m: _wikilink_html(m, links), line[pos:]))
    return "".join(out)


def _preprocess(body: str, links: dict[str, str]) -> str:
    lines = body.split("\n")
    for number, line in _outside_fences(lines):
        lines[number] = _convert_links(line, links)
    return "\n".join(lines)


def _callouts(rendered: str) -> str:
    """`<blockquote><p>[!type]± title` → Obsidian's callout markup (nesting-aware; `-` = folded)."""
    out: list[str] = []
    stack: list[bool] = []
    pos = 0
    for tag in _BLOCKQUOTE.finditer(rendered):
        out.append(rendered[pos : tag.start()])
        pos = tag.end()
        if tag.group(0).startswith("</"):
            out.append("</div></div>\n" if stack and stack.pop() else tag.group(0))
            continue
        head = _CALLOUT_HEAD.match(rendered, tag.end())
        if head is None:
            stack.append(False)
            out.append(tag.group(0))
            continue
        kind, fold = head.group(1).lower(), head.group(2)
        title = head.group(3).strip() or kind.capitalize()
        icon = CALLOUT_ICONS.get(kind, "✎")
        css = (
            "callout"
            + (" is-collapsible" if fold else "")
            + (" is-collapsed" if fold == "-" else "")
        )
        marker = '<span class="callout-fold" aria-hidden="true">›</span>' if fold else ""
        out.append(
            f'<div class="{css}" data-callout="{kind}"><div class="callout-title">'
            f'<span class="callout-icon" aria-hidden="true">{icon}</span>'
            f'<span class="callout-title-inner">{title}</span>{marker}</div>'
            '<div class="callout-content">'
        )
        if head.group(4).startswith("<br"):
            out.append("<p>")
        stack.append(True)
        pos = head.end()
    out.append(rendered[pos:])
    return "".join(out)


def _task_items(rendered: str) -> str:
    def box(match: re.Match[str]) -> str:
        checked = " checked" if match.group(2) in "xX" else ""
        return (
            f'<li class="task-list-item">{match.group(1) or ""}'
            f'<input type="checkbox" class="task-list-item-checkbox" disabled{checked}> '
        )

    return _TASK_LI.sub(box, rendered)


@dataclass(frozen=True)
class TaskRow:
    """One open task of the example vault, as a Tasks query sees it."""

    due: date | None
    text: str
    rel: str
    line: int
    heading: str | None  # closest heading above, outside callouts (Tasks ignores those)


def open_tasks(files: list[VaultFile]) -> list[TaskRow]:
    """Every open task outside code blocks (also inside callouts), with its heading and due."""
    rows = []
    for item in files:
        heading: str | None = None
        for number, line in _outside_fences(item.text.splitlines()):
            found = _HEADING.match(line)  # `> ## …` inside a callout is not a heading for Tasks
            if found:
                heading = found.group(2)
                continue
            task = _OPEN_TASK.match(line)
            if task:
                due = _DUE.search(task.group(1))
                when = date.fromisoformat(due.group(1)) if due else None
                rows.append(TaskRow(when, task.group(1), item.rel, number, heading))
    return rows


_COMMENT = re.compile(r"\s*%%.*?%%")  # Obsidian comments are not shown
_TEXT_FILTER = re.compile(r"(path|heading) (includes|does not include) (.+)")
_REGEX_FILTER = re.compile(r"path regex (matches|does not match) /(.+)/")


def _task_filter(line: str, today: date) -> Callable[[TaskRow], bool] | None:
    """One Tasks filter line → predicate (``None`` for ``not done``: only open tasks exist)."""
    if line == "not done":
        return None
    if line == "due before tomorrow":
        return lambda row: row.due is not None and row.due <= today
    text = _TEXT_FILTER.fullmatch(line)
    if text:
        field, verb, needle = text.group(1), text.group(2), text.group(3).strip().lower()

        def has(row: TaskRow) -> bool:
            value = row.rel if field == "path" else (row.heading or "")
            return needle in value.lower()

        return has if verb == "includes" else (lambda row: not has(row))
    found = _REGEX_FILTER.fullmatch(line)
    if found:
        pattern = re.compile(found.group(2).replace("\\/", "/"))
        wanted = found.group(1) == "matches"
        return lambda row: bool(pattern.search(row.rel)) is wanted
    raise SystemExit(f"Tasks instruction not in the preview stand-in: {line!r}")


_SORT = re.compile(r"sort by (due|path)( reverse)?")
_DEFAULT_SORTS = (("due", False), ("path", False))  # what Tasks appends to every query (in part)


def _sort_key(field: str) -> Callable[[TaskRow], Any]:
    if field == "due":
        return lambda row: row.due or date.max
    return lambda row: row.rel.removesuffix(".md")


def tasks_query(files: list[VaultFile], today: date, query: str) -> list[TaskRow]:
    """One ``tasks`` block evaluated here (the instructions the template uses; others abort).

    Sorted like Tasks: the query's ``sort by`` lines first (``reverse`` flips one), then the
    default ``due`` and ``path`` sorts, then the line in the note."""
    tests: list[Callable[[TaskRow], bool]] = []
    sorts: list[tuple[str, bool]] = []
    for raw in query.splitlines():
        line = raw.strip()
        if not line:
            continue
        found = _SORT.fullmatch(line)
        if found:
            sorts.append((found.group(1), bool(found.group(2))))
            continue
        test = _task_filter(line, today)
        if test is not None:
            tests.append(test)
    rows = sorted(
        (row for row in open_tasks(files) if all(test(row) for test in tests)),
        key=lambda r: (r.rel, r.line),
    )
    for field, reverse in reversed([*sorts, *_DEFAULT_SORTS]):  # stable: last key sorted first
        rows.sort(key=_sort_key(field), reverse=reverse)
    return rows


def _tasks_html(rows: list[TaskRow]) -> str:
    items = []
    for row in rows:
        source = row.rel.rsplit("/", 1)[-1].removesuffix(".md")
        source += f" > {row.heading}" if row.heading else ""
        items.append(
            '<li class="task-list-item plugin-tasks-list-item">'
            '<input type="checkbox" class="task-list-item-checkbox"> '
            f"{_MARKDOWN.renderInline(_COMMENT.sub('', row.text))} "
            '<span class="tasks-backlink">(<a class="internal-link" '
            f'href="#">{html.escape(source)}</a>)</span></li>'
        )
    count = f"{len(rows)} task" + ("" if len(rows) == 1 else "s")
    return (
        f'<ul class="contains-task-list plugin-tasks-query-result">{"".join(items)}</ul>'
        f'<div class="tasks-count">{count}</div>'
    )


def render_markdown(
    body: str, files: list[VaultFile], today: date, blocks: list[str] | None = None
) -> str:
    """Obsidian-flavoured Markdown → HTML: wikilinks, callouts, task lists, Dataview / Tasks."""
    links = _resolver(files)
    rendered = _MARKDOWN.render(_preprocess(body, links))
    rendered = _task_items(_callouts(rendered))
    sink = blocks if blocks is not None else []

    def dataview(match: re.Match[str]) -> str:
        sink.append(html.unescape(match.group(1)))
        return f'<div class="block-language-dataviewjs" data-dvjs="{len(sink) - 1}"></div>'

    rendered = _DVJS.sub(dataview, rendered)
    return _TASKS.sub(
        lambda m: _tasks_html(tasks_query(files, today, html.unescape(m.group(1)))), rendered
    )


def _properties(meta: dict[str, Any]) -> str:
    if not meta:
        return ""

    def shown(value: Any) -> str:
        if isinstance(value, list):
            return ", ".join(shown(v) for v in value)
        if isinstance(value, datetime | date):
            return value.isoformat()
        return "" if value is None else str(value)

    rows = "".join(
        f'<div class="metadata-property"><span class="metadata-property-key">{html.escape(k)}'
        f'</span><span class="metadata-property-value">{html.escape(shown(v))}</span></div>'
        for k, v in meta.items()
    )
    return (
        '<div class="metadata-container"><div class="metadata-properties-heading">Properties'
        f"</div>{rows}</div>"
    )


def note_page(item: VaultFile, files: list[VaultFile], today: date) -> tuple[str, list[str]]:
    """Reading view of one note → (HTML of the view, DataviewJS sources it contains)."""
    blocks: list[str] = []
    body = render_markdown(item.body, files, today, blocks)
    classes = item.meta.get("cssclasses") or []
    extra = " ".join(str(c) for c in (classes if isinstance(classes, list) else [classes]))
    title = item.rel.rsplit("/", 1)[-1].removesuffix(".md")
    view = (
        f'<div class="view-header">{html.escape(title)}</div>'
        f'<div class="markdown-preview-view markdown-rendered {html.escape(extra)}">'
        f'<div class="markdown-preview-sizer">{_properties(item.meta)}{body}</div></div>'
    )
    return view, blocks


# ── render: the Kanban board ────────────────────────────────────────────────────────────────

_LANE = re.compile(r"^## (.+)$", re.MULTILINE)
_CARD = re.compile(r"^- \[([ xX])\] (.*)$", re.MULTILINE)
_SETTINGS = re.compile(r"%% kanban:settings\n```\n(.*?)\n```\n%%", re.DOTALL)
_CARD_DATE = re.compile(r"(?:^|\s)@\{([^}]+)\}")


def board_page(item: VaultFile, files: list[VaultFile]) -> str:
    """The board as the Kanban plugin lays it out (lanes, counts, collapsed lanes, card dates)."""
    links = _resolver(files)
    found = _SETTINGS.search(item.body)
    settings = json.loads(found.group(1)) if found else {}
    collapsed = settings.get("list-collapse") or []
    body = item.body[: found.start()] if found else item.body
    heads = list(_LANE.finditer(body))
    lanes = []
    for index, head in enumerate(heads):
        end = heads[index + 1].start() if index + 1 < len(heads) else len(body)
        cards = []
        for card in _CARD.finditer(body, head.end(), end):
            text = card.group(2)
            when = _CARD_DATE.search(text)
            title = _CARD_DATE.sub("", text).strip()
            inline = _MARKDOWN.renderInline(_convert_links(title, links))
            meta = (
                f'<div class="kanban-plugin__item-metadata"><span class="kanban-plugin__item-'
                f'metadata-date">📅 {html.escape(when.group(1))}</span></div>'
                if when
                else ""
            )
            cards.append(
                '<div class="kanban-plugin__item"><div class="kanban-plugin__item-title-wrapper">'
                f'<div class="kanban-plugin__item-title">{inline}</div></div>{meta}</div>'
            )
        is_collapsed = index < len(collapsed) and bool(collapsed[index])
        lane_title = _MARKDOWN.renderInline(head.group(1))
        lanes.append(
            f'<div class="kanban-plugin__lane{" is-collapsed" if is_collapsed else ""}">'
            '<div class="kanban-plugin__lane-header-wrapper"><span class="kanban-plugin__lane-'
            f'title">{lane_title}</span><span class="kanban-plugin__lane-title-count">'
            f"{len(cards)}</span></div>"
            + (
                ""
                if is_collapsed
                else f'<div class="kanban-plugin__lane-items">{"".join(cards)}</div>'
            )
            + "</div>"
        )
    title = item.rel.rsplit("/", 1)[-1].removesuffix(".md")
    return (
        f'<div class="view-header">{html.escape(title)} · Kanban</div>'
        f'<div class="kanban-plugin"><div class="kanban-plugin__board">{"".join(lanes)}</div></div>'
    )


# ── render: page shell, Dataview stand-in, screenshots ──────────────────────────────────────

BASE_CSS = """
.theme-light { color-scheme: light; }
.theme-dark { color-scheme: dark; }
.theme-light, .theme-dark {
  --background-primary: Canvas;
  --background-secondary: color-mix(in srgb, CanvasText 5%, Canvas);
  --background-modifier-border: color-mix(in srgb, CanvasText 15%, Canvas);
  --background-modifier-hover: color-mix(in srgb, CanvasText 6%, Canvas);
  --text-normal: CanvasText;
  --text-muted: color-mix(in srgb, CanvasText 62%, Canvas);
  --text-accent: var(--ld-brand);
  --code-background: var(--background-secondary);
  --font-text: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB",
    "Noto Sans CJK SC", "Microsoft YaHei", sans-serif;
  --font-mono: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
}
html, body { margin: 0; background: var(--background-primary); color: var(--text-normal);
  font-family: var(--font-text); font-size: 16px; line-height: 1.5; }
.preview-banner { padding: 6px 16px; font-size: 13px; font-weight: 600;
  color: var(--ld-level-warning-fg); background: var(--ld-level-warning-bg);
  border-bottom: 1px solid var(--background-modifier-border); }
.view-header { padding: 8px 16px; font-size: 13px; text-align: center; color: var(--text-muted);
  border-bottom: 1px solid var(--background-modifier-border); }
.markdown-preview-view { padding: 16px 32px 48px; }
.markdown-preview-sizer { max-width: 700px; margin: 0 auto; }
h1 { font-size: 1.8em; line-height: 1.25; margin: 0.5em 0 0.4em; }
h2 { font-size: 1.4em; } h3 { font-size: 1.2em; }
p { margin: 0.75em 0; }
ul, ol { padding-inline-start: 1.6em; margin: 0.5em 0; }
a.internal-link { color: var(--text-accent); text-underline-offset: 2px;
  text-decoration-color: color-mix(in srgb, var(--text-accent) 45%, transparent); }
code { font-family: var(--font-mono); font-size: 0.85em; background: var(--code-background);
  padding: 0.1em 0.3em; border-radius: 4px; }
table { border-collapse: collapse; margin: 0.75em 0; }
th, td { border: 1px solid var(--background-modifier-border); padding: 4px 10px; }
blockquote { margin: 1em 0; padding: 0 1em; border-inline-start: 2px solid var(--text-accent); }
.callout { --callout-fg: var(--ld-level-info-fg); --callout-bg: var(--ld-level-info-bg);
  background: var(--callout-bg); border-radius: 4px; padding: 12px 16px 12px 20px; margin: 1em 0; }
.callout[data-callout="warning"], .callout[data-callout="question"] {
  --callout-fg: var(--ld-level-warning-fg); --callout-bg: var(--ld-level-warning-bg); }
.callout[data-callout="danger"] {
  --callout-fg: var(--ld-level-error-fg); --callout-bg: var(--ld-level-error-bg); }
.callout[data-callout="success"] {
  --callout-fg: var(--ld-level-success-fg); --callout-bg: var(--ld-level-success-bg); }
.callout-title { display: flex; gap: 8px; align-items: baseline; font-weight: 600;
  color: var(--callout-fg); }
.callout.is-collapsed > .callout-content { display: none; }
.callout-fold { color: var(--text-muted); }
.callout-content > :first-child { margin-top: 0.4em; }
.callout-content > :last-child { margin-bottom: 0; }
.callout-content p { margin: 0.4em 0; }
.callout-content ul { margin: 0.3em 0; }
li.task-list-item { list-style: none; margin-inline-start: -1.3em; }
.task-list-item-checkbox { margin: 0 6px 0 0; vertical-align: -1px; }
.tasks-count, .tasks-backlink { color: var(--text-muted); font-size: 0.875em; }
.plugin-tasks-query-result { margin: 0.3em 0; }
.metadata-container { display: var(--metadata-display-reading, block);
  margin: 0 0 16px; padding: 8px 0; font-size: 0.8125em;
  border-bottom: 1px solid var(--background-modifier-border); }
.metadata-properties-heading { font-weight: 600; margin-bottom: 4px; }
.metadata-property { display: flex; gap: 12px; padding: 1px 0; }
.metadata-property-key { flex: 0 0 150px; color: var(--text-muted); }
.dv-error { white-space: pre-wrap; color: var(--ld-level-error-fg); }
.kanban-plugin { padding: 16px; overflow: hidden; }
.kanban-plugin__board { display: flex; gap: 10px; align-items: flex-start; }
.kanban-plugin__lane { flex: 0 0 272px; box-sizing: border-box; padding: 0 8px 8px;
  background: var(--background-secondary); border: 1px solid var(--background-modifier-border);
  border-radius: 6px; }
.kanban-plugin__lane.is-collapsed { flex-basis: 44px; padding: 0; }
.kanban-plugin__lane-header-wrapper { display: flex; align-items: center; gap: 8px;
  padding: 10px 4px; font-weight: 600; }
.is-collapsed .kanban-plugin__lane-header-wrapper { writing-mode: vertical-rl; padding: 12px 10px; }
.kanban-plugin__item { background: var(--background-primary); font-size: 0.875em;
  border: 1px solid var(--background-modifier-border); }
.kanban-plugin__item-metadata { padding: 0 10px 8px; font-size: 0.875em; color: var(--text-muted); }
"""

DATAVIEW_SHIM = r"""
(() => {
  "use strict";
  const DAY = 86400000;
  class DateTime {
    constructor(ms) { this.ms = ms; }
    static of(y, mo, d, h = 0, mi = 0) { return new DateTime(Date.UTC(y, mo - 1, d, h, mi)); }
    static fromISO(text) {
      const m = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?/.exec(String(text));
      return m ? DateTime.of(+m[1], +m[2], +m[3], +(m[4] ?? 0), +(m[5] ?? 0)) : null;
    }
    static local() { return DateTime.of(...PREVIEW.now); }
    valueOf() { return this.ms; }
    startOf(unit) {
      const d = new Date(this.ms);
      const day = DateTime.of(d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate());
      if (unit === "day") return day;
      if (unit === "week") return new DateTime(day.ms - ((d.getUTCDay() + 6) % 7) * DAY);
      throw new Error(`startOf(${unit}) is not in the preview stand-in`);
    }
    diff(other, unit) {
      if (unit !== "days") throw new Error(`diff(${unit}) is not in the preview stand-in`);
      return {days: (this.ms - other.ms) / DAY};
    }
    toFormat(format) {
      const d = new Date(this.ms), pad = n => String(n).padStart(2, "0");
      const parts = {yyyy: String(d.getUTCFullYear()), MM: pad(d.getUTCMonth() + 1),
        dd: pad(d.getUTCDate()), HH: pad(d.getUTCHours()), mm: pad(d.getUTCMinutes())};
      return format.replace(/yyyy|MM|dd|HH|mm/g, t => parts[t]);
    }
  }
  class DataArray {
    constructor(values) { this.values = values; }
    get length() { return this.values.length; }
    where(f) { return new DataArray(this.values.filter(f)); }
    filter(f) { return this.where(f); }
    map(f) { return new DataArray(this.values.map(f)); }
    sort(key, direction) {
      const k = key ?? (x => x), sign = direction === "desc" ? -1 : 1;
      const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
      return new DataArray([...this.values].sort((a, b) => sign * cmp(k(a), k(b))));
    }
    array() { return [...this.values]; }
    forEach(f) { this.values.forEach(f); }
    [Symbol.iterator]() { return this.values[Symbol.iterator](); }
  }
  class Link {
    constructor(path, display, embed = false) {
      this.path = path; this.display = display; this.embed = embed; this.type = "file";
    }
  }
  const convert = v => {
    if (Array.isArray(v)) return v.map(convert);
    if (v && typeof v === "object") {
      if ("$date" in v) return DateTime.fromISO(v.$date);
      if ("$link" in v) return new Link(v.$link, v.display ?? undefined);
      return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, convert(x)]));
    }
    return v;
  };
  HTMLElement.prototype.createEl = function (tag, info = {}) {
    const el = document.createElement(tag);
    if (info.cls) el.className = Array.isArray(info.cls) ? info.cls.join(" ") : info.cls;
    if (info.text != null) el.textContent = String(info.text);
    for (const [k, v] of Object.entries(info.attr ?? {})) {
      if (v != null) el.setAttribute(k, String(v));
    }
    this.appendChild(el);
    return el;
  };
  HTMLElement.prototype.setText = function (text) { this.textContent = String(text); };
  const pages = PREVIEW.pages.map(raw => Object.assign(convert(raw.fields), {
    file: {path: raw.path, name: raw.name, folder: raw.folder, lists: new DataArray(raw.lists)},
  }));
  const makeDv = container => ({
    container,
    luxon: {DateTime},
    page: path => pages.find(p => p.file.path === path || p.file.path === `${path}.md`),
    pages: source => {
      const m = /^"(.*)"$/.exec(String(source ?? "").trim());
      return new DataArray(pages.filter(p => !m || p.file.path.startsWith(`${m[1]}/`)));
    },
    array: v => v instanceof DataArray
      ? v : new DataArray(Array.isArray(v) ? v : v == null ? [] : [v]),
    date: v => v instanceof DateTime ? v : DateTime.fromISO(v),
    fileLink: (path, embed = false, display) => new Link(path, display, embed),
    el: (tag, value, {container: parent = container, cls, attr} = {}) => {
      const el = parent.createEl(tag, {cls, attr});
      if (value instanceof Link) {
        const shown = value.display ?? value.path.split("/").pop().replace(/\.md$/, "");
        const attr = {"data-href": value.path, href: "#"};
        el.createEl("a", {cls: "internal-link", text: shown, attr});
      } else {
        el.setText(String(value));
      }
      return el;
    },
  });
  const errors = [];
  document.querySelectorAll("[data-dvjs]").forEach(div => {
    try {
      new Function("dv", PREVIEW.blocks[Number(div.dataset.dvjs)])(makeDv(div));
    } catch (err) {
      errors.push(String(err && err.stack || err));
      div.createEl("pre", {cls: "dv-error", text: `Evaluation Error: ${err}`});
    }
  });
  document.body.dataset.errors = errors.join("\n---\n");
  document.body.dataset.ready = "1";
})();
"""


def page_html(view: str, mode: str, what: str, data: dict[str, Any] | None = None) -> str:
    """One self-contained page (no external resources) in ``theme-light`` / ``theme-dark``."""
    css = CSS_SNIPPET.read_text(encoding="utf-8")
    script = ""
    if data is not None:
        payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
        script = f"<script>const PREVIEW = {payload};\n{DATAVIEW_SHIM}</script>"
    banner = (
        f"{BANNER} · {what} · 由 scripts/obsidian_preview.py 根据 vault_template 生成，"
        "Obsidian 主题与插件界面为近似效果"
    )
    return (
        f'<!doctype html><html lang="zh-CN" class="theme-{mode}"><head><meta charset="utf-8">'
        f'<style>{BASE_CSS}\n{css}</style></head><body class="theme-{mode}">'
        f'<div class="preview-banner">{html.escape(banner)}</div>{view}{script}</body></html>'
    )


def build_pages(root: Path, today: date) -> dict[str, tuple[str, str, int, dict[str, Any] | None]]:
    """name → (view HTML, caption, viewport width, Dataview data or None)."""
    files = load_vault(root)
    by_rel = {item.rel: item for item in files}
    dashboard, blocks = note_page(by_rel[DASHBOARD], files, today)
    data = {"now": list(NOW), "pages": page_data(files), "blocks": blocks}
    brief, brief_blocks = note_page(by_rel[BRIEFING], files, today)
    if brief_blocks:
        raise SystemExit("the briefing unexpectedly contains DataviewJS")
    return {
        "dashboard": (dashboard, "求职总控台（Dataview / Tasks）", NOTE_WIDTH, data),
        "board": (board_page(by_rel[BOARD], files), "投递进度看板（Kanban）", BOARD_WIDTH, None),
        "briefing": (brief, f"晨报 {today.isoformat()}", NOTE_WIDTH, None),
    }


def _shoot(browser: Any, name: str, mode: str, page_spec: tuple[Any, ...]) -> Path:
    """One screenshot; any page / DataviewJS error aborts the run (no silent broken images)."""
    view, what, width, data = page_spec
    # Offline context + every request aborted: nothing leaves the machine.
    context = browser.new_context(
        offline=True, viewport={"width": width, "height": 720}, device_scale_factor=2
    )
    page = context.new_page()
    page.route("**/*", lambda route: route.abort())
    problems: list[str] = []

    def console(message: Any) -> None:
        if message.type == "error":
            problems.append(message.text)

    page.on("console", console)
    page.on("pageerror", lambda exc: problems.append(str(exc)))
    page.set_content(page_html(view, mode, what, data))
    if data is not None:
        page.wait_for_selector("body[data-ready='1']", timeout=5000)
        errors = page.evaluate("document.body.dataset.errors")
        if errors:
            problems.append(errors)
    if problems:
        raise SystemExit(f"{name} ({mode}): " + "\n".join(problems))
    out = ASSETS / f"obsidian_{name}_{mode}.png"
    page.screenshot(path=str(out), full_page=True)
    context.close()
    return out


def render() -> list[Path]:
    """Write the six PNGs into ``docs/assets/`` and return their paths."""
    from playwright.sync_api import sync_playwright  # noqa: PLC0415  (optional extra)

    pages = build_pages(TEMPLATE, TODAY)
    ASSETS.mkdir(parents=True, exist_ok=True)
    written = []
    with sync_playwright() as play:
        browser = play.chromium.launch()
        try:
            for name, spec in pages.items():
                for mode in ("light", "dark"):
                    written.append(_shoot(browser, name, mode, spec))
                    print(f"✓ {written[-1].relative_to(REPO)}")
        finally:
            browser.close()
    return written


def main(argv: list[str]) -> int:
    """``example`` / ``render`` / both."""
    modes = argv or ["example", "render"]
    unknown = [m for m in modes if m not in {"example", "render"}]
    if unknown:
        print(__doc__)
        return 2
    if "example" in modes:
        example()
    if "render" in modes:
        render()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
