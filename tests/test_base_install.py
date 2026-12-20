"""The base install (``uv sync`` without extras) starts the CLI.

A release review found ``landed`` crashing at start-up after ``uv sync --extra gmail``: a module
imported the ``click`` package, which only an extra brings in (typer vendors its own click). These
tests start the CLI in a subprocess where every package that only an extra installs is blocked,
so a top-level import of an optional package fails here instead of on the user's machine.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterable
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Blocks the given top-level modules, then runs the CLI with the remaining arguments.
_RUNNER = """
import importlib.abc, sys
blocked = set(sys.argv[1].split(","))

class _Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] in blocked:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        return None

sys.meta_path.insert(0, _Block())
for loaded in [m for m in sys.modules if m.partition(".")[0] in blocked]:
    del sys.modules[loaded]
sys.argv = ["landed", *sys.argv[2:]]
from landed_agent.cli import app
app()
"""


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _closure(packages: dict[str, dict[str, object]], names: Iterable[str]) -> set[str]:
    seen: set[str] = set()
    todo = [_norm(n) for n in names]
    while todo:
        name = todo.pop()
        if name in seen or name not in packages:
            continue
        seen.add(name)
        deps = packages[name].get("dependencies", [])
        assert isinstance(deps, list)
        todo.extend(_norm(dep["name"]) for dep in deps)
    return seen


def _extra_only_modules() -> set[str]:
    """Top-level modules of the distributions that only an extra installs (from ``uv.lock``)."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    packages = {_norm(p["name"]): p for p in lock["package"]}
    root = packages["landed-agent"]
    base = _closure(packages, (d["name"] for d in root["dependencies"]))
    extras = _closure(
        packages,
        (d["name"] for deps in root["optional-dependencies"].values() for d in deps),
    )
    only = extras - base
    return {
        module
        for module, dists in metadata.packages_distributions().items()
        if any(_norm(d) in only for d in dists) and not any(_norm(d) in base for d in dists)
    }


def _run(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    blocked = _extra_only_modules()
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
        [sys.executable, "-c", _RUNNER, ",".join(sorted(blocked)), *args],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        cwd=tmp_path,
        env=env,
    )


def test_the_lock_names_packages_that_only_extras_install() -> None:
    blocked = _extra_only_modules()
    assert "click" in blocked  # crawl4ai / nltk / uvicorn bring it, typer does not
    assert {"typer", "rich", "pydantic", "httpx"}.isdisjoint(blocked)


def test_the_cli_starts_without_any_extra(tmp_path: Path) -> None:
    for args in (["--version"], ["--help"], ["apply", "--help"], ["gmail", "--help"]):
        result = _run(tmp_path, *args)
        assert result.returncode == 0, (args, result.stderr[-2000:])
        assert "Traceback" not in result.stderr, (args, result.stderr[-2000:])


def test_doctor_reports_the_missing_extras_instead_of_crashing(tmp_path: Path) -> None:
    result = _run(tmp_path, "--json", "doctor")
    assert "Traceback" not in result.stderr, result.stderr[-2000:]
    assert result.returncode in (0, 1), result.stderr[-2000:]
    assert "ok" in json.loads(result.stdout)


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
