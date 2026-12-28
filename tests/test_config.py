"""Tests for landed_agent.config."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from pathlib import Path, PurePath, PurePosixPath
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from landed_agent import config
from landed_agent.config import (
    Settings,
    VaultPaths,
    get_settings,
    mask_secret,
    masked_settings,
    project_root,
    reset_settings_cache,
    today,
)
from landed_agent.errors import ConfigError
from tests.local_ports import LOCAL_PORT_TESTS


def fake_openai_key() -> str:
    return "sk-" + "proj-" + "Ab1" * 12 + "9f3a"


# ── project root ─────────────────────────────────────────────────────────────────────────────


def test_project_root_prefers_landed_home(landed_home: Path) -> None:
    assert project_root() == landed_home


def test_project_root_finds_pyproject(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("LANDED_HOME")
    repo = tmp_path / "repo"
    (repo / "sub" / "deeper").mkdir(parents=True)
    (repo / "pyproject.toml").write_text('[project]\nname = "landed-agent"\n', encoding="utf-8")
    monkeypatch.chdir(repo / "sub" / "deeper")
    assert project_root() == repo


def test_project_root_ignores_other_projects(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("LANDED_HOME")
    other = tmp_path / "other"
    other.mkdir()
    (other / "pyproject.toml").write_text('[project]\nname = "something-else"\n', "utf-8")
    broken = other / "broken"
    broken.mkdir()
    (broken / "pyproject.toml").write_text("not = [valid", encoding="utf-8")
    monkeypatch.chdir(broken)
    # Falls back to the package location (this repository) before cwd.
    assert (project_root() / "pyproject.toml").is_file()
    assert project_root() != broken


def test_project_root_falls_back_to_cwd(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("LANDED_HOME")
    monkeypatch.setattr(config, "_is_project_dir", lambda _d: False)
    monkeypatch.chdir(tmp_path)
    assert project_root() == tmp_path


# ── settings ─────────────────────────────────────────────────────────────────────────────────


def test_defaults(landed_home: Path) -> None:
    s = get_settings()
    assert s.landed_vault_path == landed_home / "vault"
    assert s.landed_db_path is None
    assert s.db_path == landed_home / "vault" / ".landed" / "landed.db"
    assert s.landed_timezone == config.system_timezone()  # this computer's own zone
    assert s.openai_api_key is None
    assert s.openai_model_cheap == "gpt-6-luna"
    assert s.openai_embedding_model is None
    assert s.browser_use_model == "gpt-6-luna"
    assert s.llm_daily_budget_usd == 2.0
    assert s.gmail_credentials_path == landed_home / "credentials.json"
    assert s.gmail_token_path == landed_home / "token.json"
    assert s.gmail_lookback_days == 14
    assert s.apply_mode == "assist"
    assert s.apply_engine == "playwright"
    assert s.chrome_cdp_port == 9222
    assert s.chrome_profile_dir == Path("~/.landed-agent-chrome-profile").expanduser()
    assert s.resume_renderer == "auto"
    assert s.resume_template == "modern_clean"
    assert s.notify_channels == ["macos"]
    assert s.telegram_chat_id is None


def test_env_parsing(monkeypatch: pytest.MonkeyPatch, landed_home: Path) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", fake_openai_key())
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "0.5")
    monkeypatch.setenv("NOTIFY_CHANNELS", " macos, Slack ,,telegram ")
    monkeypatch.setenv("APPLY_ENGINE", "browser-use")
    monkeypatch.setenv("CHROME_CDP_PORT", "9333")
    monkeypatch.setenv("LANDED_DB_PATH", "state/x.db")
    monkeypatch.setenv("OPENAI_EMBEDDING_MODEL", "   ")
    monkeypatch.setenv("TAVILY_API_KEY", "")
    s = get_settings()
    assert s.openai_api_key is not None
    assert s.openai_api_key.get_secret_value() == fake_openai_key()
    assert s.llm_daily_budget_usd == 0.5
    assert s.notify_channels == ["macos", "slack", "telegram"]
    assert s.apply_engine == "browser-use"
    assert s.chrome_cdp_port == 9333
    assert s.db_path == landed_home / "state" / "x.db"
    assert s.openai_embedding_model is None
    assert s.tavily_api_key is None


def test_dotenv_file_in_project_root_is_read(landed_home: Path) -> None:
    (landed_home / ".env").write_text(
        "LANDED_VAULT_PATH=~/my-vault\nGMAIL_LOOKBACK_DAYS=30\nUNRELATED_KEY=whatever\n",
        encoding="utf-8",
    )
    s = get_settings()
    assert s.landed_vault_path == Path("~/my-vault").expanduser()
    assert s.gmail_lookback_days == 30
    assert config.env_file_path() == landed_home / ".env"


def test_env_beats_dotenv(monkeypatch: pytest.MonkeyPatch, landed_home: Path) -> None:
    (landed_home / ".env").write_text("RESUME_TEMPLATE=compact_pro\n", encoding="utf-8")
    monkeypatch.setenv("RESUME_TEMPLATE", "modern_clean")
    assert get_settings().resume_template == "modern_clean"


def test_absolute_paths_are_kept(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GMAIL_TOKEN_PATH", str(tmp_path / "t.json"))
    assert get_settings().gmail_token_path == tmp_path / "t.json"


@pytest.mark.parametrize("spelling", ["BROWSER_USE", " Browser-Use ", "browser_use"])
def test_apply_engine_spellings_are_normalised(
    monkeypatch: pytest.MonkeyPatch, spelling: str
) -> None:
    """Every spelling of browser-use reaches preflight, which refuses it by name."""
    monkeypatch.setenv("APPLY_ENGINE", spelling)
    assert get_settings().apply_engine == "browser-use"


def test_bad_timezone_raises_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANDED_TIMEZONE", "Mars/Olympus_Mons")
    with pytest.raises(ConfigError) as info:
        get_settings()
    assert "LANDED_TIMEZONE" in info.value.what
    assert "`.env`" in info.value.fix
    assert info.value.title == "时区设置无效"


def test_invalid_value_becomes_config_error_without_echoing_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "lots-of-money")
    monkeypatch.setenv("APPLY_MODE", "yolo")
    with pytest.raises(ConfigError) as info:
        get_settings()
    err = info.value
    assert "LLM_DAILY_BUDGET_USD" in err.why
    assert "APPLY_MODE" in err.why
    assert "lots-of-money" not in err.why
    assert "yolo" not in err.why
    assert set(err.details["fields"]) == {"LLM_DAILY_BUDGET_USD", "APPLY_MODE"}


def test_cache_and_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    first = get_settings()
    assert get_settings() is first
    override = get_settings(llm_daily_budget_usd=9.0)
    assert override.llm_daily_budget_usd == 9.0
    assert get_settings() is first
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "3")
    assert get_settings().llm_daily_budget_usd == 2.0  # still cached
    reset_settings_cache()
    assert get_settings().llm_daily_budget_usd == 3.0


@pytest.fixture
def no_system_zone(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """No ``TZ``, and ``/etc/localtime`` / ``/etc/timezone`` replaced by files under tmp."""
    monkeypatch.delenv("TZ", raising=False)
    monkeypatch.delenv("LANDED_TIMEZONE", raising=False)
    monkeypatch.setattr(config, "LOCALTIME_LINK", tmp_path / "localtime")
    monkeypatch.setattr(config, "TIMEZONE_FILE", tmp_path / "timezone")
    reset_settings_cache()
    return tmp_path


def test_default_timezone_is_the_systems_from_tz(
    monkeypatch: pytest.MonkeyPatch, no_system_zone: Path
) -> None:
    """Fix round: the default is the computer's own zone, not a fixed America/Los_Angeles."""
    monkeypatch.setenv("TZ", ":Asia/Shanghai")
    assert config.system_timezone() == "Asia/Shanghai"
    s = get_settings()
    assert s.landed_timezone == "Asia/Shanghai"
    assert s.tz == ZoneInfo("Asia/Shanghai")
    assert today(s) == datetime.now(ZoneInfo("Asia/Shanghai")).date()


@pytest.fixture
def localtime_link(no_system_zone: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], Path]:
    """Supply a POSIX zoneinfo link, even on hosts that cannot create Unix symlinks."""
    link = no_system_zone / "localtime"

    def create(target: str) -> Path:
        if os.name == "nt":
            # Windows readlink would return backslashes even with symlink privileges.
            readlink = Path.readlink

            def read(path: Path) -> PurePath:
                return PurePosixPath(target) if path == link else readlink(path)

            monkeypatch.setattr(Path, "readlink", read)
        else:
            link.symlink_to(target)
        return link

    return create


def test_default_timezone_from_the_localtime_link(localtime_link: Callable[[str], Path]) -> None:
    localtime_link("/var/db/timezone/zoneinfo/Europe/Berlin")
    assert config.system_timezone() == "Europe/Berlin"
    assert get_settings().landed_timezone == "Europe/Berlin"


def test_default_timezone_from_etc_timezone(no_system_zone: Path) -> None:
    (no_system_zone / "timezone").write_text("Asia/Tokyo\n", encoding="utf-8")
    assert config.system_timezone() == "Asia/Tokyo"


@pytest.fixture
def local_tz(
    monkeypatch: pytest.MonkeyPatch, no_system_zone: Path
) -> Iterator[Callable[[str], None]]:
    """Set ``TZ`` and refresh the C library's zone where supported."""

    def use(value: str) -> None:
        monkeypatch.setenv("TZ", value)
        if hasattr(time, "tzset"):
            time.tzset()

    yield use
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    if hasattr(time, "tzset"):
        time.tzset()


@pytest.mark.parametrize(
    ("value", "name"),
    [
        ("/usr/share/zoneinfo/Asia/Tokyo", "Asia/Tokyo"),  # a zone file path
        (":/var/db/timezone/zoneinfo/Europe/Berlin", "Europe/Berlin"),
        ("Asia/Kolkata", "Asia/Kolkata"),
    ],
)
def test_a_tz_path_counts_before_etc_localtime(
    localtime_link: Callable[[str], Path], local_tz: Callable[[str], None], value: str, name: str
) -> None:
    """Fix round 2: `TZ` wins over `/etc/localtime` also when it is a zone file path."""
    localtime_link("/usr/share/zoneinfo/America/New_York")
    local_tz(value)
    zone = config.detect_system_timezone()
    assert (zone.name, zone.source, zone.exact, zone.note) == (name, "TZ", True, None)


@pytest.mark.parametrize(
    ("rule", "name"),
    [("CST-8", "Etc/GMT-8"), ("UTC0", "UTC"), ("<-03>3", "Etc/GMT+3"), ("JST-9:00", "Etc/GMT-9")],
)
def test_a_posix_tz_rule_without_dst_is_its_fixed_offset(
    localtime_link: Callable[[str], Path], local_tz: Callable[[str], None], rule: str, name: str
) -> None:
    """`TZ=CST-8` (a POSIX rule, UTC+8) is what the C library uses: never `/etc/localtime`.
    Without a daylight-saving part the offset never changes, so the Etc zone is exact."""
    localtime_link("/usr/share/zoneinfo/America/New_York")
    local_tz(rule)
    zone = config.detect_system_timezone()
    assert zone == (name, "TZ", True, None)
    assert get_settings().landed_timezone == name


def test_a_posix_tz_rule_with_dst_is_inexact(
    no_system_zone: Path, local_tz: Callable[[str], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a daylight-saving part only the current offset is known: the note says so."""
    local_tz("PST8PDT,M3.2.0,M11.1.0")
    if not hasattr(time, "tzset"):
        # Windows cannot apply the POSIX rule. Supply only the local winter offset.
        clock = Mock()
        clock.now.return_value.astimezone.return_value.utcoffset.return_value = timedelta(hours=-8)
        monkeypatch.setattr(config, "datetime", clock)
    zone = config.detect_system_timezone()
    assert zone.source == "TZ" and not zone.exact
    assert zone.name in {"Etc/GMT+8", "Etc/GMT+7"}
    assert zone.note is not None and "夏令时" in zone.note and "LANDED_TIMEZONE" in zone.note


def test_a_half_hour_offset_is_reported_as_inexact(
    no_system_zone: Path, local_tz: Callable[[str], None]
) -> None:
    """India (UTC+05:30) has no whole-hour Etc zone: the nearest hour stands in, and the note
    says so (for `landed doctor`)."""
    local_tz("IST-5:30")
    zone = config.detect_system_timezone()
    assert zone.name == "Etc/GMT-6" and not zone.exact
    assert zone.note is not None and "UTC+05:30" in zone.note and "可能差 30 分钟；" in zone.note
    assert "暂按 UTC+06:00 计算" in zone.note and "Etc/GMT" not in zone.note  # not read as UTC−6
    assert config.system_timezone() == "Etc/GMT-6"
    ZoneInfo(zone.name)


@pytest.mark.parametrize(
    ("tz", "expected"),
    [
        pytest.param("<+0545>-5:45", ("UTC+05:45", "UTC+06:00", 15), id="Nepal"),
        pytest.param("<+0845>-8:45", ("UTC+08:45", "UTC+09:00", 15), id="Eucla"),
        pytest.param("<-0330>3:30", ("UTC-03:30", "UTC-03:00", 30), id="Newfoundland"),
        pytest.param("<+1245>-12:45", ("UTC+12:45", "UTC+13:00", 15), id="Chatham"),
    ],
)
def test_the_note_says_how_many_minutes_today_can_be_off(
    no_system_zone: Path,
    local_tz: Callable[[str], None],
    tz: str,
    expected: tuple[str, str, int],
) -> None:
    """Review: a +05:45 offset (Nepal) is 15 minutes from its stand-in, not half an hour."""
    shown, used, gap = expected
    local_tz(tz)
    zone = config.detect_system_timezone()
    assert not zone.exact and zone.note is not None
    assert zone.note.startswith(
        f"本机时区（{shown}）不是整小时，暂按 {used} 计算，「今天」在午夜前后可能差 {gap} 分钟；"
    )
    assert "半小时" not in zone.note
    ZoneInfo(zone.name)


def test_tz_pointing_at_etc_localtime_reads_the_link(
    monkeypatch: pytest.MonkeyPatch, localtime_link: Callable[[str], Path]
) -> None:
    link = localtime_link("/usr/share/zoneinfo/Europe/Paris")
    monkeypatch.setenv("TZ", f":{link}")
    zone = config.detect_system_timezone()
    assert (zone.name, zone.source, zone.exact) == ("Europe/Paris", str(link), True)


def test_no_zone_name_anywhere_uses_the_offset(no_system_zone: Path) -> None:
    """Nothing names a zone (no TZ, no link, no /etc/timezone): the current offset, inexact."""
    zone = config.detect_system_timezone()
    assert zone.source == "offset" and not zone.exact and zone.note
    assert zone.name == "UTC" or zone.name.startswith("Etc/GMT")
    ZoneInfo(zone.name)  # loads
    assert get_settings().landed_timezone == zone.name


def test_package_root_ignores_landed_home_and_the_current_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The checkout `/apply` trusts for auto mode is where the package is, nothing else."""
    real = config.package_root()
    assert real is not None and (real / "src" / "landed_agent" / "config.py").is_file()
    other = tmp_path / "other"
    other.mkdir()
    (other / "pyproject.toml").write_text('[project]\nname = "landed-agent"\n', encoding="utf-8")
    monkeypatch.setenv("LANDED_HOME", str(other))
    assert project_root() == other and config.package_root() == real
    monkeypatch.delenv("LANDED_HOME")
    monkeypatch.chdir(other)
    assert project_root() == other and config.package_root() == real


def test_explicit_timezone_beats_the_system_zone(
    monkeypatch: pytest.MonkeyPatch, no_system_zone: Path
) -> None:
    monkeypatch.setenv("TZ", "Asia/Shanghai")
    monkeypatch.setenv("LANDED_TIMEZONE", "America/Los_Angeles")
    reset_settings_cache()
    s = get_settings()
    assert s.landed_timezone == "America/Los_Angeles"
    assert s.tz == ZoneInfo("America/Los_Angeles")
    assert get_settings(landed_timezone="Europe/Berlin").landed_timezone == "Europe/Berlin"


def test_env_example_leaves_the_timezone_to_the_system() -> None:
    lines = (Path(__file__).resolve().parents[1] / ".env.example").read_text(encoding="utf-8")
    assert "# LANDED_TIMEZONE=America/Los_Angeles  # 默认用系统时区" in lines.splitlines()
    assert not any(row.startswith("LANDED_TIMEZONE=") for row in lines.splitlines())


def test_today_respects_timezone(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings(landed_timezone="Asia/Shanghai")
    assert today(s) == datetime.now(ZoneInfo("Asia/Shanghai")).date()
    assert isinstance(today(), date)


# ── vault paths ──────────────────────────────────────────────────────────────────────────────


def test_vault_paths_layout(tmp_path: Path) -> None:
    paths = VaultPaths.from_root(tmp_path / "v")
    root = tmp_path / "v"
    assert paths.star_stories == root / "01_Profile_Base" / "STAR_Stories"
    assert paths.resumes == root / "99_Attachments" / "Resumes"
    assert paths.cache_dir == root / ".landed" / "cache"
    assert paths.master_resume == root / "01_Profile_Base" / "Master_Resume.md"
    assert paths.tracker_xlsx == root / "99_Attachments" / "Exports" / "tracker.xlsx"
    assert all(p.is_absolute() for _, p in paths)


def test_vault_ensure_creates_dirs_only(tmp_vault: VaultPaths) -> None:
    for path in tmp_vault.directories().values():
        assert path.is_dir()
    assert not tmp_vault.master_resume.exists()
    assert not tmp_vault.tracker_xlsx.exists()
    tmp_vault.ensure()  # idempotent


def test_settings_fixture_points_at_tmp_vault(settings: Settings, tmp_vault: VaultPaths) -> None:
    assert settings.paths == tmp_vault


# ── masking ──────────────────────────────────────────────────────────────────────────────────


def test_mask_secret_shows_at_most_last_four() -> None:
    key = fake_openai_key()
    masked = mask_secret(key)
    assert masked == "sk-proj-…9f3a (set)"
    assert key[-5:] not in masked.replace("…", "")
    assert mask_secret(None) == "(not set)"
    assert mask_secret("") == "(not set)"
    assert mask_secret("short") == "… (set)"  # too short to reveal any characters
    tavily = "tvly-" + "Q" * 20 + "ZZZZ"
    assert mask_secret(tavily) == "tvly-…ZZZZ (set)"


def test_masked_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", fake_openai_key())
    hook = "https://hooks.slack.com/services/" + "T000/B000/" + "x" * 20 + "WXYZ"
    monkeypatch.setenv("SLACK_WEBHOOK_URL", hook)
    values = masked_settings(get_settings())
    assert set(values) == set(Settings.model_fields)
    assert values["openai_api_key"] == "sk-proj-…9f3a (set)"
    assert values["slack_webhook_url"] == "https://…WXYZ (set)"
    assert values["exa_api_key"] == "(not set)"
    assert values["notify_channels"] == "macos"
    assert values["landed_db_path"] == "(not set)"
    joined = " ".join(values.values())
    assert fake_openai_key() not in joined
    assert "T000/B000" not in joined


# ── test isolation (conftest) ────────────────────────────────────────────────────────────────


def test_network_is_blocked() -> None:
    import socket

    from tests.conftest import NetworkBlockedError

    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(NetworkBlockedError),
    ):
        sock.connect(("203.0.113.10", 443))  # TEST-NET-3, never routable
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(NetworkBlockedError),
    ):
        sock.connect_ex(("example.com", 80))


@pytest.mark.skipif(LOCAL_PORT_TESTS, reason="local-port tests (CI) may reach loopback")
def test_loopback_is_blocked_outside_ci() -> None:
    """安全红线 rule 3: on the development machine no test reaches a local port either. The
    guard refuses before any packet is sent (the address is the applier's own CDP host)."""
    import socket

    from landed_agent.auto_applier import CDP_HOST
    from tests.conftest import NetworkBlockedError

    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(NetworkBlockedError),
    ):
        sock.connect_ex((CDP_HOST, 9))
    with pytest.raises(NetworkBlockedError):
        socket.getaddrinfo(CDP_HOST, 80)


def test_dns_is_blocked() -> None:
    import socket

    from tests.conftest import NetworkBlockedError

    with pytest.raises(NetworkBlockedError):
        socket.getaddrinfo("example.com", 443)
    with pytest.raises(NetworkBlockedError):
        socket.getaddrinfo(b"example.com", 443)
    with pytest.raises(NetworkBlockedError):
        socket.gethostbyname("example.com")
    with pytest.raises(NetworkBlockedError):
        socket.gethostbyname_ex("example.com")
    assert socket.getaddrinfo(None, 0, flags=socket.AI_PASSIVE)  # binding: no lookup


def test_settings_env_vars_are_cleared(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    from tests.conftest import ENV_NAMES

    assert "OPENAI_API_KEY" in ENV_NAMES
    assert "LANDED_DB_PATH" in ENV_NAMES  # commented-out names count too
    assert not any(name in os.environ for name in ENV_NAMES)


def test_landed_env_file_points_at_a_key_file_outside_the_repo(
    monkeypatch: pytest.MonkeyPatch, landed_home: Path, tmp_path: Path
) -> None:
    fake_key = "sk-" + "test" * 10
    keyfile = tmp_path / "outside" / "keys.env"
    keyfile.parent.mkdir()
    keyfile.write_text(f"OpenAI_API_KEY={fake_key}\n", encoding="utf-8")  # mixed-case name
    (landed_home / ".env").write_text("RESUME_TEMPLATE=compact_pro\n", encoding="utf-8")
    monkeypatch.setenv("LANDED_ENV_FILE", str(keyfile))
    reset_settings_cache()
    s = get_settings()
    assert config.env_file_path() == keyfile.resolve()
    assert s.openai_api_key is not None and s.openai_api_key.get_secret_value() == fake_key
    assert s.resume_template == "modern_clean"  # the repo .env is not read in addition
    assert fake_key not in json.dumps(config.masked_settings(s), default=str)


# ── NOTIFY_CHANNELS: present-but-empty and `none` turn notifications off ──────────────────


def test_empty_notify_channels_in_dotenv_means_no_channels(landed_home: Path) -> None:
    (landed_home / ".env").write_text("NOTIFY_CHANNELS=\n", encoding="utf-8")
    assert get_settings().notify_channels == []


def test_empty_notify_channels_in_environment_beats_dotenv(
    monkeypatch: pytest.MonkeyPatch, landed_home: Path
) -> None:
    (landed_home / ".env").write_text("NOTIFY_CHANNELS=slack\n", encoding="utf-8")
    monkeypatch.setenv("NOTIFY_CHANNELS", "")
    assert get_settings().notify_channels == []


def test_environment_channels_beat_empty_dotenv(
    monkeypatch: pytest.MonkeyPatch, landed_home: Path
) -> None:
    (landed_home / ".env").write_text("notify_channels=\n", encoding="utf-8")
    monkeypatch.setenv("NOTIFY_CHANNELS", "slack")
    assert get_settings().notify_channels == ["slack"]


@pytest.mark.parametrize("value", ["none", " None ", "OFF", "none,"])
def test_none_turns_notifications_off(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("NOTIFY_CHANNELS", value)
    assert get_settings().notify_channels == []


def test_missing_notify_channels_keeps_the_macos_default(landed_home: Path) -> None:
    (landed_home / ".env").write_text("RESUME_TEMPLATE=compact_pro\n", encoding="utf-8")
    assert get_settings().notify_channels == ["macos"]


def test_explicit_channels_override_beats_empty_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOTIFY_CHANNELS", "")
    assert get_settings(notify_channels=["discord"]).notify_channels == ["discord"]
