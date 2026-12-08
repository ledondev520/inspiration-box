#!/usr/bin/env python3
"""
ultra-media: Lean CLI uniting Google AI Ultra's Gemini API + Colab GPU pipelines.
Uses stdlib only + local `colab` / `ffmpeg` / `gcloud` CLIs.
"""
import argparse, base64, concurrent.futures, json, mimetypes, os, subprocess, sys, tempfile, urllib.error, urllib.request
from pathlib import Path

API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
ULTRA1_ADC = os.path.expanduser("~/.config/gcloud-ultra1/application_default_credentials.json")
ULTRA1_COLAB_CFG = os.path.expanduser("~/.config/colab-cli/ultra1.json")


def get_api_key():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        # Fallback: read from ~/.zshrc export line
        zshrc = os.path.expanduser("~/.zshrc")
        if os.path.exists(zshrc):
            import re
            m = re.search(r'export GEMINI_API_KEY="([^"]+)"', open(zshrc, encoding="utf-8").read())
            if m:
                key = m.group(1).strip()
    if not key:
        sys.exit("Error: GEMINI_API_KEY not found in env or ~/.zshrc")
    return key


def file_to_inline_part(path):
    mime, _ = mimetypes.guess_type(path)
    mime = mime or "application/octet-stream"
    b64 = base64.b64encode(open(path, "rb").read()).decode("ascii")
    return {"inlineData": {"mimeType": mime, "data": b64}}


def call_gemini(model, payload, timeout=180):
    url = f"{API_BASE}/{model}:generateContent?key={get_api_key()}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")
        sys.exit(f"Gemini API HTTP {e.code}: {body[:800]}")


def save_inline_media(resp, out_path, want_prefix):
    for cand in resp.get("candidates", []):
        for part in cand.get("content", {}).get("parts", []):
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("mimeType", "").startswith(want_prefix):
                raw = base64.b64decode(inline["data"])
                os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
                with open(out_path, "wb") as f:
                    f.write(raw)
                print(f"OK: saved {inline['mimeType']} ({len(raw):,} bytes) -> {out_path}")
                return inline["mimeType"]
    sys.exit(f"Error: no {want_prefix}* inlineData in response: {json.dumps(resp, ensure_ascii=False)[:600]}")


def cmd_image(args):
    if args.engine == "flow":
        sys.path.insert(0, os.path.expanduser("~/.ultra-kit"))
        import feimu_flow
        try:
            feimu_flow.generate_image(
                args.prompt, args.out, refs=args.ref, aspect=args.aspect or "1:1", model=args.model
            )
        except Exception as exc:
            sys.exit(f"Flow image error (pass --engine api to use paid Gemini API): {exc}")
        return
    parts = []
    for ref in args.ref or []:
        parts.append(file_to_inline_part(ref))
    parts.append({"text": args.prompt})
    gen_cfg = {"responseModalities": ["IMAGE"]}
    if args.aspect:
        gen_cfg["imageConfig"] = {"aspectRatio": args.aspect}
    resp = call_gemini(args.model, {"contents": [{"parts": parts}], "generationConfig": gen_cfg})
    save_inline_media(resp, args.out, "image/")


def cmd_tts(args):
    """Synthesize speech: defaults to Google Cloud Chirp 3 HD (cmn-CN), or Gemini 3.8 Flash TTS (--engine gemini)."""
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    if args.engine == "chirp3":
        sys.path.insert(0, os.path.expanduser("~/.ultra-kit"))
        import ultra_common as uc
        proj = uc.get_cloudrun_state().get("projectId", uc.DEFAULT_PROJECT)
        voice_name = args.voice or "cmn-CN-Chirp3-HD-Aoede"
        lang_code = "-".join(voice_name.split("-")[:2]) if "-" in voice_name else "cmn-CN"
        payload = {
            "input": {"text": args.text},
            "voice": {"languageCode": lang_code, "name": voice_name},
            "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": 24000},
        }
        tok = uc.get_gcp_access_token()
        req = urllib.request.Request(
            "https://texttospeech.googleapis.com/v1/text:synthesize",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {tok}", "x-goog-user-project": proj, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                resp = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            sys.exit(f"Cloud TTS HTTP {e.code}: {e.read().decode('utf-8', errors='ignore')[:600]}")
        raw = base64.b64decode(resp["audioContent"])
        with open(args.out, "wb") as f:
            f.write(raw)
        print(f"OK: Chirp3-HD ({voice_name}, {len(raw):,} bytes) -> {args.out}")
        return

    gen_cfg = {"responseModalities": ["AUDIO"]}
    if args.voice:
        gen_cfg["speechConfig"] = {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": args.voice}}}
    prompt_text = f"{args.style}\n{args.text}" if args.style else args.text
    resp = call_gemini(args.model, {"contents": [{"parts": [{"text": prompt_text}]}], "generationConfig": gen_cfg})
    mime = save_inline_media(resp, args.out, "audio/")
    if "L16" in mime or "pcm" in mime.lower():
        tmp = args.out + ".pcm"
        os.rename(args.out, tmp)
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", tmp, args.out],
            check=True,
        )
        os.remove(tmp)
        print(f"Wrapped PCM -> standard WAV: {args.out}")


def _faststart_mp4(path):
    try:
        p_dir = str(Path(__file__).resolve().parent)
        if p_dir not in sys.path:
            sys.path.insert(0, p_dir)
        import publish_precompute  # type: ignore
        publish_precompute.ensure_mp4_faststart(Path(path))
    except Exception:
        pass


def cmd_video(args):
    """Generate video with native audio via shared Feimu Flow pool (default) or Omni 1.2 Interactions API (--engine api)."""
    if args.engine == "flow":
        sys.path.insert(0, os.path.expanduser("~/.ultra-kit"))
        import feimu_flow
        try:
            feimu_flow.generate_video(
                args.prompt, args.out, refs=args.ref, duration=args.duration, aspect=args.aspect
            )
            _faststart_mp4(args.out)
        except Exception as exc:
            sys.exit(f"Flow video error (pass --engine api to use paid Vertex/Gemini API): {exc}")
        return
    sys.path.insert(0, os.path.expanduser("~/.ultra-kit"))
    import ultra_common as uc

    images = list(args.ref or [])
    video_in = getattr(args, "video_in", None)
    parts = []
    if video_in:
        if not os.path.isfile(video_in):
            sys.exit(f"Error: --video-in not found: {video_in}")
        v_mime, _ = mimetypes.guess_type(video_in)
        v_mime = v_mime or "video/mp4"
        v_bytes = open(video_in, "rb").read()
        parts.append({"type": "video", "mime_type": v_mime, "data": base64.b64encode(v_bytes).decode("ascii")})
    for ref in images:
        mime, _ = mimetypes.guess_type(ref)
        if not mime or mime == "application/octet-stream":
            with open(ref, "rb") as f:
                hdr = f.read(12)
            mime = "image/png" if hdr.startswith(b"\x89PNG") else "image/jpeg"
        b64 = base64.b64encode(open(ref, "rb").read()).decode("ascii")
        parts.append({"type": "image", "mime_type": mime, "data": b64})
    parts.append({"text": args.prompt, "type": "text"})

    aspect = args.aspect if args.aspect in ("16:9", "9:16") else "16:9"
    if args.aspect != aspect:
        print(f"[ultra-media video] Omni 1.2 supports 16:9 / 9:16; using {aspect} (requested {args.aspect})", flush=True)
    dur = int(args.duration)
    if dur not in (5, 10, 15):
        dur = 5 if dur < 8 else 10

    body = {
        "model": args.model,
        "input": parts,
        "response_format": {
            "type": "video",
            "duration": f"{dur}s",
            "aspect_ratio": aspect,
            "resolution": args.resolution,
        },
    }
    v2v_task = getattr(args, "v2v_task", "auto")
    if video_in:
        if v2v_task == "edit":
            # Verified live on Vertex AI Omni 1.2: `edit` preserves source aspect and rejects response_format.aspect_ratio.
            body["response_format"].pop("aspect_ratio", None)
            body["generation_config"] = {"video_config": {"task": "edit"}}
        elif v2v_task in ("extend", "upscale"):
            body["generation_config"] = {"video_config": {"task": v2v_task}}
    elif images:
        task = "image_to_video" if len(images) == 1 else "reference_to_video"
        body["generation_config"] = {"video_config": {"task": task}}

    data_bytes = json.dumps(body).encode("utf-8")
    resp = None
    last_err = ""

    # 1) Try Vertex AI global Interactions API (uses Ultra #1 GCP $100/mo credit)
    try:
        proj = uc.get_cloudrun_state().get("projectId", uc.DEFAULT_PROJECT)
        tok = uc.get_gcp_access_token()
        v_url = f"https://aiplatform.googleapis.com/v1beta1/projects/{proj}/locations/global/interactions"
        req = urllib.request.Request(
            v_url,
            data=data_bytes,
            headers={
                "Authorization": f"Bearer {tok}",
                "x-goog-user-project": proj,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=360) as r:
            resp = json.loads(r.read().decode("utf-8"))
    except Exception as exc:
        if isinstance(exc, urllib.error.HTTPError):
            last_err = f"Vertex HTTP {exc.code}: {exc.read().decode('utf-8', errors='ignore')[:400]}"
        else:
            last_err = f"Vertex err: {exc}"
        print(f"[ultra-media video] Vertex fallback -> Gemini Developer API ({last_err[:160]})", flush=True)

    # 2) Fallback to Gemini Developer Interactions API
    if resp is None:
        g_url = "https://generativelanguage.googleapis.com/v1beta/interactions"
        req = urllib.request.Request(
            g_url,
            data=data_bytes,
            headers={"x-goog-api-key": get_api_key(), "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=360) as r:
                resp = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            sys.exit(f"Gemini Interactions HTTP {e.code}: {e.read().decode('utf-8', errors='ignore')[:800]}")

    for step in resp.get("steps", []):
        if step.get("type") != "model_output":
            continue
        for part in step.get("content", []):
            if part.get("type") == "video" and part.get("data"):
                raw = base64.b64decode(part["data"])
                os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
                with open(args.out, "wb") as f:
                    f.write(raw)
                _faststart_mp4(args.out)
                print(f"OK: saved video/mp4 ({len(raw):,} bytes) -> {args.out}")
                return
    for part in resp.get("outputs", []):
        if part.get("type") == "video" and part.get("data"):
            raw = base64.b64decode(part["data"])
            os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
            with open(args.out, "wb") as f:
                f.write(raw)
            _faststart_mp4(args.out)
            print(f"OK: saved video/mp4 ({len(raw):,} bytes) -> {args.out}")
            return
    sys.exit(f"Error: no video output in Interactions response: {json.dumps(resp, ensure_ascii=False)[:800]}")


def colab_env(account, retries="1", req_timeout="60", backoff="5"):
    env = os.environ.copy()
    if account == "ultra2":
        env["GOOGLE_APPLICATION_CREDENTIALS"] = os.path.expanduser("~/.config/gcloud-ultra2/application_default_credentials.json")
    else:
        env["GOOGLE_APPLICATION_CREDENTIALS"] = ULTRA1_ADC
    env.setdefault("COLAB_CLI_ASSIGN_RETRIES", str(retries))
    env.setdefault("COLAB_CLI_RETRY_BACKOFF", str(backoff))
    env.setdefault("COLAB_CLI_REQUEST_TIMEOUT", str(req_timeout))
    cfg = os.path.join(tempfile.gettempdir(), f"colab-{account}-{os.getpid()}.json")
    return env, cfg


def cmd_subtitle(args):
    """Lossless cloud word-level transcription: defaults to Google Cloud STT V2 chirp_2 (<=58s -> ~5-9s) and auto-routes long audio to Colab GPU Whisper."""
    sys.path.insert(0, os.path.expanduser("~/.ultra-kit"))
    import ultra_common as uc
    mode = args.mode
    if mode == "cloud-stt":
        dur, _ = uc.ffprobe_info(args.audio)
        if dur > 58.0:
            print(f"Audio is {dur:.1f}s (>58s sync STT limit); routing losslessly to Colab GPU Whisper.")
            mode = "colab"

    out_base = os.path.splitext(args.out)[0]
    json_path = out_base + ".json"
    srt_path = out_base + ".srt"
    os.makedirs(os.path.dirname(os.path.abspath(json_path)), exist_ok=True)

    if mode == "cloud-stt":
        lang = "cmn-Hans-CN" if args.language in ("zh", "zh-CN", "cmn-Hans-CN", "") else args.language
        data = uc.cloud_stt_word_timestamps(args.audio, language=lang)
    elif mode == "local":
        with tempfile.TemporaryDirectory(prefix="whisper-loc-") as td:
            cmd = [
                "whisper", args.audio,
                "--model", args.whisper_model,
                "--output_dir", td,
                "--output_format", "json",
                "--word_timestamps", "True",
                "--fp16", "False",
            ]
            if args.language:
                cmd += ["--language", args.language]
            if args.prompt:
                cmd += ["--initial_prompt", args.prompt]
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode != 0:
                sys.exit(f"local whisper failed ({r.returncode}):\n{r.stderr[-600:]}")
            stem = os.path.splitext(os.path.basename(args.audio))[0]
            raw = json.load(open(os.path.join(td, stem + ".json"), encoding="utf-8"))
        segs = []
        for seg in raw.get("segments", []):
            segs.append({
                "start": round(float(seg["start"]), 3),
                "end": round(float(seg["end"]), 3),
                "text": seg["text"].strip(),
                "words": [{"start": round(float(w["start"]), 3), "end": round(float(w["end"]), 3), "word": w["word"]} for w in seg.get("words", [])],
            })
        data = {"language": raw.get("language", args.language), "duration": segs[-1]["end"] if segs else 0.0, "segments": segs}
    else:
        env, cfg = colab_env(args.account)
        ext = os.path.splitext(args.audio)[1] or ".wav"
        sess = f"sub-{os.getpid()}"
        remote_audio = f"/content/input_audio{ext}"
        remote_script = f"""
import json, subprocess, sys
subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "openai-whisper"], stdout=subprocess.DEVNULL)
import whisper
model = whisper.load_model({args.whisper_model!r}, device="cuda")
res = model.transcribe(
    {remote_audio!r},
    language={args.language!r} or None,
    initial_prompt={args.prompt!r} or None,
    word_timestamps=True,
    fp16=True,
)
segs = []
for seg in res.get("segments", []):
    segs.append({{
        "start": round(float(seg["start"]), 3),
        "end": round(float(seg["end"]), 3),
        "text": seg["text"].strip(),
        "words": [{{"start": round(float(w["start"]), 3), "end": round(float(w["end"]), 3), "word": w["word"]}} for w in seg.get("words", [])]
    }})
dur = segs[-1]["end"] if segs else 0.0
out = {{"language": res.get("language", {args.language!r}), "duration": dur, "segments": segs}}
print("__WHISPER_JSON_BEGIN__")
print(json.dumps(out, ensure_ascii=False))
print("__WHISPER_JSON_END__")
"""
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
            tf.write(remote_script)
            script_path = tf.name
        base_cmd = ["colab", "--auth=adc", "--config", cfg]
        try:
            r_new = subprocess.run(base_cmd + ["new", "-s", sess, "--gpu", args.gpu], env=env, capture_output=True, text=True)
            if r_new.returncode != 0:
                sys.exit(f"colab new failed ({r_new.returncode}):\n{r_new.stdout}\n{r_new.stderr}")
            r_up = subprocess.run(base_cmd + ["upload", "-s", sess, args.audio, remote_audio], env=env, capture_output=True, text=True)
            if r_up.returncode != 0:
                sys.exit(f"colab upload failed ({r_up.returncode}):\n{r_up.stdout}\n{r_up.stderr}")
            r = subprocess.run(base_cmd + ["exec", "-s", sess, "--timeout", str(args.exec_timeout), "-f", script_path], env=env, capture_output=True, text=True)
            if r.returncode != 0:
                sys.exit(f"colab exec failed ({r.returncode}):\n{r.stdout[-800:]}\n{r.stderr[-800:]}")
        finally:
            if os.path.exists(script_path):
                os.unlink(script_path)
            subprocess.run(base_cmd + ["stop", "-s", sess], env=env, capture_output=True, text=True)
            for p in (cfg, cfg + ".lock"):
                if os.path.exists(p):
                    os.unlink(p)

        stdout = r.stdout
        b = stdout.find("__WHISPER_JSON_BEGIN__")
        e = stdout.find("__WHISPER_JSON_END__")
        if b == -1 or e == -1:
            sys.exit(f"Failed to parse Whisper output:\n{stdout[-600:]}\n{r.stderr[-400:]}")
        data = json.loads(stdout[b + len("__WHISPER_JSON_BEGIN__"):e].strip())

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    def fmt_ts(sec):
        ms = int(round(sec * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    srt_lines = []
    for idx, seg in enumerate(data["segments"], 1):
        srt_lines.append(f"{idx}\n{fmt_ts(seg['start'])} --> {fmt_ts(seg['end'])}\n{seg['text']}\n")
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(srt_lines))
    print(f"OK ({mode}): {len(data['segments'])} segments ({data['duration']}s, lang={data['language']}) -> {srt_path} & {json_path}")


def cmd_colab_img(args):
    """Run headless open-source image generation (SDXL-Turbo via diffusers) on Colab GPU and pull PNG locally."""
    env, cfg = colab_env(args.account)
    remote_script = f"""
import base64, io, subprocess, sys
subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "diffusers", "transformers", "accelerate", "safetensors"], stdout=subprocess.DEVNULL)
import torch
from diffusers import AutoPipelineForText2Image
pipe = AutoPipelineForText2Image.from_pretrained("stabilityai/sdxl-turbo", torch_dtype=torch.float16, variant="fp16").to("cuda")
img = pipe(prompt={args.prompt!r}, num_inference_steps={args.steps}, guidance_scale=0.0, width={args.width}, height={args.height}).images[0]
buf = io.BytesIO()
img.save(buf, format="PNG")
print("__IMG_B64_BEGIN__")
print(base64.b64encode(buf.getvalue()).decode("ascii"))
print("__IMG_B64_END__")
"""
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
        tf.write(remote_script)
        script_path = tf.name
    try:
        r = subprocess.run(
            ["colab", "--auth=adc", "--config", cfg, "run", "--gpu", args.gpu, script_path],
            env=env, capture_output=True, text=True,
        )
        if r.returncode != 0:
            sys.exit(f"colab run failed ({r.returncode}):\n{r.stdout[-600:]}\n{r.stderr[-600:]}")
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)
        for p in (cfg, cfg + ".lock"):
            if os.path.exists(p):
                os.unlink(p)

    b = r.stdout.find("__IMG_B64_BEGIN__")
    e = r.stdout.find("__IMG_B64_END__")
    if b == -1 or e == -1:
        sys.exit(f"Failed to parse Colab image output:\n{r.stdout[-500:]}\n{r.stderr[-400:]}")
    raw = base64.b64decode(r.stdout[b + len("__IMG_B64_BEGIN__"):e].strip())
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "wb") as f:
        f.write(raw)
    print(f"OK: Colab SDXL-Turbo PNG ({len(raw):,} bytes) -> {args.out}")


def cmd_render(args):
    """Cloud-first HyperFrames render: supports pure-cloud direct Drive delivery (--drive-name) or standard local download."""
    if args.drive_name:
        sys.path.insert(0, os.path.expanduser("~/.ultra-kit"))
        import ultra_common as uc
        uc.cloud_render_and_deliver(
            args.project,
            args.audio or "",
            args.drive_name,
            width=args.width,
            height=args.height,
            fps=args.fps,
            quality=args.quality,
            four_k=args.four_k,
            parallel=args.parallel or uc.MAX_PARALLEL,
            download_to=args.out or "",
        )
        return

    out_path = os.path.abspath(args.out or f"{os.path.basename(os.path.abspath(args.project))}.mp4")
    script = os.path.expanduser("~/.agents/skills/hf-cloud-render/scripts/cloud_render.sh")
    if not os.path.exists(script):
        sys.exit(f"Error: render script not found at {script}")
    cmd = ["bash", script, args.project, "--out", out_path, "--width", str(args.width),
           "--height", str(args.height), "--fps", str(args.fps), "--quality", args.quality]
    if args.audio:
        cmd += ["--audio", args.audio]
    if args.four_k:
        cmd.append("--4k")
    if args.skip_check:
        cmd.append("--skip-check")
    env = os.environ.copy()
    if args.parallel:
        env["MAX_PARALLEL"] = str(args.parallel)
    subprocess.run(cmd, env=env, check=True)
    if args.upload:
        dest = args.upload if ":" in args.upload else "ultra1:ai-workspace/renders/"
        subprocess.run(["rclone", "copy", out_path, dest], check=True)
        print(f"OK: uploaded -> {dest}{os.path.basename(out_path)}")


def cmd_status(args):
    """Print concise health & quota summary across all Ultra #1 pools in parallel (never prints secrets)."""
    def run_out(cmd, env=None, timeout=20):
        try:
            r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout)
            return r.returncode, r.stdout.strip(), r.stderr.strip()
        except Exception as exc:
            return 1, "", str(exc)

    print("=== Google AI Ultra #1 Status ===")
    try:
        k = get_api_key()
        print(f"[Gemini API]  key configured (len={len(k)})")
    except SystemExit as exc:
        print(f"[Gemini API]  MISSING ({exc})")

    state_path = os.path.expanduser("~/.hyperframes/cloudrun-state.json")
    proj, region = "YOUR_GCP_PROJECT_ID", "us-central1"
    if os.path.exists(state_path):
        st = json.load(open(state_path))
        proj = st.get("projectId", proj)
        region = st.get("region", region)

    def _probe_cloud_run():
        rc, out, err = run_out([
            "gcloud", "run", "services", "describe", "hyperframes-render",
            f"--region={region}", f"--project={proj}",
            "--format=json(spec.template.metadata.annotations,spec.template.spec.containers[0].resources)"
        ])
        if rc == 0 and out:
            svc = json.loads(out)
            ann = svc.get("spec", {}).get("template", {}).get("metadata", {}).get("annotations", {})
            lim = svc.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [{}])[0].get("resources", {}).get("limits", {})
            return f"[Cloud Run]   hyperframes-render ({proj}/{region}): cpu={lim.get('cpu')} mem={lim.get('memory')} min={ann.get('autoscaling.knative.dev/minScale')} max={ann.get('autoscaling.knative.dev/maxScale')}"
        return f"[Cloud Run]   ERROR: {err[:160]}"

    def _probe_job(name):
        rc, out, _ = run_out(["gcloud", "run", "jobs", "describe", name, f"--region={region}", f"--project={proj}", "--format=value(name)"])
        return "ready" if rc == 0 and out else "missing"

    def _probe_colab(acct_key, label):
        env, cfg = colab_env(acct_key)
        try:
            rc, out, err = run_out(["colab", "--auth=adc", "--config", cfg, "usage"], env=env)
            if rc == 0:
                lines = [l.strip() for l in out.splitlines() if l.strip()]
                return f"{label} " + " | ".join(lines[:4])
            return f"{label} ERROR: {err[:160]}"
        finally:
            for p in (cfg, cfg + ".lock"):
                if os.path.exists(p):
                    os.unlink(p)

    def _probe_fuse(fuse_bin):
        rc_f, out_f, err_f = run_out([fuse_bin, "status", "--brief"], timeout=15)
        return f"[Colab Fuse]  {out_f if rc_f == 0 and out_f else 'ERROR: ' + err_f[:140]}"

    def _probe_drive():
        rc, out, err = run_out(["rclone", "about", "ultra1:"])
        if rc == 0:
            summary = " | ".join(l.strip() for l in out.splitlines() if l.strip())
            return f"[Drive 30TB]  {summary}"
        return f"[Drive 30TB]  ERROR: {err[:160]}"

    def _probe_workspace():
        gws_env = os.environ.copy()
        gws_cred = os.path.expanduser("~/.config/gws/credentials_ultra1.json")
        if os.path.exists(gws_cred):
            gws_env.setdefault("GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE", gws_cred)
        rc, _, err = run_out(["gws", "drive", "files", "list", "--params", '{"pageSize":1,"fields":"files(id)"}'], env=gws_env)
        return f"[Workspace]   {'OK (gws Drive API reachable)' if rc == 0 else 'ERROR: ' + err[:120]}"

    def _probe_flow():
        sys.path.insert(0, os.path.expanduser("~/.ultra-kit"))
        try:
            import feimu_flow
            if feimu_flow.is_configured():
                fst = feimu_flow.get_status()
                accts = ", ".join(
                    f"{a.get('name') or a.get('label') or a.get('profile')}={'on' if a.get('online') else 'off'}({a.get('credits')})"
                    for a in fst["accounts"]
                )
                return f"[Flow Pool]   online={fst['online']} credits={fst['credits']} ({accts})"
            return "[Flow Pool]   not configured (~/.config/h3-studio/admin-key missing)"
        except Exception as exc:
            return f"[Flow Pool]   ERROR: {str(exc)[:140]}"

    colab_accts = [("ultra1", "[Colab GPU #1]")]
    if os.path.exists(os.path.expanduser("~/.config/gcloud-ultra2/application_default_credentials.json")):
        colab_accts.append(("ultra2", "[Colab GPU #2]"))
    fuse_bin = os.path.expanduser("~/.local/bin/colab-fuse")

    with concurrent.futures.ThreadPoolExecutor(max_workers=9) as pool:
        f_cr = pool.submit(_probe_cloud_run)
        f_w = pool.submit(_probe_job, "ultra-watcher")
        f_d = pool.submit(_probe_job, "ultra-deliver")
        f_colabs = [pool.submit(_probe_colab, k, lbl) for k, lbl in colab_accts]
        f_fuse = pool.submit(_probe_fuse, fuse_bin) if os.path.exists(fuse_bin) else None
        f_drv = pool.submit(_probe_drive)
        f_gws = pool.submit(_probe_workspace)
        f_flow = pool.submit(_probe_flow)

        print(f_cr.result())
        print(f"[Cloud Jobs]  watcher={f_w.result()} | deliver={f_d.result()}")
        for fc in f_colabs:
            print(fc.result())
        if f_fuse is not None:
            print(f_fuse.result())
        print(f_drv.result())
        print(f_gws.result())
        print(f_flow.result())


def main():
    ap = argparse.ArgumentParser(prog="ultra-media", description="Google AI Ultra media & Colab GPU toolkit")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_img = sub.add_parser("image", help="Generate/edit image via shared Feimu Flow pool (default) or Nano Banana API")
    p_img.add_argument("prompt")
    p_img.add_argument("-o", "--out", required=True)
    p_img.add_argument("--ref", action="append", help="Reference image path (repeatable)")
    p_img.add_argument("--aspect", help="e.g. 16:9, 9:16, 1:1, 4:3, 3:4")
    p_img.add_argument("--model", default="gemini-nano-banana-2.1")
    p_img.add_argument("--engine", default="flow", choices=["flow", "api"], help="flow (default, Feimu member credits) or api (paid Gemini API)")
    p_img.set_defaults(func=cmd_image)

    p_tts = sub.add_parser("tts", help="Synthesize speech via Cloud Chirp 3 HD (default) or Gemini 3.8 Flash TTS")
    p_tts.add_argument("text")
    p_tts.add_argument("-o", "--out", required=True)
    p_tts.add_argument("--engine", default="chirp3", choices=["chirp3", "gemini"])
    p_tts.add_argument("--voice", default="", help="Chirp3 voice e.g. cmn-CN-Chirp3-HD-Aoede/Charon, or Gemini voice")
    p_tts.add_argument("--style", default="", help="Optional director tone prompt (Gemini engine)")
    p_tts.add_argument("--model", default="gemini-3.8-flash-tts")
    p_tts.set_defaults(func=cmd_tts)

    p_vid = sub.add_parser("video", help="Generate video with native audio via shared Feimu Flow pool (default) or Omni 1.2 API")
    p_vid.add_argument("prompt")
    p_vid.add_argument("-o", "--out", required=True)
    p_vid.add_argument("--ref", action="append", help="Reference/first-frame image (1=i2v, 2-7=r2v)")
    p_vid.add_argument("--video-in", help="Input video file for Omni 1.2 video-to-video restyle (API mode)")
    p_vid.add_argument("--v2v-task", default="auto", choices=["auto", "edit", "extend", "upscale"], help="Omni V2V task (default: auto; verified live on Vertex AI Omni 1.2)")
    p_vid.add_argument("--duration", type=int, default=5, help="Duration in seconds (Flow: 3-15; API: 5/10/15)")
    p_vid.add_argument("--aspect", default="16:9", help="Aspect ratio (16:9 or 9:16)")
    p_vid.add_argument("--resolution", default="720p", help="Resolution (API mode: 720p, 1080p)")
    p_vid.add_argument("--model", default="gemini-omni-1.2-flash")
    p_vid.add_argument("--engine", default="flow", choices=["flow", "api"], help="flow (default, Feimu member credits) or api (paid Vertex/Gemini API)")
    p_vid.set_defaults(func=cmd_video)

    p_sub = sub.add_parser("subtitle", help="Lossless cloud word-level transcription (default: Cloud STT V2 chirp_2; >58s auto Colab GPU)")
    p_sub.add_argument("audio", help="Audio or video file path (.wav/.mp3/.mp4)")
    p_sub.add_argument("-o", "--out", required=True, help="Output base path (.srt & .json written)")
    p_sub.add_argument("--language", default="zh")
    p_sub.add_argument("--prompt", default="", help="Optional Whisper initial_prompt glossary (Colab mode)")
    p_sub.add_argument("--whisper-model", default="small")
    p_sub.add_argument("--mode", default="cloud-stt", choices=["cloud-stt", "colab", "local"])
    p_sub.add_argument("--gpu", default="T4")
    p_sub.add_argument("--exec-timeout", type=int, default=900, help="Colab exec idle timeout in seconds (default: 900)")
    p_sub.add_argument("--account", default="ultra1", choices=["ultra1", "ultra2"])
    p_sub.set_defaults(func=cmd_subtitle)

    p_cimg = sub.add_parser("colab-img", help="Headless open-source SDXL-Turbo image generation on Colab GPU")
    p_cimg.add_argument("prompt")
    p_cimg.add_argument("-o", "--out", required=True)
    p_cimg.add_argument("--width", type=int, default=768)
    p_cimg.add_argument("--height", type=int, default=512)
    p_cimg.add_argument("--steps", type=int, default=4)
    p_cimg.add_argument("--gpu", default="T4")
    p_cimg.add_argument("--account", default="ultra1", choices=["ultra1", "ultra2"])
    p_cimg.set_defaults(func=cmd_colab_img)

    p_ren = sub.add_parser("render", help="Render HyperFrames project on Cloud Run 5x (use --drive-name for pure-cloud Drive delivery)")
    p_ren.add_argument("project", help="HyperFrames project directory")
    p_ren.add_argument("-o", "--out", help="Optional local MP4 download path")
    p_ren.add_argument("--drive-name", help="Pure-cloud mode: mux in-cloud & deliver directly to ultra1:ai-workspace/renders/<name> (zero Mac download)")
    p_ren.add_argument("--audio", help="Audio file to mux")
    p_ren.add_argument("--width", type=int, default=1920)
    p_ren.add_argument("--height", type=int, default=1080)
    p_ren.add_argument("--fps", type=int, default=30)
    p_ren.add_argument("--quality", default="high", choices=["draft", "standard", "high"])
    p_ren.add_argument("--4k", dest="four_k", action="store_true", help="Supersample to 4K")
    p_ren.add_argument("--parallel", type=int, help="Override MAX_PARALLEL chunks")
    p_ren.add_argument("--skip-check", action="store_true")
    p_ren.add_argument("--upload", nargs="?", const="ultra1:ai-workspace/renders/", help="Upload local MP4 to rclone remote")
    p_ren.set_defaults(func=cmd_render)

    p_st = sub.add_parser("status", help="Inspect Ultra #1 resource health & quota status")
    p_st.set_defaults(func=cmd_status)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
