"""Tests for the `landed vault` sub-commands (Typer CliRunner on a copy of the example vault)."""

from __future__ import annotations

import errno
import json
import os
import shutil
import stat
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, cast

import pytest
import typer
from rich.cells import cell_len
from rich.console import Console
from typer.testing import CliRunner, Result

from landed_agent import board, cli_vault, db, vault_io
from landed_agent.cli import LandedGroup, main
from landed_agent.cli import app as landed_app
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


def test_an_impossible_date_never_crashes_any_command(vault: VaultPaths) -> None:
    """Fix round: `next_deadline: 2026-02-30` used to end every command with exit 1
    `unexpected_error` (ValueError). validate reports it; the others skip that one note."""
    path = vault.jobs / TAILSPIN_FILE
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("next_deadline: 2026-12-24", "next_deadline: 2026-02-30"))
    result, data = run_json("vault", "validate")
    assert result.exit_code == 4
    assert data["error"]["code"] == "schema_invalid"
    issues = data["error"]["details"]["errors"]
    assert [(i["field"], i["path"]) for i in issues] == [
        ("next_deadline", f"vault/02_Jobs/{TAILSPIN_FILE}")
    ]
    assert "应为 YYYY-MM-DD" in issues[0]["message"]
    human = run("vault", "validate")
    assert human.exit_code == 4
    assert "next_deadline" in human.stdout and "应为 YYYY-MM-DD" in human.stdout
    listed, data = run_json("vault", "list")
    assert listed.exit_code == 0
    assert data["count"] == 5
    assert data["skipped_invalid"] == [f"vault/02_Jobs/{TAILSPIN_FILE}"]
    assert run("vault", "set-status", WOODGROVE_ID, "Rejected").exit_code == 0
    broken = run("vault", "set-status", TAILSPIN_ID, "Screen")
    assert broken.exit_code == 4
    assert "next_deadline" in broken.stderr and "第 19 行" in broken.stderr
    assert run("vault", "board").exit_code == 0
    env = {**ENV, "LANDED_HEADLESS": "1"}
    exported = CliRunner().invoke(landed_app, ["--json", "export", "excel"], env=env)
    assert exported.exit_code == 0, exported.output
    brief = CliRunner().invoke(
        landed_app,
        ["--json", "brief", "run", "--skip-gmail", "--skip-scout", "--no-notify"],
        env=env,
    )
    assert brief.exit_code == 0, brief.output
    assert json.loads(brief.stdout)["ok"] is True
    assert "unexpected_error" not in brief.output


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
    # Rich reserves the last column on legacy Windows consoles.
    width = 60 - int(Console().legacy_windows)
    assert any(cell_len(line.rstrip()) == width for line in id_lines)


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


_STATUS_SHOWN = ("○ Discovered", "✎ Tailored", "→ Applied", "# OA", "☎ Screen", "× Rejected")


def _status_column(output: str) -> int:
    header = next(line for line in output.splitlines() if "公司" in line and "状态" in line)
    return cell_len(header[: header.index("状态")])


@pytest.mark.parametrize("columns", [56, 60, 66, 70, 80])
def test_list_never_cuts_the_status_or_countdown(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch, columns: int
) -> None:
    """Fix round (UI): at 60 columns 状态 read `○ Discove…` and the countdown `（还剩 5 …`;
    公司 / 岗位 now give way instead, and every row stays one line with its id under it."""
    monkeypatch.setattr(cli_vault, "config_today", lambda *_: date(2026, 12, 19))
    result = run("vault", "list", columns=columns)
    assert result.exit_code == 0, result.output
    _, data = run_json("vault", "list")
    pairs = _rows_with_ids(result.stdout)
    assert [job_id for _, job_id in pairs] == [job["job_id"] for job in data["jobs"]]
    shown = dict(zip((job["job_id"] for job in data["jobs"]), _STATUS_SHOWN, strict=True))
    deadlines = {
        TAILSPIN_ID: "2026-12-24（还剩 5 天）",
        "fabrikam-ai-senior-software-engineer-ml-platform-20261208": "2026-12-22（还剩 3 天）",
    }
    for row, job_id in pairs:
        assert shown[job_id] in row, (row, columns)
        assert deadlines.get(job_id, "") in row, (row, columns)
    assert all(cell_len(line) <= columns for line in result.stdout.splitlines())
    header = next(line for line in result.stdout.splitlines() if "公司" in line)
    assert all(name in header for name in ("公司", "岗位", "状态", "截止/面试日"))


@pytest.mark.parametrize("columns", [40, 44, 50])
def test_list_on_a_very_narrow_terminal_wraps_instead_of_cutting(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch, columns: int
) -> None:
    """Narrower still: 截止/面试日 takes two lines (date, then countdown), then 状态 and the
    countdown wrap; only 公司 / 岗位 are ever cut with `…`."""
    monkeypatch.setattr(cli_vault, "config_today", lambda *_: date(2026, 12, 19))
    result = run("vault", "list", columns=columns)
    assert result.exit_code == 0, result.output
    out = result.stdout
    lines = out.splitlines()
    assert all(cell_len(line) <= columns for line in lines)
    start = _status_column(out)
    for line in lines:
        if "…" in line:
            assert cell_len(line[: line.index("…")]) < start, (line, columns)
    words = " ".join(line.strip() for line in lines)
    for label in ("Discovered", "Tailored", "Applied", "OA", "Screen", "Rejected"):
        assert label in words
    assert "2026-12-24" in out and "2026-12-22" in out
    if columns >= 44:
        assert "（还剩 5 天）" in out and "（还剩 3 天）" in out


def test_show_prints_files_as_whole_paths(vault: VaultPaths) -> None:
    """Fix round (UI): 简历 / 面试准备 are vault paths (not `[[wikilinks]]`), aligned with the
    other values and never folded in the middle of a name (they may run past the edge)."""
    result = run("vault", "show", TAILSPIN_ID, columns=60)
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "[[" not in out and "]]" not in out
    lines = out.splitlines()
    value_column = next(
        cell_len(line[: line.index("# OA")]) for line in lines if line.strip().startswith("状态")
    )
    expected = {
        "简历": "vault/99_Attachments/Resumes/"
        "2026-12-12_Tailspin-Payments_Senior-Backend-Engineer-Payments-Core.pdf",
        "面试准备": "vault/04_Interviews/2026-12-24_Tailspin-Payments_OA_Prep.md",
        "笔记": f"vault/02_Jobs/{TAILSPIN_FILE}",
    }
    for label, path in expected.items():
        line = next(line for line in lines if line.strip().startswith(label))
        assert line.rstrip().endswith(path), line
        assert cell_len(line[: line.index("vault/")]) == value_column
    _, data = run_json("vault", "show", TAILSPIN_ID)
    assert data["job"]["resume_pdf"].startswith("[[99_Attachments/Resumes/")  # JSON unchanged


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
    # unquoted placeholders (pasted, the shell refuses them), never a job called "…"
    assert "landed vault new-job --company <公司> --role <岗位>" in result.stdout
    assert "…" not in result.stdout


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
    assert "$180k–$235k" in out and "$180k - $235k" not in out  # DESIGN_SYSTEM §7.6, display only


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
    assert data["job"]["salary_range"] == "$180k - $235k"  # the stored text, unchanged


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


def test_new_job_human_creates_note_and_company(vault: VaultPaths) -> None:
    jd = vault.state_dir / "jd" / "jd.md"  # the place the --jd-file fix text suggests
    jd.parent.mkdir(parents=True)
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
    assert data["job"]["cssclasses"] == ["landed-note"]  # round 4: what was written
    assert data["path"] == "vault/02_Jobs/2026-12-19_Tailspin-Payments_Staff-Engineer.md"
    again = run(*args)
    assert again.exit_code == 0
    assert "tailspin-payments-staff-engineer-20261219-2" in again.stdout
    assert "加了后缀" in again.stdout
    shown = run("vault", "show", "tailspin-payments-staff-engineer-20261219-2")
    assert "原始 JD 还没有归档" in shown.stdout


def test_new_job_salary(vault: VaultPaths) -> None:
    """`--salary` is stored as `salary_range`, one line like every other text input; shown as
    `vault show` shows it; a blank one stores nothing."""
    result, data = run_json(
        "vault", "new-job", "-c", "Wingtip Analytics", "-r", "Data Engineer",
        "--salary", "$150k -\n$190k\t+ equity", "--date", "2026-12-19",
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert data["job"]["salary_range"] == "$150k - $190k + equity"
    assert data["board_refreshed"] is True and data["excel_refreshed"] is True
    assert load_job(vault.root.parent / data["path"]).salary_range == "$150k - $190k + equity"
    human = run(
        "vault", "new-job", "-c", "Wingtip Analytics", "-r", "SRE", "--salary", "$150k - $190k"
    )
    assert human.exit_code == 0, human.output
    assert "薪资  $150k–$190k" in human.stdout
    _, blank = run_json("vault", "new-job", "-c", "Wingtip Analytics", "-r", "QA", "--salary", " ")
    assert blank["job"]["salary_range"] is None


def test_new_job_usage_and_validation_errors(vault: VaultPaths, tmp_path: Path) -> None:
    assert run("vault", "new-job", "--company", "X").exit_code == 2  # --role missing
    assert run("vault", "new-job", "-c", "X", "-r", "Y", "--score", "140").exit_code == 2
    assert run("vault", "new-job", "-c", "X", "-r", "Y", "--date", "19/12/2026").exit_code == 2
    missing = tmp_path / "nope.md"
    assert run("vault", "new-job", "-c", "X", "-r", "Y", "--jd-file", str(missing)).exit_code == 2
    result = run("vault", "new-job", "-c", "  ", "-r", "Y")
    assert result.exit_code == 4
    assert "无法新建岗位" in result.stderr
    binary = cli_vault.jd_folder(vault) / "jd.bin"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"\xff\xfe\x00")
    result = run("vault", "new-job", "-c", "X", "-r", "Y", "--jd-file", str(binary))
    assert result.exit_code == 1
    assert "无法读取 JD 文件" in result.stderr


def _jd_place(kind: str, vault: VaultPaths, tmp_path: Path, landed_home: Path) -> Path:
    text = "Platform Engineer\n\n## Requirements\n- Go\n"
    jd = cli_vault.jd_folder(vault)
    outside = tmp_path / "elsewhere" / "jd.md"
    targets = {
        # outside `<vault>/.landed/jd/`: refused with the copy command as the fix
        "outside": outside,
        "vault-note": vault.root / "01_Inbox" / "jd.md",
        "project": landed_home / "jds" / "jd.md",
        "ssh": landed_home / ".ssh" / "notes.md",
        "dotenv": landed_home / ".env",
        "landed-scout": vault.state_dir / "scout" / "jd.md",
        "apply-packet": vault.state_dir / "apply" / "contoso-swe-20261219" / "packet.json",
        "receipt": vault.root / "99_Attachments" / "Receipts" / "x" / "receipt.txt",
        "database": vault.state_dir / "landed.db",
        "link-out": outside,
        "ssh-key": tmp_path / "home" / ".ssh" / "id_ed25519",
        "aws-credentials": tmp_path / "home" / ".aws" / "credentials",
        "key-name": tmp_path / "keys" / "id_ed25519",
        "credentials-name": tmp_path / "exports" / "credentials",
        "token-name": tmp_path / "exports" / "gmail_token.json",
        "hardlink-outside": tmp_path / "elsewhere" / "jd.md",
        # inside it, but still not a JD
        "hidden-under-jd": jd / ".private" / "jd.md",
        "hardlink": jd / "jd.md",
        "credentials": jd / "credentials.json",
        "client-secret": jd / "client_secret_123.json",
        "named-env": jd / "prod.env",
        "database-in-jd": jd / "landed.DB",
        "key-in-jd": jd / "ID_RSA.pub",
        "token-in-jd": jd / "access_token.txt",
        "fifo": jd / "pipe.md",
        "too-large": jd / "big.md",
        # allowed
        "landed": jd / "jd.md",
        "nested": jd / "northwind" / "sre.md",
        "link-in": jd / "jd.md",
        "credentials-engineer": jd / "credentials-engineer.md",  # ordinary JD names
        "token-economics": jd / "Token Economics Lead.md",
        "identity": jd / "identity-platform.md",
        "design-token": jd / "design-token.md",  # round 5: token / credentials names in Markdown
        "credentials-md": jd / "credentials.md",
    }
    target = targets[kind]
    target.parent.mkdir(parents=True, exist_ok=True)
    if kind == "too-large":
        target.write_bytes(b"x" * (cli_vault.JD_MAX_BYTES + 1))
    elif kind == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("this platform cannot create a filesystem FIFO")
        os.mkfifo(target)
        return target
    else:
        target.write_text(text, encoding="utf-8")
    if kind == "link-out":  # a link in the JD folder that points outside it
        jd.mkdir(parents=True, exist_ok=True)
        link = jd / "linked-jd.md"
        link.symlink_to(target)
        return link
    if kind == "link-in":  # a link elsewhere that points into the JD folder
        link = landed_home / "linked-jd.md"
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target)
        return link
    if kind == "hardlink":  # another name for a private file outside the JD folder
        private = tmp_path / "keys" / "id_ed25519"
        private.parent.mkdir()
        private.write_text("not really a key\n", encoding="utf-8")
        target.unlink()
        os.link(private, target)
    if kind == "hardlink-outside":  # outside, and another name for a private file
        os.link(target, tmp_path / "elsewhere" / "private-copy")
    return target


#: Outside the JD folder, and a copy would pass every rule: the fix is the copy command.
_COPYABLE = ["outside", "vault-note", "project"]
#: Outside, but a copy would only move the problem: the fix names no command (round 4).
_NEVER_COPIED = [
    "ssh",
    "dotenv",
    "landed-scout",
    "apply-packet",
    "receipt",
    "database",
    "link-out",
    "ssh-key",
    "aws-credentials",
    "key-name",
    "credentials-name",
    "token-name",
    "hardlink-outside",
]
_OUTSIDE_JD_FOLDER = _COPYABLE + _NEVER_COPIED


def test_non_regular_jd_is_rejected(vault: VaultPaths) -> None:
    """Exercise the open-file check even where the OS cannot create an actual FIFO."""
    fifo = os.stat_result((stat.S_IFIFO, 0, 0, 1, 0, 0, 0, 0, 0, 0))
    problem = cli_vault._jd_file_problem(fifo, get_settings())
    assert problem is not None and problem[1] == "jd_file_not_allowed"


def _copy_line(jd: Path, vault: VaultPaths) -> str:
    folder = cli_vault.jd_folder(vault).resolve()
    return f"mkdir -p '{folder}' && cp '{jd}' '{folder}/'"


def _powershell_line(jd: Path, vault: VaultPaths) -> str:
    folder = cli_vault.jd_folder(vault).resolve()
    return (
        f"New-Item -ItemType Directory -Force -Path '{folder}' | Out-Null; "
        f"Copy-Item -LiteralPath '{jd}' -Destination '{folder / jd.name}'"
    )


@pytest.mark.parametrize(
    ("kind", "code", "words"),
    [
        *((kind, "jd_file_not_allowed", "只读 vault 的 JD 文件夹") for kind in _OUTSIDE_JD_FOLDER),
        ("hidden-under-jd", "jd_file_not_allowed", "`.private`"),
        ("hardlink", "jd_file_not_allowed", "硬链接"),
        ("credentials", "jd_file_not_allowed", "credentials.json"),
        ("client-secret", "jd_file_not_allowed", "client_secret_123.json"),
        ("named-env", "jd_file_not_allowed", "prod.env"),
        ("database-in-jd", "jd_file_not_allowed", "数据库"),
        ("key-in-jd", "jd_file_not_allowed", "ID_RSA.pub"),
        ("token-in-jd", "jd_file_not_allowed", "access_token.txt"),
        ("fifo", "jd_file_not_allowed", "不是普通文件"),
        ("too-large", "jd_file_too_large", "超过 1 MB"),
    ],
)
def test_new_job_refuses_a_jd_file_it_may_not_read(  # noqa: PLR0917 - fixtures + parameters
    vault: VaultPaths, tmp_path: Path, landed_home: Path, kind: str, code: str, words: str
) -> None:
    """Fix rounds (security): `--jd-file` reads only ordinary files in `<vault>/.landed/jd/`,
    so `~/.ssh/…`, a key, the database or /apply's state never ends up quoted in a (synced)
    note. Outside that folder the fix is the exact command that copies the file there."""
    jd = _jd_place(kind, vault, tmp_path, landed_home)
    jobs_before = sorted(p.name for p in vault.jobs.iterdir())
    result, data = run_json(
        "vault", "new-job", "-c", "Northwind", "-r", "SRE", "--jd-file", str(jd)
    )
    assert result.exit_code == 2, result.output
    error = data["error"]
    assert error["code"] == code
    assert words in error["what"] + error["why"]
    if kind in _COPYABLE:
        assert _copy_line(jd, vault) in error["fix"]
        assert _powershell_line(jd, vault) in error["fix"]
    else:  # never a command that would copy the refused file into the JD folder
        assert "cp " not in error["fix"] and "mkdir" not in error["fix"]
        assert "Copy-Item" not in error["fix"] and "New-Item" not in error["fix"]
        assert "vault/.landed/jd/" in error["fix"]
    assert sorted(p.name for p in vault.jobs.iterdir()) == jobs_before
    assert not (vault.companies / "Northwind.md").exists()
    human = run("vault", "new-job", "-c", "Northwind", "-r", "SRE", "--jd-file", str(jd))
    assert human.exit_code == 2
    assert "不能读取 JD 文件" in human.stderr


def test_the_copy_fix_quotes_paths_with_spaces_and_quotes(
    vault: VaultPaths, tmp_path: Path
) -> None:
    jd = tmp_path / "my jd's" / "Northwind SRE.md"
    jd.parent.mkdir()
    jd.write_text("SRE\n", encoding="utf-8")
    result, data = run_json(
        "vault", "new-job", "-c", "Northwind", "-r", "SRE", "--jd-file", str(jd)
    )
    assert result.exit_code == 2
    fix = data["error"]["fix"]
    source = str(jd).replace("'", "'\\''")
    assert f"cp '{source}' '{cli_vault.jd_folder(vault)}/'" in fix
    assert f"--jd-file '{cli_vault.jd_folder(vault) / jd.name}'" in fix
    ps_source = str(jd).replace("'", "''")  # PowerShell doubles a quote inside '…'
    assert f"Copy-Item -LiteralPath '{ps_source}' -Destination " in fix


def test_powershell_quoting_doubles_every_single_quote() -> None:
    assert cli_vault._ps_quote("C:/Users/someone/JD notes") == "'C:/Users/someone/JD notes'"
    assert cli_vault._ps_quote("Avery's JD") == "'Avery''s JD'"
    assert cli_vault._ps_quote("Avery’s ‘JD’") == "'Avery’’s ‘‘JD’’'"  # typographic quotes too


def test_the_copy_fix_names_the_resolved_jd_folder(
    vault: VaultPaths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The copy destination is the resolved JD folder (`Path.resolve()`: no `..` part, no link
    in the vault path), and the copy is given for PowerShell too, where `mkdir -p … && cp`
    does not work (Windows PowerShell 5.1 has no `&&`)."""
    alias = tmp_path / "vault alias"  # the vault reached through a link, with a space
    alias.symlink_to(vault.root, target_is_directory=True)
    monkeypatch.setenv("LANDED_VAULT_PATH", str(alias))
    reset_settings_cache()
    assert cli_vault.jd_folder(get_settings().paths) == alias / ".landed" / "jd"
    jd = tmp_path / "notes" / "Northwind SRE.md"
    jd.parent.mkdir()
    jd.write_text("SRE\n", encoding="utf-8")
    result, data = run_json("vault", "new-job", "-c", "N", "-r", "SRE", "--jd-file", str(jd))
    assert result.exit_code == 2, result.output
    fix = data["error"]["fix"]
    real = (vault.root / ".landed" / "jd").resolve()
    assert str(alias) not in fix
    assert f"mkdir -p '{real}' && cp '{jd}' '{real}/'" in fix
    assert (
        f"New-Item -ItemType Directory -Force -Path '{real}' | Out-Null; "
        f"Copy-Item -LiteralPath '{jd}' -Destination '{real / jd.name}'"
    ) in fix
    assert f"--jd-file '{real / jd.name}'" in fix
    assert fix.index("mkdir -p") < fix.index("Windows PowerShell") < fix.index("New-Item")


@pytest.mark.parametrize("home", ["root", "vault-is-home"])
def test_landed_home_or_vault_prefixes_never_widen_the_jd_area(
    vault: VaultPaths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, home: str
) -> None:
    """Round 3, Major 2: `LANDED_HOME=/` (the project is the whole disk) or
    `LANDED_VAULT_PATH=~` (the vault is the home folder) still read only `.landed/jd/`."""
    private = tmp_path / "Documents" / "private.txt"
    private.parent.mkdir()
    private.write_text("my private notes\n", encoding="utf-8")
    if home == "root":
        monkeypatch.setenv("LANDED_HOME", "/")
    else:
        monkeypatch.setenv("LANDED_VAULT_PATH", str(tmp_path))
    reset_settings_cache()
    result, data = run_json(
        "vault", "new-job", "-c", "Northwind", "-r", "SRE", "--jd-file", str(private)
    )
    assert result.exit_code == 2, result.output
    assert data["error"]["code"] == "jd_file_not_allowed"
    folder = cli_vault.jd_folder(get_settings().paths)
    assert f"mkdir -p '{folder}' && cp '{private}' '{folder}/'" in data["error"]["fix"]
    assert "my private notes" not in "".join(
        p.read_text(encoding="utf-8") for p in vault.jobs.glob("*.md")
    )


@pytest.mark.parametrize("linked", ["jd", "landed"])
def test_a_permanently_linked_jd_folder_is_named(
    vault: VaultPaths, tmp_path: Path, linked: str
) -> None:
    """Round 4: a `.landed` or `jd` that is a symlink all along is named in the refusal (not
    「检查之后被换掉了」), and no copy into that same linked folder is suggested."""
    elsewhere = tmp_path / "synced"
    (elsewhere / "jd").mkdir(parents=True)
    for target in (elsewhere / "sre.md", elsewhere / "jd" / "sre.md"):
        target.write_text("SRE\n", encoding="utf-8")
    link = cli_vault.jd_folder(vault) if linked == "jd" else vault.state_dir
    if link.exists():
        shutil.rmtree(link)
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(
        elsewhere if linked == "jd" else elsewhere.parent / "synced-state", target_is_directory=True
    )
    if linked == "landed":
        (elsewhere.parent / "synced-state").symlink_to(
            elsewhere.parent / "state-real", target_is_directory=True
        )
        (elsewhere.parent / "state-real" / "jd").mkdir(parents=True)
        (elsewhere.parent / "state-real" / "jd" / "sre.md").write_text("SRE\n", encoding="utf-8")
    jd = cli_vault.jd_folder(vault) / "sre.md"
    result, data = run_json(
        "vault", "new-job", "-c", "Northwind", "-r", "SRE", "--jd-file", str(jd)
    )
    assert result.exit_code == 2, result.output
    error = data["error"]
    assert f"`{link}` 是符号链接，JD 文件夹里不能有链接" in error["why"]
    assert "换掉了" not in error["why"]
    assert "换成普通文件夹" in error["fix"] and "cp " not in error["fix"]
    outside = tmp_path / "notes" / "sre.md"  # a copyable file, but the JD folder is a link
    outside.parent.mkdir()
    outside.write_text("SRE\n", encoding="utf-8")
    result, data = run_json(
        "vault", "new-job", "-c", "Northwind", "-r", "SRE", "--jd-file", str(outside)
    )
    assert result.exit_code == 2
    assert f"`{link}` 是符号链接" in data["error"]["fix"] and "cp " not in data["error"]["fix"]


def test_a_link_in_the_jd_folder_pointing_out_is_named(
    vault: VaultPaths, tmp_path: Path, landed_home: Path
) -> None:
    """Round 4: `jd/out.md` → a file outside: the refusal names the link; copying it into the
    folder it is already in (`cp jd/out.md jd/`) is never suggested."""
    link = _jd_place("link-out", vault, tmp_path, landed_home)
    result, data = run_json("vault", "new-job", "-c", "N", "-r", "S", "--jd-file", str(link))
    assert result.exit_code == 2
    assert f"`{link}` 是符号链接，指向 JD 文件夹外面" in data["error"]["why"]
    assert "cp " not in data["error"]["fix"]


def test_the_copy_commands_print_whole_on_their_own_lines(
    vault: VaultPaths, tmp_path: Path
) -> None:
    """Round 4: in a terminal each command is one unbroken line (no newline inside a quoted
    path), even when it is wider than the terminal."""
    jd = tmp_path / ("a-rather-long-folder-name-" * 3) / "Northwind SRE (Payments).md"
    jd.parent.mkdir()
    jd.write_text("SRE\n", encoding="utf-8")
    result = run("vault", "new-job", "-c", "N", "-r", "S", "--jd-file", str(jd), columns=80)
    assert result.exit_code == 2
    lines = result.stderr.splitlines()
    copy = [line for line in lines if "mkdir -p" in line]
    assert len(copy) == 1 and _copy_line(jd, vault) in copy[0], result.stderr
    assert copy[0].strip().startswith("`mkdir -p")
    powershell = [line for line in lines if "Copy-Item" in line]
    assert len(powershell) == 1 and _powershell_line(jd, vault) in powershell[0], result.stderr
    flag = [line for line in lines if "--jd-file '" in line]
    assert len(flag) == 1 and f"'{cli_vault.jd_folder(vault) / jd.name}'" in flag[0]


@pytest.mark.parametrize("taken", ["file", "link"])
def test_no_copy_over_a_name_already_in_the_jd_folder(
    vault: VaultPaths, tmp_path: Path, taken: str
) -> None:
    """Round 5: when `jd/<name>` exists (a file, or a link to a file elsewhere) the suggested
    `cp` would overwrite it or write through the link: no command, the name is said taken."""
    source = tmp_path / "notes" / "sre.md"
    source.parent.mkdir()
    source.write_text("SRE\n", encoding="utf-8")
    victim = tmp_path / "outside" / "victim.txt"
    victim.parent.mkdir()
    victim.write_text("keep me\n", encoding="utf-8")
    existing = cli_vault.jd_folder(vault) / "sre.md"
    existing.parent.mkdir(parents=True)
    if taken == "file":
        existing.write_text("an older JD\n", encoding="utf-8")
    else:
        existing.symlink_to(victim)
    result, data = run_json("vault", "new-job", "-c", "N", "-r", "S", "--jd-file", str(source))
    assert result.exit_code == 2
    fix = data["error"]["fix"]
    assert "已经有一个 `sre.md`" in fix and "cp " not in fix
    assert victim.read_text(encoding="utf-8") == "keep me\n"


@pytest.mark.parametrize(
    "where",
    ["Library/Preferences/login", "config/accounts", "project/env.local", "exports/notes.json"],
)
def test_copy_is_only_suggested_for_jd_like_files(
    vault: VaultPaths, tmp_path: Path, where: str
) -> None:
    """Round 5: only `.md .markdown .txt .text .html .htm` get a `cp` (a byte copy of the Gmail
    token saved as `notes.json` once got one, and its `refresh_token` reached a note)."""
    source = tmp_path / where
    source.parent.mkdir(parents=True)
    source.write_text('{"refresh_token": "fake"}\n', encoding="utf-8")
    result, data = run_json("vault", "new-job", "-c", "N", "-r", "S", "--jd-file", str(source))
    assert result.exit_code == 2
    assert "cp " not in data["error"]["fix"] and "vault/.landed/jd/" in data["error"]["fix"]


@pytest.mark.parametrize("name", ["jd.md", "JD.TXT", "posting.html", "notes.markdown"])
def test_copy_is_suggested_for_a_jd_like_file(vault: VaultPaths, tmp_path: Path, name: str) -> None:
    source = tmp_path / "notes" / name
    source.parent.mkdir()
    source.write_text("SRE\n", encoding="utf-8")
    result, data = run_json("vault", "new-job", "-c", "N", "-r", "S", "--jd-file", str(source))
    assert result.exit_code == 2
    assert _copy_line(source, vault) in data["error"]["fix"]


def test_a_dot_dot_in_the_path_is_not_hidden(vault: VaultPaths, tmp_path: Path) -> None:
    """Round 5: `..` is not a hidden folder; the copy command is still offered, with the
    source's folder resolved (the file keeps its name)."""
    (tmp_path / "notes" / "sub").mkdir(parents=True)
    (tmp_path / "notes" / "sre.md").write_text("SRE\n", encoding="utf-8")
    source = tmp_path / "notes" / "sub" / ".." / "sre.md"
    result, data = run_json("vault", "new-job", "-c", "N", "-r", "S", "--jd-file", str(source))
    assert result.exit_code == 2
    assert _copy_line(tmp_path / "notes" / "sre.md", vault) in data["error"]["fix"]
    assert _powershell_line(tmp_path / "notes" / "sre.md", vault) in data["error"]["fix"]


_PRIVATE_KEY = "-----BEGIN " + "OPENSSH PRIVATE" + " KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n"
_AWS = "[default]\naws_secret_" + "access_key = example-not-a-key\n"


@pytest.mark.parametrize(
    ("text", "words"),
    [
        (_PRIVATE_KEY, "私钥"),
        ('{"refresh_token": "fake", "token_uri": "https://oauth2.example.com"}\n', "refresh_token"),
        ('{"installed": {"client_secret": "fake"}}\n', "client_secret"),
        (_AWS, "aws_secret_access_key"),
    ],
)
def test_a_jd_file_holding_a_secret_is_refused(vault: VaultPaths, text: str, words: str) -> None:
    """Round 5: whatever the name, text with a private key, an OAuth token or client secret,
    or AWS keys is never quoted into a note."""
    jd = cli_vault.jd_folder(vault) / "notes.md"
    jd.parent.mkdir(parents=True)
    jd.write_text("Senior SRE\n\n" + text, encoding="utf-8")
    jobs_before = sorted(p.name for p in vault.jobs.iterdir())
    result, data = run_json("vault", "new-job", "-c", "N", "-r", "S", "--jd-file", str(jd))
    assert result.exit_code == 2, result.output
    assert data["error"]["code"] == "jd_file_not_allowed"
    assert words in data["error"]["why"] and "密钥或登录凭据" in data["error"]["why"]
    assert sorted(p.name for p in vault.jobs.iterdir()) == jobs_before


@pytest.mark.parametrize(
    "name",
    ["_netrc", "kubeconfig.yaml", "login.keychain-db", "service-account-prod.json", "secrets.yml"],
)
def test_more_secret_names_are_refused_in_the_jd_folder(vault: VaultPaths, name: str) -> None:
    jd = cli_vault.jd_folder(vault) / name
    jd.parent.mkdir(parents=True)
    jd.write_text("SRE\n", encoding="utf-8")
    result, data = run_json("vault", "new-job", "-c", "N", "-r", "S", "--jd-file", str(jd))
    assert result.exit_code == 2
    assert data["error"]["code"] == "jd_file_not_allowed" and name in data["error"]["why"]


def test_a_file_name_with_a_backtick_gets_no_command(vault: VaultPaths, tmp_path: Path) -> None:
    """A backtick would end the inline code span early: no copy command is shown for it."""
    jd = tmp_path / "notes" / "sre`x`.md"
    jd.parent.mkdir()
    jd.write_text("SRE\n", encoding="utf-8")
    result, data = run_json("vault", "new-job", "-c", "N", "-r", "S", "--jd-file", str(jd))
    assert result.exit_code == 2
    assert "cp " not in data["error"]["fix"] and "vault/.landed/jd/" in data["error"]["fix"]


@pytest.mark.parametrize("swapped", ["file", "subfolder", "jd-folder", "landed-folder"])
def test_a_folder_swapped_after_the_check_is_never_followed(
    vault: VaultPaths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, swapped: str
) -> None:
    """Round 3, Major 1 (TOCTOU): the path is checked, then a folder on it (or the file) is
    replaced by a symlink to `~/.ssh` before the open. Every folder is opened with
    `O_NOFOLLOW` from the vault root, so the swap is refused and no key text is read."""
    keys = tmp_path / "ssh"
    (keys / "notes").mkdir(parents=True)
    for name in ("sre.md", "notes/sre.md"):
        (keys / name).write_text("PRIVATE KEY TEXT\n", encoding="utf-8")
    jd = cli_vault.jd_folder(vault) / "notes" / "sre.md"
    jd.parent.mkdir(parents=True)
    jd.write_text("SRE\n", encoding="utf-8")
    moved = {
        "file": (jd, keys / "notes" / "sre.md"),
        "subfolder": (jd.parent, keys / "notes"),
        "jd-folder": (cli_vault.jd_folder(vault), keys),
        "landed-folder": (vault.state_dir, keys),
    }[swapped]
    if swapped == "landed-folder":  # `.landed/jd/notes/sre.md` inside the link target too
        (keys / "jd" / "notes").mkdir(parents=True)
        (keys / "jd" / "notes" / "sre.md").write_text("PRIVATE KEY TEXT\n", encoding="utf-8")
    real_check = cli_vault._jd_parts

    def check_then_swap(path: Path, paths: VaultPaths) -> tuple[str, ...]:
        parts = real_check(path, paths)
        original, target = moved
        original.rename(original.with_name(original.name + ".bak"))
        original.symlink_to(target, target_is_directory=target.is_dir())
        return parts

    monkeypatch.setattr(cli_vault, "_jd_parts", check_then_swap)
    jobs_before = sorted(p.name for p in vault.jobs.iterdir())
    result, data = run_json(
        "vault", "new-job", "-c", "Northwind", "-r", "SRE", "--jd-file", str(jd)
    )
    assert result.exit_code == 2, result.output
    assert data["error"]["code"] == "jd_file_not_allowed"
    assert "符号链接" in data["error"]["why"]
    assert "PRIVATE KEY TEXT" not in result.output
    assert sorted(p.name for p in vault.jobs.iterdir()) == jobs_before


def _case_insensitive(folder: Path) -> bool:
    probe = folder / "case-probe"
    probe.touch()
    try:
        return (folder / "CASE-PROBE").exists()
    finally:
        probe.unlink()


@pytest.mark.parametrize("secret", ["GMAIL_TOKEN_PATH", "GMAIL_CREDENTIALS_PATH", "LANDED_DB_PATH"])
def test_new_job_refuses_a_settings_secret_under_any_name(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch, secret: str
) -> None:
    """Fix round 2: secrets are compared by device + inode, so another spelling (`GTOK.json` on
    a case-insensitive disk) or a name without a secret-looking suffix is still refused."""
    token = cli_vault.jd_folder(vault) / "gtok.txt"  # where --jd-file reads, so only the inode
    token.parent.mkdir(parents=True)  # check can catch it
    token.write_text('{"refresh_token": "fake"}\n', encoding="utf-8")
    monkeypatch.setenv(secret, str(token))
    reset_settings_cache()
    shown = token.with_name("GTOK.txt") if _case_insensitive(token.parent) else token
    result, data = run_json(
        "vault", "new-job", "-c", "Northwind", "-r", "SRE", "--jd-file", str(shown)
    )
    assert result.exit_code == 2, result.output
    assert data["error"]["code"] == "jd_file_not_allowed"
    assert "同一个文件" in data["error"]["why"]
    assert not (vault.companies / "Northwind.md").exists()


@pytest.mark.parametrize(
    "kind",
    [
        "landed",
        "nested",
        "link-in",
        "credentials-engineer",
        "token-economics",
        "identity",
        "design-token",
        "credentials-md",
    ],
)
def test_new_job_reads_a_jd_file_in_the_jd_folder(
    vault: VaultPaths, tmp_path: Path, landed_home: Path, kind: str
) -> None:
    jd = _jd_place(kind, vault, tmp_path, landed_home)
    result, data = run_json(
        "vault", "new-job", "-c", "Northwind", "-r", "SRE", "--jd-file", str(jd)
    )
    assert result.exit_code == 0, result.output
    assert data["jd_archived"] is True
    note = (vault.root.parent / data["path"]).read_text(encoding="utf-8")
    assert "- Go" in note


# ── --jd-file on Windows (simulated: no dir_fd, no O_NOFOLLOW / O_DIRECTORY / O_NONBLOCK) ─────


def _as_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fake what `_open_jd` meets on Windows; any POSIX-only call would fail loudly."""
    real_open = os.open

    def windows_open(path: Any, flags: int, mode: int = 0o777, *, dir_fd: Any = None) -> int:
        if dir_fd is not None:
            raise NotImplementedError("dir_fd unavailable on this platform")
        return real_open(path, flags, mode)

    monkeypatch.setattr(cli_vault.sys, "platform", "win32")
    for name in ("O_NOFOLLOW", "O_DIRECTORY", "O_NONBLOCK"):
        monkeypatch.delattr(os, name, raising=False)
    monkeypatch.setattr(os, "open", windows_open)


def _jd_with_link(vault: VaultPaths, kind: str) -> tuple[str, ...]:
    """``jd/real/sre.md`` plus a link (or a file where a folder belongs) named by the parts."""
    folder = cli_vault.jd_folder(vault)
    real = folder / "real"
    real.mkdir(parents=True)
    (real / "sre.md").write_text("SRE\n", encoding="utf-8")
    if kind == "folder-link":
        (folder / "alias").symlink_to(real, target_is_directory=True)
        return ("alias", "sre.md")
    if kind == "file-link":
        (folder / "alias.md").symlink_to(real / "sre.md")
        return ("alias.md",)
    (folder / "plain.md").write_text("x\n", encoding="utf-8")  # a file used as a folder
    return ("plain.md", "sre.md")


def test_windows_reads_a_jd_file_without_dir_fd(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    jd = cli_vault.jd_folder(vault) / "notes" / "sre.md"
    jd.parent.mkdir(parents=True)
    jd.write_bytes("SRE · 值班\r\n- Go\n".encode())
    settings = get_settings()
    _as_windows(monkeypatch)
    assert cli_vault._read_jd(jd, settings) == "SRE · 值班\n- Go\n"


@pytest.mark.parametrize(
    ("kind", "code"),
    [("folder-link", errno.ELOOP), ("file-link", errno.ELOOP), ("file-as-folder", errno.ENOTDIR)],
)
def test_windows_never_follows_a_link_on_the_way(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch, kind: str, code: int
) -> None:
    parts = _jd_with_link(vault, kind)
    _as_windows(monkeypatch)
    with pytest.raises(OSError) as info:
        cli_vault._open_jd(parts, vault)
    assert info.value.errno == code


def test_windows_refuses_a_swapped_in_link_with_the_same_error(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A folder swapped for a link after `_jd_parts` checked the path: the same refusal as on
    macOS / Linux, naming the link."""
    parts = _jd_with_link(vault, "folder-link")
    jd = cli_vault.jd_folder(vault).joinpath(*parts)
    settings = get_settings()
    monkeypatch.setattr(cli_vault, "_jd_parts", lambda path, settings: parts)
    with pytest.raises(cli_vault.VaultUsageError) as posix:
        cli_vault._read_jd(jd, settings)
    _as_windows(monkeypatch)
    with pytest.raises(cli_vault.VaultUsageError) as windows:
        cli_vault._read_jd(jd, settings)
    assert windows.value.to_dict() == posix.value.to_dict()
    assert windows.value.code == "jd_file_not_allowed"
    assert "是符号链接，JD 文件夹里不能有链接" in windows.value.why


def test_a_windows_junction_counts_as_a_link() -> None:
    """lstat of a junction is a folder (no S_IFLNK); its reparse-point attribute gives it away."""
    folder_mode = stat.S_IFDIR | 0o777
    junction = SimpleNamespace(
        st_mode=folder_mode, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT
    )
    folder = SimpleNamespace(st_mode=folder_mode, st_file_attributes=stat.FILE_ATTRIBUTE_DIRECTORY)
    assert cli_vault._is_link(cast("os.stat_result", junction))
    assert not cli_vault._is_link(cast("os.stat_result", folder))
    assert not cli_vault._is_link(cast("os.stat_result", SimpleNamespace(st_mode=folder_mode)))


def test_the_jd_folder_is_found_in_any_case(vault: VaultPaths) -> None:
    """Round 3, Minor 3: on a case-insensitive disk (macOS) `VAULT/…` is the vault, so
    `VAULT/99_Attachments/Receipts/…` is still outside the JD folder, and
    `VAULT/.LANDED/JD/…` is inside it (folders are compared by device and inode)."""
    if not _case_insensitive(vault.root):
        pytest.skip("needs a case-insensitive disk")
    upper = vault.root.with_name(vault.root.name.upper())
    receipt = vault.receipts / "x" / "receipt.txt"
    receipt.parent.mkdir(parents=True)
    receipt.write_text("Thanks for applying\n", encoding="utf-8")
    shown = upper / receipt.relative_to(vault.root)
    result, data = run_json(
        "vault", "new-job", "-c", "Northwind", "-r", "SRE", "--jd-file", str(shown)
    )
    assert result.exit_code == 2, result.output
    assert data["error"]["code"] == "jd_file_not_allowed"
    jd = cli_vault.jd_folder(vault) / "sre.md"
    jd.parent.mkdir(parents=True)
    jd.write_text("SRE\n\n- Go\n", encoding="utf-8")
    result, data = run_json(
        "vault", "new-job", "-c", "Northwind", "-r", "SRE", "--jd-file",
        str(upper / ".LANDED" / "JD" / "SRE.md"),
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert data["jd_archived"] is True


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
def test_new_job_writes_nothing_when_the_company_note_fails(
    vault: VaultPaths, readonly_folder: Callable[[Path], AbstractContextManager[None]]
) -> None:
    jobs_before = sorted(p.name for p in vault.jobs.iterdir())
    with readonly_folder(vault.companies):
        result = run("vault", "new-job", "-c", "Contoso", "-r", "SWE", "--date", "2026-12-19")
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
        ("./Acme/Labs", "Acme Labs"),
        ("a/b", "a b"),
        ("Foo|Bar", "Foo Bar"),
        ("Ünïcödé" * 40, None),
    ],
    ids=["dot-segment", "slash", "pipe", "long"],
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
    result = run("vault", "new-job", "-c", ".", "-r", "SWE")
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
        "已把「Woodgrove Bank · Senior Software Engineer, Core Banking」"
        "从 已定制 Tailored 改为 已投递 Applied" in out
    )
    assert "- **2026-12-19**：状态 Tailored → Applied（官网提交）" in out
    assert "投递日期  2026-12-19" in out
    assert store.calls == [
        {"job_id": WOODGROVE_ID, "from": "Tailored", "to": "Applied", "note": "官网提交"}
    ]
    assert store.paths == [get_settings().db_path]


def test_set_status_json(vault: VaultPaths, store: type[FakeStore]) -> None:
    result, data = run_json("vault", "set-status", TAILSPIN_ID, "Screen", "--date", "2026-12-18")
    assert result.exit_code == 0, result.output
    assert data == {
        "ok": True,
        "job_id": TAILSPIN_ID,
        "from": "OA",
        "to": "Screen",
        "changed": True,
        "forced": False,
        "applied_date": "2026-12-12",
        "next_deadline": "2026-12-24",  # the note's, unchanged without --deadline
        "next_deadline_label": "OA 截止",
        "deadline_changed": False,
        "timeline_entry": "- **2026-12-18**：状态 OA → Screen",
        "path": f"vault/02_Jobs/{TAILSPIN_FILE}",
        "board_refreshed": True,
        "board_warning": None,
        "board_backup_path": None,
        "excel_refreshed": True,
        "excel_warning": None,
        "warnings": [],
    }


LITWARE_ID = "litware-cloud-software-engineer-ii-storage-services-20261219"


def test_set_status_discovered_to_applied(vault: VaultPaths, store: type[FakeStore]) -> None:
    """v1.0: the user applied on the job site with a résumé of their own (no /tailor)."""
    result, data = run_json(
        "vault", "set-status", LITWARE_ID, "Applied", "--note", "官网投递", "--date", "2026-12-19"
    )
    assert result.exit_code == 0, result.output
    assert (data["from"], data["to"], data["changed"], data["forced"]) == (
        "Discovered",
        "Applied",
        True,
        False,
    )
    assert data["applied_date"] == "2026-12-19"
    assert data["timeline_entry"] == "- **2026-12-19**：状态 Discovered → Applied（官网投递）"
    assert store.calls == [
        {"job_id": LITWARE_ID, "from": "Discovered", "to": "Applied", "note": "官网投递"}
    ]
    assert "手动改" not in vault_io.find_job(vault, LITWARE_ID).path.read_text(encoding="utf-8")


def test_set_status_writes_a_deadline_with_the_status(
    vault: VaultPaths, store: type[FakeStore]
) -> None:
    """`--deadline` / `--deadline-label` land in the same write as the status; a past day is
    fine for a deadline (only `--date` may not be in the future)."""
    run("vault", "set-status", LITWARE_ID, "Applied", "--date", "2026-12-19")
    result, data = run_json(
        "vault", "set-status", LITWARE_ID, "OA",
        "--deadline", "2026-12-01", "--deadline-label", "OA 截止\n90 分钟",
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert (data["changed"], data["deadline_changed"]) == (True, True)
    assert data["next_deadline"] == "2026-12-01"
    assert data["next_deadline_label"] == "OA 截止 90 分钟"  # one line, like every text input
    job = vault_io.find_job(vault, LITWARE_ID).job
    assert (job.status.value, job.next_deadline, job.next_deadline_label) == (
        "OA",
        date(2026, 12, 1),
        "OA 截止 90 分钟",
    )
    assert data["board_refreshed"] is True and data["excel_refreshed"] is True
    human = run("vault", "set-status", LITWARE_ID, "Screen", "--deadline", "2027-01-08")
    assert human.exit_code == 0, human.output
    assert "截止/面试日  2027-01-08" in human.stdout
    job = vault_io.find_job(vault, LITWARE_ID).job
    assert (job.next_deadline, job.next_deadline_label) == (date(2027, 1, 8), None)  # pair


def test_set_status_same_status_with_a_deadline_writes_only_the_deadline(
    vault: VaultPaths, store: type[FakeStore]
) -> None:
    result, data = run_json(
        "vault", "set-status", TAILSPIN_ID, "OA", "--deadline", "2026-12-27",
        "--deadline-label", "OA 截止（延期）",
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert (data["changed"], data["deadline_changed"], data["timeline_entry"]) == (
        False,
        True,
        None,
    )
    assert data["board_refreshed"] is True and data["excel_refreshed"] is True
    job = vault_io.find_job(vault, TAILSPIN_ID).job
    assert (job.status.value, job.next_deadline) == ("OA", date(2026, 12, 27))
    assert store.calls == []  # no status change: no history row
    path = vault.jobs / TAILSPIN_FILE
    before = path.read_bytes()
    again = run(
        "vault", "set-status", TAILSPIN_ID, "OA", "--deadline", "2026-12-27",
        "--deadline-label", "OA 截止（延期）",
    )  # fmt: skip
    assert "截止日也没有变，没有做任何修改" in again.stdout
    assert path.read_bytes() == before
    shown = run("vault", "set-status", TAILSPIN_ID, "OA", "--deadline", "2026-12-28")
    assert "已更新「Tailspin Payments · Senior Backend Engineer, Payments Core」的截止日" in (
        shown.stdout
    )


def test_set_status_deadline_label_needs_a_date(vault: VaultPaths, store: type[FakeStore]) -> None:
    path = vault.jobs / TAILSPIN_FILE
    before = path.read_bytes()
    result, data = run_json("vault", "set-status", TAILSPIN_ID, "Screen", "--deadline-label", "x")
    assert result.exit_code == 2
    error = data["error"]
    assert error["code"] == "deadline_label_without_date"
    assert "--deadline <YYYY-MM-DD>" in error["fix"]
    assert error["details"] == {"option": "--deadline-label"}
    assert path.read_bytes() == before and store.calls == []
    bad = run("vault", "set-status", TAILSPIN_ID, "Screen", "--deadline", "27/12")
    assert bad.exit_code == 2 and "YYYY-MM-DD" in bad.output


def test_a_refused_change_keeps_the_deadline_in_its_commands(
    vault: VaultPaths, store: type[FakeStore]
) -> None:
    path = vault.jobs / TAILSPIN_FILE
    before = path.read_bytes()
    result, data = run_json(
        "vault", "set-status", TAILSPIN_ID, "Tailored", "--deadline", "2026-12-30",
        "--deadline-label", "Onsite 面试",
    )  # fmt: skip
    assert result.exit_code == 1
    extra = "--deadline 2026-12-30 --deadline-label 'Onsite 面试'"
    assert (
        f"`landed vault set-status {TAILSPIN_ID} Tailored --force {extra}`"
        in (data["error"]["fix"])
    )
    assert path.read_bytes() == before  # nothing written, the deadline neither


def test_set_status_refreshes_excel_and_survives_a_locked_tracker(
    vault: VaultPaths, store: type[FakeStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The board and tracker.xlsx are regenerated after the write; `tracker.xlsx` open in
    Excel (Windows: `file_in_use`) is a warning with its fix, the status change stays."""
    from landed_agent import excel_exporter

    vault.tracker_xlsx.unlink(missing_ok=True)
    assert run("vault", "set-status", TAILSPIN_ID, "Screen").exit_code == 0
    assert vault.tracker_xlsx.is_file()

    def locked(_tmp: Path, target: Path) -> None:
        raise vault_io._file_in_use_error(target, PermissionError(13, "in use"))

    monkeypatch.setattr(excel_exporter, "replace_file", locked)
    result, data = run_json("vault", "set-status", TAILSPIN_ID, "Onsite")
    assert result.exit_code == 0, result.output
    assert vault_io.find_job(vault, TAILSPIN_ID).job.status.value == "Onsite"
    assert (data["board_refreshed"], data["excel_refreshed"]) == (True, False)
    assert "tracker.xlsx" in data["excel_warning"]
    [warning] = data["warnings"]
    assert "landed export excel" in warning and "不用重跑这条命令" in warning
    human = run("vault", "set-status", TAILSPIN_ID, "Offer")
    assert human.exit_code == 0, human.output
    assert "! Excel 没有更新：`tracker.xlsx` 正被 Excel 或别的程序打开" in human.stdout
    assert "修复：关闭显示 `tracker.xlsx` 的 Excel" in human.stdout
    assert [p.name for p in vault.exports.glob(".tracker-*")] == []


def test_set_status_same_status_is_noop(vault: VaultPaths, store: type[FakeStore]) -> None:
    path = next(vault.jobs.glob("2026-12-10_Tailspin*.md"))
    before = path.read_bytes()
    result = run("vault", "set-status", TAILSPIN_ID, "OA")
    assert result.exit_code == 0
    assert "已经是 在线测评 OA，没有做任何修改" in result.stdout  # 中文 + English, JSON unchanged
    _, data = run_json("vault", "set-status", TAILSPIN_ID, "oa")
    assert data["changed"] is False and data["timeline_entry"] is None
    assert path.read_bytes() == before
    assert store.calls == [] and store.paths == []


def test_set_status_from_a_terminal_status_shows_the_force_command(
    vault: VaultPaths, store: type[FakeStore]
) -> None:
    assert run("vault", "set-status", WOODGROVE_ID, "Rejected").exit_code == 0
    result, data = run_json("vault", "set-status", WOODGROVE_ID, "Applied")
    assert result.exit_code == 1
    fix = data["error"]["fix"]
    assert "终态" in fix
    assert f"`landed vault set-status {WOODGROVE_ID} Applied --force`" in fix


def test_set_status_force_command_repeats_the_date_and_note(
    vault: VaultPaths, store: type[FakeStore]
) -> None:
    """Round 4: the suggested commands repeat `--date` and `--note` (quoted), each command on
    its own line, so the forced one can be run as it is."""
    args = ("vault", "set-status", TAILSPIN_ID, "Tailored", "--date", "2026-12-18")
    result, data = run_json(*args, "--note", "recruiter's mistake")
    assert result.exit_code == 1
    fix = data["error"]["fix"]
    extra = "--date 2026-12-18 --note 'recruiter'\\''s mistake'"
    assert f"\n`landed vault set-status {TAILSPIN_ID} Tailored --force {extra}`" in fix
    assert f"\n`landed vault set-status {TAILSPIN_ID} Screen {extra}`" in fix
    human = run(*args, "--note", "recruiter's mistake")
    forced = [line for line in human.stderr.splitlines() if "--force --date" in line]
    assert len(forced) == 1 and extra in forced[0]


@pytest.mark.parametrize(
    "note", ["see `x` and more words here", "see \u202ex and more", "two\nlines", "tab\there"]
)
@pytest.mark.parametrize("columns", [64, 66, 68])
def test_set_status_a_note_that_cannot_be_shown_is_named_in_prose(
    vault: VaultPaths, store: type[FakeStore], note: str, columns: int
) -> None:
    """Round 5: a backtick (it would end the code span), a bidi or other format character, or a
    control character in `--note` is left out of the commands, so the forced command stays one
    code span on one line in a narrow terminal. Never a `--note "…"` placeholder: pasted, it
    would be saved as the note; a last line says to add `--note` yourself."""
    args = ("vault", "set-status", TAILSPIN_ID, "Tailored", "--date", "2026-12-18", "--note", note)
    forced = f"landed vault set-status {TAILSPIN_ID} Tailored --force --date 2026-12-18"
    result, data = run_json(*args)
    assert result.exit_code == 1
    fix = data["error"]["fix"]
    assert f"\n`{forced}`" in fix and '--note "' not in fix and "…" not in fix
    assert fix.endswith("\n备注里有反引号或控制字符，没有放进上面的命令：需要时自己加上 --note。")
    human = run(*args, columns=columns)
    lines = [line for line in human.stderr.splitlines() if "--force --date" in line]
    assert len(lines) == 1 and lines[0].rstrip().endswith(f"{forced}`"), human.stderr
    assert "需要时自己加上--note。" in "".join(human.stderr.split()) and "…" not in human.stderr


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
    fix = data["error"]["fix"]  # round 3: the --force advice comes with a --force example
    assert f"`landed vault set-status {TAILSPIN_ID} Screen`" in fix
    assert f"`landed vault set-status {TAILSPIN_ID} Tailored --force`" in fix
    assert run("vault", "set-status", TAILSPIN_ID, "Interviewing").exit_code == 2


def test_set_status_force(vault: VaultPaths, store: type[FakeStore]) -> None:
    path = next(vault.jobs.glob("2026-12-10_Tailspin*.md"))
    old = "- **2026-12-11**：状态 Applied → OA (manual override)"  # written before Stage 9
    text = path.read_text(encoding="utf-8").replace(
        "- **2026-12-11**：", f"{old}\n- **2026-12-11**：", 1
    )
    path.write_text(text, encoding="utf-8")
    result = run("vault", "set-status", TAILSPIN_ID, "Tailored", "--force", "--date", "2026-12-19")
    assert result.exit_code == 0, result.output
    assert "! 这次修改跳过了状态检查，时间线里已注明是手动改的。" in result.stdout
    assert "manual override" not in result.stdout
    content = path.read_text(encoding="utf-8")
    entry = timeline_entries(content)[0]
    assert entry.text == "状态 OA → Tailored（手动改，跳过了状态检查）"
    assert store.calls[0]["note"] == "手动改，跳过了状态检查"
    assert old in content  # history is never rewritten


def test_set_status_takes_its_options_before_the_arguments(
    vault: VaultPaths, store: type[FakeStore]
) -> None:
    """The suggested commands put `--force` / `--date` first, so a `<…>` placeholder can end
    them (pasted, it is a parse error instead of a redirect); typer accepts that order."""
    result = run("vault", "set-status", "--force", "--date", "2026-12-19", TAILSPIN_ID, "Tailored")
    assert result.exit_code == 0, result.output
    path = next(vault.jobs.glob("2026-12-10_Tailspin*.md"))
    entry = timeline_entries(path.read_text(encoding="utf-8"))[0]
    assert (entry.day.isoformat(), entry.text) == (
        "2026-12-19",
        "状态 OA → Tailored（手动改，跳过了状态检查）",
    )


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


def test_set_status_note_is_made_harmless_in_the_timeline(
    vault: VaultPaths, store: type[FakeStore]
) -> None:
    """Fix round (security): `--note` text (often pasted from an email or a web page) cannot
    put HTML, a Dataview query, a wikilink or a tag into the note; older entries stay as written."""
    path = vault.jobs / "2026-12-15_Woodgrove-Bank_Senior-Software-Engineer-Core-Banking.md"
    older = "- **2026-12-15**：发现岗位（来源 Glassdoor），评分 74，B 档"
    note = '<span class="x">text</span> `= this.file.name` [[Secret]] #urgent %%x%% a|b'
    result, data = run_json(
        "vault", "set-status", WOODGROVE_ID, "Applied", "--note", note, "--date", "2026-12-18"
    )
    assert result.exit_code == 0, result.output
    entry = data["timeline_entry"]
    assert entry.startswith("- **2026-12-18**：状态 Tailored → Applied（")
    for bad in ("<", "`", "[[", "]]", "#urgent", "%%", "|", "="):
        assert bad not in entry, bad
    assert "span class" in entry and "Secret" in entry and "urgent" in entry
    text = path.read_text(encoding="utf-8")
    assert entry in text and older in text
    assert store.calls[0]["note"] == note  # the local history keeps the text as typed


def test_set_status_refuses_a_future_date(
    vault: VaultPaths, store: type[FakeStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix round: `--date` after today (LANDED_TIMEZONE) is a usage error; nothing changes."""
    monkeypatch.setattr(cli_vault, "config_today", lambda: date(2026, 12, 19))
    path = vault.jobs / TAILSPIN_FILE
    before = path.read_bytes()
    result, data = run_json("vault", "set-status", TAILSPIN_ID, "Screen", "--date", "2026-12-20")
    assert result.exit_code == 2
    error = data["error"]
    assert error["code"] == "future_date"
    assert "2026-12-20" in error["what"] and "2026-12-19" in error["why"]
    assert "--date" in error["fix"]
    assert error["details"] == {"date": "2026-12-20", "today": "2026-12-19"}
    human = run("vault", "set-status", TAILSPIN_ID, "Screen", "--date", "2027-01-05")
    assert human.exit_code == 2
    assert "还没到" in human.stderr
    assert path.read_bytes() == before
    assert store.calls == [] and store.paths == []
    today = run("vault", "set-status", TAILSPIN_ID, "Screen", "--date", "2026-12-19")
    assert today.exit_code == 0, today.output


@pytest.mark.parametrize(
    ("ref", "status", "shown"),
    [
        (TAILSPIN_ID, "Screen", "从 在线测评 OA 改为 初面 Screen"),
        (TAILSPIN_ID, "Offer", "从 在线测评 OA 改为 已获 Offer"),  # no "Offer Offer"
    ],
)
def test_set_status_human_shows_chinese_and_english(
    vault: VaultPaths, store: type[FakeStore], ref: str, status: str, shown: str
) -> None:
    result = run("vault", "set-status", ref, status, "--force")
    assert result.exit_code == 0, result.output
    assert shown in result.stdout
    assert "Offer Offer" not in result.stdout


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
