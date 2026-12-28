"""Tests for scripts/check_privacy.py.

Fake secrets, real-looking e-mails and real-looking phone numbers are assembled at runtime on
purpose: this file is itself scanned by the gate, gitleaks and a local secret-scanning hook.
Everything the gate must *allow* is written literally, so the file doubles as a regression check.
"""

from __future__ import annotations

import importlib.util
import io
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "check_privacy.py"
PHONE = "real-looking phone number"
EMAIL = "real-looking e-mail address"
BINARY = "binary file the gate cannot scan"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_privacy", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cp = _load()

REAL_EMAIL = "jane.roe" + "@" + "gmail.com"
CN_MOBILE = "138" + "12345678"


def rules(text: str, rel: str = "sample.md") -> list[str]:
    return [f.rule for f in cp.check_text(rel, text)]


def scan(tmp_path: Path, rel: str, data: bytes | str) -> list[str]:
    """Write `data` under tmp_path and scan it as if it lived at repo path `rel`."""
    f = tmp_path / Path(rel).name
    if isinstance(data, str):
        f.write_text(data, encoding="utf-8")
    else:
        f.write_bytes(data)
    return [x.rule for x in cp.scan_file(f, rel)]


# ── path rules ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "rel",
    [
        "vault/01_Profile_Base/Master_Resume.md",
        ".env",
        ".env.local",
        "credentials.json",
        "token.json",
        "data/state.db",
        "data/state.sqlite3",
        "client_secret_123.json",
        # case-insensitive
        "Vault/x.md",
        "VAULT/02_Jobs/acme.md",
        ".ENV",
        ".Env.Local",
        "Token.json",
        "Credentials.JSON",
        "Data.DB",
        "Client_Secret_9.JSON",
        # mirrors .gitignore
        ".envrc",
        "deploy/.envrc",
        ".env-production",
        ".env_local",
        "docker/.env",
        ".mcp.json",
        "certs/server.pem",
        "deploy/id.key",
        "keys/client.p12",
        "gmail.token.json",
        "logs/run.txt",
        "logs/2026-12-19/agent.jsonl",
        "src/logs/trace.json",
        ".landed/state.json",
        "agent.log",
        "debug.LOG",
        "state.sqlite",
        "state.db-wal",
        "state.db-shm",
        "state.db-journal",
    ],
)
def test_forbidden_paths_blocked(rel: str) -> None:
    assert cp.check_path(rel) is not None


@pytest.mark.parametrize(
    "rel",
    [
        "tracker.xlsx",
        "exports/old.xls",
        "docs/resume.pdf",
        "cv.docx",
        "cv.doc",
        "inbox/offer.eml",
        "inbox/offer.msg",
        "interview.ics",
        "recruiter.vcf",
        "Tracker.XLSX",
        "src/landed_agent/templates/resume/sample.pdf",
        "Tests/Fixtures/sample.pdf",  # exemptions are exact-case
    ],
)
def test_documents_blocked_outside_fictional_trees(rel: str) -> None:
    found = cp.check_path(rel)
    assert found is not None
    assert "document or mail export" in found.rule


@pytest.mark.parametrize(
    "rel",
    [
        "vault_template/01_Profile_Base/Master_Resume.example.md",
        ".env.example",
        ".mcp.json.example",
        "src/landed_agent/vault/io.py",
        "src/landed_agent/logging_setup.py",
        "docs/README.md",
        "scripts/launchd/crontab.example",
        "vault_template/99_Attachments/Exports/tracker.xlsx",
        "vault_template/99_Attachments/Resumes/sample.pdf",
        "tests/fixtures/mail/offer.eml",
        "tests/fixtures/calendar/interview.ics",
        "tests/fixtures/contacts/recruiter.vcf",
        "tests/fixtures/resume/sample.docx",
        "src/landed_agent/templates/resume/fonts/SourceSans3-Regular.woff2",
        "docs/assets/logo.png",
    ],
)
def test_allowed_paths(rel: str) -> None:
    assert cp.check_path(rel) is None


# ── secrets (assembled at runtime) ───────────────────────────────────────────
SECRETS = {
    "openai": "sk-" + "A1b2" * 10,
    "openai-proj": "sk-" + "proj-" + "A1b2" * 10,
    "github-ghp": "gh" + "p_" + "x" * 36,
    "github-gho": "gh" + "o_" + "y" * 36,
    "github-ghs": "gh" + "s_" + "z" * 36,
    "github-pat": "github" + "_pat_" + "Q1" * 15,
    "slack-token": "xo" + "xb-" + "1234567890-" + "abcdefghij",
    "slack-hook": "https://hooks." + "slack.com/services/" + "T000/B000/" + "a" * 20,
    "discord": "https://discord." + "com/api/webhooks/" + "1234567890/" + "a" * 30,
    "feishu": "https://open."
    + "feishu.cn/open-apis/bot/v2/hook/"
    + "12345678-1234-1234-1234-123456789abc",
    "telegram": "123456789" + ":" + "A" * 35,
    "gcp-secret": "GOC" + "SPX-" + "a" * 28,
    "gcp-refresh": "1/" + "/0" + "g" * 40,
    "gcp-access": "ya" + "29." + "a" * 40,
    "tavily": "tv" + "ly-" + "dev" * 8,
    "aws": "AK" + "IA" + "ABCDEFGHIJKLMNOP",
    "pem": "-----BEGIN " + "RSA PRIVATE KEY-----",
}


@pytest.mark.parametrize("name", sorted(SECRETS))
def test_secret_families_blocked(name: str) -> None:
    assert rules(f"value = {SECRETS[name]}"), name


def test_short_sk_not_flagged() -> None:
    assert rules("see the sk-learn docs and sk-short") == []


def test_secrets_flagged_even_in_lockfile_style_files() -> None:
    found = cp.check_text("uv.lock", SECRETS["openai"], scan_pii=False)
    assert found
    assert found[0].line == 1


# ── e-mails ──────────────────────────────────────────────────────────────────
def test_real_looking_email_blocked() -> None:
    assert rules("contact " + REAL_EMAIL) == [EMAIL]


@pytest.mark.parametrize(
    "addr",
    [
        "jane@example.com",
        "a.b@example.org",
        "x@example.net",
        "me@mail.example",
        "noreply@anthropic.com",
        "1234+octocat@users.noreply.github.com",
        "git@github.com",
    ],
)
def test_email_allowlist(addr: str) -> None:
    assert rules(f"mail {addr} now") == []


def test_package_pins_are_not_emails() -> None:
    assert rules("uses: actions/checkout@v6 and ruff@0.17.8") == []


# ── phones ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "phone",
    [
        "+1 (555) 010-0142",
        "555-0142 office",
        "(555) 010-0142",
        "555.010.0142",
        "555-010-0142",
        "+1-555-010-0199",
        "+15550100142",
        "+1 555 010 0142 2026-12-19",  # fictional number followed by a date
    ],
)
def test_fictional_phones_allowed(phone: str) -> None:
    assert rules(f"call {phone}") == []


@pytest.mark.parametrize(
    "phone",
    [
        "+1 (415) " + "867-5309",
        "415-" + "867-5309",
        "+86 138 " + "0013 8000",
        # E.164 without separators / with a country code
        "+1415" + "5552671",
        "+86 " + CN_MOBILE,
        "+86" + CN_MOBILE,
        "+49 30 " + "12345678",
        # Chinese mobile, plain or grouped, also glued to CJK text
        CN_MOBILE,
        "138-" + "1234-5678",
        "138 " + "1234 5678",
        "手机" + CN_MOBILE,
        # trunk-0 landlines
        "020 " + "7946 0958",
        "+44 (0)20 " + "7946 0958",
        "010-" + "12345678",
        "0755-" + "8888 8888",
        "01 23 " + "45 67 89",
        "020 7946 " + "0958 2026",  # trailing number must not hide the phone
    ],
)
def test_real_looking_phones_blocked(phone: str) -> None:
    assert PHONE in rules(f"call {phone}")


def test_one_finding_per_phone() -> None:
    assert rules("call +1-415-" + "867-5309") == [PHONE]


def test_fictional_phone_does_not_hide_a_real_one() -> None:
    assert rules("+1 555 010 0142 " + "138 " + "1234 5678") == [PHONE]


@pytest.mark.parametrize(
    "text",
    [
        "date 2026-12-19 and 2026/12/19 12:30:45",
        "iso 2026-12-19T12:30:45.123456+08:00 and 2026-12-19 13:45:12Z",
        "eu date 01-12-2026 10:30 and 01.12.2026",
        "version 1.0.0a0, 3.11.9, v10.4.2, gitleaks 8.30.1",
        "ip 198.51.100.123 and 192.0.2.1:8443 and example.com:8080",
        "sha " + "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        "uuid 01234567-89ab-cdef-0123-456789abcdef",
        "id 1234567890123456",
        "timestamp 1766102400 and ms 1766102400123",
        "float 0.13812345678 and tz +0800",
        "job_id tailspin-payments-senior-backend-engineer-20261210",
        "job_id tailspin-payments-senior-backend-engineer-payments-core-20261210",
        "slug tailspin-4012345678",
        "tel filter select('in', '+0123456789')",
    ],
)
def test_dates_versions_hashes_ids_not_flagged(text: str) -> None:
    assert rules(text) == []


def test_committed_fixtures_and_templates_pass() -> None:
    trees = ("tests/fixtures", "vault_template", "src/landed_agent/templates")
    files = [p for tree in trees for p in (REPO_ROOT / tree).rglob("*") if p.is_file()]
    if not files:
        pytest.skip("no fixture or template trees in this checkout yet")
    assert cp.run(str(p) for p in files) == []


# ── home folders with a user name ────────────────────────────────────────────
HOME = "home folder with a real-looking user name"
# Real-looking names are assembled at runtime so this file passes its own scan.
MAC_HOME = "/" + "Users" + "/" + "jdoe"
LINUX_HOME = "/" + "home" + "/" + "avery"


@pytest.mark.parametrize(
    "text",
    [
        MAC_HOME + "/Documents/landed",
        LINUX_HOME + "/.config/landed",
        "cd " + MAC_HOME,
        '"' + MAC_HOME + '/vault"',
        "(" + LINUX_HOME + ")",
        "`" + MAC_HOME + "/x`",
    ],
)
def test_home_folder_with_a_user_name_blocked(text: str) -> None:
    assert rules(text) == [HOME]


@pytest.mark.parametrize(
    "text",
    [
        "/Users/someone/vault",
        "/Users/me/Documents",
        "/Users/x/a",
        "/home/a/b",
        "/Users/example/vault",
        "/home/you/.landed",
        "/Users/<name>/Library",
        "/Users/USER/x",
        "/home/$USER/x",
        "/home/${USER}/x",
        "/home/user/project",
        "/Users/<user>/vault",
        "/Users/Shared/landed",
        "/home/runner/work/landed",
        "~/Documents/vault",
        "https://example.com/home/jdoe/page",
        "src/home/jdoe/x",
        "/home/",
    ],
)
def test_home_folder_placeholders_allowed(text: str) -> None:
    assert rules(text) == []


def test_home_folder_rule_skips_excluded_docs_lockfiles_and_privacy_allow(
    tmp_path: Path,
) -> None:
    line = "see " + MAC_HOME + "/vault"
    for rel in sorted(cp.HOME_PATH_EXCLUDED):
        assert rules(line, rel=rel) == [], rel
    assert {"docs/DESIGN.md", "docs/ROADMAP_v1.0.0.md"} == cp.HOME_PATH_EXCLUDED
    assert rules(line, rel="docs/dev/INTERFACES.md") == [HOME]
    assert rules(line + "  # privacy-allow") == []
    lock = tmp_path / "uv.lock"
    lock.write_text(line + "\n", encoding="utf-8")
    assert cp.scan_file(lock, "uv.lock") == []


# ── escape hatch: PII only, never secrets ────────────────────────────────────
def test_privacy_allow_skips_pii_on_that_line() -> None:
    assert rules("mail " + REAL_EMAIL + "  # privacy-allow") == []
    assert rules("call " + CN_MOBILE + " privacy-allow") == []
    assert rules("ok privacy-allow\nmail " + REAL_EMAIL) == [EMAIL]


def test_privacy_allow_never_exempts_secrets() -> None:
    line = 'KEY="' + "sk-" + "x" * 40 + '"  # privacy-allow'
    assert rules(line) == ["OpenAI API key detected"]


@pytest.mark.parametrize("name", sorted(SECRETS))
def test_privacy_allow_never_exempts_any_secret_family(name: str) -> None:
    assert rules(f"value = {SECRETS[name]}  # privacy-allow"), name


# ── file scanning ────────────────────────────────────────────────────────────
def test_scan_file_reports_line_numbers(tmp_path: Path) -> None:
    f = tmp_path / "notes.md"
    f.write_text("clean\nclean\nreach me at " + "x.y" + "@" + "gmail.com\n", encoding="utf-8")
    found = cp.scan_file(f, "notes.md")
    assert [x.line for x in found] == [3]


@pytest.mark.parametrize(
    "rel",
    [
        "data/export.jsonl",
        "data/feed.xml",
        "data/sheet.tsv",
        "notebooks/explore.ipynb",
        "notes/raw",
        ".editorconfig",
        "tests/fixtures/mail/offer.eml",
        "tests/fixtures/calendar/interview.ics",
        "tests/fixtures/contacts/recruiter.vcf",
        "vault_template/02_Jobs/acme.md",
    ],
)
def test_every_text_file_is_pii_scanned(tmp_path: Path, rel: str) -> None:
    assert scan(tmp_path, rel, "From: " + REAL_EMAIL + "\n") == [EMAIL]


@pytest.mark.parametrize("rel", ["tracker.xlsx", "docs/resume.pdf", "cv.docx"])
def test_binary_documents_outside_fictional_trees_blocked(tmp_path: Path, rel: str) -> None:
    found = scan(tmp_path, rel, b"PK\x03\x04\x00\x00" + REAL_EMAIL.encode())
    assert len(found) == 1
    assert "document or mail export" in found[0]


def test_unknown_binary_blocked(tmp_path: Path) -> None:
    assert scan(tmp_path, "blob.bin", b"\x00\x01" + SECRETS["openai"].encode()) == [BINARY]
    assert scan(tmp_path, "docs/screenshot.png", b"\x89PNG\r\n\x1a\n\x00") == [BINARY]


@pytest.mark.parametrize(
    "rel",
    [
        "src/landed_agent/templates/resume/fonts/Fake-Regular.woff2",
        "docs/assets/logo.png",
        "tests/fixtures/resume/sample.pdf",
        "vault_template/99_Attachments/Exports/tracker.xlsx",
    ],
)
def test_known_binaries_skipped(tmp_path: Path, rel: str) -> None:
    assert scan(tmp_path, rel, b"wOF2\x00\x01\x00\x00" + REAL_EMAIL.encode()) == []


def test_text_disguised_as_font_is_scanned(tmp_path: Path) -> None:
    rel = "src/landed_agent/templates/resume/fonts/Fake-Regular.woff2"
    assert scan(tmp_path, rel, "contact " + REAL_EMAIL) == [EMAIL]


def test_non_utf8_text_is_scanned(tmp_path: Path) -> None:
    latin1 = ("Résumé de " + REAL_EMAIL).encode("latin-1")
    assert scan(tmp_path, "legacy.txt", latin1) == [EMAIL]
    utf16 = ("mail " + REAL_EMAIL).encode("utf-16")
    assert scan(tmp_path, "export.csv", utf16) == [EMAIL]


def test_large_file_blocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cp, "MAX_BYTES", 64)
    found = scan(tmp_path, "big.txt", "a" * 100)
    assert len(found) == 1
    assert "cannot be scanned" in found[0]


def test_symlink_scans_only_the_link_target(tmp_path: Path) -> None:
    target = tmp_path / "private.md"
    target.write_text("mail " + REAL_EMAIL, encoding="utf-8")
    link = tmp_path / "link.md"
    link.symlink_to(target)
    assert cp.scan_file(link, "link.md") == []


def test_lockfile_skips_pii_rules(tmp_path: Path) -> None:
    f = tmp_path / "uv.lock"
    f.write_text("author = " + "someone" + "@" + "gmail.com\n", encoding="utf-8")
    assert cp.scan_file(f, "uv.lock") == []


# ── CLI ──────────────────────────────────────────────────────────────────────
def test_main_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    good = tmp_path / "good.md"
    good.write_text("hello a@example.com\n", encoding="utf-8")
    bad = tmp_path / "bad.md"
    bad.write_text(SECRETS["github-ghp"] + "\n", encoding="utf-8")
    assert cp.main([str(good)]) == 0
    assert cp.main([str(bad)]) == 1
    out = capsys.readouterr().out
    assert "GitHub token" in out
    assert "fix:" in out


def test_windows_pipe_keeps_both_privacy_results_in_utf8(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cp, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    pipe = io.BytesIO()
    output = io.TextIOWrapper(pipe, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", output)
    note = tmp_path / "résumé.md"
    note.write_text("Sample", encoding="utf-8")
    assert cp.main([str(note)]) == 0
    note.write_text(REAL_EMAIL, encoding="utf-8")
    assert cp.main([str(note)]) == 1
    output.flush()
    text = pipe.getvalue().decode("utf-8")
    assert "✓ privacy check passed" in text
    assert "✗ privacy check failed" in text
    assert note.name in text and REAL_EMAIL not in text


def test_repo_files_lists_tracked_and_untracked_not_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
    for name in ("tracked.md", "untracked.md", "ignored.txt"):
        (tmp_path / name).write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.md"], cwd=tmp_path, check=True)
    monkeypatch.setattr(cp, "REPO_ROOT", tmp_path)
    assert cp.repo_files() == [".gitignore", "tracked.md", "untracked.md"]


def test_main_all_scans_untracked_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "notes.md").write_text("mail " + REAL_EMAIL + "\n", encoding="utf-8")
    monkeypatch.setattr(cp, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(cp, "repo_files", lambda: ["notes.md"])
    assert cp.main(["--all"]) == 1
    assert "notes.md:1" in capsys.readouterr().out
