"""Extracted prototype theme bridge, manifest search, and feedback summary helpers for surprise-box."""

from __future__ import annotations

import hashlib
import re
import threading

DETAIL_ONLY_KEYS = (
    "markdown", "sources", "data_table", "cost_note", "slides", "audio_clips",
    "shorts", "images", "flow_media", "reusable_workflow", "docs_url", "note_path", "notebook",
    "flashcards", "quiz", "pptx", "pdf", "canvas",
)
SLIM_VISUAL_KEYS = ("pillar", "short_title", "for_you_one", "share_hook", "freshness_badge")

# Theme bridge + iframe height reporter injected into Slot D standalone prototypes.
PROTOTYPE_BRIDGE_LIGHT = """<style data-sbox-theme-bridge="light">
:root {
  color-scheme: light;
  --background: #ffffff;
  --foreground: #18181b;
  --card: #f8f8f6;
  --card-foreground: #18181b;
  --muted: #f1f1ee;
  --muted-foreground: #52525b;
  --secondary: #efefe9;
  --secondary-foreground: #18181b;
  --border: rgba(24, 24, 27, 0.12);
  --primary: #1f4a2c;
  --primary-foreground: #ffffff;
  --accent-surface: rgba(31, 74, 44, 0.08);
  --code-background: #f4f4f1;
  --success: #15803d;
  --warning: #b45309;
  --warning-surface: rgba(180, 83, 9, 0.09);
  --destructive: #b91c1c;
  --destructive-surface: rgba(185, 28, 28, 0.08);
  --chart-1: #1f4a2c;
  --chart-2: #0284c7;
  --chart-3: #d97706;
  --radius: 10px;
  --font-sans: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Hiragino Sans GB", sans-serif;
  --font-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
html, body { background: var(--background); color: var(--foreground); }
</style>"""

PROTOTYPE_BRIDGE_DARK = """<style data-sbox-theme-bridge="dark">
:root {
  color-scheme: dark;
  --background: #141417;
  --foreground: #f4f4f5;
  --card: #1c1c21;
  --card-foreground: #f4f4f5;
  --muted: #222228;
  --muted-foreground: #a1a1aa;
  --secondary: #26262d;
  --secondary-foreground: #e4e4e7;
  --border: rgba(255, 255, 255, 0.12);
  --primary: #b8e986;
  --primary-foreground: #0e0e10;
  --accent-surface: rgba(184, 233, 134, 0.12);
  --code-background: #18181d;
  --success: #86efac;
  --warning: #fbbf24;
  --warning-surface: rgba(251, 191, 36, 0.12);
  --destructive: #f87171;
  --destructive-surface: rgba(248, 113, 113, 0.12);
  --chart-1: #b8e986;
  --chart-2: #38bdf8;
  --chart-3: #f59e0b;
  --radius: 10px;
  --font-sans: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Hiragino Sans GB", sans-serif;
  --font-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
html, body { background: #141417 !important; color: #f4f4f5 !important; }
</style>"""

PROTOTYPE_RESIZER_JS = """<script data-sbox-resizer>
(function(){
  function send(){
    try {
      var h = Math.max(document.documentElement.scrollHeight || 0, document.body ? document.body.scrollHeight : 0);
      if (h > 100 && window.parent && window.parent !== window) {
        window.parent.postMessage({ type: "sbox-proto-height", height: h + 16 }, "*");
      }
    } catch (e) {}
  }
  window.addEventListener("load", send);
  if (typeof ResizeObserver !== "undefined") {
    var ro = new ResizeObserver(send);
    window.addEventListener("DOMContentLoaded", function(){ if (document.body) ro.observe(document.body); send(); });
  }
  setTimeout(send, 250);
  setTimeout(send, 900);
})();
</script>"""


def clean_snippet_text(text: str) -> str:
    s = re.sub(r"```[\s\S]*?```", " ", text or "")
    s = re.sub(r"[#>*`|\[\]()]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def make_snippet(text: str, needle: str, radius: int = 34) -> str:
    clean = clean_snippet_text(text)
    if not clean:
        return ""
    pos = clean.lower().find(needle)
    if pos < 0:
        pat = r"\s*".join(re.escape(ch) for ch in needle)
        m = re.search(pat, clean, flags=re.IGNORECASE)
        pos = m.start() if m else -1
    if pos < 0:
        return clean[: radius * 2]
    start = max(0, pos - radius)
    end = min(len(clean), pos + len(needle) + radius)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(clean) else ""
    return f"{prefix}{clean[start:end].strip()}{suffix}"


def build_search_doc(item: dict) -> dict:
    rn = int(item.get("run_number", 0) or 0)
    vis = item.get("visual") if isinstance(item.get("visual"), dict) else {}
    title = f"{item.get('topic', '')} {vis.get('short_title', '')}".strip()
    tool = f"{item.get('google_service', '')} {item.get('reusable_workflow', '')}".strip()
    summary = " ".join([
        str(item.get("summary", "")),
        str(vis.get("for_you_one", "")),
        " ".join(vis.get("for_you") or []),
    ]).strip()
    dt_obj = item.get("data_table") if isinstance(item.get("data_table"), dict) else {}
    dt_text = " ".join(
        [str(dt_obj.get("name", ""))]
        + [str(h) for h in (dt_obj.get("headers") or [])]
        + [" ".join(str(c) for c in row) for row in (dt_obj.get("rows") or [])]
    ).strip()
    md_text = str(item.get("markdown", ""))
    src_text = "\n".join(
        f"{s.get('title', '')} {s.get('markdown', '')}"
        for s in (item.get("sources") or [])
        if isinstance(s, dict)
    )
    return {
        "run_number": rn,
        "fields": [
            ("标题", 12, title, title.lower(), re.sub(r"\s+", "", title.lower())),
            ("工具", 8, tool, tool.lower(), re.sub(r"\s+", "", tool.lower())),
            ("摘要", 5, summary, summary.lower(), re.sub(r"\s+", "", summary.lower())),
            ("数据表", 3, dt_text, dt_text.lower(), ""),
            ("正文", 2, md_text, md_text.lower(), ""),
            ("参考原文", 1, src_text, src_text.lower(), ""),
        ],
    }


def search_items(search_docs: list[dict], query: str, limit: int = 36, exclude_runs: set[int] | None = None) -> list[dict]:
    q = (query or "").strip()
    if not q:
        return []
    run_match = re.fullmatch(r"(?:r|#)?0*(\d{1,3})|第\s*0*(\d{1,3})\s*期?", q, flags=re.IGNORECASE)
    target_run = int(run_match.group(1) or run_match.group(2)) if run_match else None
    terms = [t.lower() for t in re.split(r"\s+", q) if t]
    if not terms:
        return []

    hits: list[dict] = []
    for doc in search_docs:
        rn = doc["run_number"]
        if exclude_runs and rn in exclude_runs:
            continue
        if target_run is not None and rn == target_run:
            hits.append({"run_number": rn, "score": 100, "field": "期号", "snippet": f"直达第 {rn} 期"})
            continue
        total_score = 0
        best_field = ""
        best_weight = -1
        best_raw = ""
        best_term = terms[0]
        matched_all = True
        for term in terms:
            term_hit = False
            for fname, weight, raw_text, low_text, tight_text in doc["fields"]:
                if term in low_text or (tight_text and term in tight_text):
                    term_hit = True
                    total_score += weight
                    if weight > best_weight:
                        best_weight = weight
                        best_field = fname
                        best_raw = raw_text
                        best_term = term
            if not term_hit:
                matched_all = False
                break
        if matched_all and total_score > 0:
            hits.append({
                "run_number": rn,
                "score": total_score,
                "field": best_field,
                "snippet": make_snippet(best_raw, best_term),
            })
    hits.sort(key=lambda h: (-h["score"], -h["run_number"]))
    return hits[:limit]


def summarize_feedback(manifest: dict, fb: dict) -> dict:
    by_run = {str(it.get("run_number")): it for it in manifest.get("items", [])}
    items = fb.get("items", {})
    spark, deep, ok, dismissed, notes = [], [], [], [], []
    for k, v in sorted(items.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 0):
        meta = by_run.get(k, {})
        label = f"#{int(k):02d} [{meta.get('slot', '?')}] {meta.get('topic', '')}".strip()
        r = v.get("rating", "")
        if r == "spark":
            spark.append(label)
        elif r == "deep":
            deep.append(label)
        elif r == "dismiss":
            dismissed.append(label)
        elif r == "ok":
            ok.append(label)
        if v.get("note"):
            notes.append({
                "run_number": int(k) if k.isdigit() else k,
                "topic": meta.get("topic", ""),
                "rating": r,
                "note": v["note"],
                "updated_at": v.get("updated_at", ""),
            })
    return {
        "total_rated": len(items),
        "counts": {"spark": len(spark), "deep": len(deep), "dismiss": len(dismissed), "ok": len(ok)},
        "deep_dive_requested": deep,
        "high_spark_topics": spark,
        "dismissed_topics": dismissed,
        "low_signal_topics": ok,
        "notes": notes[-12:],
    }


def inject_prototype_theme(html_text: str, theme: str = "light") -> str:
    bridge = PROTOTYPE_BRIDGE_DARK if theme == "dark" else PROTOTYPE_BRIDGE_LIGHT
    out = html_text
    if theme == "dark":
        if re.search(r"</head>", out, flags=re.IGNORECASE):
            out = re.sub(r"</head>", bridge + "\n</head>", out, count=1, flags=re.IGNORECASE)
        else:
            out = bridge + "\n" + out
    else:
        if re.search(r"<head[^>]*>", out, flags=re.IGNORECASE):
            out = re.sub(r"(<head[^>]*>)", r"\1\n" + bridge, out, count=1, flags=re.IGNORECASE)
        else:
            out = bridge + "\n" + out
    if re.search(r"</body>", out, flags=re.IGNORECASE):
        out = re.sub(r"</body>", PROTOTYPE_RESIZER_JS + "\n</body>", out, count=1, flags=re.IGNORECASE)
    else:
        out = out + "\n" + PROTOTYPE_RESIZER_JS
    return out


def compute_detail_ver(item: dict) -> str:
    pre = str(item.get("detail_ver") or "").strip()
    if pre:
        return pre[:16]
    h = hashlib.sha1()
    h.update(str(item.get("run_number") or 0).encode("utf-8"))
    h.update(b"|")
    h.update(str(item.get("timestamp") or "").encode("utf-8"))
    h.update(b"|")
    md = str(item.get("markdown") or "")
    h.update(f"{len(md)}|".encode("utf-8"))
    h.update(md[:256].encode("utf-8"))
    for k in ("slides", "shorts", "images", "flashcards", "quiz", "canvas", "pptx", "pdf"):
        val = item.get(k)
        if val:
            h.update(f"|{k}:{len(val) if hasattr(val, '__len__') else 1}".encode("utf-8"))
    return h.hexdigest()[:12]


def build_manifest_state(data: dict, mtime_ns: int, size: int, feed_items: dict[int, dict] | None = None, feed_ver: str = "") -> dict:
    items = data.get("items", []) if isinstance(data.get("items"), list) else []
    by_run: dict[int, dict] = {}
    detail_vers: dict[int, str] = {}
    slim_items: list[dict] = []
    for item in items:
        rn = int(item.get("run_number", 0) or 0)
        by_run[rn] = item
        f_it = feed_items.get(rn) if feed_items else None
        slim = {k: v for k, v in item.items() if k not in DETAIL_ONLY_KEYS}
        if isinstance(slim.get("visual"), dict):
            vis = slim["visual"]
            slim_vis = {k: vis[k] for k in SLIM_VISUAL_KEYS if k in vis}
            if not slim.get("cover") and "card_stat" in vis:
                slim_vis["card_stat"] = vis["card_stat"]
            slim["visual"] = slim_vis
        if isinstance(f_it, dict):
            for fk in ("cover_thumb", "cover_lqip", "cover_w", "cover_h", "video_w", "video_h", "detail_ver"):
                if fk in f_it and fk not in slim:
                    slim[fk] = f_it[fk]
        dver = compute_detail_ver(f_it if (isinstance(f_it, dict) and f_it.get("detail_ver")) else item)
        detail_vers[rn] = dver
        slim["detail_ver"] = dver
        slim["has_detail"] = True
        slim["sources_count"] = int(item.get("sources_count") if item.get("sources_count") is not None else len(item.get("sources") or ()))
        slim["has_quiz"] = bool(item.get("has_quiz") or item.get("quiz"))
        slim["has_flashcards"] = bool(item.get("has_flashcards") or item.get("flashcards"))
        slim["has_canvas"] = bool(item.get("has_canvas") or item.get("canvas"))
        slim["has_pptx"] = bool(item.get("has_pptx") or item.get("pptx"))
        slim["has_pdf"] = bool(item.get("has_pdf") or item.get("pdf"))
        if item.get("shorts"):
            slim["shorts_count"] = len(item["shorts"])
        elif item.get("shorts_count"):
            slim["shorts_count"] = int(item["shorts_count"])
        slim_items.append(slim)
    manifest_ver = feed_ver or hashlib.sha1(f"{mtime_ns}:{size}:{len(items)}".encode("utf-8")).hexdigest()[:12]
    cover_candidates = sorted(
        ((int(it.get("run_number") or 0), str(it.get("cover_thumb") or it.get("cover") or "").strip()) for it in slim_items if (it.get("cover_thumb") or it.get("cover"))),
        key=lambda x: -x[0],
    )
    return {
        "mtime_ns": mtime_ns,
        "size": size,
        "manifest_ver": manifest_ver,
        "data": data,
        "by_run": by_run,
        "detail_vers": detail_vers,
        "slim_items": slim_items,
        "cover_candidates": cover_candidates,
        "search_docs": None,
        "search_lock": threading.Lock(),
    }


def redact_guest_item(item: dict) -> dict:
    entry = {k: v for k, v in item.items() if k not in ("note_path", "notebook", "docs_url", "feedback")}
    if isinstance(entry.get("video"), dict):
        v = dict(entry["video"])
        v.pop("drive_url", None)
        entry["video"] = v
    if isinstance(entry.get("audio"), dict):
        a = dict(entry["audio"])
        a.pop("drive_url", None)
        entry["audio"] = a
    return entry


def build_item_detail_dict(run_number: int, item: dict, dver: str, role: str) -> dict:
    raw_sources = item.get("sources") or []
    sources_stub = [{"index": i, "title": s.get("title", ""), "lazy": True} for i, s in enumerate(raw_sources) if isinstance(s, dict)]
    flow = item.get("flow_media")
    if role == "guest" and isinstance(flow, dict):
        flow = dict(flow)
        if isinstance(flow.get("video"), dict):
            fv = dict(flow["video"])
            fv.pop("drive_url", None)
            flow["video"] = fv
    return {
        "run_number": run_number,
        "detail_ver": dver,
        "sources_count": len(sources_stub),
        "markdown": item.get("markdown", ""),
        "sources": sources_stub,
        "data_table": item.get("data_table"),
        "slides": item.get("slides"),
        "audio_clips": item.get("audio_clips") or [],
        "shorts": item.get("shorts") or [],
        "images": item.get("images") or [],
        "flow_media": flow,
        "visual": item.get("visual"),
        "flashcards": item.get("flashcards"),
        "quiz": item.get("quiz"),
        "pptx": item.get("pptx"),
        "pdf": item.get("pdf"),
        "canvas": item.get("canvas"),
        "reusable_workflow": item.get("reusable_workflow", ""),
        "docs_url": "" if role == "guest" else item.get("docs_url", ""),
        "notebook": None if role == "guest" else item.get("notebook"),
        "cost_note": "" if role == "guest" else item.get("cost_note", ""),
    }


SCENARIO_SPECS = [
    ("money", "找副业怎么收钱", "把小工具和手艺变成真进账"),
    ("ai", "用 AI 怎么省返工", "防胡编、少折腾，让工具真替你省时间"),
    ("decision", "做决定前先算账", "别拍脑袋，把隐性成本算明白再动手"),
    ("sport", "跑步游泳怎么练不伤", "耐力提速、动作省力和练完怎么恢复"),
]


def build_capsules_payload(manifest: dict, feedback_items: dict, is_guest: bool = False, hygiene=None) -> dict:
    items = manifest.get("items") or []
    fb_map = feedback_items or {}
    buckets: dict[str, list[dict]] = {k: [] for k, _, _ in SCENARIO_SPECS}
    for it in items:
        rn = int(it.get("run_number") or 0)
        rating = str((fb_map.get(str(rn)) or {}).get("rating") or "")
        if rating == "dismiss":
            continue
        v = it.get("visual") or {}
        pillar = str(v.get("pillar") or "ai")
        if pillar not in buckets:
            pillar = "ai"
        buckets[pillar].append({**it, "_rating": rating})

    capsules = []
    for key, title, sub in SCENARIO_SPECS:
        rows = buckets.get(key) or []
        rows.sort(key=lambda x: (0 if x["_rating"] in ("deep", "spark") else 1, -int(x.get("run_number") or 0)))
        cheat_sheet, checklist, clips = [], [], []
        for it in rows:
            v = it.get("visual") or {}
            rn = int(it.get("run_number") or 0)
            short_t = str(v.get("short_title") or it.get("topic") or "")
            short_t = ((hygiene.clean_human_title(short_t) if hygiene else short_t) or short_t)[:44]
            one = str(v.get("for_you_one") or it.get("summary") or "")
            one = (hygiene.clean_human_excerpt(one, title=short_t, max_len=88) if hygiene else one)[:88]
            if len(cheat_sheet) < 5:
                cheat_sheet.append({"run_number": rn, "title": short_t, "takeaway": one, "rating": "" if is_guest else it["_rating"]})
            for act in (v.get("for_you") or [])[:2]:
                clean_a = (hygiene.strip_emoji_and_latex(str(act or "")) if hygiene else str(act or "")).strip()
                if clean_a and clean_a not in checklist and len(checklist) < 5:
                    checklist.append(clean_a[:72])
            for cl in (it.get("audio_clips") or [])[:1]:
                if isinstance(cl, dict) and cl.get("file") and len(clips) < 3:
                    cl_t = str(cl.get("title") or short_t)
                    cl_q = str(cl.get("quote") or "")
                    clips.append({
                        "run_number": rn, "file": cl["file"],
                        "title": ((hygiene.strip_emoji_and_latex(cl_t) if hygiene else cl_t).strip())[:48],
                        "quote": ((hygiene.strip_emoji_and_latex(cl_q) if hygiene else cl_q).strip())[:90],
                        "duration_sec": int(cl.get("duration_sec") or 30),
                    })
        capsules.append({
            "id": key, "title": title, "subtitle": sub, "count": len(rows),
            "cheat_sheet": cheat_sheet, "checklist": checklist, "clips": clips,
        })
    return {"ok": True, "capsules": capsules}


def build_box_payload_dict(
    st: dict,
    fb: dict,
    *,
    slim: bool,
    role: str,
    ver: str,
    mv: str,
    share_token: str,
    rss_token: str,
    deep_jobs: dict | None = None,
    daily_preview: dict | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> dict:
    manifest = st["data"]
    fb_items = fb.get("items", {})
    base_items = st["slim_items"] if slim else manifest.get("items", [])
    is_guest = role == "guest"
    out_items = []
    for item in base_items:
        rn_key = str(item.get("run_number"))
        fb_entry = fb_items.get(rn_key, {"rating": "", "note": "", "updated_at": ""})
        if is_guest:
            if fb_entry.get("rating") == "dismiss":
                continue
            out_items.append(redact_guest_item(item))
        else:
            entry = dict(item)
            entry["feedback"] = fb_entry
            out_items.append(entry)
    total_items = len(out_items)
    if limit is not None and limit > 0:
        off = max(0, offset)
        out_items = out_items[off : off + limit]
    meta = dict(manifest.get("meta", {}))
    if is_guest:
        meta.pop("master_notebook", None)
        meta["progress"] = total_items
    payload: dict = {
        "role": role,
        "version": ver,
        "manifest_ver": mv,
        "share_enabled": bool(share_token) if not is_guest else False,
        "rss_enabled": bool(rss_token) if not is_guest else bool(rss_token and share_token),
        "meta": meta,
        "items": out_items,
    }
    if limit is not None and limit > 0:
        payload["total_items"] = total_items
        payload["offset"] = max(0, offset)
        payload["has_more"] = (max(0, offset) + len(out_items)) < total_items
    if not is_guest:
        payload["feedback_summary"] = summarize_feedback(manifest, fb)
        payload["deep_jobs"] = deep_jobs if deep_jobs is not None else {}
        if daily_preview is not None:
            payload["daily_preview"] = daily_preview
    return payload
