#!/usr/bin/env python3
"""Full-vault Obsidian + Inspiration Box GPU semantic clustering & 390px starmap CLI.

Local privacy sanitization -> Colab GPU (BAAI/bge-m3 + UMAP + HDBSCAN) ->
plain-Chinese report + self-contained 390px light-mode HTML + cookie-gated VPS deploy.
"""

from __future__ import annotations

import argparse, datetime as dt, hashlib, json, math, os, re, shutil, subprocess, sys, tempfile, time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import box_content_hygiene as hy  # noqa: E402

TZ_CST = dt.timezone(dt.timedelta(hours=8))
KIT_DIR = Path(os.environ.get("ULTRA_KIT_HOME", str(Path.home() / ".ultra-kit"))).expanduser()
DEFAULT_VAULT = Path(
    os.environ.get(
        "ULTRA_VAULT_ROOT",
        "~/ObsidianVault",
    )
).expanduser()
DEFAULT_OUT_DIR = KIT_DIR / "colab_starmap_out"
DEFAULT_REPORT = DEFAULT_VAULT / "00-每日惊喜盒" / "00-全库GPU语义星图与跨界连接.md"
DEFAULT_HTML = DEFAULT_VAULT / "00-每日惊喜盒" / "原型" / "00-全库GPU语义星图.html"
ADC_CRED_PATH = Path(
    os.environ.get(
        "ULTRA1_ADC_PATH",
        str(Path.home() / ".config" / "gcloud-ultra1" / "application_default_credentials.json"),
    )
).expanduser()
REMOTE_HOST = os.environ.get("SBOX_REMOTE_HOST", "box-vps")
REMOTE_STARMAP_DIR = os.environ.get("SBOX_STARMAP_DIR", "/var/lib/surprise-box")
DRIVE_ARCHIVE_DIR = "gdrive:ai-workspace/colab-oss-lab/starmap"

EXCLUDED_TOP_DIRS = {"99-模板", "80-附件", "20-LLM-KB.legacy-copy", "_analysis"}
SENSITIVE_FILENAME_RE = re.compile(
    r"(?:api[\s_-]*key|apikey|密钥|密码|passwd|password|secret[\s_-]*key|private[\s_-]*key|"
    r"credentials?|会员订阅|账号密码|证件|身份证|银行卡|cookie|oauth[\s_-]*token)",
    re.IGNORECASE,
)

REDACT_RULES: list[tuple[str, re.Pattern[str], str]] = [
    ("pem_block", re.compile(r"-----BEGIN [A-Z0-9 ]+-----[\s\S]*?-----END [A-Z0-9 ]+-----"), "[已脱敏证书]"),
    ("openai_anthropic_key", re.compile(r"\b(?:sk-ant-[A-Za-z0-9_-]{12,}|sk-[A-Za-z0-9_-]{16,})\b"), "[已脱敏密钥]"),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "[已脱敏密钥]"),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{18,}\b"), "[已脱敏令牌]"),
    ("service_token", re.compile(r"\b(?:ntn_[A-Za-z0-9]{18,}|secret_[A-Za-z0-9]{18,}|hf_[A-Za-z0-9]{18,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b"), "[已脱敏令牌]"),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{12,}\b", re.IGNORECASE), "Bearer [已脱敏]"),
    ("url_userinfo", re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://[^\s/:@]+:[^\s/@]+@[^\s]+"), "[已脱敏连接串]"),
    ("proxy_uri", re.compile(r"\b(?:socks5h?|vless|vmess|trojan|ss)://[^\s]+", re.IGNORECASE), "[已脱敏代理配置]"),
    ("kv_secret", re.compile(r"(?i)\b(api[_-]?key|secret|token|password|passwd|passcode|cookie|private[_-]?key|session_secret|sync_token)\s*[:=]\s*[\"'`]?[^\s,\"'`]{6,}[\"'`]?"), r"\1=[已脱敏]"),
    ("ssh_cmd", re.compile(r"(?i)\bssh\s+(?:-[a-zA-Z0-9]+\s+\S+\s+)*[^\n`]{3,}"), "[已脱敏SSH命令]"),
    ("ipv4", re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"), "[已脱敏IP]"),
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[已脱敏邮箱]"),
    ("cn_id", re.compile(r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"), "[已脱敏证件号]"),
    ("cn_phone", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "[已脱敏手机号]"),
    ("user_home", re.compile(r"/Users/[A-Za-z0-9._-]+"), "~"),
    ("long_hex_secret", re.compile(r"\b[0-9a-f]{32,}\b", re.IGNORECASE), "[已脱敏哈希]"),
]

AUDIT_FORBIDDEN: list[tuple[str, re.Pattern[str]]] = [
    ("openai_anthropic_key", re.compile(r"\b(?:sk-ant-[A-Za-z0-9_-]{12,}|sk-[A-Za-z0-9_-]{16,})\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{18,}\b")),
    ("service_token", re.compile(r"\b(?:ntn_[A-Za-z0-9]{18,}|secret_[A-Za-z0-9]{18,}|hf_[A-Za-z0-9]{18,}|AKIA[0-9A-Z]{16})\b")),
    ("pem_block", re.compile(r"-----BEGIN [A-Z0-9 ]+-----")),
    ("ipv4", re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")),
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("url_userinfo", re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://[^\s/:@]+:[^\s/@]+@[^\s]+")),
    ("user_home", re.compile(r"/home/ubuntu\b")),
]

EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E0-\U0001F1FF\U00002300-\U000023FF\U00002B00-\U00002BFF\uFE0E\uFE0F\u200D]+", flags=re.UNICODE)
RAW_LATEX_RE = re.compile(r"(?:\\(?:frac|text|sqrt|sum|int|alpha|beta|gamma|sigma|times|approx|cdot|le|ge|rightarrow|left|right)\b|\$\$[\s\S]*?\$\$)")
GENERIC_HEADINGS = {"ai 每日早报", "builder 每日早报", "小雷日记", "每日记忆", "运营简报", "ai 每日简报", "情报简报", "index", "home", "readme", "article"}


def strip_emoji_and_latex(text: str) -> str:
    s = EMOJI_RE.sub("", text)
    for _ in range(3):
        s = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", s)
    s = re.sub(r"\\text\{([^{}]+)\}", r"\1", s)
    s = re.sub(r"\\sqrt\{([^{}]+)\}", r"sqrt(\1)", s)
    for k, v in (("\\approx", "约"), ("\\pm", "+/-"), ("\\times", "x"), ("\\cdot", "*"), ("\\%", "%"), ("\\le", "<="), ("\\ge", ">="), ("\\rightarrow", "->")):
        s = s.replace(k, v)
    s = re.sub(r"\$\$([^$]+)\$\$", r"\1", s)
    s = re.sub(r"\$([^$\n]{1,60})\$", r"\1", s)
    return re.sub(r"\\[a-zA-Z]+\{([^{}]*)\}", r"\1", s)


def redact_text(text: str, counters: Counter) -> str:
    out = text
    for name, pat, repl in REDACT_RULES:
        out, n = pat.subn(repl, out)
        if n:
            counters[name] += n
    return strip_emoji_and_latex(out)


def split_frontmatter(raw: str) -> tuple[dict[str, object], str]:
    if not raw.startswith("---\n"):
        return {}, raw
    end = raw.find("\n---\n", 4)
    step = 5
    if end == -1:
        end, step = raw.find("\n---", 4), 4
        if end == -1:
            return {}, raw
    fm_raw, body = raw[4:end], raw[end + step:].lstrip("\n")
    safe: dict[str, object] = {"tags": []}
    in_tags = False
    for line in fm_raw.splitlines():
        s = line.strip()
        if not s:
            continue
        if in_tags:
            if s.startswith("- "):
                safe["tags"].append(s[2:].strip().strip("\"'"))
                continue
            in_tags = False
        m = re.match(r"^([a-zA-Z0-9_-]+):\s*(.*)$", s)
        if not m:
            continue
        k, v = m.group(1).lower(), m.group(2).strip().strip("\"'")
        if k in ("title", "theme") and v:
            safe[k] = v
        elif k == "tags":
            if v.startswith("[") and v.endswith("]"):
                safe["tags"] = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip()]
            elif not v:
                in_tags = True
            else:
                safe["tags"] = [v]
    return safe, body


def clean_markdown_body(body: str, counters: Counter, max_chars: int = 2000) -> str:
    def _clean_code(m: re.Match[str]) -> str:
        if re.search(r"(?i)(api[_-]?key|token|secret|password|passwd|ssh|cookie|bearer|sk-|AIza|ghp_|ntn_|export\s+[A-Z0-9_]+=|-----BEGIN)", m.group(0)):
            counters["code_block_stripped"] += 1
            return " "
        inner = m.group(1).strip()
        return " " if len(inner) > 260 else f" {inner} "

    body = re.sub(r"<!--[\s\S]*?-->", " ", body)
    body = re.sub(r"```[a-zA-Z0-9_-]*\n([\s\S]*?)```", _clean_code, body)
    body = re.sub(r"!\[[^\]]*\]\([^)]*\)|!\[\[[^\]]+\]\]", " ", body)
    body = re.sub(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", lambda m: m.group(2) or m.group(1), body)
    body = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", body)
    body = re.sub(r"https?://[^\s)\]>\"']+", " ", body)
    lines: list[str] = []
    for raw_line in body.splitlines():
        s = raw_line.strip()
        if not s or re.match(r"^[-=*_]{3,}$|^\|?[\s:-]+\|[\s|:-]*$", s):
            continue
        s = re.sub(r"^#{1,6}\s+|^[-*+>\s]+", "", s).replace("**", "").replace("__", "").replace("`", "")
        s = re.sub(r"\s+", " ", re.sub(r"\s*\|\s*", " / ", s)).strip()
        if len(s) >= 4:
            lines.append(s)
        if sum(len(x) + 1 for x in lines) >= max_chars + 160:
            break
    return re.sub(r"\s+", " ", redact_text(" ".join(lines), counters)).strip()[:max_chars]


def extract_title(rel: Path, fm: dict[str, object], body: str, counters: Counter) -> str:
    stem = rel.stem
    if rel.parts[0] == "00-每日惊喜盒" and fm.get("title"):
        cand = str(fm["title"])
    else:
        h1 = next((strip_emoji_and_latex(m.group(1)).strip() for ln in body.splitlines()[:25] if (m := re.match(r"^#\s+(.+)$", ln.strip()))), "")
        if stem.lower() in ("article", "index", "readme", "home"):
            parent = re.sub(r"^\d{8}-\d{6}-", "", rel.parent.name)
            cand = h1 if (h1 and h1.lower() not in GENERIC_HEADINGS) else (parent or stem)
        elif h1 and h1.lower() not in GENERIC_HEADINGS and not re.match(r"^\d{4}-\d{2}-\d{2}", stem):
            cand = h1
        else:
            cand = stem
    cand = re.sub(r"\s+", " ", redact_text(cand, counters)).strip(" -|#")
    return cand[:90] or strip_emoji_and_latex(stem)[:90]


def classify_note(rel: Path) -> tuple[str, str, str]:
    parts = rel.parts
    top = strip_emoji_and_latex(parts[0] if len(parts) > 1 else "根目录").strip()
    sub = strip_emoji_and_latex("/".join(parts[:2]) if len(parts) > 2 else top).strip()
    if top == "00-每日惊喜盒":
        if len(parts) == 2 and (re.search(r"R\d{2}", rel.stem, re.IGNORECASE) or rel.stem.startswith("00-")):
            return top, sub, "box_main"
        return top, sub, "box_source"
    return top, sub, "legacy"


def audit_text_payload(text: str, label: str = "payload", check_emoji: bool = True, check_latex: bool = True) -> list[str]:
    issues = [f"{label}: forbidden pattern {name}" for name, pat in AUDIT_FORBIDDEN if pat.search(text)]
    if check_emoji and EMOJI_RE.search(text):
        issues.append(f"{label}: emoji found")
    if check_latex and RAW_LATEX_RE.search(text):
        issues.append(f"{label}: raw LaTeX found")
    return issues


def collect_vault(vault: Path, out_dir: Path, max_chars: int = 2000) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    counters: Counter = Counter()
    excluded: list[dict[str, str]] = []
    notes: list[dict] = []

    for path in sorted(vault.rglob("*.md")):
        rel = path.relative_to(vault)
        parts = rel.parts
        if any(p.startswith(".") for p in parts):
            continue
        clean_rel = re.sub(r"\s+", " ", redact_text(str(rel), counters)).strip()
        if parts[0] in EXCLUDED_TOP_DIRS:
            excluded.append({"path": clean_rel, "reason": "excluded_dir"})
            continue
        if rel.name == DEFAULT_REPORT.name:
            excluded.append({"path": clean_rel, "reason": "self_report"})
            continue
        if SENSITIVE_FILENAME_RE.search(path.name):
            excluded.append({"path": clean_rel, "reason": "sensitive_filename"})
            continue
        try:
            raw = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            excluded.append({"path": clean_rel, "reason": "read_error"})
            continue
        if len(raw.strip()) < 24:
            excluded.append({"path": clean_rel, "reason": "empty_or_tiny"})
            continue
        fm, body = split_frontmatter(raw)
        if fm:
            counters["frontmatter_stripped"] += 1
        title = extract_title(rel, fm, body, counters)
        summary = clean_markdown_body(body, counters, max_chars=max_chars)
        if len(summary) < 15:
            excluded.append({"path": clean_rel, "reason": "empty_after_clean"})
            continue
        tags = []
        for t in (fm.get("tags") or []):
            ct = redact_text(str(t), counters).strip("# ").strip()
            if ct and len(ct) <= 24 and ct not in tags:
                tags.append(ct)
            if len(tags) >= 5:
                break
        top_folder, sub_cat, group = classify_note(rel)
        noisy, noise_reason = hy.is_backend_noise(title, path=clean_rel, folder=sub_cat, summary=summary)
        if noisy:
            excluded.append({"path": clean_rel, "reason": f"hygiene:{noise_reason}"})
            counters[f"hygiene_{noise_reason}"] += 1
            continue
        title = hy.clean_human_title(title, path=clean_rel) or title
        summary = hy.clean_human_excerpt(summary, title=title, max_len=max_chars)
        if len(summary) < 12:
            excluded.append({"path": clean_rel, "reason": "empty_after_hygiene"})
            continue
        # Keep embed_text anchored on first 800 chars so bge-m3 cache hashes remain stable across 2000-char RAG expansion.
        embed_text = f"标题：{title}\n分类：{sub_cat}\n标签：{' '.join(tags)}\n摘要：{summary[:800]}"
        notes.append({
            "id": len(notes), "key": clean_rel, "hash": hashlib.sha256(embed_text.encode("utf-8")).hexdigest()[:16],
            "title": title, "top_folder": top_folder, "category": sub_cat, "group": group,
            "tags": tags, "summary": summary, "embed_text": embed_text,
            "char_count": len(body), "mtime": int(path.stat().st_mtime),
        })

    # Cloud partial-vault guard: if vault only contains 00-每日惊喜盒, preserve existing sanitized legacy notes.
    scanned_folders = {n["top_folder"] for n in notes}
    prev_corpus_path = out_dir / "sanitized_corpus.json"
    if scanned_folders <= {"00-每日惊喜盒"} and prev_corpus_path.is_file():
        try:
            prev_notes = json.loads(prev_corpus_path.read_text(encoding="utf-8")).get("notes") or []
            legacy_keep = [n for n in prev_notes if isinstance(n, dict) and n.get("top_folder") != "00-每日惊喜盒"]
            if legacy_keep:
                notes = legacy_keep + notes
                for idx_n, n in enumerate(notes):
                    n["id"] = idx_n
                counters["legacy_preserved"] = len(legacy_keep)
        except Exception:
            pass

    corpus = {
        "generated_at": dt.datetime.now(TZ_CST).isoformat(timespec="seconds"),
        "vault_name": vault.name, "total_notes": len(notes),
        "group_counts": dict(Counter(n["group"] for n in notes)),
        "folder_counts": dict(Counter(n["top_folder"] for n in notes).most_common()),
        "notes": notes,
    }
    stats = {
        "generated_at": corpus["generated_at"], "total_kept": len(notes), "total_excluded": len(excluded),
        "excluded_by_reason": dict(Counter(e["reason"] for e in excluded)),
        "excluded_sensitive_files": [e["path"] for e in excluded if e["reason"] == "sensitive_filename"],
        "redactions": dict(counters),
    }
    corpus_text = json.dumps(corpus, ensure_ascii=False, indent=2)
    leaks = audit_text_payload(corpus_text, label="sanitized_corpus.json")
    if leaks:
        raise RuntimeError(f"Privacy audit failed before write: {leaks[:5]}")
    (out_dir / "sanitized_corpus.json").write_text(corpus_text + "\n", encoding="utf-8")
    (out_dir / "sanitize_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"corpus_path": str(out_dir / "sanitized_corpus.json"), "stats_path": str(out_dir / "sanitize_stats.json"), "stats": stats}


REMOTE_GPU_SCRIPT = r'''#!/usr/bin/env python3
"""Colab GPU BAAI/bge-m3 + UMAP + HDBSCAN + cross-boundary semantic discovery."""
import importlib.util, json, os, re, subprocess, sys, time
from collections import Counter

t_all = time.time()
needed = [pkg for mod, pkg in [("sentence_transformers", "sentence-transformers"), ("umap", "umap-learn"), ("sklearn", "scikit-learn")] if importlib.util.find_spec(mod) is None]
if needed:
    print(f"[gpu] installing {needed}...", flush=True)
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", *needed], check=True)

import numpy as np, torch, umap
from sentence_transformers import SentenceTransformer
try:
    from sklearn.cluster import HDBSCAN
    hdb_backend = "sklearn.cluster.HDBSCAN"
except ImportError:
    import hdbscan as _hdb
    HDBSCAN = _hdb.HDBSCAN
    hdb_backend = "hdbscan.HDBSCAN"

assert torch.cuda.is_available(), "CUDA GPU is required"
gpu_name = torch.cuda.get_device_name(0)
vram_total_gb = round(torch.cuda.get_device_properties(0).total_memory / (1024 ** 3), 2)
print(f"[gpu] device={gpu_name} vram={vram_total_gb}GB hdb={hdb_backend}", flush=True)

corpus = json.load(open("/content/sanitized_corpus.json", encoding="utf-8"))
notes = corpus["notes"]
n, texts, hashes = len(notes), [x["embed_text"] for x in notes], [x["hash"] for x in notes]

cache_map = {}
if os.path.exists("/content/embeddings_cache.npz"):
    try:
        z = np.load("/content/embeddings_cache.npz", allow_pickle=False)
        cache_map = {str(h): v for h, v in zip(z["hashes"].tolist(), z["embeddings"])}
    except Exception:
        pass

missing_idx = [i for i, h in enumerate(hashes) if h not in cache_map]
t_embed, model_name, reused_count = time.time(), "BAAI/bge-m3", n - len(missing_idx)
if missing_idx:
    print(f"[gpu] loading {model_name} fp16 for {len(missing_idx)}/{n} notes...", flush=True)
    model = SentenceTransformer(model_name, device="cuda")
    model.half()
    model.max_seq_length = 512
    bs = 64 if vram_total_gb >= 20 else 32
    vecs = model.encode([texts[i] for i in missing_idx], batch_size=bs, show_progress_bar=False, normalize_embeddings=True, convert_to_numpy=True).astype(np.float32)
    embed_dim = int(vecs.shape[1])
    for idx, vec in zip(missing_idx, vecs):
        cache_map[hashes[idx]] = vec
else:
    embed_dim = int(next(iter(cache_map.values())).shape[0])

embed_sec = round(time.time() - t_embed, 2)
peak_vram_gb = round(torch.cuda.max_memory_allocated() / (1024 ** 3), 2)
emb = np.vstack([cache_map[h] for h in hashes]).astype(np.float32)
emb /= np.clip(np.linalg.norm(emb, axis=1, keepdims=True), 1e-8, None)
np.savez_compressed("/content/embeddings_cache_out.npz", hashes=np.array(hashes), embeddings=emb.astype(np.float16))
print(f"[gpu] embedded shape={emb.shape} reused={reused_count} new={len(missing_idx)} sec={embed_sec} peak_vram={peak_vram_gb}GB", flush=True)

t_sim = time.time()
emb_t = torch.from_numpy(emb).to("cuda", dtype=torch.float32)
sim_t = torch.matmul(emb_t, emb_t.T)
sim_t.fill_diagonal_(-1.0)
sim = sim_t.cpu().numpy()
del emb_t, sim_t
torch.cuda.empty_cache()
sim_sec = round(time.time() - t_sim, 2)

t_umap = time.time()
nn = min(15, max(5, n // 40))
coords_2d = umap.UMAP(n_neighbors=nn, min_dist=0.14, n_components=2, metric="cosine", random_state=42).fit_transform(emb)
coords_10d = umap.UMAP(n_neighbors=nn, min_dist=0.0, n_components=min(10, max(3, n - 2)), metric="cosine", random_state=42).fit_transform(emb)
umap_sec = round(time.time() - t_umap, 2)

cx, cy = coords_2d[:, 0] - np.median(coords_2d[:, 0]), coords_2d[:, 1] - np.median(coords_2d[:, 1])
rx = max(float(np.percentile(np.abs(cx), 85)), 1e-4)
ry = max(float(np.percentile(np.abs(cy), 85)), 1e-4)
nx, ny = np.tanh((cx / rx) * 0.85) * 1.04, np.tanh((cy / ry) * 0.85) * 1.04

t_hdb = time.time()
min_cs = max(10, min(22, n // 55))
labels = HDBSCAN(min_cluster_size=min_cs, min_samples=4, metric="euclidean", cluster_selection_method="eom").fit_predict(coords_10d)
if len(set(labels) - {-1}) < 6 and min_cs > 8:
    labels = HDBSCAN(min_cluster_size=8, min_samples=3, metric="euclidean", cluster_selection_method="eom").fit_predict(coords_10d)
hdb_sec = round(time.time() - t_hdb, 2)

cids = sorted(c for c in set(int(x) for x in labels) if c >= 0)
clusters = []
for cid in cids:
    idxs = [i for i, l in enumerate(labels) if int(l) == cid]
    cemb = emb[idxs].mean(axis=0)
    cemb /= max(float(np.linalg.norm(cemb)), 1e-8)
    reps = sorted(idxs, key=lambda i: float(np.dot(emb[i], cemb)), reverse=True)[:4]
    box_cnt = sum(1 for i in idxs if notes[i]["group"] != "legacy")
    clusters.append({
        "id": cid, "label": notes[reps[0]]["title"][:18], "keywords": [],
        "size": len(idxs), "box_count": box_cnt, "legacy_count": len(idxs) - box_cnt,
        "cx": round(float(np.median(nx[idxs])), 4), "cy": round(float(np.median(ny[idxs])), 4),
        "top_folders": [{"folder": f, "count": cnt} for f, cnt in Counter(notes[i]["top_folder"] for i in idxs).most_common(3)],
        "representatives": [{"id": i, "title": notes[i]["title"], "folder": notes[i]["top_folder"]} for i in reps],
    })
clusters.sort(key=lambda c: -c["size"])

def tnorm(t):
    return re.sub(r"[\s\-_|｜：:，,。！？!?.（）()【】\[\]]+", "", re.sub(r"20\d{2}[-_.]?\d{2}[-_.]?\d{2}", "", t)).lower()[:20]

node_records, densities = [], []
for i in range(n):
    row, tn_i = sim[i], tnorm(notes[i]["title"])
    dens_sims, nbrs, seen = [], [], {tn_i}
    for j in np.argsort(-row)[:40]:
        j, sv = int(j), float(row[int(j)])
        if sv <= 0:
            break
        tn_j = tnorm(notes[j]["title"])
        if len(dens_sims) < 5 and sv < 0.992:
            dens_sims.append(sv)
        if tn_j not in seen and len(nbrs) < 6:
            seen.add(tn_j)
            nbrs.append({"id": j, "sim": round(sv, 4), "cross_folder": notes[i]["top_folder"] != notes[j]["top_folder"]})
    if notes[i]["group"] != "legacy":
        existing, added = {x["id"] for x in nbrs}, 0
        for j in np.argsort(-row)[:120]:
            j = int(j)
            if notes[j]["group"] == "legacy" and j not in existing and float(row[j]) > 0.45:
                nbrs.append({"id": j, "sim": round(float(row[j]), 4), "cross_folder": True})
                existing.add(j)
                added += 1
                if added >= 2:
                    break
    dens = round(float(np.mean(dens_sims)) if dens_sims else 0.0, 4)
    densities.append(dens)
    m_run = re.search(r"R(\d{2})", notes[i]["title"] + " " + notes[i]["key"], re.IGNORECASE)
    node_records.append({
        "id": i, "title": notes[i]["title"], "top_folder": notes[i]["top_folder"], "category": notes[i]["category"],
        "group": notes[i]["group"], "run_tag": f"R{m_run.group(1)}" if (notes[i]["group"] == "box_main" and m_run) else "",
        "tags": notes[i]["tags"][:3], "cluster": int(labels[i]),
        "x": round(float(nx[i]), 4), "y": round(float(ny[i]), 4), "density": dens,
        "summary": notes[i]["summary"][:260], "neighbors": nbrs[:6],
    })

box_main_ids = [i for i in range(n) if notes[i]["group"] == "box_main" and re.search(r"R\d{2}", notes[i]["key"], re.IGNORECASE)] or [i for i in range(n) if notes[i]["group"] != "legacy"]
legacy_ids = [i for i in range(n) if notes[i]["group"] == "legacy"]

cand = sorted([(float(sim[bi, li]), bi, li) for bi in box_main_ids for li in legacy_ids if 0.50 <= float(sim[bi, li]) <= 0.96], reverse=True)
box_legacy_links, per_box, seen_ln = [], Counter(), set()
for sv, bi, li in cand:
    ln = tnorm(notes[li]["title"])
    if per_box[bi] >= 2 or ln in seen_ln:
        continue
    per_box[bi] += 1
    seen_ln.add(ln)
    box_legacy_links.append({
        "box_id": bi, "box_title": notes[bi]["title"], "box_category": notes[bi]["category"], "box_summary": notes[bi]["summary"][:160],
        "legacy_id": li, "legacy_title": notes[li]["title"], "legacy_folder": notes[li]["top_folder"], "legacy_category": notes[li]["category"], "legacy_summary": notes[li]["summary"][:160],
        "similarity": round(sv, 4),
    })
    if len(box_legacy_links) >= 18:
        break

mirror_pairs = {frozenset(("96-共享记忆/小雷日记", "01-素材库/小雷日记")), frozenset(("01-素材库/AI早报", "99-LLM-KB 成品输出/LLM-KB 自动沉淀"))}
ccand = []
for a in legacy_ids:
    for b in np.argsort(-sim[a])[:25]:
        b = int(b)
        if b <= a or notes[b]["group"] != "legacy" or notes[a]["top_folder"] == notes[b]["top_folder"] or frozenset((notes[a]["category"], notes[b]["category"])) in mirror_pairs:
            continue
        sv = float(sim[a, b])
        if 0.62 <= sv <= 0.93 and tnorm(notes[a]["title"]) != tnorm(notes[b]["title"]):
            ccand.append((sv, a, b))
cross_legacy_links, used = [], Counter()
for sv, a, b in sorted(ccand, reverse=True):
    if used[a] or used[b]:
        continue
    used[a] = used[b] = 1
    cross_legacy_links.append({"a_id": a, "a_title": notes[a]["title"], "a_folder": notes[a]["top_folder"], "b_id": b, "b_title": notes[b]["title"], "b_folder": notes[b]["top_folder"], "similarity": round(sv, 4)})
    if len(cross_legacy_links) >= 10:
        break

islands, seen_it = [], set()
for i in sorted(range(n), key=lambda k: densities[k] + (0.04 if int(labels[k]) >= 0 else 0.0)):
    tn = tnorm(notes[i]["title"])
    if tn in seen_it or len(notes[i]["summary"]) < 40:
        continue
    seen_it.add(tn)
    bn = node_records[i]["neighbors"][0] if node_records[i]["neighbors"] else None
    islands.append({"id": i, "title": notes[i]["title"], "top_folder": notes[i]["top_folder"], "category": notes[i]["category"], "group": notes[i]["group"], "cluster": int(labels[i]), "density": densities[i], "max_sim": bn["sim"] if bn else 0.0, "nearest_title": notes[bn["id"]]["title"] if bn else "", "summary": notes[i]["summary"][:150]})
    if len(islands) >= 16:
        break

result = {
    "meta": {
        "generated_at": corpus["generated_at"], "model": model_name, "precision": "float16", "embed_dim": embed_dim,
        "gpu_name": gpu_name, "vram_total_gb": vram_total_gb, "peak_vram_gb": peak_vram_gb,
        "total_notes": n, "reused_embeddings": reused_count, "computed_embeddings": len(missing_idx),
        "cluster_count": len(clusters), "noise_count": int(sum(1 for x in labels if int(x) == -1)),
        "group_counts": corpus["group_counts"], "folder_counts": corpus["folder_counts"],
        "timings_sec": {"embed": embed_sec, "similarity": sim_sec, "umap": umap_sec, "hdbscan": hdb_sec, "total": round(time.time() - t_all, 2)},
        "mean_density": round(float(np.mean(densities)), 4),
    },
    "clusters": clusters, "box_legacy_links": box_legacy_links, "cross_legacy_links": cross_legacy_links,
    "islands": islands, "uncovered_clusters": [c for c in clusters if c["box_count"] == 0 and c["size"] >= 15][:6], "nodes": node_records,
}
json.dump(result, open("/content/starmap_result.json", "w", encoding="utf-8"), ensure_ascii=False)
print(f"[gpu] DONE clusters={len(clusters)} noise={result['meta']['noise_count']} box_links={len(box_legacy_links)} total_sec={result['meta']['timings_sec']['total']}", flush=True)
'''


def _colab_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GOOGLE_APPLICATION_CREDENTIALS"] = str(ADC_CRED_PATH)
    env.setdefault("COLAB_CLI_REQUEST_TIMEOUT", "75")
    return env


def _run_colab(cfg_path: str, *args: str, check: bool = True, timeout: int = 900) -> subprocess.CompletedProcess:
    res = subprocess.run(["colab", "--auth=adc", "--config", cfg_path, *args], env=_colab_env(), capture_output=True, text=True, check=False, timeout=timeout)
    if check and res.returncode != 0:
        if res.stdout.strip():
            print(res.stdout.strip(), file=sys.stderr, flush=True)
        if res.stderr.strip():
            print(res.stderr.strip(), file=sys.stderr, flush=True)
        raise subprocess.CalledProcessError(res.returncode, res.args, output=res.stdout, stderr=res.stderr)
    return res


def check_active_assignments() -> tuple[int, str]:
    with tempfile.NamedTemporaryFile(prefix="colab-starmap-chk-", suffix=".json", delete=False) as tf:
        cfg = tf.name
    try:
        res = _run_colab(cfg, "sessions", check=False, timeout=60)
        out = (res.stdout + "\n" + res.stderr).strip()
        m = re.search(r"Active assignments:\s*(\d+)", out)
        if m:
            return int(m.group(1)), out
        if "No active" in out or "0 active" in out.lower():
            return 0, out
        lines = [ln for ln in out.splitlines() if ln.strip() and not ln.startswith(("Name", "---"))]
        return len(lines), out
    finally:
        Path(cfg).unlink(missing_ok=True)


def run_gpu_clustering(out_dir: Path, gpu: str = "L4", incremental: bool = False) -> Path:
    corpus_path = out_dir / "sanitized_corpus.json"
    if not corpus_path.is_file():
        raise FileNotFoundError(f"Missing sanitized corpus: {corpus_path}")
    if leaks := audit_text_payload(corpus_path.read_text(encoding="utf-8"), label="pre-upload corpus"):
        raise RuntimeError(f"Aborted upload due to privacy audit failure: {leaks[:5]}")
    with tempfile.NamedTemporaryFile(prefix="colab-starmap-", suffix=".json", delete=False) as tf:
        cfg = tf.name
    remote_script = out_dir / "_remote_gpu_cluster.py"
    remote_script.write_text(REMOTE_GPU_SCRIPT, encoding="utf-8")
    sess_name = f"starmap-{int(time.time()) % 100000}"
    created = False
    try:
        print(f"[starmap] provisioning Colab GPU={gpu} session={sess_name}...", flush=True)
        res = _run_colab(cfg, "new", "-s", sess_name, "--gpu", gpu, timeout=240)
        created = True
        print((res.stdout or res.stderr).strip(), flush=True)
        _run_colab(cfg, "upload", "-s", sess_name, str(corpus_path), "/content/sanitized_corpus.json", timeout=180)
        cache_file = out_dir / "embeddings_cache.npz"
        if incremental and cache_file.is_file():
            _run_colab(cfg, "upload", "-s", sess_name, str(cache_file), "/content/embeddings_cache.npz", timeout=180)
        exec_res = _run_colab(cfg, "exec", "-s", sess_name, "--timeout", "600", "-f", str(remote_script), timeout=1200)
        print(exec_res.stdout.strip(), flush=True)
        if exec_res.stderr.strip():
            print(exec_res.stderr.strip(), file=sys.stderr, flush=True)
        result_path = out_dir / "starmap_result.json"
        _run_colab(cfg, "download", "-s", sess_name, "/content/starmap_result.json", str(result_path), timeout=180)
        _run_colab(cfg, "download", "-s", sess_name, "/content/embeddings_cache_out.npz", str(cache_file), check=False, timeout=180)
        return result_path
    finally:
        if created:
            _run_colab(cfg, "stop", "-s", sess_name, check=False, timeout=90)
        Path(cfg).unlink(missing_ok=True)
        remote_script.unlink(missing_ok=True)


def refine_result_inplace(result: dict, out_dir: Path) -> dict:
    """Apply robust starfield scaling, human-readable cluster labels, and accurate island filtering."""
    nodes = result["nodes"]
    n = len(nodes)
    if not n:
        return result

    xs, ys = [nd["x"] for nd in nodes], [nd["y"] for nd in nodes]
    mx, my = sorted(xs)[n // 2], sorted(ys)[n // 2]
    rx = max(sorted(abs(v - mx) for v in xs)[int(n * 0.82)], 1e-4)
    ry = max(sorted(abs(v - my) for v in ys)[int(n * 0.82)], 1e-4)
    if rx < 0.45 or ry < 0.45:
        for nd in nodes:
            nd["x"] = round(math.tanh(((nd["x"] - mx) / rx) * 0.82) * 1.02, 4)
            nd["y"] = round(math.tanh(((nd["y"] - my) / ry) * 0.82) * 1.02, 4)

    # Filter genuine low-density semantic islands (skip daily-log 0.000 artifact where top neighbors shared identical stem)
    valid_dens = [nd["density"] for nd in nodes if nd["density"] > 0.05]
    if valid_dens:
        result["meta"]["mean_density"] = round(sum(valid_dens) / len(valid_dens), 4)
    islands, seen_it = [], set()
    for i in sorted(range(n), key=lambda k: (1.0 if nodes[k]["density"] <= 0.05 else nodes[k]["density"]) + (0.04 if nodes[k]["cluster"] >= 0 else 0.0)):
        nd = nodes[i]
        if nd["density"] <= 0.05 or len(nd["summary"]) < 40:
            continue
        tkey = re.sub(r"20\d{2}[-_.]?\d{2}[-_.]?\d{2}", "", nd["title"]).strip()[:18]
        if tkey in seen_it:
            continue
        seen_it.add(tkey)
        bn = nd["neighbors"][0] if nd["neighbors"] else None
        islands.append({
            "id": i, "title": nd["title"], "top_folder": nd["top_folder"], "category": nd["category"],
            "group": nd["group"], "cluster": nd["cluster"], "density": nd["density"],
            "max_sim": bn["sim"] if bn else 0.0, "nearest_title": nodes[bn["id"]]["title"] if bn else "",
            "summary": nd["summary"][:150],
        })
        if len(islands) >= 16:
            break
    result["islands"] = islands

    cat_names = {
        "00-每日惊喜盒": "灵感盒深度拆解", "00-每日惊喜盒/素材": "灵感盒深度拆解",
        "99-LLM-KB 成品输出/LLM-KB 自动沉淀": "LLM-KB 战略沉淀", "01-素材库/AI早报": "AI 每日早报",
        "01-素材库/Builder早报": "Builder 早报", "01-素材库/Builder机会雷达": "Builder 机会雷达",
        "01-素材库/AIHot雷达": "AIHot 热点雷达", "01-素材库/小雷日记": "小雷日记随笔",
        "96-共享记忆/小雷日记": "小雷日记随笔", "96-共享记忆/每日记忆": "每日记忆与同步",
        "82-Prompts": "Prompt 提示词库", "04-已发布/公众号": "公众号深度成稿",
        "98-方法论": "方法论沉淀", "97-数据复盘": "数据复盘", "00-Inbox/LLM-KB-Inbox": "精读与洞察",
    }
    by_c: dict[int, list[dict]] = {}
    for nd in nodes:
        by_c.setdefault(nd["cluster"], []).append(nd)
    used_lbl: Counter = Counter()
    for c in result["clusters"]:
        members = by_c.get(c["id"], [])
        if members:
            c["cx"] = round(sorted(nd["x"] for nd in members)[len(members) // 2], 4)
            c["cy"] = round(sorted(nd["y"] for nd in members)[len(members) // 2], 4)
        top_cat = Counter(nd["category"] for nd in members).most_common(1)[0][0] if members else ""
        reps_txt = " ".join(x["title"] for x in c.get("representatives", []))
        base = cat_names.get(top_cat, top_cat.split("/")[-1] or f"主题簇{c['id']}")
        if "周复盘" in reps_txt:
            base = "LLM-KB 周复盘"
        elif "知识同步" in reps_txt:
            base = "知识同步记录"
        elif "Control Layer" in reps_txt or "控制层" in reps_txt:
            base = "AI 控制层战略"
        elif "Highest-Leverage" in reps_txt or "highest-leverage" in reps_txt:
            base = "高杠杆决策(EN)"
        elif "公众号" in top_cat or any(nd["top_folder"] == "04-已发布" for nd in members[:8]):
            base = "公众号深度成稿"
        elif c["box_count"] >= max(5, c["size"] // 3):
            base = "灵感盒核心专题"
        months = sorted({m.group(1) for nd in members if (m := re.search(r"2026-(\d{2})", nd["title"]))})
        lbl = base
        if used_lbl[base] > 0:
            lbl = f"{base}·{int(months[0])}月" if len(months) == 1 else (f"{base}·{int(months[0])}-{int(months[-1])}月" if months else f"{base}#{used_lbl[base] + 1}")
        if used_lbl[lbl] > 0:
            lbl = f"{lbl}({c['id']})"
        used_lbl[base] += 1
        used_lbl[lbl] += 1
        c["label"] = lbl
    result["uncovered_clusters"] = [c for c in result["clusters"] if c["box_count"] == 0 and c["size"] >= 15][:6]
    return result


def render_markdown_report(result: dict, stats: dict, report_path: Path) -> None:
    m, t = result["meta"], result["meta"]["timings_sec"]
    red, gc = stats.get("redactions", {}), m.get("group_counts", {})
    sec_red = sum(v for k, v in red.items() if k not in ("frontmatter_stripped", "code_block_stripped", "user_home"))
    lines = [
        "---", "title: 全库 Obsidian + 灵感盒 GPU 语义星图与跨界连接",
        f"updated_at: {m['generated_at']}", f"gpu: {m['gpu_name']}", f"model: {m['model']}",
        f"total_notes: {m['total_notes']}", f"clusters: {m['cluster_count']}",
        "tags:", "  - 惊喜盲盒", "  - GPU语义星图", "---", "",
        "# 全库 Obsidian + 灵感盒：GPU 语义星图与跨界连接", "",
        "## 一、一句话结论与实测算力口径", "",
        f"本次先把整个 Obsidian 仓库在本地彻底脱敏，再送上 Google Colab **{m['gpu_name']}（{m['vram_total_gb']} GB 显存）**，使用开源多语种语义模型 **`{m['model']}`**（FP16 精度、{m['embed_dim']} 维向量）完成全库 **{m['total_notes']} 篇有效笔记** 的真实向量推理，并用 **UMAP + HDBSCAN** 生成语义版图。", "",
        f"- **笔记构成**：历史老笔记 **{gc.get('legacy', 0)} 篇**，灵感盒正片 **{gc.get('box_main', 0)} 篇**，灵感盒素材 **{gc.get('box_source', 0)} 篇**。",
        f"- **聚类版图**：自动识别出 **{m['cluster_count']} 个语义主题簇**，另有 **{m['noise_count']} 篇低密度孤岛笔记**，全库平均局部语义紧密度 **{m['mean_density']:.3f}**。",
        f"- **GPU 实测耗时**：向量推理 **{t['embed']} 秒**（峰值显存 **{m['peak_vram_gb']} GB**，增量复用 {m['reused_embeddings']} 篇 / 新算 {m['computed_embeddings']} 篇），全量余弦相似度 **{t['similarity']} 秒**，UMAP 降维 **{t['umap']} 秒**，HDBSCAN 聚类 **{t['hdbscan']} 秒**，总计 **{t['total']} 秒**。",
        f"- **隐私脱敏审计**：本地排除 **{stats.get('total_excluded', 0)} 个**系统/模板/密钥类文件，剥离 YAML 头信息 **{red.get('frontmatter_stripped', 0)} 次**，脱敏代码块 **{red.get('code_block_stripped', 0)} 处**、路径 **{red.get('user_home', 0)} 处**、密钥/令牌/IP/邮箱等 **{sec_red} 处**，上云前与交付前均通过零泄露扫描。",
        "- **交互星图入口**：本地见 `00-每日惊喜盒/原型/00-全库GPU语义星图.html`，线上受口令鉴权保护入口见 `https://example.com/box/starmap.html`。", "",
        "## 二、Top 12 跨界隐藏连接：灵感盒 × 历史老笔记", "",
        "按 1024 维真实语义余弦相似度跨目录挖掘，把过去沉淀在老文件夹里的想法和最新灵感盒文章重新打通：", "",
        "| 排名 | 相似度 | 灵感盒正片 | 跨界撞上的历史老笔记 | 老笔记目录 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for idx, lk in enumerate(result["box_legacy_links"][:12], 1):
        lines.append(f"| {idx:02d} | {lk['similarity']*100:.1f}% | {lk['box_title'].replace('|','/')} | {lk['legacy_title'].replace('|','/')} | {lk['legacy_category'].replace('|','/')} |")
    lines.extend(["", "### 重点跨界碰撞解读（前 5 组）", ""])
    for idx, lk in enumerate(result["box_legacy_links"][:5], 1):
        lines.append(f"{idx}. **{lk['box_title']}** <-> **{lk['legacy_title']}**（相似度 **{lk['similarity']*100:.1f}%**，来源 `{lk['legacy_category']}`）")
        lines.append(f"   - 灵感盒在讲：{lk['box_summary'][:110]}...")
        lines.append(f"   - 老笔记埋着：{lk['legacy_summary'][:110]}...")
    lines.extend(["", "## 三、历史老笔记跨目录隐藏桥梁（Top 8）", "", "| 相似度 | 笔记 A（目录） | 笔记 B（目录） |", "| --- | --- | --- |"])
    for lk in result["cross_legacy_links"][:8]:
        lines.append(f"| {lk['similarity']*100:.1f}% | {lk['a_title'].replace('|','/')}（{lk['a_folder']}） | {lk['b_title'].replace('|','/')}（{lk['b_folder']}） |")
    lines.extend(["", "## 四、全库语义版图：核心主题簇（Top 12）", "", "| 簇编号 | 主题关键词 | 笔记数 | 灵感盒占比 | 主要来源目录 | 代表笔记 |", "| --- | --- | --- | --- | --- | --- |"])
    for c in result["clusters"][:12]:
        rep = c["representatives"][0]["title"].replace("|", "/") if c["representatives"] else "-"
        f_str = "、".join(f"{x['folder']}({x['count']})" for x in c["top_folders"][:2])
        lines.append(f"| C{c['id']:02d} | {c['label'].replace('|','/')} | {c['size']} | {c['box_count']} 篇 | {f_str} | {rep[:36]} |")
    lines.extend(["", "## 五、主题空白区与孤岛笔记", "", "### 1. 高存量老笔记但灵感盒尚未覆盖的空白区", ""])
    if result["uncovered_clusters"]:
        for c in result["uncovered_clusters"]:
            rep = c["representatives"][0]["title"] if c["representatives"] else ""
            lines.append(f"- **C{c['id']:02d}｜{c['label']}**（存量 **{c['size']} 篇**老笔记，灵感盒 **0 篇**）：代表笔记《{rep}》。素材很厚但尚未做过系统拆解。")
    else:
        lines.append("- 当前主要大簇均已有灵感盒覆盖，可向边缘细分主题拓展。")
    lines.extend(["", "### 2. 全库语义孤岛笔记（Top 10 最低局部密度）", "", "| 局部密度 | 最高近邻 | 孤岛笔记 | 所在目录 | 最近邻参考 |", "| --- | --- | --- | --- | --- |"])
    for isl in result["islands"][:10]:
        lines.append(f"| {isl['density']:.3f} | {isl['max_sim']*100:.1f}% | {isl['title'].replace('|','/')} | {isl['top_folder']} | {isl['nearest_title'].replace('|','/')[:28]} |")
    lines.extend(["", "## 六、增量复跑方式", "", "```bash", "python3 ~/.ultra-kit/colab_obsidian_starmap.py run --gpu L4 --incremental --deploy --archive", "```", ""])
    text = strip_emoji_and_latex("\n".join(lines))
    if leaks := audit_text_payload(text, label="markdown_report"):
        raise RuntimeError(f"Markdown report audit failed: {leaks[:5]}")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(text, encoding="utf-8")


STARMAP_HTML_TEMPLATE = r'''<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover"><meta name="robots" content="noindex,nofollow,noarchive"><meta name="theme-color" content="#f6f6f3"><title>全库 GPU 语义星图</title><style>
:root{color-scheme:light;--bg:#f6f6f3;--surface:#fff;--soft:#efefe9;--ink:#18181b;--muted:#52525b;--faint:#71717a;--line:rgba(24,24,27,.10);--line2:rgba(24,24,27,.18);--accent:#0f766e;--accent-bg:rgba(15,118,110,.11);--box:#c2410c;--box-bg:rgba(194,65,12,.12);--warn:#b45309;--warn-bg:rgba(180,83,9,.12);--font:-apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC","Hiragino Sans GB",sans-serif;--mono:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace;}
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent;}html,body{width:100%;max-width:100%;height:100dvh;overflow:hidden;background:var(--bg);color:var(--ink);font-family:var(--font);font-size:13px;-webkit-font-smoothing:antialiased;}
.app{display:flex;flex-direction:column;width:100%;height:100dvh;overflow:hidden;}.topbar{height:48px;padding:0 10px;display:flex;align-items:center;justify-content:space-between;gap:6px;background:var(--surface);border-bottom:1px solid var(--line);flex:none;z-index:20;}
.tb-left{display:flex;align-items:center;gap:6px;min-width:0;}.tb-title{font-size:15px;font-weight:700;letter-spacing:-.02em;white-space:nowrap;}.pill-stat{font-family:var(--mono);font-size:11px;font-weight:600;color:var(--accent);background:var(--accent-bg);padding:2px 7px;border-radius:999px;white-space:nowrap;}.tb-actions{display:flex;align-items:center;gap:3px;flex:none;}
.ibtn{width:34px;height:34px;border-radius:9px;border:1px solid transparent;background:transparent;color:var(--muted);display:grid;place-items:center;cursor:pointer;text-decoration:none;}.ibtn:hover{background:var(--soft);color:var(--ink);}.ibtn.active{background:var(--accent-bg);color:var(--accent);border-color:rgba(15,118,110,.25);}.ibtn svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round;}.ibtn.active svg{stroke-width:2.3;}
.search-bar{display:none;align-items:center;gap:6px;padding:6px 10px;background:var(--surface);border-bottom:1px solid var(--line);flex:none;}.search-bar.open{display:flex;}.search-input{flex:1;min-width:0;height:32px;border:1px solid var(--line2);border-radius:8px;padding:0 10px;background:var(--bg);color:var(--ink);font:inherit;outline:none;}
.rail{height:40px;padding:0 10px;display:flex;align-items:center;gap:6px;overflow-x:auto;background:var(--bg);border-bottom:1px solid var(--line);flex:none;scrollbar-width:none;}.rail::-webkit-scrollbar{display:none;}
.seg{display:inline-flex;background:var(--soft);border-radius:8px;padding:2px;gap:2px;flex:none;}.seg-btn{border:0;background:transparent;color:var(--muted);font:inherit;font-size:11.5px;font-weight:600;padding:4px 8px;border-radius:6px;cursor:pointer;}.seg-btn.active{background:var(--surface);color:var(--ink);}
.chip{border:1px solid var(--line);background:var(--surface);color:var(--muted);font:inherit;font-size:11.5px;padding:4px 9px;border-radius:999px;display:inline-flex;align-items:center;gap:5px;cursor:pointer;white-space:nowrap;flex:none;}.chip.active{background:var(--ink);color:#fff;border-color:var(--ink);}.dot{width:7px;height:7px;border-radius:50%;flex:none;}
.stage{position:relative;flex:1;min-height:0;width:100%;background:var(--surface);overflow:hidden;}canvas{display:block;width:100%;height:100%;touch-action:none;cursor:grab;}
.hud-bl{position:absolute;left:10px;bottom:10px;display:flex;align-items:center;gap:8px;background:rgba(255,255,255,.92);border:1px solid var(--line);border-radius:999px;padding:4px 10px;font-size:11px;color:var(--muted);pointer-events:none;}.hud-item{display:inline-flex;align-items:center;gap:4px;}.hud-box{width:8px;height:8px;border-radius:2px;background:var(--box);transform:rotate(45deg);}.hud-leg{width:7px;height:7px;border-radius:50%;background:var(--accent);}
.hud-br{position:absolute;right:10px;bottom:10px;display:flex;flex-direction:column;gap:4px;z-index:10;}.zbtn{width:34px;height:34px;border-radius:10px;border:1px solid var(--line);background:rgba(255,255,255,.94);color:var(--ink);display:grid;place-items:center;cursor:pointer;}.zbtn svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;}
.search-list{position:absolute;left:10px;right:10px;top:6px;max-height:220px;overflow-y:auto;background:var(--surface);border:1px solid var(--line2);border-radius:12px;box-shadow:0 10px 28px rgba(24,24,27,.14);z-index:25;display:none;}.search-list.open{display:block;}
.srow{padding:8px 11px;border-bottom:1px solid var(--line);cursor:pointer;display:flex;justify-content:space-between;align-items:center;gap:8px;}.srow-t{font-size:12.5px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}.srow-f{font-size:11px;color:var(--faint);white-space:nowrap;}
.sheet{position:fixed;left:0;right:0;bottom:0;max-height:54dvh;background:var(--surface);border-top:1px solid var(--line2);border-radius:18px 18px 0 0;box-shadow:0 -8px 30px rgba(24,24,27,.12);transform:translateY(105%);transition:transform .22s;z-index:30;display:flex;flex-direction:column;padding-bottom:env(safe-area-inset-bottom);}.sheet.open{transform:translateY(0);}
.sheet-head{padding:10px 14px 8px;display:flex;align-items:flex-start;justify-content:space-between;gap:8px;border-bottom:1px solid var(--line);flex:none;}.sheet-meta{display:flex;flex-wrap:wrap;gap:5px;margin-bottom:4px;}.tag{font-size:10.5px;font-weight:600;padding:2px 7px;border-radius:999px;background:var(--soft);color:var(--muted);}.tag.box{background:var(--box-bg);color:var(--box);}.tag.acc{background:var(--accent-bg);color:var(--accent);}.tag.warn{background:var(--warn-bg);color:var(--warn);}
.sheet-title{font-size:15px;font-weight:700;line-height:1.3;word-break:break-word;}.sheet-body{padding:10px 14px 14px;overflow-y:auto;display:flex;flex-direction:column;gap:10px;}.summary{font-size:12.5px;line-height:1.58;color:var(--muted);word-break:break-word;}.sec-lbl{font-size:11px;font-weight:700;color:var(--faint);}
.nlist{display:flex;flex-direction:column;gap:6px;}.ncard{border:1px solid var(--line);border-radius:10px;padding:8px 10px;background:var(--bg);cursor:pointer;display:flex;flex-direction:column;gap:3px;}.ncard-top{display:flex;align-items:center;justify-content:space-between;gap:8px;}.ncard-t{font-size:12.5px;font-weight:600;word-break:break-word;}.sim-b{font-family:var(--mono);font-size:11px;font-weight:700;color:var(--accent);background:var(--accent-bg);padding:1px 6px;border-radius:999px;white-space:nowrap;}.ncard-sub{font-size:11px;color:var(--faint);}
</style></head><body><div class="app">
<header class="topbar"><div class="tb-left"><a class="ibtn" id="back-link" href="./" title="返回灵感盒" aria-label="返回灵感盒"><svg viewBox="0 0 24 24"><polyline points="15 18 9 12 15 6"/></svg></a><span class="tb-title">语义星图</span><span class="pill-stat" id="stat-pill"></span></div>
<div class="tb-actions"><button class="ibtn active" id="btn-cross" type="button" aria-label="跨界连线"><svg viewBox="0 0 24 24"><circle cx="6" cy="18" r="3"/><circle cx="18" cy="6" r="3"/><path d="M8.5 16.2C11 14 13 10 15.5 7.8"/></svg></button><button class="ibtn" id="btn-island" type="button" aria-label="孤岛空白区"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><circle cx="12" cy="12" r="8.5" stroke-dasharray="3 3"/></svg></button><button class="ibtn" id="btn-top10" type="button" aria-label="跨界碰撞榜"><svg viewBox="0 0 24 24"><line x1="4" y1="7" x2="20" y2="7"/><line x1="4" y1="12" x2="15" y2="12"/><line x1="4" y1="17" x2="11" y2="17"/></svg></button><button class="ibtn" id="btn-search" type="button" aria-label="搜索笔记"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><line x1="20" y1="20" x2="16.2" y2="16.2"/></svg></button></div></header>
<div class="search-bar" id="search-bar"><input class="search-input" id="search-input" type="search" placeholder="搜索标题或关键词..."><button class="ibtn" id="search-clear" type="button" aria-label="关闭搜索"><svg viewBox="0 0 24 24"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg></button></div>
<div class="rail" id="filter-rail"></div>
<main class="stage" id="stage"><canvas id="cv"></canvas><div class="search-list" id="search-list"></div><div class="hud-bl"><span class="hud-item"><span class="hud-box"></span><span>灵感盒</span></span><span class="hud-item"><span class="hud-leg"></span><span>老笔记</span></span></div><div class="hud-br"><button class="zbtn" id="z-in" type="button" aria-label="放大"><svg viewBox="0 0 24 24"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg></button><button class="zbtn" id="z-out" type="button" aria-label="缩小"><svg viewBox="0 0 24 24"><line x1="5" y1="12" x2="19" y2="12"/></svg></button><button class="zbtn" id="z-fit" type="button" aria-label="重置视图"><svg viewBox="0 0 24 24"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/></svg></button></div></main>
<section class="sheet" id="sheet" role="dialog" aria-label="节点详情"><div class="sheet-head"><div style="min-width:0;flex:1"><div class="sheet-meta" id="sheet-meta"></div><div class="sheet-title" id="sheet-title"></div></div><button class="ibtn" id="sheet-close" type="button" aria-label="关闭"><svg viewBox="0 0 24 24"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg></button></div><div class="sheet-body" id="sheet-body"></div></section>
</div><script id="starmap-data" type="application/json">__STARMAP_JSON__</script><script>
(function(){
  const D=JSON.parse(document.getElementById("starmap-data").textContent),PAL=["#0f766e","#2563eb","#b45309","#15803d","#7c3aed","#be123c","#0e7490","#4338ca","#4d7c0f","#a16207","#0369a1","#9333ea","#047857","#c2410c","#1d4ed8","#6d28d9"];
  const NODES=D.nodes,CLUSTERS=D.clusters,LINKS=D.box_links,ISLAND_IDS=new Set(D.island_ids),C_MAP=new Map(CLUSTERS.map((c,i)=>[c.id,Object.assign({color:PAL[i%PAL.length]},c)])),F_LIST=D.folders,F_COL=new Map(F_LIST.map((f,i)=>[f.name,PAL[i%PAL.length]]));
  if(location.protocol==="file:")document.getElementById("back-link").style.display="none";
  document.getElementById("stat-pill").textContent=`${D.meta.total_notes} 篇 · ${D.meta.cluster_count} 簇`;
  const S={mode:"cluster",filter:"ALL",showCross:true,showIslands:false,selected:null,highlightPair:null,tx:0,ty:0,sc:1,w:390,h:640};
  const cv=document.getElementById("cv"),ctx=cv.getContext("2d"),stage=document.getElementById("stage"),rail=document.getElementById("filter-rail"),sheet=document.getElementById("sheet"),sMeta=document.getElementById("sheet-meta"),sTitle=document.getElementById("sheet-title"),sBody=document.getElementById("sheet-body");
  const esc=v=>String(v||"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
  const nodeColor=nd=>nd.g===1?"#c2410c":(S.mode==="folder"?(F_COL.get(nd.f)||"#64748b"):(nd.c>=0?(C_MAP.get(nd.c)?.color||"#0f766e"):"#94a3b8"));
  const isVisible=nd=>S.filter==="ALL"||(S.filter==="BOX"?nd.g!==0:(S.filter==="NOISE"?nd.c<0:(S.mode==="cluster"?String(nd.c)===S.filter:nd.f===S.filter)));
  const w2s=(wx,wy)=>[S.w*0.5+S.tx+wx*S.w*0.44*S.sc,S.h*0.5+S.ty+wy*S.h*0.42*S.sc];
  const fitView=()=>{S.tx=0;S.ty=0;S.sc=1;draw();};
  function focusNodes(ids){const pts=ids.map(i=>NODES[i]).filter(Boolean);if(!pts.length)return;let x0=1e9,x1=-1e9,y0=1e9,y1=-1e9;pts.forEach(p=>{x0=Math.min(x0,p.x);x1=Math.max(x1,p.x);y0=Math.min(y0,p.y);y1=Math.max(y1,p.y);});const sp=Math.max(x1-x0,y1-y0,0.32);S.sc=Math.min(3.6,Math.max(1.35,0.95/sp));S.tx=-((x0+x1)/2)*S.w*0.44*S.sc;S.ty=-((y0+y1)/2)*S.h*0.42*S.sc-S.h*0.20;draw();}
  function resize(){const rect=stage.getBoundingClientRect();S.w=Math.max(300,rect.width);S.h=Math.max(300,rect.height);const dpr=Math.min(window.devicePixelRatio||1,2);cv.width=Math.round(S.w*dpr);cv.height=Math.round(S.h*dpr);ctx.setTransform(dpr,0,0,dpr,0,0);draw();}
  function drawArc(a,b,color,width,dash){const[x1,y1]=w2s(a.x,a.y),[x2,y2]=w2s(b.x,b.y);ctx.save();ctx.beginPath();if(dash)ctx.setLineDash(dash);ctx.moveTo(x1,y1);ctx.quadraticCurveTo((x1+x2)/2-(y2-y1)*0.14,(y1+y2)/2+(x2-x1)*0.14,x2,y2);ctx.strokeStyle=color;ctx.lineWidth=width;ctx.stroke();ctx.restore();}
  function draw(){
    ctx.clearRect(0,0,S.w,S.h);ctx.fillStyle="rgba(24,24,27,0.06)";for(let gx=(S.tx%28+28)%28;gx<S.w;gx+=28)for(let gy=(S.ty%28+28)%28;gy<S.h;gy+=28)ctx.fillRect(gx,gy,1.2,1.2);
    if(S.showCross)LINKS.forEach((lk,idx)=>{const a=NODES[lk.b],b=NODES[lk.l];if(!a||!b)return;const act=S.highlightPair&&S.highlightPair[0]===lk.b&&S.highlightPair[1]===lk.l;if(act)drawArc(a,b,"#0f766e",2.4,null);else if(idx<12&&(S.selected===null||S.selected===lk.b||S.selected===lk.l))drawArc(a,b,S.selected!==null?"rgba(15,118,110,0.68)":"rgba(15,118,110,0.24)",S.selected!==null?1.8:1.15,[4,3]);});
    if(S.selected!==null&&NODES[S.selected])NODES[S.selected].n.forEach(nb=>{if(NODES[nb[0]])drawArc(NODES[S.selected],NODES[nb[0]],nb[2]?"rgba(15,118,110,0.82)":"rgba(82,82,91,0.38)",nb[2]?1.8:1.1,null);});
    const selSet=new Set(),boxLbls=[];if(S.selected!==null&&NODES[S.selected]){selSet.add(S.selected);NODES[S.selected].n.forEach(nb=>selSet.add(nb[0]));}if(S.highlightPair){selSet.add(S.highlightPair[0]);selSet.add(S.highlightPair[1]);}
    for(let pass=0;pass<2;pass++)for(let i=0;i<NODES.length;i++){const nd=NODES[i],isBox=nd.g===1;if((pass===0&&isBox)||(pass===1&&!isBox))continue;const[sx,sy]=w2s(nd.x,nd.y);if(sx<-20||sx>S.w+20||sy<-20||sy>S.h+20)continue;const vis=isVisible(nd),isSel=S.selected===i,inFocus=selSet.size===0||selSet.has(i),isIsl=ISLAND_IDS.has(i);let alpha=S.showIslands?(isIsl?0.96:0.14):(vis?(inFocus?0.88:0.24):0.08);if(isBox&&vis)alpha=Math.max(alpha,0.95);if(isSel)alpha=1;
      ctx.save();ctx.globalAlpha=alpha;
      if(isBox){
        const rad=(isSel?6.8:5.0)*Math.min(1.35,Math.sqrt(S.sc));
        ctx.translate(sx,sy);ctx.rotate(Math.PI/4);ctx.fillStyle="#c2410c";ctx.fillRect(-rad,-rad,rad*2,rad*2);
        ctx.lineWidth=isSel?2.2:1.4;ctx.strokeStyle="#fff";ctx.strokeRect(-rad,-rad,rad*2,rad*2);
        if(nd.r&&(isSel||S.sc>1.35||S.filter==="BOX")){const lb={x:sx-14,y:sy-rad-15,w:28,h:12};if(isSel||!boxLbls.some(p=>!(lb.x+lb.w<p.x||lb.x>p.x+p.w||lb.y+lb.h<p.y||lb.y>p.y+p.h))){boxLbls.push(lb);ctx.rotate(-Math.PI/4);ctx.font="700 9.5px ui-monospace,Menlo,monospace";ctx.fillStyle="#9a3412";ctx.textAlign="center";ctx.fillText(nd.r,0,-rad-5);}}
      }else{
        const rad=(isSel?5.6:(nd.g===2?3.5:2.8))*Math.min(1.4,Math.sqrt(S.sc));
        ctx.beginPath();ctx.arc(sx,sy,rad,0,Math.PI*2);ctx.fillStyle=nodeColor(nd);ctx.fill();
        if(isSel||(S.showIslands&&isIsl)){ctx.beginPath();ctx.arc(sx,sy,rad+4.5,0,Math.PI*2);ctx.strokeStyle=isSel?"#0f766e":"#b45309";ctx.lineWidth=1.6;if(!isSel)ctx.setLineDash([3,2]);ctx.stroke();}
      }
      ctx.restore();
    }
    if(S.mode==="cluster"&&S.filter==="ALL"){
      ctx.font='600 10.5px -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif';const placed=[];
      CLUSTERS.slice(0,S.sc>1.5?16:9).forEach(c=>{
        const[lx,ly]=w2s(c.cx,c.cy);if(lx<20||lx>S.w-20||ly<20||ly>S.h-20)return;
        const text=c.label.split(" / ").slice(0,2).join("·"),tw=ctx.measureText(text).width+12,box={x:lx-tw/2,y:ly-10,w:tw,h:18};
        if(placed.some(p=>!(box.x+box.w<p.x||box.x>p.x+p.w||box.y+box.h<p.y||box.y>p.y+p.h)))return;
        placed.push(box);ctx.fillStyle="rgba(255,255,255,0.88)";ctx.strokeStyle="rgba(24,24,27,0.12)";ctx.lineWidth=1;
        ctx.beginPath();ctx.roundRect(box.x,box.y,box.w,box.h,9);ctx.fill();ctx.stroke();ctx.fillStyle="#18181b";ctx.textAlign="center";ctx.textBaseline="middle";ctx.fillText(text,lx,ly-1);
      });
    }
  }
  function renderRail(){
    let html=`<div class="seg"><button class="seg-btn ${S.mode==='cluster'?'active':''}" data-mode="cluster">聚类</button><button class="seg-btn ${S.mode==='folder'?'active':''}" data-mode="folder">目录</button></div>`;
    html+=`<button class="chip ${S.filter==='ALL'?'active':''}" data-f="ALL">全部 ${D.meta.total_notes}</button><button class="chip ${S.filter==='BOX'?'active':''}" data-f="BOX"><span class="dot" style="background:#c2410c"></span>灵感盒 ${(D.meta.group_counts.box_main||0)+(D.meta.group_counts.box_source||0)}</button>`;
    if(S.mode==="cluster"){
      CLUSTERS.slice(0,12).forEach(c=>{html+=`<button class="chip ${S.filter===String(c.id)?'active':''}" data-f="${c.id}"><span class="dot" style="background:${C_MAP.get(c.id).color}"></span>${esc(c.label.split(" / ")[0])} ${c.size}</button>`;});
      html+=`<button class="chip ${S.filter==='NOISE'?'active':''}" data-f="NOISE"><span class="dot" style="background:#94a3b8"></span>孤岛 ${D.meta.noise_count}</button>`;
    }else F_LIST.slice(0,10).forEach(f=>{html+=`<button class="chip ${S.filter===f.name?'active':''}" data-f="${esc(f.name)}"><span class="dot" style="background:${F_COL.get(f.name)}"></span>${esc(f.name)} ${f.count}</button>`;});
    rail.innerHTML=html;
  }
  function openNode(idx){
    const nd=NODES[idx];if(!nd)return;S.selected=idx;S.highlightPair=null;
    const gLbl=nd.g===1?"灵感盒正片":(nd.g===2?"灵感盒素材":"历史老笔记"),cInfo=nd.c>=0?`C${String(nd.c).padStart(2,"0")} ${C_MAP.get(nd.c)?.label.split(" / ")[0]||""}`:"孤岛空白区";
    sMeta.innerHTML=`<span class="tag ${nd.g!==0?'box':'acc'}">${gLbl}</span><span class="tag">${esc(nd.p)}</span><span class="tag ${nd.c<0?'warn':''}">${esc(cInfo)}</span><span class="tag">密度 ${(nd.d*100).toFixed(0)}%</span>`;
    sTitle.textContent=nd.t;
    const nbrHtml=nd.n.map(nb=>{const t=NODES[nb[0]];return t?`<div class="ncard" data-jump="${t.i}"><div class="ncard-top"><span class="ncard-t">${esc(t.t)}</span><span class="sim-b">${(nb[1]*100).toFixed(1)}%</span></div><div class="ncard-sub">${nb[2]?'跨目录 · ':''}${esc(t.p)}</div></div>`:"";}).join("");
    sBody.innerHTML=`<p class="summary">${esc(nd.s)}</p><div class="sec-lbl">语义近邻与跨界关联</div><div class="nlist">${nbrHtml||'<div class="ncard-sub">暂无近邻</div>'}</div>`;
    sheet.classList.add("open");draw();
  }
  function openTop10(){
    S.selected=null;sMeta.innerHTML=`<span class="tag acc">GPU 真实余弦相似度</span><span class="tag">${esc(D.meta.gpu_name)} · ${esc(D.meta.model)}</span>`;
    sTitle.textContent="跨界隐藏连接与主题孤岛";
    const pairs=LINKS.slice(0,12).map((lk,idx)=>{const a=NODES[lk.b],b=NODES[lk.l];return(a&&b)?`<div class="ncard" data-pair="${lk.b},${lk.l}"><div class="ncard-top"><span class="ncard-t">${String(idx+1).padStart(2,"0")}. ${esc(a.t)}</span><span class="sim-b">${(lk.s*100).toFixed(1)}%</span></div><div class="ncard-sub">撞上老笔记：${esc(b.t)}（${esc(b.p)}）</div></div>`:"";}).join("");
    const isls=D.island_ids.slice(0,8).map(id=>{const nd=NODES[id];return nd?`<div class="ncard" data-jump="${nd.i}"><div class="ncard-top"><span class="ncard-t">${esc(nd.t)}</span><span class="sim-b">密度 ${(nd.d*100).toFixed(0)}%</span></div><div class="ncard-sub">孤岛 · ${esc(nd.p)}</div></div>`:"";}).join("");
    sBody.innerHTML=`<div class="sec-lbl">Top 12 灵感盒 × 历史老笔记</div><div class="nlist">${pairs}</div><div class="sec-lbl">低密度孤岛笔记（值得补齐）</div><div class="nlist">${isls}</div>`;
    sheet.classList.add("open");
  }
  const closeSheet=()=>{sheet.classList.remove("open");S.selected=null;S.highlightPair=null;draw();};
  rail.addEventListener("click",ev=>{const mb=ev.target.closest("button[data-mode]");if(mb){S.mode=mb.dataset.mode;S.filter="ALL";renderRail();draw();return;}const cb=ev.target.closest("button[data-f]");if(cb){S.filter=cb.dataset.f;renderRail();draw();}});
  sBody.addEventListener("click",ev=>{
    const j=ev.target.closest("[data-jump]");if(j){const id=Number(j.dataset.jump);openNode(id);focusNodes([id]);return;}
    const pr=ev.target.closest("[data-pair]");if(pr){const[a,b]=pr.dataset.pair.split(",").map(Number);S.showCross=true;document.getElementById("btn-cross").classList.add("active");S.highlightPair=[a,b];S.selected=a;sheet.classList.remove("open");focusNodes([a,b]);setTimeout(()=>openNode(a),180);}
  });
  document.getElementById("sheet-close").addEventListener("click",closeSheet);
  document.getElementById("btn-cross").addEventListener("click",e=>{S.showCross=!S.showCross;e.currentTarget.classList.toggle("active",S.showCross);draw();});
  document.getElementById("btn-island").addEventListener("click",e=>{S.showIslands=!S.showIslands;e.currentTarget.classList.toggle("active",S.showIslands);draw();});
  document.getElementById("btn-top10").addEventListener("click",openTop10);
  document.getElementById("z-in").addEventListener("click",()=>{S.sc=Math.min(8,S.sc*1.35);draw();});
  document.getElementById("z-out").addEventListener("click",()=>{S.sc=Math.max(0.55,S.sc/1.35);draw();});
  document.getElementById("z-fit").addEventListener("click",fitView);
  const sBar=document.getElementById("search-bar"),sIn=document.getElementById("search-input"),sList=document.getElementById("search-list");
  document.getElementById("btn-search").addEventListener("click",e=>{const o=sBar.classList.toggle("open");e.currentTarget.classList.toggle("active",o);if(o)sIn.focus();else{sIn.value="";sList.classList.remove("open");}});
  document.getElementById("search-clear").addEventListener("click",()=>{sBar.classList.remove("open");document.getElementById("btn-search").classList.remove("active");sIn.value="";sList.classList.remove("open");});
  sIn.addEventListener("input",()=>{const q=sIn.value.trim().toLowerCase();if(!q){sList.classList.remove("open");return;}const hits=NODES.filter(nd=>nd.t.toLowerCase().includes(q)||nd.p.toLowerCase().includes(q)||nd.s.toLowerCase().includes(q)).slice(0,12);sList.innerHTML=hits.map(nd=>`<div class="srow" data-sid="${nd.i}"><span class="srow-t">${esc(nd.t)}</span><span class="srow-f">${esc(nd.f)}</span></div>`).join("")||'<div class="srow"><span class="srow-f">无匹配笔记</span></div>';sList.classList.add("open");});
  sList.addEventListener("click",ev=>{const row=ev.target.closest("[data-sid]");if(!row)return;const id=Number(row.dataset.sid);sList.classList.remove("open");openNode(id);focusNodes([id]);});
  const ptrs=new Map();let dragMoved=false,lastX=0,lastY=0,lastPinch=0;
  function hitTest(px,py){let best=-1,bestD=20;for(let i=0;i<NODES.length;i++){if(!isVisible(NODES[i]))continue;const[sx,sy]=w2s(NODES[i].x,NODES[i].y),d=Math.hypot(sx-px,sy-py)-(NODES[i].g===1?4:0);if(d<bestD){bestD=d;best=i;}}return best;}
  cv.addEventListener("pointerdown",ev=>{cv.setPointerCapture(ev.pointerId);ptrs.set(ev.pointerId,{x:ev.clientX,y:ev.clientY});if(ptrs.size===1){dragMoved=false;lastX=ev.clientX;lastY=ev.clientY;}if(ptrs.size===2){const[a,b]=[...ptrs.values()];lastPinch=Math.hypot(a.x-b.x,a.y-b.y);}});
  cv.addEventListener("pointermove",ev=>{if(!ptrs.has(ev.pointerId))return;ptrs.set(ev.pointerId,{x:ev.clientX,y:ev.clientY});if(ptrs.size===1){const dx=ev.clientX-lastX,dy=ev.clientY-lastY;if(Math.hypot(dx,dy)>4)dragMoved=true;S.tx+=dx;S.ty+=dy;lastX=ev.clientX;lastY=ev.clientY;draw();}else if(ptrs.size===2){dragMoved=true;const[a,b]=[...ptrs.values()],dist=Math.hypot(a.x-b.x,a.y-b.y);if(lastPinch>10){S.sc=Math.min(8,Math.max(0.55,S.sc*(dist/lastPinch)));draw();}lastPinch=dist;}});
  cv.addEventListener("pointerup",ev=>{ptrs.delete(ev.pointerId);if(!dragMoved&&ptrs.size===0){const r=cv.getBoundingClientRect(),idx=hitTest(ev.clientX-r.left,ev.clientY-r.top);if(idx>=0)openNode(idx);else closeSheet();}});
  cv.addEventListener("wheel",ev=>{ev.preventDefault();S.sc=Math.min(8,Math.max(0.55,S.sc*(ev.deltaY<0?1.14:0.88)));draw();},{passive:false});
  window.addEventListener("resize",resize);renderRail();resize();
})();
</script>
</body>
</html>
'''


def render_starmap_html(result: dict, html_path: Path) -> None:
    gmap = {"legacy": 0, "box_main": 1, "box_source": 2}
    compact = {
        "meta": {k: result["meta"][k] for k in ("generated_at", "model", "gpu_name", "total_notes", "cluster_count", "noise_count", "group_counts")},
        "folders": [{"name": k, "count": v} for k, v in result["meta"]["folder_counts"].items()],
        "clusters": [{"id": c["id"], "label": c["label"], "size": c["size"], "cx": c["cx"], "cy": c["cy"]} for c in result["clusters"]],
        "box_links": [{"b": x["box_id"], "l": x["legacy_id"], "s": x["similarity"]} for x in result["box_legacy_links"]],
        "island_ids": [x["id"] for x in result["islands"]],
        "nodes": [{"i": nd["id"], "t": nd["title"], "f": nd["top_folder"], "p": nd["category"], "g": gmap.get(nd["group"], 0), "r": nd.get("run_tag", ""), "c": nd["cluster"], "x": nd["x"], "y": nd["y"], "d": nd["density"], "s": nd["summary"][:200], "n": [[nb["id"], nb["sim"], 1 if nb["cross_folder"] else 0] for nb in nd["neighbors"][:5]]} for nd in result["nodes"]],
    }
    html = STARMAP_HTML_TEMPLATE.replace("__STARMAP_JSON__", json.dumps(compact, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/"))
    if leaks := audit_text_payload(html, label="starmap_html"):
        raise RuntimeError(f"HTML audit failed: {leaks[:5]}")
    html_path.parent.mkdir(parents=True, exist_ok=True)
    html_path.write_text(html, encoding="utf-8")


def deploy_starmap(html_path: Path, result_path: Path, archive: bool = False, report_path: Path | None = None) -> None:
    if not html_path.is_file():
        raise FileNotFoundError(f"Missing HTML: {html_path}")
    local_pub = os.environ.get("SBOX_LOCAL_PUBLISH", "").strip().lower() in ("1", "true", "yes")
    data_path = result_path.with_name("starmap_data.json")
    if local_pub:
        dst_dir = Path(REMOTE_STARMAP_DIR)
        dst_dir.mkdir(parents=True, exist_ok=True)
        for src, name in ((html_path, "starmap.html"), (result_path, "starmap_result.json"), (data_path, "starmap_data.json")):
            if src.is_file():
                shutil.copy2(src, dst_dir / name)
                os.chmod(dst_dir / name, 0o644)
        print(f"[starmap] deployed locally to {dst_dir}/starmap.html", flush=True)
    else:
        for src, name in ((html_path, "starmap.html"), (result_path, "starmap_result.json"), (data_path, "starmap_data.json")):
            if src.is_file():
                subprocess.run(["rsync", "-zt", "--chmod=Fu=rw,Fg=r,Fo=r", str(src), f"{REMOTE_HOST}:{REMOTE_STARMAP_DIR}/{name}"], check=True)
        print(f"[starmap] deployed to {REMOTE_HOST}:{REMOTE_STARMAP_DIR}/starmap.html", flush=True)
    if archive and shutil.which("rclone"):
        subprocess.run(["rclone", "mkdir", DRIVE_ARCHIVE_DIR], check=False)
        for src in (html_path, result_path, report_path):
            if src and src.is_file():
                subprocess.run(["rclone", "copy", "--drive-chunk-size", "4M", "--timeout", "45s", "--contimeout", "15s", "--retries", "2", str(src), f"{DRIVE_ARCHIVE_DIR}/"], check=True)
        print(f"[starmap] archived to {DRIVE_ARCHIVE_DIR}/", flush=True)


def run_audit(out_dir: Path, report_path: Path, html_path: Path) -> int:
    issues: list[str] = []
    for p in (out_dir / "sanitized_corpus.json", out_dir / "starmap_result.json", report_path, html_path):
        if p.is_file():
            issues.extend(audit_text_payload(p.read_text(encoding="utf-8"), label=p.name))
    if issues:
        print("AUDIT_FAILED:", "\n".join(issues), file=sys.stderr)
        return 1
    print("AUDIT_PASSED: zero secrets, zero emoji, zero raw LaTeX")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Obsidian + Inspiration Box GPU semantic starmap CLI")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("collect", "run", "render", "deploy", "audit"):
        sp = sub.add_parser(name)
        sp.add_argument("--vault", type=Path, default=DEFAULT_VAULT)
        sp.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
        sp.add_argument("--report", type=Path, default=DEFAULT_REPORT)
        sp.add_argument("--html", type=Path, default=DEFAULT_HTML)
        if name == "run":
            sp.add_argument("--gpu", default="L4", choices=["A100", "L4", "H100", "T4"])
            sp.add_argument("--incremental", action="store_true", help="Reuse cached embeddings for unchanged notes")
            sp.add_argument("--skip-gpu", action="store_true", help="Render from existing starmap_result.json")
            sp.add_argument("--deploy", action="store_true", help="Sync starmap to VPS /var/lib/surprise-box/")
            sp.add_argument("--archive", action="store_true", help="Archive artifacts to Google Drive via rclone")
            sp.add_argument("--force-text-only", action="store_true", help="Force legacy text-only starmap even if multimodal vault exists")
        if name == "deploy":
            sp.add_argument("--archive", action="store_true")

    args = p.parse_args()
    if args.cmd == "collect":
        print(json.dumps(collect_vault(args.vault, args.out_dir)["stats"], ensure_ascii=False, indent=2)); return 0
    if args.cmd == "audit":
        return run_audit(args.out_dir, args.report, args.html)
    if args.cmd == "render":
        res = refine_result_inplace(json.loads((args.out_dir / "starmap_result.json").read_text(encoding="utf-8")), args.out_dir)
        (args.out_dir / "starmap_result.json").write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
        st = json.loads((args.out_dir / "sanitize_stats.json").read_text(encoding="utf-8"))
        render_markdown_report(res, st, args.report); render_starmap_html(res, args.html)
        return run_audit(args.out_dir, args.report, args.html)
    if args.cmd == "deploy":
        deploy_starmap(args.html, args.out_dir / "starmap_result.json", archive=args.archive, report_path=args.report); return 0
    if args.cmd == "run":
        mm_cli = Path(__file__).with_name("colab_multimodal_vault.py")
        top_dirs = [d.name for d in args.vault.iterdir() if d.is_dir() and not d.name.startswith(".")] if args.vault.is_dir() else []
        is_full_vault = len(top_dirs) > 1
        if not args.force_text_only and is_full_vault and mm_cli.is_file() and (KIT_DIR / "colab_vlm_out" / "multimodal_vault_index.json").is_file():
            mm_cmd = [sys.executable, str(mm_cli), "build" if args.skip_gpu else "run", "--vault", str(args.vault)]
            if not args.skip_gpu: mm_cmd += ["--gpu", "A100" if args.gpu == "H100" else args.gpu, "--fallback-gpu", "L4"]
            if args.deploy: mm_cmd.append("--deploy")
            if args.archive: mm_cmd.append("--archive")
            print("[starmap] 检测到 2,000+ 跨介质索引，防回退自动委派 colab_multimodal_vault.py", flush=True)
            return subprocess.run(mm_cmd, check=False).returncode
        info = collect_vault(args.vault, args.out_dir)
        print(f"[starmap] collected {info['stats']['total_kept']} clean notes (excluded {info['stats']['total_excluded']})", flush=True)
        result_path = args.out_dir / "starmap_result.json"
        if not args.skip_gpu:
            result_path = run_gpu_clustering(args.out_dir, gpu=args.gpu, incremental=args.incremental)
            active, raw = check_active_assignments()
            print(f"[starmap] post-run Active assignments: {active}", flush=True)
            if active != 0: print(raw, file=sys.stderr)
        res = refine_result_inplace(json.loads(result_path.read_text(encoding="utf-8")), args.out_dir)
        result_path.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
        render_markdown_report(res, info["stats"], args.report); render_starmap_html(res, args.html)
        rc = run_audit(args.out_dir, args.report, args.html)
        if rc != 0: return rc
        if args.deploy or args.archive:
            deploy_starmap(args.html, result_path, archive=args.archive, report_path=args.report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
