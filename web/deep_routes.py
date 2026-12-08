"""Deep-Dive automation queue (Jules prototype + Flow/Veo 3.1 visuals) & Midterm Synthesis routes."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import threading
from http import HTTPStatus
from pathlib import Path

import fast_cache
import lab_routes

TZ_CST = dt.timezone(dt.timedelta(hours=8))
DEEP_LOCK = threading.Lock()
VALID_TARGETS = ("jules", "flow")
VALID_STATUSES = {"idle", "queued", "running", "ready", "pr_ready", "needs_auth", "failed"}
_DEEP_RESP_CACHE = fast_cache.EncodedRespCache(max_entries=8)


def _jobs_path(data_dir: Path) -> Path:
    return data_dir / "deep_jobs.json"


def _read_jobs_unlocked(data_dir: Path) -> dict:
    p = _jobs_path(data_dir)
    obj, _ = fast_cache.SHARED_JSON_CACHE.get(p, lambda: {"jobs": {}})
    if isinstance(obj, dict) and isinstance(obj.get("jobs"), dict):
        return obj
    return {"jobs": {}}


def _write_jobs_unlocked(data_dir: Path, data: dict) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    p = _jobs_path(data_dir)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    fast_cache.SHARED_JSON_CACHE.put_after_write(p, data)
    _DEEP_RESP_CACHE.clear()


def read_deep_jobs(data_dir: Path) -> dict:
    p = _jobs_path(data_dir)
    obj, _ = fast_cache.SHARED_JSON_CACHE.get(p, lambda: {"jobs": {}})
    if isinstance(obj, dict) and isinstance(obj.get("jobs"), dict):
        return obj["jobs"]
    return {}


def _default_slot() -> dict:
    return {"status": "idle", "updated_at": "", "message": ""}


def enqueue_deep_job(data_dir: Path, run_number: int, note: str = "", targets: list[str] | None = None, force: bool = False) -> dict:
    key = str(run_number)
    req_targets = [t for t in (targets or list(VALID_TARGETS)) if t in VALID_TARGETS] or list(VALID_TARGETS)
    now_iso = dt.datetime.now(TZ_CST).isoformat(timespec="seconds")
    with DEEP_LOCK:
        raw = _read_jobs_unlocked(data_dir)
        data = {"jobs": dict(raw.get("jobs") or {})}
        jobs = data["jobs"]
        orig_entry = jobs.get(key)
        if isinstance(orig_entry, dict):
            entry = dict(orig_entry)
        else:
            entry = {
                "run_number": run_number,
                "note": note,
                "created_at": now_iso,
                "updated_at": now_iso,
                "jules": _default_slot(),
                "flow": _default_slot(),
            }
        if note:
            entry["note"] = note[:500]
        for t in req_targets:
            slot = entry.get(t) if isinstance(entry.get(t), dict) else _default_slot()
            cur = str(slot.get("status") or "idle")
            if force or cur in ("idle", "failed", "needs_auth"):
                slot = dict(slot)
                slot["status"] = "queued"
                slot["updated_at"] = now_iso
                slot["message"] = "已排队，等待生成"
                entry[t] = slot
        entry["updated_at"] = now_iso
        jobs[key] = entry
        _write_jobs_unlocked(data_dir, data)
        return entry


def update_deep_job(data_dir: Path, run_number: int, patch: dict) -> dict:
    key = str(run_number)
    now_iso = dt.datetime.now(TZ_CST).isoformat(timespec="seconds")
    with DEEP_LOCK:
        raw = _read_jobs_unlocked(data_dir)
        data = {"jobs": dict(raw.get("jobs") or {})}
        jobs = data["jobs"]
        orig_entry = jobs.get(key)
        if isinstance(orig_entry, dict):
            entry = dict(orig_entry)
        else:
            entry = {
                "run_number": run_number,
                "note": "",
                "created_at": now_iso,
                "updated_at": now_iso,
                "jules": _default_slot(),
                "flow": _default_slot(),
            }
        if isinstance(patch.get("note"), str):
            entry["note"] = patch["note"][:500]
        for t in VALID_TARGETS:
            if isinstance(patch.get(t), dict):
                slot = dict(entry.get(t) or _default_slot())
                for k, v in patch[t].items():
                    if k == "status" and str(v) not in VALID_STATUSES:
                        continue
                    slot[k] = v
                slot["updated_at"] = now_iso
                entry[t] = slot
        entry["updated_at"] = now_iso
        jobs[key] = entry
        _write_jobs_unlocked(data_dir, data)
        return entry


def summarize_jobs(jobs: dict) -> dict:
    counts = {"total": len(jobs), "jules_queued": 0, "jules_ready": 0, "flow_queued": 0, "flow_ready": 0}
    for v in jobs.values():
        if not isinstance(v, dict):
            continue
        js = (v.get("jules") or {}).get("status", "")
        fs = (v.get("flow") or {}).get("status", "")
        if js == "queued":
            counts["jules_queued"] += 1
        elif js in ("running", "pr_ready", "ready"):
            counts["jules_ready"] += 1
        if fs == "queued":
            counts["flow_queued"] += 1
        elif fs in ("running", "ready"):
            counts["flow_ready"] += 1
    return counts


def handle_get(handler, path: str, head_only: bool, data_dir: Path, published_dir: Path) -> bool:
    """Handle /api/deep-jobs, /midterm*, /api/midterm (owner-only). Return True if handled."""
    if path == "/api/deep-jobs":
        role = handler.auth_role()
        if role is None:
            handler.send_json(401, {"error": "auth_required"})
            return True
        if role != "owner":
            handler.send_json(403, {"error": "owner_only"})
            return True
        p = _jobs_path(data_dir)
        obj, sig = fast_cache.SHARED_JSON_CACHE.get(p, lambda: {"jobs": {}})
        ck = (str(p), sig)
        hit = _DEEP_RESP_CACHE.get(ck)
        if hit is None:
            jobs = obj.get("jobs", {}) if isinstance(obj, dict) and isinstance(obj.get("jobs"), dict) else {}
            raw = fast_cache.fast_dumps_bytes({"ok": True, "jobs": jobs, "summary": summarize_jobs(jobs)})
            raw, gz, br = fast_cache.compress_variants(raw, min_size=512)
            etag = f'W/"dj-{hashlib.sha1(raw).hexdigest()[:12]}"'
            hit = _DEEP_RESP_CACHE.put(ck, (raw, gz, br, etag))
        raw, gz, br, etag = hit
        fast_cache.send_encoded_bytes(
            handler, HTTPStatus.OK, "application/json; charset=utf-8", raw, gz, br,
            etag=etag, cache_control="private, no-cache", head_only=head_only,
        )
        return True

    if path in ("/midterm", "/midterm/", "/midterm.html"):
        role = handler.auth_role()
        if role is None:
            lab_routes._send_auth_gate(handler, "半程 18 期跨期大串烧", head_only)
            return True
        if role != "owner":
            handler.send_json(403, {"error": "owner_only"})
            return True
        fpath = lab_routes.resolve_private_file(data_dir, published_dir, "midterm.html", "midterm")
        if not fpath:
            handler.send_json(404, {"error": "midterm_not_ready"})
            return True
        if lab_routes.try_serve_pub_accel(handler, fpath, published_dir, cache_control="private, no-cache", head_only=head_only):
            return True
        handler.serve_file(fpath, cache_control="private, no-cache", head_only=head_only)
        return True

    if path == "/api/midterm":
        role = handler.auth_role()
        if role is None:
            handler.send_json(401, {"error": "auth_required"})
            return True
        if role != "owner":
            handler.send_json(403, {"error": "owner_only"})
            return True
        fpath = lab_routes.resolve_private_file(data_dir, published_dir, "midterm.json", "midterm")
        if fpath:
            if lab_routes.try_serve_pub_accel(handler, fpath, published_dir, cache_control="private, no-cache", head_only=head_only):
                return True
            handler.serve_file(fpath, cache_control="private, no-cache", head_only=head_only)
            return True
        handler.send_json(200, {"ready": False, "progress": 0, "target_runs": 18}, cache_control="private, no-store")
        return True

    return False


def handle_post(handler, path: str, data_dir: Path, clear_box_cache) -> bool:
    """Handle POST /api/deep-jobs (owner or sync-token). Return True if handled."""
    if path != "/api/deep-jobs":
        return False
    role = handler.auth_role()
    if role is None:
        handler.send_json(401, {"error": "auth_required"})
        return True
    if role != "owner":
        handler.send_json(403, {"error": "owner_only"})
        return True
    body = handler.read_json_body(16384)
    if not body:
        handler.send_json(400, {"error": "invalid_json"})
        return True
    try:
        run_number = int(body.get("run_number", 0))
    except (TypeError, ValueError):
        run_number = 0
    if run_number < 1 or run_number > 999:
        handler.send_json(400, {"error": "invalid_run_number"})
        return True

    action = str(body.get("action") or "enqueue").strip().lower()
    if action == "update":
        entry = update_deep_job(data_dir, run_number, body)
    elif action in ("enqueue", "retry"):
        targets = body.get("targets") if isinstance(body.get("targets"), list) else None
        note = str(body.get("note") or "").strip()
        entry = enqueue_deep_job(data_dir, run_number, note=note, targets=targets, force=(action == "retry"))
    else:
        handler.send_json(400, {"error": "invalid_action"})
        return True

    clear_box_cache()
    handler.send_json(200, {"ok": True, "job": entry})
    return True
