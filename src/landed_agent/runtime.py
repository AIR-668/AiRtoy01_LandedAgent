"""Facts about the running process that every module shares (standard library only).

``LANDED_HEADLESS`` marks an unattended run (``scripts/run_daily.sh`` sets it to ``1``). Every
module asks :func:`is_headless`, so the CLI and the guard hook (``.claude/hooks/guard.py``)
apply the same fail-safe rule: any value except empty / ``0`` / ``false`` / ``no`` / ``off``
counts as headless.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

__all__ = ["HEADLESS_ENV", "is_headless"]

HEADLESS_ENV = "LANDED_HEADLESS"
_FALSE_VALUES = frozenset({"", "0", "false", "no", "off"})


def is_headless(environ: Mapping[str, str] | None = None) -> bool:
    """True when ``LANDED_HEADLESS`` is set to anything but ``0/false/no/off`` (fail safe)."""
    env = os.environ if environ is None else environ
    return env.get(HEADLESS_ENV, "").strip().lower() not in _FALSE_VALUES
