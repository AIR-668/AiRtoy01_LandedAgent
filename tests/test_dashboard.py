"""Exercise the dashboard's actual DataviewJS query without Obsidian or a browser."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "vault_template"
DASHBOARD = TEMPLATE / "00_Dashboard" / "🎯 求职总控台.md"


def test_upcoming_events_keep_overdue_deadlines_but_not_past_interviews() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to run the dashboard query")

    # Only the tracked template is executable. Stop before the DOM rendering branch.
    source = DASHBOARD.read_text(encoding="utf-8")
    lines = "\n".join(line.removeprefix("> ") for line in source.splitlines())
    warning = lines.split("[!warning]", 1)[1]
    events = warning.split("```dataviewjs\n", 1)[1].split("```", 1)[0]
    query = events[: events.index("if (rows.length")]

    # Dataview sorts by key. Use day offsets to avoid any dependence on the host's time zone.
    fixture = r"""
class Pages extends Array {
  where(predicate) { return this.filter(predicate); }
  sort(key) { return super.sort((a, b) => key(a) - key(b)); }
}
function job(name, status, days, label = "") {
  return {type: "job", file: {name}, status, next_deadline: {days}, next_deadline_label: label};
}
const dv = {
  luxon: {DateTime: {local: () => ({startOf: () => 0})}},
  date: ({days}) => ({startOf: () => ({diff: today => ({days: days - today})})}),
  pages: () => new Pages(
    job("past-screen", "Screen", -2),
    job("past-onsite", "Onsite", -1),
    job("today", "Screen", 0),
    job("next-week", "Onsite", 7),
    job("too-far", "OA", 8),
    job("tomorrow", "Onsite", 1),
    job("late-oa", "OA", -3),
    job("reply-due", "Screen", -1, "截止"),
    job("closed", "Rejected", -4)
  )
};
"""
    result = subprocess.run(
        [node, "-"],
        input=fixture + query + "\nconsole.log(JSON.stringify(rows.map(r => r.p.file.name)));",
        capture_output=True,
        encoding="utf-8",
        timeout=10,
        check=True,
    )
    assert json.loads(result.stdout) == ["late-oa", "reply-due", "today", "tomorrow", "next-week"]
