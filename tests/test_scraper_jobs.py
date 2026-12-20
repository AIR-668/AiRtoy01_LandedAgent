"""Tests for landed_agent.scraper_jobs: normalisation, filters, dedupe and scraping (offline)."""

from __future__ import annotations

import itertools
import json
import math
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from landed_agent import scraper_jobs
from landed_agent.dedup_store import DedupStore, url_hash
from landed_agent.errors import ConfigError, LandedError, SchemaValidationError
from landed_agent.preferences import JobPreferences, load_preferences
from landed_agent.scraper_jobs import (
    ANNUAL_FACTORS,
    JOBSPY_COLUMNS,
    RawJob,
    apply_filters,
    dedupe,
    dump_raw_jobs,
    format_salary,
    load_fixture,
    load_raw_jobs,
    normalize_row,
    scrape,
)
from tests.scout_support import FIXTURE, TEMPLATE, FakeJobspy, fixture_doc, fixture_rows

EXAMPLE_PREFS = TEMPLATE / "01_Profile_Base" / "Job_Preferences.example.md"
NAN = float("nan")


@pytest.fixture
def prefs() -> JobPreferences:
    return load_preferences(EXAMPLE_PREFS)


def base_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(JOBSPY_COLUMNS, NAN)
    row.update(
        site="linkedin",
        job_url="https://www.example.com/jobs/1",
        title="Backend Engineer",
        company="Contoso",
    )
    row.update(overrides)
    return row


def job(**overrides: Any) -> RawJob:
    data: dict[str, Any] = {
        "source": "LinkedIn",
        "title": "Backend Engineer",
        "company": "Contoso",
        "url": "https://www.example.com/jobs/1",
    }
    data.update(overrides)
    return RawJob(**data)


# ── fixture / columns ────────────────────────────────────────────────────────────────────────


def test_fixture_mirrors_jobspy_columns() -> None:
    model = pytest.importorskip("jobspy.model")
    assert list(model.JobPost.model_fields) == list(JOBSPY_COLUMNS)
    doc = fixture_doc()
    assert doc["columns"] == list(JOBSPY_COLUMNS)
    assert all(list(row) == list(JOBSPY_COLUMNS) for row in doc["rows"])
    assert any(isinstance(v, float) and math.isnan(v) for row in doc["rows"] for v in row.values())


def test_annual_factors_match_jobspy() -> None:
    model = pytest.importorskip("jobspy.model")
    assert model.annual_factor == ANNUAL_FACTORS


def test_load_fixture_normalises_every_usable_row() -> None:
    jobs = load_fixture(FIXTURE)
    assert len(jobs) == len(fixture_rows()) - 1  # the row without a company is dropped
    contoso = jobs[0]
    assert contoso.source == "LinkedIn" and contoso.company == "Contoso Payments"
    assert contoso.apply_url == "https://jobs.example.com/contoso/1001/apply"
    assert contoso.salary_min == 180000 and contoso.salary_interval == "yearly"
    assert contoso.date_posted == date(2026, 12, 18) and contoso.is_remote is False
    fabrikam = next(j for j in jobs if j.source == "Google")
    assert fabrikam.location is None and fabrikam.is_remote is True
    assert fabrikam.date_posted == date(2026, 12, 17)  # epoch milliseconds
    assert fabrikam.salary_min == 85 * 2080 and fabrikam.salary_max == 100 * 2080
    northwind = next(j for j in jobs if j.company == "Northwind Traders")
    assert northwind.salary_min == 14000 * 12 and northwind.salary_interval == "monthly"
    proseware = next(j for j in jobs if j.company == "Proseware")
    assert proseware.source == "ZipRecruiter"
    assert proseware.salary_interval is None and proseware.salary_max == 190000
    assert proseware.is_remote is False and proseware.date_posted == date(2026, 12, 18)


# ── normalize_row ────────────────────────────────────────────────────────────────────────────


def test_normalize_row_is_nan_safe() -> None:
    result = normalize_row(base_row())
    assert result is not None
    assert result.location is None and result.description == ""
    assert result.salary_min is None and result.salary_currency is None
    assert result.salary_interval is None and result.is_remote is None
    assert result.date_posted is None and result.external_id is None


def test_normalize_row_handles_pandas_and_numpy_values() -> None:
    np = pytest.importorskip("numpy")
    pd = pytest.importorskip("pandas")
    row = base_row(
        location=pd.NA,
        is_remote=np.bool_(True),
        min_amount=np.float64(50.0),
        max_amount=np.float64("nan"),
        interval="hourly",
        date_posted=pd.NaT,
        description=np.nan,
    )
    result = normalize_row(row)
    assert result is not None
    assert result.location is None and result.is_remote is True
    assert result.salary_min == 104000 and result.salary_max is None
    assert result.date_posted is None and result.description == ""
    stamp = normalize_row(base_row(date_posted=pd.Timestamp("2026-12-01 10:00")))
    assert stamp is not None and stamp.date_posted == date(2026, 12, 1)


@pytest.mark.parametrize(
    ("interval", "low", "high", "expected"),
    [
        ("hourly", 50, 60, (104000, 124800)),
        ("daily", 500, None, (130000, None)),
        ("weekly", 3000, 3500, (156000, 182000)),
        ("monthly", 12000, 15000, (144000, 180000)),
        ("yearly", 150000, 120000, (120000, 150000)),  # swapped
        ("Hour", 50, 50, (104000, 104000)),  # alias + case
        (None, 150000, 180000, (150000, 180000)),  # no interval but clearly annual
        (None, 45, 60, (None, None)),  # ambiguous → dropped
        ("fortnightly", 4000, 5000, (None, None)),  # unknown and small → dropped
        ("yearly", "150,000", "$190,000", (150000, 190000)),  # text amounts
        ("yearly", 0, -5, (None, None)),
        ("yearly", True, None, (None, None)),
    ],
)
def test_salary_is_annualised(interval: Any, low: Any, high: Any, expected: Any) -> None:
    result = normalize_row(
        base_row(interval=interval, min_amount=low, max_amount=high, currency="usd")
    )
    assert result is not None
    assert (result.salary_min, result.salary_max) == expected
    if expected != (None, None):
        assert result.salary_currency == "USD"


def test_rows_without_required_fields_or_http_url_are_dropped() -> None:
    assert normalize_row(base_row(title=NAN)) is None
    assert normalize_row(base_row(company="   ")) is None
    assert normalize_row(base_row(job_url="not a url")) is None
    assert normalize_row(base_row(job_url="https://")) is None
    kept = normalize_row(base_row(job_url_direct="ftp://example.com/x"))
    assert kept is not None and kept.apply_url is None


def test_text_fields_are_one_line_and_remote_is_inferred() -> None:
    result = normalize_row(
        base_row(
            title="Backend Engineer\n## 时间线",
            location="Remote - US",
            is_remote="maybe",
            description="line 1\r\nline 2\x00",
            site="seek",
        )
    )
    assert result is not None
    assert result.title == "Backend Engineer ## 时间线"
    assert result.is_remote is True  # "Remote" in the location
    assert result.description == "line 1\nline 2"
    assert result.source == "Seek"
    unknown = normalize_row(base_row(site=NAN), source="my_board")
    assert unknown is not None and unknown.source == "My Board"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-12-18", date(2026, 12, 18)),
        ("2026-12-18T09:30:00", date(2026, 12, 18)),
        (datetime(2026, 12, 18, 23, 0, tzinfo=UTC), date(2026, 12, 18)),
        (date(2026, 12, 18), date(2026, 12, 18)),
        (int(datetime(2026, 12, 17, tzinfo=UTC).timestamp() * 1000), date(2026, 12, 17)),
        (int(datetime(2026, 12, 17, tzinfo=UTC).timestamp()), date(2026, 12, 17)),
        ("yesterday", None),
        (10**30, None),
    ],
)
def test_dates(value: Any, expected: date | None) -> None:
    result = normalize_row(base_row(date_posted=value))
    assert result is not None and result.date_posted == expected


@pytest.mark.parametrize(
    ("value", "expected"), [(1, True), (0.0, False), ("YES", True), ("no", False), ("?", None)]
)
def test_booleans(value: Any, expected: bool | None) -> None:
    result = normalize_row(base_row(is_remote=value, location="Seattle"))
    assert result is not None and result.is_remote is expected


def test_raw_job_rejects_blank_required_fields() -> None:
    with pytest.raises(ValueError, match="不能为空"):
        job(title="  ")
    assert job().key == url_hash("https://www.example.com/jobs/1")


# ── format_salary ────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"salary_min": 185000, "salary_max": 240000}, "$185k–$240k"),
        ({"salary_min": 150000}, "$150k 起"),
        ({"salary_max": 200000}, "最高 $200k"),
        ({"salary_min": 150000, "salary_max": 150000}, "$150k"),
        ({"salary_min": 176800, "salary_max": 208000, "salary_interval": "hourly"},
         "≈$177k–$208k"),
        ({"salary_min": 168000, "salary_interval": "monthly"}, "≈$168k 起"),
        ({"salary_min": 176500, "salary_max": 200000}, "$177k–$200k"),  # half-up
        ({"salary_min": 150400, "salary_max": 150200}, "$150k"),
        ({"salary_min": 120000, "salary_max": 150000, "salary_currency": "CAD"},
         "CAD 120k–150k"),
        ({"salary_min": 800, "salary_max": 900}, "$800–$900"),
        ({}, None),
    ],
)  # fmt: skip
def test_format_salary(fields: dict[str, Any], expected: str | None) -> None:
    assert format_salary(job(**fields)) == expected


# ── filters ──────────────────────────────────────────────────────────────────────────────────


def test_filters_on_the_fixture_give_reasons(prefs: JobPreferences) -> None:
    result = apply_filters(load_fixture(FIXTURE), prefs)
    reasons = {r.job.company: (r.rule, r.reason) for r in result.rejected}
    assert reasons == {
        "Initech Staffing": ("company", "公司在黑名单中（Initech Staffing）"),
        "Litware Cloud": ("level", "职级不符（intern）"),
        "Adatum Health": ("salary", "薪资上限 $140k（年薪）低于底线 $150k"),
        "Woodgrove Bank": ("level", "职级不符（principal）"),
        "Wide World Importers": ("keyword", "命中黑名单关键词「contract-to-hire」"),
    }
    assert len(result.kept) == 7


def test_filter_matching_rules(prefs: JobPreferences) -> None:
    jobs = [
        job(company="INITECH STAFFING, Inc."),  # normalised company name
        job(description="We hire C2C."),
        job(title="Internal Tools Engineer"),  # "internal" is not "intern"
        job(title="Backend Engineer", job_level="Internship"),
        job(title="Director of Engineering"),
        job(salary_min=100000),  # only a minimum: the maximum may be higher
        job(salary_max=90000, salary_currency="CAD"),  # not USD: not comparable
        job(salary_max=140000),
        job(is_remote=True),
    ]
    result = apply_filters(jobs, prefs)
    rules = [r.rule for r in result.rejected]
    assert rules == ["company", "keyword", "level", "level", "salary"]
    assert [j.title for j in result.kept] == ["Internal Tools Engineer"] + ["Backend Engineer"] * 3
    no_remote = prefs.model_copy(
        update={"search": prefs.search.model_copy(update={"remote_ok": False})}
    )
    remote = apply_filters([job(is_remote=True)], no_remote)
    assert remote.rejected[0].rule == "remote"


# ── dedupe ───────────────────────────────────────────────────────────────────────────────────


def test_dedupe_batch_tracking_params_and_fingerprint(prefs: JobPreferences) -> None:
    kept = apply_filters(load_fixture(FIXTURE), prefs).kept
    contoso = [j for j in kept if j.company.startswith("Contoso")]
    assert contoso[0].key == contoso[1].key  # tracking params, host case, fragment, slash
    result = dedupe(kept, None)
    assert [d.job.company for d in result.duplicates] == ["Contoso Payments Inc.", "Fabrikam Cloud"]
    assert all(d.rule == "batch" for d in result.duplicates)
    assert [j.company for j in result.new] == [
        "Contoso Payments",
        "Fabrikam Cloud",
        "Northwind Traders",
        "Tailspin Toys",
        "Proseware",
    ]


def test_dedupe_against_the_store_is_read_only(tmp_path: Path) -> None:
    jobs = [job(), job(url="https://www.example.com/jobs/2", title="SRE")]
    with DedupStore(tmp_path / "landed.db") as store:
        store.mark_seen(url=jobs[0].url, company="Contoso", title="Backend Engineer", source="x")
        before = store.stats()
        result = dedupe(jobs, store)
        assert store.stats() == before  # nothing was marked
    assert [d.rule for d in result.duplicates] == ["seen"]
    assert [j.title for j in result.new] == ["SRE"]


# ── scrape ───────────────────────────────────────────────────────────────────────────────────


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def run_scrape(prefs: JobPreferences, fake: Any, **kwargs: Any) -> tuple[Any, FakeClock]:
    clock = FakeClock()
    result = scrape(prefs, scrape_fn=fake, sleep=clock.sleep, clock=clock, **kwargs)
    return result, clock


def test_scrape_one_call_per_keyword_location_site(prefs: JobPreferences) -> None:
    fake = FakeJobspy(warnings={"linkedin": ["is_remote isn't supported, ignoring it"]})
    progress: list[tuple[int, int, str]] = []
    result, _ = run_scrape(prefs, fake, on_progress=lambda *a: progress.append(a))
    assert result.queries == len(fake.calls) == 3 * 2 * 3
    first, remote = fake.calls[0], fake.calls[3]
    assert first == {
        "site_name": ["linkedin"],
        "search_term": "backend engineer",
        "location": "Seattle, WA",
        "is_remote": False,
        "results_wanted": 25,
        "hours_old": 72,
        "country_indeed": "USA",
        "description_format": "markdown",
        "fetch_description": True,
        "verbose": 0,
        "proxies": None,
    }
    assert remote["location"] is None and remote["is_remote"] is True
    assert result.errors == {}
    assert "linkedin：is_remote isn't supported, ignoring it" in result.warnings
    assert progress[0] == (0, 18, "LinkedIn · backend engineer · Seattle, WA")
    assert progress[3][2] == "LinkedIn · backend engineer · 远程"
    assert progress[-1] == (18, 18, "完成")
    # every query returns the site's rows; the nameless row is dropped (and counted)
    rows = [r for r in fixture_rows() if r["site"] in {"linkedin", "indeed", "google"}]
    usable = [r for r in rows if normalize_row(r) is not None]
    assert len(usable) == len(rows) - 1
    assert len(result.jobs) == 6 * len(usable)
    assert "6 条结果缺少标题、公司或有效链接，已跳过。" in result.warnings


def test_rate_limit_spaces_calls_to_the_same_site(prefs: JobPreferences) -> None:
    fake = FakeJobspy()
    one_site = prefs.model_copy(
        update={"search": prefs.search.model_copy(update={"sites": ["indeed"]})}
    )
    result, clock = run_scrape(one_site, fake, min_interval_s=2.0)
    assert result.queries == 6
    assert clock.sleeps == [2.0] * 5  # the clock never moved by itself: wait the full interval

    clock_two = FakeClock()
    calls: dict[str, list[float]] = {}
    inner = FakeJobspy()

    def timed(**kwargs: Any) -> Any:
        calls.setdefault(kwargs["site_name"][0], []).append(clock_two.now)
        return inner(**kwargs)

    scrape(prefs, scrape_fn=timed, sleep=clock_two.sleep, clock=clock_two, min_interval_s=3.0)
    assert set(calls) == {"linkedin", "indeed", "google"}
    for times in calls.values():
        assert len(times) == 6
        assert all(b - a >= 3.0 for a, b in itertools.pairwise(times))
    # sites are interleaved, so one wait covers the other two sites: 5 rounds × 3 s, not 15 waits
    assert clock_two.sleeps == [3.0] * 5


def test_slow_calls_need_no_extra_wait(prefs: JobPreferences) -> None:
    clock = FakeClock()
    inner = FakeJobspy(rows=[])

    def slow(**kwargs: Any) -> Any:
        clock.now += 5.0  # the request itself took longer than the interval
        return inner(**kwargs)

    scrape(prefs, scrape_fn=slow, sleep=clock.sleep, clock=clock, min_interval_s=2.0)
    assert clock.sleeps == []


def test_failing_site_does_not_stop_the_others(prefs: JobPreferences) -> None:
    fake = FakeJobspy(
        fail={"linkedin": "429 Client Error: Too Many Requests"},
        raise_for={
            "google": ConnectionError("proxy http://user:secret@proxy.example:8080 refused")
        },
    )
    result, clock = run_scrape(prefs, fake)
    assert result.errors["linkedin"] == "429 Client Error: Too Many Requests"
    assert result.failed_searches == {"linkedin": 2, "google": 2}
    assert result.skipped_searches == {"linkedin": 4, "google": 4}
    assert result.errors["google"].startswith("ConnectionError:")
    assert "secret" not in result.errors["google"]
    sites = [call["site_name"][0] for call in fake.calls]
    # 2 failed queries × (1 + 1 retry) per bad site, then the circuit breaker skips the rest
    assert sites.count("linkedin") == 4 and sites.count("google") == 4
    assert sites.count("indeed") == 6
    assert {j.source for j in result.jobs} == {"Indeed"}
    assert not any("连续失败" in w for w in result.warnings)  # merged into the site's error
    assert 4.0 in clock.sleeps  # retry backoff (2 s × 2), never a real sleep


def test_partial_rows_with_an_error_are_kept(prefs: JobPreferences) -> None:
    rows = fixture_rows()

    def flaky(**kwargs: Any) -> Any:
        frame = FakeJobspy(rows)(**kwargs)
        frame.attrs["errors"] = {kwargs["site_name"][0]: "page 2 failed"}
        return frame

    result, _ = run_scrape(prefs, flaky, limit=3)
    assert len(result.jobs) == 3 and result.errors["linkedin"] == "page 2 failed"


def test_limit_caps_results_and_stops_early(prefs: JobPreferences) -> None:
    fake = FakeJobspy()
    result, _ = run_scrape(prefs, fake, limit=5)
    assert len(result.jobs) == 5
    assert fake.calls[0]["results_wanted"] == 5
    assert len(fake.calls) == 1  # LinkedIn's first query already returned 6 rows


def test_invalid_arguments_are_a_config_error(prefs: JobPreferences) -> None:
    def invalid(**_: Any) -> Any:
        raise ValueError("Invalid country_indeed: 'Narnia'. Input should be ...")

    with pytest.raises(ConfigError) as info:
        run_scrape(prefs, invalid)
    assert "Narnia" in info.value.why

    def parse_bug(**_: Any) -> Any:
        raise ValueError("no title")

    result, _ = run_scrape(prefs, parse_bug)
    assert result.errors["indeed"].startswith("ValueError: no title")


def test_remote_location_skipped_when_remote_not_ok(prefs: JobPreferences) -> None:
    search = prefs.search.model_copy(
        update={"remote_ok": False, "locations": [], "proxies": ["user:pw@example.com:8080"]}
    )
    fake = FakeJobspy(rows=[])
    result, _ = run_scrape(prefs.model_copy(update={"search": search}), fake)
    assert len(fake.calls) == 3 * 3 and fake.calls[0]["location"] is None
    assert fake.calls[0]["proxies"] == ["user:pw@example.com:8080"]
    remote_only = prefs.model_copy(
        update={"search": prefs.search.model_copy(update={"remote_ok": False})}
    )
    fake = FakeJobspy(rows=[])
    result, _ = run_scrape(remote_only, fake)
    assert all(call["is_remote"] is False for call in fake.calls)
    assert any("remote_ok: false" in w for w in result.warnings)


def test_list_frames_and_garbage_are_accepted(prefs: JobPreferences) -> None:
    rows = [r for r in fixture_rows() if r["site"] == "indeed"]
    result, _ = run_scrape(prefs, lambda **_: rows, limit=2)
    assert len(result.jobs) == 2
    result, _ = run_scrape(prefs, lambda **_: 42, limit=2)
    assert result.jobs == [] and result.errors == {}


def test_default_scrape_fn_is_jobspy(monkeypatch: pytest.MonkeyPatch) -> None:
    jobspy = pytest.importorskip("jobspy")
    assert scraper_jobs._default_scrape_fn() is jobspy.scrape_jobs


# ── files ────────────────────────────────────────────────────────────────────────────────────


def test_load_fixture_csv(tmp_path: Path) -> None:
    path = tmp_path / "rows.csv"
    path.write_text(
        "site,job_url,title,company,location,interval,min_amount,max_amount,is_remote\n"
        "indeed,https://www.example.com/1,Backend Engineer,Contoso,,hourly,50,60,True\n"
        "indeed,https://www.example.com/2,,Contoso,,,,,\n",
        encoding="utf-8",
    )
    jobs = load_fixture(path)
    assert len(jobs) == 1
    assert jobs[0].location is None and jobs[0].salary_min == 104000 and jobs[0].is_remote


@pytest.mark.parametrize(
    ("content", "code"),
    [(None, "file_not_found"), ("{not json", "schema_invalid"), ('"text"', "schema_invalid")],
)
def test_load_fixture_errors(tmp_path: Path, content: str | None, code: str) -> None:
    path = tmp_path / "rows.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    with pytest.raises(LandedError) as info:
        load_fixture(path)
    assert info.value.code == code


def test_raw_jobs_round_trip(tmp_path: Path) -> None:
    jobs = load_fixture(FIXTURE)[:3]
    path = dump_raw_jobs(jobs, tmp_path / "state" / "raw.json")
    assert json.loads(path.read_text(encoding="utf-8"))["type"] == "landed_scout_raw"
    assert load_raw_jobs(path) == jobs
    assert len(load_raw_jobs(FIXTURE)) == 12  # jobspy rows are accepted too
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([{"source": "x", "title": "t"}]), encoding="utf-8")
    with pytest.raises(SchemaValidationError) as info:
        load_raw_jobs(bad)
    assert info.value.details["index"] == 0


def test_unusable_company_names_are_filtered(prefs: JobPreferences) -> None:
    """Regression (review m1): a company with no usable name was re-scored on every run."""
    result = apply_filters([job(company="???"), job(company="``")], prefs)
    assert [r.rule for r in result.rejected] == ["company", "company"]
    assert result.rejected[0].reason == "公司名无法识别（“???”）"


def test_site_failures_are_not_console_warnings(
    prefs: JobPreferences, caplog: pytest.LogCaptureFixture
) -> None:
    """Regression (UI review 4): failures are explained by the CLI; logs stay at INFO."""
    caplog.set_level("INFO", logger="landed_agent.scraper_jobs")
    run_scrape(prefs, FakeJobspy(fail={"linkedin": "429"}))
    records = [r for r in caplog.records if r.name == "landed_agent.scraper_jobs"]
    assert records and all(r.levelname == "INFO" for r in records)
