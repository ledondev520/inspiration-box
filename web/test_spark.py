#!/usr/bin/env python3
"""Unit & integration tests for Spark Collider, Episode Challenger, Daily Deck, Spark Inbox, and Bundle."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bundle_routes  # noqa: E402
import server  # noqa: E402


def _req(base: str, path: str, method: str = "GET", body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    hdrs = {"Accept-Encoding": "identity", **(headers or {})}
    if data is not None:
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(f"{base}{path}", data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def run_tests() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="sbox-spark-test-"))
    pub = tmp / "published"
    pub.mkdir(parents=True, exist_ok=True)
    # Seed minimal manifest + vault RAG bundle + starmap islands
    manifest = {
        "meta": {"progress": 2, "max_runs": 36, "updated_at": "2026-11-29T15:00:00+08:00"},
        "items": [
            {
                "run_number": 24,
                "topic": "把初级活全外包给 AI，为什么老手会手生、新人长不成专家？",
                "slot": "A",
                "summary": "外包全部初级任务会导致技能阶梯断裂与高返工成本。",
                "visual": {"pillar": "ai", "short_title": "初级活全外包给 AI 的返工账", "for_you_one": "保留关键判断闭环", "for_you": ["给 AI 划定边界"]},
                "markdown": "# 第 24 期\n外包初级任务会导致团队评审失明，返工时间增加 38%。",
            },
            {
                "run_number": 25,
                "topic": "AI 一晚克隆整套软件，为什么老手反手低价买二手小软件翻新再卖？",
                "slot": "C",
                "summary": "买已有分发渠道和付费老客户的微型 SaaS 比冷启动省 80% 获客成本。",
                "visual": {"pillar": "money", "short_title": "微型收购翻新小软件的 3 笔账", "for_you_one": "收购存量流量而非从零写代码", "for_you": ["盯紧细分工具"]},
                "markdown": "# 第 25 期\n代码供给过剩后，真正稀缺的是存量分发渠道和老客信任。",
            },
        ],
    }
    (pub / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    bundle = {
        "updated_at": "2026-11-29T15:00:00+08:00",
        "model": "test-bge-m3",
        "docs": [
            {"id": "d1", "title": "R24 初级活全外包给 AI 的返工账", "folder": "00-每日惊喜盒", "group": "box", "media_type": "note", "summary": "当团队把初级代码与研究全外包给 AI 后，资深审稿人退化、新人缺乏刻意练习，返工成本上升 38%。"},
            {"id": "d2", "title": "R25 微型收购二手小软件翻新再卖", "folder": "00-每日惊喜盒", "group": "box", "media_type": "note", "summary": "AI 一晚克隆代码后，收购自带 SEO 和老客的微型买断软件比从零获客省下 80% 推广预算。"},
            {"id": "d3", "title": "OpenClaw橙皮书｜记忆系统架构", "folder": "00-Inbox", "group": "legacy", "media_type": "pdf", "summary": "最后更新：2026-04-19 公众号：测试源 分层记忆系统通过摘要压缩、关键词索引和向量回响，把沉睡旧笔记转化为随时可调用的长期工作记忆。"},
            {"id": "d4", "title": "马拉松后半程掉速与有氧底盘图解", "folder": "03-运动健康", "group": "legacy", "media_type": "image", "summary": "配速崩盘的根因不是冲刺太少，而是低心率有氧基础不足导致乳酸堆积和肌肉糖原提前耗尽。"},
            {"id": "noise1", "title": "Highest-Leverage Next Move for AI 每日早报", "folder": "99-LLM-KB 成品输出", "group": "legacy", "media_type": "note", "summary": "状态：待验证（价值尚未确认） 最后更新：2026-04-19 关联框架：Control Layer & Decision-Loop，本地买断软件与记忆系统。"},
            {"id": "noise2", "title": "2026-08-30-知识同步记录", "folder": "96-共享记忆", "group": "legacy", "media_type": "note", "summary": "每日知识同步检查，写入位置：96-共享记忆，记忆回响微型小软件。"},
            {"id": "noise3", "title": "小雷今晚又学会更懂你一点", "folder": "小雷日记", "group": "legacy", "media_type": "note", "summary": "温柔沙箱日记穿搭，本地买断软件与记忆系统。"},
            {"id": "noise4", "title": "System Prompt Extracted Prompts", "folder": "81-系统提示词", "group": "legacy", "media_type": "note", "summary": "Agent operating loop prompt config for 记忆回响微型小软件。"},
        ],
    }
    (pub / "vault_rag_bundle.json").write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    (pub / "starmap_result.json").write_text(json.dumps({
        "meta": {"total_notes": 4, "cluster_count": 2, "noise_count": 1},
        "islands": [
            {"id": "noise_isl_1", "title": "Highest-Leverage Next Move for AI 每日早报", "top_folder": "99-LLM-KB 成品输出", "density": 0.12},
            {"id": "noise_isl_2", "title": "2026-08-30-知识同步记录", "top_folder": "96-共享记忆", "density": 0.15},
            {"id": "d4", "title": "马拉松后半程掉速与有氧底盘图解", "top_folder": "03-运动健康", "density": 0.42, "nearest_title": "R24 初级活全外包给 AI 的返工账"},
        ],
    }, ensure_ascii=False), encoding="utf-8")

    # Configure isolated server instance
    orig_data, orig_pub, orig_pass, orig_share, orig_sync = server.DATA_DIR, server.PUBLISHED_DIR, server.PASSCODE, server.SHARE_TOKEN, server.SYNC_TOKEN
    server.DATA_DIR = tmp
    server.PUBLISHED_DIR = pub
    server.FEEDBACK_PATH = tmp / "feedback.json"
    server.EVENTS_PATH = tmp / "feedback_events.jsonl"
    server.PASSCODE = "owner-pass-test"
    server.SHARE_TOKEN = "guest-share-test"
    server.SYNC_TOKEN = "sync-tok-test"
    server._MANIFEST_CACHE = None
    server._BOX_RESP_CACHE.clear()
    os.environ.pop("GEMINI_API_KEY", None)
    os.environ.pop("BOX_GEMINI_API_KEY", None)
    os.environ.pop("GOOGLE_API_KEY", None)

    httpd = server.BoxHTTPServer(("127.0.0.1", 0), server.BoxHandler)
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        # 1. Bundle check: index.html splits core bundle.css/bundle.js + async/lazy bundle-extra.* (spark in extra!)
        raw_idx, _, _, _, _ = bundle_routes.render_bundled_index(server.WEB_DIR)
        idx_s = raw_idx.decode("utf-8")
        assert "bundle.css?v=" in idx_s and "bundle.js?v=" in idx_s, "Bundler failed to collapse core assets!"
        assert "bundle-extra.css?v=" in idx_s and "bundle-extra.js?v=" in idx_s, "Bundler failed to wire extra lazy assets!"
        assert "spark.css" not in idx_s and "spark.js" not in idx_s, "Unbundled spark assets leaked into index!"
        css_core, _, _ = bundle_routes.get_bundle(server.WEB_DIR, "css")
        js_core, _, _ = bundle_routes.get_bundle(server.WEB_DIR, "js")
        css_extra, _, _ = bundle_routes.get_bundle(server.WEB_DIR, "css-extra")
        js_extra, _, _ = bundle_routes.get_bundle(server.WEB_DIR, "js-extra")
        assert b"/* === spark.css === */" not in css_core and b"/* === spark.js === */" not in js_core
        assert b"/* === spark.css === */" in css_extra and b"/* === spark.js === */" in js_extra

        # 2. Unauthenticated 401 checks on EVERY spark endpoint
        for method, ep, body in [
            ("GET", "/api/spark/daily", None),
            ("GET", "/api/spark/collide", None),
            ("GET", "/api/spark/inbox", None),
            ("GET", "/api/spark/capsules", None),
            ("GET", "/api/sync/sparks", None),
            ("GET", "/api/sync/ingest", None),
            ("POST", "/api/spark/inbox", {"text": "hello"}),
            ("POST", "/api/spark/inbox/delete", {"id": "sp-1"}),
            ("POST", "/api/spark/ignite", {"kind": "challenge", "run_number": 24}),
            ("POST", "/api/spark/blueprint", {"text": "test idea"}),
            ("POST", "/api/spark/grow", {"id": "sp-1"}),
            ("POST", "/api/spark/ingest", {"url": "https://example.com"}),
        ]:
            code, _, _ = _req(base, ep, method=method, body=body)
            assert code == 401, f"Expected 401 for unauth {method} {ep}, got {code}"

        # 3. Guest isolation: 403 on private endpoints, 200 with zero-legacy-leak on the 4 public-box Spark endpoints
        code, _, hdrs = _req(base, "/api/login", method="POST", body={"share_token": "guest-share-test"})
        assert code == 200
        guest_cookie = hdrs.get("Set-Cookie", "").split(";")[0]
        gh = {"Cookie": guest_cookie}
        for method, ep, body in [
            ("GET", "/api/spark/daily", None),
            ("GET", "/api/spark/inbox", None),
            ("POST", "/api/spark/inbox", {"text": "test"}),
            ("POST", "/api/spark/inbox/delete", {"id": "sp-1"}),
            ("POST", "/api/spark/grow", {"id": "sp-1"}),
            ("POST", "/api/spark/ingest", {"url": "https://example.com"}),
        ]:
            code, _, _ = _req(base, ep, method=method, body=body, headers=gh)
            assert code == 403, f"Expected 403 for guest {method} {ep}, got {code}"

        # Guest capsules (200, no rating leak)
        code, raw, _ = _req(base, "/api/spark/capsules", headers=gh)
        assert code == 200
        gcaps = json.loads(raw)
        assert gcaps["ok"] and len(gcaps["capsules"]) == 4
        for cap in gcaps["capsules"]:
            for ep_it in cap["cheat_sheet"]:
                assert ep_it.get("rating", "") == ""

        # Guest collide (200, strictly box_public, zero legacy notes even if mode=island!)
        code, raw, _ = _req(base, "/api/spark/collide?mode=island&seed=42", headers=gh)
        assert code == 200
        gcol = json.loads(raw)
        assert gcol["ok"] and gcol["mode"] == "box_public"
        assert gcol["card_a"]["group"] == "box" and gcol["card_b"]["group"] == "box"
        assert gcol["card_a"]["run_number"] != gcol["card_b"]["run_number"]
        assert "OpenClaw" not in raw.decode("utf-8") and "马拉松" not in raw.decode("utf-8")

        # Guest ignite collide: rejects forged non-Box cards (400), accepts real Box pair (200)
        code, _, _ = _req(base, "/api/spark/ignite", method="POST", body={"kind": "collide", "card_a": {"title": "Prompt injection"}, "card_b": {"title": "Hack"}}, headers=gh)
        assert code == 400, f"Expected 400 for guest forged collide cards, got {code}"
        code, raw, _ = _req(base, "/api/spark/ignite", method="POST", body={"kind": "collide", "card_a": gcol["card_a"], "card_b": gcol["card_b"]}, headers=gh)
        assert code == 200 and json.loads(raw)["ok"] and json.loads(raw).get("model", "") == ""

        # Guest ignite challenge: zero legacy echoes
        code, raw, _ = _req(base, "/api/spark/ignite", method="POST", body={"kind": "challenge", "run_number": 25, "angle": "devil"}, headers=gh)
        assert code == 200
        gchg = json.loads(raw)
        assert gchg["ok"] and gchg["echoes"] == [] and gchg.get("model", "") == ""

        # Guest blueprint: strictly box_public refs (zero legacy "OpenClaw"/"马拉松") and NEVER writes sparks.json
        code, raw, _ = _req(base, "/api/spark/blueprint", method="POST", body={"text": "分层记忆系统与马拉松有氧底盘微型小软件", "spark_id": "forged-id"}, headers=gh)
        assert code == 200
        gbp = json.loads(raw)
        assert gbp["ok"] and gbp["title"] and gbp.get("model", "") == ""
        refs_txt = json.dumps(gbp.get("refs") or [], ensure_ascii=False)
        assert "OpenClaw" not in refs_txt and "马拉松" not in refs_txt, f"Legacy note leaked into guest blueprint refs: {refs_txt}"
        assert all(r.get("folder", "") == "" for r in (gbp.get("refs") or []))
        assert not (tmp / "sparks.json").exists(), "Guest blueprint must never touch sparks.json!"

        # Guest per-IP AI rate limit triggers 429 cleanly
        import rag_routes as _rr
        _rr._GUEST_RL_HITS.clear()
        orig_rl_max = _rr._GUEST_RL_MAX
        _rr._GUEST_RL_MAX = 2
        try:
            assert _req(base, "/api/spark/blueprint", method="POST", body={"text": "rate limit test 1"}, headers=gh)[0] == 200
            assert _req(base, "/api/spark/blueprint", method="POST", body={"text": "rate limit test 2"}, headers=gh)[0] == 200
            assert _req(base, "/api/spark/blueprint", method="POST", body={"text": "rate limit test 3"}, headers=gh)[0] == 429
        finally:
            _rr._GUEST_RL_MAX = orig_rl_max
            _rr._GUEST_RL_HITS.clear()

        # 4. Owner login & full Spark workflow
        code, _, hdrs = _req(base, "/api/login", method="POST", body={"passcode": "owner-pass-test"})
        assert code == 200
        owner_cookie = hdrs.get("Set-Cookie", "").split(";")[0]
        oh = {"Cookie": owner_cookie}

        # Daily deck
        code, raw, _ = _req(base, "/api/spark/daily", headers=oh)
        assert code == 200
        daily = json.loads(raw)
        assert daily["ok"] and daily["latest"]["run_number"] == 25
        assert daily["collision"]["card_a"] and daily["collision"]["card_b"]
        assert daily["island"]["title"].startswith("马拉松")

        # Collider (cross-folder guaranteed!)
        code, raw, _ = _req(base, "/api/spark/collide?mode=serendipity&run=24", headers=oh)
        assert code == 200
        col = json.loads(raw)
        assert col["ok"] and col["card_a"]["folder"] != col["card_b"]["folder"]

        # Ignite collision (deterministic offline fallback when no LLM key)
        code, raw, _ = _req(base, "/api/spark/ignite", method="POST", body={"kind": "collide", "card_a": col["card_a"], "card_b": col["card_b"]}, headers=oh)
        assert code == 200
        ig = json.loads(raw)
        assert ig["ok"] and len(ig["sparks"]) == 3

        # Ignite challenge
        code, raw, _ = _req(base, "/api/spark/ignite", method="POST", body={"kind": "challenge", "run_number": 25, "angle": "devil"}, headers=oh)
        assert code == 200
        chg = json.loads(raw)
        assert chg["ok"] and chg["run_number"] == 25 and len(chg["points"]) >= 1

        # Spark Inbox CRUD + instant vault echoes
        code, raw, _ = _req(base, "/api/spark/inbox", method="POST", body={"text": "做一个买断制的记忆回响微型小软件", "tag": "产品切口"}, headers=oh)
        assert code == 200
        saved = json.loads(raw)
        assert saved["ok"] and saved["total"] == 1 and len(saved["item"]["echoes"]) >= 1
        sid = saved["item"]["id"]

        # Blueprint 1-page action card (attached to spark)
        code, raw, _ = _req(base, "/api/spark/blueprint", method="POST", body={"text": "做一个买断制的记忆回响微型小软件", "spark_id": sid}, headers=oh)
        assert code == 200
        bp = json.loads(raw)
        assert bp["ok"] and bp["title"] and len(bp["mvp_two"]) == 2 and bp["build_prompt"]

        # Auto-grow clues
        code, raw, _ = _req(base, "/api/spark/grow", method="POST", body={"id": sid}, headers=oh)
        assert code == 200 and json.loads(raw)["ok"]

        # Link ingest SSRF guard blocks localhost & metadata IPs on both /ingest and /quick
        code, raw, _ = _req(base, "/api/spark/ingest", method="POST", body={"url": "http://127.0.0.1:8080/secret"}, headers=oh)
        assert code == 400 and not json.loads(raw)["ok"], f"SSRF not blocked: {code} {raw}"
        code, raw, _ = _req(base, "/api/spark/ingest", method="POST", body={"url": "http://169.254.169.254/latest/meta-data/"}, headers=oh)
        assert code == 400 and not json.loads(raw)["ok"], f"Metadata IP not blocked: {code} {raw}"
        code, raw, _ = _req(base, "/api/spark/quick", method="POST", body={"text": "http://127.0.0.1:8080/secret"}, headers={"Authorization": "Bearer sync-tok-test"})
        assert code == 400 and not json.loads(raw)["ok"], f"Quick SSRF not blocked: {code} {raw}"

        # Unit checks for link_parser: URL extraction, WeChat #js_content + verify gate, X Article & tweet JSON
        import link_parser as _lp
        import spark_expand as _se
        u_ex, n_ex = _lp.extract_url_and_note("必读好文 https://mp.weixin.qq.com/s/abc123，快看！")
        assert u_ex == "https://mp.weixin.qq.com/s/abc123" and "必读好文" in n_ex, (u_ex, n_ex)
        wx_html = (
            '<html><head><title></title><meta property="og:title" content="别再瞎扯AI赋能了">'
            '<meta name="author" content="zlbigger"></head><body>'
            '<div>在小说阅读器读本章 去阅读</div>'
            '<div class="rich_media_content" id="js_content"><p>基于58家企业客户访谈，拆解AI落地的真实阻力。</p>'
            '<div><p>第二段给出可执行判断清单。</p></div></div>'
            '<div id="after">尾部无关推荐</div></body></html>'
        )
        wt, wb, werr = _lp.extract_wechat_html(wx_html, "https://mp.weixin.qq.com/s/abc123")
        assert werr == "" and wt == "别再瞎扯AI赋能了" and "58家企业客户访谈" in wb and "小说阅读器" not in wb and "尾部无关推荐" not in wb, (wt, wb, werr)
        _, _, vg_err = _lp.extract_wechat_html("<html><body>当前环境异常，完成验证后即可继续访问</body></html>", "https://mp.weixin.qq.com/s/abc")
        assert vg_err == "wechat_verify_required", vg_err
        xt, xb = _lp.parse_fxtwitter_tweet({
            "tweet": {
                "author": {"name": "贝吉塔", "screen_name": "0xjackkk"},
                "text": "https://x.com/i/article/123",
                "article": {"title": "开源探针 Komari 教程", "content": {"blocks": [{"text": "第一段正文"}, {"text": "第二段部署步骤"}]}},
            }
        })
        assert xt == "开源探针 Komari 教程" and "第一段正文" in xb and "第二段部署步骤" in xb, (xt, xb)
        st, sb = _lp.parse_syndication_tweet({
            "__typename": "Tweet",
            "user": {"name": "Sundar Pichai", "screen_name": "sundarpichai"},
            "text": "Short preview",
            "note_tweet": {"note_tweet_results": {"result": {"text": "Long note tweet body confirming automated security signals."}}},
            "quoted_tweet": {"user": {"name": "Alice"}, "text": "Original report context"},
            "mediaDetails": [{"ext_alt_text": "架构对比图"}],
        })
        assert "Sundar Pichai" in st and "automated security signals" in sb and "引用 Alice" in sb and "架构对比图" in sb, (st, sb)
        st_art, sb_art = _lp.parse_syndication_tweet({
            "__typename": "Tweet",
            "user": {"name": "贝吉塔", "screen_name": "0xjackkk"},
            "text": "https://t.co/abc",
            "article": {"title": "Komari 面板实测", "preview_text": "开源轻量化 VPS 探针部署摘要。"},
        })
        assert st_art == "Komari 面板实测" and "开源轻量化 VPS 探针" in sb_art, (st_art, sb_art)
        assert _lp.parse_syndication_tweet({"__typename": "TweetTombstone"}) == ("", "")

        # /api/spark/quick auto-parses WeChat/X links, retains FULL text clippings (>4200 chars), upgrades legacy sparks, and recovers stale parsing
        orig_fetch = _se._fetch_public_text
        long_wx_body = "公众号/作者：zlbigger\n" + ("基于58家企业客户访谈，拆解企业AI落地价值与阻力，避免盲目买工具。" * 180) + "\n末尾核心暗号：K992817实测留存。"
        def _fake_fetch(url: str):
            if "mp.weixin.qq.com" in url:
                return "别再瞎扯AI赋能了", long_wx_body, False, ""
            if "x.com/" in url:
                return "开源探针 Komari 教程", "作者：贝吉塔 (@0xjackkk)\n多台VPS统一监控面板Komari的一键部署和告警配置。", False, ""
            return "example.com", "", False, "fetch_timeout"
        _se._fetch_public_text = _fake_fetch
        try:
            bh = {"Authorization": "Bearer sync-tok-test"}
            # 1) Quick-feed a WeChat link via Bearer token -> saves IMMEDIATELY (parsing=True), then background thread parses & saves full-text clipping >4200 chars
            t_q0 = time.monotonic()
            code, raw, _ = _req(base, "/api/spark/quick", method="POST", body={"text": "https://mp.weixin.qq.com/s/wxtest1"}, headers=bh)
            assert code == 200 and (time.monotonic() - t_q0) < 2.0, (code, raw)
            q1 = json.loads(raw)
            assert q1["ok"] and q1.get("parsing") is True and q1["item"]["url"] == "https://mp.weixin.qq.com/s/wxtest1", q1
            q1_id = q1["item"]["id"]
            q1_ready = None
            for _ in range(40):
                code, raw_i, _ = _req(base, "/api/spark/inbox", headers=oh)
                assert code == 200
                cand = next((x for x in json.loads(raw_i)["items"] if x["id"] == q1_id), None)
                if cand and cand.get("ingest_status") == "ready":
                    q1_ready = cand
                    break
                time.sleep(0.05)
            assert q1_ready is not None and "别再瞎扯AI赋能了" in q1_ready["text"], q1_ready
            assert q1_ready.get("clip_file") == f"clippings/{q1_id}.md" and int(q1_ready.get("clip_chars") or 0) > 5000, q1_ready

            # Full-text clipping endpoint auth wall (401 unauth, 403 guest, 404 traversal, 200 owner & Bearer with full tail!)
            assert _req(base, f"/api/spark/clip?id={q1_id}")[0] == 401
            assert _req(base, f"/api/spark/clip?id={q1_id}", headers=gh)[0] == 403
            assert _req(base, "/api/spark/clip?id=../../etc/passwd", headers=oh)[0] == 404
            code, raw, _ = _req(base, f"/api/spark/clip?id={q1_id}", headers=oh)
            assert code == 200
            clip_obj = json.loads(raw)
            assert clip_obj["ok"] and "K992817实测留存" in clip_obj["content"] and clip_obj["chars"] > 5000, clip_obj
            assert _req(base, f"/api/spark/clip?id={q1_id}", headers=bh)[0] == 200

            # Full-text clipping chunks are indexed in RAG so Ask-My-Vault finds tail-only details!
            import rag_index as _ri
            spark_docs = _ri._build_spark_docs(tmp / "sparks.json")
            assert any(d.get("id", "").startswith(f"spark-{q1_id}#c") and "K992817实测留存" in d.get("summary", "") for d in spark_docs), [d.get("id") for d in spark_docs]

            # 2) Legacy raw-URL spark in sparks.json gets upgraded in place when re-fed or re-parsed, preserving id & url
            raw_sp_path = tmp / "sparks.json"
            raw_store = json.loads(raw_sp_path.read_text(encoding="utf-8"))
            raw_store["items"].insert(0, {
                "id": "sp-legacy-x",
                "text": "https://x.com/0xjackkk/status/2113596424248336670?s=46",
                "tag": "手机快捷投喂",
                "echoes": [],
                "blueprint": {"title": "旧幻觉方案"},
                "created_at": "2026-11-29T18:23:50+08:00",
            })
            raw_store["items"].insert(0, {
                "id": "sp-stuck-1",
                "text": "【example.com】正在解析正文...",
                "url": "https://example.com/slow",
                "tag": "外链收藏",
                "ingest_status": "parsing",
                "ingest_started_at": int(time.time()) - 120,
                "created_at": "2026-11-29T18:00:00+08:00",
            })
            raw_sp_path.write_text(json.dumps(raw_store, ensure_ascii=False), encoding="utf-8")

            # GET /api/spark/inbox automatically recovers stale 'parsing' -> 'failed'
            code, raw, _ = _req(base, "/api/spark/inbox", headers=oh)
            assert code == 200
            inbox_items = json.loads(raw)["items"]
            stuck_after = next(x for x in inbox_items if x["id"] == "sp-stuck-1")
            assert stuck_after["ingest_status"] == "failed" and "超时" in stuck_after["ingest_error"], stuck_after

            # Re-parse legacy raw X link via /api/spark/ingest -> upgrades in place, keeps id & original url, clears raw-url blueprint
            code, raw, _ = _req(base, "/api/spark/ingest", method="POST", body={"url": "https://x.com/0xjackkk/status/2113596424248336670?s=46"}, headers=oh)
            assert code == 200, (code, raw)
            up = json.loads(raw)
            assert up["ok"] and up["upgraded"] and up["item"]["id"] == "sp-legacy-x"
            assert up["item"]["url"] == "https://x.com/0xjackkk/status/2113596424248336670?s=46"
            assert "Komari" in up["item"]["text"] and "blueprint" not in up["item"], up

            # Clean up test sparks & verify clipping file is deleted along with the spark
            for del_id in (q1_id, "sp-legacy-x", "sp-stuck-1"):
                _req(base, "/api/spark/inbox/delete", method="POST", body={"id": del_id}, headers=oh)
            assert not (tmp / "clippings" / f"{q1_id}.md").exists(), "Clipping file leaked after spark delete!"
        finally:
            _se._fetch_public_text = orig_fetch

        # Scenario capsules
        code, raw, _ = _req(base, "/api/spark/capsules", headers=oh)
        assert code == 200
        caps = json.loads(raw)
        assert caps["ok"] and len(caps["capsules"]) == 4

        # Sync sparks & ingest with Bearer token
        code, raw, _ = _req(base, "/api/sync/sparks", headers={"Authorization": "Bearer sync-tok-test"})
        assert code == 200 and json.loads(raw)["total"] == 1
        code, raw, _ = _req(base, "/api/sync/ingest", headers={"Authorization": "Bearer sync-tok-test"})
        assert code == 200 and json.loads(raw)["ok"]

        # Prewarm endpoint auth wall: unauth, wrong bearer, guest cookie, and owner cookie MUST all get 401
        for bad_hdrs in ({}, {"Authorization": "Bearer wrong-tok"}, gh, oh):
            code, _, _ = _req(base, "/api/sync/prewarm", method="POST", body={"runs": [25], "sync": True}, headers=bad_hdrs)
            assert code == 401, f"prewarm auth bypass with {bad_hdrs}: {code}"

        # Prewarm endpoint sync + cache hit + async queue with stubbed LLM
        import spark_routes as _sr
        orig_llm = _sr._call_raw_llm
        def _fake_llm(prompt: str, max_tokens: int = 560, temperature: float = 0.45):
            return json.dumps({
                "points": [
                    {"tag": "唱唱反调", "title": "先核实前提条件", "body": "把隐性假设单独拎出来测一遍，再决定要不要投入整套时间。"},
                    {"tag": "今晚就能试", "title": "挑一个小场景验证", "body": "拿手头一件事花半小时按新方法跑通，看结果是否真的省工。"},
                ]
            }, ensure_ascii=False), "mock-gemini"
        _sr._call_raw_llm = _fake_llm
        try:
            bh = {"Authorization": "Bearer sync-tok-test"}
            code, raw, _ = _req(base, "/api/sync/prewarm", method="POST", body={"runs": [25], "sync": True}, headers=bh)
            assert code == 200, f"prewarm sync failed: {code} {raw}"
            pw = json.loads(raw)
            assert pw["ok"] and pw["runs"] == [25] and pw["generated"] == 6 and pw["cached"] == 0 and pw["failed"] == 0, pw

            # Both guest and owner challenge hits cache with zero legacy echoes for guest
            code, raw, _ = _req(base, "/api/spark/ignite", method="POST", body={"kind": "challenge", "run_number": 25, "angle": "devil"}, headers=gh)
            assert code == 200
            gc = json.loads(raw)
            assert gc["ok"] and gc.get("cached") is True and gc.get("echoes") == [] and gc.get("model") == "", gc
            code, raw, _ = _req(base, "/api/spark/ignite", method="POST", body={"kind": "challenge", "run_number": 25, "angle": "devil"}, headers=oh)
            assert code == 200 and json.loads(raw).get("cached") is True

            # Second sync prewarm skips all 6 cached entries cleanly
            code, raw, _ = _req(base, "/api/sync/prewarm", method="POST", body={"runs": [25], "sync": True}, headers=bh)
            assert code == 200
            pw2 = json.loads(raw)
            assert pw2["cached"] == 6 and pw2["generated"] == 0, pw2

            # Async prewarm (default post-publish path) returns 202 and completes in background
            code, raw, _ = _req(base, "/api/sync/prewarm", method="POST", body={"runs": [24]}, headers=bh)
            assert code == 202, f"expected 202 async prewarm: {code} {raw}"
            pw_async = json.loads(raw)
            assert pw_async["ok"] and pw_async["queued"] is True and pw_async["pending"] == 6, pw_async
            for _ in range(30):
                code, raw, _ = _req(base, "/api/sync/prewarm", method="POST", body={"runs": [24], "sync": False}, headers=bh)
                st_a = json.loads(raw)
                if st_a.get("already_cached") == 6:
                    break
                time.sleep(0.05)
            assert st_a.get("already_cached") == 6 and st_a.get("queued") is False, st_a

            # Verify publish_extras.trigger_post_publish_prewarm helper end-to-end
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
            import publish_extras as _pe
            old_env = {k: os.environ.get(k) for k in ("BOX_BASE_URL", "BOX_SYNC_TOKEN", "SBOX_SKIP_PREWARM")}
            try:
                os.environ["BOX_BASE_URL"] = base
                os.environ.pop("BOX_SYNC_TOKEN", None)
                os.environ.pop("SBOX_SKIP_PREWARM", None)
                (tmp / "box_sync.env").write_text("BOX_SYNC_TOKEN=sync-tok-test\n", encoding="utf-8")
                assert _pe.trigger_post_publish_prewarm(tmp, [25, 24], local_publish=False) is True
                os.environ["SBOX_SKIP_PREWARM"] = "1"
                assert _pe.trigger_post_publish_prewarm(tmp, [25], local_publish=False) is False
            finally:
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
        finally:
            _sr._call_raw_llm = orig_llm

        # Delete spark
        code, raw, _ = _req(base, "/api/spark/inbox/delete", method="POST", body={"id": sid}, headers=oh)
        assert code == 200 and json.loads(raw)["removed"] is True and json.loads(raw)["total"] == 0

        # 5. Permanent content-hygiene runtime brake assertions across daily, collide, inbox, blueprint, ask-vault
        forbidden = ("Highest-Leverage", "知识同步记录", "小雷今晚", "System Prompt", "状态：待验证", "Control Layer", "最后更新：")
        for mode in ("serendipity", "crossmedia", "island", "starred"):
            for seed in (11, 29, 73, 101):
                code, raw, _ = _req(base, f"/api/spark/collide?mode={mode}&seed={seed}", headers=oh)
                assert code == 200
                s_col = raw.decode("utf-8")
                for bad in forbidden:
                    assert bad not in s_col, f"Dirty backend noise leaked into collide({mode}): {bad}"
        for bad in forbidden:
            assert bad not in json.dumps(daily, ensure_ascii=False), f"Dirty noise in daily: {bad}"
            assert bad not in json.dumps(saved, ensure_ascii=False), f"Dirty noise in inbox echoes: {bad}"
            assert bad not in json.dumps(bp, ensure_ascii=False), f"Dirty noise in blueprint refs: {bad}"
        # Ask-My-Vault must also block all 4 noise docs & strip metadata preamble from d3
        code, raw, _ = _req(base, "/api/ask-vault", method="POST", body={"question": "记忆系统架构", "synthesize": False}, headers=oh)
        assert code == 200
        ask_txt = raw.decode("utf-8")
        for bad in forbidden:
            assert bad not in ask_txt, f"Dirty noise leaked into ask-vault: {bad}"
        assert "OpenClaw橙皮书" in ask_txt and "分层记忆系统" in ask_txt
        code, raw, _ = _req(base, "/api/ask-vault", method="POST", body={"question": "Highest-Leverage 小雷今晚 知识同步记录", "synthesize": False}, headers=oh)
        assert code == 200 and len(json.loads(raw)["citations"]) == 0, f"Noise query returned citations: {raw}"

        print("ALL_SPARK_TESTS_PASSED")
    finally:
        httpd.shutdown()
        httpd.server_close()
        server.DATA_DIR, server.PUBLISHED_DIR, server.PASSCODE, server.SHARE_TOKEN, server.SYNC_TOKEN = (
            orig_data, orig_pub, orig_pass, orig_share, orig_sync,
        )


if __name__ == "__main__":
    run_tests()
