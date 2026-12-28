"""doctor: every check, its level and its fix command; secrets never appear (offline)."""

from __future__ import annotations

import ipaddress
import json
import os
import shlex
import shutil
import socket
import sqlite3
import sys
import time
import zoneinfo
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from rich.cells import cell_len

from landed_agent import config, doctor, vault_io
from landed_agent.config import Settings, SystemZone, get_settings, reset_settings_cache
from landed_agent.doctor import Check, Probes, run_checks, summarize
from landed_agent.errors import VaultError
from landed_agent.llm import UsageLedger
from landed_agent.scheduler import ScheduleStatus

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "vault_template"
TODAY = date(2026, 12, 19)
# Editor and URL commands use the host OS, independently of the injected package probes.
EDITOR = "notepad" if sys.platform == "win32" else "open -e"
OPENER = "Start-Process" if sys.platform == "win32" else "open"
HOME_VAR = "USERPROFILE" if os.name == "nt" else "HOME"
READONLY = "https://www.googleapis.com/auth/gmail.readonly"
OPENAI_KEY = "sk-" + "q" * 40
SLACK_URL = "https://hooks.slack.com/services/" + "T" * 9 + "/" + "B" * 9 + "/" + "z" * 24


def schedule_state(**overrides: Any) -> ScheduleStatus:
    values: dict[str, Any] = {
        "plist_path": "/tmp/agents/com.landedagent.daily.plist",
        "supported": True,
        "installed": False,
        "loaded": False,
        "expected_repo": "/repo",
        "log_dir": "/repo/logs/daily",
    }
    values.update(overrides)
    return ScheduleStatus(**values)


def named(zone: str) -> Callable[[], SystemZone]:
    """A system-zone probe that found the IANA name ``zone`` (exact)."""
    return lambda: SystemZone(zone, "TZ", exact=True, note=None)


def probes(**overrides: Any) -> Probes:
    base = Probes(
        which=lambda name: f"/usr/local/bin/{name}",
        daily_which=lambda name: f"/usr/local/bin/{name}",
        has_module=lambda _name: True,
        cdp_listening=lambda _port: False,
        renderers=lambda: ["weasyprint", "chromium"],
        schedule=schedule_state,
        developer_tools=lambda: True,
        home_uv=lambda: None,
        login_shell=lambda: "/bin/zsh",
        system_zone=named("America/Los_Angeles"),
        python_version=(3, 12, 1),
        platform_name="darwin",
    )
    return replace(base, **overrides)


@pytest.fixture(autouse=True)
def _project(landed_home: Path) -> None:
    """The project root of every test is $LANDED_HOME (never the developer's checkout, so the
    real .mcp.json / .env are never read)."""
    shutil.copytree(TEMPLATE, landed_home / "vault_template")
    shutil.copy2(ROOT / ".env.example", landed_home / ".env.example")


@pytest.fixture
def vault(landed_home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The example vault, set up like scripts/setup.sh does (profile files = example copies)."""
    root = landed_home / "vault"
    shutil.copytree(TEMPLATE, root)
    profile = root / "01_Profile_Base"
    for example in profile.glob("*.example.*"):
        shutil.copy2(example, profile / example.name.replace(".example.", "."))
    monkeypatch.setenv("LANDED_VAULT_PATH", str(root))
    monkeypatch.setenv("LANDED_DB_PATH", str(landed_home / "landed.db"))
    reset_settings_cache()
    return root


@pytest.fixture
def outside_vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The example vault kept outside the repository (LANDED_VAULT_PATH elsewhere)."""
    root = tmp_path / "elsewhere" / "My Vault $x"
    shutil.copytree(TEMPLATE, root)
    monkeypatch.setenv("LANDED_VAULT_PATH", str(root))
    reset_settings_cache()
    return root


def fill_profile(vault: Path) -> None:
    profile = vault / "01_Profile_Base"
    (profile / "Master_Resume.md").write_text("---\ntype: master_resume\n---\n## Summary\nReal.\n")
    (profile / "Applicant_Profile.json").write_text('{"first_name": "Robin"}', encoding="utf-8")
    (profile / "Job_Preferences.md").write_text(
        '---\ntype: job_preferences\nsearch:\n  keywords: ["platform engineer"]\n'
        '  locations: ["Austin, TX"]\n---\nMine.\n',
        encoding="utf-8",
    )


def project_root() -> Path:
    from landed_agent.config import project_root as root

    return root()


def checks_for(settings: Settings, **probe_overrides: Any) -> dict[str, Check]:
    result = run_checks(
        settings, probes=probes(**probe_overrides), today=TODAY, root=project_root()
    )
    return {check.key: check for check in result}


def assert_copyable(fix: str) -> None:
    """A fix is one shell command: it parses, has no comment and no Chinese prose."""
    tokens = shlex.split(fix)
    assert tokens, fix
    assert not any(token.startswith("#") for token in tokens), fix
    assert "，" not in fix and "。" not in fix, fix


def write_token(home: Path, scopes: list[str]) -> None:
    info = {
        "token": "fake-access-token",
        "refresh_token": "fake-refresh-token",
        "client_id": "landed-test.apps.googleusercontent.com",
        "client_secret": "fake-" + "client-secret",
        "scopes": scopes,
        "expiry": "2099-01-01T00:00:00Z",
    }
    path = home / "token.json"
    path.write_text(json.dumps(info), encoding="utf-8")
    path.chmod(0o600)


# ── model ───────────────────────────────────────────────────────────────────────────────────


def test_check_model_requires_a_fix_for_everything_but_success() -> None:
    with pytest.raises(ValueError, match="needs a fix"):
        Check(key="x", group="Core", name="x", ok=False, level="error", detail="broken")
    with pytest.raises(ValueError, match="ok must be True"):
        Check(key="x", group="Core", name="x", ok=False, level="success", detail="fine")
    info = Check(key="x", group="Core", name="x", ok=True, level="info", detail="d", fix="cmd")
    assert info.ok


# ── whole run ───────────────────────────────────────────────────────────────────────────────


def test_fresh_example_setup_lists_every_group_in_order(vault: Path) -> None:
    result = run_checks(get_settings(), probes=probes(), today=TODAY, root=project_root())
    groups = [check.group for check in result]
    assert groups == sorted(groups, key=list(doctor.GROUPS).index)
    assert set(groups) == set(doctor.GROUPS)
    keys = [check.key for check in result]
    for key in (
        "python",
        "uv",
        "packages",
        "extras",
        "vault",
        "master_resume",
        "job_preferences",
        "env",
        "openai",
        "budget",
        "search",
        "gmail",
        "notify.macos",
        "chromium",
        "weasyprint",
        "schedule",
        "claude",
        "mcp",
    ):
        assert key in keys
    # v1.x features (/apply, the daily schedule) are off: no applicant profile, no Chrome port
    assert "applicant_profile" not in keys
    assert "chrome_cdp" not in keys
    schedule = next(check for check in result if check.key == "schedule")
    assert (schedule.level, schedule.fix) == ("info", "uv run landed brief run")
    assert len(keys) == len(set(keys))
    for check in result:
        if check.level != "success":
            assert check.fix, check.key
            assert_copyable(check.fix)


@pytest.mark.v1x
def test_v1x_features_add_their_checks(vault: Path) -> None:
    result = run_checks(get_settings(), probes=probes(), today=TODAY, root=project_root())
    keys = [check.key for check in result]
    for key in ("applicant_profile", "chrome_cdp", "schedule"):
        assert key in keys
    schedule = next(check for check in result if check.key == "schedule")
    assert schedule.fix != "uv run landed brief run"


def test_profile_files_that_are_still_the_example_are_warnings(vault: Path) -> None:
    # the applicant profile row only shows with the v1.x features on (/apply reads it)
    checks = checks_for(get_settings(landed_enable_v1x=True))
    for key in ("master_resume", "applicant_profile", "job_preferences"):
        assert checks[key].level == "warning", key
        assert "示例" in checks[key].detail
        assert checks[key].fix is not None
        assert_copyable(checks[key].fix)
    assert [
        checks[key].name for key in ("master_resume", "applicant_profile", "job_preferences")
    ] == [
        "简历母版",
        "申请资料",
        "求职偏好",
    ]
    # Markdown opens in Obsidian; JSON (hidden in Obsidian) in a text editor.
    assert checks["master_resume"].fix == (
        f"{OPENER} 'obsidian://open?vault=vault&file=01_Profile_Base%2FMaster_Resume'"
    )
    assert checks["applicant_profile"].fix == (
        f"{EDITOR} vault/01_Profile_Base/Applicant_Profile.json"
    )
    assert "Obsidian" not in (checks["applicant_profile"].hint or "")
    assert "Obsidian" in (checks["master_resume"].hint or "")
    fill_profile(vault)
    filled = checks_for(get_settings(landed_enable_v1x=True))
    assert all(filled[key].level == "success" for key in ("master_resume", "job_preferences"))
    assert filled["applicant_profile"].level == "success"


def test_missing_and_example_preferences_are_the_same_warning(vault: Path) -> None:
    """`scout run` refuses both and nothing else stops: one level, saying what will not run."""
    path = vault / "01_Profile_Base" / "Job_Preferences.md"
    text = path.read_text(encoding="utf-8")
    # one edited field (or comment) is not enough: these are still the example's searches
    edited = "---\n# 我的偏好\n" + text.removeprefix("---\n").replace(
        "hours_old: 72", "hours_old: 24"
    )
    path.write_text(edited, encoding="utf-8")
    example = checks_for(get_settings())["job_preferences"]
    path.unlink()
    missing = checks_for(get_settings())["job_preferences"]
    assert example.level == missing.level == "warning"
    assert example.detail == (
        "Job_Preferences.md 仍用示例的关键词和城市（虚构候选人）：/scout 和晨报的岗位雷达不会运行"
    )
    assert missing.detail == "未找到 Job_Preferences.md：/scout 和晨报的岗位雷达不会运行"
    assert missing.fix == (
        "cp -n vault/01_Profile_Base/Job_Preferences.example.md "
        "vault/01_Profile_Base/Job_Preferences.md"
    )
    for check in (example, missing):
        assert check.hint is not None and "关键词和城市" in check.hint
        assert cell_len(check.hint) <= doctor.HINT_MAX_CELLS
    (vault / "01_Profile_Base" / "Master_Resume.md").unlink()  # other profile files: still ✗
    assert checks_for(get_settings())["master_resume"].level == "error"


@pytest.mark.parametrize(
    ("old", "new", "detail"),
    [
        ("keywords: [", "keywords: [[", "Job_Preferences.md 第 5 行附近的 YAML 写错了"),
        ("hours_old: 72", "hours_old: 0", "Job_Preferences.md 有 1 处需要修改"),
    ],
    ids=["yaml", "field"],
)
def test_broken_preferences_are_errors(vault: Path, old: str, new: str, detail: str) -> None:
    """What `scout run` stops on (exit 4) is ✗ here too, never 「已填写」."""
    path = vault / "01_Profile_Base" / "Job_Preferences.md"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    check = checks_for(get_settings())["job_preferences"]
    assert check.level == "error"
    assert check.detail == f"{detail}：/scout 和晨报的岗位雷达不会运行"
    assert check.fix == (
        f"{OPENER} 'obsidian://open?vault=vault&file=01_Profile_Base%2FJob_Preferences'"
    )
    assert check.hint is not None and cell_len(check.hint) <= doctor.HINT_MAX_CELLS


def test_own_searches_in_the_example_layout_are_filled(vault: Path) -> None:
    path = vault / "01_Profile_Base" / "Job_Preferences.md"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace('"backend engineer", ', ""), encoding="utf-8")
    check = checks_for(get_settings())["job_preferences"]
    assert (check.level, check.detail) == ("success", "Job_Preferences.md 已填写")


def test_example_email_left_in_a_profile_is_a_warning(vault: Path) -> None:
    fill_profile(vault)
    path = vault / "01_Profile_Base" / "Applicant_Profile.json"
    path.write_text('{"email": "robin@example.com"}', encoding="utf-8")
    check = checks_for(get_settings(landed_enable_v1x=True))["applicant_profile"]
    assert (check.level, check.detail) == (
        "warning",
        "Applicant_Profile.json 仍含示例邮箱 @example.com",
    )


def test_missing_or_broken_profile_files_are_errors(vault: Path) -> None:
    profile = vault / "01_Profile_Base"
    (profile / "Master_Resume.md").unlink()
    (profile / "Applicant_Profile.json").write_text("{broken", encoding="utf-8")
    checks = checks_for(get_settings(landed_enable_v1x=True))
    resume = checks["master_resume"]
    assert resume.level == "error"
    assert resume.fix == doctor.SETUP  # the repository vault: setup.sh copies the examples
    broken = checks["applicant_profile"]
    assert broken.level == "error"
    assert "第 1 行" in broken.detail
    assert broken.fix == f"{EDITOR} vault/01_Profile_Base/Applicant_Profile.json"
    (profile / "Job_Preferences.md").write_bytes(b"\xff\xfe not utf-8")
    undecodable = checks_for(get_settings())["job_preferences"]
    assert undecodable.level == "error"
    assert undecodable.fix is not None
    assert "chmod" not in undecodable.fix


def test_paths_in_fixes_are_quoted_and_never_show_the_user_name(
    outside_vault: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(HOME_VAR, str(tmp_path))  # the vault is now under "home"
    (outside_vault / "01_Profile_Base" / "Master_Resume.md").unlink(missing_ok=True)
    checks = checks_for(get_settings())
    resume = checks["master_resume"]
    assert resume.fix == (
        "cp -n \"$HOME\"/'elsewhere/My Vault $x/01_Profile_Base/Master_Resume.example.md' "
        "\"$HOME\"/'elsewhere/My Vault $x/01_Profile_Base/Master_Resume.md'"
    )
    assert (
        shlex.split(resume.fix)[-1]
        == "$HOME/elsewhere/My Vault $x/01_Profile_Base/Master_Resume.md"
    )
    assert str(tmp_path) not in resume.fix


@pytest.mark.v1x
def test_schedule_log_path_is_quoted(vault: Path, landed_home: Path) -> None:
    log = landed_home / "logs" / "daily it's" / "2026-12-19.log"
    state = schedule_state(
        installed=True,
        loaded=True,
        time="08:00",
        repo=str(landed_home),
        repo_matches=True,
        last_exit_code=1,
        last_log=str(log),
    )
    check = checks_for(get_settings(), schedule=lambda: state)["schedule"]
    assert check.fix == "tail -n 40 'logs/daily it'\"'\"'s/2026-12-19.log'"
    assert shlex.split(check.fix or "")[-1] == "logs/daily it's/2026-12-19.log"


def test_missing_vault_is_an_error_with_the_setup_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LANDED_VAULT_PATH", str(tmp_path / "nowhere"))
    reset_settings_cache()
    checks = checks_for(get_settings())
    assert checks["vault"].level == "error"
    assert checks["vault"].fix == (
        f"mkdir -p {shlex.quote(str(tmp_path / 'nowhere'))} && "
        f"cp -Rn vault_template/. {shlex.quote(str(tmp_path / 'nowhere'))}/"
    )
    assert "master_resume" not in checks
    # The same wording as every vault command (vault_io): what + why; the fix as a command.
    shown = doctor._display_path(tmp_path / "nowhere", project_root())
    assert checks["vault"].detail == f"vault 目录不存在：`{shown}`"
    # The hint says what the fix does (doctor's rule), not why the vault is missing.
    assert checks["vault"].hint == "按模板在 LANDED_VAULT_PATH 建好 vault，不覆盖已有内容"
    assert cell_len(checks["vault"].hint) <= doctor.HINT_MAX_CELLS
    with pytest.raises(VaultError) as caught:
        vault_io.scan_jobs(get_settings().paths)
    assert caught.value.what == vault_io.vault_missing_what(tmp_path / "nowhere")


def test_missing_folders_of_a_vault_elsewhere_are_only_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A vault outside the repository that lost some folders: the fix creates just those.
    Copying the template again would put back the example notes the user deleted."""
    vault = tmp_path / "my vault"
    shutil.copytree(TEMPLATE, vault)
    shutil.rmtree(vault / "04_Interviews")
    shutil.rmtree(vault / "05_Daily_Briefings")
    monkeypatch.setenv("LANDED_VAULT_PATH", str(vault))
    reset_settings_cache()
    check = checks_for(get_settings())["vault"]
    assert check.level == "warning"
    assert check.detail == "缺少目录：04_Interviews, 05_Daily_Briefings"
    assert check.fix == (
        f"mkdir -p {shlex.quote(str(vault / '04_Interviews'))} "
        f"{shlex.quote(str(vault / '05_Daily_Briefings'))}"
    )
    assert check.hint == "只建缺少的目录，不复制示例笔记"
    assert cell_len(check.hint or "") <= doctor.HINT_MAX_CELLS


def test_missing_repository_vault_uses_setup(
    landed_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LANDED_VAULT_PATH", str(landed_home / "vault"))
    reset_settings_cache()
    check = checks_for(get_settings())["vault"]
    assert check.fix == doctor.SETUP
    assert check.hint == "按模板建好 vault，不覆盖已有内容"  # no LANDED_VAULT_PATH to point at
    assert check.detail.startswith("vault 目录不存在：`")


def test_missing_vault_directories_are_listed(vault: Path) -> None:
    shutil.rmtree(vault / "04_Interviews")
    check = checks_for(get_settings())["vault"]
    assert check.level == "warning"
    assert "04_Interviews" in check.detail


# ── core ────────────────────────────────────────────────────────────────────────────────────


def test_core_failures_have_install_commands(vault: Path) -> None:
    checks = checks_for(
        get_settings(),
        which=lambda _name: None,
        has_module=lambda name: name not in {"httpx", "jobspy"},
        python_version=(3, 10, 4),
        platform_name="darwin",
    )
    assert checks["python"].level == "error"
    assert checks["uv"].fix == "brew install uv"
    assert checks["packages"].level == "error"
    assert "httpx" in checks["packages"].detail
    assert checks["packages"].fix == "uv sync --all-extras"
    assert checks["extras"].level == "warning"
    assert "scout" in checks["extras"].detail
    assert checks["claude"].level == "warning"
    assert checks["claude"].fix == "brew install --cask claude-code"


@pytest.mark.parametrize("platform", ["darwin", "win32", "linux"])
def test_install_fixes_use_a_package_manager_never_a_piped_script(
    vault: Path, platform: str
) -> None:
    """CLAUDE.md, SOC-safe habits: no `curl … | sh` / `iex` in any suggested command."""
    checks = checks_for(
        get_settings(), which=lambda _name: None, home_uv=lambda: None, platform_name=platform
    )
    assert checks["uv"].fix == doctor.install_command("uv", platform)
    assert checks["claude"].fix == doctor.install_command("claude", platform)
    for check in checks.values():
        fix = check.fix or ""
        assert "| sh" not in fix and "| bash" not in fix and "iex" not in fix, check.key
    if platform == "win32":
        assert checks["uv"].fix == "winget install --id astral-sh.uv -e"
        assert checks["weasyprint"].fix in {None, "uv run playwright install chromium"}


@pytest.mark.parametrize(
    "case",
    [
        (".local/bin", "/bin/zsh", "darwin", "~/.zshrc"),
        (".cargo/bin", "/bin/bash", "darwin", "~/.bash_profile"),
        (".local/bin", "/usr/bin/bash", "linux", "~/.bashrc"),
        (".local/bin", "", "darwin", "~/.zshrc"),
    ],
)
def test_uv_installed_but_not_on_path_gets_the_path_line(
    vault: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: tuple[str, str, str, str]
) -> None:
    """uv's installer put uv in the home folder, but this shell does not search it: the fix
    is the PATH line `setup.sh` prints, not a second install (a fake HOME, no real uv)."""
    folder, shell, platform, rc = case
    home = tmp_path / "fake_home"
    (home / folder).mkdir(parents=True)
    (home / folder / "uv").write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv(HOME_VAR, str(home))
    checks = checks_for(
        get_settings(),
        which=lambda name: None if name == "uv" else f"/usr/local/bin/{name}",
        home_uv=Probes().home_uv,  # the real probe, reading the fake HOME
        login_shell=lambda: shell,
        platform_name=platform,
    )
    uv = checks["uv"]
    assert uv.level == "error"
    assert uv.fix == f"echo 'export PATH=\"$HOME/{folder}:$PATH\"' >> {rc} && source {rc}"
    assert_copyable(uv.fix)
    assert f"$HOME/{folder}" in uv.detail and "PATH" in uv.detail
    assert uv.hint is not None and cell_len(uv.hint) <= doctor.HINT_MAX_CELLS
    script = (ROOT / "scripts" / "setup.sh").read_text(encoding="utf-8")
    assert "echo 'export PATH=\\\"${uv_hint}:\\$PATH\\\"' >> ~/.zshrc && source ~/.zshrc" in script


def test_uv_missing_from_a_fake_home_is_still_installed(
    vault: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(HOME_VAR, str(tmp_path / "empty_home"))
    checks = checks_for(
        get_settings(),
        which=lambda _name: None,
        home_uv=Probes().home_uv,
        platform_name="darwin",
    )
    assert checks["uv"].fix == "brew install uv"


# ── time zone ───────────────────────────────────────────────────────────────────────────────


def test_no_timezone_line_while_landed_timezone_is_the_default(vault: Path) -> None:
    checks = checks_for(get_settings(), system_zone=named("Asia/Shanghai"))
    assert "timezone" not in checks


def test_landed_timezone_in_env_file_that_differs_from_the_system_warns(
    vault: Path, landed_home: Path
) -> None:
    (landed_home / ".env").write_text("LANDED_TIMEZONE=Asia/Shanghai\n", encoding="utf-8")
    reset_settings_cache()
    check = checks_for(get_settings(), system_zone=named("America/New_York"))["timezone"]
    assert check.level == "warning" and check.group == "Automation" and check.name == "时区"
    assert (
        check.detail == "晨报日期按 LANDED_TIMEZONE（Asia/Shanghai），系统时区是 America/New_York"
    )
    # the exact line for .env, set to the system zone; never "delete it" (that only falls back
    # to a default zone, which hides the warning without fixing the dates)
    assert check.fix == f"{EDITOR} .env"
    assert check.hint == "改成 LANDED_TIMEZONE=America/New_York"
    assert "删" not in check.hint and "unset" not in check.hint


def test_the_timezone_hint_fits_for_the_longest_zone_name(vault: Path, landed_home: Path) -> None:
    (landed_home / ".env").write_text("LANDED_TIMEZONE=Asia/Shanghai\n", encoding="utf-8")
    reset_settings_cache()
    longest = max(zoneinfo.available_timezones(), key=len)
    check = checks_for(get_settings(), system_zone=named(longest))["timezone"]
    assert check.hint == f"改成 LANDED_TIMEZONE={longest}"
    assert cell_len(check.hint) <= doctor.HINT_MAX_CELLS


def test_landed_timezone_from_the_shell_gives_the_export_line(
    vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shell's export wins over .env, so the fix is the export with the system zone."""
    monkeypatch.setenv("LANDED_TIMEZONE", "Europe/Berlin")
    reset_settings_cache()
    check = checks_for(get_settings(), system_zone=named("America/Los_Angeles"))["timezone"]
    assert check.level == "warning"
    assert check.fix == "export LANDED_TIMEZONE=America/Los_Angeles"
    assert check.hint is not None and "删" not in check.hint and "unset" not in check.fix
    assert cell_len(check.hint) <= doctor.HINT_MAX_CELLS


@pytest.mark.parametrize("system", ["America/New_York", "US/Eastern"])
def test_landed_timezone_equal_to_the_system_zone_is_fine(
    vault: Path, monkeypatch: pytest.MonkeyPatch, system: str
) -> None:
    monkeypatch.setenv("LANDED_TIMEZONE", "America/New_York")
    reset_settings_cache()
    check = checks_for(get_settings(), system_zone=named(system))["timezone"]
    assert check.level == "success"


@pytest.fixture
def local_tz(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Callable[[str], None]]:
    """Set a fake ``TZ``, updating the C library too where supported.
    ``/etc/localtime`` and ``/etc/timezone`` are files under tmp that do not exist. conftest pins
    TZ, so it is set back afterwards."""
    monkeypatch.setattr(config, "LOCALTIME_LINK", tmp_path / "localtime")
    monkeypatch.setattr(config, "TIMEZONE_FILE", tmp_path / "timezone")

    def use(value: str) -> None:
        monkeypatch.setenv("TZ", value)
        if hasattr(time, "tzset"):
            time.tzset()
        reset_settings_cache()

    yield use
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    if hasattr(time, "tzset"):
        time.tzset()


@pytest.mark.parametrize(
    ("tz", "said", "example"),
    [
        pytest.param("IST-5:30", "UTC+05:30", "Asia/Kolkata", id="half-hour offset (India)"),
        pytest.param(
            "PST8PDT,M3.2.0,M11.1.0",
            "夏令时",
            "America/Los_Angeles",
            id="POSIX rule with daylight saving",
        ),
        pytest.param("", "没有找到本机时区的名字", "America/Los_Angeles", id="no zone name"),
    ],
)
def test_an_inexact_system_zone_asks_for_landed_timezone(
    vault: Path, local_tz: Callable[[str], None], tz: str, said: str, example: str
) -> None:
    """LANDED_TIMEZONE unset and only a whole-hour stand-in known: ! with the cause from the
    zone's note (its 「在 .env 里设置…」 half would repeat the fix), and the .env line to add.
    Docs pass (s10): the hint's example zone is the note's (a half-hour one for a half-hour
    offset: Asia/Kolkata), never a different one."""
    local_tz(tz)
    zone = config.detect_system_timezone()
    assert not zone.exact and zone.note is not None
    check = checks_for(get_settings(), system_zone=Probes().system_zone)["timezone"]
    assert check.level == "warning" and check.group == "Automation" and check.name == "时区"
    assert zone.note.startswith(check.detail + "；") and said in check.detail
    assert "LANDED_TIMEZONE" not in check.detail and "Etc/" not in check.detail
    assert check.fix == f"{EDITOR} .env"
    assert check.hint == f"加一行 LANDED_TIMEZONE={example}，换成你的时区"
    assert f"`LANDED_TIMEZONE={example}`" in zone.note
    assert cell_len(check.hint) <= doctor.HINT_MAX_CELLS


@pytest.mark.parametrize("columns", [60, 80])
def test_the_inexact_time_zone_row_stays_short(
    vault: Path,
    local_tz: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    columns: int,
) -> None:
    """`TZ=IST-5:30`: the row says the stand-in as UTC+06:00 (Etc/GMT-6 reads as UTC−6) and, in
    the full doctor layout, detail + fix + hint take 4 lines at 80 columns (6 at 60)."""
    from landed_agent import cli_ops

    local_tz("IST-5:30")
    checks = checks_for(get_settings(), system_zone=Probes().system_zone)
    assert checks["timezone"].detail == (
        "本机时区（UTC+05:30）不是整小时，暂按 UTC+06:00 计算，「今天」在午夜前后可能差 30 分钟"
    )
    monkeypatch.setenv("COLUMNS", str(columns))
    monkeypatch.setenv("NO_COLOR", "1")
    cli_ops._print_checks(list(checks.values()), doctor.summarize(list(checks.values())))
    out = capsys.readouterr().out.splitlines()
    first = next(n for n, line in enumerate(out) if line.startswith("  ! 时区"))
    row = [out[first]]
    for line in out[first + 1 :]:  # continuation, fix and hint lines are indented 6+
        if not line.startswith(" " * 6):
            break
        row.append(line)
    assert len(row) <= (6 if columns == 60 else 4), row
    assert all(cell_len(line) <= columns for line in row), row


@pytest.mark.parametrize("tz", ["Asia/Kolkata", ":Europe/Paris", "CST-8"])
def test_an_exact_system_zone_gives_no_timezone_line(
    vault: Path, local_tz: Callable[[str], None], tz: str
) -> None:
    """A zone name, or a POSIX rule with a fixed whole-hour offset: the default is right."""
    local_tz(tz)
    assert "timezone" not in checks_for(get_settings(), system_zone=Probes().system_zone)


def test_landed_timezone_set_while_the_system_zone_is_inexact_gives_no_line(
    vault: Path, monkeypatch: pytest.MonkeyPatch, local_tz: Callable[[str], None]
) -> None:
    """The setting is what makes the dates right; a whole-hour stand-in is nothing to compare."""
    local_tz("IST-5:30")
    monkeypatch.setenv("LANDED_TIMEZONE", "Asia/Kolkata")
    reset_settings_cache()
    assert "timezone" not in checks_for(get_settings(), system_zone=Probes().system_zone)


def test_windows_confirms_explicit_timezone_when_only_the_offset_is_known(vault: Path) -> None:
    zone = SystemZone("Etc/GMT+5", "offset", exact=False, note=None)
    settings = get_settings(landed_timezone="America/New_York")
    checks = checks_for(settings, platform_name="win32", system_zone=lambda: zone)
    assert checks["timezone"].level == "success"
    assert checks["timezone"].detail == "America/New_York（已设置）"
    for platform in ("darwin", "linux"):
        other = checks_for(settings, platform_name=platform, system_zone=lambda: zone)
        assert "timezone" not in other


def test_system_zone_probe_reads_tz(
    monkeypatch: pytest.MonkeyPatch, local_tz: Callable[[str], None]
) -> None:
    local_tz(":Europe/Paris")
    assert doctor.Probes().system_zone() == ("Europe/Paris", "TZ", True, None)


@pytest.mark.v1x
def test_programs_the_scheduled_run_cannot_find_are_warnings(vault: Path) -> None:
    checks = checks_for(get_settings(), daily_which=lambda name: None if name == "claude" else "/x")
    claude = checks["claude"]
    assert claude.level == "warning"
    assert "定时晨报" in claude.detail
    assert claude.fix is not None
    assert_copyable(claude.fix)
    assert "ln -sf" in claude.fix
    assert checks["uv"].level == "success"


def test_daily_path_is_launchd_minimum_plus_run_daily_dirs() -> None:
    from landed_agent.scheduler import DAILY_PATH

    script = (ROOT / "scripts" / "run_daily.sh").read_text(encoding="utf-8")
    paths = [Path(entry).as_posix() for entry in DAILY_PATH.split(os.pathsep)]
    assert paths[:4] == ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    for directory in ("/.local/bin", "/opt/homebrew/bin", "/usr/local/bin"):
        assert any(path.endswith(directory) for path in paths[4:])
        assert directory in script


# ── credentials ─────────────────────────────────────────────────────────────────────────────


def test_env_keys_are_reported_as_set_never_by_value(
    vault: Path, landed_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fill_profile(vault)
    (landed_home / ".env").write_text(
        f"OPENAI_API_KEY={OPENAI_KEY}\nSLACK_WEBHOOK_URL={SLACK_URL}\n"
        "NOTIFY_CHANNELS=macos,slack\nTAVILY_API_KEY=tvly-" + "w" * 30 + "\n",
        encoding="utf-8",
    )
    reset_settings_cache()
    result = run_checks(get_settings(), probes=probes(), today=TODAY, root=ROOT)
    checks = {check.key: check for check in result}
    assert checks["env"].level == "success"
    assert checks["openai"].level == "success"
    assert checks["search"].detail == "TAVILY_API_KEY 已设置"
    assert checks["notify.slack"].level == "success"
    dumped = json.dumps([check.model_dump() for check in result], ensure_ascii=False)
    for secret in (OPENAI_KEY, SLACK_URL, "tvly-" + "w" * 30, "q" * 8, "z" * 8):
        assert secret not in dumped


def test_missing_env_file_and_optional_keys(vault: Path) -> None:
    checks = checks_for(get_settings())
    assert checks["env"].level == "warning"
    assert checks["env"].fix == "cp -n .env.example .env && chmod 600 .env"
    assert (checks["openai"].level, checks["openai"].ok) == ("info", True)
    assert checks["openai"].fix == f"{EDITOR} .env"
    assert "platform.openai.com/api-keys" in (checks["openai"].hint or "")
    assert checks["search"].level == "warning"
    assert "不会搜索网上的面经" in checks["search"].detail


def test_notification_channels_need_their_settings(vault: Path) -> None:
    settings = get_settings(notify_channels=["macos", "slack", "telegram", "wechat"])
    checks = checks_for(settings)
    assert checks["notify.macos"].level == "success"
    assert checks["notify.macos"].name == "通知 macOS"
    slack = checks["notify.slack"]
    assert slack.level == "error"
    assert slack.fix == f"{EDITOR} .env"
    assert slack.hint is not None
    assert "Incoming Webhooks" in slack.hint  # where to get the URL
    assert "SLACK_WEBHOOK_URL" in slack.hint
    assert "`" not in slack.hint  # the hint is prose, the command is the fix
    assert "TELEGRAM_BOT_TOKEN" in checks["notify.telegram"].detail
    assert checks["notify.wechat"].level == "error"
    empty = checks_for(get_settings(notify_channels=[]))
    assert empty["notify"].level == "info"
    linux = checks_for(get_settings(notify_channels=["macos"]), platform_name="linux")
    assert linux["notify.macos"].level == "error"


def test_windows_disabled_notifications_suggest_a_supported_channel(vault: Path) -> None:
    check = checks_for(get_settings(notify_channels=[]), platform_name="win32")["notify"]
    assert check.level == "info"
    assert check.hint is not None
    assert "NOTIFY_CHANNELS=slack" in check.hint
    assert "macos" not in check.hint


def test_an_http_webhook_is_not_a_pass(vault: Path) -> None:
    insecure = "http://hooks.slack.com/services/" + "T" * 9 + "/" + "B" * 9 + "/" + "z" * 24
    check = checks_for(get_settings(notify_channels=["slack"], slack_webhook_url=insecure))[
        "notify.slack"
    ]
    assert check.level == "error"
    assert "https://" in check.detail
    assert insecure not in check.model_dump_json()


def test_notify_channels_none_reaches_the_info_check(vault: Path, landed_home: Path) -> None:
    (landed_home / ".env").write_text("NOTIFY_CHANNELS=none\n", encoding="utf-8")
    reset_settings_cache()
    check = checks_for(get_settings())["notify"]
    assert (check.level, check.ok) == ("info", True)
    assert "通知已关闭" in check.detail


@pytest.mark.parametrize(
    ("spent", "level"), [(0.42, "success"), (1.7, "warning"), (2.5, "warning")]
)
def test_llm_budget_uses_the_ledger(vault: Path, spent: float, level: str) -> None:
    settings = get_settings()
    UsageLedger(settings.db_path).record(
        model="gpt-6-luna",
        purpose="scout.score",
        prompt_tokens=10,
        completion_tokens=10,
        cost_usd=spent,
        day=TODAY,
    )
    check = checks_for(settings)["budget"]
    assert check.level == level
    assert check.detail.startswith(f"今天 ${spent:,.2f} / 上限 $2.00")


def test_budget_never_creates_the_database(vault: Path) -> None:
    settings = get_settings()
    check = checks_for(settings)["budget"]
    assert check.level == "success"
    assert not settings.db_path.exists()


def test_a_broken_database_is_an_error_check_not_an_exception(vault: Path) -> None:
    settings = get_settings()
    settings.db_path.write_bytes(b"this is not sqlite" * 100)
    check = checks_for(settings)["budget"]
    assert check.level == "error"
    assert check.fix is not None
    assert check.fix.startswith("sqlite3 landed.db ")
    assert_copyable(check.fix)


def _files(directory: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(directory.iterdir()) if path.is_file()}


@pytest.mark.parametrize("content", [b"", None])
def test_doctor_never_writes_the_usage_database(vault: Path, content: bytes | None) -> None:
    """A 0-byte file stays 0 bytes (no migration); a real one stays byte-identical."""
    settings = get_settings()
    if content is None:
        UsageLedger(settings.db_path).record(
            model="gpt-6-luna",
            purpose="scout.score",
            prompt_tokens=1,
            completion_tokens=1,
            cost_usd=0.5,
            day=TODAY,
        )
    else:
        settings.db_path.write_bytes(content)
    before = _files(settings.db_path.parent)
    check = checks_for(settings)["budget"]
    assert check.level == "success"
    assert check.detail.startswith("今天 $0.50" if content is None else "今天 $0.00")
    assert _files(settings.db_path.parent) == before  # no -wal / -shm, nothing migrated


def test_doctor_reads_through_an_open_write_ahead_log(vault: Path) -> None:
    settings = get_settings()
    ledger = UsageLedger(settings.db_path)
    ledger.record(
        model="m", purpose="p", prompt_tokens=1, completion_tokens=1, cost_usd=0.25, day=TODAY
    )
    with sqlite3.connect(settings.db_path) as writer:  # keeps the -wal file while open
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute(
            "INSERT INTO llm_usage (ts, day, model, purpose, cost_usd) VALUES (?, ?, ?, ?, ?)",
            ("t", TODAY.isoformat(), "m", "p", 1.0),
        )
        writer.commit()
        assert settings.db_path.with_name(settings.db_path.name + "-wal").exists()
        assert checks_for(settings)["budget"].detail.startswith("今天 $1.25")


def test_a_database_path_that_is_not_a_file_is_an_error(vault: Path) -> None:
    settings = get_settings()
    settings.db_path.mkdir()
    check = checks_for(settings)["budget"]
    assert check.level == "error"
    assert "不是普通文件" in check.detail
    assert check.fix == "ls -ld landed.db"


def test_hints_fit_on_one_line_and_hold_no_command(
    vault: Path, landed_home: Path, outside_vault: Path
) -> None:
    """Every hint is ≤ 56 cells (one line after ``修复：`` at 80 columns) and is prose."""
    (vault / "01_Profile_Base" / "Master_Resume.md").unlink(missing_ok=True)
    (vault / "01_Profile_Base" / "Applicant_Profile.json").write_text("{", encoding="utf-8")
    settings = get_settings(
        landed_vault_path=vault,
        notify_channels=["macos", "slack", "feishu", "discord", "telegram", "wechat"],
        llm_daily_budget_usd=0,
    )
    hints: list[str] = []
    states = [
        schedule_state(installed=True, loaded=False, time="07:00", repo="/repo"),
        schedule_state(installed=True, loaded=True, time="07:00", repo="/x", repo_matches=False),
        schedule_state(
            installed=True,
            loaded=True,
            time="07:00",
            repo="/repo",
            repo_matches=True,
            last_exit_code=124,
            last_run_at=datetime(2026, 12, 19, 7, 1),
        ),
        schedule_state(
            installed=True,
            loaded=True,
            time="07:00",
            repo="/repo",
            repo_matches=True,
            last_skipped="previous run has held the lock for more than 1875s",
        ),
        schedule_state(installed=True, loaded=True, problem="配置文件被改过"),
    ]
    for state in states:
        result = run_checks(
            settings,
            probes=probes(
                schedule=lambda state=state: state,
                which=lambda _name: None,
                renderers=lambda: [],
            ),
            today=TODAY,
        )
        hints += [check.hint for check in result if check.hint]
    for platform in ("linux", "darwin"):
        result = run_checks(
            get_settings(landed_vault_path=vault, notify_channels=[]),
            probes=probes(platform_name=platform, daily_which=lambda _name: None),
            today=TODAY,
        )
        hints += [check.hint for check in result if check.hint]
    outside = get_settings(landed_vault_path=outside_vault)
    hints += [
        check.hint for check in run_checks(outside, probes=probes(), today=TODAY) if check.hint
    ]
    assert len(set(hints)) >= 15
    for hint in hints:
        assert cell_len(hint) <= doctor.HINT_MAX_CELLS, hint
        assert "`" not in hint, hint


def test_python3_for_the_guard_hook(vault: Path) -> None:
    settings = get_settings()
    ok = checks_for(settings)["python3"]
    assert (ok.level, ok.group) == ("success", "Automation")
    stub = checks_for(
        settings,
        which=lambda name: f"/usr/bin/{name}",
        daily_which=lambda name: f"/usr/bin/{name}",
        developer_tools=lambda: False,
    )["python3"]
    assert stub.level == "error"
    assert stub.fix == "xcode-select --install"
    with_tools = checks_for(
        settings,
        which=lambda name: f"/usr/bin/{name}",
        daily_which=lambda name: f"/usr/bin/{name}",
        developer_tools=lambda: True,
    )["python3"]
    assert with_tools.level == "success"
    missing = checks_for(settings, which=lambda _name: None)["python3"]
    assert missing.level == "error"
    assert "guard hook" in missing.detail


def test_gmail_token_scope_is_checked(vault: Path, landed_home: Path) -> None:
    never = checks_for(get_settings())["gmail"]
    assert (never.level, never.ok) == ("info", True)  # optional: never set up is not broken
    assert never.fix == "uv run landed setup gmail"
    assert never.hint == "需要同步 Gmail 时再设置（只读授权）"  # the command is on 启用：
    write_token(landed_home, [READONLY])
    ok = checks_for(get_settings())["gmail"]
    assert (ok.level, ok.detail) == ("success", "已授权（只读 gmail.readonly）")
    write_token(landed_home, [READONLY, "https://www.googleapis.com/auth/gmail.modify"])
    wide = checks_for(get_settings())["gmail"]
    assert wide.level == "error"
    assert wide.fix == "uv run landed setup gmail --force"


def test_gmail_set_up_but_broken_stays_an_error(vault: Path, landed_home: Path) -> None:
    """Only "never set up" is optional: a token or credentials file that exists must work."""
    (landed_home / "token.json").write_text("{not json", encoding="utf-8")
    (landed_home / "token.json").chmod(0o600)
    bad_token = checks_for(get_settings())["gmail"]
    assert bad_token.level == "error"
    assert bad_token.fix == "uv run landed setup gmail --force"
    (landed_home / "token.json").unlink()
    expired = {
        "token": "fake-access-token",
        "client_id": "landed-test.apps.googleusercontent.com",
        "client_secret": "fake-" + "client-secret",
        "scopes": [READONLY],
        "expiry": "2020-01-01T00:00:00Z",
    }
    (landed_home / "token.json").write_text(json.dumps(expired), encoding="utf-8")
    (landed_home / "token.json").chmod(0o600)
    assert checks_for(get_settings())["gmail"].level == "error"  # expired, no refresh token
    (landed_home / "token.json").unlink()
    (landed_home / "credentials.json").write_text('{"web": {}}', encoding="utf-8")
    assert checks_for(get_settings())["gmail"].level == "error"  # a Web client, not Desktop


def test_fresh_install_without_gmail_is_healthy(vault: Path, landed_home: Path) -> None:
    """A fresh setup.sh install (example profile, .env, no Gmail) exits 0: nothing is ✗."""
    shutil.copy2(landed_home / ".env.example", landed_home / ".env")
    reset_settings_cache()
    result = run_checks(get_settings(), probes=probes(), today=TODAY, root=project_root())
    summary = summarize(result)
    assert [c.key for c in result if c.level == "error"] == []
    assert summary["healthy"] is True
    assert {c.key: c.level for c in result}["gmail"] == "info"


# ── browser ─────────────────────────────────────────────────────────────────────────────────


def test_browser_checks_in_v1_0_never_probe_the_chrome_port(vault: Path) -> None:
    ports: list[int] = []

    def listening(port: int) -> bool:
        ports.append(port)
        return True

    checks = checks_for(get_settings(), cdp_listening=listening, renderers=lambda: [])
    assert ports == []  # /apply is v1.x: no debugging-port check
    assert "chrome_cdp" not in checks
    assert checks["chromium"].fix == "uv run playwright install chromium"
    assert checks["chromium"].detail == "Playwright Chromium 未安装（简历 PDF 备用渲染器）"
    assert checks["weasyprint"].level == "warning"  # no renderer at all
    fallback = checks_for(get_settings(), renderers=lambda: ["chromium"])
    assert fallback["weasyprint"].level == "info"


@pytest.mark.v1x
def test_browser_checks(vault: Path) -> None:
    settings = get_settings(chrome_cdp_port=9333)
    ports: list[int] = []

    def listening(port: int) -> bool:
        ports.append(port)
        return True

    checks = checks_for(settings, cdp_listening=listening, renderers=lambda: [])
    assert ports == [9333]
    assert checks["chrome_cdp"].detail == "已打开（端口 9333）"
    assert checks["chromium"].fix == "uv run playwright install chromium"
    assert checks["weasyprint"].level == "warning"  # no renderer at all
    fallback = checks_for(settings, renderers=lambda: ["chromium"])
    assert fallback["weasyprint"].level == "info"
    assert fallback["chrome_cdp"].level == "info"
    assert fallback["chrome_cdp"].detail == "求职 Chrome 没有打开（只有 /apply 需要）"
    assert fallback["chrome_cdp"].fix == "uv run landed chrome launch"  # as `chrome status` says


@pytest.mark.v1x
def test_default_cdp_probe_only_dials_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    dialed: list[Any] = []

    def fake_connect(address: Any, timeout: float = 0) -> Any:
        dialed.append((address, timeout))
        raise ConnectionRefusedError

    monkeypatch.setattr(socket, "create_connection", fake_connect)
    assert doctor.Probes().cdp_listening(9222) is False
    [((host, port), timeout)] = dialed
    assert ipaddress.ip_address(host).is_loopback  # never a name, never another machine
    assert (port, timeout) == (9222, doctor.CDP_TIMEOUT_S)


# ── automation ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.v1x
def test_schedule_states(vault: Path) -> None:
    settings = get_settings()
    assert checks_for(settings)["schedule"].level == "info"
    loaded = schedule_state(
        installed=True,
        loaded=True,
        time="07:30",
        repo="/repo",
        repo_matches=True,
        last_run_at=datetime(2026, 12, 19, 7, 31),
        last_exit_code=0,
    )
    ok = checks_for(settings, schedule=lambda: loaded)["schedule"]
    assert (ok.level, ok.detail) == (
        "success",
        "每天 07:30（只读，不会投递） · 上次 2026-12-19 07:31 成功",
    )
    unloaded = checks_for(settings, schedule=lambda: replace_state(loaded, loaded=False))[
        "schedule"
    ]
    assert unloaded.level == "warning"
    assert "到点不会运行" in unloaded.detail
    assert "launchd" not in unloaded.detail
    assert unloaded.fix == "uv run landed schedule install --time 07:30"
    moved = checks_for(settings, schedule=lambda: replace_state(loaded, repo_matches=False))
    assert "另一个目录" in moved["schedule"].detail
    failed = checks_for(
        settings, schedule=lambda: replace_state(loaded, last_exit_code=124, last_log="/l.log")
    )["schedule"]
    assert failed.level == "warning"
    assert failed.detail == "每天 07:30 · 2026-12-19 07:31 的运行失败（超时）"
    assert "退出码" not in failed.detail
    assert failed.fix == "tail -n 40 /l.log"
    skipped = checks_for(
        settings,
        schedule=lambda: replace_state(
            loaded,
            last_exit_code=None,
            last_skipped="another run is in progress",
            last_log="/l.log",
        ),
    )["schedule"]
    assert skipped.level == "warning"
    assert skipped.detail == "每天 07:30 · 2026-12-19 07:31 的运行被跳过：另一次运行还没结束"
    assert skipped.fix == "tail -n 40 /l.log"
    stuck = checks_for(
        settings,
        schedule=lambda: replace_state(
            loaded, last_exit_code=None, last_skipped="previous run has held the lock for 9999s"
        ),
    )["schedule"]
    assert (stuck.level, "卡住" in stuck.detail) == ("warning", True)
    tampered = checks_for(
        settings, schedule=lambda: replace_state(loaded, problem="配置文件被改过")
    )
    assert tampered["schedule"].level == "warning"
    linux = checks_for(settings, platform_name="linux")["schedule"]
    assert linux.level == "info"
    assert linux.fix is not None
    assert "crontab" in linux.fix


def replace_state(state: ScheduleStatus, **changes: Any) -> ScheduleStatus:
    return state.model_copy(update=changes)


def test_windows_repairs_only_missing_vault_content(landed_home: Path) -> None:
    root = landed_home / "Tester's Vault"
    settings = get_settings(landed_vault_path=root)
    missing = checks_for(settings, platform_name="win32")
    assert missing["vault"].fix == (
        "if (-not (Test-Path -LiteralPath 'Tester''s Vault')) { "
        "robocopy vault_template 'Tester''s Vault' /E /XC /XN /XO }"
    )
    assert missing["env"].fix == (
        "if (-not (Test-Path -LiteralPath '.env')) { "
        "Copy-Item -LiteralPath '.env.example' -Destination '.env' }"
    )
    assert not root.exists()
    root.mkdir()
    partial = checks_for(settings, platform_name="win32")
    repair = partial["vault"].fix
    assert repair and repair.startswith("New-Item -ItemType Directory -Path ")
    assert "'Tester''s Vault/02_Jobs'" in repair and "robocopy" not in repair
    profile = partial["master_resume"].fix
    assert profile and "Copy-Item -LiteralPath" in profile
    assert "-Destination 'Tester''s Vault/01_Profile_Base/Master_Resume.md'" in profile
    assert not any(root.iterdir())


def test_windows_missing_mcp_suggests_a_non_overwriting_powershell_copy(vault: Path) -> None:
    check = checks_for(get_settings(), platform_name="win32")["mcp"]
    assert check.level == "info"
    assert check.fix == "if (-not (Test-Path .mcp.json)) { Copy-Item .mcp.json.example .mcp.json }"
    assert check.hint is not None
    assert "${TAVILY_API_KEY}" in check.hint
    assert "export" not in check.hint


def test_mcp_config(vault: Path, tmp_path: Path) -> None:
    settings = get_settings()
    root = tmp_path / "project"
    root.mkdir()

    def mcp() -> Check:
        result = run_checks(settings, probes=probes(), today=TODAY, root=root)
        return next(check for check in result if check.key == "mcp")

    missing = mcp()
    assert missing.level == "info"
    assert missing.fix == "cp -n .mcp.json.example .mcp.json"
    assert "别写密钥" in (missing.hint or "")
    assert "${TAVILY_API_KEY}" in (missing.hint or "")
    # The shipped example references ${VAR}: no key in the file, nothing to replace.
    shutil.copy2(ROOT / ".mcp.json.example", root / ".mcp.json")
    example = mcp()
    assert (example.level, example.detail) == ("success", ".mcp.json：exa, tavily")
    placeholder = {"mcpServers": {"exa": {"env": {"EXA_API_KEY": "<your-exa-key>"}}}}
    (root / ".mcp.json").write_text(json.dumps(placeholder), encoding="utf-8")
    assert mcp().level == "warning"
    secret = "tvly-" + "k" * 30
    config = {"mcpServers": {"tavily": {"command": "npx", "env": {"TAVILY_API_KEY": secret}}}}
    (root / ".mcp.json").write_text(json.dumps(config), encoding="utf-8")
    literal = mcp()
    assert literal.level == "warning"
    assert "tavily" in literal.detail
    assert literal.fix == f"{EDITOR} .mcp.json"
    assert secret not in literal.model_dump_json()
    header = {
        "mcpServers": {
            "api": {"url": "https://x", "headers": {"Authorization": "Bearer ${API_KEY}"}}
        }
    }
    (root / ".mcp.json").write_text(json.dumps(header), encoding="utf-8")
    assert mcp().level == "success"
    key = "e" * 24
    for server in (
        {"command": "npx", "args": ["-y", "exa-mcp", f"--exa-api-key={key}"]},
        {"command": "npx", "args": ["-y", "exa-mcp", "--api-key", key]},
        {"command": "npx", "args": ["mcp-remote", f"https://mcp.exa.example/mcp?exaApiKey={key}"]},
        {"url": f"https://mcp.exa.example/mcp?exaApiKey={key}"},
        {"url": f"https://user:{key}@mcp.exa.example/mcp"},
    ):
        (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"exa": server}}), "utf-8")
        found = mcp()
        assert (found.level, found.detail) == ("warning", "密钥直接写在了 .mcp.json 里：exa"), (
            server
        )
        assert key not in found.model_dump_json()
    for server in (
        {"command": "npx", "args": ["-y", "exa-mcp", "--api-key", "${EXA_API_KEY}"]},
        {"url": "https://mcp.exa.example/mcp?exaApiKey=${EXA_API_KEY}"},
        {"command": "npx", "args": ["-y", "tavily-mcp@0.2.1", "--verbose"]},
    ):
        (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"exa": server}}), "utf-8")
        assert mcp().level == "success", server
    (root / ".mcp.json").write_text("{nope", encoding="utf-8")
    assert mcp().level == "warning"


def test_the_shipped_mcp_example_holds_no_key_and_no_placeholder() -> None:
    text = (ROOT / ".mcp.json.example").read_text(encoding="utf-8")
    data = json.loads(text)
    assert "<your-" not in text
    for server in data["mcpServers"].values():
        for value in server.get("env", {}).values():
            assert value.startswith("${") and value.endswith("}")


# ── summary ─────────────────────────────────────────────────────────────────────────────────


def test_summarize_counts_and_points_at_the_first_error(vault: Path) -> None:
    result = run_checks(
        get_settings(),
        probes=probes(which=lambda _n: None, platform_name="darwin"),
        today=TODAY,
        root=project_root(),
    )
    summary = summarize(result)
    assert summary["errors"] >= 1
    assert summary["healthy"] is False
    assert summary["next_check"] == "uv"
    assert summary["next_fix"] == "brew install uv"
    assert summary["optional"] >= 1  # OpenAI, Chrome… are optional, not "passed"
    total = summary["passed"] + summary["optional"] + summary["warnings"] + summary["errors"]
    assert total == len(result)
    healthy = summarize([check for check in result if check.level != "error"])
    assert healthy["healthy"] is True
