"""The ``landed`` command-line interface.

Global options go before the sub-command: ``landed --json -v config show``.

Error handling lives in :class:`LandedGroup`: any :class:`~landed_agent.errors.LandedError`
raised by any sub-command becomes the 3-part error panel on stderr (or ``{"ok": false,
"error": {...}}`` on stdout with ``--json``) and exits with ``err.exit_code``; any other exception
becomes a short friendly message (traceback only with ``--verbose``). Because the hook is the
root group's ``invoke``, it works for the console script and for ``typer.testing.CliRunner``.

Adding a module's commands later is one line in the registration block at the bottom:
``app.add_typer(<module>_app, name="<name>")``.
"""

from __future__ import annotations

from typing import Annotated, Any

import typer
from typer._click import Context as ClickContext  # typer>=0.29 vendors Click as typer._click
from typer.core import TyperGroup

from landed_agent import (
    __version__,
    cli_apply,
    cli_brief,
    cli_gmail,
    cli_ops,
    cli_prep,
    cli_resume,
    cli_scout,
    cli_vault,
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
# Control-flow exceptions Typer itself handles (exit codes, Ctrl+C / Ctrl+D).
_PASSTHROUGH: tuple[type[BaseException], ...] = (typer.Exit, typer.Abort, EOFError)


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
    """Wrap a Typer/Click usage error (bad option, missing argument…) for JSON output."""
    is_usage = getattr(exc, "exit_code", 1) == _USAGE_EXIT_CODE
    return LandedError(
        "命令参数有误，命令没有执行。" if is_usage else "命令行出错，命令没有执行。",
        why=exc.format_message(),
        fix=f"运行 `{command_path} --help` 查看用法；全局选项 `--json` / `--verbose` "
        "要写在子命令前面，例如 `landed --json config show`。",
        code="usage_error" if is_usage else "cli_error",
        title="命令参数有误",
    )


def _json_usage_exit(exc: typer.TyperException, command_path: str) -> typer.Exit:
    emit_error(usage_error(exc, command_path=command_path), json_mode=True)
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


class LandedGroup(TyperGroup):
    """Root command group that renders every error the Landed way."""

    def make_context(
        self,
        info_name: str | None,
        args: list[str],
        parent: ClickContext | None = None,
        **extra: Any,
    ) -> ClickContext:
        """Parse the root options; with ``--json``, usage errors become a JSON error object."""
        json_requested = parent is None and _JSON_FLAG in args
        try:
            ctx = super().make_context(info_name, args, parent=parent, **extra)
        except typer.TyperException as exc:
            if not json_requested:
                raise
            raise _json_usage_exit(exc, _command_path(exc, info_name or "landed")) from exc
        ctx.meta[_JSON_FLAG] = json_requested
        return ctx

    def invoke(self, ctx: ClickContext) -> Any:
        """Run the command; turn exceptions into the error panel / JSON error + exit code."""
        try:
            return super().invoke(ctx)
        except _PASSTHROUGH:
            raise
        except typer.TyperException as exc:  # Click usage errors (exit 2) from sub-commands
            if not (_flags(ctx).json or ctx.meta.get(_JSON_FLAG)):
                raise
            raise _json_usage_exit(exc, _command_path(exc, ctx.command_path)) from exc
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
app.add_typer(cli_apply.chrome_app, name="chrome")
app.add_typer(cli_apply.apply_app, name="apply")
app.add_typer(cli_ops.notify_app, name="notify")
app.add_typer(cli_ops.schedule_app, name="schedule")
app.command("doctor", help=cli_ops.DOCTOR_HELP)(cli_ops.doctor_command)
app.add_typer(cli_brief.brief_app, name="brief")
