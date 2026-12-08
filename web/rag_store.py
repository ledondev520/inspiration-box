"""Dual-layer incremental RAG index store with zero-dependency .npz CSR snapshot loader & prebuilt pools."""

from __future__ import annotations

import array
import ast
import gc
import io
import json
import math
import os
import re
import struct
import threading
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

import fast_cache

try:
    import box_content_hygiene as _hygiene  # type: ignore
except Exception:
    _hygiene = None

try:
    import numpy as np  # type: ignore
except Exception:
    np = None

_PILLAR_CN = {"money": "副业收钱", "ai": "AI与提效", "decision": "决策算账", "sport": "耐力运动"}
_RE_H2_SPLIT = re.compile(r"(?m)^##+\s+(.+)$")
_RE_MD_FM = re.compile(r"^---\s*\n[\s\S]*?\n---\s*\n?")
_RE_MD_IMG = re.compile(r"!\[[^\]]*\]\([^)]+\)|!\[\[[^\]]+\]\]")
_RE_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_RE_MD_MARK = re.compile(r"[#*`>]+")
_RE_LATEX_BLOCK = re.compile(r"\$\$[\s\S]*?\$\$|\$[^$\n]{1,120}\$")

_NPY_MAGIC = b"\x93NUMPY"
_STORE_LOCK = threading.Lock()
_BASE_CACHE: tuple[tuple, dict] | None = None
_VIEW_CACHE: tuple[tuple, dict] | None = None
_MAN_DELTA_CACHE: tuple[tuple, list[dict]] | None = None
_REBUILDING_BASE_SIG: tuple | None = None
_BASE_SF = fast_cache.SingleFlight()

_DTYPE_TO_ARR = {
    "<u4": "I",
    "<i4": "i",
    "<f4": "f",
    "u4": "I",
    "i4": "i",
    "f4": "f",
}
_ARR_TO_DTYPE = {
    "I": "<u4",
    "i": "<i4",
    "f": "<f4",
}


def _read_npy_bytes(buf: bytes) -> tuple[str, tuple[int, ...], memoryview]:
    if len(buf) < 10 or buf[:6] != _NPY_MAGIC:
        raise ValueError("invalid npy header")
    major, minor = buf[6], buf[7]
    if major == 1:
        hlen = struct.unpack("<H", buf[8:10])[0]
        off = 10
    elif major in (2, 3):
        hlen = struct.unpack("<I", buf[8:12])[0]
        off = 12
    else:
        raise ValueError(f"unsupported npy version {major}.{minor}")
    hdr = ast.literal_eval(buf[off : off + hlen].decode("latin1").strip())
    descr = str(hdr["descr"])
    shape = tuple(int(x) for x in hdr["shape"])
    return descr, shape, memoryview(buf)[off + hlen :]


def read_npy_array(buf: bytes, expect_typecode: str) -> array.array:
    descr, _, mv = _read_npy_bytes(buf)
    tc = _DTYPE_TO_ARR.get(descr)
    if tc != expect_typecode:
        raise ValueError(f"dtype mismatch: got {descr}, expect {expect_typecode}")
    arr = array.array(expect_typecode)
    arr.frombytes(mv)
    return arr


def write_npy_array(arr: array.array) -> bytes:
    descr = _ARR_TO_DTYPE[arr.typecode]
    hdr_s = f"{{'descr': '{descr}', 'fortran_order': False, 'shape': ({len(arr)},), }}"
    hdr_b = hdr_s.encode("latin1")
    pad = (64 - ((10 + len(hdr_b) + 1) % 64)) % 64
    hdr_b = hdr_b + (b" " * pad) + b"\n"
    if len(hdr_b) < 65535:
        prefix = _NPY_MAGIC + bytes([1, 0]) + struct.pack("<H", len(hdr_b))
    else:
        pad = (64 - ((12 + len(hdr_b) + 1) % 64)) % 64
        hdr_b = hdr_s.encode("latin1") + (b" " * pad) + b"\n"
        prefix = _NPY_MAGIC + bytes([2, 0]) + struct.pack("<I", len(hdr_b))
    return prefix + hdr_b + arr.tobytes()


def build_aux_maps(docs: list[dict], vec_pack: tuple | None) -> tuple[dict[int, list[int]], dict[int, list[int]], dict]:
    """Build O(1) run_to_idxs, row_to_docs, and noise-free spark_pools in a single linear pass."""
    run_to_idxs: dict[int, list[int]] = {}
    top_folders: list[str] = []
    parent_idxs: list[int] = []
    box_note_idxs: list[int] = []
    crossmedia_idxs: list[int] = []
    valid_idxs: list[int] = []
    cand_35_idxs: list[int] = []
    cand_30_idxs: list[int] = []

    for i, d in enumerate(docs):
        rn = int(d.get("run_number") or 0)
        if rn > 0:
            run_to_idxs.setdefault(rn, []).append(i)
        f = str(d.get("folder") or "").strip()
        top_folders.append(f.split("/")[0] if "/" in f else f)
        if d.get("parent_id"):
            continue
        parent_idxs.append(i)
        slen = len(d.get("summary") or "")
        mt = d.get("media_type") or "note"
        if slen >= 30:
            cand_30_idxs.append(i)
        if slen >= 35:
            cand_35_idxs.append(i)
            if mt in ("pdf", "image", "pptx", "video"):
                crossmedia_idxs.append(i)
        if slen >= 40:
            valid_idxs.append(i)
            if str(d.get("group") or "").startswith("box") and mt == "note":
                box_note_idxs.append(i)

    row_to_docs: dict[int, list[int]] = {}
    if vec_pack is not None:
        doc_to_row = vec_pack[1]
        for idx in range(len(docs)):
            r = int(doc_to_row[idx])
            if r >= 0:
                row_to_docs.setdefault(r, []).append(idx)

    pools = {
        "noise_set": set(),
        "top_folders": top_folders,
        "parent_idxs": parent_idxs,
        "box_note_idxs": box_note_idxs,
        "crossmedia_idxs": crossmedia_idxs,
        "valid_idxs": valid_idxs,
        "cand_35_idxs": cand_35_idxs,
        "cand_30_idxs": cand_30_idxs,
    }
    return run_to_idxs, row_to_docs, pools


def _prepare_vec_pack(vec_mat, doc_to_row) -> tuple | None:
    if vec_mat is None or doc_to_row is None or np is None:
        return None
    if getattr(vec_mat, "ndim", 0) != 2 or vec_mat.shape[0] <= 0:
        return None
    use_f32 = os.environ.get("BOX_RAG_F32_VEC", "1").strip().lower() not in ("0", "false", "no")
    mat_f32 = np.ascontiguousarray(vec_mat, dtype=np.float32) if (use_f32 and vec_mat.shape[0] <= 20000) else None
    return (vec_mat, doc_to_row, mat_f32)


def load_csr_snapshot(
    npz_path: Path,
    meta_path: Path,
    *,
    expect_sig: tuple | None = None,
    bundle_mtime_ns: int = 0,
    vec_path: Path | None = None,
    load_vectors_fn=None,
) -> dict | None:
    """Load precomputed vault_rag_csr.npz + vault_rag_meta.json in milliseconds (works with or without numpy)."""
    if not npz_path.is_file() or not meta_path.is_file():
        return None
    try:
        mst = meta_path.stat()
        zst = npz_path.stat()
        if expect_sig is None and bundle_mtime_ns > 0:
            if mst.st_mtime_ns < bundle_mtime_ns or zst.st_mtime_ns < bundle_mtime_ns:
                return None
        meta = fast_cache.fast_loads(meta_path.read_bytes())
        if not isinstance(meta, dict):
            return None
        if int(meta.get("schema_version") or 1) != 1:
            return None
        if expect_sig is not None:
            saved_sig = meta.get("cache_sig")
            if not isinstance(saved_sig, list) or tuple(saved_sig) != expect_sig:
                return None

        docs = meta.get("docs")
        terms = meta.get("terms")
        if not isinstance(docs, list) or not isinstance(terms, list) or not docs:
            return None

        term_id = {t: i for i, t in enumerate(terms)}
        vec_pack = None
        if np is not None:
            with np.load(npz_path, allow_pickle=False) as z:
                csr_idx = array.array("I")
                csr_idx.frombytes(np.ascontiguousarray(z["csr_idx"], dtype="<u4").tobytes())
                csr_tf = array.array("f")
                csr_tf.frombytes(np.ascontiguousarray(z["csr_tf"], dtype="<f4").tobytes())
                term_off = array.array("I")
                term_off.frombytes(np.ascontiguousarray(z["term_off"], dtype="<u4").tobytes())
                term_idf = array.array("f")
                term_idf.frombytes(np.ascontiguousarray(z["term_idf"], dtype="<f4").tobytes())
                doc_lens = array.array("I")
                doc_lens.frombytes(np.ascontiguousarray(z["doc_lens"], dtype="<u4").tobytes())
                vec_key = next((k for k in ("vec_f16", "vectors", "embeddings") if k in z.files), None)
                if vec_key is not None and "doc_to_row" in z.files:
                    vec_pack = _prepare_vec_pack(z[vec_key], np.ascontiguousarray(z["doc_to_row"], dtype=np.int32))
        else:
            with zipfile.ZipFile(npz_path, "r") as zf:
                csr_idx = read_npy_array(zf.read("csr_idx.npy"), "I")
                csr_tf = read_npy_array(zf.read("csr_tf.npy"), "f")
                term_off = read_npy_array(zf.read("term_off.npy"), "I")
                term_idf = read_npy_array(zf.read("term_idf.npy"), "f")
                doc_lens = read_npy_array(zf.read("doc_lens.npy"), "I")

        if len(term_off) != len(terms) + 1 or len(doc_lens) != len(docs):
            return None

        if vec_pack is None and vec_path is not None and np is not None and callable(load_vectors_fn):
            raw_vp = load_vectors_fn(vec_path, docs)
            if raw_vp is not None:
                vec_pack = _prepare_vec_pack(raw_vp[0], raw_vp[1])

        media_counts = meta.get("media_counts") if isinstance(meta.get("media_counts"), dict) else {}
        for mt in ("note", "image", "pdf", "pptx", "video"):
            media_counts.setdefault(mt, 0)
        unique_total = int(meta.get("total_docs") or sum(media_counts.values()))
        text_docs = int(meta.get("text_docs") if meta.get("text_docs") is not None else media_counts.get("note", 0))
        visual_docs = int(meta.get("visual_docs") if meta.get("visual_docs") is not None else max(0, unique_total - text_docs))
        folders = list(meta.get("folders") or [])
        folder_counts = Counter(meta.get("folder_counts") or {})
        if not folder_counts:
            for d in docs:
                if not d.get("parent_id"):
                    folder_counts[d.get("folder") or "其他"] += 1
        existing_ids = {str(d.get("id") or "") for d in docs}
        existing_note_runs = {int(d.get("run_number") or 0) for d in docs if int(d.get("run_number") or 0) > 0 and d.get("media_type") == "note"}
        run_to_idxs, row_to_docs, spark_pools = build_aux_maps(docs, vec_pack)
        return {
            "ready": len(docs) > 0,
            "updated_at": str(meta.get("updated_at") or ""),
            "model": str(meta.get("model") or "hybrid-bm25"),
            "total_docs": unique_total,
            "total_chunks": len(docs),
            "extra_chunks": int(meta.get("extra_chunks") or sum(1 for d in docs if d.get("parent_id"))),
            "text_docs": text_docs,
            "visual_docs": visual_docs,
            "media_counts": media_counts,
            "folder_counts": folder_counts,
            "has_vectors": vec_pack is not None,
            "folders": folders or [f for f, _ in folder_counts.most_common(12)],
            "docs": docs,
            "base_count": len(docs),
            "csr_idx": csr_idx,
            "csr_tf": csr_tf,
            "term_id": term_id,
            "term_off": term_off,
            "term_idf": term_idf,
            "doc_lens": doc_lens,
            "avg_dl": float(meta.get("avg_dl") or (sum(doc_lens) / max(1, len(doc_lens)))),
            "vec_pack": vec_pack,
            "run_to_idxs": run_to_idxs,
            "row_to_docs": row_to_docs,
            "spark_pools": spark_pools,
            "existing_ids": existing_ids,
            "existing_note_runs": existing_note_runs,
            "has_starmap": "starmap-box-legacy" in existing_ids or "starmap-islands-gaps" in existing_ids,
            "from_snapshot": True,
        }
    except Exception:
        return None


def save_csr_snapshot(cache_dir: Path, base: dict, cache_sig: tuple) -> None:
    """Persist built base CSR index to local disk cache so restarts load in ~30ms."""
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        npz_path = cache_dir / "vault_rag_csr.npz"
        meta_path = cache_dir / "vault_rag_meta.json"
        npz_tmp = cache_dir / f".vault_rag_csr.{os.getpid()}.{threading.get_ident()}.npz.tmp"
        meta_tmp = cache_dir / f".vault_rag_meta.{os.getpid()}.{threading.get_ident()}.json.tmp"

        terms = [""] * len(base["term_id"])
        for t, tid in base["term_id"].items():
            terms[tid] = t
        vp = base.get("vec_pack")
        if np is not None:
            arrays: dict[str, Any] = {
                "csr_idx": np.frombuffer(base["csr_idx"], dtype="<u4"),
                "csr_tf": np.frombuffer(base["csr_tf"], dtype="<f4"),
                "term_off": np.frombuffer(base["term_off"], dtype="<u4"),
                "term_idf": np.frombuffer(base["term_idf"], dtype="<f4"),
                "doc_lens": np.frombuffer(base["doc_lens"], dtype="<u4"),
            }
            if vp is not None:
                arrays["vectors"] = vp[0]
                arrays["doc_to_row"] = vp[1]
            with npz_tmp.open("wb") as f:
                np.savez(f, **arrays)
        else:
            with zipfile.ZipFile(npz_tmp, "w", compression=zipfile.ZIP_STORED) as zf:
                zf.writestr("csr_idx.npy", write_npy_array(base["csr_idx"]))
                zf.writestr("csr_tf.npy", write_npy_array(base["csr_tf"]))
                zf.writestr("term_off.npy", write_npy_array(base["term_off"]))
                zf.writestr("term_idf.npy", write_npy_array(base["term_idf"]))
                zf.writestr("doc_lens.npy", write_npy_array(base["doc_lens"]))

        meta = {
            "schema_version": 1,
            "pre_cleaned": True,
            "cache_sig": list(cache_sig),
            "updated_at": base.get("updated_at", ""),
            "model": base.get("model", "hybrid-bm25"),
            "total_docs": base.get("total_docs", 0),
            "total_chunks": base.get("total_chunks", 0),
            "extra_chunks": base.get("extra_chunks", 0),
            "text_docs": base.get("text_docs", 0),
            "visual_docs": base.get("visual_docs", 0),
            "media_counts": base.get("media_counts", {}),
            "folder_counts": dict(base.get("folder_counts") or {}),
            "folders": base.get("folders", []),
            "avg_dl": base.get("avg_dl", 1.0),
            "has_vectors": bool(vp is not None),
            "terms": terms,
            "docs": base["docs"],
        }
        with meta_tmp.open("w", encoding="utf-8") as mf:
            json.dump(meta, mf, ensure_ascii=False, separators=(",", ":"))
        del meta, terms
        os.replace(npz_tmp, npz_path)
        os.replace(meta_tmp, meta_path)
        gc.collect()
    except Exception:
        pass


def build_delta_overlay(
    base: dict,
    extra_raw_docs: list[dict],
    *,
    normalize_fn,
    tokenize_fn,
    media_dir: Path | None,
    sig: tuple,
) -> dict:
    """Attach live sparks / new manifest docs on top of an immutable base index in <1ms (zero base rebuild!)."""
    base_docs = base["docs"]
    base_count = len(base_docs)
    existing_ids = set(base.get("existing_ids") or ())
    delta_docs: list[dict] = []
    for sd in extra_raw_docs:
        sid = str(sd.get("id") or "")
        if sid and sid in existing_ids:
            continue
        if sd.get("_pre_norm"):
            delta_docs.append(sd)
        else:
            delta_docs.append(normalize_fn(sd, base_count + len(delta_docs), media_dir=media_dir))
        if sid:
            existing_ids.add(sid)

    if not delta_docs:
        out = dict(base)
        out["sig"] = sig
        out["delta_postings"] = {}
        out["delta_doc_lens"] = array.array("I")
        return out

    delta_postings: dict[str, list[tuple[int, float]]] = {}
    delta_doc_lens = array.array("I")
    media_counts = dict(base["media_counts"])
    folder_counts = Counter(base.get("folder_counts") or {})
    extra_chunks = int(base.get("extra_chunks") or 0)

    # Incremental copy of run_to_idxs & spark_pools
    run_to_idxs: dict[int, list[int]] = {k: list(v) for k, v in (base.get("run_to_idxs") or {}).items()}
    bp = base.get("spark_pools") or {}
    top_folders = list(bp.get("top_folders") or [])
    parent_idxs = list(bp.get("parent_idxs") or [])
    box_note_idxs = list(bp.get("box_note_idxs") or [])
    crossmedia_idxs = list(bp.get("crossmedia_idxs") or [])
    valid_idxs = list(bp.get("valid_idxs") or [])
    cand_35_idxs = list(bp.get("cand_35_idxs") or [])
    cand_30_idxs = list(bp.get("cand_30_idxs") or [])

    for local_i, d in enumerate(delta_docs):
        g_idx = base_count + local_i
        if d.get("parent_id"):
            extra_chunks += 1
        else:
            folder_counts[d["folder"]] += 1
            mt = d["media_type"]
            media_counts[mt] = media_counts.get(mt, 0) + 1
        t_toks = Counter(tokenize_fn(d["title"]))
        k_toks = Counter(tokenize_fn(" ".join(d["tags"] + d["keywords"])))
        f_toks = Counter(tokenize_fn(d["folder"]))
        s_toks = Counter(tokenize_fn(d["summary"]))
        delta_doc_lens.append(max(1, sum(t_toks.values()) + sum(k_toks.values()) + sum(s_toks.values())))
        all_terms = set(t_toks) | set(k_toks) | set(f_toks) | set(s_toks)
        for term in all_terms:
            tf = (
                4.2 * t_toks.get(term, 0)
                + 3.0 * k_toks.get(term, 0)
                + 1.6 * f_toks.get(term, 0)
                + 1.15 * s_toks.get(term, 0)
            )
            delta_postings.setdefault(term, []).append((g_idx, tf))

        rn = int(d.get("run_number") or 0)
        if rn > 0:
            run_to_idxs.setdefault(rn, []).append(g_idx)
        f_str = str(d.get("folder") or "").strip()
        top_folders.append(f_str.split("/")[0] if "/" in f_str else f_str)
        if not d.get("parent_id"):
            parent_idxs.append(g_idx)
            slen = len(d.get("summary") or "")
            mt = d.get("media_type") or "note"
            if slen >= 30:
                cand_30_idxs.append(g_idx)
            if slen >= 35:
                cand_35_idxs.append(g_idx)
                if mt in ("pdf", "image", "pptx", "video"):
                    crossmedia_idxs.append(g_idx)
            if slen >= 40:
                valid_idxs.append(g_idx)
                if str(d.get("group") or "").startswith("box") and mt == "note":
                    box_note_idxs.append(g_idx)

    all_docs = base_docs + delta_docs
    unique_total = sum(media_counts.values())
    text_docs = media_counts.get("note", 0)
    visual_docs = max(0, unique_total - text_docs)
    total_len_sum = base["avg_dl"] * max(1, base_count) + sum(delta_doc_lens)
    avg_dl = total_len_sum / max(1, len(all_docs))

    out = dict(base)
    out.update({
        "sig": sig,
        "ready": len(all_docs) > 0,
        "total_docs": unique_total,
        "total_chunks": len(all_docs),
        "extra_chunks": extra_chunks,
        "text_docs": text_docs,
        "visual_docs": visual_docs,
        "media_counts": media_counts,
        "folder_counts": folder_counts,
        "folders": [f for f, _ in folder_counts.most_common(12)],
        "docs": all_docs,
        "avg_dl": avg_dl,
        "delta_postings": delta_postings,
        "delta_doc_lens": delta_doc_lens,
        "run_to_idxs": run_to_idxs,
        "spark_pools": {
            "noise_set": set(),
            "top_folders": top_folders,
            "parent_idxs": parent_idxs,
            "box_note_idxs": box_note_idxs,
            "crossmedia_idxs": crossmedia_idxs,
            "valid_idxs": valid_idxs,
            "cand_35_idxs": cand_35_idxs,
            "cand_30_idxs": cand_30_idxs,
        },
    })
    return out


def get_or_build_base(
    data_dir: Path,
    published_dir: Path,
    bpath: Path,
    vpath: Path | None,
    spath: Path | None,
    base_sig: tuple,
    bundle_mtime_ns: int,
    *,
    build_base_fn,
    load_vectors_fn,
    resolve_file_fn,
    trim_heap_fn,
) -> dict | None:
    """Resolve immutable base RAG index: memory -> pipeline snapshot -> local disk snapshot -> build + persist."""
    global _BASE_CACHE, _REBUILDING_BASE_SIG

    with _STORE_LOCK:
        if _BASE_CACHE and _BASE_CACHE[0] == base_sig:
            return _BASE_CACHE[1]
        if _BASE_CACHE and len(_BASE_CACHE[1].get("docs") or ()) >= 50:
            if _REBUILDING_BASE_SIG != base_sig:
                _REBUILDING_BASE_SIG = base_sig
                threading.Thread(
                    target=_swap_base_async,
                    args=(
                        data_dir, published_dir, bpath, vpath, spath, base_sig, bundle_mtime_ns,
                        build_base_fn, load_vectors_fn, resolve_file_fn, trim_heap_fn,
                    ),
                    daemon=True,
                ).start()
            return _BASE_CACHE[1]

    def _load_or_build() -> dict | None:
        return _materialize_base(
            data_dir, published_dir, bpath, vpath, spath, base_sig, bundle_mtime_ns,
            build_base_fn=build_base_fn, load_vectors_fn=load_vectors_fn, resolve_file_fn=resolve_file_fn,
        )

    built = _BASE_SF.do(base_sig, _load_or_build)
    if built is not None:
        with _STORE_LOCK:
            _BASE_CACHE = (base_sig, built)
        if not built.get("from_snapshot"):
            trim_heap_fn()
    return built


def _materialize_base(
    data_dir: Path,
    published_dir: Path,
    bpath: Path,
    vpath: Path | None,
    spath: Path | None,
    base_sig: tuple,
    bundle_mtime_ns: int,
    *,
    build_base_fn,
    load_vectors_fn,
    resolve_file_fn,
) -> dict | None:
    # 1. Pipeline precomputed CSR snapshot in published_dir / data_dir / rag
    pipe_npz = resolve_file_fn(data_dir, published_dir, "vault_rag_csr.npz", "rag")
    pipe_meta = resolve_file_fn(data_dir, published_dir, "vault_rag_meta.json", "rag")
    if pipe_npz and pipe_meta:
        snap = load_csr_snapshot(
            pipe_npz, pipe_meta,
            expect_sig=None,
            bundle_mtime_ns=bundle_mtime_ns,
            vec_path=vpath,
            load_vectors_fn=load_vectors_fn,
        )
        if snap is not None:
            return snap

    # 2. Local self-built snapshot under data_dir/.rag_cache/
    local_cache_dir = data_dir / ".rag_cache"
    local_snap = load_csr_snapshot(
        local_cache_dir / "vault_rag_csr.npz",
        local_cache_dir / "vault_rag_meta.json",
        expect_sig=base_sig,
        vec_path=vpath,
        load_vectors_fn=load_vectors_fn,
    )
    if local_snap is not None:
        return local_snap

    # 3. Cold build + async persist to local cache (for >=20 docs)
    built = build_base_fn()
    if built is not None and len(built.get("docs") or ()) >= 20:
        threading.Thread(target=save_csr_snapshot, args=(local_cache_dir, built, base_sig), daemon=True).start()
    return built


def _swap_base_async(
    data_dir: Path,
    published_dir: Path,
    bpath: Path,
    vpath: Path | None,
    spath: Path | None,
    base_sig: tuple,
    bundle_mtime_ns: int,
    build_base_fn,
    load_vectors_fn,
    resolve_file_fn,
    trim_heap_fn,
) -> None:
    global _BASE_CACHE, _VIEW_CACHE, _REBUILDING_BASE_SIG
    try:
        built = _materialize_base(
            data_dir, published_dir, bpath, vpath, spath, base_sig, bundle_mtime_ns,
            build_base_fn=build_base_fn, load_vectors_fn=load_vectors_fn, resolve_file_fn=resolve_file_fn,
        )
        if built is not None:
            with _STORE_LOCK:
                _BASE_CACHE = (base_sig, built)
                _VIEW_CACHE = None
            if not built.get("from_snapshot"):
                trim_heap_fn()
    except Exception:
        pass
    finally:
        with _STORE_LOCK:
            if _REBUILDING_BASE_SIG == base_sig:
                _REBUILDING_BASE_SIG = None


def get_cached_view(full_sig: tuple) -> dict | None:
    with _STORE_LOCK:
        if _VIEW_CACHE and _VIEW_CACHE[0] == full_sig:
            return _VIEW_CACHE[1]
    return None


def put_cached_view(full_sig: tuple, view: dict) -> None:
    global _VIEW_CACHE
    with _STORE_LOCK:
        _VIEW_CACHE = (full_sig, view)


def reset_store() -> None:
    global _BASE_CACHE, _VIEW_CACHE, _MAN_DELTA_CACHE, _REBUILDING_BASE_SIG
    with _STORE_LOCK:
        _BASE_CACHE = None
        _VIEW_CACHE = None
        _MAN_DELTA_CACHE = None
        _REBUILDING_BASE_SIG = None


def get_cached_manifest_docs(sig: tuple, builder_fn) -> list[dict]:
    global _MAN_DELTA_CACHE
    with _STORE_LOCK:
        if _MAN_DELTA_CACHE and _MAN_DELTA_CACHE[0] == sig:
            return _MAN_DELTA_CACHE[1]
    docs = builder_fn()
    with _STORE_LOCK:
        _MAN_DELTA_CACHE = (sig, docs)
    return docs


def clean_md_plain(text: str) -> str:
    s = _RE_MD_FM.sub("", str(text or ""))
    s = _RE_MD_IMG.sub("", s)
    s = _RE_MD_LINK.sub(r"\1", s)
    s = _RE_LATEX_BLOCK.sub("", s)
    s = _RE_MD_MARK.sub(" ", s)
    if _hygiene:
        s = _hygiene.strip_emoji_and_latex(s)
    s = re.sub(r"[ \t]+", " ", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def build_starmap_docs(starmap_path: Path | None) -> list[dict]:
    if not starmap_path or not starmap_path.is_file():
        return []
    try:
        data = fast_cache.fast_loads(starmap_path.read_bytes())
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    total_notes, clusters, noise = int(meta.get("total_notes") or 0), int(meta.get("cluster_count") or 0), int(meta.get("noise_count") or 0)
    out: list[dict] = []
    box_links = data.get("box_legacy_links") or []
    if isinstance(box_links, list) and box_links:
        parts = [f"全库语义星图（{total_notes} 篇笔记、{clusters} 个主题分组）挖掘的灵感盒正片与历史老笔记 Top 跨界连接："]
        for i, lk in enumerate(box_links[:24], 1):
            if not isinstance(lk, dict):
                continue
            bt, lt = str(lk.get("box_title") or "").strip()[:38], str(lk.get("legacy_title") or "").strip()[:32]
            lf = str(lk.get("legacy_folder") or lk.get("legacy_category") or "").strip()[:24]
            if _hygiene and (_hygiene.is_backend_noise(bt)[0] or _hygiene.is_backend_noise(lt, folder=lf)[0]):
                continue
            bt_c = (_hygiene.clean_human_title(bt) if _hygiene else bt) or bt
            lt_c = (_hygiene.clean_human_title(lt) if _hygiene else lt) or lt
            entry = f"{i}.《{bt_c}》<->《{lt_c}》（相似度{float(lk.get('similarity') or 0.0) * 100.0:.1f}%）"
            if sum(len(x) for x in parts) + len(entry) + 1 > 1950:
                break
            parts.append(entry)
        if len(parts) > 1:
            out.append({
                "id": "starmap-box-legacy", "title": "全库语义星图：灵感盒与历史老笔记跨界连接 Top 榜",
                "folder": "00-每日惊喜盒", "group": "box", "type": "note", "media_type": "note",
                "path": "00-每日惊喜盒/00-全库语义星图与跨界连接.md",
                "tags": ["语义星图", "跨界连接", "灵感盒", "老笔记"],
                "keywords": ["灵感盒", "历史老笔记", "跨界连接", "跨界碰撞", "语义星图", "余弦相似度"],
                "summary": " ".join(parts),
            })
    uncovered, cross_leg, islands = data.get("uncovered_clusters") or [], data.get("cross_legacy_links") or [], data.get("islands") or []
    if uncovered or cross_leg or islands:
        parts = [f"全库语义星图概览：{total_notes} 篇有效笔记、{clusters} 个主题分组、{noise} 篇压箱底孤岛。"]
        if uncovered:
            u_items = []
            for c in uncovered[:8]:
                if not isinstance(c, dict):
                    continue
                rep_t, lbl = str((c.get("representatives") or [{}])[0].get("title") or "")[:26], str(c.get("label") or "")
                if _hygiene and (_hygiene.is_backend_noise(lbl)[0] or _hygiene.is_backend_noise(rep_t)[0]):
                    continue
                u_items.append(f"{lbl}({int(c.get('size') or 0)}篇，如《{rep_t}》)")
            if u_items:
                parts.append(f"灵感盒尚未覆盖的高存量空白区：{'；'.join(u_items[:6])}。")
        if cross_leg:
            cl_items = []
            for x in cross_leg[:12]:
                if not isinstance(x, dict):
                    continue
                at, af = str(x.get("a_title") or "")[:24], str(x.get("a_folder") or "")
                bt, bf = str(x.get("b_title") or "")[:24], str(x.get("b_folder") or "")
                if _hygiene and (_hygiene.is_backend_noise(at, folder=af)[0] or _hygiene.is_backend_noise(bt, folder=bf)[0]):
                    continue
                cl_items.append(f"《{at}》<->《{bt}》({float(x.get('similarity') or 0)*100:.1f}%)")
            if cl_items:
                parts.append(f"老笔记隐藏桥梁：{'；'.join(cl_items[:8])}。")
        if islands:
            is_items = []
            for x in islands[:12]:
                if not isinstance(x, dict):
                    continue
                it_t, it_f = str(x.get("title") or "")[:26], str(x.get("top_folder") or x.get("folder") or "")
                if _hygiene and _hygiene.is_backend_noise(it_t, folder=it_f)[0]:
                    continue
                is_items.append(f"《{it_t}》（密度{float(x.get('density') or 0):.2f}）")
            if is_items:
                parts.append(f"典型压箱底孤岛笔记：{'；'.join(is_items[:8])}。")
        out.append({
            "id": "starmap-islands-gaps", "title": "全库语义星图：主题空白区、老笔记隐藏桥梁与孤岛笔记",
            "folder": "00-每日惊喜盒", "group": "box", "type": "note", "media_type": "note",
            "path": "00-每日惊喜盒/00-全库语义星图与跨界连接.md",
            "tags": ["语义星图", "孤岛笔记", "主题空白区", "老笔记桥梁"],
            "keywords": ["孤岛笔记", "主题空白区", "老笔记", "隐藏桥梁", "语义星图", "跨界连接"],
            "summary": " ".join(parts)[:1950],
        })
    return out


def build_spark_docs(sparks_path: Path | None) -> list[dict]:
    if not sparks_path or not sparks_path.is_file():
        return []
    data, _ = fast_cache.SHARED_JSON_CACHE.get(sparks_path, lambda: {"items": []})
    items = data.get("items") if isinstance(data, dict) else []
    if not isinstance(items, list):
        return []
    out: list[dict] = []
    for sp in items[:160]:
        if not isinstance(sp, dict):
            continue
        txt = str(sp.get("text") or "").strip()
        if len(txt) < 4 or sp.get("ingest_status") == "parsing":
            continue
        if len(re.sub(r"https?://\S+", "", txt, flags=re.IGNORECASE).strip(" -—:：|[]【】")) < 4:
            continue
        sid = str(sp.get("id") or "")
        tag = str(sp.get("tag") or "闪念").strip()[:20]
        tks = [str(x).strip() for x in (sp.get("takeaways") or []) if str(x).strip()]
        tk_extra = (" 要点：" + "；".join(tks[:3])) if tks else ""
        bp = sp.get("blueprint") if isinstance(sp.get("blueprint"), dict) else None
        bp_extra = f" 行动蓝图《{bp.get('title')}》：用户={bp.get('who_pays', '')}；今晚第一步={bp.get('first_step', '')}。" if (bp and bp.get("title")) else ""
        parent_id = f"spark-{sid}" if sid else f"spark-{len(out)}"
        title_snippet = (str(sp.get("title") or "").strip() or txt.replace("\n", " "))[:42]
        out.append({
            "id": parent_id, "title": f"[闪念] {title_snippet}", "folder": "闪念箱", "group": "box",
            "type": "note", "media_type": "note", "path": str(sp.get("clip_file") or "sparks.json"),
            "tags": [tag, "闪念箱"], "keywords": [tag, "闪念", "灵感"],
            "run_number": sp.get("source_run") or 0, "summary": f"[{tag}] {txt}{tk_extra}{bp_extra}"[:1800],
        })
        clip_rel = str(sp.get("clip_file") or "").strip()
        if clip_rel and not clip_rel.startswith(("/", "..")):
            clip_p = sparks_path.parent / clip_rel
            if clip_p.is_file():
                try:
                    clip_body = clean_md_plain(clip_p.read_text(encoding="utf-8", errors="ignore"))
                except Exception:
                    clip_body = ""
                if len(clip_body) >= 120:
                    c_idx = 0
                    for start in range(0, min(len(clip_body), 45600), 1900):
                        piece = clip_body[start : start + 2000].strip()
                        if len(piece) < 80:
                            continue
                        c_idx += 1
                        out.append({
                            "id": f"{parent_id}#c{c_idx}", "parent_id": parent_id, "chunk_index": c_idx,
                            "section": f"全文第{c_idx}段", "title": f"[剪藏] {title_snippet}", "folder": "闪念箱",
                            "group": "box", "type": "note", "media_type": "note", "path": clip_rel,
                            "tags": [tag, "外链剪藏"], "keywords": [tag, "剪藏", "原文"],
                            "run_number": sp.get("source_run") or 0, "summary": piece,
                        })
    return out


def build_manifest_docs(manifest_path: Path | None, existing_note_runs: set[int], media_dir: Path | None = None) -> list[dict]:
    if not manifest_path or not manifest_path.is_file():
        return []
    data, _ = fast_cache.SHARED_JSON_CACHE.get(manifest_path, lambda: {})
    items = data.get("items") if isinstance(data, dict) else []
    if not isinstance(items, list):
        return []
    out: list[dict] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        try:
            rn = int(it.get("run_number") or 0)
        except (TypeError, ValueError):
            continue
        if rn <= 0 or rn in existing_note_runs:
            continue
        topic = clean_md_plain(it.get("topic") or "")[:96]
        v = it.get("visual") if isinstance(it.get("visual"), dict) else {}
        short_t = clean_md_plain(v.get("short_title") or "")[:64]
        if not topic and not short_t:
            continue
        raw_md = str(it.get("markdown") or "")
        summary_s = clean_md_plain(it.get("summary") or v.get("for_you_one") or "")
        if len(raw_md) < 200 and len(summary_s) < 60:
            continue
        for_you = "；".join(clean_md_plain(x) for x in (v.get("for_you") or [])[:4] if x)
        pillar = _PILLAR_CN.get(str(v.get("pillar") or ""), "灵感盒")
        title = f"R{rn:02d}｜{topic or short_t}"
        tags = [t for t in (pillar, f"R{rn:02d}", short_t[:16]) if t]
        img_file = ""
        vid = it.get("video") if isinstance(it.get("video"), dict) else {}
        if vid.get("poster"):
            img_file = Path(str(vid["poster"])).name
        elif isinstance(it.get("images"), list) and it["images"]:
            first_im = it["images"][0]
            img_file = Path(str(first_im.get("file") if isinstance(first_im, dict) else first_im)).name
        if img_file and media_dir and not (media_dir / img_file).is_file():
            img_file = ""
        matches = list(_RE_H2_SPLIT.finditer(raw_md))
        lead_plain = clean_md_plain(raw_md[: matches[0].start()] if matches else raw_md)
        head_parts = [p for p in (f"核心结论：{for_you}" if for_you else "", summary_s, lead_plain) if p]
        head_summary = "\n".join(head_parts)[:2000] or clean_md_plain(raw_md)[:2000]
        parent_id = f"man-r{rn:02d}"
        out.append({
            "id": parent_id, "title": title, "folder": "00-每日惊喜盒", "group": "box",
            "type": "note", "media_type": "note", "path": f"00-每日惊喜盒/R{rn:02d}.md",
            "tags": tags, "keywords": [pillar, f"R{rn:02d}", f"第{rn}期"],
            "run_number": rn, "image_file": img_file, "summary": head_summary,
        })
        c_idx = 0
        for mi, m in enumerate(matches):
            sec_title = clean_md_plain(m.group(1))[:44]
            sec_end = matches[mi + 1].start() if mi + 1 < len(matches) else len(raw_md)
            sec_body = clean_md_plain(raw_md[m.end() : sec_end])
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
                    "path": f"00-每日惊喜盒/R{rn:02d}.md", "tags": tags,
                    "keywords": [pillar, f"R{rn:02d}", sec_title], "run_number": rn,
                    "image_file": img_file, "summary": piece,
                })
    return out
