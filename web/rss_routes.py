"""Private token-gated Podcast RSS 2.0 + iTunes feed and audio-only media proxy for surprise-box."""

from __future__ import annotations

import datetime as dt
import email.utils
import gzip
import hashlib
import hmac
import mimetypes
import re
from http import HTTPStatus
from pathlib import Path
from urllib.parse import quote, unquote
from xml.sax.saxutils import escape as xml_esc

import drive_proxy

AUDIO_RSS_EXTS = frozenset({".mp3", ".m4a"})
TZ_CST = dt.timezone(dt.timedelta(hours=8))
_RSS_CACHE: dict[tuple, tuple[bytes, bytes, str]] = {}


def derive_guest_rss_token(share_token: str, session_secret: str, rss_token: str) -> str:
    """Derive a deterministic guest-only RSS token (rotates when SHARE_TOKEN rotates; never reveals owner RSS_TOKEN)."""
    st = (share_token or "").strip()
    rt = (rss_token or "").strip()
    if not st or not rt:
        return ""
    key = ((session_secret or "").strip() or rt).encode("utf-8")
    return hmac.new(key, f"guest-rss:{st}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]


def _dismissed_runs(read_feedback) -> set[int]:
    if not callable(read_feedback):
        return set()
    try:
        items = (read_feedback() or {}).get("items") or {}
        return {int(k) for k, v in items.items() if str(k).isdigit() and isinstance(v, dict) and v.get("rating") == "dismiss"}
    except Exception:
        return set()


def _match_rss_token(cand: str, owner_tok: str, guest_tok: str) -> str | None:
    if not cand:
        return None
    if owner_tok and hmac.compare_digest(cand, owner_tok):
        return "owner"
    if guest_tok and hmac.compare_digest(cand, guest_tok):
        return "guest"
    return None


def _fmt_rfc2822(iso_ts: str, fallback_mtime: float = 0.0) -> str:
    if iso_ts:
        try:
            d = dt.datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
            if d.tzinfo is None:
                d = d.replace(tzinfo=TZ_CST)
            return email.utils.format_datetime(d)
        except Exception:
            pass
    if fallback_mtime > 0:
        return email.utils.format_datetime(dt.datetime.fromtimestamp(fallback_mtime, TZ_CST))
    return email.utils.format_datetime(dt.datetime.now(TZ_CST))


def _fmt_itunes_dur(sec: int) -> str:
    n = max(0, int(sec or 0))
    h, rem = divmod(n, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _base_origin(handler) -> str:
    proto = "https" if handler.is_https() else "http"
    host = (handler.headers.get("Host") or "example.com").strip()
    prefix = "/box" if "example.com" in host else ""
    return f"{proto}://{host}{prefix}"


def _parse_ts(iso_ts: str, fallback_mtime: float = 0.0) -> float:
    if iso_ts:
        try:
            d = dt.datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
            if d.tzinfo is None:
                d = d.replace(tzinfo=TZ_CST)
            return d.timestamp()
        except Exception:
            pass
    return fallback_mtime or 0.0


def _audio_entry_info(media_dir: Path, audio_obj: dict) -> tuple[str, int, float] | None:
    fname = str(audio_obj.get("file") or "")
    if not fname or Path(fname).suffix.lower() not in AUDIO_RSS_EXTS:
        return None
    fp = media_dir / fname
    if fp.is_file():
        st = fp.stat()
        return fname, st.st_size, st.st_mtime
    cold_size = int(audio_obj.get("size_bytes") or 0)
    if cold_size > 0 and (drive_proxy.DRIVE_PROXY_URL or (drive_proxy.COLD_CACHE_DIR / fname).is_file()):
        return fname, cold_size, 0.0
    return None


def _count_rss_episodes(manifest: dict, published_dir: Path, exclude_runs: set[int] | None = None, include_midterm: bool = True) -> int:
    media_dir = published_dir / "media"
    n = 0
    if include_midterm:
        midterm = (manifest.get("meta") or {}).get("midterm")
        if isinstance(midterm, dict) and isinstance(midterm.get("audio"), dict):
            if _audio_entry_info(media_dir, midterm["audio"]):
                n += 1
    for it in (manifest.get("items") or []):
        rn = int(it.get("run_number", 0) or 0)
        if exclude_runs and rn in exclude_runs:
            continue
        audio = it.get("audio")
        if isinstance(audio, dict) and _audio_entry_info(media_dir, audio):
            n += 1
    return n


def _build_rss_xml(manifest: dict, published_dir: Path, base_url: str, token: str, is_guest: bool = False, exclude_runs: set[int] | None = None) -> bytes:
    media_dir = published_dir / "media"
    feed_self = f"{base_url}/rss/{quote(token, safe='')}/feed.xml"
    cover_url = f"{base_url}/rss/{quote(token, safe='')}/cover.png"
    site_url = f"{base_url}/"
    updated_at = str((manifest.get("meta") or {}).get("updated_at") or "")
    last_build = _fmt_rfc2822(updated_at)

    items_entries: list[tuple[float, str]] = []

    # Optional Half-Time / Full-Series mega podcast in meta.midterm (owner only)
    midterm = None if is_guest else (manifest.get("meta") or {}).get("midterm")
    if isinstance(midterm, dict) and isinstance(midterm.get("audio"), dict):
        minfo = _audio_entry_info(media_dir, midterm["audio"])
        if minfo:
            mfname, msize, mmtime = minfo
            murl = f"{base_url}/rss/{quote(token, safe='')}/media/{quote(mfname)}"
            mdur = _fmt_itunes_dur(int(midterm["audio"].get("duration_sec") or 0))
            mts_str = str(midterm.get("updated_at") or updated_at)
            mpub = _fmt_rfc2822(mts_str, mmtime)
            mtitle = str(midterm.get("title") or "半程 18 期跨期大串烧特辑")
            mdesc = str(midterm.get("summary") or "汇聚前 18 期高频真源与跨界连接的半程深度复盘播客。") + f"\n\n在线互动页：{base_url}/midterm.html"
            items_entries.append((
                _parse_ts(mts_str, mmtime),
                "    <item>\n"
                f"      <title>{xml_esc(mtitle)}</title>\n"
                f"      <itunes:title>{xml_esc(mtitle)}</itunes:title>\n"
                "      <itunes:author>Creator 灵感盒</itunes:author>\n"
                "      <itunes:explicit>false</itunes:explicit>\n"
                f"      <link>{xml_esc(base_url + '/midterm.html')}</link>\n"
                f"      <guid isPermaLink=\"false\">sbox-midterm-{xml_esc(mfname)}</guid>\n"
                f"      <pubDate>{xml_esc(mpub)}</pubDate>\n"
                f"      <description>{xml_esc(mdesc)}</description>\n"
                f"      <itunes:summary>{xml_esc(mdesc[:3900])}</itunes:summary>\n"
                f"      <itunes:duration>{xml_esc(mdur)}</itunes:duration>\n"
                "      <itunes:episodeType>bonus</itunes:episodeType>\n"
                f"      <enclosure url=\"{xml_esc(murl)}\" length=\"{msize}\" type=\"audio/mpeg\"/>\n"
                "    </item>",
            ))

    raw_items = sorted(
        (manifest.get("items") or []),
        key=lambda x: int(x.get("run_number", 0) or 0),
        reverse=True,
    )
    for it in raw_items:
        rn = int(it.get("run_number", 0) or 0)
        if exclude_runs and rn in exclude_runs:
            continue
        audio = it.get("audio")
        if not isinstance(audio, dict):
            continue
        ainfo = _audio_entry_info(media_dir, audio)
        if not ainfo:
            continue
        fname, fsize, fmtime = ainfo
        vis = it.get("visual") if isinstance(it.get("visual"), dict) else {}
        title = f"#{rn:02d} {it.get('topic') or vis.get('short_title') or f'第 {rn} 期'}"
        for_you = vis.get("for_you") if isinstance(vis.get("for_you"), list) else []
        desc_parts = [str(vis.get("for_you_one") or it.get("summary") or "").strip()]
        if for_you:
            desc_parts.append("重点收获：\n" + "\n".join(f"- {x}" for x in for_you if x))
        ep_link = f"{base_url}/#r{rn:02d}-audio"
        desc_parts.append(f"图表、导图与原文：{ep_link}")
        desc = "\n\n".join(p for p in desc_parts if p)
        enc_url = f"{base_url}/rss/{quote(token, safe='')}/media/{quote(fname)}"
        ctype = "audio/mp4" if Path(fname).suffix.lower() == ".m4a" else "audio/mpeg"
        dur_str = _fmt_itunes_dur(int(audio.get("duration_sec") or 0))
        ts_str = str(it.get("timestamp") or "")
        pub_date = _fmt_rfc2822(ts_str, fmtime)
        items_entries.append((
            _parse_ts(ts_str, fmtime),
            "    <item>\n"
            f"      <title>{xml_esc(title)}</title>\n"
            f"      <itunes:title>{xml_esc(title)}</itunes:title>\n"
            "      <itunes:author>Creator 灵感盒</itunes:author>\n"
            "      <itunes:explicit>false</itunes:explicit>\n"
            f"      <link>{xml_esc(ep_link)}</link>\n"
            f"      <guid isPermaLink=\"false\">sbox-r{rn:02d}-{xml_esc(fname)}-{fsize}</guid>\n"
            f"      <pubDate>{xml_esc(pub_date)}</pubDate>\n"
            f"      <description>{xml_esc(desc)}</description>\n"
            f"      <itunes:summary>{xml_esc(desc[:3900])}</itunes:summary>\n"
            f"      <itunes:duration>{xml_esc(dur_str)}</itunes:duration>\n"
            f"      <itunes:episode>{rn}</itunes:episode>\n"
            "      <itunes:episodeType>full</itunes:episodeType>\n"
            f"      <enclosure url=\"{xml_esc(enc_url)}\" length=\"{fsize}\" type=\"{ctype}\"/>\n"
            "    </item>",
        ))

    items_entries.sort(key=lambda pair: pair[0], reverse=True)
    items_xml = [xml_str for _, xml_str in items_entries]

    ch_title = "灵感盒 · 精选通勤播客" if is_guest else "灵感盒 · 私人通勤播客"
    ch_desc = (
        "灵感盒精选双人中文通勤播客，覆盖副业收钱、AI 提效、决策算账与耐力运动，支持播客 App 自动更新与锁屏连播。"
        if is_guest
        else "Creator 私人灵感盒双人中文深度播客，覆盖副业变现、AI 工程、决策算账与耐力运动。仅供个人订阅，谢绝公开索引。"
    )
    ch_sum = (
        "灵感盒精选双人中文通勤播客，支持 Wi-Fi 自动预下载与锁屏连播。"
        if is_guest
        else "Creator 私人灵感盒双人中文深度播客，支持 Wi-Fi 自动预下载与锁屏连播。"
    )

    xml_text = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" '
        'xmlns:atom="http://www.w3.org/2005/Atom">\n'
        "  <channel>\n"
        f"    <title>{xml_esc(ch_title)}</title>\n"
        f"    <link>{xml_esc(site_url)}</link>\n"
        f"    <atom:link href=\"{xml_esc(feed_self)}\" rel=\"self\" type=\"application/rss+xml\"/>\n"
        "    <language>zh-cn</language>\n"
        f"    <description>{xml_esc(ch_desc)}</description>\n"
        "    <itunes:author>Creator 灵感盒</itunes:author>\n"
        "    <itunes:owner>\n"
        "      <itunes:name>Creator 灵感盒</itunes:name>\n"
        "      <itunes:email>podcast@example.com</itunes:email>\n"
        "    </itunes:owner>\n"
        f"    <itunes:summary>{xml_esc(ch_sum)}</itunes:summary>\n"
        "    <itunes:explicit>false</itunes:explicit>\n"
        "    <itunes:block>Yes</itunes:block>\n"
        "    <itunes:type>episodic</itunes:type>\n"
        "    <image>\n"
        f"      <url>{xml_esc(cover_url)}</url>\n"
        f"      <title>{xml_esc(ch_title)}</title>\n"
        f"      <link>{xml_esc(site_url)}</link>\n"
        "    </image>\n"
        f"    <itunes:image href=\"{xml_esc(cover_url)}\"/>\n"
        "    <itunes:category text=\"Technology\"/>\n"
        f"    <lastBuildDate>{xml_esc(last_build)}</lastBuildDate>\n"
        + "\n".join(items_xml)
        + "\n  </channel>\n</rss>\n"
    )
    return xml_text.encode("utf-8")


def _safe_audio_file(media_dir: Path, rel: str) -> Path | None:
    clean = unquote(rel).lstrip("/")
    if not clean or "/" in clean or ".." in Path(clean).parts:
        return None
    base_real = media_dir.resolve()
    target = (base_real / clean).resolve()
    try:
        target.relative_to(base_real)
    except ValueError:
        return None
    if not target.is_file() or target.suffix.lower() not in AUDIO_RSS_EXTS:
        return None
    return target


def _is_guest_blocked_audio(fname: str, manifest: dict, dismissed: set[int]) -> bool:
    low = Path(unquote(fname)).name.lower()
    if not low or low.startswith("midterm"):
        return True
    m_rn = re.match(r"^r0*(\d{1,3})\b", low)
    if m_rn and int(m_rn.group(1)) in dismissed:
        return True
    if dismissed:
        for it in (manifest.get("items") or []):
            rn = int(it.get("run_number", 0) or 0)
            if rn not in dismissed:
                continue
            aud = it.get("audio")
            if isinstance(aud, dict) and str(aud.get("file") or "").lower() == low:
                return True
            for cl in (it.get("audio_clips") or []):
                if isinstance(cl, dict) and str(cl.get("file") or "").lower() == low:
                    return True
    return False


def handle_get(
    handler,
    path: str,
    qs: dict,
    head_only: bool,
    rss_token: str,
    published_dir: Path,
    web_dir: Path,
    accel_prefix: str,
    load_manifest,
    *,
    share_token: str = "",
    session_secret: str = "",
    read_feedback=None,
) -> bool:
    """Handle /api/rss-link, /podcast.xml, and /rss/<token>/* (owner full + guest read-only). Return True if handled."""
    guest_tok = derive_guest_rss_token(share_token, session_secret, rss_token)

    if path == "/api/rss-link":
        role = handler.auth_role()
        if role is None:
            handler.send_json(401, {"error": "auth_required"})
            return True
        if role == "guest":
            if not guest_tok:
                handler.send_json(200, {"enabled": False, "role": "guest", "feed_url": "", "apple_url": ""})
                return True
            base = _base_origin(handler)
            feed_url = f"{base}/rss/{quote(guest_tok, safe='')}/feed.xml"
            apple_url = re.sub(r"^https?://", "podcast://", feed_url)
            dismissed = _dismissed_runs(read_feedback)
            ep_count = _count_rss_episodes(load_manifest(), published_dir, exclude_runs=dismissed, include_midterm=False)
            handler.send_json(200, {
                "enabled": True,
                "role": "guest",
                "feed_url": feed_url,
                "apple_url": apple_url,
                "episode_count": ep_count,
            })
            return True
        if role != "owner":
            handler.send_json(403, {"error": "owner_only"})
            return True
        if not rss_token:
            handler.send_json(200, {"enabled": False, "role": "owner", "feed_url": "", "apple_url": ""})
            return True
        base = _base_origin(handler)
        feed_url = f"{base}/rss/{quote(rss_token, safe='')}/feed.xml"
        apple_url = re.sub(r"^https?://", "podcast://", feed_url)
        ep_count = _count_rss_episodes(load_manifest(), published_dir)
        handler.send_json(200, {
            "enabled": True,
            "role": "owner",
            "rss_token": rss_token,
            "feed_url": feed_url,
            "apple_url": apple_url,
            "episode_count": ep_count,
        })
        return True

    # Alias: /podcast.xml?token=<rss_token_or_guest_rss_token>
    if path in ("/podcast.xml", "/rss.xml"):
        cand = (qs.get("token", [""])[0] or "").strip()
        tok_role = _match_rss_token(cand, rss_token, guest_tok)
        if not tok_role:
            handler.send_json(401, {"error": "invalid_rss_token"})
            return True
        is_g = tok_role == "guest"
        active_tok = guest_tok if is_g else rss_token
        excl = _dismissed_runs(read_feedback) if is_g else None
        return _serve_feed(handler, head_only, active_tok, published_dir, load_manifest, is_guest=is_g, exclude_runs=excl)

    m_rss = re.match(r"^/rss/([^/]+)/(feed\.xml|cover\.png|media/([^/]+))$", path)
    if not m_rss:
        if path.startswith("/rss/"):
            handler.send_json(401, {"error": "invalid_rss_token"})
            return True
        return False

    cand_tok = unquote(m_rss.group(1)).strip()
    tok_role = _match_rss_token(cand_tok, rss_token, guest_tok)
    if not tok_role:
        handler.send_json(401, {"error": "invalid_rss_token"})
        return True
    is_g = tok_role == "guest"
    active_tok = guest_tok if is_g else rss_token

    target = m_rss.group(2)
    if target == "feed.xml":
        excl = _dismissed_runs(read_feedback) if is_g else None
        return _serve_feed(handler, head_only, active_tok, published_dir, load_manifest, is_guest=is_g, exclude_runs=excl)

    if target == "cover.png":
        cover = web_dir / "podcast-cover.png"
        if not cover.is_file():
            handler.send_json(404, {"error": "cover_not_found"})
            return True
        handler.serve_file(cover, cache_control="private, max-age=86400", head_only=head_only)
        return True

    # Strictly audio-only private media stream (.mp3 / .m4a), with 30 TB Drive cold fallback
    fname = m_rss.group(3) or ""
    if is_g and _is_guest_blocked_audio(fname, load_manifest(), _dismissed_runs(read_feedback)):
        handler.send_json(404, {"error": "audio_not_found"})
        return True
    fpath = _safe_audio_file(published_dir / "media", fname)
    if not fpath:
        if drive_proxy.serve_cold_media(handler, fname, head_only=head_only, allow_exts=AUDIO_RSS_EXTS):
            return True
        handler.send_json(404, {"error": "audio_not_found"})
        return True
    if accel_prefix:
        ctype, _ = mimetypes.guess_type(str(fpath))
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", ctype or "audio/mpeg")
        handler.send_header("Cache-Control", "private, max-age=86400")
        handler.send_header("X-Accel-Redirect", f"{accel_prefix.rstrip('/')}/{quote(fpath.name)}")
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return True
    handler.serve_file(fpath, cache_control="private, max-age=86400", head_only=head_only)
    return True


def _serve_feed(handler, head_only: bool, rss_token: str, published_dir: Path, load_manifest, is_guest: bool = False, exclude_runs: set[int] | None = None) -> bool:
    manifest = load_manifest()
    base = _base_origin(handler)
    meta = manifest.get("meta") if isinstance(manifest.get("meta"), dict) else {}
    excl_key = tuple(sorted(exclude_runs)) if exclude_runs else ()
    ck = (str(meta.get("updated_at") or ""), len(manifest.get("items") or ()), bool(is_guest), excl_key, base, rss_token)
    hit = _RSS_CACHE.get(ck)
    if hit is None:
        raw = _build_rss_xml(manifest, published_dir, base, rss_token, is_guest=is_guest, exclude_runs=exclude_runs)
        gz = gzip.compress(raw, compresslevel=6)
        etag = f'W/"rss-{hashlib.sha1(raw).hexdigest()[:14]}"'
        if len(_RSS_CACHE) > 8:
            _RSS_CACHE.clear()
        _RSS_CACHE[ck] = (raw, gz, etag)
    else:
        raw, gz, etag = hit
    if handler._etag_matches(etag):
        handler.send_response(HTTPStatus.NOT_MODIFIED)
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", "private, max-age=180")
        handler.end_headers()
        return True
    want_gz = handler.client_wants_gzip(brotli_handled=True) if hasattr(handler, "client_wants_gzip") else ("gzip" in handler.headers.get("Accept-Encoding", "").lower())
    body = gz if want_gz else raw
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", "application/rss+xml; charset=utf-8")
    if want_gz:
        handler.send_header("Content-Encoding", "gzip")
        handler.send_header("Vary", "Accept-Encoding")
    handler.send_header("ETag", etag)
    handler.send_header("Cache-Control", "private, max-age=180")
    if not handler.is_https():
        handler.send_header("X-Robots-Tag", "noindex, nofollow, noarchive")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    if not head_only:
        handler.wfile.write(body)
    return True
