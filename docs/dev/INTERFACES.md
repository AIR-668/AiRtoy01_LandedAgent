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
    code: ClassVar[str] = "landed_error"; exit_code: ClassVar[int] = 1
    def __init__(self, what: str, why: str = "", fix: str = "", *, code: str | None = None,
                 details: dict[str, Any] | None = None) -> None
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
    landed_timezone: str = "America/Los_Angeles"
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
def masked_settings(settings: Settings) -> dict[str, str]   # secrets → "sk-…a1b2 (set)" / "(not set)"
```
CLI: `landed config show`, `landed config paths`.

### `ui.py` (design tokens → code; values come from `docs/DESIGN_SYSTEM.md`)
```python
@dataclass(frozen=True) class Token: key; label_en; label_zh; emoji; glyph; rich_style;
    light_fg; light_bg; dark_fg; dark_bg; excel_fill; excel_font
STATUS_TOKENS: dict[str, Token]   # keys = JobStatus values
TIER_TOKENS: dict[str, Token]     # "A","B","C","Skip"
LEVEL_TOKENS: dict[str, Token]    # "success","info","warning","error"
THEME: rich.theme.Theme
def get_console(*, stderr: bool = False) -> Console
def status_text(status: str) -> Text          # icon + label, styled
def tier_text(tier: str) -> Text
def print_success(message: str, *, where: str | None = None) -> None
def print_warning(message: str, *, fix: str | None = None) -> None
def print_error(err: LandedError, *, verbose: bool = False) -> None   # 3-part panel
def emit(data: Mapping[str, Any], *, json_mode: bool, human: Callable[[], None] | None = None) -> None
```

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
    def record(self, *, model, purpose, prompt_tokens, completion_tokens, cost_usd, ok=True) -> None
    def spent_on(self, day: date) -> float
    def summary(self, day: date) -> dict[str, Any]   # per purpose / model totals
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
- Before each call: `spent_today + estimated_upper_bound > budget` → `BudgetExceededError` (no call made).
- After each call: record actual usage (also on failure with `ok=False`, tokens 0).
CLI: `landed llm usage [--day YYYY-MM-DD]`, `landed llm budget`.

### `cli.py`
- `app = typer.Typer(cls=LandedGroup, ...)`; `LandedGroup.invoke` catches `LandedError` and renders
  it (JSON or panel) then exits with `err.exit_code` — works under `typer.testing.CliRunner` too.
- Root callback options: `--json`, `--verbose/-v`, `--version`.
- Sub-apps: `config`, `llm` (Stage 1); `vault`, `export` (2); `resume` (3); `scout` (4);
  `gmail`, `setup` (5); `intel`, `prep` (6); `apply`, `chrome` (7); `notify`, `brief`, `schedule`,
  `doctor` (8).
- Entry point: `[project.scripts] landed = "landed_agent.cli:app"`.

## 2. Vault file formats (contract between the template, the parsers and the docs)

General: files whose name starts with `_` (e.g. `_Job_Template.md`) are templates and are ignored by
every tool (list, export, validate, dashboard queries exclude them with `WHERE !startswith(file.name, "_")`).

### 2.1 Job note `02_Jobs/<YYYY-MM-DD>_<Company>_<Role>.md`
File name parts: characters `\/:*?"<>|#^[]` removed, whitespace → `-`, each part ≤ 60 chars.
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
---
```
Unknown keys written by the user are preserved (models use `extra="allow"`); key order is preserved
on rewrite, new keys are appended.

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
OA → {Screen, Onsite} · Screen → {OA, Onsite} · Onsite → {Offer}
any non-terminal → {Rejected, Ghosted} · Ghosted → {OA, Screen, Onsite, Offer, Rejected}
Offer → {Rejected}   (offer rescinded / declined)
same status → same status: allowed no-op
```
Anything else raises `InvalidTransitionError` whose `fix` lists the allowed targets and mentions
`--force` (manual override, recorded in the timeline as "(manual override)").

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
Rules: section names from {Summary, Experience, Projects, Education, Skills, Certifications, Awards};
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
  "links": {"linkedin": "…", "github": "…", "portfolio": "…"},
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
---
```
Body sections: `## 概览`, `## 在招岗位` (Dataview query), `## 面试情报`, `## 价值观与 STAR 映射`.

### 2.8 Interview prep `04_Interviews/<YYYY-MM-DD>_<Company>_<Stage>_Prep.md` and briefing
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
    @property company_name -> str               # "[[Tailspin Payments|Tailspin]]" -> "Tailspin Payments"
    def to_frontmatter(self) -> dict[str, Any]  # contract key order (§2.1) + extras; dates stay `date`
class TimelineEntry(BaseModel): day: date; text: str
    def render(self) -> str                      # "- **2026-12-20**：text"
    @classmethod def parse(cls, line: str) -> TimelineEntry | None
class CompanyNote(BaseModel): type="company"; name; domains: list[str]=[]; careers_url: str|None;
    ats: str|None; values_framework: str = "generic"; tags: list[str]=[]   (extra="allow")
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
```

### `vault_io.py`
```python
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
    # "状态 Old → New（note）" (+ "(manual override)" when forced) → history.record_status(...)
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
    def status_history(self, job_id: str) -> list[StatusChange]
    def is_email_processed(self, message_id: str) -> bool
    def mark_email_processed(self, message_id: str, *, thread_id: str | None, job_id: str | None,
                             category: str, processed_at: datetime | None = None) -> None
    def stats(self) -> dict[str, int]
# v2 tables: jobs_seen(url_hash PK, fingerprint IDX, company, title, location, url, source, first_seen,
#            job_id, applied_at) · status_history(id PK, job_id IDX, from_status, to_status, note, source, at)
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
- Sheet "漏斗统计": counts per status (all 9, zero rows included), stage conversion rates, a bar chart.
- Atomic write; Excel is never read back.

### CLI (Stage 2)
`landed vault validate` (exit 4 on errors) · `landed vault list [--status S] [--tier T]` ·
`landed vault show <ref>` · `landed vault new-job --company C --role R [--url --location --source --tier --score --jd-file --date]` ·
`landed vault set-status <ref> <status> [--note] [--date] [--force]` · `landed export excel [--out PATH]`.
