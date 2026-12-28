"""``landed doctor`` / ``/setup-check``: one checklist of everything Landed Agent needs.

:func:`run_checks` returns one :class:`Check` per item, grouped Core / Data / Credentials /
Browser / Automation. Levels follow DESIGN_SYSTEM §3.2: ``success`` ✓, ``info`` i (optional,
not set up — nothing is broken), ``warning`` ! (works with limits), ``error`` ✗ (broken).

Every check that is not ``success`` has a ``fix``: one shell command, run from the repository
root, that can be copied as it is (paths quoted with :func:`shlex.quote`, no comments, no
prose). What the command is for, or what to type into the file it opens, is in ``hint``.

Privacy: secrets are only reported as set / not set — no value, prefix or length is ever read
into a check (``.env``, ``token.json`` and ``.mcp.json`` are inspected, never echoed). Fix
commands show paths relative to the repository or as ``"$HOME"/…``, never the user name.

Every probe that touches the system (Chrome port, Playwright, launchd, ``PATH``, installed
packages) is injectable through :class:`Probes`, so tests never depend on this machine.
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qsl, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, model_validator

from landed_agent import __version__, db, notifier
from landed_agent.config import (
    Settings,
    SystemZone,
    detect_system_timezone,
    env_file_path,
    project_root,
)
from landed_agent.config import today as config_today
from landed_agent.errors import LandedError
from landed_agent.preferences import load_preferences, same_searches
from landed_agent.scheduler import DAILY_PATH, ScheduleStatus
from landed_agent.scheduler import status as schedule_status
from landed_agent.vault_io import vault_missing_what

__all__ = [
    "EXAMPLE_RESUME_FIX",
    "GROUPS",
    "HINT_MAX_CELLS",
    "Check",
    "Probes",
    "copy_example_command",
    "example_reason",
    "example_resume_warning",
    "run_checks",
    "run_outcome",
    "schedule_check",
    "shell_path",
    "spent_today",
    "summarize",
]

Group = Literal["Core", "Data", "Credentials", "Browser", "Automation"]
CheckLevel = Literal["success", "info", "warning", "error"]

#: Display order and Chinese labels of the groups.
GROUPS: dict[str, str] = {
    "Core": "核心",
    "Data": "数据",
    "Credentials": "凭证",
    "Browser": "浏览器",
    "Automation": "自动化",
}

MIN_PYTHON = (3, 11)
BUDGET_WARN_RATIO = 0.8
CDP_TIMEOUT_S = 0.5
SETUP = "bash scripts/setup.sh"
SYNC = "uv sync --all-extras"
INSTALL_SCHEDULE = "uv run landed schedule install --time {at}"
CHROMIUM_INSTALL = "uv run playwright install chromium"
_REQUIRED_PACKAGES = (
    "pydantic",
    "pydantic_settings",
    "typer",
    "rich",
    "frontmatter",
    "yaml",
    "jinja2",
    "openpyxl",
    "pypdf",
    "tenacity",
    "httpx",
)
# extra → (import names, what it unlocks)
_OPTIONAL_EXTRAS: dict[str, tuple[tuple[str, ...], str]] = {
    "scout": (("jobspy",), "/scout 抓取"),
    "resume": (("weasyprint", "pypdfium2"), "简历 PDF"),
    "intel": (("crawl4ai", "tavily", "exa_py"), "/prep 面经"),
    "apply": (("playwright", "browser_use"), "/apply 填表"),
    "gmail": (("googleapiclient", "google_auth_oauthlib"), "/sync-gmail"),
    "llm": (("openai",), "OpenAI 评分"),
}
_PROFILE_FILES = ("master_resume", "applicant_profile", "job_preferences")
_PROFILE_NAMES = {
    "master_resume": "简历母版",
    "applicant_profile": "申请资料",
    "job_preferences": "求职偏好",
}
_EXAMPLE_EMAIL = "@example.com"
_PREFERENCES_FILE = "Job_Preferences.md"
#: What the user loses while Job_Preferences.md is missing or still the example.
_NO_RADAR = "/scout 和晨报的岗位雷达不会运行"
_MCP_PLACEHOLDER = "<your-"
_SECRET_NAME = re.compile(r"key|token|secret|password|auth", re.IGNORECASE)
#: Where each webhook secret comes from (a hint: ≤ 56 cells, no commands).
_WHERE_TO_GET = {
    "slack": "Slack 应用 → Incoming Webhooks，填进 SLACK_WEBHOOK_URL",
    "feishu": "飞书群机器人 → 自定义机器人，填进 FEISHU_WEBHOOK_URL",
    "discord": "频道设置 → 整合 → Webhook，填进 DISCORD_WEBHOOK_URL",
    "telegram": "找 @BotFather 建机器人，再填 token 和 chat id",
}
#: A hint fits on one line after ``      修复：`` at 80 columns.
HINT_MAX_CELLS = 56
#: The hint when the system zone has no exact name: the ``.env`` line, with an example zone
#: (``{}``: the one the zone's note suggests, see :func:`_tz_hint`).
_TZ_HINT = "加一行 LANDED_TIMEZONE={}，换成你的时区"
_TZ_EXAMPLE = "America/Los_Angeles"
#: The example of a :class:`SystemZone` note (``LANDED_TIMEZONE=Asia/Kolkata`` for a half-hour
#: offset, ``America/Los_Angeles`` when no zone name was found).
_NOTE_EXAMPLE = re.compile(r"`LANDED_TIMEZONE=([^`\s]+)`")
_LINK_COMMAND = (
    'mkdir -p "$HOME/.local/bin" && ln -sf "$(command -v {name})" "$HOME/.local/bin/{name}"'
)
#: Where uv's installer puts uv (``scripts/setup.sh`` searches the same two folders).
_UV_HOME_DIRS = (".local/bin", ".cargo/bin")
#: The line ``scripts/setup.sh`` prints when uv is installed but not on ``PATH``.
_PATH_COMMAND = "echo 'export PATH=\"{folder}:$PATH\"' >> {rc} && source {rc}"


class Check(BaseModel):
    """One checklist line.

    ``ok`` is True for success and info. Every other level has a ``fix``: one copyable shell
    command, run from the repository root. ``hint`` says what it is for (optional).
    """

    key: str
    group: Group
    name: str
    ok: bool
    level: CheckLevel
    detail: str
    fix: str | None = None
    hint: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Check:
        if self.ok != (self.level in {"success", "info"}):
            raise ValueError("ok must be True exactly for success / info checks")
        if self.level != "success" and not (self.fix or "").strip():
            raise ValueError(f"check {self.key!r} needs a fix command")
        return self


# ── paths for humans and for shells ─────────────────────────────────────────────────────────


def shell_path(path: Path | str, root: Path) -> str:
    """``path`` for a fix command run from ``root``: relative inside the repository, else
    ``"$HOME"/…`` under the home directory, else absolute — always :func:`shlex.quote`-d."""
    target = Path(path).expanduser()
    with contextlib.suppress(ValueError, OSError, RuntimeError):
        return shlex.quote(target.resolve().relative_to(root.resolve()).as_posix())
    with contextlib.suppress(ValueError, OSError, RuntimeError):
        relative = target.resolve().relative_to(Path.home().resolve()).as_posix()
        return '"$HOME"/' + shlex.quote(relative)
    return shlex.quote(str(_resolved(target)))


def edit_file_command(target: str) -> str:
    """Open the already quoted ``target`` in a text editor: TextEdit on macOS (``open -e``),
    Notepad on Windows (the same line works in PowerShell, which reads ``'…'`` literally)."""
    return f"notepad {target}" if sys.platform == "win32" else f"open -e {target}"


def open_url_command(url: str) -> str:
    """Open ``url`` (an Obsidian link) with its app: ``open`` on macOS, ``Start-Process`` in
    PowerShell on Windows."""
    quoted = shlex.quote(url)
    return f"Start-Process {quoted}" if sys.platform == "win32" else f"open {quoted}"


def _display_path(path: Path | str, root: Path) -> str:
    """``path`` for reading: relative inside the repository, ``~/…`` under home, else the
    resolved absolute path (like :func:`shell_path`, so ``.env`` and the vault read the same)."""
    target = Path(path).expanduser()
    with contextlib.suppress(ValueError, OSError, RuntimeError):
        return target.resolve().relative_to(root.resolve()).as_posix()
    with contextlib.suppress(ValueError, OSError, RuntimeError):
        return "~/" + target.resolve().relative_to(Path.home().resolve()).as_posix()
    return str(_resolved(target))


def _resolved(path: Path) -> Path:
    """``path`` with symlinks resolved (``/tmp`` → ``/private/tmp``), as given if that fails."""
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return path


def _inside(path: Path, root: Path) -> bool:
    with contextlib.suppress(ValueError, OSError, RuntimeError):
        path.expanduser().resolve().relative_to(root.resolve())
        return True
    return False


# ── probes ──────────────────────────────────────────────────────────────────────────────────


def _cdp_listening(port: int) -> bool:
    """True when something accepts TCP connections on ``127.0.0.1:port`` (loopback only)."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=CDP_TIMEOUT_S):
            return True
    except OSError:
        return False


def _renderers() -> list[str]:
    from landed_agent.resume_engine import available_renderers  # noqa: PLC0415 - slow import

    return available_renderers()


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _daily_which(name: str) -> str | None:
    """Where ``scripts/run_daily.sh`` finds ``name`` under launchd's minimal ``PATH``."""
    return shutil.which(name, path=DAILY_PATH)


_MACOS_PYTHON_STUB = "/usr/bin/python3"
_CLT_PYTHON = Path("/Library/Developer/CommandLineTools/usr/bin/python3")


def _home_uv() -> Path | None:
    """uv installed in the home folder (``~/.local/bin`` or ``~/.cargo/bin``), if it is."""
    for folder in _UV_HOME_DIRS:
        candidate = Path.home() / folder / "uv"
        if candidate.is_file():
            return candidate
    return None


def _login_shell() -> str:
    """The user's shell (``$SHELL``), e.g. ``/bin/zsh``."""
    return os.environ.get("SHELL", "")


def _developer_tools() -> bool:
    """True when ``/usr/bin/python3`` (a stub on macOS) has a real Python behind it.

    The stub runs ``<xcode-select -p>/usr/bin/python3`` and otherwise opens an install dialog,
    so this only looks for that file (``xcode-select -p`` prints a path, nothing is installed).
    """
    try:
        found = subprocess.run(
            ["/usr/bin/xcode-select", "-p"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return _CLT_PYTHON.exists()
    developer_dir = found.stdout.strip()
    if found.returncode == 0 and developer_dir:
        return (Path(developer_dir) / "usr/bin/python3").exists()
    return _CLT_PYTHON.exists()


@dataclass
class Probes:
    """Everything :func:`run_checks` asks the system (replace any of them in tests).

    ``which`` searches this shell's ``PATH``; ``daily_which`` the ``PATH`` the scheduled run
    gets (launchd's ``/usr/bin:/bin:/usr/sbin:/sbin`` plus the directories ``run_daily.sh``
    appends). ``developer_tools`` says whether macOS's ``/usr/bin/python3`` stub has a real
    Python behind it (the Xcode command line tools). ``home_uv`` finds uv where its installer
    puts it, ``login_shell`` is ``$SHELL`` and ``system_zone`` the zone the system shows
    (:func:`landed_agent.config.detect_system_timezone`: its name, and whether it is exact).
    """

    which: Callable[[str], str | None] = shutil.which
    daily_which: Callable[[str], str | None] = _daily_which
    has_module: Callable[[str], bool] = _has_module
    cdp_listening: Callable[[int], bool] = _cdp_listening
    renderers: Callable[[], list[str]] = _renderers
    schedule: Callable[[], ScheduleStatus] = schedule_status
    developer_tools: Callable[[], bool] = _developer_tools
    home_uv: Callable[[], Path | None] = _home_uv
    login_shell: Callable[[], str] = _login_shell
    system_zone: Callable[[], SystemZone] = detect_system_timezone
    python_version: tuple[int, int, int] = field(
        default_factory=lambda: (
            sys.version_info.major,
            sys.version_info.minor,
            sys.version_info.micro,
        )
    )
    platform_name: str = field(default_factory=lambda: sys.platform)


#: Package-manager installs only (CLAUDE.md, SOC-safe habits: never ``curl … | sh``).
_INSTALLS: dict[str, dict[str, str]] = {
    "uv": {
        "darwin": "brew install uv",
        "win32": "winget install --id astral-sh.uv -e",
        "other": "pipx install uv",
    },
    "claude": {
        "darwin": "brew install --cask claude-code",
        "win32": "winget install Anthropic.ClaudeCode",
        "other": "npm install -g @anthropic-ai/claude-code",
    },
}


def install_command(program: str, platform_name: str) -> str:
    """The package-manager command that installs ``program`` on ``platform_name``."""
    commands = _INSTALLS[program]
    return commands.get(platform_name, commands["other"])


def _check(  # noqa: PLR0917 - table-like constructor, one row per call
    key: str,
    group: Group,
    name: str,
    level: CheckLevel,
    detail: str,
    fix: str | None = None,
    hint: str | None = None,
) -> Check:
    return Check(
        key=key,
        group=group,
        name=name,
        ok=level in {"success", "info"},
        level=level,
        detail=detail,
        fix=fix,
        hint=hint,
    )


def _program_check(
    key: str, group: Group, probes: Probes, *, missing: Check, scheduled: bool = True
) -> Check:
    """``missing`` when ``key`` is not on ``PATH``; a warning when the scheduled run cannot
    find it (only with the v1.x daily schedule switched on); success otherwise."""
    if not probes.which(key):
        return missing
    if not scheduled:
        return _check(key, group, missing.name, "success", "已安装")
    if probes.daily_which(key):
        return _check(key, group, missing.name, "success", "已安装（定时晨报也能找到）")
    return _check(
        key,
        group,
        missing.name,
        "warning",
        f"终端里有 {key}，但定时晨报的 PATH 里找不到它",
        _LINK_COMMAND.format(name=key),
        "链接到 ~/.local/bin，定时晨报会在那里找",
    )


# ── Core ────────────────────────────────────────────────────────────────────────────────────


def _missing_uv(probes: Probes) -> Check:
    """uv not on ``PATH``: add its folder when it is installed (what ``setup.sh`` prints),
    else install it."""
    found = probes.home_uv()
    if found is None:
        return _check(
            "uv",
            "Core",
            "uv",
            "error",
            "找不到 uv（安装依赖和运行 landed 都要用它）",
            install_command("uv", probes.platform_name),
            "用包管理器安装，装好后新开一个终端",
        )
    try:
        folder = "$HOME/" + found.parent.relative_to(Path.home()).as_posix()
    except ValueError:
        folder = found.parent.as_posix()
    shell = Path(probes.login_shell()).name
    if shell == "bash":
        rc = "~/.bash_profile" if probes.platform_name == "darwin" else "~/.bashrc"
    else:
        rc = "~/.zshrc"
    return _check(
        "uv",
        "Core",
        "uv",
        "error",
        f"uv 装在 {folder}，但当前终端的 PATH 里没有它",
        _PATH_COMMAND.format(folder=folder, rc=rc),
        "把这个目录加进 PATH，新开的终端也能找到 uv",
    )


def _core(probes: Probes, *, scheduled: bool = True) -> Iterable[Check]:
    major, minor, micro = probes.python_version
    if (major, minor) >= MIN_PYTHON:
        yield _check("python", "Core", "Python", "success", f"Python {major}.{minor}.{micro}")
    else:
        yield _check(
            "python",
            "Core",
            "Python",
            "error",
            f"Python {major}.{minor}.{micro}，需要 3.11 或更新版本",
            "uv python install 3.12 && uv sync --all-extras",
        )
    yield _program_check("uv", "Core", probes, missing=_missing_uv(probes), scheduled=scheduled)
    missing = [name for name in _REQUIRED_PACKAGES if not probes.has_module(name)]
    yield (
        _check(
            "packages",
            "Core",
            "依赖包",
            "success",
            f"landed {__version__} · {len(_REQUIRED_PACKAGES)} 个核心依赖齐全",
        )
        if not missing
        else _check(
            "packages",
            "Core",
            "依赖包",
            "error",
            "缺少核心依赖：" + ", ".join(missing),
            SYNC,
        )
    )
    absent = [
        f"{extra}（{unlocks}）"
        for extra, (modules, unlocks) in _OPTIONAL_EXTRAS.items()
        if not all(probes.has_module(module) for module in modules)
    ]
    yield (
        _check(
            "extras", "Core", "可选组件", "success", "scout / resume / intel / apply / gmail / llm"
        )
        if not absent
        else _check(
            "extras",
            "Core",
            "可选组件",
            "warning",
            "未安装：" + "、".join(absent),
            SYNC,
        )
    )


# ── Data ────────────────────────────────────────────────────────────────────────────────────


def _template_copy(path: Path, root: Path) -> Path | None:
    """The ``.example`` version of a profile file (in the vault, else in ``vault_template``)."""
    example_name = f"{path.stem}.example{path.suffix}"
    for candidate in (
        path.with_name(example_name),
        root / "vault_template" / path.parent.name / example_name,
    ):
        if candidate.is_file():
            return candidate
    return None


def _same_text(a: Path, b: Path) -> bool:
    try:
        return a.read_text(encoding="utf-8").strip() == b.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return False


def _powershell_path(path: Path, root: Path) -> str:
    """Use a literal PowerShell argument, even for apostrophes or variable-like file names."""
    resolved = _resolved(path)
    try:
        value = resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        value = str(resolved)
    return "'" + value.replace("'", "''") + "'"


def _powershell_copy(example: Path, path: Path, root: Path) -> str:
    target = _powershell_path(path, root)
    return (
        f"if (-not (Test-Path -LiteralPath {target})) {{ "
        f"Copy-Item -LiteralPath {_powershell_path(example, root)} -Destination {target} }}"
    )


def copy_example_command(
    path: Path, root: Path | None = None, *, windows: bool | None = None
) -> str | None:
    """Suggest copying a missing profile without overwriting an existing file."""
    root = root or project_root()
    example = _template_copy(Path(path), root)
    if example is None:
        return None
    if windows is None:
        windows = sys.platform == "win32"
    if windows:
        return _powershell_copy(example, path, root)
    return f"cp -n {shell_path(example, root)} {shell_path(path, root)}"


def _fictional_example(path: Path, root: Path) -> Path | None:
    """The ``.example`` that holds the fictional candidate: ``vault_template``'s copy, the vault's
    own copy only when the template is missing (the user may have edited the vault's copy and
    made it their file with :func:`copy_example_command`)."""
    example_name = f"{path.stem}.example{path.suffix}"
    for candidate in (
        root / "vault_template" / path.parent.name / example_name,
        path.with_name(example_name),
    ):
        if candidate.is_file():
            return candidate
    return None


def _example_searches(path: Path, root: Path) -> str | None:
    """``Job_Preferences.md`` is the example when it runs the fictional candidate's searches
    (:func:`same_searches`: keywords and locations), whatever else changed; None when either file
    does not parse (the profile check and ``scout run`` report the user's own mistakes)."""
    example = _fictional_example(path, root)
    if example is None:
        return None
    try:
        if same_searches(load_preferences(path), load_preferences(example)):
            return "仍用示例的关键词和城市（虚构候选人）"
    except LandedError:
        return None
    return None


def example_reason(path: Path, root: Path | None = None) -> str | None:
    """Why a profile file still holds example content, or None (also when it cannot be read).

    ``"仍是示例内容（虚构候选人）"`` when it equals its ``.example`` copy (next to it, else in
    ``vault_template``), ``"仍含示例邮箱 @example.com"`` when it still has the example address.
    ``Job_Preferences.md`` is compared by the searches it runs instead (keywords and locations,
    against ``vault_template``'s example, :func:`_example_searches`):
    ``"仍用示例的关键词和城市（虚构候选人）"``. ``landed doctor``, ``scout run`` and ``brief run``
    share this rule, and so do ``resume facts`` / ``resume build`` and the scoring of ``scout``
    for ``Master_Resume.md`` (:func:`example_resume_warning`).
    """
    root = root or project_root()
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    if Path(path).name == _PREFERENCES_FILE:
        return _example_searches(Path(path), root)
    example = _template_copy(Path(path), root)
    if example is not None and _same_text(Path(path), example):
        return "仍是示例内容（虚构候选人）"
    if _EXAMPLE_EMAIL in text:
        return "仍含示例邮箱 @example.com"
    return None


#: The fix of :func:`example_resume_warning` (the commands that read the Master Résumé).
EXAMPLE_RESUME_FIX = (
    "在 Obsidian 里打开 `01_Profile_Base/Master_Resume.md`，换成你自己的经历和事实"
    "（格式照示例，每条事实带 ID），再重新运行这条命令。"
)


def example_resume_warning(path: Path, root: Path | None = None) -> tuple[str, str] | None:
    """``(what, fix)`` while ``Master_Resume.md`` still holds the example (:func:`example_reason`,
    the rule ``landed doctor`` uses), else None (also when it is missing or unreadable).

    ``resume facts``, ``resume build`` and the scoring of ``scout run`` / ``scout score`` add it
    as a warning (never an error): their output is the fictional candidate's until the user
    replaces the file. ``--json`` lists it as one ``warnings`` entry, ``what。fix``.
    """
    why = example_reason(path, root)
    if why is None:
        return None
    what = f"{Path(path).name} {why}：简历和评分用的是示例里虚构候选人的经历，不是你的"
    return what, EXAMPLE_RESUME_FIX


def _edit_command(path: Path, settings: Settings, root: Path) -> tuple[str, str]:
    """``(fix, where)``: Markdown opens in Obsidian, anything else in TextEdit.

    Obsidian does not list ``.json`` files (``showUnsupportedFiles`` is off), so JSON is
    edited in a text editor.
    """
    if path.suffix == ".md" and _inside(path, settings.paths.root):
        url = notifier.obsidian_url(settings.paths, path)
        return open_url_command(url), "在 Obsidian 中"
    return edit_file_command(shell_path(path, root)), "在文本编辑器里"


def _vault_fix(
    settings: Settings, root: Path, missing: Sequence[Path] = (), *, windows: bool
) -> str:
    """``setup.sh`` for the repository vault (it never puts back a deleted example note). For a
    vault elsewhere: copy the template when the vault does not exist yet; when only some folders
    are missing, create just those, since a template copy would put back the example notes
    the user deleted."""
    vault = settings.paths.root
    if windows:
        if missing:
            targets = ", ".join(_powershell_path(path, root) for path in missing)
            return f"New-Item -ItemType Directory -Path {targets}"
        target = _powershell_path(vault, root)
        return (
            f"if (-not (Test-Path -LiteralPath {target})) {{ "
            f"robocopy vault_template {target} /E /XC /XN /XO }}"
        )
    if vault.expanduser().resolve() == (root / "vault").resolve():
        return SETUP
    if missing:
        return "mkdir -p " + " ".join(shell_path(path, root) for path in missing)
    target = shell_path(vault, root)
    return f"mkdir -p {target} && cp -Rn vault_template/. {target}/"


def _missing_profile(
    key: str, path: Path, settings: Settings, root: Path, *, windows: bool
) -> Check:
    """A profile file that does not exist: copy its example (``setup.sh`` for the repository
    vault, except ``Job_Preferences.md``, whose searches must be the user's own)."""
    name = _PROFILE_NAMES[key]
    in_repo_vault = settings.paths.root.resolve() == (root / "vault").resolve()
    copy = copy_example_command(path, root, windows=windows)
    fallback = "Get-ChildItem vault_template/01_Profile_Base" if windows else SETUP
    if key == "job_preferences":  # the level of the example: only /scout and the radar stop
        return _check(
            key,
            "Data",
            name,
            "warning",
            f"未找到 {path.name}：{_NO_RADAR}",
            copy or fallback,
            "复制示例（不覆盖已有文件），再改成你的关键词和城市",
        )
    return _check(
        key,
        "Data",
        name,
        "error",
        f"未找到 {path.name}",
        (copy if windows or not in_repo_vault else None) or fallback,
        "从示例复制（不覆盖已有文件），再填入你的真实信息",
    )


def _parse_problem(key: str, path: Path, text: str) -> tuple[str, str] | None:
    """``(detail, hint)`` when a profile file does not parse: the JSON of the applicant profile,
    the YAML and fields of ``Job_Preferences.md`` (``scout run`` stops on them with exit 4)."""
    if key == "applicant_profile":
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            return (
                f"{path.name} 的 JSON 格式错误（第 {exc.lineno} 行）",
                f"对照示例文件修正第 {exc.lineno} 行附近的格式",
            )
    if key == "job_preferences":
        try:
            load_preferences(path)
        except LandedError as err:
            what = err.what.replace("`", "").removesuffix("。").removesuffix("，/scout 没有开始")
            return f"{what}：{_NO_RADAR}", "运行 landed scout run --dry-run 查看要改的地方"
    return None


def _profile_check(key: str, path: Path, settings: Settings, root: Path, *, windows: bool) -> Check:
    name = _PROFILE_NAMES[key]
    edit, where = _edit_command(path, settings, root)
    if not path.is_file():
        return _missing_profile(key, path, settings, root, windows=windows)
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return _check(
            key,
            "Data",
            name,
            "error",
            f"{path.name} 不是 UTF-8 文本",
            edit_file_command(shell_path(path, root)),
            "另存为 UTF-8 编码的纯文本",
        )
    except OSError as exc:
        return _check(
            key,
            "Data",
            name,
            "error",
            f"读不了 {path.name}（{type(exc).__name__}）",
            f"Get-Item -LiteralPath {_powershell_path(path, root)}"
            if windows
            else f"ls -l {shell_path(path, root)}",
            "确认文件属于你、并且你有读取权限",
        )
    if broken := _parse_problem(key, path, text):
        return _check(key, "Data", name, "error", broken[0], edit, broken[1])
    why = example_reason(path, root)
    if why is not None:
        preferences = key == "job_preferences"  # the level of a missing one, see _missing_profile
        return _check(
            key,
            "Data",
            name,
            "warning",
            f"{path.name} {why}" + (f"：{_NO_RADAR}" if preferences else ""),
            edit,
            f"{where}换成你自己的关键词和城市"
            if preferences
            else f"{where}把示例内容换成你的真实信息",
        )
    return _check(key, "Data", name, "success", f"{path.name} 已填写")


def _data(settings: Settings, root: Path, *, windows: bool) -> Iterable[Check]:
    paths = settings.paths
    if not paths.root.is_dir():  # vault_io's wording for what is wrong; the hint, what fix does
        fix = _vault_fix(settings, root, windows=windows)
        yield _check(
            "vault",
            "Data",
            "vault",
            "error",
            vault_missing_what(_display_path(paths.root, root)),
            fix,
            "按模板建好 vault，不覆盖已有内容"
            if fix == SETUP
            else "按模板在 LANDED_VAULT_PATH 建好 vault，不覆盖已有内容",
        )
        return
    directories = [
        p
        for name, p in paths.directories().items()
        if name not in {"root", "state_dir", "cache_dir"}
    ]
    missing_dirs = [p for p in directories if not p.is_dir()]
    missing = [p.name for p in missing_dirs]
    fix = _vault_fix(settings, root, missing_dirs, windows=windows)
    yield (
        _check(
            "vault",
            "Data",
            "vault",
            "success",
            f"{_display_path(paths.root, root)}（{len(directories)} 个目录齐全）",
        )
        if not missing
        else _check(
            "vault",
            "Data",
            "vault",
            "warning",
            "缺少目录：" + ", ".join(missing),
            fix,
            "只补缺少的目录和文件，不覆盖已有内容，不补回示例"
            if fix == SETUP
            else "只建缺少的目录，不复制示例笔记",
        )
    )
    for key in _PROFILE_FILES:
        if key == "applicant_profile" and not settings.landed_enable_v1x:
            continue  # only /apply (v1.x) reads the applicant profile
        yield _profile_check(key, getattr(paths, key), settings, root, windows=windows)


# ── Credentials ─────────────────────────────────────────────────────────────────────────────


def _is_set(value: Any) -> bool:
    if value is None:
        return False
    raw = value.get_secret_value() if hasattr(value, "get_secret_value") else str(value)
    return bool(raw.strip())


def _gmail(settings: Settings) -> Check:
    """Gmail is optional: never set up (no ``credentials.json``, no ``token.json``) is i, so a
    fresh install passes. Set up but unusable (a bad, expired or too-wide token, a broken
    ``credentials.json``, or not authorised yet) is ✗, like ``landed gmail status``."""
    from landed_agent.gmail_client import SETUP_COMMAND, credential_status  # noqa: PLC0415

    status = credential_status(settings)
    name = "Gmail"
    setup = f"uv run {SETUP_COMMAND}"
    guide = edit_file_command("docs/DEPLOY_GUIDE.md")  # 附录 B 配置凭证
    if status.authorized:
        if status.expired and not status.has_refresh_token:
            return _check(
                "gmail",
                "Credentials",
                name,
                "error",
                "授权已过期，无法自动续期",
                f"{setup} --force",
                "重新授权（只读）",
            )
        return _check("gmail", "Credentials", name, "success", "已授权（只读 gmail.readonly）")
    if status.token_exists:
        return _check(
            "gmail",
            "Credentials",
            name,
            "error",
            status.token_problem or "token.json 无效",
            f"{setup} --force",
            "重新授权（只读）",
        )
    if status.credentials_exists and not status.credentials_ok:
        return _check(
            "gmail",
            "Credentials",
            name,
            "error",
            status.credentials_problem or "credentials.json 无效",
            guide,
            "按「附录 B 配置凭证」重新下载 credentials.json",
        )
    if status.credentials_exists:
        return _check(
            "gmail",
            "Credentials",
            name,
            "error",
            "尚未授权，暂时不能同步 Gmail",
            setup,
            "在浏览器里授权只读访问",
        )
    return _check(
        "gmail",
        "Credentials",
        name,
        "info",
        "未设置（可选）：还没有 credentials.json 和授权",
        setup,
        "需要同步 Gmail 时再设置（只读授权）",
    )


def _notify(settings: Settings, probes: Probes, edit_env: str) -> Iterable[Check]:
    channels = list(dict.fromkeys(settings.notify_channels))
    if not channels:
        yield _check(
            "notify",
            "Credentials",
            "通知",
            "info",
            "通知已关闭（NOTIFY_CHANNELS 为空），晨报不推送",
            edit_env,
            "需要时写 NOTIFY_CHANNELS=slack（多项用逗号分隔）"
            if probes.platform_name == "win32"
            else "需要时写 NOTIFY_CHANNELS=macos,slack（逗号分隔）",
        )
        return
    for channel in channels:
        key = f"notify.{channel}"
        label = notifier.CHANNEL_LABELS.get(channel, channel[:20])
        name = f"通知 {label}"
        if channel == "macos":
            yield (
                _check(key, "Credentials", name, "success", "系统通知（不需要密钥）")
                if probes.platform_name == "darwin"
                else _check(
                    key,
                    "Credentials",
                    name,
                    "error",
                    "只有 macOS 支持系统通知",
                    edit_env,
                    "从 NOTIFY_CHANNELS 去掉 macos，改用 slack 等",
                )
            )
            continue
        problem = notifier.configuration_problem(settings, channel)
        if problem is None:
            yield _check(
                key, "Credentials", name, "success", "已设置（运行 notify test 才会真正发送）"
            )
        elif problem.status == "not_configured":
            yield _check(
                key,
                "Credentials",
                name,
                "error",
                f"NOTIFY_CHANNELS 包含 {channel}，但{problem.detail}",
                edit_env,
                _WHERE_TO_GET[channel],
            )
        elif channel in notifier.CHANNELS:
            yield _check(
                key,
                "Credentials",
                name,
                "error",
                problem.detail,
                edit_env,
                "换成平台给出的完整 https:// 地址",
            )
        else:
            yield _check(
                key,
                "Credentials",
                f"通知「{label}」",
                "error",
                "不认识这个渠道",
                edit_env,
                "只能写 " + ",".join(notifier.CHANNELS) + " 或 none",
            )


def spent_today(db_path: Path, day: date) -> float:
    """USD recorded in ``llm_usage`` for ``day``, read without changing the database.

    No migration and no write: a database with no ``llm_usage`` table (or a 0-byte file) is
    $0. The file is opened with :func:`landed_agent.db.open_readonly` (``immutable`` when no
    ``-wal`` file exists, ``mode=ro`` otherwise; nothing is created).

    Raises:
        sqlite3.Error: the file is not a readable SQLite database.
        OSError: the file is missing or not a regular file.
    """
    with contextlib.closing(db.open_readonly(db_path)) as conn:
        try:
            row = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage WHERE day = ?",
                (day.isoformat(),),
            ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return 0.0
            raise
    return round(float(row[0] or 0), 8)


def _budget(settings: Settings, today: date, root: Path) -> Check:
    name = "LLM 预算"
    db_path = settings.db_path
    spent = 0.0
    broken = (
        "检查数据库是否损坏；修复前先备份这个文件",
        f"sqlite3 {shell_path(db_path, root)} 'PRAGMA integrity_check'",
    )
    if db_path.exists() and not db_path.is_file():
        return _check(
            "budget",
            "Credentials",
            name,
            "error",
            f"用量数据库 {db_path.name} 不是普通文件，预算无法检查",
            f"ls -ld {shell_path(db_path, root)}",
            "移走它，下次运行 landed 时会重新建库",
        )
    if db_path.is_file():  # never create, migrate or write the database just to look at it
        try:
            spent = spent_today(db_path, today)
        except (sqlite3.Error, OSError, ValueError) as exc:
            return _check(
                "budget",
                "Credentials",
                name,
                "error",
                f"读不了用量数据库（{type(exc).__name__}），预算无法检查",
                broken[1],
                broken[0],
            )
    budget = settings.llm_daily_budget_usd
    detail = f"今天 ${spent:,.2f} / 上限 ${budget:,.2f}"
    hint = "00:00 自动恢复；确需时调高 LLM_DAILY_BUDGET_USD"
    fix = edit_file_command(shell_path(env_file_path(), root))
    if budget <= 0 or spent >= budget:
        return _check("budget", "Credentials", name, "warning", detail + "，已用完", fix, hint)
    if spent >= budget * BUDGET_WARN_RATIO:
        return _check("budget", "Credentials", name, "warning", detail + "，即将用完", fix, hint)
    return _check("budget", "Credentials", name, "success", detail)


def _credentials(settings: Settings, today: date, root: Path, probes: Probes) -> Iterable[Check]:
    env_file = env_file_path()
    edit_env = edit_file_command(shell_path(env_file, root))
    example = shell_path(root / ".env.example", root)
    target = shell_path(env_file, root)
    yield (
        _check(
            "env",
            "Credentials",
            ".env",
            "success",
            f"{_display_path(env_file, root)} 已找到（只检查是否设置，不读取值）",
        )
        if env_file.is_file()
        else _check(
            "env",
            "Credentials",
            ".env",
            "warning",
            f"未找到 {_display_path(env_file, root)}，正在使用默认值",
            _powershell_copy(root / ".env.example", env_file, root)
            if probes.platform_name == "win32"
            else f"cp -n {example} {target} && chmod 600 {target}",
            "然后填写需要的密钥（每一项都是可选的）",
        )
    )
    yield (
        _check("openai", "Credentials", "OpenAI", "success", "已设置（评分与邮件分类用 OpenAI）")
        if _is_set(settings.openai_api_key)
        else _check(
            "openai",
            "Credentials",
            "OpenAI",
            "info",
            "未设置：评分与邮件分类改用 Claude，不花 OpenAI 额度",
            edit_env,
            "需要时填 OPENAI_API_KEY（platform.openai.com/api-keys）",
        )
    )
    yield _budget(settings, today, root)
    search = [
        label
        for label, value in (
            ("TAVILY_API_KEY", settings.tavily_api_key),
            ("EXA_API_KEY", settings.exa_api_key),
        )
        if _is_set(value)
    ]
    yield (
        _check("search", "Credentials", "面经搜索", "success", " / ".join(search) + " 已设置")
        if search
        else _check(
            "search",
            "Credentials",
            "面经搜索",
            "warning",
            "未设置搜索密钥：/prep 不会搜索网上的面经",
            edit_env,
            "填 TAVILY_API_KEY 或 EXA_API_KEY（tavily.com / exa.ai）",
        )
    )
    yield _gmail(settings)
    yield from _notify(settings, probes, edit_env)


# ── Browser ─────────────────────────────────────────────────────────────────────────────────


def _pango_fix(platform_name: str) -> tuple[str, str | None]:
    """How to get WeasyPrint's pango: Homebrew on macOS; Windows simply uses Chromium."""
    if platform_name == "darwin":
        return "brew install pango", None
    if platform_name == "win32":
        return CHROMIUM_INSTALL, "Windows 上不必装 pango：简历 PDF 用 Chromium 渲染"
    return CHROMIUM_INSTALL, "或者用系统的包管理器安装 pango（例如 libpango-1.0-0）"


def _browser(settings: Settings, probes: Probes) -> Iterable[Check]:
    renderers = probes.renderers()
    needs = "简历 PDF 备用渲染器"
    if settings.landed_enable_v1x:
        needs += "、/apply 需要"
    yield (
        _check("chromium", "Browser", "Chromium", "success", "Playwright Chromium 已安装")
        if "chromium" in renderers
        else _check(
            "chromium",
            "Browser",
            "Chromium",
            "warning",
            f"Playwright Chromium 未安装（{needs}）",
            CHROMIUM_INSTALL,
        )
    )
    pango_fix, pango_hint = _pango_fix(probes.platform_name)
    yield (
        _check("weasyprint", "Browser", "WeasyPrint", "success", "可用（pango 已安装）")
        if "weasyprint" in renderers
        else _check(
            "weasyprint",
            "Browser",
            "WeasyPrint",
            "warning" if "chromium" not in renderers else "info",
            "未找到 pango"
            + (
                "，简历 PDF 改用 Chromium 渲染"
                if "chromium" in renderers
                else "，简历 PDF 无法生成"
            ),
            pango_fix,
            pango_hint,
        )
    )
    if not settings.landed_enable_v1x:
        return  # /apply is a v1.x feature: no Chrome debugging-port check in v1.0
    port = settings.chrome_cdp_port
    yield (
        _check("chrome_cdp", "Browser", "求职 Chrome", "success", f"已打开（端口 {port}）")
        if probes.cdp_listening(port)
        else _check(
            "chrome_cdp",
            "Browser",
            "求职 Chrome",
            "info",
            "求职 Chrome 没有打开（只有 /apply 需要）",
            "uv run landed chrome launch",
        )
    )


# ── Automation ──────────────────────────────────────────────────────────────────────────────


def _literal(value: object) -> bool:
    """A non-empty string that is not a ``${VAR}`` reference."""
    return isinstance(value, str) and bool(value.strip()) and "${" not in value


def _secret_in_args(args: object) -> bool:
    """``--api-key=abc``, ``--token abc`` or ``API_KEY=abc`` among ``args`` (``${…}`` is fine)."""
    if not isinstance(args, list):
        return False
    items = [str(item) for item in args]
    for number, item in enumerate(items):
        if "://" in item and _secret_in_url(item):  # e.g. mcp-remote https://…?exaApiKey=…
            return True
        name, sep, value = item.partition("=")
        if sep and _SECRET_NAME.search(name) and _literal(value):
            return True
        if not sep and item.startswith("-") and _SECRET_NAME.search(item):
            following = items[number + 1] if number + 1 < len(items) else ""
            if _literal(following) and not following.startswith("-"):
                return True
    return False


def _secret_in_url(url: object) -> bool:
    """A password in the URL or a secret-named query parameter (``?exaApiKey=…``)."""
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        parts = urlsplit(url)
        password = parts.password
    except ValueError:
        return False
    if _literal(password):
        return True
    return any(
        _SECRET_NAME.search(name) and _literal(value)
        for name, value in parse_qsl(parts.query, keep_blank_values=True)
    )


def _literal_secrets(server: Any) -> bool:
    """True when a server holds a secret-looking value literally instead of ``${VAR}``.

    Claude Code expands ``${VAR}`` / ``${VAR:-default}`` in ``command``, ``args``, ``env``,
    ``url`` and ``headers`` (LIBRARY_APIS §17), so a key never has to be written into the file.
    Only server names are ever reported, never the values.
    """
    if not isinstance(server, dict):
        return False
    for section in ("env", "headers"):
        values = server.get(section)
        if isinstance(values, dict) and any(
            _SECRET_NAME.search(str(name)) and _literal(value) for name, value in values.items()
        ):
            return True
    return _secret_in_args(server.get("args")) or _secret_in_url(server.get("url"))


def _mcp(root: Path, platform_name: str) -> Check:
    path = root / ".mcp.json"
    name = "MCP 配置"
    windows = platform_name == "win32"
    reference_hint = (
        "别写密钥：用 ${TAVILY_API_KEY} 引用环境变量"
        if windows
        else "别写密钥：值写成 ${TAVILY_API_KEY}，在终端里 export"
    )
    if not path.is_file():
        return _check(
            "mcp",
            "Automation",
            name,
            "info",
            "未配置 .mcp.json（可选；landed CLI 不需要 MCP）",
            "if (-not (Test-Path .mcp.json)) { Copy-Item .mcp.json.example .mcp.json }"
            if windows
            else "cp -n .mcp.json.example .mcp.json",
            reference_hint,
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        servers = data.get("mcpServers", {}) if isinstance(data, dict) else {}
        if not isinstance(servers, dict):
            raise TypeError("mcpServers")
    except (OSError, UnicodeDecodeError, ValueError, TypeError):
        return _check(
            "mcp",
            "Automation",
            name,
            "warning",
            ".mcp.json 不是有效的 JSON",
            edit_file_command(".mcp.json"),
            "对照 .mcp.json.example 修正格式",
        )
    names = sorted(str(server) for server in servers)
    placeholders = sorted(
        str(server)
        for server, config in servers.items()
        if _MCP_PLACEHOLDER in json.dumps(config, ensure_ascii=False)
    )
    if placeholders:
        return _check(
            "mcp",
            "Automation",
            name,
            "warning",
            "这些服务器还是示例占位符：" + ", ".join(placeholders),
            edit_file_command(".mcp.json"),
            "把 <your-…> 换成 ${…} 引用，或删掉不用的服务器",
        )
    literal = sorted(str(server) for server, config in servers.items() if _literal_secrets(config))
    if literal:
        return _check(
            "mcp",
            "Automation",
            name,
            "warning",
            "密钥直接写在了 .mcp.json 里：" + ", ".join(literal),
            edit_file_command(".mcp.json"),
            reference_hint,
        )
    shown = ", ".join(names) if names else "没有服务器"
    return _check("mcp", "Automation", name, "success", f".mcp.json：{shown}")


_EXIT_MEANING = {124: "超时", 127: "找不到 claude"}


def run_outcome(exit_code: int) -> str:
    """``成功`` / ``失败（超时）``… for a ``run_daily.sh`` exit code, in words."""
    return "成功" if exit_code == 0 else f"失败（{_EXIT_MEANING.get(exit_code, '出错')}）"


def schedule_check(state: ScheduleStatus, *, root: Path | None = None) -> Check:  # noqa: PLR0911
    """The level, sentence and fix for a daily-brief schedule (doctor and ``schedule status``)."""
    root = root or project_root()
    name = "定时晨报"
    at = state.time or "08:00"
    reinstall = INSTALL_SCHEDULE.format(at=at)
    if not state.supported:
        return _check(
            "schedule",
            "Automation",
            name,
            "info",
            "这台电脑没有 launchd（不是 macOS）",
            "crontab -e",
            "粘贴 scripts/launchd/crontab.example 那行，改好 __REPO__",
        )
    if not state.installed:
        return _check(
            "schedule",
            "Automation",
            name,
            "info",
            "未安装：不会每天自动生成晨报（可选，只读，不会投递）",
            INSTALL_SCHEDULE.format(at="08:00"),
        )
    if state.problem:
        return _check(
            "schedule", "Automation", name, "warning", state.problem, reinstall, "重新安装会覆盖它"
        )
    if not state.repo_matches:
        where = _display_path(state.repo or "?", root)
        return _check(
            "schedule",
            "Automation",
            name,
            "warning",
            f"定时任务属于另一个目录：{where}",
            reinstall,
            "在这个仓库里重新安装",
        )
    if not state.loaded:
        return _check(
            "schedule",
            "Automation",
            name,
            "warning",
            "已安装，但到点不会运行（系统没有加载它）",
            reinstall,
        )
    if state.last_skipped:
        when = f"{state.last_run_at:%Y-%m-%d %H:%M}" if state.last_run_at else "上次"
        stuck = "held the lock" in state.last_skipped
        log = state.last_log or str(Path(state.log_dir))
        return _check(
            "schedule",
            "Automation",
            name,
            "warning",
            f"每天 {at} · {when} 的运行被跳过："
            + ("上一次运行卡住了，一直没有结束" if stuck else "另一次运行还没结束"),
            f"tail -n 40 {shell_path(log, root)}",
            "结束日志里写的 run_daily.sh 进程（常因运行中 Mac 睡眠）"
            if stuck
            else "通常下次会照常运行；连续被跳过就看看日志",
        )
    if state.last_exit_code not in (None, 0):
        when = f"{state.last_run_at:%Y-%m-%d %H:%M}" if state.last_run_at else "上次"
        log = state.last_log or str(Path(state.log_dir))
        return _check(
            "schedule",
            "Automation",
            name,
            "warning",
            f"每天 {at} · {when} 的运行{run_outcome(state.last_exit_code or 1)}",
            f"tail -n 40 {shell_path(log, root)}",
            "看日志最后几行找原因",
        )
    last = f" · 上次 {state.last_run_at:%Y-%m-%d %H:%M} 成功" if state.last_run_at else ""
    return _check("schedule", "Automation", name, "success", f"每天 {at}（只读，不会投递）{last}")


def _automation(settings: Settings, root: Path, probes: Probes) -> Iterable[Check]:
    scheduled = settings.landed_enable_v1x
    if not scheduled:  # the daily schedule is a v1.x feature: nothing is probed in v1.0
        yield _check(
            "schedule",
            "Automation",
            "定时晨报",
            "info",
            "v1.x 功能，v1.0 默认关闭",
            "uv run landed brief run",
            "v1.0 里每天手动运行这条命令生成晨报",
        )
    elif probes.platform_name != "darwin":
        yield schedule_check(
            ScheduleStatus(
                plist_path="",
                supported=False,
                installed=False,
                loaded=False,
                expected_repo=str(root),
                log_dir=str(root / "logs/daily"),
            ),
            root=root,
        )
    else:
        yield schedule_check(probes.schedule(), root=root)
    yield _program_check(
        "claude",
        "Automation",
        probes,
        missing=_check(
            "claude",
            "Automation",
            "Claude Code",
            "warning",
            "找不到 claude：斜杠命令和定时晨报都用不了"
            if scheduled
            else "找不到 claude：斜杠命令（/scout、/tailor 等）用不了，landed 命令照常可用",
            install_command("claude", probes.platform_name),
        ),
        scheduled=scheduled,
    )
    yield _python_check(probes, scheduled=scheduled)
    yield _mcp(root, probes.platform_name)
    yield from _timezone(settings, probes, root)


def _same_zone(a: str, b: str) -> bool:
    """Same key, or the same UTC offsets now, in January and in July (``US/Eastern`` and
    ``America/New_York``)."""
    if a == b:
        return True
    try:
        first, second = ZoneInfo(a), ZoneInfo(b)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    now = datetime.now(UTC)
    moments = [now, now.replace(month=1, day=15), now.replace(month=7, day=15)]
    return all(m.astimezone(first).utcoffset() == m.astimezone(second).utcoffset() for m in moments)


def _tz_hint(note: str | None) -> str:
    """「加一行 LANDED_TIMEZONE=Asia/Kolkata，换成你的时区」: the example zone of the zone's note
    (a half-hour one for a half-hour offset), so the row and the note never disagree."""
    found = _NOTE_EXAMPLE.search(note or "")
    return _TZ_HINT.format(found[1] if found else _TZ_EXAMPLE)


def _timezone(settings: Settings, probes: Probes, root: Path) -> Iterable[Check]:
    """The zone the brief's dates and 「今天」 follow.

    ``LANDED_TIMEZONE`` unset while the system zone is not exact (a half-hour offset, a POSIX
    ``TZ`` rule with daylight saving, no zone name: only a whole-hour stand-in is known): ! with
    the zone's note and the line to add. Set explicitly (shell or ``.env``) to another zone than
    the system's: ! with the exact line to change, since the clock shows the system's. Set while
    the system zone is not exact: Windows confirms the configured zone without comparing it
    to the offset estimate. Other platforms omit the row.
    """
    zone = probes.system_zone()
    configured = settings.landed_timezone
    if "landed_timezone" not in settings.model_fields_set:
        if not zone.exact:
            yield _check(
                "timezone",
                "Automation",
                "时区",
                "warning",
                # the note's cause only: its 「在 .env 里设置…」 half is this row's fix and hint
                (zone.note or "没有找到本机时区的名字").split("；", 1)[0],
                edit_file_command(shell_path(env_file_path(), root)),
                _tz_hint(zone.note),
            )
        return
    if not zone.exact:
        if probes.platform_name == "win32":
            yield _check("timezone", "Automation", "时区", "success", f"{configured}（已设置）")
        return
    system = zone.name
    if _same_zone(configured, system):
        yield _check("timezone", "Automation", "时区", "success", f"{configured}（与系统一致）")
        return
    # The exact line, set to the system zone (removing it would only fall back to a default).
    if os.environ.get("LANDED_TIMEZONE", "").strip():  # the shell's export wins over .env
        fix = f"export LANDED_TIMEZONE={shlex.quote(system)}"
        hint = "再把 shell 配置里那一行改成同一个时区"
    else:
        fix = edit_file_command(shell_path(env_file_path(), root))
        hint = f"改成 LANDED_TIMEZONE={system}"
    yield _check(
        "timezone",
        "Automation",
        "时区",
        "warning",
        f"晨报日期按 LANDED_TIMEZONE（{configured}），系统时区是 {system}",
        fix,
        hint,
    )


def _python_check(probes: Probes, *, scheduled: bool = True) -> Check:
    """The guard hooks (``.claude/hooks/guard.py``, ``scripts/hooks/soc_guard.py``) run as
    ``python3`` in every Claude Code session."""
    name = "python3"
    install = {
        "darwin": "xcode-select --install",
        "win32": "winget install --id Python.Python.3.12 -e",
    }.get(probes.platform_name, "sudo apt install python3")
    check = _program_check(
        "python3",
        "Automation",
        probes,
        missing=_check(
            "python3",
            "Automation",
            name,
            "error",
            "找不到 python3：安全检查（guard hook）无法运行",
            install,
            "装好后再自检；没有它，Claude Code 的每一步都会被拦下"
            if probes.platform_name != "win32"
            else "装好后在 Git Bash 里确认 python3 --version 能运行（docs/DEPLOY_GUIDE.md）",
        ),
        scheduled=scheduled,
    )
    stub = probes.daily_which("python3") == _MACOS_PYTHON_STUB
    if check.level == "success" and stub and not probes.developer_tools():
        return _check(
            "python3",
            "Automation",
            name,
            "error",
            "/usr/bin/python3 只是占位程序：还没装 Xcode 命令行工具",
            "xcode-select --install",
            "装好后安全检查（guard hook）才能运行",
        )
    if check.level == "success":
        found_by = "安全检查和定时晨报都能找到" if scheduled else "安全检查能找到"
        return _check("python3", "Automation", name, "success", f"已安装（{found_by}）")
    return check


# ── entry points ────────────────────────────────────────────────────────────────────────────


def run_checks(
    settings: Settings,
    *,
    probes: Probes | None = None,
    today: date | None = None,
    root: Path | None = None,
) -> list[Check]:
    """Run every check (no network, no writes except fixing an unsafe ``token.json`` mode).

    Args:
        settings: The settings to diagnose.
        probes: System probes (tests inject fakes).
        today: Day for the LLM budget (default: today in ``LANDED_TIMEZONE``).
        root: Project root (default :func:`landed_agent.config.project_root`); fix commands are
            written to run from here.

    Returns:
        Checks in group order Core → Data → Credentials → Browser → Automation.
    """
    probes = probes or Probes()
    root = root or project_root()
    day = today or config_today(settings)
    checks = [
        *_core(probes, scheduled=settings.landed_enable_v1x),
        *_data(settings, root, windows=probes.platform_name == "win32"),
        *_credentials(settings, day, root, probes),
        *_browser(settings, probes),
        *_automation(settings, root, probes),
    ]
    order = list(GROUPS)
    return sorted(checks, key=lambda check: order.index(check.group))


def summarize(checks: Iterable[Check]) -> dict[str, Any]:
    """Counts per level and the first thing to fix.

    ``{"passed", "optional", "warnings", "errors", "healthy", "next_fix", "next_hint",
    "next_check"}``: ``passed`` counts ✓ only, ``optional`` the i items (not set up, nothing
    broken); ``healthy`` is False when anything is ✗.
    """
    items = list(checks)
    errors = [c for c in items if c.level == "error"]
    warnings = [c for c in items if c.level == "warning"]
    first = errors[0] if errors else (warnings[0] if warnings else None)
    return {
        "passed": sum(1 for c in items if c.level == "success"),
        "optional": sum(1 for c in items if c.level == "info"),
        "warnings": len(warnings),
        "errors": len(errors),
        "healthy": not errors,
        "next_fix": first.fix if first else None,
        "next_hint": first.hint if first else None,
        "next_check": first.key if first else None,
    }
