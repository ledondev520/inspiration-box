#!/usr/bin/env bash
# Inspiration Box turnkey local launcher.
# Usage: ./start.sh  (optional env: BOX_PORT=8780 BOX_PASSCODE=demo1234 BOX_DATA_DIR=./data)
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${BOX_DATA_DIR:-$ROOT_DIR/data}"
PORT="${BOX_PORT:-8780}"
HOST="${BOX_HOST:-127.0.0.1}"
PASSCODE="${BOX_PASSCODE:-demo1234}"

mkdir -p "$DATA_DIR/published/media" "$DATA_DIR/feeds"

if [ ! -f "$DATA_DIR/published/manifest.json" ]; then
  cat > "$DATA_DIR/published/manifest.json" <<'JSON'
{
  "meta": {
    "updated_at": "2026-12-05T12:00:00+08:00",
    "version": "oss-quickstart"
  },
  "items": [
    {
      "run_number": 1,
      "title": "用 100 美元 GCP 开发者抵扣金，搭一套 24/7 自动运转的个人 AI 信息站",
      "short_title": "100 美元 GCP 抵扣金怎么搭 24/7 信息站？",
      "summary": "Vertex AI gemini-4-neon 撰稿 + Nano Banana 2.1 杂志封面 + Colab 无头 GPU 实验室，全链路月费控制在开发者抵扣金以内。",
      "pillar": "ai",
      "slot": "ai",
      "date": "2026-12-05",
      "published_at": "2026-12-05T12:00:00+08:00",
      "writer": "vertex-gemini-4-neon",
      "cover_source": "none",
      "for_you_one": "把零散订阅与算力权益串成全自动知识资产管线，告别每天刷垃圾信息流。",
      "body_md": "## 核心判断\n\n大多数人买了 Google AI Ultra 或拿了 GCP 抵扣金，却只拿来网页聊天。把 Vertex AI 双项目池、Colab GPU 与定时雷达串起来，每月 50 多美元就能稳定产出 200+ 期高密度信息卡片。\n\n## 下一步动作\n\n1. 复制 `deploy/env.example` 与 `deploy/vertex-pool.json.example`，填入你自己的 GCP 项目与 Vertex API Key。\n2. 运行 `python3 pipeline/fresh_radar.py` 验证热点雷达。\n3. 结合 `colab/colab_obsidian_starmap.py` 在 Colab L4/A100 上构建本地知识星图。"
    },
    {
      "run_number": 2,
      "title": "为什么多源热点雷达必须配上「划掉即学习」的负反馈画像？",
      "short_title": "热点雷达如何靠「划掉」越用越准？",
      "summary": "不带负反馈的聚合站三天就会沦为噪音垃圾场；把每次划掉沉淀为品味画像，10 分钟撤销缓冲后自动全链路清理。",
      "pillar": "decision",
      "slot": "decision",
      "date": "2026-12-05",
      "published_at": "2026-12-05T09:00:00+08:00",
      "writer": "vertex-gemini-4-neon",
      "cover_source": "none",
      "for_you_one": "让信息源围着你的真实兴趣收敛，而不是靠算法喂焦虑。",
      "body_md": "## 机制拆解\n\n- **10 分钟误触保护**：划掉条目先进入暂存，防止手滑误删。\n- **自动全链路清理**：`pipeline/purge_dismissed.py` 定时从站点、清单、Drive 与 Obsidian 同步清除。\n- **长期品味沉淀**：`pipeline/taste_profile.py` 提取高频厌恶词并加权实用实操与热点新闻，反哺下一轮雷达初筛与写稿。"
    }
  ]
}
JSON
fi

echo "[inspiration-box] Starting local server on http://${HOST}:${PORT}"
echo "[inspiration-box] Passcode: ${PASSCODE}  (override via BOX_PASSCODE=...)"
echo "[inspiration-box] Data dir: ${DATA_DIR}"

exec env \
  BOX_HOST="$HOST" \
  BOX_PORT="$PORT" \
  BOX_DATA_DIR="$DATA_DIR" \
  BOX_PASSCODE="$PASSCODE" \
  python3 "$ROOT_DIR/web/server.py"
