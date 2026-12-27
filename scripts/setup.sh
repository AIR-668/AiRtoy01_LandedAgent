#!/usr/bin/env bash
# Landed Agent 首次安装：可以重复运行，不需要 sudo，不删除任何文件。
# 用法：bash scripts/setup.sh
set -euo pipefail

case "${1:-}" in
  -h|--help) sed -n '2,3p' "$0"; exit 0 ;;
esac

cd "$(dirname "${BASH_SOURCE[0]}")/.."
ROOT="$(pwd)"

if [ -t 1 ]; then
  GREEN=$'\033[32m'; RED=$'\033[31m'; YELLOW=$'\033[33m'; BOLD=$'\033[1m'; RESET=$'\033[0m'
else
  GREEN=""; RED=""; YELLOW=""; BOLD=""; RESET=""
fi
ok() { echo "${GREEN}✓${RESET} $*"; }
warn() { echo "${YELLOW}!${RESET} $*"; }
fail() { echo "${RED}✗${RESET} $*"; exit 1; }

# Remember the caller's PATH: if uv ends up in a folder it does not search, the next steps say how
# to add it (every later command in this script finds uv either way).
USER_PATH="$PATH"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

# 1. uv ------------------------------------------------------------------------------------
if command -v uv >/dev/null 2>&1; then
  ok "已找到 uv（$(uv --version)）"
else
  # Package managers only, never a downloaded install script (CLAUDE.md, SOC-safe habits).
  command -v brew >/dev/null 2>&1 \
    || fail "没有找到 uv。修复：先安装 Homebrew（https://brew.sh），再运行 brew install uv，然后重新运行本脚本（详见 docs/DEPLOY_GUIDE.md）。"
  warn "没有找到 uv，正在用 Homebrew 安装（brew install uv）"
  brew install uv || fail "uv 安装失败。修复：手动运行 brew install uv 后重新运行。"
  export PATH="$HOME/.local/bin:$PATH"
  command -v uv >/dev/null 2>&1 || fail "装好后仍找不到 uv。修复：打开一个新终端，或把 ~/.local/bin 加进 PATH，然后重新运行。"
  ok "uv 已安装"
fi

# 2. dependencies --------------------------------------------------------------------------
uv sync --all-extras || fail "依赖安装失败（uv sync）。修复：检查网络，并确认有 Python 3.11 或更新的版本（uv python install 3.12）。"
ok "Python 依赖已同步"

# 3. Playwright Chromium -------------------------------------------------------------------
if uv run playwright install chromium; then
  ok "Playwright Chromium 已安装"
else
  warn "Playwright Chromium 安装失败。修复：稍后运行 'uv run playwright install chromium'；备用的 PDF 渲染和浏览器辅助投递都要用它。"
fi

# 4. vault ---------------------------------------------------------------------------------
# The folders that hold the user's own notes. The template's examples in them (fictional jobs,
# companies, interview prep, a briefing, STAR stories) are copied only when the vault is created:
# a later run (an upgrade) never puts back an example the user deleted. The PowerShell command in
# docs/DEPLOY_GUIDE.md skips the same folders (tests/test_setup_script.py keeps the two in step).
NOTE_DIRS="02_Jobs 03_Companies 04_Interviews 05_Daily_Briefings STAR_Stories"

# Copy into $2 whatever it lacks from $1, never overwriting. A NOTE_DIRS folder is created when
# missing, but nothing is copied into it.
copy_missing() {
  local src="$1" dst="$2" entry name
  mkdir -p "$dst"
  for entry in "$src"/* "$src"/.[!.]*; do
    [ -e "$entry" ] || continue
    name="$(basename "$entry")"
    if [ -d "$entry" ]; then
      case " $NOTE_DIRS " in *" $name "*) mkdir -p "$dst/$name"; continue ;; esac
      copy_missing "$entry" "$dst/$name"
    elif [ ! -e "$dst/$name" ] && [ ! -L "$dst/$name" ]; then
      cp "$entry" "$dst/$name"
    fi
  done
}

if [ -d vault_template ]; then
  # A vault with anything in it exists already (even when a note folder was deleted).
  if [ -n "$(ls -A vault 2>/dev/null)" ]; then
    copy_missing vault_template vault
    ok "已用 vault_template/ 补齐 vault/（已有的文件不动；示例岗位、公司、面试准备、晨报和 STAR 故事只在第一次创建 vault 时复制，删掉的不会再补回来）"
  else
    mkdir -p vault
    cp -Rn vault_template/. vault/ 2>/dev/null || true
    ok "已用 vault_template/ 创建 vault/（含示例数据：虚构的岗位、公司、面试准备、晨报和 STAR 故事，不需要时可以删掉）"
  fi
  PROFILE_DIR="vault/01_Profile_Base"
  if [ -d "$PROFILE_DIR" ]; then
    created=0
    while IFS= read -r -d '' example; do
      target="${example/.example./.}"
      # Job_Preferences.md is never copied: /scout and the morning brief would scrape with the
      # example's searches (a fictional candidate). The next steps say how to create it.
      [ "$(basename "$example")" = "Job_Preferences.example.md" ] && continue
      if [ "$target" != "$example" ] && [ ! -e "$target" ]; then
        cp "$example" "$target"
        created=$((created + 1))
      fi
    done < <(find "$PROFILE_DIR" -type f \( -name '*.example.md' -o -name '*.example.json' \) -print0)
    ok "个人资料文件已就绪（新复制了 $created 份 *.example.*，求职偏好除外；请改成你的真实信息）"
  else
    warn "vault/ 里没有 $PROFILE_DIR。修复：确认 vault_template/01_Profile_Base 存在。"
  fi
else
  warn "没有找到 vault_template/，跳过创建 vault。修复：git pull 后重新运行 scripts/setup.sh。"
fi

# 5. .env ----------------------------------------------------------------------------------
if [ -f .env ]; then
  ok ".env 已存在（没有改动）"
elif [ -f .env.example ]; then
  cp .env.example .env
  chmod 600 .env
  ok "已用 .env.example 创建 .env（chmod 600）；请填写你的 Key"
else
  warn "没有 .env.example，无法创建 .env。"
fi

# 6. pre-commit ----------------------------------------------------------------------------
if [ -d .git ] || git rev-parse --git-dir >/dev/null 2>&1; then
  hooks_path="$(git config --get core.hooksPath || true)"
  if [ -n "$hooks_path" ]; then
    warn "已设置 core.hooksPath（$hooks_path），跳过安装 pre-commit。修复：取消这个设置（git config --unset core.hooksPath），或手动把 pre-commit 接进你的 hooks。"
  elif uv run pre-commit install; then
    ok "pre-commit 钩子已安装"
  else
    warn "pre-commit 安装失败。修复：手动运行 'uv run pre-commit install'。"
  fi
else
  warn "这里不是 git 仓库，跳过安装 pre-commit。"
fi

# 7. pango (WeasyPrint) --------------------------------------------------------------------
if { command -v pkg-config >/dev/null 2>&1 && pkg-config --exists pango; } \
  || { command -v brew >/dev/null 2>&1 && brew list pango >/dev/null 2>&1; }; then
  ok "已找到 pango（可以用 WeasyPrint 生成 PDF）"
else
  warn "没有找到 pango。修复：brew install pango。没有它时，简历 PDF 改用 Playwright Chromium 生成（RESUME_RENDERER=auto）。"
fi

# Next steps -------------------------------------------------------------------------------
# A hint only when the user's own PATH has no uv at all (`hash -r`: this shell already ran uv).
uv_dir="$(dirname "$(command -v uv)")"
uv_hint=""
if [ -z "$(hash -r; PATH="$USER_PATH" command -v uv || true)" ]; then
  uv_hint="${uv_dir/#"$HOME"/\$HOME}"
fi
if [ "$(uname -s)" = "Darwin" ]; then bash_rc="~/.bash_profile"; else bash_rc="~/.bashrc"; fi

echo
echo "${BOLD}下一步${RESET}"
step=1
if [ -n "$uv_hint" ]; then
  echo "  ${step}. 把 uv 加进 PATH：uv 装在 ${uv_hint}，当前终端还找不到它。"
  echo "     按你用的 shell 复制一行运行："
  echo "     zsh：  echo 'export PATH=\"${uv_hint}:\$PATH\"' >> ~/.zshrc && source ~/.zshrc"
  echo "     bash： echo 'export PATH=\"${uv_hint}:\$PATH\"' >> ${bash_rc} && source ${bash_rc}"
  step=$((step + 1))
fi
echo "  ${step}. 用 Obsidian 打开 ${ROOT}/vault，启用 Dataview、Kanban 和 Tasks 插件。"
step=$((step + 1))
PREFS="vault/01_Profile_Base/Job_Preferences.md"
PREFS_EXAMPLE="vault/01_Profile_Base/Job_Preferences.example.md"
if [ -f "$PREFS_EXAMPLE" ] && [ ! -e "$PREFS" ]; then
  echo "  ${step}. 写你自己的求职偏好（/scout 和晨报按它抓取岗位）：复制示例，再改关键词、城市和签证情况。"
  echo "     cp -n ${PREFS_EXAMPLE} ${PREFS}"
  step=$((step + 1))
fi
echo "  ${step}. 填写 .env（OPENAI_API_KEY 等，每个 Key 都可以不填），并修改 vault/01_Profile_Base/。"
step=$((step + 1))
echo "  ${step}. 运行：uv run landed doctor"
