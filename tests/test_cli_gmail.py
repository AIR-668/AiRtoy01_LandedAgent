"""`landed setup gmail` and `landed gmail …` end to end on a copy of the example vault (offline)."""

from __future__ import annotations

import json
import os
import shlex
import shutil
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import typer
from typer.testing import CliRunner, Result

from landed_agent import cli_gmail, vault_io
from landed_agent.cli import LandedGroup, main
from landed_agent.config import get_settings, reset_settings_cache
from landed_agent.dedup_store import DedupStore
from landed_agent.errors import ExternalServiceError, MissingCredentialError
from landed_agent.gmail_client import load_messages

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "vault_template"
FIXTURE = ROOT / "tests" / "fixtures" / "gmail" / "messages.json"
ENV = {"COLUMNS": "200", "NO_COLOR": "1"}
READONLY = "https://www.googleapis.com/auth/gmail.readonly"
WOODGROVE = "woodgrove-bank-senior-software-engineer-core-banking-20261215"
FABRIKAM = "fabrikam-ai-senior-software-engineer-ml-platform-20261208"
GLOBEX = "globex-logistics-backend-engineer-routing-platform-20261211"
LITWARE = "litware-cloud-software-engineer-ii-storage-services-20261219"


def litware_at_screen() -> None:
    """A job past Applied, so the Litware confirmation is a refused change (the blocked line):
    Discovered → Applied itself is legal (the user applied with a résumé of their own)."""
    vault_io.update_job(get_settings().paths, LITWARE, status="Screen")


def make_app() -> typer.Typer:
    root = typer.Typer(cls=LandedGroup, no_args_is_help=True, add_completion=False)
    root.callback()(main)
    root.add_typer(cli_gmail.setup_app, name="setup")
    root.add_typer(cli_gmail.gmail_app, name="gmail")
    return root


APP = make_app()


def run(*args: str, env: dict[str, str] | None = None) -> Result:
    return CliRunner().invoke(APP, list(args), env={**ENV, **(env or {})})


def run_json(*args: str, env: dict[str, str] | None = None) -> tuple[Result, dict[str, Any]]:
    result = run("--json", *args, env=env)
    return result, json.loads(result.stdout)


@pytest.fixture(autouse=True)
def _env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shutil.copytree(TEMPLATE, tmp_path / "vault")
    monkeypatch.setenv("LANDED_VAULT_PATH", str(tmp_path / "vault"))
    monkeypatch.setenv("LANDED_DB_PATH", str(tmp_path / "landed.db"))
    monkeypatch.delenv("LANDED_HEADLESS", raising=False)
    monkeypatch.setattr(cli_gmail, "config_today", lambda _settings=None: date(2026, 12, 19))
    monkeypatch.setattr(cli_gmail, "get_reader", lambda _settings: FakeProfileReader())
    reset_settings_cache()


class FakeProfileReader:
    """Stands in for ``get_reader``: only the read-only profile lookup, never the network."""

    def __init__(self, address: str = "chloe.lee@example.com", error: bool = False) -> None:
        self.address, self.error = address, error

    def account_email(self) -> str:
        if self.error:
            raise MissingCredentialError("Gmail 授权已失效。", why="测试", fix="重新授权")
        return self.address


def token_info(**overrides: Any) -> dict[str, Any]:
    info: dict[str, Any] = {
        "token": "fake-access-token",
        "refresh_token": "fake-refresh-token",
        "token_uri": "https://oauth2.googleapis.com/token",
        "client_id": "landed-test.apps.googleusercontent.com",
        "client_secret": "fake-" + "client-secret",
        "scopes": [READONLY],
        "expiry": "2099-01-01T00:00:00Z",
    }
    info.update(overrides)
    return info


def write_token(home: Path, mode: int = 0o600, **overrides: Any) -> Path:
    path = home / "token.json"
    path.write_text(json.dumps(token_info(**overrides)), encoding="utf-8")
    path.chmod(mode)
    return path


def write_client(home: Path) -> Path:
    path = home / "credentials.json"
    body = {
        "installed": {
            "client_id": "landed-test.apps.googleusercontent.com",
            "client_secret": "fake-" + "client-secret",
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


# ── setup gmail ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("value", ["1", "true", "yes"])
def test_setup_is_refused_when_headless(landed_home: Path, value: str) -> None:
    """Any truthy LANDED_HEADLESS counts, the same fail-safe rule as the guard hook."""
    write_client(landed_home)
    result, data = run_json("setup", "gmail", env={"LANDED_HEADLESS": value})
    assert result.exit_code == 5
    assert data["ok"] is False
    assert data["error"]["code"] == "headless_not_allowed"
    assert "`landed setup gmail`" in data["error"]["fix"]
    assert not (landed_home / "token.json").exists()


def test_setup_without_client_file_explains_the_steps(landed_home: Path) -> None:
    result = run("setup", "gmail")
    assert result.exit_code == 1
    out = result.stdout + result.stderr
    for step in ("1.", "2.", "3.", "4.", "5."):
        assert step in out
    assert "Gmail API" in out
    assert "gmail.readonly" in out
    assert "Desktop" in out
    assert "credentials.json" in out
    _, data = run_json("setup", "gmail")
    assert data["error"]["code"] == "missing_credential"
    assert "landed setup gmail" in data["error"]["fix"]


def test_setup_with_a_client_file_only_shows_the_authorisation_step(
    landed_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_client(landed_home)
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: landed_home.parent))
    monkeypatch.setattr(cli_gmail, "authorize", lambda *_a, **_k: write_token(landed_home))
    out = run("setup", "gmail", "--no-browser").stdout
    assert "Gmail API" not in out and "2." not in out
    assert "1." in out and "授权" in out
    assert "~/landed_home/credentials.json" in out
    assert "credentials.json 和 token.json 只留在本机：不要发给任何人、上传网盘或提交 Git" in out
    assert "按 Ctrl+C 取消；在授权页点「取消」不会授予任何权限" in out
    assert "等待你在浏览器中完成授权" in out
    assert "~/landed_home/token.json" in out
    assert all(not line.endswith(" ") for line in out.splitlines() if "下一步" in line)


def test_short_path_outside_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path / "elsewhere"))
    assert cli_gmail._short_path(tmp_path / "x.json") == str(tmp_path / "x.json")


def test_setup_runs_the_flow_and_saves_the_token(
    landed_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_client(landed_home)
    seen: dict[str, Any] = {}

    def fake_authorize(credentials: Path, token: Path, *, open_browser: bool) -> None:
        print("Please visit https://accounts.google.com/o/oauth2/auth?x=1")  # library chatter
        seen.update(credentials=credentials, token=token, open_browser=open_browser)
        write_token(landed_home)

    monkeypatch.setattr(cli_gmail, "authorize", fake_authorize)
    result, data = run_json("setup", "gmail", "--no-browser")
    assert result.exit_code == 0, result.stdout
    assert data == {
        "ok": True,
        "authorized": True,
        "already_authorized": False,
        "token_path": str(landed_home / "token.json"),
        "scopes": [READONLY],
        "account": "ch…ee@example.com",
        "account_error": None,
    }
    assert seen["open_browser"] is False
    assert seen["credentials"] == landed_home / "credentials.json"
    human = run("setup", "gmail", "--force")
    assert human.exit_code == 0
    assert "只读授权完成" in human.stdout
    assert "ch…ee@example.com" in human.stdout
    assert "chloe.lee" not in human.stdout
    assert "请确认这是你的求职邮箱" in human.stdout


def test_setup_still_succeeds_when_the_account_cannot_be_read(
    landed_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_client(landed_home)
    monkeypatch.setattr(cli_gmail, "authorize", lambda *_a, **_k: write_token(landed_home))
    monkeypatch.setattr(cli_gmail, "get_reader", lambda _s: FakeProfileReader(error=True))
    result, data = run_json("setup", "gmail", "--force")
    assert result.exit_code == 0, result.stdout
    assert data["authorized"] is True
    assert data["account"] is None
    assert data["account_error"] == {
        "code": "missing_credential",
        "what": "Gmail 授权已失效。",
        "fix": "重新授权",
    }
    human = run("setup", "gmail", "--force").stdout
    assert "Gmail 授权已失效。" in human
    assert "下一步：重新授权" in human
    assert "gmail sync --dry-run" not in human  # no "all good" advice after a failed lookup


def test_setup_when_already_authorized(landed_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_token(landed_home)

    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("must not re-authorise")

    monkeypatch.setattr(cli_gmail, "authorize", boom)
    result, data = run_json("setup", "gmail")
    assert result.exit_code == 0
    assert data["already_authorized"] is True
    human = run("setup", "gmail")
    assert "已经授权" in human.stdout


def test_setup_reauthorises_a_revoked_token(
    landed_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from landed_agent.errors import MissingCredentialError

    write_token(landed_home)
    write_client(landed_home)

    def revoked(_path: Path) -> None:
        raise MissingCredentialError("expired", why="7 days", fix="landed setup gmail")

    calls: list[Any] = []
    monkeypatch.setattr(cli_gmail, "load_credentials", revoked)
    monkeypatch.setattr(cli_gmail, "authorize", lambda *a, **k: calls.append(a))
    result, data = run_json("setup", "gmail")
    assert result.exit_code == 0
    assert data["already_authorized"] is False
    assert len(calls) == 1


# ── gmail status ────────────────────────────────────────────────────────────────────────────


def test_status_with_nothing(landed_home: Path) -> None:
    result, data = run_json("gmail", "status")
    assert result.exit_code == 0
    assert data["authorized"] is False
    assert data["credentials_exists"] is False
    assert data["processed_emails"] is None
    assert data["lookback_days"] == 14
    assert "landed setup gmail" in data["next_step"]
    human = run("gmail", "status").stdout
    # Never set up is optional: info, like `landed doctor` (i 未设置（可选）), not ✗.
    assert "i  OAuth 客户端  未找到 credentials.json" in human
    assert "i  授权文件      未找到 token.json" in human
    assert "i 未设置（可选）：还没有 credentials.json 和授权" in human
    assert "✗" not in human and "尚未授权" not in human
    assert "docs/DEPLOY_GUIDE.md「附录 B 配置凭证」创建 Desktop OAuth 客户端" in human
    assert "下一步：需要同步 Gmail 时" in human and "`landed setup gmail`" in human


def test_status_with_nothing_matches_doctor(landed_home: Path) -> None:
    """`gmail status` and `landed doctor` give the same level and words for an unset Gmail."""
    from landed_agent import doctor
    from landed_agent.config import SystemZone, get_settings

    probes = doctor.Probes(
        which=lambda name: f"/usr/local/bin/{name}",
        daily_which=lambda name: f"/usr/local/bin/{name}",
        has_module=lambda _name: True,
        cdp_listening=lambda _port: False,
        renderers=lambda: ["chromium"],
        developer_tools=lambda: True,
        home_uv=lambda: None,
        system_zone=lambda: SystemZone("America/Los_Angeles", "TZ", exact=True, note=None),
        platform_name="linux",  # no launchd lookup
    )
    checks = doctor.run_checks(get_settings(), probes=probes, root=landed_home)
    check = next(c for c in checks if c.key == "gmail")
    human = run("gmail", "status").stdout
    assert check.level == "info" and f"i {check.detail}" in human


def test_status_with_a_token(landed_home: Path, tmp_path: Path) -> None:
    write_token(landed_home, mode=0o644, expiry="2000-01-01T00:00:00Z")
    write_client(landed_home)
    with DedupStore(tmp_path / "landed.db") as store:
        store.mark_email_processed("m1", thread_id="t1", job_id=None, category="other")
    _result, data = run_json("gmail", "status")
    assert data["authorized"] is True
    # Windows reports 666 for writable files. It does not perform a POSIX mode repair.
    assert data["token_mode"] == ("666" if os.name == "nt" else "600")
    assert data["token_mode_fixed"] is (os.name != "nt")
    assert data["expired"] is True
    assert data["processed_emails"] == 1
    assert data["next_step"] is None
    human = run("gmail", "status").stdout
    assert "gmail.readonly" in human
    assert "!  访问令牌      已过期，同步时会自动刷新" in human
    assert "已处理邮件 1 封" in human
    assert "✓ 已授权（只读），可以同步 Gmail" in human
    assert data["ready"] is True
    assert data["account"] is None  # no network call without --check-account
    assert "landed gmail status --check-account" in human


def test_status_check_account_shows_the_masked_address(landed_home: Path) -> None:
    write_token(landed_home)
    write_client(landed_home)
    _result, data = run_json("gmail", "status", "--check-account")
    assert data["account"] == "ch…ee@example.com"
    human = run("gmail", "status", "--check-account").stdout
    assert "✓  账号" in human
    assert "ch…ee@example.com" in human
    assert "chloe.lee" not in human
    assert "--check-account" not in human  # no hint once checked


def test_status_check_account_reports_a_revoked_token(
    landed_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_token(landed_home)
    monkeypatch.setattr(cli_gmail, "get_reader", lambda _s: FakeProfileReader(error=True))
    _result, data = run_json("gmail", "status", "--check-account")
    assert data["account"] is None
    assert data["ready"] is False  # the token looked fine offline but Google refused it
    assert data["account_error"]["code"] == "missing_credential"
    assert data["next_step"] == "重新授权"
    human = run("gmail", "status", "--check-account").stdout
    assert "✗  账号          Gmail 授权已失效。" in human
    assert "授权已过期或已失效，暂时不能同步 Gmail" in human
    assert "可以同步 Gmail" not in human


def test_status_check_account_after_a_network_error(
    landed_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Offline:
        def account_email(self) -> str:
            raise ExternalServiceError("读取 Gmail 失败。", why="网络不通", fix="检查网络后重试")

    write_token(landed_home)
    monkeypatch.setattr(cli_gmail, "get_reader", lambda _s: Offline())
    _result, data = run_json("gmail", "status", "--check-account")
    assert data["ready"] is True  # a network blip says nothing about the token
    assert data["account_error"]["fix"] == "检查网络后重试"
    human = run("gmail", "status", "--check-account").stdout
    assert "!  账号          读取 Gmail 失败。" in human
    assert "下一步：检查网络后重试" in human


def test_status_check_account_skips_the_call_without_a_token(
    landed_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(_settings: Any) -> FakeProfileReader:
        raise AssertionError("no token: the profile must not be requested")

    monkeypatch.setattr(cli_gmail, "get_reader", boom)
    _result, data = run_json("gmail", "status", "--check-account")
    assert data["account"] is None


def test_status_with_bad_files(landed_home: Path) -> None:
    write_token(landed_home, scopes=[READONLY, "https://www.googleapis.com/auth/gmail.modify"])
    (landed_home / "credentials.json").write_text("{", encoding="utf-8")
    _result, data = run_json("gmail", "status")
    assert data["authorized"] is False
    assert data["credentials_ok"] is False
    human = run("gmail", "status")
    assert "只读" in human.stdout
    assert "不是合法的 JSON" in human.stdout


def test_status_token_without_refresh(landed_home: Path) -> None:
    write_token(landed_home, expiry="2000-01-01T00:00:00Z", refresh_token="")
    _result, data = run_json("gmail", "status")
    assert "--force" in data["next_step"]
    assert data["ready"] is False
    human = run("gmail", "status").stdout
    assert "✗  访问令牌      已过期且无法刷新" in human
    assert "✗ 授权已过期或已失效，暂时不能同步 Gmail" in human


# ── gmail sync ──────────────────────────────────────────────────────────────────────────────


def vault_bytes(tmp_path: Path) -> dict[Path, bytes]:
    return {p: p.read_bytes() for p in (tmp_path / "vault").rglob("*") if p.is_file()}


def test_sync_without_token_says_run_setup(landed_home: Path) -> None:
    result, data = run_json("gmail", "sync")
    assert result.exit_code == 1
    assert data["error"]["code"] == "missing_credential"
    assert "landed setup gmail" in data["error"]["fix"]


def test_fixture_is_only_a_preview_by_default(tmp_path: Path) -> None:
    before = vault_bytes(tmp_path)
    for extra in ((), ("--dry-run",)):
        result, data = run_json("gmail", "sync", "--fixture", str(FIXTURE), *extra)
        assert result.exit_code == 0, result.stdout
        assert (data["ok"], data["dry_run"], data["fixture_applied"]) == (True, True, False)
        assert data["scanned"] == 13
        assert len(data["actions"]) == 7
        assert len(data["pending"]) == 5
        assert (data["changed_jobs"], data["updated_jobs"]) == (3, 4)  # + Litware → Applied
        assert data["new_interviews"] == [FABRIKAM, WOODGROVE, GLOBEX]
        assert data["briefing_path"] is None
        assert data["fixture"] == str(FIXTURE)
    assert vault_bytes(tmp_path) == before
    assert not (tmp_path / "landed.db").exists()
    human = run("gmail", "sync", "--fixture", str(FIXTURE)).stdout
    assert "! 试运行：将更新 4 个岗位 · 5 封邮件待你确认（没有写入任何文件）" in human
    assert "5 封邮件待你确认（试运行：没有写入晨报）" in human
    assert "同步你的 Gmail 请运行 `landed gmail sync --dry-run`" in human
    assert "/prep" not in human


def test_dry_run_of_the_real_mailbox(monkeypatch: pytest.MonkeyPatch) -> None:
    from landed_agent import email_sync
    from landed_agent.gmail_client import FixtureReader

    reader = FixtureReader(load_messages(FIXTURE))
    monkeypatch.setattr(email_sync, "get_reader", lambda _settings: reader)
    result = run("gmail", "sync", "--dry-run")
    assert result.exit_code == 0, result.stdout
    assert "试运行：将更新 4 个岗位" in result.stdout
    assert "下一步：去掉 `--dry-run` 正式同步" in result.stdout


def test_no_llm_keeps_mail_on_this_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    from landed_agent import email_sync
    from landed_agent.gmail_client import FixtureReader

    seen: dict[str, Any] = {}
    real = email_sync.sync_gmail

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        return real(*args, **kwargs)

    reader = FixtureReader(load_messages(FIXTURE))
    monkeypatch.setattr(email_sync, "get_reader", lambda _settings: reader)
    monkeypatch.setattr(cli_gmail, "sync_gmail", spy)
    assert run("gmail", "sync", "--dry-run", "--no-llm").exit_code == 0
    assert seen["use_llm"] is False
    run("gmail", "sync", "--dry-run")
    assert seen["use_llm"] is True


def test_apply_fixture_is_refused_headless_and_needs_a_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = vault_bytes(tmp_path)
    result, data = run_json(
        "gmail", "sync", "--fixture", str(FIXTURE), "--apply-fixture", env={"LANDED_HEADLESS": "1"}
    )
    assert result.exit_code == 5
    assert data["error"]["code"] == "headless_not_allowed"
    # the fix is the same replay run by you, never `landed setup gmail`
    fix = data["error"]["fix"]
    shown = vault_io.cli_path(FIXTURE)  # from the current folder, as the résumé next step
    assert f"`landed gmail sync --fixture {shown} --apply-fixture`" in fix
    assert "setup gmail" not in fix and "LANDED_HEADLESS" in fix
    assert vault_bytes(tmp_path) == before
    _result, data = run_json(
        "gmail",
        "sync",
        "--fixture",
        str(FIXTURE),
        "--days",
        "30",
        "--apply-fixture",
        env={"LANDED_HEADLESS": "1"},
    )
    assert f"--fixture {shown} --days 30 --apply-fixture`" in data["error"]["fix"]
    monkeypatch.chdir(FIXTURE.parent)  # a relative --fixture is shown from where you are
    _result, data = run_json(
        "gmail", "sync", "--fixture", FIXTURE.name, "--apply-fixture", env={"LANDED_HEADLESS": "1"}
    )
    assert f"`landed gmail sync --fixture {FIXTURE.name} --apply-fixture`" in data["error"]["fix"]
    monkeypatch.chdir(tmp_path)
    _result, data = run_json(
        "gmail", "sync", "--fixture", str(FIXTURE), "--apply-fixture", env={"LANDED_HEADLESS": "1"}
    )
    absolute = shlex.quote(str(FIXTURE.resolve()))
    assert f"--fixture {absolute} --apply-fixture`" in data["error"]["fix"]
    assert vault_bytes(tmp_path) == before
    assert run("gmail", "sync", "--apply-fixture").exit_code == 2


@pytest.mark.parametrize("columns", [60, 80])
def test_the_blocked_fix_keeps_its_command_on_one_line(columns: int) -> None:
    """Review: the forced command was printed with a plain wrap and split across two lines."""
    litware_at_screen()
    out = run("gmail", "sync", "--fixture", str(FIXTURE), env={"COLUMNS": str(columns)}).stdout
    assert "! Litware Cloud：状态未改（Screen 不能直接改为 Applied）" in out
    [command] = [line for line in out.splitlines() if "set-status --force" in line]
    assert command.lstrip().startswith(("修复：`landed vault set-status --force ", "`landed"))
    assert command.rstrip().endswith(" <状态>`"), out


def test_apply_fixture_updates_the_vault(tmp_path: Path) -> None:
    result = run("gmail", "sync", "--fixture", str(FIXTURE), "--apply-fixture", "--days", "30")
    assert result.exit_code == 0, result.stdout
    out = result.stdout
    assert "✓ Gmail 同步完成：更新 4 个岗位 · 5 封新邮件待你确认" in out
    assert "扫描 13 封" in out and "回溯 30 天" in out
    assert out.count("Globex Logistics") == 1  # one row per job, not per e-mail
    assert "→ Applied ▸ ◉ Onsite" in out
    assert "OA 截止 2026-12-28（还剩 9 天）" in out
    # the confirmation moves a Discovered job straight to Applied (applied with their own résumé)
    assert "○ Discovered ▸ → Applied" in out
    assert "状态未改" not in out and "set-status --force" not in out
    assert (
        "! 5 封新邮件待你确认，已写入今日晨报  vault/05_Daily_Briefings/2026-12-19_Briefing.md"
        in out
    )
    assert "2026-12-17  proseware.example     申请确认：没有找到对应的岗位笔记" in out
    assert "下一步：打开晨报逐条确认；确认后运行 `landed vault set-status <job_id> <状态>`" in out
    prep = [line.strip() for line in out.splitlines() if line.strip().startswith("/prep ")]
    assert prep == [
        f"/prep {FABRIKAM} --stage Screen --date 2026-12-22",
        f"/prep {WOODGROVE} --stage OA --date 2026-12-28",
        f"/prep {GLOBEX} --stage Onsite --date 2027-01-06",
    ]
    settings = get_settings()
    assert vault_io.find_job(settings.paths, WOODGROVE).job.status.value == "OA"
    litware = vault_io.find_job(settings.paths, LITWARE).job
    assert (litware.status.value, litware.applied_date) == ("Applied", date(2026, 12, 19))
    _again, data = run_json("gmail", "sync", "--fixture", str(FIXTURE), "--apply-fixture")
    assert (data["already_processed"], data["still_pending"], data["new_pending"]) == (8, 5, 0)
    assert data["actions"] == [] and data["prep_commands"] == []
    quiet = run("gmail", "sync", "--fixture", str(FIXTURE), "--apply-fixture").stdout
    assert "✓ 没有新的求职邮件（扫描 13 封，8 封已处理过）" in quiet
    assert "i 今日晨报仍有 5 封待你确认  vault/05_Daily_Briefings/2026-12-19_Briefing.md" in quiet
    assert "/prep" not in quiet


def test_narrow_terminals_get_two_lines_per_job() -> None:
    out = run("gmail", "sync", "--fixture", str(FIXTURE), env={"COLUMNS": "80"}).stdout
    lines = out.splitlines()
    head = lines.index("  Woodgrove Bank · Senior Software Engineer, Core Banking")
    assert lines[head + 1] == "    ✎ Tailored ▸ # OA   OA 截止 2026-12-28（还剩 9 天）"
    assert "    × Rejected   已记录过，无需更新" in lines
    assert all(not line.endswith(" ") for line in lines if "·" in line or "▸" in line)
    ascii_out = run("gmail", "sync", "--fixture", str(FIXTURE), env={"LANDED_ASCII": "1"}).stdout
    assert "~ Tailored => # OA" in ascii_out


def test_wide_table_never_cuts_status_or_deadline() -> None:
    out = run("gmail", "sync", "--fixture", str(FIXTURE), env={"COLUMNS": "100"}).stdout
    assert "→ Applied ▸ ◉ Onsite" in out
    assert "Onsite 面试 2027-01-06（还剩 18 天）" in out
    assert "电话面试 2026-12-22（还剩 3 天）" in out
    assert "○ Discovered ▸ → Applied" in out  # the widest status, whole
    assert "Backend Eng" in out  # the role gives way first


def test_countdown_wording_and_urgency() -> None:
    from landed_agent import ui
    from landed_agent.email_sync import JobUpdate
    from landed_agent.schemas import JobStatus

    today = date(2026, 12, 19)
    assert cli_gmail._countdown(date(2026, 12, 17), today, due=True) == "已逾期 2 天"
    assert cli_gmail._countdown(date(2026, 12, 17), today, due=False) == "已过 2 天"
    assert cli_gmail._countdown(today, today, due=True) == "今天截止"
    assert cli_gmail._countdown(today, today, due=False) == "今天"
    assert cli_gmail._countdown(date(2026, 12, 20), today, due=True) == "明天截止"
    assert cli_gmail._countdown(date(2026, 12, 20), today, due=False) == "明天"
    styles = {days: cli_gmail._urgency_style(date.fromordinal(today.toordinal() + days), today)
              for days in (-1, 2, 5, 10)}  # fmt: skip
    assert styles[-1] == ui.LEVEL_TOKENS["error"].rich_style
    assert styles[2] == f"bold {ui.LEVEL_TOKENS['warning'].rich_style}"
    assert styles[5] == ui.LEVEL_TOKENS["info"].rich_style
    assert styles[10] == ""

    def update(status: JobStatus, label: str | None) -> JobUpdate:
        return JobUpdate(
            job_id="x-1",
            company="X",
            role="R",
            from_status=JobStatus.APPLIED,
            to_status=status,
            changed=True,
            deadline=date(2026, 12, 18),
            deadline_label=label,
            summary="s",
        )

    overdue = cli_gmail._deadline_text(update(JobStatus.OA, "OA 截止"), today)
    assert (overdue.plain, str(overdue.style)) == (
        "OA 截止 2026-12-18（已逾期 1 天）",
        ui.LEVEL_TOKENS["error"].rich_style,
    )
    final = cli_gmail._deadline_text(update(JobStatus.REJECTED, None), today)
    assert (final.plain, str(final.style)) == ("截止 2026-12-18（已逾期 1 天）", "")


def test_sync_rejects_bad_options(tmp_path: Path) -> None:
    assert run("gmail", "sync", "--days", "0").exit_code == 2
    result, data = run_json("gmail", "sync", "--fixture", str(tmp_path / "missing.json"))
    assert result.exit_code == 1
    assert data["error"]["code"] == "file_not_found"


def test_sync_human_output_for_long_pending_lists(tmp_path: Path) -> None:
    messages = [
        {
            "message_id": f"p{i}",
            "sender": "Someone <someone@unknown.example>",
            "subject": f"Thank you for your application {i}",
            "snippet": "We received your application.",
            "date": "2026-12-18T18:00:00Z",
        }
        for i in range(7)
    ]
    path = tmp_path / "many.json"
    path.write_text(json.dumps(messages), encoding="utf-8")
    result = run("gmail", "sync", "--fixture", str(path))
    assert result.exit_code == 0, result.stdout
    assert "7 封邮件待你确认（试运行：没有写入晨报）" in result.stdout
    assert "另外 2 封" in result.stdout
    applied = run("gmail", "sync", "--fixture", str(path), "--apply-fixture").stdout
    assert "7 封新邮件待你确认，已写入今日晨报" in applied
    assert "landed export excel" not in applied


def test_capped_queries_and_the_next_step(monkeypatch: pytest.MonkeyPatch) -> None:
    from landed_agent import email_sync
    from landed_agent.gmail_client import FixtureReader

    class Capped(FixtureReader):
        def list_ids(self, query: str, *, max_results: int = 200) -> tuple[list[str], bool]:
            return super().list_ids(query, max_results=max_results)[0], True

    messages = [m for m in load_messages(FIXTURE) if m.message_id == "m07-globex-screen"]
    monkeypatch.setattr(email_sync, "get_reader", lambda _settings: Capped(messages))
    _result, data = run_json("gmail", "sync", "--dry-run")
    assert data["capped_queries"] == data["queries"]
    assert any("上限" in w for w in data["warnings"])
    assert data["board_refreshed"] is False and data["excel_refreshed"] is False  # a preview
    monkeypatch.setattr(email_sync, "get_reader", lambda _settings: FixtureReader(messages))
    out = run("gmail", "sync").stdout
    assert "收到电话面试邀请" in out
    # a past screen is not offered for /prep; the board and the tracker are already refreshed
    assert "landed export excel" not in out and "`landed vault list` 查看更新后的岗位" in out


def _globex_screen(monkeypatch: pytest.MonkeyPatch) -> None:
    from landed_agent import email_sync
    from landed_agent.gmail_client import FixtureReader

    messages = [m for m in load_messages(FIXTURE) if m.message_id == "m07-globex-screen"]
    monkeypatch.setattr(email_sync, "get_reader", lambda _settings: FixtureReader(messages))


def test_a_sync_that_updates_jobs_refreshes_the_board_and_the_tracker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from landed_agent import board

    _globex_screen(monkeypatch)
    vault = get_settings().paths
    result, data = run_json("gmail", "sync")
    assert result.exit_code == 0, result.stdout
    assert data["updated_jobs"] == 1 and data["changed_jobs"] == 1
    assert data["board_refreshed"] is True and data["excel_refreshed"] is True
    assert data["board_warning"] is None and data["excel_warning"] is None
    assert vault.tracker_xlsx.is_file()
    record = vault_io.find_job(vault, GLOBEX)
    assert record.job.status.value == "Screen"
    lanes = board.board_path(vault).read_text(encoding="utf-8")
    screen_lane = lanes.split(f"## {board.lane_title(record.job.status)}\n", 1)[1]
    assert board.card_line(record) in screen_lane.split("\n## ", 1)[0]


@pytest.mark.parametrize("json_mode", [True, False])
def test_a_locked_tracker_never_undoes_the_sync(
    monkeypatch: pytest.MonkeyPatch, json_mode: bool
) -> None:
    from landed_agent import excel_exporter

    def locked(_tmp: Path, target: Path) -> None:
        raise vault_io._file_in_use_error(target, PermissionError(13, "in use"))

    _globex_screen(monkeypatch)
    monkeypatch.setattr(excel_exporter, "replace_file", locked)
    vault = get_settings().paths
    if json_mode:
        result, data = run_json("gmail", "sync")
        assert data["board_refreshed"] is True and data["excel_refreshed"] is False
        assert data["excel_warning"].startswith("Excel 没有更新：`tracker.xlsx` 正被 Excel")
        assert sum(w.startswith("Excel 没有更新") for w in data["warnings"]) == 1
    else:
        result = run("gmail", "sync")
        fix = "关闭显示 `tracker.xlsx` 的 Excel（或文件预览）后运行 `landed export excel`"
        assert result.stdout.count("Excel 没有更新") == 1 and fix in result.stdout
    assert result.exit_code == 0, result.stdout
    assert vault_io.find_job(vault, GLOBEX).job.status.value == "Screen"  # the sync stays


# ── gmail classify ──────────────────────────────────────────────────────────────────────────


def test_classify_json_and_table() -> None:
    result, data = run_json("gmail", "classify", str(FIXTURE))
    assert result.exit_code == 0, result.stdout
    assert data["vault"] is True
    assert data["kept"] == 12
    assert data["counts"]["confirmation"] == 3
    rows = {row["message_id"]: row for row in data["messages"]}
    assert rows["m04-globex-newsletter"]["prefilter"] == {"keep": False, "reason": "newsletter"}
    assert rows["m02-fabrikam-screen"]["match"]["method"] == "thread"
    assert rows["m12-fabrikam-lookalike"]["match"]["evidence"] == "name"
    assert rows["m05-woodgrove-oa"]["classification"]["deadline"] == "2026-12-28"
    human = run("gmail", "classify", str(FIXTURE)).stdout
    assert "已分类 13 封邮件" in human
    assert "跳过（newsletter" in human
    assert "2026-12-17" in human  # the date column is never cut
    assert "置信度" in human and "证据 · 岗位" in human
    narrow = run("gmail", "classify", str(FIXTURE), env={"COLUMNS": "90"}).stdout
    assert "2026-12-17" in narrow and "置信度" in narrow


@pytest.mark.parametrize(
    ("vault_name", "sender"),
    [
        ("O’Reilly Labs", "O'Reilly Labs Recruiting"),
        ("O'Reilly Labs", "O’Reilly Labs Recruiting"),
    ],
    ids=["curly-vault", "curly-sender"],
)
def test_classify_prefilters_names_with_straight_quotes_like_sync(
    tmp_path: Path, vault_name: str, sender: str
) -> None:
    """Review: classify compared the raw vault name and sender, so a curly apostrophe on one side
    dropped a mail that ``gmail sync`` keeps (``company_name``)."""
    vault = get_settings().paths
    (vault.companies / f"{vault_name}.md").write_text(
        f'---\ntype: company\nname: "{vault_name}"\ndomains: []\n---\n\n# {vault_name}\n',
        encoding="utf-8",
    )
    message = {
        "message_id": "q1-oreilly",
        "thread_id": "t-q1-oreilly",
        "sender": sender,
        "sender_domain": "example.com",
        "subject": "Hello again",
        "snippet": "Thanks for chatting with us yesterday.",
        "date": "2026-12-18T19:00:00Z",
        "labels": ["INBOX"],
    }
    path = tmp_path / "one.json"
    path.write_text(json.dumps({"messages": [message]}, ensure_ascii=False), encoding="utf-8")
    result, data = run_json("gmail", "classify", str(path))
    assert result.exit_code == 0, result.stdout
    assert data["messages"][0]["prefilter"] == {"keep": True, "reason": "company_name"}


def test_classify_without_a_vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANDED_VAULT_PATH", str(tmp_path / "none"))
    reset_settings_cache()
    result, data = run_json("gmail", "classify", str(FIXTURE))
    assert result.exit_code == 0
    assert data["vault"] is False
    assert all(row["match"] is None for row in data["messages"])
    assert "（无 vault）" in run("gmail", "classify", str(FIXTURE)).stdout
