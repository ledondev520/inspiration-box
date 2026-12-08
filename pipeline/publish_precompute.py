#!/usr/bin/env python3
"""Publish-time precomputation helpers for Inspiration Box:
- Atomic write-if-changed + precompressed .gz/.br sidecars (preserving mtime on unchanged files)
- Responsive 480w WebP cover thumbnails, 24w WebP LQIP data URIs, pure-Python image dimensions
- Lossless MP4 faststart (moov-before-mdat) atom check & cached remux
- Pre-split static feed.json, items/rXX.json, items/rXX-sources.json, search_index.json
- Publish-time RAG CSR binary snapshot (vault_rag_csr.npz + vault_rag_meta.json)
"""

from __future__ import annotations

import base64
import concurrent.futures
import gzip
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import threading
from pathlib import Path
from typing import Any

_RUN_TAG_RE = re.compile(r"(?:^|[^a-z0-9])r0*(\d{1,4})(?:[^0-9]|$)", re.IGNORECASE)


class FolderRunIndex:
    """Single-pass os.scandir index per folder (O(M) instead of O(N*M) and immune to R01/R010 collisions)."""

    def __init__(self, folders: list[Path]) -> None:
        self._by_key: dict[tuple[Path, str, int], list[Path]] = {}
        self._by_run: dict[tuple[Path, int], list[Path]] = {}
        for folder in folders:
            if not folder.is_dir():
                continue
            entries: list[tuple[str, Path]] = []
            try:
                with os.scandir(folder) as it:
                    for e in it:
                        if e.is_file():
                            entries.append((e.name, Path(e.path)))
            except OSError:
                continue
            entries.sort(key=lambda pair: pair[0])
            for name, p in entries:
                suf = p.suffix.lower()
                for m in _RUN_TAG_RE.finditer(name.lower()):
                    rn = int(m.group(1))
                    if rn <= 0:
                        continue
                    self._by_key.setdefault((folder, suf, rn), []).append(p)
                    self._by_run.setdefault((folder, rn), []).append(p)

    def find(self, folder: Path, run_num: int, suffix: str) -> list[Path]:
        return list(self._by_key.get((folder, suffix.lower(), run_num), ()))

    def all_for_run(self, folder: Path, run_num: int) -> list[Path]:
        return list(self._by_run.get((folder, run_num), ()))


def cleanup_stale_media(media_dir: Path, wanted_media: set[str], wanted_thumbs: set[str]) -> None:
    """Remove unused media files (preserving .gz/.br sidecars of wanted files) and stale thumbnails."""
    allowed = set(wanted_media)
    for name in wanted_media:
        allowed.add(name + ".gz")
        allowed.add(name + ".br")
    if media_dir.is_dir():
        for old_f in media_dir.iterdir():
            if old_f.is_file() and old_f.name not in allowed:
                old_f.unlink(missing_ok=True)
    thumbs_dir = media_dir / "thumbs"
    if thumbs_dir.is_dir():
        for old_t in thumbs_dir.iterdir():
            if old_t.is_file() and old_t.name not in wanted_thumbs:
                old_t.unlink(missing_ok=True)


def build_rsync_cmd(stage_dir: Path, dest: str, *, local_publish: bool, exclude_args: list[str]) -> list[str]:
    """Build rsync command: skip pointless -z compression on local disk and on pre-compressed binary media."""
    flags = "-rlpt" if local_publish else "-rlpzt"
    skip_comp = [] if local_publish else [
        "--skip-compress=webp/jpg/jpeg/png/mp3/mp4/m4a/gz/br/npz/pdf/pptx"
    ]
    return [
        "rsync", flags, "--delete",
        *skip_comp,
        *(["--delete-excluded"] if exclude_args else []),
        "--exclude", ".cold_*",
        "--exclude", ".rag_stage_sig.json",
        "--exclude", ".midterm_html.sig",
        *exclude_args,
        "--chmod=Du=rwx,Dg=rx,Do=rx,Fu=rw,Fg=r,Fo=r",
        f"{stage_dir}/",
        dest,
    ]

try:
    import brotli as _brotli_mod  # type: ignore
except Exception:
    _brotli_mod = None

_BROTLI_BIN = shutil.which("brotli")
_CWEBP_BIN = shutil.which("cwebp")
_FFMPEG_BIN = shutil.which("ffmpeg")
_FFPROBE_BIN = shutil.which("ffprobe")

DETAIL_ONLY_KEYS = frozenset({
    "markdown", "sources", "data_table", "cost_note", "slides", "audio_clips",
    "shorts", "images", "flow_media", "reusable_workflow", "docs_url", "note_path", "notebook",
    "flashcards", "quiz", "pptx", "pdf", "canvas",
})
SLIM_VISUAL_KEYS = ("pillar", "short_title", "for_you_one", "share_hook", "freshness_badge")
ROOT_PRECOMPRESS_FILES = (
    "gpu-lab.json", "anthology.json", "starmap.html", "starmap_data.json",
    "starmap_result.json", "midterm.json", "midterm.html", "aihot_feed.json",
)
META_PREFIXES = (
    "关联看板", "所属主题", "配套", "播客原声", "云端归档", "思维导图画布", "采集时间",
    "投递时间", "口径声明", "原则标注", "抽样老笔记", "成片标题", "时长", "Drive 路径",
    "云端渲染实耗", "NotebookLM", "音频路径", "原型文件", "题库文件", "信源", "来源",
    "Google Drive", "*(上方", "（上方",
)


def split_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}, text
    raw_fm = text[4:end]
    body = text[end + 5:].lstrip("\n")
    meta: dict[str, str] = {}
    for line in raw_fm.splitlines():
        m = re.match(r"^([a-zA-Z0-9_-]+):\s*(.*)$", line.strip())
        if m:
            meta[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return meta, body


def extract_summary(fm: dict, body: str) -> str:
    if fm.get("summary") and len(fm["summary"].strip()) >= 12:
        s = fm["summary"].strip().replace("`", "")
        return s[:180] + ("..." if len(s) > 180 else "")
    clean_lines = []
    for line in body.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("---") or s.startswith("|") or s.startswith("```"):
            continue
        s = re.sub(r"^[-*>\d.\s]+", "", s)
        if any(s.startswith(p) for p in META_PREFIXES):
            continue
        s = re.sub(r"!\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", "", s)
        s = re.sub(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", lambda m: m.group(2) or m.group(1), s)
        s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
        s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
        s = re.sub(r"\s+", " ", s.replace("`", "").strip("*")).strip()
        if len(s) >= 20 and not s.startswith("素材/") and not s.startswith("00-每日惊喜盒/"):
            clean_lines.append(s)
        if len(" ".join(clean_lines)) >= 150:
            break
    summary = " ".join(clean_lines)
    return summary[:168] + ("..." if len(summary) > 168 else "")


def parse_inline_visual(body: str) -> dict | None:
    m = re.search(r"<!--\s*box-visual:\s*(\{[\s\S]*?\})\s*-->", body)
    if not m:
        return None
    try:
        data = json.loads(m.group(1))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def auto_visual_fallback(slot: str, topic: str, summary: str, body: str) -> dict:
    pillar_map = {"A": "money", "B": "ai", "C": "decision", "D": "decision", "E": "ai", "F": "ai"}
    bullets = []
    for line in body.splitlines():
        s = line.strip()
        if re.match(r"^(?:[-*]|\d+\.)\s+\*\*", s):
            clean = re.sub(r"^(?:[-*]|\d+\.)\s+", "", s).replace("**", "").replace("`", "").strip()
            if 12 <= len(clean) <= 120:
                bullets.append(clean[:65])
        if len(bullets) >= 3:
            break
    if not bullets and summary:
        bullets = [summary[:68]]
    return {
        "pillar": pillar_map.get(slot, "ai"),
        "short_title": topic[:34],
        "for_you_one": (bullets[0] if bullets else summary)[:48],
        "share_hook": (summary or (bullets[0] if bullets else topic))[:78],
        "for_you": bullets[:3],
        "card_stat": None,
        "kpis": [],
        "chart": None,
    }


def sanitize_visual(vis: dict, hygiene_mod: Any) -> dict:
    if not hygiene_mod or not isinstance(vis, dict):
        return vis
    out = dict(vis)
    if out.get("short_title"):
        out["short_title"] = hygiene_mod.clean_human_title(str(out["short_title"])) or str(out["short_title"])
    if out.get("for_you_one"):
        out["for_you_one"] = hygiene_mod.strip_emoji_and_latex(str(out["for_you_one"])).strip()
    if out.get("share_hook"):
        out["share_hook"] = hygiene_mod.strip_emoji_and_latex(str(out["share_hook"])).strip()[:110]
    if isinstance(out.get("for_you"), list):
        out["for_you"] = [hygiene_mod.strip_emoji_and_latex(str(x)).strip() for x in out["for_you"] if str(x or "").strip()]
    return out


def lower_process_priority(nice_inc: int = 10) -> None:
    """Lower CPU niceness so background publish/radar jobs do not contend with web traffic."""
    try:
        cur = os.nice(0)
        if cur < nice_inc:
            os.nice(nice_inc - cur)
    except Exception:
        pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compact_json_bytes(obj: Any) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def _compress_brotli(raw: bytes) -> bytes | None:
    if _brotli_mod is not None:
        try:
            return _brotli_mod.compress(raw, quality=6)
        except Exception:
            pass
    if _BROTLI_BIN:
        try:
            res = subprocess.run([_BROTLI_BIN, "-c", "-q", "6"], input=raw, capture_output=True, timeout=30)
            if res.returncode == 0 and res.stdout:
                return res.stdout
        except Exception:
            pass
    return None


def _atomic_write_bytes(path: Path, data: bytes, *, mtime_pair: tuple[float, float] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        tmp.write_bytes(data)
        os.chmod(tmp, 0o644)
        if mtime_pair is not None:
            os.utime(tmp, mtime_pair)
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def precompress_file_if_changed(src: Path, raw_bytes: bytes | None = None, *, min_bytes: int = 512) -> None:
    """Ensure .gz and .br sidecars exist and match src mtime (zero work when already up-to-date)."""
    if not src.is_file():
        return
    st = src.stat()
    if st.st_size < min_bytes:
        return
    gz_p = src.with_name(src.name + ".gz")
    br_p = src.with_name(src.name + ".br")
    want_gz = not (gz_p.is_file() and int(gz_p.stat().st_mtime) == int(st.st_mtime) and gz_p.stat().st_size > 20)
    want_br = (_brotli_mod is not None or bool(_BROTLI_BIN)) and not (
        br_p.is_file() and int(br_p.stat().st_mtime) == int(st.st_mtime) and br_p.stat().st_size > 16
    )
    if not want_gz and not want_br:
        return
    data = raw_bytes if raw_bytes is not None else src.read_bytes()
    mp = (st.st_atime, st.st_mtime)
    if want_gz:
        gz_data = gzip.compress(data, compresslevel=6, mtime=0)
        if len(gz_data) < len(data):
            _atomic_write_bytes(gz_p, gz_data, mtime_pair=mp)
    if want_br:
        br_data = _compress_brotli(data)
        if br_data and len(br_data) < len(data):
            _atomic_write_bytes(br_p, br_data, mtime_pair=mp)


def write_bytes_if_changed(path: Path, data: bytes, *, precompress: bool = False) -> bool:
    """Atomically write data only if bytes changed (preserves mtime on unchanged files)."""
    changed = True
    if path.is_file():
        try:
            st = path.stat()
            if st.st_size == len(data) and path.read_bytes() == data:
                changed = False
                if (st.st_mode & 0o777) != 0o644:
                    os.chmod(path, 0o644)
        except OSError:
            changed = True
    if changed:
        _atomic_write_bytes(path, data)
    if precompress:
        precompress_file_if_changed(path, raw_bytes=data)
    return changed


def image_dimensions(path: Path) -> tuple[int, int]:
    """Pure-Python fast PNG/JPEG/WebP header dimension reader (<0.05ms, zero subprocesses)."""
    if not path.is_file():
        return 0, 0
    try:
        with path.open("rb") as f:
            head = f.read(64)
            if len(head) < 24:
                return 0, 0
            # PNG
            if head.startswith(b"\x89PNG\r\n\x1a\n") and head[12:16] == b"IHDR":
                w, h = struct.unpack(">II", head[16:24])
                return int(w), int(h)
            # WebP
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                chunk = head[12:16]
                if chunk == b"VP8X" and len(head) >= 30:
                    w = 1 + int.from_bytes(head[24:27], "little")
                    h = 1 + int.from_bytes(head[27:30], "little")
                    return w, h
                if chunk == b"VP8L" and len(head) >= 25 and head[20] == 0x2F:
                    bits = int.from_bytes(head[21:25], "little")
                    return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
                if chunk == b"VP8 " and len(head) >= 30 and head[23:26] == b"\x9d\x01\x2a":
                    w, h = struct.unpack("<HH", head[26:30])
                    return int(w & 0x3FFF), int(h & 0x3FFF)
            # JPEG
            if head.startswith(b"\xff\xd8"):
                f.seek(2)
                while True:
                    b = f.read(1)
                    if not b:
                        break
                    while b == b"\xff":
                        b = f.read(1)
                    if not b:
                        break
                    marker = b[0]
                    if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                        continue
                    seg_len_b = f.read(2)
                    if len(seg_len_b) < 2:
                        break
                    seg_len = struct.unpack(">H", seg_len_b)[0]
                    if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                        sof = f.read(5)
                        if len(sof) == 5:
                            h, w = struct.unpack(">HH", sof[1:5])
                            return int(w), int(h)
                        break
                    if seg_len < 2:
                        break
                    f.seek(seg_len - 2, 1)
    except Exception:
        pass
    return 0, 0


def probe_media_meta(media_path: Path, cache: dict[str, Any]) -> tuple[int, int, int, bool]:
    """Return (duration_sec, width, height, cache_dirty) via cached single ffprobe invocation."""
    if not media_path.is_file():
        return 0, 0, 0, False
    st = media_path.stat()
    key = f"{media_path.name}:{st.st_size}:{int(st.st_mtime)}"
    dim_key = f"dim:{key}"
    is_video = media_path.suffix.lower() in (".mp4", ".mov", ".webm", ".mkv")
    if key in cache and (not is_video or dim_key in cache):
        dur = int(cache[key])
        dims = cache.get(dim_key) if is_video else None
        w, h = (int(dims[0]), int(dims[1])) if (isinstance(dims, list) and len(dims) == 2) else (0, 0)
        return dur, w, h, False
    if not _FFPROBE_BIN:
        return int(cache.get(key, 0) or 0), 0, 0, False
    try:
        res = subprocess.run(
            [
                _FFPROBE_BIN, "-v", "error",
                "-show_entries", "format=duration:stream=codec_type,width,height",
                "-of", "json", str(media_path),
            ],
            capture_output=True, text=True, timeout=15,
        )
        if res.returncode == 0 and res.stdout.strip():
            data = json.loads(res.stdout)
            dur = max(0, int(round(float((data.get("format") or {}).get("duration") or 0.0))))
            w, h = 0, 0
            for stream in (data.get("streams") or []):
                if stream.get("codec_type") == "video" and stream.get("width") and stream.get("height"):
                    w, h = int(stream["width"]), int(stream["height"])
                    break
            cache[key] = dur
            if is_video:
                cache[dim_key] = [w, h]
            return dur, w, h, True
    except Exception:
        pass
    return int(cache.get(key, 0) or 0), 0, 0, False


def mp4_needs_faststart(path: Path) -> bool:
    """Return True if MP4 top-level atoms place mdat before moov (<0.1ms header scan)."""
    if not path.is_file() or path.suffix.lower() != ".mp4":
        return False
    try:
        sz = path.stat().st_size
        if sz < 32:
            return False
        seen_mdat = False
        with path.open("rb") as f:
            pos = 0
            steps = 0
            while pos < sz and steps < 64:
                steps += 1
                f.seek(pos)
                hdr = f.read(8)
                if len(hdr) < 8:
                    break
                asize, atype = struct.unpack(">I4s", hdr)
                if asize == 1:
                    ext = f.read(8)
                    if len(ext) < 8:
                        break
                    asize = struct.unpack(">Q", ext)[0]
                elif asize == 0:
                    asize = sz - pos
                if atype == b"moov":
                    return seen_mdat
                if atype == b"mdat":
                    seen_mdat = True
                if asize < 8:
                    break
                pos += asize
    except Exception:
        return False
    return False


def ensure_mp4_faststart(src: Path, cache_dir: Path | None = None) -> Path:
    """Ensure MP4 has moov before mdat via zero-reencode remux (cached if cache_dir given, else atomic in-place)."""
    if not src.is_file() or src.suffix.lower() != ".mp4" or not _FFMPEG_BIN:
        return src
    if not mp4_needs_faststart(src):
        return src
    st = src.stat()
    if cache_dir is None:
        target = src
        tmp = src.with_name(f".{src.stem}.fs.{os.getpid()}.{threading.get_ident()}.mp4")
    else:
        fs_dir = cache_dir / "faststart"
        fs_dir.mkdir(parents=True, exist_ok=True)
        target = fs_dir / f"{src.stem}-{st.st_size}-{int(st.st_mtime)}.mp4"
        if target.is_file() and target.stat().st_size > 1024 and not mp4_needs_faststart(target):
            return target
        tmp = target.with_suffix(f".tmp.{os.getpid()}.{threading.get_ident()}.mp4")
    try:
        res = subprocess.run(
            [_FFMPEG_BIN, "-y", "-v", "error", "-i", str(src), "-c", "copy", "-movflags", "+faststart", str(tmp)],
            capture_output=True, text=True, timeout=120,
        )
        if res.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 1024:
            os.chmod(tmp, 0o644)
            os.utime(tmp, (st.st_atime, st.st_mtime))
            os.replace(tmp, target)
            return target
    except Exception:
        pass
    tmp.unlink(missing_ok=True)
    return src


def _encode_resized_webp(src: Path, dst: Path, width: int, quality: int) -> bool:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        if _CWEBP_BIN:
            r = subprocess.run(
                [_CWEBP_BIN, "-quiet", "-q", str(quality), "-m", "4", "-resize", str(width), "0", str(src), "-o", str(tmp)],
                capture_output=True, timeout=30,
            )
            if r.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 32:
                os.chmod(tmp, 0o644)
                os.replace(tmp, dst)
                return True
            tmp.unlink(missing_ok=True)
        if _FFMPEG_BIN:
            r = subprocess.run(
                [
                    _FFMPEG_BIN, "-y", "-v", "error", "-i", str(src),
                    "-vf", f"scale='min({width},iw)':-2", "-c:v", "libwebp", "-quality", str(quality),
                    str(tmp),
                ],
                capture_output=True, timeout=30,
            )
            if r.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 32:
                os.chmod(tmp, 0o644)
                os.replace(tmp, dst)
                return True
    except Exception:
        pass
    tmp.unlink(missing_ok=True)
    return False


def _encode_lqip_data_uri(src: Path) -> str:
    raw = b""
    try:
        if _CWEBP_BIN:
            r = subprocess.run(
                [_CWEBP_BIN, "-quiet", "-q", "40", "-m", "4", "-resize", "24", "0", str(src), "-o", "-"],
                capture_output=True, timeout=15,
            )
            if r.returncode == 0 and 20 < len(r.stdout) < 4096:
                raw = r.stdout
        if not raw and _FFMPEG_BIN:
            r = subprocess.run(
                [
                    _FFMPEG_BIN, "-v", "error", "-i", str(src),
                    "-vf", "scale=24:-2", "-c:v", "libwebp", "-quality", "40", "-f", "webp", "pipe:1",
                ],
                capture_output=True, timeout=15,
            )
            if r.returncode == 0 and 20 < len(r.stdout) < 4096:
                raw = r.stdout
    except Exception:
        return ""
    if not raw:
        return ""
    return "data:image/webp;base64," + base64.b64encode(raw).decode("ascii")


def ensure_cover_variants(
    cover_path: Path,
    media_dir: Path,
    cache_dir: Path,
    copy_if_changed,
    lqip_cache: dict[str, str],
) -> tuple[dict[str, Any], str, bool]:
    """Build 480w WebP thumb (media/thumbs/{stem}-480w.webp), 24w LQIP data URI, and cover_w/cover_h."""
    if not cover_path.is_file():
        return {"cover_thumb": "", "cover_lqip": "", "cover_w": 0, "cover_h": 0}, "", False
    st = cover_path.stat()
    w, h = image_dimensions(cover_path)
    stem = cover_path.stem
    thumb_name = f"{stem}-480w.webp"
    thumb_rel = f"thumbs/{thumb_name}"
    thumbs_stage = media_dir / "thumbs"
    thumbs_stage.mkdir(parents=True, exist_ok=True)
    thumbs_cache = cache_dir / "thumbs"
    thumbs_cache.mkdir(parents=True, exist_ok=True)
    cached_thumb = thumbs_cache / thumb_name

    if not (cached_thumb.is_file() and int(cached_thumb.stat().st_mtime) == int(st.st_mtime) and cached_thumb.stat().st_size > 128):
        if w > 0 and w <= 480 and cover_path.suffix.lower() == ".webp":
            shutil.copy2(cover_path, cached_thumb)
            os.chmod(cached_thumb, 0o644)
        else:
            if _encode_resized_webp(cover_path, cached_thumb, width=480, quality=74):
                os.utime(cached_thumb, (st.st_atime, st.st_mtime))
    thumb_out = ""
    if cached_thumb.is_file() and cached_thumb.stat().st_size > 128:
        copy_if_changed(cached_thumb, thumbs_stage / thumb_name)
        thumb_out = thumb_rel

    lkey = f"{cover_path.name}:{st.st_size}:{int(st.st_mtime)}"
    dirty = False
    lqip = lqip_cache.get(lkey, "")
    if not lqip:
        lqip = _encode_lqip_data_uri(cached_thumb if cached_thumb.is_file() else cover_path)
        if lqip:
            lqip_cache[lkey] = lqip
            dirty = True
    return {"cover_thumb": thumb_out, "cover_lqip": lqip, "cover_w": w, "cover_h": h}, thumb_name, dirty


def build_detail_payload(item: dict[str, Any]) -> dict[str, Any]:
    raw_sources = item.get("sources") or []
    sources_stub = [
        {"index": i, "title": str(s.get("title") or ""), "lazy": True}
        for i, s in enumerate(raw_sources)
        if isinstance(s, dict)
    ]
    return {
        "run_number": int(item.get("run_number") or 0),
        "sources_count": len(sources_stub),
        "markdown": item.get("markdown", ""),
        "sources": sources_stub,
        "data_table": item.get("data_table"),
        "slides": item.get("slides"),
        "audio_clips": item.get("audio_clips") or [],
        "shorts": item.get("shorts") or [],
        "images": item.get("images") or [],
        "flow_media": item.get("flow_media"),
        "visual": item.get("visual"),
        "flashcards": item.get("flashcards"),
        "quiz": item.get("quiz"),
        "pptx": item.get("pptx"),
        "pdf": item.get("pdf"),
        "canvas": item.get("canvas"),
        "reusable_workflow": item.get("reusable_workflow", ""),
        "docs_url": item.get("docs_url", ""),
        "notebook": item.get("notebook"),
        "cost_note": item.get("cost_note", ""),
    }


def enrich_item_metadata(item: dict[str, Any]) -> dict[str, Any]:
    """Attach slim-feed boolean/count indicators and deterministic detail_ver hash."""
    raw_sources = [s for s in (item.get("sources") or []) if isinstance(s, dict)]
    shorts = item.get("shorts") or []
    item["sources_count"] = len(raw_sources)
    item["shorts_count"] = len(shorts)
    item["has_quiz"] = bool(item.get("quiz"))
    item["has_flashcards"] = bool(item.get("flashcards"))
    item["has_canvas"] = bool(item.get("canvas"))
    item["has_pptx"] = bool(item.get("pptx"))
    item["has_pdf"] = bool(item.get("pdf"))
    det = build_detail_payload(item)
    det_ver = sha256_bytes(compact_json_bytes(det) + compact_json_bytes(raw_sources))[:12]
    item["detail_ver"] = det_ver
    return item


def build_slim_item(item: dict[str, Any]) -> dict[str, Any]:
    slim = {k: v for k, v in item.items() if k not in DETAIL_ONLY_KEYS}
    if isinstance(slim.get("visual"), dict):
        vis = slim["visual"]
        sv = {k: vis[k] for k in SLIM_VISUAL_KEYS if k in vis}
        if not slim.get("cover") and "card_stat" in vis:
            sv["card_stat"] = vis["card_stat"]
        slim["visual"] = sv
    slim["has_detail"] = True
    return slim


def _build_search_entry(item: dict[str, Any]) -> dict[str, Any]:
    rn = int(item.get("run_number") or 0)
    vis = item.get("visual") if isinstance(item.get("visual"), dict) else {}
    title = f"{item.get('topic', '')} {vis.get('short_title', '')}".strip()
    tool = f"{item.get('google_service', '')} {item.get('reusable_workflow', '')}".strip()
    summary = " ".join([
        str(item.get("summary", "")),
        str(vis.get("for_you_one", "")),
        " ".join(str(x) for x in (vis.get("for_you") or [])),
    ]).strip()
    dt_obj = item.get("data_table") if isinstance(item.get("data_table"), dict) else {}
    dt_text = " ".join(
        [str(dt_obj.get("name", ""))]
        + [str(h) for h in (dt_obj.get("headers") or [])]
        + [" ".join(str(c) for c in row) for row in (dt_obj.get("rows") or [])]
    ).strip()
    src_text = "\n".join(
        f"{s.get('title', '')} {s.get('markdown', '')}"
        for s in (item.get("sources") or [])
        if isinstance(s, dict)
    )
    return {
        "run_number": rn,
        "fields": [
            ["标题", 12, title],
            ["工具", 8, tool],
            ["摘要", 5, summary],
            ["数据表", 3, dt_text],
            ["正文", 2, str(item.get("markdown", ""))],
            ["参考原文", 1, src_text],
        ],
    }


def write_split_artifacts(
    stage_dir: Path,
    manifest: dict[str, Any],
    items: list[dict[str, Any]],
    *,
    prev_manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write compact manifest.json, feed.json, items/rXX.json, items/rXX-sources.json, search_index.json & .gz/.br."""
    for it in items:
        enrich_item_metadata(it)

    meta = dict(manifest.get("meta") or {})
    meta_for_hash = {k: v for k, v in meta.items() if k not in ("updated_at", "feed_hash", "manifest_ver")}
    content_sig = sha256_bytes(compact_json_bytes({"meta": meta_for_hash, "items": items}))[:16]
    prev_meta = (prev_manifest.get("meta") or {}) if isinstance(prev_manifest, dict) else {}
    if prev_meta.get("feed_hash") == content_sig and prev_meta.get("updated_at"):
        meta["updated_at"] = prev_meta["updated_at"]
    meta["feed_hash"] = content_sig
    meta["manifest_ver"] = content_sig
    manifest["meta"] = meta
    manifest["items"] = items

    write_bytes_if_changed(stage_dir / "manifest.json", compact_json_bytes(manifest), precompress=True)

    slim_items = [build_slim_item(it) for it in items]
    feed_payload = {
        "feed_hash": content_sig,
        "manifest_ver": content_sig,
        "updated_at": meta.get("updated_at", ""),
        "meta": meta,
        "items": slim_items,
    }
    write_bytes_if_changed(stage_dir / "feed.json", compact_json_bytes(feed_payload), precompress=True)

    items_dir = stage_dir / "items"
    items_dir.mkdir(parents=True, exist_ok=True)
    wanted_item_files: set[str] = set()
    item_jobs: list[tuple[Path, bytes]] = []
    for it in items:
        rn = int(it.get("run_number") or 0)
        if rn <= 0:
            continue
        det = build_detail_payload(it)
        det["detail_ver"] = it["detail_ver"]
        det_name = f"r{rn:02d}.json"
        src_name = f"r{rn:02d}-sources.json"
        for base_n in (det_name, src_name):
            wanted_item_files.update((base_n, base_n + ".gz", base_n + ".br"))
        item_jobs.append((items_dir / det_name, compact_json_bytes(det)))
        src_payload = {"run_number": rn, "detail_ver": it["detail_ver"], "sources": it.get("sources") or []}
        item_jobs.append((items_dir / src_name, compact_json_bytes(src_payload)))

    if item_jobs:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(item_jobs))) as pool:
            list(pool.map(lambda kv: write_bytes_if_changed(kv[0], kv[1], precompress=True), item_jobs))

    for old_f in items_dir.iterdir():
        if old_f.is_file() and old_f.name not in wanted_item_files:
            old_f.unlink(missing_ok=True)

    search_payload = {"feed_hash": content_sig, "docs": [_build_search_entry(it) for it in items]}
    write_bytes_if_changed(stage_dir / "search_index.json", compact_json_bytes(search_payload), precompress=True)

    # Precompress large static root files and media text assets in parallel
    pre_targets: list[Path] = [stage_dir / fn for fn in ROOT_PRECOMPRESS_FILES if (stage_dir / fn).is_file()]
    media_dir = stage_dir / "media"
    if media_dir.is_dir():
        for p in media_dir.iterdir():
            if not p.is_file():
                continue
            n_low = p.name.lower()
            if n_low.endswith(".canvas") or n_low.endswith("-quiz.json") or n_low.endswith("-flashcards.json"):
                pre_targets.append(p)
    if pre_targets:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(pre_targets))) as pool:
            list(pool.map(precompress_file_if_changed, pre_targets))

    return {"feed_hash": content_sig, "items_count": len(items), "precompressed_files": len(pre_targets)}
