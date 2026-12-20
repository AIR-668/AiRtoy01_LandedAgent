"""The derived views — the Kanban board and ``tracker.xlsx`` — refreshed after a write.

Every command that changes job notes calls :func:`refresh_views` once, after its own write:
``vault set-status`` (when something changed), ``vault new-job``, ``scout run`` / ``scout
ingest`` (when they filed notes), ``resume build --job`` and ``gmail sync`` (when it updated a
job). Both views are regenerated from the notes exactly as ``landed vault board`` and ``landed
export excel`` do (:func:`landed_agent.board.refresh_board`,
:func:`landed_agent.excel_exporter.export_tracker`). The morning brief refreshes them itself, as
its own steps.

A refresh never fails or undoes the write before it: a board that cannot be read or written, or
a ``tracker.xlsx`` open in Excel on Windows (``vault_io.replace_file`` raises ``file_in_use``),
comes back as a :class:`ViewProblem` with its fix, shown as a warning (``--json``: the
``*_warning`` fields and one ``warnings`` entry each).
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from rich.cells import cell_len
from rich.text import Text

from landed_agent import board, excel_exporter, ui
from landed_agent.config import VaultPaths
from landed_agent.errors import LandedError

__all__ = [
    "BOARD_FIX",
    "NOT_REFRESHED",
    "ViewProblem",
    "ViewsRefresh",
    "print_board_backup",
    "print_refresh",
    "refresh_views",
]

logger = logging.getLogger(__name__)

View = Literal["board", "excel"]

BOARD_FIX = "稍后运行 `landed vault board` 重新生成看板。"
"""How to get the board back after a refresh failed (the notes are already written)."""
_NOTE_IS_WRITTEN = "岗位笔记已经写好，不用重跑这条命令。"
_EXCEL_FIX = f"运行 `landed export excel` 重新导出（它会说明原因和修复方法）；{_NOTE_IS_WRITTEN}"
_BACKUP_FIX = "看板每次都会重新生成；要留的内容写进晨报的「我的笔记」。"


class ViewProblem(BaseModel):
    """One view that was not refreshed: ``what`` happened, ``fix`` gets it back (``code``: the
    error code when the cause was a :class:`~landed_agent.errors.LandedError`)."""

    model_config = ConfigDict(frozen=True)

    view: View
    what: str
    fix: str
    code: str | None = None

    @property
    def text(self) -> str:
        """``what。fix`` on one line (a ``warnings`` entry)."""
        return f"{self.what.rstrip('。')}。{self.fix}"


class ViewsRefresh(BaseModel):
    """What :func:`refresh_views` did: which views were rewritten from the notes, the board
    backup (hand-written lines saved first) and the problems, at most one per view."""

    model_config = ConfigDict(frozen=True)

    board_refreshed: bool = False
    excel_refreshed: bool = False
    board_backup_path: Path | None = None
    problems: tuple[ViewProblem, ...] = ()

    def problem(self, view: View) -> ViewProblem | None:
        """The problem of ``view`` (None when it was refreshed, or not tried)."""
        return next((p for p in self.problems if p.view == view), None)

    @property
    def board_warning(self) -> str | None:
        """Why the board was not refreshed (None: refreshed, or not tried)."""
        problem = self.problem("board")
        return problem.what if problem else None

    @property
    def excel_warning(self) -> str | None:
        """Why ``tracker.xlsx`` was not refreshed (None: refreshed, or not tried)."""
        problem = self.problem("excel")
        return problem.what if problem else None

    def warnings(self, vault: VaultPaths) -> list[str]:
        """One line per problem (``what。fix``), then the board backup, for ``warnings``."""
        lines = [problem.text for problem in self.problems]
        if self.board_backup_path is not None:
            lines.append(f"{_backup_what(self.board_backup_path, vault)}。{_BACKUP_FIX}")
        return lines

    def json_fields(self, vault: VaultPaths) -> dict[str, Any]:
        """The ``--json`` fields every refreshing command adds (paths vault-relative)."""
        backup = self.board_backup_path
        return {
            "board_refreshed": self.board_refreshed,
            "board_warning": self.board_warning,
            "board_backup_path": board.vault_rel(backup, vault) if backup is not None else None,
            "excel_refreshed": self.excel_refreshed,
            "excel_warning": self.excel_warning,
        }


NOT_REFRESHED = ViewsRefresh()
"""Nothing changed, so nothing was refreshed."""


def _excel_problem(vault: VaultPaths, err: Exception) -> ViewProblem:
    name = vault.tracker_xlsx.name
    if isinstance(err, LandedError) and err.code == "file_in_use":
        return ViewProblem(
            view="excel",
            what=f"Excel 没有更新：`{name}` 正被 Excel 或别的程序打开，旧的进度表保持原样",
            fix=f"关闭显示 `{name}` 的 Excel（或文件预览）后运行 `landed export excel`；"
            + _NOTE_IS_WRITTEN,
            code=err.code,
        )
    if isinstance(err, LandedError):
        what = f"Excel 没有更新：{err.what.rstrip('。')}"
        return ViewProblem(view="excel", what=what, fix=_EXCEL_FIX, code=err.code)
    return ViewProblem(view="excel", what=f"Excel 没有更新（{type(err).__name__}）", fix=_EXCEL_FIX)


def refresh_views(vault: VaultPaths, *, now: datetime | None = None) -> ViewsRefresh:
    """Regenerate the Kanban board and ``tracker.xlsx`` from the job notes; never raises.

    Each view is tried on its own (a broken board still lets the tracker refresh). ``now``
    stamps a board backup (default: the current time in ``LANDED_TIMEZONE``).
    """
    problems: list[ViewProblem] = []
    shown = board.try_refresh_board(vault, now=now)
    if shown.warning is not None:
        problems.append(ViewProblem(view="board", what=shown.warning, fix=BOARD_FIX))
    try:
        excel_exporter.export_tracker(vault)
    except (LandedError, OSError) as err:
        code = err.code if isinstance(err, LandedError) else type(err).__name__
        logger.warning("Tracker refresh failed (%s)", code)
        problems.append(_excel_problem(vault, err))
    return ViewsRefresh(
        board_refreshed=shown.warning is None,
        excel_refreshed=not any(p.view == "excel" for p in problems),
        board_backup_path=shown.backup_path,
        problems=tuple(problems),
    )


# ── human output ────────────────────────────────────────────────────────────────────────────


def _backup_what(backup: Path, vault: VaultPaths) -> str:
    return f"旧看板里有手动加的卡片或列，刷新前已另存为 `{board.display_path(backup, vault)}`"


def print_board_backup(backup: Path | None, vault: VaultPaths) -> None:
    """The one warning every board refresh prints when it saved hand-written lines first."""
    if backup is None:
        return
    ui.print_warning(_backup_what(backup, vault), fix=_BACKUP_FIX)
    indent = 4 + cell_len(ui.FIX_LABEL)  # under the fix text: where to find the hidden folder
    hint = Text(f"{board.HIDDEN_FOLDER_HINT}。", style="ld.muted")
    ui.print_hanging(Text(" " * indent), hint, indent=indent, console=ui.get_console())


def print_refresh(refresh: ViewsRefresh, vault: VaultPaths) -> None:
    """One warning (with its fix) per view that was not refreshed, then the board backup."""
    for problem in refresh.problems:
        ui.print_warning(problem.what, fix=problem.fix)
    print_board_backup(refresh.board_backup_path, vault)
