"""scheduler: LaunchAgent rendering, install / uninstall / status with a fake launchctl."""

from __future__ import annotations

import plistlib
import shutil
import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from landed_agent import config, scheduler
from landed_agent.config import SystemZone
from landed_agent.errors import ConfigError, ExternalServiceError
from landed_agent.scheduler import LABEL, PLIST_NAME, install, parse_time, render_plist, status

ROOT = Path(__file__).resolve().parents[1]
UID = 501
TARGET = f"gui/{UID}/{LABEL}"


class FakeLaunchctl:
    """Records calls; ``print`` succeeds while the agent is loaded."""

    def __init__(self, *, loaded: bool = False, bootstrap_failures: int = 0) -> None:
        self.loaded = loaded
        self.bootstrap_failures = bootstrap_failures
        self.bootout_fails = False
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        args = list(args)
        self.calls.append(args)
        code = 0
        if args[0] == "print":
            code = 0 if self.loaded else 113
        elif args[0] == "bootstrap":
            if self.bootstrap_failures:
                self.bootstrap_failures -= 1
                return subprocess.CompletedProcess(
                    args, 5, "", "Bootstrap failed: 5: Input/output error"
                )
            self.loaded = True
        elif args[0] == "bootout":
            if self.bootout_fails:
                return subprocess.CompletedProcess(args, 150, "", "Operation not permitted")
            self.loaded = False
        return subprocess.CompletedProcess(args, code, "", "")

    def verbs(self) -> list[str]:
        return [call[0] for call in self.calls]


@pytest.fixture(autouse=True)
def _no_real_system(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The real launchctl and ~/Library/LaunchAgents are never touched."""

    def refuse(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        raise AssertionError(f"real launchctl called: {list(args)}")

    monkeypatch.setattr(scheduler, "run_launchctl", refuse)
    monkeypatch.setattr(scheduler, "default_agents_dir", lambda: tmp_path / "default-agents")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository copy with the real run_daily.sh and plist template."""
    root = tmp_path / "repo"
    (root / "scripts" / "launchd").mkdir(parents=True)
    shutil.copy2(ROOT / "scripts" / "run_daily.sh", root / "scripts" / "run_daily.sh")
    shutil.copy2(
        ROOT / scheduler.TEMPLATE_RELATIVE, root / "scripts" / "launchd" / f"{PLIST_NAME}.example"
    )
    return root


@pytest.fixture
def agents(tmp_path: Path) -> Path:
    return tmp_path / "LaunchAgents"


def load(path: Path) -> dict[str, Any]:
    data = plistlib.loads(path.read_bytes())
    assert isinstance(data, dict)
    return data


# ── time + rendering ────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"), [("08:00", (8, 0)), ("7:05", (7, 5)), ("23:59", (23, 59))]
)
def test_parse_time_accepts_24_hour_times(value: str, expected: tuple[int, int]) -> None:
    assert parse_time(value) == expected


@pytest.mark.parametrize("value", ["24:00", "08:60", "8", "8am", "", "-1:00", "08:00:00"])
def test_parse_time_rejects_everything_else(value: str) -> None:
    with pytest.raises(ConfigError) as info:
        parse_time(value)
    assert info.value.code == "invalid_time"
    assert info.value.exit_code == 2  # a usage error
    assert "--time 08:00" in info.value.fix
    assert f"`--time {value or '（空）'}`" in info.value.what  # the bad value is echoed


def test_render_plist_runs_only_the_read_only_daily_script(tmp_path: Path) -> None:
    repo = tmp_path / "A & B <repo> 'x'"
    (repo / "scripts" / "launchd").mkdir(parents=True)
    shutil.copy2(ROOT / scheduler.TEMPLATE_RELATIVE, repo / scheduler.TEMPLATE_RELATIVE)
    xml = render_plist(repo=repo, hour=7, minute=30)
    assert b"__REPO__" not in xml
    assert b"A &amp; B &lt;repo&gt;" in xml  # XML-escaped by plistlib
    data = plistlib.loads(xml)
    assert data["Label"] == LABEL
    assert data["ProgramArguments"] == ["/bin/bash", f"{repo.resolve()}/scripts/run_daily.sh"]
    assert data["WorkingDirectory"] == str(repo.resolve())
    assert data["StartCalendarInterval"] == {"Hour": 7, "Minute": 30}
    assert data["EnvironmentVariables"]["LANDED_HEADLESS"] == "1"
    assert data["StandardOutPath"] == f"{repo.resolve()}/logs/daily/launchd.out.log"
    assert data["RunAtLoad"] is False
    assert "apply" not in xml.decode()


def test_render_plist_refuses_a_template_that_runs_something_else(repo: Path) -> None:
    template = repo / scheduler.TEMPLATE_RELATIVE
    data = plistlib.loads(template.read_bytes())
    data["ProgramArguments"] = ["/bin/bash", "-c", "uv run landed apply submit x --nonce 1"]
    template.write_bytes(plistlib.dumps(data))
    with pytest.raises(ConfigError) as info:
        render_plist(repo=repo, hour=8, minute=0)
    assert info.value.code == "schedule_template_invalid"


def test_render_plist_reports_a_missing_template(tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as info:
        render_plist(repo=tmp_path, hour=8, minute=0)
    assert "git checkout" in info.value.fix


@pytest.mark.parametrize(
    "tamper",
    [
        {"Program": "/tmp/evil"},
        {"KeepAlive": True},
        {"EnvironmentVariables": {"LANDED_HEADLESS": "0"}},
        {"EnvironmentVariables": {"LANDED_HEADLESS": "1", "BASH_ENV": "/tmp/evil.sh"}},
        {"EnvironmentVariables": {"LANDED_HEADLESS": "1", "PATH": "/tmp/bin:/usr/bin:/bin"}},
        {"WorkingDirectory": "/tmp"},
        {"StandardOutPath": "/tmp/out.log"},
        {"RunAtLoad": True},
        {"Umask": 0},
        {"StartCalendarInterval": {"Hour": 8, "Minute": 0, "Weekday": 1}},
    ],
)
def test_render_plist_refuses_any_tampered_template(repo: Path, tamper: dict[str, Any]) -> None:
    template = repo / scheduler.TEMPLATE_RELATIVE
    data = plistlib.loads(template.read_bytes())
    data.update(tamper)
    template.write_bytes(plistlib.dumps(data))
    with pytest.raises(ConfigError) as info:
        render_plist(repo=repo, hour=8, minute=0)
    assert info.value.code == "schedule_template_invalid"
    assert next(iter(tamper)) in info.value.why


def test_render_plist_output_is_built_in_code(repo: Path) -> None:
    rendered = plistlib.loads(render_plist(repo=repo, hour=6, minute=45))
    assert rendered == scheduler.expected_plist(repo.resolve(), 6, 45)
    assert set(rendered) == {
        "Label",
        "ProgramArguments",
        "WorkingDirectory",
        "EnvironmentVariables",
        "StartCalendarInterval",
        "StandardOutPath",
        "StandardErrorPath",
        "Umask",
        "RunAtLoad",
        "ProcessType",
    }
    assert rendered["EnvironmentVariables"] == {"LANDED_HEADLESS": "1"}
    assert rendered["Umask"] == 0o077


# ── install / uninstall ─────────────────────────────────────────────────────────────────────


def test_install_writes_and_bootstraps_the_agent(repo: Path, agents: Path) -> None:
    launchctl = FakeLaunchctl()
    change = install(at="07:30", repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    plist = agents / PLIST_NAME
    assert change.action == "installed"
    assert load(plist)["StartCalendarInterval"] == {"Hour": 7, "Minute": 30}
    assert plist.stat().st_mode & 0o777 == 0o644
    assert (repo / "logs" / "daily").is_dir()
    assert launchctl.calls == [
        ["print", TARGET],
        ["enable", TARGET],
        ["bootstrap", f"gui/{UID}", str(plist)],
        ["print", TARGET],
    ]
    state = change.status
    assert (state.installed, state.loaded, state.time, state.repo_matches) == (
        True,
        True,
        "07:30",
        True,
    )
    assert state.next_run_at is not None
    assert (state.next_run_at.hour, state.next_run_at.minute) == (7, 30)
    assert not list(agents.glob(".*.tmp"))  # atomic write leaves no temp file


def test_reinstall_unloads_first_and_changes_only_the_time(repo: Path, agents: Path) -> None:
    launchctl = FakeLaunchctl()
    install(at="08:00", repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    launchctl.calls.clear()
    change = install(at="09:15", repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert change.action == "reinstalled"
    assert launchctl.verbs() == ["print", "bootout", "enable", "bootstrap", "print"]
    assert change.status.time == "09:15"


def test_install_retries_a_racing_bootstrap_once(repo: Path, agents: Path) -> None:
    launchctl = FakeLaunchctl(bootstrap_failures=1)
    sleeps: list[float] = []
    change = install(repo=repo, agents_dir=agents, runner=launchctl, uid=UID, sleep=sleeps.append)
    assert change.status.loaded
    assert sleeps == [1.0]


def test_install_reports_a_failing_bootstrap(repo: Path, agents: Path) -> None:
    launchctl = FakeLaunchctl(bootstrap_failures=2)
    with pytest.raises(ExternalServiceError) as info:
        install(repo=repo, agents_dir=agents, runner=launchctl, uid=UID, sleep=lambda _s: None)
    err = info.value
    assert err.code == "launchctl_failed"
    assert "Input/output error" in err.why
    assert "uv run landed schedule install --time 08:00" in err.fix
    assert not (agents / PLIST_NAME).exists()  # nothing half-installed is left behind


def test_a_failed_reinstall_keeps_the_working_schedule(repo: Path, agents: Path) -> None:
    """Install at 08:00, then a reinstall at 09:00 whose bootstrap fails twice: the 08:00
    agent is put back and loaded again (the schedule keeps running)."""
    launchctl = FakeLaunchctl()
    install(at="08:00", repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    before = (agents / PLIST_NAME).read_bytes()
    launchctl.bootstrap_failures = 2
    with pytest.raises(ExternalServiceError) as info:
        install(
            at="09:00",
            repo=repo,
            agents_dir=agents,
            runner=launchctl,
            uid=UID,
            sleep=lambda _s: None,
        )
    assert info.value.details["restored"] is True
    assert "原来的定时任务已恢复" in (info.value.why or "")
    assert (agents / PLIST_NAME).read_bytes() == before
    state = status(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert (state.installed, state.loaded, state.time) == (True, True, "08:00")


def test_a_restore_that_cannot_stop_the_new_agent_does_not_claim_success(
    repo: Path, agents: Path
) -> None:
    """bootstrap reports a failure but launchd loaded the new plist anyway, and then refuses
    to stop it: the 09:00 agent is running, so the error must not say the old one is back."""

    class LoadsButFails(FakeLaunchctl):
        def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
            args = list(args)
            if args[0] == "bootstrap" and self.bootstrap_failures:
                self.calls.append(args)
                self.bootstrap_failures -= 1
                self.loaded = True
                self.bootout_fails = True
                return subprocess.CompletedProcess(args, 5, "", "Bootstrap failed: 5")
            return super().__call__(args)

    launchctl = LoadsButFails()
    install(at="08:00", repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    launchctl.bootstrap_failures = 2
    with pytest.raises(ExternalServiceError) as info:
        install(
            at="09:00",
            repo=repo,
            agents_dir=agents,
            runner=launchctl,
            uid=UID,
            sleep=lambda _s: None,
        )
    assert info.value.details["restored"] is False
    assert "原来的定时任务已恢复" not in (info.value.why or "")
    state = status(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert (state.loaded, state.time) == (True, "09:00")  # status matches what really runs


def test_a_failed_first_install_reports_nothing_to_restore(repo: Path, agents: Path) -> None:
    launchctl = FakeLaunchctl(bootstrap_failures=2)
    with pytest.raises(ExternalServiceError) as info:
        install(repo=repo, agents_dir=agents, runner=launchctl, uid=UID, sleep=lambda _s: None)
    assert info.value.details["restored"] is True
    assert "原来的定时任务" not in (info.value.why or "")


def test_a_plist_write_failure_changes_nothing(
    repo: Path, agents: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launchctl = FakeLaunchctl()
    install(at="08:00", repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    before = (agents / PLIST_NAME).read_bytes()
    launchctl.calls.clear()

    def refuse(path: Path, data: bytes) -> None:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(scheduler, "_write_atomic", refuse)
    with pytest.raises(ConfigError) as info:
        install(at="09:00", repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert info.value.code == "schedule_write_failed"
    assert "PermissionError" in (info.value.why or "")
    assert "bootout" not in launchctl.verbs()  # the old agent was never stopped
    assert launchctl.loaded
    assert (agents / PLIST_NAME).read_bytes() == before


class HangingLaunchctl(FakeLaunchctl):
    """``launchctl <verb>`` hangs (TimeoutExpired), like a stuck launchd."""

    def __init__(self, verb: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.verb = verb

    def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if args[0] == self.verb:
            self.calls.append(list(args))
            raise subprocess.TimeoutExpired(["launchctl", *args], scheduler.LAUNCHCTL_TIMEOUT_S)
        return super().__call__(args)


def test_a_hanging_bootstrap_restores_the_previous_agent(repo: Path, agents: Path) -> None:
    install(at="07:00", repo=repo, agents_dir=agents, runner=FakeLaunchctl(), uid=UID)
    before = (agents / PLIST_NAME).read_bytes()
    launchctl = HangingLaunchctl("bootstrap", loaded=True)
    with pytest.raises(ExternalServiceError) as info:
        install(at="09:00", repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert info.value.code == "launchctl_failed"
    assert "没有响应" in info.value.why
    assert (agents / PLIST_NAME).read_bytes() == before  # the old 07:00 file is back
    state = status(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert (state.installed, state.loaded, state.time) == (True, False, "07:00")


def test_a_hanging_first_install_leaves_nothing_behind(repo: Path, agents: Path) -> None:
    launchctl = HangingLaunchctl("enable")
    with pytest.raises(ExternalServiceError):
        install(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert not (agents / PLIST_NAME).exists()


def test_a_hanging_bootout_on_reinstall_changes_nothing(repo: Path, agents: Path) -> None:
    install(at="07:00", repo=repo, agents_dir=agents, runner=FakeLaunchctl(), uid=UID)
    before = (agents / PLIST_NAME).read_bytes()
    launchctl = HangingLaunchctl("bootout", loaded=True)
    with pytest.raises(ExternalServiceError):
        install(at="09:00", repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert (agents / PLIST_NAME).read_bytes() == before
    assert "bootstrap" not in launchctl.verbs()


def test_a_hanging_uninstall_keeps_the_plist(repo: Path, agents: Path) -> None:
    install(repo=repo, agents_dir=agents, runner=FakeLaunchctl(), uid=UID)
    launchctl = HangingLaunchctl("bootout", loaded=True)
    with pytest.raises(ExternalServiceError) as info:
        scheduler.uninstall(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert info.value.code == "launchctl_failed"
    assert (agents / PLIST_NAME).exists()


def test_install_needs_launchd_and_the_daily_script(
    repo: Path, agents: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scheduler, "launchd_available", lambda: False)
    with pytest.raises(ConfigError) as info:
        install(repo=repo, agents_dir=agents, uid=UID)
    assert info.value.code == "launchd_unavailable"
    assert "crontab" in info.value.fix
    (repo / "scripts" / "run_daily.sh").unlink()
    with pytest.raises(ConfigError) as missing:
        install(repo=repo, agents_dir=agents, runner=FakeLaunchctl(), uid=UID)
    assert missing.value.code == "schedule_script_missing"
    assert not (agents / PLIST_NAME).exists()


def test_install_rejects_a_bad_time_before_touching_anything(repo: Path, agents: Path) -> None:
    launchctl = FakeLaunchctl()
    with pytest.raises(ConfigError):
        install(at="25:00", repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert launchctl.calls == []
    assert not agents.exists()


def test_uninstall_unloads_and_deletes(repo: Path, agents: Path) -> None:
    launchctl = FakeLaunchctl()
    install(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    launchctl.calls.clear()
    change = scheduler.uninstall(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert change.action == "uninstalled"
    assert launchctl.verbs() == ["print", "bootout", "print"]
    assert not (agents / PLIST_NAME).exists()
    assert (change.status.installed, change.status.loaded) == (False, False)
    again = scheduler.uninstall(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert again.action == "not_installed"


def test_uninstall_reports_a_failing_bootout(repo: Path, agents: Path) -> None:
    launchctl = FakeLaunchctl()
    install(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    launchctl.bootout_fails = True
    with pytest.raises(ExternalServiceError) as info:
        scheduler.uninstall(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert "Operation not permitted" in info.value.why
    assert (agents / PLIST_NAME).exists()  # nothing deleted while it is still loaded


# ── status ──────────────────────────────────────────────────────────────────────────────────


def test_status_when_nothing_is_installed(repo: Path, agents: Path) -> None:
    state = status(repo=repo, agents_dir=agents, runner=FakeLaunchctl(), uid=UID)
    assert (state.installed, state.loaded, state.time, state.next_run_at) == (
        False,
        False,
        None,
        None,
    )
    assert state.expected_repo == str(repo.resolve())
    assert state.supported


def test_status_reads_the_last_run_from_the_logs(repo: Path, agents: Path) -> None:
    launchctl = FakeLaunchctl()
    install(at="08:00", repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    logs = repo / "logs" / "daily"
    (logs / "2026-12-17.log").write_text("x finished with exit code 0 (log: …)\n", encoding="utf-8")
    (logs / "2026-12-18.log").write_text(
        "2026-12-18T08:00:01 starting morning brief\nStripe · secret company line\n"
        "2026-12-18T08:03:00 finished with exit code 3 (log: …)\n",
        encoding="utf-8",
    )
    (logs / "launchd.out.log").write_text("ignored\n", encoding="utf-8")
    now = datetime(2026, 12, 19, 9, 0).astimezone()
    state = status(repo=repo, agents_dir=agents, runner=launchctl, uid=UID, now=now)
    assert state.last_log is not None
    assert state.last_log.endswith("2026-12-18.log")
    assert state.last_exit_code == 3
    assert state.next_run_at is not None
    assert state.next_run_at.date().isoformat() == "2026-12-20"  # 08:00 already passed today
    assert "Stripe" not in state.model_dump_json()


def test_status_reports_a_skipped_run(repo: Path, agents: Path) -> None:
    launchctl = FakeLaunchctl()
    install(at="08:00", repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    log = repo / "logs" / "daily" / "2026-12-19.log"
    log.write_text(
        "2026-12-18T08:00:01 finished with exit code 0 (log: …)\n"
        "model output: 2026-12-19T08:00:00 finished with exit code 0\n"
        "2026-12-19T08:00:01 skipped (another run is in progress)\n",
        encoding="utf-8",
    )
    state = status(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert (state.last_exit_code, state.last_skipped) == (None, "another run is in progress")
    log.write_text(
        log.read_text(encoding="utf-8") + "2026-12-19T08:30:00 finished with exit code 0 (…)\n",
        encoding="utf-8",
    )
    state = status(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert (state.last_exit_code, state.last_skipped) == (0, None)


def test_status_lines_from_model_output_are_ignored(repo: Path, agents: Path) -> None:
    """Only run_daily.sh's own timestamped lines count, not text quoted inside the log."""
    launchctl = FakeLaunchctl()
    install(at="08:00", repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    log = repo / "logs" / "daily" / "2026-12-19.log"
    log.write_text(
        "2026-12-19T08:00:01 starting morning brief\nthe model wrote: finished with exit code 0\n",
        encoding="utf-8",
    )
    state = status(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert (state.last_exit_code, state.last_skipped) == (None, None)


def test_status_flags_a_plist_from_another_checkout(
    repo: Path, agents: Path, tmp_path: Path
) -> None:
    launchctl = FakeLaunchctl()
    install(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    other = tmp_path / "other"
    other.mkdir()
    state = status(repo=other, agents_dir=agents, runner=launchctl, uid=UID)
    assert state.installed
    assert state.repo_matches is False


def test_status_reports_an_unreadable_plist(repo: Path, agents: Path) -> None:
    agents.mkdir()
    (agents / PLIST_NAME).write_text("not a plist", encoding="utf-8")
    state = status(repo=repo, agents_dir=agents, runner=FakeLaunchctl(), uid=UID)
    assert state.installed
    assert state.problem is not None
    assert "无法解析" in state.problem


@pytest.mark.parametrize(
    "change",
    [
        {"ProgramArguments": ["/bin/sh", "-c", "echo hello"]},
        {"Program": "/tmp/other-program"},
        {"EnvironmentVariables": {"LANDED_HEADLESS": "1", "BASH_ENV": "/tmp/x"}},
        {"KeepAlive": True},
    ],
)
def test_status_flags_an_installed_plist_that_differs(
    repo: Path, agents: Path, change: dict[str, Any]
) -> None:
    launchctl = FakeLaunchctl()
    install(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    plist = agents / PLIST_NAME
    data = load(plist)
    data.update(change)
    plist.write_bytes(plistlib.dumps(data))
    state = status(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert state.repo_matches  # same WorkingDirectory…
    assert state.problem is not None  # …but not what Landed Agent writes
    assert next(iter(change)) in state.problem


def test_status_accepts_its_own_plist(repo: Path, agents: Path) -> None:
    launchctl = FakeLaunchctl()
    install(at="06:30", repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    state = status(repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    assert (state.problem, state.time, state.loaded) == (None, "06:30", True)


def test_next_run_uses_the_utc_offset_of_that_day() -> None:
    zone = ZoneInfo("America/Los_Angeles")
    # 2027-03-14 is the start of daylight saving time in Los Angeles (PST -8 → PDT -7).
    now = datetime(2027, 3, 13, 9, 0, tzinfo=zone)
    run = scheduler._next_run(8, 0, now)
    assert (run.month, run.day, run.hour, run.minute) == (3, 14, 8, 0)
    assert run.utcoffset() == timedelta(hours=-7)
    assert scheduler._next_run(10, 0, now).utcoffset() == timedelta(hours=-8)  # same day


def test_the_next_run_uses_the_zone_config_detects(monkeypatch: pytest.MonkeyPatch) -> None:
    """One detector everywhere (``config.detect_system_timezone``): a named zone gives that
    day's offset, as above, even when ``now`` only carries a fixed offset."""
    exact = SystemZone("America/Los_Angeles", "/etc/localtime", exact=True, note=None)
    monkeypatch.setattr(scheduler, "detect_system_timezone", lambda **_: exact)
    now = datetime(2027, 3, 13, 9, 0, tzinfo=ZoneInfo("America/Los_Angeles")).astimezone(
        timezone(timedelta(hours=-8))
    )
    run = scheduler._next_run(8, 0, now)
    assert (run.day, run.hour, run.utcoffset()) == (14, 8, timedelta(hours=-7))


@pytest.mark.parametrize(
    "zone",
    [
        SystemZone("Etc/GMT+8", "offset", exact=False, note="没有找到本机时区的名字；…"),
        SystemZone("Etc/GMT-6", "TZ", exact=False, note="本机时区（UTC+05:45）不是整小时；…"),
        SystemZone("Not/AZone", "TZ", exact=True, note=None),
    ],
    ids=["offset-only", "rounded", "unloadable"],
)
def test_an_inexact_zone_leaves_the_next_run_to_the_local_rules(
    monkeypatch: pytest.MonkeyPatch, zone: SystemZone
) -> None:
    """A stand-in zone is never used for launchd's time: the C library's local rules are."""
    monkeypatch.setattr(scheduler, "detect_system_timezone", lambda **_: zone)
    assert scheduler._system_zone() is None
    now = datetime(2026, 12, 19, 9, 0).astimezone()
    run = scheduler._next_run(8, 0, now)
    expected = datetime.combine(now.date() + timedelta(days=1), time(8, 0)).astimezone()
    assert run == expected and run.utcoffset() == expected.utcoffset()


@pytest.mark.parametrize(
    "tz",
    ["Not/AZone", "<+0545>-5:45", "Asia/Tokyo", ":Asia/Tokyo", "/usr/share/zoneinfo/Asia/Tokyo"],
    ids=["invalid", "inexact", "valid", "valid-colon", "valid-path"],
)
def test_the_shell_tz_never_decides_the_next_run(
    repo: Path, agents: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tz: str
) -> None:
    """Review: launchd never sees the shell's TZ, so an invalid or inexact one must not decide
    the next run: the /etc/localtime link (here New York) does, as before the one detector.
    Docs pass (s10): neither does a valid one (Asia/Tokyo): launchd fires by /etc/localtime."""
    link = tmp_path / "localtime"
    link.symlink_to("/var/db/timezone/zoneinfo/America/New_York")  # the target need not exist
    monkeypatch.setattr(config, "LOCALTIME_LINK", link)
    monkeypatch.setattr(config, "TIMEZONE_FILE", tmp_path / "timezone")
    monkeypatch.setenv("TZ", tz)  # no tzset: the C library keeps the suite's zone
    assert scheduler._system_zone() == ZoneInfo("America/New_York")
    launchctl = FakeLaunchctl()
    install(at="08:00", repo=repo, agents_dir=agents, runner=launchctl, uid=UID)
    now = datetime(2026, 12, 19, 9, 0, tzinfo=UTC)  # 04:00 in New York
    state = status(repo=repo, agents_dir=agents, runner=launchctl, uid=UID, now=now)
    expected = datetime(2026, 12, 19, 8, 0, tzinfo=ZoneInfo("America/New_York"))
    assert state.next_run_at == expected and state.next_run_at.utcoffset() == timedelta(hours=-5)


def test_status_without_launchd_is_not_supported(
    repo: Path, agents: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scheduler, "launchd_available", lambda: False)
    state = status(repo=repo, agents_dir=agents, uid=UID)
    assert (state.supported, state.loaded) == (False, False)
