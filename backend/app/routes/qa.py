"""智能问答：检索 -> 组装上下文 -> 调用模型 -> 返回 / 流式输出回答与引用来源。"""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.auth import current_user
from app.config import get_settings
from app.embedding import get_embedder
from app.llm import answer_question, stream_answer
from app.store import get_store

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


@router.post("/qa/ask")
def ask(req: AskRequest, request: Request) -> dict:
    current_user(request)  # 同时绑定本次调用归属的用户
    question = (req.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空")
    # 有检索资料时作为可选参考资料；没有资料或资料无关时也照常使用通用 AI 回答
    documents, sources = _retrieve(question)
    answer = answer_question(question, documents, history=req.history)
    return {"answer": answer, "sources": _cited_sources(answer, sources)}


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _cited_sources(answer: str, sources: list[dict]) -> list[dict]:
    """仅保留回答中实际标注了 [来源N] 的检索来源，普通对话不使用资料时不展示无关 PDF。"""
    used = {int(n) for n in re.findall(r"\[来源\s*(\d+)\]", answer or "")}
    return [s for i, s in enumerate(sources, 1) if i in used]


@router.post("/qa/ask/stream")
def ask_stream(req: AskRequest, request: Request) -> StreamingResponse:
    user = current_user(request)
    question = (req.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空")
    documents, sources = _retrieve(question)

    def gen():
        # 流式生成器在线程池中逐块恢复（跨上下文），因此把用户显式传给计量记录；
        # 资料只是可选增强：无论是否有资料，都走同一套通用 AI 回答（模型可忽略无关资料）
        yield _sse({"type": "sources", "sources": sources})
        chunks: list[str] = []
        for chunk in stream_answer(
            question, documents, history=req.history,
            user_id=user.get("id") or "", username=user.get("username") or "",
        ):
            chunks.append(chunk)
            yield _sse({"type": "token", "content": chunk})
        # 结束后补发筛选后的来源：只保留回答中真正引用到的 [来源N]，没有引用则为空
        yield _sse({"type": "sources", "sources": _cited_sources("".join(chunks), sources)})
        yield _sse({"type": "done"})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
