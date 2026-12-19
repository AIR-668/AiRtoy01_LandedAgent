"""Tailored résumé models (INTERFACES §4).

A :class:`TailoredResume` is the drafter's output for one job (stored at
``vault/.landed/tailored/<job_id>.json``). Every line cites the Master Résumé facts it rewords
(``source_fact_ids``); :func:`landed_agent.fact_audit.audit` verifies those citations before any
PDF is rendered. The models are strict (unknown keys are rejected) so a typo such as
``"source_facts"`` fails loudly instead of silently dropping the citation.

Every string is a :data:`~landed_agent.fact_bank.CleanStr`: NFKC-normalised and free of
invisible / bidi / homoglyph characters, so the text the audit checks is the text the PDF shows.
``job_id`` and ``template`` are used in file paths and are restricted to lower-case slugs.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from landed_agent.fact_bank import CleanStr, Contact

__all__ = [
    "JOB_ID_PATTERN",
    "TEMPLATE_PATTERN",
    "SectionName",
    "TailoredBullet",
    "TailoredEntry",
    "TailoredResume",
    "TailoredSection",
    "TailoredSkillGroup",
]

SectionName = Literal["Experience", "Projects", "Education", "Certifications", "Awards"]
JOB_ID_PATTERN = r"^[a-z0-9][a-z0-9-]*$"
TEMPLATE_PATTERN = r"^[a-z0-9][a-z0-9_-]*$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TailoredBullet(_Strict):
    """One rewritten line and the fact IDs it is based on.

    ``priority``: 1 keep · 2 normal · 3 drop first when fitting the page.
    """

    text: CleanStr = Field(min_length=1)
    source_fact_ids: list[CleanStr] = Field(min_length=1)
    priority: int = Field(default=2, ge=1, le=3)


class TailoredEntry(_Strict):
    """A job / project / degree; the header must equal the Master Résumé entry exactly."""

    entry_id: CleanStr = Field(min_length=1)
    title: CleanStr
    org: CleanStr
    location: CleanStr | None = None
    start: CleanStr | None = None
    end: CleanStr | None = None
    bullets: list[TailoredBullet] = Field(default_factory=list)


class TailoredSection(_Strict):
    """A résumé section: ``entries`` for Experience-style sections, ``items`` for list sections."""

    name: SectionName
    entries: list[TailoredEntry] = Field(default_factory=list)
    items: list[TailoredBullet] = Field(default_factory=list)


class TailoredSkillGroup(_Strict):
    """A skills line (``label: item, item``); every item must come from the cited skill facts."""

    label: CleanStr = Field(min_length=1)
    items: list[CleanStr] = Field(min_length=1)
    source_fact_ids: list[CleanStr] = Field(min_length=1)


#: A JD keyword the drafter targets. JD text is untrusted (iron rule 9) and keywords are written
#: into the job note's ATS table, so they must be one short line without markup characters.
Keyword = Annotated[CleanStr, Field(min_length=1, max_length=60, pattern=r"^[^\r\n<>]+$")]


class TailoredResume(_Strict):
    """The tailored résumé for one job."""

    job_id: str = Field(min_length=1, pattern=JOB_ID_PATTERN)
    template: str = Field(default="modern_clean", pattern=TEMPLATE_PATTERN)
    contact: Contact
    headline: CleanStr | None = None
    summary: list[TailoredBullet] = Field(default_factory=list)
    sections: list[TailoredSection]
    skills: list[TailoredSkillGroup] = Field(default_factory=list)
    target_keywords: list[Keyword] = Field(default_factory=list, max_length=40)
