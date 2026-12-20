"""The base install (``uv sync`` without extras) starts the CLI.

A release review found ``landed`` crashing at start-up after ``uv sync --extra gmail``: a module
imported the ``click`` package, which only an extra brings in (typer vendors its own click). These
tests start the CLI in a subprocess where every package that only an extra installs (from
``uv.lock``) is blocked, so a top-level import of an optional package fails here instead of on
the user's machine. Dev tools (pytest, mypy, …) are not blocked: ``uv sync`` installs them too.
"""

from __future__ import annotations

import functools
import json
import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterable
from importlib import metadata
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Blocks the given top-level modules, imports every landed_agent module (a command made lazy later
# is still covered), then runs the CLI with the remaining arguments. The child has no network at
# all (loopback included): `doctor` must not dial the Chrome debugging port (安全红线 rule 3).
_RUNNER = """
import importlib, importlib.abc, pkgutil, socket, sys
blocked = set(sys.argv[1].split(","))

def _offline(*args, **kwargs):
    raise OSError("network access is disabled in this test")

socket.create_connection = _offline
socket.getaddrinfo = _offline
socket.socket.connect = _offline
socket.socket.connect_ex = _offline

class _Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] in blocked:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        return None

sys.meta_path.insert(0, _Block())
for loaded in [m for m in sys.modules if m.partition(".")[0] in blocked]:
    del sys.modules[loaded]
import landed_agent
for info in pkgutil.walk_packages(landed_agent.__path__, "landed_agent."):
    importlib.import_module(info.name)
sys.argv = ["landed", *sys.argv[2:]]
from landed_agent.cli import app
app()
"""


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _closure(packages: dict[str, dict[str, Any]], edges: Iterable[dict[str, Any]]) -> set[str]:
    """Every distribution reached from ``edges``, following the extras an edge asks for
    (``crawl4ai → httpx[http2]`` brings ``h2``)."""
    seen: set[tuple[str, str | None]] = set()
    todo: list[tuple[str, str | None]] = []

    def queue(edge: dict[str, Any]) -> None:
        name = _norm(edge["name"])
        todo.append((name, None))
        todo.extend((name, extra) for extra in edge.get("extra", []))

    for edge in edges:
        queue(edge)
    while todo:
        key = todo.pop()
        name, extra = key
        if key in seen or name not in packages:
            continue
        seen.add(key)
        package = packages[name]
        deps = (
            package.get("dependencies", [])
            if extra is None
            else package.get("optional-dependencies", {}).get(extra, [])
        )
        for dep in deps:
            queue(dep)
    return {name for name, _ in seen}


@functools.cache
def _lock_sets() -> tuple[frozenset[str], frozenset[str]]:
    """``(base, extras only)`` distribution names from ``uv.lock`` (dev tools are neither)."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    packages = {_norm(p["name"]): p for p in lock["package"]}
    root = packages["landed-agent"]
    base = _closure(packages, root["dependencies"])
    extras = _closure(
        packages, (dep for deps in root["optional-dependencies"].values() for dep in deps)
    )
    return frozenset(base), frozenset(extras - base)


@functools.cache
def _extra_only_modules() -> frozenset[str]:
    """Top-level modules of the installed distributions that only an extra brings in."""
    base, only = _lock_sets()
    return frozenset(
        module
        for module, dists in metadata.packages_distributions().items()
        if any(_norm(d) in only for d in dists) and not any(_norm(d) in base for d in dists)
    )


def _run(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env_file = tmp_path / "empty.env"
    env_file.write_text("", encoding="utf-8")
    env = {
        **os.environ,
        "LANDED_ENV_FILE": str(env_file),
        "LANDED_VAULT_PATH": str(tmp_path / "vault"),
        "LANDED_DB_PATH": str(tmp_path / "landed.db"),
        "LANDED_HEADLESS": "",
    }
    return subprocess.run(
        [sys.executable, "-c", _RUNNER, ",".join(sorted(_extra_only_modules())), *args],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        cwd=tmp_path,
        env=env,
    )


def test_the_lock_names_packages_that_only_extras_install() -> None:
    base, only = _lock_sets()
    assert "click" in only  # crawl4ai / nltk / uvicorn bring it, typer does not
    assert {"h2", "anthropic"} <= only  # reached through an extra (httpx[http2], pydantic-ai[…])
    assert {"typer", "rich", "pydantic", "httpx"} <= base


@pytest.mark.parametrize(
    "args", [["--version"], ["--help"], ["apply", "--help"], ["gmail", "--help"]]
)
def test_the_cli_starts_without_any_extra(tmp_path: Path, args: list[str]) -> None:
    result = _run(tmp_path, *args)
    assert result.returncode == 0, result.stderr[-2000:]
    assert "Traceback" not in result.stderr, result.stderr[-2000:]


def test_doctor_reports_the_missing_extras_instead_of_crashing(tmp_path: Path) -> None:
    result = _run(tmp_path, "--json", "doctor")
    assert "Traceback" not in result.stderr, result.stderr[-2000:]
    assert result.returncode in (0, 1), result.stderr[-2000:]
    if not _extra_only_modules():  # pragma: no cover - a plain `uv sync`: nothing to block
        pytest.skip("no extra is installed, so nothing was blocked")
    [extras] = [c for c in json.loads(result.stdout)["checks"] if c["key"] == "extras"]
    assert extras["level"] != "success"  # the block really took effect in the child
    for extra in ("scout", "resume", "intel", "apply", "gmail", "llm"):
        assert extra in extras["detail"]


def test_no_fix_text_installs_a_single_extra() -> None:
    """``uv sync --extra gmail`` is an exact sync: it uninstalls every other extra (and before
    c1ca9da it also left a CLI that would not start). Fix texts say ``uv sync --all-extras``."""
    import ast

    import landed_agent

    package = Path(landed_agent.__file__).parent
    offenders = [
        f"{module.relative_to(package)}:{node.lineno}"
        for module in sorted(package.rglob("*.py"))
        for node in ast.walk(ast.parse(module.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and re.search(r"uv sync[^`\n]*--extra\b", node.value)
    ]
    assert offenders == []
