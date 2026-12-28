"""Folders no ``--out`` may write into: the workflow state other commands trust.

``vault/.landed/apply/`` holds an application's saved state (``session.json``, the review packet,
the screenshots); a file written there could hide a submit that may already have been sent, or
make the job read as damaged. ``vault/.landed/intel/`` holds the search results ``/prep`` only
accepts when ``intel search`` wrote them itself. ``vault/99_Attachments/Receipts/`` holds the
receipts ``/apply`` saves after a confirmation page; a planted or replaced receipt could pass as
proof of a submit that never happened. Commands that are pre-approved for the agent
(``resume``, ``scout``) check every ``--out`` here; a refusal is a usage error (exit 2,
``path_not_allowed``) and nothing is written.

The comparison follows symlinks (``..`` and links into the folder count), ignores case and
Unicode normalisation (macOS file systems do) and also catches the same folder reached another
way (``samefile``). A path that cannot be resolved (a symlink loop) is refused the same way.
"""

from __future__ import annotations

import contextlib
import os
import unicodedata
from pathlib import Path
from typing import ClassVar

from landed_agent.config import VaultPaths
from landed_agent.errors import LandedError

__all__ = [
    "PROTECTED_STATE",
    "OutputPathError",
    "check_not_protected",
    "is_inside",
    "protected_folders",
    "resolve_out",
]

#: ``vault/.landed/<name>/`` folders that other workflows own.
PROTECTED_STATE = ("apply", "intel")
_OWNERS = {"apply": "/apply 的投递进度和截图", "intel": "/prep 的搜索结果"}


class OutputPathError(LandedError):
    """An ``--out`` path that would overwrite workflow state (usage error, exit 2)."""

    code = "path_not_allowed"
    exit_code: ClassVar[int] = 2
    title = "输出路径不可用"


def resolve_out(path: Path) -> Path:
    """``path`` with every symlink followed; a loop (or an unreadable link) → exit 2."""
    try:
        if os.name == "nt":
            # Non-strict resolution can silently leave a loop unresolved. Windows
            # also reports a missing child below a looping file link, so check
            # up to the nearest existing ancestor of a new output.
            for candidate in (path, *path.parents):
                with contextlib.suppress(FileNotFoundError):
                    candidate.resolve(strict=True)
                    break
        return path.resolve()
    except (RuntimeError, OSError) as exc:  # Python 3.12 raises RuntimeError on a loop
        raise OutputPathError(
            f"输出路径无法解析：{path.name}",
            why=f"路径里有循环的符号链接，或有读不出来的链接（{type(exc).__name__}）。",
            fix="换一个普通的路径，或去掉 --out 用默认位置。",
            details={"path": str(path)},
        ) from exc


def _key(path: Path) -> str:
    # macOS file systems ignore case and Unicode normalisation: compare the way they do
    return unicodedata.normalize("NFC", str(path)).casefold()


def is_inside(path: Path, folder: Path) -> bool:
    """Whether ``path`` (followed through symlinks) is ``folder`` or lies below it.

    Raises:
        OutputPathError: ``path`` cannot be resolved (a symlink loop).
    """
    target = resolve_out(path)
    try:
        base = folder.resolve()
    except (RuntimeError, OSError):
        base = folder.absolute()
    if target.is_relative_to(base):
        return True
    key, base_key = _key(target), _key(base).rstrip(os.sep)
    if key == base_key or key.startswith(base_key + os.sep):
        return True
    if not base.exists():
        return False
    for parent in (target, *target.parents):
        with contextlib.suppress(OSError):
            if parent.exists() and parent.samefile(base):
                return True
    return False


def protected_folders(vault: VaultPaths) -> list[tuple[Path, str, str]]:
    """``(folder, shown, why)`` for every folder no ``--out`` may write into."""
    folders = [
        (
            vault.state_dir / name,
            f"vault/.landed/{name}/",
            f"vault/.landed/{name}/ 里是 {_OWNERS[name]}，覆盖它们会让 Landed 看不到上次的进度"
            "（例如一次可能已经送出的提交）。",
        )
        for name in PROTECTED_STATE
    ]
    folders.append(
        (
            vault.receipts,
            "vault/99_Attachments/Receipts/",
            "这个目录只由 /apply 写入：里面是招聘网站显示确认页面后存档的投递回执，别的文件放进去"
            "会被当成（或替换掉）投递凭证。",
        )
    )
    return folders


def check_not_protected(path: Path, vault: VaultPaths, *, fix: str | None = None) -> Path:
    """``path`` unchanged, unless it lies in ``vault/.landed/apply/``, ``.landed/intel/`` or
    ``99_Attachments/Receipts/``. ``fix`` names where this command may write instead (default:
    another ``vault/.landed/`` folder or outside the vault, as ``scout score --out`` allows).

    Raises:
        OutputPathError: exit 2, ``path_not_allowed`` (also for a symlink loop).
    """
    for folder, shown, why in protected_folders(vault):
        if is_inside(path, folder):
            raise OutputPathError(
                f"不能把生成的文件写进 {shown}",
                why=why,
                fix=fix
                or "去掉 --out 用默认位置，或换到 vault/.landed/ 下的其他目录或 vault 之外。",
                details={"path": str(path)},
            )
    return path
