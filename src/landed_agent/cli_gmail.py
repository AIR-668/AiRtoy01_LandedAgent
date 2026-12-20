"""``landed setup gmail`` and ``landed gmail …`` — read-only Gmail sync (INTERFACES §6).

Two Typer apps, registered in ``cli.py``::

    app.add_typer(cli_gmail.setup_app, name="setup")
    app.add_typer(cli_gmail.gmail_app, name="gmail")

* ``setup gmail`` — guided Desktop OAuth for ``gmail.readonly``. It only runs when the user
  invokes it, and refuses in headless mode (``LANDED_HEADLESS=1``).
* ``gmail status`` — credential / token check, no network.
* ``gmail sync [--days N] [--dry-run] [--no-llm] [--fixture PATH [--apply-fixture]]`` — the
  ``/sync-gmail`` workhorse. ``--no-llm`` keeps every subject and snippet on this machine (rules
  only). ``--fixture`` replays recorded messages fully offline (rules only) and is a preview
  unless ``--apply-fixture`` is given in an interactive (non-headless) session.
* ``gmail classify <messages.json>`` — offline debugging of the pre-filter, rules and matching.
"""

from __future__ import annotations

import contextlib
import logging
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Annotated, Any, NamedTuple

import typer
from rich.console import RenderableType
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

from landed_agent import cli_help, ui, vault_io, views
from landed_agent.config import Settings, VaultPaths, get_settings
from landed_agent.config import today as config_today
from landed_agent.dedup_store import DedupStore
from landed_agent.email_classifier import CATEGORY_LABELS, classify_rules
from landed_agent.email_rules import prefilter
from landed_agent.email_sync import JobUpdate, SyncReport, load_companies, match_email, sync_gmail
from landed_agent.errors import ConfirmationRequired, LandedError, MissingCredentialError
from landed_agent.gmail_client import (
    SCOPES,
    SETUP_COMMAND,
    USER_GUIDE_REF,
    CredentialStatus,
    FixtureReader,
    authorize,
    check_client_secrets,
    credential_status,
    fold_quotes,
    get_reader,
    load_credentials,
    load_messages,
    mask_email,
)
from landed_agent.runtime import HEADLESS_ENV, is_headless
from landed_agent.schemas import JobStatus

__all__ = ["HEADLESS_ENV", "WIDE_LAYOUT_COLUMNS", "gmail_app", "setup_app"]

logger = logging.getLogger(__name__)

#: Below this terminal width the sync result uses two lines per job instead of a table.
WIDE_LAYOUT_COLUMNS = 100
_NEXT = ui.NEXT_LABEL
_PENDING_PREVIEW = 5
_ROLE_MIN = 12
_SUMMARY_MIN = 16
_SOON_DAYS = 3
_UPCOMING_DAYS = 7
_FINAL = frozenset({JobStatus.OFFER, JobStatus.REJECTED, JobStatus.GHOSTED})

setup_app = typer.Typer(
    help="一次性设置向导（Gmail 只读授权）。One-time setup wizards.",
    no_args_is_help=True,
)
gmail_app = typer.Typer(
    help="只读 Gmail 同步：分类求职邮件、更新岗位状态。Read-only Gmail sync.",
    no_args_is_help=True,
)


# ── helpers ─────────────────────────────────────────────────────────────────────────────────


def _indent(renderable: RenderableType, left: int = 2) -> Padding:
    return Padding(renderable, (0, 0, 0, left), expand=False)


def _print(renderable: RenderableType, left: int = 2) -> None:
    ui.get_console().print(_indent(renderable, left))


def _next_step(text: str | Text) -> None:
    """``下一步：…`` at column 2; wrapped lines line up after the label (backtick code whole)."""
    ui.print_next_step(text, indent=2)


def _short_path(path: Path | str) -> str:
    """``~/…`` for paths under the home directory (shorter, and no user name on screen)."""
    path = Path(path).expanduser()
    with contextlib.suppress(ValueError, RuntimeError):
        return "~/" + path.resolve().relative_to(Path.home().resolve()).as_posix()
    return str(path)


def _path_text(path: Path | str) -> Text:
    """A short path, clickable (``file://`` link) when it exists."""
    path = Path(path).expanduser()
    text = Text(_short_path(path), style="ld.path", no_wrap=True)
    if path.exists():
        text.stylize(f"link {path.resolve().as_uri()}")
    return text


def _level_text(level: str, message: str) -> Text:
    token = ui.LEVEL_TOKENS[level]
    return Text.assemble((ui.glyph(token), token.rich_style), " ", (message, token.rich_style))


def _headless() -> bool:
    return is_headless()


def _transition_text(old: JobStatus, new: JobStatus) -> Text:
    """``✎ Tailored ▸ # OA`` (``=>`` with ``LANDED_ASCII=1``); one status when unchanged."""
    if old == new:
        return ui.status_text(new.value)
    arrow = "=>" if ui.use_ascii() else "▸"
    return Text.assemble(ui.status_text(old.value), f" {arrow} ", ui.status_text(new.value))


def _countdown(deadline: date, today: date, *, due: bool) -> str:
    """DESIGN_SYSTEM §3.4 wording (``due`` = a deadline, not an appointment)."""
    days = (deadline - today).days
    if days < 0:
        return f"已逾期 {-days} 天" if due else f"已过 {-days} 天"
    if days == 0:
        return "今天截止" if due else "今天"
    if days == 1:
        return "明天截止" if due else "明天"
    return f"还剩 {days} 天"


def _urgency_style(deadline: date, today: date) -> str:
    """§3.4: overdue = error, 0–3 days = warning (bold), 4–7 days = info, later = plain."""
    days = (deadline - today).days
    if days < 0:
        return ui.LEVEL_TOKENS["error"].rich_style
    if days <= _SOON_DAYS:
        return f"bold {ui.LEVEL_TOKENS['warning'].rich_style}"
    if days <= _UPCOMING_DAYS:
        return ui.LEVEL_TOKENS["info"].rich_style
    return ""


def _deadline_text(update: JobUpdate, today: date) -> Text:
    """``OA 截止 2026-12-24（还剩 5 天）``, coloured by urgency (never for final statuses)."""
    if update.deadline is None:
        return Text("")
    label = update.deadline_label or "截止"
    due = "截止" in label
    shown = (
        f"{label} {update.deadline.isoformat()}（{_countdown(update.deadline, today, due=due)}）"
    )
    style = "" if update.to_status in _FINAL else _urgency_style(update.deadline, today)
    return Text(shown, style=style, no_wrap=True)


# ── setup gmail ─────────────────────────────────────────────────────────────────────────────

_CLIENT_STEPS: tuple[tuple[str, str], ...] = (
    (
        "创建项目",
        "打开 https://console.cloud.google.com/ → 顶部的项目选择器 →「新建项目」，"
        "名称随意（例如 landed-agent）→「创建」，并切换到这个项目。",
    ),
    (
        "启用 Gmail API",
        "左侧菜单「API 和服务」→「库」→ 搜索 Gmail API → 打开后点「启用」。",
    ),
    (
        "配置 OAuth 同意屏幕",
        "「API 和服务」→「OAuth 同意屏幕」（新版控制台叫 Google Auth Platform）："
        "用户类型选「外部 External」，发布状态保持「测试 Testing」；"
        "在「测试用户 / Audience」里添加你自己的 Gmail 地址；"
        "添加权限范围（Data Access）时只勾选 …/auth/gmail.readonly。",
    ),
    (
        "创建桌面客户端",
        "「凭据 / Clients」→「创建凭据」→「OAuth 客户端 ID」→ 应用类型选「桌面应用 Desktop app」"
        "→「创建」→「下载 JSON」（文件名类似 client_secret_….json），"
        "放进 Landed Agent 文件夹（有 README.md 的那一层）并改名为下面的文件名。",
    ),
)
_AUTHORIZE_STEP = (
    "授权",
    f"运行 `{SETUP_COMMAND}`：浏览器打开 Google 授权页 → 选择账号 → "
    "看到「Google 尚未验证此应用」时点「继续」（没有这个按钮时先点「高级」，再点"
    "「转至…（不安全）」）→ 确认只读权限 →「继续」。",
)
_PRIVACY_NOTE = "credentials.json 和 token.json 只留在本机：不要发给任何人、上传网盘或提交 Git。"
_CANCEL_NOTE = "按 Ctrl+C 取消；在授权页点「取消」不会授予任何权限。"
_SCOPE_NOTE = (
    "只申请 gmail.readonly：Landed Agent 只读取邮件的发件人、主题、日期和摘要，"
    "不会发送、删除、标记或移动任何邮件。测试状态下的授权 7 天后失效，"
    f"届时重新运行 `{SETUP_COMMAND}` 即可。"
)


def _grid(rows: list[tuple[Text, Text]], *, left: int = 2) -> None:
    """Two aligned columns (label, text); wrapped text stays under its own column."""
    grid = Table.grid(padding=(0, 2))
    grid.add_column(no_wrap=True)
    grid.add_column(overflow="fold")
    for label, text in rows:
        grid.add_row(label, text)
    _print(grid, left)


def _print_guide(settings: Settings, *, need_client: bool) -> None:
    """Steps 1–4 (Google Cloud client) only when ``credentials.json`` is missing."""
    console = ui.get_console()
    console.print(Text("Gmail 只读授权（Google Cloud Desktop OAuth 客户端）", style="ld.title"))
    steps = [*_CLIENT_STEPS, _AUTHORIZE_STEP] if need_client else [_AUTHORIZE_STEP]
    _grid(
        [
            (Text(f"{number}.", style="ld.num"), Text.assemble((title, "ld.title"), "\n", body))
            for number, (title, body) in enumerate(steps, start=1)
        ]
    )
    _grid(
        [
            (Text("客户端文件", style="ld.muted"), _path_text(settings.gmail_credentials_path)),
            (Text("授权文件", style="ld.muted"), _path_text(settings.gmail_token_path)),
            (Text("只读", style="ld.muted"), Text(_SCOPE_NOTE)),
            (Text("隐私", style="ld.muted"), Text(_PRIVACY_NOTE)),
            (Text("取消", style="ld.muted"), Text(_CANCEL_NOTE)),
        ]
    )


class _AccountCheck(NamedTuple):
    """Result of the one ``users.getProfile`` lookup: a masked address or the error."""

    account: str | None
    error: LandedError | None

    @property
    def revoked(self) -> bool:
        """The token no longer works (expired and not refreshable, or revoked)."""
        return isinstance(self.error, MissingCredentialError)

    def error_payload(self) -> dict[str, str] | None:
        """``{"code","what","fix"}`` for ``--json`` (never the address, never Google's text)."""
        if self.error is None:
            return None
        return {"code": self.error.code, "what": self.error.what, "fix": self.error.fix}


def _account_hint(settings: Settings) -> _AccountCheck:
    """The authorised mailbox, masked (``ch…ee@example.com``), or why it cannot be read.

    One read-only ``users.getProfile`` call (it may refresh and re-save the access token, like
    ``gmail sync``); the full address is never printed or logged.
    """
    try:
        address = get_reader(settings).account_email()
    except LandedError as err:
        logger.warning("Could not read the authorised Gmail account: %s", err.what)
        return _AccountCheck(None, err)
    return _AccountCheck(mask_email(address) if address else None, None)


def _headless_error(
    action: str = "进行 Gmail 授权", *, command: str = SETUP_COMMAND
) -> ConfirmationRequired:
    """The refusal of a step that needs you present; ``command`` is the same step to run in your
    own terminal (``landed setup gmail``, or the refused ``gmail sync --apply-fixture``)."""
    return ConfirmationRequired(
        f"无人值守（定时任务）模式下不能{action}。",
        why=f"这一步需要你本人在场确认；设置了 {HEADLESS_ENV}（无人值守运行）时不会执行。",
        fix=f"在你自己的终端里运行 {vault_io.code_span(command)}（不要设置 {HEADLESS_ENV}）。",
        code="headless_not_allowed",
        title="需要你本人操作",
    )


@setup_app.command(
    "gmail",
    help="引导完成 Gmail 只读授权（Desktop OAuth，只勾选 gmail.readonly）。"
    "Guided read-only Gmail OAuth.",
)
def setup_gmail_command(
    ctx: typer.Context,
    force: Annotated[
        bool,
        typer.Option("--force", help="已经授权也重新授权。Re-authorise."),
    ] = False,
    no_browser: Annotated[
        bool,
        typer.Option("--no-browser", help="不打开浏览器，只打印授权链接。Print the URL only."),
    ] = False,
) -> None:
    """Explain the Google Cloud steps, run the local OAuth flow and save ``token.json``."""
    flags = ui.app_context(ctx)
    if _headless():
        raise _headless_error()
    settings = get_settings()
    token_path = settings.gmail_token_path
    base = {"authorized": True, "token_path": str(token_path), "scopes": list(SCOPES)}
    if not force and credential_status(settings).authorized:
        try:
            load_credentials(token_path)
        except MissingCredentialError:
            pass  # expired or revoked: authorise again below
        else:

            def already() -> None:
                ui.print_success("Gmail 已经授权（只读 gmail.readonly），不需要重新授权。")
                _next_step("`landed gmail sync --dry-run` 预览同步结果；需要换账号时加 `--force`。")

            ui.emit({**base, "already_authorized": True}, json_mode=flags.json, human=already)
            return
    if not flags.json:
        _print_guide(settings, need_client=not settings.gmail_credentials_path.is_file())
    check_client_secrets(settings.gmail_credentials_path)
    if not flags.json:
        ui.print_info(
            "正在打开浏览器进行 Google 授权（最多等待 5 分钟）…"
            if not no_browser
            else "等待你在浏览器中完成授权（最多 5 分钟）…"
        )
    redirect = contextlib.redirect_stdout(sys.stderr) if flags.json else contextlib.nullcontext()
    with redirect:  # the OAuth library prints the URL on stdout; keep --json output clean
        authorize(settings.gmail_credentials_path, token_path, open_browser=not no_browser)
    check = _account_hint(settings)

    def human() -> None:
        ui.print_success("Gmail 只读授权完成", where=_short_path(token_path))
        rows = [(Text("权限", style="ld.muted"), Text("gmail.readonly（只读）· 文件权限 600"))]
        if check.account:
            rows.append((Text("账号", style="ld.muted"), Text(check.account)))
        elif check.error is not None:
            rows.append((Text("账号", style="ld.muted"), _level_text("warning", check.error.what)))
        _grid(rows)
        if check.error is not None:
            _next_step(check.error.fix)
            return
        if check.account:
            ui.print_info("请确认这是你的求职邮箱；不是的话运行 `landed setup gmail --force`。")
        _next_step("`landed gmail sync --dry-run` 预览同步结果，确认无误后再运行 `/sync-gmail`。")

    ui.emit(
        {
            **base,
            "already_authorized": False,
            "account": check.account,
            "account_error": check.error_payload(),
        },
        json_mode=flags.json,
        human=human,
    )


# ── gmail status ────────────────────────────────────────────────────────────────────────────


def _status_next(status: CredentialStatus) -> str | None:
    if _not_set_up(status):
        return (
            f"需要同步 Gmail 时，按 {USER_GUIDE_REF}创建 Desktop OAuth 客户端，"
            f"然后运行 `{SETUP_COMMAND}`（只读授权）"
        )
    if not status.authorized:
        return f"运行 `{SETUP_COMMAND}` 完成只读授权"
    if status.expired and not status.has_refresh_token:
        return f"运行 `{SETUP_COMMAND} --force` 重新授权"
    return None


def _not_set_up(status: CredentialStatus) -> bool:
    """Gmail was never set up: optional, nothing is broken (``landed doctor`` says i too)."""
    return not status.credentials_exists and not status.token_exists


def _usable(status: CredentialStatus) -> bool:
    return status.authorized and not (status.expired and not status.has_refresh_token)


def _check_rows(status: CredentialStatus) -> list[tuple[bool | None, str, str]]:
    """``(ok, label, detail)`` per check; ok None = a warning that does not block syncing."""
    rows: list[tuple[bool | None, str, str]] = []
    if status.credentials_ok:
        rows.append((True, "OAuth 客户端", Path(status.credentials_path).name))
    elif status.credentials_exists:
        rows.append((False, "OAuth 客户端", status.credentials_problem or "文件无效"))
    elif status.authorized:
        rows.append((None, "OAuth 客户端", "未找到 credentials.json（已有授权，暂不需要）"))
    else:
        rows.append((False, "OAuth 客户端", "未找到 credentials.json"))
    if not status.token_exists:
        rows.append((False, "授权文件", "未找到 token.json"))
    elif status.token_problem:
        rows.append((False, "授权文件", status.token_problem))
    else:
        fixed = "（已从不安全的权限修复）" if status.token_mode_fixed else ""
        name = Path(status.token_path).name
        rows.append((True, "授权文件", f"{name} · 权限 {status.token_mode}{fixed}"))
        rows.append((True, "权限范围", "gmail.readonly（只读）"))
        if status.expired:
            rows.append(
                (None, "访问令牌", "已过期，同步时会自动刷新")
                if status.has_refresh_token
                else (False, "访问令牌", "已过期且无法刷新")
            )
    return rows


@gmail_app.command(
    "status",
    help="检查 Gmail 授权状态（默认不联网）。Show the Gmail authorisation state.",
)
def status_command(
    ctx: typer.Context,
    check_account: Annotated[
        bool,
        typer.Option(
            "--check-account",
            help="会联网：读取授权的邮箱（打码），可能刷新 token。Show the account.",
        ),
    ] = False,
) -> None:
    """Report credentials.json / token.json; ``--check-account`` adds one read-only API call."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    status = credential_status(settings)
    check = _account_hint(settings) if check_account and _usable(status) else None
    ready = _usable(status) and not (check is not None and check.revoked)
    next_step = _status_next(status)
    if check is not None and check.error is not None:
        next_step = check.error.fix
    processed: int | None = None
    if settings.db_path.exists():
        with DedupStore(settings.db_path) as store:
            processed = store.stats()["processed_emails"]
    data: dict[str, Any] = {
        **status.model_dump(mode="json"),
        "authorized": status.authorized,
        "ready": ready,
        "lookback_days": settings.gmail_lookback_days,
        "processed_emails": processed,
        "account": check.account if check else None,
        "account_error": check.error_payload() if check else None,
        "next_step": next_step,
    }

    def human() -> None:
        console = ui.get_console()
        console.print(Text("Gmail 授权状态", style="ld.title"))
        grid = Table.grid(padding=(0, 2))
        grid.add_column(no_wrap=True)
        grid.add_column(no_wrap=True)
        grid.add_column(overflow="fold")
        optional = _not_set_up(status)
        for ok, label, detail in _check_rows(status):
            level = "success" if ok else ("warning" if ok is None else "error")
            token = ui.LEVEL_TOKENS["info" if optional else level]
            grid.add_row(Text(ui.glyph(token), style=token.rich_style), Text(label), Text(detail))
        if check is not None:
            level = "success" if check.account else ("error" if check.revoked else "warning")
            token = ui.LEVEL_TOKENS[level]
            missing = "Gmail 没有返回邮箱地址"
            detail = check.account or (check.error.what if check.error else missing)
            grid.add_row(Text(ui.glyph(token), style=token.rich_style), Text("账号"), Text(detail))
        sync = f"回溯 {settings.gmail_lookback_days} 天"
        if processed is not None:
            sync += f" · 已处理邮件 {processed} 封"
        grid.add_row(Text(""), Text("同步", style="ld.muted"), Text(sync, style="ld.muted"))
        _print(grid)
        if ready:
            ui.print_success("已授权（只读），可以同步 Gmail")
        elif status.authorized:
            ui.print_level("error", "授权已过期或已失效，暂时不能同步 Gmail")
        elif optional:  # the same level and words as `landed doctor`
            ui.print_info("未设置（可选）：还没有 credentials.json 和授权")
        else:
            ui.print_level("error", "尚未授权，暂时不能同步 Gmail")
        if next_step:
            _next_step(next_step)
        elif not check_account:
            _next_step("想确认授权的是哪个邮箱：`landed gmail status --check-account`")

    ui.emit(data, json_mode=flags.json, human=human)


# ── gmail sync ──────────────────────────────────────────────────────────────────────────────


def _note_text(update: JobUpdate) -> Text:
    if not update.updated:
        return Text("已记录过，无需更新", style="ld.muted")
    return Text(update.summary)


def _table_gaps(columns: int) -> int:
    """Cells between the columns of :func:`ui.make_table` (padding 1 + divider + padding 1)."""
    return 3 * (columns - 1)


def _fixed_column(table: Table, header: str, width: int, **kwargs: Any) -> None:
    table.add_column(header, width=width, no_wrap=True, overflow="ellipsis", **kwargs)


def _jobs_table(report: SyncReport, today: date, width: int) -> Table:
    """One row per job. Status and deadline are never cut; the note goes first, then the role."""
    status_cells = [_transition_text(u.from_status, u.to_status) for u in report.jobs]
    deadline_cells = [_deadline_text(u, today) for u in report.jobs]
    notes = [_note_text(u) for u in report.jobs]
    headers = ("公司", "岗位", "状态", "截止 / 面试日", "说明")
    head_w = [Text(h).cell_len for h in headers]
    company_w = max(head_w[0], *(Text(u.company).cell_len for u in report.jobs))
    role_full = max(head_w[1], *(Text(u.role).cell_len for u in report.jobs))
    status_w = max(head_w[2], *(c.cell_len for c in status_cells))
    deadline_w = max(head_w[3], *(c.cell_len for c in deadline_cells))
    note_full = max(head_w[4], *(c.cell_len for c in notes))
    base = company_w + status_w + deadline_w
    avail = width - 2 - _table_gaps(len(headers))  # minus the indent
    role_w = min(role_full, max(_ROLE_MIN, avail - base - _SUMMARY_MIN))
    note_w = min(note_full, avail - base - role_w)
    show_note = note_w >= _SUMMARY_MIN
    if not show_note:  # no room for a useful note: give it to the role
        role_w = min(role_full, max(_ROLE_MIN, avail + _table_gaps(2) - base))
    table = ui.make_table()
    _fixed_column(table, headers[0], company_w)
    _fixed_column(table, headers[1], role_w)
    _fixed_column(table, headers[2], status_w)
    _fixed_column(table, headers[3], deadline_w)
    if show_note:
        _fixed_column(table, headers[4], note_w)
    for update, status, deadline, note in zip(
        report.jobs, status_cells, deadline_cells, notes, strict=True
    ):
        cells = [Text(update.company), Text(update.role), status, deadline]
        table.add_row(*cells, *([note] if show_note else []))
    return table


def _print_jobs_narrow(report: SyncReport, today: date, width: int) -> None:
    """Two lines per job: ``Company · Role…`` / ``✎ Tailored ▸ # OA   OA 截止 …``."""
    console = ui.get_console()
    for update in report.jobs:
        head = Text.assemble((update.company, "ld.title"), " · ", update.role)
        head.truncate(max(width - 2, 10), overflow="ellipsis")
        _print(head)
        line = _transition_text(update.from_status, update.to_status)
        deadline = _deadline_text(update, today)
        if deadline:
            line.append("   ")
            line.append_text(deadline)
        elif not update.updated:
            line.append("   ")
            line.append_text(_note_text(update))
        console.print(_indent(line, 4))


def _print_blocked(report: SyncReport) -> None:
    """Jobs whose e-mail implied a status change that was not made (and why)."""
    for update in report.jobs:
        for reason in dict.fromkeys(update.blocked):
            # options first: the <状态> placeholder is the last word, so a pasted command is
            # always a shell parse error (`<状态> --force` would redirect into a file `--force`)
            ui.print_warning(
                f"{update.company}：状态未改（{reason}）",
                fix="如果这封邮件确实是最新进展，由你确认后运行 "
                f"`landed vault set-status --force {update.job_id} <状态>`",
            )


def _headline(report: SyncReport) -> None:
    if report.dry_run:
        ui.print_warning(
            f"试运行：将更新 {report.updated_jobs} 个岗位 · {len(report.pending)} 封邮件待你确认"
            "（没有写入任何文件）"
        )
    elif report.updated_jobs or report.new_pending:
        ui.print_success(
            f"Gmail 同步完成：更新 {report.updated_jobs} 个岗位 · "
            f"{report.new_pending} 封新邮件待你确认"
        )
    else:
        ui.print_success(
            f"没有新的求职邮件（扫描 {report.scanned} 封，{report.already_processed} 封已处理过）"
        )
    stats = (
        f"扫描 {report.scanned} 封 · 预过滤 {report.prefiltered_out} · "
        f"已处理过 {report.already_processed} · 查询 {report.queries} 条 · "
        f"回溯 {report.lookback_days} 天"
    )
    if report.resolved:
        stats += f" · 已勾选确认 {report.resolved}"
    if report.cost_usd:
        stats += f" · 模型分类花费 {ui.usd(report.cost_usd)}"
    _print(Text(stats, style="ld.muted"))


def _briefing_text(report: SyncReport, vault: VaultPaths) -> Text:
    """``vault/05_Daily_Briefings/<day>_Briefing.md`` as a clickable link."""
    path = Path(report.briefing_path or "")
    try:
        shown = (
            Path(vault.root.name) / path.resolve().relative_to(vault.root.resolve())
        ).as_posix()
    except ValueError:
        shown = _short_path(path)
    text = Text(shown, style="ld.path", no_wrap=True)
    if path.exists():
        text.stylize(f"link {path.resolve().as_uri()}")
    return text


def _print_pending(report: SyncReport, vault: VaultPaths) -> None:
    console = ui.get_console()
    if report.dry_run:
        items = report.pending
        ui.print_warning(f"{len(items)} 封邮件待你确认（试运行：没有写入晨报）")
    else:
        items = [item for item in report.pending if not item.seen_before]
        if items:
            older = report.open_pending - len(items)
            message = f"{len(items)} 封新邮件待你确认，已写入今日晨报" + (
                f"（共 {report.open_pending} 封未确认）" if older > 0 else ""
            )
            line = _level_text("warning", message)
        else:
            line = _level_text("info", f"今日晨报仍有 {report.open_pending} 封待你确认")
        if report.briefing_path:
            line.append("  ")
            line.append_text(_briefing_text(report, vault))
        console.print(line)
    if not items:
        return
    grid = Table.grid(padding=(0, 2))
    grid.add_column(no_wrap=True, style="ld.muted")
    grid.add_column(no_wrap=True, style="ld.muted")
    grid.add_column(overflow="fold")
    for item in items[:_PENDING_PREVIEW]:
        grid.add_row(item.date.isoformat(), item.sender_domain or "unknown", item.reason)
    _print(grid)
    if len(items) > _PENDING_PREVIEW:
        more = f"… 另外 {len(items) - _PENDING_PREVIEW} 封见晨报或 `--json` 输出"
        _print(Text(more, style="ld.muted"))


def _prep_lines(report: SyncReport) -> list[str]:
    by_id = {update.job_id: update for update in report.jobs}
    lines: list[str] = []
    for job_id in report.new_interviews:
        update = by_id.get(job_id)
        command = f"/prep {job_id}"
        if update is not None and update.stage:
            command += f" --stage {update.stage}"
        if update is not None and update.invite_date:
            command += f" --date {update.invite_date.isoformat()}"
        lines.append(command)
    return lines


def _print_next(report: SyncReport, *, fixture: bool) -> None:
    if report.dry_run:
        _next_step(
            "以上是示例邮件的预览；同步你的 Gmail 请运行 `landed gmail sync --dry-run`"
            if fixture
            else "去掉 `--dry-run` 正式同步"
        )
        return
    prep = _prep_lines(report)
    if report.open_pending:
        _next_step("打开晨报逐条确认；确认后运行 `landed vault set-status <job_id> <状态>`")
    if prep:
        heading = "为新的 OA / 面试邀请准备（每条运行一次）："
        if report.open_pending:
            _print(Text("然后" + heading), 2 + Text(_NEXT).cell_len)
        else:
            _next_step(heading)
        for command in prep:
            _print(Text(command, style="ld.cmd"), 4 + Text(_NEXT).cell_len)
    elif report.changed_jobs and not report.open_pending:
        # the board and tracker.xlsx are already regenerated (or a warning above says how)
        _next_step("`landed vault list` 查看更新后的岗位")


def _print_sync(
    report: SyncReport,
    vault: VaultPaths,
    today: date,
    *,
    fixture: bool,
    refresh: views.ViewsRefresh = views.NOT_REFRESHED,
) -> None:
    """The sync result; a view that was not refreshed is a warning with its fix (``refresh``'s
    lines in ``report.warnings`` are printed from ``refresh`` instead, with the fix below)."""
    width = ui.get_console().width
    _headline(report)
    if report.jobs:
        if width >= WIDE_LAYOUT_COLUMNS:
            _print(_jobs_table(report, today, width))
        else:
            _print_jobs_narrow(report, today, width)
        _print_blocked(report)
    if report.pending or report.open_pending:
        _print_pending(report, vault)
    from_refresh = set(refresh.warnings(vault))
    for warning in report.warnings:
        if warning not in from_refresh:
            ui.print_warning(warning)
    views.print_refresh(refresh, vault)
    _print_next(report, fixture=fixture)


@gmail_app.command(
    "sync",
    help="只读同步最近 N 天的求职邮件，更新岗位状态。Sync job e-mail.\n\n"
    "证据不足的邮件不改状态，写进今日晨报的「待人工确认」。",
)
def sync_command(  # noqa: PLR0917 - Typer maps parameters to CLI options
    ctx: typer.Context,
    days: Annotated[
        int | None,
        typer.Option("--days", min=1, help="回溯天数，默认 GMAIL_LOOKBACK_DAYS。Look-back window."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run", help="只预览：仍会联网，但不写文件、不标记邮件、不用模型。Preview only."
        ),
    ] = False,
    fixture: Annotated[
        Path | None,
        typer.Option(
            "--fixture",
            metavar=cli_help.FILE,
            help="用录制的假邮件 JSON 离线预览：不联网、不用模型、不写文件。Offline replay.",
        ),
    ] = None,
    no_llm: Annotated[
        bool,
        typer.Option(
            "--no-llm",
            help="只用本地规则分类：邮件主题和摘要都不发给 OpenAI。Rules only.",
        ),
    ] = False,
    apply_fixture: Annotated[
        bool,
        typer.Option(
            "--apply-fixture",
            help="把 --fixture 的结果写进 vault：只用于演示 vault，无人值守时拒绝。"
            "Write the replay.",
        ),
    ] = False,
) -> None:
    """Classify recent job mail and move each matched job through the status state machine."""
    flags = ui.app_context(ctx)
    if apply_fixture and fixture is None:
        raise typer.BadParameter(
            "`--apply-fixture` 只能和 `--fixture` 一起使用。", param_hint="--apply-fixture"
        )
    if apply_fixture and fixture is not None and _headless():
        # the same replay, run by you from your own folder
        days_arg = f" --days {days}" if days is not None else ""
        again = f"landed gmail sync --fixture {vault_io.cli_path(fixture)}{days_arg}"
        raise _headless_error("把示例邮件写入 vault", command=f"{again} --apply-fixture")
    settings = get_settings()
    today = config_today(settings)
    reader = FixtureReader(load_messages(fixture)) if fixture is not None else None
    preview = dry_run or (fixture is not None and not apply_fixture)
    report = sync_gmail(
        settings,
        reader=reader,
        lookback_days=days,
        dry_run=preview,
        today=today,
        use_llm=fixture is None and not no_llm,
    )
    # job notes changed: regenerate the board and tracker.xlsx (a failure is only a warning)
    wrote = not preview and report.updated_jobs > 0
    refresh = views.refresh_views(settings.paths) if wrote else views.NOT_REFRESHED
    report.warnings.extend(refresh.warnings(settings.paths))
    data: dict[str, Any] = {
        **report.model_dump(mode="json"),
        "changed_jobs": report.changed_jobs,
        "updated_jobs": report.updated_jobs,
        "new_pending": report.new_pending,
        "fixture": str(fixture) if fixture is not None else None,
        "fixture_applied": fixture is not None and not preview,
        "prep_commands": _prep_lines(report),
        **refresh.json_fields(settings.paths),
    }
    ui.emit(
        data,
        json_mode=flags.json,
        human=lambda: _print_sync(
            report, settings.paths, today, fixture=fixture is not None, refresh=refresh
        ),
    )


# ── gmail classify ──────────────────────────────────────────────────────────────────────────


_CLASSIFY_HEADERS = ("日期", "发件域名", "主题", "分类", "置信度", "证据 · 岗位")
_CLASSIFY_CAPS = (10, 22, 40, 20, 6, 40)
_CLASSIFY_MINS = (10, 12, 10, 8, 6, 10)
_CLASSIFY_SHRINK_ORDER = (2, 5, 1, 3)  # subject, job, sender domain, category


def _classify_table(cells: list[list[Text]], width: int) -> Table:
    """Fixed column widths that fit the terminal: the date and confidence are never cut."""
    widths = [
        min(cap, max(Text(header).cell_len, *(row[i].cell_len for row in cells)))
        for i, (header, cap) in enumerate(zip(_CLASSIFY_HEADERS, _CLASSIFY_CAPS, strict=True))
    ]
    overflow = sum(widths) - (width - 2 - _table_gaps(len(_CLASSIFY_HEADERS)))
    for i in _CLASSIFY_SHRINK_ORDER:
        if overflow <= 0:
            break
        cut = min(overflow, max(0, widths[i] - _CLASSIFY_MINS[i]))
        widths[i] -= cut
        overflow -= cut
    table = ui.make_table()
    for header, column_width in zip(_CLASSIFY_HEADERS, widths, strict=True):
        justify = "right" if header == "置信度" else "left"
        _fixed_column(table, header, column_width, justify=justify)
    for row in cells:
        table.add_row(*row)
    return table


@gmail_app.command(
    "classify",
    help="离线调试：用 JSON 邮件试跑分类和岗位匹配（不联网）。Debug offline.\n\n"
    "依次跑预过滤、规则分类和岗位匹配，不用模型。",
)
def classify_command(
    ctx: typer.Context,
    messages_path: Annotated[
        Path,
        typer.Argument(metavar="<邮件.json>", help="邮件 JSON（格式同 --fixture）。Messages JSON."),
    ],
) -> None:
    """Show what the pre-filter, the rules and the matcher make of recorded messages."""
    flags = ui.app_context(ctx)
    settings = get_settings()
    messages = load_messages(messages_path)
    vault = settings.paths
    has_vault = vault.root.is_dir()
    records = vault_io.scan_jobs(vault)[0] if has_vault else []
    companies = load_companies(vault) if has_vault else []
    # names and sender with straight quotes, as `gmail sync` pre-filters them (_Run.handle in
    # email_sync): "O’Reilly" in the vault matches "O'Reilly" in the mail and back
    names = list(
        dict.fromkeys(
            fold_quotes(n)
            for n in [*(r.job.company_name for r in records), *(c.name for c in companies)]
        )
    )
    domains = list(dict.fromkeys(d for c in companies for d in c.domains))
    today = config_today(settings)
    rows: list[dict[str, Any]] = []
    for msg in messages:
        straight = msg.model_copy(update={"sender": fold_quotes(msg.sender)})
        keep, reason = prefilter(straight, company_domains=domains, company_names=names)
        cls = classify_rules(msg, today=today)
        match = match_email(msg, cls, records, companies) if has_vault else None
        rows.append(
            {
                "message_id": msg.message_id,
                "date": msg.date,
                "sender_domain": msg.sender_domain,
                "subject": msg.subject,
                "prefilter": {"keep": keep, "reason": reason},
                "classification": cls.model_dump(mode="json"),
                "match": match.model_dump(mode="json") if match else None,
            }
        )
    counts = Counter(row["classification"]["category"] for row in rows if row["prefilter"]["keep"])
    data = {
        "messages": rows,
        "counts": dict(counts),
        "kept": sum(1 for row in rows if row["prefilter"]["keep"]),
        "vault": has_vault,
    }

    def human() -> None:
        ui.print_success(f"已分类 {len(rows)} 封邮件（只用本地规则）：{data['kept']} 封通过预过滤")
        cells: list[list[Text]] = []
        for row in rows:
            cls_data = row["classification"]
            kept = row["prefilter"]["keep"]
            category = (
                CATEGORY_LABELS.get(cls_data["category"], cls_data["category"])
                if kept
                else f"跳过（{row['prefilter']['reason']}）"
            )
            match_data = row["match"] or {}
            job = match_data.get("job_id") or ("" if has_vault else "（无 vault）")
            if job and match_data.get("evidence"):
                job = f"{match_data['evidence']} · {job}"
            cells.append(
                [
                    Text(row["date"].astimezone(settings.tz).date().isoformat()),
                    Text(row["sender_domain"] or "unknown"),
                    Text(row["subject"]),
                    Text(category, style="" if kept else "ld.muted"),
                    Text(f"{cls_data['confidence']:.0%}" if kept else ""),
                    Text(job),
                ]
            )
        _print(_classify_table(cells, ui.get_console().width))
        _next_step("`landed gmail sync --fixture <file>` 预览这些邮件会怎样更新岗位")

    ui.emit(data, json_mode=flags.json, human=human)
