"""Tests for landed_agent.ui (tokens, theme, glyph fallback, output helpers)."""

from __future__ import annotations

import io
import json
from dataclasses import FrozenInstanceError
from datetime import date, datetime
from enum import Enum
from pathlib import Path

import pytest
import typer
from pydantic import BaseModel, SecretStr
from rich.style import Style

from landed_agent import ui
from landed_agent.errors import BudgetExceededError, LandedError
from landed_agent.schemas import JobStatus, Tier


@pytest.fixture(autouse=True)
def _wide(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLUMNS", "200")


# ── tokens ───────────────────────────────────────────────────────────────────────────────────


def test_token_tables_cover_every_enum_value() -> None:
    assert list(ui.STATUS_TOKENS) == [s.value for s in JobStatus]
    assert list(ui.TIER_TOKENS) == [t.value for t in Tier]
    assert list(ui.LEVEL_TOKENS) == ["success", "info", "warning", "error"]
    assert all(type(k) is str for k in ui.STATUS_TOKENS)


def test_token_values_follow_design_system() -> None:
    oa = ui.STATUS_TOKENS["OA"]
    assert (oa.label_zh, oa.emoji, oa.glyph, oa.ascii_glyph) == ("在线测评", "💻", "#", "#")
    assert (oa.light_fg, oa.light_bg, oa.dark_fg, oa.dark_bg) == (
        "#0B6E80",
        "#E2F4F7",
        "#6DD3E3",
        "#0E3640",
    )
    assert (oa.excel_fill, oa.excel_font) == ("E2F4F7", "0B6E80")
    assert oa.rich_style == "ld.status.oa"
    assert ui.TIER_TOKENS["B"].label_zh == "常规投递"
    assert ui.TIER_TOKENS["Skip"].excel_fill is None
    assert ui.TIER_TOKENS["Skip"].emoji == "⏭️"  # VS16 kept (DESIGN_SYSTEM §6.2)
    assert ui.LEVEL_TOKENS["warning"].emoji == "⚠️"
    assert ui.STATUS_TOKENS["Offer"].full_label == "🛬 已获 Offer Offer"
    assert ui.TIER_TOKENS["A"].full_label == "🥇 必投精改 A"
    with pytest.raises(FrozenInstanceError):
        oa.key = "x"  # type: ignore[misc]


def test_ascii_glyphs_are_ascii() -> None:
    for table in (ui.STATUS_TOKENS, ui.TIER_TOKENS, ui.LEVEL_TOKENS):
        for token in table.values():
            assert token.ascii_glyph.isascii()


# ── theme ────────────────────────────────────────────────────────────────────────────────────


def test_build_theme_styles() -> None:
    dark = ui.build_theme("dark").styles
    light = ui.build_theme("light").styles
    assert dark["ld.status.oa"] == Style.parse("bold #6DD3E3")
    assert light["ld.status.oa"] == Style.parse("bold #0B6E80")
    assert dark["ld.tier.a"] == Style.parse("bold #FFFFFF on #2B64A3")
    assert light["ld.tier.c"] == Style.parse("#4B5563")  # PLAIN: not bold
    assert light["ld.status.oa.badge"] == Style.parse("#0B6E80 on #E2F4F7")
    assert light["bar.complete"] == Style.parse("#1F5A99")
    assert "ld.level.error.badge" in ui.ANSI_THEME.styles
    for token in (*ui.STATUS_TOKENS.values(), *ui.TIER_TOKENS.values()):
        assert token.rich_style in dark
        assert token.rich_style in ui.ANSI_THEME.styles


@pytest.mark.parametrize(
    ("landed_theme", "colorfgbg", "expected"),
    [
        (None, None, "ansi"),
        (None, "15;0", "dark"),
        (None, "0;8", "dark"),
        (None, "0;15", "light"),
        (None, "garbage", "ansi"),
        ("light", "15;0", "light"),
        ("NONE", None, "none"),
        ("auto", "15;0", "dark"),
    ],
)
def test_detect_theme_mode(
    monkeypatch: pytest.MonkeyPatch,
    landed_theme: str | None,
    colorfgbg: str | None,
    expected: str,
) -> None:
    if landed_theme is not None:
        monkeypatch.setenv("LANDED_THEME", landed_theme)
    if colorfgbg is not None:
        monkeypatch.setenv("COLORFGBG", colorfgbg)
    assert ui.detect_theme_mode() == expected


def test_get_console_disables_color(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    assert ui.get_console().color_system is None
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("LANDED_THEME", "none")
    assert ui.get_console(stderr=True).color_system is None


# ── glyphs ───────────────────────────────────────────────────────────────────────────────────


def test_glyph_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    rejected = ui.STATUS_TOKENS["Rejected"]
    assert ui.use_ascii(io.TextIOWrapper(io.BytesIO(), encoding="utf-8")) is False
    assert ui.use_ascii(io.TextIOWrapper(io.BytesIO(), encoding="latin-1")) is True
    monkeypatch.setenv("LANDED_ASCII", "1")
    assert ui.glyph(rejected) == "-"
    assert str(ui.status_text("Rejected")) == "- Rejected"
    assert str(ui.tier_text("A")) == "[A]"
    monkeypatch.delenv("LANDED_ASCII")
    assert ui.glyph(rejected) == "×"


class _TTY(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_status_and_tier_text(monkeypatch: pytest.MonkeyPatch) -> None:
    oa = ui.status_text("OA")
    assert str(oa) == "# OA"
    assert all(span.style == "ld.status.oa" for span in oa.spans)
    assert str(ui.status_text("onsite")) == "◉ Onsite"
    assert str(ui.status_text("Mystery")) == "? Mystery"
    assert str(ui.tier_text("A")) == "[A]"  # not a TTY (pytest captures stdout): no badge
    monkeypatch.setattr("sys.stdout", _TTY())
    assert str(ui.tier_text("A")) == " A "  # a styled terminal: the solid badge
    monkeypatch.setenv("NO_COLOR", "1")
    assert str(ui.tier_text("A")) == "[A]"
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("LANDED_THEME", "none")
    assert str(ui.tier_text("A")) == "[A]"
    assert str(ui.tier_text("B")) == "[B]"
    assert str(ui.tier_text("skip")) == "[-]"
    assert str(ui.tier_text("Z")) == "[Z]"


# ── messages ─────────────────────────────────────────────────────────────────────────────────


def test_print_success_info_warning(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    ui.print_success("简历已生成", where=str(tmp_path))
    ui.print_success("没有路径")
    ui.print_info("提示一下")
    ui.print_warning("注意 [[Northwind]] 这条", fix="运行 `landed doctor`")
    ui.print_warning("没有修复")
    out = capsys.readouterr().out
    assert "✓ 简历已生成" in out
    assert str(tmp_path) in out
    assert "i 提示一下" in out
    assert "! 注意 [[Northwind]] 这条" in out  # user data is never parsed as markup
    assert "修复：运行 `landed doctor`" in out


def test_print_error_layout(capsys: pytest.CaptureFixture[str]) -> None:
    err = BudgetExceededError("今天已花费 $2.04。", why="预算护栏。", fix="明天自动恢复。")
    ui.print_error(err)
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert lines[0].strip() == "✗ 今日 LLM 预算不足，请求未发送"
    assert "发生了什么" in lines[1]
    assert "今天已花费 $2.04。" in lines[1]
    assert "为什么" in lines[2]
    assert "下一步" in lines[3]
    assert "明天自动恢复。" in lines[3]
    assert "Traceback" not in captured.err
    assert "budget_exceeded" not in captured.err


def test_print_error_omits_empty_parts_and_verbose_adds_traceback(
    capsys: pytest.CaptureFixture[str],
) -> None:
    try:
        raise LandedError("只有这一句", details={"k": "v"})
    except LandedError as err:
        ui.print_error(err, verbose=True)
    text = capsys.readouterr().err
    assert "发生了什么" in text
    assert "为什么" not in text
    assert "下一步" not in text
    assert "code: landed_error" in text
    assert 'details: {"k": "v"}' in text
    assert "Traceback (most recent call last)" in text


def test_print_error_verbose_shows_cause_traceback_redacted(
    capsys: pytest.CaptureFixture[str],
) -> None:
    secret = "sk-" + "A1b2" * 8
    try:
        raise ValueError(f"bad key {secret}")
    except ValueError as exc:
        wrapped = LandedError("包装")
        wrapped.__cause__ = exc
    ui.print_error(wrapped, verbose=True)
    text = capsys.readouterr().err
    assert "ValueError: bad key <secret>" in text
    assert secret not in text


def test_misc_helpers() -> None:
    assert ui.usd(1.234) == "$1.23"
    assert ui.usd(0.004) == "<$0.01"
    assert ui.usd(0) == "$0.00"
    assert ui.usd(1234.5) == "$1,234.50"
    assert ui.styled_value("(not set)").style == "ld.muted"
    assert ui.styled_value("x").style == ""
    assert str(ui.exists_mark(True)) == "✓"
    assert str(ui.exists_mark(False)) == "✗"
    assert ui.make_table("t").title == "t"


def test_app_context() -> None:
    from landed_agent.cli import app

    ctx = typer.Context(typer.main.get_command(app))
    assert ui.app_context(ctx) == ui.AppContext()
    ctx.obj = ui.AppContext(json=True, verbose=True)
    assert ui.app_context(ctx).json is True


# ── emit ─────────────────────────────────────────────────────────────────────────────────────


class _Color(Enum):
    RED = "red"


class _Model(BaseModel):
    when: date


def test_emit_json_is_one_plain_document(capsys: pytest.CaptureFixture[str]) -> None:
    ui.emit(
        {
            "day": date(2026, 12, 19),
            "at": datetime(2026, 12, 19, 8, 2),
            "path": Path("/tmp/x"),
            "color": _Color.RED,
            "secret": SecretStr("hidden-value"),
            "model": _Model(when=date(2026, 1, 2)),
            "tags": {"a"},
            "other": object,
            "label": "上岸 [bold]",
        },
        json_mode=True,
        human=lambda: pytest.fail("human renderer must not run in JSON mode"),
    )
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    data = json.loads(out)
    assert next(iter(data)) == "ok"
    assert data["ok"] is True
    assert data["day"] == "2026-12-19"
    assert data["at"] == "2026-12-19T08:02:00"
    assert data["path"] == "/tmp/x"
    assert data["color"] == "red"
    assert data["secret"] == "(set)"
    assert data["model"] == {"when": "2026-01-02"}
    assert data["tags"] == ["a"]
    assert data["label"] == "上岸 [bold]"
    assert "\x1b[" not in out
    assert "上岸" in out  # ensure_ascii=False


def test_emit_keeps_explicit_ok(capsys: pytest.CaptureFixture[str]) -> None:
    ui.emit({"ok": False, "n": 1}, json_mode=True)
    assert json.loads(capsys.readouterr().out) == {"ok": False, "n": 1}


def test_emit_human(capsys: pytest.CaptureFixture[str]) -> None:
    called: list[bool] = []
    ui.emit({"a": 1}, json_mode=False, human=lambda: called.append(True))
    assert called == [True]
    ui.emit({"name": "value", "nested": {"k": 1}}, json_mode=False)
    out = capsys.readouterr().out
    assert "name" in out
    assert "value" in out
    assert '{"k": 1}' in out


def test_emit_human_does_not_parse_markup(capsys: pytest.CaptureFixture[str]) -> None:
    ui.emit({"[bold]key[/bold]": "/srv/[old]/vault"}, json_mode=False)
    out = capsys.readouterr().out
    assert "[bold]key[/bold]" in out
    assert "/srv/[old]/vault" in out


def test_emit_error(capsys: pytest.CaptureFixture[str]) -> None:
    err = LandedError("坏了", fix="修好")
    ui.emit_error(err, json_mode=True)
    out = capsys.readouterr().out
    assert json.loads(out) == {"ok": False, "error": err.to_dict()}
    ui.emit_error(err, json_mode=False)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "坏了" in captured.err
