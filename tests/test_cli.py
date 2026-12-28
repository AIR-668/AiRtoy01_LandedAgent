"""Tests for the `landed` CLI (Typer CliRunner, offline)."""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner, Result

from landed_agent import __version__, config, llm
from landed_agent.cli import app, unexpected_error
from landed_agent.config import Settings, today
from landed_agent.errors import BudgetExceededError, ConfigError
from landed_agent.llm import UsageLedger

ENV = {"COLUMNS": "200", "NO_COLOR": "1"}


def run(*args: str) -> Result:
    return CliRunner().invoke(app, list(args), env=ENV)


def fake_key() -> str:
    return "sk-" + "proj-" + "Zz9" * 12 + "a1b2"


def test_version() -> None:
    result = run("--version")
    assert result.exit_code == 0
    assert result.stdout.strip() == f"landed {__version__}"


def test_help_lists_sub_apps() -> None:
    result = run("--help")
    assert result.exit_code == 0
    for word in ("config", "llm", "--json", "--verbose"):
        assert word in result.stdout
    assert run().exit_code in {0, 2}  # no args → help


def test_usage_errors_exit_2() -> None:
    assert run("no-such-command").exit_code == 2
    result = run("llm", "usage", "--day", "2026-13-01")
    assert result.exit_code == 2
    assert "YYYY-MM-DD" in result.output


@pytest.mark.parametrize(
    "args",
    [
        ["--json", "no-such-command"],
        ["--json", "--bogus"],
        ["--json", "llm", "usage", "--day", "2026-13-01"],
        ["--json", "config", "show", "--nope"],
        ["config", "show", "--json"],  # misplaced global flag: still answer in JSON
    ],
)
def test_usage_errors_in_json_mode(args: list[str]) -> None:
    result = run(*args)
    assert result.exit_code == 2
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "usage_error"
    assert payload["error"]["why"]
    assert "--help" in payload["error"]["fix"]
    assert set(payload["error"]) == {"code", "what", "why", "fix", "details"}


def test_bracketed_paths_render_literally(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    vault = tmp_path / "[old]" / "vault"
    monkeypatch.setenv("LANDED_VAULT_PATH", str(vault))
    config.reset_settings_cache()
    for command in (["config", "show"], ["config", "paths"]):
        result = CliRunner().invoke(app, command, env={"COLUMNS": "400", "NO_COLOR": "1"})
        assert result.exit_code == 0, result.output
        assert str(vault) in result.stdout, command


def test_config_show_human(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", fake_key())
    config.reset_settings_cache()
    result = run("config", "show")
    assert result.exit_code == 0, result.output
    assert "OPENAI_API_KEY" in result.stdout
    assert "sk-proj-…a1b2 (set)" in result.stdout
    assert fake_key() not in result.output
    assert "LANDED_VAULT_PATH" in result.stdout
    assert "未找到" in result.stdout  # no .env in the isolated home


def test_config_show_reports_env_source(landed_home: Path, settings: Settings) -> None:
    (landed_home / ".env").write_text("RESUME_TEMPLATE=compact_pro\n", encoding="utf-8")
    config.reset_settings_cache()
    result = run("config", "show")
    assert result.exit_code == 0
    assert "配置来源" in result.stdout
    assert "compact_pro" in result.stdout


def test_config_show_json_is_masked(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", fake_key())
    config.reset_settings_cache()
    result = run("--json", "config", "show")
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["ok"] is True
    assert data["settings"]["openai_api_key"] == "sk-proj-…a1b2 (set)"
    assert data["settings"]["tavily_api_key"] == "(not set)"
    assert data["env_file_exists"] is False
    assert fake_key() not in result.output


def test_config_paths(settings: Settings, landed_home: Path) -> None:
    human = run("config", "paths")
    assert human.exit_code == 0, human.output
    assert "master_resume" in human.stdout
    data = json.loads(run("--json", "config", "paths").stdout)
    assert data["paths"]["project_root"] == str(landed_home)
    assert data["paths"]["jobs"] == str(settings.paths.jobs)
    assert data["exists"]["jobs"] is True
    assert data["exists"]["env_file"] is False


def test_config_paths_warns_when_vault_missing() -> None:
    result = run("config", "paths")
    assert result.exit_code == 0
    assert "vault 目录还不存在" in result.stdout


def test_llm_budget_json(settings: Settings) -> None:
    UsageLedger(settings.db_path).record(
        model="gpt-6-luna",
        purpose="score",
        prompt_tokens=1,
        completion_tokens=1,
        cost_usd=0.5,
        day=today(settings),
    )
    result = run("--json", "llm", "budget")
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["ok"] is True
    assert data["budget_usd"] == 2.0
    assert data["spent_usd"] == pytest.approx(0.5)
    assert data["remaining_usd"] == pytest.approx(1.5)
    assert data["used_pct"] == 25.0
    assert data["openai_configured"] is False


def test_llm_budget_human(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    result = run("llm", "budget")
    assert result.exit_code == 0
    assert "$0.00 / $2.00" in result.stdout
    assert "未配置 OPENAI_API_KEY" in result.stdout
    monkeypatch.setenv("OPENAI_API_KEY", fake_key())
    config.reset_settings_cache()
    UsageLedger(settings.db_path).record(
        model="m",
        purpose="p",
        prompt_tokens=0,
        completion_tokens=0,
        cost_usd=2.5,
        day=today(settings),
    )
    result = run("llm", "budget")
    assert "今日预算已用完" in result.stdout


def test_llm_usage(settings: Settings) -> None:
    empty = run("llm", "usage")
    assert empty.exit_code == 0
    assert "没有 LLM 调用记录" in empty.stdout
    day = today(settings)
    ledger = UsageLedger(settings.db_path)
    ledger.record(
        model="gpt-6-luna",
        purpose="score",
        prompt_tokens=1200,
        completion_tokens=300,
        cost_usd=0.004,
        day=day,
    )
    ledger.record(
        model="gpt-6-sol",
        purpose="tailor",
        prompt_tokens=10,
        completion_tokens=5,
        cost_usd=0.25,
        day=day,
    )
    human = run("llm", "usage", "--day", day.isoformat())
    assert human.exit_code == 0, human.output
    for word in ("score", "tailor", "gpt-6-sol", "1,200", "<$0.01", "$0.25"):
        assert word in human.stdout
    data = json.loads(run("--json", "llm", "usage").stdout)
    assert data["calls"] == 2
    assert data["by_purpose"]["tailor"]["cost_usd"] == pytest.approx(0.25)
    assert data["budget_usd"] == 2.0


# ── error handling ───────────────────────────────────────────────────────────────────────────


def _raise(exc: BaseException) -> Any:
    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise exc

    return boom


def test_landed_error_renders_three_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    err = ConfigError("`.env` 中有 1 项设置无法解析。", why="原因在这里。", fix="改一下 `.env`。")
    monkeypatch.setattr(config, "masked_settings", _raise(err))
    result = run("config", "show")
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "✗ 配置有误" in result.stderr
    for part in ("发生了什么", "为什么", "下一步", "原因在这里。", "改一下 `.env`。"):
        assert part in result.stderr
    assert "Traceback" not in result.stderr


def test_landed_error_json(monkeypatch: pytest.MonkeyPatch) -> None:
    err = BudgetExceededError("超了", why="预算", fix="明天再来", details={"spent_usd": 2.1})
    monkeypatch.setattr(llm, "_budget_data", _raise(err))
    result = run("--json", "llm", "budget")
    assert result.exit_code == 3
    data = json.loads(result.stdout)
    assert data == {
        "ok": False,
        "error": {
            "code": "budget_exceeded",
            "what": "超了",
            "why": "预算",
            "fix": "明天再来",
            "details": {"spent_usd": 2.1},
        },
    }


def test_landed_error_verbose_shows_traceback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "masked_settings", _raise(ConfigError("坏了")))
    result = run("-v", "config", "show")
    assert result.exit_code == 1
    assert "Traceback (most recent call last)" in result.stderr


def test_settings_error_from_env_is_rendered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANDED_TIMEZONE", "Nowhere/Land")
    result = run("--json", "config", "show")
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"]["code"] == "config_error"


def test_unexpected_error_is_friendly(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "sk-" + "Q7" * 15
    monkeypatch.setattr(config, "masked_settings", _raise(ValueError(f"kaboom {secret}")))
    result = run("config", "show")
    assert result.exit_code == 1
    assert "出现了意外错误" in result.stderr
    assert "ValueError: kaboom <secret>" in result.stderr
    assert "--verbose" in result.stderr
    assert "Traceback" not in result.stderr
    assert secret not in result.output

    verbose = run("--verbose", "config", "show")
    assert verbose.exit_code == 1
    assert "Traceback (most recent call last)" in verbose.stderr
    assert "ValueError" in verbose.stderr
    assert secret not in verbose.output


def test_unexpected_error_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm, "_budget_data", _raise(KeyError("missing")))
    result = run("--json", "llm", "budget")
    assert result.exit_code == 1
    error = json.loads(result.stdout)["error"]
    assert error["code"] == "unexpected_error"
    assert error["details"] == {"exception": "KeyError"}


def test_unexpected_error_truncates_long_messages() -> None:
    err = unexpected_error(RuntimeError("x" * 500))
    assert len(err.why) < 250
    assert err.why.endswith("…")
    assert unexpected_error(RuntimeError()).why == "RuntimeError"


def test_console_script_entry_point(landed_home: Path) -> None:
    """The real console-script path (not CliRunner) renders errors the same way."""
    code = (
        "import sys; from landed_agent.cli import app; sys.argv = ['landed', *sys.argv[1:]]; app()"
    )
    env = {"LANDED_HOME": str(landed_home), "LANDED_TIMEZONE": "Nowhere/Land", "PATH": ""}
    if sys.platform == "win32":
        # Windows has no passwd database fallback for Path.home() in a minimal environment.
        env["USERPROFILE"] = str(landed_home)
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    done = subprocess.run(
        [sys.executable, "-c", code, "--json", "config", "show"],
        capture_output=True,
        encoding="utf-8",
        env=env,
        check=False,
        timeout=60,
    )
    assert done.returncode == 1, done.stderr
    assert json.loads(done.stdout)["error"]["code"] == "config_error"
    assert "Traceback" not in done.stderr


# ── suggested commands are safe to paste (review round s9) ───────────────────────────────────

_PLACEHOLDER = re.compile(r"<[^<>\s]+>")
_SPAN = re.compile(r"`((?:uv run )?landed [^`]*)`")


def placeholder_problem(command: str) -> str | None:
    """Why ``command`` is unsafe to paste, or None.

    An unquoted ``<…>`` is a shell redirect: ``<状态> --force`` reads the file ``状态`` and writes
    a file ``--force``. When the last word is a placeholder the trailing ``>`` has no target, so
    the whole line is a parse error and nothing runs, whatever files exist. A quoted
    ``'<job_id>'`` is a plain (unknown) argument.
    """
    words = command.split()
    bare = [w for w in words if _PLACEHOLDER.search(w) and not w.startswith(("'", '"'))]
    if bare and not _PLACEHOLDER.fullmatch(words[-1]):
        return f"`{bare[0]}` is not followed by a placeholder at the end: {command}"
    return None


def _strings(module: Path) -> list[tuple[int, str]]:
    """Every string literal of ``module`` but docstrings; an f-string's fields become ``X``."""
    tree = ast.parse(module.read_text(encoding="utf-8"))
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.Expr):
            docstrings.add(id(body[0].value))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if id(node) in docstrings:
            continue
        if isinstance(node, ast.JoinedStr):
            docstrings.update(id(v) for v in node.values)  # parts are not strings of their own
            text = "".join(
                v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "X"
                for v in node.values
            )
            found.append((node.lineno, text))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.append((node.lineno, node.value))
    return found


def test_placeholder_rule() -> None:
    assert placeholder_problem("landed vault set-status <job_id> <状态>") is None
    assert placeholder_problem("landed vault new-job --company <公司> --role <岗位>") is None
    assert placeholder_problem("landed vault set-status --date 2026-12-19 '<job_id>' Offer") is None
    assert placeholder_problem("landed vault set-status x <状态> --force")
    assert placeholder_problem("landed vault set-status <job_id> Offer --date 2026-12-19")
    assert placeholder_problem("landed intel fetch <url>…")  # `>…` writes a file `…`


def test_no_suggested_command_has_a_placeholder_before_another_word() -> None:
    """Review: a `<…>` placeholder followed by more words is a redirect when pasted; every
    command the CLI suggests (in a backtick span, or a string that is a command) ends in one."""
    import landed_agent

    package = Path(landed_agent.__file__).parent
    offenders: list[str] = []
    checked = 0
    for module in sorted(package.rglob("*.py")):
        for line, text in _strings(module):
            commands = _SPAN.findall(text)
            if text.startswith(("landed ", "uv run landed ")) and "`" not in text:
                commands.append(text)
            for command in commands:
                checked += 1
                problem = placeholder_problem(command)
                if problem:
                    offenders.append(f"{module.relative_to(package)}:{line}: {problem}")
    assert checked > 100  # the scan really reads the suggestions
    assert offenders == []


def test_the_pending_actions_built_at_run_time_follow_the_placeholder_rule() -> None:
    """The scan above reads an f-string's fields as ``X``, so it cannot see the placeholders
    ``email_sync._pending_action`` puts into its commands (``--date <面试那天>``, ``'<job_id>'``,
    ``<状态>``). Every action it can build (each category, each status, one or two candidates
    or none, a mail dated today or after it) is checked here, its commands and code spans alike;
    none uses "…" as a placeholder either."""
    from datetime import date

    from landed_agent import email_sync
    from landed_agent.email_classifier import EmailClassification
    from landed_agent.schemas import JobNote, JobRecord, JobStatus

    def record(job_id: str, status: JobStatus) -> JobRecord:
        note = JobNote(
            job_id=job_id,
            company="[[Contoso]]",
            role="Engineer",
            status=status,
            discovered_date=date(2026, 12, 1),
        )
        return JobRecord(path=Path(f"/Users/user/vault/02_Jobs/{job_id}.md"), job=note)

    statuses = list(JobStatus)
    groups = [[], *([record("a-1", s)] for s in statuses)]
    groups += [[record("a-1", s), record("a-2", t)] for s in statuses for t in statuses]
    categories = [*email_sync.CATEGORY_TO_STATUS, "onsite"]
    checked = 0
    for category in categories:
        data = {"category": "interview_invite", "onsite": True} if category == "onsite" else {}
        cls = EmailClassification.model_validate({"category": category, **data, "confidence": 0.9})
        for records in groups:
            for day in (date(2026, 12, 18), date(2026, 12, 20)):
                action = email_sync._pending_action(cls, records, day=day, today=date(2026, 12, 19))
                if action is None:
                    continue
                commands = [action] if action.startswith("landed ") else _SPAN.findall(action)
                for command in commands:
                    checked += 1
                    assert placeholder_problem(command) is None, action
                    assert "…" not in command, action
    assert checked > 1000
