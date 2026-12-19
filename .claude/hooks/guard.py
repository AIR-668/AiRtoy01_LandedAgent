#!/usr/bin/env python3
"""PreToolUse guard for Claude Code sessions working on Landed Agent.

Blocks (exit code 2, reason on stderr):
  * reading or writing secret files: .env (not .env.example), credentials.json, token.json
  * `git push --force` in any form, and pushes that delete or prune remote refs
    (`--delete`, `-d`, `:branch`, `--mirror`, `--prune`)
  * mutating GitHub API calls (`gh api -X DELETE|PUT|PATCH`, `gh repo|release delete`)
  * skipping git hooks (`--no-verify`, `git commit -n`) — the privacy gate lives in the hooks
  * `git commit` while the current branch is `main` or `develop`
  * `git reset --hard` and `git clean -x/-X` (would wipe the ignored vault/ and .env)
  * deleting the private `vault/` directory or anything inside it

Headless mode (LANDED_HEADLESS=1, set by scripts/run_daily.sh) is an allow-list instead:
only single `uv run landed --json <read-only workflow>` commands may run (never `apply`), and
files may only be written inside `vault/`.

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
PUSH_DESTRUCTIVE_RE = re.compile(
    r"\bgit\b[^;&|]*\bpush\b[^;&|]*"
    r"(\s--delete\b|\s-[a-zA-Z]*d\b|\s--mirror\b|\s--prune\b|\s:\S)"
)
NO_VERIFY_RE = re.compile(
    r"\bgit\b[^;&|]*\b(?:commit|push|merge|rebase|am|cherry-pick)\b[^;&|]*\s--no-verify\b"
    r"|\bgit\b[^;&|]*\bcommit\b[^;&|]*\s-[a-zA-Z]*n[a-zA-Z]*\b"
)
GH_MUTATE_RE = re.compile(
    r"\bgh\s+api\b[^;&|]*(?:\s-X\s*|\s--method[\s=]+)['\"]?(?:DELETE|PUT|PATCH)\b"
    r"|\bgh\s+(?:repo|release|secret|variable|ruleset)\s+delete\b",
    re.IGNORECASE,
)
COMMIT_RE = re.compile(r"\bgit\b(?:\s+-C\s+\S+)?\s+commit\b")
RESET_HARD_RE = re.compile(r"\bgit\b[^;&|]*\breset\b[^;&|]*--hard\b")
CLEAN_IGNORED_RE = re.compile(r"\bgit\b[^;&|]*\bclean\b[^;&|]*\s-[a-zA-Z]*[xX]")
VAULT_PATH = r"(?<![\w.-])(?:\./)?vault(?:/\S*)?(?=[\s;&|)'\"]|$)"
RM_VAULT_RE = re.compile(r"\b(?:rm|rmdir|unlink|trash|shred)\b[^;&|]*" + VAULT_PATH)
FIND_DELETE_VAULT_RE = re.compile(
    r"\bfind\b[^;&|]*" + VAULT_PATH + r"[^;&|]*(?:\s-delete\b|\s-exec(?:dir)?\s+rm\b)"
)
MV_VAULT_RE = re.compile(r"\bmv\b\s+(?:-\S+\s+)*" + VAULT_PATH)
PROTECTED_BRANCHES = {"main", "develop"}
QUOTED_RE = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")

HEADLESS_ALLOWED_RE = re.compile(
    r"^\s*uv run landed --json "
    r"(?:gmail sync|scout run|scout ingest|prep run|prep star|intel \w+|brief run|"
    r"export excel|vault show|vault list|vault board|notify \w+)(?:\s|$)"
)
SHELL_META_RE = re.compile(r"[;&|`<>\n]|\$\(")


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
            ["git", "symbolic-ref", "--short", "-q", "HEAD"],  # works on unborn branches too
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


def headless() -> bool:
    return os.environ.get("LANDED_HEADLESS") == "1"


def check_bash_headless(command: str) -> None:
    unquoted = QUOTED_RE.sub("''", command)
    if SHELL_META_RE.search(unquoted) or not HEADLESS_ALLOWED_RE.match(command):
        deny(
            "headless runs (LANDED_HEADLESS=1) may only run single read-only "
            "`uv run landed --json <workflow>` commands; applying, git, gh and other shell "
            "commands are not allowed."
        )


def check_bash(command: str, cwd: str) -> None:
    if headless():
        check_bash_headless(command)
    # Flag checks ignore quoted text so commit messages cannot trigger them.
    flags = QUOTED_RE.sub("''", command)
    if SECRET_TOKEN_RE.search(command) and not EXISTENCE_CHECK_RE.match(command):
        deny(
            "the command references a secret file (.env / credentials.json / token.json). "
            "Secrets are only read by the landed CLI at runtime; use `landed config show` "
            "(values are masked) or `landed doctor` instead."
        )
    if FORCE_PUSH_RE.search(command):
        deny("force push is forbidden. Ask the user before any history rewrite.")
    if PUSH_DESTRUCTIVE_RE.search(flags):
        deny(
            "pushes that delete or prune remote branches/tags (--delete, -d, :ref, --mirror, "
            "--prune) are irreversible. Ask the user first."
        )
    if GH_MUTATE_RE.search(flags):
        deny(
            "mutating GitHub API calls (DELETE/PUT/PATCH, gh … delete) need the user's "
            "confirmation. The user can run scripts/publish_to_github.sh themselves."
        )
    if NO_VERIFY_RE.search(flags):
        deny("skipping git hooks (--no-verify / commit -n) bypasses the privacy gate.")
    if RESET_HARD_RE.search(flags):
        deny("`git reset --hard` discards work. Use `git reset --soft` or `git stash`.")
    if CLEAN_IGNORED_RE.search(flags):
        deny("`git clean -x/-X` deletes ignored files, including vault/ and .env.")
    if RM_VAULT_RE.search(command) or FIND_DELETE_VAULT_RE.search(command):
        deny("deleting vault/ (real personal data) requires explicit user confirmation.")
    if MV_VAULT_RE.search(command):
        deny("moving vault/ (real personal data) requires explicit user confirmation.")
    if COMMIT_RE.search(flags):
        branch = current_branch(cwd)
        if branch in PROTECTED_BRANCHES:
            deny(
                "direct commits to '" + branch + "' are not allowed. "
                "Create a feature/* (or release/*, hotfix/*) branch and merge with --no-ff."
            )


def check_headless_write(path: str, cwd: str) -> None:
    vault = os.path.realpath(os.path.join(cwd, "vault"))
    target = os.path.realpath(os.path.join(cwd, path))
    if target != vault and not target.startswith(vault + os.sep):
        deny("headless runs may only write inside vault/: " + path)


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
        if path and tool != "Read" and headless():
            check_headless_write(path, cwd)
    elif tool in {"Grep", "Glob"}:
        path = tool_input.get("path") or ""
        if path and is_secret_path(path):
            deny("searching inside secret files is not allowed: " + os.path.basename(path))
    elif tool == "Bash":
        check_bash(tool_input.get("command") or "", cwd)
    elif headless() and tool in {"WebFetch", "WebSearch"}:
        deny("headless runs do not browse the web; intel uses the landed CLI.")


if __name__ == "__main__":
    main()
