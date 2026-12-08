#!/usr/bin/env python3
"""Self-check tests for surprise-box server (auth, range streaming, prototype bridge, feedback sync)."""

from __future__ import annotations

import gzip
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

SERVER = Path(__file__).resolve().parent / "server.py"
STAGE = Path.home() / ".ultra-kit" / "box-stage"


def req(url: str, method: str = "GET", headers: dict | None = None, body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = dict(headers or {})
    if data is not None:
        hdrs.setdefault("Content-Type", "application/json")
    r = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers.items()), e.read()


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        data_dir = Path(tmp) / "data"
        pub_dir = data_dir / "published"
        pub_dir.mkdir(parents=True)
        if (STAGE / "manifest.json").exists():
            os.symlink(STAGE / "manifest.json", pub_dir / "manifest.json")
            os.symlink(STAGE / "media", pub_dir / "media")
        else:
            (pub_dir / "media").mkdir()
            (pub_dir / "manifest.json").write_text(json.dumps({"meta": {"progress": 1, "max_runs": 36}, "items": [{"run_number": 1, "slot": "A", "topic": "t"}]}))
            (pub_dir / "media" / "sample.mp3").write_bytes(b"0123456789abcdef")

        env = os.environ.copy()
        env.update({
            "BOX_HOST": "127.0.0.1",
            "BOX_PORT": "18899",
            "BOX_DATA_DIR": str(data_dir),
            "BOX_COOKIE_PATH": "/",
            "BOX_PASSCODE": "test-pass-99",
            "BOX_SHARE_TOKEN": "share-guest-88",
            "BOX_RSS_TOKEN": "rss-private-77",
            "BOX_SYNC_TOKEN": "sync-secret-99",
            "BOX_SESSION_SECRET": "hmac-secret-99",
        })
        boot_code = (
            "import sys; sys.path.insert(0, %r); "
            "import link_parser as lp, spark_expand as se, server; "
            "_orig_safe = lp.is_safe_public_url; "
            "_STUB_HOSTS = ('example.com', 'x.com', 'twitter.com', 'mp.weixin.qq.com'); "
            "lp.is_safe_public_url = (lambda u: (True, '') if any(h in u for h in _STUB_HOSTS) else _orig_safe(u)); "
            "se._is_safe_public_url = lp.is_safe_public_url; "
            "se._fetch_public_text = (lambda u: ('stub', 'stub content for test', False, '') if any(h in u for h in _STUB_HOSTS) else lp.fetch_public_text(u)); "
            "sys.exit(server.main())"
        ) % str(SERVER.parent)
        proc = subprocess.Popen([sys.executable, "-c", boot_code], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            base = "http://127.0.0.1:18899"
            for _ in range(30):
                try:
                    code, _, _ = req(f"{base}/api/health")
                    if code == 200:
                        break
                except Exception:
                    time.sleep(0.1)
            else:
                raise RuntimeError("Server did not start")

            # 1. Unauthenticated blocked on /api/box and /api/sync/feedback
            assert req(f"{base}/api/box")[0] == 401
            assert req(f"{base}/api/sync/feedback")[0] == 401
            assert req(f"{base}/api/login", "POST", body={"passcode": "wrong"})[0] == 403

            # 2. Login sets HttpOnly cookie (and supports one-roundtrip with_box)
            code, hdrs, raw = req(f"{base}/api/login", "POST", headers={"Accept-Encoding": "gzip"}, body={"passcode": "test-pass-99", "with_box": True})
            assert code == 200, code
            cookie = hdrs.get("Set-Cookie", "").split(";", 1)[0]
            assert "sbox_session=" in cookie
            login_body = gzip.decompress(raw) if hdrs.get("Content-Encoding") == "gzip" else raw
            login_json = json.loads(login_body)
            assert login_json["ok"] is True and len(login_json["box"]["items"]) >= 1
            assert "markdown" not in login_json["box"]["items"][0] and login_json["box"]["items"][0]["has_detail"] is True

            # 3. Authenticated /api/box returns slim items + ETag 304; /api/item/<n> + /api/search work
            code, hdrs, raw = req(f"{base}/api/box", headers={"Cookie": cookie, "Accept-Encoding": "gzip"})
            assert code == 200 and hdrs.get("ETag")
            code_box_304, _, body_box_304 = req(f"{base}/api/box", headers={"Cookie": cookie, "If-None-Match": hdrs["ETag"]})
            assert code_box_304 == 304 and body_box_304 == b""
            box = json.loads(gzip.decompress(raw) if hdrs.get("Content-Encoding") == "gzip" else raw)
            assert len(box["items"]) >= 1 and "markdown" not in box["items"][0]
            first_run = box["items"][0]["run_number"]
            assert req(f"{base}/api/item/{first_run}")[0] == 401
            code, item_hdrs, raw = req(f"{base}/api/item/{first_run}", headers={"Cookie": cookie, "Accept-Encoding": "gzip"})
            assert code == 200 and item_hdrs.get("ETag")
            assert req(f"{base}/api/item/{first_run}", headers={"Cookie": cookie, "If-None-Match": item_hdrs["ETag"]})[0] == 304
            detail = json.loads(gzip.decompress(raw) if item_hdrs.get("Content-Encoding") == "gzip" else raw)
            assert detail["run_number"] == first_run and "markdown" in detail and "sources" in detail
            code_src, _, src_raw = req(f"{base}/api/item/{first_run}/sources", headers={"Cookie": cookie, "Accept-Encoding": "gzip"})
            assert code_src == 200
            assert req(f"{base}/api/item/999", headers={"Cookie": cookie})[0] == 404

            # 3a. Full-text & run-number search endpoint
            assert req(f"{base}/api/search?q={first_run}")[0] == 401
            code, shdrs, sraw = req(f"{base}/api/search?q={first_run}", headers={"Cookie": cookie, "Accept-Encoding": "gzip"})
            assert code == 200
            sdata = json.loads(gzip.decompress(sraw) if shdrs.get("Content-Encoding") == "gzip" else sraw)
            assert sdata["total"] >= 1 and sdata["hits"][0]["run_number"] == first_run

            # 3b. Auto-bundled index.html (bundle.css + bundle.js) + sw.js + immutable cache + ETag 304
            code, hdrs, idx_raw = req(f"{base}/index.html")
            assert code == 200 and hdrs.get("ETag") and b"bundle.js?v=" in idx_raw and b"bundle.css?v=" in idx_raw
            code304, _, body304 = req(f"{base}/index.html", headers={"If-None-Match": hdrs["ETag"]})
            assert code304 == 304 and body304 == b""
            code_v, hdrs_v, _ = req(f"{base}/bundle.js?v=test123")
            assert code_v == 200 and "immutable" in hdrs_v.get("Cache-Control", "")
            code_sw, hdrs_sw, sw_raw = req(f"{base}/sw.js")
            assert code_sw == 200 and b"sbox-shell-" in sw_raw and "__SHELL_VER__" not in sw_raw.decode("utf-8")

            # 4. Feedback write (spark + dismiss + restore) + sync read
            code, _, _ = req(f"{base}/api/feedback", "POST", headers={"Cookie": cookie}, body={"run_number": 1, "rating": "spark", "note": "很有用"})
            assert code == 200
            code, _, _ = req(f"{base}/api/feedback", "POST", headers={"Cookie": cookie}, body={"run_number": 2, "rating": "dismiss", "note": "不感兴趣"})
            assert code == 200
            code, _, raw = req(f"{base}/api/sync/feedback", headers={"Authorization": "Bearer sync-secret-99"})
            assert code == 200
            fb = json.loads(raw)
            assert fb["items"]["1"]["rating"] == "spark"
            assert fb["items"]["2"]["rating"] == "dismiss"
            assert fb["summary"]["counts"]["spark"] == 1
            assert fb["summary"]["counts"]["dismiss"] == 1
            assert len(fb["summary"]["dismissed_topics"]) == 1
            code, _, _ = req(f"{base}/api/feedback", "POST", headers={"Cookie": cookie}, body={"run_number": 2, "rating": "", "note": ""})
            assert code == 200
            ev_lines = [json.loads(line) for line in (data_dir / "feedback_events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
            assert len(ev_lines) == 3, len(ev_lines)
            assert ev_lines[0]["run"] == 1 and ev_lines[0]["rating"] == "spark"
            assert ev_lines[2]["run"] == 2 and ev_lines[2]["prev"] == "dismiss" and ev_lines[2]["rating"] == ""

            # 5. Range request (206) on media + prototype dark bridge + traversal block
            media_files = list((pub_dir / "media").iterdir())
            if media_files:
                fname = media_files[0].name
                code, hdrs, body = req(f"{base}/media/{fname}", headers={"Cookie": cookie, "Range": "bytes=0-15"})
                assert code == 206 and len(body) == 16 and hdrs.get("Accept-Ranges") == "bytes", (code, len(body))
            assert req(f"{base}/media/../../etc/passwd", headers={"Cookie": cookie})[0] == 404

            protos = [p.name for p in (pub_dir / "media").iterdir() if p.suffix == ".html"]
            if protos:
                code, _, raw = req(f"{base}/api/prototype/{protos[0]}", headers={"Cookie": cookie})
                assert code == 200 and b"data-sbox-theme-bridge" in raw

            # 6. Starmap & starmap_data.json gated by cookie auth (401 unauthenticated with zero leak, 200 private authenticated)
            (data_dir / "starmap.html").write_text("<html><body>STARMAP_PRIVATE_MARKER</body></html>", encoding="utf-8")
            (data_dir / "starmap_result.json").write_text('{"meta":{"total_notes":42}}', encoding="utf-8")
            (data_dir / "starmap_data.json").write_text('{"nodes":[{"title":"STARMAP_DATA_SECRET"}]}', encoding="utf-8")
            code, _, raw = req(f"{base}/starmap.html")
            assert code == 401 and b"STARMAP_PRIVATE_MARKER" not in raw, (code, raw[:80])
            code, _, _ = req(f"{base}/api/starmap")
            assert code == 401, code
            code, _, raw = req(f"{base}/starmap_data.json")
            assert code == 401 and b"STARMAP_DATA_SECRET" not in raw, (code, raw[:80])
            code, _, raw = req(f"{base}/starmap.html", headers={"Cookie": cookie})
            assert code == 200 and b"STARMAP_PRIVATE_MARKER" in raw, code
            code, _, raw = req(f"{base}/api/starmap", headers={"Cookie": cookie})
            assert code == 200 and json.loads(raw)["meta"]["total_notes"] == 42, code
            code, sd_hdrs, raw = req(f"{base}/starmap_data.json", headers={"Cookie": cookie})
            assert code == 200 and b"STARMAP_DATA_SECRET" in raw and "private" in sd_hdrs.get("Cache-Control", ""), (code, sd_hdrs)

            # 7. GPU Lab gated by cookie auth (401 unauthenticated with zero leak, 200 authenticated + empty/populated json)
            code, _, raw = req(f"{base}/gpu-lab.html")
            assert code == 401 and b"gpu-lab-page.js" not in raw, (code, raw[:80])
            assert req(f"{base}/api/gpu-lab")[0] == 401
            code, hdrs_gl, raw = req(f"{base}/gpu-lab.html", headers={"Cookie": cookie})
            assert code == 200 and b"gpu-lab-page.js?v=" in raw and b"gpu-lab-w3.js?v=" in raw and b"gpu-lab-w4.js?v=" in raw and hdrs_gl.get("ETag"), code
            code, _, raw = req(f"{base}/api/gpu-lab", headers={"Cookie": cookie})
            assert code == 200 and json.loads(raw).get("empty") is True, code
            (pub_dir / "gpu-lab.json").write_text('{"updated_at":"2026-11-28","ledger":{"used_cu":5.2,"current_cu":1925.1}}', encoding="utf-8")
            code, _, raw = req(f"{base}/api/gpu-lab", headers={"Cookie": cookie})
            assert code == 200 and json.loads(raw)["ledger"]["used_cu"] == 5.2, code

            # 8. Read-only share link (guest role): auto-login, redacted fields, blocked on write/starmap/gpu-lab/share-link
            code, _, raw = req(f"{base}/api/share-link", headers={"Cookie": cookie})
            assert code == 200 and json.loads(raw)["share_token"] == "share-guest-88"
            assert req(f"{base}/api/login", "POST", body={"share_token": "bad-token"})[0] == 403
            code, ghdrs, graw = req(f"{base}/api/login", "POST", headers={"Accept-Encoding": "gzip"}, body={"share_token": "share-guest-88", "with_box": True})
            assert code == 200, code
            gcookie = ghdrs.get("Set-Cookie", "").split(";", 1)[0]
            gjson = json.loads(gzip.decompress(graw) if ghdrs.get("Content-Encoding") == "gzip" else graw)
            assert gjson["role"] == "guest" and gjson["box"]["role"] == "guest"
            assert "feedback_summary" not in gjson["box"]
            assert "master_notebook" not in gjson["box"]["meta"]
            assert "feedback" not in gjson["box"]["items"][0] and "notebook" not in gjson["box"]["items"][0]
            # Guest blocked on write, starmap, gpu-lab, and share-link
            assert req(f"{base}/api/feedback", "POST", headers={"Cookie": gcookie}, body={"run_number": 1, "rating": "spark", "note": "x"})[0] == 403
            assert req(f"{base}/starmap.html", headers={"Cookie": gcookie})[0] == 403
            assert req(f"{base}/api/starmap", headers={"Cookie": gcookie})[0] == 403
            assert req(f"{base}/starmap_data.json", headers={"Cookie": gcookie})[0] == 403
            assert req(f"{base}/gpu-lab.html", headers={"Cookie": gcookie})[0] == 403
            assert req(f"{base}/api/gpu-lab", headers={"Cookie": gcookie})[0] == 403
            assert req(f"{base}/api/share-link", headers={"Cookie": gcookie})[0] == 403
            # Guest CAN read items, search, media, and derived read-only RSS link (no owner token leak)
            assert gjson["box"]["rss_enabled"] is True and gjson["box"]["share_enabled"] is False
            assert req(f"{base}/api/item/{first_run}", headers={"Cookie": gcookie})[0] == 200
            assert req(f"{base}/api/search?q={first_run}", headers={"Cookie": gcookie})[0] == 200
            c_grss, _, grss_raw = req(f"{base}/api/rss-link", headers={"Cookie": gcookie})
            grss = json.loads(grss_raw)
            assert c_grss == 200 and grss["enabled"] is True and grss["role"] == "guest"
            assert "rss_token" not in grss and "rss-private-77" not in grss_raw.decode("utf-8")
            assert grss["feed_url"].endswith("/feed.xml") and grss["apple_url"].startswith("podcast://")
            assert req(f"{base}/api/deep-jobs", headers={"Cookie": gcookie})[0] == 403
            assert req(f"{base}/midterm.html", headers={"Cookie": gcookie})[0] == 403

            # 9. Private Podcast RSS (token-gated, audio-only allowlist, range support)
            assert req(f"{base}/rss/wrong/feed.xml")[0] == 401
            assert req(f"{base}/podcast.xml")[0] == 401
            assert req(f"{base}/api/rss-link")[0] == 401
            code, _, rlink_raw = req(f"{base}/api/rss-link", headers={"Cookie": cookie})
            rlink_json = json.loads(rlink_raw)
            assert code == 200 and rlink_json["role"] == "owner" and rlink_json["rss_token"] == "rss-private-77" and "episode_count" in rlink_json
            code, rhdrs, rxml = req(f"{base}/rss/rss-private-77/feed.xml")
            assert code == 200 and b"<rss version=\"2.0\"" in rxml and b"<itunes:block>Yes</itunes:block>" in rxml, (code, rxml[:120])
            assert b"<itunes:owner>" in rxml and b"<image>" in rxml and b"<itunes:explicit>false</itunes:explicit>" in rxml
            code_alias, _, rxml2 = req(f"{base}/podcast.xml?token=rss-private-77")
            assert code_alias == 200 and b"<rss version=\"2.0\"" in rxml2
            mp3s = [p.name for p in (pub_dir / "media").iterdir() if p.suffix == ".mp3"]
            if mp3s:
                code_m, mhdrs, mbody = req(f"{base}/rss/rss-private-77/media/{mp3s[0]}", headers={"Range": "bytes=0-15"})
                assert code_m == 206 and len(mbody) == 16 and mhdrs.get("Accept-Ranges") == "bytes"
            assert req(f"{base}/rss/wrong/media/r01-podcast.mp3")[0] == 401
            non_audio = [p.name for p in (pub_dir / "media").iterdir() if p.suffix not in (".mp3", ".m4a")]
            if non_audio:
                assert req(f"{base}/rss/rss-private-77/media/{non_audio[0]}")[0] == 404

            # 9b. Guest derived read-only RSS: excludes dismissed run & midterm, blocks dismissed/midterm audio, never leaks owner token
            req(f"{base}/api/feedback", "POST", headers={"Cookie": cookie}, body={"run_number": 2, "rating": "dismiss", "note": "隐藏第2期"})
            gtok = grss["feed_url"].split("/rss/")[1].split("/")[0]
            assert gtok and gtok != "rss-private-77"
            c_gf, _, gf_xml = req(f"{base}/rss/{gtok}/feed.xml")
            gf_txt = gf_xml.decode("utf-8")
            assert c_gf == 200 and "灵感盒 · 精选通勤播客" in gf_txt and "<itunes:block>Yes</itunes:block>" in gf_txt
            assert "rss-private-77" not in gf_txt and "sbox-midterm-" not in gf_txt and "sbox-r02-" not in gf_txt
            assert req(f"{base}/podcast.xml?token={gtok}")[0] == 200
            assert req(f"{base}/rss/{gtok}/media/r02-podcast.mp3")[0] == 404
            assert req(f"{base}/rss/{gtok}/media/midterm-podcast.mp3")[0] == 404
            if (pub_dir / "media" / "r01-podcast.mp3").is_file():
                assert req(f"{base}/rss/{gtok}/media/r01-podcast.mp3", headers={"Range": "bytes=0-15"})[0] == 206
            req(f"{base}/api/feedback", "POST", headers={"Cookie": cookie}, body={"run_number": 2, "rating": "", "note": ""})

            # 10. Deep-dive feedback auto-enqueues Jules + Flow jobs & sync worker updates them
            code, _, dj_raw = req(f"{base}/api/feedback", "POST", headers={"Cookie": cookie}, body={"run_number": 1, "rating": "deep", "note": "写个最小可跑原型"})
            assert code == 200
            dj = json.loads(dj_raw)
            assert dj["deep_job"]["jules"]["status"] == "queued" and dj["deep_job"]["flow"]["status"] == "queued"
            code, _, jobs_raw = req(f"{base}/api/deep-jobs", headers={"Authorization": "Bearer sync-secret-99"})
            assert code == 200 and json.loads(jobs_raw)["jobs"]["1"]["jules"]["status"] == "queued"
            code, _, upd_raw = req(
                f"{base}/api/deep-jobs",
                "POST",
                headers={"Authorization": "Bearer sync-secret-99"},
                body={"run_number": 1, "action": "update", "flow": {"status": "ready", "image_file": "r01-flow-01.jpg"}},
            )
            assert code == 200 and json.loads(upd_raw)["job"]["flow"]["status"] == "ready"

            # 11. Midterm route gated by owner cookie
            (data_dir / "midterm.html").write_text("<html><body>MIDTERM_PRIVATE_MARKER</body></html>", encoding="utf-8")
            assert req(f"{base}/midterm.html")[0] == 401
            code, _, mraw = req(f"{base}/midterm.html", headers={"Cookie": cookie})
            assert code == 200 and b"MIDTERM_PRIVATE_MARKER" in mraw

            # 12. Ask-My-Vault gated by cookie (401 unauth zero-leak, guest isolated strictly to public Box episodes, 200 owner full vault)
            code, _, araw = req(f"{base}/ask.html")
            assert code == 401 and b"ask-page.js" not in araw, (code, araw[:80])
            assert req(f"{base}/api/ask-vault/meta")[0] == 401
            assert req(f"{base}/api/ask-vault", "POST", body={"question": "测试"})[0] == 401
            code, _, garaw = req(f"{base}/ask.html", headers={"Cookie": gcookie})
            assert code == 200 and b"ask-page.js?v=" in garaw, code
            code, _, gmraw = req(f"{base}/api/ask-vault/meta", headers={"Cookie": gcookie})
            assert code == 200 and json.loads(gmraw)["role"] == "guest" and json.loads(gmraw)["ready"] is False
            code, ahdrs, araw = req(f"{base}/ask.html", headers={"Cookie": cookie})
            assert code == 200 and b"ask-page.js?v=" in araw and ahdrs.get("ETag"), code
            code, _, mraw = req(f"{base}/api/ask-vault/meta", headers={"Cookie": cookie})
            assert code == 200 and json.loads(mraw)["role"] == "owner" and json.loads(mraw)["ready"] is False
            code, _, eraw = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={"question": "护膝装备"})
            assert code == 200 and json.loads(eraw)["mode"] == "not_ready"
            assert req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={"question": ""})[0] == 400
            (pub_dir / "vault_rag_bundle.json").write_text(json.dumps({
                "updated_at": "2026-11-28T23:30:00+08:00",
                "model": "BAAI/bge-m3",
                "total_docs": 2,
                "text_docs": 2,
                "visual_docs": 0,
                "docs": [
                    {"id": "d1", "title": "半马耐力运动护膝对比", "folder": "00-每日惊喜盒", "group": "box", "tags": ["运动", "护膝"], "summary": "鲍尔芬与LP护膝在半马后程减震与透气性对比实测。", "type": "note", "media_type": "note"},
                    {"id": "d2", "title": "本地买断制独立开发变现", "folder": "副业笔记", "group": "legacy", "tags": ["独立开发", "变现"], "summary": "一次性买断软件对比订阅制的现金流模型分析。", "type": "note", "media_type": "note"},
                    {"id": "d3", "title": "长上下文论文摘要", "folder": "00-每日惊喜盒/图卡", "group": "box", "tags": ["论文", "PDF"], "summary": "ArXiv 论文讨论注意力机制与长上下文压缩效率。", "type": "pdf", "media_type": "pdf"},
                ],
            }, ensure_ascii=False), encoding="utf-8")
            code, _, mraw = req(f"{base}/api/ask-vault/meta", headers={"Cookie": cookie})
            mjson = json.loads(mraw)
            assert code == 200 and mjson["total_docs"] == 3 and mjson["media_counts"]["pdf"] == 1
            # Guest meta & Q&A MUST strictly exclude legacy doc d2 even when requesting scope="legacy"
            code, _, gmraw = req(f"{base}/api/ask-vault/meta", headers={"Cookie": gcookie})
            gmjson = json.loads(gmraw)
            assert code == 200 and gmjson["role"] == "guest" and gmjson["total_docs"] == 2 and gmjson["folders"] == []
            code, _, gq_leg = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": gcookie}, body={"question": "本地买断制现金流模型", "scope": "legacy", "synthesize": False})
            gq_leg_j = json.loads(gq_leg)
            assert code == 200 and gq_leg_j["scope"] == "box" and gq_leg_j["total_docs"] == 2 and len(gq_leg_j["citations"]) == 0 and gq_leg_j["mode"] == "no_match", gq_leg_j
            assert "独立开发变现" not in gq_leg.decode("utf-8") and "副业笔记" not in gq_leg.decode("utf-8") and "订阅制" not in gq_leg.decode("utf-8")
            code, _, gq_box = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": gcookie}, body={"question": "半马护膝对比", "scope": "all", "synthesize": False})
            gq_box_j = json.loads(gq_box)
            assert code == 200 and len(gq_box_j["citations"]) >= 1 and gq_box_j["citations"][0]["group"] == "box" and gq_box_j["citations"][0]["path"] == ""
            code, _, qraw = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={"question": "半马护膝对比", "top_k": 5, "synthesize": False})
            qres = json.loads(qraw)
            assert code == 200 and qres["ready"] is True and len(qres["citations"]) >= 1
            assert "护膝" in qres["citations"][0]["title"] and "《半马耐力运动护膝对比》" in qres["answer"] and "[#1]" in qres["answer"]
            assert "《半马耐力运动护膝对比》" in qres["copy_prompt"]
            # Cross-media media_type filter + no-match grounding
            code, _, pdf_raw = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={"question": "长上下文论文", "media_type": "pdf", "synthesize": False})
            pdf_res = json.loads(pdf_raw)
            assert code == 200 and len(pdf_res["citations"]) == 1 and pdf_res["citations"][0]["media_type"] == "pdf"
            code, _, nm_raw = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={"question": "火星量子茶壶", "synthesize": False})
            nm_res = json.loads(nm_raw)
            assert code == 200 and nm_res["mode"] == "no_match" and "未记载" in nm_res["answer"]
            # Ensure vault_rag_bundle.json is NEVER served statically
            assert req(f"{base}/media/vault_rag_bundle.json", headers={"Cookie": cookie})[0] == 404
            _, _, fb_raw = req(f"{base}/vault_rag_bundle.json")
            assert "鲍尔芬".encode("utf-8") not in fb_raw

            # 12b. Starmap cross-over auto-merge + 2000-char LLM context + SSE streaming mode
            long_tail = "关键实测尾段结论：业余跑者骨关节炎仅 3.5%，力量训练降伤 68.5%，独特尾段锚词跑鞋碳板折损率。"
            long_summary = ("前导背景铺垫" * 280) + long_tail
            (pub_dir / "vault_rag_bundle.json").write_text(json.dumps({
                "updated_at": "2026-11-29T10:55:00+08:00",
                "model": "BAAI/bge-m3",
                "total_docs": 1,
                "text_docs": 1,
                "visual_docs": 0,
                "docs": [
                    {"id": "d_long", "title": "R14 跑步护膝与力量训练实测", "folder": "00-每日惊喜盒", "group": "box", "tags": ["跑步", "护膝"], "summary": long_summary, "type": "note", "media_type": "note"},
                ],
            }, ensure_ascii=False), encoding="utf-8")
            (pub_dir / "starmap_result.json").write_text(json.dumps({
                "meta": {"total_notes": 1477, "cluster_count": 24, "noise_count": 155},
                "box_legacy_links": [
                    {"box_title": "R18｜AI 干活快 10 倍", "legacy_title": "当 AI 把开发速度干到 10 倍", "legacy_folder": "00-Inbox", "similarity": 0.7438},
                ],
                "uncovered_clusters": [{"label": "AI 每日早报", "size": 112, "representatives": [{"title": "2026-04-23-AI-早报"}]}],
                "cross_legacy_links": [{"a_title": "AI 早报产品战略", "a_folder": "01-素材库", "b_title": "AI 早报决策情报", "b_folder": "99-LLM-KB", "similarity": 0.8721}],
                "islands": [{"title": "千岛湖大移民", "top_folder": "83-Clippings", "density": 0.45}],
            }, ensure_ascii=False), encoding="utf-8")
            code, _, m2_raw = req(f"{base}/api/ask-vault/meta", headers={"Cookie": cookie})
            m2 = json.loads(m2_raw)
            assert code == 200 and m2["total_docs"] == 3, m2
            # Long summary (~1730 chars): query tail-only term proves BM25 indexes past 1680 chars, snippet stays compact, copy_prompt keeps full 2000-char context
            code, _, lraw = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={"question": "跑鞋碳板折损率", "synthesize": False})
            lres = json.loads(lraw)
            assert code == 200 and len(lres["citations"]) >= 1
            assert "_ctx" not in lres["citations"][0]
            assert len(lres["citations"][0]["snippet"]) <= 220
            assert long_tail in lres["copy_prompt"]
            # Starmap cross-over query hits synthetic card with real similarity %
            code, _, sraw = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={"question": "灵感盒和历史老笔记有哪些跨界连接？", "synthesize": False})
            sres = json.loads(sraw)
            assert code == 200 and sres["citations"] and "跨界连接" in sres["citations"][0]["title"]
            assert "74.4%" in sres["copy_prompt"] and "当 AI 把开发速度干到 10 倍" in sres["copy_prompt"]
            # SSE streaming mode returns text/event-stream, X-Accel-Buffering: no, event: meta & event: done
            code, shdrs, sbody = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={"question": "灵感盒和历史老笔记有哪些跨界连接？", "synthesize": False, "stream": True})
            stext = sbody.decode("utf-8")
            assert code == 200 and "text/event-stream" in shdrs.get("Content-Type", "")
            assert shdrs.get("X-Accel-Buffering") == "no"
            assert "event: meta\n" in stext and "event: done\n" in stext and "_ctx" not in stext

            # 12c. P0/P1: catalog damping, episode dedup cap (<=2), parent_id chunking, full_text + run_number
            (pub_dir / "vault_rag_bundle.json").write_text(json.dumps({
                "updated_at": "2026-11-29T15:10:00+08:00",
                "model": "BAAI/bge-m3",
                "total_docs": 6,
                "text_docs": 4,
                "visual_docs": 2,
                "docs": [
                    {"id": "cat1", "title": "36 期灵感盒典藏总目与战果年鉴", "folder": "00-每日惊喜盒", "group": "box", "summary": "汇总包含跑步伤膝盖力量训练与加法盲区功能臃肿产品难用。", "type": "note", "media_type": "note"},
                    {"id": "r11", "title": "R11｜为什么越改越臃肿？加法盲区实测", "folder": "00-每日惊喜盒", "group": "box", "run_number": 11, "summary": "研究为什么越改功能越多产品反而越难用，人脑天生倾向加法盲区而非做减法。", "type": "note", "media_type": "note"},
                    {"id": "r14n", "title": "R14｜跑步伤膝盖与力量训练实测", "folder": "00-每日惊喜盒", "group": "box", "run_number": 14, "summary": ("开篇概览" * 65) + "跑步伤膝盖力量训练主体结论。", "type": "note", "media_type": "note"},
                    {"id": "r14n#c1", "parent_id": "r14n", "chunk_index": 1, "section": "四、周训练课表", "title": "R14｜跑步伤膝盖与力量训练实测 · 四、周训练课表", "folder": "00-每日惊喜盒", "group": "box", "run_number": 14, "summary": "深层后半段实操：每周二和周五执行单腿硬拉深蹲与跳箱训练，彻底规避疲劳性骨膜炎。", "type": "note", "media_type": "note"},
                    {"id": "r14i1", "title": "[图卡] R14 跑步伤膝盖力量训练图表", "folder": "00-每日惊喜盒", "group": "visual", "run_number": 14, "summary": "图卡展示跑步伤膝盖力量训练核心对比数据。", "type": "image", "media_type": "image"},
                    {"id": "r14p1", "title": "[PDF] R14 跑步伤膝盖力量训练图表", "folder": "00-每日惊喜盒", "group": "visual", "run_number": 14, "summary": "幻灯片展示跑步伤膝盖力量训练核心对比数据。", "type": "pdf", "media_type": "pdf"},
                    {"id": "r14i2", "title": "[图卡] R14 力量训练护膝第二张图", "folder": "00-每日惊喜盒", "group": "visual", "run_number": 14, "summary": "另一张跑步伤膝盖力量训练卡片。", "type": "image", "media_type": "image"},
                    {"id": "r21n", "title": "R21｜跑步力量训练后的恢复与冰浴实测", "folder": "00-每日惊喜盒", "group": "box", "run_number": 21, "summary": "跑步与力量训练后泡冰水与止痛药对肌纤维恢复的影响实测。", "type": "note", "media_type": "note"},
                ],
            }, ensure_ascii=False), encoding="utf-8")
            # Catalog damping: R11 beats 典藏总目 for product bloat query
            code, _, c_raw = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={"question": "为什么越改功能越多产品难用", "synthesize": False})
            c_res = json.loads(c_raw)
            assert code == 200 and c_res["citations"] and c_res["citations"][0]["id"] == "r11" and c_res["citations"][0]["run_number"] == 11, c_res["citations"]
            # Chunk hit past head: deep section query hits r14n#c1 with section + run_number
            code, _, ch_raw = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={"question": "单腿硬拉跳箱骨膜炎", "synthesize": False})
            ch_res = json.loads(ch_raw)
            assert code == 200 and ch_res["citations"] and ch_res["citations"][0]["id"] == "r14n#c1" and ch_res["citations"][0]["section"] == "四、周训练课表", ch_res["citations"]
            # Episode dedup cap: R14 has 4 matching docs, capped at <=2 so R21 surfaces cleanly
            code, _, d_raw = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={"question": "跑步伤膝盖力量训练", "top_k": 5, "synthesize": False})
            d_res = json.loads(d_raw)
            r14_cnt = sum(1 for x in d_res["citations"] if x.get("run_number") == 14)
            assert code == 200 and r14_cnt <= 2 and any(x.get("run_number") == 21 for x in d_res["citations"]), d_res["citations"]
            # full_text present when summary > snippet+20
            r14_main = next((x for x in d_res["citations"] if x["id"] == "r14n"), None)
            assert r14_main and len(r14_main["full_text"]) > len(r14_main["snippet"]) + 20, r14_main

            # 12d. Live Spark hot indexing, run_number scoped companion, 2-turn history, persistent answer cache, and /api/ai-assist
            code, _, sp_raw = req(f"{base}/api/spark/inbox", "POST", headers={"Cookie": cookie}, body={"text": "灵感验证：用极简离线番茄钟做一次性买断独立开发小工具", "tag": "产品点子"})
            assert code == 200 and json.loads(sp_raw).get("ok") is True
            code, _, sq_raw = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={"question": "极简离线番茄钟买断小工具", "synthesize": False})
            sq_res = json.loads(sq_raw)
            assert code == 200 and sq_res["citations"] and sq_res["citations"][0]["folder"] == "闪念箱", sq_res["citations"]
            # run_number scoped retrieval puts R11 first even on generic query
            code, _, rn_raw = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={"question": "核心结论", "run_number": 11, "synthesize": False})
            rn_res = json.loads(rn_raw)
            assert code == 200 and rn_res["run_number"] == 11 and rn_res["citations"] and rn_res["citations"][0]["run_number"] == 11, rn_res
            # 2-turn history follow-up resolves context from prior question
            code, _, hi_raw = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={
                "question": "具体怎么训练？",
                "history": [{"q": "单腿硬拉跳箱骨膜炎怎么处理", "a": "每周二和周五执行单腿硬拉与跳箱。"}],
                "synthesize": False,
            })
            hi_res = json.loads(hi_raw)
            assert code == 200 and hi_res["citations"] and hi_res["citations"][0]["id"] == "r14n#c1", hi_res["citations"]
            # Persistent answer cache round-trip
            import rag_routes as _rr
            _ck = _rr._cache_key_str(("sig_test", "q_persist"))
            _rr._cache_put(data_dir, _ck, {"mode": "gemini_rag", "synthesized": True, "llm_model": "test", "fallback_reason": "", "answer": "持久化命中", "citations": [], "copy_prompt": ""})
            _rr.reset_answer_cache()
            _hit = _rr._cache_get(data_dir, _ck)
            assert _hit and _hit["answer"] == "持久化命中", _hit
            # /api/ai-assist owner-only auth + all 3 actions
            assert req(f"{base}/api/ai-assist", "POST", body={"action": "triage_review"})[0] == 401
            assert req(f"{base}/api/ai-assist", "POST", headers={"Cookie": gcookie}, body={"action": "triage_review"})[0] == 403
            assert req(f"{base}/api/ai-assist", "POST", headers={"Cookie": cookie}, body={"action": "unknown"})[0] == 400
            code, _, sb_raw = req(f"{base}/api/ai-assist", "POST", headers={"Cookie": cookie}, body={
                "action": "starmap_bridge", "kind": "pair",
                "title_a": "R14 跑步护膝", "summary_a": "力量训练降伤 68.5%", "folder_a": "00-每日惊喜盒",
                "title_b": "马拉松配速复盘", "summary_b": "后程有氧基础不足掉速", "folder_b": "运动健康", "similarity": 0.72,
            })
            sb_res = json.loads(sb_raw)
            assert code == 200 and sb_res["ok"] is True and sb_res["hook"] and len(sb_res["points"]) >= 1, sb_res
            code, _, tr_raw = req(f"{base}/api/ai-assist", "POST", headers={"Cookie": cookie}, body={"action": "triage_review"})
            tr_res = json.loads(tr_raw)
            assert code == 200 and tr_res["ok"] is True and tr_res["summary"], tr_res
            code, _, qg_raw = req(f"{base}/api/ai-assist", "POST", headers={"Cookie": cookie}, body={
                "action": "quiz_grade", "mode": "grade",
                "question": "加法盲区是指什么？", "expected": "人脑天生倾向加功能而不是做减法", "user_answer": "人脑天生倾向加功能而不是做减法",
            })
            qg_res = json.loads(qg_raw)
            assert code == 200 and qg_res["ok"] is True and qg_res["correct"] is True, qg_res
            code, _, dr_raw = req(f"{base}/api/ai-assist", "POST", headers={"Cookie": cookie}, body={
                "action": "quiz_grade", "mode": "drill", "front": "什么是加法盲区？", "back": "习惯叠功能而非删减", "topic": "产品设计",
            })
            dr_res = json.loads(dr_raw)
            assert code == 200 and dr_res["ok"] is True and dr_res["scenario_q"], dr_res
            # Bundler splits core js (detail-helpers/offline-detail/cache-store/prefetch) vs js-extra (ai-assist.js)
            import bundle_routes as _br
            _web_d = Path(__file__).resolve().parent / "web"
            _idx_b, _, _, _, _ = _br.render_bundled_index(_web_d)
            assert b"ai-assist.js" not in _idx_b and b"bundle.js?v=" in _idx_b and b"bundle-extra.js?v=" in _idx_b
            _js_b, _, _ = _br.get_bundle(_web_d, "js")
            _js_ex, _, _ = _br.get_bundle(_web_d, "js-extra")
            assert b"/* === detail-helpers.js === */" in _js_b and b"/* === offline-detail.js === */" in _js_b
            assert b"/* === ai-assist.js === */" in _js_ex and b"/* === ai-assist.js === */" not in _js_b

            # 12e. Day-0 manifest auto-folding, thin non-text shell damping, daily-news damping, usage_today meta
            import rag_index as _ri
            man_tmp = pub_dir / "_test_manifest_fold.json"
            man_tmp.write_text(json.dumps({
                "items": [
                    {
                        "run_number": 99,
                        "topic": "把初级活全外包给 AI，为什么团队返工率飙升？",
                        "summary": "全外包导致老手审稿手生与新人成长断层。",
                        "visual": {"pillar": "ai", "short_title": "初级活全外包给 AI 的返工账", "for_you": ["保留核心评审闭环"]},
                        "markdown": "## 一、核心返工账\n" + ("真实追踪显示初级任务全外包后团队返工耗时增加 38%，资深工程师代码手感显著退化。" * 10)
                        + "\n## 二、防退化动作\n" + ("每周保留两小时人工从零拆解关键模块并做同伴盲审，避免审稿失明。" * 8),
                    },
                ],
            }, ensure_ascii=False), encoding="utf-8")
            folded = _ri._build_manifest_docs(man_tmp, existing_note_runs={1, 2})
            assert len(folded) >= 2 and folded[0]["run_number"] == 99 and any("防退化动作" in x.get("section", "") for x in folded), folded
            # Thin 38-char PDF shell must lose to rich 1800-char note in media_type="all"
            thin_bun = pub_dir / "_test_thin_bundle.json"
            thin_bun.write_text(json.dumps({
                "updated_at": "2026-11-29T17:30:00+08:00",
                "docs": [
                    {"id": "p_thin", "title": "R14 跑步力量训练降伤物理外挂", "folder": "00-每日惊喜盒", "group": "visual", "media_type": "pdf", "run_number": 14, "summary": "R14 跑步力量训练降伤物理外挂 14页幻灯片"},
                    {"id": "n_rich", "title": "R14｜跑步真的伤膝盖吗？重力量训练实测", "folder": "00-每日惊喜盒", "group": "box", "media_type": "note", "run_number": 14, "summary": "力量训练能将跑步总运动损伤风险直降 68.5%，过劳性劳损砍掉 47.3%，纯拉伸仅降 3.7% 且统计无效。" + ("实证细节与周训动作。" * 35)},
                    {"id": "news_1", "title": "Builder 机会雷达（2026-08-31）", "folder": "01-素材库", "group": "legacy", "media_type": "note", "summary": "今日雷达包含跑步力量训练降伤动态以及其它十条行业资讯。" + ("新闻条目摘要。" * 35)},
                ],
            }, ensure_ascii=False), encoding="utf-8")
            thin_idx = _ri.build_index(thin_bun, None)
            thin_hits = _ri.retrieve(thin_idx, "跑步力量训练降伤风险", top_k=3, media_type="all")
            assert thin_hits and thin_hits[0]["id"] == "n_rich", thin_hits
            pdf_only_hits = _ri.retrieve(thin_idx, "跑步力量训练降伤物理外挂", top_k=3, media_type="pdf")
            assert pdf_only_hits and pdf_only_hits[0]["id"] == "p_thin", pdf_only_hits
            code, _, m3_raw = req(f"{base}/api/ask-vault/meta", headers={"Cookie": cookie})
            assert code == 200 and isinstance(json.loads(m3_raw).get("usage_today"), dict)

            # 13. #36 Finale Anthology routes: 401 unauth, guest sanitized 200 (0 starmap/CU/GPU/dismissed leak), export strictly 403 guest
            code, _, an_raw = req(f"{base}/anthology.html")
            assert code == 401 and b"anthology-page.js" not in an_raw
            assert req(f"{base}/api/anthology")[0] == 401
            assert req(f"{base}/api/anthology/export")[0] == 401
            assert req(f"{base}/anthology.html", headers={"Cookie": gcookie})[0] == 200
            assert req(f"{base}/api/anthology/export", headers={"Cookie": gcookie})[0] == 403
            code, anhdrs, an_html = req(f"{base}/anthology.html", headers={"Cookie": cookie})
            assert code == 200 and b"anthology-page.js?v=" in an_html and anhdrs.get("ETag")
            code, _, an_empty = req(f"{base}/api/anthology", headers={"Cookie": cookie})
            assert code == 200 and json.loads(an_empty).get("empty") is True and json.loads(an_empty).get("role") == "owner"
            (pub_dir / "anthology.json").write_text(json.dumps({
                "meta": {"completed_runs": 2, "max_runs": 36, "total_notes_indexed": 1247, "cluster_count": 32, "total_cu_used": 50.77, "current_cu": 1879.53, "total_clips": 2, "total_shorts": 2},
                "toc": [
                    {"run_number": 1, "slot": "A", "topic": "公开第一期", "note_path": "secret/r01.md"},
                    {"run_number": 2, "slot": "B", "topic": "被移出第二期", "note_path": "secret/r02.md"},
                ],
                "pillars": [{"slot": "A", "name": "反直觉跨界研究", "count": 1, "pct": 50.0}, {"slot": "B", "name": "老笔记撞击实验", "count": 1, "pct": 50.0}],
                "gpu_leaderboard": {"benchmarks": [{"model": "Qwen-Secret-A100"}], "ledger_runs_count": 12, "qlora_v1": {"x": 1}, "qlora_v2": {"y": 2}},
                "starmap_highlights": {"total_notes": 1247, "cluster_count": 32, "crossovers": [{"legacy_title": "私密老笔记秘密"}]},
                "media_collection": {
                    "clips": [{"run_number": 1, "file": "r01-clip-01.mp3"}, {"run_number": 2, "file": "r02-clip-01.mp3"}],
                    "shorts": [{"run_number": 1, "file": "short-r01.mp4"}, {"run_number": 2, "file": "short-r02.mp4"}],
                },
                "wave4_highlights": {"secret_w4": "internal"},
            }, ensure_ascii=False), encoding="utf-8")
            (pub_dir / "anthology-offline.html").write_text("<html><body>OFFLINE_ANTHOLOGY_OK</body></html>", encoding="utf-8")
            code, _, an_ok = req(f"{base}/api/anthology", headers={"Cookie": cookie})
            an_ok_j = json.loads(an_ok)
            assert code == 200 and an_ok_j["role"] == "owner" and an_ok_j["meta"]["completed_runs"] == 2
            # Dismiss run 2 and verify guest anthology strips run 2 + all private starmap/CU/GPU fields
            req(f"{base}/api/feedback", "POST", headers={"Cookie": cookie}, body={"run_number": 2, "rating": "dismiss", "note": ""})
            code_ga, _, ga_raw = req(f"{base}/api/anthology", headers={"Cookie": gcookie})
            ga_txt = ga_raw.decode("utf-8")
            ga_j = json.loads(ga_txt)
            assert code_ga == 200 and ga_j["role"] == "guest" and ga_j["meta"]["completed_runs"] == 1
            assert ga_j["meta"]["total_notes_indexed"] == 0 and ga_j["meta"]["cluster_count"] == 0 and ga_j["meta"]["total_cu_used"] == 0.0 and ga_j["meta"]["current_cu"] == 0.0
            assert len(ga_j["toc"]) == 1 and ga_j["toc"][0]["run_number"] == 1 and "note_path" not in ga_j["toc"][0]
            assert len(ga_j["pillars"]) == 1 and ga_j["pillars"][0]["slot"] == "A" and ga_j["pillars"][0]["pct"] == 100.0
            assert len(ga_j["media_collection"]["clips"]) == 1 and len(ga_j["media_collection"]["shorts"]) == 1
            assert ga_j["starmap_highlights"]["crossovers"] == [] and ga_j["gpu_leaderboard"]["benchmarks"] == [] and ga_j["wave4_highlights"] == {}
            assert "私密老笔记秘密" not in ga_txt and "Qwen-Secret-A100" not in ga_txt and "被移出第二期" not in ga_txt and "secret_w4" not in ga_txt
            req(f"{base}/api/feedback", "POST", headers={"Cookie": cookie}, body={"run_number": 2, "rating": "", "note": ""})
            code, exhdrs, ex_raw = req(f"{base}/api/anthology/export", headers={"Cookie": cookie})
            assert code == 200 and b"OFFLINE_ANTHOLOGY_OK" in ex_raw and "attachment" in exhdrs.get("Content-Disposition", "")
            assert req(f"{base}/media/anthology.json", headers={"Cookie": cookie})[0] == 404

            # 14. Cold-tier 30 TB Drive transparent proxy + Range 206 + bounded LRU cache
            cold_payload = b"COLD_DRIVE_VIDEO_DATA_" * 4096
            cold_audio = b"ID3_COLD_PODCAST_MP3_" * 2048

            class MockDriveHandler(http.server.BaseHTTPRequestHandler):
                def log_message(self, fmt, *args):
                    pass

                def _serve(self, head_only: bool):
                    blob = cold_payload if self.path.endswith("/cold-r01-video.mp4") else (cold_audio if self.path.endswith("/cold-r01-podcast.mp3") else None)
                    if blob is None:
                        self.send_response(404)
                        self.end_headers()
                        return
                    rng = self.headers.get("Range")
                    if rng and rng.startswith("bytes="):
                        s, e = rng[6:].split("-", 1)
                        start = int(s) if s else 0
                        end = min(int(e), len(blob) - 1) if e else len(blob) - 1
                        chunk = blob[start:end + 1]
                        self.send_response(206)
                        self.send_header("Content-Type", "video/mp4" if self.path.endswith(".mp4") else "audio/mpeg")
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("Content-Range", f"bytes {start}-{end}/{len(blob)}")
                        self.send_header("Content-Length", str(len(chunk)))
                        self.end_headers()
                        if not head_only:
                            self.wfile.write(chunk)
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4" if self.path.endswith(".mp4") else "audio/mpeg")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(len(blob)))
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(blob)

                def do_HEAD(self):
                    self._serve(True)

                def do_GET(self):
                    self._serve(False)

            mock_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockDriveHandler)
            mock_port = mock_srv.server_address[1]
            mock_t = threading.Thread(target=mock_srv.serve_forever, daemon=True)
            mock_t.start()
            cold_cache_dir = Path(tmp) / "cold-cache"
            env2 = dict(env)
            env2.update({
                "BOX_PORT": "18898",
                "BOX_DRIVE_PROXY_URL": f"http://127.0.0.1:{mock_port}",
                "BOX_COLD_CACHE_DIR": str(cold_cache_dir),
                "BOX_COLD_CACHE_MAX_BYTES": "500000",
            })
            proc2 = subprocess.Popen([sys.executable, str(SERVER)], env=env2, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                base2 = "http://127.0.0.1:18898"
                for _ in range(30):
                    try:
                        if req(f"{base2}/api/health")[0] == 200:
                            break
                    except Exception:
                        time.sleep(0.1)
                _, h2, _ = req(f"{base2}/api/login", "POST", body={"passcode": "test-pass-99"})
                ck2 = h2.get("Set-Cookie", "").split(";", 1)[0]
                assert req(f"{base2}/media/cold-r01-video.mp4")[0] == 401
                c_head, hh, _ = req(f"{base2}/media/cold-r01-video.mp4", method="HEAD", headers={"Cookie": ck2})
                assert c_head == 200 and int(hh.get("Content-Length", "0")) == len(cold_payload), (c_head, hh)
                c_rng, rh, rbody = req(f"{base2}/media/cold-r01-video.mp4", headers={"Cookie": ck2, "Range": "bytes=0-31"})
                assert c_rng == 206 and rbody == cold_payload[:32] and rh.get("Accept-Ranges") == "bytes", (c_rng, len(rbody))
                # Wait briefly for background cache warm-up
                for _ in range(25):
                    if (cold_cache_dir / "cold-r01-video.mp4").is_file():
                        break
                    time.sleep(0.1)
                assert (cold_cache_dir / "cold-r01-video.mp4").is_file(), "cold cache did not warm"
                # RSS cold audio proxy works with token (and rejects non-audio)
                c_ra, _, rabody = req(f"{base2}/rss/rss-private-77/media/cold-r01-podcast.mp3", headers={"Range": "bytes=0-15"})
                assert c_ra == 206 and rabody == cold_audio[:16], (c_ra, len(rabody))
                assert req(f"{base2}/rss/rss-private-77/media/cold-r01-video.mp4")[0] == 404
            finally:
                proc2.terminate()
                proc2.wait(timeout=5)
                mock_srv.shutdown()

            # 15. Wave 6 perf regressions: slim /api/box strips shorts, ETag 304 on daily/capsules/gpu-lab/anthology, proxy br deferral
            assert "shorts" not in box["items"][0], "shorts should be detail-only in slim /api/box"
            c_gl, h_gl, _ = req(f"{base}/api/gpu-lab", headers={"Cookie": cookie, "Accept-Encoding": "gzip"})
            assert c_gl == 200 and h_gl.get("ETag")
            assert req(f"{base}/api/gpu-lab", headers={"Cookie": cookie, "If-None-Match": h_gl["ETag"]})[0] == 304
            c_an, h_an, _ = req(f"{base}/api/anthology", headers={"Cookie": cookie, "Accept-Encoding": "gzip"})
            assert c_an == 200 and h_an.get("ETag")
            assert req(f"{base}/api/anthology", headers={"Cookie": cookie, "If-None-Match": h_an["ETag"]})[0] == 304
            c_dd, h_dd, _ = req(f"{base}/api/spark/daily", headers={"Cookie": cookie, "Accept-Encoding": "gzip"})
            assert c_dd == 200 and h_dd.get("ETag")
            assert req(f"{base}/api/spark/daily", headers={"Cookie": cookie, "If-None-Match": h_dd["ETag"]})[0] == 304
            c_cp, h_cp, _ = req(f"{base}/api/spark/capsules", headers={"Cookie": cookie, "Accept-Encoding": "gzip"})
            assert c_cp == 200 and h_cp.get("ETag")
            assert req(f"{base}/api/spark/capsules", headers={"Cookie": cookie, "If-None-Match": h_cp["ETag"]})[0] == 304
            # Default BOX_NGINX_BROTLI=0: never send uncompressed big bodies even when X-Forwarded-Proto + br are present
            c_br, h_br, raw_br = req(f"{base}/api/box", headers={"Cookie": cookie, "Accept-Encoding": "gzip, br", "X-Forwarded-Proto": "https"})
            enc_br = (h_br.get("Content-Encoding") or "").lower()
            assert c_br == 200 and enc_br in ("br", "gzip"), (c_br, h_br)
            if enc_br == "gzip":
                assert json.loads(gzip.decompress(raw_br))["items"]

            # 16. Mobile quick-feed Bearer API (/api/spark/quick) + owner-only iOS Shortcut install (/api/shortcut/install)
            assert req(f"{base}/api/spark/quick", "POST", body={"text": "unauth"})[0] == 401
            assert req(f"{base}/api/spark/quick", "POST", headers={"Authorization": "Bearer wrong-tok"}, body={"text": "bad"})[0] == 401
            assert req(f"{base}/api/spark/quick", "POST", headers={"Cookie": gcookie}, body={"text": "guest"})[0] == 403
            assert req(f"{base}/api/spark/quick", "POST", headers={"Authorization": "Bearer sync-secret-99"}, body={"text": "   "})[0] == 400
            c_q1, _, r_q1 = req(
                f"{base}/api/spark/quick",
                "POST",
                headers={"Authorization": "Bearer sync-secret-99"},
                body={"text": "https://example.com/ai-agent-bench 值得深拆一下成本对比"},
            )
            j_q1 = json.loads(r_q1)
            assert c_q1 == 200 and j_q1["ok"] is True and "VIP" in j_q1.get("message", "") and j_q1["item"]["tag"] == "手机快捷投喂", j_q1
            c_q2, _, r_q2 = req(
                f"{base}/api/spark/quick",
                "POST",
                headers={"Authorization": "Bearer sync-secret-99"},
                body={"url": "https://example.com/paper-42", "note": "看下端侧推理延迟"},
            )
            j_q2 = json.loads(r_q2)
            assert c_q2 == 200 and "paper-42" in j_q2["item"]["text"] and "端侧推理延迟" in j_q2["item"]["text"], j_q2
            # Deduplication checks: exact repeat, X tracking-param variant, WeChat share-param variant, plain-text repeat
            c_q3, _, r_q3 = req(
                f"{base}/api/spark/quick",
                "POST",
                headers={"Authorization": "Bearer sync-secret-99"},
                body={"text": "https://x.com/0xjackkk/status/2113596424248336670?a=abc&s=46"},
            )
            j_q3 = json.loads(r_q3)
            assert c_q3 == 200 and j_q3["duplicate"] is False
            c_q3d, _, r_q3d = req(
                f"{base}/api/spark/quick",
                "POST",
                headers={"Authorization": "Bearer sync-secret-99"},
                body={"text": "https://twitter.com/0xjackkk/status/2113596424248336670?s=20&t=xyz"},
            )
            j_q3d = json.loads(r_q3d)
            assert c_q3d == 200 and j_q3d["duplicate"] is True and j_q3d["total"] == j_q3["total"] and "未重复" in j_q3d["message"], j_q3d
            c_wx1, _, r_wx1 = req(
                f"{base}/api/spark/quick",
                "POST",
                headers={"Authorization": "Bearer sync-secret-99"},
                body={"text": "https://mp.weixin.qq.com/s/zlZUs50KneYVeRrLROPb0w"},
            )
            j_wx1 = json.loads(r_wx1)
            c_wx2, _, r_wx2 = req(
                f"{base}/api/spark/quick",
                "POST",
                headers={"Authorization": "Bearer sync-secret-99"},
                body={"text": "https://mp.weixin.qq.com/s/zlZUs50KneYVeRrLROPb0w?chksm=999&scene=1#rd"},
            )
            j_wx2 = json.loads(r_wx2)
            assert c_wx1 == 200 and c_wx2 == 200 and j_wx2["duplicate"] is True and j_wx2["total"] == j_wx1["total"], j_wx2
            c_sp, _, r_sp = req(f"{base}/api/sync/sparks", headers={"Authorization": "Bearer sync-secret-99"})
            j_sp = json.loads(r_sp)
            assert c_sp == 200 and j_sp["total"] == j_wx1["total"], j_sp

            # Owner-only /api/shortcut/install (401 unauth, 403 guest, 404 missing, 200 owner with private no-store)
            assert req(f"{base}/api/shortcut/install")[0] == 401
            assert req(f"{base}/api/shortcut/install", headers={"Cookie": gcookie})[0] == 403
            assert req(f"{base}/api/shortcut/install", headers={"Cookie": cookie})[0] == 404
            sc_priv = data_dir / "private" / "feed-inspiration-box.shortcut"
            sc_priv.parent.mkdir(parents=True, exist_ok=True)
            sc_bytes = b"AEA1_FAKE_SIGNED_SHORTCUT_PAYLOAD"
            sc_priv.write_bytes(sc_bytes)
            c_sc, h_sc, b_sc = req(f"{base}/api/shortcut/install", headers={"Cookie": cookie})
            assert c_sc == 200 and b_sc == sc_bytes and "no-store" in h_sc.get("Cache-Control", ""), (c_sc, h_sc)

            # 17. Single-episode share short-link (/s/<run>), cover route & IP-keyed guest engagement signals
            assert req(f"{base}/s/{first_run}?t=wrong")[0] == 403
            assert req(f"{base}/s/{first_run}/cover?t=wrong")[0] == 403
            c_sh, h_sh, b_sh = req(f"{base}/s/{first_run}?t=share-guest-88&focus=audio")
            assert c_sh == 200 and "sbox_session=v1g." in h_sh.get("Set-Cookie", ""), (c_sh, h_sh)
            assert b"og:title" in b_sh and b"og:image" in b_sh and f"#r{first_run:02d}-audio".encode("utf-8") in b_sh
            # Owner opening own share link keeps owner cookie (no Set-Cookie downgrade)
            c_sho, h_sho, _ = req(f"{base}/s/{first_run}?t=share-guest-88", headers={"Cookie": cookie})
            assert c_sho == 200 and "Set-Cookie" not in h_sho, h_sho
            c_cov, h_cov, b_cov = req(f"{base}/s/{first_run}/cover?t=share-guest-88")
            assert c_cov == 200 and len(b_cov) > 100 and h_cov.get("Content-Type", "").startswith("image/"), (c_cov, h_cov)

            # Guest signals: unauth 401, owner ignored, guest IP-deduped reactions + owner sync summary
            assert req(f"{base}/api/guest/signal", "POST", body={"run_number": first_run, "event": "like"})[0] == 401
            c_igo, _, b_igo = req(f"{base}/api/guest/signal", "POST", headers={"Cookie": cookie}, body={"run_number": first_run, "event": "like"})
            assert c_igo == 200 and json.loads(b_igo).get("ignored") == "owner"
            sh_cookie = h_sh.get("Set-Cookie", "").split(";", 1)[0]
            for ev in ("view", "play_audio", "like", "like", "want_more"):
                c_gs, _, b_gs = req(f"{base}/api/guest/signal", "POST", headers={"Cookie": sh_cookie}, body={"run_number": first_run, "event": ev})
                assert c_gs == 200, (ev, c_gs, b_gs)
            g_last = json.loads(b_gs)
            assert g_last["my"]["like"] is True and g_last["my"]["want_more"] is True
            assert g_last["counts"]["likes"] == 1 and g_last["counts"]["want_more"] == 1 and g_last["counts"]["plays"] == 1
            c_un, _, b_un = req(f"{base}/api/guest/signal", "POST", headers={"Cookie": sh_cookie}, body={"run_number": first_run, "event": "unlike"})
            assert c_un == 200 and json.loads(b_un)["my"]["like"] is False and json.loads(b_un)["counts"]["likes"] == 0
            c_gget, _, b_gget = req(f"{base}/api/guest/signals?run={first_run}", headers={"Cookie": sh_cookie})
            gget_j = json.loads(b_gget)
            assert c_gget == 200 and gget_j["counts"]["want_more"] == 1 and "visitors" not in gget_j and "ip" not in b_gget.decode("utf-8")
            assert req(f"{base}/api/sync/guest-signals")[0] == 401
            c_gsync, _, b_gsync = req(f"{base}/api/sync/guest-signals", headers={"Authorization": "Bearer sync-secret-99"})
            gsync_j = json.loads(b_gsync)
            assert c_gsync == 200 and gsync_j["unique_visitors"] == 1 and gsync_j["top_runs"][0]["want_more"] == 1, gsync_j

            # 18. Companion RAG citation diversity: never return 3 identical chunks of the same episode; cross-query caps current episode to 1
            (pub_dir / "vault_rag_bundle.json").write_text(json.dumps({
                "updated_at": "2026-11-29T19:40:00+08:00",
                "model": "BAAI/bge-m3",
                "total_docs": 5,
                "text_docs": 5,
                "visual_docs": 0,
                "docs": [
                    {"id": "r23#c1", "parent_id": "r23", "run_number": 23, "section": "抽卡废片率", "title": "R23｜AI 出图和做视频几乎免费，为什么越做越廉价 · 抽卡废片率", "folder": "00-每日惊喜盒", "group": "box", "tags": ["AI视频", "成本"], "summary": "AI 视频抽卡保留率只有 25%-33%，复杂运镜重试 8 倍以上，真实成片成本高昂。", "type": "note", "media_type": "note"},
                    {"id": "r23#c2", "parent_id": "r23", "run_number": 23, "section": "抽卡废片率", "title": "R23｜AI 出图和做视频几乎免费，为什么越做越廉价 · 抽卡废片率", "folder": "00-每日惊喜盒", "group": "box", "tags": ["AI视频", "成本"], "summary": "同一小节重复段落：AI 视频抽卡保留率 25%-33%，成片成本 120 美元每分钟。", "type": "note", "media_type": "note"},
                    {"id": "r23#c3", "parent_id": "r23", "run_number": 23, "section": "混合管线降本", "title": "R23｜AI 出图和做视频几乎免费，为什么越做越廉价 · 混合管线降本", "folder": "00-每日惊喜盒", "group": "box", "tags": ["AI视频", "LoRA"], "summary": "成熟团队用自训 LoRA 锁首帧加程序化渲染降低 AI 视频成本。", "type": "note", "media_type": "note"},
                    {"id": "leg-1", "title": "独立创作者视频渲染成本复盘", "folder": "01-素材库", "group": "legacy", "tags": ["AI视频", "成本"], "summary": "实测视频生成与云端渲染的单位分钟成本结构与废片控制经验。", "type": "note", "media_type": "note"},
                    {"id": "r18", "run_number": 18, "title": "R18｜AI 干活快 10 倍，为什么返工率更高", "folder": "00-每日惊喜盒", "group": "box", "tags": ["AI", "返工"], "summary": "当生成几乎免费时，真正稀缺的是验收标准和品控成本。", "type": "note", "media_type": "note"},
                ],
            }, ensure_ascii=False), encoding="utf-8")
            c_c1, _, r_c1 = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={"question": "AI视频成本和降本方案是什么？", "run_number": 23, "top_k": 5, "synthesize": False})
            j_c1 = json.loads(r_c1)
            r23_hits = [c for c in j_c1["citations"] if c.get("run_number") == 23]
            r23_secs = [c.get("section") for c in r23_hits]
            assert c_c1 == 200 and len(r23_hits) <= 2 and len(r23_secs) == len(set(r23_secs)), j_c1["citations"]
            assert any(c.get("run_number") != 23 for c in j_c1["citations"]), j_c1["citations"]
            c_c2, _, r_c2 = req(f"{base}/api/ask-vault", "POST", headers={"Cookie": cookie}, body={"question": "第23期AI视频成本和我库里哪些老笔记有关联？", "run_number": 23, "top_k": 5, "synthesize": False})
            j_c2 = json.loads(r_c2)
            r23_cross = [c for c in j_c2["citations"] if c.get("run_number") == 23]
            assert c_c2 == 200 and len(r23_cross) <= 1 and any(c.get("group") == "legacy" for c in j_c2["citations"]), j_c2["citations"]

            # 19. AIHOT radar endpoint (/api/radar/aihot) & cover preservation in slim /api/box
            (pub_dir / "aihot_feed.json").write_text(json.dumps({
                "updated_at": "2026-12-04T22:05:00+08:00",
                "counts": {"aihot_hot": 1, "aihot_item": 1, "other": 0},
                "items": [
                    {"id": "ah-1", "tier": "aihot_hot", "source": "AIHOT", "title": "MiniMax M4 发布", "summary": "3T 参数口径对比", "url": "https://example.com/minimax-m4", "badge": "今日一手 · 12-04", "used_run": 0},
                    {"id": "ah-2", "tier": "aihot_item", "source": "AIHOT", "title": "千问开源 MoE", "summary": "3B 激活参数", "url": "https://example.com/qwen4", "badge": "今日一手 · 12-04", "used_run": 90},
                ],
            }, ensure_ascii=False), encoding="utf-8")
            assert req(f"{base}/api/radar/aihot")[0] == 401
            c_ah_o, h_ah_o, b_ah_o = req(f"{base}/api/radar/aihot", headers={"Cookie": cookie})
            j_ah_o = json.loads(b_ah_o)
            assert c_ah_o == 200 and h_ah_o.get("ETag") and j_ah_o["ok"] is True and len(j_ah_o["items"]) == 2 and j_ah_o["items"][0]["queued"] is False, (j_ah_o, h_ah_o)
            assert req(f"{base}/api/radar/aihot", headers={"Cookie": cookie, "If-None-Match": h_ah_o["ETag"]})[0] == 304
            c_ah_g, _, b_ah_g = req(f"{base}/api/radar/aihot", headers={"Cookie": sh_cookie})
            assert c_ah_g == 200 and len(json.loads(b_ah_g)["items"]) == 2

            # 20. Phase 2 100x perf contracts: slim strip, ?since_ver delta, immutable ?v=, /api/items/batch, ETag 304s, RAG CSR snapshot
            assert all(k not in box["items"][0] for k in ("flashcards", "quiz", "pptx", "pdf", "canvas")), box["items"][0].keys()
            c_bn, h_bn, r_bn = req(f"{base}/api/box", headers={"Cookie": cookie, "Accept-Encoding": "gzip"})
            box_now = json.loads(gzip.decompress(r_bn) if h_bn.get("Content-Encoding") == "gzip" else r_bn)
            assert c_bn == 200 and box_now.get("version") and box_now.get("manifest_ver") and box_now["items"][0].get("detail_ver")
            b_ver, b_mver = box_now["version"], box_now["manifest_ver"]
            c_unc, _, r_unc = req(f"{base}/api/box?since_ver={b_ver}&since_manifest={b_mver}", headers={"Cookie": cookie})
            assert c_unc == 200 and json.loads(r_unc).get("unchanged") is True, r_unc
            # Mutate feedback -> same manifest_ver, new version -> returns lightweight delta instead of full box
            req(f"{base}/api/feedback", "POST", headers={"Cookie": cookie}, body={"run_number": first_run, "rating": "spark", "note": "delta-check"})
            c_del, _, r_del = req(f"{base}/api/box?since_ver={b_ver}&since_manifest={b_mver}", headers={"Cookie": cookie})
            j_del = json.loads(r_del)
            assert c_del == 200 and j_del.get("delta") is True and "items" not in j_del and j_del["feedback"][str(first_run)]["note"] == "delta-check", j_del
            req(f"{base}/api/feedback", "POST", headers={"Cookie": cookie}, body={"run_number": first_run, "rating": "", "note": ""})
            # Immutable item cache when ?v=<detail_ver> matches, plus batch prefetch API (auth + guest filtering)
            dver0 = box["items"][0]["detail_ver"]
            c_imm, h_imm, r_imm = req(f"{base}/api/item/{first_run}?v={dver0}", headers={"Cookie": cookie, "Accept-Encoding": "gzip"})
            assert c_imm == 200 and "immutable" in h_imm.get("Cache-Control", ""), h_imm
            j_imm = json.loads(gzip.decompress(r_imm) if h_imm.get("Content-Encoding") == "gzip" else r_imm)
            assert j_imm.get("detail_ver") == dver0 and "canvas" in j_imm and "quiz" in j_imm and "flashcards" in j_imm
            assert req(f"{base}/api/items/batch?runs={first_run}")[0] == 401
            c_bat, h_bat, r_bat = req(f"{base}/api/items/batch?runs={first_run},{first_run},999", headers={"Cookie": cookie, "Accept-Encoding": "gzip"})
            j_bat = json.loads(gzip.decompress(r_bat) if h_bat.get("Content-Encoding") == "gzip" else r_bat)
            assert c_bat == 200 and j_bat["ok"] is True and str(first_run) in j_bat["items"] and "999" not in j_bat["items"], j_bat
            assert req(f"{base}/api/items/batch?runs={first_run},{first_run},999", headers={"Cookie": cookie, "If-None-Match": h_bat["ETag"]})[0] == 304
            # ETag 304 on /api/spark/inbox, /api/ask-vault/meta, /api/deep-jobs, /api/anthology/export, /sw.js gzip
            for ep in ("/api/spark/inbox", "/api/ask-vault/meta", "/api/deep-jobs", "/api/anthology/export"):
                c_e, h_e, _ = req(f"{base}{ep}", headers={"Cookie": cookie, "Accept-Encoding": "gzip"})
                assert c_e == 200 and h_e.get("ETag"), (ep, c_e, h_e)
                assert req(f"{base}{ep}", headers={"Cookie": cookie, "If-None-Match": h_e["ETag"]})[0] == 304, ep
            c_sw, h_sw, _ = req(f"{base}/sw.js", headers={"Accept-Encoding": "gzip"})
            assert c_sw == 200 and h_sw.get("Content-Encoding") == "gzip" and h_sw.get("Service-Worker-Allowed") == "/", h_sw
            # RAG CSR snapshot round-trip (zero-dependency .npz save/load)
            import rag_store as _rs
            snap_dir = data_dir / "_snap_test"
            _rs.save_csr_snapshot(snap_dir, thin_idx, ("snap_sig",))
            loaded_snap = _rs.load_csr_snapshot(snap_dir / "vault_rag_csr.npz", snap_dir / "vault_rag_meta.json", expect_sig=("snap_sig",))
            assert loaded_snap and len(loaded_snap["docs"]) == len(thin_idx["docs"])
            snap_hits = _ri.retrieve(loaded_snap, "跑步力量训练降伤风险", top_k=3, media_type="all")
            assert snap_hits and snap_hits[0]["id"] == "n_rich", snap_hits

            print("ALL_SERVER_TESTS_PASSED")
            return 0
        finally:
            proc.terminate()
            proc.wait(timeout=5)


if __name__ == "__main__":
    sys.exit(main())
