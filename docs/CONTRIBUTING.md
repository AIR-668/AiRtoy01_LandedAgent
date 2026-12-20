# Contributing to Landed Agent

This file is the binding engineering contract for humans **and** Claude Code sessions/subagents.

## 1. Branch model (Git Flow, single-maintainer edition)

`main` is the stable release branch (it plays the role of `master`; do not create `master`).

| Branch | Purpose | From | Merges into | Rules |
| :--- | :--- | :--- | :--- | :--- |
| `main` | Stable releases (PRO) | — | — | No direct commits (the one-time initialization commit excepted). Only `version/vN` merges in, and only after the maintainer has tested that version and said OK. Each such merge commit gets the final tag of that version (`v1.0.0`, `v1.0.1`, …). |
| `develop` | Integration line (DEV) | `main` | `test`; seeds each `version/vN` once (cut, not merged again) | No direct commits. Only `feature/*` / `fix/*` / `chore/*` merge in. |
| `feature/<module>` | One feature, e.g. `feature/vault-io` | `develop` (or `version/vN`, see below) | the branch it came from | One feature does one thing; delete after merge. |
| `chore/<topic>` | Tooling, docs or cleanup with no behaviour change, e.g. `chore/version-branch-model` | `develop` (or `version/vN`) | the branch it came from | Delete after merge. |
| `test` | Integration testing (FAT) | `develop` | — | Synced from `develop` at every milestone; verification only, never develop on it. |
| `version/vN` | One major version's release line (UAT), e.g. `version/v1` | `develop` | `main` (after the maintainer's OK) + back into `develop` | Long-lived. No direct commits. Candidate tags of that version (`v1.0.0-rc.N`, `v1.0.1-rc.N`) live here; final tags go on `main`. |
| `fix/<issue>` | A bug fix | `version/vN` (or `develop`) | the branch it came from | Delete after merge. |

### Version lines

1. A major version starts by cutting `version/vN` from `develop` and tagging the first release
   candidate on it (`v1.0.0-rc.1`). It is pushed so the maintainer can test it.
2. **`main` is not touched until the maintainer has tested the candidate and said OK.** Then
   set the final `version` (`1.0.0`) on a `chore/release-1.0.0` branch cut from `version/v1` and
   merge it back with `--no-ff`, `git switch main && git merge --no-ff version/v1`, tag `v1.0.0`
   on that merge commit, push both, then merge `version/v1` back into `develop` so fixes made
   during testing are not lost.
3. Smaller versions of the same line (`v1.0.1`, `v1.1.0`) are made on `version/v1`: cut
   `fix/<issue>` or `feature/<name>` from it, merge back with `--no-ff`, and tag a candidate on
   `version/v1` (`v1.0.1-rc.1`). After the maintainer tests it and says OK, merge `version/v1`
   into `main`, tag the final version (`v1.0.1`) on that merge commit, and merge `version/v1`
   back into `develop`, so the fix is not lost on the next line.
   **A final tag (`vX.Y.Z` without `-rc`) is never set on `version/vN`**: it would be pushed with
   the other tags before the maintainer has tested it.
4. The next major version (`version/v2`) is cut from `develop` the same way.

## 2. Commit messages (Conventional Commits)

```
<type>(<scope>): <subject>

<body: WHY, wrapped at 72>

Refs: #<issue>            # or BREAKING CHANGE: ...
```

- `subject`: English, imperative, lower-case first letter, ≤ 72 chars, no trailing period.
- `type`: `feat` · `fix` · `docs` · `style` · `refactor` · `perf` · `test` · `chore` · `ci`
- `scope`: `vault` · `dedup` · `resume` · `excel` · `scout` · `gmail` · `intel` · `apply` · `notify` · `cli` · `config` · `ui` · `claude` · `repo`

Example:

```
feat(resume): add single-page check with pypdf

Overflow info (line count, overflow height) is returned so the tailor
command can shrink low-priority bullets and recompile automatically.

Refs: #12
```

### Per-commit rules

1. One commit = one kind of change (never mix `feat` and `refactor`).
2. One commit solves at most three problems; split otherwise.
3. Fixing a bad commit is allowed **only before it is pushed**: `git commit --amend -m "..."` or `git reset --soft HEAD~1`. Never rewrite pushed `develop`/`main`/`version/*` history, never force-push them, never `git reset --hard`.
4. Every commit passes `ruff` and the relevant tests.

## 3. Merge flow (every feature)

1. `git switch develop && git pull && git switch -c feature/<name>`
2. Small commits, one testable unit at a time.
3. Local gate: `bash scripts/ci_local.sh` (= `ruff check` + `ruff format --check` + `mypy src` + `pytest -q`).
4. Review `git diff develop...HEAD` with the `code-reviewer` subagent (+ `security-reviewer` for Gmail / browser / secrets / file writes, + `ui-ux-designer` for user-visible surfaces). Fix findings.
5. `git push -u origin feature/<name>` and open a PR to `develop` with `gh` using `.github/pull_request_template.md`.
6. When CI is green: merge with a merge commit (`--no-ff`), delete the feature branch.
7. Tick the ToDo in `docs/PROGRESS.md`.

> **Offline fallback.** When GitHub is unreachable or the credentials lack write access, steps 5–6 are replaced by
> `git switch develop && git merge --no-ff feature/<name>` after the local gate passes, and the branch is
> pushed later with `scripts/publish_to_github.sh`. The merge commit message keeps the PR-style summary.

## 4. Versioning (SemVer)

- Target: `v1.0.0`. Pre-releases: `v1.0.0-alpha.N` / `v1.0.0-beta.N` on `develop`, `v1.0.0-rc.N` on `version/v1`, then `v1.0.0` on `main` once the maintainer has tested the candidate.
- After 1.0: feedback-driven features → `v1.1.0`; bug fixes → `v1.0.1` (both made on `version/v1`, candidates tagged there, final tags on `main`); breaking changes → `v2.0.0` (a new `version/v2` from `develop`).
- `pyproject.toml` `version` matches the tag (PEP 440 form, e.g. `1.0.0a1` for `v1.0.0-alpha.1`,
  `1.0.0rc1` for `v1.0.0-rc.1`); the alpha and beta tags of v1.0.0 were made at `1.0.0a0`.
- `CHANGELOG.md` follows *Keep a Changelog*; update `[Unreleased]` at the end of every stage.
- Annotated tags only: `git tag -a v1.0.0-alpha.1 -m "Milestone 1: tailor + excel export"`.

## 5. Code standards

- Python ≥ 3.11, `uv`, `src/` layout, package `landed_agent`.
- `ruff` (lint + format, line length 100), `mypy --strict` on `src/landed_agent`, `pytest` + `pytest-cov` (core modules ≥ 80 % coverage).
- Public functions have type hints and docstrings; data structures are `pydantic` models; logging via `logging` — **never** log email bodies, phone numbers or API keys.
- Every module ships a Python API **and** a `landed` CLI sub-command (`typer` + `rich`). Human-friendly output by default, `--json` for machines. Claude Code slash commands always call the CLI with `--json`.
- Every external call (scrapers, OpenAI, Gmail, search) has a timeout, retries (`tenacity`), rate limiting and is mockable. **Tests never touch the network.**
- No `TODO`/`FIXME` left in code merged to `develop`; open an issue instead.

## 6. Iron rules

1. **Zero résumé fabrication** — every résumé line traces back to a fact ID in `Master_Resume.md`; no PDF without a passing fact audit.
2. **Privacy isolation** — `vault/`, `.env`, `credentials.json`, `token.json`, `*.db` never enter Git; tests and templates use obviously fictional data.
3. **Gmail is read-only** — no code may send, delete, label or mark mail.
4. **No unsupervised applications** — default `APPLY_MODE=assist`; the final submit needs a human; scheduled jobs never apply.
5. **Excel is a read-only derivative** — data only flows vault → Excel.
6. **Tests are offline**; every external call is mockable.
7. **Ask before irreversible operations** — force push, deleting remote branches, rewriting pushed history, deleting real vault data.
8. **Never write third-party APIs from memory** — check current docs/source first (see `docs/research/LIBRARY_APIS.md`).

## 7. Test-data hygiene

Fake secrets in tests must be **assembled at runtime** (e.g. `"sk-" + "x" * 40`) so that no literal key-shaped string is ever committed — corporate and CI secret scanners would (rightly) block it. Fictional people use `example.com` addresses and `555-01xx` phone numbers.
