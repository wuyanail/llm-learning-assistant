"""健康检查。"""
from fastapi import APIRouter

from app.config import get_settings

router = APIRouter()


@router.get("/health")
def health() -> dict:
    s = get_settings()
    return {
        "status": "ok",
        "app": s.app_name,
        "llm_mock": s.llm_mock or not s.llm_api_key,
        "embedding_mock": s.embedding_mock or not s.embedding_api_key,
    }
