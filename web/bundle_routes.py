"""Zero-build in-memory CSS/JS bundler and Service Worker versioning for surprise-box."""

from __future__ import annotations

import gzip
import hashlib
import re
from http import HTTPStatus
from pathlib import Path
from urllib.parse import quote

CSS_CORE_FILES = ("styles.css", "components.css", "player.css")
CSS_EXTRA_FILES = ("triage.css", "gpu-lab.css", "spark.css", "radar.css")
CSS_BUNDLE_FILES = CSS_CORE_FILES + CSS_EXTRA_FILES

JS_CORE_FILES = ("charts.js", "player.js", "detail-helpers.js", "app.js")
JS_EXTRA_FILES = (
    "canvas-viewer.js", "study.js", "triage.js", "gpu-lab.js",
    "slides.js", "spark.js", "radar.js", "ai-assist.js",
    "share-poster.js", "offline-detail.js",
)
JS_BUNDLE_FILES = JS_CORE_FILES + JS_EXTRA_FILES

_BUNDLE_MAP = {
    "css": CSS_CORE_FILES,
    "css-extra": CSS_EXTRA_FILES,
    "js": JS_CORE_FILES,
    "js-extra": JS_EXTRA_FILES,
}

_BUNDLE_CACHE: dict[str, tuple[tuple[tuple[str, int, int], ...], bytes, bytes, str]] = {}
_INDEX_CACHE: tuple[tuple[str, ...], bytes, bytes, str, str, str] | None = None
_SW_CACHE: tuple[tuple[str, ...], bytes, str] | None = None


def _sig_files(web_dir: Path, names: tuple[str, ...]) -> tuple[tuple[str, int, int], ...]:
    out = []
    for n in names:
        p = web_dir / n
        if p.is_file():
            st = p.stat()
            out.append((n, st.st_mtime_ns, st.st_size))
        else:
            out.append((n, 0, 0))
    return tuple(out)


_CSS_CMT_RE = re.compile(r"/\*[\s\S]*?\*/")
_CSS_WS_RE = re.compile(r"\s+")
_CSS_BRK_RE = re.compile(r"\s*([{};,])\s*")
_CSS_COL_RE = re.compile(r":\s+")


def _minify_css(text: str) -> str:
    s = _CSS_CMT_RE.sub("", text)
    s = _CSS_WS_RE.sub(" ", s)
    s = _CSS_BRK_RE.sub(r"\1", s)
    s = _CSS_COL_RE.sub(":", s)
    return s.replace(";}", "}").strip()


def _minify_js(text: str) -> str:
    """Conservative line-preserving JS minifier (strips full-line comments, leading indent & blank lines; never touches regexes or template literals)."""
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


def get_bundle(web_dir: Path, kind: str) -> tuple[bytes, bytes, str]:
    """Return (raw_bytes, gzip_bytes, short_version_hash) for 'css', 'css-extra', 'js', or 'js-extra'."""
    files = _BUNDLE_MAP.get(kind, JS_CORE_FILES)
    sig = _sig_files(web_dir, files)
    hit = _BUNDLE_CACHE.get(kind)
    if hit and hit[0] == sig:
        return hit[1], hit[2], hit[3]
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
    gz = gzip.compress(raw, compresslevel=6)
    ver = hashlib.sha1(raw).hexdigest()[:12]
    _BUNDLE_CACHE[kind] = (sig, raw, gz, ver)
    return raw, gz, ver


def render_bundled_index(web_dir: Path) -> tuple[bytes, bytes, str, str, str]:
    """Rewrite index.html into core render-blocking bundle.css/bundle.js + async/lazy bundle-extra.*."""
    global _INDEX_CACHE
    idx_path = web_dir / "index.html"
    idx_st = idx_path.stat()
    _, _, css_ver = get_bundle(web_dir, "css")
    _, _, css_extra_ver = get_bundle(web_dir, "css-extra")
    _, _, js_ver = get_bundle(web_dir, "js")
    _, _, js_extra_ver = get_bundle(web_dir, "js-extra")
    key = (str(idx_st.st_mtime_ns), str(idx_st.st_size), css_ver, css_extra_ver, js_ver, js_extra_ver)
    if _INDEX_CACHE and _INDEX_CACHE[0] == key:
        return _INDEX_CACHE[1], _INDEX_CACHE[2], _INDEX_CACHE[3], _INDEX_CACHE[4], _INDEX_CACHE[5]

    html = idx_path.read_text(encoding="utf-8")
    css_block_re = re.compile(
        r'<link rel="stylesheet" href="styles\.css">\s*'
        r'<link rel="stylesheet" href="components\.css">\s*'
        r'<link rel="stylesheet" href="triage\.css">\s*'
        r'<link rel="stylesheet" href="gpu-lab\.css">\s*'
        r'<link rel="stylesheet" href="player\.css">\s*'
        r'<link rel="stylesheet" href="spark\.css">'
        r'(?:\s*<link rel="stylesheet" href="radar\.css">)?',
        re.MULTILINE,
    )
    html = css_block_re.sub(
        f'<link rel="stylesheet" href="bundle.css?v={css_ver}">\n'
        f'  <link rel="stylesheet" href="bundle-extra.css?v={css_extra_ver}" media="print" onload="this.media=\'all\'" id="sbox-extra-css">\n'
        f'  <noscript><link rel="stylesheet" href="bundle-extra.css?v={css_extra_ver}"></noscript>\n'
        f'  <link rel="preload" as="script" href="bundle.js?v={js_ver}">',
        html,
        count=1,
    )

    js_block_re = re.compile(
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
    html = js_block_re.sub(
        f'<script src="bundle.js?v={js_ver}" data-extra-js="bundle-extra.js?v={js_extra_ver}" defer></script>',
        html,
        count=1,
    )

    raw = html.encode("utf-8")
    gz = gzip.compress(raw, compresslevel=6)
    etag = f'W/"idx-{hashlib.sha1(raw).hexdigest()[:12]}"'
    _INDEX_CACHE = (key, raw, gz, etag, css_ver, js_ver)
    return raw, gz, etag, css_ver, js_ver


def render_sw(web_dir: Path) -> tuple[bytes, str] | None:
    global _SW_CACHE
    sw_path = web_dir / "sw.js"
    if not sw_path.is_file():
        return None
    st = sw_path.stat()
    _, _, idx_etag, css_ver, js_ver = render_bundled_index(web_dir)
    _, _, css_extra_ver = get_bundle(web_dir, "css-extra")
    _, _, js_extra_ver = get_bundle(web_dir, "js-extra")
    key = (str(st.st_mtime_ns), str(st.st_size), idx_etag, css_ver, css_extra_ver, js_ver, js_extra_ver)
    if _SW_CACHE and _SW_CACHE[0] == key:
        return _SW_CACHE[1], _SW_CACHE[2]
    ver = hashlib.sha1("|".join(key).encode("utf-8")).hexdigest()[:10]
    text = (
        sw_path.read_text(encoding="utf-8")
        .replace("__SHELL_VER__", ver)
        .replace("__CSS_VER__", css_ver)
        .replace("__CSS_EXTRA_VER__", css_extra_ver)
        .replace("__JS_VER__", js_ver)
        .replace("__JS_EXTRA_VER__", js_extra_ver)
    )
    raw = text.encode("utf-8")
    etag = f'W/"sw-{ver}"'
    _SW_CACHE = (key, raw, etag)
    return raw, etag


_BUNDLE_ROUTE_KINDS = {
    "/bundle.css": "css",
    "/bundle-extra.css": "css-extra",
    "/bundle.js": "js",
    "/bundle-extra.js": "js-extra",
}


def handle_get(handler, path: str, qs: dict, head_only: bool, web_dir: Path, hero_cover: str = "") -> bool:
    """Serve /bundle*.css, /bundle*.js, /sw.js, and bundled /index.html. Return True if handled."""
    if path in _BUNDLE_ROUTE_KINDS:
        kind = _BUNDLE_ROUTE_KINDS[path]
        raw, gz, ver = get_bundle(web_dir, kind)
        etag = f'W/"{kind}-{ver}"'
        has_ver = bool(qs.get("v"))
        cache = "public, max-age=31536000, immutable" if has_ver else "no-cache"
        if handler._etag_matches(etag):
            handler.send_response(HTTPStatus.NOT_MODIFIED)
            handler.send_header("ETag", etag)
            handler.send_header("Cache-Control", cache)
            handler.end_headers()
            return True
        want_gz = handler.client_wants_gzip(brotli_handled=True) if hasattr(handler, "client_wants_gzip") else ("gzip" in handler.headers.get("Accept-Encoding", "").lower())
        body = gz if want_gz else raw
        ctype = "text/css; charset=utf-8" if kind.startswith("css") else "application/javascript; charset=utf-8"
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", ctype)
        if want_gz:
            handler.send_header("Content-Encoding", "gzip")
            handler.send_header("Vary", "Accept-Encoding")
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", cache)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        if not head_only:
            handler.wfile.write(body)
        return True

    if path == "/sw.js":
        built = render_sw(web_dir)
        if not built:
            return False
        raw, etag = built
        if handler._etag_matches(etag):
            handler.send_response(HTTPStatus.NOT_MODIFIED)
            handler.send_header("ETag", etag)
            handler.send_header("Cache-Control", "no-cache")
            handler.end_headers()
            return True
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", "application/javascript; charset=utf-8")
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", "no-cache")
        handler.send_header("Service-Worker-Allowed", "/box/")
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        if not head_only:
            handler.wfile.write(raw)
        return True

    if path in ("", "/", "/index.html"):
        raw, gz, etag, css_ver, js_ver = render_bundled_index(web_dir)
        if handler._etag_matches(etag):
            handler.send_response(HTTPStatus.NOT_MODIFIED)
            handler.send_header("ETag", etag)
            handler.send_header("Cache-Control", "no-cache")
            handler.end_headers()
            return True
        want_gz = handler.client_wants_gzip(brotli_handled=True) if hasattr(handler, "client_wants_gzip") else ("gzip" in handler.headers.get("Accept-Encoding", "").lower())
        body = gz if want_gz else raw
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        if want_gz:
            handler.send_header("Content-Encoding", "gzip")
            handler.send_header("Vary", "Accept-Encoding")
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", "no-cache")
        links = [
            f"<bundle.css?v={css_ver}>; rel=preload; as=style",
            f"<bundle.js?v={js_ver}>; rel=preload; as=script",
        ]
        if hero_cover:
            links.append(f"<media/{quote(hero_cover)}>; rel=preload; as=image; fetchpriority=high")
        handler.send_header("Link", ", ".join(links))
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        if not head_only:
            handler.wfile.write(body)
        return True

    return False
