#!/usr/bin/env python3
"""
vertex_writer.py: Google Vertex AI (gemini-4-neon) editorial article & metadata writer
for Inspiration Box. Codex handles research/verification/orchestration; Vertex AI
gemini-4-neon crafts the final shareable Chinese editorial prose, headlines, and
bespoke 16:9 cover prompt strictly grounded in verified inputs.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_PROJECT = os.environ.get("VERTEX_PROJECT", "YOUR_GCP_PROJECT_ID")
DEFAULT_MODEL = os.environ.get("VERTEX_WRITER_MODEL", "gemini-4-neon")
DEFAULT_LOCATION = os.environ.get("VERTEX_WRITER_LOCATION", "global")
DEFAULT_THINKING_LEVEL = os.environ.get("VERTEX_WRITER_THINKING", "MEDIUM")
VERTEX_POOL_FILE = Path(os.environ.get("VERTEX_POOL_FILE", "/etc/h3-studio/vertex-pool.json"))
KIT_DIR = Path(os.environ.get("ULTRA_KIT_HOME", "/var/lib/ultra-runner"))
USAGE_LOG = KIT_DIR / "vertex_writer_usage.jsonl"

# Vertex AI global standard pricing for gemini-4-neon (USD per 1M tokens)
PRICE_INPUT_PER_M = 3.00
PRICE_CACHED_PER_M = 0.15
PRICE_OUTPUT_PER_M = 15.00

EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")

EDITORIAL_SYSTEM_PROMPT = """你是「灵感盒（example.com/box）」的首席中文科技与商业专栏主编。
读者是资深互联网/AI 从业者，并希望挑出真正有趣、能学到东西的文章直接转发给朋友或同事看。

必须严格遵守以下写作铁律：
1. 【严格忠于事实】所有数据、价格、实验结果、链接、文件清单和产品规格，必须严格来自用户提供的「一手资料包 / NotebookLM 问答 / 实测日志」。绝不编造任何未出现在资料包中的数字、基准、日期、引用或链接；凡资料包里未验证或假设的推算，必须明确标注为“假设/估算”。
2. 【标题必须一眼看懂且想点开】禁止谜语人、禁止先抛晦涩小数字再藏主角。标题必须先点明核心大主角（公司/产品/模型/技术场景）+ 反常识结论或真实痛点，让外行朋友看到标题也立刻懂在讲什么、想点开看。
3. 【行文质感与关注重心】聚焦前沿新新闻资讯与可直接落地的实操应用/工作流/算账，珍惜读者时间与注意力，拒绝枯燥论文味与低价值工程琐碎。像《经济学人》/《晚点 LatePost》/ 资深工程师写给同行的复盘备忘录：克制、犀利、有画面感、少废话。严禁强行硬造脱离一手资料的假设算术题（例如杜撰未出现在资料里的外包报价或按假设时薪折算每天省多少秒）；只引用资料包里真实可核实的数字、定价或公开案例。拒绝 AI 腔（严禁“总而言之/综上所述/赋能/抓手/重塑/让我们一起/不可否认”等套话）、严禁任何 emoji、严禁 LaTeX 数学公式源码（`$`、`\\frac` 等，用自然中文表达）。凡提及自家创意/制片工作台，统一写「飞幕」（严禁写「飞木」）。
4. 【结构清晰可实操】正文使用简体中文 Markdown，长度控制在 3200 至 5500 汉字，必须包含：
   - `## 拿来就能用（一页动作包）`：适用场景、什么情况别用、3 到 4 条可直接执行的步骤（保留资料包里原有的真实下载链接或文档链接，不要编造或删除有效链接）。
   - 核心拆解章节（2 到 4 个有信息量的 `##` 二级标题，不用空泛模板名）：用清晰对照表与通俗类比讲透“为什么反常识 / 真实账怎么算 / 坑在哪”。
   - 保留所有重要的实证数据与一手来源说明，语言流畅自然，读起来像真人主编亲笔写成。
5. 【输出格式】先输出一个 ```json ... ``` 元数据块，紧接着输出完整正文 Markdown（正文不要重复一级 `# 标题`，从第一个 `##` 开始）：
```json
{
  "title": "完整主标题（20-34字，点明主角+反常识洞察，可转发）",
  "short_title": "卡片短标题（<=22汉字，一眼看懂核心主题与钩子）",
  "for_you_one": "一句话看点（<=60汉字，具体说明拆解了什么+附带什么可转发工具）",
  "summary": "摘要（<=120汉字，含核心事实与关键数字）",
  "cover_prompt_en": "Bespoke 16:9 daylight Kinfolk/Monocle/Economist physical still-life or architectural diorama visual metaphor for this exact story, crisp sunlight, warm travertine/alabaster & forest-green accents, zero text, zero letters, zero numbers, zero UI screenshots"
}
```
"""


def _find_adc_file() -> Path:
    cands = [
        os.environ.get("ULTRA1_ADC_PATH", ""),
        os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", ""),
        "/etc/ultra-cloud/ultra1-adc.json",
        str(Path.home() / ".config/gcloud-ultra1/application_default_credentials.json"),
    ]
    for c in cands:
        if c and Path(c).expanduser().is_file():
            return Path(c).expanduser()
    raise RuntimeError("Missing GCP ADC JSON (checked ULTRA1_ADC_PATH / /etc/ultra-cloud/ultra1-adc.json)")


def get_access_token() -> str:
    adc_path = _find_adc_file()
    adc = json.loads(adc_path.read_text(encoding="utf-8"))
    payload = urllib.parse.urlencode({
        "client_id": adc["client_id"],
        "client_secret": adc["client_secret"],
        "refresh_token": adc["refresh_token"],
        "grant_type": "refresh_token",
    }).encode("utf-8")
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=payload, method="POST")
    with urllib.request.urlopen(req, timeout=25) as r:
        resp = json.loads(r.read().decode("utf-8"))
    tok = str(resp.get("access_token") or "")
    if not tok:
        raise RuntimeError("OAuth token refresh returned empty access_token")
    return tok


def _build_vertex_targets(primary_project: str) -> list[dict]:
    """Build ordered Vertex AI auth targets: dual pool (/etc/h3-studio/vertex-pool.json) + ADC fallback."""
    targets: list[dict] = []
    seen: set[tuple[str, str]] = set()
    if VERTEX_POOL_FILE.is_file():
        try:
            pool = json.loads(VERTEX_POOL_FILE.read_text(encoding="utf-8"))
            if isinstance(pool, list):
                for entry in pool:
                    if not isinstance(entry, dict):
                        continue
                    proj = str(entry.get("project") or "").strip()
                    kf = str(entry.get("api_key_file") or "").strip()
                    if proj and kf:
                        kp = Path(kf) if Path(kf).is_absolute() else (VERTEX_POOL_FILE.parent / kf)
                        if kp.is_file():
                            key = kp.read_text(encoding="utf-8").strip()
                            if key and (proj, "apikey") not in seen:
                                seen.add((proj, "apikey"))
                                targets.append({"label": str(entry.get("label") or proj), "project": proj, "mode": "apikey", "key": key})
        except Exception:
            pass
    try:
        _find_adc_file()
        if (primary_project, "adc") not in seen:
            seen.add((primary_project, "adc"))
            targets.append({"label": f"adc:{primary_project}", "project": primary_project, "mode": "adc"})
    except RuntimeError:
        pass
    if not targets:
        raise RuntimeError("No Vertex AI credentials available (checked vertex-pool.json and ADC)")
    return targets


def call_vertex_gemini(
    user_prompt: str,
    *,
    system_prompt: str = EDITORIAL_SYSTEM_PROMPT,
    model: str = DEFAULT_MODEL,
    project: str = DEFAULT_PROJECT,
    location: str = DEFAULT_LOCATION,
    thinking_level: str = DEFAULT_THINKING_LEVEL,
    max_output_tokens: int = 16384,
    temperature: float = 0.7,
    timeout: int = 240,
) -> tuple[str, dict]:
    base = "https://aiplatform.googleapis.com" if location == "global" else f"https://{location}-aiplatform.googleapis.com"
    gen_cfg: dict = {
        "maxOutputTokens": max_output_tokens,
        "temperature": temperature,
    }
    if thinking_level:
        gen_cfg["thinkingConfig"] = {"thinkingLevel": thinking_level.upper()}
    body = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": gen_cfg,
    }
    raw_body = json.dumps(body, ensure_ascii=False).encode("utf-8")
    targets = _build_vertex_targets(project)
    backoffs = [5, 12, 24, 45, 75]
    last_err = ""
    t0 = time.monotonic()
    total_attempts = 0

    for round_idx in range(len(backoffs) + 1):
        round_transient = False
        for tgt in targets:
            total_attempts += 1
            proj_i = tgt["project"]
            url = f"{base}/v1/projects/{proj_i}/locations/{location}/publishers/google/models/{model}:generateContent"
            hdrs = {"Content-Type": "application/json"}
            if tgt["mode"] == "apikey":
                url = f"{url}?key={urllib.parse.quote(tgt['key'], safe='')}"
            else:
                tok = get_access_token()
                hdrs["Authorization"] = f"Bearer {tok}"
                hdrs["x-goog-user-project"] = proj_i
            req = urllib.request.Request(url, data=raw_body, headers=hdrs, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    resp = json.loads(r.read().decode("utf-8"))
                parts = (resp.get("candidates") or [{}])[0].get("content", {}).get("parts") or []
                text = "".join(str(p.get("text") or "") for p in parts if not p.get("thought"))
                usage = resp.get("usageMetadata") or {}
                usage["_elapsed_sec"] = round(time.monotonic() - t0, 2)
                usage["_model"] = model
                usage["_project"] = proj_i
                usage["_label"] = tgt["label"]
                usage["_attempts"] = total_attempts
                return text.strip(), usage
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="ignore")[:400]
                last_err = f"Vertex HTTP {exc.code} ({tgt['label']}): {detail}"
                if exc.code in (429, 500, 502, 503, 504):
                    round_transient = True
                    print(f"[vertex-writer] transient HTTP {exc.code} on {tgt['label']}, failing over...", file=sys.stderr, flush=True)
                    continue
                raise RuntimeError(last_err) from exc
            except urllib.error.URLError as exc:
                last_err = f"Vertex network error ({tgt['label']}): {exc.reason}"
                round_transient = True
                continue
        if round_transient and round_idx < len(backoffs):
            wait_s = backoffs[round_idx] + random.uniform(0.5, 2.5)
            print(f"[vertex-writer] all {len(targets)} Vertex targets busy (round {round_idx + 1}), sleeping {wait_s:.1f}s...", file=sys.stderr, flush=True)
            time.sleep(wait_s)
            continue
        break
    raise RuntimeError(last_err or "Vertex AI request failed")


def parse_editorial_output(raw_text: str) -> tuple[dict, str]:
    cleaned = EMOJI_RE.sub("", raw_text).strip()
    m = re.match(r"^```(?:json)?\s*\n(\{[\s\S]*?\})\s*\n```\s*\n*", cleaned)
    meta: dict = {}
    body = cleaned
    if m:
        try:
            meta = json.loads(m.group(1))
            body = cleaned[m.end():].strip()
        except Exception:
            meta = {}
    # Strip accidental top-level H1 if duplicated
    body = re.sub(r"^#\s+[^\n]+\n+", "", body, count=1).strip()
    return meta, body


def record_usage(run_num: int, mode: str, usage: dict) -> float:
    prompt_t = int(usage.get("promptTokenCount") or 0)
    cached_t = int(usage.get("cachedContentTokenCount") or 0)
    uncached_t = max(0, prompt_t - cached_t)
    cand_t = int(usage.get("candidatesTokenCount") or 0)
    thought_t = int(usage.get("thoughtsTokenCount") or 0)
    bill_out = cand_t + thought_t
    cost_usd = (
        uncached_t * PRICE_INPUT_PER_M
        + cached_t * PRICE_CACHED_PER_M
        + bill_out * PRICE_OUTPUT_PER_M
    ) / 1_000_000.0
    row = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "run_number": run_num,
        "mode": mode,
        "project": usage.get("_project", ""),
        "label": usage.get("_label", ""),
        "model": usage.get("_model", DEFAULT_MODEL),
        "prompt_tokens": prompt_t,
        "cached_tokens": cached_t,
        "output_tokens": cand_t,
        "thought_tokens": thought_t,
        "elapsed_sec": usage.get("_elapsed_sec", 0.0),
        "attempts": usage.get("_attempts", 1),
        "est_cost_usd": round(cost_usd, 5),
    }
    try:
        USAGE_LOG.parent.mkdir(parents=True, exist_ok=True)
        with USAGE_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return cost_usd


def load_dossier(brief_path: str | None, draft_path: str | None, sources: list[str], max_chars: int = 110_000) -> str:
    chunks: list[str] = []
    used = 0

    def _add(label: str, path_str: str, cap: int) -> None:
        nonlocal used
        p = Path(path_str).expanduser()
        if not p.is_file():
            return
        txt = p.read_text(encoding="utf-8", errors="replace").strip()
        if not txt:
            return
        rem = max(0, min(cap, max_chars - used))
        if rem < 200:
            return
        if len(txt) > rem:
            txt = txt[:rem] + "\n...[truncated]"
        chunks.append(f"=== {label}: {p.name} ===\n{txt}")
        used += len(txt)

    if brief_path:
        _add("EDITORIAL BRIEF", brief_path, 35_000)
    if draft_path:
        _add("EXISTING DRAFT TO ELEVATE (PRESERVE ALL VERIFIED FACTS & LINKS)", draft_path, 45_000)
    for idx, sp in enumerate(sources, 1):
        _add(f"VERIFIED SOURCE {idx}", sp, 25_000)
    return "\n\n".join(chunks)


def main() -> int:
    ap = argparse.ArgumentParser(description="Vertex AI gemini-4-neon editorial writer for Inspiration Box")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_test = sub.add_parser("test", help="Smoke-test Vertex AI gemini-4-neon connectivity")
    p_test.add_argument("--model", default=DEFAULT_MODEL)
    p_test.add_argument("--thinking", default="LOW")

    for name in ("write", "polish"):
        p = sub.add_parser(name, help=f"{name.title()} episode article via Vertex AI gemini-4-neon")
        p.add_argument("--run", type=int, default=0, help="Episode run number for usage ledger")
        p.add_argument("--brief", help="Path to structured research brief / facts markdown")
        p.add_argument("--draft", help="Path to existing draft markdown (for polish mode)")
        p.add_argument("--source", action="append", default=[], help="Additional verified source/log files (repeatable)")
        p.add_argument("--out", required=True, help="Output path for clean Markdown article body")
        p.add_argument("--meta-out", help="Optional output path for extracted JSON metadata (title/short_title/summary/cover_prompt_en)")
        p.add_argument("--model", default=DEFAULT_MODEL)
        p.add_argument("--thinking", default=DEFAULT_THINKING_LEVEL, choices=["LOW", "MEDIUM", "HIGH"])
        p.add_argument("--max-tokens", type=int, default=16384)

    args = ap.parse_args()
    if args.cmd == "test":
        txt, usage = call_vertex_gemini(
            "请用两句简洁中文回复，确认 Vertex AI Gemini 4 Neon 专栏写作引擎已就绪。",
            system_prompt="你是简洁的技术助手，严禁使用 emoji。",
            model=args.model,
            thinking_level=args.thinking,
            max_output_tokens=1024,
        )
        cost = record_usage(0, "test", usage)
        print(json.dumps({"ok": True, "model": args.model, "text": txt, "usage": usage, "est_cost_usd": round(cost, 5)}, ensure_ascii=False, indent=2))
        return 0

    dossier = load_dossier(args.brief, args.draft, args.source)
    if not dossier:
        print("Error: no readable input files provided (--brief / --draft / --source)", file=sys.stderr)
        return 2

    if args.cmd == "polish":
        instruction = (
            f"请作为主编，基于以下第 R{args.run:02d} 期已核实的草稿与一手资料，进行深度重写与升级："
            "保留所有真实核验数字、实测结论、真实链接与动作清单（绝不丢链接、绝不篡改或编造数据），"
            "彻底消除生硬翻译腔与机器报告感，重拟一眼看懂且愿意转发给朋友的标题与高质感正文。"
        )
    else:
        instruction = (
            f"请作为主编，严格依据以下第 R{args.run:02d} 期已核实的一手资料包、NotebookLM 问答与实测记录，"
            "撰写本期「灵感盒」完整中文专栏文章与元数据块。所有数字和链接必须 100% 源自下方材料。"
        )

    prompt = f"{instruction}\n\n{dossier}"
    raw_text, usage = call_vertex_gemini(
        prompt,
        model=args.model,
        thinking_level=args.thinking,
        max_output_tokens=args.max_tokens,
    )
    meta, body = parse_editorial_output(raw_text)
    if len(body) < 400:
        raise RuntimeError(f"Vertex writer returned unexpectedly short body ({len(body)} chars)")

    out_p = Path(args.out).expanduser()
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(body + "\n", encoding="utf-8")

    if args.meta_out:
        mp = Path(args.meta_out).expanduser()
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    cost = record_usage(args.run, args.cmd, usage)
    zh_chars = sum(1 for c in body if "\u4e00" <= c <= "\u9fff")
    summary = {
        "ok": True,
        "run": args.run,
        "mode": args.cmd,
        "model": args.model,
        "zh_chars": zh_chars,
        "out": str(out_p),
        "meta_out": args.meta_out or "",
        "title": meta.get("title", ""),
        "short_title": meta.get("short_title", ""),
        "prompt_tokens": usage.get("promptTokenCount", 0),
        "output_tokens": usage.get("candidatesTokenCount", 0),
        "thought_tokens": usage.get("thoughtsTokenCount", 0),
        "elapsed_sec": usage.get("_elapsed_sec", 0.0),
        "est_cost_usd": round(cost, 5),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
