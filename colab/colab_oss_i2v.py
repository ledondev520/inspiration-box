#!/usr/bin/env python3
"""
colab_oss_i2v.py — Colab A100/L4 open-source Image-to-Video (I2V) generator bringing self-trained LoRA stills to life.

Uses verified non-gated diffusers I2V pipelines:
  - cogvideox-5b-i2v (default): zai-org/CogVideoX-5b-I2V (720x480, 49 frames @ 10fps = 4.9s, 5B dedicated I2V DiT)
  - ltx-i2v: Lightricks/LTX-Video-0.9.5 (LTXImageToVideoPipeline, 768x512, 97 frames @ 24fps = 4.04s)

Automatically runs full-GPU on A100-40GB and transparently enables model CPU offload + VAE tiling on L4 22GB
without reducing output resolution or frame count. All runs use isolated ADC + guaranteed try/finally teardown.
"""
import argparse, json, os, subprocess, sys, tarfile, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import colab_oss_media as media
import colab_oss_video as vidmod

DEFAULT_OUT_DIR = os.path.expanduser("~/.ultra-kit/colab_oss_media_out/i2v")
DEFAULT_DRIVE_I2V = "gdrive:ai-workspace/colab-oss-lab/i2v/"
LORA_AB_DIR = os.path.expanduser("~/.ultra-kit/colab_oss_media_out/lora-runs/box-daylight-editorial/ab_compare")

I2V_PRESETS = {
    "cogvideox-5b-i2v": {
        "repo": "zai-org/CogVideoX-5b-I2V",
        "arch": "cogvideox",
        "width": 720,
        "height": 480,
        "num_frames": 49,
        "fps": 10,
        "steps": 35,
        "guidance": 6.0,
    },
    "ltx-i2v": {
        "repo": "Lightricks/LTX-Video-0.9.5",
        "arch": "ltx",
        "width": 768,
        "height": 512,
        "num_frames": 97,
        "fps": 24,
        "steps": 32,
        "guidance": 3.0,
    },
}

DEFAULT_I2V_TASKS = [
    {
        "slug": "lora-desk-i2v",
        "title": "自训 LoRA 日光书桌微动封面",
        "image": os.path.join(LORA_AB_DIR, "ab-01-study-desk-lora.png"),
        "prompt": (
            "Gentle realistic slow-motion editorial cinema shot, delicate wisps of warm steam slowly rising from "
            "the ceramic coffee cup while soft morning sunlight and window leaf shadows drift subtly across the "
            "cream notebook and wooden desk, ultra steady locked camera, serene Kinfolk magazine daylight atmosphere"
        ),
        "compare_note": "相比纯文生视频 Wan2.1 1.3B，由自训 LoRA 静图首帧驱动后材质纹理、纸页装订与杯体轮廓细节保真度显著跃升",
    },
    {
        "slug": "lora-ceramic-i2v",
        "title": "自训 LoRA 石台陶艺窗影微动封面",
        "image": os.path.join(LORA_AB_DIR, "ab-03-stone-shelf-lora.png"),
        "prompt": (
            "Calm subtle architectural daylight cinema shot, gentle morning breeze slowly swaying the slender olive "
            "branch leaves resting in the stoneware bowl while soft warm window sunlight shifts imperceptibly across "
            "the cream plaster wall and textured stone ledge, steady tripod frame, Cereal magazine aesthetic"
        ),
        "compare_note": "首帧直接锁定自训白天杂志风 LoRA 陶艺光影与构图，动态阶段仅驱动枝叶轻摇与窗影呼吸感，零主体形变",
    },
]


def build_remote_i2v_script(cfg):
    cfg_json = json.dumps(cfg, ensure_ascii=False)
    return f"""import json, os, subprocess, sys, tarfile, time, traceback
os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
os.environ["TQDM_DISABLE"] = "1"
CFG = json.loads({cfg_json!r})
t_boot = time.time()

try:
    import torch, diffusers
    from PIL import Image, ImageOps
    from diffusers.utils import export_to_video

    assert torch.cuda.is_available(), "CUDA GPU required for I2V"
    gpu_name = torch.cuda.get_device_name(0)
    vram_total_gb = round(torch.cuda.get_device_properties(0).total_memory / (1024 ** 3), 2)
    print(f"[i2v] GPU={{gpu_name}} VRAM={{vram_total_gb}}GB torch={{torch.__version__}} diffusers={{diffusers.__version__}}", flush=True)

    t_load0 = time.time()
    if CFG["arch"] == "cogvideox":
        from diffusers import CogVideoXDPMScheduler, CogVideoXImageToVideoPipeline
        pipe = CogVideoXImageToVideoPipeline.from_pretrained(CFG["repo"], torch_dtype=torch.bfloat16)
        pipe.scheduler = CogVideoXDPMScheduler.from_config(pipe.scheduler.config, timestep_spacing="trailing")
        if vram_total_gb < 32:
            pipe.enable_model_cpu_offload()
        else:
            pipe.to("cuda")
        if hasattr(pipe, "vae"):
            if hasattr(pipe.vae, "enable_slicing"):
                pipe.vae.enable_slicing()
            if hasattr(pipe.vae, "enable_tiling"):
                pipe.vae.enable_tiling()
    else:
        from diffusers import LTXImageToVideoPipeline
        pipe = LTXImageToVideoPipeline.from_pretrained(CFG["repo"], torch_dtype=torch.bfloat16)
        if vram_total_gb < 28:
            pipe.enable_model_cpu_offload()
        else:
            pipe.to("cuda")
    load_sec = round(time.time() - t_load0, 2)
    print(f"[i2v] loaded {{CFG['repo']}} in {{load_sec}}s", flush=True)

    out_dir = "/content/i2v_out"
    os.makedirs(out_dir, exist_ok=True)
    torch.cuda.reset_peak_memory_stats()
    records = []
    t_gen0 = time.time()

    for idx, item in enumerate(CFG["tasks"], 1):
        src_im = Image.open(item["remote_image"]).convert("RGB")
        # Clean center-crop fit to target widescreen resolution without stretching
        cond_im = ImageOps.fit(src_im, (CFG["width"], CFG["height"]), method=Image.Resampling.LANCZOS)
        seed = int(CFG["seed"]) + idx - 1
        gen = torch.Generator(device="cuda").manual_seed(seed)
        t0 = time.time()
        call_kw = {{
            "image": cond_im,
            "prompt": item["prompt"],
            "width": CFG["width"],
            "height": CFG["height"],
            "num_frames": CFG["num_frames"],
            "num_inference_steps": CFG["steps"],
            "guidance_scale": CFG["guidance"],
            "generator": gen,
        }}
        if CFG["arch"] == "cogvideox":
            call_kw["use_dynamic_cfg"] = True
        frames = pipe(**call_kw).frames[0]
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
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17", "-movflags", "+faststart",
            final_mp4,
        ])
        os.unlink(raw_mp4)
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
            "source_image": item["source_name"],
            "prompt": item["prompt"],
            "compare_note": item["compare_note"],
            "seed": seed,
            "width": CFG["width"],
            "height": CFG["height"],
            "fps": CFG["fps"],
            "num_frames": len(frames),
            "duration_sec": round(len(frames) / float(CFG["fps"]), 2),
            "size_bytes": os.path.getsize(final_mp4),
            "gen_sec": gen_sec,
        }})
        print(f"[i2v] [{{idx}}/{{len(CFG['tasks'])}}] {{fname}} ({{CFG['width']}}x{{CFG['height']}}, {{len(frames)}}f @ {{CFG['fps']}}fps, {{gen_sec}}s)", flush=True)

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
    mp = os.path.join(out_dir, "i2v_manifest.json")
    with open(mp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    with tarfile.open("/content/i2v_bundle.tar", "w") as tf:
        tf.add(mp, arcname="i2v_manifest.json")
        for r in records:
            for k in ("filename", "poster", "mid_frame"):
                tf.add(os.path.join(out_dir, r[k]), arcname=r[k])
    print("__I2V_META_BEGIN__")
    print(json.dumps(manifest, ensure_ascii=False))
    print("__I2V_META_END__")
except Exception:
    traceback.print_exc(file=sys.stdout)
    sys.exit(1)
"""


def cmd_gen_i2v(args):
    preset_key = args.model
    spec = dict(I2V_PRESETS.get(preset_key, I2V_PRESETS["cogvideox-5b-i2v"]))
    if preset_key not in I2V_PRESETS:
        spec["repo"] = preset_key
        spec["arch"] = "ltx" if "ltx" in preset_key.lower() else "cogvideox"

    tasks = []
    if args.image:
        prompts = args.prompt or [t["prompt"] for t in DEFAULT_I2V_TASKS]
        for idx, img_p in enumerate(args.image, 1):
            abs_p = os.path.abspath(os.path.expanduser(img_p))
            if not os.path.isfile(abs_p):
                sys.exit(f"Error: input image not found: {abs_p}")
            tasks.append({
                "slug": f"custom-i2v-{idx:02d}",
                "title": f"LoRA 图生视频动态封面 {idx:02d}",
                "local_image": abs_p,
                "source_name": os.path.basename(abs_p),
                "remote_image": f"/content/i2v_src_{idx:02d}.png",
                "prompt": prompts[(idx - 1) % len(prompts)],
                "compare_note": "自训白天杂志风 LoRA 静图驱动 I2V 动态封面",
            })
    else:
        for idx, item in enumerate(DEFAULT_I2V_TASKS[: max(1, args.count)], 1):
            abs_p = os.path.abspath(os.path.expanduser(item["image"]))
            if not os.path.isfile(abs_p):
                sys.exit(f"Error: default LoRA source image not found: {abs_p}")
            tasks.append({
                "slug": item["slug"],
                "title": item["title"],
                "local_image": abs_p,
                "source_name": os.path.basename(abs_p),
                "remote_image": f"/content/i2v_src_{idx:02d}.png",
                "prompt": item["prompt"],
                "compare_note": item["compare_note"],
            })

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
        "tasks": [{k: v for k, v in t.items() if k != "local_image"} for t in tasks],
    }

    out_dir = os.path.abspath(os.path.expanduser(args.out_dir))
    os.makedirs(out_dir, exist_ok=True)
    tar_local = os.path.join(out_dir, "i2v_bundle.tar")

    t_all0 = time.time()
    fb = ["L4"] if args.gpu.upper() == "A100" else (["A100"] if args.gpu.upper() == "L4" else [])
    with media.ColabSession(gpu=args.gpu, account=args.account, prefix="oss-i2v", fallback_gpus=fb) as sess:
        sess.install(["imageio", "imageio-ffmpeg", "sentencepiece"])
        for t in tasks:
            sess.upload(t["local_image"], t["remote_image"])
        stdout, _, exec_sec = sess.exec_script(build_remote_i2v_script(cfg), timeout=2400, require_marker="__I2V_META_BEGIN__")
        print(stdout.split("__I2V_META_BEGIN__")[0].strip(), flush=True)
        dl_sec = sess.download("/content/i2v_bundle.tar", tar_local)
        alloc_sec = sess.alloc_sec
        used_gpu = sess.gpu

    with tarfile.open(tar_local, "r") as tf:
        tf.extractall(out_dir)
    os.unlink(tar_local)

    mp = os.path.join(out_dir, "i2v_manifest.json")
    manifest = json.load(open(mp, encoding="utf-8"))
    manifest.update({
        "colab_gpu_requested": args.gpu.upper(),
        "colab_gpu_allocated": used_gpu,
        "alloc_sec": alloc_sec,
        "exec_sec": exec_sec,
        "download_sec": dl_sec,
        "wall_sec": round(time.time() - t_all0, 2),
    })

    archive_files = [mp]
    for v in manifest["videos"]:
        vp = os.path.join(out_dir, v["filename"])
        v["local_path"] = vp
        v["poster_path"] = os.path.join(out_dir, v["poster"])
        v["mid_frame_path"] = os.path.join(out_dir, v["mid_frame"])
        v["ffprobe"] = vidmod.ffprobe_video(vp)
        if not v["ffprobe"]["valid_video"]:
            raise RuntimeError(f"Invalid I2V video stream in {vp}")
        archive_files.extend([vp, v["poster_path"], v["mid_frame_path"]])

    if not args.no_drive and args.drive_dest:
        print(f"[rclone] archiving {len(archive_files)} I2V files -> {args.drive_dest}...", flush=True)
        manifest["drive_files"] = media.rclone_upload(archive_files, args.drive_dest)

    with open(mp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    print(
        f"OK gen-i2v: {len(manifest['videos'])} MP4s on {manifest['gpu_name']} "
        f"(peak VRAM {manifest['peak_vram_gb']}GB / {manifest['vram_total_gb']}GB, "
        f"gen {manifest['total_gen_sec']}s, wall {manifest['wall_sec']}s) -> {out_dir}"
    )


def build_parser():
    ap = argparse.ArgumentParser(prog="colab_oss_i2v.py", description="Colab A100/L4 LoRA-driven open-source Image-to-Video (I2V) CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("gen-i2v", help="Animate self-trained LoRA editorial stills into 4-5s motion covers")
    p.add_argument("--gpu", default="A100", help="Colab GPU (default: A100, transparent L4+offload fallback)")
    p.add_argument("--model", default="cogvideox-5b-i2v", help="Preset (cogvideox-5b-i2v, ltx-i2v) or non-gated HF repo")
    p.add_argument("--count", type=int, default=2)
    p.add_argument("--image", action="append", help="Input still image path (repeatable)")
    p.add_argument("--prompt", action="append", help="Motion prompt (repeatable)")
    p.add_argument("--width", type=int, default=0)
    p.add_argument("--height", type=int, default=0)
    p.add_argument("--num-frames", type=int, default=0)
    p.add_argument("--fps", type=int, default=0)
    p.add_argument("--steps", type=int, default=0)
    p.add_argument("--guidance", type=float, default=None)
    p.add_argument("--seed", type=int, default=20261128)
    p.add_argument("--prefix", default="colab-oss-i2v")
    p.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    p.add_argument("--drive-dest", default=DEFAULT_DRIVE_I2V)
    p.add_argument("--no-drive", action="store_true")
    p.add_argument("--account", default="ultra1", choices=["ultra1", "ultra2"])
    p.set_defaults(func=cmd_gen_i2v)
    return ap


def main():
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
