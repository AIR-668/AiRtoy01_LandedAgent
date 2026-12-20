"""Scrape, normalise, filter and dedupe job postings (INTERFACES §5, python-jobspy 1.5.0).

API facts used here were checked against the installed source (``jobspy/__init__.py``,
``jobspy/model.py``; see also LIBRARY_APIS §1):

* ``scrape_jobs(site_name=[...], search_term, location, is_remote, results_wanted, hours_old,
  country_indeed, description_format, fetch_description, verbose, proxies)`` returns a pandas
  DataFrame whose columns are ``JobPost.model_fields``. Site failures **do not raise**: they land in
  ``df.attrs["errors"]`` (``{site: str}``) and ``df.attrs["warnings"]`` (``{site: [str]}``); only
  invalid arguments raise ``ValueError("Invalid <name>: ...")``.
* Missing values are ``NaN`` (also in string columns, pandas ≥ 3 ``StringDtype``), so every field
  goes through a NaN-safe reader here.
* Annual factors are jobspy's own (``model.annual_factor``): hourly 2080, daily 260, weekly 52,
  monthly 12. We annualise ourselves (``enforce_annual_salary`` stays off) so the posted interval
  is kept in :attr:`RawJob.salary_interval`.

Scraping guard rails: one call per (keyword, location, site); a per-site minimum interval between
calls; a retry with backoff when a call returns nothing but an error; a site that fails twice in a
row is skipped for the rest of the run; one failing site never stops the others. ``sleep`` and
``clock`` are injectable so tests never wait.

Everything taken from a posting is **untrusted data**: one-line fields are collapsed with
:func:`~landed_agent.schemas.single_line` here, and the JD is cleaned again before it is written to
a note (``scout.clean_jd`` + ``vault_io``).
"""

from __future__ import annotations

import csv
import json
import logging
import math
import re
import time
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, ValidationError, field_validator

from landed_agent import vault_io
from landed_agent.dedup_store import fingerprint, url_hash
from landed_agent.errors import ConfigError, LandedError, SchemaValidationError
from landed_agent.logging_setup import redact
from landed_agent.preferences import JobPreferences
from landed_agent.schemas import clean_company_name, single_line

__all__ = [
    "ANNUAL_FACTORS",
    "JOBSPY_COLUMNS",
    "SOURCE_LABELS",
    "DedupeResult",
    "FilterResult",
    "RawJob",
    "Rejected",
    "ScrapeResult",
    "SeenStore",
    "apply_filters",
    "dedupe",
    "dump_raw_jobs",
    "format_salary",
    "load_fixture",
    "load_raw_jobs",
    "normalize_row",
    "scrape",
]

logger = logging.getLogger(__name__)

#: Column names of the DataFrame returned by ``jobspy.scrape_jobs`` (``JobPost.model_fields``).
JOBSPY_COLUMNS: tuple[str, ...] = (
    "id",
    "site",
    "job_url",
    "job_url_direct",
    "title",
    "company",
    "location",
    "date_posted",
    "job_type",
    "salary_source",
    "interval",
    "min_amount",
    "max_amount",
    "currency",
    "is_remote",
    "job_level",
    "job_function",
    "listing_type",
    "emails",
    "description",
    "company_industry",
    "company_url",
    "company_logo",
    "company_url_direct",
    "company_addresses",
    "company_num_employees",
    "company_revenue",
    "company_description",
    "skills",
    "experience_range",
    "company_rating",
    "company_reviews_count",
    "vacancy_count",
    "work_from_home_type",
)
#: Display names (the job note ``source`` values of INTERFACES §2.1) per jobspy site.
SOURCE_LABELS: dict[str, str] = {
    "linkedin": "LinkedIn",
    "indeed": "Indeed",
    "glassdoor": "Glassdoor",
    "google": "Google",
    "zip_recruiter": "ZipRecruiter",
    "bayt": "Bayt",
    "naukri": "Naukri",
    "bdjobs": "BDJobs",
    "hellowork": "HelloWork",
    "seek": "Seek",
}
#: Multipliers to a yearly amount (identical to ``jobspy.model.annual_factor``).
ANNUAL_FACTORS: dict[str, int] = {
    "yearly": 1,
    "monthly": 12,
    "weekly": 52,
    "daily": 260,
    "hourly": 2080,
}
_INTERVAL_ALIASES = {
    "year": "yearly",
    "annual": "yearly",
    "annually": "yearly",
    "month": "monthly",
    "week": "weekly",
    "day": "daily",
    "hour": "hourly",
}
_INTERVAL_LABELS = {"monthly": "月薪", "weekly": "周薪", "daily": "日薪", "hourly": "时薪"}
#: Below this an amount without an interval is ambiguous (hourly? monthly?) and is dropped.
_MIN_ANNUAL_GUESS = 10_000
_DESCRIPTION_MAX = 50_000
_MESSAGE_MAX = 300
_EPOCH_MS_MIN = 10**11
_REMOTE_WORD = re.compile(r"\b(remote|work from home|wfh)\b", re.IGNORECASE)
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_PROXY_CREDENTIALS = re.compile(r"(?<=//)[^/@\s]+@|\b[^\s/@:]+:[^\s/@]+@(?=[\w.-]+:\d+)")
_REMOTE_LOCATIONS = frozenset({"remote", "anywhere", "remote (us)", "remote, us", "us remote"})

ScrapeFn = Callable[..., Any]
ProgressFn = Callable[[int, int, str], None]


# ── models ──────────────────────────────────────────────────────────────────────────────────


class RawJob(BaseModel):
    """One normalised posting. ``salary_min`` / ``salary_max`` are always **annual** amounts.

    ``salary_interval`` records the interval the posting used (``hourly`` …), so a note can say
    "按时薪折算". ``job_level`` is the site's seniority label when it has one (LinkedIn).
    """

    source: str
    title: str
    company: str
    url: str
    apply_url: str | None = None
    location: str | None = None
    description: str = ""
    date_posted: date | None = None
    is_remote: bool | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    salary_interval: str | None = None
    job_type: str | None = None
    external_id: str | None = None
    job_level: str | None = None

    @field_validator(
        "source",
        "title",
        "company",
        "url",
        "apply_url",
        "location",
        "salary_currency",
        "salary_interval",
        "job_type",
        "external_id",
        "job_level",
        mode="before",
    )
    @classmethod
    def _one_line(cls, value: Any) -> Any:
        return single_line(value) if isinstance(value, str) else value

    @field_validator("title", "company", "url")
    @classmethod
    def _required(cls, value: str) -> str:
        if not value:
            msg = "不能为空"
            raise ValueError(msg)
        return value

    @property
    def key(self) -> str:
        """Stable identity of the posting: :func:`~landed_agent.dedup_store.url_hash` of its URL."""
        return url_hash(self.url)


class Rejected(BaseModel):
    """A job dropped by a filter or by dedupe, with a human-readable (Chinese) reason."""

    job: RawJob
    reason: str
    rule: Literal["company", "keyword", "level", "remote", "salary", "seen", "batch"]


class FilterResult(BaseModel):
    """Output of :func:`apply_filters`."""

    kept: list[RawJob] = Field(default_factory=list)
    rejected: list[Rejected] = Field(default_factory=list)


class DedupeResult(BaseModel):
    """Output of :func:`dedupe` (``duplicates`` carry ``rule`` ``seen`` or ``batch``)."""

    new: list[RawJob] = Field(default_factory=list)
    duplicates: list[Rejected] = Field(default_factory=list)


class ScrapeResult(BaseModel):
    """Output of :func:`scrape`: ``errors`` per site; ``queries`` = searches run.

    ``errors[site]`` is the site's last error message; ``failed_searches[site]`` how many of its
    searches failed (after retries) and ``skipped_searches[site]`` how many the circuit breaker
    skipped. Retries and skipped searches are not counted in ``queries``.
    """

    jobs: list[RawJob] = Field(default_factory=list)
    errors: dict[str, str] = Field(default_factory=dict)
    queries: int = 0
    warnings: list[str] = Field(default_factory=list)
    failed_searches: dict[str, int] = Field(default_factory=dict)
    skipped_searches: dict[str, int] = Field(default_factory=dict)


class SeenStore(Protocol):
    """The read side of :class:`~landed_agent.dedup_store.DedupStore` used by :func:`dedupe`."""

    def is_seen(
        self,
        *,
        url: str | None = None,
        company: str | None = None,
        title: str | None = None,
        location: str = "",
    ) -> bool:
        """True when the URL or the company + title fingerprint is already known."""
        ...


# ── NaN-safe readers ────────────────────────────────────────────────────────────────────────


def _missing(value: Any) -> bool:
    """None, NaN (float or numpy), pandas ``NA`` / ``NaT`` and blank strings are missing."""
    if value is None:
        return True
    if isinstance(value, float):
        return math.isnan(value)
    if type(value).__name__ in {"NAType", "NaTType"}:
        return True
    return isinstance(value, str) and not value.strip()


def _scalar(value: Any) -> Any:
    """numpy scalars → Python scalars (``np.bool_`` is not a ``bool``)."""
    item = getattr(value, "item", None)
    if callable(item) and not isinstance(value, str | bytes):
        try:
            return item()
        except (TypeError, ValueError):
            return value
    return value


def _text(row: Mapping[str, Any], key: str) -> str | None:
    value = _scalar(row.get(key))
    if _missing(value):
        return None
    return single_line(str(value)) or None


def _number(value: Any) -> float | None:
    value = _scalar(value)
    if _missing(value) or isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.replace(",", "").replace("$", "").strip()
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number) or number <= 0:
        return None
    return number


def _bool(value: Any) -> bool | None:
    value = _scalar(value)
    if _missing(value):
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"true", "yes", "y", "1"}:
        return True
    if text in {"false", "no", "n", "0"}:
        return False
    return None


def _date(value: Any) -> date | None:
    value = _scalar(value)
    if _missing(value):  # before the datetime check: pandas NaT is a datetime subclass
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        if isinstance(value, int | float) and not isinstance(value, bool):
            seconds = value / 1000 if value >= _EPOCH_MS_MIN else value  # pandas to_json: epoch ms
            return datetime.fromtimestamp(seconds, UTC).date()
        return date.fromisoformat(str(value).strip()[:10])
    except (OverflowError, OSError, ValueError):
        return None


def _http_url(value: str | None) -> str | None:
    if not value:
        return None
    parts = urlsplit(value.strip())
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return None
    return value.strip()


def _interval(value: str | None) -> str | None:
    if not value:
        return None
    name = value.strip().lower()
    return _INTERVAL_ALIASES.get(name, name)


def _annual(
    interval: str | None, low: float | None, high: float | None
) -> tuple[float | None, float | None]:
    if low is not None and high is not None and low > high:
        low, high = high, low
    factor = ANNUAL_FACTORS.get(interval or "")
    if factor is None:
        present = [v for v in (low, high) if v is not None]
        if not present or min(present) < _MIN_ANNUAL_GUESS:
            return None, None  # no interval and too small to be a yearly amount: ambiguous
        factor = 1
    return (
        None if low is None else round(low * factor, 2),
        None if high is None else round(high * factor, 2),
    )


def _description(value: Any) -> str:
    value = _scalar(value)
    if _missing(value):
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    return _CONTROL.sub(" ", text).strip()[:_DESCRIPTION_MAX]


def normalize_row(row: Mapping[str, Any], *, source: str | None = None) -> RawJob | None:
    """Turn one jobspy row (a DataFrame record) into a :class:`RawJob`; None when unusable.

    NaN-safe for every column. A row without a title, a company or an ``http(s)`` job URL is
    dropped. Salaries are annualised with jobspy's factors; an amount without an interval is kept
    only when it can only be yearly (≥ 10,000). ``source`` is the fallback site name.
    """
    title = _text(row, "title")
    company = _text(row, "company")
    url = _http_url(_text(row, "job_url"))
    if not (title and company and url):
        return None
    site = (_text(row, "site") or source or "").lower()
    location = _text(row, "location")
    interval = _interval(_text(row, "interval"))
    low, high = _annual(interval, _number(row.get("min_amount")), _number(row.get("max_amount")))
    is_remote = _bool(row.get("is_remote"))
    if is_remote is None and _REMOTE_WORD.search(f"{title} {location or ''}"):
        is_remote = True
    currency = _text(row, "currency")
    try:
        return RawJob(
            source=SOURCE_LABELS.get(site, site.replace("_", " ").title() or "Unknown"),
            title=title,
            company=company,
            url=url,
            apply_url=_http_url(_text(row, "job_url_direct")),
            location=location,
            description=_description(row.get("description")),
            date_posted=_date(row.get("date_posted")),
            is_remote=is_remote,
            salary_min=low,
            salary_max=high,
            salary_currency=currency.upper() if currency and (low or high) else None,
            salary_interval=interval if (low or high) else None,
            job_type=_text(row, "job_type"),
            external_id=_text(row, "id"),
            job_level=_text(row, "job_level"),
        )
    except ValidationError:  # pragma: no cover - required fields were checked above
        return None


def _half_up(value: float) -> int:
    return math.floor(value + 0.5)


def _money(amount: float, currency: str | None, *, symbol: bool = True) -> str:
    """``$185k`` / ``$950`` (DESIGN_SYSTEM §7.6): whole thousands, rounded half-up."""
    prefix = ("$" if currency in (None, "USD") else f"{currency} ") if symbol else ""
    if amount < 1000:
        return f"{prefix}{_half_up(amount):,}"
    return f"{prefix}{_half_up(amount / 1000):,}k"


def format_salary(job: RawJob) -> str | None:
    """Annual pay, DESIGN_SYSTEM §7.6: ``$185k–$240k``, ``$150k 起``, ``最高 $200k``.

    ``≈`` marks amounts converted from hourly / daily / weekly / monthly pay
    (``≈$177k–$208k``); other currencies keep their code once (``CAD 120k–150k``). None when the
    posting has no salary.
    """
    low, high, currency = job.salary_min, job.salary_max, job.salary_currency
    if low is None and high is None:
        return None
    usd = currency in (None, "USD")
    if low is not None and high is not None and _money(low, currency) != _money(high, currency):
        text = f"{_money(low, currency)}–{_money(high, currency, symbol=usd)}"
    elif low is not None:
        text = _money(low, currency) if high is not None else f"{_money(low, currency)} 起"
    else:
        text = f"最高 {_money(high or 0.0, currency)}"
    return f"≈{text}" if job.salary_interval in _INTERVAL_LABELS else text


# ── scraping ────────────────────────────────────────────────────────────────────────────────


def _safe_message(text: str) -> str:
    """One line, secrets / e-mails redacted, proxy credentials removed, capped."""
    text = _PROXY_CREDENTIALS.sub("***@", redact(single_line(text)))
    return text[: _MESSAGE_MAX - 1] + "…" if len(text) > _MESSAGE_MAX else text


def _default_scrape_fn() -> ScrapeFn:
    try:
        from jobspy import scrape_jobs  # noqa: PLC0415 - optional `scout` extra
    except ImportError as exc:  # pragma: no cover - the dev environment has the extra
        raise ConfigError(
            "没有安装可选组件 scout（岗位抓取），无法抓取岗位。",
            why="只运行 `uv sync` 时不会装上它，`scripts/setup.sh` 会装全部可选组件。",
            fix="运行 `uv sync --extra scout`（或 `uv sync --all-extras`），"
            "再用 `landed scout run --dry-run` 预览一次（不写笔记）。",
            code="missing_dependency",
            title="缺少岗位抓取组件",
        ) from exc
    fn: ScrapeFn = scrape_jobs
    return fn


def _records(frame: Any) -> tuple[list[Mapping[str, Any]], dict[str, str], list[str]]:
    """Rows, per-site errors and warnings of a jobspy DataFrame (or of a list of row dicts)."""
    attrs = getattr(frame, "attrs", None)
    attrs = dict(attrs) if isinstance(attrs, Mapping) else {}  # read before any pandas op
    if hasattr(frame, "to_dict"):
        rows = frame.to_dict(orient="records")
    elif isinstance(frame, Iterable):
        rows = list(frame)
    else:
        rows = []
    errors = attrs.get("errors") or {}
    warnings_by_site = attrs.get("warnings") or {}
    warnings: list[str] = []
    if isinstance(warnings_by_site, Mapping):
        for site, items in warnings_by_site.items():
            for item in items if isinstance(items, list | tuple) else [items]:
                warnings.append(f"{site}：{_safe_message(str(item))}")
    clean_errors = (
        {str(k): _safe_message(str(v)) for k, v in errors.items() if v}
        if isinstance(errors, Mapping)
        else {}
    )
    return [r for r in rows if isinstance(r, Mapping)], clean_errors, warnings


class _Query(BaseModel):
    keyword: str
    location: str | None
    remote: bool
    site: str

    @property
    def label(self) -> str:
        where = "远程" if self.remote else (self.location or "不限城市")
        return f"{SOURCE_LABELS.get(self.site, self.site)} · {self.keyword} · {where}"


def _plan(prefs: JobPreferences, warnings: list[str]) -> list[_Query]:
    search = prefs.search
    locations: list[str | None] = list(search.locations) or [None]
    queries: list[_Query] = []
    skipped_remote = False
    for keyword in search.keywords:
        for location in locations:
            remote = bool(location) and str(location).strip().lower() in _REMOTE_LOCATIONS
            if remote and not search.remote_ok:
                skipped_remote = True
                continue
            for site in search.sites:
                queries.append(
                    _Query(
                        keyword=keyword,
                        location=None if remote else location,
                        remote=remote,
                        site=site,
                    )
                )
    if skipped_remote:
        warnings.append("`remote_ok: false`，已跳过地点 Remote 的搜索。")
    return queries


class _RateLimiter:
    """At least ``interval`` seconds between two calls to the same site."""

    def __init__(
        self, interval: float, sleep: Callable[[float], None], clock: Callable[[], float]
    ) -> None:
        self.interval = max(0.0, interval)
        self.sleep = sleep
        self.clock = clock
        self.last: dict[str, float] = {}

    def wait(self, site: str) -> None:
        previous = self.last.get(site)
        if previous is not None:
            remaining = previous + self.interval - self.clock()
            if remaining > 0:
                self.sleep(remaining)
        self.last[site] = self.clock()


def _invalid_args(exc: ValueError) -> ConfigError:
    return ConfigError(
        "求职偏好里的搜索参数无效，没有开始抓取。",
        why=f"岗位抓取组件不接受这些参数：{_safe_message(str(exc))}",
        fix="检查 `Job_Preferences.md` 的 `search.country_indeed`、`hours_old`、`sites`，"
        "然后运行 `landed scout run --dry-run`。",
        title="搜索参数无效",
    )


class _SiteRunner:
    """Runs the planned queries: rate limit, retry with backoff, per-site circuit breaker."""

    def __init__(
        self,
        fn: ScrapeFn,
        *,
        limiter: _RateLimiter,
        retries: int,
        backoff_s: float,
        max_site_failures: int,
    ) -> None:
        self.fn = fn
        self.limiter = limiter
        self.retries = max(0, retries)
        self.backoff_s = max(backoff_s, 0.5)
        self.max_site_failures = max(1, max_site_failures)
        self.calls = 0
        self.searches = 0
        self.errors: dict[str, str] = {}
        self.warnings: list[str] = []
        self.failed: dict[str, int] = {}
        self._consecutive: dict[str, int] = {}
        self.skipped: dict[str, int] = {}

    def blocked(self, site: str) -> bool:
        """True once ``site`` failed ``max_site_failures`` calls in a row (and count the skip)."""
        if self._consecutive.get(site, 0) < self.max_site_failures:
            return False
        self.skipped[site] = self.skipped.get(site, 0) + 1
        return True

    def _attempt(
        self, site: str, kwargs: Mapping[str, Any]
    ) -> tuple[list[Mapping[str, Any]], str | None]:
        self.limiter.wait(site)
        self.calls += 1
        try:
            frame = self.fn(**kwargs)
        except ValueError as exc:
            if str(exc).startswith("Invalid "):  # jobspy's argument validation
                raise _invalid_args(exc) from None
            return [], _safe_message(f"{type(exc).__name__}: {exc}")
        except Exception as exc:  # one site's crash must not stop the run
            return [], _safe_message(f"{type(exc).__name__}: {exc}")
        rows, site_errors, site_warnings = _records(frame)
        self.warnings.extend(w for w in site_warnings if w not in self.warnings)
        return rows, site_errors.get(site) or next(iter(site_errors.values()), None)

    def run(self, query: _Query, kwargs: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        """One query with retries; failures are recorded per site, never raised."""
        rows: list[Mapping[str, Any]] = []
        error: str | None = None
        self.searches += 1
        for attempt in range(self.retries + 1):
            rows, error = self._attempt(query.site, kwargs)
            if rows or error is None:
                break
            if attempt < self.retries:
                self.limiter.sleep(self.backoff_s * 2 ** (attempt + 1))
        site = query.site
        if error is not None:
            self.failed[site] = self.failed.get(site, 0) + 1
            count = self.failed[site]
            self.errors[site] = error
            # INFO, not WARNING: the CLI explains failures itself; console logs need --verbose.
            logger.info("Scrape failed for %s (%d): %s", site, count, error)
        if rows:
            self._consecutive[site] = 0
        elif error is not None:
            self._consecutive[site] = self._consecutive.get(site, 0) + 1
        return rows


def _query_kwargs(query: _Query, prefs: JobPreferences, per_call: int) -> dict[str, Any]:
    """Keyword arguments of one ``jobspy.scrape_jobs`` call (names checked against 1.5.0)."""
    return {
        "site_name": [query.site],
        "search_term": query.keyword,
        "location": query.location,
        "is_remote": query.remote,
        "results_wanted": per_call,
        "hours_old": prefs.search.hours_old,
        "country_indeed": prefs.search.country_indeed,
        "description_format": "markdown",
        "fetch_description": True,
        "verbose": 0,
        "proxies": list(prefs.search.proxies) or None,
    }


def scrape(
    prefs: JobPreferences,
    *,
    limit: int | None = None,
    scrape_fn: ScrapeFn | None = None,
    min_interval_s: float = 2.0,
    retries: int = 1,
    max_site_failures: int = 2,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    on_progress: ProgressFn | None = None,
) -> ScrapeResult:
    """Scrape every (keyword, location, site) of ``prefs`` with python-jobspy.

    Args:
        prefs: Parsed job preferences.
        limit: Stop after this many postings (also caps ``results_wanted`` per call).
        scrape_fn: Injected ``scrape_jobs`` (tests pass fakes); defaults to ``jobspy.scrape_jobs``.
        min_interval_s: Minimum seconds between two calls to the same site.
        retries: Extra attempts when a call returns no rows and an error (backoff ×2).
        max_site_failures: After this many failed calls in a row a site is skipped.
        sleep, clock: Injectable time functions (tests never sleep).
        on_progress: ``(done, total, label)`` callback before each call.

    Returns:
        :class:`ScrapeResult`; failing sites are in ``errors`` and never stop the others.

    Raises:
        ConfigError: python-jobspy is missing or rejected the arguments (``Invalid …``).
    """
    fn = scrape_fn or _default_scrape_fn()
    warnings: list[str] = []
    queries = _plan(prefs, warnings)
    runner = _SiteRunner(
        fn,
        limiter=_RateLimiter(min_interval_s, sleep, clock),
        retries=retries,
        backoff_s=min_interval_s,
        max_site_failures=max_site_failures,
    )
    per_call = prefs.search.results_per_search
    if limit is not None:
        per_call = max(1, min(per_call, limit))
    jobs: list[RawJob] = []
    dropped = 0
    for index, query in enumerate(queries):
        if limit is not None and len(jobs) >= limit:
            break
        if runner.blocked(query.site):
            continue
        if on_progress is not None:
            on_progress(index, len(queries), query.label)
        for row in runner.run(query, _query_kwargs(query, prefs, per_call)):
            job = normalize_row(row, source=query.site)
            if job is None:
                dropped += 1
            else:
                jobs.append(job)
    if on_progress is not None:
        on_progress(len(queries), len(queries), "完成")
    warnings.extend(runner.warnings)
    if dropped:
        warnings.append(f"{dropped} 条结果缺少标题、公司或有效链接，已跳过。")
    if limit is not None:
        jobs = jobs[:limit]
    return ScrapeResult(
        jobs=jobs,
        errors=runner.errors,
        queries=runner.searches,
        warnings=warnings,
        failed_searches=dict(runner.failed),
        skipped_searches=dict(runner.skipped),
    )


# ── filters ─────────────────────────────────────────────────────────────────────────────────

_NON_WORD = re.compile(r"[^\w]+")


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(_NON_WORD.sub(" ", text).split())


def _phrase(term: str, *, suffixes: str = "") -> re.Pattern[str]:
    """Whole-word, case-insensitive match; spaces and hyphens in ``term`` are interchangeable."""
    words = [re.escape(word) for word in re.split(r"[\s\-]+", term.strip()) if word]
    body = r"[\s\-]+".join(words)
    return re.compile(rf"(?<!\w){body}{suffixes}(?!\w)", re.IGNORECASE)


def _salary_floor_reason(job: RawJob, floor: int | None) -> str | None:
    if not floor or job.salary_max is None or job.salary_currency not in (None, "USD"):
        return None
    if job.salary_max >= floor:
        return None
    return f"薪资上限 {_money(job.salary_max, None)}（年薪）低于底线 {_money(float(floor), None)}"


def apply_filters(jobs: Sequence[RawJob], prefs: JobPreferences) -> FilterResult:
    """Drop blacklisted companies / keywords, excluded levels, unwanted remote jobs and pay below
    the floor; every rejection carries a reason. Jobs without a posted salary are never dropped
    for pay (the salary score covers them). A company name with nothing usable left for a note
    file name (e.g. ``???``) is rejected too: such a job could never be filed, only re-scored.
    """
    filters = prefs.filters
    companies = [(name, _norm(name)) for name in filters.blacklist_companies if _norm(name)]
    keywords = [(word, _phrase(word)) for word in filters.blacklist_keywords]
    levels = [
        (level, _phrase(level, suffixes="(?:s|ship|ships)?")) for level in filters.exclude_levels
    ]
    result = FilterResult()
    for job in jobs:
        reason: str | None = None
        rule: Literal["company", "keyword", "level", "remote", "salary"] = "company"
        company = f" {_norm(job.company)} "
        haystack = f"{job.title}\n{job.company}\n{job.description}"
        level_text = " | ".join(t for t in (job.title, job.job_level, job.job_type) if t)
        if not clean_company_name(job.company.replace("`", "")):
            reason, rule = f"公司名无法识别（“{job.company[:40]}”）", "company"
        elif hit := next((name for name, norm in companies if f" {norm} " in company), None):
            reason, rule = f"公司在黑名单中（{hit}）", "company"
        elif hit := next((word for word, rx in keywords if rx.search(haystack)), None):
            reason, rule = f"命中黑名单关键词「{hit}」", "keyword"
        elif hit := next((level for level, rx in levels if rx.search(level_text)), None):
            reason, rule = f"职级不符（{hit}）", "level"
        elif job.is_remote and not prefs.search.remote_ok:
            reason, rule = "远程岗位，但 `remote_ok: false`", "remote"
        elif salary := _salary_floor_reason(job, filters.min_salary_usd):
            reason, rule = salary, "salary"
        if reason is None:
            result.kept.append(job)
        else:
            result.rejected.append(Rejected(job=job, reason=reason, rule=rule))
    return result


def dedupe(jobs: Sequence[RawJob], store: SeenStore | None) -> DedupeResult:
    """Split ``jobs`` into new ones and duplicates — **read-only**: nothing is marked as seen.

    A job is a duplicate when an earlier job of the same batch has the same normalised URL or the
    same company + title fingerprint, or when ``store`` has seen it. The fingerprint leaves the
    location out on purpose: sites format it differently ("Seattle, WA" vs "Seattle, WA, US"), so
    the same posting found on LinkedIn and Indeed collapses. ``store=None`` only dedupes the batch.
    """
    result = DedupeResult()
    keys: set[str] = set()
    prints: set[str] = set()
    for job in jobs:
        key, print_ = job.key, fingerprint(job.company, job.title)
        if key in keys or print_ in prints:
            result.duplicates.append(Rejected(job=job, reason="本次抓取中重复", rule="batch"))
            continue
        keys.add(key)
        prints.add(print_)
        if store is not None and store.is_seen(url=job.url, company=job.company, title=job.title):
            result.duplicates.append(Rejected(job=job, reason="之前已经处理过", rule="seen"))
            continue
        result.new.append(job)
    return result


# ── files ───────────────────────────────────────────────────────────────────────────────────


def _file_error(path: Path, exc: Exception) -> LandedError:
    if isinstance(exc, FileNotFoundError):
        return LandedError(
            f"找不到文件 `{path}`。",
            why="路径可能写错了，或者文件已经被移动。",
            fix="检查路径是否写对；要抓取新岗位，运行 `landed scout run --dry-run` 预览"
            "（搜索条件来自 `Job_Preferences.md`）。",
            code="file_not_found",
            title="找不到文件",
            details={"path": str(path)},
        )
    return SchemaValidationError(
        f"无法解析 `{path.name}`。",
        why=f"{type(exc).__name__}: {_safe_message(str(exc))}",
        fix="确认它是 UTF-8 编码的 JSON（行列表）或带表头的 CSV。",
        title="文件格式不对",
        details={"path": str(path)},
    )


def _read_rows(path: Path) -> list[Any]:
    try:
        text = path.read_text(encoding="utf-8")
        if path.suffix.lower() == ".csv":
            return list(csv.DictReader(text.splitlines()))
        data = json.loads(text)  # NaN / Infinity literals are accepted (pandas-style rows)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, csv.Error) as exc:
        raise _file_error(path, exc) from exc
    if isinstance(data, Mapping):
        data = data.get("rows", data.get("jobs", []))
    if not isinstance(data, list):
        raise _file_error(path, ValueError("expected a list of rows"))
    return data


def load_fixture(path: Path) -> list[RawJob]:
    """Load recorded jobspy rows (JSON list / ``{"rows": [...]}`` or CSV) as :class:`RawJob` s.

    Rows are normalised exactly like live results (:func:`normalize_row`); unusable rows are
    skipped.
    """
    rows = _read_rows(Path(path))
    jobs = [normalize_row(row) for row in rows if isinstance(row, Mapping)]
    return [job for job in jobs if job is not None]


def load_raw_jobs(path: Path) -> list[RawJob]:
    """Load a ``<date>_raw.json`` written by ``scout run`` (or a fixture of jobspy rows).

    Raises:
        SchemaValidationError: an entry is neither a RawJob nor a jobspy row.
    """
    path = Path(path)
    jobs: list[RawJob] = []
    for index, item in enumerate(_read_rows(path)):
        if isinstance(item, Mapping) and "job_url" in item:
            job = normalize_row(item)
            if job is not None:
                jobs.append(job)
            continue
        try:
            jobs.append(RawJob.model_validate(item))
        except ValidationError as exc:
            first = exc.errors(include_url=False)[0]
            field = ".".join(str(p) for p in first.get("loc", ()))
            raise SchemaValidationError(
                f"`{path.name}` 第 {index + 1} 条岗位格式不对（`{field}`：{first.get('msg')}）。",
                why="这里需要 `landed scout run` 写出的 raw 岗位文件"
                "（或岗位抓取组件原样输出的岗位）。",
                fix="重新运行 `landed scout run` 生成 raw 文件，或对照 docs/dev/INTERFACES.md §5。",
                title="岗位文件格式不对",
                details={"path": str(path), "index": index, "field": field},
            ) from None
    return jobs


def dump_raw_jobs(jobs: Sequence[RawJob], path: Path) -> Path:
    """Write ``jobs`` atomically as ``{"type": "landed_scout_raw", "version": 1, "jobs": …}``."""
    payload = {
        "type": "landed_scout_raw",
        "version": 1,
        "jobs": [job.model_dump(mode="json") for job in jobs],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    vault_io.atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return path
