#!/usr/bin/env python3
"""Harvest completed NotebookLM native podcasts and gently backfill missing ones for Inspiration Box.

Why:
  When NotebookLM's 5-hour immediate quota is tight, `nlm_all_in.py` queues the native Chinese
  dual-host podcast in NotebookLM's deferred queue while the cycle publishes a temporary 1-3 min
  editorial TTS fallback. Once NotebookLM finishes rendering 15-60 min later, this script:
    1. Downloads completed native Audio Overviews (0 quota cost), transcodes to 64kbps mono MP3,
       archives the short editorial fallback, and triggers `publish_box.py` so the web station
       upgrades seamlessly to the full 10-20 min NotebookLM podcast.
    2. Optionally queues up to `--queue-missing N` newest short-audio episodes that have no
       NotebookLM Audio artifact yet (using deferred slots or surplus quota without starving
       the next cycle).
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
KIT_DIR = Path(os.environ.get("ULTRA_KIT_HOME", "/var/lib/ultra-runner")).expanduser()
VAULT_ROOT = Path(os.environ.get("ULTRA_VAULT_ROOT", str(KIT_DIR / "vault"))).expanduser()
BOX_FOLDER = VAULT_ROOT / "00-每日惊喜盒"
AUDIO_DIR = BOX_FOLDER / "音频"
MANIFEST_PATH = Path(os.environ.get("BOX_MANIFEST_PATH", "/var/lib/surprise-box/published/manifest.json"))
DRIVE_DIR = os.environ.get("SBOX_DRIVE_DIR", "gdrive:ai-workspace/surprise-3day")

AUDIO_FORMATS = ("deep-dive", "debate")
EDITORIAL_TOKENS = ("编辑", "听读", "朗读", "讲读", "讲解视频原声", "配乐")
PODCAST_PROMPT = (
    "全中文自然口语双人深度对话，像两个懂行的聪明朋友聊天，把真源里的实测数字、"
    "反常识结论、真实边界和怎么用彻底讲透，绝不念PPT、不做一分钟速览、不堆黑话。"
)


def run_cmd(cmd: list[str], timeout: int = 120) -> tuple[int, str, str]:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return res.returncode, (res.stdout or "").strip(), (res.stderr or "").strip()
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


def probe_dur(path: Path) -> int:
    if not path.is_file():
        return 0
    rc, out, _ = run_cmd(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        timeout=20,
    )
    try:
        return int(round(float(out))) if rc == 0 and out else 0
    except Exception:
        return 0


def sanitize_slug(text: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\s]+', "", text or "播客").strip(".-_")
    return s[:22] or "播客"


def is_editorial_name(name: str) -> bool:
    low = (name or "").lower()
    return any(tok in low for tok in EDITORIAL_TOKENS)


def needs_native_podcast(item: dict[str, Any], min_sec: int = 300) -> bool:
    aud = item.get("audio")
    if not isinstance(aud, dict):
        return True
    dur = int(aud.get("duration_sec") or 0)
    name = str(aud.get("name") or "")
    if dur < min_sec:
        return True
    if is_editorial_name(name) and dur < 480:
        return True
    return False


def upload_drive(local_path: Path, remote_name: str) -> str:
    rclone = shutil.which("rclone")
    if not rclone or not local_path.is_file():
        return ""
    remote_spec = f"{DRIVE_DIR}/{remote_name}"
    rc, _, _ = run_cmd([rclone, "copyto", str(local_path), remote_spec], timeout=240)
    if rc != 0:
        return ""
    rc2, out2, _ = run_cmd([rclone, "link", remote_spec], timeout=45)
    return out2.splitlines()[0].strip() if rc2 == 0 and out2.startswith("http") else remote_spec


def get_audio_quota() -> tuple[float, bool, int]:
    """Return (five_hour_remaining_pct, audio_has_immediate_quota, deferred_slots_remaining)."""
    rc, out, _ = run_cmd(["notebooklm", "usage", "--json"], timeout=25)
    if rc != 0 or not out:
        return 0.0, False, 0
    ud = parse_json_maybe(out) or {}
    rem_5h = 0.0
    for w in (ud.get("windows") or []):
        if isinstance(w, dict) and w.get("kind") == "five_hour" and w.get("remaining_percent") is not None:
            rem_5h = float(w["remaining_percent"])
            break
    has_imm, deferred = False, 0
    for act in (ud.get("actions") or []):
        if isinstance(act, dict) and act.get("kind") == "audio_overview":
            has_imm = bool(act.get("has_sufficient_quota"))
            deferred = int(act.get("remaining_deferred_artifact_generations") or 0)
            break
    return rem_5h, has_imm, deferred


def archive_editorial_fallbacks(run_num: int, keep_path: Path) -> list[str]:
    archived: list[str] = []
    pat = re.compile(rf"^r0*{run_num}(?:[^0-9]|$)", re.I)
    bak_dir = AUDIO_DIR / "_editorial_fallback_bak"
    for p in sorted(AUDIO_DIR.iterdir()):
        if not p.is_file() or p == keep_path or p.suffix.lower() != ".mp3":
            continue
        if not pat.match(p.name) or "clip" in p.stem.lower():
            continue
        if is_editorial_name(p.name) or probe_dur(p) < 240:
            bak_dir.mkdir(parents=True, exist_ok=True)
            dst = bak_dir / p.name
            shutil.move(str(p), str(dst))
            archived.append(p.name)
    return archived


LEGACY_PROFILE = os.environ.get("BOX_NLM_LEGACY_PROFILE", "").strip()


def _nlm_cmd(base_args: list[str], profile: str = "") -> list[str]:
    return ["notebooklm", "-p", profile, *base_args] if profile else ["notebooklm", *base_args]


def harvest_completed_audio(run_num: int, nb_id: str, aid: str, title: str, prev_dur: int, profile: str = "") -> dict[str, Any]:
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    slug = sanitize_slug(title)
    out_mp3 = AUDIO_DIR / f"R{run_num:02d}-{slug}-nlm-播客.mp3"
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"ok": False, "run": run_num, "error": "ffmpeg missing"}

    with tempfile.NamedTemporaryFile(suffix=".m4a", delete=False) as tf:
        raw_p = Path(tf.name)
    tmp_mp3 = out_mp3.with_suffix(".tmp.mp3")
    try:
        rc, out, err = run_cmd(
            _nlm_cmd(["download", "audio", "-n", nb_id, "-a", aid, "--force", str(raw_p)], profile),
            timeout=240,
        )
        if rc != 0 or not raw_p.is_file() or raw_p.stat().st_size < 20_000:
            return {"ok": False, "run": run_num, "error": f"download failed: {(err or out)[:180]}"}
        rc2, _, err2 = run_cmd(
            [ffmpeg, "-y", "-v", "error", "-i", str(raw_p), "-vn", "-ac", "1", "-ar", "24000", "-codec:a", "libmp3lame", "-b:a", "64k", str(tmp_mp3)],
            timeout=240,
        )
        if rc2 != 0 or not tmp_mp3.is_file() or tmp_mp3.stat().st_size < 20_000:
            return {"ok": False, "run": run_num, "error": f"ffmpeg failed: {err2[:180]}"}
        new_dur = probe_dur(tmp_mp3)
        if new_dur < 180 or (prev_dur >= 240 and new_dur <= prev_dur + 30):
            tmp_mp3.unlink(missing_ok=True)
            return {"ok": False, "run": run_num, "skipped": f"downloaded audio not longer ({new_dur}s vs {prev_dur}s)"}
        os.replace(tmp_mp3, out_mp3)
        archived = archive_editorial_fallbacks(run_num, out_mp3)
        durl = upload_drive(out_mp3, out_mp3.name)
        return {
            "ok": True,
            "run": run_num,
            "artifact_id": aid,
            "title": title,
            "prev_dur_sec": prev_dur,
            "new_dur_sec": new_dur,
            "bytes": out_mp3.stat().st_size,
            "path": str(out_mp3),
            "archived_fallbacks": archived,
            "drive_url": durl,
        }
    finally:
        raw_p.unlink(missing_ok=True)
        tmp_mp3.unlink(missing_ok=True)


def _load_candidate_items() -> tuple[list[dict[str, Any]], bool]:
    """Prefer lightweight feed.json (~50 KB) over monolithic manifest.json (~1.8 MB)."""
    feed_path = MANIFEST_PATH.with_name("feed.json")
    use_feed = False
    if feed_path.is_file():
        if not MANIFEST_PATH.is_file():
            use_feed = True
        else:
            try:
                use_feed = feed_path.stat().st_mtime_ns >= MANIFEST_PATH.stat().st_mtime_ns
            except Exception:
                use_feed = False
    src = feed_path if use_feed else MANIFEST_PATH
    if not src.is_file():
        return [], False
    mf = json.loads(src.read_text(encoding="utf-8"))
    items = sorted((mf.get("items") or []), key=lambda x: int(x.get("run_number") or 0), reverse=True)
    return items, True


def _resolve_notebook_id(it: dict[str, Any], rn: int, manifest_by_run: dict[str, Any]) -> str:
    nb = it.get("notebook")
    if isinstance(nb, dict) and nb.get("id"):
        return str(nb["id"])
    detail_path = MANIFEST_PATH.parent / "items" / f"r{rn:02d}.json"
    if detail_path.is_file():
        try:
            d = json.loads(detail_path.read_text(encoding="utf-8"))
            dnb = d.get("notebook") if isinstance(d, dict) else None
            if isinstance(dnb, dict) and dnb.get("id"):
                return str(dnb["id"])
        except Exception:
            pass
    if "items_map" not in manifest_by_run:
        imap: dict[int, dict[str, Any]] = {}
        if MANIFEST_PATH.is_file():
            try:
                mf = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
                for row in (mf.get("items") or []):
                    if isinstance(row, dict) and row.get("run_number"):
                        imap[int(row["run_number"])] = row
            except Exception:
                pass
        manifest_by_run["items_map"] = imap
    m_it = manifest_by_run["items_map"].get(rn) or {}
    mnb = m_it.get("notebook")
    return str(mnb.get("id") or "") if isinstance(mnb, dict) else ""


def _probe_candidate(rn: int, nb_id: str) -> tuple[int, str, str, str]:
    used_prof = ""
    rc, out, err = run_cmd(_nlm_cmd(["artifact", "list", "-n", nb_id, "--json"]), timeout=35)
    if rc != 0 and LEGACY_PROFILE:
        rc2, out2, err2 = run_cmd(_nlm_cmd(["artifact", "list", "-n", nb_id, "--json"], LEGACY_PROFILE), timeout=35)
        if rc2 == 0:
            rc, out, err, used_prof = rc2, out2, err2, LEGACY_PROFILE
    return rc, out, err, used_prof


def run_harvest(
    *,
    lookback: int = 35,
    only_runs: set[int] | None = None,
    queue_missing: int = 0,
    republish: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    items, found = _load_candidate_items()
    if not found:
        return {"ok": False, "error": f"manifest missing: {MANIFEST_PATH}"}
    if only_runs:
        candidates = [it for it in items if int(it.get("run_number") or 0) in only_runs]
    else:
        candidates = [it for it in items[:lookback] if needs_native_podcast(it)]

    harvested: list[dict[str, Any]] = []
    queued: list[dict[str, Any]] = []
    already_pending: list[int] = []
    missing_pool: list[tuple[int, str, str]] = []
    errors: list[dict[str, Any]] = []

    manifest_cache: dict[str, Any] = {}
    probe_targets: list[tuple[dict[str, Any], int, str, int]] = []
    for it in candidates:
        rn = int(it.get("run_number") or 0)
        nb_id = _resolve_notebook_id(it, rn, manifest_cache)
        if not nb_id:
            continue
        prev_dur = int((it.get("audio") or {}).get("duration_sec") or 0) if isinstance(it.get("audio"), dict) else 0
        probe_targets.append((it, rn, nb_id, prev_dur))

    probe_results: list[tuple[int, str, str, str]] = []
    if len(probe_targets) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(probe_targets))) as pool:
            futs = [pool.submit(_probe_candidate, rn, nb_id) for _, rn, nb_id, _ in probe_targets]
            probe_results = [f.result() for f in futs]
    else:
        probe_results = [_probe_candidate(rn, nb_id) for _, rn, nb_id, _ in probe_targets]

    for (it, rn, nb_id, prev_dur), (rc, out, err, used_prof) in zip(probe_targets, probe_results):
        if rc != 0:
            errors.append({"run": rn, "error": (err or out or f"rc={rc}")[:160]})
            continue
        arts = (parse_json_maybe(out) or {}).get("artifacts") or []
        auds = [a for a in arts if isinstance(a, dict) and str(a.get("type") or "").lower() == "audio"]
        done = [a for a in auds if str(a.get("status") or "").lower() == "completed" or a.get("status_id") == 3]
        in_prog = [a for a in auds if str(a.get("status") or "").lower() in ("in_progress", "queued", "pending", "scheduled", "deferred") or a.get("status_id") in (1, 2)]
        if done:
            # Prefer newest completed Audio Overview
            best = done[-1]
            aid = str(best.get("id") or "")
            title = str(best.get("title") or it.get("topic") or f"R{rn:02d}")
            if dry_run:
                harvested.append({"dry_run": True, "run": rn, "profile": used_prof or "active", "artifact_id": aid, "title": title, "prev_dur_sec": prev_dur})
            else:
                res = harvest_completed_audio(rn, nb_id, aid, title, prev_dur, profile=used_prof)
                if res.get("ok"):
                    harvested.append(res)
                else:
                    errors.append(res)
        elif in_prog:
            already_pending.append(rn)
        elif not used_prof:
            missing_pool.append((rn, nb_id, str(it.get("topic") or "")))

    # Optional gentle queue-fill for missing recent episodes (uses --later deferred slots when immediate quota is low)
    if queue_missing > 0 and missing_pool:
        rem_5h, has_imm, deferred = get_audio_quota()
        budget = min(queue_missing, len(missing_pool))
        use_later = not (has_imm and rem_5h >= 55.0)
        can_queue = (deferred > 0) if use_later else True
        if can_queue:
            if not dry_run:
                run_cmd(["notebooklm", "language", "set", "zh_Hans"], timeout=25)
            cap = min(budget, deferred) if use_later else budget
            for rn, nb_id, topic in missing_pool[:cap]:
                fmt = AUDIO_FORMATS[max(0, rn - 1) % len(AUDIO_FORMATS)]
                if dry_run:
                    queued.append({"dry_run": True, "run": rn, "format": fmt, "later": use_later, "topic": topic[:40]})
                    continue
                cmd_g = [
                    "notebooklm", "generate", "audio", PODCAST_PROMPT,
                    "-n", nb_id, "--format", fmt, "--length", "default",
                    "--language", "zh_Hans", "--no-wait",
                ]
                if use_later:
                    cmd_g.append("--later")
                cmd_g.append("--json")
                rc_g, out_g, err_g = run_cmd(cmd_g, timeout=45)
                if rc_g == 0:
                    queued.append({"ok": True, "run": rn, "format": fmt, "later": use_later, "out": out_g[:140]})
                else:
                    errors.append({"run": rn, "queue_error": (err_g or out_g)[:160]})

    republished = False
    if harvested and republish and not dry_run:
        pub = SCRIPT_DIR / "publish_box.py"
        if pub.is_file():
            env = os.environ.copy()
            env.setdefault("SBOX_LOCAL_PUBLISH", "1")
            env.setdefault("ULTRA_KIT_HOME", str(KIT_DIR))
            env.setdefault("ULTRA_VAULT_ROOT", str(VAULT_ROOT))
            r_pub = subprocess.run([sys.executable, str(pub)], env=env, capture_output=True, text=True, timeout=300)
            republished = (r_pub.returncode == 0)
            if not republished:
                errors.append({"publish_error": (r_pub.stderr or r_pub.stdout)[-240:]})

    return {
        "ok": True,
        "checked": len(candidates),
        "harvested_count": len(harvested),
        "harvested": harvested,
        "queued_count": len(queued),
        "queued": queued,
        "already_pending": already_pending,
        "missing_remaining": [rn for rn, _, _ in missing_pool[len(queued):]],
        "republished": republished,
        "errors": errors,
    }


def main() -> int:
    try:
        if str(SCRIPT_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPT_DIR))
        import publish_precompute  # type: ignore
        publish_precompute.lower_process_priority()
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Harvest completed NotebookLM podcasts and gently backfill missing ones.")
    ap.add_argument("--lookback", type=int, default=35, help="Scan latest N episodes (default: 35)")
    ap.add_argument("--runs", default="", help="Optional comma-separated run numbers (e.g. 76,92,94,96,103)")
    ap.add_argument("--queue-missing", type=int, default=0, help="Queue up to N missing recent episodes via --no-wait")
    ap.add_argument("--no-publish", action="store_true", help="Do not run publish_box.py after harvesting")
    ap.add_argument("--dry-run", action="store_true", help="Inspect only without downloading or queuing")
    args = ap.parse_args()

    only = {int(x.strip()) for x in args.runs.split(",") if x.strip().isdigit()} if args.runs else None
    res = run_harvest(
        lookback=args.lookback,
        only_runs=only,
        queue_missing=args.queue_missing,
        republish=not args.no_publish,
        dry_run=args.dry_run,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
