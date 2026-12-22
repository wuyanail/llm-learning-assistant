"""问答生成：优先走可配置的 OpenAI 兼容接口，未配置时返回/流式输出模拟回答。"""
from __future__ import annotations

import json
import time
from collections.abc import Iterator

import httpx

from app.config import Settings, get_settings

_BASE_SYSTEM_PROMPT = (
    "你是 LLM 学习助手，一名友好、严谨的通用 AI 学习助手。你可以进行日常交流，也可以回答计算机、数学、"
    "自然科学、人文通识等各领域的问题，不必局限于用户上传的资料。回答要准确、清晰、有条理，使用用户提问所用的语言"
    "（默认中文）；计算题可给出必要步骤，概念题可结合通俗例子；不确定或信息可能过时时请说明，不要编造事实或来源。"
)

_CONTEXT_SYSTEM_PROMPT = (
    _BASE_SYSTEM_PROMPT
    + "\n\n下方会附带从用户知识库检索到的参考资料，请按以下规则使用："
    "1）如果资料与当前问题相关，请优先参考资料回答，并在使用资料的语句后标注对应来源编号（如 [来源1]）；"
    "2）如果资料与问题无关、资料不足或没有提供资料，请直接使用你已有的通用知识正常回答，"
    "不要以“资料没有涉及”“资料不足”为由拒绝回答；"
    "3）只标注真正引用到的来源编号，不要虚构引用；资料与可靠常识冲突时以可靠常识为准并说明。"
)


def _clean_history(history: list[dict] | None, question: str = "") -> list[dict]:
    """只保留最近的 user/assistant 文本轮次，过滤掉 system 指令与异常内容。"""
    if not history:
        return []
    cleaned: list[dict] = []
    for item in history[-14:]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        content = str(item.get("content") or "").strip()
        if role in ("user", "assistant") and content and not content.startswith("⚠️"):
            cleaned.append({"role": role, "content": content[:8000]})
    cleaned = cleaned[-12:]
    if (
        cleaned
        and cleaned[-1]["role"] == "user"
        and question
        and cleaned[-1]["content"].strip() == question.strip()
    ):
        cleaned = cleaned[:-1]
    return cleaned


def _build_messages(question: str, contexts: list[str] | None = None, history: list[dict] | None = None) -> list[dict]:
    """构造通用对话消息：系统提示 + 多轮历史 + 当前问题（有检索资料时作为附加参考资料）。"""
    contexts = [c for c in (contexts or []) if str(c).strip()]
    turns = _clean_history(history, question)
    messages: list[dict] = [
        {"role": "system", "content": _CONTEXT_SYSTEM_PROMPT if contexts else _BASE_SYSTEM_PROMPT}
    ]
    messages.extend(turns)
    if contexts:
        ctx = "\n\n".join(f"[来源{i}]\n{c}" for i, c in enumerate(contexts, 1))
        messages.append(
            {
                "role": "user",
                "content": f"以下是从用户知识库检索到的参考资料（可能与问题相关，也可能无关）：\n\n{ctx}\n\n用户当前问题：{question}",
            }
        )
    else:
        messages.append({"role": "user", "content": question})
    return messages


def _mock_answer(question: str, contexts: list[str] | None = None, history: list[dict] | None = None) -> str:
    contexts = [c for c in (contexts or []) if str(c).strip()]
    turns = _clean_history(history, question)
    history_note = f"（已携带最近 {len(turns)} 条对话上下文）\n\n" if turns else ""
    if contexts:
        lines = [f"[来源{i}] {c[:180]}" for i, c in enumerate(contexts, 1)]
        return (
            "（模拟回答）已读取知识库参考资料，可参考资料回答；未配置真实大模型时这里仅展示模拟结果。\n\n"
            f"{history_note}你的问题：{question}\n\n" + "\n\n".join(lines)
        )
    return (
        "（模拟回答）这是通用 AI 对话回复，不需要依赖上传的课程资料；接入真实大模型后将给出完整回答。\n\n"
        f"{history_note}你的问题：{question}"
    )


def llm_enabled(settings: Settings | None = None) -> bool:
    """是否启用了真实大模型接口（否则走模拟/规则回退）。"""
    s = settings or get_settings()
    return (not s.llm_mock) and bool(s.llm_api_key)


def chat_complete(
    messages: list[dict],
    settings: Settings | None = None,
    temperature: float = 0.2,
    timeout: float = 120.0,
) -> str:
    """通用的 OpenAI 兼容对话补全（非流式），返回助手文本。"""
    s = settings or get_settings()
    url = s.llm_api_base.rstrip("/") + "/chat/completions"
    resp = httpx.post(
        url,
        headers={"Authorization": f"Bearer {s.llm_api_key}"},
        json={"model": s.llm_model, "messages": messages, "temperature": temperature},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]


def answer_question(
    question: str,
    contexts: list[str] | None = None,
    settings: Settings | None = None,
    history: list[dict] | None = None,
) -> str:
    s = settings or get_settings()
    if (not s.llm_mock) and bool(s.llm_api_key):
        return _api_answer(question, contexts or [], s, history=history)
    return _mock_answer(question, contexts, history)


def stream_answer(
    question: str,
    contexts: list[str] | None = None,
    settings: Settings | None = None,
    history: list[dict] | None = None,
) -> Iterator[str]:
    """流式输出回答文本片段（供 SSE 接口使用）。"""
    s = settings or get_settings()
    if (not s.llm_mock) and bool(s.llm_api_key):
        yield from _api_stream(question, contexts or [], s, history=history)
    else:
        yield from _mock_stream(question, contexts, history)


def _api_answer(question: str, contexts: list[str], s: Settings, history: list[dict] | None = None) -> str:
    url = s.llm_api_base.rstrip("/") + "/chat/completions"
    payload = {
        "model": s.llm_model,
        "messages": _build_messages(question, contexts, history),
        "temperature": 0.2,
    }
    resp = httpx.post(url, headers={"Authorization": f"Bearer {s.llm_api_key}"}, json=payload, timeout=120)
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]


def _mock_stream(question: str, contexts: list[str] | None = None, history: list[dict] | None = None) -> Iterator[str]:
    text = _mock_answer(question, contexts, history)
    step = 10
    for i in range(0, len(text), step):
        yield text[i : i + step]
        time.sleep(0.03)


def _api_stream(
    question: str,
    contexts: list[str],
    s: Settings,
    history: list[dict] | None = None,
) -> Iterator[str]:
    url = s.llm_api_base.rstrip("/") + "/chat/completions"
    payload = {
        "model": s.llm_model,
        "messages": _build_messages(question, contexts, history),
        "temperature": 0.2,
        "stream": True,
    }
    with httpx.stream(
        "POST",
        url,
        headers={"Authorization": f"Bearer {s.llm_api_key}"},
        json=payload,
        timeout=120,
    ) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line or not line.startswith("data:"):
                continue
            data = line[len("data:") :].strip()
            if data == "[DONE]":
                break
            try:
                delta = json.loads(data)["choices"][0].get("delta", {})
            except (json.JSONDecodeError, KeyError, IndexError):
                continue
            content = delta.get("content")
            if content:
                yield content
