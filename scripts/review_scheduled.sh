#!/usr/bin/env bash
# 每 6 小时自动回溯 runlog 命中率, 把简报写入 reports/ 存档。
set -euo pipefail
SKILL=/Users/sheshixuan/.dsh/skills/meme-radar/scripts/meme_radar.py
OUT=/Users/sheshixuan/.dsh/meme-radar/reports
TS=$(date -u +%Y%m%dT%H%M%SZ)
python3 "$SKILL" runlog --action review --limit 30 --out "$OUT/runlog-review-$TS.md"
echo "[review $TS] done -> runlog-review-$TS.md"
