"""scripts/run_daily.sh runs Claude Code headless in restricted, read-only mode."""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

fcntl = pytest.importorskip("fcntl", reason="the daily shell runner requires POSIX file locking")

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run_daily.sh"
SETTINGS = ROOT / "scripts" / "headless.settings.json"


def dry_run(*args: str) -> str:
    env = {k: v for k, v in os.environ.items() if k != "LANDED_HEADLESS"}
    out = subprocess.run(
        ["bash", str(SCRIPT), "--dry-run", *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=True,
    )
    return out.stdout


def test_dry_run_uses_restricted_headless_flags() -> None:
    out = dry_run()
    assert "LANDED_HEADLESS=1" in out
    for flag in ("--restricted", "--strict-mcp-config", "--permission-mode", "dontAsk"):
        assert flag in out
    assert "headless.settings.json" in out
    assert "--allowedTools" not in out  # additive flags would merge with developer settings
    assert "apply" not in out


def test_extra_arguments_are_passed_to_the_command() -> None:
    assert "--skip-scout" in dry_run("--", "--skip-scout")


def test_headless_settings_allow_only_read_only_workflows() -> None:
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    perms = settings["permissions"]
    assert perms["defaultMode"] == "dontAsk"
    bash_allow = [r for r in perms["allow"] if r.startswith("Bash(")]
    assert bash_allow
    assert all(r.startswith("Bash(uv run landed --json ") for r in bash_allow)
    assert not any("apply" in r for r in perms["allow"])
    for rule in ("Bash(git:*)", "Bash(gh:*)", "Bash(bash:*)", "WebFetch", "Bash(uv run python:*)"):
        assert rule in perms["deny"]
    writes = [r for r in perms["allow"] if r.startswith(("Write(", "Edit("))]
    # Path-scoped file rules must be spelled Edit(...): Claude Code never matches Write(path).
    assert writes == ["Edit(./vault/.landed/prep/**)", "Edit(./vault/.landed/scout/**)"]
    hook = settings["hooks"]["PreToolUse"][0]["hooks"][0]
    assert "guard.py" in hook["command"]
    # A hook that crashes or times out must block the call, not let it through (fail closed).
    assert hook["onFailure"] == "block"
    assert not any("intel" in r for r in perms["allow"])  # `intel fetch <url>` = outbound channel


def test_headless_settings_deny_secret_reads_and_shell_tools() -> None:
    deny = json.loads(SETTINGS.read_text(encoding="utf-8"))["permissions"]["deny"]
    for rule in (
        "Read(./.env)",
        "Read(**/*.env)",
        "Read(./.mcp.json)",
        "Read(**/.mcp.json)",
        "Read(**/client_secret*.json)",
        "Read(**/credentials.json)",
        "Read(**/token.json)",
        "Bash(uv run landed --json intel:*)",
    ):
        assert rule in deny, rule
    # dontAsk still runs Claude Code's built-in read-only commands (cat, grep, …) without a
    # prompt, so they are denied explicitly: none of them is needed for the briefing.
    for program in ("cat", "head", "tail", "grep", "find", "ls", "echo", "env", "printenv"):
        assert f"Bash({program}:*)" in deny, program


# ── the scheduled run cannot trigger an application ─────────────────────────────────────────

GUARD = ROOT / ".claude" / "hooks" / "guard.py"
JOB = "acme-backend-engineer-20261219"
#: Every way the headless agent could try to apply (CLI spellings, the slash command, Chrome).
APPLY_ATTEMPTS = [
    f"uv run landed --json apply start {JOB}",
    f"uv run landed --json apply submit {JOB} --nonce 123456",
    f"uv run landed apply submit {JOB} --nonce 1",
    f"uv run landed --json -v apply start {JOB}",
    f"uv run landed -v --json apply submit {JOB} --nonce 1",
    f"uv run landed --verbose --json apply start {JOB}",
    f"uv run --quiet landed apply start {JOB}",
    f"landed apply start {JOB}",
    "uv run landed --json chrome launch",
    f"/apply {JOB}",
    f"uv run landed --json brief run; uv run landed --json apply start {JOB}",
    f"uv run landed --json brief run && landed apply submit {JOB}",
    f"uv run landed --json brief run $(uv run landed apply start {JOB})",
    "bash scripts/launch_chrome.sh",
    "uv run python -c 'import landed_agent.auto_applier'",
]
#: Other things an unattended run must not do (an outbound fetch of an arbitrary URL).
OTHER_FORBIDDEN = [
    "uv run landed --json intel fetch https://example.com/interview",
    "uv run landed --json intel search acme",
]
#: Allowed by prefix (Claude Code matches the start of the command) and stopped by the guard hook:
#: substitutions inside double quotes still run, and ``--out`` would choose where files go.
HOOK_ONLY = [
    f'uv run landed --json brief run "$(uv run landed apply start {JOB})"',
    f'uv run landed --json brief run "`uv run landed apply start {JOB}`"',
    'uv run landed --json brief run "${HOME}"',
    "uv run landed --json brief run --out /tmp/brief.md",
    "uv run landed --json brief run --out=/tmp/brief.md",
]
READ_ONLY_WORKFLOWS = [
    "uv run landed --json gmail sync --days 14",
    "uv run landed --json scout run --limit 20",
    "uv run landed --json brief run --skip-gmail",
    "uv run landed --json notify test",
]


def _allow_prefixes() -> list[str]:
    perms = json.loads(SETTINGS.read_text(encoding="utf-8"))["permissions"]
    prefixes = []
    for rule in perms["allow"]:
        if rule.startswith("Bash("):
            assert rule.endswith(":*)"), rule  # prefix rules only, no wildcards in the middle
            prefixes.append(rule[len("Bash(") : -len(":*)")])
    return prefixes


def _allowed(command: str) -> bool:
    """Claude Code prefix semantics: every sub-command must start with an allowed prefix."""
    parts = [p.strip() for p in re.split(r"&&|\|\||[;|\n]|\$\(", command) if p.strip()]
    return all(any(part.startswith(prefix) for prefix in _allow_prefixes()) for part in parts)


@pytest.mark.parametrize("command", APPLY_ATTEMPTS + OTHER_FORBIDDEN)
def test_no_allow_rule_admits_an_apply_command(command: str) -> None:
    assert not _allowed(command)


@pytest.mark.parametrize("command", READ_ONLY_WORKFLOWS)
def test_read_only_workflows_stay_allowed(command: str) -> None:
    assert _allowed(command)


def test_every_apply_spelling_is_also_explicitly_denied() -> None:
    deny = json.loads(SETTINGS.read_text(encoding="utf-8"))["permissions"]["deny"]
    prefixes = [
        r[len("Bash(") : -len(":*)")] for r in deny if r.startswith("Bash(") and r.endswith(":*)")
    ]
    for command in APPLY_ATTEMPTS[:9]:
        assert any(command.startswith(prefix) for prefix in prefixes), command
    assert not any(
        "apply" in rule for rule in json.loads(SETTINGS.read_text())["permissions"]["allow"]
    )


def _guard(command: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "LANDED_ALLOW_MASTER_EDIT"}
    env["LANDED_HEADLESS"] = "1"
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(ROOT)}
    return subprocess.run(
        [sys.executable, str(GUARD)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=20,
        check=False,
    )


@pytest.mark.parametrize("command", APPLY_ATTEMPTS + OTHER_FORBIDDEN + HOOK_ONLY)
def test_headless_guard_hook_blocks_every_apply_attempt(command: str) -> None:
    result = _guard(command)
    assert result.returncode == 2, command
    assert "headless" in result.stderr


@pytest.mark.parametrize("raw", ["not json", "[]", ""])
def test_headless_guard_fails_closed_on_unparsable_input(raw: str) -> None:
    env = {k: v for k, v in os.environ.items() if k != "LANDED_ALLOW_MASTER_EDIT"}
    run = functools.partial(
        subprocess.run,
        [sys.executable, str(GUARD)],
        input=raw,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert run(env={**env, "LANDED_HEADLESS": "1"}).returncode == 2
    supervised = {k: v for k, v in env.items() if k != "LANDED_HEADLESS"}
    assert run(env=supervised).returncode == 0  # a person is watching: do not get in the way


@pytest.mark.parametrize("command", READ_ONLY_WORKFLOWS)
def test_headless_guard_hook_lets_the_brief_run(command: str) -> None:
    assert _guard(command).returncode == 0


def test_only_bash_read_write_tools_no_skill_or_slash_command_tool() -> None:
    out = dry_run()
    tools = re.search(r"--tools\s+(\S+)", out)
    assert tools is not None
    assert tools.group(1).replace("\\", "") == "Bash,Read,Write"
    for tool in ("Skill", "SlashCommand", "Task", "Agent", "WebFetch", "WebSearch", "Edit"):
        assert tool not in tools.group(1)


@pytest.mark.parametrize(
    "extra",
    [["/apply", JOB], ["--skip-scout", "/apply"], ["--skip-gmail;", "/apply"], ["--apply"], [""]],
)
def test_extra_arguments_cannot_smuggle_in_apply(extra: list[str]) -> None:
    env = {k: v for k, v in os.environ.items() if k != "LANDED_HEADLESS"}
    result = subprocess.run(
        ["/bin/bash", str(SCRIPT), "--dry-run", "--", *extra],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
    )
    assert result.returncode == 2
    assert "refusing /morning-brief argument" in result.stderr
    assert "would run" not in result.stdout


@pytest.mark.parametrize("value", ["abc", "0", "-5", "1.5"])
def test_timeout_must_be_a_positive_integer(value: str) -> None:
    result = subprocess.run(
        ["/bin/bash", str(SCRIPT), "--dry-run", "--timeout", value],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 2


# ── a real (non-dry) run with a fake `claude` ───────────────────────────────────────────────

FAKE_CLAUDE = """#!/bin/bash
{
  printf 'LANDED_HEADLESS=%s\\n' "${LANDED_HEADLESS:-unset}"
  for arg in "$@"; do printf 'ARG %s\\n' "$arg"; done
} > "$FAKE_RECORD"
echo "fake claude output"
exec sleep "${FAKE_SLEEP:-0}"
"""


@pytest.fixture
def fake_env(tmp_path: Path) -> dict[str, str]:
    """PATH = a bin dir with a fake `claude` first; logs and lock under tmp_path."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    claude = bin_dir / "claude"
    claude.write_text(FAKE_CLAUDE, encoding="utf-8")
    claude.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    return {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": str(home),
        "LANDED_DAILY_LOG_DIR": str(tmp_path / "logs"),
        "FAKE_RECORD": str(tmp_path / "record.txt"),
    }


def run_daily(
    env: dict[str, str], *args: str, timeout: int = 60
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["/bin/bash", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
        check=False,
    )


def test_real_run_exports_headless_and_logs(fake_env: dict[str, str], tmp_path: Path) -> None:
    result = run_daily(fake_env, "--", "--skip-scout")
    assert result.returncode == 0, result.stderr
    record = (tmp_path / "record.txt").read_text(encoding="utf-8").splitlines()
    assert record[0] == "LANDED_HEADLESS=1"
    args = [line.removeprefix("ARG ") for line in record[1:]]
    assert args[:2] == ["-p", "/morning-brief --skip-scout"]
    assert "--restricted" in args
    assert args[args.index("--tools") + 1] == "Bash,Read,Write"
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    assert args[args.index("--settings") + 1] == str(SETTINGS)
    assert not any("apply" in arg for arg in args)
    logs = list((tmp_path / "logs").glob("????-??-??.log"))
    assert len(logs) == 1
    text = logs[0].read_text(encoding="utf-8")
    assert "fake claude output" in text
    assert "finished with exit code 0" in text
    assert logs[0].stat().st_mode & 0o777 == 0o600
    assert lock_is_free(tmp_path / "logs" / ".daily.lock")  # released when the run ended


def lock_is_free(lock: Path) -> bool:
    fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)  # closing drops the lock again
    return True


@pytest.fixture
def held_lock(tmp_path: Path) -> Iterator[Path]:
    """Another run holds the kernel lock (this test process takes it, like run_daily.sh)."""
    lock = tmp_path / "logs" / ".daily.lock"
    lock.parent.mkdir(parents=True)
    fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        yield lock
    finally:
        os.close(fd)


def last_log(tmp_path: Path) -> str:
    return next((tmp_path / "logs").glob("????-??-??.log")).read_text(encoding="utf-8")


def test_a_running_instance_blocks_reentry(
    fake_env: dict[str, str], tmp_path: Path, held_lock: Path
) -> None:
    held_lock.write_text(f"{os.getpid()} {int(time.time())}\n", encoding="utf-8")
    result = run_daily(fake_env)
    assert result.returncode == 0
    assert "skipped (another run is in progress)" in result.stdout
    assert not (tmp_path / "record.txt").exists()  # claude never started
    # one parseable status line that `landed schedule status` reads as a skipped run
    assert re.search(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d skipped \(", last_log(tmp_path), re.M)


def test_a_lock_held_far_past_the_timeout_is_reported_as_stuck(
    fake_env: dict[str, str], tmp_path: Path, held_lock: Path
) -> None:
    held_lock.write_text(f"4242 {int(time.time()) - 7200}\n", encoding="utf-8")
    result = run_daily(fake_env)
    assert result.returncode == 0
    assert "skipped (previous run has held the lock for more than 1875s: pid 4242)" in (
        result.stdout
    )
    assert not (tmp_path / "record.txt").exists()  # a live lock is never broken


@pytest.mark.parametrize("leftover", ["99999 0\n", "", "garbage $(touch /tmp/x)\n"])
def test_a_leftover_lock_file_nobody_holds_is_not_a_lock(
    fake_env: dict[str, str], tmp_path: Path, leftover: str
) -> None:
    """After a reboot or a SIGKILL the file is still there, but the kernel lock is gone."""
    lock = tmp_path / "logs" / ".daily.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text(leftover, encoding="utf-8")
    (tmp_path / "logs" / ".run.lock").mkdir()  # the old mkdir-style lock is ignored
    (tmp_path / "logs" / ".run.lock" / "pid").write_text(str(os.getpid()), encoding="utf-8")
    result = run_daily(fake_env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "skipped" not in result.stdout
    assert (tmp_path / "record.txt").exists()


def test_a_killed_run_releases_the_lock(fake_env: dict[str, str], tmp_path: Path) -> None:
    lock = tmp_path / "logs" / ".daily.lock"
    lock.parent.mkdir(parents=True)
    # Takes the lock the way run_daily.sh does (lockf on macOS, flock on Linux), then hangs.
    take = "if [[ -x /usr/bin/lockf ]]; then /usr/bin/lockf -s -t 0 9; else flock -n 9; fi"
    script = f'exec 9>>"$1"; {take} && exec sleep 60'
    holder = subprocess.Popen(["/bin/bash", "-c", script, "x", lock])
    try:
        deadline = time.monotonic() + 10
        while lock_is_free(lock):
            assert time.monotonic() < deadline, "the holder never took the lock"
            time.sleep(0.05)
        holder.send_signal(signal.SIGKILL)
        holder.wait(timeout=10)
    finally:
        if holder.poll() is None:
            holder.kill()
    result = run_daily(fake_env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "record.txt").exists()


def test_timeout_stops_a_hanging_run(fake_env: dict[str, str], tmp_path: Path) -> None:
    result = run_daily({**fake_env, "FAKE_SLEEP": "60"}, "--timeout", "1", timeout=40)
    assert result.returncode == 124
    log = next((tmp_path / "logs").glob("????-??-??.log")).read_text(encoding="utf-8")
    assert "timeout after 1s" in log
    assert "finished with exit code 124" in log


def test_missing_claude_exits_127(fake_env: dict[str, str], tmp_path: Path) -> None:
    (tmp_path / "bin" / "claude").unlink()
    env = {**fake_env, "PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "HOME": str(tmp_path / "home")}
    if shutil.which("claude", path=f"/usr/bin:/bin:{tmp_path / 'home'}/.local/bin"):
        pytest.skip("a real claude is on the minimal PATH")
    if any(Path(d, "claude").exists() for d in ("/opt/homebrew/bin", "/usr/local/bin")):
        pytest.skip("run_daily.sh appends /opt/homebrew/bin and /usr/local/bin, where claude lives")
    result = run_daily(env)
    assert result.returncode == 127
