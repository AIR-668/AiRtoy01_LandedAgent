"""Settings, vault paths and "today" for Landed Agent.

Settings come from (highest priority first): keyword overrides → environment variables →
``<project root>/.env`` → defaults. Env names are the upper-case field names (see
``.env.example``); relative paths resolve against :func:`project_root`.

CLI: ``landed config show`` and ``landed config paths``.
"""

from __future__ import annotations

import contextlib
import math
import os
import re
import sys
import tomllib
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import typer
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    NoDecode,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)
from rich.text import Text

from landed_agent import ui
from landed_agent.errors import ConfigError

__all__ = [
    "Settings",
    "SystemZone",
    "VaultPaths",
    "config_app",
    "default_notify_channels",
    "detect_system_timezone",
    "get_settings",
    "masked_settings",
    "package_root",
    "parts_within",
    "platform_notify_channels",
    "project_root",
    "reset_settings_cache",
    "system_timezone",
    "today",
]

PROJECT_NAME = "landed-agent"
NOT_SET = "(not set)"


# ── project root ────────────────────────────────────────────────────────────────────────────


def _is_project_dir(directory: Path) -> bool:
    pyproject = directory / "pyproject.toml"
    if not pyproject.is_file():
        return False
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return False
    project = data.get("project")
    return isinstance(project, dict) and project.get("name") == PROJECT_NAME


def package_root() -> Path | None:
    """The checkout this ``landed_agent`` package is loaded from (absolute), else ``None``.

    The nearest parent of the package's own (resolved) location whose ``pyproject.toml``
    declares ``[project].name == "landed-agent"``. Unlike :func:`project_root` it ignores
    ``$LANDED_HOME`` and the current directory, so nothing outside the checkout can move it;
    ``None`` for a wheel install (no ``pyproject.toml`` above the package).
    """
    here = Path(__file__).resolve().parent
    return next(
        (candidate for candidate in (here, *here.parents) if _is_project_dir(candidate)), None
    )


def project_root() -> Path:
    """Return the Landed Agent project root (absolute).

    Resolution order: ``$LANDED_HOME``; the nearest parent of the current directory whose
    ``pyproject.toml`` declares ``[project].name == "landed-agent"``; the same search starting
    from this package's location (editable installs); finally the current directory.
    """
    env_home = os.environ.get("LANDED_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().absolute()
    cwd = Path.cwd()
    for start in (cwd, Path(__file__).resolve().parent):
        for candidate in (start, *start.parents):
            if _is_project_dir(candidate):
                return candidate
    return cwd


def parts_within(path: Path, folder: Path) -> tuple[str, ...] | None:
    """The parts of ``path`` (resolved) below ``folder``; ``()`` for ``folder`` itself.

    ``None`` when ``path`` is not inside ``folder`` (or ``folder`` does not exist). Each parent
    of the resolved path is compared with ``folder`` by device and inode
    (``os.path.samestat``), so another spelling of the same folder still counts as inside: a
    different case on a case-insensitive disk (``VAULT`` for ``vault``), or a link to it.

    Raises:
        OSError: ``folder`` cannot be examined (other than not existing).
        RuntimeError: ``path`` is a symlink loop (Python 3.11 / 3.12).
    """
    target = path.resolve()
    try:
        anchor = folder.stat()
    except FileNotFoundError:
        return None
    for candidate in (target, *target.parents):
        try:
            if os.path.samestat(candidate.stat(), anchor):
                return target.relative_to(candidate).parts
        except OSError:
            continue
    return None


def _resolve(path: Path) -> Path:
    path = path.expanduser()
    return path if path.is_absolute() else project_root() / path


# ── vault paths ─────────────────────────────────────────────────────────────────────────────


class VaultPaths(BaseModel):
    """Absolute paths of every vault directory and well-known file."""

    model_config = ConfigDict(frozen=True)

    root: Path
    dashboard: Path
    profile: Path
    star_stories: Path
    jobs: Path
    companies: Path
    interviews: Path
    briefings: Path
    attachments: Path
    resumes: Path
    exports: Path
    receipts: Path
    state_dir: Path
    cache_dir: Path
    master_resume: Path
    applicant_profile: Path
    job_preferences: Path
    tracker_xlsx: Path

    @classmethod
    def from_root(cls, root: Path) -> VaultPaths:
        """Build every vault path from the (absolute) vault ``root``."""
        profile = root / "01_Profile_Base"
        attachments = root / "99_Attachments"
        exports = attachments / "Exports"
        state_dir = root / ".landed"
        return cls(
            root=root,
            dashboard=root / "00_Dashboard",
            profile=profile,
            star_stories=profile / "STAR_Stories",
            jobs=root / "02_Jobs",
            companies=root / "03_Companies",
            interviews=root / "04_Interviews",
            briefings=root / "05_Daily_Briefings",
            attachments=attachments,
            resumes=attachments / "Resumes",
            exports=exports,
            receipts=attachments / "Receipts",
            state_dir=state_dir,
            cache_dir=state_dir / "cache",
            master_resume=profile / "Master_Resume.md",
            applicant_profile=profile / "Applicant_Profile.json",
            job_preferences=profile / "Job_Preferences.md",
            tracker_xlsx=exports / "tracker.xlsx",
        )

    def directories(self) -> dict[str, Path]:
        """Return the directory entries (name → path), excluding file paths."""
        return {name: path for name, path in self if name not in _VAULT_FILE_FIELDS}

    def ensure(self) -> None:
        """Create every vault directory (``mkdir -p``); files are never created."""
        for path in self.directories().values():
            path.mkdir(parents=True, exist_ok=True)


_VAULT_FILE_FIELDS = frozenset(
    {"master_resume", "applicant_profile", "job_preferences", "tracker_xlsx"}
)


# ── settings ────────────────────────────────────────────────────────────────────────────────

_SECRET_FIELDS = (
    "openai_api_key",
    "tavily_api_key",
    "exa_api_key",
    "slack_webhook_url",
    "feishu_webhook_url",
    "discord_webhook_url",
    "telegram_bot_token",
)


def platform_notify_channels(platform_name: str) -> list[str]:
    """Default channels on ``platform_name``: macOS notifications on a Mac, none elsewhere
    (Windows and Linux have no macOS notification centre)."""
    return ["macos"] if platform_name == "darwin" else []


def default_notify_channels() -> list[str]:
    """The channels used when ``NOTIFY_CHANNELS`` is not set at all, on this computer."""
    return platform_notify_channels(sys.platform)


_CHANNELS_ENV = "NOTIFY_CHANNELS"
#: ``NOTIFY_CHANNELS=none`` (or ``off``) turns notifications off.
NO_CHANNELS = frozenset({"none", "off"})


def _lookup(values: Mapping[str, str | None], name: str) -> str | None:
    """``values[name]`` case-insensitively (``None`` stays ``""``); ``None`` when absent."""
    for key, value in values.items():
        if key.upper() == name:
            return value or ""
    return None


class _BlankChannelsSource(PydanticBaseSettingsSource):
    """``NOTIFY_CHANNELS=`` (present but empty) means *no channels*, not the default.

    ``env_ignore_empty`` drops empty values before validation, so this source looks for an
    explicitly empty ``NOTIFY_CHANNELS`` in the environment first, then in the dotenv files.
    """

    def __init__(self, settings_cls: type[BaseSettings], env_files: Sequence[Path]) -> None:
        super().__init__(settings_cls)
        self._env_files = env_files

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        """Unused: :meth:`__call__` builds the whole (tiny) result."""
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        raw = _lookup(os.environ, _CHANNELS_ENV)
        if raw is None:
            for env_file in self._env_files:
                if env_file.is_file():
                    found = _lookup(dotenv_values(env_file, encoding="utf-8"), _CHANNELS_ENV)
                    raw = found if found is not None else raw
        return {"notify_channels": []} if raw is not None and not raw.strip() else {}


#: Where the operating system names the local zone (module constants so tests can point them
#: at a temp file): the ``/etc/localtime`` link (macOS, most Linux) and Debian's ``/etc/timezone``.
LOCALTIME_LINK = Path("/etc/localtime")
TIMEZONE_FILE = Path("/etc/timezone")
_MAX_OFFSET_HOURS = 14
#: A POSIX ``TZ`` rule without a daylight-saving part: a name (``CST`` or ``<+0530>``) and a
#: fixed offset (``-8``, ``-5:30``, ``0``), nothing after it (``UTC0``, ``CST-8``, ``IST-5:30``).
_FIXED_POSIX_TZ = re.compile(
    r"(?:[A-Za-z]{3,}|<[A-Za-z0-9+-]{3,}>)(?P<sign>[+-]?)(?P<h>\d{1,2})"
    r"(?::(?P<m>\d{1,2}))?(?::(?P<s>\d{1,2}))?"
)


class SystemZone(NamedTuple):
    """This computer's time zone as :func:`detect_system_timezone` found it."""

    name: str  # an IANA name ZoneInfo loads: the default of LANDED_TIMEZONE
    source: str  # "TZ" | "/etc/localtime" | "/etc/timezone" | "offset"
    exact: bool  # False: a fixed whole-hour zone stands in for the real one
    note: str | None  # why it is not exact (Chinese, for `landed doctor`); None when exact


def _zone_key(value: str) -> str | None:
    """``value`` when it is a usable IANA zone name (``:Asia/Shanghai`` as ``TZ`` writes it)."""
    key = value.strip().removeprefix(":")
    if not key:
        return None
    try:
        ZoneInfo(key)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None
    return key


def _after_zoneinfo(value: str) -> str | None:
    """``…/zoneinfo/Asia/Tokyo`` → ``Asia/Tokyo`` when that is a zone name."""
    return _zone_key(value.rsplit("zoneinfo/", 1)[1]) if "zoneinfo/" in value else None


def _fixed_posix_offset(value: str) -> int | None:
    """UTC offset in seconds of a POSIX ``TZ`` rule without daylight saving (``CST-8`` → +8 h)."""
    match = _FIXED_POSIX_TZ.fullmatch(value)
    if match is None:
        return None
    west = int(match["h"]) * 3600 + int(match["m"] or 0) * 60 + int(match["s"] or 0)
    return west if match["sign"] == "-" else -west  # POSIX counts hours west of Greenwich


def _offset_zone(source: str, fixed: int | None = None) -> SystemZone:
    """A UTC offset as the nearest whole-hour ``Etc/GMT±N`` zone (or ``UTC``).

    ``fixed``: the offset of a POSIX rule without daylight saving (exact when it is a whole hour).
    Otherwise the current local offset, never exact: such a zone has no daylight saving time.
    A half-hour offset (India, UTC+05:30; Nepal, UTC+05:45) is rounded to the nearest hour, never
    exact either; the note says by how many minutes 「今天」 can be off (30, 15).
    ``Etc/GMT+5`` is UTC−5 (POSIX signs), so the note names the stand-in as ``UTC-05:00``.
    The note is ``<cause>；<what to set>``: ``landed doctor`` shows the cause and its own fix.
    """
    if fixed is None:
        offset = datetime.now().astimezone().utcoffset()
        seconds = int(offset.total_seconds()) if offset is not None else 0
    else:
        seconds = fixed
    hours = math.floor(seconds / 3600 + 0.5)
    if abs(hours) > _MAX_OFFSET_HOURS:
        hours = 0
    name = "UTC" if hours == 0 else (_zone_key(f"Etc/GMT{-hours:+d}") or "UTC")
    sign, rest = ("+" if seconds >= 0 else "-"), abs(seconds)
    shown = f"UTC{sign}{rest // 3600:02d}:{rest % 3600 // 60:02d}"
    stand_in = 0 if name == "UTC" else hours
    if fixed is not None and stand_in * 3600 == seconds:
        return SystemZone(name, source, exact=True, note=None)  # e.g. CST-8 is Etc/GMT-8
    if seconds % 3600:
        used = f"UTC{'+' if stand_in >= 0 else '-'}{abs(stand_in):02d}:00"  # not Etc/GMT-6
        gap = max(1, round(abs(seconds - stand_in * 3600) / 60))  # 30 for India, 15 for Nepal
        note = (
            f"本机时区（{shown}）不是整小时，暂按 {used} 计算，"
            f"「今天」在午夜前后可能差 {gap} 分钟；"
            "在 `.env` 里设置 LANDED_TIMEZONE（例如 `LANDED_TIMEZONE=Asia/Kolkata`）。"
        )
    else:
        note = (
            f"没有找到本机时区的名字，暂按当前偏移（{shown}）计算，夏令时切换后会差一小时；"
            "在 `.env` 里设置 LANDED_TIMEZONE（例如 `LANDED_TIMEZONE=America/Los_Angeles`）。"
        )
    return SystemZone(name, source, exact=False, note=note)


def detect_system_timezone(*, use_tz: bool = True) -> SystemZone:
    """This computer's time zone, with where it came from and whether it is exact.

    ``TZ`` first, since it also sets the C library's local time: an IANA name (``Asia/Shanghai``,
    ``:Asia/Shanghai``) or a zone file path (``/usr/share/zoneinfo/Asia/Tokyo``); a POSIX rule
    without daylight saving (``UTC0``, ``CST-8``) gives its fixed offset, exact when it is a whole
    hour; any other value only tells the current offset (:func:`_offset_zone`). Without
    ``TZ`` (or with ``TZ=:/etc/localtime``): the ``/etc/localtime`` link
    (``…/zoneinfo/America/New_York``), then ``/etc/timezone``, then the current offset.
    ``use_tz=False`` skips ``TZ`` (launchd never sees the shell's ``TZ``).
    Standard library only; never raises.
    """
    raw = os.environ.get("TZ", "").strip() if use_tz else ""
    value = raw.removeprefix(":")
    if value and Path(value) != LOCALTIME_LINK:
        key = _zone_key(value) or _after_zoneinfo(value)
        if key:
            return SystemZone(key, "TZ", exact=True, note=None)
        return _offset_zone("TZ", _fixed_posix_offset(value))
    with contextlib.suppress(OSError, ValueError):
        key = _after_zoneinfo(str(LOCALTIME_LINK.readlink()))
        if key is not None:
            return SystemZone(key, str(LOCALTIME_LINK), exact=True, note=None)
    with contextlib.suppress(OSError, UnicodeDecodeError):
        key = _zone_key(TIMEZONE_FILE.read_text(encoding="utf-8").strip())
        if key is not None:
            return SystemZone(key, str(TIMEZONE_FILE), exact=True, note=None)
    return _offset_zone("offset")


def system_timezone() -> str:
    """IANA name of this machine's local time zone: the default of ``LANDED_TIMEZONE``.

    :func:`detect_system_timezone` ``.name`` (see there for the order and the inexact cases).
    """
    return detect_system_timezone().name


def _env_files(source: DotEnvSettingsSource) -> list[Path]:
    files = source.env_file
    if files is None:
        return []
    if isinstance(files, str | os.PathLike):
        return [Path(files)]
    return [Path(item) for item in files]


class Settings(BaseSettings):
    """All runtime settings. Env names are the upper-case field names (see ``.env.example``)."""

    model_config = SettingsConfigDict(
        env_file=None,  # replaced by <project_root>/.env in settings_customise_sources
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
        validate_default=True,
        case_sensitive=False,
    )

    # Paths
    landed_vault_path: Path = Path("vault")
    landed_db_path: Path | None = None
    landed_timezone: str = Field(default_factory=system_timezone)
    # LLM
    openai_api_key: SecretStr | None = None
    openai_model_cheap: str = "gpt-6-luna"
    openai_embedding_model: str | None = None
    browser_use_model: str = "gpt-6-luna"
    llm_daily_budget_usd: float = Field(default=2.0, ge=0)
    # Gmail
    gmail_credentials_path: Path = Path("credentials.json")
    gmail_token_path: Path = Path("token.json")
    gmail_lookback_days: int = Field(default=14, ge=1)
    # Interview intel
    tavily_api_key: SecretStr | None = None
    exa_api_key: SecretStr | None = None
    # v1.x features (assisted applications, the daily schedule): off in v1.0, see features.py
    landed_enable_v1x: bool = False
    # Applying
    apply_mode: Literal["assist", "auto"] = "assist"
    apply_engine: Literal["playwright", "browser-use"] = "playwright"
    chrome_cdp_port: int = Field(default=9222, ge=1, le=65535)
    chrome_profile_dir: Path = Path("~/.landed-agent-chrome-profile")
    # Résumé rendering
    resume_renderer: Literal["auto", "weasyprint", "chromium"] = "auto"
    resume_template: str = "modern_clean"
    # Notifications
    notify_channels: Annotated[list[str], NoDecode] = Field(
        # looked up at call time (not bound here), so the test suite can pin the default
        default_factory=lambda: default_notify_channels()  # noqa: PLW0108
    )
    slack_webhook_url: SecretStr | None = None
    feishu_webhook_url: SecretStr | None = None
    discord_webhook_url: SecretStr | None = None
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Read ``.env`` from the project root (absolute), unless ``_env_file`` was passed."""
        if isinstance(dotenv_settings, DotEnvSettingsSource) and dotenv_settings.env_file is None:
            dotenv_settings = DotEnvSettingsSource(settings_cls, env_file=env_file_path())
        files = (
            _env_files(dotenv_settings) if isinstance(dotenv_settings, DotEnvSettingsSource) else []
        )
        blank_channels = _BlankChannelsSource(settings_cls, files)
        return init_settings, blank_channels, env_settings, dotenv_settings, file_secret_settings

    @field_validator(*_SECRET_FIELDS, "openai_embedding_model", "telegram_chat_id", mode="before")
    @classmethod
    def _blank_is_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator(
        "landed_vault_path", "gmail_credentials_path", "gmail_token_path", "chrome_profile_dir"
    )
    @classmethod
    def _resolve_path(cls, value: Path) -> Path:
        return _resolve(value)

    @field_validator("landed_db_path")
    @classmethod
    def _resolve_optional_path(cls, value: Path | None) -> Path | None:
        return None if value is None else _resolve(value)

    @field_validator("apply_engine", mode="before")
    @classmethod
    def _engine_spelling(cls, value: object) -> object:
        """Normalise ``BROWSER_USE`` / ``Browser-Use`` so preflight refuses it by name."""
        return value.strip().lower().replace("_", "-") if isinstance(value, str) else value

    @field_validator("landed_timezone")
    @classmethod
    def _check_timezone(cls, value: str) -> str:
        value = value.strip()
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ConfigError(
                f"LANDED_TIMEZONE 的值 `{value}` 不是有效的时区。",
                why="这里需要 IANA 时区名，例如 `America/Los_Angeles`。",
                fix="在 `.env` 中把 LANDED_TIMEZONE 改成有效的 IANA 时区名（例如 "
                "`America/New_York`、`Asia/Shanghai`），然后运行 `landed config show` 检查。",
                title="时区设置无效",
                details={"setting": "LANDED_TIMEZONE"},
            ) from exc
        return value

    @field_validator("notify_channels", mode="before")
    @classmethod
    def _split_channels(cls, value: Any) -> Any:
        """``"macos, Slack"`` → ``["macos", "slack"]``; empty, ``none`` or ``off`` → ``[]``."""
        if isinstance(value, str):
            value = value.split(",")
        if isinstance(value, list | tuple):
            names = [str(item).strip().lower() for item in value]
            return [name for name in names if name and name not in NO_CHANNELS]
        return value

    @property
    def paths(self) -> VaultPaths:
        """Absolute vault paths derived from ``landed_vault_path``."""
        return VaultPaths.from_root(self.landed_vault_path)

    @property
    def db_path(self) -> Path:
        """SQLite state database: ``landed_db_path`` or ``<vault>/.landed/landed.db``."""
        return self.landed_db_path or self.paths.state_dir / "landed.db"

    @property
    def tz(self) -> ZoneInfo:
        """The configured time zone as a :class:`zoneinfo.ZoneInfo`."""
        return ZoneInfo(self.landed_timezone)


def env_file_path() -> Path:
    """Absolute path of the dotenv file that settings are read from.

    Default ``<project_root>/.env``. The ``LANDED_ENV_FILE`` environment variable (only from the
    shell, never from a dotenv file) points at a file kept elsewhere, e.g. a key file outside the
    repository that only the user can read. Name it ``*.env``: the guard hook then blocks agents
    from reading it and only allows ``LANDED_ENV_FILE=<file> uv run landed …``.
    """
    override = os.environ.get("LANDED_ENV_FILE", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return project_root() / ".env"


_cached: Settings | None = None


def _settings_error(exc: ValidationError) -> ConfigError:
    problems = []
    for error in exc.errors():
        name = ".".join(str(part) for part in error.get("loc", ())).upper() or "SETTINGS"
        problems.append(f"{name}（{error.get('msg', 'invalid value')}）")
    # Never echo input values: they may be secrets.
    return ConfigError(
        f"`.env` 中有 {len(problems)} 项设置无法解析。",
        why="无效的设置：" + "；".join(problems),
        fix=f"参照 `.env.example` 中的示例修改 `{env_file_path()}` 里的这些值，"
        "然后运行 `landed config show` 检查。",
        details={"fields": [p.split("（", 1)[0] for p in problems]},
    )


def get_settings(**overrides: Any) -> Settings:
    """Return the settings (cached). Keyword ``overrides`` build a fresh, uncached instance.

    Raises:
        ConfigError: a setting is invalid (bad time zone, non-numeric budget, …).
    """
    global _cached  # noqa: PLW0603 - module-level settings cache
    if not overrides and _cached is not None:
        return _cached
    try:
        settings = Settings(**overrides)
    except ValidationError as exc:
        raise _settings_error(exc) from None
    if not overrides:
        _cached = settings
    return settings


def reset_settings_cache() -> None:
    """Forget the cached settings (tests, or after editing ``.env`` in-process)."""
    global _cached  # noqa: PLW0603 - module-level settings cache
    _cached = None


def today(settings: Settings | None = None) -> date:
    """Today's date in ``LANDED_TIMEZONE``."""
    settings = settings or get_settings()
    return datetime.now(settings.tz).date()


# ── masking ─────────────────────────────────────────────────────────────────────────────────

_PUBLIC_PREFIXES = ("sk-proj-", "sk-", "tvly-", "https://", "http://")
_MIN_LEN_FOR_TAIL = 12


def mask_secret(value: str | None) -> str:
    """Mask a secret as ``sk-…a1b2 (set)`` (at most the last 4 characters) or ``(not set)``."""
    if not value:
        return NOT_SET
    prefix = next((p for p in _PUBLIC_PREFIXES if value.startswith(p)), "")
    tail = value[-4:] if len(value) >= _MIN_LEN_FOR_TAIL else ""
    return f"{prefix}…{tail} (set)"


def _display(value: Any) -> str:
    if value is None:
        return NOT_SET
    if isinstance(value, SecretStr):
        return mask_secret(value.get_secret_value())
    if isinstance(value, list | tuple):
        return ",".join(str(item) for item in value) or NOT_SET
    return str(value)


def masked_settings(settings: Settings) -> dict[str, str]:
    """Every setting as a display string, with secrets masked (field name → value)."""
    return {name: _display(getattr(settings, name)) for name in Settings.model_fields}


# ── CLI ─────────────────────────────────────────────────────────────────────────────────────

config_app = typer.Typer(
    help="查看配置与路径（密钥打码）。Show settings and paths.",
    no_args_is_help=True,
)


@config_app.command("show", help="显示全部设置，密钥打码。Show every setting (masked).")
def show_command(ctx: typer.Context) -> None:
    """Show every setting (secrets masked). 显示当前配置（密钥打码）。"""
    app_ctx = ui.app_context(ctx)
    settings = get_settings()
    values = masked_settings(settings)
    env_file = env_file_path()
    data = {"env_file": str(env_file), "env_file_exists": env_file.is_file(), "settings": values}

    def human() -> None:
        console = ui.get_console()
        table = ui.make_table("Landed Agent 配置")
        table.add_column("设置", style="ld.muted", no_wrap=True)
        table.add_column("值", overflow="fold")
        for name, value in values.items():
            table.add_row(Text(name.upper()), ui.styled_value(value))
        console.print(table)
        if env_file.is_file():
            console.print(Text.assemble(("配置来源  ", "ld.muted"), (str(env_file), "ld.path")))
        else:
            ui.print_warning(
                "未找到 `.env`，当前使用默认值和环境变量。",
                fix="运行 `bash scripts/setup.sh`，或把 `.env.example` 复制为 `.env`"
                "（位置见 `landed config paths`）。",
            )

    ui.emit(data, json_mode=app_ctx.json, human=human)


@config_app.command(
    "paths", help="显示 vault、数据库和凭证文件的路径。Show vault, database and credential paths."
)
def paths_command(ctx: typer.Context) -> None:
    """Show the vault, database and credential paths. 显示 vault 与数据文件路径。"""
    app_ctx = ui.app_context(ctx)
    settings = get_settings()
    entries: dict[str, Path] = {
        "project_root": project_root(),
        "env_file": env_file_path(),
        "db_path": settings.db_path,
        "gmail_credentials_path": settings.gmail_credentials_path,
        "gmail_token_path": settings.gmail_token_path,
        "chrome_profile_dir": settings.chrome_profile_dir,
    }
    vault = dict(settings.paths)
    data = {
        "paths": {name: str(path) for name, path in {**entries, **vault}.items()},
        "exists": {name: path.exists() for name, path in {**entries, **vault}.items()},
    }

    def human() -> None:
        console = ui.get_console()
        table = ui.make_table("Landed Agent 路径")
        table.add_column("", no_wrap=True)
        table.add_column("名称", style="ld.muted", no_wrap=True)
        table.add_column("路径", style="ld.path", overflow="fold")
        for name, path in {**entries, **vault}.items():
            table.add_row(ui.exists_mark(path.exists()), Text(name), Text(str(path)))
        console.print(table)
        if not settings.paths.root.exists():
            ui.print_warning(
                f"vault 目录还不存在：`{settings.paths.root}`",
                fix="运行 `bash scripts/setup.sh`（会把 `vault_template/` 复制为 `vault/`），"
                "或在 `.env` 中设置 LANDED_VAULT_PATH。",
            )

    ui.emit(data, json_mode=app_ctx.json, human=human)
