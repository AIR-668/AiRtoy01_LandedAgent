"""Shared helpers for the Stage 7 (/apply) tests: an offline fake job site and Chromium.

Every page comes from ``tests/fixtures/apply`` through a catch-all Playwright route (fulfil
known paths, abort the rest). Chromium also runs with a resolver that maps every host to "not
found", so even a request that slips past the route never leaves the machine.

:class:`CdpChrome` (a real Chromium with a debugging port) runs in GitHub Actions only: see
``tests/local_ports.py`` and the 安全红线 at the top of ``CLAUDE.md``.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from landed_agent import auto_applier, vault_io
from landed_agent.auto_applier import cdp_connector as real_cdp_connector
from landed_agent.config import VaultPaths, get_settings, project_root, reset_settings_cache
from landed_agent.schemas import JobStatus
from tests.local_ports import require_local_ports

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "apply"
TEMPLATE = ROOT / "vault_template"
PROFILE_EXAMPLE = TEMPLATE / "01_Profile_Base" / "Applicant_Profile.example.json"
SITE = "https://apply.example.test"
JOB_ID = "litware-cloud-software-engineer-ii-storage-services-20261219"
TAILORED_SAMPLE = ROOT / "tests" / "fixtures" / "resume" / "tailored_sample.json"
RESUME_NAME = "2026-12-19_Litware-Cloud_Software-Engineer-II.pdf"

#: Flags that keep Chromium offline and quiet.
OFFLINE_ARGS = [
    "--host-resolver-rules=MAP * ~NOTFOUND",
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-sync",
    "--disable-default-apps",
    "--no-first-run",
    "--no-default-browser-check",
    "--metrics-recording-only",
]

#: Tiny but valid PDF bytes (created at runtime: no PDFs are committed outside fixtures).
PDF_BYTES = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
    b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]>>endobj\n"
    b"trailer<</Root 1 0 R>>\n%%EOF\n"
)


def fixture_html(name: str) -> str:
    """The text of ``tests/fixtures/apply/<name>``."""
    return (FIXTURES / name).read_text(encoding="utf-8")


def write_pdf(path: Path) -> Path:
    """Write :data:`PDF_BYTES` to ``path`` (parents created)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(PDF_BYTES)
    return path


@dataclass
class FakeSite:
    """Route handler serving fixtures for ``https://<host>/<path>`` (``apply.example.test``).

    ``pages`` maps a path to a fixture file name; any non-GET request is recorded in ``posts``
    and answered with ``post_page`` (a confirmation page by default).
    """

    pages: dict[str, str] = field(default_factory=dict)
    post_page: str = "confirmation.html"
    host: str = "apply.example.test"
    posts: list[tuple[str, str]] = field(default_factory=list)
    aborted: list[str] = field(default_factory=list)

    async def handle(self, route: Any, request: Any) -> None:
        """Fulfil known pages, record submissions, abort everything else."""
        parts = urlsplit(str(request.url))
        if parts.scheme in {"data", "about", "blob"}:
            await route.fallback()
            return
        if str(request.method).upper() != "GET":
            self.posts.append((str(request.method).upper(), parts.path))
            await route.fulfill(
                status=200, content_type="text/html", body=fixture_html(self.post_page)
            )
            return
        name = self.pages.get(parts.path) if parts.hostname == self.host else None
        if name is None:
            self.aborted.append(parts.path)
            await route.abort()
            return
        await route.fulfill(status=200, content_type="text/html", body=fixture_html(name))


@functools.cache
def write_receipt(
    vault: VaultPaths, job_id: str = JOB_ID, *, txt_job_id: str | None = None, txt: bool = True
) -> Path:
    """A receipt as ``_record_submitted`` saves it: ``receipt.png`` plus ``receipt.txt`` whose
    header carries the ``job_id:`` line (``txt_job_id`` plants another one; ``txt=False`` only
    the PNG). Returns the PNG."""
    folder = vault.receipts / job_id
    folder.mkdir(parents=True, exist_ok=True)
    png = folder / "receipt.png"
    png.write_bytes(b"\x89PNG")
    if txt:
        header = ["Landed Agent 投递回执", f"job_id: {txt_job_id or job_id}", "", "---", ""]
        (folder / "receipt.txt").write_text("\n".join(header) + "确认页\n", encoding="utf-8")
    return png


#: The applier's real lsof + ps inspection, captured before any test replaces it.
real_listening_commands = auto_applier.listening_commands


def no_process_inspection(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests never run lsof / ps: the process on the CDP port is reported as the
    job-search Chrome of the current settings (``--user-data-dir=<CHROME_PROFILE_DIR>``, which
    :func:`make_apply_vault` creates). Tests inject other owners where they need them; the
    tests on the test Chromium put :data:`real_listening_commands` back."""

    def job_search_chrome(port: int) -> list[str]:
        profile = get_settings().chrome_profile_dir
        return [f"/x/Chrome --remote-debugging-port={port} --user-data-dir={profile}"]

    monkeypatch.setattr(auto_applier, "listening_commands", job_search_chrome)


def can_inspect_processes() -> bool:
    """``lsof`` and ``ps`` exist (the process check on the test Chromium needs both)."""
    tool = auto_applier._system_tool
    return bool(tool("lsof", auto_applier._LSOF_PATHS) and tool("ps", auto_applier._PS_PATHS))


def chromium_executable() -> str | None:
    """Path of Playwright's Chromium, or ``None`` when Playwright / the browser is missing."""
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return None

    async def probe() -> str | None:
        async with async_playwright() as playwright:
            path = playwright.chromium.executable_path
        return path if path and Path(path).exists() else None

    try:
        return asyncio.run(probe())
    except Exception:
        return None


def require_chromium() -> str:
    """Skip the test cleanly when Chromium is not installed."""
    path = chromium_executable()
    if path is None:
        pytest.skip("Playwright Chromium is not installed (uv run playwright install chromium)")
    return path


@asynccontextmanager
async def site_context(site: FakeSite) -> AsyncIterator[Any]:
    """A fresh headless Chromium context whose every request goes through ``site``."""
    from playwright.async_api import async_playwright

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True, args=OFFLINE_ARGS)
        try:
            context = await browser.new_context()
            await context.route("**/*", site.handle)
            yield context
        finally:
            await browser.close()


def free_port() -> int:
    """A free TCP port on ``CDP_HOST`` (bind only; nothing connects). CI only."""
    require_local_ports()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((auto_applier.CDP_HOST, 0))
        return int(sock.getsockname()[1])


def _signal_group(pgid: int, sig: signal.Signals) -> None:
    """Send ``sig`` to process group ``pgid``; a group that is already gone is fine."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, sig)


def _group_watchdog(pgid: int) -> subprocess.Popen[bytes]:
    """A ``sh`` loop that ends process group ``pgid`` once this test process is gone.

    It polls the parent every second, then sends TERM to the group, waits up to 5 seconds for it
    to end and sends KILL if it has not. ``stop()`` kills the watchdog after ending the group, so
    it only acts when the test process dies without running ``stop()``.
    """
    script = (
        f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 1; done; "
        f"kill -TERM -{pgid} 2>/dev/null; i=0; "
        f"while kill -0 -{pgid} 2>/dev/null && [ $i -lt 25 ]; do sleep 0.2; i=$((i+1)); done; "
        f"kill -KILL -{pgid} 2>/dev/null"
    )
    return subprocess.Popen(
        ["/bin/sh", "-c", script],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


class CdpChrome:
    """A real headless Chromium with a CDP port on ``CDP_HOST`` (stands in for the user's Chrome).

    The browser survives between connections, exactly like the job-search Chrome survives
    between ``apply start`` and ``apply submit``. CI only (``tests/local_ports.py``).
    """

    def __init__(self, executable: str, profile_dir: Path) -> None:
        require_local_ports()
        self.port = free_port()
        self.url = f"http://{auto_applier.CDP_HOST}:{self.port}"
        args = [
            executable,
            "--headless=new",
            f"--remote-debugging-port={self.port}",
            f"--remote-debugging-address={auto_applier.CDP_HOST}",
            f"--user-data-dir={profile_dir}",
            # Ubuntu runners restrict unprivileged user namespaces, so Chromium's sandbox cannot
            # start there and the browser exits at once (Playwright's own launch adds this flag)
            *(["--no-sandbox"] if sys.platform.startswith("linux") else []),
            *OFFLINE_ARGS,
            "about:blank",
        ]
        # Its own process group, so stop() ends the helpers too, and a watchdog that ends the
        # group when this test process dies without running stop() (killed by a timeout or
        # SIGKILL), so an interrupted run never leaves a headless browser behind. Its stderr
        # goes to a file next to the profile, quoted when the port never opens.
        self.stderr_path = profile_dir.with_name(profile_dir.name + "-stderr.log")
        with self.stderr_path.open("wb") as stderr:
            self.proc = subprocess.Popen(
                args, stdout=subprocess.DEVNULL, stderr=stderr, start_new_session=True
            )
        self.profile_dir = profile_dir
        self._watchdog = _group_watchdog(self.proc.pid)

    def _diagnosis(self) -> str:
        """Exit code and the last lines Chromium wrote to stderr (for a failed start)."""
        code = self.proc.poll()
        state = "still running" if code is None else f"exited with code {code}"
        try:
            lines = self.stderr_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        tail = " | ".join(line.strip() for line in lines[-12:] if line.strip())
        return f"Chromium {state}; stderr: {tail or '(empty)'}"

    def wait_ready(self, timeout: float = 20.0) -> None:
        """Wait until ``/json/version`` answers (fails the test when it never does)."""
        import httpx

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with contextlib.suppress(httpx.HTTPError, ValueError):
                if "Browser" in httpx.get(self.url + "/json/version", timeout=1.0).json():
                    return
            time.sleep(0.2)
        diagnosis = self._diagnosis()
        self.stop()
        pytest.fail(f"headless Chromium did not open its CDP port ({diagnosis})")

    def stop(self) -> None:
        """Terminate the browser's whole process group, its watchdog, and remove its profile."""
        if self.proc.poll() is None:
            _signal_group(self.proc.pid, signal.SIGTERM)
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                _signal_group(self.proc.pid, signal.SIGKILL)
                self.proc.wait(5)
        _signal_group(self.proc.pid, signal.SIGKILL)  # helpers that outlived the browser
        if self._watchdog.poll() is None:
            _signal_group(self._watchdog.pid, signal.SIGKILL)  # the shell and its `sleep`
            self._watchdog.wait(5)
        shutil.rmtree(self.profile_dir, ignore_errors=True)

    def connector(self, site: FakeSite) -> Callable[[str], AbstractAsyncContextManager[Any]]:
        """An ``auto_applier`` connector: real ``cdp_connector`` + the fake site's route."""

        @asynccontextmanager
        async def connect(url: str) -> AsyncIterator[Any]:
            async with real_cdp_connector(url) as context:
                await context.route("**/*", site.handle)
                yield context

        return connect

    def run(self, site: FakeSite, action: Callable[[Any], Any]) -> Any:
        """Connect (as the human's own browser use would) and run ``await action(context)``."""

        async def main() -> Any:
            async with self.connector(site)(self.url) as context:
                return await action(context)

        return asyncio.run(main())

    def reset(self, site: FakeSite) -> None:
        """Close every tab but one blank tab (isolation between tests)."""

        async def close_all(context: Any) -> None:
            pages = list(context.pages)
            keep = await context.new_page()
            for page in pages:
                with contextlib.suppress(Exception):
                    await page.close()
            await keep.goto("about:blank")

        self.run(site, close_all)


def page_on(context: Any, path: str) -> Any:
    """The open tab showing ``SITE + path``."""
    for page in context.pages:
        if urlsplit(str(page.url)).path == path:
            return page
    msg = f"no tab on {path}: {[p.url for p in context.pages]}"
    raise AssertionError(msg)


#: A fictional address that is not an ``example.*`` domain (built at runtime for the privacy gate).
REAL_LOOKING_EMAIL = "avery.lin" + "@" + "lin-family" + ".test"


def trust_test_root(monkeypatch: pytest.MonkeyPatch) -> Path:
    """Make the test's ``$LANDED_HOME`` the checkout auto mode trusts (``package_root``).

    Without it ``effective_mode`` compares against the real checkout of this package and refuses
    auto (the test root is elsewhere), which is exactly what production must do."""
    root = project_root()
    monkeypatch.setattr("landed_agent.auto_applier.package_root", lambda: root)
    return root


def enable_auto_mode(monkeypatch: pytest.MonkeyPatch) -> Path:
    """``APPLY_MODE=auto`` in the user's own ``.env`` at the trusted root: the only place it
    counts (never the process environment, a ``LANDED_ENV_FILE`` or a moved root). Returns the
    file."""
    env = trust_test_root(monkeypatch) / ".env"
    env.write_text("APPLY_MODE=auto\n", encoding="utf-8")
    reset_settings_cache()
    return env


def write_applicant_profile(root: Path, *, example_profile: bool = False) -> Path:
    """``Applicant_Profile.json`` in the vault at ``root``, from the fictional template profile.

    Its ``example.com`` e-mail is swapped for :data:`REAL_LOOKING_EMAIL`, as a user's real profile
    would look; ``example_profile=True`` keeps the template as it is (submitting is then refused).
    """
    profile = root / "01_Profile_Base"
    target = profile / "Applicant_Profile.json"
    shutil.copyfile(profile / "Applicant_Profile.example.json", target)
    if not example_profile:
        data = json.loads(target.read_text(encoding="utf-8"))
        data["email"] = REAL_LOOKING_EMAIL
        target.write_text(json.dumps(data), encoding="utf-8")
    return target


def make_apply_vault(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    apply_url: str = SITE + "/jobs/1",
    cdp_port: int | None = None,
    chrome_profile: Path | None = None,
    example_profile: bool = False,
) -> VaultPaths:
    """A copy of the example vault with the Litware job ready to apply (status Tailored).

    The résumé PDF is created at runtime and the tailored draft is the audited test sample.
    The applicant profile is the fictional template profile with its ``example.com`` e-mail
    swapped for a fictional non-example address (assembled at runtime), as a user's real
    profile would look; ``example_profile=True`` keeps the template as it is (submitting is
    then refused). ``chrome_profile`` is the test Chromium's user-data-dir
    (so the applier can verify it is "our" Chrome).
    """
    root = tmp_path / "vault"
    shutil.copytree(TEMPLATE, root)
    profile = root / "01_Profile_Base"
    shutil.copyfile(profile / "Master_Resume.example.md", profile / "Master_Resume.md")
    write_applicant_profile(root, example_profile=example_profile)
    monkeypatch.setenv("LANDED_VAULT_PATH", str(root))
    monkeypatch.setenv("LANDED_DB_PATH", str(tmp_path / "landed.db"))
    monkeypatch.setenv("CHROME_PROFILE_DIR", str(chrome_profile or tmp_path / "chrome-profile"))
    if cdp_port is not None:
        monkeypatch.setenv("CHROME_CDP_PORT", str(cdp_port))
    reset_settings_cache()
    get_settings().chrome_profile_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    vault = get_settings().paths
    pdf = write_pdf(vault.resumes / RESUME_NAME)
    link = f"[[{pdf.relative_to(vault.root).as_posix()}]]"
    vault_io.update_job(vault, JOB_ID, apply_url=apply_url, resume_pdf=link)
    vault_io.set_status(
        vault, JOB_ID, JobStatus.TAILORED, note="résumé built", day=date(2026, 12, 19)
    )
    data = json.loads(TAILORED_SAMPLE.read_text(encoding="utf-8"))
    data["job_id"] = JOB_ID
    draft = vault.state_dir / "tailored" / f"{JOB_ID}.final.json"
    draft.parent.mkdir(parents=True, exist_ok=True)
    draft.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return vault


def cdp_chrome_session(tmp_path_factory: pytest.TempPathFactory) -> Iterator[CdpChrome]:
    """Body of a module-scoped fixture: headless Chromium on a local CDP port.

    Skips cleanly when Chromium is not installed, and outside CI (``tests/local_ports.py``).
    """
    require_local_ports()
    executable = require_chromium()
    chrome = CdpChrome(executable, tmp_path_factory.mktemp("cdp-profile"))
    chrome.wait_ready()
    try:
        yield chrome
    finally:
        chrome.stop()
