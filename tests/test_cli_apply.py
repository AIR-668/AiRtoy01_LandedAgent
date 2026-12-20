"""`landed chrome …` / `landed apply …`: exit codes, JSON envelope, the review screen (offline)."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import typer
from rich.text import Text
from typer.testing import CliRunner, Result

from landed_agent import auto_applier as aa
from landed_agent import cli_apply, vault_io
from landed_agent.auto_applier import (
    AbortResult,
    ApplyPlan,
    ApplyResult,
    ChromeStatus,
    DraftAnswer,
    PreflightCheck,
    ReviewPacket,
)
from landed_agent.cli import LandedGroup, main
from landed_agent.config import Settings, VaultPaths, get_settings, reset_settings_cache
from landed_agent.errors import LandedError
from landed_agent.form_filler import FieldIssue, FilledField, OpenAnswer, OpenQuestion
from landed_agent.schemas import JobStatus
from landed_agent.submit_guard import ApplyState, ReviewReason, SubmitBlockedError
from tests.apply_support import (
    JOB_ID,
    CdpChrome,
    FakeSite,
    can_inspect_processes,
    cdp_chrome_session,
    enable_auto_mode,
    make_apply_vault,
    no_process_inspection,
    page_on,
    real_listening_commands,
    write_receipt,
)
from tests.local_ports import require_local_ports

ENV = {"COLUMNS": "200", "NO_COLOR": "1"}
NONCE = "nonce-" + "q" * 20
NOW = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)


def make_app() -> typer.Typer:
    root = typer.Typer(cls=LandedGroup, no_args_is_help=True, add_completion=False)
    root.callback()(main)
    root.add_typer(cli_apply.chrome_app, name="chrome")
    root.add_typer(cli_apply.apply_app, name="apply")
    return root


APP = make_app()


def run(*args: str, stdin: str | None = None) -> Result:
    return CliRunner().invoke(APP, list(args), env=ENV, input=stdin)


def run_json(*args: str) -> tuple[Result, dict[str, Any]]:
    result = run("--json", *args)
    return result, json.loads(result.stdout)


def make_packet(**overrides: Any) -> ReviewPacket:
    data: dict[str, Any] = {
        "job_id": JOB_ID,
        "company": "Litware Cloud",
        "role": "Software Engineer II, Storage Services",
        "apply_url": "https://apply.example.test/jobs/1",
        "page_url": "https://apply.example.test/jobs/1",
        "state": ApplyState.REVIEW_REQUIRED,
        "mode": "assist",
        "engine": "playwright",
        "reasons": [ReviewReason.FINAL_SUBMIT, ReviewReason.OPEN_QUESTION],
        "hard_reasons": [],
        "reason_labels": ["最终提交前需要你确认", "有开放式问题需要你确认答案"],
        "fields": [
            FilledField(
                ref="1",
                key="first_name",
                label="First Name",
                value="Avery",
                source="profile",
                kind="text",
                required=True,
            ),
            FilledField(
                ref="3",
                key="email",
                label="Email",
                value="av***@example.com",
                source="profile",
                kind="text",
                required=True,
            ),
            FilledField(
                ref="4", key="phone", label="Phone", value="***-0142", source="profile", kind="text"
            ),
        ],
        "unfilled_required": [],
        "open_questions": [
            OpenQuestion(
                key="question_why_us",
                ref="9",
                label="Why Litware?",
                required=True,
                kind="why_company",
                max_length=1500,
            )
        ],
        "drafts": [
            DraftAnswer(
                key="question_why_us",
                question="Why Litware?",
                text="Relevant experience:\n- Built storage services.",
                source_fact_ids=["exp.northwind.2023.1"],
                method="template",
                notes=["草稿只摘录了母版简历里的原句。"],
            )
        ],
        "resume_pdf": "99_Attachments/Resumes/2026-12-19_Litware.pdf",
        "file_uploaded": True,
        "submit_button": "Submit Application",
        "screenshot": f".landed/apply/{JOB_ID}/review.png",
        "packet_path": f".landed/apply/{JOB_ID}/packet.json",
        "created_at": NOW,
        "nonce_expires_at": NOW + timedelta(minutes=30),
        "nonce": NONCE,
    }
    data.update(overrides)
    return ReviewPacket.model_validate(data)


def make_result(state: ApplyState = ApplyState.SUBMITTED, **overrides: Any) -> ApplyResult:
    data: dict[str, Any] = {
        "job_id": JOB_ID,
        "state": state,
        "confirmed": state is ApplyState.SUBMITTED,
        "status": "Applied" if state is ApplyState.SUBMITTED else "Tailored",
        "receipt_png": f"99_Attachments/Receipts/{JOB_ID}/receipt.png",
        "receipt_txt": f"99_Attachments/Receipts/{JOB_ID}/receipt.txt",
    }
    data.update(overrides)
    return ApplyResult.model_validate(data)


class Backend:
    """Records calls to the auto_applier functions the CLI uses."""

    def __init__(self, packets: list[ReviewPacket] | None = None) -> None:
        self.packets = packets or [make_packet()]
        self.starts: list[dict[str, Any]] = []
        self.submits: list[dict[str, Any]] = []
        self.aborts: list[str] = []
        self.result = make_result()

    def start(self, _settings: Settings, ref: str, **options: Any) -> ReviewPacket:
        self.starts.append({"ref": ref, **options})
        return self.packets[min(len(self.starts), len(self.packets)) - 1]

    def submit(self, _settings: Settings, ref: str, **kwargs: Any) -> ApplyResult:
        self.submits.append({"ref": ref, **kwargs})
        return self.result

    def abort(self, _settings: Settings, ref: str) -> AbortResult:
        self.aborts.append(ref)
        return AbortResult(
            job_id=JOB_ID, aborted=True, state=ApplyState.ABORTED, note="已放弃，没有提交"
        )


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> VaultPaths:
    return make_apply_vault(tmp_path, monkeypatch)


@pytest.fixture(autouse=True)
def _no_process_inspection(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests never run lsof / ps; the tests on the test Chromium put them back."""
    no_process_inspection(monkeypatch)


@pytest.fixture
def backend(vault: VaultPaths, monkeypatch: pytest.MonkeyPatch) -> Backend:
    fake = Backend()
    monkeypatch.setattr(cli_apply, "start_application", fake.start)
    monkeypatch.setattr(cli_apply, "submit_application", fake.submit)
    monkeypatch.setattr(cli_apply, "abort_application", fake.abort)
    return fake


@pytest.fixture
def tty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_apply, "interactive", lambda: True)


# ── start: no TTY → exit 5 with the packet ──────────────────────────────────────────────────


def test_start_json_exits_5_with_packet_and_nonce(backend: Backend) -> None:
    result, body = run_json("apply", "start", JOB_ID, "--answer", "question_why_us=Because.")
    assert result.exit_code == 5
    assert body["ok"] is False
    assert body["error"]["code"] == "review_required"
    packet = body["error"]["details"]["packet"]
    assert packet["nonce"] == NONCE
    assert packet["state"] == "REVIEW_REQUIRED"
    assert "avery.lin@example.com" not in result.stdout
    assert backend.starts[0]["answers"] == {"question_why_us": "Because."}
    assert backend.starts[0]["use_llm"] is True
    assert backend.submits == []


def test_start_without_tty_never_prompts(backend: Backend) -> None:
    result = run("apply", "start", JOB_ID, "--no-llm", "--use-drafts", "--reload", stdin="1\n")
    assert result.exit_code == 5
    assert backend.submits == []
    assert backend.starts[0] | {"answers": {}} == {
        "ref": JOB_ID,
        "engine": None,
        "answers": {},
        "use_drafts": True,
        "reload": True,
        "use_llm": False,
    }


def test_bad_answer_option_is_a_usage_error(backend: Backend) -> None:
    result = run("apply", "start", JOB_ID, "--answer", "no-equals-sign")
    assert result.exit_code == 2
    assert backend.starts == []


def test_parse_answers() -> None:
    assert cli_apply.parse_answers(["a=1", " b = two words ", "c="]) == {
        "a": "1",
        "b": "two words",
        "c": "",
    }
    with pytest.raises(typer.BadParameter):
        cli_apply.parse_answers(["=x"])


# ── start: the interactive review screen ────────────────────────────────────────────────────


@pytest.mark.usefixtures("tty")
def test_review_screen_and_submit(backend: Backend) -> None:
    result = run("apply", "start", JOB_ID, stdin="1\n")
    assert result.exit_code == 0, result.output
    out = result.output
    for text in (
        "需要你确认：即将提交申请",
        "将要做什么",
        "已填字段一览",
        "待你回答",
        "草稿：摘录母版简历原句",
        "截图",
        "如何取消",
        "1 提交   2 修改   3 放弃（默认）",
        "请选择 [1/2/3] (3)",
        "av***@example.com",
        "***-0142",
        "Built storage services.",
        "已提交，招聘网站显示了确认页面",
        "/sync-gmail",
    ):
        assert text in out, text
    assert "avery.lin@example.com" not in out
    assert backend.submits == [{"ref": JOB_ID, "nonce": NONCE}]


@pytest.mark.usefixtures("tty")
def test_enter_means_abort(backend: Backend) -> None:
    result = run("apply", "start", JOB_ID, stdin="\n")
    assert result.exit_code == 0, result.output
    assert backend.aborts == [JOB_ID]
    assert backend.submits == []
    assert "已放弃" in result.output


@pytest.mark.usefixtures("tty")
def test_edit_rescans_with_drafts_then_abort(backend: Backend) -> None:
    result = run("apply", "start", JOB_ID, stdin="2\ny\n\n3\n")
    assert result.exit_code == 0, result.output
    assert [s["use_drafts"] for s in backend.starts] == [False, True]
    assert backend.starts[1]["reload"] is False
    assert backend.aborts == [JOB_ID]
    assert backend.submits == []


@pytest.mark.usefixtures("tty")
def test_submit_is_not_offered_without_a_final_button(backend: Backend) -> None:
    backend.packets = [make_packet(submit_button=None, reasons=[ReviewReason.OPEN_QUESTION])]
    result = run("apply", "start", JOB_ID, stdin="1\n3\n")
    assert result.exit_code == 0, result.output
    assert "不能提交" in result.output
    assert backend.submits == []
    assert backend.aborts == [JOB_ID]


@pytest.mark.usefixtures("tty")
def test_review_screen_lists_fields_to_fix(backend: Backend) -> None:
    issue = FieldIssue(
        ref="8", label="What is your favorite robot?", kind="text", required=True, reason="unknown"
    )
    backend.packets = [
        make_packet(
            unfilled_required=[issue],
            hard_reasons=[ReviewReason.UNKNOWN_REQUIRED_FIELD],
            warnings=["Applicant_Profile.json 还是示例数据（example.com）"],
            profile_example=True,
        )
    ]
    result = run("apply", "start", JOB_ID, stdin="3\n")
    out = result.output
    assert "未填的必填项" in out
    assert "What is your favorite robot?" in out
    assert "需要你先在 Chrome 窗口里处理：还有必填项没填" in out
    assert "你现在要做" in out and "做完后选 2 重新检查" in out
    # round 3: a disabled entry says why; 注意 drops what 「你现在要做」 already says
    assert "1 提交（暂不可用：先在 Chrome 窗口里处理、申请资料还是示例）" in out
    assert "示例数据" not in out
    # round 4: no half-width space after the full-width 「）」
    assert "申请资料还是示例：把 Applicant_Profile.json（路径见下方）换成你" in out
    assert "（路径见下方） " not in out
    assert "  申请资料  vault/01_Profile_Base/Applicant_Profile.json\n" in out  # whole, below


@pytest.mark.usefixtures("tty")
def test_unconfirmed_submit_from_the_review_exits_5(backend: Backend) -> None:
    backend.result = make_result(ApplyState.SUBMITTED_UNCONFIRMED, evidence_png="x.png")
    result = run("apply", "start", JOB_ID, stdin="1\n")
    assert result.exit_code == 5


def test_auto_mode_submits_a_spotless_form(
    backend: Backend, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    enable_auto_mode(monkeypatch)
    backend.packets = [
        make_packet(mode="auto", auto_submit_ready=True, reasons=[ReviewReason.FINAL_SUBMIT])
    ]
    result, body = run_json("apply", "start", JOB_ID)
    assert result.exit_code == 0
    assert body["auto_submitted"] is True
    assert backend.submits == [{"ref": JOB_ID, "nonce": NONCE, "decided_by": "auto"}]


def test_assist_mode_ignores_auto_ready(backend: Backend) -> None:
    backend.packets = [make_packet(auto_submit_ready=True)]
    result, _body = run_json("apply", "start", JOB_ID)
    assert result.exit_code == 5
    assert backend.submits == []


# ── submit / abort ──────────────────────────────────────────────────────────────────────────


def test_submit_success(backend: Backend) -> None:
    result, body = run_json("apply", "submit", JOB_ID, "--nonce", NONCE)
    assert result.exit_code == 0
    assert body["ok"] is True
    assert body["state"] == "SUBMITTED"
    assert backend.submits == [{"ref": JOB_ID, "nonce": NONCE}]


@pytest.mark.parametrize(
    ("state", "code"),
    [
        (ApplyState.SUBMITTED_UNCONFIRMED, "submit_unconfirmed"),
        (ApplyState.REVIEW_REQUIRED, "review_required"),
    ],
)
def test_submit_without_confirmation_exits_5(
    backend: Backend, state: ApplyState, code: str
) -> None:
    backend.result = make_result(state, reasons=[ReviewReason.CAPTCHA])
    result, body = run_json("apply", "submit", JOB_ID, "--nonce", NONCE)
    assert result.exit_code == 5
    assert body["error"]["code"] == code
    assert body["error"]["details"]["result"]["state"] == state.value


def test_submit_needs_a_nonce(backend: Backend) -> None:
    result = run("apply", "submit", JOB_ID)
    assert result.exit_code == 2
    assert backend.submits == []


def test_abort(backend: Backend) -> None:
    result, body = run_json("apply", "abort", JOB_ID)
    assert result.exit_code == 0
    assert body["aborted"] is True
    assert backend.aborts == [JOB_ID]


# ── headless: exit 5, nothing runs ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "args",
    [
        ("apply", "start", JOB_ID),
        ("apply", "submit", JOB_ID, "--nonce", NONCE),
        ("apply", "preflight", JOB_ID),
        ("chrome", "launch"),
    ],
)
def test_headless_runs_never_apply(
    backend: Backend, monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...]
) -> None:
    monkeypatch.setenv("LANDED_HEADLESS", "1")
    monkeypatch.setattr(aa, "probe_cdp", lambda _url, **_: None)
    result, body = run_json(*args)
    assert result.exit_code == 5
    assert body["error"]["code"] == "headless_not_allowed"
    assert backend.starts == []
    assert backend.submits == []


# ── preflight / chrome ──────────────────────────────────────────────────────────────────────


def _plan(ok: bool) -> ApplyPlan:
    checks = [
        PreflightCheck(key="status", label="岗位状态", ok=True, detail="Tailored"),
        PreflightCheck(
            key="chrome",
            label="求职 Chrome",
            ok=ok,
            detail="x",
            fix="" if ok else "运行 `landed chrome launch`",
        ),
    ]
    return ApplyPlan(
        job_id=JOB_ID,
        company="Litware Cloud",
        role="SWE II",
        status="Tailored",
        apply_url="https://apply.example.test/jobs/1",
        apply_host="apply.example.test",
        resume_pdf="99_Attachments/Resumes/x.pdf",
        resume_path="/tmp/x.pdf",
        cdp_url=f"http://{aa.CDP_HOST}:9222",
        mode="assist",
        engine="playwright",
        checks=checks,
        ok=ok,
    )


@pytest.mark.parametrize(("ok", "code"), [(True, 0), (False, 1)])
def test_preflight(vault: VaultPaths, monkeypatch: pytest.MonkeyPatch, ok: bool, code: int) -> None:
    monkeypatch.setattr(cli_apply, "preflight", lambda *_a, **_k: _plan(ok))
    result, body = run_json("apply", "preflight", JOB_ID)
    assert result.exit_code == code
    if ok:
        assert body["ok"] is True
        assert body["checks"][1]["key"] == "chrome"
    else:
        assert body["error"]["code"] == "preflight_failed"
        assert body["error"]["fix"] == "运行 `landed chrome launch`"
    human = run("apply", "preflight", JOB_ID)
    assert "投递前检查" in human.output


def test_preflight_real_checks(vault: VaultPaths, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(aa, "probe_cdp", lambda _url, **_: None)
    result, body = run_json("apply", "preflight", JOB_ID)
    assert result.exit_code == 1
    checks = {c["key"]: c["ok"] for c in body["error"]["details"]["plan"]["checks"]}
    assert checks["chrome"] is False
    assert checks["resume"] is True
    assert checks["audit"] is True


@pytest.mark.parametrize(
    "args", [("apply", "abort", JOB_ID), ("apply", "resolve", JOB_ID, "--not-submitted")]
)
def test_a_busy_job_exits_1_with_what_to_do(vault: VaultPaths, args: tuple[str, ...]) -> None:
    """Fix round: another apply command holds the job → exit 1 `apply_busy`, nothing done."""
    with aa.job_lock(vault, JOB_ID):
        result, body = run_json(*args)
        human = run(*args)
    assert result.exit_code == 1
    assert body["error"]["code"] == "apply_busy"
    assert "这个岗位正在处理" in body["error"]["what"]
    assert f"apply preflight {JOB_ID}" in body["error"]["fix"]
    assert human.exit_code == 1
    assert "这个岗位正在处理" in human.output
    assert not (aa.apply_dir(vault, JOB_ID) / aa.SESSION_FILE).exists()


@pytest.mark.parametrize("running", [True, False])
def test_chrome_status(vault: VaultPaths, monkeypatch: pytest.MonkeyPatch, running: bool) -> None:
    status = ChromeStatus(
        running=running,
        port=9222,
        cdp_url=f"http://{aa.CDP_HOST}:9222",
        browser="Chrome/1" if running else None,
        profile_dir="/tmp/p",
        ours=True if running else None,
    )
    monkeypatch.setattr(cli_apply, "chrome_status", lambda _s: status)
    result, body = run_json("chrome", "status")
    assert result.exit_code == 0
    assert body["running"] is running
    human = run("chrome", "status")
    assert ("正在运行" if running else "没有运行") in human.output


@pytest.mark.parametrize("started", [False, True])
def test_an_unconfirmed_chrome_is_never_shown_as_ready(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch, started: bool
) -> None:
    """Round 1 M1 / m1: `ours: null` reads as a refusal with what to do, never as 正在运行."""
    status = ChromeStatus(
        running=True,
        port=9222,
        cdp_url=f"http://{aa.CDP_HOST}:9222",
        browser="Chrome/1",
        profile_dir="/tmp/p",
        ours=None,
        problem=aa.unconfirmed_chrome_hint(9222)[0],
        started=started,
    )
    monkeypatch.setattr(cli_apply, "chrome_status", lambda _s: status)
    out = run("chrome", "status").output
    assert "! 占用端口 9222 的程序无法确认是求职 Chrome" in out
    assert "`lsof -nP -iTCP:9222` 查看；看不到时可能是别的用户的程序" in out
    assert "Linux 上先安装 lsof" in out
    assert "正在运行" not in out and "apply preflight" not in out
    assert ("已启动" in out) is started


def test_chrome_launch(vault: VaultPaths, monkeypatch: pytest.MonkeyPatch) -> None:
    status = ChromeStatus(
        running=True,
        port=9222,
        cdp_url=f"http://{aa.CDP_HOST}:9222",
        browser="Chrome/1",
        profile_dir="/tmp/p",
        started=True,
        ours=True,
    )
    monkeypatch.setattr(cli_apply, "launch_chrome", lambda _s: status)
    result = run("chrome", "launch")
    assert result.exit_code == 0
    assert "已启动" in result.output


# ── end to end: the /apply JSON contract on a CDP-attached Chromium ─────────────────────────


@pytest.fixture(scope="module")
def chrome(tmp_path_factory: pytest.TempPathFactory) -> Iterator[CdpChrome]:
    yield from cdp_chrome_session(tmp_path_factory)


@pytest.mark.browser
def test_apply_json_flow_end_to_end(
    chrome: CdpChrome, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = FakeSite(pages={"/jobs/1": "application_form.html"})
    vault = make_apply_vault(
        tmp_path, monkeypatch, cdp_port=chrome.port, chrome_profile=chrome.profile_dir
    )
    monkeypatch.setattr(aa, "cdp_connector", chrome.connector(site))
    try:
        result, body = run_json(
            "apply", "start", JOB_ID, "--no-llm", "--answer", "question_why_us=I build robots."
        )
        assert result.exit_code == 5, result.stdout
        packet = body["error"]["details"]["packet"]
        assert packet["submit_button"] == "Submit Application"
        assert site.posts == []

        async def human(context: Any) -> None:
            page = page_on(context, "/jobs/1")
            await page.fill("#color", "R2-D2")
            await page.check("input[name=consent]")

        chrome.run(site, human)
        result, body = run_json("apply", "submit", JOB_ID, "--nonce", packet["nonce"])
        assert result.exit_code == 0, result.stdout
        assert body["state"] == "SUBMITTED"
        assert site.posts == [("POST", "/submit")]
        assert vault_io.find_job(vault, JOB_ID).job.status is JobStatus.APPLIED
        assert get_settings().paths.receipts.joinpath(JOB_ID, "receipt.png").is_file()
    finally:
        chrome.reset(site)


def _script_status(port: int, profile: Path) -> Any:
    """``launch_chrome.sh --status`` against the test Chromium (CI only)."""
    import subprocess

    require_local_ports()

    script = Path(__file__).resolve().parents[1] / "scripts" / "launch_chrome.sh"
    env = {
        "HOME": str(profile.parent),
        "PATH": "/usr/bin:/bin",  # lsof is found at /usr/sbin/lsof, as under cron
        "CHROME_CDP_PORT": str(port),
        "CHROME_PROFILE_DIR": str(profile),
    }
    return subprocess.run(
        ["bash", str(script), "--status"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.mark.browser
def test_preflight_confirms_the_job_search_chrome_by_its_process(
    chrome: CdpChrome, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stage 9 (the e2e strict xfail): Chromium on the fixed CHROME_CDP_PORT with
    CHROME_PROFILE_DIR is confirmed as ours by `chrome status`, `apply preflight` and the
    script alike; another profile on that port is refused by all of them."""
    if not can_inspect_processes():
        pytest.skip("lsof / ps not available")
    monkeypatch.setattr(aa, "listening_commands", real_listening_commands)
    monkeypatch.delenv("LANDED_HEADLESS", raising=False)
    make_apply_vault(tmp_path, monkeypatch, cdp_port=chrome.port, chrome_profile=chrome.profile_dir)
    assert not (chrome.profile_dir / "DevToolsActivePort").exists()  # none for a fixed port
    result, status = run_json("chrome", "status")
    assert result.exit_code == 0, result.output
    assert status["running"] is True and status["profile_dir"] == str(chrome.profile_dir)
    assert status["ours"] is True, status
    result, plan = run_json("apply", "preflight", JOB_ID)
    assert result.exit_code == 0, result.output
    checks = {c["key"]: c for c in plan["checks"]}
    assert checks["chrome"]["ok"] is True and "chrome_profile" not in checks
    script = _script_status(chrome.port, chrome.profile_dir)
    assert script.returncode == 0 and "Job-search Chrome is running" in script.stdout, script

    other = tmp_path / "someone-elses-profile"
    other.mkdir()
    monkeypatch.setenv("CHROME_PROFILE_DIR", str(other))
    reset_settings_cache()
    result, status = run_json("chrome", "status")
    assert result.exit_code == 0 and status["ours"] is False and status["problem"], status
    result, body = run_json("apply", "preflight", JOB_ID)
    assert result.exit_code == 1 and body["error"]["code"] == "preflight_failed"
    failed = [c["key"] for c in body["error"]["details"]["checks"] if not c["ok"]]
    assert "chrome" in failed
    result, body = run_json("chrome", "launch")
    assert result.exit_code == 1, result.output
    assert body["error"]["what"] == f"端口 {chrome.port} 上的浏览器不是求职 Chrome"
    script = _script_status(chrome.port, other)
    assert script.returncode == 1 and "is not the job-search Chrome" in script.stderr, script


# ── review round 1: regression tests ────────────────────────────────────────────────────────


def test_apply_mode_exported_in_the_shell_never_auto_submits(
    backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Security M2(a): `APPLY_MODE=auto uv run landed …` behaves as assist."""
    from landed_agent.config import reset_settings_cache

    monkeypatch.setenv("APPLY_MODE", "auto")
    reset_settings_cache()
    backend.packets = [make_packet(mode="auto", auto_submit_ready=True)]
    result, _body = run_json("apply", "start", JOB_ID)
    assert result.exit_code == 5
    assert backend.submits == []


def test_without_a_terminal_the_review_is_shown_not_the_agent_text(backend: Backend) -> None:
    """UI review M1: a non-TTY human run shows the review and how to continue."""
    result = run("apply", "start", JOB_ID)
    assert result.exit_code == 5
    out = result.output
    assert "需要你确认：即将提交申请" in out
    assert "这个窗口不能交互确认" in out
    assert f"/apply {JOB_ID}" in out
    assert NONCE not in out
    assert "把确认界面" not in out
    assert backend.submits == []


@pytest.mark.usefixtures("tty")
def test_full_answer_texts_are_shown(backend: Backend) -> None:
    """UI review B1: the whole draft and every answer to be submitted, never cut."""
    long_draft = (
        "Relevant experience:\n" + " ".join(f"word{n}" for n in range(150)) + " END-OF-DRAFT"
    )
    answer = " ".join(f"answer{n}" for n in range(120)) + " END-OF-ANSWER"
    backend.packets = [
        make_packet(
            drafts=[
                DraftAnswer(
                    key="question_why_us",
                    question="Why Litware?",
                    text=long_draft,
                    source_fact_ids=["exp.northwind.2023.1"],
                    method="llm",
                )
            ],
            open_answers=[
                OpenAnswer(key="cover", label="Cover letter", text=answer, source="answer")
            ],
        )
    ]
    result = run("apply", "start", JOB_ID, stdin="3\n")
    out = result.output
    assert "END-OF-DRAFT" in out and "END-OF-ANSWER" in out
    assert "将提交的回答" in out
    assert "LLM 根据母版简历改写" in out
    assert "key:" not in out


@pytest.mark.usefixtures("tty")
def test_blocked_submit_choice_and_a_refused_submit_loop_back(
    backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UI review M4: a refused submit is shown and the page is checked again."""
    calls: list[str] = []

    def refuse(_settings: Settings, ref: str, **_kwargs: Any) -> ApplyResult:
        calls.append(ref)
        raise SubmitBlockedError("页面上没有找到最终的提交按钮，没有提交", fix="重新检查")

    monkeypatch.setattr(cli_apply, "submit_application", refuse)
    result = run("apply", "start", JOB_ID, stdin="1\n\n3\n")
    assert result.exit_code == 0, result.output
    assert "没有提交：页面上没有找到最终的提交按钮" in result.output
    assert calls == [JOB_ID]
    assert len(backend.starts) == 2
    assert backend.aborts == [JOB_ID]


@pytest.mark.usefixtures("tty")
@pytest.mark.parametrize("stdin", ["", "2\n"])
def test_ctrl_c_at_the_prompt_aborts_cleanly(backend: Backend, stdin: str) -> None:
    """UI review m4: Ctrl+C → abort_application + 「已取消，没有做任何修改」.

    No more input makes the real ``typer.prompt`` raise ``typer.Abort`` exactly like Ctrl+C
    (typer vendors its own click; the real click package is not installed without extras).
    """
    result = run("apply", "start", JOB_ID, stdin=stdin)
    assert result.exit_code == 130, result.output
    assert "已取消，没有做任何修改" in result.output
    assert backend.aborts == [JOB_ID]
    assert backend.submits == []


def test_success_shows_the_date_excel_and_next_step(backend: Backend) -> None:
    """UI review M6."""
    backend.result = make_result(applied_date="2026-12-19", excel_updated=True)
    result = run("apply", "submit", JOB_ID, "--nonce", NONCE)
    assert result.exit_code == 0, result.output
    out = result.output
    assert "投递日期" in out and "2026-12-19" in out and "Excel 已更新" in out
    assert "/sync-gmail" in out and "landed gmail sync" in out
    assert "vault/99_Attachments/Receipts/" in out


def test_unconfirmed_submit_human_output(backend: Backend) -> None:
    """UI review m3: a warning (may have gone through), the screenshot and both commands."""
    backend.result = make_result(
        ApplyState.SUBMITTED_UNCONFIRMED, evidence_png=f".landed/apply/{JOB_ID}/after_submit.png"
    )
    result = run("apply", "submit", JOB_ID, "--nonce", NONCE)
    assert result.exit_code == 5
    out = result.output
    assert "可能已经投递成功" in out
    assert "after_submit.png" in out
    assert f"已投递    landed apply resolve {JOB_ID} --submitted\n" in out
    assert f"没有投递  landed apply resolve {JOB_ID} --not-submitted\n" in out
    assert out.count("apply resolve") == 2  # round 3: each command once, no 「然后」 row
    assert "只有你能判断结果：确认后运行对应的一条命令" in out
    assert "然后" not in out and "apply start" not in out
    assert "apply abort" not in out and "vault set-status" not in out
    assert "✗" not in out


def test_preflight_success_has_a_result_line_and_each_warning_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UI review m1 / M8; round 2: no label twice."""
    make_apply_vault(tmp_path, monkeypatch, example_profile=True)
    info = {
        "Browser": "Chrome/1",
        "webSocketDebuggerUrl": f"ws://{aa.CDP_HOST}:9222/devtools/browser/x",
    }
    monkeypatch.setattr(aa, "probe_cdp", lambda _url, **_: info)
    result = run("apply", "preflight", JOB_ID)
    assert result.exit_code == 0, result.output
    out = result.output
    # round 3: the example profile is not "passed": a look is possible, a submit is not
    assert out.startswith("! 可以试填，但还不能提交：申请资料还是示例")
    assert "投递前检查通过" not in out
    assert "`vault/01_Profile_Base/Applicant_Profile.json`" in out
    assert out.count("示例数据") == 1
    assert out.count("投递资料") == 1  # the example-data row has its own label (资料内容)
    assert "资料内容" in out
    assert f"landed apply start {JOB_ID}" in out


def test_chrome_status_flags_an_impostor(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Security m3: something else on the port is never reported as our Chrome."""
    status = aa.ChromeStatus(
        running=True,
        port=9222,
        cdp_url=f"http://{aa.CDP_HOST}:9222",
        browser="Chrome/999 (impostor)",
        profile_dir=str(Path.home() / ".landed-agent-chrome-profile"),
        ours=False,
        problem="调试端口让我们连到非本机的地址",
    )
    monkeypatch.setattr(cli_apply, "chrome_status", lambda _settings: status)
    result = run("chrome", "status")
    assert "不是求职 Chrome" in result.output
    assert "正在运行" not in result.output
    assert "~/.landed-agent-chrome-profile" in result.output


def test_engine_browser_use_is_refused_by_the_cli(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Security B1: no CLI path reaches browser-use (no Chrome; the debug port is not dialled)."""
    monkeypatch.setattr(aa, "probe_cdp", lambda _url, **_: None)
    result, body = run_json("apply", "start", JOB_ID, "--engine", "browser-use")
    assert result.exit_code != 0
    assert "这个填表引擎暂不可用" in json.dumps(body, ensure_ascii=False)


def test_paths_are_clickable_links_in_a_terminal(tmp_path: Path) -> None:
    """UI review M3: an existing file is an OSC 8 ``file://`` link (theme style + link span)."""
    import io

    from rich.console import Console

    from landed_agent import ui

    target = tmp_path / "review.png"
    target.write_bytes(b"png")
    out = io.StringIO()
    console = Console(file=out, force_terminal=True, width=80, theme=ui.build_theme("dark"))
    console.print(cli_apply._linked("vault/review.png", target))
    console.print(cli_apply._linked("vault/missing.png", tmp_path / "missing.png"))
    rendered = out.getvalue()
    assert rendered.count("\x1b]8;") == 2  # one link: an opening and a closing sequence
    assert target.as_uri() in rendered
    assert "vault/review.png" in rendered and "vault/missing.png" in rendered


@pytest.mark.usefixtures("tty")
def test_several_blockers_keep_the_panel_title_short(backend: Backend) -> None:
    """UI harness re-run: a long title was cut at 80 columns; the list is in 你现在要做."""
    backend.packets = [
        make_packet(
            hard_reasons=[ReviewReason.LOGIN_REQUIRED],
            reasons=[ReviewReason.LOGIN_REQUIRED],
            submit_button=None,
        )
    ]
    result = run("apply", "start", JOB_ID, stdin="3\n")
    assert "需要你先在 Chrome 窗口里处理 2 件事（见「你现在要做」）" in result.output
    assert "1 提交（暂不可用：先在 Chrome 窗口里处理）" in result.output


# ── review round 2 ──────────────────────────────────────────────────────────────────────────


def _env(**extra: str) -> dict[str, str]:
    return {**ENV, **extra}


def test_start_without_tty_names_the_abort_command_not_menu_choices(backend: Backend) -> None:
    """UI F4: no 「选 2」 / 「选 3 或按 Ctrl+C」 when nobody can choose."""
    backend.packets = [make_packet(hard_reasons=[ReviewReason.CAPTCHA], submit_button=None)]
    result = run("apply", "start", JOB_ID)
    assert result.exit_code == 5
    out = result.output
    assert "选 2" not in out and "选 3" not in out and "Ctrl+C" not in out
    # round 3: the panel points below; each command is printed whole, once, as `landed …`
    assert "没有提交。放弃：见下方命令" in out and "做完后重新运行（见下方命令）" in out
    assert f"放弃  landed apply abort {JOB_ID}\n" in out
    assert out.count("apply abort") == 1
    assert "uv run" not in out


def test_json_with_hard_blockers_offers_no_submit(backend: Backend) -> None:
    """UI F3: the agent is told what to do in Chrome first, and nothing about 提交."""
    backend.packets = [
        make_packet(
            hard_reasons=[ReviewReason.CAPTCHA],
            reasons=[ReviewReason.CAPTCHA, ReviewReason.FINAL_SUBMIT],
        )
    ]
    result, body = run_json("apply", "start", JOB_ID)
    assert result.exit_code == 5
    error = body["error"]
    assert error["what"].startswith("需要你先在 Chrome 里处理：")
    assert "apply submit" not in error["fix"] and "提交」" not in error["fix"]
    assert f"apply abort {JOB_ID}" in error["fix"]
    assert error["details"]["packet"]["nonce"] == NONCE


def test_json_without_blockers_still_offers_submit(backend: Backend) -> None:
    _result, body = run_json("apply", "start", JOB_ID)
    assert f"apply submit {JOB_ID} --nonce" in body["error"]["fix"]
    assert "source 为 draft 的仍然是草稿" in body["error"]["fix"]


@pytest.mark.usefixtures("tty")
def test_example_profile_makes_submit_unavailable(backend: Backend) -> None:
    """UI M8: 「1 提交（暂不可用：申请资料还是示例）」; choosing it submits nothing."""
    backend.packets = [make_packet(profile_example=True)]
    result = run("apply", "start", JOB_ID, stdin="1\n3\n")
    out = result.output
    assert "1 提交（暂不可用：申请资料还是示例）" in out
    assert "还不能提交：申请资料还是示例" in out
    assert "Applicant_Profile.json" in out
    assert backend.submits == []
    assert backend.aborts == [JOB_ID]


def test_json_with_the_example_profile_offers_no_submit(backend: Backend) -> None:
    backend.packets = [make_packet(profile_example=True)]
    _result, body = run_json("apply", "start", JOB_ID)
    error = body["error"]
    assert error["what"] == "申请资料还是示例数据：现在不能提交"
    assert "apply submit" not in error["fix"]
    assert "Applicant_Profile.json" in error["fix"]


def _drafted_packet() -> ReviewPacket:
    long_text = "Relevant experience:\n- Built storage services. " + "More detail. " * 8 + "END"
    return make_packet(
        fields=[
            *make_packet().fields,
            FilledField(
                ref="9",
                key="question_why_us",
                label="Why Litware?",
                value=long_text,
                source="draft",
                kind="textarea",
            ),
        ],
        open_answers=[
            OpenAnswer(
                key="question_why_us",
                label="Why Litware?",
                text=long_text,
                source="draft",
                ref="9",
                method="template",
            )
        ],
    )


@pytest.mark.usefixtures("tty")
def test_approved_drafts_are_still_called_drafts(backend: Backend) -> None:
    """UI F2 + nit: an approved draft is not 「你的回答」; its full text is shown once."""
    backend.packets = [_drafted_packet()]
    result = run("apply", "start", JOB_ID, stdin="3\n")
    out = result.output
    assert "草稿（摘录母版简历原句，你已同意填入）" in out
    assert "你的回答" not in out
    assert "全文见下方「将提交的回答」" in out
    assert out.count("More detail. END") == 1  # only under 将提交的回答
    assert "\n  将提交的回答" in out  # headings indented like the tables


def test_every_packet_warning_is_in_the_panel_with_its_fix(backend: Backend) -> None:
    """UI nit: warnings (the Chrome-profile one too) sit in 「注意」, not after the screen."""
    warning = "无法确认这个 Chrome 用的是求职用户目录。用 `landed chrome launch` 启动求职 Chrome"
    backend.packets = [
        make_packet(warnings=[warning, "LLM 草稿没有生成（预算），改用母版简历原句。"])
    ]
    result = run("apply", "start", JOB_ID)
    out = result.output
    panel = out[: out.index("╰")]
    assert "注意" in panel
    assert "1. 无法确认这个 Chrome 用的是求职用户目录" in panel
    assert "`landed chrome launch`" in panel
    assert "2. LLM 草稿没有生成" in panel
    assert out.count("无法确认这个 Chrome") == 1


def test_review_panel_fits_60_columns_in_ascii(backend: Backend) -> None:
    """UI F1: labels never cut, long words folded inside the border, ASCII box and arrows."""
    from rich.cells import cell_len

    backend.packets = [
        make_packet(
            page_hint="apply.example.test/" + "very-long-segment-" * 6 + "…",
            hard_reasons=[ReviewReason.LOGIN_REQUIRED],
            submit_button=None,
            warnings=["上次的页面 → " + "x" * 90],
        )
    ]
    result = CliRunner().invoke(
        APP, ["apply", "start", JOB_ID], env=_env(COLUMNS="60", LANDED_ASCII="1")
    )
    out = result.output
    lines = out.splitlines()
    panel = [ln for ln in lines if ln.startswith(("|", "+"))]
    assert panel, out
    assert all(cell_len(ln) <= 60 for ln in panel), "\n".join(panel)
    assert all(ln.endswith(("|", "+")) for ln in panel)
    assert "╭" not in out and "│" not in out
    assert "→" not in out and "…" not in out
    assert "->" in out
    for label in ("将要做什么", "申请页面", "你现在要做", "如何取消"):
        assert any(f"| {label}" in ln for ln in panel), label


def test_page_text_cannot_reach_the_terminal_raw(backend: Backend) -> None:
    """Review round 2 minor 4: escapes in labels / values are stripped before rendering."""
    evil = "Phone\x1b[2K\x1b[1A\x1b]8;;https://evil.test\x1b\\HIDDEN\x1b]8;;\x1b\\\x07"
    packet = make_packet(
        fields=[
            *make_packet().fields,
            FilledField(
                ref="8", key=None, label=evil, value="v\x1b[8m", source="page", kind="text"
            ),
        ],
        warnings=["page said \x1b[31mred\x9b2J"],
    )
    backend.packets = [packet]
    result = run("apply", "start", JOB_ID)
    out = result.output
    for raw in ("\x1b", "\x07", "\x9b", "evil.test"):
        assert raw not in out, repr(raw)
    assert "PhoneHIDDEN" in out


@pytest.mark.usefixtures("tty")
def test_ctrl_c_after_the_click_is_never_reported_as_cancelled(
    backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 2, Major 2(a): an interrupt after the click keeps the unconfirmed record."""
    pending = make_result(ApplyState.SUBMITTED_UNCONFIRMED, receipt_png=None, receipt_txt=None)

    def interrupted(_settings: Settings, ref: str, **kwargs: Any) -> ApplyResult:
        backend.submits.append({"ref": ref, **kwargs})
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_apply, "submit_application", interrupted)
    monkeypatch.setattr(cli_apply, "pending_unconfirmed", lambda _s, _ref: pending)
    result = run("apply", "start", JOB_ID, stdin="1\n")
    assert result.exit_code == 5, result.output
    out = result.output
    assert "可能已经投递成功" in out
    assert "已取消" not in out
    assert f"landed apply resolve {JOB_ID} --submitted" in out
    assert backend.aborts == []


def test_ctrl_c_during_apply_submit_reports_unconfirmed(
    backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    pending = make_result(ApplyState.SUBMITTED_UNCONFIRMED, receipt_png=None, receipt_txt=None)

    def interrupted(_settings: Settings, _ref: str, **_kwargs: Any) -> ApplyResult:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_apply, "submit_application", interrupted)
    monkeypatch.setattr(cli_apply, "pending_unconfirmed", lambda _s, _ref: pending)
    result, body = run_json("apply", "submit", JOB_ID, "--nonce", NONCE)
    assert result.exit_code == 5
    assert body["error"]["code"] == "submit_unconfirmed"
    assert "apply resolve" in body["error"]["fix"]


def _unconfirmed_session(vault: VaultPaths) -> None:
    guard = aa.SubmitGuard("assist", headless=False, job_id=JOB_ID)
    guard.start_filling()
    guard.require_review(ReviewReason.FINAL_SUBMIT)
    guard.decide("submit")
    guard.begin_submit()
    guard.mark_submitted(confirmed=False)
    aa._save_session(vault, JOB_ID, {"job_id": JOB_ID, "guard": guard.to_dict()})


def test_apply_abort_refuses_an_unconfirmed_submit(vault: VaultPaths) -> None:
    _unconfirmed_session(vault)
    result, body = run_json("apply", "abort", JOB_ID)
    assert result.exit_code == 5
    assert body["error"]["code"] == "submit_unconfirmed"
    assert f"uv run landed --json apply resolve {JOB_ID} --not-submitted" in body["error"]["fix"]
    assert (aa.apply_dir(vault, JOB_ID) / aa.SESSION_FILE).exists()


def test_apply_resolve_needs_an_explicit_answer(vault: VaultPaths) -> None:
    _unconfirmed_session(vault)
    result = run("apply", "resolve", JOB_ID)
    assert result.exit_code == 2
    assert (aa.apply_dir(vault, JOB_ID) / aa.SESSION_FILE).exists()


def test_apply_resolve_not_submitted_then_start_is_possible(vault: VaultPaths) -> None:
    _unconfirmed_session(vault)
    result = run("apply", "resolve", JOB_ID, "--not-submitted")
    assert result.exit_code == 0, result.output
    assert "已记下这次没有投递" in result.output
    assert f"landed apply start {JOB_ID}" in result.output
    assert not (aa.apply_dir(vault, JOB_ID) / aa.SESSION_FILE).exists()


def test_apply_resolve_submitted_marks_applied(vault: VaultPaths) -> None:
    _unconfirmed_session(vault)
    result, body = run_json("apply", "resolve", JOB_ID, "--submitted")
    assert result.exit_code == 0, result.stdout
    assert body["resolved"] is True and body["status"] == "Applied"
    assert vault_io.find_job(vault, JOB_ID).job.status is JobStatus.APPLIED


def test_apply_resolve_is_refused_headless(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    _unconfirmed_session(vault)
    monkeypatch.setenv("LANDED_HEADLESS", "1")
    result, body = run_json("apply", "resolve", JOB_ID, "--submitted")
    assert result.exit_code == 5
    assert body["error"]["code"] == "headless_not_allowed"
    assert f"landed apply resolve {JOB_ID} --submitted" in body["error"]["fix"]


def test_chrome_launch_headless_names_the_launch_command(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UI nit: the fix is `landed chrome launch`, not `apply start`."""
    monkeypatch.setenv("LANDED_HEADLESS", "1")
    _result, body = run_json("chrome", "launch")
    assert "landed chrome launch" in body["error"]["fix"]
    assert "apply start" not in body["error"]["fix"]


@pytest.mark.parametrize(
    ("engine", "shown"),
    [("browser-use", "browser-use"), ("Browser_Use", "browser-use"), ("bogus", "bogus")],
)
def test_engine_refusals_are_config_errors_with_the_engine(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch, engine: str, shown: str
) -> None:
    """Code nit: preflight and start refuse an engine the same way (config_error)."""
    monkeypatch.setattr(aa, "probe_cdp", lambda _url, **_: None)
    for command in ("preflight", "start"):
        result, body = run_json("apply", command, JOB_ID, "--engine", engine)
        assert result.exit_code == 1, (command, result.stdout)
        error = body["error"]
        assert error["code"] == "config_error", (command, error)
        assert error["details"]["engine"] in (shown, engine)


def test_preflight_failure_lists_every_check_under_one_key(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(aa, "probe_cdp", lambda _url, **_: None)
    for command in ("preflight", "start"):
        result, body = run_json("apply", command, JOB_ID)
        assert result.exit_code == 1
        error = body["error"]
        assert error["code"] == "preflight_failed"
        assert any(c["key"] == "chrome" and not c["ok"] for c in error["details"]["checks"])


def test_preflight_fix_lines_wrap_under_their_text(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UI nit: a wrapped 「修复：」 line continues under the fix text, not under the label."""
    from rich.cells import cell_len

    monkeypatch.setattr(aa, "probe_cdp", lambda _url, **_: None)
    result = CliRunner().invoke(APP, ["apply", "preflight", JOB_ID], env=_env(COLUMNS="60"))
    lines = result.output.splitlines()
    starts = [n for n, ln in enumerate(lines) if "修复：" in ln]
    assert starts
    wrapped = 0
    for n in starts:
        indent = cell_len(lines[n][: lines[n].index("修复：")]) + cell_len("修复：")
        following = lines[n + 1] if n + 1 < len(lines) else ""
        if following.startswith(" " * indent) and following.strip():
            wrapped += 1
        else:
            assert not following.startswith("      ") or following.lstrip()[:1] in "✓✗!i", following
    assert wrapped


# ── review round 3 ──────────────────────────────────────────────────────────────────────────


@pytest.fixture
def progress(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every progress message the CLI shows (the real spinner still runs)."""
    shown: list[str] = []
    real = cli_apply._progress

    @contextlib.contextmanager
    def spy(message: str, *, enabled: bool = True) -> Iterator[None]:
        if enabled:
            shown.append(message)
        with real(message, enabled=enabled):
            yield

    monkeypatch.setattr(cli_apply, "_progress", spy)
    return shown


def test_progress_while_filling_and_submitting(backend: Backend, progress: list[str]) -> None:
    """Major B: the browser work is never silent."""
    run("apply", "start", JOB_ID)
    run("apply", "submit", JOB_ID, "--nonce", NONCE)
    assert progress == [cli_apply._FILLING, cli_apply._SUBMITTING]
    assert cli_apply._FILLING == "正在打开申请页面并填写…"
    assert cli_apply._SUBMITTING == (
        "正在提交，等待招聘网站的确认页面（最多 20 秒）…请不要按 Ctrl+C 或关闭窗口"
    )


@pytest.mark.usefixtures("tty")
def test_progress_in_the_terminal_review(backend: Backend, progress: list[str]) -> None:
    run("apply", "start", JOB_ID, stdin="1\n")
    assert progress == [cli_apply._FILLING, cli_apply._SUBMITTING]


def test_no_progress_with_json(backend: Backend, progress: list[str]) -> None:
    run_json("apply", "start", JOB_ID)
    run_json("apply", "submit", JOB_ID, "--nonce", NONCE)
    assert progress == []


def test_progress_is_ascii_under_landed_ascii(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, str] = {}

    class FakeConsole:
        def status(self, status: Text, *, spinner: str) -> contextlib.AbstractContextManager[None]:
            seen.update(status=status.plain, spinner=spinner)
            return contextlib.nullcontext()

    monkeypatch.setattr(cli_apply.ui, "get_console", lambda **_kwargs: FakeConsole())
    monkeypatch.setenv("LANDED_ASCII", "1")
    with cli_apply._progress(cli_apply._SUBMITTING):
        pass
    assert seen["spinner"] == "line"
    assert "…" not in seen["status"] and "..." in seen["status"]


def test_resolve_flags_are_mutually_exclusive(vault: VaultPaths) -> None:
    """Code nit: both flags is a usage error (exit 2), nothing is recorded."""
    _unconfirmed_session(vault)
    for args in (("--submitted", "--not-submitted"), ("--not-submitted", "--submitted")):
        result = run("apply", "resolve", JOB_ID, *args)
        assert result.exit_code == 2, result.output
    assert (aa.apply_dir(vault, JOB_ID) / aa.SESSION_FILE).exists()
    assert vault_io.find_job(vault, JOB_ID).job.status is JobStatus.TAILORED


@pytest.mark.parametrize("command", ["abort", "preflight", "start"])
def test_refusals_show_each_resolve_command_once(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    """UI minors 1 and 3: the same two rows as the unconfirmed screen, printed once."""
    _unconfirmed_session(vault)
    monkeypatch.setattr(aa, "probe_cdp", lambda _url, **_: None)
    result = run("apply", command, JOB_ID)
    assert result.exit_code in (1, 5), result.output
    out = result.output
    # aligned with the error's values (发生了什么 is 10 cells wide)
    assert f"  已投递      landed apply resolve {JOB_ID} --submitted\n" in out
    assert f"  没有投递    landed apply resolve {JOB_ID} --not-submitted\n" in out
    assert out.count("apply resolve") == 2
    assert "只有你能判断结果：确认后运行对应的一条命令" in out
    assert "已投递 →" not in out and "只在用户说出结果后运行" not in out


def test_the_json_fix_says_who_runs_resolve(vault: VaultPaths) -> None:
    _unconfirmed_session(vault)
    _result, body = run_json("apply", "abort", JOB_ID)
    fix = body["error"]["fix"]
    assert "只在用户说出结果后运行（会弹出权限确认）" in fix
    # round 4: the agent's form, like review_required
    assert f"`uv run landed --json apply resolve {JOB_ID} --submitted`" in fix


def test_error_text_is_ascii_under_landed_ascii(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UI nit: no 「→」 in 下一步 with LANDED_ASCII=1."""

    def refuse(_settings: Settings, _ref: str) -> AbortResult:
        raise LandedError("a → b", why="c → d", fix="已投递 → 运行 x…")

    monkeypatch.setattr(cli_apply, "abort_application", refuse)
    result = CliRunner().invoke(APP, ["apply", "abort", JOB_ID], env=_env(LANDED_ASCII="1"))
    assert result.exit_code == 1
    assert "→" not in result.output and "…" not in result.output
    assert "已投递 -> 运行 x..." in result.output


@pytest.mark.usefixtures("tty")
def test_ctrl_c_after_the_click_warns_against_a_second_submit(
    backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UI minor 5: Ctrl+C cannot undo a click; the screenshot row says none was taken."""
    pending = make_result(
        ApplyState.SUBMITTED_UNCONFIRMED, receipt_png=None, receipt_txt=None, interrupted=True
    )

    def interrupted(_settings: Settings, _ref: str, **_kwargs: Any) -> ApplyResult:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_apply, "submit_application", interrupted)
    monkeypatch.setattr(cli_apply, "pending_unconfirmed", lambda _s, _ref: pending)
    result = run("apply", "start", JOB_ID, stdin="1\n")
    assert result.exit_code == 5
    out = result.output
    assert "提交被中断：不确定有没有点下提交，可能已经投递成功" in out
    assert "Ctrl+C 不能撤回已经点下的提交；不要再提交一次，以免重复投递" in out
    assert "截图      没有截图（提交被中断）" in out
    assert out.count("apply resolve") == 2


def test_ctrl_c_after_the_confirmation_shows_the_submit(
    backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Ctrl+C that arrives once Applied is recorded is never reported as cancelled."""

    def interrupted(_settings: Settings, _ref: str, **_kwargs: Any) -> ApplyResult:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_apply, "submit_application", interrupted)
    monkeypatch.setattr(cli_apply, "pending_unconfirmed", lambda _s, _ref: None)
    monkeypatch.setattr(
        cli_apply, "submitted_result", lambda _s, _ref: make_result(applied_date="2026-12-19")
    )
    result = run("apply", "submit", JOB_ID, "--nonce", NONCE)
    assert result.exit_code == 0, result.output
    assert "已提交" in result.output and "已取消" not in result.output


def test_ctrl_c_before_the_click_says_nothing_was_clicked(
    backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(_settings: Settings, _ref: str, **_kwargs: Any) -> ApplyResult:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_apply, "submit_application", interrupted)
    monkeypatch.setattr(cli_apply, "pending_unconfirmed", lambda _s, _ref: None)
    monkeypatch.setattr(cli_apply, "submitted_result", lambda _s, _ref: None)
    result = run("apply", "submit", JOB_ID, "--nonce", NONCE)
    assert result.exit_code == 130
    assert "没有点击提交" in result.output


def test_resolve_output_names_applied_once(vault: VaultPaths) -> None:
    """UI nits: 「✓ 已记为 Applied（你确认已经投递）」, no 132-cell 旧记录 line."""
    _unconfirmed_session(vault)
    result = run("apply", "resolve", JOB_ID, "--submitted")
    assert result.exit_code == 0, result.output
    out = result.output
    assert "已记为 Applied（你确认已经投递）" in out
    assert out.count("Applied") == 1
    assert "旧记录" not in out and "session.unconfirmed" not in out


@pytest.mark.usefixtures("tty")
def test_the_fields_table_names_an_approved_draft_briefly(backend: Backend) -> None:
    """UI nit: 来源 「草稿（已同意）」; the full wording stays under 将提交的回答."""
    field = FilledField(
        ref="9", key="question_why_us", label="Why Litware?", value="Short.", source="draft",
        kind="textarea",
    )  # fmt: skip
    answer = OpenAnswer(
        key="question_why_us", label="Why Litware?", text="Short.", source="draft", ref="9",
        method="template",
    )  # fmt: skip
    backend.packets = [make_packet(fields=[field], open_answers=[answer])]
    out = run("apply", "start", JOB_ID, stdin="3\n").output
    assert "草稿（已同意）" in out
    assert "草稿（摘录母版简历原句，你已同意填入）" in out


# ── review round 4 ──────────────────────────────────────────────────────────────────────────


def _clobber_session(vault: VaultPaths) -> None:
    folder = aa.apply_dir(vault, JOB_ID)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / aa.SESSION_FILE).write_text(json.dumps({"facts": {}}), encoding="utf-8")


@pytest.mark.parametrize("command", ["abort", "preflight", "start"])
def test_a_damaged_session_is_refused_with_the_resolve_rows(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    """Code Minor 1: preflight blocks, start and abort refuse, the way out is resolve."""
    _clobber_session(vault)
    monkeypatch.setattr(aa, "probe_cdp", lambda _url, **_: None)
    result = run("apply", command, JOB_ID)
    assert result.exit_code == 1, result.output
    out = result.output
    assert "保存的投递进度已损坏" in out
    assert f"  已投递      landed apply resolve {JOB_ID} --submitted\n" in out
    assert f"  没有投递    landed apply resolve {JOB_ID} --not-submitted\n" in out
    assert out.count("apply resolve") == 2
    assert (aa.apply_dir(vault, JOB_ID) / aa.SESSION_FILE).is_file()


@pytest.mark.parametrize("command", ["abort", "preflight", "start"])
def test_a_damaged_session_in_json(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    _clobber_session(vault)
    monkeypatch.setattr(aa, "probe_cdp", lambda _url, **_: None)
    result, body = run_json("apply", command, JOB_ID)
    assert result.exit_code == 1, result.output
    error = body["error"]
    expected = "apply_state_corrupt" if command == "abort" else "preflight_failed"
    assert error["code"] == expected
    assert "邮箱或招聘网站" in error["fix"]
    assert f"`uv run landed --json apply resolve {JOB_ID} --submitted`" in error["fix"]
    if command != "abort":
        checks = {c["key"]: c for c in error["details"]["checks"]}
        assert checks["session_corrupt"]["ok"] is False


def test_resolve_after_a_damaged_session(vault: VaultPaths) -> None:
    _clobber_session(vault)
    result, body = run_json("apply", "resolve", JOB_ID, "--not-submitted")
    assert result.exit_code == 0, result.output
    assert body["resolved"] is True and body["note"] == "已记下这次没有投递"
    assert not (aa.apply_dir(vault, JOB_ID) / aa.SESSION_FILE).exists()


def test_resolve_json_names_company_and_role(vault: VaultPaths) -> None:
    """UI nit 5: apply.md's report template reads company and role from the result."""
    _unconfirmed_session(vault)
    job = vault_io.find_job(vault, JOB_ID).job
    result, body = run_json("apply", "resolve", JOB_ID, "--submitted")
    assert result.exit_code == 0, result.output
    assert body["company"] == job.company_name and body["role"] == job.role


def test_resolve_not_submitted_says_the_next_step_once(vault: VaultPaths) -> None:
    """UI nit 4: the first line no longer repeats what 下一步 says."""
    _unconfirmed_session(vault)
    result = run("apply", "resolve", JOB_ID, "--not-submitted")
    assert result.exit_code == 0, result.output
    out = result.output
    assert "已记下这次没有投递\n" in out
    assert out.count("apply start") == 1
    assert f"landed apply start {JOB_ID}" in out


@pytest.mark.usefixtures("tty")
def test_progress_while_rechecking(backend: Backend, progress: list[str]) -> None:
    """UI nit 2: the re-check has its own words."""
    result = run("apply", "start", JOB_ID, stdin="2\nn\n\n3\n")
    assert result.exit_code == 0, result.output
    assert progress == [cli_apply._FILLING, cli_apply._RECHECKING]
    assert cli_apply._RECHECKING == "正在重新检查表单…"


# ── review round 5 ──────────────────────────────────────────────────────────────────────────


def _submitted_session(vault: VaultPaths) -> None:
    guard = aa.SubmitGuard("assist", headless=False, job_id=JOB_ID)
    guard.start_filling()
    guard.require_review(ReviewReason.FINAL_SUBMIT)
    guard.decide("submit")
    guard.begin_submit()
    guard.mark_submitted(confirmed=True)
    aa._save_session(vault, JOB_ID, {"job_id": JOB_ID, "guard": guard.to_dict()})


def test_resolve_hints_use_the_agent_form_in_json_and_the_short_form_in_the_terminal(
    vault: VaultPaths,
) -> None:
    """Round 5 nit: JSON fixes name `uv run landed --json …`; a person reads `landed …`."""
    _submitted_session(vault)
    result, body = run_json("apply", "abort", JOB_ID)
    assert result.exit_code == 5 and body["error"]["code"] == "already_submitted"
    assert f"`uv run landed --json apply resolve {JOB_ID} --submitted`" in body["error"]["fix"]
    human = run("apply", "abort", JOB_ID)
    assert human.exit_code == 5
    assert f"landed apply resolve {JOB_ID} --submitted" in human.output
    assert "uv run landed --json" not in human.output


def test_a_damaged_session_with_a_receipt_refuses_not_submitted(vault: VaultPaths) -> None:
    """Round 5, item 3: the receipt proves the submit; only --submitted can finish it."""
    write_receipt(vault)
    _clobber_session(vault)
    result, body = run_json("apply", "resolve", JOB_ID, "--not-submitted")
    assert result.exit_code == 5 and body["error"]["code"] == "already_submitted"
    assert (aa.apply_dir(vault, JOB_ID) / aa.SESSION_FILE).is_file()
    result, body = run_json("apply", "resolve", JOB_ID, "--submitted")
    assert result.exit_code == 0, result.output
    assert body["resolved"] is True and body["status"] == "Applied"
    assert not (aa.apply_dir(vault, JOB_ID) / aa.SESSION_FILE).exists()


# ── review round 6 ──────────────────────────────────────────────────────────────────────────


def test_a_planted_receipt_does_not_block_not_submitted(vault: VaultPaths) -> None:
    """Round 6 Minor: a receipt.png /apply did not write is named, never taken as proof."""
    write_receipt(vault, txt=False)
    _clobber_session(vault)
    result, body = run_json("apply", "resolve", JOB_ID, "--not-submitted")
    assert result.exit_code == 0, result.output
    assert body["resolved"] is True and body["note"] == "已记下这次没有投递"
    shown = f"{vault.root.name}/99_Attachments/Receipts/{JOB_ID}/receipt.png"
    assert any(shown in w and "不是 /apply 存档的回执" in w for w in body["warnings"])


def test_a_damaged_session_on_an_applied_job_says_what_changed(vault: VaultPaths) -> None:
    """Round 6 nit 2: JSON and terminal both say only the damaged file was set aside."""
    vault_io.set_status(vault, JOB_ID, JobStatus.APPLIED, note="recorded", day=NOW.date())
    _clobber_session(vault)
    result, body = run_json("apply", "resolve", JOB_ID, "--submitted")
    assert result.exit_code == 0, result.output
    assert body["resolved"] is False and body["status"] == "Applied"
    assert "投递记录没有改：只把损坏的投递进度另存为" in body["note"]
    assert body["archived"] in body["note"].replace(f"{vault.root.name}/", "")
    assert "什么都没有改" not in body["note"] and "确认页面" not in body["note"]
    _clobber_session(vault)
    human = run("apply", "resolve", JOB_ID, "--submitted")
    assert human.exit_code == 0, human.output
    out = human.output
    assert "投递记录没有改：只把损坏的投递进度另存为" in out
    assert out.count("另存为") == 1 and "什么都没有改" not in out
