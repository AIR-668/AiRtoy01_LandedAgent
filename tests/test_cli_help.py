"""Every ``landed`` help page is readable at 60 and 80 columns; usage errors explain themselves."""

from __future__ import annotations

import json
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

import pytest
import typer
from rich.console import Console
from rich.highlighter import Highlighter
from rich.padding import Padding
from rich.table import Table
from typer.testing import CliRunner, Result

from landed_agent import cli_help, config
from landed_agent.cli import app
from landed_agent.errors import ConfigError
from tests.help_support import (
    PYTHON_METAVAR,
    check_help,
    command_paths,
    flat,
    help_problems,
    render_help,
)

COMMANDS = command_paths(app)


def run(*args: str) -> Result:
    return CliRunner().invoke(app, list(args), env={"NO_COLOR": "1", "COLUMNS": "80"})


def run_json(*args: str) -> tuple[Result, dict[str, Any]]:
    result = run("--json", *args)
    return result, json.loads(result.stdout)


# ── help pages ──────────────────────────────────────────────────────────────────────────────


def test_the_walk_finds_every_command() -> None:
    assert len(COMMANDS) > 50
    for command in (
        (),
        ("vault", "list"),
        ("prep", "run"),
        ("apply", "start"),
        ("schedule", "install"),
        ("doctor",),
    ):
        assert command in COMMANDS


@pytest.mark.parametrize("width", [60, 80])
@pytest.mark.parametrize("command", COMMANDS, ids=lambda path: " ".join(path) or "landed")
def test_every_help_page_is_readable(command: tuple[str, ...], width: int) -> None:
    result, problems = check_help(app, command, width)
    assert result.exit_code == 0, result.output
    assert not problems, (problems, result.output)


def test_the_checker_catches_the_old_placeholders() -> None:
    for old in (
        "--force  <bool>  Force.",
        "--status <list[discovered|tailored]>",
        "--channel <list[str]>",
        "--limit <int range> [x>=1]",
        "--max-results [1<=x<=20]",
        "--date <%Y-%m-%d>",
        "--date <date>",
        "--company <str>",
        "Usage: landed vault show [OPTIONS] {ref}",
        "--channel CHANNEL",
    ):
        assert PYTHON_METAVAR.search(old), old
    for new in ("--answer <KEY=TEXT>", "--date <YYYY-MM-DD>", "--score <0–100>", "<job_id>"):
        assert not PYTHON_METAVAR.search(new), new
    assert help_problems("│ --source  来源，如 LinkedIn … │", 80)


def test_the_checker_catches_bad_line_breaks() -> None:
    split = "│ --source  来源：LinkedIn、Manua │\n│           l 等。 Source.     │"
    reference = "│ --source  来源：LinkedIn、Manual 等。 Source. │"
    assert any("word split" in p for p in help_problems(split, 80, reference=reference))
    wrapped = "│ --help  Show this │\n│         help.     │"
    assert not help_problems(wrapped, 80, reference="│ --help  Show this help. │")
    alone = "\n".join(
        ("│ brief  每日晨报。 Morning brief. │", "│        同步   │", "│        Gmail、抓取。 │")
    )
    assert any("alone on a line" in p for p in help_problems(alone, 80))
    start = "│ --x  默认今天 │\n│      。 Day.  │"
    assert any("punctuation" in p for p in help_problems(start, 80))
    widow = " 同步 Gmail、写今日晨报并推送通 \n 知。 \n"
    assert any("widow" in p for p in help_problems(widow, 80))
    before_english = (
        "│ --answer  开放问题的回答，可 │\n│           重复。   │\n│           Answer. │"
    )
    assert any("widow" in p for p in help_problems(before_english, 80))
    assert not help_problems(" 写今日晨报并推 \n 送通知。 \n", 80)
    split = " Usage: landed scout score [OPTIONS] <岗位文 \n 件> \n"
    assert any("placeholder split" in p for p in help_problems(split, 80))
    assert not help_problems(" Usage: landed scout score [OPTIONS] \n <岗位文件> \n", 80)


@pytest.mark.parametrize(
    ("text", "width", "lines"),
    [
        (
            "同步 Gmail、抓取新岗位、更新备战手册",
            12,
            ["同步 Gmail、", "抓取新岗位、", "更新备战手册"],
        ),
        ("只要最近 N 天的结果。 Recency.", 10, ["只要最近 N", "天的结果。", "Recency."]),
        (
            "来源，例如 LinkedIn / Indeed。Source.",
            13,
            ["来源，例如", "LinkedIn /", "Indeed。", "Source."],
        ),
        # 断」。 alone pulls 诊 down; 度 stays, or 「匹配 would be the short line.
        ("写进笔记的「匹配度诊断」。", 12, ["写进笔记的", "「匹配度", "诊断」。"]),
        ("每天写晨报并推送通知。", 16, ["每天写晨报并推", "送通知。"]),  # no 通知。 widow
        ("一二三四五六七八九十甲乙", 10, ["一二三四五", "六七八九", "十甲乙"]),
        ("一二三四五六七八九十甲乙 Answer.", 10, ["一二三四五", "六七八九", "十甲乙", "Answer."]),
        ("评分 <岗位文件>。", 12, ["评分", "<岗位文件>。"]),  # a placeholder stays whole
        ("评分 <草稿.json> 文件", 14, ["评分", "<草稿.json>", "文件"]),
        ("99_Attachments/Exports/", 10, ["99_Attachm", "ents/Expor", "ts/"]),
    ],
)
def test_help_text_wraps_like_chinese(text: str, width: int, lines: list[str]) -> None:
    console = Console(width=width, record=True, color_system=None)
    # Inside a Padding, as in Typer's tables (console.print joins bare texts into a plain Text).
    console.print(Padding(cli_help._WrappingText(text, overflow="fold"), 0))
    assert [line.rstrip() for line in console.export_text().splitlines()] == lines


@pytest.mark.parametrize("width", range(46, 61))
@pytest.mark.parametrize(
    "command",
    [("scout", "score"), ("resume", "audit"), ("resume", "build"), ("gmail", "classify")],
    ids=" ".join,
)
def test_a_chinese_placeholder_is_never_split(command: tuple[str, ...], width: int) -> None:
    """Below 60 columns the page may be cramped, but ``<岗位文件>`` stays one piece."""
    result, problems = check_help(app, command, width)
    assert result.exit_code == 0, result.output
    assert not [p for p in problems if "placeholder split" in p], result.output


@pytest.mark.parametrize("env", [{"NO_COLOR": "1"}, {"LANDED_THEME": "none"}])
def test_no_color_help_has_no_styles_even_on_a_terminal(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    """DESIGN_SYSTEM §2.1: under NO_COLOR there are no styles at all, not even bold or dim."""
    from typer import rich_utils

    monkeypatch.setattr(rich_utils, "FORCE_TERMINAL", True)  # as on a real terminal
    styled = CliRunner().invoke(app, ["--help"], env={"COLUMNS": "80", "TERM": "xterm"})
    assert styled.exit_code == 0
    assert "\x1b[" in styled.output  # the forced terminal does get styles without NO_COLOR
    for args in (["--help"], ["scout", "score", "--help"]):
        result = CliRunner().invoke(app, args, env={"COLUMNS": "80", "TERM": "xterm", **env})
        assert result.exit_code == 0, result.output
        assert "\x1b[" not in result.output, repr(result.output[:400])
    assert rich_utils.COLOR_SYSTEM == "auto"  # Typer's own setting is restored after


def test_typer_markers_are_chinese() -> None:
    """Click's ``[required]`` / ``[default: …]`` read in Chinese, and Typer's are restored."""
    from typer import rich_utils

    text = render_help(app, ("scout", "score"), 80).output
    assert "[必填]" in text and "[默认 auto]" in text, text
    assert "[required]" not in text and "[default:" not in text, text
    text = render_help(app, ("schedule", "install"), 60).output
    assert "[默认 08:00]" in text, text
    assert rich_utils.REQUIRED_LONG_STRING == "[required]"
    assert rich_utils.DEFAULT_STRING == "[default: {}]"


def test_the_typer_hook_still_exists() -> None:
    """A Typer upgrade that drops these fails here, not in the help pages (pyproject pins <0.30)."""
    from typer import rich_utils

    assert isinstance(rich_utils.highlighter, Highlighter)
    param = next(p for p in typer.main.get_command(app).params if p.name == "json_output")
    descriptor = param.type_descriptor  # type: ignore[attr-defined]
    for name in ("annotation", "parameter_info", "is_choice", "is_ranged", "is_path", "is_file"):
        assert hasattr(descriptor, name), name
    assert isinstance(Table(), Table)  # rich itself is importable for the help pages


@pytest.mark.parametrize(
    ("command", "shown"),
    [
        (("vault", "list"), ["--status-s<状态>", "可选：Discovered/Tailored/Applied/OA/Screen"]),
        (("vault", "list"), ["Offer/Rejected/Ghosted（不分大小写）"]),
        (("vault", "new-job"), ["--tierA|B|C|Skip", "--score<0–100>", "--date<YYYY-MM-DD>"]),
        (("vault", "set-status"), ["landedvaultset-status[OPTIONS]<job_id><状态>"]),
        (("vault", "set-status"), ["--deadline<YYYY-MM-DD>", "--deadline-label<文本>"]),
        (("vault", "new-job"), ["--salary<文本>薪资范围"]),
        (("vault", "show"), ["<job_id>job_id、文件名或路径。JobIDorpath."]),
        (("schedule", "install"), ["--time-t<HH:MM>"]),
        (("notify", "test"), ["--channel-c<渠道>", "可选：macos/slack/feishu/discord/telegram"]),
        (("apply", "start"), ["--engineplaywright", "--answer<KEY=TEXT>"]),
        (("apply", "preflight"), ["--engineplaywright"]),
        (("intel", "search"), ["--stage<阶段>", "可选：OA/Screen/Onsite"]),
        (("gmail", "sync"), ["--fixture<文件>"]),
        (("resume", "ats"), ["--pdf<PDF>"]),
        (("resume", "preview"), ["<PDF>"]),
        (("llm", "usage"), ["--day<YYYY-MM-DD>要查看的日期，默认今天。Daytoreport."]),
        (("vault", "list"), ["--tier-tA|B|C|Skip按评级筛选，可重复，不分大小写。"]),
        (("vault", "new-job"), ["来源，例如LinkedIn/Indeed/Referral/Manual。Source."]),
        (("prep", "star"), ["--framework<框架>", "可选：amazon_lp/google/meta/generic"]),
        (("prep", "run"), ["--max-results<1–20>", "--max-fetch<1–30>", "--days<N>"]),
        (("scout", "run"), ["--limit<N>", "--dry-run只预览：仍会联网"]),
        (("doctor",), ["--help-h显示帮助。Showthishelp."]),
    ],
)
def test_placeholders_follow_one_style(command: tuple[str, ...], shown: list[str]) -> None:
    text = flat(render_help(app, command, 80).output)
    for snippet in shown:
        assert snippet in text, (snippet, text)


# The Chinese-only help texts of Stage 9, now bilingual, whole at 60 columns (warning first).
NARROW = [
    (("vault", "new-job"), "--date<YYYY-MM-DD>发现日，默认今天。Datefound."),
    (("vault", "set-status"), "--date<YYYY-MM-DD>时间线日期，默认今天。Timelinedate."),
    (("vault", "set-status"), "要和--deadline一起用。Deadlinelabel."),
    (("vault", "new-job"), "薪资范围，例如$150k-$190k。Salaryrange."),
    (("export", "excel"), "输出路径，默认vault的99_Attachments/Exports/。Output."),
    (("intel", "search"), "结果JSON，必须在vault的.landed/intel/search/里。Resultsfile."),
    (("intel", "fetch"), "--refresh忽略缓存，重新抓取。Ignorethecache."),
    (
        ("prep", "run"),
        "--stage<阶段>面试阶段，默认按岗位状态。Interviewstage.可选：OA/Screen/Onsite",
    ),
    (("prep", "run"), "--date<YYYY-MM-DD>面试或OA的日期。Interviewdate."),
    (("prep", "run"), "--days<N>只要最近N天的结果。Recency."),
    (("prep", "run"), "--force强制生成，先备份。Force.公司对不上或会替换Claude写的手册时也继续。"),
    (("prep", "run"), "--max-results<1–20>每条查询的结果数。Resultsperquery."),
    (("prep", "run"), "--max-fetch<1–30>最多抓取几个网页。Maxpages."),
    (("resume", "ats"), "PDF文件，默认是笔记里的resume_pdf。RésuméPDF."),
    (("scout", "run"), "只预览：仍会联网，但不评分、不写笔记、不标记已处理。Previewonly."),
    (("brief", "run"), "只预览：仍会联网，但不写入、不推送。"),
]


@pytest.mark.parametrize(("command", "text"), NARROW)
@pytest.mark.parametrize("width", [60, 80])
def test_bilingual_help_texts_are_whole(command: tuple[str, ...], text: str, width: int) -> None:
    assert text in flat(render_help(app, command, width).output)


class Color(StrEnum):
    RED = "Red"
    BLUE = "Blue"


def test_placeholder_rules() -> None:
    demo = typer.Typer(add_completion=False)

    @demo.command()
    def show(  # noqa: PLR0917 - one parameter per kind of placeholder
        draft: Annotated[Path, typer.Argument(dir_okay=False)],
        out: Annotated[Path | None, typer.Option(file_okay=False)] = None,
        anywhere: Annotated[Path | None, typer.Option()] = None,
        when: Annotated[datetime | None, typer.Option()] = None,
        count: Annotated[int, typer.Option(min=1, max=20)] = 5,
        floor: Annotated[int, typer.Option(min=1)] = 1,
        name: str = "x",
        flag: bool = False,
        time: Annotated[str | None, typer.Option("--time")] = None,
        color: Annotated[Color, typer.Option(case_sensitive=False)] = Color.RED,
        named: Annotated[str | None, typer.Option(metavar="<草稿.json>")] = None,
    ) -> None:
        del draft, out, anywhere, when, count, floor, name, flag, time, color, named

    command = typer.main.get_command(demo)
    assert {param.name: cli_help.placeholder(param) for param in command.params} == {
        "draft": "<文件>",
        "out": "<目录>",
        "anywhere": "<路径>",
        "when": "<YYYY-MM-DD>",
        "count": "<1–20>",
        "floor": "<N>",
        "name": "<文本>",
        "flag": "",
        "time": "<HH:MM>",
        "color": "Red|Blue",
        "named": "<草稿.json>",
    }
    assert cli_help.spaced("默认今天。Day.") == "默认今天。 Day."
    assert cli_help.spaced("v1.0 只有这一个。Form engine.") == "v1.0 只有这一个。 Form engine."
    assert cli_help.spaced(None) is None


# ── usage errors: 发生了什么 / 为什么 / 下一步, exit 2 ───────────────────────────────────────


def test_a_bad_choice_lists_the_values() -> None:
    result, data = run_json("vault", "set-status", "some-job", "bogus")
    assert result.exit_code == 2
    error = data["error"]
    assert error["code"] == "usage_error"
    assert error["what"] == "`<状态>` 的值不对：`bogus`。"
    assert "Discovered / Tailored" in error["why"] and "不分大小写" in error["why"]
    assert "`Discovered`" in error["fix"] and "landed vault set-status --help" in error["fix"]
    assert error["details"] == {
        "param": "status",
        "placeholder": "<状态>",
        "value": "bogus",
        "allowed": [
            "Discovered",
            "Tailored",
            "Applied",
            "OA",
            "Screen",
            "Onsite",
            "Offer",
            "Rejected",
            "Ghosted",
        ],
    }
    _, option = run_json("vault", "list", "--status", "bogus")
    assert option["error"]["details"]["option"] == "--status"
    assert set(option["error"]["details"]) == {"param", "option", "placeholder", "value", "allowed"}
    human = run("vault", "list", "--tier", "Z")
    assert human.exit_code == 2
    assert human.output.splitlines()[0] == "✗ 命令参数有误"
    assert "Invalid value" not in human.output and "可选值：A / B / C / Skip" in human.output


def test_a_bad_date_shows_the_format() -> None:
    result, data = run_json("vault", "new-job", "--company", "X", "--role", "Y", "--date", "13/01")
    assert result.exit_code == 2
    error = data["error"]
    assert error["what"] == "`--date` 的日期格式不对：`13/01`。"
    assert "YYYY-MM-DD" in error["why"]
    assert f"`--date {config.today().isoformat()}`" in error["fix"]


def test_the_date_example_is_today_in_landed_timezone(monkeypatch: pytest.MonkeyPatch) -> None:
    """The example date follows ``LANDED_TIMEZONE`` (``config.today``), not the machine's date."""
    monkeypatch.setattr(config, "today", lambda settings=None: date(2031, 1, 2))
    result, data = run_json("vault", "new-job", "--company", "X", "--role", "Y", "--date", "13/01")
    assert result.exit_code == 2
    assert "`--date 2031-01-02`" in data["error"]["fix"]


def test_the_date_example_survives_broken_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """A usage error still explains itself when the settings cannot be read."""

    def broken(settings: object = None) -> date:
        raise ConfigError("LANDED_TIMEZONE 无效。")

    monkeypatch.setattr(config, "today", broken)
    result, data = run_json("vault", "new-job", "--company", "X", "--role", "Y", "--date", "13/01")
    assert result.exit_code == 2
    assert f"`--date {date.today().isoformat()}`" in data["error"]["fix"]


def test_a_number_out_of_range_says_the_range() -> None:
    result, data = run_json("prep", "run", "some-job", "--max-results", "50")
    assert result.exit_code == 2
    assert data["error"]["what"] == "`--max-results` 的值不对：`50`。"
    assert data["error"]["why"] == "这里要填 1–20 之间的整数。"
    _, low = run_json("scout", "run", "--limit", "abc")
    assert low["error"]["why"] == "这里要填不小于 1 的整数。"


def test_a_missing_argument_or_option_shows_the_usage() -> None:
    result, data = run_json("vault", "set-status")
    assert result.exit_code == 2
    assert data["error"]["what"] == "缺少参数 `<job_id>`。"
    assert "landed vault set-status [OPTIONS] <job_id> <状态>" in data["error"]["fix"]
    _, option = run_json("vault", "new-job", "--company", "X")
    assert option["error"]["what"] == "缺少必填选项 `--role`。"
    assert "`--role <文本>`" in option["error"]["fix"]


def test_unknown_options_commands_and_extra_arguments() -> None:
    _, option = run_json("brief", "run", "--bogus")
    assert option["error"]["what"] == "没有 `--bogus` 这个选项。"
    assert option["error"]["why"] == "`landed brief run` 没有这个选项。"  # no global-flag hint
    _, near = run_json("vault", "list", "--stauts", "OA")
    assert near["error"]["details"] == {"option": "--stauts", "suggestions": ["--status"]}
    _, command = run_json("vault", "lst")
    assert command["error"]["what"] == "没有 `lst` 这个命令。"
    assert "`landed vault list`" in command["error"]["why"]
    assert command["error"]["details"] == {"command": "lst", "suggestions": ["list"]}
    result, extra = run_json("vault", "new-job", "--company", "Tailspin", "Payments", "--role", "X")
    assert result.exit_code == 2
    assert extra["error"]["what"] == "多了参数：`Payments`。"
    assert '`--company "Tailspin Payments"`' in extra["error"]["why"]
    assert extra["error"]["details"] == {"extra": ["Payments"]}
    _, star = run_json("prep", "star", "fabrikam-x", "more")
    assert star["error"]["what"] == "多了参数：`fabrikam-x` `more`。"
    assert star["error"]["why"] == "`landed prep star` 只接受用法里写出的参数。"
    assert star["error"]["details"] == {"extra": ["fabrikam-x", "more"]}


ESC = "\x1b"


@pytest.mark.parametrize(
    ("args", "key", "typed"),
    [
        (("vault", "show", "a", f"b{ESC}[2Jc"), "extra", [f"b{ESC}[2Jc"]),
        (("vault", "list", "--tier", f"Z{ESC}[31m"), "value", f"Z{ESC}[31m"),
        (("vault", "list", f"--bo{ESC}[31mgus"), "option", f"--bo{ESC}[31mgus"),
    ],
    ids=["extra argument", "bad value", "unknown option"],
)
def test_control_characters_you_type_are_shown_escaped(
    args: tuple[str, ...], key: str, typed: Any
) -> None:
    """Agents build arguments from posting and e-mail text: no escape sequence reaches the panel."""
    human = run(*args)
    assert human.exit_code == 2
    assert ESC not in human.output
    assert "\\x1b[" in human.output  # shown, written out
    result, data = run_json(*args)
    assert ESC not in result.stdout  # JSON writes it as \u001b
    assert "\\x1b[" in data["error"]["what"]
    assert data["error"]["details"][key] == typed  # the value as typed


def test_c1_and_bidi_controls_are_escaped_too() -> None:
    typed = "Z\u202eX\u2066\x9b\x7f\x00"
    human = run("vault", "list", "--tier", typed)
    assert human.exit_code == 2
    assert not any(char in human.output for char in typed[1:] if char != "X")
    assert "`Z\\u202eX\\u2066\\x9b\\x7f\\x00`" in human.output
    result, data = run_json("vault", "list", "--tier", typed)
    assert not any(char in result.stdout for char in typed[1:] if char != "X")
    assert "的值不对" in result.stdout  # Chinese is not escaped
    assert data["error"]["details"]["value"] == typed
    verbose = run("-v", "vault", "list", "--tier", typed)
    shown = " ".join(verbose.output.split())  # the details line may wrap
    assert '"value": "Z\\u202eX\\u2066\\u009b\\u007f\\u0000"' in shown
    assert cli_help.escape_controls("同步\tGmail…\n") == "同步\\x09Gmail…\\x0a"
    assert cli_help.escape_controls("<岗位文件> 2026–12–19「A」") == "<岗位文件> 2026–12–19「A」"


@pytest.mark.parametrize("flag", ["--json", "--verbose", "-v"])
def test_a_global_option_after_the_sub_command(flag: str) -> None:
    result = run("vault", "list", flag)
    assert result.exit_code == 2
    assert f"`{flag}` 要写在子命令前面。" in result.output
    assert f"`landed {flag} vault list`" in result.output


def test_a_missing_value_or_a_value_for_a_flag_names_the_command() -> None:
    result, data = run_json("vault", "list", "--status")
    assert result.exit_code == 2
    error = data["error"]
    assert error["what"] == "`--status` 后面缺少值。"
    assert error["why"].startswith("可选值：Discovered / Tailored")
    assert "landed vault list --help" in error["fix"] and "`--status Discovered`" in error["fix"]
    assert error["details"]["allowed"][0] == "Discovered"
    _, text = run_json("vault", "show", "x", "--bogus-free")  # still the command's own help
    assert "landed vault show --help" in text["error"]["fix"]
    _, flag = run_json("vault", "set-status", "x", "OA", "--force=yes")
    assert flag["error"]["what"] == "`--force` 是开关，后面不能跟值。"
    assert "landed vault set-status --help" in flag["error"]["fix"]
    assert flag["error"]["details"] == {"param": "force", "option": "--force"}


def test_param_hint_names_the_option() -> None:
    result, data = run_json("llm", "usage", "--day", "bogus")
    assert result.exit_code == 2
    assert data["error"]["what"] == "`--day` 的值不对。"
    assert "YYYY-MM-DD" in data["error"]["why"]
    assert data["error"]["details"] == {
        "param": "day",
        "option": "--day",
        "placeholder": "<YYYY-MM-DD>",
    }


@pytest.mark.v1x
def test_param_hint_names_a_flag_pair() -> None:
    _, resolve = run_json("apply", "resolve", "some-job")
    assert resolve["error"]["what"] == "`--submitted` / `--not-submitted` 用得不对。"


def test_json_mode_without_a_sub_command_prints_only_json() -> None:
    result = run("--json", "vault")
    assert result.exit_code == 2
    data = json.loads(result.stdout)  # nothing but the JSON object on stdout
    assert data["error"]["what"] == "缺少子命令。"
    assert "landed vault --help" in data["error"]["fix"]
    human = run("vault")
    assert "Usage: landed vault" in human.output  # without --json: the help page


def test_detail_keys_are_documented() -> None:
    interfaces = (Path(__file__).resolve().parents[1] / "docs/dev/INTERFACES.md").read_text(
        encoding="utf-8"
    )
    for key in cli_help.DETAIL_KEYS:
        assert f"`{key}`" in interfaces, key


@pytest.mark.parametrize(
    ("args", "code"),
    [
        (("intel", "search", "Acme", "--stage", "coffee"), "invalid_stage"),
        (("prep", "star", "--company", "Acme", "--framework", "bogus"), "unknown_framework"),
    ],
)
def test_fixed_value_options_refuse_other_values(args: tuple[str, ...], code: str) -> None:
    result, data = run_json(*args)
    assert result.exit_code == 2, result.output
    assert data["error"]["code"] == code
    assert all(data["error"][part] for part in ("what", "why", "fix"))
