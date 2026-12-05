#!/usr/bin/env python3
"""
colab_oss_tts.py — Colab GPU (L4/A100) open-source zero-shot Chinese voice cloning via SWivid/F5-TTS.

Extracts a clean 6-10s Mandarin reference segment from a real podcast (default R03 seg#2),
runs non-gated SWivid/F5-TTS on Colab L4/A100 to synthesize natural Chinese narration clips,
encodes to MP3, verifies with ffprobe, and archives to Google Drive.
All runs use isolated ADC credentials + guaranteed try/finally VM teardown.
"""
import argparse, json, os, subprocess, sys, tarfile, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import colab_oss_media as media

DEFAULT_REF_PODCAST = os.path.expanduser(
    "~/Library/Mobile Documents/iCloud~md~obsidian/Documents/MyObsidianVault/00-每日惊喜盒/音频/"
    "R03-直觉的边界：卡尼曼共识、超级预测与硅基群体校准-播客.mp3"
)
DEFAULT_REF_START = 5.83
DEFAULT_REF_END = 12.95
DEFAULT_REF_TEXT = "想象这样一个场景啊，一位经验非常丰富的消防队长正带领队员在一栋起火的建筑里扑救。"
DEFAULT_OUT_DIR = os.path.expanduser("~/.ultra-kit/colab_oss_media_out/tts")
DEFAULT_DRIVE_TTS = "gdrive:ai-workspace/colab-oss-lab/oss-tts/"

DEFAULT_SCRIPTS = [
    {
        "slug": "box-intro-01",
        "title": "开源算力实验室语音导览",
        "text": (
            "欢迎打开每日惊喜盒开源算力实验室。这一期我们把原本要花钱买闭源接口的重活，"
            "全部搬到了云端显卡上自己跑通：十三集深度播客在几分钟内完成词级转写并自动切出三十九段高光金句，"
            "连专属白天杂志风模型和动态封面视频也完全开源自产。不用折腾环境，通勤路上听完就能直接抄作业。"
        ),
    },
    {
        "slug": "box-insight-02",
        "title": "为什么故意慢五秒反而更受信任",
        "text": (
            "做软件和人工智能工具的人，总觉得秒出答案一定最受欢迎。但哈佛商学院的真实对照实验发现，"
            "把后台检索和核对过程坦诚摊开给用户看，哪怕多等几十秒，仍有超过六成的人宁愿选透明等待，"
            "而不是瞬间给结果却像黑盒一样的产品。用户真正在意的从来不是快一秒，而是亲眼看见你确实认真干活了。"
        ),
    },
]


def build_remote_f5tts_script(cfg):
    cfg_json = json.dumps(cfg, ensure_ascii=False)
    return f"""import json, os, subprocess, sys, tarfile, time, traceback
os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
os.environ["TQDM_DISABLE"] = "1"
CFG = json.loads({cfg_json!r})
t_boot = time.time()

try:
    import torch
    import soundfile as sf
    assert torch.cuda.is_available(), "CUDA GPU required for F5-TTS"
    gpu_name = torch.cuda.get_device_name(0)
    vram_total_gb = round(torch.cuda.get_device_properties(0).total_memory / (1024 ** 3), 2)
    print(f"[oss-tts] GPU={{gpu_name}} VRAM={{vram_total_gb}}GB torch={{torch.__version__}}", flush=True)

    t_load0 = time.time()
    from f5_tts.api import F5TTS
    tts = F5TTS(model="F5TTS_v1_Base", device="cuda")
    load_sec = round(time.time() - t_load0, 2)
    print(f"[oss-tts] loaded SWivid/F5-TTS (F5TTS_v1_Base) in {{load_sec}}s", flush=True)

    out_dir = "/content/tts_out"
    os.makedirs(out_dir, exist_ok=True)
    torch.cuda.reset_peak_memory_stats()
    records = []
    t_gen0 = time.time()

    for idx, item in enumerate(CFG["scripts"], 1):
        wav_path = os.path.join(out_dir, f"{{CFG['prefix']}}-{{idx:02d}}.wav")
        mp3_name = f"{{CFG['prefix']}}-{{idx:02d}}.mp3"
        mp3_path = os.path.join(out_dir, mp3_name)
        t0 = time.time()
        wav, sr, _ = tts.infer(
            ref_file=CFG["ref_remote"],
            ref_text=CFG["ref_text"],
            gen_text=item["text"],
            seed=int(CFG["seed"]) + idx - 1,
            speed=float(CFG.get("speed", 1.0)),
            file_wave=wav_path,
        )
        gen_sec = round(time.time() - t0, 2)
        audio_dur = round(len(wav) / float(sr), 3)
        rtf = round(gen_sec / max(audio_dur, 0.01), 4)
        subprocess.check_call([
            "ffmpeg", "-v", "error", "-y", "-i", wav_path,
            "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
            "-c:a", "libmp3lame", "-b:a", "128k", "-ar", "44100", "-ac", "1",
            mp3_path,
        ])
        os.unlink(wav_path)
        records.append({{
            "index": idx,
            "filename": mp3_name,
            "slug": item["slug"],
            "title": item["title"],
            "text": item["text"],
            "seed": int(CFG["seed"]) + idx - 1,
            "sample_rate": int(sr),
            "audio_duration_sec": audio_dur,
            "gen_sec": gen_sec,
            "rtf": rtf,
            "size_bytes": os.path.getsize(mp3_path),
        }})
        print(f"[oss-tts] [{{idx}}/{{len(CFG['scripts'])}}] {{mp3_name}} dur={{audio_dur}}s gen={{gen_sec}}s RTF={{rtf}}", flush=True)

    peak_vram_gb = round(torch.cuda.max_memory_allocated() / (1024 ** 3), 2)
    manifest = {{
        "gpu_name": gpu_name,
        "vram_total_gb": vram_total_gb,
        "peak_vram_gb": peak_vram_gb,
        "model_repo": "SWivid/F5-TTS",
        "model_variant": "F5TTS_v1_Base",
        "ref_text": CFG["ref_text"],
        "ref_duration_sec": CFG["ref_duration_sec"],
        "load_sec": load_sec,
        "total_gen_sec": round(time.time() - t_gen0, 2),
        "total_remote_sec": round(time.time() - t_boot, 2),
        "samples": records,
    }}
    mp = os.path.join(out_dir, "tts_manifest.json")
    with open(mp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    with tarfile.open("/content/tts_bundle.tar", "w") as tf:
        tf.add(mp, arcname="tts_manifest.json")
        for r in records:
            tf.add(os.path.join(out_dir, r["filename"]), arcname=r["filename"])
    print("__TTS_META_BEGIN__")
    print(json.dumps(manifest, ensure_ascii=False))
    print("__TTS_META_END__")
except Exception:
    traceback.print_exc(file=sys.stdout)
    sys.exit(1)
"""


def extract_reference_wav(src_audio, start_sec, end_sec, dst_wav):
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-ss", f"{start_sec:.3f}", "-to", f"{end_sec:.3f}",
            "-i", src_audio, "-vn", "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le",
            dst_wav,
        ],
        check=True,
    )
    return media.ffprobe_audio(dst_wav)


def cmd_clone(args):
    out_dir = os.path.abspath(os.path.expanduser(args.out_dir))
    os.makedirs(out_dir, exist_ok=True)
    ref_src = os.path.abspath(os.path.expanduser(args.ref_audio))
    if not os.path.isfile(ref_src):
        sys.exit(f"Error: reference audio not found: {ref_src}")

    ref_wav = os.path.join(out_dir, f"{args.prefix}-ref.wav")
    ref_probe = extract_reference_wav(ref_src, args.ref_start, args.ref_end, ref_wav)
    if not ref_probe["valid_audio"]:
        sys.exit(f"Error: failed to extract valid reference clip from {ref_src}")
    print(f"[local] extracted reference clip: {ref_probe['duration_sec']}s -> {ref_wav}", flush=True)

    scripts = []
    if args.text:
        for i, txt in enumerate(args.text, 1):
            scripts.append({"slug": f"custom-{i:02d}", "title": f"开源克隆口播{i:02d}", "text": txt})
    else:
        scripts = list(DEFAULT_SCRIPTS)

    cfg = {
        "ref_remote": "/content/ref_voice.wav",
        "ref_text": args.ref_text,
        "ref_duration_sec": ref_probe["duration_sec"],
        "prefix": args.prefix,
        "seed": args.seed,
        "speed": args.speed,
        "scripts": scripts,
    }
    tar_local = os.path.join(out_dir, "tts_bundle.tar")
    t_all0 = time.time()
    fb = ["A100"] if args.gpu.upper() == "L4" else (["L4"] if args.gpu.upper() == "A100" else [])
    with media.ColabSession(gpu=args.gpu, account=args.account, prefix="oss-tts", fallback_gpus=fb) as sess:
        sess.install(["f5-tts", "soundfile"])
        sess.upload(ref_wav, cfg["ref_remote"])
        stdout, _, exec_sec = sess.exec_script(build_remote_f5tts_script(cfg), timeout=1800, require_marker="__TTS_META_BEGIN__")
        print(stdout.split("__TTS_META_BEGIN__")[0].strip(), flush=True)
        dl_sec = sess.download("/content/tts_bundle.tar", tar_local)
        alloc_sec = sess.alloc_sec
        used_gpu = sess.gpu

    with tarfile.open(tar_local, "r") as tf:
        tf.extractall(out_dir)
    os.unlink(tar_local)

    mp = os.path.join(out_dir, "tts_manifest.json")
    manifest = json.load(open(mp, encoding="utf-8"))
    manifest.update({
        "ref_source_audio": os.path.basename(ref_src),
        "ref_start_sec": args.ref_start,
        "ref_end_sec": args.ref_end,
        "ref_local_wav": ref_wav,
        "colab_gpu_requested": args.gpu.upper(),
        "colab_gpu_allocated": used_gpu,
        "alloc_sec": alloc_sec,
        "exec_sec": exec_sec,
        "download_sec": dl_sec,
        "wall_sec": round(time.time() - t_all0, 2),
    })

    archive_files = [mp, ref_wav]
    for s in manifest["samples"]:
        sp = os.path.join(out_dir, s["filename"])
        s["local_path"] = sp
        s["ffprobe"] = media.ffprobe_audio(sp)
        if not s["ffprobe"]["valid_audio"]:
            raise RuntimeError(f"Invalid audio stream in {sp}")
        archive_files.append(sp)

    if not args.no_drive and args.drive_dest:
        print(f"[rclone] archiving {len(archive_files)} TTS files -> {args.drive_dest}...", flush=True)
        manifest["drive_files"] = media.rclone_upload(archive_files, args.drive_dest)

    with open(mp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    print(
        f"OK oss-tts: {len(manifest['samples'])} MP3s on {manifest['gpu_name']} "
        f"(peak VRAM {manifest['peak_vram_gb']}GB, gen {manifest['total_gen_sec']}s, wall {manifest['wall_sec']}s) -> {out_dir}"
    )
    for s in manifest["samples"]:
        print(f"  {s['filename']}: {s['ffprobe']['duration_sec']}s (RTF={s['rtf']}, valid={s['ffprobe']['valid_audio']}) | {s['title']}")


def build_parser():
    ap = argparse.ArgumentParser(prog="colab_oss_tts.py", description="Colab GPU open-source zero-shot Chinese voice cloning (SWivid/F5-TTS)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("clone", help="Clone Mandarin podcast voice and synthesize natural Chinese narration MP3s")
    p.add_argument("--gpu", default="L4", help="Colab GPU (default: L4)")
    p.add_argument("--ref-audio", default=DEFAULT_REF_PODCAST)
    p.add_argument("--ref-start", type=float, default=DEFAULT_REF_START)
    p.add_argument("--ref-end", type=float, default=DEFAULT_REF_END)
    p.add_argument("--ref-text", default=DEFAULT_REF_TEXT)
    p.add_argument("--text", action="append", help="Custom Chinese narration text (repeatable)")
    p.add_argument("--speed", type=float, default=1.0)
    p.add_argument("--seed", type=int, default=20261128)
    p.add_argument("--prefix", default="colab-oss-tts")
    p.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    p.add_argument("--drive-dest", default=DEFAULT_DRIVE_TTS)
    p.add_argument("--no-drive", action="store_true")
    p.add_argument("--account", default="ultra1", choices=["ultra1", "ultra2"])
    p.set_defaults(func=cmd_clone)
    return ap


def main():
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
