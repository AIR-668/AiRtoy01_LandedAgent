"""`Applicant_Profile.json`: parsing, validation errors and masking (fictional data only)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from landed_agent.applicant_profile import (
    ApplicantProfile,
    load_applicant_profile,
    mask_email,
    mask_phone,
)
from landed_agent.errors import SchemaValidationError, VaultError
from tests.apply_support import PROFILE_EXAMPLE


def _write(tmp_path: Path, data: Any) -> Path:
    path = tmp_path / "Applicant_Profile.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _example() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(PROFILE_EXAMPLE.read_text(encoding="utf-8"))
    return data


def test_template_profile_loads() -> None:
    profile = load_applicant_profile(PROFILE_EXAMPLE)
    assert profile.full_name == "Avery Lin"
    assert profile.location_text == "Seattle, WA"
    assert profile.work_authorization.requires_sponsorship is True
    assert profile.latest_education is not None
    assert profile.latest_education.degree == "M.S."
    assert profile.employment.years_experience == 6
    assert profile.screening_answers == {"how_did_you_hear": "Company careers page"}
    assert profile.looks_like_example


def test_blank_strings_become_none(tmp_path: Path) -> None:
    profile = load_applicant_profile(_write(tmp_path, _example()))
    assert profile.links.portfolio is None


def test_minimal_profile(tmp_path: Path) -> None:
    data = {"first_name": "Jordan", "last_name": "Rivera", "email": "jordan@example.org"}
    profile = load_applicant_profile(_write(tmp_path, data))
    assert profile.phone is None
    assert profile.location_text is None
    assert profile.latest_education is None
    assert profile.education == []


def test_real_looking_domain_is_not_example() -> None:
    # Built at runtime: a non-example domain (reserved .test TLD) must not sit in the source.
    address = "a" + "@" + "contoso" + ".test"
    profile = ApplicantProfile(first_name="A", last_name="B", email=address)
    assert not profile.looks_like_example
    assert ApplicantProfile(first_name="A", last_name="B", email="a@x.example").looks_like_example


def test_missing_file_is_a_vault_error(tmp_path: Path) -> None:
    with pytest.raises(VaultError) as info:
        load_applicant_profile(tmp_path / "Applicant_Profile.json")
    assert "Applicant_Profile.example.json" in info.value.fix
    assert info.value.exit_code == 1


def test_bad_json_reports_line(tmp_path: Path) -> None:
    path = tmp_path / "Applicant_Profile.json"
    path.write_text('{\n  "first_name": "Avery",\n}', encoding="utf-8")
    with pytest.raises(SchemaValidationError) as info:
        load_applicant_profile(path)
    assert info.value.exit_code == 4
    assert info.value.details["line"] == 3


def test_top_level_must_be_object(tmp_path: Path) -> None:
    with pytest.raises(SchemaValidationError, match="JSON 对象"):
        load_applicant_profile(_write(tmp_path, [1, 2]))


def test_validation_errors_never_echo_values(tmp_path: Path) -> None:
    data = _example()
    del data["email"]
    data["phone_number"] = "+1 (555) 010-0199"
    data["employment"]["years_experience"] = "lots"
    with pytest.raises(SchemaValidationError) as info:
        load_applicant_profile(_write(tmp_path, data))
    fields = {e["field"] for e in info.value.details["errors"]}
    assert {"email", "phone_number", "employment.years_experience"} <= fields
    dumped = json.dumps(info.value.to_dict(), ensure_ascii=False)
    assert "010-0199" not in dumped
    assert "lots" not in dumped


def test_required_name_cannot_be_blank(tmp_path: Path) -> None:
    data = _example()
    data["first_name"] = "   "
    with pytest.raises(SchemaValidationError):
        load_applicant_profile(_write(tmp_path, data))


@pytest.mark.parametrize(
    ("value", "masked"),
    [
        ("avery.lin@example.com", "av***@example.com"),
        ("a@example.com", "a***@example.com"),
        ("not-an-email", "***"),
        (None, ""),
        ("", ""),
    ],
)
def test_mask_email(value: str | None, masked: str) -> None:
    assert mask_email(value) == masked


@pytest.mark.parametrize(
    ("value", "masked"),
    [("+1 (555) 010-0142", "***-0142"), ("555-0101", "***-0101"), ("12", "***"), (None, "")],
)
def test_mask_phone(value: str | None, masked: str) -> None:
    assert mask_phone(value) == masked
