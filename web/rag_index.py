"""CSR flat-array hybrid index & dual-layer incremental RRF retriever for surprise-box."""

from __future__ import annotations

import array
import ctypes
import gc
import math
import re
from collections import Counter
from pathlib import Path

import fast_cache
import lab_routes
import rag_store

try:
    import box_content_hygiene as _hygiene  # type: ignore
except Exception:
    _hygiene = None

try:
    import numpy as np  # type: ignore
except Exception:
    np = None

MEDIA_TYPES = ("note", "image", "pdf", "pptx", "video")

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
_CATALOG_QUERY_HINTS = ("总目", "年鉴", "总表", "清单", "复盘", "跨期", "大串烧", "全部", "汇总")
_NEWS_TITLE_HINTS = ("早报", "机会雷达", "热点雷达", "daily briefing", "aihot")
_NEWS_QUERY_HINTS = ("早报", "雷达", "新闻", "热点", "今日", "今天", "最近", "昨天", "2026-", "动态", "消息")
_PILLAR_CN = {"money": "副业收钱", "ai": "AI与提效", "decision": "决策算账", "sport": "耐力运动"}
_QUERY_SYNONYMS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("刷屏", "刷手机", "防沉迷", "戒手机", "注意力"), "注意力 专注 精力 多巴胺 习惯"),
    (("臃肿", "堆功能", "越改越复杂", "做减法"), "加法 减法 盲区 删减"),
    (("买断", "卖断", "一次性买断"), "一次性 买断 订阅 现金流"),
    (("伤膝", "护膝", "膝盖", "跑姿"), "跑步 膝盖 力量训练 关节 损伤"),
    (("外包", "代写", "初级活", "手生"), "外包 初级 技能 退化 返工 审稿"),
    (("冰浴", "冰水", "止痛药", "恢复"), "冰水 止痛药 恢复 肌纤维 炎症"),
    (("量化", "4-bit", "显存", "自建"), "量化 显存 推理 速度 精度"),
)
_RE_EN = re.compile(r"[a-z0-9][a-z0-9._+-]{1,24}")
_RE_CJK = re.compile(r"[\u4e00-\u9fff]+")
_RE_PHRASE_SPLIT = re.compile(r"[\s,，。？！?!/、：:；;（）()《》“”\"']+")
_RE_H2_SPLIT = re.compile(r"(?m)^##+\s+(.+)$")
_RE_MD_FM = re.compile(r"^---\s*\n[\s\S]*?\n---\s*\n?")
_RE_MD_IMG = re.compile(r"!\[[^\]]*\]\([^)]+\)|!\[\[[^\]]+\]\]")
_RE_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_RE_MD_MARK = re.compile(r"[#*`>]+")
_RE_LATEX_BLOCK = re.compile(r"\$\$[\s\S]*?\$\$|\$[^$\n]{1,120}\$")
_RE_ABS_PATH = re.compile(r"/(?:Users|home|var|opt|etc)/[^\s\"'<>|]+")
_RE_RUN_TAG = re.compile(r"(?:^|[^A-Za-z0-9])R0*(\d{1,3})(?:[^0-9]|$)", re.I)
_RE_TITLE_PFX = re.compile(r"^(?:\[[^\]]+\]\s*)+")
_RE_TITLE_SFX = re.compile(r"\s*·\s*[^·]{1,36}$")
_RE_TITLE_NORM = re.compile(r"[\s\-_|｜：:，,。！？!?.（）()【】\[\]“”\"'‘’]+")
_RE_WS = re.compile(r"\s+")


def _trim_heap() -> None:
    """Return freed Python/glibc arenas back to Linux OS after full index builds (no-op on macOS)."""
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


def strip_abs_paths(text: str) -> str:
    s = str(text or "")
    if "/" not in s:
        return s
    return _RE_ABS_PATH.sub("[local-path]", s)


def tokenize(text: str) -> list[str]:
    """Lean English word + Chinese 2-gram tokenizer (phrases handle 3+ chars)."""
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


def _infer_media_type(raw: dict) -> str:
    explicit = str(raw.get("media_type") or "").lower().strip()
    if explicit in MEDIA_TYPES:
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
    if raw_type in MEDIA_TYPES:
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


def _extract_run_number(raw: dict, title: str, rel_path: str, folder: str, group: str) -> int:
    val = raw.get("run_number") or raw.get("source_run")
    if isinstance(val, int) and 1 <= val <= 999:
        return val
    if isinstance(val, str) and val.isdigit() and 1 <= int(val) <= 999:
        return int(val)
    if "惊喜盒" in folder or "惊喜盒" in rel_path or group.startswith("box") or re.search(r"^(?:\[[^\]]+\]\s*)?R\d{2}\b", title, re.I):
        for blob in (title, rel_path):
            m = _RE_RUN_TAG.search(blob)
            if m:
                rn = int(m.group(1))
                if 1 <= rn <= 999:
                    return rn
    return 0


def _title_norm(title: str) -> str:
    s = _RE_TITLE_PFX.sub("", title or "")
    s = _RE_TITLE_SFX.sub("", s)
    return _RE_TITLE_NORM.sub("", s).lower()[:22]


def _normalize_doc(
    raw: dict,
    idx: int,
    media_dir: Path | None = None,
    orig_row: int = -1,
    *,
    pre_cleaned: bool = False,
    media_files: frozenset[str] | None = None,
) -> dict:
    raw_title = strip_abs_paths(raw.get("title") or raw.get("name") or f"笔记 #{idx + 1}").strip()
    rel_path = strip_abs_paths(raw.get("path") or raw.get("rel_path") or "").strip()[:180]
    title = raw_title if pre_cleaned else ((_hygiene.clean_human_title(raw_title, rel_path) if _hygiene else "") or raw_title)
    folder = strip_abs_paths(raw.get("folder") or raw.get("top_folder") or raw.get("category") or "其他").strip()
    media_type = _infer_media_type(raw)
    raw_group = str(raw.get("group") or "").lower().strip()
    if not raw_group:
        if media_type == "image":
            raw_group = "visual"
        elif "惊喜盒" in folder or "box" in folder.lower():
            raw_group = "box"
        else:
            raw_group = "legacy"
    doc_type = "image" if media_type == "image" else ("note" if media_type == "note" else media_type)
    tags = [str(t).strip() for t in (raw.get("tags") or []) if str(t).strip()][:12]
    keywords = [str(k).strip() for k in (raw.get("keywords") or []) if str(k).strip()][:16]
    raw_summary = strip_abs_paths(
        raw.get("summary") or raw.get("excerpt") or raw.get("caption") or raw.get("ocr_text") or raw.get("content") or ""
    ).strip()
    if pre_cleaned:
        summary = _RE_WS.sub(" ", raw_summary)[:2000]
    elif _hygiene and raw_summary:
        cleaned_sum = _hygiene.clean_human_excerpt(raw_summary, title=title, max_len=2000)
        summary = cleaned_sum if cleaned_sum else _RE_WS.sub(" ", _hygiene.strip_emoji_and_latex(raw_summary))[:2000]
    else:
        summary = _RE_WS.sub(" ", raw_summary)[:2000]
    img_cand = Path(str(raw.get("image_file") or raw.get("file") or "")).name if media_type == "image" else ""
    if img_cand:
        if media_files is not None:
            if img_cand not in media_files:
                img_cand = ""
        elif media_dir is not None and not (media_dir / img_cand).is_file():
            img_cand = ""
    doc_id = str(raw.get("id") or raw.get("key") or f"doc-{idx}")
    parent_id = str(raw.get("parent_id") or "").strip()
    section = str(raw.get("section") or "").strip()[:48]
    chunk_index = int(raw.get("chunk_index") or 0)
    run_number = _extract_run_number(raw, title, rel_path, folder, raw_group)
    is_catalog = any(h in title for h in _CATALOG_TITLE_HINTS)
    t_low_check = title.lower()
    is_news = any(h in t_low_check for h in _NEWS_TITLE_HINTS)
    return {
        "id": doc_id,
        "parent_id": parent_id,
        "chunk_index": chunk_index,
        "section": section,
        "run_number": run_number,
        "is_catalog": is_catalog,
        "is_news": is_news,
        "title_norm": _title_norm(title),
        "title": title,
        "folder": folder,
        "group": raw_group,
        "type": doc_type,
        "media_type": media_type,
        "path": rel_path,
        "tags": tags,
        "keywords": keywords,
        "summary": summary,
        "image_file": img_cand,
        "_orig_row": orig_row,
    }


def _load_vectors(vec_path: Path | None, docs: list[dict]) -> tuple | None:
    """Load unit-normalized float16 vectors + int32 doc->row map so chunks share parent_id vectors."""
    n_docs = len(docs)
    if not vec_path or np is None or n_docs <= 0:
        return None
    try:
        with np.load(vec_path, allow_pickle=False) as z:
            arr = None
            for k in ("embeddings", "vectors", "doc_vectors", "vec_f16"):
                if k in z.files:
                    arr = z[k]
                    break
            if arr is None:
                for k in z.files:
                    cand = z[k]
                    if getattr(cand, "ndim", 0) == 2:
                        arr = cand
                        break
            if arr is None or arr.ndim != 2 or arr.shape[0] <= 0:
                return None
            src32 = np.asarray(arr, dtype=np.float32)
            norms = np.linalg.norm(src32, axis=1, keepdims=True)
            norms = np.where(norms > 1e-8, norms, 1.0)
            norm32 = src32 / norms
            src16 = norm32.astype(np.float16)

            doc_to_row = np.full(n_docs, -1, dtype=np.int32)
            if "doc_ids" in z.files and len(z["doc_ids"]) == src16.shape[0]:
                id_to_row = {str(raw_id): row_i for row_i, raw_id in enumerate(z["doc_ids"])}
                matched = 0
                for i, d in enumerate(docs):
                    row = id_to_row.get(d["id"])
                    if row is None and d["parent_id"]:
                        row = id_to_row.get(d["parent_id"])
                    if row is not None:
                        doc_to_row[i] = row
                        matched += 1
                return rag_store._prepare_vec_pack(src16, doc_to_row) if matched > 0 else None

            id_to_row: dict[str, int] = {}
            for i, d in enumerate(docs):
                orig = int(d.get("_orig_row", -1))
                if 0 <= orig < src16.shape[0]:
                    doc_to_row[i] = orig
                    id_to_row[d["id"]] = orig
            for i, d in enumerate(docs):
                if doc_to_row[i] >= 0:
                    continue
                pid = d["parent_id"]
                if pid and pid in id_to_row:
                    doc_to_row[i] = id_to_row[pid]
            return rag_store._prepare_vec_pack(src16, doc_to_row)
    except Exception:
        return None


_build_starmap_docs = rag_store.build_starmap_docs
_clean_md_plain = rag_store.clean_md_plain
_build_spark_docs = rag_store.build_spark_docs
_build_manifest_docs = rag_store.build_manifest_docs


def _compile_csr(docs: list[dict]) -> tuple[array.array, array.array, dict[str, int], array.array, array.array, array.array, float, Counter[str], dict[str, int], int]:
    """Single-pass zero-tuple-fragmentation CSR builder using compact C arrays (~14MB vs ~180MB peak)."""
    term_id: dict[str, int] = {}
    df_counts = array.array("I")
    tmp_doc = array.array("I")
    tmp_tid = array.array("I")
    tmp_tf = array.array("f")
    doc_lens = array.array("I")
    folder_counts: Counter[str] = Counter()
    media_counts: dict[str, int] = {mt: 0 for mt in MEDIA_TYPES}
    chunk_count = 0

    for idx, d in enumerate(docs):
        if d["parent_id"]:
            chunk_count += 1
        else:
            folder_counts[d["folder"]] += 1
            media_counts[d["media_type"]] = media_counts.get(d["media_type"], 0) + 1
        t_toks = Counter(tokenize(d["title"]))
        k_toks = Counter(tokenize(" ".join(d["tags"] + d["keywords"])))
        f_toks = Counter(tokenize(d["folder"]))
        s_toks = Counter(tokenize(d["summary"]))
        doc_lens.append(max(1, sum(t_toks.values()) + sum(k_toks.values()) + sum(s_toks.values())))
        terms_set = set(t_toks)
        terms_set.update(k_toks)
        terms_set.update(f_toks)
        terms_set.update(s_toks)
        for term in terms_set:
            tid = term_id.get(term)
            if tid is None:
                tid = len(term_id)
                term_id[term] = tid
                df_counts.append(1)
            else:
                df_counts[tid] += 1
            tmp_doc.append(idx)
            tmp_tid.append(tid)
            tmp_tf.append(
                4.2 * t_toks.get(term, 0)
                + 3.0 * k_toks.get(term, 0)
                + 1.6 * f_toks.get(term, 0)
                + 1.15 * s_toks.get(term, 0)
            )

    n_docs = max(1, len(docs))
    avg_dl = sum(doc_lens) / n_docs if doc_lens else 1.0
    term_off = array.array("I")
    term_idf = array.array("f")
    offset = 0
    for plen in df_counts:
        term_off.append(offset)
        term_idf.append(math.log(1.0 + (n_docs - plen + 0.5) / (plen + 0.5)))
        offset += plen
    term_off.append(offset)
    del df_counts

    csr_idx = array.array("I", [0]) * offset
    csr_tf = array.array("f", [0.0]) * offset
    cursor = array.array("I", term_off[:-1])
    for i in range(len(tmp_tid)):
        tid = tmp_tid[i]
        pos = cursor[tid]
        csr_idx[pos] = tmp_doc[i]
        csr_tf[pos] = tmp_tf[i]
        cursor[tid] = pos + 1
    del tmp_doc, tmp_tid, tmp_tf, cursor
    return csr_idx, csr_tf, term_id, term_off, term_idf, doc_lens, avg_dl, folder_counts, media_counts, chunk_count


def _build_base_only(
    bundle_path: Path,
    vec_path: Path | None,
    starmap_path: Path | None,
    media_dir: Path | None,
) -> dict:
    raw_data = fast_cache.fast_loads(bundle_path.read_bytes())
    raw_docs = raw_data.get("docs") or raw_data.get("documents") or raw_data.get("items") or []
    pre_cleaned = bool(raw_data.get("hygiene_clean") or raw_data.get("pre_cleaned"))
    updated_at = str(raw_data.get("updated_at") or "")
    model_name = str(raw_data.get("model") or "hybrid-bm25")
    fold_manifest_flag = bool(len(raw_docs) >= 20 or raw_data.get("fold_manifest"))
    media_files: frozenset[str] | None = None
    if media_dir and media_dir.is_dir():
        try:
            media_files = frozenset(e.name for e in media_dir.iterdir() if e.is_file())
        except OSError:
            media_files = None

    docs: list[dict] = []
    for orig_i, d in enumerate(raw_docs):
        if not isinstance(d, dict):
            continue
        if not pre_cleaned and _hygiene:
            noisy, _ = _hygiene.is_backend_noise(
                str(d.get("title") or d.get("name") or ""),
                str(d.get("path") or d.get("rel_path") or ""),
                str(d.get("folder") or d.get("top_folder") or d.get("category") or ""),
                str(d.get("summary") or d.get("excerpt") or d.get("caption") or ""),
            )
            if noisy:
                continue
        docs.append(_normalize_doc(d, len(docs), media_dir=media_dir, orig_row=orig_i, pre_cleaned=pre_cleaned, media_files=media_files))
    # Free multi-MB parsed JSON tree immediately before CSR allocation
    del raw_docs, raw_data

    existing_ids = {d["id"] for d in docs}
    for sd in _build_starmap_docs(starmap_path):
        if sd["id"] not in existing_ids:
            docs.append(_normalize_doc(sd, len(docs), media_dir=media_dir, media_files=media_files))
            existing_ids.add(sd["id"])

    existing_note_runs = {d["run_number"] for d in docs if d["run_number"] > 0 and d["media_type"] == "note"}
    csr_idx, csr_tf, term_id, term_off, term_idf, doc_lens, avg_dl, folder_counts, media_counts, chunk_count = _compile_csr(docs)
    vec_pack = _load_vectors(vec_path, docs)
    run_to_idxs, row_to_docs, spark_pools = rag_store.build_aux_maps(docs, vec_pack)
    unique_total = sum(media_counts.values())
    text_docs = media_counts["note"]
    visual_docs = max(0, unique_total - text_docs)
    return {
        "sig": (),
        "ready": len(docs) > 0,
        "updated_at": updated_at,
        "model": model_name,
        "total_docs": unique_total,
        "total_chunks": len(docs),
        "extra_chunks": chunk_count,
        "text_docs": text_docs,
        "visual_docs": visual_docs,
        "media_counts": media_counts,
        "folder_counts": folder_counts,
        "has_vectors": vec_pack is not None,
        "folders": [f for f, _ in folder_counts.most_common(12)],
        "docs": docs,
        "base_count": len(docs),
        "csr_idx": csr_idx,
        "csr_tf": csr_tf,
        "term_id": term_id,
        "term_off": term_off,
        "term_idf": term_idf,
        "doc_lens": doc_lens,
        "avg_dl": avg_dl,
        "vec_pack": vec_pack,
        "run_to_idxs": run_to_idxs,
        "row_to_docs": row_to_docs,
        "spark_pools": spark_pools,
        "existing_ids": existing_ids,
        "existing_note_runs": existing_note_runs,
        "fold_manifest": fold_manifest_flag,
        "has_starmap": "starmap-box-legacy" in existing_ids or "starmap-islands-gaps" in existing_ids,
        "delta_postings": {},
        "delta_doc_lens": array.array("I"),
    }


def build_index(
    bundle_path: Path,
    vec_path: Path | None,
    starmap_path: Path | None = None,
    sig: tuple = (),
    media_dir: Path | None = None,
    sparks_path: Path | None = None,
    manifest_path: Path | None = None,
) -> dict:
    base = _build_base_only(bundle_path, vec_path, starmap_path, media_dir=media_dir)
    extra_docs = _build_spark_docs(sparks_path)
    if manifest_path and base.get("fold_manifest"):
        extra_docs.extend(_build_manifest_docs(manifest_path, base["existing_note_runs"], media_dir=media_dir))
    return rag_store.build_delta_overlay(
        base, extra_docs, normalize_fn=_normalize_doc, tokenize_fn=tokenize, media_dir=media_dir, sig=sig,
    )


def get_index(data_dir: Path, published_dir: Path) -> dict | None:
    bpath = lab_routes.resolve_private_file(data_dir, published_dir, "vault_rag_bundle.json", "rag")
    if not bpath:
        return None
    vpath = lab_routes.resolve_private_file(data_dir, published_dir, "vault_rag_vectors.npz", "rag")
    spath = lab_routes.resolve_private_file(data_dir, published_dir, "starmap_result.json", "starmap")
    sparks_p = data_dir / "sparks.json"
    man_p = published_dir / "manifest.json"
    try:
        bst = bpath.stat()
    except OSError:
        return None
    vst = vpath.stat() if (vpath and vpath.is_file()) else None
    sst = spath.stat() if (spath and spath.is_file()) else None
    spst = sparks_p.stat() if sparks_p.is_file() else None
    mst = man_p.stat() if man_p.is_file() else None

    base_sig = (
        str(bpath), bst.st_mtime_ns, bst.st_size,
        str(vpath or ""), vst.st_mtime_ns if vst else 0, vst.st_size if vst else 0,
        str(spath or ""), sst.st_mtime_ns if sst else 0, sst.st_size if sst else 0,
    )
    delta_sig = (
        spst.st_mtime_ns if spst else 0, spst.st_size if spst else 0,
        mst.st_mtime_ns if mst else 0, mst.st_size if mst else 0,
    )
    full_sig = base_sig + delta_sig
    cached_view = rag_store.get_cached_view(full_sig)
    if cached_view is not None:
        return cached_view

    media_dir = published_dir / "media" if (published_dir / "media").is_dir() else None
    base = rag_store.get_or_build_base(
        data_dir, published_dir, bpath, vpath, spath, base_sig, bst.st_mtime_ns,
        build_base_fn=lambda: _build_base_only(bpath, vpath, spath, media_dir=media_dir),
        load_vectors_fn=_load_vectors,
        resolve_file_fn=lab_routes.resolve_private_file,
        trim_heap_fn=_trim_heap,
    )
    if base is None:
        return None

    extra_docs: list[dict] = []
    if spath and not base.get("has_starmap"):
        extra_docs.extend(_build_starmap_docs(spath))
    if spst:
        extra_docs.extend(_build_spark_docs(sparks_p))
    fold_man = bool(mst and (base.get("fold_manifest") or base.get("base_count", 0) >= 20))
    if fold_man:
        man_key = (base_sig, str(man_p), mst.st_mtime_ns, mst.st_size)
        man_norm = rag_store.get_cached_manifest_docs(
            man_key,
            lambda: [
                {**_normalize_doc(d, i, media_dir=media_dir), "_pre_norm": True}
                for i, d in enumerate(_build_manifest_docs(man_p, base.get("existing_note_runs") or set(), media_dir=media_dir))
            ],
        )
        extra_docs.extend(man_norm)

    view = rag_store.build_delta_overlay(
        base, extra_docs, normalize_fn=_normalize_doc, tokenize_fn=tokenize, media_dir=media_dir, sig=full_sig,
    )
    rag_store.put_cached_view(full_sig, view)
    return view


def extract_snippet(summary: str, phrases: list[str], max_len: int = 210) -> str:
    clean = (summary or "").strip()
    if len(clean) <= max_len:
        return clean
    low = clean.lower()
    pos = -1
    for p in phrases:
        if len(p) >= 2:
            hit = low.find(p)
            if hit >= 0:
                pos = hit
                break
    if pos < 0:
        return clean[:max_len].rstrip() + "..."
    start = max(0, pos - 55)
    end = min(len(clean), start + max_len)
    return ("..." if start > 0 else "") + clean[start:end].strip() + ("..." if end < len(clean) else "")


def retrieve(
    index: dict,
    question: str,
    top_k: int = 5,
    scope: str = "all",
    media_type: str = "all",
    run_number: int = 0,
    exclude_runs: set[int] | None = None,
) -> list[dict]:
    docs = index["docs"]
    if not docs:
        return []
    q = (question or "").strip()
    q_low = q.lower()
    q_toks = set(tokenize(q))
    syn_toks: set[str] = set()
    for triggers, exp_str in _QUERY_SYNONYMS:
        if any(tr in q_low for tr in triggers):
            syn_toks.update(tokenize(exp_str))
    syn_toks.difference_update(q_toks)
    phrases = [p.strip() for p in _RE_PHRASE_SPLIT.split(q_low) if len(p.strip()) >= 2]
    phrases = [p for p in phrases if p not in _STOP_CJK and p not in _STOP_EN][:10]
    want_catalog = any(h in q_low for h in _CATALOG_QUERY_HINTS)
    want_news = any(h in q_low for h in _NEWS_QUERY_HINTS)
    want_cross = run_number > 0 and any(k in q_low for k in ("老笔记", "关联", "历史", "其他期", "跨期", "库里", "对比", "还有哪些"))

    bm25_scores: dict[int, float] = {}
    matched_toks: dict[int, int] = {}
    term_id = index["term_id"]
    term_off = index["term_off"]
    term_idf = index["term_idf"]
    csr_idx = index["csr_idx"]
    csr_tf = index["csr_tf"]
    doc_lens = index["doc_lens"]
    avg_dl = index["avg_dl"] or 1.0
    base_count = int(index.get("base_count", len(doc_lens)))
    delta_postings = index.get("delta_postings") or {}
    delta_doc_lens = index.get("delta_doc_lens")
    n_total = max(1, len(docs))
    k1, b = 1.4, 0.35

    for tok_set, t_weight, count_hit in ((q_toks, 1.0, True), (syn_toks, 0.45, False)):
        for tok in tok_set:
            tid = term_id.get(tok)
            if tid is not None:
                off = term_off[tid]
                end = term_off[tid + 1]
                w_idf = term_idf[tid] * t_weight
                for pos in range(off, end):
                    idx = csr_idx[pos]
                    tf = csr_tf[pos]
                    denom = tf + k1 * (1.0 - b + b * (doc_lens[idx] / avg_dl))
                    bm25_scores[idx] = bm25_scores.get(idx, 0.0) + w_idf * ((tf * (k1 + 1.0)) / denom)
                    if count_hit:
                        matched_toks[idx] = matched_toks.get(idx, 0) + 1
            d_posts = delta_postings.get(tok)
            if d_posts:
                df_est = (term_off[tid + 1] - term_off[tid] if tid is not None else 0) + len(d_posts)
                d_idf = math.log(1.0 + (n_total - df_est + 0.5) / (df_est + 0.5)) * t_weight
                for g_idx, tf in d_posts:
                    dl = delta_doc_lens[g_idx - base_count] if delta_doc_lens is not None else avg_dl
                    denom = tf + k1 * (1.0 - b + b * (dl / avg_dl))
                    bm25_scores[g_idx] = bm25_scores.get(g_idx, 0.0) + d_idf * ((tf * (k1 + 1.0)) / denom)
                    if count_hit:
                        matched_toks[g_idx] = matched_toks.get(g_idx, 0) + 1

    if run_number > 0:
        cur_scale = 0.45 if want_cross else 1.0
        run_map = index.get("run_to_idxs")
        target_idxs = run_map.get(run_number, ()) if isinstance(run_map, dict) else [i for i, d in enumerate(docs) if d["run_number"] == run_number]
        for idx in target_idxs:
            d = docs[idx]
            if d["media_type"] == "note":
                base_b = (32.0 if not d["parent_id"] else 26.0) * cur_scale
            else:
                base_b = 14.0 * cur_scale
            bm25_scores[idx] = bm25_scores.get(idx, 0.0) + base_b

    if len(bm25_scores) >= top_k:
        cand_ids = [idx for idx, _ in sorted(bm25_scores.items(), key=lambda kv: -kv[1])[:160]]
    else:
        cand_ids = list(range(len(docs)))

    max_phrase_bonus = 0.0
    for idx in cand_ids:
        d = docs[idx]
        t_low = d["title"].lower()
        k_low = " ".join(d["tags"] + d["keywords"]).lower()
        s_low = d["summary"].lower()
        bonus = 0.0
        for p in phrases:
            if p in t_low:
                bonus += 6.5
            elif p in k_low:
                bonus += 3.8
            elif p in s_low:
                bonus += 2.2
        if bonus > 0:
            bm25_scores[idx] = bm25_scores.get(idx, 0.0) + bonus
            if bonus > max_phrase_bonus:
                max_phrase_bonus = bonus

    for idx in list(bm25_scores.keys()):
        d = docs[idx]
        s_len = len(d["summary"])
        if not want_catalog and d["is_catalog"]:
            bm25_scores[idx] *= 0.70
        elif media_type == "all":
            if d["media_type"] == "note":
                bm25_scores[idx] *= 0.72 if (s_len < 120 and d["folder"] != "闪念箱") else 1.18
            elif s_len < 140:
                bm25_scores[idx] *= 0.42
        if not want_news and d["is_news"] and run_number <= 0:
            bm25_scores[idx] *= 0.76
        if run_number > 0 and d["run_number"] == run_number:
            bm25_scores[idx] *= 1.65

    def _scope_ok(d: dict) -> bool:
        if exclude_runs and d["run_number"] > 0 and d["run_number"] in exclude_runs:
            return False
        if media_type and media_type != "all":
            want = "image" if media_type == "visual" else media_type
            if d["media_type"] != want:
                return False
        if scope == "box_public":
            if not d["group"].startswith("box"):
                return False
            if d["id"].startswith(("starmap-", "spark-")) or d["folder"] == "闪念箱":
                return False
            return True
        if scope in ("", "all"):
            return True
        if scope == "visual":
            return d["media_type"] == "image" or d["group"] in ("visual", "visual_index")
        if scope == "box":
            return d["group"].startswith("box")
        return d["group"] == scope

    bm25_ranked = sorted(((idx, sc) for idx, sc in bm25_scores.items() if sc > 0.1), key=lambda kv: -kv[1])
    if not bm25_ranked:
        return []
    top_idx, top_bm25 = bm25_ranked[0]
    if run_number <= 0 and len(q_toks) >= 3 and max_phrase_bonus == 0.0 and top_bm25 < 3.5 and matched_toks.get(top_idx, 0) <= 1:
        return []

    bm25_pool = bm25_ranked[:80]
    rrf_scores: dict[int, float] = {}
    rrf_k = 30.0
    for rank, (idx, sc) in enumerate(bm25_pool, start=1):
        rrf_scores[idx] = 0.68 / (rrf_k + rank) + 0.004 * (sc / max(top_bm25, 1e-6))
        if run_number > 0 and docs[idx]["run_number"] == run_number:
            rrf_scores[idx] += 0.075 if docs[idx]["media_type"] == "note" else 0.035

    vec_pack = index.get("vec_pack")
    if vec_pack is not None and np is not None:
        vec_mat = vec_pack[0]
        doc_to_row = vec_pack[1]
        vec_f32 = vec_pack[2] if len(vec_pack) >= 3 else None
        anchor_rows: list[int] = []
        for pass_strict in (True, False):
            for idx, _ in bm25_pool[:16]:
                if idx >= len(doc_to_row):
                    continue
                d = docs[idx]
                if pass_strict and (len(d["summary"]) < 160 or d["is_catalog"] or (not want_news and d["is_news"])):
                    continue
                row = int(doc_to_row[idx])
                if row >= 0 and row not in anchor_rows:
                    anchor_rows.append(row)
                    if len(anchor_rows) >= 3:
                        break
            if anchor_rows:
                break
        if anchor_rows:
            wts = (1.0,) if len(anchor_rows) == 1 else ((0.65, 0.35) if len(anchor_rows) == 2 else (0.55, 0.30, 0.15))
            mat_use = vec_f32 if vec_f32 is not None else vec_mat.astype(np.float32)
            anchor_vec = sum(w * mat_use[r] for w, r in zip(wts, anchor_rows))
            norm = float(np.linalg.norm(anchor_vec))
            if norm > 1e-8:
                sims_u = mat_use @ (anchor_vec / norm)
                k_u = min(50, len(sims_u))
                top_rows = np.argpartition(sims_u, -k_u)[-k_u:]
                top_rows = sorted((int(r) for r in top_rows if float(sims_u[int(r)]) > 0.56), key=lambda r: -float(sims_u[r]))
                row_to_docs = index.get("row_to_docs")
                if isinstance(row_to_docs, dict):
                    for vrk, r in enumerate(top_rows, start=1):
                        for idx in row_to_docs.get(r, ()):
                            if docs[idx]["parent_id"] and idx not in bm25_scores:
                                continue
                            rrf_scores[idx] = rrf_scores.get(idx, 0.0) + 0.32 / (rrf_k + vrk)
                else:
                    row_to_rank = {r: rk for rk, r in enumerate(top_rows, start=1)}
                    if row_to_rank:
                        for idx in range(min(len(docs), len(doc_to_row))):
                            vrk = row_to_rank.get(int(doc_to_row[idx]))
                            if vrk is not None:
                                if docs[idx]["parent_id"] and idx not in bm25_scores:
                                    continue
                                rrf_scores[idx] = rrf_scores.get(idx, 0.0) + 0.32 / (rrf_k + vrk)

    scoped = [(idx, sc) for idx, sc in rrf_scores.items() if _scope_ok(docs[idx])]
    scoped.sort(key=lambda kv: -kv[1])
    rich_note_runs = {docs[idx]["run_number"] for idx, _ in scoped if docs[idx]["run_number"] > 0 and docs[idx]["media_type"] == "note" and len(docs[idx]["summary"]) >= 200} if media_type == "all" else set()
    limit = max(1, min(top_k, 8))
    max_per_run = (1 if want_cross else 2) if run_number > 0 else 2

    chosen: list[tuple[int, float]] = []
    deferred: list[tuple[int, float]] = []
    seen_parent: set[str] = set()
    seen_title: set[str] = set()
    seen_sections: set[tuple[str, str]] = set()
    run_counts: Counter[int] = Counter()
    for idx, sc in scoped:
        d = docs[idx]
        pkey = d["parent_id"] or d["id"]
        tnorm = d["title_norm"]
        rn = d["run_number"]
        sec_norm = (d.get("section") or "").strip().lower()
        thin_shell = media_type == "all" and d["media_type"] != "note" and len(d["summary"]) < 140 and rn in rich_note_runs
        allow_multi_chunk = run_number > 0 and rn == run_number and not want_cross
        dup_parent = pkey in seen_parent
        dup_title = bool(tnorm) and tnorm in seen_title
        if allow_multi_chunk and dup_parent and sec_norm and (pkey, sec_norm) not in seen_sections:
            dup_parent = False
            dup_title = False
        cap_run = rn > 0 and run_counts[rn] >= (max_per_run if rn == run_number else (1 if run_number > 0 else 2))
        if thin_shell or dup_parent or dup_title or cap_run:
            deferred.append((idx, sc))
            continue
        chosen.append((idx, sc))
        seen_parent.add(pkey)
        if sec_norm:
            seen_sections.add((pkey, sec_norm))
        if tnorm:
            seen_title.add(tnorm)
        if rn > 0:
            run_counts[rn] += 1
        if len(chosen) >= limit:
            break
    if len(chosen) < min(2, limit):
        for idx, sc in deferred:
            d = docs[idx]
            pkey = d["parent_id"] or d["id"]
            tnorm = d["title_norm"]
            if pkey in seen_parent or (tnorm and tnorm in seen_title):
                continue
            chosen.append((idx, sc))
            seen_parent.add(pkey)
            if tnorm:
                seen_title.add(tnorm)
            if len(chosen) >= min(2, limit):
                break
    if not chosen:
        return []

    max_sc = max(chosen[0][1], 1e-6)
    results: list[dict] = []
    for rank, (idx, sc) in enumerate(chosen, start=1):
        d = docs[idx]
        rel_pct = min(99, max(35, int(round(45 + 54 * (sc / max_sc)))))
        snip = extract_snippet(d["summary"], phrases, max_len=210)
        full_ctx = extract_snippet(d["summary"], phrases, max_len=2000)
        results.append({
            "rank": rank, "id": d["id"], "title": d["title"], "folder": d["folder"],
            "group": d["group"], "type": d["type"], "media_type": d["media_type"],
            "path": d["path"], "tags": d["tags"][:6],
            "score": round(bm25_scores.get(idx, sc * 1000.0), 2),
            "relevance_pct": rel_pct, "snippet": snip,
            "full_text": full_ctx if len(full_ctx) > len(snip) + 20 else "",
            "run_number": d["run_number"], "section": d["section"],
            "_ctx": full_ctx, "image_file": d["image_file"],
        })
    return results
