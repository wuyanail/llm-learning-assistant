"""账号接口：登录、注册、当前用户、修改密码、管理员用户管理。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from app.auth import bearer_token, current_user, optional_user, require_admin, SESSION_COOKIE
from app.auth_store import SESSION_TTL_SECONDS, get_auth_store
from app.config import get_settings
from app.question_bank_store import get_question_bank_store

router = APIRouter()


class LoginRequest(BaseModel):
    username: str
    password: str


class RegisterRequest(BaseModel):
    username: str
    password: str
    display_name: str = ""


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


class CancelAccountRequest(BaseModel):
    password: str


class UserCreateRequest(BaseModel):
    username: str
    password: str
    display_name: str = ""
    role: str = "user"


class UserUpdateRequest(BaseModel):
    display_name: str | None = None
    role: str | None = None
    active: bool | None = None
    password: str | None = None


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        path="/",
    )


def _auth_response(response: Response, user: dict) -> dict:
    token = get_auth_store().create_session(user["id"])
    _set_session_cookie(response, token)
    return {"token": token, "user": user}


@router.post("/auth/login")
def auth_login(req: LoginRequest, response: Response) -> dict:
    store = get_auth_store()
    try:
        user = store.login(req.username, req.password)
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e)) from e
    return _auth_response(response, user)


@router.post("/auth/register")
def auth_register(req: RegisterRequest, response: Response) -> dict:
    if not get_settings().allow_registration:
        raise HTTPException(status_code=403, detail="当前已关闭新用户注册，请联系管理员创建账号")
    store = get_auth_store()
    try:
        user = store.register(req.username, req.password, req.display_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _auth_response(response, user)


@router.get("/auth/me")
def auth_me(request: Request) -> dict:
    settings = get_settings()
    user = optional_user(request)
    return {
        "authenticated": bool(user),
        "user": user,
        "auth_required": settings.auth_required,
        "allow_registration": settings.allow_registration,
    }


@router.get("/auth/status")
def auth_status(request: Request) -> dict:
    settings = get_settings()
    user = optional_user(request)
    return {"authenticated": bool(user), "user": user, "auth_required": settings.auth_required}


@router.post("/auth/logout")
def auth_logout(request: Request, response: Response) -> dict:
    token = getattr(request.state, "token", "") or bearer_token(request)
    if token:
        get_auth_store().delete_session(token)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.post("/auth/change-password")
def auth_change_password(req: ChangePasswordRequest, request: Request) -> dict:
    user = current_user(request)
    store = get_auth_store()
    try:
        store.change_password(user["id"], req.old_password, req.new_password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return {"ok": True, "message": "密码已修改"}


@router.post("/auth/cancel-account")
def auth_cancel_account(req: CancelAccountRequest, request: Request, response: Response) -> dict:
    """管理员/普通用户自行注销账号：校验密码后停用账号并退出全部登录会话；超级管理员不可注销。"""
    user = current_user(request)
    store = get_auth_store()
    try:
        store.cancel_account(user["id"], req.password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True, "message": "账号已注销"}


# ------------------------------------------------------------------ 管理员：用户管理
@router.get("/auth/users")
def admin_list_users(request: Request) -> dict:
    require_admin(request)
    return {"users": get_auth_store().list_users()}


@router.post("/auth/users")
def admin_create_user(req: UserCreateRequest, request: Request) -> dict:
    admin = require_admin(request)
    if req.role == "admin" and not admin.get("is_super_admin"):
        raise HTTPException(status_code=403, detail="只有超级管理员（初始管理员）可以创建新的管理员账号")
    store = get_auth_store()
    try:
        user = store.create_user(req.username, req.password, req.display_name, req.role)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"user": user, "users": store.list_users()}


@router.delete("/auth/users/{user_id}")
def admin_delete_user(user_id: str, request: Request) -> dict:
    admin = require_admin(request)
    if user_id == admin.get("id"):
        raise HTTPException(status_code=400, detail="不能删除当前登录账号")
    store = get_auth_store()
    target = store.get_user(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="用户不存在")
    if target.get("is_super_admin"):
        raise HTTPException(status_code=400, detail="初始超级管理员不可删除（系统唯一超级管理员）")
    if target.get("role") == "admin" and not admin.get("is_super_admin"):
        raise HTTPException(status_code=403, detail="只有超级管理员（初始管理员）可以删除管理员账号")
    from app.graph_store import get_graph_store
    owned = [d for d in get_graph_store().list_directories() if d.get("owner_id") == user_id]
    if owned:
        raise HTTPException(status_code=400, detail=f"该用户仍拥有 {len(owned)} 个图谱目录（私有/共享），请先让用户删除或转移这些图谱")
    try:
        user = store.delete_user(user_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    try:
        get_question_bank_store().delete_user_submissions(user_id)
    except Exception:
        pass
    try:
        from app.chat_store import get_chat_store
        get_chat_store().delete_user_chats(user_id)
    except Exception:
        pass
    return {"user": user, "users": store.list_users()}


@router.patch("/auth/users/{user_id}")
def admin_update_user(user_id: str, req: UserUpdateRequest, request: Request) -> dict:
    admin = require_admin(request)
    store = get_auth_store()
    target = store.get_user(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="用户不存在")
    if req.role is not None:
        if target.get("role") == "admin" and req.role != "admin":
            raise HTTPException(status_code=400, detail="管理员账号不可转为普通用户；请使用注销功能或由超级管理员删除账号")
        if target.get("role") == "user" and req.role == "admin" and not admin.get("is_super_admin"):
            raise HTTPException(status_code=403, detail="只有超级管理员（初始管理员）可以将用户设为管理员")
    if target.get("is_super_admin") and (req.active is False or (req.role is not None and req.role != "admin")):
        raise HTTPException(status_code=400, detail="初始超级管理员不可注销、停用或降级")
    if target.get("role") == "admin" and not admin.get("is_super_admin") and target.get("id") != admin.get("id"):
        raise HTTPException(status_code=403, detail="只有超级管理员（初始管理员）可以管理其他管理员账号")
    try:
        user = store.update_user(
            user_id,
            display_name=req.display_name,
            role=req.role,
            active=req.active,
            password=req.password,
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"user": user, "users": store.list_users()}
