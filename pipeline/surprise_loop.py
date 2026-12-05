#!/usr/bin/env python3
"""State manager for Creator's 3-day every-2-hour autonomous incremental-knowledge engine."""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

TZ = dt.timezone(dt.timedelta(hours=8))
SCRIPT_DIR = Path(__file__).resolve().parent
KIT_DIR = Path(os.environ.get("ULTRA_KIT_HOME", str(Path.home() / ".ultra-kit"))).expanduser()
LOCK_PATH = KIT_DIR / ".box_publish.lock"


@contextlib.contextmanager
def box_lock():
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOCK_PATH.open("a+") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
STATE_PATH = KIT_DIR / "inspiration_3day_state.json"
SYNC_ENV_PATH = KIT_DIR / "box_sync.env"
PUBLISH_SCRIPT = SCRIPT_DIR / "publish_box.py"
FEEDBACK_MIRROR_PATH = KIT_DIR / "box_feedback_mirror.json"
FEEDBACK_LOG_PATH = KIT_DIR / "box_feedback_log.jsonl"
MASTER_META_PATH = KIT_DIR / "box_master_notebook.json"
VAULT_ROOT = Path(
    os.environ.get(
        "ULTRA_VAULT_ROOT",
        "~/ObsidianVault",
    )
).expanduser()
REVIEW_NOTE_PATH = VAULT_ROOT / "00-每日惊喜盒/00-36期复盘与标注.md"
MASTER_NOTEBOOK_ID = "7477487b-3ede-4277-83b8-0a1c4e81e911"
MASTER_NOTEBOOK_TITLE = "惊喜Box 36期全景总母库（Ultra 500源压测）"
MASTER_NOTEBOOK_URL = f"https://notebooklm.google.com/notebook/{MASTER_NOTEBOOK_ID}"
BOX_BASE_URL = os.environ.get("BOX_BASE_URL", "https://example.com/box").rstrip("/")
RATING_LABELS = {"spark": "觉得好", "deep": "重点深挖", "dismiss": "已移出", "ok": "一般", "": "未筛"}

SLOTS = [
    {
        "code": "A",
        "name": "赚钱切口 × NotebookLM 全套超大杯 + Cloud Run/Sheets",
        "deliverable": "AIHOT v2 + Weir 过3关过滤筛找付费切口 + 必跑 NotebookLM Ultra 全套超大杯（Deep Research扩源 + 导图 + 竖屏信息图 + PPT/PPTX + 播客 + 视频 + 翻牌闪卡 + 自测 + Docs战报 + 对照表）+ 叠加 gws Sheets / Cloud Run 零空转监控",
    },
    {
        "code": "B",
        "name": "深度拆解 × YouTube直吞 + NotebookLM 全套超大杯",
        "deliverable": "一手真源 + YouTube原片直吞 + Deep Research深度扩源 -> 必跑 NotebookLM Ultra 全套超大杯（4层导图 + 竖屏信息图 + PPT/PPTX + 播客 + 视频 + 翻牌闪卡 + 自测 + Docs战报 + 对照表）",
    },
    {
        "code": "C",
        "name": "长篇通勤播客(--length long) × NotebookLM 全套超大杯",
        "deliverable": "一手真源 + Deep Research深度扩源 -> 必跑 NotebookLM Ultra 全套超大杯，播客拉满 --length long（轮换 deep-dive/critique/debate/brief）归档30TB Drive，并同步产齐导图/信息图/PPT/视频/闪卡/自测/Docs/对照表",
    },
    {
        "code": "D",
        "name": "白天版交互小工具 × Colab A100/L4 开源 GPU + NotebookLM 全套超大杯",
        "deliverable": "390px手机友好白天版自包含HTML工具存原型/ + 轮流真跑 Colab A100/L4 开源大模型量化评测或开源视觉白天杂志风批量抽卡（彻底淘汰T4短模拟） + 同步建库必跑 NotebookLM Ultra 全套超大杯（导图/信息图/PPT/播客/视频/闪卡/自测/Docs/对照表全拉满）",
    },
    {
        "code": "E",
        "name": "视频生产线(HyperFrames / NotebookLM / Veo 3 / A100 开源视频) × 全套超大杯",
        "deliverable": "R17 留给 Cloud Run 5x HyperFrames 1080p 短片基准线（仍同步跑满 NotebookLM 其余8件套）；其余 E 轮拉满 NotebookLM 9:16 竖屏/多画风讲解/Veo 3 电影级纪录片 + 全部 Studio 成品（R23 叠加 L4 开源视觉抽卡横评，R29/R35 叠加 A100 开源动态封面视频样片横评）",
    },
    {
        "code": "F",
        "name": "老笔记跨界碰撞 × L4 全库语义星图 + 严厉考官拷打 + NotebookLM 全套超大杯",
        "deliverable": "先跑 Colab L4 全库 Obsidian 语义增量聚类与星图刷新挖跨界连接 -> 抽 MyObsidianVault 老笔记 × 新趋势喂入 NotebookLM -> Deep Research 扩源 + configure --persona 严厉审稿/投资人压力拷打 + 必跑 NotebookLM Ultra 全套超大杯（含 Veo 3 电影级纪录片轮次）",
    },
]

SERVICE_BUCKETS = [
    ("Colab 高阶 GPU（A100/L4 开源算力）", ("Colab", "A100", "L4", "GPU", "T4", "开源大模型", "开源视觉", "开源视频", "LoRA", "QLoRA", "Qwen2.5-VL", "I2V", "F5-TTS", "CosyVoice", "竖屏成片", "周度进化", "Wan2.1", "LTX-Video", "faster-whisper", "语义星图", "bge-m3", "RealVisXL")),
    ("NotebookLM Ultra", ("NotebookLM", "信息图", "导图", "播客", "Quiz", "幻灯片", "数据表", "原生视频")),
    ("Cloud Run 5x 云渲染 + Gemini 媒体", ("HyperFrames", "Cloud Run 5x", "Nano Banana", "Chirp")),
    ("Cloud Run 监控 + Workspace", ("ultra-watcher", "零空转监控", "Workspace", "Sheets")),
    ("Antigravity Gemini 4 交互原型", ("Antigravity", "交互原型")),
]

# Verified #17-#36 high-tier Colab GPU rotation (replaces legacy T4 2s math simulation).
# Cycles 4/5/6 cover all 4 core open-source GPU workloads + A100 oss_video on Slot E (#29/#35), preserving R17 HyperFrames baseline.
GPU_ROTATION_17_36: dict[int, str] = {
    18: "obsidian_starmap",
    20: "oss_rag_rerank",
    21: "whisper_clip",
    22: "oss_llm_quant",
    23: "oss_visuals",
    24: "obsidian_starmap",
    26: "oss_rag_rerank",
    27: "whisper_clip",
    28: "oss_visuals",
    29: "oss_video",
    30: "obsidian_starmap",
    32: "oss_visuals",
    33: "whisper_clip",
    34: "oss_llm_quant",
    35: "oss_video",
    36: "obsidian_starmap",
}


def build_gpu_workload(run_num: int) -> dict | None:
    """Return verified A100/L4 open-source GPU workload spec for #17+ (continuous mode rotates light L4 + weekly A100)."""
    kind = GPU_ROTATION_17_36.get(run_num)
    if not kind and run_num > 36:
        slot_idx = (run_num - 1) % 6  # 0=A,1=B,2=C,3=D,4=E,5=F
        if slot_idx == 2:
            kind = "whisper_clip"
        elif slot_idx == 5:
            kind = "obsidian_starmap"
        elif slot_idx == 3:
            kind = "oss_llm_quant" if (run_num % 18 == 4) else "oss_visuals"
        elif slot_idx == 1 and (run_num % 12 == 2):
            kind = "oss_rag_rerank"
    if not kind:
        return None
    tag = f"R{run_num:02d}"
    box_dir = str(VAULT_ROOT / "00-每日惊喜盒")
    factory_cmd = f"python3 {SCRIPT_DIR / 'colab_gpu_factory.py'} run --run {run_num} --publish"
    cleanup = "总控器内置隔离 ADC、超时熔断、A100->L4 回退与自动记账；跑完核实 Active assignments: 0（异常可用 colab_gpu_factory.py sweep 巡检）。"
    lora_path = KIT_DIR / "models" / "box-daylight-editorial-lora.safetensors"

    if kind == "oss_llm_quant":
        u_cmd = (
            f"COLAB_CLI_REQUEST_TIMEOUT=75 python3 {SCRIPT_DIR / 'colab_oss_lab.py'} "
            "llm-quant-bench --gpu A100 "
            "--models Qwen/Qwen2.5-14B-Instruct,deepseek-ai/DeepSeek-R1-Distill-Qwen-7B --also-rag "
            f"&& python3 {SCRIPT_DIR / 'colab_oss_lab.py'} render-report --archive"
        )
        return {
            "kind": kind,
            "category": "oss_llm_eval",
            "title": "开源大模型 BF16 vs 4-bit 量化推理评测",
            "gpu": "A100",
            "fallback_gpu": "L4",
            "est_cu_per_hr": 8.16,
            "script": str(SCRIPT_DIR / "colab_gpu_factory.py"),
            "command": factory_cmd,
            "underlying_script": str(SCRIPT_DIR / "colab_oss_lab.py"),
            "underlying_command": u_cmd,
            "outputs": [
                str(KIT_DIR / "colab_oss_eval_results" / "llm_quant_results.json"),
                f"{box_dir}/图卡/{tag}-GPU量化评测.png",
                "gdrive:ai-workspace/colab-oss-lab/eval/",
            ],
            "note": "把真实 A100 精度/延迟/吞吐/显存实测数字接入本期 390px 白天版交互小工具与主笔记对比表。",
            "cleanup_rule": cleanup,
        }

    if kind == "oss_rag_rerank":
        u_cmd = (
            f"python3 {SCRIPT_DIR / 'colab_oss_lab.py'} rag-rerank-bench --gpu L4 "
            "--embed-model BAAI/bge-m3 --rerank-model BAAI/bge-reranker-v2-m3 "
            f"&& python3 {SCRIPT_DIR / 'colab_oss_lab.py'} render-report --archive"
        )
        return {
            "kind": kind,
            "category": "oss_llm_eval",
            "title": "开源中文 RAG 向量召回与 Reranker 重排评测",
            "gpu": "L4",
            "fallback_gpu": "",
            "est_cu_per_hr": 2.33,
            "script": str(SCRIPT_DIR / "colab_gpu_factory.py"),
            "command": factory_cmd,
            "underlying_script": str(SCRIPT_DIR / "colab_oss_lab.py"),
            "underlying_command": u_cmd,
            "outputs": [
                str(KIT_DIR / "colab_oss_eval_results" / "rag_rerank_results.json"),
                f"{box_dir}/图卡/{tag}-GPU重排评测.png",
                "gdrive:ai-workspace/colab-oss-lab/eval/",
            ],
            "note": "结合本期深度拆解主题，实测并引用 bge-m3 与 bge-reranker-v2-m3 的召回、误召与延迟真数据。",
            "cleanup_rule": cleanup,
        }

    if kind == "oss_visuals":
        lora_flag = f' --lora "{lora_path}" --lora-scale 0.9' if lora_path.is_file() else ""
        u_cmd = (
            f'python3 {SCRIPT_DIR / "colab_oss_media.py"} gen-visuals --gpu L4 '
            f'--model realvis-xl --count 4 --width 1024 --height 1024 --prefix {tag}-oss-visual '
            f'--obsidian-dir "{box_dir}/图卡" '
            f'--drive-dest "gdrive:ai-workspace/colab-oss-lab/visuals/"{lora_flag}'
        )
        return {
            "kind": kind,
            "category": "oss_visuals",
            "title": "开源视觉 RealVisXL 白天杂志风批量抽卡（自动挂载自训 LoRA）",
            "gpu": "L4",
            "fallback_gpu": "",
            "est_cu_per_hr": 2.33,
            "script": str(SCRIPT_DIR / "colab_gpu_factory.py"),
            "command": factory_cmd,
            "underlying_script": str(SCRIPT_DIR / "colab_oss_media.py"),
            "underlying_command": u_cmd,
            "outputs": [
                f"{box_dir}/图卡/{tag}-oss-visual-*.png（publish_box.py 自动抓取上架网页画廊）",
                "gdrive:ai-workspace/colab-oss-lab/visuals/",
            ],
            "note": "总控器自动检测并挂载自训白天杂志风 LoRA（存在即启用），出图后用 read_file 肉眼自检无畸变与黑底。",
            "cleanup_rule": cleanup,
        }

    if kind == "whisper_clip":
        u_cmd = (
            f'python3 {SCRIPT_DIR / "colab_oss_media.py"} transcribe-clip '
            f'--audio "{box_dir}/音频/{tag}-<短主题>-播客.mp3" --gpu L4 --model large-v3 '
            f'--compute-type float16 --language zh --clips 3 --clip-min 24 --clip-max 36 '
            f'--target-sec 30 --prefix {tag} --out-dir "{box_dir}/音频" '
            f'--drive-dest "gdrive:ai-workspace/colab-oss-lab/audio-clips/"'
        )
        return {
            "kind": kind,
            "category": "whisper_clip",
            "title": "播客 faster-whisper large-v3 词级转写与 30s 高光切片",
            "gpu": "L4",
            "fallback_gpu": "",
            "est_cu_per_hr": 2.33,
            "script": str(SCRIPT_DIR / "colab_gpu_factory.py"),
            "command": factory_cmd,
            "underlying_script": str(SCRIPT_DIR / "colab_oss_media.py"),
            "underlying_command": u_cmd,
            "outputs": [
                f"{box_dir}/音频/{tag}-clip-01.mp3 .. {tag}-clip-03.mp3（publish_box.py 自动独立上架 audio_clips，不覆盖主播客）",
                f"{box_dir}/音频/{tag}-subtitles.srt",
                "gdrive:ai-workspace/colab-oss-lab/audio-clips/",
            ],
            "note": "待 nlm_all_in.py 产出本期长篇播客 MP3 后运行，总控器自动解析音频路径并切出 3 段完整句 30 秒金句。",
            "cleanup_rule": cleanup,
        }

    if kind == "oss_video":
        vid_script = SCRIPT_DIR / "colab_oss_video.py"
        u_script = str(vid_script) if vid_script.is_file() else str(SCRIPT_DIR / "colab_oss_media.py")
        u_cmd = (
            f'python3 {u_script} gen-video --gpu A100 --model wan2.1-1.3b --count 2 '
            f'--width 832 --height 480 --num-frames 65 --fps 16 --prefix {tag}-oss-video '
            f'--out-dir "{KIT_DIR / "colab_oss_media_out" / "videos"}" '
            f'--drive-dest "gdrive:ai-workspace/colab-oss-lab/videos/"'
        )
        return {
            "kind": kind,
            "category": "oss_video",
            "title": "A100 开源视频动态封面 MP4 生成横评",
            "gpu": "A100",
            "fallback_gpu": "L4",
            "est_cu_per_hr": 8.16,
            "script": str(SCRIPT_DIR / "colab_gpu_factory.py"),
            "command": factory_cmd,
            "underlying_script": u_script,
            "underlying_command": u_cmd,
            "outputs": [
                str(KIT_DIR / "colab_oss_media_out" / "videos" / f"{tag}-oss-video-*.mp4"),
                "gdrive:ai-workspace/colab-oss-lab/videos/",
            ],
            "note": "在 A100 生成 3-5 秒白天杂志风开源动态封面 MP4，与 HyperFrames / NotebookLM 原生视频横评画质、耗时与成本。",
            "cleanup_rule": cleanup,
        }

    mm_starmap = SCRIPT_DIR / "colab_multimodal_vault.py"
    if mm_starmap.is_file():
        u_script = str(mm_starmap)
        u_cmd = f"python3 {u_script} run --gpu L4 --fallback-gpu A100 --deploy --archive"
    else:
        u_script = str(SCRIPT_DIR / "colab_obsidian_starmap.py")
        u_cmd = f"python3 {u_script} run --gpu L4 --incremental --deploy --archive"
    return {
        "kind": "obsidian_starmap",
        "category": "obsidian_starmap",
        "title": "全库 Obsidian 跨介质多模态语义增量聚类与交互星图刷新",
        "gpu": "L4",
        "fallback_gpu": "A100",
        "est_cu_per_hr": 2.33,
        "script": str(SCRIPT_DIR / "colab_gpu_factory.py"),
        "command": factory_cmd,
        "underlying_script": u_script,
        "underlying_command": u_cmd,
        "outputs": [
            f"{box_dir}/00-全库GPU语义星图与跨界连接.md",
            f"{box_dir}/原型/00-全库GPU语义星图.html（自动同步至 https://example.com/box/starmap.html）",
            "gdrive:ai-workspace/colab-oss-lab/starmap/",
        ],
        "note": (
            "收官终版刷新：纳入全部 36 期灵感盒并更新 2,000+ 跨介质多模态线上星图（严禁回退单文本版）。"
            if run_num == 36 else
            "刷新全库 2,000+ 跨介质 bge-m3+VLM 星图，直接从最新隐藏跨界连接中挑 1-2 篇高相关老笔记喂入本期笔记本。"
        ),
        "cleanup_rule": cleanup,
    }


def _service_bucket(svc: str) -> str:
    s = str(svc or "")
    for label, kws in SERVICE_BUCKETS:
        if any(k.lower() in s.lower() for k in kws):
            return label
    return "其他 / 待标注"


def next_google_target(run_num: int, slot_code: str) -> dict:
    cycle = (run_num - 1) // len(SLOTS) + 1  # 1..6
    odd = (cycle % 2 == 1)
    # Import deterministic All-In NotebookLM profile for #16-#36
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import nlm_all_in  # type: ignore
        prof = nlm_all_in.pick_profile(run_num, slot_code)
    except Exception:
        prof = {
            "audio_format": "deep-dive",
            "audio_length": "long" if slot_code == "C" else "default",
            "infographic_style": "bento-grid",
            "report_format": "study-guide",
            "video_mode": "short",
            "video_style": "whiteboard",
        }

    video_label = {
        "skip": "Cloud Run 5x HyperFrames 1080p 短片（基准线）",
        "short": "NotebookLM 9:16 竖屏中文短片",
        "explainer": f"NotebookLM 讲解视频({prof['video_style']})",
        "cinematic": "NotebookLM Veo 3 电影级纪录片(EN)",
    }.get(prof["video_mode"], prof["video_mode"])

    gpu_workload = build_gpu_workload(run_num)

    all_in_core = (
        f"必跑全套 NotebookLM Ultra 超大杯（禁省配额）："
        f"① source add-research --mode deep --import-all --timeout 900 深度联网扩源（遇错兜底 fast）+ 有优质相关视频时顺手 source add <youtube_url> 直吞；"
        f"② configure --persona 严厉审稿/投资人角色做 1 轮反方压力拷打写进避坑段；"
        f"③ 一条命令并行拉满全套成品：python3 {SCRIPT_DIR / 'nlm_all_in.py'} --run {run_num} --slot {slot_code} --notebook <NB_ID> --slug \"<短主题>\" "
        f"（自动并发生成并收集：4层导图.canvas + {prof['infographic_style']}竖屏信息图 + 幻灯片PDF/PPTX及前3页图 + {prof['audio_format']}({prof['audio_length']})中文双人播客 + {video_label} + 翻牌闪卡 + 互动自测 + {prof['report_format']}导出Google Docs + 结构化CSV对照表）。"
    )

    if run_num >= 17:
        d_svc = (
            f"白天版交互小工具 + Colab {gpu_workload['gpu']} {gpu_workload['title']} + NotebookLM 全套超大杯({video_label})"
            if gpu_workload else
            f"白天版交互小工具 + NotebookLM 全套超大杯({video_label})"
        )
        d_act = all_in_core + " 叠加槽位 D：编写 390px 手机友好白天版自包含交互 HTML 工具存 原型/，并把本期 Colab 高阶 GPU 真实评测或开源视觉成品接入工具与卡片（彻底淘汰旧 T4 短模拟）。"
    else:
        d_svc = f"白天版交互小工具 + " + ("Colab T4 GPU" if odd else "Nano Banana 2.1") + f" + NotebookLM 全套超大杯({video_label})"
        d_act = all_in_core + (
            " 叠加槽位 D：真跑 1 次 Colab 无头 T4 GPU (colab --auth=adc --config ~/.config/colab-cli/ultra1.json run --gpu T4) 并将真实算力结果接入 390px 白天版交互 HTML 工具存 原型/。"
            if odd else
            " 叠加槽位 D：编写 390px 白天版交互小工具存 原型/ + 真跑 ultra-media image (Nano Banana 2.1) 产出白天版杂志配图存 图卡/。"
        )

    slot_extra = {
        "A": (
            f"NotebookLM 全套超大杯({prof['audio_format']}/{video_label}) + " + ("gws Sheets 台账" if odd else "Cloud Run 零空转监控"),
            all_in_core + (
                " 叠加槽位 A：AIHOT v2 + Weir 挖付费变现切口，并用 gws sheets 记入一条实测台账。"
                if odd else
                " 叠加槽位 A：AIHOT v2 + Weir 挖变现切口，并执行 gcloud run jobs execute ultra-watcher --region=us-central1 --project=YOUR_GCP_PROJECT_ID --wait。"
            ),
        ),
        "B": (
            f"NotebookLM 全套超大杯(Deep Research+YouTube直吞+{video_label})",
            all_in_core + " 叠加槽位 B：优先挑 1-2 条高质量 YouTube 演讲/工程拆解视频用 notebooklm source add <youtube_url> 零下载直吞。",
        ),
        "C": (
            f"NotebookLM 全套超大杯(长篇{prof['audio_format']}播客+{video_label})",
            all_in_core + (
                " 叠加槽位 C（总母库跨期特辑）：额外基于 36 期总母库 (-n 7477487b-3ede-4277-83b8-0a1c4e81e911) 串联高分跨期洞见。"
                if cycle == 6 else
                " 叠加槽位 C：播客拉满 --length long 长篇深聊，写清听前导读与 5 句大白话金句。"
            ),
        ),
        "D": (d_svc, d_act),
        "E": (
            f"{video_label} + NotebookLM 其余全套超大杯",
            all_in_core + (
                " 叠加槽位 E（HyperFrames 基准线）：主视频跑 obs-pipe surprise-video (Cloud Run 5x 无损 1080p + Sheets 记账)，同时跑 nlm_all_in.py (--video-mode skip) 补齐其余全部 8 项 NotebookLM 成品。"
                if run_num == 17 else
                " 叠加槽位 E：用 NotebookLM 原生视频/Veo 3 纪录片作为主视频并与前期 HyperFrames 短片横评 ROI。"
            ),
        ),
        "F": (
            f"老笔记跨界 + 严厉考官拷打 + NotebookLM 全套超大杯({video_label})",
            all_in_core + (
                " 叠加槽位 F（36 期收官总检）：同步基于 36 期总母库 (-n 7477487b-3ede-4277-83b8-0a1c4e81e911) 输出跨期总闪卡、总 PPTX 与 Google Docs 收官战报。"
                if cycle == 6 else
                " 叠加槽位 F（半程 #01-#18 自动触发大串烧）：本轮 record 满 18 期时将自动在后台拉起 midterm_synthesis.py，基于总母库产出 #01-#18 跨期大播客、全景导图、全景信息图与 18 期横向筛选大表（/box/midterm.html）。先抽最新全库语义星图跨界老笔记混喂本期笔记本做严厉考官拷打。"
                if run_num == 18 else
                " 叠加槽位 F：抽 MyObsidianVault 老笔记 (83-Clippings / 98-方法论 / 最新全库语义星图跨界连接) 与当天新发现混喂进笔记本，做严厉考官两轮压力拷打。"
            ),
        ),
    }
    svc, act = slot_extra.get(slot_code, ("NotebookLM Ultra 全套超大杯", all_in_core))
    if gpu_workload:
        gpu_tag = f"Colab {gpu_workload['gpu']} {gpu_workload['title']}"
        if gpu_tag not in svc:
            svc = f"{svc} + {gpu_tag}"
        act = (
            f"{act} 必跑高阶 GPU 实测任务（{gpu_tag}，约 {gpu_workload['est_cu_per_hr']:.2f} CU/hr）："
            f"执行 `{gpu_workload['command']}`；{gpu_workload['note']}{gpu_workload['cleanup_rule']}"
        )
    return {
        "service": svc,
        "action": act,
        "gpu_workload": gpu_workload,
        "nlm_all_in_profile": prof,
        "nlm_all_in_cmd": f"python3 {SCRIPT_DIR / 'nlm_all_in.py'} --run {run_num} --slot {slot_code} --notebook <NB_ID> --slug \"<短主题>\"",
    }


def load_state() -> dict:
    if not STATE_PATH.exists():
        now = dt.datetime.now(TZ)
        state = {"started_at": now.isoformat(), "ends_at": (now + dt.timedelta(hours=72)).isoformat(),
                 "max_runs": 36, "scheduled_task_id": "", "runs": []}
        save_state(state)
        return state
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def cmd_init(args: argparse.Namespace) -> int:
    now = dt.datetime.now(TZ)
    state = {"started_at": now.isoformat(), "ends_at": (now + dt.timedelta(hours=args.hours)).isoformat(),
             "max_runs": args.max_runs, "scheduled_task_id": args.task_id or "", "runs": []}
    save_state(state)
    print(json.dumps(state, ensure_ascii=False, indent=2))
    return 0


def cmd_set_task_id(args: argparse.Namespace) -> int:
    state = load_state(); state["scheduled_task_id"] = args.task_id; save_state(state)
    print(f"Bound scheduled_task_id={args.task_id}")
    return 0


def _esc_cell(text: str) -> str:
    return str(text or "").replace("|", "/").replace("\n", " ").strip()


def render_review_markdown(state: dict, fb_items: dict) -> str:
    runs = sorted(state.get("runs", []), key=lambda r: int(r.get("run_number", 0)))
    max_runs = int(state.get("max_runs", 36))
    now_str = dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M")

    counts = {"spark": 0, "deep": 0, "dismiss": 0, "ok": 0, "noted": 0}
    slot_stats = {s["code"]: {"name": s["name"], "total": 0, "spark": 0, "deep": 0, "dismiss": 0} for s in SLOTS}
    svc_stats: dict[str, dict] = {}
    rows = []
    for r in runs:
        rn = int(r["run_number"])
        slot = r.get("slot", "?")
        svc = r.get("google_service", "") or "-"
        fb = fb_items.get(str(rn), {})
        rating = fb.get("rating", "")
        note = fb.get("note", "")
        updated = fb.get("updated_at", "")
        if rating in counts:
            counts[rating] += 1
        if note:
            counts["noted"] += 1
        if slot in slot_stats:
            slot_stats[slot]["total"] += 1
            if rating in ("spark", "deep", "dismiss"):
                slot_stats[slot][rating] += 1
        bucket = _service_bucket(svc)
        st_b = svc_stats.setdefault(bucket, {"total": 0, "spark": 0, "deep": 0, "dismiss": 0})
        st_b["total"] += 1
        if rating in ("spark", "deep", "dismiss"):
            st_b[rating] += 1
        rows.append(
            f"| #{rn:02d} | {slot} | {_esc_cell(svc)} | {_esc_cell(r.get('topic', ''))} | {RATING_LABELS.get(rating, rating)} | {_esc_cell(note) or '-'} | {updated[:16].replace('T', ' ') if updated else '-'} |"
        )

    rated = counts["spark"] + counts["deep"] + counts["dismiss"] + counts["ok"]
    slot_lines = []
    for code, st in slot_stats.items():
        keep = st["spark"] + st["deep"]
        decided = keep + st["dismiss"]
        rate = f"{round(keep * 100 / decided)}%" if decided else "-"
        slot_lines.append(f"| 槽位 {code} · {st['name']} | {st['total']} | {st['spark']} | {st['deep']} | {st['dismiss']} | {rate} |")

    svc_lines = []
    for label, _ in SERVICE_BUCKETS:
        st = svc_stats.get(label)
        if not st:
            continue
        keep = st["spark"] + st["deep"]
        decided = keep + st["dismiss"]
        rate = f"{round(keep * 100 / decided)}%" if decided else "-"
        svc_lines.append(f"| {label} | {st['total']} | {st['spark']} | {st['deep']} | {st['dismiss']} | {rate} |")
    if "其他 / 待标注" in svc_stats:
        st = svc_stats["其他 / 待标注"]
        keep = st["spark"] + st["deep"]
        decided = keep + st["dismiss"]
        rate = f"{round(keep * 100 / decided)}%" if decided else "-"
        svc_lines.append(f"| 其他 / 待标注 | {st['total']} | {st['spark']} | {st['deep']} | {st['dismiss']} | {rate} |")

    lines = [
        "---",
        "title: 36 期灵感盒复盘与标注总表",
        f"updated_at: {now_str}",
        "tags: [惊喜盲盒, 36期复盘, Google权益实测]",
        "---",
        "",
        "# 36 期灵感盒复盘与标注总表",
        "",
        f"最近增量同步：{now_str}（仅在标注变化或产出新期时原地更新，不重复复制副本）。核心目的：压测 Google AI Ultra 整套会员权益并筛出可长期复用的工作流。",
        "",
        f"- 进度：已产出 **{len(runs)} / {max_runs}** 期，已标注 **{rated}** 期（觉得好 {counts['spark']} / 重点深挖 {counts['deep']} / 已移出 {counts['dismiss']} / 文字批注 {counts['noted']}）",
        f"- 手机端画廊：{BOX_BASE_URL}/",
        f"- 36 期全景总母库（NotebookLM Ultra）：{MASTER_NOTEBOOK_URL}",
        "",
        "## 按 Google 会员权益命中率",
        "",
        "| Google 权益分组 | 实测期数 | 觉得好 | 重点深挖 | 已移出 | 留用率 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
        *(svc_lines or ["| 暂无 | 0 | 0 | 0 | 0 | - |"]),
        "",
        "## 按槽位命中率",
        "",
        "| 槽位 | 已产出 | 觉得好 | 重点深挖 | 已移出 | 留用率 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
        *slot_lines,
        "",
        "## 逐期实测权益、标注与批注（#01–#36）",
        "",
        "| 期号 | 槽位 | 实测 Google 权益 | 主题 | 标注 | 你的批注 | 更新时间 |",
        "| --- | :---: | --- | --- | :---: | --- | --- |",
        *(rows or ["| - | - | - | 暂无产出 | - | - | - |"]),
        "",
    ]
    return "\n".join(lines)


def sync_feedback_locally(remote_items: dict, state: dict) -> dict:
    """Incrementally mirror VPS feedback to local JSON/JSONL + single Obsidian review note."""
    local = {"items": {}, "run_count": -1}
    if FEEDBACK_MIRROR_PATH.exists():
        try:
            loaded = json.loads(FEEDBACK_MIRROR_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("items"), dict):
                local = loaded
        except Exception:
            pass

    prev_items = local.get("items", {})
    changed: list[dict] = []
    now_iso = dt.datetime.now(TZ).isoformat(timespec="seconds")
    for k in sorted(set(prev_items.keys()) | set(remote_items.keys()), key=lambda x: int(x) if x.isdigit() else 0):
        old_v = prev_items.get(k) or {}
        new_v = remote_items.get(k) or {}
        old_sig = (old_v.get("rating", ""), old_v.get("note", ""), old_v.get("updated_at", ""))
        new_sig = (new_v.get("rating", ""), new_v.get("note", ""), new_v.get("updated_at", ""))
        if old_sig != new_sig:
            changed.append({
                "synced_at": now_iso,
                "run": int(k) if k.isdigit() else k,
                "prev_rating": old_v.get("rating", ""),
                "rating": new_v.get("rating", ""),
                "note": new_v.get("note", ""),
                "updated_at": new_v.get("updated_at", ""),
            })

    run_count = len(state.get("runs", []))
    runs_sig = "|".join(f"{r.get('run_number')}:{r.get('google_service','')}" for r in state.get("runs", []))
    if not changed and local.get("run_count") == run_count and local.get("runs_sig") == runs_sig and REVIEW_NOTE_PATH.exists():
        return {"changed": 0, "skipped": True}

    if changed:
        FEEDBACK_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with FEEDBACK_LOG_PATH.open("a", encoding="utf-8") as lf:
            for row in changed:
                lf.write(json.dumps(row, ensure_ascii=False) + "\n")

    FEEDBACK_MIRROR_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_mirror = FEEDBACK_MIRROR_PATH.with_suffix(".json.tmp")
    tmp_mirror.write_text(
        json.dumps({"updated_at": now_iso, "run_count": run_count, "runs_sig": runs_sig, "items": remote_items}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp_mirror, FEEDBACK_MIRROR_PATH)

    if REVIEW_NOTE_PATH.parent.is_dir():
        md_text = render_review_markdown(state, remote_items)
        tmp_md = REVIEW_NOTE_PATH.with_suffix(".md.tmp")
        tmp_md.write_text(md_text, encoding="utf-8")
        os.replace(tmp_md, REVIEW_NOTE_PATH)

    return {"changed": len(changed), "run_count": run_count, "skipped": False}


def fetch_online_feedback(state: dict | None = None) -> dict:
    """Pull Creator's latest web ratings/notes so upcoming runs adapt and incrementally mirror locally."""
    if not SYNC_ENV_PATH.exists():
        return {"source": "unconfigured", "summary": {}}
    token = ""
    for line in SYNC_ENV_PATH.read_text(encoding="utf-8").splitlines():
        if line.startswith("BOX_SYNC_TOKEN="):
            token = line.split("=", 1)[1].strip().strip('"').strip("'")
            break
    if not token:
        return {"source": "no_token", "summary": {}}
    req = urllib.request.Request(
        f"{BOX_BASE_URL}/api/sync/feedback",
        headers={"Authorization": f"Bearer {token}", "User-Agent": "surprise-loop/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            mirror = sync_feedback_locally(data.get("items", {}), state or load_state())
            return {"source": "online", "summary": data.get("summary", {}), "mirror": mirror}
    except Exception as exc:
        return {"source": f"offline ({type(exc).__name__})", "summary": {}}


def load_master_meta() -> dict:
    base = {
        "id": MASTER_NOTEBOOK_ID,
        "title": MASTER_NOTEBOOK_TITLE,
        "url": MASTER_NOTEBOOK_URL,
        "synced_runs": {},
        "source_count": 0,
        "labels": [],
        "updated_at": "",
    }
    if MASTER_META_PATH.exists():
        try:
            loaded = json.loads(MASTER_META_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                base.update(loaded)
        except Exception:
            pass
    return base


def save_master_meta(meta: dict) -> None:
    MASTER_META_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = MASTER_META_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, MASTER_META_PATH)


def sync_master_notebook(state: dict, run_numbers: list[int] | None = None, auto_label: bool = True) -> dict:
    """Incrementally ingest Obsidian run notes into the 36-run Ultra Master Living Notebook (zero duplicates)."""
    meta = load_master_meta()
    synced = meta.setdefault("synced_runs", {})
    nb_id = meta.get("id") or MASTER_NOTEBOOK_ID
    runs = sorted(state.get("runs", []), key=lambda r: int(r.get("run_number", 0)))
    added: list[dict] = []
    errors: list[str] = []

    for r in runs:
        rn = int(r.get("run_number", 0))
        if run_numbers and rn not in run_numbers:
            continue
        if str(rn) in synced:
            continue
        rel = str(r.get("note_path") or "").strip()
        if not rel:
            continue
        note_fp = Path(rel) if Path(rel).is_absolute() else (VAULT_ROOT / rel)
        if not note_fp.is_file():
            continue
        try:
            res = subprocess.run(
                ["notebooklm", "source", "add", str(note_fp), "-n", nb_id, "--json"],
                capture_output=True, text=True, timeout=90,
            )
            if res.returncode == 0:
                payload = json.loads(res.stdout)
                src_id = (payload.get("source") or {}).get("id") or payload.get("id") or ""
                if src_id:
                    synced[str(rn)] = {"source_id": src_id, "file": note_fp.name, "added_at": dt.datetime.now(TZ).isoformat(timespec="seconds")}
                    added.append({"run": rn, "source_id": src_id, "file": note_fp.name})
            else:
                errors.append(f"R{rn:02d}: {(res.stderr or res.stdout).strip()[:160]}")
        except Exception as exc:
            errors.append(f"R{rn:02d}: {exc}")

    # Wait briefly for any newly added sources and auto-generate cluster labels
    if added:
        for item in added:
            try:
                subprocess.run(["notebooklm", "source", "wait", item["source_id"], "-n", nb_id, "--timeout", "90"], capture_output=True, text=True, timeout=100)
            except Exception:
                pass
        if auto_label:
            try:
                subprocess.run(["notebooklm", "label", "generate", "-n", nb_id, "--scope", "unlabeled"], capture_output=True, text=True, timeout=60)
            except Exception:
                pass

    # Refresh exact source count & labels from NotebookLM
    try:
        s_res = subprocess.run(["notebooklm", "source", "list", "-n", nb_id, "--json"], capture_output=True, text=True, timeout=45)
        if s_res.returncode == 0:
            s_data = json.loads(s_res.stdout)
            meta["source_count"] = len(s_data.get("sources", []))
    except Exception:
        meta["source_count"] = max(int(meta.get("source_count", 0)), len(synced))

    try:
        l_res = subprocess.run(["notebooklm", "label", "list", "-n", nb_id, "--json"], capture_output=True, text=True, timeout=30)
        if l_res.returncode == 0:
            l_data = json.loads(l_res.stdout)
            labels = l_data.get("labels") if isinstance(l_data, dict) else l_data
            if isinstance(labels, list):
                meta["labels"] = [str(x.get("name") or x.get("title") or x.get("label") or "").strip() for x in labels if isinstance(x, dict) and (x.get("name") or x.get("title") or x.get("label"))][:12]
    except Exception:
        pass

    meta["updated_at"] = dt.datetime.now(TZ).isoformat(timespec="seconds")
    save_master_meta(meta)
    return {"notebook_id": nb_id, "added": len(added), "source_count": meta["source_count"], "labels": meta["labels"], "errors": errors}


def cmd_sync_master(args: argparse.Namespace) -> int:
    res = sync_master_notebook(load_state(), run_numbers=args.runs or None, auto_label=not args.no_label)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if not res.get("errors") else 1


def cmd_next(_args: argparse.Namespace) -> int:
    state = load_state()
    now = dt.datetime.now(TZ)
    started = dt.datetime.fromisoformat(state["started_at"])
    ends = dt.datetime.fromisoformat(state["ends_at"])
    runs = state.get("runs", [])
    max_run_num = max(
        [int(r.get("run_number") or 0) for r in runs]
        + [int(state.get("last_run_number") or 0)]
        + [int(x) for x in (state.get("purged_runs") or []) if str(x).isdigit()],
        default=0,
    )
    next_idx = max(len(runs), max_run_num) + 1
    max_runs = int(state.get("max_runs", 36))
    continuous = bool(state.get("continuous", False))

    elapsed_h = max(0.0, (now - started).total_seconds() / 3600.0)
    day_num = int(elapsed_h // 24) + 1 if continuous else min(3, int(elapsed_h // 24) + 1)
    finished = False if continuous else ((now >= ends) or (next_idx > max_runs))
    is_final = False if continuous else ((not finished) and ((next_idx == max_runs) or ((ends - now).total_seconds() <= 3600)))

    slot = SLOTS[(next_idx - 1) % len(SLOTS)]
    fb = fetch_online_feedback(state)
    g_target = next_google_target(next_idx, slot["code"])
    out = {
        "action": "STOP_ALREADY_DONE" if finished else ("FINAL_RUN_AND_DISABLE" if is_final else "RUN_SLOT"),
        "continuous": continuous,
        "now_cst": now.strftime("%Y-%m-%d %H:%M"),
        "run_number": next_idx,
        "max_runs": max_runs,
        "day": f"Day {day_num}",
        "remaining_hours": -1 if continuous else round(max(0.0, (ends - now).total_seconds() / 3600.0), 1),
        "scheduled_task_id": state.get("scheduled_task_id", ""),
        "web_url": f"{BOX_BASE_URL}/#r{next_idx:02d}",
        "master_notebook": {"id": MASTER_NOTEBOOK_ID, "title": MASTER_NOTEBOOK_TITLE, "url": MASTER_NOTEBOOK_URL},
        "experiment_goal": "全速拉满 Google AI Ultra、NotebookLM 全能力超大杯与 Colab A100/L4 开源 GPU 算力（禁省配额、彻底淘汰 T4 2秒数学模拟）：每期均须新建 NotebookLM 笔记本、跑 Deep Research 深度扩源 + 严厉考官 persona 拷打，并用 nlm_all_in.py 并行产齐全套 Studio 成品入 36 期总母库；同时严格执行 google_service_target.gpu_workload 指定的真实 Colab A100/L4 开源算力活（大模型量化/RAG 重排评测、RealVisXL 白天杂志风抽卡、faster-whisper large-v3 词级转写与 30s 高光切片、全库 Obsidian bge-m3 语义星图刷新），任务结束核实 Active assignments: 0。",
        "google_service_target": g_target,
        "required_box_visual_extra": ["google_service", "reusable_workflow"],
        "required_record_flags": "--service \"<实测Google权益>\" --workflow \"<可复用工作流一句话>\"（并在 --artifact 中保留 NotebookLM: <uuid> 便于网页生成直达按钮）",
        "hygiene_brake": {
            "rule": "所有面向读者的主题、short_title、for_you_one、for_you、card_stat、kpis、chart 文案必须说聪明朋友聊天式大白话，严禁出现后台目录名、系统状态元字段、技术黑话、emoji 与原始 LaTeX 代码。",
            "banned_examples": ["视觉语法", "视频管线", "挂L4", "LoRA", "算力单元", "CU", "Colab", "Reranker", "bge-m3", "NotebookLM 全套超大杯", "范式", "赋能", "抓手", "闭环", "链路", "非遍历", "颗粒度", "底层逻辑", "正反馈", "兜底", "实测权益", "99-LLM-KB", "状态：待验证", "最后更新：", "关联框架："],
            "check_cmd": f"python3 {SCRIPT_DIR / 'surprise_loop.py'} hygiene-check",
        },
        "slot": slot,
        "used_topics": [r.get("topic") for r in runs if r.get("topic")] + [t for t in (state.get("purged_topics") or []) if t],
        "recent_runs": runs[-6:],
        "user_feedback": fb,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_publish(args: argparse.Namespace) -> int:
    cmd = [sys.executable, str(PUBLISH_SCRIPT)]
    if getattr(args, "stage_only", False):
        cmd.append("--stage-only")
    with box_lock():
        res = subprocess.run(cmd)
    return res.returncode


_HYGIENE_BANNED = (
    "视觉语法", "视频管线", "挂L4", "算力单元", "NotebookLM 全套超大杯", "Reranker", "bge-m3",
    "范式", "赋能", "抓手", "闭环", "链路", "非遍历", "颗粒度", "底层逻辑", "正反馈", "兜底", "实测权益",
    "Highest-Leverage Next Move", "Control Layer", "状态：待验证", "最后更新：", "关联框架：",
    "99-LLM-KB", "81-系统提示词", "知识同步记录", "小雷今晚",
)
_HYGIENE_META_RE = re.compile(r"(?:状态|最后更新|关联框架|来源路径)\s*[:：][^\n；;。]*[；;。\s]*")
_HYGIENE_EMOJI_RE = re.compile("[" + chr(0x1F300) + "-" + chr(0x1FAFF) + chr(0x2600) + "-" + chr(0x27BF) + "]")
_HYGIENE_LATEX_RE = re.compile(re.escape(chr(92)) + "(?:frac|sqrt|sum|times|approx)\\b|" + re.escape(chr(36)) + "[^" + chr(36) + "\n]{1,50}" + re.escape(chr(36)))

def _load_hygiene_mod():
    try:
        sys.path.insert(0, str(SCRIPT_DIR))
        import box_content_hygiene as _h  # type: ignore
        return _h
    except Exception: return None

def sanitize_frontend_text(text: str) -> str:
    s = _HYGIENE_LATEX_RE.sub("", _HYGIENE_EMOJI_RE.sub("", _HYGIENE_META_RE.sub("", str(text or ""))))
    hmod = _load_hygiene_mod()
    if hmod and hasattr(hmod, "clean_human_title"): s = hmod.clean_human_title(s)
    return re.sub(r"\s+", " ", s).strip()

def _extract_visual_texts(vis: dict | None) -> list[tuple[str, str]]:
    if not isinstance(vis, dict): return []
    out = [(k, str(vis[k])) for k in ("short_title", "for_you_one") if vis.get(k)]
    out += [(f"for_you[{i}]", str(x)) for i, x in enumerate(vis.get("for_you") or [])]
    cs, ch = vis.get("card_stat") or {}, vis.get("chart") or {}
    if isinstance(cs, dict) and cs.get("label"): out.append(("card_stat.label", str(cs["label"])))
    out += [(f"kpis[{i}].label", str(kp["label"])) for i, kp in enumerate(vis.get("kpis") or []) if isinstance(kp, dict) and kp.get("label")]
    if isinstance(ch, dict):
        out += [(f"chart.{k}", str(ch[k])) for k in ("title", "footnote") if ch.get(k)]
        out += [(f"chart.items[{i}]", str(it["label"])) for i, it in enumerate(ch.get("items") or []) if isinstance(it, dict) and it.get("label")]
        for i, rw in enumerate(ch.get("rows") or []):
            if isinstance(rw, dict): out += [(f"chart.rows[{i}].L", str(rw.get("left", ""))), (f"chart.rows[{i}].R", str(rw.get("right", "")))]
    return out

def audit_frontend_hygiene(topic: str = "", visual: dict | None = None, note_path: str = "", allow_ai_terms: bool = False) -> dict:
    """Permanent generation-side brake for reader-facing text (jargon, backend meta-tags, emoji & raw LaTeX)."""
    hmod = _load_hygiene_mod()
    if visual is None and note_path:
        fp = Path(note_path) if Path(note_path).is_absolute() else (VAULT_ROOT / note_path)
        m = re.search(r"<!--\s*box-visual:\s*(\{[\s\S]*?\})\s*-->", fp.read_text(encoding="utf-8", errors="replace")) if fp.is_file() else None
        if m:
            try: visual = json.loads(m.group(1))
            except Exception: visual = None
    hits: list[str] = []
    for fname, val in ([("topic", topic)] if topic else []) + _extract_visual_texts(visual):
        if _HYGIENE_EMOJI_RE.search(val): hits.append(f"{fname}:emoji")
        if _HYGIENE_LATEX_RE.search(val): hits.append(f"{fname}:raw_latex")
        hits.extend(f"{fname}:{t}" for t in _HYGIENE_BANNED if t in val)
        if not allow_ai_terms and any(t in val for t in ("LoRA", "Colab", " CU")): hits.append(f"{fname}:backend_gpu_jargon")
        if hmod and hasattr(hmod, "find_jargon_hits"):
            hits.extend(f"{fname}:{j}" for j in hmod.find_jargon_hits(val) if f"{fname}:{j}" not in hits)
        if hmod and hasattr(hmod, "is_backend_noise"):
            noisy, reason = hmod.is_backend_noise(val, path=note_path)
            if noisy: hits.append(f"{fname}:noise({reason})")
    return {"ok": not hits, "hits": hits, "clean_topic": sanitize_frontend_text(topic) if topic else ""}

def cmd_hygiene_check(args: argparse.Namespace) -> int:
    vis_p = Path(args.visuals) if args.visuals else (KIT_DIR / "box_visuals.json")
    issues = {}
    if vis_p.is_file():
        for k, v in json.loads(vis_p.read_text(encoding="utf-8")).items():
            res = audit_frontend_hygiene(visual=v)
            if not res["ok"]: issues[f"R{int(k):02d}"] = res["hits"]
    report = {"visuals_path": str(vis_p), "ok": not issues, "issues": issues}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def cmd_record(args: argparse.Namespace) -> int:
    with box_lock():
        state = load_state()
        hyg = audit_frontend_hygiene(topic=args.topic, note_path=args.note)
        clean_topic = hyg["clean_topic"] or args.topic
        if not hyg["ok"]:
            sys.stderr.write(f"[hygiene-brake] R{args.run:02d} flagged {len(hyg['hits'])} hits: {', '.join(hyg['hits'][:8])}\n")
        entry = {
            "run_number": args.run,
            "timestamp": dt.datetime.now(TZ).isoformat(),
            "day": args.day,
            "slot": args.slot,
            "topic": clean_topic,
            "note_path": args.note,
            "extra_artifact": args.artifact or "",
            "cost_note": args.cost or "",
            "google_service": getattr(args, "service", "") or "",
            "reusable_workflow": getattr(args, "workflow", "") or "",
        }
        runs = state.setdefault("runs", [])
        idx = next((i for i, r in enumerate(runs) if int(r.get("run_number", 0)) == args.run), None)
        if idx is not None:
            runs[idx] = entry
        else:
            runs.append(entry)
        save_state(state)
        print(f"Recorded run #{args.run} [{args.slot}] {args.topic}")
        if not getattr(args, "no_master_sync", False):
            m_res = sync_master_notebook(state, run_numbers=[args.run], auto_label=True)
            print(f"Master notebook sync: added={m_res.get('added')} total_sources={m_res.get('source_count')}")
        fetch_online_feedback(state)
        dd_script = SCRIPT_DIR / "deep_dive_dispatcher.py"
        if dd_script.is_file():
            dd_log = (KIT_DIR / "deep_dive_dispatcher.log").open("ab")
            subprocess.Popen([sys.executable, str(dd_script)], stdout=dd_log, stderr=subprocess.STDOUT, start_new_session=True)
        mid_script = SCRIPT_DIR / "midterm_synthesis.py"
        if mid_script.is_file():
            subprocess.run([sys.executable, str(mid_script), "build-matrix"], capture_output=True, text=True)
            mid_meta_p = KIT_DIR / "midterm_synthesis.json"
            mid_status = ""
            if mid_meta_p.is_file():
                try:
                    mid_status = str(json.loads(mid_meta_p.read_text(encoding="utf-8")).get("status") or "")
                except Exception:
                    pass
            if len(state.get("runs", [])) >= 18 and mid_status not in ("running", "ready"):
                log_f = (KIT_DIR / "midterm_synthesis.log").open("ab")
                subprocess.Popen(
                    [sys.executable, str(mid_script), "run"],
                    stdout=log_f, stderr=subprocess.STDOUT, start_new_session=True,
                )
                print("Triggered Half-Time (#01-#18) cross-episode synthesis in background.")
        anth_script = SCRIPT_DIR / "compile_box_anthology.py"
        max_runs = int(state.get("max_runs", 36))
        continuous = bool(state.get("continuous", False))
        if anth_script.is_file() and len(state.get("runs", [])) >= max_runs:
            if continuous:
                # Continuous 2h mode: refresh anthology without downshifting or disabling the 2h timer
                subprocess.Popen([sys.executable, str(anth_script), "build"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            else:
                receipt_p = KIT_DIR / "downshift_receipt.json"
                if not receipt_p.is_file():
                    alog = (KIT_DIR / "anthology_downshift.log").open("ab")
                    subprocess.Popen(
                        [sys.executable, str(anth_script), "auto-downshift", "--apply"],
                        stdout=alog, stderr=subprocess.STDOUT, start_new_session=True,
                    )
                    print(f"Triggered #{max_runs} finale anthology build & smooth weekly auto-downshift.")
        hk_script = SCRIPT_DIR / "notebook_housekeeper.py"
        if hk_script.is_file() and args.note:
            note_fp = Path(args.note) if Path(args.note).is_absolute() else (VAULT_ROOT / args.note)
            if note_fp.is_file():
                subprocess.run([sys.executable, str(hk_script), "sync-month", "--run", str(args.run), "--note", str(note_fp)], capture_output=True, text=True, timeout=120)
            subprocess.run([sys.executable, str(hk_script), "prune", "--keep-recent", "40", "--max-total", "120", "--apply"], capture_output=True, text=True, timeout=120)
        if not getattr(args, "no_publish", False) and PUBLISH_SCRIPT.exists():
            res = subprocess.run([sys.executable, str(PUBLISH_SCRIPT)], capture_output=True, text=True)
            if res.returncode == 0:
                print(res.stdout.strip())
            else:
                sys.stderr.write(f"[warn] auto-publish failed: {res.stderr.strip()}\n")
    return 0


def cmd_status(_args: argparse.Namespace) -> int:
    state = load_state(); runs = state.get("runs", [])
    print(f"Started : {state['started_at']}\nEnds    : {state['ends_at']}\nTask ID : {state.get('scheduled_task_id') or '(unset)'}\nProgress: {len(runs)} / {state.get('max_runs', 36)} runs")
    for r in runs[-10:]:
        print(f"  #{r['run_number']:02d} [{r['slot']}] {r['day']} | {r['topic']} | {r.get('cost_note', '')}")
    return 0


def cmd_sync_feedback(_args: argparse.Namespace) -> int:
    res = fetch_online_feedback(load_state())
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("source") == "online" else 1


def main() -> int:
    p = argparse.ArgumentParser(prog="surprise_loop")
    sub = p.add_subparsers(dest="cmd", required=True)
    p_init = sub.add_parser("init")
    p_init.add_argument("--hours", type=int, default=72); p_init.add_argument("--max-runs", type=int, default=36); p_init.add_argument("--task-id", default=""); p_init.set_defaults(func=cmd_init)
    p_tid = sub.add_parser("set-task-id"); p_tid.add_argument("task_id"); p_tid.set_defaults(func=cmd_set_task_id)
    sub.add_parser("next").set_defaults(func=cmd_next)
    sub.add_parser("status").set_defaults(func=cmd_status)
    sub.add_parser("sync-feedback").set_defaults(func=cmd_sync_feedback)
    p_hyg = sub.add_parser("hygiene-check"); p_hyg.add_argument("--visuals", default=""); p_hyg.set_defaults(func=cmd_hygiene_check)
    p_sm = sub.add_parser("sync-master"); p_sm.add_argument("--runs", type=int, nargs="*", default=None); p_sm.add_argument("--no-label", action="store_true"); p_sm.set_defaults(func=cmd_sync_master)
    p_pub = sub.add_parser("publish"); p_pub.add_argument("--stage-only", action="store_true"); p_pub.set_defaults(func=cmd_publish)
    p_rec = sub.add_parser("record")
    for fl, kw in (("--run", {"type": int, "required": True}), ("--day", {"required": True}), ("--slot", {"required": True}),
                   ("--topic", {"required": True}), ("--note", {"required": True}), ("--artifact", {"default": ""}),
                   ("--cost", {"default": ""}), ("--service", {"default": ""}), ("--workflow", {"default": ""}),
                   ("--no-master-sync", {"action": "store_true"}), ("--no-publish", {"action": "store_true"})):
        p_rec.add_argument(fl, **kw)
    p_rec.set_defaults(func=cmd_record)
    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
