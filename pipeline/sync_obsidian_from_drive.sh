#!/usr/bin/env bash
# Lightweight pull-only sync: pulls cloud-generated Markdown notes, canvases, prototypes, JSON quizzes
# from 30 TB Google Drive into local Obsidian 00-每日惊喜盒/ whenever MacBook Air is awake (zero CPU when asleep).
set -euo pipefail

RCLONE_BIN="${RCLONE_BIN:-/opt/homebrew/bin/rclone}"
REMOTE="${SBOX_DRIVE_NOTES_REMOTE:-gdrive:ai-workspace/surprise-box-notes}"
VAULT_ROOT="${ULTRA_VAULT_ROOT:-$HOME/ObsidianVault}"
DEST="$VAULT_ROOT/00-每日惊喜盒"

if [ ! -x "$RCLONE_BIN" ] || [ ! -d "$DEST" ]; then
  exit 0
fi

# --update skips overwriting newer local files; heavy media stays on 30 TB Drive / web gallery
"$RCLONE_BIN" copy "$REMOTE" "$DEST" \
  --update --fast-list \
  --exclude "*.mp4" --exclude "*.mp3" --exclude "*.pptx" --exclude "*.pdf" \
  --transfers 4 --checkers 8 --log-level ERROR

# Prune locally any episodes permanently purged after owner dismissed ("划掉") them
PURGED_TMP="/tmp/box_purged_runs_$$.json"
if "$RCLONE_BIN" copyto "$REMOTE/feeds/purged_runs.json" "$PURGED_TMP" --log-level ERROR 2>/dev/null; then
  python3 - "$DEST" "$PURGED_TMP" <<'PY' || true
import json, re, shutil, sys
from pathlib import Path
dest = Path(sys.argv[1])
runs = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")).get("runs") or []
for rn in runs:
    pat = re.compile(rf"^r0*{int(rn)}(?:[-_.]|$)", re.IGNORECASE)
    for sub in ("", "图卡", "音频", "视频", "题库", "原型", "素材"):
        d = dest / sub if sub else dest
        if not d.is_dir(): continue
        for p in d.iterdir():
            if pat.match(p.name):
                if p.is_dir(): shutil.rmtree(p, ignore_errors=True)
                else: p.unlink(missing_ok=True)
PY
  rm -f "$PURGED_TMP"
fi

# Bridge today's Mac AI-早报 (~33 KB) up to Drive so VPS fresh_radar can include your curated daily signals
DAILY_BRIEF_DIR="$VAULT_ROOT/01-素材库/AI早报"
LATEST_BRIEF="$(ls -1t "$DAILY_BRIEF_DIR"/*-AI-早报.md 2>/dev/null | head -n 1 || true)"
if [ -n "$LATEST_BRIEF" ] && [ -f "$LATEST_BRIEF" ]; then
  BRIEF_SIG_FILE="/tmp/box_ai_daily_brief.sig"
  CUR_SIG="$(stat -f '%m:%z' "$LATEST_BRIEF" 2>/dev/null || stat -c '%Y:%s' "$LATEST_BRIEF" 2>/dev/null || echo '')"
  CUR_SIG="${LATEST_BRIEF}|${CUR_SIG}"
  PREV_SIG="$(cat "$BRIEF_SIG_FILE" 2>/dev/null || echo '')"
  if [ "$CUR_SIG" != "$PREV_SIG" ]; then
    if "$RCLONE_BIN" copyto "$LATEST_BRIEF" "$REMOTE/feeds/ai-daily-latest.md" --log-level ERROR; then
      printf '%s\n' "$CUR_SIG" > "$BRIEF_SIG_FILE"
    fi
  fi
fi
