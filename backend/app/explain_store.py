"""AI 图文讲解缓存：按知识点 ID 持久化生成的讲解卡，并用内容签名判断是否过期。"""
from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from app.config import get_settings
from app.redis_cache import cache_namespace, get_redis_cache


def _cache_key(node_id: str) -> str:
    return f"{cache_namespace()}:explain:v1:{node_id}"


class ExplainStore:
    def __init__(self, store_dir: Path, filename: str = "explanations.sqlite3") -> None:
        store_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = store_dir / filename
        self._lock = threading.Lock()
        self._init_db()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS explanations ("
                "node_id TEXT PRIMARY KEY,"
                "signature TEXT NOT NULL,"
                "content TEXT NOT NULL,"
                "mode TEXT NOT NULL,"
                "char_count INTEGER NOT NULL,"
                "created_at TEXT NOT NULL"
                ")"
            )

    def get(self, node_id: str) -> dict | None:
        cache = get_redis_cache()
        cache_key = _cache_key(node_id)
        cached = cache.get_json(cache_key)
        if isinstance(cached, dict) and cached.get("node_id") == node_id and cached.get("explanation"):
            return cached
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT node_id, signature, content, mode, char_count, created_at "
                "FROM explanations WHERE node_id = ?",
                (node_id,),
            ).fetchone()
            if not row:
                return None
            data = dict(row)
            try:
                data["explanation"] = json.loads(data["content"])
            except json.JSONDecodeError:
                return None
            data.pop("content", None)
            cache.set_json(cache_key, data, get_settings().redis_explain_ttl_seconds)
            return data

    def save(self, node_id: str, signature: str, explanation: dict) -> dict:
        payload = json.dumps(explanation, ensure_ascii=False)
        mode = explanation.get("mode") or "template"
        char_count = int(explanation.get("char_count") or 0)
        created_at = explanation.get("generated_at") or ""
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO explanations (node_id, signature, content, mode, char_count, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (node_id, signature, payload, mode, char_count, created_at),
            )
        data = {
            "node_id": node_id,
            "signature": signature,
            "explanation": explanation,
            "mode": mode,
            "char_count": char_count,
            "created_at": created_at,
        }
        get_redis_cache().set_json(_cache_key(node_id), data, get_settings().redis_explain_ttl_seconds)
        return data

    def delete(self, node_id: str) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("DELETE FROM explanations WHERE node_id = ?", (node_id,))
        get_redis_cache().delete(_cache_key(node_id))


@lru_cache
def get_explain_store() -> ExplainStore:
    return ExplainStore(get_settings().store_dir)
