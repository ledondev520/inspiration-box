"""30 TB Google Drive transparent cold-tier proxy + bounded LRU disk cache for surprise-box."""

from __future__ import annotations

import mimetypes
import os
import threading
import time
import urllib.error
import urllib.request
from http import HTTPStatus
from pathlib import Path
from urllib.parse import quote, unquote

DRIVE_PROXY_URL = os.environ.get("BOX_DRIVE_PROXY_URL", "").strip().rstrip("/")
COLD_CACHE_DIR = Path(os.environ.get("BOX_COLD_CACHE_DIR", "/var/lib/surprise-box/cold-cache"))
COLD_ACCEL_PREFIX = os.environ.get("BOX_COLD_ACCEL_PREFIX", "").strip().rstrip("/")
COLD_CACHE_MAX_BYTES = int(os.environ.get("BOX_COLD_CACHE_MAX_BYTES", str(8 * 1024 * 1024 * 1024)))
MAX_AUTO_CACHE_FILE_BYTES = int(os.environ.get("BOX_COLD_CACHE_MAX_FILE_BYTES", str(120 * 1024 * 1024)))

_CACHE_LOCK = threading.Lock()
_INFLIGHT: set[str] = set()


def _sanitize_name(rel: str) -> str | None:
    clean = unquote(rel).lstrip("/")
    if not clean or "/" in clean or "\\" in clean or clean in (".", "..") or ".." in Path(clean).parts:
        return None
    return clean


def _cache_file_path(fname: str) -> Path:
    return COLD_CACHE_DIR / fname


def prune_lru(cache_dir: Path | None = None, max_bytes: int | None = None) -> int:
    """Evict least-recently-used files when cold cache exceeds max_bytes. Returns evicted count."""
    cdir = cache_dir or COLD_CACHE_DIR
    limit = COLD_CACHE_MAX_BYTES if max_bytes is None else max_bytes
    if limit <= 0 or not cdir.is_dir():
        return 0
    entries: list[tuple[float, int, Path]] = []
    total = 0
    for p in cdir.iterdir():
        if not p.is_file() or p.name.endswith(".part"):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        total += st.st_size
        entries.append((st.st_mtime, st.st_size, p))
    if total <= limit:
        return 0
    target = int(limit * 0.88)
    entries.sort(key=lambda row: row[0])
    evicted = 0
    for _, sz, p in entries:
        if total <= target:
            break
        try:
            p.unlink(missing_ok=True)
            total -= sz
            evicted += 1
        except OSError:
            pass
    return evicted


def _bg_cache_download(fname: str, upstream_url: str, cache_dir: Path, max_bytes: int) -> None:
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        dst = cache_dir / fname
        if dst.is_file():
            return
        tmp = cache_dir / f".{fname}.{os.getpid()}.{threading.get_ident()}.part"
        req = urllib.request.Request(upstream_url, method="GET", headers={"User-Agent": "sbox-cold-cache/1.0"})
        written = 0
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                clen = int(resp.headers.get("Content-Length") or "0")
                if clen > MAX_AUTO_CACHE_FILE_BYTES:
                    return
                with tmp.open("wb") as out:
                    while True:
                        chunk = resp.read(131072)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > MAX_AUTO_CACHE_FILE_BYTES:
                            raise ValueError("file exceeds auto-cache cap")
                        out.write(chunk)
            os.chmod(tmp, 0o644)
            os.replace(tmp, dst)
            with _CACHE_LOCK:
                prune_lru(cache_dir, max_bytes)
        except Exception:
            tmp.unlink(missing_ok=True)
    finally:
        with _CACHE_LOCK:
            _INFLIGHT.discard(fname)


def _schedule_bg_cache(fname: str, upstream_url: str, cache_dir: Path, max_bytes: int) -> None:
    if max_bytes <= 0:
        return
    with _CACHE_LOCK:
        if fname in _INFLIGHT or (cache_dir / fname).is_file():
            return
        _INFLIGHT.add(fname)
    t = threading.Thread(
        target=_bg_cache_download,
        args=(fname, upstream_url, cache_dir, max_bytes),
        daemon=True,
    )
    t.start()


def serve_cold_media(
    handler,
    rel_media: str,
    head_only: bool = False,
    allow_exts: frozenset[str] | None = None,
    *,
    proxy_url: str | None = None,
    cache_dir: Path | None = None,
    cold_accel_prefix: str | None = None,
    max_cache_bytes: int | None = None,
) -> bool:
    """Serve cold media from local LRU cache or 30 TB Drive rclone HTTP upstream. Returns True if served."""
    fname = _sanitize_name(rel_media)
    if not fname:
        return False
    ext = Path(fname).suffix.lower()
    if allow_exts is not None and ext not in allow_exts:
        return False

    cdir = cache_dir if cache_dir is not None else COLD_CACHE_DIR
    c_accel = COLD_ACCEL_PREFIX if cold_accel_prefix is None else cold_accel_prefix.rstrip("/")
    c_max = COLD_CACHE_MAX_BYTES if max_cache_bytes is None else max_cache_bytes

    # Tier 2: Check local bounded LRU cold-cache first
    cached = cdir / fname
    if cached.is_file():
        try:
            now = time.time()
            os.utime(cached, (now, now))
        except OSError:
            pass
        if c_accel:
            ctype, _ = mimetypes.guess_type(str(cached))
            handler.send_response(HTTPStatus.OK)
            handler.send_header("Content-Type", ctype or "application/octet-stream")
            handler.send_header("Cache-Control", "private, max-age=86400")
            handler.send_header("X-Accel-Redirect", f"{c_accel}/{quote(cached.name)}")
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return True
        handler.serve_file(cached, cache_control="private, max-age=86400", head_only=head_only)
        return True

    # Tier 3: Stream transparently from local rclone serve http (30 TB Google Drive)
    base_upstream = (DRIVE_PROXY_URL if proxy_url is None else proxy_url).strip().rstrip("/")
    if not base_upstream:
        return False

    upstream_url = f"{base_upstream}/{quote(fname)}"
    req_headers: dict[str, str] = {"User-Agent": "sbox-drive-proxy/1.0"}
    rng = handler.headers.get("Range")
    if rng:
        req_headers["Range"] = rng
    inm = handler.headers.get("If-None-Match")
    if inm and not rng:
        req_headers["If-None-Match"] = inm

    method = "HEAD" if head_only else "GET"
    req = urllib.request.Request(upstream_url, headers=req_headers, method=method)
    try:
        resp = urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as e:
        if e.code == 304:
            handler.send_response(HTTPStatus.NOT_MODIFIED)
            if e.headers.get("ETag"):
                handler.send_header("ETag", e.headers["ETag"])
            handler.send_header("Cache-Control", "private, max-age=86400")
            handler.end_headers()
            return True
        if e.code == 416:
            handler.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            if e.headers.get("Content-Range"):
                handler.send_header("Content-Range", e.headers["Content-Range"])
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return True
        if e.code == 404:
            return False
        handler.send_json(502, {"error": "drive_upstream_error", "status": e.code})
        return True
    except Exception:
        return False

    with resp:
        ctype = resp.headers.get("Content-Type") or mimetypes.guess_type(fname)[0] or "application/octet-stream"
        clen = resp.headers.get("Content-Length")
        crange = resp.headers.get("Content-Range")
        etag = resp.headers.get("ETag")
        lmod = resp.headers.get("Last-Modified")

        # Schedule background LRU warm-up on first GET of reasonable size
        if not head_only and resp.status in (200, 206):
            total_est = 0
            if crange and "/" in crange:
                try:
                    total_est = int(crange.rsplit("/", 1)[1])
                except ValueError:
                    total_est = 0
            elif clen:
                try:
                    total_est = int(clen)
                except ValueError:
                    total_est = 0
            if 0 < total_est <= MAX_AUTO_CACHE_FILE_BYTES:
                _schedule_bg_cache(fname, upstream_url, cdir, c_max)

        handler.send_response(resp.status)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("Cache-Control", "private, max-age=86400")
        if etag:
            handler.send_header("ETag", etag)
        if lmod:
            handler.send_header("Last-Modified", lmod)
        if crange:
            handler.send_header("Content-Range", crange)
        if clen is not None:
            handler.send_header("Content-Length", clen)
        handler.end_headers()
        if head_only:
            return True
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            try:
                handler.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                break
    return True
