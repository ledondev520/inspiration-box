"""Cookie-gated 'Ask My Vault' real-time cited Q&A routes, Keep-Alive SSE streaming & LRU answer cache."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import threading
import time
from collections import OrderedDict
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlparse

import fast_cache
import lab_routes
import rag_index

ASK_ASSETS = ("ask.css", "ask-page.js")
MEDIA_TYPES = rag_index.MEDIA_TYPES
_ASK_HTML_LOCK = threading.Lock()
_ASK_HTML_CACHE: tuple[float, tuple[tuple[str, int], ...], bytes, bytes, bytes, str] | None = None
_META_RESP_CACHE = fast_cache.EncodedRespCache(max_entries=16)
_HTTP_POOL_LOCK = threading.Lock()
_HTTP_POOL: dict[tuple[str, str, int], list[http.client.HTTPConnection]] = {}
_LLM_STAT_LOCK = threading.Lock()
_LLM_CALL_TS: list[float] = []
_LLM_MAX_PER_MIN = 40
_USAGE_TODAY: dict[str, object] = {"day": "", "calls": 0, "prompt_tokens": 0, "output_tokens": 0, "thought_tokens": 0}
_ANSWER_CACHE_LOCK = threading.Lock()
_ANSWER_CACHE: OrderedDict[str, dict] = OrderedDict()
_ANSWER_CACHE_DIR: str | None = None
_ANSWER_CACHE_MAX = 64

_MEDIA_ZH = {"note": "笔记", "image": "图片", "pdf": "文档", "pptx": "PPT", "video": "视频"}

_SUGGESTED = [
    "我库里关于独立开发变现和本地买断制工具写过哪些笔记？",
    "开源大模型和云端算力实测有哪些核心结论？",
    "耐力运动和护膝装备做过哪些分析或对比？",
    "灵感盒和历史老笔记有哪些跨界连接？",
]

# Backward-compatible aliases (used by server.py startup warmup and diagnostic scripts).
_get_index = rag_index.get_index
_build_index = rag_index.build_index
_retrieve = rag_index.retrieve


def _public_citations(citations: list[dict], is_guest: bool = False) -> list[dict]:
    out = []
    for c in citations:
        item = {k: v for k, v in c.items() if not k.startswith("_")}
        if is_guest:
            item["path"] = ""
            item["folder"] = "灵感盒"
        out.append(item)
    return out


def _llm_config() -> dict | None:
    g_key = (
        os.environ.get("BOX_GEMINI_API_KEY")
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("GOOGLE_API_KEY")
        or ""
    ).strip()
    if g_key:
        primary = (os.environ.get("BOX_GEMINI_MODEL") or "gemini-3.1-flash-lite").strip()
        models = list(dict.fromkeys([primary, "gemini-3.1-flash-lite", "gemini-flash-latest"]))
        return {
            "provider": "gemini",
            "api_key": g_key,
            "model": primary,
            "models": models,
        }
    o_base = (os.environ.get("BOX_LLM_BASE_URL") or "").strip().rstrip("/")
    o_key = (os.environ.get("BOX_LLM_API_KEY") or "").strip()
    if o_base and o_key:
        return {
            "provider": "openai_compat",
            "base_url": o_base,
            "api_key": o_key,
            "model": (os.environ.get("BOX_LLM_MODEL") or "gpt-4o-mini").strip(),
        }
    return None


def _build_copy_prompt(question: str, citations: list[dict]) -> str:
    if not citations:
        return question
    lines = [
        f"请严格基于以下 {len(citations)} 条个人知识库真实片段，用简体中文大白话回答问题。",
        "硬性约束：只能依据给定 [#编号] 片段作答；每句关键结论或数字必须标注对应 [#编号]；如资料未记载，必须明确回答「现有知识库资料未记载」，严禁编造、严禁 emoji。",
        f"问题：{question}",
        "",
    ]
    for c in citations:
        m_zh = _MEDIA_ZH.get(str(c.get("media_type") or ""), "笔记")
        lines.append(f"[#{c['rank']}] 《{c['title']}》（{m_zh}）")
        lines.append(c.get("_ctx") or c.get("full_text") or c["snippet"])
        lines.append("")
    return "\n".join(lines).strip()


def _build_grounded_llm_prompt(
    question: str,
    citations: list[dict],
    history: list[dict] | None = None,
    run_number: int = 0,
    note: str = "",
) -> str:
    evidence_lines = []
    for c in citations:
        m_zh = _MEDIA_ZH.get(str(c.get("media_type") or ""), "笔记")
        sec_txt = str(c.get("section") or "").strip()
        if run_number > 0 and int(c.get("run_number") or 0) == run_number:
            tag_lbl = f"本期第{run_number}期" + (f" · {sec_txt}" if sec_txt else "")
        else:
            tag_lbl = str(c.get("folder") or m_zh)
        evidence_lines.append(
            f"[#{c['rank']}] 《{c['title']}》（{tag_lbl}）\n{c.get('_ctx') or c.get('full_text') or c['snippet']}"
        )
    extra_blocks: list[str] = []
    if run_number > 0:
        extra_blocks.append(
            f"场景说明：用户当前正在第 {run_number} 期页面内伴读追问。"
            "请直接针对用户的问题或质疑作答，严禁把标有「本期」的片段当成「跨期/老笔记」重复复述；"
            "只有未标「本期」的片段才是真正的跨期或历史老笔记。"
        )
    if note:
        extra_blocks.append(f"用户对本期的个人备注：{note}")
    if history:
        turns = []
        for idx_t, turn in enumerate(history[-2:], 1):
            tq = str(turn.get("q") or "").strip()[:180]
            ta = str(turn.get("a") or "").strip()[:260]
            if tq:
                turns.append(f"第{idx_t}轮问：{tq}" + (f"\n第{idx_t}轮答：{ta}" if ta else ""))
        if turns:
            extra_blocks.append("前序对话（仅用于理解指代与追问上下文，所有事实与数字仍须严格出自参考片段）：\n" + "\n".join(turns))
    ctx_prefix = ("\n\n".join(extra_blocks) + "\n\n") if extra_blocks else ""
    return (
        "你是零幻觉个人知识库研究助手。请严格遵守以下 4 条规则：\n"
        "1. 只能依据下面编号为 [#1] 到 [#" + str(len(citations)) + "] 的真实资料片段回答，绝对不允许使用片段之外的常识、猜测或编造数字。\n"
        "2. 每一条关键结论、事实或数字后面必须紧跟对应出处编号，格式严格写成 [#1] 或 [#1][#3]，并尽量点出《标题》。\n"
        "3. 只要给定片段中包含与问题直接相关的事实、案例、数字或分析（即使分散在多篇片段中、或未覆盖问题里的个别修饰词），严禁在开头写「现有知识库资料未记载」，请直接分点给出有据结论，未涉及的细微维度仅在末尾用半句话顺带说明；只有当全部给定片段与所问主题毫无关系或完全缺少支撑事实时，才在首句写出「现有知识库资料未记载」。\n"
        "4. 使用简体中文大白话分点输出 3-5 句高密度结论（不超过 360 字），数字直接保留阿拉伯数字与百分号（如 3.5%、68.5%），严禁使用任何 emoji 或原始 LaTeX 公式代码。\n\n"
        f"{ctx_prefix}"
        f"用户问题：{question}\n\n"
        "参考片段：\n" + "\n\n".join(evidence_lines)
    )


def _close_quiet(conn: http.client.HTTPConnection) -> None:
    try:
        conn.close()
    except Exception:
        pass


def _acquire_conn(scheme: str, host: str, port: int, timeout: float) -> http.client.HTTPConnection:
    with _HTTP_POOL_LOCK:
        bucket = _HTTP_POOL.get((scheme, host, port))
        while bucket:
            conn = bucket.pop()
            if conn.sock is not None:
                conn.timeout = timeout
                return conn
            _close_quiet(conn)
    cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    return cls(host, port, timeout=timeout)


def _release_conn(key: tuple[str, str, int], conn: http.client.HTTPConnection, reusable: bool) -> None:
    if reusable and conn.sock is not None:
        with _HTTP_POOL_LOCK:
            bucket = _HTTP_POOL.setdefault(key, [])
            if len(bucket) < 4:
                bucket.append(conn)
                return
    _close_quiet(conn)


def _post_keepalive(url: str, payload: bytes, headers: dict[str, str], timeout: float = 16.0):
    parsed = urlparse(url)
    scheme = (parsed.scheme or "https").lower()
    host = parsed.hostname or ""
    port = parsed.port or (443 if scheme == "https" else 80)
    path_q = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
    key = (scheme, host, port)
    req_headers = {"Connection": "keep-alive", **headers}
    for attempt in range(2):
        conn = _acquire_conn(scheme, host, port, timeout)
        reused = conn.sock is not None
        try:
            conn.request("POST", path_q, body=payload, headers=req_headers)
            return key, conn, conn.getresponse()
        except (http.client.HTTPException, OSError):
            _close_quiet(conn)
            if attempt == 0 and reused:
                continue
            raise
    raise OSError("http_retry_exhausted")


def _extract_gemini_text(obj: dict) -> str:
    parts = ((obj.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def _allow_llm_call() -> bool:
    now = time.monotonic()
    with _LLM_STAT_LOCK:
        recent = [t for t in _LLM_CALL_TS if now - t < 60.0]
        if len(recent) >= _LLM_MAX_PER_MIN:
            _LLM_CALL_TS[:] = recent
            return False
        recent.append(now)
        _LLM_CALL_TS[:] = recent
        return True


def _record_llm_usage(usage: dict | None) -> None:
    day = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 8 * 3600))
    u = usage if isinstance(usage, dict) else {}
    with _LLM_STAT_LOCK:
        if _USAGE_TODAY["day"] != day:
            _USAGE_TODAY.update({"day": day, "calls": 0, "prompt_tokens": 0, "output_tokens": 0, "thought_tokens": 0})
        _USAGE_TODAY["calls"] = int(_USAGE_TODAY["calls"]) + 1
        _USAGE_TODAY["prompt_tokens"] = int(_USAGE_TODAY["prompt_tokens"]) + int(u.get("promptTokenCount") or 0)
        _USAGE_TODAY["output_tokens"] = int(_USAGE_TODAY["output_tokens"]) + int(u.get("candidatesTokenCount") or 0)
        _USAGE_TODAY["thought_tokens"] = int(_USAGE_TODAY["thought_tokens"]) + int(u.get("thoughtsTokenCount") or 0)


def get_usage_today() -> dict:
    day = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 8 * 3600))
    with _LLM_STAT_LOCK:
        if _USAGE_TODAY["day"] != day:
            return {"day": day, "calls": 0, "prompt_tokens": 0, "output_tokens": 0, "thought_tokens": 0}
        return dict(_USAGE_TODAY)


def _consume_sse(key, conn, resp, extract_fn, on_delta) -> tuple[str, dict | None]:
    chunks: list[str] = []
    last_usage: dict | None = None
    clean_eof = False
    try:
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="ignore").strip()
            if not line.startswith("data: "):
                continue
            body_s = line[6:].strip()
            if not body_s or body_s == "[DONE]":
                continue
            try:
                obj = json.loads(body_s)
                if isinstance(obj, dict) and isinstance(obj.get("usageMetadata"), dict):
                    last_usage = obj["usageMetadata"]
                piece = extract_fn(obj)
            except Exception:
                continue
            if piece:
                chunks.append(piece)
                if not on_delta(piece):
                    break
        else:
            clean_eof = True
    finally:
        _release_conn(key, conn, clean_eof and not resp.will_close)
    return "".join(chunks).strip(), last_usage


def call_gemini_text(
    prompt: str,
    *,
    max_tokens: int = 768,
    temperature: float = 0.25,
    cfg: dict | None = None,
    timeout: float = 16.0,
    on_delta=None,
) -> tuple[str | None, str, str]:
    """Shared Keep-Alive LLM text call for RAG Q&A, Spark, and AI assist with runaway guard & token telemetry."""
    use_cfg = cfg if cfg is not None else _llm_config()
    if not use_cfg:
        return None, "no_llm_key", ""
    if not _allow_llm_call():
        return None, "rate_limited", ""
    streaming = on_delta is not None
    req_timeout = max(timeout, 20.0) if streaming else timeout
    try:
        if use_cfg["provider"] == "gemini":
            payload = json.dumps({
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
            }).encode("utf-8")
            action = "streamGenerateContent?alt=sse&" if streaming else "generateContent?"
            for model in (use_cfg.get("models") or [use_cfg["model"]]):
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:{action}key={use_cfg['api_key']}"
                key, conn, resp = _post_keepalive(url, payload, {"Content-Type": "application/json"}, timeout=req_timeout)
                if resp.status != 200:
                    resp.read()
                    _release_conn(key, conn, not resp.will_close)
                    if resp.status == 404:
                        continue
                    return None, f"http_{resp.status}", ""
                if streaming:
                    text, umeta = _consume_sse(key, conn, resp, _extract_gemini_text, on_delta)
                else:
                    raw = resp.read()
                    _release_conn(key, conn, not resp.will_close)
                    parsed_obj = json.loads(raw.decode("utf-8"))
                    umeta = parsed_obj.get("usageMetadata") if isinstance(parsed_obj, dict) else None
                    text = _extract_gemini_text(parsed_obj).strip()
                if text:
                    _record_llm_usage(umeta)
                    return text, "", model
            return None, "empty_response", ""

        url = f"{use_cfg['base_url']}/chat/completions"
        req_obj: dict = {
            "model": use_cfg["model"],
            "temperature": temperature,
            "max_tokens": min(max_tokens, 900),
            "messages": [{"role": "user", "content": prompt}],
        }
        if streaming:
            req_obj["stream"] = True
        key, conn, resp = _post_keepalive(
            url,
            json.dumps(req_obj).encode("utf-8"),
            {"Content-Type": "application/json", "Authorization": f"Bearer {use_cfg['api_key']}"},
            timeout=req_timeout,
        )
        if resp.status != 200:
            resp.read()
            _release_conn(key, conn, not resp.will_close)
            return None, f"http_{resp.status}", ""
        if streaming:
            text, _ = _consume_sse(
                key, conn, resp,
                lambda o: str(((o.get("choices") or [{}])[0].get("delta") or {}).get("content") or ""),
                on_delta,
            )
        else:
            raw = resp.read()
            _release_conn(key, conn, not resp.will_close)
            text = str(json.loads(raw.decode("utf-8"))["choices"][0]["message"]["content"] or "").strip()
        if text:
            _record_llm_usage(None)
            return text, "", use_cfg["model"]
        return None, "empty_response", ""
    except Exception:
        return None, "llm_error", ""


def _call_llm(
    question: str,
    citations: list[dict],
    cfg: dict | None,
    on_delta=None,
    *,
    history: list[dict] | None = None,
    run_number: int = 0,
    note: str = "",
) -> tuple[str | None, str, str]:
    if not cfg or not citations:
        return None, "no_llm_key" if not cfg else "no_citations", ""
    prompt = _build_grounded_llm_prompt(question, citations, history=history, run_number=run_number, note=note)
    return call_gemini_text(prompt, max_tokens=1024, temperature=0.15, cfg=cfg, timeout=16.0, on_delta=on_delta)


def _try_llm_answer(
    question: str,
    citations: list[dict],
    cfg: dict | None,
    *,
    history: list[dict] | None = None,
    run_number: int = 0,
    note: str = "",
) -> tuple[str | None, str, str]:
    return _call_llm(question, citations, cfg, on_delta=None, history=history, run_number=run_number, note=note)


def _stream_llm_answer(
    question: str,
    citations: list[dict],
    cfg: dict | None,
    on_delta,
    *,
    history: list[dict] | None = None,
    run_number: int = 0,
    note: str = "",
) -> tuple[str | None, str, str]:
    return _call_llm(question, citations, cfg, on_delta=on_delta, history=history, run_number=run_number, note=note)


def _send_sse(handler, event: str, payload: dict) -> bool:
    raw = f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n\n".encode("utf-8")
    try:
        handler.wfile.write(raw)
        handler.wfile.flush()
        return True
    except (BrokenPipeError, ConnectionResetError, OSError):
        return False


def _cache_key_str(parts: tuple) -> str:
    raw = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:24]


def _cache_file(data_dir: Path) -> Path:
    return data_dir / "rag_answer_cache.json"


def _ensure_cache_loaded_locked(data_dir: Path) -> None:
    global _ANSWER_CACHE_DIR
    dir_key = str(data_dir)
    if _ANSWER_CACHE_DIR == dir_key:
        return
    _ANSWER_CACHE.clear()
    _ANSWER_CACHE_DIR = dir_key
    cpath = _cache_file(data_dir)
    if not cpath.is_file():
        return
    try:
        raw = json.loads(cpath.read_text(encoding="utf-8"))
        entries = raw.get("entries") if isinstance(raw, dict) else None
        if isinstance(entries, list):
            for pair in entries[-_ANSWER_CACHE_MAX:]:
                if isinstance(pair, list) and len(pair) == 2 and isinstance(pair[0], str) and isinstance(pair[1], dict):
                    _ANSWER_CACHE[pair[0]] = pair[1]
    except Exception:
        pass


def _persist_cache_locked(data_dir: Path) -> None:
    cpath = _cache_file(data_dir)
    try:
        payload = {"entries": [[k, v] for k, v in _ANSWER_CACHE.items()]}
        fast_cache.SHARED_DEBOUNCED_WRITER.schedule(cpath, fast_cache.fast_dumps_bytes(payload))
    except Exception:
        pass


def reset_answer_cache() -> None:
    global _ANSWER_CACHE_DIR
    fast_cache.SHARED_DEBOUNCED_WRITER.flush_now()
    with _ANSWER_CACHE_LOCK:
        _ANSWER_CACHE.clear()
        _ANSWER_CACHE_DIR = None


def _cache_get(data_dir: Path, cache_key: str) -> dict | None:
    with _ANSWER_CACHE_LOCK:
        _ensure_cache_loaded_locked(data_dir)
        hit = _ANSWER_CACHE.get(cache_key)
        if hit is not None:
            _ANSWER_CACHE.move_to_end(cache_key)
        return hit


def _cache_put(data_dir: Path, cache_key: str, entry: dict) -> None:
    with _ANSWER_CACHE_LOCK:
        _ensure_cache_loaded_locked(data_dir)
        _ANSWER_CACHE[cache_key] = entry
        _ANSWER_CACHE.move_to_end(cache_key)
        while len(_ANSWER_CACHE) > _ANSWER_CACHE_MAX:
            _ANSWER_CACHE.popitem(last=False)
        _persist_cache_locked(data_dir)


def _synthesize_local_answer(
    question: str, citations: list[dict], index: dict, media_type: str = "all", total_docs: int | None = None, is_guest: bool = False
) -> str:
    n_docs = index["total_docs"] if total_docs is None else total_docs
    label = "灵感盒" if is_guest else "知识库"
    if not citations:
        mt_hint = f"（筛选类型：{media_type}）" if media_type and media_type != "all" else ""
        return (
            f"现有{label}资料未记载与「{question}」直接匹配的条目{mt_hint}。"
            f"当前已收录 {n_docs} 条资料，建议切换筛选类型或改用 2-4 个具体关键词再试。"
        )
    head = f"从{label} {n_docs} 份资料中翻出 {len(citations)} 条直接依据："
    bullets = []
    for c in citations[:5]:
        brief = c["snippet"].strip()
        if len(brief) > 100:
            brief = brief[:100].rstrip() + "..."
        bullets.append(f"- [#{c['rank']}] 《{c['title']}》：{brief}")
    return head + "\n" + "\n".join(bullets)


def _render_ask_html_full(web_dir: Path) -> tuple[bytes, bytes, bytes, str] | None:
    global _ASK_HTML_CACHE
    now = time.monotonic()
    ttl = fast_cache.web_stat_ttl()
    with _ASK_HTML_LOCK:
        hit = _ASK_HTML_CACHE
        if hit and ttl > 0 and (now - hit[0]) < ttl and hit[1][0][0] == str(web_dir):
            return hit[2], hit[3], hit[4], hit[5]

    priv_html = web_dir.parent / "private" / "ask.html"
    if not priv_html.is_file():
        return None
    sig: list[tuple[str, int]] = [(str(web_dir), priv_html.stat().st_mtime_ns)]
    versions: dict[str, str] = {}
    for asset in ASK_ASSETS:
        ap = web_dir / asset
        if ap.is_file():
            st = ap.stat()
            sig.append((asset, st.st_mtime_ns))
            versions[asset] = f"{st.st_mtime_ns & 0xFFFFFF:x}{st.st_size & 0xFFFF:x}"
    sig_t = tuple(sig)
    with _ASK_HTML_LOCK:
        hit = _ASK_HTML_CACHE
        if hit and hit[1] == sig_t:
            _ASK_HTML_CACHE = (now, sig_t, hit[2], hit[3], hit[4], hit[5])
            return hit[2], hit[3], hit[4], hit[5]
    text = priv_html.read_text(encoding="utf-8")
    for asset, ver in versions.items():
        text = text.replace(f'"{asset}"', f'"{asset}?v={ver}"')
    raw = text.encode("utf-8")
    raw, gz, br = fast_cache.compress_variants(raw, min_size=256)
    etag = f'W/"ask-{hashlib.sha256(raw).hexdigest()[:14]}"'
    with _ASK_HTML_LOCK:
        _ASK_HTML_CACHE = (now, sig_t, raw, gz, br, etag)
    return raw, gz, br, etag


def _render_ask_html(web_dir: Path) -> tuple[bytes, str] | None:
    built = _render_ask_html_full(web_dir)
    return (built[0], built[3]) if built else None


_GUEST_SUGGESTED = [
    "这 27 期里关于副业和独立软件收钱的核心建议有哪些？",
    "跑步和耐力训练怎么练才能不伤膝盖？",
    "用 AI 干活怎样避免返工和胡编？",
    "做重大决策前最容易算错哪几笔隐性账？",
]
_GUEST_RL_LOCK = threading.Lock()
_GUEST_RL_HITS: dict[str, list[float]] = {}
_GUEST_RL_MAX = 20
_GUEST_RL_WIN = 600


def check_guest_ai_rate(ip: str) -> bool:
    """Sliding window per-IP limit for guest AI calls (20 req / 10 min)."""
    now = time.time()
    with _GUEST_RL_LOCK:
        recent = [t for t in _GUEST_RL_HITS.get(ip, []) if now - t < _GUEST_RL_WIN]
        if len(recent) >= _GUEST_RL_MAX:
            _GUEST_RL_HITS[ip] = recent
            return False
        recent.append(now)
        _GUEST_RL_HITS[ip] = recent
        if len(_GUEST_RL_HITS) > 256:
            _GUEST_RL_HITS.clear()
        return True


def _guest_dismissed_runs(data_dir: Path) -> set[int]:
    p = data_dir / "feedback.json"
    obj, _ = fast_cache.SHARED_JSON_CACHE.get(p, lambda: {"items": {}})
    items = obj.get("items") if isinstance(obj, dict) else {}
    if not isinstance(items, dict):
        return set()
    return {int(k) for k, v in items.items() if str(k).isdigit() and isinstance(v, dict) and v.get("rating") == "dismiss"}


def _guest_box_meta(idx: dict, dismissed: set[int]) -> tuple[int, int, int, dict[str, int]]:
    mc = {mt: 0 for mt in MEDIA_TYPES}
    for d in idx.get("docs") or ():
        if d.get("parent_id"):
            continue
        if not str(d.get("group") or "").startswith("box"):
            continue
        if str(d.get("id") or "").startswith(("starmap-", "spark-")) or d.get("folder") == "闪念箱":
            continue
        if d.get("run_number") and int(d["run_number"]) in dismissed:
            continue
        mt = d.get("media_type") or "note"
        mc[mt] = mc.get(mt, 0) + 1
    tot = sum(mc.values())
    return tot, mc["note"], max(0, tot - mc["note"]), mc


def handle_get(handler, path: str, head_only: bool, data_dir: Path, published_dir: Path, web_dir: Path) -> bool:
    if path in ("/ask", "/ask/", "/ask.html"):
        role = handler.auth_role()
        if role is None:
            lab_routes._send_auth_gate(handler, "问灵感盒", head_only)
            return True
        built = _render_ask_html_full(web_dir)
        if not built:
            handler.send_json(404, {"error": "ask_not_ready"})
            return True
        raw_html, gz_html, br_html, etag = built
        fast_cache.send_encoded_bytes(
            handler, HTTPStatus.OK, "text/html; charset=utf-8", raw_html, gz_html, br_html,
            etag=etag, cache_control="private, no-cache", head_only=head_only,
        )
        return True

    if path == "/api/ask-vault/meta":
        role = handler.auth_role()
        if role is None:
            handler.send_json(401, {"error": "auth_required"})
            return True
        is_guest = role == "guest"
        idx = rag_index.get_index(data_dir, published_dir)
        cfg = _llm_config()
        llm_on = cfg is not None
        llm_sig = (cfg["provider"], cfg["model"]) if cfg else ("", "")
        if not idx:
            payload = {
                "role": role, "ready": False, "total_docs": 0, "total_chunks": 0,
                "text_docs": 0, "visual_docs": 0, "media_counts": {mt: 0 for mt in MEDIA_TYPES},
                "has_vectors": False, "llm_enabled": llm_on,
                "llm_provider": "" if is_guest else llm_sig[0], "llm_model": "" if is_guest else llm_sig[1],
                "updated_at": "", "model": "", "folders": [],
                "suggested_questions": _GUEST_SUGGESTED if is_guest else _SUGGESTED,
            }
            raw = fast_cache.fast_dumps_bytes(payload)
            raw, gz, br = fast_cache.compress_variants(raw, min_size=512)
            etag = f'W/"askm-empty-{role}-{hashlib.sha1(raw).hexdigest()[:10]}"'
            fast_cache.send_encoded_bytes(
                handler, HTTPStatus.OK, "application/json; charset=utf-8", raw, gz, br,
                etag=etag, cache_control="private, no-cache", head_only=head_only,
            )
            return True
        dismissed = _guest_dismissed_runs(data_dir) if is_guest else set()
        usage = None if is_guest else get_usage_today()
        ck = (
            role, idx.get("sig"), llm_sig,
            tuple(sorted(dismissed)) if is_guest else (),
            (usage["day"], usage["calls"], usage["output_tokens"]) if usage else (),
        )
        hit = _META_RESP_CACHE.get(ck)
        if hit is None:
            if is_guest:
                g_tot, g_txt, g_vis, g_mc = _guest_box_meta(idx, dismissed)
                payload = {
                    "role": "guest", "ready": g_tot > 0, "total_docs": g_tot, "total_chunks": g_tot,
                    "text_docs": g_txt, "visual_docs": g_vis, "media_counts": g_mc,
                    "has_vectors": idx["has_vectors"], "llm_enabled": llm_on, "llm_provider": "", "llm_model": "",
                    "updated_at": idx["updated_at"], "model": "", "folders": [], "suggested_questions": _GUEST_SUGGESTED,
                }
            else:
                payload = {
                    "role": "owner", "ready": idx["ready"], "total_docs": idx["total_docs"],
                    "total_chunks": idx.get("total_chunks", idx["total_docs"]),
                    "text_docs": idx["text_docs"], "visual_docs": idx["visual_docs"],
                    "media_counts": idx["media_counts"], "has_vectors": idx["has_vectors"],
                    "llm_enabled": llm_on, "llm_provider": llm_sig[0], "llm_model": llm_sig[1],
                    "usage_today": usage, "updated_at": idx["updated_at"], "model": idx["model"],
                    "folders": idx["folders"], "suggested_questions": _SUGGESTED,
                }
            raw = fast_cache.fast_dumps_bytes(payload)
            raw, gz, br = fast_cache.compress_variants(raw, min_size=512)
            etag = f'W/"askm-{role}-{hashlib.sha1(raw).hexdigest()[:12]}"'
            hit = _META_RESP_CACHE.put(ck, (raw, gz, br, etag))
        raw, gz, br, etag = hit
        fast_cache.send_encoded_bytes(
            handler, HTTPStatus.OK, "application/json; charset=utf-8", raw, gz, br,
            etag=etag, cache_control="private, no-cache", head_only=head_only,
        )
        return True

    return False


def handle_post(handler, path: str, data_dir: Path, published_dir: Path) -> bool:
    if path != "/api/ask-vault":
        return False
    role = handler.auth_role()
    if role is None:
        handler.send_json(401, {"error": "auth_required"})
        return True
    is_guest = role == "guest"
    body = handler.read_json_body(16384) or {}
    question = str(body.get("question") or body.get("q") or "").strip()[:400]
    scope = str(body.get("scope") or "all").strip().lower()
    if scope not in ("all", "box", "legacy", "visual", "external"):
        scope = "all"
    dismissed: set[int] | None = None
    if is_guest:
        scope = "box_public"
        dismissed = _guest_dismissed_runs(data_dir)
    media_type = str(body.get("media_type") or "all").strip().lower()
    if media_type == "visual":
        media_type = "image"
    if media_type not in ("all",) + MEDIA_TYPES:
        media_type = "all"
    want_synth = body.get("synthesize", True)
    if isinstance(want_synth, str):
        want_synth = want_synth.lower() not in ("0", "false", "no", "off")
    else:
        want_synth = bool(want_synth)
    want_stream = bool(body.get("stream", False))
    try:
        top_k = max(1, min(8, int(body.get("top_k") or 5)))
    except (TypeError, ValueError):
        top_k = 5
    try:
        run_number = max(0, min(999, int(body.get("run_number") or 0)))
    except (TypeError, ValueError):
        run_number = 0
    if is_guest and dismissed and run_number in dismissed:
        run_number = 0
    note = "" if is_guest else str(body.get("note") or "").strip()[:300]
    raw_hist = body.get("history")
    history: list[dict] = []
    if isinstance(raw_hist, list):
        for item in raw_hist[-2:]:
            if isinstance(item, dict):
                hq = str(item.get("q") or "").strip()[:220]
                ha = str(item.get("a") or "").strip()[:320]
                if hq:
                    history.append({"q": hq, "a": ha})
    if not question:
        handler.send_json(400, {"error": "empty_question"})
        return True
    if is_guest and want_synth and not check_guest_ai_rate(handler.client_ip()):
        handler.send_json(429, {"error": "提问太快啦，休息几分钟再试"})
        return True

    t0 = time.perf_counter()
    idx = rag_index.get_index(data_dir, published_dir)
    cfg = _llm_config()
    if not idx or not idx["ready"]:
        handler.send_json(200, {
            "ready": False,
            "mode": "not_ready",
            "synthesized": False,
            "cached": False,
            "llm_available": cfg is not None,
            "question": question,
            "scope": "box" if is_guest else scope,
            "media_type": media_type,
            "run_number": run_number,
            "answer": "内容索引整理中，稍后就能直接提问。",
            "citations": [],
            "copy_prompt": question,
            "total_docs": 0,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        })
        return True

    cache_eligible = bool(want_synth and not history and not note)
    cache_key = _cache_key_str((
        "v2", idx["sig"], "guest" if is_guest else "owner", sorted(dismissed) if dismissed else [],
        " ".join(question.lower().split()), scope, media_type, run_number, top_k,
        cfg["model"] if (want_synth and cfg) else "local",
    ))
    cached = _cache_get(data_dir, cache_key) if cache_eligible else None
    g_meta = _guest_box_meta(idx, dismissed or set()) if is_guest else None
    resp_total_docs = g_meta[0] if g_meta is not None else idx["total_docs"]
    resp_media_counts = g_meta[3] if g_meta is not None else idx["media_counts"]
    resp_scope = "box" if is_guest else scope

    if cached is not None:
        if want_stream:
            handler.close_connection = True
            handler.send_response(HTTPStatus.OK)
            handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
            handler.send_header("Cache-Control", "private, no-cache, no-transform")
            handler.send_header("X-Accel-Buffering", "no")
            handler.send_header("Connection", "close")
            handler.end_headers()
            lat = round((time.perf_counter() - t0) * 1000, 1)
            if _send_sse(handler, "meta", {
                "ready": True, "question": question, "scope": resp_scope, "media_type": media_type,
                "run_number": run_number, "citations": cached["citations"], "copy_prompt": cached["copy_prompt"],
                "total_docs": resp_total_docs, "media_counts": resp_media_counts,
                "has_vectors": idx["has_vectors"], "updated_at": idx["updated_at"],
                "llm_available": cfg is not None, "will_stream": False, "retrieve_ms": lat, "cached": True,
            }):
                _send_sse(handler, "done", {
                    "mode": cached["mode"], "synthesized": cached["synthesized"], "cached": True,
                    "llm_model": "" if is_guest else cached["llm_model"], "fallback_reason": cached["fallback_reason"],
                    "answer": cached["answer"], "ttft_ms": lat, "latency_ms": lat,
                })
            return True
        handler.send_json(200, {
            "ready": True, "mode": cached["mode"], "synthesized": cached["synthesized"], "cached": True,
            "llm_available": cfg is not None, "llm_model": "" if is_guest else cached["llm_model"],
            "fallback_reason": cached["fallback_reason"], "question": question, "scope": resp_scope,
            "media_type": media_type, "run_number": run_number, "answer": cached["answer"], "citations": cached["citations"],
            "copy_prompt": cached["copy_prompt"], "total_docs": resp_total_docs,
            "media_counts": resp_media_counts, "has_vectors": idx["has_vectors"],
            "updated_at": idx["updated_at"], "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        })
        return True

    retrieve_q = f"{history[-1]['q'][:72]} {question}" if history else question
    citations = rag_index.retrieve(idx, retrieve_q, top_k=top_k, scope=scope, media_type=media_type, run_number=run_number, exclude_runs=dismissed)
    retrieve_ms = round((time.perf_counter() - t0) * 1000, 1)
    pub_cites = _public_citations(citations, is_guest=is_guest)
    copy_prompt = _build_copy_prompt(question, citations)

    if want_stream:
        handler.close_connection = True
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "private, no-cache, no-transform")
        handler.send_header("X-Accel-Buffering", "no")
        handler.send_header("Connection", "close")
        handler.end_headers()
        will_stream = bool(want_synth and citations and cfg)
        if not _send_sse(handler, "meta", {
            "ready": True, "question": question, "scope": resp_scope, "media_type": media_type,
            "run_number": run_number, "citations": pub_cites, "copy_prompt": copy_prompt, "total_docs": resp_total_docs,
            "media_counts": resp_media_counts, "has_vectors": idx["has_vectors"],
            "updated_at": idx["updated_at"], "llm_available": cfg is not None,
            "will_stream": will_stream, "retrieve_ms": retrieve_ms, "cached": False,
        }):
            return True

        llm_answer = None
        fallback_reason = ""
        used_model = ""
        ttft_ms = None
        if will_stream:
            def _on_delta(chunk: str) -> bool:
                nonlocal ttft_ms
                if ttft_ms is None:
                    ttft_ms = round((time.perf_counter() - t0) * 1000, 1)
                return _send_sse(handler, "delta", {"text": chunk})

            llm_answer, fallback_reason, used_model = _stream_llm_answer(
                question, citations, cfg, _on_delta, history=history, run_number=run_number, note=note
            )
        elif not want_synth:
            fallback_reason = "user_off"
        elif not cfg:
            fallback_reason = "no_llm_key"

        if llm_answer:
            mode = "gemini_rag" if (cfg and cfg["provider"] == "gemini") else "llm_rag"
            answer = llm_answer
            synthesized = True
            if cache_eligible:
                _cache_put(data_dir, cache_key, {
                    "mode": mode, "synthesized": True, "llm_model": used_model,
                    "fallback_reason": "", "answer": answer, "citations": pub_cites, "copy_prompt": copy_prompt,
                })
        else:
            mode = "evidence_structured" if citations else "no_match"
            answer = _synthesize_local_answer(question, citations, idx, media_type=media_type, total_docs=resp_total_docs, is_guest=is_guest)
            synthesized = False

        _send_sse(handler, "done", {
            "mode": mode, "synthesized": synthesized, "cached": False,
            "llm_model": "" if is_guest else (used_model if synthesized else ""), "fallback_reason": fallback_reason,
            "answer": answer, "ttft_ms": ttft_ms, "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        })
        return True

    llm_answer = None
    fallback_reason = ""
    used_model = ""
    if want_synth and citations:
        llm_answer, fallback_reason, used_model = _try_llm_answer(
            question, citations, cfg, history=history, run_number=run_number, note=note
        )
    elif not want_synth:
        fallback_reason = "user_off"

    if llm_answer:
        mode = "gemini_rag" if (cfg and cfg["provider"] == "gemini") else "llm_rag"
        answer = llm_answer
        synthesized = True
        if cache_eligible:
            _cache_put(data_dir, cache_key, {
                "mode": mode, "synthesized": True, "llm_model": used_model,
                "fallback_reason": "", "answer": answer, "citations": pub_cites, "copy_prompt": copy_prompt,
            })
    else:
        mode = "evidence_structured" if citations else "no_match"
        answer = _synthesize_local_answer(question, citations, idx, media_type=media_type, total_docs=resp_total_docs, is_guest=is_guest)
        synthesized = False

    handler.send_json(200, {
        "ready": True, "mode": mode, "synthesized": synthesized, "cached": False,
        "llm_available": cfg is not None, "llm_model": "" if is_guest else (used_model if synthesized else ""),
        "fallback_reason": fallback_reason, "question": question, "scope": resp_scope,
        "media_type": media_type, "run_number": run_number, "answer": answer, "citations": pub_cites,
        "copy_prompt": copy_prompt, "total_docs": resp_total_docs,
        "media_counts": resp_media_counts, "has_vectors": idx["has_vectors"],
        "updated_at": idx["updated_at"], "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
    })
    return True
