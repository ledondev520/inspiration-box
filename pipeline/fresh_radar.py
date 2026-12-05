#!/usr/bin/env python3
"""3-Tier Incremental Fresh Radar for Inspiration Box (AIHOT + HN + arXiv + Weir X/Reddit + Legacy Starmap).

Maintains a deduplicated, 10-day rolling pool of fresh signals under KIT_DIR/feeds/fresh_radar.json
with strict zero-bloat rate limits, Weir credit guardrails, and Obsidian legacy-note collision matching.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

TZ = dt.timezone(dt.timedelta(hours=8))
SCRIPT_DIR = Path(__file__).resolve().parent
KIT_DIR = Path(os.environ.get("ULTRA_KIT_HOME", str(Path.home() / ".ultra-kit"))).expanduser()
VAULT_ROOT = Path(
    os.environ.get(
        "ULTRA_VAULT_ROOT",
        "~/ObsidianVault",
    )
).expanduser()
BOX_FOLDER = VAULT_ROOT / "00-每日惊喜盒"
FEEDS_DIR = KIT_DIR / "feeds"
RADAR_PATH = FEEDS_DIR / "fresh_radar.json"
PRICES_MD_PATH = FEEDS_DIR / "aihot_prices_latest.md"
CORPUS_PATH = KIT_DIR / "colab_starmap_out" / "sanitized_corpus.json"
STATE_PATH = KIT_DIR / "inspiration_3day_state.json"
FEEDBACK_PATHS = (
    Path("/var/lib/surprise-box/feedback.json"),
    KIT_DIR / "box_feedback_mirror.json",
)
GUEST_SIGNALS_PATHS = (
    Path("/var/lib/surprise-box/guest_signals.json"),
    KIT_DIR / "surprise-box" / "private" / "guest_signals.json",
)
_ENV_SPARKS = os.environ.get("USER_SPARKS_PATH", "").strip()
USER_SPARKS_PATHS = tuple(
    p for p in (
        Path(_ENV_SPARKS) if _ENV_SPARKS else None,
        Path("/var/lib/surprise-box/sparks.json"),
        KIT_DIR / "surprise-box" / "private" / "sparks.json",
    ) if p is not None
)
RADAR_MD_OUT = BOX_FOLDER / "素材" / "00-实时增量雷达池.md"

AIHOT_UA = "aihot-api/2.0.0"
DEFAULT_UA = "surprise-box-radar/1.0"
WEIR_MIN_CREDITS = int(os.environ.get("WEIR_MIN_CREDITS", "600"))
WEIR_INTERVAL_HOURS = float(os.environ.get("WEIR_INTERVAL_HOURS", "6"))
RETENTION_DAYS = int(os.environ.get("RADAR_RETENTION_DAYS", "10"))

WEIR_X_QUERIES = [
    {"tag": "indie_money", "query": "micro-SaaS pricing revenue", "minLikes": 50},
    {"tag": "ai_eng", "query": "AI agent production latency cost", "minLikes": 60},
    {"tag": "oss_ai", "query": "open source local LLM quantization", "minLikes": 50},
    {"tag": "product_growth", "query": "SaaS retention onboarding experiment", "minLikes": 50},
]
WEIR_SUBREDDITS = ["SaaS", "LocalLLaMA", "SideProject", "MachineLearning"]

STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "your", "into", "about", "what", "when", "where",
    "why", "how", "are", "was", "were", "have", "has", "not", "but", "can", "you", "new", "show", "ask",
    "using", "via", "more", "than", "over", "after", "under", "into", "out", "all", "its", "our", "they",
    "http", "https", "www", "com", "org", "github", "news", "blog", "post", "2025", "2026",
    "我们", "你们", "他们", "这个", "那个", "什么", "怎么", "为什么", "可以", "如何", "一个", "没有", "已经", "通过", "进行", "基于", "最新", "发布",
})


def _now() -> dt.datetime:
    return dt.datetime.now(TZ)


def _http_get(url: str, headers: dict[str, str], timeout: int = 18) -> bytes:
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return raw


def _http_post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: int = 18) -> dict[str, Any]:
    h = dict(headers)
    h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=h, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8"))


def _sig_id(url: str, fallback: str) -> str:
    key = (url or "").strip().lower().rstrip("/") or fallback.strip().lower()
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _clean_text(s: Any, limit: int = 260) -> str:
    txt = re.sub(r"[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0000200D\U0000FE0F]+", "", str(s or ""))
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:limit]


def _tokenize(text: str) -> set[str]:
    en = {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9_+-]{2,20}", text or "") if w.lower() not in STOPWORDS}
    zh = {w for w in re.findall(r"[\u4e00-\u9fff]{2,4}", text or "") if w not in STOPWORDS}
    return en | zh


def _find_weir_key() -> str:
    env_k = os.environ.get("WEIR_API_KEY", "").strip()
    if env_k:
        return env_k
    for p in (
        Path(os.environ.get("WEIR_CONFIG_PATH", "")),
        Path("/etc/ultra-runner/weir/config.json"),
        Path.home() / ".config" / "weir" / "config.json",
    ):
        if str(p) and p.is_file():
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                k = str(d.get("apiKey") or d.get("api_key") or d.get("token") or "").strip()
                if k:
                    return k
            except Exception:
                pass
    return ""


def fetch_aihot() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fetch official AIHOT JSON v1 hot-topics, latest items, and daily lead (gzip required)."""
    headers = {"User-Agent": AIHOT_UA, "Accept-Encoding": "gzip"}
    signals: list[dict[str, Any]] = []
    stats = {"ok": False, "hot": 0, "items": 0, "prices_updated": False, "error": ""}
    try:
        hot_data = json.loads(_http_get("https://aihot.news/api/v1/hot-topics", headers).decode("utf-8"))
        for row in (hot_data.get("items") or [])[:12]:
            links = row.get("links") or {}
            orig = str(links.get("original") or links.get("aihot") or "").strip()
            title = _clean_text(row.get("title"), 120)
            if not title:
                continue
            src_cnt = int(row.get("sourceCount") or 1)
            rank = int(row.get("rank") or 10)
            signals.append({
                "id": _sig_id(orig, f"aihot-hot:{row.get('id') or title}"),
                "tier": "aihot_hot",
                "source_name": _clean_text((row.get("source") or {}).get("name") or "AIHOT 热点", 40),
                "category": "ai-hot",
                "title": title,
                "summary": _clean_text(row.get("summary") or f"多信源热点第 {rank} 名（{src_cnt} 个独立信源同步讨论）", 260),
                "original_url": orig,
                "ref_url": str(links.get("aihot") or ""),
                "published_at": str(row.get("latestAt") or row.get("publishedAt") or _now().isoformat(timespec="seconds")),
                "score": max(76, 112 - (rank - 1) * 3 + min(15, src_cnt * 4)),
                "slots": ["B", "A", "D", "F"],
            })
            stats["hot"] += 1

        items_data = json.loads(_http_get("https://aihot.news/api/v1/items?limit=25", headers).decode("utf-8"))
        for row in (items_data.get("items") or [])[:25]:
            links = row.get("links") or {}
            orig = str(links.get("original") or links.get("aihot") or "").strip()
            title = _clean_text(row.get("title"), 120)
            if not title:
                continue
            cat = str(row.get("category") or "ai-news")
            slot_map = {
                "ai-products": ["A", "D", "B", "F"],
                "industry": ["A", "B", "C", "F"],
                "ai-models": ["B", "D", "F"],
                "paper": ["B", "C", "E", "F"],
                "tip": ["D", "B", "A"],
                "opinion": ["C", "E", "F"],
            }
            signals.append({
                "id": _sig_id(orig, f"aihot-item:{row.get('id') or title}"),
                "tier": "aihot_item",
                "source_name": _clean_text((row.get("source") or {}).get("name") or "AIHOT 精选", 40),
                "category": cat,
                "title": title,
                "summary": _clean_text(row.get("summary") or row.get("reason") or "", 260),
                "original_url": orig,
                "ref_url": str(links.get("aihot") or ""),
                "published_at": str(row.get("publishedAt") or _now().isoformat(timespec="seconds")),
                "score": 94 if cat in ("ai-models", "ai-products", "industry") else 88,
                "slots": slot_map.get(cat, ["B", "A", "F"]),
            })
            stats["items"] += 1

        # Refresh AIHOT API prices markdown snapshot at most every 12h
        FEEDS_DIR.mkdir(parents=True, exist_ok=True)
        stale_prices = (not PRICES_MD_PATH.is_file()) or ((_now().timestamp() - PRICES_MD_PATH.stat().st_mtime) > 43200)
        if stale_prices:
            try:
                p_md = _http_get("https://aihot.news/leaderboard/prices.md", headers, timeout=15).decode("utf-8", errors="ignore")
                if len(p_md) > 200:
                    PRICES_MD_PATH.write_text(p_md, encoding="utf-8")
                    stats["prices_updated"] = True
            except Exception:
                pass
        stats["ok"] = True
    except Exception as exc:
        stats["error"] = str(exc)[:180]
    return signals, stats


def fetch_hn() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fetch Hacker News Front Page high-signal discussions via official Algolia API."""
    signals: list[dict[str, Any]] = []
    stats = {"ok": False, "count": 0, "error": ""}
    try:
        raw = _http_get(
            "https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=25",
            {"User-Agent": DEFAULT_UA},
        )
        data = json.loads(raw.decode("utf-8"))
        for hit in (data.get("hits") or []):
            pts = int(hit.get("points") or 0)
            cmts = int(hit.get("num_comments") or 0)
            if pts < 45:
                continue
            title = _clean_text(hit.get("title"), 130)
            oid = str(hit.get("objectID") or "")
            url = str(hit.get("url") or f"https://news.ycombinator.com/item?id={oid}").strip()
            low = title.lower()
            slots = ["B", "D", "F"]
            if any(k in low for k in ("saas", "pricing", "revenue", "startup", "business", "invoice", "stripe", "founder", "sell", "pay")):
                slots = ["A", "D", "C", "F"]
            elif any(k in low for k in ("show hn", "tool", "cli", "postgres", "sqlite", "local", "benchmark")):
                slots = ["D", "B", "A", "F"]
            signals.append({
                "id": _sig_id(url, f"hn:{oid}"),
                "tier": "hacker_news",
                "source_name": "Hacker News",
                "category": "tech-frontpage",
                "title": title,
                "summary": f"HN 首页热议（{pts} 赞 / {cmts} 评论），适合结合原文做技术与商业拆解。",
                "original_url": url,
                "ref_url": f"https://news.ycombinator.com/item?id={oid}" if oid else url,
                "published_at": str(hit.get("created_at") or _now().isoformat(timespec="seconds")),
                "score": min(96, 62 + pts // 12 + cmts // 15),
                "slots": slots,
            })
            stats["count"] += 1
        stats["ok"] = True
    except Exception as exc:
        stats["error"] = str(exc)[:180]
    return signals, stats


def fetch_arxiv() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fetch recent cs.AI / cs.CL / cs.LG papers from official arXiv API."""
    signals: list[dict[str, Any]] = []
    stats = {"ok": False, "count": 0, "error": ""}
    try:
        q = urllib.parse.quote("cat:cs.AI OR cat:cs.CL OR cat:cs.LG")
        url = f"https://export.arxiv.org/api/query?search_query={q}&sortBy=submittedDate&sortOrder=descending&max_results=10"
        raw = _http_get(url, {"User-Agent": DEFAULT_UA}, timeout=20)
        root = ET.fromstring(raw)
        ns = {"a": "http://www.w3.org/2005/Atom"}
        for entry in root.findall("a:entry", ns):
            title = _clean_text(entry.findtext("a:title", "", ns), 140)
            summary = _clean_text(entry.findtext("a:summary", "", ns), 260)
            link = (entry.findtext("a:id", "", ns) or "").strip()
            pub = (entry.findtext("a:published", "", ns) or "").strip()
            if not title or not link:
                continue
            signals.append({
                "id": _sig_id(link, f"arxiv:{title}"),
                "tier": "arxiv",
                "source_name": "arXiv",
                "category": "paper",
                "title": title,
                "summary": summary,
                "original_url": link,
                "ref_url": link,
                "published_at": pub or _now().isoformat(timespec="seconds"),
                "score": 74,
                "slots": ["B", "C", "E", "F"],
            })
            stats["count"] += 1
        stats["ok"] = True
    except Exception as exc:
        stats["error"] = str(exc)[:180]
    return signals, stats


def fetch_weir(prev_meta: dict[str, Any], force: bool = False) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fetch frugal X + Reddit social signals via Weir REST API with strict credit & interval guard."""
    signals: list[dict[str, Any]] = []
    stats: dict[str, Any] = {"ok": False, "skipped": "", "x": 0, "reddit": 0, "available_credits": None, "error": ""}
    key = _find_weir_key()
    if not key:
        stats["skipped"] = "no_api_key"
        return signals, stats

    last_at = str(prev_meta.get("last_weir_at") or "")
    if last_at and not force:
        try:
            elapsed_h = (_now() - dt.datetime.fromisoformat(last_at)).total_seconds() / 3600.0
            if elapsed_h < WEIR_INTERVAL_HOURS:
                stats["skipped"] = f"throttled ({elapsed_h:.1f}h < {WEIR_INTERVAL_HOURS}h)"
                stats["available_credits"] = prev_meta.get("weir_available_credits")
                return signals, stats
        except Exception:
            pass

    headers = {"Authorization": f"Bearer {key}", "User-Agent": DEFAULT_UA}
    try:
        usage = json.loads(_http_get("https://api.weirapp.io/v1/usage", headers, timeout=15).decode("utf-8"))
        avail = int(((usage.get("data") or {}).get("available")) or 0)
        stats["available_credits"] = avail
        if avail < WEIR_MIN_CREDITS:
            stats["skipped"] = f"low_credits ({avail} < {WEIR_MIN_CREDITS})"
            return signals, stats

        rot = int(prev_meta.get("weir_rotation") or 0)
        xq = WEIR_X_QUERIES[rot % len(WEIR_X_QUERIES)]
        sub = WEIR_SUBREDDITS[rot % len(WEIR_SUBREDDITS)]

        # 1. Focused X search (limit=8 -> max 9 credits)
        try:
            x_res = _http_post_json(
                "https://api.weirapp.io/v1/x/search",
                {"query": xq["query"], "minLikes": xq["minLikes"], "onlyOriginal": True, "sort": "top", "limit": 8},
                headers,
            )
            for p in (x_res.get("data") or [])[:8]:
                txt = _clean_text(p.get("text"), 240)
                url = str(p.get("url") or "").strip()
                likes = int(p.get("likeCount") or 0)
                author = (p.get("author") or {}).get("username") or "X"
                if not txt or not url:
                    continue
                signals.append({
                    "id": _sig_id(url, f"x:{p.get('id')}"),
                    "tier": "weir_x",
                    "source_name": f"X @{author}",
                    "category": xq["tag"],
                    "title": txt[:90] + ("..." if len(txt) > 90 else ""),
                    "summary": f"{txt}（{likes} 赞）",
                    "original_url": url,
                    "ref_url": url,
                    "published_at": str(p.get("createdAt") or _now().isoformat(timespec="seconds")),
                    "score": min(94, 70 + likes // 50),
                    "slots": ["A", "B", "D", "F"] if xq["tag"] in ("indie_money", "product_growth") else ["B", "D", "F"],
                })
                stats["x"] += 1
        except Exception as exc:
            stats["x_error"] = str(exc)[:120]

        # 2. Focused Reddit hot posts (limit=5 -> max 16 credits)
        try:
            r_url = f"https://api.weirapp.io/v1/reddit/subreddits/{urllib.parse.quote(sub)}/posts?sort=hot&limit=5"
            r_res = json.loads(_http_get(r_url, headers, timeout=18).decode("utf-8"))
            for p in (r_res.get("data") or [])[:5]:
                title = _clean_text(p.get("title"), 130)
                url = str(p.get("url") or "").strip()
                score_r = int(p.get("score") or 0)
                cmts = int(p.get("numComments") or 0)
                body = _clean_text(p.get("selftext") or "", 180)
                if not title or not url:
                    continue
                signals.append({
                    "id": _sig_id(url, f"reddit:{p.get('id')}"),
                    "tier": "weir_reddit",
                    "source_name": f"Reddit r/{sub}",
                    "category": f"reddit-{sub.lower()}",
                    "title": title,
                    "summary": (body + " · " if body else "") + f"r/{sub} 热帖（{score_r} 赞 / {cmts} 评论）",
                    "original_url": url,
                    "ref_url": url,
                    "published_at": str(p.get("createdAt") or _now().isoformat(timespec="seconds")),
                    "score": min(92, 68 + score_r // 25 + cmts // 15),
                    "slots": ["A", "D", "F"] if sub in ("SaaS", "SideProject") else ["B", "D", "F"],
                })
                stats["reddit"] += 1
        except Exception as exc:
            stats["reddit_error"] = str(exc)[:120]

        stats["rotation_used"] = {"x_tag": xq["tag"], "subreddit": sub, "next_rotation": rot + 1}
        stats["ok"] = (stats["x"] + stats["reddit"]) > 0
    except Exception as exc:
        stats["error"] = str(exc)[:180]
    return signals, stats


def _parse_iso_dt(raw: str) -> dt.datetime | None:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        d = dt.datetime.fromisoformat(s)
        return d.replace(tzinfo=TZ) if d.tzinfo is None else d.astimezone(TZ)
    except Exception:
        return None


def _compute_freshness(pub_str: str, now_dt: dt.datetime) -> tuple[float, int, str]:
    """Return (age_hours, bonus_score, badge) giving strong preference to 0-48h releases."""
    pdt = _parse_iso_dt(pub_str)
    if not pdt:
        return 36.0, 6, "近期"
    age_h = max(0.0, (now_dt - pdt).total_seconds() / 3600.0)
    md = pdt.strftime("%m-%d")
    if age_h <= 24.0:
        return round(age_h, 1), 22, f"今日一手 · {md}"
    if age_h <= 48.0:
        return round(age_h, 1), 14, f"昨日新鲜 · {md}"
    if age_h <= 72.0:
        return round(age_h, 1), 4, f"近3天 · {md}"
    return round(age_h, 1), -10, f"近7天 · {md}"


def _load_feedback_token_weights() -> dict[str, int]:
    """Turn owner web feedback + shared-guest engagement into radar token score adjustments."""
    fb_items: dict[str, Any] = {}
    for fp in FEEDBACK_PATHS:
        if fp.is_file():
            try:
                raw = json.loads(fp.read_text(encoding="utf-8"))
                items = raw.get("items") if isinstance(raw, dict) and isinstance(raw.get("items"), dict) else raw
                if isinstance(items, dict) and items:
                    fb_items = items
                    break
            except Exception:
                pass
    guest_runs: dict[str, Any] = {}
    for gp in GUEST_SIGNALS_PATHS:
        if gp.is_file():
            try:
                raw_g = json.loads(gp.read_text(encoding="utf-8"))
                if isinstance(raw_g, dict) and isinstance(raw_g.get("runs"), dict) and raw_g["runs"]:
                    guest_runs = raw_g["runs"]
                    break
            except Exception:
                pass
    if (not fb_items and not guest_runs) or not STATE_PATH.is_file():
        return {}
    try:
        runs = json.loads(STATE_PATH.read_text(encoding="utf-8")).get("runs") or []
    except Exception:
        return {}
    by_rn = {str(r.get("run_number")): r for r in runs if isinstance(r, dict)}
    weights: dict[str, int] = {}
    delta_map = {"deep": 8, "spark": 5, "dismiss": -12}
    for rn_str, info in fb_items.items():
        if not isinstance(info, dict):
            continue
        rating = str(info.get("rating") or "").strip().lower()
        delta = delta_map.get(rating, 0)
        if not delta:
            continue
        run_obj = by_rn.get(str(rn_str)) or {}
        blob = f"{run_obj.get('topic', '')} {run_obj.get('reusable_workflow', '')} {info.get('note', '')}"
        for tok in _tokenize(blob):
            weights[tok] = max(-15, min(15, weights.get(tok, 0) + delta))
    for rn_str, ginfo in guest_runs.items():
        if not isinstance(ginfo, dict):
            continue
        if str((fb_items.get(str(rn_str)) or {}).get("rating") or "").strip().lower() == "dismiss":
            continue
        g_more = len(ginfo.get("want_more") or [])
        g_like = len(ginfo.get("likes") or [])
        g_play = len(ginfo.get("plays") or [])
        g_delta = min(9, g_more * 3) + min(6, g_like * 2) + min(4, g_play)
        if g_delta <= 0:
            continue
        run_obj = by_rn.get(str(rn_str)) or {}
        blob = f"{run_obj.get('topic', '')} {run_obj.get('reusable_workflow', '')} {ginfo.get('topic', '')}"
        for tok in _tokenize(blob):
            weights[tok] = max(-15, min(15, weights.get(tok, 0) + min(8, g_delta)))
    return weights


def fetch_github_trending() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fetch GitHub Daily Trending open-source tools/skills ready to install & use today."""
    signals: list[dict[str, Any]] = []
    stats = {"ok": False, "count": 0, "error": ""}
    try:
        html_raw = _http_get("https://github.com/trending?since=daily", {"User-Agent": "Mozilla/5.0"}, timeout=18).decode("utf-8", errors="ignore")
        now_iso = _now().isoformat(timespec="seconds")
        for idx, art in enumerate(re.findall(r"<article[^>]*Box-row[^>]*>([\s\S]*?)</article>", html_raw)[:14], 1):
            m_repo = re.search(r"<h2[^>]*>[\s\S]*?href=\"/([^\"]+)\"", art)
            if not m_repo:
                continue
            repo = m_repo.group(1).strip()
            m_desc = re.search(r"<p[^>]*>([\s\S]*?)</p>", art)
            desc = _clean_text(re.sub(r"<[^>]+>", " ", m_desc.group(1)) if m_desc else "", 220)
            m_stars = re.search(r"([\d,]+)\s+stars\s+today", art, re.IGNORECASE)
            stars_today = int(m_stars.group(1).replace(",", "")) if m_stars else 0
            url = f"https://github.com/{repo}"
            signals.append({
                "id": _sig_id(url, f"gh:{repo}"),
                "tier": "github_trending",
                "source_name": "GitHub 今日趋势",
                "category": "oss-tool",
                "title": f"{repo}：{desc[:64]}" if desc else repo,
                "summary": f"{desc}（今日新增 {stars_today} Star，开源可直接安装实测）" if stars_today else f"{desc}（今日 GitHub 热门开源项目）",
                "original_url": url,
                "ref_url": url,
                "published_at": now_iso,
                "score": min(94, 72 + max(0, 12 - idx) + min(12, stars_today // 80)),
                "slots": ["D", "B", "A", "F"],
            })
            stats["count"] += 1
        stats["ok"] = stats["count"] > 0
    except Exception as exc:
        stats["error"] = str(exc)[:180]
    return signals, stats


def fetch_huggingface() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fetch Hugging Face Daily Papers & Trending Models (ready-to-test open weights & papers)."""
    signals: list[dict[str, Any]] = []
    stats = {"ok": False, "papers": 0, "models": 0, "error": ""}
    now_iso = _now().isoformat(timespec="seconds")
    try:
        dp = json.loads(_http_get("https://huggingface.co/api/daily_papers?limit=10", {"User-Agent": DEFAULT_UA}, timeout=18).decode("utf-8"))
        for row in (dp if isinstance(dp, list) else [])[:10]:
            paper = row.get("paper") if isinstance(row.get("paper"), dict) else row
            pid = str(paper.get("id") or row.get("id") or "").strip()
            title = _clean_text(row.get("title") or paper.get("title"), 135)
            summary = _clean_text(row.get("summary") or paper.get("summary") or "", 240)
            upvotes = int(paper.get("upvotes") or row.get("upvotes") or 0)
            pub = str(row.get("publishedAt") or paper.get("publishedAt") or now_iso)
            if not title or not pid:
                continue
            url = f"https://huggingface.co/papers/{pid}"
            signals.append({
                "id": _sig_id(url, f"hfp:{pid}"),
                "tier": "hf_papers",
                "source_name": "HF Daily Papers",
                "category": "paper",
                "title": title,
                "summary": f"{summary}（{upvotes} 赞）" if summary else f"Hugging Face 今日热门论文（{upvotes} 赞）",
                "original_url": f"https://arxiv.org/abs/{pid}" if re.match(r"^\d{4}\.\d{4,5}", pid) else url,
                "ref_url": url,
                "published_at": pub,
                "score": min(92, 72 + min(18, upvotes // 5)),
                "slots": ["B", "C", "D", "F"],
            })
            stats["papers"] += 1
    except Exception as exc:
        stats["error"] = str(exc)[:120]
    try:
        tm = json.loads(_http_get("https://huggingface.co/api/models?sort=trendingScore&direction=-1&limit=8", {"User-Agent": DEFAULT_UA}, timeout=18).decode("utf-8"))
        for row in (tm if isinstance(tm, list) else [])[:8]:
            mid = str(row.get("id") or "").strip()
            if not mid:
                continue
            likes = int(row.get("likes") or 0)
            pipe = str(row.get("pipeline_tag") or "open-model")
            url = f"https://huggingface.co/{mid}"
            signals.append({
                "id": _sig_id(url, f"hfm:{mid}"),
                "tier": "hf_models",
                "source_name": "HF 趋势模型",
                "category": "ai-models",
                "title": f"开源热榜模型 {mid}（{pipe}）",
                "summary": f"Hugging Face 当日趋势开源模型，类别 {pipe}，点赞 {likes}，可直接在 Colab GPU 拉取实测。",
                "original_url": url,
                "ref_url": url,
                "published_at": str(row.get("lastModified") or row.get("createdAt") or now_iso),
                "score": min(90, 72 + min(15, likes // 40)),
                "slots": ["D", "B", "F"],
            })
            stats["models"] += 1
    except Exception as exc:
        stats["error"] = (stats["error"] + "; " + str(exc)[:100]).strip("; ")
    stats["ok"] = (stats["papers"] + stats["models"]) > 0
    return signals, stats


def fetch_user_vip_sparks() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Ingest user's private web/+ and iOS Shortcut feeds from sparks.json as Tier-0 VIP priority."""
    signals: list[dict[str, Any]] = []
    stats = {"ok": False, "count": 0, "source": ""}
    src = next((p for p in USER_SPARKS_PATHS if str(p) and p.is_file()), None)
    if not src:
        return signals, stats
    stats["source"] = str(src)
    try:
        raw = json.loads(src.read_text(encoding="utf-8"))
        items = raw.get("items") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        for it in (items or [])[:40]:
            if not isinstance(it, dict):
                continue
            sid_raw = str(it.get("id") or "").strip()
            text = _clean_text(it.get("text"), 500)
            if not text:
                continue
            explicit_url = str(it.get("url") or "").strip()
            m_url = re.search(r"https?://[^\s<>\"'\]]+", text)
            orig_url = explicit_url or (m_url.group(0).rstrip(".,);") if m_url else "")
            title_clean = re.sub(r"https?://[^\s<>\"'\]]+", "", text).strip(" -—:：|")
            title = (title_clean[:100] if title_clean else orig_url[:100]) or text[:100]
            echoes = it.get("echoes") if isinstance(it.get("echoes"), list) else []
            legacy = [
                {"title": str(e.get("title") or ""), "folder": str(e.get("folder") or ""), "overlap": ["语义召回"]}
                for e in echoes[:2] if isinstance(e, dict) and e.get("title")
            ]
            clip_rel = str(it.get("clip_file") or "").strip()
            clip_abs = str(src.parent / clip_rel) if (clip_rel and (src.parent / clip_rel).is_file()) else ""
            signals.append({
                "id": _sig_id(orig_url or sid_raw, f"vip:{sid_raw or text}"),
                "tier": "user_vip",
                "source_name": f"私人投喂·{it.get('tag') or 'VIP'}",
                "category": "user-vip",
                "title": title,
                "summary": text[:260],
                "original_url": orig_url,
                "ref_url": orig_url,
                "clip_path": clip_abs,
                "published_at": str(it.get("created_at") or _now().isoformat(timespec="seconds")),
                "score": 180,
                "slots": ["A", "B", "C", "D", "E", "F"],
                "legacy_matches": legacy,
                "spark_id": sid_raw,
            })
            stats["count"] += 1
        stats["ok"] = True
    except Exception as exc:
        stats["error"] = str(exc)[:140]
    return signals, stats


def fetch_daily_brief_bridge() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Optionally ingest top 10 curated items from Mac's AI-早报 mirror if synced via Drive or local vault."""
    signals: list[dict[str, Any]] = []
    stats = {"ok": False, "count": 0}
    remote_notes = os.environ.get("SBOX_DRIVE_NOTES_REMOTE", "gdrive:ai-workspace/surprise-box-notes").strip().rstrip("/")
    mirrored = FEEDS_DIR / "ai-daily-latest.md"
    rclone_bin = shutil.which("rclone")
    if rclone_bin and remote_notes:
        FEEDS_DIR.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.run(
                [rclone_bin, "copyto", f"{remote_notes}/feeds/ai-daily-latest.md", str(mirrored), "--timeout", "15s"],
                capture_output=True, text=True, timeout=25,
            )
        except Exception:
            pass
    candidates = [
        mirrored,
        VAULT_ROOT / "01-素材库" / "AI早报" / f"{_now().strftime('%Y-%m-%d')}-AI-早报.md",
    ]
    src = next((p for p in candidates if p.is_file()), None)
    if not src:
        return signals, stats
    try:
        txt = src.read_text(encoding="utf-8", errors="ignore")
        sec_a = txt.split("## B.")[0]
        for m in re.finditer(r"###\s+\d+\.\s+\[([^\]]+)\]\((https?://[^)]+)\)\s*\n([^\n#]+)", sec_a):
            title, url, desc = _clean_text(m.group(1), 130), m.group(2).strip(), _clean_text(m.group(3), 240)
            signals.append({
                "id": _sig_id(url, f"brief:{title}"),
                "tier": "daily_brief",
                "source_name": "个人AI早报",
                "category": "curated-brief",
                "title": title,
                "summary": desc,
                "original_url": url,
                "ref_url": url,
                "published_at": dt.datetime.fromtimestamp(src.stat().st_mtime, TZ).isoformat(timespec="seconds"),
                "score": 86,
                "slots": ["A", "B", "D", "F"],
            })
            stats["count"] += 1
        stats["ok"] = stats["count"] > 0
    except Exception:
        pass
    return signals, stats


def attach_legacy_collisions(signals: list[dict[str, Any]]) -> int:
    """Match fresh signals against user's preserved sanitized Obsidian legacy corpus (CPU <0.2s)."""
    if not CORPUS_PATH.is_file() or not signals:
        return 0
    try:
        corpus = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
        notes = [n for n in (corpus.get("notes") or []) if isinstance(n, dict) and n.get("top_folder") != "00-每日惊喜盒"]
    except Exception:
        return 0
    if not notes:
        return 0

    inverted: dict[str, list[int]] = {}
    note_meta: list[tuple[str, str, set[str]]] = []
    for idx, n in enumerate(notes):
        title = str(n.get("title") or "").strip()
        folder = str(n.get("top_folder") or "").strip()
        toks = _tokenize(f"{title} {' '.join(n.get('tags') or [])} {str(n.get('summary') or '')[:220]}")
        note_meta.append((title, folder, toks))
        for t in toks:
            inverted.setdefault(t, []).append(idx)

    matched = 0
    for sig in signals:
        stoks = _tokenize(f"{sig.get('title', '')} {sig.get('summary', '')}")
        if not stoks:
            continue
        scores: dict[int, list[str]] = {}
        for t in stoks:
            hits = inverted.get(t)
            if not hits or len(hits) > 180:
                continue
            for ni in hits:
                scores.setdefault(ni, []).append(t)
        ranked = sorted(scores.items(), key=lambda kv: (len(kv[1]), sum(len(x) for x in kv[1])), reverse=True)
        top_matches = []
        for ni, terms in ranked[:2]:
            if len(terms) < 2:
                continue
            ntitle, nfolder, _ = note_meta[ni]
            top_matches.append({"title": ntitle, "folder": nfolder, "overlap": terms[:4]})
        if top_matches:
            sig["legacy_matches"] = top_matches
            matched += 1
    return matched


def load_radar() -> dict[str, Any]:
    if RADAR_PATH.is_file():
        try:
            d = json.loads(RADAR_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {"meta": {}, "used_ids": {}, "signals": []}


def _auto_detect_used_from_state(radar: dict[str, Any]) -> None:
    if not STATE_PATH.is_file():
        return
    try:
        runs = json.loads(STATE_PATH.read_text(encoding="utf-8")).get("runs") or []
    except Exception:
        return
    used_ids = radar.setdefault("used_ids", {})
    recent_blobs = [(int(r.get("run_number") or 0), f"{r.get('topic', '')} {r.get('extra_artifact', '')}".lower()) for r in runs[-20:]]
    for sig in radar.get("signals") or []:
        sid = sig.get("id")
        if not sid or sid in used_ids:
            continue
        url = (sig.get("original_url") or "").lower().rstrip("/")
        if url and len(url) > 15:
            for rn, blob in recent_blobs:
                if url in blob:
                    used_ids[sid] = {"run": rn, "marked_at": _now().isoformat(timespec="seconds")}
                    break


def _editorial_interest_adjustment(sig: dict[str, Any], taste_prof: dict[str, Any] | None = None) -> int:
    if sig.get("tier") == "user_vip":
        return 0
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import taste_profile  # type: ignore
        adj, _ = taste_profile.score_signal(sig, taste_prof)
        return adj
    except Exception:
        return 0


def write_published_aihot_feed(radar: dict[str, Any]) -> None:
    """Export a clean AIHOT + top-radar JSON snapshot for the Box web '今日热点' panel."""
    used_ids = radar.get("used_ids") or {}
    aihot_rows, other_rows = [], []
    for s in (radar.get("signals") or []):
        tier = str(s.get("tier") or "")
        if tier not in ("aihot_hot", "aihot_item", "hacker_news", "github_trending", "daily_brief"):
            continue
        uinfo = used_ids.get(s.get("id")) if isinstance(used_ids, dict) else None
        row = {
            "id": str(s.get("id") or ""), "tier": tier, "source": str(s.get("source_name") or ""),
            "category": str(s.get("category") or ""), "title": str(s.get("title") or ""),
            "summary": str(s.get("summary") or ""), "url": str(s.get("original_url") or s.get("ref_url") or ""),
            "aihot_url": str(s.get("ref_url") or ""), "badge": str(s.get("freshness_badge") or ""),
            "published_at": str(s.get("published_at") or ""),
            "score": int(s.get("effective_score") or s.get("score") or 0),
            "used_run": int(uinfo.get("run") or 0) if isinstance(uinfo, dict) else 0,
        }
        (aihot_rows if tier in ("aihot_hot", "aihot_item") else other_rows).append(row)
    aihot_rows, other_rows = aihot_rows[:70], other_rows[:40]
    payload = {
        "updated_at": str((radar.get("meta") or {}).get("updated_at") or ""),
        "counts": {
            "aihot_hot": sum(1 for r in aihot_rows if r["tier"] == "aihot_hot"),
            "aihot_item": sum(1 for r in aihot_rows if r["tier"] == "aihot_item"),
            "other": len(other_rows),
        },
        "items": aihot_rows + other_rows,
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    targets = [FEEDS_DIR / "aihot_feed.json"]
    pub_dir = Path(os.environ.get("SBOX_REMOTE_DIR", "/var/lib/surprise-box/published"))
    if pub_dir.is_dir():
        targets.append(pub_dir / "aihot_feed.json")
    for dst in targets:
        try:
            tmp = dst.with_suffix(".json.tmp")
            tmp.write_text(raw, encoding="utf-8")
            os.chmod(tmp, 0o644)
            os.replace(tmp, dst)
        except Exception:
            pass


def write_radar_markdown(radar: dict[str, Any]) -> None:
    if not RADAR_MD_OUT.parent.is_dir():
        return
    meta = radar.get("meta") or {}
    used_ids = radar.get("used_ids") or {}
    fresh = [s for s in (radar.get("signals") or []) if s.get("id") not in used_ids]
    lines = [
        "---",
        "title: 实时增量雷达池",
        f"updated_at: {str(meta.get('updated_at') or '')[:16].replace('T', ' ')}",
        "pipeline: fresh-radar-3tier",
        "tags: [惊喜盲盒, 增量信源, AIHOT, Weir, 选题雷达]",
        "---",
        "",
        "# 实时增量雷达池（过去 7–10 天待选线索）",
        "",
        f"最近刷新：{str(meta.get('updated_at') or '')[:16].replace('T', ' ')}。池内未用新鲜线索 **{len(fresh)} 条**（AIHOT 热点/精选 + Hacker News + arXiv + Weir X/Reddit + 老笔记碰撞）。",
        "",
        "| 综合分 | 时效 | 来源 | 标题 | 适配槽位 | 撞上的老笔记 |",
        "| ---: | --- | --- | --- | --- | --- |",
    ]
    for s in fresh[:32]:
        title = str(s.get("title") or "").replace("|", "/")
        url = str(s.get("original_url") or s.get("ref_url") or "")
        t_cell = f"[{title}]({url})" if url else title
        lm = s.get("legacy_matches") or []
        lm_txt = f"{lm[0]['title'][:22]}（{lm[0]['folder']}）" if lm else "-"
        eff = s.get("effective_score", s.get("score", 0))
        badge = str(s.get("freshness_badge") or "近期")
        lines.append(f"| {eff} | {badge} | {s.get('source_name', '')} | {t_cell} | {','.join(s.get('slots') or [])} | {lm_txt} |")
    lines.append("")
    tmp = RADAR_MD_OUT.with_suffix(".md.tmp")
    tmp.write_text("\n".join(lines), encoding="utf-8")
    os.replace(tmp, RADAR_MD_OUT)


def sync_radar(with_weir: bool = True, force_weir: bool = False, write_md: bool = True) -> dict[str, Any]:
    radar = load_radar()
    prev_meta = radar.get("meta") or {}
    existing = {str(s["id"]): s for s in (radar.get("signals") or []) if isinstance(s, dict) and s.get("id")}
    used_ids = radar.setdefault("used_ids", {})

    new_batch: list[dict[str, Any]] = []
    vip_sigs, vip_st = fetch_user_vip_sparks()
    aihot_sigs, aihot_st = fetch_aihot()
    hn_sigs, hn_st = fetch_hn()
    arxiv_sigs, arxiv_st = fetch_arxiv()
    gh_sigs, gh_st = fetch_github_trending()
    hf_sigs, hf_st = fetch_huggingface()
    brief_sigs, brief_st = fetch_daily_brief_bridge()
    new_batch.extend(vip_sigs + aihot_sigs + hn_sigs + arxiv_sigs + gh_sigs + hf_sigs + brief_sigs)

    weir_st: dict[str, Any] = {"ok": False, "skipped": "disabled"}
    if with_weir:
        weir_sigs, weir_st = fetch_weir(prev_meta, force=force_weir)
        new_batch.extend(weir_sigs)

    now_dt = _now()
    now_iso = now_dt.isoformat(timespec="seconds")
    fb_weights = _load_feedback_token_weights()
    taste_prof = None
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import taste_profile as _tp  # type: ignore
        taste_prof = _tp.sync_from_state_and_feedback()
    except Exception:
        taste_prof = None
    added = 0
    for sig in new_batch:
        sid = sig["id"]
        if sid in existing:
            old = existing[sid]
            old["score"] = max(int(old.get("score") or 0), int(sig.get("score") or 0))
            if not old.get("summary") and sig.get("summary"):
                old["summary"] = sig["summary"]
            if sig.get("published_at"):
                old["published_at"] = sig["published_at"]
            old["last_seen_at"] = now_iso
        else:
            sig["first_seen_at"] = now_iso
            sig["last_seen_at"] = now_iso
            existing[sid] = sig
            added += 1

    cutoff = now_dt - dt.timedelta(days=RETENTION_DAYS)
    kept: list[dict[str, Any]] = []
    fresh_48h_count = 0
    for sig in existing.values():
        seen_str = str(sig.get("last_seen_at") or sig.get("first_seen_at") or now_iso)
        try:
            seen_dt = dt.datetime.fromisoformat(seen_str)
            if seen_dt.tzinfo is None:
                seen_dt = seen_dt.replace(tzinfo=TZ)
            if seen_dt < cutoff and sig["id"] not in used_ids:
                continue
        except Exception:
            pass
        age_h, fresh_bonus, badge = _compute_freshness(str(sig.get("published_at") or seen_str), now_dt)
        fb_bonus = 0
        if fb_weights:
            toks = _tokenize(f"{sig.get('title', '')} {sig.get('summary', '')}")
            fb_bonus = max(-15, min(15, sum(fb_weights.get(t, 0) for t in toks)))
        if sig.get("tier") == "user_vip":
            sig["age_hours"] = age_h
            sig["freshness_badge"] = "私人投喂 · VIP"
            sig["feedback_bonus"] = 0
            sig["effective_score"] = 220
        else:
            sig["age_hours"] = age_h
            sig["freshness_badge"] = badge
            sig["feedback_bonus"] = fb_bonus
            taste_adj = _editorial_interest_adjustment(sig, taste_prof)
            sig["taste_adj"] = taste_adj
            sig["effective_score"] = int(sig.get("score") or 70) + fresh_bonus + fb_bonus + taste_adj
        if age_h <= 48.0:
            fresh_48h_count += 1
        kept.append(sig)

    kept.sort(key=lambda x: (1 if x.get("tier") == "user_vip" else 0, int(x.get("effective_score") or 0), -float(x.get("age_hours") or 999)), reverse=True)
    kept = kept[:260]
    collisions = attach_legacy_collisions(kept)

    meta = {
        "updated_at": now_iso,
        "total_signals": len(kept),
        "unused_signals": sum(1 for s in kept if s["id"] not in used_ids),
        "vip_unused": sum(1 for s in kept if s.get("tier") == "user_vip" and s["id"] not in used_ids),
        "fresh_48h_signals": fresh_48h_count,
        "added_this_sync": added,
        "legacy_collisions": collisions,
        "feedback_tokens_active": len(fb_weights),
        "user_vip": vip_st,
        "aihot": aihot_st,
        "hn": hn_st,
        "arxiv": arxiv_st,
        "github_trending": gh_st,
        "huggingface": hf_st,
        "daily_brief": brief_st,
        "weir": weir_st,
        "last_weir_at": now_iso if weir_st.get("ok") else prev_meta.get("last_weir_at", ""),
        "weir_rotation": (weir_st.get("rotation_used") or {}).get("next_rotation", prev_meta.get("weir_rotation", 0)),
        "weir_available_credits": weir_st.get("available_credits") if weir_st.get("available_credits") is not None else prev_meta.get("weir_available_credits"),
    }
    radar["meta"] = meta
    radar["signals"] = kept
    _auto_detect_used_from_state(radar)

    FEEDS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = RADAR_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(radar, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, RADAR_PATH)
    write_published_aihot_feed(radar)
    if write_md:
        write_radar_markdown(radar)
    return meta


def pick_for_slot(slot: str, limit: int = 8) -> dict[str, Any]:
    radar = load_radar()
    used_ids = radar.get("used_ids") or {}
    slot_u = slot.strip().upper()
    # 80/20 rule: 5 of 6 slots (A/B/C/D/F) strictly prefer 0-48h fresh signals; only Slot E keeps classic dual-track.
    fresh_priority_slots = {"A", "B", "C", "D", "F"}
    candidates = [s for s in (radar.get("signals") or []) if s.get("id") not in used_ids]

    def _rank_key(s: dict[str, Any]) -> tuple[int, int, int, int, int]:
        is_vip = 1 if s.get("tier") == "user_vip" else 0
        is_48h = 1 if float(s.get("age_hours") or 999) <= 48.0 else 0
        is_aihot = 1 if s.get("tier") in ("aihot_hot", "aihot_item") else 0
        slot_hit = 1 if slot_u in (s.get("slots") or []) else 0
        has_legacy = 1 if s.get("legacy_matches") else 0
        eff = int(s.get("effective_score") or s.get("score") or 0)
        if slot_u == "F":
            return (is_vip, is_48h, is_aihot, has_legacy, eff)
        if slot_u == "D":
            tool_hit = 1 if s.get("tier") in ("aihot_hot", "aihot_item", "github_trending", "hf_models") else 0
            return (is_vip, is_48h, tool_hit, slot_hit, eff)
        if slot_u == "A":
            biz_hit = 1 if s.get("tier") in ("aihot_hot", "aihot_item", "daily_brief", "weir_x", "github_trending") else 0
            return (is_vip, is_48h, biz_hit, slot_hit, eff)
        return (is_vip, is_48h, is_aihot, slot_hit, eff)

    candidates.sort(key=_rank_key, reverse=True)
    # Prioritize AIHOT news + practical apps; cap pure arXiv/paper feeds at 1 and filter strongly disliked signals
    tier_caps = {"aihot_hot": 4, "aihot_item": 2, "user_vip": 3, "arxiv": 1, "hf_papers": 1}
    picked: list[dict[str, Any]] = []
    tier_counts: dict[str, int] = {}
    for s in candidates:
        if s.get("tier") != "user_vip" and int(s.get("taste_adj") or 0) <= -20 and len(candidates) > limit + 4:
            continue
        t = str(s.get("tier") or "")
        cap = tier_caps.get(t, 2)
        if tier_counts.get(t, 0) >= cap and len(candidates) > limit + 4:
            continue
        tier_counts[t] = tier_counts.get(t, 0) + 1
        picked.append(s)
        if len(picked) >= limit:
            break

    lines = []
    for idx, s in enumerate(picked, 1):
        lm = s.get("legacy_matches") or []
        lm_part = f" | 撞上老笔记：《{lm[0]['title']}》（{lm[0]['folder']}）" if lm else ""
        badge = str(s.get("freshness_badge") or "近期")
        clip_part = f" | 本地全文存档：{s.get('clip_path')}" if s.get("clip_path") else ""
        lines.append(
            f"{idx}. [{badge} · {s.get('source_name')}] {s.get('title')} (id={s.get('id')})\n"
            f"   摘要：{s.get('summary')}\n"
            f"   一手原文：{s.get('original_url')}{clip_part}{lm_part}"
        )
    return {
        "slot": slot_u,
        "fresh_required": slot_u in fresh_priority_slots,
        "updated_at": (radar.get("meta") or {}).get("updated_at", ""),
        "prices_snapshot_path": str(PRICES_MD_PATH) if PRICES_MD_PATH.is_file() else "",
        "count": len(picked),
        "items": picked,
        "brief_text": "\n".join(lines),
    }


def mark_used(sig_id: str, run_num: int) -> dict[str, Any]:
    radar = load_radar()
    radar.setdefault("used_ids", {})[sig_id] = {"run": run_num, "marked_at": _now().isoformat(timespec="seconds")}
    tmp = RADAR_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(radar, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, RADAR_PATH)
    return {"ok": True, "id": sig_id, "run": run_num}


def main() -> int:
    ap = argparse.ArgumentParser(description="3-Tier Incremental Fresh Radar for Inspiration Box")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_sync = sub.add_parser("sync", help="Fetch & merge AIHOT + HN + arXiv + Weir + legacy collisions")
    p_sync.add_argument("--no-weir", action="store_true", help="Skip Weir X/Reddit calls")
    p_sync.add_argument("--force-weir", action="store_true", help="Ignore Weir interval throttle")
    p_sync.add_argument("--no-md", action="store_true", help="Skip writing Obsidian radar markdown")

    p_pick = sub.add_parser("pick", help="Select top fresh candidates for a slot")
    p_pick.add_argument("--slot", required=True, choices=["A", "B", "C", "D", "E", "F"])
    p_pick.add_argument("--limit", type=int, default=8)
    p_pick.add_argument("--format", default="json", choices=["json", "text"])

    p_mark = sub.add_parser("mark-used", help="Mark a radar signal ID as used by a run")
    p_mark.add_argument("--id", required=True)
    p_mark.add_argument("--run", type=int, required=True)

    args = ap.parse_args()
    if args.cmd == "sync":
        meta = sync_radar(with_weir=not args.no_weir, force_weir=args.force_weir, write_md=not args.no_md)
        print(json.dumps(meta, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "pick":
        res = pick_for_slot(args.slot, limit=args.limit)
        print(res["brief_text"] if args.format == "text" else json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "mark-used":
        print(json.dumps(mark_used(args.id, args.run), ensure_ascii=False))
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
