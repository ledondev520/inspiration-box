#!/usr/bin/env python3
"""Google Flow (Nano Banana 2.1 + Omni 1.2 Flash via Feimu shared pool) editorial visual boost pipeline."""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feimu_flow  # type: ignore

VERTEX_POOL_FILE = Path(os.environ.get("VERTEX_POOL_FILE", "/etc/h3-studio/vertex-pool.json"))
VERTEX_IMAGE_MODEL = os.environ.get("VERTEX_IMAGE_MODEL", "gemini-nano-banana-2.1")
VERTEX_PROJECT = os.environ.get("VERTEX_PROJECT", "YOUR_GCP_PROJECT_ID")
VERTEX_IMG_LOG = Path(os.environ.get("ULTRA_KIT_HOME", "/var/lib/ultra-runner")) / "vertex_image_usage.jsonl"

TZ = dt.timezone(dt.timedelta(hours=8))
KIT_DIR = Path(os.environ.get("ULTRA_KIT_HOME", str(Path.home() / ".ultra-kit"))).expanduser()
VAULT_ROOT = Path(
    os.environ.get(
        "ULTRA_VAULT_ROOT",
        "~/ObsidianVault",
    )
).expanduser()
BOX_FOLDER = VAULT_ROOT / "00-每日惊喜盒"
STATE_PATH = KIT_DIR / "inspiration_3day_state.json"
VISUALS_PATH = KIT_DIR / "box_visuals.json"
SYNC_ENV_PATH = KIT_DIR / "box_sync.env"
MANIFEST_PATH = KIT_DIR / "flow_media_manifest.json"
DRIVE_DIR = "gdrive:ai-workspace/surprise-3day"
BOX_BASE_URL = os.environ.get("BOX_BASE_URL", "https://example.com/box").rstrip("/")


def run_cmd(cmd: list[str], timeout: int = 360) -> tuple[int, str, str]:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout}s"
    except Exception as exc:
        return 1, "", str(exc)


def parse_json_maybe(text: str):
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", text)
        if m:
            try:
                return json.loads(m.group(1))
            except Exception:
                return None
    return None


def read_credits(engine: str = "vertex") -> int | None:
    if engine == "vertex":
        return None
    if engine == "feimu":
        try:
            st = feimu_flow.get_status()
            if st.get("credits") is not None:
                return int(st["credits"])
        except Exception:
            return None
        return None
    rc, out, _ = run_cmd(["gflow", "credits", "list"], timeout=90)
    if rc != 0:
        return None
    m = re.search(r"Total credits:\s*(\d+)", out)
    if m:
        return int(m.group(1))
    m2 = re.search(r"studio\s*│[^│]*│\s*(\d+)", out)
    return int(m2.group(1)) if m2 else None


def load_sync_token() -> str:
    env_tok = os.environ.get("BOX_SYNC_TOKEN", "").strip()
    if env_tok:
        return env_tok
    if not SYNC_ENV_PATH.is_file():
        return ""
    for ln in SYNC_ENV_PATH.read_text(encoding="utf-8").splitlines():
        if ln.startswith("BOX_SYNC_TOKEN="):
            return ln.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def push_job_update(run_number: int, flow_patch: dict) -> None:
    token = load_sync_token()
    if not token:
        return
    req = urllib.request.Request(
        f"{BOX_BASE_URL}/api/deep-jobs",
        data=json.dumps({"run_number": run_number, "action": "update", "flow": flow_patch}, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "User-Agent": "flow-studio/2.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10):
            pass
    except Exception:
        pass


def upload_drive(local_path: Path, remote_name: str) -> str:
    rclone = shutil.which("rclone")
    if not rclone or not local_path.is_file():
        return ""
    spec = f"{DRIVE_DIR}/{remote_name}"
    rc, _, _ = run_cmd([rclone, "copyto", str(local_path), spec], timeout=240)
    if rc != 0:
        return ""
    rc2, out2, _ = run_cmd([rclone, "link", spec], timeout=45)
    return out2.splitlines()[0].strip() if (rc2 == 0 and out2.startswith("http")) else spec


def _read_note_meta(run_num: int) -> tuple[str, str]:
    tag = f"R{run_num:02d}-"
    if not BOX_FOLDER.is_dir():
        return "", ""
    for p in sorted(BOX_FOLDER.iterdir()):
        if p.is_file() and p.suffix == ".md" and tag.lower() in p.name.lower():
            try:
                txt = p.read_text(encoding="utf-8", errors="ignore")[:3000]
                m_t = re.search(r"^title:\s*(.+)$", txt, re.M)
                m_s = re.search(r"^summary:\s*(.+)$", txt, re.M)
                t = (m_t.group(1).strip().strip('"').strip("'") if m_t else "")
                s = (m_s.group(1).strip().strip('"').strip("'") if m_s else "")
                return t, s
            except Exception:
                return "", ""
    return "", ""


def build_prompts(run_num: int, custom_note: str = "", prompt_override: str = "") -> tuple[str, str]:
    state = json.loads(STATE_PATH.read_text(encoding="utf-8")) if STATE_PATH.is_file() else {"runs": []}
    visuals = json.loads(VISUALS_PATH.read_text(encoding="utf-8")) if VISUALS_PATH.is_file() else {}
    run_entry = next((r for r in state.get("runs", []) if int(r.get("run_number", 0)) == run_num), {})
    vis = visuals.get(str(run_num)) or {}
    note_title, note_summary = _read_note_meta(run_num)
    pillar = str(vis.get("pillar") or "ai")
    topic = str(vis.get("short_title") or note_title or run_entry.get("topic") or f"Inspiration Box #{run_num:02d}")
    summary = str(vis.get("for_you_one") or note_summary or "")[:180]

    art_styles = [
        "Kinfolk and Monocle magazine cover photography, bold tactile physical metaphor sculpted in matte ceramic, brushed brass, and smoked emerald glass on sunlit warm travertine",
        "Architectural daylight isometric diorama with dramatic morning window shadows, miniature precision objects on warm alabaster paper, crisp editorial art direction",
        "New Yorker / Economist conceptual editorial 3D still-life photography, clever visual irony with high-contrast focal object, warm cream backdrop, deep forest green and terracotta accents",
        "Museum exhibition studio photography, sculptural translucent acrylic prisms refracting warm daylight alongside tangible real-world props, ultra-clean composition",
    ]
    style_dir = art_styles[run_num % len(art_styles)]
    pillar_mood = {
        "money": "subtle luxury business economics atmosphere, crisp metallic and stone textures, tangible sense of value and leverage",
        "ai": "modern frontier tech hardware and optics atmosphere, precision glass lenses, subtle glowing emerald optical fibers in bright daylight",
        "decision": "sharp strategic paradox atmosphere, geometric balance, suspended objects, intriguing contrast in natural morning light",
        "sport": "dynamic human performance atmosphere, sunlit architectural pool or track geometry, kinetic crisp energy",
    }.get(pillar, "curious intellectual magazine atmosphere, tactile sculpted focal object in bright natural daylight")

    if not prompt_override.strip():
        meta_neon = KIT_DIR / f"r{run_num}-work" / "meta-neon.json"
        if meta_neon.is_file():
            try:
                cp = str(json.loads(meta_neon.read_text(encoding="utf-8")).get("cover_prompt_en") or "").strip()
                if cp:
                    prompt_override = cp
            except Exception:
                pass

    if prompt_override.strip():
        img_prompt = (
            f"Widescreen 16:9 high-craft editorial magazine cover illustration: {prompt_override.strip()} "
            "Bright natural daylight, warm alabaster and forest green editorial palette, vivid focal point that sparks instant curiosity, "
            "clean uncluttered composition, shallow depth of field, strictly ZERO text, ZERO letters, ZERO numbers, ZERO watermarks, ZERO UI screenshots."
        )
    else:
        context_line = f"Core story theme: {topic}. Context: {summary}." if summary else f"Core story theme: {topic}."
        extra_line = f" Specific visual cue: {custom_note}." if custom_note else ""
        img_prompt = (
            f"Widescreen 16:9 high-craft editorial magazine cover art. {style_dir}; {pillar_mood}. "
            f"Invent one vivid, clever, unmistakable physical visual metaphor for this exact story (never a generic plain laptop desk): {context_line}{extra_line} "
            "Bright airy natural daylight, warm off-white #f6f6f3 base with rich forest green #1f4a2c and warm amber/terracotta accents, "
            "strong single focal silhouette that immediately invites clicking, shallow depth of field, "
            "strictly ZERO text, ZERO Chinese or English letters, ZERO numbers, ZERO watermarks, no dark neon cyberpunk."
        )
    vid_prompt = (
        "Slow, silky-smooth editorial camera dolly-in with gentle natural morning sunlight shifting across the scene, "
        "subtle ambient motion and soft shadow drift, calm luxury documentary film aesthetic with gentle natural room tone, steady framing, no text, no abrupt cuts."
    )
    return img_prompt, vid_prompt


def _extract_file_from_gflow(out: str, fallback_file: Path, scan_dir: Path | None = None, exts: tuple[str, ...] = (".png", ".jpg", ".jpeg", ".webp", ".mp4")) -> Path | None:
    if fallback_file.is_file() and fallback_file.stat().st_size > 2048:
        return fallback_file
    if scan_dir and scan_dir.is_dir():
        cands = [p for p in sorted(scan_dir.iterdir()) if p.is_file() and p.suffix.lower() in exts and p.stat().st_size > 2048]
        if cands:
            return cands[0]
    for line in reversed((out or "").splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        data = parse_json_maybe(line)
        if not isinstance(data, dict):
            continue
        for k in ("file", "path", "out_file", "video_path", "image_path"):
            v = data.get(k)
            if isinstance(v, str) and Path(v).is_file():
                return Path(v)
        for k in ("files", "paths", "images", "videos"):
            lst = data.get(k)
            if isinstance(lst, list):
                for item in lst:
                    cand = item if isinstance(item, str) else (item.get("path") or item.get("file") if isinstance(item, dict) else "")
                    if cand and Path(cand).is_file():
                        return Path(cand)
    return None


def _vertex_targets() -> list[dict]:
    targets: list[dict] = []
    seen: set[tuple[str, str]] = set()
    if VERTEX_POOL_FILE.is_file():
        try:
            for entry in json.loads(VERTEX_POOL_FILE.read_text(encoding="utf-8")):
                if not isinstance(entry, dict):
                    continue
                proj = str(entry.get("project") or "").strip()
                kf = str(entry.get("api_key_file") or "").strip()
                if proj and kf:
                    kp = Path(kf) if Path(kf).is_absolute() else (VERTEX_POOL_FILE.parent / kf)
                    if kp.is_file():
                        k = kp.read_text(encoding="utf-8").strip()
                        if k and (proj, "apikey") not in seen:
                            seen.add((proj, "apikey"))
                            targets.append({"label": str(entry.get("label") or proj), "project": proj, "mode": "apikey", "key": k})
        except Exception:
            pass
    for c in (os.environ.get("ULTRA1_ADC_PATH", ""), "/etc/ultra-cloud/ultra1-adc.json"):
        if c and Path(c).is_file() and (VERTEX_PROJECT, "adc") not in seen:
            seen.add((VERTEX_PROJECT, "adc"))
            targets.append({"label": f"adc:{VERTEX_PROJECT}", "project": VERTEX_PROJECT, "mode": "adc", "adc_path": c})
            break
    return targets


def _adc_bearer(adc_path: str) -> str:
    adc = json.loads(Path(adc_path).read_text(encoding="utf-8"))
    body = urllib.parse.urlencode({
        "client_id": adc["client_id"],
        "client_secret": adc["client_secret"],
        "refresh_token": adc["refresh_token"],
        "grant_type": "refresh_token",
    }).encode("utf-8")
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=body, method="POST")
    with urllib.request.urlopen(req, timeout=25) as r:
        return str(json.loads(r.read().decode("utf-8")).get("access_token") or "")


def generate_vertex_cover_image(
    prompt: str,
    dst: Path,
    run_num: int = 0,
    model: str = VERTEX_IMAGE_MODEL,
    aspect: str = "16:9",
    image_size: str = "1K",
    timeout: int = 120,
) -> dict:
    """Generate 16:9 editorial cover directly via Vertex AI API (dual-project pool, zero Flow browser wind-control)."""
    targets = _vertex_targets()
    if not targets:
        raise RuntimeError("No Vertex AI credentials found for image generation")
    payload = json.dumps({
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseModalities": ["IMAGE"],
            "imageConfig": {"aspectRatio": aspect, "imageSize": image_size},
        },
    }, ensure_ascii=False).encode("utf-8")
    backoffs = [4, 10, 22, 45]
    last_err = ""
    t0 = time.monotonic()

    for rnd in range(len(backoffs) + 1):
        transient = False
        for tgt in targets:
            proj = tgt["project"]
            url = f"https://aiplatform.googleapis.com/v1/projects/{proj}/locations/global/publishers/google/models/{model}:generateContent"
            hdrs = {"Content-Type": "application/json"}
            if tgt["mode"] == "apikey":
                hdrs["X-goog-api-key"] = tgt["key"]
            else:
                hdrs["Authorization"] = f"Bearer {_adc_bearer(tgt['adc_path'])}"
                hdrs["x-goog-user-project"] = proj
            req = urllib.request.Request(url, data=payload, headers=hdrs, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    resp = json.loads(r.read().decode("utf-8"))
                img_bytes = b""
                mime_type = ""
                for cand in (resp.get("candidates") or []):
                    for part in (cand.get("content") or {}).get("parts") or []:
                        inline = part.get("inlineData") or part.get("inline_data") or {}
                        if inline.get("data"):
                            img_bytes = base64.b64decode(inline["data"])
                            mime_type = str(inline.get("mimeType") or inline.get("mime_type") or "image/png")
                            break
                    if img_bytes:
                        break
                if len(img_bytes) < 2048:
                    raise RuntimeError("Vertex AI image response contained no valid image payload")
                dst.parent.mkdir(parents=True, exist_ok=True)
                tmp = dst.with_suffix(dst.suffix + f".tmp.{os.getpid()}")
                out_bytes = img_bytes
                if dst.suffix.lower() == ".png" and not img_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
                    try:
                        import io
                        from PIL import Image
                        buf = io.BytesIO()
                        Image.open(io.BytesIO(img_bytes)).save(buf, format="PNG")
                        out_bytes = buf.getvalue()
                        mime_type = "image/png"
                    except Exception:
                        pass
                tmp.write_bytes(out_bytes)
                tmp.replace(dst)
                um = resp.get("usageMetadata") or {}
                elapsed = round(time.monotonic() - t0, 2)
                # Empirical Vertex AI Nano Banana 2.1 cost (~$0.0666/image at 1K; log tokens too)
                row = {
                    "ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                    "run_number": run_num,
                    "provider": "vertex",
                    "project": proj,
                    "label": tgt["label"],
                    "model": model,
                    "aspect": aspect,
                    "image_size": image_size,
                    "mime": mime_type,
                    "bytes": len(img_bytes),
                    "prompt_tokens": int(um.get("promptTokenCount") or 0),
                    "output_tokens": int(um.get("candidatesTokenCount") or 0),
                    "thought_tokens": int(um.get("thoughtsTokenCount") or 0),
                    "elapsed_sec": elapsed,
                    "est_cost_usd": 0.0666,
                }
                try:
                    VERTEX_IMG_LOG.parent.mkdir(parents=True, exist_ok=True)
                    with VERTEX_IMG_LOG.open("a", encoding="utf-8") as f:
                        f.write(json.dumps(row, ensure_ascii=False) + "\n")
                except Exception:
                    pass
                return row
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="ignore")[:320]
                last_err = f"Vertex image HTTP {exc.code} ({tgt['label']}): {detail}"
                if exc.code in (429, 500, 502, 503, 504):
                    transient = True
                    continue
                raise RuntimeError(last_err) from exc
            except Exception as exc:
                last_err = f"Vertex image err ({tgt['label']}): {str(exc)[:220]}"
                transient = True
                continue
        if transient and rnd < len(backoffs):
            time.sleep(backoffs[rnd] + random.uniform(0.5, 2.0))
            continue
        break
    raise RuntimeError(last_err or "Vertex AI image generation failed")


def run_flow_boost(
    run_num: int,
    custom_note: str = "",
    image_model: str = "nano2.1",
    video_model: str = "omni-1.2-flash",
    duration: int = 8,
    engine: str = "vertex",
    skip_video: bool = False,
    publish: bool = False,
    prompt_override: str = "",
) -> dict:
    tag = f"R{run_num:02d}"
    img_prompt, vid_prompt = build_prompts(run_num, custom_note, prompt_override=prompt_override)
    use_vertex = (engine == "vertex" and bool(_vertex_targets()))
    use_feimu = (not use_vertex) and (engine == "feimu" and feimu_flow.is_configured())
    active_engine = "vertex" if use_vertex else ("feimu" if use_feimu else "gflow")
    credits_before = read_credits(active_engine)
    if not skip_video:
        push_job_update(run_num, {"status": "running", "message": "Vertex API 封面 + 飞幕短片渲染中"})

    (BOX_FOLDER / "图卡").mkdir(parents=True, exist_ok=True)
    (BOX_FOLDER / "视频").mkdir(parents=True, exist_ok=True)
    img_dst = BOX_FOLDER / "图卡" / f"{tag}-flow-concept.png"
    vid_dst = BOX_FOLDER / "视频" / f"{tag}-flow-omni12.mp4"

    result: dict = {
        "run_number": run_num,
        "engine": active_engine,
        "image_model": f"{VERTEX_IMAGE_MODEL} (Vertex AI)" if use_vertex else ("Nano Banana 2.1 (Flow)" if use_feimu else image_model),
        "video_model": "Omni 1.2 Flash (Flow)" if (use_feimu or (use_vertex and not skip_video)) else video_model,
        "credits_before": credits_before,
        "image_ok": False,
        "video_ok": False,
        "errors": [],
    }

    if use_vertex:
        try:
            v_res = generate_vertex_cover_image(img_prompt, img_dst, run_num=run_num, model=VERTEX_IMAGE_MODEL, aspect="16:9", image_size="1K")
            result["image_ok"] = img_dst.is_file() and img_dst.stat().st_size > 2048
            if result["image_ok"]:
                result["image_path"] = str(img_dst)
                result["image_bytes"] = img_dst.stat().st_size
                result["vertex_project"] = v_res.get("project", "")
                result["vertex_elapsed_sec"] = v_res.get("elapsed_sec", 0.0)
                result["est_cost_usd"] = v_res.get("est_cost_usd", 0.0666)
        except Exception as exc:
            result["errors"].append(f"vertex image failed: {str(exc)[:220]}")
        if not result["image_ok"] and feimu_flow.is_configured():
            try:
                res_i = feimu_flow.generate_image(img_prompt, img_dst, aspect="16:9", model=image_model, timeout=1800, quiet=True)
                result["image_ok"] = img_dst.is_file() and img_dst.stat().st_size > 2048
                if result["image_ok"]:
                    result["engine"] = "feimu-fallback"
                    result["image_model"] = "Nano Banana 2.1 (Flow fallback)"
                    result["image_path"] = str(img_dst)
                    result["image_bytes"] = img_dst.stat().st_size
                    result["image_job_id"] = res_i.get("job_id", "")
            except Exception as exc:
                result["errors"].append(f"feimu fallback failed: {str(exc)[:220]}")
        if not skip_video and feimu_flow.is_configured():
            try:
                res_v = feimu_flow.generate_video(
                    vid_prompt if result["image_ok"] else f"{img_prompt} {vid_prompt}",
                    vid_dst,
                    frame=str(img_dst) if result["image_ok"] else None,
                    duration=duration,
                    aspect="16:9",
                    timeout=600,
                    quiet=True,
                )
                if vid_dst.is_file() and vid_dst.stat().st_size > 10000:
                    result["video_ok"] = True
                    result["video_path"] = str(vid_dst)
                    result["video_bytes"] = vid_dst.stat().st_size
                    result["video_job_id"] = res_v.get("job_id", "")
                    result["video_drive_url"] = upload_drive(vid_dst, vid_dst.name)
            except Exception as exc:
                result["errors"].append(f"feimu video failed: {str(exc)[:220]}")
    elif use_feimu:
        last_img_err = ""
        for _attempt in range(2):
            try:
                res_i = feimu_flow.generate_image(img_prompt, img_dst, aspect="16:9", model=image_model, timeout=1800, quiet=True)
                result["image_ok"] = img_dst.is_file() and img_dst.stat().st_size > 2048
                if result["image_ok"]:
                    result["image_path"] = str(img_dst)
                    result["image_bytes"] = img_dst.stat().st_size
                    result["image_job_id"] = res_i.get("job_id", "")
                    last_img_err = ""
                    break
            except Exception as exc:
                last_img_err = f"feimu image failed: {str(exc)[:220]}"
                if _attempt == 0 and any(k in last_img_err.lower() for k in ("overlay", "backdrop", "unexpected", "timeout", "退出码 23", "退出码 1")):
                    time.sleep(12)
                    continue
                break
        if last_img_err:
            result["errors"].append(last_img_err)
        if not result["image_ok"] and _vertex_targets():
            try:
                v_res = generate_vertex_cover_image(img_prompt, img_dst, run_num=run_num, model=VERTEX_IMAGE_MODEL, aspect="16:9", image_size="1K")
                result["image_ok"] = img_dst.is_file() and img_dst.stat().st_size > 2048
                if result["image_ok"]:
                    result["engine"] = "vertex-fallback"
                    result["image_model"] = f"{VERTEX_IMAGE_MODEL} (Vertex AI fallback)"
                    result["image_path"] = str(img_dst)
                    result["image_bytes"] = img_dst.stat().st_size
                    result["vertex_project"] = v_res.get("project", "")
                    result["vertex_elapsed_sec"] = v_res.get("elapsed_sec", 0.0)
                    result["est_cost_usd"] = v_res.get("est_cost_usd", 0.0666)
            except Exception as exc:
                result["errors"].append(f"vertex fallback failed: {str(exc)[:220]}")

        if not skip_video:
            try:
                res_v = feimu_flow.generate_video(
                    vid_prompt if result["image_ok"] else f"{img_prompt} {vid_prompt}",
                    vid_dst,
                    frame=str(img_dst) if result["image_ok"] else None,
                    duration=duration,
                    aspect="16:9",
                    timeout=600,
                    quiet=True,
                )
                if vid_dst.is_file() and vid_dst.stat().st_size > 10000:
                    result["video_ok"] = True
                    result["video_path"] = str(vid_dst)
                    result["video_bytes"] = vid_dst.stat().st_size
                    result["video_job_id"] = res_v.get("job_id", "")
                    result["video_drive_url"] = upload_drive(vid_dst, vid_dst.name)
            except Exception as exc:
                result["errors"].append(f"feimu video failed: {str(exc)[:220]}")
    else:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            tmp_img = td_p / f"{tag}-flow-concept.png"
            rc_i, out_i, err_i = run_cmd(
                [
                    "gflow", "image", "t2i", img_prompt,
                    "--model", image_model, "--aspect", "16:9", "-n", "1",
                    "--project-name", f"InspirationBox-{tag}",
                    "--out", str(td_p), "--json",
                ],
                timeout=300,
            )
            got_img = _extract_file_from_gflow(out_i, tmp_img, scan_dir=td_p, exts=(".png", ".jpg", ".jpeg", ".webp"))
            if rc_i == 0 and got_img and got_img.is_file():
                shutil.copy2(got_img, img_dst)
                result["image_ok"] = True
                result["image_path"] = str(img_dst)
                result["image_bytes"] = img_dst.stat().st_size
            else:
                result["errors"].append(f"image failed (rc={rc_i}): {(err_i or out_i)[-220:]}")

            if not skip_video:
                tmp_vid = Path(td) / f"{tag}-flow-omni12.mp4"
                if result["image_ok"]:
                    v_cmd = [
                        "gflow", "video", "i2v",
                        "--initial-frame", str(img_dst), vid_prompt,
                        "--model", video_model, "--duration", str(duration), "--aspect", "16:9",
                        "--max-credits", "200",
                        "--project-name", f"InspirationBox-{tag}",
                        "--out-file", str(tmp_vid), "--json",
                    ]
                else:
                    v_cmd = [
                        "gflow", "video", "t2v", f"{img_prompt} {vid_prompt}",
                        "--model", video_model, "--duration", str(duration), "--aspect", "16:9",
                        "--max-credits", "200",
                        "--project-name", f"InspirationBox-{tag}",
                        "--out-file", str(tmp_vid), "--json",
                    ]
                rc_v, out_v, err_v = run_cmd(v_cmd, timeout=540)
                got_vid = _extract_file_from_gflow(out_v, tmp_vid)
                if (rc_v != 0 or not got_vid) and result["image_ok"]:
                    rc_v2, out_v2, err_v2 = run_cmd(
                        [
                            "gflow", "video", "t2v", f"{img_prompt} {vid_prompt}",
                            "--model", video_model, "--duration", str(duration), "--aspect", "16:9",
                            "--max-credits", "200",
                            "--project-name", f"InspirationBox-{tag}-t2v",
                            "--out-file", str(tmp_vid), "--json",
                        ],
                        timeout=540,
                    )
                    got_vid = _extract_file_from_gflow(out_v2, tmp_vid)
                    if rc_v2 != 0 or not got_vid:
                        result["errors"].append(f"video i2v={err_v[:100]} t2v={err_v2[:120]}")
                if got_vid and got_vid.is_file() and got_vid.stat().st_size > 10000:
                    shutil.copy2(got_vid, vid_dst)
                    result["video_ok"] = True
                    result["video_path"] = str(vid_dst)
                    result["video_bytes"] = vid_dst.stat().st_size
                    result["video_drive_url"] = upload_drive(vid_dst, vid_dst.name)

    if skip_video and vid_dst.is_file() and vid_dst.stat().st_size > 10000:
        result["video_ok"] = True
        result["video_path"] = str(vid_dst)
        result["video_bytes"] = vid_dst.stat().st_size

    credits_after = read_credits(active_engine)
    result["credits_after"] = credits_after
    if credits_before is not None and credits_after is not None:
        result["credits_used"] = max(0, credits_before - credits_after)
    result["updated_at"] = dt.datetime.now(TZ).isoformat(timespec="seconds")

    manifest = {}
    if MANIFEST_PATH.is_file():
        try:
            manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}
    prev = manifest.get(str(run_num)) if isinstance(manifest.get(str(run_num)), dict) else {}
    if skip_video and prev.get("video_drive_url") and not result.get("video_drive_url"):
        result["video_drive_url"] = prev["video_drive_url"]
    if prev.get("credits_used") and skip_video and result.get("credits_used") is not None:
        result["credits_used_total"] = int(prev["credits_used"]) + int(result["credits_used"])
    manifest[str(run_num)] = result
    MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    ok = result["image_ok"] or result["video_ok"]
    summary_msg = (
        f"已产出概念图{' + Omni 1.2 Flash 短片' if result['video_ok'] else ''}"
        + (f"（消耗 {result['credits_used']} 点）" if result.get("credits_used") is not None else "")
    ) if ok else f"生成失败：{'; '.join(result['errors'])[:100]}"
    push_job_update(run_num, {
        "status": "ready" if ok else "failed",
        "image_file": f"r{run_num:02d}-flow-img-01.webp" if result["image_ok"] else "",
        "video_file": f"r{run_num:02d}-flow-omni12.mp4" if result["video_ok"] else "",
        "credits_used": result.get("credits_used"),
        "message": summary_msg,
    })

    if publish and ok:
        run_cmd([sys.executable, str(Path(__file__).resolve().parent / "surprise_loop.py"), "publish"], timeout=240)
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="Run Flow (Nano Banana 2.1 + Omni 1.2 Flash) visual boost for Inspiration Box.")
    ap.add_argument("--run", type=int, required=True)
    ap.add_argument("--note", default="")
    ap.add_argument("--prompt", default="", help="Override full editorial cover image prompt")
    ap.add_argument("--engine", default="vertex", choices=("vertex", "feimu", "gflow"))
    ap.add_argument("--image-model", default="nano2.1")
    ap.add_argument("--video-model", default="omni-1.2-flash")
    ap.add_argument("--duration", type=int, default=8)
    ap.add_argument("--skip-video", action="store_true")
    ap.add_argument("--publish", action="store_true")
    args = ap.parse_args()
    res = run_flow_boost(
        args.run, custom_note=args.note,
        image_model=args.image_model, video_model=args.video_model,
        duration=args.duration, engine=args.engine,
        skip_video=args.skip_video, publish=args.publish,
        prompt_override=args.prompt,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if (res["image_ok"] or res["video_ok"]) else 1


if __name__ == "__main__":
    sys.exit(main())
