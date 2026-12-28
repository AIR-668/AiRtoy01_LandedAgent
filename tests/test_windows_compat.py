"""Windows compatibility, simulated on macOS / Linux (no Windows machine needed).

Each test fakes the parts of Windows that matter here: ``sys.platform``, the ``os`` attributes
Windows does not have and the missing ``fcntl`` module. `landed` must start, and the POSIX-only
v1.x features (the /apply job lock, the launchd schedule) must refuse with a clear error instead
of crashing. The per-module behaviour (JD files, Gmail token, atomic writes, Excel / PDF files
held open) is tested next to each module.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

import pytest

import landed_agent

# The real modules first: every library they import is then loaded already, so nothing outside
# the copies below is ever imported while the platform is faked.
from landed_agent import (  # noqa: F401 - imported for that side effect
    auto_applier,
    cli_vault,
    excel_exporter,
    gmail_client,
    resume_engine,
    scheduler,
    schemas,
    vault_io,
)
from landed_agent.config import VaultPaths
from landed_agent.errors import ConfigError, LandedError

PACKAGE = Path(landed_agent.__file__).resolve().parent
#: What Python 3.12's ``os`` lacks on Windows, among what these modules use.
MISSING_ON_WINDOWS = ("O_CLOEXEC", "O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK", "getuid", "fchmod")
#: Imported (directly or through cli → cli_apply) whenever `landed` starts.
MODULES = (
    "auto_applier",
    "cli_vault",
    "excel_exporter",
    "gmail_client",
    "resume_engine",
    "scheduler",
    "schemas",
    "vault_io",
)
JOB_ID = "contoso-site-reliability-engineer-20261219"


def _fake_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "pathsep", ";")
    for name in MISSING_ON_WINDOWS:
        monkeypatch.delattr(os, name, raising=False)
    monkeypatch.setitem(sys.modules, "fcntl", None)  # `import fcntl` now raises ImportError


def _load_copy(monkeypatch: pytest.MonkeyPatch, name: str) -> ModuleType:
    """Run ``landed_agent/<name>.py`` again as a separate module; the real one is untouched."""
    qualified = f"landed_agent._windows_copy_{name}"
    spec = importlib.util.spec_from_file_location(qualified, PACKAGE / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, qualified, module)  # removed again after the test
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("name", MODULES)
def test_the_modules_import_on_windows(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """A module-level ``import fcntl`` or ``os.O_DIRECTORY`` would stop every `landed` command."""
    _fake_windows(monkeypatch)
    module = _load_copy(monkeypatch, name)
    if name == "auto_applier":
        assert module.fcntl is None
    if name == "scheduler":  # PATH entries joined with the platform's separator
        assert module.DAILY_PATH.split(";")[:4] == ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]


@pytest.mark.parametrize("missing", ["fcntl", "fchmod", "windows"])
def test_the_apply_job_lock_refuses_cleanly_on_windows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, missing: str
) -> None:
    vault = VaultPaths.from_root(tmp_path / "vault")
    if missing == "fcntl":
        monkeypatch.setattr(auto_applier, "fcntl", None)
    elif missing == "fchmod":
        monkeypatch.delattr(os, "fchmod", raising=False)
    else:
        # A Windows host must refuse even if third-party shims expose POSIX names.
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(auto_applier, "fcntl", object())
        monkeypatch.setattr(os, "fchmod", object(), raising=False)
    with pytest.raises(LandedError) as info, auto_applier.job_lock(vault, JOB_ID):
        pytest.fail("the lock must not be taken")
    error = info.value
    assert error.code == "apply_unsupported_platform"
    assert "辅助投递只支持 macOS" in error.what
    assert "v1.x" in error.why
    assert "「追踪申请状态」" in error.fix
    assert "set-status" not in error.fix  # the apply modules never suggest it (test_auto_applier)
    assert not (tmp_path / "vault").exists()  # nothing was created


def test_schedule_status_on_windows_never_asks_for_a_uid(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`landed doctor` reads the schedule status in v1.0 too: no os.getuid on Windows."""
    _fake_windows(monkeypatch)
    state = scheduler.status(repo=tmp_path, agents_dir=tmp_path / "agents")
    assert state.supported is False
    assert state.loaded is False


def test_schedule_changes_on_windows_refuse_before_any_uid(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _fake_windows(monkeypatch)
    calls: list[Sequence[str]] = []

    def runner(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        raise AssertionError("launchctl must not run")

    for change in (
        lambda: scheduler.install(repo=tmp_path, agents_dir=tmp_path),
        lambda: scheduler.uninstall(agents_dir=tmp_path),
        lambda: scheduler.uninstall(agents_dir=tmp_path, runner=runner),
    ):
        with pytest.raises(ConfigError) as info:
            change()
        assert info.value.code == "launchd_unavailable"
    assert calls == []


class _Stream:
    """A stand-in for a text stream: records what ``reconfigure`` was asked to do."""

    def __init__(self, encoding: str) -> None:
        self.encoding = encoding
        self.changes: list[dict[str, str]] = []

    def reconfigure(self, **changes: str) -> None:
        self.changes.append(changes)
        self.encoding = changes["encoding"]


@pytest.mark.parametrize(
    ("platform", "encoding", "expected"),
    [
        ("win32", "cp1252", [{"encoding": "utf-8", "errors": "replace"}]),
        ("win32", "utf-8", []),
        ("darwin", "cp1252", []),
    ],
)
def test_cli_output_is_utf8_on_windows_only(
    monkeypatch: pytest.MonkeyPatch, platform: str, encoding: str, expected: list[dict[str, str]]
) -> None:
    from landed_agent import cli

    out, err = _Stream(encoding), _Stream(encoding)
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    cli.use_utf8_output()
    assert out.changes == expected
    assert err.changes == expected


@pytest.mark.parametrize(
    ("platform", "edit", "url"),
    [
        ("win32", "notepad '.env'", "Start-Process 'obsidian://open?vault=v'"),
        ("darwin", "open -e '.env'", "open 'obsidian://open?vault=v'"),
    ],
)
def test_doctor_fixes_open_files_with_the_platform_editor(
    monkeypatch: pytest.MonkeyPatch, platform: str, edit: str, url: str
) -> None:
    from landed_agent import doctor

    monkeypatch.setattr(sys, "platform", platform)
    assert doctor.edit_file_command("'.env'") == edit
    assert doctor.open_url_command("obsidian://open?vault=v") == url
    assert doctor.install_command("claude", "win32") == "winget install Anthropic.ClaudeCode"


@pytest.mark.parametrize(
    ("platform", "expected"), [("darwin", ["macos"]), ("win32", []), ("linux", [])]
)
def test_notifications_default_to_macos_only_on_a_mac(platform: str, expected: list[str]) -> None:
    from landed_agent import config

    # The suite pins default_notify_channels to the Mac default (conftest); the rule itself:
    assert config.platform_notify_channels(platform) == expected


def test_cli_output_leaves_a_stream_without_reconfigure_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from landed_agent import cli

    class Plain:
        encoding = "cp1252"

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "stdout", Plain())
    cli.use_utf8_output()  # no AttributeError
    assert sys.stdout.encoding == "cp1252"
