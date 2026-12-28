"""Shared pytest fixtures: isolated settings, no real `.env`, no network (loopback included)."""

from __future__ import annotations

import errno
import ipaddress
import os
import re
import socket
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Any

import pytest

from landed_agent import vault_io
from landed_agent.config import Settings, VaultPaths, get_settings, reset_settings_cache
from landed_agent.logging_setup import clear_registered_secrets
from tests.local_ports import (
    BROWSER_MARKS,
    BROWSER_SKIP,
    BROWSER_TESTS,
    LOCAL_PORT_SKIP,
    LOCAL_PORT_TESTS,
    V1X_SKIP,
    V1X_TESTS,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
_ENV_NAME = re.compile(r"^\s*#?\s*([A-Z][A-Z0-9_]*)\s*=", re.MULTILINE)
# Variables that change behaviour but are not in .env.example.
_EXTRA_ENV = (
    "LANDED_ASCII",
    "LANDED_THEME",
    "COLORFGBG",
    "LANDED_HEADLESS",
    "LANDED_ALLOW_MASTER_EDIT",
)


def _example_env_names() -> list[str]:
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    return sorted(set(_ENV_NAME.findall(text)))


ENV_NAMES = _example_env_names()

_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_real_getaddrinfo = socket.getaddrinfo
_real_gethostbyname = socket.gethostbyname
_real_gethostbyname_ex = socket.gethostbyname_ex


def _is_loopback_ip(host: Any) -> bool:
    """True for a loopback IP literal (no names: nothing is looked up)."""
    if isinstance(host, bytes):
        host = host.decode()
    if not isinstance(host, str):
        return False
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _local_port_allowed(host: Any) -> bool:
    """Loopback is reachable only in the local-port tests, which run in CI only."""
    return LOCAL_PORT_TESTS and _is_loopback_ip(host)


def _is_allowed(sock: socket.socket, address: Any) -> bool:
    if getattr(socket, "AF_UNIX", None) is not None and sock.family == socket.AF_UNIX:
        return True
    host = address[0] if isinstance(address, tuple) and address else address
    return _local_port_allowed(host)


class NetworkBlockedError(RuntimeError):
    """Raised when a test tries to reach any TCP/IP address (loopback too, outside CI)."""


def _guarded_connect(self: socket.socket, address: Any) -> Any:
    if not _is_allowed(self, address):
        raise NetworkBlockedError(f"Network access is disabled in tests (tried {address!r}).")
    return _real_connect(self, address)


def _guarded_connect_ex(self: socket.socket, address: Any) -> Any:
    if not _is_allowed(self, address):
        raise NetworkBlockedError(f"Network access is disabled in tests (tried {address!r}).")
    return _real_connect_ex(self, address)


def _guarded_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
    # None / "" = the local wildcard (binding a port); anything else is a lookup.
    if host not in (None, "", b"") and not _local_port_allowed(host):
        raise NetworkBlockedError(f"DNS lookups are disabled in tests (tried {host!r}).")
    return _real_getaddrinfo(host, *args, **kwargs)


def _guarded_gethostbyname(host: str) -> str:
    if not _local_port_allowed(host):
        raise NetworkBlockedError(f"DNS lookups are disabled in tests (tried {host!r}).")
    return _real_gethostbyname(host)


def _guarded_gethostbyname_ex(host: str) -> Any:
    if not _local_port_allowed(host):
        raise NetworkBlockedError(f"DNS lookups are disabled in tests (tried {host!r}).")
    return _real_gethostbyname_ex(host)


#: Test modules that cover only the v1.x features (assisted applications, the daily schedule):
#: every test in them is ``v1x``. Single v1.x tests elsewhere carry ``@pytest.mark.v1x``.
V1X_MODULES = frozenset(
    {
        "test_applicant_profile.py",
        "test_apply_support.py",
        "test_auto_applier.py",
        "test_cli_apply.py",
        "test_e2e.py",  # the rehearsal of the whole daily workflow drives /apply too
        "test_form_filler.py",
        "test_submit_guard.py",
        "test_scheduler.py",
        "test_run_daily.py",
    }
)


@pytest.hookimpl(tryfirst=True)  # before `-m` selection reads the markers
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip ``@pytest.mark.local_port`` tests unless ``LANDED_LOCAL_PORT_TESTS=1``,
    ``@pytest.mark.v1x`` tests unless ``LANDED_V1X_TESTS=1`` and the tests that start a real
    browser (``browser``, ``pdf``, ``e2e``) unless ``LANDED_BROWSER_TESTS=1`` (all CI only)."""
    del config
    skip_port = pytest.mark.skip(reason=LOCAL_PORT_SKIP)
    skip_v1x = pytest.mark.skip(reason=V1X_SKIP)
    skip_browser = pytest.mark.skip(reason=BROWSER_SKIP)
    for item in items:
        if item.path.name in V1X_MODULES:
            item.add_marker(pytest.mark.v1x)
        if not LOCAL_PORT_TESTS and "local_port" in item.keywords:
            item.add_marker(skip_port)
        elif not BROWSER_TESTS and not BROWSER_MARKS.isdisjoint(item.keywords):
            item.add_marker(skip_browser)
        elif not V1X_TESTS and "v1x" in item.keywords:
            item.add_marker(skip_v1x)


#: The local zone every test runs in. LANDED_TIMEZONE defaults to the computer's own zone, so
#: without a fixed TZ the results would depend on where the suite runs (`TZ=Asia/Shanghai pytest`).
TEST_TZ = "America/Los_Angeles"


@pytest.fixture(autouse=True)
def _isolate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, request: pytest.FixtureRequest
) -> Iterator[None]:
    """Fresh LANDED_HOME, no settings env vars, clean caches, no network (connect + DNS), and
    the same local time zone on every machine (tests that need another one set ``TZ``).
    ``@pytest.mark.v1x`` tests run with the v1.x features switched on."""
    home = tmp_path / "landed_home"
    home.mkdir()
    monkeypatch.setenv("LANDED_HOME", str(home))
    for name in (*ENV_NAMES, *_EXTRA_ENV):
        monkeypatch.delenv(name, raising=False)
    if request.node.get_closest_marker("v1x") is not None:
        monkeypatch.setenv("LANDED_ENABLE_V1X", "1")
    monkeypatch.setenv("TZ", TEST_TZ)
    if hasattr(time, "tzset"):  # Unix can also update the C library's local time zone.
        time.tzset()
    # Without NOTIFY_CHANNELS the default depends on the OS (macOS only on a Mac); every test
    # sees the Mac default, so the Linux CI runners give the same results as a Mac.
    # tests/test_windows_compat.py checks the per-platform rule itself.
    from landed_agent import config as config_module

    monkeypatch.setattr(config_module, "default_notify_channels", lambda: ["macos"])
    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _guarded_connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", _guarded_getaddrinfo)
    monkeypatch.setattr(socket, "gethostbyname", _guarded_gethostbyname)
    monkeypatch.setattr(socket, "gethostbyname_ex", _guarded_gethostbyname_ex)
    if not LOCAL_PORT_TESTS:
        # No lsof / ps port-owner check on the development machine (安全红线 rule 3): "cannot
        # tell" unless a test injects owners; the tests on a real Chromium run in CI only.
        from landed_agent import auto_applier

        monkeypatch.setattr(auto_applier, "listening_commands", lambda _port: None)
    reset_settings_cache()
    clear_registered_secrets()
    yield
    reset_settings_cache()
    clear_registered_secrets()


@pytest.fixture
def readonly_folder() -> Callable[[Path], AbstractContextManager[None]]:
    """Deny writes in one folder. Windows and root can write despite POSIX mode bits."""

    @contextmanager
    def deny(folder: Path) -> Iterator[None]:
        if os.name == "posix" and os.geteuid() != 0:
            previous = folder.stat().st_mode
            folder.chmod(0o555)
            try:
                yield
            finally:
                folder.chmod(previous)
            return

        write = vault_io._write_temp

        def checked(path: Path, text: str | bytes, mode: int) -> Path:
            if path.parent == folder:
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            return write(path, text, mode)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(vault_io, "_write_temp", checked)
            yield

    return deny


@pytest.fixture
def landed_home(tmp_path: Path) -> Path:
    """The isolated project root (``$LANDED_HOME``) of the current test."""
    return tmp_path / "landed_home"


@pytest.fixture
def tmp_vault(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> VaultPaths:
    """A vault under ``tmp_path`` with every directory created; settings point at it."""
    root = tmp_path / "vault"
    monkeypatch.setenv("LANDED_VAULT_PATH", str(root))
    reset_settings_cache()
    paths = get_settings().paths
    paths.ensure()
    return paths


@pytest.fixture
def settings(tmp_vault: VaultPaths) -> Settings:
    """Settings for the isolated test environment (vault = ``tmp_vault``)."""
    return get_settings()
