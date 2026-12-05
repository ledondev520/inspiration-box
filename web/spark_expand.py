"""Spark Expansion APIs: 1-Page Action Blueprint, Auto-Growing Clues, Link Digest Ingest & 4 Scenario Capsules."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import link_parser
import rag_routes

try:
    import box_content_hygiene as _hygiene  # type: ignore
except Exception:
    _hygiene = None

TZ_CST = dt.timezone(dt.timedelta(hours=8))
INGEST_LOCK = threading.Lock()
_PREWARM_LOCK = threading.Lock()
_PREWARM_ACTIVE: set[tuple[str, int, str, bool]] = set()
_CHALLENGE_ANGLES = ("devil", "flip10x", "bet30m")
_CAPSULES_CACHE: dict[tuple, tuple[dict, str]] = {}
_SPARK_POOLS_CACHE: tuple[tuple, dict] | None = None
_DAILY_DECK_CACHE: dict[tuple, tuple[dict, str]] = {}
MAX_FETCH_BYTES = link_parser.MAX_FETCH_BYTES
MAX_QUEUE = 120
_STALE_PARSING_SEC = 45

SCENARIO_SPECS = [
    ("money", "找副业怎么收钱", "把小工具和手艺变成真进账"),
    ("ai", "用 AI 怎么省返工", "防胡编、少折腾，让工具真替你省时间"),
    ("decision", "做决定前先算账", "别拍脑袋，把隐性成本算明白再动手"),
    ("sport", "跑步游泳怎么练不伤", "耐力提速、动作省力和练完怎么恢复"),
]


def _queue_path(data_dir: Path) -> Path:
    return data_dir / "ingest_queue.json"


extract_url_and_note = link_parser.extract_url_and_note
delete_clipping = link_parser.delete_clipping
_is_safe_public_url = link_parser.is_safe_public_url
_extract_html_readable = link_parser.extract_html_readable
_normalize_fetch_url = link_parser.normalize_fetch_url
_fetch_public_text = link_parser.fetch_public_text


def build_blueprint(spark_mod, data_dir: Path, published_dir: Path, text: str, tag: str = "", source_run: int | None = None, spark_id: str = "", force: bool = False, is_guest: bool = False) -> dict:
    clean_text = spark_mod._clean_line(text, 600)
    ck = ("bp_pub:" if is_guest else "bp:") + hashlib.sha1(clean_text.encode("utf-8")).hexdigest()[:16]
    if not force:
        hit = spark_mod._cache_get(data_dir, ck)
        if hit and hit.get("title"):
            if spark_id and not is_guest:
                _attach_blueprint_to_spark(spark_mod, data_dir, spark_id, hit)
            return {**hit, "cached": True, "model": "" if is_guest else hit.get("model", "")}

    idx = rag_routes._get_index(data_dir, published_dir)
    dismissed = rag_routes._guest_dismissed_runs(data_dir) if is_guest else None
    raw_refs = (
        rag_routes._retrieve(idx, clean_text, top_k=5, scope="box_public" if is_guest else "all", media_type="all", exclude_runs=dismissed)
        if idx else []
    )
    refs = [r for r in raw_refs if not spark_mod._is_noise_doc(r)][:3]
    ref_lines = "\n".join(f"- 《{r['title']}》：{r['snippet'][:120]}" for r in refs)
    ref_hdr = "灵感盒里相关的往期内容：\n" if is_guest else "库里翻到的相关老笔记：\n"
    prompt = (
        "你是一个说话特别实在、讨厌空话的创业搭档。请把下面这个灵感变成一份「今晚就能动手的一页小方案」。\n"
        "硬规则：必须像朋友聊天一样说大白话，严禁使用赋能、抓手、闭环、范式、颗粒度、底层逻辑等黑话，严禁 emoji，严禁公式代码。\n"
        "严格只输出 JSON："
        '{"title":"直白的方案名字（<=16字）","who_pays":"谁最头疼这个问题、为什么愿意用或掏钱（<=65字）",'
        '"mvp_two":["最简版只做的第1件事（<=34字）","最简版只做的第2件事（<=34字）"],'
        '"first_step":"今晚花半小时先干哪一步、第一波发给谁看（<=65字）",'
        '"pitfall":"最容易白费劲或踩坑的1个地方（<=55字）"}\n\n'
        f"灵感内容：{clean_text}\n"
        + (f"{ref_hdr}{ref_lines}\n" if ref_lines else "")
    )
    raw, model_used = spark_mod._call_raw_llm(prompt, max_tokens=560, temperature=0.45)
    parsed = spark_mod._parse_json_obj(raw)
    ref_cards = [{"title": r["title"], "folder": "" if is_guest else r["folder"], "media_label": spark_mod.MEDIA_LABEL.get(r["media_type"], "笔记")} for r in refs]

    if parsed and parsed.get("title"):
        mvp_raw = parsed.get("mvp_two") if isinstance(parsed.get("mvp_two"), list) else []
        mvp_two = [spark_mod._clean_line(x, 60) for x in mvp_raw[:2] if str(x or "").strip()]
        if len(mvp_two) < 2:
            mvp_two = (mvp_two + ["先做一个单页能跑通的核心功能", "把输出结果做成能一键复制或分享"])[:2]
        bp = {
            "ok": True,
            "synthesized": True,
            "model": "" if is_guest else model_used,
            "title": spark_mod._clean_line(parsed.get("title") or "一页动手方案", 30),
            "who_pays": spark_mod._clean_line(parsed.get("who_pays") or "", 120),
            "mvp_two": mvp_two,
            "first_step": spark_mod._clean_line(parsed.get("first_step") or "", 120),
            "pitfall": spark_mod._clean_line(parsed.get("pitfall") or "", 100),
            "refs": ref_cards,
        }
        bp["build_prompt"] = _make_build_prompt(bp, clean_text)
        spark_mod._cache_set(data_dir, ck, bp)
    else:
        bp = {
            "ok": True,
            "synthesized": False,
            "model": "",
            "title": spark_mod._clean_line(clean_text[:14], 20) + " · 动手卡",
            "who_pays": "先把这件事讲给 3 个最可能遇到同类麻烦的朋友，看谁会追问「你做出来发我试试」。",
            "mvp_two": ["只做最省事的那 1 个核心按钮，其他功能全砍掉", "用 3 条真实案例跑出前后对比图，让人一眼看懂省了什么"],
            "first_step": "今晚花 30 分钟画一张 1 屏草图或写一个极简脚本，直接发到小群里收真实吐槽。",
            "pitfall": "别一上来就做登录注册、后台管理和大而全功能，先确认有人真愿意用。",
            "refs": ref_cards,
        }
        bp["build_prompt"] = _make_build_prompt(bp, clean_text)

    if spark_id and not is_guest:
        _attach_blueprint_to_spark(spark_mod, data_dir, spark_id, bp)
    return bp


def _make_build_prompt(bp: dict, orig_text: str) -> str:
    mvp = "；".join(bp.get("mvp_two") or [])
    return (
        f"帮我做一个极简网页小原型：{bp['title']}\n"
        f"原始想法：{orig_text}\n"
        f"目标用户：{bp['who_pays']}\n"
        f"最简版只做 2 件事：{mvp}\n"
        f"注意避坑：{bp['pitfall']}\n"
        "要求：单文件 HTML、白天亮色极简风、390px 手机优先、全中文大白话、严禁 emoji。"
    )


def _attach_blueprint_to_spark(spark_mod, data_dir: Path, spark_id: str, bp: dict) -> None:
    with spark_mod.SPARK_LOCK:
        store = spark_mod._read_json(spark_mod._sparks_path(data_dir), {"items": []})
        items = store.get("items") if isinstance(store.get("items"), list) else []
        changed = False
        for it in items:
            if str(it.get("id") or "") == spark_id:
                it["blueprint"] = {k: bp[k] for k in ("title", "who_pays", "mvp_two", "first_step", "pitfall", "build_prompt", "refs") if k in bp}
                changed = True
                break
        if changed:
            spark_mod._write_json(spark_mod._sparks_path(data_dir), {"updated_at": dt.datetime.now(TZ_CST).isoformat(timespec="seconds"), "items": items})


def find_new_clues_for_spark(spark_mod, idx: dict | None, manifest: dict, spark_item: dict) -> list[dict]:
    if not idx or not spark_item.get("text"):
        return []
    seen_ids = {str(e.get("id") or "") for e in (spark_item.get("echoes") or []) if isinstance(e, dict)}
    if spark_item.get("id"):
        seen_ids.add(f"spark-{spark_item['id']}")
    seen_titles = {str(e.get("title") or "")[:24] for e in (spark_item.get("echoes") or []) if isinstance(e, dict)}
    src_run = int(spark_item.get("source_run") or 0)
    hits = rag_routes._retrieve(idx, spark_item["text"], top_k=7, scope="all", media_type="all")
    clues: list[dict] = []
    self_prefix = f"spark-{spark_item['id']}#" if spark_item.get("id") else ""
    for h in hits:
        if spark_mod._is_noise_doc(h):
            continue
        hid = str(h.get("id") or "")
        if self_prefix and hid.startswith(self_prefix):
            continue
        raw_ht = str(h.get("title") or "")
        if hid.startswith("spark-") and re.match(r"^\[闪念\]\s*https?://", raw_ht, re.IGNORECASE):
            continue
        ht = (_hygiene.clean_human_title(raw_ht, str(h.get("path") or "")) if _hygiene else raw_ht) or raw_ht
        if hid in seen_ids or ht[:24] in seen_titles:
            continue
        rn = int(h.get("run_number") or 0)
        if src_run and rn == src_run:
            continue
        if int(h.get("relevance_pct") or 0) < 55:
            continue
        clues.append({
            "id": hid,
            "title": ht[:80],
            "folder": str(h.get("folder") or "")[:36],
            "media_label": spark_mod.MEDIA_LABEL.get(h.get("media_type", "note"), "笔记"),
            "run_number": rn or None,
            "relevance_pct": int(h.get("relevance_pct") or 0),
        })
        if len(clues) >= 2:
            break
    return clues


def grow_spark_clues(spark_mod, data_dir: Path, published_dir: Path, manifest: dict, spark_id: str = "") -> dict:
    idx = rag_routes._get_index(data_dir, published_dir)
    now_iso = dt.datetime.now(TZ_CST).isoformat(timespec="seconds")
    updated_item = None
    total_new = 0
    with spark_mod.SPARK_LOCK:
        store = spark_mod._read_json(spark_mod._sparks_path(data_dir), {"items": []})
        items = store.get("items") if isinstance(store.get("items"), list) else []
        for it in items:
            if spark_id and str(it.get("id") or "") != spark_id:
                continue
            clues = find_new_clues_for_spark(spark_mod, idx, manifest, it)
            if clues:
                it["new_clues"] = clues
                total_new += len(clues)
            if spark_id:
                updated_item = it
                break
        spark_mod._write_json(spark_mod._sparks_path(data_dir), {"updated_at": now_iso, "items": items})
    return {"ok": True, "item": updated_item, "new_clues_found": total_new, "items": items if not spark_id else None}


def _is_raw_url_text(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return True
    rem = re.sub(r"https?://[^\s<>\"'\]]+", "", s, flags=re.IGNORECASE).strip(" -—:：|[]【】")
    return len(rem) < 4


def _is_unparsed_link_item(item: dict | None, allow_recent_retry: bool = False) -> bool:
    if not isinstance(item, dict):
        return False
    status = str(item.get("ingest_status") or "").strip().lower()
    if status == "parsing":
        return True
    if status == "failed":
        if allow_recent_retry:
            return True
        attempted = int(item.get("ingest_attempted_at") or 0)
        return not attempted or (int(time.time()) - attempted) >= 60
    if item.get("digested") is True or item.get("queued_heavy") is True:
        return False
    txt = str(item.get("text") or "").strip()
    if _is_raw_url_text(txt):
        return True
    return any(m in txt for m in ("链接已收藏，随时可用云端脚本深入拆解", "暂时未能抓到正文", "正在解析正文"))


def recover_stale_parsing(spark_mod, data_dir: Path, max_age_sec: int = _STALE_PARSING_SEC) -> list[dict]:
    now_ts = int(time.time())
    changed = False
    with spark_mod.SPARK_LOCK:
        store = spark_mod._read_json(spark_mod._sparks_path(data_dir), {"items": []})
        items = store.get("items") if isinstance(store.get("items"), list) else []
        for it in items:
            if not isinstance(it, dict) or it.get("ingest_status") != "parsing":
                continue
            started = int(it.get("ingest_started_at") or 0)
            if not started or (now_ts - started) >= max_age_sec:
                it["ingest_status"] = "failed"
                it["ingest_error"] = "解析超时，点重新解析重试"
                it.pop("ingest_started_at", None)
                changed = True
        if changed:
            spark_mod._write_json(
                spark_mod._sparks_path(data_dir),
                {"updated_at": dt.datetime.now(TZ_CST).isoformat(timespec="seconds"), "items": items},
            )
        return list(items)


def _find_spark_by_id(spark_mod, data_dir: Path, spark_id: str) -> tuple[dict | None, int]:
    if not spark_id:
        return None, 0
    with spark_mod.SPARK_LOCK:
        store = spark_mod._read_json(spark_mod._sparks_path(data_dir), {"items": []})
        items = store.get("items") if isinstance(store.get("items"), list) else []
        for it in items:
            if isinstance(it, dict) and str(it.get("id") or "") == spark_id:
                return dict(it), len(items)
        return None, len(items)


def ingest_link(
    spark_mod,
    data_dir: Path,
    published_dir: Path,
    url: str,
    note: str = "",
    tag: str = "",
    spark_id: str = "",
    force: bool = False,
) -> dict:
    clean_url, extra_note = extract_url_and_note(url, url, note)
    if not clean_url:
        clean_url = url.strip()[:600]
        extra_note = (note or "").strip()[:300]
    existing, total_now = _find_spark_by_id(spark_mod, data_dir, spark_id)
    if existing is None:
        existing, total_now = spark_mod.find_duplicate_spark(data_dir, "", clean_url)
    if existing is not None and not force and not _is_unparsed_link_item(existing):
        return {
            "ok": True, "duplicate": True, "item": existing, "total": total_now,
            "digested": bool(existing.get("digested")), "queued_heavy": bool(existing.get("queued_heavy")),
            "message": f"这条链接已在灵感盒队列里了（共 {total_now} 条），未重复投喂",
        }
    if existing is not None and existing.get("url"):
        # Preserve original URL string so fresh_radar _sig_id stays stable across re-parse upgrades.
        clean_url = str(existing.get("url") or clean_url).strip()[:600]
    elif existing is not None:
        orig_u, _ = extract_url_and_note(str(existing.get("text") or ""))
        if orig_u:
            clean_url = orig_u

    norm_u = spark_mod._normalize_url_key(clean_url) or clean_url.rstrip("/")
    ck = "ing:" + hashlib.sha1(norm_u.encode("utf-8")).hexdigest()[:18]
    cached_ing = None if force else spark_mod._cache_get(data_dir, ck)
    now_iso = dt.datetime.now(TZ_CST).isoformat(timespec="seconds")
    host = urlparse(clean_url).netloc

    has_existing_clip = bool(
        existing
        and existing.get("clip_file")
        and (data_dir / str(existing.get("clip_file"))).is_file()
    )
    fetch_err = ""
    if cached_ing and cached_ing.get("title") and has_existing_clip:
        title = str(cached_ing.get("title") or host)
        one_liner = str(cached_ing.get("one_liner") or "")
        takeaways = list(cached_ing.get("takeaways") or [])[:3]
        is_heavy = bool(cached_ing.get("is_heavy", False))
        synthesized = bool(cached_ing.get("synthesized", False))
        body = ""
    else:
        title, body, is_heavy, fetch_err = _fetch_public_text(clean_url)
        if fetch_err in ("invalid_url", "only_http_https", "blocked_host", "private_ip_blocked", "bad_ip"):
            return {"ok": False, "error": "只支持公开网页或论文链接（不允许内网地址）"}
        if cached_ing and cached_ing.get("one_liner") and not is_heavy and not fetch_err:
            title = str(cached_ing.get("title") or title or host)
            one_liner = str(cached_ing.get("one_liner") or "")
            takeaways = list(cached_ing.get("takeaways") or [])[:3]
            synthesized = bool(cached_ing.get("synthesized", True))
        else:
            takeaways = []
            one_liner = ""
            synthesized = False
            if not is_heavy and not fetch_err and len(body) >= 60:
                prompt = (
                    "你是帮朋友快速看懂长文章的好搭档。请用简体中文大白话提炼下面这篇网页内容，严禁黑话和 emoji，严格输出 JSON：\n"
                    '{"title":"好懂的中文标题（<=24字）","one_liner":"一句话讲清它最值钱的结论（<=55字）","takeaways":["要点1（<=45字）","要点2（<=45字）","要点3（<=45字）"]}\n\n'
                    f"原网页标题：{title}\n补充想法：{extra_note[:120]}\n正文节选：\n{body[:3600]}"
                )
                raw, _ = spark_mod._call_raw_llm(prompt, max_tokens=480, temperature=0.3, timeout=12.0)
                parsed = spark_mod._parse_json_obj(raw)
                if parsed and parsed.get("one_liner"):
                    title = spark_mod._clean_line(parsed.get("title") or title, 60)
                    one_liner = spark_mod._clean_line(parsed.get("one_liner") or "", 110)
                    if isinstance(parsed.get("takeaways"), list):
                        takeaways = [spark_mod._clean_line(x, 85) for x in parsed["takeaways"][:3] if str(x or "").strip()]
                    synthesized = True
                    spark_mod._cache_set(data_dir, ck, {
                        "title": title, "one_liner": one_liner, "takeaways": takeaways,
                        "is_heavy": False, "synthesized": True,
                    })

    clean_title = spark_mod._clean_line(title or host, 64)
    preserve_tag = tag or (str(existing.get("tag") or "") if (existing and existing.get("tag") == "手机快捷投喂") else "")
    ingest_error = ""
    if is_heavy:
        summary_text = f"【待深度拆解】{clean_title}（{host}）" + (f" · {extra_note[:100]}" if extra_note else " · 已收进待拆清单，稍后可深度整理")
        final_tag = preserve_tag or "待拆长料"
        ingest_status = "ready"
        parsed_ok = True
    elif one_liner:
        pts = " / ".join(takeaways[:2])
        summary_text = f"【{clean_title}】{one_liner}" + (f"（要点：{pts}）" if pts else "")
        final_tag = preserve_tag or "外链消化"
        ingest_status = "ready"
        parsed_ok = True
    elif not fetch_err and len(body) >= 40:
        snippet = spark_mod._clean_line(body[:140], 140)
        summary_text = f"【{clean_title}】{snippet}"
        final_tag = preserve_tag or "外链消化"
        ingest_status = "ready"
        parsed_ok = True
    else:
        ingest_error = link_parser.friendly_fetch_error(fetch_err)
        url_path = (urlparse(clean_url).path or "").rstrip("/")
        if clean_title.lower() == host.lower() and url_path and url_path != "/":
            clean_title = spark_mod._clean_line(f"{host}{url_path}", 64)
        fallback_note = f"{extra_note} · {ingest_error}" if extra_note else ingest_error
        summary_text = f"【{clean_title or host}】{fallback_note}"
        final_tag = preserve_tag or "外链收藏"
        ingest_status = "failed"
        parsed_ok = False

    now_ts = int(time.time())
    clip_rel = ""
    clip_chars = 0
    if existing is not None:
        target_id = str(existing.get("id") or "")
        if not is_heavy and not fetch_err and len(body) >= 20:
            clip_rel, clip_chars = link_parser.save_clipping(
                data_dir, target_id, clean_title, clean_url, body,
                created_at=str(existing.get("created_at") or now_iso), clipped_at=now_iso,
            )
        was_raw = _is_raw_url_text(str(existing.get("text") or ""))
        new_echoes = spark_mod.compute_echoes(data_dir, published_dir, summary_text, exclude_id=target_id) if parsed_ok else (existing.get("echoes") or [])
        with spark_mod.SPARK_LOCK:
            store = spark_mod._read_json(spark_mod._sparks_path(data_dir), {"items": []})
            items = store.get("items") if isinstance(store.get("items"), list) else []
            item = None
            for x in items:
                if str(x.get("id") or "") == target_id:
                    x["text"] = spark_mod._clean_line(summary_text, 600)
                    x["tag"] = spark_mod._clean_line(final_tag, 20)
                    x["url"] = clean_url
                    x["title"] = clean_title
                    x["takeaways"] = takeaways
                    x["queued_heavy"] = is_heavy
                    x["digested"] = parsed_ok
                    x["ingest_status"] = ingest_status
                    x["ingest_error"] = ingest_error
                    x["ingest_attempted_at"] = now_ts
                    if clip_rel:
                        x["clip_file"] = clip_rel
                        x["clip_chars"] = clip_chars
                    x.pop("ingest_started_at", None)
                    if parsed_ok:
                        x["echoes"] = new_echoes
                        if was_raw:
                            x.pop("new_clues", None)
                            x.pop("blueprint", None)
                    item = dict(x)
                    break
            spark_mod._write_json(spark_mod._sparks_path(data_dir), {"updated_at": now_iso, "items": items})
            total_saved = len(items)
        if item is None:
            saved = spark_mod.add_spark(data_dir, published_dir, summary_text, tag=final_tag, url=clean_url)
            item = saved["item"]
            total_saved = saved["total"]
    else:
        saved = spark_mod.add_spark(data_dir, published_dir, summary_text, tag=final_tag, url=clean_url)
        item = saved["item"]
        total_saved = saved["total"]
        if not is_heavy and not fetch_err and len(body) >= 20:
            clip_rel, clip_chars = link_parser.save_clipping(
                data_dir, str(item["id"]), clean_title, clean_url, body,
                created_at=str(item.get("created_at") or now_iso), clipped_at=now_iso,
            )
        with spark_mod.SPARK_LOCK:
            store = spark_mod._read_json(spark_mod._sparks_path(data_dir), {"items": []})
            for x in store.get("items") or []:
                if x.get("id") == item["id"]:
                    x["url"] = clean_url
                    x["title"] = clean_title
                    x["takeaways"] = takeaways
                    x["queued_heavy"] = is_heavy
                    x["digested"] = parsed_ok
                    x["ingest_status"] = ingest_status
                    x["ingest_error"] = ingest_error
                    x["ingest_attempted_at"] = now_ts
                    if clip_rel:
                        x["clip_file"] = clip_rel
                        x["clip_chars"] = clip_chars
                    x.pop("ingest_started_at", None)
                    item = dict(x)
                    break
            spark_mod._write_json(spark_mod._sparks_path(data_dir), store)

    with INGEST_LOCK:
        qstore = spark_mod._read_json(_queue_path(data_dir), {"items": []})
        qitems = [q for q in (qstore.get("items") if isinstance(qstore.get("items"), list) else []) if q.get("id") != item["id"]]
        qitems.insert(0, {
            "id": item["id"], "url": clean_url, "title": clean_title, "note": extra_note[:200],
            "heavy": is_heavy, "digested": parsed_ok, "status": ingest_status,
            "clip_file": item.get("clip_file") or "", "clip_chars": int(item.get("clip_chars") or 0),
            "created_at": now_iso,
        })
        spark_mod._write_json(_queue_path(data_dir), {"updated_at": now_iso, "items": qitems[:MAX_QUEUE]})

    vip_dst = "灵感盒 VIP 队列" if preserve_tag == "手机快捷投喂" else "灵感盒"
    msg = (
        f"已消化《{clean_title[:24]}》并投入{vip_dst}（共 {total_saved} 条）"
        if parsed_ok and not is_heavy
        else (
            f"长料《{clean_title[:20]}》已投入{vip_dst}（共 {total_saved} 条）"
            if is_heavy
            else f"已投入{vip_dst}（共 {total_saved} 条），{ingest_error}"
        )
    )
    return {
        "ok": True, "duplicate": False, "item": item, "total": total_saved,
        "digested": parsed_ok, "synthesized": synthesized, "queued_heavy": is_heavy,
        "ingest_status": ingest_status, "ingest_error": ingest_error,
        "upgraded": existing is not None, "message": msg,
    }


def ingest_link_quick(
    spark_mod,
    data_dir: Path,
    published_dir: Path,
    url: str,
    note: str = "",
    tag: str = "手机快捷投喂",
    sync_wait: float = 8.0,
) -> dict:
    """Save immediately, parse in bounded worker thread, wait up to sync_wait so iOS Shortcuts stay snappy and never hang."""
    clean_url, extra_note = extract_url_and_note(url, url, note)
    if not clean_url:
        return {"ok": False, "error": "empty_url", "message": "未检测到有效链接"}
    ok, err = _is_safe_public_url(clean_url)
    if not ok and err in ("invalid_url", "only_http_https", "blocked_host", "private_ip_blocked", "bad_ip"):
        return {"ok": False, "error": "只支持公开网页或论文链接（不允许内网地址）"}

    existing, total_now = spark_mod.find_duplicate_spark(data_dir, "", clean_url)
    if existing is not None and not _is_unparsed_link_item(existing):
        return {
            "ok": True, "duplicate": True, "item": existing, "total": total_now,
            "digested": bool(existing.get("digested")), "queued_heavy": bool(existing.get("queued_heavy")),
            "message": f"这条已在灵感盒队列里了（共 {total_now} 条），未重复投喂",
        }
    if existing is not None and existing.get("ingest_status") == "parsing":
        started = int(existing.get("ingest_started_at") or 0)
        if started and (int(time.time()) - started) < _STALE_PARSING_SEC:
            return {
                "ok": True, "duplicate": True, "parsing": True, "item": existing, "total": total_now,
                "message": f"这条链接正在后台解析中（共 {total_now} 条），未重复投喂",
            }

    host = urlparse(clean_url).netloc or "网页"
    now_ts = int(time.time())
    if existing is None:
        placeholder_txt = f"【{host}】正在解析正文..." + (f" · {extra_note[:80]}" if extra_note else "") + f"\n{clean_url}"
        saved = spark_mod.add_spark(data_dir, published_dir, placeholder_txt, tag=tag, url=clean_url, skip_echoes=True)
        sid = str(saved["item"]["id"])
        total_now = saved["total"]
    else:
        sid = str(existing.get("id") or "")

    with spark_mod.SPARK_LOCK:
        store = spark_mod._read_json(spark_mod._sparks_path(data_dir), {"items": []})
        items = store.get("items") if isinstance(store.get("items"), list) else []
        placeholder_item = None
        for x in items:
            if str(x.get("id") or "") == sid:
                x["url"] = str(x.get("url") or clean_url)
                x["ingest_status"] = "parsing"
                x["ingest_started_at"] = now_ts
                x["ingest_error"] = ""
                placeholder_item = dict(x)
                break
        spark_mod._write_json(spark_mod._sparks_path(data_dir), store)

    done = threading.Event()
    result_box: dict[str, dict] = {}

    def _worker() -> None:
        try:
            res = ingest_link(
                spark_mod, data_dir, published_dir, clean_url,
                note=extra_note, tag=tag, spark_id=sid, force=True,
            )
            err_txt = str(res.get("ingest_error") or "")
            if (
                sync_wait <= 0
                and res.get("ingest_status") == "failed"
                and not any(k in err_txt for k in ("验证", "已删除", "不可访问", "域名解析失败"))
            ):
                time.sleep(3.5)
                if any(str(x.get("id") or "") == sid for x in spark_mod.read_sparks(data_dir)):
                    res = ingest_link(
                        spark_mod, data_dir, published_dir, clean_url,
                        note=extra_note, tag=tag, spark_id=sid, force=True,
                    )
            result_box["res"] = res
        except Exception:
            if data_dir.is_dir():
                try:
                    with spark_mod.SPARK_LOCK:
                        st_cur = spark_mod._read_json(spark_mod._sparks_path(data_dir), {"items": []})
                        for x in st_cur.get("items") or []:
                            if str(x.get("id") or "") == sid and x.get("ingest_status") == "parsing":
                                x["ingest_status"] = "failed"
                                x["ingest_error"] = "解析中断，点重新解析重试"
                                x.pop("ingest_started_at", None)
                                break
                        spark_mod._write_json(spark_mod._sparks_path(data_dir), st_cur)
                except Exception:
                    pass
        finally:
            done.set()

    threading.Thread(target=_worker, daemon=True).start()
    if sync_wait > 0 and done.wait(timeout=sync_wait) and "res" in result_box:
        return result_box["res"]
    return {
        "ok": True, "duplicate": False, "parsing": True, "digested": False, "queued_heavy": False,
        "item": placeholder_item or existing, "total": total_now,
        "message": f"已存下链接并投入 VIP 队列（共 {total_now} 条），正在后台解析全文",
    }


def get_spark_pools(spark_mod, idx: dict) -> dict:
    """Precompute noise-filtered parent doc index pools once per RAG index version (200x faster collide/daily)."""
    global _SPARK_POOLS_CACHE
    docs = idx.get("docs") or []
    sig = (idx.get("sig") or (), len(docs), id(docs))
    cached = _SPARK_POOLS_CACHE
    if cached and cached[0] == sig:
        return cached[1]
    noise_set: set[int] = set()
    top_folders: list[str] = []
    parent_idxs: list[int] = []
    box_note_idxs: list[int] = []
    crossmedia_idxs: list[int] = []
    valid_idxs: list[int] = []
    cand_35_idxs: list[int] = []
    cand_30_idxs: list[int] = []
    for i, d in enumerate(docs):
        top_folders.append(spark_mod._top_folder(d))
        if spark_mod._is_noise_doc(d):
            noise_set.add(i)
            continue
        if d.get("parent_id"):
            continue
        parent_idxs.append(i)
        slen = len(d.get("summary") or "")
        if slen >= 30:
            cand_30_idxs.append(i)
        if slen >= 35:
            cand_35_idxs.append(i)
            if d.get("media_type") in ("pdf", "image", "pptx", "video"):
                crossmedia_idxs.append(i)
        if slen >= 40:
            valid_idxs.append(i)
            if str(d.get("group") or "").startswith("box") and spark_mod.d_is_note(d):
                box_note_idxs.append(i)
    pools = {
        "noise_set": noise_set, "top_folders": top_folders, "parent_idxs": parent_idxs,
        "box_note_idxs": box_note_idxs, "crossmedia_idxs": crossmedia_idxs,
        "valid_idxs": valid_idxs, "cand_35_idxs": cand_35_idxs, "cand_30_idxs": cand_30_idxs,
    }
    _SPARK_POOLS_CACHE = (sig, pools)
    return pools


def build_daily_deck_cached(spark_mod, data_dir: Path, published_dir: Path, manifest: dict, feedback_items: dict, refresh: int = 0) -> tuple[dict, str]:
    import random as _rand
    today_str = dt.datetime.now(TZ_CST).strftime("%Y-%m-%d")
    idx = rag_routes._get_index(data_dir, published_dir)
    _, islands, sm_sig = spark_mod._load_starmap_bundle(data_dir, published_dir)
    sp_p = spark_mod._sparks_path(data_dir)
    sp_sig = (sp_p.stat().st_mtime_ns, sp_p.stat().st_size) if sp_p.is_file() else (0, 0)
    man_meta = manifest.get("meta") if isinstance(manifest.get("meta"), dict) else {}
    man_sig = (str(man_meta.get("updated_at") or ""), len(manifest.get("items") or ()))
    fb_sig = hashlib.sha1(json.dumps(feedback_items or {}, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    ck = (str(data_dir), today_str, refresh, idx.get("sig") if idx else (), man_sig, sm_sig, sp_sig, fb_sig)
    hit = _DAILY_DECK_CACHE.get(ck)
    if hit is not None:
        return hit

    day_seed = int(hashlib.sha1(f"{today_str}:{refresh}".encode("utf-8")).hexdigest()[:8], 16)
    items = sorted(manifest.get("items") or [], key=lambda x: int(x.get("run_number") or 0), reverse=True)
    latest = spark_mod._manifest_card(items[0]) if items else None
    collision = spark_mod.pick_collision(data_dir, published_dir, manifest, feedback_items, mode="serendipity", seed=day_seed)

    island_card = None
    if islands:
        rng = _rand.Random(day_seed ^ 0x5A5A)
        pick = rng.choice(islands[: min(24, len(islands))])
        raw_t = str(pick.get("title") or "")
        clean_t = (_hygiene.clean_human_title(raw_t, str(pick.get("path") or "")) if _hygiene else raw_t) or raw_t
        raw_nt = str(pick.get("nearest_title") or "")
        clean_nt = (_hygiene.clean_human_title(raw_nt) if (_hygiene and raw_nt and not _hygiene.is_backend_noise(raw_nt)[0]) else "") if raw_nt else ""
        raw_snip = str(pick.get("summary") or pick.get("excerpt") or "")
        clean_snip = _hygiene.clean_human_excerpt(raw_snip, title=clean_t, max_len=150) if (_hygiene and raw_snip) else raw_snip
        island_card = {
            "id": str(pick.get("id") or f"island-{day_seed}"),
            "title": clean_t[:90],
            "folder": str(pick.get("top_folder") or pick.get("folder") or "老笔记")[:40],
            "density": round(float(pick.get("density") or 0.0), 2),
            "nearest_title": clean_nt[:80],
            "snippet": (clean_snip or f"压箱底很久的老笔记，拿来和《{clean_nt or '最近新看的内容'}》凑一块聊聊。")[:150],
        }

    payload = {
        "ok": True, "date": today_str, "refresh": refresh, "latest": latest,
        "collision": collision if collision.get("ok") else None, "island": island_card,
        "inbox_count": len(spark_mod.read_sparks(data_dir)),
        "llm_enabled": rag_routes._llm_config() is not None,
    }
    etag = f'W/"daily-{hashlib.sha1(repr(ck).encode("utf-8")).hexdigest()[:14]}"'
    if len(_DAILY_DECK_CACHE) > 24:
        _DAILY_DECK_CACHE.clear()
    _DAILY_DECK_CACHE[ck] = (payload, etag)
    return payload, etag


def build_capsules(manifest: dict, feedback_items: dict, is_guest: bool = False) -> dict:
    items = manifest.get("items") or []
    fb_map = feedback_items or {}
    buckets: dict[str, list[dict]] = {k: [] for k, _, _ in SCENARIO_SPECS}
    for it in items:
        rn = int(it.get("run_number") or 0)
        rating = str((fb_map.get(str(rn)) or {}).get("rating") or "")
        if rating == "dismiss":
            continue
        v = it.get("visual") or {}
        pillar = str(v.get("pillar") or "ai")
        if pillar not in buckets:
            pillar = "ai"
        buckets[pillar].append({**it, "_rating": rating})

    capsules = []
    for key, title, sub in SCENARIO_SPECS:
        rows = buckets.get(key) or []
        rows.sort(key=lambda x: (0 if x["_rating"] in ("deep", "spark") else 1, -int(x.get("run_number") or 0)))
        cheat_sheet = []
        checklist: list[str] = []
        clips: list[dict] = []
        for it in rows:
            v = it.get("visual") or {}
            rn = int(it.get("run_number") or 0)
            short_t = str(v.get("short_title") or it.get("topic") or "")
            short_t = ((_hygiene.clean_human_title(short_t) if _hygiene else short_t) or short_t)[:44]
            one = str(v.get("for_you_one") or it.get("summary") or "")
            one = (_hygiene.clean_human_excerpt(one, title=short_t, max_len=88) if _hygiene else one)[:88]
            if len(cheat_sheet) < 5:
                cheat_sheet.append({"run_number": rn, "title": short_t, "takeaway": one, "rating": "" if is_guest else it["_rating"]})
            for act in (v.get("for_you") or [])[:2]:
                clean_a = (_hygiene.strip_emoji_and_latex(str(act or "")) if _hygiene else str(act or "")).strip()
                if clean_a and clean_a not in checklist and len(checklist) < 5:
                    checklist.append(clean_a[:72])
            for cl in (it.get("audio_clips") or [])[:1]:
                if isinstance(cl, dict) and cl.get("file") and len(clips) < 3:
                    cl_t = str(cl.get("title") or short_t)
                    cl_q = str(cl.get("quote") or "")
                    clips.append({
                        "run_number": rn,
                        "file": cl["file"],
                        "title": ((_hygiene.strip_emoji_and_latex(cl_t) if _hygiene else cl_t).strip())[:48],
                        "quote": ((_hygiene.strip_emoji_and_latex(cl_q) if _hygiene else cl_q).strip())[:90],
                        "duration_sec": int(cl.get("duration_sec") or 30),
                    })
        capsules.append({
            "id": key,
            "title": title,
            "subtitle": sub,
            "count": len(rows),
            "cheat_sheet": cheat_sheet,
            "checklist": checklist,
            "clips": clips,
        })
    return {"ok": True, "capsules": capsules}


def handle_get(spark_mod, handler, path: str, data_dir: Path, load_manifest_fn, read_feedback_fn, sync_token: str = "", qs: dict | None = None) -> bool:
    if path == "/api/sync/ingest":
        auth = handler.headers.get("Authorization", "")
        if not sync_token or not auth.startswith("Bearer ") or not hmac.compare_digest(auth[7:].strip(), sync_token):
            handler.send_json(401, {"error": "unauthorized"})
            return True
        store = spark_mod._read_json(_queue_path(data_dir), {"items": []})
        handler.send_json(200, {"ok": True, "items": store.get("items") or []})
        return True

    if path == "/api/spark/clip":
        auth = handler.headers.get("Authorization", "")
        bearer_ok = bool(sync_token and auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip(), sync_token))
        role = "owner" if bearer_ok else handler.auth_role()
        if role is None:
            handler.send_json(401, {"error": "auth_required"})
            return True
        if role != "owner":
            handler.send_json(403, {"error": "owner_only"})
            return True
        sid = str(((qs or {}).get("id") or [""])[0] or "").strip()
        clip = link_parser.read_clipping(data_dir, sid)
        if not clip:
            handler.send_json(404, {"ok": False, "error": "clip_not_found"})
            return True
        handler.send_json(200, {"ok": True, **clip})
        return True

    if path != "/api/spark/capsules":
        return False
    role = handler.auth_role()
    if role is None:
        handler.send_json(401, {"error": "auth_required"})
        return True
    manifest = load_manifest_fn()
    fb_items = (read_feedback_fn() or {}).get("items", {})
    is_guest = role == "guest"
    man_meta = manifest.get("meta") if isinstance(manifest.get("meta"), dict) else {}
    fb_h = hashlib.sha1(json.dumps(fb_items, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    ck = (str(data_dir), is_guest, str(man_meta.get("updated_at") or ""), len(manifest.get("items") or ()), fb_h)
    hit = _CAPSULES_CACHE.get(ck)
    if hit is None:
        payload = build_capsules(manifest, fb_items, is_guest=is_guest)
        etag = f'W/"caps-{hashlib.sha1(repr(ck).encode("utf-8")).hexdigest()[:14]}"'
        if len(_CAPSULES_CACHE) > 8:
            _CAPSULES_CACHE.clear()
        _CAPSULES_CACHE[ck] = (payload, etag)
    else:
        payload, etag = hit
    handler.send_json(200, payload, cache_control="private, no-cache", etag=etag)
    return True


def prewarm_challenges(
    spark_mod,
    data_dir: Path,
    published_dir: Path,
    load_manifest_fn,
    runs: list[int] | None = None,
    limit: int = 2,
    angles: list[str] | tuple[str, ...] | None = None,
    sync: bool = False,
) -> dict:
    """Prewarm detail challenge AI cache (both guest & owner) for newest or specified runs."""
    manifest = load_manifest_fn() or {}
    avail = sorted(
        {int(it.get("run_number") or 0) for it in (manifest.get("items") or []) if isinstance(it, dict) and int(it.get("run_number") or 0) > 0},
        reverse=True,
    )
    avail_set = set(avail)
    target_runs: list[int] = []
    if runs:
        for r in runs:
            try:
                rn = int(r)
            except (TypeError, ValueError):
                continue
            if rn in avail_set and rn not in target_runs:
                target_runs.append(rn)
            if len(target_runs) >= 8:
                break
    else:
        lim = max(1, min(8, int(limit or 2)))
        target_runs = avail[:lim]

    target_angles = tuple(a for a in (angles or _CHALLENGE_ANGLES) if a in _CHALLENGE_ANGLES) or _CHALLENGE_ANGLES
    dismissed = rag_routes._guest_dismissed_runs(data_dir)
    key_dir = str(data_dir.resolve())

    already_cached = 0
    in_flight = 0
    claimed: list[tuple[int, str, bool]] = []
    with _PREWARM_LOCK:
        for rn in target_runs:
            for angle in target_angles:
                for is_guest in (True, False):
                    if is_guest and rn in dismissed:
                        continue
                    ck = f"{'chg_pub' if is_guest else 'chg'}:{rn}:{angle}"
                    hit = spark_mod._cache_get(data_dir, ck)
                    if hit and isinstance(hit.get("points"), list):
                        already_cached += 1
                        continue
                    tkey = (key_dir, rn, angle, is_guest)
                    if tkey in _PREWARM_ACTIVE:
                        in_flight += 1
                        continue
                    _PREWARM_ACTIVE.add(tkey)
                    claimed.append((rn, angle, is_guest))

    def _run_tasks(tasks: list[tuple[int, str, bool]]) -> dict[str, int]:
        stats = {"cached": already_cached, "generated": 0, "fallback": 0, "failed": 0}
        llm_ready = rag_routes._llm_config() is not None
        for rn, angle, is_guest in tasks:
            tkey = (key_dir, rn, angle, is_guest)
            try:
                res = spark_mod._ignite_challenge(
                    data_dir, published_dir, manifest, rn, angle,
                    force=False, is_guest=is_guest, dismissed_runs=dismissed if is_guest else None,
                )
                if res.get("ok") and not res.get("cached") and not res.get("synthesized") and llm_ready:
                    time.sleep(1.5)
                    res = spark_mod._ignite_challenge(
                        data_dir, published_dir, manifest, rn, angle,
                        force=False, is_guest=is_guest, dismissed_runs=dismissed if is_guest else None,
                    )
                if not res.get("ok"):
                    stats["failed"] += 1
                elif res.get("cached"):
                    stats["cached"] += 1
                elif res.get("synthesized"):
                    stats["generated"] += 1
                else:
                    stats["fallback"] += 1
            except Exception:
                stats["failed"] += 1
            finally:
                with _PREWARM_LOCK:
                    _PREWARM_ACTIVE.discard(tkey)
        return stats

    if sync:
        stats = _run_tasks(claimed)
        return {
            "ok": True,
            "queued": False,
            "runs": target_runs,
            "angles": list(target_angles),
            "in_flight": in_flight,
            **stats,
        }

    if claimed:
        threading.Thread(target=_run_tasks, args=(claimed,), daemon=True).start()
    return {
        "ok": True,
        "queued": bool(claimed),
        "runs": target_runs,
        "angles": list(target_angles),
        "already_cached": already_cached,
        "pending": len(claimed),
        "in_flight": in_flight,
    }


def handle_post(spark_mod, handler, path: str, data_dir: Path, published_dir: Path, load_manifest_fn, sync_token: str = "") -> bool:
    if path == "/api/sync/prewarm":
        auth = handler.headers.get("Authorization", "")
        if not sync_token or not auth.startswith("Bearer ") or not hmac.compare_digest(auth[7:].strip(), sync_token):
            handler.send_json(401, {"error": "unauthorized"})
            return True
        body = handler.read_json_body(4096) or {}
        raw_runs = body.get("runs") if isinstance(body.get("runs"), list) else None
        raw_angles = body.get("angles") if isinstance(body.get("angles"), list) else None
        try:
            limit = int(body.get("limit") or 2)
        except (TypeError, ValueError):
            limit = 2
        sync_mode = bool(body.get("sync", False))
        res = prewarm_challenges(
            spark_mod, data_dir, published_dir, load_manifest_fn,
            runs=raw_runs, limit=limit, angles=raw_angles, sync=sync_mode,
        )
        handler.send_json(202 if (not sync_mode and res.get("queued")) else 200, res)
        return True

    if path not in ("/api/spark/blueprint", "/api/spark/grow", "/api/spark/ingest"):
        return False
    role = handler.auth_role()
    if role is None:
        handler.send_json(401, {"error": "auth_required"})
        return True
    is_guest = role == "guest"
    if is_guest and path != "/api/spark/blueprint":
        handler.send_json(403, {"error": "owner_only"})
        return True
    body = handler.read_json_body(16384)
    if not body:
        handler.send_json(400, {"error": "invalid_json"})
        return True

    if path == "/api/spark/blueprint":
        if is_guest and not rag_routes.check_guest_ai_rate(handler.client_ip()):
            handler.send_json(429, {"error": "点太快啦，休息几分钟再试"})
            return True
        text = str(body.get("text") or "").strip()
        if not text:
            handler.send_json(400, {"error": "empty_text"})
            return True
        raw_run = body.get("source_run")
        src_run = int(raw_run) if isinstance(raw_run, int) or (isinstance(raw_run, str) and raw_run.isdigit()) else None
        res = build_blueprint(
            spark_mod, data_dir, published_dir, text,
            tag=str(body.get("tag") or ""), source_run=src_run,
            spark_id="" if is_guest else str(body.get("spark_id") or "").strip(),
            force=False if is_guest else bool(body.get("force", False)),
            is_guest=is_guest,
        )
        handler.send_json(200, res)
        return True

    if path == "/api/spark/grow":
        sid = str(body.get("id") or "").strip()
        handler.send_json(200, grow_spark_clues(spark_mod, data_dir, published_dir, load_manifest_fn(), spark_id=sid))
        return True

    if path == "/api/spark/ingest":
        url = str(body.get("url") or "").strip()
        if not url:
            handler.send_json(400, {"error": "empty_url"})
            return True
        res = ingest_link(
            spark_mod, data_dir, published_dir, url,
            note=str(body.get("note") or "").strip(),
            tag=str(body.get("tag") or "").strip(),
            spark_id=str(body.get("spark_id") or "").strip(),
            force=bool(body.get("force", False)),
        )
        handler.send_json(200 if res.get("ok") else 400, res)
        return True

    return False
