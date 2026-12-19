# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Repository scaffold: `.gitignore` (vault, secrets, databases), `.editorconfig`, `NOTICE`, README stub.
- Engineering contract `docs/CONTRIBUTING.md` (Git Flow, Conventional Commits, SemVer, iron rules).
- GitHub templates: pull request (with screenshots), issues (bug / feature / ux-feedback), CODEOWNERS.
- Claude Code harness: seven development subagents, `CLAUDE.md` v0, `.claude/settings.json` allow-list
  and a PreToolUse guard hook (secret files, force push, direct commits to `main`/`develop`).
- `.env.example` with every credential documented; ADRs 0001–0004.
- `docs/REFERENCES.md` (reference repos, licenses, borrowing policy) and `docs/DESIGN_SYSTEM.md`.
- Python package foundation: `LandedError` (what / why / fix, stable codes and exit codes), settings
  with masked secrets, design-token terminal UI (`--json`, `--verbose`, ASCII fallback), log
  redaction (emails, CN/international phones, keys, configured secret values), forward-only SQLite
  migrations, OpenAI wrapper with an atomic daily budget reservation; `landed config` and
  `landed llm` commands.
- Privacy gate (`scripts/check_privacy.py`) in pre-commit together with ruff and gitleaks; GitHub
  Actions CI (Python 3.11/3.12, SHA-pinned actions, verified gitleaks); `scripts/ci_local.sh`,
  `scripts/ci_worktree.sh`, `scripts/setup.sh`, `scripts/publish_to_github.sh`.
- Restricted headless daily runner (`scripts/run_daily.sh`, launchd/cron examples) and a dedicated
  Chrome CDP launcher.
- Example Obsidian vault (`vault_template/`) with a fictional candidate, dashboards and plugins.

- Vault IO: job/company/prep note models, byte-preserving frontmatter round trips, atomic and
  exclusive writes, idempotent timelines, status state machine, `landed vault validate | list |
  show | new-job | set-status`.
- SQLite dedup store (normalised URLs + company/title fingerprints), status history, processed
  e-mail ledger (migration v2).
- Read-only Excel tracker `landed export excel` with status colours, score bars, deadline
  highlighting and a funnel chart.

### Security
- Guard hook blocks remote branch deletion, mirror/prune pushes, mutating GitHub API calls,
  `--no-verify`, `git clean -x` and deleting or moving `vault/`; headless mode is an allow-list.
- Untrusted posting text cannot forge note sections or Excel formulas; vault path refs and export
  paths are confined.
