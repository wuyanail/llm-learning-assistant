"""智能问答：检索 -> 组装上下文 -> 调用模型 -> 返回 / 流式输出回答与引用来源。

带 AI 回答缓存：相似提问（规范化/同义表达）在相同模型、参考资料与对话历史范围内可复用成功回答，
命中时不调用外部 API；缓存不可用时自动回退 SQLite/正常调用。
"""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.auth import current_user
from app.config import get_settings
from app.embedding import get_embedder
from app.llm import answer_question, llm_enabled, stream_answer
from app.qa_cache_store import (
    context_fingerprint, get_qa_cache_store, history_fingerprint, normalize_question,
)
from app.store import get_store
from app.usage_store import record_ai_cache_lookup

router = APIRouter()


class AskRequest(BaseModel):
    question: str
    # 当前聊天的历史消息（只接受 user / assistant，后端会清洗并截取最近轮次）
    history: list[dict] = []


def _retrieve(question: str) -> tuple[list[str], list[dict]]:
    s = get_settings()
    query_embedding = get_embedder().embed([question])[0]
    result = get_store().query(query_embedding, s.top_k)
    documents = (result.get("documents") or [[]])[0]
    metadatas = (result.get("metadatas") or [[]])[0]
    distances = (result.get("distances") or [[]])[0]
    sources = [
        {
            "source": metadatas[i].get("source"),
            "chunk": metadatas[i].get("chunk"),
            "score": round(1 - distances[i], 4),
        }
        for i in range(len(documents))
    ]
    return documents, sources


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _cited_sources(answer: str, sources: list[dict]) -> list[dict]:
    """仅保留回答中实际标注了 [来源N] 的检索来源，普通对话不使用资料时不展示无关 PDF。"""
    used = {int(n) for n in re.findall(r"\[来源\s*(\d+)\]", answer or "")}
    return [s for i, s in enumerate(sources, 1) if i in used]


def _qa_cache_scope(question: str, documents: list[str], history: list[dict] | None) -> dict | None:
    """构建回答缓存匹配范围；未启用缓存或未启用真实模型时返回 None（模拟回答不缓存）。"""
    settings = get_settings()
    if not settings.qa_cache_enabled or not llm_enabled(settings):
        return None
    normalized = normalize_question(question)
    if not normalized:
        return None
    return {
        "settings": settings,
        "normalized": normalized,
        "context_hash": context_fingerprint(documents),
        "history_hash": history_fingerprint(history, question),
    }


def _cached_answer(scope: dict | None) -> dict | None:
    if not scope:
        return None
    try:
        s = scope["settings"]
        hit = get_qa_cache_store().lookup(
            scope["normalized"], s.llm_model, scope["context_hash"], scope["history_hash"],
            threshold=s.qa_cache_similarity_threshold, ttl_days=s.qa_cache_ttl_days,
        )
        record_ai_cache_lookup(bool(hit), str((hit or {}).get("matched") or ""))
        return hit
    except Exception:
        record_ai_cache_lookup(False, "error")
        return None  # 缓存出错不影响真实问答


def _save_cached_answer(scope: dict | None, question: str, answer: str, sources: list[dict]) -> None:
    if not scope or not (answer or "").strip() or answer.lstrip().startswith("⚠️"):
        return
    try:
        s = scope["settings"]
        get_qa_cache_store().save(
            scope["normalized"], question, s.llm_model, scope["context_hash"], scope["history_hash"],
            answer, sources, ttl_days=s.qa_cache_ttl_days,
        )
    except Exception:
        pass  # 写缓存失败不影响回答返回


@router.post("/qa/ask")
def ask(req: AskRequest, request: Request) -> dict:
    current_user(request)  # 同时绑定本次调用归属的用户
    question = (req.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空")
    # 有检索资料时作为可选参考资料；没有资料或资料无关时也照常使用通用 AI 回答
    documents, sources = _retrieve(question)
    scope = _qa_cache_scope(question, documents, req.history)
    cached = _cached_answer(scope)
    if cached:
        return {"answer": cached["answer"], "sources": cached.get("sources") or [], "cached": True}
    answer = answer_question(question, documents, history=req.history)
    final_sources = _cited_sources(answer, sources)
    _save_cached_answer(scope, question, answer, final_sources)
    return {"answer": answer, "sources": final_sources, "cached": False}


@router.post("/qa/ask/stream")
def ask_stream(req: AskRequest, request: Request) -> StreamingResponse:
    user = current_user(request)
    question = (req.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空")
    documents, sources = _retrieve(question)
    scope = _qa_cache_scope(question, documents, req.history)
    cached = _cached_answer(scope)

    def gen():
        if cached:
            # 命中回答缓存：直接流式输出缓存内容，不调用外部模型
            yield _sse({"type": "sources", "sources": cached.get("sources") or []})
            yield _sse({"type": "cache", "hit": True})
            answer_text = cached["answer"]
            for i in range(0, len(answer_text), 24):
                yield _sse({"type": "token", "content": answer_text[i:i + 24]})
            yield _sse({"type": "sources", "sources": cached.get("sources") or []})
            yield _sse({"type": "done"})
            return
        # 流式生成器在线程池中逐块恢复（跨上下文），因此把用户显式传给计量记录；
        # 资料只是可选增强：无论是否有资料，都走同一套通用 AI 回答（模型可忽略无关资料）
        yield _sse({"type": "sources", "sources": sources})
        yield _sse({"type": "cache", "hit": False})
        chunks: list[str] = []
        for chunk in stream_answer(
            question, documents, history=req.history,
            user_id=user.get("id") or "", username=user.get("username") or "",
        ):
            chunks.append(chunk)
            yield _sse({"type": "token", "content": chunk})
        # 结束后补发筛选后的来源：只保留回答中真正引用到的 [来源N]，没有引用则为空
        final_answer = "".join(chunks)
        final_sources = _cited_sources(final_answer, sources)
        _save_cached_answer(scope, question, final_answer, final_sources)
        yield _sse({"type": "sources", "sources": final_sources})
        yield _sse({"type": "done"})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
