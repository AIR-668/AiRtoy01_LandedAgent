"""scripts/setup.sh: syntax, and the 下一步 hint when uv lands in a folder that is not on PATH.

The script runs from a copy in a temporary project (so it never touches this checkout) with a
fake ``uv`` and a fake ``curl``: nothing is downloaded or installed.
"""

from __future__ import annotations

import platform
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "setup.sh"
SYSTEM_PATH = "/usr/bin:/bin"
FAKE_UV = '#!/bin/sh\n[ "$1" = "--version" ] && echo "uv 0.0.0 (fake)"\nexit 0\n'
# Stands in for `curl -LsSf https://astral.sh/uv/install.sh`: prints an "installer" for `sh`.
FAKE_CURL = """#!/bin/sh
cat <<'INSTALLER'
mkdir -p "$HOME/.local/bin"
printf '%s\\n' '#!/bin/sh' '[ "$1" = "--version" ] && echo "uv 0.0.0 (fake)"' 'exit 0' \\
  > "$HOME/.local/bin/uv"
chmod +x "$HOME/.local/bin/uv"
INSTALLER
"""
BASH_RC = "~/.bash_profile" if platform.system() == "Darwin" else "~/.bashrc"

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("uv", path=SYSTEM_PATH) is not None,
    reason="needs bash, and no uv in the system folders the test keeps on PATH",
)


def _executable(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def run_setup(tmp_path: Path, *, uv_on_path: bool, uv_in_home: bool = False) -> str:
    """Run a copy of setup.sh in an empty project; returns stdout (exit code must be 0).

    ``uv_on_path``: a uv in a folder on the user's PATH; ``uv_in_home``: one already installed in
    ``~/.local/bin`` (not on the user's PATH), which the script finds first.
    """
    project = tmp_path / "project"
    (project / "scripts").mkdir(parents=True)
    shutil.copy2(SCRIPT, project / "scripts" / "setup.sh")
    home = tmp_path / "home"
    home.mkdir()
    tools = tmp_path / "tools"
    _executable(tools / "curl", FAKE_CURL)
    if uv_on_path:
        _executable(tools / "uv", FAKE_UV)
    if uv_in_home:
        _executable(home / ".local" / "bin" / "uv", FAKE_UV)
    result = subprocess.run(
        ["bash", str(project / "scripts" / "setup.sh")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={"HOME": str(home), "PATH": f"{tools}:{SYSTEM_PATH}", "LANG": "en_US.UTF-8"},
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_setup_script_parses() -> None:
    assert subprocess.run(["bash", "-n", str(SCRIPT)], check=False).returncode == 0


def test_setup_says_how_to_put_a_fresh_uv_on_path(tmp_path: Path) -> None:
    out = run_setup(tmp_path, uv_on_path=False)
    assert "✓ uv 已安装" in out
    lines = out.splitlines()
    steps = lines[lines.index("下一步") + 1 :]
    assert steps[0] == "  1. 把 uv 加进 PATH：uv 装在 $HOME/.local/bin，当前终端还找不到它。"
    export = """echo 'export PATH="$HOME/.local/bin:$PATH"'"""
    assert f"     zsh：  {export} >> ~/.zshrc && source ~/.zshrc" in steps
    assert f"     bash： {export} >> {BASH_RC} && source {BASH_RC}" in steps
    assert steps[-1] == "  4. 运行：uv run landed doctor"


def test_setup_skips_the_path_hint_when_uv_is_already_on_path(tmp_path: Path) -> None:
    out = run_setup(tmp_path, uv_on_path=True)
    assert "✓ 已找到 uv（uv 0.0.0 (fake)）" in out
    assert "把 uv 加进 PATH" not in out
    lines = out.splitlines()
    steps = lines[lines.index("下一步") + 1 :]
    assert steps[0].startswith("  1. 用 Obsidian 打开 ")
    assert steps[-1] == "  3. 运行：uv run landed doctor"


def test_setup_skips_the_path_hint_when_the_user_has_another_uv(tmp_path: Path) -> None:
    out = run_setup(tmp_path, uv_on_path=True, uv_in_home=True)
    assert "把 uv 加进 PATH" not in out


def test_setup_hints_for_an_earlier_uv_in_local_bin(tmp_path: Path) -> None:
    out = run_setup(tmp_path, uv_on_path=False, uv_in_home=True)
    assert "✓ 已找到 uv" in out
    assert "  1. 把 uv 加进 PATH：uv 装在 $HOME/.local/bin，当前终端还找不到它。" in out


def test_setup_speaks_chinese() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    messages = re.findall(r'\b(?:ok|warn|fail) "([^"]*)"', script)
    assert len(messages) > 20
    for message in messages:
        assert re.search("[\u4e00-\u9fff]", message), message
