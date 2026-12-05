#!/usr/bin/env python3
"""
taste_profile.py: Persistent self-learning interest & anti-boring filter for Inspiration Box.
Preserves negative signals when dismissed episodes are purged, boosts fresh news + practical
hands-on applications, and suppresses low-level micro-benchmarks / trivia across both
fresh_radar.py scoring and run_cloud_cycle.py topic selection.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path
from typing import Any

KIT_DIR = Path(os.environ.get("ULTRA_KIT_HOME", "/var/lib/ultra-runner"))
TASTE_PATH = KIT_DIR / "taste_profile.json"
STATE_PATH = KIT_DIR / "inspiration_3day_state.json"
FEEDBACK_PATHS = (
    Path(os.environ.get("BOX_FEEDBACK_PATH", "/var/lib/surprise-box/feedback.json")),
    KIT_DIR / "feedback_mirror.json",
)
TZ = dt.timezone(dt.timedelta(hours=8))

# Generic words that must NEVER become negative penalty tokens when an episode is dismissed
GENERIC_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "over", "under", "about", "using",
    "how", "why", "what", "when", "new", "via", "more", "than", "your", "our", "all", "are", "was",
    "ai", "llm", "gpt", "model", "models", "open", "code", "data", "api", "app", "web", "pro",
    "为什么", "为何", "怎么", "如何", "什么", "哪里", "多少", "一个", "一次", "一套", "一份", "第一",
    "模型", "大模型", "开源", "实测", "拆解", "真相", "大坑", "背后", "反而", "到底", "真的", "未必",
    "工具", "应用", "新闻", "资讯", "发布", "更新", "升级", "方案", "成本", "价格", "报价", "预算",
    "minimax", "openai", "google", "meta", "apple", "claude", "gemini", "qwen", "千问", "谷歌", "苹果",
    "自动化", "工作流", "实操", "效率", "模型拆解", "下载却要", "为何漏掉", "每秒截", "张图", "亿参数", "moe",
}

_NEWS_RE = re.compile(
    r"OpenAI|Anthropic|Claude|Gemini|Google|Meta|Nvidia|英伟达|Apple|SpaceX|DeepSeek|Qwen|千问|MiniMax|"
    r"Cursor|ComfyUI|Comfy|Grok|Perplexity|Figma|Vercel|Notion|发布|推出|上线|降价|涨价|定价|开源|"
    r"硬件|挂件|眼镜|芯片|收购|融资|合作|战略|生态|新模型|新功能|重磅|财报|裁员|外包",
    re.IGNORECASE,
)
_PRACTICAL_RE = re.compile(
    r"实操|落地|工作流|workflow|教程|上手|用法|怎么用|技巧|提效|效率|自动化|副业|变现|赚钱|报价|ROI|"
    r"省钱|值不值|替代|实战|指南|清单|模板|脚本|插件|skill|mcp|cli|agent|coding|编程|制片|剪辑|"
    r"设计|选型|避坑|对比评测|真实体验|产品|应用|工具链|桌面版|助手",
    re.IGNORECASE,
)
_BORING_RE = re.compile(
    r"decompression|checksum|lipschitz|merkle|microbenchmark|synthetic\s+benchmark|register\s+alloc|"
    r"camera\s+calibration|lens\s+calibration|unit\s+test\s+flak|syscall\s+overhead|vram\s+alloc|"
    r"kv\s*cache\s+offload|ssd\s+offload|safetensors\s+header|formal\s+verification\s+bound|"
    r"压缩解压|校验签名|签名取舍|误差上界|镜头标定|像素解码|固态硬盘|文件头|分片数|"
    r"截屏.*闪跳|备用码|球棒|拉上帘子|并发延迟|微观测速|底层内存|定理证明|形式化证明|排序率",
    re.IGNORECASE,
)
_ZH_TERM_RE = re.compile(r"[\u4e00-\u9fff]{2,5}")
_EN_TERM_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{2,}")

# Curated domain phrases extracted cleanly from Chinese headlines/tags
_SPECIFIC_ZH_CUES = (
    "固态硬盘", "页缓存", "截屏", "闪跳", "权重文件", "文件头", "签名", "压缩", "解压", "误差上界",
    "排序率", "镜头标定", "变焦", "像素解码", "备用码", "球棒", "回放放大", "拉上帘子", "并发延迟",
    "单测", "仿真", "搬箱", "搜图", "毛巾", "烛台", "编码器", "自由泳", "铁三", "代码审查",
    "工作流", "制片", "剪辑", "硬件", "挂件", "定价", "外包", "账单", "预算", "桌面", "实操",
    "代理", "多模态", "音频", "播客", "视频", "营销", "获客", "插件", "自动化", "副业",
)


def extract_taste_tokens(text: str, tags: list[str] | None = None) -> set[str]:
    """Extract discriminative domain tokens while filtering generic stopwords."""
    blob = f"{text or ''} {' '.join(tags or [])}"
    out: set[str] = set()
    for cue in _SPECIFIC_ZH_CUES:
        if cue in blob and cue not in GENERIC_STOPWORDS:
            out.add(cue)
    for t in (tags or []):
        ts = str(t or "").strip().lower()
        if 2 <= len(ts) <= 16 and ts not in GENERIC_STOPWORDS and not ts.startswith("槽位") and ts != "灵感盒":
            out.add(ts)
    for m in _EN_TERM_RE.findall(blob):
        w = m.lower()
        if len(w) >= 3 and w not in GENERIC_STOPWORDS and not w.isdigit():
            out.add(w)
    # Also grab short 2-3 char Chinese chunks from tags or colon-separated topic segments
    for seg in re.split(r"[\s，,。：:？?！!、（）()“”\"'—\-]+", str(text or "")):
        if 2 <= len(seg) <= 4 and _ZH_TERM_RE.fullmatch(seg) and seg not in GENERIC_STOPWORDS:
            out.add(seg)
    return out


def _empty_profile() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "updated_at": "",
        "focus_statement": "聚焦前沿新新闻资讯（AI/科技/商业/硬件动态）与可直接落地的实操应用、工作流与算账，严拒枯燥底层微基准与窄学术琐碎。",
        "dismissed_history": [],
        "liked_history": [],
        "negative_tokens": {},
        "positive_tokens": {},
    }


def load_profile() -> dict[str, Any]:
    if TASTE_PATH.is_file():
        try:
            d = json.loads(TASTE_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                base = _empty_profile()
                base.update(d)
                return base
        except Exception:
            pass
    return _empty_profile()


def save_profile(profile: dict[str, Any]) -> None:
    profile["updated_at"] = dt.datetime.now(TZ).isoformat(timespec="seconds")
    TASTE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = TASTE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, TASTE_PATH)


def _rebuild_token_weights(profile: dict[str, Any]) -> None:
    neg: dict[str, int] = {}
    pos: dict[str, int] = {}
    for row in (profile.get("dismissed_history") or [])[-80:]:
        toks = extract_taste_tokens(
            f"{row.get('topic', '')} {row.get('short_title', '')} {row.get('summary', '')}",
            row.get("tags") or [],
        )
        for t in toks:
            if _NEWS_RE.fullmatch(t) or _PRACTICAL_RE.fullmatch(t):
                continue
            neg[t] = max(-28, neg.get(t, 0) - 9)
    for row in (profile.get("liked_history") or [])[-60:]:
        w = 10 if row.get("rating") == "deep" else 6
        toks = extract_taste_tokens(
            f"{row.get('topic', '')} {row.get('short_title', '')} {row.get('note', '')}",
            row.get("tags") or [],
        )
        for t in toks:
            pos[t] = min(20, pos.get(t, 0) + w)
    profile["negative_tokens"] = neg
    profile["positive_tokens"] = pos


def record_dismissal(
    run_number: int,
    topic: str,
    *,
    short_title: str = "",
    tags: list[str] | None = None,
    pillar: str = "",
    slot: str = "",
    summary: str = "",
    dismissed_at: str = "",
) -> dict[str, Any]:
    prof = load_profile()
    hist = list(prof.get("dismissed_history") or [])
    by_rn = {int(x.get("run_number") or 0): i for i, x in enumerate(hist) if int(x.get("run_number") or 0) > 0}
    entry = {
        "run_number": int(run_number),
        "topic": str(topic or "").strip(),
        "short_title": str(short_title or "").strip(),
        "tags": list(tags or [])[:8],
        "pillar": str(pillar or "").strip(),
        "slot": str(slot or "").strip(),
        "summary": str(summary or "").strip()[:140],
        "dismissed_at": dismissed_at or dt.datetime.now(TZ).isoformat(timespec="seconds"),
    }
    if int(run_number) > 0 and int(run_number) in by_rn:
        hist[by_rn[int(run_number)]] = entry
    elif entry["topic"] and not any(x.get("topic") == entry["topic"] for x in hist):
        hist.append(entry)
    elif int(run_number) > 0:
        hist.append(entry)
    prof["dismissed_history"] = hist[-120:]
    _rebuild_token_weights(prof)
    save_profile(prof)
    return prof


def sync_from_state_and_feedback() -> dict[str, Any]:
    """Bootstrap/refresh taste_profile.json from state.purged_topics + active feedback.json."""
    prof = load_profile()
    state = json.loads(STATE_PATH.read_text(encoding="utf-8")) if STATE_PATH.is_file() else {}
    runs = state.get("runs") or []
    by_rn = {int(r.get("run_number") or 0): r for r in runs if isinstance(r, dict)}

    # 1. Absorb purged_topics so deleted episodes never lose their negative signal
    hist = list(prof.get("dismissed_history") or [])
    known_topics = {str(x.get("topic") or "").strip() for x in hist}
    purged_runs = list(state.get("purged_runs") or [])
    purged_topics = list(state.get("purged_topics") or [])
    for idx, tp in enumerate(purged_topics):
        t_clean = str(tp or "").strip()
        if t_clean and t_clean not in known_topics:
            rn_guess = int(purged_runs[idx]) if idx < len(purged_runs) and str(purged_runs[idx]).isdigit() else 0
            hist.append({
                "run_number": rn_guess,
                "topic": t_clean,
                "short_title": "",
                "tags": [],
                "pillar": "",
                "slot": "",
                "summary": "",
                "dismissed_at": dt.datetime.now(TZ).isoformat(timespec="seconds"),
            })
            known_topics.add(t_clean)

    # 2. Absorb active feedback.json (spark/deep/dismiss)
    fb_items: dict[str, Any] = {}
    for fp in FEEDBACK_PATHS:
        if fp.is_file():
            try:
                raw = json.loads(fp.read_text(encoding="utf-8"))
                items = raw.get("items") if isinstance(raw, dict) and isinstance(raw.get("items"), dict) else raw
                if isinstance(items, dict):
                    fb_items = items
                    break
            except Exception:
                pass

    liked = []
    for k, info in fb_items.items():
        if not isinstance(info, dict):
            continue
        rn = int(info.get("run_number") or (int(k) if str(k).isdigit() else 0))
        rating = str(info.get("rating") or "").strip().lower()
        r_obj = by_rn.get(rn) or {}
        tp = str(r_obj.get("topic") or "").strip()
        if rating == "dismiss" and tp and tp not in known_topics:
            hist.append({
                "run_number": rn,
                "topic": tp,
                "short_title": "",
                "tags": [],
                "pillar": "",
                "slot": str(r_obj.get("slot") or ""),
                "summary": "",
                "dismissed_at": str(info.get("updated_at") or ""),
            })
            known_topics.add(tp)
        elif rating in ("spark", "deep") and tp:
            liked.append({
                "run_number": rn,
                "topic": tp,
                "rating": rating,
                "note": str(info.get("note") or ""),
                "updated_at": str(info.get("updated_at") or ""),
            })

    prof["dismissed_history"] = hist[-120:]
    if liked:
        prof["liked_history"] = liked[-80:]
    _rebuild_token_weights(prof)
    save_profile(prof)
    return prof


def score_signal(sig: dict[str, Any], profile: dict[str, Any] | None = None) -> tuple[int, list[str]]:
    """Compute editorial + personal taste score adjustment for a radar candidate."""
    if sig.get("tier") == "user_vip":
        return 0, ["vip"]
    prof = profile if profile is not None else load_profile()
    blob = f"{sig.get('title', '')} {sig.get('summary', '')} {sig.get('source_name', '')}"
    adj = 0
    reasons: list[str] = []

    has_news = bool(_NEWS_RE.search(blob))
    has_practical = bool(_PRACTICAL_RE.search(blob))
    if has_news:
        adj += 8
        reasons.append("news:+8")
    if has_practical:
        adj += 10
        reasons.append("practical:+10")
    if _BORING_RE.search(blob):
        adj -= 26
        reasons.append("boring:-26")
    if str(sig.get("tier") or "") in ("arxiv", "hf_papers") and not has_practical:
        adj -= 12
        reasons.append("pure_paper:-12")

    toks = extract_taste_tokens(blob)
    neg_map = prof.get("negative_tokens") or {}
    pos_map = prof.get("positive_tokens") or {}
    neg_hits = [t for t in toks if t in neg_map]
    pos_hits = [t for t in toks if t in pos_map]
    if neg_hits:
        pen = max(-32, sum(int(neg_map[t]) for t in neg_hits))
        adj += pen
        reasons.append(f"dismiss_match({','.join(neg_hits[:3])}):{pen}")
    if pos_hits:
        bon = min(20, sum(int(pos_map[t]) for t in pos_hits))
        adj += bon
        reasons.append(f"like_match({','.join(pos_hits[:3])}):+{bon}")
    return max(-48, min(32, adj)), reasons


def build_prompt_taste_block() -> str:
    """Compact dynamic taste memory block injected into run_cloud_cycle.py prompt."""
    prof = load_profile()
    avoid = [str(x.get("topic") or "").strip() for x in (prof.get("dismissed_history") or [])[-15:] if x.get("topic")]
    liked = [str(x.get("topic") or "").strip() for x in (prof.get("liked_history") or [])[-8:] if x.get("topic")]
    neg_top = sorted((prof.get("negative_tokens") or {}).items(), key=lambda kv: kv[1])[:16]
    neg_words = [k for k, _ in neg_top]
    lines = [
        "【用户长期兴趣信道与避雷画像（持续自学习，务必严守）】",
        f"- 核心关注：{prof.get('focus_statement')}",
        "- 品牌名纠偏：凡提及自家视频/图像工作台，统一写「飞幕」（严禁写「飞木」）。",
    ]
    if avoid:
        lines.append("- 用户已划掉删除的题材（明确不感兴趣，同类方向严禁再选再写）：" + "；".join(avoid[-12:]))
    if neg_words:
        lines.append("- 已触发划掉的高频避雷词：" + "、".join(neg_words))
    if liked:
        lines.append("- 用户标星/深挖过的偏好锚点（可优先靠拢此类切口）：" + "；".join(liked))
    return "\n".join(lines)


if __name__ == "__main__":
    p = sync_from_state_and_feedback()
    print(json.dumps({
        "ok": True,
        "dismissed_count": len(p.get("dismissed_history") or []),
        "liked_count": len(p.get("liked_history") or []),
        "negative_tokens_count": len(p.get("negative_tokens") or {}),
        "top_negative": sorted((p.get("negative_tokens") or {}).items(), key=lambda kv: kv[1])[:12],
        "top_positive": sorted((p.get("positive_tokens") or {}).items(), key=lambda kv: -kv[1])[:12],
    }, ensure_ascii=False, indent=2))
