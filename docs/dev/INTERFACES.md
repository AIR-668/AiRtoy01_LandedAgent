# Interface contracts (developer reference)

> Owned by the PM / tech lead. Implementers code **against** this file; changing a contract means
> updating this file in the same branch. Sections are added as stages start.

## 0. Conventions shared by every module

- Package: `src/landed_agent/`. Python ≥ 3.11, `from __future__ import annotations` everywhere.
- Every public function: type hints + docstring. Data crossing module boundaries = pydantic v2 models.
- Errors: raise subclasses of `landed_agent.errors.LandedError(what, why="", fix="", code=..., details=...)`.
  The CLI renders them as *发生了什么 / 为什么 / 下一步怎么做*; `--verbose` adds the traceback.
- Paths: never hard-code; get them from `config.get_settings().paths` (a `VaultPaths`).
- Dates: `datetime.date` in models; "today" comes from `config.today()` (respects `LANDED_TIMEZONE`),
  and every function that needs "today" accepts an optional `today: date | None = None` for tests.
- Writes into the vault: only through `vault_io` (atomic temp file + `os.replace`).
- External clients are injectable (constructor/keyword argument) so tests pass fakes.
- CLI: one Typer sub-app per module, registered in `cli.py`. Every command reads
  `ctx.obj: AppContext(json: bool, verbose: bool)`; output via `ui.emit(data, json_mode=..., human=...)`.
  JSON output is a single JSON object on stdout: `{"ok": true, ...}` or, on error,
  `{"ok": false, "error": {"code", "what", "why", "fix", "details"}}` with a non-zero exit code.
- Exit codes: `0` ok · `1` LandedError · `2` usage error (Click) · `3` budget exceeded ·
  `4` audit/validation failed (fact audit, vault validate) · `5` human confirmation required/aborted.

## 1. Stage 1 — foundation

### `errors.py`
```python
class LandedError(Exception):
    code: str = "landed_error"; exit_code: int = 1; title: str = "出错了"   # class defaults
    def __init__(self, what: str, why: str = "", fix: str = "", *, code: str | None = None,
                 title: str | None = None, details: dict[str, Any] | None = None) -> None
    def to_dict(self) -> dict[str, Any]   # {"code","what","why","fix","details"}
# Subclasses (code / exit_code):
ConfigError("config_error") · MissingCredentialError("missing_credential") ·
VaultError("vault_error") · SchemaValidationError("schema_invalid", 4) ·
JobNotFoundError("job_not_found") · InvalidTransitionError("invalid_transition") ·
BudgetExceededError("budget_exceeded", 3) · LLMUnavailableError("llm_unavailable") ·
ExternalServiceError("external_service") · FactAuditError("fact_audit_failed", 4) ·
ResumeRenderError("render_failed") · ConfirmationRequired("confirmation_required", 5)
```

### `config.py`
```python
def project_root() -> Path            # $LANDED_HOME, else nearest parent with pyproject.toml whose
                                      # [project].name == "landed-agent", else cwd
class VaultPaths(BaseModel):          # all absolute
    root; dashboard ("00_Dashboard"); profile ("01_Profile_Base"); star_stories (profile/"STAR_Stories")
    jobs ("02_Jobs"); companies ("03_Companies"); interviews ("04_Interviews")
    briefings ("05_Daily_Briefings"); attachments ("99_Attachments"); resumes (attachments/"Resumes")
    exports (attachments/"Exports"); receipts (attachments/"Receipts")
    state_dir (root/".landed"); cache_dir (state_dir/"cache")
    master_resume (profile/"Master_Resume.md"); applicant_profile (profile/"Applicant_Profile.json")
    job_preferences (profile/"Job_Preferences.md"); tracker_xlsx (exports/"tracker.xlsx")
    def ensure(self) -> None          # mkdir -p every directory (not files)
class Settings(BaseSettings):         # env names = upper-case field names, see .env.example
    landed_vault_path: Path = Path("vault"); landed_db_path: Path | None = None
    landed_timezone: str = system_timezone()   # default: this computer's zone (IANA name)
    openai_api_key: SecretStr | None; openai_model_cheap: str; openai_embedding_model: str | None
    browser_use_model: str; llm_daily_budget_usd: float = 2.0
    gmail_credentials_path: Path = Path("credentials.json"); gmail_token_path: Path = Path("token.json")
    gmail_lookback_days: int = 14
    tavily_api_key: SecretStr | None; exa_api_key: SecretStr | None
    apply_mode: Literal["assist", "auto"] = "assist"; chrome_cdp_port: int = 9222
    chrome_profile_dir: Path = Path("~/.landed-agent-chrome-profile")
    resume_renderer: Literal["auto", "weasyprint", "chromium"] = "auto"; resume_template: str = "modern_clean"
    notify_channels: list[str] = ["macos"]   # parsed from comma-separated env
    slack_webhook_url / feishu_webhook_url / discord_webhook_url / telegram_bot_token: SecretStr | None
    telegram_chat_id: str | None
    @property paths -> VaultPaths      # relative paths resolved against project_root()
    @property db_path -> Path          # landed_db_path or paths.state_dir / "landed.db"
def get_settings(**overrides: Any) -> Settings   # cached; overrides bypass cache
def reset_settings_cache() -> None
def today(settings: Settings | None = None) -> date
def system_timezone() -> str          # detect_system_timezone().name
class SystemZone(NamedTuple): name: str; source: str; exact: bool; note: str | None
                                      # source: "TZ" | the /etc/localtime or /etc/timezone path |
                                      # "offset"; exact=False → `name` is only the nearest whole-hour
                                      # zone and `note` says why (half-hour offset, or no zone name:
                                      # no DST) and to set LANDED_TIMEZONE (for doctor):
                                      # "<cause>；<what to set>", the stand-in written as a UTC
                                      # offset ("暂按 UTC+06:00 计算", never Etc/GMT-6 = UTC+6)
                                      # and the real gap ("可能差 30 分钟"; UTC+05:45 → 15 分钟)
def detect_system_timezone(*, use_tz: bool = True) -> SystemZone   # use_tz=False skips TZ (launchd)
                                      # stdlib only. TZ first (":Asia/Shanghai" too; a path
                                      # → the text after "zoneinfo/"; a POSIX rule without a DST
                                      # part — "UTC0", "CST-8" — → its fixed offset, exact when a
                                      # whole hour ("IST-5:30" → Etc/GMT-6, exact=False); a rule
                                      # with DST → the current offset, exact=False); TZ empty or
                                      # "/etc/localtime" → the /etc/localtime link (text after
                                      # "zoneinfo/") → /etc/timezone → the current UTC offset as
                                      # "Etc/GMT±N" (nearest whole hour; "UTC"). Every name must load
                                      # as a ZoneInfo. An explicit LANDED_TIMEZONE always wins.
def package_root() -> Path | None     # the source checkout that holds the installed package (walks up
                                      # from landed_agent/__file__, resolved, to a pyproject.toml
                                      # named landed-agent); ignores LANDED_HOME and the cwd. None
                                      # for a wheel install. Used to trust the auto-mode `.env`.
def parts_within(path: Path, folder: Path) -> tuple[str, ...] | None   # parts of path.resolve()
                                      # below folder (() = folder itself), None outside / folder
                                      # missing; each parent compared by os.path.samestat, so
                                      # "VAULT" is "vault" on a case-insensitive disk
def masked_settings(settings: Settings) -> dict[str, str]   # secrets → "sk-…a1b2 (set)" / "(not set)"
```
CLI: `landed config show`, `landed config paths`.

### `ui.py` (design tokens → code; values come from `docs/DESIGN_SYSTEM.md`)
```python
@dataclass(frozen=True) class Token: key; label_en; label_zh; full_label; emoji; glyph; ascii_glyph;
    rich_style (theme style name, e.g. "ld.status.oa"); light_fg; light_bg; dark_fg; dark_bg;
    excel_fill (None for Skip); excel_font
STATUS_TOKENS: dict[str, Token]   # keys = JobStatus values
TIER_TOKENS: dict[str, Token]     # "A","B","C","Skip"
LEVEL_TOKENS: dict[str, Token]    # "success","info","warning","error"
THEME: rich.theme.Theme
def get_console(*, stderr: bool = False) -> Console
def status_text(status: str) -> Text          # icon + label, styled
def tier_text(tier: str) -> Text
def print_success(message: str, *, where: str | None = None) -> None
def print_warning(message: str, *, fix: str | None = None) -> None
def print_error(err: LandedError, *, verbose: bool = False) -> None   # "✗ title" + 发生了什么/为什么/下一步 (no box; DESIGN_SYSTEM §7.3)
# also: AppContext / app_context(ctx) (json, verbose), emit_error, print_info, usd, make_table, glyph,
#       use_ascii (LANDED_ASCII=1 or non-UTF-8 stream), detect_theme_mode (LANDED_THEME), build_theme
def emit(data: Mapping[str, Any], *, json_mode: bool, human: Callable[[], None] | None = None) -> None
def escape_controls(text: str, *, keep_newlines: bool = False) -> str   # ESC → "\x1b", U+202E → "\u202e"
# Line breaking (Stage 9): one rule set for every terminal text, `--help` included
def break_offsets(text: Text | str, width: int, *, fold: bool = False) -> list[int]   # line starts
def wrap_text(text: Text | str, width: int) -> list[Text]
def print_hanging(prefix, body, *, indent: int, console=None) -> None   # continuation at `indent`
def print_level(level, message: Text | str, *, indent=0, keep_newlines=True, console=None) -> None
def print_next_step(body: Text | str, *, hints=(), indent=2, context: str | None = None, console=None) -> None
                                    # context="简历母版等 2 项" → label 「下一步（简历母版等 2 项）：」
NEXT_LABEL = "下一步："   # DESIGN_SYSTEM §7.4 / §8.1; the error layout's aligned 「下一步」 is the only other form
def no_style() -> bool    # NO_COLOR or LANDED_THEME=none: no styles at all (also for `--help`)
```
**Line breaking** (`break_offsets`; `cli_help`'s help wrapper calls it with `fold=True`): a line
breaks between Chinese characters or between Chinese and a Latin word, never inside a Latin word,
a `<placeholder>`, backtick code, an `ld.cmd` / `ld.path` / kept span, a short 「…」 quote (≤ 16
characters) or a full status label (`未通过 Rejected`, `已获 Offer`); closing punctuation never
starts a line, opening punctuation never ends one; a number stays with the Chinese unit after it
(`3 项`) and a comparison sign with its number; no line holds only one or two Chinese units
(`全）` pulls characters down from the line above; when a Latin word or backtick code stops
that, it comes along if both fit: `` `landed doctor` 确认。``). A unit wider than the line stays whole on its
own line (results: copyable) or, with `fold` (help columns), quotes / labels / backtick code wider
than the column break normally and a single over-wide word is folded. `print_success`,
`print_info`, `print_warning`, `print_error` (title and parts) and the CLIs' result, detail and
next-step lines all print through `print_hanging`. `print_next_step(body, hints=…)`: hints are
`Text | str` (a `Text` hint keeps its `ld.cmd` spans, so a command in it is never split); when a
wrapped line of the body or a hint (a command span) is wider than the space after the label and
everything fits at `indent + 2`, 「下一步：」 stands alone and the body and hints start on the next
lines there; when it fits nowhere the label stays and the command overflows whole on its own
line (DESIGN_SYSTEM §8.1). Every command's 下一步 goes through it (vault, apply, prep, ops, scout,
brief, gmail): no CLI builds the label itself.
Untrusted text never reaches the terminal raw: `print_error` (title, what / why / fix, code,
traceback), `print_warning`, `print_success`, `print_info` and the `emit` fallback table pass
their text through `escape_controls` (C0, DEL, C1 and the bidi controls U+061C, U+200E, U+200F,
U+202A–U+202E, U+2066–U+2069; an error part keeps its `\n` line breaks). Text is always a Rich
`Text`, so `[red]` is printed as typed, never as markup. JSON output (`--json` and the `-v`
`details:` line) stays `ensure_ascii=False`, so Chinese is readable; `json.dumps` escapes C0
itself and DEL, C1 and the bidi controls are rewritten as `\uXXXX`, so `json.loads` returns the
value exactly as it was.

### `schemas.py` (Stage 1 = enums only; Stage 2 adds models)
```python
class JobStatus(StrEnum): DISCOVERED="Discovered"; TAILORED="Tailored"; APPLIED="Applied"; OA="OA"
    SCREEN="Screen"; ONSITE="Onsite"; OFFER="Offer"; REJECTED="Rejected"; GHOSTED="Ghosted"
class Tier(StrEnum): A="A"; B="B"; C="C"; SKIP="Skip"
```

### `logging_setup.py`
```python
def redact(text: str) -> str      # emails → "<email>", phones → "<phone>", keys/tokens → "<secret>"
class RedactingFilter(logging.Filter)   # applies redact() to msg and args
def configure_logging(*, verbose: bool = False, log_file: Path | None = None) -> None
```
Patterns: emails; phone numbers (≥ 10 digits with separators, E.164); `sk-…`/`sk-proj-…`; `ghp_`/`gho_`/
`github_pat_`; Slack `xox[abpr]-`; Slack/Discord/Feishu webhook URLs; Telegram `\d{8,10}:[\w-]{35}`;
`Bearer <token>`; Google `ya29.` / `1//` refresh tokens; Tavily `tvly-`.

### `db.py` (SQLite + migrations; extended by later stages)
```python
def connect(path: Path) -> sqlite3.Connection    # parent dirs created, WAL, foreign keys, row_factory=Row
def migrate(conn) -> int                          # applies MIGRATIONS in order, returns schema version
MIGRATIONS: list[str]   # v1 = llm_usage(id, ts, day, model, purpose, prompt_tokens,
                        #                     completion_tokens, cost_usd, ok)
```

### `llm.py`
```python
class LLMResult(BaseModel, Generic[T]): data: T; model: str; prompt_tokens: int; completion_tokens: int; cost_usd: float
class UsageLedger:  # SQLite-backed (db.py)
    def __init__(self, db_path: Path) -> None
    def record(self, *, model, purpose, prompt_tokens, completion_tokens, cost_usd, ok=True, day=None) -> None
    def reserve(self, *, model, purpose, estimate_usd, budget_usd) -> int   # BEGIN IMMEDIATE; pending row ok=-1
    def settle(self, row_id, *, prompt_tokens, completion_tokens, cost_usd, ok) -> None
    def spent_on(self, day: date) -> float          # includes pending reservations
    def summary(self, day: date) -> dict[str, Any]   # per purpose / model totals + pending_calls
PRICES_PER_1M: dict[str, tuple[float, float]]   # model prefix → (input, output) USD; unknown → conservative default
def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float
class LLMClient:
    def __init__(self, settings: Settings, *, ledger: UsageLedger | None = None, client: Any = None) -> None
    @property available -> bool                  # key configured (or injected client)
    def complete_json(self, *, system: str, user: str, schema: type[T], purpose: str,
                      model: str | None = None, max_output_tokens: int = 1200) -> LLMResult[T]
    def embed(self, texts: list[str], *, purpose: str, model: str | None = None) -> list[list[float]]
```
- No key → `LLMUnavailableError` (callers fall back to the Claude backend).
- Before each attempt (retries included) the ledger reserves the worst-case estimate inside
  `BEGIN IMMEDIATE` (pending row, `ok=-1`); if today's spend + the estimate exceeds the budget →
  `BudgetExceededError` and the attempt is not sent. Safe across threads and processes.
- Estimate = ASCII chars / 3 + 1 token per non-ASCII char + the JSON schema size, × output cap.
- Each attempt is then settled: success books the actual cost (`ok=1`); any failure books the
  estimate (`ok=0`) — except a 4xx `APIStatusError`, which is not billed ($0). Usage is booked before
  the response is validated; validation failures raise `ExternalServiceError`.
CLI: `landed llm usage [--day YYYY-MM-DD]`, `landed llm budget`.

### `cli.py`
- `app = typer.Typer(cls=LandedGroup, ...)`; `LandedGroup.invoke` catches `LandedError` and renders
  it (JSON or panel) then exits with `err.exit_code` — works under `typer.testing.CliRunner` too.
- Root callback options: `--json`, `--verbose/-v`, `--version`.
- Sub-apps: `config`, `llm` (Stage 1); `vault`, `export` (2); `resume` (3); `scout` (4);
  `gmail`, `setup` (5); `intel`, `prep` (6); `apply`, `chrome` (7); `notify`, `brief`, `schedule`,
  `doctor` (8).
- Entry point: `[project.scripts] landed = "landed_agent.cli:app"`.
- Help pages and usage errors (`cli_help.py`, DESIGN_SYSTEM §8.1 「命令帮助」). Before parsing,
  `LandedGroup.make_context` calls `cli_help.polish(command)` on the whole tree: every option and
  argument gets one placeholder style (`placeholder(param) -> str`; constants `JOB_ID`, `DATE`,
  `TIME`, `NUMBER`, `TEXT`, `FILE`, `DIR`, `PATH`, `URL`, `CHOICES_LEAD`, `CHOICES_INLINE_MAX`,
  `HELP_OPTION_HELP`), `spaced(text)` puts a space between 「中文。」 and the English phrase, and
  the commands become `cli_help.ReadableHelpCommand` subclasses: a bare bilingual `--help`, help
  text that wraps like Chinese (between characters, never inside a Latin word or a
  `<placeholder>`, no line of only one or two Chinese characters, never cut with 「…」), and
  parse errors that carry their own command's context. Presentation only: option
  names, parsing, validation and JSON output are unchanged. Typer is pinned `>=0.29.5,<0.30`
  (`rich_utils.highlighter` is the hook; `tests/test_cli_help.py` checks it is there).
  Stage 9: the help wrapper uses `ui.break_offsets(..., fold=True)` (the rules of every other
  Landed text); while help renders, Typer's markers read `[必填]`, `[默认 <值>]`, `[环境变量 <名>]`,
  `（已弃用）` (a space, so Rich can break them), and with `ui.no_style()` (`NO_COLOR`,
  `LANDED_THEME=none`) `rich_utils.COLOR_SYSTEM` is `None`: no bold or dim on a terminal either.
  Typer's own values are restored afterwards. A date usage error's example is
  `config.today()` (the machine's date only when the settings cannot be read).
- **Usage errors** (exit 2): `cli_help.describe_usage_error(exc, command_path) -> UsageParts(what,
  why, fix, details)` translates Click's errors (bad value, missing argument or option, a value
  missing after an option, a value given to a flag, unknown option or sub-command, extra
  arguments — `cli_help.ExtraArgumentsError(extra, given, ctx)`) and `cli.usage_error` wraps them in
  a `LandedError(code="usage_error", title="命令参数有误")`; commands keep their own codes
  (`invalid_date`, `invalid_stage`, `invalid_time`, `unknown_framework`…). With `--json`, a group
  run without a sub-command prints only the JSON error (`ctx.meta[cli_help.JSON_MODE_KEY]`).
  What / why / fix pass through `escape_controls` (`ui.py`, re-exported by `cli_help`; a newline
  typed in an argument is written out too): control characters appear as `\x1b` / `\u202e`,
  never as raw bytes; `details` keeps the values exactly as typed.
  `error.details` keys (`cli_help.DETAIL_KEYS`; each present only when known):

  | key | type | meaning |
  | :--- | :--- | :--- |
  | `param` | str | the parameter's name in the code: `"status"`, `"max_results"` |
  | `option` | str | the option as written: `"--status"` (absent for an argument) |
  | `placeholder` | str | what the help shows for the value: `"<状态>"`, `"<YYYY-MM-DD>"` |
  | `value` | str | the refused value, as typed |
  | `allowed` | list[str] | the values it accepts, in their canonical spelling |
  | `extra` | list[str] | arguments the command has no place for |
  | `command` | str | an unknown sub-command, as typed |
  | `suggestions` | list[str] | close matches for an unknown option or sub-command |

## 2. Vault file formats (contract between the template, the parsers and the docs)

General: files whose name starts with `_` (e.g. `_Job_Template.md`) are templates and are ignored by
every tool (list, export, validate, dashboard queries exclude them with `WHERE !startswith(file.name, "_")`).

### 2.1 Job note `02_Jobs/<YYYY-MM-DD>_<Company>_<Role>.md`
File name parts: characters `\/:*?"<>|#^[],` removed, whitespace → `-`, each part ≤ 60 chars.
`job_id` = `<company-slug>-<role-slug ≤ 40>-<YYYYMMDD>` (lower-case ASCII, `-` separated); a `-2`, `-3`
suffix keeps it unique.

```yaml
---
type: job
job_id: "northwind-senior-software-engineer-payments-20261218"
company: "[[Northwind Payments]]"   # wikilink to 03_Companies/<Company>.md
role: "Senior Software Engineer, Payments"
location: "Remote / Seattle, WA"
salary_range: "$185k - $240k"       # free text, optional
source: "LinkedIn"                   # LinkedIn | Indeed | Glassdoor | Google | ZipRecruiter | Referral | Manual
apply_url: "https://jobs.northwind.example/listing/123"
match_score: 92                      # 0–100 or null
score_skill: 5                       # 1–5 or null
score_visa: 4                        # 1–5 or null
score_salary: 4                      # 1–5 or null
tier: "A"                            # A | B | C | Skip
status: "OA"                         # see state machine
discovered_date: 2026-12-18
applied_date: 2026-12-18             # null until Applied
last_email_date: 2026-12-20          # null if none
next_deadline: 2026-12-24            # OA due / interview date, null if none
next_deadline_label: "OA 截止"        # short label for countdowns, null if none
resume_pdf: "[[99_Attachments/Resumes/2026-12-18_Northwind-Payments_Senior-Software-Engineer.pdf]]"
prep_doc: "[[04_Interviews/2026-12-22_Northwind-Payments_OA_Prep]]"
gmail_thread_id: "18c9f3a2b10e4d12"
receipt: null                        # "[[99_Attachments/Receipts/<job_id>/receipt.png]]" after applying
tags: [backend, distributed-systems, tier-A]
cssclasses: [landed-note]            # optional; Obsidian styles (landed.css), as in briefing / prep docs
---
```
Unknown keys written by the user are preserved (models use `extra="allow"`); key order is preserved
on rewrite, new keys are appended. `cssclasses` (optional, a list of strings like `tags`) is written
as `[landed-note]` by `create_job_note` (`vault new-job`, `/scout`) unless the job already has its
own; notes without it stay valid and are never given one on rewrite (`to_frontmatter` leaves it out
while it is `None`). A value that is not a list of strings is a `vault validate` error.
Dates must be real days: `next_deadline: 2026-02-30` (YAML reads it as a date, but there is no such
day) is a `SchemaValidationError` naming the file, the field and its line (`应为 YYYY-MM-DD，而且
这一天要真实存在`); `vault validate` lists it with the other errors and every other command skips
the note with a warning (like any invalid note).

Body sections (H2, exact titles, in this order):
```markdown
# Senior Software Engineer, Payments @ [[Northwind Payments]]

## 匹配度诊断
## 邮件与状态时间线
- **2026-12-20**：收到 OA 邀请（截止 2026-12-24，时长 60 分钟）
- **2026-12-18**：状态 Tailored → Applied
## 原始 JD 归档
```
Timeline entry format: `- **YYYY-MM-DD**：<text>` (full-width colon). Newest first. Re-adding an
identical (date, text) entry is a no-op.

### 2.2 State machine
```
Discovered → Tailored → Applied → {OA, Screen, Onsite}
Discovered → Applied   (applied with a résumé of the user's own, no /tailor)
OA → {Screen, Onsite} · Screen → {OA, Onsite} · Onsite → {Offer}
any non-terminal → {Rejected, Ghosted} · Ghosted → {OA, Screen, Onsite, Offer, Rejected}
Offer → {Rejected}   (offer rescinded / declined)
same status → same status: allowed no-op
```
Anything else raises `InvalidTransitionError` whose `fix` lists the allowed targets and mentions
`--force` (manual override, recorded in the timeline as 「手动改，跳过了状态检查」,
`state_machine.MANUAL_OVERRIDE`; entries written before Stage 9 keep their "(manual override)").
Discovered → Applied is legal for `vault set-status` and for `gmail sync` alike: an application
confirmation for a Discovered job moves it to Applied (`applied_date` = the mail's day), with no
Tailored step in between. Sync still never sets Offer.

### 2.3 `01_Profile_Base/Master_Resume.md` (parsed into the Fact Bank)
```markdown
---
type: master_resume
name: "Avery Lin"
headline: "Backend Engineer · Payments & Distributed Systems"
email: "avery.lin@example.com"
phone: "+1 (555) 010-0142"
location: "Seattle, WA"
links:
  - {label: "LinkedIn", url: "https://www.linkedin.com/in/avery-lin-demo"}
  - {label: "GitHub", url: "https://github.com/avery-lin-demo"}
work_authorization: "F-1 OPT (STEM), requires H-1B sponsorship"
---

## Summary
- [summary.1] Backend engineer with 6 years building payment and ledger systems …

## Experience
### [exp.northwind.2023] Senior Software Engineer | Northwind Payments
> Seattle, WA | 2023-03 – Present | tags: payments, distributed-systems, go

- [exp.northwind.2023.1] Led the redesign of the settlement ledger …, cutting p99 latency 38% (420 ms → 260 ms).
- [exp.northwind.2023.2] …

## Projects
### [proj.ledgerlint.2022] LedgerLint (open source) | Personal project
> Remote | 2022-01 – 2022-08 | tags: python, static-analysis

- [proj.ledgerlint.2022.1] …

## Education
### [edu.lakeside.2019] M.S. Computer Science | Lakeside Institute of Technology
> Seattle, WA | 2017-09 – 2019-06

- [edu.lakeside.2019.1] Thesis: … (optional bullets)

## Skills
- [skills.languages] Languages: Go, Python, Java, SQL
- [skills.infra] Infrastructure: Kubernetes, Kafka, PostgreSQL, AWS

## Certifications
- [cert.aws.2022] AWS Certified Solutions Architect – Associate (2022)
```
Rules: Obsidian comments (`%% … %%`, inline or multi-line) and HTML comments are ignored; section names from {Summary, Experience, Projects, Education, Skills, Certifications, Awards};
entry heading `### [<id>] <Title> | <Organisation>`; the meta line `> <Location> | <Start> – <End> | tags: a, b`
(dates `YYYY-MM` or `YYYY`, end may be `Present`); bullets `- [<id>] text`; IDs are unique,
lower-case, dot-separated; bullet IDs are `<entry id>.<n>`. Lines without an ID are ignored by the
parser (free notes) and reported as warnings.

### 2.4 `01_Profile_Base/Applicant_Profile.json` (form filling)
```json
{
  "first_name": "Avery", "last_name": "Lin", "preferred_name": "Avery",
  "email": "avery.lin@example.com", "phone": "+1 (555) 010-0142",
  "location": {"city": "Seattle", "state": "WA", "country": "United States", "postal_code": "98101"},
  "links": {"linkedin": "…", "github": "…", "portfolio": null},   // empty string or null = not set
  "work_authorization": {"authorized_us": true, "requires_sponsorship": true, "visa_status": "F-1 OPT STEM"},
  "education": [{"school": "…", "degree": "M.S.", "field": "Computer Science", "graduation": "2019-06"}],
  "employment": {"current_company": "Northwind Payments", "current_title": "Senior Software Engineer", "years_experience": 6},
  "preferences": {"willing_to_relocate": true, "earliest_start": "2027-02-01", "salary_expectation": "$190,000"},
  "eeo": {"gender": "Decline to self-identify", "race": "Decline to self-identify", "veteran": "I am not a protected veteran", "disability": "I do not wish to answer"},
  "screening_answers": {"how_did_you_hear": "Company careers page"}
}
```

### 2.5 `01_Profile_Base/Job_Preferences.md`
YAML frontmatter is machine-read; the body is free-form notes for the agent.
```yaml
---
type: job_preferences
search:
  keywords: ["backend engineer", "software engineer payments"]
  locations: ["Seattle, WA", "Remote"]
  remote_ok: true
  hours_old: 72
  sites: [linkedin, indeed, google]
  results_per_search: 25
  country_indeed: "USA"
filters:
  blacklist_companies: ["Initech Staffing"]
  blacklist_keywords: ["C2C", "contract-to-hire", "staffing agency"]
  exclude_levels: ["intern", "principal", "director"]
  min_salary_usd: 150000
visa:
  needs_sponsorship: true
  status: "F-1 OPT STEM"
scoring:
  weights: {skill: 0.5, visa: 0.3, salary: 0.2}
  tier_thresholds: {A: 85, B: 70, C: 55}     # match_score ≥ threshold; below C → Skip
---
```

### 2.6 `01_Profile_Base/STAR_Stories/STAR_<topic>.md`
Loaders read only notes with `type: star`; `STAR_Template.md` (name fixed by the ROADMAP) has
`type: template` and is skipped.
```yaml
---
type: star
title: "Re-architecting the settlement ledger under peak load"
competencies: [ownership, dive-deep, deliver-results]   # normalised competency keys
tags: [leadership, technical-depth]
source_fact_ids: [exp.northwind.2023.1]                  # optional link to résumé facts
---
## Situation
## Task
## Action
## Result
```

### 2.7 Company note `03_Companies/<Company>.md`
```yaml
---
type: company
name: "Northwind Payments"
domains: ["northwind.example"]        # used to match Gmail senders
careers_url: "https://jobs.northwind.example"
ats: "greenhouse"                      # greenhouse | lever | workday | ashby | other
values_framework: "generic"            # amazon_lp | google | meta | generic
tags: [fintech]
cssclasses: [landed-note]              # optional; written by ensure_company_note on new notes
---
```
Body sections: `## 概览`, `## 在招岗位` (Dataview query), `## 面试情报`, `## 价值观与 STAR 映射`.

### 2.8 Interview prep `04_Interviews/<YYYY-MM-DD>_<Company>_<Stage>_Prep.md` (date = interview / OA deadline when known; `undated_<Company>_<Stage>_Prep.md` until a date is known, then renamed) and briefing
`05_Daily_Briefings/<YYYY-MM-DD>_Briefing.md` — frontmatter `type: interview_prep` (company, job_id,
stage, interview_date, generated, sources) / `type: briefing` (date). Detailed layout in Stage 6/8.

## 3. Stage 2 — data layer

### `schemas.py` (models)
```python
class JobNote(BaseModel):                       # model_config: extra="allow", validate_assignment=True
    type: Literal["job"] = "job"
    job_id: str
    company: str                                # always stored as "[[Name]]" (validator wraps bare names)
    role: str
    location: str | None = None; salary_range: str | None = None; source: str | None = None
    apply_url: str | None = None
    match_score: int | None = None              # 0..100
    score_skill: int | None = None; score_visa: int | None = None; score_salary: int | None = None  # 1..5
    tier: Tier = Tier.C
    status: JobStatus = JobStatus.DISCOVERED
    discovered_date: date | None = None; applied_date: date | None = None
    last_email_date: date | None = None; next_deadline: date | None = None
    next_deadline_label: str | None = None
    resume_pdf: str | None = None; prep_doc: str | None = None
    gmail_thread_id: str | None = None; receipt: str | None = None
    tags: list[str] = []
    cssclasses: list[str] | None = None         # optional (§2.1); omitted by to_frontmatter while None
    @property company_name -> str               # "[[Tailspin Payments|Tailspin]]" -> "Tailspin Payments"
    def to_frontmatter(self) -> dict[str, Any]  # contract key order (§2.1) + extras; dates stay `date`
NOTE_CSSCLASSES = ("landed-note",)              # cssclasses of the job / company notes Landed creates
def salary_display(text: str | None) -> str | None   # display only (DESIGN_SYSTEM §7.6): a range of
                                      # amounts → "$185k–$240k" (en dash, no spaces, sign repeated,
                                      # one unit for both ends, picked by the larger: "$180,000" →
                                      # "$180k", "$1,000,000 - $2,000,000" → "$1M–$2M"; units as
                                      # written are kept; 0 is "$0"; M only when the low end is
                                      # ≥ 100k). A range with no clean common unit
                                      # ("$180,050 - $200,000", "$50,000 - $1,500,000") and other
                                      # text: unchanged
class TimelineEntry(BaseModel): day: date; text: str
    def render(self) -> str                      # "- **2026-12-20**：text"
    @classmethod def parse(cls, line: str) -> TimelineEntry | None
class CompanyNote(BaseModel): type="company"; name; domains: list[str]=[]; careers_url: str|None;
    ats: str|None; values_framework: str = "generic"; tags: list[str]=[];
    cssclasses: list[str]|None = None   (extra="allow")
class InterviewPrep(BaseModel): type="interview_prep"; company; job_id; stage; interview_date: date|None;
    generated: date; sources: int = 0
@dataclass(frozen=True) class JobRecord: path: Path; job: JobNote
class StatusHistorySink(Protocol):
    def record_status(self, job_id: str, from_status: str, to_status: str, *, note: str = "",
                      source: str = "manual", at: datetime | None = None) -> None
```

### `state_machine.py`
```python
ALLOWED_TRANSITIONS: Mapping[JobStatus, frozenset[JobStatus]]    # §2.2
def allowed_targets(current: JobStatus) -> list[JobStatus]
def can_transition(current: JobStatus, target: JobStatus) -> bool
def check_transition(current: JobStatus, target: JobStatus, *, force: bool = False) -> None  # InvalidTransitionError
def status_label(status: JobStatus) -> str    # "已发现 Discovered"; "已获 Offer" (English left out when
                                              # the Chinese holds it); used by the CLI messages too
```
`vault_io.set_status` re-raises an illegal move with two example commands in `fix`, each on its
own line: a legal target (`landed vault set-status <job_id> Screen`) and the forced one
(`landed vault set-status <job_id> <target> --force`; from a terminal status only the latter).
Both repeat the given `--date` and `--note` (single-quoted). A note with a backtick or a control
/ format character — Unicode `Cc` / `Cf`, e.g. a newline or U+202E — is left out (the command is
always one code span on one line) and a last line says so: 「备注里有反引号或控制字符，没有放进上面的
命令：需要时自己加上 --note。」. Never a `--note "…"` placeholder: pasted, it would be saved as the note.

### `vault_io.py`
```python
def cli_path(path: Path) -> str               # as a suggested command types it: relative to the cwd
                                              # when inside it, else absolute; shlex.quote'd
def shell_quote(value: str | Path) -> str     # always single-quoted for a POSIX shell ('it'\''s')
def code_span(command: str) -> str            # "`command`", or the bare command when it holds a
                                              # backtick (it would end the span early)
def has_control_characters(text: str) -> bool # Cc / Cf characters (a newline breaks, a bidi control
                                              # reorders a one-line command)
SECTION_DIAGNOSIS = "匹配度诊断"; SECTION_TIMELINE = "邮件与状态时间线"; SECTION_JD = "原始 JD 归档"
@dataclass class Note: path: Path; metadata: dict[str, Any]; content: str
def atomic_write_text(path: Path, text: str) -> None          # tmp file in same dir + fsync + os.replace
def read_note(path: Path) -> Note
def write_note(note: Note) -> None                             # yaml: sort_keys=False, allow_unicode=True
def load_job(path: Path) -> JobNote                           # SchemaValidationError (file, field, msg, fix)
def iter_job_files(vault: VaultPaths) -> Iterator[Path]        # 02_Jobs/*.md, skips "_" prefix
def list_jobs(vault, *, status: Collection[JobStatus] | None = None, tier: Collection[Tier] | None = None,
              company: str | None = None) -> list[JobRecord]   # invalid notes are skipped + logged
def validate_vault(vault) -> ValidationReport                 # ok, checked, errors[ValidationIssue(path, field, message, fix)], warnings
def find_job(vault, ref: str) -> JobRecord                    # job_id | file stem | path; JobNotFoundError w/ difflib suggestions
def job_filename(day: date, company: str, role: str) -> str
def make_job_id(company: str, role: str, day: date, existing: Collection[str] = ()) -> str
def create_job_note(vault, job: JobNote, *, diagnosis: str = "", jd_markdown: str = "",
                    exist_ok: bool = False) -> Path           # body skeleton per §2.1; duplicate job_id → VaultError
def update_job(vault, ref: str, **fields: Any) -> JobRecord   # validated; unknown keys/order preserved
def get_section(content: str, title: str) -> str | None
def set_section(content: str, title: str, markdown: str) -> str   # pure; creates the H2 if missing
def replace_section(path: Path, title: str, markdown: str) -> None
def append_timeline(path: Path, entry: TimelineEntry) -> bool # idempotent, newest-first; False if already present
def set_status(vault, ref: str, new_status: JobStatus, *, note: str = "", day: date | None = None,
               source: str = "manual", force: bool = False,
               history: StatusHistorySink | None = None) -> JobRecord
    # check_transition → status (+ applied_date when entering Applied and empty) → timeline
    # "状态 Old → New（note）" ("状态 Old → New（note；手动改，跳过了状态检查）" when forced; the
    # history note likewise "note；手动改，跳过了状态检查") → history.record_status(...)
    # The timeline gets safe_label(note) (one line; no HTML, Dataview, Templater, wikilink, tag or
    # table syntax); the history row keeps the note as given. Existing entries are not rewritten.
def ensure_company_note(vault, name: str, *, domains: Collection[str] = (), careers_url: str | None = None,
                        ats: str | None = None) -> Path      # creates 03_Companies/<Name>.md if missing (merges domains)
```

### `dedup_store.py` (SQLite via `db.py`, migration v2)
```python
TRACKING_PARAMS: frozenset[str]   # utm_*, gclid, fbclid, msclkid, ref, refId, trk, trackingId, src, source, lever-source, gh_src, ...
def normalize_url(url: str) -> str   # lower-case scheme/host, drop fragment + tracking params + trailing "/", sort query;
                                     # LinkedIn → https://www.linkedin.com/jobs/view/<id>; Greenhouse/Lever keep job path
def url_hash(url: str) -> str        # sha256(normalized)[:16]
def fingerprint(company: str, title: str, location: str = "") -> str   # normalised text (case, punctuation,
                                     # Inc/LLC/Ltd/Corp suffixes, seniority kept) → sha256[:16]
class DedupStore:                    # context manager; implements StatusHistorySink
    def __init__(self, db_path: Path) -> None
    def is_seen(self, *, url: str | None = None, company: str | None = None, title: str | None = None,
                location: str = "") -> bool                   # url hash OR company+title fingerprint
    def mark_seen(self, *, url: str, company: str, title: str, source: str, location: str = "",
                  job_id: str | None = None, seen_at: datetime | None = None) -> bool   # True if new
    def link_job(self, *, url: str, job_id: str) -> None
    def mark_applied(self, job_id: str, *, applied_at: datetime | None = None) -> None
    def is_applied(self, job_id: str) -> bool
    def record_status(...)  # StatusHistorySink
    def status_history(self, job_id: str | None = None, *, since: datetime | None = None) -> list[StatusChange]
    def is_email_processed(self, message_id: str) -> bool
    def mark_email_processed(self, message_id: str, *, thread_id: str | None, job_id: str | None,
                             category: str, processed_at: datetime | None = None) -> None
    def stats(self) -> dict[str, int]
# v2 tables: jobs_seen(url_hash PK, fingerprint IDX, company, title, location, url, source, first_seen,
#            job_id) · applications(job_id PK, applied_at) · status_history(id PK, job_id IDX, from_status,
#            to_status, note, source, at)
#            · processed_emails(message_id PK, thread_id, job_id, category, processed_at)
```

### `excel_exporter.py`
```python
COLUMNS: list[ColumnSpec]   # 公司 · 岗位 · 评级 · 匹配分 · 状态 · 截止/面试日 · 截止说明 · 地点 · 薪资 · 来源 ·
                            # 发现日期 · 投递日期 · 最后邮件 · 投递链接 · Obsidian · job_id
@dataclass class ExportResult: path: Path; rows: int; by_status: dict[str, int]; generated_at: datetime
def export_tracker(vault: VaultPaths, *, out: Path | None = None, today: date | None = None) -> ExportResult
```
- Sheet "岗位总表": styled header, freeze row 1, autofilter, auto widths (CJK chars count double, capped),
  status fills/fonts from `ui.STATUS_TOKENS` (+ label text, never color alone), tier fills, match-score
  data bar, deadline conditional formatting with `TODAY()` (overdue / ≤ 3 days / ≤ 7 days), clickable
  apply URL, an `obsidian://open?vault=<vault dir name>&file=<relative path>` link per row.
  薪资 shows `schemas.salary_display(salary_range)` (`$185k–$240k`, as in `vault show`); the
  note's text is never changed.
- Sheet "漏斗统计": counts per status (all 9, zero rows included), stage conversion rates, a bar chart.
- Atomic write; Excel is never read back.

### CLI (Stage 2)
`landed vault validate` (exit 4 on errors) · `landed vault list [--status S] [--tier T]` ·
`landed vault show <ref>` · `landed vault new-job --company C --role R [--url --location --salary --source --tier --score --jd-file --date]` ·
`landed vault set-status <ref> <status> [--note] [--date] [--deadline YYYY-MM-DD] [--deadline-label TEXT] [--force]` ·
`landed export excel [--out PATH]`.

As built (fix round, `cli_vault.py`):
- Usage errors raised by a command body are `cli_vault.VaultUsageError` (`LandedError`, exit 2,
  title 「命令参数有误」); nothing is written.
- `new-job --jd-file` reads only a regular file of at most `JD_MAX_BYTES` (1 MiB) in the vault's JD
  folder `<vault>/.landed/jd/` (`cli_vault.jd_folder(vault)`, `JD_STATE_FOLDER`), at any depth;
  nothing else (no other vault folder, not the project folder, so a `LANDED_HOME=/` or
  `LANDED_VAULT_PATH=~` prefix never widens it: with the latter only `~/.landed/jd/` counts).
  Refused (exit 2, `jd_file_not_allowed`), nothing written:
  - a path (resolved; symlinks count where they point) outside the JD folder. Membership is
    `config.parts_within` (device and inode of each parent), so `VAULT/…` on a case-insensitive
    disk is the vault. `fix` gives the exact commands, each on its own line, paths
    single-quoted: `mkdir -p '<vault>/.landed/jd' && cp '<the file>' '<vault>/.landed/jd/'`
    (macOS / Linux), the same copy for Windows PowerShell (`New-Item -ItemType Directory -Force
    -Path '<jd>' | Out-Null; Copy-Item -LiteralPath '<the file>' -Destination '<jd>\<name>'`,
    every `'` and typographic single quote doubled, `cli_vault._ps_quote`), then
    `--jd-file '<vault>/.landed/jd/<name>'` (quoted for this system's shell). The JD folder is
    the resolved one (`Path.resolve()`: no `..` part, no link in the vault path) and the file
    keeps the name it was given, its folder resolved — but only when the copy would pass every rule
    (`_may_copy`): a regular file (resolved) with one link and a JD-like extension (`.md`,
    `.markdown`, `.txt`, `.text`, `.html`, `.htm`, both names), outside the JD folder (the path
    and its target), no hidden part anywhere in the path (`~/.ssh`, `~/.aws`, `.landed`; `..` is
    not hidden), no secret name, not a settings secret (inode), not an /apply receipt, ≤ 1 MiB,
    no backtick or control character, and no `jd/<name>` yet (`os.path.lexists`: a file or a
    link there would be overwritten or written through; the fix then says the name is taken).
    Otherwise (and when `.landed` / `jd` is a link: named) the generic advice without a
    command, so the JSON never hands an agent the way to copy a refused file in. A link in the
    JD folder pointing out is named (「`<path>` 是符号链接，指向 JD 文件夹外面」);
  - hidden path components below the JD folder (`.private/`, `.env`);
  - key / credential / key-store / database names, whole-name patterns compared
    case-insensitively (`_SECRET_NAMES`: `id_rsa*`, `id_dsa*`, `id_ecdsa*`, `id_ed25519*`,
    `id_xmss*`, `client_secret*.json`, `service-account*.json`, `secrets.y*ml`, `*netrc`,
    `*.env`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.ppk`, `*.jks`, `*.keystore`,
    `*.keychain-db`, `*.kdbx`, `*.db`, `*.db-*`, `*.sqlite*`), and for anything but `.md` /
    `.markdown` also `_SECRET_NAMES_BUT_MARKDOWN` (`credentials`, `credentials.*`,
    `*[-_.]credentials(.*)`, `token`, `token.*`, `*[-_.]token(.*)`, `*kubeconfig*`):
    `credentials-engineer.md`, `credentials.md`, `design-token.md` are ordinary notes;
  - the open: the resolved vault root, then `.landed`, `jd` and every folder below it are opened
    with `O_DIRECTORY | O_NOFOLLOW` relative to the one before (`dir_fd`), the file with
    `O_NOFOLLOW | O_NONBLOCK`; a link on the way (`ELOOP` / `ENOTDIR`) is refused, never
    followed: the refusal `lstat`s the folders and names the link while it is there
    (「`<path>` 是符号链接，JD 文件夹里不能有链接」; for `.landed` / `jd` the fix is to make it a
    plain folder), else says it was swapped after the check. The folder descriptors are closed;
  - the descriptor (`fstat`): not a regular file (a FIFO), more than one hard link
    (`st_nlink > 1`), or the same file (`st_dev`, `st_ino`) as one the settings name (Gmail
    credentials / token, `env_file_path()`, `project_root()/.env`, `db_path`) under any name.
  - the text: a private key block (`PRIVATE KEY-----`), `"refresh_token"`, `"client_secret"` or
    `aws_secret_access_key` (any case) → `jd_file_not_allowed`, naming what was found.
  Over 1 MiB → `jd_file_too_large` (exit 2). Not UTF-8 → `jd_file_unreadable` (exit 1).
- `set-status --date` after today (`config.today()`, `LANDED_TIMEZONE`) → exit 2 `future_date`
  (`details`: `date`, `today`); its fix points at `--deadline` for a future interview or deadline.
- `set-status --deadline YYYY-MM-DD [--deadline-label TEXT]` writes `next_deadline` /
  `next_deadline_label` in the same atomic write as the status (`vault_io.set_status(...,
  extra=...)`); the two are a pair (a date without a label clears the label), the label is one
  line (`single_line`), and a past day is allowed. `--deadline-label` without `--deadline` →
  exit 2 `deadline_label_without_date` (`details.option`), nothing written. With the same
  status, only the deadline is written (no timeline line, no history row); with neither change
  it is a no-op. A refused transition's commands repeat `--deadline` / `--deadline-label`.
  JSON adds `next_deadline`, `next_deadline_label`, `deadline_changed`.
- `new-job --salary TEXT` stores `salary_range` (one line; blank stores nothing).
- After a write, `new-job` and `set-status` (when the status or the deadline changed) refresh
  the Kanban board and `tracker.xlsx` through `views.refresh_views` (see `views.py` below);
  JSON adds `board_refreshed`, `board_warning`, `board_backup_path`, `excel_refreshed`,
  `excel_warning`, and `warnings` (one `what。fix` line per view that was not refreshed, plus the
  board backup). A refresh failure never fails the command or undoes the note.
- `new-job --json` `job` is the note as written (`vault_io.load_job`), `cssclasses` included.
- Human output names statuses as 中文 + English (`从 已定制 Tailored 改为 已投递 Applied`, `已经是
  在线测评 OA`; `已获 Offer` alone; `state_machine.status_label`). JSON keeps the machine values.
- `vault show` prints 薪资 through `schemas.salary_display` (`$180k - $235k` → `$180k–$235k`);
  the note and the JSON keep the stored text.
- `vault show` prints 简历 / 面试准备 / 笔记 last, as vault paths (`vault/99_Attachments/Resumes/…pdf`,
  a link without an extension is a `.md` note), each on one hanging line aligned with the other
  values; a long path is never folded inside a name (it may run past the edge). JSON unchanged.
- `vault list` never cuts 状态 or the countdown: after the §8.1 drop order (评级 → 匹配分), 公司 /
  岗位 shrink below their minimum (to 4 cells), then 截止/面试日 takes two lines (date, then
  （还剩 N 天）), and only then do 状态 / 截止/面试日 wrap; job_id rules are unchanged (own muted
  line under its row, folded when wider than the terminal).

## 4. Stage 3 — résumé engine (Milestone 1)

### `fact_bank.py`
```python
class Link(BaseModel): label: str; url: str
class Contact(BaseModel): name; headline: str | None; email: str | None; phone: str | None;
    location: str | None; links: list[Link] = []; work_authorization: str | None
class Entry(BaseModel): id; section: str; title: str; org: str; location: str | None;
    start: str | None; end: str | None; tags: list[str] = []; bullet_ids: list[str] = []
class Fact(BaseModel): id; section: str; entry_id: str | None
    kind: Literal["summary", "bullet", "skill", "certification", "award"]
    text: str; numbers: list[str]; dates: list[str]; proper_nouns: list[str]
class FactBank(BaseModel): source_path: str | None; source_sha256: str; contact: Contact
    entries: dict[str, Entry]; facts: dict[str, Fact]; warnings: list[str] = []
def parse_master_resume(text: str, *, source: Path | None = None) -> FactBank   # §2.3; duplicate/malformed IDs → SchemaValidationError
def load_master_resume(path: Path) -> FactBank
def save_fact_bank(bank: FactBank, path: Path) -> None          # JSON (atomic)
def extract_numbers(text: str) -> list[str]   # normalised: "38%", "420ms"/"420 ms"→"420ms", "$1.2M", "3x", "10,000"→"10000"
def extract_dates(text: str) -> list[str]     # "2023", "2023-03", month names → "YYYY-MM"
def extract_proper_nouns(text: str) -> list[str]   # capitalised / CamelCase / ALLCAPS / tech tokens (Go, C++, Node.js)
```

### Tailored résumé (`resume_models.py`)
```python
class TailoredBullet(BaseModel): text: str; source_fact_ids: list[str] (min 1); priority: int = 2   # 1 keep · 2 normal · 3 drop first
class TailoredEntry(BaseModel): entry_id: str; title: str; org: str; location: str | None; start: str | None;
    end: str | None; bullets: list[TailoredBullet] = []
class TailoredSection(BaseModel): name: Literal["Experience", "Projects", "Education", "Certifications", "Awards"];
    entries: list[TailoredEntry] = []; items: list[TailoredBullet] = []      # items for list-style sections
class TailoredSkillGroup(BaseModel): label: str; items: list[str]; source_fact_ids: list[str] (min 1)
class TailoredResume(BaseModel): job_id: str; template: str = "modern_clean"; contact: Contact
    headline: str | None = None; summary: list[TailoredBullet] = []; sections: list[TailoredSection]
    skills: list[TailoredSkillGroup] = []; target_keywords: list[str] = []
```
Stored at `vault/.landed/tailored/<job_id>.json`.

### `fact_audit.py` (deterministic — no LLM)
```python
ViolationKind = Literal["missing_source", "unknown_fact", "cross_entry_source", "number_not_in_source",
    "date_not_in_source", "proper_noun_not_in_source", "entry_header_mismatch", "unknown_entry",
    "contact_mismatch", "headline_mismatch", "skill_not_in_source", "empty_text"]
class Violation(BaseModel): kind: ViolationKind; location: str; detail: str; fact_ids: list[str] = []
class AuditReport(BaseModel): passed: bool; violations: list[Violation]; checked_bullets: int; warnings: list[str]
    def to_markdown(self) -> str
def audit(tailored: TailoredResume, bank: FactBank) -> AuditReport
```
Rules: every bullet cites ≥ 1 existing fact; bullets inside an entry may only cite that entry's facts
(plus `skills.*`); numbers / dates / proper nouns in a bullet must appear in the cited facts (normalised,
case-insensitive; a small allow-list of generic capitalised words); entry headers (title, org, location,
start, end) and contact must equal the master exactly; headline must equal the master headline or be
null; every skill item must appear in its cited skill facts. The full rule list is the module docstring;
in particular (review round s9): a Summary line that names one employer / project / school is checked
as a whole line against that entry's facts (a colon or comma does not end the claim; the name is
ignored only when every cited fact belongs to that entry); entries of one employer (a promotion) are
one group when the line names that employer, while a project named by its title and an entry with a
generic org label ("Personal project", "Freelance", "Self-employed", "Independent", "Contract",
"Capstone / Research / Course project", "Hackathon", 个人项目, 自由职业, 课程项目) stay alone; a claim word only one entry's header has ("Staff engineer with …")
names that entry; the message asks to cite that entry's own fact IDs or drop the name. Word numbers
("a decade", "by a third", "half", "doubled", "twice", "dozens of", "hundreds of", "tens of") are
numbers; a number moved inside one fact ("3.9/4.0" → "4.0/4.0", a reversed range, "8 of 8" from "6
of 8", "a 4-engineer squad" from "a 6-engineer squad … mentored 4") or put next to another fact's
words ("mentored 40" from "a 40-engineer organization", "p99 latency by 45%" from "pages by 45%",
"failover recovery time by 45%" or two ranges swapped between two cited facts) is
`number_not_in_source`: the two nearest content words on each side of a number (stopping at a
sentence break or a clause joined by and / but / while) must not fit another number of the cited
facts better — one of the same unit, or of any unit from another cited fact with ≥ 2 shared words
(never another number of its own fact: "from 420 ms to 260 ms (38%)" passes). A line number whose
counted noun ("14 services") a same-value source number also has is compared only with source
numbers of that noun, and the words right after the previous number's counted noun ("(11 in the
two prior quarters, 0 since)") are not the next number's context. A "respectively" list pairs its
numbers with its items in order. Both ends of a range ("from 480 ms to 260 ms") come from one fact,
also when the ends have different units ("from 25 min to 260 ms" or "from 3 days to 6 minutes"
across two facts, "from 4 hours to 3 days" reversed) and when a filler sits around the "to" (", to",
"down / up / all the way down to", "to just / only / about / around / roughly / nearly / under /
below / less than / a mere"; `fact_audit._audit_scan` pairs these, as the Fact Bank does plain
gaps, and the first end takes the unit and counted noun of the second: "from 28 down to 9 minutes",
"from 4,200 up to 18,000 TPS"); an integer multiple ("twice", "2x") is never a rounded-up ratio. A
bound in front of a number is part of the claim, in three classes: "<" (under, below, less / fewer
than, at most, no more than, up to, <, ≤, "sub-"), "~" (nearly, almost, about, around, roughly,
approx., ~, ≈) and ">" (over, above, more than, at least, >, ≥, "200+", "6+ min", "18,000-plus",
"18,000–plus", "18,000 - plus", "18,000 -plus" with any dash and spaces: the bound check reads
en / em dashes, U+2010–U+2012, U+2212 and U+FE63 as "-"; "+" right after the number, also the
full-width "＋" and "18,000+TPS"). A spaced "plus" at most three words after a number is
ambiguous, like "over", whatever follows: "18,000 plus TPS", "18,000 TPS plus", "covering 50,000
plus randomized failure schedules", "catching 4 plus ordering bugs" (still counting ordering
bugs) and the conjunction "cut pages by 45% plus redesigned the on-call rotation" are ">" but
only warn over a bare fact. A line's bound
of the class its source number has passes ("under 6 minutes" from "< 6 min", "nearly 18,000 TPS"
from "~18,000 TPS", "less than 1%" from "<1%", "under 200 ms" from "sub-200 ms", which the audit
reads as "< 200 ms"), and so does a line number without a bound. Over a bare source number ("9
minutes"), a "<" or ">" bound is `number_not_in_source` ("under / < / more than / at least 9
minutes", "9+ minutes", "18,000-plus TPS"); a "~" bound is only a warning ("nearly / about / ~ 9 minutes" is a hedge,
not a new fact), and so are the ambiguous "over", "up to" and " plus" ("tests over 50,000 schedules" can
mean "across"), whose warning says the line may read as "more than / at most N" and to write the
fact's number as it is if that is not the meaning. A bound of another class than the source
number's is `number_not_in_source`, inside a range or not ("over 6 min" or "nearly 6 min" from "<
6 min", "more than 18,000" or "over 18,000" from "~18,000"). A bound word in front of a number is
never also an unknown-word warning, and "sub-" never a name (s10: "sub-260 ms" is one violation,
the number or its bound, never also 专有名词无出处 「sub-260」). The "up to" of a range ("from 4,200 up to 18,000") is no
bound; "to just / only / a mere 6 min" passes. The scale of "3.9/4.0" or "6 of 8" used alone
("4.0 GPA", "Dean's List for 8 semesters") is a violation next to the numerator's words, else a
warning; a swap message names the source pair written the same way ("4 of 8" → "6 of 8"). "Led /
managed / mentored / supervised / directed / headed / ran / hired / grew / recruited / assembled /
staffed N people" and "built / scaled a team (squad) of N" (带领 / 管理 / 指导) need a source N next
to such a word ("built a service for a 40-engineer org" is no team claim);
an org size used as another count is a warning. Seniority / authorship claim words include
founding, principal, staff, lead, head of, published, patent, award; "highest / high honors" needs
that grade in the source ("with honors" does not support it); an unknown capitalised first
word that is not an ordinary English opener or résumé verb ("Grammarly", "Medtronic"; "Successfully",
"Technical", "Orchestrated", "Spearheading", "Mitigated", "Headed" stay clean) and is written
lower-case nowhere in the master is checked as a name ("Optimizely" still is: an opener stem only
covers -ing / -ed words). Two first words only warn: one whose verb / adjective ending is all that makes it look
like a word ("Boeing", "Indeed", "Notion": 「句首的「X」可能是公司名，master 里没有」), and one the
master capitalises only inside a longer name ("Professional" of "… Professional Certificate",
"Cloud" of "Contoso Cloud"; the 「在句首」 hint). A technology and a number in one sub-clause (up to a
comma, semicolon, "and" or "while") that two different cited facts supply, with no cited fact
having both ("Built a Python tool adopted by 9 external repositories", "a Java metering service
protecting 200+ endpoints"), is a warning: 「「Python」和「9」写在同一句里，但出自不同的事实（…）。请确认
没有把一段经历的数字安到另一段的技术上；不是同一件事就拆开写。」 — one warning per line listing every such
pair, and none for two facts of one project (one piece of work). `KIND_LABELS: dict[str, str]` maps each kind to
its Chinese label (terminal and job note; the codes stay in `--json`).

### `resume_engine.py`
```python
TEMPLATES: tuple[str, ...] = ("modern_clean", "compact_pro")   # src/landed_agent/templates/resume/<name>/{resume.html.j2, style.css}
class PageCheck(BaseModel): pages: int; fits: bool; overflow_lines: int; overflow_height_pt: float; page_height_pt: float
class RenderResult(BaseModel): pdf_path: Path; renderer: Literal["weasyprint", "chromium"]; template: str; density: int; check: PageCheck
def available_renderers() -> list[str]
def render_html(tailored: TailoredResume, *, template: str = "modern_clean", density: int = 0) -> str   # density 0..3 tightens spacing
def render_pdf(tailored, out: Path, *, bank: FactBank, template: str | None = None,
               renderer: str = "auto", density: int = 0) -> RenderResult   # runs audit FIRST → FactAuditError (no PDF written)
def check_pages(pdf: Path) -> PageCheck
def extract_text(pdf: Path) -> str
def verify_text_layer(pdf: Path, *, expected_sections: Sequence[str]) -> TextLayerReport   # ok, missing, order_ok, chars
def fit_to_one_page(tailored, out: Path, *, bank: FactBank, template: str | None = None, renderer: str = "auto",
                    max_rounds: int = 3) -> FitResult   # density ↑ first, then drop priority-3 → 2 bullets (oldest entries first);
                                                       # never drops priority 1; FitResult(tailored, render, actions: list[str])
                                                       # actions are user-facing: 「版式收紧：标准 → 稍紧」 (标准/稍紧/紧凑/最紧凑),
                                                       # 「省略了 <org> 的一条要点（优先级 3，来源 <fact ids>）」
def preview_png(pdf: Path, out: Path, *, page: int = 0, scale: float = 2.0) -> Path   # pypdfium2
def job_pdf_name(note: Path) -> str   # "<job note name>.pdf": one PDF per job (same-day "-2" notes too)
```

### `ats.py`
```python
def extract_keywords(jd_text: str, *, extra: Sequence[str] = (), exclude: Sequence[str] = ()) -> list[str]   # tech lexicon + aliases (k8s→Kubernetes, golang→Go)
class AtsRow(BaseModel): keyword: str; before: bool; after: bool
class AtsReport(BaseModel): keywords; rows; coverage_before: float; coverage_after: float; added: list[str]; missing: list[str]
    lost: list[str]                        # in the master, dropped by the tailored résumé
    coverage_text: str (property)          # "63% → 38%" — every shown coverage figure uses it
    dropped: bool (property)               # shown after < shown before
    def drop_warning(self) -> str | None   # "ATS 关键词覆盖率下降：67% → 33%（定制后少了 Kafka）"
    def to_markdown(self) -> str          # Before → After table for the job note's 匹配度诊断 (+ "! …" on a drop)
def ats_report(keywords: Sequence[str], before_text: str, after_text: str) -> AtsReport
def format_pct(value: float) -> str        # whole percent, half rounded up (Decimal): 0.625 → "63%"
```

### CLI (Stage 3)
`landed resume facts [--out]` · `landed resume audit <tailored.json>` (exit 4 on violations) ·
`landed resume build <tailored.json> [--template] [--renderer] [--fit] [--job <ref>] [--out] [--replace]` —
with `--job`: PDF → `99_Attachments/Resumes/<job note name>.pdf` (`resume_engine.job_pdf_name`), job
`resume_pdf` set, ATS report written to 匹配度诊断, status → Tailored (when Discovered), the
Kanban board and `tracker.xlsx` regenerated (`views.refresh_views`; JSON adds its fields, a failure
is a `warnings` entry with its fix, never a failed build). `facts` and `build` add `example_resume`
(bool) and, while `Master_Resume.md` is still the example (`doctor.example_resume_warning`, the rule
of `doctor.example_reason`), a first `warnings` entry 「Master_Resume.md 仍是示例内容（虚构候选人）：
简历和评分用的是示例里虚构候选人的经历，不是你的。在 Obsidian 里打开
`01_Profile_Base/Master_Resume.md`，换成你自己的经历和事实…」 (the human output: a ! warning with that
fix); never an error ·
`landed resume ats --job <ref> [--pdf] [--keywords k1,k2]` · `landed resume preview <pdf> [--out]` ·
`landed resume templates`.

As built (review round s9):
- **`--out` is confined** (exit 2, `path_not_allowed`, what / why / fix naming the allowed folders):
  `facts --out` only as `vault/.landed/facts*.json` or under `vault/.landed/resume/` (never over
  another state file; this narrows the Stage 8 review round 4 note); `build --out` and
  `preview --out` only under
  `vault/99_Attachments/Resumes/` or `vault/.landed/`, both resolved really inside the vault (a symlink
  out is refused). The defaults are checked too (next to the draft / the PDF; the fix then asks for an
  `--out`). `--out vault/.landed/facts.json` relative to the working directory works. The older
  refusals stay: wrong suffix (`invalid_output_path`), `01_Profile_Base/` (`vault_error`),
  `.landed/apply|intel/`, `99_Attachments/Receipts/`. The `01_Profile_Base/`, protected-folder and
  confinement refusals share one fix that names the allowed folders, never 「vault 之外」: explicit
  `--out` 「换成 <allowed>，例如 `--out <example>`；或去掉 --out 用默认位置。」 (`facts`, which writes no
  file without `--out`: 「…；或去掉 --out，只在终端列出事实、不写文件。」, also in the suffix fix), a default
  path 「默认位置在输入文件旁边，不在 <allowed> 里：用 `--out <example>` 指定输出位置。」. `<example>` is
  `vault_io.cli_path(vault/.landed/x.<suffix>)` (`facts.json` for facts): relative to the current
  folder when the vault is below it, else absolute. `protected_paths.check_not_protected(path,
  vault, *, fix=None)`: `fix` replaces its default wording, which only `scout score --out` keeps
  (its `--out` may lie outside the vault). The suffix refusal and the symlink-loop refusal
  (`resolve_out`: 「换一个普通的路径，或去掉 --out 用默认位置。」) keep their own fixes.
- Human output: the next step is `ui.print_next_step` (「下一步：landed resume preview <pdf> 生成预览图」,
  the command `ld.cmd`, no backticks). Fit actions (`fit_actions`) and fixes speak plainly: 「版式收紧：
  标准 → 稍紧」, 「省略了 <org> 的一条要点（优先级 3，来源 …）」; the overflow / coverage fixes name the
  draft field as 「优先级 `priority` 设为 3（最先省略）」 / 「… 设为 1（始终保留）」.
- **One PDF per job**: `build --job` never writes onto a PDF that another job note's `resume_pdf`
  points at — an explicit `--out` there is `vault_error` (`details.owner`), a default name already
  owned by another job gets `_v2`, `_v3` …. `--replace` is still needed for a job past Tailored
  (exit 5 otherwise); the old PDF is kept and the new one gets `_v2` …. A shortest-path link
  `[[name.pdf]]` (Obsidian's default) counts as `99_Attachments/Resumes/name.pdf` unless a
  `name.pdf` sits at the vault root; `#…` and `|alias` are ignored.
- **Coverage**: the build table, the note's ATS block and `resume ats` all print
  `AtsReport.coverage_text`, and `resume ats` uses the keyword set of `build` (the JD plus the stored
  draft's `target_keywords`: `.landed/tailored/<job_id>.final.json`, else `<job_id>.json`). A drop is a
  `!` warning (and in `warnings` of `--json`).
- **Failed audit (exit 4)**: human output is the `✗` error first, then on stderr「无法追溯的内容」and one
  numbered block per violation: Chinese label (`KIND_LABELS`) + location, the full explanation wrapped
  (never cut) and the cited fact IDs. `--json` keeps the error object with each violation's `kind`.
- **Wrapping**: the 下一步 line and paths are wrapped with `ui.print_hanging` (a path or command is
  never split). An over-one-page build prints the warning, the PDF path, then the 修复 line. The
  `landed resume preview <pdf>` of 下一步 is a path that works from the current folder (relative
  when the PDF is under it, else absolute, shell-quoted).
- **Error titles**: `resume preview <missing>` is titled 「找不到要预览的 PDF」, `resume ats` without
  a `resume_pdf` 「还没有可对比的简历 PDF」 and with a missing PDF 「找不到要检查的简历 PDF」 (all
  `ResumeRenderError`, exit 1). The preview's fix (s10) is
  「先运行 `landed resume build --job <job_id> <草稿.json>`，或照它「下一步」里的命令复制路径。」
  (no literal "…").
- **`resume ats` keyword set**: an `i 关键词来源：…` line (and `keyword_draft` in `--json`, the draft
  path or null) says whether the stored draft's `target_keywords` were used (same set as `build`)
  or only the JD's. That line and `i 仍未覆盖：…` wrap under their text (two-space hanging indent).
  `pdf` and `keyword_draft` in `--json` are both absolute, resolved paths.
- **`resume ats --pdf <missing>`**: the error says the typed path is wrong (why: relative to the
  current folder, which it names; fix: 「检查 --pdf 的路径：从当前文件夹写相对路径，或者写绝对路径。」);
  only a missing `resume_pdf` file asks to rerun `resume build`.
- **`resume templates`**: 「（默认）」 marks the configured template's name only (no longer also in its
  description).
- **Over one page** (`--no-fit`, or still too long after fitting): the result line is a `!` warning
  ("简历已生成，但超过一页：2 页 · …") with the fix, never `✓`; `fits: false` + a warning in `--json`.
- **`resume templates`**: 示例图 shows the project-relative path (`docs/assets/resume_<name>.png`,
  `sample_rel` in `--json`; `sample` stays absolute), never cut; the description wraps, and on a
  narrow terminal the paths move under the table.

## 5. Stage 4 — `/scout`

### `preferences.py`
```python
class SearchPrefs(BaseModel): keywords: list[str]; locations: list[str]; remote_ok: bool = True; hours_old: int = 72
    sites: list[str] = ["linkedin", "indeed", "google"]; results_per_search: int = 25; country_indeed: str = "USA"
class FilterPrefs(BaseModel): blacklist_companies: list[str] = []; blacklist_keywords: list[str] = []
    exclude_levels: list[str] = []; min_salary_usd: int | None = None
class VisaPrefs(BaseModel): needs_sponsorship: bool = False; status: str | None = None
class ScoringPrefs(BaseModel): weights: dict[str, float] = {"skill": .5, "visa": .3, "salary": .2}
    tier_thresholds: dict[str, int] = {"A": 85, "B": 70, "C": 55}
class JobPreferences(BaseModel): search; filters; visa; scoring; notes: str = ""
def load_preferences(path: Path) -> JobPreferences      # §2.5; SchemaValidationError with field + fix
    # missing file: VaultError whose fix is the exact `cp -n <example> <file>` line (doctor.copy_example_command)
def same_searches(prefs: JobPreferences, other: JobPreferences) -> bool  # same keywords and locations (any
    # order, case, NFKC width, no zero-width chars); how doctor / scout run / brief run tell the example
```

### `scraper_jobs.py` (python-jobspy; see LIBRARY_APIS §1)
```python
class RawJob(BaseModel): source: str; title: str; company: str; url: str; apply_url: str | None
    location: str | None; description: str = ""; date_posted: date | None; is_remote: bool | None
    salary_min: float | None; salary_max: float | None; salary_currency: str | None; salary_interval: str | None
    job_type: str | None; external_id: str | None
class ScrapeResult(BaseModel): jobs: list[RawJob]; errors: dict[str, str]; queries: int
def scrape(prefs: JobPreferences, *, limit: int | None = None, scrape_fn: Callable[..., Any] | None = None,
           min_interval_s: float = 2.0) -> ScrapeResult   # one call per (keyword, location, site); a failing
                                                         # site is recorded in errors, others continue
def normalize_row(row: Mapping[str, Any]) -> RawJob | None   # NaN-safe; annual salary normalisation
def apply_filters(jobs: Sequence[RawJob], prefs) -> FilterResult  # kept, rejected: list[Rejected(job, reason)]
def dedupe(jobs, store: DedupStore) -> DedupeResult             # new, duplicates (read-only: does NOT mark)
def load_fixture(path: Path) -> list[RawJob]
```

### `scoring.py`
```python
class ScoreBreakdown(BaseModel): skill: int; visa: int; salary: int   # 1..5 each
    skill_reason: str; visa_reason: str; salary_reason: str; summary: str; strengths: list[str] = []; gaps: list[str] = []
class ScoredJob(BaseModel): job: RawJob; scores: ScoreBreakdown; match_score: int; tier: Tier; hard_stop: str | None = None
def compute_match(scores: ScoreBreakdown, weights: Mapping[str, float]) -> int     # round(100 × Σ wᵢsᵢ / (5 × Σ wᵢ))
def assign_tier(match: int, thresholds: Mapping[str, int]) -> Tier
def detect_hard_stop(job: RawJob, prefs) -> str | None   # e.g. needs sponsorship + "unable to sponsor" → reason;
                                                        # a hard stop forces tier Skip but never edits the scores
def score_with_openai(jobs, *, prefs, profile_text: str, llm: LLMClient, batch_size: int = 8) -> list[ScoredJob]
def build_claude_packet(jobs, *, prefs, profile_text: str) -> dict[str, Any]     # rubric + jobs for Claude to score
def apply_claude_scores(jobs, scores: Mapping[str, ScoreBreakdown], *, prefs) -> list[ScoredJob]   # keyed by url_hash
```

### `scout.py`
```python
class ScoutReport(BaseModel): fetched; filtered_out; duplicates; scored; created: list[str]; by_tier: dict[str, int]
    top: list[ScoredJob]; errors: dict[str, str]; dry_run: bool; cost_usd: float; packet_path: str | None
def run_scout(settings, *, dry_run: bool = False, limit: int | None = None, fixture: Path | None = None,
              backend: Literal["auto", "openai", "claude"] = "auto", scrape_fn=None, llm=None, store=None,
              today: date | None = None) -> ScoutReport
def ingest(scored: Sequence[ScoredJob], *, settings, store, today: date | None = None) -> list[Path]
    # A/B → 02_Jobs note (diagnosis + cleaned JD) + 03_Companies link; every job marked seen in the store
```
Claude backend: `run_scout(backend="claude")` writes `vault/.landed/scout/<date>_packet.json` and returns
with `packet_path`; the slash command scores and calls `landed scout ingest --packet P --scores S`.
Dry-run never writes notes and never marks jobs as seen.

### CLI (Stage 4)
`landed scout run [--dry-run] [--limit N] [--fixture PATH] [--backend auto|openai|claude]` ·
`landed scout score <raw.json> [--backend] [--out]` · `landed scout ingest --packet P --scores S`.

### Stage 4 — scout: as built (deviations from the contract above)
Everything above holds; these are additions (all keyword-only with defaults, so the contract calls
still work) and behaviour choices the contract left open:
- **Extra fields.** `RawJob.job_level` (jobspy's LinkedIn seniority, used by the level filter) and
  `RawJob.key` (= `url_hash(url)`, the packet / scores key). `SearchPrefs.proxies: list[str] = []`
  (passed to jobspy). `Rejected.rule` (`company|keyword|level|remote|salary|seen|batch`, so the UI
  can group reasons). `ScrapeResult.warnings` (jobspy warnings), `failed_searches` /
  `skipped_searches` (`{site: n}`); `errors[site]` is the last error message only (the counts are
  separate; site failures are INFO logs, never console warnings). `ScoredJob.job_id` / `note_path`
  (set by ingest, used by the Top-5 cards). `ScoutReport` adds `backend, vault, queries, new,
  unscored, notes, companies, companies_created, skipped, rejected, candidates, already_seen,
  scoring_error, warnings, model, scores_path, raw_path`; `by_tier` always has all four keys.
- **Report paths** (`notes`, `companies*`, `packet_path`, `scores_path`, `raw_path`, card `note`)
  are vault-relative POSIX (`02_Jobs/….md`, `.landed/scout/…`), absolute only outside the vault;
  `vault` is the absolute root. The CLI accepts `--packet` / `--scores` / `RAW` as given or
  vault-relative. The funnel fields are `int | None`: `ingest` reports `null` (it never saw the
  scrape), `score` only `fetched` / `new`.
- **Salary text** (`format_salary`, `RawJob.salary` cards): whole k rounded half-up, `$185k–$240k`,
  `$150k 起`, `最高 $200k`; `≈` prefix when converted from a non-yearly interval; other currencies
  `CAD 120k–150k`.
- **Scoring additions.** `visa_signal(job) -> str` (one-line visa note for company notes).
  Sponsorship refusals are matched on statements only (questions such as "Will you require
  sponsorship?" are ignored), with wider phrasing ("will not be able to sponsor", "not sponsoring",
  "without the need for … sponsorship", "not eligible for … sponsorship"). `make_scored` fallback:
  a sponsorship seeker with visa score 1 is Skip with a `hard_stop`.
  `parse_claude_scores(data, *, retry_command=None)` (Chinese problems; the fix names the command).
  When the follow-up call for left-out jobs fails, the paid first answers are yielded, then the
  error is raised.
- **Packet.** No `ingest_command` (`/scout` takes command and paths from the CLI JSON; public
  `scout.ingest_command(packet)` builds it). Adds `raw_path` (absolute) and `input_digest`
  (sha256 of the sorted keys, 16 hex); `scores_path` is absolute. JDs are cut at 6,000 characters
  (`…（截断）`); ingest restores the full JD from `raw_path` (warning when it is gone).
- **Dry-run list** (human output): the first 10 `candidates` (`cli_scout._CANDIDATES_SHOWN`); when
  there are more, 「还有 N 个没列出；看完整列表运行 `landed --json scout run --dry-run <options>`（仍是
  试运行：不写笔记、不标记已处理）」 with the run's own `--fixture` / `--backend` / `--limit`
  (`cli_scout._list_command`, s10). `--json` is a `landed` option: after the subcommand it is a usage
  error (exit 2). A dry run stores no list, so the full one is that dry run again (it scrapes again
  unless `--fixture`; it writes and marks nothing).
- **`scout score --out`**: must end in `.json`; inside the vault only under `.landed/`; created
  exclusively (an existing file is refused unless it is this tool's packet with the same
  `input_digest`), the sibling `<stem>_scores.json` (`x_packet.json` → `x_scores.json`) under the
  same rules. `VaultError` otherwise.
- **Notes.** `diagnosis_markdown(item, *, weights=None)`: `> [!summary] 匹配分 N · 评级 T（label）`
  callout, `**技能 x/5**` sub-scores, weights once. `ingest_scored(..., weights=None)`.
  `vault_io.ensure_company_note(..., overview="", job_id=None)` seeds 概览 (first seen, source, role
  link, visa signal) and "暂无，运行 `/prep <job_id>` 补充。" only when it creates the note.
  `apply_filters` rejects a company name that `clean_company_name` empties (rule `company`).
- **Extra parameters.** `scrape(..., retries=1, max_site_failures=2, sleep, clock, on_progress)`:
  the retry, backoff and circuit breaker are injectable so tests never sleep. `normalize_row(row, *,
  source=None)`. `dedupe(jobs, store: SeenStore | None)` (a dry run without a database passes None).
  `build_claude_packet(..., created=None)`. `run_scout(..., sleep, clock, on_progress,
  min_interval_s)`. `iter_score_with_openai` (generator behind `score_with_openai`) yields each
  batch, so an error half-way keeps the batches already done.
- **`queries`** = searches run. Retries and searches skipped by the circuit breaker are excluded.
- **Dedupe fingerprint** = company + title, without location. The same posting appears with
  different location spellings on different boards ("Seattle, WA" / "Seattle, Washington, United
  States"). `DedupStore.is_seen` is called the same way.
- **`compute_match` rounds half-up** (`round()` is banker's rounding: 22.5 would become 22).
- **`min_salary_usd`** rejects a job only when its annualised maximum is known, in USD, and below
  the floor. Otherwise the salary score handles it.
- **Dry run** also never calls an LLM, never writes a packet and never creates the database.
- **OpenAI stops half-way** (budget, API error): `run` still exits 0. Jobs scored so far are
  ingested, the rest go into a packet, and `scoring_error` says why. `/scout` finishes them with the
  Claude backend.
- **`scout ingest --scores` is optional.** It defaults to the packet's `scores_path`, but only
  when that path is inside `vault/.landed/`. `scout score` always writes a packet (plus the scores
  file with OpenAI), so both backends end with `scout ingest`. `scout run` also writes
  `vault/.landed/scout/<date>_raw.json` (input for `scout score`).
- **Ingest** skips jobs already seen (re-ingesting is a no-op). A job whose note fails is not
  marked seen, so the next run retries it. After new notes the Kanban board and the Excel tracker
  are regenerated (`views.refresh_views`; `ScoutReport.board_refreshed` / `excel_refreshed`, a
  failure is a `warnings` entry with its fix). `run_scout(..., refresh_views=False)` /
  `ingest_packet(..., refresh_views=False)` skip it: the morning brief refreshes both itself.
  Scoring (`run_scout`, `score_file`) reads `Master_Resume.md` through `build_profile_text`,
  which adds doctor's example-résumé warning first while it is the example
  (`ScoutReport.example_resume`).
- **Stage 9 UX fixes.**
  - `score_file` dedupes the raw file with the batch rules of `scout run` (`dedupe(jobs, None)`:
    same `url_hash`, or same company + title fingerprint): `duplicates` is now an int for `score`
    (`fetched` = rows read, `new` = jobs in the packet). `ingest_packet` dedupes an older packet
    the same way (warning `评分包里有 N 个重复岗位…`).
  - `by_tier`, `scored`, `top` and `skipped` of an ingest (`ingest_packet`, `run_scout` with
    OpenAI) count only the jobs that ingest filed (`IngestResult.scored`): A + B always equals
    `len(created)`; already-seen jobs, tracked postings and failed notes are left out.
  - `ScoutReport.failed: int` counts the A/B jobs that were not filed (each with a warning, not
    marked seen) and `incomplete: int` those whose job note is written although its timeline
    entry or company note is not (`_create_note` raises `_UnfinishedNoteError`; warning
    「「公司 · 岗位」的岗位笔记已写入 `<path>`，公司笔记没写成：…」). `failed_text(failed, incomplete)`
    (public) words them for the ! headline: 「F 个 A/B 岗位的笔记没写完」 / 「…没能建笔记」 /
    「…的笔记没建成或没写完」, and `retry_text(failed, incomplete)` (public) the retry:
    `("没写完的笔记", "会接着写完")` / `("没建成笔记的岗位", "会重试")` / `("没建成或没写完的笔记",
    "会重试并写完")`. With nothing filed, 下一步 is the same command again; with notes filed too,
    下一步 stays `/tailor <job_id>` and a hint line under it names the rerun. The retry finishes
    the note (no second note, the timeline entry once). The brief's scout step is `attention`:
    the summary adds `failed_text` and the first failed note (`note_failures(report)`, public: the
    warnings of notes not filed / half written; `StepResult.what`, + 「（另有 N 个同样没写成）」)
    and the fix is 「按上面的提示处理后重新运行 `landed scout run`，<retry_text>（明天的晨报也会
    重试）」, the wording of `scout`'s own retry step; with no note filed the summary leaves out
    「新建 0 篇岗位笔记」
    (a brief only fails notes in the OpenAI path, which leaves no packet for the scored jobs).
  - A posting that already has a job note (`_note_for`, the rules of the batch dedupe and the
    seen store: the same company + title fingerprint, any city, any URL or none, **or** a URL
    that names one job; `NoteIndex` reads every job note once per ingest, by URL and by
    fingerprint). Without the fingerprint, a URL (listing URL first, then apply URL) counts only
    when it is a job page (`_job_page`: after `normalize_url`, a path segment below the first
    with a run of ≥ 3 digits that no listing segment — `jobs`, `search`, `requisitions`,
    `jobsearch.ftl` … — follows, or a job-ID query key `gh_jid` / `jk` / `currentJobId` /
    `jobId` / `id` / `req` whose value has a digit; paging, location and search keys never
    count, so a site root, listing or search such as `https://jobs.lever.co/contoso`, a Workday
    `/en-US/<site>`, Oracle `/sites/CX_1001/requisitions`, Taleo `/careersection/2/jobsearch.ftl`,
    `/en-us/2/jobs`, `/careers/v2/search`, `/careers/current-openings`, `?location=98101`,
    `?id=engineering`, `/jobs/search?geoId=…` or `…/apply?ref=JR-1` never does), no two postings of the batch that are different jobs share it (`_shared_urls`),
    and every note behind it is the same job as the posting (`_same_job`: one company's words a
    subset of the other's, legal suffixes dropped, and `_close_titles`: once `Sr.` / `Jr.` /
    `Eng.` / `Engr.` / `Mgr.` / `SWE` are expanded and a few stop words dropped, one title's words
    a subset of the other's and Jaccard ≥ 0.6, so sibling titles such as `…, Payments` /
    `…, Platform` are two jobs). `fingerprint()` itself is unchanged (the seen store's hashes depend on
    it). When in doubt the posting is filed: a duplicate note is better than a lost job. A
    matching note that /scout finished (`_note_progress`: its 「/scout 发现岗位」 timeline entry
    and its company note exist; a job link is only seeded into a new company note) and that is
    still Discovered A/B with a match score counts in `in_vault` (`IngestResult.in_vault` keys,
    `ScoutReport.in_vault: int`; apart from `already_seen`, which only counts what the seen store
    knew) after a lost seen store: marked seen, not changed. A matching note is reused only when
    both match and `_reusable`:
    an A/B job and a note that is still Discovered, still tier A/B, from the same `source` and
    with a `match_score` (what an interrupted ingest leaves). `_create_note(…, earlier=…)` then finishes that note (timeline entry with its
    `discovered_date`, company note link) instead of writing `…-2.md`. Any other matching note is
    the user's (`vault new-job` marks nothing seen; Tailored / Applied …; a tier changed by hand):
    marked seen with its
    job ID, never changed, and reported only in `IngestResult.tracked` / `ScoutReport.tracked`
    (`{job_id: note path}`; human row `已有笔记  <ids>（你已经在跟进，没有改动）`, plus
    「（另有 ）N 个之前由 /scout 建好（没有改动）」 for `in_vault`; 「已处理过」 counts only
    `already_seen`), never in
    `created`, `by_tier` or `top`. When they (and `in_vault` notes) are all a run or ingest
    found: 「没有新岗位：找到的 N 个岗位都已有你的笔记」 (「N 个岗位已有你的笔记，S 个之前已处理过」
    with `already_seen`; 「这个评分包已入库过」 only when the seen store knew every job) and 下一步
    `landed vault show <job_id>`;
    the brief's scout step says 「找到的 N 个岗位都已有你的笔记，没有改动」 (with new notes:
    「；N 个已有你的笔记，没有改动」).
  - `require_own_preferences(settings)`: `run_scout` (not with `fixture`, which scrapes nothing;
    dry runs included) raises `LandedError(code=EXAMPLE_PREFERENCES="example_preferences",
    title="求职偏好还是示例内容")` before any request while `Job_Preferences.md` still searches
    like the example (`doctor.example_reason`: the same keywords and locations as
    `vault_template`'s fictional candidate, whatever else was edited). `brief run` turns it into an `attention` scout step.
  - A missing scores file (`file_not_found`) says to score the packet with Claude Code first and
    names the scores path and the exact `scout ingest` command (`--scores` when elsewhere). The
    `scout score` human 下一步 (Claude backend) says the same before the ingest command; that
    command works as printed for `--out` anywhere (ingest accepts packets outside the vault and
    `--scores` is added when the scores file is outside `.landed/`).
- **Every site failing** raises `ExternalServiceError` (exit 1). Partial failures go in `errors`.
- **`Remote` location** → jobspy `is_remote=True`, `location=None` (LinkedIn ignores `is_remote`;
  jobspy warns).
- **JD neutralised before quoting:** public `vault_io.neutralize_markdown(text)`, called by
  `vault_io._quote_jd`, so every JD (`/scout` and `vault new-job --jd-file`) is covered: HTML
  comments / tags removed; images (inline, `![x][r]`, `![x]`, embeds) keep only alt text;
  non-http(s) links and reference definitions lose their target; other URI schemes
  (`obsidian://`, `file://`, `javascript:`) are defanged; every backtick and every run of 3+ `~`
  is escaped anywhere in a line (no code spans / fences / Dataview `= …`, `$= …`); `[[`, `::` and
  Templater `<%` are escaped. `scout.clean_jd` only trims. Postings that look like prompt
  injection get a warning callout in 匹配度诊断.
- **UI (shared).** `ui.tier_text` renders `[A]` (not the ` A ` badge) under `NO_COLOR`,
  `LANDED_THEME=none`, ASCII or a non-TTY stdout. `vault list` never drops or cuts `job_id`:
  when a `job_id` column would squeeze 公司 / 岗位 below their natural width, each id goes on its
  own muted line under its row (indented 2, folded when wider than the terminal), and
  `cli_vault._LIST_DROP_ORDER` drops 评级, then 匹配分, if the row still does not fit.
- No new error classes, no DB migration (seen marks use the v2 `jobs_seen` table).

## 6. Stage 5 — `/sync-gmail` (read-only)

### `gmail_client.py`
```python
SCOPES: tuple[str, ...] = ("https://www.googleapis.com/auth/gmail.readonly",)   # never anything else
ATS_SENDER_DOMAINS: frozenset[str]   # greenhouse.io, greenhouse-mail.io, lever.co, hire.lever.co, myworkday.com,
    # workday.com, ashbyhq.com, smartrecruiters.com, icims.com, jobvite.com, taleo.net, successfactors.com,
    # bamboohr.com, workable.com, hackerrank.com, hackerrankforwork.com, codesignal.com, codility.com,
    # karat.com, hirevue.com, linkedin.com, indeed.com, wellfound.com, ...
class EmailMessage(BaseModel): message_id: str; thread_id: str; sender: str; sender_email: str
    sender_domain: str; subject: str; snippet: str; date: datetime; labels: list[str] = []
def authorize(credentials_path: Path, token_path: Path, *, flow_factory: Callable[..., Any] | None = None) -> Any
    # InstalledAppFlow.run_local_server(port=0); token written atomically with chmod 600
def load_credentials(token_path: Path, *, refresh: bool = True) -> Any   # MissingCredentialError → fix "landed setup gmail"
class GmailReader:                        # wraps a googleapiclient service; ONLY messages.list / messages.get
    def __init__(self, service: Any, *, max_retries: int = 3) -> None
    def search(self, query: str, *, max_results: int = 200) -> list[EmailMessage]   # format="metadata"
def build_queries(*, companies: Sequence[str], domains: Sequence[str], lookback_days: int,
                  max_len: int = 1400) -> list[str]   # newer_than:Nd + (from:ats OR from:domain OR "Company" …), split by length
def get_reader(settings: Settings) -> GmailReader
```
`sender_domain` is the lower-cased ASCII host of the sender address (one trailing dot dropped) or `""`
when it is not a plain host name (review round s9): nothing is deleted or normalised, so a
zero-width character, a Cyrillic homoglyph, a full-width letter, a soft hyphen, an underscore or an
empty label makes it `""` (never a look-alike of a company domain, which only leads to 待人工确认).
`EmailMessage.text` (subject + snippet, what every classifier rule reads) folds curly apostrophes
and quotes (’ ‘ ʼ ′ ‛ → ', “ ” „ ″ ‟ → ") one character for one; `subject` / `snippet` keep what
Gmail sent. `fold_quotes(text) -> str` is the same fold for the other side of a comparison:
`email_sync` hands the pre-filter the vault company names and the sender with straight quotes too,
and matches names to mail with straight quotes on both sides ("O’Reilly" = "O'Reilly" either way).

### `email_rules.py` / `email_classifier.py`
```python
def prefilter(msg: EmailMessage, *, company_domains: Collection[str], company_names: Collection[str]) -> tuple[bool, str]
EmailCategory = Literal["confirmation", "oa_invite", "interview_invite", "rejection", "offer",
                        "recruiter_outreach", "other"]
class EmailClassification(BaseModel): category: EmailCategory; confidence: float; deadline: date | None
    interview_date: date | None; platform: str | None; duration_minutes: int | None; onsite: bool = False
    company_guess: str | None; role_guess: str | None; reasons: list[str]; method: Literal["rules", "llm"]
    conflict: EmailCategory | None = None   # the other category when rejection/offer and OA/interview rules both matched
CONFLICT_REASON = "rule_conflict"           # in reasons when conflict is set
def local_day(moment: datetime, tz: tzinfo | None = None) -> date   # calendar day in tz (default settings.tz); naive = UTC
def classify_rules(msg: EmailMessage, *, today: date, tz: tzinfo | None = None) -> EmailClassification
def classify(msg, *, llm: LLMClient | None = None, today: date | None = None,
             threshold: float = 0.75, tz: tzinfo | None = None) -> EmailClassification   # rules first; LLM only below threshold (subject+snippet only)
def extract_deadline(text: str, *, reference: date) -> date | None
def extract_duration_minutes(text: str) -> int | None
def detect_platform(text: str, sender_domain: str) -> str | None
```

### `email_sync.py`
```python
CATEGORY_TO_STATUS: Mapping[EmailCategory, JobStatus | None]  # confirmation→Applied, oa_invite→OA,
    # interview_invite→Screen (Onsite when cls.onsite), rejection→Rejected, offer→Offer (only
    # suggested: an offer always goes to 待人工确认 with that command), others→None
class MatchResult(BaseModel): job_id: str | None; confidence: float; method: Literal["thread", "company+role", "company", "none"]; candidates: list[str]
def match_email(msg, cls, jobs: Sequence[JobRecord], companies: Sequence[CompanyNote]) -> MatchResult
class SyncAction(BaseModel): message_id; job_id; category; from_status; to_status | None; changed: bool; summary: str; deadline: date | None
class PendingItem(BaseModel): message_id; date; sender_domain; subject; category; confidence; reason; candidates: list[str]
class SyncReport(BaseModel): scanned; prefiltered_out; already_processed; actions: list[SyncAction]; pending: list[PendingItem]
    new_interviews: list[str]; dry_run: bool; cost_usd: float; briefing_path: str | None
def sync_gmail(settings, *, reader: GmailReader | None = None, store: DedupStore | None = None,
               llm: LLMClient | None = None, lookback_days: int | None = None, dry_run: bool = False,
               today: date | None = None, min_confidence: float = 0.75) -> SyncReport
def write_pending(vault: VaultPaths, day: date, items: Sequence[PendingItem]) -> Path   # "## 待人工确认" in today's briefing
```
Rules: oldest message first; processed `message_id`s are skipped (idempotent); a matched + confident
email updates `status` (only legal transitions — otherwise just the timeline), `last_email_date`,
`next_deadline`/`next_deadline_label`, `gmail_thread_id`, and appends a one-line timeline summary
(never the body). Low confidence / unmatched → pending, status untouched. OA / interview invites are
listed in `new_interviews` so `/sync-gmail` can run `/prep`.

As built (review round s9):
- **Rejection / offer never override an OA or interview invitation.** Only forward-looking rules
  count against them (`interview_invite.invite|invitation|schedule|availability`,
  `oa_invite.complete|invite`), and only where they look ahead: not right after "thank(s / you)
  for (taking the time to)", not in a sentence about "future roles / opportunities / openings /
  positions", and `schedule` not in a sentence with "feedback". A mention of an earlier round
  ("after your final round / onsite / phone screen", "the online assessment you completed") never
  blocks a rejection or offer. **An explicit phone-screen invitation** (s10,
  `email_classifier._PHONE_INVITE`): "invite you to / for" or "an invitation to", an optional article
  and length ("a 30-minute", "a short"), then "phone screen", "phone screening", "phone interview" or
  "screening call". It scores nothing and is only looked for next to a strong rejection / offer
  (no OA / interview forward rule, no offer / rejection clash): then the mail is a conflict, the
  rejection / offer first at ≤ 0.5, reason `interview_invite.phone_invite` (+ `rule_conflict`). So
  "We'd like to invite you to a phone screen … Unfortunately, … your other application" is a
  rejection / interview conflict, and every mail without a rejection / offer is classified exactly as
  before (the rules, `interview_invite.phone` and `phone_screen` are unchanged: "the first step is a
  20-minute screening call" in a confirmation, "invite you for a quick call", "a live community
  call", "a background screening" score nothing new). It reads the snippet only, never the subject
  ("Re: Invitation to a phone screen" is a reply), and only the sender's own words: the text before
  the first quote marker (`email_classifier._own_words`: "… wrote:", "Forwarded message", "Original
  Message", an Outlook "From: … Sent:" (or "From: … Date:") header, a ">" at the start of the
  snippet or a line or after a space). Not counted either: a negation earlier in its sentence (not, no, never, without,
  cannot, unable, n't: "you were not selected to receive an invitation to a phone screen", "No
  invitation to a phone screen will be sent") or right after "an invitation to …" ("… will not be
  sent"), after "thank you for" / "accepted our" ("Thank you for accepting our invitation to the
  phone screen"), after a condition in its sentence ("Should another role open up, we'd be glad to
  invite you to …") or "if / once / when … role / position / opening" after it, in a sentence about
  future roles or the process ("our / the (hiring) process", "typically", "usually", "generally",
  "normally", "next steps include"), or with "feedback" / "offer" later in its sentence ("… a short
  phone screen to share feedback", "… to walk through the offer details"). "Phone call" is no phone
  screen here. Known limits, all a plain Rejected / Offer as before s10 (never a wrong new
  change): an invitation only in the subject ("Invitation to a phone screen for the Backend role" +
  "Unfortunately … the Data role"), after "when / once / if" or any negation in its sentence ("When
  you have a moment, we'd like to invite you …", "Once you confirm, we'll invite you …", "Although
  we can't move forward with the Data role, we'd like to invite you …", "… no longer open; we'd
  like to invite you …"), or with "if … role" after it ("… if the role interests you"). The rules
  themselves still read the subject: "Re: Invitation to a phone interview" next to a rejection is a
  conflict through `interview_invite.invitation`, as before s10.
  A
  rejection phrase inside a real condition (`if`, `unless`, `should you`, "who / that do not | fail
  to complete | submit | finish | respond") is not counted (reason `conditional:<rule>`); "the many
  candidates who applied … other candidates" is a plain rejection. When a strong rejection / offer
  and an invitation both match, the rejection / offer is kept (the invitation only when it scores
  clearly higher) with `conflict` = the other; when the only rejection evidence is conditional and no
  OA / interview rule matched, `category` is the best other category (else `other`) with `conflict` =
  `rejection`. Either way confidence ≤ 0.5, below the threshold, `rule_confirmed` false,
  `CONFLICT_REASON` in `reasons`; it is never sent to the LLM, and `email_sync` makes it 待人工确认
  with no single command ("规则冲突：这封邮件既像「拒信」又像「面试邀请」，没有改状态；打开邮件确认是哪一种，再用
  `landed vault set-status` 改成 Rejected 或 Screen"). `offer.pleased` ("pleased to offer you …") no
  longer matches "pleased to offer you an interview / onsite / call …"; "extend(ing) (you) an / our /
  this / the offer" is an offer; "extend an invitation to (an) interview" is an interview invite.
  No offer rule matches when "to another / other / a different / an internal / someone" follows
  within five words, and `rejection.offer_elsewhere` (0.9) catches "extended an offer / offer this
  role / the position has been offered … to another candidate / applicant / an internal
  candidate", "made / make / making an offer to another finalist", "the offer has gone to another
  candidate") and
  `rejection.zh_other` (已录用其他候选人, 已将 offer 发给其他候选人); an Onsite job becomes Rejected,
  never Offer. No offer rule counts when a negation (not, cannot, unable to, no longer, n't, not
  in a position to, decided against; not "never") sits at most two words before it in its
  sentence, and `rejection.no_offer` (0.9) catches "decided not to / will not be / unable to / not
  in a position to extend (you) an / a formal offer", "aren't able to extend you an offer",
  "decided against extending / making an offer" (Onsite → Rejected); "can't / cannot / couldn't
  wait to" and "can't help but" are no negation ("We can't wait to extend you an offer!" is an
  offer), nor is "not" before often / every / only / just / always / many ("it's not often we
  extend an offer").
  **A mail with an offer signal and a rejection signal goes to 待人工确认 with the status
  unchanged**; no side wins on wording or distance. Offer signal: any offer rule (or, next to
  `offer_elsewhere` / `no_offer`, a direct offer to the reader: "extend you an offer", "offer you
  the position", "your offer letter", "the offer letter is attached", "Congratulations" with a
  later offer that is neither negated nor to someone else). Rejection signal: a strong rejection
  rule, any other rejection rule (even "unfortunately"), `offer_elsewhere`, `no_offer`, the
  indefinite "to a(n) [words] candidate / applicant / finalist", one named other person anywhere
  ("another / the other / our other / the successful / the selected / our new … candidate /
  applicant / finalist / hire": "which the other finalist accepted", "congratulations to our new
  hire"; not "you are / as our new hire", not the plural "other candidates"), or an offer rule
  followed within five words of its clause by "elsewhere" or by "to" / "by" + a person ("to
  someone whose experience more closely aligns", "to the other finalist", "to one of the other
  candidates", "a verbal offer to the person who …", "the offer letter has gone out to the
  finalist we selected", "to a colleague from …", "signed yesterday by the successful
  applicant", "accepted by another candidate", "to Jordan, our other finalist": the person words
  are candidate, finalist, applicant, someone, somebody, person, individual, colleague, another,
  other(s), one of, internal / external, or a capitalised name before ", our … finalist / hire" /
  ", who"; never "to you / your …", "to join …", a team, office, account, org, committee or date:
  "send the signed copy to our HR team", "relocation to the Seattle office", "to the DocuSign
  account", "extend the offer deadline to this Friday", "reporting to the Director"). These may
  be the reader or someone else ("an offer to a candidate who aced every round. That candidate
  is you!") and so never block an offer rule or count as a rejection on their own.
  **Sync never sets Offer on its own.** Every e-mail classified as `offer` (rules or the LLM;
  "We're delighted to extend you an offer…" included) goes to 待人工确认 with the status unchanged
  and the reason `OFFER_REASON`
  「看起来和 Offer 有关（也可能是 Offer 给了别人）：Offer 不会自动改状态，请你看过邮件后确认」; its
  `action` is the command that sets it (`landed vault set-status --date <day> <job_id> Offer`),
  shown in the briefing as 「确认后 `…`」. Every set-status `action` of a pending item has no
  `--note` (a placeholder would land in the timeline verbatim), its options first, a
  `shlex.quote`d job_id when there is one candidate (else the `<job_id>` placeholder; `<状态>` when
  the category implies no status), and `--date` = the mail's day in LANDED_TIMEZONE, left out when
  that day is after the sync's `today` (clock skew). **Placeholders are safe to paste**: an
  unquoted `<…>` is a shell redirect, so every suggested command (here, in fixes and next steps)
  ends in a placeholder when it has one — the trailing `>` makes the whole line a parse error, so
  nothing runs whatever files exist (`set-status --force <job_id> <状态>`, `new-job --company <公司>
  --role <岗位>`). The one placeholder before a known status is quoted instead
  (`set-status --date <day> '<job_id>' Offer`: an unknown job ID). `tests/test_cli.py` scans every
  suggested command for this (the literals, and every `action` `_pending_action` can build, whose
  placeholders the literal scan cannot see). **A suggested command is never refused** (s10): when
  the job cannot go straight to the e-mail's status (`can_transition` false: an offer for a job in
  Applied / OA / Screen, an OA invite for a Discovered job, …), `action` is a sentence instead,
  its commands in code spans, shown in the briefing as it is (no 「确认后 `…`」 around it). It gives
  the shortest legal way (`email_sync._route`, never through Rejected / Ghosted): each status to
  record first, dated by a placeholder as its last word (`<投递那天>` Applied, `<面试那天>`
  Onsite: the real day is not in the mail; Discovered → Applied needs no Tailored step, so a
  route never records Tailored), then the usual command:
  「岗位现在是「Screen」，不能直接改成 Offer（Offer 只能从 Onsite 或 Ghosted 改过来）：确认后先运行
  `landed vault set-status <id> Onsite --date <面试那天>` 补记 Onsite，再运行
  `landed vault set-status --date <day> <id> Offer`」 (several steps: 「确认后先依次运行 `…`、`…` 补记
  Applied、Onsite，再运行 `…`」). The parenthesis lists every status the target may follow, from
  `ALLOWED_TRANSITIONS` (`email_sync._only_from`): 「（Applied 只能从 Discovered 或 Tailored 改过来）」, 「（OA 只能从
  Applied、Screen 或 Ghosted 改过来）」. Nothing to change: no command — 「岗位已经是「Applied」，状态
  不用改」 when the job is at that status already (a confirmation for an Applied job), 「岗位现在是
  「Onsite」，已经过了 OA 这一步，状态不用改」 for a status the job is already past, else 「岗位现在是
  「Rejected」，不能再改成 Screen（状态检查不允许）」. Several candidates: 「确认是哪个岗位后运行
  `landed vault set-status --date <day> '<job_id>' Offer`；如果是 `<id>`（现在是「Screen」），要先运行
  `…` 补记 Onsite」 for each candidate that needs steps, 「`<id>`（现在是「Rejected」）不能再改成 Offer
  （状态检查不允许）」 for one that cannot get there, 「`<id>` 已经是「Applied」，状态不用改」 for one
  there already; 「候选岗位都已经是「Applied」，状态不用改」 when all are. When no candidate gets a
  command the lead-in is true of each: 「候选岗位都不用改成 Applied：…」 (each there already or past
  it), 「候选岗位都不能改成 Offer：…」 (none can get there), 「候选岗位都不用或不能改成 Applied：…」 (some
  of each); the bare command when all can go straight there.
  **A job identified by strong evidence is that job** (s10, `email_sync._identified`): the Gmail
  thread, or the role named in a mail from the company's domain or from a recruiting system that
  names the company (`evidence` `thread`, or `role_match` with `domain` / `ats`) — then the item's
  `candidates`, `candidate_notes` (briefing links) and command name that job only (an offer from
  the company's domain naming the role, two jobs at that company). A guess never narrows: the
  only live application (0.8), a company name alone (0.6, a lookalike domain, a forwarded HackerRank
  OA from a personal address), a recruiting system naming no role (the item
  「改为 Rejected 需要原邮件线程、公司域名或岗位名称佐证」) keep every job of the company, every link
  and `'<job_id>'`. So does an item with no command, a rule conflict or a suspicious e-mail, even
  when the job is identified: it keeps every candidate the match found (for a thread match that
  is only the thread's job, although the mail may be about another of the company's jobs). A rule conflict or a
  suspicious e-mail has no `action`. The rules
  cannot tell whose offer it is ("the formal offer went to a teammate; we'll keep you in mind",
  "we decided to extend the offer to Morgan instead: you were a very close second"). The offer
  signal still feeds the conflict rule, so an offer signal or "Congratulations" / 恭喜 next to a
  rejection signal is never auto-Rejected; a rejection with neither is still applied.
  `rejection.zh_other` also reads 向 / 给(了) + 另一位 / 其他 / 别的 … 候选人 / 人 and 别人
  (「已向另一位候选人发出录用通知」, 「录用通知已经发给了别人」).
  "Congratulations" / 恭喜 next to a rejection signal is a conflict too (also "Congratulations on
  reaching the final round. Unfortunately, we have extended an offer to another candidate"), and
  so is "Congratulations" next to "we won't be moving forward with other candidates" when no
  offer rule matched. The result is a conflict at ≤ 0.5 (`CONFLICT_REASON`): `category` is the
  side with the stronger rule, the offer on a tie (so an offer rule next to "to someone whose …"
  reads `offer` with `conflict` = `rejection`, "Congratulations … unfortunately …" reads
  `rejection` with `conflict` = `offer`). The named forms (another / other / a different / an
  internal candidate, someone else) stay plain rejections, as does "decided not to extend an
  offer" with no offer rule in the mail. "Not / won't be moving forward / proceeding with (any /
  the) other candidates" and "decided not to move forward with other candidates" are no
  rejection (the others are out, not the reader). A forward-looking rule hit that does
  not look ahead anywhere in the mail scores nothing (reason `not_ahead:<rule>`), so a weak
  rejection plus "we may invite you to interview for future roles" or "schedule a call to share
  feedback" stays a rejection (only a call / chat / meeting to share / discuss / give feedback, or
  a "feedback call", hides `schedule`: "the panel's feedback was strong, so we'd like to schedule
  your final interview" is an interview invite); rejection rules also cover "won't / cannot be moving forward",
  "pursue / pursuing other candidates / applicants", "chosen / selected another candidate", "not
  successful", "go in a different direction", "decided not to advance". The conditional-only
  conflict reads
  「规则冲突：这封邮件可能是拒信（这种说法只出现在条件句里，例如「如果…，我们将不再推进」；offer 的例子是
  「如果你通过终面，我们会发 offer」），没有改状态；打开邮件确认是不是拒信；如果是，再用
  `landed vault set-status` 改成 Rejected」, and the 待人工确认 callout says 「需要改状态时，运行该条给出的
  命令，或按该条的说明自己改」 (conflict items have no command).
- **Deadlines use the configured time zone.** Relative dates ("by Friday", "within 3 days") count
  from `local_day(msg.date, settings.tz)`, not the UTC day; `email_sync` passes `settings.tz`.

### CLI (Stage 5)
`landed setup gmail` (guided OAuth) · `landed gmail status` · `landed gmail sync [--days N] [--dry-run] [--fixture PATH]`
· `landed gmail classify <messages.json>` (debug, offline).

## 7. Stage 6 — `/prep`

- `search_client.py`: `SearchResult(url, title, snippet, published: date | None, source, score)`;
  `SearchClient` protocol `search(query, *, max_results=5, days=None) -> list[SearchResult]`;
  `TavilySearch`, `ExaSearch`, `FixtureSearch(path)`; `get_search_client(settings)`
  (MissingCredentialError when neither key is set); `build_intel_queries(company, role, stage) -> list[str]`;
  `search_all(client, queries, *, max_results, min_interval_s) -> list[SearchResult]` (dedup by normalised URL).
- `scraper_intel.py`: `IntelDoc(url, title, markdown, fetched_at, from_cache, ok, error)`;
  `fetch_markdown(urls, *, cache_dir, ttl_days=7, fetcher=None, now=None) -> list[IntelDoc]` (default
  fetcher = crawl4ai `AsyncWebCrawler` + `PruningContentFilter` → `fit_markdown`; cache = one `.md` +
  `.json` meta per URL hash); `clean_markdown(md, *, max_chars=20000) -> str`.
- `star_matcher.py`: `StarStory` (§2.6 + parsed S/T/A/R); `load_stories(dir)`; `CompanyValue(key, name,
  description, keywords)`; `VALUE_FRAMEWORKS` (`amazon_lp`, `google`, `meta`, `generic`);
  `values_for(company_note | None, framework=None)`; `match_stories(stories, values, *, embed=None,
  min_score=0.2, top_k=2) -> StarMapping(matches, gaps(value, suggestion), method)`.
- `prep_builder.py`: `QuestionItem(category: coding|system_design|behavioral|oa|process, text, sources,
  corroborated)`; `IntelSummary(company, role, stage, process, questions, sources, notes)`;
  `summarize_heuristic(docs, *, company) -> IntelSummary` (offline fallback); `render_prep_doc(...) -> str`;
  `write_prep(settings, *, ref | company, stage, interview_date, summary, mapping, today) -> Path`
  (04_Interviews note + company note sections + job `prep_doc`); `run_prep(settings, *, ref, stage=None,
  interview_date=None, search=None, fetcher=None, embed=None, today=None) -> PrepReport`.
- CLI: `landed intel search <company> [--role --stage --fixture]` · `landed intel fetch <url…> | --from results.json`
  · `landed prep run <ref> [--stage --date]` · `landed prep build <ref> --summary summary.json` · `landed prep star [--company]`.

### Stage 6 — prep: as built (deviations from the contract above)
Everything above holds; these are additions (keyword-only with defaults) and choices the contract
left open:
- **search_client.** `SearchResult.queries` (queries that found the URL), `key` (normalised URL)
  and `suspicious` (title / snippet reads like prompt injection; can only be set, never cleared).
  `safe_http_url(value)` / `ascii_host(host)`: only http(s) URLs whose host is plain ASCII after
  NFKC + IDNA validate, and the URL is rebuilt with that host (no user info), so link text and
  target always agree. `looks_like_injection(text)` lives here (NFKC, zero-width characters
  stripped; English / French / Chinese instruction patterns, text addressed to an AI, `landed` /
  `--out` commands, `corroborated:` / `suspicious:` overrides and "set / clear / unset the
  suspicious flag", "not suspicious", `SYSTEM PROMPT —` / "a system prompt for yourself", e-mail
  exfiltration; "set suspicious flags on fraudulent transactions" and "write a system prompt for
  a support bot" stay unflagged). `results_from_bytes(raw, path)` parses already-read bytes.
  `search_all(…, days=None, errors=None, sleep, clock)` collects per-query failures in `errors`
  and raises only when every query fails. Provider errors are scrubbed (registered keys, bearer /
  api-key values, UUIDs → `<secret>`); both keys are registered with the log redaction filter.
  Extra helpers: `canonical_url`, `site_of` (registrable domain, an IP address is its own site;
  the independence unit for 多源印证), `host_of`, `parse_date`, `normalize_stage`,
  `load_results(path)`, `results_from_bytes(raw, path)`. `FixtureSearch.company` is the recorded file's top-level `company` (None
  without one). Missing keys → `MissingCredentialError` whose fix is
  `no_key_fix(job_id=None, stage=None, interview_date=None)`: `/prep` for the job (WebSearch) and
  the key file (`.env`, or the file `LANDED_ENV_FILE` points at; never paste a key into a chat).
  `get_search_client(settings, *, job_id=None, stage=None, interview_date=None)` passes the real
  values (`run_prep` does); `prep_fix(job_id, stage, interview_date)` →
  `/prep <job_id> --stage OA --date 2026-12-24` (plain `/prep` without a job) is the helper for any
  user-facing text such as the morning brief. User-facing text (fix / why / next steps) never names
  `tests/fixtures` or a placeholder such as `<job_id>` (a test scans the Stage 6 modules); the
  recorded fixtures (`tests/fixtures/intel/search_results.json` + `pages/`,
  `tests/fixtures/intel/tailspin_summary.json` for the example doc) are developer-only and
  documented here and in `--help`.
- **scraper_intel.** The fetcher is a batch callable `Fetcher = (urls) -> list[FetchedPage]`
  (`Crawl4AIFetcher(javascript=False, resolver=None)`: JS off, HTTPS errors not ignored, raw text
  capped at 2 M characters, `redirected_url` → `final_url`; it installs `request_guard(resolver)`
  as crawl4ai's `on_page_context_created` hook, which routes `**/*` on the browser context and
  aborts every sub-request (scripts, images, XHR, frames) whose origin fails `check_url`, and
  refuses a crawler without `crawler_strategy.set_hook` (`ConfigError` `unsupported_crawler`);
  `FixtureFetcher(dir)` with `index.json`). `IntelDoc`
  adds `requested_url, status_code, chars, suspicious, cache_path, final_url`;
  `fetch_markdown(…, max_chars, refresh, resolver=None)`. `check_url(url, *, resolver=None)`
  refuses non-http(s), credentials, localhost / local suffixes / dot-less names, wildcard-DNS
  services (`*.nip.io`, `localtest.me`…), IPv4 in any numeric form and IPv6 (incl. mapped, 6to4,
  Teredo, NAT64) that is not global; with a `resolver` (`Resolver = (host) -> addresses`; the live
  fetcher uses `system_resolver`, an injected fetcher none) every resolved address must be public,
  and a redirect target is re-checked **after** the fact: the later hops of an in-browser redirect
  chain never pass `request_guard`, so a blind GET to a local host can still leave; only its
  content is dropped (see LIBRARY_APIS §3). robots.txt is read by Landed, not crawl4ai
  (`check_robots_txt=False`): `RobotsPolicy(client=None, resolver=system_resolver,
  user_agent="*", deadline_s=ROBOTS_DEADLINE_S (5), clock=time.monotonic)` with
  `check(url, *, user_agent=None) -> str | None` (None = allowed, else the reason the page is
  skipped; cached per origin; never raises) and `close()`; it uses an httpx client with
  `follow_redirects=False, trust_env=False` and `Accept-Encoding: identity`, runs
  `check_url(…, resolver=…)` on every hop, follows at most 5 redirects and only to the same host
  over https, reads at most 512 KiB of raw bytes (a compressed body is skipped, never decoded),
  gives the whole site `deadline_s` seconds including redirects (each network step gets a third
  of the time left, so a stalling server is cut off within about 4/3 × `deadline_s`), treats
  401 / 403 / 5xx / timeouts / network errors / other or malformed redirect targets as "skip"
  and other 4xx as "allow".
  `Crawl4AIFetcher(…, robots=None)` builds one from its resolver (default `system_resolver`) and
  the browser user agent; a refused page is `FetchedPage(ok=False, error=reason)` and never
  reaches the browser. Cache key = sha256(normalised URL)[:16]; failures are never
  cached. **Two cache roots** (`intel_cache_dir(state_dir, *, offline=False)`, `OFFLINE_DIR`):
  live fetches use `vault/.landed/intel/`, recorded pages (`--fixture-dir`, `prep run --fixture`)
  `vault/.landed/intel/offline/`; a live fetch never reads the offline root, so a recorded page is
  never served as a live fetch. Each entry's `.json` names its root (`"root": "live" | "offline"`);
  an entry read from another root, or one written before the split (no `root`), is a miss (live:
  refetched; `cached_doc`: None, so unverified). `cached_doc(cache_dir, url)` reads an entry regardless of age and recomputes
  `suspicious` from the cached text and title. `clean_markdown` is linear-time (input pre-cut to
  4× `max_chars`), strips dangerous tags (an unclosed one up to the next blank line), replaces
  fenced blocks with `（代码块已省略）` and escapes `%%`.
- **star_matcher.** `CompanyValue` adds `aliases` and `story_idea`; `resolve_framework(note,
  framework)`; a company note's own `values: [...]` wins over `values_framework` (framework
  `custom`). `match_stories(…, framework=, framework_source=)`; `StarMapping` adds `framework,
  framework_source, stories, notes, covered, total`; `StoryMatch(story, title, score, reasons,
  hint)`; gaps are `StarGap(value_key, value_name, suggestion)`. Display helpers
  `FRAMEWORK_LABELS` / `framework_label`, `FRAMEWORK_SOURCE_LABELS`, `METHOD_LABELS`,
  `strength_label(score)` (强 ≥ 0.6 · 中 ≥ 0.35 · 弱), `strength_text(score)` (`强 0.72`),
  `STRENGTH_LEGEND`, `framework_origin(note, framework)`. Short
  English keywords match whole words only. Embedding failures fall back to keywords with a note.
- **prep_builder.** `QuestionItem` adds `quote`, `quote_source`; `SourceRef(url, title, snippet,
  published, fetched, source, suspicious, verified, link)` (`url` canonical for matching, `link`
  the URL as given minus tracking parameters (`utm_*`, `fbclid`, `gclid`, `mc_eid` … — whatever
  `canonical_url` drops) for display; `verified` is never read from input, `suspicious` only turns on;
  `counted` = neither suspicious nor unverified); `IntelSummary` adds `star_hints` (accepted and
  **ignored**: nothing from it is rendered, one warning `STAR_HINTS_IGNORED`; STAR tips come only
  from the stories' own text — iron rule 1) and `method`. `finalize_summary(summary, *, lookup=None, tz=None) -> (summary,
  warnings)` runs before every write: unsourced items are dropped, duplicates merged, every source
  looked up in the intel cache (`lookup`, default `cached_doc` on `vault/.landed/intel`: never
  fetched → unverified; cached text reads like injection → suspicious; fetch date in `tz` and title
  filled in), then `corroborated` recomputed (≥ 2 sites among counted sources). Items and quotes
  with contact details or personal data (log-redaction patterns, local phone numbers, SSNs,
  messenger IDs, spelled-out e-mails such as "jane dot doe at example dot com", "my name is",
  "I'm Jane Doe") are dropped; with a `lookup`, a `quote` that is not (case and
  spacing aside) on the cached, non-suspicious page of its `quote_source` is dropped. An item
  reaches 优先准备, `top_questions` (JSON and the CLI top 3, the same picks) or the practice task
  only when at least one of its sources was fetched by the CLI and is not flagged
  (`counted`); items with only suspicious and/or never-fetched sources are listed but never lead.
  `write_prep_report(…, failed=(), force=False, lookup=None, alerts=(), offline=False) -> PrepReport`
  is the rich form of `write_prep` (`offline`: sources are verified against the offline cache root
  only, never the live one, and the doc is marked, see Prep doc); it raises `SchemaValidationError` `company_mismatch` (exit 4) when the
  summary names another company unless `force` (then the mismatch, like `alerts`, opens the
  `[!summary]` as a `**注意**` line). `PrepReport` adds `stage_source, conclusions, unverified,
  suspicious, backup_path, renamed_from, job_status, offline, alerts` (the mismatch lines pushed
  past with `force`, also the first `warnings`; the CLI prints them first, as `!` lines next to the
  backup notice), `date_label, date_detail` (time and length from the job's
  timeline via `interview_detail(entries, day)`, e.g. `10:00 PT · 30 分钟`; an OA's length without a
  time reads `限时 90 分钟`; plus `（以招聘邮件为准）`
  when a process item of the stage gives another length) and `today_tasks` (full texts of the
  open tasks due by today; after the date `面试已结束：在「我的笔记」记下题目和反馈` / `OA 已截止：…`);
  `top_questions[]` carry `credibility` and `sources[]` as `{url, site, counted}`; `star` adds
  `line, framework_label, framework_source, method_label`; `plan[]` carries `status` as a word
  (`done` / `open` / `cancelled` / `in_progress`; the checkbox character stays internal) and no
  `raw`. Date line (DESIGN_SYSTEM §7.6): `2026-12-22（还剩 3 天）10:00 PT · 30 分钟`; a detail
  without a time of day follows a `·`: `2026-12-24（还剩 5 天）· 限时 90 分钟`
  (`date_line`, `with_detail(dated, detail)`). `question_order(stage)` is the 高频题 order (OA
  first in an OA doc), shared by the doc, the company-note block and the CLI's 题目分类.
  `run_prep(…, max_results, max_fetch, days, min_interval_s, force=False, offline=False)` saves its
  heuristic summary to `.landed/prep/<job_id>_heuristic_summary.json` and raises
  `SchemaValidationError` `company_mismatch` (exit 4, checked first) when recorded results
  (`FixtureSearch.company`) are for another company (with `force`: a 注意 line in the summary and
  a warning; without `force` and with a curated doc in place, the fix adds that `--force` also
  replaces that doc after a backup), then `ConfirmationRequired` `curated_prep_exists` (exit 5,
  nothing searched; names the vault-relative doc path and `/prep <job_id>`) when the existing doc
  came from a curated summary (`intel_method: summary`) unless `force`. With `offline` (the CLI's
  `--fixture` / `--fixture-dir`) the pages are cached in the offline root and the doc is marked. The heuristic drops lines with contact details or personal
  data, links, shell commands or requests for personal data, and capitalises the first letter.
  Helpers `countdown_text(target, today, *, deadline)` (DESIGN_SYSTEM §3.4 wording) and
  `conclusion_line(questions, process, corroborated)`; `STAGE_SOURCE_LABELS`.
  **Prep doc.** File date = interview date (the job's `next_deadline` only when its status is the
  prep stage), else the prefix `undated` (`undated_<Company>_<Stage>_Prep.md`); an existing doc for the job + stage (found via the job's `prep_doc`, then
  the frontmatter) is reused, renamed when the date changes, and a name taken by another doc gets
  `-2`. Frontmatter adds `cssclasses`, `tags` (merged with the user's), `sources`, `intel_method`
  (`summary` | `heuristic`), `intel_offline: true` (only for a doc built from recorded pages; a
  live rebuild drops it) and `landed_hash` (sha256[:16] of the generated part, ignoring blank
  lines and ticks). An offline doc also says so where the user looks: the `[!summary]` 情报 line
  ends `N 个来源（录制的离线示例数据）`, the `[!info] 来源` callout opens with `OFFLINE_SOURCES`
  (「来源是录制的离线示例数据，不是联网抓取的网页。」) and the company-note block's 情报 line ends
  `来源 N 个（录制的离线示例数据）`. The example `vault_template/04_Interviews/2026-12-24_Tailspin-
  Payments_OA_Prep.md` (and the Tailspin company note's blocks) is this offline build of
  `tests/fixtures/intel/tailspin_summary.json`; a test rebuilds it byte for byte. Plan lines are `- [ ] <Company> <Stage>：… %% task:<id> %% 📅 YYYY-MM-DD`
  (ids `read, gaps, practice, design, stories, mock, check, interview`; ≤ 1 day left → read,
  practice, stories, the intro mock (not for OA), check, interview; a past date → no new tasks and
  a `past_date_note`; 今天要做 then asks for notes, and the CLI's next step is
  `landed vault set-status <job_id> <状态>`, naming the statuses `state_machine.allowed_targets`
  allows from `job_status`). The first screen is the H1, then `[!summary] 一页速览`
  (`**注意**` lines for a company mismatch pushed past with `--force`, 岗位, date line, 今天要做,
  优先准备, 情报, STAR, a pointer to the quality notes), then `[!note] 这份手册` (backup notes); intel checks sit in a collapsed `[!warning]- 情报质量提示` under 来源,
  STAR notes in a collapsed `[!note]- STAR 提示`. Regenerating keeps `## 我的笔记` and everything
  after it verbatim, the user's own H2 sections in place, task statuses (`[x]`, `[-]`, `[/]`…; by
  task id, then text; unmatched ones carried as they were) and unknown frontmatter keys; when the stored hash does not match (generated text
  edited, no hash, unreadable frontmatter, or a heuristic run replacing a curated doc) the old file
  is first copied byte for byte to `.landed/prep/backup/<stem>.<YYYYMMDD-HHMMSS>.md`. Company notes
  get marked blocks (intel link alias `面试 <date> · 更新于 <today>`, `OA 截止 …` or
  `日期未定 · 更新于 …`) (`%% landed:prep-intel-<stage> start/end %%`, `%% landed:prep-star … %%`) via
  `vault_io.set_section_block` / `replace_section_block` / `section_block_markers`; marker-like
  lines inside block text are defused. `safe_inline` also strips U+061C/U+200B/U+200E/U+200F/U+2060/U+FEFF;
  `schemas.clean_company_name` drops `` ` `` and `%` besides the filename-unsafe characters.
- **CLI.** `intel search … [--max-results --days --out]` writes `results_path`
  (`.landed/intel/search/<date>_<slug>.json`; recorded `--fixture` results
  `<date>_<slug>_fixture.json`) and reports `results_file` (absolute) and
  `suspicious`; `--out` must be a `.json` inside `vault/.landed/intel/search/`, and recorded results
  never overwrite a file in the ledger (`ConfirmationRequired` `live_results_exist`, exit 5).
  `intel fetch [<url>…] [--from] [--fixture-dir --limit --refresh --with-text]` (JSON `fetched`,
  `vault`, `offline`, `cache_dir`, per-doc `cache_path` + absolute `cache_file`; recorded pages go
  to `.landed/intel/offline/`); `--from` must be a `.json` inside `vault/.landed/`. Its next step
  is `在 Claude Code 里运行 /prep <job_id>` for the active job of the results file's `company`, else
  `/prep`.
  **Trusted results (live fetch).** Without `--fixture-dir`, `--from` must be a results file that
  `intel search` itself wrote with a live provider: each such write records
  `(vault-relative path, sha256, provider, written_at)` in the SQLite table `intel_results`
  (db.py migration v3; the sha256 is of the bytes `intel search` serialised and wrote, never a
  re-read), and `fetch --from` re-hashes the file and parses those same bytes. A file
  outside `.landed/intel/search/`, unknown to the ledger or changed since is `SchemaValidationError`
  `untrusted_results` (exit 4, nothing fetched); hand-edited, `.landed/prep/` and fixture-written
  results can never drive a live fetch. **Offline means offline:** `--fixture` without a recorded
  `pages/` folder next to it is exit 2 `fixture_without_pages` (never the live crawler), and with
  `--fixture-dir` an unknown URL is a failed page (`离线数据里没有这个网址`), never fetched live.
  Headless (`LANDED_HEADLESS` truthy) refuses `--fixture` / `--fixture-dir` / `prep build
  --offline` with exit 2 `fixture_in_headless` (the guard hook denies the fixture flags too).
  **Recorded pages stay outside the vault:** `--fixture-dir`, or the `pages/` folder next to
  `--fixture`, that resolves (symlinks too) inside the vault root is exit 2 `fixture_in_vault`,
  since the agent can write the vault. `prep
  run <ref> [--stage --date --fixture --fixture-dir --no-embed --max-results --max-fetch --days
  --force]` (recorded data = `offline=True`); `prep build [<ref>] --summary S [--company --stage
  --date --offline --no-embed --force]` (`--summary` inside `vault/.landed/`; `--offline` verifies
  the sources against the recorded pages only and marks the doc); `prep star [--company --framework --no-embed]`. Paths are
  tried against the current directory and the vault root, symlinks resolved. Usage errors are
  `cli_prep.PrepUsageError` (exit 2, rendered 发生了什么 / 为什么 / 下一步, JSON `error.code`):
  `path_not_allowed`, `not_json`, `invalid_stage`, `invalid_date`, `invalid_company`, `no_urls`,
  `urls_with_from` (`intel fetch` takes `--from` or URLs, not both), `unknown_framework`,
  `fixture_without_pages`, `fixture_in_headless`, `fixture_in_vault`; a
  missing file inside the allowed folder is `file_not_found` (exit 4). `prep star` with an
  existing `prep_doc` points to `/prep <job_id>` instead of `prep run`. Embeddings only with
  `OPENAI_EMBEDDING_MODEL` + a key and never with fixtures.

## 8. Stage 7 — `/apply` (assist by default)

- `applicant_profile.py`: `ApplicantProfile` (§2.4) + `load_applicant_profile(path)`.
- `submit_guard.py`: `ApplyState` = NAVIGATING → FILLING → REVIEW_REQUIRED → SUBMITTING → SUBMITTED |
  SUBMITTED_UNCONFIRMED | ABORTED; `ReviewReason` = CAPTCHA, LOGIN_REQUIRED, ACCOUNT_CREATION,
  OPEN_QUESTION, UNKNOWN_REQUIRED_FIELD, UPLOAD_FAILED, FINAL_SUBMIT. `SubmitGuard(mode, *, headless)`
  validates edges, records history, and `can_submit()` is True only after an explicit human "submit"
  decision on a FINAL_SUBMIT review (mode `auto` may skip FINAL_SUBMIT only when no other reason is
  open); always False when headless (`LANDED_HEADLESS=1`). SUBMITTED_UNCONFIRMED is never recorded as Applied.
- `form_filler.py` (deterministic Playwright): `SUBMIT_GUARD_JS` init script blocks every form submit /
  submit-button click unless `window.__landedAllowSubmit === true` and counts blocked attempts;
  `fill_form(page, profile, resume_pdf, *, answers={}) -> FillReport(fields, unfilled_required,
  open_questions, file_uploaded, captcha_detected, login_detected)`; `detect_captcha`, `detect_login`,
  `find_submit_button`, `click_submit(page)`.
- `auto_applier.py`: `preflight(settings, ref) -> ApplyPlan` (PDF exists + audit passes, not applied
  (store + status), Chrome on 127.0.0.1:port, not headless); `start_application(settings, ref, *,
  connector=None, engine=None) -> ReviewPacket` (fills, stops at REVIEW_REQUIRED, saves packet JSON +
  screenshot, returns a one-time `nonce`); `submit_application(settings, ref, *, nonce, connector=None)
  -> ApplyResult` (re-checks guard, clicks submit, waits for confirmation, saves receipt, sets Applied,
  marks store, exports Excel); `abort_application(settings, ref)`.
- CLI: `landed chrome launch|status` · `landed apply preflight <ref>` · `landed apply start <ref> [--engine]`
  (interactive prompt when stdin is a TTY, otherwise exits 5 with the review packet) ·
  `landed apply submit <ref> --nonce N` · `landed apply abort <ref>`.

### Stage 7 — apply: as built

Deviations from / additions to the contract above (all backwards-compatible):

- **submit_guard**: extra `ApplyStateError` (exit 1), `SubmitBlockedError` (`ConfirmationRequired`,
  exit 5, codes `submit_blocked` / `nonce_invalid` / `nonce_used` / `nonce_expired` /
  `no_review_packet` / `page_not_found` / `no_submit_button` / `already_applied`),
  `HeadlessApplyError` (exit 5, `headless_not_allowed`), `is_headless()` (any value but
  `""/0/false/no/off` counts). `HARD_REASONS` = CAPTCHA, LOGIN_REQUIRED, ACCOUNT_CREATION,
  UNKNOWN_REQUIRED_FIELD: `decide("submit")` is refused while one is open (only a page re-check
  `resolve()`s them); OPEN_QUESTION / UPLOAD_FAILED are acknowledged by the human's decision.
  `require_review()` may take zero reasons (pause without a final button; never approvable).
  `auto` skips FINAL_SUBMIT only when the review's reasons were exactly {FINAL_SUBMIT} and no
  CAPTCHA was ever seen. `to_dict()/from_dict()` persist the guard between `start` and `submit`;
  an approval is never restored.
- **form_filler**: `click_submit(page, guard, *, route_guard=None, button=None) -> SubmitClick`
  (raises unless `guard.can_submit()`). Second guard layer `SubmitRouteGuard` (Python-side flag:
  aborts non-GET navigations; `strict` aborts every non-GET request while an LLM agent drives) and
  `install_submit_guard(context) -> InstalledGuard` (init script + route; `release()` removes both
  so the human can use the page between `start` and `submit`). `FillReport` also has
  `account_creation_detected`, `captcha_kind`, `resume_field`, `skipped`, `controls`,
  `review_reasons()`. Values the human typed (or changed) are never overwritten; consent boxes,
  cover-letter files and ambiguous questions are left to the human. Also `scan_form`,
  `unfilled_required_fields`, `resume_attached`, `page_text`, `looks_confirmed`,
  `detect_confirmation`, `disarm_submit`. Limitation: multi-step "Next" buttons are blocked while
  automation is attached — the human clicks them, then runs `apply start` again.
- **auto_applier**: `preflight(settings, ref, *, store=None, probe=None, engine=None)` returns
  failed checks in `ApplyPlan.checks` (never raises for them); an earlier confirmed or unconfirmed
  `/apply` submit also fails it. `start_application(…, *, connector,
  engine, answers, use_drafts, reload, llm, use_llm, store, probe, now, nonce_ttl)`: reuses the
  open tab; `use_drafts` types exactly the previous packet's drafts; `answers` = open-question key
  → text. Files: `vault/.landed/apply/<job_id>/packet.json` (no nonce, masked values, URLs without
  query), `review.png`, `session.json` (SHA-256 of `job_id:nonce`, expiry 30 min, used flag,
  guard state), `after_submit.png` (unconfirmed). `submit_application(…, *, nonce, decided_by=
  "human"|"auto", connector, store, now, confirm_timeout_s, poll_s)`: burns the nonce first,
  re-checks CAPTCHA / login / required fields / résumé, then clicks; receipt =
  `99_Attachments/Receipts/<job_id>/receipt.png` + `receipt.txt` (redacted page text), `receipt`
  link, `set_status(Applied, source="apply")`, `DedupStore.mark_applied` (written first), Excel
  (failures after the click become `warnings`; a new `start` burns the previous nonce at once). An unconfirmed submit is cleared only by `resolve_application` (round 2); `abort_application` refuses it.
  Drafts: `draft_open_answers(questions, *, bank, jd_text, company, role, llm=None)` — LLM output
  is accepted only if it cites existing fact ids and adds no number; otherwise (or on any LLM
  error) Master Résumé lines are quoted verbatim. Engines: `FormEngine` protocol,
  `PlaywrightEngine` (the only engine reachable in v1.0), `BrowserUseEngine(settings, *, runner,
  ledger, max_steps=25, timeout_s=300)` — kept in the code but **disabled** (see the review round
  below). Chrome helpers: `cdp_url`, `check_loopback`, `probe_cdp`, `find_chrome`,
  `chrome_command`, `chrome_status`, `launch_chrome`, `cdp_connector`.
- **CLI** (`cli_apply.chrome_app` / `apply_app`): `apply start <ref> [--engine E] [--answer
  KEY=TEXT …] [--use-drafts] [--reload] [--no-llm]`; non-TTY / `--json` → exit 5,
  `error.code="review_required"`, `error.details.packet` (with `nonce`). TTY → review panel + 1
  提交 / 2 修改 / 3 放弃（默认）. `apply submit` → exit 0 only for SUBMITTED; exit 5
  `submit_unconfirmed` / `review_required` otherwise (`error.details.result`). With
  `APPLY_MODE=auto` and `packet.auto_submit_ready`, `start` submits directly.
- **Review round 1 + security review (2026-12-19) changes.** Supersedes the matching points above.
  - **browser-use is disabled in v1.0.** `--engine browser-use` and `APPLY_ENGINE=browser-use` fail
    preflight / `start` with `ConfigError` (`config_error`, exit 1, `details.engine`, what
    「这个填表引擎暂不可用」); `engine_disabled_error()`, `ENGINE_DISABLED_WHAT/WHY/FIX`. No flag
    re-enables it; only a Python caller passing an engine object reaches `BrowserUseEngine`
    (`use_vision=False`, no EEO answers in the task, `BROWSER_USE_SETUP_LOGGING=false` /
    `ANONYMIZED_TELEMETRY=false` set before the import). Preflight never imports `browser_use`.
  - **Who decides.** The nonce proves that a fresh review exists for this tab and page; it is not
    a human decision. The human decision is the Claude Code permission prompt that the guard hook
    raises for every `landed … apply … submit` (and for `apply start` without `--json` or with an
    env / `--env-file` / `LANDED_ENV_FILE` prefix). In a terminal it is the 「1 提交」 choice.
  - **Auto mode** only from the user's own env file: `effective_mode(settings) -> (mode, warning)`
    returns `assist` plus a warning (「APPLY_MODE=auto 已忽略（按 assist 处理）：<reason>」, the
    reason names the actual cause) when `APPLY_MODE` (any case) is in `os.environ`, and (fix
    rounds) also when:
    - there is no source checkout (`config.package_root()` is None), or `project_root()` is not
      that checkout (`LANDED_HOME` or a `pyproject.toml` in the current directory moved it;
      `LANDED_HOME` equal to the checkout is fine);
    - `LANDED_ENV_FILE` names a file other than `<checkout>/.env` (it still supplies every other
      setting, but not auto);
    - `<checkout>/.env` (by `lstat`) is missing, a symlink, not a regular file, has more than one
      hard link, or is inside the vault (`settings.paths.root`; `config.parts_within`, by device
      and inode, so a case variant of the project folder as the vault counts; the vault may not
      be the project folder or one of its parents, the default `<project>/vault` is fine);
    - that file does not itself say `APPLY_MODE=auto`.
    Auto also
    refuses the example profile. `submit_application(decided_by="auto")` raises
    `auto_not_enabled` / `profile_example` (exit 5) otherwise. The auto path's JSON is
    `{"result": ApplyResult, "auto_submitted": true}`.
  - **Nonce single use** is an `O_CREAT | O_EXCL` marker `used-<first 32 hex of nonce_sha256>`
    (0600) next to `session.json`; it is burned after the hash and expiry checks and by `apply abort` and by a new
    `start`. A second `submit` → `nonce_used`.
  - **Tab identity.** `session.json` stores the reviewed tab's CDP `targetId` (`tab_id`) and
    `page_key` (SHA-256 of `dedup_store.normalize_url(url)` without the fragment); the raw query is
    never stored (`apply_url` / `page_url` without query). `submit` acts only on that tab:
    `page_not_found` (tab closed) / `page_changed` (another URL, including another query) → exit 5,
    nothing clicked. `start` reuses the reviewed tab on the same host, else a tab with the same
    `page_key`, else opens a new one; `--reload` reloads that tab. `page_key(url)`,
    `display_url(url)` (query values masked) are public.
  - **Submit click.** A trial click (`locator.click(trial=True)`) runs before
    `guard.begin_submit()`; if it fails the guard is unchanged (`submit_blocked`). An exception
    during the real click raises `form_filler.SubmitOutcomeUnknownError` (`ExternalServiceError`)
    and the session is recorded as `SUBMITTED_UNCONFIRMED` (`after_submit.png` + timeline entry),
    never as aborted. The `SUBMITTING → ABORTED` edge is gone; `apply abort` refuses a
    `SUBMITTING` or `SUBMITTED_UNCONFIRMED` session (round 2: only `apply resolve` clears it).
    Preflight treats a stuck `SUBMITTING` like an unconfirmed submit.
  - **Confirmation** needs a confirmation phrase on a page that changed, or new confirmation
    words in the URL path / fragment (`_CONFIRM_URL_WORDS`); a query string alone never confirms.
  - **Fields.** `match_key` returns `None` for prose questions, "How did you hear about us?" /
    referral-source questions (unless a `screening` answer matches) and long textarea labels, and
    marks negated or foreign-country yes/no questions as ambiguous (left to the human, OPEN_QUESTION).
    A bare `State` / `Province` matches only the anchored label form. Pre-selected radios / selects
    and human ticks are kept. Only the primary form is filled (résumé input +3, matched fields
    +1); re-checks and the submit button search are limited to the forms we marked
    (`data-landed-filled` / `data-landed-resume`). Refs are per-frame random prefixes; lookups
    search every frame. The résumé input is a labelled one, or the only non-cover, non-photo file
    input that accepts PDF (`accepts_pdf`); a non-PDF `accept` → issue `file_type`.
    `UPLOAD_FAILED` only when the page has a résumé input (`FillReport.resume_input`). Masking:
    `mask_value(key, value, *, input_type)` masks e-mail / tel by input type and runs `redact()`.
  - **Guard layers.** The JS flag only protects against our own automation clicking a submit by
    accident; it is not a defence against the page. `install_submit_guard` also calls
    `Network.enable` + `Network.setBypassServiceWorker` on every driven page (existing and new
    tabs), collects each form's `action` and blocks GET navigations to it (except the page's own
    URL); blocked navigations are fulfilled with HTTP 204 so the form stays on screen.
  - **Chrome / CDP.** `probe_cdp` ignores proxy env vars (`trust_env=False`); `cdp_connector`
    connects to the probed `webSocketDebuggerUrl` only after `check_loopback` and a same-port check.
    Ownership is checked by process (Stage 9 below; the `DevToolsActivePort` check is gone):
    `ChromeStatus.ours` (`True` = confirmed, the only value ever used / `False` = impostor /
    `None` = cannot be confirmed; both refused by preflight, by `chrome launch` when reusing an
    endpoint and by `apply submit`) and `problem`. Everyday-profile paths are compared with
    `realpath` + case-folding (also in `scripts/launch_chrome.sh`).
  - **Files.** `vault/.landed/apply/` and `<job_id>/` are 0700; packet, session, screenshots,
    evidence and `receipt.png` / `receipt.txt` are 0600 (atomic write + directory fsync).
    Screenshots mask e-mail / tel / password inputs. `_write_bytes` stays private until it moves
    to `vault_io`.
  - **Drafts.** Every LLM draft is checked with the deterministic `fact_audit` rules against its
    cited facts (`audit_draft(text, fact_ids, bank) -> list[str]`); any violation → the verbatim
    Master Résumé template. LLM drafts are fact-checked rewrites, not quotes.
  - **Packet** adds `page_hint`, `open_answers` (`OpenAnswer(key, label, text, source)` — the full
    redacted text that will be submitted), `resume_input`, `profile_example`; `FillReport.ambiguous`.
  - **Headless.** `apply start / submit / preflight` and `chrome launch` refuse `LANDED_HEADLESS`
    (exit 5); `apply abort` (only stops) and `chrome status` (read-only) work headless.
  - **CLI.** A non-TTY human run prints the review and 「这个窗口不能交互确认…」 (exit 5).
    In a terminal: Ctrl+C → `apply abort` + 「已取消，没有做任何修改」 (exit 130; `typer.prompt`
    raises `typer.Abort`, typer vendors its own click); a refused submit or a page that needs
    more goes back to the page re-check. Paths are OSC 8 `file://` links when the file exists.
    `.claude/commands/apply.md` pre-approves only `apply preflight / start / abort`,
    `chrome status` and `vault show` (all with `--json`); `apply submit`, `apply resolve` and
    `chrome launch` always reach the permission prompt. `vault set-status` is pre-approved by the
    project's `vault:*` group rule, so `/apply` must never use it to record an application.
- **Review round 2 (2026-12-19) changes.** Supersedes the matching points above.
  - **Auto mode never submits unreviewed answers.** `packet.auto_submit_ready` is False whenever
    `--answer` / `--use-drafts` typed anything (`open_answers` with `source` `answer` / `draft`);
    such runs end at `apply submit`, with a packet warning. `submit_application(decided_by="auto")`
    also re-reads `packet.json` and refuses with `auto_not_ready` unless the saved packet says
    `auto_submit_ready`.
  - **Interrupts after the click.** `click_submit(…, on_armed=callback)` calls the callback right
    after `guard.begin_submit()` and before the real click; `submit_application` uses it to write
    `SUBMITTING` to `session.json` atomically (a failing write → `require_review` +
    `SubmitBlockedError`, nothing clicked). While a submit runs, SIGTERM / SIGHUP raise
    `SystemExit(128 + signum)` (main thread; ignored signals stay ignored; old handlers restored),
    so `finally` blocks run. Any `BaseException` after the click (Ctrl+C, SIGTERM, cancellation)
    → `SUBMITTED_UNCONFIRMED` + timeline line (or Applied if the confirmation page was already
    seen), then the interrupt is re-raised. The CLI never turns it into 「已取消」: it prints the
    unconfirmed message (exit 5), using `pending_unconfirmed(settings, ref) -> ApplyResult | None`.
  - **`apply resolve <ref> --submitted|--not-submitted`** (`resolve_application(settings, ref, *,
    submitted, now=None, store=None) -> ResolveResult(job_id, resolved, submitted, state, status,
    note, archived, applied_date, excel_updated, warnings)`): the user's answer after checking
    the site. `--submitted` → `set_status(Applied, source="apply")` (from Tailored), dedup store,
    Excel; `--not-submitted` → timeline line. Both archive the session as
    `session.unconfirmed.<UTC stamp>.json` (with `resolved` / `resolved_at`) and burn the nonce;
    nothing pending → `resolved: false`, no change. Refused headless. Neither flag → usage error
    (exit 2). Not pre-approved (it does not match `apply abort:*`). `abort_application` raises
    `ConfirmationRequired(code="submit_unconfirmed", exit 5)` for SUBMITTING /
    SUBMITTED_UNCONFIRMED; preflight's `unconfirmed` fix and `_unconfirmed_error` name
    `resolve_fix(job_id)`. `unconfirmed_error(job_id)` is public.
  - **Example profile** blocks every submit (human too): `example_profile_error()` →
    `SubmitBlockedError(code="profile_example", exit 5)` before the nonce is touched; `start`
    still runs. The review shows 「1 提交（暂不可用：申请资料还是示例）」 and the fix; the JSON
    packet error has no 提交 branch. Preflight's check is labelled 资料内容 (投递资料 is the
    profile row) and its warning carries the fix; every plan warning is `"<detail>。<fix>"`.
  - **Field matching.** `match_key` → ambiguous (`(None, True)`) for citizenship, nationality,
    birth (country / city / date), passport, emergency contact / next of kin, previous / former /
    prior employer / company / title, references, spouse / parent / guardian, "the country where
    this job is located", and negations (`unwilling`, `unable`, `not willing`, `do not`,
    `refuse`, `decline`, …). A single checkbox takes only a yes/no key; a yes/no radio / select
    question never takes a text key (`(None, False)`). `State of residence` → `state`.
  - **Untrusted text.** `form_filler.clean_text(text, *, keep_newlines=False)` removes terminal
    escapes (CSI, OSC incl. OSC 8, DCS/SOS/PM/APC, 8-bit C1 forms) and every other C0 / C1
    control character; `_build_controls` cleans every page string (label, near, name, id,
    placeholder, autocomplete, accept, file name, value, options), and so do
    `find_submit_button` and `page_text`; LLM draft text is cleaned too. The CLI scrubs every
    packet / result string again before rendering.
  - **Page limits.** `fit_text(text, limit, ok) -> str` cuts at a line or sentence end only
    (never inside a word or number) and keeps the longest cut that `ok` accepts: LLM drafts are
    re-checked with the full fact check, template drafts may not gain a number; nothing whole
    fits → empty text and a note (an LLM draft then falls back to the template).
  - **Tab reuse.** `_tab_fit(tab_url, apply_url, known)`: the previous tab is reused only when it
    shows the apply URL, the last reviewed page or a page below the apply URL's path (`same`), or
    the same host and first path segment (`nearby`, reused with a packet warning naming the
    page); another company on a shared host (Greenhouse, Lever) or the same path with another
    query → a tab with exactly the apply URL, or a new tab (the human's tab is left alone).
  - **Screenshots** also mask password inputs and any text input / textarea whose value looks
    like an e-mail address or a phone number (7+ digits), via a temporary `data-landed-pii`
    attribute removed after the shot.
  - **Errors.** `preflight_error(plan) -> LandedError` is shared by `apply preflight` and
    `apply start`: headless → `headless_not_allowed`; an engine other than playwright (any
    spelling: `Browser_Use`, ` browser-use `) → `config_error` with `details.engine`
    (`engine_disabled_error()` / `unknown_engine_error(engine)`); otherwise `preflight_failed`
    with every check in `details.checks` (and the plan in `details.plan`). Known gap:
    `APPLY_ENGINE=browser_use` (underscore) is rejected earlier by `config.Settings` validation
    (generic `config_error` without `details.engine`). `launch_chrome` headless names
    `landed chrome launch` (`headless_error(job_id, *, command=None)`). The engine branch in
    `start_application` is kept for a `FormEngine` object passed from Python (tests, a later
    engine); no CLI or config path reaches it.
  - **Review screen.** Approved drafts are labelled 「草稿（摘录母版简历原句，你已同意填入）」 /
    「草稿（LLM 根据母版简历改写，你已同意填入）」 (`OpenAnswer.ref` / `method`; `FieldSource` adds
    `draft`); page values are 「浏览器里的现有值」. A typed answer longer than 40 cells shows
    「全文见下方「将提交的回答」」 in the fields table. Every packet warning is a numbered line of the
    panel's 注意 row. Panel labels never shrink (`min_width`); values wider than the column are
    folded inside the border; `LANDED_ASCII=1` → `box.ASCII`, `->`, `...`. Headings 待你回答 /
    将提交的回答 are indented like the tables. Without a TTY: no 「选 2 / 选 3」; the panel says
    「没有提交。放弃：`uv run landed apply abort <id>`」 and the command is printed whole below. With
    hard blockers the JSON `what` starts with 「需要你先在 Chrome 里处理：」 and the fix has no 提交
    branch. Preflight 修复 lines wrap under their text.
  - **Trust model (residual risk).** The guard hook reads only the Bash command line. Code the
    agent writes to a file and then runs (a script, a test, `python -c`) could import the
    submitter or drive the Chrome debugging port without any prompt. Mitigations are policy, not
    enforcement: CLAUDE.md §6.7 and `.claude/commands/apply.md` forbid writing, editing or running
    such code, `/apply`'s allowed tools are only the five read/stop commands, and
    `bash scripts/launch_chrome.sh` / `chrome launch` need the user's approval.
- **Review round 3 (2026-12-19) changes.** Supersedes the matching points above.
  - **Auto mode and open questions.** `auto_submit_ready` is False whenever the page has any open
    question (`report.open_questions` not empty), however it was answered (`--answer`,
    `--use-drafts`, or text an earlier run typed that reads back from the page);
    `submit_application(decided_by="auto")` also refuses (`auto_not_ready`) a saved packet with
    `open_questions`. A box whose value still matches our fill marker (`filled_marker ==
    _marker(value)`) is reported with source `answer`, never `page`.
  - **Progress.** `apply start` / `apply submit` (and the terminal review's 提交 / re-check, and
    an auto submit) show a transient `ui.get_console(stderr=True).status(...)` spinner:
    「正在打开申请页面并填写…」 / 「正在提交，等待招聘网站的确认页面（最多 20 秒）…请不要按 Ctrl+C 或关闭
    窗口」. None with `--json`; Rich draws nothing when stderr is not a terminal; `LANDED_ASCII=1`
    → the `line` spinner and `...`. `CONFIRM_TIMEOUT_S` is public.
  - **Recording is held against signals.** `_signals_blocked()` covers saving the outcome and
    the whole `_record_submitted` / `_record_not_confirmed` (and `_record_interrupted`, and
    resolve's vault writes): main thread only, `signal.pthread_sigmask(SIG_BLOCK, {SIGTERM,
    SIGHUP, SIGINT})` plus a handler that remembers a signal another thread took; afterwards the
    mask and handlers are restored and each remembered signal is raised again once. kill -9
    cannot be held: the session is then SUBMITTED with the job still Tailored.
  - **`apply resolve --submitted` finishes a cut-off confirmed submit.** A SUBMITTED session
    whose job is Tailored → the saved receipt (`99_Attachments/Receipts/<id>/receipt.png`, if
    any) is linked, `set_status(Applied, source="apply")` with its timeline line, dedup store,
    Excel; the session stays (it still blocks a re-apply). Idempotent: not Tailored any more →
    `resolved: false`, nothing changes. `--not-submitted` on a SUBMITTED session →
    `already_submitted` (exit 5). `ResolveResult` adds `receipt_png` and `evidence_png`
    (`after_submit.png` for an unconfirmed submit; `null` when none was taken). Notes say the
    status once: 「已记为 Applied（你确认已经投递）」 / 「已记为 Applied（补全了投递记录：…）」.
    `--submitted` and `--not-submitted` are two separate flags: both or neither → exit 2.
  - **`already_submitted_error(job_id, status, *, verb)`** (public, exit 5) is raised by `abort`,
    `submit` and `resolve --not-submitted` on a SUBMITTED session; when the job is still
    Tailored its fix is `landed apply resolve <id> --submitted`. `submit_application` now checks
    the session state before the nonce: SUBMITTING / SUBMITTED_UNCONFIRMED →
    `submit_unconfirmed`, SUBMITTED → `already_submitted`. `submitted_result(settings, ref) ->
    ApplyResult | None` reads a SUBMITTED session back (the CLI shows it after a Ctrl+C that came
    once the confirmation page was seen). No fix text suggests `vault set-status` any more:
    resolve for a session, `/sync-gmail` after a manual submit (`no_submit_button`).
  - **Interrupted before the click.** `_record_interrupted` stores `interrupted` and
    `clicked_button` in the session; `ApplyResult.interrupted` is new. An interrupt before
    `click_submit` returned (e.g. between `begin_submit()` and the end of `on_armed`) stays
    SUBMITTED_UNCONFIRMED (safe side) but the timeline says 「/apply 提交时被中断，不确定有没有点下
    提交按钮（可能已经送出）」, never 「已在 /apply 点击提交」 (after the click returned: 「…但没有看到确认
    页面（等待时被中断）」). A new submit first deletes an old
    `after_submit.png`, so a resolved attempt's screenshot never passes as this one's.
  - **Field matching.** `country` is anchored like `state` (`Country`, `Country of residence`,
    `Country / Region`, `Location (Country)`, `国家/地区`; a `name` / `id` that is exactly a
    country field). Ambiguous: origin, home country, the country / location / office of the job
    or role, another person's or a second phone / e-mail / name (supervisor, manager, recruiter,
    hiring, referrer, alternate, secondary, …), last employer / company / title, a
    work-authorisation question about "your country of residence" or "the location of this
    role", and the yes/no words `against`, `out of the question`, `other than`, `except`,
    `excluding`, `besides`, `apart from`.
  - **`clean_text`** also drops every Unicode format character (category `Cf`: bidi overrides /
    isolates, zero-width characters, BOM); U+2028 / U+2029 become a newline with
    `keep_newlines`, a space otherwise.
  - **Tab reuse.** `_tab_fit` returns only `same` / `other`: a sibling path (another LinkedIn
    posting, another Workday tenant, `/jobs/222` vs `/jobs/111`) is someone else's tab. The old
    tab is reused only for the exact apply URL, the last reviewed page or a page below the apply
    path; otherwise a tab with exactly the apply URL or a new tab is used, the old tab is left
    alone, and the packet warns which page it shows.
  - **Human output.** An unconfirmed submit (the screen, preflight, a refused `start` / `abort`)
    prints 「只有你能判断结果：确认后运行对应的一条命令」 and two rows, 已投递 / 没有投递, one whole
    `landed apply resolve …` command each, once (no 「然后」 row); the preflight row has no 修复
    line then, and `preflight_error` names the unconfirmed check first. JSON keeps
    `resolve_fix(job_id)`, which now ends 「只在用户说出结果后运行（会弹出权限确认）」. Under
    `LANDED_ASCII=1` every apply error's title / what / why / fix is passed through the ASCII
    fallback (`→` → `->`, `…` → `...`). After Ctrl+C during a submit: 「Ctrl+C 不能撤回已经点下的
    提交；不要再提交一次，以免重复投递」 and a 截图 row (or 「没有截图（提交被中断）」); before any click:
    「已停止，没有点击提交…」 (exit 130). Preflight with the example profile: 「! 可以试填，但还不能
    提交：申请资料还是示例」, a vault-relative path and `landed apply start <job_id>`. The review's
    注意 drops the example-profile warning (「你现在要做」 has it), the 来源 cell says
    「草稿（已同意）」, a disabled 「1 提交」 always names why, the no-TTY panel says 「见下方命令」
    and the commands below use `landed …`; the example profile's path is printed whole below the
    panel (申请资料 row), the panel says 「路径见下方」. Error rows are aligned with 下一步. Resolve output has no 旧记录 line.
  - **Guard.** File tools cannot write under `vault/.landed/apply/` (coordinator's `guard.py`);
    `bash scripts/launch_chrome.sh` is no longer pre-approved. `/apply` says both.
- **Review round 4 (2026-12-19) changes.** Supersedes the matching points above.
  - **No `--out` into workflow state.** `cli_resume._check_output` (`resume facts`, `preview`,
    `build`) refuses an `--out` that resolves (symlinks followed; case, Unicode normalisation and
    the same directory reached another way count too) into `vault/.landed/apply/` or
    `vault/.landed/intel/`: exit 2, `code == "path_not_allowed"` (`OutputPathError`), nothing
    written. `facts --out` still works only as `vault/.landed/facts*.json` (e.g.
    `vault/.landed/facts.json`) or under `vault/.landed/resume/`; `build` / `preview --out` only
    under `vault/99_Attachments/Resumes/` or `vault/.landed/` (review round s9, see `landed resume`
    As built).
  - **A damaged session fails closed.** `_load_session` raises `ApplyStateCorruptError` (exit 1,
    `code == "apply_state_corrupt"`, `details.{job_id, reason, path}`; `reason` ∈ `unreadable`,
    `not_json`, `not_a_session`, `wrong_job`, `no_state`, `unknown_state`, `bad_guard`) for
    anything that isn't a session /apply wrote for this job, instead of reading it as "no
    session". Preflight shows it as the blocking check `session_corrupt` (listed first, like
    `unconfirmed`; `RESOLVE_CHECKS = {"unconfirmed", "session_corrupt"}`); `start` refuses
    (`preflight_failed`), `abort` and `submit` raise it. Its fix is `resolve_fix`: the user
    checks the site / mailbox, then `apply resolve`. `resolve` treats it as an unconfirmed
    submit (state `null`): `--submitted` → Applied, dedup, Excel; `--not-submitted` → timeline
    line, a new start is possible. The damaged file is kept as `session.corrupt.<stamp>.json`
    (named in the archive's `corrupt_session` and in a warning).
  - **`resolve_fix`** names the agent's form, like `review_required`: `uv run landed --json apply
    resolve <id> --submitted` / `--not-submitted` (the terminal still shows `landed …` rows).
  - **`ResolveResult`** adds `company` and `role`. `--not-submitted`'s note is
    「已记下这次没有投递」 (下一步 names `landed apply start <id>`).
  - **`_signals_blocked`** restores each handler in its own `try`, then lifts the mask (always,
    in a `finally`), then raises the remembered signals. An exception from the body that a
    waiting signal is about to replace is logged first (`ERROR`, exception type and signal
    names only).
  - **Field matching.** Ambiguous as well: a spouse's / parent's employer, another person's
    work (`manager`, `supervisor`, … with `current_company` / `current_title`; an example after
    「e.g.」 doesn't count), where the applicant would like to work (`City you would like to work
    in`, `Preferred city`, `Desired location`, for city / state / country / location / postal
    code). `Phone country code`, `Phone extension`, `Area code` get no key (not the phone
    number; `Phone number (with country code)` still is). A trailing `(required)` / `(optional)`
    is ignored by the anchored labels (`Country (required)` → `country`).
  - **CLI.** The terminal review's re-check spinner says 「正在重新检查表单…」; no space after
    「（路径见下方）」.
- **Review round 5 (2026-12-19) changes.** Supersedes the matching points above.
  - **`landed_agent.protected_paths`** (new) holds the `--out` rule: `PROTECTED_STATE = ("apply",
    "intel")`, `OutputPathError` (exit 2, `path_not_allowed`), `resolve_out(path)` (a symlink
    loop → `OutputPathError`, never a traceback), `is_inside(path, folder)` and
    `check_not_protected(path, vault, *, fix=None)` (`fix`: the caller's own fix; `resume` names
    its allowed folders, see review round s9). Used by `cli_resume._check_output` (`resume facts` /
    `preview` / `build`) and `scout._check_out` (`scout score --out`, and its sibling scores
    file).
  - **`_load_session`** also fails closed on a `session.json` that is not a regular file
    (`unreadable`), JSON Python refuses (a 5,000-digit number, 200,000 nested brackets →
    `not_json`), a non-string `guard.state` (`unknown_state`) and any known field of the wrong
    type (`bad_field`: e.g. `nonce_used` not a bool, `nonce_sha256` not 64 hex digits, reasons not
    a list of strings, history entries not objects). Unknown extra fields are ignored.
  - **Proof of a submit wins over a damaged session.** On a damaged session `apply resolve`
    first looks for proof: `99_Attachments/Receipts/<id>/receipt.png`, a status past Tailored,
    or the dedup store. With proof, `--not-submitted` → `already_submitted` (exit 5) and nothing
    is cleared; `--submitted` → `_finish_submitted` (Applied, receipt link, dedup, Excel; a no-op
    with `resolved: false` when already past Tailored) and the damaged file is moved to
    `session.corrupt.<stamp>.json` (`archived`). Without proof the round-4 behaviour holds.
    Moving the damaged file aside happens after the answer is recorded; if it fails →
    `VaultError` `apply_state_not_cleared` (「结果已经记下…」), and re-running the same resolve is
    safe.
  - **JSON fixes use `AGENT_CLI = "uv run landed --json"`** for every `apply resolve` hint
    (`resolve_fix`, the preflight `submitted` check, `already_submitted`, the vault-failure
    warning); the terminal (`cli_apply._asc`) shows them as `landed apply …`. Paths in
    `apply_state_corrupt` (`details.path`, `why`) and the 另存为 warning are shown as written
    inside the vault (a symlink is not followed).
  - **Field matching.** A trailing `(required)` / `(optional)` / 必填 / 选填 is stripped once in
    `match_key`, before both the key match and the refusals (`Phone country code (required)`,
    `Phone Extension (optional)` get no key). The example clause (「e.g. …」) is ignored only for
    `current_company` / `current_title`; contact fields keep their whole text (`Phone number,
    e.g. your supervisor's direct line` → ambiguous).
- **Review round 6 (2026-12-19) changes.** Supersedes the matching points above.
  - **The receipts folder is protected too.** `protected_folders(vault)` lists
    `.landed/apply/`, `.landed/intel/` and `VaultPaths.receipts` (`99_Attachments/Receipts/`);
    `check_not_protected` refuses `--out` into any of them (exit 2, `path_not_allowed`; for
    receipts 「不能把生成的文件写进 vault/99_Attachments/Receipts/」, why: written only by
    `/apply`). Applies to `resume facts` / `preview` / `build` and `scout score`. File tools are
    denied writes there by the guard hook.
  - **Only a receipt `/apply` wrote counts** (`auto_applier._verified_receipt`): `receipt.png`
    and `receipt.txt` must both be regular files (`lstat`, no symlink) in a real folder, and the
    first 4 KiB of the text must hold the line `job_id: <id>` that `_record_submitted` writes.
    Anything else is ignored — never proof of a submit, never linked to the note, never
    returned as `receipt_png` / `receipt_txt` — and a warning names its vault path
    (「`vault/99_Attachments/Receipts/<id>/receipt.png` 不是 /apply 存档的回执…」). Used by the
    damaged-session proof, `_finish_submitted` and `submitted_result`.
  - **Status proof** is `Applied`, `OA`, `Screen`, `Onsite` or `Offer` only. A damaged session
    on a Discovered / Rejected / Ghosted job (no receipt, no dedup record) takes the normal
    path: `--not-submitted` writes the timeline line and moves the damaged file aside.
  - **The proof is named.** `_submit_proof` returns what proves the submit (存档的投递回执 /
    岗位状态 X / 本地数据库里的投递记录); `already_submitted.why` and the Applied timeline note name it
    instead of claiming a confirmation page (`already_submitted_error(..., why=)`,
    `_finish_submitted(..., reason=)`).
  - **A damaged session on a job already recorded** → `resolved: false`, `state: null`,
    `archived` set, and `note` 「这份申请已经记为 <status>，投递记录没有改：只把损坏的投递进度
    另存为 `<path>`」 (the 另存为 warning is not repeated). The terminal prints that
    note and every warning for `resolved: false` too.
- **Stage 9 fix (2026-12-19): the job-search Chrome is confirmed by its process.** Chrome writes
  `<user-data-dir>/DevToolsActivePort` only for `--remote-debugging-port=0`
  (docs/research/LIBRARY_APIS.md §19), so on the fixed `CHROME_CDP_PORT` the old check always
  gave `ours: null`, and `ours: false` never fired. The fixed port stays: port 0 would also
  turn on Chrome's automation flag (`navigator.webdriver === true` on every job site).
  - **`listening_commands(port, *, run=subprocess.run, proc=Path("/proc")) -> list[str] | None`**
    (read-only, no shell, the port as an int, 5 s timeout per call):
    - `lsof -nP -iTCP:<port> -sTCP:LISTEN -Fpn` gives the PIDs listening on `127.0.0.1` or `*`
      (`[::1]` is ignored).
    - Each command line comes from `/proc/<pid>/cmdline` when it has one (Linux: exact argv,
      NULs → spaces). Otherwise it comes from `ps -ww -o command= -p <pid>`, run with
      `LC_ALL=en_US.UTF-8` (macOS) / `C.UTF-8`, because under the C locale macOS `ps`
      vis-escapes non-ASCII (`求职` → `M-fM-1…`).
    - The tools are looked up at their system paths first (`/usr/sbin/lsof`, `/usr/bin/lsof`,
      …, `/bin/ps`, `/usr/bin/ps`), then on `PATH`. `uv run` puts `.venv/bin` first.
    - `None` (cannot tell) when a tool is missing, fails or times out, or when there is no
      listener lsof can see (another user's or root's process).
  - **`verify_profile(profile_dir, port, commands) -> bool | None`** (was `(profile_dir, info,
    port)`):
    - Every listener must carry `--remote-debugging-port=<port>` and an absolute
      `--user-data-dir` that `samefile`s `profile_dir`.
    - The command line is read the way Chrome reads its switches: `--` or `-` prefix, the last
      value wins, nothing after ` -- `.
    - A path with spaces is the longest space-cut prefix that is an existing folder
      (≤ 4096 characters).
    - Results: any listener not ours → `False`. A relative `--user-data-dir` → `False` (we
      always launch with an absolute one). Only "no commands" → `None`.
  - **Fail closed: only `ours: true` is used.**
    - `ours: null` makes the preflight check `chrome_profile` an error, so `plan.ok` is false
      and `apply start` fills nothing. Its detail is 「占用端口 N 的程序无法确认是求职 Chrome」
      and its fix is 「关闭它（`lsof -nP -iTCP:N` 查看；看不到时可能是别的用户的程序）或在
      `.env` 换 CHROME_CDP_PORT；Linux 上先安装 lsof。」. The texts come from
      `unconfirmed_chrome_hint(port)`, and `ChromeStatus.problem` carries the same what.
    - `chrome launch` (`_refuse_unconfirmed`) reuses a running endpoint only when `ours` is
      true; false and null are a `ConfigError` titled 拒绝使用这个浏览器.
    - After starting Chrome itself, `chrome launch` refuses `ours: false`. A started Chrome
      whose process cannot be seen is returned with `ours: null`: the terminal shows 已启动 plus
      the warning, and preflight blocks it.
    - `chrome status` stays read-only (exit 0). For `ours: null` the terminal shows the
      warning, never 正在运行.
  - **`submit_application(..., probe=None)` re-checks before connecting.** After the nonce is
    consumed and the state checked (unchanged), `chrome_status(...).ours is not True` →
    `SubmitBlockedError` `chrome_not_confirmed` with `details` `{port, running, ours}`.
    Nothing is connected or submitted, and the nonce stays used, as for every refusal after it.
    The fix fits the case: nothing answers (Chrome closed) → only `landed chrome launch`, then
    `apply start` again; `ours: false` → close that browser or program (or another
    `CHROME_CDP_PORT`); `ours: null` → the `unconfirmed_chrome_hint` fix. Each ends with
    re-running `apply start` (the nonce is used).
  - **`chrome_status(settings, *, probe=None, owners=None)` and `launch_chrome(...,
    owners=None)`.** `owners` defaults to `listening_commands`. It is not called when nothing
    answers or when `_ws_problem` already refuses the endpoint.
  - **`scripts/launch_chrome.sh`** implements the same rules (`lsof_tool` / `ps_tool` /
    `command_line` / `launched_as_ours` / `ours`, `[[ -ef ]]`):
    - A running endpoint is reused only when `ours` is `yes`: `no` and `unknown` are refused in
      both `--status` and launch (exit 1, the same advice in English).
    - After the script starts Chrome itself, `no` is refused (exit 1). `unknown` (e.g. Linux
      without lsof) prints a warning that /apply will refuse this Chrome until its process can
      be seen, and exits 0, like the CLI's 已启动 plus warning.
    - "Port in use" means lsof sees a listener or a `/dev/tcp` connect succeeds.
    - Chrome gets an absolute `--user-data-dir`.
    - The main body runs only when the script is executed (`[[ "${BASH_SOURCE[0]:-$0}" ==
      "$0" ]]`, so `bash -s < launch_chrome.sh` also works under `set -u`), so tests `source`
      it to replace `version_json`, `lsof_tool`, `ps_tool` and `PROC_DIR`.
  - **Tests:**
    - `tests/apply_support.no_process_inspection` (autouse in the Stage 7 test modules) replaces
      `listening_commands` with "the job-search Chrome of the current settings".
      `make_apply_vault` creates `CHROME_PROFILE_DIR`.
    - `OWNER_CASES` run against both `verify_profile` and the sourced script.
    - Two tests use real `lsof` / `ps` (they skip without them):
      - `test_a_non_ascii_profile_is_ours_without_a_utf8_locale`: a dummy Python listener on a
        free port, with no `LANG`;
      - `test_preflight_confirms_the_job_search_chrome_by_its_process`: the test Chromium, via
        the CLI. It replaces the e2e strict xfail.
- **Fix round (2026-12-19).**
  - **One apply command per job.** `job_lock(vault, job_id)` (context manager) holds an exclusive,
    non-blocking `fcntl.flock` on `vault/.landed/apply/<job_id>/.lock` (`LOCK_FILE`), opened with
    `O_NOFOLLOW | O_CLOEXEC`, mode 0600, regular files only. `O_NOFOLLOW` covers only the last
    part, so `_private_dir` also checks `.landed`, `.landed/apply` and `apply/<job_id>` with
    `lstat` (before and after creating them, before the `chmod 0700`): a symlink or a non-folder
    → `VaultError` `apply_dir_unsafe` (`details.path`), nothing created or changed there.
    `start_application`, `submit_application`, `abort_application` and `resolve_application` run
    inside the lock (start and submit refuse a headless run first, before any file is created;
    abort and resolve on a job without an `apply/<job_id>/` folder run without the lock and create
    nothing). A second command for the same job fails at once with `ApplyBusyError` (`LandedError`,
    code `apply_busy`, exit 1, title 「这个岗位正在处理」, `details.job_id`; fix: wait, then
    `apply preflight <job_id>`); nothing is changed. A lock file that cannot be opened (a symlink,
    not a regular file) → `VaultError` `apply_lock_failed`. The lock goes away with the process
    (the empty `.lock` file stays).
  - **Never downgrade a sent submit.** `_save_session` re-reads `session.json` before writing: on
    disk `SUBMITTED` may only stay `SUBMITTED`, `SUBMITTED_UNCONFIRMED` only become `SUBMITTED`;
    otherwise `ConfirmationRequired` (`already_submitted` / `submit_unconfirmed`, exit 5) and the
    file is left as it is. `start_application` also re-reads the state after filling and before
    it writes the screenshot, packet or session.
  - **CAPTCHA after the click.** Only while the form's submit button is still on the page does a
    CAPTCHA (or an empty required field) after the click mean "not submitted"
    (`REVIEW_REQUIRED`). A CAPTCHA page without the form is like any page without a confirmation:
    `SUBMITTED_UNCONFIRMED` (`apply resolve` decides).

## 9. Stage 8 — experience layer

- `notifier.py`: `Notification(title, lines, url, level)`; channels `macos` (osascript), `slack`, `feishu`,
  `discord`, `telegram`; `send(notification, *, settings, channels=None, http=None) -> list[ChannelResult]`
  (never raises; failures are logged and returned).
- `board.py`: `render_board(vault) -> Path` regenerates `00_Dashboard/📋 投递进度看板.md` from frontmatter
  (derived view; lanes = statuses).
- `briefing.py`: `build_briefing(settings, *, today, sync=None, scout=None, prep_paths=()) -> Briefing(markdown,
  summary_lines, path)`; preserves the `## 待人工确认` section; `run_morning_brief(settings, *, steps, notify)`.
- `scheduler.py`: `install/uninstall/status` of `~/Library/LaunchAgents/com.landedagent.daily.plist`.
- `doctor.py`: `run_checks(settings) -> list[Check(name, ok, level, detail, fix)]`.
- CLI: `landed notify test [--channel]` · `landed vault board` · `landed brief run [--skip-gmail --skip-scout --notify]`
  · `landed schedule install|uninstall|status [--time 08:00]` · `landed doctor`.

### Stage 8 part A — notifier, scheduler, doctor: as built (deviations from the contract above)

- **`notifier.py`.** `Notification(title, lines=[], url=None, level="info", link_text="打开详情")`
  (extra `link_text`, DESIGN_SYSTEM §8.5): text is collapsed to one line and clipped (title ≤ 40,
  ≤ 5 lines of ≤ 60); `url` must be `http(s)://` or `obsidian://`. `ChannelResult(channel, ok,
  status: sent|failed|not_configured|unsupported, detail, fix, attempts)` — `detail` never holds a
  URL, token or message text. `send(notification, *, settings, channels=None, http=None,
  runner=None, sleep=time.sleep)` (extra `runner` = osascript runner, `sleep` = retry wait; both for
  tests). Pure payload builders `slack_payload` / `feishu_payload` / `discord_payload` /
  `telegram_payload(n, chat_id)` / `macos_command(n)`, plus `obsidian_url(paths, file)`,
  `normalize_channels`, `discord_color(level)` (= the level token's light fg, no new color values).
  Untrusted text: Slack header + bullets are `plain_text` (link line is our own mrkdwn), fallback
  `text` escapes `& < >`; Feishu `post` text nodes with `<at` broken; Discord `allowed_mentions:
  {"parse": []}` + backslash-escaped markdown; Telegram `parse_mode=HTML` with `& < >` escaped;
  macOS text only as `osascript … -- <body> <subtitle>` argv. `obsidian://` links are clickable
  only on Slack; Feishu / Discord / Telegram show `打开…：<vault path>（在 Obsidian 中打开）`.
  Retries: 3 attempts for transport errors, 429, 5xx and Feishu code 11232; 10 s timeout.
- **`scheduler.py`.** `install(*, at="08:00", repo=None, agents_dir=None, runner=None, uid=None,
  sleep=…) -> ScheduleChange(action, status)`, `uninstall(...) -> ScheduleChange`, `status(...) ->
  ScheduleStatus(plist_path, supported, installed, loaded, time, repo, expected_repo, repo_matches,
  log_dir, last_log, last_run_at, last_exit_code, next_run_at, problem)`; `render_plist(*, repo,
  hour, minute, template=None) -> bytes` (plistlib; refuses a template whose `ProgramArguments` are
  not `/bin/bash <repo>/scripts/run_daily.sh`; forces `EnvironmentVariables.LANDED_HEADLESS=1`);
  `parse_time("HH:MM")`. launchctl: `print` (exit status only), `bootout gui/<uid>/<label>`,
  `enable`, `bootstrap gui/<uid> <plist>` (one retry). Patch points for tests:
  `scheduler.run_launchctl`, `scheduler.default_agents_dir`, `scheduler.launchd_available`.
- **`doctor.py`.** `Check(key, group, name, ok, level, detail, fix)` (extra `key`, `group` ∈ Core /
  Data / Credentials / Browser / Automation; `level` ∈ success / info / warning / error; `ok` is
  True for success and info; every non-success check has a `fix`). `run_checks(settings, *,
  probes=None, today=None, root=None)`; `Probes` (which, has_module, cdp_listening, renderers,
  schedule, python_version, platform_name) is the injection point; `summarize(checks)`.
- **CLI (`cli_ops.py`).** `notify test` exits 1 (`notify_failed`, results in `error.details`) when
  any channel did not deliver; `schedule install|uninstall` exit 5 (`headless_not_allowed`) under
  `LANDED_HEADLESS=1`; `doctor` exits 1 when any check is an error and then prints
  `{"ok": false, "checks", "summary", "error"}` (checks stay top-level). Registration:
  `app.add_typer(cli_ops.notify_app, name="notify")`, `app.add_typer(cli_ops.schedule_app,
  name="schedule")`, `app.command("doctor", help=cli_ops.DOCTOR_HELP)(cli_ops.doctor_command)`.
- **`scripts/run_daily.sh`.** The `--allowedTools`-style allow-list is `permissions.allow` in
  `scripts/headless.settings.json` (with `--restricted`, `--tools Bash,Read,Write`, dontAsk and an
  explicit deny list for every apply / chrome / setup / schedule spelling); no `--allowedTools`
  flag. Extra arguments are limited to `--skip-gmail --skip-scout --no-notify`; `--timeout` must be
  a positive integer; exit 124 on timeout (TERM, then KILL after 15 s); lock: see round 2
  below; `LANDED_DAILY_LOG_DIR` / `LANDED_DAILY_LOCK_FILE` override the paths.
- **Review round 1 (2026-12-19) changes.** Supersedes the matching points above.
  - `notifier`: retries only what was not sent (`ConnectError` / `ConnectTimeout` / `PoolTimeout`)
    and HTTP 429 (and Feishu 11232), honouring `Retry-After` / Telegram `parameters.retry_after`
    up to `RETRY_AFTER_MAX_S` = 30 s; 5xx, read timeouts and protocol errors are not retried (no
    duplicate messages). A proxy setting httpx cannot use (`ALL_PROXY=socks5://` without
    `socksio`, unknown scheme) gives every webhook channel a failed `ChannelResult` (proxy URL
    never shown); macOS is still sent. Clipping shortens the longest ` · ` segment of a line; a
    title keeps its head and its end (the conclusion) — callers keep job titles out of the title.
    `obsidian://` links: Slack gets an mrkdwn link (clickability unverified), other channels the
    text 「…（在 Obsidian 中）」 (no vault path). New exports: `CHANNEL_LABELS` (macOS / 飞书 /
    Slack / Discord / Telegram), `WHERE_TO_GET`, `configuration_problem(settings, channel) ->
    ChannelResult | None` (offline check, used by doctor). Delivery failures log at INFO.
  - `config`: `NOTIFY_CHANNELS=` (empty), `none` or `off` mean `[]` (notifications off); a missing
    line keeps the default `["macos"]`.
  - `scheduler`: `InvalidTimeError` (`invalid_time`, exit 2) from `parse_time`; `expected_plist(repo,
    hour, minute) -> dict` is the only plist ever written — `render_plist` refuses a template with
    any other key, program, environment variable or value. `status().problem` is set when the
    installed plist differs from `expected_plist` at its own time. A hanging or failing launchctl
    becomes `ExternalServiceError` (`launchctl_failed`); see round 2 for what `install` restores.
    `next_run_at` is computed in the system zone (DST-safe):
    `config.detect_system_timezone(use_tz=False)` when exact (the `/etc/localtime` link, then
    `/etc/timezone`). The shell's `TZ` is always ignored, a valid one included (s10: `TZ=Asia/Tokyo`
    no longer moves the next run): launchd never sees it. Nothing exact → the C library's local
    rules. `DAILY_PATH` = `/usr/bin:/bin:/usr/sbin:
    /sbin` + the directories `run_daily.sh` appends; `HEADLESS_ENV = "LANDED_HEADLESS"`.
  - `doctor`: `Check(..., hint=None)`; `fix` is one copyable shell command run from the repository
    root (paths relative or `"$HOME"/…`, `shlex.quote`d), the explanation is `hint`. `Probes` gained
    `daily_which` (lookup on `DAILY_PATH`). `summarize` adds `optional` (i count) and `next_hint`;
    `passed` counts ✓ only. Public helpers `schedule_check(status, *, root=None)`, `run_outcome(code)`,
    `shell_path(path, root)`. An unopenable usage DB is an error check (the DB is never created).
  - CLI: `schedule status --json` adds `level`, `summary`, `fix`, `hint` (same level as doctor's
    定时晨报 check). `cli_ops.is_headless()` = `submit_guard.is_headless` (anything but
    `''/0/false/no/off`), the same rule as the guard hook; `run_daily.sh` sets `1`.
  - `scripts/headless.settings.json`: no `intel` allow rule (an outbound fetch channel); denies
    the built-in read-only shell commands (`cat`, `grep`, `find`, `env`, …) and reads of
    `.mcp.json`, `**/*.env`, `**/client_secret*.json`; the guard hook has `"onFailure": "block"`.
- **Review round 2 (2026-12-19) changes.** Supersedes the matching points above.
  - `scheduler.install`: writes the new plist **before** stopping the old agent (a write error is
    `ConfigError` `schedule_write_failed` and changes nothing), then `bootout` + `enable` +
    `bootstrap` (one retry). On a launchctl failure the previous plist is put back and, when the
    old agent was loaded, bootstrapped again; `ExternalServiceError.details["restored"]` says
    whether the old schedule is running again. `ScheduleStatus.last_skipped` (reason) is set when
    the newest daily log ends with run_daily.sh's `<timestamp> skipped (…)` line; only lines that
    start with run_daily.sh's timestamp are parsed (`finished with exit code N` / `skipped (…)`).
  - `scripts/run_daily.sh` lock: a kernel lock (flock(2)) on fd 9 of `logs/daily/.daily.lock`,
    taken with `/usr/bin/lockf -s -t 0 9` (macOS) or `flock -n 9`; it disappears when the run
    ends, is killed or the machine reboots (no stale lock, no pid reuse). claude runs with fd 9
    closed. A run that finds the lock taken logs `skipped (another run is in progress)` or, when
    the holder (`<pid> <epoch>` in the file) is older than `TIMEOUT_S + GRACE_S + 60`,
    `skipped (previous run has held the lock for more than Ns: pid P)` and exits 0 (a live lock
    is never broken). No lock tool / lock error and a missing claude log `finished with exit
    code 1` / `127`.
  - `doctor`: the usage DB is read without writing (no migration; `immutable=1`, or `mode=ro`
    when a `-wal` exists); no `llm_usage` table = $0; a path that is not a regular file is an
    error. New public `spent_today(db_path, day)`, `HINT_MAX_CELLS = 56` (every hint fits after
    `修复：` at 80 columns and holds no command), `Probes.developer_tools`, and a `python3` check
    (Automation: the guard hook needs it; macOS's `/usr/bin/python3` stub without the command
    line tools is an error). `.mcp.json` literal secrets are also found in `args` and in a `url`
    (password or a secret-named query parameter); only server names are reported. A skipped
    daily run is a 定时晨报 warning. Dates in details are `YYYY-MM-DD HH:MM`.
  - `notifier`: a broken `SSL_CERT_FILE` / `SSL_CERT_DIR` is reported as a certificate setting
    (not a proxy); a `Retry-After` / `retry_after` that is not a finite number counts as absent.
  - CLI: every doctor row prints its own command and hint (no 「同上」); `下一步（<first item>等 N
    项）：<command>` holds only the command; a `cd <repository>` line is printed under the legend
    (and before 下一步 elsewhere) when the shell is not in the repository root. `notify test`
    prints the result line first; on failure (exit 1, no second error block) 下一步 is the rerun
    command with 「按上面每个渠道的「修复」处理后重新运行」 under it; `--json` keeps raising
    `notify_failed` with every result in `error.details.results`.
- **Stage 9 UX fixes (doctor).** Supersedes the matching points above.
  - `example_reason(path, root=None) -> str | None` (public): 「仍是示例内容（虚构候选人）」 when
    a profile file equals its `.example` copy, 「仍含示例邮箱 @example.com」, else None (also when
    unreadable). `Job_Preferences.md` is compared by what it searches for instead
    (`preferences.same_searches` on both parsed files: keywords and locations), so a comment
    or any other edited field does not hide the example: 「仍用示例的关键词和城市（虚构候选人）」;
    None when either file does not parse. The reference is `<project>/vault_template/…/
    Job_Preferences.example.md` (the vault's own copy only when the template is missing): a
    user who edits the vault's example and copies it with the fix below is not refused. The profile checks, `scout.require_own_preferences`
    and therefore `brief run` share it.
  - `example_resume_warning(path, root=None) -> tuple[str, str] | None` (public) and
    `EXAMPLE_RESUME_FIX`: `(what, fix)` while `Master_Resume.md` is the example by that rule
    (None when it is the user's, missing or unreadable). `resume facts`, `resume build` and the
    scoring of `scout run` / `scout score` add it as a warning (`--json`: one `warnings` entry
    `what。fix`), never an error.
  - `copy_example_command(path, root=None) -> str | None` (public): `cp -n <example> <path>`
    run from the repository, or None without an `.example` copy. A missing `Job_Preferences.md`
    is fixed with it even in the repository vault (`setup.sh` no longer copies it; the other
    profile files keep `SETUP`), and `load_preferences` puts the same line in its error.
  - `job_preferences` missing and still the example are the same level, ! (both only stop
    /scout and the radar; `scout run` refuses both); the detail ends with
    「：/scout 和晨报的岗位雷达不会运行」. The other profile files stay ✗ when missing. A
    `Job_Preferences.md` that does not load (YAML or a field; `scout run` exits 4) is ✗, the
    detail being `load_preferences`' `what` (without backticks or 「，/scout 没有开始」) plus the
    same suffix, with the edit command and hint 「运行 landed scout run --dry-run 查看要改的地方」.
  - `Probes` adds `home_uv() -> Path | None` (uv in `~/.local/bin` or `~/.cargo/bin`),
    `login_shell() -> str` (`$SHELL`) and `system_zone() -> SystemZone`
    (`config.detect_system_timezone`). uv installed there but not on `PATH` is an error whose fix is the line
    `setup.sh` prints: `echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc && source
    ~/.zshrc` (`~/.bash_profile` on macOS / `~/.bashrc` elsewhere for bash); curl-install only
    when uv is nowhere.
  - New Automation check `timezone` (「时区」), only when `LANDED_TIMEZONE` is set explicitly
    (`"landed_timezone" in settings.model_fields_set`: shell or `.env`) and the system zone is
    known: ✓ when it is the same zone (same key, or the same UTC offsets now / in January / in
    July), else ! 「晨报日期按 LANDED_TIMEZONE（X），系统时区是 Y」 with fix `open -e <.env>` and
    hint 「改成 LANDED_TIMEZONE=<system zone>」 (the exact line; ≤ 56 cells for every IANA name),
    or fix `export LANDED_TIMEZONE=<system zone>` when the shell sets it (the shell wins over
    `.env`). Never "delete the line": that only falls back to a default zone. The comparison
    needs an exact system zone; set explicitly while it is not exact, there is no line (the
    setting is what makes the dates right).
  - `timezone` also when `LANDED_TIMEZONE` is not set and `SystemZone.exact` is False (a
    half-hour offset such as `TZ=IST-5:30`, a POSIX rule with daylight saving, no zone name):
    ! with detail = the note's cause (the text before its first 「；」; the rest would repeat the
    fix), fix `open -e <.env>` and hint 「加一行 LANDED_TIMEZONE=<example>，换成你的时区」 (≤ 56
    cells; only the user knows the real zone, so the zone is an example). The example is the one
    the zone's note suggests (s10; `doctor._tz_hint`): `Asia/Kolkata` for a half-hour offset,
    `America/Los_Angeles` otherwise (and when the note has none).
  - `chrome_cdp` (info) fix is `uv run landed chrome launch`, as `landed chrome status` says.
  - CLI `gmail status`: never set up (no `credentials.json`, no `token.json`) is info, like doctor
    — rows `i`, result `i 未设置（可选）：还没有 credentials.json 和授权`, 下一步 「需要同步 Gmail 时，
    按 … 然后运行 `landed setup gmail`（只读授权）」; the JSON fields are unchanged.

### Stage 8 part B — board, briefing, `/morning-brief`: as built (deviations from the contract above)

- **`board.py`.** `render_board(vault) -> Path` as contracted, plus `refresh_board(vault, *,
  now=None) -> BoardResult(path, cards, by_status, hidden_skip, invalid, changed, backup_path)`
  (writes atomically and only when the text changed) and `try_refresh_board(vault, *, now=None)
  -> BoardRefresh(warning, backup_path)` (never raises; `warning` = 「看板没有刷新：…」).
  A board that is a symbolic link, or that exists but cannot be read (no permission, not UTF-8,
  a folder), raises a `VaultError` (what / why / fix, the path in backticks) and is never read
  through, backed up or replaced (the read uses `O_NOFOLLOW`). Before rewriting, an old board
  holding lines the generator would not write (`foreign_lines(current, text)`: non-blank lines
  outside the `%% kanban:settings` block that are neither in the new text nor shaped like a
  generated card, so a dragged card, a collapsed lane or text typed into a generated card does
  not count; a change to the generated wording backs up existing boards once) is copied to
  `vault/.landed/board/backup/<stem>.<YYYYMMDD-HHMMSS>[-N].md` (`BACKUP_DIR` under `.landed/`,
  stamped with `now` or the current time in `LANDED_TIMEZONE`; `backup_path`; an info log
  only, the callers print it). `HIDDEN_FOLDER_HINT` tells humans how to see `.landed` in
  Finder. Format = obsidian-kanban
  2.0.51 (LIBRARY_APIS §18.2): `kanban-plugin: board` frontmatter, a leading non-status lane
  `## ℹ️ 只读看板` (`INFO_LANE`, one card: 「拖动卡片不会修改岗位状态」<br>`landed vault set-status
  <job_id> <状态>`<br>「卡片和列在刷新时按岗位笔记重写，自己的内容请写进晨报的「我的笔记」」), then one
  `## <emoji> <Status> · <中文>` lane per `JobStatus` in state-machine order (9 状态列 + 1 说明列;
  `## 🛬 已获 Offer`, because the English is not repeated when the Chinese label holds it). Cards have three lines, `- [ ] [[stem|Company]]<br><Role≤32…><br>匹配
  <score|—> · <tier>`, plus ` @{YYYY-MM-DD}` when the job has a deadline and is not Rejected /
  Ghosted (an Offer keeps its reply deadline); sorted by deadline, score desc, company, role,
  job_id. `list-collapse` has 10 entries (info lane open, Rejected / Ghosted collapsed); settings
  footer `%% kanban:settings … %%`; nothing outside the lanes (the plugin drops it on re-save).
  The board is rebuilt from the frontmatter, so a card dragged to another lane is put back by
  the next refresh. `_*.md` templates and `tier: Skip` jobs are left out
  (`hidden_skip` counts them); invalid notes are reported in `invalid`, never written; job notes
  are never touched. Untrusted text goes through `safe_label(text, *, limit=None)` (one line, no
  invisible characters, no Tasks signifiers, `[ ] { } | \ # ^ ` < > % $ =` mapped to look-alikes,
  `::` → `：`, word-boundary cut with `…`, `vault_io.neutralize_markdown`) and links through
  `note_link(path, label, *, table=False)`: `[[stem|label]]` (`\|` in tables), or a URL-encoded
  `[label](<folder>/<stem>)` Markdown link when the file name holds characters a wikilink cannot
  carry (`` ` % $ = { } < > ~ \ :: `` and control characters). Also public: `BOARD_FILE`,
  `INFO_LANE`, `LANES`, `COLLAPSED_LANES`, `ROLE_MAX` (32), `BACKUP_DIR`, `HIDDEN_FOLDER_HINT`,
  `BoardRefresh`, `foreign_lines`,
  `lane_title`, `card_line`,
  `build_board`, `board_path`, `plain_label(text, *, limit)` (one plain line for terminal and
  notification text: no Markdown escapes), `vault_rel(path, vault)` (vault-relative POSIX path,
  or the path itself outside the vault) and `display_path(path, vault)` (`vault/…` for humans).
- **`briefing.py`.** `build_briefing(settings, *, today, sync=None, scout=None, prep_paths=(),
  steps=(), now=None, write=True, top_n=5) -> Briefing(markdown, summary_lines, notify_lines, path,
  headline, title, level, written, backup_path, counts: dict[str, int], llm_cost_yesterday:
  float | None)` (extra kwargs: `steps` fill `## 运行记录`, `now` for tests, `write=False` = dry
  run). `counts` keys: `new_jobs`, `status_changes`, `overdue`, `due_today`, `upcoming`,
  `within_7d`, `passed_interviews`, `pending`, `invalid_notes`. Dates come from every job except
  Rejected / Ghosted (an Offer's 「Offer 答复截止」 is a deadline like any other); an interview
  date that has passed is not 逾期 but a line in the `[!info] 面试已过（N）` callout ending with
  「记得更新状态：`landed vault set-status <job_id> <状态>`」. Sections, in order: H1 `# ☀️ 晨报 · <date>` + `[!summary] 今日重点`
  (headline = the two most urgent of 已逾期 / 今天 / 「7 天内 N 项截止或面试」 / 「待人工确认 N 项」 /
  「新岗位 N 个」, never 「今天没有紧急事项」 while items wait; then 3–5 bullets in this fixed order:
  deadlines (≤ 2), failed steps, `[[#待人工确认|待人工确认 N 项：需要你决定]]`, a prep doc missing for
  a live interview with the real `/prep <job_id> --stage … --date …`, a passed interview
  (`[[#今日截止|<公司> 面试已过 N 天：记得更新状态]]`, or 「N 个面试已过：记得更新状态」), new jobs
  (when an A / B job is among them), status changes, new jobs that are C only, and last the cost
  (only when unknown, > $0 or ≥ 80 % of the daily budget; bullets never end with 「。」); a quiet
  day gets filler bullets ending with a next step (the passed-interview bullet replaces the
  `/tailor` one); then the 「更新于 …」 line; a `[!danger] 运行出错（N）`
  callout when a step failed), `## 新岗位` (the one 「新岗位 N 个」 number = job notes discovered
  today, Skip excluded; top N A/B by score, today's C notes linked on one line, the radar's C /
  Skip count; `[!info] 待评分岗位` for an unscored packet), `## 状态变化` (timeline `状态 X → Y`
  entries since yesterday; a dry-run sync adds its previews), `## 今日截止` (`[!danger] 已逾期`,
  `[!warning] 今天截止` / 今天面试, `[!info]` for passed interviews), `## 面试倒计时` (table
  截止/面试日 | 岗位 | 事项 | 状态 | 备战手册, the date cell 「2026-12-22（还剩 3 天）」 as two
  `<span class="ld-nowrap">` parts so a narrow table breaks only between date and countdown, bold
  within 3 days; an empty state with the next step), `## 待人工确认` (kept **verbatim**, deliberately not
  in a callout, DESIGN_SYSTEM §8.2; created with a hint only when missing), `## 昨日 LLM 花费`
  (`read_costs(db_path, day, *, today, budget_usd=0.0) -> CostSummary`, read-only:
  `immutable=1`, or `mode=ro` when a `-wal` exists; never creates the DB; a missing or empty file
  is $0, but an unreadable ledger or a path that is not a regular file sets `error` and the
  briefing says 「花费未知」 without a month line, never $0.00), `## 运行记录` (a 「⚠️ 岗位笔记 · N
  篇格式有误」 line with `landed vault validate` when notes are invalid), `## 我的笔记`. Public
  helpers: `step_level(step)` (a prep skipped or in attention without a doc is a warning) and
  `fix_lines(step)` (the step's fix lines, nothing for ok steps, lines naming `tests/fixtures`
  dropped). Regenerating keeps
  待人工确认, 我的笔记 and everything after it, and every user-written H2 (re-anchored after the
  section it followed). Frontmatter: `type: briefing`, `date`, `cssclasses` (adds `landed-note`,
  `landed-briefing` = `CSS_CLASSES`), `generated`, `new_jobs`, `status_changes`, `deadlines_7d`,
  `pending`, `llm_cost_yesterday`, `landed_hash` (sha256[:16] of the generated parts); other keys
  are kept (`llm_cost_yesterday` is null when unknown). A briefing whose generated parts no
  longer match `landed_hash`, or whose YAML is broken while it has no `landed_hash`, is backed up
  first to
  `vault/.landed/brief/backup/<stem>.<YYYYMMDD-HHMMSS>.md` (`Briefing.backup_path`).
- **`run_morning_brief(settings, *, steps=DEFAULT_STEPS, notify=True, today=None, now=None,
  dry_run=False, runners=None, on_step=None) -> MorningBrief(day, briefing, steps,
  new_interviews, prep_docs, scout, notifications, notified, dry_run, headless)`.** `steps` ⊆
  {`gmail`, `scout`, `prep`} (unknown → `ValueError`). A missing vault
  root fails first with one `VaultError` worded exactly like `vault_io`'s (「vault 目录不存在：…」;
  no step run, no `details.steps`; the error notification is still sent unless `--no-notify` /
  dry run). A vault without `02_Jobs` skips the Excel step (info 「还没有岗位笔记…」). Order: Gmail sync → scout (`backend="auto"`)
  → heuristic `prep_builder.run_prep` for each `SyncReport.new_interviews` (never `--force`; a
  curated doc → skipped) → Excel + board refresh (the board step is `attention` with the backup
  path when hand-written lines were saved) → briefing → one notification (`notifier.send`, link
  「打开今日晨报」 = `obsidian_url`; the title is cut to the headline's first part when it would not
  fit the 30-character macOS subtitle). Every step becomes a
  `StepResult(name, label, status: ok|attention|skipped|failed, summary, what, why, fix, code, at,
  requested, earlier, data)`; a failing step never stops the others (`LandedError` → failed with
  its what / why / fix; any other exception → `unexpected_error`, message redacted);
  `MissingCredentialError` → skipped with the fix (no Gmail token), or, for a prep, `attention`
  「没有生成备战手册：…」 with `search_client.no_key_fix(job_id, stage, date)` (the real `/prep`
  command; never a fixture or a placeholder). The step state is saved before the briefing is
  built, so it survives a failed write. A `build_briefing` failure puts the steps that ran into
  `error.details.steps`, sends 「❌ 晨报未完成：<cause>」 (cause = the first clause of what happened,
  a file name replaced by 「晨报文件」 when it would overflow the macOS subtitle, 「晨报没有写入」
  when the clause only names a hidden path; body = what happened + 「在终端运行
  landed brief run 查看原因和修复方法」, no 「。」 at the ends; no local paths, a path in backticks
  becomes one 「（路径已隐藏）」 even with spaces; no `why`) and re-raises. Per-day state
  `vault/.landed/brief/<date>_steps.json`: a step skipped by flag keeps that day's earlier
  result (`earlier: true`), so `--skip-gmail --skip-scout` reruns keep the morning's run log.
  Never applies, never opens the job-search Chrome, never fills a form; `notified` = at least
  one channel accepted the notification; `headless` = `runtime.is_headless()`; `dry_run` =
  Gmail / scout previews only, no prep / Excel / board / write / notification. `BriefRunners`
  (gmail, scout, prep, excel, board, send) is the injection point for tests (`board(vault,
  moment)` returns `Path | board.BoardResult`; `moment` stamps a backup with the brief's clock).
- **CLI (`cli_brief.py`).** `landed brief run [--skip-gmail] [--skip-scout] [--no-notify]
  [--dry-run]` — `--no-notify` instead of the contract's `--notify` (notifying is the default, as
  `run_daily.sh` expects). JSON: `date`, `vault`, `path` / `backup_path` (vault-relative),
  `written`, `title`, `headline`, `level`, `summary_lines`, `counts` (ints),
  `llm_cost_yesterday` (null when unknown), `steps` (without `requested` / `data`),
  `new_interviews`, `prep_docs`, `scout` (`packet_path`, `scores_path`, `unscored`, `scored`,
  `ingest_command`) or null, `notified`, `notifications`, `dry_run`, `headless`, and `markdown`
  in a dry run. Exit 0 even when a step failed (the failure is in `steps` and the briefing); 1
  when the briefing itself cannot be written (`error.details.steps` lists the steps that ran; the
  human output prints them on stderr). Human output: the result line, the path, the summary
  bullets, the steps (label column ≤ 12 cells, fits 60 columns, fix lines aligned; a command too
  wide for the line, such as the long `/prep …`, is printed whole on its own line at indent 4;
  only a 「：」 right after it moves up, other punctuation there is dropped), the 通知 line; the
  four flags have `metavar=""` (no `<bool>`), and `--dry-run` says 「只预览：仍会联网，…」 first;
  `--help` and the `--dry-run` hint say 「联网：Gmail（只读）+ 招聘网站；离线加 --skip-gmail
  --skip-scout」. Registration (cli.py,
  not edited by Stage 8B): add `cli_brief` to the `from landed_agent import (...)` list and
  `app.add_typer(cli_brief.brief_app, name="brief")`.
- **Stage 9 UX fixes (brief).** A written brief ends with 「下一步：在 Obsidian 里打开上面这份晨报，
  逐项处理今天的事」 (the dry-run and unscored-packet next steps are unchanged). When
  `run_scout` raises `scout.EXAMPLE_PREFERENCES` (the example `Job_Preferences.md`), the scout
  step is `attention` (a ! warning) with summary 「已跳过：Job_Preferences.md 仍用示例的关键词和城市
  （虚构候选人），没有抓取新岗位」 (doctor's `example_reason`), the error's fix,
  `code="example_preferences"` and `data["not_run"]`, so the brief says the radar did not run;
  nothing is requested and the other steps run as usual. A missing `Job_Preferences.md` (the
  `VaultError` of `load_preferences`) is the same level as in doctor: `attention`, summary
  「已跳过：未找到 Job_Preferences.md，没有抓取新岗位」, fix lines 「复制示例（不覆盖已有文件）：
  `<doctor.copy_example_command>`」 and 「再把关键词和城市改成你自己的，然后运行 `landed doctor`
  确认。」, `code="vault_error"`, `data["not_run"]` (never a failed step).
- **`landed vault board`** (`cli_vault.py`): JSON `vault`, `path` (vault-relative), `changed`,
  `cards`, `by_status`, `hidden_skip` (ints), `invalid` (vault-relative paths), `backup_path`
  (vault-relative or null; the human output warns with the backup path and
  `HIDDEN_FOLDER_HINT`); an empty board says 「看板是空的」 with `/scout` as the next step.
  Every command that writes job notes refreshes the board **and** `tracker.xlsx` through one
  helper, `views.refresh_views(vault, *, now=None) -> ViewsRefresh` (never raises; each view is
  tried on its own): `vault set-status` (when the status or the deadline changed), `vault
  new-job`, `scout run` / `scout ingest` (when they filed notes), `resume build --job` and
  `gmail sync` (not a preview, when it updated a job). Their JSON adds `ViewsRefresh.json_fields`:
  `"board_refreshed"`, `"board_warning"` (the warning text or null), `"board_backup_path"`
  (vault-relative or null), `"excel_refreshed"`, `"excel_warning"` (`scout` reports only the two
  bools), and `ViewsRefresh.warnings` lines in `warnings` (`what。fix`); the human output prints
  one ! warning with its fix per view (`views.print_refresh`, the board backup with
  `HIDDEN_FOLDER_HINT`). A refresh failure is a warning, never an error, and never undoes the
  write: the board's fix is 「稍后运行 `landed vault board` 重新生成看板。」; a `tracker.xlsx`
  open in Excel (`vault_io.replace_file` raises `file_in_use`) is 「Excel 没有更新：`tracker.xlsx`
  正被 Excel 或别的程序打开，旧的进度表保持原样」 with 「关闭显示 `tracker.xlsx` 的 Excel（或文件预览）后运行
  `landed export excel`；岗位笔记已经写好，不用重跑这条命令。」. The morning brief refreshes both
  itself, as its own steps (its scout step passes `refresh_views=False`; it calls
  `email_sync.sync_gmail`, which refreshes nothing).
- **`/morning-brief`** (`.claude/commands/morning-brief.md`): arguments only `--skip-gmail
  --skip-scout --no-notify`; allowed-tools = `uv run landed --json brief run | scout ingest |
  vault list | vault show`, `Read(./vault/**)`, `Read(./.claude/commands/scout.md)`,
  `Edit(./vault/.landed/scout/**)` (it writes only the scout scores file) — all inside `scripts/headless.settings.json`'s allow list
  (`tests/test_cli_brief.py` pins both). Flow: `brief run <flags> --no-notify` → when
  `scout.unscored > 0` and not `scored`, score the packet with `/scout`'s rubric, write
  `<vault>/<scout.scores_path>`, run `scout.ingest_command` → `brief run --skip-gmail
  --skip-scout <notify flag>` (rebuild + the single notification) → ≤ 6-line reply.
- **Vault template.** Dashboard (`🎯 求职总控台`): a folded `[!info]- 使用提示`, DataviewJS KPIs
  (本周新增 / 已投递 / 面试中 / Offer), a Tasks 今日待办 callout, a `[!warning]` 7-day table
  (截止/面试日 merged with the countdown, the company linked with the role in `title`, Offer
  included, passed interviews 「已过去 N 天」 without `data-ld`, date and countdown as two
  `.ld-countdown` spans), a `[!question] 待人工确认` Tasks callout (`not done`,
  `path includes 05_Daily_Briefings`, `heading includes 待人工确认`, `sort by path reverse` = newest
  briefing first), the funnel (阶段 | 中文 | 累计到达
  | 占已发现 | 上一阶段转化率; furthest stage reached, same rule as tracker.xlsx), jobs by tier
  (`tier != "Skip"`, everything but Rejected / Ghosted) and the last 10 timeline entries; every
  cell is built as DOM text, links go through `dv.fileLink`, commands in empty states are
  `<code>`, every `ICON` / label lookup of a value read from a note is guarded with
  `typeof s === "string" && Object.hasOwn(ICON, s)`, dates go through a guard that drops values
  Dataview cannot parse, and every table sits in a `.ld-scroll` box. First screen (KPI + 今日待办 +
  7 天内截止) ≤ 900px at 960 and 700px wide in the preview. `landed.css` adds `.ld-updated`, `.ld-empty`, `.ld-tier-title`, `.ld-num`,
  `.ld-nowrap`, `.ld-scroll` (`overflow-x: auto`), briefing / note tables (the briefing's tables
  are scrolling blocks, so a wide table never widens the page; no nowrap cell), Properties
  hidden through `--metadata-display-reading` / `--metadata-display-editing`, and unscoped Kanban
  card spacing (no new colour values, 4-pt spacing, 0.875em only on badges). The example
  briefing `05_Daily_Briefings/2026-12-19_Briefing.md` and the board are generated by
  `uv run python scripts/obsidian_preview.py example` (real `run_morning_brief`, fictional
  reports and ledger); `… render` writes the static previews
  `docs/assets/obsidian_{dashboard,board,briefing}_{light,dark}.png` (banner 「静态预览（非
  Obsidian 实际截图）」; DataviewJS run against a stand-in for the Dataview API).
- **Small changes outside 8B's modules.** `ui.StatusToken.full_label` leaves the English out when
  `label_zh` already holds it (`🛬 已获 Offer`, not `🛬 已获 Offer Offer`).
  `excel_exporter`'s 7-day deadline highlight excludes only Rejected / Ghosted, so an Offer's
  reply deadline is highlighted like any other (DESIGN_SYSTEM §3.4 / §8.4).
  `notifier` (an 8A file): `_fit` never shortens a `` · `` segment holding a date (it shortens
  the company or role instead), and `macos_command` lets a short first or second bullet give the
  room it does not need to the other one.
  Dashboard: the 7-day table's 备战手册 cell says 「—」, not 「待生成」, once the interview is over.

### Guard hook limits (v1.0)

`.claude/hooks/guard.py` (PreToolUse, kept Python 3.9-compatible for `/usr/bin/python3`) refuses
file-tool and Bash writes into what only the landed CLI writes. Each area has its own message:

- `Master_Resume.md` (iron rule 1);
- `vault/.landed/apply/` and `vault/99_Attachments/Receipts/` (iron rule 4: use `landed apply
  abort` / `apply resolve`);
- `vault/.landed/intel/` (iron rule 9: use `landed intel search` / `intel fetch`);
- SQLite files: `*.db`, `*.sqlite`, `*.sqlite3` anywhere, and the exact `LANDED_DB_PATH` with its
  `-wal` / `-shm` / `-journal` files. To look inside, use `sqlite3 <db> 'select …'` or
  `landed --json vault list`; to back up, copy to a name that does not end in `.db`.

Every path is checked as written and as resolved (`~`, `..`, symlinks). Bash commands are read by a
tokenizer: newlines and `\`-continuations are joined, `$'…'` is decoded, `$IFS` splits words, and
`bash -c` / `su -c` / `eval` / `| sh` / `<<<` / `sh -s` are unpacked, up to three levels. Text piped
into a shell is read as printed, with printf / `echo -e` / zsh `print` escapes decoded and a leading
`--` / `-` dropped (`printf 'rm x\n' | sh`, `print -r -- 'rm x' | zsh`). Commands in `$(…)`,
backticks and `<(…)` are checked too, also inside double quotes, `${…}` and an unquoted here-doc
body (the shell runs them there). A substitution inside double quotes stays one piece of its word,
exactly as the scanner found it, so quotes inside it do not split the word
(`eval "$(echo 'sh -c "rm -rf vault"')"` hands eval the whole substitution).

Where the shell runs what a substitution prints (`$(…)` or backticks as the command itself,
`eval $(…)`, `eval "$(…)"`, `sh -c "$(…)"`, `sh <(…)`, `source <(…)`, `. <(…)`), that output is
checked as commands too. It is computed when it comes from `echo`, `printf`, zsh `print` or `cat`
of a here-doc or here-string, and the shell does not expand anything in it first. Otherwise
(another program, `$x`, a nested `$(…)` or backticks, unbalanced quotes) the guard asks, for
`eval`, `sh -c`, `source` / a shell reading `<(…)`, and a substitution that is the whole command
(`$(curl …)`). It does not ask when
the output is only the program's name (`$(which python3) -m pytest`) or is not run at all
(`x=$(…)`, `cd "$(git rev-parse --show-toplevel)"`, a commit message built with `$(cat <<'EOF' …)`).

Here-doc bodies are found by a scanner that skips quotes, `$'…'`, comments, `${…}` and arithmetic
(`((…))`, `$((…))`, `$[…]`), so `echo ${x//<<}` or `$[1<<2]` is not taken for a here-doc. A body ends
at the line that is exactly its delimiter (after leading tabs for `<<-`), as in bash and zsh. Text
in a body is not a command (`cat <<'EOF' > notes.md`), but the guard still reads a body as commands
when it is not sure where the body ends: the delimiter never comes, the here-doc sits inside
`$(…)` or backticks (bash 3.2 and zsh end those differently), or the scan ends inside a quote or
bracket. A body fed to an interpreter is checked as code, and so is the rest of the command after
an interpreter line whose `<<` the scan did not take for a here-doc. These are writes:

- redirects: `>`, `>>`, `&>`, and zsh's `>|` / `>!` / `>>!` / `>>|`;
- `tee`, `touch`, `rm`, `truncate`, `dd of=`, `sed -i`, sed's `w` command and `s///w` flag, and
  awk's `> "file"` and `system()`;
- `cp` / `mv` / `ln` / `rsync` / `install` / `ditto` / `scp`: the target, and the source's name
  inside the target when the target is or may be a directory (a trailing `/`, an existing
  directory, two or more sources, `-t` / `--target-directory`, rsync). Options are parsed GNU/BSD
  style, so `-sSo out`, `-oout`, `--output=out` and `rsync … --exclude foo` all read right;
- a folder copied, moved or unpacked (`tar -x -C`, `unzip -d`) onto a folder that is or holds
  Landed state: `vault/.landed/`, `vault/99_Attachments/`, or any folder that holds `.landed/`,
  `vault/.landed/` or `99_Attachments/Receipts/` (the vault, the project folder, another checkout,
  an earlier backup). This has its own message, which says the target already holds Landed state;
- `curl -o` / `--output` / `-c` / `-D`, `wget -O` / `-P`, `tar -c -f <file>` and `tar -x -C <dir>`,
  `unzip -d <dir>`, `patch <file>` / `-o` (and the files named in a here-doc diff), and
  `python -m json.tool in out`;
- `sqlite3` on a database (any non-option argument, and any file named by `attach` / `.open` /
  `.backup` / `.output` …) with SQL that writes (`insert`, `update`, `delete`, `drop`, `alter`,
  `create`, statement-initial `replace`, `vacuum`, `.import`, `.restore` …) or with SQL it cannot
  see (`-init`, `< q.sql`, a pipe). String literals and comments are stripped first, so
  `like '%update%'` and `replace(company, …)` are reads. Every sqlite3 value option (`-cmd`,
  `-key`, `-nonce`, `-lookaside N N` …) is skipped correctly;
- code that python / node / perl / ruby / php / … runs (`-c`, `-e`, a here-doc, `echo … |
  python3`) and that both writes and names the protected path: `open()` with a `w` / `a` / `x` /
  `+` mode, `os.open` with write flags, `Path(…).write_*` / `.open('w')` / `.replace(` /
  `.rename(` / `.unlink(`, `os.remove` / `shutil.*`, node's `fs.*Sync` writes and
  `createWriteStream`, perl's `open F, ">path"`; SQL passed to `.execute(` / `.executemany(` /
  `.executescript(` (node: `.exec(` / `.prepare(`) that writes, judged on the call's string
  literals with SQL quotes and comments dropped (all of the code's literals when the SQL is built
  at run time); and a command passed to `os.system` / `subprocess.*` / `Popen` / `execSync` /
  perl-ruby-php `system()`, when that command, read as a shell command, writes protected state, or
  when it is built at run time (a variable, `+`, an f-string, `"$var"`) and the code names a
  protected path.

Reads stay allowed: `cat`, `jq`, `open(path)` / `json.load(open(path))`, `platform.system()`,
`subprocess.run(['git', 'status'])`, `dict.update(…)`, `sqlite3.connect(db).execute('select …')`,
`cp` out of the state to a name that is not a database, `sqlite3 … 'select …'`, `tar -t` /
`unzip -l`, `test -f` / `ls` alone. The landed CLI itself (`uv run landed … --out …`) and commit
messages are not affected. (A separate check, the apply prompt, still asks about a `python3 -c '…'`
whose quoted code names a word `landed` next to spaces, such as a `vault/.landed/landed.db` path;
the same code in a here-doc is not asked about.)

Secrets are refused by their own name or by the name a symlink resolves to (Read / Grep / Bash
too); only the exact `.env.example` is a template (`.env.example.bak`, `.env.production.local` are
secrets). An existence check (`test -f .env`, `[ -e .env ]`, `ls -la`) passes only when it is the
whole segment, so `ls x; cat .env` is refused.

Git, gh and vault rules are read from the words of each command, quotes and backslashes removed,
wherever the command runs: nested shells, substitutions, a here-doc or text fed to a shell, code's
`os.system(…)`, and behind a runner (`uv run`, `uvx`, `xargs`, `find -exec`, `watch`, `parallel`,
`poetry` / `pipx` / `hatch` / `pdm run`, `npx`, `xcrun`, `script` (also `script -c`), `sudo`, `doas`,
`nice`, `nohup`, `time`, `timeout`, `caffeinate`, `arch -arm64`, `stdbuf` …). They are:

- iron rule 7: force pushes (`--force`, `--force-with-lease`, `-f`, `+ref`) and pushes that delete
  or prune remote refs (`--delete`, `-d`, `:ref`, `--mirror`, `--prune`);
- the privacy gate: `--no-verify` (commit, push, merge, rebase, am, cherry-pick) and `commit -n`;
- `git reset --hard`, `git clean -x` / `-X`, and `git commit` while the current branch is `main`,
  `develop` or `version/*`, in any letter case (with `git -C <dir>`, the branch checked out in that folder; other commands such as
  `git -C <develop-worktree> merge` are not affected);
- `gh api` with `-X` / `--method` DELETE, PUT or PATCH, and `gh repo|release|secret|variable|ruleset
  delete`;
- deleting `vault/` or anything in it (`rm`, `rmdir`, `unlink`, `trash`, `shred`, `srm`,
  `find vault … -delete` or `-exec rm`, `git rm` without `--cached`) and moving it (`mv` or `git mv`
  with a vault source). The folder name is matched in any case (`Vault`, `VAULT`), as macOS file
  names ignore case; a name that only contains it (`/tmp/vault-scratch`) is not the vault.

So a flag counts however it is written: `"--delete"`, `'--force'`, `\--delete`, `--"force"`, `-"n"`,
the refspecs `":main"` and `"+main"`, an abbreviation git accepts (`--forc`, `--del`, `--har`) or a
flag after `--`. Text that only mentions a rule is not a command, so these stay allowed: an
option's value (`git commit -m "fix: refuse git push --force"`, `git commit -F -n.txt`,
`git tag -a v1 -m 'push --force docs'`, `git push -o "--force"`), a here-doc copied to a file
(`cat > msg.txt <<'EOF'` with `rm -f vault/x` in it) and `echo` text.

**Fail-safe by choice:**

- Every `*.db` / `*.sqlite` / `*.sqlite3` file counts as the database, wherever it is, because
  `LANDED_DB_PATH` may name any file and may be set only in `.env`, which the guard never reads. So
  `cp vault/.landed/landed.db /tmp/landed-backup.db` is refused, and
  `cp vault/.landed/landed.db /tmp/landed.db.bak` is the way to back it up.
- Re-running a vault backup into the same folder is refused once that folder holds `.landed/`
  (`rsync -a vault/ backup/`, `cp -R vault/. backup`), and so is copying another checkout over the
  project (`rsync -a other/proj/ ./`): the guard cannot tell an old backup from live state. Back up
  into a new, empty folder each time (a fresh dated one).
- A command over 256 KB is not split into words (that took seconds): it is refused when its text
  names protected state at all (`.landed/apply`, `.landed/intel`, `99_Attachments/Receipts`, a
  `*.db` / `*.sqlite` name, `Master_Resume.md`, `LANDED_DB_PATH`'s file name), and its writes are
  not checked otherwise. Everything else stays fast (a 1 MB word takes about 0.3 s).
- Where the guard does not read words (a command over 256 KB, nesting deeper than three levels),
  the git / gh / vault rules are searched in the raw text instead, so there a message that only
  mentions `git push --force` is refused too.
- Claude Code lets a call run when its hook times out, so the guard stops itself after 15 s and
  asks the user instead (headless: denies).

It is a tripwire, not a sandbox. Known limits:

- **Hard links.** A hard link to `.env`, a session file or the database has its own name and path,
  so neither the written nor the resolved path shows what it is.
- **A protected folder that is itself a symlink to a folder with a different name** (for example
  `vault/.landed/apply -> /data/sessions`): paths written through the link resolve to
  `/data/sessions/…`, which no longer holds the protected name.
- **Words the shell builds at run time:** variables (`$D/x.db`), globs (`.landed/ap*ly`), brace
  expansion, and a path made by command substitution (`cp x "$(echo vault/.landed)/landed.db"`);
  code that builds the path or the mode (`Path("vault") / ".landed" / "apply"`, `open(p, mode)`);
  and a run-time command in code whose protected path is built in pieces too.
- **Where a command runs, and names it does not spell out:** `cd` inside the command (paths
  resolve against the session's cwd), `curl -O` and `wget` without `-O` (the name comes from the
  URL), `tar -x` without `-C` and `unzip` without `-d` (names come from the archive), and `patch`
  reading its diff from a file (`patch -i x.diff`, `patch < x.diff`).
- **Commands read from files or other programs:** `sh script.sh`, `python3 script.py` (also a
  script the same command writes first: `cat > x.sh <<'EOF' … EOF; sh x.sh`), `cat cmds.txt | sh`,
  perl / ruby backticks, and node's async `require('child_process').exec(…)` / `spawn(…)` (only
  `execSync` / `spawnSync` / `child_process.x(…)` are read). Writes behind `xargs`, `find -exec`,
  `xcrun` and `script` are not followed either (the git / gh / vault rules are). For the same reason,
  `sqlite3` on a database is refused when its SQL is not on the command line.
- **Output run as a command that the guard cannot compute, when it is only part of the command**
  (`$(cmd) args`, `if $(cmd); then`), and output run as a file (`sh $(…)`, `python3 <(…)`): not
  asked about and not checked.
- **git aliases:** `git -c alias.p='push --force' p` and aliases in the git config are not expanded.
  `git branch -D` is allowed (local, and recoverable from the reflog).
- **More than three levels of nesting** (`bash -c "sh -c '…'"`, `$(…)` inside `$(…)`): deeper
  levels are not read.
- **Commands over 256 KB** are only searched as text (see above).
- **`LANDED_DB_PATH` counts only when it is set in the hook's own environment.** The guard never
  reads `.env` to find it; a custom path set only in `.env` is protected only if its name ends in
  `.db` / `.sqlite` / `.sqlite3`.
