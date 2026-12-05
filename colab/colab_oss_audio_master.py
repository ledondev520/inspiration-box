#!/usr/bin/env python3
"""
colab_oss_audio_master.py — Open-source MusicGen BGM + Demucs vocal cleanup + FFmpeg broadcast mastering CLI.

Subcommands:
  gen-bgm   Run non-gated facebook/musicgen-medium on Colab GPU (L4/A100) to compose 5 royalty-free
            daytime Lo-Fi / editorial ambient BGMs + optional Demucs vocal stem cleanup on voice tracks.
  master    Mix cleaned voice narration + MusicGen BGM with true FFmpeg sidechain ducking and
            EBU R128 broadcast loudness normalization (-16 LUFS, -1.5 dBTP) -> mastered/ & anchor-mix-*.mp3.
  run-all   Execute gen-bgm (Colab GPU with try/finally teardown) -> master -> Drive archive.

All Colab GPU calls use isolated ADC credentials + temporary config JSON with guaranteed VM cleanup.
"""
import argparse, json, os, re, shutil, subprocess, sys, tarfile, tempfile, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import colab_oss_media as media

DEFAULT_BGM_DIR = os.path.expanduser("~/.ultra-kit/colab_oss_media_out/bgm")
DEFAULT_MASTER_DIR = os.path.expanduser("~/.ultra-kit/colab_oss_media_out/mastered")
DEFAULT_TTS_DIR = os.path.expanduser("~/.ultra-kit/colab_oss_media_out/tts")
OBSIDIAN_AUDIO_DIR = os.path.expanduser(
    "~/Library/Mobile Documents/iCloud~md~obsidian/Documents/MyObsidianVault/00-每日惊喜盒/音频"
)
DEFAULT_DRIVE_BGM = "gdrive:ai-workspace/colab-oss-lab/bgm/"

DEFAULT_BGM_PROMPTS = [
    {
        "slug": "bgm-01-morning-linen",
        "title": "晨光亚麻手冲 Lo-Fi",
        "mood": "温暖轻快 / 早间阅读与播客片头",
        "prompt": (
            "Warm calm daytime lo-fi instrumental background music for a minimalist design podcast, "
            "soft Rhodes electric piano chords, gentle brushed snare percussion, mellow upright bass, "
            "sunlit coffee shop morning mood, 84 bpm, clean warm mix, no vocals, no harsh distortion"
        ),
        "seed": 20261141,
    },
    {
        "slug": "bgm-02-nordic-atelier",
        "title": "北欧书房原声吉他",
        "mood": "清透舒缓 / 深度思考与长文伴读",
        "prompt": (
            "Serene Scandinavian acoustic instrumental background bed, delicate fingerpicked nylon guitar, "
            "warm soft felt piano harmonics, subtle airy sunlit room ambience, calm creative studio atmosphere, "
            "88 bpm, clean acoustic production, strictly instrumental, no vocals"
        ),
        "seed": 20261142,
    },
    {
        "slug": "bgm-03-kyoto-courtyard",
        "title": "白昼庭院极简钢琴",
        "mood": "静谧通透 / 建筑美学与洞察讲解",
        "prompt": (
            "Minimalist contemporary daylight ambient instrumental music, gentle Japanese felt piano arpeggios, "
            "soft warm analog synth pad, peaceful morning courtyard stillness, Kinfolk magazine documentary feel, "
            "slow unhurried tempo, spacious stereo mix, no drums, no vocals"
        ),
        "seed": 20261143,
    },
    {
        "slug": "bgm-04-focus-pulse",
        "title": "通勤灵感轻节拍",
        "mood": "节奏明快 / 30 秒高光短视频底乐",
        "prompt": (
            "Clean modern daytime editorial podcast groove, crisp soft lo-fi hip-hop beat, warm jazz Rhodes piano, "
            "subtle shaker rhythm, smooth muted bassline, bright optimistic productivity vibe, 92 bpm, "
            "well-balanced instrumental background bed, no vocals"
        ),
        "seed": 20261144,
    },
    {
        "slug": "bgm-05-paper-journal",
        "title": "纸页午后温暖器乐",
        "mood": "温润人文 / 故事收尾与年鉴片尾",
        "prompt": (
            "Warm indie documentary instrumental underscore, gentle acoustic piano melody accompanied by "
            "soft legato cello harmonics and light acoustic guitar texture, golden afternoon window light mood, "
            "calm hopeful editorial tone, 80 bpm, clean mastering, no vocals"
        ),
        "seed": 20261145,
    },
]


def measure_loudness(path):
    """Measure EBU R128 integrated loudness (LUFS) and true peak (dBTP) via ffmpeg loudnorm."""
    cmd = [
        "ffmpeg", "-hide_banner", "-nostats", "-i", path,
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json",
        "-f", "null", "-",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    m = re.search(r"\{\s*\"input_i\"[\s\S]*?\}", r.stderr)
    if not m:
        return {"input_i": None, "input_tp": None, "input_lra": None, "input_thresh": None}
    d = json.loads(m.group(0))
    def _f(v):
        try:
            return round(float(v), 2)
        except Exception:
            return None
    return {
        "input_i": _f(d.get("input_i")),
        "input_tp": _f(d.get("input_tp")),
        "input_lra": _f(d.get("input_lra")),
        "input_thresh": _f(d.get("input_thresh")),
    }


def build_remote_musicgen_demucs_script(cfg):
    cfg_json = json.dumps(cfg, ensure_ascii=False)
    return f"""import gc, json, os, subprocess, sys, tarfile, time
import numpy as np
import soundfile as sf
import torch

cfg = json.loads({cfg_json!r})
os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
out_dir = "/content/audio_master_out"
bgm_dir = os.path.join(out_dir, "bgm")
clean_dir = os.path.join(out_dir, "demucs_vocals")
os.makedirs(bgm_dir, exist_ok=True)
os.makedirs(clean_dir, exist_ok=True)

def query_gpu():
    out = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=name,memory.total,memory.used", "--format=csv,noheader,nounits"],
        text=True,
    ).strip().splitlines()[0]
    name, tot, used = [x.strip() for x in out.split(",")]
    return name, round(float(tot) / 1024.0, 2), round(float(used) / 1024.0, 2)

gpu_name, vram_total_gb, _ = query_gpu()
peak_vram = 0.0
print(f"[audio-gpu] GPU={{gpu_name}} VRAM={{vram_total_gb}}GB model={{cfg['model_repo']}}", flush=True)

from transformers import AutoProcessor, MusicgenForConditionalGeneration

t0 = time.time()
processor = AutoProcessor.from_pretrained(cfg["model_repo"])
model = MusicgenForConditionalGeneration.from_pretrained(
    cfg["model_repo"], torch_dtype=torch.float16
).to("cuda")
model.eval()
load_sec = round(time.time() - t0, 2)
_, _, cur_v = query_gpu()
peak_vram = max(peak_vram, cur_v)
sr = int(model.config.audio_encoder.sampling_rate)
# MusicGen frame rate is ~50 tokens/sec (max 1503 tokens ~ 30s)
max_tokens = min(1500, max(256, int(round(cfg["duration_sec"] * 50))))
print(f"[audio-gpu] loaded MusicGen in {{load_sec}}s (sr={{sr}}Hz, tokens={{max_tokens}}, vram={{cur_v}}GB)", flush=True)

tracks = []
t_gen_all = time.time()
for idx, item in enumerate(cfg["tracks"], 1):
    torch.manual_seed(int(item["seed"]))
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(int(item["seed"]))
    t1 = time.time()
    inputs = processor(text=[item["prompt"]], padding=True, return_tensors="pt").to("cuda")
    with torch.no_grad():
        audio_vals = model.generate(
            **inputs,
            do_sample=True,
            guidance_scale=float(cfg["guidance_scale"]),
            max_new_tokens=max_tokens,
        )
    gen_sec = round(time.time() - t1, 2)
    _, _, cur_v = query_gpu()
    peak_vram = max(peak_vram, cur_v)
    wav = audio_vals[0, 0].detach().float().cpu().numpy()
    # Gentle 0.8s fade-in and 1.8s fade-out + peak normalize to -1.5 dBFS
    fade_in = min(len(wav) // 8, int(sr * 0.8))
    fade_out = min(len(wav) // 6, int(sr * 1.8))
    if fade_in > 0:
        wav[:fade_in] *= np.linspace(0.0, 1.0, fade_in, dtype=np.float32)
    if fade_out > 0:
        wav[-fade_out:] *= np.linspace(1.0, 0.0, fade_out, dtype=np.float32)
    peak = float(np.max(np.abs(wav))) or 1.0
    wav = (wav / peak) * 0.84
    wav_path = os.path.join(bgm_dir, f"{{item['slug']}}.wav")
    mp3_path = os.path.join(bgm_dir, f"{{item['slug']}}.mp3")
    sf.write(wav_path, wav, sr)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", wav_path, "-ar", "44100", "-ac", "2", "-b:a", "192k", mp3_path],
        check=True,
    )
    os.unlink(wav_path)
    dur_actual = round(len(wav) / float(sr), 2)
    tracks.append({{
        "index": idx,
        "slug": item["slug"],
        "filename": os.path.basename(mp3_path),
        "title": item["title"],
        "mood": item["mood"],
        "prompt": item["prompt"],
        "seed": item["seed"],
        "sample_rate": 44100,
        "duration_sec": dur_actual,
        "gen_sec": gen_sec,
        "size_bytes": os.path.getsize(mp3_path),
    }})
    print(f"[audio-gpu] [{{idx}}/{{len(cfg['tracks'])}}] {{item['slug']}}.mp3 dur={{dur_actual}}s gen={{gen_sec}}s vram={{cur_v}}GB", flush=True)

total_gen_sec = round(time.time() - t_gen_all, 2)
del model, processor
gc.collect()
torch.cuda.empty_cache()

# Stage 2: Open-source Demucs (htdemucs) vocal stem isolation / noise removal on uploaded voice inputs
demucs_results = []
demucs_sec = 0.0
voice_inputs = cfg.get("voice_inputs") or []
if voice_inputs and cfg.get("run_demucs", True):
    t_d0 = time.time()
    sep_root = "/content/demucs_sep"
    os.makedirs(sep_root, exist_ok=True)
    for vi in voice_inputs:
        r_in = vi["remote_path"]
        if not os.path.isfile(r_in):
            continue
        t_v0 = time.time()
        cmd = [
            sys.executable, "-m", "demucs",
            "-n", "htdemucs", "--two-stems=vocals",
            "-d", "cuda", "-o", sep_root, r_in,
        ]
        r = subprocess.run(cmd, capture_output=True, text=True)
        dt_v = round(time.time() - t_v0, 2)
        _, _, cur_v = query_gpu()
        peak_vram = max(peak_vram, cur_v)
        stem_base = os.path.splitext(os.path.basename(r_in))[0]
        vocals_wav = os.path.join(sep_root, "htdemucs", stem_base, "vocals.wav")
        out_clean = os.path.join(clean_dir, f"{{vi['slug']}}-clean.wav")
        if r.returncode == 0 and os.path.isfile(vocals_wav):
            # Convert cleanly to 44.1kHz mono WAV with high-pass 75Hz rumble filter
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-i", vocals_wav, "-af", "highpass=f=75", "-ar", "44100", "-ac", "1", out_clean],
                check=True,
            )
            demucs_results.append({{
                "slug": vi["slug"], "source_name": vi["source_name"], "engine": "demucs/htdemucs (cuda)",
                "clean_file": os.path.basename(out_clean), "demucs_sec": dt_v,
                "size_bytes": os.path.getsize(out_clean), "ok": True,
            }})
            print(f"[audio-gpu] demucs cleaned {{vi['slug']}} in {{dt_v}}s (vram={{cur_v}}GB)", flush=True)
        else:
            # Fallback to FFmpeg afftdn spectral denoise so pipeline never fails
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-i", r_in, "-af", "highpass=f=75,afftdn=nf=-25", "-ar", "44100", "-ac", "1", out_clean],
                check=True,
            )
            demucs_results.append({{
                "slug": vi["slug"], "source_name": vi["source_name"], "engine": "ffmpeg-afftdn-fallback",
                "clean_file": os.path.basename(out_clean), "demucs_sec": dt_v,
                "size_bytes": os.path.getsize(out_clean), "ok": False, "err": (r.stderr or r.stdout)[-300:],
            }})
            print(f"[audio-gpu] demucs fallback for {{vi['slug']}}: {{(r.stderr or '')[-160:]}}", flush=True)
    demucs_sec = round(time.time() - t_d0, 2)

manifest = {{
    "gpu_name": gpu_name,
    "vram_total_gb": vram_total_gb,
    "peak_vram_gb": peak_vram,
    "model_repo": cfg["model_repo"],
    "duration_target_sec": cfg["duration_sec"],
    "guidance_scale": cfg["guidance_scale"],
    "load_sec": load_sec,
    "total_gen_sec": total_gen_sec,
    "demucs_sec": demucs_sec,
    "tracks": tracks,
    "demucs_vocals": demucs_results,
}}
with open(os.path.join(out_dir, "remote_manifest.json"), "w", encoding="utf-8") as f:
    json.dump(manifest, f, ensure_ascii=False, indent=2)

tar_path = "/content/audio_master_out.tar.gz"
with tarfile.open(tar_path, "w:gz") as tf:
    tf.add(out_dir, arcname="audio_master_out")
print(f"[audio-gpu] tar ready {{os.path.getsize(tar_path):,}} bytes", flush=True)
print("__AUDIO_MASTER_GPU_DONE__", flush=True)
"""


def mix_voice_with_ducked_bgm(voice_path, bgm_path, out_mp3, bgm_vol_db=-15.5, intro_pad=0.35, outro_pad=1.6):
    """Master speech + looped MusicGen BGM using true sidechain ducking + broadcast -16 LUFS loudnorm."""
    v_probe = media.ffprobe_audio(voice_path)
    v_dur = float(v_probe["duration_sec"])
    total_dur = round(intro_pad + v_dur + outro_pad, 3)
    fade_out_st = max(0.2, total_dur - 1.4)
    delay_ms = int(round(intro_pad * 1000))

    raw_lufs = measure_loudness(voice_path)
    # 1. Prep clean speech (gentle EQ clarity + light voice compression + pad start)
    # 2. Loop BGM to total_dur, lower bed volume, sidechain-duck by speech envelope, fade in/out
    # 3. Mix & broadcast EBU R128 loudnorm (-16 LUFS, -1.5 dBTP)
    fc = (
        f"[0:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"highpass=f=75,acompressor=threshold=-20dB:ratio=2.4:attack=10:release=140:makeup=2dB,"
        f"adelay={delay_ms}|{delay_ms},apad=whole_dur={total_dur:.3f},asplit=2[v_main][v_sc];"
        f"[1:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"volume={bgm_vol_db}dB,atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS,"
        f"afade=t=in:st=0:d=0.6,afade=t=out:st={fade_out_st:.3f}:d=1.3[bgm_bed];"
        f"[bgm_bed][v_sc]sidechaincompress=threshold=0.022:ratio=6.5:attack=35:release=380:makeup=1[bgm_ducked];"
        f"[v_main][bgm_ducked]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
        f"loudnorm=I=-16:TP=-1.5:LRA=11[out]"
    )
    os.makedirs(os.path.dirname(os.path.abspath(out_mp3)), exist_ok=True)
    cmd = [
        "ffmpeg", "-v", "error", "-y",
        "-i", voice_path,
        "-stream_loop", "-1", "-i", bgm_path,
        "-filter_complex", fc,
        "-map", "[out]",
        "-c:a", "libmp3lame", "-b:a", "192k", "-ar", "44100", "-ac", "2",
        "-t", f"{total_dur:.3f}",
        out_mp3,
    ]
    subprocess.run(cmd, check=True)
    out_probe = media.ffprobe_audio(out_mp3)
    out_lufs = measure_loudness(out_mp3)
    return {
        "valid_audio": out_probe["valid_audio"],
        "duration_sec": out_probe["duration_sec"],
        "size_bytes": out_probe["size_bytes"],
        "raw_lufs": raw_lufs["input_i"],
        "raw_tp_db": raw_lufs["input_tp"],
        "mastered_lufs": out_lufs["input_i"],
        "mastered_tp_db": out_lufs["input_tp"],
        "ffprobe": out_probe,
    }


def _default_voice_inputs():
    cands = [
        ("r03-clip-01", os.path.join(OBSIDIAN_AUDIO_DIR, "R03-clip-01.mp3")),
        ("r15-clip-01", os.path.join(OBSIDIAN_AUDIO_DIR, "R15-clip-01.mp3")),
        ("tts-01", os.path.join(DEFAULT_TTS_DIR, "colab-oss-tts-01.mp3")),
        ("tts-02", os.path.join(DEFAULT_TTS_DIR, "colab-oss-tts-02.mp3")),
    ]
    out = []
    for slug, p in cands:
        if os.path.isfile(p):
            out.append({"slug": slug, "local_path": p, "source_name": os.path.basename(p), "remote_path": f"/content/v_{slug}.mp3"})
    return out


def cmd_gen_bgm(args):
    bgm_dir = os.path.abspath(os.path.expanduser(args.bgm_dir))
    master_dir = os.path.abspath(os.path.expanduser(args.master_dir))
    os.makedirs(bgm_dir, exist_ok=True)
    os.makedirs(master_dir, exist_ok=True)

    tracks = DEFAULT_BGM_PROMPTS[: max(1, min(len(DEFAULT_BGM_PROMPTS), args.count))]
    voice_inputs = _default_voice_inputs() if not args.no_demucs else []
    cfg = {
        "model_repo": args.model,
        "duration_sec": args.duration,
        "guidance_scale": args.guidance,
        "tracks": tracks,
        "run_demucs": not args.no_demucs,
        "voice_inputs": [{k: v for k, v in vi.items() if k != "local_path"} for vi in voice_inputs],
    }

    fb = [g.strip().upper() for g in args.fallback_gpu.split(",") if g.strip()] if args.fallback_gpu else []
    t_all0 = time.time()
    tar_local = os.path.join(bgm_dir, "audio_master_out.tar.gz")
    with media.ColabSession(gpu=args.gpu, account=args.account, prefix="oss-bgm", fallback_gpus=fb) as sess:
        pkgs = ["soundfile", "scipy", "transformers", "accelerate"]
        if not args.no_demucs:
            pkgs.append("demucs")
        sess.install(pkgs)
        for vi in voice_inputs:
            sess.upload(vi["local_path"], vi["remote_path"])
        stdout, _, exec_sec = sess.exec_script(
            build_remote_musicgen_demucs_script(cfg), timeout=2400, require_marker="__AUDIO_MASTER_GPU_DONE__"
        )
        print(stdout.strip(), flush=True)
        dl_sec = sess.download("/content/audio_master_out.tar.gz", tar_local)
        alloc_sec = sess.alloc_sec
        used_gpu = sess.gpu

    with tempfile.TemporaryDirectory(prefix="bgm-unpack-") as td:
        with tarfile.open(tar_local, "r:gz") as tf:
            tf.extractall(td)
        root = os.path.join(td, "audio_master_out")
        manifest = json.load(open(os.path.join(root, "remote_manifest.json"), encoding="utf-8"))
        for tr in manifest["tracks"]:
            src = os.path.join(root, "bgm", tr["filename"])
            dst = os.path.join(bgm_dir, tr["filename"])
            shutil.copy2(src, dst)
            tr["local_path"] = dst
            tr["ffprobe"] = media.ffprobe_audio(dst)
            tr["loudness"] = measure_loudness(dst)
            tr["lufs"] = tr["loudness"].get("input_i")
            tr["model"] = manifest["model_repo"]
            tr["gpu"] = manifest["gpu_name"]
        clean_dst_dir = os.path.join(master_dir, "demucs_vocals")
        os.makedirs(clean_dst_dir, exist_ok=True)
        for dv in manifest.get("demucs_vocals", []):
            src = os.path.join(root, "demucs_vocals", dv["clean_file"])
            dst = os.path.join(clean_dst_dir, dv["clean_file"])
            if os.path.isfile(src):
                shutil.copy2(src, dst)
                dv["local_path"] = dst
    os.unlink(tar_local)

    manifest["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    manifest["model"] = manifest["model_repo"]
    manifest["gpu"] = manifest["gpu_name"]
    manifest["summary"] = (
        f"免门禁开源音乐模型 {manifest['model_repo']} 在 {manifest['gpu_name']} 实跑产出 "
        f"{len(manifest['tracks'])} 首白天极简原创无版权 BGM，并完成 Demucs 人声分离与 -16 LUFS 母带压限"
    )
    manifest["colab_gpu_requested"] = args.gpu.upper()
    manifest["colab_gpu_allocated"] = used_gpu
    manifest["alloc_sec"] = alloc_sec
    manifest["exec_sec"] = exec_sec
    manifest["download_sec"] = dl_sec
    manifest["wall_sec"] = round(time.time() - t_all0, 2)

    m_path = os.path.join(bgm_dir, "bgm_manifest.json")
    with open(m_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    if not args.no_drive and args.drive_dest:
        up = [m_path] + [tr["local_path"] for tr in manifest["tracks"]]
        manifest["drive_dest"] = args.drive_dest
        manifest["drive_files"] = media.rclone_upload(up, args.drive_dest)
        with open(m_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)

    print(f"OK gen-bgm: {len(manifest['tracks'])} MusicGen BGMs + {len(manifest.get('demucs_vocals', []))} Demucs cleans on {manifest['gpu_name']} -> {m_path}")
    return manifest


def cmd_master(args):
    bgm_dir = os.path.abspath(os.path.expanduser(args.bgm_dir))
    master_dir = os.path.abspath(os.path.expanduser(args.master_dir))
    os.makedirs(master_dir, exist_ok=True)

    bgm_m_path = os.path.join(bgm_dir, "bgm_manifest.json")
    if not os.path.isfile(bgm_m_path):
        sys.exit(f"Error: bgm_manifest.json missing: {bgm_m_path} (run gen-bgm first)")
    bgm_m = json.load(open(bgm_m_path, encoding="utf-8"))
    bgm_tracks = bgm_m.get("tracks") or []
    if len(bgm_tracks) < 2:
        sys.exit("Error: need at least 2 MusicGen BGM tracks in bgm_manifest.json")

    clean_dir = os.path.join(master_dir, "demucs_vocals")
    demucs_by_slug = {d["slug"]: d for d in bgm_m.get("demucs_vocals", [])}

    def _pick_voice(slug, fallback_path):
        c_wav = os.path.join(clean_dir, f"{slug}-clean.wav")
        if os.path.isfile(c_wav):
            return c_wav, demucs_by_slug.get(slug, {}).get("engine", "demucs/htdemucs")
        return fallback_path, "direct-input"

    # 1. Mastered podcast highlight demos (Demucs vocal cleanup + MusicGen sidechain ducking + -16 LUFS)
    podcast_jobs = [
        ("mastered-r03-clip-01", "R03 播客金句母带混音版", "r03-clip-01",
         os.path.join(OBSIDIAN_AUDIO_DIR, "R03-clip-01.mp3"), bgm_tracks[0]),
        ("mastered-r15-clip-01", "R15 播客金句母带混音版", "r15-clip-01",
         os.path.join(OBSIDIAN_AUDIO_DIR, "R15-clip-01.mp3"), bgm_tracks[min(3, len(bgm_tracks) - 1)]),
    ]
    mastered_demos = []
    for slug, title, v_slug, raw_p, bgm_tr in podcast_jobs:
        if not os.path.isfile(raw_p):
            continue
        v_src, v_eng = _pick_voice(v_slug, raw_p)
        out_mp3 = os.path.join(master_dir, f"{slug}.mp3")
        stats = mix_voice_with_ducked_bgm(v_src, bgm_tr["local_path"], out_mp3, bgm_vol_db=-16.0, intro_pad=0.35, outro_pad=1.4)
        mastered_demos.append({
            "slug": slug, "title": title, "file": os.path.basename(out_mp3), "local_path": out_mp3,
            "voice_source": os.path.basename(raw_p), "cleanup_engine": v_eng,
            "bgm_source": bgm_tr["filename"], "bgm_title": bgm_tr["title"],
            "ducking": "sidechaincompress (ratio=6.5, bed=-16dB)",
            "target_lufs": -16.0, **stats,
        })
        print(f"[master] {slug}.mp3: {stats['raw_lufs']} -> {stats['mastered_lufs']} LUFS ({stats['duration_sec']}s)", flush=True)

    # 2. Anchor narration + ducked MusicGen BGM mixes for 9:16 Anchor Videos
    anchor_jobs = [
        (1, "anchor-mix-01", "开源算力实验室语音导览（配乐母带版）", "tts-01",
         os.path.join(DEFAULT_TTS_DIR, "colab-oss-tts-01.mp3"), bgm_tracks[0]),
        (2, "anchor-mix-02", "为什么故意慢五秒反而更受信任（配乐母带版）", "tts-02",
         os.path.join(DEFAULT_TTS_DIR, "colab-oss-tts-02.mp3"), bgm_tracks[min(2, len(bgm_tracks) - 1)]),
    ]
    anchor_mixes = []
    for idx, slug, title, v_slug, raw_p, bgm_tr in anchor_jobs:
        if not os.path.isfile(raw_p):
            continue
        v_src, v_eng = _pick_voice(v_slug, raw_p)
        out_mp3 = os.path.join(master_dir, f"{slug}.mp3")
        stats = mix_voice_with_ducked_bgm(v_src, bgm_tr["local_path"], out_mp3, bgm_vol_db=-15.5, intro_pad=0.35, outro_pad=1.6)
        anchor_mixes.append({
            "index": idx, "slug": slug, "title": title, "file": os.path.basename(out_mp3), "local_path": out_mp3,
            "voice_source": os.path.basename(raw_p), "cleanup_engine": v_eng,
            "bgm_source": bgm_tr["filename"], "bgm_title": bgm_tr["title"],
            "ducking": "sidechaincompress (ratio=6.5, bed=-15.5dB)",
            "target_lufs": -16.0, **stats,
        })
        print(f"[master] {slug}.mp3: {stats['raw_lufs']} -> {stats['mastered_lufs']} LUFS ({stats['duration_sec']}s)", flush=True)

    m_path = os.path.join(master_dir, "master_manifest.json")
    payload = {
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "bgm_model": bgm_m.get("model_repo", "facebook/musicgen-medium"),
        "bgm_gpu": bgm_m.get("gpu_name", ""),
        "demucs_used": any(d.get("ok") for d in bgm_m.get("demucs_vocals", [])),
        "mastered_demos": mastered_demos,
        "anchor_mixes": anchor_mixes,
    }
    with open(m_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    if not args.no_drive and args.drive_dest:
        up = [m_path] + [x["local_path"] for x in mastered_demos + anchor_mixes]
        payload["drive_dest"] = args.drive_dest
        payload["drive_files"] = media.rclone_upload(up, args.drive_dest)
        with open(m_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"OK master: {len(mastered_demos)} podcast demos + {len(anchor_mixes)} anchor mixes -> {m_path}")
    return payload


def cmd_run_all(args):
    cmd_gen_bgm(args)
    cmd_master(args)


def build_parser():
    ap = argparse.ArgumentParser(prog="colab_oss_audio_master.py", description="MusicGen BGM + Demucs + FFmpeg sidechain ducking & mastering")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def _add_common(p):
        p.add_argument("--bgm-dir", default=DEFAULT_BGM_DIR)
        p.add_argument("--master-dir", default=DEFAULT_MASTER_DIR)
        p.add_argument("--drive-dest", default=DEFAULT_DRIVE_BGM)
        p.add_argument("--no-drive", action="store_true")

    pg = sub.add_parser("gen-bgm", help="Generate 5 daytime BGMs via facebook/musicgen-medium + Demucs vocal cleanup on Colab GPU")
    pg.add_argument("--model", default="facebook/musicgen-medium")
    pg.add_argument("--count", type=int, default=5)
    pg.add_argument("--duration", type=float, default=28.0)
    pg.add_argument("--guidance", type=float, default=3.2)
    pg.add_argument("--gpu", default="L4", choices=["T4", "L4", "A100"])
    pg.add_argument("--fallback-gpu", default="A100,T4")
    pg.add_argument("--account", default="ultra1", choices=["ultra1", "ultra2"])
    pg.add_argument("--no-demucs", action="store_true")
    _add_common(pg)
    pg.set_defaults(func=cmd_gen_bgm)

    pm = sub.add_parser("master", help="Sidechain ducking + broadcast -16 LUFS mastering locally via FFmpeg")
    _add_common(pm)
    pm.set_defaults(func=cmd_master)

    pa = sub.add_parser("run-all", help="Run gen-bgm on Colab GPU then broadcast master + Drive archive")
    pa.add_argument("--model", default="facebook/musicgen-medium")
    pa.add_argument("--count", type=int, default=5)
    pa.add_argument("--duration", type=float, default=28.0)
    pa.add_argument("--guidance", type=float, default=3.2)
    pa.add_argument("--gpu", default="L4", choices=["T4", "L4", "A100"])
    pa.add_argument("--fallback-gpu", default="A100,T4")
    pa.add_argument("--account", default="ultra1", choices=["ultra1", "ultra2"])
    pa.add_argument("--no-demucs", action="store_true")
    _add_common(pa)
    pa.set_defaults(func=cmd_run_all)
    return ap


def main():
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
