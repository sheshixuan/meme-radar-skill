#!/usr/bin/env bash
# 更新并验证 meme-radar 技能到指定宿主,供以后一键复用。
#
# 用法:
#   scripts/update-and-verify.sh [<repo-root>] [<host>]
#     <repo-root>  仓库根目录(默认:本脚本所在目录的上一级,即仓库根)
#     <host>       目标宿主,可选 codex|claude|dsh,默认 dsh
#
# 行为:
#   1) 若目标技能已存在,先备份(带 UTC 时间戳的 .pre 目录),再安装;
#   2) 用仓库自带的 scripts/install_skill.py 安装;
#   3) 本地校验(SKILL.md 存在 + version 可读);
#   4) 在 DexScreener 可达时做 hot/scan 联网回归(不可达则跳过,不算失败);
#   5) 任一环节失败则回滚备份并退出非零。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="${1:-$(dirname "$SCRIPT_DIR")}"
HOST="${2:-dsh}"

SKILL_SRC="$REPO_ROOT/skills/meme-radar"
INSTALLER="$REPO_ROOT/scripts/install_skill.py"
case "$HOST" in
  dsh)    TARGET="$HOME/.dsh/skills/meme-radar" ;;
  claude) TARGET="$HOME/.claude/skills/meme-radar" ;;
  codex)  TARGET="$HOME/.agents/skills/meme-radar" ;;
  *) echo "error: unsupported host: $HOST (expected codex|claude|dsh)" >&2; exit 2 ;;
esac

echo "== 校验来源 =="
[ -f "$SKILL_SRC/SKILL.md" ] || { echo "error: skill payload missing: $SKILL_SRC" >&2; exit 2; }
[ -f "$INSTALLER" ]         || { echo "error: installer missing: $INSTALLER" >&2; exit 2; }

echo "== 备份旧安装(如存在) =="
BACKUP=""
BACKUP_ROOT="$HOME/.cache/meme-radar-backups"
if [ -e "$TARGET" ] || [ -L "$TARGET" ]; then
  mkdir -p "$BACKUP_ROOT"
  BACKUP="$BACKUP_ROOT/meme-radar.$HOST.pre-$(date -u +%Y%m%dT%H%M%SZ)"
  mv "$TARGET" "$BACKUP"
  echo "backed up -> $BACKUP"
fi

rollback() {
  echo "error: install/verify failed; restoring backup" >&2
  if [ -n "$BACKUP" ] && [ ! -e "$TARGET" ] && [ ! -L "$TARGET" ]; then
    mv "$BACKUP" "$TARGET" && echo "restored -> $TARGET"
  fi
}

echo "== 安装(host=$HOST) =="
if ! python3 "$INSTALLER" --host "$HOST" --mode copy; then
  rollback; exit 1
fi

echo "== 本地校验 =="
[ -f "$TARGET/SKILL.md" ] || { rollback; echo "error: SKILL.md missing after install" >&2; exit 1; }
VERSION="$(sed -n 's/^[[:space:]]*version:[[:space:]]*//p' "$TARGET/SKILL.md" | tr -d '"' | head -1)"
if [ -z "$VERSION" ]; then
  rollback; echo "error: cannot read version from SKILL.md" >&2; exit 1
fi
echo "installed skill version: $VERSION"
[ -f "$TARGET/scripts/meme_radar.py" ] || { rollback; echo "error: bundled script missing" >&2; exit 1; }

echo "== 联网回归(网络不可达则跳过) =="
if curl -fsS -m 10 -o /dev/null "https://api.dexscreener.com/latest/dex/search?q=niulai" 2>/dev/null; then
  python3 "$TARGET/scripts/meme_radar.py" hot --state none --json >/dev/null \
    && echo "hot : ok(live)"
  python3 "$TARGET/scripts/meme_radar.py" scan --kw niulai --min-liq 5000 --json >/dev/null \
    && echo "scan: ok(live)"
else
  echo "网络不可达,跳过 hot/scan 联网回归(本地校验已完成)"
fi

echo "== DONE: 更新并验证通过(备份: ${BACKUP:-无}) =="
