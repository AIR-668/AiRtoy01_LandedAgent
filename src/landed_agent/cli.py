"""The ``landed`` command-line interface.

Global options go before the sub-command: ``landed --json -v config show``.

Error handling lives in :class:`LandedGroup`: any :class:`~landed_agent.errors.LandedError`
raised by any sub-command becomes the 3-part error panel on stderr (or ``{"ok": false,
"error": {...}}`` on stdout with ``--json``) and exits with ``err.exit_code``; any other exception
becomes a short friendly message (traceback only with ``--verbose``). Click's usage errors (a bad
value, a missing argument, an unknown option) get the same panel, translated by
:func:`landed_agent.cli_help.describe_usage_error`, and exit 2. Because the hooks are the root
group's ``make_context`` / ``invoke``, they work for the console script and for
``typer.testing.CliRunner``.

The help pages are formatted the same way everywhere: before the root group parses anything it
calls :func:`landed_agent.cli_help.polish` on the whole command tree, which gives every option and
argument one readable placeholder style (no ``<bool>`` after a flag, ``<YYYY-MM-DD>``,
``<job_id>``, ``A|B|C|Skip`` …; DESIGN_SYSTEM §8.1), and help text folds at the cell edge
instead of being cut with "…".

Adding a module's commands later is one line in the registration block at the bottom:
``app.add_typer(<module>_app, name="<name>")``.
"""

from __future__ import annotations

import sys
from typing import Annotated, Any

import typer
from typer._click import Context as ClickContext  # typer>=0.29 vendors Click as typer._click
from typer._click.exceptions import ClickException, NoArgsIsHelpError
from typer.core import TyperGroup

from landed_agent import (
    __version__,
    cli_apply,
    cli_brief,
    cli_gmail,
    cli_help,
    cli_ops,
    cli_prep,
    cli_resume,
    cli_scout,
    cli_vault,
    features,
)
from landed_agent.config import config_app
from landed_agent.errors import LandedError
from landed_agent.excel_exporter import export_app
from landed_agent.llm import llm_app
from landed_agent.logging_setup import configure_logging, redact
from landed_agent.ui import AppContext, emit_error

__all__ = ["AppContext", "LandedGroup", "app", "unexpected_error", "usage_error"]

_UNEXPECTED_WHY_MAX = 200
_USAGE_EXIT_CODE = 2
_JSON_FLAG = "--json"
_VERBOSE_FLAGS = frozenset({"--verbose", "-v"})
_HELP_FLAGS = frozenset({"--help", "-h"})
# Control-flow exceptions Typer itself handles (exit codes, Ctrl+C / Ctrl+D).
_PASSTHROUGH: tuple[type[BaseException], ...] = (typer.Exit, typer.Abort, EOFError)


def use_utf8_output() -> None:
    """On Windows, write stdout/stderr as UTF-8 so Chinese text survives a pipe or a redirect.

    A Windows console already shows Unicode, but piped output (``landed --json … > out.json``)
    uses the ANSI code page, where most Chinese characters cannot be encoded. Streams that a
    test runner swapped in (no ``reconfigure``) are left alone; macOS and Linux are untouched.
    """
    if sys.platform != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        encoding = str(getattr(stream, "encoding", "") or "").lower().replace("-", "")
        if reconfigure is not None and encoding != "utf8":
            reconfigure(encoding="utf-8", errors="replace")


def unexpected_error(exc: BaseException) -> LandedError:
    """Wrap a non-Landed exception in a friendly :class:`LandedError` (message redacted)."""
    message = redact(str(exc)).strip()
    if len(message) > _UNEXPECTED_WHY_MAX:
        message = message[: _UNEXPECTED_WHY_MAX - 1] + "…"
    why = f"{type(exc).__name__}: {message}" if message else type(exc).__name__
    return LandedError(
        "命令没有完成：程序遇到了一个意料之外的错误。",
        why=why,
        fix="加 `--verbose` 重跑可以看到 traceback；如果问题重复出现，请带上这段输出提交 issue。",
        code="unexpected_error",
        details={"exception": type(exc).__name__},
        title="出现了意外错误",
    )


def usage_error(exc: typer.TyperException, *, command_path: str = "landed") -> LandedError:
    """Wrap a Typer/Click usage error (bad value, missing argument…) in a :class:`LandedError`.

    The parts follow DESIGN_SYSTEM §7.3 (发生了什么 / 为什么 / 下一步, in Chinese) instead of
    Click's English message; ``code`` stays ``usage_error`` (``cli_error`` for a non-usage Click
    error) and ``details`` names the parameter and the value when they are known.
    """
    is_usage = getattr(exc, "exit_code", 1) == _USAGE_EXIT_CODE
    if isinstance(exc, ClickException):
        parts = cli_help.describe_usage_error(exc, command_path)
    else:
        parts = cli_help.UsageParts(
            "命令行出错，命令没有执行。",
            cli_help.escape_controls(str(exc)),
            f"运行 `{command_path} --help` 查看用法。",
        )
    return LandedError(
        parts.what,
        why=parts.why,
        fix=parts.fix,
        code="usage_error" if is_usage else "cli_error",
        details=parts.details,
        title="命令参数有误" if is_usage else "命令行出错",
    )


def _usage_exit(exc: typer.TyperException, command_path: str, flags: AppContext) -> typer.Exit:
    """Print the translated usage error (panel, or JSON with ``--json``); return the exit."""
    emit_error(
        usage_error(exc, command_path=command_path), json_mode=flags.json, verbose=flags.verbose
    )
    return typer.Exit(getattr(exc, "exit_code", _USAGE_EXIT_CODE))


def _command_path(exc: typer.TyperException, default: str) -> str:
    err_ctx = getattr(exc, "ctx", None)
    return str(getattr(err_ctx, "command_path", "") or default)


def _flags(ctx: ClickContext) -> AppContext:
    obj = ctx.obj
    if isinstance(obj, AppContext):
        return obj
    return AppContext(
        json=bool(ctx.params.get("json_output", False)),
        verbose=bool(ctx.params.get("verbose", False)),
    )


class LandedGroup(cli_help.ReadableHelpCommand, TyperGroup):
    """Root command group: readable help pages and every error rendered the Landed way."""

    def make_context(
        self,
        info_name: str | None,
        args: list[str],
        parent: ClickContext | None = None,
        **extra: Any,
    ) -> ClickContext:
        """Parse the root options; a usage error becomes the error panel (JSON with ``--json``)."""
        if parent is None:
            use_utf8_output()
            cli_help.polish(self)  # before parsing: `landed --help` prints during the parse
        json_requested = parent is None and _JSON_FLAG in args
        try:
            ctx = super().make_context(info_name, args, parent=parent, **extra)
        except typer.TyperException as exc:
            if isinstance(exc, NoArgsIsHelpError) and not json_requested:
                raise  # `landed` alone prints the help page
            flags = AppContext(json=json_requested, verbose=not _VERBOSE_FLAGS.isdisjoint(args))
            raise _usage_exit(exc, _command_path(exc, info_name or "landed"), flags) from exc
        ctx.meta[cli_help.JSON_MODE_KEY] = json_requested
        return ctx

    def resolve_command(
        self, ctx: ClickContext, args: list[str]
    ) -> tuple[str | None, Any, list[str]]:
        """Find the sub-command; a v1.x group (``features.V1X_GROUPS``) runs only with
        ``LANDED_ENABLE_V1X=1``. Its help pages stay readable either way."""
        name, command, rest = super().resolve_command(ctx, args)
        if name in features.V1X_GROUPS and _HELP_FLAGS.isdisjoint(rest):
            features.require_v1x(name)
        return name, command, rest

    def invoke(self, ctx: ClickContext) -> Any:
        """Run the command; turn exceptions into the error panel / JSON error + exit code."""
        try:
            return super().invoke(ctx)
        except _PASSTHROUGH:
            raise
        except typer.TyperException as exc:  # Click usage errors (exit 2) from sub-commands
            flags = _flags(ctx)
            json_mode = flags.json or bool(ctx.meta.get(cli_help.JSON_MODE_KEY))
            if isinstance(exc, NoArgsIsHelpError) and not json_mode:
                raise  # `landed vault` alone prints the group's help page
            flags = AppContext(json=json_mode, verbose=flags.verbose)
            raise _usage_exit(exc, _command_path(exc, ctx.command_path), flags) from exc
        except LandedError as err:
            flags = _flags(ctx)
            emit_error(err, json_mode=flags.json, verbose=flags.verbose)
            raise typer.Exit(err.exit_code) from err
        except Exception as exc:
            flags = _flags(ctx)
            wrapped = unexpected_error(exc)
            wrapped.__cause__ = exc
            emit_error(wrapped, json_mode=flags.json, verbose=flags.verbose)
            raise typer.Exit(wrapped.exit_code) from exc


app = typer.Typer(
    cls=LandedGroup,
    name="landed",
    help="Landed Agent：从找工作到上岸，一路帮你。"
    "An AI job-search agent that helps you go from searching to landed.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
    rich_markup_mode="rich",
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"landed {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    ctx: typer.Context,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json", metavar="", help="在 stdout 输出一个 JSON 对象。Machine-readable output."
        ),
    ] = False,
    verbose: Annotated[
        bool,
        typer.Option("--verbose", "-v", metavar="", help="显示调试日志和 traceback。Debug logs."),
    ] = False,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            metavar="",
            help="显示版本号并退出。Show the version.",
            callback=_version_callback,
            is_eager=True,
        ),
    ] = False,
) -> None:
    """Landed Agent CLI. Global options go before the sub-command: `landed --json config show`."""
    ctx.obj = AppContext(json=json_output, verbose=verbose)
    configure_logging(verbose=verbose)


# ── Sub-command registration: one line per module ────────────────────────────────────────────
app.add_typer(config_app, name="config")
app.add_typer(llm_app, name="llm")
app.add_typer(cli_vault.app, name="vault")
app.add_typer(export_app, name="export")
app.add_typer(cli_resume.app, name="resume")
app.add_typer(cli_scout.app, name="scout")
app.add_typer(cli_gmail.setup_app, name="setup")
app.add_typer(cli_gmail.gmail_app, name="gmail")
app.add_typer(cli_prep.intel_app, name="intel")
app.add_typer(cli_prep.prep_app, name="prep")
# v1.x features (landed_agent.features): hidden from `landed --help`, refused unless
# LANDED_ENABLE_V1X=1
app.add_typer(cli_apply.chrome_app, name="chrome", hidden=True)
app.add_typer(cli_apply.apply_app, name="apply", hidden=True)
app.add_typer(cli_ops.notify_app, name="notify")
app.add_typer(cli_ops.schedule_app, name="schedule", hidden=True)
app.command("doctor", help=cli_ops.DOCTOR_HELP)(cli_ops.doctor_command)
app.add_typer(cli_brief.brief_app, name="brief")
