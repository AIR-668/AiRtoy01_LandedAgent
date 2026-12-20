"""Daily morning brief as a macOS LaunchAgent (INTERFACES §9).

``install`` renders ``scripts/launchd/com.landedagent.daily.plist.example`` (absolute repository
path, ``HH:MM``, log directory), writes ``~/Library/LaunchAgents/com.landedagent.daily.plist``
atomically and loads it with ``launchctl bootstrap gui/<uid> <plist>``; ``uninstall`` runs
``launchctl bootout gui/<uid>/com.landedagent.daily`` and deletes the file; ``status`` reads the
file and asks ``launchctl print gui/<uid>/com.landedagent.daily`` (exit status only — its output
"is NOT API", ``man launchctl``).

The job can only ever run ``/bin/bash <repo>/scripts/run_daily.sh`` with ``LANDED_HEADLESS=1``:
the plist is built in code from a fixed key set (:func:`render_plist` only checks that the
template still matches it and refuses a changed one), and :func:`status` reports an installed
plist that differs from what Landed Agent would write. ``run_daily.sh`` is the read-only,
never-applies headless runner (iron rule 4).

The LaunchAgents directory, the ``launchctl`` runner and the uid are injectable so tests never
touch the real system.
"""

from __future__ import annotations

import contextlib
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, tzinfo
from datetime import time as clock
from pathlib import Path
from typing import Any, ClassVar, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from landed_agent.config import detect_system_timezone, project_root
from landed_agent.errors import ConfigError, ExternalServiceError
from landed_agent.logging_setup import redact
from landed_agent.schemas import single_line

__all__ = [
    "DAILY_PATH",
    "DEFAULT_TIME",
    "HEADLESS_ENV",
    "LABEL",
    "PLIST_NAME",
    "InvalidTimeError",
    "ScheduleChange",
    "ScheduleStatus",
    "default_agents_dir",
    "expected_plist",
    "install",
    "launchd_available",
    "parse_time",
    "render_plist",
    "run_launchctl",
    "status",
    "uninstall",
]

LABEL = "com.landedagent.daily"
PLIST_NAME = f"{LABEL}.plist"
DEFAULT_TIME = "08:00"
TEMPLATE_RELATIVE = Path("scripts/launchd") / f"{PLIST_NAME}.example"
SCRIPT_RELATIVE = Path("scripts/run_daily.sh")
LOG_DIR_RELATIVE = Path("logs/daily")
LAUNCHCTL_TIMEOUT_S = 30.0
HEADLESS_ENV = "LANDED_HEADLESS"
#: The smallest ``PATH`` the scheduled run has: launchd's ``_PATH_STDPATH`` (``<paths.h>``)
#: plus the directories ``scripts/run_daily.sh`` appends. Joined with ``os.pathsep`` (``:`` on
#: macOS), so ``shutil.which(…, path=DAILY_PATH)`` in ``doctor`` splits it right everywhere.
DAILY_PATH = os.pathsep.join(
    [
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
        str(Path.home() / ".local/bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
    ]
)
_REPO_PLACEHOLDER = "__REPO__"
_UMASK_PRIVATE = 0o077  # daily logs contain company names and contacts
_BASH = "/bin/bash"
_TIME_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*$")
# run_daily.sh's own status lines: "<timestamp> finished with exit code N (…)" and
# "<timestamp> skipped (reason)". Anchored at the start of a line, after the timestamp.
_STATUS_LINE_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2} "
    r"(?:finished with exit code (?P<code>\d+)|skipped \((?P<reason>[^)\n]{0,160})\))",
    re.MULTILINE,
)
_DAILY_LOG_GLOB = "????-??-??.log"
_LAST_EXIT_SCAN_BYTES = 4096
_RETRY_DELAY_S = 1.0
_MAX_HOUR = 23
_MAX_MINUTE = 59

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


# ── system access (patched in tests) ────────────────────────────────────────────────────────


def default_agents_dir() -> Path:
    """``~/Library/LaunchAgents`` of the current user."""
    return Path.home() / "Library" / "LaunchAgents"


def launchd_available() -> bool:
    """True on macOS with ``launchctl`` on ``PATH``."""
    return sys.platform == "darwin" and shutil.which("launchctl") is not None


def run_launchctl(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run ``launchctl <args>`` (argument list, no shell, 30 s timeout)."""
    return subprocess.run(  # noqa: S603 - fixed program, argument list
        ["launchctl", *args],  # noqa: S607 - launchctl lives in /bin on every macOS
        capture_output=True,
        text=True,
        timeout=LAUNCHCTL_TIMEOUT_S,
        check=False,
    )


# ── models ──────────────────────────────────────────────────────────────────────────────────


class ScheduleStatus(BaseModel):
    """State of the daily LaunchAgent (``landed schedule status``)."""

    label: str = LABEL
    plist_path: str
    supported: bool
    installed: bool
    loaded: bool
    time: str | None = None
    repo: str | None = None
    expected_repo: str
    repo_matches: bool = False
    log_dir: str
    last_log: str | None = None
    last_run_at: datetime | None = None
    last_exit_code: int | None = None
    last_skipped: str | None = None
    next_run_at: datetime | None = None
    problem: str | None = None


class ScheduleChange(BaseModel):
    """Result of :func:`install` / :func:`uninstall`."""

    action: Literal["installed", "reinstalled", "uninstalled", "not_installed"]
    status: ScheduleStatus


# ── time / rendering ────────────────────────────────────────────────────────────────────────


class InvalidTimeError(ConfigError):
    """``--time`` is not ``HH:MM`` (a usage error: exit 2)."""

    code = "invalid_time"
    exit_code: ClassVar[int] = 2
    title = "时间格式不对"


def parse_time(value: str) -> tuple[int, int]:
    """``"08:00"`` → ``(8, 0)``; 24-hour clock, local time.

    Raises:
        InvalidTimeError: not ``HH:MM`` between 00:00 and 23:59 (exit 2).
    """
    match = _TIME_RE.match(value or "")
    hour, minute = (int(match.group(1)), int(match.group(2))) if match else (-1, -1)
    if not (0 <= hour <= _MAX_HOUR and 0 <= minute <= _MAX_MINUTE):
        shown = single_line(value or "")[:20] or "（空）"
        raise InvalidTimeError(
            f"`--time {shown}` 不是有效的时间。",
            why="定时晨报需要 24 小时制的本地时间 HH:MM，范围 00:00–23:59。",
            fix="运行 `uv run landed schedule install --time 08:00`（08:00 换成你想要的时间）。",
            details={"value": shown},
        )
    return hour, minute


def _format_time(hour: int, minute: int) -> str:
    return f"{hour:02d}:{minute:02d}"


def expected_plist(repo: Path, hour: int, minute: int) -> dict[str, Any]:
    """Every key of the LaunchAgent, built in code: nothing else is ever written."""
    log_dir = repo / LOG_DIR_RELATIVE
    return {
        "Label": LABEL,
        "ProgramArguments": [_BASH, str(repo / SCRIPT_RELATIVE)],
        "WorkingDirectory": str(repo),
        "EnvironmentVariables": {HEADLESS_ENV: "1"},
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "StandardOutPath": str(log_dir / "launchd.out.log"),
        "StandardErrorPath": str(log_dir / "launchd.err.log"),
        "Umask": _UMASK_PRIVATE,
        "RunAtLoad": False,
        "ProcessType": "Background",
    }


def _interval(data: dict[str, Any]) -> tuple[int, int] | None:
    interval = data.get("StartCalendarInterval")
    if not isinstance(interval, dict) or set(interval) - {"Hour", "Minute"}:
        return None
    hour, minute = interval.get("Hour"), interval.get("Minute", 0)
    if type(hour) is not int or type(minute) is not int:  # bool is an int subclass
        return None
    if not (0 <= hour <= _MAX_HOUR and 0 <= minute <= _MAX_MINUTE):
        return None
    return hour, minute


def _differences(data: dict[str, Any], repo: Path) -> list[str]:
    """Keys of ``data`` that differ from :func:`expected_plist` (any valid time is fine)."""
    at = _interval(data) or (-1, -1)
    expected = expected_plist(repo, *at)
    keys = sorted(set(data) | set(expected))
    return [key for key in keys if data.get(key) != expected.get(key)]


def _substitute(value: Any, repo: str) -> Any:
    if isinstance(value, str):
        return value.replace(_REPO_PLACEHOLDER, repo)
    if isinstance(value, list):
        return [_substitute(item, repo) for item in value]
    if isinstance(value, dict):
        return {key: _substitute(item, repo) for key, item in value.items()}
    return value


def _template_error(why: str, template: Path) -> ConfigError:
    return ConfigError(
        "无法生成定时任务的配置文件。",
        why=why,
        fix=f"用仓库里的原版恢复 `{template}`（例如 `git checkout -- {TEMPLATE_RELATIVE}`），"
        "然后重新运行 `uv run landed schedule install`。",
        code="schedule_template_invalid",
        title="定时任务模板有误",
    )


def render_plist(*, repo: Path, hour: int, minute: int, template: Path | None = None) -> bytes:
    """The LaunchAgent plist for ``repo`` at ``hour:minute`` (XML bytes).

    The output is :func:`expected_plist` (fixed keys, ``LANDED_HEADLESS=1``, only
    ``run_daily.sh``). The template is the human-readable copy of the same thing: with
    ``__REPO__`` replaced it must contain exactly those keys and values (any valid time), so a
    changed template is refused instead of being installed.

    Raises:
        ConfigError: the template is missing, unreadable, or differs (another program, an extra
            key such as ``Program`` / ``KeepAlive``, another environment variable…).
    """
    repo = repo.expanduser().resolve()
    template = template or repo / TEMPLATE_RELATIVE
    try:
        data = plistlib.loads(template.read_bytes())
    except (OSError, plistlib.InvalidFileException, ValueError) as exc:
        raise _template_error(f"读不到或解析不了模板（{type(exc).__name__}）。", template) from exc
    if not isinstance(data, dict):
        raise _template_error("模板的顶层不是 <dict>。", template)
    changed = _differences(_substitute(data, str(repo)), repo)
    if changed:
        raise _template_error(
            "模板和 Landed Agent 内置的定时任务不一致（" + "、".join(changed[:5]) + "）："
            f"它只能用 `{_BASH} __REPO__/{SCRIPT_RELATIVE}` 运行只读晨报，"
            f"并且只设置 {HEADLESS_ENV}=1。",
            template,
        )
    return plistlib.dumps(expected_plist(repo, hour, minute), fmt=plistlib.FMT_XML, sort_keys=False)


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        Path(tmp).chmod(0o644)
        Path(tmp).replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            Path(tmp).unlink()
        raise


# ── status ──────────────────────────────────────────────────────────────────────────────────


def _target(uid: int) -> str:
    return f"gui/{uid}/{LABEL}"


def _is_loaded(runner: Runner, uid: int) -> bool:
    try:
        return runner(["print", _target(uid)]).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _last_run(
    log_dir: Path,
) -> tuple[Path | None, datetime | None, int | None, str | None]:
    """``(log, when, exit code, skipped reason)`` from the newest daily log.

    Only ``run_daily.sh``'s own status lines are parsed (the last one wins): ``finished with
    exit code N`` gives the exit code, ``skipped (reason)`` a run that never started (another
    run held the lock). Everything else in the log (company names…) is never read into the
    status.
    """
    logs = sorted(log_dir.glob(_DAILY_LOG_GLOB)) if log_dir.is_dir() else []
    if not logs:
        return None, None, None, None
    latest = logs[-1]
    when = datetime.fromtimestamp(latest.stat().st_mtime).astimezone()
    try:
        with latest.open("rb") as handle:
            handle.seek(max(latest.stat().st_size - _LAST_EXIT_SCAN_BYTES, 0))
            tail = handle.read().decode("utf-8", errors="replace")
    except OSError:
        tail = ""
    matches = list(_STATUS_LINE_RE.finditer(tail))
    if not matches:
        return latest, when, None, None
    last = matches[-1]
    if last.group("code") is not None:
        return latest, when, int(last.group("code")), None
    return latest, when, None, single_line(last.group("reason") or "") or "skipped"


def _system_zone() -> tzinfo | None:
    """The zone launchd fires the job in: :func:`config.detect_system_timezone` with
    ``use_tz=False`` (the one detector of ``landed doctor`` and ``LANDED_TIMEZONE``'s default),
    when it names the zone exactly.

    The shell's ``TZ`` is always ignored, a valid one (``Asia/Tokyo``) included: launchd never
    sees it, so the ``/etc/localtime`` link (then ``/etc/timezone``) decides when the job fires.
    ``None`` when neither names the zone (only the current offset is known): the C library then
    applies its local rules per date, which is all that is left (they follow ``TZ`` when the
    shell sets it).
    """
    zone = detect_system_timezone(use_tz=False)
    if not zone.exact:
        return None
    with contextlib.suppress(Exception):  # ZoneInfoNotFoundError, ValueError, OSError
        return ZoneInfo(zone.name)
    return None


def _next_run(hour: int, minute: int, now: datetime) -> datetime:
    """The next ``hour:minute`` wall-clock time after ``now``, with that day's UTC offset (DST)."""
    zone = now.tzinfo if isinstance(now.tzinfo, ZoneInfo) else _system_zone()
    if zone is None:  # no named zone: let the C library apply the local rules per date
        local = now.astimezone().replace(tzinfo=None)
        candidate = datetime.combine(local.date(), clock(hour, minute))
        if candidate <= local:
            candidate = datetime.combine(local.date() + timedelta(days=1), clock(hour, minute))
        return candidate.astimezone()
    local = now.astimezone(zone)
    candidate = datetime.combine(local.date(), clock(hour, minute), tzinfo=zone)
    if candidate <= local:
        candidate = datetime.combine(local.date() + timedelta(days=1), clock(hour, minute), zone)
    return candidate


def _read_installed(plist: Path) -> tuple[str | None, str | None, str | None]:
    """``(HH:MM, repo, problem)`` from an installed plist.

    ``problem`` is set when the file is not exactly what :func:`install` writes for its own
    ``WorkingDirectory`` (another program, extra keys or environment variables…), so a foreign
    or edited job is never reported as the read-only morning brief.
    """
    try:
        data = plistlib.loads(plist.read_bytes())
    except (OSError, plistlib.InvalidFileException, ValueError) as exc:
        return None, None, f"无法解析配置文件（{type(exc).__name__}）"
    if not isinstance(data, dict):
        return None, None, "配置文件的格式不对"
    found = _interval(data)
    at = _format_time(*found) if found else None
    repo = data.get("WorkingDirectory")
    repo = repo if isinstance(repo, str) and repo else None
    changed = _differences(data, Path(repo)) if repo else ["WorkingDirectory"]
    problem = None
    if changed:
        problem = "配置文件被改过，不是 Landed Agent 写的只读晨报（" + "、".join(changed[:4]) + "）"
    return at, repo, problem


def status(
    *,
    repo: Path | None = None,
    agents_dir: Path | None = None,
    runner: Runner | None = None,
    uid: int | None = None,
    now: datetime | None = None,
) -> ScheduleStatus:
    """Inspect the LaunchAgent without changing anything."""
    repo = (repo or project_root()).expanduser().resolve()
    plist = (agents_dir or default_agents_dir()) / PLIST_NAME
    supported = runner is not None or launchd_available()
    runner = runner or run_launchctl
    log_dir = repo / LOG_DIR_RELATIVE
    installed = plist.is_file()
    at, installed_repo, problem = _read_installed(plist) if installed else (None, None, None)
    last_log, last_at, last_exit, skipped = _last_run(log_dir)
    next_run: datetime | None = None
    # the uid only when launchd is there: Windows has no os.getuid (status reports unsupported)
    loaded = supported and _is_loaded(runner, _current_uid() if uid is None else uid)
    if at is not None and loaded:
        hour, minute = (int(part) for part in at.split(":"))
        next_run = _next_run(hour, minute, now or datetime.now().astimezone())
    return ScheduleStatus(
        plist_path=str(plist),
        supported=supported,
        installed=installed,
        loaded=loaded,
        time=at,
        repo=installed_repo,
        expected_repo=str(repo),
        repo_matches=installed_repo is not None and Path(installed_repo) == repo,
        log_dir=str(log_dir),
        last_log=str(last_log) if last_log else None,
        last_run_at=last_at,
        last_exit_code=last_exit,
        last_skipped=skipped,
        next_run_at=next_run,
        problem=problem,
    )


# ── install / uninstall ─────────────────────────────────────────────────────────────────────


def _unsupported() -> ConfigError:
    return ConfigError(
        "这台电脑上没有 launchd，无法安装定时晨报。",
        why="`landed schedule` 用的是 macOS 的 launchd（launchctl）。",
        fix="在其他系统上用 cron：运行 `crontab -e`，粘贴 `scripts/launchd/crontab.example` "
        "里的那一行，并把 __REPO__ 换成仓库的绝对路径。",
        code="launchd_unavailable",
        title="不支持定时任务",
    )


def _current_uid() -> int:
    """``os.getuid()`` for ``gui/<uid>``; :func:`_unsupported` where there is none (Windows,
    which has no launchd either) instead of an ``AttributeError``."""
    getuid: Callable[[], int] | None = getattr(os, "getuid", None)
    if getuid is None:
        raise _unsupported()
    return getuid()


def _launchctl_error(action: str, result: subprocess.CompletedProcess[str], fix: str) -> Exception:
    stderr = single_line(redact(result.stderr or result.stdout or ""))[:160]
    return ExternalServiceError(
        f"launchctl 无法{action}定时晨报。",
        why=f"`launchctl` 退出码 {result.returncode}" + (f"：{stderr}" if stderr else "。"),
        fix=fix,
        code="launchctl_failed",
        title="定时任务操作失败",
        details={"returncode": result.returncode},
    )


def _run(
    runner: Runner, args: Sequence[str], action: str, fix: str
) -> subprocess.CompletedProcess[str]:
    """``runner(args)``; a hang or a launch failure becomes an :class:`ExternalServiceError`."""
    try:
        return runner(args)
    except (OSError, subprocess.SubprocessError) as exc:
        why = (
            f"`launchctl` 在 {round(LAUNCHCTL_TIMEOUT_S)} 秒内没有响应。"
            if isinstance(exc, subprocess.TimeoutExpired)
            else f"`launchctl` 无法运行（{type(exc).__name__}）。"
        )
        raise ExternalServiceError(
            f"launchctl 无法{action}定时晨报。",
            why=why,
            fix=fix,
            code="launchctl_failed",
            title="定时任务操作失败",
        ) from exc


def _write_error(path: Path, exc: OSError) -> ConfigError:
    return ConfigError(
        f"无法写入定时任务的配置文件 {path.name}。",
        why=f"写入 {path.parent} 失败（{type(exc).__name__}）；原来的定时任务没有改动。",
        fix=f"确认 {path.parent} 属于你并且可写（`ls -ld ~/Library/LaunchAgents`），"
        "再运行 `uv run landed schedule install`。",
        code="schedule_write_failed",
        title="定时任务没有安装",
    )


def _bootstrap(
    runner: Runner, uid: int, plist: Path, sleep: Callable[[float], None], fix: str
) -> subprocess.CompletedProcess[str]:
    """``enable`` + ``bootstrap`` (one retry: ``bootout`` finishes asynchronously)."""
    _run(runner, ["enable", _target(uid)], "加载", fix)  # a disabled label cannot be loaded
    result = _run(runner, ["bootstrap", f"gui/{uid}", str(plist)], "加载", fix)
    if result.returncode != 0:
        sleep(_RETRY_DELAY_S)
        result = _run(runner, ["bootstrap", f"gui/{uid}", str(plist)], "加载", fix)
    return result


def _restore(  # noqa: PLR0917 - one call site, every argument is needed
    plist: Path,
    previous: bytes | None,
    was_loaded: bool,
    runner: Runner,
    uid: int,
    sleep: Callable[[float], None],
    *,
    bootstrapped: bool = True,
) -> bool:
    """After a failed install: put back the previous plist (or none) and, when the old agent
    was loaded before, load it again. True when the previous state is back.

    ``bootstrapped`` says whether the failed install got as far as loading the new plist; if it
    did and launchd still runs an agent that cannot be stopped, that agent may be the new one.
    """
    if _is_loaded(runner, uid):  # the new agent (or a half-stopped old one)
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            runner(["bootout", _target(uid)])
        if bootstrapped and _is_loaded(runner, uid):
            # launchd may still run what the failed install loaded: leave its plist in place so
            # `schedule status` shows the time that really runs, and don't claim a restore
            return False
    try:
        if previous is None:
            plist.unlink(missing_ok=True)
        else:
            _write_atomic(plist, previous)
    except OSError:
        return False
    if previous is None or not was_loaded or _is_loaded(runner, uid):
        return True
    try:
        return _bootstrap(runner, uid, plist, sleep, "").returncode == 0
    except ExternalServiceError:
        return False


def install(
    *,
    at: str = DEFAULT_TIME,
    repo: Path | None = None,
    agents_dir: Path | None = None,
    runner: Runner | None = None,
    uid: int | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> ScheduleChange:
    """Write and load the LaunchAgent that runs ``scripts/run_daily.sh`` every day at ``at``.

    The new plist is written first (a write error changes nothing), then a loaded agent is
    unloaded (``bootout``) and the new one loaded. When loading fails (an error or a
    ``launchctl`` that hangs), the previous plist is put back and, if it was running, loaded
    again, so a failed reinstall never turns off a working schedule.

    Raises:
        ConfigError: bad time, no launchd, missing ``run_daily.sh``, a tampered template, or
            the plist / log directory cannot be written (``schedule_write_failed``).
        ExternalServiceError: ``launchctl`` failed, timed out or ``bootstrap`` failed twice;
            ``details["restored"]`` says whether the previous agent is back.
    """
    hour, minute = parse_time(at)
    if runner is None:
        if not launchd_available():
            raise _unsupported()
        runner = run_launchctl
    repo = (repo or project_root()).expanduser().resolve()
    if not (repo / SCRIPT_RELATIVE).is_file():
        raise ConfigError(
            f"在 `{repo}` 里找不到 {SCRIPT_RELATIVE}。",
            why="定时任务运行的是仓库里的只读晨报脚本 run_daily.sh。",
            fix="在 Landed Agent 仓库根目录（有 README.md 的那一层）里运行 "
            "`uv run landed schedule install`。",
            code="schedule_script_missing",
            title="找不到晨报脚本",
        )
    data = render_plist(repo=repo, hour=hour, minute=minute)
    uid = _current_uid() if uid is None else uid
    plist = (agents_dir or default_agents_dir()) / PLIST_NAME
    existed = plist.is_file()
    retry = f"`uv run landed schedule install --time {_format_time(hour, minute)}`"
    fix = f"运行 `launchctl bootout {_target(uid)}`，再运行 {retry}。"
    try:
        previous = plist.read_bytes() if existed else None
        (repo / LOG_DIR_RELATIVE).mkdir(parents=True, exist_ok=True)
        was_loaded = _is_loaded(runner, uid)
        _write_atomic(plist, data)  # the loaded agent keeps running from launchd's copy
    except OSError as exc:
        raise _write_error(plist, exc) from exc
    bootstrapped = False
    try:
        if was_loaded:
            _run(runner, ["bootout", _target(uid)], "停止旧的", fix)
        bootstrapped = True
        result = _bootstrap(runner, uid, plist, sleep, fix)
        if result.returncode != 0:
            raise _launchctl_error("加载", result, f"稍后再运行 {retry}。")
    except ExternalServiceError as exc:
        restored = _restore(
            plist, previous, was_loaded, runner, uid, sleep, bootstrapped=bootstrapped
        )
        exc.details["restored"] = restored
        if was_loaded:
            exc.why += (
                " 原来的定时任务已恢复，照常运行。" if restored else " 原来的定时任务也没能恢复。"
            )
        raise
    return ScheduleChange(
        action="reinstalled" if existed else "installed",
        status=status(repo=repo, agents_dir=plist.parent, runner=runner, uid=uid),
    )


def uninstall(
    *,
    repo: Path | None = None,
    agents_dir: Path | None = None,
    runner: Runner | None = None,
    uid: int | None = None,
) -> ScheduleChange:
    """Unload the LaunchAgent and delete its plist (no-op when it is not installed).

    The plist is only deleted once the agent is unloaded (a hanging ``launchctl`` leaves both).

    Raises:
        ExternalServiceError: ``launchctl bootout`` failed or hung and the agent is still loaded.
    """
    if runner is None:
        if not launchd_available():
            raise _unsupported()
        runner = run_launchctl
    uid = _current_uid() if uid is None else uid
    plist = (agents_dir or default_agents_dir()) / PLIST_NAME
    existed = plist.is_file()
    was_loaded = _is_loaded(runner, uid)
    fix = f"运行 `launchctl bootout {_target(uid)}`，再运行 `uv run landed schedule uninstall`。"
    if was_loaded:
        result = _run(runner, ["bootout", _target(uid)], "卸载", fix)
        if result.returncode != 0 and _is_loaded(runner, uid):
            raise _launchctl_error("卸载", result, fix)
    if existed:
        plist.unlink()
    return ScheduleChange(
        action="uninstalled" if existed or was_loaded else "not_installed",
        status=status(repo=repo, agents_dir=plist.parent, runner=runner, uid=uid),
    )
