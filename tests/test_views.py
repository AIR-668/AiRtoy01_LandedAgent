"""``views.refresh_views``: the board and ``tracker.xlsx`` after a write, never an error."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from landed_agent import board, excel_exporter, vault_io, views
from landed_agent.config import VaultPaths, get_settings, reset_settings_cache
from landed_agent.errors import VaultError

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> VaultPaths:
    shutil.copytree(ROOT / "vault_template", tmp_path / "vault")
    monkeypatch.setenv("LANDED_VAULT_PATH", str(tmp_path / "vault"))
    reset_settings_cache()
    return get_settings().paths


def test_both_views_are_regenerated_from_the_notes(vault: VaultPaths) -> None:
    refresh = views.refresh_views(vault)
    assert (refresh.board_refreshed, refresh.excel_refreshed) == (True, True)
    assert refresh.problems == () and refresh.warnings(vault) == []
    assert vault.tracker_xlsx.is_file() and board.board_path(vault).is_file()
    assert refresh.json_fields(vault) == {
        "board_refreshed": True,
        "board_warning": None,
        "board_backup_path": None,
        "excel_refreshed": True,
        "excel_warning": None,
    }
    assert views.NOT_REFRESHED.json_fields(vault)["excel_refreshed"] is False


def test_a_broken_board_still_lets_the_tracker_refresh(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = board.BoardRefresh(warning="看板没有更新：看板文件读不出来")
    monkeypatch.setattr(board, "try_refresh_board", lambda *_a, **_k: broken)
    refresh = views.refresh_views(vault)
    assert (refresh.board_refreshed, refresh.excel_refreshed) == (False, True)
    assert refresh.board_warning == "看板没有更新：看板文件读不出来"
    assert refresh.warnings(vault) == [
        "看板没有更新：看板文件读不出来。稍后运行 `landed vault board` 重新生成看板。"
    ]


def _raise(err: Exception) -> Any:
    def export(*_a: object, **_k: object) -> None:
        raise err

    return export


@pytest.mark.parametrize(
    ("err", "what", "fix"),
    [
        (
            "in_use",
            "Excel 没有更新：`tracker.xlsx` 正被 Excel 或别的程序打开，旧的进度表保持原样",
            "关闭显示 `tracker.xlsx` 的 Excel（或文件预览）后运行 `landed export excel`；"
            "岗位笔记已经写好，不用重跑这条命令。",
        ),
        (
            "vault_error",
            "Excel 没有更新：导出文件夹不能写",
            "运行 `landed export excel` 重新导出（它会说明原因和修复方法）；"
            "岗位笔记已经写好，不用重跑这条命令。",
        ),
        (
            "os_error",
            "Excel 没有更新（PermissionError）",
            "运行 `landed export excel` 重新导出（它会说明原因和修复方法）；"
            "岗位笔记已经写好，不用重跑这条命令。",
        ),
    ],
)
def test_a_tracker_that_cannot_be_written_is_a_warning_with_its_fix(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch, err: str, what: str, fix: str
) -> None:
    error: Exception = {
        "in_use": vault_io._file_in_use_error(vault.tracker_xlsx, PermissionError(13, "in use")),
        "vault_error": VaultError("导出文件夹不能写。", why="只读", fix="换一个文件夹"),
        "os_error": PermissionError(13, "denied"),
    }[err]
    monkeypatch.setattr(excel_exporter, "export_tracker", _raise(error))
    refresh = views.refresh_views(vault)
    assert (refresh.board_refreshed, refresh.excel_refreshed) == (True, False)
    problem = refresh.problem("excel")
    assert problem is not None and (problem.what, problem.fix) == (what, fix)
    assert refresh.excel_warning == what
    assert refresh.warnings(vault) == [f"{what}。{fix}"]


def test_a_board_backup_is_reported_vault_relative(
    vault: VaultPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    backup = vault.state_dir / "board" / "backup.md"
    saved = board.BoardRefresh(backup_path=backup)
    monkeypatch.setattr(board, "try_refresh_board", lambda *_a, **_k: saved)
    refresh = views.refresh_views(vault)
    assert refresh.board_refreshed and refresh.excel_refreshed
    assert refresh.json_fields(vault)["board_backup_path"] == ".landed/board/backup.md"
    [line] = refresh.warnings(vault)
    assert line.startswith("旧看板里有手动加的卡片或列，刷新前已另存为")
    assert line.endswith("看板每次都会重新生成；要留的内容写进晨报的「我的笔记」。")
