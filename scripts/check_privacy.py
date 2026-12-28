#!/usr/bin/env python3
"""Landed Agent privacy gate: block private data and secrets before they reach git.

Usage:
    check_privacy.py [FILES...]   # pre-commit passes the staged file names
    check_privacy.py --all        # scan every tracked and untracked, non-ignored file

Path rules (case-insensitive; they mirror .gitignore), exit code 1 when a path is:
  * inside ``vault/`` (``vault_template/`` is fine);
  * an environment file: ``.env``, ``.env.*``, ``.env-*``, ``.env_*``, ``.envrc``
    (``.env.example`` is fine);
  * a credential: ``.mcp.json`` (``.mcp.json.example`` is fine), credentials.json, token.json,
    ``*.token.json``, ``client_secret*.json``, ``*.pem``, ``*.key``, ``*.p12``;
  * a database (``*.db``, ``*.db-journal``, ``*.db-wal``, ``*.db-shm``, ``*.sqlite``,
    ``*.sqlite3``, ``*.sqlite-*``) or a runtime artefact (``logs/``, ``.landed/``, ``*.log``);
  * a document or mail export (``*.xlsx``, ``*.xls``, ``*.pdf``, ``*.docx``, ``*.doc``, ``*.eml``,
    ``*.msg``, ``*.ics``, ``*.vcf``) outside the fictional trees ``vault_template/`` and
    ``tests/fixtures/``.

Content rules, applied to every file that decodes as text:
  * key-like secrets (OpenAI, GitHub, Slack, Discord, Feishu, Telegram, Google, Tavily,
    AWS, private key blocks) -- in every file, lockfiles included;
  * real-looking e-mail addresses and phone numbers (NANP, E.164, Chinese mobile,
    trunk-0 landlines) -- in every text file except lockfiles (``uv.lock`` ...);
  * a home folder with a real-looking user name (``/Users/<name>/``, ``/home/<name>/``) -- same
    files, except the planning docs in ``HOME_PATH_EXCLUDED``; placeholder names such as
    ``someone``, ``me``, ``<name>``, ``$USER`` / ``${USER}``, and the shared and CI folders
    ``/Users/Shared`` and ``/home/runner``, are fine (``HOME_PATH_ALLOWED_NAMES``).

Allowlist: example.com/.org/.net, ``*.example`` e-mails, ``noreply@anthropic.com``,
``users.noreply.github.com`` and the fictional ``555-01xx`` phone range.

Escape hatch: a line containing ``privacy-allow`` skips the e-mail, phone and home-folder rules
for that line only; secret rules always apply (assemble test fakes at runtime instead).

Binary files are blocked because they cannot be scanned, except fonts/images in
``src/landed_agent/templates/resume/fonts/`` or ``docs/assets/`` and anything inside the
fictional trees. Files larger than 5 MB are blocked for the same reason.

Stdlib only; works on Python >= 3.9 (macOS system python3).
"""

from __future__ import annotations

import codecs
import fnmatch
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path, PurePosixPath
from typing import NamedTuple

MAX_BYTES = 5 * 1024 * 1024
BINARY_SNIFF_BYTES = 8192
ESCAPE_MARKER = "privacy-allow"
REPO_ROOT = Path(__file__).resolve().parent.parent

# Lockfiles hold thousands of hashes and upstream author metadata: secrets only, no PII rules.
LOCKFILE_NAMES = {
    "uv.lock", "package-lock.json", "poetry.lock", "pnpm-lock.yaml", "yarn.lock", "pdm.lock",
    "pipfile.lock", "cargo.lock",
}  # fmt: skip

# Trees that hold fictional data by policy: document types are allowed, text is still scanned.
FICTIONAL_TREES = ("vault_template/", "tests/fixtures/")
# Known-binary assets that may skip the content scan (only when they really are binary).
BINARY_ASSET_TREES = ("src/landed_agent/templates/resume/fonts/", "docs/assets/")
BINARY_ASSET_SUFFIXES = {
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".avif", ".bmp",
}  # fmt: skip

ENV_FILE_ALLOWED = {".env.example"}
ENV_FILE_GLOBS = (".env", ".env.*", ".env-*", ".env_*", ".envrc", ".envrc.*")
FORBIDDEN_DIRS = {"logs", ".landed"}  # like .gitignore `logs/`: any depth
CREDENTIAL_GLOBS = (
    ".mcp.json",
    "credentials.json",
    "token.json",
    "*.token.json",
    "client_secret*.json",
    "*.pem",
    "*.key",
    "*.p12",
)
DATA_GLOBS = (
    "*.db",
    "*.db-journal",
    "*.db-wal",
    "*.db-shm",
    "*.sqlite",
    "*.sqlite3",
    "*.sqlite-*",
    "*.log",
)
DOCUMENT_SUFFIXES = {".xlsx", ".xls", ".pdf", ".docx", ".doc", ".eml", ".msg", ".ics", ".vcf"}


class Finding(NamedTuple):
    path: str
    line: int  # 0 for path-level findings
    rule: str
    fix: str


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


SECRET_RULES = (
    ("OpenAI API key", _rx(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}")),
    ("GitHub token", _rx(r"\b(?:gh[pos]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("Slack token", _rx(r"\bxox[abpr]-[A-Za-z0-9-]{10,}")),
    ("Slack webhook URL", _rx(r"hooks\.slack\.com/services/[A-Za-z0-9/_-]{10,}")),
    (
        "Discord webhook URL",
        _rx(r"discord(?:app)?\.com/api/webhooks/\d{5,}/[A-Za-z0-9_-]{10,}"),
    ),
    (
        "Feishu/Lark bot webhook",
        _rx(r"open\.(?:feishu|larksuite)\.(?:cn|com)/open-apis/bot/v2/hook/[0-9a-fA-F-]{20,}"),
    ),
    ("Telegram bot token", _rx(r"(?<![\w:])\d{8,10}:[A-Za-z0-9_-]{35}(?![\w-])")),
    ("Google OAuth client secret", _rx(r"\bGOCSPX-[A-Za-z0-9_-]{10,}")),
    ("Google OAuth refresh token", _rx(r"\b1//0[A-Za-z0-9_-]{20,}")),
    ("Google OAuth access token", _rx(r"\bya29\.[A-Za-z0-9_-]{20,}")),
    ("Tavily API key", _rx(r"\btvly-[A-Za-z0-9_-]{10,}")),
    ("AWS access key id", _rx(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Private key block", _rx(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")),
)

# A home folder names its owner: /Users/<name>/ (macOS) and /home/<name>/ (Linux), also at the
# end of a path (`cd /Users/<name>`). Not inside a longer path or URL (`…/src/home/x/`); the
# name runs up to the next `/`, space, quote or bracket.
HOME_PATH_RX = _rx(r"(?<![\w.~-])/(?:Users|home)/([^/\s\"'`)\]]+)")
# Placeholders, plus the shared and CI folders (``/Users/Shared``, ``/home/runner``).
HOME_PATH_ALLOWED_NAMES = {
    "someone",
    "me",
    "x",
    "a",
    "example",
    "you",
    "user",
    "<name>",
    "<user>",
    "USER",
    "$USER",
    "${USER}",
    "Shared",
    "runner",
}
# Planning docs written before this rule, whose examples are kept as they were (DESIGN.md and
# the v1.0.0 roadmap quote paths from the design discussion); everything else is scanned.
HOME_PATH_EXCLUDED = {"docs/DESIGN.md", "docs/ROADMAP_v1.0.0.md"}

EMAIL_RX = _rx(r"(?<![\w.%+-])([A-Za-z0-9][A-Za-z0-9._%+-]*)@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})\b")
ALLOWED_EMAIL_DOMAINS = {"example.com", "example.org", "example.net", "users.noreply.github.com"}
ALLOWED_EMAILS = {"noreply@anthropic.com"}
ALLOWED_EMAIL_LOCALS_AT = {("git", "github.com"), ("git", "gitlab.com")}  # ssh remotes


class PhoneRule(NamedTuple):
    name: str
    rx: re.Pattern[str]
    min_digits: int
    max_digits: int


# Ordered from most to least specific; a match overlapping an earlier phone is not re-reported.
# (Format notes use x for digits so this file passes its own scan.)
PHONE_RULES = (
    # E.164: "+", a country code that never starts with 0, 8-15 digits in total, single
    # optional separators and an optional "(0)" / "(area)" group: +1xxxxxxxxxx, +xx xxx xxxx xxxx.
    PhoneRule(
        "E.164",
        _rx(r"(?<![\w+])\+[1-9]\d{0,2}(?:[\s.-]?\(\d{1,4}\))?(?:[\s.-]?\d){5,14}(?!\d)"),
        8,
        15,
    ),
    # NANP: (xxx) xxx-xxxx, xxx-xxx-xxxx, xxx.xxx.xxxx, +1 xxx xxx xxxx.
    PhoneRule(
        "NANP",
        _rx(
            r"(?<![\w.+-])(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{3}\)[\s.-]?|\d{3}[\s.-])"
            r"\d{3}[\s.-]\d{4}(?![\w-])"
        ),
        10,
        13,
    ),
    # Chinese mobile: 1[3-9]x xxxx xxxx with optional space/hyphen groups (CJK may touch it).
    PhoneRule(
        "CN mobile",
        _rx(r"(?<![A-Za-z0-9_.+-])1[3-9]\d(?:[\s-]?\d{4}){2}(?![A-Za-z0-9_]|\.\d)"),
        11,
        11,
    ),
    # Grouped landline with a trunk 0: 0xx xxxx xxxx, 0xx-xxxxxxxx, 0xxx-xxxx xxxx, 0x xx xx xx xx.
    PhoneRule(
        "landline",
        _rx(r"(?<![\w.+-])0\d{1,4}(?:[\s.-]\d{2,8}){1,4}(?![\w:-]|\.\d)"),
        9,
        12,
    ),
)
_TRAILING_GROUP_RX = _rx(r"[\s.-]\(?\d+\)?$")


def _digits(raw: str) -> str:
    return re.sub(r"\D", "", raw)


def _drop_last_group(s: str) -> str | None:
    m = _TRAILING_GROUP_RX.search(s)
    return s[: m.start()] if m else None


def _fit_phone(raw: str, rule: PhoneRule) -> str | None:
    """Drop trailing digit groups glued on by a space until the digit count fits the rule.

    A fictional 555-01xx number followed by another number (a year, a date) is cut back to
    the fictional part, so it stays allowed while the rest of the line is still scanned.
    """
    s: str | None = raw
    while s is not None and len(_digits(s)) > rule.max_digits:
        s = _drop_last_group(s)
    if s is None or len(_digits(s)) < rule.min_digits:
        return None
    shorter: str | None = s
    while shorter is not None and len(_digits(shorter)) >= rule.min_digits:
        if _is_fictional_phone(shorter):
            return shorter
        shorter = _drop_last_group(shorter)
    return s


def _is_fictional_phone(raw: str) -> bool:
    digits = _digits(raw)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        return False
    # (555) 01xx-xxxx style and 123-555-01xx style
    return (digits[0:3] == "555" and digits[3:5] == "01") or (
        digits[3:6] == "555" and digits[6:8] == "01"
    )


def _real_phones(line: str) -> list[str]:
    """Return the real-looking phone numbers on one line (fictional ones are dropped)."""
    claimed: list[tuple[int, int]] = []
    real: list[str] = []
    for rule in PHONE_RULES:
        for m in rule.rx.finditer(line):
            start = m.start()
            if any(start < e and s < m.end() for s, e in claimed):
                continue
            phone = _fit_phone(m.group(0), rule)
            if phone is None:
                continue
            claimed.append((start, start + len(phone)))
            if not _is_fictional_phone(phone):
                real.append(phone)
    return real


def _email_allowed(local: str, domain: str) -> bool:
    d = domain.lower()
    addr = f"{local}@{d}".lower()
    return (
        addr in ALLOWED_EMAILS
        or d in ALLOWED_EMAIL_DOMAINS
        or d.endswith(".example")
        or (local.lower(), d) in ALLOWED_EMAIL_LOCALS_AT
    )


def _normalise(rel: str) -> str:
    posix = rel.replace("\\", "/")
    while posix.startswith("./"):
        posix = posix[2:]
    return posix


def _in_tree(rel: str, trees: Iterable[str]) -> bool:
    return any(rel.startswith(tree) for tree in trees)


def _matches(name: str, globs: Iterable[str]) -> str | None:
    return next((g for g in globs if fnmatch.fnmatchcase(name, g)), None)


def check_path(rel: str) -> Finding | None:
    """Return a finding when the repo-relative path must never be committed.

    Matching is case-insensitive (``Vault/``, ``.ENV`` and ``Token.json`` are blocked);
    the exemptions (``.env.example``, the fictional trees) match exactly.
    """
    rel = _normalise(rel)
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if not parts:
        return None
    lowered = [p.lower() for p in parts]
    name, low_name = parts[-1], lowered[-1]
    glob = _matches(low_name, CREDENTIAL_GLOBS + DATA_GLOBS)
    suffix = PurePosixPath(low_name).suffix
    rules = (
        (
            lowered[0] == "vault",
            "path inside vault/ (your private data)",
            "never commit vault/; `git rm --cached` it. Use vault_template/ for fakes.",
        ),
        (
            name not in ENV_FILE_ALLOWED and _matches(low_name, ENV_FILE_GLOBS) is not None,
            "environment file with secrets",
            "keep it untracked (`git rm --cached`); put placeholders in .env.example instead.",
        ),
        (
            bool(set(lowered[:-1]) & FORBIDDEN_DIRS),
            "runtime artefact (logs/ or .landed/)",
            "logs and local state stay on this machine; `git rm --cached` and keep ignored.",
        ),
        (
            glob is not None,
            f"forbidden file type ({glob})",
            "credentials, keys, databases and logs must stay local; `git rm --cached` and "
            "keep them ignored (commit a `.example` placeholder instead).",
        ),
        (
            suffix in DOCUMENT_SUFFIXES and not _in_tree(rel, FICTIONAL_TREES),
            f"document or mail export ({suffix}) outside the fictional trees",
            "real résumés, trackers, e-mails and calendars stay in vault/; fictional samples "
            "belong in vault_template/ or tests/fixtures/.",
        ),
    )
    for hit, rule, fix in rules:
        if hit:
            return Finding(rel, 0, rule, fix)
    return None


def _wants_pii_scan(rel: str) -> bool:
    return PurePosixPath(_normalise(rel)).name.lower() not in LOCKFILE_NAMES


def _decode(data: bytes) -> str | None:
    """Decode file bytes as text, or return None when they look binary."""
    if data.startswith(codecs.BOM_UTF8):
        return data[len(codecs.BOM_UTF8) :].decode("utf-8", errors="replace")
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return data.decode("utf-32", errors="replace")
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    if b"\x00" in data[:BINARY_SNIFF_BYTES]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        # Legacy-encoded text (cp1252, GBK...): e-mails, phones and keys are ASCII anyway.
        return data.decode("latin-1")


def _binary_allowed(rel: str) -> bool:
    if _in_tree(rel, FICTIONAL_TREES):
        return True
    suffix = PurePosixPath(rel).suffix.lower()
    return _in_tree(rel, BINARY_ASSET_TREES) and suffix in BINARY_ASSET_SUFFIXES


def check_text(rel: str, text: str, scan_pii: bool = True) -> list[Finding]:
    """Scan decoded text; pure function used by the file scanner and the tests."""
    out: list[Finding] = []
    scan_home = scan_pii and _normalise(rel) not in HOME_PATH_EXCLUDED
    for lineno, line in enumerate(text.splitlines(), start=1):
        for label, rx in SECRET_RULES:
            if rx.search(line):
                out.append(
                    Finding(
                        rel,
                        lineno,
                        f"{label} detected",
                        "remove it, rotate the key if it was real and load it from .env; "
                        'test fakes are assembled at runtime ("sk-" + "x" * 40). '
                        f"`{ESCAPE_MARKER}` does not apply to secrets.",
                    )
                )
        if not scan_pii or ESCAPE_MARKER in line:
            continue
        for m in EMAIL_RX.finditer(line):
            if not _email_allowed(m.group(1), m.group(2)):
                out.append(
                    Finding(
                        rel,
                        lineno,
                        "real-looking e-mail address",
                        "use an @example.com address "
                        f"(or append `{ESCAPE_MARKER}` if it is intentionally public).",
                    )
                )
        out.extend(
            Finding(
                rel,
                lineno,
                "real-looking phone number",
                "use the fictional 555-01xx range, e.g. +1 (555) 010-0142 "
                f"(or append `{ESCAPE_MARKER}`).",
            )
            for _ in _real_phones(line)
        )
        if scan_home:
            out.extend(
                Finding(
                    rel,
                    lineno,
                    "home folder with a real-looking user name",
                    "write `~/…` or a placeholder such as `/Users/someone/…` instead "
                    f"(or append `{ESCAPE_MARKER}`).",
                )
                for m in HOME_PATH_RX.finditer(line)
                if m.group(1) not in HOME_PATH_ALLOWED_NAMES
            )
    return out


def _scan_bytes(rel: str, data: bytes) -> list[Finding]:
    text = _decode(data)
    if text is not None:
        return check_text(rel, text, scan_pii=_wants_pii_scan(rel))
    if _binary_allowed(rel):
        return []
    return [
        Finding(
            rel,
            0,
            "binary file the gate cannot scan",
            "keep exports and documents out of git; fonts go in "
            f"{BINARY_ASSET_TREES[0]}, images in {BINARY_ASSET_TREES[1]}, fictional "
            "binary samples in tests/fixtures/ or vault_template/.",
        )
    ]


def scan_file(path: Path, rel: str) -> list[Finding]:
    """Scan one file on disk (path rules first, then content)."""
    rel = _normalise(rel)
    pf = check_path(rel)
    if pf:
        return [pf]  # no need to read forbidden files' content
    try:
        if path.is_symlink():
            # git stores only the link target, so that string is what gets committed.
            return check_text(rel, str(path.readlink()), scan_pii=True)
        if not path.is_file():
            return []  # directories (submodules) carry no content of their own
        if path.stat().st_size > MAX_BYTES:
            return [
                Finding(
                    rel,
                    0,
                    f"file larger than {MAX_BYTES // (1024 * 1024)} MB cannot be scanned",
                    "keep large exports and data dumps out of git.",
                )
            ]
        data = path.read_bytes()
    except OSError as exc:
        return [Finding(rel, 0, f"file cannot be read ({type(exc).__name__})", "fix permissions.")]
    return _scan_bytes(rel, data)


def _relative(arg: str) -> str:
    p = Path(arg)
    if p.is_absolute():
        try:
            return p.resolve().relative_to(REPO_ROOT).as_posix()
        except ValueError:
            return p.as_posix()
    return _normalise(p.as_posix())


def repo_files() -> list[str]:
    """Tracked files plus untracked files that .gitignore does not exclude."""
    res = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=REPO_ROOT,
        capture_output=True,
        check=True,
    )
    names = res.stdout.decode("utf-8", "replace").split("\0")
    return sorted({f for f in names if f})


def run(files: Iterable[str]) -> list[Finding]:
    findings: list[Finding] = []
    for f in files:
        rel = _relative(f)
        given = Path(f)
        path = given if given.is_absolute() else REPO_ROOT / rel
        if not (path.exists() or path.is_symlink()):
            path = given
        if not (path.exists() or path.is_symlink()):
            continue  # staged deletion: removing a file is always fine
        findings.extend(scan_file(path, rel))
    return findings


def main(argv: Sequence[str] | None = None) -> int:
    # A redirected Windows stream may use an ANSI encoding that cannot print the result
    # symbols or non-ASCII filenames. Do not change a caller's substituted text buffer.
    if sys.platform == "win32" and not sys.stdout.isatty():
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="backslashreplace")
    args = list(sys.argv[1:] if argv is None else argv)
    use_color = sys.stdout.isatty()
    green, red, dim, reset = (
        ("\033[32m", "\033[31m", "\033[2m", "\033[0m") if use_color else ("", "", "", "")
    )
    if "-h" in args or "--help" in args:
        print(__doc__)
        return 0
    if "--all" in args:
        try:
            files = repo_files()
        except (subprocess.CalledProcessError, FileNotFoundError, OSError) as exc:
            print(f"{red}✗{reset} cannot list repository files via git: {exc}")
            return 2
    else:
        files = [a for a in args if not a.startswith("-")]
    findings = run(files)
    for f in findings:
        loc = f"{f.path}:{f.line}" if f.line else f.path
        print(f"{red}✗{reset} {loc}  [{f.rule}]\n    fix: {f.fix}")
    if findings:
        print(
            f"{red}✗ privacy check failed:{reset} {len(findings)} finding(s) in {len(files)} files"
        )
        return 1
    print(f"{green}✓{reset} privacy check passed {dim}({len(files)} file(s) scanned){reset}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
