"""Cookie-gated routes for the #36 Finale Anthology (/anthology.html, /api/anthology) with pre-compressed cache."""

from __future__ import annotations

import hashlib
import threading
import time
from http import HTTPStatus
from pathlib import Path

import fast_cache
import lab_routes

ANTHOLOGY_ASSETS = ("anthology.css", "gpu-lab.css", "gpu-lab.js", "anthology-page.js")
_LOCK = threading.Lock()
_ANTH_HTML_CACHE: tuple[float, tuple[tuple[str, int], ...], bytes, bytes, bytes, str] | None = None
_ANTH_JSON_CACHE = fast_cache.EncodedRespCache(max_entries=12)
_ANTH_EXPORT_CACHE = fast_cache.EncodedRespCache(max_entries=4)
_ANTH_SF = fast_cache.SingleFlight()
_SLOT_NAMES = {
    "A": "反直觉跨界研究", "B": "老笔记撞击实验", "C": "硬核播客与长文",
    "D": "开源算力实战", "E": "交互小工具与原型", "F": "生活系统与视觉卡",
}


def _render_anthology_html_full(web_dir: Path) -> tuple[bytes, bytes, bytes, str] | None:
    global _ANTH_HTML_CACHE
    now = time.monotonic()
    ttl = fast_cache.web_stat_ttl()
    with _LOCK:
        hit = _ANTH_HTML_CACHE
        if hit and ttl > 0 and (now - hit[0]) < ttl and hit[1][0][0] == str(web_dir):
            return hit[2], hit[3], hit[4], hit[5]

    priv_html = web_dir.parent / "private" / "anthology.html"
    if not priv_html.is_file():
        return None
    sig: list[tuple[str, int]] = [(str(web_dir), priv_html.stat().st_mtime_ns)]
    versions: dict[str, str] = {}
    for asset in ANTHOLOGY_ASSETS:
        ap = web_dir / asset
        if ap.is_file():
            st = ap.stat()
            sig.append((asset, st.st_mtime_ns))
            versions[asset] = f"{st.st_mtime_ns & 0xFFFFFF:x}{st.st_size & 0xFFFF:x}"
    sig_t = tuple(sig)
    with _LOCK:
        hit = _ANTH_HTML_CACHE
        if hit and hit[1] == sig_t:
            _ANTH_HTML_CACHE = (now, sig_t, hit[2], hit[3], hit[4], hit[5])
            return hit[2], hit[3], hit[4], hit[5]
    text = priv_html.read_text(encoding="utf-8")
    for asset, ver in versions.items():
        text = text.replace(f'"{asset}"', f'"{asset}?v={ver}"')
    raw = text.encode("utf-8")
    raw, gz, br = fast_cache.compress_variants(raw, min_size=256)
    etag = f'W/"anth-{hashlib.sha256(raw).hexdigest()[:14]}"'
    with _LOCK:
        _ANTH_HTML_CACHE = (now, sig_t, raw, gz, br, etag)
    return raw, gz, br, etag


def _render_anthology_html(web_dir: Path) -> tuple[bytes, str] | None:
    built = _render_anthology_html_full(web_dir)
    return (built[0], built[3]) if built else None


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


def _load_anthology_cached_full(fpath: Path, role: str, dismissed: set[int]) -> tuple[bytes, bytes, bytes, str]:
    st = fpath.stat()
    d_key = tuple(sorted(dismissed)) if role == "guest" else ()
    ck = (str(fpath), st.st_mtime_ns, st.st_size, role, d_key)
    hit = _ANTH_JSON_CACHE.get(ck)
    if hit is not None:
        return hit

    def _build() -> tuple[bytes, bytes, bytes, str]:
        raw_data = fast_cache.fast_loads(fpath.read_bytes())
        if not isinstance(raw_data, dict):
            raw_data = _empty_anthology(role=role)
        if role == "guest":
            payload = _sanitize_guest_anthology(raw_data, dismissed)
        else:
            payload = dict(raw_data)
            payload["role"] = "owner"
        raw_b = fast_cache.fast_dumps_bytes(payload)
        raw_b, gz_b, br_b = fast_cache.compress_variants(raw_b, min_size=512)
        etag = f'W/"anthj-{role}-{hashlib.sha1(repr(ck).encode("utf-8")).hexdigest()[:14]}"'
        return _ANTH_JSON_CACHE.put(ck, (raw_b, gz_b, br_b, etag))

    return _ANTH_SF.do(ck, _build)


def _load_anthology_cached(fpath: Path, role: str, dismissed: set[int]) -> tuple[bytes, bytes, str]:
    raw_b, gz_b, _, etag = _load_anthology_cached_full(fpath, role, dismissed)
    return raw_b, (gz_b or raw_b), etag


def handle_get(handler, path: str, head_only: bool, data_dir: Path, published_dir: Path, web_dir: Path, read_feedback=None) -> bool:
    if path in ("/anthology", "/anthology/", "/anthology.html"):
        role = handler.auth_role()
        if role is None:
            lab_routes._send_auth_gate(handler, "合集与金句短片", head_only)
            return True
        built = _render_anthology_html_full(web_dir)
        if not built:
            handler.send_json(404, {"error": "anthology_not_ready"})
            return True
        raw_html, gz_html, br_html, etag = built
        fast_cache.send_encoded_bytes(
            handler, HTTPStatus.OK, "text/html; charset=utf-8", raw_html, gz_html, br_html,
            etag=etag, cache_control="private, no-cache", head_only=head_only,
        )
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
                raw_b, gz_b, br_b, etag = _load_anthology_cached_full(fpath, role, dismissed)
                fast_cache.send_encoded_bytes(
                    handler, HTTPStatus.OK, "application/json; charset=utf-8", raw_b, gz_b, br_b,
                    etag=etag, cache_control="private, no-cache", head_only=head_only,
                )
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
        disp = {"Content-Disposition": 'attachment; filename="inspiration-box-anthology.html"'}
        if lab_routes.try_serve_pub_accel(
            handler, fpath, published_dir,
            cache_control="private, no-cache", head_only=head_only, extra_headers=disp,
        ):
            return True
        st = fpath.stat()
        ck = (str(fpath), st.st_mtime_ns, st.st_size)
        hit = _ANTH_EXPORT_CACHE.get(ck)
        if hit is None:
            raw = fpath.read_bytes()
            raw, gz, br = fast_cache.compress_variants(raw, min_size=512)
            etag = f'W/"anthe-{st.st_mtime_ns:x}-{st.st_size:x}"'
            hit = _ANTH_EXPORT_CACHE.put(ck, (raw, gz, br, etag))
        raw, gz, br, etag = hit
        fast_cache.send_encoded_bytes(
            handler, HTTPStatus.OK, "text/html; charset=utf-8", raw, gz, br,
            etag=etag, cache_control="private, no-cache", extra_headers=disp, head_only=head_only,
        )
        return True

    return False
