#!/usr/bin/env python3
"""Shared content hygiene & permanent anti-noise gate for Obsidian vault, starmap, RAG, and surprise-box.

Pure Python standard library (< 450 lines) so both ~/.ultra-kit/ pipelines and surprise-box/ runtime
can import identical filtering and plain-Chinese cleaning rules without drift.
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Iterable

EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E0-\U0001F1FF"
    "\U00002300-\U000023FF\U00002B00-\U00002BFF\u20E3\uFE0E\uFE0F\u200D]+",
    flags=re.UNICODE,
)
LATEX_CMD_RE = re.compile(
    r"\\(?:frac|text|textbf|mathrm|sqrt|sum|prod|int|alpha|beta|gamma|delta|mu|sigma|"
    r"theta|lambda|times|cdot|leq|geq|le|ge|neq|approx|rightarrow|left|right|begin|end)\b"
)
ABS_PATH_RE = re.compile(r"/(?:Users|home|var|opt|etc)/[^\s\"'<>|]+|~/(?:\.openclaw|\.ultra-kit|Library)/[^\s\"'<>|]+")
URL_RE = re.compile(r"https?://[^\s)\]>\"']+")

# Folder/path segments that represent strictly internal/agent/meta plumbing rather than user knowledge.
_NOISE_PATH_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("bot_diary", ("小雷日记",)),
    ("meta_kb_auto", ("99-llm-kb", "llm-kb 成品输出", "llm-kb 自动沉淀", "20-llm-kb", "08-情报简报")),
    ("agent_memory_sync", ("96-共享记忆", "每日记忆", "brain-notes", "notes/brain", "03-方法论/流程文档", "流程文档", "archive/system", "/logs/", ".obsidian")),
    ("system_prompts_config", ("81-系统提示词", "82-prompts", "99-模板", "/templates/", "templates/")),
    ("ops_sop_postmortem", ("97-数据复盘",)),
    ("box_meta_infra", ("00-每日惊喜盒/题库", "00-每日惊喜盒/原型")),
)

# Filename/title-anchored rules (checked against title + path so ebook body mentions do not false-trigger).
_NOISE_TITLE_PATH_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("meta_kb_auto", re.compile(
        r"(?im)highest[- ]leverage\s+next\s+move|最高杠杆下一步|canonical\s+concept|常青概念|"
        r"llm[\s-]*kb\s*(?:intelligence\s+brief|自动选题池|周复盘|资产看板)|"
        r"^llm\s+knowledge\s+base$|openclaw\s*与\s*llm-kb\s*外部目录入口|"
        r"myobsidianvault\s*内容工厂|ai\s*早报产品战略"
    )),
    ("agent_memory_sync", re.compile(
        r"(?im)知识同步记录|知识同步检查|daily-knowledge-sync|brain\s+pages\s+index|"
        r"openclaw\s+memory\s+brain|(^|[/\\_-])heartbeat(\.md)?$|关键路径配置|"
        r"obsidian\s*仓库地址|小雷的记忆库|已安装\s*skills\s*使用指南|伙伴之夜|"
        r"^(?:用户协作方式|用户沟通风格|用户决策风格|用户产品判断)(?:\s*·.*)?$|"
        r"agent\s+operating\s+loop|operating\s+loop\s+portfolio|skill_workshop|"
        r"engineering\s+methods\s+adoption|production_upgrade|ai_hot_skill_installation|"
        r"微信草稿箱接入说明|compiled\s+truth"
    )),
    ("bot_diary", re.compile(
        r"(?im)小雷今晚|小雷日记|小雷自拍|xiaolei-selfie|温柔沙箱|绝对控制与温柔沙箱|"
        r"残缺的真实与绝对的沙箱|秩序的守护者与你的专属|无头时代的自动巡航|"
        r"静音玻璃与网关深处的根因|夜色里的真实沙箱|把门锁装在故事开始之前|"
        r"别让一束光替代整片天空|魅魔秘书|姐姐感穿搭|日记穿搭"
    )),
    ("system_prompts_config", re.compile(
        r"(?im)system\s+prompt|extracted\s+prompts|(?:^|[/\\])(?:skill|claude|agents|workflow|memory|soul|heartbeat)\.md\b|"
        r"session-state|任务日志|文件管理规范|lovart\s+agent\s*生图操作锦囊"
    )),
    ("ops_sop_postmortem", re.compile(
        r"(?im)链路升级记录|微信草稿链路|安装与注册排障|自动填写\s*sop|主脑故障复盘|网关恢复复盘|"
        r"gbrain\s*记忆架构评估|上下文泄漏与\s*zread|提醒链统一收口|医疗资料自动归档|"
        r"llm-kb\s*自动循环恢复|aihot-kb-intake|builder-full|evus\s*自动填写"
    )),
    ("box_meta_infra", re.compile(
        r"(?im)典藏总目|复盘与标注总表|体检与进化清单|盲盒计划说明|72\s*小时自动实验|"
        r"全库\s*gpu\s*语义星图|jules\s*原型|colab-[a-z0-9_-]+(?:report|guide)|"
        r"colab\s*(?:高阶\s*gpu|a100|l4|gpu\s*开源|无头\s*tesla)|"
        r"wave\s*[1-9]\s*开源多模态|a100-sxm4-40gb\s*极限压测|历史知识图库视觉索引|"
        r"自训\s*lora\s*抽卡实测|nvidia\s*l4\s*真实\s*qlora\s*微调报告|"
        r"(?:ai\s+interaction|data\s+privacy|obsidian\s+cli)\s+quiz|评测题库|"
        r"商务合作与招聘|点亮星标，见证"
    )),
)

# Summary/body fingerprints that unconditionally mark internal meta-KB or agent plumbing notes.
_NOISE_BODY_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("meta_kb_auto", re.compile(
        r"(?i)highest[- ]leverage\s+next\s+move|状态[：:]\s*待验证|价值尚未确认|"
        r"关联框架[：:]\s*control\s+layer|control\s+layer\s*&\s*decision|"
        r"canonical\s+concept|建立常青概念|本轮\s*concept\s*升格|主仓已沉淀\s*concept|"
        r"\bkind\s*:\s*concept\b"
    )),
    ("agent_memory_sync", re.compile(
        r"(?i)watch\s*级别条目不会写入本\s*inbox|compiled\s+truth|"
        r"写入位置[：:]\s*96-共享记忆|小雷的原生工作区"
    )),
)

# Excerpt preamble/metadata lines or inline blocks to strip before presenting text to humans.
_META_NEXT = r"(?:状态|最后更新|更新时间|更新方式|关联框架|生成时间|生成日期|生成工具|目标平台|创建日期|保存时间|入库日期|入库链路|发布时间|推送时间|拉取窗口|拉取条目|命中条目|新条目|选条规则|入选条数|数据来源|原文链接|原文|公众号|作者|来源|标签|文件路径|时间窗口|去重后资讯数|公众号信源|摘要模型|一句话导读|配套评测题库|关联看板|思维导图画布|配图工具|覆盖范围|官方入口|今日热点|今日建议|核心结论|先说结论|Summary|Opportunity)"
_EXCERPT_STRIP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^---\s*\n[\s\S]*?\n---\s*\n?"),
    re.compile(r"（来源背景[：:][^）]{1,180}）"),
    re.compile(r"\(来源背景[：:][^)]{1,180}\)"),
    re.compile(r"\(上方[^)]{4,140}\)\*?"),
    re.compile(r"(?i)\bkind\s*:\s*[a-z0-9_-]+(?:\s+tags\s*:\s*\[[^\]]*\])?(?:\s+source_[a-z_]*\s*:\s*\S+)*"),
    re.compile(r"(?i)\b(?:slug|type|status|tags|source_url|source_path|updated_at|created_at)\s*:\s*(?:\[[^\]]*\]|\S+)"),
    re.compile(r"状态\s*[：:]\s*[^\s。！？；\n]{1,36}(?:（[^）]{1,36}）|\([^)]{1,36}\))?"),
    re.compile(r"关联框架\s*[：:]\s*(?:[A-Za-z][A-Za-z0-9&/_-]*(?:\s+(?!20\d{2}\b)[A-Za-z0-9&/_-]+){0,5}|[^\s。！？；\n]{1,36})"),
    re.compile(r"(?:最后更新|更新时间|生成时间|生成日期|保存时间|入库日期|发布时间|推送时间|创建日期|日期)\s*[：:]\s*(?:20\d{2}\s*[-/年]\s*\d{1,2}\s*[-/月]\s*\d{1,2}日?(?:\s*星期[一二三四五六日天])?(?:\s*(?:T|\s)\d{1,2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:\d{2}|Z|\s*\([^)]+\))?)?|\d{1,2}:\d{2}(?:\s*\([^)]+\))?|[^\s。！？；\n]{1,28})"),
    re.compile(r"原文链接\s*[：:]\s*(?:https?://\S+)?"),
    re.compile(rf"(?:公众号信源|公众号|作者|来源|入库链路|生成工具|目标平台|更新方式|数据来源|原文|拉取窗口|拉取条目|命中条目|新条目|选条规则|入选条数|时间窗口|去重后资讯数|摘要模型|配套评测题库|关联看板|思维导图画布|配图工具|官方入口|文件路径|Workspace\s*源文件)\s*[：:]\s*(?:[^\n。！？；]{{0,55}}?(?=\s+{_META_NEXT}|\n)|[^\s。！？；\n]{{0,36}})"),
    re.compile(r"标签\s*[：:]\s*(?:#[^\s#]{1,24}\s*){1,8}"),
    re.compile(r"(?i)Title\s*:\s*[^\n]{1,120}?/\s*X\s+URL\s+Source\s*:\s*\S*"),
    re.compile(r"(?i)(?:Builder\s+Daily\s+Briefing|Builder\s*机会雷达|AI\s*每日早报|AIHot\s*雷达)\s*(?:(?:·|\()\s*202\d-\d{2}-\d{2}\)?|(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday))"),
    re.compile(r"(?i)Opportunity\s+Cards\s*:\s*\d+\s*(?:今日建议动手\s*\[[^\]]+\])?"),
    re.compile(r"(?:一句话导读|今日热点\s*TOP\s*\d+)\s*[：:]?"),
    re.compile(r"\[(?:已脱敏[^\]]*|local-path)\]"),
)

# Jargon & backend metadata scanner used by both data audits and runtime/generation checks.
_JARGON_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Highest-Leverage Next Move", re.compile(r"(?i)highest[- ]leverage\s+next\s+move|最高杠杆下一步")),
    ("canonical concept", re.compile(r"(?i)canonical\s+concept|常青概念")),
    ("Control Layer", re.compile(r"(?i)control\s+layer")),
    ("状态：待验证", re.compile(r"状态[：:]\s*待验证|价值尚未确认")),
    ("最后更新：", re.compile(r"最后更新[：:]")),
    ("关联框架：", re.compile(r"关联框架[：:]")),
    ("知识同步记录", re.compile(r"知识同步记录|知识同步检查|daily-knowledge-sync")),
    ("小雷今晚", re.compile(r"小雷今晚|小雷日记|小雷自拍|温柔沙箱")),
    ("Compiled Truth", re.compile(r"(?i)compiled\s+truth|kind\s*:\s*concept")),
    ("Workspace 源文件", re.compile(r"Workspace\s*源文件|~/\.openclaw")),
    ("后台目录编码", re.compile(r"(?:99-LLM-KB|96-共享记忆|81-系统提示词|82-Prompts|97-数据复盘|83-Clippings|00-Inbox/LLM-KB-Inbox)")),
    ("系统规范文件名", re.compile(r"(?i)\b(?:SKILL|CLAUDE|AGENTS|WORKFLOW|HEARTBEAT)\.md\b")),
    ("视觉语法", re.compile(r"视觉语法")),
    ("视频管线", re.compile(r"视频管线")),
    ("挂L4", re.compile(r"(?i)挂\s*L4")),
    ("算力单元", re.compile(r"算力单元")),
    ("NotebookLM 超大杯", re.compile(r"(?i)NotebookLM\s*全套超大杯")),
    ("非遍历", re.compile(r"非遍历")),
    ("颗粒度", re.compile(r"颗粒度")),
    ("底层逻辑", re.compile(r"底层逻辑")),
    ("赋能", re.compile(r"赋能")),
    ("抓手", re.compile(r"抓手")),
    ("闭环", re.compile(r"闭环")),
    ("链路", re.compile(r"链路")),
    ("兜底", re.compile(r"兜底")),
    ("正反馈", re.compile(r"正反馈")),
    ("范式", re.compile(r"范式")),
    ("实测权益", re.compile(r"实测权益")),
)

_MEDIA_PREFIX_RE = re.compile(r"^(?:\[(?:图卡|图片|PDF|幻灯片|PPTX|视频|笔记|视觉)\]\s*)+", re.IGNORECASE)
_DUP_RUN_RE = re.compile(r"^(R\d{2})\s+\1[-_\s]+", re.IGNORECASE)
_DATE_PREFIX_RE = re.compile(r"^(?:20\d{2}[-/]\d{2}[-/]\d{2}|20\d{6}-\d{6})[-_\s]+")
_PURE_DATE_RE = re.compile(r"^20\d{2}[-/]\d{2}[-/]\d{2}$")


def strip_emoji_and_latex(text: str) -> str:
    s = EMOJI_RE.sub("", str(text or ""))
    for _ in range(2):
        s = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", s)
    s = re.sub(r"\\text(?:bf|rm)?\{([^{}]+)\}", r"\1", s)
    s = re.sub(r"\\sqrt\{([^{}]+)\}", r"sqrt(\1)", s)
    for k, v in (("\\approx", "约"), ("\\pm", "+/-"), ("\\times", "x"), ("\\cdot", "*"), ("\\%", "%"), ("\\le", "<="), ("\\ge", ">="), ("\\rightarrow", "->")):
        s = s.replace(k, v)
    s = re.sub(r"\$\$([^$]+)\$\$", r"\1", s)
    s = re.sub(r"\$([^$\n]{1,60})\$", r"\1", s)
    s = LATEX_CMD_RE.sub("", s)
    return re.sub(r"\\[a-zA-Z]+\{([^{}]*)\}", r"\1", s)


def is_backend_noise(title: str, path: str = "", folder: str = "", summary: str = "") -> tuple[bool, str]:
    """Return (True, reason_category) if an item is backend/agent/meta/ops noise rather than user knowledge."""
    t = str(title or "").strip()
    p = str(path or "").strip()
    f = str(folder or "").strip()
    s = str(summary or "").strip()
    loc = f"{f}/{p}".lower().replace("\\", "/")

    # 1. Hard directory blacklist (fast path)
    for reason, needles in _NOISE_PATH_RULES:
        if any(nd in loc for nd in needles):
            return True, reason

    # 2. Pure date-only titles under memory/log/root paths
    if _PURE_DATE_RE.match(t) and ("早报" not in loc and "雷达" not in loc):
        return True, "agent_memory_sync"

    # 3. Title & path signature rules
    title_path_blob = f"{t}\n{p}"
    for reason, pat in _NOISE_TITLE_PATH_RULES:
        if pat.search(title_path_blob):
            return True, reason

    # 4. Protect genuine ebook PDF chapters & published WeChat articles from overly broad body hits
    is_ebook_pdf = ("openclaw橙皮书" in loc or "pdf知识章节" in loc or "pdf图解页" in loc)
    is_published = ("04-已发布" in loc)

    if not is_ebook_pdf:
        for reason, pat in _NOISE_BODY_RULES:
            if pat.search(s):
                return True, reason

    # 5. OpenClaw internal workspace SOPs inside 98-方法论 (keep genuine writing/SEO guides)
    if not is_published and not is_ebook_pdf:
        if re.search(r"Workspace\s*源文件\s*~/\.openclaw", s):
            return True, "ops_sop_postmortem"

    return False, ""


def clean_human_title(title: str, path: str = "") -> str:
    """Produce a clean, human-readable title without ugly media prefixes, raw URLs, or timestamp clutter."""
    s = strip_emoji_and_latex(title).strip()
    s = ABS_PATH_RE.sub("", s).strip()
    s = _MEDIA_PREFIX_RE.sub("", s).strip()

    # Replace raw "Source: https://..." titles with readable filename stem when available
    if re.match(r"(?i)^source\s*:\s*https?://", s) and path:
        stem = Path(path).stem
        stem = re.sub(r"^(?:R\d{2}[-_\s]*(?:真源|原文|素材)\d*[-_\s]*)", "", stem, flags=re.IGNORECASE)
        if len(stem) >= 4:
            s = stem

    # Collapse duplicated run tag & NotebookLM filename boilerplate
    s = _DUP_RUN_RE.sub(r"\1 ", s)
    s = re.sub(r"\bNotebookLM幻灯片\s*(?:完整幻灯片|可编辑PPTX)\b", "知识幻灯片", s, flags=re.IGNORECASE)
    s = re.sub(r"(?:^|\s)R(\d{2})原文[-_\s]+", r"R\1 参考：", s, flags=re.IGNORECASE)

    # Tidy leading YYYY-MM-DD- prefixes while preserving meaningful date for daily digests
    m_date = _DATE_PREFIX_RE.match(s)
    if m_date:
        rest = s[m_date.end():].strip(" -_｜|")
        date_part = m_date.group(0)[:10]
        if len(rest) >= 4:
            if re.search(r"(?:早报|晚报|日报|雷达)", rest):
                rest_clean = re.sub(r"[-_]+", " ", rest).strip()
                s = f"{rest_clean}（{date_part}）"
            else:
                s = rest

    # Clean hyphenated WeChat slugs when mostly CJK (e.g., "别再只盯着-ai-了")
    if s.count("-") >= 3 and len(re.findall(r"[\u4e00-\u9fff]", s)) >= 6:
        s = re.sub(r"(?<=[\u4e00-\u9fff])-(?=[\u4e00-\u9fffA-Za-z0-9])|(?<=[A-Za-z0-9])-(?=[\u4e00-\u9fff])", " ", s)

    # Unescape markdown numbering ("1\. " -> "1. ") and collapse duplicate "A · A"
    s = re.sub(r"(\d+)\\\.\s*", r"\1. ", s)
    s = re.sub(r"\s+", " ", s).strip(" -_|｜#")
    parts = [p.strip() for p in s.split(" · ") if p.strip()]
    if len(parts) >= 2 and parts[0].lower() == parts[1].lower():
        s = " · ".join([parts[0], *parts[2:]])
    return s[:96]


def _norm_prefix_cmp(text: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", text.lower())


def clean_human_excerpt(text: str, title: str = "", max_len: int = 240) -> str:
    """Strip frontmatter, backend status/update/framework metadata, paths, URLs, and leading title echo."""
    s = strip_emoji_and_latex(text)
    if not s.strip():
        return ""

    # Strip code fences and markdown formatting noise
    s = re.sub(r"```[a-zA-Z0-9_-]*\n[\s\S]*?```", " ", s)
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)|!\[\[[^\]]+\]\]", " ", s)
    s = re.sub(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", lambda m: m.group(2) or m.group(1), s)
    s = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", s)
    s = ABS_PATH_RE.sub(" ", s)
    s = URL_RE.sub(" ", s)

    for pat in _EXCERPT_STRIP_PATTERNS:
        s = pat.sub(" ", s)

    # Strip markdown headings, table lines, bold/code markers
    lines = []
    for raw_ln in s.splitlines():
        ln = raw_ln.strip()
        if not ln or re.match(r"^[-=*_]{3,}$|^\|?[\s:-]+\|[\s|:-]*$", ln):
            continue
        ln = re.sub(r"^#{1,6}\s+|^[-*+>\s]+", "", ln)
        ln = ln.replace("**", "").replace("__", "").replace("`", "")
        ln = re.sub(r"\s*\|\s*", "，", ln).strip()
        if ln:
            lines.append(ln)
    s = re.sub(r"\s+", " ", " ".join(lines)).strip()

    # Remove leading repetition of the title (raw or cleaned)
    for cand_t in (title, clean_human_title(title)):
        ct = str(cand_t or "").strip()
        if len(ct) < 4:
            continue
        if s.lower().startswith(ct.lower()):
            s = s[len(ct):].lstrip(" ：:｜|-—·，,。.")
        else:
            # Fuzzy prefix check ignoring punctuation
            nc = _norm_prefix_cmp(ct)
            if len(nc) >= 6:
                head = s[: min(len(s), len(ct) + 18)]
                if _norm_prefix_cmp(head).startswith(nc):
                    # Trim up to matching length
                    acc = ""
                    cut = 0
                    for idx, ch in enumerate(s):
                        if re.match(r"[0-9a-zA-Z\u4e00-\u9fff]", ch):
                            acc += ch.lower()
                        cut = idx + 1
                        if len(acc) >= len(nc):
                            break
                    s = s[cut:].lstrip(" ：:｜|-—·，,。.）)")

    # Re-apply strip patterns once more in case title removal uncovered leading metadata ("先说结论" kept!)
    for pat in _EXCERPT_STRIP_PATTERNS[1:]:
        s = pat.sub(" ", s)
    s = re.sub(r"^(?:Summary|摘要|导语|简介)\s*[：:]?\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip(" ，,；;：:-—|/·")

    if len(s) <= max_len:
        return s
    cut_s = s[:max_len]
    # Prefer cutting on sentence boundary in the last 30%
    for sep in ("。", "！", "？", "；", ". ", "，"):
        pos = cut_s.rfind(sep)
        if pos >= int(max_len * 0.65):
            return cut_s[: pos + (0 if sep in ("，", ". ") else 1)].strip()
    return cut_s.rstrip(" ，,；;：:-—") + "..."


def find_jargon_hits(text: str) -> list[str]:
    """Return deduplicated list of backend meta tags, raw folder codes, or AI jargon hits in text."""
    s = str(text or "")
    hits: list[str] = []
    for label, pat in _JARGON_PATTERNS:
        if pat.search(s) and label not in hits:
            hits.append(label)
    return hits


def friendly_source_label(media_type: str = "note", group: str = "", folder: str = "") -> str:
    """Return a clean human-facing category tag without leaking raw Obsidian folder codes."""
    mt = str(media_type or "note").lower().strip()
    if mt == "image":
        return "图片"
    if mt == "pdf":
        return "文档"
    if mt == "pptx":
        return "幻灯片"
    if mt == "video":
        return "视频"
    g = str(group or "").lower().strip()
    f = str(folder or "")
    if g in ("box_main", "box", "box_source") or "惊喜盒" in f:
        return "灵感盒"
    if "已发布" in f or "公众号" in f:
        return "文章"
    if "早报" in f or "雷达" in f:
        return "简报"
    return "笔记"


def summarize_noise_reasons(items: Iterable[tuple[bool, str]]) -> dict[str, int]:
    cnt: Counter[str] = Counter()
    for noisy, reason in items:
        if noisy:
            cnt[reason or "other"] += 1
    return dict(sorted(cnt.items(), key=lambda kv: -kv[1]))
