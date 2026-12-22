"""问答生成：优先走可配置的 OpenAI 兼容接口，未配置时返回/流式输出模拟回答。"""
from __future__ import annotations

import json
import time
from collections.abc import Iterator

import httpx

from app.config import Settings, get_settings
from app.usage_store import record_usage_event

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


def _estimate_tokens(text: str | None) -> int:
    """无 usage 返回时的保守估算：CJK 字符约 1 token，其它字符约 4 字符 1 token。"""
    value = str(text or "")
    if not value:
        return 0
    cjk = sum(1 for ch in value if "\u3000" <= ch <= "\u9fff")
    other = len(value) - cjk
    return max(1, int(cjk + other / 4 + 0.5))


def _messages_prompt_tokens(messages: list[dict]) -> int:
    return max(1, sum(_estimate_tokens(str(m.get("content") or "")) + 4 for m in messages))


def _read_usage(data: object) -> tuple[int, int, int] | None:
    """解析 OpenAI 兼容接口的 usage：支持 prompt/completion 及 input/output 两种命名。"""
    if not isinstance(data, dict):
        return None
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return None
    p = usage.get("prompt_tokens", usage.get("input_tokens"))
    c = usage.get("completion_tokens", usage.get("output_tokens"))
    t = usage.get("total_tokens")
    if p is None and c is None and t is None:
        return None
    p = int(p or 0)
    c = int(c or 0)
    t = int(t if t is not None else p + c)
    if p + c == 0 and t > 0:
        p = t
    return p, c, t


def _record_llm_usage(
    messages: list[dict],
    scene: str,
    s: Settings,
    usage: tuple[int, int, int] | None,
    answer: str,
    elapsed_ms: int,
    success: bool = True,
    error: str = "",
    user_id: str | None = None,
    username: str | None = None,
) -> None:
    if success:
        if usage:
            p, c, t = usage
            estimated = False
        else:
            p = _messages_prompt_tokens(messages)
            c = _estimate_tokens(answer)
            t = p + c
            estimated = True
        record_usage_event(
            call_type="llm", scene=scene, model=s.llm_model, prompt_tokens=p, completion_tokens=c,
            total_tokens=t, estimated=estimated, success=True, duration_ms=elapsed_ms,
            user_id=user_id, username=username,
        )
    else:
        record_usage_event(
            call_type="llm", scene=scene, model=s.llm_model, prompt_tokens=0, completion_tokens=0,
            total_tokens=0, estimated=False, success=False, duration_ms=elapsed_ms, error=error[:300],
            user_id=user_id, username=username,
        )


def chat_complete(
    messages: list[dict],
    settings: Settings | None = None,
    temperature: float = 0.2,
    timeout: float = 120.0,
    scene: str = "llm",
) -> str:
    """通用的 OpenAI 兼容对话补全（非流式），返回助手文本，并记录调用量/成本。"""
    s = settings or get_settings()
    url = s.llm_api_base.rstrip("/") + "/chat/completions"
    started = time.perf_counter()
    try:
        resp = httpx.post(
            url,
            headers={"Authorization": f"Bearer {s.llm_api_key}"},
            json={"model": s.llm_model, "messages": messages, "temperature": temperature},
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        _record_llm_usage(messages, scene, s, _read_usage(data), content, int(round((time.perf_counter() - started) * 1000)))
        return content
    except Exception as e:
        elapsed = int(round((time.perf_counter() - started) * 1000))
        _record_llm_usage(messages, scene, s, None, "", elapsed, success=False, error=f"{type(e).__name__}: {e}")
        raise


def answer_question(
    question: str,
    contexts: list[str] | None = None,
    settings: Settings | None = None,
    history: list[dict] | None = None,
    scene: str = "chat",
) -> str:
    s = settings or get_settings()
    if (not s.llm_mock) and bool(s.llm_api_key):
        return _api_answer(question, contexts or [], s, history=history, scene=scene)
    return _mock_answer(question, contexts, history)


def stream_answer(
    question: str,
    contexts: list[str] | None = None,
    settings: Settings | None = None,
    history: list[dict] | None = None,
    scene: str = "chat",
    user_id: str | None = None,
    username: str | None = None,
) -> Iterator[str]:
    """流式输出回答文本片段（供 SSE 接口使用）。"""
    s = settings or get_settings()
    if (not s.llm_mock) and bool(s.llm_api_key):
        yield from _api_stream(
            question, contexts or [], s, history=history, scene=scene, user_id=user_id, username=username,
        )
    else:
        yield from _mock_stream(question, contexts, history)


def _api_answer(
    question: str, contexts: list[str], s: Settings, history: list[dict] | None = None, scene: str = "chat",
) -> str:
    return chat_complete(
        _build_messages(question, contexts, history), settings=s, temperature=0.2, timeout=120, scene=scene,
    )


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
    scene: str = "chat",
    user_id: str | None = None,
    username: str | None = None,
) -> Iterator[str]:
    url = s.llm_api_base.rstrip("/") + "/chat/completions"
    messages = _build_messages(question, contexts, history)
    payload = {
        "model": s.llm_model,
        "messages": messages,
        "temperature": 0.2,
        "stream": True,
        # OpenAI 兼容接口：让最后一个分片携带 usage，便于精确统计 token 与成本
        "stream_options": {"include_usage": True},
    }
    started = time.perf_counter()
    pieces: list[str] = []
    usage: tuple[int, int, int] | None = None
    completed = False
    err_text = ""
    try:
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
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                u = _read_usage(obj)
                if u:
                    usage = u
                choices = obj.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                content = delta.get("content")
                if content:
                    pieces.append(content)
                    yield content
        completed = True
    except Exception as e:
        err_text = f"{type(e).__name__}: {e}"
        raise
    finally:
        elapsed = int(round((time.perf_counter() - started) * 1000))
        _record_llm_usage(
            messages, scene, s, usage, "".join(pieces), elapsed, success=completed,
            error="" if completed else (err_text or "流式响应中断"),
            user_id=user_id, username=username,
        )
