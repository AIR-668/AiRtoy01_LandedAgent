"""SubmitGuard: the state machine that decides whether an application may be submitted.

Iron rule 4 lives here. ``can_submit()`` is ``True`` only when all of these hold:

* the run is not headless (``LANDED_HEADLESS``; checked again whenever a guard is loaded);
* the guard is in ``REVIEW_REQUIRED`` and that review contains ``FINAL_SUBMIT``;
* no review reason is still open, and either a human explicitly decided ``"submit"``, or the
  mode is ``auto`` and the review never had any reason besides ``FINAL_SUBMIT`` (and no CAPTCHA
  was seen during the whole session: ``auto`` still pauses on CAPTCHA).

States::

    NAVIGATING → FILLING → REVIEW_REQUIRED → SUBMITTING → SUBMITTED
                                    ↑   ↓          ↓ ↘
                                 (edit/back)   REVIEW_REQUIRED   SUBMITTED_UNCONFIRMED
    NAVIGATING / FILLING / REVIEW_REQUIRED → ABORTED

SUBMITTING cannot be aborted: once the click may have happened, the only exits are SUBMITTED,
SUBMITTED_UNCONFIRMED or (the page asked for more) REVIEW_REQUIRED.

Hard reasons (CAPTCHA, LOGIN_REQUIRED, ACCOUNT_CREATION, UNKNOWN_REQUIRED_FIELD) describe the
page; they are cleared only by :meth:`SubmitGuard.resolve` after the caller re-checked the page.
Soft reasons (OPEN_QUESTION, UPLOAD_FAILED) were shown to the human in the review packet, so the
human's ``"submit"`` decision acknowledges them together with FINAL_SUBMIT.

``SUBMITTED_UNCONFIRMED`` (the click happened but no confirmation page was seen) is terminal and
is never recorded as Applied.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, ClassVar, Literal

from pydantic import BaseModel

from landed_agent.errors import ConfirmationRequired, LandedError
from landed_agent.runtime import HEADLESS_ENV, is_headless

__all__ = [
    "HARD_REASONS",
    "HEADLESS_ENV",
    "SOFT_REASONS",
    "TERMINAL_STATES",
    "TRANSITIONS",
    "ApplyMode",
    "ApplyState",
    "ApplyStateError",
    "Decision",
    "GuardEvent",
    "HeadlessApplyError",
    "ReviewReason",
    "SubmitBlockedError",
    "SubmitGuard",
    "is_headless",
]


ApplyMode = Literal["assist", "auto"]
Decision = Literal["submit", "edit", "abort"]


class ApplyState(StrEnum):
    """Where an assisted application is."""

    NAVIGATING = "NAVIGATING"
    FILLING = "FILLING"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    SUBMITTING = "SUBMITTING"
    SUBMITTED = "SUBMITTED"
    SUBMITTED_UNCONFIRMED = "SUBMITTED_UNCONFIRMED"
    ABORTED = "ABORTED"


class ReviewReason(StrEnum):
    """Why the guard paused for the human."""

    CAPTCHA = "CAPTCHA"
    LOGIN_REQUIRED = "LOGIN_REQUIRED"
    ACCOUNT_CREATION = "ACCOUNT_CREATION"
    OPEN_QUESTION = "OPEN_QUESTION"
    UNKNOWN_REQUIRED_FIELD = "UNKNOWN_REQUIRED_FIELD"
    UPLOAD_FAILED = "UPLOAD_FAILED"
    FINAL_SUBMIT = "FINAL_SUBMIT"


#: Page conditions that block submitting until a re-check shows they are gone.
HARD_REASONS: frozenset[ReviewReason] = frozenset(
    {
        ReviewReason.CAPTCHA,
        ReviewReason.LOGIN_REQUIRED,
        ReviewReason.ACCOUNT_CREATION,
        ReviewReason.UNKNOWN_REQUIRED_FIELD,
    }
)
#: Reasons a human acknowledges by deciding "submit" after seeing them in the review.
SOFT_REASONS: frozenset[ReviewReason] = frozenset(
    {ReviewReason.OPEN_QUESTION, ReviewReason.UPLOAD_FAILED}
)

TERMINAL_STATES: frozenset[ApplyState] = frozenset(
    {ApplyState.SUBMITTED, ApplyState.SUBMITTED_UNCONFIRMED, ApplyState.ABORTED}
)

TRANSITIONS: Mapping[ApplyState, frozenset[ApplyState]] = {
    ApplyState.NAVIGATING: frozenset(
        {ApplyState.FILLING, ApplyState.REVIEW_REQUIRED, ApplyState.ABORTED}
    ),
    ApplyState.FILLING: frozenset({ApplyState.REVIEW_REQUIRED, ApplyState.ABORTED}),
    ApplyState.REVIEW_REQUIRED: frozenset(
        {
            ApplyState.NAVIGATING,
            ApplyState.FILLING,
            ApplyState.SUBMITTING,
            ApplyState.ABORTED,
        }
    ),
    ApplyState.SUBMITTING: frozenset(
        {
            ApplyState.SUBMITTED,
            ApplyState.SUBMITTED_UNCONFIRMED,
            ApplyState.REVIEW_REQUIRED,
        }
    ),
    ApplyState.SUBMITTED: frozenset(),
    ApplyState.SUBMITTED_UNCONFIRMED: frozenset(),
    ApplyState.ABORTED: frozenset(),
}

REASON_LABELS: Mapping[ReviewReason, str] = {
    ReviewReason.CAPTCHA: "页面有验证码，需要你在 Chrome 窗口里完成",
    ReviewReason.LOGIN_REQUIRED: "需要先登录招聘网站",
    ReviewReason.ACCOUNT_CREATION: "需要先注册招聘网站账号",
    ReviewReason.OPEN_QUESTION: "有开放式问题需要你确认答案",
    ReviewReason.UNKNOWN_REQUIRED_FIELD: "有必填项在投递资料里找不到答案",
    ReviewReason.UPLOAD_FAILED: "简历没有上传成功",
    ReviewReason.FINAL_SUBMIT: "最终提交前需要你确认",
}


class ApplyStateError(LandedError):
    """An illegal SubmitGuard transition (a programming or ordering error)."""

    code = "invalid_apply_state"
    title = "投递流程状态不对"


class SubmitBlockedError(ConfirmationRequired):
    """Submitting is not allowed right now (exit code 5)."""

    code = "submit_blocked"
    title = "现在还不能提交"


class HeadlessApplyError(ConfirmationRequired):
    """Applications never run unattended (``LANDED_HEADLESS``)."""

    code = "headless_not_allowed"
    title = "需要你本人操作"


def headless_error(job_id: str = "", *, command: str | None = None) -> HeadlessApplyError:
    """The error raised by every apply entry point in a headless run.

    ``command`` names the command the user should run themselves (default: ``landed apply
    start <job_id>`` or ``/apply``).
    """
    ref = job_id or "<job_id>"
    if command:
        fix = f"在你自己的终端里运行 `{command}`（不要设置 {HEADLESS_ENV}）。"
    else:
        fix = (
            f"在你自己的终端里运行 `landed apply start {ref}`，或在 Claude Code 里用 "
            f"`/apply {ref}`（两种都不要设置 {HEADLESS_ENV}）。"
        )
    return HeadlessApplyError(
        "无人值守（定时任务）模式下不会投递任何申请。",
        why=f"{HEADLESS_ENV} 已设置：投递必须由你本人在场确认（铁律 4）。",
        fix=fix,
    )


class GuardEvent(BaseModel):
    """One entry of the guard history (no personal data: notes are fixed strings)."""

    at: datetime
    event: Literal["transition", "review", "resolve", "decision"]
    from_state: ApplyState
    to_state: ApplyState
    reasons: list[ReviewReason] = []
    note: str = ""


def _utcnow() -> datetime:
    return datetime.now(UTC)


class SubmitGuard:
    """Validated apply state machine with a history (see the module docstring).

    Args:
        mode: ``"assist"`` (default, the human always confirms the final submit) or ``"auto"``.
        headless: an unattended run; ``can_submit()`` is then always ``False``.
        clock: returns "now" (tests).
        job_id: named in the fix commands of the errors (``landed apply start <job_id>``).
    """

    HARD_REASONS: ClassVar[frozenset[ReviewReason]] = HARD_REASONS
    SOFT_REASONS: ClassVar[frozenset[ReviewReason]] = SOFT_REASONS

    def __init__(
        self,
        mode: ApplyMode = "assist",
        *,
        headless: bool,
        clock: Callable[[], datetime] | None = None,
        job_id: str = "",
    ) -> None:
        if mode not in ("assist", "auto"):
            raise ApplyStateError(
                f"APPLY_MODE 的值 `{mode}` 无效",
                why="只支持 assist（默认，最终提交必须你确认）和 auto。",
                fix="在 `.env` 中把 APPLY_MODE 设为 assist。",
                code="config_error",
            )
        self._mode: ApplyMode = mode
        self._headless = bool(headless)
        self._clock = clock or _utcnow
        self._state = ApplyState.NAVIGATING
        self._open: set[ReviewReason] = set()
        self._cycle: set[ReviewReason] = set()
        self._captcha_seen = False
        self._approved_by: Literal["human", "auto"] | None = None
        self._decision: Decision | None = None
        self._history: list[GuardEvent] = []
        self._job_id = job_id

    def _cmd(self, verb: str) -> str:
        """A copyable ``landed apply <verb> <job_id>`` for error messages."""
        return f"`landed apply {verb} {self._job_id or '<job_id>'}`"

    # ── read-only view ───────────────────────────────────────────────────────────────────────
    @property
    def job_id(self) -> str:
        """The job this guard protects (``""`` when not given)."""
        return self._job_id

    @property
    def mode(self) -> ApplyMode:
        """``assist`` or ``auto``."""
        return self._mode

    @property
    def headless(self) -> bool:
        """True for unattended runs (never submit)."""
        return self._headless

    @property
    def state(self) -> ApplyState:
        """The current state."""
        return self._state

    @property
    def open_reasons(self) -> frozenset[ReviewReason]:
        """Review reasons not resolved yet."""
        return frozenset(self._open)

    @property
    def review_reasons(self) -> frozenset[ReviewReason]:
        """Every reason raised since the current review started."""
        return frozenset(self._cycle)

    @property
    def decision(self) -> Decision | None:
        """The last human decision (``submit`` / ``edit`` / ``abort``), if any."""
        return self._decision

    @property
    def approved_by(self) -> Literal["human", "auto"] | None:
        """Who approved the final submit of the current review."""
        if self._approved_by is None and self._auto_eligible():
            return "auto"
        return self._approved_by

    @property
    def history(self) -> tuple[GuardEvent, ...]:
        """Every event, oldest first."""
        return tuple(self._history)

    @property
    def is_terminal(self) -> bool:
        """True in SUBMITTED, SUBMITTED_UNCONFIRMED and ABORTED."""
        return self._state in TERMINAL_STATES

    @property
    def hard_reasons_open(self) -> frozenset[ReviewReason]:
        """Open reasons that only a page re-check can clear."""
        return frozenset(self._open & HARD_REASONS)

    # ── helpers ──────────────────────────────────────────────────────────────────────────────
    def _log(
        self,
        event: Literal["transition", "review", "resolve", "decision"],
        before: ApplyState,
        reasons: set[ReviewReason] | frozenset[ReviewReason] = frozenset(),
        note: str = "",
    ) -> None:
        self._history.append(
            GuardEvent(
                at=self._clock(),
                event=event,
                from_state=before,
                to_state=self._state,
                reasons=sorted(reasons),
                note=note,
            )
        )

    def _auto_eligible(self) -> bool:
        return (
            self._mode == "auto"
            and not self._headless
            and self._state is ApplyState.REVIEW_REQUIRED
            and not self._captcha_seen
            and self._cycle == {ReviewReason.FINAL_SUBMIT}
            and self._open == {ReviewReason.FINAL_SUBMIT}
        )

    def _leave_review(self) -> None:
        self._open.clear()
        self._cycle.clear()
        self._approved_by = None

    # ── transitions ──────────────────────────────────────────────────────────────────────────
    def transition(self, target: ApplyState, *, note: str = "") -> None:
        """Move to ``target`` along a legal edge (raises :class:`ApplyStateError` otherwise).

        Entering REVIEW_REQUIRED goes through :meth:`require_review`, SUBMITTING through
        :meth:`begin_submit` and the submitted states through :meth:`mark_submitted`, so the
        safety checks can never be skipped.
        """
        target = ApplyState(target)
        if target is ApplyState.REVIEW_REQUIRED:
            msg = "use require_review() to enter REVIEW_REQUIRED"
            raise ApplyStateError(
                "进入人工确认必须说明原因", why=msg, fix="调用 require_review(reason…)。"
            )
        if target is ApplyState.SUBMITTING:
            self.begin_submit(note=note)
            return
        if target in (ApplyState.SUBMITTED, ApplyState.SUBMITTED_UNCONFIRMED):
            self.mark_submitted(confirmed=target is ApplyState.SUBMITTED, note=note)
            return
        self._move(target, note=note)

    def _move(self, target: ApplyState, *, note: str = "") -> None:
        before = self._state
        if target not in TRANSITIONS[before]:
            allowed = ", ".join(sorted(TRANSITIONS[before])) or "（无，流程已结束）"
            raise ApplyStateError(
                f"投递流程不能从 {before.value} 进入 {target.value}",
                why=f"{before.value} 之后只能进入：{allowed}",
                fix=f"重新运行 {self._cmd('start')} 开始新的一轮。",
                details={"from": before.value, "to": target.value},
            )
        if before is ApplyState.REVIEW_REQUIRED:
            self._leave_review()
        self._state = target
        self._log("transition", before, note=note)

    def start_filling(self, *, note: str = "") -> None:
        """NAVIGATING (or REVIEW_REQUIRED after "edit") → FILLING."""
        self._move(ApplyState.FILLING, note=note)

    def require_review(self, *reasons: ReviewReason, note: str = "") -> None:
        """Pause for the human with ``reasons`` (enters REVIEW_REQUIRED or adds to it).

        Any new reason withdraws an earlier approval: the human must look again. Without any
        reason the guard still pauses (e.g. no final submit button yet), but such a review is
        not a final-submit review, so it can never be approved.
        """
        added = {ReviewReason(r) for r in reasons}
        before = self._state
        if before is not ApplyState.REVIEW_REQUIRED:
            if ApplyState.REVIEW_REQUIRED not in TRANSITIONS[before]:
                raise ApplyStateError(
                    f"投递流程在 {before.value} 状态不能进入人工确认",
                    why="流程已经结束。",
                    fix=f"重新运行 {self._cmd('start')}。",
                    details={"from": before.value, "to": ApplyState.REVIEW_REQUIRED.value},
                )
            self._leave_review()
            self._state = ApplyState.REVIEW_REQUIRED
        self._open |= added
        self._cycle |= added
        if ReviewReason.CAPTCHA in added:
            self._captcha_seen = True
        self._approved_by = None
        self._decision = None
        self._log("review", before, added, note)

    def resolve(self, reason: ReviewReason, *, note: str = "") -> None:
        """Clear one open reason after the caller re-checked the page.

        ``FINAL_SUBMIT`` cannot be resolved here: only :meth:`decide` (``"submit"``) or the
        ``auto`` rule can approve the final submit.
        """
        reason = ReviewReason(reason)
        if reason is ReviewReason.FINAL_SUBMIT:
            raise SubmitBlockedError(
                "最终提交只能由你本人确认",
                why="FINAL_SUBMIT 不能被程序自动解除。",
                fix="在确认界面选择「提交」（Claude Code 里是 `/apply` 的确认步骤）。",
            )
        if self._state is not ApplyState.REVIEW_REQUIRED or reason not in self._open:
            return
        self._open.discard(reason)
        self._log("resolve", self._state, {reason}, note)

    def decide(self, decision: Decision, *, note: str = "") -> None:
        """Record the human's choice on the current review.

        * ``"submit"`` — needs FINAL_SUBMIT in this review and no open hard reason; it approves
          the final submit and acknowledges the soft reasons shown in the review.
        * ``"edit"`` — back to FILLING (approval withdrawn).
        * ``"abort"`` — ABORTED.

        Raises:
            SubmitBlockedError: ``"submit"`` while headless, outside a final review, or with an
                open hard reason (``details["open_reasons"]``).
        """
        if decision == "abort":
            self._decision = "abort"
            self.abort(note=note or "human decided to abort")
            return
        if decision == "edit":
            if self._state is not ApplyState.REVIEW_REQUIRED:
                raise ApplyStateError(
                    "只有在人工确认阶段才能选择「修改」", fix="重新运行 `landed apply start`。"
                )
            self._move(ApplyState.FILLING, note=note or "human decided to edit")
            self._decision = "edit"
            return
        if decision != "submit":
            raise ApplyStateError(f"未知的选择：{decision}", fix="只能是 submit / edit / abort。")
        if self._headless:
            raise headless_error(self._job_id)
        if self._state is not ApplyState.REVIEW_REQUIRED:
            raise SubmitBlockedError(
                f"投递流程处于 {self._state.value}，不能提交",
                why="只有停在最终确认界面时才能提交。",
                fix=f"重新运行 {self._cmd('start')}，看完确认界面后再提交。",
                details={"state": self._state.value},
            )
        if ReviewReason.FINAL_SUBMIT not in self._cycle:
            raise SubmitBlockedError(
                "这一轮确认不是最终提交确认",
                why="页面上还没有找到最终的提交按钮（例如多步表单还在中间步骤）。",
                fix=f"在求职 Chrome 窗口里完成前面的步骤后，重新运行 {self._cmd('start')}。",
                details={"open_reasons": sorted(self._open)},
            )
        hard = self._open & HARD_REASONS
        if hard:
            labels = "；".join(REASON_LABELS[r] for r in sorted(hard))
            raise SubmitBlockedError(
                "还有需要你先在 Chrome 里处理的事项，所以没有提交",
                why=labels,
                fix=f"在求职 Chrome 窗口里处理完后，重新运行 {self._cmd('start')} 再确认。",
                details={"open_reasons": sorted(hard)},
            )
        acknowledged = set(self._open)
        self._open.clear()
        self._approved_by = "human"
        self._decision = "submit"
        self._log("decision", self._state, acknowledged, note or "human decided to submit")

    def can_submit(self) -> bool:
        """True only when the final submit is approved and nothing is open (never headless)."""
        if self._headless or self._state is not ApplyState.REVIEW_REQUIRED:
            return False
        if ReviewReason.FINAL_SUBMIT not in self._cycle:
            return False
        if self._approved_by == "human":
            return not self._open
        return self._auto_eligible()

    def begin_submit(self, *, note: str = "") -> None:
        """REVIEW_REQUIRED → SUBMITTING; raises :class:`SubmitBlockedError` unless allowed."""
        if self._headless:
            raise headless_error(self._job_id)
        if not self.can_submit():
            open_reasons = sorted(self._open)
            raise SubmitBlockedError(
                "还没有得到你的明确确认，所以没有提交",
                why="最终提交需要你在确认界面选择「提交」"
                + (f"；仍未解决：{', '.join(open_reasons)}" if open_reasons else "")
                + "。",
                fix=f"运行 {self._cmd('start')} 查看确认界面，确认后再提交。",
                details={"state": self._state.value, "open_reasons": open_reasons},
            )
        approved = self.approved_by
        self._move(ApplyState.SUBMITTING, note=note or f"approved by {approved}")
        self._approved_by = approved

    def mark_submitted(self, *, confirmed: bool, note: str = "") -> None:
        """SUBMITTING → SUBMITTED (confirmation page seen) or SUBMITTED_UNCONFIRMED."""
        if self._state is not ApplyState.SUBMITTING:
            raise ApplyStateError(
                f"投递流程处于 {self._state.value}，不能记为已提交",
                why="只有点击提交之后（SUBMITTING）才能记录结果。",
                details={"state": self._state.value},
            )
        target = ApplyState.SUBMITTED if confirmed else ApplyState.SUBMITTED_UNCONFIRMED
        self._move(target, note=note)

    def abort(self, *, note: str = "") -> None:
        """NAVIGATING / FILLING / REVIEW_REQUIRED → ABORTED (a no-op when already ABORTED).

        Raises:
            ApplyStateError: from SUBMITTING (the click may have happened) or another final state.
        """
        if self._state is ApplyState.ABORTED:
            return
        self._move(ApplyState.ABORTED, note=note or "aborted")

    # ── persistence (start and submit are separate CLI processes) ────────────────────────────
    def to_dict(self) -> dict[str, Any]:
        """A JSON-safe snapshot (``headless`` is not stored: it is re-read on load)."""
        return {
            "mode": self._mode,
            "state": self._state.value,
            "open_reasons": sorted(self._open),
            "review_reasons": sorted(self._cycle),
            "captcha_seen": self._captcha_seen,
            "approved_by": self._approved_by,
            "decision": self._decision,
            "job_id": self._job_id,
            "history": [e.model_dump(mode="json") for e in self._history],
        }

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, Any],
        *,
        headless: bool,
        clock: Callable[[], datetime] | None = None,
    ) -> SubmitGuard:
        """Rebuild a guard saved by :meth:`to_dict`.

        A stored approval is never restored: the human decision belongs to the process that
        verified it (``submit_application`` proves it with the one-time nonce).
        """
        job_id = str(data.get("job_id") or "")
        guard = cls(data.get("mode", "assist"), headless=headless, clock=clock, job_id=job_id)
        try:
            guard._state = ApplyState(data.get("state", ApplyState.NAVIGATING))
            guard._open = {ReviewReason(r) for r in data.get("open_reasons", [])}
            guard._cycle = {ReviewReason(r) for r in data.get("review_reasons", [])}
            guard._captcha_seen = bool(data.get("captcha_seen", False))
            guard._history = [GuardEvent.model_validate(e) for e in data.get("history", [])]
        except (ValueError, TypeError) as exc:
            raise ApplyStateError(
                "保存的投递状态已损坏",
                why=f"{type(exc).__name__}",
                fix=f"运行 {guard._cmd('abort')}，再重新 {guard._cmd('start')}。",
            ) from exc
        if guard._state is ApplyState.REVIEW_REQUIRED and not guard._cycle:
            guard._cycle = set(guard._open)
        return guard
