"""Shared data schemas.

Stage 1 only defines the canonical enums; Stage 2 adds the pydantic models for vault notes.
Enum values are the canonical English labels used in frontmatter, Excel and the terminal.
"""

from __future__ import annotations

from enum import StrEnum

__all__ = ["JobStatus", "Tier"]


class JobStatus(StrEnum):
    """Lifecycle status of a job application (see INTERFACES §2.2 for the state machine)."""

    DISCOVERED = "Discovered"
    TAILORED = "Tailored"
    APPLIED = "Applied"
    OA = "OA"
    SCREEN = "Screen"
    ONSITE = "Onsite"
    OFFER = "Offer"
    REJECTED = "Rejected"
    GHOSTED = "Ghosted"


class Tier(StrEnum):
    """Priority tier derived from the match score."""

    A = "A"
    B = "B"
    C = "C"
    SKIP = "Skip"
