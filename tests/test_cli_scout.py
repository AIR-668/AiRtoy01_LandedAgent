"""`landed scout …` end to end on a copy of the example vault (offline, no real scraping)."""

from __future__ import annotations

import functools
import json
import shlex
import shutil
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager, closing
from pathlib import Path
from typing import Any

import pytest
import typer
from typer.testing import CliRunner, Result

from landed_agent import cli_scout, cli_vault, scout, vault_io
from landed_agent.cli import LandedGroup, main
from landed_agent.config import Settings, reset_settings_cache
from landed_agent.dedup_store import DedupStore
from landed_agent.errors import VaultError
from tests.scout_support import (
    FIXTURE,
    FakeJobspy,
    FakeResponses,
    claude_scores,
    fake_llm,
    make_vault,
)

ENV = {"COLUMNS": "200", "NO_COLOR": "1"}


def make_app() -> typer.Typer:
    root = typer.Typer(cls=LandedGroup, no_args_is_help=True, add_completion=False)
    root.callback()(main)
    root.add_typer(cli_scout.app, name="scout")
    root.add_typer(cli_vault.app, name="vault")
    return root


APP = make_app()


def run(*args: str) -> Result:
    return CliRunner().invoke(APP, list(args), env=ENV)


def run_json(*args: str) -> tuple[Result, dict[str, Any]]:
    result = run("--json", *args)
    return result, json.loads(result.stdout)


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    return make_vault(tmp_path, monkeypatch)


@pytest.fixture
def openai_client(monkeypatch: pytest.MonkeyPatch) -> FakeResponses:
    """A configured (fake) OpenAI key and a fake client in place of the real SDK."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-" + "x" * 40)
    reset_settings_cache()
    responses = FakeResponses()
    monkeypatch.setattr(scout, "LLMClient", lambda settings: fake_llm(settings, responses))
    return responses


def at(data: dict[str, Any], key: str) -> Path:
    """A JSON report path (vault-relative POSIX, or absolute outside the vault)."""
    return Path(data["vault"]) / data[key]


def write_scores(data: dict[str, Any]) -> None:
    packet = json.loads(at(data, "packet_path").read_text(encoding="utf-8"))
    at(data, "scores_path").write_text(
        json.dumps(claude_scores(packet), ensure_ascii=False), encoding="utf-8"
    )


def no_trailing_spaces(text: str) -> bool:
    return all(line == line.rstrip() for line in text.splitlines())


# ── run ──────────────────────────────────────────────────────────────────────────────────────


def test_dry_run_json(vault: Settings) -> None:
    result, data = run_json("scout", "run", "--dry-run", "--fixture", str(FIXTURE))
    assert result.exit_code == 0, result.output
    assert data["ok"] is True and data["dry_run"] is True and data["backend"] == "claude"
    assert (data["fetched"], data["filtered_out"], data["duplicates"], data["new"]) == (
        12,
        5,
        2,
        5,
    )
    assert data["top"] == [] and data["created"] == [] and data["packet_path"] is None
    assert len(data["candidates"]) == 5 and data["candidates"][0]["key"]
    assert data["by_tier"] == {"A": 0, "B": 0, "C": 0, "Skip": 0}
    assert data["vault"] == str(vault.paths.root) and data["skipped"] == []
    fabrikam = next(c for c in data["candidates"] if c["company"] == "Fabrikam Cloud")
    assert fabrikam["salary"] == "≈$177k–$208k" and fabrikam["is_remote"] is True
    assert not vault.db_path.exists()


def test_dry_run_human(vault: Settings) -> None:
    result = run("scout", "run", "--dry-run", "--fixture", str(FIXTURE), "--limit", "50")
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "Landed Agent · scout run" in out
    assert "✓ 试运行完成：5 个新岗位待评分（没有写入笔记，也没有标记为已处理）" in out
    assert "  漏斗    抓取 12 → 过滤后 7 → 去重后 5（新岗位）\n" in out
    assert "  过滤掉  职级 2 · 公司黑名单 1 · 薪资 1 · 关键词 1；重复 2\n" in out
    assert "待评分的新岗位（5）" in out and "来源" in out  # 200 columns: the full table
    assert "Contoso Payments" in out and "≈$177k–$208k" in out and "Remote" in out
    assert "  ≈ 按时薪/月薪折算成年薪 · — 表示 JD 没写薪资\n" in out
    # the hint keeps the options of this run (the fixture relative to the working directory)
    assert (
        "  下一步：去掉 --dry-run 正式运行：landed scout run --fixture "
        "tests/fixtures/scout/jobspy_rows.json --limit 50\n"
    ) in out
    assert no_trailing_spaces(out) and result.stderr == ""


@pytest.mark.parametrize(
    ("columns", "has_source", "is_list"), [("110", False, False), ("90", False, True)]
)
def test_dry_run_narrow_terminals(
    vault: Settings, columns: str, has_source: bool, is_list: bool
) -> None:
    env = {**ENV, "COLUMNS": columns}
    result = CliRunner().invoke(
        APP, ["scout", "run", "--dry-run", "--fixture", str(FIXTURE)], env=env
    )
    out = result.stdout
    assert ("来源" in out) is has_source and no_trailing_spaces(out)
    if is_list:  # < 100 columns: two lines per job instead of a table
        assert "  Fabrikam Cloud — Software Engineer II, Platform\n" in out
        assert "    Remote · ≈$177k–$208k · Google\n" in out
        assert "    Seattle, WA · $180k–$230k · LinkedIn\n" in out  # ", USA" is dropped
    else:
        assert "地点" in out and "Seattle, WA" in out


def test_a_long_dry_run_list_names_the_command_for_every_candidate(
    vault: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Docs pass review: 「命令里加 --json」 sent people to `landed scout run … --json` (exit 2:
    --json goes before the subcommand). The hint is the dry run itself with `--json` in place;
    a dry run writes and marks nothing, so running it again is safe."""
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    first = data["rows"][0]
    data["rows"] = [
        {
            **first,
            "id": f"li-{i}",
            "job_url": f"https://www.example.com/jobs/contoso/{i}",
            "job_url_direct": f"https://jobs.example.com/contoso/{i}/apply",
            "company": f"Contoso Unit {i:02d}",
        }
        for i in range(13)
    ]
    (tmp_path / "rows.json").write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    result = run("scout", "run", "--dry-run", "--fixture", "rows.json", "--limit", "50")
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "待评分的新岗位（13）" in out and "Contoso Unit 09" in out and "Unit 10" not in out
    listing = "landed --json scout run --dry-run --fixture rows.json --limit 50"
    assert (
        f"  还有 3 个没列出；看完整列表运行 {listing}（仍是试运行：不写笔记、不标记已处理）\n"
    ) in out
    assert no_trailing_spaces(out)
    again = run(*shlex.split(listing)[1:])
    assert again.exit_code == 0, again.output
    assert len(json.loads(again.stdout)["candidates"]) == 13
    assert not vault.db_path.exists()  # neither run marked anything as seen


def test_dry_run_ascii_fallback(vault: Settings) -> None:
    env = {**ENV, "LANDED_ASCII": "1"}
    result = CliRunner().invoke(
        APP, ["scout", "run", "--dry-run", "--fixture", str(FIXTURE)], env=env
    )
    out = result.stdout
    assert "抓取 12 -> 过滤后 7 -> 去重后 5" in out and "职级 2 | 公司黑名单 1" in out
    assert "~$177k-$208k" in out and "~ 按时薪/月薪折算成年薪 | - 表示 JD 没写薪资" in out
    assert not any(ch in out for ch in "→·—–≈…✓")


def test_claude_run_then_ingest(vault: Settings) -> None:
    result, data = run_json("scout", "run", "--fixture", str(FIXTURE), "--backend", "claude")
    assert result.exit_code == 0, result.output
    assert data["unscored"] == 5 and data["packet_path"].startswith(".landed/scout/")
    assert data["packet_path"].endswith("_packet.json") and at(data, "raw_path").is_file()
    write_scores(data)
    # a vault-relative --packet works from any working directory
    result, ingested = run_json("scout", "ingest", "--packet", data["packet_path"])
    assert result.exit_code == 0, result.output
    assert ingested["by_tier"] == {"A": 1, "B": 2, "C": 1, "Skip": 1}
    assert len(ingested["created"]) == 3 and len(ingested["companies"]) == 3
    assert ingested["companies_created"] == ingested["companies"]
    assert ingested["companies"][0].startswith("03_Companies/")
    # ingest does not know the scrape funnel: null, not 0
    assert [ingested[k] for k in ("queries", "fetched", "filtered_out", "duplicates")] == [
        None,
        None,
        None,
        None,
    ]
    [skipped] = ingested["skipped"]
    assert skipped["company"] == "Northwind Traders" and skipped["tier"] == "Skip"
    assert skipped["hard_stop"] == skipped["reason"]
    assert skipped["reason"].startswith("需要签证担保，但 JD 写明不提供担保")
    top = ingested["top"]
    assert [c["company"] for c in top] == [
        "Contoso Payments",
        "Tailspin Toys",
        "Fabrikam Cloud",
        "Proseware",
    ]
    first = top[0]
    assert first["tier"] == "A" and first["match_score"] == 100
    assert first["scores"] == {"skill": 5, "visa": 5, "salary": 5}
    assert first["job_id"] == ingested["created"][0]
    assert first["note"] == ingested["notes"][first["job_id"]]
    assert (
        first["note"].startswith("02_Jobs/") and (Path(ingested["vault"]) / first["note"]).is_file()
    )
    assert first["salary"] == "$180k–$230k" and first["reason"] == "Contoso Payments 总结"
    assert top[-1]["job_id"] is None and top[-1]["tier"] == "C"
    assert "description" not in json.dumps(top)  # cards never carry the JD


def test_ingest_human_shows_tiers_top_cards_and_tailor(vault: Settings) -> None:
    _, data = run_json("scout", "run", "--fixture", str(FIXTURE))
    write_scores(data)
    result = run(
        "scout", "ingest", "--packet", data["packet_path"], "--scores", data["scores_path"]
    )
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "Landed Agent · scout ingest" in out
    assert "✓ 新增 3 个岗位（A 1 · B 2），已写入 02_Jobs/" in out
    assert "  评级      A 1 · B 2 · C 1 · Skip 1（C 级只记录为已处理，不建笔记）\n" in out
    assert out.count("C 级只记录为已处理") == 1 and "档" not in out
    assert "  公司笔记  新建 3 个：Contoso Payments、Tailspin Toys、Fabrikam Cloud\n" in out
    assert "  忽略      Northwind Traders — 需要签证担保，但 JD 写明不提供担保" in out
    assert "  Top 4\n" in out
    assert "    [A] 100  Contoso Payments — Senior Backend Engineer, Payments\n" in out
    assert "             Seattle, WA · $180k–$230k · LinkedIn\n" in out
    assert "             02_Jobs/" in out
    assert "    [C]  60  Proseware — Backend Engineer, Billing\n" in out
    assert "漏斗" not in out and "评分包" not in out  # ingest knows neither
    assert "  下一步：/tailor contoso-payments-" in out and "为最匹配的岗位定制简历" in out
    assert no_trailing_spaces(out)
    again = run("scout", "ingest", "--packet", data["packet_path"])
    assert "✓ 这个评分包已入库过：5 个岗位都已处理，没有新建笔记" in again.stdout


def test_a_job_you_already_track_is_never_filed_again(vault: Settings) -> None:
    """`vault new-job` never marks a job seen. When /scout finds that posting again, your note
    (here Applied) is marked seen with its job ID and left untouched: not 新增, not in Top, no
    /tailor hint and no 「/scout 发现岗位」 entry in its timeline."""
    made, job = run_json(
        "vault",
        "new-job",
        "--company",
        "Contoso Payments",
        "--role",
        "Senior Backend Engineer, Payments",
        "--url",
        "https://jobs.example.com/contoso/1001/apply",
    )
    assert made.exit_code == 0, made.output
    job_id = job["job_id"]
    for status in ("Tailored", "Applied"):
        moved = run("vault", "set-status", job_id, status)
        assert moved.exit_code == 0, moved.output
    record = vault_io.find_job(vault.paths, job_id)
    before = record.path.read_text(encoding="utf-8")
    _, data = run_json("scout", "run", "--fixture", str(FIXTURE), "--backend", "claude")
    write_scores(data)
    result, ingested = run_json("scout", "ingest", "--packet", data["packet_path"])
    assert result.exit_code == 0, result.output
    assert job_id not in ingested["created"] and len(ingested["created"]) == 2
    assert ingested["by_tier"] == {"A": 0, "B": 2, "C": 1, "Skip": 1}
    assert ingested["tracked"] == {job_id: record.path.relative_to(vault.paths.root).as_posix()}
    assert all(card["job_id"] != job_id for card in ingested["top"])
    assert "Contoso Payments" not in [card["company"] for card in ingested["top"]]
    assert record.path.read_text(encoding="utf-8") == before  # untouched: no /scout entry
    with closing(sqlite3.connect(vault.db_path)) as db:  # marked seen, linked to your note
        rows = db.execute("SELECT job_id FROM jobs_seen WHERE company LIKE 'Contoso%'").fetchall()
    assert rows == [(job_id,)]
    again = run("scout", "ingest", "--packet", data["packet_path"])
    assert "这个评分包已入库过" in again.stdout


def test_a_tracked_job_in_the_human_report(vault: Settings) -> None:
    made, job = run_json(
        "vault",
        "new-job",
        "-c",
        "Contoso Payments",
        "-r",
        "Senior Backend Engineer, Payments",
        "--url",
        "https://www.example.com/jobs/contoso/1001",  # the listing URL works too
    )
    assert made.exit_code == 0, made.output
    _, data = run_json("scout", "run", "--fixture", str(FIXTURE), "--backend", "claude")
    write_scores(data)
    out = run("scout", "ingest", "--packet", data["packet_path"]).stdout
    assert "✓ 新增 2 个岗位（B 2），已写入 02_Jobs/" in out
    assert f"  已有笔记  {job['job_id']}（你已经在跟进，没有改动）\n" in out
    assert "[A] 100  Contoso" not in out and f"/tailor {job['job_id']}" not in out
    assert "  下一步：/tailor tailspin-toys-" in out


def test_an_ingest_of_only_jobs_you_track(vault: Settings) -> None:
    """One sentence for it (no repeat in the rows) and 下一步 is your note."""
    made, job = run_json(
        "vault", "new-job", "-c", "Contoso Payments", "-r", "Senior Backend Engineer, Payments"
    )  # no --url: the same company + title is enough
    assert made.exit_code == 0, made.output
    _, data = run_json("scout", "run", "--fixture", str(FIXTURE), "--backend", "claude")
    path = at(data, "packet_path")
    packet = json.loads(path.read_text(encoding="utf-8"))
    packet["jobs"] = [e for e in packet["jobs"] if e["job"]["company"] == "Contoso Payments"]
    path.write_text(json.dumps(packet, ensure_ascii=False), encoding="utf-8")
    write_scores(data)
    out = run("scout", "ingest", "--packet", data["packet_path"]).stdout
    assert "✓ 没有新岗位：找到的 1 个岗位都已有你的笔记\n" in out
    assert f"  已有笔记  {job['job_id']}（你已经在跟进，没有改动）\n" in out
    assert out.count("已经在跟进") == 1
    assert f"  下一步：landed vault show {job['job_id']} 查看你已有的笔记\n" in out


def test_an_ingest_after_the_seen_store_was_lost_names_your_notes(vault: Settings) -> None:
    """The notes are in the vault but the seen DB is gone: not 「这个评分包已入库过」 (the store
    knows nothing), but the notes the vault has; `in_vault` apart from `already_seen`."""
    _, data = run_json("scout", "run", "--fixture", str(FIXTURE), "--backend", "claude")
    path = at(data, "packet_path")
    packet = json.loads(path.read_text(encoding="utf-8"))
    keep = {"Contoso Payments", "Fabrikam Cloud"}  # A and B: each gets a note
    packet["jobs"] = [e for e in packet["jobs"] if e["job"]["company"] in keep]
    path.write_text(json.dumps(packet, ensure_ascii=False), encoding="utf-8")
    write_scores(data)
    _, first = run_json("scout", "ingest", "--packet", data["packet_path"])
    assert len(first["created"]) == 2
    vault.db_path.unlink()
    out = run("scout", "ingest", "--packet", data["packet_path"]).stdout
    assert "✓ 没有新岗位：找到的 2 个岗位都已有你的笔记\n" in out
    assert "已入库过" not in out
    # the rows count what the headline counts: 2 notes, under 已有笔记 (not 已处理过)
    assert "  已有笔记  2 个之前由 /scout 建好（没有改动）\n" in out and "已处理过" not in out
    vault.db_path.unlink()
    _, again = run_json("scout", "ingest", "--packet", data["packet_path"])
    assert again["in_vault"] == 2 and again["already_seen"] == 0 and again["created"] == []
    third = run("scout", "ingest", "--packet", data["packet_path"]).stdout
    assert "这个评分包已入库过：2 个岗位都已处理" in third  # now the seen store knows them


def test_ingest_with_notes_that_fail_is_a_warning(
    vault: Settings, readonly_folder: Callable[[Path], AbstractContextManager[None]]
) -> None:
    """Notes that cannot be written are counted (`failed`) and the headline says so (!)."""
    _, data = run_json("scout", "run", "--fixture", str(FIXTURE), "--backend", "claude")
    write_scores(data)
    with readonly_folder(vault.paths.companies):
        result = run("scout", "ingest", "--packet", data["packet_path"])
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "! 3 个 A/B 岗位的笔记没写完（另有 2 个 C / Skip 已处理）\n" in out
    assert "评分完成" not in out and "✓" not in out
    assert out.count("的岗位笔记已写入 `02_Jobs/") == 3 and out.count("公司笔记没写成") == 3
    assert (
        "  下一步：按上面的提示处理后重新运行 landed scout ingest --packet "
        f"{data['packet_path']}，没写完的笔记会接着写完\n"
    ) in out
    retry, ingested = run_json("scout", "ingest", "--packet", data["packet_path"])
    assert retry.exit_code == 0 and ingested["failed"] == 0 and len(ingested["created"]) == 3


def test_notes_filed_next_to_one_that_failed_keep_the_retry(
    vault: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two notes filed, Contoso's company note not written: 下一步 is still /tailor, and a hint
    line under it names the rerun that finishes Contoso's note."""
    original = vault_io.ensure_company_note

    def contoso_fails(paths: Any, name: str, **kwargs: Any) -> Any:
        if name == "Contoso Payments":
            raise VaultError("磁盘已满。", why="test", fix="test")
        return original(paths, name, **kwargs)

    monkeypatch.setattr(vault_io, "ensure_company_note", contoso_fails)
    _, data = run_json("scout", "run", "--fixture", str(FIXTURE), "--backend", "claude")
    write_scores(data)
    # 80 columns: the rerun command (ld.cmd) starts its own hint line, whole
    narrow = {**ENV, "COLUMNS": "80"}
    out = CliRunner().invoke(APP, ["scout", "ingest", "--packet", data["packet_path"]], env=narrow)
    lines = out.stdout.splitlines()
    assert "! 新增 2 个岗位（B 2），已写入 02_Jobs/；1 个 A/B 岗位的笔记没写完" in lines
    assert any(line.startswith("  下一步：/tailor tailspin-toys-") for line in lines)
    at_hint = lines.index("          没写完的笔记：按上面的提示处理后重新运行")
    command = f"landed scout ingest --packet {data['packet_path']}"
    assert lines[at_hint + 1].startswith(f"          {command}，")
    monkeypatch.setattr(vault_io, "ensure_company_note", original)
    _, ingested = run_json("scout", "ingest", "--packet", data["packet_path"])
    assert [job_id.split("-")[0] for job_id in ingested["created"]] == ["contoso"]


def test_claude_run_human_points_to_ingest(vault: Settings) -> None:
    result = run("scout", "run", "--fixture", str(FIXTURE))
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "✓ 已生成评分包：5 个新岗位等待 Claude 评分" in out
    assert "  漏斗    抓取 12 → 过滤后 7 → 去重后 5（新岗位） → 待评分 5\n" in out
    assert "  评分包  .landed/scout/" in out and "_packet.json" in out
    assert "  下一步：在 Claude Code 中运行 /scout 完成评分" in out
    assert "landed scout ingest --packet .landed/scout/" in out and "--scores" not in out
    assert no_trailing_spaces(out)


def test_openai_run_json_and_human(vault: Settings, openai_client: FakeResponses) -> None:
    result, data = run_json("scout", "run", "--fixture", str(FIXTURE))
    assert result.exit_code == 0, result.output
    assert data["backend"] == "openai" and data["cost_usd"] > 0 and data["model"]
    assert len(data["created"]) == 3 and data["scoring_error"] is None
    assert len(openai_client.calls) == 1


def test_openai_human_with_budget_stop(vault: Settings, openai_client: FakeResponses) -> None:
    openai_client.fail_on = {1}
    result = run("scout", "run", "--fixture", str(FIXTURE))
    assert result.exit_code == 0, result.output
    out = result.stdout + result.stderr
    assert "OpenAI 评分中断" in out
    assert "其余岗位已放进评分包" in out


def test_openai_backend_without_key(vault: Settings) -> None:
    result, data = run_json("scout", "run", "--backend", "openai", "--fixture", str(FIXTURE))
    assert result.exit_code == 1
    assert data["ok"] is False and data["error"]["code"] == "llm_unavailable"


def test_missing_preferences(vault: Settings) -> None:
    vault.paths.job_preferences.unlink()
    result, data = run_json("scout", "run", "--fixture", str(FIXTURE))
    assert result.exit_code == 1 and data["error"]["code"] == "vault_error"


def test_usage_errors(vault: Settings, tmp_path: Path) -> None:
    assert run("scout", "run", "--limit", "0").exit_code == 2
    assert run("scout", "run", "--backend", "gemini").exit_code == 2
    assert run("scout", "run", "--fixture", str(tmp_path / "none.json")).exit_code == 2
    assert run("scout", "ingest").exit_code == 2


def test_live_scrape_human_reports_site_failures(
    vault: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeJobspy(fail={"linkedin": "429 Client Error: Too Many Requests"})
    monkeypatch.setattr("landed_agent.scraper_jobs._default_scrape_fn", lambda: fake)
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr(
        cli_scout,
        "run_scout",
        functools.partial(scout.run_scout, sleep=sleep, clock=lambda: now[0]),
    )
    result = run("scout", "run", "--dry-run")
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "! 试运行完成：" in out  # a partial failure is a warning result line, not ✓
    assert out.count("LinkedIn") == 1  # one merged line per failing site
    assert (
        "  ! LinkedIn 抓取失败：429 Client Error: Too Many Requests"
        "（2 次搜索失败，其余 4 次已跳过）\n"
    ) in out
    assert out.count("修复：") == 1 and "其他站点不受影响" in out
    assert "连续失败" not in out
    # scraper failures are INFO logs: nothing in English on stderr without --verbose
    assert "WARNING" not in result.stderr and "Scrape failed" not in result.stderr
    assert len(fake.calls) > 0 and now[0] > 0  # rate limited on the fake clock, never slept
    on_tty = CliRunner().invoke(
        APP, ["scout", "run", "--dry-run"], env={**ENV, "TTY_COMPATIBLE": "1"}
    )
    assert on_tty.exit_code == 0 and "! 试运行完成：" in on_tty.stdout  # with the progress bar


def test_all_sites_failing_is_an_error(vault: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeJobspy(fail=dict.fromkeys(("linkedin", "indeed", "google"), "blocked"))
    monkeypatch.setattr("landed_agent.scraper_jobs._default_scrape_fn", lambda: fake)
    monkeypatch.setattr(
        cli_scout,
        "run_scout",
        functools.partial(scout.run_scout, sleep=lambda _: None, clock=lambda: 0.0),
    )
    result, data = run_json("scout", "run")
    assert result.exit_code == 1 and data["error"]["code"] == "external_service"
    assert (
        data["error"]["details"]["errors"]["indeed"] == "blocked（2 次搜索失败，其余 4 次已跳过）"
    )
    assert data["error"]["why"].startswith("LinkedIn、Indeed、Google 都返回「blocked」")


# ── score / ingest ───────────────────────────────────────────────────────────────────────────


def raw_file(vault: Settings) -> str:
    _, data = run_json("scout", "run", "--fixture", str(FIXTURE))
    return str(data["raw_path"])


def test_score_claude(vault: Settings, tmp_path: Path) -> None:
    raw = raw_file(vault)  # vault-relative, as the JSON reports it
    assert raw.startswith(".landed/scout/")
    out = tmp_path / "x_packet.json"
    result, data = run_json("scout", "score", raw, "--backend", "claude", "--out", str(out))
    assert result.exit_code == 0, result.output
    assert data["packet_path"] == str(out) and data["unscored"] == 5
    assert data["scores_path"] == str(tmp_path / "x_scores.json")
    human = run("scout", "score", raw, "--backend", "claude")
    assert "评分包：5 个" in human.stdout
    assert "  下一步：" in human.stdout and "landed scout ingest --packet " in human.stdout
    wide = {**ENV, "COLUMNS": str(400 + 2 * len(str(tmp_path)))}
    outside = CliRunner().invoke(
        APP,
        ["scout", "score", raw, "--backend", "claude", "--out", str(tmp_path / "y.json")],
        env=wide,
    )
    # ingest cannot find a scores file outside the vault by itself: the hint names it
    assert f"--scores {shlex.quote(str(tmp_path / 'y_scores.json'))}" in outside.stdout


def test_score_out_cannot_overwrite_a_note(vault: Settings) -> None:
    raw = raw_file(vault)
    note = sorted(vault.paths.jobs.glob("2026-*.md"))[0]
    before = note.read_bytes()
    for out in (note, note.with_suffix(".json")):
        result, data = run_json("scout", "score", raw, "--backend", "claude", "--out", str(out))
        assert result.exit_code == 1 and data["error"]["code"] == "vault_error", out
    assert note.read_bytes() == before and not note.with_suffix(".json").exists()


def test_missing_inputs_name_the_newest_packet(vault: Settings) -> None:
    result, data = run_json("scout", "ingest", "--packet", "nope.json")
    assert result.exit_code == 1 and data["error"]["code"] == "file_not_found"
    assert data["error"]["what"] == "找不到评分包 `nope.json`。"
    assert data["error"]["fix"] == "先运行 `landed scout run --backend claude` 生成评分包。"
    assert "landed scout run --backend claude" in data["error"]["why"]
    _, run_data = run_json("scout", "run", "--fixture", str(FIXTURE))
    _, data = run_json("scout", "ingest", "--packet", "nope.json")
    assert f"landed scout ingest --packet {run_data['packet_path']}" in data["error"]["fix"]
    result, data = run_json("scout", "score", "missing_raw.json")
    assert result.exit_code == 1 and data["error"]["code"] == "file_not_found"
    assert "missing_raw.json" in data["error"]["what"]
    human = run("scout", "ingest", "--packet", "nope.json")
    assert human.exit_code == 1 and "找不到评分包" in human.stderr


def test_score_openai_then_ingest(vault: Settings, openai_client: FakeResponses) -> None:
    raw = raw_file(vault)  # with a key, `run` already scored: use the raw file again
    with DedupStore(vault.db_path) as store:
        assert store.stats()["jobs_seen"] == 5
    result = run("scout", "score", raw)
    assert result.exit_code == 0, result.output
    assert "✓ 已用 OpenAI 评分 5 个岗位（还没有写入 vault）" in result.stdout
    assert "评级" in result.stdout and "A 1 · B 2 · C 1 · Skip 1" in result.stdout
    _, data = run_json("scout", "score", raw)
    assert data["backend"] == "openai" and data["scored"] == 5
    result, ingested = run_json("scout", "ingest", "--packet", data["packet_path"])
    assert result.exit_code == 0 and ingested["already_seen"] == 5 and ingested["created"] == []


def test_ingest_invalid_scores_exit_4(vault: Settings) -> None:
    _, data = run_json("scout", "run", "--fixture", str(FIXTURE))
    at(data, "scores_path").write_text('{"k": {"skill": 0}}', encoding="utf-8")
    result, error = run_json("scout", "ingest", "--packet", data["packet_path"])
    assert result.exit_code == 4 and error["error"]["code"] == "schema_invalid"
    assert error["error"]["details"]["problems"]
    assert error["error"]["what"].startswith("评分文件有 ")
    assert f"landed scout ingest --packet {data['packet_path']}" in error["error"]["fix"]


def test_ingest_without_scores_file(vault: Settings) -> None:
    _, data = run_json("scout", "run", "--fixture", str(FIXTURE))
    result, error = run_json("scout", "ingest", "--packet", data["packet_path"])
    assert result.exit_code == 1 and error["error"]["code"] == "file_not_found"


# ── next steps that work (Stage 9 UX fixes) ─────────────────────────────────────────────────


def _hinted_ingest(stdout: str) -> list[str]:
    """The argv of the ingest command that `scout score`'s 下一步 names."""
    line = next(line for line in stdout.splitlines() if line.startswith("  下一步："))
    assert "Claude Code" in line.split("landed scout ingest")[0], line  # score first
    command = "landed scout ingest" + line.split("landed scout ingest", 1)[1]
    return shlex.split(command)[1:]


@pytest.mark.parametrize("where", ["default", "outside", "state"])
def test_score_next_step_scores_with_claude_then_ingests(
    vault: Settings, tmp_path: Path, where: str
) -> None:
    """`scout score --backend claude` says to score with Claude first, then names an ingest
    command that works as printed (also with `--out` outside the vault)."""
    raw = raw_file(vault)
    out = {
        "default": [],
        "outside": ["--out", str(tmp_path / "elsewhere" / "p.json")],
        "state": ["--out", str(vault.paths.state_dir / "mine" / "p.json")],
    }[where]
    wide = {**ENV, "COLUMNS": str(400 + 2 * len(str(tmp_path)))}
    args = ["scout", "score", raw, "--backend", "claude", *out]
    human = CliRunner().invoke(APP, args, env=wide)
    assert human.exit_code == 0, human.output
    argv = _hinted_ingest(human.stdout)
    packet_path = Path(argv[argv.index("--packet") + 1])
    packet = json.loads((vault.paths.root / packet_path).read_text(encoding="utf-8"))
    Path(packet["scores_path"]).write_text(  # what Claude Code does with the packet
        json.dumps(claude_scores(packet), ensure_ascii=False), encoding="utf-8"
    )
    result, ingested = run_json(*argv)
    assert result.exit_code == 0, result.output
    assert len(ingested["created"]) == 3 and ingested["by_tier"]["A"] == 1


def test_score_openai_next_step_is_the_ingest_command(
    vault: Settings, openai_client: FakeResponses
) -> None:
    raw = raw_file(vault)
    human = run("scout", "score", raw)
    line = next(line for line in human.stdout.splitlines() if line.startswith("  下一步："))
    assert line.startswith("  下一步：landed scout ingest --packet ")


def test_scout_run_with_the_example_preferences_explains_the_fix(vault: Settings) -> None:
    profile = vault.paths.job_preferences.parent
    shutil.copyfile(profile / "Job_Preferences.example.md", vault.paths.job_preferences)
    result, data = run_json("scout", "run", "--dry-run")
    assert result.exit_code == 1 and data["error"]["code"] == "example_preferences"
    human = run("scout", "run")
    assert human.exit_code == 1
    assert human.stderr.splitlines()[0] == "✗ 求职偏好还是示例内容"
    assert "仍用示例的关键词和城市（虚构候选人）" in human.stderr
    assert "landed doctor" in human.stderr
    ok, demo = run_json("scout", "run", "--fixture", str(FIXTURE))  # the offline demo still runs
    assert ok.exit_code == 0 and demo["new"] == 5


def test_the_notes_row_counts_yours_and_the_ones_scout_filed() -> None:
    report = scout.ScoutReport(tracked={"contoso-x": "02_Jobs/x.md"}, in_vault=2)
    assert cli_scout._tracked(report) == (
        "contoso-x（你已经在跟进，没有改动）；另有 2 个之前由 /scout 建好（没有改动）"
    )
