"""Owner-only lightweight AI assist endpoints: Starmap Bridge, Triage Preference Review, and Quiz/Flashcard AI."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

import rag_routes

_CACHE_LOCK = threading.Lock()
_CACHE_MEM: tuple[str, int, int, dict] | None = None
_MAX_CACHE = 120


def _clean_text(val: object, limit: int = 200) -> str:
    s = re.sub(r"[\U00010000-\U0010ffff\u2600-\u27bf]", "", str(val or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def _parse_json_obj(raw: str | None) -> dict | None:
    if not raw:
        return None
    m = re.search(r"\{[\s\S]*\}", raw.strip())
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _cache_path(data_dir: Path) -> Path:
    return data_dir / "ai_assist_cache.json"


def _read_cache_locked(data_dir: Path) -> dict:
    global _CACHE_MEM
    cpath = _cache_path(data_dir)
    if not cpath.is_file():
        return {"entries": {}}
    try:
        st = cpath.stat()
        key = (str(cpath), st.st_mtime_ns, st.st_size)
        if _CACHE_MEM and _CACHE_MEM[:3] == key:
            return _CACHE_MEM[3]
        obj = json.loads(cpath.read_text(encoding="utf-8"))
        if isinstance(obj, dict):
            _CACHE_MEM = (key[0], key[1], key[2], obj)
            return obj
    except Exception:
        pass
    return {"entries": {}}


def _cache_get(data_dir: Path, key: str) -> dict | None:
    with _CACHE_LOCK:
        val = (_read_cache_locked(data_dir).get("entries") or {}).get(key)
        return dict(val) if isinstance(val, dict) else None


def _cache_set(data_dir: Path, key: str, value: dict) -> None:
    global _CACHE_MEM
    with _CACHE_LOCK:
        store = _read_cache_locked(data_dir)
        entries = dict(store.get("entries") or {}) if isinstance(store.get("entries"), dict) else {}
        entries[key] = {**value, "cached_at": int(time.time())}
        if len(entries) > _MAX_CACHE:
            oldest = sorted(entries.items(), key=lambda kv: int((kv[1] or {}).get("cached_at") or 0))
            for k_drop, _ in oldest[: len(entries) - _MAX_CACHE]:
                entries.pop(k_drop, None)
        payload = {"entries": entries}
        cpath = _cache_path(data_dir)
        try:
            cpath.parent.mkdir(parents=True, exist_ok=True)
            tmp = cpath.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, cpath)
            st = cpath.stat()
            _CACHE_MEM = (str(cpath), st.st_mtime_ns, st.st_size, payload)
        except Exception:
            _CACHE_MEM = None


def _handle_starmap_bridge(data_dir: Path, body: dict, t0: float) -> tuple[int, dict]:
    kind = "island" if str(body.get("kind") or "").strip().lower() == "island" else "pair"
    ta = _clean_text(body.get("title_a") or body.get("title"), 96)
    sa = _clean_text(body.get("summary_a") or body.get("summary"), 360)
    fa = _clean_text(body.get("folder_a") or body.get("folder"), 40)
    tb = _clean_text(body.get("title_b") or body.get("nearest_title"), 96)
    sb = _clean_text(body.get("summary_b") or body.get("nearest_summary"), 360)
    fb = _clean_text(body.get("folder_b"), 40)
    sim = body.get("similarity")
    force = bool(body.get("force", False))
    if not ta:
        return 400, {"error": "missing_title"}

    ck_raw = f"{kind}|{ta}|{tb}|{sa[:120]}|{sb[:120]}"
    ck = "sm:" + hashlib.sha1(ck_raw.encode("utf-8")).hexdigest()[:18]
    if not force:
        hit = _cache_get(data_dir, ck)
        if hit and hit.get("hook"):
            return 200, {
                "ok": True, "action": "starmap_bridge", "cached": True,
                "synthesized": bool(hit.get("synthesized")), "model": str(hit.get("model") or ""),
                "hook": hit["hook"], "points": hit.get("points") or [],
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            }

    if kind == "island":
        prompt = (
            "你帮用户解读个人知识库语义星图里的「低密度孤岛笔记」。\n"
            "硬性约束：只用简体中文大白话，严禁黑话（赋能/抓手/闭环/范式/底层逻辑），严禁 emoji，严禁公式代码。\n"
            "严格只输出 JSON："
            '{"hook":"一句话点破这篇孤岛笔记为什么独特、值得被重新翻出来（<=38字）","points":['
            '{"label":"独门视角","text":"它和主线笔记不一样的地方在哪（<=58字）"},'
            '{"label":"跨界拼法","text":"把它和最近邻笔记凑一起能做出什么新东西（<=58字）"},'
            '{"label":"下一步动作","text":"今天花 15 分钟怎么把这篇孤岛接回常用体系（<=58字）"}'
            "]}\n\n"
            f"孤岛笔记：《{ta}》（目录：{fa or '未分类'}）\n摘要：{sa or '暂无摘要'}\n"
            + (f"语义最近邻：《{tb}》\n摘要：{sb or '暂无摘要'}" if tb else "")
        )
    else:
        sim_s = f"{float(sim) * 100:.1f}%" if isinstance(sim, (int, float)) and sim > 0 else ""
        prompt = (
            "你帮用户解读个人知识库语义星图里两条跨目录笔记的隐藏联系。\n"
            "硬性约束：只用简体中文大白话，严禁黑话（赋能/抓手/闭环/范式/底层逻辑），严禁 emoji，严禁公式代码。\n"
            "严格只输出 JSON："
            '{"hook":"一句话说清这两篇笔记到底在哪个关键点上相通（<=38字）","points":['
            '{"label":"共同暗线","text":"剥开表面领域，它们解决的是什么同类问题（<=58字）"},'
            '{"label":"可复用套路","text":"把其中一篇的做法搬到另一篇，具体怎么用（<=58字）"},'
            '{"label":"立刻试一下","text":"今天不用花钱怎么验证这个跨界组合（<=58字）"}'
            "]}\n\n"
            f"笔记 A：《{ta}》（目录：{fa or '未分类'}）\n摘要：{sa or '暂无摘要'}\n\n"
            f"笔记 B：《{tb or '相关笔记'}》（目录：{fb or '未分类'}）{(' 相似度 ' + sim_s) if sim_s else ''}\n摘要：{sb or '暂无摘要'}"
        )

    raw, _, model_used = rag_routes.call_gemini_text(prompt, max_tokens=560, temperature=0.35)
    parsed = _parse_json_obj(raw)
    if parsed and parsed.get("hook") and isinstance(parsed.get("points"), list):
        pts = [
            {"label": _clean_text(p.get("label") or f"要点 {i}", 16), "text": _clean_text(p.get("text"), 120)}
            for i, p in enumerate(parsed["points"][:3], 1) if isinstance(p, dict) and p.get("text")
        ]
        if pts:
            res = {"synthesized": True, "model": model_used, "hook": _clean_text(parsed["hook"], 90), "points": pts}
            _cache_set(data_dir, ck, res)
            return 200, {"ok": True, "action": "starmap_bridge", "cached": False, **res, "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}

    hook = f"《{ta[:26]}》与《{(tb or '周边主题')[:24]}》跨目录呼应，适合合起来看。"
    pts = [
        {"label": "来源切面", "text": f"《{ta[:22]}》来自「{fa or '笔记库'}」，可对照「{fb or '相邻主题'}」视角重读。"},
        {"label": "摘要线索", "text": (sa or sb or "点开原文对照两篇核心结论即可提炼跨界动作。")[:96]},
    ]
    return 200, {
        "ok": True, "action": "starmap_bridge", "cached": False, "synthesized": False, "model": "",
        "hook": hook, "points": pts, "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
    }


def _handle_triage_review(data_dir: Path, body: dict, load_manifest, read_feedback, t0: float) -> tuple[int, dict]:
    fb = read_feedback() if callable(read_feedback) else {}
    manifest = load_manifest() if callable(load_manifest) else {}
    by_run = {int(it.get("run_number") or 0): it for it in (manifest.get("items") or []) if isinstance(it, dict)}

    counts = {"spark": 0, "deep": 0, "ok": 0, "dismiss": 0}
    liked_lines: list[str] = []
    dismiss_lines: list[str] = []
    sig_parts: list[str] = []
    for k in sorted(fb.keys(), key=lambda x: int(x) if str(x).isdigit() else 0):
        entry = fb.get(k)
        if not isinstance(entry, dict):
            continue
        rating = str(entry.get("rating") or "").strip()
        if rating not in counts:
            continue
        counts[rating] += 1
        rn = int(k) if str(k).isdigit() else 0
        it = by_run.get(rn) or {}
        title = _clean_text((it.get("visual") or {}).get("short_title") or it.get("topic") or f"第 {rn} 期", 54)
        pillar = _clean_text((it.get("visual") or {}).get("pillar") or it.get("slot") or "", 16)
        note = _clean_text(entry.get("note") or "", 80)
        sig_parts.append(f"{rn}:{rating}:{note}")
        line = f"R{rn:02d}[{rating}/{pillar}]《{title}》" + (f" 备注：{note}" if note else "")
        if rating in ("spark", "deep"):
            liked_lines.append(line)
        elif rating == "dismiss":
            dismiss_lines.append(line)

    if not liked_lines:
        return 200, {
            "ok": True, "action": "triage_review", "cached": False, "synthesized": False, "empty": True,
            "model": "", "counts": counts,
            "summary": "还没有标记为「有启发」或「想深挖」的卡片，先在划卡里挑几张感兴趣的再复盘偏好。",
            "themes": [], "next_topics": [],
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    force = bool(body.get("force", False))
    ck = "tr:" + hashlib.sha1("|".join(sig_parts).encode("utf-8")).hexdigest()[:18]
    if not force:
        hit = _cache_get(data_dir, ck)
        if hit and hit.get("summary"):
            return 200, {
                "ok": True, "action": "triage_review", "cached": True, "empty": False,
                "synthesized": bool(hit.get("synthesized")), "model": str(hit.get("model") or ""),
                "counts": counts, "summary": hit["summary"],
                "themes": hit.get("themes") or [], "next_topics": hit.get("next_topics") or [],
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            }

    prompt = (
        "你是用户的个人选题与灵感复盘搭档。根据用户在灵感盒划卡中的真实偏好记录，用大白话提炼他的口味雷达与下一轮选题建议。\n"
        "硬性约束：只依据下面真实清单归纳，严禁编造不存在的期号，严禁黑话，严禁 emoji。\n"
        "严格只输出 JSON："
        '{"summary":"一句话直白概括你最近最上头的方向与明显回避的方向（<=55字）","themes":['
        '{"title":"偏好主线名（<=14字）","body":"具体表现在哪几期，说明你真正在意什么（<=64字）"}'
        '],"next_topics":["下一轮最值得深挖的具体选题建议 1（<=28字）","选题建议 2","选题建议 3"]}\n\n'
        f"标记为有启发/想深挖（共 {len(liked_lines)} 期）：\n" + "\n".join(liked_lines[-24:])
        + (f"\n\n跳过/不感兴趣（共 {len(dismiss_lines)} 期）：\n" + "\n".join(dismiss_lines[-12:]) if dismiss_lines else "")
    )
    raw, _, model_used = rag_routes.call_gemini_text(prompt, max_tokens=640, temperature=0.35)
    parsed = _parse_json_obj(raw)
    if parsed and parsed.get("summary") and isinstance(parsed.get("themes"), list):
        themes = [
            {"title": _clean_text(th.get("title") or f"方向 {i}", 24), "body": _clean_text(th.get("body"), 120)}
            for i, th in enumerate(parsed["themes"][:3], 1) if isinstance(th, dict) and th.get("body")
        ]
        next_topics = [_clean_text(x, 60) for x in (parsed.get("next_topics") or [])[:3] if _clean_text(x, 60)]
        res = {"synthesized": True, "model": model_used, "summary": _clean_text(parsed["summary"], 120), "themes": themes, "next_topics": next_topics}
        _cache_set(data_dir, ck, res)
        return 200, {"ok": True, "action": "triage_review", "cached": False, "empty": False, "counts": counts, **res, "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}

    return 200, {
        "ok": True, "action": "triage_review", "cached": False, "empty": False, "synthesized": False, "model": "",
        "counts": counts,
        "summary": f"已收集 {counts['spark']} 期「有启发」、{counts['deep']} 期「想深挖」、{counts['dismiss']} 期跳过，可结合这些期号安排下轮深挖。",
        "themes": [{"title": "高兴趣期号", "body": "；".join(liked_lines[-4:])[:120]}],
        "next_topics": [],
        "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
    }


def _handle_quiz_grade(data_dir: Path, body: dict, t0: float) -> tuple[int, dict]:
    mode = "drill" if str(body.get("mode") or "").strip().lower() == "drill" else "grade"
    if mode == "drill":
        front = _clean_text(body.get("front") or body.get("question"), 220)
        back = _clean_text(body.get("back") or body.get("expected"), 320)
        topic = _clean_text(body.get("topic"), 64)
        force = bool(body.get("force", False))
        if not front:
            return 400, {"error": "missing_front"}
        ck = "dr:" + hashlib.sha1(f"{front}|{back}".encode("utf-8")).hexdigest()[:18]
        if not force:
            hit = _cache_get(data_dir, ck)
            if hit and hit.get("scenario_q"):
                return 200, {
                    "ok": True, "action": "quiz_grade", "mode": "drill", "cached": True,
                    "synthesized": bool(hit.get("synthesized")), "model": str(hit.get("model") or ""),
                    "scenario_q": hit["scenario_q"], "hint": hit.get("hint") or "", "answer": hit.get("answer") or "",
                    "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                }
        prompt = (
            "你是实战教练。把下面这张记忆闪卡改写成 1 道「真实生活/工作场景变式追问题」，考用户是不是真懂了而不是死背。\n"
            "硬性约束：只用简体中文大白话，严禁黑话，严禁 emoji。\n"
            "严格只输出 JSON："
            '{"scenario_q":"具体场景化提问（<=65字）","hint":"一句不剧透的思考提示（<=36字）","answer":"直白可执行的参考思路（<=90字）"}\n\n'
            + (f"所属主题：{topic}\n" if topic else "")
            + f"原闪卡问题：{front}\n原闪卡答案：{back}"
        )
        raw, _, model_used = rag_routes.call_gemini_text(prompt, max_tokens=420, temperature=0.45)
        parsed = _parse_json_obj(raw)
        if parsed and parsed.get("scenario_q"):
            res = {
                "synthesized": True, "model": model_used,
                "scenario_q": _clean_text(parsed["scenario_q"], 130),
                "hint": _clean_text(parsed.get("hint"), 80),
                "answer": _clean_text(parsed.get("answer"), 180),
            }
            _cache_set(data_dir, ck, res)
            return 200, {"ok": True, "action": "quiz_grade", "mode": "drill", "cached": False, **res, "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}
        return 200, {
            "ok": True, "action": "quiz_grade", "mode": "drill", "cached": False, "synthesized": False, "model": "",
            "scenario_q": f"如果你明天在真实项目里遇到「{front[:42]}」的情况，你会先改哪一步？",
            "hint": "试着用自己的话举一个你手头项目的例子。",
            "answer": back[:140] or "对照原卡片核心结论，先挑一个最小场景验证。",
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    question = _clean_text(body.get("question"), 220)
    expected = _clean_text(body.get("expected"), 220)
    user_answer = _clean_text(body.get("user_answer"), 220)
    rationale = _clean_text(body.get("rationale"), 240)
    if not user_answer or not expected:
        return 400, {"error": "missing_answer_or_expected"}

    prompt = (
        "你是宽容但讲理的判题老师。判断用户用自己话写的填空回答，在核心语义上是否答中了参考答案。\n"
        "硬性约束：只看意思对不对，不抠字眼；用简体中文大白话点评；严禁 emoji。\n"
        "严格只输出 JSON："
        '{"correct":true,"verdict":"答对了 或 基本对 或 有偏差","feedback":"一句话指出答中了哪点、还差哪点（<=65字）","key_point":"最关键的一句记忆锚点（<=36字）"}\n\n'
        f"题目：{question}\n参考答案：{expected}\n"
        + (f"解析：{rationale}\n" if rationale else "")
        + f"用户回答：{user_answer}"
    )
    raw, _, model_used = rag_routes.call_gemini_text(prompt, max_tokens=320, temperature=0.1)
    parsed = _parse_json_obj(raw)
    if parsed and "correct" in parsed:
        ok_flag = bool(parsed.get("correct"))
        verdict = _clean_text(parsed.get("verdict") or ("答对了" if ok_flag else "有偏差"), 12)
        return 200, {
            "ok": True, "action": "quiz_grade", "mode": "grade", "synthesized": True, "model": model_used,
            "correct": ok_flag, "verdict": verdict,
            "feedback": _clean_text(parsed.get("feedback"), 130),
            "key_point": _clean_text(parsed.get("key_point") or expected, 80),
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    # Local fallback: normalized overlap
    norm_u = re.sub(r"[\s，。、；：！？\"'（）()\-]+", "", user_answer.lower())
    norm_e = re.sub(r"[\s，。、；：！？\"'（）()\-]+", "", expected.lower())
    hit = bool(norm_u and norm_e and (norm_u in norm_e or norm_e in norm_u))
    return 200, {
        "ok": True, "action": "quiz_grade", "mode": "grade", "synthesized": False, "model": "",
        "correct": hit, "verdict": "答对了" if hit else "有偏差",
        "feedback": f"参考答案：{expected}", "key_point": expected[:60],
        "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
    }


def handle_post(handler, path: str, data_dir: Path, published_dir: Path, load_manifest, read_feedback) -> bool:
    if path != "/api/ai-assist":
        return False
    role = handler.auth_role()
    if role is None:
        handler.send_json(401, {"error": "auth_required"})
        return True
    if role != "owner":
        handler.send_json(403, {"error": "owner_only"})
        return True
    body = handler.read_json_body(12288) or {}
    action = str(body.get("action") or "").strip().lower()
    t0 = time.perf_counter()
    if action == "starmap_bridge":
        code, payload = _handle_starmap_bridge(data_dir, body, t0)
    elif action == "triage_review":
        code, payload = _handle_triage_review(data_dir, body, load_manifest, read_feedback, t0)
    elif action == "quiz_grade":
        code, payload = _handle_quiz_grade(data_dir, body, t0)
    else:
        code, payload = 400, {"error": "unknown_action"}
    handler.send_json(code, payload)
    return True
