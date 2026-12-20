"""Tests for landed_agent.errors."""

from __future__ import annotations

import pytest

from landed_agent import errors
from landed_agent.errors import (
    BudgetExceededError,
    ConfigError,
    ConfirmationRequired,
    LandedError,
)

EXPECTED = {
    "ConfigError": ("config_error", 1),
    "MissingCredentialError": ("missing_credential", 1),
    "VaultError": ("vault_error", 1),
    "SchemaValidationError": ("schema_invalid", 4),
    "JobNotFoundError": ("job_not_found", 1),
    "InvalidTransitionError": ("invalid_transition", 1),
    "BudgetExceededError": ("budget_exceeded", 3),
    "LLMUnavailableError": ("llm_unavailable", 1),
    "ExternalServiceError": ("external_service", 1),
    "FactAuditError": ("fact_audit_failed", 4),
    "ResumeRenderError": ("render_failed", 1),
    "ConfirmationRequired": ("confirmation_required", 5),
}


@pytest.mark.parametrize(("name", "expected"), EXPECTED.items())
def test_subclass_codes_and_exit_codes(name: str, expected: tuple[str, int]) -> None:
    cls = getattr(errors, name)
    err = cls("发生了一件事")
    assert isinstance(err, LandedError)
    assert (err.code, err.exit_code) == expected
    assert err.title  # every class has a Chinese headline


def test_to_dict_has_exactly_the_contract_keys() -> None:
    err = ConfigError("坏了", why="原因", fix="这样修", details={"setting": "X"})
    assert err.to_dict() == {
        "code": "config_error",
        "what": "坏了",
        "why": "原因",
        "fix": "这样修",
        "details": {"setting": "X"},
    }
    assert str(err) == "坏了"


def test_code_and_title_overrides_are_per_instance() -> None:
    err = LandedError("x", code="db_error", title="无法打开本地数据库")
    assert err.code == "db_error"
    assert err.title == "无法打开本地数据库"
    assert LandedError("y").code == "landed_error"
    assert LandedError("y").title == "出错了"


def test_details_are_copied() -> None:
    details = {"a": 1}
    err = BudgetExceededError("x", details=details)
    details["a"] = 2
    assert err.to_dict()["details"] == {"a": 1}
    assert ConfirmationRequired("x").to_dict()["details"] == {}


def test_no_module_points_users_at_test_fixtures() -> None:
    """Stage 9 (known issue #13): no text a module shows the user names ``tests/fixtures``.

    Every string constant of every module is scanned (f-string parts included); docstrings are
    developer documentation and skipped. ``briefing._DEV_ONLY`` is the one allowed use: it is the
    filter that drops such lines from the briefing.
    """
    import ast
    from pathlib import Path

    import landed_agent

    package = Path(landed_agent.__file__).parent
    offenders: list[str] = []
    for module in sorted(package.rglob("*.py")):
        tree = ast.parse(module.read_text(encoding="utf-8"))
        skipped: set[int] = set()
        for node in ast.walk(tree):
            body = getattr(node, "body", None)
            if isinstance(body, list) and body and isinstance(body[0], ast.Expr):
                skipped.add(id(body[0].value))  # a docstring
            if (
                isinstance(node, ast.Assign)
                and [getattr(t, "id", None) for t in node.targets] == ["_DEV_ONLY"]
                and module.name == "briefing.py"
            ):
                skipped.add(id(node.value))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in skipped
                and "tests/fixtures" in node.value
            ):
                offenders.append(f"{module.relative_to(package)}:{node.lineno}")
    assert offenders == []
