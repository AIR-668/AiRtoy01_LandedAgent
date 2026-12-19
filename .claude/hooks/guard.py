#!/usr/bin/env python3
"""PreToolUse guard for Claude Code sessions working on Landed Agent.

Blocks (exit code 2, reason on stderr):
  * reading or writing secret files: .env (not .env.example), *.env key files, credentials.json,
    token.json; a key file may only be handed to the CLI as `LANDED_ENV_FILE=<file> uv run landed`
  * `git push --force` in any form, and pushes that delete or prune remote refs
    (`--delete`, `-d`, `:branch`, `--mirror`, `--prune`)
  * mutating GitHub API calls (`gh api -X DELETE|PUT|PATCH`, `gh repo|release delete`)
  * skipping git hooks (`--no-verify`, `git commit -n`) — the privacy gate lives in the hooks
  * `git commit` while the current branch is `main` or `develop`
  * `git reset --hard` and `git clean -x/-X` (would wipe the ignored vault/ and .env)
  * deleting the private `vault/` directory or anything inside it
  * editing any Master_Resume.md (iron rule 1; opt-in LANDED_ALLOW_MASTER_EDIT=1, never headless)

Headless mode (LANDED_HEADLESS=1, set by scripts/run_daily.sh) is an allow-list instead:
only single `uv run landed --json <read-only workflow>` commands may run (never `apply`), and
files may only be written inside `vault/`.

Kept dependency-free and Python 3.9 compatible so it runs with the macOS system interpreter.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys

SECRET_BASENAMES = {"credentials.json", "token.json", ".mcp.json"}
SECRET_TOKEN_RE = re.compile(
    r"(?<![\w.-])\.env(?![\w-])(?!\.example)(\.[\w-]+)?(?![\w.-])"
    r"|(?<![\w.-])[\w.-]*\w\.env(?![\w.-])"  # key files kept elsewhere, e.g. openai.env
    r"|(?<![\w.-])(?:credentials|token)\.json(?![\w.-])"
    r"|(?<![\w.-])\.mcp\.json(?![\w.-])"  # MCP server config may carry API keys
    r"|(?<![\w.-])client_secret[\w.-]*\.json(?![\w.-])",  # Google's download, before renaming
    re.IGNORECASE,  # case-insensitive volumes: `cat .ENV` reads .env
)
EXISTENCE_CHECK_RE = re.compile(r"^\s*(test\s+-[efsr]|\[\s+-[efsr]|ls\b)")
# The one way to use a key file: hand its path to the CLI, which reads it itself.
ENV_FILE_ASSIGN_RE = re.compile(r"""\bLANDED_ENV_FILE=(?:"[^"]*"|'[^']*'|[^\s;&|]+)""")
ENV_FILE_HANDOFF_RE = re.compile(
    r"^\s*(?:[A-Z_][A-Z0-9_]*=(?:\"[^\"]*\"|'[^']*'|[^\s;&|]+)\s+)*"
    r"uv\s+run\s+(?:--project\s+\S+\s+)?landed\b[^;&|`$<>]*$"
)
ENV_SEGMENT_SPLIT_RE = re.compile(r"&&|\|\||[;\n]")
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
# Iron rule 1: the Master Résumé is the user's own record of facts. If Claude could edit it, a
# fabricated "fact" would pass the fact audit, so agents may read it but never change it.
MASTER_RESUME = "master_resume.md"
MASTER_RE = re.compile(r"(?i)(?<![\w.-])master_resume\.md(?![\w.-])")
CONTROL_TOKENS = {";", "&&", "||", "|", "&", "(", ")", "|&", ";;"}
REDIRECT_TOKENS = {">", ">>", ">|", "&>", "&>>"}
WRAPPERS = {"sudo", "command", "env", "nice", "nohup", "time", "exec", "builtin"}
REMOVERS = {"rm", "unlink", "truncate", "shred", "trash", "srm", "mv"}
COPIERS = {"cp", "ln", "rsync", "install", "ditto", "scp"}
IN_PLACE_EDITORS = {"sed", "gsed", "perl", "ruby"}
IN_PLACE_FLAG_RE = re.compile(r"^-[a-zA-Z]*i|^--in-place")
SCRIPT_WRITE_RE = re.compile(r"\bopen\s*\(|write_text|write_bytes|writeFile|\.write\(")
GIT_WRITE_MSG_RE = re.compile(r"^\s*git\b(?:\s+-C\s+\S+)?\s+(?:commit|tag)\b")
MASTER_MESSAGE = (
    "Master_Resume.md is the user's own fact record (iron rule 1): agents may read it but "
    "never change it, so the fact audit can't be fooled. Ask the user to edit it in Obsidian "
    "(or start Claude Code with LANDED_ALLOW_MASTER_EDIT=1 for a session they supervise)."
)
QUOTED_RE = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")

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


def is_secret_path(path: str) -> bool:
    # lower-cased: macOS volumes are case-insensitive, so `.ENV` opens `.env`
    base = os.path.basename(path.rstrip("/")).lower()
    if base in SECRET_BASENAMES:
        return True
    if base.startswith("client_secret") and base.endswith(".json"):
        return True
    if base == ".env" or (base.endswith(".env") and len(base) > len(".env")):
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
    """The path, as written or resolved (symlinks, ``..``), matches ``pattern``."""
    written = path.replace("\\", "/")
    resolved = os.path.realpath(os.path.join(cwd, path)).replace("\\", "/")
    return bool(pattern.search(written) or pattern.search(resolved))


def is_apply_state(path: str, cwd: str) -> bool:
    return _matches(APPLY_STATE_RE, path, cwd)


# The intel cache and search results decide what counts as a fetched source (多源印证), and the
# SQLite database holds the results ledger and the budget: only the CLI writes them.
CLI_STATE_RE = re.compile(
    r"(?:^|/)\.landed/intel(?:/|$)|\.(?:db|sqlite3?)(?:-journal|-wal|-shm)?$", re.IGNORECASE
)
CLI_STATE_MESSAGE = (
    "vault/.landed/intel/ (fetched pages, search results) and Landed's database are written only "
    "by the landed CLI (iron rule 9): run `landed intel search` / `intel fetch` instead."
)


def is_cli_state(path: str, cwd: str) -> bool:
    return _matches(CLI_STATE_RE, path, cwd)


def _program(tokens: list[str]) -> tuple[str, list[str]]:
    """The command name (basename, wrappers and VAR=value skipped) and its arguments."""
    i = 0
    while i < len(tokens) and (
        tokens[i] in WRAPPERS or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[i])
    ):
        i += 1
    if i >= len(tokens):
        return "", []
    return os.path.basename(tokens[i]), tokens[i + 1 :]


def _master_write(tokens: list[str]) -> bool:
    """True when one simple command writes, moves or deletes a Master_Resume.md."""
    args: list[str] = []
    skip = False
    for i, token in enumerate(tokens):
        if skip:
            skip = False
            continue
        if token in REDIRECT_TOKENS:
            target = tokens[i + 1] if i + 1 < len(tokens) else ""
            if MASTER_RE.search(target):
                return True
            skip = True
            continue
        if token in {">&", "<&", "<", "<<", "<<<", "2", "1"} and i + 1 < len(tokens):
            # fd duplication (2>&1), input redirects and bare fd numbers never write the master
            if token in {">&", "<&", "<", "<<", "<<<"}:
                skip = True
            continue
        args.append(token)
    prog, rest = _program(args)
    if prog in {"git", ""} or not any(MASTER_RE.search(a) for a in rest):
        return False
    positional = [a for a in rest if not a.startswith("-")]
    checks = {
        "remove": prog in REMOVERS or prog == "tee",
        "in_place": prog in IN_PLACE_EDITORS and any(IN_PLACE_FLAG_RE.match(a) for a in rest),
        "copy_to": prog in COPIERS and bool(positional) and bool(MASTER_RE.search(positional[-1])),
        "dd_of": prog == "dd" and any(a.startswith("of=") and MASTER_RE.search(a) for a in rest),
    }
    return any(checks.values())


def check_bash_master(command: str) -> None:
    """Tripwire against Bash edits of Master_Resume.md (iron rule 1).

    This catches the ordinary ways (redirects, tee, cp/mv/rm, sed -i, inline scripts that open
    it) without blocking reads, `2>/dev/null` or commit messages that mention the file. It is not
    a sandbox: a determined script (globs, encoded paths) can get past it. The real guarantees
    are that the landed CLI refuses to write into 01_Profile_Base/ and that the file tools
    are blocked outright.
    """
    if master_edit_allowed() or not MASTER_RE.search(command):
        return
    # Commit/tag messages may mention the file next to "open(" etc.; exempt them only when the
    # whole command is that single git call (no chained commands outside quotes).
    unquoted = QUOTED_RE.sub("''", command)
    git_message = bool(GIT_WRITE_MSG_RE.match(command)) and not SHELL_META_RE.search(unquoted)
    if not git_message:
        for line in command.splitlines():
            if MASTER_RE.search(line) and SCRIPT_WRITE_RE.search(line):
                deny(MASTER_MESSAGE)
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""  # bash keeps `x#1` as one word; shlex would drop the rest
        tokens = list(lexer)
    except ValueError:  # unbalanced quotes: fall back to a plain split
        tokens = command.split()
    simple: list[str] = []
    for token in [*tokens, ";"]:
        if token in CONTROL_TOKENS:
            if simple and _master_write(simple):
                deny(MASTER_MESSAGE)
            simple = []
        else:
            simple.append(token)


def _headless_tokens(command: str) -> "list[str] | None":
    try:
        return shlex.split(command)
    except ValueError:
        return None


def check_bash_headless(command: str) -> None:
    unquoted = QUOTED_RE.sub("''", command)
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


def references_secret(command: str) -> bool:
    """True when a command reads or names a secret file other than to hand it to the CLI.

    ``LANDED_ENV_FILE=<key file> uv run landed …`` is allowed: the CLI reads the file and only
    ever prints masked values. Exporting it, or touching the file any other way, is not.
    """
    if EXISTENCE_CHECK_RE.match(command):
        return False
    for segment in ENV_SEGMENT_SPLIT_RE.split(command):
        if not SECRET_TOKEN_RE.search(segment):
            continue
        handoff = ENV_FILE_HANDOFF_RE.match(segment) and "LANDED_ENV_FILE" not in (
            ENV_FILE_ASSIGN_RE.sub("", segment)
        )
        if not handoff or SECRET_TOKEN_RE.search(ENV_FILE_ASSIGN_RE.sub("", segment)):
            return True
    return False


def _is_plain_git_message(command: str) -> bool:
    """A lone ``git commit`` / ``git tag`` whose quoted message cannot run anything."""
    unquoted = QUOTED_RE.sub("''", command)
    return (
        bool(GIT_WRITE_MSG_RE.match(command))
        and not SHELL_META_RE.search(unquoted)
        and "$(" not in command
        and "`" not in command
    )


def _is_safe_apply_step(command: str) -> bool:
    """Exactly ``uv run landed --json apply preflight|start|abort <id> …``, nothing around it."""
    if HEADLESS_RAW_META_RE.search(command):
        return False
    if SHELL_META_RE.search(QUOTED_RE.sub("''", command)):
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
    if HEADLESS_RAW_META_RE.search(command):
        return False
    if SHELL_META_RE.search(QUOTED_RE.sub("''", command)):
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
    try:
        # a newline ends a command like ';'
        text = command.replace("\r", "\n").replace("\n", " ; ")
        lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""  # bash keeps `x#1` as one word; shlex would drop the rest
        tokens = list(lexer)
    except ValueError:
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
    sys.stdout.write(json.dumps(output, ensure_ascii=False) + "\n")
    sys.exit(0)


def check_bash(command: str, cwd: str) -> None:
    if headless():
        check_bash_headless(command)
    # Flag checks ignore quoted text so commit messages cannot trigger them.
    flags = QUOTED_RE.sub("''", command)
    if references_secret(command):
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
    check_bash_master(command)
    if COMMIT_RE.search(flags):
        branch = current_branch(cwd)
        if branch in PROTECTED_BRANCHES:
            deny(
                "direct commits to '" + branch + "' are not allowed. "
                "Create a feature/* (or release/*, hotfix/*) branch and merge with --no-ff."
            )
    check_bash_apply(command)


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
    if path and is_secret_path(path):
        deny("access to secret files is not allowed: " + os.path.basename(path))
    if path and tool != "Read" and is_master_resume(path) and not master_edit_allowed():
        deny(MASTER_MESSAGE)
    if path and tool != "Read" and is_apply_state(path, cwd):
        deny(APPLY_STATE_MESSAGE)
    if path and tool != "Read" and is_cli_state(path, cwd):
        deny(CLI_STATE_MESSAGE)
    if headless():
        if tool == "Read":
            check_headless_read(path, cwd)
        else:
            check_headless_write(path, cwd)


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = None
    if not isinstance(payload, dict) or not isinstance(payload.get("tool_input") or {}, dict):
        if headless():  # fail closed when nobody is watching
            deny("the hook input could not be parsed.")
        return
    try:
        check_payload(payload)
    except SystemExit:
        raise
    except Exception:  # a crashing guard must not wave a call through
        if headless():
            deny("the guard could not check this call.")
        if payload.get("tool_name") == "Bash":
            ask("The safety hook could not check this command. Approve only if you expected it.")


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
        if path and is_secret_path(path):
            deny("searching inside secret files is not allowed: " + os.path.basename(path))
        if headless():
            check_headless_read(path, cwd)
    elif tool == "Bash":
        check_bash(_text(tool_input.get("command")), cwd)
    elif headless() and tool in {"WebFetch", "WebSearch"}:
        deny("headless runs do not browse the web; intel uses the landed CLI.")


if __name__ == "__main__":
    main()
