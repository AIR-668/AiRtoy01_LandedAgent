"""SubmitGuard: every edge of the apply state machine, headless and auto mode (pure Python)."""

from __future__ import annotations

import itertools
from datetime import UTC, datetime

import pytest

from landed_agent.submit_guard import (
    HARD_REASONS,
    REASON_LABELS,
    SOFT_REASONS,
    TERMINAL_STATES,
    TRANSITIONS,
    ApplyState,
    ApplyStateError,
    HeadlessApplyError,
    ReviewReason,
    SubmitBlockedError,
    SubmitGuard,
    is_headless,
)

S = ApplyState
R = ReviewReason
FIXED = datetime(2026, 12, 19, 9, 0, tzinfo=UTC)


def guard(mode: str = "assist", *, headless: bool = False) -> SubmitGuard:
    return SubmitGuard(mode, headless=headless, clock=lambda: FIXED)  # type: ignore[arg-type]


def reach(state: ApplyState, *, mode: str = "assist") -> SubmitGuard:
    """A guard in ``state`` reached along legal edges only."""
    g = guard(mode)
    if state is S.NAVIGATING:
        return g
    if state is S.ABORTED:
        g.abort()
        return g
    g.start_filling()
    if state is S.FILLING:
        return g
    g.require_review(R.FINAL_SUBMIT)
    if state is S.REVIEW_REQUIRED:
        return g
    g.decide("submit")
    g.begin_submit()
    if state is S.SUBMITTING:
        return g
    g.mark_submitted(confirmed=state is S.SUBMITTED)
    assert g.state is state
    return g


def attempt(g: SubmitGuard, target: ApplyState) -> None:
    """Try to move to ``target`` with the public API a caller would use."""
    if target is S.REVIEW_REQUIRED:
        g.require_review(R.FINAL_SUBMIT)
    elif target is S.SUBMITTING:
        if g.state is S.REVIEW_REQUIRED:
            g.decide("submit")
        g.begin_submit()
    elif target in (S.SUBMITTED, S.SUBMITTED_UNCONFIRMED):
        g.mark_submitted(confirmed=target is S.SUBMITTED)
    else:
        g.transition(target)


PAIRS = [
    (src, dst)
    for src, dst in itertools.product(ApplyState, ApplyState)
    if not (src is dst is S.REVIEW_REQUIRED)  # adding reasons to a review is not an edge
]


@pytest.mark.parametrize(("src", "dst"), PAIRS, ids=lambda s: s.value)
def test_every_edge_matches_the_transition_table(src: ApplyState, dst: ApplyState) -> None:
    g = reach(src)
    if dst in TRANSITIONS[src]:
        attempt(g, dst)
        assert g.state is dst
        assert g.history[-1].to_state is dst
    else:
        before = len(g.history)
        with pytest.raises((ApplyStateError, SubmitBlockedError)):
            attempt(g, dst)
        assert g.state is src
        assert len(g.history) == before


def test_terminal_states_have_no_edges() -> None:
    for state in TERMINAL_STATES:
        assert TRANSITIONS[state] == frozenset()
        assert reach(state).is_terminal
    assert not reach(S.REVIEW_REQUIRED).is_terminal


def test_reason_sets_and_labels_cover_every_reason() -> None:
    assert set(REASON_LABELS) == set(ReviewReason)
    assert HARD_REASONS.isdisjoint(SOFT_REASONS)
    assert R.FINAL_SUBMIT not in HARD_REASONS | SOFT_REASONS


def test_review_required_needs_require_review() -> None:
    g = reach(S.FILLING)
    with pytest.raises(ApplyStateError):
        g.transition(S.REVIEW_REQUIRED)


def test_invalid_mode_is_refused() -> None:
    with pytest.raises(ApplyStateError):
        SubmitGuard("yolo", headless=False)  # type: ignore[arg-type]


# ── assist mode: only the human's "submit" opens the gate ───────────────────────────────────


def test_can_submit_only_after_explicit_human_decision() -> None:
    g = reach(S.REVIEW_REQUIRED)
    assert not g.can_submit()
    with pytest.raises(SubmitBlockedError) as info:
        g.begin_submit()
    assert info.value.exit_code == 5
    assert g.state is S.REVIEW_REQUIRED
    g.decide("submit")
    assert g.can_submit()
    assert g.approved_by == "human"
    assert g.decision == "submit"
    g.begin_submit()
    assert g.state is S.SUBMITTING


@pytest.mark.parametrize("state", [S.NAVIGATING, S.FILLING, S.SUBMITTING, *TERMINAL_STATES])
def test_can_submit_is_false_outside_review(state: ApplyState) -> None:
    assert not reach(state).can_submit()


def test_review_without_final_submit_cannot_be_approved() -> None:
    g = reach(S.FILLING)
    g.require_review(R.OPEN_QUESTION)
    with pytest.raises(SubmitBlockedError, match="不是最终提交"):
        g.decide("submit")
    assert not g.can_submit()


def test_zero_reason_review_pauses_but_never_submits() -> None:
    g = reach(S.FILLING)
    g.require_review(note="no final button yet")
    assert g.state is S.REVIEW_REQUIRED
    assert g.open_reasons == frozenset()
    with pytest.raises(SubmitBlockedError):
        g.decide("submit")
    assert not g.can_submit()


@pytest.mark.parametrize("hard", sorted(HARD_REASONS))
def test_hard_reasons_block_the_decision_until_resolved(hard: ReviewReason) -> None:
    g = reach(S.FILLING)
    g.require_review(hard, R.FINAL_SUBMIT)
    with pytest.raises(SubmitBlockedError) as info:
        g.decide("submit")
    assert info.value.details["open_reasons"] == [hard]
    assert g.hard_reasons_open == {hard}
    g.resolve(hard)
    g.decide("submit")
    assert g.can_submit()


@pytest.mark.parametrize("soft", sorted(SOFT_REASONS))
def test_soft_reasons_are_acknowledged_by_the_decision(soft: ReviewReason) -> None:
    g = reach(S.FILLING)
    g.require_review(soft, R.FINAL_SUBMIT)
    g.decide("submit")
    assert g.can_submit()
    assert g.open_reasons == frozenset()
    assert g.history[-1].reasons == sorted({soft, R.FINAL_SUBMIT})


def test_new_reason_withdraws_the_approval() -> None:
    g = reach(S.REVIEW_REQUIRED)
    g.decide("submit")
    g.require_review(R.CAPTCHA, note="captcha appeared")
    assert not g.can_submit()
    assert g.approved_by is None
    g.resolve(R.CAPTCHA)
    assert not g.can_submit()  # resolving is not approving
    g.decide("submit")
    assert g.can_submit()


def test_final_submit_cannot_be_resolved_by_code() -> None:
    g = reach(S.REVIEW_REQUIRED)
    with pytest.raises(SubmitBlockedError):
        g.resolve(R.FINAL_SUBMIT)
    assert R.FINAL_SUBMIT in g.open_reasons


def test_resolve_outside_review_or_unknown_reason_is_a_no_op() -> None:
    g = reach(S.FILLING)
    g.resolve(R.CAPTCHA)
    g.require_review(R.FINAL_SUBMIT)
    g.resolve(R.LOGIN_REQUIRED)
    assert g.open_reasons == {R.FINAL_SUBMIT}


def test_edit_goes_back_to_filling_and_needs_a_new_decision() -> None:
    g = reach(S.REVIEW_REQUIRED)
    g.decide("submit")
    g.decide("edit")
    assert g.state is S.FILLING
    assert g.decision == "edit"
    assert not g.can_submit()
    g.require_review(R.FINAL_SUBMIT)
    assert not g.can_submit()
    g.decide("submit")
    assert g.can_submit()


def test_edit_outside_review_is_refused() -> None:
    with pytest.raises(ApplyStateError):
        reach(S.FILLING).decide("edit")


def test_unknown_decision_is_refused() -> None:
    with pytest.raises(ApplyStateError):
        reach(S.REVIEW_REQUIRED).decide("maybe")  # type: ignore[arg-type]


def test_abort_decision_and_abort_is_idempotent() -> None:
    g = reach(S.REVIEW_REQUIRED)
    g.decide("abort")
    assert g.state is S.ABORTED
    g.abort()
    assert g.state is S.ABORTED
    with pytest.raises(ApplyStateError):
        g.require_review(R.FINAL_SUBMIT)


def test_captcha_after_the_click_returns_to_review() -> None:
    g = reach(S.SUBMITTING)
    g.require_review(R.CAPTCHA, note="after the click")
    assert g.state is S.REVIEW_REQUIRED
    assert not g.can_submit()
    with pytest.raises(SubmitBlockedError):
        g.decide("submit")  # CAPTCHA open, and this review has no FINAL_SUBMIT


def test_unconfirmed_submit_is_final_and_never_becomes_submitted() -> None:
    g = reach(S.SUBMITTED_UNCONFIRMED)
    assert g.is_terminal
    for target in ApplyState:
        with pytest.raises((ApplyStateError, SubmitBlockedError)):
            attempt(g, target)
    assert g.state is S.SUBMITTED_UNCONFIRMED


def test_mark_submitted_needs_submitting() -> None:
    g = reach(S.REVIEW_REQUIRED)
    g.decide("submit")
    with pytest.raises(ApplyStateError):
        g.mark_submitted(confirmed=True)


# ── headless: never ─────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("mode", ["assist", "auto"])
def test_headless_can_never_submit(mode: str) -> None:
    g = guard(mode, headless=True)
    g.start_filling()
    g.require_review(R.FINAL_SUBMIT)
    assert not g.can_submit()
    with pytest.raises(HeadlessApplyError) as info:
        g.decide("submit")
    assert info.value.code == "headless_not_allowed"
    assert info.value.exit_code == 5
    with pytest.raises(HeadlessApplyError):
        g.begin_submit()
    assert g.state is S.REVIEW_REQUIRED
    assert g.approved_by is None


def test_headless_can_still_abort() -> None:
    g = guard(headless=True)
    g.start_filling()
    g.require_review(R.FINAL_SUBMIT)
    g.decide("abort")
    assert g.state is S.ABORTED


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1", True),
        ("true", True),
        ("yes", True),
        ("anything", True),
        ("", False),
        ("0", False),
        ("false", False),
        ("No", False),
        ("off", False),
    ],
)
def test_is_headless_parsing(value: str, expected: bool) -> None:
    assert is_headless({"LANDED_HEADLESS": value}) is expected


def test_is_headless_unset_and_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not is_headless({})
    monkeypatch.setenv("LANDED_HEADLESS", "1")
    assert is_headless()


# ── auto mode ───────────────────────────────────────────────────────────────────────────────


def test_auto_skips_final_submit_when_nothing_else_is_open() -> None:
    g = reach(S.REVIEW_REQUIRED, mode="auto")
    assert g.can_submit()
    assert g.approved_by == "auto"
    g.begin_submit()
    assert g.state is S.SUBMITTING


def test_assist_never_auto_approves() -> None:
    g = reach(S.REVIEW_REQUIRED, mode="assist")
    assert not g.can_submit()
    assert g.approved_by is None


@pytest.mark.parametrize("other", sorted(set(ReviewReason) - {R.FINAL_SUBMIT}))
def test_auto_pauses_when_any_other_reason_was_raised(other: ReviewReason) -> None:
    g = reach(S.FILLING, mode="auto")
    g.require_review(other, R.FINAL_SUBMIT)
    assert not g.can_submit()
    g.resolve(other)
    assert not g.can_submit()  # it was raised in this review: the human must decide
    g.decide("submit")
    assert g.can_submit()
    assert g.approved_by == "human"


def test_auto_still_pauses_on_captcha_even_in_a_later_review() -> None:
    g = reach(S.FILLING, mode="auto")
    g.require_review(R.CAPTCHA)
    g.resolve(R.CAPTCHA)
    g.decide("edit")
    g.require_review(R.FINAL_SUBMIT)
    assert g.review_reasons == {R.FINAL_SUBMIT}
    assert not g.can_submit()


def test_auto_without_final_submit_review_is_false() -> None:
    g = reach(S.FILLING, mode="auto")
    g.require_review()
    assert not g.can_submit()


# ── history and persistence ─────────────────────────────────────────────────────────────────


def test_history_records_every_step() -> None:
    g = reach(S.SUBMITTED)
    events = [(e.event, e.from_state, e.to_state) for e in g.history]
    assert events == [
        ("transition", S.NAVIGATING, S.FILLING),
        ("review", S.FILLING, S.REVIEW_REQUIRED),
        ("decision", S.REVIEW_REQUIRED, S.REVIEW_REQUIRED),
        ("transition", S.REVIEW_REQUIRED, S.SUBMITTING),
        ("transition", S.SUBMITTING, S.SUBMITTED),
    ]
    assert all(e.at == FIXED for e in g.history)


def test_round_trip_keeps_state_but_never_the_approval() -> None:
    g = reach(S.FILLING)
    g.require_review(R.OPEN_QUESTION, R.FINAL_SUBMIT)
    g.decide("submit")
    data = g.to_dict()
    assert data["approved_by"] == "human"
    restored = SubmitGuard.from_dict(data, headless=False)
    assert restored.state is S.REVIEW_REQUIRED
    assert restored.review_reasons == {R.OPEN_QUESTION, R.FINAL_SUBMIT}
    assert restored.approved_by is None
    assert not restored.can_submit()
    assert len(restored.history) == len(g.history)
    restored.decide("submit")
    assert restored.can_submit()


def test_round_trip_re_reads_headless() -> None:
    data = reach(S.REVIEW_REQUIRED).to_dict()
    assert "headless" not in data
    restored = SubmitGuard.from_dict(data, headless=True)
    with pytest.raises(HeadlessApplyError):
        restored.decide("submit")


def test_round_trip_keeps_captcha_memory_for_auto() -> None:
    g = reach(S.FILLING, mode="auto")
    g.require_review(R.CAPTCHA)
    g.resolve(R.CAPTCHA)
    g.decide("edit")
    g.require_review(R.FINAL_SUBMIT)
    restored = SubmitGuard.from_dict(g.to_dict(), headless=False)
    assert restored.mode == "auto"
    assert not restored.can_submit()


def test_from_dict_fills_a_missing_cycle_from_open_reasons() -> None:
    data = reach(S.REVIEW_REQUIRED).to_dict()
    data["review_reasons"] = []
    restored = SubmitGuard.from_dict(data, headless=False)
    assert restored.review_reasons == {R.FINAL_SUBMIT}


@pytest.mark.parametrize(
    "broken",
    [
        {"state": "LAUNCHED"},
        {"state": "REVIEW_REQUIRED", "open_reasons": ["PLEASE_SUBMIT"]},
        {"state": "FILLING", "history": [{"event": "nope"}]},
    ],
)
def test_from_dict_rejects_corrupt_data(broken: dict[str, object]) -> None:
    with pytest.raises(ApplyStateError) as info:
        SubmitGuard.from_dict(broken, headless=False)
    assert info.value.code == "invalid_apply_state"
