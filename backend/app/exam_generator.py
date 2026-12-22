"""模拟考试组卷：按难度与时长生成限时模拟卷（选择题:主观题 = 6:4）。

- 时长与题量：半小时 10 题（6+4）、1 小时 20 题（12+8）、2 小时 30 题（18+12）、3 小时 40 题（24+16）；
- 配置了真实大模型时，由 AI 根据给定知识点范围与难度分批出题（选择题含解析，主观题含参考答案/评分要点/解析）；
- 未配置或接口异常时，使用离线智能模板回退，仍保证题量、题型比例与结构完整。
"""
from __future__ import annotations

import json
import math
import random
import re
from collections import OrderedDict
from typing import Any

from app.config import Settings, get_settings
from app.llm import chat_complete, llm_enabled

# ------------------------------------------------------------------ 考试规则
CHOICE_SCORE = 2  # 选择题每题分值
SUBJECTIVE_SCORE = 10  # 主观题每题分值

EXAM_DURATIONS: dict[int, dict[str, Any]] = {
    30: {"minutes": 30, "label": "半小时", "choice": 6, "subjective": 4, "total": 10},
    60: {"minutes": 60, "label": "1小时", "choice": 12, "subjective": 8, "total": 20},
    120: {"minutes": 120, "label": "2小时", "choice": 18, "subjective": 12, "total": 30},
    180: {"minutes": 180, "label": "3小时", "choice": 24, "subjective": 16, "total": 40},
}
EXAM_RATIO_TEXT = "6:4"

EXAM_DIFFICULTIES: dict[str, dict[str, str]] = {
    "easy": {"key": "easy", "label": "简单", "desc": "侧重基本概念、定义与核心术语的识记"},
    "medium": {"key": "medium", "label": "中等", "desc": "侧重概念理解、辨析与简单应用"},
    "hard": {"key": "hard", "label": "困难", "desc": "侧重综合运用、深层辨析与边界情况"},
}

_MAX_TOPICS_IN_PROMPT = 28
_MAX_CHOICE_BATCH = 8
_MAX_SUBJECTIVE_BATCH = 5
_LLM_TIMEOUT = 90.0


def duration_config(duration_minutes: int) -> dict[str, Any] | None:
    return EXAM_DURATIONS.get(int(duration_minutes))


def exam_options_config() -> dict[str, Any]:
    return {
        "durations": [EXAM_DURATIONS[k] for k in sorted(EXAM_DURATIONS)],
        "difficulties": [EXAM_DIFFICULTIES[k] for k in ("easy", "medium", "hard")],
        "ratio": EXAM_RATIO_TEXT,
        "choice_score": CHOICE_SCORE,
        "subjective_score": SUBJECTIVE_SCORE,
        "rule_text": "选择题 : 主观题 = 6 : 4（按题量）；选择题每题 2 分，主观题每题 10 分",
    }


# ------------------------------------------------------------------ 文本与 JSON 工具
def _norm_text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _clip(text: str, limit: int) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _parse_json_items(raw: str) -> list[dict] | None:
    """从大模型输出中解析题目 JSON 数组（兼容 markdown 代码块与对象包装）。"""
    if not raw:
        return None
    s = raw.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*```$", "", s)
    candidates = [s]
    lb, rb = s.find("["), s.rfind("]")
    if lb != -1 and rb > lb:
        candidates.append(s[lb : rb + 1])
    lb, rb = s.find("{"), s.rfind("}")
    if lb != -1 and rb > lb:
        candidates.append(s[lb : rb + 1])
    for c in candidates:
        try:
            data = json.loads(c)
        except json.JSONDecodeError:
            continue
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
        if isinstance(data, dict):
            for key in ("questions", "items", "data", "result", "list"):
                val = data.get(key)
                if isinstance(val, list):
                    return [x for x in val if isinstance(x, dict)]
    return None


def _split_counts(total: int, max_batch: int) -> list[int]:
    if total <= 0:
        return []
    if total <= max_batch:
        return [total]
    batches = math.ceil(total / max_batch)
    base, rem = divmod(total, batches)
    return [base + 1] * rem + [base] * (batches - rem)


def _split_sentences(text: str) -> list[str]:
    text = _norm_text(text)
    if not text:
        return []
    parts = [p.strip() for p in re.split(r"(?<=[。！？!?；;])\s*|\s*\.\s+", text) if p and p.strip()]
    return parts or [text]


# ------------------------------------------------------------------ 提示词
_DIFFICULTY_GUIDE = {
    "easy": "难度：简单。侧重基本概念、定义、核心术语的识记与直接识别；题干直白，干扰项差异明显。",
    "medium": "难度：中等。侧重对概念的理解、辨析与简单应用，需要结合资料稍加分析；干扰项有一定迷惑性。",
    "hard": "难度：困难。侧重综合运用、深层辨析或边界情况，干扰项有较强迷惑性，但正确答案必须能从给定资料与知识点中找到依据。",
}

_CHOICE_SYSTEM = """你是严谨的课程考试命题专家。请根据给定的知识点（复习资料）和难度要求，编写单项选择题。
只输出一个 JSON 数组，不要输出 markdown 代码块、解释或任何额外文字。每道题的字段如下：
{"knowledge_point_ref":"K1","stem":"题干（不要在题干中标注选项字母）","options":["选项内容1","选项内容2","选项内容3","选项内容4"],"answer":"B","explanation":"解析：说明正确项为什么对，并简要指出主要干扰项错在哪里"}
命题要求：
1. 题目必须严格依据给出的知识点资料，不编造资料之外的数据、年份、人名或事实；资料没有涉及的内容不要出题。
2. 每题只有一个正确答案；4 个选项互不重复、长度相近、表述完整，不要出现“以上都对/都不对”。
3. knowledge_point_ref 必须使用给定知识点列表中的编号（如 K1）。
4. 题目数量必须与要求完全一致；同一批题目不要重复题干，尽量覆盖更多知识点。
5. explanation 要简洁说明依据，帮助学生复习。"""

_SUBJECTIVE_SYSTEM = """你是严谨的课程考试命题专家。请根据给定的知识点（复习资料）和难度要求，编写主观题（简答、辨析、说明或分析题），并给出参考答案、评分要点和解析。
只输出一个 JSON 数组，不要输出 markdown 代码块、解释或任何额外文字。每道题的字段如下：
{"knowledge_point_ref":"K1","stem":"主观题题干（要求考生用文字作答）","reference_answer":"参考答案（完整、简洁，可直接用于对照评分）","key_points":["得分要点1","得分要点2","得分要点3"],"explanation":"解题思路与易错点说明"}
命题要求：
1. 题目必须严格依据给出的知识点资料，不编造资料之外的数据、年份、人名或事实；资料没有涉及的内容不要出题。
2. 参考答案要覆盖核心知识点，表述清晰；key_points 为 3~5 条简短的评分要点，每条对应一个可判分的核心内容。
3. knowledge_point_ref 必须使用给定知识点列表中的编号（如 K1）。
4. 题目数量必须与要求完全一致；同一批题目不要重复题干，尽量覆盖更多知识点。"""


def _topics_block(topics: list[dict]) -> str:
    lines = []
    for i, t in enumerate(topics, 1):
        desc = _clip(_norm_text(t.get("description")), 220) or "（资料未给出直接描述）"
        rels = t.get("relations") or []
        rel_parts = []
        for r in rels[:4]:
            if r.get("outgoing"):
                rel_parts.append(f"「{t['name']}」—{r['relation']}→「{r['name']}」")
            else:
                rel_parts.append(f"「{r['name']}」—{r['relation']}→「{t['name']}」")
        rel_txt = "；".join(rel_parts) if rel_parts else "暂无"
        lines.append(
            f"[K{i}] {t['name']}（目录：{t.get('directory_name') or '默认目录'}；类型：{t.get('category') or '概念'}）\n"
            f"   描述：{desc}\n"
            f"   关联关系：{rel_txt}"
        )
    return "\n".join(lines)


def _user_prompt(kind: str, topics: list[dict], difficulty: str, n_request: int, batch_no: int, batch_total: int) -> str:
    if kind == "choice":
        task = f"请编写 {n_request} 道单项选择题，知识点乘难度需与下面范围一致。"
    else:
        task = f"请编写 {n_request} 道主观题，并给出参考答案、评分要点和解析。"
    return (
        f"{_DIFFICULTY_GUIDE[difficulty]}\n\n"
        f"【任务】{task}\n"
        f"这是第 {batch_no}/{batch_total} 批题目；请使用与其它批次不同的题干和出题角度，避免重复。\n\n"
        f"【给定知识点（仅可从中选题）】\n{_topics_block(topics)}\n\n"
        f"请严格只输出 JSON 数组，共 {n_request} 道题。"
    )


def _call_llm_items(system_prompt: str, user_prompt: str, settings: Settings) -> list[dict]:
    raw = chat_complete(
        [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
        settings=settings,
        temperature=0.3,
        timeout=_LLM_TIMEOUT,
        scene="exam_generate",
    )
    items = _parse_json_items(raw)
    if items is None:
        raise ValueError("大模型未返回可解析的 JSON 数组")
    return items


# ------------------------------------------------------------------ 规范化：选择题 / 主观题
def _resolve_topic(item: dict, topics: list[dict], fallback_index: int) -> dict:
    raw_ref = item.get("knowledge_point_ref")
    if raw_ref is None:
        raw_ref = item.get("ref")
    if raw_ref is None:
        raw_ref = item.get("knowledge_point") or item.get("knowledge_point_name")
    ref = _norm_text(raw_ref)
    m = re.match(r"^[Kk]\s*(\d+)$", ref)
    if m:
        idx = int(m.group(1)) - 1
        if 0 <= idx < len(topics):
            return topics[idx]
    for t in topics:
        if t["name"].casefold() == ref.casefold():
            return t
    return topics[fallback_index % len(topics)]


def _clean_option(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("text") or value.get("content") or value.get("label") or ""
    text = _norm_text(value)
    text = re.sub(r"^[A-Da-d][\.\、．:：\)）]\s*", "", text).strip()
    return text


def _normalize_answer(raw: Any, options: list[str]) -> str | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        if 0 <= raw < len(options):
            return chr(65 + raw)
        if 1 <= raw <= len(options):
            return chr(64 + raw)
        return None
    s = _norm_text(raw)
    if not s:
        return None
    up = s.upper()
    m = re.match(r"^([A-D])(?:[\.\、．:：\)）]|\s|$)", up)
    if m and len(up) <= 2 or (m and up[1:2] in ".、．:：)） "):
        return m.group(1)
    if len(up) == 1 and up in "ABCD":
        return up
    if up.isdigit():
        n = int(up)
        if 0 <= n < len(options):
            return chr(65 + n)
    for idx, opt in enumerate(options):
        if opt and (opt.casefold() == s.casefold() or opt.casefold() in s.casefold()):
            return chr(65 + idx)
    return None


def _normalize_choice(item: dict, topics: list[dict], fallback_index: int) -> dict | None:
    if not isinstance(item, dict):
        return None
    stem = _norm_text(item.get("stem") or item.get("question"))
    options_raw = item.get("options")
    if len(stem) < 6 or not isinstance(options_raw, list) or len(options_raw) != 4:
        return None
    options = [_clean_option(o) for o in options_raw]
    if any(not o for o in options):
        return None
    if len({o.casefold() for o in options}) < 4:
        return None
    answer = _normalize_answer(item.get("answer"), options)
    if not answer:
        return None
    explanation = _norm_text(item.get("explanation") or item.get("analysis"))
    if not explanation:
        explanation = f"正确答案是 {answer}：{options[ord(answer) - 65]}。"
    topic = _resolve_topic(item, topics, fallback_index)
    return {
        "type": "choice",
        "stem": _clip(stem, 400),
        "options": options,
        "answer": answer,
        "explanation": _clip(explanation, 500),
        "knowledge_point_id": topic["id"],
        "knowledge_point_name": topic["name"],
    }


def _normalize_subjective(item: dict, topics: list[dict], fallback_index: int) -> dict | None:
    if not isinstance(item, dict):
        return None
    stem = _norm_text(item.get("stem") or item.get("question"))
    reference = _norm_text(item.get("reference_answer") or item.get("answer"))
    if len(stem) < 6 or not reference:
        return None
    raw_points = item.get("key_points") or item.get("rubric") or item.get("scoring_points")
    key_points: list[str] = []
    if isinstance(raw_points, list):
        for p in raw_points:
            txt = _norm_text(p)
            if txt and len(txt) <= 120 and txt not in key_points:
                key_points.append(txt)
            if len(key_points) >= 6:
                break
    elif isinstance(raw_points, str):
        key_points = [_norm_text(x) for x in re.split(r"[；;\n]", raw_points) if _norm_text(x)][:6]
    if not key_points:
        for sent in _split_sentences(reference)[:4]:
            t = _clip(sent, 60)
            if t and t not in key_points:
                key_points.append(t)
    if not key_points:
        return None
    explanation = _norm_text(item.get("explanation") or item.get("analysis"))
    if not explanation:
        explanation = "参考答案：" + reference
    topic = _resolve_topic(item, topics, fallback_index)
    return {
        "type": "subjective",
        "stem": _clip(stem, 500),
        "reference_answer": _clip(reference, 900),
        "key_points": key_points[:5],
        "explanation": _clip(explanation, 900),
        "knowledge_point_id": topic["id"],
        "knowledge_point_name": topic["name"],
    }


# ------------------------------------------------------------------ 大模型分批出题
def _collect_llm_questions(
    kind: str, topics: list[dict], difficulty: str, count: int, settings: Settings, seen_stems: set[str]
) -> tuple[list[dict], bool]:
    """返回 (成功收集的题目, 大模型是否可用未中断)。"""
    if count <= 0:
        return [], True
    max_batch = _MAX_CHOICE_BATCH if kind == "choice" else _MAX_SUBJECTIVE_BATCH
    system_prompt = _CHOICE_SYSTEM if kind == "choice" else _SUBJECTIVE_SYSTEM
    normalize = _normalize_choice if kind == "choice" else _normalize_subjective
    results: list[dict] = []

    for attempt in range(2):
        missing = count - len(results)
        if missing <= 0:
            break
        counts = _split_counts(missing, max_batch)
        gained = 0
        for batch_no, n_req in enumerate(counts, 1):
            if len(results) >= count:
                break
            trust_prompt = _user_prompt(kind, topics, difficulty, n_req, batch_no, len(counts))
            try:
                items = _call_llm_items(system_prompt, trust_prompt, settings)
            except Exception:
                return results, False
            for item in items:
                if len(results) >= count:
                    break
                q = normalize(item, topics, len(results))
                if not q:
                    continue
                stem_key = re.sub(r"\s+", "", q["stem"]).casefold()
                if stem_key in seen_stems:
                    continue
                seen_stems.add(stem_key)
                results.append(q)
                gained += 1
            # 单个批次返回的过多题目也接受；若已满直接结束
        if len(results) >= count:
            break
        if gained == 0 and attempt == 0:
            continue  # 解析失败/无有效题时再尝试一次
        if gained == 0:
            break
    return results, True


# ------------------------------------------------------------------ 离线智能模板回退
_TEMPLATE_DISTRACTORS = [
    "「{name}」与「{other}」的含义完全相同，可以直接互相替代。",
    "「{name}」不属于本课程的知识范围，与「{dir}」目录中的内容无关。",
    "学习「{name}」只需要背下名称，不需要理解它的含义或用途。",
    "「{name}」只适用于与本课程无关的领域，不能用于分析或解决任何课程问题。",
    "「{name}」在任何情况下都不需要结合具体条件来分析。",
]


def _topic_core_sentence(topic: dict) -> str:
    desc = _norm_text(topic.get("description"))
    if desc:
        sentences = _split_sentences(desc)
        text = sentences[0] if sentences else desc
        if len(text) < 8 and len(desc) > len(text):
            text = desc
        return _clip(text, 100)
    name = topic["name"]
    dir_name = topic.get("directory_name") or "默认目录"
    category = topic.get("category") or "概念"
    rels = topic.get("relations") or []
    if rels:
        r = rels[0]
        if r.get("outgoing"):
            return f"「{name}」—{r['relation']}→「{r['name']}」"
        return f"「{r['name']}」—{r['relation']}→「{name}」"
    return f"「{name}」是「{dir_name}」目录下的{category}类知识点。"


def _relation_sentence(topic: dict) -> str:
    rels = topic.get("relations") or []
    if not rels:
        return ""
    parts = []
    for r in rels[:3]:
        if r.get("outgoing"):
            parts.append(f"「{topic['name']}」—{r['relation']}→「{r['name']}」")
        else:
            parts.append(f"「{r['name']}」—{r['relation']}→「{topic['name']}」")
    return "；".join(parts)


def _template_choice(topic: dict, topics: list[dict], difficulty: str, index: int) -> dict:
    name = topic["name"]
    dir_name = topic.get("directory_name") or "默认目录"
    category = topic.get("category") or "概念"
    key_core = _topic_core_sentence(topic)

    if difficulty == "easy":
        stem = f"关于知识点「{name}」，下列说法正确的是？"
        correct = key_core
    elif difficulty == "medium":
        stem = f"根据课程资料，下列对「{name}」的表述中，最准确的是？"
        return_rel = _relation_sentence(topic)
        correct = f"{key_core}（{return_rel}）" if return_rel and len(key_core) < 70 else key_core
    else:
        rel_text = _relation_sentence(topic)
        if rel_text:
            stem = f"关于「{name}」及其与其它知识点的关系，下列说法正确的是？"
            correct = f"{key_core}；并且 {rel_text}"
        else:
            stem = f"结合课程资料深入辨析：关于「{name}」，下列说法正确的是？"
            correct = key_core

    other = "其它无关学科"
    for cand in topics:
        if cand["name"] != name:
            other = cand["name"]
            break
    distractors: list[str] = []
    for i, tpl in enumerate(_TEMPLATE_DISTRACTORS):
        cand = tpl.format(name=name, other=other, dir=dir_name)
        if cand != correct and cand not in distractors:
            distractors.append(cand)
        if len(distractors) == 3:
            break
    while len(distractors) < 3:
        distractors.append(f"关于「{name}」的说法错误 {len(distractors) + 1}，与本课程资料不符。")

    correct_idx = index % 4
    options = []
    di = 0
    for slot in range(4):
        if slot == correct_idx:
            options.append(correct)
        else:
            options.append(distractors[di])
            di += 1
    answer = chr(65 + correct_idx)
    explanation = f"正确答案是 {answer}。{correct}。其余选项与课程资料不符，或属于绝对化、无关的表述。"
    return {
        "type": "choice",
        "stem": stem,
        "options": options,
        "answer": answer,
        "explanation": explanation,
        "knowledge_point_id": topic["id"],
        "knowledge_point_name": name,
    }


def _template_subjective(topic: dict, difficulty: str, index: int) -> dict:
    name = topic["name"]
    dir_name = topic.get("directory_name") or "默认目录"
    category = topic.get("category") or "概念"
    desc = _norm_text(topic.get("description"))
    rel_text = _relation_sentence(topic)
    key_core = _topic_core_sentence(topic)

    if difficulty == "easy":
        stem = f"请简述「{name}」的基本含义。"
    elif difficulty == "medium":
        stem = f"请结合课程资料，说明「{name}」的核心内容，并写出与之相关的一个知识点或关系。"
    else:
        stem = f"请综合运用课程知识，阐述「{name}」的核心内涵，并结合它与其他知识点的关系，说明应如何理解和应用。"

    context_sentence = f"「{name}」是「{dir_name}」目录下的{category}类知识点。"

    if desc:
        reference = _clip(desc, 320)
        if rel_text:
            reference = _clip(reference + " 关联关系：" + rel_text + "。", 520)
    else:
        reference = context_sentence + (f"它在知识网络中的关联包括：{rel_text}。" if rel_text else "")

    key_points: list[str] = []
    sentences = _split_sentences(desc)
    for s in sentences[:2]:
        p = _clip(s, 70)
        if p and p not in key_points:
            key_points.append(p)
    if rel_text:
        p = _clip(rel_text, 80)
        if p not in key_points:
            key_points.append(p)
    if len(key_points) < 2:
        p = _clip(context_sentence, 70)
        if p not in key_points:
            key_points.append(p)
    if len(key_points) < 3:
        key_points.append(f"能用自己的话说明「{name}」的含义或作用")
    key_points = key_points[:4]

    explanation = (
        f"本题考查对「{name}」的理解与表达。参考答案：{reference} "
        f"评分要点：{'；'.join(key_points)}。回答意思正确、要点齐全即可得分，言之有理可酌情给分。"
    )
    return {
        "type": "subjective",
        "stem": stem,
        "reference_answer": _clip(reference, 900),
        "key_points": key_points,
        "explanation": _clip(explanation, 900),
        "knowledge_point_id": topic["id"],
        "knowledge_point_name": name,
    }


# ------------------------------------------------------------------ 对外：生成整套试题
def generate_exam_questions(
    topics: list[dict], difficulty: str, duration_minutes: int, settings: Settings | None = None
) -> dict[str, Any]:
    """生成一套符合题量配比的试题（AI 优先，模板兜底）。"""
    s = settings or get_settings()
    conf = duration_config(duration_minutes)
    if not conf:
        raise ValueError("不支持的考试时长（仅支持 30 / 60 / 120 / 180 分钟）")
    if difficulty not in EXAM_DIFFICULTIES:
        raise ValueError("不支持的难度（仅支持 easy / medium / hard）")
    if not topics:
        raise ValueError("没有可用于出题的知识点")

    # 知识点过多时均匀抽样，避免提示词过长；保持原始顺序
    if len(topics) > _MAX_TOPICS_IN_PROMPT:
        step = len(topics) / _MAX_TOPICS_IN_PROMPT
        topics = [topics[int(i * step)] for i in range(_MAX_TOPICS_IN_PROMPT)]

    need_choice, need_subjective = conf["choice"], conf["subjective"]
    use_llm = llm_enabled(s)
    choice_llm: list[dict] = []
    subj_llm: list[dict] = []
    seen: set[str] = set()
    llm_ok = True

    if use_llm:
        choice_llm, ok1 = _collect_llm_questions("choice", topics, difficulty, need_choice, s, seen)
        if not ok1:
            llm_ok = False
        subj_llm, ok2 = _collect_llm_questions("subjective", topics, difficulty, need_subjective, s, seen)
        if not ok2:
            llm_ok = False

    choice_list = list(choice_llm[:need_choice])
    subj_list = list(subj_llm[:need_subjective])
    llm_choice_used = len(choice_list)
    llm_subj_used = len(subj_list)

    # 补齐：大模型不足或被禁用时用离线模板补足到精确数量
    ci = 0
    while len(choice_list) < need_choice:
        topic = topics[(len(choice_list) - llm_choice_used) % len(topics)]
        choice_list.append(_template_choice(topic, topics, difficulty, len(choice_list)))
        ci += 1
        if ci > 1000:
            break
    while len(subj_list) < need_subjective:
        topic = topics[(len(subj_list) - llm_subj_used) % len(topics)]
        subj_list.append(_template_subjective(topic, difficulty, len(subj_list)))

    choice_list = choice_list[:need_choice]
    subj_list = subj_list[:need_subjective]

    llm_total = llm_choice_used + llm_subj_used
    if llm_total == 0:
        mode = "template"
    elif llm_total == need_choice + need_subjective:
        mode = "llm"
    else:
        mode = "mixed"

    # 统一编号与分值：选择题在前、主观题在后
    questions: list[dict] = []
    for i, q in enumerate(choice_list, 1):
        q = dict(q)
        q["id"] = f"q{i}"
        q["index"] = i
        q["score"] = CHOICE_SCORE
        q["origin"] = "llm" if i <= llm_choice_used else "template"
        questions.append(q)
    offset = len(choice_list)
    for j, q in enumerate(subj_list, 1):
        q = dict(q)
        q["id"] = f"q{offset + j}"
        q["index"] = offset + j
        q["score"] = SUBJECTIVE_SCORE
        q["origin"] = "llm" if j <= llm_subj_used else "template"
        questions.append(q)

    total_score = need_choice * CHOICE_SCORE + need_subjective * SUBJECTIVE_SCORE
    return {
        "questions": questions,
        "choice_count": need_choice,
        "subjective_count": need_subjective,
        "total_questions": need_choice + need_subjective,
        "total_score": total_score,
        "choice_score": CHOICE_SCORE,
        "subjective_score": SUBJECTIVE_SCORE,
        "mode": mode,
        "llm_used": llm_total,
    }


# ------------------------------------------------------------------ 题目仓库抽题组卷
def _bank_topics_from_chosen(chosen: list[dict]) -> list[dict]:
    """根据从题库抽中的选择题，按章节汇总为生成主观题所用的知识点上下文。"""
    groups: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
    for item in chosen:
        uid = item.get("chapter_uid") or "bank"
        if uid not in groups:
            groups[uid] = {
                "id": uid,
                "name": f"{item.get('part_name') or '题库'} 第{item.get('chapter_key') or ''}章 {item.get('chapter_title') or ''}".strip(),
                "category": "题库章节",
                "directory_name": "题目仓库",
                "relations": [],
                "items": [],
            }
        groups[uid]["items"].append(item)
    topics: list[dict] = []
    for g in groups.values():
        snippets = []
        for it in g["items"][:3]:
            stem = _clip(_norm_text(it.get("stem")) or "（题干为图片，见原题图）", 70)
            exp = _clip(_norm_text(it.get("explanation")) or "（解析为图片，见原解析图）", 110)
            snippets.append(f"题目涉及：{stem}；解析要点：{exp}")
        topics.append(
            {
                "id": g["id"],
                "name": g["name"],
                "description": _clip("；".join(snippets), 420),
                "category": g["category"],
                "directory_name": g["directory_name"],
                "relations": [],
            }
        )
    return topics


def bank_choice_to_exam_question(item: dict) -> dict:
    """把题目仓库的一道可用单选题转换为模拟考试选择题结构（支持题干/选项/解析带图片）。"""
    options = [str(o).strip() for o in (item.get("options") or [])]
    answer = str(item.get("answer") or "").strip().upper()
    images = item.get("images") or {}

    def has_img(target: str) -> bool:
        return bool(images.get(target))

    if len(options) != 4 or any(not options[i] and not has_img(f"option:{letter}") for i, letter in enumerate("ABCD")):
        raise ValueError("题库题目不是可自动判分的四选一单选题（选项需有文字或图片）")
    if not str(item.get("stem") or "").strip() and not has_img("stem"):
        raise ValueError("题库题目缺少题干")
    if not str(item.get("explanation") or "").strip() and not has_img("explanation"):
        raise ValueError("题库题目缺少解析")
    if answer not in ("A", "B", "C", "D"):
        raise ValueError("题库题目不是可自动判分的四选一单选题")
    chapter_label = f"{item.get('part_name') or '题库'} · 第 {item.get('chapter_key') or ''} 章 {item.get('chapter_title') or ''}".strip()
    return {
        "type": "choice",
        "stem": str(item.get("stem") or "").strip(),
        "options": options,
        "answer": answer,
        "explanation": str(item.get("explanation") or "").strip(),
        "knowledge_point_id": f"bank:{item.get('id')}",
        "knowledge_point_name": chapter_label,
        "bank_question_id": item.get("id"),
        "bank_origin": item.get("origin") or "local",
        "images": images,
    }


def generate_bank_exam_questions(
    bank_questions: list[dict],
    difficulty: str,
    duration_minutes: int,
    settings: Settings | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """题目仓库组卷：随机抽取选择题 + 按同范围/难度生成主观题（保持 6:4 配比）。

    bank_questions 为已过滤的可自动判分题库单选题；返回结构与 generate_exam_questions 一致。
    """
    s = settings or get_settings()
    conf = duration_config(duration_minutes)
    if not conf:
        raise ValueError("不支持的考试时长（仅支持 30 / 60 / 120 / 180 分钟）")
    if difficulty not in EXAM_DIFFICULTIES:
        raise ValueError("不支持的难度（仅支持 easy / medium / hard）")
    need_choice, need_subjective = conf["choice"], conf["subjective"]
    if len(bank_questions) < need_choice:
        raise ValueError(f"题库当前范围内只有 {len(bank_questions)} 道可用选择题，不足本卷所需 {need_choice} 道，请扩大分类范围、缩短时长或先导入更多题库题目")

    chooser = rng or random.SystemRandom()
    chosen = chooser.sample(bank_questions, need_choice)
    choice_list: list[dict] = []
    for item in chosen:
        q = bank_choice_to_exam_question(item)
        q["origin"] = "bank"
        choice_list.append(q)

    # 主观题：以抽中的题库选择题所属章节/解析要点为范围，按难度由 AI 生成；无接口或不足时模板兜底
    topics = _bank_topics_from_chosen(chosen)
    seen: set[str] = set()
    subj_llm: list[dict] = []
    if llm_enabled(s):
        subj_llm, _ok = _collect_llm_questions("subjective", topics, difficulty, need_subjective, s, seen)
    llm_subj_used = len(subj_llm[:need_subjective])
    subj_list = list(subj_llm[:need_subjective])
    while len(subj_list) < need_subjective:
        topic = topics[(len(subj_list) - llm_subj_used) % len(topics)]
        subj_list.append(_template_subjective(topic, difficulty, len(subj_list)))
    subj_list = subj_list[:need_subjective]

    if llm_subj_used == need_subjective:
        mode = "bank_ai"
    elif llm_subj_used > 0:
        mode = "bank_mixed"
    else:
        mode = "bank_template"

    questions: list[dict] = []
    for i, q in enumerate(choice_list, 1):
        q = dict(q)
        q["id"] = f"q{i}"
        q["index"] = i
        q["score"] = CHOICE_SCORE
        questions.append(q)
    offset = len(choice_list)
    for j, q in enumerate(subj_list, 1):
        q = dict(q)
        q["id"] = f"q{offset + j}"
        q["index"] = offset + j
        q["score"] = SUBJECTIVE_SCORE
        q["origin"] = "llm" if j <= llm_subj_used else "template"
        questions.append(q)

    total_score = need_choice * CHOICE_SCORE + need_subjective * SUBJECTIVE_SCORE
    return {
        "questions": questions,
        "choice_count": need_choice,
        "subjective_count": need_subjective,
        "total_questions": need_choice + need_subjective,
        "total_score": total_score,
        "choice_score": CHOICE_SCORE,
        "subjective_score": SUBJECTIVE_SCORE,
        "mode": mode,
        "bank_choice_used": need_choice,
        "llm_subjective_used": llm_subj_used,
    }
