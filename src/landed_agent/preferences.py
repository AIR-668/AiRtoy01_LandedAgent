"""Job search preferences: ``01_Profile_Base/Job_Preferences.md`` (INTERFACES §2.5, §5).

The YAML frontmatter is machine-read; the body holds free-form notes for the agent. Only the
``## 给 Agent 的备注`` section is kept as :attr:`JobPreferences.notes` when it exists (the rest
of the example body explains the fields), otherwise the whole body.

Every problem becomes a :class:`~landed_agent.errors.SchemaValidationError` naming the field
(``search.keywords``) and how to fix it; typos in a section (``search.keyword``) are reported
instead of being silently ignored.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from landed_agent import vault_io
from landed_agent.errors import SchemaValidationError, VaultError

__all__ = [
    "DEFAULT_THRESHOLDS",
    "DEFAULT_WEIGHTS",
    "KNOWN_SITES",
    "SCORE_DIMENSIONS",
    "FilterPrefs",
    "JobPreferences",
    "ScoringPrefs",
    "SearchPrefs",
    "VisaPrefs",
    "load_preferences",
    "same_searches",
]

#: Site names accepted by ``jobspy.scrape_jobs`` (enum ``jobspy.model.Site``, python-jobspy 1.5.0).
KNOWN_SITES: tuple[str, ...] = (
    "linkedin",
    "indeed",
    "zip_recruiter",
    "glassdoor",
    "google",
    "bayt",
    "naukri",
    "bdjobs",
    "hellowork",
    "seek",
)
_SITE_ALIASES = {"ziprecruiter": "zip_recruiter", "zip": "zip_recruiter"}
SCORE_DIMENSIONS: tuple[str, ...] = ("skill", "visa", "salary")
DEFAULT_WEIGHTS: dict[str, float] = {"skill": 0.5, "visa": 0.3, "salary": 0.2}
DEFAULT_THRESHOLDS: dict[str, int] = {"A": 85, "B": 70, "C": 55}
NOTES_SECTION = "给 Agent 的备注"
_NOTES_MAX = 4000
_PREFS_HINT = "`01_Profile_Base/Job_Preferences.example.md`"


def _clean_list(value: Any) -> Any:
    """``"a, b"`` → ["a", "b"]; strip items, drop blanks and case-insensitive duplicates."""
    if value is None:
        return []
    if isinstance(value, str):
        value = value.split(",")
    if isinstance(value, list | tuple):
        result: list[Any] = []
        seen: set[str] = set()
        for item in value:
            if item is None:
                continue
            text = " ".join(str(item).split())
            if text and text.casefold() not in seen:
                seen.add(text.casefold())
                result.append(text)
        return result
    return value


class SearchPrefs(BaseModel):
    """What to search: one scrape per (keyword, location, site)."""

    model_config = ConfigDict(extra="forbid")

    keywords: list[str] = Field(min_length=1)
    locations: list[str]
    remote_ok: bool = True
    hours_old: int = Field(default=72, ge=1, le=24 * 60)
    sites: list[str] = Field(default_factory=lambda: ["linkedin", "indeed", "google"], min_length=1)
    results_per_search: int = Field(default=25, ge=1, le=500)
    country_indeed: str = "USA"
    #: Optional proxies for python-jobspy (``user:pass@host:port``); never logged.
    proxies: list[str] = Field(default_factory=list)

    @field_validator("keywords", "locations", "proxies", mode="before")
    @classmethod
    def _lists(cls, value: Any) -> Any:
        return _clean_list(value)

    @field_validator("sites", mode="before")
    @classmethod
    def _sites(cls, value: Any) -> Any:
        items = _clean_list(value)
        if not isinstance(items, list):
            return items
        sites: list[str] = []
        for item in items:
            name = re.sub(r"[\s-]+", "_", str(item).strip().lower())
            name = _SITE_ALIASES.get(name, name)
            if name not in KNOWN_SITES:
                msg = f"不支持的站点 `{item}`，可选：{', '.join(KNOWN_SITES)}"
                raise ValueError(msg)
            if name not in sites:
                sites.append(name)
        return sites

    @field_validator("country_indeed", mode="before")
    @classmethod
    def _country(cls, value: Any) -> Any:
        return " ".join(str(value).split()) if value is not None else "USA"


class FilterPrefs(BaseModel):
    """Hard filters applied before scoring (each rejection carries a reason)."""

    model_config = ConfigDict(extra="forbid")

    blacklist_companies: list[str] = Field(default_factory=list)
    blacklist_keywords: list[str] = Field(default_factory=list)
    exclude_levels: list[str] = Field(default_factory=list)
    min_salary_usd: int | None = Field(default=None, ge=0)

    @field_validator("blacklist_companies", "blacklist_keywords", "exclude_levels", mode="before")
    @classmethod
    def _lists(cls, value: Any) -> Any:
        return _clean_list(value)


class VisaPrefs(BaseModel):
    """Work authorisation: drives the visa score and the sponsorship hard stop."""

    model_config = ConfigDict(extra="forbid")

    needs_sponsorship: bool = False
    status: str | None = None


class ScoringPrefs(BaseModel):
    """Weights of the three score dimensions and the tier thresholds (match_score ≥ threshold)."""

    model_config = ConfigDict(extra="forbid")

    weights: dict[str, float] = Field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    tier_thresholds: dict[str, int] = Field(default_factory=lambda: dict(DEFAULT_THRESHOLDS))

    @field_validator("weights", mode="before")
    @classmethod
    def _weights(cls, value: Any) -> Any:
        if value is None:
            return dict(DEFAULT_WEIGHTS)
        if not isinstance(value, dict):
            return value
        weights = {str(k).strip().lower(): v for k, v in value.items()}
        unknown = sorted(set(weights) - set(SCORE_DIMENSIONS))
        if unknown:
            msg = f"未知的评分维度 {', '.join(unknown)}，只能是 skill、visa、salary"
            raise ValueError(msg)
        return {name: weights.get(name, 0.0) for name in SCORE_DIMENSIONS}

    @field_validator("weights")
    @classmethod
    def _check_weights(cls, value: dict[str, float]) -> dict[str, float]:
        if any(weight < 0 for weight in value.values()):
            msg = "权重不能是负数"
            raise ValueError(msg)
        if sum(value.values()) <= 0:
            msg = "权重之和必须大于 0"
            raise ValueError(msg)
        return value

    @field_validator("tier_thresholds", mode="before")
    @classmethod
    def _thresholds(cls, value: Any) -> Any:
        if value is None:
            return dict(DEFAULT_THRESHOLDS)
        if not isinstance(value, dict):
            return value
        given = {str(k).strip().upper(): v for k, v in value.items()}
        unknown = sorted(set(given) - set(DEFAULT_THRESHOLDS))
        if unknown:
            msg = f"未知的档位 {', '.join(unknown)}，只能是 A、B、C"
            raise ValueError(msg)
        return {**DEFAULT_THRESHOLDS, **given}

    @model_validator(mode="after")
    def _ordered(self) -> ScoringPrefs:
        a, b, c = (self.tier_thresholds[k] for k in ("A", "B", "C"))
        if not all(0 <= t <= 100 for t in (a, b, c)):
            msg = "tier_thresholds 必须在 0–100 之间"
            raise ValueError(msg)
        if not a >= b >= c:
            msg = f"tier_thresholds 必须满足 A ≥ B ≥ C（当前 A {a} · B {b} · C {c}）"
            raise ValueError(msg)
        return self


class JobPreferences(BaseModel):
    """The parsed ``Job_Preferences.md`` (unknown top-level sections are kept)."""

    model_config = ConfigDict(extra="allow")

    search: SearchPrefs
    filters: FilterPrefs = Field(default_factory=FilterPrefs)
    visa: VisaPrefs = Field(default_factory=VisaPrefs)
    scoring: ScoringPrefs = Field(default_factory=ScoringPrefs)
    notes: str = ""

    @field_validator("filters", "visa", "scoring", mode="before")
    @classmethod
    def _empty_section(cls, value: Any) -> Any:
        return {} if value is None else value


_FIELD_FIXES: dict[str, str] = {
    "search": "frontmatter 里需要一个 `search:` 段，至少写上 `keywords` 和 `locations`。",
    "search.keywords": '至少写一个岗位关键词，例如 `keywords: ["backend engineer"]`。',
    "search.locations": '写城市或 `Remote`，例如 `locations: ["Seattle, WA", "Remote"]`；'
    "不限城市就写 `locations: []`。",
    "search.sites": "可选 linkedin、indeed、glassdoor、google、zip_recruiter 等，例如 "
    "`sites: [linkedin, indeed]`。",
    "search.hours_old": "填 1 到 1440 之间的小时数，`72` 即最近 3 天。",
    "search.results_per_search": "填 1 到 500 之间的整数，建议 25。",
    "filters.min_salary_usd": "填年薪下限（美元整数，例如 `150000`），不想过滤就写 `null`。",
    "scoring.weights": "例如 `weights: {skill: 0.5, visa: 0.3, salary: 0.2}`。",
    "scoring.tier_thresholds": "例如 `tier_thresholds: {A: 85, B: 70, C: 55}`，并且 A ≥ B ≥ C。",
}


def _fix_for(field: str) -> str:
    for key in (field, field.split(".", 1)[0]):
        if key in _FIELD_FIXES:
            return _FIELD_FIXES[key]
    return f"对照 {_PREFS_HINT} 修改这个字段。"


_ISSUES_SHOWN = 3


def _hint(error: Mapping[str, Any]) -> str:
    """A pydantic error as a short Chinese hint (our own validators already speak Chinese)."""
    kind = str(error.get("type", ""))
    ctx = error.get("ctx") or {}
    bounds = {
        "greater_than_equal": f"不能小于 {ctx.get('ge')}",
        "greater_than": f"要大于 {ctx.get('gt')}",
        "less_than_equal": f"不能大于 {ctx.get('le')}",
        "less_than": f"要小于 {ctx.get('lt')}",
    }
    hints = {
        "missing": "缺少这个字段",
        "extra_forbidden": "没有这个字段（拼写错误？）",
        "too_short": "至少要写一项",
        "int_parsing": "要写整数",
        "int_type": "要写整数",
        "int_from_float": "要写整数",
        "float_parsing": "要写数字",
        "float_type": "要写数字",
        "bool_parsing": "要写 true 或 false",
        "bool_type": "要写 true 或 false",
        "string_type": "要写文字",
        "list_type": "要写成列表，例如 `[a, b]`",
        "dict_type": "要写成 `{key: value}`",
        "model_type": "要写成一段 `key: value`",
        **bounds,
    }
    if kind in hints:
        return hints[kind]
    message = str(error.get("msg", "")).removeprefix("Value error, ")
    return message if re.search(r"[\u4e00-\u9fff]", message) else "格式不对"


def _validation_error(exc: ValidationError, path: Path) -> SchemaValidationError:
    issues = []
    for error in exc.errors(include_url=False):
        field = ".".join(str(part) for part in error.get("loc", ())) or "frontmatter"
        issues.append({"field": field, "message": _hint(error), "fix": _fix_for(field)})
    shown = issues[:_ISSUES_SHOWN]
    more = len(issues) - len(shown)
    fixes = list(dict.fromkeys(f"· `{i['field']}`：{i['fix']}" for i in shown))
    return SchemaValidationError(
        f"`{path.name}` 有 {len(issues)} 处需要修改，/scout 没有开始。",
        why="；".join(f"`{i['field']}` {i['message']}" for i in shown)
        + (f"（另有 {more} 处，见 `--json` 的 details）" if more else ""),
        fix="\n".join([*fixes, "改好后运行 `landed scout run --dry-run` 检查。"]),
        title="求职偏好格式不对",
        details={"file": str(path), "field": issues[0]["field"], "issues": issues},
    )


def _yaml_error(err: SchemaValidationError, path: Path) -> SchemaValidationError:
    line = re.search(r"第 (\d+) 行", err.why)
    where = f"第 {line.group(1)} 行" if line else "frontmatter"
    return SchemaValidationError(
        f"`{path.name}` {where}附近的 YAML 写错了，/scout 没有开始。",
        why=err.why,
        fix="检查这一行的冒号、引号、缩进和括号（值里含有 `: ` 或 `#` 时加双引号），"
        f"可以对照 {_PREFS_HINT}；改好后运行 `landed scout run --dry-run`。",
        title=f"{path.name} 的 YAML 写错了" + (f"（第 {line.group(1)} 行）" if line else ""),
        details=err.details,
    )


def _notes(content: str) -> str:
    section = vault_io.get_section(content, NOTES_SECTION)
    text = section if section is not None else content
    return text.strip()[:_NOTES_MAX]


def _copy_fix(path: Path) -> str:
    """Copy the example to ``Job_Preferences.md`` (the exact ``cp -n`` line), then edit it.

    ``setup.sh`` leaves this file out on purpose: the searches must be the user's own.
    """
    from landed_agent.doctor import copy_example_command  # noqa: PLC0415 - doctor imports us

    command = copy_example_command(path)
    copy = f"（在项目目录运行 `{command}`）" if command else f"（示例是 {_PREFS_HINT}）"
    return f"把示例复制为 `Job_Preferences.md`{copy}，再把关键词和城市改成你自己的。"


def _folded(items: list[str]) -> set[str]:
    """Items as compared: NFKC (fullwidth ｂ → b), no format characters (zero-width space),
    case-folded, single spaces; empty ones dropped."""
    folded = set()
    for item in items:
        text = unicodedata.normalize("NFKC", item)
        text = "".join(char for char in text if unicodedata.category(char) != "Cf")
        if text := " ".join(text.casefold().split()):
            folded.add(text)
    return folded


def same_searches(prefs: JobPreferences, other: JobPreferences) -> bool:
    """Whether ``prefs`` runs the same searches as ``other``: the same ``search.keywords`` and
    ``search.locations`` (any order, case, width or invisible characters).

    Comments, notes and every other field (visa, filters, scoring) do not count, so ``landed
    doctor``, ``scout run`` and ``brief run`` still see the example's searches after an edit
    elsewhere.
    """
    return _folded(prefs.search.keywords) == _folded(other.search.keywords) and _folded(
        prefs.search.locations
    ) == _folded(other.search.locations)


def load_preferences(path: Path) -> JobPreferences:
    """Parse ``Job_Preferences.md`` (§2.5).

    Raises:
        VaultError: the file does not exist or cannot be read.
        SchemaValidationError: the frontmatter is not valid YAML or a field is invalid
            (``details`` carry ``field`` and every issue).
    """
    path = Path(path)
    if not path.is_file():
        raise VaultError(
            "没有找到求职偏好 `Job_Preferences.md`。",
            why="/scout 需要从这里读取关键词、城市、站点、黑名单和评分权重。",
            fix=_copy_fix(path),
            title="缺少求职偏好",
            details={"path": str(path)},
        )
    try:
        note = vault_io.read_note(path)
    except SchemaValidationError as err:
        if err.details.get("field") == "frontmatter":
            raise _yaml_error(err, path) from None
        raise
    metadata = dict(note.metadata)
    kind = metadata.pop("type", None)
    if kind not in (None, "", "job_preferences"):
        raise SchemaValidationError(
            f"`{path.name}` 的 `type` 是 `{kind}`，不是 `job_preferences`。",
            why="只有 `type: job_preferences` 的笔记会被当作求职偏好读取。",
            fix=f"把 frontmatter 第一行改成 `type: job_preferences`（参照 {_PREFS_HINT}）。",
            title="求职偏好格式不对",
            details={"file": str(path), "field": "type"},
        )
    metadata.pop("notes", None)
    try:
        return JobPreferences.model_validate({**metadata, "notes": _notes(note.content)})
    except ValidationError as exc:
        raise _validation_error(exc, path) from None
