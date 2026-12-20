"""Tests for the `landed vault` sub-commands (Typer CliRunner on a copy of the example vault)."""

from __future__ import annotations

import json
import os
import shutil
import stat
from datetime import date, datetime
from pathlib import Path
from typing import Any, ClassVar

import pytest
import typer
from rich.cells import cell_len
from typer.testing import CliRunner, Result

from landed_agent import board, cli_vault, db, vault_io
from landed_agent.cli import LandedGroup, main
from landed_agent.config import VaultPaths, get_settings, reset_settings_cache
from landed_agent.errors import VaultError
from landed_agent.vault_io import load_job, timeline_entries

TEMPLATE = Path(__file__).resolve().parents[1] / "vault_template"
ENV = {"COLUMNS": "200", "NO_COLOR": "1"}
TAILSPIN_ID = "tailspin-payments-senior-backend-engineer-payments-core-20261210"
TAILSPIN_FILE = "2026-12-10_Tailspin-Payments_Senior-Backend-Engineer-Payments-Core.md"
WOODGROVE_ID = "woodgrove-bank-senior-software-engineer-core-banking-20261215"


def make_app() -> typer.Typer:
    """A root app like `landed` (same callback and error handling) with only `vault` registered."""
    root = typer.Typer(cls=LandedGroup, no_args_is_help=True, add_completion=False)
    root.callback()(main)
    root.add_typer(cli_vault.app, name="vault")
    return root


APP = make_app()


def run(*args: str, columns: int = 200) -> Result:
    return CliRunner().invoke(APP, list(args), env={**ENV, "COLUMNS": str(columns)})


def run_json(*args: str) -> tuple[Result, dict[str, Any]]:
    result = run("--json", *args)
    return result, json.loads(result.stdout)


class FakeStore:
    """Stands in for DedupStore so CLI tests do not depend on the database schema."""

    calls: ClassVar[list[dict[str, Any]]] = []
    paths: ClassVar[list[Path]] = []
    times: ClassVar[list[datetime | None]] = []

    def __init__(self, db_path: Path) -> None:
        FakeStore.paths.append(db_path)

    def __enter__(self) -> FakeStore:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def record_status(
        self,
        job_id: str,
        from_status: str,
        to_status: str,
        *,
        note: str = "",
        source: str = "manual",
        at: datetime | None = None,
    ) -> None:
        FakeStore.calls.append(
            {"job_id": job_id, "from": from_status, "to": to_status, "note": note}
        )
        FakeStore.times.append(at)


@pytest.fixture
def vault(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> VaultPaths:
    root = tmp_path / "vault"
    shutil.copytree(TEMPLATE, root)
    monkeypatch.setenv("LANDED_VAULT_PATH", str(root))
    monkeypatch.setenv("LANDED_DB_PATH", str(tmp_path / "state" / "landed.db"))
    reset_settings_cache()
    return get_settings().paths


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> type[FakeStore]:
    FakeStore.calls = []
    FakeStore.paths = []
    FakeStore.times = []
    monkeypatch.setattr(cli_vault, "DedupStore", FakeStore)
    return FakeStore


def break_note(vault: VaultPaths) -> Path:
    path = next(vault.jobs.glob("2026-12-10_Tailspin*.md"))
    text = path.read_text(encoding="utf-8")
    text = text.replace('status: "OA"', 'status: "Interviewing"')
    path.write_text(text.replace("match_score: 90", "match_score: 140"), encoding="utf-8")
    return path


# ── validate ───────────────────────────────────────────────────────────────────────────────


def test_validate_ok(vault: VaultPaths) -> None:
    result = run("vault", "validate")
    assert result.exit_code == 0, result.output
    assert "vault 校验通过：检查了 12 篇笔记" in result.stdout
    result, data = run_json("vault", "validate")
    assert result.exit_code == 0
    assert data == {"ok": True, "checked": 12, "errors": [], "warnings": []}


def test_validate_errors_exit_4_human(vault: VaultPaths) -> None:
    break_note(vault)
    (vault.companies / "Initech.md").unlink(missing_ok=True)
    result = run("vault", "validate")
    assert result.exit_code == 4, result.output
    assert "match_score" in result.stdout and "140" in result.stdout
    assert "修复：改成 0–100 之间的整数" in result.stdout
    assert "Interviewing" in result.stdout
    assert "vault 校验未通过" in result.stderr
    assert "1 篇笔记共有 2 个问题" in result.stderr
    assert "landed vault validate" in result.stderr


def test_validate_errors_exit_4_json(vault: VaultPaths) -> None:
    break_note(vault)
    result, data = run_json("vault", "validate")
    assert result.exit_code == 4
    assert data["ok"] is False
    error = data["error"]
    assert error["code"] == "schema_invalid"
    assert {issue["field"] for issue in error["details"]["errors"]} == {"match_score", "status"}
    assert all(issue["fix"] for issue in error["details"]["errors"])
    assert error["details"]["errors"][0]["path"].startswith("vault/02_Jobs/")
    assert result.stderr == ""


def test_validate_warnings_are_shown(vault: VaultPaths) -> None:
    (vault.companies / "Litware Cloud.md").unlink()
    result = run("vault", "validate")
    assert result.exit_code == 0, result.output
    assert "1 条提醒" in result.stdout
    assert "03_Companies/Litware Cloud.md" in result.stdout


def test_missing_vault_is_a_friendly_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LANDED_VAULT_PATH", str(tmp_path / "nowhere"))
    reset_settings_cache()
    result = run("vault", "list")
    assert result.exit_code == 1
    assert "setup.sh" in result.stderr


# ── list ───────────────────────────────────────────────────────────────────────────────────


def test_list_human(vault: VaultPaths) -> None:
    result = run("vault", "list")
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "岗位（6）" in out
    for word in ("Tailspin Payments", "Litware Cloud", "# OA", "☎ Screen", "匹配分", TAILSPIN_ID):
        assert word in out
    assert out.index("Litware Cloud") < out.index("Adatum Health")  # newest first
    assert "共 6 个岗位" in out


def test_list_json(vault: VaultPaths) -> None:
    result, data = run_json("vault", "list")
    assert result.exit_code == 0
    assert data["ok"] is True and data["count"] == 6
    first = data["jobs"][0]
    assert set(first) >= {"job_id", "company", "role", "status", "tier", "match_score", "path"}
    assert data["skipped_invalid"] == []
    tailspin = next(job for job in data["jobs"] if job["job_id"] == TAILSPIN_ID)
    assert tailspin["company"] == "Tailspin Payments"
    assert tailspin["next_deadline"] == "2026-12-24"
    assert tailspin["path"].endswith(
        "2026-12-10_Tailspin-Payments_Senior-Backend-Engineer-Payments-Core.md"
    )


def test_list_filters(vault: VaultPaths) -> None:
    _, data = run_json("vault", "list", "--status", "oa", "-s", "Screen")
    assert sorted(job["status"] for job in data["jobs"]) == ["OA", "Screen"]
    _, data = run_json("vault", "list", "--tier", "a", "--status", "OA")
    assert [job["job_id"] for job in data["jobs"]] == [TAILSPIN_ID]
    result = run("vault", "list", "--status", "Offer")
    assert result.exit_code == 0
    assert "没有符合条件的岗位" in result.stdout
    assert run("vault", "list", "--status", "Interviewing").exit_code == 2


def test_list_wide_terminal_shows_a_job_id_column(vault: VaultPaths) -> None:
    result = run("vault", "list", columns=200)
    assert result.exit_code == 0, result.output
    header = next(line for line in result.stdout.splitlines() if "公司" in line)
    assert "job_id" in header and "评级" in header and "匹配分" in header
    assert TAILSPIN_ID in next(line for line in result.stdout.splitlines() if "Tailspin" in line)


def _rows_with_ids(output: str) -> list[tuple[str, str]]:
    """Pair each table row with the id printed under it (an id may fold over several lines)."""
    lines = output.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("─")) + 1
    end = next(i for i, line in enumerate(lines) if line.startswith("共 "))
    pairs: list[tuple[str, list[str]]] = []
    for line in lines[start:end]:
        if line.startswith(" "):
            assert pairs, f"an id line comes before any row: {line!r}"
            pairs[-1][1].append(line.strip())
        else:
            pairs.append((line, []))
    return [(row, "".join(parts)) for row, parts in pairs]


@pytest.mark.parametrize("columns", [60, 80, 100, 110, 120, 160])
def test_list_puts_each_job_id_directly_under_its_own_row(vault: VaultPaths, columns: int) -> None:
    result = run("vault", "list", columns=columns)
    assert result.exit_code == 0, result.output
    _, data = run_json("vault", "list")
    header = next(line for line in result.stdout.splitlines() if "公司" in line)
    assert "job_id" not in header
    pairs = _rows_with_ids(result.stdout)
    assert [job_id for _, job_id in pairs] == [job["job_id"] for job in data["jobs"]]
    for (row, _), job in zip(pairs, data["jobs"], strict=True):
        assert row.startswith(job["company"][:4]), (row, job["job_id"])
    assert all(cell_len(line) <= columns for line in result.stdout.splitlines())
    assert "未显示 job_id" not in result.stdout


@pytest.mark.parametrize("columns", [120, 160])
def test_list_moves_job_ids_below_rather_than_squeeze_company_and_role(
    vault: VaultPaths, columns: int
) -> None:
    result = run("vault", "list", columns=columns)
    assert result.exit_code == 0, result.output
    _, data = run_json("vault", "list")
    assert "…" not in result.stdout
    header = next(line for line in result.stdout.splitlines() if "公司" in line)
    assert all(name in header for name in ("评级", "匹配分")) and "job_id" not in header
    for (row, job_id), job in zip(_rows_with_ids(result.stdout), data["jobs"], strict=True):
        assert job["company"] in row and job["role"] in row
        assert job_id == job["job_id"]


def test_list_at_60_columns_indents_ids_and_folds_them(vault: VaultPaths) -> None:
    result = run("vault", "list", columns=60)
    assert result.exit_code == 0, result.output
    id_lines = [line for line in result.stdout.splitlines() if line.startswith(" ")]
    assert id_lines
    for line in id_lines:
        assert line.startswith("  ") and not line.startswith("   "), repr(line)
        assert cell_len(line.rstrip()) <= 60
    assert any(cell_len(line.rstrip()) == 60 for line in id_lines)  # folded at width - 2


@pytest.mark.parametrize("columns", [80, 100])
def test_list_keeps_every_job_id_whole_at_80_columns(vault: VaultPaths, columns: int) -> None:
    result = run("vault", "list", columns=columns)
    assert result.exit_code == 0, result.output
    _, data = run_json("vault", "list")
    shown = [line.strip() for line in result.stdout.splitlines()]
    for job in data["jobs"]:
        assert job["job_id"] in shown, job["job_id"]
    assert all(cell_len(line) <= columns for line in result.stdout.splitlines())
    header = next(line for line in result.stdout.splitlines() if "公司" in line)
    assert all(name in header for name in ("公司", "岗位", "状态", "截止/面试日"))
    assert "# OA" in result.stdout  # 状态 always stays


def test_list_empty_vault_and_invalid_notes(vault: VaultPaths) -> None:
    break_note(vault)
    result = run("vault", "list")
    assert "1 篇笔记格式有误" in result.stdout
    _, data = run_json("vault", "list")
    assert data["count"] == 5
    assert len(data["skipped_invalid"]) == 1
    for path in vault.jobs.glob("[!_]*.md"):
        path.unlink()
    result = run("vault", "list")
    assert "vault 里还没有岗位" in result.stdout
    assert "landed vault new-job" in result.stdout


# ── show ───────────────────────────────────────────────────────────────────────────────────


def test_show_human(vault: VaultPaths) -> None:
    result = run("vault", "show", TAILSPIN_ID)
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "Senior Backend Engineer, Payments Core @ Tailspin Payments" in out
    assert "90（技能 5 · 签证 4 · 薪资 4）" in out
    assert "OA 截止" in out
    assert "时间线（4）" in out
    assert "2026-12-12  状态 Tailored → Applied" in out
    assert "原始 JD 已归档" in out
    assert "vault/02_Jobs/2026-12-10_Tailspin" in out


def test_show_json_by_stem(vault: VaultPaths) -> None:
    result, data = run_json(
        "vault", "show", "2026-12-10_Tailspin-Payments_Senior-Backend-Engineer-Payments-Core"
    )
    assert result.exit_code == 0
    assert data["job"]["job_id"] == TAILSPIN_ID
    assert data["job"]["discovered_date"] == "2026-12-10"
    assert data["jd_archived"] is True and data["has_diagnosis"] is True
    assert data["timeline"][0]["day"] == "2026-12-17"
    assert len(data["timeline"]) == 4


def test_show_not_found_panel_escapes_control_characters(vault: VaultPaths) -> None:
    typed = "x\x1b[2Jy\u202e\x9b"
    result = run("vault", "show", typed)
    assert result.exit_code != 0
    assert not any(char in result.output for char in ("\x1b", "\u202e", "\x9b"))
    assert "`x\\x1b[2Jy\\u202e\\x9b`" in result.output
    json_result, data = run_json("vault", "show", typed)
    assert not any(char in json_result.stdout for char in ("\x1b", "\u202e", "\x9b"))
    assert typed in data["error"]["what"]  # JSON keeps it as it was (escaped by JSON itself)


def test_show_unknown_suggests(vault: VaultPaths) -> None:
    result = run("vault", "show", "tailspin-payment")
    assert result.exit_code == 1
    assert "找不到这个岗位" in result.stderr
    assert TAILSPIN_ID in result.stderr.replace("\n", "").replace(" ", "")
    result, data = run_json("vault", "show", "tailspin-payment")
    assert data["error"]["code"] == "job_not_found"
    assert TAILSPIN_ID in data["error"]["details"]["suggestions"]


# ── new-job ────────────────────────────────────────────────────────────────────────────────


def test_new_job_human_creates_note_and_company(vault: VaultPaths, tmp_path: Path) -> None:
    jd = tmp_path / "jd.md"
    jd.write_text("Platform Engineer\n\n## Requirements\n- Go\n", encoding="utf-8")
    result = run(
        "vault", "new-job", "--company", "Northwind Traders", "--role", "Platform Engineer",
        "--url", "https://jobs.northwind.example/1", "--location", "Remote (US)",
        "--source", "LinkedIn", "--tier", "b", "--score", "77", "--jd-file", str(jd),
        "--date", "2026-12-19",
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert "已新建岗位笔记：Northwind Traders · Platform Engineer" in result.stdout
    assert "job_id  northwind-traders-platform-engineer-20261219" in result.stdout
    assert "已创建公司页" in result.stdout
    assert "/tailor northwind-traders-platform-engineer-20261219" in result.stdout
    path = vault.jobs / "2026-12-19_Northwind-Traders_Platform-Engineer.md"
    job = load_job(path)
    assert (job.tier.value, job.match_score, job.source) == ("B", 77, "LinkedIn")
    assert "> [!quote]- 原始 JD" in path.read_text(encoding="utf-8")
    assert (vault.companies / "Northwind Traders.md").is_file()
    shown = run("vault", "show", job.job_id)
    assert "原始 JD 已归档" in shown.stdout


def test_new_job_json_and_duplicate_suffix(vault: VaultPaths) -> None:
    args = (
        "vault",
        "new-job",
        "-c",
        "Tailspin Payments",
        "-r",
        "Staff Engineer",
        "--date",
        "2026-12-19",
    )
    result, data = run_json(*args)
    assert result.exit_code == 0, result.output
    assert data["job_id"] == "tailspin-payments-staff-engineer-20261219"
    assert data["company_note_created"] is False
    assert data["duplicate_of"] is None
    assert data["job"]["company"] == "[[Tailspin Payments]]"
    assert data["path"] == "vault/02_Jobs/2026-12-19_Tailspin-Payments_Staff-Engineer.md"
    again = run(*args)
    assert again.exit_code == 0
    assert "tailspin-payments-staff-engineer-20261219-2" in again.stdout
    assert "加了后缀" in again.stdout
    shown = run("vault", "show", "tailspin-payments-staff-engineer-20261219-2")
    assert "原始 JD 还没有归档" in shown.stdout


def test_new_job_usage_and_validation_errors(vault: VaultPaths, tmp_path: Path) -> None:
    assert run("vault", "new-job", "--company", "X").exit_code == 2  # --role missing
    assert run("vault", "new-job", "-c", "X", "-r", "Y", "--score", "140").exit_code == 2
    assert run("vault", "new-job", "-c", "X", "-r", "Y", "--date", "19/12/2026").exit_code == 2
    missing = tmp_path / "nope.md"
    assert run("vault", "new-job", "-c", "X", "-r", "Y", "--jd-file", str(missing)).exit_code == 2
    result = run("vault", "new-job", "-c", "  ", "-r", "Y")
    assert result.exit_code == 4
    assert "无法新建岗位" in result.stderr
    binary = tmp_path / "jd.bin"
    binary.write_bytes(b"\xff\xfe\x00")
    result = run("vault", "new-job", "-c", "X", "-r", "Y", "--jd-file", str(binary))
    assert result.exit_code == 1
    assert "无法读取 JD 文件" in result.stderr


def test_new_job_ignores_a_broken_company_note(vault: VaultPaths) -> None:
    company = vault.companies / "Contoso.md"
    company.write_text("---\nname: [unclosed\n---\n", encoding="utf-8")
    before = company.read_bytes()
    result, data = run_json(
        "vault", "new-job", "-c", "Contoso", "-r", "SWE", "--date", "2026-12-19"
    )
    assert result.exit_code == 0, result.output
    assert data["company_note"] == "vault/03_Companies/Contoso.md"
    assert data["company_note_created"] is False
    assert company.read_bytes() == before
    assert run("vault", "validate").exit_code == 4  # still reported, just not blocking


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores chmod")
def test_new_job_writes_nothing_when_the_company_note_fails(vault: VaultPaths) -> None:
    jobs_before = sorted(p.name for p in vault.jobs.iterdir())
    vault.companies.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        result = run("vault", "new-job", "-c", "Contoso", "-r", "SWE", "--date", "2026-12-19")
    finally:
        vault.companies.chmod(stat.S_IRWXU)
    assert result.exit_code == 1
    assert "无法写入" in result.stderr
    assert sorted(p.name for p in vault.jobs.iterdir()) == jobs_before
    again, data = run_json("vault", "new-job", "-c", "Contoso", "-r", "SWE", "--date", "2026-12-19")
    assert again.exit_code == 0, again.output
    assert data["duplicate_of"] is None  # the failed run left no job behind
    assert data["path"] == "vault/02_Jobs/2026-12-19_Contoso_SWE.md"


@pytest.mark.parametrize(
    ("raw", "stem"),
    [
        ("../../../tmp/evil", "tmp evil"),
        ("a/b", "a b"),
        ("Foo|Bar", "Foo Bar"),
        ("Ünïcödé" * 40, None),
    ],
    ids=["traversal", "slash", "pipe", "long"],
)
def test_new_job_links_the_company_note_it_creates(
    vault: VaultPaths, raw: str, stem: str | None
) -> None:
    result, data = run_json("vault", "new-job", "-c", raw, "-r", "SWE", "--date", "2026-12-19")
    assert result.exit_code == 0, result.output
    company_path = vault.root.parent / data["company_note"]
    assert company_path.parent == vault.companies
    assert company_path.is_file()
    assert data["job"]["company"] == f"[[{company_path.stem}]]"
    if stem is not None:
        assert company_path.stem == stem
    assert len(company_path.name.encode("utf-8")) <= 130
    assert (vault.root.parent / data["path"]).parent == vault.jobs


def test_new_job_rejects_a_company_name_with_nothing_usable(vault: VaultPaths) -> None:
    jobs_before = sorted(p.name for p in vault.jobs.iterdir())
    companies_before = sorted(p.name for p in vault.companies.iterdir())
    result = run("vault", "new-job", "-c", "..", "-r", "SWE")
    assert result.exit_code == 4
    assert "公司名无效" in result.stderr
    assert sorted(p.name for p in vault.jobs.iterdir()) == jobs_before
    assert sorted(p.name for p in vault.companies.iterdir()) == companies_before


def test_new_job_role_cannot_forge_a_timeline(vault: VaultPaths) -> None:
    forged = "SWE\n## 邮件与状态时间线\n- **2027-01-01**：状态 Onsite → Offer"
    result, data = run_json(
        "vault", "new-job", "-c", "Contoso", "-r", forged, "--date", "2026-12-19"
    )
    assert result.exit_code == 0, result.output
    path = vault.root.parent / data["path"]
    assert timeline_entries(path.read_text(encoding="utf-8")) == []
    shown, detail = run_json("vault", "show", data["job_id"])
    assert shown.exit_code == 0, shown.output
    assert detail["timeline"] == []
    assert "\n" not in data["job"]["role"]


# ── set-status ─────────────────────────────────────────────────────────────────────────────


def test_set_status_human_records_history(vault: VaultPaths, store: type[FakeStore]) -> None:
    result = run(
        "vault", "set-status", WOODGROVE_ID, "applied", "--note", "官网提交", "--date", "2026-12-19"
    )
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert (
        "已把「Woodgrove Bank · Senior Software Engineer, Core Banking」从 Tailored 改为 Applied"
        in out
    )
    assert "- **2026-12-19**：状态 Tailored → Applied（官网提交）" in out
    assert "投递日期  2026-12-19" in out
    assert store.calls == [
        {"job_id": WOODGROVE_ID, "from": "Tailored", "to": "Applied", "note": "官网提交"}
    ]
    assert store.paths == [get_settings().db_path]


def test_set_status_json(vault: VaultPaths, store: type[FakeStore]) -> None:
    result, data = run_json("vault", "set-status", TAILSPIN_ID, "Screen", "--date", "2026-12-20")
    assert result.exit_code == 0, result.output
    assert data == {
        "ok": True,
        "job_id": TAILSPIN_ID,
        "from": "OA",
        "to": "Screen",
        "changed": True,
        "forced": False,
        "applied_date": "2026-12-12",
        "timeline_entry": "- **2026-12-20**：状态 OA → Screen",
        "path": f"vault/02_Jobs/{TAILSPIN_FILE}",
        "board_refreshed": True,
        "board_warning": None,
        "board_backup_path": None,
    }


def test_set_status_same_status_is_noop(vault: VaultPaths, store: type[FakeStore]) -> None:
    path = next(vault.jobs.glob("2026-12-10_Tailspin*.md"))
    before = path.read_bytes()
    result = run("vault", "set-status", TAILSPIN_ID, "OA")
    assert result.exit_code == 0
    assert "已经是 OA，没有做任何修改" in result.stdout
    _, data = run_json("vault", "set-status", TAILSPIN_ID, "oa")
    assert data["changed"] is False and data["timeline_entry"] is None
    assert path.read_bytes() == before
    assert store.calls == [] and store.paths == []


def test_set_status_invalid_transition_panel(vault: VaultPaths, store: type[FakeStore]) -> None:
    path = next(vault.jobs.glob("2026-12-10_Tailspin*.md"))
    before = path.read_bytes()
    result = run("vault", "set-status", TAILSPIN_ID, "Tailored")
    assert result.exit_code == 1
    err = result.stderr
    flat = "".join(err.split())
    assert "无法修改「Tailspin Payments · Senior Backend Engineer, Payments Core」的状态" in err
    assert "笔记没有做任何修改" in flat
    for label in ("发生了什么", "为什么", "下一步"):
        assert label in err
    assert "--force" in err
    for allowed in ("Screen", "Onsite", "Rejected", "Ghosted"):  # copy comes from state_machine
        assert allowed in err
    assert path.read_bytes() == before
    assert store.paths == []  # the database is not even opened
    result, data = run_json("vault", "set-status", TAILSPIN_ID, "Tailored")
    assert result.exit_code == 1
    assert data["error"]["code"] == "invalid_transition"
    assert data["error"]["details"]["allowed"] == ["Screen", "Onsite", "Rejected", "Ghosted"]
    assert run("vault", "set-status", TAILSPIN_ID, "Interviewing").exit_code == 2


def test_set_status_force(vault: VaultPaths, store: type[FakeStore]) -> None:
    result = run("vault", "set-status", TAILSPIN_ID, "Tailored", "--force", "--date", "2026-12-19")
    assert result.exit_code == 0, result.output
    assert "(manual override)" in result.stdout
    assert "跳过了状态机校验" in result.stdout
    path = next(vault.jobs.glob("2026-12-10_Tailspin*.md"))
    entry = timeline_entries(path.read_text(encoding="utf-8"))[0]
    assert entry.text == "状态 OA → Tailored (manual override)"
    assert store.calls[0]["note"] == "(manual override)"


@pytest.mark.skipif(len(db.MIGRATIONS) < 2, reason="dedup_store migration v2 not in db.py yet")
def test_set_status_with_real_dedup_store(vault: VaultPaths) -> None:
    from landed_agent.dedup_store import DedupStore

    result = run("vault", "set-status", TAILSPIN_ID, "Screen", "--note", "约了电话面")
    assert result.exit_code == 0, result.output
    with DedupStore(get_settings().db_path) as real:
        history = real.status_history(TAILSPIN_ID)
    assert [(h.from_status, h.to_status, h.note) for h in history] == [
        ("OA", "Screen", "约了电话面")
    ]


def test_set_status_history_time_follows_date(
    vault: VaultPaths, store: type[FakeStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vault_io, "config_today", lambda: date(2026, 12, 25))
    monkeypatch.setattr(cli_vault, "config_today", lambda: date(2026, 12, 25))
    assert run("vault", "set-status", TAILSPIN_ID, "Screen", "--date", "2026-12-20").exit_code == 0
    assert run("vault", "set-status", TAILSPIN_ID, "Onsite").exit_code == 0
    assert store.times == [datetime(2026, 12, 20, 12, 0, tzinfo=get_settings().tz), None]


# ── board ──────────────────────────────────────────────────────────────────────────────────

BOARD_FILE = "00_Dashboard/📋 投递进度看板.md"


def test_board_human_and_json(vault: VaultPaths) -> None:
    path = vault.root / BOARD_FILE
    path.write_text("stale\n", encoding="utf-8")
    result = run("vault", "board", columns=80)
    assert result.exit_code == 0, result.output
    assert "✓ 已重新生成投递进度看板：6 张卡片，分布在 6 列" in result.stdout
    assert f"\n  vault/{BOARD_FILE}\n" in result.stdout  # no trailing padding
    assert all(len(line) <= 80 and line == line.rstrip() for line in result.stdout.splitlines())
    assert path.read_text(encoding="utf-8").startswith("---\n\nkanban-plugin: board\n")
    again, data = run_json("vault", "board")
    assert again.exit_code == 0
    assert data["changed"] is False and data["cards"] == 6 and data["invalid"] == []
    assert data["path"] == BOARD_FILE and Path(data["vault"]) == vault.root  # vault-relative
    assert data["by_status"]["OA"] == 1 and data["by_status"]["Onsite"] == 0
    assert all(type(count) is int for count in data["by_status"].values())
    assert type(data["cards"]) is int and type(data["hidden_skip"]) is int
    assert "i 投递进度看板已是最新" in run("vault", "board").stdout
    assert "📋" not in run("vault", "board", "--help").stdout  # no emoji in terminal help
    assert data["backup_path"] is None


def test_board_backs_up_hand_written_lines(vault: VaultPaths) -> None:
    """A board with lines the generator would not write is copied away before the refresh."""
    path = vault.root / BOARD_FILE
    path.write_text("stale\n", encoding="utf-8")
    result = run("vault", "board", columns=80)
    assert result.exit_code == 0, result.output
    assert "旧看板里有手动加的卡片或列，刷新前已另存为" in result.stdout
    assert "vault/.landed/board/backup/" in result.stdout
    assert "访达里按 ⌘⇧. 显示" in result.stdout  # .landed is a hidden folder
    assert "WARNING" not in result.output  # said once, in Chinese, not as a raw log line
    assert all(len(line) <= 80 for line in result.stdout.splitlines())
    backups = list((vault.root / ".landed" / "board" / "backup").glob("*.md"))
    assert [b.read_text(encoding="utf-8") for b in backups] == ["stale\n"]
    path.write_text("stale\n", encoding="utf-8")
    _again, data = run_json("vault", "board")
    assert data["backup_path"].startswith(".landed/board/backup/")


def test_board_empty_state(vault: VaultPaths) -> None:
    for note in vault.jobs.glob("2*.md"):
        note.unlink()
    result = run("vault", "board")
    assert result.exit_code == 0, result.output
    assert result.stdout.startswith("i 看板是空的：02_Jobs 里还没有可以上看板的岗位笔记\n")
    assert "  下一步：/scout\n" in result.stdout
    assert "在 Claude Code 里运行 `/scout`，找到的 A / B 岗位会出现在看板上" in result.stdout


def test_board_reports_invalid_notes(vault: VaultPaths) -> None:
    broken = break_note(vault)
    result = run("vault", "board")
    assert result.exit_code == 0, result.output
    assert "1 篇岗位笔记格式有误，没有放进看板" in result.stdout
    assert "下一步：landed vault validate" in result.stdout
    _, data = run_json("vault", "board")
    assert data["invalid"] == [f"02_Jobs/{broken.name}"] and data["cards"] == 5


def test_set_status_refreshes_board(vault: VaultPaths, store: type[FakeStore]) -> None:
    path = vault.root / BOARD_FILE
    path.unlink()
    assert run("vault", "set-status", TAILSPIN_ID, "Screen").exit_code == 0
    text = path.read_text(encoding="utf-8")
    screen = text.split("## 📞 Screen · 初面", 1)[1].split("## ", 1)[0]
    assert "Tailspin Payments" in screen
    path.unlink()
    _, data = run_json("vault", "set-status", TAILSPIN_ID, "Screen")  # no change: no refresh
    assert data["board_refreshed"] is False and not path.exists()


def test_board_failure_never_fails_the_status_change(
    vault: VaultPaths, store: type[FakeStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_vault: VaultPaths, **_kwargs: object) -> board.BoardResult:
        raise VaultError("看板写不进去。", fix="检查磁盘。")

    monkeypatch.setattr(board, "refresh_board", broken)
    result = run("vault", "set-status", TAILSPIN_ID, "Screen")
    assert result.exit_code == 0, result.output
    assert "看板没有刷新：看板写不进去。" in result.stdout
    assert "landed vault board" in result.stdout
    _, data = run_json("vault", "new-job", "-c", "Contoso", "-r", "SWE", "--date", "2026-12-19")
    assert data["board_refreshed"] is False
    assert data["board_warning"] == "看板没有刷新：看板写不进去。"


def test_status_change_and_new_job_report_a_board_backup(
    vault: VaultPaths, store: type[FakeStore]
) -> None:
    """set-status / new-job tell the agent (JSON) and the user (one warning) about a backup."""
    path = vault.root / BOARD_FILE

    def hand_written() -> None:
        path.write_text(path.read_text(encoding="utf-8") + "\n- [ ] 我的卡片\n", "utf-8")

    hand_written()
    result, data = run_json("vault", "set-status", TAILSPIN_ID, "Screen")
    assert result.exit_code == 0, result.output
    backup = data["board_backup_path"]
    assert backup.startswith(".landed/board/backup/") and not Path(backup).is_absolute()
    assert "- [ ] 我的卡片" in (vault.root / backup).read_text(encoding="utf-8")
    hand_written()
    human = run("vault", "set-status", TAILSPIN_ID, "Onsite", columns=80)
    assert human.exit_code == 0, human.output
    assert "! 旧看板里有手动加的卡片或列，刷新前已另存为" in human.stdout
    assert "⌘⇧." in human.stdout and "WARNING" not in human.output
    hand_written()
    _, created = run_json("vault", "new-job", "-c", "Contoso", "-r", "SWE", "--date", "2026-12-19")
    assert created["board_refreshed"] is True
    assert created["board_backup_path"].startswith(".landed/board/backup/")
    hand_written()
    shown = run("vault", "new-job", "-c", "Fabrikam", "-r", "SRE", "--date", "2026-12-19")
    assert "! 旧看板里有手动加的卡片或列" in shown.stdout
    _, clean = run_json("vault", "new-job", "-c", "Litware", "-r", "QA", "--date", "2026-12-19")
    assert clean["board_backup_path"] is None


def test_new_job_refreshes_board(vault: VaultPaths) -> None:
    _, data = run_json("vault", "new-job", "-c", "Contoso", "-r", "SWE", "--date", "2026-12-19")
    assert data["board_refreshed"] is True
    text = (vault.root / BOARD_FILE).read_text(encoding="utf-8")
    assert "|Contoso]]<br>SWE<br>匹配 — · C" in text
