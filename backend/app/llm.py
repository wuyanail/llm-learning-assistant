"""问答生成：优先走可配置的 OpenAI 兼容接口，未配置时返回模拟回答。"""
from __future__ import annotations

import httpx

from app.config import Settings, get_settings


def answer_question(question: str, contexts: list[str], settings: Settings | None = None) -> str:
    s = settings or get_settings()
    use_api = (not s.llm_mock) and bool(s.llm_api_key)
    if use_api:
        return _api_answer(question, contexts, s)
    return _mock_answer(question, contexts)


def _mock_answer(question: str, contexts: list[str]) -> str:
    lines = [f"[来源{i}] {c[:180]}" for i, c in enumerate(contexts, 1)]
    return (
        "（模拟回答）已基于知识库检索到相关内容；接入真实大模型后将给出带来源依据的解释。\n\n"
        f"你的问题：{question}\n\n" + "\n\n".join(lines)
    )


def _api_answer(question: str, contexts: list[str], s: Settings) -> str:
    url = s.llm_api_base.rstrip("/") + "/chat/completions"
    system = (
        "你是一名严谨的学习助手。请仅依据下方提供的资料回答问题，并在结尾标注引用来源编号（如 [来源1]）。"
        "若资料不足以回答，请明确说明并建议补充资料或调整问题。"
    )
    ctx = "\n\n".join(f"[来源{i}]\n{c}" for i, c in enumerate(contexts, 1))
    resp = httpx.post(
        url,
        headers={"Authorization": f"Bearer {s.llm_api_key}"},
        json={
            "model": s.llm_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": f"资料：\n{ctx}\n\n问题：{question}"},
            ],
            "temperature": 0.2,
        },
        timeout=120,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]
