"""Cookie-gated private subpages & APIs (Starmap + GPU Compute Lab) for surprise-box."""

from __future__ import annotations

import gzip
import hashlib
import json
from http import HTTPStatus
from pathlib import Path
from urllib.parse import unquote

LAB_ASSETS = ("gpu-lab.css", "gpu-lab.js", "gpu-lab-w3.js", "gpu-lab-w4.js", "gpu-lab-page.js")
_LAB_HTML_CACHE: tuple[tuple[tuple[str, int], ...], bytes, str] | None = None
_LAB_JSON_CACHE: tuple[tuple[str, int, int, str, int, int], bytes, bytes, str] | None = None

AUTH_GATE_TMPL = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
<meta name="robots" content="noindex, nofollow, noarchive">
<title>需要口令验证</title>
<style>
:root{color-scheme:light;--bg:#f6f6f3;--surface:#ffffff;--ink:#18181b;--muted:#52525b;--line:rgba(24,24,27,.12);--accent:#0f766e;--danger:#b91c1c;}
*{box-sizing:border-box;margin:0;padding:0;}
body{min-height:100dvh;display:grid;place-items:center;padding:20px;background:var(--bg);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC",sans-serif;}
.card{width:100%;max-width:360px;background:var(--surface);border:1px solid var(--line);border-radius:16px;padding:24px;display:flex;flex-direction:column;gap:12px;}
h1{font-size:18px;font-weight:700;}
p{font-size:13px;color:var(--muted);}
input{width:100%;height:40px;padding:0 12px;border:1px solid var(--line);border-radius:10px;background:var(--bg);font:inherit;outline:none;}
input:focus{border-color:var(--accent);}
button{height:40px;border:0;border-radius:10px;background:var(--accent);color:#fff;font:inherit;font-weight:600;cursor:pointer;}
.err{font-size:12.5px;color:var(--danger);display:none;}
a{font-size:12.5px;color:var(--accent);text-decoration:none;text-align:center;}
</style>
</head>
<body>
<form class="card" id="f">
  <h1>__TITLE__</h1>
  <p>受灵感盒口令保护，验证后进入。</p>
  <input id="pw" type="password" autocomplete="current-password" required autofocus placeholder="请输入口令">
  <div class="err" id="err"></div>
  <button type="submit">验证进入</button>
  <a href="./">返回灵感盒首页</a>
</form>
<script>
document.getElementById("f").addEventListener("submit", async function(ev){
  ev.preventDefault();
  var err = document.getElementById("err"); err.style.display = "none";
  try {
    var r = await fetch("api/login", {method:"POST", credentials:"same-origin", headers:{"Content-Type":"application/json"}, body:JSON.stringify({passcode:document.getElementById("pw").value})});
    var j = await r.json();
    if (!r.ok) { err.textContent = j.error || "口令不正确"; err.style.display = "block"; return; }
    location.reload();
  } catch (e) { err.textContent = "网络异常，请重试"; err.style.display = "block"; }
});
</script>
</body>
</html>"""


def _safe_file(base: Path, rel: str) -> Path | None:
    clean = unquote(rel).lstrip("/")
    if not clean or ".." in Path(clean).parts:
        return None
    base_real = base.resolve()
    target = (base_real / clean).resolve()
    try:
        target.relative_to(base_real)
    except ValueError:
        return None
    return target if target.is_file() else None


def resolve_private_file(data_dir: Path, published_dir: Path, filename: str, extra_dir: str = "") -> Path | None:
    bases = [published_dir, data_dir]
    if extra_dir:
        bases.append(data_dir / extra_dir)
    found = [p for b in bases if (p := _safe_file(b, filename)) is not None]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def _send_auth_gate(handler, title: str, head_only: bool) -> None:
    accept = handler.headers.get("Accept", "")
    if "application/json" in accept and "text/html" not in accept:
        handler.send_json(401, {"error": "auth_required"})
        return
    body = AUTH_GATE_TMPL.replace("__TITLE__", title).encode("utf-8")
    handler.send_response(HTTPStatus.UNAUTHORIZED)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "private, no-store")
    handler.end_headers()
    if not head_only:
        handler.wfile.write(body)


def _render_gpu_lab_html(web_dir: Path) -> tuple[bytes, str] | None:
    global _LAB_HTML_CACHE
    priv_html = web_dir.parent / "private" / "gpu-lab.html"
    if not priv_html.is_file():
        return None
    sig: list[tuple[str, int]] = [("gpu-lab.html", priv_html.stat().st_mtime_ns)]
    versions: dict[str, str] = {}
    for asset in LAB_ASSETS:
        ap = web_dir / asset
        if ap.is_file():
            st = ap.stat()
            sig.append((asset, st.st_mtime_ns))
            versions[asset] = f"{st.st_mtime_ns & 0xFFFFFF:x}{st.st_size & 0xFFFF:x}"
    sig_t = tuple(sig)
    if _LAB_HTML_CACHE and _LAB_HTML_CACHE[0] == sig_t:
        return _LAB_HTML_CACHE[1], _LAB_HTML_CACHE[2]
    text = priv_html.read_text(encoding="utf-8")
    for asset, ver in versions.items():
        text = text.replace(f'"{asset}"', f'"{asset}?v={ver}"')
    raw = text.encode("utf-8")
    etag = f'W/"{hashlib.sha256(raw).hexdigest()[:16]}"'
    _LAB_HTML_CACHE = (sig_t, raw, etag)
    return raw, etag


def _empty_gpu_lab_payload() -> dict:
    return {
        "updated_at": "",
        "empty": True,
        "compute": {"initial_cu": 1930.30, "current_cu": 0, "used_cu": 0, "active_assignments": 0, "accelerators": [], "ledger_runs": []},
        "llm_eval": {"summary": "", "charts": [], "benchmarks": [], "open_nlm_qa": []},
        "lora_visuals": {"lora_meta": {}, "ab_compare": None, "gallery": []},
        "oss_video": {"summary": "", "videos": []},
        "highlights": {"total_episodes": 0, "total_clips": 0, "items": []},
        "shorts": {"summary": "", "total_shorts": 0, "resolution": "", "items": []},
        "i2v_tts": {"i2v_summary": "", "i2v_videos": [], "tts_summary": "", "tts_samples": []},
        "qlora_vlm": {"qlora_summary": "", "qlora_meta": {}, "qlora_chart": None, "qlora_ab": [], "vlm_summary": "", "vlm_indexed_count": 0, "vlm_judge_scores": []},
        "weekly_evolution": {"generated_at": "", "total_notes": 0, "clusters": 0, "cu_summary": {}, "top_crossovers": [], "near_duplicates": [], "island_wakeups": [], "weighted_topics": [], "lora_v2_candidates": []},
        "starmap": None,
    }


def _load_synced_gpu_lab(data_dir: Path, published_dir: Path, fpath: Path) -> tuple[bytes, bytes, str]:
    """Load gpu-lab.json, overlay newer starmap counts, and cache pre-serialized raw + gzip bytes."""
    global _LAB_JSON_CACHE
    spath = resolve_private_file(data_dir, published_dir, "starmap_result.json", "starmap")
    fst = fpath.stat()
    sst = spath.stat() if spath else None
    sig = (str(fpath), fst.st_mtime_ns, fst.st_size, str(spath or ""), sst.st_mtime_ns if sst else 0, sst.st_size if sst else 0)
    if _LAB_JSON_CACHE and _LAB_JSON_CACHE[0] == sig:
        return _LAB_JSON_CACHE[1], _LAB_JSON_CACHE[2], _LAB_JSON_CACHE[3]
    data = json.loads(fpath.read_text(encoding="utf-8"))
    if spath and isinstance(data, dict):
        try:
            sm = json.loads(spath.read_text(encoding="utf-8")).get("meta") or {}
            n_total = int(sm.get("total_notes") or 0)
            n_clusters = int(sm.get("cluster_count") or 0)
            if n_total > 0:
                cur_sm = data.get("starmap") if isinstance(data.get("starmap"), dict) else {}
                cur_sm = dict(cur_sm)
                cur_sm["note_count"] = n_total
                cur_sm["total_notes"] = n_total
                if n_clusters > 0:
                    cur_sm["cluster_count"] = n_clusters
                    cur_sm["clusters"] = n_clusters
                if sm.get("gpu_name"):
                    cur_sm["gpu"] = sm["gpu_name"]
                if sm.get("generated_at"):
                    cur_sm["updated_at"] = sm["generated_at"]
                data["starmap"] = cur_sm
        except Exception:
            pass
    raw_b = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    gz_b = gzip.compress(raw_b, compresslevel=6) if len(raw_b) > 1024 else raw_b
    etag = f'W/"gl-{hashlib.sha1(repr(sig).encode("utf-8")).hexdigest()[:14]}"'
    _LAB_JSON_CACHE = (sig, raw_b, gz_b, etag)
    return raw_b, gz_b, etag


def handle_get(handler, path: str, head_only: bool, data_dir: Path, published_dir: Path, web_dir: Path) -> bool:
    """Handle /starmap*, /api/starmap, /gpu-lab*, /api/gpu-lab (owner-only). Return True if handled."""
    if path in ("/starmap", "/starmap/", "/starmap.html"):
        role = handler.auth_role()
        if role is None:
            _send_auth_gate(handler, "全库语义星图", head_only)
            return True
        if role != "owner":
            handler.send_json(403, {"error": "owner_only"})
            return True
        fpath = resolve_private_file(data_dir, published_dir, "starmap.html", "starmap")
        if not fpath:
            handler.send_json(404, {"error": "starmap_not_ready"})
            return True
        handler.serve_file(fpath, cache_control="private, no-cache", head_only=head_only)
        return True

    if path == "/api/starmap":
        role = handler.auth_role()
        if role is None:
            handler.send_json(401, {"error": "auth_required"})
            return True
        if role != "owner":
            handler.send_json(403, {"error": "owner_only"})
            return True
        fpath = resolve_private_file(data_dir, published_dir, "starmap_result.json", "starmap")
        if not fpath:
            handler.send_json(404, {"error": "starmap_not_ready"})
            return True
        handler.serve_file(fpath, cache_control="private, no-cache", head_only=head_only)
        return True

    if path == "/starmap_data.json":
        role = handler.auth_role()
        if role is None:
            handler.send_json(401, {"error": "auth_required"})
            return True
        if role != "owner":
            handler.send_json(403, {"error": "owner_only"})
            return True
        fpath = resolve_private_file(data_dir, published_dir, "starmap_data.json", "starmap")
        if not fpath:
            handler.send_json(404, {"error": "starmap_not_ready"})
            return True
        handler.serve_file(fpath, cache_control="private, no-cache", head_only=head_only)
        return True

    if path in ("/gpu-lab", "/gpu-lab/", "/gpu-lab.html"):
        role = handler.auth_role()
        if role is None:
            _send_auth_gate(handler, "GPU 算力实验室", head_only)
            return True
        if role != "owner":
            handler.send_json(403, {"error": "owner_only"})
            return True
        built = _render_gpu_lab_html(web_dir)
        if not built:
            fpath = resolve_private_file(data_dir, published_dir, "gpu-lab.html", "gpu-lab")
            if not fpath:
                handler.send_json(404, {"error": "gpu_lab_not_ready"})
                return True
            handler.serve_file(fpath, cache_control="private, no-cache", head_only=head_only)
            return True
        raw_html, etag = built
        if handler._etag_matches(etag):
            handler.send_response(HTTPStatus.NOT_MODIFIED)
            handler.send_header("ETag", etag)
            handler.send_header("Cache-Control", "private, no-cache")
            handler.end_headers()
            return True
        want_gz = handler.client_wants_gzip(brotli_handled=True) if hasattr(handler, "client_wants_gzip") else ("gzip" in handler.headers.get("Accept-Encoding", "").lower())
        body = gzip.compress(raw_html, compresslevel=6) if want_gz else raw_html
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        if want_gz:
            handler.send_header("Content-Encoding", "gzip")
            handler.send_header("Vary", "Accept-Encoding")
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", "private, no-cache")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        if not head_only:
            handler.wfile.write(body)
        return True

    if path == "/api/gpu-lab":
        role = handler.auth_role()
        if role is None:
            handler.send_json(401, {"error": "auth_required"})
            return True
        if role != "owner":
            handler.send_json(403, {"error": "owner_only"})
            return True
        fpath = resolve_private_file(data_dir, published_dir, "gpu-lab.json", "gpu-lab")
        if fpath:
            raw_b, gz_b, etag = _load_synced_gpu_lab(data_dir, published_dir, fpath)
            if handler._etag_matches(etag):
                handler.send_response(HTTPStatus.NOT_MODIFIED)
                handler.send_header("ETag", etag)
                handler.send_header("Cache-Control", "private, no-cache")
                handler.end_headers()
                return True
            want_gz = handler.client_wants_gzip(brotli_handled=True) if hasattr(handler, "client_wants_gzip") else ("gzip" in handler.headers.get("Accept-Encoding", "").lower())
            body = gz_b if (want_gz and gz_b[:2] == b"\x1f\x8b") else raw_b
            handler._send_raw_json(200, body, want_gz and body[:2] == b"\x1f\x8b", cache_control="private, no-cache", etag=etag)
            return True
        handler.send_json(200, _empty_gpu_lab_payload(), cache_control="private, no-store")
        return True

    return False
