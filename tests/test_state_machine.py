from __future__ import annotations

import itertools

import pytest

from landed_agent.errors import InvalidTransitionError
from landed_agent.schemas import JobStatus as S
from landed_agent.state_machine import (
    ALLOWED_TRANSITIONS,
    allowed_targets,
    can_transition,
    check_transition,
)

HAPPY_PATH = [S.DISCOVERED, S.TAILORED, S.APPLIED, S.OA, S.SCREEN, S.ONSITE, S.OFFER]


def test_every_status_has_an_entry() -> None:
    assert set(ALLOWED_TRANSITIONS) == set(S)


@pytest.mark.parametrize(("a", "b"), list(itertools.pairwise(HAPPY_PATH)))
def test_happy_path_is_legal(a: S, b: S) -> None:
    assert can_transition(a, b)
    check_transition(a, b)


@pytest.mark.parametrize("status", list(S))
def test_same_status_is_a_noop(status: S) -> None:
    assert can_transition(status, status)


@pytest.mark.parametrize("status", [s for s in S if s not in {S.REJECTED, S.OFFER, S.GHOSTED}])
def test_any_non_terminal_can_exit(status: S) -> None:
    assert can_transition(status, S.REJECTED)
    assert can_transition(status, S.GHOSTED)


def test_discovered_can_go_straight_to_applied() -> None:
    """v1.0: the user applies on the job site with a résumé of their own (no /tailor)."""
    assert can_transition(S.DISCOVERED, S.APPLIED)
    check_transition(S.DISCOVERED, S.APPLIED)
    assert allowed_targets(S.DISCOVERED) == [S.TAILORED, S.APPLIED, S.REJECTED, S.GHOSTED]


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (S.DISCOVERED, S.OA),
        (S.DISCOVERED, S.OFFER),
        (S.TAILORED, S.OA),
        (S.APPLIED, S.TAILORED),
        (S.OFFER, S.ONSITE),
        (S.REJECTED, S.APPLIED),
        (S.ONSITE, S.SCREEN),
    ],
)
def test_illegal_transitions_raise_with_fix(a: S, b: S) -> None:
    assert not can_transition(a, b)
    with pytest.raises(InvalidTransitionError) as info:
        check_transition(a, b)
    err = info.value
    assert err.code == "invalid_transition"
    assert "--force" in err.fix
    assert err.details["from"] == a.value
    assert err.details["allowed"] == [s.value for s in allowed_targets(a)]


def test_force_overrides() -> None:
    check_transition(S.DISCOVERED, S.OA, force=True)


def test_ghosted_can_revive_and_rejected_is_terminal() -> None:
    assert can_transition(S.GHOSTED, S.SCREEN)
    assert allowed_targets(S.REJECTED) == []
    with pytest.raises(InvalidTransitionError) as info:
        check_transition(S.REJECTED, S.OFFER)
    assert "终态" in info.value.why


def test_accepts_plain_strings() -> None:
    assert can_transition("Applied", "OA")  # type: ignore[arg-type]
    assert allowed_targets("Onsite") == [S.OFFER, S.REJECTED, S.GHOSTED]  # type: ignore[arg-type]


def test_messages_name_each_status_once() -> None:
    """``已获 Offer`` already holds the English: never ``已获 Offer Offer``."""
    with pytest.raises(InvalidTransitionError) as info:
        check_transition(S.DISCOVERED, S.OFFER)
    err = info.value
    assert err.what == "不能把状态从 已发现 Discovered 改为 已获 Offer"
    assert "Offer Offer" not in f"{err.what} {err.why}"
    with pytest.raises(InvalidTransitionError) as info:
        check_transition(S.OFFER, S.ONSITE)
    assert info.value.why.startswith("已获 Offer 只能流转到")
