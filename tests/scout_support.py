"""Shared fakes for the /scout tests: fixture rows, a fake jobspy, a fake OpenAI client.

Nothing here touches the network: the jobspy fake builds real pandas DataFrames from the recorded
fixture rows, and the OpenAI fake answers ``responses.parse`` from the job data block it was sent.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from landed_agent.config import Settings, get_settings, reset_settings_cache
from landed_agent.llm import LLMClient, UsageLedger
from landed_agent.scraper_jobs import JOBSPY_COLUMNS

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "scout" / "jobspy_rows.json"
TEMPLATE = ROOT / "vault_template"
DAY = date(2026, 12, 19)
#: Scores the fake model gives per company: (skill, visa, salary).
DEFAULT_SCORES: dict[str, tuple[int, int, int]] = {
    "Contoso Payments": (5, 5, 5),  # 100 → A
    "Fabrikam Cloud": (4, 3, 4),  # 74 → B
    "Northwind Traders": (5, 5, 5),  # 100, but "unable to sponsor" → Skip
    "Tailspin Toys": (4, 4, 3),  # 76 → B (the prompt-injection posting)
    "Proseware": (3, 3, 3),  # 60 → C
}
_DATA_BLOCK = re.compile(r"<<<JOB_DATA (\w+)>>>\n(.*)\n<<<END_JOB_DATA \1>>>", re.DOTALL)


def fixture_doc() -> dict[str, Any]:
    """The recorded fixture (NaN literals included)."""
    data: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return data


def fixture_rows() -> list[dict[str, Any]]:
    """The recorded jobspy rows."""
    rows: list[dict[str, Any]] = fixture_doc()["rows"]
    return rows


#: One of the example's keywords, and the one :func:`own_preferences` writes instead.
EXAMPLE_KEYWORD = '"distributed systems engineer"'
OWN_KEYWORD = '"platform engineer"'


def own_preferences(profile: Path) -> Path:
    """``Job_Preferences.md`` with one keyword of the example replaced, so ``scout run`` no longer
    sees the example's searches (keywords and locations) while the number of searches, every
    fixture row and every score stay the same (the fake jobspy answers per site)."""
    text = (profile / "Job_Preferences.example.md").read_text(encoding="utf-8")
    assert text.count(EXAMPLE_KEYWORD) == 1
    target = profile / "Job_Preferences.md"
    target.write_text(text.replace(EXAMPLE_KEYWORD, OWN_KEYWORD), encoding="utf-8")
    return target


def make_vault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, resume: bool = True, **env: str
) -> Settings:
    """A copy of the example vault with Job_Preferences.md (+ Master_Resume.md) in place.

    The preferences are the example's searches, edited (:func:`own_preferences`): ``scout run``
    refuses to scrape with the untouched example."""
    root = tmp_path / "vault"
    shutil.copytree(TEMPLATE, root)
    profile = root / "01_Profile_Base"
    own_preferences(profile)
    if resume:
        shutil.copyfile(profile / "Master_Resume.example.md", profile / "Master_Resume.md")
    monkeypatch.setenv("LANDED_VAULT_PATH", str(root))
    monkeypatch.setenv("LANDED_DB_PATH", str(tmp_path / "state" / "landed.db"))
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    reset_settings_cache()
    return get_settings()


class FakeJobspy:
    """Stands in for ``jobspy.scrape_jobs``: one DataFrame per call, from the fixture rows.

    ``fail`` puts an error in ``df.attrs["errors"]`` (jobspy's way); ``raise_for`` raises.
    """

    def __init__(
        self,
        rows: list[dict[str, Any]] | None = None,
        *,
        fail: Mapping[str, str] | None = None,
        raise_for: Mapping[str, BaseException] | None = None,
        warnings: Mapping[str, list[str]] | None = None,
    ) -> None:
        self.rows = rows if rows is not None else fixture_rows()
        self.fail = dict(fail or {})
        self.raise_for = dict(raise_for or {})
        self.warnings = dict(warnings or {})
        self.calls: list[dict[str, Any]] = []

    def __call__(self, **kwargs: Any) -> Any:
        pd = pytest.importorskip("pandas")
        self.calls.append(kwargs)
        site = kwargs["site_name"][0]
        if site in self.raise_for:
            raise self.raise_for[site]
        rows = [] if site in self.fail else [r for r in self.rows if r.get("site") == site]
        frame = pd.DataFrame(rows, columns=list(JOBSPY_COLUMNS))
        frame.attrs = {
            "errors": {site: self.fail[site]} if site in self.fail else {},
            "warnings": {site: self.warnings[site]} if site in self.warnings else {},
        }
        return frame


class APIStatusError(Exception):
    """Same class name / attribute as the openai SDK exception (matched by name in llm.py)."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class AuthenticationError(APIStatusError):
    def __init__(self, message: str = "bad key") -> None:
        super().__init__(message, 401)


Scorer = Callable[[Mapping[str, Any]], tuple[int, int, int]]


def default_scorer(entry: Mapping[str, Any]) -> tuple[int, int, int]:
    return DEFAULT_SCORES.get(str(entry.get("company")), (3, 3, 3))


class FakeResponses:
    """``client.responses.parse`` that scores whatever jobs the prompt contains."""

    def __init__(
        self,
        scorer: Scorer = default_scorer,
        *,
        fail_on: set[int] | None = None,
        skip_titles: set[str] | None = None,
    ) -> None:
        self.scorer = scorer
        self.fail_on = fail_on or set()
        self.skip_titles = skip_titles or set()
        self.calls: list[dict[str, Any]] = []

    def parse(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if len(self.calls) in self.fail_on:
            raise AuthenticationError
        match = _DATA_BLOCK.search(kwargs["input"])
        assert match is not None, "the jobs must be inside the delimited data block"
        entries = json.loads(match.group(2))
        scores = []
        for entry in entries:
            if entry["title"] in self.skip_titles:
                continue
            skill, visa, salary = self.scorer(entry)
            scores.append(
                {
                    "id": entry["id"],
                    "skill": skill,
                    "visa": visa,
                    "salary": salary,
                    "skill_reason": f"技能理由 {entry['company']}",
                    "visa_reason": "签证理由",
                    "salary_reason": "薪资理由",
                    "summary": f"{entry['company']} 的一句话总结",
                    "strengths": ["Go", "支付"],
                    "gaps": ["Kubernetes"],
                }
            )
        return SimpleNamespace(
            output_parsed={"scores": scores},
            usage=SimpleNamespace(input_tokens=1500, output_tokens=400),
        )


class FakeOpenAI:
    """An OpenAI-compatible client with a fake ``responses`` resource."""

    def __init__(self, responses: FakeResponses | None = None) -> None:
        self.responses = responses or FakeResponses()


def fake_llm(settings: Settings, responses: FakeResponses | None = None) -> LLMClient:
    """An :class:`LLMClient` on the real ledger (``settings.db_path``) with a fake client."""
    return LLMClient(settings, ledger=UsageLedger(settings.db_path), client=FakeOpenAI(responses))


def claude_scores(packet: Mapping[str, Any], scorer: Scorer = default_scorer) -> dict[str, Any]:
    """What Claude would write for a packet: ``{key: breakdown}``."""
    result: dict[str, Any] = {}
    for entry in packet["jobs"]:
        skill, visa, salary = scorer(entry["job"])
        result[entry["key"]] = {
            "skill": skill,
            "visa": visa,
            "salary": salary,
            "skill_reason": "技能匹配",
            "visa_reason": "签证情况",
            "salary_reason": "薪资情况",
            "summary": f"{entry['job']['company']} 总结",
            "strengths": ["Go"],
            "gaps": [],
        }
    return result
