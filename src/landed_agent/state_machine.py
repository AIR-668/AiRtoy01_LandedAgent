"""Job status state machine (INTERFACES §2.2).

Happy path::

    Discovered → Tailored → Applied → {OA, Screen, Onsite} → Offer

``Discovered → Applied`` is legal too: the user applied on the job site with a résumé of their
own, without ``/tailor`` (``vault set-status <id> Applied``, or Gmail sync's application
confirmation). Any non-terminal status may move to ``Rejected`` or ``Ghosted``; a ghosted
application can come back to life when the company replies; an offer can still end as
``Rejected`` (declined or rescinded). Re-applying the current status is an allowed no-op.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from landed_agent.errors import InvalidTransitionError
from landed_agent.schemas import JobStatus
from landed_agent.ui import STATUS_TOKENS

__all__ = [
    "ALLOWED_TRANSITIONS",
    "MANUAL_OVERRIDE",
    "allowed_targets",
    "can_transition",
    "check_transition",
    "status_label",
]

#: What the timeline and the status history add to a change ``--force`` pushed through
#: (one wording everywhere). Notes written before Stage 9 keep the old ``(manual override)``.
MANUAL_OVERRIDE = "手动改，跳过了状态检查"

_S = JobStatus
_EXITS = frozenset({_S.REJECTED, _S.GHOSTED})

ALLOWED_TRANSITIONS: Mapping[JobStatus, frozenset[JobStatus]] = MappingProxyType(
    {
        # Applied: the user applied with a résumé of their own (no /tailor)
        _S.DISCOVERED: frozenset({_S.TAILORED, _S.APPLIED}) | _EXITS,
        _S.TAILORED: frozenset({_S.APPLIED}) | _EXITS,
        _S.APPLIED: frozenset({_S.OA, _S.SCREEN, _S.ONSITE}) | _EXITS,
        _S.OA: frozenset({_S.SCREEN, _S.ONSITE}) | _EXITS,
        _S.SCREEN: frozenset({_S.OA, _S.ONSITE}) | _EXITS,
        _S.ONSITE: frozenset({_S.OFFER}) | _EXITS,
        _S.OFFER: frozenset({_S.REJECTED}),
        _S.GHOSTED: frozenset({_S.OA, _S.SCREEN, _S.ONSITE, _S.OFFER, _S.REJECTED}),
        _S.REJECTED: frozenset(),
    }
)

_ORDER = list(JobStatus)


def allowed_targets(current: JobStatus) -> list[JobStatus]:
    """Return the statuses reachable from ``current`` in canonical order."""
    targets = ALLOWED_TRANSITIONS[JobStatus(current)]
    return [s for s in _ORDER if s in targets]


def can_transition(current: JobStatus, target: JobStatus) -> bool:
    """Return True when ``current → target`` is legal (same status counts as a legal no-op)."""
    current, target = JobStatus(current), JobStatus(target)
    return current == target or target in ALLOWED_TRANSITIONS[current]


def status_label(status: JobStatus) -> str:
    """``已发现 Discovered``: the full form without the emoji (§3.1), since this text is also
    printed in the terminal, where emoji are not used (§6.2). The English is left out when the
    Chinese already holds it (``已获 Offer``, never ``已获 Offer Offer``)."""
    token = STATUS_TOKENS.get(status.value)
    if token is None:
        return status.value
    if token.label_en in token.label_zh:
        return token.label_zh
    return f"{token.label_zh} {token.label_en}"


def check_transition(current: JobStatus, target: JobStatus, *, force: bool = False) -> None:
    """Raise :class:`InvalidTransitionError` unless the transition is legal or ``force`` is set.

    Args:
        current: Status the job is in now.
        target: Requested status.
        force: Manual override; callers must record it (the timeline adds :data:`MANUAL_OVERRIDE`).
    """
    if force or can_transition(current, target):
        return
    current, target = JobStatus(current), JobStatus(target)
    options = allowed_targets(current)
    readable = "、".join(status_label(s) for s in options) if options else "（无：这是终态）"
    raise InvalidTransitionError(
        f"不能把状态从 {status_label(current)} 改为 {status_label(target)}",
        why=f"{status_label(current)} 只能流转到：{readable}",
        fix=(
            "改成上面列出的状态之一；如果确实需要（例如手动纠错），"
            f"加上 --force，时间线会注明「{MANUAL_OVERRIDE}」"
        ),
        details={
            "from": current.value,
            "to": target.value,
            "allowed": [s.value for s in options],
        },
    )
