"""v1.x features that ship switched off in v1.0.

v1.0 is the four core flows: search jobs (``scout``), organise what you find (``vault``,
``export``, ``intel`` / ``prep``), build application materials (``resume``) and track every
application (``vault set-status``, ``gmail``, ``brief``). Assisted applications (``landed apply``,
``landed chrome``, ``/apply``) and the daily schedule (``landed schedule``) move to v1.x: the code
stays in the package, but the command groups are hidden from ``landed --help`` and refuse to run
until the user sets ``LANDED_ENABLE_V1X=1`` in ``.env``. Both are developed and tested on a
personal computer only, and their tests run in CI only (``docs/ROADMAP_v1.0.0.md``, Part 7).
"""

from __future__ import annotations

from typing import ClassVar

from landed_agent.errors import LandedError

__all__ = ["ENV_FLAG", "V1X_GROUPS", "FeatureDisabledError", "require_v1x", "v1x_enabled"]

ENV_FLAG = "LANDED_ENABLE_V1X"
#: CLI groups that only run with the flag on.
V1X_GROUPS = ("apply", "chrome", "schedule")
_WHAT = {
    "apply": "辅助投递（`landed apply`、`/apply`）",
    "chrome": "求职专用 Chrome（`landed chrome`）",
    "schedule": "每日定时晨报（`landed schedule`）",
}


class FeatureDisabledError(LandedError):
    """A v1.x command group was called while ``LANDED_ENABLE_V1X`` is off."""

    code = "feature_disabled"
    exit_code: ClassVar[int] = 2
    title = "v1.x 功能未开启"


def v1x_enabled() -> bool:
    """True when ``LANDED_ENABLE_V1X`` is on (``.env`` or the environment)."""
    from landed_agent.config import get_settings  # noqa: PLC0415 - config imports this lazily

    return bool(get_settings().landed_enable_v1x)


def require_v1x(group: str) -> None:
    """Refuse a v1.x command group unless the flag is on (exit 2 ``feature_disabled``)."""
    if v1x_enabled():
        return
    raise FeatureDisabledError(
        f"{_WHAT.get(group, '`landed ' + group + '`')}是 v1.x 功能，v1.0 默认关闭。",
        why=(
            "v1.0 只包含四个核心流程：搜索岗位、整理信息、生成申请材料、追踪申请状态。"
            "辅助投递和每日定时任务挪到 v1.x 继续开发。"
        ),
        fix=(
            "v1.0 里请在招聘网站上自己投递，投完把岗位状态改成 Applied"
            "（`uv run landed vault set-status --help`）；"
            "每天的晨报用 `uv run landed brief run` 手动生成。"
            f"想提前试用 v1.x：在 .env 里写 `{ENV_FLAG}=1`（尚未正式发布，风险自负）。"
        ),
        details={"group": group, "flag": ENV_FLAG},
    )
