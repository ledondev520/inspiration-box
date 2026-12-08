#!/usr/bin/env python3
"""24/7 Cloud Runner for Inspiration Box on box-vps (systemd timer every 2h, zero Mac dependency)."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

TZ = dt.timezone(dt.timedelta(hours=8))
SCRIPT_DIR = Path(__file__).resolve().parent
KIT_DIR = Path(os.environ.get("ULTRA_KIT_HOME", "/var/lib/ultra-runner")).expanduser()
VAULT_ROOT = Path(os.environ.get("ULTRA_VAULT_ROOT", str(KIT_DIR / "vault"))).expanduser()
BOX_FOLDER = VAULT_ROOT / "00-每日惊喜盒"
LOCK_PATH = KIT_DIR / ".cloud_cycle.lock"
LOG_DIR = Path(os.environ.get("ULTRA_LOG_DIR", "/var/log/ultra-runner"))
RUNS_LOG = LOG_DIR / "runs.jsonl"
DRIVE_NOTES_REMOTE = os.environ.get("SBOX_DRIVE_NOTES_REMOTE", "gdrive:ai-workspace/surprise-box-notes").strip().rstrip("/")
RUNNER_AGENT = os.environ.get("RUNNER_AGENT", "codex").strip().lower()
CYCLE_TIMEOUT_SEC = int(os.environ.get("CLOUD_CYCLE_TIMEOUT_SEC", "2700"))


def _log_event(ev: dict) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    ev.setdefault("ts", dt.datetime.now(TZ).isoformat(timespec="seconds"))
    with RUNS_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")


def _run(cmd: list[str], *, input_text: str | None = None, timeout: int = 120, cwd: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=cwd,
        env=os.environ.copy(),
    )


def _lower_priority() -> None:
    try:
        if str(SCRIPT_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPT_DIR))
        import publish_precompute  # type: ignore
        publish_precompute.lower_process_priority()
    except Exception:
        pass


def fetch_fresh_radar_brief(slot_code: str) -> dict:
    radar_script = SCRIPT_DIR / "fresh_radar.py"
    if not radar_script.is_file():
        return {}
    try:
        if str(SCRIPT_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPT_DIR))
        import fresh_radar  # type: ignore
        try:
            fresh_radar.sync_radar()
        except Exception:
            pass
        picked = fresh_radar.pick_for_slot(slot_code, limit=8)
        if isinstance(picked, dict):
            return picked
    except Exception:
        pass
    try:
        _run([sys.executable, str(radar_script), "sync"], timeout=60)
    except Exception:
        pass
    try:
        r = _run([sys.executable, str(radar_script), "pick", "--slot", slot_code, "--limit", "8", "--format", "json"], timeout=30)
        if r.returncode == 0 and r.stdout.strip():
            return json.loads(r.stdout)
    except Exception:
        pass
    return {}


ENABLE_COLAB_GPU = os.environ.get("BOX_ENABLE_COLAB_GPU", "0").strip().lower() in ("1", "true", "yes")


def build_agent_prompt(plan: dict, radar: dict | None = None) -> str:
    rn = int(plan["run_number"])
    slot = plan["slot"]
    slot_code = slot["code"]
    g = plan["google_service_target"]
    used = plan.get("used_topics") or []
    fb_summary = (plan.get("user_feedback") or {}).get("summary") or {}
    gpu_w = g.get("gpu_workload") if ENABLE_COLAB_GPU else None
    gpu_step = (
        f"第三步：本期 GPU 实测任务（必跑）：执行 `{gpu_w['command']}`（{gpu_w['title']}，约 {gpu_w['est_cu_per_hr']:.2f} CU/h），跑完核实 Active assignments: 0。\n"
        if gpu_w else ""
    )
    radar = radar or {}
    radar_text = str(radar.get("brief_text") or "").strip()
    prices_hint = f"（另有最新大模型 API 价格参考：`{radar['prices_snapshot_path']}`）" if radar.get("prices_snapshot_path") else ""
    if slot_code in ("A", "B", "C", "D"):
        fresh_rule = (
            "【80/20 极鲜硬配比 · 48 小时头等舱】本期必须优先从下方「过去 48 小时实时增量雷达池」（AIHOT + GitHub 今日趋势 + HF 趋势模型/论文 + HN + Weir X + 个人AI早报）挑 1 条带「今日一手」或「昨日新鲜」标记的未用线索，"
            "顺藤摸瓜抓取其【一手原文/论文/代码仓/官方发布/实测数据】进 NotebookLM（严禁照抄二次摘要，必须锚定 48 小时内刚发生或近期最新一手资料）。"
            f"选中后在第五步发布前运行 `python3 {SCRIPT_DIR}/fresh_radar.py mark-used --id <id> --run {rn}` 标记已用。"
        )
    elif slot_code == "F":
        fresh_rule = (
            "【80/20 极鲜硬配比 · 今昨热点撞老笔记】从下方雷达池挑 1 条带「今日一手/昨日新鲜」且「撞上老笔记」标记的新信号，结合你库里对应的老笔记做「新事件 × 旧认知」对照拆解；"
            f"选中后运行 `python3 {SCRIPT_DIR}/fresh_radar.py mark-used --id <id> --run {rn}` 标记已用。"
        )
    else:
        fresh_rule = (
            "【80/20 极鲜硬配比 · 经典深挖双轨】本槽位允许选用顶刊硬核研究或耐力运动/行为决策经典，但也欢迎直接切入下方 48 小时新热点；无论选哪条，都必须结合 2026 当下场景给出可直接拿来用的实操清单。"
        )
    vip_rule = (
        f"【最高优先级 · 用户私人投喂 VIP】若下方候选池出现 `[私人投喂 · VIP]` 条目，必须优先挑它作为本期主题做深度剖析与首屏「拿来就能用」交付"
        f"（若是链接则直接抓取一手原文并扩源，若是想法则联网找一手数据与老笔记深度拆解），完成后务必运行 `python3 {SCRIPT_DIR}/fresh_radar.py mark-used --id <id> --run {rn}` 标记已消化。\n"
    )
    radar_block = (
        f"\n{vip_rule}【48 小时极鲜增量雷达候选（VIP 私人投喂 + AIHOT + GitHub + HF + HN + Weir，已去重）{prices_hint}】\n{radar_text}\n"
        if radar_text else ""
    )
    taste_block = ""
    try:
        sys.path.insert(0, str(SCRIPT_DIR))
        import taste_profile as _tp  # type: ignore
        _tp.sync_from_state_and_feedback()
        taste_block = "\n" + _tp.build_prompt_taste_block() + "\n"
    except Exception:
        taste_block = ""
    return f"""你是 Creator 的 24/7 云端灵感盒自动化生产引擎，正在 Linux 云服务器（box-vps）上无人值守执行第 #{rn:02d} 期（槽位 {slot_code}：{slot['name']}）。

【硬性规范】
1. 简体中文大白话，短句直给，讲清「是什么、能帮你干嘛、实测数字、坑在哪」，严禁任何 emoji、严禁原始 LaTeX 代码、严禁黑话堆砌。
2. 所有互动 HTML 原型统一白天亮色版（#f6f6f3 背景 / #ffffff 卡片 / #1f4a2c 绿 / 390px 手机优先 / 线性 Icon）。
3. 严禁重复历史已写主题：{json.dumps(used[-30:], ensure_ascii=False)}。
4. 用户偏好加权参考：{json.dumps(fb_summary, ensure_ascii=False)}（优先迎合 deep_dive / spark 方向，避开 dismissed）。
5. 路径约定：主笔记目录 `{BOX_FOLDER}`（子目录 `素材/`、`图卡/`、`音频/`、`视频/`、`题库/`、`原型/`），脚本目录 `{SCRIPT_DIR}`，数据目录 `{KIT_DIR}`。严禁修改 `{SCRIPT_DIR}` 下的既有系统脚本，亦严禁跨目录 `import` 历史 `r*-work` 旧脚本；所有 Drive 归档统一走配置的主盘。
6. 选题格局与反无聊铁律（最重要）：本产品是「高质感、值得转发给聪明朋友一起看和学习的前沿信息站」。优先从 `aihot.news`（热点/精选）和顶级信源挑选**让人一眼产生好奇心、关乎真实行业变局/新产品/新硬件/商业定价/AI 工作流跃迁或反常识认知**的新闻与知识；**严禁选只有细分论文作者才关心的冷门微观测速、文件压缩解压、底层签名校验、局部误差上界或测试框架补丁**，更严禁拿本系统自身脚本排错当主题。主笔记目标 3,800–6,000 字，含 2–3 个具名真实案例或一手真源数据、清晰对比表与可执行清单。
7. 首屏「拿来就能用」动作包（强制）：主笔记开头第一个二级标题必须是 `## 拿来就能用（一页动作包）`，直接交付读者明天早上就能复制执行的成品——若是新工具/模型/工作流给可直接复制的 Prompt、CLI 命令或配置片段；若是商业/定价/决策变化给一页 3 步算账或判断清单，并明确写出「适用场景」与「什么情况别用」。同时在末尾 `<!-- box-visual: {{...}} -->` 里补充 `"freshness_badge": "今日一手 · MM-DD"`（或昨日/经典标注）。
8. 标题与转发钩子铁律（强制，彻底消灭谜语标题）：主标题 `title`、`short_title`（14–26 字）必须**直接点出具体主角、产品、公司或行业事件 + 核心反常识结论或看点**（例如「Meta 随身 AI 硬件拆解：299 美元买的是入口还是鸡肋？」「花旗用 AI 砍掉 30% 外包：企业自研 ROI 怎么算？」），让任何人 **1 秒看懂在讲什么、为什么值得点开、转发给朋友不会一头雾水**；**严禁**「只缺十六页」「箱子一次没掉」「变焦镜头多算十九分钟」这类隐藏主语的谜语式标题。`card_stat` 给简短冲击数字 + 14–32 字出处说明；`share_hook`（45–72 字）采用「反常识冲突/痛点 + 1 组真源硬数字 + 收益钩子」三段式，适合微信直接安利好友。
9. 单遍收口、全量原生 Studio 与算力红线：`nlm_all_in.py` 每期只允许运行 1 次，单轮总耗时控制在 20 分钟以内。**主产线已解绑 Colab GPU 工厂，严禁调用 `colab_gpu_factory.py` 或任何 Colab GPU 脚本，亦严禁在 VPS 本地下载多 GB 模型权重跑 CPU 推理**。**NotebookLM 全部 9 项 Studio 成品必须走主账号原生生成，严禁自制任何低质“编辑兜底版”冒充原生成品**（包括严禁自制 1–3 分钟 TTS 配音冒充双人长播客、严禁 Pillow 拼低清编辑信息图或编辑讲义/简报 PDF/PPTX、严禁拼凑编辑白板/演示假视频、严禁手写 6–15 节点极简导图或 4–8 题极简编辑自测/闪卡）；播客锁定 `deep-dive` / `debate` 双人深度长播客，若当轮个别产物仍在排队，保留入队状态交由 `harvest_nlm_podcasts.py` 自动回捞，绝不用假制品凑数。封面图默认直连 Google Vertex AI `gemini-nano-banana-2.1` API（`flow_studio.py --run {rn} --skip-video --publish`，不走 Flow 浏览器以免触发风控），自动绘制杂志级 16:9 无字封面。

{fresh_rule}
{taste_block}{radar_block}
【执行步骤】
第一步：结合上方增量雷达池选一个新鲜、硬核、反直觉、可算账的外部跨界主题（须回溯一手原文/论文/官方公告/公开数据；若是槽位 F 同步读取 `{KIT_DIR}/colab_starmap_out/starmap_result.json` 找跨界老笔记）。
第二步：建专属 NotebookLM 笔记本并拉满 Ultra 全能力：
  1. `notebooklm create "R{rn:02d}-<短主题>" --json` 拿到 `<NB_ID>`；
  2. 收集 2–3 篇一手真源保存到 `{BOX_FOLDER}/素材/` 并 `notebooklm source add` 进笔记本；
  3. 执行 `notebooklm source add-research "<精准中英文查询>" -n <NB_ID> --mode deep --import-all --timeout 900`（若失败自动补 `--mode fast --import-all`）；
  4. 配置严厉审稿人 persona 并 `notebooklm ask -n <NB_ID>` 拷打 3 个最容易翻车的坑；
  5. 运行 `{g['nlm_all_in_cmd']}` 拉满 9/9 Studio 全套成品（导图/信息图/幻灯片/播客/视频/闪卡/自测/报告/数据表）。
{gpu_step}主笔与发布步骤：**由 Google Vertex AI `gemini-4-neon` 主笔撰写本期文稿与标题（强制）**：
  1. 先将本期已核实的一手资料摘要、NotebookLM 严厉考官三问与回答、实测数据/对照表、真实可访问链接（含 Google Docs/复测包链接）汇总写入 `r{rn}-work/brief.md`；
  2. 运行 `{sys.executable} {SCRIPT_DIR}/vertex_writer.py write --run {rn} --brief r{rn}-work/brief.md --source <一手资料或NotebookLM问答文件> --out r{rn}-work/body-neon.md --meta-out r{rn}-work/meta-neon.json` 调用 Vertex AI **`gemini-4-neon`** 主笔生成高质感中文正文与 `title`/`short_title`/`for_you_one`/`summary`/`cover_prompt_en`（若 Vertex AI 连续重试仍不可用，须在 `google_service` 如实写明回退原因）；
  3. 核对 `body-neon.md` 中所有数字、链接与一手真源一致（严禁编造），组装写入 `{BOX_FOLDER}/R{rn:02d}-<短主题>.md`（规范 YAML Frontmatter：`title`、`day: {plan['day']}`、`theme`、`summary`、`writer: vertex-gemini-4-neon`、`status: 已投递`、`pipeline: surprise-cloud-2h`、`notebook_id`、`docs_url`、`google_service`、`reusable_workflow`、`tags`），正文末尾附单行 `<!-- box-visual: {{...}} -->` JSON（含 `pillar`、`short_title`、`for_you_one`、`share_hook`、`for_you`、`card_stat`、`kpis`、`chart`、`google_service`、`reusable_workflow`）。
  - 若是槽位 D，同步在 `{BOX_FOLDER}/原型/R{rn:02d}-<短主题>.html` 写入 390px 白天版自包含交互工具。
  - 若需要生成封面，调用 `{sys.executable} {SCRIPT_DIR}/flow_studio.py --run {rn} --skip-video --prompt "<meta-neon.json 的 cover_prompt_en>"`（默认直连 Vertex AI `gemini-nano-banana-2.1` API，不占用飞幕 Flow 浏览器额度；由下一步 `surprise_loop.py record` 统一发布上线）。
第五步：登记并发布上线（自动触发冷热分层上传 30 TB Drive、月度合集本合并与旧临时本滚动清理）：
  `python3 {SCRIPT_DIR}/surprise_loop.py record --run {rn} --day "{plan['day']}" --slot "{slot['code']}" --topic "<主题>" --note "00-每日惊喜盒/R{rn:02d}-<短主题>.md" --artifact "NotebookLM: <NB_ID> | ..." --cost "<实测耗时与额度>" --service "{g['service']}" --workflow "<可复用工作流>"`

完成后用 5 行以内输出：期号、主题、NotebookLM 成品数、线上链接 `https://example.com/box/#r{rn:02d}`。
"""


def ensure_flow_cover(run_num: int, *, publish: bool = True) -> tuple[bool, str]:
    """Ensure every published episode gets a Feimu Flow Nano Banana 2.1 magazine editorial cover."""
    tag = f"r{run_num:02d}"
    img_dir = BOX_FOLDER / "图卡"
    if img_dir.is_dir():
        for p in img_dir.iterdir():
            if p.is_file() and tag in p.name.lower() and "flow" in p.name.lower() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") and p.stat().st_size > 4096:
                return True, f"exists:{p.name}"
    flow_script = SCRIPT_DIR / "flow_studio.py"
    if not flow_script.is_file():
        return False, "flow_studio.py missing"
    cmd = [sys.executable, str(flow_script), "--run", str(run_num), "--skip-video"]
    if publish:
        cmd.append("--publish")
    meta_neon = KIT_DIR / f"r{run_num}-work" / "meta-neon.json"
    if meta_neon.is_file():
        try:
            cp = str(json.loads(meta_neon.read_text(encoding="utf-8")).get("cover_prompt_en") or "").strip()
            if cp:
                cmd.extend(["--prompt", cp])
        except Exception:
            pass
    try:
        res = _run(cmd, timeout=1800)
        return res.returncode == 0, (res.stdout or res.stderr).strip()[-180:]
    except subprocess.TimeoutExpired:
        return False, "flow cover timed out after 1800s"
    except Exception as exc:
        return False, str(exc)[:180]


def _prune_old_work_dirs(keep: int = 5) -> int:
    """Keep only the latest N rXX-work scratch directories to prevent VPS disk bloat."""
    works: list[tuple[int, Path]] = []
    for p in KIT_DIR.iterdir():
        if p.is_dir():
            m = re.match(r"^r(\d+)-work$", p.name)
            if m:
                works.append((int(m.group(1)), p))
    works.sort(key=lambda x: x[0], reverse=True)
    removed = 0
    for _, p in works[max(1, keep):]:
        shutil.rmtree(p, ignore_errors=True)
        removed += 1
    return removed


def sync_notes_to_drive() -> tuple[bool, str]:
    rclone_bin = shutil.which("rclone")
    if not rclone_bin or not BOX_FOLDER.is_dir():
        return False, "rclone or box folder unavailable"
    full_sec = int(os.environ.get("SBOX_NOTES_FULL_SYNC_SEC", "86400"))
    stamp = KIT_DIR / ".last_full_notes_sync"
    need_full = True
    if stamp.is_file() and full_sec > 0:
        try:
            need_full = (time.time() - stamp.stat().st_mtime) >= full_sec
        except Exception:
            need_full = True
    cmd = [
        rclone_bin, "copy", str(BOX_FOLDER), DRIVE_NOTES_REMOTE,
        "--exclude", "*.mp4", "--exclude", "*.mp3", "--exclude", "*.pptx", "--exclude", "*.pdf",
        "--fast-list", "--transfers", "4", "--checkers", "8",
    ]
    if not need_full:
        cmd.extend(["--max-age", "72h", "--no-traverse"])
    try:
        res = _run(cmd, timeout=300)
    except subprocess.TimeoutExpired:
        return False, "rclone copy timed out after 300s"
    if res.returncode == 0 and need_full:
        try:
            stamp.write_text(dt.datetime.now(TZ).isoformat(timespec="seconds") + "\n", encoding="utf-8")
        except Exception:
            pass
    mode = "full" if need_full else "incr-72h"
    detail = (res.stderr or res.stdout).strip()[:180]
    return res.returncode == 0, (f"[{mode}] {detail}" if detail else f"[{mode}] ok")


def _run_guarded(cmd: list[str], *, input_text: str | None = None, timeout: int = 2700, cwd: str | None = None) -> tuple[int, str, str]:
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=cwd,
        env=os.environ.copy(),
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(input=input_text, timeout=timeout)
        return proc.returncode, (out or "")[-2000:], (err or "")[-1000:]
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
            out, err = proc.communicate()
        return 124, (out or "")[-2000:], f"TIMEOUT after {timeout}s\n{(err or '')[-800:]}"


def invoke_agent(prompt: str) -> tuple[int, str, str]:
    if RUNNER_AGENT == "claude":
        claude = shutil.which("claude")
        if claude:
            tok_file = Path("/root/.claude-setup-token-a")
            if tok_file.is_file() and not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
                os.environ["CLAUDE_CODE_OAUTH_TOKEN"] = tok_file.read_text(encoding="utf-8").strip()
            return _run_guarded(
                [claude, "-p", "--model", "claude-sonnet-4-6", "--dangerously-skip-permissions"],
                input_text=prompt,
                timeout=CYCLE_TIMEOUT_SEC,
                cwd=str(KIT_DIR),
            )
    codex = shutil.which("codex")
    if not codex:
        return 127, "", "codex binary not found"
    return _run_guarded(
        [codex, "exec", "--dangerously-bypass-approvals-and-sandbox", "--skip-git-repo-check", "-C", str(KIT_DIR), "-"],
        input_text=prompt,
        timeout=CYCLE_TIMEOUT_SEC,
        cwd=str(KIT_DIR),
    )


def main() -> int:
    _lower_priority()
    ap = argparse.ArgumentParser(description="24/7 Cloud Inspiration Box 2-hour cycle runner")
    ap.add_argument("--dry-run", action="store_true", help="Check auth, plan next slot, and print prompt without running agent")
    args = ap.parse_args()

    KIT_DIR.mkdir(parents=True, exist_ok=True)
    BOX_FOLDER.mkdir(parents=True, exist_ok=True)

    with LOCK_PATH.open("a+") as lf:
        try:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("SKIP: another cloud cycle is already running")
            return 0

        # 1. Pre-flight NotebookLM auth probe
        hk = _run([sys.executable, str(SCRIPT_DIR / "notebook_housekeeper.py"), "check"], timeout=45)
        if hk.returncode != 0:
            msg = (hk.stdout + " " + hk.stderr).strip()[:300]
            _log_event({"event": "auth_failed", "target": "notebooklm", "error": msg})
            print(f"ERROR: NotebookLM auth check failed: {msg}", file=sys.stderr)
            return 2

        # 1.5 Auto-purge dismissed episodes older than 10-min undo grace window
        purge_script = SCRIPT_DIR / "purge_dismissed.py"
        if purge_script.is_file():
            try:
                _run([sys.executable, str(purge_script), "--min-age-minutes", "10"], timeout=180)
            except Exception:
                pass

        # 2. Plan next run
        nxt = _run([sys.executable, str(SCRIPT_DIR / "surprise_loop.py"), "next"], timeout=45)
        if nxt.returncode != 0:
            _log_event({"event": "plan_failed", "error": nxt.stderr[:300]})
            print(f"ERROR: surprise_loop next failed: {nxt.stderr}", file=sys.stderr)
            return 1
        plan = json.loads(nxt.stdout)
        if plan.get("action") == "STOP_ALREADY_DONE":
            _log_event({"event": "stopped_done", "run": plan.get("run_number")})
            print("STOP_ALREADY_DONE")
            return 0

        radar = fetch_fresh_radar_brief(plan["slot"]["code"])
        prompt = build_agent_prompt(plan, radar=radar)
        if args.dry_run:
            print(json.dumps({
                "ok": True,
                "dry_run": True,
                "agent": RUNNER_AGENT,
                "nlm_auth": json.loads(hk.stdout),
                "run_number": plan["run_number"],
                "slot": plan["slot"]["code"],
                "continuous": plan.get("continuous"),
                "radar_candidates": radar.get("count", 0),
                "radar_fresh_required": radar.get("fresh_required", False),
                "colab_gpu_enabled": ENABLE_COLAB_GPU,
                "prompt_chars": len(prompt),
            }, ensure_ascii=False, indent=2))
            return 0

        t0 = time.monotonic()
        rn = int(plan["run_number"])
        _log_event({"event": "cycle_start", "run": rn, "slot": plan["slot"]["code"], "agent": RUNNER_AGENT})
        rc, out_tail, err_tail = invoke_agent(prompt)
        elapsed = round(time.monotonic() - t0, 1)

        # Post-cycle GPU read-only sweep check (only when Colab GPU is explicitly enabled)
        gpu_active = None
        if rc != 0 and ENABLE_COLAB_GPU:
            try:
                sw = _run([sys.executable, str(SCRIPT_DIR / "colab_gpu_factory.py"), "sweep"], timeout=60)
                if sw.returncode == 0 and sw.stdout.strip():
                    gpu_active = (json.loads(sw.stdout).get("usage_after") or {}).get("active_assignments")
            except Exception:
                pass

        # 3. Auto-generate editorial cover (no separate publish yet), then overlap podcast harvest & Drive sync
        ok_cover, cover_msg = (ensure_flow_cover(rn, publish=False) if rc == 0 else (False, "skipped:agent_rc_nonzero"))
        cover_created = ok_cover and not cover_msg.startswith("exists:")

        # 3.5 Harvest deferred NotebookLM native podcasts (--no-publish) concurrently with Drive notes sync
        harvest_info: dict[str, Any] | None = None
        harvest_script = SCRIPT_DIR / "harvest_nlm_podcasts.py"

        def _do_harvest() -> dict[str, Any] | None:
            if not harvest_script.is_file():
                return None
            try:
                hr = _run(
                    [sys.executable, str(harvest_script), "--lookback", "30", "--queue-missing", "1", "--no-publish"],
                    timeout=360,
                )
                if hr.returncode == 0 and hr.stdout.strip():
                    hd = json.loads(hr.stdout)
                    return {
                        "harvested": hd.get("harvested_count", 0),
                        "queued": hd.get("queued_count", 0),
                        "republished": False,
                    }
            except Exception as exc:
                return {"error": str(exc)[:120]}
            return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_harv = pool.submit(_do_harvest)
            f_sync = pool.submit(sync_notes_to_drive)
            harvest_info = f_harv.result()
            ok_sync, sync_msg = f_sync.result()

        # 3.8 Single consolidated publish only if cover was newly generated or >=1 podcast harvested
        post_republished = False
        harvested_n = int((harvest_info or {}).get("harvested") or 0) if isinstance(harvest_info, dict) else 0
        if cover_created or harvested_n > 0:
            pub_script = SCRIPT_DIR / "publish_box.py"
            if pub_script.is_file():
                try:
                    pr = _run([sys.executable, str(pub_script)], timeout=300)
                    post_republished = (pr.returncode == 0)
                except Exception:
                    post_republished = False
            if isinstance(harvest_info, dict) and "republished" in harvest_info:
                harvest_info["republished"] = post_republished

        pruned_work = _prune_old_work_dirs(keep=5)
        _log_event({
            "event": "cycle_end",
            "run": rn,
            "rc": rc,
            "elapsed_sec": elapsed,
            "gpu_active_after": gpu_active,
            "flow_cover_ok": ok_cover,
            "flow_cover_msg": cover_msg,
            "podcast_harvest": harvest_info,
            "post_republished": post_republished,
            "notes_drive_sync": ok_sync,
            "sync_msg": sync_msg,
            "pruned_work_dirs": pruned_work,
            "out_tail": out_tail[-400:],
            "err_tail": err_tail[-400:],
        })
        print(f"Cloud cycle R{rn:02d} finished rc={rc} elapsed={elapsed}s cover={ok_cover} notes_sync={ok_sync}")
        return rc


if __name__ == "__main__":
    sys.exit(main())
