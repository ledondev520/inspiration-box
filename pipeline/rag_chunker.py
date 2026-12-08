#!/usr/bin/env python3
"""Incremental RAG enricher & publish-time CSR binary snapshot builder (zero GPU, stdlib-safe)."""

from __future__ import annotations

import array
import io
import json
import math
import os
import re
import struct
import sys
import threading
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
for _cand in (_HERE, _HERE / "archive", _HERE.parent / "colab"):
    if _cand.is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
import colab_obsidian_starmap as sm  # type: ignore
import publish_precompute  # type: ignore

try:
    import numpy as _np  # type: ignore
except Exception:
    _np = None

try:
    import box_content_hygiene as _hygiene  # type: ignore
except Exception:
    _hygiene = None

DEFAULT_VAULT = sm.DEFAULT_VAULT
KIT_DIR = Path(os.environ.get("ULTRA_KIT_HOME", str(Path.home() / ".ultra-kit"))).expanduser()

_STOP_CJK = frozenset({
    "什么", "怎么", "如何", "哪些", "为什么", "请问", "帮我", "一下", "一个", "可以",
    "有没有", "关于", "以及", "我们", "自己", "笔记", "库里", "知识库", "我的", "这里",
    "那个", "这个", "是否", "里面", "其中", "已经", "通过", "进行", "使用",
    "多少", "是什么", "怎么样", "是不是", "核心", "结论", "意思", "时候", "东西",
})
_STOP_EN = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "what", "how", "are", "was", "have", "about",
})
_CATALOG_TITLE_HINTS = ("典藏总目", "复盘与标注总表", "体检与进化清单", "跨期大串烧")
_NEWS_TITLE_HINTS = ("早报", "机会雷达", "热点雷达", "daily briefing", "aihot")
_RE_EN = re.compile(r"[a-z0-9][a-z0-9._+-]{1,24}")
_RE_CJK = re.compile(r"[\u4e00-\u9fff]+")
_MEDIA_TYPES = ("note", "image", "pdf", "pptx", "video")
_PILLAR_CN = {"money": "副业收钱", "ai": "AI与提效", "decision": "决策算账", "sport": "耐力运动"}
_RE_H2_SPLIT = re.compile(r"(?m)^##+\s+(.+)$")
_RE_MD_FM = re.compile(r"^---\s*\n[\s\S]*?\n---\s*\n?")
_RE_MD_IMG = re.compile(r"!\[[^\]]*\]\([^)]+\)|!\[\[[^\]]+\]\]")
_RE_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_RE_MD_MARK = re.compile(r"[#*`>]+")
_RE_LATEX_BLOCK = re.compile(r"\$\$[\s\S]*?\$\$|\$[^$\n]{1,120}\$")


def _split_md_sections(body: str) -> list[tuple[str, str]]:
    """Split raw Markdown body on level-2/3 headings (outside fenced code blocks)."""
    sections: list[tuple[str, str]] = []
    cur_head = ""
    cur_lines: list[str] = []
    in_fence = False
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("```"):
            in_fence = not in_fence
            cur_lines.append(line)
            continue
        if not in_fence:
            m = re.match(r"^#{2,3}\s+(.+)$", s)
            if m:
                if cur_lines:
                    sections.append((cur_head, "\n".join(cur_lines)))
                cur_head = m.group(1).strip()
                cur_lines = []
                continue
        cur_lines.append(line)
    if cur_lines:
        sections.append((cur_head, "\n".join(cur_lines)))
    return sections


def _strip_latex_strict(text: str) -> str:
    s = sm.strip_emoji_and_latex(text or "")
    s = re.sub(r"\$\$([\s\S]*?)\$\$", lambda m: " " + m.group(1).strip() + " ", s)
    s = re.sub(r"\\(?:left|right|displaystyle|textstyle)\b", "", s)
    s = re.sub(r"\\(?:alpha|beta|gamma|sigma|delta|lambda|mu|theta|pi|sum|int|prod|cdot|times|approx|le|ge|rightarrow|leftarrow|text|frac|sqrt)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _clean_heading(raw: str, counters: Counter) -> str:
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", raw or "")
    s = s.replace("**", "").replace("__", "").replace("`", "")
    s = _strip_latex_strict(sm.redact_text(s, counters)).strip(" -|#：:")
    return s[:40]


def _chunk_note(body: str, counters: Counter, max_extra: int) -> tuple[str, list[tuple[str, str]]]:
    """Return (head_2000, [(section_heading, chunk_text_1800), ...]) with full privacy redaction."""
    head = _strip_latex_strict(sm.clean_markdown_body(body, counters, max_chars=2000))[:2000]
    if len(body) < 2300 or len(head) < 1650 or max_extra <= 0:
        return head, []

    raw_secs = _split_md_sections(body)
    cleaned_secs: list[tuple[str, str]] = []
    for raw_h, raw_txt in raw_secs:
        ch = _clean_heading(raw_h, counters)
        ct = _strip_latex_strict(sm.clean_markdown_body(raw_txt, counters, max_chars=3600))
        if len(ct) >= 80:
            cleaned_secs.append((ch, ct))

    if len(cleaned_secs) <= 1:
        full_clean = _strip_latex_strict(sm.clean_markdown_body(body, counters, max_chars=2000 + max_extra * 1700))
        if len(full_clean) <= 2200:
            return head, []
        extra: list[tuple[str, str]] = []
        pos = 1850
        while pos < len(full_clean) and len(extra) < max_extra:
            piece = full_clean[pos : pos + 1750].strip()
            if len(piece) >= 180:
                extra.append(("", piece))
            pos += 1650
        return head, extra

    extra = []
    seen_chars = 0
    buf_head = ""
    buf_parts: list[str] = []
    buf_len = 0

    def _flush() -> None:
        nonlocal buf_head, buf_parts, buf_len
        if buf_parts and len(extra) < max_extra:
            joined = " ".join(buf_parts).strip()[:1800]
            if len(joined) >= 160:
                extra.append((buf_head, joined))
        buf_head, buf_parts, buf_len = "", [], 0

    for ch, ct in cleaned_secs:
        if seen_chars + len(ct) <= 1750:
            seen_chars += len(ct) + len(ch) + 2
            continue
        seen_chars += len(ct) + len(ch) + 2
        if len(ct) > 1800:
            _flush()
            pos = 0
            while pos < len(ct) and len(extra) < max_extra:
                piece = ct[pos : pos + 1750].strip()
                if len(piece) >= 160:
                    extra.append((ch, piece))
                pos += 1650
            continue
        if buf_parts and (buf_len + len(ct) + 2 > 1750):
            _flush()
            if len(extra) >= max_extra:
                break
        if not buf_head and ch:
            buf_head = ch
        prefixed = f"{ch}：{ct}" if (ch and not ct.startswith(ch[:12])) else ct
        buf_parts.append(prefixed)
        buf_len += len(prefixed) + 1
    _flush()
    return head, extra[:max_extra]


def _extract_run_number(title: str, rel_path: str, group: str) -> int:
    if "惊喜盒" in rel_path or group.startswith("box") or re.search(r"^(?:\[[^\]]+\]\s*)?R\d{2}\b", title, re.I):
        for blob in (rel_path, title):
            m = re.search(r"(?:^|[^A-Za-z0-9])R0*(\d{1,3})(?:[^0-9]|$)", blob, re.I)
            if m:
                rn = int(m.group(1))
                if 1 <= rn <= 999:
                    return rn
    return 0


def _build_staged_image_map(
    media_dir: Path | None,
    manifest_items: list[dict] | None,
    gpu_lab: dict | None,
) -> tuple[dict[str, str], dict[int, str], dict[int, list[tuple[str, str]]]]:
    by_name: dict[str, str] = {}
    slide1_by_run: dict[int, str] = {}
    run_imgs: dict[int, list[tuple[str, str]]] = {}

    def _ok(fname: str) -> bool:
        return bool(fname) and (media_dir is None or (media_dir / fname).is_file())

    for it in (manifest_items or []):
        if not isinstance(it, dict):
            continue
        rn = int(it.get("run_number") or 0)
        if rn <= 0:
            continue
        slides = it.get("slides") if isinstance(it.get("slides"), dict) else {}
        pages = slides.get("pages") if isinstance(slides.get("pages"), list) else []
        if pages and isinstance(pages[0], dict):
            sf = str(pages[0].get("file") or "")
            if _ok(sf):
                slide1_by_run[rn] = sf
        for im in (it.get("images") or []):
            if not isinstance(im, dict):
                continue
            f = str(im.get("file") or "")
            lbl = str(im.get("label") or "").strip()
            if _ok(f):
                run_imgs.setdefault(rn, []).append((lbl.lower(), f))
                if lbl:
                    by_name[f"r{rn:02d}-{lbl}".lower()] = f
        flow = it.get("flow_media") if isinstance(it.get("flow_media"), dict) else {}
        for fim in (flow.get("images") or []):
            if isinstance(fim, dict):
                f = str(fim.get("file") or "")
                lbl = str(fim.get("label") or fim.get("title") or "").strip()
                if _ok(f):
                    run_imgs.setdefault(rn, []).append((lbl.lower(), f))

    if isinstance(gpu_lab, dict):
        for ch in ((gpu_lab.get("llm_eval") or {}).get("charts") or []):
            if isinstance(ch, dict) and _ok(str(ch.get("file") or "")):
                f = str(ch["file"])
                by_name[Path(f).stem.replace("gpu-lab-", "colab-oss-").lower()] = f
        ab = (gpu_lab.get("lora_visuals") or {}).get("ab_compare")
        if isinstance(ab, dict) and _ok(str(ab.get("file") or "")):
            by_name["colab-oss-lora-ab-compare"] = str(ab["file"])
        for row in ((gpu_lab.get("qlora_vlm") or {}).get("vlm_judge_scores") or []):
            if isinstance(row, dict) and row.get("source_file") and _ok(str(row.get("file") or "")):
                by_name[Path(str(row["source_file"])).name.lower()] = str(row["file"])
                by_name[Path(str(row["source_file"])).stem.lower()] = str(row["file"])
        for cand in ((gpu_lab.get("weekly_evolution") or {}).get("lora_v2_candidates") or []):
            if isinstance(cand, dict) and cand.get("source_file") and _ok(str(cand.get("file") or "")):
                by_name[Path(str(cand["source_file"])).name.lower()] = str(cand["file"])
                by_name[Path(str(cand["source_file"])).stem.lower()] = str(cand["file"])
        if media_dir and media_dir.is_dir():
            for p in media_dir.iterdir():
                if p.is_file() and p.suffix.lower() in (".webp", ".jpg", ".jpeg", ".png"):
                    by_name.setdefault(p.name.lower(), p.name)
    return by_name, slide1_by_run, run_imgs


def _match_image_file(
    rel_path: str,
    run_num: int,
    by_name: dict[str, str],
    slide1_by_run: dict[int, str],
    run_imgs: dict[int, list[tuple[str, str]]],
) -> str:
    p = Path(rel_path or "")
    name_low = p.name.lower()
    stem_low = p.stem.lower()
    if name_low in by_name:
        return by_name[name_low]
    if stem_low in by_name:
        return by_name[stem_low]
    if run_num > 0:
        if any(tok in stem_low for tok in ("幻灯片第1页", "slide-01", "slide_01", "slide1")) and run_num in slide1_by_run:
            return slide1_by_run[run_num]
        cands = run_imgs.get(run_num) or []
        clean_stem = re.sub(r"^r\d+-", "", stem_low)
        for lbl, fname in cands:
            if lbl and (lbl == clean_stem or lbl in clean_stem or clean_stem in lbl):
                return fname
        if len(cands) == 1:
            return cands[0][1]
    return ""


def _resolve_vault_note(vault_root: Path | None, rel_path: str) -> Path | None:
    """Direct O(1) lookup of rel_path under vault_root (eliminates full-vault rglob scan)."""
    if not vault_root or not rel_path or not vault_root.is_dir():
        return None
    rel = Path(rel_path)
    if rel.is_absolute() or ".." in rel.parts:
        return None
    if any(part.startswith(".") for part in rel.parts) or (rel.parts and rel.parts[0] in sm.EXCLUDED_TOP_DIRS):
        return None
    if rel.suffix.lower() != ".md" or sm.SENSITIVE_FILENAME_RE.search(rel.name):
        return None
    cand = vault_root / rel
    return cand if cand.is_file() else None


def enrich_rag_bundle(
    bundle: dict[str, Any],
    *,
    vault_root: Path = DEFAULT_VAULT,
    media_dir: Path | None = None,
    manifest_items: list[dict] | None = None,
    gpu_lab: dict | None = None,
    audit: bool = True,
    chunk_cache_path: Path | None = None,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Incrementally enrich base RAG bundle (direct stat lookup + per-note chunk cache, zero full rglob)."""
    raw_docs = bundle.get("docs") or []
    base_docs = [dict(d) for d in raw_docs if isinstance(d, dict) and not d.get("parent_id")]
    by_name, slide1_by_run, run_imgs = _build_staged_image_map(media_dir, manifest_items, gpu_lab)

    cpath = chunk_cache_path if chunk_cache_path is not None else (KIT_DIR / ".rag_chunk_cache.json")
    chunk_cache: dict[str, dict[str, Any]] = {}
    if cpath and cpath.is_file():
        try:
            loaded_cc = json.loads(cpath.read_text(encoding="utf-8"))
            if isinstance(loaded_cc, dict):
                chunk_cache = loaded_cc
        except Exception:
            chunk_cache = {}
    cache_dirty = False
    freshly_chunked_blobs: list[str] = []

    counters: Counter = Counter()
    enriched: list[dict[str, Any]] = []
    extra_chunks: list[dict[str, Any]] = []
    stats = {"base_docs": len(base_docs), "upgraded_heads": 0, "added_chunks": 0, "mapped_images": 0, "run_tagged": 0, "cache_hits": 0}

    for d in base_docs:
        mt = str(d.get("media_type") or d.get("type") or "note").lower()
        if mt == "visual":
            mt = "image"
        rel_path = str(d.get("path") or "").strip()
        title = str(d.get("title") or "").strip()
        group = str(d.get("group") or "legacy").lower()
        rn = _extract_run_number(title, rel_path, group)
        if rn > 0:
            d["run_number"] = rn
            stats["run_tagged"] += 1

        if mt == "image":
            img_f = _match_image_file(rel_path, rn, by_name, slide1_by_run, run_imgs)
            if img_f:
                d["image_file"] = img_f
                stats["mapped_images"] += 1
            enriched.append(d)
            continue

        note_p = _resolve_vault_note(vault_root, rel_path) if mt == "note" else None
        if note_p is not None:
            try:
                st = note_p.stat()
                max_extra = 8 if (group.startswith("box") or "00-每日惊喜盒" in rel_path) else 4
                ce = chunk_cache.get(rel_path)
                if (
                    isinstance(ce, dict)
                    and ce.get("size") == st.st_size
                    and ce.get("mtime_ns") == st.st_mtime_ns
                    and ce.get("max_extra") == max_extra
                ):
                    head = str(ce.get("head") or "")
                    sec_chunks = [(str(x[0]), str(x[1])) for x in (ce.get("chunks") or []) if isinstance(x, list) and len(x) == 2]
                    stats["cache_hits"] += 1
                else:
                    raw_text = note_p.read_text(encoding="utf-8", errors="ignore")
                    _, body = sm.split_frontmatter(raw_text)
                    head, sec_chunks = _chunk_note(body, counters, max_extra=max_extra)
                    chunk_cache[rel_path] = {
                        "size": st.st_size,
                        "mtime_ns": st.st_mtime_ns,
                        "max_extra": max_extra,
                        "head": head,
                        "chunks": [[h, c] for h, c in sec_chunks],
                    }
                    cache_dirty = True
                    freshly_chunked_blobs.append(head)
                    freshly_chunked_blobs.extend(f"{h} {c}" for h, c in sec_chunks)

                if len(head) > len(str(d.get("summary") or "")):
                    d["summary"] = head
                    stats["upgraded_heads"] += 1
                parent_id = str(d.get("id") or "")
                for ci, (sec_h, sec_txt) in enumerate(sec_chunks, start=1):
                    chunk_title = f"{title} · {sec_h}" if sec_h else f"{title} (续{ci})"
                    ch_doc: dict[str, Any] = {
                        "id": f"{parent_id}#c{ci}",
                        "parent_id": parent_id,
                        "chunk_index": ci,
                        "section": sec_h,
                        "title": chunk_title,
                        "folder": d.get("folder", ""),
                        "group": d.get("group", "legacy"),
                        "path": rel_path,
                        "tags": list(d.get("tags") or [])[:8],
                        "keywords": list(d.get("keywords") or [])[:12],
                        "summary": sec_txt[:1800],
                        "type": "note",
                        "media_type": "note",
                    }
                    if rn > 0:
                        ch_doc["run_number"] = rn
                    extra_chunks.append(ch_doc)
                    stats["added_chunks"] += 1
            except Exception:
                pass
        enriched.append(d)

    if cache_dirty and cpath:
        try:
            publish_precompute.write_bytes_if_changed(cpath, publish_precompute.compact_json_bytes(chunk_cache))
        except Exception:
            pass

    all_docs = enriched + extra_chunks
    out = dict(bundle)
    out["docs"] = all_docs
    out["total_docs"] = len(base_docs)
    out["total_chunks"] = len(all_docs)
    out["extra_chunks"] = len(extra_chunks)
    if audit:
        if freshly_chunked_blobs:
            leaks = sm.audit_text_payload("\n".join(freshly_chunked_blobs), label="enriched_rag_delta")
            if leaks:
                raise RuntimeError(f"RAG bundle privacy audit failed: {leaks[:5]}")
        elif not bundle.get("hygiene_clean"):
            raw_out = json.dumps(out, ensure_ascii=False)
            leaks = sm.audit_text_payload(raw_out, label="enriched_vault_rag_bundle")
            if leaks:
                raise RuntimeError(f"RAG bundle privacy audit failed: {leaks[:5]}")
    return out, stats


def _rag_tokenize(text: str) -> list[str]:
    low = (text or "").lower()
    tokens: list[str] = []
    for w in _RE_EN.findall(low):
        if w not in _STOP_EN:
            tokens.append(w)
    for run in _RE_CJK.findall(low):
        n = len(run)
        if n == 1:
            tokens.append(run)
            continue
        for i in range(n - 1):
            bg = run[i : i + 2]
            if bg not in _STOP_CJK:
                tokens.append(bg)
    return tokens


def _title_norm(title: str) -> str:
    s = re.sub(r"^(?:\[[^\]]+\]\s*)+", "", title or "")
    s = re.sub(r"\s*·\s*[^·]{1,36}$", "", s)
    s = re.sub(r"[\s\-_|｜：:，,。！？!?.（）()【】\[\]“”\"'‘’]+", "", s).lower()
    return s[:22]


def _strip_abs_paths(text: str) -> str:
    return re.sub(r"/(?:Users|home|var|opt|etc)/[^\s\"'<>|]+", "[local-path]", str(text or ""))


def _infer_media_type(raw: dict[str, Any]) -> str:
    explicit = str(raw.get("media_type") or "").lower().strip()
    if explicit in _MEDIA_TYPES:
        return explicit
    if explicit in ("visual", "img", "photo"):
        return "image"
    if explicit in ("ppt", "slide", "slides"):
        return "pptx"
    if explicit in ("mp4", "clip", "short", "movie"):
        return "video"
    raw_type = str(raw.get("type") or raw.get("kind") or "").lower().strip()
    raw_group = str(raw.get("group") or "").lower().strip()
    ext = Path(str(raw.get("path") or raw.get("file") or raw.get("image_file") or "")).suffix.lower()
    if raw_type in _MEDIA_TYPES:
        return raw_type
    if raw_type in ("visual", "img") or raw_group in ("visual", "visual_index") or ext in (".png", ".jpg", ".jpeg", ".webp"):
        return "image"
    if raw_type == "pdf" or ext == ".pdf":
        return "pdf"
    if raw_type in ("ppt", "pptx", "slides") or ext in (".ppt", ".pptx"):
        return "pptx"
    if raw_type in ("video", "mp4") or ext in (".mp4", ".mov", ".webm", ".mkv"):
        return "video"
    return "note"


def _normalize_csr_doc(raw: dict[str, Any], idx: int, media_dir: Path | None, orig_row: int) -> dict[str, Any]:
    title = _strip_abs_paths(raw.get("title") or raw.get("name") or f"笔记 #{idx + 1}").strip()
    rel_path = _strip_abs_paths(raw.get("path") or raw.get("rel_path") or "").strip()[:180]
    folder = _strip_abs_paths(raw.get("folder") or raw.get("top_folder") or raw.get("category") or "其他").strip()
    media_type = _infer_media_type(raw)
    raw_group = str(raw.get("group") or "").lower().strip()
    if not raw_group:
        raw_group = "visual" if media_type == "image" else ("box" if ("惊喜盒" in folder or "box" in folder.lower()) else "legacy")
    tags = [str(t).strip() for t in (raw.get("tags") or []) if str(t).strip()][:12]
    keywords = [str(k).strip() for k in (raw.get("keywords") or []) if str(k).strip()][:16]
    summary = re.sub(r"\s+", " ", _strip_abs_paths(raw.get("summary") or raw.get("excerpt") or raw.get("caption") or "").strip())[:2000]
    img_cand = Path(str(raw.get("image_file") or raw.get("file") or "")).name if media_type == "image" else ""
    if img_cand and media_dir is not None and not (media_dir / img_cand).is_file():
        img_cand = ""
    rn_val = raw.get("run_number") or raw.get("source_run") or 0
    try:
        rn = int(rn_val) if 1 <= int(rn_val) <= 999 else 0
    except (TypeError, ValueError):
        rn = 0
    return {
        "id": str(raw.get("id") or raw.get("key") or f"doc-{idx}"),
        "parent_id": str(raw.get("parent_id") or "").strip(),
        "chunk_index": int(raw.get("chunk_index") or 0),
        "section": str(raw.get("section") or "").strip()[:48],
        "run_number": rn,
        "is_catalog": any(h in title for h in _CATALOG_TITLE_HINTS),
        "is_news": any(h in title.lower() for h in _NEWS_TITLE_HINTS),
        "title_norm": _title_norm(title),
        "title": title,
        "folder": folder,
        "group": raw_group,
        "type": "image" if media_type == "image" else ("note" if media_type == "note" else media_type),
        "media_type": media_type,
        "path": rel_path,
        "tags": tags,
        "keywords": keywords,
        "summary": summary,
        "image_file": img_cand,
        "_orig_row": orig_row,
    }


def _clean_md_plain(text: str) -> str:
    s = _RE_MD_FM.sub("", str(text or ""))
    s = _RE_MD_IMG.sub("", s)
    s = _RE_MD_LINK.sub(r"\1", s)
    s = _RE_LATEX_BLOCK.sub("", s)
    s = _RE_MD_MARK.sub(" ", s)
    if _hygiene:
        s = _hygiene.strip_emoji_and_latex(s)
    s = re.sub(r"[ \t]+", " ", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def fold_manifest_docs_for_rag(
    manifest_items: list[dict[str, Any]],
    existing_note_runs: set[int],
    media_dir: Path | None,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for it in (manifest_items or []):
        if not isinstance(it, dict):
            continue
        rn = int(it.get("run_number") or 0)
        if rn <= 0 or rn in existing_note_runs:
            continue
        topic = _clean_md_plain(it.get("topic") or "")[:96]
        v = it.get("visual") if isinstance(it.get("visual"), dict) else {}
        short_t = _clean_md_plain(v.get("short_title") or "")[:64]
        raw_md = str(it.get("markdown") or "")
        summary_s = _clean_md_plain(it.get("summary") or v.get("for_you_one") or "")
        if (not topic and not short_t) or (len(raw_md) < 200 and len(summary_s) < 60):
            continue
        for_you = "；".join(_clean_md_plain(x) for x in (v.get("for_you") or [])[:4] if x)
        pillar = _PILLAR_CN.get(str(v.get("pillar") or ""), "灵感盒")
        title = f"R{rn:02d}｜{topic or short_t}"
        tags = [t for t in (pillar, f"R{rn:02d}", short_t[:16]) if t]
        img_file = Path(str(it.get("cover") or "")).name
        if img_file and media_dir and not (media_dir / img_file).is_file():
            img_file = ""
        matches = list(_RE_H2_SPLIT.finditer(raw_md))
        lead_plain = _clean_md_plain(raw_md[: matches[0].start()] if matches else raw_md)
        head_summary = "\n".join(p for p in (f"核心结论：{for_you}" if for_you else "", summary_s, lead_plain) if p)[:2000] or _clean_md_plain(raw_md)[:2000]
        parent_id = f"man-r{rn:02d}"
        out.append({
            "id": parent_id, "title": title, "folder": "00-每日惊喜盒", "group": "box",
            "type": "note", "media_type": "note", "path": f"00-每日惊喜盒/R{rn:02d}.md",
            "tags": tags, "keywords": [pillar, f"R{rn:02d}", f"第{rn}期"],
            "run_number": rn, "image_file": img_file, "summary": head_summary,
        })
        c_idx = 0
        for mi, m in enumerate(matches):
            sec_title = _clean_md_plain(m.group(1))[:44]
            sec_end = matches[mi + 1].start() if mi + 1 < len(matches) else len(raw_md)
            sec_body = _clean_md_plain(raw_md[m.end() : sec_end])
            if len(sec_body) < 100:
                continue
            for start in range(0, min(len(sec_body), 6000), 1900):
                piece = sec_body[start : start + 2000].strip()
                if len(piece) < 90:
                    continue
                c_idx += 1
                out.append({
                    "id": f"{parent_id}#c{c_idx}", "parent_id": parent_id, "chunk_index": c_idx,
                    "section": sec_title, "title": f"{title} · {sec_title}" if sec_title else title,
                    "folder": "00-每日惊喜盒", "group": "box", "type": "note", "media_type": "note",
                    "path": f"00-每日惊喜盒/R{rn:02d}.md", "tags": tags, "keywords": [pillar, f"R{rn:02d}", sec_title],
                    "run_number": rn, "image_file": img_file, "summary": piece,
                })
    return out


def _npy_bytes(arr: Any, descr: str, shape: tuple[int, ...]) -> bytes:
    raw = arr.tobytes() if hasattr(arr, "tobytes") else bytes(arr)
    hdr = f"{{'descr': '{descr}', 'fortran_order': False, 'shape': {shape!r}, }}".encode("ascii")
    pad = (64 - ((10 + len(hdr) + 1) % 64)) % 64
    hdr_padded = hdr + (b" " * pad) + b"\n"
    return b"\x93NUMPY\x01\x00" + struct.pack("<H", len(hdr_padded)) + hdr_padded + raw


def _write_npz_arrays(dst: Path, arrays_dict: dict[str, tuple[Any, str, tuple[int, ...]]]) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=4) as zf:
            for name, (arr, descr, shape) in arrays_dict.items():
                if _np is not None and isinstance(arr, _np.ndarray):
                    buf = io.BytesIO()
                    _np.save(buf, arr, allow_pickle=False)
                    zf.writestr(f"{name}.npy", buf.getvalue())
                else:
                    zf.writestr(f"{name}.npy", _npy_bytes(arr, descr, shape))
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def build_rag_csr_snapshot(
    bundle: dict[str, Any],
    vec_src: Path | None,
    stage_dir: Path,
    source_sig: str,
    *,
    media_dir: Path | None = None,
    manifest_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Pre-build vault_rag_csr.npz + vault_rag_meta.json (bit-compatible with web/rag_index.py)."""
    raw_docs = bundle.get("docs") or []
    docs: list[dict[str, Any]] = []
    for orig_i, d in enumerate(raw_docs):
        if not isinstance(d, dict):
            continue
        if _hygiene is not None:
            noisy, _ = _hygiene.is_backend_noise(
                str(d.get("title") or d.get("name") or ""),
                str(d.get("path") or d.get("rel_path") or ""),
                str(d.get("folder") or d.get("top_folder") or d.get("category") or ""),
                str(d.get("summary") or d.get("excerpt") or d.get("caption") or ""),
            )
            if noisy:
                continue
        docs.append(_normalize_csr_doc(d, len(docs), media_dir, orig_i))
    existing_ids = {d["id"] for d in docs}
    existing_note_runs = {d["run_number"] for d in docs if d["run_number"] > 0 and d["media_type"] == "note"}
    if manifest_items and len(raw_docs) >= 20:
        for md_doc in fold_manifest_docs_for_rag(manifest_items, existing_note_runs, media_dir):
            if md_doc["id"] not in existing_ids:
                docs.append(_normalize_csr_doc(md_doc, len(docs), media_dir, -1))
                existing_ids.add(md_doc["id"])

    df: dict[str, int] = {}
    doc_lens = array.array("I")
    folder_counts: Counter[str] = Counter()
    media_counts: dict[str, int] = {mt: 0 for mt in _MEDIA_TYPES}
    chunk_count = 0
    per_doc_toks: list[tuple[Counter[str], Counter[str], Counter[str], Counter[str]]] = []

    for d in docs:
        if d["parent_id"]:
            chunk_count += 1
        else:
            folder_counts[d["folder"]] += 1
            media_counts[d["media_type"]] = media_counts.get(d["media_type"], 0) + 1
        t_list = _rag_tokenize(d["title"])
        k_list = _rag_tokenize(" ".join(d["tags"] + d["keywords"]))
        f_list = _rag_tokenize(d["folder"])
        s_list = _rag_tokenize(d["summary"])
        doc_lens.append(max(1, len(t_list) + len(k_list) + len(s_list)))
        t_c, k_c, f_c, s_c = Counter(t_list), Counter(k_list), Counter(f_list), Counter(s_list)
        per_doc_toks.append((t_c, k_c, f_c, s_c))
        seen = set(t_c)
        seen.update(k_c)
        seen.update(f_c)
        seen.update(s_c)
        for term in seen:
            df[term] = df.get(term, 0) + 1

    n_docs = max(1, len(docs))
    avg_dl = sum(doc_lens) / n_docs if doc_lens else 1.0
    terms: list[str] = []
    term_id: dict[str, int] = {}
    term_off = array.array("I")
    term_idf = array.array("f")
    offset = 0
    for tid, (term, plen) in enumerate(df.items()):
        terms.append(term)
        term_id[term] = tid
        term_off.append(offset)
        term_idf.append(math.log(1.0 + (n_docs - plen + 0.5) / (plen + 0.5)))
        offset += plen
    term_off.append(offset)

    csr_idx = array.array("I", [0]) * offset
    csr_tf = array.array("f", [0.0]) * offset
    cursor = array.array("I", term_off[:-1])
    for idx, (t_c, k_c, f_c, s_c) in enumerate(per_doc_toks):
        all_t = set(t_c)
        all_t.update(k_c)
        all_t.update(f_c)
        all_t.update(s_c)
        for term in all_t:
            tid = term_id[term]
            pos = cursor[tid]
            csr_idx[pos] = idx
            csr_tf[pos] = (
                4.2 * t_c.get(term, 0)
                + 3.0 * k_c.get(term, 0)
                + 1.6 * f_c.get(term, 0)
                + 1.15 * s_c.get(term, 0)
            )
            cursor[tid] = pos + 1

    arrays_out: dict[str, tuple[Any, str, tuple[int, ...]]] = {
        "csr_idx": (csr_idx, "<u4", (len(csr_idx),)),
        "csr_tf": (csr_tf, "<f4", (len(csr_tf),)),
        "term_off": (term_off, "<u4", (len(term_off),)),
        "term_idf": (term_idf, "<f4", (len(term_idf),)),
        "doc_lens": (doc_lens, "<u4", (len(doc_lens),)),
    }
    has_vectors = False
    if vec_src and vec_src.is_file() and _np is not None and len(docs) > 0:
        try:
            with _np.load(vec_src, allow_pickle=False) as z:
                arr = next((z[k] for k in ("embeddings", "vectors", "doc_vectors") if k in z.files), None)
                if arr is None:
                    arr = next((z[k] for k in z.files if getattr(z[k], "ndim", 0) == 2), None)
                if arr is not None and arr.ndim == 2 and arr.shape[0] > 0:
                    src32 = _np.asarray(arr, dtype=_np.float32)
                    norms = _np.linalg.norm(src32, axis=1, keepdims=True)
                    norms = _np.where(norms > 1e-8, norms, 1.0)
                    src16 = (src32 / norms).astype(_np.float16)
                    doc_to_row = _np.full(len(docs), -1, dtype=_np.int32)
                    if "doc_ids" in z.files and len(z["doc_ids"]) == src16.shape[0]:
                        id_map = {str(raw_id): ri for ri, raw_id in enumerate(z["doc_ids"])}
                        for i, d in enumerate(docs):
                            row = id_map.get(d["id"])
                            if row is None and d["parent_id"]:
                                row = id_map.get(d["parent_id"])
                            if row is not None:
                                doc_to_row[i] = row
                    else:
                        id_map = {}
                        for i, d in enumerate(docs):
                            orig = int(d.get("_orig_row", -1))
                            if 0 <= orig < src16.shape[0]:
                                doc_to_row[i] = orig
                                id_map[d["id"]] = orig
                        for i, d in enumerate(docs):
                            if doc_to_row[i] < 0 and d["parent_id"] in id_map:
                                doc_to_row[i] = id_map[d["parent_id"]]
                    if int(_np.sum(doc_to_row >= 0)) > 0:
                        arrays_out["vectors"] = (src16, "<f2", tuple(src16.shape))
                        arrays_out["doc_to_row"] = (doc_to_row, "<i4", (len(doc_to_row),))
                        has_vectors = True
        except Exception:
            pass

    _write_npz_arrays(stage_dir / "vault_rag_csr.npz", arrays_out)
    unique_total = sum(media_counts.values())
    text_docs = media_counts["note"]
    meta_out = {
        "schema_version": 1,
        "source_sig": source_sig,
        "pre_cleaned": True,
        "updated_at": str(bundle.get("updated_at") or ""),
        "model": str(bundle.get("model") or "hybrid-bm25"),
        "avg_dl": avg_dl,
        "total_docs": unique_total,
        "total_chunks": len(docs),
        "extra_chunks": chunk_count,
        "text_docs": text_docs,
        "visual_docs": max(0, unique_total - text_docs),
        "media_counts": media_counts,
        "folder_counts": dict(folder_counts),
        "folders": [f for f, _ in folder_counts.most_common(12)],
        "has_vectors": has_vectors,
        "terms": terms,
        "docs": docs,
    }
    publish_precompute.write_bytes_if_changed(stage_dir / "vault_rag_meta.json", publish_precompute.compact_json_bytes(meta_out), precompress=False)
    return {
        "source_sig": source_sig,
        "total_docs": unique_total,
        "total_chunks": len(docs),
        "terms": len(terms),
        "has_vectors": has_vectors,
    }


def main() -> int:
    publish_precompute.lower_process_priority()
    kit = KIT_DIR
    src = kit / "colab_oss_eval_results" / "vault_rag_bundle.json"
    vecs = kit / "colab_oss_eval_results" / "vault_rag_vectors.npz"
    stage_dir = kit / "box-stage"
    manifest = json.loads((stage_dir / "manifest.json").read_text(encoding="utf-8")) if (stage_dir / "manifest.json").is_file() else {}
    gpu_lab = json.loads((stage_dir / "gpu-lab.json").read_text(encoding="utf-8")) if (stage_dir / "gpu-lab.json").is_file() else {}
    bundle = json.loads(src.read_text(encoding="utf-8"))
    enriched, stats = enrich_rag_bundle(
        bundle,
        vault_root=DEFAULT_VAULT,
        media_dir=stage_dir / "media",
        manifest_items=manifest.get("items") or [],
        gpu_lab=gpu_lab,
        audit=True,
    )
    enriched["hygiene_clean"] = True
    raw = publish_precompute.compact_json_bytes(enriched)
    for dst in (src, stage_dir / "vault_rag_bundle.json"):
        publish_precompute.write_bytes_if_changed(dst, raw)
    sig = publish_precompute.sha256_bytes(raw)[:16]
    csr_meta = build_rag_csr_snapshot(
        enriched,
        vecs if vecs.is_file() else None,
        stage_dir,
        sig,
        media_dir=stage_dir / "media",
        manifest_items=manifest.get("items") or [],
    )
    print(f"ENRICH_OK: {stats} | csr={csr_meta} | size_mb={round(len(raw)/1048576, 2)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
