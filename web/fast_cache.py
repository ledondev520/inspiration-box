"""Shared high-speed JSON, pre-compression (gz/br), ETag/304, X-Accel-Redirect, sendfile, and pooled HTTP helpers."""

from __future__ import annotations

import atexit
import concurrent.futures
import gzip
import json
import mimetypes
import os
import re
import threading
import time
from collections import OrderedDict
from http import HTTPStatus
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, unquote

try:
    import orjson as _orjson  # type: ignore
except Exception:
    _orjson = None

try:
    import brotli as _brotli  # type: ignore
except Exception:
    _brotli = None

HAS_ORJSON = _orjson is not None
HAS_BROTLI = _brotli is not None
_GZIP_MAGIC = b"\x1f\x8b"


def fast_loads(raw: bytes | str) -> Any:
    if _orjson is not None:
        return _orjson.loads(raw)
    if isinstance(raw, (bytes, bytearray, memoryview)):
        return json.loads(bytes(raw).decode("utf-8"))
    return json.loads(raw)


def fast_dumps_bytes(obj: Any) -> bytes:
    if _orjson is not None:
        try:
            return _orjson.dumps(obj)
        except TypeError:
            pass
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def nginx_handles_brotli() -> bool:
    return os.environ.get("BOX_NGINX_BROTLI", "0").strip().lower() in ("1", "true", "yes")


def web_stat_ttl() -> float:
    raw = os.environ.get("BOX_WEB_STAT_TTL", "1.0").strip()
    try:
        return max(0.0, float(raw))
    except ValueError:
        return 1.0


def compress_variants(raw: bytes, *, min_size: int = 512, gz_level: int = 6, br_quality: int = 4) -> tuple[bytes, bytes, bytes]:
    """Return (raw, gz_bytes_or_empty, br_bytes_or_empty) for pre-serialized payload bytes."""
    if len(raw) < min_size:
        return raw, b"", b""
    gz = gzip.compress(raw, compresslevel=gz_level)
    if len(gz) >= len(raw):
        gz = b""
    br = b""
    if _brotli is not None:
        try:
            cand = _brotli.compress(raw, quality=br_quality)
            if len(cand) < len(raw):
                br = cand
        except Exception:
            br = b""
    return raw, gz, br


def etag_matches(handler, etag: str) -> bool:
    if not etag:
        return False
    inm = handler.headers.get("If-None-Match", "")
    if not inm:
        return False
    if inm.strip() == "*":
        return True
    target_core = etag[2:] if etag.startswith("W/") else etag
    for tok in inm.split(","):
        t = tok.strip()
        if not t:
            continue
        if t == etag:
            return True
        t_core = t[2:] if t.startswith("W/") else t
        if t_core == target_core:
            return True
    return False


def pick_encoding(
    handler,
    raw: bytes,
    gz: bytes = b"",
    br: bytes = b"",
    *,
    brotli_handled: bool = True,
) -> tuple[bytes, str]:
    """Select best pre-compressed payload without ever falling back to uncompressed big bodies unintentionally."""
    ae = handler.headers.get("Accept-Encoding", "").lower()
    wants_br = "br" in ae
    wants_gz = "gzip" in ae
    if wants_br:
        if br:
            return br, "br"
        if brotli_handled and nginx_handles_brotli() and handler.headers.get("X-Forwarded-Proto"):
            return raw, ""
        if wants_gz and gz:
            return gz, "gzip"
        return raw, ""
    if wants_gz and gz:
        return gz, "gzip"
    return raw, ""


def send_304(handler, etag: str, cache_control: str = "private, no-cache", vary_encoding: bool = False) -> None:
    handler.send_response(HTTPStatus.NOT_MODIFIED)
    handler.send_header("ETag", etag)
    handler.send_header("Cache-Control", cache_control)
    if vary_encoding:
        handler.send_header("Vary", "Accept-Encoding")
    handler.end_headers()


def send_encoded_bytes(
    handler,
    status: int,
    content_type: str,
    raw: bytes,
    gz: bytes = b"",
    br: bytes = b"",
    *,
    etag: str | None = None,
    cache_control: str = "private, no-cache",
    extra_headers: dict[str, str] | None = None,
    head_only: bool = False,
    brotli_handled: bool = True,
) -> None:
    if status == 200 and etag and etag_matches(handler, etag):
        send_304(handler, etag, cache_control, vary_encoding=bool(gz or br))
        return
    body, enc = pick_encoding(handler, raw, gz, br, brotli_handled=brotli_handled)
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    if handler.command == "POST" and not getattr(handler, "_body_consumed", False) and int(handler.headers.get("Content-Length", "0") or 0) > 0:
        handler.close_connection = True
        handler.send_header("Connection", "close")
    if enc:
        handler.send_header("Content-Encoding", enc)
        handler.send_header("Vary", "Accept-Encoding")
    elif gz or br:
        handler.send_header("Vary", "Accept-Encoding")
    if etag:
        handler.send_header("ETag", etag)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", cache_control)
    if extra_headers:
        for k, v in extra_headers.items():
            handler.send_header(k, v)
    handler.end_headers()
    if not head_only and body:
        try:
            handler.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


def send_file_zero_copy(handler, path: Path, start: int, length: int) -> None:
    """Stream file slice via os.sendfile when supported, else 256KB buffered read/write."""
    if length <= 0:
        return
    with path.open("rb") as f:
        if length >= 32768 and hasattr(os, "sendfile") and hasattr(handler, "connection"):
            try:
                handler.wfile.flush()
                sock_fd = handler.connection.fileno()
                file_fd = f.fileno()
                offset = start
                remaining = length
                while remaining > 0:
                    sent = os.sendfile(sock_fd, file_fd, offset, min(remaining, 1_048_576))
                    if sent <= 0:
                        break
                    offset += sent
                    remaining -= sent
                if remaining == 0:
                    return
                # Partial fallback if sendfile stopped early
                f.seek(offset)
                length = remaining
            except (BrokenPipeError, ConnectionResetError):
                return
            except OSError:
                f.seek(start)
        else:
            f.seek(start)
        remaining = length
        while remaining > 0:
            chunk = f.read(min(262144, remaining))
            if not chunk:
                break
            try:
                handler.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                break
            remaining -= len(chunk)


def find_fresh_sidecar(path: Path, st: os.stat_result, accept_encoding: str) -> tuple[Path, str, os.stat_result] | None:
    """Locate a fresh pre-compressed .br or .gz sidecar file next to `path`."""
    ae = (accept_encoding or "").lower()
    candidates: list[tuple[str, str]] = []
    if "br" in ae:
        candidates.append((".br", "br"))
    if "gzip" in ae:
        candidates.append((".gz", "gzip"))
    for ext, enc in candidates:
        sp = Path(str(path) + ext)
        try:
            sst = sp.stat()
        except OSError:
            continue
        if sst.st_size > 0 and sst.st_mtime_ns >= st.st_mtime_ns and sst.st_size < st.st_size:
            return sp, enc, sst
    return None


def try_serve_accel_or_sidecar(
    handler,
    path: Path,
    *,
    accel_prefix: str = "",
    accel_rel: str = "",
    cache_control: str = "private, no-cache",
    head_only: bool = False,
    extra_headers: dict[str, str] | None = None,
    content_type_override: str = "",
) -> bool:
    """Check ETag 304 first, then use X-Accel-Redirect (preserving subdirs) or fresh .br/.gz sidecar."""
    try:
        st = path.stat()
    except OSError:
        return False
    etag = f'W/"{st.st_mtime_ns:x}-{st.st_size:x}"'
    range_header = handler.headers.get("Range")
    if not range_header and etag_matches(handler, etag):
        send_304(handler, etag, cache_control)
        return True

    ctype = content_type_override
    if not ctype:
        ctype, _ = mimetypes.guess_type(str(path))
        if not ctype:
            ctype = "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"

    if accel_prefix and accel_rel:
        clean_rel = "/".join(quote(seg, safe="") for seg in accel_rel.strip("/").split("/") if seg)
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", ctype)
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", cache_control)
        handler.send_header("X-Accel-Redirect", f"{accel_prefix.rstrip('/')}/{clean_rel}")
        if extra_headers:
            for k, v in extra_headers.items():
                handler.send_header(k, v)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return True

    if not range_header:
        sc = find_fresh_sidecar(path, st, handler.headers.get("Accept-Encoding", ""))
        if sc is not None:
            sc_path, enc, sst = sc
            handler.send_response(HTTPStatus.OK)
            handler.send_header("Content-Type", ctype)
            handler.send_header("Content-Encoding", enc)
            handler.send_header("Vary", "Accept-Encoding")
            handler.send_header("ETag", etag)
            handler.send_header("Cache-Control", cache_control)
            if extra_headers:
                for k, v in extra_headers.items():
                    handler.send_header(k, v)
            handler.send_header("Content-Length", str(sst.st_size))
            handler.end_headers()
            if not head_only:
                send_file_zero_copy(handler, sc_path, 0, sst.st_size)
            return True
    return False


class EncodedRespCache:
    """Thread-safe bounded LRU cache storing pre-serialized (raw, gz, br, etag) tuples."""

    def __init__(self, max_entries: int = 64) -> None:
        self._lock = threading.Lock()
        self._max = max(4, int(max_entries))
        self._data: OrderedDict[Any, tuple[bytes, bytes, bytes, str]] = OrderedDict()

    def get(self, key: Any) -> tuple[bytes, bytes, bytes, str] | None:
        with self._lock:
            val = self._data.get(key)
            if val is not None:
                self._data.move_to_end(key)
            return val

    def put(self, key: Any, val: tuple[bytes, bytes, bytes, str]) -> tuple[bytes, bytes, bytes, str]:
        with self._lock:
            self._data[key] = val
            self._data.move_to_end(key)
            while len(self._data) > self._max:
                self._data.popitem(last=False)
            return val

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def delete_where(self, predicate: Callable[[Any], bool]) -> int:
        with self._lock:
            doomed = [k for k in self._data.keys() if predicate(k)]
            for k in doomed:
                self._data.pop(k, None)
            return len(doomed)


class SingleFlight:
    """Deduplicate concurrent expensive builds for identical keys (eliminates thundering herd)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._inflight: dict[Any, tuple[threading.Event, list[Any]]] = {}

    def do(self, key: Any, fn: Callable[[], Any]) -> Any:
        with self._lock:
            hit = self._inflight.get(key)
            if hit is None:
                ev = threading.Event()
                box: list[Any] = []
                self._inflight[key] = (ev, box)
                leader = True
            else:
                ev, box = hit
                leader = False
        if not leader:
            ev.wait()
            if len(box) == 2 and box[0] == "err":
                raise box[1]
            return box[1] if len(box) == 2 else fn()
        try:
            res = fn()
            box.extend(["ok", res])
            return res
        except BaseException as exc:
            box.extend(["err", exc])
            raise
        finally:
            with self._lock:
                self._inflight.pop(key, None)
            ev.set()


class JsonFileCache:
    """Thread-safe mtime+size keyed in-memory JSON cache (zero disk read & zero json.loads on hits)."""

    def __init__(self, max_files: int = 32) -> None:
        self._lock = threading.Lock()
        self._max = max(4, int(max_files))
        self._entries: OrderedDict[str, tuple[int, int, Any]] = OrderedDict()

    def get(self, path: Path, default_factory: Callable[[], Any]) -> tuple[Any, tuple[int, int]]:
        key = str(path)
        try:
            st = path.stat()
        except OSError:
            with self._lock:
                self._entries.pop(key, None)
            return default_factory(), (0, 0)
        sig = (st.st_mtime_ns, st.st_size)
        with self._lock:
            hit = self._entries.get(key)
            if hit is not None and hit[0] == sig[0] and hit[1] == sig[1]:
                self._entries.move_to_end(key)
                return hit[2], sig
        try:
            raw = path.read_bytes()
            obj = fast_loads(raw)
        except Exception:
            return default_factory(), (0, 0)
        with self._lock:
            self._entries[key] = (sig[0], sig[1], obj)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max:
                self._entries.popitem(last=False)
        return obj, sig

    def put_after_write(self, path: Path, obj: Any) -> tuple[int, int]:
        key = str(path)
        try:
            st = path.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            sig = (0, 0)
        with self._lock:
            if sig != (0, 0):
                self._entries[key] = (sig[0], sig[1], obj)
                self._entries.move_to_end(key)
                while len(self._entries) > self._max:
                    self._entries.popitem(last=False)
            else:
                self._entries.pop(key, None)
        return sig

    def invalidate(self, path: Path) -> None:
        with self._lock:
            self._entries.pop(str(path), None)


class DebouncedJsonWriter:
    """Coalesce high-frequency cache file writes onto a background timer thread (never stalls HTTP threads)."""

    def __init__(self, delay_sec: float = 0.6) -> None:
        self._delay = max(0.05, float(delay_sec))
        self._lock = threading.Lock()
        self._pending: dict[str, tuple[Path, bytes]] = {}
        self._timer: threading.Timer | None = None

    def schedule(self, path: Path, payload_bytes: bytes) -> None:
        with self._lock:
            self._pending[str(path)] = (path, payload_bytes)
            if self._timer is None:
                t = threading.Timer(self._delay, self._flush)
                t.daemon = True
                self._timer = t
                t.start()

    def flush_now(self) -> None:
        with self._lock:
            t = self._timer
            self._timer = None
        if t is not None:
            t.cancel()
        self._flush()

    def _flush(self) -> None:
        with self._lock:
            batch = list(self._pending.values())
            self._pending.clear()
            self._timer = None
        for path, data in batch:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(path.suffix + ".tmp")
                tmp.write_bytes(data)
                os.replace(tmp, path)
            except Exception:
                pass


_GZIP_FILE_LOCK = threading.Lock()
_GZIP_FILE_CACHE: dict[tuple[str, int, int], bytes] = {}
_RANGE_RE = re.compile(r"^(\d*)-(\d*)$")


def safe_resolve(base: Path, rel: str) -> Path | None:
    clean = unquote(rel).lstrip("/")
    if not clean or "\\" in clean or ".." in Path(clean).parts:
        return None
    base_real = base.resolve()
    target = (base_real / clean).resolve()
    try:
        target.relative_to(base_real)
    except ValueError:
        return None
    return target if target.is_file() else None


def cached_gzip_file(path: Path, st: os.stat_result) -> bytes:
    if st.st_size > 2_097_152:
        return gzip.compress(path.read_bytes(), compresslevel=6)
    key = (str(path), st.st_mtime_ns, st.st_size)
    with _GZIP_FILE_LOCK:
        hit = _GZIP_FILE_CACHE.get(key)
        if hit is not None:
            return hit
    comp = gzip.compress(path.read_bytes(), compresslevel=6)
    with _GZIP_FILE_LOCK:
        if len(_GZIP_FILE_CACHE) > 64:
            _GZIP_FILE_CACHE.clear()
        _GZIP_FILE_CACHE[key] = comp
    return comp


def serve_static_file(handler, path: Path, cache_control: str = "private, no-cache", head_only: bool = False) -> None:
    """Serve static file with ETag 304, fresh .br/.gz sidecars, cached gzip, Range 206, and os.sendfile zero-copy."""
    st = path.stat()
    size = st.st_size
    etag = f'W/"{st.st_mtime_ns:x}-{size:x}"'
    range_header = handler.headers.get("Range")
    if not range_header and etag_matches(handler, etag):
        send_304(handler, etag, cache_control)
        return

    ctype, _ = mimetypes.guess_type(str(path))
    if not ctype:
        ctype = "application/octet-stream"
    if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
        ctype += "; charset=utf-8"

    if not range_header:
        sc = find_fresh_sidecar(path, st, handler.headers.get("Accept-Encoding", ""))
        if sc is not None:
            sc_path, enc, sst = sc
            handler.send_response(HTTPStatus.OK)
            handler.send_header("Content-Type", ctype)
            handler.send_header("Content-Encoding", enc)
            handler.send_header("Vary", "Accept-Encoding")
            handler.send_header("ETag", etag)
            handler.send_header("Cache-Control", cache_control)
            handler.send_header("Content-Length", str(sst.st_size))
            handler.end_headers()
            if not head_only:
                send_file_zero_copy(handler, sc_path, 0, sst.st_size)
            return

    suf = path.suffix.lower()
    if (
        not range_header
        and size > 4096
        and suf in (".html", ".json", ".js", ".css", ".svg", ".canvas")
        and handler.client_wants_gzip(brotli_handled=(suf != ".canvas"))
    ):
        payload = cached_gzip_file(path, st)
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Encoding", "gzip")
        handler.send_header("Vary", "Accept-Encoding")
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", cache_control)
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        if not head_only:
            handler.wfile.write(payload)
        return

    start, end = 0, size - 1
    status = HTTPStatus.OK
    if range_header and range_header.startswith("bytes=") and size > 0:
        spec = range_header[6:].split(",")[0].strip()
        m = _RANGE_RE.match(spec)
        if m:
            s_str, e_str = m.groups()
            if s_str and e_str:
                start, end = int(s_str), min(int(e_str), size - 1)
            elif s_str:
                start, end = int(s_str), size - 1
            elif e_str:
                start, end = max(0, size - int(e_str)), size - 1
            if start >= size or start > end:
                handler.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                handler.send_header("Content-Range", f"bytes */{size}")
                handler.send_header("Content-Length", "0")
                handler.end_headers()
                return
            status = HTTPStatus.PARTIAL_CONTENT

    length = max(0, end - start + 1) if size > 0 else 0
    handler.send_response(status)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("ETag", etag)
    handler.send_header("Cache-Control", cache_control)
    if status == HTTPStatus.PARTIAL_CONTENT:
        handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    handler.send_header("Content-Length", str(length))
    handler.end_headers()
    if head_only or length == 0:
        return
    send_file_zero_copy(handler, path, start, length)


SHARED_JSON_CACHE = JsonFileCache(max_files=48)
SHARED_DEBOUNCED_WRITER = DebouncedJsonWriter(delay_sec=0.5)
atexit.register(SHARED_DEBOUNCED_WRITER.flush_now)


class PooledHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer backed by a bounded ThreadPoolExecutor (avoids per-request thread spawn & storms)."""

    request_queue_size = 256
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address, RequestHandlerClass, bind_and_activate: bool = True, max_workers: int | None = None):
        workers = max_workers or int(os.environ.get("BOX_WORKERS", "48"))
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=max(8, workers), thread_name_prefix="box-http")
        super().__init__(server_address, RequestHandlerClass, bind_and_activate=bind_and_activate)

    def process_request(self, request, client_address) -> None:
        try:
            self._pool.submit(self.process_request_thread, request, client_address)
        except RuntimeError:
            self.close_request(request)

    def server_close(self) -> None:
        try:
            super().server_close()
        finally:
            self._pool.shutdown(wait=False, cancel_futures=True)
