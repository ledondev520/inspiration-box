#!/usr/bin/env python3
"""Lightweight private web server for Creator's Inspiration Box (example.com/box/)."""

from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import hmac
import http.cookies
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import ai_assist_routes
import anthology_routes
import box_helpers
import bundle_routes
import deep_routes
import drive_proxy
import fast_cache
import lab_routes
import rag_routes
import rss_routes
import share_routes
import spark_expand
import spark_routes

HOST = os.environ.get("BOX_HOST", "127.0.0.1")
PORT = int(os.environ.get("BOX_PORT", "18820"))
WEB_DIR = Path(os.environ.get("BOX_WEB_DIR", str(Path(__file__).resolve().parent / "web"))).resolve()
DATA_DIR = Path(os.environ.get("BOX_DATA_DIR", "/var/lib/surprise-box")).resolve()
PUBLISHED_DIR = DATA_DIR / "published"
FEEDBACK_PATH = DATA_DIR / "feedback.json"
EVENTS_PATH = DATA_DIR / "feedback_events.jsonl"
TZ_CST = dt.timezone(dt.timedelta(hours=8))
COOKIE_NAME = "sbox_session"
COOKIE_PATH = os.environ.get("BOX_COOKIE_PATH", "/box/")
ACCEL_PREFIX = os.environ.get("BOX_ACCEL_PREFIX", "").strip()
SESSION_TTL = 30 * 24 * 3600
GUEST_TTL = 14 * 24 * 3600

PASSCODE = os.environ.get("BOX_PASSCODE", "").strip()
SHARE_TOKEN = os.environ.get("BOX_SHARE_TOKEN", "").strip()
SYNC_TOKEN = os.environ.get("BOX_SYNC_TOKEN", "").strip()
RSS_TOKEN = os.environ.get("BOX_RSS_TOKEN", "").strip()
SESSION_SECRET = os.environ.get("BOX_SESSION_SECRET", "").strip() or secrets.token_hex(32)
QUIET_LOG = os.environ.get("BOX_QUIET_LOG", "0").strip().lower() in ("1", "true", "yes")

FEEDBACK_LOCK = threading.Lock()
MANIFEST_LOCK = threading.Lock()
_MANIFEST_SF = fast_cache.SingleFlight()
_MANIFEST_CACHE: tuple[str, int, int, dict] | None = None
_BOX_RESP_CACHE = fast_cache.EncodedRespCache(max_entries=24)
_BOX_SF = fast_cache.SingleFlight()
_ITEM_RESP_CACHE = fast_cache.EncodedRespCache(max_entries=160)
_SEARCH_RESP_CACHE = fast_cache.EncodedRespCache(max_entries=64)
_PROTO_RESP_CACHE = fast_cache.EncodedRespCache(max_entries=24)
_GZIP_CACHE: dict[tuple[str, int, int], bytes] = {}
_GZIP_LOCK = threading.Lock()
_INDEX_HTML_CACHE: tuple[tuple[tuple[str, int], ...], bytes, bytes, bytes, str] | None = None

DETAIL_ONLY_KEYS = box_helpers.DETAIL_ONLY_KEYS
SLIM_VISUAL_KEYS = box_helpers.SLIM_VISUAL_KEYS
VERSIONED_ASSETS = (
    "styles.css", "components.css", "triage.css", "gpu-lab.css", "player.css", "spark.css", "radar.css",
    "cache-store.js", "prefetch.js", "charts.js", "canvas-viewer.js", "study.js", "triage.js", "gpu-lab.js",
    "player.js", "slides.js", "detail-helpers.js", "spark.js", "radar.js", "ai-assist.js",
    "share-poster.js", "offline-detail.js", "app.js",
)
ACCEL_EXTS = frozenset({".mp4", ".mp3", ".m4a", ".jpg", ".jpeg", ".png", ".webp", ".pdf", ".pptx", ".svg", ".canvas", ".json"})
RATE_LOCK = threading.Lock()
LOGIN_FAILS: dict[str, list[float]] = {}
MAX_LOGIN_FAILS = 15
LOGIN_WINDOW_SEC = 600
VALID_RATINGS = {"", "spark", "ok", "deep", "dismiss"}

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("audio/mpeg", ".mp3")
mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("image/jpeg", ".jpg")
mimetypes.add_type("image/webp", ".webp")


def _share_fp() -> str:
    return hashlib.sha256(SHARE_TOKEN.encode("utf-8")).hexdigest()[:8] if SHARE_TOKEN else ""


def sign_session(issued_at: int, role: str = "owner") -> str:
    payload = f"v1g.{issued_at}.{_share_fp()}" if role == "guest" else f"v1.{issued_at}"
    sig = hmac.new(SESSION_SECRET.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_session_role(token: str | None) -> str | None:
    if not PASSCODE:
        return "owner"
    if not token:
        return None
    parts = token.split(".")
    if len(parts) == 3 and parts[0] == "v1":
        try:
            issued_at = int(parts[1])
        except ValueError:
            return None
        if issued_at <= 0 or (time.time() - issued_at) > SESSION_TTL:
            return None
        return "owner" if hmac.compare_digest(token, sign_session(issued_at, "owner")) else None
    if len(parts) == 4 and parts[0] == "v1g" and SHARE_TOKEN:
        try:
            issued_at = int(parts[1])
        except ValueError:
            return None
        if issued_at <= 0 or (time.time() - issued_at) > GUEST_TTL:
            return None
        if not hmac.compare_digest(parts[2], _share_fp()):
            return None
        return "guest" if hmac.compare_digest(token, sign_session(issued_at, "guest")) else None
    return None


def verify_session(token: str | None) -> bool:
    return verify_session_role(token) is not None


def read_feedback() -> dict:
    obj, _ = fast_cache.SHARED_JSON_CACHE.get(FEEDBACK_PATH, lambda: {"items": {}})
    if isinstance(obj, dict) and isinstance(obj.get("items"), dict):
        return obj
    return {"items": {}}


def write_feedback_item(run_number: int, rating: str, note: str) -> dict:
    key = str(run_number)
    now_iso = dt.datetime.now(TZ_CST).isoformat(timespec="seconds")
    with FEEDBACK_LOCK:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        cur = read_feedback()
        data = {"items": dict(cur.get("items") or {})}
        prev_rating = (data["items"].get(key) or {}).get("rating", "")
        entry = {"run_number": run_number, "rating": rating, "note": note, "updated_at": now_iso}
        if not rating and not note:
            data["items"].pop(key, None)
        else:
            data["items"][key] = entry
        tmp = FEEDBACK_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, FEEDBACK_PATH)
        fast_cache.SHARED_JSON_CACHE.put_after_write(FEEDBACK_PATH, data)
        _BOX_RESP_CACHE.clear()
        # Only invalidate guest item caches (owner detail responses never include feedback)
        _ITEM_RESP_CACHE.delete_where(lambda k: isinstance(k, tuple) and len(k) > 0 and k[0] == "guest")
        _SEARCH_RESP_CACHE.delete_where(lambda k: isinstance(k, tuple) and len(k) > 0 and k[0] == "guest")
        ev = {"ts": now_iso, "run": run_number, "prev": prev_rating, "rating": rating, "note": note}
        with EVENTS_PATH.open("a", encoding="utf-8") as ef:
            ef.write(json.dumps(ev, ensure_ascii=False) + "\n")
        return entry


_compute_detail_ver = box_helpers.compute_detail_ver
_build_manifest_state = box_helpers.build_manifest_state


def _get_manifest_state() -> dict:
    global _MANIFEST_CACHE
    mpath = PUBLISHED_DIR / "manifest.json"
    try:
        st = mpath.stat()
    except OSError:
        empty = {"meta": {"progress": 0, "max_runs": 36, "updated_at": ""}, "items": []}
        return _build_manifest_state(empty, 0, 0)
    fpath = PUBLISHED_DIR / "feed.json"
    fst = None
    try:
        fst = fpath.stat()
        if fst.st_mtime_ns < st.st_mtime_ns:
            fst = None
    except OSError:
        fst = None
    cache_key = (str(mpath), st.st_mtime_ns, st.st_size, fst.st_mtime_ns if fst else 0)
    with MANIFEST_LOCK:
        if _MANIFEST_CACHE and _MANIFEST_CACHE[:3] == (str(mpath), st.st_mtime_ns, st.st_size):
            cached_st = _MANIFEST_CACHE[3]
            if cached_st.get("_feed_mtime_ns", 0) == (fst.st_mtime_ns if fst else 0):
                return cached_st

    def _load() -> dict:
        global _MANIFEST_CACHE
        try:
            data = fast_cache.fast_loads(mpath.read_bytes())
            if isinstance(data, dict):
                feed_map: dict[int, dict] | None = None
                feed_ver = ""
                if fst is not None:
                    try:
                        fobj = fast_cache.fast_loads(fpath.read_bytes())
                        if isinstance(fobj, dict) and isinstance(fobj.get("items"), list):
                            feed_map = {int(x.get("run_number") or 0): x for x in fobj["items"] if isinstance(x, dict)}
                            feed_ver = str(fobj.get("manifest_ver") or fobj.get("feed_hash") or "")[:16]
                    except Exception:
                        feed_map = None
                state = _build_manifest_state(data, st.st_mtime_ns, st.st_size, feed_items=feed_map, feed_ver=feed_ver)
                state["_feed_mtime_ns"] = fst.st_mtime_ns if fst else 0
                with MANIFEST_LOCK:
                    _MANIFEST_CACHE = (str(mpath), st.st_mtime_ns, st.st_size, state)
                    _BOX_RESP_CACHE.clear()
                    _ITEM_RESP_CACHE.clear()
                    _SEARCH_RESP_CACHE.clear()
                return state
        except Exception:
            pass
        empty = {"meta": {"progress": 0, "max_runs": 36, "updated_at": ""}, "items": []}
        return _build_manifest_state(empty, 0, 0)

    return _MANIFEST_SF.do(cache_key, _load)


def _ensure_search_docs(state: dict) -> list[dict]:
    docs = state.get("search_docs")
    if docs is not None:
        return docs
    lock = state.get("search_lock")
    if lock is None:
        return [box_helpers.build_search_doc(it) for it in state["data"].get("items", [])]
    with lock:
        docs = state.get("search_docs")
        if docs is not None:
            return docs
        built = [box_helpers.build_search_doc(it) for it in state["data"].get("items", [])]
        state["search_docs"] = built
        return built


def latest_hero_cover(role: str | None) -> str:
    """Return latest visible episode cover path for authenticated Link: preload (never for unauth)."""
    if not role:
        return ""
    st = _get_manifest_state()
    cands = st.get("cover_candidates") or ()
    if not cands:
        return ""
    fb_items = read_feedback().get("items", {})
    for rn, cov in cands:
        if (fb_items.get(str(rn)) or {}).get("rating") == "dismiss":
            continue
        return cov
    return ""


def load_manifest() -> dict:
    return _get_manifest_state()["data"]


def _feedback_sig() -> tuple[int, int]:
    try:
        st = FEEDBACK_PATH.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return 0, 0


def _deep_jobs_sig() -> tuple[int, int]:
    try:
        st = (DATA_DIR / "deep_jobs.json").stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return 0, 0


def _box_versions(st: dict, role: str) -> tuple[str, str]:
    mv = st["manifest_ver"]
    fb_sig = _feedback_sig()
    dj_sig = _deep_jobs_sig() if role != "guest" else (0, 0)
    raw_v = f"{role}:{mv}:{fb_sig[0]:x}:{fb_sig[1]:x}:{dj_sig[0]:x}:{dj_sig[1]:x}"
    ver = hashlib.sha1(raw_v.encode("utf-8")).hexdigest()[:14]
    return ver, mv


def box_etag(slim: bool = True, role: str = "owner") -> str:
    st = _get_manifest_state()
    ver, _ = _box_versions(st, role)
    return f'W/"box3-{role}-{ver}-{1 if slim else 0}"'


_redact_guest_item = box_helpers.redact_guest_item


def build_box_payload(slim: bool = True, role: str = "owner", *, limit: int | None = None, offset: int = 0) -> dict:
    st = _get_manifest_state()
    ver, mv = _box_versions(st, role)
    is_guest = role == "guest"
    return box_helpers.build_box_payload_dict(
        st, read_feedback(), slim=slim, role=role, ver=ver, mv=mv,
        share_token=SHARE_TOKEN, rss_token=RSS_TOKEN,
        deep_jobs=None if is_guest else deep_routes.read_deep_jobs(DATA_DIR),
        daily_preview=None if is_guest else spark_expand.get_hot_daily_preview(DATA_DIR),
        limit=limit, offset=offset,
    )


def _get_box_encoded(slim: bool, role: str, *, limit: int | None = None, offset: int = 0) -> tuple[bytes, bytes, bytes, str]:
    st = _get_manifest_state()
    ver, _ = _box_versions(st, role)
    hot_daily_tag = ""
    if role != "guest" and slim and limit is None:
        dp = spark_expand.get_hot_daily_preview(DATA_DIR)
        hot_daily_tag = f":{dp.get('date')}:{dp.get('inbox_count')}" if dp else ""
    etag = f'W/"box3-{role}-{ver}-{1 if slim else 0}"'
    ck = (role, ver, slim, limit or 0, offset, hot_daily_tag)
    hit = _BOX_RESP_CACHE.get(ck)
    if hit is not None:
        return hit

    def _build() -> tuple[bytes, bytes, bytes, str]:
        payload = build_box_payload(slim=slim, role=role, limit=limit, offset=offset)
        raw = fast_cache.fast_dumps_bytes(payload)
        raw, gz, br = fast_cache.compress_variants(raw, min_size=512)
        return _BOX_RESP_CACHE.put(ck, (raw, gz, br, etag))

    return _BOX_SF.do(ck, _build)


def load_item_detail(run_number: int, role: str = "owner") -> tuple[dict, str, str] | None:
    st = _get_manifest_state()
    item = st["by_run"].get(run_number)
    if not item:
        return None
    if role == "guest" and (read_feedback().get("items", {}).get(str(run_number)) or {}).get("rating") == "dismiss":
        return None
    dver = st["detail_vers"].get(run_number) or _compute_detail_ver(item)
    etag = f'W/"item4-{role}-{run_number}-{dver}"'
    return box_helpers.build_item_detail_dict(run_number, item, dver, role), etag, dver


def load_item_sources(run_number: int, role: str = "owner") -> tuple[dict, str, str] | None:
    st = _get_manifest_state()
    item = st["by_run"].get(run_number)
    if not item:
        return None
    if role == "guest":
        fb_entry = read_feedback().get("items", {}).get(str(run_number), {})
        if fb_entry.get("rating") == "dismiss":
            return None
    dver = st["detail_vers"].get(run_number) or _compute_detail_ver(item)
    etag = f'W/"src2-{role}-{run_number}-{dver}"'
    return ({"run_number": run_number, "detail_ver": dver, "sources": item.get("sources") or []}, etag, dver)


def search_items(query: str, limit: int = 36, exclude_runs: set[int] | None = None) -> list[dict]:
    st = _get_manifest_state()
    return box_helpers.search_items(_ensure_search_docs(st), query, limit=limit, exclude_runs=exclude_runs)


def render_versioned_index() -> tuple[bytes, str]:
    global _INDEX_HTML_CACHE
    idx_path = WEB_DIR / "index.html"
    mtimes: list[tuple[str, int]] = [("index.html", idx_path.stat().st_mtime_ns)]
    versions: dict[str, str] = {}
    for asset in VERSIONED_ASSETS:
        ap = WEB_DIR / asset
        mt = ap.stat().st_mtime_ns if ap.is_file() else 0
        mtimes.append((asset, mt))
        versions[asset] = format(mt // 1_000_000, "x") if mt else "1"
    key = tuple(mtimes)
    if _INDEX_HTML_CACHE and _INDEX_HTML_CACHE[0] == key:
        return _INDEX_HTML_CACHE[1], _INDEX_HTML_CACHE[4]
    html = idx_path.read_text(encoding="utf-8")
    for asset, ver in versions.items():
        html = html.replace(f'href="{asset}"', f'href="{asset}?v={ver}"').replace(f'src="{asset}"', f'src="{asset}?v={ver}"')
    raw, gz, br = fast_cache.compress_variants(html.encode("utf-8"), min_size=256)
    etag = f'W/"idx-{hashlib.sha1(raw).hexdigest()[:12]}"'
    _INDEX_HTML_CACHE = (key, raw, gz, br, etag)
    return raw, etag


cached_gzip = fast_cache.cached_gzip_file
safe_resolve = fast_cache.safe_resolve
summarize_feedback = box_helpers.summarize_feedback
inject_prototype_theme = box_helpers.inject_prototype_theme


class BoxHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    timeout = 65

    def log_message(self, fmt: str, *args) -> None:
        if not QUIET_LOG:
            sys.stderr.write(f"[box] {self.client_ip()} {fmt % args}\n")

    def client_ip(self) -> str:
        return self.headers.get("X-Real-IP") or self.client_address[0]

    def is_https(self) -> bool:
        return self.headers.get("X-Forwarded-Proto", "").lower() == "https"

    def auth_role(self) -> str | None:
        if not PASSCODE:
            return "owner"
        auth = self.headers.get("Authorization", "")
        if SYNC_TOKEN and auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip(), SYNC_TOKEN):
            return "owner"
        raw = self.headers.get("Cookie", "")
        if not raw:
            return None
        jar = http.cookies.SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            return None
        morsel = jar.get(COOKIE_NAME)
        return verify_session_role(morsel.value if morsel else None)

    def is_authenticated(self) -> bool:
        return self.auth_role() is not None

    def _etag_matches(self, etag: str) -> bool:
        return fast_cache.etag_matches(self, etag)

    def client_wants_gzip(self, brotli_handled: bool = True) -> bool:
        ae = self.headers.get("Accept-Encoding", "").lower()
        if "gzip" not in ae:
            return False
        if brotli_handled and "br" in ae and fast_cache.nginx_handles_brotli() and self.headers.get("X-Forwarded-Proto"):
            return False
        return True

    def send_json(self, code: int, payload: dict, extra_headers: dict[str, str] | None = None, cache_control: str = "private, no-store", etag: str | None = None) -> None:
        if code == 200 and etag and fast_cache.etag_matches(self, etag):
            fast_cache.send_304(self, etag, cache_control)
            return
        raw = fast_cache.fast_dumps_bytes(payload)
        raw, gz, br = fast_cache.compress_variants(raw, min_size=1024)
        fast_cache.send_encoded_bytes(
            self, code, "application/json; charset=utf-8", raw, gz, br,
            etag=etag, cache_control=cache_control, extra_headers=extra_headers,
            head_only=(self.command == "HEAD"),
        )

    def _send_raw_json(self, code: int, body: bytes, is_gzip: bool, extra_headers: dict[str, str] | None = None, cache_control: str = "private, no-store", etag: str | None = None) -> None:
        fast_cache.send_encoded_bytes(
            self, code, "application/json; charset=utf-8",
            b"" if is_gzip else body, body if is_gzip else b"", b"",
            etag=etag, cache_control=cache_control, extra_headers=extra_headers, head_only=(self.command == "HEAD"),
        ) if not is_gzip else self._send_gz_json(code, body, extra_headers, cache_control, etag)

    def _send_gz_json(self, code: int, body: bytes, extra_headers: dict[str, str] | None, cache_control: str, etag: str | None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Encoding", "gzip")
        self.send_header("Vary", "Accept-Encoding")
        if etag:
            self.send_header("ETag", etag)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def read_json_body(self, limit: int = 32768) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
        if length <= 0 or length > limit:
            return None
        raw = self.rfile.read(length)
        self._body_consumed = True
        try:
            data = fast_cache.fast_loads(raw)
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def serve_file(self, path: Path, cache_control: str = "private, no-cache", head_only: bool = False) -> None:
        fast_cache.serve_static_file(self, path, cache_control=cache_control, head_only=head_only)

    def do_HEAD(self) -> None:
        self._handle_get(head_only=True)

    def do_GET(self) -> None:
        self._handle_get(head_only=False)

    def _handle_get_box(self, qs: dict, role: str, head_only: bool) -> None:
        slim = qs.get("full", ["0"])[0] != "1"
        st = _get_manifest_state()
        cur_ver, cur_mv = _box_versions(st, role)

        since_ver = (qs.get("since_ver", [""])[0] or "").strip()
        since_mv = (qs.get("since_manifest", [""])[0] or "").strip()
        if slim and since_ver and since_ver == cur_ver:
            self.send_json(200, {"ok": True, "unchanged": True, "version": cur_ver, "manifest_ver": cur_mv}, cache_control="private, no-cache")
            return
        if slim and since_mv and since_mv == cur_mv and since_ver and since_ver != cur_ver and role != "guest":
            fb = read_feedback()
            self.send_json(
                200,
                {
                    "ok": True,
                    "delta": True,
                    "version": cur_ver,
                    "manifest_ver": cur_mv,
                    "feedback": fb.get("items", {}),
                    "feedback_summary": summarize_feedback(st["data"], fb),
                    "deep_jobs": deep_routes.read_deep_jobs(DATA_DIR),
                },
                cache_control="private, no-cache",
            )
            return

        limit = None
        offset = 0
        raw_lim = (qs.get("limit", [""])[0] or "").strip()
        if raw_lim.isdigit() and int(raw_lim) > 0:
            limit = min(500, int(raw_lim))
            raw_off = (qs.get("offset", ["0"])[0] or "0").strip()
            offset = int(raw_off) if raw_off.isdigit() else 0

        raw, gz, br, etag = _get_box_encoded(slim=slim, role=role, limit=limit, offset=offset)
        fast_cache.send_encoded_bytes(
            self, HTTPStatus.OK, "application/json; charset=utf-8", raw, gz, br,
            etag=etag, cache_control="private, no-cache", head_only=head_only,
        )

    def _handle_get_item(self, run_number: int, role: str, qs: dict, head_only: bool, sources_only: bool) -> None:
        req_v = (qs.get("v", [""])[0] or "").strip()
        st = _get_manifest_state()
        item = st["by_run"].get(run_number)
        if not item:
            self.send_json(404, {"error": "not_found"})
            return
        if role == "guest" and (read_feedback().get("items", {}).get(str(run_number)) or {}).get("rating") == "dismiss":
            self.send_json(404, {"error": "not_found"})
            return

        dver = st["detail_vers"].get(run_number) or _compute_detail_ver(item)
        matched_v = bool(req_v and req_v == dver)
        cache_ctrl = "private, max-age=31536000, immutable" if matched_v else ("private, max-age=3600" if sources_only else "private, no-cache")

        # Fast path: static pre-split shard via BOX_PUB_ACCEL_PREFIX (owner only)
        if role != "guest" and lab_routes.get_pub_accel_prefix():
            shard_name = f"r{run_number:02d}-sources.json" if sources_only else f"r{run_number:02d}.json"
            shard_p = PUBLISHED_DIR / "items" / shard_name
            try:
                if shard_p.is_file() and shard_p.stat().st_mtime_ns >= st["mtime_ns"]:
                    if lab_routes.try_serve_pub_accel(self, shard_p, PUBLISHED_DIR, cache_control=cache_ctrl, head_only=head_only):
                        return
            except OSError:
                pass

        kind = "src" if sources_only else "item"
        ck = (role, kind, run_number, dver)
        hit = _ITEM_RESP_CACHE.get(ck)
        if hit is None:
            found = load_item_sources(run_number, role=role) if sources_only else load_item_detail(run_number, role=role)
            if not found:
                self.send_json(404, {"error": "not_found"})
                return
            payload, etag, _ = found
            raw = fast_cache.fast_dumps_bytes(payload)
            raw, gz, br = fast_cache.compress_variants(raw, min_size=512)
            hit = _ITEM_RESP_CACHE.put(ck, (raw, gz, br, etag))
        raw, gz, br, etag = hit
        fast_cache.send_encoded_bytes(
            self, HTTPStatus.OK, "application/json; charset=utf-8", raw, gz, br,
            etag=etag, cache_control=cache_ctrl, head_only=head_only,
        )

    def _handle_get_items_batch(self, qs: dict, role: str, head_only: bool) -> None:
        raw_runs = (qs.get("runs", [""])[0] or "").strip()
        runs: list[int] = []
        seen: set[int] = set()
        for part in raw_runs.split(","):
            s = part.strip()
            if s.isdigit():
                rn = int(s)
                if 1 <= rn <= 999 and rn not in seen:
                    seen.add(rn)
                    runs.append(rn)
                    if len(runs) >= 12:
                        break
        if not runs:
            self.send_json(400, {"error": "invalid_runs"})
            return
        st = _get_manifest_state()
        mv = st["manifest_ver"]
        fb_sig = _feedback_sig() if role == "guest" else (0, 0)
        ck = (role, "batch", tuple(runs), mv, fb_sig)
        hit = _ITEM_RESP_CACHE.get(ck)
        if hit is None:
            out_map: dict[str, dict] = {}
            for rn in runs:
                found = load_item_detail(rn, role=role)
                if found:
                    out_map[str(rn)] = found[0]
            raw = fast_cache.fast_dumps_bytes({"ok": True, "version": mv, "items": out_map})
            raw, gz, br = fast_cache.compress_variants(raw, min_size=512)
            etag = f'W/"batch-{role}-{hashlib.sha1(raw).hexdigest()[:12]}"'
            hit = _ITEM_RESP_CACHE.put(ck, (raw, gz, br, etag))
        raw, gz, br, etag = hit
        req_v = (qs.get("v", [""])[0] or "").strip()
        cc = "private, max-age=31536000, immutable" if (req_v and req_v == mv and role != "guest") else "private, no-cache"
        fast_cache.send_encoded_bytes(
            self, HTTPStatus.OK, "application/json; charset=utf-8", raw, gz, br,
            etag=etag, cache_control=cc, head_only=head_only,
        )

    def _handle_get(self, head_only: bool) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/api/health":
            self.send_json(200, {"ok": True, "ts": int(time.time())})
            return

        if path == "/api/me":
            role = self.auth_role()
            self.send_json(200, {"authenticated": role is not None, "role": role or "", "passcode_required": bool(PASSCODE)})
            return

        if path == "/api/share-link":
            role = self.auth_role()
            if role is None:
                self.send_json(401, {"error": "auth_required"})
                return
            if role != "owner":
                self.send_json(403, {"error": "owner_only"})
                return
            self.send_json(200, {"enabled": bool(SHARE_TOKEN), "share_token": SHARE_TOKEN})
            return

        if path == "/api/sync/feedback":
            auth = self.headers.get("Authorization", "")
            if not SYNC_TOKEN or not auth.startswith("Bearer ") or not hmac.compare_digest(auth[7:].strip(), SYNC_TOKEN):
                self.send_json(401, {"error": "unauthorized"})
                return
            manifest = load_manifest()
            fb = read_feedback()
            self.send_json(200, {"items": fb.get("items", {}), "summary": summarize_feedback(manifest, fb)})
            return

        if path == "/api/box":
            role = self.auth_role()
            if not role:
                self.send_json(401, {"error": "auth_required"})
                return
            self._handle_get_box(qs, role, head_only)
            return

        if path == "/api/items/batch":
            role = self.auth_role()
            if not role:
                self.send_json(401, {"error": "auth_required"})
                return
            self._handle_get_items_batch(qs, role, head_only)
            return

        if path == "/api/search":
            role = self.auth_role()
            if not role:
                self.send_json(401, {"error": "auth_required"})
                return
            q = (qs.get("q", [""])[0] or "").strip()[:120]
            st = _get_manifest_state()
            fb_sig = _feedback_sig() if role == "guest" else (0, 0)
            ck = (role, st["manifest_ver"], fb_sig, q.lower())
            hit = _SEARCH_RESP_CACHE.get(ck)
            if hit is None:
                excluded = None
                if role == "guest":
                    fb_items = read_feedback().get("items", {})
                    excluded = {int(k) for k, v in fb_items.items() if k.isdigit() and v.get("rating") == "dismiss"}
                hits = search_items(q, exclude_runs=excluded)
                raw = fast_cache.fast_dumps_bytes({"q": q, "total": len(hits), "hits": hits})
                raw, gz, br = fast_cache.compress_variants(raw, min_size=512)
                hit = _SEARCH_RESP_CACHE.put(ck, (raw, gz, br, ""))
            raw, gz, br, _ = hit
            fast_cache.send_encoded_bytes(
                self, HTTPStatus.OK, "application/json; charset=utf-8", raw, gz, br,
                cache_control="private, no-store", head_only=head_only,
            )
            return

        m_src = re.match(r"^/api/item/(\d{1,3})/sources$", path)
        if m_src:
            role = self.auth_role()
            if not role:
                self.send_json(401, {"error": "auth_required"})
                return
            self._handle_get_item(int(m_src.group(1)), role, qs, head_only, sources_only=True)
            return

        m_item = re.match(r"^/api/item/(\d{1,3})$", path)
        if m_item:
            role = self.auth_role()
            if not role:
                self.send_json(401, {"error": "auth_required"})
                return
            self._handle_get_item(int(m_item.group(1)), role, qs, head_only, sources_only=False)
            return

        m_proto = re.match(r"^/api/prototype/([a-zA-Z0-9._-]+)$", path)
        if m_proto:
            if not self.is_authenticated():
                self.send_json(401, {"error": "auth_required"})
                return
            fpath = safe_resolve(PUBLISHED_DIR / "media", m_proto.group(1))
            if not fpath or fpath.suffix.lower() != ".html":
                self.send_json(404, {"error": "not_found"})
                return
            theme = (qs.get("theme", ["light"])[0] or "light").lower()
            pst = fpath.stat()
            ck = (str(fpath), pst.st_mtime_ns, pst.st_size, theme)
            hit = _PROTO_RESP_CACHE.get(ck)
            if hit is None:
                raw = inject_prototype_theme(fpath.read_text(encoding="utf-8", errors="replace"), theme=theme).encode("utf-8")
                raw, gz, br = fast_cache.compress_variants(raw, min_size=512)
                etag = f'W/"proto-{pst.st_mtime_ns:x}-{theme}"'
                hit = _PROTO_RESP_CACHE.put(ck, (raw, gz, br, etag))
            raw, gz, br, etag = hit
            fast_cache.send_encoded_bytes(
                self, HTTPStatus.OK, "text/html; charset=utf-8", raw, gz, br,
                etag=etag, cache_control="private, no-cache", head_only=head_only,
            )
            return

        if path.startswith("/media/"):
            if not self.is_authenticated():
                self.send_json(401, {"error": "auth_required"})
                return
            rel_media = path[len("/media/"):]
            media_root = PUBLISHED_DIR / "media"
            fpath = safe_resolve(media_root, rel_media)
            if not fpath:
                if drive_proxy.serve_cold_media(self, rel_media, head_only=head_only):
                    return
                self.send_json(404, {"error": "not_found"})
                return
            rel_norm = fpath.relative_to(media_root.resolve()).as_posix()
            media_cc = "private, max-age=86400, stale-while-revalidate=604800"
            if fpath.suffix.lower() in ACCEL_EXTS:
                if fast_cache.try_serve_accel_or_sidecar(
                    self, fpath, accel_prefix=ACCEL_PREFIX, accel_rel=rel_norm,
                    cache_control=media_cc, head_only=head_only,
                ):
                    return
            self.serve_file(fpath, cache_control=media_cc, head_only=head_only)
            return

        if rss_routes.handle_get(self, path, qs, head_only, RSS_TOKEN, PUBLISHED_DIR, WEB_DIR, ACCEL_PREFIX, load_manifest, share_token=SHARE_TOKEN, session_secret=SESSION_SECRET, read_feedback=read_feedback):
            return
        if share_routes.handle_get(self, path, qs, head_only, SHARE_TOKEN, PUBLISHED_DIR, WEB_DIR, load_manifest, read_feedback, sign_session, COOKIE_NAME, COOKIE_PATH, GUEST_TTL, data_dir=DATA_DIR, session_secret=SESSION_SECRET, sync_token=SYNC_TOKEN, accel_prefix=ACCEL_PREFIX):
            return
        if deep_routes.handle_get(self, path, head_only, DATA_DIR, PUBLISHED_DIR):
            return
        if lab_routes.handle_get(self, path, head_only, DATA_DIR, PUBLISHED_DIR, WEB_DIR):
            return
        if rag_routes.handle_get(self, path, head_only, DATA_DIR, PUBLISHED_DIR, WEB_DIR):
            return
        if anthology_routes.handle_get(self, path, head_only, DATA_DIR, PUBLISHED_DIR, WEB_DIR, read_feedback=read_feedback):
            return
        if spark_routes.handle_get(self, path, qs, DATA_DIR, PUBLISHED_DIR, load_manifest, read_feedback, sync_token=SYNC_TOKEN):
            return
        if bundle_routes.handle_get(self, path, qs, head_only, WEB_DIR, hero_cover_fn=(lambda: latest_hero_cover(self.auth_role())) if path in ("", "/", "/index.html") else None):
            return

        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        static_path = safe_resolve(WEB_DIR, rel)
        if static_path and static_path.suffix.lower() == ".json":
            self.send_json(404, {"error": "not_found"})
            return
        if not static_path:
            if bundle_routes.handle_get(self, "/index.html", qs, head_only, WEB_DIR, hero_cover_fn=lambda: latest_hero_cover(self.auth_role())):
                return
            static_path = WEB_DIR / "index.html"
        if static_path.name == "index.html":
            raw_html, etag = render_versioned_index()
            gz_html = _INDEX_HTML_CACHE[2] if _INDEX_HTML_CACHE else b""
            br_html = _INDEX_HTML_CACHE[3] if _INDEX_HTML_CACHE else b""
            fast_cache.send_encoded_bytes(
                self, HTTPStatus.OK, "text/html; charset=utf-8", raw_html, gz_html, br_html,
                etag=etag, cache_control="no-cache", head_only=head_only,
            )
            return
        has_ver = bool(qs.get("v"))
        if has_ver and static_path.suffix in (".js", ".css"):
            cache = "public, max-age=31536000, immutable"
        else:
            cache = "no-cache" if static_path.suffix in (".html", ".js", ".css") else "public, max-age=86400"
        self.serve_file(static_path, cache_control=cache, head_only=head_only)

    def do_POST(self) -> None:
        self._body_consumed = False
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/api/login":
            ip = self.client_ip()
            now = time.time()
            with RATE_LOCK:
                recent = [t for t in LOGIN_FAILS.get(ip, []) if now - t < LOGIN_WINDOW_SEC]
                LOGIN_FAILS[ip] = recent
                if len(recent) >= MAX_LOGIN_FAILS:
                    self.send_json(429, {"error": "尝试次数过多，请 10 分钟后再试"})
                    return
            body = self.read_json_body(4096) or {}
            candidate = str(body.get("passcode", "")).strip()
            share_cand = str(body.get("share_token", "")).strip()
            granted_role: str | None = None
            if not PASSCODE or (candidate and hmac.compare_digest(candidate, PASSCODE)):
                granted_role = "owner"
            elif share_cand and SHARE_TOKEN and hmac.compare_digest(share_cand, SHARE_TOKEN):
                granted_role = "guest"
            if granted_role:
                with RATE_LOCK:
                    LOGIN_FAILS.pop(ip, None)
                ttl = GUEST_TTL if granted_role == "guest" else SESSION_TTL
                token = sign_session(int(now), granted_role)
                secure_flag = "; Secure" if self.is_https() else ""
                cookie = f"{COOKIE_NAME}={token}; Path={COOKIE_PATH}; Max-Age={ttl}; HttpOnly; SameSite=Lax{secure_flag}"
                if body.get("with_box") or qs.get("with_box", ["0"])[0] == "1":
                    box_raw, _, _, _ = _get_box_encoded(slim=True, role=granted_role)
                    prefix = fast_cache.fast_dumps_bytes({"ok": True, "role": granted_role})[:-1]
                    combined = prefix + b',"box":' + box_raw + b"}"
                    combined, gz, br = fast_cache.compress_variants(combined, min_size=1024)
                    fast_cache.send_encoded_bytes(
                        self, HTTPStatus.OK, "application/json; charset=utf-8", combined, gz, br,
                        extra_headers={"Set-Cookie": cookie}, cache_control="private, no-store",
                    )
                    return
                self.send_json(200, {"ok": True, "role": granted_role}, extra_headers={"Set-Cookie": cookie})
                return
            with RATE_LOCK:
                LOGIN_FAILS.setdefault(ip, []).append(now)
            err_msg = "分享链接已失效或不正确" if share_cand and not candidate else "口令不正确"
            self.send_json(403, {"error": err_msg})
            return

        if path == "/api/logout":
            secure_flag = "; Secure" if self.is_https() else ""
            cookie = f"{COOKIE_NAME}=; Path={COOKIE_PATH}; Max-Age=0; HttpOnly; SameSite=Lax{secure_flag}"
            self.send_json(200, {"ok": True}, extra_headers={"Set-Cookie": cookie})
            return

        if path == "/api/feedback":
            role = self.auth_role()
            if role is None:
                self.send_json(401, {"error": "auth_required"})
                return
            if role != "owner":
                self.send_json(403, {"error": "readonly_share"})
                return
            body = self.read_json_body(8192)
            if not body:
                self.send_json(400, {"error": "invalid_json"})
                return
            try:
                run_number = int(body.get("run_number", 0))
            except (TypeError, ValueError):
                run_number = 0
            rating = str(body.get("rating", "")).strip()
            note = str(body.get("note", "")).strip()[:500]
            if run_number < 1 or run_number > 999 or rating not in VALID_RATINGS:
                self.send_json(400, {"error": "invalid_payload"})
                return
            entry = write_feedback_item(run_number, rating, note)
            deep_job = None
            if rating == "deep":
                deep_job = deep_routes.enqueue_deep_job(DATA_DIR, run_number, note=note)
                _BOX_RESP_CACHE.clear()
            self.send_json(200, {"ok": True, "feedback": entry, "deep_job": deep_job})
            return

        if deep_routes.handle_post(self, path, DATA_DIR, _BOX_RESP_CACHE.clear):
            return

        if rag_routes.handle_post(self, path, DATA_DIR, PUBLISHED_DIR):
            return

        if ai_assist_routes.handle_post(self, path, DATA_DIR, PUBLISHED_DIR, load_manifest, read_feedback):
            return

        if spark_routes.handle_post(self, path, DATA_DIR, PUBLISHED_DIR, load_manifest, sync_token=SYNC_TOKEN):
            return

        if share_routes.handle_post(self, path, DATA_DIR, SESSION_SECRET, load_manifest, read_feedback):
            return

        self.send_json(404, {"error": "not_found"})


class BoxHTTPServer(fast_cache.PooledHTTPServer):
    pass


def _bg_startup_warmup() -> None:
    for fn in (lambda: bundle_routes.prewarm_bundles(WEB_DIR), _get_manifest_state):
        try:
            fn()
        except Exception:
            pass
    if os.environ.get("BOX_PRELOAD_RAG", "1").strip().lower() not in ("0", "false", "no"):
        try:
            rag_routes._get_index(DATA_DIR, PUBLISHED_DIR)
        except Exception:
            pass


def main() -> int:
    PUBLISHED_DIR.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=_bg_startup_warmup, daemon=True, name="box-warmup").start()
    server = BoxHTTPServer((HOST, PORT), BoxHandler)
    sys.stderr.write(f"[box] listening on http://{HOST}:{PORT} web={WEB_DIR} data={DATA_DIR}\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
