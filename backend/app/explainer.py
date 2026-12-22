"""AI 知识讲解图文生成：为单个知识点生成简约的小窗图文讲解卡。

核心约束（模型技能要求 · 简约版）：
- 只讲解当前一个知识点，不扩展到整章、不堆砌资料原文；
- 全部可见文字（标题、副标题、关键词、各节小标题与正文、记忆点）合计硬上限 1000 字符；
- 目标 350~700 字符；最多 4 个小节，每节一个核心观点，语言简单、适合小窗快速阅读；
- 配置了大模型时由模型按规范输出 JSON；未配置或失败时使用离线模板回退（仍受同一字数上限约束）。
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from app.config import Settings, get_settings
from app.llm import chat_complete, llm_enabled

EXPLAIN_CHAR_LIMIT = 1000  # 讲解内容硬上限（字符数，含标点与所有可见文字）
EXPLAIN_TARGET_MIN = 350
EXPLAIN_TARGET_MAX = 700

ICON_TYPES = ("definition", "idea", "steps", "example", "link", "tip", "flash")

# ---------------------------------------------------------------------------
# 模型技能要求：AI 知识讲解图文生成规范（简约版）
# 用户可以按此规范调整提示词；所有生成的讲解都必须服从 1000 字硬上限。
# ---------------------------------------------------------------------------
EXPLAIN_SKILL_PROMPT = """【模型技能：AI 知识讲解图文生成规范（简约版）】
你是一名善于把复杂知识讲得简单、准确的课程助教，任务是为「单个知识点」生成一张适合在小窗中快速阅读的图文讲解卡。

一、内容范围限制（必须遵守）
1. 只讲解给定的这一个知识点：围绕“它是什么、为什么重要、怎么理解/使用”展开，只保留最关键的信息。
2. 不要扩展到整章内容，不要罗列全部资料原文，不要引入与该知识点无关的内容。
3. 不要编造资料中没有依据的数据、公式、出处或事实；资料不足时用简短、通用的学习提示表达，不要虚构。

二、简约要求（图文要短、小窗可读）
1. 语言口语化、简单直白，一句话说清一个意思，避免长句和套话。
2. 最多 4 个小节，每节只讲 1 个核心观点，正文 1~3 句。
3. 关键词 2~4 个；不要重复堆砌标题里的词。

三、字数预算（硬上限）
1. 全部可见文字（title、subtitle、keywords、每个 section 的 heading 与 text、takeaway）合计绝对不能超过 1000 字符（含标点、字母、汉字）。
2. 目标总字数为 350~700 字符，尽量精简，宁短勿长。
3. 单项上限：title ≤ 24 字；subtitle ≤ 50 字；keywords 2~4 个且每个 ≤ 12 字；每节 heading ≤ 12 字、text ≤ 200 字；takeaway ≤ 50 字。

四、输出格式（只输出 JSON，不要 markdown 代码块，不要解释）
{"title":"知识点名称","subtitle":"一句话定位","keywords":["关键词1","关键词2"],"sections":[{"heading":"是什么","icon":"definition","text":"..."}],"takeaway":"一句话记忆点"}
其中 icon 只能取以下值之一：definition（定义）、idea（理解）、steps（步骤）、example（例子）、link（关联）、tip（提示）、flash（记忆点）。"""


# ---------------------------------------------------------------------------
# 字数统计与规范化
# ---------------------------------------------------------------------------
def _norm_text(value: object) -> str:
    return " ".join(str(value or "").split()).strip()


def _clip(text: str, limit: int) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    if limit <= 0:
        return ""
    if limit == 1:
        return text[:1]
    return text[: limit - 1].rstrip() + "…"


def explanation_char_count(exp: dict) -> int:
    """统计一张讲解卡的全部可见文字字符数（标题+副标题+关键词+小节标题/正文+记忆点）。"""
    total = len(exp.get("title") or "") + len(exp.get("subtitle") or "")
    total += sum(len(str(k)) for k in (exp.get("keywords") or []))
    for sec in exp.get("sections") or []:
        total += len(sec.get("heading") or "") + len(sec.get("text") or "")
    total += len(exp.get("takeaway") or "")
    return total


def _enforce_limit(exp: dict) -> None:
    """对整张讲解卡做硬截断，确保全部可见文字总数 <= EXPLAIN_CHAR_LIMIT。"""
    def total() -> int:
        return explanation_char_count(exp)

    # 1) 从最后一个多余的小节开始压缩：先截短正文，仍超限则整节移除
    while total() > EXPLAIN_CHAR_LIMIT and len(exp["sections"]) > 1:
        last = exp["sections"][-1]
        excess = total() - EXPLAIN_CHAR_LIMIT
        if len(last["text"]) > 40 and excess > 0:
            trim_len = max(40, len(last["text"]) - excess)
            last["text"] = _clip(last["text"], trim_len)
            if total() <= EXPLAIN_CHAR_LIMIT:
                break
        if total() > EXPLAIN_CHAR_LIMIT:
            exp["sections"].pop()

    # 2) 仅剩一节仍超限（极端情况）：依次压缩记忆点、关键词、副标题、正文
    if total() > EXPLAIN_CHAR_LIMIT and exp.get("takeaway"):
        excess = total() - EXPLAIN_CHAR_LIMIT
        t = exp["takeaway"]
        exp["takeaway"] = t[: max(0, len(t) - excess)].rstrip("…，。 ") if len(t) > excess else ""
    while total() > EXPLAIN_CHAR_LIMIT and exp.get("keywords"):
        exp["keywords"].pop()
    if total() > EXPLAIN_CHAR_LIMIT and exp.get("subtitle"):
        excess = total() - EXPLAIN_CHAR_LIMIT
        s = exp["subtitle"]
        exp["subtitle"] = s[: max(0, len(s) - excess)].rstrip("…，。 ")
    if total() > EXPLAIN_CHAR_LIMIT and exp["sections"]:
        sec = exp["sections"][0]
        excess = total() - EXPLAIN_CHAR_LIMIT
        sec["text"] = _clip(sec["text"], max(1, len(sec["text"]) - excess))
    while total() > EXPLAIN_CHAR_LIMIT and exp["sections"] and len(exp["sections"][0]["heading"]) > 2:
        exp["sections"][0]["heading"] = exp["sections"][0]["heading"][:-1]
    if total() > EXPLAIN_CHAR_LIMIT:
        # 最后兜底：截断正文，保证任何情况下都不超过上限
        excess = total() - EXPLAIN_CHAR_LIMIT
        if exp["sections"]:
            exp["sections"][0]["text"] = _clip(exp["sections"][0]["text"], max(1, len(exp["sections"][0]["text"]) - excess))
    exp["char_count"] = explanation_char_count(exp)


def normalize_explanation(data: dict, node_name: str, mode: str) -> dict | None:
    """把大模型返回的 JSON 规范化为统一的讲解卡结构，并强制执行 1000 字上限。"""
    if not isinstance(data, dict):
        return None
    raw_sections = data.get("sections")
    if not isinstance(raw_sections, list):
        return None

    title = _norm_text(data.get("title")) or _norm_text(node_name)
    subtitle = _norm_text(data.get("subtitle"))
    keywords: list[str] = []
    for kw in data.get("keywords") or []:
        k = _norm_text(kw)
        if k and len(k) <= 16 and k not in keywords and len(keywords) < 4:
            keywords.append(k)

    sections: list[dict] = []
    for item in raw_sections:
        if not isinstance(item, dict):
            continue
        heading = _clip(_norm_text(item.get("heading")), 16)
        text = _clip(_norm_text(item.get("text")), 280)
        if not text:
            continue
        icon = _norm_text(item.get("icon")).lower()
        if icon not in ICON_TYPES:
            icon = "idea"
        sections.append({"heading": heading or "要点", "icon": icon, "text": text})
        if len(sections) >= 4:
            break
    if not sections:
        return None

    exp = {
        "title": _clip(title, 30),
        "subtitle": _clip(subtitle, 60),
        "keywords": keywords,
        "sections": sections,
        "takeaway": _clip(_norm_text(data.get("takeaway")), 60),
        "mode": mode,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    _enforce_limit(exp)
    return exp


# ---------------------------------------------------------------------------
# 大模型生成
# ---------------------------------------------------------------------------
def _parse_json(raw: str) -> dict | None:
    if not raw:
        return None
    s = raw.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*```$", "", s)
    candidates = [s]
    start, end = s.find("{"), s.rfind("}")
    if start != -1 and end > start:
        candidates.append(s[start : end + 1])
    for c in candidates:
        try:
            data = json.loads(c)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            continue
    return None


def _context_text(ctx: dict) -> str:
    node = ctx["node"]
    lines = [
        f"知识点名称：{node['name']}",
        f"类型：{node.get('category') or '概念'}",
        f"所属目录：{ctx.get('directory_name') or '默认目录'}",
        f"资料中的描述：{node.get('description') or '（资料未给出直接描述）'}",
    ]
    neighbors = ctx.get("neighbors") or []
    if neighbors:
        rel_lines = []
        for nb in neighbors[:6]:
            other = nb["name"]
            relation = nb["relation"]
            if nb.get("outgoing"):
                rel_lines.append(f"{node['name']} —{relation}→ {other}")
            else:
                rel_lines.append(f"{other} —{relation}→ {node['name']}")
        lines.append("关联知识点（仅当前目录）：" + "；".join(rel_lines))
    else:
        lines.append("关联知识点：暂无")
    lines.append("请严格按【AI 知识讲解图文生成规范（简约版）】只输出 JSON；总字数目标 350~700 字，硬上限 1000 字。")
    return "\n".join(lines)


def _generate_with_llm(ctx: dict, s: Settings) -> dict | None:
    raw = chat_complete(
        [
            {"role": "system", "content": EXPLAIN_SKILL_PROMPT},
            {"role": "user", "content": _context_text(ctx)},
        ],
        settings=s,
        temperature=0.25,
        scene="explain",
    )
    data = _parse_json(raw)
    if not data:
        return None
    return normalize_explanation(data, ctx["node"]["name"], mode="llm")


# ---------------------------------------------------------------------------
# 离线智能模板（无大模型接口时的回退，同样受简约规范与 1000 字硬上限约束）
# ---------------------------------------------------------------------------
def _first_sentence(text: str) -> str:
    text = _norm_text(text)
    parts = [p.strip() for p in re.split(r"(?<=[。！？!?；;。])\s*", text) if p.strip()]
    return parts[0] if parts else text


def _template_explanation(ctx: dict) -> dict:
    node = ctx["node"]
    name = _norm_text(node["name"])
    desc = _norm_text(node.get("description"))
    category = _norm_text(node.get("category")) or "概念"
    dir_name = _norm_text(ctx.get("directory_name")) or "默认目录"
    neighbors = ctx.get("neighbors") or []

    if desc:
        subtitle = _clip(_first_sentence(desc), 52)
    else:
        subtitle = _clip(f"「{name}」：{category}类知识点，位于「{dir_name}」目录。", 52)

    keywords: list[str] = []

    def add_kw(value: str) -> None:
        k = _norm_text(value)
        if k and len(k) <= 16 and k not in keywords and len(keywords) < 4:
            keywords.append(k)

    if len(name) <= 16:
        add_kw(name)
    for nb in neighbors[:2]:
        add_kw(nb["name"])
    if len(keywords) < 2:
        add_kw(category)

    sections: list[dict] = []
    if desc:
        sections.append({"heading": "核心定义", "icon": "definition", "text": _clip(desc, 230)})
    else:
        sections.append(
            {
                "heading": "资料提示",
                "icon": "tip",
                "text": _clip(
                    f"当前资料没有给出「{name}」的直接定义。可以结合所属目录「{dir_name}」中的上下文来理解它的作用，"
                    "也可以点击下方「编辑」补充一句自己的说明，再重新生成讲解。",
                    200,
                ),
            }
        )

    if neighbors:
        rel_parts = []
        for nb in neighbors[:4]:
            other = nb["name"]
            relation = nb["relation"]
            if nb.get("outgoing"):
                rel_parts.append(f"「{name}」—{relation}→「{other}」")
            else:
                rel_parts.append(f"「{other}」—{relation}→「{name}」")
        link_text = "在知识网络中：" + "；".join(rel_parts) + "。先记住其中最直接的一两个联系，再通过它们理解它所在的位置。"
        sections.append({"heading": "关联脉络", "icon": "link", "text": _clip(link_text, 230)})

    tip_text = "先合上资料，用自己的话复述核心内容；再想一个课程中的例子，说明它解决了什么问题。能讲清楚，才是真的掌握。"
    sections.append({"heading": "学习提示", "icon": "idea", "text": tip_text})

    if neighbors:
        takeaway = _clip(f"抓住「{name}」的核心含义，再用一条关联关系把它和已学知识连起来。", 60)
    else:
        takeaway = _clip(f"一句话记住「{name}」：抓住核心定义，再尝试用自己的话复述一遍。", 60)

    exp = {
        "title": _clip(name, 30),
        "subtitle": subtitle,
        "keywords": keywords,
        "sections": sections[:4],
        "takeaway": takeaway,
        "mode": "template",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    _enforce_limit(exp)
    return exp


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------
def generate_explanation(ctx: dict, settings: Settings | None = None) -> dict:
    """生成单个知识点的简约图文讲解；配置大模型优先用模型，否则/失败时使用离线模板。"""
    s = settings or get_settings()
    if llm_enabled(s):
        try:
            result = _generate_with_llm(ctx, s)
            if result:
                return result
        except Exception:
            # 大模型接口异常时不影响可用性，自动回退到离线模板
            pass
    return _template_explanation(ctx)
