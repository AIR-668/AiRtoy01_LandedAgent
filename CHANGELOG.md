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
