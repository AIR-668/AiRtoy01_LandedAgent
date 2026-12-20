"""``landed chrome …`` and ``landed apply …`` — assisted applications (INTERFACES §8).

Two Typer apps, registered in ``cli.py``::

    app.add_typer(cli_apply.chrome_app, name="chrome")
    app.add_typer(cli_apply.apply_app, name="apply")

* ``chrome launch|status`` — the isolated job-search Chrome (own profile, CDP on 127.0.0.1).
* ``apply preflight <ref>`` — every check before the browser is touched (nothing is written).
* ``apply start <ref>`` — fill the form and stop for review. In a terminal the review screen asks
  ``1 提交 / 2 修改 / 3 放弃（默认）``; with ``--json`` (``/apply``) it exits 5 with the review
  packet and a one-time nonce; without a terminal it shows the review and exits 5.
* ``apply submit <ref> --nonce N`` — submit the reviewed form. The nonce proves that a fresh
  review of this exact page exists, not that a human decided: the human's decision is the
  Claude Code permission prompt on ``apply submit`` (or 「提交」 in the terminal flow).
* ``apply abort <ref>`` — stop; nothing is submitted (refused after a click: exit 5).
* ``apply resolve <ref> --submitted|--not-submitted`` — the user's answer after a click without
  a confirmation page (only the user runs it; it is not pre-approved for the agent).

Headless runs (``LANDED_HEADLESS``): ``chrome launch`` and ``apply preflight|start|submit|
resolve`` exit 5. ``chrome status`` (read-only) and ``apply abort`` (only stops) work headless.
"""

from __future__ import annotations

import contextlib
import logging
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer
from rich import box
from rich.cells import cell_len
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Span, Text

from landed_agent import cli_help, ui
from landed_agent.auto_applier import (
    AGENT_CLI,
    CONFIRM_TIMEOUT_S,
    RESOLVE_CHECKS,
    AbortResult,
    ApplyPlan,
    ApplyResult,
    ChromeStatus,
    ResolveResult,
    ReviewPacket,
    abort_application,
    chrome_status,
    effective_mode,
    launch_chrome,
    pending_unconfirmed,
    preflight,
    preflight_error,
    resolve_application,
    resolve_fix,
    start_application,
    submit_application,
    submitted_result,
    unconfirmed_chrome_hint,
)
from landed_agent.config import Settings, get_settings
from landed_agent.errors import ConfirmationRequired, LandedError
from landed_agent.form_filler import clean_text
from landed_agent.submit_guard import (
    REASON_LABELS,
    ApplyState,
    ReviewReason,
    SubmitBlockedError,
    headless_error,
    is_headless,
)

__all__ = ["apply_app", "chrome_app", "interactive", "parse_answers", "render_review"]

logger = logging.getLogger(__name__)

_INDENT = 2
_MAX_EDIT_ROUNDS = 10
_PANEL_MAX = 100
_WIDE = 100
_SOURCE_LABELS = {
    "profile": "投递资料",
    "screening": "预设回答",
    "answer": "你的回答",
    "draft": "草稿（你已同意填入）",
    "page": "浏览器里的现有值",
}
_DRAFT_LABELS = {
    "template": "草稿（摘录母版简历原句，你已同意填入）",
    "llm": "草稿（LLM 根据母版简历改写，你已同意填入）",
}
_SHORT_SOURCE = {"draft": "草稿（已同意）"}  # the 来源 cell; the full wording is below
_SEE_ANSWERS = "全文见下方「将提交的回答」"
_LONG_FIELD = 40  # cells: a longer typed answer is shown in full under 「将提交的回答」 only
_PROFILE_BLOCKER = "申请资料还是示例"
_ASCII_MAP = {"→": "->", "…": "..."}
_ISSUE_LABELS = {
    "no_profile_value": "资料里没有这一项",
    "no_matching_option": "选项里没有匹配的值",
    "ambiguous_question": "问题措辞可能让答案反过来，不自动回答",
    "consent": "同意条款需要你本人勾选",
    "unsupported_widget": "控件无法自动填写",
    "cover_letter_file": "求职信文件（不自动上传）",
    "file_type": "上传框不接受 PDF",
    "unknown": "不认识的必填项",
}
_BLOCK_TITLES = {
    ReviewReason.CAPTCHA: "页面有验证码",
    ReviewReason.LOGIN_REQUIRED: "需要先登录",
    ReviewReason.ACCOUNT_CREATION: "需要先注册账号",
    ReviewReason.UNKNOWN_REQUIRED_FIELD: "还有必填项没填",
}
_TODO = {
    ReviewReason.CAPTCHA: "在求职 Chrome 窗口里完成验证码",
    ReviewReason.LOGIN_REQUIRED: "在求职 Chrome 窗口里登录招聘网站，再回到申请页面",
    ReviewReason.ACCOUNT_CREATION: (
        "在求职 Chrome 窗口里注册账号（密码由你自己设置），再回到申请页面"
    ),
    ReviewReason.UNKNOWN_REQUIRED_FIELD: "在求职 Chrome 窗口里填写下方「未填的必填项」",
    ReviewReason.UPLOAD_FAILED: "在求职 Chrome 窗口里上传简历 PDF",
}
_CANCELLED = "已取消，没有做任何修改：没有提交，浏览器停在当前页。"
_FILLING = "正在打开申请页面并填写…"
_RECHECKING = "正在重新检查表单…"
_RESOLVE_LEAD = "只有你能判断结果：确认后运行对应的一条命令"
_CTRL_C_AFTER_CLICK = "Ctrl+C 不能撤回已经点下的提交；不要再提交一次，以免重复投递"
_SEE_BELOW = "见下方命令"
_NOT_CLICKED = (
    "已停止，没有点击提交。确认码已经用掉：要投递时重新运行 `landed apply start {job_id}`。"
)
_SUBMITTING = (
    f"正在提交，等待招聘网站的确认页面（最多 {int(CONFIRM_TIMEOUT_S)} 秒）…"
    "请不要按 Ctrl+C 或关闭窗口"
)

_REF_HELP = "job_id 或笔记路径。Job ID or note path."
_ENGINE_HELP = "填表引擎，v1.0 只有这一个。Form engine."

chrome_app = typer.Typer(
    help="求职专用 Chrome（独立用户目录，调试端口只在 127.0.0.1）。Job-search Chrome.",
    no_args_is_help=True,
)
apply_app = typer.Typer(
    help="辅助投递：填好表单停在确认界面，由你决定是否提交。Assisted applications.",
    no_args_is_help=True,
)


def interactive() -> bool:
    """True when stdin and stdout are terminals (the review screen can ask the human)."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def parse_answers(values: Sequence[str]) -> dict[str, str]:
    """``KEY=TEXT`` options → ``{key: text}`` (open-question answers)."""
    answers: dict[str, str] = {}
    for raw in values:
        key, sep, text = raw.partition("=")
        if not sep or not key.strip():
            raise typer.BadParameter(
                "格式是 KEY=TEXT（KEY 见 `--json` 输出里 open_questions 的 key）",
                param_hint="--answer",
            )
        answers[key.strip()] = text.strip()
    return answers


# ── small output helpers (no trailing spaces, commands / paths never broken) ────────────────


def _short_source(source: str) -> str:
    """The 来源 cell of the fields table (「将提交的回答」 has the full wording)."""
    return _SHORT_SOURCE.get(source) or _SOURCE_LABELS.get(source, source)


def _source_label(source: str, method: str | None = None) -> str:
    """Where a value came from; an approved draft is still called a draft (and how it was made)."""
    if source == "draft":
        return _DRAFT_LABELS.get(method or "", _SOURCE_LABELS["draft"])
    return _SOURCE_LABELS.get(source, source)


def _asc(text: str) -> str:
    """Text for the terminal (never for ``--json``).

    The agent's command form in a ``fix`` (``uv run landed --json apply …``) becomes the short
    ``landed apply …`` a person types, and ``→`` / ``…`` become ASCII under ``LANDED_ASCII=1``
    (or a non-UTF-8 terminal).
    """
    text = text.replace(f"{AGENT_CLI} ", "landed ")
    if not ui.use_ascii():
        return text
    for char, plain in _ASCII_MAP.items():
        text = text.replace(char, plain)
    return text


def _ascii_text(text: Text) -> Text:
    """:func:`_asc` for a styled ``Text`` (every span keeps its style)."""
    plain = text.plain
    if not ui.use_ascii() or not any(char in plain for char in _ASCII_MAP):
        return text
    cuts = sorted({i for n, char in enumerate(plain) if char in _ASCII_MAP for i in (n, n + 1)})
    pieces: list[Text] = []
    for piece in text.divide(cuts):
        swap = _ASCII_MAP.get(piece.plain)
        if swap is None:
            pieces.append(piece)
            continue
        swapped = Text(swap, style=piece.style)
        swapped.spans = [Span(0, len(swap), span.style) for span in piece.spans]
        pieces.append(swapped)
    joined = Text.assemble(*pieces, style=text.style, end=text.end)
    joined.justify, joined.overflow, joined.no_wrap = text.justify, text.overflow, text.no_wrap
    return joined


def _warn(message: str, *, fix: str | None = None) -> None:
    ui.print_warning(_asc(message), fix=_asc(fix) if fix else None)


def _info(message: str) -> None:
    ui.print_info(_asc(message))


def _scrub(value: Any) -> Any:
    """Every string without terminal escapes / control characters (page text is untrusted)."""
    if isinstance(value, str):
        return clean_text(value, keep_newlines=True)
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    if isinstance(value, dict):
        return {key: _scrub(item) for key, item in value.items()}
    return value


def _clean_packet(packet: ReviewPacket) -> ReviewPacket:
    return ReviewPacket.model_validate(_scrub(packet.model_dump(mode="json")))


def _clean_result(result: ApplyResult) -> ApplyResult:
    return ApplyResult.model_validate(_scrub(result.model_dump(mode="json")))


def _line(
    prefix: Text | str, body: Text | str, *, indent: int, console: Console | None = None
) -> None:
    lead = _ascii_text(prefix if isinstance(prefix, Text) else Text(prefix))
    ui.print_hanging(
        lead,
        _ascii_text(body if isinstance(body, Text) else Text(body)),
        indent=indent,
        console=console,
    )


def _rows(
    rows: Sequence[tuple[str, Text | str]],
    *,
    console: Console | None = None,
    min_width: int = 0,
) -> None:
    """Indented ``label  value`` lines with a hanging indent."""
    if not rows:
        return
    width = max(min_width, *(cell_len(label) for label, _ in rows))
    for label, value in rows:
        pad = " " * (width - cell_len(label))
        prefix = Text.assemble(" " * _INDENT, (label, "ld.muted"), pad + "  ")
        body = value if isinstance(value, Text) else Text(value)
        _line(prefix, body, indent=_INDENT + width + 2, console=console)


def _resolve_rows(job_id: str, *, console: Console | None = None, min_width: int = 0) -> None:
    """已投递 / 没有投递: one whole command per line (the user runs one of them)."""
    _rows(
        [
            ("已投递", Text(f"landed apply resolve {job_id} --submitted", style="ld.cmd")),
            ("没有投递", Text(f"landed apply resolve {job_id} --not-submitted", style="ld.cmd")),
        ],
        console=console,
        min_width=min_width,
    )


def _ascii_error(err: LandedError) -> None:
    """An error's parts for the terminal (see :func:`_asc`)."""
    err.title, err.what = _asc(err.title), _asc(err.what)
    err.why, err.fix = _asc(err.why), _asc(err.fix)


def _unconfirmed_job(err: LandedError) -> str | None:
    """The job of an error caused by a clicked, unconfirmed submit (else ``None``)."""
    details = err.details
    if err.code in ("submit_unconfirmed", "apply_state_corrupt"):
        job = details.get("job_id") or (details.get("result") or {}).get("job_id")
        return str(job) if job else None
    if err.code == "preflight_failed":
        checks = details.get("checks") or []
        if any(c.get("key") in RESOLVE_CHECKS and not c.get("ok") for c in checks):
            job = (details.get("plan") or {}).get("job_id")
            return str(job) if job else None
    return None


@contextlib.contextmanager
def _human_errors(ctx: typer.Context) -> Iterator[None]:
    """Errors in the terminal: ASCII-safe text, and an unconfirmed submit's two commands.

    With ``--json`` the error goes on unchanged (``resolve_fix`` prose in ``fix``).
    """
    flags = ui.app_context(ctx)
    try:
        yield
    except LandedError as err:
        if flags.json:
            raise
        _ascii_error(err)
        job_id = _unconfirmed_job(err)
        if job_id is None:
            raise
        err.fix = "先到邮箱或招聘网站确认这份申请有没有送达。" + _RESOLVE_LEAD
        ui.print_error(err, verbose=flags.verbose)
        # aligned with the error's 发生了什么 / 为什么 / 下一步 values
        width = max(cell_len(label) for label in ui.ERROR_LABELS)
        _resolve_rows(job_id, console=ui.get_console(stderr=True), min_width=width)
        raise typer.Exit(code=err.exit_code) from None


def _print_block(renderable: Any) -> None:
    """``renderable`` (a table) indented by two columns, every line without trailing spaces."""
    console = ui.get_console()
    options = console.options.update(width=max(20, console.width - _INDENT))
    for segments in console.render_lines(renderable, options, pad=False):
        line = Text.assemble(*((seg.text, seg.style or "") for seg in segments if not seg.control))
        line.rstrip()
        console.print(Text.assemble(" " * _INDENT, line), soft_wrap=True, crop=False)


def _next_step(*parts: str) -> None:
    """``下一步：…`` (``ui.print_next_step``) — parts alternate plain text and commands (odd
    positions are commands: ``ld.cmd``, never split across lines)."""
    body = Text.assemble(
        *((part, "ld.cmd" if index % 2 else "") for index, part in enumerate(parts))
    )
    ui.print_next_step(_ascii_text(body), indent=_INDENT)


@contextlib.contextmanager
def _progress(message: str, *, enabled: bool = True) -> Iterator[None]:
    """A transient spinner on stderr while the browser works (none with ``--json``).

    Rich draws nothing when stderr is not a terminal, so pipes and logs stay clean.
    """
    if not enabled:
        yield
        return
    spinner = "line" if ui.use_ascii() else "dots"
    with ui.get_console(stderr=True).status(Text(_asc(message)), spinner=spinner):
        yield


def _title(text: str, *, indent: int = 0) -> None:
    """A heading; a long one wraps under itself (no trailing spaces)."""
    ui.print_hanging(Text(" " * indent), Text(_asc(text), style="ld.title"), indent=indent)


def _settings_or_none() -> Settings | None:
    try:
        return get_settings()
    except LandedError:
        return None


def _linked(shown: str, path: Path | None) -> Text:
    """``shown`` in the path style, a clickable ``file://`` link when ``path`` exists."""
    text = Text(shown, style="ld.path")
    if path is not None and path.is_absolute() and path.exists():
        # a separate span: Rich cannot parse a theme name and ``link`` in one style string
        text.stylize(f"link {path.as_uri()}")
    return text


def _vault_file(rel: str | None, settings: Settings | None) -> tuple[str, Path | None]:
    """A vault-relative path → (``vault/…`` for display, absolute path for the link)."""
    if not rel:
        return "(没有)", None
    if settings is None:
        return rel, None
    root = settings.paths.root
    return (Path(root.name) / rel).as_posix(), root / rel


def _home(path: str) -> str:
    """``/Users/x/…`` → ``~/…``."""
    home = str(Path.home())
    return "~" + path[len(home) :] if path == home or path.startswith(home + "/") else path


def _require_attended(ref: str = "") -> None:
    if is_headless():
        raise headless_error(ref)


# ── chrome ──────────────────────────────────────────────────────────────────────────────────


def _chrome_human(status: ChromeStatus) -> None:
    rows: list[tuple[str, Text | str]] = [("用户目录", _linked(_home(status.profile_dir), None))]
    if status.running and status.ours is False:
        _warn(
            f"端口 {status.port} 上的浏览器不是求职 Chrome：{status.problem}",
            fix="关闭那个浏览器或程序，再运行 `landed chrome launch`",
        )
        _rows(rows)
        return
    if status.running and status.ours is None:  # fail closed: /apply will not use it
        if status.started:
            ui.print_success(
                f"求职 Chrome 窗口已启动：{status.browser or 'Chrome'} @ {status.cdp_url}"
            )
        what, fix = unconfirmed_chrome_hint(status.port)
        _warn(what, fix=fix)
        _rows(rows)
        return
    if status.running:
        verb = "已启动" if status.started else "正在运行"
        ui.print_success(f"求职 Chrome 窗口{verb}：{status.browser or 'Chrome'} @ {status.cdp_url}")
        _rows(rows)
        _next_step("在求职 Chrome 窗口里登录招聘网站，然后运行 ", "landed apply preflight <job_id>")
        return
    ui.print_warning(
        f"求职 Chrome 窗口没有运行（{status.cdp_url} 没有响应）",
        fix="运行 `landed chrome launch`",
    )


@chrome_app.command("launch", help="启动求职专用 Chrome（已运行则直接复用）。Launch Chrome.")
def chrome_launch_command(ctx: typer.Context) -> None:
    """Start the isolated Chrome with CDP on 127.0.0.1:<CHROME_CDP_PORT> (refused headless)."""
    flags = ui.app_context(ctx)
    with _human_errors(ctx):
        status = launch_chrome(get_settings())
    ui.emit(status.model_dump(), json_mode=flags.json, human=lambda: _chrome_human(status))


@chrome_app.command("status", help="检查求职 Chrome 的调试端口是否可用。Chrome status.")
def chrome_status_command(ctx: typer.Context) -> None:
    """Probe the debugging endpoint and check it is our Chrome (read-only; works headless)."""
    flags = ui.app_context(ctx)
    with _human_errors(ctx):
        status = chrome_status(get_settings())
    ui.emit(status.model_dump(), json_mode=flags.json, human=lambda: _chrome_human(status))


# ── preflight ───────────────────────────────────────────────────────────────────────────────


def _plan_table(plan: ApplyPlan) -> None:
    console = ui.get_console()
    settings = _settings_or_none()
    for check in plan.checks:
        level = "success" if check.ok else check.level
        token = ui.LEVEL_TOKENS[level]
        prefix = Text.assemble(" " * _INDENT, (ui.glyph(token), token.rich_style), " ")
        detail = Text(_asc(clean_text(check.detail)), style="ld.muted")
        if check.key == "resume" and check.ok and plan.resume_pdf:
            detail = _linked(*_vault_file(plan.resume_pdf, settings))
        body = Text.assemble((check.label, ""), "  ", detail)
        ui.print_hanging(prefix, body, indent=_INDENT + 2, console=console)
        # an unconfirmed submit's two commands follow once, under the error's 下一步
        if not check.ok and check.fix and check.key not in RESOLVE_CHECKS:
            lead = Text.assemble(" " * (_INDENT + 2), (ui.FIX_LABEL, "ld.muted"))
            ui.print_hanging(
                lead,
                Text(_asc(clean_text(check.fix))),
                indent=cell_len(lead.plain),
                console=console,
            )


def _extra_warnings(plan: ApplyPlan) -> list[str]:
    """Plan warnings that are not already a check row (each shown once)."""
    shown = [c.detail for c in plan.checks if c.detail]
    return [w for w in plan.warnings if not any(w.startswith(detail) for detail in shown)]


@apply_app.command("preflight", help="投递前检查（不打开浏览器、不写文件）。Preflight checks.")
def preflight_command(
    ctx: typer.Context,
    ref: Annotated[str, typer.Argument(metavar=cli_help.JOB_ID, help=_REF_HELP)],
    engine: Annotated[
        str | None,
        typer.Option("--engine", metavar="playwright", help=_ENGINE_HELP),
    ] = None,
) -> None:
    """Run every preflight check; exit 1 (5 when headless) if one fails."""
    flags = ui.app_context(ctx)
    with _human_errors(ctx):
        plan = preflight(get_settings(), ref, engine=engine)
        if not plan.ok:
            if not flags.json:
                _title(f"投递前检查：{plan.company} · {plan.role}")
                _plan_table(plan)
            raise preflight_error(plan)

    def human() -> None:
        reminders = len([c for c in plan.checks if not c.ok]) + len(_extra_warnings(plan))
        example = any(c.key == "profile_example" and not c.ok for c in plan.checks)
        token = ui.LEVEL_TOKENS["warning"]
        lead = Text.assemble((ui.glyph(token), token.rich_style), " ")
        if example:
            # the form can be filled for a look, but no submit is possible yet
            message = f"可以试填，但还不能提交：{_PROFILE_BLOCKER}（{plan.company} · {plan.role}）"
            ui.print_hanging(lead, Text(_asc(message), style=token.rich_style), indent=2)
        elif reminders:
            message = f"投递前检查通过，有 {reminders} 条提醒：{plan.company} · {plan.role}"
            ui.print_hanging(lead, Text(_asc(message), style=token.rich_style), indent=2)
        else:
            ui.print_success(_asc(f"投递前检查通过：{plan.company} · {plan.role}"))
        _plan_table(plan)
        for warning in _extra_warnings(plan):
            _warn(clean_text(warning))
        _next_step("", f"landed apply start {plan.job_id}")

    ui.emit(plan.model_dump(mode="json"), json_mode=flags.json, human=human)


# ── start: the review screen ────────────────────────────────────────────────────────────────


def _chrome_blockers(packet: ReviewPacket) -> list[str]:
    """What the human must do in the Chrome window before 「提交」 can work."""
    labels = [_BLOCK_TITLES.get(r, REASON_LABELS[r]) for r in packet.hard_reasons]
    if packet.submit_button is None:
        labels.append("还没到最后一步（没有找到最终的提交按钮）")
    return labels


def _blockers(packet: ReviewPacket) -> list[str]:
    """Why 「提交」 is unavailable right now (empty: the human may submit)."""
    labels = _chrome_blockers(packet)
    if packet.profile_example:
        labels.append(_PROFILE_BLOCKER)
    return labels


def _profile_path(settings: Settings | None) -> tuple[str, Path | None]:
    """The applicant profile as ``vault/…`` (shown) and its absolute path (for the link)."""
    if settings is None:
        return "vault/01_Profile_Base/Applicant_Profile.json", None
    root = settings.paths.root
    path = settings.paths.applicant_profile
    if path.is_relative_to(root):
        return (Path(root.name) / path.relative_to(root)).as_posix(), path
    return str(path), path


def _profile_fix(settings: Settings | None, *, in_panel: bool = False) -> str:
    # in the panel the path would be folded mid-name: it is printed whole below the panel
    # (and no space follows the full-width 「）」)
    if in_panel:
        where = "Applicant_Profile.json（路径见下方）"
    else:
        where = f"`{_profile_path(settings)[0]}` "
    return f"把 {where}换成你自己的姓名、邮箱和电话（可以照着同目录的 .example.json 写）"


def _todo(packet: ReviewPacket) -> list[str]:
    steps = [_TODO[r] for r in packet.hard_reasons if r in _TODO]
    if packet.resume_input and not packet.file_uploaded:
        steps.append(_TODO[ReviewReason.UPLOAD_FAILED])
    if packet.submit_button is None:
        steps.append("在求职 Chrome 窗口里点到表单的最后一步（「下一步」/「Continue」）")
    return steps


_MAX_TITLE_CELLS = 60  # a panel title longer than this would be cut at 80 columns


def _panel_title(packet: ReviewPacket) -> str:
    blockers = _chrome_blockers(packet)
    if not blockers:
        if packet.profile_example:
            return "! 还不能提交：" + _PROFILE_BLOCKER
        return "! 需要你确认：即将提交申请"
    title = "! 需要你先在 Chrome 窗口里处理：" + blockers[0]
    if len(blockers) > 1:
        title = f"! 需要你先在 Chrome 窗口里处理 {len(blockers)} 件事（见「你现在要做」）"
    elif cell_len(title) > _MAX_TITLE_CELLS:
        title = "! 需要你先在 Chrome 窗口里处理（见「你现在要做」）"
    return title


def _resume_value(packet: ReviewPacket, settings: Settings | None) -> Text:
    shown, path = _vault_file(packet.resume_pdf, settings)
    name = Path(shown).name if packet.resume_pdf else "(没有简历 PDF)"
    if not packet.resume_input:
        state = "页面上没有简历上传框"
    else:
        state = "已上传" if packet.file_uploaded else "没有上传成功"
    return Text.assemble(_linked(name, path), f"（{state}）")


def _notices(packet: ReviewPacket) -> list[str]:
    """Every packet warning (each with its fix), except what 「你现在要做」 already says."""
    notices = [w for w in packet.warnings if w.strip()]
    if packet.profile_example:  # the profile step is in 「你现在要做」
        notices = [w for w in notices if "示例数据" not in w]
    return notices


def _review_rows(
    packet: ReviewPacket, settings: Settings | None, *, interactive: bool = True
) -> list[tuple[str, Text, str]]:
    rows: list[tuple[str, Text, str]] = [
        ("将要做什么", Text(f"向 {packet.company} 提交「{packet.role}」"), "ld.muted"),
    ]
    if packet.page_hint:
        rows.append(("申请页面", Text(packet.page_hint), "ld.muted"))
    rows.append(("简历", _resume_value(packet, settings), "ld.muted"))
    rows.append(
        ("已填字段", Text(f"{len(packet.fields)} 项（见下方「已填字段一览」）"), "ld.muted")
    )
    pending = [q for q in packet.open_questions if not q.answered]
    ambiguous = [i for i in packet.skipped if i.reason == "ambiguous_question"]
    asks = len(pending) + len(ambiguous)
    rows.append(
        ("待你回答", Text(f"{asks} 项（见下方）" if asks else "无"), "ld.muted"),
    )
    if packet.open_answers:
        rows.append(
            ("将提交的回答", Text(f"{len(packet.open_answers)} 段（全文见下方）"), "ld.muted")
        )
    if packet.unfilled_required:
        rows.append(
            (
                "未填必填项",
                Text(f"{len(packet.unfilled_required)} 项", style="ld.level.warning"),
                "ld.muted",
            )
        )
    notices = _notices(packet)
    if notices:
        lines = notices if len(notices) == 1 else [f"{n}. {w}" for n, w in enumerate(notices, 1)]
        rows.append(("注意", Text("\n".join(lines), style="ld.level.warning"), "ld.level.warning"))
    steps = _todo(packet)
    if packet.profile_example:
        steps.append(f"{_PROFILE_BLOCKER}：{_profile_fix(settings, in_panel=True)}")
    if steps:
        lines = [f"{n}. {step}" for n, step in enumerate(steps, 1)]
        if interactive:
            lines.append("做完后选 2 重新检查")
        else:
            lines.append(f"做完后重新运行（{_SEE_BELOW}）")
        rows.append(("你现在要做", Text("\n".join(lines), style="ld.level.warning"), "ld.muted"))
    shot, shot_path = _vault_file(packet.screenshot, settings)
    rows.append(("截图", _linked(Path(shot).name, shot_path), "ld.muted"))
    if interactive:
        cancel = Text("选 3 或按 Ctrl+C；浏览器停在当前页，不会提交")
    else:
        cancel = Text(f"没有提交。放弃：{_SEE_BELOW}")
    rows.append(("如何取消", cancel, "ld.muted"))
    return rows


def _fit_lines(value: Text, width: int) -> Text:
    """``value`` wrapped to ``width`` cells; a word, path or command wider than that is folded.

    In a panel nothing may run past the border, so here (unlike a free line) an unbreakable
    span longer than the column is cut across lines.
    """
    console = ui.get_console()
    lines: list[Text] = []
    for line in ui.wrap_text(_ascii_text(value), width):
        if cell_len(line.plain) <= width:
            lines.append(line)
            continue
        for part in line.wrap(console, width, overflow="fold"):
            part.rstrip()
            lines.append(part)
    return Text("\n").join(lines)


def _review_panel(
    packet: ReviewPacket, settings: Settings | None = None, *, interactive: bool = True
) -> Panel:
    console = ui.get_console()
    rows = _review_rows(packet, settings, interactive=interactive)
    label_width = max(cell_len(label) for label, _, _ in rows)
    value_width = max(16, min(console.width, _PANEL_MAX) - 4 - label_width - 2)
    grid = Table.grid(padding=(0, 2))
    grid.add_column(no_wrap=True, min_width=label_width)
    grid.add_column(no_wrap=True, overflow="fold", max_width=value_width)
    for label, value, style in rows:
        grid.add_row(Text(label, style=style), _fit_lines(value, value_width))
    title_width = min(console.width, _PANEL_MAX) - 6
    title = Text("\n").join(ui.wrap_text(_asc(_panel_title(packet)), title_width))
    return Panel(
        grid,
        box=box.ASCII if ui.use_ascii() else box.ROUNDED,
        title=Text(title.plain.split("\n", 1)[0], style="ld.level.warning"),
        title_align="left",
        border_style="ld.level.warning",
        padding=(0, 1),
        expand=False,
    )


def _paths_block(packet: ReviewPacket, settings: Settings | None) -> None:
    rows: list[tuple[str, Text | str]] = []
    if packet.resume_pdf:
        shown, path = _vault_file(packet.resume_pdf, settings)
        rows.append(("简历", _linked(shown, path)))
    if packet.screenshot:
        shown, path = _vault_file(packet.screenshot, settings)
        rows.append(("截图", _linked(shown, path)))
    if packet.profile_example:
        rows.append(("申请资料", _linked(*_profile_path(settings))))
    _rows(rows)


def _fields_table(packet: ReviewPacket) -> Table:
    wide = ui.get_console().width >= _WIDE
    table = ui.make_table("已填字段一览")
    table.add_column("字段", overflow="fold", ratio=2)
    table.add_column("值", overflow="fold", ratio=3)
    if wide:
        table.add_column("来源", overflow="fold", ratio=2)
    answers = {a.ref: a for a in packet.open_answers if a.ref}
    for field in packet.fields:
        answer = answers.get(field.ref)
        source = _short_source(field.source)
        shown = field.value
        if answer is not None and cell_len(shown) > _LONG_FIELD:
            shown = _SEE_ANSWERS
        value = Text(_asc(shown), style="ld.muted" if shown == _SEE_ANSWERS else "")
        if wide:
            table.add_row(Text(_asc(field.label)), value, Text(source))
            continue
        if field.source != "profile":
            value.append(f"（{source}）", style="ld.muted")
        table.add_row(Text(_asc(field.label)), value)
    return table


def _issues_table(packet: ReviewPacket) -> Table | None:
    if not packet.unfilled_required:
        return None
    table = ui.make_table("未填的必填项（请在求职 Chrome 窗口里填写）")
    table.add_column("字段", overflow="fold", ratio=3)
    table.add_column("原因", overflow="fold", ratio=2)
    for issue in packet.unfilled_required:
        table.add_row(Text(_asc(issue.label)), Text(_ISSUE_LABELS.get(issue.reason, issue.reason)))
    return table


def _draft_note(method: str, sources: Sequence[str]) -> str:
    kind = "摘录母版简历原句" if method == "template" else "LLM 根据母版简历改写（已通过事实审计）"
    return f"草稿：{kind}" + (f" · 来源：{'、'.join(sources)}" if sources else "")


def _print_questions(packet: ReviewPacket) -> None:
    pending = [q for q in packet.open_questions if not q.answered]
    ambiguous = [i for i in packet.skipped if i.reason == "ambiguous_question"]
    if not pending and not ambiguous:
        return
    _title("待你回答", indent=_INDENT)
    drafts = {d.key: d for d in packet.drafts}
    item, body = _INDENT + 2, _INDENT + 4
    for question in pending:
        required = "必填" if question.required else "选填"
        _line(
            Text(" " * item),
            Text.assemble((question.label, "bold"), "  ", (required, "ld.muted")),
            indent=item,
        )
        draft = drafts.get(question.key)
        if draft is None or not draft.text:
            note = draft.notes[-1] if draft and draft.notes else "没有草稿：请你亲自回答。"
            _line(Text(" " * body), Text(note, style="ld.muted"), indent=body)
            continue
        _line(Text(" " * body), Text(draft.text), indent=body)
        _line(
            Text(" " * body),
            Text(_draft_note(draft.method, draft.source_fact_ids), style="ld.muted"),
            indent=body,
        )
        for note in draft.notes:
            _line(Text(" " * body), Text(note, style="ld.muted"), indent=body)
    for issue in ambiguous:
        _line(
            Text(" " * item),
            Text.assemble((issue.label, "bold"), "  ", ("选填", "ld.muted")),
            indent=item,
        )
        _line(
            Text(" " * body),
            Text(
                "措辞可能让答案反过来，没有自动回答：请在 Chrome 窗口里自己选择。", style="ld.muted"
            ),
            indent=body,
        )


def _print_answers(packet: ReviewPacket) -> None:
    if not packet.open_answers:
        return
    _title("将提交的回答", indent=_INDENT)
    item, body = _INDENT + 2, _INDENT + 4
    for answer in packet.open_answers:
        source = _source_label(answer.source, answer.method)
        _line(
            Text(" " * item),
            Text.assemble((answer.label, "bold"), "  ", (source, "ld.muted")),
            indent=item,
        )
        _line(Text(" " * body), Text(answer.text), indent=body)


def render_review(
    packet: ReviewPacket, settings: Settings | None = None, *, interactive: bool = True
) -> None:
    """The DESIGN_SYSTEM §8.1 review screen (values already masked in the packet).

    Every string is cleaned of terminal escapes and control characters first (labels and
    values come from the web page). ``interactive=False``: no 「选 2 / 选 3」 hints, the
    abort command instead.
    """
    settings = settings or _settings_or_none()
    packet = _clean_packet(packet)
    console = ui.get_console()
    console.print(_review_panel(packet, settings, interactive=interactive))
    _paths_block(packet, settings)
    if packet.fields:
        _print_block(_fields_table(packet))
    issues = _issues_table(packet)
    if issues is not None:
        _print_block(issues)
    _print_questions(packet)
    _print_answers(packet)
    if packet.blocked_submits:
        _info(f"填表期间拦截了 {packet.blocked_submits} 次提交尝试（页面没有被提交）")


def _ask_choice(packet: ReviewPacket, settings: Settings | None = None) -> str:
    blocked = _blockers(packet)
    why = (["先在 Chrome 窗口里处理"] if _chrome_blockers(packet) else []) + (
        [_PROFILE_BLOCKER] if packet.profile_example else []
    )
    # a disabled entry always says why
    submit = f"1 提交（暂不可用：{'、'.join(why)}）" if blocked else "1 提交"
    ui.get_console().print(Text(f"  {submit}   2 修改   3 放弃（默认）"))
    while True:
        choice = str(typer.prompt("  请选择 [1/2/3] (3)", default="3", show_default=False)).strip()
        if choice not in {"1", "2", "3"}:
            _warn("请输入 1、2 或 3")
            continue
        if choice == "1" and blocked:
            if _chrome_blockers(packet):
                fix = "先在 Chrome 窗口里处理（见「你现在要做」），然后选 2 重新检查"
            else:
                fix = _profile_fix(settings) + "，然后选 2 重新检查"
            _warn("现在还不能提交：" + "、".join(blocked), fix=fix)
            continue
        return choice


def _result_rows(result: ApplyResult, settings: Settings | None) -> list[tuple[str, Text | str]]:
    rows: list[tuple[str, Text | str]] = []
    if result.applied_date or result.excel_updated:
        excel = "Excel 已更新" if result.excel_updated else "Excel 没有更新"
        rows.append(("投递日期", f"{result.applied_date or '(未记录)'} · {excel}"))
    if result.receipt_png:
        shown, path = _vault_file(result.receipt_png, settings)
        rows.append(("回执", _linked(shown, path)))
    if result.receipt_txt:
        shown, path = _vault_file(result.receipt_txt, settings)
        rows.append(("页面文本", _linked(shown, path)))
    return rows


def _success_human(result: ApplyResult) -> None:
    settings = _settings_or_none()
    result = _clean_result(result)
    ui.print_success(_asc(f"已提交，招聘网站显示了确认页面：状态 → {result.status}"))
    _rows(_result_rows(result, settings))
    for warning in result.warnings:
        _warn(warning)
    _next_step("招聘方回复后运行 ", "/sync-gmail", "（或 ", "landed gmail sync", "）更新状态")


def _unconfirmed_human(result: ApplyResult, *, ctrl_c: bool = False) -> None:
    """The "may have been sent" screen (also after Ctrl+C during a submit)."""
    settings = _settings_or_none()
    result = _clean_result(result)
    token = ui.LEVEL_TOKENS["warning"]
    if result.interrupted and result.submit_button is None:
        headline = "提交被中断：不确定有没有点下提交，可能已经投递成功"
    else:
        headline = "点击了提交，但没有看到确认页面：可能已经投递成功"
    ui.print_hanging(
        Text.assemble((ui.glyph(token), token.rich_style), " "),
        Text(headline, style=token.rich_style),
        indent=2,
    )
    rows: list[tuple[str, Text | str]] = [("岗位状态", f"仍是 {result.status}（没有记为 Applied）")]
    if result.evidence_png:
        shown, path = _vault_file(result.evidence_png, settings)
        rows.append(("截图", _linked(shown, path)))
    else:
        none = "没有截图（提交被中断）" if result.interrupted else "没有截图（页面读不到）"
        rows.append(("截图", Text(none, style="ld.muted")))
    _rows(rows)
    if ctrl_c:
        _warn(_CTRL_C_AFTER_CLICK)
    for warning in result.warnings:
        _warn(warning)
    _next_step("先到邮箱或招聘网站确认这份申请有没有送达。" + _RESOLVE_LEAD)
    _resolve_rows(result.job_id)


def _unconfirmed_error(result: ApplyResult) -> ConfirmationRequired:
    why = "可能已经投递成功，也可能页面出错；没有记为 Applied，也不会自动放弃。"
    if result.interrupted:
        why = "提交被中断（" + _CTRL_C_AFTER_CLICK + "）；没有记为 Applied，也不会自动放弃。"
    return ConfirmationRequired(
        "点击了提交，但没有看到确认页面",
        why=why + f"截图：{result.evidence_png or '(没有)'}",
        fix=resolve_fix(result.job_id),
        code="submit_unconfirmed",
        details={"result": result.model_dump(mode="json")},
        title="提交结果未确认",
    )


def _review_error(result: ApplyResult) -> ConfirmationRequired:
    reasons = "、".join(REASON_LABELS[r] for r in result.reasons) or "页面变化"
    return ConfirmationRequired(
        f"点击提交后页面要求你处理：{reasons}",
        why="申请还没有提交成功（例如出现了验证码，或有必填项被页面判为无效）。",
        fix=f"在 Chrome 窗口里处理后重新运行 `landed apply start {result.job_id}`。",
        code="review_required",
        details={"result": result.model_dump(mode="json")},
        title="还需要你处理",
    )


def _finish(result: ApplyResult, *, json_mode: bool, auto: bool = False) -> None:
    """Print a submit result; anything but SUBMITTED exits 5 (the human must look again)."""
    if result.state is ApplyState.SUBMITTED:
        data = result.model_dump(mode="json")
        payload = {"result": data, "auto_submitted": True} if auto else data
        ui.emit(payload, json_mode=json_mode, human=lambda: _success_human(result))
        return
    if result.state is ApplyState.SUBMITTED_UNCONFIRMED:
        if json_mode:
            raise _unconfirmed_error(result)
        _unconfirmed_human(result)
        raise typer.Exit(code=5)
    raise _review_error(result)


def _packet_error(packet: ReviewPacket) -> ConfirmationRequired:
    """``review_required`` (exit 5) with the packet; 「提交」 is offered only when it can work."""
    job = packet.job_id
    start = f"`uv run landed --json apply start {job}`"
    abort = f"`uv run landed --json apply abort {job}`"
    show = (
        "把确认界面（公司、岗位、网站、简历文件、open_answers 的全文——source 为 draft 的仍然"
        "是草稿——以及每条 warning）给用户看"
    )
    blockers = _chrome_blockers(packet)
    if blockers:
        return ConfirmationRequired(
            "需要你先在 Chrome 里处理：" + "、".join(blockers),
            why="页面上还有只能由你本人处理的事；处理之前不能提交（浏览器停在当前页）。",
            fix=f"{show}；请用户在求职 Chrome 窗口里处理"
            f"（{'；'.join(_todo(packet))}），处理好后重新 {start}；「放弃」→ {abort}。",
            code="review_required",
            details={"packet": packet.model_dump(mode="json")},
            title="需要你先在 Chrome 里处理",
        )
    if packet.profile_example:
        return ConfirmationRequired(
            "申请资料还是示例数据：现在不能提交",
            why="Applicant_Profile.json 里还是示例的姓名和 example.com 邮箱。",
            fix=f"{show}；请用户{_profile_fix(_settings_or_none())}，然后重新 {start}；"
            f"「放弃」→ {abort}。",
            code="review_required",
            details={"packet": packet.model_dump(mode="json")},
            title="申请资料还是示例",
        )
    reasons = "、".join(packet.reason_labels) or "最终提交需要你确认"
    return ConfirmationRequired(
        f"表单已填好，停在提交前：{reasons}",
        why="APPLY_MODE=assist：最终提交必须由用户本人决定（浏览器停在当前页，不会提交）。",
        fix=f"{show}；用户本人说「提交」"
        f"→ `uv run landed --json apply submit {job} --nonce <nonce>`（Claude Code "
        "会弹出权限确认，用户批准即最终提交）；「修改」→ 在 Chrome 窗口里改好后重新 "
        f"{start}；「放弃」→ {abort}。",
        code="review_required",
        details={"packet": packet.model_dump(mode="json")},
        title="需要你确认：即将提交申请",
    )


def _auto_submit(
    settings: Settings, packet: ReviewPacket, *, progress: bool = True
) -> ApplyResult | None:
    mode, _ = effective_mode(settings)
    if mode != "auto" or not packet.auto_submit_ready or packet.nonce is None:
        return None
    with _progress(_SUBMITTING, enabled=progress):
        return submit_application(settings, packet.job_id, nonce=packet.nonce, decided_by="auto")


def _start(
    settings: Settings,
    ref: str,
    options: dict[str, Any],
    *,
    progress: bool = True,
    message: str = _FILLING,
) -> ReviewPacket:
    with _progress(message, enabled=progress):
        return start_application(settings, ref, **options)


def _submit_attempt(settings: Settings, packet: ReviewPacket) -> ApplyResult | None:
    """Submit; a refusal (nothing clicked) or a page that asks for more → None (re-check)."""
    try:
        with _progress(_SUBMITTING):
            result = submit_application(settings, packet.job_id, nonce=packet.nonce or "")
    except SubmitBlockedError as err:
        _warn(f"没有提交：{err.what}", fix=err.fix or None)
        return None
    if result.state is ApplyState.REVIEW_REQUIRED:
        reasons = "、".join(REASON_LABELS[r] for r in result.reasons) or "页面变化"
        _warn(
            f"点击提交后页面要求你处理：{reasons}（申请还没有提交成功）",
            fix="在 Chrome 窗口里处理后按回车重新检查",
        )
        return None
    return result


def _interactive_loop(
    settings: Settings, ref: str, packet: ReviewPacket, options: dict[str, Any]
) -> ApplyResult | AbortResult:
    for _ in range(_MAX_EDIT_ROUNDS):
        render_review(packet, settings)
        choice = _ask_choice(packet, settings)
        if choice == "3":
            return abort_application(settings, packet.job_id)
        use_drafts = False
        if choice == "1":
            result = _submit_attempt(settings, packet)
            if result is not None:
                return result
        else:
            _info("在求职 Chrome 窗口里修改表单（不会提交）。")
            use_drafts = bool(packet.drafts) and bool(
                typer.confirm("  把上面的草稿填进表单？", default=False)
            )
        typer.prompt("  改好后按回车重新检查", default="", show_default=False)
        packet = _start(
            settings,
            ref,
            {**options, "use_drafts": use_drafts, "reload": False},
            message=_RECHECKING,
        )
    return abort_application(settings, packet.job_id)


def _abort_human(result: AbortResult) -> None:
    settings = _settings_or_none()
    _info(f"{result.note}（浏览器停在当前页）")
    if result.archived:
        shown, path = _vault_file(result.archived, settings)
        _rows([("旧记录", _linked(shown, path))])
    if result.aborted:
        _next_step("想重新开始时运行 ", f"landed apply start {result.job_id}")


def _resolve_human(result: ResolveResult) -> None:
    settings = _settings_or_none()
    if not result.resolved:
        _info(result.note)
        for warning in result.warnings:
            _warn(warning)
        return
    if result.submitted:
        ui.print_success(_asc(result.note))  # the note names the status once
    else:
        _info(result.note)
    rows: list[tuple[str, Text | str]] = []
    if result.submitted:
        excel = "Excel 已更新" if result.excel_updated else "Excel 没有更新"
        rows.append(("投递日期", f"{result.applied_date or '(未记录)'} · {excel}"))
    if result.receipt_png:
        shown, path = _vault_file(result.receipt_png, settings)
        rows.append(("回执", _linked(shown, path)))
    elif result.evidence_png:
        shown, path = _vault_file(result.evidence_png, settings)
        rows.append(("提交后截图", _linked(shown, path)))
    _rows(rows)
    for warning in result.warnings:
        _warn(warning)
    if result.submitted:
        _next_step("招聘方回复后运行 ", "/sync-gmail", "（或 ", "landed gmail sync", "）更新状态")
    else:
        _next_step("想重新投递时运行 ", f"landed apply start {result.job_id}")


def _non_interactive_review(packet: ReviewPacket, settings: Settings) -> None:
    render_review(packet, settings, interactive=False)
    token = ui.LEVEL_TOKENS["warning"]
    ui.print_hanging(
        Text.assemble((ui.glyph(token), token.rich_style), " "),
        Text.assemble(
            "这个窗口不能交互确认：在终端里直接运行 ",
            (f"landed apply start {packet.job_id}", "ld.cmd"),
            "，或在 Claude Code 里用 ",
            (f"/apply {packet.job_id}", "ld.cmd"),
        ),
        indent=2,
    )
    _rows([("放弃", Text(f"landed apply abort {packet.job_id}", style="ld.cmd"))])


@apply_app.command("start", help="填好申请表，停在提交前等你确认。Fill and stop for review.")
def start_command(  # noqa: PLR0917 - Typer maps parameters to CLI options
    ctx: typer.Context,
    ref: Annotated[str, typer.Argument(metavar=cli_help.JOB_ID, help=_REF_HELP)],
    engine: Annotated[
        str | None,
        typer.Option("--engine", metavar="playwright", help=_ENGINE_HELP),
    ] = None,
    answer: Annotated[
        list[str] | None,
        typer.Option(
            "--answer", metavar="<KEY=TEXT>", help="开放问题的回答，可重复。Open-question answer."
        ),
    ] = None,
    use_drafts: Annotated[
        bool,
        typer.Option("--use-drafts", help="填入上一轮确认界面里的草稿。Fill drafts."),
    ] = False,
    reload: Annotated[
        bool,
        typer.Option("--reload", help="在同一标签页重新打开申请页。Reload the page."),
    ] = False,
    no_llm: Annotated[
        bool, typer.Option("--no-llm", help="草稿只摘母版简历原句，不调用 LLM。No LLM.")
    ] = False,
) -> None:
    """Fill the form and stop at the review (exit 5 with the packet unless a TTY can ask)."""
    flags = ui.app_context(ctx)
    options: dict[str, Any] = {
        "engine": engine,
        "answers": parse_answers(answer or []),
        "use_drafts": use_drafts,
        "reload": reload,
        "use_llm": not no_llm,
    }
    with _human_errors(ctx):
        _start_flow(ref, options, json_mode=flags.json)


def _start_flow(ref: str, options: dict[str, Any], *, json_mode: bool) -> None:
    _require_attended(ref)
    settings = get_settings()
    packet = _start(settings, ref, options, progress=not json_mode)
    try:
        auto = _auto_submit(settings, packet, progress=not json_mode)
    except KeyboardInterrupt:
        if not json_mode:
            ui.get_console().print()
        _submit_interrupted(settings, packet.job_id, json_mode=json_mode)
        raise
    if auto is not None:
        if not json_mode and auto.state is ApplyState.SUBMITTED:
            ui.print_warning("APPLY_MODE=auto：页面没有任何需要确认的问题，已自动提交")
        _finish(auto, json_mode=json_mode, auto=True)
        return
    if json_mode:
        raise _packet_error(packet)
    if not interactive():
        _non_interactive_review(packet, settings)
        raise typer.Exit(code=5)
    try:
        outcome = _interactive_loop(settings, ref, packet, options)
    # typer.prompt raises typer.Abort (typer vendors its own click) on Ctrl+C / end of input; the
    # real click package only comes with some extras, so the base install never imports it
    except (typer.Abort, KeyboardInterrupt):
        ui.get_console().print()
        _interrupted(settings, packet.job_id)
    if isinstance(outcome, AbortResult):
        _abort_human(outcome)
        return
    _finish(outcome, json_mode=False)


def _submit_interrupted(settings: Settings, ref: str, *, json_mode: bool) -> None:
    """After Ctrl+C during a submit: show what really happened (never "cancelled" then).

    A clicked, unconfirmed submit → the "may have been sent" screen (exit 5); a confirmed one
    → the success result (exit 0). Returns only when nothing was clicked.
    """
    pending = pending_unconfirmed(settings, ref)
    if pending is not None:
        if json_mode:
            raise _unconfirmed_error(pending) from None
        _unconfirmed_human(pending, ctrl_c=True)
        raise typer.Exit(code=5) from None
    done = submitted_result(settings, ref)
    if done is not None:
        _finish(done, json_mode=json_mode)
        raise typer.Exit(code=0) from None


def _interrupted(settings: Settings, job_id: str, *, json_mode: bool = False) -> NoReturn:
    """Ctrl+C: after a click the form may be at the employer — say so, never "cancelled"."""
    _submit_interrupted(settings, job_id, json_mode=json_mode)
    try:
        abort_application(settings, job_id)
    except LandedError as err:  # a state that must not be aborted: show why
        if json_mode:
            raise
        _warn(err.what, fix=err.fix or None)
        raise typer.Exit(code=err.exit_code) from None
    _info(_CANCELLED)
    raise typer.Exit(code=130) from None


# ── submit / abort / resolve ────────────────────────────────────────────────────────────────


@apply_app.command("submit", help="提交你确认过的申请表（需要一次性确认码）。Submit.")
def submit_command(
    ctx: typer.Context,
    ref: Annotated[str, typer.Argument(metavar=cli_help.JOB_ID, help=_REF_HELP)],
    nonce: Annotated[
        str,
        typer.Option(
            "--nonce", metavar="<确认码>", help="`apply start` 给出的一次性确认码。One-time token."
        ),
    ],
) -> None:
    """Submit the reviewed form; exit 0 only when the confirmation page was seen."""
    flags = ui.app_context(ctx)
    with _human_errors(ctx):
        _require_attended(ref)
        settings = get_settings()
        try:
            with _progress(_SUBMITTING, enabled=not flags.json):
                result = submit_application(settings, ref, nonce=nonce)
        except KeyboardInterrupt:
            if not flags.json:
                ui.get_console().print()
            _submit_interrupted(settings, ref, json_mode=flags.json)
            if flags.json:
                raise
            _info(_NOT_CLICKED.format(job_id=ref))
            raise typer.Exit(code=130) from None
        _finish(result, json_mode=flags.json)


@apply_app.command("abort", help="放弃这次投递（不会提交）。Abort the application.")
def abort_command(
    ctx: typer.Context,
    ref: Annotated[str, typer.Argument(metavar=cli_help.JOB_ID, help=_REF_HELP)],
) -> None:
    """Stop the current application and invalidate its one-time token (works headless)."""
    flags = ui.app_context(ctx)
    with _human_errors(ctx):
        result = abort_application(get_settings(), ref)
    ui.emit(
        result.model_dump(mode="json"), json_mode=flags.json, human=lambda: _abort_human(result)
    )


@apply_app.command(
    "resolve",
    help="告诉 Landed 上次未确认的提交是否送达（只由你本人运行）。Resolve a submit.",
)
def resolve_command(
    ctx: typer.Context,
    ref: Annotated[str, typer.Argument(metavar=cli_help.JOB_ID, help=_REF_HELP)],
    submitted: Annotated[
        bool,
        typer.Option(
            "--submitted",
            help="已经投递：记为 Applied。It was sent.",
            show_default=False,
        ),
    ] = False,
    not_submitted: Annotated[
        bool,
        typer.Option(
            "--not-submitted",
            help="没有投递：可以重新开始。It was not sent.",
            show_default=False,
        ),
    ] = False,
) -> None:
    """Record the user's answer after a click without a confirmation page (refused headless)."""
    flags = ui.app_context(ctx)
    if submitted == not_submitted:
        message = (
            "--submitted 和 --not-submitted 只能选一个"
            if submitted
            else "请写明结果：--submitted（已经投递）或 --not-submitted（没有投递）"
        )
        raise typer.BadParameter(message, param_hint="--submitted / --not-submitted")
    with _human_errors(ctx):
        result = resolve_application(get_settings(), ref, submitted=submitted)
    ui.emit(
        result.model_dump(mode="json"), json_mode=flags.json, human=lambda: _resolve_human(result)
    )
