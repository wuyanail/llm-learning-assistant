"""智能问答：检索 -> 组装上下文 -> 调用模型 -> 返回回答与引用来源。"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.config import get_settings
from app.embedding import get_embedder
from app.llm import answer_question
from app.store import get_store

router = APIRouter()


class AskRequest(BaseModel):
    question: str


@router.post("/qa/ask")
def ask(req: AskRequest) -> dict:
    s = get_settings()
    query_embedding = get_embedder().embed([req.question])[0]
    result = get_store().query(query_embedding, s.top_k)

    documents = (result.get("documents") or [[]])[0]
    metadatas = (result.get("metadatas") or [[]])[0]
    distances = (result.get("distances") or [[]])[0]

    if not documents:
        return {"answer": "知识库为空，请先上传课程资料。", "sources": []}

    answer = answer_question(req.question, documents, s)
    sources = [
        {
            "source": metadatas[i].get("source"),
            "chunk": metadatas[i].get("chunk"),
            "score": round(1 - distances[i], 4),
        }
        for i in range(len(documents))
    ]
    return {"answer": answer, "sources": sources}
