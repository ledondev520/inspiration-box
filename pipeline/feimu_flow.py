#!/usr/bin/env python3
"""
feimu_flow.py: Shared Google Flow member-credits pool client backed by Feimu Studio
(https://studio.example.com/). Reuses the server's always-on, auto-renewing dual-account
Flow worker without local browser login, browser-lock conflicts, or paid API fallback.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

DEFAULT_BASE_URL = "https://studio.example.com"
DEFAULT_KEY_FILE = Path.home() / ".config" / "h3-studio" / "admin-key"

IMAGE_MODEL_MAP = {
    "nano2.1": "nano2.1",
    "nano21": "nano2.1",
    "nano-2.1": "nano2.1",
    "nano-banana-2.1": "nano2.1",
    "gemini-nano-banana-2.1": "nano2.1",
    "nano2": "nano2",
    "nano-pro": "nano-pro",
    "gemini-nano-banana-pro": "nano-pro",
    "nano2-lite": "nano2-lite",
}
VALID_IMAGE_ASPECTS = ("1:1", "4:3", "3:4", "16:9", "9:16", "square", "landscape", "portrait")
VALID_VIDEO_ASPECTS = ("16:9", "9:16", "landscape", "portrait")


def base_url() -> str:
    return os.environ.get("FEIMU_BASE_URL", DEFAULT_BASE_URL).strip().rstrip("/")


def key_file() -> Path:
    return Path(os.environ.get("FEIMU_ADMIN_KEY_FILE", str(DEFAULT_KEY_FILE))).expanduser()


def get_admin_key() -> str:
    env_k = os.environ.get("FEIMU_ADMIN_KEY", "").strip()
    if env_k:
        return env_k
    p = key_file()
    if p.is_file():
        k = p.read_text(encoding="utf-8").strip()
        if k:
            return k
    raise RuntimeError(f"Feimu admin key missing: expected {p} or FEIMU_ADMIN_KEY env var")


def is_configured() -> bool:
    try:
        return bool(get_admin_key())
    except RuntimeError:
        return False


def _headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    h = {
        "Authorization": f"Bearer {get_admin_key()}",
        "User-Agent": "feimu-flow-cli/1.0",
    }
    if extra:
        h.update(extra)
    return h


def _request_json(method: str, path: str, body: dict | bytes | None = None, content_type: str = "application/json", timeout: int = 45) -> dict:
    url = f"{base_url()}{path}"
    data = None
    hdrs = _headers()
    if body is not None:
        if isinstance(body, (bytes, bytearray)):
            data = bytes(body)
        else:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = content_type
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")[:400]
        try:
            err_msg = json.loads(detail).get("error") or detail
        except Exception:
            err_msg = detail
        raise RuntimeError(f"Feimu HTTP {exc.code} on {method} {path}: {err_msg}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Feimu network error on {method} {path}: {exc.reason}") from exc


def get_status() -> dict:
    st = _request_json("GET", "/api/state?page_size=4", timeout=20)
    flow = st.get("flow") or {}
    return {
        "role": st.get("role"),
        "online": bool(flow.get("online")),
        "credits": flow.get("credits"),
        "credits_seen": flow.get("credits_seen"),
        "image_model": flow.get("image"),
        "video_model": flow.get("video"),
        "accounts": flow.get("accounts") or [],
    }


def _read_image_for_upload(path: str | Path) -> tuple[bytes, str]:
    p = Path(path).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"Reference image not found: {p}")
    raw = p.read_bytes()
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return raw, "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return raw, "image/jpeg"
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError(f"Unsupported reference image format (need PNG/JPEG) and ffmpeg unavailable: {p}")
    with tempfile.TemporaryDirectory(prefix="feimu-ref-") as td:
        out_png = Path(td) / "ref.png"
        r = subprocess.run([ffmpeg, "-y", "-nostdin", "-loglevel", "error", "-i", str(p), "-frames:v", "1", str(out_png)], capture_output=True, text=True)
        if r.returncode != 0 or not out_png.is_file():
            raise RuntimeError(f"Failed to convert reference image to PNG ({p}): {r.stderr[:240]}")
        return out_png.read_bytes(), "image/png"


def upload_ref(path: str | Path) -> str:
    raw, ctype = _read_image_for_upload(path)
    resp = _request_json("POST", "/api/upload", body=raw, content_type=ctype, timeout=90)
    rid = resp.get("id")
    if not rid:
        raise RuntimeError(f"Upload returned no ref id: {resp}")
    return str(rid)


def _poll_job(jid: str, timeout: int, poll_interval: float, quiet: bool = False) -> dict:
    deadline = time.monotonic() + timeout
    last_msg = ""
    while True:
        job = (_request_json("GET", f"/api/creation/{jid}", timeout=30)).get("job") or {}
        state = job.get("state") or ""
        msg = job.get("message") or ""
        if not quiet and f"{state}:{msg}" != last_msg:
            print(f"[feimu-flow] job={jid[:8]} state={state} {msg}", flush=True)
            last_msg = f"{state}:{msg}"
        if state == "done":
            return job
        if state in ("failed", "cancelled"):
            raise RuntimeError(f"Feimu Flow job {jid} {state}: {msg or job.get('note') or 'unknown error'}")
        if time.monotonic() > deadline:
            raise RuntimeError(f"Feimu Flow job {jid} timed out after {timeout}s (last state={state}: {msg})")
        time.sleep(poll_interval)


def _download_media(jid: str, watch_token: str, out_path: str | Path, kind: str) -> int:
    dst = Path(out_path).expanduser().resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    qs = f"?token={watch_token}&download=1" if watch_token else "?download=1"
    url = f"{base_url()}/api/media/{jid}{qs}"
    req = urllib.request.Request(url, headers=_headers(), method="GET")
    tmp = dst.with_suffix(dst.suffix + f".tmp.{os.getpid()}")
    try:
        with urllib.request.urlopen(req, timeout=180) as r, tmp.open("wb") as f:
            shutil.copyfileobj(r, f, 262144)
        size = tmp.stat().st_size
        head = tmp.read_bytes()[:16] if size >= 16 else b""
        if kind == "image" and not (head.startswith(b"\x89PNG\r\n\x1a\n") or head.startswith(b"\xff\xd8\xff")):
            raise RuntimeError(f"Downloaded file is not a valid PNG/JPEG ({size} bytes)")
        if kind == "video" and (size < 10240 or b"ftyp" not in head):
            raise RuntimeError(f"Downloaded file is not a valid MP4 ({size} bytes)")
        tmp.replace(dst)
        return size
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def normalize_image_model(model: str | None) -> str:
    m = (model or "nano2.1").strip().lower()
    return IMAGE_MODEL_MAP.get(m, "nano2.1")


def generate_image(
    prompt: str,
    out_path: str | Path,
    refs: list[str] | None = None,
    aspect: str | None = "1:1",
    model: str | None = "nano2.1",
    timeout: int = 1200,
    quiet: bool = False,
) -> dict:
    ref_list = list(refs or [])
    if len(ref_list) > 7:
        raise ValueError("Feimu Flow image supports at most 7 reference images")
    asp = (aspect or "1:1").strip()
    if asp not in VALID_IMAGE_ASPECTS:
        asp = "1:1"
    flow_model = normalize_image_model(model)
    uploaded = [upload_ref(r) for r in ref_list]
    payload = {
        "kind": "image",
        "engine": "flow",
        "direct": True,
        "archived": True,
        "aspect": asp,
        "model": flow_model,
        "slug": "flow-cli-img",
        "prompt": prompt,
        "refs": uploaded,
        "request_id": f"fcli-img-{uuid.uuid4().hex[:16]}",
    }
    created = _request_json("POST", "/api/create", body=payload, timeout=45).get("job") or {}
    jid = created.get("id")
    if not jid:
        raise RuntimeError(f"Create image returned no job id: {created}")
    job = _poll_job(jid, timeout=timeout, poll_interval=2.5, quiet=quiet)
    nbytes = _download_media(jid, job.get("watch_token") or "", out_path, kind="image")
    if not quiet:
        print(f"OK: Flow image ({flow_model}, {asp}, {nbytes:,} bytes, job={jid[:8]}) -> {out_path}")
    return {"job_id": jid, "bytes": nbytes, "out": str(out_path), "model": flow_model, "aspect": asp, "gpu": job.get("gpu")}


def generate_video(
    prompt: str,
    out_path: str | Path,
    refs: list[str] | None = None,
    frame: str | None = None,
    duration: int = 5,
    aspect: str | None = "16:9",
    timeout: int = 600,
    quiet: bool = False,
) -> dict:
    dur = max(3, min(15, int(duration)))
    raw_asp = (aspect or "16:9").strip().lower()
    asp = "9:16" if raw_asp in ("9:16", "portrait") else "16:9"
    shot: dict = {"prompt": prompt, "seconds": dur}
    ref_list = list(refs or [])
    if frame:
        shot["frame"] = upload_ref(frame)
    elif len(ref_list) == 1:
        shot["frame"] = upload_ref(ref_list[0])
    elif len(ref_list) >= 2:
        if len(ref_list) > 7:
            raise ValueError("Feimu Flow r2v supports at most 7 reference images")
        shot["refs"] = [upload_ref(r) for r in ref_list]
    payload = {
        "kind": "video",
        "engine": "flow",
        "archived": True,
        "aspect": asp,
        "slug": "flow-cli-vid",
        "prompt": prompt[:200],
        "shots": [shot],
        "request_id": f"fcli-vid-{uuid.uuid4().hex[:16]}",
    }
    created = _request_json("POST", "/api/create", body=payload, timeout=45).get("job") or {}
    jid = created.get("id")
    if not jid:
        raise RuntimeError(f"Create video returned no job id: {created}")
    job = _poll_job(jid, timeout=timeout, poll_interval=3.5, quiet=quiet)
    nbytes = _download_media(jid, job.get("watch_token") or "", out_path, kind="video")
    if not quiet:
        print(f"OK: Flow video ({dur}s, {asp}, {nbytes:,} bytes, job={jid[:8]}) -> {out_path}")
    return {"job_id": jid, "bytes": nbytes, "out": str(out_path), "duration": dur, "aspect": asp, "gpu": job.get("gpu")}


def main() -> int:
    ap = argparse.ArgumentParser(prog="feimu-flow", description="Shared Feimu Google Flow member-credits pool CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_st = sub.add_parser("status", help="Show Feimu Flow pool health, accounts, and remaining credits")
    p_st.add_argument("--json", dest="as_json", action="store_true")

    p_img = sub.add_parser("image", help="Generate/edit image via Feimu Flow pool (0 GCP API cost)")
    p_img.add_argument("prompt")
    p_img.add_argument("-o", "--out", required=True)
    p_img.add_argument("--ref", action="append", help="Reference image path (repeatable, up to 7)")
    p_img.add_argument("--aspect", default="1:1", choices=VALID_IMAGE_ASPECTS)
    p_img.add_argument("--model", default="nano2.1", help="nano2.1 | nano2 | nano-pro | nano2-lite")
    p_img.add_argument("--timeout", type=int, default=1200)
    p_img.add_argument("-q", "--quiet", action="store_true")

    p_vid = sub.add_parser("video", help="Generate video with native audio via Feimu Flow pool (0 GCP API cost)")
    p_vid.add_argument("prompt")
    p_vid.add_argument("-o", "--out", required=True)
    p_vid.add_argument("--frame", help="Explicit first-frame image (i2v)")
    p_vid.add_argument("--ref", action="append", help="1 ref = first-frame i2v; 2-7 refs = ingredients r2v")
    p_vid.add_argument("--duration", type=int, default=5, help="Duration in seconds (3..15)")
    p_vid.add_argument("--aspect", default="16:9", choices=VALID_VIDEO_ASPECTS)
    p_vid.add_argument("--timeout", type=int, default=600)
    p_vid.add_argument("-q", "--quiet", action="store_true")

    args = ap.parse_args()
    try:
        if args.cmd == "status":
            st = get_status()
            if args.as_json:
                print(json.dumps(st, ensure_ascii=False, indent=2))
            else:
                accts = ", ".join(
                    f"{a.get('name') or a.get('label') or a.get('profile')}={'on' if a.get('online') else 'off'}({a.get('credits')})"
                    + (f"[{a.get('hourly_used')}/{a.get('hourly_limit')}/h]" if a.get("hourly_limit") else "")
                    + (f"<{a.get('cooldown_reason')}>" if a.get("cooldown_reason") else "")
                    for a in st["accounts"]
                )
                print(
                    f"[Feimu Flow] online={st['online']} role={st['role']} total_credits={st['credits']} "
                    f"image={st['image_model']} video={st['video_model']}"
                )
                if accts:
                    print(f"[Accounts]   {accts}")
            return 0 if st["online"] else 1
        if args.cmd == "image":
            generate_image(args.prompt, args.out, refs=args.ref, aspect=args.aspect, model=args.model, timeout=args.timeout, quiet=args.quiet)
            return 0
        if args.cmd == "video":
            generate_video(args.prompt, args.out, refs=args.ref, frame=args.frame, duration=args.duration, aspect=args.aspect, timeout=args.timeout, quiet=args.quiet)
            return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
