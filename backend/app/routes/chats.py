"""对话接口：当前登录用户的多聊天会话持久化（新建/列表/详情/追加消息/删除）。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.auth import current_user
from app.chat_store import get_chat_store

router = APIRouter()


class ChatCreateRequest(BaseModel):
    title: str = ""


class MessageCreateRequest(BaseModel):
    role: str = "user"
    content: str = ""
    sources: list[dict] = []


@router.get("/chats")
def list_chats(request: Request) -> dict:
    user = current_user(request)
    return {"chats": get_chat_store().list_chats(user["id"])}


@router.post("/chats")
def create_chat(req: ChatCreateRequest, request: Request) -> dict:
    user = current_user(request)
    return {"chat": get_chat_store().create_chat(user["id"], req.title)}


@router.get("/chats/{chat_id}")
def get_chat(chat_id: str, request: Request) -> dict:
    user = current_user(request)
    chat = get_chat_store().get_chat(chat_id, user["id"])
    if not chat:
        raise HTTPException(status_code=404, detail="对话不存在")
    return {"chat": chat}


@router.post("/chats/{chat_id}/messages")
def append_chat_message(chat_id: str, req: MessageCreateRequest, request: Request) -> dict:
    user = current_user(request)
    try:
        chat = get_chat_store().append_message(chat_id, user["id"], req.role, req.content, req.sources)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"chat": chat, "appended": chat.get("appended")}


@router.delete("/chats/{chat_id}")
def delete_chat(chat_id: str, request: Request) -> dict:
    user = current_user(request)
    if not get_chat_store().delete_chat(chat_id, user["id"]):
        raise HTTPException(status_code=404, detail="对话不存在")
    return {"ok": True}
