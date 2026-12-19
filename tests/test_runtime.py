"""The shared headless rule (``landed_agent.runtime``)."""

from __future__ import annotations

import pytest

from landed_agent.runtime import HEADLESS_ENV, is_headless


@pytest.mark.parametrize("value", ["1", "true", "TRUE", " yes ", "on", "2", "anything"])
def test_any_other_value_means_headless(value: str) -> None:
    assert is_headless({HEADLESS_ENV: value})


@pytest.mark.parametrize("value", ["", " ", "0", "false", "False", "no", "OFF"])
def test_only_explicit_false_values_mean_attended(value: str) -> None:
    assert not is_headless({HEADLESS_ENV: value})


def test_missing_variable_means_attended() -> None:
    assert not is_headless({})


def test_reads_the_process_environment_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(HEADLESS_ENV, "true")
    assert is_headless()
    monkeypatch.delenv(HEADLESS_ENV)
    assert not is_headless()
