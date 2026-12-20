"""scripts/hooks/soc_guard.py keeps alert-prone patterns out of development Bash commands.

Every blocked string is assembled from segments at runtime (CLAUDE.md, 安全红线), so this file never
spells one out. Nothing here runs the commands: the hook only reads them as JSON from stdin.
"""

from __future__ import annotations

import importlib.util
import ipaddress
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "scripts" / "hooks" / "soc_guard.py"
RULES_FILE = HOOK.with_name("soc_rules.json")
SYSTEM_PYTHON = Path("/usr/bin/python3")


def _load_hook() -> ModuleType:
    spec = importlib.util.spec_from_file_location("soc_guard", HOOK)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


soc = _load_hook()
RULES = soc.load_rules()


def seg(*parts: str) -> str:
    return "".join(parts)


LOOP_V4 = seg("12", "7.0", ".0.", "1")
LINK_LOCAL_V4 = seg("16", "9.25", "4.16", "9.25", "4")
PRIVATE_A = seg("1", "0.20.30.40")
PRIVATE_C = seg("19", "2.16", "8.1.20")
SHARED_V4 = seg("10", "0.10", "0.10", "0.200")
LOOP_V6 = seg(":", ":", "1")
ULA_V6 = seg("fd", "00:", ":5")
LINK_LOCAL_V6 = seg("fe", "80:", ":1")
LOOP_NAME = seg("local", "host")
META_NAME = seg("meta", "data", ".goo", "gle", ".inter", "nal")
HTTP = seg("http", "://")
HTTPS = seg("https", "://")
HEREDOC = seg("<", "<")
TMP = seg("/", "tmp", "/")
TMPDIR = seg("$", "TMP", "DIR")
SHOW = "printf '%s' "

ALLOWED = [
    "uv run pytest -q",
    "uv run ruff check .",
    "git commit -F ../_pm_notes/msg.txt",
    'export PATH="$HOME/.local/bin:$PATH"',
    SHOW + HTTPS + "example.com/jobs/123",
    SHOW + HTTPS + "www.example.org/careers",
    SHOW + "192.0.2.10 198.51.100.7 203.0.113.9",
    SHOW + HTTPS + "[2001:db8::1]/",
    SHOW + "'Chrome/158.0.0.0'",
    SHOW + "'data: 3 rows'",
    "python3 -c 'print(1 << 2)'",
    "python3 -c 'print(\"abc\"[::-1])'",
    "echo $((1<<3))",
    "cat " + HEREDOC + "< hello",
    "ls -la " + TMP,
    "rm -rf " + TMP + "old-build",
    "git log --since 10:30:00",
    "uv run landed --json vault list --status OA",
    "uv run landed --json intel search 'Example Co' --role 'Data Analyst'",
]

HEREDOCS = [
    "cat " + HEREDOC + "'EOF' > notes.txt\nhello\nEOF",
    "python3 - " + HEREDOC + "PY\nprint(1)\nPY",
    "cat " + HEREDOC + "-EOF > a.txt\n\tline\n\tEOF",
    'git commit -m "$(cat ' + HEREDOC + "'EOF'\nsubject\nEOF\n)\"",
]

TEMP_SCRIPTS = [
    "python3 " + TMP + "check.py",
    "bash " + TMP + "x.sh",
    TMP + "x.sh",
    "uv run " + TMP + "check.py",
    "uv run python " + TMP + "check.py",
    "cd " + TMP + "work && python3 check.py",
    "cd " + TMP.rstrip("/") + " && ./run.sh",
    "python3 " + TMPDIR + "/check.py",
    "env FOO=1 node " + seg("/private", TMP) + "x.js",
]

ADDRESSES = [
    SHOW + HTTP + LOOP_V4 + ":8080/",
    SHOW + LOOP_V4,
    SHOW + HTTP + LINK_LOCAL_V4 + "/latest/",
    SHOW + PRIVATE_A,
    SHOW + HTTP + PRIVATE_C + "/",
    SHOW + HTTP + SHARED_V4 + "/",
    SHOW + HTTP + "[" + LOOP_V6 + "]:8080/",
    SHOW + LOOP_V6,
    SHOW + ULA_V6,
    SHOW + LINK_LOCAL_V6,
    SHOW + HTTP + "[" + seg("::ffff:", LOOP_V4) + "]/",
    SHOW + HTTP + str(int(ipaddress.IPv4Address(LOOP_V4))) + "/",
    SHOW + HTTP + hex(int(ipaddress.IPv4Address(LOOP_V4))) + "/",
    SHOW + HTTP + LOOP_NAME + ":3000/",
    SHOW + LOOP_NAME.upper(),
    SHOW + HTTP + "app." + LOOP_NAME + "/",
    SHOW + HTTP + META_NAME + "/",
    SHOW + META_NAME,
    SHOW + HTTPS + "wiki" + seg(".co", "rp") + "/page",
    SHOW + HTTPS + "printer" + seg(".l", "an") + "/",
    SHOW + HTTP + "intranet/",
]

SCHEMES = [
    *(SHOW + scheme + "example" for scheme in RULES["schemes"]),
    *(SHOW + scheme.upper() + "example" for scheme in RULES["schemes"]),
    SHOW + RULES["data_scheme"] + "text/plain,hello",
    SHOW + RULES["data_scheme"] + ",hello",
]


def run_hook(command: str, *, python: str = sys.executable) -> subprocess.CompletedProcess[str]:
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(ROOT)}
    return subprocess.run(
        [python, str(HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


@pytest.mark.parametrize("command", ALLOWED)
def test_ordinary_commands_pass(command: str) -> None:
    assert soc.check_command(command, str(ROOT), RULES) == ""


@pytest.mark.parametrize("command", HEREDOCS)
def test_heredocs_are_blocked(command: str) -> None:
    assert "heredoc" in soc.check_command(command, str(ROOT), RULES)


@pytest.mark.parametrize("command", TEMP_SCRIPTS)
def test_scripts_in_temp_directories_are_blocked(command: str) -> None:
    assert "temp directory" in soc.check_command(command, str(ROOT), RULES)


def test_a_shell_already_in_a_temp_directory_cannot_run_scripts() -> None:
    assert "temp directory" in soc.check_command("python3 check.py", TMP + "work", RULES)
    assert soc.check_command("git status", TMP + "work", RULES) == ""


@pytest.mark.parametrize("command", ADDRESSES)
def test_loopback_metadata_and_internal_hosts_are_blocked(command: str) -> None:
    reason = soc.check_command(command, str(ROOT), RULES)
    assert "the command names" in reason
    assert "example.com" in reason  # the fix points at a harmless example


@pytest.mark.parametrize("command", SCHEMES)
def test_dangerous_schemes_are_blocked(command: str) -> None:
    assert "URL scheme" in soc.check_command(command, str(ROOT), RULES)


def test_the_hook_blocks_with_exit_2_and_a_reason() -> None:
    result = run_hook(HEREDOCS[0])
    assert result.returncode == 2
    assert result.stderr.startswith("Blocked by scripts/hooks/soc_guard.py: ")
    assert "Write / Edit" in result.stderr


def test_the_hook_lets_ordinary_commands_and_other_tools_through() -> None:
    assert run_hook("uv run pytest -q").returncode == 0
    payload = {"tool_name": "Read", "tool_input": {"file_path": "README.md"}}
    for raw in (json.dumps(payload), "not json"):
        result = subprocess.run(
            [sys.executable, str(HOOK)],
            input=raw,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert result.returncode == 0
        assert result.stderr == ""


def run_hook_on_code_page(command: str) -> subprocess.CompletedProcess[bytes]:
    """The hook with cp1252 standard streams (a Windows console), fed raw UTF-8 JSON as Claude
    Code sends it. ``服`` is E6 9C 8D in UTF-8; cp1252 cannot decode 0x8D."""
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(ROOT)}
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
        env={**os.environ, "PYTHONIOENCODING": "cp1252"},
        timeout=20,
        check=False,
    )


def test_a_code_page_console_neither_crashes_the_hook_nor_skips_the_check() -> None:
    result = run_hook_on_code_page("cat <<EOF服务\n服务器\nEOF服务\n")
    assert result.returncode == 2
    assert "uses a heredoc (EOF服务)" in result.stderr.decode("utf-8")
    ordinary = run_hook_on_code_page("echo 服务器")
    assert ordinary.returncode == 0 and ordinary.stderr == b""


@pytest.mark.skipif(not SYSTEM_PYTHON.exists(), reason="no system python3")
def test_the_hook_runs_on_the_system_python() -> None:
    assert run_hook("uv run pytest -q", python=str(SYSTEM_PYTHON)).returncode == 0
    assert run_hook(ADDRESSES[0], python=str(SYSTEM_PYTHON)).returncode == 2


def test_no_file_spells_out_a_blocked_string() -> None:
    blocked = [
        *RULES["loopback_names"],
        META_NAME,
        *RULES["schemes"],
        RULES["data_scheme"] + "text",
        LOOP_V4,
        LINK_LOCAL_V4,
    ]
    for path in (RULES_FILE, HOOK, Path(__file__)):
        text = path.read_text(encoding="utf-8").lower()
        found = [item for item in blocked if item.lower() in text]
        assert found == [], path.name


def test_project_settings_register_the_hook_for_bash() -> None:
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    entries = settings["hooks"]["PreToolUse"]
    soc_entries = [e for e in entries if "soc_guard.py" in json.dumps(e)]
    assert len(soc_entries) == 1
    assert soc_entries[0]["matcher"] == "Bash"
    assert "guard.py" in json.dumps(entries[0])  # the original guard stays first
