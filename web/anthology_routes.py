"""Cookie-gated routes for the #36 Finale Anthology (/anthology.html, /api/anthology) with guest sanitization."""

from __future__ import annotations

import gzip
import hashlib
import json
from http import HTTPStatus
from pathlib import Path

import lab_routes

ANTHOLOGY_ASSETS = ("anthology.css", "gpu-lab.css", "gpu-lab.js", "anthology-page.js")
_ANTH_HTML_CACHE: tuple[tuple[tuple[str, int], ...], bytes, str] | None = None
_ANTH_JSON_CACHE: dict[tuple, tuple[bytes, bytes, str]] = {}
_SLOT_NAMES = {
    "A": "反直觉跨界研究", "B": "老笔记撞击实验", "C": "硬核播客与长文",
    "D": "开源算力实战", "E": "交互小工具与原型", "F": "生活系统与视觉卡",
}


def _render_anthology_html(web_dir: Path) -> tuple[bytes, str] | None:
    global _ANTH_HTML_CACHE
    priv_html = web_dir.parent / "private" / "anthology.html"
    if not priv_html.is_file():
        return None
    sig: list[tuple[str, int]] = [("anthology.html", priv_html.stat().st_mtime_ns)]
    versions: dict[str, str] = {}
    for asset in ANTHOLOGY_ASSETS:
        ap = web_dir / asset
        if ap.is_file():
            st = ap.stat()
            sig.append((asset, st.st_mtime_ns))
            versions[asset] = f"{st.st_mtime_ns & 0xFFFFFF:x}{st.st_size & 0xFFFF:x}"
    sig_t = tuple(sig)
    if _ANTH_HTML_CACHE and _ANTH_HTML_CACHE[0] == sig_t:
        return _ANTH_HTML_CACHE[1], _ANTH_HTML_CACHE[2]
    text = priv_html.read_text(encoding="utf-8")
    for asset, ver in versions.items():
        text = text.replace(f'"{asset}"', f'"{asset}?v={ver}"')
    raw = text.encode("utf-8")
    etag = f'W/"anth-{hashlib.sha256(raw).hexdigest()[:14]}"'
    _ANTH_HTML_CACHE = (sig_t, raw, etag)
    return raw, etag


def _empty_anthology(role: str = "owner") -> dict:
    return {
        "role": role,
        "empty": True,
        "meta": {
            "generated_at": "",
            "completed_runs": 0,
            "max_runs": 36,
            "progress_pct": 0.0,
            "is_finale": False,
            "downshift_status": "active_3day",
            "total_clips": 0,
            "total_shorts": 0,
            "total_notes_indexed": 0,
            "cluster_count": 0,
            "total_cu_used": 0.0,
            "current_cu": 0.0,
        },
        "toc": [],
        "pillars": [],
        "gpu_leaderboard": {"benchmarks": [], "ledger_runs_count": 0, "qlora_v1": {}, "qlora_v2": {}},
        "starmap_highlights": {"total_notes": 0, "cluster_count": 0, "crossovers": []},
        "media_collection": {"clips": [], "shorts": []},
        "wave4_highlights": {},
    }


def _dismissed_runs(read_feedback) -> set[int]:
    if not callable(read_feedback):
        return set()
    try:
        items = (read_feedback() or {}).get("items") or {}
        return {int(k) for k, v in items.items() if str(k).isdigit() and isinstance(v, dict) and v.get("rating") == "dismiss"}
    except Exception:
        return set()


def _sanitize_guest_anthology(raw_data: dict, dismissed: set[int]) -> dict:
    """Produce a guest-safe anthology payload: strip dismissed runs, starmap, CU/GPU telemetry, and private links."""
    orig_toc = raw_data.get("toc") if isinstance(raw_data.get("toc"), list) else []
    pub_toc = []
    for it in orig_toc:
        if not isinstance(it, dict):
            continue
        rn = int(it.get("run_number") or 0)
        if rn in dismissed:
            continue
        entry = {k: v for k, v in it.items() if k not in ("note_path", "notebook", "docs_url", "feedback", "rating")}
        pub_toc.append(entry)

    orig_mc = raw_data.get("media_collection") if isinstance(raw_data.get("media_collection"), dict) else {}
    pub_clips = [c for c in (orig_mc.get("clips") or []) if isinstance(c, dict) and int(c.get("run_number") or 0) not in dismissed]
    pub_shorts = [s for s in (orig_mc.get("shorts") or []) if isinstance(s, dict) and int(s.get("run_number") or 0) not in dismissed]

    # Recompute pillars strictly from visible public toc
    orig_pillars = raw_data.get("pillars") if isinstance(raw_data.get("pillars"), list) else []
    slot_names = {str(p.get("slot") or ""): str(p.get("name") or "") for p in orig_pillars if isinstance(p, dict) and p.get("slot")}
    counts: dict[str, int] = {}
    for it in pub_toc:
        sl = str(it.get("slot") or "A")
        counts[sl] = counts.get(sl, 0) + 1
    tot_pub = max(1, len(pub_toc))
    order = [str(p.get("slot")) for p in orig_pillars if isinstance(p, dict) and p.get("slot")] or sorted(counts.keys())
    for sl in sorted(counts.keys()):
        if sl not in order:
            order.append(sl)
    pub_pillars = [
        {
            "slot": sl,
            "name": slot_names.get(sl) or _SLOT_NAMES.get(sl, sl),
            "count": counts.get(sl, 0),
            "pct": round(counts.get(sl, 0) * 100.0 / tot_pub, 1),
        }
        for sl in order
        if counts.get(sl, 0) > 0
    ]

    orig_meta = raw_data.get("meta") if isinstance(raw_data.get("meta"), dict) else {}
    max_runs = int(orig_meta.get("max_runs") or 36)
    pub_meta = {
        "generated_at": str(orig_meta.get("generated_at") or ""),
        "started_at": str(orig_meta.get("started_at") or ""),
        "ends_at": str(orig_meta.get("ends_at") or ""),
        "completed_runs": len(pub_toc),
        "max_runs": max_runs,
        "progress_pct": round(len(pub_toc) * 100.0 / max(1, max_runs), 1),
        "is_finale": bool(orig_meta.get("is_finale", False)),
        "downshift_status": str(orig_meta.get("downshift_status") or "active_3day"),
        "total_clips": len(pub_clips),
        "total_shorts": len(pub_shorts),
        "total_notes_indexed": 0,
        "cluster_count": 0,
        "total_cu_used": 0.0,
        "current_cu": 0.0,
    }
    return {
        "role": "guest",
        "meta": pub_meta,
        "toc": pub_toc,
        "pillars": pub_pillars,
        "gpu_leaderboard": {"benchmarks": [], "ledger_runs_count": 0, "qlora_v1": {}, "qlora_v2": {}},
        "starmap_highlights": {"total_notes": 0, "cluster_count": 0, "crossovers": []},
        "media_collection": {"clips": pub_clips, "shorts": pub_shorts},
        "wave4_highlights": {},
    }


def _load_anthology_cached(fpath: Path, role: str, dismissed: set[int]) -> tuple[bytes, bytes, str]:
    st = fpath.stat()
    d_key = tuple(sorted(dismissed)) if role == "guest" else ()
    ck = (str(fpath), st.st_mtime_ns, st.st_size, role, d_key)
    hit = _ANTH_JSON_CACHE.get(ck)
    if hit is not None:
        return hit
    raw_data = json.loads(fpath.read_text(encoding="utf-8"))
    if not isinstance(raw_data, dict):
        raw_data = _empty_anthology(role=role)
    if role == "guest":
        payload = _sanitize_guest_anthology(raw_data, dismissed)
    else:
        payload = dict(raw_data)
        payload["role"] = "owner"
    raw_b = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    gz_b = gzip.compress(raw_b, compresslevel=6) if len(raw_b) > 1024 else raw_b
    etag = f'W/"anthj-{role}-{hashlib.sha1(repr(ck).encode("utf-8")).hexdigest()[:14]}"'
    if len(_ANTH_JSON_CACHE) > 8:
        _ANTH_JSON_CACHE.clear()
    _ANTH_JSON_CACHE[ck] = (raw_b, gz_b, etag)
    return raw_b, gz_b, etag


def handle_get(handler, path: str, head_only: bool, data_dir: Path, published_dir: Path, web_dir: Path, read_feedback=None) -> bool:
    if path in ("/anthology", "/anthology/", "/anthology.html"):
        role = handler.auth_role()
        if role is None:
            lab_routes._send_auth_gate(handler, "合集与金句短片", head_only)
            return True
        built = _render_anthology_html(web_dir)
        if not built:
            handler.send_json(404, {"error": "anthology_not_ready"})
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

    if path == "/api/anthology":
        role = handler.auth_role()
        if role is None:
            handler.send_json(401, {"error": "auth_required"})
            return True
        fpath = lab_routes.resolve_private_file(data_dir, published_dir, "anthology.json", "anthology")
        if fpath and fpath.stat().st_size > 2:
            try:
                dismissed = _dismissed_runs(read_feedback) if role == "guest" else set()
                raw_b, gz_b, etag = _load_anthology_cached(fpath, role, dismissed)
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
            except Exception:
                pass
        handler.send_json(200, _empty_anthology(role=role), cache_control="private, no-store")
        return True

    if path == "/api/anthology/export":
        role = handler.auth_role()
        if role is None:
            handler.send_json(401, {"error": "auth_required"})
            return True
        if role != "owner":
            handler.send_json(403, {"error": "owner_only"})
            return True
        fpath = lab_routes.resolve_private_file(data_dir, published_dir, "anthology-offline.html", "anthology")
        if not fpath:
            handler.send_json(404, {"error": "export_not_ready"})
            return True
        raw = fpath.read_bytes()
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Disposition", 'attachment; filename="inspiration-box-anthology.html"')
        handler.send_header("Cache-Control", "private, no-cache")
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        if not head_only:
            handler.wfile.write(raw)
        return True

    return False
