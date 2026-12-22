"""对话存储：每个用户多个聊天会话，保存消息内容与引用来源。"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import get_settings


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _now_hm() -> str:
    return datetime.now().strftime("%H:%M")


def _clean_title(text: str) -> str:
    title = " ".join((text or "").split()).strip()
    if len(title) > 28:
        title = title[:28].rstrip() + "…"
    return title or "新对话"


class ChatStore:
    def __init__(self, store_dir: Path, filename: str = "chats.sqlite3") -> None:
        store_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = store_dir / filename
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA temp_store = MEMORY")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS chats ("
                "id TEXT PRIMARY KEY,"
                "user_id TEXT NOT NULL,"
                "title TEXT NOT NULL DEFAULT '新对话',"
                "messages_json TEXT NOT NULL DEFAULT '[]',"
                "created_at TEXT NOT NULL,"
                "updated_at TEXT NOT NULL"
                ")"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_chats_user ON chats(user_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_chats_updated ON chats(user_id, updated_at)")

    @staticmethod
    def _parse_messages(raw: str) -> list[dict]:
        try:
            msgs = json.loads(raw or "[]")
            return msgs if isinstance(msgs, list) else []
        except json.JSONDecodeError:
            return []

    def _row_to_chat(self, row: sqlite3.Row, with_messages: bool = False) -> dict:
        messages = self._parse_messages(row["messages_json"])
        data: dict[str, Any] = {
            "id": row["id"],
            "title": row["title"] or "新对话",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "message_count": len(messages),
        }
        preview = ""
        for m in reversed(messages):
            if m.get("role") in ("user", "assistant") and m.get("content"):
                preview = " ".join(str(m["content"]).split())[:60]
                break
        data["preview"] = preview
        if with_messages:
            data["messages"] = messages
        return data

    def list_chats(self, user_id: str, limit: int = 100) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM chats WHERE user_id = ? ORDER BY updated_at DESC, rowid DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [self._row_to_chat(r) for r in rows]

    def create_chat(self, user_id: str, title: str = "") -> dict:
        cid = "chat_" + uuid.uuid4().hex[:10]
        now = _now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO chats (id, user_id, title, messages_json, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                (cid, user_id, _clean_title(title), "[]", now, now),
            )
            row = conn.execute("SELECT * FROM chats WHERE id = ?", (cid,)).fetchone()
            return self._row_to_chat(row, with_messages=True)

    def get_chat(self, chat_id: str, user_id: str) -> dict | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM chats WHERE id = ? AND user_id = ?", (chat_id, user_id)).fetchone()
            return self._row_to_chat(row, with_messages=True) if row else None

    def append_message(
        self,
        chat_id: str,
        user_id: str,
        role: str,
        content: str,
        sources: list[dict] | None = None,
    ) -> dict:
        role = (role or "").strip().lower()
        if role not in ("user", "assistant"):
            raise ValueError("消息角色无效")
        content = str(content or "").strip()
        if not content:
            raise ValueError("消息内容不能为空")
        if len(content) > 100_000:
            content = content[:100_000]
        safe_sources = []
        for s in (sources or [])[:20]:
            if isinstance(s, dict):
                safe_sources.append(
                    {
                        "source": str(s.get("source") or "")[:200],
                        "chunk": s.get("chunk", 0),
                        "score": s.get("score", ""),
                    }
                )
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM chats WHERE id = ? AND user_id = ?", (chat_id, user_id)).fetchone()
            if not row:
                raise KeyError("对话不存在")
            messages = self._parse_messages(row["messages_json"])
            msg = {
                "id": "msg_" + uuid.uuid4().hex[:10],
                "role": role,
                "content": content,
                "sources": safe_sources,
                "time": _now_hm(),
            }
            messages.append(msg)
            title = row["title"] or "新对话"
            if role == "user" and title in ("", "新对话"):
                title = _clean_title(content)
            now = _now_iso()
            conn.execute(
                "UPDATE chats SET title=?, messages_json=?, updated_at=? WHERE id=?",
                (title, json.dumps(messages, ensure_ascii=False), now, chat_id),
            )
            updated = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
            data = self._row_to_chat(updated, with_messages=True)
            data["appended"] = msg
            return data

    def delete_chat(self, chat_id: str, user_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM chats WHERE id = ? AND user_id = ?", (chat_id, user_id))
            return (cur.rowcount or 0) > 0

    def delete_user_chats(self, user_id: str) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM chats WHERE user_id = ?", (user_id,))
            return cur.rowcount or 0


@lru_cache
def get_chat_store() -> ChatStore:
    return ChatStore(get_settings().store_dir)
