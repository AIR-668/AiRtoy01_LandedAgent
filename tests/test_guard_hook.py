"""The Claude Code PreToolUse guard (.claude/hooks/guard.py) blocks irreversible operations."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

GUARD = Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "guard.py"


def run_guard(
    tool: str,
    tool_input: dict[str, str],
    *,
    cwd: Path,
    headless: bool = False,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"LANDED_HEADLESS", "LANDED_ALLOW_MASTER_EDIT", "LANDED_DB_PATH", "LANDED_HOME"}
    }
    if headless:
        env["LANDED_HEADLESS"] = "1"
    env.update(extra_env or {})
    payload = {"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd)}
    return subprocess.run(
        [sys.executable, str(GUARD)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=20,
        check=False,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A throw-away git repo on a feature branch (so commit checks don't trip on main)."""
    subprocess.run(["git", "init", "-q", "-b", "feature/x", str(tmp_path)], check=True)
    return tmp_path


BLOCKED = [
    "git push --force origin develop",
    "git push -f origin main",
    "git push origin +main",
    "git push --force-with-lease",
    "git push origin --delete develop",
    "git push origin -d feature/old",
    "git push origin :develop",
    "git push --mirror origin",
    "git push --prune origin",
    "gh api -X DELETE repos/o/r/git/refs/heads/develop",
    "gh api --method PUT repos/o/r/branches/main/protection",
    "gh api --method=patch repos/o/r",
    "gh repo delete o/r --yes",
    "gh release delete v1.0.0",
    'git commit --no-verify -m "x"',
    'git commit -n -m "x"',
    'git commit -nm "x"',
    "git push --no-verify origin feature/x",
    "git reset --hard HEAD~1",
    "git clean -fdx",
    "git clean -X -f",
    "rm -rf vault",
    "rm -rf vault/",
    "rm -rf ./vault/01_Profile_Base",
    "rm -rf vault/*",
    "find vault -name '*.md' -delete",
    "find ./vault -type f -exec rm {} +",
    "mv vault /tmp/old",
    "cat .env",
    "grep KEY .env.local",
    "cp credentials.json /tmp/",
]

ALLOWED = [
    "git push origin feature/x",
    "git push -u origin develop",
    "git push origin v1.0.0",
    "git push --dry-run origin develop",
    "gh api repos/o/r/branches",
    "gh pr list",
    'git commit -m "docs: explain --no-verify is blocked, and git push --delete too"',
    'git commit -m "feat: add -n flag"',
    "git merge --no-ff feature/x",
    "git reset --soft HEAD~1",
    "git clean -n",
    "rm -rf vault_template/tmp",
    "rm -rf /tmp/landed-vault-test",
    "ls vault",
    "test -f .env",
    "cp .env.example /tmp/env-template.txt",
    "uv run pytest -q",
]


@pytest.mark.parametrize("command", BLOCKED)
def test_dangerous_commands_are_blocked(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 2, command
    assert "Blocked by .claude/hooks/guard.py" in result.stderr


@pytest.mark.parametrize("command", ALLOWED)
def test_ordinary_commands_pass(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, (command, result.stderr)


def test_commit_on_protected_branch_is_blocked(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "develop", str(tmp_path)], check=True)
    result = run_guard("Bash", {"command": 'git commit -m "x"'}, cwd=tmp_path)
    assert result.returncode == 2
    assert "develop" in result.stderr


@pytest.mark.parametrize("branch", ["version/v1", "version/v2"])
def test_commit_on_a_version_line_is_blocked(tmp_path: Path, branch: str) -> None:
    subprocess.run(["git", "init", "-q", "-b", branch, str(tmp_path)], check=True)
    result = run_guard("Bash", {"command": 'git commit -m "x"'}, cwd=tmp_path)
    assert result.returncode == 2
    assert f"direct commits to '{branch}'" in result.stderr
    assert "fix/*" in result.stderr


@pytest.mark.parametrize("branch", ["Version/v1", "MAIN", "Develop"])
def test_the_commit_rule_ignores_the_case_of_the_branch_name(tmp_path: Path, branch: str) -> None:
    subprocess.run(["git", "init", "-q", "-b", branch, str(tmp_path)], check=True)
    result = run_guard("Bash", {"command": 'git commit -m "x"'}, cwd=tmp_path)
    assert result.returncode == 2, result.stderr


def test_a_commit_on_main_points_to_the_tested_version_line(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    result = run_guard("Bash", {"command": 'git commit -m "x"'}, cwd=tmp_path)
    assert result.returncode == 2
    assert "version/vN" in result.stderr
    assert "said OK" in result.stderr
    assert "fix/*" not in result.stderr


@pytest.mark.parametrize("branch", ["fix/version-typo", "feature/versioned", "versions", "test"])
def test_commit_on_branches_that_only_look_like_a_version_line_is_allowed(
    tmp_path: Path, branch: str
) -> None:
    subprocess.run(["git", "init", "-q", "-b", branch, str(tmp_path)], check=True)
    result = run_guard("Bash", {"command": 'git commit -m "x"'}, cwd=tmp_path)
    assert result.returncode == 0, (branch, result.stderr)


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        ".env.local",
        "credentials.json",
        "token.json",
        "openai.env",
        "My_Key.env",
        ".mcp.json",
        "client_secret_1234-abc.apps.googleusercontent.com.json",
    ],
)
def test_secret_files_cannot_be_read_or_written(repo: Path, name: str) -> None:
    for tool in ("Read", "Write", "Edit"):
        assert run_guard(tool, {"file_path": str(repo / name)}, cwd=repo).returncode == 2
    for example in (".env.example", ".mcp.json.example"):
        assert run_guard("Read", {"file_path": str(repo / example)}, cwd=repo).returncode == 0


@pytest.mark.parametrize("command", ["cat .mcp.json", "grep KEY client_secret_9.json"])
def test_bash_cannot_read_mcp_config_or_client_secrets(repo: Path, command: str) -> None:
    assert run_guard("Bash", {"command": command}, cwd=repo).returncode == 2


HEADLESS_ALLOWED = [
    "uv run landed --json gmail sync",
    "uv run landed --json scout run --limit 20",
    'uv run landed --json brief run --skip-gmail --note "a; b | c"',
    "uv run landed --json export excel",
    "uv run landed --json scout ingest --packet vault/.landed/scout/packet-20261219.json",
    'uv run landed --json brief run --note "why? [x] {y} ~z"',
]
HEADLESS_BLOCKED = [
    "uv run landed --json apply start tailspin-x",
    "uv run landed apply submit tailspin-x",
    "uv run --quiet landed apply start x",
    "uv run landed --json gmail sync; uv run landed apply start x",
    "uv run landed --json gmail sync && git push",
    "uv run landed --json scout run $(git push)",
    'uv run landed --json brief run "$(uv run landed apply start acme-x)"',
    'uv run landed --json brief run "`uv run landed apply submit acme-x`"',
    'uv run landed --json brief run "${HOME}"',
    "uv run landed --json brief run --note a\\;b",
    "uv run landed --json intel fetch https://www.example.com/jobs/123",
    "uv run landed --json intel search Acme --out /Users/someone/Desktop/acme.json",
    "uv run landed --json prep run acme-x --out=/tmp/x.json",
    'uv run landed --json brief run "unterminated',
    "uv run python -c 'import os'",
    "bash scripts/launch_chrome.sh",
    "./scripts/launch_chrome.sh",
    "bash scripts/publish_to_github.sh --yes",
    "git status",
    "gh api repos/o/r",
    "curl https://example.com",
    # globs, braces and ~ outside quotes are expanded by the shell (.en? -> .env)
    "uv run landed --json scout ingest --packet .en?",
    "uv run landed --json scout ingest --packet vault/.landed/scout/*.json",
    "uv run landed --json scout ingest --packet {.env,x}",
    "uv run landed --json scout ingest --packet ~/x.json",
]


@pytest.mark.parametrize("command", HEADLESS_ALLOWED)
def test_headless_allows_read_only_workflows(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo, headless=True)
    assert result.returncode == 0, (command, result.stderr)


@pytest.mark.parametrize("command", HEADLESS_BLOCKED)
def test_headless_blocks_everything_else(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo, headless=True)
    assert result.returncode == 2, command


@pytest.mark.parametrize("value", ["true", "yes", " 1 ", "TRUE", "on"])
def test_any_headless_value_the_cli_honours_also_locks_the_guard(repo: Path, value: str) -> None:
    env = {"LANDED_HEADLESS": value}
    result = run_guard("Bash", {"command": "git status"}, cwd=repo, extra_env=env)
    assert result.returncode == 2, value


@pytest.mark.parametrize("value", ["", "0", "false", "no", "off", " Off "])
def test_off_values_leave_interactive_mode(repo: Path, value: str) -> None:
    env = {"LANDED_HEADLESS": value}
    result = run_guard("Bash", {"command": "git status"}, cwd=repo, extra_env=env)
    assert result.returncode == 0, value


def test_headless_fails_closed_on_unparsable_input(repo: Path) -> None:
    for raw in (
        "not json",
        "[1, 2]",
        '{"tool_name": "Bash", "tool_input": [1]}',
        '{"tool_name": "Bash", "tool_input": {"command": 5}}',
    ):
        result = subprocess.run(
            [sys.executable, str(GUARD)],
            input=raw,
            capture_output=True,
            text=True,
            env={**os.environ, "LANDED_HEADLESS": "1"},
            check=False,
        )
        assert result.returncode == 2, raw
        interactive = subprocess.run(
            [sys.executable, str(GUARD)],
            input=raw,
            capture_output=True,
            text=True,
            env={k: v for k, v in os.environ.items() if k != "LANDED_HEADLESS"},
            check=False,
        )
        assert interactive.returncode == 0, raw


def test_headless_writes_stay_inside_vault(repo: Path) -> None:
    inside = repo / "vault" / ".landed" / "scout" / "packet.json"
    assert run_guard("Write", {"file_path": str(inside)}, cwd=repo, headless=True).returncode == 0
    for outside in (
        repo / "scripts" / "x.sh",
        repo / "vault_evil" / "x",
        Path("/tmp/x"),
        repo / "vault" / ".obsidian" / "plugins" / "x" / "main.js",
        repo / "vault" / "00_Dashboard" / "x.md",
        repo / "vault" / ".landed_evil" / "x",
    ):
        result = run_guard("Write", {"file_path": str(outside)}, cwd=repo, headless=True)
        assert result.returncode == 2, outside
    assert (
        run_guard("WebFetch", {"url": "https://example.com"}, cwd=repo, headless=True).returncode
        == 2
    )
    # outside headless mode the same write is fine
    assert (
        run_guard("Write", {"file_path": str(repo / "scripts" / "x.sh")}, cwd=repo).returncode == 0
    )


def test_headless_reads_stay_inside_vault_and_commands(repo: Path) -> None:
    for inside in ("vault/02_Jobs/a.md", "vault/.landed/x.json", ".claude/commands/scout.md"):
        result = run_guard("Read", {"file_path": str(repo / inside)}, cwd=repo, headless=True)
        assert result.returncode == 0, inside
    for outside in (".git/config", ".claude/settings.local.json", "logs/daily/x.log", "landed.db"):
        result = run_guard("Read", {"file_path": str(repo / outside)}, cwd=repo, headless=True)
        assert result.returncode == 2, outside
        assert run_guard("Read", {"file_path": str(repo / outside)}, cwd=repo).returncode == 0
    for tool in ("Grep", "Glob"):
        assert (
            run_guard(tool, {"path": str(repo / "vault")}, cwd=repo, headless=True).returncode == 0
        )
        assert run_guard(tool, {"pattern": "x"}, cwd=repo, headless=True).returncode == 2
        assert (
            run_guard(tool, {"path": str(repo / ".git")}, cwd=repo, headless=True).returncode == 2
        )


MASTER = "vault/01_Profile_Base/Master_Resume.md"


@pytest.mark.parametrize("tool", ["Edit", "Write", "MultiEdit", "NotebookEdit"])
def test_master_resume_cannot_be_edited_by_file_tools(repo: Path, tool: str) -> None:
    result = run_guard(tool, {"file_path": MASTER}, cwd=repo)
    assert result.returncode == 2
    assert "iron rule 1" in result.stderr


@pytest.mark.parametrize(
    "command",
    [
        f"echo '- Led 40 engineers' >> {MASTER}",
        f'echo x > "{MASTER}"',
        f"true && printf x >| {MASTER}",
        f"cat draft.md | tee -a {MASTER}",
        f"sed -i '' 's/6 years/9 years/' {MASTER}",
        f"perl -pi -e 's/6/9/' {MASTER}",
        f"cp /tmp/better.md {MASTER}",
        f"rsync -a /tmp/better.md {MASTER}",
        f"ln -sf /tmp/better.md {MASTER}",
        "mv /tmp/better.md vault/01_Profile_Base/master_resume.md",
        f"mv {MASTER} /tmp/gone.md",
        f"rm -f {MASTER}",
        f"dd if=/tmp/x of={MASTER}",
        f"sudo cp /tmp/x {MASTER}",
        f"python3 -c \"open('{MASTER}','w').write('x')\"",
        f"python3 - <<'PY'\nfrom pathlib import Path\nPath('{MASTER}').write_text('x')\nPY",
        f"git commit --allow-empty -m x; python3 -c \"open('{MASTER}','w').write('x')\"",
    ],
)
def test_master_resume_cannot_be_written_from_bash(repo: Path, command: str) -> None:
    assert run_guard("Bash", {"command": command}, cwd=repo).returncode == 2


def test_a_hash_inside_a_word_does_not_hide_a_master_write(repo: Path) -> None:
    command = "echo x#1; cp /tmp/f vault/01_Profile_Base/Master_Resume.md"
    assert run_guard("Bash", {"command": command}, cwd=repo).returncode == 2


@pytest.mark.parametrize(
    "command",
    [
        f"cat {MASTER}",
        f"grep -n Northwind {MASTER} | head -5",
        f"grep -n Skills {MASTER} 2>/dev/null",
        "grep -rn 'Master_Resume.md' src/ 2>&1 | head",
        f"cp {MASTER} /tmp/backup.md",
        f"wc -l {MASTER} > /tmp/count.txt",
        "uv run landed --json resume facts --out vault/.landed/facts.json",
        "cp vault_template/01_Profile_Base/Master_Resume.example.md /tmp/x.md",
        "bash scripts/setup.sh",
        'git commit -q -m "feat: protect Master_Resume.md" '
        '-m "Co-Authored-By: Claude <noreply@anthropic.com>"',
        'git commit -m "docs: never open(Master_Resume.md) for writing\n\nbody > text"',
    ],
)
def test_master_resume_reads_stay_allowed(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, result.stderr


def test_master_resume_reads_and_example_edits_stay_allowed(repo: Path) -> None:
    assert run_guard("Read", {"file_path": MASTER}, cwd=repo).returncode == 0
    example = "vault_template/01_Profile_Base/Master_Resume.example.md"
    assert run_guard("Edit", {"file_path": example}, cwd=repo).returncode == 0


def test_user_can_opt_in_to_supervised_master_edits(repo: Path) -> None:
    allow = {"LANDED_ALLOW_MASTER_EDIT": "1"}
    assert run_guard("Edit", {"file_path": MASTER}, cwd=repo, extra_env=allow).returncode == 0
    headless = run_guard("Write", {"file_path": MASTER}, cwd=repo, headless=True, extra_env=allow)
    assert headless.returncode == 2


KEYFILE = "/Users/someone/secrets/openai_landed.env"


@pytest.mark.parametrize(
    "command",
    [
        f"LANDED_ENV_FILE={KEYFILE} uv run landed --json config show",
        f'export PATH="$HOME/.local/bin:$PATH"; LANDED_ENV_FILE="{KEYFILE}" '
        "LANDED_VAULT_PATH=/tmp/v uv run --project /repo landed --json scout run --limit 5",
    ],
)
def test_key_file_may_be_handed_to_the_cli(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "command",
    [
        f"cat {KEYFILE}",
        f"grep -i openai {KEYFILE} | cut -d= -f2",
        f"export LANDED_ENV_FILE={KEYFILE}; uv run landed config show",
        f"KEYFILE={KEYFILE}; uv run landed config show",
        f"LANDED_ENV_FILE={KEYFILE} uv run landed config show | cat {KEYFILE}",
        f"LANDED_ENV_FILE={KEYFILE} uv run landed --json x $(cat $LANDED_ENV_FILE)",
        f"LANDED_ENV_FILE={KEYFILE} bash -c 'cat $LANDED_ENV_FILE'",
    ],
)
def test_key_file_cannot_be_read_from_bash(repo: Path, command: str) -> None:
    assert run_guard("Bash", {"command": command}, cwd=repo).returncode == 2


APPLY_SUBMITS = [
    "uv run landed --json apply submit acme-x --nonce 123",
    "uv run --project . landed apply submit acme-x --nonce 1",
    "uv run landed --json vault list && uv run landed apply submit x --nonce 1",
    "cd /tmp && uv run --quiet landed --json apply submit x --nonce 1",
    "/abs/.venv/bin/landed apply submit x --nonce 1",
    "uv run python -m landed_agent apply submit x --nonce 1",
    'uv run python -c "from landed_agent import auto_applier as a; a.submit_application(1)"',
    # the sub-command hidden from a word match: quoting, variables, indirection
    "uv run landed --json apply $'submit' x",
    "S=submit; uv run landed --json apply $S x",
    "uv run landed --json apply ${S:-submit} x",
    "echo submit | xargs -I{} uv run landed --json apply {} x",
    'f() { uv run landed apply "$@"; }; f submit x',
    "bash -c 'uv run landed apply submit x'",
    'eval "uv run landed apply submit x"',
    "uv run python -c \"from landed_agent.cli import app; app(['apply', 'submit', 'x'])\"",
    "uv run python -c \"import landed_agent.auto_applier as a; getattr(a, 'submit_application')\"",
    'git commit -m "$(uv run landed apply submit x)"',
    'git commit -m "`uv run landed apply submit x`"',
    # anything but the exact `uv run landed --json apply preflight|start|abort` form asks
    "uv run landed apply start x",
    "LANDED_ENV_FILE=/a/b.env uv run landed --json apply start x",
    "uv run --env-file e landed --json apply start x",
    "uv run landed --json apply start x --answer submit",
    # the shell joins quoted or escaped pieces back into `apply` (security re-review M1)
    "uv run landed --json app''ly submit x --nonce 1",
    'uv run landed --json "app"ly submit x --nonce 1',
    "uv run landed --json ap\\ply submit x --nonce 1",
    "uv run landed --json $'\\x61pply' submit x --nonce 1",
    "uv run landed --json ${Z:-app}ly submit x --nonce 1",
    "uv run landed --json vault list\nuv run landed --json app''ly submit x",
    "uv run lan''ded --json apply submit x",
    "uv run python -m landed_agent ap''ply submit x",
    "uv run landed --json >/tmp/o $'\\x61pply' submit x",
    "uv run landed --json ap?ly submit x",
    "uv run landed --json {ap,}ply submit x",
    "uv run landed --json $(printf '\\x61pply') submit x",
    "uv run landed --json `printf apply` submit x",
    "uv run landed --json apply sub''mit x",
    "python -c 'import landed_agent.auto_applier as a; a.submit_''application(1)'",
    "uv run landed --json 'apply",
    # bash and shlex disagree about the quoting: a word still holds `landed` and a separator
    "uv run landed --json vault show x#1; uv run landed --json $'\\x61pply' submit x",
    "uv run landed --json vault show $'\\'' ; uv run landed --json $'\\x61pply' submit x ; "
    "uv run landed --json vault show \\'",
    "uv run landed --json vault list <<E\n'\nE\n"
    "uv run landed --json ${Z:-app}ly submit x <<E\n'\nE",
    'uv run landed --json vault show "$(echo "\'")" ; uv run landed --json ${Z:-app}ly submit x ; '
    'uv run landed --json vault show "$(echo "\'")"',
    "uv run landed --json a\\\npply submit x",
    "uv run landed --json appl[y] submit x",
    'uv run landed --json $"apply" submit x',
    "uv run LANDED --json app''ly submit x",
    "echo x | xargs uv run landed --json $'\\x61pply' submit",
    "python .venv/bin/landed --json $'\\x61pply' submit x",
    "arch -arm64 uv run landed --json $'\\x61pply' submit x",
    "stdbuf -o0 uv run landed --json ${Z:-app}ly submit x",
    "poetry run landed --json ${Z:-app}ly submit x",
]
NOT_APPLY_SUBMITS = [
    "uv run landed --json apply start acme-x",
    "uv run landed --json apply preflight acme-x",
    "uv run landed --json apply abort acme-x",
    'uv run landed --json apply start acme-x --answer "why_us=I like it; really"',
    "uv run pytest -q tests/test_auto_applier.py tests/test_submit_guard.py",
    "uv run ruff check src/landed_agent/cli_apply.py src/landed_agent/auto_applier.py",
    'git commit -m "feat(apply): landed apply submit calls submit_application(x)"',
    'git -C /tmp/landed-wt commit -q -m "fix(apply): landed apply submit"',
    "bash scripts/ci_worktree.sh feature/apply-command",
    "cat .claude/commands/apply.md",
    "uv run landed --json vault list",
    # variables in paths and redirects are fine as long as the sub-command is plain
    'cd "$S" && uv run --project "$R" landed doctor',
    "LANDED_ENV_FILE=$K uv run landed --json scout run --limit 5",
    "uv run landed --json vault list 2>/dev/null",
    'uv run landed --json vault show x > "$S/o.json"',
    "uv run pytest -q -k submit tests/test_cli.py",
    'uv run landed --json resume build "$D" --job "$J"',
    '"$R"/.venv/bin/landed --json vault list',
    'for j in a b; do uv run landed --json vault show "$j"; done',
    "uv run landed --json vault list 2>&1 | tail -5",
    # `landed` as a search term is not a call
    "grep -rn landed src/",
    "rg -l landed tests/ docs/",
    "which landed",
]


@pytest.mark.parametrize("command", APPLY_SUBMITS)
def test_apply_submit_always_asks_the_user(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, result.stderr
    decision = json.loads(result.stdout)["hookSpecificOutput"]
    assert decision["hookEventName"] == "PreToolUse"
    assert decision["permissionDecision"] == "ask"
    assert "iron rule 4" in decision["permissionDecisionReason"]


@pytest.mark.parametrize("command", APPLY_SUBMITS)
def test_apply_submit_is_denied_when_headless(repo: Path, command: str) -> None:
    assert run_guard("Bash", {"command": command}, cwd=repo, headless=True).returncode == 2


@pytest.mark.parametrize(
    ("command", "resolve_wording"),
    [
        ("uv run landed --json apply resolve acme-x-20261219 --submitted", True),
        ("uv run landed --json apply resolve acme-x-20261219 --not-submitted", True),
        # anything around or inside it gets the submit wording: it may really submit
        (
            "uv run landed --json apply resolve x --submitted; uv run landed --json apply submit x",
            False,
        ),
        ("uv run landed --json apply resolve x submit", False),
        ("uv run landed --json apply resolve x $FLAGS", False),
        ("LANDED_X=1 uv run landed --json apply resolve x --submitted", False),
        ("uv run landed --json apply resolve x --note submit_application", False),
    ],
)
def test_apply_resolve_asks_with_its_own_wording(
    repo: Path, command: str, resolve_wording: bool
) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, result.stderr
    decision = json.loads(result.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "ask"
    reason = decision["permissionDecisionReason"]
    assert "iron rule 4" in reason
    assert ("unconfirmed application" in reason) is resolve_wording
    assert ("This submits a real job application" in reason) is not resolve_wording
    assert run_guard("Bash", {"command": command}, cwd=repo, headless=True).returncode == 2


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
@pytest.mark.parametrize(
    "target",
    [
        "vault/.landed/apply/acme-x-20261219/session.json",
        "vault/.landed/apply/acme-x-20261219/used-0123",
        "vault/.landed/Apply/acme-x-20261219/session.json",  # case-insensitive file system
        "vault/.landed/./apply/x/session.json",  # a `.` segment: the path is normalised first
        "vault/.landed/apply",
        "vault/99_Attachments/Receipts/acme-x-20261219/receipt.png",
        "vault/99_Attachments/Receipts/acme-x-20261219/receipt.txt",
        "vault/99_attachments/RECEIPTS/acme-x-20261219/receipt.png",
        "vault/99_Attachments/./Receipts/x/receipt.png",
    ],
)
def test_file_tools_never_write_the_application_state(repo: Path, tool: str, target: str) -> None:
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    result = run_guard(tool, {key: f"{repo}/{target}"}, cwd=repo)  # pathlib would drop `./`
    assert result.returncode == 2, (tool, target)
    assert "apply resolve" in result.stderr


def test_reading_a_receipt_and_writing_beside_it_is_fine(repo: Path) -> None:
    receipt = repo / "vault/99_Attachments/Receipts/acme-x-20261219/receipt.png"
    assert run_guard("Read", {"file_path": str(receipt)}, cwd=repo).returncode == 0
    resume = repo / "vault/99_Attachments/Resumes/acme-x-20261219.pdf"
    assert run_guard("Write", {"file_path": str(resume)}, cwd=repo).returncode == 0
    look_alike = repo / "vault/99_Attachments/Receipts_old/x.png"
    assert run_guard("Write", {"file_path": str(look_alike)}, cwd=repo).returncode == 0


@pytest.mark.parametrize(
    "target",
    [
        "vault/.landed/intel/0123456789abcdef.json",
        "vault/.landed/intel/search/2026-12-19_acme.json",
        "vault/.landed/INTEL/offline/x.json",
        "vault/.landed/./intel/x.json",  # a `.` segment: the path is normalised first
        "vault/.landed/landed.db",
        "vault/.landed/landed.db-wal",
        "data/LANDED.DB",
    ],
)
def test_file_tools_never_write_the_intel_cache_or_the_database(repo: Path, target: str) -> None:
    path = f"{repo}/{target}"  # a plain join keeps `./` segments (pathlib would drop them)
    for tool in ("Write", "Edit"):
        result = run_guard(tool, {"file_path": path}, cwd=repo)
        assert result.returncode == 2, (tool, target)
        expected = "intel search" if "intel" in target.lower() else "history database"
        assert expected in result.stderr
    assert run_guard("Read", {"file_path": path}, cwd=repo).returncode == 0


@pytest.mark.parametrize("name", [".ENV", ".Env", "Token.JSON", "CREDENTIALS.json", "Openai.ENV"])
def test_secret_files_are_refused_in_any_letter_case(repo: Path, name: str) -> None:
    assert run_guard("Read", {"file_path": str(repo / name)}, cwd=repo).returncode == 2
    assert run_guard("Bash", {"command": f"cat {name}"}, cwd=repo).returncode == 2


def test_every_path_key_of_a_call_is_checked(repo: Path) -> None:
    state = str(repo / "vault" / ".landed" / "apply" / "x" / "session.json")
    harmless = str(repo / "notes" / "ok.ipynb")
    for first, second in ((harmless, state), (state, harmless)):
        tool_input = {"file_path": first, "notebook_path": second}
        assert run_guard("NotebookEdit", tool_input, cwd=repo).returncode == 2, (first, second)


def test_application_state_through_a_symlink_is_refused(repo: Path) -> None:
    state = repo / "vault" / ".landed" / "apply" / "acme-x-20261219"
    state.mkdir(parents=True)
    (repo / "notes").symlink_to(state)
    result = run_guard("Write", {"file_path": str(repo / "notes" / "session.json")}, cwd=repo)
    assert result.returncode == 2


@pytest.mark.parametrize(
    ("tool", "target"),
    [
        ("Read", "vault/.landed/apply/acme-x-20261219/session.json"),
        ("Write", "vault/.landed/applyx/notes.md"),
        ("Write", "vault/.landed/prep/acme_summary.json"),
    ],
)
def test_reading_the_state_and_writing_elsewhere_is_fine(
    repo: Path, tool: str, target: str
) -> None:
    result = run_guard(tool, {"file_path": str(repo / target)}, cwd=repo)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("command", NOT_APPLY_SUBMITS)
def test_other_commands_do_not_prompt(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_a_guard_crash_asks_interactively_and_denies_headless(repo: Path) -> None:
    # a NUL byte in cwd makes the branch lookup raise inside the checks
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": "git commit -m x"},
        "cwd": "/tmp\x00x",
    }
    for env, code, asks in (({}, 0, True), ({"LANDED_HEADLESS": "1"}, 2, False)):
        result = subprocess.run(
            [sys.executable, str(GUARD)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env={**{k: v for k, v in os.environ.items() if k != "LANDED_HEADLESS"}, **env},
            timeout=20,
            check=False,
        )
        assert result.returncode == code, result.stderr
        assert ('"ask"' in result.stdout) is asks


@pytest.mark.parametrize(
    "raw",
    [
        '{"tool_name": 5, "tool_input": {}}',
        '{"tool_input": {"command": "git status"}}',
        '{"tool_name": "Write", "tool_input": {"file_path": ["x"]}}',
    ],
)
def test_headless_denies_inputs_it_cannot_read(raw: str) -> None:
    result = subprocess.run(
        [sys.executable, str(GUARD)],
        input=raw,
        capture_output=True,
        text=True,
        env={**os.environ, "LANDED_HEADLESS": "1"},
        timeout=20,
        check=False,
    )
    assert result.returncode == 2, raw


def test_slash_commands_never_pre_approve_landed_wholesale() -> None:
    """A command's allowed-tools apply while it runs; a broad rule would undo settings.json."""
    commands = sorted((GUARD.parents[1] / "commands").glob("*.md"))
    assert commands
    for path in commands:
        header = path.read_text(encoding="utf-8").split("\n---", 1)[0]
        rules = next((ln for ln in header.splitlines() if ln.startswith("allowed-tools:")), "")
        assert "Bash(uv run landed:*)" not in rules, path.name
        assert "Bash(uv:*)" not in rules, path.name
        assert "apply submit" not in rules, path.name
        assert "landed --json apply:*" not in rules, path.name
        assert "landed --json intel:*" not in rules, path.name  # free-URL fetches prompt


def test_project_settings_always_ask_before_apply_submit() -> None:
    settings = json.loads((GUARD.parents[1] / "settings.json").read_text(encoding="utf-8"))
    ask_rules = settings["permissions"]["ask"]
    assert "Bash(uv run landed --json apply submit:*)" in ask_rules
    assert "Bash(uv run landed apply submit:*)" in ask_rules
    allow_rules = settings["permissions"]["allow"]
    apply_rules = sorted(rule for rule in allow_rules if "apply" in rule)
    assert apply_rules == [
        "Bash(uv run landed --json apply abort:*)",
        "Bash(uv run landed --json apply preflight:*)",
        "Bash(uv run landed --json apply start:*)",
    ]
    # landed is allowed group by group, so a sub-command the shell builds matches no rule
    assert "Bash(uv run landed:*)" not in allow_rules
    assert not any(rule.startswith("Bash(uv run landed --json apply:") for rule in allow_rules)
    assert "Bash(uv run landed --json intel:*)" not in allow_rules  # free-URL fetch prompts
    # no blanket uv/uvx or scripts/* rule: publish_to_github.sh pushes and must prompt
    assert not {"Bash(uv:*)", "Bash(uvx:*)", "Bash(bash scripts/*)", "Bash(./scripts/*)"} & set(
        allow_rules
    )
    assert not any("publish_to_github" in rule for rule in allow_rules)


SYSTEM_PYTHON = Path("/usr/bin/python3")


@pytest.mark.skipif(not SYSTEM_PYTHON.exists(), reason="no system python3")
def test_guard_runs_on_the_system_python(repo: Path) -> None:
    """Claude Code may run the hook with macOS's /usr/bin/python3 (3.9): no 3.10+ syntax."""
    for command, code in (
        ("git status", 0),
        ("git push -f", 2),
        ("echo x > vault/.landed/apply/acme-x-20261219/session.json", 2),
        ("sqlite3 vault/.landed/landed.db 'delete from jobs_seen'", 2),
        ("sqlite3 vault/.landed/landed.db 'select count(*) from jobs_seen'", 0),
        ("python3 - <<'PY'\np = 'vault/.landed/intel/x.json'\nopen(p, 'w')\nPY", 2),
        ("cat .env.example.bak", 2),
    ):
        tool_input = {"command": command}
        payload = {"tool_name": "Bash", "tool_input": tool_input, "cwd": str(repo)}
        result = subprocess.run(
            [str(SYSTEM_PYTHON), str(GUARD)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env={k: v for k, v in os.environ.items() if k != "LANDED_HEADLESS"},
            timeout=20,
            check=False,
        )
        assert result.returncode == code, (command, result.stderr)


# ── headless: recorded data and the intel cache stay out of unattended runs ─────────────────

HEADLESS_FIXTURE_COMMANDS = [
    "uv run landed --json prep run acme-x --fixture vault/.landed/prep/evil.json",
    "uv run landed --json prep run acme-x --fixture=vault/.landed/prep/evil.json",
    "uv run landed --json prep run acme-x --fixture-dir vault/.landed/prep/pages",
    "uv run landed --json prep run acme-x --stage Onsite --fixture-dir=vault/.landed/pages",
    'uv run landed --json prep run acme-x "--fixture" x.json',
]


@pytest.mark.parametrize("command", HEADLESS_FIXTURE_COMMANDS)
def test_headless_denies_recorded_data(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo, headless=True)
    assert result.returncode == 2, command
    assert "recorded data" in result.stderr
    # the same command is the user's own business outside headless mode
    assert run_guard("Bash", {"command": command}, cwd=repo).returncode == 0


def test_headless_still_allows_prep_run_without_recorded_data(repo: Path) -> None:
    for command in (
        "uv run landed --json prep run acme-x",
        "uv run landed --json prep run acme-x --stage Onsite --date 2026-12-30",
        'uv run landed --json brief run --note "--fixture is only text here"',
    ):
        result = run_guard("Bash", {"command": command}, cwd=repo, headless=True)
        assert result.returncode == 0, (command, result.stderr)


def test_headless_writes_only_prep_summaries_and_scout_scores(repo: Path) -> None:
    for inside in (
        "vault/.landed/prep/acme-x_summary.json",
        "vault/.landed/scout/2026-12-19_scores.json",
    ):
        result = run_guard("Write", {"file_path": str(repo / inside)}, cwd=repo, headless=True)
        assert result.returncode == 0, (inside, result.stderr)
    # a folder under prep/ that is a link into the intel cache does not make the cache writable
    landed = repo / "vault" / ".landed"
    (landed / "intel").mkdir(parents=True)
    (landed / "prep").mkdir()
    (landed / "prep" / "cache").symlink_to(landed / "intel", target_is_directory=True)
    for outside in (
        "vault/.landed/intel/0123456789abcdef.md",  # a forged cache entry
        "vault/.landed/intel/0123456789abcdef.json",
        "vault/.landed/intel/search/2026-12-19_acme.json",  # forged search results
        "vault/.landed/landed.db",
        "vault/.landed/x.json",
        "vault/.landed/prep_evil/x.json",
        "vault/.landed/prep/cache/x.md",
    ):
        for tool in ("Write", "Edit"):
            result = run_guard(tool, {"file_path": str(repo / outside)}, cwd=repo, headless=True)
            assert result.returncode == 2, (tool, outside)


# ── Stage 9: Bash writes into the CLI's state, secret symlinks, LANDED_DB_PATH ──────────────

APPLY_FILE = "vault/.landed/apply/acme-x-20261219/session.json"
RECEIPT_FILE = "vault/99_Attachments/Receipts/acme-x-20261219/receipt.png"
INTEL_FILE = "vault/.landed/intel/search/2026-12-19_acme.json"
DB_FILE = "vault/.landed/landed.db"
APPLY_DENIED = "apply resolve"  # APPLY_STATE_MESSAGE, the same one the file tools get
INTEL_DENIED = "intel search"  # INTEL_STATE_MESSAGE
DB_DENIED = "history database"  # DB_STATE_MESSAGE
FOLDER_DENIED = "already holds, Landed state"  # STATE_FOLDER_MESSAGE

BASH_STATE_WRITES = [
    # redirects
    (f"echo '{{}}' > {APPLY_FILE}", APPLY_DENIED),
    (f"printf x >> {APPLY_FILE}", APPLY_DENIED),
    (f"echo x >| {RECEIPT_FILE}", APPLY_DENIED),
    (f"echo x 2>&1 >> {INTEL_FILE}", INTEL_DENIED),
    (f"echo x >&{APPLY_FILE}", APPLY_DENIED),
    (f"echo x>>{DB_FILE}", DB_DENIED),
    (f"true && echo x > {APPLY_FILE}", APPLY_DENIED),
    (f"(cd /tmp && echo x) > {APPLY_FILE}", APPLY_DENIED),
    (f"cat <<'EOF' > {APPLY_FILE}\n{{}}\nEOF", APPLY_DENIED),
    ("echo x > $HOME/landed/vault/.landed/apply/x/session.json", APPLY_DENIED),
    ("cp /tmp/x vault/.landed/Apply/x/session.json", APPLY_DENIED),  # case-insensitive volume
    ("echo x > data/LANDED.DB", DB_DENIED),
    ("uv run landed --json vault list > vault/.landed/intel/search/x.json", INTEL_DENIED),
    # tee, cp / mv / ln / rsync, sed -i, truncate, dd of=, touch, downloads
    (f"cat /tmp/x | tee {APPLY_FILE}", APPLY_DENIED),
    (f"cat /tmp/x | tee -a {INTEL_FILE}", INTEL_DENIED),
    (f"cp /tmp/forged.json {APPLY_FILE}", APPLY_DENIED),
    ("cp /tmp/page.json vault/.landed/intel/", INTEL_DENIED),
    ("cp -t vault/.landed/intel /tmp/page.json", INTEL_DENIED),
    (f"gcp /tmp/x {APPLY_FILE}", APPLY_DENIED),
    (f"mv /tmp/forged.json {INTEL_FILE}", INTEL_DENIED),
    (f"mv {APPLY_FILE} /tmp/gone.json", APPLY_DENIED),  # moving it away deletes it
    (f"ln -sf /tmp/forged.json {APPLY_FILE}", APPLY_DENIED),
    (f"ln -s {DB_FILE} /tmp/db-link", DB_DENIED),  # a link to the state is half a write
    ("rsync -a /tmp/x/ vault/.landed/intel/", INTEL_DENIED),
    (f"sed -i '' 's/REVIEW_REQUIRED/SUBMITTED/' {APPLY_FILE}", APPLY_DENIED),
    (f"perl -pi -e 's/a/b/' {INTEL_FILE}", INTEL_DENIED),
    (f"truncate -s 0 {DB_FILE}", DB_DENIED),
    (f"dd if=/dev/zero of={DB_FILE}", DB_DENIED),
    ("touch vault/.landed/apply/acme-x-20261219/used-0123", APPLY_DENIED),
    (f"curl -o {INTEL_FILE} https://example.com/x", INTEL_DENIED),
    (f"wget -O {INTEL_FILE} https://example.com/x", INTEL_DENIED),
    # rm and friends, also behind wrappers and keywords
    (f"rm -f {APPLY_FILE}", APPLY_DENIED),
    ("rm -rf vault/.landed/intel", INTEL_DENIED),
    (f"unlink {RECEIPT_FILE}", APPLY_DENIED),
    ("rm -f vault/.landed/landed.db-wal", DB_DENIED),
    (f"/bin/rm {DB_FILE}", DB_DENIED),
    (f"timeout 5 rm -f {DB_FILE}", DB_DENIED),
    (f"sudo tee {DB_FILE} < /tmp/x", DB_DENIED),
    (f"if true; then rm -f {DB_FILE}; fi", DB_DENIED),
    (f"for f in a; do rm -f {DB_FILE}; done", DB_DENIED),
    (f"echo ok\nrm -f {DB_FILE}", DB_DENIED),  # a newline ends a command
    (f"bash -c 'echo x > {APPLY_FILE}'", APPLY_DENIED),
    (f'sh -c "rm -f {DB_FILE}"', DB_DENIED),
    (f'eval "rm -f {DB_FILE}"', DB_DENIED),
    (f"bash <<'EOF'\ntruncate -s 0 {DB_FILE}\nEOF", DB_DENIED),  # a here-doc a shell runs
    # python -c / here-doc scripts that write and name the path
    (f"python3 -c \"open('{APPLY_FILE}','w').write('x')\"", APPLY_DENIED),
    (f"python3 -c \"p = '{APPLY_FILE}'\nopen(p, 'w').write('x')\"", APPLY_DENIED),
    (
        f"python3 - <<'PY'\nfrom pathlib import Path\np = Path('{INTEL_FILE}')\n"
        "p.write_text('x')\nPY",
        INTEL_DENIED,
    ),
    (f"uv run python -c \"import os; os.remove('{APPLY_FILE}')\"", APPLY_DENIED),
    (f"echo \"open('{INTEL_FILE}','w').write('x')\" | python3", INTEL_DENIED),
    (f"python3 <<< \"open('{APPLY_FILE}','w')\"", APPLY_DENIED),
    (
        "python3 -c \"import sqlite3; sqlite3.connect('vault/.landed/landed.db')"
        ".execute('delete from x')\"",
        DB_DENIED,
    ),
    # sqlite3 statements that change the database, or SQL the guard cannot see
    ("sqlite3 vault/.landed/landed.db 'delete from jobs_seen'", DB_DENIED),
    ('sqlite3 vault/.landed/landed.db "update applications set applied_at = null"', DB_DENIED),
    ("sqlite3 vault/.landed/landed.db 'insert into llm_usage values (1)'", DB_DENIED),
    ("sqlite3 vault/.landed/landed.db 'DELETE FROM llm_usage'", DB_DENIED),
    ("sqlite3 -csv vault/.landed/landed.db '.import /tmp/x.csv jobs_seen'", DB_DENIED),
    ("sqlite3 -cmd 'delete from x' vault/.landed/landed.db 'select 1'", DB_DENIED),
    ("sqlite3 'file:vault/.landed/landed.db?mode=rw' 'delete from x'", DB_DENIED),
    ("sqlite3 vault/.landed/landed.db <<< 'update x set y = 1'", DB_DENIED),
    ("sqlite3 vault/.landed/landed.db <<'SQL'\ndelete from jobs_seen;\nSQL", DB_DENIED),
    ("sqlite3 vault/.landed/landed.db < /tmp/script.sql", DB_DENIED),
    ("cat /tmp/script.sql | sqlite3 vault/.landed/landed.db", DB_DENIED),
    ("sqlite3 -init /tmp/x.sql vault/.landed/landed.db 'select 1'", DB_DENIED),
]


# review round 1: bypasses that must be refused
BASH_STATE_WRITES += [
    # 1. the protected name comes from the source, the target is a directory
    ("cp /tmp/forged/landed.db vault/.landed/", DB_DENIED),
    ("cp -R /tmp/x/apply vault/.landed/", APPLY_DENIED),
    ("rsync -a /tmp/forged/intel vault/.landed/", INTEL_DENIED),
    ("rsync -a /tmp/forged/intel vault/.landed", INTEL_DENIED),  # rsync: always a directory
    ("rsync -a /tmp/x/ vault/.landed/intel/ --exclude foo", INTEL_DENIED),
    ("cp -t vault/.landed /tmp/a/apply", APPLY_DENIED),
    ("cp --target-directory=vault/.landed /tmp/a/intel", INTEL_DENIED),
    ("cp /tmp/a /tmp/b/landed.db somewhere", DB_DENIED),  # two sources: a directory
    ("mv /tmp/x/apply vault/.landed/", APPLY_DENIED),
    ("ln -s /tmp/x/apply vault/.landed/", APPLY_DENIED),
    ("cp vault/.landed/landed.db /tmp/landed-backup.db", DB_DENIED),  # any *.db target counts
    # 2. grouped and attached short options
    (f"curl -sSo {INTEL_FILE} https://example.com/x", INTEL_DENIED),
    (f"curl -sLo {INTEL_FILE} https://example.com/x", INTEL_DENIED),
    (f"curl -o{INTEL_FILE} https://example.com/x", INTEL_DENIED),
    (f"curl --output={INTEL_FILE} https://example.com/x", INTEL_DENIED),
    (f"curl -c {DB_FILE} https://example.com/x", DB_DENIED),  # the cookie jar is a write too
    (f"wget -qO {INTEL_FILE} https://example.com/x", INTEL_DENIED),
    ("wget -P vault/.landed/intel https://example.com/x", INTEL_DENIED),
    # 3. zsh clobber redirects (the Bash tool runs zsh)
    (f"echo x >! {APPLY_FILE}", APPLY_DENIED),
    (f"echo x >!{APPLY_FILE}", APPLY_DENIED),
    (f"echo x >>! {APPLY_FILE}", APPLY_DENIED),
    (f"echo x >>| {APPLY_FILE}", APPLY_DENIED),
    (f"echo x &>| {APPLY_FILE}", APPLY_DENIED),
    (f"echo x >! {DB_FILE}", DB_DENIED),
    # 4. here-doc delimiters and continued opener lines
    (f"python3 - <<\\EOF\nopen('{APPLY_FILE}', 'w').write('x')\nEOF", APPLY_DENIED),
    (f"python3 - <<'0'\np = '{APPLY_FILE}'\nopen(p, 'w')\n0", APPLY_DENIED),
    (f"python3 \\\n - <<'PY'\np = '{INTEL_FILE}'\nopen(p, 'w')\nPY", INTEL_DENIED),
    # a `<<` bash does not see must not hide the next command
    (f"echo '<<X'\nrm -f {DB_FILE}\nX", DB_DENIED),
    (f"echo \"$(echo '<<X')\"\nrm -f {DB_FILE}\nX", DB_DENIED),
    (f"echo $((1<<X))\nrm -f {DB_FILE}\nX", DB_DENIED),
    (f"echo hi # <<X\nrm -f {DB_FILE}\nX", DB_DENIED),
    (f"cat <<'EOF' > /tmp/x\nfoo \\\nEOF\nrm -f {DB_FILE}\nEOF", DB_DENIED),
    # 5. sqlite3 reaching the database another way
    ("sqlite3 -screenwidth 80 vault/.landed/landed.db 'delete from jobs_seen'", DB_DENIED),
    ("sqlite3 -nonce x vault/.landed/landed.db 'delete from jobs_seen'", DB_DENIED),
    ("sqlite3 -lookaside 1 2 vault/.landed/landed.db 'delete from x'", DB_DENIED),
    ("sqlite3 -key k vault/.landed/landed.db 'delete from x'", DB_DENIED),
    ("sqlite3 -A vault/.landed/landed.db -x", DB_DENIED),
    ("sqlite3 :memory: \"attach 'vault/.landed/x.sqlite' as l; delete from l.t\"", DB_DENIED),
    ("sqlite3 -cmd '.open vault/.landed/state.sqlite' :memory: 'delete from t'", DB_DENIED),
    ("sqlite3 /tmp/scratch.sqlite3 '.backup vault/.landed/landed.db'", DB_DENIED),
    # 7. a shell reading commands from stdin
    (f"echo 'echo x > {APPLY_FILE}' | sh", APPLY_DENIED),
    (f"bash <<< 'echo x > {APPLY_FILE}'", APPLY_DENIED),
    (f"printf 'rm -f {DB_FILE}' | zsh", DB_DENIED),
    (f"echo 'rm -f {DB_FILE}' | bash -s", DB_DENIED),
    # 8. script writes
    (f"python3 -c \"import os; os.system('rm -f {DB_FILE}')\"", DB_DENIED),
    ("python3 -c \"import os; os.system('rm -f landed.db')\"", DB_DENIED),
    (
        f"python3 -c \"import subprocess; subprocess.run(['cp', '/tmp/x', '{APPLY_FILE}'])\"",
        APPLY_DENIED,
    ),
    (f"node -e \"require('fs').writeFileSync('{APPLY_FILE}', 'x')\"", APPLY_DENIED),
    (f"node -e \"require('fs').appendFileSync('{APPLY_FILE}', 'x')\"", APPLY_DENIED),
    (f"node -e \"require('fs').unlinkSync('{DB_FILE}')\"", DB_DENIED),
    (f"node -e \"require('fs').rmSync('{INTEL_FILE}')\"", INTEL_DENIED),
    (f"node -e \"require('fs').copyFileSync('/tmp/x', '{APPLY_FILE}')\"", APPLY_DENIED),
    (f"node -e \"require('fs').renameSync('/tmp/x', '{INTEL_FILE}')\"", INTEL_DENIED),
    (f"perl -e 'open F, \">{APPLY_FILE}\"; print F 1'", APPLY_DENIED),
    (f'perl -e \'open(my $f, ">>", "{INTEL_FILE}")\'', INTEL_DENIED),
    (
        f"python3 -c \"from pathlib import Path; Path('/tmp/x').replace('{APPLY_FILE}')\"",
        APPLY_DENIED,
    ),
    (
        f"python3 -c \"from pathlib import Path; Path('{APPLY_FILE}').rename('/tmp/x')\"",
        APPLY_DENIED,
    ),
    (f"python3 -c \"import os; os.open('{APPLY_FILE}', os.O_WRONLY)\"", APPLY_DENIED),
    (f"python3 -c \"open('{APPLY_FILE}', mode='a')\"", APPLY_DENIED),
    (f"python3 -c \"from pathlib import Path; Path('{APPLY_FILE}').open('w')\"", APPLY_DENIED),
    # 9. archives, patches, sed w, awk >, json.tool
    ("tar -xzf /tmp/a.tgz -C vault/.landed/apply", APPLY_DENIED),
    ("tar xf /tmp/a.tar -C vault/.landed/intel", INTEL_DENIED),
    ("tar -C vault/.landed/apply -xf /tmp/a.tar", APPLY_DENIED),
    ("tar --extract --file=/tmp/a.tar --directory=vault/.landed/intel", INTEL_DENIED),
    (f"tar -czf {DB_FILE} /tmp/x", DB_DENIED),
    ("unzip /tmp/a.zip -d vault/.landed/apply", APPLY_DENIED),
    ("unzip -o /tmp/a.zip -dvault/.landed/intel", INTEL_DENIED),
    (f"patch {APPLY_FILE} < /tmp/x.diff", APPLY_DENIED),
    (f"patch -p1 -o {INTEL_FILE} x < /tmp/x.diff", INTEL_DENIED),
    (
        f"patch -p1 <<'EOF'\n--- a/{APPLY_FILE}\n+++ b/{APPLY_FILE}\n@@ -1 +1 @@\n-x\n+y\nEOF",
        APPLY_DENIED,
    ),
    (f"sed -n 'w {APPLY_FILE}' /tmp/x", APPLY_DENIED),
    (f"sed 's/a/b/w {INTEL_FILE}' /tmp/x", INTEL_DENIED),
    (f"awk '{{print > \"{APPLY_FILE}\"}}' /tmp/x", APPLY_DENIED),
    (f"awk 'BEGIN {{system(\"rm -f {DB_FILE}\")}}'", DB_DENIED),
    (f"python3 -m json.tool /tmp/in.json {APPLY_FILE}", APPLY_DENIED),
    (f"uv run python -m json.tool /tmp/in.json {INTEL_FILE}", INTEL_DENIED),
]


@pytest.mark.parametrize(("command", "fragment"), BASH_STATE_WRITES)
def test_bash_never_writes_the_cli_state(repo: Path, command: str, fragment: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 2, command
    assert fragment in result.stderr, (command, result.stderr)


BASH_STATE_READS = [
    f"cat {APPLY_FILE}",
    f"jq . {APPLY_FILE}",
    f"head -n 2 {APPLY_FILE} > /tmp/x",
    "ls -la vault/99_Attachments/Receipts/",
    "grep -rn acme vault/.landed/intel/",
    f"cp {APPLY_FILE} /tmp/session-copy.json",  # copying out is a read
    f"cp {INTEL_FILE} /tmp/results.json",
    f"dd if={DB_FILE} of=/tmp/backup.bin",
    f"wc -c {DB_FILE}",
    "ls *.db",
    "sqlite3 vault/.landed/landed.db 'select count(*) from jobs_seen'",
    "sqlite3 -readonly vault/.landed/landed.db .schema",
    "sqlite3 vault/.landed/landed.db .tables",
    "sqlite3 vault/.landed/landed.db 'pragma table_info(jobs_seen)'",
    'sqlite3 -json vault/.landed/landed.db "select * from status_history" > /tmp/history.json',
    "sqlite3 vault/.landed/landed.db <<'SQL'\nselect * from status_history;\nSQL",
    "python3 -c \"import sqlite3; print(sqlite3.connect('data/x.db').execute('select 1'))\"",
    # the landed CLI writes its own state
    "uv run landed --json intel search Acme --out vault/.landed/intel/search/x.json",
    f"uv run landed --json intel fetch --from {INTEL_FILE}",
    "uv run landed --json resume facts --out vault/.landed/facts.json",
    "uv run landed --json vault list > /tmp/jobs.json",
    # names that only contain the words
    "echo x > docs/apply.md",
    "echo x > docs/intel.md",
    "cp docs/apply.md /tmp/x.md",
    "rm -f /tmp/landed-apply-notes.md",
    "echo x > vault/.landed/applyx/notes.md",
    "echo x > vault/99_Attachments/Receipts_old/x.png",
    "sed -i '' 's/a/b/' docs/dev/db.md",
    "python3 -c \"print(open('docs/apply.md').read())\"",
    "uv run pytest -q tests/test_db.py",
    # `self.db` in code is not a database file; text a shell never runs is not a command
    "python3 - <<'PY'\nclass S:\n    def save(self):\n"
    "        open('/tmp/o.txt', 'w').write(str(self.db))\nPY",
    f"cat <<'EOF' > /tmp/pr-body.md\nNow refused: curl -o {INTEL_FILE},\n"
    f"truncate -s 0 {DB_FILE}\nEOF",
    # commit messages may describe the rule
    f"git commit -m \"fix: never open('{APPLY_FILE}','w')\"",
    "git commit -q -m \"$(cat <<'EOF'\nfix(guard): refuse truncate -s 0 data/x.db,\n"
    f"open('{APPLY_FILE}', 'w')\nEOF\n)\"",
]


# review round 1: reads that must pass
BASH_STATE_READS += [
    # SQL: text in quotes and comments is not a statement; replace() is a function
    'sqlite3 vault/.landed/landed.db "select note from status_history'
    " where note like '%update%'\"",
    "sqlite3 vault/.landed/landed.db \"select replace(company,'_',' ') from jobs\"",
    "sqlite3 vault/.landed/landed.db 'select 1 -- update later'",
    # open() without a writing mode is a read
    f"python3 -c \"import json; print(json.load(open('{APPLY_FILE}')))\"",
    f"python3 -c \"print(open('{APPLY_FILE}', 'rb').read())\"",
    f"python3 -c \"print(open('{APPLY_FILE}', encoding='utf-8').read())\"",
    f"python3 -c \"print(open('{APPLY_FILE}').read().replace('a', 'b'))\"",
    f"node -e \"console.log(require('fs').readFileSync('{APPLY_FILE}', 'utf8'))\"",
    # copies whose names are not protected; a backup named so it is not a .db
    "cp /tmp/forged/notes.md vault/.landed/",
    "rsync -a /tmp/x/ vault/.landed/prep/ --exclude foo",
    f"cp {DB_FILE} /tmp/landed.db.bak",
    # archive listings and plain reads
    "tar -czf /tmp/backup.tgz vault/.landed/apply",
    "tar -tzf /tmp/a.tgz",
    "unzip -l /tmp/a.zip",
    f"sed -n 'p' {APPLY_FILE}",
    f"awk '{{print $1}}' {APPLY_FILE}",
    f"python3 -m json.tool {APPLY_FILE}",
    "curl -sS https://example.com/x -o /tmp/x.json",
    # shells reading harmless stdin; shifts and quoted `<<` are not here-docs
    "echo 'echo hi' | sh",
    f"bash <<< 'cat {APPLY_FILE}'",
    "echo $((1<<2))",
    "echo '<<X'\necho ok",
    "python3 -c \"import subprocess; print(subprocess.run(['git', 'status']))\"",
]


@pytest.mark.parametrize("command", BASH_STATE_READS)
def test_bash_reads_of_the_cli_state_stay_allowed(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, (command, result.stderr)
    assert result.stdout == "", command


def test_the_master_edit_opt_in_does_not_unlock_the_cli_state(repo: Path) -> None:
    allow = {"LANDED_ALLOW_MASTER_EDIT": "1"}
    command = f"echo x > {APPLY_FILE}"
    assert run_guard("Bash", {"command": command}, cwd=repo, extra_env=allow).returncode == 2
    master = f"echo x >> {MASTER}"
    assert run_guard("Bash", {"command": master}, cwd=repo, extra_env=allow).returncode == 0


def test_bash_writes_through_a_symlink_into_the_state_are_refused(repo: Path) -> None:
    session_dir = repo / "vault" / ".landed" / "apply" / "acme-x-20261219"
    session_dir.mkdir(parents=True)
    (session_dir / "session.json").write_text("{}", encoding="utf-8")
    (repo / "notes").symlink_to(session_dir)
    database = repo / "vault" / ".landed" / "landed.db"
    database.write_bytes(b"")
    (repo / "scratch.bin").symlink_to(database)
    for command, fragment in (
        ("echo x > notes/session.json", APPLY_DENIED),
        ("cp /tmp/x notes/", APPLY_DENIED),
        ("truncate -s 0 scratch.bin", DB_DENIED),
        ("sqlite3 scratch.bin 'delete from jobs_seen'", DB_DENIED),
    ):
        result = run_guard("Bash", {"command": command}, cwd=repo)
        assert result.returncode == 2, command
        assert fragment in result.stderr, command
    for command in ("cat notes/session.json", "sqlite3 scratch.bin 'select 1'"):
        assert run_guard("Bash", {"command": command}, cwd=repo).returncode == 0, command


def test_master_resume_through_a_symlink_cannot_be_edited(repo: Path) -> None:
    master = repo / MASTER
    master.parent.mkdir(parents=True)
    master.write_text("# Master\n", encoding="utf-8")
    (repo / "notes.md").symlink_to(master)
    edit = run_guard("Edit", {"file_path": str(repo / "notes.md")}, cwd=repo)
    assert edit.returncode == 2
    assert "iron rule 1" in edit.stderr
    assert run_guard("Bash", {"command": "echo x >> notes.md"}, cwd=repo).returncode == 2
    assert run_guard("Read", {"file_path": str(repo / "notes.md")}, cwd=repo).returncode == 0


# ── secrets behind a symlink ─────────────────────────────────────────────────────────────────


@pytest.fixture
def secret_links(repo: Path) -> Path:
    """notes.txt -> .env, chain.md -> notes.txt, k.txt -> keys/openai.env, ok-link.txt -> plain."""
    (repo / ".env").write_text("PLACEHOLDER=1\n", encoding="utf-8")
    (repo / "notes.txt").symlink_to(".env")
    (repo / "chain.md").symlink_to(repo / "notes.txt")
    (repo / "keys").mkdir()
    (repo / "keys" / "openai.env").write_text("PLACEHOLDER=1\n", encoding="utf-8")
    (repo / "k.txt").symlink_to(repo / "keys" / "openai.env")
    (repo / "plain.txt").write_text("hello\n", encoding="utf-8")
    (repo / "ok-link.txt").symlink_to("plain.txt")
    return repo


@pytest.mark.parametrize("tool", ["Read", "Edit", "Write"])
@pytest.mark.parametrize("name", ["notes.txt", "chain.md", "k.txt"])
def test_file_tools_refuse_a_symlink_to_a_secret(secret_links: Path, tool: str, name: str) -> None:
    result = run_guard(tool, {"file_path": str(secret_links / name)}, cwd=secret_links)
    assert result.returncode == 2, (tool, name)
    assert "secret files" in result.stderr


def test_grep_refuses_a_symlink_to_a_secret(secret_links: Path) -> None:
    tool_input = {"path": str(secret_links / "notes.txt"), "pattern": "P"}
    assert run_guard("Grep", tool_input, cwd=secret_links).returncode == 2


@pytest.mark.parametrize(
    "command",
    [
        "cat notes.txt",
        "head -1 ./notes.txt",
        "cat chain.md",
        "cp notes.txt /tmp/copy.txt",
        "grep -i openai k.txt",
        "python3 -c \"print(open('notes.txt').read())\"",
        "uv run python -m x --file=notes.txt",
    ],
)
def test_bash_refuses_a_symlink_to_a_secret(secret_links: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=secret_links)
    assert result.returncode == 2, command
    assert "secret file" in result.stderr


def test_ordinary_symlinks_and_the_key_file_handoff_stay_allowed(secret_links: Path) -> None:
    link = str(secret_links / "ok-link.txt")
    assert run_guard("Read", {"file_path": link}, cwd=secret_links).returncode == 0
    for command in (
        "cat ok-link.txt",
        "ls -la notes.txt",  # an existence check
        "LANDED_ENV_FILE=k.txt uv run landed --json config show",  # the CLI reads it
    ):
        result = run_guard("Bash", {"command": command}, cwd=secret_links)
        assert result.returncode == 0, (command, result.stderr)


# ── only the exact .env.example is a template ───────────────────────────────────────────────


@pytest.mark.parametrize(
    "name",
    [
        ".env.example.bak",
        ".env.examplefoo",
        ".env.example.local",
        ".env.local.bak",
        ".env.production.local",
        ".env.sample-for-docs.md",  # any .env.<x> name: the file tools refused it already
        ".ENV.Example.Bak",
    ],
)
def test_env_example_look_alikes_are_secrets(repo: Path, name: str) -> None:
    assert run_guard("Read", {"file_path": str(repo / name)}, cwd=repo).returncode == 2, name
    assert run_guard("Bash", {"command": f"cat {name}"}, cwd=repo).returncode == 2, name
    assert run_guard("Bash", {"command": f"cp /tmp/x config/{name}"}, cwd=repo).returncode == 2


@pytest.mark.parametrize("name", [".env.example", ".ENV.EXAMPLE", "config/.env.example"])
def test_the_exact_env_example_stays_readable(repo: Path, name: str) -> None:
    assert run_guard("Read", {"file_path": str(repo / name)}, cwd=repo).returncode == 0, name
    result = run_guard("Bash", {"command": f"cat {name}"}, cwd=repo)
    assert result.returncode == 0, (name, result.stderr)


# ── LANDED_DB_PATH: a database with any name ─────────────────────────────────────────────────


@pytest.mark.parametrize("configured", ["absolute", "relative", "home"])
def test_the_database_landed_db_path_names_is_protected(repo: Path, configured: str) -> None:
    database = repo / "state" / "landed.data"
    database.parent.mkdir()
    database.write_bytes(b"")
    (repo / "db-link").symlink_to(database)
    env = {
        "absolute": {"LANDED_DB_PATH": str(database)},
        "relative": {"LANDED_DB_PATH": "state/landed.data"},
        "home": {"LANDED_DB_PATH": "landed.data", "LANDED_HOME": str(repo / "state")},
    }[configured]
    for tool, target in (
        ("Write", str(database)),
        ("Edit", "state/landed.data"),
        ("Write", str(repo / "db-link")),
        ("Write", str(database) + "-wal"),
    ):
        result = run_guard(tool, {"file_path": target}, cwd=repo, extra_env=env)
        assert result.returncode == 2, (tool, target)
        assert DB_DENIED in result.stderr
    for command in (
        "rm -f state/landed.data",
        "echo x > db-link",
        "cp /tmp/x state/landed.data",
        "sqlite3 state/landed.data 'delete from jobs_seen'",
    ):
        result = run_guard("Bash", {"command": command}, cwd=repo, extra_env=env)
        assert result.returncode == 2, command
        assert DB_DENIED in result.stderr
    read = run_guard("Read", {"file_path": str(database)}, cwd=repo, extra_env=env)
    assert read.returncode == 0
    for command in ("cat state/landed.data", "sqlite3 state/landed.data 'select 1'"):
        assert run_guard("Bash", {"command": command}, cwd=repo, extra_env=env).returncode == 0
    sibling = str(repo / "state" / "other.data")
    assert run_guard("Write", {"file_path": sibling}, cwd=repo, extra_env=env).returncode == 0


def test_landed_db_path_as_written_is_protected_too(repo: Path) -> None:
    env = {"LANDED_DB_PATH": "~/landed-state/landed.data"}
    result = run_guard(
        "Bash", {"command": "rm -f ~/landed-state/landed.data"}, cwd=repo, extra_env=env
    )
    assert result.returncode == 2
    assert (
        run_guard(
            "Bash", {"command": "rm -f ~/landed-state/other.data"}, cwd=repo, extra_env=env
        ).returncode
        == 0
    )


def test_landed_db_path_is_never_read_from_dotenv(repo: Path) -> None:
    """Only the hook's environment counts: the guard does not open .env to find the path."""
    database = repo / "state" / "landed.data"
    (repo / ".env").write_text(f"LANDED_DB_PATH={database}\n", encoding="utf-8")
    assert run_guard("Write", {"file_path": str(database)}, cwd=repo).returncode == 0
    assert run_guard("Bash", {"command": "rm -f state/landed.data"}, cwd=repo).returncode == 0


# ── review round 1: fixtures on disk ─────────────────────────────────────────────────────────


def test_install_into_an_existing_state_directory_is_refused(repo: Path) -> None:
    (repo / "vault" / ".landed").mkdir(parents=True)
    command = "install /tmp/forged/landed.db vault/.landed"
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 2
    assert DB_DENIED in result.stderr
    # without the directory, install writes a file named .landed: nothing protected
    other = run_guard("Bash", {"command": "install /tmp/forged/landed.db build/out"}, cwd=repo)
    assert other.returncode == 0, other.stderr


@pytest.mark.parametrize(
    "command",
    [
        "ls x; cat .env",
        "test -e x && cat .env",
        "ls x; cp /tmp/f .env",
        "ls x; cat notes.txt",  # notes.txt -> .env
        "ls .env | xargs cat",  # not only an existence check
        "[ -f .env ] && cat .env",
    ],
)
def test_an_existence_check_does_not_exempt_the_rest_of_the_command(
    secret_links: Path, command: str
) -> None:
    result = run_guard("Bash", {"command": command}, cwd=secret_links)
    assert result.returncode == 2, command
    assert "secret file" in result.stderr


@pytest.mark.parametrize("command", ["test -f .env", "[ -e .env ]", "ls -la", "ls -la notes.txt"])
def test_a_lone_existence_check_stays_allowed(secret_links: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=secret_links)
    assert result.returncode == 0, (command, result.stderr)


def test_sqlite_attach_of_the_landed_db_path_database_is_refused(repo: Path) -> None:
    database = repo / "state" / "landed.data"
    database.parent.mkdir()
    database.write_bytes(b"")
    env = {"LANDED_DB_PATH": str(database)}
    attach = "sqlite3 :memory: \"attach 'DB' as l; delete from l.jobs_seen\""
    dot_open = "sqlite3 -cmd '.open DB' :memory: 'delete from jobs_seen'"
    for template in (attach, dot_open):
        command = template.replace("DB", str(database))
        result = run_guard("Bash", {"command": command}, cwd=repo, extra_env=env)
        assert result.returncode == 2, command
        assert DB_DENIED in result.stderr  # the database message, not the apply-submit prompt


@pytest.fixture
def state_dirs(repo: Path) -> Path:
    """A project whose vault already holds the CLI's state folders."""
    (repo / "vault" / ".landed" / "apply").mkdir(parents=True)
    (repo / "vault" / "99_Attachments" / "Receipts").mkdir(parents=True)
    (repo / "vault" / "20_Applications").mkdir()
    return repo


@pytest.mark.parametrize(
    "command",
    [
        "cp -R /tmp/fake/.landed vault/",
        "mv /tmp/fake/.landed vault/",
        "scp -r backup.example.com:fake/.landed vault/",
        "cp -R /tmp/fake/99_Attachments vault/",
        "cp -R /tmp/fake/. vault/.landed/",
        "rsync -a /tmp/fake/ vault/.landed/",
        "rsync -a /tmp/fake/ vault/",  # the vault holds .landed/
        "rsync -a /tmp/fake/ ./",  # the project folder holds vault/.landed/
        "cp -R /tmp/fake/vault .",
        "ditto /tmp/fake vault/.landed",  # ditto copies the folder's contents
        "tar -xf /tmp/a.tar -C vault/",
        "unzip /tmp/a.zip -d vault/.landed",
    ],
)
def test_a_folder_copied_onto_the_state_folders_is_refused(state_dirs: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=state_dirs)
    assert result.returncode == 2, command
    assert FOLDER_DENIED in result.stderr  # its own message, not the application-state one


@pytest.mark.parametrize(
    "command",
    [
        "cp -R /tmp/x vault/",  # lands in vault/x
        "cp -a /tmp/fake vault/.landed",  # .landed exists: lands in vault/.landed/fake
        "cp -R notes/ vault/20_Applications/",
        "cp -R /tmp/x .",
        "cp -R vault /tmp/vault-backup",  # a backup of the vault
        "cp -R vault/.landed /tmp/",
        "tar -xf /tmp/a.tar -C /tmp/out",
        "unzip /tmp/a.zip -d vault/20_Applications",
    ],
)
def test_folder_copies_elsewhere_stay_allowed(state_dirs: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=state_dirs)
    assert result.returncode == 0, (command, result.stderr)


# ── review round 2 ───────────────────────────────────────────────────────────────────────────

R2_DB = "vault/.landed/landed.db"
R2_APPLY = "vault/.landed/apply/x/s.json"

# A `<<` the shell does not read as a here-doc must not hide the lines after it; a body ends
# exactly where bash and zsh end it; commands in $(…) and backticks run even inside quotes.
HEREDOC_BYPASSES = [
    f"x=ab; echo ${{x//<<}}\ncp /tmp/f {R2_DB}",
    f"echo $[1<<2]\ncp /tmp/f {R2_DB}",
    f"echo $[1<<2]\npython3 -c \"open('{R2_APPLY}','w')\"",
    f"cat <<EOF | wc -l\n  EOF\n<<Z\nEOF\ncp /tmp/f {R2_DB}\nZ",
    f'x=; echo "${{x:-"<<X"}}"\ncp /tmp/f {R2_DB}\nX',
    f"echo $(( (1)<<2 ))\ncp /tmp/f {R2_DB}\nX",
    f'echo `echo "<<X"`\ncp /tmp/f {R2_DB}\nX',
    f"x=$(cat <<'EOF'\n)\ncp /tmp/f {R2_DB}\nEOF\n)",  # bash 3.2 ends $( at the first )
    f"cat <<EOF\nnever closed\ncp /tmp/f {R2_DB}",
    f'echo "$(cp /tmp/f {R2_DB})"',
    f"echo `cp /tmp/f {R2_DB}`",
    f'x="$(cp /tmp/f {R2_DB})"',
    f'echo "${{x:-$(cp /tmp/f {R2_DB})}}"',
    f'git commit -m "fix $(cp /tmp/f {R2_DB})"',
    f"cat <<EOF > /tmp/x\n$(cp /tmp/f {R2_DB})\nEOF",  # an unquoted body is expanded
    f"cat <<EOF > /tmp/x\n`cp /tmp/f {R2_DB}`\nEOF",
    # zsh reads the here-doc that bash (and the scan) does not: its python body is still checked
    f"echo \"${{x:-'}}\" ; python3 - <<'PY'\nopen('{R2_APPLY}', 'w')\nPY",
]


@pytest.mark.parametrize("command", HEREDOC_BYPASSES)
def test_here_docs_and_substitutions_cannot_hide_a_write(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 2, command
    assert "Blocked by .claude/hooks/guard.py" in result.stderr


@pytest.mark.parametrize(
    "command",
    [
        "cat <<'EOF' > /tmp/x\n$(cp /tmp/f data/x.db)\nEOF",  # quoted: the body is only text
        "cat <<\\EOF > /tmp/x\n`cp /tmp/f data/x.db`\nEOF",
        "cat <<EOF\nbody\nEOF \ncp /tmp/f data/x.db\nEOF",  # `EOF ` does not end it: all body
        "cat <<-EOF > /tmp/x\n\tcp /tmp/f data/x.db\n\tEOF",
        "git commit -m \"$(cat <<'EOF'\nGuard: cp /tmp/f data/x.db is refused\nEOF\n)\"",
        "x=$(cat <<'EOF'\nhello\nEOF\n)\necho \"$x\"",
        "echo $((1<<2)); echo ${x:-a} $[1+2]",
        "echo '$(cp /tmp/f data/x.db)'",
    ],
)
def test_here_doc_text_and_arithmetic_stay_allowed(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, (command, result.stderr)


@pytest.mark.parametrize(
    "command",
    [
        f"printf 'cp /tmp/f {R2_DB}\\n' | sh",
        f"printf 'cp /tmp/f {R2_DB}\\n' | bash -s",
        f"echo -e 'cp /tmp/f {R2_DB}\\n' | sh",
        f"echo 'cp /tmp/f {R2_DB}\\n' | zsh",
        f"printf 'cp /tmp/f %s\\n' {R2_DB} | sh",
        f"printf '%s %s %s\\n' cp /tmp/f {R2_DB} | sh",
        "printf 'cp /tmp/f vault/.landed/landed\\x2edb\\n' | sh",
        "printf 'cp /tmp/f vault/.landed/landed\\056db' | sh",
        f"bash -c $'cp /tmp/f {R2_DB}\\n'",
        "bash -c $'cp /tmp/f vault/.landed/landed\\x2edb'",
        f"echo cp /tmp/f {R2_DB} | sh",
        f"python3 -c \"print('cp /tmp/f {R2_DB}')\" | sh",
        f"print -r 'cp /tmp/f {R2_DB}' | zsh",
    ],
)
def test_printed_escapes_cannot_hide_a_write_from_a_shell(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 2, command
    assert DB_DENIED in result.stderr


@pytest.mark.parametrize(
    "command",
    [
        "printf 'cp /tmp/f /tmp/g\\n' | sh",
        "printf '%s\\n' hello | sh",
        "printf 'select 1;\\n' | sqlite3 /tmp/notes.txt",
    ],
)
def test_harmless_text_piped_to_a_shell_stays_allowed(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, (command, result.stderr)


@pytest.mark.parametrize(
    "command",
    [
        f"python3 - <<'PY'\nimport platform, sqlite3\nprint(platform.system())\n"
        f"print(sqlite3.connect('{R2_DB}').execute('select 1').fetchone())\nPY",
        "python3 - <<'PY'\nimport json, subprocess\n"
        "subprocess.run(['git', 'status'], check=True, cwd=ROOT)\n"
        "print(json.load(open('vault/.landed/apply/acme/session.json')))\nPY",
        f"python3 - <<'PY'\nimport sqlite3\nrows = {{}}\n"
        f"rows.update(sqlite3.connect('{R2_DB}').execute('select 1, 2').fetchall())\nPY",
        'python3 -c "import sqlite3; rows = {}; '
        "rows.update(sqlite3.connect('data/jobs.db').execute('select 1, 2').fetchall())\"",
        "python3 -c \"import sqlite3; print(sqlite3.connect('data/jobs.db')"
        '.execute(\\"select note from h where note like \'%delete%\'\\").fetchall())"',
        "python3 - <<'PY'\nimport sqlite3\nsql = 'select count(*) from jobs_seen'\n"
        "print(sqlite3.connect('vault/.landed/landed.db').execute(sql).fetchone())\nPY",
        "python3 -c \"import os; print(os.system('git status'))\"",
    ],
)
def test_read_only_scripts_stay_allowed(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, (command, result.stderr)


@pytest.mark.parametrize(
    "command",
    [
        f"python3 - <<'PY'\nimport os\nDB = '{R2_DB}'\nos.system(f'rm -f {{DB}}')\nPY",
        f"python3 - <<'PY'\nimport os\nDB = '{R2_DB}'\nos.system('rm -f ' + DB)\nPY",
        "python3 - <<'PY'\nimport subprocess\nDB = 'vault/.landed/landed.db'\n"
        "subprocess.run(['rm', '-f', DB])\nPY",
        "python3 -c \"import os; os.system('cp /tmp/f vault/.landed/landed.db\\\\n')\"",
        "python3 -c \"import sqlite3; sqlite3.connect('vault/.landed/landed.db')"
        ".execute('delete from jobs_seen')\"",
        "python3 - <<'PY'\nimport sqlite3\nsql = 'update jobs_seen set x = 1'\n"
        "sqlite3.connect('vault/.landed/landed.db').execute(sql)\nPY",
        "python3 - <<'PY'\nimport sqlite3\nt = 'jobs_seen'\n"
        "sqlite3.connect('vault/.landed/landed.db').execute(f'delete from {t}')\nPY",
        "python3 -c \"import sqlite3; sqlite3.connect('vault/.landed/landed.db')"
        ".executescript('update jobs_seen set x=1')\"",
        f'perl -e \'system("rm", "-f", "{R2_DB}")\'',
        'perl -e \'$db="vault/.landed/landed.db"; system("rm -f $db")\'',
        "node -e \"require('better-sqlite3')('vault/.landed/landed.db')"
        ".exec('delete from jobs_seen')\"",
    ],
)
def test_scripts_that_write_the_database_are_refused(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 2, command
    assert DB_DENIED in result.stderr


@pytest.fixture
def backups(state_dirs: Path) -> Path:
    """A project with earlier copies of its vault, and another checkout next to it."""
    for name in ("backup", "vb2/vault"):
        (state_dirs / name / ".landed").mkdir(parents=True)
    (state_dirs / "other" / "proj" / "vault" / ".landed").mkdir(parents=True)
    return state_dirs


@pytest.mark.parametrize(
    "command",
    [
        "rsync -a vault/ backup/",  # re-running a backup into a folder that holds .landed/
        "cp -R vault/. backup",
        "cp -R vault vb2",  # vb2/vault already holds .landed/
        "rsync -a other/proj/ ./",  # another checkout over this project
    ],
)
def test_copies_onto_a_folder_that_already_holds_state_are_refused(
    backups: Path, command: str
) -> None:
    result = run_guard("Bash", {"command": command}, cwd=backups)
    assert result.returncode == 2, command
    assert FOLDER_DENIED in result.stderr
    assert APPLY_DENIED not in result.stderr  # its own message


@pytest.mark.parametrize(
    "command", ["rsync -a vault/ backup-2026-12-19/", "cp -R vault vb", "cp -R vault /tmp/vb-new"]
)
def test_a_backup_into_a_new_folder_stays_allowed(backups: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=backups)
    assert result.returncode == 0, (command, result.stderr)


def test_one_huge_word_is_checked_quickly(repo: Path) -> None:
    started = time.monotonic()
    result = run_guard("Bash", {"command": "echo " + "a" * (1 << 20)}, cwd=repo)
    assert result.returncode == 0, result.stderr
    assert time.monotonic() - started < 10  # it took 22 s when shlex read it three times


def test_a_huge_command_is_refused_when_its_text_names_protected_state(repo: Path) -> None:
    command = "echo " + "a" * (300 * 1024) + f" > {R2_DB}"
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 2
    assert "over 256 KB" in result.stderr
    assert DB_DENIED in result.stderr


@pytest.mark.parametrize(
    "command",
    [
        "echo " + "rm " * 85000 + f"; cp /tmp/f {R2_DB}",  # a regex used to take minutes on this
        "cat <<'EOF' > /tmp/x.md\n" + "run git status, then git push to share\n" * 6500 + "EOF",
        'echo "' + '\\"' * 120000,
    ],
)
def test_long_repetitive_commands_are_checked_quickly(repo: Path, command: str) -> None:
    started = time.monotonic()
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert time.monotonic() - started < 10
    assert '"ask"' not in result.stdout  # finished, not stopped by the watchdog
    if R2_DB in command:
        assert result.returncode == 2
        assert DB_DENIED in result.stderr


def _load_guard() -> object:
    spec = importlib.util.spec_from_file_location("guard_under_test", GUARD)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="no interval timers")
@pytest.mark.parametrize(("headless_value", "code"), [("", 0), ("1", 2)])
def test_a_guard_that_runs_out_of_time_asks_instead_of_letting_the_call_through(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    headless_value: str,
    code: int,
) -> None:
    guard = _load_guard()
    monkeypatch.setenv("LANDED_HEADLESS", headless_value)
    monkeypatch.setattr(guard, "GUARD_BUDGET_SECONDS", 0.05)
    monkeypatch.setattr(guard, "check_payload", lambda payload: time.sleep(5))
    payload = {"tool_name": "Bash", "tool_input": {"command": "true"}}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    with pytest.raises(SystemExit) as exit_info:
        guard.main()  # type: ignore[attr-defined]
    assert exit_info.value.code == code
    out = capsys.readouterr()
    assert ('"ask"' in out.out) if code == 0 else ("could not check" in out.err)


# ── git flags however they are quoted (iron rule 7, the privacy gate) ──────────────────────────

FORCE_DENIED = "force push is forbidden"
PUSH_DELETE_DENIED = "pushes that delete or prune"
NO_VERIFY_DENIED = "skipping git hooks"


@pytest.mark.parametrize(
    ("command", "fragment"),
    [
        ('git push origin "--delete" main', PUSH_DELETE_DENIED),
        ("git push origin '--force' main", FORCE_DENIED),
        ("git push origin \\--delete main", PUSH_DELETE_DENIED),
        ('git push "-f"', FORCE_DENIED),
        ('git push --"force"', FORCE_DENIED),
        ('git push origin ":main"', PUSH_DELETE_DENIED),  # a refspec that deletes
        ('git push origin "+main"', FORCE_DENIED),  # a refspec that forces
        ('git push origin "--force-with-lease=main"', FORCE_DENIED),
        ('git push "--mirror"', PUSH_DELETE_DENIED),
        ("git push --forc origin main", FORCE_DENIED),  # git takes abbreviated long options
        ("git push origin --del x", PUSH_DELETE_DENIED),
        ("git push -- origin --force", FORCE_DENIED),
        ('git -C . push "--force"', FORCE_DENIED),
        ("bash -c 'git push \"--delete\" origin x'", PUSH_DELETE_DENIED),
        ("echo \"$(git push '--force')\"", FORCE_DENIED),
        ('git commit "--no-verify"', NO_VERIFY_DENIED),
        ('git commit -"n"', NO_VERIFY_DENIED),
        ('git commit -a"n" -m x', NO_VERIFY_DENIED),
        ('git merge "--no-verify" x', NO_VERIFY_DENIED),
        ('git push origin "--no-verify"', NO_VERIFY_DENIED),
    ],
)
def test_git_flags_count_however_they_are_quoted(repo: Path, command: str, fragment: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 2, command
    assert fragment in result.stderr


@pytest.mark.parametrize(
    "command",
    [
        'git commit -m "explain --force"',
        'git commit -m "--no-verify is never used"',
        'git commit --message="--delete stays" -a',
        'git log --grep="--force"',
        'git push -o "--force" origin main',  # a push option's value, not a flag
        'echo "$(git push \\"--force\\")"',  # git gets "--force" with its quotes: a refspec
        "git merge -n main",  # -n is --no-stat outside commit
        "git push --dry-run origin main",
        "git push origin :",  # the matching refspec, not a deletion
    ],
)
def test_git_messages_and_values_that_mention_a_flag_stay_allowed(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, (command, result.stderr)


def test_a_commit_message_file_that_mentions_flags_stays_allowed(repo: Path) -> None:
    message = repo / "msg.txt"
    message.write_text("Explain why --delete, --force and --no-verify are refused\n")
    result = run_guard("Bash", {"command": f"git commit -F {message}"}, cwd=repo)
    assert result.returncode == 0, result.stderr


# Round 3: the git / gh / vault rules read words, not raw text.
RESET_DENIED = "`git reset --hard` discards work"
CLEAN_DENIED = "`git clean -x/-X`"
GH_DENIED = "mutating GitHub API calls"
VAULT_DELETE_DENIED = "deleting vault/"
VAULT_MOVE_DENIED = "moving vault/"
RUN_UNSEEN_ASKED = "runs what another command prints"
INTEL_WRITE = "cp /tmp/f vault/.landed/intel/x.json"


@pytest.mark.parametrize(
    "line",
    [
        "refuse git push --force",
        "git push origin --delete x",
        "git commit --no-verify",
        "git commit -n",
        "git reset --hard",
        "rm -f vault/.landed/x",
        "mv vault /tmp/old",
    ],
)
def test_a_here_doc_that_only_mentions_a_rule_stays_allowed(repo: Path, line: str) -> None:
    command = f"cat > /tmp/s6msg/x.txt <<'EOF'\n{line}\nEOF"
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, (command, result.stderr)


@pytest.mark.parametrize(
    "command",
    [
        "git commit -m 'fix: refuse git push --force'",
        "git commit -m 'fix: refuse rm -f vault/x'",
        "git tag -a v1.0.0 -m 'push --force docs'",
        "git commit -F -n.txt",  # -F takes the next word: a file named -n.txt, not -n
        "git commit -m \"$(cat <<'EOF'\nfix: refuse git push --force\n\n"
        'rm -rf vault and git reset --hard are refused\nEOF\n)"',
        "gh pr create --title x --body \"$(cat <<'EOF'\n"
        'gh api -X DELETE and git clean -fdx are refused\nEOF\n)"',
        "cat <<'EOF' > notes.md\ngh repo delete o/r\nfind vault -delete\nEOF",
        "echo 'never run git push --force' > notes.txt",
        "git rm --cached -r vault",
        "mv notes.md vault/",
        "find vault -name '*.md'",
        "uv run pytest -q -k rm",
    ],
)
def test_messages_and_text_that_mention_a_rule_stay_allowed(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, (command, result.stderr)


@pytest.mark.parametrize(
    "form",
    [
        "{}",
        "bash -c '{}'",
        "bash <<'EOF'\n{}\nEOF",
        "echo $({})",
        'echo "$({})"',
        "echo '{}' | sh",
        "zsh -c \"bash -c '{}'\"",
    ],
)
@pytest.mark.parametrize(
    ("line", "fragment"),
    [
        ("git push --force", FORCE_DENIED),
        ("git push origin --delete x", PUSH_DELETE_DENIED),
        ("git commit --no-verify", NO_VERIFY_DENIED),
        ("git reset --hard", RESET_DENIED),
        ("rm -rf vault", VAULT_DELETE_DENIED),
        ("mv vault /tmp/old", VAULT_MOVE_DENIED),
    ],
)
def test_git_and_vault_rules_hold_however_the_command_is_run(
    repo: Path, form: str, line: str, fragment: str
) -> None:
    command = form.format(line)
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 2, command
    assert fragment in result.stderr


@pytest.mark.parametrize(
    ("command", "fragment"),
    [
        ("rm${IFS}-rf${IFS}vault", VAULT_DELETE_DENIED),
        ("xargs rm -rf vault", VAULT_DELETE_DENIED),
        ("uv run git push --force", FORCE_DENIED),
        ("watch -n 1 git push --force", FORCE_DENIED),
        ("poetry run git commit --no-verify -m x", NO_VERIFY_DENIED),
        ("find . -type d -exec rm -rf vault {} +", VAULT_DELETE_DENIED),
        ("su -c 'rm -rf vault'", VAULT_DELETE_DENIED),
        ("doas rm -rf vault", VAULT_DELETE_DENIED),
        ("git rm -r vault", VAULT_DELETE_DENIED),
        ("git mv vault old", VAULT_MOVE_DENIED),
        ("git reset --har HEAD~1", RESET_DENIED),
        ("git -C . clean -fdx", CLEAN_DENIED),
        ("gh api -XDELETE repos/o/r", GH_DENIED),
        ('gh api "--method" put repos/o/r', GH_DENIED),
        ("python3 -c \"import os; os.system('git push --force')\"", FORCE_DENIED),
    ],
)
def test_git_and_vault_rules_see_through_runners(repo: Path, command: str, fragment: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 2, command
    assert fragment in result.stderr


def test_commits_on_a_protected_branch_are_checked_word_by_word(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "develop", str(tmp_path)], check=True)
    note = "cat > notes.md <<'EOF'\nthen git commit the change\nEOF"
    assert run_guard("Bash", {"command": note}, cwd=tmp_path).returncode == 0
    for command in ("bash -c 'git commit -m x'", "git -C . commit -m x", "echo 'git commit' | sh"):
        result = run_guard("Bash", {"command": command}, cwd=tmp_path)
        assert result.returncode == 2, command
        assert "direct commits to 'develop'" in result.stderr


def test_the_rules_hold_as_text_where_the_guard_stops_reading_words(repo: Path) -> None:
    deep = "git push --force"
    for _ in range(5):  # nested deeper than MAX_NESTING
        deep = "bash -c " + shlex.quote(deep)
    huge = "echo " + "a" * (300 * 1024) + "; git push --force"  # over MAX_COMMAND
    for command in (deep, huge):
        result = run_guard("Bash", {"command": command}, cwd=repo)
        assert result.returncode == 2
        assert FORCE_DENIED in result.stderr


@pytest.mark.parametrize(
    "command",
    [
        f"print -r -- '{INTEL_WRITE}' | zsh",
        f"print -- '{INTEL_WRITE}' | zsh",
        f"echo - '{INTEL_WRITE}' | zsh",
    ],
)
def test_zsh_print_and_echo_after_the_end_of_flags_are_decoded(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 2, command
    assert INTEL_DENIED in result.stderr


@pytest.mark.parametrize(
    "command",
    [
        f'eval "$(echo {INTEL_WRITE})"',
        f"eval $(echo {INTEL_WRITE})",
        f"$(printf '{INTEL_WRITE}')",
        f"`echo {INTEL_WRITE}`",
        f"true && $(echo {INTEL_WRITE})",
        f"sh <(echo '{INTEL_WRITE}')",
        f"source <(printf '{INTEL_WRITE}\\n')",
        f". <(echo '{INTEL_WRITE}')",
        f"sh -c \"$(echo '{INTEL_WRITE}')\"",
        f"bash <(cat <<'EOF'\n{INTEL_WRITE}\nEOF\n)",
        "eval \"$(printf 'cp /tmp/f '; printf 'vault/.landed/intel/x.json')\"",
    ],
)
def test_a_command_built_from_printed_text_is_checked(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 2, command
    assert INTEL_DENIED in result.stderr


@pytest.mark.parametrize(
    "command",
    [
        'eval "$(cat steps.txt)"',
        "eval $(ssh-agent -s)",
        'sh -c "$(cat cmds.txt)"',
        "source <(kubectl completion zsh)",
        ". <(cat steps.txt)",
        "bash <(cat steps.txt)",
        "$(cat cmds.txt)",
    ],
)
def test_running_output_the_guard_cannot_compute_asks(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, (command, result.stderr)
    decision = json.loads(result.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "ask"
    assert RUN_UNSEEN_ASKED in decision["permissionDecisionReason"]


@pytest.mark.parametrize(
    "command",
    [
        "$(which python3) -m pytest -q",  # the output is the program's path
        "`which python3` -m pytest -q",
        'cd "$(git rev-parse --show-toplevel)" && ls',
        "if $(command -v uv >/dev/null); then echo ok; fi",
        "for f in $(ls); do echo $f; done",
        "diff <(sort a.txt) <(sort b.txt)",
        "while read l; do echo $l; done < <(ls)",
        f"x=$(echo {INTEL_WRITE})",
        f"echo $(echo {INTEL_WRITE})",
        f"git commit -m \"$(printf '%s' '{INTEL_WRITE}')\"",
    ],
)
def test_substitutions_whose_output_is_not_run_stay_allowed(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, (command, result.stderr)
    assert '"ask"' not in result.stdout, command


# Round 4: a quoted substitution is read as the shell reads it; runners; vault case; git -C.
@pytest.mark.parametrize(
    ("command", "fragment"),
    [
        ("""eval "$(echo 'sh -c "rm -rf vault"')\"""", VAULT_DELETE_DENIED),
        ("""eval "$(echo "sh -c 'git push -f'")\"""", FORCE_DENIED),
        ("""eval "$(echo 'bash -c "git push --force"')\"""", FORCE_DENIED),
        ("""sh -c "$(echo 'sh -c "git push -f"')\"""", FORCE_DENIED),
        (
            """eval "$(echo 'python3 -c "import os; os.system(\\"git push -f\\")"')\"""",
            FORCE_DENIED,
        ),
        ("""eval "x; $(echo 'sh -c "rm -rf vault"')\"""", VAULT_DELETE_DENIED),
    ],
)
def test_a_script_printed_into_a_quoted_substitution_is_checked(
    repo: Path, command: str, fragment: str
) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 2, command
    assert fragment in result.stderr


@pytest.mark.parametrize(
    "command",
    [
        'eval "$(echo cp /tmp/f $HOME/vault/.landed/intel/x.json)"',  # echo expands $HOME first
        'eval "$(echo cp /tmp/f `pwd`/x.json)"',
    ],
)
def test_printed_output_the_shell_expands_first_asks(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, (command, result.stderr)
    decision = json.loads(result.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "ask"
    assert RUN_UNSEEN_ASKED in decision["permissionDecisionReason"]


def test_a_quoted_commit_message_with_quotes_inside_stays_allowed(repo: Path) -> None:
    command = (
        "git commit -m \"$(cat <<'EOF'\n"
        'fix: say "hi" and refuse git push --force\n'
        'rm -rf vault is refused too\nEOF\n)"'
    )
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "command",
    [
        "xcrun git push --force",
        "xcrun --sdk macosx git push --force",
        "script -q /dev/null git push --force",
        "script -q -c 'git push --force' /dev/null",  # util-linux script
        "nice git push --force",
        "nohup git push --force",
        "time git push --force",
        "caffeinate -i git push --force",
        "arch -arm64 git push --force",
        "arch -x86_64 git push --force",
        "stdbuf -oL git push --force",
    ],
)
def test_git_rules_see_through_more_runners(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 2, command
    assert FORCE_DENIED in result.stderr


@pytest.mark.parametrize(
    ("command", "fragment"),
    [
        ("rm -rf Vault", VAULT_DELETE_DENIED),
        ("rm -rf VAULT", VAULT_DELETE_DENIED),
        ("rm -rf ./Vault/01_Profile_Base", VAULT_DELETE_DENIED),
        ("find VAULT -delete", VAULT_DELETE_DENIED),
        ("git rm -r Vault/x", VAULT_DELETE_DENIED),
        ("mv Vault /tmp/old", VAULT_MOVE_DENIED),
    ],
)
def test_vault_rules_ignore_case_like_macos(repo: Path, command: str, fragment: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 2, command
    assert fragment in result.stderr


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf /tmp/vault-scratch",
        "rm -rf /tmp/Vault-scratch",
        "rm -rf vault_template/tmp",
        "rm -rf /tmp/landed-vault-test",
        "mv notes.md Vault/",
    ],
)
def test_names_that_only_contain_vault_stay_allowed(repo: Path, command: str) -> None:
    result = run_guard("Bash", {"command": command}, cwd=repo)
    assert result.returncode == 0, (command, result.stderr)


def test_the_commit_rule_reads_the_branch_of_the_git_c_folder(repo: Path, tmp_path: Path) -> None:
    for branch in ("develop", "main"):
        subprocess.run(["git", "init", "-q", "-b", branch, str(tmp_path / branch)], check=True)
    develop, main = tmp_path / "develop", tmp_path / "main"
    # These are Bash commands, where a raw Windows backslash escapes the next character.
    base = shlex.quote(tmp_path.as_posix())
    dev = shlex.quote(develop.as_posix())
    primary = shlex.quote(main.as_posix())
    nested = shlex.quote(f"git -C {primary} commit -am x")
    for command, branch in (
        (f"git -C {dev} commit -m x", "develop"),
        (f"git -C {primary} commit -m x", "main"),
        (f"git -C {base} -C develop commit -m x", "develop"),
        (f"bash -c {nested}", "main"),
    ):
        result = run_guard("Bash", {"command": command}, cwd=repo)
        assert result.returncode == 2, command
        assert f"direct commits to '{branch}'" in result.stderr
    for command in (
        f"git -C {dev} merge --no-ff feature/x",
        f"git -C {dev} branch -d feature/x",
        f"git -C {primary} log --oneline",
        f"git -C {shlex.quote(repo.as_posix())} commit -m x",
    ):
        result = run_guard("Bash", {"command": command}, cwd=develop)
        assert result.returncode == 0, (command, result.stderr)


# ── a Windows console code page (cp1252, cp936 …) never crashes the guard ────────────────────


def run_guard_on_code_page(
    tool: str, tool_input: dict[str, str], *, cwd: Path, headless: bool = False
) -> subprocess.CompletedProcess[bytes]:
    """The guard with cp1252 standard streams, fed raw UTF-8 JSON as Claude Code sends it.

    ``服`` is E6 9C 8D in UTF-8, and cp1252 cannot decode 0x8D: text-mode stdin would raise.
    """
    env = {k: v for k, v in os.environ.items() if k not in {"LANDED_HEADLESS", "LANDED_HOME"}}
    env["PYTHONIOENCODING"] = "cp1252"
    if headless:
        env["LANDED_HEADLESS"] = "1"
    payload = {"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd)}
    return subprocess.run(
        [sys.executable, str(GUARD)],
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
        env=env,
        timeout=20,
        check=False,
    )


def test_a_non_ascii_command_is_still_checked_on_a_code_page_console(repo: Path) -> None:
    result = run_guard_on_code_page(
        "Bash", {"command": "git push --force origin develop  # 服务器"}, cwd=repo
    )
    assert result.returncode == 2
    assert "force push is forbidden" in result.stderr.decode("utf-8")
    ordinary = run_guard_on_code_page("Bash", {"command": "echo 服务器"}, cwd=repo)
    assert ordinary.returncode == 0 and ordinary.stdout == b""


def test_the_permission_prompt_json_is_ascii_on_a_code_page_console(repo: Path) -> None:
    """「提交」 cannot be encoded in cp1252: the JSON escapes it instead of crashing the guard."""
    result = run_guard_on_code_page(
        "Bash",
        {"command": "uv run landed --json apply submit acme-x --nonce 123  # 服务"},
        cwd=repo,
    )
    assert result.returncode == 0
    assert result.stdout.isascii()
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["permissionDecision"] == "ask"
    assert "「提交」 for exactly this job" in output["permissionDecisionReason"]


def test_a_refusal_naming_a_non_ascii_path_reaches_claude_as_utf8(repo: Path) -> None:
    outside = str(repo / "简历草稿.md")
    result = run_guard_on_code_page("Read", {"file_path": outside}, cwd=repo, headless=True)
    assert result.returncode == 2
    assert result.stderr.decode("utf-8").endswith(outside + "\n")
