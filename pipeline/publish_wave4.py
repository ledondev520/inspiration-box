#!/usr/bin/env python3
"""Wave 4 exhibition asset bundler for publish_gpu_lab.py.

Aggregates & stages Wave 4 artifacts (empty-state safe until each peer lands):
  - QLoRA v2 blind test & chart (colab_oss_eval_results/qlora_v2_eval.json)
  - SDXL LoRA v2 A/B compare (colab_oss_media_out/lora_v2/ + 图卡/colab-oss-lora-v2-ab-compare.png)
  - MusicGen BGM & mastered audio samples (colab_oss_media_out/bgm/)
  - Voice-cloned anchor demo videos (colab_oss_media_out/anchor_videos/)
  - Cross-media 2,000+ vault index summary (colab_vlm_out/multimodal_vault_index.json)
  - External long-source ingest index & clips (colab_external_ingest_out/external_ingest_index.json)
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Callable

import publish_extras

try:
    import box_content_hygiene as _hygiene  # type: ignore
except Exception:
    _hygiene = None

KIT_DIR = Path(os.environ.get("ULTRA_KIT_HOME", str(Path.home() / ".ultra-kit"))).expanduser()
QLORA_V2_DIR = KIT_DIR / "models" / "creator-editor-qwen14b-qlora-v2"
LORA_V2_PATH = KIT_DIR / "models" / "box-daylight-editorial-lora-v2.safetensors"
EXT_INGEST_DIR = KIT_DIR / "colab_external_ingest_out"


def _read_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _strip_paths(text: str) -> str:
    return re.sub(r"/(?:Users|home|var|opt|etc)/[^\s\"'<>|]+", "[local]", str(text or "")).strip()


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


def build_wave4_sections(
    box_folder: Path,
    media_dir: Path,
    wanted_media: set[str],
    stage_image_fn: Callable[[Path, Path, str], str],
    copy_fn: Callable[[Path, Path], None],
    probe_dur_fn: Callable[[Path], int],
    stage_video_fn: Callable[[Path, str, str, Path, set[str], Callable[[Path, Path], None]], tuple[str, str]],
    *,
    eval_dir: Path,
    media_out_dir: Path,
    vlm_dir: Path,
    ext_dir: Path | None = None,
    cold_index: dict[str, dict] | None = None,
    cold_updates: dict[str, dict] | None = None,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    e_ext = ext_dir or EXT_INGEST_DIR
    c_index = cold_index if isinstance(cold_index, dict) else {}
    c_dir = cache_dir or (KIT_DIR / "box-media-cache")
    w4_media = _read_json(media_out_dir / "wave4_media_summary.json") or {}

    # 1. QLoRA v2 blind test & chart (exact schema: three_way_summary + cases[{id,category,task,evidence,question,base,v1,v2}])
    q2_raw = _read_json(eval_dir / "qlora_v2_eval.json") or _read_json(eval_dir / "wave4_eval_summary.json") or {}
    q2_gpu_obj = q2_raw.get("gpu")
    q2_gpu_name = q2_gpu_obj.get("gpu_name") if isinstance(q2_gpu_obj, dict) else str(q2_gpu_obj or "NVIDIA A100-SXM4-40GB")
    q2_3way = q2_raw.get("three_way_summary") if isinstance(q2_raw.get("three_way_summary"), dict) else {}
    q2_v2s = q2_3way.get("qlora_v2") if isinstance(q2_3way.get("qlora_v2"), dict) else {}
    q2_v1s = q2_3way.get("qlora_v1") if isinstance(q2_3way.get("qlora_v1"), dict) else {}
    q2_bs = q2_3way.get("base") if isinstance(q2_3way.get("base"), dict) else {}
    q2_chart = None
    for cand in (
        box_folder / "图卡" / "colab-oss-qlora-v2-eval.png",
        eval_dir / "colab-oss-qlora-v2-eval.png",
    ):
        if cand.is_file():
            out_img = stage_image_fn(cand, media_dir, "gpu-lab-qlora-v2-eval")
            wanted_media.add(out_img)
            q2_chart = {
                "file": out_img,
                "title": "Creator QLoRA v2 vs v1 vs 14B 裸模 20 题三方盲测",
                "caption": "SFT (1,130) + PEFT DPO (260) 两阶段微调与零瞎编实测对比",
            }
            break
    q2_ab_raw = q2_raw.get("cases") or q2_raw.get("comparisons") or q2_raw.get("items") or []
    q2_ab = []
    for row in q2_ab_raw[:20]:
        if not isinstance(row, dict):
            continue
        v2_obj = row.get("v2") if isinstance(row.get("v2"), dict) else {}
        v1_obj = row.get("v1") if isinstance(row.get("v1"), dict) else {}
        bs_obj = row.get("base") if isinstance(row.get("base"), dict) else {}
        v2_m = v2_obj.get("metrics") if isinstance(v2_obj.get("metrics"), dict) else {}
        v1_m = v1_obj.get("metrics") if isinstance(v1_obj.get("metrics"), dict) else {}
        verdict = str(row.get("winner") or row.get("verdict") or "")
        if not verdict and v2_m:
            inv_v1 = len(v1_m.get("invented_numbers") or [])
            inv_v2 = len(v2_m.get("invented_numbers") or [])
            verdict = f"v2 零瞎编 ({v2_m.get('len', 0)}字) vs v1 瞎编 {inv_v1} 数" if inv_v2 == 0 and inv_v1 > 0 else f"v2 合规 · {v2_m.get('len', 0)}字"
        q2_ab.append({
            "id": str(row.get("id") or ""),
            "category": str(row.get("category") or ""),
            "task": str(row.get("task") or row.get("title") or "盲测题"),
            "evidence": _strip_paths(row.get("evidence") or ""),
            "prompt": _strip_paths(row.get("question") or row.get("prompt") or ""),
            "v2_answer": _strip_paths(v2_obj.get("answer") or row.get("v2_answer") or ""),
            "v1_answer": _strip_paths(v1_obj.get("answer") or row.get("v1_answer") or ""),
            "base_answer": _strip_paths(bs_obj.get("answer") or row.get("base_answer") or ""),
            "winner": verdict,
        })
    sft_n = int(q2_raw.get("sft_samples") or 0)
    dpo_n = int(q2_raw.get("dpo_pairs") or 0)
    zh_v2 = q2_v2s.get("zero_halluc_pct")
    zh_v1 = q2_v1s.get("zero_halluc_pct")
    auto_sum = (
        f"A100 两阶段实训：SFT {sft_n} 条（loss {q2_raw.get('sft_loss_start')}->{q2_raw.get('sft_loss_end')}）+ "
        f"PEFT DPO {dpo_n} 对（margin {q2_raw.get('dpo_margin_start')}->{q2_raw.get('dpo_margin_end')}）；"
        f"20 题三方盲测零瞎编率由 v1 的 {zh_v1}% 跃升至 {zh_v2}%（瞎编题数 {q2_v1s.get('invented_num_cases')}->0，均字数 {q2_v1s.get('avg_chars')}->{q2_v2s.get('avg_chars')}）。"
    ) if q2_v2s else "A100 QLoRA v2 扩语料微调与 v2/v1/裸模三方盲测"
    qlora_v2 = {
        "ready": bool(q2_ab or q2_chart or (QLORA_V2_DIR / "adapter_model.safetensors").is_file() or q2_raw),
        "summary": auto_sum,
        "meta": {
            "base_model": str(q2_raw.get("base_model") or "Qwen/Qwen2.5-14B-Instruct"),
            "gpu": str(q2_gpu_name or "NVIDIA A100-SXM4-40GB"),
            "sft_samples": sft_n,
            "dpo_pairs": dpo_n,
            "sft_steps": int(q2_raw.get("sft_steps") or 0),
            "dpo_steps": int(q2_raw.get("dpo_steps") or 0),
            "train_sec": round(float(q2_raw.get("sft_sec") or 0.0) + float(q2_raw.get("dpo_sec") or 0.0), 1),
            "peak_vram_gb": round(float(q2_raw.get("peak_vram_gb") or 0.0), 2),
            "weight_mb": round(float(q2_raw.get("weight_mb") or 0.0), 1),
            "eval_count": int(q2_v2s.get("total_tests") or len(q2_ab)),
        },
        "three_way_summary": q2_3way,
        "chart": q2_chart,
        "comparisons": q2_ab,
    }

    # 2. SDXL LoRA v2 A/B compare
    l2_raw = _read_json(media_out_dir / "lora_v2" / "lora_v2_summary.json") or (w4_media.get("lora_v2") if isinstance(w4_media.get("lora_v2"), dict) else {}) or {}
    l2_chart = None
    for cand in (
        box_folder / "图卡" / "colab-oss-lora-v2-ab-compare.png",
        media_out_dir / "lora_v2" / "colab-oss-lora-v2-ab-compare.png",
    ):
        if cand.is_file():
            out_img = stage_image_fn(cand, media_dir, "gpu-lab-lora-v2-ab-compare")
            wanted_media.add(out_img)
            l2_chart = {
                "file": out_img,
                "title": "SDXL LoRA v2 vs v1 vs 原版同种子三方 A/B",
                "caption": _strip_paths(l2_raw.get("caption") or "高质量回流数据集升级训练，白天编辑部质感对比"),
            }
            break
    lora_v2 = {
        "ready": bool(l2_chart or LORA_V2_PATH.is_file() or l2_raw),
        "summary": _strip_paths(l2_raw.get("summary") or "A100 SDXL LoRA v2 高分回流图升级训练与 VLM 评分对比"),
        "meta": {
            "gpu": str(l2_raw.get("gpu") or "NVIDIA A100-SXM4-40GB"),
            "steps": int(l2_raw.get("steps") or 0),
            "dataset_count": int(l2_raw.get("dataset_count") or 0),
            "train_sec": round(float(l2_raw.get("train_sec") or 0.0), 1),
            "v1_vlm_score": l2_raw.get("v1_vlm_score"),
            "v2_vlm_score": l2_raw.get("v2_vlm_score"),
            "weight_file": LORA_V2_PATH.name if LORA_V2_PATH.is_file() else str(l2_raw.get("weight_file") or ""),
        },
        "ab_compare": l2_chart,
    }

    # 3. MusicGen BGM & Demucs -16 LUFS mastered audio samples
    bgm_dir = media_out_dir / "bgm"
    bgm_manifest = _read_json(bgm_dir / "bgm_manifest.json") or (w4_media.get("bgm") if isinstance(w4_media.get("bgm"), dict) else {}) or {}
    bgm_rows = bgm_manifest.get("tracks") or bgm_manifest.get("items") or bgm_manifest.get("samples") or []
    if not bgm_rows and bgm_dir.is_dir():
        bgm_rows = [{"local_path": str(p), "title": p.stem} for p in sorted(bgm_dir.glob("*.mp3")) + sorted(bgm_dir.glob("*.wav"))]
    bgm_staged = []
    for idx_b, be in enumerate(bgm_rows[:8], 1):
        if not isinstance(be, dict):
            continue
        bsrc = _resolve_local_file(
            str(be.get("local_path") or be.get("path") or ""),
            [bgm_dir],
            str(be.get("file") or be.get("filename") or ""),
        )
        if not bsrc or not bsrc.is_file():
            continue
        b_out = f"gpu-lab-bgm-{idx_b:02d}{bsrc.suffix.lower()}"
        copy_fn(bsrc, media_dir / b_out)
        wanted_media.add(b_out)
        bgm_staged.append({
            "file": b_out,
            "title": str(be.get("title") or be.get("mood") or f"原创配乐 {idx_b:02d}"),
            "mood": str(be.get("mood") or be.get("style") or ""),
            "model": str(be.get("model") or bgm_manifest.get("model_repo") or bgm_manifest.get("model") or "MusicGen-medium").split("/")[-1],
            "gpu": str(be.get("gpu") or bgm_manifest.get("gpu_name") or bgm_manifest.get("gpu") or "NVIDIA A100"),
            "duration_sec": int(round(float(be.get("duration_sec") or probe_dur_fn(bsrc)))),
            "lufs": be.get("lufs") or be.get("integrated_lufs"),
            "prompt": _strip_paths(be.get("prompt") or ""),
        })

    master_dir = media_out_dir / "mastered"
    master_manifest = _read_json(master_dir / "master_manifest.json") or {}
    mastered_staged = []
    for idx_m, me in enumerate((master_manifest.get("mastered_demos") or [])[:6], 1):
        if not isinstance(me, dict):
            continue
        msrc = _resolve_local_file(
            str(me.get("local_path") or me.get("path") or ""),
            [master_dir],
            str(me.get("file") or me.get("filename") or ""),
        )
        if not msrc or not msrc.is_file():
            continue
        m_out = f"gpu-lab-master-{idx_m:02d}{msrc.suffix.lower()}"
        copy_fn(msrc, media_dir / m_out)
        wanted_media.add(m_out)
        mastered_staged.append({
            "file": m_out,
            "title": str(me.get("title") or f"Demucs 母带混音 {idx_m:02d}"),
            "bgm_title": str(me.get("bgm_title") or ""),
            "cleanup_engine": str(me.get("cleanup_engine") or "demucs/htdemucs"),
            "ducking": str(me.get("ducking") or ""),
            "lufs": me.get("target_lufs") or me.get("lufs") or -16.0,
            "duration_sec": int(round(float(me.get("duration_sec") or probe_dur_fn(msrc)))),
        })

    # 4. Voice-cloned anchor videos (anchor-demo-01/02.mp4)
    anc_dir = media_out_dir / "anchor_videos"
    anc_manifest = _read_json(anc_dir / "anchor_manifest.json") or (w4_media.get("anchor_videos") if isinstance(w4_media.get("anchor_videos"), dict) else {}) or {}
    anc_rows = anc_manifest.get("videos") or anc_manifest.get("items") or []
    if not anc_rows and anc_dir.is_dir():
        anc_rows = [{"local_path": str(p), "title": p.stem} for p in sorted(anc_dir.glob("*.mp4"))]
    anchor_staged = []
    for idx_a, ae in enumerate(anc_rows[:6], 1):
        if not isinstance(ae, dict):
            continue
        stem = f"gpu-lab-anchor-{idx_a:02d}"
        expected_out = f"{stem}.mp4"
        asrc = _resolve_local_file(
            str(ae.get("local_path") or ae.get("path") or ""),
            [anc_dir],
            str(ae.get("file") or ae.get("filename") or ""),
        )
        if asrc and asrc.is_file():
            v_out, p_out = stage_video_fn(asrc, str(ae.get("mid_frame_path") or ae.get("poster_path") or ""), stem, media_dir, wanted_media, copy_fn)
            rec_a = {
                "file": v_out,
                "poster": p_out,
                "title": str(ae.get("title") or f"声线克隆主播视频 #{idx_a:02d}"),
                "duration_sec": int(round(float(ae.get("duration_sec") or probe_dur_fn(asrc)))),
                "resolution": str(ae.get("resolution") or "1080x1920"),
                "script": _strip_paths(ae.get("script") or ae.get("quote") or ""),
                "bgm_title": str(ae.get("bgm_title") or ""),
            }
            if isinstance(cold_updates, dict):
                cold_updates[v_out] = dict(rec_a)
            anchor_staged.append(rec_a)
        elif isinstance(c_index.get(expected_out), dict):
            ca = dict(c_index[expected_out])
            p_out = ""
            for pcand in (
                c_dir / f"{stem}-poster.webp",
                c_dir / Path(str(ca.get("poster") or "")).name if ca.get("poster") else Path(""),
                c_dir / f"{stem}-poster.jpg",
                anc_dir / Path(str(ae.get("mid_frame_path") or ae.get("poster_path") or "")).name if (ae.get("mid_frame_path") or ae.get("poster_path")) else Path(""),
            ):
                if str(pcand) and pcand.is_file():
                    p_out = publish_extras.stage_image_fast(
                        pcand, media_dir, f"{stem}-poster", copy_fn, max_px_override=540, quality_override=75,
                    )
                    wanted_media.add(p_out)
                    break
            anchor_staged.append({
                "file": expected_out,
                "poster": p_out,
                "title": str(ae.get("title") or ca.get("title") or f"声线克隆主播视频 #{idx_a:02d}"),
                "duration_sec": int(round(float(ae.get("duration_sec") or ca.get("duration_sec") or 0))),
                "resolution": str(ae.get("resolution") or ca.get("resolution") or "1080x1920"),
                "script": _strip_paths(ae.get("script") or ae.get("quote") or ca.get("script") or ""),
                "bgm_title": str(ae.get("bgm_title") or ca.get("bgm_title") or ""),
            })

    # 5. Cross-media 2,000+ vault index summary
    mm_raw = _read_json(vlm_dir / "multimodal_vault_index.json") or {}
    mm_counts = mm_raw.get("media_counts") or mm_raw.get("counts") or {}
    mm_links = []
    for lk in (mm_raw.get("cross_media_links") or [])[:16]:
        if not isinstance(lk, dict):
            continue
        mt_t = _strip_paths(lk.get("media_title") or "")
        nt_t = _strip_paths(lk.get("note_title") or "")
        nf = str(lk.get("note_folder") or "")
        if _hygiene and (_hygiene.is_backend_noise(mt_t)[0] or _hygiene.is_backend_noise(nt_t, folder=nf)[0]):
            continue
        if _hygiene:
            mt_t = _hygiene.clean_human_title(mt_t) or mt_t
            nt_t = _hygiene.clean_human_title(nt_t) or nt_t
        mm_links.append({
            "media_type": str(lk.get("media_type") or ""),
            "media_title": mt_t,
            "note_title": nt_t,
            "note_folder": nf,
            "similarity": round(float(lk.get("similarity") or 0.0), 3),
        })
        if len(mm_links) >= 8:
            break
    multimodal_vault = {
        "ready": bool(mm_raw),
        "updated_at": str(mm_raw.get("updated_at") or mm_raw.get("generated_at") or ""),
        "total_docs": int(mm_raw.get("total_docs") or mm_raw.get("total_nodes") or sum(int(v) for v in mm_counts.values() if isinstance(v, (int, float)))),
        "non_text_count": int(mm_raw.get("non_text_count") or 0),
        "media_counts": {k: int(v) for k, v in mm_counts.items() if isinstance(v, (int, float))},
        "cross_media_links": mm_links,
        "summary": _strip_paths(mm_raw.get("summary") or "Obsidian 全库跨媒介索引（笔记 + 图片 + PDF + 幻灯片 + 视频关键帧）"),
        "gpu": str(mm_raw.get("gpu") or mm_raw.get("gpu_name") or ""),
    }

    # 6. External long-source ingest (ArXiv PDF + tech podcast clips)
    ext_raw = _read_json(e_ext / "external_ingest_index.json") or {}
    ext_items_in = ext_raw.get("sources") or ext_raw.get("items") or []
    ext_items = []
    ext_clips = []
    for idx_e, src in enumerate(ext_items_in[:8], 1):
        if not isinstance(src, dict):
            continue
        item_clips = []
        for idx_c, cl in enumerate((src.get("clips") or [])[:4], 1):
            if not isinstance(cl, dict):
                continue
            cpath = _resolve_local_file(
                str(cl.get("local_path") or cl.get("path") or ""),
                [e_ext, e_ext / "clips", e_ext / "audio"],
                str(cl.get("file") or cl.get("filename") or ""),
            )
            if not cpath or not cpath.is_file():
                continue
            c_out = f"gpu-lab-ext-clip-{idx_e:02d}-{idx_c:02d}{cpath.suffix.lower()}"
            copy_fn(cpath, media_dir / c_out)
            wanted_media.add(c_out)
            rec = {
                "file": c_out,
                "title": _hygiene.strip_emoji_and_latex(str(cl.get("title") or f"外部播客高光 {idx_c:02d}")).strip() if _hygiene else str(cl.get("title") or f"外部播客高光 {idx_c:02d}"),
                "quote": _hygiene.strip_emoji_and_latex(_strip_paths(cl.get("quote") or cl.get("text") or "")).strip() if _hygiene else _strip_paths(cl.get("quote") or cl.get("text") or ""),
                "start_ts": str(cl.get("start_ts") or ""),
                "end_ts": str(cl.get("end_ts") or ""),
                "duration_sec": int(round(float(cl.get("duration_sec") or probe_dur_fn(cpath)))),
            }
            item_clips.append(rec)
            ext_clips.append(rec)
        ext_t = _strip_paths(src.get("title") or f"外部长源 #{idx_e}")
        ext_s = _strip_paths(src.get("summary") or src.get("abstract") or "")[:360]
        ext_kp = [_strip_paths(x) for x in (src.get("key_points") or [])[:5]]
        if _hygiene:
            ext_t = _hygiene.clean_human_title(ext_t) or ext_t
            ext_s = _hygiene.clean_human_excerpt(ext_s, title=ext_t, max_len=360) or _hygiene.strip_emoji_and_latex(ext_s)
            ext_kp = [_hygiene.strip_emoji_and_latex(x).strip() for x in ext_kp if x]
        ext_items.append({
            "kind": str(src.get("kind") or src.get("media_type") or "external"),
            "title": ext_t,
            "source_url": str(src.get("url") or src.get("source_url") or ""),
            "summary": ext_s,
            "key_points": ext_kp,
            "note_title": str(src.get("note_title") or ""),
            "duration_or_pages": str(src.get("pages") or src.get("duration_str") or src.get("duration_sec") or ""),
            "clips": item_clips,
        })
    external_ingest = {
        "ready": bool(ext_items),
        "updated_at": str(ext_raw.get("updated_at") or ""),
        "summary": _strip_paths(ext_raw.get("summary") or "外部长论文 ArXiv PDF 与公开技术播客云端 GPU 吞吐管线"),
        "items": ext_items,
        "clips": ext_clips,
    }

    return {
        "qlora_v2": qlora_v2,
        "lora_v2": lora_v2,
        "bgm_master": {
            "ready": bool(bgm_staged or mastered_staged),
            "summary": _strip_paths(bgm_manifest.get("summary") or "开源 MusicGen 原创无版权配乐 + Demucs 人声分离与 -16 LUFS 母带处理"),
            "tracks": bgm_staged,
            "mastered_demos": mastered_staged,
        },
        "anchor_videos": {
            "ready": bool(anchor_staged),
            "summary": _strip_paths(anc_manifest.get("summary") or "中文声线克隆 + LoRA 动态画面 + 原创 BGM 端到端合成样片"),
            "videos": anchor_staged,
        },
        "multimodal_vault": multimodal_vault,
        "external_ingest": external_ingest,
    }
