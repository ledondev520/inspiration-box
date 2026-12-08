"""Zero-build in-memory CSS/JS bundler (gzip + brotli), ETag/304, and Service Worker versioning for surprise-box."""

from __future__ import annotations

import hashlib
import re
import threading
import time
from http import HTTPStatus
from pathlib import Path
from urllib.parse import quote

import fast_cache

CSS_CORE_FILES = ("styles.css",)
CSS_EXTRA_FILES = ("components.css", "player.css", "triage.css", "gpu-lab.css", "spark.css", "radar.css")
CSS_BUNDLE_FILES = CSS_CORE_FILES + CSS_EXTRA_FILES

JS_CORE_FILES = ("cache-store.js", "prefetch.js", "charts.js", "player.js", "detail-helpers.js", "offline-detail.js", "app.js")
JS_EXTRA_FILES = (
    "canvas-viewer.js", "study.js", "triage.js", "gpu-lab.js",
    "slides.js", "spark.js", "radar.js", "ai-assist.js", "share-poster.js",
)
JS_BUNDLE_FILES = JS_CORE_FILES + JS_EXTRA_FILES

_BUNDLE_MAP = {
    "css": CSS_CORE_FILES,
    "css-extra": CSS_EXTRA_FILES,
    "js": JS_CORE_FILES,
    "js-extra": JS_EXTRA_FILES,
}

_LOCK = threading.Lock()
# kind -> (checked_mono, sig, raw, gz, br, ver)
_BUNDLE_CACHE: dict[str, tuple[float, tuple[tuple[str, int, int], ...], bytes, bytes, bytes, str]] = {}
# (checked_mono, key, raw, gz, br, etag, css_ver, js_ver)
_INDEX_CACHE: tuple[float, tuple[str, ...], bytes, bytes, bytes, str, str, str] | None = None
# (checked_mono, key, raw, gz, br, etag)
_SW_CACHE: tuple[float, tuple[str, ...], bytes, bytes, bytes, str] | None = None

_CSS_CMT_RE = re.compile(r"/\*[\s\S]*?\*/")
_CSS_WS_RE = re.compile(r"\s+")
_CSS_BRK_RE = re.compile(r"\s*([{};,])\s*")
_CSS_COL_RE = re.compile(r":\s+")

_CSS_BLOCK_RE = re.compile(
    r'<link rel="stylesheet" href="styles\.css">\s*'
    r'<link rel="stylesheet" href="components\.css">\s*'
    r'<link rel="stylesheet" href="triage\.css">\s*'
    r'<link rel="stylesheet" href="gpu-lab\.css">\s*'
    r'<link rel="stylesheet" href="player\.css">\s*'
    r'<link rel="stylesheet" href="spark\.css">'
    r'(?:\s*<link rel="stylesheet" href="radar\.css">)?',
    re.MULTILINE,
)

_JS_BLOCK_RE = re.compile(
    r'(?:<script src="cache-store\.js"></script>\s*)?'
    r'(?:<script src="prefetch\.js"></script>\s*)?'
    r'<script src="charts\.js"></script>\s*'
    r'<script src="canvas-viewer\.js"></script>\s*'
    r'<script src="study\.js"></script>\s*'
    r'<script src="triage\.js"></script>\s*'
    r'<script src="gpu-lab\.js"></script>\s*'
    r'<script src="player\.js"></script>\s*'
    r'<script src="slides\.js"></script>\s*'
    r'<script src="detail-helpers\.js"></script>\s*'
    r'<script src="spark\.js"></script>\s*'
    r'(?:<script src="radar\.js"></script>\s*)?'
    r'<script src="ai-assist\.js"></script>\s*'
    r'(?:<script src="(?:share-poster|offline-detail)\.js"></script>\s*){0,2}'
    r'<script src="app\.js"></script>',
    re.MULTILINE,
)


def _sig_files(web_dir: Path, names: tuple[str, ...]) -> tuple[tuple[str, int, int], ...]:
    out = []
    for n in names:
        p = web_dir / n
        try:
            st = p.stat()
            out.append((n, st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((n, 0, 0))
    return tuple(out)


def _minify_css(text: str) -> str:
    s = _CSS_CMT_RE.sub("", text)
    s = _CSS_WS_RE.sub(" ", s)
    s = _CSS_BRK_RE.sub(r"\1", s)
    s = _CSS_COL_RE.sub(":", s)
    return s.replace(";}", "}").strip()


def _minify_js(text: str) -> str:
    """Conservative line-preserving JS minifier (strips full-line comments, leading indent & blank lines)."""
    out: list[str] = []
    in_block = False
    for raw_line in text.splitlines():
        s = raw_line.strip()
        if not s:
            continue
        if in_block:
            end_idx = s.find("*/")
            if end_idx >= 0:
                in_block = False
                rem = s[end_idx + 2 :].strip()
                if rem and not rem.startswith("//"):
                    out.append(rem)
            continue
        if s.startswith("//"):
            continue
        if s.startswith("/*"):
            end_idx = s.find("*/", 2)
            if end_idx >= 0:
                rem = s[end_idx + 2 :].strip()
                if rem and not rem.startswith("//"):
                    out.append(rem)
            else:
                in_block = True
            continue
        out.append(s)
    return "\n".join(out)


def get_bundle_full(web_dir: Path, kind: str) -> tuple[bytes, bytes, bytes, str]:
    """Return (raw_bytes, gzip_bytes, br_bytes, short_version_hash) with thread-safe TTL + mtime cache."""
    now = time.monotonic()
    ttl = fast_cache.web_stat_ttl()
    cache_key = f"{web_dir}:{kind}"
    with _LOCK:
        hit = _BUNDLE_CACHE.get(cache_key)
        if hit and ttl > 0 and (now - hit[0]) < ttl:
            return hit[2], hit[3], hit[4], hit[5]

    files = _BUNDLE_MAP.get(kind, JS_CORE_FILES)
    sig = _sig_files(web_dir, files)
    with _LOCK:
        hit = _BUNDLE_CACHE.get(cache_key)
        if hit and hit[1] == sig:
            _BUNDLE_CACHE[cache_key] = (now, hit[1], hit[2], hit[3], hit[4], hit[5])
            return hit[2], hit[3], hit[4], hit[5]

    is_css = kind.startswith("css")
    parts: list[bytes] = []
    for name in files:
        p = web_dir / name
        if p.is_file():
            parts.append(f"/* === {name} === */\n".encode("utf-8"))
            src = p.read_text(encoding="utf-8")
            mini = _minify_css(src) if is_css else _minify_js(src)
            parts.append(mini.encode("utf-8"))
            parts.append(b"\n")
    raw = b"".join(parts)
    raw, gz, br = fast_cache.compress_variants(raw, min_size=256, gz_level=6, br_quality=5)
    ver = hashlib.sha1(raw).hexdigest()[:12]
    with _LOCK:
        _BUNDLE_CACHE[cache_key] = (now, sig, raw, gz, br, ver)
    return raw, gz, br, ver


def get_bundle(web_dir: Path, kind: str) -> tuple[bytes, bytes, str]:
    """Backward-compatible 3-tuple wrapper returning (raw_bytes, gzip_bytes, short_version_hash)."""
    raw, gz, _, ver = get_bundle_full(web_dir, kind)
    return raw, (gz or raw), ver


def render_bundled_index_full(web_dir: Path) -> tuple[bytes, bytes, bytes, str, str, str]:
    """Rewrite index.html into core render-blocking bundle.css/bundle.js + async/lazy bundle-extra.*."""
    global _INDEX_CACHE
    now = time.monotonic()
    ttl = fast_cache.web_stat_ttl()
    with _LOCK:
        hit = _INDEX_CACHE
        if hit and hit[1][0] == str(web_dir) and ttl > 0 and (now - hit[0]) < ttl:
            return hit[2], hit[3], hit[4], hit[5], hit[6], hit[7]

    idx_path = web_dir / "index.html"
    idx_st = idx_path.stat()
    _, _, _, css_ver = get_bundle_full(web_dir, "css")
    _, _, _, css_extra_ver = get_bundle_full(web_dir, "css-extra")
    _, _, _, js_ver = get_bundle_full(web_dir, "js")
    _, _, _, js_extra_ver = get_bundle_full(web_dir, "js-extra")
    key = (str(web_dir), str(idx_st.st_mtime_ns), str(idx_st.st_size), css_ver, css_extra_ver, js_ver, js_extra_ver)
    with _LOCK:
        hit = _INDEX_CACHE
        if hit and hit[1] == key:
            _INDEX_CACHE = (now, key, hit[2], hit[3], hit[4], hit[5], hit[6], hit[7])
            return hit[2], hit[3], hit[4], hit[5], hit[6], hit[7]

    html = idx_path.read_text(encoding="utf-8")
    html = _CSS_BLOCK_RE.sub(
        f'<link rel="stylesheet" href="bundle.css?v={css_ver}">\n'
        f'  <link rel="stylesheet" href="bundle-extra.css?v={css_extra_ver}" media="print" onload="this.media=\'all\'" id="sbox-extra-css">\n'
        f'  <noscript><link rel="stylesheet" href="bundle-extra.css?v={css_extra_ver}"></noscript>\n'
        f'  <link rel="preload" as="script" href="bundle.js?v={js_ver}">',
        html,
        count=1,
    )
    html = _JS_BLOCK_RE.sub(
        f'<script src="bundle.js?v={js_ver}" data-extra-js="bundle-extra.js?v={js_extra_ver}" defer></script>',
        html,
        count=1,
    )
    raw = html.encode("utf-8")
    raw, gz, br = fast_cache.compress_variants(raw, min_size=256, gz_level=6, br_quality=5)
    etag = f'W/"idx-{hashlib.sha1(raw).hexdigest()[:12]}"'
    with _LOCK:
        _INDEX_CACHE = (now, key, raw, gz, br, etag, css_ver, js_ver)
    return raw, gz, br, etag, css_ver, js_ver


def render_bundled_index(web_dir: Path) -> tuple[bytes, bytes, str, str, str]:
    """Backward-compatible 5-tuple wrapper returning (raw, gz, etag, css_ver, js_ver)."""
    raw, gz, _, etag, css_ver, js_ver = render_bundled_index_full(web_dir)
    return raw, (gz or raw), etag, css_ver, js_ver


def render_sw_full(web_dir: Path) -> tuple[bytes, bytes, bytes, str] | None:
    global _SW_CACHE
    now = time.monotonic()
    ttl = fast_cache.web_stat_ttl()
    with _LOCK:
        hit = _SW_CACHE
        if hit and hit[1][0] == str(web_dir) and ttl > 0 and (now - hit[0]) < ttl:
            return hit[2], hit[3], hit[4], hit[5]

    sw_path = web_dir / "sw.js"
    if not sw_path.is_file():
        return None
    st = sw_path.stat()
    _, _, _, idx_etag, css_ver, js_ver = render_bundled_index_full(web_dir)
    _, _, _, css_extra_ver = get_bundle_full(web_dir, "css-extra")
    _, _, _, js_extra_ver = get_bundle_full(web_dir, "js-extra")
    key = (str(web_dir), str(st.st_mtime_ns), str(st.st_size), idx_etag, css_ver, css_extra_ver, js_ver, js_extra_ver)
    with _LOCK:
        hit = _SW_CACHE
        if hit and hit[1] == key:
            _SW_CACHE = (now, key, hit[2], hit[3], hit[4], hit[5])
            return hit[2], hit[3], hit[4], hit[5]

    ver = hashlib.sha1("|".join(key[1:]).encode("utf-8")).hexdigest()[:10]
    text = (
        sw_path.read_text(encoding="utf-8")
        .replace("__SHELL_VER__", ver)
        .replace("__CSS_VER__", css_ver)
        .replace("__CSS_EXTRA_VER__", css_extra_ver)
        .replace("__JS_VER__", js_ver)
        .replace("__JS_EXTRA_VER__", js_extra_ver)
    )
    raw = text.encode("utf-8")
    raw, gz, br = fast_cache.compress_variants(raw, min_size=256, gz_level=6, br_quality=5)
    etag = f'W/"sw-{ver}"'
    with _LOCK:
        _SW_CACHE = (now, key, raw, gz, br, etag)
    return raw, gz, br, etag


def render_sw(web_dir: Path) -> tuple[bytes, str] | None:
    built = render_sw_full(web_dir)
    return (built[0], built[3]) if built else None


def prewarm_bundles(web_dir: Path) -> None:
    try:
        render_bundled_index_full(web_dir)
        render_sw_full(web_dir)
    except Exception:
        pass


_BUNDLE_ROUTE_KINDS = {
    "/bundle.css": "css",
    "/bundle-extra.css": "css-extra",
    "/bundle.js": "js",
    "/bundle-extra.js": "js-extra",
}


def handle_get(handler, path: str, qs: dict, head_only: bool, web_dir: Path, hero_cover: str = "", hero_cover_fn=None) -> bool:
    """Serve /bundle*.css, /bundle*.js, /sw.js, and bundled /index.html. Return True if handled."""
    if path in _BUNDLE_ROUTE_KINDS:
        kind = _BUNDLE_ROUTE_KINDS[path]
        raw, gz, br, ver = get_bundle_full(web_dir, kind)
        etag = f'W/"{kind}-{ver}"'
        has_ver = bool(qs.get("v"))
        cache = "public, max-age=31536000, immutable" if has_ver else "no-cache"
        ctype = "text/css; charset=utf-8" if kind.startswith("css") else "application/javascript; charset=utf-8"
        fast_cache.send_encoded_bytes(
            handler, HTTPStatus.OK, ctype, raw, gz, br,
            etag=etag, cache_control=cache, head_only=head_only,
        )
        return True

    if path == "/sw.js":
        built = render_sw_full(web_dir)
        if not built:
            return False
        raw, gz, br, etag = built
        fast_cache.send_encoded_bytes(
            handler, HTTPStatus.OK, "application/javascript; charset=utf-8", raw, gz, br,
            etag=etag, cache_control="no-cache",
            extra_headers={"Service-Worker-Allowed": "/"},
            head_only=head_only,
        )
        return True

    if path in ("", "/", "/index.html"):
        raw, gz, br, etag, css_ver, js_ver = render_bundled_index_full(web_dir)
        if fast_cache.etag_matches(handler, etag):
            fast_cache.send_304(handler, etag, "no-cache", vary_encoding=True)
            return True
        cov = hero_cover or (hero_cover_fn() if callable(hero_cover_fn) else "")
        links = [
            f"<bundle.css?v={css_ver}>; rel=preload; as=style",
            f"<bundle.js?v={js_ver}>; rel=preload; as=script",
        ]
        if cov:
            cov_url = "/".join(quote(seg, safe="") for seg in cov.strip("/").split("/") if seg)
            links.append(f"<media/{cov_url}>; rel=preload; as=image; fetchpriority=high")
        fast_cache.send_encoded_bytes(
            handler, HTTPStatus.OK, "text/html; charset=utf-8", raw, gz, br,
            etag=etag, cache_control="no-cache",
            extra_headers={"Link": ", ".join(links)},
            head_only=head_only,
        )
        return True

    return False
