"""登录认证与角色权限中间件/依赖。"""
from __future__ import annotations

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from app.auth_store import get_auth_store
from app.config import get_settings
from app.usage_store import bind_usage_user

SESSION_COOKIE = "llm_session"
PUBLIC_API_PATHS = {
    "/api/auth/login",
    "/api/auth/register",
    "/api/auth/me",
    "/api/auth/status",
}


def bearer_token(request: Request) -> str:
    auth = request.headers.get("Authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.cookies.get(SESSION_COOKIE) or ""


def current_user(request: Request) -> dict:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="请先登录", headers={"WWW-Authenticate": "Bearer"})
    # 归因当前请求的 LLM / 向量化调用用量
    bind_usage_user(user.get("id") or "", user.get("username") or "")
    return user


def require_admin(request: Request) -> dict:
    user = current_user(request)
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return user


def require_super_admin(request: Request) -> dict:
    """仅唯一初始超级管理员（最高管理员）可访问平台监控与成本统计。"""
    user = current_user(request)
    if user.get("role") != "admin" or not user.get("is_super_admin"):
        raise HTTPException(status_code=403, detail="仅初始超级管理员可查看平台监控与成本统计")
    return user


def optional_user(request: Request) -> dict | None:
    user = getattr(request.state, "user", None)
    if user:
        return user
    settings = get_settings()
    if not settings.auth_required:
        return get_auth_store().ensure_admin(settings.admin_username, settings.admin_password)
    token = bearer_token(request)
    return get_auth_store().get_user_by_token(token) if token else None


def install_auth_middleware(app) -> None:
    @app.middleware("http")
    async def auth_middleware(request: Request, call_next):
        if request.method == "OPTIONS":
            return await call_next(request)
        path = request.url.path
        if path.startswith("/api/"):
            settings = get_settings()
            token = bearer_token(request)
            user = get_auth_store().get_user_by_token(token) if token else None
            if not user and not settings.auth_required:
                user = get_auth_store().ensure_admin(settings.admin_username, settings.admin_password)
            if user:
                request.state.user = user
                request.state.token = token
                bind_usage_user(user.get("id") or "", user.get("username") or "")
            elif settings.auth_required and path not in PUBLIC_API_PATHS:
                return JSONResponse(status_code=401, content={"detail": "请先登录或登录已过期"})
        return await call_next(request)
