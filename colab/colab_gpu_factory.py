#!/usr/bin/env python3
"""Unattended Colab A100/L4 GPU Factory Orchestrator for Inspiration Box (#17-#36).

Wave 4 Hardening:
  - Pre-flight concurrency slot check (`colab usage`) with jittered backoff before launching.
  - Bounded retries with jittered backoff + bidirectional GPU fallback on transient 412/503/124 errors.
  - Per-attempt sanitized diagnostics (`attempts`, `stderr_tail`) recorded atomically in colab_gpu_ledger.json.
  - Deduplicated outputs list, Drive model cache paths (`gdrive:ai-workspace/models/`), QLoRA v2 & LoRA v2 ready.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import json
import os
import random
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

TZ = dt.timezone(dt.timedelta(hours=8))
SCRIPT_DIR = Path(__file__).resolve().parent
KIT_DIR = Path(os.environ.get("ULTRA_KIT_HOME", str(SCRIPT_DIR))).expanduser()
sys.path.insert(0, str(SCRIPT_DIR))

import surprise_loop  # noqa: E402

ULTRA1_ADC = Path(
    os.environ.get(
        "ULTRA1_ADC_PATH",
        str(Path.home() / ".config" / "gcloud-ultra1" / "application_default_credentials.json"),
    )
).expanduser()
LEDGER_PATH = KIT_DIR / "colab_gpu_ledger.json"
LEDGER_LOCK_PATH = KIT_DIR / ".gpu_ledger.lock"
PUBLISH_SCRIPT = SCRIPT_DIR / "publish_box.py"
VAULT_BOX = surprise_loop.VAULT_ROOT / "00-每日惊喜盒"
LORA_WEIGHT_PATH = KIT_DIR / "models" / "box-daylight-editorial-lora.safetensors"
LORA_V2_WEIGHT_PATH = KIT_DIR / "models" / "box-daylight-editorial-lora-v2.safetensors"
QLORA_V2_ADAPTER_DIR = KIT_DIR / "models" / "creator-editor-qwen14b-qlora-v2"
DRIVE_MODELS_ROOT = "gdrive:ai-workspace/models/"
EVAL_CHART_DIR = VAULT_BOX / "图卡"
PROBE_JSON_PATH = KIT_DIR / "colab_oss_eval_results" / "probe_results.json"

DEFAULT_TIMEOUTS = {
    "oss_llm_quant": 2700,
    "oss_rag_rerank": 1200,
    "oss_visuals": 1000,
    "whisper_clip": 1400,
    "obsidian_starmap": 1000,
    "oss_video": 1800,
    "shorts_render": 1800,
    "vlm_judge": 1500,
    "i2v_cover": 1800,
    "oss_tts": 900,
    "weekly_evolve": 1200,
    "qlora_v2_review": 1800,
    "multimodal_vault": 1800,
    "external_ingest": 1500,
    "anthology_build": 300,
}

KIND_ALIASES = {
    "llm_eval": "oss_llm_quant",
    "oss_llm_quant": "oss_llm_quant",
    "rag_eval": "oss_rag_rerank",
    "oss_rag_rerank": "oss_rag_rerank",
    "oss_visual": "oss_visuals",
    "oss_visuals": "oss_visuals",
    "podcast_clips": "whisper_clip",
    "whisper_clip": "whisper_clip",
    "starmap_refresh": "obsidian_starmap",
    "obsidian_starmap": "obsidian_starmap",
    "oss_video": "oss_video",
    "shorts_render": "shorts_render",
    "vlm_judge": "vlm_judge",
    "i2v_cover": "i2v_cover",
    "oss_tts": "oss_tts",
    "weekly_evolve": "weekly_evolve",
    "qlora_v2": "qlora_v2_review",
    "qlora_v2_review": "qlora_v2_review",
    "multimodal_vault": "multimodal_vault",
    "external_ingest": "external_ingest",
    "anthology_build": "anthology_build",
}


@contextlib.contextmanager
def ledger_lock():
    LEDGER_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER_LOCK_PATH.open("a+") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def _colab_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GOOGLE_APPLICATION_CREDENTIALS"] = str(ULTRA1_ADC)
    env.setdefault("COLAB_CLI_REQUEST_TIMEOUT", "60")
    env.setdefault("COLAB_CLI_ASSIGN_RETRIES", "0")
    env.setdefault("COLAB_CLI_RETRY_BACKOFF", "5")
    return env


def _dedupe_keep_order(items: list[str]) -> list[str]:
    return list(dict.fromkeys(x for x in items if x))


def _sanitize_diag(text: str, limit: int = 360) -> str:
    clean = re.sub(r"/(?:Users|home)/[^\s\"'<>|]+", "[local]", str(text or ""))
    clean = re.sub(r"(?:AIza|ya29|sk-|ghp_)[A-Za-z0-9._-]{8,}", "[redacted]", clean)
    lines = [ln.strip() for ln in clean.splitlines() if ln.strip()]
    tail = " | ".join(lines[-5:]) if lines else ""
    return tail[-limit:]


def classify_error(rc: int, log_tail: str) -> tuple[str, bool, str]:
    """Classify subprocess failure for retry/fallback decisions and concise ledger diagnostics."""
    diag = _sanitize_diag(log_tail)
    low = (log_tail or "").lower()
    if rc == 0:
        return "ok", False, ""
    if rc == 124 or "timeout after" in low or "timed out" in low:
        return "timeout_124", True, diag
    if "412" in low or "precondition" in low or "toomanyassignments" in low or "too many" in low or "quota" in low:
        return "colab_412_slot_or_quota", True, diag
    if any(k in low for k in ("failed to refresh token", "no valid default credentials", "invalid_grant", "401 unauthorized")):
        return "colab_auth_error", False, diag
    if any(k in low for k in ("503", "502", "504", "service unavailable", "connection reset", "broken pipe", "eof", "assign", "temporarily unavailable")):
        return "colab_503_transient", True, diag
    if "cuda out of memory" in low or "outofmemoryerror" in low:
        return "cuda_oom", False, diag
    if "not found" in low or "no such file" in low:
        return "missing_input", False, diag
    # Generic rc=1 during Colab startup (e.g. R21/R23 overnight) is usually transient VM alloc/kernel drop.
    return f"rc_{rc}_transient", True, diag


def _run_colab_cmd(args: list[str], timeout: int = 45) -> tuple[int, str, str]:
    cfg = Path(tempfile.gettempdir()) / f"colab-factory-{os.getpid()}-{uuid.uuid4().hex[:8]}.json"
    cmd = ["colab", "--auth=adc", "--config", str(cfg)] + args
    try:
        res = subprocess.run(cmd, env=_colab_env(), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        return res.returncode, (res.stdout or "").strip(), (res.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout}s"
    except Exception as exc:
        return 1, "", str(exc)
    finally:
        for p in (cfg, Path(str(cfg) + ".lock")):
            with contextlib.suppress(OSError):
                p.unlink(missing_ok=True)


def query_colab_usage() -> dict[str, Any]:
    rc, out, err = _run_colab_cmd(["usage"], timeout=40)
    raw = out if rc == 0 else f"{out}\n{err}".strip()

    def _num(pat: str, conv):
        m = re.search(pat, raw)
        return conv(m.group(1)) if m else None

    return {
        "ok": rc == 0,
        "balance_cu": _num(r"Current balance:\s*([0-9.]+)", float),
        "usage_rate_per_hr": _num(r"Usage rate:\s*([0-9.]+)/hr", float),
        "active_assignments": _num(r"Active assignments:\s*(\d+)", int),
        "raw": raw,
    }


def query_colab_sessions() -> list[dict[str, str]]:
    rc, out, err = _run_colab_cmd(["sessions"], timeout=40)
    text = out if rc == 0 else f"{out}\n{err}"
    sessions: list[dict[str, str]] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or "No active sessions" in s:
            continue
        m = re.match(r"^\[([^\]]+)\]\s+(\S+)(?:\s*\|\s*(.*))?$", s)
        if m:
            name, endpoint, detail = m.group(1).strip(), m.group(2).strip(), (m.group(3) or "").strip()
            hw_m = re.search(r"Hardware:\s*([^|]+)", detail)
            sessions.append({
                "session": name,
                "endpoint": endpoint,
                "hardware": hw_m.group(1).strip() if hw_m else "",
                "detail": detail,
            })
    return sessions


def occupied_gpus_from_sessions(sessions: list[dict[str, str]]) -> set[str]:
    """Return uppercase GPU/TPU model names currently occupied on this account (same model -> Colab 412)."""
    occupied: set[str] = set()
    for s in sessions:
        hw = (s.get("hardware") or "").strip().upper()
        if hw and hw != "CPU":
            occupied.add(hw)
    return occupied


def _wait_for_slot(max_active: int = 2, max_wait_sec: int = 180, wanted_gpu: str = "") -> tuple[dict[str, Any], int]:
    """Wait with jittered backoff when active Colab slots are saturated OR the exact same GPU model is already occupied (Colab 412)."""
    waited = 0
    want = (wanted_gpu or "").strip().upper()
    usage = query_colab_usage()
    while waited < max_wait_sec:
        active = usage.get("active_assignments")
        saturated = bool(usage.get("ok") and isinstance(active, int) and active >= max_active)
        same_gpu_busy = False
        if not saturated and want and want != "CPU" and isinstance(active, int) and active > 0:
            same_gpu_busy = want in occupied_gpus_from_sessions(query_colab_sessions())
        if not saturated and not same_gpu_busy:
            break
        step = min(max_wait_sec - waited, int(random.uniform(18, 32)))
        time.sleep(step)
        waited += step
        usage = query_colab_usage()
    return usage, waited


def _help_has_flag(script: Path, subcmd: str, flag: str) -> bool:
    if not script.is_file():
        return False
    try:
        res = subprocess.run([sys.executable, str(script), subcmd, "--help"], capture_output=True, text=True, timeout=15)
        return res.returncode == 0 and flag in (res.stdout + res.stderr)
    except Exception:
        return False


def _find_podcast_for_run(run_num: int) -> Path | None:
    audio_dir = VAULT_BOX / "音频"
    if not audio_dir.is_dir():
        return None
    tag = f"r{run_num:02d}"
    cands = []
    for p in sorted(audio_dir.iterdir()):
        if not p.is_file() or p.suffix.lower() != ".mp3":
            continue
        low = p.name.lower()
        if tag not in low:
            continue
        if any(tok in low for tok in ("-clip-", "_clip_", "clip-", "切片", "高光")):
            continue
        cands.append(p)
    return max(cands, key=lambda x: x.stat().st_size) if cands else None


def _swap_gpu_flag(chain: list[list[str]], new_gpu: str) -> list[list[str]]:
    out: list[list[str]] = []
    for cmd in chain:
        c = list(cmd)
        for i, tok in enumerate(c):
            if tok == "--gpu" and i + 1 < len(c):
                c[i + 1] = new_gpu
        out.append(c)
    return out


def _detect_video_command(run_num: int, gpu: str) -> tuple[Path, list[str], list[str]]:
    tag = f"R{run_num:02d}"
    out_dir = KIT_DIR / "colab_oss_media_out" / "videos"
    vid_script = SCRIPT_DIR / "colab_oss_video.py"
    media_script = SCRIPT_DIR / "colab_oss_media.py"
    if vid_script.is_file():
        if _help_has_flag(vid_script, "gen-video", "--gpu"):
            cmd = [
                sys.executable, str(vid_script), "gen-video",
                "--gpu", gpu, "--model", "wan2.1-1.3b", "--count", "2",
                "--width", "832", "--height", "480", "--num-frames", "65", "--fps", "16",
                "--prefix", f"{tag}-oss-video",
                "--out-dir", str(out_dir),
                "--drive-dest", "gdrive:ai-workspace/colab-oss-lab/videos/",
            ]
        else:
            cmd = [sys.executable, str(vid_script), "--gpu", gpu]
        return vid_script, cmd, [str(out_dir), "gdrive:ai-workspace/colab-oss-lab/videos/"]
    if _help_has_flag(media_script, "gen-video", "--gpu"):
        cmd = [
            sys.executable, str(media_script), "gen-video",
            "--gpu", gpu, "--prefix", f"{tag}-oss-video", "--out-dir", str(out_dir),
        ]
        return media_script, cmd, [str(out_dir), "gdrive:ai-workspace/colab-oss-lab/videos/"]
    cmd = [
        sys.executable, str(media_script), "gen-visuals",
        "--gpu", "L4", "--model", "realvis-xl", "--count", "4",
        "--width", "1024", "--height", "1024",
        "--prefix", f"{tag}-oss-visual",
        "--obsidian-dir", str(EVAL_CHART_DIR),
        "--drive-dest", "gdrive:ai-workspace/colab-oss-lab/visuals/",
    ]
    return media_script, cmd, [str(EVAL_CHART_DIR), "gdrive:ai-workspace/colab-oss-lab/visuals/"]


def build_exec_plan(run_num: int, kind: str, gpu_override: str = "") -> dict[str, Any]:
    """Build primary (and fallback) argv sequences for a run and GPU workload kind."""
    tag = f"R{run_num:02d}"
    norm_kind = KIND_ALIASES.get(kind, kind)
    env_extra: dict[str, str] = {}

    if norm_kind == "oss_llm_quant":
        gpu = (gpu_override or "A100").upper()
        env_extra["COLAB_CLI_REQUEST_TIMEOUT"] = "75"
        script = SCRIPT_DIR / "colab_oss_lab.py"
        primary_cmds = [
            [
                sys.executable, str(script), "llm-quant-bench",
                "--gpu", gpu,
                "--models", "Qwen/Qwen2.5-14B-Instruct,deepseek-ai/DeepSeek-R1-Distill-Qwen-7B",
                "--also-rag",
            ],
            [sys.executable, str(script), "render-report", "--archive"],
        ]
        fallback_cmds = [
            [
                sys.executable, str(script), "llm-quant-bench",
                "--gpu", "L4",
                "--models", "Qwen/Qwen2.5-7B-Instruct",
                "--also-rag",
            ],
            [sys.executable, str(script), "render-report", "--archive"],
        ] if gpu == "A100" else []
        outputs = [
            str(KIT_DIR / "colab_oss_eval_results" / "llm_quant_results.json"),
            str(EVAL_CHART_DIR / f"{tag}-GPU量化评测.png"),
            "gdrive:ai-workspace/colab-oss-lab/eval/",
        ]
        return {
            "kind": norm_kind, "category": "oss_llm_eval", "gpu": gpu,
            "fallback_gpu": "L4" if fallback_cmds else "",
            "uses_colab": True, "script": str(script),
            "commands": primary_cmds, "fallback_commands": fallback_cmds,
            "env_extra": env_extra, "outputs": outputs,
            "mirror_charts": [
                (EVAL_CHART_DIR / "colab-oss-eval-llm-quant.png", EVAL_CHART_DIR / f"{tag}-GPU量化评测.png"),
                (EVAL_CHART_DIR / "colab-oss-eval-rag-rerank.png", EVAL_CHART_DIR / f"{tag}-GPU重排评测.png"),
            ],
        }

    if norm_kind == "oss_rag_rerank":
        gpu = (gpu_override or "L4").upper()
        script = SCRIPT_DIR / "colab_oss_lab.py"
        primary_cmds = [
            [
                sys.executable, str(script), "rag-rerank-bench",
                "--gpu", gpu,
                "--embed-model", "BAAI/bge-m3",
                "--rerank-model", "BAAI/bge-reranker-v2-m3",
            ],
            [sys.executable, str(script), "render-report", "--archive"],
        ]
        fb_gpu = "A100" if gpu == "L4" else "L4"
        return {
            "kind": norm_kind, "category": "oss_llm_eval", "gpu": gpu,
            "fallback_gpu": fb_gpu, "uses_colab": True, "script": str(script),
            "commands": primary_cmds, "fallback_commands": _swap_gpu_flag(primary_cmds, fb_gpu),
            "env_extra": env_extra,
            "outputs": [
                str(KIT_DIR / "colab_oss_eval_results" / "rag_rerank_results.json"),
                str(EVAL_CHART_DIR / f"{tag}-GPU重排评测.png"),
                "gdrive:ai-workspace/colab-oss-lab/eval/",
            ],
            "mirror_charts": [
                (EVAL_CHART_DIR / "colab-oss-eval-rag-rerank.png", EVAL_CHART_DIR / f"{tag}-GPU重排评测.png"),
            ],
        }

    if norm_kind == "oss_visuals":
        gpu = (gpu_override or "L4").upper()
        script = SCRIPT_DIR / "colab_oss_media.py"
        cmd = [
            sys.executable, str(script), "gen-visuals",
            "--gpu", gpu, "--model", "realvis-xl",
            "--count", "4", "--width", "1024", "--height", "1024",
            "--prefix", f"{tag}-oss-visual",
            "--obsidian-dir", str(EVAL_CHART_DIR),
            "--drive-dest", "gdrive:ai-workspace/colab-oss-lab/visuals/",
        ]
        active_lora = LORA_V2_WEIGHT_PATH if LORA_V2_WEIGHT_PATH.is_file() else LORA_WEIGHT_PATH
        if active_lora.is_file() and _help_has_flag(script, "gen-visuals", "--lora"):
            cmd.extend(["--lora", str(active_lora), "--lora-scale", "0.9"])
        fb_gpu = "A100" if gpu == "L4" else "L4"
        return {
            "kind": norm_kind, "category": "oss_visuals", "gpu": gpu,
            "fallback_gpu": fb_gpu, "uses_colab": True, "script": str(script),
            "commands": [cmd], "fallback_commands": _swap_gpu_flag([cmd], fb_gpu),
            "env_extra": env_extra,
            "outputs": [str(EVAL_CHART_DIR / f"{tag}-oss-visual-*.png"), "gdrive:ai-workspace/colab-oss-lab/visuals/"],
            "mirror_charts": [],
        }

    if norm_kind == "whisper_clip":
        gpu = (gpu_override or "L4").upper()
        script = SCRIPT_DIR / "colab_oss_media.py"
        podcast = _find_podcast_for_run(run_num)
        audio_arg = str(podcast) if podcast else str(VAULT_BOX / "音频" / f"{tag}-<短主题>-播客.mp3")
        cmd = [
            sys.executable, str(script), "transcribe-clip",
            "--audio", audio_arg, "--gpu", gpu, "--model", "large-v3",
            "--compute-type", "float16", "--language", "zh",
            "--clips", "3", "--clip-min", "24", "--clip-max", "36", "--target-sec", "30",
            "--prefix", tag, "--out-dir", str(VAULT_BOX / "音频"),
            "--drive-dest", "gdrive:ai-workspace/colab-oss-lab/audio-clips/",
        ]
        fb_gpu = "A100" if gpu == "L4" else "L4"
        return {
            "kind": norm_kind, "category": "whisper_clip", "gpu": gpu,
            "fallback_gpu": fb_gpu, "uses_colab": True, "script": str(script),
            "commands": [cmd], "fallback_commands": _swap_gpu_flag([cmd], fb_gpu),
            "env_extra": env_extra, "audio_resolved": bool(podcast),
            "outputs": [str(VAULT_BOX / "音频" / f"{tag}-clip-01..03.mp3"), "gdrive:ai-workspace/colab-oss-lab/audio-clips/"],
            "mirror_charts": [],
        }

    if norm_kind == "obsidian_starmap":
        gpu = (gpu_override or "L4").upper()
        fb_gpu = "A100" if gpu == "L4" else "L4"
        mm_script = SCRIPT_DIR / "colab_multimodal_vault.py"
        if mm_script.is_file():
            cmd = [sys.executable, str(mm_script), "run", "--gpu", gpu, "--fallback-gpu", fb_gpu, "--deploy", "--archive"]
            fb_cmd = [sys.executable, str(mm_script), "run", "--gpu", fb_gpu, "--fallback-gpu", gpu, "--deploy", "--archive"]
            return {
                "kind": norm_kind, "category": "obsidian_starmap", "gpu": gpu,
                "fallback_gpu": fb_gpu, "uses_colab": True, "script": str(mm_script),
                "commands": [cmd], "fallback_commands": [fb_cmd],
                "env_extra": env_extra,
                "outputs": [
                    str(VAULT_BOX / "00-全库GPU语义星图与跨界连接.md"),
                    str(VAULT_BOX / "原型" / "00-全库GPU语义星图.html"),
                    str(KIT_DIR / "colab_vlm_out" / "multimodal_vault_index.json"),
                    "gdrive:ai-workspace/colab-oss-lab/starmap/",
                ],
                "mirror_charts": [],
            }
        script = SCRIPT_DIR / "colab_obsidian_starmap.py"
        cmd = [sys.executable, str(script), "run", "--gpu", gpu, "--incremental", "--deploy", "--archive"]
        return {
            "kind": norm_kind, "category": "obsidian_starmap", "gpu": gpu,
            "fallback_gpu": fb_gpu, "uses_colab": True, "script": str(script),
            "commands": [cmd], "fallback_commands": _swap_gpu_flag([cmd], fb_gpu),
            "env_extra": env_extra,
            "outputs": [
                str(VAULT_BOX / "00-全库GPU语义星图与跨界连接.md"),
                str(VAULT_BOX / "原型" / "00-全库GPU语义星图.html"),
                "gdrive:ai-workspace/colab-oss-lab/starmap/",
            ],
            "mirror_charts": [],
        }

    if norm_kind == "oss_video":
        gpu = (gpu_override or "A100").upper()
        env_extra["COLAB_CLI_REQUEST_TIMEOUT"] = "75"
        script, cmd, outputs = _detect_video_command(run_num, gpu)
        fallback_cmds: list[list[str]] = []
        if gpu == "A100":
            _, fb_cmd, _ = _detect_video_command(run_num, "L4")
            if fb_cmd != cmd:
                fallback_cmds = [fb_cmd]
        return {
            "kind": norm_kind, "category": "oss_video", "gpu": gpu,
            "fallback_gpu": "L4" if fallback_cmds else "", "uses_colab": True,
            "script": str(script), "commands": [cmd], "fallback_commands": fallback_cmds,
            "env_extra": env_extra, "outputs": outputs, "mirror_charts": [],
        }

    if norm_kind == "shorts_render":
        script = SCRIPT_DIR / "colab_shorts_factory.py"
        cmd = [sys.executable, str(script), "render", "--run", str(run_num), "--skip-existing"]
        return {
            "kind": norm_kind, "category": "shorts_render", "gpu": "CloudRun5x",
            "fallback_gpu": "", "uses_colab": False, "script": str(script),
            "commands": [cmd], "fallback_commands": [],
            "env_extra": env_extra,
            "outputs": [str(KIT_DIR / "colab_oss_media_out" / "shorts" / f"{tag}-short-01.mp4"), "gdrive:ai-workspace/colab-oss-lab/shorts/"],
            "mirror_charts": [],
        }

    if norm_kind == "vlm_judge":
        gpu = (gpu_override or "L4").upper()
        script = SCRIPT_DIR / "colab_vlm_judge.py"
        cmd = [sys.executable, str(script), "judge-images", "--gpu", gpu, "--archive"]
        fb_gpu = "A100" if gpu == "L4" else "L4"
        return {
            "kind": norm_kind, "category": "vlm_judge", "gpu": gpu,
            "fallback_gpu": fb_gpu, "uses_colab": True, "script": str(script),
            "commands": [cmd], "fallback_commands": _swap_gpu_flag([cmd], fb_gpu),
            "env_extra": env_extra,
            "outputs": [str(KIT_DIR / "colab_vlm_out" / "vlm_judge_scores.json"), "gdrive:ai-workspace/colab-oss-lab/vlm/"],
            "mirror_charts": [],
        }

    if norm_kind == "i2v_cover":
        gpu = (gpu_override or "A100").upper()
        env_extra["COLAB_CLI_REQUEST_TIMEOUT"] = "75"
        script = SCRIPT_DIR / "colab_oss_i2v.py"
        cmd = [sys.executable, str(script), "gen-i2v", "--gpu", gpu, "--model", "cogvideox-5b-i2v", "--prefix", f"{tag}-i2v"]
        fb_cmd = [sys.executable, str(script), "gen-i2v", "--gpu", "L4", "--model", "cogvideox-5b-i2v", "--prefix", f"{tag}-i2v"] if gpu == "A100" else []
        return {
            "kind": norm_kind, "category": "i2v_cover", "gpu": gpu,
            "fallback_gpu": "L4" if fb_cmd else "", "uses_colab": True, "script": str(script),
            "commands": [cmd], "fallback_commands": [fb_cmd] if fb_cmd else [],
            "env_extra": env_extra,
            "outputs": [str(KIT_DIR / "colab_oss_media_out" / "i2v"), "gdrive:ai-workspace/colab-oss-lab/i2v/"],
            "mirror_charts": [],
        }

    if norm_kind == "oss_tts":
        gpu = (gpu_override or "L4").upper()
        script = SCRIPT_DIR / "colab_oss_tts.py"
        cmd = [sys.executable, str(script), "clone", "--gpu", gpu, "--prefix", f"{tag}-tts"]
        fb_gpu = "A100" if gpu == "L4" else "L4"
        return {
            "kind": norm_kind, "category": "oss_tts", "gpu": gpu,
            "fallback_gpu": fb_gpu, "uses_colab": True, "script": str(script),
            "commands": [cmd], "fallback_commands": _swap_gpu_flag([cmd], fb_gpu),
            "env_extra": env_extra,
            "outputs": [str(KIT_DIR / "colab_oss_media_out" / "tts"), "gdrive:ai-workspace/colab-oss-lab/oss-tts/"],
            "mirror_charts": [],
        }

    if norm_kind == "weekly_evolve":
        script = SCRIPT_DIR / "weekly_evolution_engine.py"
        cmd = [sys.executable, str(script), "run", "--refresh-gpu"]
        return {
            "kind": norm_kind, "category": "weekly_evolve", "gpu": "L4",
            "fallback_gpu": "", "uses_colab": True, "script": str(script),
            "commands": [cmd], "fallback_commands": [],
            "env_extra": env_extra,
            "outputs": [str(VAULT_BOX / "00-每周知识库体检与进化清单.md"), str(KIT_DIR / "weekly_evolution_latest.json")],
            "mirror_charts": [],
        }

    if norm_kind == "qlora_v2_review":
        gpu = (gpu_override or "A100").upper()
        script = SCRIPT_DIR / "colab_qlora_v2.py"
        cmd = [sys.executable, str(script), "run-pipeline", "--gpu", gpu]
        return {
            "kind": norm_kind, "category": "qlora_v2", "gpu": gpu,
            "fallback_gpu": "L4" if gpu == "A100" else "", "uses_colab": True, "script": str(script),
            "commands": [cmd, [sys.executable, str(script), "render", "--archive"]],
            "fallback_commands": _swap_gpu_flag([cmd], "L4") + [[sys.executable, str(script), "render", "--archive"]] if gpu == "A100" else [],
            "env_extra": env_extra,
            "outputs": [str(KIT_DIR / "colab_oss_eval_results" / "qlora_v2_eval.json"), DRIVE_MODELS_ROOT],
            "mirror_charts": [],
        }

    if norm_kind == "multimodal_vault":
        gpu = (gpu_override or "A100").upper()
        script = SCRIPT_DIR / "colab_multimodal_vault.py"
        cmd = [sys.executable, str(script), "run", "--gpu", gpu, "--fallback-gpu", "L4", "--deploy", "--archive"]
        return {
            "kind": norm_kind, "category": "multimodal_vault", "gpu": gpu,
            "fallback_gpu": "L4" if gpu == "A100" else "A100", "uses_colab": True, "script": str(script),
            "commands": [cmd], "fallback_commands": _swap_gpu_flag([cmd], "L4" if gpu == "A100" else "A100"),
            "env_extra": env_extra,
            "outputs": [str(KIT_DIR / "colab_vlm_out" / "multimodal_vault_index.json")],
            "mirror_charts": [],
        }

    if norm_kind == "external_ingest":
        gpu = (gpu_override or "L4").upper()
        script = SCRIPT_DIR / "colab_external_ingest.py"
        cmd = [sys.executable, str(script), "--gpu", gpu, "--sync-models"]
        return {
            "kind": norm_kind, "category": "external_ingest", "gpu": gpu,
            "fallback_gpu": "A100" if gpu == "L4" else "L4", "uses_colab": True, "script": str(script),
            "commands": [cmd], "fallback_commands": _swap_gpu_flag([cmd], "A100" if gpu == "L4" else "L4"),
            "env_extra": env_extra,
            "outputs": [str(KIT_DIR / "colab_external_ingest_out" / "external_ingest_index.json")],
            "mirror_charts": [],
        }

    if norm_kind == "anthology_build":
        script = SCRIPT_DIR / "compile_box_anthology.py"
        cmd = [sys.executable, str(script), "build", "--archive"]
        return {
            "kind": norm_kind, "category": "anthology", "gpu": "CPU",
            "fallback_gpu": "", "uses_colab": False, "script": str(script),
            "commands": [cmd], "fallback_commands": [],
            "env_extra": env_extra,
            "outputs": [str(KIT_DIR / "box_anthology.json"), "gdrive:ai-workspace/colab-oss-lab/anthology/"],
            "mirror_charts": [],
        }

    raise ValueError(f"Unsupported GPU workload kind: {kind}")


def _run_subprocess_guarded(cmd: list[str], env: dict[str, str], timeout: int) -> tuple[int, str]:
    proc = subprocess.Popen(
        cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, start_new_session=True,
    )
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, (out or "")[-4000:]
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            out, _ = proc.communicate(timeout=6)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
            out, _ = proc.communicate()
        return 124, f"TIMEOUT after {timeout}s\n{(out or '')[-3000:]}"


def _cleanup_leaked_sessions(before: list[dict[str, str]]) -> dict[str, Any]:
    before_eps = {s["endpoint"] for s in before}
    after = query_colab_sessions()
    leaked = [s for s in after if s["endpoint"] not in before_eps]
    stopped: list[str] = []
    if not leaked:
        return {"leaked": 0, "stopped": []}
    fuse_bin = Path.home() / ".local" / "bin" / "colab-fuse"
    for s in leaked:
        if s["session"] and s["session"] != "?":
            rc, _, _ = _run_colab_cmd(["stop", "-s", s["session"]], timeout=45)
            if rc == 0:
                stopped.append(s["session"])
                continue
        if fuse_bin.is_file() and s.get("endpoint"):
            r = subprocess.run([str(fuse_bin), "unassign-endpoint", s["endpoint"]], capture_output=True, text=True, timeout=45)
            if r.returncode == 0:
                stopped.append(f"fuse:{s['endpoint']}")
    if not before_eps and len(stopped) < len(leaked):
        rc, _, _ = _run_colab_cmd(["stop", "--all"], timeout=45)
        if rc == 0:
            stopped.append("--all")
    return {"leaked": len(leaked), "stopped": stopped}


def load_ledger() -> dict[str, Any]:
    initial_cu = 1930.30
    if PROBE_JSON_PATH.is_file():
        with contextlib.suppress(Exception):
            p = json.loads(PROBE_JSON_PATH.read_text(encoding="utf-8"))
            val = (p.get("initial_usage") or {}).get("balance_cu")
            if isinstance(val, (int, float)):
                initial_cu = float(val)
    base = {
        "schema_version": 2,
        "initial_cu": initial_cu,
        "updated_at": "",
        "last_usage": {},
        "runs": [],
    }
    if LEDGER_PATH.is_file():
        with contextlib.suppress(Exception):
            loaded = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                base.update(loaded)
    return base


def append_ledger(entry: dict[str, Any] | None = None, usage_snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    with ledger_lock():
        data = load_ledger()
        data["updated_at"] = dt.datetime.now(TZ).isoformat(timespec="seconds")
        if usage_snapshot:
            data["last_usage"] = {
                "balance_cu": usage_snapshot.get("balance_cu"),
                "usage_rate_per_hr": usage_snapshot.get("usage_rate_per_hr"),
                "active_assignments": usage_snapshot.get("active_assignments"),
                "checked_at": data["updated_at"],
            }
        if entry:
            data.setdefault("runs", []).append(entry)
        tmp = LEDGER_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, LEDGER_PATH)
        return data


def _resolve_auto_run() -> int:
    state = surprise_loop.load_state()
    return len(state.get("runs", [])) + 1


def cmd_run(args: argparse.Namespace) -> int:
    run_num = _resolve_auto_run() if args.auto else args.run
    if not run_num or run_num < 1:
        sys.stderr.write("Error: specify --run <N> or --auto\n")
        return 2

    gw = surprise_loop.build_gpu_workload(run_num)
    kind = args.kind or (gw["kind"] if gw else "")
    if not kind:
        print(json.dumps({"run_number": run_num, "status": "skipped", "reason": "No GPU workload scheduled for this run"}, ensure_ascii=False, indent=2))
        return 0

    plan = build_exec_plan(run_num, kind, gpu_override=args.gpu or "")
    timeout = args.timeout or DEFAULT_TIMEOUTS.get(plan["kind"], 1500)

    if args.dry_run:
        print(json.dumps({
            "dry_run": True,
            "run_number": run_num,
            "kind": plan["kind"],
            "category": plan["category"],
            "gpu": plan["gpu"],
            "fallback_gpu": plan["fallback_gpu"],
            "timeout_sec": timeout,
            "max_retries": args.max_retries,
            "max_active": args.max_active,
            "commands": [" ".join(shlex.quote(x) for x in c) for c in plan["commands"]],
            "fallback_commands": [" ".join(shlex.quote(x) for x in c) for c in plan["fallback_commands"]],
            "outputs": _dedupe_keep_order(plan["outputs"]),
            "publish_after": bool(args.publish),
        }, ensure_ascii=False, indent=2))
        return 0

    if plan["kind"] == "whisper_clip" and not plan.get("audio_resolved"):
        sys.stderr.write(f"Error: R{run_num:02d} primary podcast MP3 not found in {VAULT_BOX / '音频'}\n")
        return 1

    env = _colab_env()
    env.update(plan.get("env_extra") or {})
    slot_waited_sec = 0
    if plan.get("uses_colab", True) and not args.no_wait_slot:
        usage_before, slot_waited_sec = _wait_for_slot(max_active=args.max_active, max_wait_sec=180, wanted_gpu=plan["gpu"])
    else:
        usage_before = query_colab_usage()
    sessions_before = query_colab_sessions()
    occupied_before = occupied_gpus_from_sessions(sessions_before)
    t0 = time.monotonic()

    def _exec_chain(chain: list[list[str]]) -> tuple[bool, int, str, float]:
        logs: list[str] = []
        ts = time.monotonic()
        for cmd in chain:
            rc, tail = _run_subprocess_guarded(cmd, env, timeout=timeout)
            logs.append(f"$ {' '.join(cmd)}\n[rc={rc}]\n{tail}")
            if rc != 0:
                return False, rc, "\n".join(logs)[-4000:], round(time.monotonic() - ts, 1)
        return True, 0, "\n".join(logs)[-4000:], round(time.monotonic() - ts, 1)

    attempts: list[dict[str, Any]] = []
    gpu_used = plan["gpu"]
    fallback_used = False
    fallback_reason = ""
    ok, rc, log_tail, last_diag = False, 1, "", ""
    max_primary_attempts = 1 + max(0, int(args.max_retries))

    skip_primary_412 = (
        plan.get("uses_colab", True)
        and not args.no_fallback
        and bool(plan["fallback_commands"])
        and plan["gpu"].upper() in occupied_before
        and plan["fallback_gpu"].upper() not in occupied_before
    )

    if skip_primary_412:
        attempts.append({
            "attempt": 1, "gpu": plan["gpu"], "rc": 1, "elapsed_sec": 0.0,
            "error_class": "skipped_occupied_gpu_412_avoid",
            "stderr_tail": f"{plan['gpu']} already occupied by another session; routing directly to unoccupied {plan['fallback_gpu']}",
        })
    else:
        for attempt_idx in range(1, max_primary_attempts + 1):
            ok, rc, log_tail, att_sec = _exec_chain(plan["commands"])
            err_cls, retryable, diag = classify_error(rc, log_tail)
            last_diag = diag
            attempts.append({
                "attempt": attempt_idx, "gpu": plan["gpu"], "rc": rc,
                "elapsed_sec": att_sec, "error_class": err_cls, "stderr_tail": diag,
            })
            if ok:
                break
            _cleanup_leaked_sessions(sessions_before)
            if not retryable or attempt_idx >= max_primary_attempts:
                break
            backoff = int(10 * (2 ** (attempt_idx - 1)) + random.uniform(3, 11))
            time.sleep(backoff)
            if plan.get("uses_colab", True) and not args.no_wait_slot:
                _wait_for_slot(max_active=args.max_active, max_wait_sec=120, wanted_gpu=plan["gpu"])

    if not ok and not args.no_fallback and plan["fallback_commands"]:
        _cleanup_leaked_sessions(sessions_before)
        fallback_used = True
        fallback_reason = f"{plan['gpu']} failed ({attempts[-1]['error_class']}, rc={rc}), fell back to {plan['fallback_gpu']}"
        gpu_used = plan["fallback_gpu"]
        ok, rc, fb_tail, att_sec = _exec_chain(plan["fallback_commands"])
        err_cls, _, diag = classify_error(rc, fb_tail)
        last_diag = diag
        attempts.append({
            "attempt": len(attempts) + 1, "gpu": gpu_used, "rc": rc,
            "elapsed_sec": att_sec, "error_class": err_cls, "stderr_tail": diag,
        })
        log_tail = f"{fallback_reason}\n{fb_tail}"[-4000:]

    cleanup_info = _cleanup_leaked_sessions(sessions_before)
    usage_after = query_colab_usage()
    elapsed_sec = round(time.monotonic() - t0, 1)

    mirrored: list[str] = []
    if ok:
        for src, dst in plan.get("mirror_charts") or []:
            if src.is_file():
                shutil.copy2(src, dst)
                mirrored.append(str(dst))

    cu_b, cu_a = usage_before.get("balance_cu"), usage_after.get("balance_cu")
    cu_used = round(max(0.0, cu_b - cu_a), 3) if isinstance(cu_b, (int, float)) and isinstance(cu_a, (int, float)) else None

    entry = {
        "ts": dt.datetime.now(TZ).isoformat(timespec="seconds"),
        "run_number": run_num,
        "kind": plan["kind"],
        "category": plan["category"],
        "gpu_requested": plan["gpu"],
        "gpu": gpu_used,
        "fallback_used": fallback_used,
        "fallback_reason": fallback_reason,
        "slot_waited_sec": slot_waited_sec,
        "attempts": attempts,
        "stderr_tail": "" if ok else last_diag,
        "cu_before": cu_b,
        "cu_after": cu_a,
        "cu_used": cu_used,
        "elapsed_sec": elapsed_sec,
        "status": "ok" if ok else f"failed(rc={rc})",
        "active_after": usage_after.get("active_assignments"),
        "cleanup": cleanup_info,
        "outputs": _dedupe_keep_order(plan["outputs"] + mirrored),
        "summary": (
            f"R{run_num:02d} {plan['kind']} on {gpu_used}: "
            f"{'OK' if ok else f'FAIL({rc})'} in {elapsed_sec}s ({len(attempts)} try)"
            + (f", {cu_used} CU" if cu_used is not None else "")
        ),
    }
    append_ledger(entry=entry, usage_snapshot=usage_after)

    pub_rc = None
    should_publish = ok and PUBLISH_SCRIPT.exists() and (args.publish or plan["kind"] in ("obsidian_starmap", "weekly_evolve", "anthology_build"))
    if should_publish:
        with surprise_loop.box_lock():
            pub_res = subprocess.run([sys.executable, str(PUBLISH_SCRIPT)], capture_output=True, text=True, timeout=240)
            pub_rc = pub_res.returncode

    print(json.dumps({**entry, "publish_rc": pub_rc, "log_tail": log_tail[-800:]}, ensure_ascii=False, indent=2))
    return 0 if ok else (rc or 1)


def cmd_sweep(args: argparse.Namespace) -> int:
    usage_before = query_colab_usage()
    sessions_before = query_colab_sessions()
    actions: list[str] = []

    if args.apply:
        if args.session:
            rc, out, err = _run_colab_cmd(["stop", "-s", args.session], timeout=45)
            actions.append(f"stop -s {args.session}: rc={rc} {(out or err)[:120]}")
        elif args.all:
            rc, out, err = _run_colab_cmd(["stop", "--all"], timeout=45)
            actions.append(f"stop --all: rc={rc} {(out or err)[:120]}")
        else:
            for s in sessions_before:
                if s["session"] and s["session"] != "?":
                    rc, out, err = _run_colab_cmd(["stop", "-s", s["session"]], timeout=45)
                    actions.append(f"stop -s {s['session']}: rc={rc} {(out or err)[:120]}")
            if not actions and sessions_before:
                actions.append("anonymous [?] sessions require explicit --apply --all to stop safely")

    usage_after = query_colab_usage() if args.apply else usage_before
    sessions_after = query_colab_sessions() if args.apply else sessions_before
    append_ledger(entry=None, usage_snapshot=usage_after)

    print(json.dumps({
        "mode": "apply" if args.apply else "dry-inspect",
        "usage_before": usage_before,
        "sessions_before": sessions_before,
        "actions": actions,
        "usage_after": usage_after,
        "sessions_after": sessions_after,
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    usage = query_colab_usage()
    sessions = query_colab_sessions()
    ledger = append_ledger(entry=None, usage_snapshot=usage) if args.init_ledger else load_ledger()
    print(json.dumps({
        "usage": usage,
        "sessions": sessions,
        "ledger_path": str(LEDGER_PATH),
        "ledger_exists": LEDGER_PATH.is_file(),
        "initial_cu": ledger.get("initial_cu"),
        "recorded_runs": len(ledger.get("runs", [])),
        "recent_runs": ledger.get("runs", [])[-5:],
        "lora_ready": LORA_WEIGHT_PATH.is_file(),
        "lora_v2_ready": LORA_V2_WEIGHT_PATH.is_file(),
        "qlora_v2_ready": (QLORA_V2_ADAPTER_DIR / "adapter_model.safetensors").is_file(),
        "drive_models_root": DRIVE_MODELS_ROOT,
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    rows = []
    for rn in range(args.start, args.end + 1):
        slot = surprise_loop.SLOTS[(rn - 1) % len(surprise_loop.SLOTS)]["code"]
        gw = surprise_loop.build_gpu_workload(rn)
        rows.append({
            "run_number": rn, "slot": slot,
            "kind": gw["kind"] if gw else None,
            "category": gw["category"] if gw else None,
            "gpu": gw["gpu"] if gw else None,
            "command": gw["command"] if gw else None,
        })
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="colab_gpu_factory", description="Unattended Colab A100/L4 GPU Factory Orchestrator")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="Run scheduled GPU workload for a run number")
    p_run.add_argument("--run", type=int, default=0, help="Run number (e.g. 18..36)")
    p_run.add_argument("--auto", action="store_true", help="Auto-detect next run from inspiration_3day_state.json")
    p_run.add_argument("--kind", default="", help="Override workload kind")
    p_run.add_argument("--gpu", default="", help="Override GPU tier (A100|L4)")
    p_run.add_argument("--timeout", type=int, default=0, help="Override wall timeout in seconds")
    p_run.add_argument("--max-retries", type=int, default=2, help="Bounded transient retry count before GPU fallback")
    p_run.add_argument("--max-active", type=int, default=2, help="Max active Colab assignments allowed before waiting")
    p_run.add_argument("--no-wait-slot", action="store_true", help="Skip pre-flight concurrency slot check")
    p_run.add_argument("--no-fallback", action="store_true", help="Disable automatic GPU tier fallback")
    p_run.add_argument("--publish", action="store_true", help="Acquire .box_publish.lock and run publish_box.py after success")
    p_run.add_argument("--dry-run", action="store_true", help="Print resolved execution plan without launching Colab VM")
    p_run.set_defaults(func=cmd_run)

    p_sw = sub.add_parser("sweep", help="Inspect or stop leaked Colab VM sessions via isolated ADC")
    p_sw.add_argument("--apply", action="store_true", help="Actually stop sessions (default is read-only inspect)")
    p_sw.add_argument("--all", action="store_true", help="With --apply, stop all active sessions on account")
    p_sw.add_argument("--session", default="", help="With --apply, stop only this named session")
    p_sw.set_defaults(func=cmd_sweep)

    p_st = sub.add_parser("status", help="Show isolated ADC CU balance, sessions, and ledger summary")
    p_st.add_argument("--init-ledger", action="store_true", help="Create/refresh colab_gpu_ledger.json with current CU snapshot")
    p_st.set_defaults(func=cmd_status)

    p_pl = sub.add_parser("plan", help="Show #17-#36 GPU rotation schedule")
    p_pl.add_argument("--from", dest="start", type=int, default=17)
    p_pl.add_argument("--to", dest="end", type=int, default=36)
    p_pl.set_defaults(func=cmd_plan)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
