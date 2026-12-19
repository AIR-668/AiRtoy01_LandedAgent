"""Error types for Landed Agent.

Every failure a user can see is a :class:`LandedError` carrying three plain-language parts:
*what happened*, *why* and *how to fix it*. The CLI renders them as
发生了什么 / 为什么 / 下一步怎么做 (or as a JSON error object with ``--json``) and exits with
``exit_code``.
"""

from __future__ import annotations

from typing import Any, ClassVar

__all__ = [
    "BudgetExceededError",
    "ConfigError",
    "ConfirmationRequired",
    "ExternalServiceError",
    "FactAuditError",
    "InvalidTransitionError",
    "JobNotFoundError",
    "LLMUnavailableError",
    "LandedError",
    "MissingCredentialError",
    "ResumeRenderError",
    "SchemaValidationError",
    "VaultError",
]


class LandedError(Exception):
    """Base class for every user-facing error.

    Args:
        what: What happened, in one short sentence.
        why: Why it happened (optional).
        fix: What the user should do next (optional, but strongly encouraged).
        code: Override the machine-readable error code of the class.
        details: Extra machine-readable context (must never contain secrets).
        title: Override the one-line headline shown above the three parts
            (DESIGN_SYSTEM §7.3, e.g. "无法读取 Gmail"); defaults to the class title.

    User-facing text (``what`` / ``why`` / ``fix`` / ``title``) follows DESIGN_SYSTEM §7:
    Chinese first, calm and actionable, commands and paths in backticks.
    """

    code: str = "landed_error"
    exit_code: ClassVar[int] = 1
    title: str = "出错了"

    def __init__(
        self,
        what: str,
        why: str = "",
        fix: str = "",
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
        title: str | None = None,
    ) -> None:
        super().__init__(what)
        self.what = what
        self.why = why
        self.fix = fix
        if code is not None:
            self.code = code
        if title is not None:
            self.title = title
        self.details: dict[str, Any] = dict(details or {})

    def __str__(self) -> str:
        return self.what

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON-serialisable error object ``{"code","what","why","fix","details"}``."""
        return {
            "code": self.code,
            "what": self.what,
            "why": self.why,
            "fix": self.fix,
            "details": dict(self.details),
        }


class ConfigError(LandedError):
    """A setting in ``.env`` (or the environment) is missing or invalid."""

    code = "config_error"
    title = "配置有误"


class MissingCredentialError(LandedError):
    """A credential file or API key needed for this action is not configured."""

    code = "missing_credential"
    title = "缺少凭证"


class VaultError(LandedError):
    """The Obsidian vault is missing, unreadable or cannot be written."""

    code = "vault_error"
    title = "无法读写 vault"


class SchemaValidationError(LandedError):
    """A note or data file does not match its expected schema."""

    code = "schema_invalid"
    title = "数据格式不符合要求"
    exit_code: ClassVar[int] = 4


class JobNotFoundError(LandedError):
    """No job note matches the given job ID."""

    code = "job_not_found"
    title = "找不到这个岗位"


class InvalidTransitionError(LandedError):
    """A job status change is not allowed by the state machine."""

    code = "invalid_transition"
    title = "无法修改岗位状态"


class BudgetExceededError(LandedError):
    """The local daily LLM spending cap would be exceeded."""

    code = "budget_exceeded"
    title = "今日 LLM 预算不足，请求未发送"
    exit_code: ClassVar[int] = 3


class LLMUnavailableError(LandedError):
    """No OpenAI backend is available (missing key or SDK)."""

    code = "llm_unavailable"
    title = "OpenAI 暂不可用"


class ExternalServiceError(LandedError):
    """A third-party service failed or returned something unusable."""

    code = "external_service"
    title = "外部服务出错"


class FactAuditError(LandedError):
    """A résumé line could not be traced back to a Master Résumé fact."""

    code = "fact_audit_failed"
    title = "简历事实核查未通过"
    exit_code: ClassVar[int] = 4


class ResumeRenderError(LandedError):
    """The résumé PDF could not be rendered."""

    code = "render_failed"
    title = "简历 PDF 生成失败"


class ConfirmationRequired(LandedError):  # noqa: N818 - name fixed by INTERFACES §1
    """The action needs an explicit human confirmation (or it was declined)."""

    code = "confirmation_required"
    title = "需要你确认后才能继续"
    exit_code: ClassVar[int] = 5
