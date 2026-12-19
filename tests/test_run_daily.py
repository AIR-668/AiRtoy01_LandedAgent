"""scripts/run_daily.sh runs Claude Code headless in restricted, read-only mode."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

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
    assert writes == ["Edit(./vault/.landed/**)"]
    hook = settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert "guard.py" in hook
