#!/usr/bin/env python3
"""Concurrent multi-source fetchers for fresh_radar.py (AIHOT + HN + arXiv + GitHub + HF + VIP + Daily Brief + Weir)."""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

TZ = dt.timezone(dt.timedelta(hours=8))
KIT_DIR = Path(os.environ.get("ULTRA_KIT_HOME", str(Path.home() / ".ultra-kit"))).expanduser()
VAULT_ROOT = Path(os.environ.get("ULTRA_VAULT_ROOT", "~/ObsidianVault")).expanduser()
FEEDS_DIR = KIT_DIR / "feeds"
PRICES_MD_PATH = FEEDS_DIR / "aihot_prices_latest.md"
_ENV_SPARKS = os.environ.get("USER_SPARKS_PATH", "").strip()
USER_SPARKS_PATHS = tuple(
    p for p in (
        Path(_ENV_SPARKS) if _ENV_SPARKS else None,
        Path("/var/lib/surprise-box/sparks.json"),
        KIT_DIR / "surprise-box" / "private" / "sparks.json",
    ) if p is not None
)

AIHOT_UA = "aihot-api/2.0.0"
DEFAULT_UA = "surprise-box-radar/1.0"
WEIR_MIN_CREDITS = int(os.environ.get("WEIR_MIN_CREDITS", "600"))
WEIR_INTERVAL_HOURS = float(os.environ.get("WEIR_INTERVAL_HOURS", "6"))
BRIEF_SYNC_INTERVAL_SEC = int(os.environ.get("RADAR_BRIEF_SYNC_SEC", "1800"))

WEIR_X_QUERIES = [
    {"tag": "indie_money", "query": "micro-SaaS pricing revenue", "minLikes": 50},
    {"tag": "ai_eng", "query": "AI agent production latency cost", "minLikes": 60},
    {"tag": "oss_ai", "query": "open source local LLM quantization", "minLikes": 50},
    {"tag": "product_growth", "query": "SaaS retention onboarding experiment", "minLikes": 50},
]
WEIR_SUBREDDITS = ["SaaS", "LocalLLaMA", "SideProject", "MachineLearning"]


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
    return re.sub(r"\s+", " ", txt).strip()[:limit]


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
    """Fetch official AIHOT JSON v1 hot-topics, latest items, and prices concurrently."""
    headers = {"User-Agent": AIHOT_UA, "Accept-Encoding": "gzip"}
    signals: list[dict[str, Any]] = []
    stats = {"ok": False, "hot": 0, "items": 0, "prices_updated": False, "error": ""}
    FEEDS_DIR.mkdir(parents=True, exist_ok=True)
    stale_prices = (not PRICES_MD_PATH.is_file()) or ((_now().timestamp() - PRICES_MD_PATH.stat().st_mtime) > 43200)

    def _get_json(u: str) -> dict[str, Any]:
        return json.loads(_http_get(u, headers, timeout=15).decode("utf-8"))

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            f_hot = pool.submit(_get_json, "https://aihot.news/api/v1/hot-topics")
            f_items = pool.submit(_get_json, "https://aihot.news/api/v1/items?limit=25")
            f_prices = pool.submit(_http_get, "https://aihot.news/leaderboard/prices.md", headers, 15) if stale_prices else None

            hot_data = f_hot.result()
            items_data = f_items.result()
            if f_prices is not None:
                try:
                    p_md = f_prices.result().decode("utf-8", errors="ignore")
                    if len(p_md) > 200:
                        PRICES_MD_PATH.write_text(p_md, encoding="utf-8")
                        stats["prices_updated"] = True
                except Exception:
                    pass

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

        slot_map = {
            "ai-products": ["A", "D", "B", "F"],
            "industry": ["A", "B", "C", "F"],
            "ai-models": ["B", "D", "F"],
            "paper": ["B", "C", "E", "F"],
            "tip": ["D", "B", "A"],
            "opinion": ["C", "E", "F"],
        }
        for row in (items_data.get("items") or [])[:25]:
            links = row.get("links") or {}
            orig = str(links.get("original") or links.get("aihot") or "").strip()
            title = _clean_text(row.get("title"), 120)
            if not title:
                continue
            cat = str(row.get("category") or "ai-news")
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
        stats["ok"] = True
    except Exception as exc:
        stats["error"] = str(exc)[:180]
    return signals, stats


def fetch_hn() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    signals: list[dict[str, Any]] = []
    stats = {"ok": False, "count": 0, "error": ""}
    try:
        raw = _http_get("https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=25", {"User-Agent": DEFAULT_UA}, timeout=15)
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
    signals: list[dict[str, Any]] = []
    stats = {"ok": False, "count": 0, "error": ""}
    try:
        q = urllib.parse.quote("cat:cs.AI OR cat:cs.CL OR cat:cs.LG")
        url = f"https://export.arxiv.org/api/query?search_query={q}&sortBy=submittedDate&sortOrder=descending&max_results=10"
        raw = _http_get(url, {"User-Agent": DEFAULT_UA}, timeout=18)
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


def fetch_github_trending() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    signals: list[dict[str, Any]] = []
    stats = {"ok": False, "count": 0, "error": ""}
    try:
        html_raw = _http_get("https://github.com/trending?since=daily", {"User-Agent": "Mozilla/5.0", "Accept-Encoding": "gzip"}, timeout=15).decode("utf-8", errors="ignore")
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
    signals: list[dict[str, Any]] = []
    stats = {"ok": False, "papers": 0, "models": 0, "error": ""}
    now_iso = _now().isoformat(timespec="seconds")
    hdrs = {"User-Agent": DEFAULT_UA, "Accept-Encoding": "gzip"}
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f_dp = pool.submit(_http_get, "https://huggingface.co/api/daily_papers?limit=10", hdrs, 15)
        f_tm = pool.submit(_http_get, "https://huggingface.co/api/models?sort=trendingScore&direction=-1&limit=8", hdrs, 15)
        try:
            dp = json.loads(f_dp.result().decode("utf-8"))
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
            tm = json.loads(f_tm.result().decode("utf-8"))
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
    signals: list[dict[str, Any]] = []
    stats = {"ok": False, "count": 0}
    remote_notes = os.environ.get("SBOX_DRIVE_NOTES_REMOTE", "gdrive:ai-workspace/surprise-box-notes").strip().rstrip("/")
    mirrored = FEEDS_DIR / "ai-daily-latest.md"
    rclone_bin = shutil.which("rclone")
    need_pull = (not mirrored.is_file()) or ((_now().timestamp() - mirrored.stat().st_mtime) > BRIEF_SYNC_INTERVAL_SEC)
    if rclone_bin and remote_notes and need_pull:
        FEEDS_DIR.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.run(
                [rclone_bin, "copyto", f"{remote_notes}/feeds/ai-daily-latest.md", str(mirrored), "--timeout", "12s"],
                capture_output=True, text=True, timeout=18,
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


def fetch_weir(prev_meta: dict[str, Any], force: bool = False) -> tuple[list[dict[str, Any]], dict[str, Any]]:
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
        r_url = f"https://api.weirapp.io/v1/reddit/subreddits/{urllib.parse.quote(sub)}/posts?sort=hot&limit=5"

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f_x = pool.submit(
                _http_post_json,
                "https://api.weirapp.io/v1/x/search",
                {"query": xq["query"], "minLikes": xq["minLikes"], "onlyOriginal": True, "sort": "top", "limit": 8},
                headers, 18,
            )
            f_r = pool.submit(_http_get, r_url, headers, 18)
            try:
                x_res = f_x.result()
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
            try:
                r_res = json.loads(f_r.result().decode("utf-8"))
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


def fetch_all_sources_parallel(
    prev_meta: dict[str, Any],
    *,
    with_weir: bool = True,
    force_weir: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Fan out all independent radar fetchers concurrently (cuts 30-60s serial wait to ~2-4s)."""
    tasks: dict[str, Any] = {
        "user_vip": fetch_user_vip_sparks,
        "aihot": fetch_aihot,
        "hn": fetch_hn,
        "arxiv": fetch_arxiv,
        "github_trending": fetch_github_trending,
        "huggingface": fetch_huggingface,
        "daily_brief": fetch_daily_brief_bridge,
    }
    if with_weir:
        tasks["weir"] = lambda: fetch_weir(prev_meta, force=force_weir)

    all_sigs: list[dict[str, Any]] = []
    source_stats: dict[str, dict[str, Any]] = {"weir": {"ok": False, "skipped": "disabled"}}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(7, len(tasks))) as pool:
        futs = {pool.submit(fn): name for name, fn in tasks.items()}
        for fut in concurrent.futures.as_completed(futs):
            name = futs[fut]
            try:
                sigs, st = fut.result()
                all_sigs.extend(sigs)
                source_stats[name] = st
            except Exception as exc:
                source_stats[name] = {"ok": False, "error": str(exc)[:160]}
    return all_sigs, source_stats
