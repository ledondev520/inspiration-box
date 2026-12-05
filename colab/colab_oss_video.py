#!/usr/bin/env python3
"""
colab_oss_video.py — Colab GPU (L4/A100) Wave 2 extensions:
  batch-clips  Single hot L4 session: faster-whisper large-v3 (batched fp16) across all long podcasts
               + same-GPU Qwen/Qwen2.5-7B-Instruct semantic Top-3 ~30s complete-sentence highlight picker
               + lossless ffmpeg MP3 slicing into Obsidian 音频/Rxx-clip-01..03.mp3 + clips_index.json.
  gen-video    Colab A100 open-source video generation (Wan-AI/Wan2.1-T2V-1.3B-Diffusers or LTX-Video)
               outputting web-compatible H.264 MP4s + first/mid-frame JPGs + Drive archive.

Imports ColabSession / ffprobe_audio / sentence-boundary helpers from colab_oss_media.py.
All runs use isolated ADC credentials + guaranteed try/finally VM teardown.
"""
import argparse, gzip, json, os, re, shutil, subprocess, sys, tarfile, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import colab_oss_media as media

DEFAULT_OBSIDIAN_AUDIO = os.path.expanduser(
    "~/Library/Mobile Documents/iCloud~md~obsidian/Documents/MyObsidianVault/00-每日惊喜盒/音频"
)
DEFAULT_CLIPS_INDEX = os.path.expanduser("~/.ultra-kit/colab_oss_media_out/clips_index.json")
DEFAULT_VIDEO_OUT = os.path.expanduser("~/.ultra-kit/colab_oss_media_out/videos")
DEFAULT_DRIVE_VIDEOS = "gdrive:ai-workspace/colab-oss-lab/videos/"
DEFAULT_DRIVE_AUDIO = "gdrive:ai-workspace/colab-oss-lab/audio-clips/"

VIDEO_MODEL_PRESETS = {
    "wan2.1-1.3b": {
        "repo": "Wan-AI/Wan2.1-T2V-1.3B-Diffusers",
        "arch": "wan",
        "width": 832,
        "height": 480,
        "num_frames": 65,
        "fps": 16,
        "steps": 30,
        "guidance": 5.0,
    },
    "ltx-video": {
        "repo": "Lightricks/LTX-Video",
        "arch": "ltx",
        "width": 768,
        "height": 512,
        "num_frames": 81,
        "fps": 24,
        "steps": 30,
        "guidance": 3.0,
    },
}

DEFAULT_VIDEO_PROMPTS = [
    {
        "slug": "daylight-desk-motion",
        "title": "日光书桌手冲微风动态封面",
        "prompt": (
            "Slow cinematic editorial film shot for Kinfolk magazine in bright natural morning daylight, "
            "sunlit warm cream linen desk beside an open window, gentle breeze slowly swaying eucalyptus leaves "
            "casting soft dancing shadows over a handmade matte ceramic cup of pour-over coffee with delicate "
            "rising wisps of steam beside an open cream paper notebook, calm minimal Scandinavian aesthetic, "
            "smooth steady camera, shallow depth of field, warm ivory and muted sage tones"
        ),
    },
    {
        "slug": "courtyard-water-ripples",
        "title": "白昼庭院光影水波动态封面",
        "prompt": (
            "Serene daytime architectural editorial video shot in a quiet Kyoto and Nordic courtyard pavilion, "
            "warm off-white textured limewash plaster wall with slowly swaying dappled morning sunlight through "
            "olive tree branches, gentle concentric water ripples moving across a shallow carved limestone basin, "
            "warm sand travertine and soft botanical green accents, peaceful natural daylight, steady tripod shot, "
            "high-end design magazine cover motion aesthetic"
        ),
    },
]

VIDEO_NEGATIVE_PROMPT = (
    "dark background, night, neon, cyberpunk, blurry, distorted, flicker, morphing artifacts, "
    "text, watermark, logo, shaky camera, low quality, oversaturated, harsh contrast"
)


def fmt_mmss(sec):
    sec = max(0, int(round(sec)))
    m, s = divmod(sec, 60)
    return f"{m:02d}:{s:02d}"


def discover_long_podcasts(audio_dir, min_mb=5.0, run_filter=None):
    items = []
    for fn in sorted(os.listdir(audio_dir)):
        if not fn.lower().endswith(".mp3") or "-clip-" in fn.lower():
            continue
        m = re.match(r"^R(\d{2})-", fn, re.IGNORECASE)
        if not m:
            continue
        run_num = int(m.group(1))
        if run_filter and run_num not in run_filter:
            continue
        full = os.path.join(audio_dir, fn)
        sz = os.path.getsize(full)
        if sz < min_mb * 1024 * 1024:
            continue
        probe = media.ffprobe_audio(full)
        items.append({
            "run_number": run_num,
            "run_tag": f"R{run_num:02d}",
            "filename": fn,
            "local_path": full,
            "size_bytes": sz,
            "duration_sec": probe["duration_sec"],
        })
    return items


def build_candidate_windows(segments, audio_dur, clip_min=24.0, clip_max=36.0, target_sec=30.0, max_cands=18):
    """Build complete-sentence ~30s candidate windows distributed across early/mid/late zones."""
    sentences = media.build_sentences_from_words(segments)
    raw = []
    n = len(sentences)
    for i in range(n):
        t_start = sentences[i]["start"]
        if t_start < 12.0 or t_start > max(30.0, audio_dur - 20.0):
            continue
        for j in range(i, min(n, i + 14)):
            t_end = sentences[j]["end"]
            dur = t_end - t_start
            if dur < clip_min:
                continue
            if dur > clip_max:
                break
            win = sentences[i : j + 1]
            if not win[-1]["terminal"]:
                continue
            prev_end = sentences[i - 1]["end"] if i > 0 else 0.0
            next_start = sentences[j + 1]["start"] if j + 1 < n else audio_dur
            cut_start = round(max(0.0, t_start - min(0.15, max(0.0, (t_start - prev_end) * 0.45))), 3)
            cut_end = round(min(audio_dur, t_end + min(0.25, max(0.0, (next_start - t_end) * 0.45))), 3)
            raw.append({
                "heuristic_score": media.score_highlight_window(win, target_sec=target_sec),
                "start": cut_start,
                "end": cut_end,
                "duration_sec": round(cut_end - cut_start, 3),
                "text": "".join(s["text"] for s in win),
                "sentences": [{"start": s["start"], "end": s["end"], "text": s["text"]} for s in win],
            })

    if not raw:
        return [], len(sentences)

    # Pick non-overlapping diverse high-scoring candidates across the entire timeline
    selected = []
    min_gap = max(25.0, audio_dur / (max_cands * 1.4))
    for cand in sorted(raw, key=lambda x: x["heuristic_score"], reverse=True):
        if len(selected) >= max_cands:
            break
        if all(cand["end"] + min_gap < prev["start"] or cand["start"] > prev["end"] + min_gap for prev in selected):
            selected.append(cand)
    selected.sort(key=lambda x: x["start"])
    for idx, c in enumerate(selected, 1):
        c["cid"] = idx
    return selected, len(sentences)


REMOTE_BATCH_ASR_LLM_WORKER = r'''import gc, gzip, json, os, re, subprocess, sys, time
import numpy as np
import torch

cfg = json.loads(sys.argv[1])
tasks = cfg["tasks"]

def query_gpu():
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.used", "--format=csv,noheader,nounits"],
            text=True,
        ).strip().splitlines()[0]
        name, tot, used = [x.strip() for x in out.split(",")]
        return name, round(float(tot) / 1024.0, 2), round(float(used) / 1024.0, 2)
    except Exception:
        return "unknown", 0.0, 0.0

gpu_name, vram_total_gb, _ = query_gpu()
print(f"[batch] GPU={gpu_name} VRAM={vram_total_gb}GB tasks={len(tasks)}", flush=True)

# Stage 1: faster-whisper large-v3 batched fp16 for all episodes not pre-transcribed
need_asr = [t for t in tasks if not t.get("reuse_remote")]
asr_outputs = {}
whisper_load_sec = 0.0
whisper_total_sec = 0.0
whisper_peak_vram = 0.0

for t in tasks:
    if t.get("reuse_remote") and os.path.exists(t["reuse_remote"]):
        with gzip.open(t["reuse_remote"], "rt", encoding="utf-8") as f:
            asr_outputs[t["run_tag"]] = json.load(f)
        print(f"[batch] {t['run_tag']}: reused existing word-level transcript ({asr_outputs[t['run_tag']].get('word_count', 0)} words)", flush=True)

if need_asr:
    from faster_whisper import WhisperModel
    try:
        from faster_whisper import BatchedInferencePipeline
    except Exception:
        BatchedInferencePipeline = None

    t0 = time.time()
    w_model = WhisperModel(cfg["whisper_model"], device="cuda", compute_type="float16")
    whisper_load_sec = round(time.time() - t0, 2)
    batched = BatchedInferencePipeline(model=w_model) if BatchedInferencePipeline else None
    _, _, whisper_peak_vram = query_gpu()
    print(f"[batch] loaded faster-whisper {cfg['whisper_model']} in {whisper_load_sec}s (batched={batched is not None}, vram={whisper_peak_vram}GB)", flush=True)

    for idx, t in enumerate(need_asr, 1):
        tag = t["run_tag"]
        raw_pcm = subprocess.check_output(
            ["ffmpeg", "-v", "error", "-i", t["remote_audio"], "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1"]
        )
        audio_np = np.frombuffer(raw_pcm, dtype=np.float32).copy()
        dur_sec = round(len(audio_np) / 16000.0, 3)
        tr0 = time.time()
        segs, word_total = [], 0
        used_batch = False
        if batched is not None:
            try:
                seg_iter, info = batched.transcribe(
                    audio_np,
                    batch_size=16,
                    language="zh",
                    beam_size=5,
                    word_timestamps=True,
                )
                for s_idx, seg in enumerate(seg_iter, 1):
                    words = [
                        {"start": round(float(w.start), 3), "end": round(float(w.end), 3), "word": w.word, "probability": round(float(w.probability), 4)}
                        for w in (seg.words or [])
                    ]
                    word_total += len(words)
                    segs.append({"id": s_idx, "start": round(float(seg.start), 3), "end": round(float(seg.end), 3), "text": seg.text.strip(), "words": words})
                used_batch = True
            except Exception as eb:
                print(f"[batch] {tag}: batched fallback due to {eb}", flush=True)
                segs, word_total = [], 0
        if not used_batch:
            seg_iter, info = w_model.transcribe(
                audio_np,
                language="zh",
                beam_size=5,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 400},
                word_timestamps=True,
                condition_on_previous_text=True,
                initial_prompt=cfg["initial_prompt"],
            )
            for s_idx, seg in enumerate(seg_iter, 1):
                words = [
                    {"start": round(float(w.start), 3), "end": round(float(w.end), 3), "word": w.word, "probability": round(float(w.probability), 4)}
                    for w in (seg.words or [])
                ]
                word_total += len(words)
                segs.append({"id": s_idx, "start": round(float(seg.start), 3), "end": round(float(seg.end), 3), "text": seg.text.strip(), "words": words})
        dt = round(time.time() - tr0, 2)
        whisper_total_sec += dt
        _, _, cur_vram = query_gpu()
        whisper_peak_vram = max(whisper_peak_vram, cur_vram)
        speed_x = round(dur_sec / max(dt, 0.01), 2)
        asr_outputs[tag] = {
            "run_number": t["run_number"],
            "run_tag": tag,
            "audio_duration_sec": dur_sec,
            "transcribe_sec": dt,
            "realtime_speed_x": speed_x,
            "batched": used_batch,
            "segment_count": len(segs),
            "word_count": word_total,
            "segments": segs,
        }
        print(f"[batch] [{idx}/{len(need_asr)}] {tag}: {dur_sec}s -> {dt}s ({speed_x}x, {word_total} words, vram={cur_vram}GB)", flush=True)

    del batched, w_model
    gc.collect()
    torch.cuda.empty_cache()
    _, _, after_free = query_gpu()
    print(f"[batch] freed Whisper VRAM (now {after_free}GB)", flush=True)

# Helper: build candidate complete-sentence 24-36s windows per episode before LLM ranking
def build_cands(segs, dur):
    all_w = []
    for s_idx, seg in enumerate(segs):
        ws = seg.get("words") or []
        if ws:
            for w_i, w in enumerate(ws):
                if w.get("word"):
                    all_w.append({
                        "start": float(w["start"]),
                        "end": max(float(w["end"]), float(w["start"]) + 0.02),
                        "word": str(w["word"]),
                        "prob": float(w.get("probability", 0.9)),
                        "seg_end": (w_i == len(ws) - 1),
                    })
        elif seg.get("text"):
            all_w.append({"start": float(seg["start"]), "end": max(float(seg["end"]), float(seg["start"]) + 0.2), "word": seg["text"].strip(), "prob": 0.9, "seg_end": True})
    full_str = "".join(x["word"] for x in all_w)
    has_punct = len(re.findall(r"[。！？!?]", full_str)) >= max(8, int(dur / 45.0))
    sents, buf = [], []
    def flush(clean=False):
        if not buf:
            return
        txt = re.sub(r"\s+", " ", "".join(x["word"] for x in buf).strip())
        if txt:
            sents.append({"start": round(buf[0]["start"], 3), "end": round(buf[-1]["end"], 3), "text": txt, "avg_prob": sum(x["prob"] for x in buf)/len(buf), "terminal": clean or bool(re.search(r"[。！？!?]$", txt))})
        buf.clear()
    for i, w in enumerate(all_w):
        if buf:
            gap = w["start"] - buf[-1]["end"]
            cur = "".join(x["word"] for x in buf).strip()
            if has_punct:
                if gap >= 1.15 and len(cur) >= 10:
                    flush(bool(re.search(r"[。！？!?，,；;]$", cur)))
            else:
                # Batched Whisper lacks Chinese periods; split cleanly on real acoustic pauses (>=0.32s) or long breath gaps
                if (gap >= 0.34 and len(cur) >= 10) or (gap >= 0.20 and len(cur) >= 24):
                    flush(True)
        buf.append(w)
        tok = w["word"].strip()
        if has_punct:
            if tok and re.search(r"[。！？!?]$", tok):
                flush(True)
            elif len("".join(x["word"] for x in buf)) >= 55 and re.search(r"[；;，,]$", tok):
                nxt_gap = (all_w[i+1]["start"] - w["end"]) if i+1 < len(all_w) else 1.0
                if nxt_gap >= 0.45:
                    flush(False)
        else:
            if w.get("seg_end") and len("".join(x["word"] for x in buf)) >= 8:
                flush(True)
            elif w["word"].endswith(" ") and len("".join(x["word"] for x in buf)) >= 14:
                flush(True)
    flush(not has_punct)

    cues = ["核心", "本质", "关键", "结论", "反常识", "反直觉", "其实", "真正", "发现", "实验", "研究", "数据", "概率", "预测", "直觉", "模型", "信任", "误差", "原因", "为什么", "不是", "而是", "最重要", "第一", "第二", "比如", "百分之", "规律", "反馈", "盲区", "决定", "方法", "逻辑", "成本", "效率", "护栏", "心理", "训练", "游泳", "跑步"]
    raw = []
    n = len(sents)
    for i in range(n):
        ts = sents[i]["start"]
        if ts < 10.0 or ts > max(30.0, dur - 18.0):
            continue
        for j in range(i, min(n, i + 18)):
            te = sents[j]["end"]
            d = te - ts
            if d < 24.0:
                continue
            if d > 36.0:
                break
            win = sents[i:j+1]
            if has_punct and not win[-1]["terminal"]:
                continue
            txt = "".join(s["text"] for s in win)
            if len(txt) < 45 or any(b in txt for b in ("欢迎收听", "欢迎来到", "下期再见", "感谢收听")):
                continue
            sc = max(0.0, 2.5 - abs(d - 30.0) * 0.2) + min(sum(1 for kw in cues if kw in txt), 8) * 0.8 + min(len(re.findall(r"\d+(?:\.\d+)?%?", txt)), 4) * 0.6
            prev_end = sents[i-1]["end"] if i > 0 else 0.0
            next_st = sents[j+1]["start"] if j+1 < n else dur
            cs = round(max(0.0, ts - min(0.15, max(0.0, (ts - prev_end) * 0.45))), 3)
            ce = round(min(dur, te + min(0.25, max(0.0, (next_st - te) * 0.45))), 3)
            raw.append({"score": round(sc, 3), "start": cs, "end": ce, "duration_sec": round(ce - cs, 3), "text": txt, "sentences": [{"start": s["start"], "end": s["end"], "text": s["text"]} for s in win]})
    picked = []
    min_gap = max(25.0, dur / 24.0)
    for c in sorted(raw, key=lambda x: x["score"], reverse=True):
        if len(picked) >= 15:
            break
        if all(c["end"] + min_gap < p["start"] or c["start"] > p["end"] + min_gap for p in picked):
            picked.append(c)
    picked.sort(key=lambda x: x["start"])
    for idx, c in enumerate(picked, 1):
        c["cid"] = idx
    return picked, len(sents)

# Stage 2: Load Qwen/Qwen2.5-7B-Instruct on the SAME GPU to semantically curate Top-3 clips + <=14-char titles
from transformers import AutoModelForCausalLM, AutoTokenizer

llm_repo = cfg["llm_model"]
t_llm0 = time.time()
tok = AutoTokenizer.from_pretrained(llm_repo)
llm = AutoModelForCausalLM.from_pretrained(llm_repo, torch_dtype=torch.bfloat16, device_map="cuda")
llm.eval()
llm_load_sec = round(time.time() - t_llm0, 2)
_, _, llm_peak_vram = query_gpu()
print(f"[batch] loaded {llm_repo} (bf16) in {llm_load_sec}s (vram={llm_peak_vram}GB)", flush=True)

llm_curations = {}
t_rank0 = time.time()
for t in tasks:
    tag = t["run_tag"]
    ep = asr_outputs[tag]
    cands, sent_cnt = build_cands(ep["segments"], ep["audio_duration_sec"])
    ep["sentence_count"] = sent_cnt
    if len(cands) < 3:
        llm_curations[tag] = {"selected": cands[:3], "llm_used": False}
        continue

    cand_lines = []
    for c in cands:
        mm1, ss1 = divmod(int(c["start"]), 60)
        mm2, ss2 = divmod(int(c["end"]), 60)
        cand_lines.append(f"[{c['cid']}] ({mm1:02d}:{ss1:02d}-{mm2:02d}:{ss2:02d}, {c['duration_sec']:.1f}s) {c['text']}")

    prompt = (
        f"你是中文播客高光编辑。以下是《{t['topic']}》的约30秒候选片段。\n"
        "请精选最具传播力、反常识或干货最密集的 3 个不相邻片段（尽量覆盖前/中/后），并为每段补全自然简体中文标点。\n"
        "严格只输出合法 JSON 数组（不要 markdown、不要额外说明、不要 emoji）：\n"
        '[{"cid": 整数编号, "title": "不超过14字的大白话吸睛标题", "quote": "补全标点后的完整台词原文", "reason": "15字以内理由"}]\n\n'
        + "\n".join(cand_lines)
    )
    msgs = [{"role": "system", "content": "只输出合法 JSON 数组，严禁 emoji 或 markdown 围栏。"}, {"role": "user", "content": prompt}]
    text_in = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    inp = tok([text_in], return_tensors="pt").to("cuda")
    with torch.no_grad():
        out_ids = llm.generate(**inp, max_new_tokens=950, do_sample=False)
    gen_txt = tok.decode(out_ids[0][inp["input_ids"].shape[1]:], skip_special_tokens=True).strip()
    _, _, cur_v = query_gpu()
    llm_peak_vram = max(llm_peak_vram, cur_v)

    by_id = {c["cid"]: c for c in cands}
    chosen = []
    arr = []
    cleaned_gen = re.sub(r"^```(?:json)?|```$", "", gen_txt, flags=re.M).strip()
    try:
        m = re.search(r"\[[\s\S]*\]", cleaned_gen)
        arr = json.loads(m.group(0) if m else cleaned_gen)
    except Exception:
        for obj_m in re.finditer(r"\{[^{}]+\}", cleaned_gen):
            try:
                arr.append(json.loads(obj_m.group(0)))
            except Exception:
                pass

    used_ids = set()
    for item in (arr if isinstance(arr, list) else []):
        try:
            cid = int(item.get("cid", -1))
        except Exception:
            continue
        if cid in by_id and cid not in used_ids:
            c = dict(by_id[cid])
            raw_title = re.sub(r"[\s\"'《》【】]+", "", str(item.get("title", "")).strip())
            raw_title = re.sub(r"[\U0001F300-\U0001FAFF\U00002600-\U000027BF]", "", raw_title)[:14]
            c["title"] = raw_title or f"{tag}核心金句{len(chosen)+1}"
            pq = re.sub(r"[\U0001F300-\U0001FAFF\U00002600-\U000027BF]", "", str(item.get("quote", "")).strip())
            if len(pq) >= int(len(c["text"]) * 0.65):
                c["text"] = pq
            c["reason"] = str(item.get("reason", "")).strip()[:60]
            chosen.append(c)
            used_ids.add(cid)
        if len(chosen) >= 3:
            break

    # Backfill deterministically if LLM picked fewer than 3
    for c in sorted(cands, key=lambda x: x["score"], reverse=True):
        if len(chosen) >= 3:
            break
        if all(c["cid"] != x["cid"] and (c["end"] + 25 < x["start"] or c["start"] > x["end"] + 25) for x in chosen):
            cc = dict(c)
            cc["title"] = f"{tag}核心观点精粹{len(chosen)+1}"
            cc["reason"] = "高信息密度完整句精选"
            chosen.append(cc)

    chosen.sort(key=lambda x: x["start"])
    llm_curations[tag] = {"selected": chosen[:3], "llm_used": True, "candidate_count": len(cands)}
    print(f"[batch] LLM curated {tag}: " + " | ".join(f"#{c['cid']}:{c['title']}" for c in chosen[:3]), flush=True)

llm_rank_sec = round(time.time() - t_rank0, 2)
bundle = {
    "gpu_name": gpu_name,
    "vram_total_gb": vram_total_gb,
    "whisper_model": cfg["whisper_model"],
    "whisper_load_sec": whisper_load_sec,
    "whisper_total_sec": round(whisper_total_sec, 2),
    "whisper_peak_vram_gb": whisper_peak_vram,
    "llm_model": llm_repo,
    "llm_load_sec": llm_load_sec,
    "llm_rank_sec": llm_rank_sec,
    "llm_peak_vram_gb": llm_peak_vram,
    "asr_outputs": asr_outputs,
    "curations": llm_curations,
}
with gzip.open("/content/batch_clips_result.json.gz", "wt", encoding="utf-8") as f:
    json.dump(bundle, f, ensure_ascii=False)
print(f"[batch] DONE: {len(tasks)} episodes transcribed+curated | whisper={round(whisper_total_sec,1)}s llm={llm_rank_sec}s", flush=True)
'''


def build_remote_batch_script(cfg):
    cfg_json = json.dumps(cfg, ensure_ascii=False)
    return f"""import glob, json, os, site, subprocess, sys, time
CFG_JSON = {cfg_json!r}
WORKER_SRC = {REMOTE_BATCH_ASR_LLM_WORKER!r}
t0 = time.time()
lib_dirs = []
for sp in site.getsitepackages() + [site.getusersitepackages()]:
    if sp and os.path.isdir(sp):
        lib_dirs.extend(sorted(d for d in glob.glob(os.path.join(sp, "nvidia", "*", "lib")) if os.path.isdir(d)))
for extra in ["/usr/local/cuda/lib64", "/usr/lib/x86_64-linux-gnu"]:
    if os.path.isdir(extra):
        lib_dirs.append(extra)
wp = "/content/_batch_asr_llm.py"
with open(wp, "w", encoding="utf-8") as f:
    f.write(WORKER_SRC)
env = os.environ.copy()
old_ld = env.get("LD_LIBRARY_PATH", "")
env["LD_LIBRARY_PATH"] = ":".join(lib_dirs + ([old_ld] if old_ld else []))
env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
p = subprocess.Popen([sys.executable, "-u", wp, CFG_JSON], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
for line in p.stdout:
    print(line.rstrip(), flush=True)
rc = p.wait()
if rc != 0:
    raise RuntimeError(f"batch worker failed rc={{rc}}")
print(f"[remote] batch_total_sec={{round(time.time() - t0, 2)}}", flush=True)
print("__BATCH_CLIPS_DONE__", flush=True)
"""


def cmd_batch_clips(args):
    audio_dir = os.path.abspath(os.path.expanduser(args.audio_dir))
    run_filter = {int(x.strip().lstrip("Rr")) for x in args.runs.split(",") if x.strip()} if args.runs else None
    podcasts = discover_long_podcasts(audio_dir, min_mb=args.min_mb, run_filter=run_filter)
    if not podcasts:
        sys.exit(f"Error: no podcasts >={args.min_mb}MB found in {audio_dir}")
    print(f"[local] discovered {len(podcasts)} long podcasts ({sum(p['size_bytes'] for p in podcasts)/1024/1024:.1f} MB, {sum(p['duration_sec'] for p in podcasts)/60:.1f} min)", flush=True)

    out_dir = os.path.abspath(os.path.expanduser(args.out_dir))
    os.makedirs(out_dir, exist_ok=True)
    reuse_map = {}
    if args.reuse_all:
        for p in podcasts:
            cand_w = os.path.join(out_dir, f"colab-oss-{p['run_tag'].lower()}-whisper-words.json")
            if os.path.isfile(cand_w):
                reuse_map[p["run_tag"]] = cand_w
    elif not args.no_reuse_r03:
        r03_existing = os.path.join(out_dir, "colab-oss-r03-whisper-words.json")
        if os.path.isfile(r03_existing):
            reuse_map["R03"] = r03_existing

    tasks = []
    for p in podcasts:
        tag = p["run_tag"]
        topic = re.sub(r"^R\d{2}-|-播客\.mp3$", "", p["filename"]).strip()
        tasks.append({
            "run_number": p["run_number"],
            "run_tag": tag,
            "topic": topic,
            "filename": p["filename"],
            "local_path": p["local_path"],
            "remote_audio": f"/content/pod_{tag}.mp3",
            "reuse_local": reuse_map.get(tag, ""),
            "reuse_remote": f"/content/reuse_{tag}.json.gz" if tag in reuse_map else "",
        })

    cfg = {
        "whisper_model": args.whisper_model,
        "llm_model": args.llm_model,
        "initial_prompt": media.DEFAULT_WHISPER_PROMPT,
        "tasks": [{k: v for k, v in t.items() if k not in ("local_path", "reuse_local")} for t in tasks],
    }

    gz_local = os.path.join(out_dir, "batch_clips_result.json.gz")
    t_all0 = time.time()
    fb = ["A100"] if args.gpu.upper() == "L4" else (["L4"] if args.gpu.upper() == "A100" else [])
    with media.ColabSession(gpu=args.gpu, account=args.account, prefix="oss-batch", fallback_gpus=fb) as sess:
        sess.install(["faster-whisper", "nvidia-cublas-cu12", "nvidia-cudnn-cu12", "accelerate"])
        for t in tasks:
            if t["reuse_local"]:
                tmp_gz = os.path.join(out_dir, f"_tmp_reuse_{t['run_tag']}.json.gz")
                with open(t["reuse_local"], "rb") as fi, gzip.open(tmp_gz, "wb") as fo:
                    shutil.copyfileobj(fi, fo)
                sess.upload(tmp_gz, t["reuse_remote"])
                os.unlink(tmp_gz)
            else:
                sess.upload(t["local_path"], t["remote_audio"])
        stdout, _, exec_sec = sess.exec_script(build_remote_batch_script(cfg), timeout=3600, require_marker="__BATCH_CLIPS_DONE__")
        print(stdout.strip(), flush=True)
        sess.download("/content/batch_clips_result.json.gz", gz_local)
        alloc_sec = sess.alloc_sec
        used_gpu = sess.gpu

    with gzip.open(gz_local, "rt", encoding="utf-8") as f:
        bundle = json.load(f)
    os.unlink(gz_local)

    by_run = {}
    episodes_summary = []
    archive_files = []
    total_clips = 0

    for t in tasks:
        tag = t["run_tag"]
        rnum = t["run_number"]
        ep_asr = bundle["asr_outputs"][tag]
        cur = bundle["curations"][tag]
        prefix = f"colab-oss-{tag.lower()}"

        # Persist per-episode word JSON + full SRT in colab_oss_media_out/audio
        wj = os.path.join(out_dir, f"{prefix}-whisper-words.json")
        srt_p = os.path.join(out_dir, f"{prefix}-subtitles.srt")
        if not t["reuse_local"]:
            with open(wj, "w", encoding="utf-8") as f:
                json.dump(ep_asr, f, ensure_ascii=False, indent=2)
            media.write_srt(ep_asr["segments"], srt_p)
        archive_files.extend([wj, srt_p])

        clip_list = []
        for idx, c in enumerate(cur["selected"][:3], 1):
            clip_fname = f"{tag}-clip-{idx:02d}.mp3"
            assert re.match(r"^R\d{2}-clip-\d{2}\.mp3$", clip_fname), f"unsafe clip filename: {clip_fname}"
            obs_clip_path = os.path.join(audio_dir, clip_fname)
            probe = media.cut_mp3_clip(t["local_path"], c["start"], c["end"], obs_clip_path)
            if not probe["valid_audio"]:
                raise RuntimeError(f"ffprobe validation failed for {obs_clip_path}")
            clip_srt = os.path.join(out_dir, f"{tag}-clip-{idx:02d}.srt")
            media.write_srt(
                [{"start": round(max(0.0, s["start"] - c["start"]), 3), "end": round(max(0.1, s["end"] - c["start"]), 3), "text": s["text"]} for s in c["sentences"]],
                clip_srt,
            )
            title = c.get("title") or f"{tag}核心金句{idx}"
            entry = {
                "index": idx,
                "file": clip_fname.lower(),
                "name": clip_fname,
                "obsidian_path": obs_clip_path,
                "title": title,
                "label": title,
                "quote": c["text"],
                "reason": c.get("reason", ""),
                "start_sec": round(float(c["start"]), 2),
                "end_sec": round(float(c["end"]), 2),
                "start_ts": fmt_mmss(c["start"]),
                "end_ts": fmt_mmss(c["end"]),
                "duration_sec": round(probe["duration_sec"], 2),
                "size_bytes": probe["size_bytes"],
                "ffprobe_valid": probe["valid_audio"],
            }
            clip_list.append(entry)
            archive_files.extend([obs_clip_path, clip_srt])
            total_clips += 1

        by_run[str(rnum)] = clip_list
        episodes_summary.append({
            "run_number": rnum,
            "run_tag": tag,
            "topic": t["topic"],
            "source_audio": t["filename"],
            "duration_sec": round(float(ep_asr["audio_duration_sec"]), 2),
            "transcribe_sec": ep_asr.get("transcribe_sec", 0.0),
            "word_count": ep_asr.get("word_count", 0),
            "segment_count": ep_asr.get("segment_count", 0),
            "reused_transcript": bool(t["reuse_local"]),
            "clips": clip_list,
        })

    index_payload = {
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "gpu_name": bundle["gpu_name"],
        "colab_gpu_allocated": used_gpu,
        "vram_total_gb": bundle["vram_total_gb"],
        "whisper_model": bundle["whisper_model"],
        "whisper_load_sec": bundle["whisper_load_sec"],
        "whisper_total_sec": bundle["whisper_total_sec"],
        "whisper_peak_vram_gb": bundle["whisper_peak_vram_gb"],
        "llm_model": bundle["llm_model"],
        "llm_load_sec": bundle["llm_load_sec"],
        "llm_rank_sec": bundle["llm_rank_sec"],
        "llm_peak_vram_gb": bundle["llm_peak_vram_gb"],
        "alloc_sec": alloc_sec,
        "exec_sec": exec_sec,
        "wall_sec": round(time.time() - t_all0, 2),
        "total_episodes": len(episodes_summary),
        "total_clips": total_clips,
        "by_run": by_run,
        "episodes": episodes_summary,
    }
    index_path = os.path.abspath(os.path.expanduser(args.index_out))
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(index_payload, f, ensure_ascii=False, indent=2)
    archive_files.append(index_path)

    if not args.no_drive and args.drive_dest:
        print(f"[rclone] archiving {len(archive_files)} files -> {args.drive_dest}...", flush=True)
        index_payload["drive_dest"] = args.drive_dest
        index_payload["drive_file_count"] = len(media.rclone_upload(archive_files, args.drive_dest))
        with open(index_path, "w", encoding="utf-8") as f:
            json.dump(index_payload, f, ensure_ascii=False, indent=2)

    print(
        f"OK batch-clips: {len(episodes_summary)} episodes / {total_clips} MP3 clips on {bundle['gpu_name']} "
        f"(whisper {bundle['whisper_total_sec']}s, Qwen-7B {bundle['llm_rank_sec']}s, wall {index_payload['wall_sec']}s) -> {index_path}"
    )


def build_remote_video_script(cfg):
    cfg_json = json.dumps(cfg, ensure_ascii=False)
    return f"""import json, os, subprocess, sys, tarfile, time, traceback
os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
os.environ["TQDM_DISABLE"] = "1"
CFG = json.loads({cfg_json!r})
t_boot = time.time()

try:
    import torch, diffusers
    from diffusers.utils import export_to_video

    assert torch.cuda.is_available(), "CUDA GPU required"
    gpu_name = torch.cuda.get_device_name(0)
    vram_total_gb = round(torch.cuda.get_device_properties(0).total_memory / (1024 ** 3), 2)
    print(f"[video] GPU={{gpu_name}} VRAM={{vram_total_gb}}GB torch={{torch.__version__}} diffusers={{diffusers.__version__}}", flush=True)

    t_load0 = time.time()
    if CFG["arch"] == "wan":
        from diffusers import AutoencoderKLWan, UniPCMultistepScheduler, WanPipeline
        vae = AutoencoderKLWan.from_pretrained(CFG["repo"], subfolder="vae", torch_dtype=torch.float32)
        pipe = WanPipeline.from_pretrained(CFG["repo"], vae=vae, torch_dtype=torch.bfloat16)
        pipe.scheduler = UniPCMultistepScheduler.from_config(pipe.scheduler.config, flow_shift=3.0)
        if vram_total_gb < 28:
            pipe.enable_model_cpu_offload()
        else:
            pipe.to("cuda")
    else:
        from diffusers import LTXPipeline
        pipe = LTXPipeline.from_pretrained(CFG["repo"], torch_dtype=torch.bfloat16)
        if vram_total_gb < 28:
            pipe.enable_model_cpu_offload()
        else:
            pipe.to("cuda")
    load_sec = round(time.time() - t_load0, 2)
    print(f"[video] loaded {{CFG['repo']}} in {{load_sec}}s", flush=True)

    out_dir = "/content/video_out"
    os.makedirs(out_dir, exist_ok=True)
    torch.cuda.reset_peak_memory_stats()
    records = []
    t_gen0 = time.time()

    for idx, item in enumerate(CFG["prompts"], 1):
        seed = int(CFG["seed"]) + idx - 1
        gen = torch.Generator(device="cuda").manual_seed(seed)
        t0 = time.time()
        frames = pipe(
            prompt=item["prompt"],
            negative_prompt=CFG["negative_prompt"],
            width=CFG["width"],
            height=CFG["height"],
            num_frames=CFG["num_frames"],
            num_inference_steps=CFG["steps"],
            guidance_scale=CFG["guidance"],
            generator=gen,
        ).frames[0]
        gen_sec = round(time.time() - t0, 2)

        raw_mp4 = os.path.join(out_dir, f"raw-{{idx:02d}}.mp4")
        fname = f"{{CFG['prefix']}}-{{idx:02d}}.mp4"
        final_mp4 = os.path.join(out_dir, fname)
        poster_name = f"{{CFG['prefix']}}-{{idx:02d}}-poster.jpg"
        mid_name = f"{{CFG['prefix']}}-{{idx:02d}}-mid.jpg"
        poster_path = os.path.join(out_dir, poster_name)
        mid_path = os.path.join(out_dir, mid_name)

        export_to_video(frames, raw_mp4, fps=CFG["fps"])
        subprocess.check_call([
            "ffmpeg", "-v", "error", "-y", "-i", raw_mp4,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-movflags", "+faststart",
            final_mp4,
        ])
        os.unlink(raw_mp4)
        # Extract first frame and midpoint frame via ffmpeg (works identically for PIL or ndarray outputs)
        mid_t = round((len(frames) / float(CFG["fps"])) * 0.5, 2)
        subprocess.check_call(["ffmpeg", "-v", "error", "-y", "-i", final_mp4, "-frames:v", "1", "-q:v", "2", poster_path])
        subprocess.check_call(["ffmpeg", "-v", "error", "-y", "-ss", str(mid_t), "-i", final_mp4, "-frames:v", "1", "-q:v", "2", mid_path])

        records.append({{
            "index": idx,
            "filename": fname,
            "poster": poster_name,
            "mid_frame": mid_name,
            "slug": item["slug"],
            "title": item["title"],
            "prompt": item["prompt"],
            "seed": seed,
            "width": CFG["width"],
            "height": CFG["height"],
            "fps": CFG["fps"],
            "num_frames": len(frames),
            "duration_sec": round(len(frames) / float(CFG["fps"]), 2),
            "size_bytes": os.path.getsize(final_mp4),
            "gen_sec": gen_sec,
        }})
        print(f"[video] [{{idx}}/{{len(CFG['prompts'])}}] {{fname}} ({{CFG['width']}}x{{CFG['height']}}, {{len(frames)}}f @ {{CFG['fps']}}fps, {{gen_sec}}s)", flush=True)

    peak_vram_gb = round(torch.cuda.max_memory_allocated() / (1024 ** 3), 2)
    manifest = {{
        "gpu_name": gpu_name,
        "vram_total_gb": vram_total_gb,
        "peak_vram_gb": peak_vram_gb,
        "model_preset": CFG["preset"],
        "model_repo": CFG["repo"],
        "arch": CFG["arch"],
        "steps": CFG["steps"],
        "guidance": CFG["guidance"],
        "load_sec": load_sec,
        "total_gen_sec": round(time.time() - t_gen0, 2),
        "total_remote_sec": round(time.time() - t_boot, 2),
        "videos": records,
    }}
    mp = os.path.join(out_dir, "videos_manifest.json")
    with open(mp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    with tarfile.open("/content/videos_bundle.tar", "w") as tf:
        tf.add(mp, arcname="videos_manifest.json")
        for r in records:
            for k in ("filename", "poster", "mid_frame"):
                tf.add(os.path.join(out_dir, r[k]), arcname=r[k])
    print("__VIDEO_META_BEGIN__")
    print(json.dumps(manifest, ensure_ascii=False))
    print("__VIDEO_META_END__")
except Exception:
    traceback.print_exc(file=sys.stdout)
    sys.exit(1)
"""


def ffprobe_video(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration,size,bit_rate:stream=codec_type,codec_name,width,height,r_frame_rate,pix_fmt", "-of", "json", path],
        capture_output=True, text=True, check=True,
    )
    d = json.loads(r.stdout)
    fmt = d.get("format", {})
    vids = [s for s in d.get("streams", []) if s.get("codec_type") == "video"]
    v = vids[0] if vids else {}
    return {
        "valid_video": bool(vids),
        "duration_sec": round(float(fmt.get("duration", 0.0) or 0.0), 3),
        "size_bytes": int(fmt.get("size", 0) or 0),
        "codec": v.get("codec_name", ""),
        "width": int(v.get("width", 0) or 0),
        "height": int(v.get("height", 0) or 0),
        "pix_fmt": v.get("pix_fmt", ""),
        "r_frame_rate": v.get("r_frame_rate", ""),
    }


def cmd_gen_video(args):
    preset_key = args.model
    spec = dict(VIDEO_MODEL_PRESETS.get(preset_key, VIDEO_MODEL_PRESETS["wan2.1-1.3b"]))
    if preset_key not in VIDEO_MODEL_PRESETS:
        spec["repo"] = preset_key
        spec["arch"] = "ltx" if "ltx" in preset_key.lower() else "wan"

    prompts = []
    if args.prompt:
        for i, p in enumerate(args.prompt, 1):
            prompts.append({"slug": f"custom-{i:02d}", "title": f"定制视频{i:02d}", "prompt": p})
    else:
        prompts = list(DEFAULT_VIDEO_PROMPTS)
    prompts = prompts[: max(1, args.count)]

    cfg = {
        "preset": preset_key,
        "repo": spec["repo"],
        "arch": spec["arch"],
        "width": args.width or spec["width"],
        "height": args.height or spec["height"],
        "num_frames": args.num_frames or spec["num_frames"],
        "fps": args.fps or spec["fps"],
        "steps": args.steps or spec["steps"],
        "guidance": args.guidance if args.guidance is not None else spec["guidance"],
        "seed": args.seed,
        "prefix": args.prefix,
        "negative_prompt": VIDEO_NEGATIVE_PROMPT,
        "prompts": prompts,
    }

    out_dir = os.path.abspath(os.path.expanduser(args.out_dir))
    os.makedirs(out_dir, exist_ok=True)
    tar_local = os.path.join(out_dir, "videos_bundle.tar")

    t_all0 = time.time()
    fb = ["L4"] if args.gpu.upper() == "A100" else (["A100"] if args.gpu.upper() == "L4" else [])
    with media.ColabSession(gpu=args.gpu, account=args.account, prefix="oss-vid", fallback_gpus=fb) as sess:
        sess.install(["ftfy", "imageio", "imageio-ffmpeg", "sentencepiece"])
        stdout, _, exec_sec = sess.exec_script(build_remote_video_script(cfg), timeout=2400, require_marker="__VIDEO_META_BEGIN__")
        print(stdout.split("__VIDEO_META_BEGIN__")[0].strip(), flush=True)
        dl_sec = sess.download("/content/videos_bundle.tar", tar_local)
        alloc_sec = sess.alloc_sec
        used_gpu = sess.gpu

    with tarfile.open(tar_local, "r") as tf:
        tf.extractall(out_dir)
    os.unlink(tar_local)

    mp = os.path.join(out_dir, "videos_manifest.json")
    manifest = json.load(open(mp, encoding="utf-8"))
    manifest.update({"colab_gpu_requested": args.gpu.upper(), "colab_gpu_allocated": used_gpu, "alloc_sec": alloc_sec, "exec_sec": exec_sec, "download_sec": dl_sec, "wall_sec": round(time.time() - t_all0, 2)})

    archive_files = [mp]
    for v in manifest["videos"]:
        vp = os.path.join(out_dir, v["filename"])
        v["local_path"] = vp
        v["poster_path"] = os.path.join(out_dir, v["poster"])
        v["mid_frame_path"] = os.path.join(out_dir, v["mid_frame"])
        v["ffprobe"] = ffprobe_video(vp)
        if not v["ffprobe"]["valid_video"]:
            raise RuntimeError(f"Invalid video stream in {vp}")
        archive_files.extend([vp, v["poster_path"], v["mid_frame_path"]])

    if not args.no_drive and args.drive_dest:
        print(f"[rclone] archiving {len(archive_files)} video files -> {args.drive_dest}...", flush=True)
        manifest["drive_files"] = media.rclone_upload(archive_files, args.drive_dest)

    with open(mp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    print(
        f"OK gen-video: {len(manifest['videos'])} MP4s on {manifest['gpu_name']} "
        f"(peak VRAM {manifest['peak_vram_gb']}GB / {manifest['vram_total_gb']}GB, "
        f"gen {manifest['total_gen_sec']}s, wall {manifest['wall_sec']}s) -> {out_dir}"
    )


def build_parser():
    ap = argparse.ArgumentParser(prog="colab_oss_video.py", description="Colab GPU Wave 2 batch podcast LLM highlight clipper & open-source video generator")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_b = sub.add_parser("batch-clips", help="Single hot L4 session: faster-whisper large-v3 + Qwen-7B Top-3 ~30s highlights for all long podcasts")
    p_b.add_argument("--audio-dir", default=DEFAULT_OBSIDIAN_AUDIO)
    p_b.add_argument("--min-mb", type=float, default=5.0)
    p_b.add_argument("--runs", default="", help="Optional comma-separated run numbers e.g. 2,3,5")
    p_b.add_argument("--gpu", default="L4")
    p_b.add_argument("--whisper-model", default="large-v3")
    p_b.add_argument("--llm-model", default="Qwen/Qwen2.5-7B-Instruct")
    p_b.add_argument("--no-reuse-r03", action="store_true")
    p_b.add_argument("--reuse-all", action="store_true", help="Reuse all existing local word-level JSON transcripts and run GPU Qwen-7B curation + ffmpeg slicing")
    p_b.add_argument("--out-dir", default=os.path.join(media.DEFAULT_OUT_ROOT, "audio"))
    p_b.add_argument("--index-out", default=DEFAULT_CLIPS_INDEX)
    p_b.add_argument("--drive-dest", default=DEFAULT_DRIVE_AUDIO)
    p_b.add_argument("--no-drive", action="store_true")
    p_b.add_argument("--account", default="ultra1", choices=["ultra1", "ultra2"])
    p_b.set_defaults(func=cmd_batch_clips)

    p_v = sub.add_parser("gen-video", help="Generate daytime magazine open-source MP4 videos on Colab A100")
    p_v.add_argument("--gpu", default="A100")
    p_v.add_argument("--model", default="wan2.1-1.3b", help="Preset (wan2.1-1.3b, ltx-video) or non-gated HF repo")
    p_v.add_argument("--count", type=int, default=2)
    p_v.add_argument("--prompt", action="append")
    p_v.add_argument("--width", type=int, default=0)
    p_v.add_argument("--height", type=int, default=0)
    p_v.add_argument("--num-frames", type=int, default=0)
    p_v.add_argument("--fps", type=int, default=0)
    p_v.add_argument("--steps", type=int, default=0)
    p_v.add_argument("--guidance", type=float, default=None)
    p_v.add_argument("--seed", type=int, default=20261128)
    p_v.add_argument("--prefix", default="colab-oss-video")
    p_v.add_argument("--out-dir", default=DEFAULT_VIDEO_OUT)
    p_v.add_argument("--drive-dest", default=DEFAULT_DRIVE_VIDEOS)
    p_v.add_argument("--no-drive", action="store_true")
    p_v.add_argument("--account", default="ultra1", choices=["ultra1", "ultra2"])
    p_v.set_defaults(func=cmd_gen_video)
    return ap


def main():
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
