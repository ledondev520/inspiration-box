"""Cookie-gated Inspiration Spark Engine: Mid-Distance Collider, Episode Challenger, Daily Deck & Spark Inbox."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import random
import re
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import rag_routes
import spark_expand

try:
    import box_content_hygiene as _hygiene  # type: ignore
except Exception:
    _hygiene = None

try:
    import numpy as np  # type: ignore
except Exception:
    np = None

TZ_CST = dt.timezone(dt.timedelta(hours=8))
SPARK_LOCK = threading.Lock()
CACHE_LOCK = threading.Lock()
_STARMAP_MEM_CACHE: tuple[str, int, int, dict, list[dict]] | None = None
_SPARK_CACHE_MEM: tuple[str, int, int, dict] | None = None
_CLUE_CHECKED_IDS: set[str] = set()
_CLUE_BG_LOCK = threading.Lock()
_CLUE_BG_RUNNING = False
MAX_SPARKS = 240
MAX_CACHE = 320
MEDIA_LABEL = {"note": "笔记", "image": "图片", "pdf": "文档", "pptx": "PPT", "video": "视频"}


def _sparks_path(data_dir: Path) -> Path:
    return data_dir / "sparks.json"


def _cache_path(data_dir: Path) -> Path:
    return data_dir / "spark_cache.json"


def _read_json(path: Path, default: dict) -> dict:
    if not path.is_file():
        return dict(default)
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    return dict(default)


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def read_sparks(data_dir: Path) -> list[dict]:
    with SPARK_LOCK:
        data = _read_json(_sparks_path(data_dir), {"items": []})
        items = data.get("items")
        return list(items) if isinstance(items, list) else []


def _load_starmap_bundle(data_dir: Path, published_dir: Path) -> tuple[dict, list[dict], tuple]:
    global _STARMAP_MEM_CACHE
    for cand in (published_dir / "starmap_result.json", data_dir / "starmap_result.json"):
        if cand.is_file():
            try:
                st = cand.stat()
                key = (str(cand), st.st_mtime_ns, st.st_size)
                cached = _STARMAP_MEM_CACHE
                if cached and cached[:3] == key:
                    return cached[3], cached[4], key
                obj = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(obj, dict):
                    islands = [
                        x for x in (obj.get("islands") or [])
                        if isinstance(x, dict) and x.get("title") and not _is_noise_doc(x)
                    ]
                    _STARMAP_MEM_CACHE = (key[0], key[1], key[2], obj, islands)
                    return obj, islands, key
            except Exception:
                continue
    return {}, [], ("", 0, 0)


def _load_starmap_json(data_dir: Path, published_dir: Path) -> dict:
    return _load_starmap_bundle(data_dir, published_dir)[0]


def _get_spark_pools(idx: dict) -> dict:
    return spark_expand.get_spark_pools(sys.modules[__name__], idx)


def _is_noise_doc(d: dict) -> bool:
    if not _hygiene or not isinstance(d, dict):
        return False
    noisy, _ = _hygiene.is_backend_noise(
        str(d.get("title") or ""),
        str(d.get("path") or d.get("rel_path") or ""),
        str(d.get("folder") or d.get("top_folder") or ""),
        str(d.get("summary") or d.get("snippet") or d.get("excerpt") or ""),
    )
    return noisy


def _doc_card(d: dict) -> dict:
    raw_title = str(d.get("title") or "")
    run_m = re.match(r"^R0*(\d{1,3})\b", raw_title, flags=re.IGNORECASE)
    run_num = int(d.get("run_number") or 0) or (int(run_m.group(1)) if run_m else None)
    title = (_hygiene.clean_human_title(raw_title, str(d.get("path") or "")) if _hygiene else raw_title) or raw_title
    raw_sum = str(d.get("summary") or d.get("snippet") or "")
    snippet = _hygiene.clean_human_excerpt(raw_sum, title=title, max_len=150) if _hygiene else re.sub(r"\s+", " ", raw_sum).strip()
    if len(snippet) > 150:
        snippet = snippet[:150].rstrip() + "..."
    mt = str(d.get("media_type") or "note")
    grp = str(d.get("group") or "legacy")
    folder = str(d.get("folder") or "其他")[:40]
    src_lbl = _hygiene.friendly_source_label(mt, grp, folder) if _hygiene else MEDIA_LABEL.get(mt, "笔记")
    return {
        "id": str(d.get("id") or ""),
        "title": title[:96],
        "folder": folder,
        "group": grp,
        "media_type": mt,
        "media_label": MEDIA_LABEL.get(mt, "笔记"),
        "source_label": src_lbl,
        "snippet": snippet,
        "tags": list(d.get("tags") or [])[:4],
        "run_number": run_num,
    }


def _find_anchor_idx(idx: dict, run_number: int | None, starred_runs: set[int], mode: str, rng: random.Random, pools: dict | None = None) -> int | None:
    docs = idx.get("docs") or []
    if not docs:
        return None
    p = pools if pools is not None else _get_spark_pools(idx)
    noise_set = p["noise_set"]
    if run_number:
        pat = re.compile(rf"\bR0*{run_number}\b|第\s*{run_number}\s*期", re.IGNORECASE)
        hits = [i for i, d in enumerate(docs) if i not in noise_set and (pat.search(d.get("title") or "") or pat.search(d.get("path") or ""))]
        if hits:
            note_hits = [i for i in hits if d_is_note(docs[i])]
            return note_hits[0] if note_hits else hits[0]

    box_idxs = p["box_note_idxs"]
    if mode == "starred" and starred_runs:
        star_idxs = []
        for rn in starred_runs:
            pat = re.compile(rf"\bR0*{rn}\b|第\s*{rn}\s*期", re.IGNORECASE)
            star_idxs.extend([i for i in box_idxs if pat.search(docs[i].get("title") or "") or pat.search(docs[i].get("path") or "")])
        if star_idxs:
            return rng.choice(star_idxs)
    if mode == "crossmedia":
        mm = p["crossmedia_idxs"]
        if mm:
            return rng.choice(mm)
    if box_idxs:
        return rng.choice(box_idxs)
    valid = p["valid_idxs"]
    return rng.choice(valid) if valid else 0


def d_is_note(d: dict) -> bool:
    return str(d.get("media_type") or "note") == "note"


def _top_folder(d: dict) -> str:
    f = str(d.get("folder") or "").strip()
    return f.split("/")[0] if "/" in f else f


def pick_collision(
    data_dir: Path,
    published_dir: Path,
    manifest: dict,
    feedback_items: dict,
    mode: str = "serendipity",
    seed: int | None = None,
    run_number: int | None = None,
) -> dict:
    idx = rag_routes._get_index(data_dir, published_dir)
    if seed is None:
        seed = int(time.time() * 1000) & 0x7FFFFFFF
    rng = random.Random(seed)
    starred_runs = {
        int(k) for k, v in (feedback_items or {}).items()
        if str(k).isdigit() and isinstance(v, dict) and v.get("rating") in ("spark", "deep")
    }

    if not idx or not idx.get("docs"):
        items = manifest.get("items") or []
        if len(items) >= 2:
            a, b = rng.sample(items, 2)
            return {
                "ok": True, "mode": mode, "seed": seed, "similarity_pct": 54,
                "bridge_reason": "跨期双主题随机碰撞",
                "card_a": _manifest_card(a), "card_b": _manifest_card(b),
                "llm_enabled": rag_routes._llm_config() is not None,
            }
        return {"ok": False, "error": "index_not_ready"}

    docs = idx["docs"]
    pools = _get_spark_pools(idx)
    top_folders = pools["top_folders"]
    vec_pack = idx.get("vec_pack")
    vecs = vec_pack[0] if isinstance(vec_pack, tuple) and len(vec_pack) == 2 else idx.get("vectors")
    doc_to_row = vec_pack[1] if isinstance(vec_pack, tuple) and len(vec_pack) == 2 else None
    anchor_i = _find_anchor_idx(idx, run_number, starred_runs, mode, rng, pools=pools)
    if anchor_i is None:
        return {"ok": False, "error": "no_docs"}
    doc_a = docs[anchor_i]
    folder_a = top_folders[anchor_i]
    mt_a = doc_a.get("media_type") or "note"

    best_idx = None
    best_sim = 0.54
    reason = "看着不搭边，放在一起刚好能擦出火花"

    if np is not None and vecs is not None:
        a_row = int(doc_to_row[anchor_i]) if (doc_to_row is not None and anchor_i < len(doc_to_row)) else anchor_i
        if 0 <= a_row < len(vecs):
            a_vec = vecs[a_row]
            if float(np.linalg.norm(a_vec)) > 1e-6:
                row_sims = (vecs @ a_vec).tolist()
                cands: list[tuple[int, float]] = []
                lo, hi = (0.40, 0.68)
                for j in pools["cand_35_idxs"]:
                    if j == anchor_i or top_folders[j] == folder_a:
                        continue
                    r_j = int(doc_to_row[j]) if (doc_to_row is not None and j < len(doc_to_row)) else j
                    if not (0 <= r_j < len(row_sims)):
                        continue
                    sim_v = row_sims[r_j]
                    if not (lo <= sim_v <= hi):
                        continue
                    dj = docs[j]
                    if mode == "crossmedia" and (dj.get("media_type") or "note") == mt_a:
                        continue
                    if mode == "island" and str(dj.get("group") or "").startswith("box"):
                        continue
                    cands.append((j, sim_v))
                if not cands:
                    for j in pools["cand_30_idxs"]:
                        if j == anchor_i or top_folders[j] == folder_a:
                            continue
                        r_j = int(doc_to_row[j]) if (doc_to_row is not None and j < len(doc_to_row)) else j
                        if not (0 <= r_j < len(row_sims)):
                            continue
                        sim_v = row_sims[r_j]
                        if 0.30 <= sim_v <= 0.78:
                            cands.append((j, sim_v))
                if cands:
                    cands.sort(key=lambda kv: abs(kv[1] - 0.55))
                    pool = cands[: min(24, len(cands))]
                    best_idx, best_sim = rng.choice(pool)
                    if docs[best_idx].get("media_type") != mt_a:
                        reason = f"跨着放一起看看（{MEDIA_LABEL.get(mt_a, '笔记')} 配 {MEDIA_LABEL.get(docs[best_idx].get('media_type', 'note'), '笔记')}）"

    if best_idx is None:
        other = [i for i in pools["cand_35_idxs"] if i != anchor_i and top_folders[i] != folder_a]
        best_idx = rng.choice(other) if other else (anchor_i + 1) % len(docs)
        best_sim = 0.52

    return {
        "ok": True,
        "mode": mode,
        "seed": seed,
        "similarity_pct": max(1, min(99, int(round(best_sim * 100)))),
        "bridge_reason": reason,
        "card_a": _doc_card(doc_a),
        "card_b": _doc_card(docs[best_idx]),
        "llm_enabled": rag_routes._llm_config() is not None,
    }


def _manifest_card(it: dict) -> dict:
    v = it.get("visual") or {}
    return {
        "id": f"run-{it.get('run_number')}",
        "title": str(v.get("short_title") or it.get("topic") or "")[:96],
        "folder": "00-每日惊喜盒",
        "group": "box",
        "media_type": "note",
        "media_label": "灵感盒",
        "snippet": str(v.get("for_you_one") or it.get("summary") or "")[:150],
        "tags": [str(v.get("pillar") or "ai")],
        "run_number": int(it.get("run_number") or 0) or None,
    }


def _build_daily_deck_cached(data_dir: Path, published_dir: Path, manifest: dict, feedback_items: dict, refresh: int = 0) -> tuple[dict, str]:
    return spark_expand.build_daily_deck_cached(sys.modules[__name__], data_dir, published_dir, manifest, feedback_items, refresh=refresh)


def build_daily_deck(data_dir: Path, published_dir: Path, manifest: dict, feedback_items: dict, refresh: int = 0) -> dict:
    return _build_daily_deck_cached(data_dir, published_dir, manifest, feedback_items, refresh=refresh)[0]


def _call_raw_llm(prompt: str, max_tokens: int = 720, temperature: float = 0.45, timeout: float = 18.0) -> tuple[str | None, str]:
    txt, reason, model = rag_routes.call_gemini_text(
        prompt, max_tokens=max_tokens, temperature=temperature, timeout=timeout
    )
    return (txt, model) if txt else (None, reason or "empty")


def _parse_json_obj(raw_text: str | None) -> dict | None:
    if not raw_text:
        return None
    s = raw_text.strip()
    m = re.search(r"\{[\s\S]*\}", s)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _clean_line(s: str, limit: int = 160) -> str:
    txt = _hygiene.strip_emoji_and_latex(str(s or "")) if _hygiene else re.sub(r"[\U00010000-\U0010ffff\u2600-\u27bf]", "", str(s or ""))
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:limit]


def _read_cache_store_locked(data_dir: Path) -> dict:
    global _SPARK_CACHE_MEM
    cpath = _cache_path(data_dir)
    if not cpath.is_file():
        return {"entries": {}}
    try:
        st = cpath.stat()
        key = (str(cpath), st.st_mtime_ns, st.st_size)
        cached = _SPARK_CACHE_MEM
        if cached and cached[:3] == key:
            return cached[3]
        obj = json.loads(cpath.read_text(encoding="utf-8"))
        if isinstance(obj, dict):
            _SPARK_CACHE_MEM = (key[0], key[1], key[2], obj)
            return obj
    except Exception:
        pass
    return {"entries": {}}


def _cache_get(data_dir: Path, key: str) -> dict | None:
    with CACHE_LOCK:
        store = _read_cache_store_locked(data_dir)
        val = (store.get("entries") or {}).get(key)
        return dict(val) if isinstance(val, dict) else None


def _cache_set(data_dir: Path, key: str, value: dict) -> None:
    global _SPARK_CACHE_MEM
    with CACHE_LOCK:
        store = _read_cache_store_locked(data_dir)
        entries = dict(store.get("entries") or {}) if isinstance(store.get("entries"), dict) else {}
        entries[key] = {**value, "cached_at": int(time.time())}
        if len(entries) > MAX_CACHE:
            oldest = sorted(entries.items(), key=lambda kv: int((kv[1] or {}).get("cached_at") or 0))
            for k_drop, _ in oldest[: len(entries) - MAX_CACHE]:
                entries.pop(k_drop, None)
        payload = {"entries": entries}
        cpath = _cache_path(data_dir)
        _write_json(cpath, payload)
        try:
            st = cpath.stat()
            _SPARK_CACHE_MEM = (str(cpath), st.st_mtime_ns, st.st_size, payload)
        except Exception:
            _SPARK_CACHE_MEM = None


def _ignite_collision(data_dir: Path, card_a: dict, card_b: dict, force: bool = False) -> dict:
    ta = _clean_line(card_a.get("title") or "卡片 A", 90)
    tb = _clean_line(card_b.get("title") or "卡片 B", 90)
    sa = _clean_line(card_a.get("snippet") or "", 260)
    sb = _clean_line(card_b.get("snippet") or "", 260)
    ck = "col:" + hashlib.sha1(f"{ta}||{tb}".encode("utf-8")).hexdigest()[:16]
    if not force:
        hit = _cache_get(data_dir, ck)
        if hit and isinstance(hit.get("sparks"), list):
            return {**hit, "cached": True}

    prompt = (
        "你和用户是两个聪明又爱说大实话的朋友，在咖啡馆聊天。把下面两张看着不搭边的笔记凑到一块，聊聊能擦出什么好玩又实用的新点子。\n"
        "说话硬规定：全程讲人话，严禁掉书袋，严禁使用非遍历性、赋能、抓手、闭环、范式、颗粒度、底层逻辑、嫁接等黑话，严禁 emoji，严禁公式代码。\n"
        "严格只输出 JSON："
        '{"hook":"用一句聊天大白话说清这两件事其实哪儿相通（<=34字）","sparks":['
        '{"tag":"能做的小东西","title":"一听就懂的小工具或服务名（<=16字）","body":"具体干嘛用、谁会买单、为啥比现在省事（<=65字）"},'
        '{"tag":"反常识角度","title":"让人愣一下的直白观点（<=20字）","body":"大家平时怎么想错了、真相其实是什么（<=65字）"},'
        '{"tag":"今晚就能试","title":"半小时就能测的小动作（<=16字）","body":"今晚不花钱怎么立刻验证这主意靠不靠谱（<=65字）"}'
        "]}\n\n"
        f"笔记 A：《{ta}》\n内容：{sa}\n\n"
        f"笔记 B：《{tb}》\n内容：{sb}"
    )
    raw, model_used = _call_raw_llm(prompt, max_tokens=620, temperature=0.55)
    parsed = _parse_json_obj(raw)
    if parsed and isinstance(parsed.get("sparks"), list) and len(parsed["sparks"]) >= 2:
        sparks = [
            {
                "tag": _clean_line(sp.get("tag") or f"点子 {i}", 16),
                "title": _clean_line(sp.get("title") or "", 40),
                "body": _clean_line(sp.get("body") or "", 130),
            }
            for i, sp in enumerate(parsed["sparks"][:3], 1) if isinstance(sp, dict)
        ]
        res = {
            "ok": True,
            "kind": "collide",
            "synthesized": True,
            "model": model_used,
            "hook": _clean_line(parsed.get("hook") or f"把《{ta[:16]}》的招数用到《{tb[:16]}》上，能省掉一大半白费劲。", 70),
            "sparks": sparks,
        }
        _cache_set(data_dir, ck, res)
        return res

    return {
        "ok": True,
        "kind": "collide",
        "synthesized": False,
        "model": "",
        "hook": f"把《{ta[:18]}》里避坑的招数，直接搬到《{tb[:18]}》里用，能少走不少弯路。",
        "sparks": [
            {"tag": "能做的小东西", "title": "三分钟自查清单", "body": f"把《{ta[:14]}》里最容易忽略的几条做成勾选表，直接套在《{tb[:14]}》的事情上用。"},
            {"tag": "反常识角度", "title": "为什么照搬别人反而踩坑", "body": f"把《{ta[:14]}》和《{tb[:14]}》摆在一起看，就能发现大多数人漏掉的前提条件。"},
            {"tag": "今晚就能试", "title": "挑 3 条真案例比一比", "body": "找手头 3 件真实小事，按老办法和新办法各试一遍，看看哪边真的更省时间。"},
        ],
    }


def _pick_guest_box_collision(manifest: dict, feedback_items: dict, seed: int, run_number: int | None = None) -> dict:
    """Guest-safe collision strictly between two published non-dismissed Inspiration Box episodes (zero legacy notes!)."""
    fb = feedback_items or {}
    dismissed = {int(k) for k, v in fb.items() if str(k).isdigit() and isinstance(v, dict) and v.get("rating") == "dismiss"}
    items = [it for it in (manifest.get("items") or []) if int(it.get("run_number") or 0) not in dismissed]
    if len(items) < 2:
        return {"ok": False, "error": "not_enough_items"}
    rng = random.Random(seed)
    a = next((x for x in items if run_number and int(x.get("run_number") or 0) == run_number), None) or rng.choice(items)
    pa = str((a.get("visual") or {}).get("pillar") or "")
    cross = [x for x in items if x is not a and str((x.get("visual") or {}).get("pillar") or "") != pa]
    b = rng.choice(cross if cross else [x for x in items if x is not a])
    return {
        "ok": True,
        "mode": "box_public",
        "seed": seed,
        "similarity_pct": rng.randint(46, 62),
        "bridge_reason": "把两期不同话题放在一起撞出新点子",
        "card_a": _manifest_card(a),
        "card_b": _manifest_card(b),
        "llm_enabled": rag_routes._llm_config() is not None,
    }


def _ignite_challenge(data_dir: Path, published_dir: Path, manifest: dict, run_number: int, angle: str, force: bool = False, is_guest: bool = False, dismissed_runs: set[int] | None = None) -> dict:
    if is_guest and dismissed_runs and run_number in dismissed_runs:
        return {"ok": False, "error": "run_not_found"}
    items = manifest.get("items") or []
    it = next((x for x in items if int(x.get("run_number") or 0) == run_number), None)
    if not it:
        return {"ok": False, "error": "run_not_found"}
    angle = angle if angle in ("devil", "flip10x", "bet30m", "all") else "all"
    ck = f"{'chg_pub' if is_guest else 'chg'}:{run_number}:{angle}"
    if not force:
        hit = _cache_get(data_dir, ck)
        if hit and isinstance(hit.get("points"), list):
            return {**hit, "cached": True}

    v = it.get("visual") or {}
    title = _clean_line(it.get("topic") or v.get("short_title") or f"第 {run_number} 期", 110)
    for_you = "；".join(str(x) for x in (v.get("for_you") or [])[:3])
    summary = _clean_line(it.get("summary") or v.get("for_you_one") or "", 320)
    md_head = _clean_line(re.sub(r"[#*`>\[\]()]", " ", str(it.get("markdown") or ""))[:700], 600)

    echoes: list[dict] = []
    if not is_guest:
        idx = rag_routes._get_index(data_dir, published_dir)
        raw_echoes = rag_routes._retrieve(idx, title, top_k=4, scope="legacy", media_type="all") if idx else []
        echoes = [e for e in raw_echoes if not _is_noise_doc(e)][:2]
    echo_txt = "；".join(f"《{e['title']}》" for e in echoes)

    angle_desc = {
        "devil": '只生成 2 条最狠的唱反调（tag 填 "唱唱反调"），用大白话点出这篇结论在什么真实情况下会算错账或行不通。',
        "flip10x": '只生成 2 条换个场景用（tag 填 "换个场景用"），把里面的招数搬到做副业/小工具/写提案里，说出具体怎么借用。',
        "bet30m": '只生成 2 条今晚就能试（tag 填 "今晚就能试"），别写宏大计划，只给半小时内立刻能验证的具体动作。',
        "all": '生成 3 条，tag 依次为 "唱唱反调"、"换个场景用"、"今晚就能试"。',
    }[angle]

    prompt = (
        "你是个直性子、说话不拐弯的老朋友。请针对下面这期内容用简体中文大白话输出严格 JSON（严禁黑话套话、严禁 emoji、严禁公式代码）：\n"
        f"{angle_desc}\n"
        '格式：{"points":[{"tag":"唱唱反调","title":"一句大实话小标题（<=18字）","body":"直接说人话给出反例、新用法或半小时试法（<=72字）"}]}\n\n'
        f"第 {run_number} 期：{title}\n核心要点：{for_you or summary}\n正文摘录：{md_head}\n"
        + (f"库里以前记过相关笔记：{echo_txt}\n" if echo_txt else "")
    )
    raw, model_used = _call_raw_llm(prompt, max_tokens=560, temperature=0.45)
    parsed = _parse_json_obj(raw)
    if parsed and isinstance(parsed.get("points"), list) and parsed["points"]:
        points = [
            {
                "tag": _clean_line(p.get("tag") or "追问", 16),
                "title": _clean_line(p.get("title") or "", 42),
                "body": _clean_line(p.get("body") or "", 140),
            }
            for p in parsed["points"][:3] if isinstance(p, dict)
        ]
        res = {
            "ok": True, "kind": "challenge", "run_number": run_number, "angle": angle,
            "synthesized": True, "model": model_used, "points": points,
            "echoes": [{"title": e["title"], "folder": e["folder"], "media_label": MEDIA_LABEL.get(e["media_type"], "笔记")} for e in echoes],
        }
        _cache_set(data_dir, ck, res)
        return res

    fallback_map = {
        "devil": [{"tag": "唱唱反调", "title": "换个场景这笔账可能不对", "body": f"看《{title[:20]}》时先反问一句：如果预算减半或者人手只有一个人，这个结论还站得住脚吗？"}],
        "flip10x": [{"tag": "换个场景用", "title": "做成 1 页顺手小清单", "body": f"别光看热闹，把《{title[:20]}》里最管用的那 3 步写进下次干活前的检查单里。"}],
        "bet30m": [{"tag": "今晚就能试", "title": "拿手头 1 件小事马上试", "body": "挑今天正在做的一件事，照着第 1 条建议改一下做法，30 分钟后看有没有真省事。"}],
    }
    pts = fallback_map[angle] if angle != "all" else (fallback_map["devil"] + fallback_map["flip10x"] + fallback_map["bet30m"])
    return {
        "ok": True, "kind": "challenge", "run_number": run_number, "angle": angle,
        "synthesized": False, "model": "", "points": pts,
        "echoes": [{"title": e["title"], "folder": e["folder"], "media_label": MEDIA_LABEL.get(e["media_type"], "笔记")} for e in echoes],
    }


_URL_RE = re.compile(r"https?://[^\s<>\"'\]]+", re.IGNORECASE)
_DROP_QS_EXACT = {
    "fbclid", "gclid", "spm", "spm_id_from", "vd_source", "from", "isappinstalled",
    "ref", "share_token", "xsec_token", "xsec_source", "share_from_user_hidden",
    "chksm", "scene", "mpshare", "srcid", "poc_token", "sharer_shareinfo",
    "sharer_shareinfo_first", "s", "t", "a",
}


def _normalize_url_key(raw_url: str) -> str:
    u = (raw_url or "").strip().rstrip(".,);")
    if not u:
        return ""
    try:
        p = urlparse(u)
    except Exception:
        return u.lower()
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host in ("twitter.com", "mobile.twitter.com", "mobile.x.com"):
        host = "x.com"
    path = re.sub(r"/+$", "", p.path or "") or "/"
    q_pairs = parse_qsl(p.query or "", keep_blank_values=False)
    if host == "x.com" and re.search(r"/status/\d+", path, re.IGNORECASE):
        path = path.lower()
        q_pairs = []
    elif host == "mp.weixin.qq.com":
        if path.startswith("/s/") and len(path) > 3:
            q_pairs = []
        else:
            q_pairs = [(k, v) for k, v in q_pairs if k in ("__biz", "mid", "idx", "sn")]
    elif host.endswith("xiaohongshu.com") and ("/explore/" in path or "/discovery/item/" in path):
        q_pairs = []
    elif host.endswith("bilibili.com") and "/video/" in path:
        q_pairs = [(k, v) for k, v in q_pairs if k == "p"]
    else:
        q_pairs = [
            (k, v) for k, v in q_pairs
            if not k.lower().startswith("utm_") and k.lower() not in _DROP_QS_EXACT
        ]
    q_pairs.sort()
    return urlunparse(("https", host, path, "", urlencode(q_pairs), ""))


def _spark_dedupe_key(text: str, url: str = "") -> str:
    explicit = (url or "").strip()
    if explicit:
        return "url:" + _normalize_url_key(explicit)
    m = _URL_RE.search(text or "")
    if m:
        return "url:" + _normalize_url_key(m.group(0))
    norm = re.sub(r"\s+", " ", (text or "")).strip().lower()
    return "txt:" + norm


def find_duplicate_spark(data_dir: Path, text: str, url: str = "") -> tuple[dict | None, int]:
    key = _spark_dedupe_key(text, url)
    with SPARK_LOCK:
        store = _read_json(_sparks_path(data_dir), {"items": []})
        items = store.get("items") if isinstance(store.get("items"), list) else []
        for it in items:
            if not isinstance(it, dict):
                continue
            if _spark_dedupe_key(str(it.get("text") or ""), str(it.get("url") or "")) == key:
                return it, len(items)
        return None, len(items)


def compute_echoes(data_dir: Path, published_dir: Path, query_text: str, exclude_id: str = "") -> list[dict]:
    idx = rag_routes._get_index(data_dir, published_dir)
    raw_echoes = rag_routes._retrieve(idx, query_text, top_k=7, scope="all", media_type="all") if idx else []
    echoes: list[dict] = []
    skip_id = f"spark-{exclude_id}" if exclude_id else ""
    for e in raw_echoes:
        if _is_noise_doc(e):
            continue
        eid = str(e.get("id") or "")
        if skip_id and (eid == skip_id or eid.startswith(f"{skip_id}#")):
            continue
        raw_et = str(e.get("title") or "")
        if eid.startswith("spark-") and re.match(r"^\[闪念\]\s*https?://", raw_et, re.IGNORECASE):
            continue
        et = (_hygiene.clean_human_title(raw_et, str(e.get("path") or "")) if _hygiene else raw_et) or raw_et
        es = _hygiene.clean_human_excerpt(e["snippet"], title=et, max_len=110) if _hygiene else e["snippet"][:110]
        echoes.append({
            "id": eid,
            "title": et,
            "folder": e["folder"],
            "media_type": e["media_type"],
            "media_label": MEDIA_LABEL.get(e["media_type"], "笔记"),
            "relevance_pct": e["relevance_pct"],
            "snippet": es[:110],
        })
        if len(echoes) >= 3:
            break
    return echoes


def add_spark(
    data_dir: Path,
    published_dir: Path,
    text: str,
    tag: str = "",
    source_run: int | None = None,
    pair_titles: list[str] | None = None,
    url: str = "",
    skip_echoes: bool = False,
) -> dict:
    clean_text = _clean_line(text, 600)
    clean_tag = _clean_line(tag or "闪念", 20)
    dedupe_key = _spark_dedupe_key(clean_text, url)
    existing, total_now = find_duplicate_spark(data_dir, clean_text, url)
    if existing is not None:
        return {"ok": True, "duplicate": True, "item": existing, "total": total_now}
    echoes = [] if skip_echoes else compute_echoes(data_dir, published_dir, clean_text)
    now_iso = dt.datetime.now(TZ_CST).isoformat(timespec="seconds")
    sid = f"sp-{int(time.time() * 1000)}-{hashlib.sha1(clean_text.encode('utf-8')).hexdigest()[:6]}"
    entry = {
        "id": sid,
        "text": clean_text,
        "tag": clean_tag,
        "source_run": source_run,
        "pair_titles": [ _clean_line(x, 60) for x in (pair_titles or [])[:2] if x ],
        "echoes": echoes,
        "created_at": now_iso,
    }
    if url:
        entry["url"] = url.strip()[:600]
    with SPARK_LOCK:
        store = _read_json(_sparks_path(data_dir), {"items": []})
        items = store.get("items") if isinstance(store.get("items"), list) else []
        for it in items:
            if isinstance(it, dict) and _spark_dedupe_key(str(it.get("text") or ""), str(it.get("url") or "")) == dedupe_key:
                return {"ok": True, "duplicate": True, "item": it, "total": len(items)}
        items.insert(0, entry)
        items = items[:MAX_SPARKS]
        _write_json(_sparks_path(data_dir), {"updated_at": now_iso, "items": items})
        total = len(items)
    return {"ok": True, "duplicate": False, "item": entry, "total": total}


def _kick_clue_refresh(data_dir: Path, published_dir: Path, load_manifest_fn, ids: list[str]) -> None:
    global _CLUE_BG_RUNNING
    with _CLUE_BG_LOCK:
        if _CLUE_BG_RUNNING:
            return
        _CLUE_BG_RUNNING = True
    target_ids = set(ids)

    def _run() -> None:
        global _CLUE_BG_RUNNING
        try:
            idx = rag_routes._get_index(data_dir, published_dir)
            if not idx:
                return
            manifest = load_manifest_fn()
            spark_mod = sys.modules[__name__]
            found: dict[str, list[dict]] = {}
            for it in read_sparks(data_dir)[:15]:
                sid = str(it.get("id") or "")
                if sid not in target_ids:
                    continue
                clues = spark_expand.find_new_clues_for_spark(spark_mod, idx, manifest, it)
                if clues:
                    found[sid] = clues
                _CLUE_CHECKED_IDS.add(sid)
            if found:
                now_iso = dt.datetime.now(TZ_CST).isoformat(timespec="seconds")
                with SPARK_LOCK:
                    store = _read_json(_sparks_path(data_dir), {"items": []})
                    cur_items = store.get("items") if isinstance(store.get("items"), list) else []
                    for it in cur_items:
                        sid = str(it.get("id") or "")
                        if sid in found and not it.get("new_clues"):
                            it["new_clues"] = found[sid]
                    _write_json(_sparks_path(data_dir), {"updated_at": now_iso, "items": cur_items})
        except Exception:
            pass
        finally:
            with _CLUE_BG_LOCK:
                _CLUE_BG_RUNNING = False

    threading.Thread(target=_run, daemon=True).start()


def delete_spark(data_dir: Path, spark_id: str) -> dict:
    now_iso = dt.datetime.now(TZ_CST).isoformat(timespec="seconds")
    with SPARK_LOCK:
        store = _read_json(_sparks_path(data_dir), {"items": []})
        items = store.get("items") if isinstance(store.get("items"), list) else []
        next_items = [x for x in items if str(x.get("id") or "") != spark_id]
        removed = len(next_items) != len(items)
        _write_json(_sparks_path(data_dir), {"updated_at": now_iso, "items": next_items})
    if removed:
        spark_expand.delete_clipping(data_dir, spark_id)
    return {"ok": True, "removed": removed, "total": len(next_items)}


def handle_get(handler, path: str, qs: dict, data_dir: Path, published_dir: Path, load_manifest_fn, read_feedback_fn, sync_token: str = "") -> bool:
    if spark_expand.handle_get(sys.modules[__name__], handler, path, data_dir, load_manifest_fn, read_feedback_fn, sync_token=sync_token, qs=qs):
        return True
    if path == "/api/sync/sparks":
        auth = handler.headers.get("Authorization", "")
        if not sync_token or not auth.startswith("Bearer ") or not hmac.compare_digest(auth[7:].strip(), sync_token):
            handler.send_json(401, {"error": "unauthorized"})
            return True
        items = read_sparks(data_dir)
        handler.send_json(200, {"ok": True, "total": len(items), "items": items})
        return True

    if path == "/api/shortcut/install":
        role = handler.auth_role()
        if role is None:
            handler.send_json(401, {"error": "auth_required"})
            return True
        if role != "owner":
            handler.send_json(403, {"error": "owner_only"})
            return True
        sc_path = data_dir / "private" / "feed-inspiration-box.shortcut"
        if not sc_path.is_file():
            handler.send_json(404, {"error": "shortcut_not_ready"})
            return True
        raw_sc = sc_path.read_bytes()
        handler.send_response(200)
        handler.send_header("Content-Type", "application/octet-stream")
        handler.send_header("Content-Disposition", "attachment; filename=\"feed-inspiration-box.shortcut\"; filename*=UTF-8''%E6%8A%95%E5%96%82%E7%81%B5%E6%84%9F%E7%9B%92.shortcut")
        handler.send_header("Content-Length", str(len(raw_sc)))
        handler.send_header("Cache-Control", "private, no-store")
        handler.end_headers()
        if handler.command != "HEAD":
            handler.wfile.write(raw_sc)
        return True

    if path not in ("/api/spark/daily", "/api/spark/collide", "/api/spark/inbox", "/api/radar/aihot"):
        return False

    role = handler.auth_role()
    if role is None:
        handler.send_json(401, {"error": "auth_required"})
        return True
    is_guest = role == "guest"
    if is_guest and path not in ("/api/spark/collide", "/api/radar/aihot"):
        handler.send_json(403, {"error": "owner_only"})
        return True

    if path == "/api/radar/aihot":
        feed_p = published_dir / "aihot_feed.json"
        if not feed_p.is_file():
            alt_p = Path("/var/lib/ultra-runner/feeds/aihot_feed.json")
            feed_p = alt_p if alt_p.is_file() else feed_p
        payload = {"ok": True, "updated_at": "", "counts": {"aihot_hot": 0, "aihot_item": 0, "other": 0}, "items": []}
        if feed_p.is_file():
            try:
                raw = json.loads(feed_p.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    payload.update(raw)
            except Exception:
                pass
        queued_urls: set[str] = set()
        if not is_guest:
            for sp in read_sparks(data_dir):
                u = str(sp.get("url") or "").strip().rstrip("/").lower()
                if u:
                    queued_urls.add(u)
                m_u = re.search(r"https?://[^\s<>\"'\]]+", str(sp.get("text") or ""))
                if m_u:
                    queued_urls.add(m_u.group(0).rstrip(".,);/").lower())
        enriched = []
        for row in (payload.get("items") or []):
            if not isinstance(row, dict):
                continue
            u_norm = str(row.get("url") or "").strip().rstrip("/").lower()
            enriched.append({**row, "queued": bool(u_norm and u_norm in queued_urls)})
        payload["items"] = enriched
        payload["ok"] = True
        handler.send_json(200, payload, cache_control="private, no-cache")
        return True

    if path == "/api/spark/inbox":
        items = spark_expand.recover_stale_parsing(sys.modules[__name__], data_dir)
        unchecked = [
            str(it.get("id") or "")
            for it in items[:15]
            if not it.get("new_clues")
            and it.get("ingest_status") != "parsing"
            and not spark_expand._is_raw_url_text(str(it.get("text") or ""))
            and str(it.get("id") or "") not in _CLUE_CHECKED_IDS
        ]
        if unchecked:
            _kick_clue_refresh(data_dir, published_dir, load_manifest_fn, unchecked)
        handler.send_json(200, {"ok": True, "total": len(items), "items": items})
        return True

    manifest = load_manifest_fn()
    fb_items = (read_feedback_fn() or {}).get("items", {})

    if path == "/api/spark/daily":
        try:
            refresh = int((qs.get("refresh", ["0"])[0] or "0"))
        except ValueError:
            refresh = 0
        payload, etag = _build_daily_deck_cached(data_dir, published_dir, manifest, fb_items, refresh=refresh)
        handler.send_json(200, payload, cache_control="private, no-cache", etag=etag)
        return True

    if path == "/api/spark/collide":
        raw_seed = (qs.get("seed", [""])[0] or "").strip()
        seed = int(raw_seed) if raw_seed.isdigit() else (int(time.time() * 1000) & 0x7FFFFFFF)
        raw_run = (qs.get("run", [""])[0] or "").strip()
        run_num = int(raw_run) if raw_run.isdigit() else None
        if is_guest:
            handler.send_json(200, _pick_guest_box_collision(manifest, fb_items, seed=seed, run_number=run_num))
            return True
        mode = (qs.get("mode", ["serendipity"])[0] or "serendipity").strip().lower()
        if mode not in ("serendipity", "crossmedia", "island", "starred"):
            mode = "serendipity"
        payload = pick_collision(data_dir, published_dir, manifest, fb_items, mode=mode, seed=seed, run_number=run_num)
        handler.send_json(200, payload)
        return True

    return False


def _has_valid_sync_bearer(handler, sync_token: str) -> bool:
    if not sync_token:
        return False
    auth = handler.headers.get("Authorization", "")
    return auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip(), sync_token)


def handle_post(handler, path: str, data_dir: Path, published_dir: Path, load_manifest_fn, sync_token: str = "") -> bool:
    if spark_expand.handle_post(sys.modules[__name__], handler, path, data_dir, published_dir, load_manifest_fn, sync_token=sync_token):
        return True
    if path not in ("/api/spark/ignite", "/api/spark/inbox", "/api/spark/quick", "/api/spark/inbox/delete"):
        return False

    bearer_ok = path in ("/api/spark/inbox", "/api/spark/quick") and _has_valid_sync_bearer(handler, sync_token)
    role = "owner" if bearer_ok else handler.auth_role()
    if role is None:
        handler.send_json(401, {"error": "auth_required"})
        return True
    is_guest = role == "guest"
    if is_guest and path != "/api/spark/ignite":
        handler.send_json(403, {"error": "owner_only"})
        return True

    body = handler.read_json_body(16384)
    if not body:
        handler.send_json(400, {"error": "invalid_json"})
        return True

    if path in ("/api/spark/inbox", "/api/spark/quick"):
        raw_text = str(body.get("text") or "").strip()
        raw_url = str(body.get("url") or "").strip()
        raw_note = str(body.get("note") or "").strip()
        parts = [p for p in (raw_text, raw_note, raw_url) if p and (p == raw_text or p not in raw_text)]
        text = " ".join(parts).strip()
        if not text:
            handler.send_json(400, {"error": "empty_text", "message": "未检测到链接或文字内容"})
            return True
        default_tag = "手机快捷投喂" if path == "/api/spark/quick" else "闪念"
        tag = str(body.get("tag") or default_tag).strip()
        ext_url, ext_note = spark_expand.extract_url_and_note(raw_text, raw_url, raw_note)
        if ext_url:
            res = spark_expand.ingest_link_quick(
                sys.modules[__name__],
                data_dir,
                published_dir,
                ext_url,
                note=ext_note,
                tag=tag,
                sync_wait=0.0 if path == "/api/spark/quick" else 14.0,
            )
            handler.send_json(200 if res.get("ok") else 400, res)
            return True
        raw_run = body.get("source_run")
        src_run = int(raw_run) if isinstance(raw_run, int) or (isinstance(raw_run, str) and raw_run.isdigit()) else None
        pairs = body.get("pair_titles") if isinstance(body.get("pair_titles"), list) else None
        res = add_spark(data_dir, published_dir, text, tag=tag, source_run=src_run, pair_titles=pairs, url=raw_url)
        if res.get("duplicate"):
            res["message"] = f"这条已在灵感盒队列里了（共 {res.get('total', 1)} 条），未重复投喂"
        else:
            res["message"] = f"已投入灵感盒 VIP 队列（共 {res.get('total', 1)} 条），下期优先深挖"
        handler.send_json(200, res)
        return True

    if path == "/api/spark/inbox/delete":
        sid = str(body.get("id") or "").strip()
        if not sid:
            handler.send_json(400, {"error": "missing_id"})
            return True
        handler.send_json(200, delete_spark(data_dir, sid))
        return True

    if path == "/api/spark/ignite":
        if is_guest and not rag_routes.check_guest_ai_rate(handler.client_ip()):
            handler.send_json(429, {"error": "点太快啦，休息几分钟再试"})
            return True
        kind = str(body.get("kind") or "collide").strip().lower()
        force = False if is_guest else bool(body.get("force", False))
        if kind == "challenge":
            try:
                rn = int(body.get("run_number") or 0)
            except (TypeError, ValueError):
                rn = 0
            if rn <= 0:
                handler.send_json(400, {"error": "invalid_run_number"})
                return True
            angle = str(body.get("angle") or "all").strip().lower()
            manifest = load_manifest_fn()
            dismissed = rag_routes._guest_dismissed_runs(data_dir) if is_guest else None
            res = _ignite_challenge(data_dir, published_dir, manifest, rn, angle, force=force, is_guest=is_guest, dismissed_runs=dismissed)
            if is_guest and isinstance(res, dict):
                res = {**res, "model": ""}
            handler.send_json(200 if res.get("ok") else 404, res)
            return True

        card_a = body.get("card_a") if isinstance(body.get("card_a"), dict) else None
        card_b = body.get("card_b") if isinstance(body.get("card_b"), dict) else None
        if not card_a or not card_b:
            handler.send_json(400, {"error": "missing_cards"})
            return True
        if is_guest:
            dismissed = rag_routes._guest_dismissed_runs(data_dir)
            try:
                ra, rb = int(card_a.get("run_number") or 0), int(card_b.get("run_number") or 0)
            except (TypeError, ValueError):
                ra, rb = 0, 0
            items = load_manifest_fn().get("items") or []
            ia = next((x for x in items if int(x.get("run_number") or 0) == ra and ra not in dismissed), None)
            ib = next((x for x in items if int(x.get("run_number") or 0) == rb and rb not in dismissed), None)
            if not ia or not ib or ra == rb:
                handler.send_json(400, {"error": "invalid_guest_cards"})
                return True
            card_a, card_b = _manifest_card(ia), _manifest_card(ib)
        res = _ignite_collision(data_dir, card_a, card_b, force=force)
        if is_guest and isinstance(res, dict):
            res = {**res, "model": ""}
        handler.send_json(200, res)
        return True

    return False
