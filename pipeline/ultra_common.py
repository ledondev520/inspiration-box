#!/usr/bin/env python3
"""
ultra_common.py — Pure-cloud lossless helpers for Google AI Ultra #1 pipelines.
Mac stays a thin dispatcher:
  - TTS: Google Cloud Chirp 3 HD (default) or Gemini 3.8 Flash TTS
  - STT: Google Cloud Speech-to-Text V2 chirp_2 (~5-9s character-level acoustic timestamps) or Colab GPU Whisper
  - Render & Delivery: Cloud Run 5x (:0928-cjk baked Noto Sans SC) -> in-datacenter ultra-deliver Job -> Google Drive + Sheets
    (zero Mac video download / re-upload unless --download explicitly requested)
"""
import base64, concurrent.futures, datetime, json, os, re, shutil, subprocess, sys, tempfile, threading, time, urllib.error, urllib.parse, urllib.request

ASSETS_DIR = os.path.expanduser("~/.ultra-kit/assets")
GSAP_SRC = os.path.join(ASSETS_DIR, "gsap.min.js")
STATE_PATH = os.path.expanduser("~/.hyperframes/cloudrun-state.json")
ULTRA1_ADC = os.path.expanduser("~/.config/gcloud-ultra1/application_default_credentials.json")
DEFAULT_PROJECT = "YOUR_GCP_PROJECT_ID"
DEFAULT_REGION = "us-central1"
DEFAULT_BUCKET = "hyperframes-render-YOUR_GCP_PROJECT_ID"
DRIVE_RENDERS_FOLDER_ID = "1ITa7Hir4nIZpC9eHU_Yx8RADOMK-G9nj"
LEDGER_SHEET_ID = "1urApkBqNtHuaZEUlnFRW9-nz3ZSeES8_lSbwFDZrRWs"
GWS_CRED = os.path.expanduser("~/.config/gws/credentials_ultra1.json")
HF_VERSION = os.environ.get("HF_VERSION", "0.9.28")
MAX_PARALLEL = int(os.environ.get("MAX_PARALLEL", "5"))


def get_cloudrun_state():
    if os.path.exists(STATE_PATH):
        return json.load(open(STATE_PATH, encoding="utf-8"))
    return {"projectId": DEFAULT_PROJECT, "region": DEFAULT_REGION, "bucketName": DEFAULT_BUCKET}


def get_api_key():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        zshrc = os.path.expanduser("~/.zshrc")
        if os.path.exists(zshrc):
            m = re.search(r'export GEMINI_API_KEY="([^"]+)"', open(zshrc, encoding="utf-8").read())
            if m:
                key = m.group(1).strip()
    if not key:
        sys.exit("Error: GEMINI_API_KEY not found in env or ~/.zshrc")
    return key


_TOKEN_CACHE: dict[str, tuple[str, float]] = {}
_TOKEN_LOCK = threading.Lock()


def get_gcp_access_token():
    """Fetch GCP OAuth2 access token via direct refresh POST (~150ms, 45m cache), fallback to gcloud CLI."""
    adc_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or (ULTRA1_ADC if os.path.exists(ULTRA1_ADC) else "")
    now = time.time()
    with _TOKEN_LOCK:
        cached = _TOKEN_CACHE.get(adc_path)
        if cached and cached[1] - now > 120:
            return cached[0]

    if adc_path and os.path.isfile(adc_path):
        try:
            cred = json.load(open(adc_path, encoding="utf-8"))
            if cred.get("type") == "authorized_user" and cred.get("refresh_token") and cred.get("client_id") and cred.get("client_secret"):
                body = urllib.parse.urlencode({
                    "client_id": cred["client_id"],
                    "client_secret": cred["client_secret"],
                    "refresh_token": cred["refresh_token"],
                    "grant_type": "refresh_token",
                }).encode("utf-8")
                req = urllib.request.Request(
                    "https://oauth2.googleapis.com/token",
                    data=body,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=15) as r:
                    tok_data = json.loads(r.read().decode("utf-8"))
                tok = str(tok_data.get("access_token") or "").strip()
                if tok:
                    ttl = min(int(tok_data.get("expires_in") or 3600), 3300)
                    with _TOKEN_LOCK:
                        _TOKEN_CACHE[adc_path] = (tok, time.time() + ttl)
                    return tok
        except Exception:
            pass

    env = os.environ.copy()
    if os.path.exists(ULTRA1_ADC):
        env.setdefault("GOOGLE_APPLICATION_CREDENTIALS", ULTRA1_ADC)
    tok = subprocess.check_output(
        ["gcloud", "auth", "application-default", "print-access-token"],
        env=env, text=True,
    ).strip()
    if tok:
        with _TOKEN_LOCK:
            _TOKEN_CACHE[adc_path] = (tok, time.time() + 2700)
    return tok


def ffprobe_info(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", path],
        capture_output=True, text=True, check=True,
    )
    d = json.loads(r.stdout)
    dur = float(d.get("format", {}).get("duration", 0.0) or 0.0)
    has_audio = any(s.get("codec_type") == "audio" for s in d.get("streams", []))
    return dur, has_audio


def split_clauses(script):
    return [c.strip() for c in re.split(r"[。！？；，、\n]+", script) if c.strip()]


def parse_proto_dur(val):
    if not val:
        return 0.0
    return float(str(val).rstrip("s") or 0.0)


def cloud_stt_word_timestamps(audio_path, language="cmn-Hans-CN", project=DEFAULT_PROJECT, region=DEFAULT_REGION):
    """Run Google Cloud Speech-to-Text V2 (chirp_2) for fast lossless word/char acoustic timestamps (~5-9s, pure cloud)."""
    dur, _ = ffprobe_info(audio_path)
    if dur > 58.0:
        raise ValueError(f"Audio duration {dur:.1f}s exceeds sync STT 58s limit; use colab mode for long audio")

    # Convert to compact 16kHz mono LINEAR16 WAV so payload stays tiny & chirp_2 decodes cleanly
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        tmp_wav = tf.name
    try:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", audio_path, "-ac", "1", "-ar", "16000", "-f", "wav", tmp_wav],
            check=True,
        )
        raw = open(tmp_wav, "rb").read()
    finally:
        if os.path.exists(tmp_wav):
            os.unlink(tmp_wav)

    token = get_gcp_access_token()
    payload = {
        "config": {
            "autoDecodingConfig": {},
            "languageCodes": [language],
            "model": "chirp_2",
            "features": {"enableWordTimeOffsets": True, "enableAutomaticPunctuation": True},
        },
        "content": base64.b64encode(raw).decode("ascii"),
    }
    url = f"https://{region}-speech.googleapis.com/v2/projects/{project}/locations/{region}/recognizers/_:recognize"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "x-goog-user-project": project, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            resp = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        sys.exit(f"Cloud STT V2 HTTP {e.code}: {e.read().decode('utf-8', errors='ignore')[:600]}")

    segments = []
    for res in resp.get("results", []):
        alt = (res.get("alternatives") or [{}])[0]
        raw_words = alt.get("words") or []
        words = []
        for idx, w in enumerate(raw_words):
            st = parse_proto_dur(w.get("startOffset"))
            en = parse_proto_dur(w.get("endOffset"))
            if en <= st:
                nxt = parse_proto_dur(raw_words[idx + 1].get("startOffset")) if idx + 1 < len(raw_words) else min(dur, st + 0.22)
                en = max(st + 0.08, min(nxt, st + 0.35))
            words.append({"start": round(st, 3), "end": round(en, 3), "word": w.get("word", "")})
        if words:
            segments.append({
                "start": words[0]["start"],
                "end": words[-1]["end"],
                "text": alt.get("transcript", "").strip(),
                "words": words,
            })
    return {
        "language": language,
        "duration": segments[-1]["end"] if segments else round(dur, 3),
        "segments": segments,
    }


def align_script_to_whisper(script, sub_data):
    """Align ground-truth Simplified Chinese script clauses onto acoustic word timestamps (Cloud STT or Colab Whisper)."""
    clauses = split_clauses(script)
    if not clauses:
        return sub_data.get("segments", [])
    units = []
    for seg in sub_data.get("segments", []):
        words = seg.get("words") or []
        if words:
            for w in words:
                txt = re.sub(r"[\s\W_]+", "", str(w.get("word", "")), flags=re.U)
                n = max(1, len(txt))
                st, en = float(w["start"]), max(float(w["end"]), float(w["start"]) + 0.04)
                step = (en - st) / n
                for i in range(n):
                    units.append((st + i * step, st + (i + 1) * step))
        else:
            txt = re.sub(r"[\s\W_]+", "", str(seg.get("text", "")), flags=re.U)
            n = max(1, len(txt))
            st, en = float(seg["start"]), max(float(seg["end"]), float(seg["start"]) + 0.2)
            step = (en - st) / n
            for i in range(n):
                units.append((st + i * step, st + (i + 1) * step))
    if not units:
        return sub_data.get("segments", [])
    weights = [max(1, len(re.sub(r"\s+", "", c))) for c in clauses]
    total_w, n_u = sum(weights), len(units)
    aligned, cursor = [], 0
    for c, w in zip(clauses, weights):
        i0 = min(n_u - 1, int(round(cursor / total_w * n_u)))
        cursor += w
        i1 = min(n_u - 1, max(i0, int(round(cursor / total_w * n_u)) - 1))
        st = round(units[i0][0], 3)
        en = round(max(units[i1][1], st + 0.35), 3)
        aligned.append({"start": st, "end": en, "text": c})
    return aligned


def cloud_render_and_deliver(
    hf_dir,
    audio_path,
    drive_filename,
    width=1920,
    height=1080,
    fps=30,
    quality="high",
    four_k=False,
    parallel=MAX_PARALLEL,
    ledger_pipeline="",
    ledger_note="",
    download_to="",
):
    """
    Pure-cloud lossless pipeline (zero Mac video download / re-upload unless download_to is specified):
      1) check_project.py + dereference symlinks
      2) Cloud Run 5x HyperFrames render (:0928-cjk baked Noto Sans SC) -> GCS (audio uploaded to GCS in parallel)
      3) Cloud Run Job ultra-deliver (us-central1): in-datacenter FFmpeg mux -> Google Drive + Sheets ledger
      4) Return 200-byte Drive receipt (webViewLink, fileId, sizeBytes, renderCost)
    """
    st = get_cloudrun_state()
    project = st.get("projectId", DEFAULT_PROJECT)
    region = st.get("region", DEFAULT_REGION)
    bucket = st.get("bucketName", DEFAULT_BUCKET)

    check_py = os.path.expanduser("~/.agents/skills/hf-cloud-render/scripts/check_project.py")
    if os.path.exists(check_py):
        subprocess.run(["python3", check_py, hf_dir], check=True)

    slug = re.sub(r"[^a-z0-9-]+", "-", os.path.splitext(drive_filename)[0].lower()).strip("-") or "render"
    rid = f"{slug}-{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}"
    audio_gcs = f"gs://{bucket}/renders/{rid}/audio.wav" if audio_path else ""
    result_gcs = f"gs://{bucket}/renders/{rid}/deliver-receipt.json"

    with tempfile.TemporaryDirectory(prefix="hf-stage-") as td:
        stage = os.path.join(td, "project")
        subprocess.run(
            ["rsync", "-aL", "--exclude", "node_modules", "--exclude", ".git", "--exclude", ".hyperframes",
             hf_dir.rstrip("/") + "/", stage + "/"],
            check=True,
        )
        cmd = [
            "npx", "-y", "-p", f"hyperframes@{HF_VERSION}", "-p", f"@hyperframes/gcp-cloud-run@{HF_VERSION}",
            "hyperframes", "cloudrun", "render", stage,
            "--width", str(width), "--height", str(height), "--fps", str(fps), "--quality", quality,
            "--max-parallel-chunks", str(parallel), "--render-id", rid, "--wait", "--json",
        ]
        if four_k:
            cmd += ["--output-resolution", "4k"]

        # Upload small audio WAV to GCS in parallel while Cloud Run 5x renders video
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f_aud = pool.submit(subprocess.run, ["gcloud", "storage", "cp", audio_path, audio_gcs, "--quiet"], check=True) if audio_path else None
            r_ren = subprocess.run(cmd, capture_output=True, text=True)
            if f_aud:
                f_aud.result()

        if r_ren.returncode != 0:
            sys.exit(f"Cloud Run render failed ({r_ren.returncode}):\n{r_ren.stdout[-1200:]}\n{r_ren.stderr[-800:]}")
        ren_data = json.loads(r_ren.stdout)
        if ren_data.get("status") != "succeeded":
            sys.exit(f"Cloud Run render status={ren_data.get('status')}: {json.dumps(ren_data.get('errors'), ensure_ascii=False)[:1000]}")

    cost = (ren_data.get("costs") or {}).get("displayCost", "n/a")
    video_gcs = (ren_data.get("outputFile") or {}).get("gcsUri") or f"gs://{bucket}/renders/{rid}/output.mp4"
    print(f"Cloud Run render succeeded: {ren_data.get('framesRendered')} frames, {cost}, {video_gcs}")

    # Trigger in-datacenter ultra-deliver Job (GCS -> FFmpeg mux -> Google Drive + Sheets)
    env_pairs = [
        f"VIDEO_GCS_URI={video_gcs}",
        f"DRIVE_FILENAME={drive_filename}",
        f"DRIVE_FOLDER_ID={DRIVE_RENDERS_FOLDER_ID}",
        f"RESULT_GCS_URI={result_gcs}",
    ]
    if audio_gcs:
        env_pairs.append(f"AUDIO_GCS_URI={audio_gcs}")
    if ledger_pipeline:
        env_pairs.append(f"LEDGER_PIPELINE={ledger_pipeline}")
        env_pairs.append(f"LEDGER_NOTE={ledger_note}")

    env_arg = "^@^" + "@".join(env_pairs)
    subprocess.run([
        "gcloud", "run", "jobs", "execute", "ultra-deliver",
        f"--region={region}", f"--project={project}",
        f"--update-env-vars={env_arg}",
        "--wait", "--quiet",
    ], check=True)

    receipt_raw = subprocess.check_output(["gcloud", "storage", "cat", result_gcs], text=True)
    receipt = json.loads(receipt_raw)
    receipt["renderCost"] = cost
    receipt["framesRendered"] = ren_data.get("framesRendered")
    print(f"Cloud-delivered to Drive (zero Mac download): {receipt['drivePath']} | {receipt['webViewLink']}")

    if download_to:
        out_abs = os.path.abspath(download_to)
        os.makedirs(os.path.dirname(out_abs), exist_ok=True)
        subprocess.run(["rclone", "copyto", receipt["drivePath"], out_abs], check=True)
        receipt["localPath"] = out_abs
        print(f"Downloaded optional local copy -> {out_abs}")

    return receipt
