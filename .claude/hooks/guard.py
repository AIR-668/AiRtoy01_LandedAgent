#!/usr/bin/env python3
"""PreToolUse guard for Claude Code sessions working on Landed Agent.

Blocks (exit code 2, reason on stderr):
  * reading or writing secret files: .env (not .env.example), credentials.json, token.json
  * `git push --force` in any form
  * `git commit` while the current branch is `main` or `develop`
  * `git reset --hard`
  * deleting the private `vault/` directory

Kept dependency-free and Python 3.9 compatible so it runs with the macOS system interpreter.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

SECRET_BASENAMES = {"credentials.json", "token.json"}
SECRET_TOKEN_RE = re.compile(
    r"(?<![\w.-])\.env(?![\w-])(?!\.example)(\.[\w-]+)?(?![\w.-])"
    r"|(?<![\w.-])(?:credentials|token)\.json(?![\w.-])"
)
EXISTENCE_CHECK_RE = re.compile(r"^\s*(test\s+-[efsr]|\[\s+-[efsr]|ls\b)")
FORCE_PUSH_RE = re.compile(
    r"\bgit\b[^;&|]*\bpush\b[^;&|]*(\s--force\b|\s--force-with-lease\b|\s-[a-zA-Z]*f\b|\s\+\S)"
)
COMMIT_RE = re.compile(r"\bgit\b(?:\s+-C\s+\S+)?\s+commit\b")
RESET_HARD_RE = re.compile(r"\bgit\b[^;&|]*\breset\b[^;&|]*--hard\b")
RM_VAULT_RE = re.compile(r"\brm\b[^;&|]*(?<![\w_-])(\./)?vault/?(?=\s|$)")
PROTECTED_BRANCHES = {"main", "develop"}


def is_secret_path(path: str) -> bool:
    base = os.path.basename(path.rstrip("/"))
    if base in SECRET_BASENAMES:
        return True
    if base == ".env":
        return True
    return base.startswith(".env.") and base != ".env.example"


def current_branch(cwd: str) -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=cwd or None,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip()


def deny(reason: str) -> None:
    sys.stderr.write("Blocked by .claude/hooks/guard.py: " + reason + "\n")
    sys.exit(2)


def check_bash(command: str, cwd: str) -> None:
    if SECRET_TOKEN_RE.search(command) and not EXISTENCE_CHECK_RE.match(command):
        deny(
            "the command references a secret file (.env / credentials.json / token.json). "
            "Secrets are only read by the landed CLI at runtime; use `landed config show` "
            "(values are masked) or `landed doctor` instead."
        )
    if FORCE_PUSH_RE.search(command):
        deny("force push is forbidden. Ask the user before any history rewrite.")
    if RESET_HARD_RE.search(command):
        deny("`git reset --hard` discards work. Use `git reset --soft` or `git stash`.")
    if RM_VAULT_RE.search(command):
        deny("deleting vault/ (real personal data) requires explicit user confirmation.")
    if COMMIT_RE.search(command):
        branch = current_branch(cwd)
        if branch in PROTECTED_BRANCHES:
            deny(
                "direct commits to '" + branch + "' are not allowed. "
                "Create a feature/* (or release/*, hotfix/*) branch and merge with --no-ff."
            )


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return
    tool = payload.get("tool_name", "")
    tool_input = payload.get("tool_input") or {}
    cwd = payload.get("cwd") or os.getcwd()

    if tool in {"Read", "Edit", "Write", "MultiEdit", "NotebookEdit"}:
        path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        if path and is_secret_path(path):
            deny("access to secret files is not allowed: " + os.path.basename(path))
    elif tool in {"Grep", "Glob"}:
        path = tool_input.get("path") or ""
        if path and is_secret_path(path):
            deny("searching inside secret files is not allowed: " + os.path.basename(path))
    elif tool == "Bash":
        check_bash(tool_input.get("command") or "", cwd)


if __name__ == "__main__":
    main()
