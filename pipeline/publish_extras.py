"""Modular extensions for publish_box.py: all-page PDF slide rendering, Flow/Veo 3.1 media, and Midterm synthesis staging."""

from __future__ import annotations

import ast
import concurrent.futures
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

import publish_precompute  # type: ignore

SLIDE_PREVIEW_RE = re.compile(r"幻灯片第\d+页")
FLOW_TAG_RE = re.compile(r"(?:^|[-_])flow(?:[-_.]|$)", re.IGNORECASE)
MAX_SLIDE_PAGES = 40


def clean_flashcard_text(raw: object) -> str:
    if isinstance(raw, dict) and isinstance(raw.get("flashcardContentBlock"), list):
        raw = " ".join(str(b.get("content") or b.get("text") or "") for b in raw["flashcardContentBlock"] if isinstance(b, dict))
    s = str(raw or "").strip()
    if s.startswith("{") and "flashcardContentBlock" in s:
        try:
            parsed = ast.literal_eval(s)
            if isinstance(parsed, dict) and isinstance(parsed.get("flashcardContentBlock"), list):
                s = " ".join(str(b.get("content") or b.get("text") or "") for b in parsed["flashcardContentBlock"] if isinstance(b, dict))
        except Exception:
            parts = re.findall(r"'(?:content|text)':\s*'([^']+)'", s)
            if parts:
                s = " ".join(parts)
    for _ in range(3):
        s = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", s)
    s = re.sub(r"\\sqrt\{([^{}]+)\}", r"sqrt(\1)", s)
    for k, v in (("\\approx", "≈"), ("\\pm", "±"), ("\\times", "×"), ("\\cdot", "·"), ("\\%", "%"), ("\\le", "<="), ("\\ge", ">="), ("\\rightarrow", "->")):
        s = s.replace(k, v)
    s = s.replace("$", "")
    return re.sub(r"\s+", " ", s).strip()


def clean_flashcards_payload(raw_data: object) -> dict | None:
    raw_cards = raw_data.get("cards") if isinstance(raw_data, dict) else (raw_data if isinstance(raw_data, list) else None)
    if not isinstance(raw_cards, list):
        return None
    cleaned = []
    for c in raw_cards:
        if not isinstance(c, dict):
            continue
        front = clean_flashcard_text(c.get("front") or c.get("question") or "")
        back = clean_flashcard_text(c.get("back") or c.get("answer") or "")
        if front and back:
            cleaned.append({"front": front, "back": back})
    return {"cards": cleaned} if cleaned else None


def load_master_notebook(meta_path: Path) -> dict | None:
    if not meta_path.exists():
        return None
    try:
        d = json.loads(meta_path.read_text(encoding="utf-8"))
        if isinstance(d, dict) and d.get("id"):
            return {
                "id": d["id"],
                "title": d.get("title", "惊喜Box 36期全景总母库"),
                "url": d.get("url") or f"https://notebooklm.google.com/notebook/{d['id']}",
                "source_count": int(d.get("source_count", 0)),
                "labels": d.get("labels", [])[:8],
                "updated_at": d.get("updated_at", ""),
            }
    except Exception:
        pass
    return None


def is_legacy_slide_preview(path: Path) -> bool:
    return bool(SLIDE_PREVIEW_RE.search(path.stem))


def is_flow_asset(path: Path) -> bool:
    return bool(FLOW_TAG_RE.search(path.stem))


def _render_pdf_to_cache(pdf_path: Path, run_num: int, cache_dir: Path) -> list[Path]:
    slides_root = cache_dir / "slides" / f"r{run_num:02d}"
    meta_path = slides_root / ".meta.json"
    cwebp = shutil.which("cwebp")
    fmt = "webp" if cwebp else "jpg"
    st = pdf_path.stat()
    sig = {"size": st.st_size, "mtime": int(st.st_mtime), "name": pdf_path.name, "fmt": fmt}
    if meta_path.is_file():
        try:
            old = json.loads(meta_path.read_text(encoding="utf-8"))
            if old.get("sig") == sig:
                cached_pages = sorted(slides_root.glob(f"page-*.{fmt}"))
                if cached_pages and len(cached_pages) == int(old.get("count", 0)):
                    return cached_pages
        except Exception:
            pass

    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm:
        return []
    slides_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        prefix = Path(td) / "p"
        res = subprocess.run(
            [
                pdftoppm, "-jpeg", "-jpegopt", "quality=88",
                "-r", "125", "-scale-to-x", "1280", "-scale-to-y", "-1",
                "-f", "1", "-l", str(MAX_SLIDE_PAGES),
                str(pdf_path), str(prefix),
            ],
            capture_output=True, text=True, timeout=180,
        )
        if res.returncode != 0:
            return []
        rendered = sorted(Path(td).glob("p-*.jpg"))
        if not rendered:
            return []
        for old_p in list(slides_root.glob("page-*.jpg")) + list(slides_root.glob("page-*.webp")):
            old_p.unlink(missing_ok=True)
        out_paths: list[Path] = []
        for idx, rp in enumerate(rendered, 1):
            if cwebp:
                dst = slides_root / f"page-{idx:02d}.webp"
                rc_w = subprocess.run([cwebp, "-quiet", "-q", "78", "-m", "4", str(rp), "-o", str(dst)], capture_output=True, timeout=30)
                if rc_w.returncode != 0 or not dst.is_file():
                    dst = slides_root / f"page-{idx:02d}.jpg"
                    shutil.copy2(rp, dst)
            else:
                dst = slides_root / f"page-{idx:02d}.jpg"
                shutil.copy2(rp, dst)
            os.chmod(dst, 0o644)
            out_paths.append(dst)
        meta_path.write_text(json.dumps({"sig": sig, "count": len(out_paths)}, ensure_ascii=False) + "\n", encoding="utf-8")
        return out_paths


def stage_image_fast(
    src: Path,
    media_dir: Path,
    stem: str,
    copy_if_changed,
    *,
    max_px_override: int = 0,
    quality_override: int = 0,
) -> str:
    """Convert >40KB PNG/JPEG images to fast mobile WebP (540px posters, 720px covers, 1280px detail art) while leaving sources untouched."""
    cwebp = shutil.which("cwebp")
    sips = shutil.which("sips")
    ffmpeg = shutil.which("ffmpeg")
    st = src.stat()
    is_cover = "-flow-img-" in stem
    is_poster = stem.endswith("-poster")
    max_px = max_px_override or (540 if is_poster else (720 if is_cover else 1280))
    q_val = str(quality_override or (75 if is_poster else (76 if is_cover else 80)))
    min_convert_bytes = 12_000 if is_poster else 40_000
    if (cwebp or ffmpeg) and st.st_size > min_convert_bytes and src.suffix.lower() in (".png", ".jpg", ".jpeg"):
        out_name = f"{stem}.webp"
        dst = media_dir / out_name
        if dst.is_file() and int(dst.stat().st_mtime) == int(st.st_mtime) and dst.stat().st_size > 1024:
            if (dst.stat().st_mode & 0o777) != 0o644:
                os.chmod(dst, 0o644)
            return out_name
        iw, ih = publish_precompute.image_dimensions(src)
        with tempfile.TemporaryDirectory() as td:
            inp = src
            if sips and (st.st_size > 180_000 or (max(iw, ih) > max_px)):
                resized = Path(td) / "res.png"
                r_s = subprocess.run([sips, "-Z", str(max_px), str(src), "--out", str(resized)], capture_output=True, timeout=30)
                if r_s.returncode == 0 and resized.is_file():
                    inp = resized
            tmp_w = dst.with_suffix(".tmp.webp")
            if cwebp:
                resize_args: list[str] = []
                if not sips and (max(iw, ih) > max_px or (iw == 0 and st.st_size > 180_000)):
                    if iw > 0 and ih > iw:
                        resize_args = ["-resize", "0", str(max_px)]
                    else:
                        resize_args = ["-resize", str(max_px), "0"]
                cmd_w = [cwebp, "-quiet", "-q", q_val, "-m", "4", *resize_args, str(inp), "-o", str(tmp_w)]
                r_w = subprocess.run(cmd_w, capture_output=True, timeout=45)
            else:
                r_w = subprocess.run(
                    [ffmpeg, "-y", "-v", "error", "-i", str(inp), "-vf", f"scale='if(gte(iw,ih),min({max_px},iw),-2)':'if(gt(ih,iw),min({max_px},ih),-2)'", "-c:v", "libwebp", "-quality", q_val, str(tmp_w)],
                    capture_output=True, timeout=45,
                )
            if r_w.returncode == 0 and tmp_w.is_file() and tmp_w.stat().st_size > 1024:
                os.chmod(tmp_w, 0o644)
                os.utime(tmp_w, (st.st_atime, st.st_mtime))
                os.replace(tmp_w, dst)
                return out_name
            tmp_w.unlink(missing_ok=True)
    if sips and st.st_size > 350_000 and src.suffix.lower() in (".png", ".jpg", ".jpeg"):
        out_name = f"{stem}.jpg"
        dst = media_dir / out_name
        if not dst.is_file() or int(dst.stat().st_mtime) < int(st.st_mtime):
            subprocess.run([sips, "-Z", str(max_px), "-s", "format", "jpeg", "-s", "formatOptions", "80", str(src), "--out", str(dst)], capture_output=True, timeout=30)
            if dst.is_file():
                os.chmod(dst, 0o644)
                os.utime(dst, (st.st_atime, st.st_mtime))
                return out_name
        else:
            return out_name
    out_name = f"{stem}{src.suffix.lower()}"
    copy_if_changed(src, media_dir / out_name)
    return out_name


def _score_poster_frame(path: Path) -> float:
    """Score a candidate frame so flat-gray loading spinners and black fades lose to content-rich frames."""
    try:
        from PIL import Image, ImageStat  # type: ignore
        with Image.open(path) as im:
            rgb = im.convert("RGB")
            st = ImageStat.Stat(rgb)
            mean = sum(st.mean) / 3.0
            std = sum(st.stddev) / 3.0
            small = rgb.resize((64, 36))
            px = list(small.getdata())
            sat = sum(max(r, g, b) - min(r, g, b) for r, g, b in px) / len(px)
            b_px = [px[i] for i in range(len(px)) if (i // 64) < 6 or (i // 64) >= 30 or (i % 64) < 8 or (i % 64) >= 56]
            b_m = [(r + g + b) / 3.0 for r, g, b in b_px]
            b_avg = sum(b_m) / len(b_m)
            b_std = (sum((x - b_avg) ** 2 for x in b_m) / len(b_m)) ** 0.5
            score = std + 0.6 * b_std + 0.45 * sat
            if mean < 24.0:
                score -= 40.0
            if b_std < 13.0 and sat < 18.0:
                score -= 35.0
            return score
    except Exception:
        return float(path.stat().st_size) / 1024.0 if path.is_file() else -999.0


def ensure_poster_webp(video_path: Path, poster_path: Path, seek: str = "2.5", duration_sec: int = 0) -> Path | None:
    if (
        poster_path.is_file()
        and poster_path.stat().st_size > 1024
        and (not video_path.is_file() or poster_path.stat().st_mtime >= video_path.stat().st_mtime)
    ):
        return poster_path
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not video_path.is_file():
        return None
    poster_path.parent.mkdir(parents=True, exist_ok=True)
    seeks = [seek]
    if duration_sec >= 24:
        seeks = [seek, f"{max(8.0, duration_sec * 0.25):.1f}", f"{duration_sec * 0.55:.1f}", f"{duration_sec * 0.82:.1f}"]
    elif duration_sec >= 8:
        seeks = [seek, f"{duration_sec * 0.5:.1f}"]
    vf = "scale='if(gte(iw,ih),min(720,iw),-2)':'if(gt(ih,iw),min(720,ih),-2)'"
    with tempfile.TemporaryDirectory() as td:
        best_p: Path | None = None
        best_score = -1e9
        for i, sk in enumerate(seeks):
            cand = Path(td) / f"cand-{i}.webp"
            try:
                res = subprocess.run(
                    [ffmpeg, "-y", "-v", "error", "-ss", sk, "-i", str(video_path), "-vframes", "1", "-vf", vf, "-c:v", "libwebp", "-quality", "76", str(cand)],
                    capture_output=True, text=True, timeout=30,
                )
                if res.returncode == 0 and cand.is_file() and cand.stat().st_size > 1024:
                    sc = _score_poster_frame(cand)
                    if sc > best_score:
                        best_score = sc
                        best_p = cand
                    if i == 0 and sc >= 58.0:
                        break
            except Exception:
                continue
        if best_p and best_p.is_file():
            tmp = poster_path.with_suffix(".tmp.webp")
            shutil.copy2(best_p, tmp)
            os.chmod(tmp, 0o644)
            os.replace(tmp, poster_path)
            return poster_path
    return None


def render_slides_batch(pdf_tasks: list[tuple[int, Path]], cache_dir: Path) -> dict[int, list[Path]]:
    """Render all PDFs in parallel into local cache (zero work for already-cached PDFs)."""
    results: dict[int, list[Path]] = {}
    if not pdf_tasks:
        return results
    workers = min(4, len(pdf_tasks))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_render_pdf_to_cache, pdf_p, rn, cache_dir): rn for rn, pdf_p in pdf_tasks}
        for fut in concurrent.futures.as_completed(futs):
            rn = futs[fut]
            try:
                results[rn] = fut.result() or []
            except Exception:
                results[rn] = []
    return results


def load_cached_slides(run_num: int, cache_dir: Path) -> list[Path]:
    """Return pre-rendered slide page images from cache_dir even when the raw PDF was offloaded to cold storage."""
    slides_root = cache_dir / "slides" / f"r{run_num:02d}"
    if not slides_root.is_dir():
        return []
    webps = sorted(slides_root.glob("page-*.webp"))
    if webps:
        return webps
    return sorted(slides_root.glob("page-*.jpg"))


def stage_slides_for_item(
    run_num: int,
    cached_pages: list[Path],
    media_dir: Path,
    wanted_media: set[str],
    copy_if_changed,
    pdf_file: str = "",
    pptx_file: str = "",
) -> dict | None:
    if not cached_pages:
        return None
    tag = f"r{run_num:02d}"
    pages_meta = []
    for idx, src in enumerate(cached_pages, 1):
        out_name = f"{tag}-slide-{idx:02d}{src.suffix.lower()}"
        copy_if_changed(src, media_dir / out_name)
        wanted_media.add(out_name)
        pages_meta.append({"page": idx, "file": out_name})
    return {
        "count": len(pages_meta),
        "pages": pages_meta,
        "pdf": pdf_file,
        "pptx": pptx_file,
    }


def stage_flow_media_for_item(
    run_num: int,
    box_folder: Path,
    media_dir: Path,
    wanted_media: set[str],
    stage_image,
    copy_if_changed,
    ensure_poster,
    probe_duration,
    flow_index: dict,
    cold_index: dict | None = None,
    cold_updates: dict | None = None,
    cache_dir: Path | None = None,
    img_candidates: list[Path] | None = None,
    vid_candidates: list[Path] | None = None,
    skip_cold_copy: bool = False,
) -> dict | None:
    """Collect Flow / Omni 1.2 / Veo 3.1 concept images & videos for a run without colliding with primary media."""
    tag = f"r{run_num:02d}"
    meta_entry = flow_index.get(str(run_num)) if isinstance(flow_index, dict) else None
    meta_entry = meta_entry if isinstance(meta_entry, dict) else {}
    c_index = cold_index if isinstance(cold_index, dict) else {}
    c_dir = cache_dir or (media_dir.parent.parent / "box-media-cache")

    if img_candidates is not None:
        flow_imgs = [p for p in img_candidates if is_flow_asset(p) and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")]
    else:
        img_dir = box_folder / "图卡"
        flow_imgs = [
            p for p in (sorted(img_dir.iterdir()) if img_dir.is_dir() else [])
            if p.is_file() and tag in p.name.lower() and is_flow_asset(p) and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")
        ]
    if vid_candidates is not None:
        flow_vids = [p for p in vid_candidates if is_flow_asset(p) and p.suffix.lower() == ".mp4"]
    else:
        vid_dir = box_folder / "视频"
        flow_vids = [
            p for p in (sorted(vid_dir.iterdir()) if vid_dir.is_dir() else [])
            if p.is_file() and tag in p.name.lower() and is_flow_asset(p) and p.suffix.lower() == ".mp4"
        ]

    cold_vid_key = ""
    if not flow_vids:
        for cand_k in (f"{tag}-flow-omni12.mp4", f"{tag}-flow-veo31.mp4"):
            if isinstance(c_index.get(cand_k), dict):
                cold_vid_key = cand_k
                break

    if not flow_imgs and not flow_vids and not cold_vid_key:
        return None

    staged_imgs = []
    for idx, ip in enumerate(flow_imgs[:4], 1):
        out_name = stage_image(ip, media_dir, f"{tag}-flow-img-{idx:02d}")
        wanted_media.add(out_name)
        staged_imgs.append({
            "file": out_name,
            "label": re.sub(r"^R\d+-", "", ip.stem, flags=re.IGNORECASE),
            "model": str(meta_entry.get("image_model") or "Nano Banana 2.1 (Flow)"),
        })

    staged_vid = None
    if flow_vids:
        # Prefer omni12 over legacy veo31 if both exist
        vp = next((p for p in flow_vids if "omni" in p.name.lower()), flow_vids[0])
        v_out = f"{tag}-flow-omni12.mp4" if "omni" in vp.name.lower() else f"{tag}-flow-veo31.mp4"
        fs_vp = publish_precompute.ensure_mp4_faststart(vp, c_dir)
        rec_c = c_index.get(v_out)
        already_offloaded = (
            skip_cold_copy
            and isinstance(rec_c, dict)
            and int(rec_c.get("size_bytes") or 0) == fs_vp.stat().st_size
        )
        if not already_offloaded:
            copy_if_changed(fs_vp, media_dir / v_out)
            wanted_media.add(v_out)
        poster_out = ""
        pfile = ensure_poster(vp, c_dir / f"{tag}-flow-poster.webp")
        if pfile:
            poster_out = f"{tag}-flow-poster{pfile.suffix.lower()}"
            copy_if_changed(pfile, media_dir / poster_out)
            wanted_media.add(poster_out)
        staged_vid = {
            "file": v_out,
            "poster": poster_out,
            "duration_sec": probe_duration(vp),
            "model": str(meta_entry.get("video_model") or ("Omni 1.2 Flash (Flow)" if "omni" in v_out else "Veo 3.1 (Flow)")),
            "drive_url": str(meta_entry.get("video_drive_url") or ""),
        }
        if isinstance(cold_updates, dict):
            cold_updates[v_out] = {**staged_vid, "size_bytes": fs_vp.stat().st_size}
    elif cold_vid_key:
        rec = dict(c_index[cold_vid_key])
        poster_out = str(rec.get("poster") or "")
        for pcand in (
            c_dir / f"{tag}-flow-poster.webp",
            c_dir / poster_out if poster_out else Path(""),
            c_dir / f"{tag}-flow-poster.jpg",
        ):
            if str(pcand) and pcand.is_file():
                poster_out = f"{tag}-flow-poster{pcand.suffix.lower()}"
                copy_if_changed(pcand, media_dir / poster_out)
                wanted_media.add(poster_out)
                break
        staged_vid = {
            "file": cold_vid_key,
            "poster": poster_out,
            "duration_sec": int(rec.get("duration_sec") or 0),
            "model": str(rec.get("model") or meta_entry.get("video_model") or ("Omni 1.2 Flash (Flow)" if "omni" in cold_vid_key else "Veo 3.1 (Flow)")),
            "drive_url": str(rec.get("drive_url") or meta_entry.get("video_drive_url") or ""),
        }

    return {
        "images": staged_imgs,
        "video": staged_vid,
        "credits_used": meta_entry.get("credits_used"),
        "updated_at": str(meta_entry.get("updated_at") or ""),
    }


def stage_midterm_bundle(
    box_folder: Path,
    stage_dir: Path,
    media_dir: Path,
    wanted_media: set[str],
    run_count: int,
    stage_audio,
    stage_image,
    copy_if_changed,
    probe_duration,
    items: list[dict] | None = None,
) -> dict:
    """Stage Half-Time #01-#18 cross-episode matrix & synthesis artifacts into stage_dir."""
    kit_dir = Path(os.environ.get("ULTRA_KIT_HOME", str(Path.home() / ".ultra-kit"))).expanduser()
    meta_path = kit_dir / "midterm_synthesis.json"
    html_path = box_folder / "原型" / "00-半程18期横向筛选大表.html"
    if items is not None:
        m_items = [it for it in items if int(it.get("run_number") or 0) <= 18]
        m_sig = publish_precompute.sha256_bytes(
            publish_precompute.compact_json_bytes([(it.get("run_number"), it.get("topic"), it.get("summary")) for it in m_items])
        )[:16]
        sig_p = stage_dir / ".midterm_html.sig"
        need_html = (not html_path.is_file()) or (not sig_p.is_file()) or (sig_p.read_text(encoding="utf-8", errors="ignore").strip() != m_sig)
        if need_html:
            try:
                import midterm_synthesis  # type: ignore
                midterm_synthesis.build_matrix_html(items_override=items)
                sig_p.write_text(m_sig + "\n", encoding="utf-8")
            except Exception:
                pass
    if html_path.is_file():
        copy_if_changed(html_path, stage_dir / "midterm.html")

    raw: dict = {}
    if meta_path.is_file():
        try:
            loaded = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except Exception:
            pass

    audio_meta = None
    audio_src = Path(str(raw.get("audio_path") or ""))
    if not audio_src.is_file():
        cand = box_folder / "音频" / "R18M-半程18期跨期大串烧-播客.mp3"
        if cand.is_file():
            audio_src = cand
    if audio_src.is_file():
        out_a = stage_audio(audio_src, media_dir, "midterm-podcast.mp3")
        wanted_media.add(out_a)
        staged_m = media_dir / out_a
        audio_meta = {
            "file": out_a,
            "duration_sec": probe_duration(audio_src),
            "size_bytes": staged_m.stat().st_size if staged_m.is_file() else audio_src.stat().st_size,
            "drive_url": str(raw.get("audio_drive_url") or ""),
        }

    canvas_meta = None
    canvas_src = Path(str(raw.get("canvas_path") or ""))
    if not canvas_src.is_file():
        cand = box_folder / "R18M-半程18期全景导图.canvas"
        if cand.is_file():
            canvas_src = cand
    if canvas_src.is_file():
        out_c = "midterm-mindmap.canvas"
        copy_if_changed(canvas_src, media_dir / out_c)
        wanted_media.add(out_c)
        try:
            ncount = len(json.loads(canvas_src.read_text(encoding="utf-8")).get("nodes", []))
        except Exception:
            ncount = 0
        canvas_meta = {"file": out_c, "node_count": ncount}

    info_meta = None
    info_src = Path(str(raw.get("infographic_path") or ""))
    if not info_src.is_file():
        cand = box_folder / "图卡" / "R18M-半程18期全景信息图.png"
        if cand.is_file():
            info_src = cand
    if info_src.is_file():
        out_i = stage_image(info_src, media_dir, "midterm-infographic")
        wanted_media.add(out_i)
        info_meta = {"file": out_i}

    status = str(raw.get("status") or ("ready" if audio_meta else ("armed" if run_count < 18 else "pending")))
    payload = {
        "status": status,
        "ready": bool(audio_meta or canvas_meta or status == "ready"),
        "matrix_available": html_path.is_file(),
        "url": "/box/midterm.html" if html_path.is_file() else "",
        "progress": run_count,
        "target_runs": 18,
        "title": str(raw.get("title") or "半程 #01–#18 跨期大串烧"),
        "summary": str(raw.get("summary") or "汇聚前 18 期高频真源、横向筛选大表、全景导图与跨期大播客。"),
        "docs_url": str(raw.get("docs_url") or ""),
        "audio": audio_meta,
        "canvas": canvas_meta,
        "infographic": info_meta,
        "updated_at": str(raw.get("updated_at") or ""),
    }
    publish_precompute.write_bytes_if_changed(stage_dir / "midterm.json", publish_precompute.compact_json_bytes(payload), precompress=True)
    return payload


_WF_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    (r"(?i)NotebookLM\s*全套超大杯(?:\s*[（(][^）)]{0,120}[）)])?", "语音笔记与多模态整理"),
    (r"(?i)NotebookLM\s*其余全套超大杯", "配套学习套件"),
    (r"(?i)NotebookLM\s*Ultra", "语音笔记"),
    (r"(?i)NotebookLM", "语音笔记"),
    (r"(?i)obs-pipe\s+surprise-video", "自动短片工具"),
    (r"(?i)obs-pipe\s*一键\s*Cloud\s*Run\s*5x\s*渲染", "云端自动渲染"),
    (r"(?i)Google\s+Colab\s*(?:NVIDIA\s*)?(?:A100|L4|T4)?\s*(?:GPU|真卡|显卡)?", "云端实测"),
    (r"(?i)Colab\s*(?:无头\s*)?(?:NVIDIA\s*)?(?:A100|L4|T4)\s*(?:GPU|真卡|显卡)?\s*", "云端实测"),
    (r"(?i)bge-m3", "向量模型"),
    (r"(?i)一行\s*colab\s+run\s+--gpu\s+T4", "云端按需算力"),
    (r"(?i)挂\s*80\s*MB\s*自训白天\s*LoRA\s*批量抽卡与\s*3\s*条视频管线横评", "统一色调批量配图与 3 种短片做法横评"),
    (r"(?i)自训(?:白天)?\s*LoRA|LoRA", "专属画风"),
    (r"(?i)视频管线", "短片做法"),
    (r"(?i)视觉语法", "统一视觉风格"),
    (r"(?i)bge-m3\s*与\s*bge-reranker-v2-m3", "语义初筛与二次复筛"),
    (r"(?i)bge-reranker-v2-m3|bge-reranker|Reranker", "二次复筛"),
    (r"(?i)faster-whisper\s*large-v3", "高精度语音转写"),
    (r"(?i)BF16\s*vs\s*NF4", "原版精度与压小版"),
    (r"(?i)gws\s+Sheets", "在线表格"),
    (r"(?i)Cloud\s*Run\s*零(?:待机|空转)监控(?:任务)?", "云端定时巡检"),
    (r"(?i)Cloud\s*Run", "云端服务"),
    (r"(?i)Nano\s*Banana\s*2\.1", "自动配图"),
    (r"(?i)Antigravity", "互动原型工具"),
    (r"(?i)AIHOT\s*逆向趋势与\s*Weir\s*实时交易初筛|AIHOT\s*趋势与\s*Weir\s*账单初筛", "公开趋势与交易案例初筛"),
    (r"(?i)Veo\s*3(?:\.1)?", "动态短片"),
    (r"(?i)30TB\s*Drive|Drive", "云盘"),
    (r"(?i)bento-grid\s*", ""),
    (r"(?i)Obsidian\s*\.canvas|\.canvas", "导图"),
    (r"(?i)\(\s*Classic\s*讲解视频\s*\)|（\s*Classic\s*讲解视频\s*）", ""),
    (r"(?i)精排", "二次复筛"),
    (r"(?i)挂\s*L4", "云端出图"),
    (r"\$(\d+(?:\.\d+)?)", r"\1 美元"),
    (r"(?i)Colab", "云端算力"),
    (r"(?i)兜底|链路|闭环|赋能|抓手|颗粒度|底层逻辑|范式", ""),
)


def clean_workflow_text(text: str, *, is_service: bool = False) -> str:
    """Rewrite engineering stack jargon in google_service / reusable_workflow into concise plain Chinese."""
    s = str(text or "").strip()
    if not s:
        return ""
    if is_service:
        low = s.lower()
        tags = []
        if "互动" in s or "原型" in s or "小工具" in s:
            tags.append("互动小工具")
        if any(k in low for k in ("a100", "l4", "t4", "colab", "rag", "whisper", "lora", "星图")):
            tags.append("云端实测")
        if any(k in low for k in ("短片", "video", "视频", "hyperframes")):
            tags.append("精讲短片")
        if any(k in low for k in ("播客", "podcast", "debate", "deep-dive", "critique", "notebooklm")):
            tags.append("多模态学习套件")
        if "sheets" in low or "监控" in s:
            tags.append("自动台账")
        return " + ".join(dict.fromkeys(tags)) or "多模态学习套件"
    for pat, repl in _WF_REPLACEMENTS:
        s = re.sub(pat, repl, s)
    s = re.sub(r"\s*->\s*", "，再", s)
    s = re.sub(r"\s+", " ", s).strip(" ·+，,；;")
    return s[:180]


def discover_missing_delivered_runs(box_folder: Path, existing_runs: list[dict], split_fm_fn) -> list[dict]:
    """Safeguard: auto-detect any delivered Rxx-*.md in Obsidian 00-每日惊喜盒 missing from inspiration_3day_state.json."""
    seen = {int(r.get("run_number") or 0) for r in existing_runs if isinstance(r, dict)}
    extras: list[dict] = []
    if not box_folder.is_dir():
        return extras
    for md in sorted(box_folder.glob("R[0-9][0-9]-*.md")):
        m = re.match(r"^R(\d{2})-", md.name)
        if not m:
            continue
        rn = int(m.group(1))
        if rn in seen:
            continue
        try:
            fm, _ = split_fm_fn(md.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
        if str(fm.get("status") or "").strip() != "已投递":
            continue
        slot_m = re.search(r"槽位([A-F])", str(fm.get("tags") or ""))
        slot = slot_m.group(1) if slot_m else "ABCDEF"[(rn - 1) % 6]
        seen.add(rn)
        extras.append({
            "run_number": rn,
            "timestamp": "",
            "day": str(fm.get("day") or f"Day {((rn - 1) // 12) + 1}"),
            "slot": slot,
            "topic": str(fm.get("theme") or fm.get("title") or md.stem),
            "note_path": f"00-每日惊喜盒/{md.name}",
            "notebook_id": str(fm.get("notebook_id") or ""),
            "docs_url": str(fm.get("docs_url") or ""),
            "google_service": str(fm.get("google_service") or ""),
            "reusable_workflow": str(fm.get("reusable_workflow") or ""),
            "extra_artifact": "",
            "cost_note": "",
        })
    return extras


def plan_cold_uploads(
    cold_names: list[str], media_dir: Path, cur_cold: dict[str, dict], staged_meta: dict[str, dict],
) -> tuple[list[str], list[str]]:
    already_cold, need_upload = [], []
    for n in cold_names:
        rec = cur_cold.get(n)
        sp = media_dir / n
        local_sz = sp.stat().st_size if sp.is_file() else 0
        sm = staged_meta.get(n) if isinstance(staged_meta.get(n), dict) else {}
        if not isinstance(rec, dict):
            need_upload.append(n)
            continue
        rec_sz = int(rec.get("size_bytes") or 0)
        changed = (
            (local_sz > 0 and rec_sz != local_sz)
            or (sm.get("name") and rec.get("name") and sm.get("name") != rec.get("name"))
            or (sm.get("duration_sec") and rec.get("duration_sec") and int(sm["duration_sec"]) != int(rec["duration_sec"]))
        )
        (need_upload if changed else already_cold).append(n)
    return already_cold, need_upload


def build_cold_merge_entries(names: list[str], media_dir: Path, staged_meta: dict[str, dict], local_publish: bool) -> dict[str, dict]:
    merged: dict[str, dict] = {}
    cache_dir = Path(os.environ.get("BOX_COLD_CACHE_DIR", "/var/lib/surprise-box/cold-cache")) if local_publish else None
    for n in names:
        meta = dict(staged_meta.get(n)) if isinstance(staged_meta.get(n), dict) else {"file": n}
        sp = media_dir / n
        if sp.is_file():
            meta["size_bytes"] = sp.stat().st_size
        merged[n] = meta
        if cache_dir and cache_dir.is_dir():
            (cache_dir / n).unlink(missing_ok=True)
    return merged


def offload_to_drive(stage_dir: Path, media_dir: Path, cold_names: list[str], drive_remote: str) -> bool:
    """Incrementally offload heavy cold media (.mp4/.pptx/.pdf) to 30 TB Google Drive via rclone."""
    if not cold_names or not drive_remote:
        return False
    rclone_bin = shutil.which("rclone")
    if not rclone_bin:
        return False
    files_list = stage_dir / ".cold_upload_list.txt"
    files_list.write_text("\n".join(cold_names) + "\n", encoding="utf-8")
    try:
        res = subprocess.run(
            [
                rclone_bin, "copy", str(media_dir), drive_remote,
                "--files-from", str(files_list),
                "--transfers", "6", "--checkers", "12",
                "--fast-list", "--contimeout", "15s", "--timeout", "45s", "--retries", "1",
            ],
            capture_output=True, text=True, timeout=300,
        )
        if res.returncode != 0:
            sys.stderr.write(f"[publish] rclone cold offload failed (keeping files hot): {res.stderr[:240]}\n")
            return False
        return True
    except Exception as exc:
        sys.stderr.write(f"[publish] rclone cold offload error (keeping files hot): {exc}\n")
        return False
    finally:
        files_list.unlink(missing_ok=True)


def check_remote_regression_guard(local_count: int, local_max_run: int, remote_host: str, remote_dir: str, local_publish: bool = False, force: bool = False) -> None:
    """Prevent a stale Mac checkout from overwriting a newer 24/7 cloud VPS manifest."""
    if local_publish or force:
        return
    try:
        res = subprocess.run(
            [
                "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", remote_host,
                f"python3 -c 'import json,pathlib; p=pathlib.Path(\"{remote_dir}/manifest.json\"); "
                f"items=json.loads(p.read_text()).get(\"items\",[]) if p.is_file() else []; "
                f"print(len(items), max((int(i.get(\"run_number\",0) or 0) for i in items), default=0))'",
            ],
            capture_output=True, text=True, timeout=15,
        )
        if res.returncode == 0 and res.stdout.strip():
            parts = res.stdout.strip().split()
            r_cnt, r_max = int(parts[0]), int(parts[1])
            if r_cnt > local_count or r_max > local_max_run:
                raise RuntimeError(
                    f"[publish] ABORTED anti-regression guard: VPS already has {r_cnt} runs (max R{r_max:02d}) "
                    f"> local Mac stage {local_count} runs (max R{local_max_run:02d}). "
                    f"Run publish_box.py directly on {remote_host} or pass --force explicitly."
                )
    except RuntimeError:
        raise
    except Exception:
        pass


def prune_aged_vault_cold_files(box_folder: Path, video_cache_dir: Path, cold: dict[str, dict], tz: dt.timezone, local_publish: bool = False, min_age_hours: float = 48.0) -> int:
    """Safely prune VPS-only vault duplicates (.mp4/.pptx/.pdf) already in 30 TB Drive cold_media_index >=48h."""
    if not local_publish or os.environ.get("SBOX_PRUNE_VAULT_COLD", "").strip().lower() not in ("1", "true", "yes") or not cold:
        return 0
    now = dt.datetime.now(tz)
    pruned = 0
    for sub, suffix, key_tpl in (
        ("视频", ".mp4", "r{rn:02d}-video.mp4"),
        ("图卡", ".pdf", "r{rn:02d}-slides.pdf"),
        ("图卡", ".pptx", "r{rn:02d}-slides.pptx"),
    ):
        folder = box_folder / sub
        if not folder.is_dir():
            continue
        for p in sorted(folder.iterdir()):
            if not p.is_file() or p.suffix.lower() != suffix or is_flow_asset(p):
                continue
            m = re.search(r"r(\d{2,4})", p.name, re.IGNORECASE)
            if not m:
                continue
            rn = int(m.group(1))
            rec = cold.get(key_tpl.format(rn=rn))
            if not isinstance(rec, dict) or not rec.get("uploaded_at"):
                continue
            try:
                up_dt = dt.datetime.fromisoformat(str(rec["uploaded_at"]))
                if up_dt.tzinfo is None:
                    up_dt = up_dt.replace(tzinfo=tz)
                if (now - up_dt).total_seconds() < min_age_hours * 3600:
                    continue
                st = p.stat()
                if (now.timestamp() - st.st_mtime) < min_age_hours * 3600:
                    continue
                rec_sz = int(rec.get("size_bytes") or 0)
                if rec_sz <= 0 or rec_sz != st.st_size:
                    continue
            except Exception:
                continue
            if suffix == ".pdf" and not load_cached_slides(rn, video_cache_dir):
                continue
            p.unlink(missing_ok=True)
            pruned += 1
    if pruned:
        sys.stderr.write(f"[publish] pruned {pruned} aged (>={int(min_age_hours)}h) VPS vault cold duplicates\n")
    return pruned


def _load_box_sync_token(kit_dir: Path, local_publish: bool = False) -> str:
    env_tok = os.environ.get("BOX_SYNC_TOKEN", "").strip()
    if env_tok:
        return env_tok
    cands = [kit_dir / "box_sync.env"]
    if local_publish:
        cands.append(Path("/etc/surprise-box/env"))
    for fp in cands:
        if not fp.is_file():
            continue
        try:
            for ln in fp.read_text(encoding="utf-8", errors="ignore").splitlines():
                if ln.startswith("BOX_SYNC_TOKEN="):
                    val = ln.split("=", 1)[1].strip().strip('"').strip("'")
                    if val:
                        return val
        except Exception:
            continue
    return ""


def trigger_post_publish_prewarm(kit_dir: Path, runs: list[int] | None = None, local_publish: bool = False) -> bool:
    """Fire non-blocking best-effort POST /api/sync/prewarm after publishing new episodes."""
    if os.environ.get("SBOX_SKIP_PREWARM", "").strip().lower() in ("1", "true", "yes"):
        return False
    token = _load_box_sync_token(kit_dir, local_publish=local_publish)
    if not token:
        return False
    box_base = os.environ.get("BOX_BASE_URL", "https://example.com/box").strip().rstrip("/")
    urls: list[str] = []
    if local_publish:
        port = os.environ.get("BOX_PORT", "18820").strip() or "18820"
        urls.append(f"http://127.0.0.1:{port}/api/sync/prewarm")
    if box_base:
        urls.append(f"{box_base}/api/sync/prewarm")
    clean_runs = [int(r) for r in (runs or []) if isinstance(r, int) and r > 0][:2]
    payload = json.dumps({"runs": clean_runs} if clean_runs else {"limit": 2}, ensure_ascii=False).encode("utf-8")
    last_err = ""
    for url in urls:
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "User-Agent": "publish-box/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
            tag = ",".join(f"R{r:02d}" for r in (data.get("runs") or clean_runs))
            sys.stderr.write(
                f"[publish] AI prewarm triggered ({tag or 'latest'}): "
                f"pending={data.get('pending', 0)} cached={data.get('already_cached', 0)}\n"
            )
            return True
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            continue
    if last_err:
        sys.stderr.write(f"[publish] AI prewarm skipped ({last_err[:120]})\n")
    return False
