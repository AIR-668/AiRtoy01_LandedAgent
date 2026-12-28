"""Tests for the 📋 Kanban board generator (`landed_agent.board`)."""

from __future__ import annotations

import ast
import errno
import json
import os
import re
import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from landed_agent import board, vault_io
from landed_agent.config import VaultPaths
from landed_agent.errors import VaultError
from landed_agent.schemas import JobNote, JobRecord, JobStatus, Tier

TEMPLATE = Path(__file__).resolve().parents[1] / "vault_template"


@pytest.fixture
def vault(tmp_path: Path) -> VaultPaths:
    root = tmp_path / "vault"
    shutil.copytree(TEMPLATE, root)
    return VaultPaths.from_root(root)


def record(
    *,
    company: str = "Contoso",
    role: str = "Backend Engineer",
    status: JobStatus = JobStatus.APPLIED,
    tier: Tier = Tier.B,
    score: int | None = 80,
    deadline: date | None = None,
    stem: str = "2026-12-19_Contoso_Backend-Engineer",
) -> JobRecord:
    job = JobNote(
        job_id=re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-"),
        company=company,
        role=role,
        match_score=score,
        tier=tier,
        status=status,
        discovered_date=date(2026, 12, 19),
        next_deadline=deadline,
    )
    return JobRecord(path=Path(f"/v/02_Jobs/{stem}.md"), job=job)


def lanes(text: str) -> dict[str, list[str]]:
    """``{lane title: [card lines]}`` parsed like the plugin: a heading, then its list items."""
    found: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.split("%% kanban:settings", maxsplit=1)[0].splitlines():
        if line.startswith("## "):
            current = found.setdefault(line[3:], [])
        elif line.startswith("- [") and current is not None:
            current.append(line)
    return found


def settings_json(text: str) -> dict[str, object]:
    match = re.search(r"%% kanban:settings\n```\n(.*)\n```\n%%\n\Z", text)
    assert match, text[-200:]
    data: dict[str, object] = json.loads(match.group(1))
    return data


# ── format ─────────────────────────────────────────────────────────────────────────────────


def test_template_board_is_what_the_generator_writes(vault: VaultPaths) -> None:
    """The checked-in example board is generated output, not a hand-made file."""
    records, invalid = vault_io.scan_jobs(vault)
    assert invalid == []
    expected = (TEMPLATE / "00_Dashboard" / board.BOARD_FILE).read_text(encoding="utf-8")
    assert board.build_board(records) == expected


def test_board_follows_the_kanban_file_format(vault: VaultPaths) -> None:
    path = board.render_board(vault)
    assert path == vault.dashboard / "📋 投递进度看板.md"
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n\nkanban-plugin: board\n\n---\n\n")
    assert text.endswith("```\n%%\n") and not text.endswith("\n\n")
    found = lanes(text)
    assert list(found) == [
        "ℹ️ 只读看板",
        "🆕 Discovered · 已发现",
        "📄 Tailored · 已定制",
        "📤 Applied · 已投递",
        "💻 OA · 在线测评",
        "📞 Screen · 初面",
        "🤝 Onsite · 终面",
        "🛬 已获 Offer",
        "🚫 Rejected · 未通过",
        "🔇 Ghosted · 无回音",
    ]
    assert found["💻 OA · 在线测评"] == [
        "- [ ] [[2026-12-10_Tailspin-Payments_Senior-Backend-Engineer-Payments-Core|"
        "Tailspin Payments]]<br>Senior Backend Engineer…<br>匹配 90 · A @{2026-12-24}"
    ]
    assert found["🤝 Onsite · 终面"] == []
    # Rejected keeps no date (ended), Discovered without a deadline has none either.
    assert "@{" not in found["🚫 Rejected · 未通过"][0]
    assert "@{" not in found["🆕 Discovered · 已发现"][0]
    settings = settings_json(text)
    assert settings["kanban-plugin"] == "board"
    # One flag per lane: the explanation lane, then the nine statuses.
    assert settings["list-collapse"] == [False] * 8 + [True, True]
    assert len(settings["list-collapse"]) == len(found) == 10  # type: ignore[arg-type]
    assert settings["date-format"] == "YYYY-MM-DD" and settings["date-trigger"] == "@"
    assert text.split("## ", 1)[0] == "---\n\nkanban-plugin: board\n\n---\n\n"  # nothing outside


def test_info_lane_explains_that_dragging_changes_nothing() -> None:
    found = lanes(board.build_board([]))
    assert next(iter(found)) == board.INFO_LANE == "ℹ️ 只读看板"
    assert found[board.INFO_LANE] == [
        "- [ ] 拖动卡片不会修改岗位状态<br>改状态：`landed vault set-status <job_id> <状态>`"
        "<br>卡片和列在刷新时按岗位笔记重写，自己的内容请写进晨报的「我的笔记」"
    ]
    # It maps to no status: no lane title of a status equals it, and no status has no lane.
    assert board.INFO_LANE not in {board.lane_title(status) for status in JobStatus}
    assert [title for title in found if title != board.INFO_LANE] == [
        board.lane_title(status) for status in board.LANES
    ]


def test_misplaced_cards_are_put_back(vault: VaultPaths) -> None:
    """Dragging a card (the plugin re-saves the file) changes nothing: the next refresh restores
    every card to its status lane, the explanation lane included."""
    path = board.board_path(vault)
    board.refresh_board(vault)
    clean = path.read_text(encoding="utf-8")
    card = lanes(clean)["💻 OA · 在线测评"][0]
    info = lanes(clean)[board.INFO_LANE][0]
    moved = clean.replace(card + "\n", "").replace(info + "\n", "")
    moved = moved.replace("## 🛬 已获 Offer\n", f"## 🛬 已获 Offer\n\n{card}\n{info}\n")
    path.write_text(moved, encoding="utf-8")
    assert lanes(moved)["🛬 已获 Offer"] == [card, info]
    result = board.refresh_board(vault)
    assert result.changed is True and result.backup_path is None  # moving a card is not work
    assert path.read_text(encoding="utf-8") == clean


def test_hand_written_lines_are_backed_up_before_a_refresh(vault: VaultPaths) -> None:
    """A card or lane typed by hand is copied away first; the new board is exactly what the
    generator writes. Kanban's own settings block (a lane collapsed) is not hand-written."""
    path = board.board_path(vault)
    board.refresh_board(vault)
    clean = path.read_text(encoding="utf-8")
    edited = clean.replace(
        "## 📄 Tailored · 已定制\n", "## 📄 Tailored · 已定制\n\n- [ ] 给 Woodgrove 写感谢信\n", 1
    )
    mine = "## 我的列\n\n- [ ] 周末整理\n\n"
    edited = edited.replace("%% kanban:settings", mine + "%% kanban:settings")
    path.write_text(edited, encoding="utf-8")
    assert board.foreign_lines(edited, clean) == [
        "- [ ] 给 Woodgrove 写感谢信",
        "## 我的列",
        "- [ ] 周末整理",
    ]
    result = board.refresh_board(vault)
    backup = result.backup_path
    assert backup is not None and backup.parent == vault.state_dir / board.BACKUP_DIR
    assert re.fullmatch(r"📋 投递进度看板\.\d{8}-\d{6}\.md", backup.name)
    assert backup.read_text(encoding="utf-8") == edited
    assert path.read_text(encoding="utf-8") == clean
    assert not board.foreign_lines(clean, clean)
    assert board.refresh_board(vault).backup_path is None  # an unchanged board is left alone


def test_collapsing_a_lane_is_not_backed_up(vault: VaultPaths) -> None:
    """Kanban rewrites its settings block when a lane is folded: no backup, no ⚠️ every day."""
    path = board.board_path(vault)
    board.refresh_board(vault)
    clean = path.read_text(encoding="utf-8")
    collapsed = clean.replace('"list-collapse":[false,', '"list-collapse":[true,', 1)
    collapsed = collapsed.replace('"hide-card-count":false', '"hide-card-count":true')
    assert collapsed != clean and board.foreign_lines(collapsed, clean) == []
    path.write_text(collapsed, encoding="utf-8")
    result = board.refresh_board(vault)
    assert result.changed is True and result.backup_path is None
    assert path.read_text(encoding="utf-8") == clean
    # A card typed below the settings block still counts.
    assert board.foreign_lines(clean + "\n- [ ] 我的卡片\n", clean) == ["- [ ] 我的卡片"]


def test_text_typed_into_a_generated_card_is_not_backed_up(vault: VaultPaths) -> None:
    """The documented trade-off: a generated card's role line accepts any text."""
    path = board.board_path(vault)
    board.refresh_board(vault)
    clean = path.read_text(encoding="utf-8")
    card = lanes(clean)["💻 OA · 在线测评"][0]
    edited = clean.replace(card, card.replace("Senior Backend Engineer…", "我改过的岗位名"))
    assert edited != clean and board.foreign_lines(edited, clean) == []


def test_backup_is_stamped_with_the_configured_clock(vault: VaultPaths) -> None:
    """The backup name uses LANDED_TIMEZONE (as the briefing's), not the machine clock."""
    path = board.board_path(vault)
    path.write_text(path.read_text(encoding="utf-8") + "\n- [ ] 我的卡片\n", encoding="utf-8")
    moment = datetime(2026, 12, 19, 8, 2, 0, tzinfo=timezone(timedelta(hours=-8)))
    backup = board.refresh_board(vault, now=moment).backup_path
    assert backup is not None and backup.name == "📋 投递进度看板.20261219-080200.md"


def test_backup_without_a_clock_uses_landed_timezone(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[object] = []
    real = board.datetime

    class Clock(real):  # type: ignore[misc, valid-type]
        @classmethod
        def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
            seen.append(tz)
            return real(2026, 12, 19, 8, 2, 0)

    monkeypatch.setattr(board, "datetime", Clock)
    path = board.board_path(vault)
    path.write_text(path.read_text(encoding="utf-8") + "\n- [ ] 我的卡片\n", encoding="utf-8")
    backup = board.refresh_board(vault).backup_path
    assert backup is not None and backup.name.endswith(".20261219-080200.md")
    assert seen and all(str(tz) == board.get_settings().landed_timezone for tz in seen)


def test_offer_keeps_its_reply_deadline() -> None:
    """Only Rejected / Ghosted drop the date: an Offer reply deadline stays on the card."""
    day = date(2026, 12, 23)
    offer = board.card_line(record(status=JobStatus.OFFER, deadline=day))
    assert offer.endswith("<br>匹配 80 · B @{2026-12-23}")
    for ended in (JobStatus.REJECTED, JobStatus.GHOSTED):
        assert "@{" not in board.card_line(record(status=ended, deadline=day))


def test_lane_title_uses_full_display() -> None:
    assert board.lane_title(JobStatus.APPLIED) == "📤 Applied · 已投递"
    assert board.lane_title(JobStatus.OFFER) == "🛬 已获 Offer"
    assert not re.search(r"\(\d+\)$", board.lane_title(JobStatus.GHOSTED))  # no WIP limit


def test_cards_sort_by_deadline_then_score() -> None:
    cards = [
        record(stem="2026-12-19_A_Late", score=99, deadline=date(2026, 12, 30)),
        record(stem="2026-12-19_B_None", score=95),
        record(stem="2026-12-19_C_Soon", score=50, deadline=date(2026, 12, 20)),
        record(stem="2026-12-19_D_None", score=97),
        record(stem="2026-12-19_E_Noscore", score=None),
    ]
    applied = lanes(board.build_board(cards))["📤 Applied · 已投递"]
    order = [re.search(r"\[\[([^|]+)\|", card).group(1) for card in applied]  # type: ignore[union-attr]
    assert order == [
        "2026-12-19_C_Soon",
        "2026-12-19_A_Late",
        "2026-12-19_D_None",
        "2026-12-19_B_None",
        "2026-12-19_E_Noscore",
    ]
    assert applied[-1].endswith("<br>Backend Engineer<br>匹配 — · B")


def test_skip_jobs_stay_off_the_board(vault: VaultPaths) -> None:
    path = next(vault.jobs.glob("2026-12-11_Globex*.md"))
    note = vault_io.read_note(path)
    note.metadata["tier"] = "Skip"
    vault_io.write_note(note)
    result = board.refresh_board(vault)
    assert result.cards == 5 and result.hidden_skip == 1
    assert result.by_status["Applied"] == 0
    assert "Globex" not in result.path.read_text(encoding="utf-8")


def test_templates_and_invalid_notes_are_left_out(vault: VaultPaths) -> None:
    broken = next(vault.jobs.glob("2026-12-10_Tailspin*.md"))
    broken.write_text("---\nstatus: [\n---\n", encoding="utf-8")
    result = board.refresh_board(vault)
    assert result.invalid == [broken]
    text = result.path.read_text(encoding="utf-8")
    assert "Tailspin" not in text and "_Job_Template" not in text
    assert result.cards == 5


def test_role_truncation_at_word_boundary() -> None:
    long_role = "Principal Distributed Systems Engineer, Storage Infrastructure"
    card = board.card_line(record(role=long_role))
    link, role, meta = card.split("<br>")
    assert link.endswith("|Contoso]]") and meta == "匹配 80 · B"
    assert role == "Principal Distributed Systems…"
    assert len(role) <= board.ROLE_MAX
    cjk = board.card_line(
        record(role="高级后端开发工程师支付核心平台方向资深技术专家岗位招聘需求说明附加")
    )
    shown = cjk.split("<br>")[1]
    assert len(shown) == board.ROLE_MAX and shown.endswith("…")
    assert board.card_line(record(role="SWE")).endswith("|Contoso]]<br>SWE<br>匹配 80 · B")


# ── untrusted text ─────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "hostile",
    [
        "Evil]] [[Secrets|x",
        "Role | with ^block #tag",
        "Role `= this.file.name` `$= dv.pages()`",
        "Role {{date}} @{2026-01-01} @[[Daily]] @@{10:00}",
        "Role 📅 2026-01-01 ⏫ 🔁 every day ✅ 2026-01-02",
        "Role <%tp.file.title%> %%hidden%% <b>Bold</b><br>x",
        "Role obsidian://open?vault=x ftp://example.com/file key:: value ~~~",
        "Role\n## 时间线\n- [ ] injected task",
        "Role \u200bzero\u202ewidth",
    ],
)
def test_hostile_text_cannot_break_the_card(hostile: str) -> None:
    card = board.card_line(record(company=f"Acme {hostile}", role=hostile))
    assert "\n" not in card
    head, role, tail = card.split("<br>")  # exactly three lines: no hostile <br>
    assert head.count("[[") == 1 and head.count("]]") == 1 and head.endswith("]]")
    assert head.count("|") == 1  # only the alias separator
    assert tail == "匹配 80 · B"
    alias = head.split("|", 1)[1][:-2]
    for text in (alias, role):
        for bad in ("#", "^", "`", "{", "}", "<", ">", "%", "$", "[", "]", "|", "📅", "⏫", "✅"):
            assert bad not in text, (bad, text)
        assert "::" not in text and "~~~" not in text and "🔁" not in text
        assert "obsidian://" not in text and "ftp://" not in text
        assert "\u200b" not in text and "\u202e" not in text


def test_risky_file_names_get_an_encoded_markdown_link() -> None:
    stem = "2026-12-19_Acme_Staff-`=-this.file.name`-%%x%%-{{t}}"
    card = board.card_line(record(stem=stem, company="Acme", role="Staff"))
    assert card == (
        "- [ ] [Acme](02_Jobs/2026-12-19_Acme_Staff-%60%3D-this.file.name%60-%25%25x%25%25-"
        "%7B%7Bt%7D%7D)<br>Staff<br>匹配 80 · B"
    )
    assert "`" not in card and "[[" not in card
    control = board.note_link(Path("/v/02_Jobs/2026-12-19_Acme\x07Bell.md"), "Acme")
    assert control == "[Acme](02_Jobs/2026-12-19_Acme%07Bell)"
    plain = board.note_link(Path("/v/02_Jobs/2026-12-19_Acme_Staff.md"), "Acme", table=True)
    assert plain == "[[2026-12-19_Acme_Staff\\|Acme]]"


def test_plain_label_and_paths(vault: VaultPaths) -> None:
    """Plain text for notifications / the terminal: one line, no Markdown escapes."""
    assert board.plain_label("C# ~~~ [x]\n\u200bnext") == "C# ~~~ [x] next"
    assert board.plain_label("Staff Engineer, Platform", limit=12) == "Staff…"
    inside = vault.dashboard / board.BOARD_FILE
    assert board.vault_rel(inside, vault) == "00_Dashboard/📋 投递进度看板.md"
    assert board.display_path(inside, vault) == "vault/00_Dashboard/📋 投递进度看板.md"
    outside = Path("/elsewhere/x.md")
    assert board.vault_rel(outside, vault) == board.display_path(outside, vault) == str(outside)


def test_safe_label_keeps_text_readable() -> None:
    assert board.safe_label("C# / C++ Engineer [Remote]") == "C＃ / C++ Engineer (Remote)"
    assert board.safe_label("a  b\tc") == "a b c"
    assert board.safe_label("Staff Engineer, Platform", limit=12) == "Staff…"
    assert board.safe_label("x" * 5, limit=1) == "…"


# ── files ──────────────────────────────────────────────────────────────────────────────────


def test_unchanged_board_is_not_rewritten(vault: VaultPaths) -> None:
    first = board.refresh_board(vault)
    stamp = first.path.stat().st_mtime_ns
    second = board.refresh_board(vault)
    assert second.changed is False and second.path.stat().st_mtime_ns == stamp


def test_job_notes_are_never_touched(vault: VaultPaths) -> None:
    before = {p.name: p.read_bytes() for p in vault.jobs.glob("*.md")}
    board.refresh_board(vault)
    assert {p.name: p.read_bytes() for p in vault.jobs.glob("*.md")} == before


def test_board_that_is_not_utf8_is_left_untouched(vault: VaultPaths) -> None:
    """An invalid byte: one what / why / fix error, no backup, the file as it was."""
    path = board.board_path(vault)
    path.write_bytes(b"\xff\xfe broken")
    with pytest.raises(VaultError) as caught:
        board.refresh_board(vault)
    err = caught.value
    assert err.what == "读不了投递进度看板：`00_Dashboard/📋 投递进度看板.md`"
    assert err.why and "UTF-8" in err.why and err.fix and "landed vault board" in err.fix
    assert path.read_bytes() == b"\xff\xfe broken"
    assert not (vault.state_dir / board.BACKUP_DIR).exists()
    warning = board.try_refresh_board(vault).warning
    assert warning == f"看板没有刷新：{err.what}"


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="needs POSIX permissions")
def test_board_without_read_permission_is_left_untouched(vault: VaultPaths) -> None:
    path = board.board_path(vault)
    before = path.read_bytes()
    path.chmod(0)
    try:
        with pytest.raises(VaultError) as caught:
            board.refresh_board(vault)
        assert caught.value.what.startswith("读不了投递进度看板：`")
        assert caught.value.why and "PermissionError" in caught.value.why
    finally:
        path.chmod(0o644)
    assert path.read_bytes() == before
    assert not (vault.state_dir / board.BACKUP_DIR).exists()


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_symlinked_board_is_refused(vault: VaultPaths, tmp_path: Path) -> None:
    """Never read through, back up or replace a link: the target stays out of the vault."""
    secret = tmp_path / "elsewhere.md"
    secret.write_text("## 别处的文件\n\n- [ ] 不该被复制\n", encoding="utf-8")
    path = board.board_path(vault)
    path.unlink()
    path.symlink_to(secret)
    with pytest.raises(VaultError) as caught:
        board.refresh_board(vault)
    assert caught.value.what == "投递进度看板是一个符号链接：`00_Dashboard/📋 投递进度看板.md`"
    assert caught.value.fix and "landed vault board" in caught.value.fix
    assert path.is_symlink() and path.resolve() == secret.resolve()
    assert secret.read_text(encoding="utf-8").startswith("## 别处的文件")
    assert not (vault.state_dir / board.BACKUP_DIR).exists()
    assert board.try_refresh_board(vault).warning == f"看板没有刷新：{caught.value.what}"


def test_board_swapped_for_a_link_after_the_check_is_refused(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The read itself does not follow links (O_NOFOLLOW): ELOOP becomes the same error."""

    def eloop(*_args: object, **_kwargs: object) -> int:
        raise OSError(errno.ELOOP, "Too many levels of symbolic links")

    monkeypatch.setattr(board.os, "open", eloop)
    with pytest.raises(VaultError) as caught:
        board.refresh_board(vault)
    assert caught.value.why and "符号链接" in caught.value.why


def test_error_paths_stay_in_backticks() -> None:
    """Every value put into a board or briefing error's ``what`` is a path in backticks."""
    checked = 0
    for module in ("board", "briefing"):
        source = (Path(board.__file__).parent / f"{module}.py").read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                continue
            if not node.func.id.endswith("Error") or not node.args:
                continue
            what = node.args[0]
            if not isinstance(what, ast.JoinedStr):
                continue
            parts = what.values
            for index, part in enumerate(parts):
                if isinstance(part, ast.FormattedValue):
                    checked += 1
                    before, after = (
                        parts[index - 1] if index else None,
                        parts[index + 1 : index + 2],
                    )
                    assert isinstance(before, ast.Constant) and str(before.value).endswith("`")
                    assert after and isinstance(after[0], ast.Constant)
                    assert str(after[0].value).startswith("`"), f"{module}.py:{node.lineno}"
    assert checked
    # briefing's missing-vault error is vault_io's (the same wording doctor shows).
    assert vault_io.vault_missing_what("/x y/z") == "vault 目录不存在：`/x y/z`"
    root = Path("/x")
    assert vault_io.missing_vault_error(VaultPaths.from_root(root)).what.endswith(f"`{root}`")


def test_missing_vault_raises(tmp_path: Path) -> None:
    with pytest.raises(VaultError):
        board.refresh_board(VaultPaths.from_root(tmp_path / "nowhere"))


def test_try_refresh_board_reports_instead_of_raising(
    vault: VaultPaths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert board.try_refresh_board(vault) == board.BoardRefresh()
    warning = board.try_refresh_board(VaultPaths.from_root(tmp_path / "nowhere")).warning
    assert warning is not None and warning.startswith("看板没有刷新：")

    def disk_full(_path: Path, _text: str) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(vault_io, "atomic_write_text", disk_full)
    board.board_path(vault).unlink()
    assert board.try_refresh_board(vault).warning == "看板没有刷新：OSError"


def test_try_refresh_board_returns_the_backup(vault: VaultPaths) -> None:
    path = board.board_path(vault)
    path.write_text(path.read_text(encoding="utf-8") + "\n- [ ] 我的卡片\n", encoding="utf-8")
    refresh = board.try_refresh_board(vault)
    assert refresh.warning is None and refresh.backup_path is not None
    assert "- [ ] 我的卡片" in refresh.backup_path.read_text(encoding="utf-8")
