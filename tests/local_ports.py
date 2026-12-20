"""Tests that open or connect to a local TCP port run in GitHub Actions only.

A real headless Chromium with a debugging port, a dummy listener, a free-port probe and every run
of ``scripts/launch_chrome.sh`` open or reach a TCP port on this machine. The 安全红线 at the top
of ``CLAUDE.md`` (rule 3) forbids that on the development machine, so those tests are skipped
unless ``LANDED_LOCAL_PORT_TESTS=1`` is set — which only the CI workflow does. Mark a test with
``@pytest.mark.local_port`` or call :func:`require_local_ports` in a fixture that opens a port.
"""

from __future__ import annotations

import os

import pytest

#: True only where the CI workflow sets ``LANDED_LOCAL_PORT_TESTS=1`` (GitHub Actions).
LOCAL_PORT_TESTS = os.environ.get("LANDED_LOCAL_PORT_TESTS") == "1"
LOCAL_PORT_SKIP = (
    "opens or connects to a local port: runs in GitHub Actions only (LANDED_LOCAL_PORT_TESTS=1)"
)


def require_local_ports() -> None:
    """Skip the calling test or fixture unless local-port tests are enabled (CI)."""
    if not LOCAL_PORT_TESTS:
        pytest.skip(LOCAL_PORT_SKIP)


#: Tests that start a real browser: Playwright Chromium for the résumé PDF (``pdf``), the browser
#: tests (``browser``) and the end-to-end rehearsal (``e2e``). The development machine never
#: starts one in a test (安全红线 in CLAUDE.md); ``LANDED_BROWSER_TESTS=1`` is set only in CI.
BROWSER_TESTS = os.environ.get("LANDED_BROWSER_TESTS") == "1"
BROWSER_MARKS = frozenset({"browser", "pdf", "e2e"})
BROWSER_SKIP = (
    "starts a real browser (PDF renderer / e2e): runs in GitHub Actions only"
    " (LANDED_BROWSER_TESTS=1)"
)

#: v1.x features (assisted applications, the daily schedule) are off in v1.0 and developed on a
#: personal computer only; their tests (``@pytest.mark.v1x``) run where ``LANDED_V1X_TESTS=1`` is
#: set, which only the CI workflow does. They run with ``LANDED_ENABLE_V1X=1``.
V1X_TESTS = os.environ.get("LANDED_V1X_TESTS") == "1"
V1X_SKIP = "v1.x feature (/apply, daily schedule): runs in GitHub Actions only (LANDED_V1X_TESTS=1)"
