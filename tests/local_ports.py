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
