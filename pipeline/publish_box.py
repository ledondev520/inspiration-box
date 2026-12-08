#!/usr/bin/env python3
"""Build manifest + stage media + extract video posters/durations from Obsidian 00-每日惊喜盒 and rsync to VPS."""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import datetime as dt
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import publish_extras  # type: ignore
import publish_gpu_lab  # type: ignore
import publish_precompute  # type: ignore

try:
    import box_content_hygiene as _hygiene  # type: ignore
except Exception:
    _hygiene = None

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
MASTER_META_PATH = KIT_DIR / "box_master_notebook.json"
STARMAP_HTML_PATH = BOX_FOLDER / "原型" / "00-全库GPU语义星图.html"
STARMAP_JSON_PATH = KIT_DIR / "colab_starmap_out" / "starmap_result.json"
CLIPS_INDEX_PATH = KIT_DIR / "colab_oss_media_out" / "clips_index.json"
WAVE1_R03_CLIPS_PATH = KIT_DIR / "colab_oss_media_out" / "audio" / "colab-oss-r03-clips-manifest.json"
GPU_LEDGER_PATH = KIT_DIR / "colab_gpu_ledger.json"
EVAL_RESULTS_DIR = KIT_DIR / "colab_oss_eval_results"
MEDIA_OUT_DIR = KIT_DIR / "colab_oss_media_out"
LORA_WEIGHT_PATH = KIT_DIR / "models" / "box-daylight-editorial-lora.safetensors"
WEEKLY_EVO_PATH = KIT_DIR / "weekly_evolution_latest.json"
VLM_OUT_DIR = KIT_DIR / "colab_vlm_out"
STAGE_DIR = KIT_DIR / "box-stage"
VIDEO_CACHE_DIR = KIT_DIR / "box-media-cache"
COLD_INDEX_PATH = KIT_DIR / "cold_media_index.json"
REMOTE_HOST = os.environ.get("SBOX_REMOTE_HOST", "box-vps")
REMOTE_DIR = os.environ.get("SBOX_REMOTE_DIR", "/var/lib/surprise-box/published")
LOCAL_PUBLISH = os.environ.get("SBOX_LOCAL_PUBLISH", "").strip().lower() in ("1", "true", "yes")
OFFLOAD_COLD = os.environ.get("SBOX_OFFLOAD_COLD", "1").strip().lower() not in ("0", "false", "no")
KEEP_HOT_MP3_RUNS = int(os.environ.get("SBOX_KEEP_HOT_MP3_RUNS", "30"))
KEEP_HOT_VIDEO_RUNS = int(os.environ.get("SBOX_KEEP_HOT_VIDEO_RUNS", "3"))
DRIVE_MEDIA_REMOTE = os.environ.get("SBOX_DRIVE_MEDIA_REMOTE", "gdrive:ai-workspace/surprise-box-media").strip().rstrip("/")
COLD_ALWAYS_EXTS = frozenset({".pptx", ".pdf"})

META_PREFIXES = publish_precompute.META_PREFIXES
split_frontmatter = publish_precompute.split_frontmatter
extract_summary = publish_precompute.extract_summary


def find_vault_file(rel_or_hint: str) -> Path | None:
    if not rel_or_hint:
        return None
    p = Path(rel_or_hint)
    if p.is_absolute() and p.is_file():
        return p
    for base in (VAULT_ROOT, BOX_FOLDER):
        cand = base / rel_or_hint
        if cand.is_file():
            return cand
    return None


_RUN_TAG_RE = publish_precompute._RUN_TAG_RE
FolderRunIndex = publish_precompute.FolderRunIndex


def find_by_run_pattern(folder: Path, run_num: int, suffix: str) -> list[Path]:
    if not folder.is_dir():
        return []
    suf = suffix.lower()
    return [
        p for p in sorted(folder.iterdir())
        if p.is_file() and p.suffix.lower() == suf
        and any(int(m.group(1)) == run_num for m in _RUN_TAG_RE.finditer(p.name.lower()))
    ]


DURATION_CACHE_PATH = VIDEO_CACHE_DIR / "durations.json"
LQIP_CACHE_PATH = VIDEO_CACHE_DIR / "lqip_cache.json"
_DURATION_CACHE: dict[str, Any] | None = None
_DURATION_DIRTY = False
_DURATION_LOCK = threading.Lock()


def _get_duration_cache() -> dict[str, Any]:
    global _DURATION_CACHE
    if _DURATION_CACHE is None:
        try:
            _DURATION_CACHE = json.loads(DURATION_CACHE_PATH.read_text(encoding="utf-8")) if DURATION_CACHE_PATH.exists() else {}
        except Exception:
            _DURATION_CACHE = {}
    return _DURATION_CACHE


def flush_duration_cache() -> None:
    global _DURATION_DIRTY
    with _DURATION_LOCK:
        if not _DURATION_DIRTY or _DURATION_CACHE is None:
            return
        VIDEO_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        publish_precompute.write_bytes_if_changed(
            DURATION_CACHE_PATH,
            (json.dumps(_DURATION_CACHE, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        )
        _DURATION_DIRTY = False


def probe_media_info(media_path: Path) -> tuple[int, int, int]:
    global _DURATION_DIRTY
    if not media_path.is_file():
        return 0, 0, 0
    with _DURATION_LOCK:
        cache = _get_duration_cache()
        dur, w, h, dirty = publish_precompute.probe_media_meta(media_path, cache)
        if dirty:
            _DURATION_DIRTY = True
        return dur, w, h


def probe_duration_sec(media_path: Path) -> int:
    return probe_media_info(media_path)[0]


def ensure_video_poster(video_path: Path, run_num: int) -> Path | None:
    VIDEO_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    dur = probe_duration_sec(video_path)
    seek = "3.5" if dur >= 8 else "1.0"
    webp = publish_extras.ensure_poster_webp(video_path, VIDEO_CACHE_DIR / f"r{run_num:02d}-poster.webp", seek=seek, duration_sec=dur)
    if webp:
        return webp
    poster = VIDEO_CACHE_DIR / f"r{run_num:02d}-poster.jpg"
    return poster if (poster.is_file() and poster.stat().st_size > 2048) else None


def pull_drive_video(rclone_spec: str, run_num: int) -> Path | None:
    VIDEO_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached = VIDEO_CACHE_DIR / f"r{run_num:02d}-video.mp4"
    if cached.is_file() and cached.stat().st_size > 10240:
        return cached
    rclone_bin = shutil.which("rclone")
    if not rclone_bin:
        return None
    tmp = cached.with_suffix(".mp4.part")
    try:
        res = subprocess.run([rclone_bin, "copyto", rclone_spec, str(tmp)], capture_output=True, text=True, timeout=180)
        if res.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 10240:
            os.replace(tmp, cached)
            return cached
    except Exception as exc:
        sys.stderr.write(f"[publish] rclone failed for {rclone_spec}: {exc}\n")
    tmp.unlink(missing_ok=True)
    return None


def load_visuals_map() -> dict:
    if not VISUALS_PATH.exists():
        return {}
    try:
        data = json.loads(VISUALS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


parse_inline_visual = publish_precompute.parse_inline_visual
auto_visual_fallback = publish_precompute.auto_visual_fallback


def _sanitize_visual(vis: dict, topic: str) -> dict:
    return publish_precompute.sanitize_visual(vis, _hygiene)


def stage_image(src: Path, media_dir: Path, stem: str) -> str:
    return publish_extras.stage_image_fast(src, media_dir, stem, copy_if_changed)


def stage_audio(src: Path, media_dir: Path, out_name: str) -> str:
    """Optimize >3.5MB speech MP3s to 64kbps mono in web stage (2x faster mobile start) while leaving Obsidian originals untouched."""
    dst = media_dir / out_name
    ffmpeg = shutil.which("ffmpeg")
    st = src.stat()
    if ffmpeg and st.st_size > 3_500_000 and src.suffix.lower() == ".mp3":
        dur = probe_duration_sec(src)
        # Only re-encode if source bitrate is materially above ~76 kbps (e.g. legacy 128 kbps MP3)
        if dur <= 0 or (st.st_size * 8 / max(dur, 1)) > 76_000:
            VIDEO_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cached = VIDEO_CACHE_DIR / f"{Path(out_name).stem}-64k.mp3"
            if not cached.is_file() or int(cached.stat().st_mtime) != int(st.st_mtime) or cached.stat().st_size < 10_000:
                tmp = cached.with_suffix(".tmp.mp3")
                res = subprocess.run(
                    [ffmpeg, "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "24000", "-codec:a", "libmp3lame", "-b:a", "64k", str(tmp)],
                    capture_output=True, text=True, timeout=120,
                )
                if res.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 10_000:
                    os.utime(tmp, (st.st_atime, st.st_mtime))
                    os.replace(tmp, cached)
                else:
                    tmp.unlink(missing_ok=True)
            if cached.is_file() and cached.stat().st_size > 10_000:
                copy_if_changed(cached, dst)
                return out_name
    copy_if_changed(src, dst)
    return out_name


clean_flashcard_text = publish_extras.clean_flashcard_text
clean_flashcards_payload = publish_extras.clean_flashcards_payload


def load_master_notebook() -> dict | None:
    return publish_extras.load_master_notebook(MASTER_META_PATH)


def load_starmap_meta() -> dict | None:
    if not STARMAP_HTML_PATH.is_file():
        return None
    info: dict = {
        "url": "/box/starmap.html",
        "file": "starmap.html",
        "available": True,
        "updated_at": dt.datetime.fromtimestamp(STARMAP_HTML_PATH.stat().st_mtime, TZ).isoformat(timespec="seconds"),
    }
    if STARMAP_JSON_PATH.is_file():
        try:
            d = json.loads(STARMAP_JSON_PATH.read_text(encoding="utf-8"))
            meta = d.get("meta") if isinstance(d, dict) else None
            if isinstance(meta, dict):
                info["note_count"] = int(meta.get("total_notes", 0))
                info["cluster_count"] = int(meta.get("cluster_count", 0))
                info["gpu_name"] = str(meta.get("gpu_name", ""))
                info["model"] = str(meta.get("model", ""))
                if meta.get("generated_at"):
                    info["updated_at"] = str(meta["generated_at"])
        except Exception:
            pass
    return info


def _audio_priority_key(path: Path) -> tuple[int, int, int]:
    """Prefer native NotebookLM long podcasts over short editorial TTS fallbacks."""
    stem = path.stem.lower()
    is_editorial = any(tok in stem for tok in ("编辑", "听读", "朗读", "讲读", "讲解视频原声", "配乐"))
    is_nlm_named = ("-nlm-" in stem) or (stem.endswith("-播客") and not is_editorial)
    dur = probe_duration_sec(path)
    sz = path.stat().st_size if path.is_file() else 0
    return (1 if (is_nlm_named and dur >= 240) else 0, 0 if is_editorial else 1, dur or (sz // 8000))


def _is_audio_clip(path: Path) -> bool:
    low = path.stem.lower()
    return any(tok in low for tok in ("-clip-", "_clip_", "clip-", "切片", "高光"))


def _read_json_safe(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _fmt_mmss(sec: float | int | None, raw_ts: str = "") -> str:
    if isinstance(sec, (int, float)) and sec >= 0:
        total = int(round(sec))
        return f"{total // 60:02d}:{total % 60:02d}"
    m = re.match(r"^(?:(\d+):)?(\d{1,2}):(\d{1,2})", str(raw_ts or "").strip())
    if m:
        hh, mm, ss = int(m.group(1) or 0), int(m.group(2)), int(m.group(3))
        return f"{hh * 60 + mm:02d}:{ss:02d}"
    return ""


def load_clips_index() -> dict[int, list[dict]]:
    return publish_gpu_lab.load_clips_index(CLIPS_INDEX_PATH, WAVE1_R03_CLIPS_PATH)


def _ensure_generic_poster(video_path: Path, poster_path: Path) -> Path | None:
    return publish_gpu_lab._ensure_poster(video_path, poster_path)


def load_cold_index() -> dict[str, dict]:
    data = _read_json_safe(COLD_INDEX_PATH)
    if isinstance(data, dict):
        files = data.get("files") if isinstance(data.get("files"), dict) else data
        return {str(k): dict(v) for k, v in files.items() if isinstance(v, dict)}
    return {}


def _merge_cold_index(new_entries: dict[str, dict]) -> None:
    if not new_entries:
        return
    cur = load_cold_index()
    now_iso = dt.datetime.now(TZ).isoformat(timespec="seconds")
    for fname, meta in new_entries.items():
        if isinstance(meta, dict):
            rec = dict(cur.get(fname) or {})
            rec.update(meta)
            rec["file"] = fname
            rec["uploaded_at"] = now_iso
            cur[fname] = rec
    COLD_INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = COLD_INDEX_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"updated_at": now_iso, "files": cur}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, COLD_INDEX_PATH)


def build_gpu_lab_payload(
    items: list[dict],
    media_dir: Path,
    wanted_media: set[str],
    cold_index: dict[str, dict] | None = None,
    cold_updates: dict[str, dict] | None = None,
) -> dict:
    return publish_gpu_lab.build_gpu_lab_payload(
        items, BOX_FOLDER, media_dir, wanted_media,
        stage_image, copy_if_changed, probe_duration_sec, load_starmap_meta(),
        eval_dir=EVAL_RESULTS_DIR, media_out_dir=MEDIA_OUT_DIR,
        ledger_path=GPU_LEDGER_PATH, weekly_path=WEEKLY_EVO_PATH,
        vlm_dir=VLM_OUT_DIR, lora_weight_path=LORA_WEIGHT_PATH,
        cold_index=cold_index, cold_updates=cold_updates, cache_dir=VIDEO_CACHE_DIR,
    )


def copy_if_changed(src: Path, dst: Path) -> None:
    if dst.is_file():
        s_st, d_st = src.stat(), dst.stat()
        if s_st.st_size == d_st.st_size and int(s_st.st_mtime) == int(d_st.st_mtime):
            if (d_st.st_mode & 0o777) != 0o644:
                os.chmod(dst, 0o644)
            return
    shutil.copy2(src, dst)
    os.chmod(dst, 0o644)


def _is_already_cold(out_name: str, src_size: int, is_hot: bool, cold_index: dict[str, dict]) -> bool:
    if not OFFLOAD_COLD or is_hot:
        return False
    rec = cold_index.get(out_name)
    return isinstance(rec, dict) and int(rec.get("size_bytes") or 0) == src_size and src_size > 0


def build_stage() -> dict:
    if not STATE_PATH.exists():
        raise FileNotFoundError(f"State file not found: {STATE_PATH}")
    state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    runs = list(state.get("runs", []))
    extra_runs = publish_extras.discover_missing_delivered_runs(BOX_FOLDER, runs, split_frontmatter)
    if extra_runs:
        runs = sorted(runs + extra_runs, key=lambda x: int(x.get("run_number") or 0))
    visuals_map = load_visuals_map()
    clips_index = load_clips_index()
    flow_index = _read_json_safe(KIT_DIR / "flow_media_manifest.json") or {}
    cold_index = load_cold_index()
    cold_updates: dict[str, dict] = {}
    prev_manifest = _read_json_safe(STAGE_DIR / "manifest.json")
    prev_gpu_lab = _read_json_safe(STAGE_DIR / "gpu-lab.json")
    lqip_cache: dict[str, str] = _read_json_safe(LQIP_CACHE_PATH) or {}
    if not isinstance(lqip_cache, dict):
        lqip_cache = {}
    lqip_dirty = False

    media_dir = STAGE_DIR / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    wanted_media: set[str] = set()
    wanted_thumbs: set[str] = set()

    # Single-pass O(M) directory index across all vault subfolders
    img_folder = BOX_FOLDER / "图卡"
    audio_folder = BOX_FOLDER / "音频"
    video_folder = BOX_FOLDER / "视频"
    proto_folder = BOX_FOLDER / "原型"
    quiz_folder = BOX_FOLDER / "题库"
    src_folder = BOX_FOLDER / "素材"
    fidx = FolderRunIndex([BOX_FOLDER, img_folder, audio_folder, video_folder, proto_folder, quiz_folder, src_folder])

    all_rns = sorted({int(r.get("run_number") or 0) for r in runs if int(r.get("run_number") or 0) > 0}, reverse=True)
    hot_mp3_runs = set(all_rns[: max(1, KEEP_HOT_MP3_RUNS)])
    hot_vid_runs = set(all_rns[: max(0, KEEP_HOT_VIDEO_RUNS)])

    # Pre-render all-page PDF slide WebPs in parallel (cached in VIDEO_CACHE_DIR/slides/rXX/)
    pdf_tasks: list[tuple[int, Path]] = []
    for r in runs:
        rn = int(r["run_number"])
        pdfs = fidx.find(img_folder, rn, ".pdf")
        if pdfs:
            pdf_tasks.append((rn, pdfs[0]))
    rendered_slides_map = publish_extras.render_slides_batch(pdf_tasks, VIDEO_CACHE_DIR)

    items = []
    for r in runs:
        run_num = int(r["run_number"])
        tag = f"r{run_num:02d}"
        note_path = find_vault_file(r.get("note_path", ""))
        fm, body = {}, ""
        if note_path:
            fm, body = split_frontmatter(note_path.read_text(encoding="utf-8", errors="replace"))

        raw_summary = extract_summary(fm, body)
        raw_topic = fm.get("theme") or r.get("topic", "")
        topic_text = (_hygiene.clean_human_title(raw_topic) if _hygiene else raw_topic) or raw_topic
        summary_text = (_hygiene.clean_human_excerpt(raw_summary, title=topic_text, max_len=180) if _hygiene else raw_summary) or raw_summary
        summary_text = publish_extras.clean_workflow_text(summary_text, is_service=False) or summary_text
        raw_visual = visuals_map.get(str(run_num)) or parse_inline_visual(body) or auto_visual_fallback(r.get("slot", ""), topic_text, summary_text, body)
        visual = _sanitize_visual(raw_visual, topic_text)
        clean_body = re.sub(r"<!--\s*box-visual:\s*\{[\s\S]*?\}\s*-->", "", body).strip()

        artifact_str = str(r.get("extra_artifact", "") or "")
        raw_gs = r.get("google_service") or (visual.get("google_service") if isinstance(visual, dict) else "") or fm.get("google_service", "")
        raw_rw = r.get("reusable_workflow") or (visual.get("reusable_workflow") if isinstance(visual, dict) else "") or fm.get("reusable_workflow", "")
        google_service = publish_extras.clean_workflow_text(raw_gs, is_service=True)
        reusable_workflow = publish_extras.clean_workflow_text(raw_rw, is_service=False)
        if isinstance(visual, dict):
            visual = dict(visual)
            if "google_service" in visual:
                visual["google_service"] = google_service
            if "reusable_workflow" in visual:
                visual["reusable_workflow"] = reusable_workflow
        nb_match = re.search(r"NotebookLM(?:\s*ID)?[:：]\s*([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", artifact_str + "\n" + body, re.IGNORECASE)
        nb_id = r.get("notebook_id") or fm.get("notebook_id") or (nb_match.group(1) if nb_match else "")
        docs_match = re.search(r"(https://docs\.google\.com/document/d/[a-zA-Z0-9_-]+)", artifact_str + "\n" + body)
        docs_url = r.get("docs_url") or fm.get("docs_url") or (docs_match.group(1) if docs_match else "")
        item: dict = {
            "run_number": run_num,
            "day": r.get("day", fm.get("day", "")),
            "slot": r.get("slot", ""),
            "topic": topic_text,
            "timestamp": r.get("timestamp", ""),
            "cost_note": r.get("cost_note", ""),
            "google_service": google_service,
            "reusable_workflow": reusable_workflow,
            "notebook": {"id": nb_id, "url": f"https://notebooklm.google.com/notebook/{nb_id}"} if nb_id else None,
            "docs_url": docs_url,
            "note_path": r.get("note_path", ""),
            "summary": summary_text,
            "visual": visual,
            "read_minutes": max(1, round(len(clean_body) / 480)),
            "markdown": clean_body,
            "canvas": None,
            "audio": None,
            "audio_clips": [],
            "shorts": [],
            "prototype": None,
            "video": None,
            "quiz": None,
            "flashcards": None,
            "images": [],
            "slides": None,
            "flow_media": None,
            "pdf": None,
            "pptx": None,
            "data_table": None,
            "sources": [],
            "video_w": 0,
            "video_h": 0,
        }

        canvas_hits = fidx.find(BOX_FOLDER, run_num, ".canvas")
        if canvas_hits:
            cpath = canvas_hits[0]
            out_name = f"{tag}-mindmap.canvas"
            copy_if_changed(cpath, media_dir / out_name)
            wanted_media.add(out_name)
            try:
                ncount = len(json.loads(cpath.read_text(encoding="utf-8")).get("nodes", []))
            except Exception:
                ncount = 0
            item["canvas"] = {"file": out_name, "name": cpath.name, "node_count": ncount}

        audio_hits = fidx.find(audio_folder, run_num, ".mp3")
        main_audio_hits = sorted((p for p in audio_hits if not _is_audio_clip(p)), key=_audio_priority_key, reverse=True)
        clip_audio_hits = [p for p in audio_hits if _is_audio_clip(p)]
        drive_audio = fm.get("podcast_link", "")
        if not drive_audio:
            m_da = re.search(r"Drive:\s*(https://drive\.google\.com/[^\s|]+)", artifact_str)
            if m_da:
                drive_audio = m_da.group(1)
        primary_audio = main_audio_hits[0] if main_audio_hits else (audio_hits[0] if audio_hits else None)
        audio_out_name = f"{tag}-podcast.mp3"
        if primary_audio:
            aud_dur = probe_duration_sec(primary_audio)
            if _is_already_cold(audio_out_name, primary_audio.stat().st_size, run_num in hot_mp3_runs, cold_index):
                ca = cold_index[audio_out_name]
                item["audio"] = {
                    "file": audio_out_name,
                    "name": primary_audio.name,
                    "duration_sec": aud_dur or int(ca.get("duration_sec") or 0),
                    "size_bytes": int(ca.get("size_bytes") or primary_audio.stat().st_size),
                    "drive_url": drive_audio or str(ca.get("drive_url") or ""),
                }
            else:
                stage_audio(primary_audio, media_dir, audio_out_name)
                wanted_media.add(audio_out_name)
                staged_mp3 = media_dir / audio_out_name
                item["audio"] = {
                    "file": audio_out_name,
                    "name": primary_audio.name,
                    "duration_sec": aud_dur,
                    "size_bytes": staged_mp3.stat().st_size if staged_mp3.is_file() else primary_audio.stat().st_size,
                    "drive_url": drive_audio,
                }
                cold_updates[audio_out_name] = dict(item["audio"])
        elif isinstance(cold_index.get(audio_out_name), dict):
            ca = dict(cold_index[audio_out_name])
            item["audio"] = {
                "file": audio_out_name,
                "name": str(ca.get("name") or audio_out_name),
                "duration_sec": int(ca.get("duration_sec") or 0),
                "size_bytes": int(ca.get("size_bytes") or 0),
                "drive_url": str(ca.get("drive_url") or drive_audio),
            }
        clip_meta_list = clips_index.get(run_num) or []
        if not clip_meta_list:
            per_run_cm = _read_json_safe(audio_folder / f"R{run_num:02d}-clips-manifest.json")
            if isinstance(per_run_cm, dict) and isinstance(per_run_cm.get("clips"), list):
                clip_meta_list = per_run_cm["clips"]
        if not clip_audio_hits and clip_meta_list:
            for cm in clip_meta_list:
                raw_cp = str(cm.get("local_path") or cm.get("obsidian_path") or "")
                cand = Path(raw_cp) if raw_cp else Path("")
                if not (str(cand) and cand.is_file()):
                    cname = Path(raw_cp).name if raw_cp else str(cm.get("name") or cm.get("filename") or "")
                    if cname:
                        for cbase in (audio_folder, MEDIA_OUT_DIR / "audio"):
                            alt = cbase / cname
                            if alt.is_file():
                                cand = alt
                                break
                if str(cand) and cand.is_file():
                    clip_audio_hits.append(cand)
        for idx_c, cpath in enumerate(clip_audio_hits[:6], 1):
            clip_out = f"{tag}-clip-{idx_c:02d}.mp3"
            copy_if_changed(cpath, media_dir / clip_out)
            wanted_media.add(clip_out)
            meta_c = next(
                (m for m in clip_meta_list if m.get("name") == cpath.name or m.get("filename") == cpath.name or int(m.get("index", 0) or 0) == idx_c),
                clip_meta_list[idx_c - 1] if idx_c - 1 < len(clip_meta_list) else {},
            )
            fallback_label = re.sub(r"^R\d+-(?:clip-\d+-?)?", "", cpath.stem, flags=re.IGNORECASE)
            title = str(meta_c.get("title") or meta_c.get("label") or fallback_label or f"高光切片 {idx_c:02d}").strip()
            quote = str(meta_c.get("quote") or meta_c.get("text") or meta_c.get("transcript") or "").strip()
            if _hygiene:
                title = _hygiene.strip_emoji_and_latex(title).strip() or title
                quote = _hygiene.strip_emoji_and_latex(quote).strip()
            s_sec, e_sec = meta_c.get("start_sec"), meta_c.get("end_sec")
            dur = int(round(float(meta_c.get("duration_sec") or (meta_c.get("ffprobe") or {}).get("duration_sec") or probe_duration_sec(cpath))))
            item["audio_clips"].append({
                "index": idx_c, "file": clip_out, "name": cpath.name, "title": title, "label": title, "quote": quote,
                "start_sec": round(float(s_sec), 2) if isinstance(s_sec, (int, float)) else None,
                "end_sec": round(float(e_sec), 2) if isinstance(e_sec, (int, float)) else None,
                "start_ts": _fmt_mmss(s_sec, str(meta_c.get("start_ts") or "")),
                "end_ts": _fmt_mmss(e_sec, str(meta_c.get("end_ts") or "")),
                "duration_sec": dur,
            })

        proto_hits = fidx.find(proto_folder, run_num, ".html")
        if proto_hits:
            ppath = proto_hits[0]
            out_name = f"{tag}-prototype.html"
            copy_if_changed(ppath, media_dir / out_name)
            wanted_media.add(out_name)
            item["prototype"] = {"file": out_name, "name": ppath.name}

        drive_video = fm.get("video_link", "")
        if not drive_video:
            m_dv = re.search(r"(https://drive\.google\.com/file/d/[^\s)]+)", artifact_str)
            if m_dv:
                drive_video = m_dv.group(1)
        video_path = None
        local_vids = [p for p in fidx.find(video_folder, run_num, ".mp4") if not publish_extras.is_flow_asset(p)]
        if local_vids:
            video_path = local_vids[0]
        else:
            m_rc = re.search(r"(ultra\d+:[^\s,)]+\.mp4)", artifact_str + "\n" + body)
            if m_rc:
                video_path = pull_drive_video(m_rc.group(1), run_num)
        video_out_name = f"{tag}-video.mp4"
        if video_path:
            fs_vid = publish_precompute.ensure_mp4_faststart(video_path, VIDEO_CACHE_DIR)
            dur_sec, vw, vh = probe_media_info(fs_vid)
            item["video_w"], item["video_h"] = vw, vh
            if not _is_already_cold(video_out_name, fs_vid.stat().st_size, run_num in hot_vid_runs, cold_index):
                copy_if_changed(fs_vid, media_dir / video_out_name)
                wanted_media.add(video_out_name)
            poster_name = ""
            pfile = ensure_video_poster(fs_vid, run_num)
            if pfile:
                poster_name = f"{tag}-poster{pfile.suffix.lower()}"
                copy_if_changed(pfile, media_dir / poster_name)
                wanted_media.add(poster_name)
            item["video"] = {"file": video_out_name, "poster": poster_name, "duration_sec": dur_sec, "drive_url": drive_video}
            cold_updates[video_out_name] = {**item["video"], "size_bytes": fs_vid.stat().st_size, "video_w": vw, "video_h": vh}
        elif isinstance(cold_index.get(video_out_name), dict):
            cv = dict(cold_index[video_out_name])
            poster_name = str(cv.get("poster") or "")
            for pcand in (VIDEO_CACHE_DIR / f"{tag}-poster.webp", VIDEO_CACHE_DIR / poster_name if poster_name else Path(""), VIDEO_CACHE_DIR / f"{tag}-poster.jpg"):
                if str(pcand) and pcand.is_file():
                    poster_name = publish_extras.stage_image_fast(pcand, media_dir, f"{tag}-poster", copy_if_changed, max_px_override=540, quality_override=75)
                    wanted_media.add(poster_name)
                    break
            item["video_w"], item["video_h"] = int(cv.get("video_w") or 0), int(cv.get("video_h") or 0)
            item["video"] = {"file": video_out_name, "poster": poster_name, "duration_sec": int(cv.get("duration_sec") or 0), "drive_url": str(cv.get("drive_url") or drive_video)}
        elif drive_video:
            item["video"] = {"file": "", "poster": "", "duration_sec": 0, "drive_url": drive_video}

        json_hits = fidx.find(quiz_folder, run_num, ".json") + fidx.find(BOX_FOLDER, run_num, ".json")
        for jpath in json_hits:
            try:
                jdata = json.loads(jpath.read_text(encoding="utf-8"))
            except Exception:
                continue
            if item["flashcards"] is None and ("flashcard" in jpath.name.lower() or (isinstance(jdata, dict) and isinstance(jdata.get("cards"), list))):
                cleaned_fc = clean_flashcards_payload(jdata)
                if cleaned_fc:
                    out_name = f"{tag}-flashcards.json"
                    publish_precompute.write_bytes_if_changed(media_dir / out_name, publish_precompute.compact_json_bytes(cleaned_fc))
                    wanted_media.add(out_name)
                    item["flashcards"] = {"file": out_name, "name": jpath.name, "count": len(cleaned_fc["cards"])}
                    continue
            if item["quiz"] is None and isinstance(jdata, dict) and isinstance(jdata.get("questions"), list):
                out_name = f"{tag}-quiz.json"
                copy_if_changed(jpath, media_dir / out_name)
                wanted_media.add(out_name)
                item["quiz"] = {"file": out_name, "name": jpath.name, "question_count": len(jdata.get("questions", []))}

        for ext_k, ext_s, out_tpl in (("pdf", ".pdf", f"{tag}-slides.pdf"), ("pptx", ".pptx", f"{tag}-slides.pptx")):
            hits = fidx.find(img_folder, run_num, ext_s)
            if hits:
                fp = hits[0]
                sz = fp.stat().st_size
                if not _is_already_cold(out_tpl, sz, False, cold_index):
                    copy_if_changed(fp, media_dir / out_tpl)
                    wanted_media.add(out_tpl)
                item[ext_k] = {"file": out_tpl, "name": fp.name}
                cold_updates[out_tpl] = {**item[ext_k], "size_bytes": sz}
            elif isinstance(cold_index.get(out_tpl), dict):
                item[ext_k] = {"file": out_tpl, "name": str(cold_index[out_tpl].get("name") or out_tpl)}

        slide_pages = rendered_slides_map.get(run_num) or publish_extras.load_cached_slides(run_num, VIDEO_CACHE_DIR)
        item["slides"] = publish_extras.stage_slides_for_item(
            run_num, slide_pages, media_dir, wanted_media, copy_if_changed,
            pdf_file=(item["pdf"]["file"] if item["pdf"] else ""),
            pptx_file=(item["pptx"]["file"] if item["pptx"] else ""),
        )

        img_hits = []
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            img_hits.extend(fidx.find(img_folder, run_num, ext))
        for idx_i, ipath in enumerate(sorted(img_hits), 1):
            if publish_extras.is_flow_asset(ipath):
                continue
            if item["slides"] and publish_extras.is_legacy_slide_preview(ipath):
                continue
            out_name = stage_image(ipath, media_dir, f"{tag}-art-{idx_i:02d}")
            wanted_media.add(out_name)
            label = re.sub(r"^R\d+-", "", ipath.stem, flags=re.IGNORECASE)
            item["images"].append({"file": out_name, "label": label or ipath.stem})

        item["flow_media"] = publish_extras.stage_flow_media_for_item(
            run_num, BOX_FOLDER, media_dir, wanted_media, stage_image, copy_if_changed,
            _ensure_generic_poster, probe_duration_sec, flow_index,
            cold_index=cold_index, cold_updates=cold_updates, cache_dir=VIDEO_CACHE_DIR,
            img_candidates=fidx.all_for_run(img_folder, run_num),
            vid_candidates=fidx.all_for_run(video_folder, run_num),
            skip_cold_copy=(OFFLOAD_COLD and run_num not in hot_vid_runs),
        )
        flow_cover = ""
        if isinstance(item["flow_media"], dict):
            f_imgs = item["flow_media"].get("images") or []
            if f_imgs and isinstance(f_imgs[0], dict) and f_imgs[0].get("file"):
                flow_cover = str(f_imgs[0]["file"])
        vid_poster = str(item["video"].get("poster") or "") if isinstance(item.get("video"), dict) else ""
        item["cover"] = flow_cover or vid_poster
        item["cover_source"] = "flow" if flow_cover else ("video" if vid_poster else "")

        csv_hits = fidx.find(src_folder, run_num, ".csv")
        if csv_hits:
            csvp = csv_hits[0]
            try:
                with csvp.open("r", encoding="utf-8-sig", newline="") as cf:
                    rows = list(csv.reader(cf))
                if len(rows) >= 2:
                    item["data_table"] = {
                        "name": re.sub(r"^R\d+-", "", csvp.stem, flags=re.IGNORECASE),
                        "headers": rows[0][:8],
                        "rows": [row[:8] for row in rows[1:25]],
                    }
            except Exception:
                pass

        for sp in fidx.find(src_folder, run_num, ".md")[:6]:
            _, sbody = split_frontmatter(sp.read_text(encoding="utf-8", errors="replace"))
            item["sources"].append({"title": sp.stem, "markdown": sbody[:18000]})

        items.append(item)

    # Generate 480w WebP cover thumbnails, 24w LQIP data URIs, and cover dimensions in parallel
    cover_targets = [it for it in items if it.get("cover")]
    if cover_targets:
        lqip_lock = threading.Lock()
        def _build_cov(it: dict) -> tuple[dict, dict, str, bool]:
            cpath = media_dir / str(it["cover"])
            with lqip_lock:
                snap = dict(lqip_cache)
            meta_v, tname, dirty_v = publish_precompute.ensure_cover_variants(cpath, media_dir, VIDEO_CACHE_DIR, copy_if_changed, snap)
            if dirty_v:
                with lqip_lock:
                    lqip_cache.update(snap)
            return it, meta_v, tname, dirty_v

        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(cover_targets))) as pool:
            for it, meta_v, tname, dirty_v in pool.map(_build_cov, cover_targets):
                it.update(meta_v)
                if tname:
                    wanted_thumbs.add(tname)
                if dirty_v:
                    lqip_dirty = True
    for it in items:
        it.setdefault("cover_thumb", "")
        it.setdefault("cover_lqip", "")
        it.setdefault("cover_w", 0)
        it.setdefault("cover_h", 0)
        publish_precompute.enrich_item_metadata(it)

    # Build GPU Lab exhibition data & Midterm bundle BEFORE stale cleanup.
    gpu_lab = build_gpu_lab_payload(items, media_dir, wanted_media, cold_index=cold_index, cold_updates=cold_updates)
    if isinstance(prev_gpu_lab, dict):
        gl_hash_cur = publish_precompute.sha256_bytes(publish_precompute.compact_json_bytes({k: v for k, v in gpu_lab.items() if k != "updated_at"}))
        gl_hash_prev = publish_precompute.sha256_bytes(publish_precompute.compact_json_bytes({k: v for k, v in prev_gpu_lab.items() if k != "updated_at"}))
        if gl_hash_cur == gl_hash_prev and prev_gpu_lab.get("updated_at"):
            gpu_lab["updated_at"] = prev_gpu_lab["updated_at"]

    midterm_meta = publish_extras.stage_midterm_bundle(
        BOX_FOLDER, STAGE_DIR, media_dir, wanted_media, len(items),
        stage_audio, stage_image, copy_if_changed, probe_duration_sec,
        items=items,
    )
    if midterm_meta.get("audio") and isinstance(midterm_meta["audio"], dict) and midterm_meta["audio"].get("file"):
        cold_updates[str(midterm_meta["audio"]["file"])] = dict(midterm_meta["audio"])
    elif not midterm_meta.get("audio") and isinstance(cold_index.get("midterm-podcast.mp3"), dict):
        midterm_meta["audio"] = dict(cold_index["midterm-podcast.mp3"])
    publish_precompute.write_bytes_if_changed(
        STAGE_DIR / ".cold_staged_meta.json",
        publish_precompute.compact_json_bytes(cold_updates),
    )

    publish_precompute.cleanup_stale_media(media_dir, wanted_media, wanted_thumbs)

    sm_web_shell = KIT_DIR / "colab_starmap_out" / "starmap.html"
    sm_html_src = sm_web_shell if sm_web_shell.is_file() else STARMAP_HTML_PATH
    if sm_html_src.is_file():
        copy_if_changed(sm_html_src, STAGE_DIR / "starmap.html")
    if STARMAP_JSON_PATH.is_file():
        copy_if_changed(STARMAP_JSON_PATH, STAGE_DIR / "starmap_result.json")
    sm_data_cands = [
        p for p in (
            KIT_DIR / "colab_starmap_out" / "starmap_data.json",
            KIT_DIR / "surprise-box" / "private" / "starmap_data.json",
            BOX_FOLDER / "原型" / "starmap_data.json",
            KIT_DIR / "surprise-box" / "web" / "starmap_data.json",
        )
        if p.is_file()
    ]
    if sm_data_cands:
        copy_if_changed(max(sm_data_cands, key=lambda p: p.stat().st_mtime), STAGE_DIR / "starmap_data.json")
    rag_meta = publish_gpu_lab.stage_vault_rag_bundle(
        STAGE_DIR, copy_if_changed, eval_dir=EVAL_RESULTS_DIR,
        vlm_index_path=VLM_OUT_DIR / "vault_visual_index.json",
        manifest_items=items, gpu_lab=gpu_lab, vault_root=VAULT_ROOT,
    )
    anth_json_src = KIT_DIR / "box_anthology.json"
    anth_html_src = BOX_FOLDER / "原型" / "00-36期灵感盒典藏年鉴.html"
    if anth_json_src.is_file():
        copy_if_changed(anth_json_src, STAGE_DIR / "anthology.json")
    if anth_html_src.is_file():
        copy_if_changed(anth_html_src, STAGE_DIR / "anthology-offline.html")
    publish_precompute.write_bytes_if_changed(
        STAGE_DIR / "gpu-lab.json",
        publish_precompute.compact_json_bytes(gpu_lab),
        precompress=True,
    )

    manifest = {
        "meta": {
            "started_at": state.get("started_at", ""),
            "ends_at": state.get("ends_at", ""),
            "max_runs": int(state.get("max_runs", 36)),
            "progress": len(items),
            "updated_at": dt.datetime.now(TZ).isoformat(timespec="seconds"),
            "master_notebook": load_master_notebook(),
            "midterm": midterm_meta,
            "starmap": gpu_lab.get("starmap"),
            "gpu_lab": {"url": "/box/gpu-lab.html", "available": True, "updated_at": gpu_lab["updated_at"]},
            "ask_vault": {"url": "/box/ask.html", "available": rag_meta["total_docs"] > 0, "total_docs": rag_meta["total_docs"]},
            "anthology": {"url": "/box/anthology.html", "available": (STAGE_DIR / "anthology.json").is_file(), "completed_runs": len(items)},
        },
        "items": items,
    }
    publish_precompute.write_split_artifacts(STAGE_DIR, manifest, items, prev_manifest=prev_manifest)
    flush_duration_cache()
    if lqip_dirty:
        VIDEO_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        publish_precompute.write_bytes_if_changed(LQIP_CACHE_PATH, publish_precompute.compact_json_bytes(lqip_cache))
    return manifest


def _select_cold_media(stage_dir: Path, keep_hot_runs: int) -> list[str]:
    """Return media filenames to offload to 30 TB Drive (.pptx/.pdf, older .mp4 beyond KEEP_HOT_VIDEO_RUNS, older .mp3)."""
    media_dir = stage_dir / "media"
    if not media_dir.is_dir():
        return []
    mpath = stage_dir / "manifest.json"
    hot_runs: set[int] = set()
    hot_vid_runs: set[int] = set()
    if mpath.is_file():
        try:
            items = json.loads(mpath.read_text(encoding="utf-8")).get("items") or []
            rns = sorted({int(it.get("run_number", 0) or 0) for it in items if int(it.get("run_number", 0) or 0) > 0}, reverse=True)
            hot_runs = set(rns[: max(1, keep_hot_runs)])
            hot_vid_runs = set(rns[: max(0, KEEP_HOT_VIDEO_RUNS)])
        except Exception:
            pass
    cold: list[str] = []
    for p in sorted(media_dir.iterdir()):
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        if ext in COLD_ALWAYS_EXTS:
            cold.append(p.name)
            continue
        m = re.match(r"^r(\d{2,4})-", p.name, re.IGNORECASE)
        if ext == ".mp4":
            if not (m and hot_vid_runs and int(m.group(1)) in hot_vid_runs):
                cold.append(p.name)
        elif ext in (".mp3", ".m4a") and m and hot_runs and int(m.group(1)) not in hot_runs:
            cold.append(p.name)
    return cold


def _offload_to_drive(media_dir: Path, cold_names: list[str]) -> bool:
    return publish_extras.offload_to_drive(STAGE_DIR, media_dir, cold_names, DRIVE_MEDIA_REMOTE)


def _check_remote_regression_guard(local_count: int, local_max_run: int, force: bool = False) -> None:
    publish_extras.check_remote_regression_guard(local_count, local_max_run, REMOTE_HOST, REMOTE_DIR, local_publish=LOCAL_PUBLISH, force=force)


def _prune_aged_vault_cold_files(min_age_hours: float = 48.0) -> int:
    return publish_extras.prune_aged_vault_cold_files(BOX_FOLDER, VIDEO_CACHE_DIR, load_cold_index(), TZ, local_publish=LOCAL_PUBLISH, min_age_hours=min_age_hours)


def sync_to_vps(force: bool = False) -> None:
    lock_path = KIT_DIR / ".publish_box.lock"
    with lock_path.open("w") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        local_manifest = _read_json_safe(STAGE_DIR / "manifest.json") or {}
        local_items = local_manifest.get("items") or []
        local_max_run = max((int(it.get("run_number", 0) or 0) for it in local_items if isinstance(it, dict)), default=0)
        _check_remote_regression_guard(len(local_items), local_max_run, force=force)
        exclude_file = STAGE_DIR / ".cold_exclude.txt"
        exclude_args: list[str] = []
        offloaded_names: list[str] = []
        try:
            if OFFLOAD_COLD:
                cold_names = _select_cold_media(STAGE_DIR, KEEP_HOT_MP3_RUNS)
                staged_meta = _read_json_safe(STAGE_DIR / ".cold_staged_meta.json") or {}
                media_dir_stage = STAGE_DIR / "media"
                already_cold, need_upload = publish_extras.plan_cold_uploads(cold_names, media_dir_stage, load_cold_index(), staged_meta)
                uploaded_ok = (not need_upload) or _offload_to_drive(media_dir_stage, need_upload)
                offloaded_names = list(cold_names) if uploaded_ok else list(already_cold)
                if offloaded_names:
                    if uploaded_ok and need_upload:
                        _merge_cold_index(publish_extras.build_cold_merge_entries(need_upload, media_dir_stage, staged_meta, LOCAL_PUBLISH))
                    exclude_file.write_text("\n".join(f"media/{name}" for name in offloaded_names) + "\n", encoding="utf-8")
                    exclude_args = ["--exclude-from", str(exclude_file)]
                    sys.stderr.write(f"[publish] offloaded {len(offloaded_names)} heavy files ({len(need_upload)} uploaded/updated) to {DRIVE_MEDIA_REMOTE}\n")
            dest = f"{REMOTE_DIR}/" if LOCAL_PUBLISH else f"{REMOTE_HOST}:{REMOTE_DIR}/"
            if LOCAL_PUBLISH:
                Path(REMOTE_DIR).mkdir(parents=True, exist_ok=True)
            cmd = publish_precompute.build_rsync_cmd(
                STAGE_DIR, dest, local_publish=LOCAL_PUBLISH, exclude_args=exclude_args,
            )
            subprocess.run(cmd, check=True)
            if LOCAL_PUBLISH and offloaded_names:
                for n in offloaded_names:
                    (STAGE_DIR / "media" / n).unlink(missing_ok=True)
            _prune_aged_vault_cold_files()
        finally:
            exclude_file.unlink(missing_ok=True)
    latest_runs = sorted(
        {int(it.get("run_number", 0) or 0) for it in local_items if isinstance(it, dict) and int(it.get("run_number", 0) or 0) > 0},
        reverse=True,
    )[:2]
    publish_extras.trigger_post_publish_prewarm(KIT_DIR, latest_runs, local_publish=LOCAL_PUBLISH)


def main() -> int:
    publish_precompute.lower_process_priority()
    p = argparse.ArgumentParser(description="Stage and publish 00-每日惊喜盒 to example.com/box/")
    p.add_argument("--stage-only", action="store_true", help="Build local stage without syncing to VPS")
    p.add_argument("--force", action="store_true", help="Bypass remote anti-regression guard (use with care)")
    args = p.parse_args()

    manifest = build_stage()
    count = len(manifest["items"])
    media_files = sorted(p.name for p in (STAGE_DIR / "media").iterdir())
    if args.stage_only:
        print(f"Staged {count} runs -> {STAGE_DIR} (media: {media_files})")
        return 0

    sync_to_vps(force=args.force)
    print(f"Published {count} runs to https://example.com/box/ (media: {media_files})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
