"""智能问答：检索 -> 组装上下文 -> 调用模型 -> 返回 / 流式输出回答与引用来源。"""
from __future__ import annotations

import json

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.config import get_settings
from app.embedding import get_embedder
from app.llm import answer_question, stream_answer
from app.store import get_store

router = APIRouter()


class AskRequest(BaseModel):
    question: str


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
def ask(req: AskRequest) -> dict:
    documents, sources = _retrieve(req.question)
    if not documents:
        return {"answer": "知识库为空，请先上传课程资料。", "sources": []}
    answer = answer_question(req.question, documents)
    return {"answer": answer, "sources": sources}


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post("/qa/ask/stream")
def ask_stream(req: AskRequest) -> StreamingResponse:
    documents, sources = _retrieve(req.question)

    def gen():
        yield _sse({"type": "sources", "sources": sources})
        if not documents:
            yield _sse({"type": "token", "content": "知识库为空，请先上传课程资料。"})
        else:
            for chunk in stream_answer(req.question, documents):
                yield _sse({"type": "token", "content": chunk})
        yield _sse({"type": "done"})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
