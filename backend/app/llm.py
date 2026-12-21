"""问答生成：优先走可配置的 OpenAI 兼容接口，未配置时返回/流式输出模拟回答。"""
from __future__ import annotations

import json
import time
from collections.abc import Iterator

import httpx

from app.config import Settings, get_settings

_SYSTEM_PROMPT = (
    "你是一名严谨的学习助手。请仅依据下方提供的资料回答问题，并在结尾标注引用来源编号（如 [来源1]）。"
    "若资料不足以回答，请明确说明并建议补充资料或调整问题。"
)


def _build_messages(question: str, contexts: list[str]) -> list[dict]:
    ctx = "\n\n".join(f"[来源{i}]\n{c}" for i, c in enumerate(contexts, 1))
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": f"资料：\n{ctx}\n\n问题：{question}"},
    ]


def _mock_answer(question: str, contexts: list[str]) -> str:
    lines = [f"[来源{i}] {c[:180]}" for i, c in enumerate(contexts, 1)]
    return (
        "（模拟回答）已基于知识库检索到相关内容；接入真实大模型后将给出带来源依据的解释。\n\n"
        f"你的问题：{question}\n\n" + "\n\n".join(lines)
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


def answer_question(question: str, contexts: list[str], settings: Settings | None = None) -> str:
    s = settings or get_settings()
    if (not s.llm_mock) and bool(s.llm_api_key):
        return _api_answer(question, contexts, s)
    return _mock_answer(question, contexts)


def stream_answer(question: str, contexts: list[str], settings: Settings | None = None) -> Iterator[str]:
    """流式输出回答文本片段（供 SSE 接口使用）。"""
    s = settings or get_settings()
    if (not s.llm_mock) and bool(s.llm_api_key):
        yield from _api_stream(question, contexts, s)
    else:
        yield from _mock_stream(question, contexts)


def _api_answer(question: str, contexts: list[str], s: Settings) -> str:
    url = s.llm_api_base.rstrip("/") + "/chat/completions"
    payload = {
        "model": s.llm_model,
        "messages": _build_messages(question, contexts),
        "temperature": 0.2,
    }
    resp = httpx.post(url, headers={"Authorization": f"Bearer {s.llm_api_key}"}, json=payload, timeout=120)
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]


def _mock_stream(question: str, contexts: list[str]) -> Iterator[str]:
    text = _mock_answer(question, contexts)
    step = 10
    for i in range(0, len(text), step):
        yield text[i : i + step]
        time.sleep(0.03)


def _api_stream(question: str, contexts: list[str], s: Settings) -> Iterator[str]:
    url = s.llm_api_base.rstrip("/") + "/chat/completions"
    payload = {
        "model": s.llm_model,
        "messages": _build_messages(question, contexts),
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
