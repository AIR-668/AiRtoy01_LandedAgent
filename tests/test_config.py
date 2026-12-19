"""Tests for landed_agent.config."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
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
    assert s.landed_timezone == "America/Los_Angeles"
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


def test_network_is_blocked_but_loopback_is_allowed() -> None:
    import socket

    from tests.conftest import NetworkBlockedError

    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(NetworkBlockedError),
    ):
        sock.connect(("203.0.113.10", 443))  # TEST-NET-3, never routable
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1)
        assert isinstance(sock.connect_ex(("127.0.0.1", 9)), int)  # allowed (port closed)
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(NetworkBlockedError),
    ):
        sock.connect_ex(("example.com", 80))


def test_dns_is_blocked_but_loopback_resolves() -> None:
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
    assert socket.getaddrinfo("localhost", 80)
    assert socket.getaddrinfo("127.0.0.1", 80, type=socket.SOCK_STREAM)
    assert socket.getaddrinfo(None, 0, flags=socket.AI_PASSIVE)  # binding a local port
    assert socket.gethostbyname("127.0.0.1") == "127.0.0.1"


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
