"""``01_Profile_Base/Applicant_Profile.json``: the facts used to fill application forms (§2.4).

The profile is the only source of form values: :mod:`landed_agent.form_filler` never invents a
value that is not here (an unknown required field is left for the human instead). Empty strings
and ``null`` both mean "not set".

The profile holds personal data. Never log its values; show e-mail and phone only through
:func:`mask_email` / :func:`mask_phone`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError

from landed_agent.errors import SchemaValidationError, VaultError

__all__ = [
    "EEO",
    "ApplicantProfile",
    "Education",
    "Employment",
    "Links",
    "Location",
    "Preferences",
    "WorkAuthorization",
    "load_applicant_profile",
    "mask_email",
    "mask_phone",
]

_EXAMPLE_HINT = "`vault_template/01_Profile_Base/Applicant_Profile.example.json`"
_MIN_VISIBLE_DIGITS = 4


def _blank_to_none(value: Any) -> Any:
    if isinstance(value, str):
        value = " ".join(value.split())
        return value or None
    return value


OptStr = Annotated[str | None, BeforeValidator(_blank_to_none)]


def _required_text(value: Any) -> Any:
    if isinstance(value, str):
        return " ".join(value.split())
    return value


ReqStr = Annotated[str, BeforeValidator(_required_text), Field(min_length=1)]


class _Model(BaseModel):
    # A typo such as "phone_number" must not silently drop a value: unknown keys are errors.
    model_config = ConfigDict(extra="forbid")


class Location(_Model):
    """Where the applicant lives."""

    city: OptStr = None
    state: OptStr = None
    country: OptStr = None
    postal_code: OptStr = None


class Links(_Model):
    """Profile links; empty string or ``null`` = not set."""

    linkedin: OptStr = None
    github: OptStr = None
    portfolio: OptStr = None


class WorkAuthorization(_Model):
    """Work authorisation answers (``None`` = do not answer automatically)."""

    authorized_us: bool | None = None
    requires_sponsorship: bool | None = None
    visa_status: OptStr = None


class Education(_Model):
    """One degree, newest first in the list."""

    school: OptStr = None
    degree: OptStr = None
    field: OptStr = None
    graduation: OptStr = None


class Employment(_Model):
    """Current job."""

    current_company: OptStr = None
    current_title: OptStr = None
    years_experience: float | None = Field(default=None, ge=0, le=80)


class Preferences(_Model):
    """Logistics answers."""

    willing_to_relocate: bool | None = None
    earliest_start: OptStr = None
    salary_expectation: OptStr = None


class EEO(_Model):
    """Voluntary self-identification answers, copied verbatim into EEO questions."""

    gender: OptStr = None
    race: OptStr = None
    veteran: OptStr = None
    disability: OptStr = None


class ApplicantProfile(_Model):
    """The parsed ``Applicant_Profile.json`` (INTERFACES §2.4)."""

    first_name: ReqStr
    last_name: ReqStr
    preferred_name: OptStr = None
    email: ReqStr
    phone: OptStr = None
    location: Location = Field(default_factory=Location)
    links: Links = Field(default_factory=Links)
    work_authorization: WorkAuthorization = Field(default_factory=WorkAuthorization)
    education: list[Education] = Field(default_factory=list)
    employment: Employment = Field(default_factory=Employment)
    preferences: Preferences = Field(default_factory=Preferences)
    eeo: EEO = Field(default_factory=EEO)
    screening_answers: dict[str, str] = Field(default_factory=dict)

    @property
    def full_name(self) -> str:
        """``first_name last_name``."""
        return f"{self.first_name} {self.last_name}"

    @property
    def location_text(self) -> str | None:
        """``City, State`` (or whichever parts are set), for single "Location" fields."""
        parts = [p for p in (self.location.city, self.location.state) if p]
        return ", ".join(parts) or None

    @property
    def latest_education(self) -> Education | None:
        """The first degree in the list (the profile lists the newest first)."""
        return self.education[0] if self.education else None

    @property
    def looks_like_example(self) -> bool:
        """True while the profile still holds the fictional template data (``example.com``)."""
        domain = self.email.rsplit("@", 1)[-1].lower()
        return domain in {"example.com", "example.org", "example.net"} or domain.endswith(
            ".example"
        )


def mask_email(value: str | None) -> str:
    """``avery.lin@example.com`` → ``av***@example.com`` (domain kept so the user recognises it)."""
    if not value:
        return ""
    local, sep, domain = value.partition("@")
    if not sep:
        return "***"
    return f"{local[:2]}***@{domain}"


def mask_phone(value: str | None) -> str:
    """``+1 (555) 010-0142`` → ``***-0142`` (only the last 4 digits stay visible)."""
    if not value:
        return ""
    digits = re.sub(r"\D", "", value)
    if len(digits) <= _MIN_VISIBLE_DIGITS:
        return "***"
    return f"***-{digits[-_MIN_VISIBLE_DIGITS:]}"


def _field_name(loc: tuple[int | str, ...]) -> str:
    return ".".join(str(part) for part in loc) or "(root)"


def load_applicant_profile(path: Path) -> ApplicantProfile:
    """Read and validate ``Applicant_Profile.json``.

    Raises:
        VaultError: the file is missing or unreadable.
        SchemaValidationError: invalid JSON, a missing required field, a wrong type or an
            unknown key (``details["errors"]`` lists ``{"field", "message"}``; values are never
            echoed because they are personal data).
    """
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise VaultError(
            f"找不到投递资料 {path.name}",
            why="自动填表只使用 Applicant_Profile.json 里的信息，不会猜测任何内容。",
            fix=f"把 {_EXAMPLE_HINT} 复制为 `vault/01_Profile_Base/Applicant_Profile.json`，"
            "换成你自己的信息后重试。",
            details={"path": str(path)},
            title="缺少投递资料",
        ) from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise VaultError(
            f"无法读取 {path.name}",
            why=f"{type(exc).__name__}",
            fix="确认文件是 UTF-8 编码、有读取权限后重试。",
            details={"path": str(path)},
        ) from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SchemaValidationError(
            f"{path.name} 不是合法的 JSON",
            why=f"第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}（JSON 不支持注释和结尾逗号）",
            fix=f"对照 {_EXAMPLE_HINT} 修好格式后重试。",
            details={"path": str(path), "line": exc.lineno, "column": exc.colno},
        ) from exc
    if not isinstance(data, dict):
        raise SchemaValidationError(
            f"{path.name} 的最外层必须是一个 JSON 对象",
            why="文件内容是列表或单个值，不是 { … }。",
            fix=f"对照 {_EXAMPLE_HINT} 修改。",
            details={"path": str(path)},
        )
    try:
        return ApplicantProfile.model_validate(data)
    except ValidationError as exc:
        errors = [
            {"field": _field_name(tuple(e["loc"])), "message": e["msg"]} for e in exc.errors()
        ]
        first = errors[0]
        raise SchemaValidationError(
            f"{path.name} 有 {len(errors)} 处字段不符合要求",
            why=f"例如 {first['field']}：{first['message']}",
            fix=f"对照 {_EXAMPLE_HINT} 修改这些字段（first_name、last_name、email 必填；"
            "拼错的字段名也会报错）。",
            details={"path": str(path), "errors": errors},
        ) from exc
