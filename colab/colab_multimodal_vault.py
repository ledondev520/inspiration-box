#!/usr/bin/env python3
"""Wave 4 全库非文本资产大扫荡 + 2,000+ 跨介质语义星图与 RAG 升级 CLI（重算力全在 Colab GPU）。"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import box_content_hygiene as hy
import colab_multimodal_render as mm_render
import colab_obsidian_starmap as sm
import colab_oss_lab as lab

KIT_DIR = Path(os.environ.get("ULTRA_KIT_HOME", str(Path.home() / ".ultra-kit"))).expanduser()
VAULT_ROOT = sm.DEFAULT_VAULT
VLM_OUT_DIR = KIT_DIR / "colab_vlm_out"
STARMAP_OUT_DIR = sm.DEFAULT_OUT_DIR
CLIPS_INDEX = KIT_DIR / "colab_oss_media_out" / "clips_index.json"
V3_VISUAL_INDEX = VLM_OUT_DIR / "vault_visual_index.json"

IMG_PRIVACY_WORDS = (
    "password", "passwd", "secret", "apikey", "api_key", "api-key", "credential", "cookie",
    "invoice", "receipt", "bill", "bank", "credit", "idcard", "passport", "license",
    "selfie", "private", "wechat", "wx_", "qrcode", "avatar", "icon_", "favicon",
    "密码", "密钥", "账单", "发票", "银行", "证件", "身份证", "隐私", "私密", "自拍",
    "付款", "转账", "收款", "工资", "微信", "聊天记录", "二维码", "群聊", "实名",
)
# Token keyword in path is blocked unless it belongs to known public LLM token articles.
LLM_TOKEN_ALLOW = ("省 token 指南", "告别token焦虑", "token 指南")

UV_PREP_SCRIPT = r'''
import io, json, os, re, subprocess, sys, zipfile
from pathlib import Path
import pymupdf
from pptx import Presentation
from PIL import Image

cfg = json.load(open(sys.argv[1], encoding="utf-8"))
vault = Path(cfg["vault"])
zip_path = Path(cfg["zip_path"])
out_path = Path(cfg["prep_json"])
v3_map = cfg["v3_map"]
ep_meta = cfg["ep_meta"]
clip_meta = cfg["clip_meta"]
privacy_words = tuple(cfg["privacy_words"])
token_allow = tuple(cfg["token_allow"])

def clean_txt(s):
    s = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", "", str(s or ""))
    s = re.sub(r"\\(?:frac|text|sqrt|sum|times|approx)\b", "", s)
    s = re.sub(r"/(?:Users|home|var|opt|etc)/[^\s\"'<>|]+", "[local-path]", s)
    return re.sub(r"\s+", " ", s.replace("$", "")).strip()

def is_private_path(rel):
    low = rel.lower()
    if any(w in low for w in privacy_words):
        return True
    if "token" in low and not any(a in low for a in token_allow):
        return True
    return False

def save_jpeg_bytes(im, max_side=768):
    im = im.convert("RGB")
    im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=82, optimize=True)
    return buf.getvalue()

def run_tag_of(rel):
    m = re.search(r"\b(R\d{2})\b", rel, re.IGNORECASE)
    return m.group(1).upper() if m else ""

stats = {
    "images": {"scanned": 0, "reused_v3": 0, "excluded_privacy": 0, "excluded_small": 0, "new_vlm": 0},
    "pdfs": {"scanned": 0, "total_pages": 0, "text_chapters": 0, "deck_cards": 0, "vlm_pages": 0},
    "pptxs": {"scanned": 0, "total_slides": 0, "deck_cards": 0, "vlm_slides": 0},
    "videos": {"scanned": 0, "vlm_frames": 0, "total_duration_sec": 0},
}
ready_cards = []
vlm_jobs = []
crop_idx = 0

with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
    # 1. Images (379 scanned -> reuse 50 Wave 3 + filter + queue clean incremental)
    for root, dirs, files in os.walk(vault):
        dirs[:] = [d for d in sorted(dirs) if not d.startswith(".")]
        for fn in sorted(files):
            if not fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                continue
            stats["images"]["scanned"] += 1
            fp = Path(root) / fn
            rel = str(fp.relative_to(vault))
            top = rel.split("/")[0]
            if rel in v3_map:
                v3 = v3_map[rel]
                stats["images"]["reused_v3"] += 1
                ready_cards.append({
                    "key": f"img::{rel}", "media_type": "image", "top_folder": top,
                    "category": "/".join(rel.split("/")[:2]), "group": "visual",
                    "run_tag": run_tag_of(rel), "rel_path": rel,
                    "title": clean_txt(f"[图卡] {v3.get('title_guess') or fp.stem}"),
                    "tags": [clean_txt(t) for t in (v3.get("tags") or []) if clean_txt(t)][:8],
                    "summary": clean_txt(v3.get("summary") or ""),
                    "key_numbers": [clean_txt(n) for n in (v3.get("key_numbers") or [])][:6],
                    "source_stage": "wave3_reused",
                })
                continue
            if is_private_path(rel):
                stats["images"]["excluded_privacy"] += 1
                continue
            sz = fp.stat().st_size
            try:
                with Image.open(fp) as im:
                    w, h = im.size
                    if sz < 25_000 or min(w, h) < 180 or max(w, h) < 260:
                        stats["images"]["excluded_small"] += 1
                        continue
                    jpg = save_jpeg_bytes(im, 768)
            except Exception:
                stats["images"]["excluded_small"] += 1
                continue
            crop_idx += 1
            zname = f"img_{crop_idx:04d}.jpg"
            zf.writestr(zname, jpg)
            stats["images"]["new_vlm"] += 1
            parent_hint = clean_txt(fp.parent.parent.name if fp.parent.name == "images" else fp.parent.name)[:60]
            rt = run_tag_of(rel)
            ep_hint = ep_meta.get(rt, {}).get("topic", "") if rt else ""
            vlm_jobs.append({
                "key": f"img::{rel}", "zip_name": zname, "media_type": "image",
                "top_folder": top, "category": "/".join(rel.split("/")[:2]),
                "group": "visual", "run_tag": rt, "rel_path": rel,
                "stem": clean_txt(fp.stem), "context": clean_txt(ep_hint or parent_hint),
            })

    # 2. PDFs (24 PDFs: text-rich OpenClaw Orange Book chapters + 23 slide deck PDFs)
    for fp in sorted(vault.rglob("*.pdf")):
        if any(p.startswith(".") for p in fp.relative_to(vault).parts):
            continue
        stats["pdfs"]["scanned"] += 1
        rel = str(fp.relative_to(vault))
        top = rel.split("/")[0]
        rt = run_tag_of(rel)
        doc = pymupdf.open(str(fp))
        n_pages = len(doc)
        stats["pdfs"]["total_pages"] += n_pages
        page_texts = [clean_txt(doc[i].get_text("text")) for i in range(n_pages)]
        nonzero = sum(1 for t in page_texts if len(t) > 40)

        if nonzero >= max(4, n_pages // 2):
            # Text-rich book/handbook PDF -> split into chapters + queue key visual pages
            chapters = []
            cur_title, cur_pages, cur_buf = f"{fp.stem}｜导读与目录", [], []
            for pno, txt in enumerate(page_texts, 1):
                raw_lines = [clean_txt(x) for x in doc[pno - 1].get_text("text").splitlines() if clean_txt(x)]
                head = raw_lines[0] if raw_lines else ""
                m_ch = re.match(r"^(?:Part\s*\d+|第\s*\d+\s*章|(\d{2})\s+([\u4e00-\u9fffA-Za-z].{1,36})|附录\s*[A-Z].*)", head)
                if pno >= 5 and m_ch and len(cur_buf) >= 1:
                    chapters.append((cur_title, cur_pages[:], " ".join(cur_buf)))
                    cur_title = f"{fp.stem}｜{head[:36]}"
                    cur_pages, cur_buf = [pno], [txt]
                else:
                    cur_pages.append(pno)
                    cur_buf.append(txt)
                    if len(cur_pages) >= 3 and pno >= 5:
                        chapters.append((cur_title, cur_pages[:], " ".join(cur_buf)))
                        nxt_lbl = raw_lines[0][:30] if raw_lines else f"第{pno+1}页"
                        cur_title = f"{fp.stem}｜P{pno+1} {nxt_lbl}"
                        cur_pages, cur_buf = [], []
            if cur_buf:
                chapters.append((cur_title, cur_pages[:], " ".join(cur_buf)))
            for ci, (ctitle, cpages, ctext) in enumerate(chapters, 1):
                if len(ctext) < 40:
                    continue
                prange = f"P{cpages[0]}-P{cpages[-1]}" if len(cpages) > 1 else f"P{cpages[0]}"
                stats["pdfs"]["text_chapters"] += 1
                ready_cards.append({
                    "key": f"pdf::{rel}#ch{ci:02d}", "media_type": "pdf", "top_folder": top,
                    "category": f"{top}/PDF知识章节", "group": "legacy", "run_tag": rt,
                    "rel_path": f"{rel}#{prange}",
                    "title": clean_txt(f"[PDF] {ctitle} ({prange})"),
                    "tags": ["PDF", "OpenClaw橙皮书" if "OpenClaw" in rel else clean_txt(fp.stem)[:16], prange],
                    "summary": clean_txt(ctext)[:2000],
                    "key_numbers": [], "source_stage": "pymupdf_chapter",
                })
            # Render 10 key architecture/data pages for VLM visual reading
            sample_ps = sorted({0, 4, 10, 11, 20, 30, 40, 60, 80, min(n_pages - 1, 94)})
            for pi in sample_ps:
                if pi >= n_pages: continue
                pix = doc[pi].get_pixmap(dpi=120)
                im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                crop_idx += 1
                zname = f"pdf_{crop_idx:04d}.jpg"
                zf.writestr(zname, save_jpeg_bytes(im, 768))
                stats["pdfs"]["vlm_pages"] += 1
                vlm_jobs.append({
                    "key": f"pdf::{rel}#vis_p{pi+1:02d}", "zip_name": zname, "media_type": "pdf",
                    "top_folder": top, "category": f"{top}/PDF图解页", "group": "legacy",
                    "run_tag": rt, "rel_path": f"{rel}#P{pi+1}",
                    "stem": clean_txt(f"{fp.stem} 第{pi+1}页图解"),
                    "context": clean_txt(page_texts[pi][:180]),
                })
        else:
            # Rasterized slide deck PDF (R01-R23) -> 1 deck overview card + 3 key visual pages for VLM
            ep = ep_meta.get(rt, {})
            stats["pdfs"]["deck_cards"] += 1
            ready_cards.append({
                "key": f"pdf::{rel}#deck", "media_type": "pdf", "top_folder": top,
                "category": "00-每日惊喜盒/PDF幻灯片", "group": "box_source", "run_tag": rt,
                "rel_path": rel,
                "title": clean_txt(f"[PDF] {rt} {ep.get('topic') or fp.stem} 完整幻灯片 ({n_pages}页)"),
                "tags": [x for x in ("PDF", rt, "NotebookLM幻灯片") if x],
                "summary": clean_txt(ep.get("summary") or f"{rt} 完整 NotebookLM 视觉幻灯片 PDF，共 {n_pages} 页。"),
                "key_numbers": [f"{n_pages}页"], "source_stage": "pdf_deck_meta",
            })
            picks = sorted({0, max(1, n_pages // 2), max(0, n_pages - 2)})[:3]
            for pi in picks:
                if pi >= n_pages: continue
                pix = doc[pi].get_pixmap(dpi=115)
                im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                crop_idx += 1
                zname = f"pdf_{crop_idx:04d}.jpg"
                zf.writestr(zname, save_jpeg_bytes(im, 768))
                stats["pdfs"]["vlm_pages"] += 1
                vlm_jobs.append({
                    "key": f"pdf::{rel}#p{pi+1:02d}", "zip_name": zname, "media_type": "pdf",
                    "top_folder": top, "category": "00-每日惊喜盒/PDF幻灯片", "group": "box_source",
                    "run_tag": rt, "rel_path": f"{rel}#P{pi+1}",
                    "stem": clean_txt(f"{rt} PDF幻灯片第{pi+1}页"),
                    "context": clean_txt(ep.get("topic") or fp.stem),
                })
        doc.close()

    # 3. PPTXs (23 decks: extract text if any + 3 disjoint embedded slide images per PPTX)
    for fp in sorted(vault.rglob("*.pptx")):
        if any(p.startswith(".") for p in fp.relative_to(vault).parts):
            continue
        stats["pptxs"]["scanned"] += 1
        rel = str(fp.relative_to(vault))
        top = rel.split("/")[0]
        rt = run_tag_of(rel)
        ep = ep_meta.get(rt, {})
        prs = Presentation(str(fp))
        n_slides = len(prs.slides)
        stats["pptxs"]["total_slides"] += n_slides
        all_txt = []
        slide_imgs = {}
        for si, slide in enumerate(prs.slides):
            txts = [clean_txt(sh.text) for sh in slide.shapes if getattr(sh, "has_text_frame", False) and clean_txt(sh.text)]
            if txts:
                all_txt.append(f"S{si+1}: " + " ".join(txts))
            for sh in slide.shapes:
                if sh.shape_type == 13:
                    try:
                        slide_imgs[si] = sh.image.blob
                        break
                    except Exception:
                        pass
        stats["pptxs"]["deck_cards"] += 1
        deck_sum = clean_txt(" ".join(all_txt))[:520] or clean_txt(f"{ep.get('topic') or fp.stem} 可编辑 PPTX 幻灯片，共 {n_slides} 页。{ep.get('summary') or ''}")[:520]
        ready_cards.append({
            "key": f"pptx::{rel}#deck", "media_type": "pptx", "top_folder": top,
            "category": "00-每日惊喜盒/PPTX幻灯片", "group": "box_source", "run_tag": rt,
            "rel_path": rel,
            "title": clean_txt(f"[幻灯片] {rt} {ep.get('topic') or fp.stem} 可编辑PPTX ({n_slides}页)"),
            "tags": [x for x in ("PPTX", "幻灯片", rt) if x],
            "summary": deck_sum, "key_numbers": [f"{n_slides}页"], "source_stage": "pptx_deck_meta",
        })
        # Disjoint slide indices from PDF picks (PDF took 0, n//2, n-2 -> PPTX takes 1, 35%, 72%)
        picks = sorted({min(1, n_slides - 1), max(2, int(n_slides * 0.36)), max(2, int(n_slides * 0.72))})[:3]
        for si in picks:
            blob = slide_imgs.get(si)
            if not blob: continue
            try:
                im = Image.open(io.BytesIO(blob))
                jpg = save_jpeg_bytes(im, 768)
            except Exception:
                continue
            crop_idx += 1
            zname = f"pptx_{crop_idx:04d}.jpg"
            zf.writestr(zname, jpg)
            stats["pptxs"]["vlm_slides"] += 1
            vlm_jobs.append({
                "key": f"pptx::{rel}#s{si+1:02d}", "zip_name": zname, "media_type": "pptx",
                "top_folder": top, "category": "00-每日惊喜盒/PPTX幻灯片", "group": "box_source",
                "run_tag": rt, "rel_path": f"{rel}#S{si+1}",
                "stem": clean_txt(f"{rt} PPTX核心页第{si+1}页"),
                "context": clean_txt(ep.get("topic") or fp.stem),
            })

    # 4. Videos (21 MP4s -> ffprobe metadata + 2 keyframes via ffmpeg -> VLM + clip quotes)
    for fp in sorted(vault.rglob("*.mp4")):
        if any(p.startswith(".") for p in fp.relative_to(vault).parts):
            continue
        stats["videos"]["scanned"] += 1
        rel = str(fp.relative_to(vault))
        top = rel.split("/")[0]
        rt = run_tag_of(rel)
        ep = ep_meta.get(rt, {})
        quotes = clip_meta.get(rt, "")
        dur = 0.0
        try:
            pr = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(fp)],
                capture_output=True, text=True, timeout=15,
            )
            dur = float((pr.stdout or "0").strip() or 0)
        except Exception:
            dur = 0.0
        stats["videos"]["total_duration_sec"] += round(dur, 1)
        ts_points = [max(1.0, dur * 0.20), max(2.0, dur * 0.62)] if dur > 10 else [max(0.5, dur * 0.25), max(1.0, dur * 0.65)]
        for fi, ts in enumerate(ts_points, 1):
            tmp_jpg = str(out_path.parent / f"_vf_{crop_idx}_{fi}.jpg")
            try:
                subprocess.run(
                    ["ffmpeg", "-y", "-ss", f"{ts:.2f}", "-i", str(fp), "-frames:v", "1", "-q:v", "4", tmp_jpg],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, check=True,
                )
                with Image.open(tmp_jpg) as im:
                    jpg = save_jpeg_bytes(im, 768)
                os.unlink(tmp_jpg)
            except Exception:
                if os.path.exists(tmp_jpg): os.unlink(tmp_jpg)
                continue
            crop_idx += 1
            zname = f"vid_{crop_idx:04d}.jpg"
            zf.writestr(zname, jpg)
            stats["videos"]["vlm_frames"] += 1
            mm_ss = f"{int(ts//60):02d}:{int(ts%60):02d}"
            ctx_parts = [ep.get("topic") or fp.stem, f"时长{int(round(dur))}秒", quotes[:180] if quotes else ep.get("summary", "")[:180]]
            vlm_jobs.append({
                "key": f"vid::{rel}#f{fi}", "zip_name": zname, "media_type": "video",
                "top_folder": top, "category": "00-每日惊喜盒/视频画面", "group": "box_source",
                "run_tag": rt, "rel_path": f"{rel}@{mm_ss}",
                "stem": clean_txt(f"{fp.stem} 关键帧{fi} ({mm_ss})"),
                "context": clean_txt(" ".join(x for x in ctx_parts if x)),
                "duration_sec": round(dur, 1), "timestamp_str": mm_ss,
            })

payload = {"stats": stats, "ready_cards": ready_cards, "vlm_jobs": vlm_jobs, "zip_kb": zip_path.stat().st_size // 1024}
out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"[PREP] ready_cards={len(ready_cards)} vlm_jobs={len(vlm_jobs)} zip={payload['zip_kb']}KB stats={json.dumps(stats, ensure_ascii=False)}")
'''

REMOTE_GPU_SCRIPT = r'''
import gc, hashlib, importlib.util, json, os, re, subprocess, sys, time, zipfile
import numpy as np

cfg = json.load(open("/content/mm_config.json", encoding="utf-8"))
need = []
for mod, pkg in (("qwen_vl_utils", "qwen-vl-utils"), ("sentence_transformers", "sentence-transformers"),
                 ("umap", "umap-learn"), ("accelerate", "accelerate"), ("PIL", "pillow")):
    if importlib.util.find_spec(mod) is None:
        need.append(pkg)
if need:
    print(f"[REMOTE] Installing {need}", flush=True)
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q"] + need, stdout=subprocess.DEVNULL)

import torch
from PIL import Image
from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration

assert torch.cuda.is_available(), "CUDA GPU unavailable"
props = torch.cuda.get_device_properties(0)
vram_gb = round(props.total_memory / 1024**3, 2)
gpu_info = {"gpu_name": props.name, "vram_total_gb": vram_gb, "bf16": bool(torch.cuda.is_bf16_supported())}
print(f"[REMOTE] GPU={props.name} VRAM={vram_gb}GB", flush=True)

crop_dir = "/content/mm_crops"
os.makedirs(crop_dir, exist_ok=True)
with zipfile.ZipFile("/content/mm_crops.zip", "r") as zf:
    zf.extractall(crop_dir)

def clean_s(s):
    s = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", "", str(s or ""))
    s = re.sub(r"\\(?:frac|text|sqrt|sum|times|approx)\b", "", s)
    return re.sub(r"\s+", " ", s.replace("$", "")).strip()

def parse_json_obj(txt):
    s = txt.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, flags=re.S)
    for cand in ([m.group(1)] if m else []) + [s]:
        try:
            o = json.loads(cand)
            if isinstance(o, dict): return o
        except Exception:
            pass
    a, b = s.find("{"), s.rfind("}")
    if a != -1 and b > a:
        try:
            o = json.loads(s[a:b+1])
            if isinstance(o, dict): return o
        except Exception:
            pass
    return None

# Phase 1: Batched Qwen2.5-VL-7B-Instruct on all incremental visual crops
vlm_jobs = cfg["vlm_jobs"]
vlm_model_id = cfg.get("vlm_model", "Qwen/Qwen2.5-VL-7B-Instruct")
t_vlm0 = time.perf_counter()
vlm_results = {}
if os.path.exists("/content/mm_vlm_ckpt.json"):
    try:
        vlm_results = json.load(open("/content/mm_vlm_ckpt.json", encoding="utf-8"))
        print(f"[REMOTE] Resumed VLM ckpt: {len(vlm_results)} items", flush=True)
    except Exception:
        vlm_results = {}
todo_vlm = [jb for jb in vlm_jobs if jb["key"] not in vlm_results]
vlm_peak_gb = 0.0

if todo_vlm:
    torch.cuda.empty_cache(); torch.cuda.reset_peak_memory_stats()
    dtype = torch.bfloat16 if gpu_info["bf16"] else torch.float16
    max_px = (420 if vram_gb >= 32 else 336) * 28 * 28
    bs = 8 if vram_gb >= 32 else 4
    processor = AutoProcessor.from_pretrained(vlm_model_id, min_pixels=196 * 28 * 28, max_pixels=max_px)
    processor.tokenizer.padding_side = "left"
    model = Qwen2_5_VLForConditionalGeneration.from_pretrained(vlm_model_id, dtype=dtype, device_map={"": 0}).eval()
    print(f"[REMOTE] Loaded {vlm_model_id} in {time.perf_counter()-t_vlm0:.1f}s bs={bs} max_px={max_px} todo={len(todo_vlm)}", flush=True)

    PROMPT_TMPL = (
        "你是知识库视觉索引专家。结合参考背景「{ctx}」，阅读这张{kind}并严格只输出一个合法JSON（禁emoji、禁LaTeX）：\n"
        '{{"title":"16字内核心标题","summary":"60到110字简体中文大白话摘要，提炼核心论点或数据","tags":["3到5个中文关键词"]}}'
    )
    KIND_CN = {"image": "知识图卡/文章配图", "pdf": "PDF页面图解", "pptx": "幻灯片核心页", "video": "视频关键画面"}

    def run_batch(batch):
        imgs, texts = [], []
        for jb in batch:
            im = Image.open(os.path.join(crop_dir, jb["zip_name"])).convert("RGB")
            p = PROMPT_TMPL.format(ctx=(jb.get("context") or jb["stem"])[:80], kind=KIND_CN.get(jb["media_type"], "图卡"))
            msg = [{"role": "user", "content": [{"type": "image", "image": im}, {"type": "text", "text": p}]}]
            imgs.append(im)
            texts.append(processor.apply_chat_template(msg, tokenize=False, add_generation_prompt=True))
        inputs = processor(text=texts, images=imgs, padding=True, return_tensors="pt").to("cuda")
        with torch.inference_mode():
            out_ids = model.generate(**inputs, max_new_tokens=145, do_sample=False)
        trimmed = [o[len(i):] for i, o in zip(inputs.input_ids, out_ids)]
        return processor.batch_decode(trimmed, skip_special_tokens=True)

    done = 0
    for start in range(0, len(todo_vlm), bs):
        batch = todo_vlm[start : start + bs]
        try:
            outs = run_batch(batch)
        except RuntimeError as e:
            if "out of memory" in str(e).lower():
                torch.cuda.empty_cache()
                outs = []
                for single in batch:
                    outs.extend(run_batch([single]))
            else:
                raise
        for jb, raw_txt in zip(batch, outs):
            obj = parse_json_obj(raw_txt) or {}
            t_g = clean_s(obj.get("title") or jb["stem"])[:42]
            sm_g = clean_s(obj.get("summary") or raw_txt[:150])
            tags_g = [clean_s(x) for x in (obj.get("tags") or []) if clean_s(x)][:6]
            vlm_results[jb["key"]] = {"title_guess": t_g, "summary": sm_g, "tags": tags_g}
        done += len(batch)
        if done % 32 == 0 or done == len(todo_vlm):
            print(f"[REMOTE] VLM {len(vlm_results)}/{len(vlm_jobs)} elapsed={time.perf_counter()-t_vlm0:.1f}s", flush=True)
            with open("/content/mm_vlm_ckpt.json", "w", encoding="utf-8") as cf:
                json.dump(vlm_results, cf, ensure_ascii=False)

    vlm_peak_gb = round(torch.cuda.max_memory_allocated() / 1024**3, 2)
    del model, processor
    gc.collect()
    torch.cuda.empty_cache()

vlm_sec = round(time.perf_counter() - t_vlm0, 2)
print(f"[REMOTE] VLM phase done: {len(vlm_results)} items in {vlm_sec}s peak_vram={vlm_peak_gb}GB", flush=True)

# Merge ALL cross-media documents: notes + ready_cards + vlm_jobs
PREFIX = {"note": "", "image": "[图卡] ", "pdf": "[PDF] ", "pptx": "[幻灯片] ", "video": "[视频] "}
all_docs = []
for n in cfg["notes"]:
    all_docs.append({
        "key": n["key"], "hash": n["hash"], "media_type": "note",
        "top_folder": n["top_folder"], "category": n["category"],
        "group": n["group"], "run_tag": n.get("run_tag", ""),
        "title": clean_s(n["title"]), "tags": [clean_s(t) for t in n.get("tags", [])][:8],
        "summary": clean_s(n["summary"])[:2000], "rel_path": n["key"],
    })
for c in cfg["ready_cards"]:
    h = hashlib.sha1((c["title"] + "\n" + c["summary"][:760]).encode("utf-8")).hexdigest()[:16]
    all_docs.append({
        "key": c["key"], "hash": h, "media_type": c["media_type"],
        "top_folder": c["top_folder"], "category": c["category"],
        "group": c["group"], "run_tag": c.get("run_tag", ""),
        "title": clean_s(c["title"]), "tags": [clean_s(t) for t in c.get("tags", [])][:8],
        "summary": clean_s(c["summary"])[:2000], "rel_path": c.get("rel_path", c["key"]),
    })
for jb in vlm_jobs:
    vr = vlm_results.get(jb["key"], {})
    mt = jb["media_type"]
    raw_t = vr.get("title_guess") or jb["stem"]
    pfx = PREFIX.get(mt, "")
    rt = jb.get("run_tag", "")
    title = f"{pfx}{rt + ' ' if rt and rt not in raw_t else ''}{raw_t}".strip()
    ctx = clean_s(jb.get("context", ""))
    summ = clean_s(vr.get("summary") or ctx or jb["stem"])
    if ctx and ctx[:20] not in summ:
        summ = f"{summ}（来源背景：{ctx[:140]}）"
    tags = list(dict.fromkeys([mt.upper(), *( [rt] if rt else [] ), *(vr.get("tags") or [])]))[:8]
    h = hashlib.sha1((title + "\n" + summ[:760]).encode("utf-8")).hexdigest()[:16]
    all_docs.append({
        "key": jb["key"], "hash": h, "media_type": mt,
        "top_folder": jb["top_folder"], "category": jb["category"],
        "group": jb["group"], "run_tag": rt, "title": clean_s(title),
        "tags": tags, "summary": summ[:2000], "rel_path": jb.get("rel_path", jb["key"]),
    })

# Phase 2: BAAI/bge-m3 FP16 unified embeddings (reusing unchanged cache)
t_emb0 = time.perf_counter()
from sentence_transformers import SentenceTransformer
import umap
from sklearn.cluster import HDBSCAN

cache_by_key, cache_by_hash = {}, {}
if os.path.exists("/content/embeddings_cache.npz"):
    try:
        z = np.load("/content/embeddings_cache.npz", allow_pickle=False)
        zfiles = set(z.files)
        if "hashes" in zfiles and "embeddings" in zfiles:
            embs_c = z["embeddings"]
            if "keys" in zfiles:
                for k, h, e in zip(z["keys"], z["hashes"], embs_c):
                    cache_by_key[str(k)] = (str(h), e.astype(np.float32))
            for h, e in zip(z["hashes"], embs_c):
                cache_by_hash[str(h)] = e.astype(np.float32)
        print(f"[REMOTE] Loaded cache keys={len(cache_by_key)} hashes={len(cache_by_hash)}", flush=True)
    except Exception as exc:
        print(f"[REMOTE] Cache skipped: {exc}", flush=True)

emb_list = [None] * len(all_docs)
to_idx, to_txt = [], []
for i, d in enumerate(all_docs):
    hit_k = cache_by_key.get(d["key"])
    hit_h = cache_by_hash.get(d["hash"])
    if hit_k and hit_k[0] == d["hash"]:
        emb_list[i] = hit_k[1]
    elif hit_h is not None:
        emb_list[i] = hit_h
    else:
        to_idx.append(i)
        t_str = f"标题：{d['title']}\n类型：{d['media_type']}\n目录：{d['category']}\n标签：{' '.join(d['tags'])}\n内容：{d['summary']}"
        to_txt.append(t_str)

emb_peak_gb = 0.0
if to_idx:
    torch.cuda.empty_cache(); torch.cuda.reset_peak_memory_stats()
    st_model = SentenceTransformer("BAAI/bge-m3", device="cuda")
    st_model.half()
    new_emb = st_model.encode(to_txt, batch_size=32, normalize_embeddings=True, show_progress_bar=False)
    for idx, vec in zip(to_idx, new_emb):
        emb_list[idx] = vec.astype(np.float32)
    emb_peak_gb = round(torch.cuda.max_memory_allocated() / 1024**3, 2)
    del st_model
    gc.collect()
    torch.cuda.empty_cache()

emb = np.vstack(emb_list).astype(np.float32)
emb /= np.clip(np.linalg.norm(emb, axis=1, keepdims=True), 1e-12, None)
embed_sec = round(time.perf_counter() - t_emb0, 2)
print(f"[REMOTE] Embedded shape={emb.shape} reused={len(all_docs)-len(to_idx)} new={len(to_idx)} sec={embed_sec}s peak={emb_peak_gb}GB", flush=True)

# Save full embeddings for both RAG vectors and future incremental cache
doc_ids = np.array([f"doc-{i}" for i in range(len(all_docs))])
np.savez_compressed(
    "/content/all_embeddings.npz",
    doc_ids=doc_ids,
    keys=np.array([d["key"] for d in all_docs]),
    hashes=np.array([d["hash"] for d in all_docs]),
    embeddings=emb.astype(np.float16),
)

# Phase 3: Cosine similarity matrix + cross-media & box-legacy discovery + UMAP + HDBSCAN
t_sim0 = time.perf_counter()
sim = emb @ emb.T
np.fill_diagonal(sim, -1.0)
n_total = len(all_docs)

def norm_t(t):
    t = re.sub(r"^\[[^\]]+\]\s*", "", t)
    t = re.sub(r"^\d{4}-\d{2}-\d{2}[-_\s]*", "", t)
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", t.lower())

ntitles = [norm_t(d["title"]) for d in all_docs]
neighbors, densities = [], []
for i in range(n_total):
    row = sim[i]
    top_k = np.argpartition(row, -min(40, n_total - 1))[-min(40, n_total - 1):]
    top_k = top_k[np.argsort(row[top_k])[::-1]]
    nbrs, top5_s = [], []
    for j in top_k:
        j = int(j)
        if ntitles[i] and ntitles[i] == ntitles[j]:
            continue
        sc = float(row[j])
        if len(top5_s) < 5:
            top5_s.append(sc)
        if len(nbrs) < 6:
            nbrs.append({
                "id": j, "sim": round(sc, 4),
                "cross_folder": all_docs[i]["top_folder"] != all_docs[j]["top_folder"],
                "cross_media": all_docs[i]["media_type"] != all_docs[j]["media_type"],
            })
        if len(nbrs) >= 6 and len(top5_s) >= 5:
            break
    neighbors.append(nbrs)
    densities.append(round(float(np.mean(top5_s)) if top5_s else 0.0, 4))

# Box main <-> Legacy note bridges
box_links, seen_bl = [], set()
for i, d in enumerate(all_docs):
    if d["media_type"] != "note" or d["group"] != "box_main":
        continue
    row = sim[i]
    cands = [j for j, o in enumerate(all_docs) if o["media_type"] == "note" and o["group"] == "legacy"]
    cands.sort(key=lambda j: float(row[j]), reverse=True)
    for j in cands[:6]:
        if ntitles[i] and ntitles[i] == ntitles[j]: continue
        if (i, j) in seen_bl: continue
        seen_bl.add((i, j))
        box_links.append({
            "box_id": i, "legacy_id": j, "similarity": round(float(row[j]), 4),
            "box_title": d["title"], "box_run": d["run_tag"], "box_summary": d["summary"][:180],
            "legacy_title": all_docs[j]["title"], "legacy_folder": all_docs[j]["top_folder"],
            "legacy_category": all_docs[j]["category"], "legacy_summary": all_docs[j]["summary"][:180],
        })
        break
box_links.sort(key=lambda x: x["similarity"], reverse=True)

# Cross-media hidden links: non-note (pdf/image/pptx/video) <-> legacy/different-episode note
cm_links, seen_cm = [], set()
per_media_cap = {"pdf": 10, "image": 10, "pptx": 6, "video": 6}
per_media_cnt = {"pdf": 0, "image": 0, "pptx": 0, "video": 0}
cand_pairs = []
for i, d in enumerate(all_docs):
    if d["media_type"] == "note":
        continue
    row = sim[i]
    top_n = np.argpartition(row, -min(35, n_total - 1))[-min(35, n_total - 1):]
    top_n = top_n[np.argsort(row[top_n])[::-1]]
    for j in top_n:
        j = int(j)
        o = all_docs[j]
        if o["media_type"] != "note": continue
        if d["top_folder"] == o["top_folder"]: continue
        # Skip trivial same-episode self-link (e.g. R01 pdf <-> R01 note)
        if d["run_tag"] and d["run_tag"] == o["run_tag"]: continue
        if ntitles[i] and ntitles[i] == ntitles[j]: continue
        cand_pairs.append((float(row[j]), i, j))
cand_pairs.sort(reverse=True)
used_src, used_dst = set(), set()
for sc, i, j in cand_pairs:
    mt = all_docs[i]["media_type"]
    if per_media_cnt[mt] >= per_media_cap[mt]:
        continue
    if i in used_src or j in used_dst or (i, j) in seen_cm:
        continue
    used_src.add(i); used_dst.add(j); seen_cm.add((i, j)); per_media_cnt[mt] += 1
    cm_links.append({
        "media_id": i, "note_id": j, "media_type": mt, "similarity": round(sc, 4),
        "media_title": all_docs[i]["title"], "media_category": all_docs[i]["category"],
        "media_summary": all_docs[i]["summary"][:160],
        "note_title": all_docs[j]["title"], "note_folder": all_docs[j]["top_folder"],
        "note_category": all_docs[j]["category"], "note_summary": all_docs[j]["summary"][:160],
    })
    if len(cm_links) >= 28:
        break

sim_sec = round(time.perf_counter() - t_sim0, 2)

t_u0 = time.perf_counter()
coords_2d = umap.UMAP(n_neighbors=18, min_dist=0.14, metric="cosine", random_state=42).fit_transform(emb)
coords_10d = umap.UMAP(n_components=10, n_neighbors=18, min_dist=0.0, metric="cosine", random_state=42).fit_transform(emb)
umap_sec = round(time.perf_counter() - t_u0, 2)

t_h0 = time.perf_counter()
labels = HDBSCAN(min_cluster_size=14, min_samples=5, metric="euclidean").fit_predict(coords_10d)
hdb_sec = round(time.perf_counter() - t_h0, 2)

# Normalize coords with soft tanh compression for balanced 390px canvas
cx = coords_2d[:, 0] - np.median(coords_2d[:, 0])
cy = coords_2d[:, 1] - np.median(coords_2d[:, 1])
sc_x = max(float(np.percentile(np.abs(cx), 82)), 1e-6)
sc_y = max(float(np.percentile(np.abs(cy), 82)), 1e-6)
nx = np.tanh(cx / (sc_x * 1.15)) * 0.92
ny = np.tanh(cy / (sc_y * 1.15)) * 0.92

nodes = []
media_counts = {"note": 0, "image": 0, "pdf": 0, "pptx": 0, "video": 0}
folder_counts = {}
group_counts = {}
for i, d in enumerate(all_docs):
    mt = d["media_type"]
    media_counts[mt] = media_counts.get(mt, 0) + 1
    folder_counts[d["top_folder"]] = folder_counts.get(d["top_folder"], 0) + 1
    group_counts[d["group"]] = group_counts.get(d["group"], 0) + 1
    nodes.append({
        "id": i, "doc_id": f"doc-{i}", "key": d["key"], "rel_path": d["rel_path"],
        "media_type": mt, "title": d["title"], "top_folder": d["top_folder"],
        "category": d["category"], "group": d["group"], "run_tag": d["run_tag"],
        "tags": d["tags"], "summary": d["summary"],
        "x": round(float(nx[i]), 4), "y": round(float(ny[i]), 4),
        "cluster": int(labels[i]), "density": densities[i], "neighbors": neighbors[i],
    })

cluster_ids = sorted({int(c) for c in labels if int(c) >= 0})
clusters = []
for cid in cluster_ids:
    mems = [nd for nd in nodes if nd["cluster"] == cid]
    mems.sort(key=lambda nd: nd["density"], reverse=True)
    tf = {}
    for nd in mems:
        tf[nd["top_folder"]] = tf.get(nd["top_folder"], 0) + 1
    clusters.append({
        "id": cid, "size": len(mems),
        "box_count": sum(1 for nd in mems if nd["group"] in ("box_main", "box_source")),
        "cx": round(sorted(nd["x"] for nd in mems)[len(mems) // 2], 4),
        "cy": round(sorted(nd["y"] for nd in mems)[len(mems) // 2], 4),
        "top_folders": [{"folder": k, "count": v} for k, v in sorted(tf.items(), key=lambda kv: -kv[1])[:3]],
        "representatives": [{"id": nd["id"], "title": nd["title"], "folder": nd["top_folder"]} for nd in mems[:4]],
    })
clusters.sort(key=lambda c: c["size"], reverse=True)

islands = []
for nd in sorted(nodes, key=lambda x: x["density"]):
    if nd["density"] <= 0.05: continue
    nb0 = nd["neighbors"][0] if nd["neighbors"] else None
    islands.append({
        "id": nd["id"], "title": nd["title"], "media_type": nd["media_type"],
        "top_folder": nd["top_folder"], "category": nd["category"],
        "density": nd["density"], "max_sim": nb0["sim"] if nb0 else 0.0,
        "nearest_title": nodes[nb0["id"]]["title"] if nb0 else "", "summary": nd["summary"][:140],
    })
    if len(islands) >= 16: break

result = {
    "meta": {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "model": "BAAI/bge-m3 + Qwen2.5-VL-7B-Instruct",
        "vlm_model": vlm_model_id, "embed_model": "BAAI/bge-m3",
        "precision": "bf16+fp16", "embed_dim": int(emb.shape[1]),
        "gpu_name": props.name, "vram_total_gb": vram_gb,
        "peak_vram_gb": max(vlm_peak_gb, emb_peak_gb),
        "vlm_peak_vram_gb": vlm_peak_gb, "embed_peak_vram_gb": emb_peak_gb,
        "total_notes": n_total, "total_nodes": n_total,
        "media_counts": media_counts, "group_counts": group_counts,
        "folder_counts": dict(sorted(folder_counts.items(), key=lambda kv: -kv[1])),
        "reused_embeddings": len(all_docs) - len(to_idx),
        "computed_embeddings": len(to_idx), "vlm_processed": len(vlm_results),
        "cluster_count": len(clusters), "noise_count": int(np.sum(labels < 0)),
        "mean_density": round(float(np.mean(densities)), 4),
        "timings_sec": {"vlm": vlm_sec, "embed": embed_sec, "similarity": sim_sec,
                        "umap": umap_sec, "hdbscan": hdb_sec,
                        "total": round(vlm_sec + embed_sec + sim_sec + umap_sec + hdb_sec, 2)},
    },
    "clusters": clusters, "box_legacy_links": box_links[:20],
    "cross_media_links": cm_links, "islands": islands, "nodes": nodes,
}
with open("/content/mm_result.json", "w", encoding="utf-8") as rf:
    json.dump(result, rf, ensure_ascii=False)
print(f"[REMOTE] ALL DONE total_nodes={n_total} clusters={len(clusters)} cm_links={len(cm_links)} media={media_counts}", flush=True)
'''

def _load_episode_and_clip_meta(notes: list[dict]) -> tuple[dict, dict]:
    ep_meta: dict[str, dict] = {}
    for n in notes:
        rt = n.get("run_tag", "")
        if rt and n.get("group") == "box_main":
            ep_meta[rt] = {"topic": n["title"], "summary": n["summary"][:280]}
    clip_meta: dict[str, str] = {}
    if CLIPS_INDEX.is_file():
        try:
            ci = json.loads(CLIPS_INDEX.read_text(encoding="utf-8"))
            for ep in ci.get("episodes", ci.get("items", [])):
                rn = ep.get("run_number")
                if not rn:
                    continue
                rt = f"R{int(rn):02d}"
                qs = " ".join(str(c.get("quote", "")) for c in (ep.get("clips") or [])[:3])
                if qs:
                    clip_meta[rt] = sm.strip_emoji_and_latex(qs)[:260]
        except Exception:
            pass
    return ep_meta, clip_meta


def prepare_local(vault: Path, work_dir: Path) -> dict:
    work_dir.mkdir(parents=True, exist_ok=True)
    note_info = sm.collect_vault(vault, STARMAP_OUT_DIR)
    corpus = json.loads((STARMAP_OUT_DIR / "sanitized_corpus.json").read_text(encoding="utf-8"))
    notes = corpus["notes"] if isinstance(corpus, dict) else corpus
    ep_meta, clip_meta = _load_episode_and_clip_meta(notes)

    v3_map: dict[str, dict] = {}
    if V3_VISUAL_INDEX.is_file():
        try:
            v3 = json.loads(V3_VISUAL_INDEX.read_text(encoding="utf-8"))
            for it in v3.get("items", []):
                if it.get("rel_path"):
                    v3_map[it["rel_path"]] = it
        except Exception:
            pass

    zip_path = work_dir / "mm_crops.zip"
    prep_json = work_dir / "mm_prep.json"
    cfg_path = work_dir / "mm_prep_cfg.json"
    script_path = work_dir / "_uv_prep.py"
    cfg_path.write_text(json.dumps({
        "vault": str(vault), "zip_path": str(zip_path), "prep_json": str(prep_json),
        "v3_map": v3_map, "ep_meta": ep_meta, "clip_meta": clip_meta,
        "privacy_words": list(IMG_PRIVACY_WORDS), "token_allow": list(LLM_TOKEN_ALLOW),
    }, ensure_ascii=False), encoding="utf-8")
    script_path.write_text(UV_PREP_SCRIPT, encoding="utf-8")
    subprocess.run(
        ["uv", "run", "--with", "pymupdf", "--with", "python-pptx", "--with", "pillow",
         "python3", str(script_path), str(cfg_path)],
        check=True,
    )
    prep = json.loads(prep_json.read_text(encoding="utf-8"))
    # Permanent hygiene brake + strict secret redaction before cloud upload
    rcnt: Counter = Counter()
    hy_dropped: Counter = Counter()
    clean_notes = []
    for n in notes:
        noisy, rsn = hy.is_backend_noise(n["title"], path=n.get("key", ""), folder=n.get("category", n.get("top_folder", "")), summary=n.get("summary", ""))
        if noisy:
            hy_dropped[rsn] += 1
            continue
        n["title"] = hy.clean_human_title(n["title"], path=n.get("key", "")) or n["title"]
        n["summary"] = hy.clean_human_excerpt(n["summary"], title=n["title"], max_len=760)
        if len(n["summary"]) >= 12:
            clean_notes.append(n)
    clean_ready = []
    for card in prep["ready_cards"]:
        noisy, rsn = hy.is_backend_noise(card["title"], path=card.get("rel_path", card["key"]), folder=card.get("category", card["top_folder"]), summary=card.get("summary", ""))
        if noisy:
            hy_dropped[rsn] += 1
            continue
        card["title"] = hy.clean_human_title(sm.redact_text(card["title"], rcnt), path=card.get("rel_path", ""))
        card["summary"] = hy.clean_human_excerpt(sm.redact_text(card["summary"], rcnt), title=card["title"], max_len=760)
        clean_ready.append(card)
    clean_vlm = []
    for jb in prep["vlm_jobs"]:
        noisy, rsn = hy.is_backend_noise(jb["stem"], path=jb.get("rel_path", jb["key"]), folder=jb.get("category", jb["top_folder"]), summary=jb.get("context", ""))
        if noisy:
            hy_dropped[rsn] += 1
            continue
        clean_vlm.append(jb)
    prep["ready_cards"], prep["vlm_jobs"] = clean_ready, clean_vlm
    prep["hygiene_dropped"] = dict(hy_dropped)
    prep["note_stats"] = note_info["stats"]
    prep["notes_count"] = len(clean_notes)
    prep["projected_total_nodes"] = len(clean_notes) + len(clean_ready) + len(clean_vlm)
    cfg_payload = json.dumps({
        "vlm_model": "Qwen/Qwen2.5-VL-7B-Instruct",
        "notes": clean_notes,
        "ready_cards": clean_ready,
        "vlm_jobs": clean_vlm,
    }, ensure_ascii=False)
    leaks = sm.audit_text_payload(cfg_payload, label="mm_config_upload")
    if leaks:
        raise RuntimeError(f"Pre-upload privacy audit failed: {leaks[:5]}")
    (work_dir / "mm_config.json").write_text(cfg_payload, encoding="utf-8")
    prep_json.write_text(json.dumps(prep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[MM] 预处理完成：笔记 {len(notes)} + 就绪多模态卡 {len(prep['ready_cards'])} + 待 VLM 批跑 {len(prep['vlm_jobs'])} = 预计 {prep['projected_total_nodes']} 跨介质节点（零泄露审计通过）", flush=True)
    return prep


def run_colab_gpu(work_dir: Path, gpu: str = "L4", fallback_gpu: str = "A100") -> tuple[Path, Path, dict, dict]:
    cfg_path = work_dir / "mm_config.json"
    zip_path = work_dir / "mm_crops.zip"
    res_path = work_dir / "mm_result.json"
    emb_path = work_dir / "all_embeddings.npz"
    remote_py = work_dir / "_remote_mm_gpu.py"
    remote_py.write_text(REMOTE_GPU_SCRIPT, encoding="utf-8")

    runner = lab.ColabRunner()
    u_before = runner.usage()
    last_err = None
    for try_gpu in [g for g in (gpu, fallback_gpu) if g]:
        try:
            with runner.session(gpu=try_gpu, tag="mm-vault", alloc_timeout=220, attempts=2) as h:
                print(f"[MM] 已获 {try_gpu} ({h['alloc_sec']}s)，上传语料与图包...", flush=True)
                runner.upload(h, str(cfg_path), "/content/mm_config.json", timeout=180)
                runner.upload(h, str(zip_path), "/content/mm_crops.zip", timeout=300)
                cache_npz = STARMAP_OUT_DIR / "embeddings_cache.npz"
                if cache_npz.is_file():
                    runner.upload(h, str(cache_npz), "/content/embeddings_cache.npz", timeout=180)
                ckpt_local = work_dir / "mm_vlm_ckpt.json"
                if ckpt_local.is_file():
                    runner.upload(h, str(ckpt_local), "/content/mm_vlm_ckpt.json", timeout=120)
                rc, _, _, dt_s = runner.exec_script(h, str(remote_py), idle_timeout=600, wall_timeout=2400, stream=True)
                try:
                    runner.download(h, "/content/mm_vlm_ckpt.json", str(ckpt_local), timeout=120)
                except Exception:
                    pass
                if rc != 0:
                    raise RuntimeError(f"远端 GPU 脚本返回 rc={rc} ({dt_s}s)")
                runner.download(h, "/content/mm_result.json", str(res_path), timeout=240)
                runner.download(h, "/content/all_embeddings.npz", str(emb_path), timeout=240)
                print(f"[MM] 远端完成 ({dt_s}s)，结果与向量已回传并销毁 VM", flush=True)
            u_after = runner.usage()
            return res_path, emb_path, u_before, u_after
        except Exception as exc:
            last_err = exc
            print(f"[MM] GPU={try_gpu} 失败（{exc}），尝试下一档...", flush=True)
    raise RuntimeError(f"Colab GPU 分配或执行失败: {last_err}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Wave 4 全库非文本资产大扫荡与 2,000+ 跨介质语义星图 CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("prepare", "run", "build", "clean"):
        sp = sub.add_parser(name)
        sp.add_argument("--vault", type=Path, default=VAULT_ROOT)
        sp.add_argument("--work-dir", type=Path, default=VLM_OUT_DIR / "wave4_work")
        if name == "run":
            sp.add_argument("--gpu", default="L4", choices=["A100", "L4", "T4"])
            sp.add_argument("--fallback-gpu", default="A100", choices=["A100", "L4", "T4", ""])
            sp.add_argument("--skip-prepare", action="store_true")
        if name in ("run", "build", "clean"):
            sp.add_argument("--deploy", action="store_true")
            sp.add_argument("--archive", action="store_true")
    args = ap.parse_args()
    if args.cmd == "prepare":
        prepare_local(args.vault, args.work_dir)
        return 0
    if args.cmd == "build":
        info = mm_render.build_all_outputs(args.work_dir, deploy=args.deploy, archive=args.archive)
        print("[MM] BUILD_OK:", json.dumps(info, ensure_ascii=False))
        return 0
    if args.cmd == "clean":
        info = mm_render.clean_existing_artifacts(args.work_dir, deploy=args.deploy, archive=args.archive)
        print("[MM] CLEAN_OK:", json.dumps(info, ensure_ascii=False))
        return 0
    if args.cmd == "run":
        if not args.skip_prepare:
            prepare_local(args.vault, args.work_dir)
        run_colab_gpu(args.work_dir, gpu=args.gpu, fallback_gpu=args.fallback_gpu)
        active, raw = sm.check_active_assignments()
        print(f"[MM] post-run Active assignments: {active}", flush=True)
        if active != 0:
            print(raw, flush=True)
        info = mm_render.build_all_outputs(args.work_dir, deploy=args.deploy, archive=args.archive)
        print("[MM] RUN_OK:", json.dumps(info, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
