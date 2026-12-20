"""``landed scout …`` — job radar: run, score, ingest (INTERFACES §5 CLI).

Registered in ``cli.py`` with ``app.add_typer(cli_scout.app, name="scout")``. Every command
honours the global ``--json`` flag (one JSON object on stdout, see :func:`report_payload`);
errors are :class:`~landed_agent.errors.LandedError` subclasses rendered by the root group.

* ``scout run [--dry-run] [--limit N] [--fixture PATH] [--backend auto|openai|claude]``
* ``scout score <raw.json> [--backend …] [--out PACKET]``
* ``scout ingest --packet P [--scores S]``

``--packet``, ``--scores`` and ``<raw.json>`` accept paths relative to the vault root too (the
form the reports print, e.g. ``.landed/scout/2026-12-19_packet.json``).
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.cells import cell_len
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.text import Text

from landed_agent import ui
from landed_agent.config import Settings, get_settings
from landed_agent.config import today as config_today
from landed_agent.errors import LandedError
from landed_agent.schemas import Tier
from landed_agent.scoring import ScoredJob
from landed_agent.scout import (
    JobBrief,
    ScoutReport,
    failed_text,
    ingest_command,
    ingest_packet,
    retry_text,
    run_scout,
    score_file,
)
from landed_agent.scraper_jobs import SOURCE_LABELS, ProgressFn, format_salary

__all__ = ["BackendChoice", "app", "card", "report_payload"]

_BACKEND = "<后端>"

app = typer.Typer(
    help="岗位雷达：抓取、过滤、去重、评分，把 A/B 岗位写进 vault。Job radar.",
    no_args_is_help=True,
)

_FIX = ui.FIX_LABEL
_INDENT = 2
_CANDIDATES_SHOWN = 10
_TRACKED_SHOWN = 3
_LIST_BELOW = 100  # columns: narrower terminals get the list layout instead of the table
_FULL_TABLE = 120
_SITE_FIX = (
    "稍后重试；经常失败就减少 `results_per_search` 或 `sites`，必要时配置 `search.proxies`。"
    "其他站点不受影响。"
)
_RULE_LABELS = {
    "company": "公司黑名单",
    "keyword": "关键词",
    "level": "职级",
    "remote": "远程",
    "salary": "薪资",
}
_ASCII = str.maketrans({"→": "->", "·": "|", "—": "-", "–": "-", "≈": "~", "…": "..."})
_STATE_PREFIX = ".landed/"  # vault-relative prefix of the files this tool generates
_COUNTRY_SUFFIX = re.compile(r",\s*(?:USA|US|U\.S\.A?\.?|United States(?: of America)?)\s*$")


class BackendChoice(StrEnum):
    """Scoring backend: ``auto`` = OpenAI when a key is configured, otherwise Claude."""

    AUTO = "auto"
    OPENAI = "openai"
    CLAUDE = "claude"


# ── JSON payload ────────────────────────────────────────────────────────────────────────────


def card(item: ScoredJob) -> dict[str, Any]:
    """A compact, machine-readable job card (no JD text); used for ``top`` and ``skipped``."""
    job = item.job
    return {
        "key": item.key,
        "tier": item.tier.value,
        "match_score": item.match_score,
        "scores": {
            "skill": item.scores.skill,
            "visa": item.scores.visa,
            "salary": item.scores.salary,
        },
        "company": job.company,
        "title": job.title,
        "location": job.location,
        "is_remote": job.is_remote,
        "salary": format_salary(job),
        "source": job.source,
        "url": job.url,
        "apply_url": job.apply_url,
        "reason": item.scores.summary,
        "hard_stop": item.hard_stop,
        "job_id": item.job_id,
        "note": item.note_path,
    }


def report_payload(report: ScoutReport) -> dict[str, Any]:
    """The ``--json`` body of ``scout run`` / ``score`` / ``ingest`` (documented in scout.md)."""
    data = report.model_dump(mode="json", exclude={"top", "skipped"})
    data["top"] = [card(item) for item in report.top]
    data["skipped"] = [card(item) | {"reason": _skip_reason(item)} for item in report.skipped]
    return data


def _skip_reason(item: ScoredJob) -> str:
    if item.hard_stop:
        return item.hard_stop
    return f"匹配分 {item.match_score}，低于 C 级"


# ── text helpers ────────────────────────────────────────────────────────────────────────────


def _t(text: str) -> str:
    """``→ · — – ≈ …`` fall back to ASCII under ``LANDED_ASCII=1`` (DESIGN_SYSTEM §6.2)."""
    return text.translate(_ASCII) if ui.use_ascii() else text


def _console_width() -> int:
    return ui.get_console().width


def _print_hanging(prefix: Text, body: Text, *, indent: int) -> None:
    """``prefix`` + ``body``, wrapped so continuation lines start at column ``indent``.

    :func:`landed_agent.ui.print_hanging`: the Chinese line-breaking rules of every Landed
    text, printed line by line without trailing spaces.
    """
    ui.print_hanging(prefix, body, indent=indent)


def _print_block(renderable: Any) -> None:
    """``renderable`` (a table) indented by two columns, every line without trailing spaces."""
    console = ui.get_console()
    options = console.options.update(width=max(20, console.width - _INDENT))
    for segments in console.render_lines(renderable, options, pad=False):
        line = Text.assemble(*((seg.text, seg.style or "") for seg in segments if not seg.control))
        line.rstrip()
        console.print(Text.assemble(" " * _INDENT, line), soft_wrap=True, crop=False)


def _rows(rows: Sequence[tuple[str, Text]]) -> None:
    """Detail lines ``label  value`` with every value wrapped under its own column."""
    if not rows:
        return
    width = max(cell_len(label) for label, _ in rows)
    for label, value in rows:
        pad = " " * (width - cell_len(label))
        prefix = Text.assemble(" " * _INDENT, (label, "ld.muted"), pad + "  ")
        _print_hanging(prefix, value, indent=_INDENT + width + 2)


def _cmd(text: str) -> tuple[str, str]:
    return (text, "ld.cmd")


_Part = str | tuple[str, str]


def _assemble(*parts: _Part) -> Text:
    """Plain parts (ASCII fallback applied) and ``_cmd`` parts (``ld.cmd``, never split)."""
    return Text.assemble(*((_t(p), "") if isinstance(p, str) else (p[0], p[1]) for p in parts))


def _next_step(*parts: _Part, hints: Sequence[Sequence[_Part]] = ()) -> None:
    """``下一步：…`` (DESIGN_SYSTEM §7.4); only the command parts are styled as ``ld.cmd``, in the
    body and in each hint line."""
    shown = [_assemble(*hint) for hint in hints]
    ui.print_next_step(_assemble(*parts), hints=shown, indent=_INDENT)


def _level(level: str, message: str, *, indent: int = 0) -> None:
    token = ui.LEVEL_TOKENS[level]
    prefix = Text.assemble(" " * indent, (ui.glyph(token), token.rich_style), " ")
    _print_hanging(prefix, Text(_t(message), style=token.rich_style), indent=indent + 2)


def _fix(text: str, *, indent: int) -> None:
    _print_hanging(
        Text.assemble(" " * indent, (_FIX, "ld.muted")),
        Text(_t(text)),
        indent=indent + cell_len(_FIX),
    )


def _path(report: ScoutReport, shown: str) -> Text:
    """A vault-relative path as printed, linked to its absolute ``file://`` URI when it exists."""
    text = Text(shown, style="ld.path")
    path = Path(shown)
    if not path.is_absolute() and report.vault:
        path = Path(report.vault) / path
    if path.exists():
        text.stylize(f"link {path.resolve().as_uri()}")
    return text


def _location(location: str | None, is_remote: bool | None) -> str:
    if not location:
        return "Remote" if is_remote else ""
    return _COUNTRY_SUFFIX.sub("", location).strip() or location


def _salary(text: str | None) -> str:
    """The salary as shown (``—`` when the JD has none); pass it through :func:`_t` to print."""
    return text or "—"


# ── report sections ─────────────────────────────────────────────────────────────────────────


def _funnel(report: ScoutReport) -> str:
    fetched, filtered, dupes = report.fetched or 0, report.filtered_out or 0, report.duplicates or 0
    text = (
        f"抓取 {fetched} → 过滤后 {fetched - filtered} → 去重后 {fetched - filtered - dupes}"
        "（新岗位）"
    )
    tail = []
    if report.scored:
        tail.append(f"评分 {report.scored}")
    if report.unscored and not report.dry_run:
        tail.append(f"待评分 {report.unscored}")
    return _t(text + (" → " + " · ".join(tail) if tail else ""))


def _removed(report: ScoutReport) -> str | None:
    counts: dict[str, int] = {}
    for brief in report.rejected:
        label = _RULE_LABELS.get(brief.rule or "", brief.rule or "其他")
        counts[label] = counts.get(label, 0) + 1
    ordered = sorted(counts.items(), key=lambda kv: -kv[1])
    parts = [" · ".join(f"{label} {n}" for label, n in ordered)] if ordered else []
    if report.duplicates:
        parts.append(f"重复 {report.duplicates}")
    return _t("；".join(parts)) if parts else None


def _tiers(report: ScoutReport) -> str:
    text = " · ".join(f"{tier.value} {report.by_tier.get(tier.value, 0)}" for tier in Tier)
    if report.by_tier.get(Tier.C.value):
        text += "（C 级只记录为已处理，不建笔记）"
    return _t(text)


def _companies(report: ScoutReport) -> str | None:
    if not report.companies:
        return None
    created = [Path(p).stem for p in report.companies_created]
    linked = len(report.companies) - len(created)
    parts = [f"新建 {len(created)} 个：{'、'.join(created)}"] if created else []
    if linked:
        parts.append(f"关联已有 {linked} 个")
    return "；".join(parts)


def _detail_rows(report: ScoutReport, *, command: str) -> list[tuple[str, Text]]:
    rows: list[tuple[str, Text]] = []
    if command == "run":
        rows.append(("漏斗", Text(_funnel(report))))
        if removed := _removed(report):
            rows.append(("过滤掉", Text(removed)))
    if report.scored:
        rows.append(("评级", Text(_tiers(report))))
    if companies := _companies(report):
        rows.append(("公司笔记", Text(companies)))
    rows.extend(
        ("忽略", Text(_t(f"{item.job.company} — {_skip_reason(item)}"))) for item in report.skipped
    )
    if report.cost_usd or report.model:
        model = f"（{report.model}）" if report.model else ""
        rows.append(("花费", Text(f"{ui.usd(report.cost_usd)}{model}")))
    if report.already_seen and (report.created or report.scored):
        rows.append(("已处理过", Text(f"{report.already_seen} 个（没有重复建笔记）")))
    if report.tracked or report.in_vault:
        rows.append(("已有笔记", Text(_tracked(report))))
    if report.packet_path and command != "ingest":
        rows.append(("评分包", _path(report, report.packet_path)))
    return rows


def _tracked(report: ScoutReport) -> str:
    """The notes the vault already has for postings found again (never changed by scout): the
    user's own (``tracked``, by ID) and those ``/scout`` filed before the seen store was lost
    (``in_vault``, a count): together the 「已有你的笔记」 of the headline."""
    parts = []
    if ids := list(report.tracked):
        more = f" 等 {len(ids)} 个" if len(ids) > _TRACKED_SHOWN else ""
        parts.append("、".join(ids[:_TRACKED_SHOWN]) + more + "（你已经在跟进，没有改动）")
    if report.in_vault:
        lead = "另有 " if parts else ""
        parts.append(f"{lead}{report.in_vault} 个之前由 /scout 建好（没有改动）")
    return "；".join(parts)


def _cards(report: ScoutReport) -> None:
    top = report.top
    console = ui.get_console()
    console.print(Text.assemble(" " * _INDENT, (f"Top {len(top)}", "ld.title")))
    indent = _INDENT + 2 + 3 + 1 + 3 + 2  # badge, space, score, two spaces
    salaries: list[str] = []
    for item in top:
        job = item.job
        prefix = Text.assemble(
            " " * (_INDENT + 2),
            ui.tier_text(item.tier.value),
            " ",
            (f"{item.match_score:>3}", "ld.num"),
            "  ",
        )
        _print_hanging(prefix, Text(_t(f"{job.company} — {job.title}"), "ld.title"), indent=indent)
        place = _location(job.location, job.is_remote)
        salaries.append(_salary(format_salary(job)))
        details = " · ".join(p for p in (place, salaries[-1], job.source) if p)
        lines = [Text(_t(details), style="ld.muted")]
        if item.scores.summary:
            lines.append(Text(item.scores.summary))
        if item.note_path:
            lines.append(_path(report, item.note_path))
        for line in lines:
            _print_hanging(Text(" " * indent), line, indent=indent)
    if note := _footnote(salaries):
        console.print(Text.assemble(" " * _INDENT, (note, "ld.muted")))


def _footnote(salaries: Sequence[str]) -> str | None:
    parts = []
    if any(s.startswith("≈") for s in salaries):
        parts.append("≈ 按时薪/月薪折算成年薪")
    if "—" in salaries:
        parts.append("— 表示 JD 没写薪资")
    return _t(" · ".join(parts)) if parts else None


def _candidates(candidates: Sequence[JobBrief], *, listing: str) -> None:
    """The first :data:`_CANDIDATES_SHOWN` new jobs of a dry run; ``listing`` is the command that
    prints every one of them (:func:`_list_command`)."""
    shown = candidates[:_CANDIDATES_SHOWN]
    salaries = [_salary(brief.salary) for brief in shown]
    console = ui.get_console()
    title = f"待评分的新岗位（{len(candidates)}）"
    width = _console_width()
    if width < _LIST_BELOW:
        console.print(Text.assemble(" " * _INDENT, (title, "ld.title")))
        for brief, salary in zip(shown, salaries, strict=True):
            head = Text(_t(f"{brief.company} — {brief.title}"))
            _print_hanging(Text(" " * _INDENT), head, indent=_INDENT + 2)
            place = _location(brief.location, brief.is_remote)
            tail = " · ".join(p for p in (place, salary, brief.source) if p)
            _print_hanging(
                Text(" " * (_INDENT + 2)), Text(_t(tail), "ld.muted"), indent=_INDENT + 2
            )
    else:
        columns = ["公司", "岗位", "地点", "薪资", "来源"]
        if width < _FULL_TABLE:
            columns.remove("来源")  # DESIGN_SYSTEM §8.1 drop order: 来源 → 地点 → …
        table = ui.make_table(title)
        widths = {"公司": 28, "岗位": 40, "地点": 24}
        for name in columns:
            table.add_column(name, overflow="ellipsis", no_wrap=True, max_width=widths.get(name))
        for brief, salary in zip(shown, salaries, strict=True):
            cells = {
                "公司": brief.company,
                "岗位": brief.title,
                "地点": _location(brief.location, brief.is_remote),
                "薪资": salary,
                "来源": brief.source,
            }
            table.add_row(*(Text(_t(cells[name])) for name in columns))
        _print_block(table)
    if note := _footnote(salaries):
        console.print(Text.assemble(" " * _INDENT, (note, "ld.muted")))
    if len(candidates) > _CANDIDATES_SHOWN:
        more = len(candidates) - _CANDIDATES_SHOWN
        line = Text.assemble(
            (_t(f"还有 {more} 个没列出；看完整列表运行 "), "ld.muted"),
            _cmd(listing),
            (_t("（仍是试运行：不写笔记、不标记已处理）"), "ld.muted"),
        )
        _print_hanging(Text(" " * _INDENT), line, indent=_INDENT)


def _list_command(rerun: str) -> str:
    """The dry run of ``rerun`` (``landed scout run`` + its options) with ``--json``, which is a
    ``landed`` option (after a subcommand it is a usage error): every candidate. A dry run
    writes nothing and marks nothing as seen, so it is safe to run again."""
    return f"landed --json scout run --dry-run{rerun.removeprefix('landed scout run')}"


def _site_label(site: str) -> str:
    return SOURCE_LABELS.get(site, site)


def _has_problems(report: ScoutReport) -> bool:
    return bool(report.errors or report.scoring_error or report.failed)


def _problems(report: ScoutReport) -> None:
    sites = {site: message for site, message in report.errors.items() if site != "scoring"}
    for site, message in sites.items():
        _level("warning", f"{_site_label(site)} 抓取失败：{message}", indent=_INDENT)
    if sites:
        _fix(_SITE_FIX, indent=_INDENT + 2)
    if report.scoring_error:
        fix = "其余岗位已放进评分包，在 Claude Code 中运行 /scout 完成评分。"
        if report.scoring_error.get("code") == "budget_exceeded":
            fix += " 也可以明天再跑，或在 `.env` 中调高 LLM_DAILY_BUDGET_USD。"
        _level(
            "warning", f"OpenAI 评分中断：{report.scoring_error.get('what', '')}", indent=_INDENT
        )
        _fix(fix, indent=_INDENT + 2)
    for warning in report.warnings:
        _level("warning", warning, indent=_INDENT)


def _headline(report: ScoutReport, *, command: str) -> str:
    if report.dry_run:
        return f"试运行完成：{report.new} 个新岗位待评分（没有写入笔记，也没有标记为已处理）"
    if report.created:
        by = " · ".join(
            f"{tier} {report.by_tier.get(tier, 0)}"
            for tier in ("A", "B")
            if report.by_tier.get(tier, 0)
        )
        head = _t(f"新增 {len(report.created)} 个岗位（{by}），已写入 02_Jobs/")
        failed = failed_text(report.failed, report.incomplete) if report.failed else ""
        return head + (f"；{failed}" if failed else "")
    if report.failed:  # the reasons are the warnings below
        rest = f"（另有 {report.scored} 个 C / Skip 已处理）" if report.scored else ""
        return failed_text(report.failed, report.incomplete) + rest
    return _quiet_headline(report, command=command)


def _known_headline(known: int, seen: int) -> str:
    """Nothing new: ``known`` postings with a note in the vault (+ ``seen`` the store knew)."""
    if seen:
        return f"没有新岗位：{known} 个岗位已有你的笔记，{seen} 个之前已处理过"
    return f"没有新岗位：找到的 {known} 个岗位都已有你的笔记"


def _quiet_headline(report: ScoutReport, *, command: str) -> str:
    """Headline when no note was created."""
    # notes found in the vault: yours, or /scout's from before the seen store was lost
    known = len(report.tracked) + report.in_vault
    if command == "ingest" and report.already_seen and not report.scored and not known:
        return f"这个评分包已入库过：{report.already_seen} 个岗位都已处理，没有新建笔记"
    if known and not report.scored and not report.unscored:
        return _known_headline(known, report.already_seen)
    if report.packet_path and not report.scored and command != "ingest":
        return f"已生成评分包：{report.unscored} 个新岗位等待 Claude 评分"
    if report.scored:
        return f"评分完成：{report.scored} 个岗位，没有新的 A/B 岗位"
    if report.new == 0:
        return f"没有新岗位：抓取 {report.fetched or 0} 个，都被过滤或之前已处理过"
    return f"{report.new} 个新岗位"


def _title(command: str, settings: Settings) -> None:
    ui.get_console().print(
        Text.assemble(
            (_t(f"Landed Agent · scout {command}"), "ld.brand"),
            "  ",
            (config_today(settings).isoformat(), "ld.muted"),
        )
    )


def _render_report(report: ScoutReport, *, command: str, rerun: str = "landed scout run") -> None:
    _title(command, get_settings())
    level = "warning" if _has_problems(report) else "success"
    _level(level, _headline(report, command=command))
    _rows(_detail_rows(report, command=command))
    if report.top:
        _cards(report)
    if report.dry_run and report.candidates:
        _candidates(report.candidates, listing=_list_command(rerun))
    _problems(report)
    _render_next(report, rerun=_ingest_hint(report) if command == "ingest" else rerun)


def _ingest_hint(report: ScoutReport) -> str:
    """The ingest command for the report's packet; ``--scores`` only when ingest cannot infer it.

    ``scout ingest`` reads the packet's ``scores_path`` by itself when it lies under
    ``.landed/`` (every default run); a ``score --out`` packet outside the vault needs it.
    """
    command = ingest_command(report.packet_path or "")
    scores = report.scores_path
    if scores and not scores.startswith(_STATE_PREFIX):
        command += f" --scores {shlex.quote(scores)}"
    return command


def _render_next(report: ScoutReport, *, rerun: str) -> None:
    if report.dry_run:
        _next_step("去掉 --dry-run 正式运行：", _cmd(rerun))
    elif report.packet_path and report.unscored:
        _next_step(
            "在 Claude Code 中运行 ",
            _cmd("/scout"),
            " 完成评分；或按评分包写好评分文件后运行 ",
            _cmd(_ingest_hint(report)),
        )
    elif best := next((item for item in report.top if item.job_id), None):
        # notes that failed next to the ones filed: the rerun as a hint line
        retry: list[tuple[_Part, ...]] = []
        if report.failed:
            what, then = _retry(report)
            retry.append((f"{what}：按上面的提示处理后重新运行 ", _cmd(rerun), f"，{then}"))
        _next_step(_cmd(f"/tailor {best.job_id}"), " 为最匹配的岗位定制简历", hints=retry)
    elif report.failed:
        _next_step("按上面的提示处理后重新运行 ", _cmd(rerun), "，" + "".join(_retry(report)))
    elif report.tracked:
        _next_step(_cmd(f"landed vault show {next(iter(report.tracked))}"), " 查看你已有的笔记")
    elif report.new == 0 and not report.already_seen:
        _next_step(
            "明天再运行 ", _cmd("landed scout run"), "，或在 Job_Preferences.md 里放宽关键词和城市"
        )


def _retry(report: ScoutReport) -> tuple[str, str]:
    return retry_text(report.failed, report.incomplete)


@contextmanager
def _progress(enabled: bool) -> Iterator[ProgressFn | None]:
    """A transient progress bar on stderr (DESIGN_SYSTEM §8.1).

    None in JSON mode and when stderr is not a terminal (pipes, CI): a non-interactive rich
    ``Live`` would still print a stray blank line there.
    """
    console = ui.get_console(stderr=True)
    if not enabled or not console.is_terminal:
        yield None
        return
    with Progress(
        SpinnerColumn(),
        TextColumn("{task.description}", markup=False),
        BarColumn(bar_width=30),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        console=console,
        transient=True,
        redirect_stdout=False,
        redirect_stderr=False,
    ) as progress:
        task = progress.add_task("正在准备抓取", total=None)

        def update(done: int, total: int, label: str) -> None:
            text = f"正在抓取 {label}（{done + 1}/{total}）" if done < total else "抓取完成"
            progress.update(task, total=total, completed=done, description=_t(text))

        yield update


# ── inputs ──────────────────────────────────────────────────────────────────────────────────


def _newest(settings: Settings, pattern: str) -> Path | None:
    directory = settings.paths.state_dir / "scout"
    found = (
        sorted(directory.glob(pattern), key=lambda p: p.stat().st_mtime)
        if directory.is_dir()
        else []
    )
    return found[-1] if found else None


def _vault_rel(path: Path, settings: Settings) -> str:
    try:
        return path.resolve().relative_to(settings.paths.root.resolve()).as_posix()
    except ValueError:
        return str(path)


def _resolve(path: Path, settings: Settings) -> Path | None:
    """``path`` as given, else relative to the vault root (how the reports print paths)."""
    path = path.expanduser()
    if path.is_file():
        return path
    inside = settings.paths.root / path
    return inside if not path.is_absolute() and inside.is_file() else None


def _packet_input(path: Path, settings: Settings) -> Path:
    found = _resolve(path, settings)
    if found is not None:
        return found
    newest = _newest(settings, "*_packet*.json")
    fix = (
        f"最新的评分包是 `{_vault_rel(newest, settings)}`："
        f"`{ingest_command(_vault_rel(newest, settings))}`"
        if newest
        else "先运行 `landed scout run --backend claude` 生成评分包。"
    )
    raise LandedError(
        f"找不到评分包 `{path}`。",
        why="评分包由 `landed scout run --backend claude` 生成，在 vault/.landed/scout/ 下。",
        fix=fix,
        code="file_not_found",
        title="找不到评分包",
        details={"path": str(path)},
    )


def _raw_input(path: Path, settings: Settings) -> Path:
    found = _resolve(path, settings)
    if found is not None:
        return found
    newest = _newest(settings, "*_raw*.json")
    fix = (
        f"最新的岗位文件是 `{_vault_rel(newest, settings)}`。"
        if newest
        else "先运行 `landed scout run` 抓取岗位。"
    )
    raise LandedError(
        f"找不到岗位文件 `{path}`。",
        why="岗位文件由 `landed scout run` 写出（vault/.landed/scout/<日期>_raw.json）。",
        fix=fix,
        code="file_not_found",
        title="找不到岗位文件",
        details={"path": str(path)},
    )


def _shown_path(path: Path) -> str:
    """``path`` for a command line: relative to the working directory when inside it, quoted."""
    try:
        shown = path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except (OSError, ValueError):
        shown = str(path)
    return shlex.quote(shown)


def _rerun_command(*, fixture: Path | None, backend: BackendChoice, limit: int | None) -> str:
    parts = ["landed scout run"]
    if fixture is not None:
        parts.append(f"--fixture {_shown_path(fixture)}")
    if backend is not BackendChoice.AUTO:
        parts.append(f"--backend {backend.value}")
    if limit is not None:
        parts.append(f"--limit {limit}")
    return " ".join(parts)


# ── commands ────────────────────────────────────────────────────────────────────────────────


@app.command("run", help="抓取 → 过滤 → 去重 → 评分 → 入库。Scrape, score and file new jobs.")
def run_command(
    ctx: typer.Context,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="只预览：仍会联网，但不评分、不写笔记、不标记已处理。Preview only.",
        ),
    ] = False,
    limit: Annotated[
        int | None,
        typer.Option("--limit", min=1, help="最多处理多少条岗位。Max postings."),
    ] = None,
    fixture: Annotated[
        Path | None,
        typer.Option(
            "--fixture",
            exists=True,
            dir_okay=False,
            readable=True,
            help="用录制的招聘网站抓取结果（JSON / CSV）离线试跑。Offline rows.",
        ),
    ] = None,
    backend: Annotated[
        BackendChoice,
        typer.Option(
            "--backend",
            case_sensitive=False,
            metavar=_BACKEND,
            help="评分后端；auto：有 OpenAI Key 用 openai，否则 claude。Scoring backend.",
        ),
    ] = BackendChoice.AUTO,
) -> None:
    """Run the whole /scout pipeline once."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    with _progress(not flags.json and fixture is None) as on_progress:
        report = run_scout(
            settings,
            dry_run=dry_run,
            limit=limit,
            fixture=fixture,
            backend=backend.value,
            on_progress=on_progress,
        )
    rerun = _rerun_command(fixture=fixture, backend=backend, limit=limit)
    ui.emit(
        report_payload(report),
        json_mode=flags.json,
        human=lambda: _render_report(report, command="run", rerun=rerun),
    )


@app.command("score", help="给一个岗位文件评分，生成评分包（不写笔记）。Score a raw jobs file.")
def score_command(
    ctx: typer.Context,
    raw: Annotated[
        Path,
        typer.Argument(
            dir_okay=False,
            metavar="<岗位文件>",
            help="`scout run` 写出的 raw.json，或录制的抓取结果。Raw jobs file.",
        ),
    ],
    backend: Annotated[
        BackendChoice,
        typer.Option(
            "--backend", case_sensitive=False, metavar=_BACKEND, help="评分后端。Scoring backend."
        ),
    ] = BackendChoice.AUTO,
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            dir_okay=False,
            help="新的 .json 文件，放在 vault 外或 .landed/ 里。Packet path.",
        ),
    ] = None,
) -> None:
    """Score ``raw`` with OpenAI (packet + scores) or prepare a packet for Claude."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    report = score_file(settings, _raw_input(raw, settings), backend=backend.value, out=out)

    def human() -> None:
        _title("score", settings)
        level = "warning" if _has_problems(report) else "success"
        if report.backend == "openai":
            _level(level, f"已用 OpenAI 评分 {report.scored} 个岗位（还没有写入 vault）")
        else:
            _level(level, f"已生成评分包：{report.unscored} 个岗位等待 Claude 评分")
        rows: list[tuple[str, Text]] = []
        if report.scored:
            rows.append(("评级", Text(_tiers(report))))
        if report.backend == "openai":
            rows.append(("花费", Text(f"{ui.usd(report.cost_usd)}（{report.model or 'OpenAI'}）")))
        rows.append(("评分包", _path(report, report.packet_path or "")))
        rows.append(("评分文件", _path(report, report.scores_path or "")))
        _rows(rows)
        _problems(report)
        if report.backend == "claude" and report.unscored:  # Claude scores first, then ingest
            _next_step(
                "在 Claude Code 里让它按评分包给岗位打分（写进上面的评分文件），再运行 ",
                _cmd(_ingest_hint(report)),
            )
        else:
            _next_step(_cmd(_ingest_hint(report)))

    ui.emit(report_payload(report), json_mode=flags.json, human=human)


@app.command("ingest", help="读入评分结果，把 A/B 岗位写进 vault。Ingest scored packet.")
def ingest_command_cli(
    ctx: typer.Context,
    packet: Annotated[
        Path,
        typer.Option("--packet", dir_okay=False, help="评分包。Packet."),
    ],
    scores: Annotated[
        Path | None,
        typer.Option(
            "--scores",
            dir_okay=False,
            help="评分文件，默认用评分包的 scores_path。Scores JSON.",
        ),
    ] = None,
) -> None:
    """Apply ``{url_hash: scores}`` to the packet, create A/B notes and mark every job seen."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    found = _packet_input(packet, settings)
    scores_file = (_resolve(scores, settings) or scores) if scores is not None else None
    report = ingest_packet(settings, packet=found, scores=scores_file)
    ui.emit(
        report_payload(report),
        json_mode=flags.json,
        human=lambda: _render_report(report, command="ingest"),
    )
