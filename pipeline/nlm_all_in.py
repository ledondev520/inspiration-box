#!/usr/bin/env python3
"""Full-blast parallel NotebookLM Ultra Studio generator for Inspiration Box (#16-#36).

Launches ALL verified NotebookLM Ultra capabilities concurrently on a single notebook:
  1. Mind Map -> Obsidian 4-layer .canvas
  2. Portrait Detailed Infographic PNG (rotating styles)
  3. Slide Deck -> PDF + editable PPTX + first 3 PNG previews
  4. Native Chinese Podcast Audio (rotating deep-dive/critique/debate/brief) -> MP3 + 30TB Drive
  5. Native Video (rotating 9:16 short / multi-style explainer / Ultra Veo 3 cinematic EN) -> MP4 + Drive
  6. Flashcards (--quantity more, Chinese) -> JSON
  7. Interactive Quiz (--quantity more, Chinese) -> JSON
  8. Report (study-guide/briefing-doc/blog-post) -> Markdown + exported editable Google Docs URL
  9. Data Table -> CSV (+ Sheets export; auto-fallback to multi-source `ask` CSV on v0.8.6 RPC bug)
 10. Auto-labels + suggested follow-up next steps + live Ultra compute usage snapshot
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

VAULT_ROOT = Path(
    os.environ.get(
        "ULTRA_VAULT_ROOT",
        "~/ObsidianVault",
    )
).expanduser()
BOX_FOLDER = VAULT_ROOT / "00-每日惊喜盒"
DRIVE_DIR = "gdrive:ai-workspace/surprise-3day"

AUDIO_FORMATS = ("deep-dive", "debate")
INFOGRAPHIC_STYLES = ("bento-grid", "editorial", "professional", "scientific", "sketch-note")
EXPLAINER_STYLES = ("whiteboard", "retro-print", "watercolor", "paper-craft", "classic", "heritage")
REPORT_FORMATS = ("study-guide", "briefing-doc", "blog-post")
VEO3_RUNS = {1, 7, 13, 18, 24, 30, 35}
HYPERFRAMES_RUNS = {5, 11, 17}


def pick_profile(run_num: int, slot: str) -> dict[str, str]:
    idx = max(0, run_num - 1)
    audio_fmt = AUDIO_FORMATS[idx % len(AUDIO_FORMATS)]
    audio_len = "long" if slot.upper() == "C" else "default"
    info_style = INFOGRAPHIC_STYLES[idx % len(INFOGRAPHIC_STYLES)]
    report_fmt = REPORT_FORMATS[idx % len(REPORT_FORMATS)]
    explainer_style = EXPLAINER_STYLES[idx % len(EXPLAINER_STYLES)]

    if run_num in HYPERFRAMES_RUNS:
        # Keep HyperFrames 1080p benchmark runs' video slot for Cloud Run video; all other 8 NLM artifacts still run.
        video_mode = "skip"
    elif run_num in VEO3_RUNS:
        video_mode = "cinematic"
    elif run_num % 2 == 0:
        video_mode = "short"
    else:
        video_mode = "explainer"

    return {
        "audio_format": audio_fmt,
        "audio_length": audio_len,
        "infographic_style": info_style,
        "report_format": report_fmt,
        "video_mode": video_mode,
        "video_style": explainer_style,
    }


def detect_existing(run_num: int) -> dict[str, str]:
    """Detect already-present real artifacts for run_num so --skip-existing only fills missing items."""
    tag = f"r{run_num:02d}"
    found: dict[str, str] = {}

    def first_match(folder: Path, suffixes: tuple[str, ...], name_must: str = "") -> Path | None:
        if not folder.is_dir():
            return None
        for p in sorted(folder.iterdir()):
            if not p.is_file() or p.stat().st_size < 100:
                continue
            low = p.name.lower()
            if tag not in low or p.suffix.lower() not in suffixes:
                continue
            if name_must and name_must.lower() not in low:
                continue
            return p
        return None

    if p := first_match(BOX_FOLDER, (".canvas",)):
        found["mind_map"] = str(p)
    if p := first_match(BOX_FOLDER / "图卡", (".png", ".jpg", ".jpeg", ".webp"), "信息图"):
        found["infographic"] = str(p)
    pdf_p = first_match(BOX_FOLDER / "图卡", (".pdf",))
    pptx_p = first_match(BOX_FOLDER / "图卡", (".pptx",))
    if pdf_p and pptx_p:
        found["slide_deck"] = f"{pdf_p} | {pptx_p}"
    if p := first_match(BOX_FOLDER / "音频", (".mp3",)):
        found["audio"] = str(p)
    if p := first_match(BOX_FOLDER / "视频", (".mp4",)):
        found["video"] = str(p)
    # Check flashcards and quiz JSONs by schema
    qdir = BOX_FOLDER / "题库"
    if qdir.is_dir():
        for p in sorted(qdir.iterdir()):
            if not p.is_file() or tag not in p.name.lower() or p.suffix.lower() != ".json":
                continue
            try:
                jd = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(jd, dict) and isinstance(jd.get("cards"), list) and len(jd["cards"]) >= 4:
                    found["flashcards"] = str(p)
                if isinstance(jd, dict) and isinstance(jd.get("questions"), list) and len(jd["questions"]) >= 4:
                    found["quiz"] = str(p)
            except Exception:
                pass
    if p := first_match(BOX_FOLDER / "素材", (".csv",)):
        found["data_table"] = str(p)
    return found


def run_cmd(cmd: list[str], timeout: int = 120) -> tuple[int, str, str]:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout}s"
    except Exception as exc:
        return 1, "", str(exc)


def parse_json_maybe(text: str) -> Any:
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", text)
        if m:
            try:
                return json.loads(m.group(1))
            except Exception:
                return None
    return None


def extract_task_id(payload: Any, raw_out: str) -> str:
    if isinstance(payload, dict):
        for k in ("task_id", "artifact_id", "id"):
            val = payload.get(k)
            if isinstance(val, str) and val.strip():
                return val.strip()
        for subk in ("artifact", "result", "data"):
            sub = payload.get(subk)
            if isinstance(sub, dict):
                for k in ("task_id", "artifact_id", "id"):
                    val = sub.get(k)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
    m = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", raw_out or "", re.I)
    return m.group(1) if m else ""


def sanitize_slug(slug: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\s]+', "", slug or "灵感盒").strip(".-_")
    return s[:26] or "灵感盒"


def upload_drive(local_path: Path, remote_name: str) -> str:
    rclone = shutil.which("rclone")
    if not rclone or not local_path.is_file():
        return ""
    remote_spec = f"{DRIVE_DIR}/{remote_name}"
    rc, _, _ = run_cmd([rclone, "copyto", str(local_path), remote_spec], timeout=240)
    if rc != 0:
        return ""
    rc2, out2, _ = run_cmd([rclone, "link", remote_spec], timeout=45)
    if rc2 == 0 and out2.startswith("http"):
        return out2.splitlines()[0].strip()
    return remote_spec


def extract_csv_via_ask(nb_id: str, out_csv: Path) -> tuple[bool, str]:
    prompt = (
        "请基于本笔记本全部已核实真源，输出一张 5 到 6 列、6 到 10 行的中文结构化对比 CSV 数据表。"
        "要求：严格只输出合法 CSV 内容（第一行为表头，逗号分隔，含逗号的单元格用英文双引号包裹），"
        "不要输出任何开场白、代码块标记或额外解释，数字必须来自真源且用大白话表达。"
    )
    rc, out, err = run_cmd(["notebooklm", "ask", prompt, "-n", nb_id, "--json"], timeout=120)
    if rc != 0:
        return False, err or out
    data = parse_json_maybe(out)
    text = ""
    if isinstance(data, dict):
        text = str(data.get("answer") or data.get("response") or data.get("text") or "")
    if not text:
        text = out
    # Strip optional markdown code fences
    text = re.sub(r"^```[a-zA-Z]*\n", "", text.strip())
    text = re.sub(r"\n```$", "", text.strip()).strip()
    lines = [ln for ln in text.splitlines() if "," in ln and not ln.strip().startswith("#")]
    if len(lines) < 3:
        return False, "ask response did not contain valid CSV rows"
    rows = list(csv.reader(io.StringIO("\n".join(lines))))
    rows = [r for r in rows if len(r) >= 3]
    if len(rows) < 3:
        return False, "parsed CSV had fewer than 3 rows"
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(rows)
    return True, f"fallback ask CSV ({len(rows)-1} rows)"


def ensure_mindmap_canvas(nb_id: str, tag: str, slug: str) -> dict[str, Any]:
    out_canvas = BOX_FOLDER / f"{tag}-{slug}-导图.canvas"
    rc, out, err = run_cmd(["notebooklm", "generate", "mind-map", "-n", nb_id, "--json"], timeout=120)
    if rc != 0:
        return {"ok": False, "error": (err or out)[:240]}
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tf:
        mm_tmp = Path(tf.name)
    try:
        rc_dl, out_dl, err_dl = run_cmd(
            ["notebooklm", "download", "mind-map", "--force", str(mm_tmp), "-n", nb_id], timeout=90
        )
        if rc_dl != 0 or not mm_tmp.is_file() or mm_tmp.stat().st_size < 20:
            return {"ok": False, "error": (err_dl or out_dl or "empty mindmap json")[:240]}
        sys.path.insert(0, str(Path.home() / ".ultra-kit"))
        import obs_pipe  # type: ignore

        raw_mm = json.loads(mm_tmp.read_text(encoding="utf-8"))
        canvas = obs_pipe.mindmap_json_to_canvas(raw_mm)
        out_canvas.write_text(json.dumps(canvas, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return {"ok": True, "path": str(out_canvas), "nodes": len(canvas.get("nodes", []))}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:240]}
    finally:
        mm_tmp.unlink(missing_ok=True)


def render_pdf_previews(pdf_path: Path, tag: str, img_dir: Path) -> list[str]:
    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm or not pdf_path.is_file():
        return []
    saved: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        prefix = Path(td) / "slide"
        rc, _, _ = run_cmd([pdftoppm, "-png", "-f", "1", "-l", "3", "-r", "140", str(pdf_path), str(prefix)], timeout=90)
        if rc != 0:
            return []
        pages = sorted(Path(td).glob("slide-*.png"))
        for idx, p in enumerate(pages[:3], 1):
            dst = img_dir / f"{tag}-{idx + 1:02d}-幻灯片第{idx}页.png"
            shutil.copy2(p, dst)
            saved.append(str(dst))
    return saved


def main() -> int:
    ap = argparse.ArgumentParser(description="Launch & collect full NotebookLM Ultra Studio suite in parallel.")
    ap.add_argument("--run", type=int, required=True)
    ap.add_argument("--notebook", required=True)
    ap.add_argument("--slug", required=True)
    ap.add_argument("--slot", default="A")
    ap.add_argument("--audio-format", default="")
    ap.add_argument("--audio-length", default="")
    ap.add_argument("--video-mode", default="")
    ap.add_argument("--video-style", default="")
    ap.add_argument("--infographic-style", default="")
    ap.add_argument("--report-format", default="")
    ap.add_argument("--skip-existing", action="store_true", help="Keep already-present valid artifacts and only generate missing ones")
    ap.add_argument("--max-wait", type=int, default=0, help="Override max poll seconds (default: 1200 standard, 2700 cinematic)")
    args = ap.parse_args()

    t0 = time.monotonic()
    tag = f"R{args.run:02d}"
    slug = sanitize_slug(args.slug)
    nb_id = args.notebook.strip()
    prof = pick_profile(args.run, args.slot)
    if args.audio_format:
        prof["audio_format"] = args.audio_format
    if args.audio_length:
        prof["audio_length"] = args.audio_length
    if args.video_mode:
        prof["video_mode"] = args.video_mode
    if args.video_style:
        prof["video_style"] = args.video_style
    if args.infographic_style:
        prof["infographic_style"] = args.infographic_style
    if args.report_format:
        prof["report_format"] = args.report_format

    for sub in ("图卡", "音频", "视频", "题库", "素材"):
        (BOX_FOLDER / sub).mkdir(parents=True, exist_ok=True)

    # Ensure global output language is Simplified Chinese so flashcards/quiz default to Chinese
    run_cmd(["notebooklm", "language", "set", "zh_Hans"], timeout=30)

    existing = detect_existing(args.run) if args.skip_existing else {}

    results: dict[str, Any] = {
        "run_number": args.run,
        "notebook_id": nb_id,
        "notebook_url": f"https://notebooklm.google.com/notebook/{nb_id}",
        "profile": prof,
        "artifacts": {},
        "urls": {},
        "errors": {},
    }

    # 1. Mind Map (fast synchronous call -> .canvas)
    if "mind_map" in existing:
        results["artifacts"]["mind_map"] = {"ok": True, "skipped": True, "path": existing["mind_map"]}
    else:
        results["artifacts"]["mind_map"] = ensure_mindmap_canvas(nb_id, tag, slug)

    # Check live 5-hour Studio window using real per-action costs so Ultra 20x (~0.5%/item) runs full 9/9
    # while low-quota accounts still reserve native podcast first.
    rem_5h = 100.0
    audio_cost_pct = 1.0
    slides_cost_pct = 1.0
    video_cost_pct = 1.0
    audio_has_imm = True
    slides_has_imm = True
    video_has_imm = True
    audio_deferred_rem = 0
    try:
        rc_q, out_q, _ = run_cmd(["notebooklm", "usage", "--json"], timeout=25)
        if rc_q == 0 and out_q:
            ud = parse_json_maybe(out_q) or {}
            for w in (ud.get("windows") or []):
                if isinstance(w, dict) and w.get("kind") == "five_hour" and w.get("remaining_percent") is not None:
                    rem_5h = float(w["remaining_percent"])
                    break
            vid_kind = "shorts_video" if prof["video_mode"] == "short" else "video_overview"
            for act in (ud.get("actions") or []):
                if not isinstance(act, dict):
                    continue
                ak = act.get("kind")
                if ak == "audio_overview":
                    if act.get("estimated_cost_percent") is not None:
                        audio_cost_pct = float(act["estimated_cost_percent"])
                    if act.get("has_sufficient_quota") is not None:
                        audio_has_imm = bool(act["has_sufficient_quota"])
                    audio_deferred_rem = int(act.get("remaining_deferred_artifact_generations") or 0)
                elif ak == "slides":
                    if act.get("estimated_cost_percent") is not None:
                        slides_cost_pct = float(act["estimated_cost_percent"])
                    if act.get("has_sufficient_quota") is not None:
                        slides_has_imm = bool(act["has_sufficient_quota"])
                elif ak == vid_kind:
                    if act.get("estimated_cost_percent") is not None:
                        video_cost_pct = float(act["estimated_cost_percent"])
                    if act.get("has_sufficient_quota") is not None:
                        video_has_imm = bool(act["has_sufficient_quota"])
    except Exception:
        pass
    rem_after_audio = rem_5h - (0.0 if ("audio" in existing or not audio_has_imm) else audio_cost_pct)
    allow_video = video_has_imm and (rem_after_audio >= video_cost_pct + 2.0)
    rem_after_vid = rem_after_audio - (video_cost_pct if allow_video else 0.0)
    allow_slides = slides_has_imm and (rem_after_vid >= slides_cost_pct + 2.0)
    use_audio_later = (not audio_has_imm) and (audio_deferred_rem > 0)
    results["quota_guard"] = {
        "five_hour_remaining_pct": round(rem_5h, 2),
        "audio_cost_pct": round(audio_cost_pct, 3),
        "slides_cost_pct": round(slides_cost_pct, 3),
        "video_cost_pct": round(video_cost_pct, 3),
        "audio_has_immediate": audio_has_imm,
        "audio_deferred_remaining": audio_deferred_rem,
        "audio_use_later": use_audio_later,
        "allow_slides": allow_slides,
        "allow_video": allow_video,
    }

    audio_cmd = [
        "notebooklm", "generate", "audio",
        "全中文自然口语双人对话，像两个懂行的聪明朋友聊天，直接讲实测数字、反常识结论和怎么用，绝不念PPT、不做一分钟速览、不堆黑话",
        "-n", nb_id, "--format", prof["audio_format"], "--length", prof["audio_length"],
        "--language", "zh_Hans", "--no-wait",
    ]
    if use_audio_later:
        audio_cmd.extend(["--later", "--json"])
    else:
        audio_cmd.extend(["--retry", "2", "--json"])

    # 2. Fire async Studio artifacts concurrently (--no-wait), ALWAYS launching native podcast FIRST
    jobs_spec: list[tuple[str, list[str]]] = [
        ("audio", audio_cmd),
        (
            "infographic",
            [
                "notebooklm", "generate", "infographic",
                "全中文大白话高清竖屏一图看懂：提炼核心结论、3组关键实测数字、实操步骤与避坑清单，字迹清晰、白天亮色清爽风格",
                "-n", nb_id, "--orientation", "portrait", "--detail", "detailed",
                "--style", prof["infographic_style"], "--language", "zh_Hans",
                "--no-wait", "--retry", "2", "--json",
            ],
        ),
        (
            "flashcards",
            [
                "notebooklm", "generate", "flashcards",
                "全中文大白话手机翻牌闪卡：正面是一针见血的实战问题，背面给明确结论+具体数字+可执行动作，严禁使用LaTeX公式代码",
                "-n", nb_id, "--quantity", "more", "--difficulty", "medium",
                "--no-wait", "--retry", "2", "--json",
            ],
        ),
        (
            "quiz",
            [
                "notebooklm", "generate", "quiz",
                "全中文大白话实战场景自测题：侧重真实决策、数字判断与常见踩坑识别，选项简洁有解析，严禁LaTeX公式代码",
                "-n", nb_id, "--quantity", "more", "--difficulty", "medium",
                "--no-wait", "--retry", "2", "--json",
            ],
        ),
        (
            "report",
            [
                "notebooklm", "generate", "report",
                "--format", prof["report_format"],
                "--append", "全程简体中文大白话，先给结论和可执行清单，再给真源数字与反例边界，严禁emoji与LaTeX代码",
                "-n", nb_id, "--language", "zh_Hans", "--no-wait", "--retry", "2", "--json",
            ],
        ),
        (
            "data_table",
            [
                "notebooklm", "generate", "data-table",
                "全中文结构化对照大表：对比核心方案、实测数据、适用场景、成本与主要坑点",
                "-n", nb_id, "--language", "zh_Hans", "--no-wait", "--retry", "1", "--json",
            ],
        ),
    ]
    if allow_slides:
        jobs_spec.append((
            "slide_deck",
            [
                "notebooklm", "generate", "slide-deck",
                "全中文大白话精炼演讲幻灯片：每页少字多数据对比，讲清能帮你做什么、实测数据、怎么落地和避坑点",
                "-n", nb_id, "--format", "presenter", "--length", "default",
                "--language", "zh_Hans", "--no-wait", "--retry", "2", "--json",
            ],
        ))
    else:
        results["artifacts"]["slide_deck"] = {"ok": False, "skipped_quota": True, "reason": f"5h_rem={rem_5h:.1f}%"}

    if not allow_video:
        results["artifacts"]["video"] = {"ok": False, "skipped_quota": True, "reason": f"5h_rem={rem_5h:.1f}% run={args.run}"}
    elif prof["video_mode"] == "short":
        jobs_spec.append((
            "video",
            [
                "notebooklm", "generate", "video",
                "全中文节奏明快的9:16手机竖屏速览短片：开场3秒抛反常识结论，用关键数字和具体动作收尾",
                "-n", nb_id, "--format", "short", "--language", "zh_Hans",
                "--no-wait", "--retry", "2", "--json",
            ],
        ))
    elif prof["video_mode"] == "explainer":
        jobs_spec.append((
            "video",
            [
                "notebooklm", "generate", "video",
                "全中文大白话拆解讲解视频：结构清晰、用数据和案例讲透底层机制和实操方法",
                "-n", nb_id, "--format", "explainer", "--style", prof["video_style"],
                "--language", "zh_Hans", "--no-wait", "--retry", "2", "--json",
            ],
        ))
    elif prof["video_mode"] == "cinematic":
        jobs_spec.append((
            "video",
            [
                "notebooklm", "generate", "cinematic-video",
                "Sharp, concrete documentary breakdown grounded strictly in the sources' empirical findings, numbers, and real-world trade-offs",
                "-n", nb_id, "--language", "en", "--no-wait", "--retry", "2", "--json",
            ],
        ))

    pending: dict[str, str] = {}
    for key, cmd in jobs_spec:
        if key in existing:
            results["artifacts"][key] = {"ok": True, "skipped": True, "path": existing[key]}
            continue
        rc, out, err = run_cmd(cmd, timeout=90)
        payload = parse_json_maybe(out)
        aid = extract_task_id(payload, out)
        if rc == 0 and aid:
            if key == "audio" and use_audio_later:
                results["artifacts"][key] = {"id": aid, "status": "deferred_later", "note": "queued via --later for auto-harvest"}
            else:
                pending[key] = aid
                results["artifacts"][key] = {"id": aid, "status": "queued"}
        elif key == "audio" and not use_audio_later and audio_deferred_rem > 0:
            later_cmd = [c for c in cmd if c not in ("--retry", "2")]
            later_cmd.insert(-1, "--later")
            rc_l, out_l, err_l = run_cmd(later_cmd, timeout=45)
            aid_l = extract_task_id(parse_json_maybe(out_l), out_l)
            if rc_l == 0 and aid_l:
                results["artifacts"][key] = {"id": aid_l, "status": "deferred_later", "note": "fallback queued via --later for auto-harvest"}
            else:
                msg = (err_l or out_l or err or out or f"exit {rc}")[:240]
                results["errors"][key] = f"launch failed: {msg}"
                results["artifacts"][key] = {"ok": False, "error": msg}
        else:
            msg = (err or out or f"exit {rc}")[:240]
            results["errors"][key] = f"launch failed: {msg}"
            results["artifacts"][key] = {"ok": False, "error": msg}

    # Immediate fallback if data_table failed at launch (known v0.8.6 RPC rpc_code=3)
    if "data_table" not in pending and "data_table" not in existing:
        csv_path = BOX_FOLDER / "素材" / f"{tag}-NotebookLM对照表.csv"
        ok_fb, note_fb = extract_csv_via_ask(nb_id, csv_path)
        if ok_fb:
            results["artifacts"]["data_table"] = {"ok": True, "path": str(csv_path), "note": note_fb}
            results["errors"].pop("data_table", None)

    # 3. Unified concurrent poll loop; download/postprocess artifacts in parallel while polling remaining jobs
    is_cinematic = prof["video_mode"] == "cinematic" and "video" in pending
    max_wait = args.max_wait or (2700 if is_cinematic else 1200)
    poll_start = time.monotonic()
    results_lock = threading.Lock()

    def _faststart_mp4(mp4_path: Path) -> None:
        try:
            sdir = str(Path(__file__).resolve().parent)
            if sdir not in sys.path:
                sys.path.insert(0, sdir)
            import publish_precompute  # type: ignore
            publish_precompute.ensure_mp4_faststart(mp4_path)
        except Exception:
            pass

    def _set_art(key: str, val: dict[str, Any], err_msg: str | None = None, url_kv: tuple[str, str] | None = None) -> None:
        with results_lock:
            results["artifacts"][key] = val
            if err_msg is not None:
                results["errors"][key] = err_msg
            if url_kv is not None and url_kv[1]:
                results["urls"][url_kv[0]] = url_kv[1]

    def collect_one(key: str, aid: str) -> None:
        if key == "infographic":
            dst = BOX_FOLDER / "图卡" / f"{tag}-01-NotebookLM竖屏信息图.png"
            rc, out, err = run_cmd(["notebooklm", "download", "infographic", "-n", nb_id, "-a", aid, "--force", str(dst)], timeout=120)
            if rc == 0 and dst.is_file():
                _set_art(key, {"ok": True, "id": aid, "path": str(dst), "bytes": dst.stat().st_size})
            else:
                em = (err or out)[:240]
                _set_art(key, {"ok": False, "id": aid, "error": em}, err_msg=em)

        elif key == "slide_deck":
            pdf_dst = BOX_FOLDER / "图卡" / f"{tag}-NotebookLM幻灯片.pdf"
            pptx_dst = BOX_FOLDER / "图卡" / f"{tag}-NotebookLM幻灯片.pptx"
            rc_pdf, _, err_pdf = run_cmd(["notebooklm", "download", "slide-deck", "-n", nb_id, "-a", aid, "--format", "pdf", "--force", str(pdf_dst)], timeout=150)
            rc_pptx, _, err_pptx = run_cmd(["notebooklm", "download", "slide-deck", "-n", nb_id, "-a", aid, "--format", "pptx", "--force", str(pptx_dst)], timeout=150)
            previews = render_pdf_previews(pdf_dst, tag, BOX_FOLDER / "图卡") if (rc_pdf == 0 and pdf_dst.is_file()) else []
            ok_any = (rc_pdf == 0 and pdf_dst.is_file()) or (rc_pptx == 0 and pptx_dst.is_file())
            _set_art(
                key,
                {
                    "ok": ok_any, "id": aid,
                    "pdf": str(pdf_dst) if pdf_dst.is_file() else "",
                    "pptx": str(pptx_dst) if pptx_dst.is_file() else "",
                    "previews": previews,
                },
                err_msg=(None if ok_any else f"pdf={err_pdf[:100]} pptx={err_pptx[:100]}"),
            )

        elif key == "audio":
            mp3_dst = BOX_FOLDER / "音频" / f"{tag}-{slug}-播客.mp3"
            with tempfile.NamedTemporaryFile(suffix=".m4a", delete=False) as tf:
                raw_audio = Path(tf.name)
            try:
                rc, out, err = run_cmd(["notebooklm", "download", "audio", "-n", nb_id, "-a", aid, "--force", str(raw_audio)], timeout=180)
                ffmpeg = shutil.which("ffmpeg")
                if rc == 0 and raw_audio.is_file() and raw_audio.stat().st_size > 1024 and ffmpeg:
                    rc2, _, err2 = run_cmd([ffmpeg, "-y", "-i", str(raw_audio), "-vn", "-ac", "1", "-ar", "24000", "-codec:a", "libmp3lame", "-b:a", "64k", str(mp3_dst)], timeout=180)
                    if rc2 == 0 and mp3_dst.is_file():
                        durl = upload_drive(mp3_dst, mp3_dst.name)
                        _set_art(
                            key,
                            {"ok": True, "id": aid, "format": prof["audio_format"], "path": str(mp3_dst), "bytes": mp3_dst.stat().st_size, "drive_url": durl},
                            url_kv=("audio_drive", durl),
                        )
                    else:
                        em = f"ffmpeg failed: {err2[:180]}"
                        _set_art(key, {"ok": False, "id": aid, "error": em}, err_msg=em)
                else:
                    em = (err or out or "download empty")[:240]
                    _set_art(key, {"ok": False, "id": aid, "error": em}, err_msg=em)
            finally:
                raw_audio.unlink(missing_ok=True)

        elif key == "video":
            mp4_dst = BOX_FOLDER / "视频" / f"{tag}-video.mp4"
            rc, out, err = run_cmd(["notebooklm", "download", "video", "-n", nb_id, "-a", aid, "--force", str(mp4_dst)], timeout=300)
            if rc == 0 and mp4_dst.is_file() and mp4_dst.stat().st_size > 4096:
                _faststart_mp4(mp4_dst)
                durl = upload_drive(mp4_dst, f"{tag}-video.mp4")
                _set_art(
                    key,
                    {"ok": True, "id": aid, "mode": prof["video_mode"], "path": str(mp4_dst), "bytes": mp4_dst.stat().st_size, "drive_url": durl},
                    url_kv=("video_drive", durl),
                )
            else:
                em = (err or out or "video download failed")[:240]
                _set_art(key, {"ok": False, "id": aid, "error": em}, err_msg=em)

        elif key == "flashcards":
            dst = BOX_FOLDER / "题库" / f"{tag}-flashcards.json"
            rc, out, err = run_cmd(["notebooklm", "download", "flashcards", "-n", nb_id, "-a", aid, "--format", "json", "--force", str(dst)], timeout=120)
            if rc == 0 and dst.is_file():
                try:
                    n_cards = len((json.loads(dst.read_text(encoding="utf-8")) or {}).get("cards", []))
                except Exception:
                    n_cards = 0
                _set_art(key, {"ok": True, "id": aid, "path": str(dst), "count": n_cards})
            else:
                em = (err or out)[:240]
                _set_art(key, {"ok": False, "id": aid, "error": em}, err_msg=em)

        elif key == "quiz":
            dst = BOX_FOLDER / "题库" / f"{tag}-quiz.json"
            rc, out, err = run_cmd(["notebooklm", "download", "quiz", "-n", nb_id, "-a", aid, "--format", "json", "--force", str(dst)], timeout=120)
            if rc == 0 and dst.is_file():
                try:
                    n_q = len((json.loads(dst.read_text(encoding="utf-8")) or {}).get("questions", []))
                except Exception:
                    n_q = 0
                _set_art(key, {"ok": True, "id": aid, "path": str(dst), "count": n_q})
            else:
                em = (err or out)[:240]
                _set_art(key, {"ok": False, "id": aid, "error": em}, err_msg=em)

        elif key == "report":
            md_dst = BOX_FOLDER / "素材" / f"{tag}-NotebookLM报告.md"
            rc, out, err = run_cmd(["notebooklm", "download", "report", "-n", nb_id, "-a", aid, "--force", str(md_dst)], timeout=120)
            docs_url = ""
            rc_ex, out_ex, _ = run_cmd(
                ["notebooklm", "artifact", "export", aid, "-n", nb_id, "--type", "docs", "--title", f"灵感盒 #{args.run:02d} · {slug}", "--json"],
                timeout=90,
            )
            if rc_ex == 0:
                ex_data = parse_json_maybe(out_ex)
                ex_raw = json.dumps(ex_data, ensure_ascii=False) if ex_data else out_ex
                m_doc = re.search(r"https://docs\.google\.com/document/d/[a-zA-Z0-9_-]+", ex_raw)
                if m_doc:
                    docs_url = m_doc.group(0)
            _set_art(
                key,
                {
                    "ok": (rc == 0 and md_dst.is_file()) or bool(docs_url),
                    "id": aid, "format": prof["report_format"],
                    "path": str(md_dst) if md_dst.is_file() else "",
                    "docs_url": docs_url,
                },
                url_kv=("docs_url", docs_url),
            )

        elif key == "data_table":
            csv_dst = BOX_FOLDER / "素材" / f"{tag}-NotebookLM对照表.csv"
            rc, out, err = run_cmd(["notebooklm", "download", "data-table", "-n", nb_id, "-a", aid, "--force", str(csv_dst)], timeout=120)
            sheets_url = ""
            if rc == 0 and csv_dst.is_file() and csv_dst.stat().st_size > 20:
                rc_ex, out_ex, _ = run_cmd(
                    ["notebooklm", "artifact", "export", aid, "-n", nb_id, "--type", "sheets", "--title", f"灵感盒 #{args.run:02d} · {slug} 对照表", "--json"],
                    timeout=90,
                )
                if rc_ex == 0:
                    m_sh = re.search(r"https://docs\.google\.com/spreadsheets/d/[a-zA-Z0-9_-]+", out_ex)
                    if m_sh:
                        sheets_url = m_sh.group(0)
                _set_art(key, {"ok": True, "id": aid, "path": str(csv_dst), "sheets_url": sheets_url}, url_kv=("sheets_url", sheets_url))
            else:
                ok_fb, note_fb = extract_csv_via_ask(nb_id, csv_dst)
                _set_art(key, {"ok": ok_fb, "id": aid, "path": str(csv_dst) if ok_fb else "", "note": note_fb})

    with ThreadPoolExecutor(max_workers=3) as collect_pool:
        collect_futs = []
        while pending and (time.monotonic() - poll_start) < max_wait:
            time.sleep(12)
            rc_ls, out_ls, _ = run_cmd(["notebooklm", "artifact", "list", "-n", nb_id, "--json"], timeout=45)
            if rc_ls != 0:
                continue
            ls_data = parse_json_maybe(out_ls) or {}
            by_id = {str(a.get("id")): a for a in (ls_data.get("artifacts") or []) if isinstance(a, dict)}
            for key in list(pending.keys()):
                aid = pending[key]
                art = by_id.get(aid)
                if not art:
                    continue
                st = str(art.get("status", "")).lower()
                st_id = art.get("status_id")
                if st == "completed" or st_id == 3:
                    pending.pop(key, None)
                    collect_futs.append((key, collect_pool.submit(collect_one, key, aid)))
                elif st in ("failed", "error", "cancelled") or st_id in (4, 5):
                    pending.pop(key, None)
                    if key == "data_table":
                        csv_dst = BOX_FOLDER / "素材" / f"{tag}-NotebookLM对照表.csv"
                        ok_fb, note_fb = extract_csv_via_ask(nb_id, csv_dst)
                        _set_art(key, {"ok": ok_fb, "id": aid, "path": str(csv_dst) if ok_fb else "", "note": note_fb})
                    else:
                        em = f"server status={st} (id={st_id})"
                        _set_art(key, {"ok": False, "id": aid, "error": em}, err_msg=em)
        for key, fut in collect_futs:
            try:
                fut.result()
            except Exception as exc:
                em = f"collect_one failed: {str(exc)[:180]}"
                _set_art(key, {"ok": False, "error": em}, err_msg=em)

    # Handle any remaining timeouts cleanly
    for key, aid in list(pending.items()):
        if key == "data_table":
            csv_dst = BOX_FOLDER / "素材" / f"{tag}-NotebookLM对照表.csv"
            ok_fb, note_fb = extract_csv_via_ask(nb_id, csv_dst)
            results["artifacts"][key] = {"ok": ok_fb, "id": aid, "path": str(csv_dst) if ok_fb else "", "note": note_fb}
        else:
            results["errors"][key] = f"still pending after {max_wait}s (id={aid})"
            results["artifacts"][key] = {"ok": False, "id": aid, "error": results["errors"][key]}

    # 4. Auto-label sources & fetch follow-up suggestions + live usage snapshot
    run_cmd(["notebooklm", "label", "generate", "-n", nb_id, "--scope", "unlabeled"], timeout=45)
    rc_sug, out_sug, _ = run_cmd(["notebooklm", "suggest-next-steps", "-n", nb_id, "--json"], timeout=45)
    if rc_sug == 0:
        sug_data = parse_json_maybe(out_sug)
        if sug_data:
            results["next_steps"] = sug_data
    rc_u, out_u, _ = run_cmd(["notebooklm", "usage", "--json"], timeout=30)
    if rc_u == 0:
        u_data = parse_json_maybe(out_u)
        if isinstance(u_data, dict):
            results["usage_windows"] = u_data.get("windows", [])

    results["elapsed_sec"] = round(time.monotonic() - t0, 1)
    ok_count = sum(1 for v in results["artifacts"].values() if isinstance(v, dict) and v.get("ok"))
    results["summary"] = f"{ok_count}/{len(results['artifacts'])} artifacts collected in {results['elapsed_sec']}s"
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0 if ok_count >= 5 else 1


if __name__ == "__main__":
    sys.exit(main())
