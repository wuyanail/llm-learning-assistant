"""题库 AI 兜底整理：仅对本地规则无法完整拆分的异常题按批调用大模型，并按题目内容缓存结果。"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from app.config import Settings
from app.exam_generator import _parse_json_items
from app.llm import chat_complete, llm_enabled

_AI_BATCH_SIZE = 6
_PROMPT_VERSION = "qb-organize-v1"
_SYSTEM_PROMPT = """你是严谨的题库整理助手。用户会给出一组「题目原文 + 对应解析原文」的异常题（通常是 PDF 文本层导致选项错位、标签缺失或公式乱码），请把它们整理成结构化题目。
只输出一个 JSON 数组，不要输出 markdown 代码块或任何额外文字。每道题字段：
{"index":0,"stem":"题干（不要包含 A/B/C/D 选项）","options":["选项A内容","选项B内容","选项C内容","选项D内容"],"answer":"答案","explanation":"解析"}
整理要求：
1. 必须以题目原文和解析原文为依据，不要编造原文没有的事实、数据或公式；原文乱码无法恢复时保留原意或标注「（见原题）」，不要臆造。
2. options 必须是 4 个非空字符串并分别对应 A、B、C、D；若原题选项是图片导致文本为空，请依据解析中的线索尽量写出各选项的文字描述，确实无法区分时写「见原题图示（A/B/C/D）」但不能留空。
3. answer 保持解析册给出的答案字母或序号（可能为多选如 C、D，或多空如 ①C ②D ③A），不要改变答案。
4. explanation 保留解析的核心推理过程，条理清晰；可以适度分段，但不要删掉关键结论。
5. index 必须严格对应输入列表中的题目编号，从 0 开始。"""


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _clean_option(value: Any) -> str:
    text = _clean(value)
    return re.sub(r"^[A-Da-d]\s*[．.、]\s*", "", text).strip()


def _normalize_item(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    stem = _clean(item.get("stem") or item.get("question"))
    options_raw = item.get("options")
    if not stem or not isinstance(options_raw, list) or len(options_raw) != 4:
        return None
    options = [_clean_option(x) for x in options_raw]
    if any(not x for x in options):
        return None
    answer = _clean(item.get("answer"))
    if not answer or len(answer) > 40:
        return None
    explanation = _clean(item.get("explanation") or item.get("analysis"))
    if not explanation:
        return None
    return {"stem": stem, "options": options, "answer": answer, "explanation": explanation}


def organize_unresolved(items: list[dict], settings: Settings, store, use_ai: bool = True) -> tuple[dict[int, dict], dict[str, int]]:
    """整理本地解析失败的题目。

    items 每项：{"index": int, "raw_question": str, "raw_solution": str, ...}
    返回 (结果映射 {index: {stem, options, answer, explanation}}, 统计 {"ai_calls","cache_hits","ai_failed"})。
    """
    stats = {"ai_calls": 0, "cache_hits": 0, "ai_failed": 0}
    results: dict[int, dict] = {}
    if not items or not use_ai or not llm_enabled(settings):
        return results, stats

    misses: list[tuple[int, dict, str]] = []
    for item in items:
        raw_key = f"{_PROMPT_VERSION}\n{item.get('raw_question', '')}\n---\n{item.get('raw_solution', '')}"
        key = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        cached = store.cache_get(key)
        if cached:
            norm = _normalize_item(cached)
            if norm:
                results[item["index"]] = norm
                stats["cache_hits"] += 1
                continue
        misses.append((item["index"], item, key))

    for start in range(0, len(misses), _AI_BATCH_SIZE):
        batch = misses[start : start + _AI_BATCH_SIZE]
        user_parts = []
        for local_idx, (_orig_idx, item, _key) in enumerate(batch):
            user_parts.append(
                f"【第 {local_idx} 题】（index={local_idx}）\n"
                f"题目原文：\n{item.get('raw_question', '')}\n"
                f"对应解析原文：\n{item.get('raw_solution', '')}"
            )
        user_msg = "请整理以下异常题，只输出 JSON 数组：\n\n" + "\n\n========\n\n".join(user_parts)
        try:
            raw = chat_complete(
                [{"role": "system", "content": _SYSTEM_PROMPT}, {"role": "user", "content": user_msg}],
                settings=settings,
                temperature=0.1,
                timeout=90.0,
                scene="question_ai",
            )
            parsed = _parse_json_items(raw)
        except Exception:
            parsed = None
        stats["ai_calls"] += 1
        if not parsed:
            stats["ai_failed"] += len(batch)
            continue
        by_index: dict[int, dict] = {}
        for pos, obj in enumerate(parsed):
            if not isinstance(obj, dict):
                continue
            try:
                idx = int(obj.get("index", pos))
            except (TypeError, ValueError):
                idx = pos
            by_index[idx] = obj
        for local_idx, (orig_idx, item, key) in enumerate(batch):
            obj = by_index.get(local_idx)
            norm = _normalize_item(obj) if obj else None
            if not norm:
                stats["ai_failed"] += 1
                continue
            results[orig_idx] = norm
            try:
                store.cache_set(key, norm)
            except Exception:
                pass
    return results, stats
