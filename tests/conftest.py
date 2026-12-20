"""Shared pytest fixtures: isolated settings, no real `.env`, no network."""

from __future__ import annotations

import ipaddress
import re
import socket
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from landed_agent.config import Settings, VaultPaths, get_settings, reset_settings_cache
from landed_agent.logging_setup import clear_registered_secrets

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
_LOOPBACK_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost"}


def _is_loopback_host(host: Any) -> bool:
    if isinstance(host, bytes):
        host = host.decode()
    if not isinstance(host, str):
        return False
    if host.lower() in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _is_allowed(sock: socket.socket, address: Any) -> bool:
    if getattr(socket, "AF_UNIX", None) is not None and sock.family == socket.AF_UNIX:
        return True
    host = address[0] if isinstance(address, tuple) and address else address
    return _is_loopback_host(host)


class NetworkBlockedError(RuntimeError):
    """Raised when a test tries to reach a non-loopback address."""


def _guarded_connect(self: socket.socket, address: Any) -> Any:
    if not _is_allowed(self, address):
        raise NetworkBlockedError(f"Network access is disabled in tests (tried {address!r}).")
    return _real_connect(self, address)


def _guarded_connect_ex(self: socket.socket, address: Any) -> Any:
    if not _is_allowed(self, address):
        raise NetworkBlockedError(f"Network access is disabled in tests (tried {address!r}).")
    return _real_connect_ex(self, address)


def _guarded_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
    # None / "" = local wildcard (servers binding a port); everything else must be loopback.
    if host not in (None, "", b"") and not _is_loopback_host(host):
        raise NetworkBlockedError(f"DNS lookups are disabled in tests (tried {host!r}).")
    return _real_getaddrinfo(host, *args, **kwargs)


def _guarded_gethostbyname(host: str) -> str:
    if not _is_loopback_host(host):
        raise NetworkBlockedError(f"DNS lookups are disabled in tests (tried {host!r}).")
    return _real_gethostbyname(host)


def _guarded_gethostbyname_ex(host: str) -> Any:
    if not _is_loopback_host(host):
        raise NetworkBlockedError(f"DNS lookups are disabled in tests (tried {host!r}).")
    return _real_gethostbyname_ex(host)


#: The local zone every test runs in. LANDED_TIMEZONE defaults to the computer's own zone, so
#: without a fixed TZ the results would depend on where the suite runs (`TZ=Asia/Shanghai pytest`).
TEST_TZ = "America/Los_Angeles"


@pytest.fixture(autouse=True)
def _isolate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Fresh LANDED_HOME, no settings env vars, clean caches, no network (connect + DNS), and
    the same local time zone on every machine (tests that need another one set ``TZ``)."""
    home = tmp_path / "landed_home"
    home.mkdir()
    monkeypatch.setenv("LANDED_HOME", str(home))
    for name in (*ENV_NAMES, *_EXTRA_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TZ", TEST_TZ)
    time.tzset()  # the C library (datetime.now().astimezone()) follows TZ too
    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _guarded_connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", _guarded_getaddrinfo)
    monkeypatch.setattr(socket, "gethostbyname", _guarded_gethostbyname)
    monkeypatch.setattr(socket, "gethostbyname_ex", _guarded_gethostbyname_ex)
    reset_settings_cache()
    clear_registered_secrets()
    yield
    reset_settings_cache()
    clear_registered_secrets()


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
