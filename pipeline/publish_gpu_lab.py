#!/usr/bin/env python3
"""GPU Lab & Wave 1/2/3 exhibition data bundler for publish_box.py.

Keeps publish_box.py slim (< 700 lines) while aggregating:
  - Per-run 30s highlight audio clips (clips_index.json) and 9:16 vertical shorts (shorts_index.json)
  - Wave 1+2+3 GPU Lab exhibition payload -> box-stage/gpu-lab.json + media/gpu-lab-*
  - Authenticated-only full-vault RAG bundle -> box-stage/vault_rag_bundle.json (+ optional .npz)
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

import publish_extras
import publish_precompute
import publish_wave4

try:
    import box_content_hygiene as _hygiene  # type: ignore
except Exception:
    _hygiene = None

TZ = dt.timezone(dt.timedelta(hours=8))
KIT_DIR = Path(os.environ.get("ULTRA_KIT_HOME", str(Path.home() / ".ultra-kit"))).expanduser()
STARMAP_DIR = KIT_DIR / "colab_starmap_out"
STARMAP_JSON_PATH = STARMAP_DIR / "starmap_result.json"
CORPUS_JSON_PATH = STARMAP_DIR / "sanitized_corpus.json"
CLIPS_INDEX_PATH = KIT_DIR / "colab_oss_media_out" / "clips_index.json"
WAVE1_R03_CLIPS_PATH = KIT_DIR / "colab_oss_media_out" / "audio" / "colab-oss-r03-clips-manifest.json"
SHORTS_INDEX_PATH = KIT_DIR / "colab_oss_media_out" / "shorts_index.json"
WAVE3_MEDIA_PATH = KIT_DIR / "colab_oss_media_out" / "wave3_media_summary.json"
MEDIA_OUT_DIR = KIT_DIR / "colab_oss_media_out"
EVAL_RESULTS_DIR = KIT_DIR / "colab_oss_eval_results"
WAVE3_EVAL_PATH = EVAL_RESULTS_DIR / "wave3_eval_summary.json"
QLORA_AB_PATH = EVAL_RESULTS_DIR / "qlora_ab_results.json"
VLM_OUT_DIR = KIT_DIR / "colab_vlm_out"
VLM_SCORES_PATH = VLM_OUT_DIR / "vlm_judge_scores.json"
VLM_INDEX_PATH = VLM_OUT_DIR / "vault_visual_index.json"
RAG_BUNDLE_SRC = EVAL_RESULTS_DIR / "vault_rag_bundle.json"
RAG_VECTORS_SRC = EVAL_RESULTS_DIR / "vault_rag_vectors.npz"
GPU_LEDGER_PATH = KIT_DIR / "colab_gpu_ledger.json"
WEEKLY_EVO_PATH = KIT_DIR / "weekly_evolution_latest.json"
LORA_WEIGHT_PATH = KIT_DIR / "models" / "box-daylight-editorial-lora.safetensors"
QLORA_ADAPTER_DIR = KIT_DIR / "models" / "creator-editor-qwen14b-qlora"
VIDEO_CACHE_DIR = KIT_DIR / "box-media-cache"


def read_json_safe(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def fmt_mmss(sec: float | int | None, raw_ts: str = "") -> str:
    if isinstance(sec, (int, float)) and sec >= 0:
        total = int(round(sec))
        return f"{total // 60:02d}:{total % 60:02d}"
    m = re.match(r"^(?:(\d+):)?(\d{1,2}):(\d{1,2})", str(raw_ts or "").strip())
    if m:
        hh, mm, ss = int(m.group(1) or 0), int(m.group(2)), int(m.group(3))
        return f"{hh * 60 + mm:02d}:{ss:02d}"
    return ""


def load_clips_index(clips_path: Path | None = None, r03_path: Path | None = None) -> dict[int, list[dict]]:
    """Load per-run 30s highlight clip metadata from clips_index.json (with Wave 1 R03 fallback)."""
    by_run: dict[int, list[dict]] = {}

    def _add(rn: int, clips: list) -> None:
        if rn > 0 and isinstance(clips, list):
            by_run[rn] = [c for c in clips if isinstance(c, dict)]

    data = read_json_safe(clips_path or CLIPS_INDEX_PATH)
    if isinstance(data, dict):
        src_map = data.get("by_run") if isinstance(data.get("by_run"), dict) else (data.get("runs") if isinstance(data.get("runs"), dict) else data)
        if isinstance(src_map, dict):
            for k, v in src_map.items():
                m = re.search(r"(\d+)", str(k))
                if not m:
                    continue
                rn = int(m.group(1))
                if isinstance(v, list):
                    _add(rn, v)
                elif isinstance(v, dict) and isinstance(v.get("clips"), list):
                    _add(rn, v["clips"])
        if isinstance(data.get("episodes"), list) and not by_run:
            for ep in data["episodes"]:
                if isinstance(ep, dict) and ep.get("run_number"):
                    _add(int(ep["run_number"]), ep.get("clips") or [])
        if isinstance(data.get("clips"), list) and not by_run:
            grouped: dict[int, list[dict]] = {}
            for c in data["clips"]:
                if isinstance(c, dict) and c.get("run_number"):
                    grouped.setdefault(int(c["run_number"]), []).append(c)
            for rn, lst in grouped.items():
                _add(rn, lst)
    elif isinstance(data, list):
        for ep in data:
            if isinstance(ep, dict) and ep.get("run_number"):
                _add(int(ep["run_number"]), ep.get("clips") or [])

    if 3 not in by_run:
        w1 = read_json_safe(r03_path or WAVE1_R03_CLIPS_PATH)
        if isinstance(w1, dict) and isinstance(w1.get("clips"), list):
            _add(3, w1["clips"])
    return by_run


def load_shorts_index(shorts_path: Path | None = None) -> list[dict]:
    """Load 9:16 vertical karaoke shorts list from shorts_index.json."""
    data = read_json_safe(shorts_path or SHORTS_INDEX_PATH)
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        rows = data.get("items") or data.get("shorts") or data.get("videos") or []
        if isinstance(rows, list):
            return [x for x in rows if isinstance(x, dict)]
    return []


def _ensure_poster(video_path: Path, poster_cache: Path) -> Path | None:
    webp_cache = poster_cache.with_suffix(".webp")
    if webp_cache.is_file() and webp_cache.stat().st_size > 1024:
        return webp_cache
    if poster_cache.is_file() and poster_cache.stat().st_size > 2048:
        return poster_cache
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not video_path.is_file():
        return None
    poster_cache.parent.mkdir(parents=True, exist_ok=True)
    tmp_w = webp_cache.with_suffix(".tmp.webp")
    try:
        res_w = subprocess.run(
            [ffmpeg, "-y", "-v", "error", "-ss", "0.8", "-i", str(video_path), "-vframes", "1", "-vf", "scale=540:-2", "-c:v", "libwebp", "-quality", "76", str(tmp_w)],
            capture_output=True, text=True, timeout=30,
        )
        if res_w.returncode == 0 and tmp_w.is_file() and tmp_w.stat().st_size > 1024:
            os.chmod(tmp_w, 0o644)
            os.replace(tmp_w, webp_cache)
            return webp_cache
    except Exception:
        pass
    tmp_w.unlink(missing_ok=True)
    tmp = poster_cache.with_suffix(".tmp.jpg")
    try:
        res = subprocess.run(
            [ffmpeg, "-y", "-v", "error", "-ss", "0.8", "-i", str(video_path), "-vframes", "1", "-vf", "scale=540:-2", "-q:v", "5", str(tmp)],
            capture_output=True, text=True, timeout=30,
        )
        if res.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 2048:
            os.replace(tmp, poster_cache)
            return poster_cache
    except Exception:
        pass
    tmp.unlink(missing_ok=True)
    return None


def _stage_video_entry(
    vsrc: Path,
    poster_hint: str,
    out_stem: str,
    media_dir: Path,
    wanted_media: set[str],
    copy_fn: Callable[[Path, Path], None],
) -> tuple[str, str]:
    v_out = f"{out_stem}.mp4"
    fs_src = publish_precompute.ensure_mp4_faststart(vsrc, VIDEO_CACHE_DIR)
    copy_fn(fs_src, media_dir / v_out)
    wanted_media.add(v_out)
    poster_out = ""
    candidates = [
        Path(poster_hint) if poster_hint else Path(""),
        vsrc.with_name(f"{vsrc.stem}-poster.webp"),
        vsrc.with_name(f"{vsrc.stem}-poster.jpg"),
        vsrc.with_suffix(".webp"),
        vsrc.with_suffix(".jpg"),
        vsrc.with_suffix(".png"),
    ]
    psrc = next((p for p in candidates if str(p) and p.is_file()), None)
    if psrc:
        poster_out = publish_extras.stage_image_fast(
            psrc, media_dir, f"{out_stem}-poster", copy_fn, max_px_override=540, quality_override=75,
        )
        wanted_media.add(poster_out)
    else:
        gen_p = _ensure_poster(vsrc, VIDEO_CACHE_DIR / f"{out_stem}-poster.webp")
        if gen_p:
            poster_out = f"{out_stem}-poster{gen_p.suffix.lower()}"
            copy_fn(gen_p, media_dir / poster_out)
            wanted_media.add(poster_out)
    return v_out, poster_out


def _extract_keywords(title: str, summary: str, tags: list[str]) -> list[str]:
    blob = f"{title} {' '.join(tags)} {summary[:220]}"
    toks = re.findall(r"[A-Za-z0-9][A-Za-z0-9_.+-]{1,22}|[\u4e00-\u9fff]{2,6}", blob)
    seen: set[str] = set()
    out: list[str] = []
    for t in toks:
        low = t.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append(t)
        if len(out) >= 16:
            break
    return out


def _compute_rag_input_sig(
    src_bundle: Path,
    src_vecs: Path,
    media_dir: Path,
    manifest_items: list[dict] | None,
    gpu_lab: dict | None,
) -> str:
    b_st = src_bundle.stat() if src_bundle.is_file() else None
    v_st = src_vecs.stat() if src_vecs.is_file() else None
    m_sig = [
        (int(it.get("run_number") or 0), str(it.get("detail_ver") or len(str(it.get("markdown") or ""))), str(it.get("cover") or ""))
        for it in (manifest_items or [])
        if isinstance(it, dict)
    ]
    img_names = sorted(
        p.name for p in media_dir.iterdir()
        if p.is_file() and p.suffix.lower() in (".webp", ".jpg", ".jpeg", ".png")
    ) if media_dir.is_dir() else []
    g_upd = str((gpu_lab or {}).get("updated_at") or "") if isinstance(gpu_lab, dict) else ""
    blob = publish_precompute.compact_json_bytes({
        "b": (b_st.st_mtime_ns, b_st.st_size) if b_st else None,
        "v": (v_st.st_mtime_ns, v_st.st_size) if v_st else None,
        "m": m_sig,
        "imgs": len(img_names),
        "imgs_h": publish_precompute.sha256_bytes("\n".join(img_names).encode("utf-8"))[:12],
        "g": g_upd,
    })
    return publish_precompute.sha256_bytes(blob)[:16]


def stage_vault_rag_bundle(
    stage_dir: Path,
    copy_fn: Callable[[Path, Path], None],
    eval_dir: Path | None = None,
    corpus_path: Path | None = None,
    vlm_index_path: Path | None = None,
    manifest_items: list[dict] | None = None,
    gpu_lab: dict | None = None,
    vault_root: Path | None = None,
) -> dict[str, Any]:
    """Incrementally stage vault_rag_bundle.json + pre-built vault_rag_csr.npz & vault_rag_meta.json."""
    search_dirs = [eval_dir] if eval_dir is not None else [EVAL_RESULTS_DIR, VLM_OUT_DIR, STARMAP_DIR]
    bundle_cands = [d / "vault_rag_bundle.json" for d in search_dirs if (d / "vault_rag_bundle.json").is_file()]
    vec_cands = [d / "vault_rag_vectors.npz" for d in search_dirs if (d / "vault_rag_vectors.npz").is_file()]
    src_bundle = max(bundle_cands, key=lambda p: p.stat().st_mtime) if bundle_cands else (search_dirs[0] / "vault_rag_bundle.json")
    src_vecs = max(vec_cands, key=lambda p: p.stat().st_mtime) if vec_cands else (search_dirs[0] / "vault_rag_vectors.npz")
    dst_bundle = stage_dir / "vault_rag_bundle.json"
    dst_vecs = stage_dir / "vault_rag_vectors.npz"
    dst_csr = stage_dir / "vault_rag_csr.npz"
    dst_meta = stage_dir / "vault_rag_meta.json"
    sig_file = stage_dir / ".rag_stage_sig.json"

    if src_vecs.is_file():
        copy_fn(src_vecs, dst_vecs)
    if src_bundle.is_file():
        source_sig = _compute_rag_input_sig(src_bundle, src_vecs, stage_dir / "media", manifest_items, gpu_lab)
        prev_sig = read_json_safe(sig_file) or {}
        if (
            isinstance(prev_sig, dict)
            and prev_sig.get("source_sig") == source_sig
            and dst_bundle.is_file()
            and dst_csr.is_file()
            and dst_meta.is_file()
        ):
            return {
                "source": "gpu_oss_eval_cached",
                "total_docs": int(prev_sig.get("total_docs") or 0),
                "has_vectors": dst_vecs.is_file(),
            }
        loaded = read_json_safe(src_bundle) or {}
        import sys as _sys
        _kit_dir = str(Path(__file__).resolve().parent)
        if _kit_dir not in _sys.path:
            _sys.path.insert(0, _kit_dir)
        import rag_chunker  # type: ignore

        if manifest_items is not None or gpu_lab is not None:
            try:
                loaded, _ = rag_chunker.enrich_rag_bundle(
                    loaded,
                    vault_root=vault_root if vault_root is not None else rag_chunker.DEFAULT_VAULT,
                    media_dir=stage_dir / "media",
                    manifest_items=manifest_items,
                    gpu_lab=gpu_lab,
                    audit=True,
                )
                if _hygiene and isinstance(loaded.get("docs"), list):
                    clean_docs = []
                    for d in loaded["docs"]:
                        if not isinstance(d, dict):
                            continue
                        is_chunk = bool(d.get("parent_id"))
                        t_raw = str(d.get("title") or "")
                        s_raw = str(d.get("summary") or "")
                        if is_chunk and _hygiene.is_backend_noise(t_raw, str(d.get("path") or ""), str(d.get("folder") or ""), s_raw)[0]:
                            continue
                        dc = dict(d)
                        dc["title"] = _hygiene.clean_human_title(t_raw, str(d.get("path") or "")) or t_raw
                        if s_raw:
                            cs = _hygiene.clean_human_excerpt(s_raw, title=dc["title"], max_len=2000)
                            dc["summary"] = cs if cs else _hygiene.strip_emoji_and_latex(s_raw)[:2000]
                        clean_docs.append(dc)
                    loaded["docs"] = clean_docs
                    loaded["total_docs"] = sum(1 for d in clean_docs if not d.get("parent_id"))
                loaded["hygiene_clean"] = True
                loaded["bundle_sig"] = source_sig
                publish_precompute.write_bytes_if_changed(dst_bundle, publish_precompute.compact_json_bytes(loaded))
            except Exception as exc:
                _sys.stderr.write(f"[publish_gpu_lab] rag_chunker enrich failed ({exc}); keeping source bundle\n")
                copy_fn(src_bundle, dst_bundle)
        else:
            copy_fn(src_bundle, dst_bundle)
        try:
            rag_chunker.build_rag_csr_snapshot(
                loaded,
                dst_vecs if dst_vecs.is_file() else None,
                stage_dir,
                source_sig,
                media_dir=stage_dir / "media",
                manifest_items=manifest_items,
            )
            if dst_bundle.is_file():
                b_ns = dst_bundle.stat().st_mtime_ns
                for p_out in (dst_csr, dst_meta):
                    if p_out.is_file() and p_out.stat().st_mtime_ns < b_ns:
                        os.utime(p_out, ns=(b_ns, b_ns))
        except Exception as exc:
            _sys.stderr.write(f"[publish_gpu_lab] csr snapshot build failed ({exc})\n")
        docs = loaded.get("docs") or loaded.get("notes") or []
        total_docs = int(loaded.get("total_docs") or len(docs))
        publish_precompute.write_bytes_if_changed(
            sig_file,
            publish_precompute.compact_json_bytes({"source_sig": source_sig, "total_docs": total_docs}),
        )
        return {
            "source": "gpu_oss_eval",
            "total_docs": total_docs,
            "has_vectors": dst_vecs.is_file(),
        }

    # Fallback synthesis from already-sanitized Obsidian corpus (+ VLM visual index if present)
    corpus_raw = read_json_safe(corpus_path or CORPUS_JSON_PATH) or {}
    notes = corpus_raw.get("notes") if isinstance(corpus_raw, dict) else (corpus_raw if isinstance(corpus_raw, list) else [])
    docs: list[dict[str, Any]] = []
    for idx, n in enumerate(notes):
        if not isinstance(n, dict):
            continue
        title = str(n.get("title") or "").strip()
        summary = str(n.get("summary") or "").strip()
        folder = str(n.get("top_folder") or n.get("folder") or "")
        path_s = str(n.get("key") or n.get("path") or "")
        if not title and not summary:
            continue
        if _hygiene and _hygiene.is_backend_noise(title, path_s, folder, summary)[0]:
            continue
        if _hygiene:
            title = _hygiene.clean_human_title(title, path_s) or title
            summary = _hygiene.clean_human_excerpt(summary, title=title, max_len=2000) or _hygiene.strip_emoji_and_latex(summary)
        tags = n.get("tags") if isinstance(n.get("tags"), list) else []
        docs.append({
            "id": str(n.get("id", idx)),
            "title": title,
            "folder": folder,
            "group": str(n.get("group") or "legacy"),
            "path": path_s,
            "tags": [str(t) for t in tags[:8]],
            "summary": summary[:2000],
            "keywords": _extract_keywords(title, summary, [str(t) for t in tags]),
            "type": "note",
        })

    text_count = len(docs)
    vlm_raw = read_json_safe(vlm_index_path or VLM_INDEX_PATH)
    vlm_items = vlm_raw.get("items") or vlm_raw.get("images") or [] if isinstance(vlm_raw, dict) else (vlm_raw if isinstance(vlm_raw, list) else [])
    for vi, img in enumerate(vlm_items):
        if not isinstance(img, dict):
            continue
        title = str(img.get("title") or img.get("filename") or f"历史知识图卡 {vi + 1}").strip()
        summary = str(img.get("summary") or img.get("caption") or "").strip()
        if not summary:
            continue
        tags = img.get("tags") if isinstance(img.get("tags"), list) else []
        docs.append({
            "id": f"vlm-{vi}",
            "title": f"[图卡] {title}",
            "folder": str(img.get("folder") or "视觉索引"),
            "group": "visual_index",
            "path": str(img.get("rel_path") or img.get("filename") or ""),
            "tags": [str(t) for t in tags[:8]],
            "summary": summary[:2000],
            "keywords": _extract_keywords(title, summary, [str(t) for t in tags]),
            "type": "visual",
        })

    bundle = {
        "updated_at": dt.datetime.now(TZ).isoformat(timespec="seconds"),
        "model": "BAAI/bge-m3 + BM25-hybrid",
        "hygiene_clean": True,
        "total_docs": len(docs),
        "text_docs": text_count,
        "visual_docs": len(docs) - text_count,
        "docs": docs,
    }
    if docs:
        raw_fb = publish_precompute.compact_json_bytes(bundle)
        publish_precompute.write_bytes_if_changed(dst_bundle, raw_fb)
        try:
            import rag_chunker  # type: ignore
            rag_chunker.build_rag_csr_snapshot(
                bundle,
                dst_vecs if dst_vecs.is_file() else None,
                stage_dir,
                publish_precompute.sha256_bytes(raw_fb)[:16],
                media_dir=stage_dir / "media",
                manifest_items=manifest_items,
            )
        except Exception:
            pass
    return {"source": "sanitized_corpus_fallback", "total_docs": len(docs), "has_vectors": dst_vecs.is_file()}


def _resolve_local_file(raw_path: str, fallback_dirs: list[Path], fname: str = "") -> Path | None:
    if raw_path:
        p = Path(raw_path)
        if p.is_file():
            return p
    names = []
    if fname:
        names.append(Path(fname).name)
    if raw_path:
        rn = Path(raw_path).name
        if rn and rn not in names:
            names.append(rn)
    for d in fallback_dirs:
        if not d.is_dir():
            continue
        for n in names:
            cand = d / n
            if cand.is_file():
                return cand
    return None


def _restore_cold_poster(
    stem: str,
    poster_hint: str,
    cache_dir: Path,
    media_dir: Path,
    wanted_media: set[str],
    copy_fn: Callable[[Path, Path], None],
) -> str:
    cands = [
        cache_dir / f"{stem}-poster.webp",
        cache_dir / Path(poster_hint).name if poster_hint else Path(""),
        cache_dir / f"{stem}-poster.jpg",
        cache_dir / f"{stem}-poster.png",
    ]
    for p in cands:
        if str(p) and p.is_file():
            out_p = publish_extras.stage_image_fast(
                p, media_dir, f"{stem}-poster", copy_fn, max_px_override=540, quality_override=75,
            )
            wanted_media.add(out_p)
            return out_p
    return ""


def build_gpu_lab_payload(
    items: list[dict],
    box_folder: Path,
    media_dir: Path,
    wanted_media: set[str],
    stage_image_fn: Callable[[Path, Path, str], str],
    copy_fn: Callable[[Path, Path], None],
    probe_dur_fn: Callable[[Path], int],
    starmap_meta: dict | None,
    *,
    eval_dir: Path | None = None,
    media_out_dir: Path | None = None,
    ledger_path: Path | None = None,
    weekly_path: Path | None = None,
    vlm_dir: Path | None = None,
    lora_weight_path: Path | None = None,
    cold_index: dict[str, dict] | None = None,
    cold_updates: dict[str, dict] | None = None,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Aggregate Wave 1+2+3 GPU lab data, stage all media assets, and attach per-run shorts."""
    e_dir = eval_dir or EVAL_RESULTS_DIR
    m_dir = media_out_dir or MEDIA_OUT_DIR
    v_dir = vlm_dir or VLM_OUT_DIR
    lora_fp = lora_weight_path or LORA_WEIGHT_PATH
    c_index = cold_index if isinstance(cold_index, dict) else {}
    c_dir = cache_dir or VIDEO_CACHE_DIR

    probe = read_json_safe(e_dir / "probe_results.json") or {}
    llm_w1 = read_json_safe(e_dir / "llm_quant_results.json") or {}
    ceiling = read_json_safe(e_dir / "ceiling_summary.json") or {}
    vis_w1 = read_json_safe(m_dir / "visuals" / "visuals_manifest.json") or {}
    media_w2 = read_json_safe(m_dir / "media_factory_summary.json") or {}
    media_w3 = read_json_safe(m_dir / "wave3_media_summary.json") or {}
    eval_w3 = read_json_safe(e_dir / "wave3_eval_summary.json") or {}
    qlora_ab_raw = read_json_safe(e_dir / "qlora_ab_results.json") or {}
    vlm_scores_raw = read_json_safe(v_dir / "vlm_judge_scores.json") or {}
    ledger = read_json_safe(ledger_path or GPU_LEDGER_PATH) or {}
    weekly = read_json_safe(weekly_path or WEEKLY_EVO_PATH)

    c_compute = ceiling.get("compute") if isinstance(ceiling.get("compute"), dict) else {}
    c_llm = ceiling.get("llm_eval") if isinstance(ceiling.get("llm_eval"), dict) else ceiling
    m_lv = media_w2.get("lora_visuals") if isinstance(media_w2.get("lora_visuals"), dict) else {}
    m_vid = media_w2.get("oss_video") if isinstance(media_w2.get("oss_video"), dict) else {}
    m_hl = media_w2.get("highlights") if isinstance(media_w2.get("highlights"), dict) else {}

    init_cu = c_compute.get("initial_cu") or (probe.get("initial_usage") or {}).get("balance_cu") or ledger.get("initial_cu") or 1930.30
    last_u = ledger.get("last_usage") or {}
    cur_cu = last_u.get("balance_cu")
    if cur_cu is None:
        cur_cu = c_compute.get("current_cu") or (probe.get("final_usage") or {}).get("balance_cu") or init_cu
    used_cu = round(max(0.0, float(init_cu) - float(cur_cu)), 2)

    accelerators = []
    for p in (c_compute.get("accelerators") or ceiling.get("accelerators") or probe.get("probes") or []):
        if not isinstance(p, dict):
            continue
        hw = p.get("hardware") if isinstance(p.get("hardware"), dict) else {}
        label = str(p.get("label") or p.get("arg") or "")
        cu_hr = p.get("cu_per_hr")
        if cu_hr is None:
            cu_hr = 8.16 if label == "A100" else p.get("cu_rate_delta_per_hr") or 0.0
        accelerators.append({
            "label": label,
            "name": str(p.get("name") or hw.get("accelerator_name") or label),
            "vram_gb": round(float(p.get("vram_gb") or hw.get("vram_gb") or 0.0), 2),
            "cu_per_hr": round(float(cu_hr or 0.0), 2),
            "alloc_sec": round(float(p.get("alloc_sec") or 0.0), 1),
            "available": bool(p.get("available")),
            "note": str(p.get("note") or ("可用" if p.get("available") else (p.get("error") or "不可用")[:40])),
        })

    # 1. LLM/RAG charts & benchmarks
    c_chart_meta = {str(ch.get("file", "")): ch for ch in (c_llm.get("charts") or []) if isinstance(ch, dict)}
    charts = []
    for fname, stem, title, caption in (
        ("colab-oss-eval-32b-vs-14b.png", "gpu-lab-eval-32b-vs-14b", "A100 32B 越级挑战与 CoT 解放", "同 18 题中文定量与逻辑压测"),
        ("colab-oss-eval-open-nlm-rag.png", "gpu-lab-eval-open-nlm-rag", "1,414 篇真库开源平替 NotebookLM 实测", "bge-m3 召回 + Reranker 重排 + 开源大模型带引用作答"),
        ("colab-oss-eval-llm-quant.png", "gpu-lab-eval-llm-quant", "14B vs 7B 原生 BF16 与 4-bit NF4 量化对比", "准确率、延迟、吞吐与显存占用实测"),
        ("colab-oss-eval-rag-rerank.png", "gpu-lab-eval-rag-rerank", "中文 RAG 仅向量 vs 向量 + 重排", "安全缓冲带与低相关误召率实测"),
    ):
        fp = box_folder / "图卡" / fname
        if fp.is_file():
            out_name = stage_image_fn(fp, media_dir, stem)
            wanted_media.add(out_name)
            cm = c_chart_meta.get(fname) or {}
            charts.append({"file": out_name, "title": str(cm.get("title") or title), "caption": str(cm.get("caption") or caption)})

    benchmarks = list(c_llm.get("benchmarks") or [])
    if not benchmarks and isinstance(llm_w1.get("runs"), list):
        for r in llm_w1["runs"]:
            sm = r.get("summary") or {}
            benchmarks.append({
                "model": str(r.get("model_id", "")).split("/")[-1], "mode": str(r.get("precision", "")),
                "gpu": str(llm_w1.get("colab_gpu_requested", "A100")), "accuracy_pct": sm.get("accuracy_pct", 0.0),
                "json_pass_pct": sm.get("json_schema_pass_pct", sm.get("schema_pass_pct", 0.0)),
                "avg_sec": sm.get("avg_latency_sec", 0.0), "tok_s": sm.get("avg_tokens_per_sec", 0.0),
                "peak_vram_gb": r.get("peak_vram_alloc_gb", 0.0),
            })

    # 2. LoRA A/B & gallery (also build src_basename -> staged_filename map for VLM scores & weekly LoRA v2 candidates)
    staged_img_map: dict[str, str] = {}
    ab_raw = m_lv.get("ab_compare") if isinstance(m_lv.get("ab_compare"), dict) else {}
    ab_fp = Path(str(ab_raw.get("local_path") or "")) if ab_raw.get("local_path") else (box_folder / "图卡" / "colab-oss-lora-ab-compare.png")
    if not ab_fp.is_file():
        ab_fp = box_folder / "图卡" / "colab-oss-lora-ab-compare.png"
    ab_compare = None
    if ab_fp.is_file():
        ab_out = stage_image_fn(ab_fp, media_dir, "gpu-lab-lora-ab-compare")
        wanted_media.add(ab_out)
        staged_img_map[ab_fp.name] = ab_out
        ab_compare = {"file": ab_out, "title": str(ab_raw.get("title") or "同种子前/后 A/B 实测对比"), "caption": str(ab_raw.get("caption") or "")}

    lora_raw = m_lv.get("lora_meta") or media_w2.get("lora") or media_w2.get("lora_meta") or {}
    lora_meta = {
        "name": str(lora_raw.get("name") or "灵感盒白天杂志风 SDXL LoRA"),
        "trigger_word": str(lora_raw.get("trigger_word") or "sks_box_daylight"),
        "base_model": str(lora_raw.get("base_model") or "SG161222/RealVisXL_V5.0"),
        "gpu": str(lora_raw.get("gpu") or "NVIDIA A100-SXM4-40GB"),
        "steps": int(lora_raw.get("steps") or 0), "dataset_count": int(lora_raw.get("dataset_count") or 0),
        "train_sec": round(float(lora_raw.get("train_sec") or 0.0), 1),
        "peak_vram_gb": round(float(lora_raw.get("peak_vram_gb") or 0.0), 2),
        "weight_file": Path(str(lora_raw.get("weight_file") or lora_fp.name)).name,
        "ready": lora_fp.is_file() or bool(lora_raw.get("ready")),
    }
    gallery = []
    for idx_g, im in enumerate(m_lv.get("gallery") or vis_w1.get("images") or [], 1):
        src = _resolve_local_file(
            str(im.get("local_path") or im.get("obsidian_path") or ""),
            [box_folder / "图卡", m_dir / "visuals", m_dir / "lora_v2", m_dir / "lora-runs"],
            str(im.get("file") or im.get("filename") or ""),
        )
        if src and src.is_file():
            out_name = stage_image_fn(src, media_dir, f"gpu-lab-visual-{idx_g:02d}")
            wanted_media.add(out_name)
            staged_img_map[src.name] = out_name
            if im.get("file"):
                staged_img_map[str(im["file"])] = out_name
            gallery.append({
                "file": out_name, "title": str(im.get("title") or im.get("slug") or f"样张 {idx_g:02d}"),
                "model": str(im.get("model") or vis_w1.get("model_repo") or "RealVisXL V5.0").split("/")[-1],
                "gpu": str(im.get("gpu") or vis_w1.get("gpu_name") or "NVIDIA L4"),
                "gen_sec": round(float(im.get("gen_sec") or 0.0), 1),
                "resolution": str(im.get("resolution") or f"{im.get('width', 1024)}x{im.get('height', 1024)}"),
            })

    # 3. Wave 2 OSS T2V videos
    videos = []
    vid_dir = m_dir / "videos"
    vid_entries = m_vid.get("videos") or media_w2.get("videos") or ([{"local_path": str(p), "title": p.stem} for p in sorted(vid_dir.glob("*.mp4"))] if vid_dir.is_dir() else [])
    for idx_v, ve in enumerate(vid_entries[:6], 1):
        stem = f"gpu-lab-video-{idx_v:02d}"
        expected_out = f"{stem}.mp4"
        vsrc = _resolve_local_file(
            str(ve.get("local_path") or ve.get("path") or ""),
            [vid_dir],
            str(ve.get("file") or ve.get("filename") or ""),
        )
        if vsrc and vsrc.is_file():
            v_out, poster_out = _stage_video_entry(vsrc, str(ve.get("poster_path") or ""), stem, media_dir, wanted_media, copy_fn)
            rec_v = {
                "file": v_out, "poster": poster_out, "title": str(ve.get("title") or f"开源动态封面 {idx_v:02d}"),
                "model": str(ve.get("model") or m_vid.get("model") or "Wan2.1-T2V-1.3B").split("/")[-1],
                "gpu": str(ve.get("gpu") or m_vid.get("gpu") or "NVIDIA L4"),
                "duration_sec": int(round(float(ve.get("duration_sec") or probe_dur_fn(vsrc)))),
                "resolution": str(ve.get("resolution") or ""),
                "peak_vram_gb": round(float(ve.get("peak_vram_gb") or m_vid.get("peak_vram_gb") or 0.0), 2),
                "gen_sec": round(float(ve.get("gen_sec") or 0.0), 1), "prompt": str(ve.get("prompt") or ""),
            }
            if isinstance(cold_updates, dict):
                cold_updates[v_out] = dict(rec_v)
            videos.append(rec_v)
        elif isinstance(c_index.get(expected_out), dict):
            cv = dict(c_index[expected_out])
            poster_out = _restore_cold_poster(stem, str(cv.get("poster") or ""), c_dir, media_dir, wanted_media, copy_fn)
            videos.append({
                "file": expected_out, "poster": poster_out,
                "title": str(ve.get("title") or cv.get("title") or f"开源动态封面 {idx_v:02d}"),
                "model": str(ve.get("model") or cv.get("model") or m_vid.get("model") or "Wan2.1-T2V-1.3B").split("/")[-1],
                "gpu": str(ve.get("gpu") or cv.get("gpu") or m_vid.get("gpu") or "NVIDIA L4"),
                "duration_sec": int(round(float(ve.get("duration_sec") or cv.get("duration_sec") or 0))),
                "resolution": str(ve.get("resolution") or cv.get("resolution") or ""),
                "peak_vram_gb": round(float(ve.get("peak_vram_gb") or cv.get("peak_vram_gb") or m_vid.get("peak_vram_gb") or 0.0), 2),
                "gen_sec": round(float(ve.get("gen_sec") or cv.get("gen_sec") or 0.0), 1),
                "prompt": str(ve.get("prompt") or cv.get("prompt") or ""),
            })

    # 4. Wave 3+4 9:16 vertical karaoke shorts -> prefer fresher shorts_index.json (33+ items) over wave3 summary
    shorts_rows = load_shorts_index(m_dir / "shorts_index.json")
    if not shorts_rows and isinstance(media_w3.get("shorts"), dict):
        shorts_rows = media_w3["shorts"].get("items") or []
    shorts_dir = m_dir / "shorts"
    if not shorts_rows and shorts_dir.is_dir():
        shorts_rows = [{"local_path": str(p), "title": p.stem} for p in sorted(shorts_dir.glob("*.mp4"))]
    items_by_run = {int(it["run_number"]): it for it in items}
    shorts_staged: list[dict[str, Any]] = []
    for idx_s, se in enumerate(shorts_rows[:60], 1):
        raw_sp = str(se.get("local_path") or se.get("path") or "")
        fname_sp = str(se.get("file") or se.get("filename") or "")
        ssrc = _resolve_local_file(raw_sp, [shorts_dir], fname_sp)
        rn = int(se.get("run_number") or 0)
        if not rn:
            probe_name = ssrc.name if ssrc else (Path(raw_sp).name or fname_sp)
            m_rn = re.search(r"r(\d{2})", probe_name, re.IGNORECASE)
            rn = int(m_rn.group(1)) if m_rn else 0
        stem = f"gpu-lab-short-r{rn:02d}-{idx_s:02d}" if rn else f"gpu-lab-short-{idx_s:02d}"
        expected_out = f"{stem}.mp4"
        if ssrc and ssrc.is_file():
            s_out, p_out = _stage_video_entry(ssrc, str(se.get("poster_path") or ""), stem, media_dir, wanted_media, copy_fn)
            rec = {
                "run_number": rn, "title": str(se.get("title") or f"第 {rn} 期金句短视频"),
                "file": s_out, "poster": p_out,
                "duration_sec": int(round(float(se.get("duration_sec") or probe_dur_fn(ssrc)))),
                "resolution": str(se.get("resolution") or "1080x1920"),
                "quote": str(se.get("quote") or ""), "start_ts": str(se.get("start_ts") or ""), "end_ts": str(se.get("end_ts") or ""),
            }
            if isinstance(cold_updates, dict):
                cold_updates[s_out] = dict(rec)
        elif isinstance(c_index.get(expected_out), dict):
            cs = dict(c_index[expected_out])
            p_out = _restore_cold_poster(stem, str(cs.get("poster") or ""), c_dir, media_dir, wanted_media, copy_fn)
            rec = {
                "run_number": rn or int(cs.get("run_number") or 0),
                "title": str(se.get("title") or cs.get("title") or f"第 {rn} 期金句短视频"),
                "file": expected_out, "poster": p_out,
                "duration_sec": int(round(float(se.get("duration_sec") or cs.get("duration_sec") or 0))),
                "resolution": str(se.get("resolution") or cs.get("resolution") or "1080x1920"),
                "quote": str(se.get("quote") or cs.get("quote") or ""),
                "start_ts": str(se.get("start_ts") or cs.get("start_ts") or ""),
                "end_ts": str(se.get("end_ts") or cs.get("end_ts") or ""),
            }
        else:
            continue
        if _hygiene:
            rec["title"] = _hygiene.strip_emoji_and_latex(rec.get("title") or "").strip() or rec.get("title") or ""
            rec["quote"] = _hygiene.strip_emoji_and_latex(rec.get("quote") or "").strip()
        shorts_staged.append(rec)
        if rec["run_number"] in items_by_run:
            items_by_run[rec["run_number"]].setdefault("shorts", []).append(rec)

    # 5. Wave 3 A100 LoRA+I2V & open-source Chinese voice clone TTS
    w3_i2v = media_w3.get("i2v_tts") if isinstance(media_w3.get("i2v_tts"), dict) else media_w3
    i2v_dir, tts_dir = m_dir / "i2v", m_dir / "tts"
    i2v_src_rows = w3_i2v.get("i2v_videos") or (media_w3.get("i2v") or {}).get("videos") or ([{"local_path": str(p), "title": p.stem} for p in sorted(i2v_dir.glob("*.mp4"))] if i2v_dir.is_dir() else [])
    i2v_staged: list[dict[str, Any]] = []
    for idx_i, ie in enumerate(i2v_src_rows[:6], 1):
        stem = f"gpu-lab-i2v-{idx_i:02d}"
        expected_out = f"{stem}.mp4"
        isrc = _resolve_local_file(
            str(ie.get("local_path") or ie.get("path") or ""),
            [i2v_dir],
            str(ie.get("file") or ie.get("filename") or ""),
        )
        if isrc and isrc.is_file():
            v_out, p_out = _stage_video_entry(isrc, str(ie.get("poster_path") or ""), stem, media_dir, wanted_media, copy_fn)
            rec_i = {
                "file": v_out, "poster": p_out, "title": str(ie.get("title") or f"LoRA 图生视频 {idx_i:02d}"),
                "model": str(ie.get("model") or "I2V").split("/")[-1], "gpu": str(ie.get("gpu") or "NVIDIA A100-SXM4-40GB"),
                "duration_sec": int(round(float(ie.get("duration_sec") or probe_dur_fn(isrc)))),
                "resolution": str(ie.get("resolution") or ""), "peak_vram_gb": round(float(ie.get("peak_vram_gb") or 0.0), 2),
                "gen_sec": round(float(ie.get("gen_sec") or 0.0), 1),
                "source_image": str(ie.get("source_image") or ""), "compare_note": str(ie.get("compare_note") or ie.get("compare_t2v_note") or ""),
            }
            if isinstance(cold_updates, dict):
                cold_updates[v_out] = dict(rec_i)
            i2v_staged.append(rec_i)
        elif isinstance(c_index.get(expected_out), dict):
            ci = dict(c_index[expected_out])
            p_out = _restore_cold_poster(stem, str(ci.get("poster") or ""), c_dir, media_dir, wanted_media, copy_fn)
            i2v_staged.append({
                "file": expected_out, "poster": p_out,
                "title": str(ie.get("title") or ci.get("title") or f"LoRA 图生视频 {idx_i:02d}"),
                "model": str(ie.get("model") or ci.get("model") or "I2V").split("/")[-1],
                "gpu": str(ie.get("gpu") or ci.get("gpu") or "NVIDIA A100-SXM4-40GB"),
                "duration_sec": int(round(float(ie.get("duration_sec") or ci.get("duration_sec") or 0))),
                "resolution": str(ie.get("resolution") or ci.get("resolution") or ""),
                "peak_vram_gb": round(float(ie.get("peak_vram_gb") or ci.get("peak_vram_gb") or 0.0), 2),
                "gen_sec": round(float(ie.get("gen_sec") or ci.get("gen_sec") or 0.0), 1),
                "source_image": str(ie.get("source_image") or ci.get("source_image") or ""),
                "compare_note": str(ie.get("compare_note") or ie.get("compare_t2v_note") or ci.get("compare_note") or ""),
            })

    tts_manifest = read_json_safe(tts_dir / "tts_manifest.json") or {}
    tts_src_rows = w3_i2v.get("tts_samples") or (media_w3.get("tts") or {}).get("samples") or tts_manifest.get("samples") or ([{"local_path": str(p), "title": p.stem} for p in sorted(tts_dir.glob("*.mp3"))] if tts_dir.is_dir() else [])
    tts_staged: list[dict[str, Any]] = []
    for idx_t, te in enumerate(tts_src_rows[:6], 1):
        tsrc = _resolve_local_file(
            str(te.get("local_path") or te.get("path") or ""),
            [tts_dir],
            str(te.get("file") or te.get("filename") or ""),
        )
        if not tsrc or not tsrc.is_file():
            continue
        t_out = f"gpu-lab-tts-{idx_t:02d}{tsrc.suffix.lower()}"
        copy_fn(tsrc, media_dir / t_out)
        wanted_media.add(t_out)
        tts_staged.append({
            "file": t_out, "title": str(te.get("title") or f"开源声线克隆口播 {idx_t:02d}"),
            "model": str(te.get("model") or tts_manifest.get("model") or "F5-TTS / CosyVoice"),
            "gpu": str(te.get("gpu") or tts_manifest.get("gpu") or "NVIDIA L4"),
            "ref_audio": str(te.get("ref_audio") or ""), "duration_sec": int(round(float(te.get("duration_sec") or probe_dur_fn(tsrc)))),
            "rtf": round(float(te.get("rtf") or 0.0), 3), "text": str(te.get("text") or ""),
        })

    # 6. Wave 3 A100/L4 Creator QLoRA & Qwen2.5-VL judge
    qv = eval_w3.get("qlora_vlm") if isinstance(eval_w3.get("qlora_vlm"), dict) else eval_w3
    q_meta_raw = qv.get("qlora_meta") or eval_w3.get("qlora") or qlora_ab_raw.get("meta") or {}
    q_chart_raw = qv.get("qlora_chart") if isinstance(qv.get("qlora_chart"), dict) else {}
    q_chart = None
    q_chart_fp = box_folder / "图卡" / str(q_chart_raw.get("file") or "colab-oss-qlora-eval.png")
    if not q_chart_fp.is_file():
        q_chart_fp = box_folder / "图卡" / "colab-oss-qlora-eval.png"
    if q_chart_fp.is_file():
        qc_out = stage_image_fn(q_chart_fp, media_dir, "gpu-lab-qlora-eval")
        wanted_media.add(qc_out)
        q_chart = {
            "file": qc_out,
            "title": str(q_chart_raw.get("title") or "Creator QLoRA 分身训练曲线与前后对照"),
            "caption": str(q_chart_raw.get("caption") or "Qwen2.5-14B 原生 vs 私人 QLoRA 改稿与严厉审稿实测"),
        }
    vlm_rows_raw = qv.get("vlm_judge_scores") or (vlm_scores_raw.get("scores") or vlm_scores_raw.get("items") or vlm_scores_raw.get("results") if isinstance(vlm_scores_raw, dict) else vlm_scores_raw) or []
    vlm_judge_scores = []
    for r in vlm_rows_raw[:12]:
        if not isinstance(r, dict):
            continue
        raw_f = Path(str(r.get("file") or r.get("filename") or "")).name
        vlm_judge_scores.append({
            "file": staged_img_map.get(raw_f, raw_f),
            "source_file": raw_f,
            "title": str(r.get("title") or raw_f),
            "overall_score": round(float(r.get("overall_score") or r.get("score") or 0.0), 1),
            "composition": r.get("composition"), "daylight_feel": r.get("daylight_feel"),
            "clarity": r.get("clarity"), "comment": str(r.get("comment") or r.get("review") or ""),
        })

    # Map weekly_evolution.lora_v2_candidates image filenames & apply content hygiene filter to evolution cards.
    weekly_clean = None
    if isinstance(weekly, dict):
        weekly_clean = dict(weekly)
        mapped_cands = []
        for cand in (weekly.get("lora_v2_candidates") or []):
            if not isinstance(cand, dict):
                continue
            c_copy = dict(cand)
            raw_f = Path(str(cand.get("file") or "")).name
            c_copy["file"] = staged_img_map.get(raw_f, raw_f)
            c_copy["source_file"] = raw_f
            mapped_cands.append(c_copy)
        weekly_clean["lora_v2_candidates"] = mapped_cands
        if _hygiene:
            weekly_clean["top_crossovers"] = [
                {**c, "box_title": _hygiene.clean_human_title(str(c.get("box_title") or "")) or str(c.get("box_title") or ""),
                 "legacy_title": _hygiene.clean_human_title(str(c.get("legacy_title") or "")) or str(c.get("legacy_title") or ""),
                 "why": _hygiene.strip_emoji_and_latex(str(c.get("why") or "")).strip()}
                for c in (weekly.get("top_crossovers") or [])
                if isinstance(c, dict)
                and not _hygiene.is_backend_noise(str(c.get("box_title") or ""))[0]
                and not _hygiene.is_backend_noise(str(c.get("legacy_title") or ""), folder=str(c.get("legacy_folder") or ""))[0]
            ]
            weekly_clean["near_duplicates"] = [
                {**d, "note_a": _hygiene.clean_human_title(str(d.get("note_a") or "")) or str(d.get("note_a") or ""),
                 "note_b": _hygiene.clean_human_title(str(d.get("note_b") or "")) or str(d.get("note_b") or "")}
                for d in (weekly.get("near_duplicates") or [])
                if isinstance(d, dict)
                and not _hygiene.is_backend_noise(str(d.get("note_a") or ""), folder=str(d.get("folder_a") or ""))[0]
                and not _hygiene.is_backend_noise(str(d.get("note_b") or ""), folder=str(d.get("folder_b") or ""))[0]
            ]
            weekly_clean["island_wakeups"] = [
                {**x, "title": _hygiene.clean_human_title(str(x.get("title") or "")) or str(x.get("title") or ""),
                 "suggestion": _hygiene.strip_emoji_and_latex(str(x.get("suggestion") or "")).strip()}
                for x in (weekly.get("island_wakeups") or [])
                if isinstance(x, dict)
                and not _hygiene.is_backend_noise(str(x.get("title") or ""), folder=str(x.get("folder") or ""))[0]
            ]

    # 7. Highlights wall
    hl_items, total_clips = [], 0
    for it in items:
        clips = it.get("audio_clips") or []
        if clips:
            total_clips += len(clips)
            hl_items.append({"run_number": it["run_number"], "slot": it.get("slot", ""), "topic": it.get("topic", ""), "clips": clips})

    w4_sections = publish_wave4.build_wave4_sections(
        box_folder, media_dir, wanted_media, stage_image_fn, copy_fn, probe_dur_fn, _stage_video_entry,
        eval_dir=e_dir, media_out_dir=m_dir, vlm_dir=v_dir,
        cold_index=c_index, cold_updates=cold_updates, cache_dir=c_dir,
    )

    hl_model = str(m_hl.get("model") or f"{m_hl.get('asr_model', '')} + {m_hl.get('llm_model', '')}".strip(" +") or "faster-whisper large-v3 + Qwen2.5-7B-Instruct")
    return {
        "updated_at": dt.datetime.now(TZ).isoformat(timespec="seconds"),
        "compute": {
            "initial_cu": round(float(init_cu), 2), "current_cu": round(float(cur_cu), 2), "used_cu": used_cu,
            "active_assignments": int(last_u.get("active_assignments") if last_u.get("active_assignments") is not None else (c_compute.get("active_assignments") or 0)),
            "usage_rate_per_hr": round(float(last_u.get("usage_rate_per_hr") or 0.0), 2),
            "accelerators": accelerators, "ledger_runs": list(ledger.get("runs") or [])[-20:],
        },
        "llm_eval": {
            "summary": str(c_llm.get("summary") or "Colab A100 开源大模型 BF16/NF4 量化与中文 RAG 重排实测"),
            "open_nlm_summary": c_llm.get("open_nlm_summary"), "rag_60doc_summary": c_llm.get("rag_60doc_summary"),
            "charts": charts, "benchmarks": benchmarks, "open_nlm_qa": list(c_llm.get("open_nlm_qa") or ceiling.get("rag_qa_samples") or []),
        },
        "lora_visuals": {"lora_meta": lora_meta, "ab_compare": ab_compare, "gallery": gallery},
        "oss_video": {"summary": str(m_vid.get("summary") or "A100/L4 免门禁开源视频动态封面生成实测"), "videos": videos},
        "highlights": {"total_episodes": len(hl_items), "total_clips": total_clips, "model": hl_model, "items": hl_items},
        "shorts": {
            "summary": str((media_w3.get("shorts") or {}).get("summary") or "30 秒高光金句全自动 9:16 竖屏成品短视频"),
            "total_shorts": len(shorts_staged), "resolution": "1080x1920", "items": shorts_staged,
        },
        "i2v_tts": {
            "i2v_summary": str(w3_i2v.get("i2v_summary") or "自训 LoRA 精图驱动开源图生视频（I2V）实测"),
            "i2v_videos": i2v_staged,
            "tts_summary": str(w3_i2v.get("tts_summary") or "L4 开源中文声线克隆口播实测"),
            "tts_samples": tts_staged,
        },
        "qlora_vlm": {
            "qlora_summary": str(qv.get("qlora_summary") or "A100 私人 Creator 写作与严厉审稿 QLoRA 分身实训"),
            "qlora_meta": {
                "base_model": str(q_meta_raw.get("base_model") or "Qwen/Qwen2.5-14B-Instruct"),
                "gpu": str(q_meta_raw.get("gpu") or "NVIDIA A100-SXM4-40GB"),
                "rank": int(q_meta_raw.get("rank") or 16), "steps": int(q_meta_raw.get("steps") or 0),
                "samples": int(q_meta_raw.get("samples") or q_meta_raw.get("sample_count") or 0),
                "train_sec": round(float(q_meta_raw.get("train_sec") or 0.0), 1),
                "loss_start": q_meta_raw.get("loss_start"), "loss_end": q_meta_raw.get("loss_end"),
                "weight_mb": round(float(q_meta_raw.get("weight_mb") or 0.0), 1),
                "ready": (QLORA_ADAPTER_DIR / "adapter_model.safetensors").is_file() or bool(q_meta_raw.get("ready")),
            },
            "qlora_chart": q_chart,
            "qlora_ab": list(qv.get("qlora_ab") or qlora_ab_raw.get("comparisons") or qlora_ab_raw.get("items") or []),
            "vlm_summary": str(qv.get("vlm_summary") or "Qwen2.5-VL-7B 历史图库视觉索引与自动质检裁判"),
            "vlm_indexed_count": int(qv.get("vlm_indexed_count") or 0),
            "vlm_judge_scores": vlm_judge_scores,
        },
        "weekly_evolution": weekly_clean,
        "starmap": starmap_meta,
        **w4_sections,
    }
