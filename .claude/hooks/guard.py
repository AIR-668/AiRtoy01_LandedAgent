#!/usr/bin/env python3
"""PreToolUse guard for Claude Code sessions working on Landed Agent.

Blocks (exit code 2, reason on stderr):
  * reading or writing secret files: .env (not .env.example), *.env key files, credentials.json,
    token.json; a key file may only be handed to the CLI as `LANDED_ENV_FILE=<file> uv run landed`
  * `git push --force` in any form, and pushes that delete or prune remote refs
    (`--delete`, `-d`, `:branch`, `--mirror`, `--prune`), however the flag is quoted, escaped or
    abbreviated (`"--delete"`, `\\--force`, `--forc`, `"+main"`)
  * mutating GitHub API calls (`gh api -X DELETE|PUT|PATCH`, `gh repo|release delete`)
  * skipping git hooks (`--no-verify`, `git commit -n`, also quoted) — the privacy gate lives
    in the hooks
  * `git commit` while the current branch is `main`, `develop` or `version/*`
  * `git reset --hard` and `git clean -x/-X` (would wipe the ignored vault/ and .env)
  * deleting or moving the private `vault/` directory or anything inside it (rm, find -delete,
    git rm, mv, git mv)
  These rules read the words of each command wherever it runs (`bash -c`, `$(…)`, a here-doc or
  text fed to a shell, `uv run` / `xargs` / `find -exec` / `watch` / `xcrun` / `script`), so text
  that only mentions them passes: a commit message (`-m "refuse git push --force"`), a here-doc
  copied to a file. `vault` is matched in any case (macOS), and `git -C <dir> commit` checks the
  branch of <dir>.
  * editing any Master_Resume.md (iron rule 1; opt-in LANDED_ALLOW_MASTER_EDIT=1, never headless)
  * writing, moving or deleting what only the landed CLI writes: the application state
    (vault/.landed/apply/, vault/99_Attachments/Receipts/), the intel cache (vault/.landed/intel/)
    and SQLite files (*.db, *.sqlite, *.sqlite3 anywhere, and LANDED_DB_PATH), each with its own
    message. File tools are checked, and so is Bash: redirects (zsh's >! / >| too), tee, touch,
    rm, truncate, dd of=, cp / mv / ln / rsync / install / ditto / scp (also into a directory),
    sed -i and sed `w`, awk `>` and system(), curl -o / wget -O, tar -x -C, unzip -d, patch,
    `python -m json.tool in out`,
    sqlite3 writes (also through attach / .open), shells (`bash -c`, `su -c`, `eval`, `| sh`, `<<<`,
    text piped in with its printf / echo / print escapes decoded), commands in $(…), backticks and
    <(…) (also inside double quotes and unquoted here-docs), the output of a substitution that is
    run (`eval "$(…)"`, `$(printf …)`, `sh <(…)`, `source <(…)`: computed for echo / printf /
    print / cat when nothing in it is expanded first, otherwise asked; a substitution inside double
    quotes is read whole, quotes in it included), and python / node / perl / ruby code given with
    -c / -e
    or as a here-doc that writes and names the path (a run-time command or SQL counts when it
    writes). A folder copied or unpacked onto a folder that holds Landed state has its own
    message. Reads stay allowed.
  * secret files reached through a symlink (the resolved name is checked too)

Headless mode (LANDED_HEADLESS=1, set by scripts/run_daily.sh) is an allow-list instead:
only single `uv run landed --json <read-only workflow>` commands may run (never `apply`), and
files may only be written inside `vault/`.

Kept dependency-free and Python 3.9 compatible so it runs with the macOS system interpreter.
"""

# Known limits (v1.0). This guard is a tripwire for the ordinary ways a session reads a secret
# or writes protected state. It is not a sandbox, and it does not see:
#   * Hard links. A hard link to .env, a session file or the database is a file with its own
#     name and path, so neither the written nor the resolved path shows what it is.
#   * A protected folder that is itself a symlink to a folder with a different name (for
#     example vault/.landed/apply -> /data/sessions). Paths written through the link resolve
#     to /data/sessions/..., which no longer holds the protected name.
#   * Words the shell builds at run time: variables (`$D/x.db`), globs (`.landed/ap*ly`), brace
#     expansion, and a path made by command substitution; code that builds the path or the mode
#     (`Path("vault") / ".landed" / "apply"`, `open(p, mode)`), and a run-time command in code
#     whose protected path is built in pieces too.
#   * Where a command runs and names it does not spell out: `cd` inside the command (paths
#     resolve against the session's cwd), `curl -O` and `wget` without -O (the name comes from
#     the URL), `tar -x` without -C and `unzip` without -d (names come from the archive), and
#     `patch` reading its diff from a file (`patch -i x.diff`, `patch < x.diff`).
#   * Commands read from files or other programs: `sh script.sh`, `python3 script.py` (also a
#     script the same command writes first: `cat > x.sh <<'EOF' … EOF; sh x.sh`),
#     `cat cmds.txt | sh`, perl / ruby backticks, node's async child_process exec / spawn, and
#     writes behind `xargs` / `find -exec` / `xcrun` / `script` (the git / gh / vault rules do
#     look behind them).
#     sqlite3 on a database is refused, for that reason, when its SQL is not on the command line
#     (`< q.sql`, a pipe).
#   * Output run as a command that the guard cannot compute, when it is only part of the command
#     (`$(cmd) args`, `if $(cmd); then`), and output run as a file (`sh $(…)`, `python3 <(…)`).
#     Only `eval`, `sh -c`, `source` / a shell reading `<(…)` and a whole-command `$(…)` ask.
#   * git aliases (`git -c alias.p='push --force' p`, aliases in the git config) are not
#     expanded. `git branch -D` is allowed: local, and recoverable from the reflog.
#   * More than three levels of nesting (`bash -c "sh -c '...'"`, `$(…)` in `$(…)`): deeper
#     writes are not read; the git / gh / vault rules are searched in the text there.
#   * Commands over MAX_COMMAND (256 KB) are only searched as text: refused when they name
#     protected state at all or match a git / gh / vault rule, otherwise their writes are not
#     checked.
#   * LANDED_DB_PATH counts only when it is set in the hook's own environment. The guard never
#     reads .env to find it; a custom path set only in .env is protected only if its name ends
#     in .db / .sqlite / .sqlite3.
# Fail-safe by choice:
#   * Every *.db / *.sqlite / *.sqlite3 file counts as the database, wherever it is (LANDED_DB_PATH
#     may name any file, and may be set only in .env). So `cp landed.db /tmp/backup.db` is
#     refused; `cp landed.db /tmp/landed.db.bak` is the way to back it up.
#   * A folder copied onto a folder that already holds .landed/ is refused, so re-running a vault
#     backup into the same folder is too: back up into a new folder each time.
#   * A here-doc body is read as commands as well whenever the scan is not sure where it ends.
#   * The guard stops itself after GUARD_BUDGET_SECONDS and asks (a hook that times out would
#     let the call run).

from __future__ import annotations

import functools
import json
import os
import re
import shlex
import signal
import subprocess
import sys
from typing import TextIO

SECRET_BASENAMES = {"credentials.json", "token.json", ".mcp.json"}
SECRET_TOKEN_RE = re.compile(
    # .env and .env.<anything> (.env.local, .env.production.local, .env.example.bak); only the
    # exact .env.example is a template
    r"(?<![\w.-])\.env(?![\w-])(?!\.example(?![\w.-]))(?:\.[\w-]+)*(?![\w.-])"
    r"|(?<![\w.-])[\w.-]*\w\.env(?![\w.-])"  # key files kept elsewhere, e.g. openai.env
    r"|(?<![\w.-])(?:credentials|token)\.json(?![\w.-])"
    r"|(?<![\w.-])\.mcp\.json(?![\w.-])"  # MCP server config may carry API keys
    r"|(?<![\w.-])client_secret[\w.-]*\.json(?![\w.-])",  # Google's download, before renaming
    re.IGNORECASE,  # case-insensitive volumes: `cat .ENV` reads .env
)
# A segment that only asks whether a file exists (`test -f .env`, `[ -e x ]`, `ls -la x`): no
# pipe, redirect, substitution or second command, so nothing is read.
_EXISTENCE_WORD = r"(?:[^\s;&|<>`()])+"
EXISTENCE_CHECK_RE = re.compile(
    r"^\s*(?:test\s+-[efsrdLh]\s+"
    + _EXISTENCE_WORD
    + r"|\[\s+-[efsrdLh]\s+"
    + _EXISTENCE_WORD
    + r"\s+\]|ls(?:\s+"
    + _EXISTENCE_WORD
    + r")*)\s*$"
)
# The one way to use a key file: hand its path to the CLI, which reads it itself.
ENV_FILE_ASSIGN_RE = re.compile(r"""\bLANDED_ENV_FILE=(?:"[^"]*"|'[^']*'|[^\s;&|]+)""")
ENV_FILE_HANDOFF_RE = re.compile(
    r"^\s*(?:[A-Z_][A-Z0-9_]*=(?:\"[^\"]*\"|'[^']*'|[^\s;&|]+)\s+)*"
    r"uv\s+run\s+(?:--project\s+\S+\s+)?landed\b[^;&|`$<>]*$"
)
ENV_SEGMENT_SPLIT_RE = re.compile(r"&&|\|\||[;\n]")


def _parts(*patterns: str, flags: int = 0) -> "tuple[re.Pattern[str], ...]":
    return tuple(re.compile(pattern, flags) for pattern in patterns)


# The git / gh / vault rules as raw-text patterns: only the fallback for a command the guard does
# not split into words (_text_rule_message). Everything else is checked word by word
# (_rule_message), so a commit message or a here-doc that only mentions them passes.
# Each check is a chain of parts that follow one another before the next `;`, `&` or `|`
# (`git … push … --force`). _chain finds them in linear time; the regex `git[^;&|]*push…` was
# quadratic when a word repeats (a long here-doc that says "git" on every line).
FORCE_PUSH = _parts(
    r"\bgit\b", r"\bpush\b", r"\s--force\b|\s--force-with-lease\b|\s-[a-zA-Z]*f\b|\s\+\S"
)
PUSH_DESTRUCTIVE = _parts(
    r"\bgit\b", r"\bpush\b", r"\s--delete\b|\s-[a-zA-Z]*d\b|\s--mirror\b|\s--prune\b|\s:\S"
)
NO_VERIFY = (
    _parts(r"\bgit\b", r"\b(?:commit|push|merge|rebase|am|cherry-pick)\b", r"\s--no-verify\b"),
    _parts(r"\bgit\b", r"\bcommit\b", r"\s-[a-zA-Z]*n[a-zA-Z]*\b"),
)
GH_MUTATE_API = _parts(
    r"\bgh\s+api\b",
    r"(?:\s-X\s*|\s--method[\s=]+)['\"]?(?:DELETE|PUT|PATCH)\b",
    flags=re.IGNORECASE,
)
GH_DELETE_RE = re.compile(
    r"\bgh\s+(?:repo|release|secret|variable|ruleset)\s+delete\b", re.IGNORECASE
)
COMMIT_RE = re.compile(r"\bgit\b(?:\s+-C\s+\S+)?\s+commit\b")
RESET_HARD = _parts(r"\bgit\b", r"\breset\b", r"--hard\b")
CLEAN_IGNORED = _parts(r"\bgit\b", r"\bclean\b", r"\s-[a-zA-Z]*[xX]")
VAULT_PATH = r"(?<![\w.-])(?:\./)?(?i:vault)(?:/\S*)?(?=[\s;&|)'\"]|$)"
RM_VAULT = _parts(r"\b(?:rm|rmdir|unlink|trash|shred)\b", VAULT_PATH)
FIND_DELETE_VAULT = _parts(r"\bfind\b", VAULT_PATH, r"\s-delete\b|\s-exec(?:dir)?\s+rm\b")
MV_VAULT_RE = re.compile(r"\bmv\b\s+(?:-\S+\s+)*" + VAULT_PATH)
CHAIN_SEPARATOR_RE = re.compile(r"[;&|]")
FORCE_PUSH_MESSAGE = "force push is forbidden. Ask the user before any history rewrite."
PUSH_DESTRUCTIVE_MESSAGE = (
    "pushes that delete or prune remote branches/tags (--delete, -d, :ref, --mirror, --prune) "
    "are irreversible. Ask the user first."
)
NO_VERIFY_MESSAGE = "skipping git hooks (--no-verify / commit -n) bypasses the privacy gate."
GH_MUTATE_MESSAGE = (
    "mutating GitHub API calls (DELETE/PUT/PATCH, gh … delete) need the user's "
    "confirmation. The user can run scripts/publish_to_github.sh themselves."
)
RESET_HARD_MESSAGE = "`git reset --hard` discards work. Use `git reset --soft` or `git stash`."
CLEAN_IGNORED_MESSAGE = "`git clean -x/-X` deletes ignored files, including vault/ and .env."
VAULT_DELETE_MESSAGE = "deleting vault/ (real personal data) requires explicit user confirmation."
VAULT_MOVE_MESSAGE = "moving vault/ (real personal data) requires explicit user confirmation."
TEXT_RULES = (
    (FORCE_PUSH, FORCE_PUSH_MESSAGE),
    (PUSH_DESTRUCTIVE, PUSH_DESTRUCTIVE_MESSAGE),
    (GH_MUTATE_API, GH_MUTATE_MESSAGE),
    *((parts, NO_VERIFY_MESSAGE) for parts in NO_VERIFY),
    (RESET_HARD, RESET_HARD_MESSAGE),
    (CLEAN_IGNORED, CLEAN_IGNORED_MESSAGE),
    (RM_VAULT, VAULT_DELETE_MESSAGE),
    (FIND_DELETE_VAULT, VAULT_DELETE_MESSAGE),
)


def _chain(text: str, parts: "tuple[re.Pattern[str], ...]") -> bool:
    """``parts`` match one after another within one stretch of ``text`` free of ``;``, ``&`` and
    ``|`` (what ``A[^;&|]*B[^;&|]*C`` means). Linear: the earliest match of each part leaves the
    most room for the next one, so nothing has to be tried twice."""
    start = 0
    for separator in [*CHAIN_SEPARATOR_RE.finditer(text), None]:
        end = separator.start() if separator else len(text)
        pos = start
        for part in parts:
            match = part.search(text, pos, end)
            if match is None:
                break
            pos = match.end()
        else:
            return True
        start = end + 1
    return False


def _text_rule_message(text: str, cwd: str) -> str:
    """The git / gh / vault rules of _rule_message searched in raw text, for a command the guard
    does not split into words (over MAX_COMMAND, or nested deeper than MAX_NESTING). Quoted text
    and here-doc bodies count here, so a message that only mentions a flag is refused as well:
    better a false alarm than a missed force push."""
    for parts, message in TEXT_RULES:
        if _chain(text, parts):
            return message
    if GH_DELETE_RE.search(text):
        return GH_MUTATE_MESSAGE
    if MV_VAULT_RE.search(text):
        return VAULT_MOVE_MESSAGE
    return _protected_branch_message(cwd) if COMMIT_RE.search(text) else ""


PROTECTED_BRANCHES = {"main", "develop"}
# Each major version's release line (version/v1, …): fixes come in through fix/* branches.
PROTECTED_PREFIXES = ("version/",)
# Iron rule 1: the Master Résumé is the user's own record of facts. If Claude could edit it, a
# fabricated "fact" would pass the fact audit, so agents may read it but never change it.
MASTER_RESUME = "master_resume.md"
MASTER_RE = re.compile(r"(?i)(?<![\w.-])master_resume\.md(?![\w.-])")
REDIRECT_TOKENS = {">", ">>", ">|", "&>", "&>>"}
WRAPPERS = {"sudo", "doas", "command", "env", "nice", "nohup", "time", "exec", "builtin"}
REMOVERS = {"rm", "rmdir", "unlink", "truncate", "shred", "trash", "srm", "mv"}
COPIERS = {"cp", "ln", "rsync", "install", "ditto", "scp"}
IN_PLACE_EDITORS = {"sed", "gsed", "perl", "ruby"}
IN_PLACE_FLAG_RE = re.compile(r"^-[a-zA-Z]*i|^--in-place")
GIT_WRITE_MSG_RE = re.compile(r"^\s*git\b(?:\s+-C\s+\S+)?\s+(?:commit|tag)\b")
MASTER_MESSAGE = (
    "Master_Resume.md is the user's own fact record (iron rule 1): agents may read it but "
    "never change it, so the fact audit can't be fooled. Ask the user to edit it in Obsidian "
    "(or start Claude Code with LANDED_ALLOW_MASTER_EDIT=1 for a session they supervise)."
)
# Quoted text, and backslash escapes outside quotes (`\"` is no quote). Matching the escapes as
# well keeps this linear: otherwise every `\"` started a new scan for a closing quote.
QUOTED_RE = re.compile(r"\\.|'[^']*'|\"(?:\\.|[^\"\\])*\"", re.DOTALL)


def _unquoted(command: str) -> str:
    """``command`` with each quoted string replaced by ``''`` (escapes outside quotes kept)."""
    return QUOTED_RE.sub(lambda m: m.group() if m.group()[0] == "\\" else "''", command)


# `intel …` is not here: `prep run` fetches pages itself from URLs the CLI chose, while a free
# `intel fetch <url>` would give untrusted text an outbound channel in an unattended run.
HEADLESS_ALLOWED_RE = re.compile(
    r"^\s*uv run landed --json "
    r"(?:gmail sync|scout run|scout ingest|prep run|prep star|brief run|"
    r"export excel|vault show|vault list|vault board|notify \w+)(?:\s|$)"
)
SHELL_META_RE = re.compile(r"[;&|`<>\n]|\$\(")
# Iron rule 4: the final Submit of an application needs a human. `landed apply submit` (or any
# script reaching submit_application) always goes to a permission prompt the user answers,
# whatever the allow rules say; headless runs are denied before this check.
APPLY_SUBMIT_CODE_RE = re.compile(r"\bsubmit_application\b")  # code reaching the submitter
# `landed` / `landed_agent[.cli]` as a word, also at the end of a path (.venv/bin/landed), but not
# a directory (src/landed_agent/…, /tmp/landed-wt), and `apply` as a word (not cli_apply.py,
# apply.md, feature/apply-command).
LANDED_WORD_RE = re.compile(r"(?<![\w-])landed(?:_agent)?(?![\w/-])", re.IGNORECASE)
APPLY_WORD_RE = re.compile(r"(?<![\w./-])apply(?![\w./-])")
SAFE_APPLY_SUBCOMMANDS = {"preflight", "start", "abort"}
FILE_TOOLS = {"Read", "Edit", "Write", "MultiEdit", "NotebookEdit"}
QUOTE_CHARS_RE = re.compile(r"[\"'\\]")  # the shell drops these when it joins a word (app''ly)
LANDED_MODULES = {"landed_agent", "landed_agent.cli", "landed_agent.__main__"}
# A landed sub-command group the shell cannot change: plain lowercase words (vault, apply, …).
STATIC_GROUP_RE = re.compile(r"[a-z][a-z-]*")
# Programs that run another program from their arguments (`uv run landed`, `xargs landed`).
RUNNERS = WRAPPERS | {
    "uv",
    "uvx",
    "xargs",
    "timeout",
    "gtimeout",
    "caffeinate",
    "find",
    "watch",
    "parallel",
    "arch",
    "stdbuf",
    "setsid",
    "poetry",
    "pipx",
    "hatch",
    "pdm",
}
SEPARATOR_IN_WORD_RE = re.compile(r"[\s;&|()<>]")
APPLY_SUBMIT_MESSAGE = (
    "This submits a real job application (iron rule 4). Approve only if you, the user, said "
    "「提交」 for exactly this job after reviewing the filled form."
)
APPLY_RESOLVE_MESSAGE = (
    "This records whether an unconfirmed application reached the employer (iron rule 4; "
    "--submitted marks the job Applied). Approve only if you, the user, checked the site or "
    "your mailbox yourself and said what you found."
)
# Inside double quotes bash still expands $(…), `…` and ${…}; headless commands never need them.
HEADLESS_RAW_META_RE = re.compile(r"[$`\\\n\r]")
# Outside quotes the shell expands globs, braces and ~ (`--packet .en?` would become .env).
HEADLESS_GLOB_RE = re.compile(r"[*?\[\]{}~]")


def _is_secret_name(base: str) -> bool:
    # lower-cased: macOS volumes are case-insensitive, so `.ENV` opens `.env`
    base = base.lower()
    if base in SECRET_BASENAMES:
        return True
    if base.startswith("client_secret") and base.endswith(".json"):
        return True
    if base == ".env" or (base.endswith(".env") and len(base) > len(".env")):
        return True
    return base.startswith(".env.") and base != ".env.example"


@functools.lru_cache(maxsize=4096)
def _resolved(path: str, cwd: str) -> str:
    """``path`` resolved against ``cwd`` (``~``, ``..``, symlinks); "" when it cannot be."""
    try:
        resolved = os.path.realpath(os.path.join(cwd, os.path.expanduser(path)))
    except (OSError, ValueError):  # a NUL byte, an unreadable loop
        return ""
    return resolved.replace("\\", "/")


def is_secret_path(path: str, cwd: str = "") -> bool:
    """The file's name as written, or the name it resolves to (a symlink), is a secret."""
    if _is_secret_name(os.path.basename(path.rstrip("/"))):
        return True
    resolved = _resolved(path, cwd) if path else ""
    return bool(resolved) and _is_secret_name(os.path.basename(resolved))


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


def _protected_branch_message(cwd: str) -> str:
    branch = current_branch(cwd)
    folded = branch.casefold()  # macOS refs ignore case: Version/v1 moves version/v1
    if folded not in PROTECTED_BRANCHES and not folded.startswith(PROTECTED_PREFIXES):
        return ""
    if folded == "main":
        return (
            "direct commits to '" + branch + "' are not allowed. main only takes a version/vN "
            "line (git merge --no-ff) after the maintainer has tested it and said OK."
        )
    return (
        "direct commits to '" + branch + "' are not allowed. "
        "Create a feature/* or fix/* branch from it and merge it back with --no-ff."
    )


def _write_utf8(stream: TextIO, text: str) -> None:
    """Write ``text`` to ``stream`` as UTF-8 bytes, whatever the console code page.

    On Windows the standard streams use the console code page (cp1252, cp936 ...): a reason
    naming a non-ASCII file would raise UnicodeEncodeError there, and a guard that crashes lets
    the call run. Claude Code reads hook output as UTF-8.
    """
    buffer = getattr(stream, "buffer", None)
    if buffer is None:  # a plain text stream (tests): no encoding step to fail
        stream.write(text)
        return
    stream.flush()
    buffer.write(text.encode("utf-8", "backslashreplace"))
    buffer.flush()


def deny(reason: str) -> None:
    _write_utf8(sys.stderr, "Blocked by .claude/hooks/guard.py: " + reason + "\n")
    sys.exit(2)


def headless() -> bool:
    """Same rule as the CLI: any value except empty / 0 / false / no / off means headless."""
    value = os.environ.get("LANDED_HEADLESS", "").strip().lower()
    return value not in {"", "0", "false", "no", "off"}


def master_edit_allowed() -> bool:
    return os.environ.get("LANDED_ALLOW_MASTER_EDIT") == "1" and not headless()


def is_master_resume(path: str) -> bool:
    return os.path.basename(path.replace("\\", "/")).lower() == MASTER_RESUME


# The submit receipts count as proof that an application went out, so they are guarded too.
APPLY_STATE_RE = re.compile(
    r"(?:^|/)\.landed/apply(?:/|$)|(?:^|/)99_Attachments/Receipts(?:/|$)", re.IGNORECASE
)
APPLY_STATE_MESSAGE = (
    "vault/.landed/apply/ (application sessions, submit nonces) and vault/99_Attachments/Receipts/ "
    "(submit receipts) are written only by the landed CLI (iron rule 4). Use `landed apply abort` "
    "/ `apply resolve` instead."
)


def _matches(pattern: "re.Pattern[str]", path: str, cwd: str) -> bool:
    """The path, as written or resolved (``~``, symlinks, ``..``), matches ``pattern``."""
    written = path.replace("\\", "/")
    return bool(pattern.search(written) or pattern.search(_resolved(path, cwd)))


def is_apply_state(path: str, cwd: str) -> bool:
    return _matches(APPLY_STATE_RE, path, cwd)


# The intel cache and search results decide what counts as a fetched source (多源印证).
INTEL_STATE_RE = re.compile(r"(?:^|/)\.landed/intel(?:/|$)", re.IGNORECASE)
INTEL_STATE_MESSAGE = (
    "vault/.landed/intel/ (fetched pages, search results) is written only by the landed CLI "
    "(iron rule 9): run `landed intel search` / `intel fetch` instead."
)
# The SQLite database holds the job history, the results ledger and the budget. Any SQLite file
# counts: LANDED_DB_PATH may name a file anywhere, and the guard cannot always know where.
DB_FILE_RE = re.compile(r"\.(?:db|sqlite3?)(?:-journal|-wal|-shm)?$", re.IGNORECASE)
DB_STATE_MESSAGE = (
    "SQLite files (*.db, *.sqlite, *.sqlite3, and LANDED_DB_PATH) are treated as Landed's "
    "history database, which only the landed CLI writes. To look inside, run "
    "`sqlite3 <db> 'select …'` or `uv run landed --json vault list`; to back it up, copy it "
    "to a name that does not end in .db / .sqlite (for example landed.db.bak)."
)
DB_SUFFIXES = ("", "-journal", "-wal", "-shm")
# The repository this hook lives in (<repo>/.claude/hooks/guard.py): the CLI's project root.
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@functools.lru_cache(maxsize=16)
def _custom_db_paths(cwd: str) -> "tuple[frozenset[str], frozenset[str]]":
    """LANDED_DB_PATH and its -journal / -wal / -shm files, as written and resolved (lower case).

    Only the hook's own environment counts: the guard never reads .env, which holds the keys. A
    relative path is resolved the way the CLI does: from LANDED_HOME, else from the session's
    directory and from this repository.
    """
    value = os.environ.get("LANDED_DB_PATH", "").strip()
    if not value:
        return frozenset(), frozenset()
    home = os.environ.get("LANDED_HOME", "").strip()
    bases = [os.path.join(cwd, os.path.expanduser(home))] if home else [cwd, PROJECT_ROOT]
    resolved = {_resolved(value, base) for base in bases} - {""}
    written = value.replace("\\", "/")
    return (
        frozenset((written + suffix).lower() for suffix in DB_SUFFIXES),
        frozenset((path + suffix).lower() for path in resolved for suffix in DB_SUFFIXES),
    )


def is_custom_db(path: str, cwd: str) -> bool:
    """``path`` (as written or resolved) is the database LANDED_DB_PATH names."""
    written, resolved = _custom_db_paths(cwd)
    if not written:
        return False
    return path.replace("\\", "/").lower() in written or _resolved(path, cwd).lower() in resolved


def is_database(path: str, cwd: str) -> bool:
    return _matches(DB_FILE_RE, path, cwd) or is_custom_db(path, cwd)


def is_cli_state(path: str, cwd: str) -> bool:
    """The intel cache or a database: state only the landed CLI writes (iron rule 9)."""
    return _matches(INTEL_STATE_RE, path, cwd) or is_database(path, cwd)


def protected_message(path: str, cwd: str) -> str:
    """Why ``path`` (as written or resolved) may not be written; "" when it may."""
    if not path:
        return ""
    if not master_edit_allowed() and (
        MASTER_RE.search(path) or is_master_resume(path) or is_master_resume(_resolved(path, cwd))
    ):
        return MASTER_MESSAGE
    if is_apply_state(path, cwd):
        return APPLY_STATE_MESSAGE
    if _matches(INTEL_STATE_RE, path, cwd):
        return INTEL_STATE_MESSAGE
    return DB_STATE_MESSAGE if is_database(path, cwd) else ""


# ── Bash writes into protected paths ────────────────────────────────────────────────────────

# Bash and zsh operators inside a run of punctuation such as `)>` or `;;` (longest first);
# zsh's clobbering `>!` / `>>!` are joined in _shell_tokens (`!` is not punctuation to shlex).
OPERATOR_RE = re.compile(
    r"[<>]\(|&>>\||&>>|&>\||&>|>>\||>&\||\|\||&&|;;|\|&|>>|>\||>&|<&|<<<|<<|<>|[;&|()<>]"
)
PIPE_TOKENS = {"|", "|&"}
FD_RE = re.compile(r"^(?:\d+|-)$")
SHELL_KEYWORDS = {"{", "}", "!", "if", "then", "else", "elif", "fi", "do", "done", "while", "until"}
# Prefixes that run the next word as the program (`sudo rm`, `timeout 5 rm`); their flags and
# numbers are skipped too.
PREFIXES = WRAPPERS | {"timeout", "gtimeout", "caffeinate", "arch", "stdbuf", "setsid", "ionice"}
PREFIX_ARG_RE = re.compile(r"^-|^\d+(?:\.\d+)?[smhd]?$")
ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish"}
SHELL_C_FLAG_RE = re.compile(r"^-[a-zA-Z]*c[a-zA-Z]*$")
MAX_NESTING = 3  # `bash -c "sh -c '…'"` levels that are followed
TOUCHERS = {"tee", "touch"}
AWKS = {"awk", "gawk", "mawk", "nawk"}
# Options that take a value, per program, so `-t DIR`, `--exclude foo` or `-sSo out` parse right.
_LINK_OPTIONS = {"-t", "--target-directory", "-S", "--suffix"}
VALUE_OPTIONS = {
    "cp": _LINK_OPTIONS,
    "mv": _LINK_OPTIONS,
    "ln": _LINK_OPTIONS,
    "install": _LINK_OPTIONS
    | {"-m", "--mode", "-o", "--owner", "-g", "--group", "-B", "-f", "-h", "-l", "-N", "-T"},
    "rsync": {
        "-e",
        "--rsh",
        "--rsync-path",
        "-f",
        "--filter",
        "--exclude",
        "--include",
        "--exclude-from",
        "--include-from",
        "--files-from",
        "-T",
        "--temp-dir",
        "--partial-dir",
        "--compare-dest",
        "--copy-dest",
        "--link-dest",
        "--backup-dir",
        "--suffix",
        "--chmod",
        "--chown",
        "--log-file",
        "--log-file-format",
        "--out-format",
        "--timeout",
        "--contimeout",
        "--port",
        "--bwlimit",
        "--password-file",
        "-M",
        "--remote-option",
        "--max-size",
        "--min-size",
        "--max-delete",
        "-B",
        "--block-size",
        "--info",
        "--debug",
        "--iconv",
        "--modify-window",
        "--usermap",
        "--groupmap",
    },
    "scp": {"-c", "-D", "-F", "-i", "-J", "-l", "-o", "-P", "-S", "-X"},
    "ditto": {"--arch", "--bom"},
    "curl": {
        "-A",
        "-b",
        "-c",
        "-C",
        "-d",
        "-D",
        "-e",
        "-E",
        "-F",
        "-H",
        "-K",
        "-m",
        "-o",
        "-P",
        "-Q",
        "-r",
        "-T",
        "-u",
        "-U",
        "-w",
        "-x",
        "-X",
        "-y",
        "-Y",
        "-z",
        "--output",
        "--output-dir",
        "--cookie-jar",
        "--dump-header",
        "--trace",
        "--trace-ascii",
        "--stderr",
        "--libcurl",
        "--etag-save",
        "--header",
        "--data",
        "--user-agent",
        "--url",
        "--config",
        "--request",
    },
    "wget": {
        "-O",
        "-o",
        "-a",
        "-P",
        "-t",
        "-T",
        "-w",
        "-Q",
        "-e",
        "-i",
        "-B",
        "-U",
        "-l",
        "-D",
        "-I",
        "-X",
        "-A",
        "-R",
        "--output-document",
        "--output-file",
        "--append-output",
        "--directory-prefix",
        "--save-cookies",
    },
    "tar": {
        "-f",
        "--file",
        "-C",
        "--directory",
        "-T",
        "--files-from",
        "-X",
        "--exclude-from",
        "-b",
        "--blocking-factor",
        "-s",
        "-H",
        "--format",
    },
    "unzip": {"-d", "-P"},
    "patch": {
        "-p",
        "-i",
        "--input",
        "-o",
        "--output",
        "-d",
        "--directory",
        "-r",
        "--reject-file",
        "-B",
        "--prefix",
        "-z",
        "--suffix",
        "-V",
        "--version-control",
        "-D",
        "--ifdef",
        "-F",
        "--fuzz",
        "-g",
        "--get",
        "-Y",
        "--basename-prefix",
    },
    "sed": {"-e", "--expression", "-f", "--file", "-l", "--line-length"},
}
# The options whose value is a file or directory the program writes.
OUTPUT_OPTIONS = {
    "curl": {
        "-o",
        "--output",
        "--output-dir",
        "-c",
        "--cookie-jar",
        "-D",
        "--dump-header",
        "--trace",
        "--trace-ascii",
        "--stderr",
        "--libcurl",
        "--etag-save",
    },
    "wget": {
        "-O",
        "--output-document",
        "-o",
        "--output-file",
        "-a",
        "--append-output",
        "-P",
        "--directory-prefix",
        "--save-cookies",
    },
    "unzip": {"-d"},
    "patch": {"-o", "--output", "-r", "--reject-file", "-d", "--directory", "-B", "--prefix"},
}
COPY_PROGRAMS = COPIERS | {"mv"}
TAR_MODE_RE = re.compile(r"^[A-Za-z]*[cxtruA][A-Za-z]*$")
WRITERS = (
    REMOVERS
    | COPIERS
    | IN_PLACE_EDITORS
    | TOUCHERS
    | AWKS
    | {"dd", "sqlite3", "tar", "bsdtar", "unzip"}
    | set(OUTPUT_OPTIONS)
)
# sqlite3 options that take one value (two for -lookaside / -pagecache); -cmd's value is SQL,
# -init names a file of SQL, -A runs an archive command that can write files.
SQLITE_VALUE_OPTIONS = {
    "cmd": 1,
    "init": 1,
    "separator": 1,
    "newline": 1,
    "nullvalue": 1,
    "vfs": 1,
    "mmap": 1,
    "maxsize": 1,
    "escape": 1,
    "screenwidth": 1,
    "nonce": 1,
    "key": 1,
    "hexkey": 1,
    "textkey": 1,
    "alg": 1,
    "heap": 1,
    "lookaside": 2,
    "pagecache": 2,
}
SQL_LITERAL_RE = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|--[^\n]*|/\*.*?\*/", re.DOTALL)
SQL_WRITE_RE = re.compile(
    r"\b(?:insert|update|delete|drop|create|alter|attach|detach|vacuum|reindex|upsert"
    r"|truncate)\b|(?:^|;)\s*replace\b|\bpragma\b[^;]*="
    r"|(?:^|[\s;])\.(?:import|restore|read|load|shell|system|clone|save|backup|recover|open"
    r"|output|once|excel|cd|archive|ar)\b",
    re.IGNORECASE,
)
# Files SQL names: `attach 'x.db' as y`, `.open --readonly x.db`, `.backup x.db`, `.import f t`.
SQL_FILE_RE = re.compile(
    r"\battach\s+(?:database\s+)?('(?:[^']|'')*'|\"[^\"]*\"|[^\s;]+)"
    r"|(?:^|[\s;])\.(?:open|backup|save|clone|restore|import|output|once|read)"
    r"((?:\s+--?[\w-]+)*\s+(?:'[^']*'|\"[^\"]*\"|[^\s;]+))",
    re.IGNORECASE,
)
# Calls that run SQL: sqlite3 .execute / .executemany / .executescript, node .exec / .prepare.
SQL_EXEC_RE = re.compile(r"\.(?:execute(?:many|script)?|exec|prepare)\s*\(")
SCRIPT_WRITE_RE = re.compile(
    r"write_text|write_bytes|writeFile|\.write\(|\bwritelines\s*\(|\bfile_put_contents\s*\("
    r"|\bunlink\b|\brmtree\s*\(|\bos\.(?:remove|removedirs|rename|renames|replace|symlink|link"
    r"|truncate)\s*\(|\bshutil\.(?:copy\w*|move)\s*\("
    r"|\.(?:touch|rename|symlink_to|hardlink_to|rmdir|link_to)\s*\("
    # Path(p).replace(target) takes one argument; str.replace takes two
    r"|\.replace\s*\(\s*[^,()]*(?:\([^()]*\)[^,()]*)?\)"
    # node: fs.writeFileSync, fs.promises.rm, …
    r"|\b(?:appendFile|copyFile|rename|unlink|rm|rmdir|cp|symlink|link|truncate)(?:Sync)?\s*\("
    r"|\bcreateWriteStream\s*\("
)
# Code that runs a command; the command's own words are checked as a shell command too.
COMMAND_CALL_RE = re.compile(
    r"\b(?:os\.(?:system|popen|exec\w*|spawn\w*)|subprocess\.\w+|check_(?:call|output)|Popen"
    r"|exec(?:File)?Sync|spawnSync|child_process\.\w+)\s*\("
    # perl / ruby / php system("…"); a method such as platform.system() is not one
    r"|(?<![\w.$>])(?:system|exec|qx|shell_exec|passthru)\s*\("
)
# A string literal in code, with its prefix (f"…", r'…', b"…").
CODE_LITERAL_RE = re.compile(r"(?<!\w)([rRbBuUfF]{0,2})('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")")
KEYWORD_ARG_RE = re.compile(r"^\s*\w+\s*=(?!=)")
INTERPOLATION_RE = re.compile(r"\$\{?\w|#\{")  # "rm $db", "rm ${db}", "rm #{db}"
OPEN_CALL_RE = re.compile(r"\b(?:open|openSync|fopen)\s*\(")
OPEN_MODE_RE = re.compile(r"""^\s*(?:\w+\s*[=:]\s*)?[bru]?['"][rbtU]*[wax+][rwaxbtU+]*['"]\s*$""")
OS_OPEN_FLAG_RE = re.compile(r"\bO_(?:WRONLY|RDWR|CREAT|TRUNC|APPEND)\b")
OPEN_MODULE_RE = re.compile(r"\b(?:os|io|codecs|fs|builtins|gzip|bz2|lzma|File|IO)\.$")
# perl/ruby: open F, ">path" / open(my $fh, '>>', $path) / open(F, "+<path")
PERL_OPEN_WRITE_RE = re.compile(
    r"""\bopen\b\s*\(?\s*(?:my\s+)?[\w$:]*\s*,\s*['"]\s*(?:\+?>|\+<|\|)"""
)
STRING_LITERAL_RE = re.compile(r"'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\"")
INTERPRETER = r"(?:i?python[\d.]*|pypy[\d.]*|node(?:js)?|deno|bun|ruby|perl|php|lua|osascript)"
INTERPRETER_NAME_RE = re.compile(INTERPRETER, re.IGNORECASE)
INTERPRETER_RE = re.compile(r"(?<![\w.-])" + INTERPRETER + r"(?![\w.-])", re.IGNORECASE)
SHELL_WORD_RE = re.compile(r"(?<![\w.-])(?:bash|sh|zsh|dash|ksh|fish|eval|source)(?![\w.-])")
# A path-like word in script code, e.g. vault/.landed/apply/x.json in open('…', 'w').
PATH_CANDIDATE_RE = re.compile(r"[^\s'\"`;&|()<>,\[\]{}=\\]+")
HEREDOC_OPERATOR_RE = re.compile(r"(?<!<)<<(?!<)")
SED_WRITE_BEFORE_RE = re.compile(r"[wW][ \t]*$")  # sed's `w file` command and `s///w file` flag
AWK_OUTPUT_RE = re.compile(r">>?\s*\"([^\"]*)\"")  # print > "file"
AWK_COMMAND_RE = re.compile(
    r"(?:\|\s*|\bsystem\s*\(\s*)\"([^\"]*)\""
)  # print | "cmd", system("cmd")


# Backslash escapes that printf, `echo -e`, zsh's echo / print and $'…' turn into characters.
ESCAPE_RE = re.compile(
    r"\\(?:x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|[0-7]{1,4}|.)", re.DOTALL
)
SIMPLE_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "e": "\x1b",
    "E": "\x1b",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "?": "?",
}
ANSI_C_QUOTED_RE = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.DOTALL)
PRINTF_SPEC_RE = re.compile(r"%%|%[-+ #0']*(?:\d+|\*)?(?:\.(?:\d+|\*)?)?[hlLqjzt]*[A-Za-z]")
ECHO_FLAG_RE = re.compile(r"^-[A-Za-z]+$")  # echo -e, zsh print -r / -l


def _unescape(match: "re.Match[str]") -> str:
    code = match.group()[1:]
    try:
        if code[0] in "xuU" and len(code) > 1:
            return chr(int(code[1:], 16))
        if code[0] in "01234567":
            return chr(int(code, 8))
    except (ValueError, OverflowError):
        return match.group()
    return SIMPLE_ESCAPES.get(code, match.group())


def _decode_escapes(text: str) -> str:
    """``text`` with printf / ``echo -e`` / ``$'…'`` escapes decoded (\\n, \\t, octal, hex)."""
    return ESCAPE_RE.sub(_unescape, text)


def _printf_text(args: "list[str]") -> str:
    """Roughly what ``printf FORMAT ARGS…`` prints: the format, filled and reused, decoded."""
    if args and args[0] == "--":
        args = args[1:]
    fmt, values = (args[0], list(args[1:])) if args else ("", [])
    out: "list[str]" = []
    while len(out) < 64:
        pieces, last, used = [], 0, 0
        for match in PRINTF_SPEC_RE.finditer(fmt):
            pieces.append(fmt[last : match.start()])
            last = match.end()
            if match.group() == "%%":
                pieces.append("%")
            else:
                pieces.append(values[used] if used < len(values) else "")
                used += 1
        out.append("".join([*pieces, fmt[last:]]))
        values = values[used:]
        if not values or not used:
            break
    return _decode_escapes("".join(out))


def _ansi_c_quoted(match: "re.Match[str]") -> str:
    """``$'…'`` as a plain single-quoted word holding the decoded text."""
    return "'" + _decode_escapes(match.group(1)).replace("'", "'\\''") + "'"


# shlex reads about 150 KB a second, and a command is read several times, so longer commands are
# not split into words: the write check only reads their text (_oversized_message).
MAX_COMMAND = 256 * 1024
IFS_RE = re.compile(r"\$\{IFS\}|\$IFS(?!\w)")


@functools.lru_cache(maxsize=32)
def _lex(text: str) -> "tuple[str, ...] | None":
    """shlex's POSIX words and operator runs of ``text``, cached (several checks read the same
    command); None when the quotes do not balance or ``text`` is over MAX_COMMAND."""
    if len(text) > MAX_COMMAND:
        return None
    try:
        lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""  # bash keeps `x#1` as one word; shlex would drop the rest
        return tuple(lexer)
    except ValueError:
        return None


def _shell_text(command: str) -> str:
    """``command`` as _shell_tokens hands it to shlex: ``$'…'`` decoded, ``$IFS`` a blank,
    backslash-newlines joined and newlines turned into ``;``."""
    text = ANSI_C_QUOTED_RE.sub(_ansi_c_quoted, command) if "$'" in command else command
    text = IFS_RE.sub(" ", text) if "IFS" in text else text
    return re.sub(r"\\\r?\n", "", text).replace("\r", "\n").replace("\n", " ; ")


@functools.lru_cache(maxsize=32)
def _shell_tokens(command: str) -> "tuple[str, ...]":
    """The words and operators of ``command``, quotes removed, roughly as bash and zsh split them.

    A newline ends a command like ``;``, a backslash-newline joins two lines, ``$'…'`` is
    decoded and ``$IFS`` / ``${IFS}`` splits words like a blank (``rm${IFS}-rf${IFS}vault``).
    Unbalanced quotes (or a command over MAX_COMMAND) fall back to a split on blanks and
    operators.
    """
    text = _shell_text(command)
    raw = _lex(text)
    if raw is None:
        words = re.findall(r"[^\s;&|()<>]+|[;&|()<>]+", text)
        raw = tuple(QUOTE_CHARS_RE.sub("", word) for word in words)
    tokens: "list[str]" = []
    for raw_token in raw:
        word = raw_token
        if tokens and _is_write_redirect(tokens[-1]) and word.startswith("!"):
            tokens[-1] += "!"  # zsh: `>!` / `>>!` clobber, also `>!file`
            word = word[1:]
            if not word:
                continue
        if all(ch in "();<>|&" for ch in word):
            tokens.extend("(" if op in {">(", "<("} else op for op in OPERATOR_RE.findall(word))
        else:
            tokens.append(word)
    return tuple(tokens)


def _is_control(token: str) -> bool:
    return bool(token) and all(ch in "();|&" for ch in token)


def _is_write_redirect(token: str) -> bool:
    """``>``, ``>>``, ``&>``, zsh's ``>!`` / ``>|`` / ``>>|``, ``<>`` (``>&`` is checked apart)."""
    return (
        ">" in token
        and token not in {">&", ">(", "<&"}
        and all(ch in "<>&|!" for ch in token)
        and not token.startswith("<<")
    )


def _program(tokens: "list[str]") -> "tuple[str, list[str]]":
    """The program a simple command runs (lower-case basename) and its arguments.

    ``VAR=value`` prefixes, shell keywords (``if``, ``do``, ``{``) and wrappers such as ``sudo``,
    ``env`` or ``timeout 5`` (with their flags) are skipped; GNU coreutils' ``g`` names (``gcp``,
    ``grm``) count as the tool itself.
    """
    i, wrapped = 0, False
    while i < len(tokens):
        token = tokens[i]
        if os.path.basename(token) in PREFIXES:
            wrapped = True
        elif not (
            token in SHELL_KEYWORDS
            or ASSIGNMENT_RE.match(token)
            or (wrapped and PREFIX_ARG_RE.match(token))
        ):
            break
        i += 1
    if i >= len(tokens):
        return "", []
    name = os.path.basename(tokens[i].lstrip("`")).lower()
    if name not in WRITERS and name.startswith("g") and name[1:] in WRITERS:
        name = name[1:]
    return ("tar" if name == "bsdtar" else name), tokens[i + 1 :]


def _split_redirects(
    simple: "list[str]",
) -> "tuple[list[str], list[str], list[tuple[str, str]]]":
    """One simple command's arguments, the files its redirects write, and its here-docs.

    The here-docs are ``("<<", delimiter)`` and ``("<<<", text)`` pairs.
    """
    args: "list[str]" = []
    targets: "list[str]" = []
    inputs: "list[tuple[str, str]]" = []
    i = 0
    while i < len(simple):
        word = simple[i]
        operand = simple[i + 1] if i + 1 < len(simple) else ""
        if _is_write_redirect(word) or (word == ">&" and not FD_RE.match(operand)):
            targets.append(operand)  # `>&file` sends stdout and stderr to the file
        elif word in {"<<", "<<<"}:
            inputs.append((word, operand))
        elif word not in {"<", "<&", ">&"}:
            # the fd number in front of a redirect (`2>/dev/null`) is not an argument
            if not (word.isdigit() and operand[:1] in {"<", ">"}):
                args.append(word)
            i += 1
            continue
        i += 2
    return args, targets, inputs


def _parse_args(
    args: "list[str]", value_options: "set[str]"
) -> "tuple[list[str], dict[str, list[str]], set[str]]":
    """Positional arguments, option values and flags of a GNU / BSD style command line.

    ``--name=value``; ``--name value`` and ``-x value`` for ``value_options``; grouped short
    options where a letter that takes a value ends the group (``-sSo out``, ``-oout``); every
    word after ``--`` is positional.
    """
    positional: "list[str]" = []
    values: "dict[str, list[str]]" = {}
    flags: "set[str]" = set()
    i = 0
    while i < len(args):
        arg = args[i]
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if arg == "--":
            positional.extend(args[i + 1 :])
            break
        if arg.startswith("--"):
            name, equals, value = arg.partition("=")
            taken = not equals and name in value_options
            values.setdefault(name, []).extend([value] if equals else [nxt] if taken else [])
            flags.add(name)
            i += 2 if taken else 1
            continue
        if not arg.startswith("-") or arg == "-":
            positional.append(arg)
            i += 1
            continue
        i += 1
        for k in range(1, len(arg)):
            name = "-" + arg[k]
            flags.add(name)
            if name in value_options:
                attached = arg[k + 1 :]
                values.setdefault(name, []).append(attached or nxt)
                i += 0 if attached else 1
                break
    return positional, values, flags


def _values(values: "dict[str, list[str]]", names: "set[str]") -> "list[str]":
    return [value for name in sorted(names) for value in values.get(name, [])]


# The folders that hold the protected state: a folder copied or unpacked onto one overwrites it.
STATE_PARENT_RE = re.compile(r"(?:^|/)vault/(?:\.landed|99_Attachments)$", re.IGNORECASE)
STATE_INSIDE = (".landed", "vault/.landed", "99_Attachments/Receipts")
STATE_FOLDER_MESSAGE = (
    "the target folder {folder} is, or already holds, Landed state that only the landed CLI "
    "writes (.landed/: application sessions, the intel cache, the database; "
    "99_Attachments/Receipts/). A folder copied, moved or unpacked onto it could overwrite that "
    "state, so this is refused, also when {folder} is an earlier backup or another checkout. "
    "Copy into a new, empty folder instead (for a repeat backup, a fresh dated folder)."
)


def _holds_state(folder: str, cwd: str) -> bool:
    """``folder`` is ``vault/.landed`` or ``vault/99_Attachments`` (as written or resolved), or
    holds ``.landed/``, ``vault/.landed/`` or ``99_Attachments/Receipts/`` (a vault, a project
    folder, a backup of either): a folder copied or unpacked onto it may overwrite the state."""
    resolved = _resolved(folder, cwd)
    forms = (os.path.normpath(folder.replace("\\", "/")), resolved)
    if any(STATE_PARENT_RE.search(form) for form in forms):
        return True
    return bool(resolved) and any(os.path.isdir(os.path.join(resolved, x)) for x in STATE_INSIDE)


def _copy_paths(prog: str, args: "list[str]", cwd: str) -> "tuple[list[str], list[str]]":
    """Where cp / mv / ln / rsync / install / ditto / scp write, and where a folder lands.

    The target, and when the target is or may be a directory (``-t DIR``, a trailing ``/``, an
    existing directory, two or more sources, any rsync) each source's name inside it, so
    ``cp /tmp/landed.db vault/.landed/`` counts as writing ``vault/.landed/landed.db``. A
    copied folder's landing place (``vault/`` for ``rsync -a /tmp/x/ vault/``) is returned apart,
    for _holds_state. mv also takes its sources away, and a link into the state is half a write,
    so for both the sources count too.
    """
    positional, values, flags = _parse_args(args, VALUE_OPTIONS.get(prog, set()))
    if prog == "install" and flags & {"-d", "--directory"}:
        return positional, []  # every operand is a directory to create
    given = _values(values, {"-t", "--target-directory"})
    if given:
        targets, sources = given, positional
    elif len(positional) >= 2:
        targets, sources = positional[-1:], positional[:-1]
    else:
        return positional, []
    paths, landings = list(targets), []
    for target in targets:
        maybe_dir = (
            bool(given)
            or target.endswith("/")
            or len(sources) > 1
            or prog == "rsync"
            or os.path.isdir(os.path.join(cwd, os.path.expanduser(target)))
        )
        landing = [] if maybe_dir else [target]  # `cp -R src vault/.landed`: src becomes it
        for src in sources if maybe_dir else []:
            name = os.path.basename(src.rstrip("/").split(":")[-1])
            # `src/`, `src/.` and ditto copy the folder's contents into the target itself
            contents = prog == "ditto" or src.endswith(("/", "/.")) or src == "."
            landing += [target] if contents or not name else [os.path.join(target, name)]
        paths += [path for path in landing if path != target]
        landings += landing
    return paths + (sources if prog in {"mv", "ln"} else []), landings


def _tar_paths(args: "list[str]") -> "tuple[list[str], list[str]]":
    """What tar writes (the archive when creating, the -C directory and members when extracting)
    and where an extracted archive lands (its -C directories)."""
    if args and not args[0].startswith("-") and TAR_MODE_RE.match(args[0]):
        args = ["-" + args[0], *args[1:]]  # the old bundled form: `tar xzf a.tgz`
    positional, values, flags = _parse_args(args, VALUE_OPTIONS["tar"])
    extract = bool(flags & {"-x", "--extract", "--get"})
    create = bool(flags & {"-c", "-r", "-u", "-A", "--create", "--append", "--update"})
    directories = _values(values, {"-C", "--directory"})
    paths = _values(values, {"-f", "--file"}) if create else []
    if not extract:
        return paths, []
    paths += directories + positional
    paths += [os.path.join(d, member) for d in directories for member in positional]
    return paths, directories


def _patch_paths(args: "list[str]", stdin: "list[str]") -> "list[str]":
    """The file patch changes (first operand), its -o / -r / -d paths, and diff headers it reads."""
    positional, values, _ = _parse_args(args, VALUE_OPTIONS["patch"])
    paths = positional[:1] + _values(values, OUTPUT_OPTIONS["patch"])
    for text in stdin:  # a diff given as a here-doc: its --- / +++ file names
        for line in text.splitlines():
            if line.startswith(("--- ", "+++ ")):
                name = line[4:].split("\t")[0].strip()
                paths += [name, name.split("/", 1)[-1]]
    return paths


def _sed_paths(args: "list[str]") -> "list[str]":
    """Files a sed script writes: ``w file`` / ``W file`` and the ``s///w file`` flag."""
    paths: "list[str]" = []
    for arg in args:
        for match in PATH_CANDIDATE_RE.finditer(arg):
            if SED_WRITE_BEFORE_RE.search(arg[: match.start()]):
                paths.append(match.group())
    return paths


def _written_paths(
    prog: str, args: "list[str]", cwd: str, stdin: "list[str]"
) -> "tuple[list[str], list[str]]":
    """The paths a writer program creates, changes, moves or deletes (other programs: none), and
    the folders a copied folder or an unpacked archive lands on."""
    paths: "list[str]" = []
    landings: "list[str]" = []
    if prog in COPY_PROGRAMS:
        paths, landings = _copy_paths(prog, args, cwd)
    elif prog in REMOVERS or prog in TOUCHERS:  # every argument
        paths = [arg.partition("=")[2] if arg.startswith("-") else arg for arg in args]
    elif prog in IN_PLACE_EDITORS:
        in_place = any(IN_PLACE_FLAG_RE.match(arg) for arg in args)
        paths = list(args) if in_place else []
        paths += _sed_paths(args) if prog in {"sed", "gsed"} else []
    elif prog == "dd":
        paths = [arg[3:] for arg in args if arg.startswith("of=")]
    elif prog == "tar":
        paths, landings = _tar_paths(args)
    elif prog == "patch":
        paths = _patch_paths(args, stdin)
    elif prog in OUTPUT_OPTIONS:
        _, values, _ = _parse_args(args, VALUE_OPTIONS[prog])
        paths = _values(values, OUTPUT_OPTIONS[prog])
        landings = _values(values, {"-d"}) if prog == "unzip" else []
    elif prog in AWKS:
        paths = [m.group(1) for arg in args for m in AWK_OUTPUT_RE.finditer(arg)]
    return paths, landings


def _json_tool_output(args: "list[str]") -> "list[str]":
    """``python3 -m json.tool infile outfile`` writes outfile."""
    for i in range(len(args) - 1):
        if args[i] == "-m" and args[i + 1] == "json.tool":
            positional, _, _ = _parse_args(args[i + 2 :], {"--indent"})
            return positional[1:2]
    return []


def _shell_script(prog: str, args: "list[str]") -> "str | None":
    """The command string ``bash -c '…'`` / ``eval …`` runs; "" for a script file; None (stdin)."""
    if prog == "eval":
        return " ".join(args)
    for i, arg in enumerate(args):
        if SHELL_C_FLAG_RE.match(arg):
            return args[i + 1] if i + 1 < len(args) else ""
    operands = [arg for arg in args if not arg.startswith(("-", "+"))]
    return None if not operands or operands == ["-"] or "-s" in args else ""


def _nested_commands(
    prog: str, args: "list[str]", stdin: "list[str]", before: "list[list[str]]"
) -> "list[str]":
    """Shell commands this one runs: ``bash -c``, ``su -c``, ``eval``, a shell reading its stdin (a
    here-string, or text an earlier pipeline stage prints) and awk's ``system()`` / ``| "cmd"``.
    """
    if prog in AWKS:
        return [m.group(1) for arg in args for m in AWK_COMMAND_RE.finditer(arg)]
    if prog not in SHELLS and prog not in {"eval", "su", "script"}:  # util-linux `script -c`
        return []
    script = _shell_script(prog, args)
    if script is not None:
        return [script] if script else []
    return stdin + [text for simple in before for text in _printed(simple)]


def _printed(simple: "list[str]") -> "list[str]":
    """What an earlier pipeline stage may print into a shell (``echo 'rm x' | sh``): its words,
    the same with echo / printf escapes decoded (``printf 'rm x\\n'``), and the string literals
    in them (``python3 -c "print('rm x')"``)."""
    prog, args = _program(simple)
    texts = [" ".join(args)]
    if prog == "printf":
        texts.append(_printf_text(args))
    elif prog in {"echo", "print"}:
        words = list(args)
        while words and ECHO_FLAG_RE.match(words[0]):
            words = words[1:]
        if words and words[0] in {"--", "-"}:  # zsh: `print -r -- …`, `echo - …` end the flags
            words = words[1:]
        texts.append(_decode_escapes(" ".join(words)))
    literals = [m for arg in args for m in STRING_LITERAL_RE.findall(arg)]
    return texts + [single or double for single, double in literals]


# Contexts of _ShellScan: where `<<` is a here-doc and what ends the context.
SHELL_OPENERS = (
    ('"', '"'),
    ("`", "`"),
    ("$((", "(("),
    ("((", "(("),
    ("${", "${"),
    ("$[", "$["),
    ("$(", "$("),
    ("<(", "<("),
    ("(", "("),
)
EXPANSIONS = (("$((", "(("), ("${", "${"), ("$[", "$["), ("$(", "$("), ("`", "`"))
PARAMETER_OPENERS = (*EXPANSIONS, ('"', '"'))
ARITHMETIC_OPENERS = (*EXPANSIONS, ('"', '"'), ("(", "a("), ("[", "a["))
ARITHMETIC = {"((", "$[", "a(", "a["}
SUBSTITUTIONS = {"$(", "`", "<("}
CLOSERS = {"$(": ")", "`": "`", "<(": ")"}
ANSI_C_BODY_RE = re.compile(r"(?:[^'\\]|\\.)*'", re.DOTALL)


class _ShellScan:
    """One pass over a command for what the tokenizer cannot see: here-docs, and the commands
    that ``$(…)``, backticks and ``<(…)`` run (also inside double quotes, ``${…}`` and the body
    of an unquoted here-doc, where the shell expands them).

    Quoted text, ``$'…'``, comments, ``${…}`` and arithmetic (``((…))``, ``$((…))``, ``$[…]``)
    are skipped, so a ``<<`` there is not taken for a here-doc. A body starts on the line after
    its command and ends at the line that is exactly its delimiter (``<<-``: after leading tabs),
    as in bash and zsh. A body is only cut from the command (``closed``) when the scan is sure of
    it: not when it never ends, not inside ``$(…)`` or backticks (bash 3.2 and zsh end those in
    different places), and not at all when the scan ends inside a quote or bracket (``confused``).
    """

    def __init__(self, command: str) -> None:
        self.text = command
        self.n = len(command)
        self.stack: "list[tuple[str, int]]" = []  # (context, where its text starts)
        # operator, delimiter, <<-, enclosing substitution ("$(", "`" or ""), quoted delimiter
        self.pending: "list[tuple[int, str, bool, str, bool]]" = []
        self.heredocs: "list[tuple[int, int, int, int, str, bool]]" = []
        # outermost $(…) / `…` / <(…): opener, text start, closer, whether it sits in plain
        # shell code (not in quotes, ${…}, arithmetic or a here-doc body), and whether it sits
        # inside double quotes
        self.substitutions: "list[tuple[int, int, int, bool, bool]]" = []
        self.confused = False

    def run(self) -> "_ShellScan":
        i = 0
        while i < self.n:
            i = self.step(i)
        self.confused = self.confused or bool(self.stack)
        if self.confused:
            self.heredocs = [(*doc[:5], False) for doc in self.heredocs]
        return self

    def step(self, i: int) -> int:
        ch = self.text[i]
        top = self.stack[-1][0] if self.stack else ""
        if ch == "\\":
            return i + 2
        if top in {'"', "h"}:  # double quotes, an unquoted here-doc body: expansions only
            return self.expanding(i, top)
        if top in ARITHMETIC:
            return self.arithmetic(i)
        if top == "${":
            return self.parameter(i)
        if ch == "\n" and self.pending:
            return self.bodies(i + 1)
        return self.shell(i)

    def push(self, i: int, openers: "tuple[tuple[str, str], ...]") -> int:
        for opener, context in openers:
            if self.text.startswith(opener, i):
                self.stack.append((context, i + len(opener)))
                return i + len(opener)
        return 0

    def pop(self, i: int) -> None:
        context, start = self.stack.pop()
        if context in SUBSTITUTIONS and not any(c in SUBSTITUTIONS for c, _ in self.stack):
            plain = all(c == "(" for c, _ in self.stack)
            quoted = any(c == '"' for c, _ in self.stack)
            self.substitutions.append((start - len(context), start, i, plain, quoted))

    def skip_quote(self, i: int) -> int:
        """Past ``'…'`` or ``$'…'``; an unclosed quote ends the scan, confused."""
        if self.text[i] == "$":
            match = ANSI_C_BODY_RE.match(self.text, i + 2)
            end = match.end() if match else -1
        else:
            close = self.text.find("'", i + 1)
            end = close + 1 if close >= 0 else -1
        if end < 0:
            self.confused = True
            return self.n
        return end

    def shell(self, i: int) -> int:
        text, ch = self.text, self.text[i]
        top = self.stack[-1][0] if self.stack else ""
        if ch == "'" or text.startswith("$'", i):
            return self.skip_quote(i)
        if ch == "#" and (i == 0 or text[i - 1] in " \t\n;&|()"):
            end = text.find("\n", i)
            return self.n if end < 0 else end
        if text.startswith("<<", i) and not text.startswith("<<<", i):
            return self.operator(i)
        if (ch == ")" and top in {"$(", "<(", "("}) or (ch == "`" and top == "`"):
            self.pop(i)
            return i + 1
        return self.push(i, SHELL_OPENERS) or i + (3 if text.startswith("<<<", i) else 1)

    def expanding(self, i: int, top: str) -> int:
        if top == '"' and self.text[i] == '"':
            self.stack.pop()
            return i + 1
        return self.push(i, EXPANSIONS) or i + 1

    def parameter(self, i: int) -> int:
        ch = self.text[i]
        if ch == "}":
            self.stack.pop()
            return i + 1
        if ch == "'" or self.text.startswith("$'", i):  # bash quotes here, zsh not: fewer cuts
            return self.skip_quote(i)
        return self.push(i, PARAMETER_OPENERS) or i + 1

    def arithmetic(self, i: int) -> int:
        text, ch, top = self.text, self.text[i], self.stack[-1][0]
        if (ch == ")" and top == "a(") or (ch == "]" and top in {"a[", "$["}):
            self.stack.pop()
            return i + 1
        if top == "((" and text.startswith("))", i):
            self.stack.pop()
            return i + 2
        if ch == "'":
            return self.skip_quote(i)
        return self.push(i, ARITHMETIC_OPENERS) or i + 1

    def operator(self, i: int) -> int:
        """A ``<<`` / ``<<-`` here-doc operator: note its delimiter for the next line."""
        strip_tabs = self.text.startswith("-", i + 2)
        j = i + 2 + strip_tabs
        while j < self.n and self.text[j] in " \t":
            j += 1
        delimiter, quoted, end = _read_word(self.text, j)
        if delimiter:
            enclosing = next((c for c, _ in reversed(self.stack) if c in SUBSTITUTIONS), "")
            self.pending.append((i, delimiter, strip_tabs, enclosing, quoted))
        return max(end, i + 2)

    def bodies(self, pos: int) -> int:
        """Read the bodies of the pending here-docs, from ``pos``; return where code goes on."""
        text, n = self.text, self.n
        pending, self.pending = self.pending, []
        for operator, delimiter, strip_tabs, enclosing, quoted in pending:
            start, end, after, closed = pos, n, n, False
            closer = delimiter + CLOSERS[enclosing] if enclosing else ""
            while pos < n:
                newline = text.find("\n", pos)
                stop = n if newline < 0 else newline
                line = text[pos:stop]
                lead = len(line) - len(line.lstrip("\t")) if strip_tabs else 0
                if line[lead:] == delimiter:
                    end, after, closed = pos, min(stop + 1, n), True
                    break
                if closer and line[lead:].startswith(closer):  # `EOF)` in $(…), ``EOF` ``
                    end, after, closed = pos, pos + lead + len(delimiter), True
                    break
                pos = stop + 1
            if not quoted:
                self.expand_body(start, end)
            self.heredocs.append((operator, start, end, after, delimiter, closed and not enclosing))
            pos = after
        return pos

    def expand_body(self, start: int, end: int) -> None:
        """An unquoted here-doc body: the shell runs the ``$(…)`` and backticks in it."""
        stack, pending = self.stack, self.pending
        self.stack, self.pending = [("h", start)], []
        i = start
        while i < end:
            i = self.step(i)
        self.confused = self.confused or len(self.stack) > 1
        self.stack, self.pending = stack, pending


@functools.lru_cache(maxsize=64)
def _scan(command: str) -> _ShellScan:
    return _ShellScan(command).run()


def _heredocs(command: str) -> "list[tuple[int, int, int, int, str, bool]]":
    """The here-docs of ``command``: (operator, body start, body end, after closer, delimiter,
    closed). See _ShellScan."""
    return _scan(command).heredocs


def _read_word(command: str, j: int) -> "tuple[str, bool, int]":
    """The here-doc delimiter at ``j`` without its quotes and backslashes, whether it was quoted
    (then the body is not expanded), and where it ends."""
    out: "list[str]" = []
    quoted = False
    n = len(command)
    while j < n and command[j] not in " \t\r\n;&|()<>":
        ch = command[j]
        if ch == "\\":
            out.append(command[j + 1 : j + 2])
            quoted, j = True, j + 2
        elif ch in "'\"":
            end = command.find(ch, j + 1)
            end = n if end < 0 else end
            out.append(command[j + 1 : end])
            quoted, j = True, end + 1
        else:
            out.append(ch)
            j += 1
    return "".join(out), quoted, j


def _logical_line(command: str, index: int) -> str:
    """The command line holding ``index``, with backslash-newline continuations joined."""
    start = command.rfind("\n", 0, index) + 1
    while start >= 2 and command[start - 2] == "\\":
        start = command.rfind("\n", 0, start - 1) + 1
    end = command.find("\n", index)
    while end > 0 and command[end - 1] == "\\":
        end = command.find("\n", end + 1)
    return re.sub(r"\\\r?\n", " ", command[start : len(command) if end < 0 else end])


def _heredoc_text(command: str, delimiter: str) -> str:
    """The body of the first here-doc that ``delimiter`` ends ("" when there is none)."""
    for _, start, end, _, word, _ in _heredocs(command):
        if word == delimiter:
            return command[start:end]
    return ""


def _without_heredoc_bodies(command: str) -> str:
    """``command`` without the text of its here-docs, except those fed to a shell (they run).

    ``cat <<'EOF' > notes.md`` only copies its text, so words in it are not commands; code fed
    to an interpreter is checked on its own (``_heredoc_script_message``). A body the scan is
    not sure of (it never ends, it sits in ``$(…)``, the scan got confused) stays and is read as
    commands too: better a false alarm than a dropped line.
    """
    kept: "list[str]" = []
    pos = 0
    for start, after in _heredoc_cuts(command):
        kept.append(command[pos:start])
        pos = after
    kept.append(command[pos:])
    return "".join(kept)


def _heredoc_cuts(command: str) -> "list[tuple[int, int]]":
    """Where the here-doc bodies that _without_heredoc_bodies drops start and end."""
    return [
        (start, after)
        for operator, start, _, after, _, closed in _heredocs(command)
        if closed and not SHELL_WORD_RE.search(_logical_line(command, operator))
    ]


MARK_RE = re.compile("\x00(\\d+)\x00")


@functools.lru_cache(maxsize=32)
def _shell_words(command: str) -> "tuple[tuple[str, ...], bool]":
    """The tokens of ``command`` without its here-doc bodies (_without_heredoc_bodies), and
    whether shlex could read them (balanced quotes, under MAX_COMMAND).

    A ``$(…)`` or backtick substitution inside double quotes is kept whole, as the text the
    scan found: shlex would end the quotes at a ``"`` inside it, so that
    ``eval "$(echo 'sh -c "rm -rf vault"')"`` would hand eval ``$(echo 'sh -c`` and pieces.
    """
    regions = [(start, after, False) for start, after in _heredoc_cuts(command)]
    if "\x00" not in command:
        regions += [(s, e, True) for _, s, e, _, quoted in _scan(command).substitutions if quoted]
    kept: "list[str]" = []
    pieces: "list[str]" = []
    pos = 0
    for start, end, keep in sorted(regions):
        if start < pos:
            continue
        pieces.append(command[pos:start])
        if keep:
            pieces.append("\x00" + str(len(kept)) + "\x00")
            kept.append(command[start:end])
        pos = end
    pieces.append(command[pos:])
    text = "".join(pieces)
    trusted = _lex(_shell_text(text)) is not None
    tokens = _shell_tokens(text)
    if kept:
        tokens = tuple(MARK_RE.sub(lambda m: kept[int(m.group(1))], token) for token in tokens)
    return tokens, trusted


def _sqlite_args(args: "list[str]") -> "tuple[list[str], list[str], bool]":
    """sqlite3's operands (the database is one of them), its -cmd SQL, and whether it reads
    SQL from a file (-init) or runs an archive command (-A)."""
    operands: "list[str]" = []
    sql: "list[str]" = []
    hidden = False
    i = 0
    while i < len(args):
        arg = args[i]
        option = arg.lstrip("-").lower() if arg.startswith("-") and arg != "-" else ""
        count = SQLITE_VALUE_OPTIONS.get(option, 0)
        if option == "cmd":
            sql.extend(args[i + 1 : i + 2])
        hidden = hidden or option in {"init", "a", "archive"}
        if not option:
            operands.append(arg)
        i += 1 + count
    return operands, sql, hidden


def _sqlite_files(operands: "list[str]", sql: "list[str]") -> "list[str]":
    """Every file a sqlite3 call may open: each operand and each file its SQL names."""
    files = list(operands)
    for statement in sql:
        for match in SQL_FILE_RE.finditer(statement):
            word = (match.group(1) or match.group(2) or "").split()[-1:]
            files += [w.strip("'\"") for w in word]
    names = []
    for name in files:
        path = name
        if path.lower().startswith("file:"):  # URI filename: file:x.db?mode=ro
            path = path[len("file:") :].split("?", 1)[0]
            path = path[2:] if path.startswith("//") else path
        names.append(path)
    return names


def _sqlite_message(args: "list[str]", stdin: "list[str]", cwd: str) -> str:
    """Why this sqlite3 call may not run: it can change a protected database.

    Any operand, and any file the SQL attaches or opens, may be the database. Reading stays
    allowed when every statement is on the command line (arguments, ``-cmd``, a here-doc or a
    here-string) and none of them writes (text in quotes and comments does not count). SQL
    read from a file (``-init``, ``< q.sql``) or a pipe cannot be checked, so it is refused.
    """
    operands, sql, hidden = _sqlite_args(args)
    sql += operands[1:] + stdin
    message = ""
    for name in _sqlite_files(operands, sql):
        message = message or protected_message(name, cwd)
    if not message:
        return ""
    code = SQL_LITERAL_RE.sub(" ", "\n".join(sql))
    if hidden or not "".join(sql).strip() or SQL_WRITE_RE.search(code):
        return message
    return ""


def _call_arguments(text: str, start: int) -> "list[str]":
    """The top-level arguments of the call whose ``(`` ends just before ``start``."""
    args: "list[str]" = []
    current: "list[str]" = []
    depth, quote = 1, ""
    for ch in text[start : start + 2000]:
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                break
        elif ch == "," and depth == 1:
            args.append("".join(current))
            current = []
            continue
        current.append(ch)
    return [*args, "".join(current)]


def _script_writes(text: str) -> bool:
    """Script code that writes, moves or deletes a file.

    ``open(…)`` counts only with a writing mode (``'w'``, ``'a'``, ``'x'``, ``'+'``, also as
    ``mode=``) or ``O_WRONLY``-style flags, so ``json.load(open(path))`` is a read.
    """
    if SCRIPT_WRITE_RE.search(text) or PERL_OPEN_WRITE_RE.search(text):
        return True
    for match in OPEN_CALL_RE.finditer(text):
        arguments = _call_arguments(text, match.end())
        # Path(p).open('w') takes the mode first; open(p, 'w') / File.open(p, 'w') second
        method = text[match.start() - 1 : match.start()] == "." and not OPEN_MODULE_RE.search(
            text[: match.start()]
        )
        if any(OPEN_MODE_RE.match(arg) for arg in (arguments if method else arguments[1:])):
            return True
        if any(OS_OPEN_FLAG_RE.search(arg) for arg in arguments):
            return True
    return False


def _literals(source: str) -> "tuple[list[str], bool]":
    """The string literals in a piece of code (escapes decoded unless raw), and whether the value
    is built at run time instead: a variable, ``+``, ``%``, ``.format``, an f-string's ``{}``,
    perl / ruby / php ``"…$var…"`` / ``"#{var}"``."""

    def interpolated(body: str, quote: str) -> bool:
        return quote == '"' and bool(INTERPOLATION_RE.search(body))

    texts: "list[str]" = []
    built = False
    for match in CODE_LITERAL_RE.finditer(source):
        prefix, body = match.group(1).lower(), match.group(2)[1:-1]
        texts.append(body if "r" in prefix else _decode_escapes(body))
        quote = match.group(2)[0]
        built = built or ("f" in prefix and "{" in body) or bool(interpolated(body, quote))
    residue = CODE_LITERAL_RE.sub("", source)
    return texts, built or bool(re.search(r"[A-Za-z_$@]", residue))


def _command_call(text: str, start: int) -> "tuple[str, bool]":
    """The shell command a call such as ``os.system(…)`` / ``subprocess.run([…])`` runs (its
    positional string literals as words) and whether parts of it are built at run time."""
    positional = [a for a in _call_arguments(text, start) if not KEYWORD_ARG_RE.match(a)]
    words, built = _literals(",".join(positional))
    return " ".join(words), built


def _script_sql_writes(text: str) -> bool:
    """SQL that code runs (``.execute(…)``, ``.executescript(…)``, …) and that writes.

    Only the string literals passed to the call count, with SQL's own quoted text and comments
    dropped, so ``dict.update(…)`` or ``'drop'`` elsewhere in the code is not SQL. When the SQL
    is built at run time (a variable, ``+``, an f-string), every string literal in the code counts.
    """
    for match in SQL_EXEC_RE.finditer(text):
        arguments = _call_arguments(text, match.end())
        statements, built = _literals(arguments[0] if arguments else "")
        if built:
            statements = _literals(text)[0]
        if any(SQL_WRITE_RE.search(SQL_LITERAL_RE.sub(" ", sql)) for sql in statements):
            return True
    return False


def _script_message(text: str, cwd: str, depth: int) -> str:
    """Why script code may not run: it writes (or runs writing SQL) and names a protected path,
    or runs a shell command (``os.system``, ``subprocess``) that writes one.

    A command call counts when its command, read as a shell command, writes protected state, or
    when the command is built at run time and the code names a protected path. A word counts as
    a path when it holds a ``/`` or starts a string literal, so ``self.db`` in code is not taken
    for a database file while ``'landed.db'`` is.
    """
    built = False
    for match in COMMAND_CALL_RE.finditer(text):
        words, dynamic = _command_call(text, match.end())
        message = bash_write_message(words, cwd, depth + 1) if words else ""
        if message:
            return message
        built = built or dynamic
    if not (built or _script_sql_writes(text) or _script_writes(text)):
        return ""
    for match in PATH_CANDIDATE_RE.finditer(text):
        word = match.group()
        before = text[match.start() - 1] if match.start() else ""
        message = protected_message(word, cwd) if "/" in word or before in {"'", '"'} else ""
        if message:
            return message
    return ""


def _pipeline_script_message(pipeline: "list[list[str]]", cwd: str, depth: int) -> str:
    """Code an interpreter in this pipeline runs (``python3 -c …``, ``echo … | node``)."""
    words = [word for simple in pipeline for word in simple]
    if not any(INTERPRETER_NAME_RE.fullmatch(os.path.basename(word)) for word in words):
        return ""
    return _script_message(" ".join(words), cwd, depth)


def _heredoc_script_message(command: str, cwd: str, depth: int) -> str:
    """Code in a here-doc fed to an interpreter (``python3 - <<'PY'``) that writes the state.

    A ``<<`` the scan did not take for a here-doc, on a line that runs an interpreter, is
    checked too, with the rest of the command as its body (in case a shell does read one).
    """
    heredocs = _heredocs(command)
    for operator, start, end, _, _, _ in heredocs:
        if INTERPRETER_RE.search(_logical_line(command, operator)):
            message = _script_message(command[start:end], cwd, depth)
            if message:
                return message
    seen = {doc[0] for doc in heredocs}
    for match in HEREDOC_OPERATOR_RE.finditer(command):
        line_end = command.find("\n", match.start())
        if match.start() in seen or line_end < 0:
            continue
        if INTERPRETER_RE.search(_logical_line(command, match.start())):
            message = _script_message(command[line_end + 1 :], cwd, depth)
            if message:
                return message
    return ""


def _master_script_line(command: str) -> str:
    """A line naming Master_Resume.md next to write code (the original iron-rule-1 check)."""
    if master_edit_allowed():
        return ""
    for line in command.splitlines():
        if MASTER_RE.search(line) and _script_writes(line):
            return MASTER_MESSAGE
    return ""


# git's global options that take the next word, and per command the options whose value is the
# next word (so `-m "--force"` is a message, not a flag).
GIT_GLOBAL_VALUE_OPTIONS = {
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--config-env",
    "--super-prefix",
}
GIT_VALUE_OPTIONS = {
    "push": {"--repo", "--receive-pack", "--exec", "-o", "--push-option"},
    "commit": {
        "-m",
        "--message",
        "-F",
        "--file",
        "-C",
        "--reuse-message",
        "-c",
        "--reedit-message",
        "--fixup",
        "--squash",
        "--author",
        "--date",
        "-t",
        "--template",
        "--cleanup",
        "--trailer",
        "--pathspec-from-file",
    },
    "merge": {"-m", "--message", "-F", "--file", "-s", "--strategy", "-X", "--strategy-option"},
    "rebase": {"--onto", "-s", "--strategy", "-X", "--strategy-option", "-x", "--exec"},
    "cherry-pick": {"-m", "--mainline", "-s", "--strategy", "-X", "--strategy-option"},
    "clean": {"-e", "--exclude"},
    "reset": {"--pathspec-from-file"},
    "rm": {"--pathspec-from-file"},
}
GIT_NO_VERIFY_COMMANDS = {"commit", "push", "merge", "rebase", "am", "cherry-pick"}


def _abbreviates(word: str, option: str) -> bool:
    """git takes any unambiguous start of a long option (``--forc`` is ``--force``)."""
    return word.startswith("--") and len(word) >= 3 and option.startswith(word)


def _git_push_message(positional: "list[str]", flags: "set[str]", words: "set[str]") -> str:
    """Iron rule 7: no force push, and no push that deletes or prunes remote refs."""

    def given(*options: str) -> bool:
        return any(_abbreviates(word, option) for word in words for option in options)

    refspecs = [word for word in positional if len(word) > 1]
    if given("--force", "--force-with-lease") or "-f" in flags:
        return FORCE_PUSH_MESSAGE
    if any(word.startswith("+") for word in refspecs):
        return FORCE_PUSH_MESSAGE
    if given("--delete", "--mirror", "--prune") or "-d" in flags:
        return PUSH_DESTRUCTIVE_MESSAGE
    if any(word.startswith(":") for word in refspecs):
        return PUSH_DESTRUCTIVE_MESSAGE
    return ""


def _git_flag_message(args: "list[str]", cwd: str) -> str:
    """Why a git call may not run: a force push or a push that deletes or prunes remote refs
    (iron rule 7), skipped hooks (the privacy gate), ``reset --hard``, ``clean -x/-X``,
    ``git rm`` / ``git mv`` of vault/, or a commit while the current branch is main / develop /
    version/* (the branch of the ``-C`` folder when one is given).

    ``args`` are the shell's words, quotes and backslashes already removed, so a flag counts
    however it is written (``"--delete"``, ``'--force'``, ``\\--delete``, ``--"force"``, ``-"n"``,
    ``":main"``, ``"+main"``), also abbreviated (``--forc``) or after ``--``. An option's value
    is not a flag, so ``git commit -m "explain --force"`` and ``-F -n.txt`` stay allowed.
    """
    i, where = 0, cwd
    while i < len(args) and args[i].startswith("-"):
        if args[i] == "-C" and i + 1 < len(args):  # `git -C a -C b` runs in a/b
            where = os.path.join(where, os.path.expanduser(args[i + 1]))
        i += 2 if args[i] in GIT_GLOBAL_VALUE_OPTIONS else 1
    if i >= len(args):
        return ""
    command = args[i]
    positional, _, flags = _parse_args(args[i + 1 :], GIT_VALUE_OPTIONS.get(command, set()))
    words = flags | {word for word in positional if word.startswith("--")}
    message = ""
    if command == "push":
        message = _git_push_message(positional, flags, words)
    elif command == "reset" and any(_abbreviates(word, "--hard") for word in words):
        message = RESET_HARD_MESSAGE
    elif command == "clean" and flags & {"-x", "-X"}:
        message = CLEAN_IGNORED_MESSAGE
    elif command == "rm" and not any(_abbreviates(word, "--cached") for word in words):
        message = _vault_message("rm", positional)  # tracked files in vault/ are deleted too
    elif command == "mv":
        message = _vault_message("mv", positional)
    no_verify = any(_abbreviates(word, "--no-verify") for word in words)
    if command in GIT_NO_VERIFY_COMMANDS and (no_verify or (command == "commit" and "-n" in flags)):
        message = message or NO_VERIFY_MESSAGE
    if command == "commit" and not message:
        message = _protected_branch_message(where)
    return message


GH_API_VALUE_OPTIONS = {
    "-X",
    "--method",
    "-H",
    "--header",
    "-f",
    "--raw-field",
    "-F",
    "--field",
    "--input",
    "-q",
    "--jq",
    "-t",
    "--template",
    "--hostname",
    "-p",
    "--preview",
    "--cache",
}
GH_DELETE_GROUPS = {"repo", "release", "secret", "variable", "ruleset"}


def _gh_message(args: "list[str]") -> str:
    """``gh api`` with a DELETE / PUT / PATCH method, and ``gh repo|release|… delete``."""
    group = args[0].lower() if args else ""
    if group == "api":
        _, values, _ = _parse_args(args[1:], GH_API_VALUE_OPTIONS)
        methods = {value.upper() for value in _values(values, {"-X", "--method"})}
        return GH_MUTATE_MESSAGE if methods & {"DELETE", "PUT", "PATCH"} else ""
    if group in GH_DELETE_GROUPS and len(args) > 1 and args[1].lower() == "delete":
        return GH_MUTATE_MESSAGE
    return ""


# vault, ./vault/x, ../repo/vault/*, Vault (macOS file names ignore case)
VAULT_WORD_RE = re.compile(r"(?:^|/)vault(?:/|$)", re.IGNORECASE)
VAULT_DELETERS = {"rm", "rmdir", "unlink", "trash", "shred", "srm"}
FIND_RUNNERS = {"-exec", "-execdir", "-ok", "-okdir"}


def _vault_message(prog: str, args: "list[str]") -> str:
    """Deleting or moving the private vault/ folder or anything in it: rm / rmdir / unlink /
    trash / shred, ``find vault … -delete`` or ``-exec rm``, and ``mv`` with a vault source."""
    vault = [arg for arg in args if VAULT_WORD_RE.search(arg) and not arg.startswith("-")]
    if not vault:
        return ""
    if prog in VAULT_DELETERS:
        return VAULT_DELETE_MESSAGE
    if prog == "find":
        runs = [
            os.path.basename(args[i + 1]) for i, arg in enumerate(args[:-1]) if arg in FIND_RUNNERS
        ]
        if "-delete" in args or VAULT_DELETERS.intersection(runs):
            return VAULT_DELETE_MESSAGE
    if prog == "mv":
        positional, values, _ = _parse_args(args, VALUE_OPTIONS["mv"])
        target_given = bool(_values(values, {"-t", "--target-directory"}))
        sources = positional if target_given or len(positional) < 2 else positional[:-1]
        if any(VAULT_WORD_RE.search(source) for source in sources):
            return VAULT_MOVE_MESSAGE
    return ""


RULE_PROGRAMS = {"git", "gh", "mv", "find"} | VAULT_DELETERS
# Programs that start another program from their arguments (`uv run git …`, `xargs rm …`,
# `find … -exec rm`, `watch git …`); the rules look for the program they start.
RULE_RUNNERS = (RUNNERS - WRAPPERS) | {"npx", "bunx", "pnpx", "xcrun", "script"}


def _rule_message(prog: str, args: "list[str]", cwd: str, hops: int = 0) -> str:
    """The rules about one simple command besides protected writes (git, gh, vault/). They read
    the shell's words, so the same command is caught in ``bash -c``, ``$(…)``, a here-doc fed
    to a shell, ``echo … | sh`` or behind a runner (``uv run git push --force``), and text that
    only mentions it (a commit message, a here-doc copied to a file) passes."""
    if prog in RULE_RUNNERS and hops < MAX_NESTING:  # `find -exec find -exec …`: 3 hops
        names = [os.path.basename(arg).lower() for arg in args]
        inner = next((j for j, name in enumerate(names) if name in RULE_PROGRAMS), -1)
        message = (
            _rule_message(names[inner], args[inner + 1 :], cwd, hops + 1) if inner >= 0 else ""
        )
        if message:
            return message
    if prog == "git":
        return _git_flag_message(args, cwd)
    if prog == "gh":
        return _gh_message(args)
    return _vault_message(prog, args)


def _simple_write_message(
    simple: "list[str]", cwd: str, depth: int, command: str, before: "list[list[str]]"
) -> str:
    """Why one simple command may not run because it writes protected state; "" if it may.

    ``before`` holds the earlier commands of its pipeline, whose output is its input.
    """
    args, targets, inputs = _split_redirects(simple)
    stdin = [
        word if operator == "<<<" else _heredoc_text(command, word) for operator, word in inputs
    ]
    prog, rest = _program(args)
    written, landings = _written_paths(prog, rest, cwd, stdin)
    for path in targets + written + _json_tool_output(args):
        message = protected_message(path, cwd)
        if message:
            return message
    for folder in landings:
        if _holds_state(folder, cwd):
            return STATE_FOLDER_MESSAGE.format(folder=folder)
    message = _rule_message(prog, rest, cwd)
    if message:
        return message
    if prog == "sqlite3":
        return _sqlite_message(rest, stdin, cwd)
    for script in _nested_commands(prog, rest, stdin, before):
        message = bash_write_message(script, cwd, depth + 1)
        if message:
            return message
    return ""


# What a command too long to split into words (MAX_COMMAND) may not mention at all.
STATE_TEXT_PATTERNS = (
    (re.compile(r"(?i)\.landed/apply\b|99_Attachments/Receipts\b"), APPLY_STATE_MESSAGE),
    (re.compile(r"(?i)\.landed/intel\b"), INTEL_STATE_MESSAGE),
    (re.compile(r"(?i)\.(?:db|sqlite3?)(?!\w)"), DB_STATE_MESSAGE),
)
OVERSIZED_MESSAGE = (
    "the command is over 256 KB, too long for the guard to read word by word, and its text "
    "names protected state, so it is refused. Split it up, or write the file with the Write "
    "tool. "
)


def _oversized_message(command: str, cwd: str) -> str:
    """A command over MAX_COMMAND is refused when its text names protected state at all
    (Master_Resume.md, the apply state, the intel cache, a *.db / *.sqlite name or
    LANDED_DB_PATH's file name); otherwise its writes are not checked."""
    found = MASTER_MESSAGE if MASTER_RE.search(command) and not master_edit_allowed() else ""
    for pattern, message in STATE_TEXT_PATTERNS:
        found = found or (message if pattern.search(command) else "")
    lower = command.lower()
    names = {os.path.basename(path) for paths in _custom_db_paths(cwd) for path in paths}
    if not found and any(name and name in lower for name in names):
        found = DB_STATE_MESSAGE
    return OVERSIZED_MESSAGE + found if found else ""


# Where the shell runs what a substitution prints: `$(…)` / backticks as the command itself
# (also after `eval`, `then`, `&&`, `VAR=x` …), and `<(…)` read by a shell or `source` / `.`.
_KEYWORD_OR_ASSIGNMENT = (
    r"(?:then|do|else|elif|if|while|until|!|eval|exec|command|builtin|time|nohup|sudo"
    r"|[A-Za-z_]\w*=\S*)[ \t]+"
)
RUN_BEFORE_RE = re.compile(r"[ \t]*(?:" + _KEYWORD_OR_ASSIGNMENT + r")*\Z")
SOURCE_BEFORE_RE = re.compile(
    r"[ \t]*(?:" + _KEYWORD_OR_ASSIGNMENT + r")*(?:\S*/)?(?:(?:ba|z|k|da)?sh|source|\.)"
    r"(?:[ \t]+-\S*)*[ \t]+\Z"
)
RUN_SEPARATORS = ";&|({\n"
PRINTERS = {"echo", "print", "printf"}
UNSEEN_RUNS: "list[str]" = []  # run outputs the guard cannot compute; check_bash asks
RUN_UNSEEN_MESSAGE = (
    "the command runs what another command prints ({snippet}), and the guard cannot tell what "
    "that is before it runs. Look at that output first, or confirm that it may run."
)


def _runs_output(command: str, opener: int, closer: int) -> "tuple[bool, bool]":
    """Whether the shell runs what the substitution at ``opener`` prints, and whether to ask
    when the guard cannot compute that: for ``eval $(…)``, ``sh <(…)``, ``source <(…)`` and a
    substitution that is the whole command (``$(curl …)``, ``eval "$(…)"``, ``sh -c "$(…)"``),
    not for ``$(which python) -m pytest``, whose output is only the program's path."""
    low = max(0, opener - 512)
    cut = max(command.rfind(ch, low, opener) for ch in RUN_SEPARATORS)
    if cut < 0 and low:
        return False, False
    before = command[cut + 1 : opener]
    if command.startswith("<(", opener):
        sourced = bool(SOURCE_BEFORE_RE.match(before))
        return sourced, sourced
    if not RUN_BEFORE_RE.match(before):
        return False, False
    # the whole command: nothing but blanks around it (no separator before, so at most 512 chars)
    whole = cut < 0 and not before.strip() and not command[closer + 1 :].strip()
    return True, whole or before.split()[-1:] == ["eval"]


def _simple_output(simple: "list[str]", command: str) -> "tuple[list[str], str] | None":
    """What one simple command prints, as candidate texts and as the text itself; None when the
    guard cannot tell: another program, input read from a file, or words the shell expands
    first (``$x``, ``$(…)``, backticks), which would make the output differ from its text."""
    if "<" in simple:
        return None
    args, _, inputs = _split_redirects(simple)
    prog, rest = _program(args)
    output: "tuple[list[str], str]"
    if prog in PRINTERS:
        texts = _printed(args)
        output = texts, texts[1] + ("" if prog == "printf" else "\n")
    elif prog == "cat" and inputs and all(arg == "-" for arg in rest):
        bodies = [word if op == "<<<" else _heredoc_text(command, word) for op, word in inputs]
        output = bodies, "".join(bodies)
    else:
        return ([], "") if not prog else None
    expanded = any("$" in text or "`" in text for text in output[0])
    return None if expanded else output


def _static_output(command: str) -> "list[str] | None":
    """What ``command`` prints when the guard can tell without running it: echo / print /
    printf (their words, decoded as in _printed) and cat of a here-doc or here-string, joined
    when there are several; None when anything else (another program, a pipe) makes output."""
    texts: "list[str]" = []
    joined: "list[str]" = []
    simple: "list[str]" = []
    tokens, trusted = _shell_words(command)
    if not trusted:  # unbalanced quotes: the words are a guess, and so would be the output
        return None
    for token in [*tokens, ";"]:
        if not _is_control(token):
            simple.append(token)
            continue
        output = _simple_output(simple, command) if token in {";", "&&", "||"} else None
        if output is None:
            return None
        texts += output[0]
        joined.append(output[1])
        simple = []
    return [*texts, "".join(joined)]


def _substitution_message(command: str, cwd: str, depth: int) -> str:
    """The commands ``$(…)``, backticks and ``<(…)`` run (also inside double quotes), and the
    output they print where the shell runs it in turn (see _runs_output): computed for echo /
    print / printf / cat (_static_output) and checked as commands, otherwise noted in
    UNSEEN_RUNS for check_bash to ask about."""
    for opener, start, closer, plain, _ in _scan(command).substitutions:
        inner = command[start:closer]
        message = bash_write_message(inner, cwd, depth + 1)
        if message:
            return message
        runs, unseen = _runs_output(command, opener, closer) if plain else (False, False)
        outputs = _static_output(inner) if runs else []
        if outputs is None and unseen:
            UNSEEN_RUNS.append(command[opener : closer + 1])
        for text in outputs or []:
            message = bash_write_message(text, cwd, depth + 1)
            if message:
                return message
    return ""


def bash_write_message(command: str, cwd: str, depth: int = 0) -> str:
    """Why ``command`` may not run because it writes protected state; "" when it may.

    Protected: Master_Resume.md (iron rule 1), the application state and receipts, the intel
    cache and SQLite databases. Writers are recognised by program (see INTERFACES.md, "Guard
    hook limits (v1.0)"), shell code is followed into ``bash -c`` / ``eval`` / a shell reading
    stdin, and interpreter code (``python -c``, a here-doc, ``echo … | node``) counts when it
    writes and names the path. Reads, ``2>/dev/null``, the landed CLI and commit messages that
    mention the paths pass. It is a tripwire, not a sandbox (see "Known limits" at the top).
    """
    if depth > MAX_NESTING:  # not followed any further: the git / gh / vault rules as text
        return _text_rule_message(command, cwd)
    if len(command) > MAX_COMMAND:
        return _oversized_message(command, cwd) or _text_rule_message(command, cwd)
    # Commit/tag messages may mention a path next to "open(" etc.; exempt them only when the
    # whole command is that single git call (no chained commands outside quotes).
    unquoted = _unquoted(command)
    git_message = bool(GIT_WRITE_MSG_RE.match(command)) and not SHELL_META_RE.search(unquoted)
    if not git_message:
        message = _master_script_line(command) or _heredoc_script_message(command, cwd, depth)
        if message:
            return message
    message = _substitution_message(command, cwd, depth)
    if message:
        return message
    pipeline: "list[list[str]]" = []
    simple: "list[str]" = []
    for token in [*_shell_words(command)[0], ";"]:
        if not _is_control(token):
            simple.append(token)
            continue
        message = _simple_write_message(simple, cwd, depth, command, pipeline) if simple else ""
        pipeline += [simple] if simple else []
        if not message and token not in PIPE_TOKENS and not git_message:
            message = _pipeline_script_message(pipeline, cwd, depth)
        if message:
            return message
        if token not in PIPE_TOKENS:
            pipeline = []
        simple = []
    return ""


def _headless_tokens(command: str) -> "list[str] | None":
    if len(command) > MAX_COMMAND:
        return None
    try:
        return shlex.split(command)
    except ValueError:
        return None


def check_bash_headless(command: str) -> None:
    unquoted = _unquoted(command)
    tokens = _headless_tokens(command)
    if (
        HEADLESS_RAW_META_RE.search(command)
        or SHELL_META_RE.search(unquoted)
        or HEADLESS_GLOB_RE.search(unquoted)
        or not HEADLESS_ALLOWED_RE.match(command)
        or tokens is None
    ):
        deny(
            "headless runs (LANDED_HEADLESS=1) may only run single read-only "
            "`uv run landed --json <workflow>` commands; applying, git, gh and other shell "
            "commands are not allowed."
        )
    if any(t == "--out" or t.startswith("--out=") for t in tokens or []):
        deny("headless runs may not choose output paths (--out); the CLI's defaults are used.")
    if any(t.split("=", 1)[0] in {"--fixture", "--fixture-dir"} for t in tokens or []):
        deny("headless runs never use recorded data (--fixture / --fixture-dir).")


@functools.lru_cache(maxsize=16)
def _secret_links(command: str, cwd: str) -> "frozenset[str]":
    """The words of ``command`` that are existing symlinks to a file with a secret's name (the
    command is split once; references_secret then looks for these words segment by segment)."""
    found = set()
    for token in _shell_tokens(command):
        for word in {token, *PATH_CANDIDATE_RE.findall(token)}:
            link = os.path.islink(os.path.join(cwd, os.path.expanduser(word)))
            if link and _is_secret_name(os.path.basename(_resolved(word, cwd))):
                found.add(word)
    return frozenset(found)


def _mentions_secret(text: str, links: "frozenset[str]") -> bool:
    """``text`` names a secret file, or one of the secret ``links`` (also once quotes are gone)."""
    if SECRET_TOKEN_RE.search(text):
        return True
    plain = QUOTE_CHARS_RE.sub("", text)
    for word in links:
        pattern = r"(?<![\w.-])" + re.escape(word) + r"(?![\w.-])"
        if re.search(pattern, text) or re.search(pattern, plain):
            return True
    return False


def references_secret(command: str, cwd: str = "") -> bool:
    """True when a command reads or names a secret file other than to hand it to the CLI.

    A secret is named by its file name, or by a symlink (``notes.txt -> .env``) the command
    names. ``LANDED_ENV_FILE=<key file> uv run landed …`` is allowed: the CLI reads the file and
    only ever prints masked values. Exporting it, or touching the file any other way, is not.
    """
    links = _secret_links(command, cwd)
    for segment in ENV_SEGMENT_SPLIT_RE.split(command):
        if EXISTENCE_CHECK_RE.match(segment) or not _mentions_secret(segment, links):
            continue
        rest = ENV_FILE_ASSIGN_RE.sub("", segment)
        handoff = ENV_FILE_HANDOFF_RE.match(segment) and "LANDED_ENV_FILE" not in rest
        if not handoff or _mentions_secret(rest, links):
            return True
    return False


def _is_plain_git_message(command: str) -> bool:
    """A lone ``git commit`` / ``git tag`` whose quoted message cannot run anything."""
    unquoted = _unquoted(command)
    return (
        bool(GIT_WRITE_MSG_RE.match(command))
        and not SHELL_META_RE.search(unquoted)
        and "$(" not in command
        and "`" not in command
    )


def _is_safe_apply_step(command: str) -> bool:
    """Exactly ``uv run landed --json apply preflight|start|abort <id> …``, nothing around it."""
    if len(command) > MAX_COMMAND or HEADLESS_RAW_META_RE.search(command):
        return False
    if SHELL_META_RE.search(_unquoted(command)):
        return False
    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    return (
        tokens[:5] == ["uv", "run", "landed", "--json", "apply"]
        and len(tokens) > 5
        and tokens[5] in SAFE_APPLY_SUBCOMMANDS
        and "submit" not in tokens[6:]
    )


def _is_apply_resolve(command: str) -> bool:
    """Exactly one ``uv run landed --json apply resolve …``: only the prompt's wording changes."""
    if len(command) > MAX_COMMAND or HEADLESS_RAW_META_RE.search(command):
        return False
    if SHELL_META_RE.search(_unquoted(command)):
        return False
    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    return (
        tokens[:6] == ["uv", "run", "landed", "--json", "apply", "resolve"]
        and "submit" not in tokens[6:]
        and not any(APPLY_SUBMIT_CODE_RE.search(token) for token in tokens)
    )


def _landed_calls(simple: "list[str]") -> "list[int]":
    """Indexes of ``landed`` / ``-m landed_agent`` where one simple command actually runs it.

    Only the program itself (after ``VAR=value`` prefixes) or the argument of a runner such as
    ``uv run``, ``xargs`` or ``env`` counts, so ``grep -rn landed src/`` is not a call.
    """
    i = 0
    while i < len(simple) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", simple[i]):
        i += 1
    if i >= len(simple):
        return []
    program = os.path.basename(simple[i]).lower()
    if program == "landed":
        return [i]
    runner = program in RUNNERS or program.startswith("python")
    if not runner:
        return []
    calls = []
    for j in range(i + 1, len(simple)):
        word = simple[j]
        module = simple[j - 1] == "-m" and word.lower() in LANDED_MODULES
        if module or os.path.basename(word).lower() == "landed":  # python .venv/bin/landed too
            calls.append(j)
    return calls


def _landed_groups(command: str) -> "list[str] | None":
    """The sub-command group of every ``landed`` call, as the shell would see it.

    landed's global options are all flags, so the group is the first argument that does not
    start with ``-``. Quotes and backslashes are resolved the way bash does (``app''ly`` ->
    ``apply``); a group built from ``$``, backticks, globs or braces stays as written.
    ``None`` when the command cannot be split, or when a single word still holds ``landed``
    next to a space or a separator: then this lexer and bash disagree about the quoting
    (``$'\\''``, a quote inside a heredoc or inside ``$(…)``) and nothing can be trusted.
    """
    tokens = _lex(command.replace("\r", "\n").replace("\n", " ; "))  # a newline ends a command
    if tokens is None:  # also a command over MAX_COMMAND: then naming landed is enough to ask
        return None
    if any(LANDED_WORD_RE.search(t) and SEPARATOR_IN_WORD_RE.search(t) for t in tokens):
        return None
    groups: "list[str]" = []
    simple: "list[str]" = []
    skip_next = False
    for token in [*tokens, ";"]:
        if skip_next:
            skip_next = False
            continue
        punctuation = token != "" and all(ch in "();<>|&" for ch in token)
        if punctuation and ("<" in token or ">" in token):
            skip_next = True  # a redirect and its target are not arguments
            continue
        if not punctuation:
            simple.append(token)
            continue
        for i in _landed_calls(simple):
            rest = [arg for arg in simple[i + 1 :] if not arg.startswith("-")]
            groups.append(rest[0] if rest else "")
        simple = []
    return groups


def needs_apply_confirmation(command: str) -> bool:
    """True when a command could submit an application, so the user must approve it.

    Fail-safe by design. Unless the command is exactly
    ``uv run landed --json apply preflight|start|abort …``, it asks when:

    * it names both ``landed`` and ``apply``, also once quotes are dropped (``app''ly``), so
      ``$'submit'``, variables, xargs, ``bash -c``, eval, env prefixes and ``--env-file`` ask;
    * a ``landed`` call's sub-command is ``apply`` or is built by the shell (``$'\\x61pply'``,
      ``${X}ly``, globs, braces, command substitution);
    * it mentions ``submit_application``.

    A lone ``git commit`` / ``git tag`` only carries a message, so its text is not inspected
    unless it contains ``$(`` or a backtick.
    """
    if _is_plain_git_message(command):
        return False
    joined = QUOTE_CHARS_RE.sub("", command)
    if APPLY_SUBMIT_CODE_RE.search(command) or APPLY_SUBMIT_CODE_RE.search(joined):
        return True
    names_landed = bool(LANDED_WORD_RE.search(command) or LANDED_WORD_RE.search(joined))
    names_apply = bool(APPLY_WORD_RE.search(command) or APPLY_WORD_RE.search(joined))
    groups = _landed_groups(command)
    if groups is None:
        risky = names_landed
    else:
        risky = any(g == "apply" or (g and not STATIC_GROUP_RE.fullmatch(g)) for g in groups)
    if (names_landed and names_apply) or risky:
        return not _is_safe_apply_step(command)
    return False


def ask(reason: str) -> None:
    """Send this call to the user's permission prompt (PreToolUse ``permissionDecision: ask``)."""
    output = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": reason,
        }
    }
    # ASCII-only JSON (non-ASCII text goes out as backslash-u escapes, which Claude Code
    # decodes): no Windows console code page can fail to encode it
    sys.stdout.write(json.dumps(output, ensure_ascii=True) + "\n")
    sys.exit(0)


def check_bash_writes(command: str, cwd: str) -> None:
    """Deny Bash writes into Master_Resume.md, the application state, the intel cache and DB."""
    message = bash_write_message(command, cwd)
    if message:
        deny(message)


def check_bash(command: str, cwd: str) -> None:
    if headless():
        check_bash_headless(command)
    if references_secret(command, cwd):
        deny(
            "the command references a secret file (.env / credentials.json / token.json). "
            "Secrets are only read by the landed CLI at runtime; use `landed config show` "
            "(values are masked) or `landed doctor` instead."
        )
    del UNSEEN_RUNS[:]
    # Protected writes and the git / gh / vault rules, read word by word (bash_write_message).
    check_bash_writes(command, cwd)
    check_bash_apply(command)
    if UNSEEN_RUNS:
        ask(RUN_UNSEEN_MESSAGE.format(snippet=UNSEEN_RUNS[0][:120]))


def check_bash_apply(command: str) -> None:
    if needs_apply_confirmation(command):
        if headless():  # unreachable after check_bash_headless; kept as a second lock
            deny("headless runs never submit applications (iron rule 4).")
        ask(APPLY_RESOLVE_MESSAGE if _is_apply_resolve(command) else APPLY_SUBMIT_MESSAGE)


def _inside(path: str, cwd: str, *roots: str) -> bool:
    target = os.path.realpath(os.path.join(cwd, path))
    for root in roots:
        base = os.path.realpath(os.path.join(cwd, root))
        if target == base or target.startswith(base + os.sep):
            return True
    return False


def check_headless_write(path: str, cwd: str) -> None:
    """Unattended runs write only the scout scores and prep summaries (headless.settings.json).

    Never the intel cache or search results (`.landed/intel/`), which would let the agent
    forge pages or the URLs a later fetch follows.
    """
    roots = (os.path.join("vault", ".landed", "prep"), os.path.join("vault", ".landed", "scout"))
    if not path or not _inside(path, cwd, *roots):
        deny(
            "headless runs may only write inside vault/.landed/prep/ and vault/.landed/scout/: "
            + (path or "(no path)")
        )


def check_headless_read(path: str, cwd: str) -> None:
    """In dontAsk mode reads inside the project always run, so the guard confines them.

    ``.git/config``, logs, the databases and local settings stay out of an unattended run.
    """
    if not path or not _inside(path, cwd, "vault", os.path.join(".claude", "commands")):
        deny("headless runs may only read vault/ and .claude/commands/: " + (path or "(no path)"))


def check_file_tool(tool: str, tool_input: "dict[str, object]", cwd: str) -> None:
    """Check every path the call names (`file_path` and `notebook_path` can both be set)."""
    keys = ("file_path", "notebook_path")
    paths = [p for p in (_text(tool_input.get(key)) for key in keys) if p]
    for path in paths or [""]:
        check_file_path(tool, path, cwd)


def check_file_path(tool: str, path: str, cwd: str) -> None:
    if path and is_secret_path(path, cwd):
        deny("access to secret files is not allowed: " + os.path.basename(path))
    write_message = protected_message(path, cwd) if path and tool != "Read" else ""
    if write_message:
        deny(write_message)
    if headless():
        if tool == "Read":
            check_headless_read(path, cwd)
        else:
            check_headless_write(path, cwd)


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


# Claude Code lets a call run when its hook times out (60 s by default), so the guard stops
# itself well before that and asks instead (denies when headless).
GUARD_BUDGET_SECONDS = 15


class _OutOfTimeError(Exception):
    """The guard ran past GUARD_BUDGET_SECONDS."""


def _out_of_time(signum: int, frame: object) -> None:
    raise _OutOfTimeError


def _arm_watchdog() -> bool:
    if not hasattr(signal, "setitimer"):  # not on Windows
        return False
    signal.signal(signal.SIGALRM, _out_of_time)
    signal.setitimer(signal.ITIMER_REAL, GUARD_BUDGET_SECONDS)
    return True


def read_payload() -> object:
    """The hook input: JSON that Claude Code sends as UTF-8.

    Read as bytes (``sys.stdin.buffer``), so json decodes UTF-8 itself: text-mode stdin would use
    the Windows console code page (cp1252, cp936 ...) and fail, or garble the command, as soon
    as it holds a non-ASCII character. A plain text stream (tests) is read as it is.

    Raises:
        ValueError: not JSON, or not UTF-8 (``UnicodeDecodeError`` is a ``ValueError``).
    """
    return json.load(getattr(sys.stdin, "buffer", sys.stdin))


def main() -> None:
    try:
        payload = read_payload()
    except ValueError:
        payload = None
    if not isinstance(payload, dict) or not isinstance(payload.get("tool_input") or {}, dict):
        if headless():  # fail closed when nobody is watching
            deny("the hook input could not be parsed.")
        return
    armed = _arm_watchdog()
    try:
        check_payload(payload)
    except SystemExit:
        raise
    except _OutOfTimeError:  # a hook that times out lets the call run: decide before that
        if headless():
            deny(f"the guard could not check this call within {GUARD_BUDGET_SECONDS} s.")
        ask(
            f"The safety hook could not check this call within {GUARD_BUDGET_SECONDS} s "
            "(it is very long). Approve only if you expected it."
        )
    except Exception:  # a crashing guard must not wave a call through
        if headless():
            deny("the guard could not check this call.")
        if payload.get("tool_name") == "Bash":
            ask("The safety hook could not check this command. Approve only if you expected it.")
    finally:
        if armed:
            signal.setitimer(signal.ITIMER_REAL, 0)


def check_payload(payload: "dict[str, object]") -> None:
    tool = _text(payload.get("tool_name"))
    raw_input = payload.get("tool_input") or {}
    tool_input: "dict[str, object]" = raw_input if isinstance(raw_input, dict) else {}
    cwd = _text(payload.get("cwd")) or os.getcwd()
    if headless():
        key = "command" if tool == "Bash" else "file_path" if tool in FILE_TOOLS else ""
        if not tool or (key and not isinstance(tool_input.get(key, ""), str)):
            deny("the hook input could not be parsed.")
        if tool == "Bash" and not isinstance(tool_input.get("command"), str):
            deny("the hook input could not be parsed.")

    if tool in FILE_TOOLS:
        check_file_tool(tool, tool_input, cwd)
    elif tool in {"Grep", "Glob"}:
        path = _text(tool_input.get("path"))
        if path and is_secret_path(path, cwd):
            deny("searching inside secret files is not allowed: " + os.path.basename(path))
        if headless():
            check_headless_read(path, cwd)
    elif tool == "Bash":
        check_bash(_text(tool_input.get("command")), cwd)
    elif headless() and tool in {"WebFetch", "WebSearch"}:
        deny("headless runs do not browse the web; intel uses the landed CLI.")


if __name__ == "__main__":
    main()
