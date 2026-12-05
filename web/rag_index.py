"""CSR flat-array hybrid index & RRF retriever (low-RAM 2-gram CSR, float16 vectors, SWR + malloc_trim, live sparks)."""

from __future__ import annotations

import array
import ctypes
import gc
import json
import math
import re
import threading
from collections import Counter
from pathlib import Path

import lab_routes

try:
    import box_content_hygiene as _hygiene  # type: ignore
except Exception:
    _hygiene = None

try:
    import numpy as np  # type: ignore
except Exception:
    np = None

MEDIA_TYPES = ("note", "image", "pdf", "pptx", "video")
_INDEX_LOCK = threading.Lock()
_INDEX_CACHE: tuple[tuple, dict] | None = None
_REBUILDING_SIG: tuple | None = None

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


def _trim_heap() -> None:
    """Return freed Python/glibc arenas back to Linux OS after index swap (no-op on macOS)."""
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


def strip_abs_paths(text: str) -> str:
    return re.sub(r"/(?:Users|home|var|opt|etc)/[^\s\"'<>|]+", "[local-path]", str(text or ""))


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
            m = re.search(r"(?:^|[^A-Za-z0-9])R0*(\d{1,3})(?:[^0-9]|$)", blob, re.I)
            if m:
                rn = int(m.group(1))
                if 1 <= rn <= 999:
                    return rn
    return 0


def _title_norm(title: str) -> str:
    s = re.sub(r"^(?:\[[^\]]+\]\s*)+", "", title or "")
    s = re.sub(r"\s*·\s*[^·]{1,36}$", "", s)
    s = re.sub(r"[\s\-_|｜：:，,。！？!?.（）()【】\[\]“”\"'‘’]+", "", s).lower()
    return s[:22]


def _normalize_doc(raw: dict, idx: int, media_dir: Path | None = None, orig_row: int = -1) -> dict:
    raw_title = strip_abs_paths(raw.get("title") or raw.get("name") or f"笔记 #{idx + 1}").strip()
    rel_path = strip_abs_paths(raw.get("path") or raw.get("rel_path") or "").strip()[:180]
    title = (_hygiene.clean_human_title(raw_title, rel_path) if _hygiene else "") or raw_title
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
    if _hygiene and raw_summary:
        cleaned_sum = _hygiene.clean_human_excerpt(raw_summary, title=title, max_len=2000)
        summary = cleaned_sum if cleaned_sum else re.sub(r"\s+", " ", _hygiene.strip_emoji_and_latex(raw_summary))[:2000]
    else:
        summary = re.sub(r"\s+", " ", raw_summary)[:2000]
    img_cand = Path(str(raw.get("image_file") or raw.get("file") or "")).name if media_type == "image" else ""
    if img_cand and media_dir is not None and not (media_dir / img_cand).is_file():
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


def _load_vectors(vec_path: Path | None, docs: list[dict]) -> tuple[object, object] | None:
    """Load unit-normalized float16 vectors (half RAM) + int32 doc->row map so chunks share parent_id vectors."""
    n_docs = len(docs)
    if not vec_path or np is None or n_docs <= 0:
        return None
    try:
        with np.load(vec_path, allow_pickle=False) as z:
            arr = None
            for k in ("embeddings", "vectors", "doc_vectors"):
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
            src16 = (src32 / norms).astype(np.float16)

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
                return (src16, doc_to_row) if matched > 0 else None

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
            return src16, doc_to_row
    except Exception:
        return None


def _build_starmap_docs(starmap_path: Path | None) -> list[dict]:
    if not starmap_path or not starmap_path.is_file():
        return []
    try:
        data = json.loads(starmap_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    total_notes = int(meta.get("total_notes") or 0)
    clusters = int(meta.get("cluster_count") or 0)
    noise = int(meta.get("noise_count") or 0)
    out: list[dict] = []

    box_links = data.get("box_legacy_links") or []
    if isinstance(box_links, list) and box_links:
        parts = [
            f"全库语义星图（{total_notes} 篇笔记、{clusters} 个主题分组）挖掘的灵感盒正片与历史老笔记 Top 跨界连接："
        ]
        for i, lk in enumerate(box_links[:24], 1):
            if not isinstance(lk, dict):
                continue
            bt = str(lk.get("box_title") or "").strip()[:38]
            lt = str(lk.get("legacy_title") or "").strip()[:32]
            lf = str(lk.get("legacy_folder") or lk.get("legacy_category") or "").strip()[:24]
            if _hygiene and (_hygiene.is_backend_noise(bt)[0] or _hygiene.is_backend_noise(lt, folder=lf)[0]):
                continue
            bt_c = (_hygiene.clean_human_title(bt) if _hygiene else bt) or bt
            lt_c = (_hygiene.clean_human_title(lt) if _hygiene else lt) or lt
            sim = float(lk.get("similarity") or 0.0) * 100.0
            entry = f"{i}.《{bt_c}》<->《{lt_c}》（相似度{sim:.1f}%）"
            if sum(len(x) for x in parts) + len(entry) + 1 > 1950:
                break
            parts.append(entry)
        if len(parts) > 1:
            out.append({
                "id": "starmap-box-legacy",
                "title": "全库语义星图：灵感盒与历史老笔记跨界连接 Top 榜",
                "folder": "00-每日惊喜盒",
                "group": "box",
                "type": "note",
                "media_type": "note",
                "path": "00-每日惊喜盒/00-全库语义星图与跨界连接.md",
                "tags": ["语义星图", "跨界连接", "灵感盒", "老笔记"],
                "keywords": ["灵感盒", "历史老笔记", "跨界连接", "跨界碰撞", "语义星图", "余弦相似度"],
                "summary": " ".join(parts),
            })

    uncovered = data.get("uncovered_clusters") or []
    cross_leg = data.get("cross_legacy_links") or []
    islands = data.get("islands") or []
    if uncovered or cross_leg or islands:
        parts = [f"全库语义星图概览：{total_notes} 篇有效笔记、{clusters} 个主题分组、{noise} 篇压箱底孤岛。"]
        if uncovered:
            u_items = []
            for c in uncovered[:8]:
                if not isinstance(c, dict):
                    continue
                rep_t = str((c.get("representatives") or [{}])[0].get("title") or "")[:26]
                lbl = str(c.get("label") or "")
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
                it_t = str(x.get("title") or "")[:26]
                it_f = str(x.get("top_folder") or x.get("folder") or "")
                if _hygiene and _hygiene.is_backend_noise(it_t, folder=it_f)[0]:
                    continue
                is_items.append(f"《{it_t}》（密度{float(x.get('density') or 0):.2f}）")
            if is_items:
                parts.append(f"典型压箱底孤岛笔记：{'；'.join(is_items[:8])}。")
        out.append({
            "id": "starmap-islands-gaps",
            "title": "全库语义星图：主题空白区、老笔记隐藏桥梁与孤岛笔记",
            "folder": "00-每日惊喜盒",
            "group": "box",
            "type": "note",
            "media_type": "note",
            "path": "00-每日惊喜盒/00-全库语义星图与跨界连接.md",
            "tags": ["语义星图", "孤岛笔记", "主题空白区", "老笔记桥梁"],
            "keywords": ["孤岛笔记", "主题空白区", "老笔记", "隐藏桥梁", "语义星图", "跨界连接"],
            "summary": " ".join(parts)[:1950],
        })
    return out


def _build_spark_docs(sparks_path: Path | None) -> list[dict]:
    """Fold live user Spark Inbox notes into searchable RAG memory so newly captured thoughts are immediately retrievable."""
    if not sparks_path or not sparks_path.is_file():
        return []
    try:
        data = json.loads(sparks_path.read_text(encoding="utf-8"))
    except Exception:
        return []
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
        # Skip raw unparsed URL-only items so bare links never pollute RAG matches.
        if len(re.sub(r"https?://\S+", "", txt, flags=re.IGNORECASE).strip(" -—:：|[]【】")) < 4:
            continue
        sid = str(sp.get("id") or "")
        tag = str(sp.get("tag") or "闪念").strip()[:20]
        tks = [str(x).strip() for x in (sp.get("takeaways") or []) if str(x).strip()]
        tk_extra = (" 要点：" + "；".join(tks[:3])) if tks else ""
        bp = sp.get("blueprint") if isinstance(sp.get("blueprint"), dict) else None
        bp_extra = ""
        if bp and bp.get("title"):
            bp_extra = f" 行动蓝图《{bp.get('title')}》：用户={bp.get('who_pays', '')}；今晚第一步={bp.get('first_step', '')}。"
        parent_id = f"spark-{sid}" if sid else f"spark-{len(out)}"
        title_snippet = (str(sp.get("title") or "").strip() or txt.replace("\n", " "))[:42]
        out.append({
            "id": parent_id,
            "title": f"[闪念] {title_snippet}",
            "folder": "闪念箱",
            "group": "box",
            "type": "note",
            "media_type": "note",
            "path": str(sp.get("clip_file") or "sparks.json"),
            "tags": [tag, "闪念箱"],
            "keywords": [tag, "闪念", "灵感"],
            "run_number": sp.get("source_run") or 0,
            "summary": f"[{tag}] {txt}{tk_extra}{bp_extra}"[:1800],
        })
        clip_rel = str(sp.get("clip_file") or "").strip()
        if clip_rel and not clip_rel.startswith(("/", "..")):
            clip_p = sparks_path.parent / clip_rel
            if clip_p.is_file():
                try:
                    clip_body = _clean_md_plain(clip_p.read_text(encoding="utf-8", errors="ignore"))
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
                            "id": f"{parent_id}#c{c_idx}",
                            "parent_id": parent_id,
                            "chunk_index": c_idx,
                            "section": f"全文第{c_idx}段",
                            "title": f"[剪藏] {title_snippet}",
                            "folder": "闪念箱",
                            "group": "box",
                            "type": "note",
                            "media_type": "note",
                            "path": clip_rel,
                            "tags": [tag, "外链剪藏"],
                            "keywords": [tag, "剪藏", "原文"],
                            "run_number": sp.get("source_run") or 0,
                            "summary": piece,
                        })
    return out


def _clean_md_plain(text: str) -> str:
    s = _RE_MD_FM.sub("", str(text or ""))
    s = _RE_MD_IMG.sub("", s)
    s = _RE_MD_LINK.sub(r"\1", s)
    s = _RE_LATEX_BLOCK.sub("", s)
    s = _RE_MD_MARK.sub(" ", s)
    if _hygiene:
        s = _hygiene.strip_emoji_and_latex(s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _build_manifest_docs(
    manifest_path: Path | None,
    existing_note_runs: set[int],
    media_dir: Path | None = None,
) -> list[dict]:
    """Fold newly published manifest episodes missing from vault_rag_bundle into full 2000-char searchable chunks."""
    if not manifest_path or not manifest_path.is_file():
        return []
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return []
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
        topic = _clean_md_plain(it.get("topic") or "")[:96]
        v = it.get("visual") if isinstance(it.get("visual"), dict) else {}
        short_t = _clean_md_plain(v.get("short_title") or "")[:64]
        if not topic and not short_t:
            continue
        raw_md = str(it.get("markdown") or "")
        summary_s = _clean_md_plain(it.get("summary") or v.get("for_you_one") or "")
        if len(raw_md) < 200 and len(summary_s) < 60:
            continue
        for_you = "；".join(_clean_md_plain(x) for x in (v.get("for_you") or [])[:4] if x)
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

        # Split full markdown by ## headings so head + every section get 2000-char coverage.
        matches = list(_RE_H2_SPLIT.finditer(raw_md))
        lead_raw = raw_md[: matches[0].start()] if matches else raw_md
        lead_plain = _clean_md_plain(lead_raw)
        head_parts = [p for p in (f"核心结论：{for_you}" if for_you else "", summary_s, lead_plain) if p]
        head_summary = "\n".join(head_parts)[:2000]
        if not head_summary:
            head_summary = _clean_md_plain(raw_md)[:2000]
        parent_id = f"man-r{rn:02d}"
        out.append({
            "id": parent_id,
            "title": title,
            "folder": "00-每日惊喜盒",
            "group": "box",
            "type": "note",
            "media_type": "note",
            "path": f"00-每日惊喜盒/R{rn:02d}.md",
            "tags": tags,
            "keywords": [pillar, f"R{rn:02d}", f"第{rn}期"],
            "run_number": rn,
            "image_file": img_file,
            "summary": head_summary,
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
                    "id": f"{parent_id}#c{c_idx}",
                    "parent_id": parent_id,
                    "chunk_index": c_idx,
                    "section": sec_title,
                    "title": f"{title} · {sec_title}" if sec_title else title,
                    "folder": "00-每日惊喜盒",
                    "group": "box",
                    "type": "note",
                    "media_type": "note",
                    "path": f"00-每日惊喜盒/R{rn:02d}.md",
                    "tags": tags,
                    "keywords": [pillar, f"R{rn:02d}", sec_title],
                    "run_number": rn,
                    "image_file": img_file,
                    "summary": piece,
                })
    return out


def build_index(
    bundle_path: Path,
    vec_path: Path | None,
    starmap_path: Path | None = None,
    sig: tuple = (),
    media_dir: Path | None = None,
    sparks_path: Path | None = None,
    manifest_path: Path | None = None,
) -> dict:
    raw_data = json.loads(bundle_path.read_text(encoding="utf-8"))
    raw_docs = raw_data.get("docs") or raw_data.get("documents") or raw_data.get("items") or []
    docs: list[dict] = []
    for orig_i, d in enumerate(raw_docs):
        if not isinstance(d, dict):
            continue
        if _hygiene:
            noisy, _ = _hygiene.is_backend_noise(
                str(d.get("title") or d.get("name") or ""),
                str(d.get("path") or d.get("rel_path") or ""),
                str(d.get("folder") or d.get("top_folder") or d.get("category") or ""),
                str(d.get("summary") or d.get("excerpt") or d.get("caption") or ""),
            )
            if noisy:
                continue
        docs.append(_normalize_doc(d, len(docs), media_dir=media_dir, orig_row=orig_i))
    existing_ids = {d["id"] for d in docs}
    existing_note_runs = {d["run_number"] for d in docs if d["run_number"] > 0 and d["media_type"] == "note"}
    fold_manifest = bool(manifest_path and (len(raw_docs) >= 20 or raw_data.get("fold_manifest")))
    extra_docs = _build_starmap_docs(starmap_path) + _build_spark_docs(sparks_path)
    if fold_manifest:
        extra_docs.extend(_build_manifest_docs(manifest_path, existing_note_runs, media_dir=media_dir))
    for sd in extra_docs:
        if sd["id"] not in existing_ids:
            docs.append(_normalize_doc(sd, len(docs), media_dir=media_dir))
            existing_ids.add(sd["id"])

    # Two-pass zero-fragmentation CSR build: eliminates temporary posting lists (~290MB peak -> ~80MB) and tuple overhead.
    df: dict[str, int] = {}
    doc_lens = array.array("I")
    folder_counts: Counter[str] = Counter()
    media_counts: dict[str, int] = {mt: 0 for mt in MEDIA_TYPES}
    chunk_count = 0

    for d in docs:
        if d["parent_id"]:
            chunk_count += 1
        else:
            folder_counts[d["folder"]] += 1
            media_counts[d["media_type"]] = media_counts.get(d["media_type"], 0) + 1
        t_list = tokenize(d["title"])
        k_list = tokenize(" ".join(d["tags"] + d["keywords"]))
        f_list = tokenize(d["folder"])
        s_list = tokenize(d["summary"])
        doc_lens.append(max(1, len(t_list) + len(k_list) + len(s_list)))
        seen = set(t_list)
        seen.update(k_list)
        seen.update(f_list)
        seen.update(s_list)
        for term in seen:
            df[term] = df.get(term, 0) + 1

    n_docs = max(1, len(docs))
    avg_dl = sum(doc_lens) / n_docs if doc_lens else 1.0
    term_id: dict[str, int] = {}
    term_off = array.array("I")
    term_idf = array.array("f")
    offset = 0
    for tid, (term, plen) in enumerate(df.items()):
        term_id[term] = tid
        term_off.append(offset)
        term_idf.append(math.log(1.0 + (n_docs - plen + 0.5) / (plen + 0.5)))
        offset += plen
    term_off.append(offset)
    df.clear()
    del df

    csr_idx = array.array("I", [0]) * offset
    csr_tf = array.array("f", [0.0]) * offset
    cursor = array.array("I", term_off[:-1])

    for idx, d in enumerate(docs):
        t_toks = Counter(tokenize(d["title"]))
        k_toks = Counter(tokenize(" ".join(d["tags"] + d["keywords"])))
        f_toks = Counter(tokenize(d["folder"]))
        s_toks = Counter(tokenize(d["summary"]))
        all_terms = set(t_toks)
        all_terms.update(k_toks)
        all_terms.update(f_toks)
        all_terms.update(s_toks)
        for term in all_terms:
            tid = term_id[term]
            pos = cursor[tid]
            csr_idx[pos] = idx
            csr_tf[pos] = (
                4.2 * t_toks.get(term, 0)
                + 3.0 * k_toks.get(term, 0)
                + 1.6 * f_toks.get(term, 0)
                + 1.15 * s_toks.get(term, 0)
            )
            cursor[tid] = pos + 1
    del cursor

    updated_at = str(raw_data.get("updated_at") or "")
    model_name = str(raw_data.get("model") or "hybrid-bm25")
    del raw_docs, raw_data

    vec_pack = _load_vectors(vec_path, docs)
    unique_total = sum(media_counts.values())
    text_docs = media_counts["note"]
    visual_docs = max(0, unique_total - text_docs)
    return {
        "sig": sig,
        "ready": len(docs) > 0,
        "updated_at": updated_at,
        "model": model_name,
        "total_docs": unique_total,
        "total_chunks": len(docs),
        "extra_chunks": chunk_count,
        "text_docs": text_docs,
        "visual_docs": visual_docs,
        "media_counts": media_counts,
        "has_vectors": vec_pack is not None,
        "folders": [f for f, _ in folder_counts.most_common(12)],
        "docs": docs,
        "csr_idx": csr_idx,
        "csr_tf": csr_tf,
        "term_id": term_id,
        "term_off": term_off,
        "term_idf": term_idf,
        "doc_lens": doc_lens,
        "avg_dl": avg_dl,
        "vec_pack": vec_pack,
    }


def _swap_async(sig: tuple, bpath: Path, vpath: Path | None, spath: Path | None, media_dir: Path | None, sparks_path: Path | None, manifest_path: Path | None = None) -> None:
    global _INDEX_CACHE, _REBUILDING_SIG
    try:
        built = build_index(bpath, vpath, spath, sig=sig, media_dir=media_dir, sparks_path=sparks_path, manifest_path=manifest_path)
        with _INDEX_LOCK:
            _INDEX_CACHE = (sig, built)
    except Exception:
        pass
    finally:
        with _INDEX_LOCK:
            if _REBUILDING_SIG == sig:
                _REBUILDING_SIG = None
        _trim_heap()


def get_index(data_dir: Path, published_dir: Path) -> dict | None:
    global _INDEX_CACHE, _REBUILDING_SIG
    bpath = lab_routes.resolve_private_file(data_dir, published_dir, "vault_rag_bundle.json", "rag")
    if not bpath:
        return None
    vpath = lab_routes.resolve_private_file(data_dir, published_dir, "vault_rag_vectors.npz", "rag")
    spath = lab_routes.resolve_private_file(data_dir, published_dir, "starmap_result.json", "starmap")
    sparks_p = data_dir / "sparks.json"
    man_p = published_dir / "manifest.json"
    bst = bpath.stat()
    vst = vpath.stat() if vpath else None
    sst = spath.stat() if spath else None
    spst = sparks_p.stat() if sparks_p.is_file() else None
    mst = man_p.stat() if man_p.is_file() else None
    sig = (
        str(bpath), bst.st_mtime_ns, bst.st_size,
        str(vpath or ""), vst.st_mtime_ns if vst else 0, vst.st_size if vst else 0,
        str(spath or ""), sst.st_mtime_ns if sst else 0, sst.st_size if sst else 0,
        spst.st_mtime_ns if spst else 0, spst.st_size if spst else 0,
        mst.st_mtime_ns if mst else 0, mst.st_size if mst else 0,
    )
    media_dir = published_dir / "media" if (published_dir / "media").is_dir() else None
    man_arg = man_p if mst else None
    with _INDEX_LOCK:
        if _INDEX_CACHE and _INDEX_CACHE[0] == sig:
            return _INDEX_CACHE[1]
        if _INDEX_CACHE and len(_INDEX_CACHE[1].get("docs") or ()) >= 50:
            if _REBUILDING_SIG != sig:
                _REBUILDING_SIG = sig
                threading.Thread(
                    target=_swap_async,
                    args=(sig, bpath, vpath, spath, media_dir, sparks_p if spst else None, man_arg),
                    daemon=True,
                ).start()
            return _INDEX_CACHE[1]
    try:
        built = build_index(bpath, vpath, spath, sig=sig, media_dir=media_dir, sparks_path=sparks_p if spst else None, manifest_path=man_arg)
    except Exception:
        return None
    with _INDEX_LOCK:
        _INDEX_CACHE = (sig, built)
    _trim_heap()
    return built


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
    avg_dl = index["avg_dl"]
    k1, b = 1.4, 0.35

    for tok_set, t_weight, count_hit in ((q_toks, 1.0, True), (syn_toks, 0.45, False)):
        for tok in tok_set:
            tid = term_id.get(tok)
            if tid is None:
                continue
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

    # When run_number > 0 (episode companion mode), anchor that episode's note chunks cleanly without drowning cross-notes.
    if run_number > 0:
        cur_scale = 0.45 if want_cross else 1.0
        for idx, d in enumerate(docs):
            if d["run_number"] == run_number:
                if d["media_type"] == "note":
                    base_b = (32.0 if not d["parent_id"] else 26.0) * cur_scale
                    bm25_scores[idx] = bm25_scores.get(idx, 0.0) + base_b
                else:
                    bm25_scores[idx] = bm25_scores.get(idx, 0.0) + 14.0 * cur_scale

    # On-demand .lower() only on top BM25 candidates (eliminates permanent doc_lowers RAM duplicate).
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
        vec_mat, doc_to_row = vec_pack
        anchor_rows: list[int] = []
        for pass_strict in (True, False):
            for idx, _ in bm25_pool[:16]:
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
            anchor_vec = sum(w * vec_mat[r].astype(np.float32) for w, r in zip(wts, anchor_rows))
            norm = float(np.linalg.norm(anchor_vec))
            if norm > 1e-8:
                sims_u = vec_mat.astype(np.float32) @ (anchor_vec / norm)
                k_u = min(50, len(sims_u))
                top_rows = np.argpartition(sims_u, -k_u)[-k_u:]
                top_rows = sorted((int(r) for r in top_rows if float(sims_u[int(r)]) > 0.56), key=lambda r: -float(sims_u[r]))
                row_to_rank = {r: rk for rk, r in enumerate(top_rows, start=1)}
                if row_to_rank:
                    for idx in range(len(docs)):
                        r = int(doc_to_row[idx])
                        vrk = row_to_rank.get(r)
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
            "rank": rank,
            "id": d["id"],
            "title": d["title"],
            "folder": d["folder"],
            "group": d["group"],
            "type": d["type"],
            "media_type": d["media_type"],
            "path": d["path"],
            "tags": d["tags"][:6],
            "score": round(bm25_scores.get(idx, sc * 1000.0), 2),
            "relevance_pct": rel_pct,
            "snippet": snip,
            "full_text": full_ctx if len(full_ctx) > len(snip) + 20 else "",
            "run_number": d["run_number"],
            "section": d["section"],
            "_ctx": full_ctx,
            "image_file": d["image_file"],
        })
    return results
