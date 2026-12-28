"""Tests for `landed_agent.vault_io` against a copy of the example vault (offline)."""

from __future__ import annotations

import errno
import logging
import os
import re
import shutil
import stat
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from landed_agent import vault_io as v
from landed_agent.config import VaultPaths, get_settings
from landed_agent.errors import (
    InvalidTransitionError,
    JobNotFoundError,
    LandedError,
    SchemaValidationError,
    VaultError,
)
from landed_agent.schemas import JobNote, JobStatus, Tier, TimelineEntry

TEMPLATE = Path(__file__).resolve().parents[1] / "vault_template"
TAILSPIN_ID = "tailspin-payments-senior-backend-engineer-payments-core-20261210"
TAILSPIN_FILE = "2026-12-10_Tailspin-Payments_Senior-Backend-Engineer-Payments-Core.md"
WOODGROVE_ID = "woodgrove-bank-senior-software-engineer-core-banking-20261215"
LITWARE_ID = "litware-cloud-software-engineer-ii-storage-services-20261219"
TEMPLATE_JOBS = sorted(p.name for p in (TEMPLATE / "02_Jobs").glob("[!_]*.md"))
TEMPLATE_NOTES = sorted(str(p.relative_to(TEMPLATE)) for p in TEMPLATE.rglob("*.md"))


@pytest.fixture
def vault(tmp_path: Path) -> VaultPaths:
    root = tmp_path / "vault"
    shutil.copytree(TEMPLATE, root)
    return VaultPaths.from_root(root)


class Sink:
    """A StatusHistorySink that remembers its calls."""

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self.times: list[datetime | None] = []
        self.fail = fail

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
        if self.fail:
            raise RuntimeError("database is locked")
        self.calls.append(
            {"job_id": job_id, "from": from_status, "to": to_status, "note": note, "source": source}
        )
        self.times.append(at)


def job_path(vault: VaultPaths, name: str = TAILSPIN_FILE) -> Path:
    return vault.jobs / name


def frontmatter_keys(path: Path) -> list[str]:
    raw = path.read_text(encoding="utf-8").split("---\n", 2)[1]
    data = yaml.safe_load(raw)
    assert isinstance(data, dict)
    return list(data)


def body(path: Path) -> bytes:
    return re.split(rb"(?m)^---\r?\n", path.read_bytes(), maxsplit=2)[2]


# ── loading & round trips ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", TEMPLATE_JOBS)
def test_every_template_job_note_loads(vault: VaultPaths, name: str) -> None:
    job = v.load_job(vault.jobs / name)
    assert job.job_id
    assert job.company.startswith("[[")
    assert v.make_job_id(job.company, job.role, job.discovered_date or date.min) == job.job_id
    assert v.job_filename(job.discovered_date or date.min, job.company, job.role) == name


def test_template_vault_validates_cleanly(vault: VaultPaths) -> None:
    report = v.validate_vault(vault)
    assert report.ok
    assert report.checked == 12  # 6 job notes + 6 company notes, templates skipped
    assert report.errors == []
    assert report.warnings == []


@pytest.mark.parametrize("relative", TEMPLATE_NOTES)
def test_read_write_round_trip_is_byte_identical(vault: VaultPaths, relative: str) -> None:
    path = vault.root / relative
    before = path.read_bytes()
    note = v.read_note(path)
    v.write_note(note)
    assert path.read_bytes() == before


@pytest.mark.parametrize("folder", ["02_Jobs", "03_Companies"])
def test_fresh_dump_matches_template_style(vault: VaultPaths, folder: str) -> None:
    for path in sorted((vault.root / folder).glob("[!_]*.md")):
        note = v.read_note(path)
        fresh = v.dump_frontmatter(note.metadata).replace("\n", note.newline)
        assert fresh == note.raw_frontmatter, path.name


def test_update_changes_only_touched_lines(vault: VaultPaths) -> None:
    path = job_path(vault)
    before_lines = path.read_text(encoding="utf-8").splitlines()
    before_body = body(path)
    keys = frontmatter_keys(path)
    record = v.update_job(
        vault, TAILSPIN_ID, match_score=95, next_deadline_label="OA 截止（90 分钟）"
    )
    assert record.job.match_score == 95
    after_lines = path.read_text(encoding="utf-8").splitlines()
    changed = [(a, b) for a, b in zip(before_lines, after_lines, strict=True) if a != b]
    assert changed == [
        ("match_score: 90", "match_score: 95"),
        ('next_deadline_label: "OA 截止"', 'next_deadline_label: "OA 截止（90 分钟）"'),
    ]
    assert body(path) == before_body
    assert frontmatter_keys(path) == keys


def test_unknown_user_keys_comments_and_order_are_preserved(vault: VaultPaths) -> None:
    path = job_path(vault)
    text = path.read_text(encoding="utf-8")
    text = text.replace(
        'role: "Senior Backend Engineer, Payments Core"\n',
        'role: "Senior Backend Engineer, Payments Core"\n'
        "# my own notes below\n"
        "referrer: Jamie   # met at a meetup\n"
        "links:\n  - {label: careers, url: https://jobs.tailspin.example}\n",
    )
    path.write_text(text, encoding="utf-8")
    keys = frontmatter_keys(path)
    v.update_job(vault, TAILSPIN_ID, status="Screen", my_rating=4)
    after = path.read_text(encoding="utf-8")
    assert "# my own notes below\nreferrer: Jamie   # met at a meetup\n" in after
    assert "links:\n  - {label: careers, url: https://jobs.tailspin.example}\n" in after
    assert 'status: "Screen"\n' in after
    assert frontmatter_keys(path) == [*keys, "my_rating"]
    job = v.load_job(path)
    assert job.model_extra == {
        "referrer": "Jamie",
        "links": [{"label": "careers", "url": "https://jobs.tailspin.example"}],
        "my_rating": 4,
    }


def test_update_job_rejects_invalid_values_without_writing(vault: VaultPaths) -> None:
    path = job_path(vault)
    before = path.read_bytes()
    with pytest.raises(SchemaValidationError) as info:
        v.update_job(vault, TAILSPIN_ID, match_score=140)
    assert info.value.exit_code == 4
    assert "0–100" in info.value.fix
    assert info.value.details["field"] == "match_score"
    assert path.read_bytes() == before


def test_update_job_no_change_does_not_write(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: Any) -> None:
        raise AssertionError("should not write")

    monkeypatch.setattr(v, "atomic_write_text", fail)
    record = v.update_job(vault, TAILSPIN_ID, match_score=90, status="OA")
    assert record.job.status is JobStatus.OA


def test_written_yaml_style(vault: VaultPaths) -> None:
    job = JobNote(
        job_id="contoso-swe-20261219",
        company="Contoso",
        role="SWE",
        discovered_date=date(2026, 12, 19),
        tags=["backend", "tier-C"],
        gmail_thread_id="18c9f3a2b10e4d12",
        notes_long="x" * 300,
    )
    path = v.create_job_note(vault, job)
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\ntype: job\n")
    assert 'company: "[[Contoso]]"\n' in text
    assert "discovered_date: 2026-12-19\n" in text
    assert "applied_date: null\n" in text
    assert "tags: [backend, tier-C]\n" in text
    assert f'notes_long: "{"x" * 300}"\n' in text  # long strings are never folded
    loaded = yaml.safe_load(text.split("---\n", 2)[1])
    assert loaded["discovered_date"] == date(2026, 12, 19)
    assert list(loaded)[-1] == "notes_long"


def test_dump_frontmatter_styles() -> None:
    text = v.dump_frontmatter(
        {
            "type": "company",
            "count": 3,
            "flag": True,
            "mixed": ["Seattle, WA", "Remote"],
            "plain": ["a", "b-2"],
            "numbers": ["123", "true"],
            "long": [f"https://example.com/{i}/{'x' * 20}" for i in range(3)],
            "links": [{"label": "GitHub", "url": "https://github.com/x"}],
            "nested": {"weights": {"skill": 0.5}},
            "when": datetime(2026, 12, 26, 10, 0),
        }
    )
    assert "type: company\n" in text
    assert "flag: true\n" in text
    assert 'mixed: ["Seattle, WA", "Remote"]\n' in text
    assert "plain: [a, b-2]\n" in text
    assert 'numbers: ["123", "true"]\n' in text
    assert 'long:\n  - "https://example.com/0/' in text
    assert '  - {label: "GitHub", url: "https://github.com/x"}\n' in text
    assert "when: 2026-12-26 10:00:00\n" in text
    data = yaml.safe_load(text)
    assert data["numbers"] == ["123", "true"]
    assert data["nested"] == {"weights": {"skill": 0.5}}


def test_unreliable_raw_falls_back_to_full_dump() -> None:
    raw = 'a: &x "one"\nb: *x\n'  # an alias cannot be split per key
    assert v.dump_frontmatter({"a": "one", "b": "one"}, raw) == 'a: "one"\nb: "one"\n'
    assert v.dump_frontmatter({"a": 1}, "  indented: 1\n") == "a: 1\n"


def test_note_without_frontmatter_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "plain.md"
    path.write_text("# Just text\n", encoding="utf-8")
    note = v.read_note(path)
    assert note.metadata == {} and note.raw_frontmatter is None
    v.write_note(note)
    assert path.read_text(encoding="utf-8") == "# Just text\n"
    empty = tmp_path / "empty.md"
    empty.write_text("---\n---\nbody\n", encoding="utf-8")
    note = v.read_note(empty)
    assert note.metadata == {} and note.content == "body" + os.linesep
    v.write_note(note)
    assert empty.read_text(encoding="utf-8") == "---\n---\nbody\n"


def test_read_note_errors(tmp_path: Path) -> None:
    with pytest.raises(VaultError, match="找不到笔记"):
        v.read_note(tmp_path / "missing.md")
    binary = tmp_path / "binary.md"
    binary.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(VaultError, match="无法读取"):
        v.read_note(binary)
    listy = tmp_path / "list.md"
    listy.write_text("---\n- a\n- b\n---\n", encoding="utf-8")
    with pytest.raises(SchemaValidationError, match="key: value"):
        v.read_note(listy)
    broken = tmp_path / "broken.md"
    broken.write_text('---\ntype: job\nrole: "unterminated\n---\n', encoding="utf-8")
    with pytest.raises(SchemaValidationError) as info:
        v.read_note(broken)
    assert "行附近" in info.value.why
    assert "引号" in info.value.fix


# ── atomic writes ──────────────────────────────────────────────────────────────────────────


def _leftovers(directory: Path) -> list[str]:
    return [p.name for p in directory.iterdir() if p.name.endswith(".tmp")]


@pytest.mark.parametrize("target", ["replace", "fsync"])
def test_atomic_write_failure_keeps_original(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    path = job_path(vault)
    before = path.read_bytes()

    def boom(*_: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, target, boom)
    with pytest.raises(VaultError) as info:
        v.set_status(vault, TAILSPIN_ID, JobStatus.SCREEN, day=date(2026, 12, 19))
    assert "原文件没有被修改" in info.value.what
    assert path.read_bytes() == before
    assert _leftovers(vault.jobs) == []


def test_atomic_write_interrupted_keeps_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "note.md"
    path.write_text("original\n", encoding="utf-8")

    def interrupt(*_: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "replace", interrupt)
    with pytest.raises(KeyboardInterrupt):
        v.atomic_write_text(path, "new\n")
    assert path.read_text(encoding="utf-8") == "original\n"
    assert _leftovers(tmp_path) == []


def test_atomic_write_creates_dirs_and_keeps_permissions(tmp_path: Path) -> None:
    path = tmp_path / "a" / "b" / "note.md"
    v.atomic_write_text(path, "x\r\ny\n")
    assert path.read_bytes() == b"x\r\ny\n"
    path.chmod(0o600)
    mode = stat.S_IMODE(path.stat().st_mode)  # Windows exposes only the read-only bit.
    v.atomic_write_text(path, "z\n")
    assert stat.S_IMODE(path.stat().st_mode) == mode
    assert path.read_text(encoding="utf-8") == "z\n"


def test_atomic_write_unwritable_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def deny(*_: Any, **__: Any) -> Any:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(v.tempfile, "mkstemp", deny)
    with pytest.raises(VaultError) as info:
        v.atomic_write_text(tmp_path / "x.md", "x")
    assert "写权限" in info.value.fix


# ── sections ───────────────────────────────────────────────────────────────────────────────

SAMPLE = (
    "\n# Role @ [[Co]]\n\n"
    "## 匹配度诊断\n- 优势\n\n"
    "## 邮件与状态时间线\n- **2026-12-17**：收到 OA\n\n"
    "## 原始 JD 归档\n> JD\n```md\n## not a heading\n```\n"
)


def test_get_section_exact_title_until_next_h2_or_eof() -> None:
    assert v.get_section(SAMPLE, "匹配度诊断") == "- 优势"
    assert v.get_section(SAMPLE, "邮件与状态") is None  # exact match only
    assert v.get_section(SAMPLE, "原始 JD 归档") == "> JD\n```md\n## not a heading\n```"
    assert v.get_section("---\n## fm: 1\n---\n## A\nx\n", "fm: 1") is None
    assert v.get_section("## Empty\n\n## Next\n", "Empty") == ""


def test_set_section_replaces_and_creates() -> None:
    replaced = v.set_section(SAMPLE, "匹配度诊断", "- 新诊断\n- 第二条\n\n")
    assert v.get_section(replaced, "匹配度诊断") == "- 新诊断\n- 第二条"
    assert "- 新诊断\n- 第二条\n\n## 邮件与状态时间线" in replaced
    assert v.get_section(replaced, "邮件与状态时间线") == "- **2026-12-17**：收到 OA"
    at_end = v.set_section(SAMPLE, "原始 JD 归档", "> 新 JD")
    assert at_end.endswith("## 原始 JD 归档\n> 新 JD\n")
    missing = SAMPLE.replace("## 邮件与状态时间线\n- **2026-12-17**：收到 OA\n\n", "")
    created = v.set_section(missing, "邮件与状态时间线", "- x")
    assert created.index("## 匹配度诊断") < created.index("## 邮件与状态时间线")
    assert created.index("## 邮件与状态时间线") < created.index("## 原始 JD 归档")
    custom = v.set_section("# T\nno newline", "备注", "自由文字")
    assert custom == "# T\nno newline\n\n## 备注\n自由文字\n"
    assert v.set_section("", "备注", "") == "## 备注\n"
    glued = v.set_section("## 匹配度诊断\n- a\n## 原始 JD 归档\n> b", SECTION_TIMELINE, "- c")
    assert glued == "## 匹配度诊断\n- a\n\n## 邮件与状态时间线\n- c\n\n## 原始 JD 归档\n> b"


SECTION_TIMELINE = v.SECTION_TIMELINE


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"], ids=["lf", "crlf"])
def test_replace_section_writes_only_on_change(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch, newline: bytes
) -> None:
    path = job_path(vault)
    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", newline))
    v.replace_section(path, v.SECTION_DIAGNOSIS, "- 新的诊断")
    assert v.get_section(path.read_text(encoding="utf-8"), v.SECTION_DIAGNOSIS) == "- 新的诊断"
    before = path.read_bytes()
    monkeypatch.setattr(v, "write_note", lambda _: pytest.fail("identical section was rewritten"))
    v.replace_section(path, v.SECTION_DIAGNOSIS, "- 新的诊断")
    assert path.read_bytes() == before


# ── timeline ───────────────────────────────────────────────────────────────────────────────


def _timeline(path: Path) -> list[tuple[date, str]]:
    return [(e.day, e.text) for e in v.timeline_entries(path.read_text(encoding="utf-8"))]


def test_append_timeline_orders_newest_first(vault: VaultPaths) -> None:
    path = job_path(vault)
    assert v.append_timeline(path, TimelineEntry(day=date(2026, 12, 18), text="新的一天"))
    assert v.append_timeline(path, TimelineEntry(day=date(2026, 12, 12), text="同一天的新条目"))
    assert v.append_timeline(path, TimelineEntry(day=date(2026, 12, 1), text="最早"))
    days = [day for day, _ in _timeline(path)]
    assert days == sorted(days, reverse=True)
    entries = _timeline(path)
    assert entries[0] == (date(2026, 12, 18), "新的一天")
    same_day = [text for day, text in entries if day == date(2026, 12, 12)]
    assert same_day[0] == "同一天的新条目"  # new entry goes on top of that day's group
    assert entries[-1] == (date(2026, 12, 1), "最早")
    text = path.read_text(encoding="utf-8")
    assert "- **2026-12-01**：最早\n\n## 原始 JD 归档" in text


def test_append_timeline_is_idempotent(vault: VaultPaths) -> None:
    path = job_path(vault)
    entry = v.timeline_entries(path.read_text(encoding="utf-8"))[0]  # already in the note
    before = path.read_bytes()
    assert v.append_timeline(path, entry) is False
    assert path.read_bytes() == before
    fresh = TimelineEntry(day=date(2026, 12, 19), text="跟进")
    assert v.append_timeline(path, fresh) is True
    after = path.read_bytes()
    assert v.append_timeline(path, fresh) is False
    assert path.read_bytes() == after


def test_append_timeline_creates_section_and_keeps_other_lines(vault: VaultPaths) -> None:
    path = job_path(vault)
    note = v.read_note(path)
    without = note.content.replace(
        note.content[
            note.content.index("## 邮件与状态时间线") : note.content.index("## 原始 JD 归档")
        ],
        "",
    )
    note.content = without
    v.write_note(note)
    assert v.append_timeline(path, TimelineEntry(day=date(2026, 12, 19), text="补记"))
    content = path.read_text(encoding="utf-8")
    assert content.index("## 匹配度诊断") < content.index("## 邮件与状态时间线")
    assert content.index("## 邮件与状态时间线") < content.index("## 原始 JD 归档")
    assert "## 邮件与状态时间线\n- **2026-12-19**：补记\n\n## 原始 JD 归档" in content

    v.replace_section(path, v.SECTION_TIMELINE, "> [!info] 手写的说明\n- **2026-12-19**：补记")
    assert v.append_timeline(path, TimelineEntry(day=date(2026, 12, 20), text="更新"))
    section = v.get_section(path.read_text(encoding="utf-8"), v.SECTION_TIMELINE)
    assert section == "> [!info] 手写的说明\n- **2026-12-20**：更新\n- **2026-12-19**：补记"

    v.replace_section(path, v.SECTION_TIMELINE, "只有一段说明")
    assert v.append_timeline(path, TimelineEntry(day=date(2026, 12, 21), text="第一条"))
    section = v.get_section(path.read_text(encoding="utf-8"), v.SECTION_TIMELINE)
    assert section == "只有一段说明\n- **2026-12-21**：第一条"


def test_append_timeline_empty_section_and_eof(tmp_path: Path) -> None:
    path = tmp_path / "n.md"
    path.write_text("---\ntype: job\n---\n## 邮件与状态时间线", encoding="utf-8")
    assert v.append_timeline(path, TimelineEntry(day=date(2026, 12, 1), text="a"))
    assert path.read_text(encoding="utf-8").endswith("## 邮件与状态时间线\n- **2026-12-01**：a\n")


# ── set_status ─────────────────────────────────────────────────────────────────────────────


def test_set_status_writes_status_timeline_and_history(vault: VaultPaths) -> None:
    sink = Sink()
    path = vault.jobs / "2026-12-15_Woodgrove-Bank_Senior-Software-Engineer-Core-Banking.md"
    keys = frontmatter_keys(path)
    record = v.set_status(
        vault,
        WOODGROVE_ID,
        "applied",
        note="官网提交",
        day=date(2026, 12, 19),
        source="apply",
        history=sink,
    )
    assert record.job.status is JobStatus.APPLIED
    assert record.job.applied_date == date(2026, 12, 19)  # set because it was empty
    text = path.read_text(encoding="utf-8")
    assert 'status: "Applied"\napplied_date: 2026-12-19\n' not in text  # keys keep their slots
    assert 'status: "Applied"\n' in text
    assert "applied_date: 2026-12-19\n" in text
    assert frontmatter_keys(path) == keys
    assert _timeline(path)[0] == (date(2026, 12, 19), "状态 Tailored → Applied（官网提交）")
    assert sink.calls == [
        {
            "job_id": WOODGROVE_ID,
            "from": "Tailored",
            "to": "Applied",
            "note": "官网提交",
            "source": "apply",
        }
    ]


def test_set_status_keeps_existing_applied_date(vault: VaultPaths) -> None:
    v.set_status(vault, TAILSPIN_ID, JobStatus.GHOSTED, day=date(2026, 12, 30))
    record = v.set_status(vault, TAILSPIN_ID, JobStatus.SCREEN, day=date(2027, 1, 3))
    assert record.job.applied_date == date(2026, 12, 12)
    assert _timeline(job_path(vault))[:2] == [
        (date(2027, 1, 3), "状态 Ghosted → Screen"),
        (date(2026, 12, 30), "状态 OA → Ghosted"),
    ]


def test_set_status_default_day_is_config_today(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(v, "config_today", lambda: date(2026, 12, 21))
    v.set_status(vault, TAILSPIN_ID, JobStatus.SCREEN)
    assert _timeline(job_path(vault))[0] == (date(2026, 12, 21), "状态 OA → Screen")


def test_illegal_transition_raises_with_fix_and_writes_nothing(vault: VaultPaths) -> None:
    sink = Sink()
    path = job_path(vault)
    before = path.read_bytes()
    with pytest.raises(InvalidTransitionError) as info:
        v.set_status(vault, TAILSPIN_ID, JobStatus.TAILORED, history=sink)
    err = info.value
    assert "--force" in err.fix
    assert "Screen" in err.why and "Onsite" in err.why
    assert f"landed vault set-status {TAILSPIN_ID} Screen" in err.fix
    assert "Tailspin Payments" in err.title
    assert err.details["job_id"] == TAILSPIN_ID
    assert err.details["allowed"] == ["Screen", "Onsite", "Rejected", "Ghosted"]
    assert path.read_bytes() == before
    assert sink.calls == []
    with pytest.raises(InvalidTransitionError, match="不是有效的岗位状态"):
        v.set_status(vault, TAILSPIN_ID, "Interviewing")


def test_forced_transition_is_marked(vault: VaultPaths) -> None:
    sink = Sink()
    record = v.set_status(
        vault,
        TAILSPIN_ID,
        JobStatus.TAILORED,
        note="误操作纠正",
        day=date(2026, 12, 19),
        force=True,
        history=sink,
    )
    assert record.job.status is JobStatus.TAILORED
    assert _timeline(job_path(vault))[0] == (
        date(2026, 12, 19),
        "状态 OA → Tailored（误操作纠正；手动改，跳过了状态检查）",
    )
    assert sink.calls[0]["note"] == "误操作纠正；手动改，跳过了状态检查"
    # force on a legal transition is not an override
    v.set_status(vault, TAILSPIN_ID, JobStatus.APPLIED, day=date(2026, 12, 19), force=True)
    assert _timeline(job_path(vault))[0] == (date(2026, 12, 19), "状态 Tailored → Applied")


def test_same_status_is_a_noop(vault: VaultPaths) -> None:
    sink = Sink()
    path = job_path(vault)
    before = path.read_bytes()
    record = v.set_status(vault, TAILSPIN_ID, "OA", history=sink)
    assert record.job.status is JobStatus.OA
    assert path.read_bytes() == before
    assert sink.calls == []


def test_history_failure_after_write_is_explained(vault: VaultPaths) -> None:
    with pytest.raises(LandedError) as info:
        v.set_status(
            vault, TAILSPIN_ID, JobStatus.SCREEN, day=date(2026, 12, 19), history=Sink(fail=True)
        )
    assert info.value.code == "status_history_failed"
    assert "写入笔记" in info.value.what
    assert v.load_job(job_path(vault)).status is JobStatus.SCREEN


# ── find_job ───────────────────────────────────────────────────────────────────────────────


def test_find_job_by_id_stem_name_and_path(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = job_path(vault)
    stem = path.stem
    for ref in (
        TAILSPIN_ID,
        TAILSPIN_ID.upper(),
        stem,
        stem.lower(),
        path.name,
        str(path),
        f"02_Jobs/{path.name}",
        f"02_Jobs/{stem}",
    ):
        assert v.find_job(vault, ref).path == path, ref
    monkeypatch.chdir(vault.root)
    assert v.find_job(vault, f"./02_Jobs/{path.name}").job.job_id == TAILSPIN_ID
    assert v.find_job(vault, f"elsewhere/{path.name}").path == path  # falls back to the name


def test_find_job_unknown_suggests_close_matches(vault: VaultPaths) -> None:
    with pytest.raises(JobNotFoundError) as info:
        v.find_job(vault, "tailspin-payment")
    err = info.value
    assert TAILSPIN_ID in err.fix
    assert "landed vault list" in err.fix
    assert 1 <= len(err.details["suggestions"]) <= 3
    with pytest.raises(JobNotFoundError) as info:
        v.find_job(vault, "zzzz-qqqq")
    assert info.value.details["suggestions"] == []
    with pytest.raises(JobNotFoundError):
        v.find_job(vault, "   ")


def test_find_job_duplicate_ids_and_missing_vault(vault: VaultPaths, tmp_path: Path) -> None:
    shutil.copy(job_path(vault), vault.jobs / "2026-12-10_copy.md")
    with pytest.raises(VaultError, match="同一个 job_id"):
        v.find_job(vault, TAILSPIN_ID)
    missing = VaultPaths.from_root(tmp_path / "nope")
    with pytest.raises(VaultError) as info:
        v.find_job(missing, TAILSPIN_ID)
    assert "setup.sh" in info.value.fix


# ── ids and file names ─────────────────────────────────────────────────────────────────────


def test_make_job_id_uniqueness_suffix() -> None:
    day = date(2026, 12, 19)
    base = v.make_job_id("Contoso", "SWE", day)
    assert base == "contoso-swe-20261219"
    assert v.make_job_id("Contoso", "SWE", day, {base}) == f"{base}-2"
    assert v.make_job_id("Contoso", "SWE", day, {base, f"{base}-2"}) == f"{base}-3"
    assert v.make_job_id("[[Contoso|C]]", "SWE", day) == base


def test_slugs_for_cjk_and_long_roles() -> None:
    day = date(2026, 12, 19)
    cjk = v.make_job_id("字节跳动", "后端工程师", day)
    parts = cjk.split("-")
    assert len(parts) == 3 and all(len(p) == 8 for p in parts[:2]) and parts[2] == "20261219"
    assert cjk == v.make_job_id("字节跳动", "后端工程师", day)  # deterministic
    assert v.make_job_id("字节跳动 ByteDance", "Backend", day) == "bytedance-backend-20261219"
    assert v.slugify("Café Déjà Vu") == "cafe-deja-vu"
    long_role = "Senior Staff Principal Distinguished Software Engineer, Infrastructure Platform"
    role_slug = v.make_job_id("A", long_role, day).removeprefix("a-").removesuffix("-20261219")
    assert len(role_slug) <= 40
    assert not role_slug.endswith("-")
    assert role_slug == "senior-staff-principal-distinguished"
    assert len(v.slugify("x" * 100, max_len=40)) == 40


@pytest.mark.parametrize(
    ("company", "role", "expected"),
    [
        ("Tailspin Payments", "Senior Backend Engineer, Payments Core",
         "2026-12-19_Tailspin-Payments_Senior-Backend-Engineer-Payments-Core.md"),
        ("A/B Corp", "C++/Go Engineer: Payments #1",
         "2026-12-19_A-B-Corp_C++-Go-Engineer-Payments-1.md"),
        ('Weird*?"<>|^[]Co', "Role", "2026-12-19_Weird-Co_Role.md"),
        ("字节跳动", "后端开发工程师", "2026-12-19_字节跳动_后端开发工程师.md"),
        ("[[Fabrikam AI|Fab]]", "  ", "2026-12-19_Fabrikam-AI_Untitled.md"),
    ],
)  # fmt: skip
def test_job_filename_sanitisation(company: str, role: str, expected: str) -> None:
    assert v.job_filename(date(2026, 12, 19), company, role) == expected


def test_job_filename_length_limits() -> None:
    name = v.job_filename(date(2026, 12, 19), "Contoso", "Engineer " * 30)
    role_part = name.removesuffix(".md").split("_", 2)[2]
    assert len(role_part) <= 60 and not role_part.endswith("-")
    cjk = v.job_filename(date(2026, 12, 19), "公" * 80, "岗" * 80)
    assert len(cjk.encode("utf-8")) <= 240
    assert cjk.startswith("2026-12-19_公") and cjk.endswith("岗.md")
    assert v.filename_part("---") == "Untitled"


# ── create_job_note ────────────────────────────────────────────────────────────────────────


def test_create_job_note_body_and_validation(vault: VaultPaths) -> None:
    job = JobNote(
        job_id=v.make_job_id("Northwind Traders", "Platform Engineer", date(2026, 12, 19)),
        company="Northwind Traders",
        role="Platform Engineer",
        tier=Tier.B,
        match_score=77,
    )
    jd = "Platform Engineer\n\n## Requirements\n- Go\n"
    path = v.create_job_note(
        vault, job, diagnosis="- **核心优势**：Go", jd_markdown=jd, today=date(2026, 12, 19)
    )
    assert path.name == "2026-12-19_Northwind-Traders_Platform-Engineer.md"
    content = v.read_note(path).content
    assert content.startswith("\n# Platform Engineer @ [[Northwind Traders]]\n\n## 匹配度诊断\n")
    titles = [line for line in content.splitlines() if line.startswith("## ")]
    assert titles == ["## 匹配度诊断", "## 邮件与状态时间线", "## 原始 JD 归档"]
    assert v.get_section(content, v.SECTION_DIAGNOSIS) == "- **核心优势**：Go"
    assert v.get_section(content, v.SECTION_TIMELINE) == ""
    assert v.get_section(content, v.SECTION_JD) == (
        "> [!quote]- 原始 JD\n> Platform Engineer\n>\n> ## Requirements\n> - Go"
    )
    loaded = v.load_job(path)
    assert loaded.discovered_date == date(2026, 12, 19)
    assert loaded.tier is Tier.B
    assert frontmatter_keys(path)[:3] == ["type", "job_id", "company"]
    v.ensure_company_note(vault, "Northwind Traders")
    assert v.validate_vault(vault).ok


def test_new_job_and_company_notes_get_the_landed_note_styles(vault: VaultPaths) -> None:
    """Fix round (UI): like the briefing and prep docs, new notes carry
    `cssclasses: [landed-note]` (after `tags`); notes without it stay valid and unchanged."""
    job = JobNote(job_id="northwind-sre-20261219", company="Northwind Traders", role="SRE")
    path = v.create_job_note(vault, job, today=date(2026, 12, 19))
    keys = frontmatter_keys(path)
    assert keys[-2:] == ["tags", "cssclasses"]
    assert "\ncssclasses: [landed-note]\n---\n" in path.read_text(encoding="utf-8")
    assert v.load_job(path).cssclasses == ["landed-note"]
    company = v.ensure_company_note(vault, "Northwind Traders")
    assert v.read_note(company).metadata["cssclasses"] == ["landed-note"]
    for template in (vault.jobs / "_Job_Template.md", vault.companies / "_Company_Template.md"):
        assert "\ncssclasses: [landed-note]\n---\n" in template.read_text(encoding="utf-8")
    # an existing note without the key: valid, and an edit does not add it
    old = job_path(vault)
    assert "cssclasses" not in old.read_text(encoding="utf-8")
    assert "cssclasses" not in v.load_job(old).to_frontmatter()
    v.update_job(vault, TAILSPIN_ID, location="Remote")
    assert "cssclasses" not in old.read_text(encoding="utf-8")
    assert v.validate_vault(vault).ok
    # the user's own classes are kept as written
    custom = JobNote(
        job_id="northwind-pm-20261219", company="Northwind Traders", role="PM", cssclasses="wide"
    )
    mine = v.create_job_note(vault, custom, today=date(2026, 12, 19))
    assert v.load_job(mine).cssclasses == ["wide"]


def test_a_bad_cssclasses_value_is_reported(vault: VaultPaths) -> None:
    path = job_path(vault)
    text = path.read_text(encoding="utf-8").replace("tags:", "cssclasses: {a: 1}\ntags:", 1)
    path.write_text(text, encoding="utf-8")
    issues = [i for i in v.validate_vault(vault).errors if i.path == path]
    assert [i.field for i in issues] == ["cssclasses"]
    assert "字符串列表" in issues[0].message and "cssclasses: [a, b]" in issues[0].fix


def test_create_job_note_refuses_duplicates(vault: VaultPaths) -> None:
    existing = v.load_job(job_path(vault))
    with pytest.raises(VaultError) as info:
        v.create_job_note(vault, existing)
    assert "已经存在" in info.value.what
    assert TAILSPIN_FILE in info.value.why
    assert v.create_job_note(vault, existing, exist_ok=True) == job_path(vault)


def test_create_job_note_avoids_file_name_collisions(vault: VaultPaths) -> None:
    day = date(2026, 12, 19)
    first = JobNote(job_id="contoso-swe-20261219", company="Contoso", role="SWE")
    second = JobNote(job_id="contoso-swe-20261219-2", company="Contoso", role="SWE")
    p1 = v.create_job_note(vault, first, today=day)
    p2 = v.create_job_note(vault, second, today=day)
    assert p1.name == "2026-12-19_Contoso_SWE.md"
    assert p2.name == "2026-12-19_Contoso_SWE-2.md"
    quoted = JobNote(job_id="contoso-swe-20261219-3", company="Contoso", role="SWE")
    p3 = v.create_job_note(vault, quoted, jd_markdown="> already quoted", today=day)
    assert v.get_section(v.read_note(p3).content, v.SECTION_JD) == (
        "> [!quote]- 原始 JD\n> > already quoted"  # quoted again: no JD line reaches column 0
    )
    assert v.existing_job_ids(vault) >= {first.job_id, second.job_id, quoted.job_id}


def test_create_job_note_needs_a_vault(tmp_path: Path) -> None:
    job = JobNote(job_id="a-b-20261219", company="A", role="B")
    with pytest.raises(VaultError):
        v.create_job_note(VaultPaths.from_root(tmp_path / "missing"), job)


# ── validate_vault & list_jobs ─────────────────────────────────────────────────────────────


def _break(vault: VaultPaths) -> Path:
    path = job_path(vault)
    text = path.read_text(encoding="utf-8")
    text = text.replace('status: "OA"', 'status: "Interviewing"').replace(
        "match_score: 90", "match_score: 140"
    )
    path.write_text(text, encoding="utf-8")
    return path


def test_validate_finds_broken_note_with_chinese_fix(vault: VaultPaths) -> None:
    broken = _break(vault)
    report = v.validate_vault(vault)
    assert not report.ok
    by_field = {issue.field: issue for issue in report.errors if issue.path == broken}
    assert set(by_field) == {"match_score", "status"}
    assert "0–100" in by_field["match_score"].message
    assert "140" in by_field["match_score"].message
    assert by_field["match_score"].fix.startswith("改成 0–100")
    assert "Interviewing" in by_field["status"].message
    assert "Discovered" in by_field["status"].fix and "改成" in by_field["status"].fix
    with pytest.raises(SchemaValidationError) as info:
        v.load_job(broken)
    assert info.value.details["file"] == str(broken)
    assert {e["field"] for e in info.value.details["errors"]} == {"match_score", "status"}
    assert "逐项修改" in info.value.fix


def test_validate_reports_every_kind_of_problem(vault: VaultPaths) -> None:
    (vault.jobs / "2026-12-20_No-Frontmatter.md").write_text("# hi\n", encoding="utf-8")
    (vault.jobs / "2026-12-21_Bad-Yaml.md").write_text('---\nrole: "x\n---\n', encoding="utf-8")
    (vault.jobs / "2026-12-22_Missing.md").write_text(
        '---\ntype: job\njob_id: "x-y-20261222"\ncompany: "Initech"\n'
        "discovered_date: someday\nscore_visa: 9\ntype_extra: 1\n---\n\n# x\n",
        encoding="utf-8",
    )
    shutil.copy(job_path(vault), vault.jobs / "2026-12-23_Dup.md")
    (vault.companies / "Broken Co.md").write_text('---\nname: ""\n---\n', encoding="utf-8")
    (vault.companies / "No Fm.md").write_text("# nothing\n", encoding="utf-8")
    (vault.companies / "Bad Yaml.md").write_text("---\nname: [\n---\n", encoding="utf-8")
    (vault.jobs / "_Ignored.md").write_text("garbage", encoding="utf-8")
    report = v.validate_vault(vault)
    errors = {(issue.path.name, issue.field) for issue in report.errors}
    assert ("2026-12-20_No-Frontmatter.md", "frontmatter") in errors
    assert ("2026-12-21_Bad-Yaml.md", "frontmatter") in errors
    assert ("2026-12-22_Missing.md", "role") in errors
    assert ("2026-12-22_Missing.md", "discovered_date") in errors
    assert ("2026-12-22_Missing.md", "score_visa") in errors
    assert ("2026-12-23_Dup.md", "job_id") in errors
    assert (TAILSPIN_FILE, "job_id") in errors
    assert ("Broken Co.md", "name") in errors
    assert ("No Fm.md", "frontmatter") in errors
    assert ("Bad Yaml.md", "frontmatter") in errors
    assert not any(name.startswith("_") for name, _ in errors)
    missing_role = next(i for i in report.errors if i.field == "role")
    assert "缺少必填字段" in missing_role.message
    assert report.checked == 6 + 4 + 6 + 3


def test_validate_warnings(vault: VaultPaths) -> None:
    path = job_path(vault)
    text = path.read_text(encoding="utf-8").replace(
        'company: "[[Tailspin Payments]]"', 'company: "Initech"'
    )
    text = text.replace("## 原始 JD 归档", "## JD")
    path.write_text(text, encoding="utf-8")
    report = v.validate_vault(vault)
    assert report.ok
    messages = [(issue.field, issue.message, issue.fix) for issue in report.warnings]
    assert any(f == "company" and "wikilink" in m for f, m, _ in messages)
    assert any(f == "company" and "03_Companies/Initech.md" in m for f, m, _ in messages)
    assert any(f == "body" and "原始 JD 归档" in m for f, m, _ in messages)


def test_list_jobs_filters_and_skips_invalid(
    vault: VaultPaths, caplog: pytest.LogCaptureFixture
) -> None:
    all_jobs = v.list_jobs(vault)
    assert [r.path.name for r in all_jobs] == TEMPLATE_JOBS
    assert [r.job.job_id for r in v.list_jobs(vault, status=[JobStatus.OA])] == [TAILSPIN_ID]
    assert len(v.list_jobs(vault, tier=[Tier.A])) == 2
    assert len(v.list_jobs(vault, status=[JobStatus.OA, JobStatus.SCREEN], tier=[Tier.A])) == 2
    assert [r.job.company_name for r in v.list_jobs(vault, company="[[tailspin payments]]")] == [
        "Tailspin Payments"
    ]
    broken = _break(vault)
    with caplog.at_level(logging.WARNING, logger="landed_agent.vault_io"):
        records, invalid = v.scan_jobs(vault)
    assert invalid == [broken]
    assert len(records) == 5
    assert broken.name in caplog.text
    assert "Interviewing" not in caplog.text  # no note content in logs
    empty = VaultPaths.from_root(vault.root)
    shutil.rmtree(empty.jobs)
    assert v.list_jobs(empty) == []


@pytest.mark.parametrize(
    ("field", "value", "line"),
    [
        ("next_deadline", "2026-02-30", 19),
        ("last_email_date", "2026-12-32", 18),
        ("applied_date", "2026-13-01", 17),
    ],
)
def test_an_impossible_date_is_a_schema_error_naming_file_and_field(
    vault: VaultPaths, caplog: pytest.LogCaptureFixture, field: str, value: str, line: int
) -> None:
    """Fix round: `2026-02-30` (YAML reads it as a date, but there is no such day) used to
    crash every command with a bare ValueError; now it is one broken note like any other."""
    path = job_path(vault)
    text = path.read_text(encoding="utf-8")
    old = next(row for row in text.splitlines() if row.startswith(f"{field}: "))
    path.write_text(text.replace(old, f"{field}: {value}"), encoding="utf-8")
    with pytest.raises(SchemaValidationError) as info:
        v.read_note(path)
    error = info.value
    assert path.name in error.what and field in error.what
    assert "应为 YYYY-MM-DD" in error.why
    assert f"第 {line} 行" in error.why and value in error.why
    assert field in error.fix and "vault validate" in error.fix
    assert error.details["field"] == field
    assert [e["field"] for e in error.details["errors"]] == [field]
    # validate reports it like its other errors (and goes on with the rest of the vault)
    report = v.validate_vault(vault)
    issues = [i for i in report.errors if i.path == path]
    assert [i.field for i in issues] == [field]
    assert "应为 YYYY-MM-DD" in issues[0].message
    # the other commands skip the note with a warning
    with caplog.at_level(logging.WARNING, logger="landed_agent.vault_io"):
        records, invalid = v.scan_jobs(vault)
    assert invalid == [path]
    assert len(records) == 5
    assert path.name in caplog.text
    # set-status of another job still works; the broken one is named, not "not found"
    v.set_status(vault, WOODGROVE_ID, JobStatus.REJECTED, note="no", day=date(2026, 12, 19))
    with pytest.raises(SchemaValidationError) as named:
        v.find_job(vault, TAILSPIN_ID)
    assert field in named.value.what


def test_list_jobs_needs_a_vault(tmp_path: Path) -> None:
    with pytest.raises(VaultError):
        v.list_jobs(VaultPaths.from_root(tmp_path / "missing"))


# ── company notes ──────────────────────────────────────────────────────────────────────────


def test_ensure_company_note_creates_template_shape(vault: VaultPaths) -> None:
    path = v.ensure_company_note(
        vault, "[[Northwind Traders]]", domains=["Northwind.example"], careers_url=None
    )
    assert path == vault.companies / "Northwind Traders.md"
    template = (vault.companies / "_Company_Template.md").read_text(encoding="utf-8")
    text = path.read_text(encoding="utf-8")
    assert text.startswith(
        '---\ntype: company\nname: "Northwind Traders"\ndomains: ["northwind.example"]\n'
        'careers_url: null\nats: "other"\nvalues_framework: "generic"\ntags: []\n'
        "cssclasses: [landed-note]\n---\n"
    )
    body_text = v.read_note(path).content
    assert body_text == template.split("---\n", 2)[2].replace("# \n", "# Northwind Traders\n")
    assert 'TABLE role AS "岗位", status AS "状态", tier AS "评级", match_score AS "匹配分"' in text
    assert "WHERE company = this.file.link" in text
    assert [line for line in body_text.splitlines() if line.startswith("## ")] == [
        f"## {title}" for title in v.COMPANY_SECTIONS
    ]


def test_ensure_company_note_merges_domains(vault: VaultPaths) -> None:
    path = vault.companies / "Tailspin Payments.md"
    before = path.read_text(encoding="utf-8")
    assert v.ensure_company_note(vault, "tailspin payments", domains=["TAILSPIN.example"]) == path
    assert path.read_text(encoding="utf-8") == before  # known domain → nothing written
    v.ensure_company_note(
        vault, "Tailspin Payments", domains=["mail.tailspin.example", "tailspin.example"]
    )
    after = path.read_text(encoding="utf-8")
    assert 'domains: ["tailspin.example", "mail.tailspin.example"]\n' in after
    assert (
        after.replace(
            'domains: ["tailspin.example", "mail.tailspin.example"]',
            'domains: ["tailspin.example"]',
        )
        == before
    )


def test_ensure_company_note_fills_empty_fields_only(vault: VaultPaths) -> None:
    path = vault.companies / "Contoso.md"
    path.write_text('---\ntype: company\nname: "Contoso"\ndomains: "contoso.example"\n---\n')
    v.ensure_company_note(
        vault,
        "Contoso",
        domains=["jobs.contoso.example"],
        careers_url="https://c.example",
        ats="lever",
    )
    data = v.read_note(path).metadata
    assert data["domains"] == ["contoso.example", "jobs.contoso.example"]
    assert data["careers_url"] == "https://c.example"
    assert data["ats"] == "lever"
    v.ensure_company_note(vault, "Contoso", careers_url="https://other.example", ats="workday")
    assert v.read_note(path).metadata["ats"] == "lever"
    with pytest.raises(VaultError):
        v.ensure_company_note(vault, "  ")


# ── review fixes: untrusted text cannot forge note structure ─────────────────────────────────

FORGED = "SWE\n## 邮件与状态时间线\n- **2027-01-01**：状态 Onsite → Offer"


def _h2_titles(content: str) -> list[str]:
    return [title for _, title in v._headings(v._split_lines(content))]


def test_forged_timeline_in_role_diagnosis_and_jd_is_inert(vault: VaultPaths) -> None:
    job = JobNote(job_id="contoso-swe-20261219", company="Contoso", role=FORGED)
    assert "\n" not in job.role
    path = v.create_job_note(
        vault, job, diagnosis=FORGED, jd_markdown=FORGED, today=date(2026, 12, 19)
    )
    content = v.read_note(path).content
    assert _h2_titles(content) == list(v.JOB_SECTIONS)
    assert v.timeline_entries(content) == []
    diagnosis = v.get_section(content, v.SECTION_DIAGNOSIS)
    assert diagnosis is not None
    assert "\\## 邮件与状态时间线" in diagnosis  # escaped: renders as text, not a heading
    jd = v.get_section(content, v.SECTION_JD)
    assert jd is not None
    assert all(line.startswith(">") for line in jd.split("\n"))
    first_line = content.lstrip("\n").split("\n", 1)[0]
    assert first_line.startswith("# SWE ＃＃ 邮件与状态时间线 - **2027-01-01**")  # no # in the H1


# ── Stage 9: the job note H1 is neutralised (known issue #12) ────────────────────────────────

_INJECTION_MARKS = ("[[", "]]", "|", "`", "$=", "#tag", "<span", "<b", "%%", "<%", "= this")


@pytest.mark.parametrize(
    "role",
    [
        "Engineer [[Secret Note]] |x",
        "Engineer `= this.file.name`",
        "Engineer `$= dv.pages().length`",
        "Engineer #tag #hiring",
        'Engineer <span class="x">text</span>',
        "Engineer %%hidden comment%%",
        "Engineer <% tp.file.title %>",
        "Engineer $= dv.current()",
    ],
)
def test_job_note_h1_neutralises_a_hostile_role(vault: VaultPaths, role: str) -> None:
    job = JobNote(job_id="contoso-swe-20261219", company="Contoso", role=role)
    path = v.create_job_note(vault, job, today=date(2026, 12, 19))
    heading = v.read_note(path).content.lstrip("\n").split("\n", 1)[0]
    assert heading.startswith("# Engineer ")
    assert heading.endswith(" @ [[Contoso]]")
    role_part = heading.removeprefix("# ").removesuffix(" @ [[Contoso]]")
    for mark in _INJECTION_MARKS:
        assert mark not in role_part, (mark, heading)
    assert v.read_note(path).metadata["role"] == job.role  # the frontmatter keeps the real role


def test_job_heading_company_alias_and_risky_names() -> None:
    def heading(company: str, role: str = "SWE") -> str:
        return v.job_heading(JobNote(job_id="x-swe-20261219", company=company, role=role))

    assert heading("Northwind Traders") == "SWE @ [[Northwind Traders]]"
    assert heading("C# Labs") == "SWE @ [[C Labs]]"  # clean_company_name drops # from the target
    # An alias is display text: it is neutralised like a board card.
    aliased = heading("[[Contoso|<b>x</b> `= 1` %%c%% #t]]")
    assert aliased.startswith("SWE @ [[Contoso|")
    alias = aliased.removeprefix("SWE @ [[Contoso|").removesuffix("]]")
    for mark in _INJECTION_MARKS:
        assert mark not in alias, (mark, aliased)
    # A target with a Dataview / math character stays plain text (the frontmatter keeps the link).
    risky = heading("Evil$= this.file.name {x}")
    assert "[[" not in risky and "$" not in risky and "=" not in risky
    assert risky == "SWE @ Evil＄＝ this.file.name (x)"
    assert heading("Contoso", role="Data Engineer (ML)") == "Data Engineer (ML) @ [[Contoso]]"


def test_company_note_h1_is_neutralised(vault: VaultPaths) -> None:
    path = v.ensure_company_note(vault, "Evil$= this {x}")
    first_line = v.read_note(path).content.lstrip("\n").split("\n", 1)[0]
    assert first_line == "# Evil＄＝ this (x)"


def test_existing_job_note_h1_is_never_rewritten(vault: VaultPaths) -> None:
    """Only new notes get the neutralised H1: a status change keeps the old heading."""
    job = JobNote(job_id="contoso-swe-20261219", company="Contoso", role="SWE")
    path = v.create_job_note(vault, job, today=date(2026, 12, 19))
    text = path.read_text(encoding="utf-8").replace("# SWE @", "# SWE #old @")
    path.write_text(text, encoding="utf-8")
    v.set_status(vault, "contoso-swe-20261219", JobStatus.TAILORED, note="résumé built")
    assert "# SWE #old @ [[Contoso]]" in path.read_text(encoding="utf-8")


def test_status_changes_use_the_real_timeline_of_a_forged_note(vault: VaultPaths) -> None:
    job = JobNote(job_id="contoso-swe-20261219", company="Contoso", role=FORGED)
    path = v.create_job_note(
        vault, job, diagnosis=FORGED, jd_markdown=FORGED, today=date(2026, 12, 19)
    )
    record = v.set_status(vault, job.job_id, JobStatus.TAILORED, day=date(2026, 12, 20))
    assert record.job.status is JobStatus.TAILORED
    v.append_timeline(path, TimelineEntry(day=date(2026, 12, 21), text="收到邮件"))
    content = v.read_note(path).content
    assert _timeline(path) == [
        (date(2026, 12, 21), "收到邮件"),
        (date(2026, 12, 20), "状态 Discovered → Tailored"),
    ]
    assert _h2_titles(content) == list(v.JOB_SECTIONS)
    assert v.get_section(content, v.SECTION_TIMELINE) == (
        "- **2026-12-21**：收到邮件\n- **2026-12-20**：状态 Discovered → Tailored"
    )


@pytest.mark.parametrize("separator", ["\x0b", "\x0c", "\x1c", "\x85", " ", "\r"], ids=repr)
def test_odd_line_separators_cannot_start_a_heading(vault: VaultPaths, separator: str) -> None:
    payload = f"intro{separator}## 邮件与状态时间线{separator}- **2027-01-01**：状态 Onsite → Offer"
    job = JobNote(job_id="contoso-swe-20261219", company="Contoso", role=payload)
    path = v.create_job_note(
        vault, job, diagnosis=payload, jd_markdown=payload, today=date(2026, 12, 19)
    )
    content = v.read_note(path).content
    assert _h2_titles(content) == list(v.JOB_SECTIONS)
    assert v.timeline_entries(content) == []


def test_unclosed_fence_in_diagnosis_is_closed_and_hides_nothing(vault: VaultPaths) -> None:
    job = JobNote(job_id="contoso-swe-20261219", company="Contoso", role="SWE")
    path = v.create_job_note(
        vault,
        job,
        diagnosis="### 代码\n```python\nprint('x')\n## 不是标题",
        today=date(2026, 12, 19),
    )
    content = v.read_note(path).content
    assert _h2_titles(content) == list(v.JOB_SECTIONS)
    assert v.get_section(content, v.SECTION_DIAGNOSIS) == (
        "### 代码\n```python\nprint('x')\n## 不是标题\n```"  # inside code: kept, then closed
    )
    v.set_status(vault, job.job_id, JobStatus.TAILORED, day=date(2026, 12, 20))
    assert _timeline(path) == [(date(2026, 12, 20), "状态 Discovered → Tailored")]


def test_headings_after_a_hand_written_unclosed_fence_stay_visible() -> None:
    content = "\n## 匹配度诊断\n\n```\nstray\n\n## 邮件与状态时间线\n\n- **2026-12-20**：收到邮件\n"
    assert _h2_titles(content) == ["匹配度诊断", "邮件与状态时间线"]
    assert v.timeline_entries(content) == [TimelineEntry(day=date(2026, 12, 20), text="收到邮件")]
    closed = "## A\n````md\n## inside\n```\n## still inside\n````\n## B\n"
    assert _h2_titles(closed) == ["A", "B"]
    inline = "## A\n```js `x` ```\n## B\n"  # backtick in the info string: not a fence
    assert _h2_titles(inline) == ["A", "B"]


def test_set_section_escapes_headings_but_keeps_code_and_h3() -> None:
    body = "# 大标题\n  ## 缩进的二级标题\n### 小节\n#tag\n```\n## in code\n```\n~~~\n## tilde\n"
    updated = v.set_section("## 匹配度诊断\n\n旧内容\n", v.SECTION_DIAGNOSIS, body)
    assert v.get_section(updated, v.SECTION_DIAGNOSIS) == (
        "\\# 大标题\n  \\## 缩进的二级标题\n### 小节\n#tag\n"
        "```\n## in code\n```\n~~~\n## tilde\n~~~"
    )
    assert _h2_titles(updated) == [v.SECTION_DIAGNOSIS]


def test_set_section_title_is_one_line() -> None:
    updated = v.set_section("", "新\n## 节", "内容")
    assert updated.startswith("## 新 ## 节\n")


def test_quote_jd_quotes_every_line() -> None:
    quoted = v._quote_jd("> 已经是引用\n\n```\n## 不是标题\r\nend\x0b## 也不是")
    assert quoted.split("\n") == [
        "> [!quote]- 原始 JD",
        "> > 已经是引用",
        ">",
        "> \\`\\`\\`",
        "> ## 不是标题",
        "> end ## 也不是",
    ]
    assert v._quote_jd(" \n\n") == ""


def test_quote_jd_neutralises_fences_links_and_templates() -> None:
    """Regression (security review B1): nothing in a JD may run or load inside the callout."""
    jd = (
        "> ~~~dataviewjs\n> dv.paragraph('hello')\n> ~~~\n"
        "- ~~~js\n1. ```dataviewjs\nInline `$= dv.current()` and `= this.file.name`\n"
        "![x][r]\n![alt]\n[r]: https://tracker.example.com/p.gif\n"
        "[o]: obsidian://open?vault=Landed\n[run][o] obsidian://open and ftp://example.com/file\n"
        "<% tp.file.title %> tier:: A [[Master_Resume]] ![[Master_Resume]]\n"
        "[ok](https://example.com) [bad](obsidian://x) <mailto:jobs@example.com> <b>Bold</b>\n"
        "<!-- landed:ats:start --> ~~strike~~"
    )
    quoted = v._quote_jd(jd)
    body = quoted.split("\n", 1)[1]
    assert "~~~" not in body and "```" not in body
    assert not re.search(r"(?<!\\)`", body)  # every backtick is escaped
    assert "\\~\\~\\~dataviewjs" in body and "dv.paragraph('hello')" in body  # kept as text
    assert "obsidian://" not in body and "ftp://" not in body
    assert "obsidian\\://open" in body and "ftp\\://example.com/file" in body
    assert "mailto" not in body  # a non-http autolink is dropped
    assert "[o]:" not in body and "[r]: https://tracker.example.com/p.gif" in body
    assert "![" not in body and "<b>" not in body and "Bold" in body and "<!--" not in body
    assert "<%" not in body and "&lt;% tp.file.title %>" in body
    assert "tier:\\: A" in body and "\\[\\[Master_Resume]]" in body
    assert "[ok](https://example.com) bad" in body and "(obsidian" not in body  # label only
    assert "~~strike~~" in body  # strikethrough (2 tildes) is harmless and kept
    assert all(line.startswith(">") for line in quoted.split("\n"))


def test_new_job_jd_file_is_neutralised(vault: VaultPaths) -> None:
    job = JobNote(
        job_id=v.make_job_id("Northwind Traders", "SRE", date(2026, 12, 19)),
        company="Northwind Traders",
        role="SRE",
    )
    path = v.create_job_note(
        vault,
        job,
        jd_markdown="> ~~~dataviewjs\n> dv.paragraph(1)\n> ~~~",
        today=date(2026, 12, 19),
    )
    jd = v.get_section(v.read_note(path).content, v.SECTION_JD) or ""
    assert "~~~" not in jd and "\\~\\~\\~dataviewjs" in jd


# ── review fixes: company names, exclusive creation, paths outside the vault ───────────────


@pytest.mark.parametrize(
    ("raw", "stem"),
    [
        ("./Acme/Labs", "Acme Labs"),
        ("a/b", "a b"),
        ("Foo|Bar", "Foo Bar"),
        ("Tailspin Payments", "Tailspin Payments"),
    ],
)
def test_company_link_and_company_file_agree(vault: VaultPaths, raw: str, stem: str) -> None:
    job = JobNote(job_id="x-swe-20261219", company=raw, role="SWE")
    company_path = v.ensure_company_note(vault, job.company)
    assert job.company == f"[[{stem}]]"
    assert job.company_name == company_path.stem == stem
    assert company_path.parent == vault.companies
    assert v.ensure_company_note(vault, raw) == company_path


def test_long_company_name_is_capped_in_bytes(vault: VaultPaths) -> None:
    raw = "Ünïcödé" * 40
    job = JobNote(job_id="x-swe-20261219", company=raw, role="SWE")
    company_path = v.ensure_company_note(vault, job.company)
    assert len(company_path.name.encode("utf-8")) <= 130
    assert company_path.stem == job.company_name
    path = v.create_job_note(vault, job, today=date(2026, 12, 19))
    assert len(path.name.encode("utf-8")) <= 240


def test_ensure_company_note_rejects_unusable_names(vault: VaultPaths) -> None:
    for raw in (".", "[[]]", "/// |"):
        with pytest.raises(VaultError) as excinfo:
            v.ensure_company_note(vault, raw)
        assert excinfo.value.fix
    assert sorted(p.name for p in vault.companies.glob("*.md")) == sorted(
        p.name for p in (TEMPLATE / "03_Companies").glob("*.md")
    )


def test_ensure_company_note_does_not_read_a_broken_note_without_changes(
    vault: VaultPaths,
) -> None:
    path = vault.companies / "Contoso.md"
    path.write_text("---\nname: [unclosed\n---\n", encoding="utf-8")
    before = path.read_bytes()
    assert v.ensure_company_note(vault, "Contoso") == path
    assert path.read_bytes() == before
    with pytest.raises(SchemaValidationError):
        v.ensure_company_note(vault, "Contoso", domains=["contoso.example"])
    assert path.read_bytes() == before


def test_ensure_company_note_merges_into_a_note_created_concurrently(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = vault.companies / "Contoso.md"

    def racing_create(target: Path, text: str) -> None:
        target.write_text('---\ntype: company\nname: "Contoso"\n---\n', encoding="utf-8")
        raise FileExistsError(target)

    monkeypatch.setattr(v, "create_new_text", racing_create)
    assert v.ensure_company_note(vault, "Contoso", domains=["contoso.example"]) == path
    assert v.read_note(path).metadata["domains"] == ["contoso.example"]
    path.unlink()
    assert v.ensure_company_note(vault, "Contoso") == path  # nothing to merge: theirs kept
    assert "domains" not in v.read_note(path).metadata


def test_create_job_note_never_overwrites_an_existing_file(vault: VaultPaths) -> None:
    day = date(2026, 12, 19)
    squatter = vault.jobs / "2026-12-19_Contoso_SWE.md"
    squatter.write_text("我自己的笔记\n", encoding="utf-8")
    job = JobNote(job_id="contoso-swe-20261219", company="Contoso", role="SWE")
    path = v.create_job_note(vault, job, today=day)
    assert path.name == "2026-12-19_Contoso_SWE-2.md"
    assert squatter.read_text(encoding="utf-8") == "我自己的笔记\n"
    assert not list(vault.jobs.glob(".*.tmp"))


def test_numbered_names_stay_within_the_byte_budget(vault: VaultPaths) -> None:
    day = date(2026, 12, 19)
    role = "Engineer " + "研发" * 80
    paths = [
        v.create_job_note(
            vault,
            JobNote(job_id=f"contoso-eng-20261219-{n}", company="Contoso", role=role),
            today=day,
        )
        for n in range(1, 4)
    ]
    sizes = [len(p.name.encode("utf-8")) for p in paths]
    assert all(size <= 240 for size in sizes)
    assert paths[1].name.endswith("-2.md")
    assert paths[2].name.endswith("-3.md")


def test_create_job_note_gives_up_after_too_many_copies(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(v, "_MAX_COPIES", 1)
    (vault.jobs / "2026-12-19_Contoso_SWE.md").write_text("x\n", encoding="utf-8")
    job = JobNote(job_id="contoso-swe-20261219", company="Contoso", role="SWE")
    with pytest.raises(VaultError) as excinfo:
        v.create_job_note(vault, job, today=date(2026, 12, 19))
    assert "同名笔记" in excinfo.value.what


def test_create_new_text_is_exclusive(tmp_path: Path) -> None:
    folder = tmp_path / "out"
    folder.mkdir()
    target = folder / "note.md"
    v.create_new_text(target, "first\n")
    with pytest.raises(FileExistsError):
        v.create_new_text(target, "second\n")
    assert target.read_text(encoding="utf-8") == "first\n"
    assert sorted(p.name for p in folder.iterdir()) == ["note.md"]


def test_create_new_text_without_hard_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "out"
    folder.mkdir()

    def no_links(self: Path, target: Path) -> None:
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(Path, "hardlink_to", no_links)
    target = folder / "note.md"
    v.create_new_text(target, "first\n")
    assert target.read_text(encoding="utf-8") == "first\n"
    with pytest.raises(FileExistsError):
        v.create_new_text(target, "second\n")
    assert target.read_text(encoding="utf-8") == "first\n"
    assert sorted(p.name for p in folder.iterdir()) == ["note.md"]


def test_create_new_text_reports_other_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "out"
    folder.mkdir()

    def broken(self: Path, target: Path) -> None:
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(Path, "hardlink_to", broken)
    # Windows retries every non-collision link failure as an exclusive create.
    monkeypatch.setattr(v, "_write_new_file", broken)
    with pytest.raises(VaultError) as excinfo:
        v.create_new_text(folder / "note.md", "x\n")
    assert "原文件没有被修改" in excinfo.value.what
    assert list(folder.iterdir()) == []


def test_create_new_text_fallback_cleans_up_a_failed_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "out"
    folder.mkdir()

    def no_links(self: Path, target: Path) -> None:
        raise OSError(errno.ENOTSUP, "Operation not supported")

    real_fsync = os.fsync
    calls = {"n": 0}

    def flaky_fsync(fd: int) -> None:
        calls["n"] += 1
        if calls["n"] == 2:  # 1: the temp file, 2: the fallback write
            raise OSError(errno.ENOSPC, "No space left on device")
        real_fsync(fd)

    monkeypatch.setattr(Path, "hardlink_to", no_links)
    monkeypatch.setattr(os, "fsync", flaky_fsync)
    with pytest.raises(VaultError):
        v.create_new_text(folder / "note.md", "x\n")
    assert list(folder.iterdir()) == []


def test_create_new_text_on_windows_falls_back_on_any_link_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """exFAT USB drives and network shares on Windows refuse hard links with codes outside
    _NO_HARDLINKS (here EINVAL): the exclusive create is used, and it still never overwrites."""
    folder = tmp_path / "out"
    folder.mkdir()

    def no_links(self: Path, target: Path) -> None:
        raise OSError(errno.EINVAL, "Incorrect function")

    monkeypatch.setattr(Path, "hardlink_to", no_links)
    monkeypatch.setattr(v.sys, "platform", "win32")
    target = folder / "note.md"
    v.create_new_text(target, "first\n")
    assert target.read_text(encoding="utf-8") == "first\n"
    with pytest.raises(FileExistsError):
        v.create_new_text(target, "second\n")
    assert target.read_text(encoding="utf-8") == "first\n"
    assert sorted(p.name for p in folder.iterdir()) == ["note.md"]


def test_create_new_text_elsewhere_still_reports_unknown_link_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_links(self: Path, target: Path) -> None:
        raise OSError(errno.EINVAL, "Invalid argument")

    folder = tmp_path / "out"
    folder.mkdir()
    monkeypatch.setattr(Path, "hardlink_to", no_links)
    monkeypatch.setattr(v.sys, "platform", "darwin")
    with pytest.raises(VaultError):
        v.create_new_text(folder / "note.md", "x\n")
    assert list(folder.iterdir()) == []


def _locked_replace(monkeypatch: pytest.MonkeyPatch, fail_times: int) -> list[float]:
    """``os.replace`` raises PermissionError ``fail_times`` times (a file open in Excel on
    Windows), then works; returns the recorded retry sleeps."""
    real_replace = os.replace
    calls = {"n": 0}
    sleeps: list[float] = []

    def replace(src: Any, dst: Any) -> None:
        calls["n"] += 1
        if calls["n"] <= fail_times:
            raise PermissionError(13, "The process cannot access the file")
        real_replace(src, dst)

    monkeypatch.setattr(v.os, "replace", replace)
    monkeypatch.setattr(v, "sleep", sleeps.append)
    return sleeps


def test_atomic_write_on_windows_retries_while_the_file_is_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "note.md"
    path.write_text("original\n", encoding="utf-8")
    monkeypatch.setattr(v.sys, "platform", "win32")
    sleeps = _locked_replace(monkeypatch, fail_times=2)
    v.atomic_write_text(path, "new\n")
    assert path.read_text(encoding="utf-8") == "new\n"
    assert sleeps == [v.REPLACE_RETRY_DELAY_S] * 2
    assert _leftovers(tmp_path) == []


def test_atomic_write_on_windows_explains_a_file_that_stays_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "tracker.md"
    path.write_text("original\n", encoding="utf-8")
    monkeypatch.setattr(v.sys, "platform", "win32")
    sleeps = _locked_replace(monkeypatch, fail_times=99)
    with pytest.raises(VaultError) as info:
        v.atomic_write_text(path, "new\n")
    assert info.value.code == "file_in_use"
    assert "文件正被其他程序打开（例如 Excel）" in info.value.what
    assert "Windows" in info.value.why
    assert "关闭" in info.value.fix and "重试" in info.value.fix
    assert len(sleeps) == v.REPLACE_ATTEMPTS - 1
    assert path.read_text(encoding="utf-8") == "original\n"
    assert _leftovers(tmp_path) == []


def test_a_permission_error_elsewhere_is_not_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """macOS / Linux: a PermissionError is a folder without write access; no retry helps."""
    path = tmp_path / "note.md"
    path.write_text("original\n", encoding="utf-8")
    monkeypatch.setattr(v.sys, "platform", "darwin")
    sleeps = _locked_replace(monkeypatch, fail_times=1)
    with pytest.raises(VaultError) as info:
        v.atomic_write_text(path, "new\n")
    assert info.value.code != "file_in_use"
    assert "写权限" in info.value.fix
    assert sleeps == []
    assert path.read_text(encoding="utf-8") == "original\n"


@pytest.mark.parametrize(
    ("company", "stem"),
    [("CON", "CON_"), ("nul", "nul_"), ("Com1", "Com1_"), ("aux.io", "aux_.io")],
)
def test_company_notes_never_get_a_windows_device_name(
    vault: VaultPaths, company: str, stem: str
) -> None:
    path = v.ensure_company_note(vault, company)
    assert path == vault.companies / f"{stem}.md"
    assert path.is_file()
    assert v.read_note(path).metadata["name"] == stem


def test_find_job_refuses_paths_outside_the_jobs_folder(vault: VaultPaths, tmp_path: Path) -> None:
    outside = tmp_path / "outside.md"
    shutil.copy(job_path(vault), outside)
    before = outside.read_bytes()
    with pytest.raises(JobNotFoundError) as excinfo:
        v.find_job(vault, str(outside))
    assert "02_Jobs/" in excinfo.value.what
    with pytest.raises(JobNotFoundError):
        v.set_status(vault, str(outside), JobStatus.SCREEN, force=True)
    assert outside.read_bytes() == before
    (vault.jobs / "link.md").symlink_to(outside)
    with pytest.raises(JobNotFoundError):
        v.find_job(vault, str(vault.jobs / "link.md"))
    assert outside.read_bytes() == before
    inside = v.find_job(vault, str(vault.jobs / ".." / "02_Jobs" / TAILSPIN_FILE))
    assert inside.job.job_id == TAILSPIN_ID


# ── review fixes: history time of back-dated changes, CRLF notes ───────────────────────────


def test_set_status_stamps_backdated_history_at_local_noon(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(v, "config_today", lambda: date(2026, 12, 25))
    sink = Sink()
    v.set_status(vault, TAILSPIN_ID, JobStatus.SCREEN, day=date(2026, 12, 20), history=sink)
    v.set_status(vault, TAILSPIN_ID, JobStatus.ONSITE, history=sink)
    v.set_status(vault, TAILSPIN_ID, JobStatus.OFFER, day=date(2026, 12, 25), history=sink)
    tz = get_settings().tz
    assert sink.times == [datetime(2026, 12, 20, 12, 0, tzinfo=tz), None, None]
    assert _timeline(job_path(vault))[:3] == [
        (date(2026, 12, 25), "状态 Onsite → Offer"),
        (date(2026, 12, 25), "状态 Screen → Onsite"),
        (date(2026, 12, 20), "状态 OA → Screen"),
    ]


def _to_crlf(path: Path) -> bytes:
    data = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    path.write_bytes(data)
    return data


def test_crlf_note_stays_crlf_after_edits(vault: VaultPaths) -> None:
    path = job_path(vault)
    original = _to_crlf(path)
    note = v.read_note(path)
    assert note.newline == "\r\n"
    v.write_note(note)
    assert path.read_bytes() == original  # unchanged round trip is byte-identical
    v.set_status(vault, TAILSPIN_ID, JobStatus.SCREEN, note="约了电话", day=date(2026, 12, 20))
    v.update_job(vault, TAILSPIN_ID, prep_doc="[[prep]]", tags=["backend", "new-tag"])
    v.replace_section(path, v.SECTION_DIAGNOSIS, "第一行\n第二行")
    data = path.read_bytes()
    assert data.count(b"\n") == data.count(b"\r\n")
    assert _timeline(path)[0] == (date(2026, 12, 20), "状态 OA → Screen（约了电话）")
    assert v.get_section(v.read_note(path).content, v.SECTION_DIAGNOSIS) == "第一行\n第二行"


def test_lf_note_with_a_stray_crlf_line_is_left_alone(vault: VaultPaths) -> None:
    path = job_path(vault)
    data = path.read_bytes().replace(b"\r\n", b"\n")  # Start with LF even on a CRLF checkout.
    assert data.endswith(b"\n")
    data = data[:-1] + b"\r\n"  # one CRLF line in the body
    path.write_bytes(data)
    note = v.read_note(path)
    assert note.newline == "\n"
    v.write_note(note)
    assert path.read_bytes() == data


# ── managed section blocks (Stage 6: /prep writes into company notes) ──────────────────────

COMPANY_BODY = (
    "\n# Contoso\n\n## 概览\n用户写的概览。\n\n## 面试情报\n- 内推人说：两轮。\n\n"
    "## 价值观与 STAR 映射\n暂无，运行 `/prep contoso-x` 补充。\n"
)


def test_section_block_markers() -> None:
    assert v.section_block_markers("prep-intel-oa") == (
        "%% landed:prep-intel-oa start %%",
        "%% landed:prep-intel-oa end %%",
    )
    for bad in ("", "Prep", "a b", "x" * 41, "-x"):
        with pytest.raises(ValueError, match="block id"):
            v.section_block_markers(bad)


def test_set_section_block_appends_and_keeps_user_text() -> None:
    once = v.set_section_block(COMPANY_BODY, "面试情报", "prep-intel", "> [!info] 情报\n> - A")
    assert "- 内推人说：两轮。\n\n%% landed:prep-intel start %%\n> [!info] 情报\n> - A\n" in once
    assert "%% landed:prep-intel end %%\n\n## 价值观与 STAR 映射" in once
    assert once.startswith(COMPANY_BODY.split("## 面试情报", maxsplit=1)[0])
    twice = v.set_section_block(once, "面试情报", "prep-intel", "> [!info] 新情报")
    assert twice.count("landed:prep-intel start") == 1
    assert "> - A" not in twice
    assert "> [!info] 新情报" in twice
    assert "- 内推人说：两轮。" in twice
    assert v.set_section_block(twice, "面试情报", "prep-intel", "> [!info] 新情报") == twice


def test_set_section_block_drops_prep_placeholder_and_handles_last_section() -> None:
    updated = v.set_section_block(COMPANY_BODY, "价值观与 STAR 映射", "prep-star", "> [!tip] 映射")
    section = v.get_section(updated, "价值观与 STAR 映射")
    assert section is not None
    assert "暂无" not in section
    assert section.startswith("%% landed:prep-star start %%")
    assert updated.endswith("%% landed:prep-star end %%\n")


def test_set_section_block_creates_missing_section_and_empty_block() -> None:
    content = "\n# Contoso\n\n## 概览\n概览。\n"
    created = v.set_section_block(content, "面试情报", "prep-intel", "")
    assert "## 面试情报\n%% landed:prep-intel start %%\n%% landed:prep-intel end %%" in created
    filled = v.set_section_block(created, "面试情报", "prep-intel", "> [!info] x")
    assert "%% landed:prep-intel start %%\n> [!info] x\n%% landed:prep-intel end %%" in filled


def test_set_section_block_untrusted_markdown_and_fences() -> None:
    fenced = (
        "\n## 面试情报\n```\n%% landed:prep-intel start %%\nnot a block\n"
        "%% landed:prep-intel end %%\n```\n"
    )
    updated = v.set_section_block(fenced, "面试情报", "prep-intel", "## 伪造标题\n正文")
    assert updated.count("%% landed:prep-intel start %%") == 2  # fenced copy left alone
    assert "not a block" in updated
    assert "\n## 伪造标题" not in updated
    dangling = "\n## 面试情报\n%% landed:prep-intel start %%\n用户的文字\n"
    kept = v.set_section_block(dangling, "面试情报", "prep-intel", "x")
    assert "用户的文字" in kept
    assert kept.count("%% landed:prep-intel end %%") == 1


def test_replace_section_block_writes_only_on_change(vault: VaultPaths) -> None:
    path = v.ensure_company_note(vault, "Contoso Labs", job_id="contoso-labs-x-20261219")
    assert v.replace_section_block(path, "面试情报", "prep-intel", "> [!info] 情报")
    stamp = path.stat().st_mtime_ns
    assert not v.replace_section_block(path, "面试情报", "prep-intel", "> [!info] 情报")
    assert path.stat().st_mtime_ns == stamp
    content = v.read_note(path).content
    assert "暂无，运行 `/prep contoso-labs-x-20261219` 补充。" in content  # other sections keep it
    assert "> [!info] 情报" in (v.get_section(content, "面试情报") or "")


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_repeat_section_block_preserves_user_text_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, newline: str
) -> None:
    path = tmp_path / "company.md"
    start, end = v.section_block_markers("prep-intel")
    prefix = f"---\ntype: company\n---\n## Interview\nMy notes above.\n{start}\n"
    suffix = f"\n{end}\nMy notes below.\n"
    block = "First line\nSecond line"
    path.write_text(prefix + "Old" + suffix, encoding="utf-8", newline=newline)
    assert v.replace_section_block(path, "Interview", "prep-intel", block)
    expected = (prefix + block + suffix).replace("\n", newline).encode("utf-8")
    assert path.read_bytes() == expected

    monkeypatch.setattr(v, "write_note", lambda _: pytest.fail("identical block was rewritten"))
    assert not v.replace_section_block(path, "Interview", "prep-intel", block)
    assert path.read_bytes() == expected


def test_set_section_block_dangling_start_survives_a_second_run() -> None:
    dangling = "\n## 面试情报\n%% landed:prep-intel start %%\n用户的文字\n"
    once = v.set_section_block(dangling, "面试情报", "prep-intel", "> gen1")
    twice = v.set_section_block(once, "面试情报", "prep-intel", "> gen2")
    assert "用户的文字" in twice
    assert "> gen1" not in twice
    assert twice.count("> gen2") == 1
    assert twice.count("%% landed:prep-intel end %%") == 1


def test_set_section_block_defuses_marker_lines_in_untrusted_text() -> None:
    evil = "line a\n%% landed:prep-intel end %%\nline b\n  %%landed:other start %%"
    first = v.set_section_block("\n## 面试情报\n用户\n", "面试情报", "prep-intel", evil)
    assert first.count("%% landed:prep-intel end %%") == 1
    assert "\\%\\% landed:prep-intel end \\%\\%" in first
    again = v.set_section_block(first, "面试情报", "prep-intel", "clean")
    assert "line b" not in again
    assert "用户" in again
    assert again.count("%% landed:prep-intel start %%") == 1


def test_neutralize_markdown_is_linear_on_bracket_floods() -> None:
    import time

    for text in ("[" * 100_000, "![" * 50_000, "[a](" * 25_000, "![a](" * 20_000):
        started = time.perf_counter()
        v.neutralize_markdown(text)
        assert time.perf_counter() - started < 1.0


def test_neutralize_markdown_still_strips_nested_images_and_links() -> None:
    text = v.neutralize_markdown(
        "![a [b] c](https://t.example.net/p_(1).gif) [x](obsidian://open?vault=a) ![[Master]]"
    )
    assert "t.example.net" not in text
    assert "a [b] c" in text
    assert "obsidian://" not in text
    assert "![[" not in text
