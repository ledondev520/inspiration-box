#!/usr/bin/env python3
"""
colab_vlm_judge.py — Colab GPU 免门禁 Qwen2.5-VL-7B-Instruct 视觉质检裁判与 Obsidian 历史图库语义入库 CLI。
所有重算力在 Colab GPU（L4 / A100）运行，走隔离 ADC 与临时配置，try/finally 自动释放 VM。
"""
import argparse, datetime, json, os, re, shutil, subprocess, sys, tempfile, time, zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import colab_oss_lab as lab

VAULT_ROOT = os.path.expanduser("~/Library/Mobile Documents/iCloud~md~obsidian/Documents/MyObsidianVault")
BOX_CHARTS = os.path.join(VAULT_ROOT, "00-每日惊喜盒", "图卡")
VLM_OUT_DIR = os.path.expanduser("~/.ultra-kit/colab_vlm_out")
DEFAULT_VISUAL_INDEX = os.path.join(VLM_OUT_DIR, "vault_visual_index.json")
DEFAULT_JUDGE_SCORES = os.path.join(VLM_OUT_DIR, "vlm_judge_scores.json")
DEFAULT_VLM_REPORT = os.path.join(VAULT_ROOT, "00-每日惊喜盒", "素材", "colab-vlm-visual-index-report.md")
DEFAULT_VLM_DRIVE = "gdrive:ai-workspace/colab-oss-lab/vlm/"

PRIVACY_BLACKLIST = (
    "password", "passwd", "secret", "token", "apikey", "api_key", "api-key", "credential", "cookie",
    "invoice", "receipt", "bill", "bank", "credit", "idcard", "passport", "license", "selfie", "private",
    "密码", "密钥", "账单", "发票", "银行", "证件", "身份证", "隐私", "私密", "自拍", "付款", "转账", "工资",
)
ALLOWED_FOLDERS = ("00-每日惊喜盒", "00-Inbox", "80-附件")

REMOTE_VLM_SCRIPT = r"""
import gc, importlib.util, json, os, re, subprocess, sys, time, zipfile
cfg = json.load(open("/content/vlm_config.json", encoding="utf-8"))
OUT_PATH = "/content/vlm_out.json"
need = [p for p in ("qwen_vl_utils", "accelerate", "transformers", "PIL") if importlib.util.find_spec("PIL" if p == "PIL" else p) is None]
pkgs = [{"PIL": "pillow", "qwen_vl_utils": "qwen-vl-utils"}.get(p, p) for p in need]
if pkgs:
    print(f"[REMOTE-VLM] Installing missing packages: {pkgs}", flush=True)
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q"] + pkgs, stdout=subprocess.DEVNULL)

import torch
from PIL import Image
from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration

assert torch.cuda.is_available(), "CUDA GPU not available"
props = torch.cuda.get_device_properties(0)
gpu_info = {"gpu_name": props.name, "vram_total_gb": round(props.total_memory / 1024**3, 2), "bf16": bool(torch.cuda.is_bf16_supported())}
print(f"[REMOTE-VLM] GPU={gpu_info['gpu_name']} VRAM={gpu_info['vram_total_gb']}GB", flush=True)

img_dir = "/content/vlm_imgs"
os.makedirs(img_dir, exist_ok=True)
with zipfile.ZipFile("/content/vlm_imgs.zip", "r") as zf:
    zf.extractall(img_dir)

model_id = cfg.get("model_id", "Qwen/Qwen2.5-VL-7B-Instruct")
dtype = torch.bfloat16 if gpu_info["bf16"] else torch.float16
torch.cuda.empty_cache(); torch.cuda.reset_peak_memory_stats()
t0 = time.perf_counter()
processor = AutoProcessor.from_pretrained(model_id, min_pixels=256 * 28 * 28, max_pixels=640 * 28 * 28)
model = Qwen2_5_VLForConditionalGeneration.from_pretrained(model_id, dtype=dtype, device_map={"": 0}).eval()
load_sec = round(time.perf_counter() - t0, 2)
print(f"[REMOTE-VLM] Loaded {model_id} in {load_sec}s, VRAM={torch.cuda.memory_allocated()/1024**3:.2f}GB", flush=True)

def ask_vlm(img_path, prompt_text, max_new_tokens=280):
    img = Image.open(img_path).convert("RGB")
    msgs = [{"role": "user", "content": [{"type": "image", "image": img}, {"type": "text", "text": prompt_text}]}]
    text = processor.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    inputs = processor(text=[text], images=[img], padding=True, return_tensors="pt").to("cuda")
    torch.cuda.synchronize(); ts = time.perf_counter()
    with torch.inference_mode():
        out_ids = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)
    torch.cuda.synchronize(); dt = round(time.perf_counter() - ts, 2)
    trimmed = [o[len(i):] for i, o in zip(inputs.input_ids, out_ids)]
    ans = processor.batch_decode(trimmed, skip_special_tokens=True)[0].strip()
    return ans, dt

def parse_json_obj(txt):
    s = txt.strip()
    for cand in (s, *(m.group(1) for m in [re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, flags=re.S)] if m)):
        try:
            o = json.loads(cand)
            if isinstance(o, dict): return o
        except Exception:
            pass
    a, b = s.find("{"), s.rfind("}")
    if a != -1 and b > a:
        try:
            o = json.loads(s[a:b+1])
            if isinstance(o, dict): return o
        except Exception:
            pass
    return None

out = {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"), "gpu": gpu_info, "model_id": model_id,
       "load_sec": load_sec, "indexed": [], "judged": []}

INDEX_PROMPT = (
    "你是知识库视觉索引专家。请仔细阅读这张知识图卡/信息图/文章配图，严格仅输出一个合法 JSON 对象（不要 Markdown 代码块、不要 emoji、不要 LaTeX）：\n"
    '{"title_guess": "15字以内概括图片主题", "summary": "80到150字简体中文大白话摘要，提取核心观点与逻辑", '
    '"key_numbers": ["图片里出现的关键数字或指标，无则空数组"], "tags": ["3到6个中文检索关键词"], "visual_type": "信息图/幻灯片/数据图表/文章配图/视觉海报"}'
)
for i, item in enumerate(cfg.get("index_items", []), 1):
    fp = os.path.join(img_dir, item["zip_name"])
    raw_txt, dt = ask_vlm(fp, INDEX_PROMPT, max_new_tokens=300)
    parsed = parse_json_obj(raw_txt) or {}
    out["indexed"].append({
        **item, "infer_sec": dt, "raw_text": raw_txt,
        "title_guess": str(parsed.get("title_guess") or item["stem"])[:40],
        "summary": str(parsed.get("summary") or raw_txt[:180]).strip(),
        "key_numbers": parsed.get("key_numbers") if isinstance(parsed.get("key_numbers"), list) else [],
        "tags": parsed.get("tags") if isinstance(parsed.get("tags"), list) else [],
        "visual_type": str(parsed.get("visual_type") or "知识图卡"),
    })
    print(f"[REMOTE-VLM] INDEX {i}/{len(cfg.get('index_items', []))} {item['zip_name']} ({dt}s) -> {out['indexed'][-1]['title_guess'][:24]}", flush=True)
    if i % 10 == 0:
        json.dump(out, open(OUT_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

JUDGE_PROMPT = (
    "你是严苛的杂志视觉美术总监与信息设计裁判。请按 1-10 分（支持 0.5 分精度）评审这张白天杂志风样张/对比图，严格仅输出合法 JSON（禁 emoji、禁 LaTeX）：\n"
    '{"composition": 数字, "daylight_feel": 数字, "no_garble": 数字, "clarity": 数字, "overall_score": 数字, "comment": "45字以内大白话犀利简评，指出亮点与可改进处"}'
)
for j, item in enumerate(cfg.get("judge_items", []), 1):
    fp = os.path.join(img_dir, item["zip_name"])
    raw_txt, dt = ask_vlm(fp, JUDGE_PROMPT, max_new_tokens=220)
    parsed = parse_json_obj(raw_txt) or {}
    def _sc(k, default=8.0):
        try: return round(max(1.0, min(10.0, float(parsed.get(k, default)))), 1)
        except Exception: return default
    comp, day, nog, clar = _sc("composition"), _sc("daylight_feel"), _sc("no_garble"), _sc("clarity")
    ov = _sc("overall_score", round((comp + day + nog + clar) / 4.0, 1))
    out["judged"].append({
        **item, "infer_sec": dt, "composition": comp, "daylight_feel": day, "no_garble": nog,
        "clarity": clar, "overall_score": ov, "comment": str(parsed.get("comment") or raw_txt[:90]).strip(),
    })
    print(f"[REMOTE-VLM] JUDGE {j}/{len(cfg.get('judge_items', []))} {item['file']} overall={ov} ({dt}s)", flush=True)

out["peak_vram_gb"] = round(torch.cuda.max_memory_allocated() / 1024**3, 2)
json.dump(out, open(OUT_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(f"[REMOTE-VLM] DONE peak_vram={out['peak_vram_gb']}GB", flush=True)
"""


def _strip_forbidden(text: str) -> str:
    text = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", "", text or "")
    text = re.sub(r"\\(?:frac|text|sqrt|sum|times|approx)\b", "", text)
    return text.replace("$", "").strip()


def select_vault_knowledge_images(vault_root: str = VAULT_ROOT, max_images: int = 50) -> tuple:
    """严格按目录与文件名黑名单筛选纯知识类图卡/信息图/文章配图，返回 (selected, stats)。"""
    candidates = {"box": [], "inbox": [], "poster": []}
    excluded_privacy = excluded_small = total_scanned = 0
    for root, dirs, files in os.walk(vault_root):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in sorted(files):
            if not fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                continue
            total_scanned += 1
            fp = os.path.join(root, fn)
            rel = os.path.relpath(fp, vault_root)
            top = rel.split(os.sep)[0]
            low = rel.lower()
            if top not in ALLOWED_FOLDERS or any(b in low for b in PRIVACY_BLACKLIST):
                excluded_privacy += 1
                continue
            sz = os.path.getsize(fp)
            if sz < 55_000:
                excluded_small += 1
                continue
            entry = {"abs_path": fp, "rel_path": rel, "folder": top, "stem": os.path.splitext(fn)[0], "size_kb": sz // 1024}
            if top == "00-每日惊喜盒":
                # 优先信息图、压测图与代表性幻灯片（每期最多挑 2 张避免同质）
                if any(k in fn for k in ("信息图", "eval-", "lora-ab", "R10-NanoBanana", "幻灯片第1页")):
                    candidates["box"].append(entry)
            elif top == "00-Inbox":
                candidates["inbox"].append(entry)
            elif top == "80-附件" and "海报图片" in rel:
                candidates["poster"].append(entry)

    # Balanced selection: ~26 box infographics/charts + ~19 diverse inbox article figures + ~5 posters = 50
    sel = []
    sel.extend(candidates["box"][:26])
    # Pick at most 2 images per inbox article folder for maximum knowledge breadth
    seen_art = {}
    for e in candidates["inbox"]:
        parts = e["rel_path"].split(os.sep)
        art = parts[2] if len(parts) > 2 else parts[1]
        if seen_art.get(art, 0) < 2 and len(sel) < max_images - min(5, len(candidates["poster"])):
            seen_art[art] = seen_art.get(art, 0) + 1
            sel.append(e)
    sel.extend(candidates["poster"][: max(0, max_images - len(sel))])
    sel = sel[:max_images]
    stats = {"total_scanned": total_scanned, "excluded_privacy": excluded_privacy, "excluded_small": excluded_small,
             "selected_count": len(sel), "by_folder": {k: sum(1 for x in sel if x["folder"] == k) for k in ALLOWED_FOLDERS}}
    return sel, stats


def collect_judge_targets(chart_dir: str = BOX_CHARTS) -> list:
    targets = []
    for fn in sorted(os.listdir(chart_dir)):
        if fn.startswith("colab-oss-visual-") and fn.endswith((".png", ".jpg")):
            targets.append({"abs_path": os.path.join(chart_dir, fn), "file": fn, "title": os.path.splitext(fn)[0]})
    lora_ab = os.path.join(chart_dir, "colab-oss-lora-ab-compare.png")
    if os.path.exists(lora_ab):
        targets.append({"abs_path": lora_ab, "file": "colab-oss-lora-ab-compare.png", "title": "A100 自训 SDXL LoRA 同种子 A/B 对比图"})
    return targets


def pack_resized_zip(items: list, zip_path: str, max_side: int = 896) -> None:
    """用 uv + pillow 把选中图片统一压到 <=896px RGB JPEG 打成轻量 zip 极速上传 Colab。"""
    manifest = [{"abs_path": it["abs_path"], "zip_name": it["zip_name"]} for it in items]
    mf = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump(manifest, mf, ensure_ascii=False); mf.close()
    code = (
        "import json, io, zipfile; from PIL import Image\n"
        f"items = json.load(open({mf.name!r}, encoding='utf-8'))\n"
        f"with zipfile.ZipFile({zip_path!r}, 'w', zipfile.ZIP_DEFLATED) as zf:\n"
        "    for it in items:\n"
        "        im = Image.open(it['abs_path']).convert('RGB')\n"
        f"        im.thumbnail(({max_side}, {max_side}), Image.Resampling.LANCZOS)\n"
        "        buf = io.BytesIO(); im.save(buf, format='JPEG', quality=84)\n"
        "        zf.writestr(it['zip_name'], buf.getvalue())\n"
    )
    try:
        try:
            import PIL  # noqa: F401
            exec(code, {})
        except ImportError:
            subprocess.run(["uv", "run", "--with", "pillow", "python3", "-c", code], check=True)
    finally:
        if os.path.exists(mf.name): os.unlink(mf.name)


def build_vlm_report_md(index_data: dict, judge_data: dict) -> str:
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    gpu = (index_data or {}).get("gpu", {})
    items = (index_data or {}).get("items", [])
    judged = (judge_data or {}).get("scores", [])
    lines = [
        "# Qwen2.5-VL-7B 历史知识图库视觉索引与自动质检裁判报告", "",
        f"- 实测时间：{now_str}",
        f"- 硬件与模型：`{gpu.get('gpu_name', 'Colab GPU')}` + `{(index_data or {}).get('model_id', 'Qwen/Qwen2.5-VL-7B-Instruct')}`（峰值显存 `{(index_data or {}).get('peak_vram_gb', 0)} GB`）",
        f"- 隐私安全筛选：全库共扫描 `{(index_data or {}).get('filter_stats', {}).get('total_scanned', 0)}` 张图片，严格黑名单排除 `{(index_data or {}).get('filter_stats', {}).get('excluded_privacy', 0)}` 张潜在非知识/敏感路径图与 `{(index_data or {}).get('filter_stats', {}).get('excluded_small', 0)}` 张小图标，精选入库 **{len(items)} 张纯知识图卡与文章配图**。",
        f"- 云端归档：`{DEFAULT_VLM_DRIVE}`", "",
    ]
    if judged:
        avg_ov = round(sum(x["overall_score"] for x in judged) / len(judged), 2)
        lines += [
            "## 一、开源视觉样张与 LoRA A/B 对比图 VLM 自动裁判榜单", "",
            f"自动裁判对 {len(judged)} 张开源视觉成果逐张打分（1–10 分，均分 **{avg_ov}**）：", "",
            "| 图片文件 | 综合分 | 构图 | 白天质感 | 无乱码 | 清晰度 | VLM 简评 |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
        for x in sorted(judged, key=lambda r: r["overall_score"], reverse=True):
            lines.append(f"| {x['file']} | **{x['overall_score']}** | {x['composition']} | {x['daylight_feel']} | {x['no_garble']} | {x['clarity']} | {_strip_forbidden(x['comment']).replace('|', '/')} |")
        lines.append("")

    lines += ["## 二、历史知识图库视觉语义索引精选（已并入全库问答检索包）", ""]
    for idx, it in enumerate(items, 1):
        nums = "、".join(str(n) for n in it.get("key_numbers", [])[:5]) or "无显式数字"
        tags = " / ".join(str(t) for t in it.get("tags", [])[:5])
        lines += [
            f"### {idx:02d}. {_strip_forbidden(it['title_guess'])}",
            f"- 来源路径：`{it['rel_path']}`（类别：{it.get('visual_type', '知识图卡')}）",
            f"- 关键词：{tags}",
            f"- 关键数字：{nums}",
            f"- 视觉摘要：{_strip_forbidden(it['summary'])}", "",
        ]
    return "\n".join(lines)


def run_vlm_pipeline(args, do_index: bool, do_judge: bool):
    os.makedirs(VLM_OUT_DIR, exist_ok=True)
    index_items, filter_stats = ([], {})
    if do_index:
        raw_sel, filter_stats = select_vault_knowledge_images(args.vault_root, args.max_images)
        for i, it in enumerate(raw_sel, 1):
            index_items.append({**it, "zip_name": f"idx_{i:03d}.jpg"})
    judge_items = []
    if do_judge:
        for j, it in enumerate(collect_judge_targets(args.chart_dir), 1):
            judge_items.append({**it, "zip_name": f"jdg_{j:02d}.jpg"})

    if args.dry_run:
        print(f"[DRY-RUN] GPU={args.gpu} index={len(index_items)} judge={len(judge_items)} stats={filter_stats}")
        return

    all_pack = index_items + judge_items
    zip_file = tempfile.NamedTemporaryFile(suffix=".zip", delete=False).name
    cfg_file = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    script_file = tempfile.NamedTemporaryFile("w", suffix=".py", delete=False)
    raw_out_path = os.path.join(VLM_OUT_DIR, "vlm_raw_out.json")
    try:
        pack_resized_zip(all_pack, zip_file, max_side=896)
        print(f"[VLM] 打包 {len(all_pack)} 张脱敏知识图 ({os.path.getsize(zip_file)//1024} KB) -> 准备上传 {args.gpu}", flush=True)
        cfg_payload = {
            "model_id": args.model_id,
            "index_items": [{k: v for k, v in x.items() if k != "abs_path"} for x in index_items],
            "judge_items": [{k: v for k, v in x.items() if k != "abs_path"} for x in judge_items],
        }
        json.dump(cfg_payload, cfg_file, ensure_ascii=False); cfg_file.close()
        script_file.write(REMOTE_VLM_SCRIPT); script_file.close()

        runner = lab.ColabRunner()
        u_before = runner.usage()
        with runner.session(gpu=args.gpu, tag="vlm-judge", alloc_timeout=220, attempts=args.alloc_attempts) as h:
            print(f"[VLM] 已分配 {args.gpu} ({h['alloc_sec']}s)，上传图片包并启动 Qwen2.5-VL-7B...", flush=True)
            runner.upload(h, cfg_file.name, "/content/vlm_config.json")
            runner.upload(h, zip_file, "/content/vlm_imgs.zip", timeout=240)
            rc, _, _, dt = runner.exec_script(h, script_file.name, idle_timeout=600, wall_timeout=2400, stream=True)
            if rc != 0: raise RuntimeError(f"远端 VLM 执行失败 (rc={rc}, {dt}s)")
            runner.download(h, "/content/vlm_out.json", raw_out_path)
            print(f"[VLM] 远端完成 ({dt}s) -> {raw_out_path}", flush=True)
        u_after = runner.usage()
    finally:
        for p in (zip_file, cfg_file.name, script_file.name):
            if os.path.exists(p): os.unlink(p)

    raw = json.load(open(raw_out_path, encoding="utf-8"))
    idx_out = None
    if do_index:
        cleaned_idx = []
        for it in raw.get("indexed", []):
            cleaned_idx.append({
                "rel_path": it["rel_path"], "folder": it["folder"], "stem": it["stem"],
                "title_guess": _strip_forbidden(it["title_guess"]),
                "summary": _strip_forbidden(it["summary"]),
                "key_numbers": [_strip_forbidden(str(x)) for x in it.get("key_numbers", [])],
                "tags": [_strip_forbidden(str(x)) for x in it.get("tags", [])],
                "visual_type": _strip_forbidden(it.get("visual_type", "知识图卡")),
                "infer_sec": it.get("infer_sec", 0),
            })
        idx_out = {
            "timestamp": raw["timestamp"], "gpu": raw["gpu"], "model_id": raw["model_id"],
            "load_sec": raw["load_sec"], "peak_vram_gb": raw["peak_vram_gb"],
            "filter_stats": filter_stats, "count": len(cleaned_idx), "items": cleaned_idx,
            "usage_before": u_before, "usage_after": u_after,
        }
        json.dump(idx_out, open(args.index_out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(f"[VLM] 视觉索引落盘 ({len(cleaned_idx)} 张) -> {args.index_out}")
    elif os.path.exists(args.index_out):
        idx_out = json.load(open(args.index_out, encoding="utf-8"))

    jdg_out = None
    if do_judge:
        cleaned_j = [{**x, "comment": _strip_forbidden(x["comment"])} for x in raw.get("judged", [])]
        avg_s = round(sum(x["overall_score"] for x in cleaned_j) / max(1, len(cleaned_j)), 2)
        jdg_out = {
            "timestamp": raw["timestamp"], "gpu": raw["gpu"], "model_id": raw["model_id"],
            "peak_vram_gb": raw["peak_vram_gb"], "avg_overall_score": avg_s, "scores": cleaned_j,
            "usage_before": u_before, "usage_after": u_after,
        }
        json.dump(jdg_out, open(args.judge_out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(f"[VLM] 自动裁判打分落盘 ({len(cleaned_j)} 张，均分 {avg_s}) -> {args.judge_out}")
    elif os.path.exists(args.judge_out):
        jdg_out = json.load(open(args.judge_out, encoding="utf-8"))

    md = build_vlm_report_md(idx_out, jdg_out)
    os.makedirs(os.path.dirname(os.path.abspath(args.report_md)), exist_ok=True)
    open(args.report_md, "w", encoding="utf-8").write(md)
    print(f"[VLM] 报告 -> {args.report_md}")
    if args.archive:
        subprocess.run(["rclone", "mkdir", DEFAULT_VLM_DRIVE], check=True)
        subprocess.run(["rclone", "copy", VLM_OUT_DIR, DEFAULT_VLM_DRIVE], check=True)
        subprocess.run(["rclone", "copy", args.report_md, DEFAULT_VLM_DRIVE], check=True)
        print(f"[VLM] 已归档至 {DEFAULT_VLM_DRIVE}")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="colab_vlm_judge", description="Colab Qwen2.5-VL-7B 视觉质检裁判与历史知识图库语义入库 CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, hlp, d_idx, d_jdg in (
        ("index-vault-images", "扫描脱敏知识图片并跑 Qwen2.5-VL-7B 生成中文语义索引", True, False),
        ("judge-images", "用 Qwen2.5-VL-7B 对开源视觉样张与 LoRA A/B 对比图自动裁判打分", False, True),
        ("run-all", "单次会话完成历史图库语义入库 + 样张自动裁判打分", True, True),
    ):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("--gpu", default="L4", help="Colab GPU 档位 (L4 / A100)")
        p.add_argument("--model-id", default="Qwen/Qwen2.5-VL-7B-Instruct")
        p.add_argument("--vault-root", default=VAULT_ROOT)
        p.add_argument("--chart-dir", default=BOX_CHARTS)
        p.add_argument("--max-images", type=int, default=50)
        p.add_argument("--index-out", default=DEFAULT_VISUAL_INDEX)
        p.add_argument("--judge-out", default=DEFAULT_JUDGE_SCORES)
        p.add_argument("--report-md", default=DEFAULT_VLM_REPORT)
        p.add_argument("--alloc-attempts", type=int, default=3)
        p.add_argument("--archive", action="store_true")
        p.add_argument("--dry-run", action="store_true")
        p.set_defaults(func=lambda a, di=d_idx, dj=d_jdg: run_vlm_pipeline(a, di, dj))
    return ap


if __name__ == "__main__":
    _a = build_parser().parse_args()
    _a.func(_a)
