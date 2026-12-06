#!/usr/bin/env python3
"""P1 RAG enricher: ## section chunking (parent_id vector sharing, zero GPU) + staged image thumbnail mapping."""

from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
for _cand in (_HERE, _HERE / "archive", _HERE.parent / "colab"):
    if _cand.is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
import colab_obsidian_starmap as sm  # type: ignore

DEFAULT_VAULT = sm.DEFAULT_VAULT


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

    # Fallback: long note without ## headings -> slice cleaned full body into 1700-char chunks past head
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

    # Skip leading sections already covered by head_2000, then greedily pack remaining sections into ~1750-char chunks.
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
        # If a single section is > 1800 chars, emit it in 1-2 clean slices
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
    """Build verified staged media lookup maps (exact filename, slide-1 per run, labeled images per run)."""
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
                stem = Path(f).stem.replace("gpu-lab-", "colab-oss-")
                by_name[stem.lower()] = f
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


def enrich_rag_bundle(
    bundle: dict[str, Any],
    *,
    vault_root: Path = DEFAULT_VAULT,
    media_dir: Path | None = None,
    manifest_items: list[dict] | None = None,
    gpu_lab: dict | None = None,
    audit: bool = True,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Enrich base RAG bundle with 2000-char heads, ## section chunks (parent_id), run_number, and staged image_file."""
    raw_docs = bundle.get("docs") or []
    base_docs = [dict(d) for d in raw_docs if isinstance(d, dict) and not d.get("parent_id")]
    by_name, slide1_by_run, run_imgs = _build_staged_image_map(media_dir, manifest_items, gpu_lab)

    # Index Obsidian markdown files by relative path (case-preserving + cleaned key)
    vault_md: dict[str, Path] = {}
    if vault_root and vault_root.is_dir():
        for p in vault_root.rglob("*.md"):
            rel = p.relative_to(vault_root)
            if any(part.startswith(".") for part in rel.parts) or rel.parts[0] in sm.EXCLUDED_TOP_DIRS:
                continue
            if sm.SENSITIVE_FILENAME_RE.search(p.name):
                continue
            vault_md[str(rel)] = p

    counters: Counter = Counter()
    enriched: list[dict[str, Any]] = []
    extra_chunks: list[dict[str, Any]] = []
    stats = {"base_docs": len(base_docs), "upgraded_heads": 0, "added_chunks": 0, "mapped_images": 0, "run_tagged": 0}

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

        if mt == "note" and rel_path in vault_md:
            try:
                raw_text = vault_md[rel_path].read_text(encoding="utf-8", errors="ignore")
                _, body = sm.split_frontmatter(raw_text)
                max_extra = 8 if (group.startswith("box") or "00-每日惊喜盒" in rel_path) else 4
                head, sec_chunks = _chunk_note(body, counters, max_extra=max_extra)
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

    all_docs = enriched + extra_chunks
    out = dict(bundle)
    out["docs"] = all_docs
    out["total_docs"] = len(base_docs)
    out["total_chunks"] = len(all_docs)
    out["extra_chunks"] = len(extra_chunks)
    if audit:
        raw_out = json.dumps(out, ensure_ascii=False)
        leaks = sm.audit_text_payload(raw_out, label="enriched_vault_rag_bundle")
        if leaks:
            raise RuntimeError(f"RAG bundle privacy audit failed: {leaks[:5]}")
    return out, stats


def main() -> int:
    kit = Path.home() / ".ultra-kit"
    src = kit / "colab_oss_eval_results" / "vault_rag_bundle.json"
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
    text = json.dumps(enriched, ensure_ascii=False) + "\n"
    for dst in (src, stage_dir / "vault_rag_bundle.json"):
        tmp = dst.with_suffix(".json.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst)
    print(f"ENRICH_OK: {stats} | size_mb={round(len(text.encode('utf-8'))/1048576, 2)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
