"""30 TB Google Drive transparent cold-tier proxy with Keep-Alive pool, singleflight tee caching & bounded LRU."""

from __future__ import annotations

import http.client
import mimetypes
import os
import threading
import time
from http import HTTPStatus
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

import fast_cache

DRIVE_PROXY_URL = os.environ.get("BOX_DRIVE_PROXY_URL", "").strip().rstrip("/")
COLD_CACHE_DIR = Path(os.environ.get("BOX_COLD_CACHE_DIR", "/var/lib/surprise-box/cold-cache"))
COLD_ACCEL_PREFIX = os.environ.get("BOX_COLD_ACCEL_PREFIX", "").strip().rstrip("/")
COLD_CACHE_MAX_BYTES = int(os.environ.get("BOX_COLD_CACHE_MAX_BYTES", str(8 * 1024 * 1024 * 1024)))
MAX_AUTO_CACHE_FILE_BYTES = int(os.environ.get("BOX_COLD_CACHE_MAX_FILE_BYTES", str(120 * 1024 * 1024)))

_CACHE_LOCK = threading.Lock()
_INFLIGHT: set[str] = set()
_BG_SEM = threading.Semaphore(2)
_CONN_LOCK = threading.Lock()
_CONN_POOL: dict[tuple[str, str, int], list[http.client.HTTPConnection]] = {}
_NEG_LOCK = threading.Lock()
_NEG_404: dict[str, float] = {}
_NEG_TTL_SEC = 60.0
_TOUCH_LOCK = threading.Lock()
_LAST_TOUCH: dict[str, float] = {}
_TOUCH_INTERVAL_SEC = 300.0
# dir_str -> {fname: (mtime, size)}
_LRU_META: dict[str, dict[str, tuple[float, int]]] = {}
_STREAM_CHUNK = 262144


def _sanitize_name(rel: str) -> str | None:
    clean = unquote(rel).lstrip("/")
    if not clean or "/" in clean or "\\" in clean or clean in (".", "..") or ".." in Path(clean).parts:
        return None
    return clean


def _cache_file_path(fname: str) -> Path:
    return COLD_CACHE_DIR / fname


def _close_quiet(conn: http.client.HTTPConnection) -> None:
    try:
        conn.close()
    except Exception:
        pass


def _acquire_conn(scheme: str, host: str, port: int, timeout: float) -> http.client.HTTPConnection:
    key = (scheme, host, port)
    with _CONN_LOCK:
        bucket = _CONN_POOL.get(key)
        while bucket:
            conn = bucket.pop()
            if conn.sock is not None:
                conn.timeout = timeout
                return conn
            _close_quiet(conn)
    cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    return cls(host, port, timeout=timeout)


def _release_conn(key: tuple[str, str, int], conn: http.client.HTTPConnection, reusable: bool) -> None:
    if reusable and conn.sock is not None:
        with _CONN_LOCK:
            bucket = _CONN_POOL.setdefault(key, [])
            if len(bucket) < 8:
                bucket.append(conn)
                return
    _close_quiet(conn)


def _request_upstream(method: str, url: str, headers: dict[str, str], timeout: float = 30.0):
    parsed = urlparse(url)
    scheme = (parsed.scheme or "http").lower()
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if scheme == "https" else 80)
    path_q = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
    key = (scheme, host, port)
    req_hdrs = {"Connection": "keep-alive", **headers}
    for attempt in range(2):
        conn = _acquire_conn(scheme, host, port, timeout)
        reused = conn.sock is not None
        try:
            conn.request(method, path_q, headers=req_hdrs)
            resp = conn.getresponse()
            return key, conn, resp
        except (http.client.HTTPException, OSError):
            _close_quiet(conn)
            if attempt == 0 and reused:
                continue
            raise
    raise OSError("upstream_retry_exhausted")


def _neg_check(key: str) -> bool:
    now = time.monotonic()
    with _NEG_LOCK:
        exp = _NEG_404.get(key)
        if exp is None:
            return False
        if now < exp:
            return True
        _NEG_404.pop(key, None)
        return False


def _neg_put(key: str) -> None:
    now = time.monotonic()
    with _NEG_LOCK:
        if len(_NEG_404) > 512:
            _NEG_404.clear()
        _NEG_404[key] = now + _NEG_TTL_SEC


def _maybe_touch_lru(cached: Path, cdir: Path, fname: str) -> None:
    now_mono = time.monotonic()
    ck = str(cached)
    with _TOUCH_LOCK:
        last = _LAST_TOUCH.get(ck, 0.0)
        if (now_mono - last) < _TOUCH_INTERVAL_SEC:
            return
        if len(_LAST_TOUCH) > 1024:
            _LAST_TOUCH.clear()
        _LAST_TOUCH[ck] = now_mono
    now_wall = time.time()
    try:
        os.utime(cached, (now_wall, now_wall))
    except OSError:
        pass
    with _CACHE_LOCK:
        meta = _LRU_META.get(str(cdir))
        if meta is not None and fname in meta:
            meta[fname] = (now_wall, meta[fname][1])


def _sync_lru_meta_locked(cdir: Path) -> dict[str, tuple[float, int]]:
    dkey = str(cdir)
    meta = _LRU_META.get(dkey)
    if meta is not None:
        return meta
    meta = {}
    if cdir.is_dir():
        for p in cdir.iterdir():
            if not p.is_file() or p.name.endswith(".part"):
                continue
            try:
                st = p.stat()
                meta[p.name] = (st.st_mtime, st.st_size)
            except OSError:
                continue
    _LRU_META[dkey] = meta
    return meta


def prune_lru(cache_dir: Path | None = None, max_bytes: int | None = None) -> int:
    """Evict least-recently-used files when cold cache exceeds max_bytes. Returns evicted count."""
    cdir = cache_dir or COLD_CACHE_DIR
    limit = COLD_CACHE_MAX_BYTES if max_bytes is None else max_bytes
    if limit <= 0 or not cdir.is_dir():
        return 0
    meta = _sync_lru_meta_locked(cdir)
    total = sum(sz for _, sz in meta.values())
    if total <= limit:
        return 0
    target = int(limit * 0.88)
    entries = sorted(meta.items(), key=lambda kv: kv[1][0])
    evicted = 0
    for name, (_, sz) in entries:
        if total <= target:
            break
        p = cdir / name
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass
        meta.pop(name, None)
        total -= sz
        evicted += 1
    return evicted


def _record_cached_file(cdir: Path, fname: str, size: int, max_bytes: int) -> None:
    with _CACHE_LOCK:
        meta = _sync_lru_meta_locked(cdir)
        meta[fname] = (time.time(), size)
        prune_lru(cdir, max_bytes)


def _bg_cache_download(fname: str, upstream_url: str, cache_dir: Path, max_bytes: int) -> None:
    acquired = _BG_SEM.acquire(timeout=120.0)
    try:
        if not acquired:
            return
        cache_dir.mkdir(parents=True, exist_ok=True)
        dst = cache_dir / fname
        if dst.is_file():
            return
        tmp = cache_dir / f".{fname}.{os.getpid()}.{threading.get_ident()}.part"
        written = 0
        key = conn = resp = None
        clean_eof = False
        try:
            key, conn, resp = _request_upstream("GET", upstream_url, {"User-Agent": "sbox-cold-cache/1.1"}, timeout=180.0)
            if resp.status != 200:
                resp.read()
                clean_eof = True
                return
            clen = int(resp.getheader("Content-Length") or "0")
            if clen > MAX_AUTO_CACHE_FILE_BYTES:
                return
            with tmp.open("wb") as out:
                while True:
                    chunk = resp.read(_STREAM_CHUNK)
                    if not chunk:
                        clean_eof = True
                        break
                    written += len(chunk)
                    if written > MAX_AUTO_CACHE_FILE_BYTES:
                        raise ValueError("file exceeds auto-cache cap")
                    out.write(chunk)
            os.chmod(tmp, 0o644)
            os.replace(tmp, dst)
            _record_cached_file(cache_dir, fname, written, max_bytes)
        except Exception:
            tmp.unlink(missing_ok=True)
        finally:
            if key is not None and conn is not None and resp is not None:
                _release_conn(key, conn, clean_eof and not resp.will_close)
    finally:
        if acquired:
            _BG_SEM.release()
        with _CACHE_LOCK:
            _INFLIGHT.discard(fname)


def _schedule_bg_cache(fname: str, upstream_url: str, cache_dir: Path, max_bytes: int) -> None:
    if max_bytes <= 0:
        return
    with _CACHE_LOCK:
        if fname in _INFLIGHT or (cache_dir / fname).is_file():
            return
        _INFLIGHT.add(fname)
    threading.Thread(
        target=_bg_cache_download,
        args=(fname, upstream_url, cache_dir, max_bytes),
        daemon=True,
    ).start()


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
    """Serve cold media from local LRU cache or 30 TB Drive rclone HTTP upstream via Keep-Alive pool."""
    fname = _sanitize_name(rel_media)
    if not fname:
        return False
    ext = Path(fname).suffix.lower()
    if allow_exts is not None and ext not in allow_exts:
        return False

    cdir = cache_dir if cache_dir is not None else COLD_CACHE_DIR
    c_accel = COLD_ACCEL_PREFIX if cold_accel_prefix is None else cold_accel_prefix.rstrip("/")
    c_max = COLD_CACHE_MAX_BYTES if max_cache_bytes is None else max_cache_bytes

    # Tier 2: Check local bounded LRU cold-cache first (with throttled utime + ETag 304 + X-Accel-Redirect)
    cached = cdir / fname
    if cached.is_file():
        _maybe_touch_lru(cached, cdir, fname)
        if fast_cache.try_serve_accel_or_sidecar(
            handler, cached,
            accel_prefix=c_accel, accel_rel=cached.name,
            cache_control="private, max-age=86400", head_only=head_only,
        ):
            return True
        handler.serve_file(cached, cache_control="private, max-age=86400", head_only=head_only)
        return True

    # Tier 3: Stream transparently from local rclone serve http via Keep-Alive connection pool
    base_upstream = (DRIVE_PROXY_URL if proxy_url is None else proxy_url).strip().rstrip("/")
    if not base_upstream:
        return False
    neg_key = f"{base_upstream}/{fname}"
    if _neg_check(neg_key):
        return False

    upstream_url = f"{base_upstream}/{quote(fname)}"
    req_headers: dict[str, str] = {"User-Agent": "sbox-drive-proxy/1.1"}
    rng = handler.headers.get("Range")
    if rng:
        req_headers["Range"] = rng
    inm = handler.headers.get("If-None-Match")
    if inm and not rng:
        req_headers["If-None-Match"] = inm

    method = "HEAD" if head_only else "GET"
    try:
        key, conn, resp = _request_upstream(method, upstream_url, req_headers, timeout=30.0)
    except Exception:
        return False

    clean_eof = False
    try:
        if resp.status == 304:
            resp.read()
            clean_eof = True
            handler.send_response(HTTPStatus.NOT_MODIFIED)
            if resp.getheader("ETag"):
                handler.send_header("ETag", resp.getheader("ETag"))
            handler.send_header("Cache-Control", "private, max-age=86400")
            handler.end_headers()
            return True
        if resp.status == 416:
            resp.read()
            clean_eof = True
            handler.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            if resp.getheader("Content-Range"):
                handler.send_header("Content-Range", resp.getheader("Content-Range"))
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return True
        if resp.status == 404:
            resp.read()
            clean_eof = True
            _neg_put(neg_key)
            return False
        if resp.status >= 400:
            resp.read()
            clean_eof = True
            handler.send_json(502, {"error": "drive_upstream_error", "status": resp.status})
            return True

        ctype = resp.getheader("Content-Type") or mimetypes.guess_type(fname)[0] or "application/octet-stream"
        clen = resp.getheader("Content-Length")
        crange = resp.getheader("Content-Range")
        etag = resp.getheader("ETag")
        lmod = resp.getheader("Last-Modified")

        # Singleflight tee on full 200 GET (eliminates duplicate double-download!); bg cache only on 206 Range.
        tee_tmp: Path | None = None
        tee_claimed = False
        clen_int = int(clen) if (clen and clen.isdigit()) else 0
        if not head_only and c_max > 0:
            if resp.status == 200 and 0 < clen_int <= MAX_AUTO_CACHE_FILE_BYTES:
                with _CACHE_LOCK:
                    if fname not in _INFLIGHT and not cached.is_file():
                        _INFLIGHT.add(fname)
                        tee_claimed = True
                if tee_claimed:
                    try:
                        cdir.mkdir(parents=True, exist_ok=True)
                        tee_tmp = cdir / f".{fname}.{os.getpid()}.{threading.get_ident()}.part"
                    except OSError:
                        tee_tmp = None
                        with _CACHE_LOCK:
                            _INFLIGHT.discard(fname)
                        tee_claimed = False
            elif resp.status == 206:
                total_est = 0
                if crange and "/" in crange:
                    try:
                        total_est = int(crange.rsplit("/", 1)[1])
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
            resp.read()
            clean_eof = True
            return True

        tee_fp = None
        written = 0
        client_ok = True
        try:
            if tee_tmp is not None:
                try:
                    tee_fp = tee_tmp.open("wb")
                except OSError:
                    tee_fp = None
            while True:
                chunk = resp.read(_STREAM_CHUNK)
                if not chunk:
                    clean_eof = True
                    break
                if tee_fp is not None:
                    try:
                        tee_fp.write(chunk)
                        written += len(chunk)
                    except OSError:
                        tee_fp.close()
                        tee_fp = None
                        if tee_tmp:
                            tee_tmp.unlink(missing_ok=True)
                try:
                    handler.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    client_ok = False
                    break
        finally:
            if tee_fp is not None:
                try:
                    tee_fp.close()
                except OSError:
                    pass
            if tee_tmp is not None:
                if clean_eof and client_ok and written > 0 and (clen_int == 0 or written == clen_int):
                    try:
                        os.chmod(tee_tmp, 0o644)
                        os.replace(tee_tmp, cached)
                        _record_cached_file(cdir, fname, written, c_max)
                    except OSError:
                        tee_tmp.unlink(missing_ok=True)
                else:
                    tee_tmp.unlink(missing_ok=True)
            if tee_claimed:
                with _CACHE_LOCK:
                    _INFLIGHT.discard(fname)
        return True
    finally:
        _release_conn(key, conn, clean_eof and not resp.will_close)
