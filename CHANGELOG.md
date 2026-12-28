# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed
- Windows diagnostics suggest PowerShell commands for missing vaults, profile files and
  configuration. They also confirm a configured time zone when only a local offset is available.
- Repeating a note update preserves unchanged CRLF sections. Briefing links use Obsidian path
  separators on every platform. Windows detects circular output links before writing a file.
- The dashboard now has one title and more room for tables. Its seven-day list keeps overdue
  deadlines and omits past interviews, which remain in the job history.
- Upgrades no longer put back the example notes a user deleted. `scripts/setup.sh` copies the
  whole `vault_template/` only into a missing or empty `vault/`; once the vault has anything in
  it, missing folders are created again (empty) and only missing files outside the note folders
  (`02_Jobs`, `03_Companies`, `04_Interviews`, `05_Daily_Briefings`, `STAR_Stories`) are
  copied. The Windows install and upgrade steps in `docs/DEPLOY_GUIDE.md` use one PowerShell
  command that does the same (`robocopy … /XF *`, then `robocopy … /XD`), and
  `docs/USER_GUIDE.md` says how to delete the examples. For a vault outside the repository
  (`LANDED_VAULT_PATH`) that lost some folders, `landed doctor` now suggests creating just those
  (`mkdir -p …`) instead of copying the template again. The rc.2 checklist gains M49 and W31.
- `docs/RC2_TEST_CHECKLIST.md`: M2, M47, W2 and W30 install with `uv sync --all-extras` (a plain
  `uv sync` leaves out Playwright and the other optional groups, so W5 failed); M19, M20 and W18
  open the tracker at `vault/99_Attachments/Exports/tracker.xlsx`; W11 sets PowerShell to UTF-8
  before reading the redirected output and writes it outside the repository; W16 keeps the JD
  file off the Desktop, which OneDrive often takes over; M47 and W30 rehearse the upgrade with
  `release/v1.0.0` while there is no newer tag.

## [1.0.0-rc.2] - 2026-12-20

Second release candidate of v1.0.0, tagged on `release/v1.0.0` for the maintainer to test on
macOS and Windows (`docs/RC2_TEST_CHECKLIST.md`). It is the first published candidate: rc.1 was
only tagged locally.

### Changed
- v1.0 scope: the four core flows (find jobs, organise them, build application material, track
  status). `/apply` (`landed apply`, `landed chrome`) and the daily schedule (`landed schedule`)
  are v1.x features, off by default: they refuse with exit 2 `feature_disabled` unless
  `LANDED_ENABLE_V1X=1`, are hidden from `landed --help`, and `doctor` no longer checks the
  job-search Chrome, the applicant profile or the schedule while they are off. Their tests are
  marked `v1x` and run in GitHub Actions only (`LANDED_V1X_TESTS=1`).
- ROADMAP Part 7: v1.0 scope, feature freeze between v1.0.0 and v1.1 (bug fixes only), and the
  Git Flow `release/vX.Y.Z` branch for release candidates.
- `scripts/setup.sh` and the `doctor` fixes install tools with a package manager only (Homebrew,
  winget, pipx); they never pipe a downloaded script into a shell.
- Tests that start a real browser (`browser`, `pdf`, `e2e`) run in GitHub Actions only
  (`LANDED_BROWSER_TESTS=1`), like the local-port tests.
- `.env.example` no longer sets `NOTIFY_CHANNELS=macos`: without the line the default is macOS
  notifications on a Mac and none elsewhere.

### Added
- `vault set-status --deadline <YYYY-MM-DD> [--deadline-label "…"]` (a label without a date is
  exit 2 `deadline_label_without_date`) and `vault new-job --salary "…"`.
- `resume facts`, `resume build` and scout scoring warn while `Master_Resume.md` is still the
  example (`example_resume` in JSON).
- `docs/DEPLOY_GUIDE.md`: installation for macOS and Windows (PowerShell), package managers only;
  the credential steps moved there (appendix B). `docs/USER_GUIDE.md` is rewritten for
  non-developers around the four core flows; `docs/RC2_TEST_CHECKLIST.md` lists what to try on
  macOS and Windows. README links both guides and lists `/apply` and the schedule as v1.x.
- Tests: `tests/test_core_flows.py` (offline rehearsal of the four v1.0 flows),
  `tests/test_views.py`, `tests/test_windows_compat.py` (Windows simulated on macOS / Linux).

### Fixed
- Discovered → Applied is a legal transition, for `vault set-status` and for Gmail application
  confirmations of a Discovered job (the user applied with a résumé of their own).
- The Kanban board and `tracker.xlsx` are refreshed by every command that writes job notes, through
  one shared helper (`landed_agent.views`); a tracker open in Excel is a warning with its fix and
  never undoes the write.
- `/tailor` no longer runs `resume ats` before a PDF exists.
- The `jd_file_not_allowed` copy command uses the resolved JD folder and also gives a Windows
  PowerShell form.
- Windows: `landed` starts on Windows (no top-level `fcntl` or POSIX-only `os` flags); the v1.x
  job lock and schedule refuse with a clear error instead of crashing; JD files are read safely
  without `dir_fd`; a file held open by another program (e.g. `tracker.xlsx` in Excel) is retried
  and then reported as `file_in_use`; hardlink checks fall back on filesystems without links;
  company names that are reserved device names (`CON`, `NUL` …) get a `_`; the Gmail token is
  not chmod-ed; the guard hooks read and write UTF-8 whatever the console code page; CLI output
  is UTF-8 when piped or redirected; `tzdata` is installed on Windows; notifications default to
  none outside macOS.
- CI: the Chromium used by the CDP tests starts with `--no-sandbox` on Linux runners (it exited
  before opening its port), and pytest failures are posted as run annotations.

### Security
- 安全红线 for development environments that may be under endpoint security monitoring (EDR), at
  the top of `CLAUDE.md` and in
  the ROADMAP / DESIGN: no attack-payload tests, probes or penetration-style self-tests; tests use
  harmless examples only (`example.com`, RFC 5737 documentation addresses, mocked DNS results).
- Tests that open or connect to a local port (headless Chromium with a debugging port, a dummy
  listener, `scripts/launch_chrome.sh`) are marked `local_port` and run in GitHub Actions only
  (`LANDED_LOCAL_PORT_TESTS=1`); on the development machine the test network guard now blocks
  loopback too.
- gitleaks runs in CI only (removed from pre-commit and `scripts/ci_local.sh`); the
  `security-reviewer` subagent reads code only (no Bash).
- `CLAUDE.md` appendix 「SOC-safe 开发习惯」 and a second PreToolUse hook,
  `scripts/hooks/soc_guard.py` (Bash only): it blocks heredocs, scripts run from temp
  directories, loopback / metadata / internal-network hosts and dangerous URL schemes. Its
  patterns are stored as segments in `scripts/hooks/soc_rules.json`.

## [1.0.0-rc.1] - 2026-12-20

First release candidate of v1.0.0, tagged on `version/v1` for the maintainer to test.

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
- Résumé engine (Milestone 1): Master Résumé → Fact Bank with stable fact IDs; deterministic
  zero-fabrication fact audit; `modern_clean` and `compact_pro` one-page templates (embedded
  OFL fonts, WeasyPrint or Chromium); fit-to-one-page loop, text-layer check, PNG preview; ATS
  keyword coverage Before → After; `landed resume facts | audit | build | ats | preview |
  templates`; `/tailor` command with the read-only `resume-auditor` reviewer.
- Job radar: `Job_Preferences.md` loader; python-jobspy scraping with per-site rate limits,
  retries and a circuit breaker; blacklist / level / salary filters; dedupe; skill / visa /
  salary scoring with tiers and sponsorship hard stops (OpenAI batch or Claude packet); A/B job
  and company notes; `landed scout run | score | ingest` and `/scout`.
- `LANDED_ENV_FILE`: read settings (keys) from a file outside the repository.
- Read-only Gmail sync (Milestone 2): guided OAuth (`landed setup gmail`), metadata-only reads,
  local rules + classifier (deadlines, interview dates, platforms, durations), strong-evidence job
  matching through the status state machine, a 待人工确认 callout in the daily briefing,
  `landed gmail status | sync | classify` and `/sync-gmail`; USER_GUIDE draft (Gmail chapter).
- Interview prep (`/prep`): Tavily / Exa behind one search interface (results recorded by SHA-256
  in SQLite, migration v3); crawl4ai fetching with robots.txt, a 7-day cache, cleaned Markdown and
  flags for pages that try to give instructions; STAR stories matched to company values with gaps
  and hints taken only from the story text; the 备战手册 prep doc (date and countdown, today's tasks,
  priorities, sourced intel labelled strong / medium / weak, a Tasks review plan) that keeps the
  user's notes, ticks and own sections and backs up an edited doc; `landed intel search | fetch`,
  `landed prep star | build | run`, `/prep` and the read-only `intel-researcher`; example
  Tailspin Payments company note and prep doc.
- Assisted applications (`/apply`, assist mode): applicant profile, the isolated job-search Chrome
  on 127.0.0.1 (`landed chrome status | launch`, `scripts/launch_chrome.sh` refuses everyday
  browser profiles), preflight checks (tailored résumé that passes the fact audit, profile,
  Chrome, earlier attempts), a deterministic Playwright form filler that leaves ambiguous or
  personal questions to the human, a full review packet, and `landed apply preflight | start |
  abort | submit | resolve`.
- Ops layer (Stage 8 part A): notifications to macOS, Slack, Feishu, Discord and Telegram as plain
  text with mentions escaped, `Retry-After` handling and no webhook URL in any output
  (`landed notify test`); the daily brief as a launchd LaunchAgent (`landed schedule install |
  uninstall | status`, user-run only); `landed doctor`, a full self-check with one fix per problem;
  `/setup-check`. `NOTIFY_CHANNELS=none` (or empty) turns notifications off.
- Experience layer (Stage 8 part B): the Obsidian dashboard (KPIs, today's tasks, deadlines and
  interviews in the next 7 days, tables per tier that scroll inside their own box on narrow
  screens); the generated Kanban board (`landed vault board`, refreshed by `set-status` /
  `new-job`, hand-written lines backed up first); the daily briefing (a conclusion title, 3–5
  bullets, 待人工确认 and a run log; keeps ticks and notes, backs up hand edits) with
  `landed brief run` and `/morning-brief`; static light / dark previews
  (`scripts/obsidian_preview.py`).

- Docs (Stage 9–10): bilingual `README.md`, `docs/COMMANDS.md`, `docs/TROUBLESHOOTING.md`, the
  Chinese `docs/USER_GUIDE.md` (15-minute start, every step with its command, expected output and
  common errors), `docs/FEEDBACK.md` and `docs/ROADMAP_v1.1.0.md`; `CLAUDE.md` runtime manual.
- Stage 9 end-to-end rehearsal test (`tests/test_e2e.py`): scout → tailor → apply on a fake form
  → Gmail → prep → brief → Excel through the real CLI, offline.

### Changed
- `/sync-gmail` never sets Offer: an offer-like mail is always 待人工确认 with a suggested
  `landed vault set-status --date <mail day> <job_id> Offer` step (first recording Onsite when the
  job is not there yet); an offer or Congratulations / 恭喜 next to a rejection is a conflict and
  is never applied. Rejections, OA and interview invites still update on strong evidence.
- `LANDED_TIMEZONE` defaults to the system time zone (an existing uncommented line in `.env`
  stays explicit); `doctor`, the briefing and the scheduler share one detector, and `doctor`
  shows a half-hour or unnamed zone with an offset stand-in.
- `vault new-job --jd-file` reads only files saved under `vault/.landed/jd/`; `vault set-status
  --date` cannot be in the future (`future_date`); a `--force` change is noted
  「手动改，跳过了状态检查」; notes may carry an optional `cssclasses`.
- Résumé `build` / `preview --out` write only under `vault/99_Attachments/Resumes/` or
  `vault/.landed/` (`facts --out` only under `vault/.landed/resume/` or as
  `vault/.landed/facts*.json`); the PDF is named after the job note; `ats --job` uses the draft's
  target keywords like `build`.
- Fact audit: a line naming one employer, project or school may cite only that entry's facts;
  word numbers count; bounds over a bare fact are violations (`<`, `>`, `+`, `-plus` with any
  dash), ambiguous ones (`over`, `up to`, `~`, a spaced `plus`) are warnings.
- `/scout` and the brief refuse the unedited example `Job_Preferences.md`
  (`example_preferences`); `setup.sh` no longer creates it (copy it with `cp -n`).
- One wording for next steps (`ui.print_next_step`), optional components and status labels.
- Branch model: `version/vN` release lines (candidates tagged there; `main` only after the
  maintainer's OK, final tag on that merge); `publish_to_github.sh` pushes `main`, final tags and
  the release only with `--with-main`; repository links point to `AiRtoy01_LandedAgent`.

### Security
- Guard hook blocks remote branch deletion, mirror/prune pushes, mutating GitHub API calls,
  `--no-verify`, `git clean -x` and deleting or moving `vault/`; headless mode is an allow-list.
- Untrusted posting text cannot forge note sections or Excel formulas; vault path refs and export
  paths are confined.
- Agents cannot edit `Master_Resume.md`; résumé outputs never land in `01_Profile_Base/`;
  rebuilding a sent résumé needs `--replace` and keeps the old PDF; résumé rendering is offline
  with JavaScript disabled; JD keywords cannot break the note's ATS block.
- Archived JDs are neutralised (code fences, image references, non-http link definitions,
  Templater tags) so a posting cannot run Dataview JS in the vault; `scout score --out` only
  writes new `.json` files outside the notes; `*.env` key files are guarded.
- Gmail: scope is exactly `gmail.readonly`, tokens are written with mode 600 and broader or
  scope-less tokens are refused; an e-mail can change a status only on strong evidence; model-only
  verdicts never change a status; subjects cannot become Dataview queries; fixture writes are
  refused in headless runs.
- Guard hook and permissions: any command that names `landed` and `apply` (also when the shell
  builds the word from quotes, `$'…'`, `${…}`, globs or braces) asks the user, unless it is
  exactly `uv run landed --json apply preflight|start|abort …`; `landed` is pre-approved group by
  group (no more `Bash(uv:*)` / `Bash(uv run landed:*)`, free-URL `intel fetch` and
  `publish_to_github.sh` prompt); slash commands list only the commands they use; headless runs
  read only `vault/` and `.claude/commands/`, write only `vault/.landed/`, reject unquoted globs,
  treat `LANDED_HEADLESS` like the CLI does and deny malformed hook input.
- `/prep`: `intel search --out` writes only under `vault/.landed/intel/search/`; `intel fetch
  --from` accepts only results that `intel search` wrote; recorded pages (`--fixture`,
  `--fixture-dir`, `prep build --offline`) never fall back to the network, must live outside the
  vault (also when the path differs only in letter case), use their own cache, mark the doc and
  are refused in headless runs, which write only `vault/.landed/prep/` and `vault/.landed/scout/`;
  `star_hints` in a summary are ignored and suspicious sources never count as corroboration.
- Guard hook: file tools never write the application state, the intel cache or the databases;
  secret files are refused in any letter case; every path key of a tool call is checked;
  `apply resolve` always asks, with its own wording.
- Applying: the final Submit needs a fresh review, a single-use nonce that expires after 30 minutes
  and the user's permission prompt; CAPTCHA, login, open questions and unknown required fields
  always pause; headless runs and the example profile can never submit; an interrupted or
  unconfirmed submit stays `SUBMITTED_UNCONFIRMED` until the user says what happened
  (`apply resolve`), and a damaged session file fails closed the same way; signals are held
  while the submit is recorded; browser-use is disabled in v1.0; `APPLY_MODE` is read only from
  the env file; `resume` / `scout score --out` and file tools cannot write into the application
  state, the submit receipts or the intel cache, and only a receipt `/apply` wrote counts as proof.
- Scheduled runs: the launchd and cron examples set `LANDED_HEADLESS=1`; the headless settings
  fail closed when the hook errors, deny reading key files and shell tools such as `cat` or
  `env`, never allow `intel` and let file tools write only `vault/.landed/prep/` and
  `vault/.landed/scout/`; `schedule install` refuses a template that runs anything but
  `scripts/run_daily.sh`. `.mcp.json.example` reads keys from the environment (`${VAR}`).
- Briefing, board and dashboard: text from notes cannot become Dataview queries, wikilinks or
  mentions; notifications carry no vault paths; a symlinked or unreadable board is refused, never
  followed or overwritten.

- Stage 9 full-repo audit: `/apply` auto mode only from the source checkout's own regular
  `.env` (never `uv tool install`, `LANDED_HOME`, links or env files elsewhere), one apply
  command per job at a time (`apply_busy`), the job's apply folder must be a real folder
  (`apply_dir_unsafe`); the guard hook refuses direct commits on `version/*` and compares branch
  names case-insensitively; `--jd-file` checks links, hard links and secret-looking names;
  `/prep` reads robots.txt itself (no redirects off-host); stricter privacy gate (home folders,
  gitleaks over the full history, `uv sync --locked` in CI); `pip-audit` found no known
  vulnerabilities.

### Fixed
- Headless allow-list used `Write(path)`, which Claude Code never matches; now `Edit(path)`.
- WeasyPrint's missing-pango banner no longer corrupts `--json` output.
- `landed setup gmail` and `gmail sync --apply-fixture` treated only `LANDED_HEADLESS=1` as
  unattended. They now share `landed_agent.runtime.is_headless()` with the guard hook: any value
  except empty / `0` / `false` / `no` / `off` counts.
- Company names from job sites no longer carry backticks, `%` or invisible characters into file
  names and wikilinks.
- Excel now highlights an Offer's reply deadline like any other deadline; status labels no longer
  repeat their English name (「🛬 已获 Offer」); shortened notification lines keep the date.
- Stage 9 reviews: scout never loses or re-files a tracked job (fingerprint or the same job
  page); log redaction covers 7-digit local numbers, SSNs and messenger handles; new job and
  company note headings are made safe; fix texts no longer mention `tests/fixtures`; Excel salary
  display; a flaky signal-handler test no longer depends on inherited handlers.
- Stage 10: a 待人工确认 item never suggests a status change the state machine refuses (it names
  the steps, or says no change is needed) and names one job only on strong evidence; an explicit
  phone-screen invite next to a rejection or an offer is a rule conflict instead of an applied
  Rejected (replies and quoted text do not count); "sub-260 ms" is reported once; `schedule
  status` ignores the shell's `TZ`; paste-safe `resume preview` and `scout run --dry-run` hints;
  test browsers run in their own process group with a watchdog, so a killed test run never leaves
  a headless Chromium behind; the end-to-end rehearsal no longer depends on today's date.
- `landed` starts on a base install (`uv sync` without extras): no module imports the `click`
  package at start-up; every missing-component fix says `uv sync --all-extras` (a single
  `uv sync --extra …` uninstalls the other extras).
