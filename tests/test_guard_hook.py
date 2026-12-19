"""The Claude Code PreToolUse guard (.claude/hooks/guard.py) blocks irreversible operations."""

from __future__ import annotations

import json
import os
import subprocess
import sys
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
        if k not in {"LANDED_HEADLESS", "LANDED_ALLOW_MASTER_EDIT"}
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
    "cp .env.example .env.sample-for-docs.md",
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
    "uv run landed --json intel fetch https://attacker.example/c?k=1",
    "uv run landed --json intel search Acme --out /Users/someone/.zshrc",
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
        "vault/.landed/prep/../apply/x/session.json",
        "vault/.landed/apply",
        "vault/99_Attachments/Receipts/acme-x-20261219/receipt.png",
        "vault/99_Attachments/Receipts/acme-x-20261219/receipt.txt",
        "vault/99_attachments/RECEIPTS/acme-x-20261219/receipt.png",
        "vault/99_Attachments/Resumes/../Receipts/x/receipt.png",
    ],
)
def test_file_tools_never_write_the_application_state(repo: Path, tool: str, target: str) -> None:
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    result = run_guard(tool, {key: str(repo / target)}, cwd=repo)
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
        "vault/.landed/prep/../intel/x.json",
        "vault/.landed/landed.db",
        "vault/.landed/landed.db-wal",
        "data/LANDED.DB",
    ],
)
def test_file_tools_never_write_the_intel_cache_or_the_database(repo: Path, target: str) -> None:
    for tool in ("Write", "Edit"):
        result = run_guard(tool, {"file_path": str(repo / target)}, cwd=repo)
        assert result.returncode == 2, (tool, target)
        assert "intel search" in result.stderr
    assert run_guard("Read", {"file_path": str(repo / target)}, cwd=repo).returncode == 0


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
    for tool_input, code in (({"command": "git status"}, 0), ({"command": "git push -f"}, 2)):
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
        assert result.returncode == code, result.stderr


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
    for outside in (
        "vault/.landed/intel/0123456789abcdef.md",  # a forged cache entry
        "vault/.landed/intel/0123456789abcdef.json",
        "vault/.landed/intel/search/2026-12-19_acme.json",  # forged search results
        "vault/.landed/landed.db",
        "vault/.landed/x.json",
        "vault/.landed/prep_evil/x.json",
        "vault/.landed/prep/../intel/x.md",
    ):
        for tool in ("Write", "Edit"):
            result = run_guard(tool, {"file_path": str(repo / outside)}, cwd=repo, headless=True)
            assert result.returncode == 2, (tool, outside)
