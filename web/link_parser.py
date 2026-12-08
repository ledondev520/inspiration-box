"""Bounded, SSRF-safe link parser for Inspiration Box (WeChat articles, X/Twitter posts & Articles, generic web)."""

from __future__ import annotations

import gzip
import html as html_lib
import ipaddress
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path
from urllib.parse import urlparse

MAX_FETCH_BYTES = 1_800_000
MAX_DECODED_BYTES = 4_800_000
MAX_ARTICLE_CHARS = 120_000
FETCH_DEADLINE_SEC = 12.0
_SPARK_ID_RE = re.compile(r"^sp-[A-Za-z0-9_-]{4,64}$")
_CLIP_FM_RE = re.compile(r"^---\s*\n([\s\S]*?)\n---\s*\n?", re.MULTILINE)
_BROWSER_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
_URL_FIND_RE = re.compile(r"https?://[^\s<>\"'\]\u3000-\uffff]+", re.IGNORECASE)
_URL_TRAIL_STRIP = ".,);:!?，。！？；：）］】》」』\"'"
_X_STATUS_RE = re.compile(
    r"^https?://(?:(?:www|mobile)\.)?(?:x\.com|twitter\.com|fxtwitter\.com|vxtwitter\.com|fixupx\.com)/(?:(?:i/web)|([A-Za-z0-9_]{1,32}))/status/(\d+)",
    re.IGNORECASE,
)


def extract_url_and_note(text: str = "", explicit_url: str = "", explicit_note: str = "") -> tuple[str, str]:
    raw_u = (explicit_url or "").strip().rstrip(_URL_TRAIL_STRIP)
    raw_t = (text or "").strip()
    raw_n = (explicit_note or "").strip()
    if raw_u and _URL_FIND_RE.match(raw_u):
        clean_u = raw_u[:600]
        rest_t = raw_t.replace(explicit_url.strip(), "").replace(clean_u, "").strip(" -—:：|")
        note = " ".join(p for p in (raw_n, rest_t) if p and (p == raw_n or p not in raw_n)).strip()
        return clean_u, note[:300]
    m = _URL_FIND_RE.search(raw_t)
    if not m:
        return "", ""
    matched = m.group(0)
    clean_u = matched.rstrip(_URL_TRAIL_STRIP)[:600]
    rest_t = re.sub(r"\s+", " ", (raw_t[: m.start()] + " " + raw_t[m.end() :])).strip(" -—:：|")
    note = " ".join(p for p in (raw_n, rest_t) if p and (p == raw_n or p not in raw_n)).strip()
    return clean_u, note[:300]


def is_safe_public_url(raw_url: str) -> tuple[bool, str]:
    try:
        p = urlparse(raw_url.strip())
    except Exception:
        return False, "invalid_url"
    if p.scheme not in ("http", "https") or not p.hostname:
        return False, "only_http_https"
    host = p.hostname.lower().strip(".")
    if host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal")):
        return False, "blocked_host"
    try:
        infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except Exception:
        return False, "dns_failed"
    if not infos:
        return False, "dns_empty"
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False, "bad_ip"
        if not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
            return False, "private_ip_blocked"
    return True, ""


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        ok, err = is_safe_public_url(target)
        if not ok:
            raise urllib.error.URLError(f"redirect_blocked:{err}")
        return super().redirect_request(req, fp, code, msg, headers, target)


_SAFE_OPENER = urllib.request.build_opener(_SafeRedirectHandler())


def _read_bounded_http(
    url: str,
    headers: dict[str, str],
    max_wire_bytes: int = MAX_FETCH_BYTES,
    max_decoded_bytes: int = MAX_DECODED_BYTES,
    deadline: float | None = None,
) -> tuple[bytes, dict[str, str], str, str]:
    ok, err = is_safe_public_url(url)
    if not ok:
        return b"", {}, url, err
    dl = deadline if deadline is not None else (time.monotonic() + FETCH_DEADLINE_SEC)
    rem = dl - time.monotonic()
    if rem <= 0.4:
        return b"", {}, url, "fetch_timeout"
    req = urllib.request.Request(url, headers=headers)
    try:
        with _SAFE_OPENER.open(req, timeout=min(8.0, rem)) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            final_url = resp.geturl() or url
            ctype = hdrs.get("content-type", "").lower()
            if any(x in ctype for x in ("audio/", "video/", "application/pdf", "application/octet-stream")):
                return b"", hdrs, final_url, "heavy_media"
            chunks: list[bytes] = []
            got = 0
            while got < max_wire_bytes:
                if time.monotonic() >= dl:
                    if got == 0:
                        return b"", hdrs, final_url, "fetch_timeout"
                    break
                chunk = resp.read(min(65536, max_wire_bytes - got))
                if not chunk:
                    break
                chunks.append(chunk)
                got += len(chunk)
            raw = b"".join(chunks)
            enc = hdrs.get("content-encoding", "").lower()
            if "gzip" in enc:
                try:
                    raw = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw, max_decoded_bytes)
                except Exception:
                    try:
                        raw = gzip.decompress(raw)[:max_decoded_bytes]
                    except Exception:
                        pass
            elif "deflate" in enc:
                try:
                    raw = zlib.decompressobj(-zlib.MAX_WBITS).decompress(raw, max_decoded_bytes)
                except Exception:
                    try:
                        raw = zlib.decompress(raw)[:max_decoded_bytes]
                    except Exception:
                        pass
            else:
                raw = raw[:max_decoded_bytes]
            return raw, hdrs, final_url, ""
    except urllib.error.HTTPError as exc:
        return b"", {}, url, f"http_{exc.code}"
    except (socket.timeout, TimeoutError):
        return b"", {}, url, "fetch_timeout"
    except Exception as exc:
        if "redirect_blocked:" in str(exc):
            return b"", {}, url, "private_ip_blocked"
        return b"", {}, url, "fetch_failed"


def _decode_html_bytes(raw_bytes: bytes, content_type: str = "") -> str:
    m_ct = re.search(r"charset=([A-Za-z0-9_-]+)", content_type or "", re.IGNORECASE)
    enc = m_ct.group(1).strip().lower() if m_ct else ""
    if not enc:
        head = raw_bytes[:4096].decode("ascii", errors="ignore")
        m_meta = re.search(r'<meta[^>]+charset=["\']?\s*([A-Za-z0-9_-]+)', head, re.IGNORECASE)
        if m_meta:
            enc = m_meta.group(1).strip().lower()
    if enc in ("gb2312", "gbk"):
        enc = "gb18030"
    if enc:
        try:
            return raw_bytes.decode(enc, errors="ignore")
        except LookupError:
            pass
    return raw_bytes.decode("utf-8", errors="ignore")


def _meta_content(text: str, attr_name: str, attr_val: str) -> str:
    pat1 = re.compile(rf'<meta[^>]+{attr_name}=["\']{re.escape(attr_val)}["\'][^>]+content=["\']([^"\']{{1,600}})["\']', re.IGNORECASE)
    m = pat1.search(text)
    if not m:
        pat2 = re.compile(rf'<meta[^>]+content=["\']([^"\']{{1,600}})["\'][^>]+{attr_name}=["\']{re.escape(attr_val)}["\']', re.IGNORECASE)
        m = pat2.search(text)
    return html_lib.unescape(re.sub(r"\s+", " ", m.group(1)).strip()) if m else ""


def strip_html_to_text(fragment: str) -> str:
    cleaned = re.sub(r"<(script|style|noscript|svg|nav|footer|header|aside)[^>]*>[\s\S]*?</\1>", " ", fragment, flags=re.IGNORECASE)
    cleaned = re.sub(r"<(script|style)[^>]*>[\s\S]*$", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"</?(?:p|div|br|li|h[1-6]|tr|section|article|blockquote)[^>]*>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html_lib.unescape(cleaned)
    cleaned = re.sub(r"[ \t\r\f\v]+", " ", cleaned)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _extract_div_by_id(html_text: str, div_id: str) -> str:
    m = re.search(rf'<div\b[^>]*\bid=["\']{re.escape(div_id)}["\'][^>]*>', html_text, re.IGNORECASE)
    if not m:
        return ""
    start = m.end()
    depth = 1
    for tag in re.finditer(r"<(/?)div\b[^>]*>", html_text[start : start + 1_200_000], re.IGNORECASE):
        if tag.group(1) == "/":
            depth -= 1
            if depth == 0:
                return html_text[start : start + tag.start()]
        else:
            depth += 1
    return html_text[start : start + 300_000]


def extract_wechat_html(text: str, final_url: str) -> tuple[str, str, str]:
    low_url = (final_url or "").lower()
    has_js_content = 'id="js_content"' in text or "id='js_content'" in text
    if not has_js_content:
        if "wappoc_appmsgcaptcha" in low_url or "secitptpage/verify" in low_url or ("环境异常" in text and ("完成验证" in text or "去验证" in text)):
            return "", "", "wechat_verify_required"
        if any(k in text for k in ("该内容已被发布者删除", "此内容因违规无法查看", "此内容发送失败无法查看", "已被发布者删除")):
            return "", "", "article_unavailable"
    title = _meta_content(text, "property", "og:title") or _meta_content(text, "name", "twitter:title")
    if not title:
        m_mt = re.search(r"var\s+msg_title\s*=\s*(?:htmlDecode\()?\s*['\"]([^'\"]{1,300})['\"]", text)
        if m_mt:
            title = html_lib.unescape(m_mt.group(1).strip())
    if not title:
        m_h1 = re.search(r'<h1[^>]+id=["\']activity-name["\'][^>]*>([\s\S]{1,300}?)</h1>', text, re.IGNORECASE)
        if m_h1:
            title = strip_html_to_text(m_h1.group(1))
    author = _meta_content(text, "name", "author")
    if not author:
        m_nick = re.search(r'id=["\']js_name["\'][^>]*>([\s\S]{1,120}?)</a>', text, re.IGNORECASE)
        if m_nick:
            author = strip_html_to_text(m_nick.group(1))
    desc = _meta_content(text, "property", "og:description") or _meta_content(text, "name", "description")
    js_html = _extract_div_by_id(text, "js_content")
    body = strip_html_to_text(js_html) if js_html else ""
    if len(body) < 15:
        _, body = extract_html_readable(text, final_url)
    parts = [p for p in (f"公众号/作者：{author}" if author else "", desc if desc and desc not in body[:300] else "", body) if p]
    return (title or "微信文章")[:120], "\n".join(parts)[:MAX_ARTICLE_CHARS], ""


def extract_html_readable(raw_bytes: bytes | str, url: str, content_type: str = "") -> tuple[str, str]:
    text = raw_bytes if isinstance(raw_bytes, str) else _decode_html_bytes(raw_bytes, content_type)
    host = urlparse(url).netloc
    m_t = re.search(r"<title[^>]*>([\s\S]{1,300}?)</title>", text, re.IGNORECASE)
    raw_title = html_lib.unescape(re.sub(r"\s+", " ", m_t.group(1)).strip()) if m_t else ""
    og_title = _meta_content(text, "property", "og:title") or _meta_content(text, "name", "twitter:title")
    title = raw_title if (raw_title and raw_title.lower() not in (host.lower(), "x", "twitter")) else (og_title or raw_title or host)
    desc = _meta_content(text, "name", "description") or _meta_content(text, "property", "og:description")
    focus = ""
    for tag in ("article", "main"):
        m_f = re.search(rf"<{tag}\b[^>]*>([\s\S]+?)</{tag}>", text, re.IGNORECASE)
        if m_f:
            cand = strip_html_to_text(m_f.group(1))
            if len(cand) >= 160:
                focus = cand
                break
    cleaned = focus or strip_html_to_text(text)
    body = f"{desc}\n{cleaned}".strip() if (desc and desc not in cleaned[:300]) else cleaned
    return title[:120], body[:MAX_ARTICLE_CHARS]


def parse_fxtwitter_tweet(obj: dict, fallback_user: str = "i") -> tuple[str, str]:
    tw = obj.get("tweet") if isinstance(obj, dict) else None
    if not isinstance(tw, dict):
        return "", ""
    author_obj = tw.get("author") or {}
    author_name = str(author_obj.get("name") or author_obj.get("screen_name") or fallback_user).strip()
    screen = str(author_obj.get("screen_name") or "").strip()
    author_tag = f"{author_name} (@{screen})" if screen and screen.lower() != author_name.lower() else author_name
    art = tw.get("article") if isinstance(tw.get("article"), dict) else None
    parts: list[str] = []
    title = ""
    if art and (art.get("title") or art.get("content") or art.get("preview_text")):
        title = str(art.get("title") or "").strip()
        blocks = ((art.get("content") or {}).get("blocks") or []) if isinstance(art.get("content"), dict) else []
        art_lines = [str(b.get("text") or "").strip() for b in blocks if isinstance(b, dict) and str(b.get("text") or "").strip()]
        if art_lines:
            parts.append("\n".join(art_lines))
        elif art.get("preview_text"):
            parts.append(str(art.get("preview_text") or "").strip())
    tw_txt = str(tw.get("text") or "").strip()
    if tw_txt and not re.fullmatch(r"https?://\S+", tw_txt):
        parts.insert(0, tw_txt)
    quote = tw.get("quote") if isinstance(tw.get("quote"), dict) else None
    if quote and quote.get("text"):
        q_auth = ((quote.get("author") or {}).get("name") or "")
        parts.append(f"引用 {q_auth}：{str(quote.get('text') or '').strip()}")
    media = tw.get("media") if isinstance(tw.get("media"), dict) else {}
    alts = [str(p.get("altText") or "").strip() for p in (media.get("photos") or []) if isinstance(p, dict) and p.get("altText")]
    if alts:
        parts.append("配图说明：" + "；".join(alts[:3]))
    body = "\n".join(p for p in parts if p).strip()
    if not title:
        clean_first = re.sub(r"https?://\S+", "", body).strip()
        first_line = clean_first.splitlines()[0] if clean_first else ""
        title = f"{author_name}：{first_line[:48]}" if first_line else f"{author_name} 的 X 帖子"
    return (title[:120], f"作者：{author_tag}\n{body}"[:MAX_ARTICLE_CHARS]) if body else ("", "")


def parse_syndication_tweet(obj: dict, fallback_user: str = "i") -> tuple[str, str]:
    """Parse X/Twitter cdn.syndication.twimg.com JSON (Fastly CDN, independent of Cloudflare)."""
    if not isinstance(obj, dict) or obj.get("__typename") == "TweetTombstone":
        return "", ""
    user_obj = obj.get("user") if isinstance(obj.get("user"), dict) else {}
    author_name = str(user_obj.get("name") or user_obj.get("screen_name") or fallback_user).strip()
    screen = str(user_obj.get("screen_name") or "").strip()
    author_tag = f"{author_name} (@{screen})" if screen and screen.lower() != author_name.lower() else author_name
    parts: list[str] = []
    title = ""
    art = obj.get("article") if isinstance(obj.get("article"), dict) else None
    if art and (art.get("title") or art.get("content") or art.get("preview_text")):
        title = str(art.get("title") or "").strip()
        blocks = ((art.get("content") or {}).get("blocks") or []) if isinstance(art.get("content"), dict) else []
        art_lines = [str(b.get("text") or "").strip() for b in blocks if isinstance(b, dict) and str(b.get("text") or "").strip()]
        if art_lines:
            parts.append("\n".join(art_lines))
        elif art.get("preview_text"):
            parts.append(str(art.get("preview_text") or "").strip())
    note_obj = obj.get("note_tweet") if isinstance(obj.get("note_tweet"), dict) else {}
    note_res = ((note_obj.get("note_tweet_results") or {}).get("result") or {}) if isinstance(note_obj.get("note_tweet_results"), dict) else {}
    note_txt = str(note_res.get("text") or note_obj.get("text") or "").strip()
    raw_txt = str(obj.get("text") or "").strip()
    tw_txt = note_txt if len(note_txt) > len(raw_txt) else raw_txt
    if tw_txt and not re.fullmatch(r"https?://\S+", tw_txt):
        parts.insert(0, tw_txt)
    quote = obj.get("quoted_tweet") if isinstance(obj.get("quoted_tweet"), dict) else None
    if quote and quote.get("text"):
        q_u = quote.get("user") if isinstance(quote.get("user"), dict) else {}
        q_auth = str(q_u.get("name") or q_u.get("screen_name") or "").strip()
        parts.append(f"引用 {q_auth}：{str(quote.get('text') or '').strip()}")
    media_list = obj.get("mediaDetails") if isinstance(obj.get("mediaDetails"), list) else []
    alts = [str(m.get("ext_alt_text") or "").strip() for m in media_list if isinstance(m, dict) and m.get("ext_alt_text")]
    if alts:
        parts.append("配图说明：" + "；".join(alts[:3]))
    body = "\n".join(p for p in parts if p).strip()
    if not title:
        clean_first = re.sub(r"https?://\S+", "", body).strip()
        first_line = clean_first.splitlines()[0] if clean_first else ""
        title = f"{author_name}：{first_line[:48]}" if first_line else f"{author_name} 的 X 帖子"
    return (title[:120], f"作者：{author_tag}\n{body}"[:MAX_ARTICLE_CHARS]) if body else ("", "")


def _fetch_x_status(url: str, deadline: float) -> tuple[str, str, str]:
    m = _X_STATUS_RE.match(url.strip())
    if not m:
        return "", "", "not_x_status"
    user = m.group(1) or "i"
    tid = m.group(2)
    fx_url = f"https://api.fxtwitter.com/{user}/status/{tid}"
    raw, _, _, err = _read_bounded_http(
        fx_url,
        headers={"User-Agent": "surprise-box/1.0", "Accept": "application/json", "Accept-Encoding": "gzip, deflate"},
        max_wire_bytes=900_000,
        max_decoded_bytes=2_000_000,
        deadline=min(deadline, time.monotonic() + 4.5),
    )
    if not err and raw:
        try:
            title, body = parse_fxtwitter_tweet(json.loads(raw.decode("utf-8", errors="ignore")), fallback_user=user)
            if body:
                return title, body, ""
        except Exception:
            pass
    syn_url = f"https://cdn.syndication.twimg.com/tweet-result?{urllib.parse.urlencode({'id': tid, 'token': 'a'})}"
    raw_s, _, _, err_s = _read_bounded_http(
        syn_url,
        headers={"User-Agent": _BROWSER_UA, "Accept": "application/json", "Accept-Encoding": "gzip, deflate"},
        max_wire_bytes=500_000,
        max_decoded_bytes=1_000_000,
        deadline=min(deadline, time.monotonic() + 3.5),
    )
    if not err_s and raw_s:
        try:
            title, body = parse_syndication_tweet(json.loads(raw_s.decode("utf-8", errors="ignore")), fallback_user=user)
            if body:
                return title, body, ""
        except Exception:
            pass
    canon = f"https://x.com/{user}/status/{tid}"
    oembed_url = f"https://publish.twitter.com/oembed?{urllib.parse.urlencode({'url': canon, 'omit_script': '1'})}"
    raw_o, _, _, err_o = _read_bounded_http(
        oembed_url,
        headers={"User-Agent": _BROWSER_UA, "Accept": "application/json", "Accept-Encoding": "gzip, deflate"},
        max_wire_bytes=200_000,
        max_decoded_bytes=400_000,
        deadline=min(deadline, time.monotonic() + 3.0),
    )
    if not err_o and raw_o:
        try:
            obj = json.loads(raw_o.decode("utf-8", errors="ignore"))
            auth = str(obj.get("author_name") or user).strip()
            txt = strip_html_to_text(str(obj.get("html") or ""))
            if txt and len(txt) >= 12:
                return f"{auth}：{txt[:48]}"[:120], f"作者：{auth}\n{txt}"[:MAX_ARTICLE_CHARS], ""
        except Exception:
            pass
    return "", "", err or err_s or err_o or "x_fetch_failed"


def normalize_fetch_url(url: str) -> tuple[str, bool]:
    """Rewrite arxiv PDF links to abstract pages for instant readable digest; flag heavy media URLs."""
    m = re.match(r"^https?://arxiv\.org/pdf/([0-9]{4}\.[0-9]{4,5}(?:v\d+)?)(?:\.pdf)?$", url.strip(), re.IGNORECASE)
    if m:
        return f"https://arxiv.org/abs/{m.group(1)}", False
    low = urlparse(url).path.lower()
    return url.strip(), low.endswith((".mp3", ".m4a", ".wav", ".mp4", ".mov", ".webm", ".pdf"))


def fetch_public_text(url: str) -> tuple[str, str, bool, str]:
    fetch_url, is_heavy = normalize_fetch_url(url)
    ok, err = is_safe_public_url(fetch_url)
    if not ok:
        return "", "", is_heavy, err
    if is_heavy:
        name = Path(urlparse(fetch_url).path).name or urlparse(fetch_url).netloc
        return name[:100], "", True, ""

    deadline = time.monotonic() + FETCH_DEADLINE_SEC
    host = (urlparse(fetch_url).hostname or "").lower()

    if _X_STATUS_RE.match(fetch_url):
        xt, xb, xerr = _fetch_x_status(fetch_url, deadline)
        if not xerr and xb:
            return xt, xb, False, ""

    raw, hdrs, final_url, herr = _read_bounded_http(
        fetch_url,
        headers={
            "User-Agent": _BROWSER_UA,
            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
            "Accept-Encoding": "gzip, deflate",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
        deadline=deadline,
    )
    if herr == "heavy_media":
        name = Path(urlparse(final_url).path).name or urlparse(final_url).netloc
        return name[:100], "", True, ""
    if herr:
        return urlparse(fetch_url).netloc, "", False, herr

    text = _decode_html_bytes(raw, hdrs.get("content-type", ""))
    final_host = (urlparse(final_url).hostname or host).lower()
    if final_host == "mp.weixin.qq.com" or host == "mp.weixin.qq.com":
        wt, wb, werr = extract_wechat_html(text, final_url)
        if werr:
            return "微信文章", "", False, werr
        return wt, wb, False, ""

    title, body = extract_html_readable(text, final_url, hdrs.get("content-type", ""))
    if "javascript is not available" in body[:400].lower() or (title.lower().startswith("just a moment") and len(body) < 500):
        return title or urlparse(fetch_url).netloc, "", False, "site_challenge"
    return title, body, False, ""


def friendly_fetch_error(err: str) -> str:
    return {
        "wechat_verify_required": "微信当前需要人机验证，已保留链接，可复制文章正文贴进来消化",
        "article_unavailable": "原文章已删除或不可访问，已保留原链接",
        "site_challenge": "目标站点开启了防抓取验证，已保留链接，可复制正文贴进来消化",
        "fetch_timeout": "抓取网页超时，已保留链接，点「重新解析」重试",
        "dns_failed": "域名解析失败，请检查链接是否完整",
    }.get(err, "暂时未能抓到正文，已保留链接，点「重新解析」重试")


def clip_path_for(data_dir: Path, spark_id: str) -> Path | None:
    sid = (spark_id or "").strip()
    if not _SPARK_ID_RE.match(sid):
        return None
    return data_dir / "clippings" / f"{sid}.md"


def save_clipping(
    data_dir: Path,
    spark_id: str,
    title: str,
    url: str,
    body: str,
    created_at: str = "",
    clipped_at: str = "",
) -> tuple[str, int]:
    """Persist full cleaned article body as an external Markdown file under data_dir/clippings/."""
    import os

    path = clip_path_for(data_dir, spark_id)
    clean_body = (body or "").strip()[:MAX_ARTICLE_CHARS]
    if path is None or len(clean_body) < 20:
        return "", 0
    path.parent.mkdir(parents=True, exist_ok=True)
    safe_t = re.sub(r"[\r\n]+", " ", (title or "网页剪藏")).strip()[:160]
    safe_u = re.sub(r"[\r\n]+", "", (url or "")).strip()[:600]
    chars = len(clean_body)
    fm = (
        "---\n"
        f"id: {spark_id}\n"
        f"title: {json.dumps(safe_t, ensure_ascii=False)}\n"
        f"url: {json.dumps(safe_u, ensure_ascii=False)}\n"
        f"captured_at: {json.dumps(created_at or clipped_at, ensure_ascii=False)}\n"
        f"clipped_at: {json.dumps(clipped_at, ensure_ascii=False)}\n"
        f"chars: {chars}\n"
        "---\n\n"
        f"# {safe_t}\n\n"
        + (f"来源：{safe_u}\n\n" if safe_u else "")
        + clean_body
        + "\n"
    )
    tmp = path.with_suffix(".md.tmp")
    tmp.write_text(fm, encoding="utf-8")
    os.replace(tmp, path)
    return f"clippings/{spark_id}.md", chars


def read_clipping(data_dir: Path, spark_id: str) -> dict | None:
    path = clip_path_for(data_dir, spark_id)
    if path is None or not path.is_file():
        return None
    try:
        raw = path.read_text(encoding="utf-8")
    except Exception:
        return None
    meta: dict[str, str] = {}
    body = raw
    m = _CLIP_FM_RE.match(raw)
    if m:
        body = raw[m.end() :].strip()
        for line in m.group(1).splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            val = v.strip()
            if val.startswith('"') and val.endswith('"'):
                try:
                    val = json.loads(val)
                except Exception:
                    val = val.strip('"')
            meta[k.strip()] = str(val)
    # Strip duplicated leading '# title' and '来源：...' header for clean reader display.
    lines = body.splitlines()
    idx = 0
    if idx < len(lines) and lines[idx].startswith("# "):
        idx += 1
        while idx < len(lines) and not lines[idx].strip():
            idx += 1
    if idx < len(lines) and lines[idx].startswith("来源："):
        idx += 1
        while idx < len(lines) and not lines[idx].strip():
            idx += 1
    content = "\n".join(lines[idx:]).strip() or body
    return {
        "id": spark_id,
        "title": meta.get("title") or "",
        "url": meta.get("url") or "",
        "captured_at": meta.get("captured_at") or "",
        "clipped_at": meta.get("clipped_at") or "",
        "chars": len(content),
        "clip_file": f"clippings/{spark_id}.md",
        "content": content,
    }


def delete_clipping(data_dir: Path, spark_id: str) -> None:
    path = clip_path_for(data_dir, spark_id)
    if path is not None and path.is_file():
        try:
            path.unlink()
        except Exception:
            pass


_DEDUPE_URL_RE = re.compile(r"https?://[^\s<>\"'\]]+", re.IGNORECASE)
_DROP_QS_EXACT = {
    "fbclid", "gclid", "spm", "spm_id_from", "vd_source", "from", "isappinstalled",
    "ref", "share_token", "xsec_token", "xsec_source", "share_from_user_hidden",
    "chksm", "scene", "mpshare", "srcid", "poc_token", "sharer_shareinfo",
    "sharer_shareinfo_first", "s", "t", "a",
}


def normalize_url_key(raw_url: str) -> str:
    u = (raw_url or "").strip().rstrip(".,);")
    if not u:
        return ""
    try:
        p = urlparse(u)
    except Exception:
        return u.lower()
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host in ("twitter.com", "mobile.twitter.com", "mobile.x.com"):
        host = "x.com"
    path = re.sub(r"/+$", "", p.path or "") or "/"
    q_pairs = urllib.parse.parse_qsl(p.query or "", keep_blank_values=False)
    if host == "x.com" and re.search(r"/status/\d+", path, re.IGNORECASE):
        path = path.lower()
        q_pairs = []
    elif host == "mp.weixin.qq.com":
        if path.startswith("/s/") and len(path) > 3:
            q_pairs = []
        else:
            q_pairs = [(k, v) for k, v in q_pairs if k in ("__biz", "mid", "idx", "sn")]
    elif host.endswith("xiaohongshu.com") and ("/explore/" in path or "/discovery/item/" in path):
        q_pairs = []
    elif host.endswith("bilibili.com") and "/video/" in path:
        q_pairs = [(k, v) for k, v in q_pairs if k == "p"]
    else:
        q_pairs = [(k, v) for k, v in q_pairs if not k.lower().startswith("utm_") and k.lower() not in _DROP_QS_EXACT]
    q_pairs.sort()
    return urllib.parse.urlunparse(("https", host, path, "", urllib.parse.urlencode(q_pairs), ""))


def spark_dedupe_key(text: str, url: str = "") -> str:
    explicit = (url or "").strip()
    if explicit:
        return "url:" + normalize_url_key(explicit)
    m = _DEDUPE_URL_RE.search(text or "")
    if m:
        return "url:" + normalize_url_key(m.group(0))
    return "txt:" + re.sub(r"\s+", " ", (text or "")).strip().lower()


def is_raw_url_text(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return True
    rem = _DEDUPE_URL_RE.sub("", s).strip(" -—:：|[]【】")
    return len(rem) < 4


def is_unparsed_link_item(item: dict | None, allow_recent_retry: bool = False) -> bool:
    if not isinstance(item, dict):
        return False
    status = str(item.get("ingest_status") or "").strip().lower()
    if status == "parsing":
        return True
    if status == "failed":
        if allow_recent_retry:
            return True
        attempted = int(item.get("ingest_attempted_at") or 0)
        return not attempted or (int(time.time()) - attempted) >= 60
    if item.get("digested") is True or item.get("queued_heavy") is True:
        return False
    txt = str(item.get("text") or "").strip()
    if is_raw_url_text(txt):
        return True
    return any(m in txt for m in ("链接已收藏，随时可用云端脚本深入拆解", "暂时未能抓到正文", "正在解析正文"))


def make_build_prompt(bp: dict, orig_text: str) -> str:
    mvp = "；".join(bp.get("mvp_two") or [])
    return (
        f"帮我做一个极简网页小原型：{bp['title']}\n"
        f"原始想法：{orig_text}\n"
        f"目标用户：{bp['who_pays']}\n"
        f"最简版只做 2 件事：{mvp}\n"
        f"注意避坑：{bp['pitfall']}\n"
        "要求：单文件 HTML、白天亮色极简风、390px 手机优先、全中文大白话、严禁 emoji。"
    )
