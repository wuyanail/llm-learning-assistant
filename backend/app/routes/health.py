"""健康检查。"""
from fastapi import APIRouter

from app.config import get_settings
from app.redis_cache import get_redis_cache

router = APIRouter()


@router.get("/health")
def health() -> dict:
    s = get_settings()
    cache = get_redis_cache()
    cache.ping()  # 探测/冷却重试本机 Redis（不可用也不影响健康检查）
    cache_status = cache.status()
    return {
        "status": "ok",
        "app": s.app_name,
        "llm_mock": s.llm_mock or not s.llm_api_key,
        "embedding_mock": s.embedding_mock or not s.embedding_api_key,
        "redis_cache": {"enabled": cache_status["enabled"], "available": bool(cache_status["available"])},
    }
