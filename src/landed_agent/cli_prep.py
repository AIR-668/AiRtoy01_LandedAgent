"""``landed intel …`` and ``landed prep …`` — interview intel and prep docs (INTERFACES §7).

Two Typer apps, registered in ``cli.py`` with ``app.add_typer(cli_prep.intel_app, name="intel")``
and ``app.add_typer(cli_prep.prep_app, name="prep")``. Every command honours the global
``--json`` flag (one JSON object on stdout); errors are
:class:`~landed_agent.errors.LandedError` subclasses rendered by the root group.

* ``intel search <company> [--role --stage --fixture --max-results --days --out]``
* ``intel fetch [<url>…] [--from results.json] [--fixture-dir DIR] [--limit --refresh --with-text]``
* ``prep run <ref> [--stage --date --fixture --fixture-dir --no-embed --max-results --max-fetch
  --force]``
* ``prep build [<ref>] --summary summary.json [--company --stage --date --offline --no-embed
  --force]``
* ``prep star [--company --framework --no-embed]``

The fixture flags (``--fixture`` recorded search results, ``--fixture-dir`` recorded pages with
an ``index.json``) run the whole flow offline without any key. They are read-only; the recorded
pages (``--fixture-dir``, or ``pages/`` next to ``--fixture``) must live outside the vault
(``fixture_in_vault``, exit 2), and they are cached apart from live fetches, in
``vault/.landed/intel/offline/``. ``prep build --offline`` verifies a summary against those
recorded pages (and says so in the doc). Every other file option is confined to the vault's
private state folder, with symlinks resolved first: ``intel search --out`` writes only ``.json``
files inside ``vault/.landed/intel/search/`` (recorded results never over a live one), and
``intel fetch --from`` / ``prep build --summary`` read only ``.json`` files inside
``vault/.landed/``. Relative paths are tried against the current directory and the vault root
(the vault-relative form the reports print).
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
from collections.abc import Mapping, Sequence
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any, ClassVar

import typer
from rich.cells import cell_len
from rich.text import Text

from landed_agent import cli_help, db, ui, vault_io
from landed_agent.config import Settings, get_settings
from landed_agent.config import today as config_today
from landed_agent.errors import (
    ConfigError,
    ConfirmationRequired,
    ExternalServiceError,
    LandedError,
    SchemaValidationError,
)
from landed_agent.prep_builder import (
    CATEGORY_LABELS,
    INJECTION_MARK,
    STAGE_SOURCE_LABELS,
    PrepReport,
    conclusion_line,
    countdown_text,
    load_summary,
    question_order,
    run_prep,
    stage_for,
    star_mapping,
    with_detail,
    write_prep_report,
)
from landed_agent.runtime import is_headless
from landed_agent.schemas import JobNote, JobStatus, clean_company_name
from landed_agent.scraper_intel import (
    DEFAULT_TTL_DAYS,
    Fetcher,
    FixtureFetcher,
    IntelDoc,
    fetch_markdown,
    intel_cache_dir,
)
from landed_agent.search_client import (
    FixtureSearch,
    SearchClient,
    SearchResult,
    build_intel_queries,
    get_search_client,
    host_of,
    load_results,
    prep_fix,
    results_from_bytes,
    search_all,
)
from landed_agent.star_matcher import (
    FRAMEWORK_SOURCE_LABELS,
    METHOD_LABELS,
    STRENGTH_LEGEND,
    VALUE_FRAMEWORKS,
    Embedder,
    StarMapping,
    framework_label,
    strength_label,
    strength_text,
)
from landed_agent.state_machine import allowed_targets

__all__ = ["intel_app", "prep_app"]

intel_app = typer.Typer(
    help="面试情报：搜索面经、抓取网页（缓存 7 天）。Interview intel.",
    no_args_is_help=True,
)
prep_app = typer.Typer(
    help="面试准备：情报 → 备战手册、STAR 映射、倒计时计划。Interview prep docs.",
    no_args_is_help=True,
)

_INDENT = 2
_SHOWN = 8
_TOP_SHOWN = 3
_FETCH_LIMIT = 8
_FIXTURE_PAGES = "pages"
_ASCII = str.maketrans({"→": "->", "·": "|", "—": "-", "…": "...", "≥": ">=", "≤": "<="})
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NBSP = "\u00a0"  # no-break space: keeps "System Design 2" on one line
_ACTIVE = frozenset({"Discovered", "Tailored", "Applied", "OA", "Screen", "Onsite"})
_PROVIDERS = {"fixture": "离线录制数据", "tavily": "Tavily", "exa": "Exa"}
#: ``--stage`` takes OA / Screen / Onsite (and aliases such as phone screen / 电话面试 / 终面).
_STAGE = "<阶段>"
_STAGE_VALUES = f"{cli_help.CHOICES_LEAD}OA / Screen / Onsite"
_REF_HELP = "job_id、文件名或路径。Job ID or path."
_RESULTS_HELP = "每条查询的结果数。Results per query."
_PAGES_HELP = "最多抓取几个网页。Max pages."
_DAYS_HELP = "只要最近 N 天的结果。Recency."
_DATE_HELP = "面试或 OA 的日期。Interview date."
_STAGE_HELP = f"面试阶段，默认按岗位状态。Interview stage.\n\n{_STAGE_VALUES}"
_FRAMEWORK_HELP = (
    "价值观框架，默认按公司笔记。Values framework.\n\n"
    + cli_help.CHOICES_LEAD
    + " / ".join(VALUE_FRAMEWORKS)
)


# ── small helpers ───────────────────────────────────────────────────────────────────────────


def _t(text: str) -> str:
    """``→ · — … ≥ ≤`` fall back to ASCII under ``LANDED_ASCII=1`` (DESIGN_SYSTEM §6.2)."""
    return text.translate(_ASCII) if ui.use_ascii() else text


def _success(message: str, *, where: str | None = None, link: Path | None = None) -> None:
    ui.print_success(_t(message), where=where, link=link)


def _warning_line(message: str) -> None:
    ui.print_warning(_t(message))


class PrepUsageError(LandedError):
    """A bad argument or option value of an ``intel`` / ``prep`` command (usage error, exit 2).

    Rendered like every other Landed error (发生了什么 / 为什么 / 下一步), not as Click's box.
    """

    code = "usage_error"
    exit_code: ClassVar[int] = 2
    title = "命令参数有误"


def _parse_day(value: str) -> date:
    """``--date YYYY-MM-DD`` (a typer ``parser``; bad input is a usage error, exit 2)."""
    text = value.strip()
    try:
        if not _DATE.match(text):
            raise ValueError(text)
        return date.fromisoformat(text)
    except ValueError:
        raise PrepUsageError(
            f"`--date` 的日期格式不对：`{value}`。",
            why="日期要写成 YYYY-MM-DD，并且是真实存在的日期。",
            fix="例如 `--date 2026-12-22`；还没定日期就去掉 `--date`。",
            code="invalid_date",
        ) from None


def _stage_value(value: str | None) -> str | None:
    """``--stage`` callback: OA / Screen / Onsite or an alias; anything else is exit 2."""
    if value is None or not value.strip():
        return None
    try:
        return stage_for(None, value)
    except SchemaValidationError:
        raise PrepUsageError(
            f"`--stage` 的值不对：`{value}`。",
            why="面试阶段只能是 OA、Screen 或 Onsite（也认 phone screen、电话面试、终面）。",
            fix="例如 `--stage Screen`；不写 `--stage` 时按岗位状态决定。",
            code="invalid_stage",
        ) from None


def _company_value(value: str | None, *, option: str = "") -> str | None:
    """A company name that is not empty after cleaning (else a usage error, exit 2)."""
    if value is None:
        return None
    if not clean_company_name(value):
        given = f"{option} 的值" if option else "公司名"
        raise PrepUsageError(
            "公司名不能为空。",
            why=f"{given}去掉文件名里不能用的字符后，什么都没剩下。",
            fix="写公司的正式名称，例如 `Fabrikam AI`。",
            code="invalid_company",
        )
    return value


# Labels that never break across lines in the terminal (CJK text otherwise breaks anywhere).
_KEPT = re.compile(
    "单一来源[ \u00a0]·[ \u00a0]同一网站|(?:单一来源|多源印证)(?:[ \u00a0]\\d+)?|（以招聘邮件为准）"
)


def _kept(text: str) -> Text:
    """``text`` with the credibility labels (and their counts) as unbreakable spans."""
    body = Text(text)
    for found in _KEPT.finditer(text):
        body.stylize(ui.KEEP_STYLE, found.start(), found.end())
    return body


def _line(prefix: Text, body: Text, *, indent: int) -> None:
    ui.print_hanging(prefix, body, indent=indent)


def _rows(rows: Sequence[tuple[str, str | Text]]) -> None:
    """Indented ``label  value`` detail lines (DESIGN_SYSTEM §7.4) with a hanging indent."""
    if not rows:
        return
    width = max(cell_len(label) for label, _ in rows)
    for label, value in rows:
        pad = " " * (width - cell_len(label))
        prefix = Text.assemble(" " * _INDENT, (label, "ld.muted"), pad + "  ")
        body = value if isinstance(value, Text) else _kept(_t(value))
        _line(prefix, body, indent=_INDENT + width + 2)


def _print_block(renderable: Any) -> None:
    """``renderable`` (a table) indented by two columns, every line without trailing spaces."""
    console = ui.get_console()
    options = console.options.update(width=max(20, console.width - _INDENT))
    for segments in console.render_lines(renderable, options, pad=False):
        line = Text.assemble(*((seg.text, seg.style or "") for seg in segments if not seg.control))
        line.rstrip()
        console.print(Text.assemble(" " * _INDENT, line), soft_wrap=True, crop=False)


def _items(messages: Sequence[str]) -> None:
    """Plain ``- item`` list lines under a result (no status glyph)."""
    for message in messages:
        _line(Text(" " * _INDENT + "- "), _kept(_t(message)), indent=_INDENT + 2)


def _warnings(messages: Sequence[str]) -> None:
    """``! message`` lines in the warning style, indented under the result."""
    token = ui.LEVEL_TOKENS["warning"]
    for message in messages:
        prefix = Text.assemble(" " * _INDENT, (ui.glyph(token), token.rich_style), " ")
        _line(prefix, Text(_t(message)), indent=_INDENT + 2)


# A short CJK lead-in right before a command (``岗位详情：``) never breaks inside.
_LEAD_IN = re.compile("[\u3400-\u9fff]{1,6}[：:]$")


def _next_step(*parts: str) -> None:
    """``下一步：…`` (``ui.print_next_step``) — parts alternate plain text and commands (odd
    positions are commands: ``ld.cmd``, never split across lines)."""
    body = Text()
    for index, part in enumerate(parts):
        text = _t(part)
        start = len(body)
        body.append(text, "ld.cmd" if index % 2 else "")
        lead = _LEAD_IN.search(text) if not index % 2 and index + 1 < len(parts) else None
        if lead:
            body.stylize(ui.KEEP_STYLE, start + lead.start(), start + lead.end())
    ui.print_next_step(body, indent=_INDENT)


def _vault_rel(path: Path, settings: Settings) -> str:
    try:
        return path.resolve().relative_to(settings.paths.root.resolve()).as_posix()
    except ValueError:
        return str(path)


def _confined(
    path: Path, settings: Settings, *, root: Path, option: str, must_exist: bool, what: str
) -> Path:
    """``path`` when it is a ``.json`` file inside ``root`` (symlinks resolved), else exit 2.

    A relative path is tried against the current directory, then the vault root. With
    ``must_exist`` a missing file is a ``file_not_found`` error (exit 4).
    """
    given = path.expanduser()
    shown_root = _vault_rel(root, settings)
    if given.suffix.lower() != ".json":
        raise PrepUsageError(
            f"{option} 的{what}必须是 .json 文件。",
            why=f"收到 {path}。",
            fix=f"改用 vault/{shown_root}/ 里的 .json 文件。",
            code="not_json",
        )
    candidates = (
        [given] if given.is_absolute() else [Path.cwd() / given, settings.paths.root / given]
    )
    allowed = root.resolve()
    inside = [c for c in candidates if c.resolve().is_relative_to(allowed)]
    if not inside:
        raise PrepUsageError(
            f"{option} 的{what}必须放在 vault 的 {shown_root}/ 目录里。",
            why=f"收到 {path}；为了不碰到你的其他文件，这个选项只读写 vault/{shown_root}/。",
            fix=f"把文件放到 vault/{shown_root}/ 里，再写成 `{shown_root}/<文件名>.json`。",
            code="path_not_allowed",
        )
    if not must_exist:
        return inside[0]
    for candidate in inside:
        if candidate.is_file():
            return candidate
    raise SchemaValidationError(
        f"找不到{what} {path}。",
        why=f"{shown_root}/ 里没有这个文件。",
        fix=f"确认文件名，或把文件放到 vault/{shown_root}/ 里再运行。",
        code="file_not_found",
        title=f"找不到{what}",
        details={"path": str(path)},
    )


def _fixture_file(path: Path | None) -> Path | None:
    if path is not None and path.suffix.lower() != ".json":
        raise PrepUsageError(
            "`--fixture` 录制的搜索结果必须是 .json 文件。",
            why=f"收到 {path}。",
            fix="改用 `landed intel search --out` 写出的 .json 文件。",
            code="not_json",
        )
    return path


def _embedder(settings: Settings, *, enabled: bool) -> Embedder | None:
    """OpenAI embeddings for STAR matching — only with ``OPENAI_EMBEDDING_MODEL`` and a key."""
    if not enabled or not settings.openai_embedding_model or settings.openai_api_key is None:
        return None
    from landed_agent.llm import LLMClient  # noqa: PLC0415 - only when embeddings are on

    client = LLMClient(settings)
    model = settings.openai_embedding_model

    def embed(texts: list[str]) -> list[list[float]]:
        return client.embed(texts, purpose="star_match", model=model)

    return embed


def _pages_next_to(fixture: Path | None) -> Path | None:
    if fixture is None:
        return None
    pages = fixture.parent / _FIXTURE_PAGES
    return pages if (pages / "index.json").is_file() else None


def _is_within(path: Path, root: Path) -> bool:
    """``path`` is ``root`` or below it, by file identity rather than spelling.

    macOS volumes are case-insensitive, so ``VAULT/…`` and ``vault/…`` are the same folder;
    comparing ``(st_dev, st_ino)`` of every parent catches that and symlinks alike.
    """
    resolved = path.resolve()
    if resolved.is_relative_to(root.resolve()):
        return True
    try:
        target = root.stat()
    except OSError:
        return False
    for candidate in (resolved, *resolved.parents):
        try:
            found = candidate.stat()
        except OSError:
            continue
        if (found.st_dev, found.st_ino) == (target.st_dev, target.st_ino):
            return True
    return False


def _outside_vault(pages: Path, settings: Settings, option: str) -> Path:
    """``pages`` unless it resolves (symlinks too) inside the vault: exit 2 ``fixture_in_vault``.

    Anything in the vault can be written by the agent; recorded pages there could carry an
    invented interview question to 多源印证.
    """
    if _is_within(pages, settings.paths.root):
        raise PrepUsageError(
            f"{option} 的录制网页在 vault 里，不能用。",
            why="vault 里的文件 Claude 可以直接改写；放在那里的录制网页可能被换成编出来的面经，"
            "再被当成多源印证。",
            fix="把录制网页的目录放到 vault 外面再运行；要联网抓取就去掉这个选项。",
            code="fixture_in_vault",
            details={"path": str(pages)},
        )
    return pages


def _fixture_fetcher(
    fixture: Path | None, fixture_dir: Path | None, settings: Settings
) -> Fetcher | None:
    """``--fixture-dir``, else the ``pages/`` folder next to ``--fixture``; None = live crawler.

    Recorded data is offline, always: a ``--fixture`` without recorded pages is a usage error
    (exit 2), never a reason to fall back to the live crawler, and a :class:`FixtureFetcher`
    reports an unknown URL as missing instead of fetching it. Recorded pages inside the vault
    are refused (``fixture_in_vault``, exit 2).
    """
    if fixture_dir is not None:
        return FixtureFetcher(_outside_vault(fixture_dir, settings, "`--fixture-dir`"))
    if fixture is None:
        return None
    pages = _pages_next_to(fixture)
    if pages is None:
        raise PrepUsageError(
            "`--fixture` 旁边没有录制的网页。",
            why="`--fixture` 表示完全离线：网页也必须来自录制数据，不会联网抓取；"
            f"没有找到 {_local(fixture.parent / _FIXTURE_PAGES / 'index.json')}。",
            fix="加 `--fixture-dir <录制网页的目录>`，或把网页录制到结果文件旁边的 "
            "`pages/`（含 `index.json`）；要联网就去掉 `--fixture`。",
            code="fixture_without_pages",
        )
    return FixtureFetcher(_outside_vault(pages, settings, "`--fixture` 旁边 `pages/`"))


def _offline_only_interactive(**options: Path | bool | None) -> None:
    """Recorded data (``--fixture`` / ``--fixture-dir`` / ``--offline``) is refused in headless
    runs (exit 2)."""
    used = [f"`--{name.replace('_', '-')}`" for name, value in options.items() if value]
    if used and is_headless():
        raise PrepUsageError(
            f"无人值守模式下不能用录制数据（{' / '.join(used)}）。",
            why="定时任务只用真实的搜索和抓取；录制文件可以被换成任意网址，没人看着时不接受。",
            fix="去掉这些选项；离线试跑请在你自己的终端里运行（不设 `LANDED_HEADLESS`）。",
            code="fixture_in_headless",
        )


def _when(target: date | None, today: date, *, deadline: bool) -> str:
    if target is None:
        return "未定（加 --date YYYY-MM-DD 重新生成）"
    return f"{target.isoformat()}（{countdown_text(target, today, deadline=deadline)}）"


def _local(path: Path) -> str:
    """``path`` relative to the current directory when it is inside it (shorter commands)."""
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return str(path)


def _company_flag(company: str | None) -> str:
    return f" --company {shlex.quote(company)}" if company else ""


# ── trusted search results ──────────────────────────────────────────────────────────────────
# A live `intel fetch --from` (pre-approved for /prep) only follows results files that
# `intel search` itself wrote with a real provider: their sha256 is recorded in the state
# database. Hand-written or edited files, fixture results and anything outside
# `.landed/intel/search/` can still be fetched offline (`--fixture-dir`), never live.


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _record_results(settings: Settings, path: Path, provider: str, raw: bytes) -> None:
    """Record ``raw`` (the bytes ``intel search`` serialised and wrote to ``path``) as live."""
    rel = _vault_rel(path, settings)
    with closing(db.connect(settings.db_path)) as conn:
        db.migrate(conn)
        with conn:
            conn.execute(
                "INSERT INTO intel_results (path, sha256, provider, written_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(path) DO UPDATE SET sha256 = excluded.sha256, "
                "provider = excluded.provider, written_at = excluded.written_at",
                (
                    rel,
                    _digest(raw),
                    provider,
                    datetime.now(UTC).isoformat(timespec="seconds"),
                ),
            )


def _untrusted(path: Path, settings: Settings, why: str) -> SchemaValidationError:
    shown = _vault_rel(path, settings)
    return SchemaValidationError(
        f"`{shown}` 不是 `landed intel search` 联网写出的原始结果，不能直接用来联网抓取。",
        why=why,
        fix="重新运行 `landed intel search` 再用它打印的 `--from` 路径；要抓的网址不在结果里时，"
        "单独运行 `landed intel fetch <url>`（可以写多个网址，会先请你确认）；"
        "离线数据请加 `--fixture-dir`。",
        code="untrusted_results",
        title="搜索结果文件不可信",
        details={"path": shown},
    )


def _recorded_sha(settings: Settings, path: Path) -> str | None:
    """The sha256 the ledger holds for ``path`` (None: not written by a live ``intel search``)."""
    with closing(db.connect(settings.db_path)) as conn:
        db.migrate(conn)
        row = conn.execute(
            "SELECT sha256 FROM intel_results WHERE path = ?", (_vault_rel(path, settings),)
        ).fetchone()
    return str(row["sha256"]) if row is not None else None


def _trusted_results(settings: Settings, path: Path) -> list[SearchResult]:
    """The results of ``path`` if `intel search` wrote it live and nobody changed it since."""
    if not path.resolve().is_relative_to((settings.paths.state_dir / "intel" / "search").resolve()):
        raise _untrusted(path, settings, "联网抓取只接受 `.landed/intel/search/` 里的搜索结果。")
    raw = path.read_bytes()
    sha = _recorded_sha(settings, path)
    if sha is None:
        raise _untrusted(path, settings, "这个文件不是 `landed intel search` 联网搜索写出的。")
    if sha != _digest(raw):
        raise _untrusted(path, settings, "文件在 `landed intel search` 写出之后被改过。")
    return results_from_bytes(raw, path)


# ── intel search ────────────────────────────────────────────────────────────────────────────


_FIXTURE_SUFFIX = "_fixture"


def _results_path(settings: Settings, company: str, out: Path | None, *, fixture: bool) -> Path:
    """``--out``, else ``search/<date>_<slug>.json`` (``…_fixture.json`` for recorded results).

    Recorded results never overwrite a file a live ``intel search`` recorded (exit 5
    ``live_results_exist``), so they cannot slip into a later live ``intel fetch --from``.
    """
    search = settings.paths.state_dir / "intel" / "search"
    if out is not None:
        path = _confined(
            out, settings, root=search, option="`--out`", must_exist=False, what="结果文件"
        )
    else:
        stamp = config_today(settings).isoformat()
        slug = vault_io.slugify(company, max_len=40) or "company"
        path = search / f"{stamp}_{slug}{_FIXTURE_SUFFIX if fixture else ''}.json"
    if fixture and _recorded_sha(settings, path) is not None:
        shown = _vault_rel(path, settings)
        raise ConfirmationRequired(
            f"`{shown}` 是联网搜索的结果，录制的结果不能覆盖它。",
            why="覆盖后，联网抓取会把录制文件里的网址当成真实搜索结果去抓。",
            fix=f"去掉 `--out`（录制结果默认写到 `…{_FIXTURE_SUFFIX}.json`），"
            "或换一个新的 `--out` 文件名。",
            code="live_results_exist",
            title="不能覆盖联网搜索结果",
            details={"path": shown},
        )
    return path


def _result_row(result: SearchResult) -> dict[str, Any]:
    return result.model_dump(mode="json")


@intel_app.command("search", help="搜索面经、题目和流程（Tavily / Exa / 离线数据）。Search intel.")
def search_command(  # noqa: PLR0917 - Typer maps parameters to CLI options
    ctx: typer.Context,
    company: Annotated[str, typer.Argument(metavar="<公司>", help="公司名。Company name.")],
    role: Annotated[str | None, typer.Option("--role", help="岗位名称。Role title.")] = None,
    stage: Annotated[
        str | None,
        typer.Option(
            "--stage",
            callback=_stage_value,
            metavar=_STAGE,
            help=f"面试阶段。Interview stage.\n\n{_STAGE_VALUES}",
        ),
    ] = None,
    fixture: Annotated[
        Path | None,
        typer.Option(
            "--fixture",
            exists=True,
            dir_okay=False,
            readable=True,
            help="用录制的搜索结果 JSON 代替联网搜索。 Offline results.",
        ),
    ] = None,
    max_results: Annotated[
        int, typer.Option("--max-results", min=1, max=20, help=_RESULTS_HELP)
    ] = 5,
    days: Annotated[int | None, typer.Option("--days", min=1, help=_DAYS_HELP)] = None,
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            dir_okay=False,
            help="结果 JSON，必须在 vault 的 .landed/intel/search/ 里。Results file.",
        ),
    ] = None,
) -> None:
    """Search the web for interview intel and save the results for ``intel fetch``."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    _company_value(company)
    _offline_only_interactive(fixture=fixture)
    fixture = _fixture_file(fixture)
    _fixture_fetcher(fixture, None, settings)  # recorded results need recorded pages (offline)
    path = _results_path(settings, company, out, fixture=fixture is not None)
    client: SearchClient = FixtureSearch(fixture) if fixture else get_search_client(settings)
    queries = build_intel_queries(company, role, stage)
    errors: list[str] = []
    results = search_all(
        client,
        queries,
        max_results=max_results,
        days=days,
        min_interval_s=0.0 if fixture else 1.0,
        errors=errors,
    )
    rows = [_result_row(result) for result in results]
    payload_file = {
        "company": company,
        "role": role or "",
        "stage": stage or "",
        "provider": client.name,
        "queries": queries,
        "results": rows,
    }
    text = json.dumps(payload_file, ensure_ascii=False, indent=2)
    vault_io.atomic_write_text(path, text)  # UTF-8, newlines untouched: these exact bytes
    if fixture is None:  # only live results may later drive a live `intel fetch --from`
        _record_results(settings, path, client.name, text.encode("utf-8"))
    shown = _vault_rel(path, settings)
    suspicious = sum(1 for result in results if result.suspicious)
    payload = {
        "company": company,
        "role": role or "",
        "stage": stage or "",
        "provider": client.name,
        "queries": queries,
        "count": len(results),
        "suspicious": suspicious,
        "results": rows,
        "errors": errors,
        "results_path": shown,
        "results_file": str(path.resolve()),
    }
    pages = _pages_next_to(fixture)

    def human() -> None:
        provider = _PROVIDERS.get(client.name, client.name)
        summary = f"（{provider}，{len(queries)} 条查询）"
        if results:
            _success(f"找到 {len(results)} 条搜索结果{summary}", where=shown, link=path)
        else:
            _warning_line(f"没有找到搜索结果{summary}")
            _rows([("结果文件", shown)])
        lines = []
        for result in results[:_SHOWN]:
            when = f" · {result.published.isoformat()}" if result.published else ""
            flag = INJECTION_MARK if result.suspicious else ""
            lines.append(f"{host_of(result.url)} · {result.title or result.url}{when}{flag}")
        _items(lines)
        if len(results) > _SHOWN:
            _rows([("其余", f"{len(results) - _SHOWN} 条见结果文件")])
        _warnings(errors)
        if results:
            command = f"landed intel fetch --from {shlex.quote(shown)}"
            if pages is not None:
                command += f" --fixture-dir {shlex.quote(_local(pages))}"
            _next_step("抓取网页：", command)
        else:
            _next_step("换个说法再搜，例如加上 ", "--role", " 或去掉 ", "--days")

    ui.emit(payload, json_mode=flags.json, human=human)


# ── intel fetch ─────────────────────────────────────────────────────────────────────────────


def _results_company(path: Path) -> str | None:
    """The ``company`` a results file was searched for (only to name the job in a hint)."""
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None
    company = data.get("company") if isinstance(data, dict) else None
    return company if isinstance(company, str) and company.strip() else None


def _doc_row(doc: IntelDoc, settings: Settings, *, with_text: bool) -> dict[str, Any]:
    row = doc.model_dump(mode="json", exclude={"markdown", "cache_path"})
    cache = Path(doc.cache_path) if doc.cache_path else None
    row["cache_path"] = _vault_rel(cache, settings) if cache else None
    row["cache_file"] = str(cache.resolve()) if cache else None
    if with_text:
        row["markdown"] = doc.markdown
    return row


def _failed_rows(failed: Sequence[IntelDoc]) -> list[dict[str, Any]]:
    return [{"url": doc.requested_url or doc.url, "error": doc.error} for doc in failed]


@intel_app.command("fetch", help="抓取网页正文并清洗（缓存 7 天）。Fetch and clean pages.")
def fetch_command(  # noqa: PLR0917 - Typer maps parameters to CLI options
    ctx: typer.Context,
    urls: Annotated[
        list[str] | None, typer.Argument(metavar=f"{cli_help.URL}...", help="要抓取的网址。URLs.")
    ] = None,
    from_file: Annotated[
        Path | None,
        typer.Option(
            "--from",
            dir_okay=False,
            help="`intel search` 写出的结果 JSON。 Results file.",
        ),
    ] = None,
    fixture_dir: Annotated[
        Path | None,
        typer.Option(
            "--fixture-dir",
            exists=True,
            file_okay=False,
            help="录制的网页目录（含 index.json）。 Offline pages.",
        ),
    ] = None,
    limit: Annotated[int, typer.Option("--limit", min=1, max=50, help=_PAGES_HELP)] = _FETCH_LIMIT,
    refresh: Annotated[
        bool, typer.Option("--refresh", help="忽略缓存，重新抓取。Ignore the cache.")
    ] = False,
    with_text: Annotated[
        bool, typer.Option("--with-text", help="在 JSON 里带上清洗后的正文。 Include text.")
    ] = False,
) -> None:
    """Fetch pages as cleaned Markdown into ``vault/.landed/intel/`` (7-day cache).

    Recorded pages (``--fixture-dir``, outside the vault) are cached apart, in
    ``vault/.landed/intel/offline/``, which a live fetch never reads.
    """
    flags = ui.app_context(ctx)
    settings = get_settings()
    _offline_only_interactive(fixture_dir=fixture_dir)
    if fixture_dir is not None:
        _outside_vault(fixture_dir, settings, "`--fixture-dir`")
    wanted = list(urls or [])
    company: str | None = None
    if from_file is not None and wanted:
        # `intel fetch --from:*` is pre-approved for /prep; extra URLs must not ride along.
        raise PrepUsageError(
            "`--from` 不能和网址一起用。",
            why="`--from` 只抓取搜索结果里的网址；另外的网址需要单独运行，由你确认后再抓。",
            fix="去掉网址只用 `--from`，或者去掉 `--from` 单独运行 `landed intel fetch <url>`"
            "（可以写多个网址）。",
            code="urls_with_from",
        )
    if from_file is not None:
        found = _confined(
            from_file,
            settings,
            root=settings.paths.state_dir,
            option="`--from`",
            must_exist=True,
            what="搜索结果文件",
        )
        results = load_results(found) if fixture_dir else _trusted_results(settings, found)
        wanted += [result.url for result in results]
        company = _results_company(found)
    wanted = list(dict.fromkeys(wanted))
    if not wanted:
        raise PrepUsageError(
            "没有要抓取的网址。",
            why="既没有给网址，也没有用 `--from` 指定搜索结果（或者结果文件里没有网址）。",
            fix="运行 `landed intel fetch <url>`（可以写多个网址）"
            "或 `landed intel fetch --from <results.json>`。",
            code="no_urls",
            title="缺少网址",
        )
    fetcher = FixtureFetcher(fixture_dir) if fixture_dir else None
    cache_dir = intel_cache_dir(settings.paths.state_dir, offline=fixture_dir is not None)
    docs = fetch_markdown(
        wanted[:limit],
        cache_dir=cache_dir,
        ttl_days=DEFAULT_TTL_DAYS,
        fetcher=fetcher,
        refresh=refresh,
    )
    good = [doc for doc in docs if doc.ok]
    failed = [doc for doc in docs if not doc.ok]
    if not good:
        raise ExternalServiceError(
            f"{len(docs)} 个网页都没有抓取成功。",
            why="；".join(f"{host_of(doc.url) or doc.url}：{doc.error}" for doc in failed[:3]),
            fix="检查网络后重试；网站拒绝抓取时，在 Claude Code 里用 WebFetch 读取，"
            "再把要点写进 `landed prep build` 的汇总 JSON。",
            code="fetch_failed",
            title="网页抓取失败",
            details={"failed": _failed_rows(failed)},
        )
    payload = {
        "count": len(docs),
        "fetched": len(good),
        "cached": sum(1 for doc in good if doc.from_cache),
        "suspicious": sum(1 for doc in good if doc.suspicious),
        "skipped": max(0, len(wanted) - limit),
        "failed": _failed_rows(failed),
        "offline": fixture_dir is not None,
        "cache_dir": _vault_rel(cache_dir, settings),
        "vault": str(settings.paths.root.resolve()),
        "docs": [_doc_row(doc, settings, with_text=with_text) for doc in docs],
    }
    job = _job_for(settings, company)

    def human() -> None:
        cached = payload["cached"]
        _success(
            f"抓取了 {len(good)}/{len(docs)} 个网页（其中 {cached} 个来自缓存）",
            where=_vault_rel(cache_dir, settings),
            link=cache_dir,
        )
        lines = []
        for doc in good:
            mark = INJECTION_MARK if doc.suspicious else ""
            lines.append(f"{host_of(doc.url)} · {doc.title or doc.url} · {doc.chars} 字{mark}")
        _items(lines)
        _warnings([f"{doc.requested_url or doc.url}：{doc.error}" for doc in failed])
        if payload["skipped"]:
            _rows([("未抓取", f"{payload['skipped']} 个（超过 --limit {limit}）")])
        _next_step("生成备战手册：在 Claude Code 里运行 ", prep_fix(job.job_id if job else None))

    ui.emit(payload, json_mode=flags.json, human=human)


# ── prep run / build ────────────────────────────────────────────────────────────────────────


def _categories(questions: Mapping[str, int], stage: str) -> str:
    """``Coding 3 · System Design 2`` in the doc's order (OA first in an OA doc), no-break
    spaces inside each part (terminal only)."""
    return " · ".join(
        f"{CATEGORY_LABELS[key]} {questions[key]}".replace(" ", _NBSP)
        for key in question_order(stage)
        if questions.get(key) and key in CATEGORY_LABELS
    )


def _credibility(item: Mapping[str, Any]) -> str:
    """``多源印证`` / ``单一来源 · 同一网站`` … (no-break spaces; printed as one unbroken span)."""
    label = str(item.get("credibility") or ("多源印证" if item.get("corroborated") else "单一来源"))
    return label.replace(" ", _NBSP)


def _sites(item: Mapping[str, Any]) -> str:
    sites = [s for s in item.get("sources") or [] if isinstance(s, Mapping)]
    names = dict.fromkeys(str(s.get("site") or "") for s in sites if s.get("counted", True))
    return "、".join(name for name in names if name)


def _render_prep(report: PrepReport, *, headline: str) -> None:
    backup_note = next((w for w in report.warnings if report.backup_path and "备份" in w), None)
    top = [*report.alerts, *([backup_note] if backup_note else [])]
    for line in top:  # a company mismatch pushed past with --force, the backup: first
        _warning_line(line)
    _success(headline, where=report.path, link=Path(report.vault) / report.path)
    star = report.star
    stage_note = STAGE_SOURCE_LABELS.get(report.stage_source, report.stage_source)
    process = report.questions.get("process", 0)
    rows: list[tuple[str, str | Text]] = [
        ("岗位", f"{report.company} · {report.role}" if report.role else report.company),
        ("阶段", f"{report.stage}（{stage_note}）"),
        ("日期", _date_row(report)),
        (
            "情报",
            f"{conclusion_line(report.conclusions - process, process, report.corroborated)}"
            f"；来源 {report.sources} 个{'（录制的离线示例数据）' if report.offline else ''}",
        ),
    ]
    if categories := _categories(report.questions, report.stage):
        rows.append(("题目分类", categories))
    rows += [
        ("STAR", str(star.get("line") or "")),
        ("复习计划", f"{len(report.plan)} 项任务"),
    ]
    if report.today_tasks:
        extra = len(report.today_tasks) - _TOP_SHOWN
        more = f"（另有 {extra} 项，见手册「倒计时计划」）" if extra > 0 else ""
        rows.append(("今天要做", "；".join(report.today_tasks[:_TOP_SHOWN]) + more))
    if report.renamed_from:
        rows.append(("改名", f"已把 {report.renamed_from} 改名为 {report.path}"))
    if report.company_note:
        state = "已更新" if report.company_note_updated else "无变化"
        rows.append(("公司笔记", f"{report.company_note}（{state}）"))
    if report.summary_path:
        rows.append(("情报汇总", report.summary_path))
    if report.backup_path:
        rows.append(("备份", report.backup_path))
    _rows(rows)
    _items([_top_line(item) for item in report.top_questions[:_TOP_SHOWN]])
    _warnings([w for w in report.warnings if w not in top])
    _prep_next_step(report)


def _prep_next_step(report: PrepReport) -> None:
    """After the date: notes + status; gaps: write stories; else open the doc."""
    if report.days_left is not None and report.days_left < 0:
        targets = _next_statuses(report.job_status)
        if report.job_id and targets:
            _next_step(
                f"在手册「我的笔记」记下题目和反馈，再更新岗位状态（<状态> 可填 "
                f"{' / '.join(targets)}）：",
                f"landed vault set-status {report.job_id} <状态>",
            )
        else:
            _next_step("在手册「我的笔记」记下题目和反馈。")
    elif report.gaps:
        _next_step(
            "补写缺口故事（见手册「缺口建议」），然后 ",
            f"landed prep star{_company_flag(report.company)}",
        )
    elif report.job_id:
        _next_step(
            "在 Obsidian 打开手册，按「倒计时计划」复习；岗位详情：",
            f"landed vault show {report.job_id}",
        )
    else:
        _next_step(
            "在 Obsidian 打开手册，按「倒计时计划」复习；STAR 映射：",
            f"landed prep star{_company_flag(report.company)}",
        )


def _next_statuses(status: str | None) -> list[str]:
    """The statuses ``vault set-status`` accepts next from ``status`` (state machine order)."""
    try:
        return [target.value for target in allowed_targets(JobStatus(status or ""))]
    except ValueError:
        return []


_FORCE_HELP = "强制生成，先备份。Force.\n\n公司对不上或会替换 Claude 写的手册时也继续。"


def _date_row(report: PrepReport) -> str:
    """``2026-12-22（还剩 3 天）10:00 PT · 30 分钟`` / ``未定（…）`` (DESIGN_SYSTEM §7.6)."""
    text = _when(report.interview_date, report.generated, deadline=report.stage == "OA")
    if report.interview_date is not None:
        text = with_detail(text, report.date_detail)
    return text


def _top_line(item: Mapping[str, Any]) -> str:
    """``<question>（多源印证：example.com、example.org）``."""
    sites = _sites(item)
    return f"{item.get('text', '')}（{_credibility(item)}{'：' + sites if sites else ''}）"


@prep_app.command(
    "run",
    help="一键：联网搜索面经 → 抓取网页 → 离线启发式汇总 → STAR → 备战手册"
    "（需要 Tavily / Exa Key，或用 --fixture 离线试跑）。Search, fetch and build.",
)
def run_command(  # noqa: PLR0917 - Typer maps parameters to CLI options
    ctx: typer.Context,
    ref: Annotated[str, typer.Argument(metavar=cli_help.JOB_ID, help=_REF_HELP)],
    stage: Annotated[
        str | None,
        typer.Option("--stage", callback=_stage_value, metavar=_STAGE, help=_STAGE_HELP),
    ] = None,
    interview_date: Annotated[
        date | None, typer.Option("--date", parser=_parse_day, help=_DATE_HELP)
    ] = None,
    fixture: Annotated[
        Path | None,
        typer.Option(
            "--fixture",
            exists=True,
            dir_okay=False,
            readable=True,
            help="录制的搜索结果 JSON；同目录的 pages/ 是录制的网页。Offline results.",
        ),
    ] = None,
    fixture_dir: Annotated[
        Path | None,
        typer.Option(
            "--fixture-dir", exists=True, file_okay=False, help="录制的网页目录。 Offline pages."
        ),
    ] = None,
    no_embed: Annotated[
        bool, typer.Option("--no-embed", help="STAR 只用关键词匹配。 Keywords only.")
    ] = False,
    max_results: Annotated[
        int, typer.Option("--max-results", min=1, max=20, help=_RESULTS_HELP)
    ] = 5,
    max_fetch: Annotated[
        int, typer.Option("--max-fetch", min=1, max=30, help=_PAGES_HELP)
    ] = _FETCH_LIMIT,
    days: Annotated[int | None, typer.Option("--days", min=1, help=_DAYS_HELP)] = None,
    force: Annotated[bool, typer.Option("--force", help=_FORCE_HELP)] = False,
) -> None:
    """Run the whole prep pipeline with the offline heuristic summary."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    _offline_only_interactive(fixture=fixture, fixture_dir=fixture_dir)
    fixture = _fixture_file(fixture)
    fetcher = _fixture_fetcher(fixture, fixture_dir, settings)
    offline = fixture is not None or fixture_dir is not None
    report = run_prep(
        settings,
        ref=ref,
        stage=stage,
        interview_date=interview_date,
        search=FixtureSearch(fixture) if fixture else None,
        fetcher=fetcher,
        embed=_embedder(settings, enabled=not (no_embed or offline)),
        max_results=max_results,
        max_fetch=max_fetch,
        days=days,
        min_interval_s=0.0 if fixture else 1.0,
        force=force,
        offline=offline,
    )
    verb = "生成" if report.created else "更新"
    ui.emit(
        report.model_dump(mode="json"),
        json_mode=flags.json,
        human=lambda: _render_prep(report, headline=f"已{verb}备战手册（离线启发式汇总）"),
    )


@prep_app.command("build", help="用情报汇总 JSON 生成备战手册。Build the prep doc from a summary.")
def build_command(  # noqa: PLR0917 - Typer maps parameters to CLI options
    ctx: typer.Context,
    summary: Annotated[
        Path,
        typer.Option(
            "--summary",
            dir_okay=False,
            help="情报汇总 JSON，必须在 vault/.landed/ 里。Intel summary.",
        ),
    ],
    ref: Annotated[
        str | None,
        typer.Argument(metavar=cli_help.JOB_ID, help="job_id、文件名或路径（推荐）。Job ID."),
    ] = None,
    company: Annotated[
        str | None,
        typer.Option("--company", help="没有岗位笔记时按公司生成。Company without a job note."),
    ] = None,
    stage: Annotated[
        str | None,
        typer.Option("--stage", callback=_stage_value, metavar=_STAGE, help=_STAGE_HELP),
    ] = None,
    interview_date: Annotated[
        date | None, typer.Option("--date", parser=_parse_day, help=_DATE_HELP)
    ] = None,
    offline: Annotated[
        bool, typer.Option("--offline", help="按离线网页核对来源（手册会注明）。Offline.")
    ] = False,
    no_embed: Annotated[
        bool, typer.Option("--no-embed", help="STAR 只用关键词匹配。 Keywords only.")
    ] = False,
    force: Annotated[bool, typer.Option("--force", help=_FORCE_HELP)] = False,
) -> None:
    """Write the prep doc, company note sections and the job's ``prep_doc`` from a summary.

    ``--offline`` verifies the summary's sources against the recorded pages in
    ``vault/.landed/intel/offline/`` instead of the live cache, and the doc says so.
    """
    flags = ui.app_context(ctx)
    settings = get_settings()
    _offline_only_interactive(offline=offline)
    _company_value(company, option="`--company`")
    path = _confined(
        summary,
        settings,
        root=settings.paths.state_dir,
        option="`--summary`",
        must_exist=True,
        what="情报汇总文件",
    )
    report = write_prep_report(
        settings,
        ref=ref,
        company=company,
        stage=stage,
        interview_date=interview_date,
        summary=load_summary(path),
        embed=_embedder(settings, enabled=not (no_embed or offline)),
        force=force,
        offline=offline,
    )
    report.summary_path = _vault_rel(path, settings)
    verb = "生成" if report.created else "更新"
    kind = "离线启发式汇总" if report.method == "heuristic" else "情报汇总"
    ui.emit(
        report.model_dump(mode="json"),
        json_mode=flags.json,
        human=lambda: _render_prep(report, headline=f"已{verb}备战手册（{kind}）"),
    )


# ── prep star ───────────────────────────────────────────────────────────────────────────────


def _mapping_payload(mapping: StarMapping, company: str | None) -> dict[str, Any]:
    return {
        "company": company or "",
        "framework": mapping.framework,
        "framework_label": framework_label(mapping.framework),
        "framework_source": mapping.framework_source,
        "method": mapping.method,
        "method_label": METHOD_LABELS.get(mapping.method, mapping.method),
        "stories": mapping.stories,
        "covered": mapping.covered,
        "total": mapping.total,
        "matches": [
            {
                "value": match.value_key,
                "name": match.value_name,
                "stories": [
                    {
                        "story": story.story,
                        "title": story.title,
                        "score": round(story.score, 3),
                        "strength": strength_label(story.score),
                        "reasons": story.reasons,
                        "hint": story.hint,
                    }
                    for story in match.stories
                ],
            }
            for match in mapping.matches
        ],
        "gaps": [
            {"value": gap.value_key, "name": gap.value_name, "suggestion": gap.suggestion}
            for gap in mapping.gaps
        ],
        "notes": mapping.notes,
    }


def _job_for(settings: Settings, company: str | None) -> JobNote | None:
    """The newest active job at ``company``, for the next-step hint."""
    if not company:
        return None
    try:
        records, _ = vault_io.scan_jobs(settings.paths)
    except LandedError:
        return None
    wanted = clean_company_name(company).casefold()
    matches = [
        r.job
        for r in records
        if r.job.company_name.casefold() == wanted and r.job.status.value in _ACTIVE
    ]
    matches.sort(key=lambda job: job.job_id, reverse=True)
    return matches[0] if matches else None


def _star_next_step(settings: Settings, company: str | None, mapping: StarMapping) -> None:
    if mapping.gaps:
        _next_step("补写故事后重新运行 ", "landed prep star" + _company_flag(company))
        return
    job = _job_for(settings, company)
    link = job.prep_doc if job is not None else None
    doc = (link or "").strip().strip("[]").split("|", 1)[0].removesuffix(".md").strip()
    if job is not None and doc:
        # The doc may come from a Claude summary (prep run would stop with exit 5).
        _next_step(f"已有备战手册 {doc}.md；更新它：在 Claude Code 里运行 ", f"/prep {job.job_id}")
    elif job is not None:
        _next_step("生成备战手册：", f"landed prep run {job.job_id}")
    else:
        _next_step("生成备战手册：先用 ", "landed vault list", " 找到岗位，再运行 /prep")


@prep_app.command("star", help="把 STAR 故事映射到公司价值观，找出缺口。Map STAR stories.")
def star_command(
    ctx: typer.Context,
    company: Annotated[
        str | None, typer.Option("--company", help="公司名（读取它的价值观）。Company.")
    ] = None,
    framework: Annotated[
        str | None,
        typer.Option("--framework", metavar="<框架>", help=_FRAMEWORK_HELP),
    ] = None,
    no_embed: Annotated[
        bool, typer.Option("--no-embed", help="只用关键词匹配。 Keywords only.")
    ] = False,
) -> None:
    """Show which STAR story fits each company value and which values have none."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    _company_value(company, option="`--company`")
    try:
        mapping = star_mapping(
            settings,
            company=company,
            framework=framework,
            embed=_embedder(settings, enabled=not no_embed),
        )
    except ConfigError as err:
        if err.code != "unknown_framework":
            raise
        raise PrepUsageError(err.what, why=err.why, fix=err.fix, code=err.code) from err
    payload = _mapping_payload(mapping, company)

    def human() -> None:
        title = f"{company} · " if company else ""
        _success(
            f"{title}{framework_label(mapping.framework)}：{mapping.covered}/{mapping.total} "
            f"个价值观有对应故事（{mapping.stories} 个故事，"
            f"{METHOD_LABELS.get(mapping.method, mapping.method)}）"
        )
        origin = FRAMEWORK_SOURCE_LABELS.get(mapping.framework_source, mapping.framework_source)
        _rows([("框架来源", origin), ("匹配度", STRENGTH_LEGEND.removeprefix("匹配度："))])
        table = ui.make_table()
        table.add_column("价值观", overflow="fold")
        table.add_column("推荐故事", no_wrap=True)  # one story per line, never split
        table.add_column("匹配度", justify="right", no_wrap=True)
        for match in mapping.matches:
            if match.stories:
                names = "\n".join(story.story for story in match.stories)
                best = match.stories[0].score
                table.add_row(Text(_t(match.value_name)), Text(names), Text(strength_text(best)))
            else:
                table.add_row(
                    Text(_t(match.value_name)), Text(_t("—"), style="ld.muted"), Text(_t("—"))
                )
        _print_block(table)
        _warnings([f"{gap.value_name}：{gap.suggestion}" for gap in mapping.gaps])
        _items(mapping.notes)
        _star_next_step(settings, company, mapping)

    ui.emit(payload, json_mode=flags.json, human=human)
