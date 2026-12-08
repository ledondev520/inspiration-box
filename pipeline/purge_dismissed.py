#!/usr/bin/env python3
"""
purge_dismissed.py: Permanently purge episodes that the owner dismissed ("划掉") in Inspiration Box.
Cleans VPS Vault markdown + subdirs (图卡/音频/视频/题库/原型/素材), rXX-work, video_cache,
state/visuals/feedback entries, and matching remote files on gdrive: Google Drive (notes + cold media).
Preserves monotonic run numbering (last_run_number) and purged_topics so deleted topics never repeat.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

KIT_DIR = Path(os.environ.get("ULTRA_KIT_HOME", "/var/lib/ultra-runner"))
VAULT_ROOT = Path(os.environ.get("ULTRA_VAULT_ROOT", "/var/lib/ultra-runner/vault"))
BOX_FOLDER = VAULT_ROOT / "00-每日惊喜盒"
STATE_PATH = KIT_DIR / "inspiration_3day_state.json"
VISUALS_PATH = KIT_DIR / "box_visuals.json"
COLD_INDEX_PATH = KIT_DIR / "cold_media_index.json"
VIDEO_CACHE_DIR = KIT_DIR / "box-media-cache"
LEGACY_VIDEO_CACHE_DIR = KIT_DIR / "video_cache"
FEEDBACK_PATH = Path(os.environ.get("BOX_FEEDBACK_PATH", "/var/lib/surprise-box/feedback.json"))
DRIVE_NOTES_REMOTE = os.environ.get("SBOX_DRIVE_NOTES_REMOTE", "gdrive:ai-workspace/surprise-box-notes")
DRIVE_MEDIA_REMOTE = os.environ.get("SBOX_DRIVE_MEDIA_REMOTE", "gdrive:ai-workspace/surprise-box-media")
RCLONE_CONF = os.environ.get("RCLONE_CONFIG", "/etc/ultra-runner/rclone.conf")
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
try:
    import taste_profile  # type: ignore
except Exception:
    taste_profile = None

SUBDIRS = ("", "图卡", "音频", "视频", "题库", "原型", "素材")


def _extract_note_meta_before_delete(run_num: int) -> dict:
    meta = {"tags": [], "summary": "", "short_title": "", "pillar": ""}
    if not BOX_FOLDER.is_dir():
        return meta
    for p in sorted(BOX_FOLDER.iterdir()):
        if p.is_file() and p.suffix == ".md" and _matches_run(p.name, run_num):
            txt = p.read_text(encoding="utf-8", errors="replace")
            m_sum = re.search(r'^summary:\s*"?([^"\n]+)"?', txt, re.M)
            if m_sum:
                meta["summary"] = m_sum.group(1).strip()
            m_tags = re.search(r"^tags:\s*\[([^\]]+)\]", txt, re.M)
            if m_tags:
                meta["tags"] = [t.strip().strip('"\'') for t in m_tags.group(1).split(",") if t.strip()]
            m_vis = re.search(r"<!--\s*box-visual:\s*(\{[\s\S]*?\})\s*-->", txt)
            if m_vis:
                try:
                    vo = json.loads(m_vis.group(1))
                    meta["short_title"] = str(vo.get("short_title") or "")
                    meta["pillar"] = str(vo.get("pillar") or "")
                except Exception:
                    pass
            break
    return meta


def _parse_iso(ts: str) -> dt.datetime | None:
    if not ts:
        return None
    try:
        return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except Exception:
        return None


def _matches_run(name: str, run_num: int) -> bool:
    pat = rf"^r0*{run_num}(?:[-_.]|$)"
    return bool(re.match(pat, name, re.IGNORECASE))


def _write_json_atomic(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _delete_local_files(run_num: int, dry_run: bool = False) -> list[str]:
    removed: list[str] = []
    for sub in SUBDIRS:
        folder = BOX_FOLDER / sub if sub else BOX_FOLDER
        if not folder.is_dir():
            continue
        for p in sorted(folder.iterdir()):
            if _matches_run(p.name, run_num):
                rel = str(p.relative_to(BOX_FOLDER))
                if not dry_run:
                    if p.is_dir():
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        p.unlink(missing_ok=True)
                removed.append(rel)

    work_dir = KIT_DIR / f"r{run_num}-work"
    if work_dir.is_dir():
        if not dry_run:
            shutil.rmtree(work_dir, ignore_errors=True)
        removed.append(work_dir.name)

    for cache_dir in (VIDEO_CACHE_DIR, LEGACY_VIDEO_CACHE_DIR):
        if not cache_dir.is_dir():
            continue
        tag_dir = cache_dir.name
        for p in sorted(cache_dir.iterdir()):
            if p.is_file() and _matches_run(p.name, run_num):
                if not dry_run:
                    p.unlink(missing_ok=True)
                removed.append(f"{tag_dir}/{p.name}")
        for sub_name in ("slides", "thumbs"):
            sub_dir = cache_dir / sub_name
            if not sub_dir.is_dir():
                continue
            for p in sorted(sub_dir.iterdir()):
                if _matches_run(p.name, run_num):
                    if not dry_run:
                        if p.is_dir():
                            shutil.rmtree(p, ignore_errors=True)
                        else:
                            p.unlink(missing_ok=True)
                    removed.append(f"{tag_dir}/{sub_name}/{p.name}")

    return removed


def _delete_drive_files(run_nums: list[int], dry_run: bool = False) -> dict:
    rclone = shutil.which("rclone")
    if not rclone or not run_nums:
        return {"ok": False, "reason": "rclone_missing_or_empty"}
    notes_cmd = [rclone, "--config", RCLONE_CONF, "delete", DRIVE_NOTES_REMOTE, "--fast-list"]
    media_cmd = [rclone, "--config", RCLONE_CONF, "delete", DRIVE_MEDIA_REMOTE, "--fast-list"]
    for rn in run_nums:
        notes_cmd.extend(["--include", f"R{rn:02d}-*", "--include", f"**/R{rn:02d}-*", "--include", f"r{rn:02d}-*", "--include", f"**/r{rn:02d}-*"])
        media_cmd.extend(["--include", f"r{rn:02d}-*", "--include", f"R{rn:02d}-*"])
    if dry_run:
        notes_cmd.append("--dry-run")
        media_cmd.append("--dry-run")
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(subprocess.run, notes_cmd, capture_output=True, text=True, timeout=180)
        f2 = pool.submit(subprocess.run, media_cmd, capture_output=True, text=True, timeout=180)
        r1 = f1.result()
        r2 = f2.result()
    return {"ok": r1.returncode == 0 and r2.returncode == 0, "notes_rc": r1.returncode, "media_rc": r2.returncode}


def _upload_purged_manifest(purged_runs: list[int], dry_run: bool = False) -> None:
    payload = {"runs": sorted(set(int(x) for x in purged_runs)), "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    local_p = KIT_DIR / "purged_runs.json"
    if dry_run:
        return
    _write_json_atomic(local_p, payload)
    rclone = shutil.which("rclone")
    if rclone:
        subprocess.run(
            [rclone, "--config", RCLONE_CONF, "copyto", str(local_p), f"{DRIVE_NOTES_REMOTE}/feeds/purged_runs.json"],
            capture_output=True, text=True, timeout=60,
        )


def purge_dismissed(min_age_minutes: int = 10, explicit_runs: list[int] | None = None, dry_run: bool = False, republish: bool = True) -> dict:
    fb = json.loads(FEEDBACK_PATH.read_text(encoding="utf-8")) if FEEDBACK_PATH.is_file() else {"items": {}}
    fb_items = fb.get("items") or {}
    now = dt.datetime.now(dt.timezone.utc)

    targets: list[int] = []
    if explicit_runs:
        targets = sorted(set(int(x) for x in explicit_runs if int(x) > 0))
    else:
        for k, v in fb_items.items():
            if not isinstance(v, dict) or str(v.get("rating") or "") != "dismiss":
                continue
            rn = int(v.get("run_number") or (int(k) if str(k).isdigit() else 0))
            if rn <= 0:
                continue
            ts = _parse_iso(str(v.get("updated_at") or ""))
            if min_age_minutes > 0 and ts is not None:
                age_min = (now - ts.astimezone(dt.timezone.utc)).total_seconds() / 60.0
                if age_min < min_age_minutes:
                    continue
            targets.append(rn)
        targets = sorted(set(targets))

    if not targets:
        return {"ok": True, "purged": [], "skipped": "no_eligible_dismissed_runs"}

    state = json.loads(STATE_PATH.read_text(encoding="utf-8")) if STATE_PATH.is_file() else {"runs": []}
    runs = list(state.get("runs") or [])
    max_before = max([int(r.get("run_number") or 0) for r in runs] + [int(state.get("last_run_number") or 0)], default=0)

    purged_runs = set(int(x) for x in (state.get("purged_runs") or []) if str(x).isdigit())
    purged_topics = list(state.get("purged_topics") or [])
    purged_topic_set = set(purged_topics)
    removed_topics: dict[int, str] = {}

    kept_runs = []
    for r in runs:
        rn = int(r.get("run_number") or 0)
        if rn in targets:
            tp = str(r.get("topic") or "").strip()
            removed_topics[rn] = tp
            if tp and tp not in purged_topic_set:
                purged_topics.append(tp)
                purged_topic_set.add(tp)
            purged_runs.add(rn)
            if taste_profile is not None and not dry_run:
                nmeta = _extract_note_meta_before_delete(rn)
                fb_row = fb_items.get(str(rn)) or {}
                taste_profile.record_dismissal(
                    rn,
                    tp,
                    short_title=nmeta["short_title"],
                    tags=nmeta["tags"],
                    pillar=nmeta["pillar"],
                    slot=str(r.get("slot") or ""),
                    summary=nmeta["summary"],
                    dismissed_at=str(fb_row.get("updated_at") or ""),
                )
        else:
            kept_runs.append(r)
    for rn in targets:
        purged_runs.add(rn)

    file_counts: dict[int, int] = {}
    for rn in targets:
        removed_files = _delete_local_files(rn, dry_run=dry_run)
        file_counts[rn] = len(removed_files)

    if not dry_run:
        state["runs"] = kept_runs
        state["last_run_number"] = max(max_before, max(purged_runs, default=0))
        state["purged_runs"] = sorted(purged_runs)
        state["purged_topics"] = purged_topics[-200:]
        _write_json_atomic(STATE_PATH, state)

        if VISUALS_PATH.is_file():
            vis = json.loads(VISUALS_PATH.read_text(encoding="utf-8"))
            changed_v = False
            for rn in targets:
                if str(rn) in vis:
                    vis.pop(str(rn), None)
                    changed_v = True
            if changed_v:
                _write_json_atomic(VISUALS_PATH, vis)

        if COLD_INDEX_PATH.is_file():
            try:
                cold_idx = json.loads(COLD_INDEX_PATH.read_text(encoding="utf-8"))
                if isinstance(cold_idx, dict):
                    target_set = set(targets)
                    stale_keys = [
                        k for k, v in cold_idx.items()
                        if any(_matches_run(str(k), rn) for rn in target_set)
                        or (isinstance(v, dict) and int(v.get("run_number") or 0) in target_set)
                    ]
                    if stale_keys:
                        for k in stale_keys:
                            cold_idx.pop(k, None)
                        _write_json_atomic(COLD_INDEX_PATH, cold_idx)
            except Exception:
                pass

        changed_fb = False
        for rn in targets:
            if str(rn) in fb_items and str((fb_items.get(str(rn)) or {}).get("rating") or "") == "dismiss":
                fb_items.pop(str(rn), None)
                changed_fb = True
        if changed_fb:
            fb["items"] = fb_items
            _write_json_atomic(FEEDBACK_PATH, fb)

    def _run_drive_ops() -> dict:
        res_d = _delete_drive_files(targets, dry_run=dry_run)
        _upload_purged_manifest(sorted(purged_runs), dry_run=dry_run)
        return res_d

    pub_rc = None
    if republish and not dry_run:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_drive = pool.submit(_run_drive_ops)
            f_pub = pool.submit(subprocess.run, [sys.executable, str(SCRIPT_DIR / "publish_box.py")], capture_output=True, text=True, timeout=300)
            drive_res = f_drive.result()
            pub_rc = f_pub.result().returncode
    else:
        drive_res = _run_drive_ops()

    return {
        "ok": True,
        "dry_run": dry_run,
        "purged": targets,
        "last_run_number": max(max_before, max(purged_runs, default=0)),
        "local_files_removed": file_counts,
        "drive": drive_res,
        "publish_rc": pub_rc,
        "topics": removed_topics,
    }


def main() -> int:
    try:
        import publish_precompute  # type: ignore
        publish_precompute.lower_process_priority()
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Purge dismissed Inspiration Box episodes from VPS, Drive, and manifest")
    ap.add_argument("--min-age-minutes", type=int, default=10, help="Grace window before auto-purging dismissed runs (0 = immediate)")
    ap.add_argument("--runs", type=int, nargs="*", help="Explicit run numbers to purge (optional)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-publish", action="store_true")
    args = ap.parse_args()
    res = purge_dismissed(
        min_age_minutes=args.min_age_minutes,
        explicit_runs=args.runs or None,
        dry_run=args.dry_run,
        republish=not args.no_publish,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
