"""Tests for landed_agent.ui (tokens, theme, glyph fallback, output helpers)."""

from __future__ import annotations

import io
import json
from dataclasses import FrozenInstanceError
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any

import pytest
import typer
from pydantic import BaseModel, SecretStr
from rich.cells import cell_len
from rich.console import Console
from rich.style import Style
from rich.text import Text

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
    # The English is not repeated when the Chinese label already holds it.
    assert ui.STATUS_TOKENS["Offer"].full_label == "🛬 已获 Offer"
    assert ui.STATUS_TOKENS["Applied"].full_label == "📤 已投递 Applied"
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
    monkeypatch.delenv("NO_COLOR", raising=False)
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
    path = Path("/tmp/x")
    ui.emit(
        {
            "day": date(2026, 12, 19),
            "at": datetime(2026, 12, 19, 8, 2),
            "path": path,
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
    assert data["path"] == str(path)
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


# ── untrusted text ───────────────────────────────────────────────────────────────────────────

ESC = "\x1b"
#: DEL, C1 and the bidi controls: what json.dumps(ensure_ascii=False) would leave raw.
RAW_IN_JSON = "\x7f\x80\x9b\x9f\u061c\u200e\u200f\u202a\u202e\u2066\u2069"


def test_escape_controls_writes_control_characters_out() -> None:
    assert (
        ui.escape_controls(f"a{ESC}[2J\x00\t\x7f\x9b\u202eb")
        == "a\\x1b[2J\\x00\\x09\\x7f\\x9b\\u202eb"
    )
    assert ui.escape_controls("一\n二") == "一\\x0a二"
    assert ui.escape_controls(f"一\n二{ESC}", keep_newlines=True) == "一\n二\\x1b"
    plain = "中文 <岗位文件> 2026–12–19「A」… [red]x[/red] \\x1b"
    assert ui.escape_controls(plain) == plain  # printable text (and a written-out ESC) unchanged


def test_print_error_escapes_every_part_and_keeps_markup_literal(
    capsys: pytest.CaptureFixture[str],
) -> None:
    try:
        raise LandedError(
            f"找不到 `x{ESC}[2Jy`。",
            why=f"第一行\n第二行 \u202e[red]{ESC}]8;;http://x\a",
            fix="运行 \x9b31m",
            details={"value": f"x{ESC}\u202e\x9b"},
            title=f"出错{ESC}[31m",
        )
    except LandedError as err:
        ui.print_error(err, verbose=True)
    text = capsys.readouterr().err
    assert not any(char in text for char in (ESC, "\a", "\x9b", "\u202e"))
    assert "`x\\x1b[2Jy`" in text and "出错\\x1b[31m" in text
    assert "第二行 \\u202e[red]\\x1b]8;;http://x\\x07" in text  # [red] printed as typed
    lines = text.splitlines()
    assert any(line.strip().endswith("第一行") for line in lines)  # \n still starts a line
    assert 'details: {"value": "x\\u001b\\u202e\\u009b"}' in text


def test_warning_success_info_and_tables_escape_too(
    capsys: pytest.CaptureFixture[str],
) -> None:
    ui.print_warning(f"注意 {ESC}[2J", fix=f"运行 \u202e{ESC}")
    ui.print_success(f"已写入 {ESC}c", where=f"/tmp/a{ESC}b")
    ui.print_info("提示 \x9b")
    ui.emit({f"k{ESC}": f"v{ESC}", "n": [f"\u202e{ESC}"]}, json_mode=False)
    out = capsys.readouterr().out
    assert not any(char in out for char in (ESC, "\x9b", "\u202e"))
    assert "注意 \\x1b[2J" in out and "已写入 \\x1bc" in out and "/tmp/a\\x1bb" in out


def test_json_output_writes_c1_and_bidi_as_unicode_escapes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    value = f"上岸{RAW_IN_JSON}{ESC}结束"
    ui.emit({"value": value, "nested": {"list": [value]}}, json_mode=True)
    out = capsys.readouterr().out
    assert not any(char in out for char in RAW_IN_JSON + ESC)
    assert "上岸" in out and "结束" in out  # Chinese stays readable
    assert "\\u202e" in out and "\\u009b" in out and "\\u001b" in out
    data = json.loads(out)
    assert data["value"] == value and data["nested"]["list"] == [value]  # the value as it was
    ui.emit_error(LandedError("坏了", details={"value": value}), json_mode=True)
    error = capsys.readouterr().out
    assert not any(char in error for char in RAW_IN_JSON + ESC)
    assert json.loads(error)["error"]["details"]["value"] == value


# ── wrapping ─────────────────────────────────────────────────────────────────────────────────


def _plain(text: str | Text, width: int) -> list[str]:
    return [line.plain for line in ui.wrap_text(text, width)]


def test_wrap_text_breaks_cjk_per_character_and_english_per_word() -> None:
    assert _plain("面试准备清单", 6) == ["面试准", "备清单"]
    assert _plain("alpha beta gamma", 11) == ["alpha beta", "gamma"]
    assert _plain("一\n二", 10) == ["一", "二"]
    assert _plain("", 10) == [""]
    assert _plain("一二三，四", 6) == ["一二", "三，四"]  # "，" never starts a line
    assert _plain("还剩 12 天", 7) == ["还剩", "12 天"]  # a number stays with its unit
    assert _plain("看（附录）", 3) == ["看", "（附", "录）"]  # "（" never ends a line


def test_wrap_text_keeps_commands_paths_and_quotes_whole() -> None:
    lines = _plain("运行 `landed prep build x` 之后", 12)
    assert "`landed prep build x`" in lines  # alone on its line, even when wider than 12
    styled = Text.assemble("下一步：", ("landed vault show abc-def", "ld.cmd"))
    assert _plain(styled, 12) == ["下一步：", "landed vault show abc-def"]
    path = Text.assemble("备份 ", (".landed/prep/backup/x.md", "ld.path"))
    assert _plain(path, 10) == ["备份", ".landed/prep/backup/x.md"]
    quoted = _plain("复制「STAR_Template.md」为「STAR_主题.md」", 16)
    assert any("「STAR_主题.md」" in line for line in quoted)
    assert any("「STAR_Template.md」" in line for line in quoted)


def test_print_hanging_indents_continuation_lines(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "30")
    ui.print_hanging("  ! ", "一二三四五六七八九十" * 3, indent=4)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("  ! 一二")
    assert len(lines) > 1
    assert all(line.startswith("    一") or line.startswith("    ") for line in lines[1:])
    assert all(cell_len(line) <= 30 and line == line.rstrip() for line in lines)


def test_print_warning_and_success_wrap_without_padding(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "24")
    ui.print_warning("原手册已先备份到 .landed/prep/backup/x.md，请检查。")
    ui.print_success("已生成", where="04_Interviews/2026-12-22_Fabrikam-AI_Screen_Prep.md")
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("! 原手册")
    assert all(line == line.rstrip() for line in lines)
    assert "  04_Interviews/2026-12-22_Fabrikam-AI_Screen_Prep.md" in lines


def test_wrap_text_keeps_a_text_styled_as_a_command_whole() -> None:
    command = "landed vault show fabrikam-ai-senior-software-engineer-ml-platform-20261208 --json"
    assert _plain(Text(command, style="ld.cmd"), 20) == [command]
    assert _plain(Text("a/b c/d e/f", style="ld.path bold"), 4) == ["a/b c/d e/f"]
    assert _plain(Text("plain words wrap", style="bold"), 6) == ["plain", "words", "wrap"]


def test_wrap_text_keeps_a_label_whole_and_a_sign_with_its_number() -> None:
    label = "单一来源\u00a0·\u00a0同一网站"
    text = Text.assemble("Schedule GPU jobs fairly（", (label, ui.KEEP_STYLE), "：example.com）")
    for width in range(8, 40):
        assert any(label in line for line in _plain(text, width)), width
    assert "ld.keep" in ui.UNBREAKABLE_STYLES and "ld.keep" not in ui.THEME.styles
    for width in range(4, 30):
        lines = _plain("复习 STAR 故事，各讲一遍（每个 ≤ 2 分钟）", width)
        assert not any(line.endswith("≤") for line in lines), (width, lines)
        lines = _plain("ascii mode (each <= 2 min)", width)
        assert not any(line.endswith("<=") for line in lines), (width, lines)


def test_keep_style_renders_as_plain_text(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "40")
    ui.print_hanging("  - ", Text.assemble("题目（", ("多源印证", ui.KEEP_STYLE), "）"), indent=4)
    assert capsys.readouterr().out == "  - 题目（多源印证）\n"


def test_print_hanging_never_wraps_a_command_text_at_80_columns(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "80")
    command = (
        "landed prep run fabrikam-ai-senior-software-engineer-ml-platform-20261208 --max-results 10"
    )
    assert len(command) == 90
    ui.print_hanging("  下一步：", Text(command, style="ld.cmd"), indent=10)
    lines = capsys.readouterr().out.splitlines()
    assert lines == [f"  下一步：{command}"]  # runs past the edge instead of wrapping


def test_wrap_text_never_starts_a_line_with_closing_punctuation() -> None:
    closing = "，。、；：？！）」』】》…％"
    assert _plain("两个网站 （example.com、example.org）。", 19)[1][:1] not in closing
    assert all(line[:1] not in closing for line in _plain("一二三 ，四五", 4)[1:])  # after a space
    text = (
        "1 个页面疑似提示注入（example.org）：不计入多源印证；只有这些页面提到的题目不会排进"
        "「优先准备」和练习任务。已忽略 2 条没有来源链接的条目（例如「Recruiter call」）："
        "每条结论都必须带来源。 ，后面跟着空格的逗号。"
    )
    for width in range(8, 81):
        lines = _plain(text, width)
        assert all(line[:1] not in closing for line in lines[1:]), (width, lines)
        assert "".join(lines).replace(" ", "") == text.replace(" ", "")


def test_print_success_hangs_its_continuation_lines(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "80")
    ui.print_success(
        "Fabrikam AI · Google 风格：4/4 个价值观有对应故事（4 个故事，按关键词匹配，"
        "另有 2 个故事没有用上，可以在手册的「STAR 映射表」里看到全部匹配结果）"
    )
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("✓ Fabrikam AI")
    assert len(lines) == 2
    assert lines[1].startswith("  ") and not lines[1].startswith("   ")
    assert all(line == line.rstrip() and cell_len(line) <= 80 for line in lines)


# ── the three narrow-terminal examples (60 columns) ─────────────────────────────────────────


def _at_60(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLUMNS", "60")


def test_brief_headline_at_60_columns_keeps_the_count_with_chinese(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`brief run --dry-run`: 「3 项」 was alone on the second line."""
    _at_60(monkeypatch)
    ui.print_info("晨报预览（没有写入）：7 天内 2 项截止或面试，待人工确认 3 项")
    assert capsys.readouterr().out.splitlines() == [
        "i 晨报预览（没有写入）：7 天内 2 项截止或面试，待人工",
        "  确认 3 项",
    ]


def test_set_status_error_at_60_columns(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`vault set-status`: the title wrapped back to column 0 and 「未 / 通过」 were split."""
    _at_60(monkeypatch)
    err = LandedError(
        "不能把状态从 已发现 Discovered 改为 未通过 Rejected，笔记没有做任何修改。",
        why="已发现 Discovered 只能流转到：已定制 Tailored、未通过 Rejected、无回音 Ghosted",
        fix="改成上面列出的状态之一，例如：`landed vault set-status litware Tailored`",
        title="无法修改「Litware Cloud · Software Engineer II, Storage Services」的状态",
    )
    ui.print_error(err)
    lines = capsys.readouterr().err.splitlines()
    assert lines[0] == "✗ 无法修改「Litware Cloud · Software Engineer II, Storage"
    assert lines[1] == "  Services」的状态"  # under the title, not at column 0
    assert all(cell_len(line) <= 60 for line in lines), lines
    text = "\n".join(lines)
    assert text.count("未通过 Rejected") == 2  # each one whole on its line
    assert not any(line.rstrip().endswith(("未", "未通过")) for line in lines), lines
    assert not any(line.strip()[:1] in "，。、）" for line in lines[1:]), lines


def test_doctor_row_at_60_columns_has_no_widow(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`landed doctor`'s row layout (cli_ops): 「全）」 was alone under the vault path."""
    _at_60(monkeypatch)
    prefix = Text("  ✓ vault        ")
    ui.print_hanging(prefix, Text("/Users/user/Documents/vault001（11 个目录齐全）"), indent=17)
    gmail = Text("  i Gmail        ")
    ui.print_hanging(gmail, Text("未设置（可选）：还没有 credentials.json 和授权"), indent=17)
    lines = capsys.readouterr().out.splitlines()
    assert lines[:2] == [
        "  ✓ vault        /Users/user/Documents/vault001（11 个目",
        "                 录齐全）",
    ]
    assert all(len(line.strip()) > 2 for line in lines), lines  # no 「全）」, 「和」 or 「授权」


def test_a_widow_after_code_takes_the_code_along() -> None:
    """At 80 columns the error's 下一步 column is 66 cells: 「确认。」 never ends alone."""
    fix = (
        "在 Obsidian 里打开 `01_Profile_Base/Job_Preferences.md`，把示例内容换成你的目标岗位、"
        "城市和签证情况；改完运行 `landed doctor` 确认。"
    )
    lines = [line.plain for line in ui.wrap_text(fix, 66)]
    assert lines[-1] == "`landed doctor` 确认。"
    assert lines[-2].endswith("改完运行")
    assert [line.plain for line in ui.wrap_text("请把邮件转给 recruiter 确认。", 22)] == [
        "请把邮件转给",
        "recruiter 确认。",  # a Latin word comes along the same way
    ]
    # it never empties the line above, and the code stays put when the two do not fit
    for text, width in (("`landed doctor` 确认。", 15), ("先运行 `landed doctor` 确认。", 21)):
        assert [line.plain for line in ui.wrap_text(text, width)][-2:] == [
            "`landed doctor`",
            "确认。",
        ]


def test_break_offsets_is_the_help_rule_too() -> None:
    """One rule set: `--help` (fold mode) and results break the same Chinese text the same way
    (fold mode only differs for a unit wider than the line)."""
    text = "运行 `landed doctor` 查看全部岗位，再挑一个。"
    assert ui.break_offsets(text, 16) == ui.break_offsets(text, 16, fold=True)
    assert [line.plain for line in ui.wrap_text(text, 16)] == [
        "运行",
        "`landed doctor`",
        "查看全部岗位，再",
        "挑一个。",  # not 「一个。」 alone
    ]
    wide = "运行 `landed vault list --status Applied` 查看"
    kept = [line.plain for line in ui.wrap_text(wide, 16)]
    assert kept[1] == "`landed vault list --status Applied`"  # a result never splits a command
    folded = Text(wide).divide(ui.break_offsets(wide, 16, fold=True))
    # help (fold mode): a code span wider than the column breaks between its words, never inside
    assert [line.plain.rstrip() for line in folded] == [
        "运行 `landed",
        "vault list",
        "--status",
        "Applied` 查看",
    ]


def test_print_next_step_uses_the_design_system_label(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _at_60(monkeypatch)
    ui.print_next_step(
        Text.assemble(
            "运行 ", ("landed doctor", "ld.cmd"), " 确认每一项都通过，然后再打开 Obsidian 看晨报"
        ),
        hints=["提示\x1b[31m 一行"],
    )
    lines = capsys.readouterr().out.splitlines()
    assert ui.NEXT_LABEL == "下一步："
    assert lines[0].startswith("  下一步：运行 landed doctor 确认")
    assert all(line.startswith(" " * 10) for line in lines[1:]), lines
    assert lines[-1] == "          提示\\x1b[31m 一行"  # a hint goes through escape_controls


def test_a_next_step_with_context_names_it_in_the_label(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`landed doctor`: 「下一步（简历母版等 2 项）：」, wrapped lines and hints after its colon."""
    monkeypatch.setenv("COLUMNS", "80")
    ui.print_next_step(
        Text.assemble(("bash scripts/setup.sh", "ld.cmd")),
        hints=["一行提示"],
        context="简历母版等 2 项",
    )
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "  下一步（简历母版等 2 项）：bash scripts/setup.sh"
    assert lines[1] == " " * cell_len("  下一步（简历母版等 2 项）：") + "一行提示"


LONG_ID = "contoso-payments-senior-backend-engineer-payments-20261219"


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(((f"landed vault show {LONG_ID}", "ld.cmd"), " 查看你已有的笔记"), id="first"),
        pytest.param(("按提示处理后运行 ", (f"landed vault show {LONG_ID}", "ld.cmd")), id="later"),
    ],
)
def test_a_next_step_command_too_wide_for_the_label_gets_its_own_line(
    capsys: pytest.CaptureFixture[str], body: tuple[Any, ...]
) -> None:
    """At 80 columns 「  下一步：landed vault show <long id>」 is 86 cells: the label stands
    alone, the command starts its own line (whole, nothing past column 80), hints follow it."""
    # Rich reserves a column on legacy Windows consoles. This case needs 80 usable cells.
    console = Console(width=80, legacy_windows=False, theme=ui.THEME)
    ui.print_next_step(Text.assemble(*body), hints=["一行提示"], console=console)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "  下一步："
    assert any(line.strip().startswith(f"landed vault show {LONG_ID}") for line in lines[1:])
    assert all(line.startswith("    ") and cell_len(line) <= 80 for line in lines[1:]), lines
    assert lines[-1] == "    一行提示"


def test_a_next_step_that_fits_keeps_the_label_on_its_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("COLUMNS", "80")
    ui.print_next_step(Text.assemble(("landed vault show contoso-20261219", "ld.cmd"), " 查看"))
    assert capsys.readouterr().out == "  下一步：landed vault show contoso-20261219 查看\n"


def test_the_label_stays_when_the_command_is_too_wide_two_columns_in_too(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """At 60 columns the 76-cell command fits nowhere: moving the label would not help, so it
    stays; the command is still whole on a line of its own."""
    monkeypatch.setenv("COLUMNS", "60")
    command = f"landed vault show {LONG_ID}"
    ui.print_next_step(Text.assemble("按提示处理后运行 ", (command, "ld.cmd")))
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "  下一步：按提示处理后运行"
    assert lines[1] == " " * 10 + command


PACKET = ".landed/scout/2026-12-19_packet.json"


@pytest.mark.parametrize("columns", [60, 80])
def test_a_command_in_a_hint_is_never_split(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], columns: int
) -> None:
    """The scout retry hint styles its rerun as `ld.cmd`: whole, at the start of its own line.
    At 80 columns it fits after the label; at 60 (67 cells with its comma) it fits nowhere, so
    the label stays where it is and the line runs past the edge rather than split the command."""
    monkeypatch.setenv("COLUMNS", str(columns))
    rerun = f"landed scout ingest --packet {PACKET}"
    hint = Text.assemble(
        "没写完的笔记：按上面的提示处理后重新运行 ", (rerun, "ld.cmd"), "，会接着写完"
    )
    ui.print_next_step(Text.assemble(("/tailor tailspin-toys-20261219", "ld.cmd")), hints=[hint])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "  下一步：/tailor tailspin-toys-20261219"
    assert any(line.startswith(" " * 10 + rerun) for line in lines), lines
    if columns == 80:
        assert all(cell_len(line) <= columns for line in lines), lines


def test_no_style_follows_no_color_and_theme_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("LANDED_THEME", raising=False)
    assert not ui.no_style()
    monkeypatch.setenv("NO_COLOR", "1")
    assert ui.no_style()
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("LANDED_THEME", "none")
    assert ui.no_style()
