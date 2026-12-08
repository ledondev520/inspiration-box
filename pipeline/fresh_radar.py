#!/usr/bin/env python3
"""3-Tier Incremental Fresh Radar for Inspiration Box (concurrent fetchers + cached legacy collision index)."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import publish_precompute  # type: ignore
import radar_sources  # type: ignore

# Backward-compatible re-exports from radar_sources
TZ = radar_sources.TZ
KIT_DIR = radar_sources.KIT_DIR
VAULT_ROOT = radar_sources.VAULT_ROOT
BOX_FOLDER = VAULT_ROOT / "00-每日惊喜盒"
FEEDS_DIR = radar_sources.FEEDS_DIR
RADAR_PATH = FEEDS_DIR / "fresh_radar.json"
PRICES_MD_PATH = radar_sources.PRICES_MD_PATH
CORPUS_PATH = KIT_DIR / "colab_starmap_out" / "sanitized_corpus.json"
CORPUS_INV_CACHE_PATH = FEEDS_DIR / ".corpus_inv_cache.json"
STATE_PATH = KIT_DIR / "inspiration_3day_state.json"
FEEDBACK_PATHS = (
    Path("/var/lib/surprise-box/feedback.json"),
    KIT_DIR / "box_feedback_mirror.json",
)
GUEST_SIGNALS_PATHS = (
    Path("/var/lib/surprise-box/guest_signals.json"),
    KIT_DIR / "surprise-box" / "private" / "guest_signals.json",
)
USER_SPARKS_PATHS = radar_sources.USER_SPARKS_PATHS
RADAR_MD_OUT = BOX_FOLDER / "素材" / "00-实时增量雷达池.md"
RETENTION_DAYS = int(os.environ.get("RADAR_RETENTION_DAYS", "10"))

fetch_aihot = radar_sources.fetch_aihot
fetch_hn = radar_sources.fetch_hn
fetch_arxiv = radar_sources.fetch_arxiv
fetch_github_trending = radar_sources.fetch_github_trending
fetch_huggingface = radar_sources.fetch_huggingface
fetch_user_vip_sparks = radar_sources.fetch_user_vip_sparks
fetch_daily_brief_bridge = radar_sources.fetch_daily_brief_bridge
fetch_weir = radar_sources.fetch_weir
_now = radar_sources._now
_sig_id = radar_sources._sig_id
_clean_text = radar_sources._clean_text

STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "your", "into", "about", "what", "when", "where",
    "why", "how", "are", "was", "were", "have", "has", "not", "but", "can", "you", "new", "show", "ask",
    "using", "via", "more", "than", "over", "after", "under", "into", "out", "all", "its", "our", "they",
    "http", "https", "www", "com", "org", "github", "news", "blog", "post", "2025", "2026",
    "我们", "你们", "他们", "这个", "那个", "什么", "怎么", "为什么", "可以", "如何", "一个", "没有", "已经", "通过", "进行", "基于", "最新", "发布",
})


def _tokenize(text: str) -> set[str]:
    en = {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9_+-]{2,20}", text or "") if w.lower() not in STOPWORDS}
    zh = {w for w in re.findall(r"[\u4e00-\u9fff]{2,4}", text or "") if w not in STOPWORDS}
    return en | zh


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
        delta = delta_map.get(str(info.get("rating") or "").strip().lower(), 0)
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
        g_delta = min(9, len(ginfo.get("want_more") or []) * 3) + min(6, len(ginfo.get("likes") or []) * 2) + min(4, len(ginfo.get("plays") or []))
        if g_delta <= 0:
            continue
        run_obj = by_rn.get(str(rn_str)) or {}
        blob = f"{run_obj.get('topic', '')} {run_obj.get('reusable_workflow', '')} {ginfo.get('topic', '')}"
        for tok in _tokenize(blob):
            weights[tok] = max(-15, min(15, weights.get(tok, 0) + min(8, g_delta)))
    return weights


def _load_or_build_corpus_index() -> tuple[str, dict[str, list[int]], list[list[str]]] | None:
    """Cache compact inverted index of sanitized_corpus.json keyed by (mtime_ns, size)."""
    if not CORPUS_PATH.is_file():
        return None
    st = CORPUS_PATH.stat()
    sig = f"{st.st_mtime_ns}:{st.st_size}"
    if CORPUS_INV_CACHE_PATH.is_file():
        try:
            cached = json.loads(CORPUS_INV_CACHE_PATH.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and cached.get("sig") == sig:
                return sig, cached.get("inverted") or {}, cached.get("note_meta") or []
        except Exception:
            pass
    try:
        corpus = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
        notes = [n for n in (corpus.get("notes") or []) if isinstance(n, dict) and n.get("top_folder") != "00-每日惊喜盒"]
    except Exception:
        return None
    if not notes:
        return None
    inverted: dict[str, list[int]] = {}
    note_meta: list[list[str]] = []
    for idx, n in enumerate(notes):
        title = str(n.get("title") or "").strip()
        folder = str(n.get("top_folder") or "").strip()
        toks = _tokenize(f"{title} {' '.join(n.get('tags') or [])} {str(n.get('summary') or '')[:220]}")
        note_meta.append([title, folder])
        for t in toks:
            inverted.setdefault(t, []).append(idx)
    # Prune overly common terms (>180 hits) before caching to keep cache tiny & fast
    pruned_inv = {t: hits for t, hits in inverted.items() if len(hits) <= 180}
    try:
        FEEDS_DIR.mkdir(parents=True, exist_ok=True)
        publish_precompute.write_bytes_if_changed(
            CORPUS_INV_CACHE_PATH,
            publish_precompute.compact_json_bytes({"sig": sig, "note_meta": note_meta, "inverted": pruned_inv}),
        )
    except Exception:
        pass
    return sig, pruned_inv, note_meta


def attach_legacy_collisions(signals: list[dict[str, Any]], *, prev_corpus_sig: str = "") -> tuple[int, str]:
    """Match fresh signals against cached legacy corpus inverted index (skips already-matched when corpus unchanged)."""
    if not signals:
        return 0, prev_corpus_sig
    loaded = _load_or_build_corpus_index()
    if not loaded:
        return 0, prev_corpus_sig
    cur_sig, inverted, note_meta = loaded
    corpus_changed = (cur_sig != prev_corpus_sig)

    matched = 0
    for sig in signals:
        if not corpus_changed and sig.get("legacy_matches") is not None:
            if sig.get("legacy_matches"):
                matched += 1
            continue
        stoks = _tokenize(f"{sig.get('title', '')} {sig.get('summary', '')}")
        if not stoks:
            continue
        scores: dict[int, list[str]] = {}
        for t in stoks:
            hits = inverted.get(t)
            if not hits:
                continue
            for ni in hits:
                scores.setdefault(ni, []).append(t)
        ranked = sorted(scores.items(), key=lambda kv: (len(kv[1]), sum(len(x) for x in kv[1])), reverse=True)
        top_matches = []
        for ni, terms in ranked[:2]:
            if len(terms) < 2:
                continue
            ntitle, nfolder = note_meta[ni]
            top_matches.append({"title": ntitle, "folder": nfolder, "overlap": terms[:4]})
        sig["legacy_matches"] = top_matches
        if top_matches:
            matched += 1
    return matched, cur_sig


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


def write_published_aihot_feed(radar: dict[str, Any]) -> None:
    """Export compact AIHOT + top-radar JSON snapshot + precompressed .gz/.br sidecars."""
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
    raw = publish_precompute.compact_json_bytes(payload)
    targets = [FEEDS_DIR / "aihot_feed.json"]
    pub_dir = Path(os.environ.get("SBOX_REMOTE_DIR", "/var/lib/surprise-box/published"))
    if pub_dir.is_dir():
        targets.append(pub_dir / "aihot_feed.json")
    for dst in targets:
        try:
            publish_precompute.write_bytes_if_changed(dst, raw, precompress=True)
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
    publish_precompute.write_bytes_if_changed(RADAR_MD_OUT, "\n".join(lines).encode("utf-8"))


def sync_radar(with_weir: bool = True, force_weir: bool = False, write_md: bool = True) -> dict[str, Any]:
    radar = load_radar()
    prev_meta = radar.get("meta") or {}
    existing = {str(s["id"]): s for s in (radar.get("signals") or []) if isinstance(s, dict) and s.get("id")}
    used_ids = radar.setdefault("used_ids", {})

    new_batch, src_st = radar_sources.fetch_all_sources_parallel(prev_meta, with_weir=with_weir, force_weir=force_weir)
    weir_st = src_st.get("weir") or {"ok": False, "skipped": "disabled"}

    now_dt = _now()
    now_iso = now_dt.isoformat(timespec="seconds")
    fb_weights = _load_feedback_token_weights()
    taste_mod = None
    taste_prof = None
    recent_ents: dict[str, list[dict[str, Any]]] | None = None
    try:
        import taste_profile as _tp  # type: ignore
        taste_mod = _tp
        taste_prof = _tp.sync_from_state_and_feedback()
        recent_ents = _tp.recent_published_entities()
    except Exception:
        taste_mod = None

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
            taste_adj = 0
            if taste_mod is not None:
                try:
                    taste_adj, _ = taste_mod.score_signal(sig, taste_prof, recent_entities=recent_ents)
                except Exception:
                    taste_adj = 0
            sig["taste_adj"] = taste_adj
            sig["effective_score"] = int(sig.get("score") or 70) + fresh_bonus + fb_bonus + taste_adj
        if age_h <= 48.0:
            fresh_48h_count += 1
        kept.append(sig)

    kept.sort(key=lambda x: (1 if x.get("tier") == "user_vip" else 0, int(x.get("effective_score") or 0), -float(x.get("age_hours") or 999)), reverse=True)
    kept = kept[:260]
    collisions, corpus_sig = attach_legacy_collisions(kept, prev_corpus_sig=str(prev_meta.get("corpus_sig") or ""))

    meta = {
        "updated_at": now_iso,
        "corpus_sig": corpus_sig,
        "total_signals": len(kept),
        "unused_signals": sum(1 for s in kept if s["id"] not in used_ids),
        "vip_unused": sum(1 for s in kept if s.get("tier") == "user_vip" and s["id"] not in used_ids),
        "fresh_48h_signals": fresh_48h_count,
        "added_this_sync": added,
        "legacy_collisions": collisions,
        "feedback_tokens_active": len(fb_weights),
        "user_vip": src_st.get("user_vip") or {},
        "aihot": src_st.get("aihot") or {},
        "hn": src_st.get("hn") or {},
        "arxiv": src_st.get("arxiv") or {},
        "github_trending": src_st.get("github_trending") or {},
        "huggingface": src_st.get("huggingface") or {},
        "daily_brief": src_st.get("daily_brief") or {},
        "weir": weir_st,
        "last_weir_at": now_iso if weir_st.get("ok") else prev_meta.get("last_weir_at", ""),
        "weir_rotation": (weir_st.get("rotation_used") or {}).get("next_rotation", prev_meta.get("weir_rotation", 0)),
        "weir_available_credits": weir_st.get("available_credits") if weir_st.get("available_credits") is not None else prev_meta.get("weir_available_credits"),
    }
    radar["meta"] = meta
    radar["signals"] = kept
    _auto_detect_used_from_state(radar)

    FEEDS_DIR.mkdir(parents=True, exist_ok=True)
    publish_precompute.write_bytes_if_changed(RADAR_PATH, (json.dumps(radar, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    write_published_aihot_feed(radar)
    if write_md:
        write_radar_markdown(radar)
    return meta


def pick_for_slot(slot: str, limit: int = 8) -> dict[str, Any]:
    radar = load_radar()
    used_ids = radar.get("used_ids") or {}
    slot_u = slot.strip().upper()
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
    publish_precompute.write_bytes_if_changed(RADAR_PATH, (json.dumps(radar, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return {"ok": True, "id": sig_id, "run": run_num}


def main() -> int:
    publish_precompute.lower_process_priority()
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
