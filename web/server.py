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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import ai_assist_routes
import anthology_routes
import box_helpers
import bundle_routes
import deep_routes
import drive_proxy
import lab_routes
import rag_routes
import rss_routes
import share_routes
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

FEEDBACK_LOCK = threading.Lock()
MANIFEST_LOCK = threading.Lock()
_MANIFEST_CACHE: tuple[int, int, dict] | None = None
_BOX_RESP_CACHE: dict[str, bytes] = {}
_ITEM_RESP_CACHE: dict[str, bytes] = {}
_GZIP_CACHE: dict[tuple[str, int, int], bytes] = {}
_INDEX_HTML_CACHE: tuple[tuple[tuple[str, int], ...], bytes, str] | None = None
DETAIL_ONLY_KEYS = (
    "markdown", "sources", "data_table", "cost_note", "slides", "audio_clips",
    "shorts", "images", "flow_media", "reusable_workflow", "docs_url", "note_path", "notebook",
)
SLIM_VISUAL_KEYS = ("pillar", "short_title", "for_you_one", "share_hook", "freshness_badge")
VERSIONED_ASSETS = (
    "styles.css", "components.css", "triage.css", "gpu-lab.css", "player.css", "spark.css", "radar.css",
    "charts.js", "canvas-viewer.js", "study.js", "triage.js", "gpu-lab.js",
    "player.js", "slides.js", "detail-helpers.js", "spark.js", "radar.js", "ai-assist.js",
    "share-poster.js", "offline-detail.js", "app.js",
)
ACCEL_EXTS = frozenset({".mp4", ".mp3", ".m4a", ".jpg", ".jpeg", ".png", ".webp", ".pdf", ".pptx"})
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
    if role == "guest":
        payload = f"v1g.{issued_at}.{_share_fp()}"
    else:
        payload = f"v1.{issued_at}"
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
    with FEEDBACK_LOCK:
        if not FEEDBACK_PATH.exists():
            return {"items": {}}
        try:
            data = json.loads(FEEDBACK_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("items"), dict):
                return data
        except Exception:
            pass
        return {"items": {}}


def write_feedback_item(run_number: int, rating: str, note: str) -> dict:
    key = str(run_number)
    now_iso = dt.datetime.now(TZ_CST).isoformat(timespec="seconds")
    with FEEDBACK_LOCK:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        data = {"items": {}}
        if FEEDBACK_PATH.exists():
            try:
                loaded = json.loads(FEEDBACK_PATH.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("items"), dict):
                    data = loaded
            except Exception:
                pass
        prev_rating = (data["items"].get(key) or {}).get("rating", "")
        entry = {
            "run_number": run_number,
            "rating": rating,
            "note": note,
            "updated_at": now_iso,
        }
        if not rating and not note:
            data["items"].pop(key, None)
        else:
            data["items"][key] = entry
        tmp = FEEDBACK_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, FEEDBACK_PATH)
        _BOX_RESP_CACHE.clear()
        _ITEM_RESP_CACHE.clear()
        # Append-only incremental history log (never rewrites or copies old records)
        ev = {"ts": now_iso, "run": run_number, "prev": prev_rating, "rating": rating, "note": note}
        with EVENTS_PATH.open("a", encoding="utf-8") as ef:
            ef.write(json.dumps(ev, ensure_ascii=False) + "\n")
        return entry


def _build_manifest_state(data: dict, mtime_ns: int, size: int) -> dict:
    items = data.get("items", []) if isinstance(data.get("items"), list) else []
    by_run: dict[int, dict] = {}
    slim_items: list[dict] = []
    search_docs: list[dict] = []
    for item in items:
        rn = int(item.get("run_number", 0) or 0)
        by_run[rn] = item
        slim = {k: v for k, v in item.items() if k not in DETAIL_ONLY_KEYS}
        if isinstance(slim.get("visual"), dict):
            vis = slim["visual"]
            slim_vis = {k: vis[k] for k in SLIM_VISUAL_KEYS if k in vis}
            if not slim.get("cover") and "card_stat" in vis:
                slim_vis["card_stat"] = vis["card_stat"]
            slim["visual"] = slim_vis
        slim["has_detail"] = True
        if item.get("shorts"):
            slim["shorts_count"] = len(item["shorts"])
        slim_items.append(slim)
        search_docs.append(box_helpers.build_search_doc(item))
    return {
        "mtime_ns": mtime_ns,
        "size": size,
        "data": data,
        "by_run": by_run,
        "slim_items": slim_items,
        "search_docs": search_docs,
    }


def _get_manifest_state() -> dict:
    global _MANIFEST_CACHE
    mpath = PUBLISHED_DIR / "manifest.json"
    try:
        st = mpath.stat()
    except OSError:
        empty = {"meta": {"progress": 0, "max_runs": 36, "updated_at": ""}, "items": []}
        return _build_manifest_state(empty, 0, 0)
    with MANIFEST_LOCK:
        if _MANIFEST_CACHE and _MANIFEST_CACHE[0] == st.st_mtime_ns and _MANIFEST_CACHE[1] == st.st_size:
            return _MANIFEST_CACHE[2]
    try:
        data = json.loads(mpath.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            state = _build_manifest_state(data, st.st_mtime_ns, st.st_size)
            with MANIFEST_LOCK:
                _MANIFEST_CACHE = (st.st_mtime_ns, st.st_size, state)
                _BOX_RESP_CACHE.clear()
                _ITEM_RESP_CACHE.clear()
            return state
    except Exception:
        pass
    empty = {"meta": {"progress": 0, "max_runs": 36, "updated_at": ""}, "items": []}
    return _build_manifest_state(empty, 0, 0)


def latest_hero_cover(role: str | None) -> str:
    """Return latest visible episode cover filename for authenticated Link: preload (never for unauth)."""
    if not role:
        return ""
    st = _get_manifest_state()
    items = st.get("slim_items") or []
    if not items:
        return ""
    fb_items = read_feedback().get("items", {})
    best_rn = -1
    best_cov = ""
    for it in items:
        rn = int(it.get("run_number") or 0)
        if rn <= best_rn:
            continue
        if (fb_items.get(str(rn)) or {}).get("rating") == "dismiss":
            continue
        cov = str(it.get("cover") or "").strip()
        if cov:
            best_rn = rn
            best_cov = cov
    return best_cov


def load_manifest() -> dict:
    return _get_manifest_state()["data"]


def _feedback_mtime_ns() -> int:
    try:
        return FEEDBACK_PATH.stat().st_mtime_ns
    except OSError:
        return 0


def _deep_jobs_mtime_ns() -> int:
    try:
        return (DATA_DIR / "deep_jobs.json").stat().st_mtime_ns
    except OSError:
        return 0


def box_etag(slim: bool = True, role: str = "owner") -> str:
    st = _get_manifest_state()
    return f'W/"box2-{role}-{st["mtime_ns"]:x}-{st["size"]:x}-{_feedback_mtime_ns():x}-{_deep_jobs_mtime_ns():x}-{1 if slim else 0}"'


def _redact_guest_item(item: dict) -> dict:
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


def build_box_payload(slim: bool = True, role: str = "owner") -> dict:
    st = _get_manifest_state()
    manifest = st["data"]
    fb = read_feedback()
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
            out_items.append(_redact_guest_item(item))
        else:
            entry = dict(item)
            entry["feedback"] = fb_entry
            out_items.append(entry)
    meta = dict(manifest.get("meta", {}))
    if is_guest:
        meta.pop("master_notebook", None)
        meta["progress"] = len(out_items)
    payload: dict = {
        "role": role,
        "share_enabled": bool(SHARE_TOKEN) if not is_guest else False,
        "rss_enabled": bool(RSS_TOKEN) if not is_guest else bool(RSS_TOKEN and SHARE_TOKEN),
        "meta": meta,
        "items": out_items,
    }
    if not is_guest:
        payload["feedback_summary"] = summarize_feedback(manifest, fb)
        payload["deep_jobs"] = deep_routes.read_deep_jobs(DATA_DIR)
    return payload


def load_item_detail(run_number: int, role: str = "owner") -> tuple[dict, str] | None:
    st = _get_manifest_state()
    item = st["by_run"].get(run_number)
    if not item:
        return None
    if role == "guest":
        fb_entry = read_feedback().get("items", {}).get(str(run_number), {})
        if fb_entry.get("rating") == "dismiss":
            return None
    etag = f'W/"item3-{role}-{run_number}-{st["mtime_ns"]:x}-{st["size"]:x}"'
    raw_sources = item.get("sources") or []
    sources_stub = [{"index": i, "title": s.get("title", ""), "lazy": True} for i, s in enumerate(raw_sources) if isinstance(s, dict)]
    flow = item.get("flow_media")
    if role == "guest" and isinstance(flow, dict):
        flow = dict(flow)
        if isinstance(flow.get("video"), dict):
            fv = dict(flow["video"])
            fv.pop("drive_url", None)
            flow["video"] = fv
    return (
        {
            "run_number": run_number,
            "markdown": item.get("markdown", ""),
            "sources": sources_stub,
            "data_table": item.get("data_table"),
            "slides": item.get("slides"),
            "audio_clips": item.get("audio_clips") or [],
            "shorts": item.get("shorts") or [],
            "images": item.get("images") or [],
            "flow_media": flow,
            "visual": item.get("visual"),
            "reusable_workflow": item.get("reusable_workflow", ""),
            "docs_url": "" if role == "guest" else item.get("docs_url", ""),
            "notebook": None if role == "guest" else item.get("notebook"),
            "cost_note": "" if role == "guest" else item.get("cost_note", ""),
        },
        etag,
    )


def load_item_sources(run_number: int, role: str = "owner") -> tuple[dict, str] | None:
    st = _get_manifest_state()
    item = st["by_run"].get(run_number)
    if not item:
        return None
    if role == "guest":
        fb_entry = read_feedback().get("items", {}).get(str(run_number), {})
        if fb_entry.get("rating") == "dismiss":
            return None
    etag = f'W/"src-{role}-{run_number}-{st["mtime_ns"]:x}-{st["size"]:x}"'
    return ({"run_number": run_number, "sources": item.get("sources") or []}, etag)


def search_items(query: str, limit: int = 36, exclude_runs: set[int] | None = None) -> list[dict]:
    return box_helpers.search_items(_get_manifest_state()["search_docs"], query, limit=limit, exclude_runs=exclude_runs)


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
        return _INDEX_HTML_CACHE[1], _INDEX_HTML_CACHE[2]
    html = idx_path.read_text(encoding="utf-8")
    for asset, ver in versions.items():
        html = html.replace(f'href="{asset}"', f'href="{asset}?v={ver}"').replace(f'src="{asset}"', f'src="{asset}?v={ver}"')
    raw = html.encode("utf-8")
    etag = f'W/"idx-{hashlib.sha1(raw).hexdigest()[:12]}"'
    _INDEX_HTML_CACHE = (key, raw, etag)
    return raw, etag


def cached_gzip(path: Path, st: os.stat_result) -> bytes:
    if st.st_size > 2_097_152:
        return gzip.compress(path.read_bytes(), compresslevel=6)
    key = (str(path), st.st_mtime_ns, st.st_size)
    hit = _GZIP_CACHE.get(key)
    if hit is not None:
        return hit
    comp = gzip.compress(path.read_bytes(), compresslevel=6)
    if len(_GZIP_CACHE) > 64:
        _GZIP_CACHE.clear()
    _GZIP_CACHE[key] = comp
    return comp


def summarize_feedback(manifest: dict, fb: dict) -> dict:
    return box_helpers.summarize_feedback(manifest, fb)


def safe_resolve(base: Path, rel: str) -> Path | None:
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


def inject_prototype_theme(html_text: str, theme: str = "light") -> str:
    return box_helpers.inject_prototype_theme(html_text, theme=theme)


class BoxHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    timeout = 65

    def log_message(self, fmt: str, *args) -> None:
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
        inm = self.headers.get("If-None-Match", "")
        return bool(inm and etag in [t.strip() for t in inm.split(",")])

    def client_wants_gzip(self, brotli_handled: bool = True) -> bool:
        ae = self.headers.get("Accept-Encoding", "").lower()
        if "gzip" not in ae:
            return False
        if brotli_handled and "br" in ae and self.headers.get("X-Forwarded-Proto"):
            return False
        return True

    def send_json(self, code: int, payload: dict, extra_headers: dict[str, str] | None = None, cache_control: str = "private, no-store", etag: str | None = None) -> None:
        if code == 200 and etag and self._etag_matches(etag):
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_control)
            self.end_headers()
            return
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        use_gzip = len(body) > 1024 and self.client_wants_gzip(brotli_handled=True)
        if use_gzip:
            body = gzip.compress(body, compresslevel=6)
        self._send_raw_json(code, body, use_gzip, extra_headers=extra_headers, cache_control=cache_control, etag=etag)

    def _send_raw_json(self, code: int, body: bytes, is_gzip: bool, extra_headers: dict[str, str] | None = None, cache_control: str = "private, no-store", etag: str | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if self.command == "POST" and not getattr(self, "_body_consumed", False) and int(self.headers.get("Content-Length", "0") or 0) > 0:
            self.close_connection = True
            self.send_header("Connection", "close")
        if is_gzip:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        if etag:
            self.send_header("ETag", etag)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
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
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def serve_file(self, path: Path, cache_control: str = "private, no-cache", head_only: bool = False) -> None:
        st = path.stat()
        size = st.st_size
        etag = f'W/"{st.st_mtime_ns:x}-{size:x}"'
        range_header = self.headers.get("Range")
        inm = self.headers.get("If-None-Match", "")
        if not range_header and inm and etag in [t.strip() for t in inm.split(",")]:
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_control)
            self.end_headers()
            return

        ctype, _ = mimetypes.guess_type(str(path))
        if not ctype:
            ctype = "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"

        suf = path.suffix.lower()
        if (
            not range_header
            and size > 4096
            and suf in (".html", ".json", ".js", ".css", ".svg", ".canvas")
            and self.client_wants_gzip(brotli_handled=(suf != ".canvas"))
        ):
            payload = cached_gzip(path, st)
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_control)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if not head_only:
                self.wfile.write(payload)
            return

        start, end = 0, size - 1
        status = HTTPStatus.OK

        if range_header and range_header.startswith("bytes=") and size > 0:
            spec = range_header[6:].split(",")[0].strip()
            m = re.match(r"^(\d*)-(\d*)$", spec)
            if m:
                s_str, e_str = m.groups()
                if s_str and e_str:
                    start, end = int(s_str), min(int(e_str), size - 1)
                elif s_str:
                    start, end = int(s_str), size - 1
                elif e_str:
                    suffix = int(e_str)
                    start, end = max(0, size - suffix), size - 1
                if start >= size or start > end:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = HTTPStatus.PARTIAL_CONTENT

        length = max(0, end - start + 1) if size > 0 else 0
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cache_control)
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(length))
        self.end_headers()
        if head_only or length == 0:
            return
        with path.open("rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(65536, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break
                remaining -= len(chunk)

    def do_HEAD(self) -> None:
        self._handle_get(head_only=True)

    def do_GET(self) -> None:
        self._handle_get(head_only=False)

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
            slim = qs.get("full", ["0"])[0] != "1"
            etag = box_etag(slim=slim, role=role)
            if self._etag_matches(etag):
                self.send_response(HTTPStatus.NOT_MODIFIED)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", "private, no-cache")
                self.end_headers()
                return
            want_gzip = self.client_wants_gzip(brotli_handled=True)
            cache_key = f"{etag}:{'gz' if want_gzip else 'raw'}"
            cached_body = _BOX_RESP_CACHE.get(cache_key)
            if cached_body is None:
                raw_bytes = json.dumps(build_box_payload(slim=slim, role=role), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                cached_body = gzip.compress(raw_bytes, compresslevel=6) if (want_gzip and len(raw_bytes) > 1024) else raw_bytes
                if len(_BOX_RESP_CACHE) > 12:
                    _BOX_RESP_CACHE.clear()
                _BOX_RESP_CACHE[cache_key] = cached_body
            is_gz = want_gzip and cached_body[:2] == b"\x1f\x8b"
            self._send_raw_json(200, cached_body, is_gz, cache_control="private, no-cache", etag=etag)
            return

        if path == "/api/search":
            role = self.auth_role()
            if not role:
                self.send_json(401, {"error": "auth_required"})
                return
            q = (qs.get("q", [""])[0] or "").strip()[:120]
            excluded = None
            if role == "guest":
                fb_items = read_feedback().get("items", {})
                excluded = {int(k) for k, v in fb_items.items() if k.isdigit() and v.get("rating") == "dismiss"}
            hits = search_items(q, exclude_runs=excluded)
            self.send_json(200, {"q": q, "total": len(hits), "hits": hits}, cache_control="private, no-store")
            return

        m_src = re.match(r"^/api/item/(\d{1,3})/sources$", path)
        if m_src:
            role = self.auth_role()
            if not role:
                self.send_json(401, {"error": "auth_required"})
                return
            found = load_item_sources(int(m_src.group(1)), role=role)
            if not found:
                self.send_json(404, {"error": "not_found"})
                return
            payload, etag = found
            self.send_json(200, payload, cache_control="private, max-age=3600", etag=etag)
            return

        m_item = re.match(r"^/api/item/(\d{1,3})$", path)
        if m_item:
            role = self.auth_role()
            if not role:
                self.send_json(401, {"error": "auth_required"})
                return
            found = load_item_detail(int(m_item.group(1)), role=role)
            if not found:
                self.send_json(404, {"error": "not_found"})
                return
            detail, etag = found
            if self._etag_matches(etag):
                self.send_response(HTTPStatus.NOT_MODIFIED)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", "private, no-cache")
                self.end_headers()
                return
            want_gzip = self.client_wants_gzip(brotli_handled=True)
            ck = f"{etag}:{'gz' if want_gzip else 'raw'}"
            cached_body = _ITEM_RESP_CACHE.get(ck)
            if cached_body is None:
                raw_b = json.dumps(detail, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                cached_body = gzip.compress(raw_b, compresslevel=6) if (want_gzip and len(raw_b) > 1024) else raw_b
                if len(_ITEM_RESP_CACHE) > 64:
                    _ITEM_RESP_CACHE.clear()
                _ITEM_RESP_CACHE[ck] = cached_body
            is_gz = want_gzip and cached_body[:2] == b"\x1f\x8b"
            self._send_raw_json(200, cached_body, is_gz, cache_control="private, no-cache", etag=etag)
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
            body = inject_prototype_theme(fpath.read_text(encoding="utf-8", errors="replace"), theme=theme).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "private, no-store")
            self.end_headers()
            if not head_only:
                self.wfile.write(body)
            return

        if path.startswith("/media/"):
            if not self.is_authenticated():
                self.send_json(401, {"error": "auth_required"})
                return
            rel_media = path[len("/media/"):]
            fpath = safe_resolve(PUBLISHED_DIR / "media", rel_media)
            if not fpath:
                if drive_proxy.serve_cold_media(self, rel_media, head_only=head_only):
                    return
                self.send_json(404, {"error": "not_found"})
                return
            if ACCEL_PREFIX and fpath.suffix.lower() in ACCEL_EXTS:
                ctype, _ = mimetypes.guess_type(str(fpath))
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", ctype or "application/octet-stream")
                self.send_header("Cache-Control", "private, max-age=86400, stale-while-revalidate=604800")
                self.send_header("X-Accel-Redirect", f"{ACCEL_PREFIX.rstrip('/')}/{quote(fpath.name)}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.serve_file(fpath, cache_control="private, max-age=86400, stale-while-revalidate=604800", head_only=head_only)
            return

        if rss_routes.handle_get(
            self, path, qs, head_only, RSS_TOKEN, PUBLISHED_DIR, WEB_DIR, ACCEL_PREFIX, load_manifest,
            share_token=SHARE_TOKEN, session_secret=SESSION_SECRET, read_feedback=read_feedback,
        ):
            return

        if share_routes.handle_get(
            self, path, qs, head_only, SHARE_TOKEN, PUBLISHED_DIR, WEB_DIR,
            load_manifest, read_feedback, sign_session, COOKIE_NAME, COOKIE_PATH, GUEST_TTL,
            data_dir=DATA_DIR, session_secret=SESSION_SECRET, sync_token=SYNC_TOKEN,
        ):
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

        _hero_cov = latest_hero_cover(self.auth_role()) if path in ("", "/", "/index.html") else ""
        if bundle_routes.handle_get(self, path, qs, head_only, WEB_DIR, hero_cover=_hero_cov):
            return

        # Frontend static shell fallback (individual assets & icons; never serve raw .json from public WEB_DIR).
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        static_path = safe_resolve(WEB_DIR, rel)
        if static_path and static_path.suffix.lower() == ".json":
            self.send_json(404, {"error": "not_found"})
            return
        if not static_path:
            if bundle_routes.handle_get(self, "/index.html", qs, head_only, WEB_DIR, hero_cover=latest_hero_cover(self.auth_role())):
                return
            static_path = WEB_DIR / "index.html"
        if static_path.name == "index.html":
            raw_html, etag = render_versioned_index()
            if self._etag_matches(etag):
                self.send_response(HTTPStatus.NOT_MODIFIED)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                return
            want_gz = self.client_wants_gzip(brotli_handled=True)
            body = gzip.compress(raw_html, compresslevel=6) if want_gz else raw_html
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            if want_gz:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if not head_only:
                self.wfile.write(body)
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
                resp_payload: dict = {"ok": True, "role": granted_role}
                if body.get("with_box") or qs.get("with_box", ["0"])[0] == "1":
                    resp_payload["box"] = build_box_payload(slim=True, role=granted_role)
                self.send_json(200, resp_payload, extra_headers={"Set-Cookie": cookie})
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


class BoxHTTPServer(ThreadingHTTPServer):
    # Prevent Linux TCP SYN drops (default backlog=5 causes 1s-14.5s stalls under HTTP/2 parallel bursts!)
    request_queue_size = 256
    daemon_threads = True
    allow_reuse_address = True


def main() -> int:
    PUBLISHED_DIR.mkdir(parents=True, exist_ok=True)
    if os.environ.get("BOX_PRELOAD_RAG", "0").strip().lower() in ("1", "true", "yes"):
        threading.Thread(target=rag_routes._get_index, args=(DATA_DIR, PUBLISHED_DIR), daemon=True).start()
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
