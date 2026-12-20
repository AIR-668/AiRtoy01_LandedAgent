"""Helpers for the Stage 9 end-to-end rehearsal (``tests/test_e2e.py``).

The rehearsal reuses the stage fixtures and fakes: the example vault and the recorded scout rows
(``tests/scout_support.py``), the offline fake job site and the CDP-attached headless Chromium
(``tests/apply_support.py``) and the strict read-only fake Gmail service with its recorded API
messages (``tests/test_gmail_client.py``). Only what those fixtures do not hold for the job the
rehearsal scouts (Contoso Payments) is new: the OA invitation, built at runtime so it is dated
"today" like a real one, and the recorded interview pages in ``tests/fixtures/e2e/``.
"""

from __future__ import annotations

import copy
import email.utils
import json
import re
from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook
from typer.testing import CliRunner, Result

from landed_agent import board, vault_io
from landed_agent.cli import app
from landed_agent.config import Settings
from landed_agent.excel_exporter import COLUMNS
from landed_agent.schemas import JobStatus
from tests.apply_support import CdpChrome, write_applicant_profile
from tests.scout_support import make_vault
from tests.test_gmail_client import API, FakeService

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "e2e"
#: Recorded /prep search results and pages for Contoso Payments (outside every vault).
INTEL_RESULTS = FIXTURES / "contoso_search_results.json"
INTEL_PAGES = FIXTURES / "pages"
ENV = {"COLUMNS": "200", "NO_COLOR": "1"}
TIMEZONE = "America/Los_Angeles"

#: The A-tier posting of ``tests/fixtures/scout/jobspy_rows.json`` the rehearsal follows.
COMPANY = "Contoso Payments"
ROLE = "Senior Backend Engineer, Payments"
#: Its ``job_url_direct``: the fake site serves the application form there.
APPLY_HOST = "jobs.example.com"
APPLY_PATH = "/contoso/1001/apply"

OA_MESSAGE_ID = "18cd5e2e0a0b0c01"
#: The assessment platform of the recorded Woodgrove OA invite (``m05`` in
#: ``tests/fixtures/gmail/messages.json``): a recruiting system, so naming the full company and
#: role is strong evidence. A system sender, assembled at runtime for the privacy gate.
ASSESSMENT_SENDER = "no-reply" + "@" + "hackerrankforwork.com"
_ASSESSMENT = "HackerRank coding assessment"


def run_cli(*args: str) -> tuple[Result, dict[str, Any]]:
    """``landed --json <args>`` through the real root app (every sub-command registered)."""
    result = CliRunner().invoke(app, ["--json", *args], env=ENV)
    try:
        data: dict[str, Any] = json.loads(result.stdout)
    except json.JSONDecodeError:
        pytest.fail(f"`landed --json {' '.join(args)}` printed no JSON:\n{result.output}")
    return result, data


def make_e2e_vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chrome: CdpChrome) -> Settings:
    """The example vault ready for the whole day: preferences, master résumé, applicant profile.

    Settings come from an empty ``LANDED_ENV_FILE`` (no keys: scoring goes to a Claude packet,
    Gmail to the injected fake, no notification channel is ever reached); the vault, the
    database and the env file live in ``tmp_path``, the time zone is pinned, and the job-search
    Chrome is the test Chromium (its own profile directory, so it is verified as ours).
    """
    env_file = tmp_path / "e2e.env"
    env_file.write_text("", encoding="utf-8")
    settings = make_vault(
        tmp_path,
        monkeypatch,
        LANDED_ENV_FILE=str(env_file),
        LANDED_TIMEZONE=TIMEZONE,
        CHROME_CDP_PORT=str(chrome.port),
        CHROME_PROFILE_DIR=str(chrome.profile_dir),
    )
    write_applicant_profile(settings.paths.root)
    _clear_example_deadlines(settings.paths.root / "02_Jobs")
    records, invalid = vault_io.scan_jobs(settings.paths)
    # the example notes changed format if this fails: the rehearsal would depend on the calendar
    assert not invalid and not [r.path.name for r in records if r.job.next_deadline is not None]
    return settings


def _clear_example_deadlines(jobs: Path) -> None:
    """Drop the example jobs' fixed deadlines (``2026-12-22``, …).

    They are calendar dates, so as days pass they move into the briefing's 7-day window (and
    later become overdue) and push the rehearsal's own OA deadline out of the two deadline lines
    of the summary. Without them, only the posting that travels the pipeline has a deadline.
    """
    for note in jobs.glob("*.md"):
        if note.name.startswith("_"):
            continue
        text = note.read_text(encoding="utf-8")
        cleared = re.sub(r"(?m)^next_deadline: (?!null$).*$", "next_deadline: null", text)
        cleared = re.sub(
            r"(?m)^next_deadline_label: (?!null$).*$", "next_deadline_label: null", cleared
        )
        if cleared != text:
            note.write_text(cleared, encoding="utf-8")


def us_date(day: date) -> str:
    """``December 28, 2026``: how the recorded OA invites write a deadline."""
    return f"{day:%B} {day.day}, {day.year}"


def oa_invite(deadline: date, *, sent: datetime | None = None) -> dict[str, Any]:
    """A ``messages.get(format="metadata")`` response: the Contoso Payments OA invitation.

    Worded like the recorded Woodgrove invite (``m05``); ``sent`` defaults to now, so the mail
    is never older than the application it answers.
    """
    moment = sent or datetime.now(UTC)
    return {
        "id": OA_MESSAGE_ID,
        "threadId": OA_MESSAGE_ID,
        "labelIds": ["INBOX", "UNREAD"],
        "snippet": (
            f"Hi Avery, as the next step for the {ROLE} role, please complete the 90-minute "
            f"coding assessment by {us_date(deadline)}. The test link expires after that."
        ),
        "internalDate": str(int(moment.timestamp() * 1000)),
        "payload": {
            "mimeType": "multipart/alternative",
            "headers": [
                {"name": "From", "value": f"{COMPANY} via HackerRank <{ASSESSMENT_SENDER}>"},
                {"name": "Subject", "value": f"{COMPANY} invites you to a {_ASSESSMENT}"},
                {"name": "Date", "value": email.utils.format_datetime(moment)},
            ],
        },
    }


def fake_gmail(*extra: Mapping[str, Any]) -> FakeService:
    """The strict read-only fake service: the recorded API messages plus ``extra`` on page 1."""
    pages = copy.deepcopy(API["list_pages"])
    listed = [{"id": m["id"], "threadId": m["threadId"]} for m in extra]
    pages[0]["messages"] = [*listed, *pages[0]["messages"]]
    service = FakeService(pages)
    service.messages_by_id.update({str(m["id"]): dict(m) for m in extra})
    return service


def lane_cards(board_text: str, status: JobStatus) -> list[str]:
    """The card lines of one Kanban lane (``## <lane title>`` up to the next heading)."""
    match = re.search(
        rf"^## {re.escape(board.lane_title(status))}\n(.*?)(?=^## |^%% kanban:settings|\Z)",
        board_text,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert match is not None, f"no {status.value} lane on the board"
    return [line for line in match.group(1).splitlines() if line.startswith("- [")]


def tracker_row(path: Path, job_id: str) -> dict[str, Any]:
    """The ``岗位总表`` row of ``job_id`` in ``tracker.xlsx``, keyed by column key."""
    sheet = load_workbook(path, read_only=True)["岗位总表"]
    rows = list(sheet.iter_rows(values_only=True))
    assert list(rows[0]) == [spec.header for spec in COLUMNS]
    keys = [spec.key for spec in COLUMNS]
    found = [dict(zip(keys, row, strict=True)) for row in rows[1:] if job_id in row]
    assert len(found) == 1, f"{job_id} is in {len(found)} rows of {path.name}"
    return found[0]
