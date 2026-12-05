"""Extracted prototype theme bridge, manifest search, and feedback summary helpers for surprise-box."""

from __future__ import annotations

import re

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
            ("数据表", 3, dt_text, dt_text.lower(), re.sub(r"\s+", "", dt_text.lower())),
            ("正文", 2, md_text, md_text.lower(), re.sub(r"\s+", "", md_text.lower())),
            ("参考原文", 1, src_text, src_text.lower(), re.sub(r"\s+", "", src_text.lower())),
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
                if term in low_text or term in tight_text:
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
