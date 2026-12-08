"""Token-gated single-episode share landing page (/s/<run>?t=...) and cover image route for WeChat/social cards."""

from __future__ import annotations

import datetime as dt
import hashlib
import html as html_mod
import hmac
import json
import os
import re
import struct
import threading
import time
from http import HTTPStatus
from pathlib import Path
from urllib.parse import quote

import drive_proxy
import fast_cache

_SHARE_RE = re.compile(r"^/s/(\d{1,3})(?:/(cover))?/?$")
_IMG_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_PILLAR_LABEL = {"money": "副业收钱", "ai": "AI 与提效", "decision": "决策算账", "sport": "耐力运动"}
_TZ_CST = dt.timezone(dt.timedelta(hours=8))
_GUEST_LOCK = threading.Lock()
_GUEST_RATE_LOCK = threading.Lock()
_GUEST_RATE: dict[str, list[float]] = {}
_VALID_GUEST_EVENTS = frozenset({"view", "play_audio", "like", "unlike", "want_more", "unwant_more", "share"})
_MAX_VISITORS_PER_METRIC = 500
_MAX_VISITORS_TRACKED = 1000


def _visitor_id(ip: str, secret: str) -> str:
    raw = (ip or "unknown").strip()
    return hmac.new((secret or "sbox-guest").encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()[:12]


def _mask_ip(ip: str) -> str:
    s = (ip or "").strip()
    if ":" in s:
        parts = s.split(":")
        return ":".join(parts[:3]) + ":*"
    parts = s.split(".")
    return f"{parts[0]}.{parts[1]}.x.x" if len(parts) == 4 else "unknown"


def _check_guest_rate(ip: str, limit: int = 80, window: float = 600.0) -> bool:
    now = time.time()
    key = ip or "unknown"
    with _GUEST_RATE_LOCK:
        recent = [t for t in _GUEST_RATE.get(key, []) if now - t < window]
        if len(recent) >= limit:
            _GUEST_RATE[key] = recent
            return False
        recent.append(now)
        _GUEST_RATE[key] = recent
        return True


def _read_guest_store(data_dir: Path) -> dict:
    p = data_dir / "guest_signals.json"
    obj, _ = fast_cache.SHARED_JSON_CACHE.get(p, lambda: {"updated_at": "", "runs": {}, "visitors": {}})
    if isinstance(obj, dict):
        obj.setdefault("runs", {})
        obj.setdefault("visitors", {})
        return obj
    return {"updated_at": "", "runs": {}, "visitors": {}}


def _write_guest_store(data_dir: Path, store: dict) -> None:
    p = data_dir / "guest_signals.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_bytes(fast_cache.fast_dumps_bytes(store) + b"\n")
    os.replace(tmp, p)
    fast_cache.SHARED_JSON_CACHE.put_after_write(p, store)


def _run_counts(run_rec: dict) -> dict:
    return {
        "views": len(run_rec.get("views") or []),
        "plays": len(run_rec.get("plays") or []),
        "likes": len(run_rec.get("likes") or []),
        "want_more": len(run_rec.get("want_more") or []),
        "shares": len(run_rec.get("shares") or []),
    }


def record_guest_signal(data_dir: Path, ip: str, secret: str, run_number: int, event: str, pillar: str = "", topic: str = "") -> dict:
    vid = _visitor_id(ip, secret)
    ip_masked = _mask_ip(ip)
    now_iso = dt.datetime.now(_TZ_CST).isoformat(timespec="seconds")
    rkey = str(run_number)

    with _GUEST_LOCK:
        store = _read_guest_store(data_dir)
        runs = store["runs"]
        visitors = store["visitors"]
        r = runs.setdefault(rkey, {"views": [], "plays": [], "likes": [], "want_more": [], "shares": []})
        if pillar:
            r["pillar"] = pillar
        if topic:
            r["topic"] = topic[:100]

        def _add_unique(bucket: str) -> None:
            arr = r.setdefault(bucket, [])
            if vid not in arr:
                arr.append(vid)
                if len(arr) > _MAX_VISITORS_PER_METRIC:
                    del arr[:-_MAX_VISITORS_PER_METRIC]

        def _remove_unique(bucket: str) -> None:
            arr = r.setdefault(bucket, [])
            if vid in arr:
                arr.remove(vid)

        if event == "view":
            _add_unique("views")
        elif event == "play_audio":
            _add_unique("plays")
        elif event == "like":
            _add_unique("likes")
        elif event == "unlike":
            _remove_unique("likes")
        elif event == "want_more":
            _add_unique("want_more")
        elif event == "unwant_more":
            _remove_unique("want_more")
        elif event == "share":
            _add_unique("shares")

        v = visitors.setdefault(vid, {"ip_masked": ip_masked, "first_seen": now_iso, "last_seen": now_iso, "events": 0, "pillars": {}})
        v["ip_masked"] = ip_masked
        v["last_seen"] = now_iso
        v["events"] = int(v.get("events") or 0) + 1
        if pillar and event in ("view", "play_audio", "like", "want_more", "share"):
            pmap = v.setdefault("pillars", {})
            bonus = 3 if event == "want_more" else (2 if event in ("like", "play_audio") else 1)
            pmap[pillar] = int(pmap.get(pillar) or 0) + bonus
        if len(visitors) > _MAX_VISITORS_TRACKED:
            oldest = sorted(visitors.items(), key=lambda kv: str(kv[1].get("last_seen") or ""))[: len(visitors) - _MAX_VISITORS_TRACKED]
            for old_k, _ in oldest:
                visitors.pop(old_k, None)

        store["updated_at"] = now_iso
        _write_guest_store(data_dir, store)

        ev_path = data_dir / "guest_events.jsonl"
        try:
            with ev_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "ts": now_iso, "vid": vid, "ip": ip, "run": run_number,
                    "event": event, "pillar": pillar,
                }, ensure_ascii=False) + "\n")
        except Exception:
            pass

        my = {"like": vid in (r.get("likes") or []), "want_more": vid in (r.get("want_more") or [])}
        counts = _run_counts(r)

    return {"ok": True, "run_number": run_number, "my": my, "counts": counts}


def build_guest_summary(data_dir: Path, run_number: int | None = None, visitor_id: str = "", include_visitors: bool = False) -> dict:
    with _GUEST_LOCK:
        store = _read_guest_store(data_dir)
    runs = store.get("runs") or {}
    if run_number is not None:
        r = runs.get(str(run_number)) or {}
        return {
            "ok": True,
            "run_number": run_number,
            "my": {
                "like": bool(visitor_id and visitor_id in (r.get("likes") or [])),
                "want_more": bool(visitor_id and visitor_id in (r.get("want_more") or [])),
            },
            "counts": _run_counts(r),
        }
    run_rows = []
    pillar_totals: dict[str, int] = {}
    for rn_str, r in runs.items():
        if not isinstance(r, dict):
            continue
        c = _run_counts(r)
        score = c["want_more"] * 4 + c["likes"] * 3 + c["plays"] * 2 + c["shares"] * 2 + c["views"]
        p = str(r.get("pillar") or "")
        if p and score > 0:
            pillar_totals[p] = pillar_totals.get(p, 0) + score
        run_rows.append({"run_number": int(rn_str) if rn_str.isdigit() else 0, "topic": r.get("topic") or "", "pillar": p, "score": score, **c})
    run_rows.sort(key=lambda x: (-x["score"], -x["run_number"]))
    out: dict = {
        "ok": True,
        "updated_at": store.get("updated_at") or "",
        "unique_visitors": len(store.get("visitors") or {}),
        "pillar_scores": pillar_totals,
        "top_runs": run_rows[:20],
    }
    if include_visitors:
        out["runs_raw"] = {k: _run_counts(v) for k, v in runs.items() if isinstance(v, dict)}
    return out


def _base_origin(handler) -> str:
    proto = "https" if handler.is_https() else "http"
    host = (handler.headers.get("Host") or "example.com").strip()
    prefix = "/box" if "example.com" in host else ""
    return f"{proto}://{host}{prefix}"


def _fmt_dur(sec: int) -> str:
    n = max(0, int(sec or 0))
    return f"{n // 60}:{n % 60:02d}" if n > 0 else ""


def _safe_media(media_dir: Path, filename: str) -> Path | None:
    clean = (filename or "").lstrip("/")
    if not clean or "\\" in clean or ".." in Path(clean).parts:
        return None
    root = media_dir.resolve()
    cand = (root / clean).resolve()
    try:
        cand.relative_to(root)
    except ValueError:
        return None
    if cand.suffix.lower() not in _IMG_EXTS or not cand.is_file():
        return None
    return cand


def _find_public_episode(run_number: int, manifest: dict, feedback: dict) -> dict | None:
    fb_items = (feedback or {}).get("items", {})
    if str((fb_items.get(str(run_number)) or {}).get("rating") or "") == "dismiss":
        return None
    for it in manifest.get("items") or []:
        if int(it.get("run_number") or 0) == run_number:
            return it
    return None


def _is_portrait_image(path: Path | None) -> bool:
    if not path or not path.is_file():
        return False
    try:
        with path.open("rb") as f:
            b = f.read(32)
    except OSError:
        return False
    w = h = 0
    if len(b) >= 24 and b[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", b[16:24])
    elif len(b) >= 30 and b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        chunk = b[12:16]
        if chunk == b"VP8X":
            w = 1 + int.from_bytes(b[24:27], "little")
            h = 1 + int.from_bytes(b[27:30], "little")
        elif chunk == b"VP8 " and b[23:26] == b"\x9d\x01\x2a":
            w = struct.unpack("<H", b[26:28])[0] & 0x3FFF
            h = struct.unpack("<H", b[28:30])[0] & 0x3FFF
        elif chunk == b"VP8L" and b[20] == 0x2F:
            bits = struct.unpack("<I", b[21:25])[0]
            w = (bits & 0x3FFF) + 1
            h = ((bits >> 14) & 0x3FFF) + 1
    return w > 0 and h > w * 1.1


def _pick_cover_filename(item: dict, media_dir: Path | None = None) -> str:
    slides = item.get("slides")
    slide0 = ""
    if isinstance(slides, dict):
        pages = slides.get("pages")
        if isinstance(pages, list) and pages and isinstance(pages[0], dict) and pages[0].get("file"):
            slide0 = str(pages[0]["file"])
    vid = item.get("video")
    if isinstance(vid, dict) and vid.get("poster"):
        poster = str(vid["poster"])
        if slide0 and media_dir is not None and _is_portrait_image(_safe_media(media_dir, poster)):
            if _safe_media(media_dir, slide0):
                return slide0
        return poster
    if slide0:
        return slide0
    imgs = item.get("images")
    if isinstance(imgs, list):
        for im in imgs:
            if isinstance(im, dict) and im.get("file"):
                return str(im["file"])
    return ""


def _send_html(handler, status: int, body_str: str, head_only: bool, extra_headers: dict[str, str] | None = None) -> None:
    body = body_str.encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "private, no-store")
    handler.send_header("X-Robots-Tag", "noindex, nofollow")
    for k, v in (extra_headers or {}).items():
        handler.send_header(k, v)
    handler.end_headers()
    if not head_only:
        handler.wfile.write(body)


def handle_get(
    handler,
    path: str,
    qs: dict,
    head_only: bool,
    share_token: str,
    published_dir: Path,
    web_dir: Path,
    load_manifest_fn,
    read_feedback_fn,
    sign_session_fn,
    cookie_name: str,
    cookie_path: str,
    guest_ttl: int,
    data_dir: Path | None = None,
    session_secret: str = "",
    sync_token: str = "",
    accel_prefix: str = "",
) -> bool:
    if path == "/api/sync/guest-signals":
        auth = handler.headers.get("Authorization", "")
        if not sync_token or not auth.startswith("Bearer ") or not hmac.compare_digest(auth[7:].strip(), sync_token):
            handler.send_json(401, {"error": "unauthorized"})
            return True
        handler.send_json(200, build_guest_summary(data_dir or published_dir.parent, include_visitors=True))
        return True

    if path == "/api/guest/signals":
        role = handler.auth_role()
        if role is None:
            handler.send_json(401, {"error": "auth_required"})
            return True
        raw_run = str((qs.get("run") or [""])[0] or "").strip()
        run_num = int(raw_run) if raw_run.isdigit() else None
        ddir = data_dir or published_dir.parent
        if role == "guest":
            if run_num is None:
                handler.send_json(400, {"error": "missing_run"})
                return True
            vid = _visitor_id(handler.client_ip(), session_secret)
            handler.send_json(200, build_guest_summary(ddir, run_number=run_num, visitor_id=vid))
            return True
        handler.send_json(200, build_guest_summary(ddir, run_number=run_num, include_visitors=(run_num is None)))
        return True

    m = _SHARE_RE.match(path)
    if not m:
        return False

    run_number = int(m.group(1))
    is_cover = m.group(2) == "cover"
    cand = str((qs.get("t") or qs.get("share") or [""])[0] or "").strip()

    if not share_token or not cand or not hmac.compare_digest(cand, share_token):
        if is_cover:
            handler.send_json(403, {"error": "invalid_share_token"})
        else:
            _send_html(
                handler,
                HTTPStatus.FORBIDDEN,
                "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='UTF-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>链接已失效 - 灵感盒</title></head>"
                "<body style='font-family:-apple-system,sans-serif;background:#f6f6f3;color:#181818;display:grid;place-items:center;min-height:100vh;margin:0;padding:24px;'>"
                "<div style='background:#fff;border:1px solid #e6e5df;border-radius:16px;padding:24px;max-width:340px;text-align:center;'>"
                "<h1 style='font-size:18px;margin:0 0 8px;'>分享链接已失效</h1>"
                "<p style='font-size:14px;color:#666;margin:0;'>请联系分享人获取最新只读链接。</p></div></body></html>",
                head_only,
            )
        return True

    item = _find_public_episode(run_number, load_manifest_fn(), read_feedback_fn())
    if not item:
        if is_cover:
            handler.send_json(404, {"error": "not_found"})
        else:
            _send_html(
                handler,
                HTTPStatus.NOT_FOUND,
                "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='UTF-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>内容不存在 - 灵感盒</title></head>"
                "<body style='font-family:-apple-system,sans-serif;background:#f6f6f3;color:#181818;display:grid;place-items:center;min-height:100vh;margin:0;padding:24px;'>"
                "<div style='background:#fff;border:1px solid #e6e5df;border-radius:16px;padding:24px;max-width:340px;text-align:center;'>"
                "<h1 style='font-size:18px;margin:0 0 8px;'>本期内容暂不可访问</h1>"
                "<p style='font-size:14px;color:#666;margin:0;'>该期可能已被移出或尚未发布。</p></div></body></html>",
                head_only,
            )
        return True

    if is_cover:
        media_dir = published_dir / "media"
        fname = _pick_cover_filename(item, media_dir)
        fp = _safe_media(media_dir, fname) if fname else None
        if fp:
            rel_cov = fp.relative_to(media_dir.resolve()).as_posix()
            use_accel = accel_prefix or os.environ.get("BOX_ACCEL_PREFIX", "").strip()
            if fast_cache.try_serve_accel_or_sidecar(
                handler, fp, accel_prefix=use_accel, accel_rel=rel_cov,
                cache_control="private, max-age=3600", head_only=head_only,
            ):
                return True
            handler.serve_file(fp, cache_control="private, max-age=3600", head_only=head_only)
            return True
        if fname and Path(fname).suffix.lower() in _IMG_EXTS:
            if drive_proxy.serve_cold_media(handler, fname, head_only=head_only):
                return True
        for fb_name in ("podcast-cover.png", "icon-192.png"):
            fb_p = web_dir / fb_name
            if fb_p.is_file():
                handler.serve_file(fb_p, cache_control="public, max-age=3600", head_only=head_only)
                return True
        handler.send_json(404, {"error": "cover_not_found"})
        return True

    focus = str((qs.get("focus") or [""])[0] or "").strip().lower()
    hash_suffix = "-audio" if focus == "audio" else ""
    origin = _base_origin(handler)
    target_rel = f"{origin}/#r{run_number:02d}{hash_suffix}"

    v = item.get("visual") if isinstance(item.get("visual"), dict) else {}
    short_title = str(v.get("short_title") or item.get("topic") or f"第 {run_number} 期").strip()
    pillar = _PILLAR_LABEL.get(str(v.get("pillar") or ""), "灵感盒")
    audio_obj = item.get("audio") if isinstance(item.get("audio"), dict) else {}
    dur = _fmt_dur(int(audio_obj.get("duration_sec") or 0))
    one_liner = str(v.get("share_hook") or v.get("for_you_one") or item.get("summary") or "深度拆解、通勤播客与交互图卡").strip()
    og_title = f"第 {run_number} 期｜{short_title}"
    og_desc = f"{dur} 通勤播客 · {one_liner}" if dur else f"{pillar} · {one_liner}"
    cover_url = f"{origin}/s/{run_number}/cover?t={quote(cand, safe='')}"

    extra_headers: dict[str, str] = {}
    if handler.auth_role() != "owner":
        token = sign_session_fn(int(time.time()), "guest")
        secure_flag = "; Secure" if handler.is_https() else ""
        extra_headers["Set-Cookie"] = (
            f"{cookie_name}={token}; Path={cookie_path}; Max-Age={guest_ttl}; HttpOnly; SameSite=Lax{secure_flag}"
        )

    esc_title = html_mod.escape(og_title, quote=True)
    esc_desc = html_mod.escape(og_desc[:160], quote=True)
    esc_cover = html_mod.escape(cover_url, quote=True)
    esc_rel = html_mod.escape(target_rel, quote=True)
    js_tok = cand.replace("\\", "\\\\").replace('"', '\\"')
    js_rel = target_rel.replace("\\", "\\\\").replace('"', '\\"')

    page = (
        "<!DOCTYPE html><html lang='zh-CN'><head>"
        "<meta charset='UTF-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1,viewport-fit=cover'>"
        "<meta name='robots' content='noindex,nofollow'>"
        f"<title>{esc_title} - 灵感盒</title>"
        f"<meta name='description' content='{esc_desc}'>"
        "<meta property='og:type' content='article'>"
        f"<meta property='og:title' content='{esc_title}'>"
        f"<meta property='og:description' content='{esc_desc}'>"
        f"<meta property='og:image' content='{esc_cover}'>"
        "<meta name='twitter:card' content='summary_large_image'>"
        f"<meta name='twitter:title' content='{esc_title}'>"
        f"<meta name='twitter:description' content='{esc_desc}'>"
        f"<meta name='twitter:image' content='{esc_cover}'>"
        "</head><body style='font-family:-apple-system,BlinkMacSystemFont,sans-serif;background:#f6f6f3;color:#181818;"
        "display:grid;place-items:center;min-height:100vh;margin:0;padding:24px;'>"
        "<div style='background:#fff;border:1px solid #e6e5df;border-radius:16px;padding:22px;max-width:360px;width:100%;'>"
        f"<div style='font-size:12px;color:#1d4d3a;font-weight:600;margin-bottom:8px;'>灵感盒 · 第 {run_number} 期</div>"
        f"<h1 style='font-size:18px;line-height:1.4;margin:0 0 10px;'>{html_mod.escape(short_title)}</h1>"
        f"<p style='font-size:14px;line-height:1.55;color:#555;margin:0 0 18px;'>{html_mod.escape(og_desc[:140])}</p>"
        f"<a href='{esc_rel}' style='display:block;text-align:center;background:#1d4d3a;color:#fff;text-decoration:none;"
        "padding:11px 16px;border-radius:10px;font-size:14px;font-weight:600;'>立即打开本期内容</a>"
        "</div>"
        f"<script>try{{sessionStorage.setItem(\"sbox_guest_share_tok\",\"{js_tok}\");}}catch(e){{}}"
        f"location.replace(\"{js_rel}\");</script>"
        "</body></html>"
    )
    _send_html(handler, HTTPStatus.OK, page, head_only, extra_headers=extra_headers)
    return True


def handle_post(handler, path: str, data_dir: Path, session_secret: str, load_manifest_fn, read_feedback_fn) -> bool:
    if path != "/api/guest/signal":
        return False
    role = handler.auth_role()
    if role is None:
        handler.send_json(401, {"error": "auth_required"})
        return True
    if role != "guest":
        handler.send_json(200, {"ok": True, "ignored": "owner"})
        return True
    ip = handler.client_ip()
    if not _check_guest_rate(ip):
        handler.send_json(429, {"error": "rate_limited"})
        return True
    body = handler.read_json_body(4096)
    if not body:
        handler.send_json(400, {"error": "invalid_json"})
        return True
    try:
        run_number = int(body.get("run_number") or 0)
    except (TypeError, ValueError):
        run_number = 0
    event = str(body.get("event") or "").strip().lower()
    if run_number < 1 or run_number > 999 or event not in _VALID_GUEST_EVENTS:
        handler.send_json(400, {"error": "invalid_payload"})
        return True
    item = _find_public_episode(run_number, load_manifest_fn(), read_feedback_fn())
    if not item:
        handler.send_json(404, {"error": "not_found"})
        return True
    v = item.get("visual") if isinstance(item.get("visual"), dict) else {}
    pillar = str(v.get("pillar") or "")
    topic = str(v.get("short_title") or item.get("topic") or "")
    res = record_guest_signal(data_dir, ip, session_secret, run_number, event, pillar=pillar, topic=topic)
    handler.send_json(200, res)
    return True
