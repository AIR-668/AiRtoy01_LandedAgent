"""scripts/setup.sh: syntax, and the 下一步 hint when uv lands in a folder that is not on PATH.

The script runs from a copy in a temporary project (so it never touches this checkout) with a
fake ``uv`` and a fake ``brew``: nothing is downloaded or installed.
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
# Stands in for `brew install uv`: puts a fake uv in a folder that is not on the user's PATH.
FAKE_BREW = """#!/bin/sh
[ "$1" = "install" ] && [ "$2" = "uv" ] || exit 1
mkdir -p "$HOME/.local/bin"
printf '%s\\n' '#!/bin/sh' '[ "$1" = "--version" ] && echo "uv 0.0.0 (fake)"' 'exit 0' \\
  > "$HOME/.local/bin/uv"
chmod +x "$HOME/.local/bin/uv"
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


def run_setup(
    tmp_path: Path, *, uv_on_path: bool, uv_in_home: bool = False, template: bool = False
) -> str:
    """Run a copy of setup.sh in an empty project; returns stdout (exit code must be 0).

    ``uv_on_path``: a uv in a folder on the user's PATH; ``uv_in_home``: one already installed in
    ``~/.local/bin`` (not on the user's PATH), which the script finds first. ``template``: the
    project has this repository's ``vault_template/`` (setup then creates ``vault/``). Running
    again in the same ``tmp_path`` reuses the project, as a second run of setup does.
    """
    if platform.system() == "Windows":
        pytest.skip("setup.sh fixtures require POSIX executable bits and a Unix PATH")
    project = tmp_path / "project"
    (project / "scripts").mkdir(parents=True, exist_ok=True)
    shutil.copy2(SCRIPT, project / "scripts" / "setup.sh")
    if template and not (project / "vault_template").exists():
        shutil.copytree(ROOT / "vault_template", project / "vault_template")
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    tools = tmp_path / "tools"
    _executable(tools / "brew", FAKE_BREW)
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


def test_setup_installs_tools_with_a_package_manager_only() -> None:
    """CLAUDE.md, SOC-safe habits: never pipe a downloaded script into a shell."""
    text = SCRIPT.read_text(encoding="utf-8")
    assert "curl" not in text
    assert "| sh" not in text and "| bash" not in text
    assert "brew install uv" in text


@pytest.mark.skipif(platform.system() == "Windows", reason="requires POSIX paths for bash")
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


def test_setup_never_makes_the_example_preferences_live(tmp_path: Path) -> None:
    """Master_Resume / Applicant_Profile are copied from the examples, Job_Preferences.md is not
    (scout would scrape a fictional candidate's searches): the next steps say how to make it."""
    out = run_setup(tmp_path, uv_on_path=True, template=True)
    profile = tmp_path / "project" / "vault" / "01_Profile_Base"
    assert (profile / "Master_Resume.md").is_file()
    assert (profile / "Applicant_Profile.json").is_file()
    assert (profile / "Job_Preferences.example.md").is_file()
    assert not (profile / "Job_Preferences.md").exists()
    assert "求职偏好除外" in out
    lines = out.splitlines()
    steps = lines[lines.index("下一步") + 1 :]
    assert steps[1].startswith("  2. 写你自己的求职偏好（/scout 和晨报按它抓取岗位）")
    command = (
        "cp -n vault/01_Profile_Base/Job_Preferences.example.md "
        "vault/01_Profile_Base/Job_Preferences.md"
    )
    assert steps[2] == f"     {command}"
    assert steps[-1] == "  4. 运行：uv run landed doctor"
    # once the user made their own file, the step is gone (and setup never touches it)
    (profile / "Job_Preferences.md").write_text("---\ntype: job_preferences\n---\n", "utf-8")
    again = run_setup(tmp_path, uv_on_path=True, template=True)
    assert "写你自己的求职偏好" not in again
    assert (profile / "Job_Preferences.md").read_text(
        "utf-8"
    ) == "---\ntype: job_preferences\n---\n"


def _note_dirs() -> list[str]:
    match = re.search(r'^NOTE_DIRS="([^"]+)"$', SCRIPT.read_text(encoding="utf-8"), re.MULTILINE)
    assert match, "setup.sh no longer names the note folders in NOTE_DIRS"
    return match.group(1).split()


def _in_note_dir(relative: Path) -> bool:
    return any(part in _note_dirs() for part in relative.parts[:-1])


def test_every_note_folder_is_a_folder_of_the_template() -> None:
    """A renamed folder would silently bring the examples back on upgrade."""
    template = ROOT / "vault_template"
    for name in _note_dirs():
        assert [p for p in template.rglob(name) if p.is_dir()], name


def test_an_upgrade_never_puts_back_a_deleted_example(tmp_path: Path) -> None:
    """The first run copies the whole template, examples included; a second run (an upgrade)
    adds missing files outside the note folders and never an example the user deleted, and
    leaves the user's own notes and edited files alone."""
    first = run_setup(tmp_path, uv_on_path=True, template=True)
    assert "已用 vault_template/ 创建 vault/（含示例数据" in first
    template = tmp_path / "project" / "vault_template"
    vault = tmp_path / "project" / "vault"
    files = {p.relative_to(template) for p in template.rglob("*") if p.is_file()}
    assert all((vault / relative).is_file() for relative in files)

    # the user deletes the example notes, writes a note of their own, edits a dashboard file,
    # and loses two files outside the note folders
    examples = {r for r in files if _in_note_dir(r) and not r.name.startswith("_")}
    examples -= {Path("01_Profile_Base/STAR_Stories/STAR_Template.md")}
    assert len(examples) >= 10
    for relative in examples:
        (vault / relative).unlink()
    own = vault / "02_Jobs" / "2026-12-27_Contoso_Backend-Engineer.md"
    own.write_text("---\ntype: job\n---\n", encoding="utf-8")
    edited = vault / ".obsidian" / "app.json"
    edited.write_text("{}\n", encoding="utf-8")
    lost = [
        Path(".obsidian/snippets/landed.css"),
        Path("99_Attachments/Exports/.gitkeep"),
        Path("00_Dashboard/👋 从这里开始.md"),
    ]
    for relative in lost:
        (vault / relative).unlink()

    again = run_setup(tmp_path, uv_on_path=True, template=True)
    assert "删掉的不会再补回来" in again
    assert not any((vault / relative).exists() for relative in examples)
    assert all((vault / relative).is_file() for relative in lost)
    assert own.read_text(encoding="utf-8") == "---\ntype: job\n---\n"
    assert edited.read_text(encoding="utf-8") == "{}\n"
    assert (vault / "02_Jobs" / "_Job_Template.md").is_file()


def test_a_deleted_note_folder_comes_back_empty(tmp_path: Path) -> None:
    """A vault that lost whole note folders (02_Jobs too) is still an existing vault: the
    folders are created again, empty, and no example comes back anywhere."""
    run_setup(tmp_path, uv_on_path=True, template=True)
    vault = tmp_path / "project" / "vault"
    gone = [Path("02_Jobs"), Path("04_Interviews"), Path("01_Profile_Base/STAR_Stories")]
    for relative in gone:
        shutil.rmtree(vault / relative)
    example_company = vault / "03_Companies" / "Litware Cloud.md"
    example_company.unlink()

    again = run_setup(tmp_path, uv_on_path=True, template=True)
    assert "删掉的不会再补回来" in again
    for relative in gone:
        assert (vault / relative).is_dir(), relative
        assert not any((vault / relative).iterdir()), relative
    assert not example_company.exists()


def test_the_powershell_command_skips_the_same_folders() -> None:
    """DEPLOY_GUIDE's Windows command does what setup.sh does: the whole template for a new
    (empty) vault; once the vault has anything in it, every folder (`/XF *` copies none of the
    files) and then the files outside the note folders (robocopy /XD)."""
    guide = (ROOT / "docs" / "DEPLOY_GUIDE.md").read_text(encoding="utf-8")
    lines = [line for line in guide.splitlines() if "robocopy vault_template vault " in line]
    assert len(lines) >= 2, "the install (2.6) and upgrade (2.7) steps both copy the template"
    expected = (
        r"if (Test-Path vault\*) { robocopy vault_template vault /E /XF *; "
        "robocopy vault_template vault /E /XC /XN /XO /XD "
        + " ".join(_note_dirs())
        + " } else { robocopy vault_template vault /E /XC /XN /XO }"
    )
    assert all(line.strip() == expected for line in lines), lines
