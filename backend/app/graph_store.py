"""知识图谱存储：SQLite 持久化知识点（节点）与关系（边），支持人工增删改与抽取合并。"""
from __future__ import annotations

import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from app.config import get_settings


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _norm(name: str) -> str:
    return " ".join((name or "").split()).strip().casefold()


def _clean_name(name: str) -> str:
    return " ".join((name or "").split()).strip()


class GraphStore:
    """节点表 nodes + 关系表 edges；删除节点时自动级联删除其相关关系。"""

    def __init__(self, store_dir: Path, filename: str = "graph.sqlite3") -> None:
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
                "CREATE TABLE IF NOT EXISTS nodes ("
                "id TEXT PRIMARY KEY,"
                "name TEXT NOT NULL,"
                "description TEXT NOT NULL DEFAULT '',"
                "category TEXT NOT NULL DEFAULT '概念',"
                "source TEXT NOT NULL DEFAULT '',"
                "created_at TEXT NOT NULL"
                ")"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS edges ("
                "id TEXT PRIMARY KEY,"
                "source_id TEXT NOT NULL,"
                "target_id TEXT NOT NULL,"
                "relation TEXT NOT NULL,"
                "created_at TEXT NOT NULL,"
                "UNIQUE(source_id, target_id, relation)"
                ")"
            )

    # ------------------------------------------------------------------ 查询
    def snapshot(self) -> dict:
        with self._lock, self._conn() as conn:
            nodes = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, name, description, category, source, created_at "
                    "FROM nodes ORDER BY created_at, rowid"
                ).fetchall()
            ]
            edges = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, source_id, target_id, relation, created_at "
                    "FROM edges ORDER BY created_at, rowid"
                ).fetchall()
            ]
        return {"nodes": nodes, "edges": edges}

    @staticmethod
    def _node_row(conn: sqlite3.Connection, node_id: str) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT id, name, description, category, source, created_at FROM nodes WHERE id = ?",
            (node_id,),
        ).fetchone()

    @staticmethod
    def _edge_row(conn: sqlite3.Connection, edge_id: str) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT id, source_id, target_id, relation, created_at FROM edges WHERE id = ?",
            (edge_id,),
        ).fetchone()

    def _find_node_id(self, conn: sqlite3.Connection, name: str) -> str | None:
        target = _norm(name)
        for row in conn.execute("SELECT id, name FROM nodes").fetchall():
            if _norm(row["name"]) == target:
                return row["id"]
        return None

    # ------------------------------------------------------------------ 节点
    def create_node(self, name: str, description: str = "", category: str = "概念", source: str = "") -> dict:
        name = _clean_name(name)
        if not name:
            raise ValueError("知识点名称不能为空")
        description = (description or "").strip()
        category = (category or "概念").strip() or "概念"
        with self._lock, self._conn() as conn:
            if self._find_node_id(conn, name):
                raise ValueError(f"知识点「{name}」已存在")
            node_id = "n_" + uuid.uuid4().hex[:8]
            conn.execute(
                "INSERT INTO nodes (id, name, description, category, source, created_at) VALUES (?,?,?,?,?,?)",
                (node_id, name, description, category, source or "手动添加", _now()),
            )
            return dict(self._node_row(conn, node_id))

    def ensure_node(
        self, name: str, description: str = "", category: str = "概念", source: str = ""
    ) -> tuple[dict, bool]:
        """抽取合并用：不存在则新建，存在则补齐空描述后返回 (node, created)。"""
        name = _clean_name(name)
        if not name:
            raise ValueError("知识点名称不能为空")
        description = (description or "").strip()
        category = (category or "概念").strip() or "概念"
        with self._lock, self._conn() as conn:
            existing_id = self._find_node_id(conn, name)
            if existing_id:
                row = self._node_row(conn, existing_id)
                if not row["description"] and description:
                    conn.execute(
                        "UPDATE nodes SET description = ? WHERE id = ?",
                        (description[:400], existing_id),
                    )
                    row = self._node_row(conn, existing_id)
                return dict(row), False
            node_id = "n_" + uuid.uuid4().hex[:8]
            conn.execute(
                "INSERT INTO nodes (id, name, description, category, source, created_at) VALUES (?,?,?,?,?,?)",
                (node_id, name, description[:400], category, source or "课程资料", _now()),
            )
            return dict(self._node_row(conn, node_id)), True

    def update_node(
        self,
        node_id: str,
        name: str | None = None,
        description: str | None = None,
        category: str | None = None,
        source: str | None = None,
    ) -> dict:
        with self._lock, self._conn() as conn:
            row = self._node_row(conn, node_id)
            if not row:
                raise KeyError("知识点不存在")
            sets: dict[str, str] = {}
            if name is not None:
                new_name = _clean_name(name)
                if not new_name:
                    raise ValueError("知识点名称不能为空")
                other = self._find_node_id(conn, new_name)
                if other and other != node_id:
                    raise ValueError(f"知识点「{new_name}」已存在")
                sets["name"] = new_name
            if description is not None:
                sets["description"] = description.strip()[:400]
            if category is not None:
                sets["category"] = category.strip() or "概念"
            if source is not None:
                sets["source"] = source.strip()
            if sets:
                clause = ", ".join(f"{k} = ?" for k in sets)
                conn.execute(
                    f"UPDATE nodes SET {clause} WHERE id = ?",
                    (*sets.values(), node_id),
                )
            return dict(self._node_row(conn, node_id))

    def delete_node(self, node_id: str) -> dict:
        with self._lock, self._conn() as conn:
            if not self._node_row(conn, node_id):
                raise KeyError("知识点不存在")
            cur = conn.execute(
                "DELETE FROM edges WHERE source_id = ? OR target_id = ?", (node_id, node_id)
            )
            removed_edges = cur.rowcount
            conn.execute("DELETE FROM nodes WHERE id = ?", (node_id,))
            return {"deleted_node": node_id, "removed_edges": removed_edges}

    # ------------------------------------------------------------------ 关系
    def create_edge(self, source_id: str, target_id: str, relation: str) -> dict:
        relation = (relation or "").strip()
        if not relation:
            raise ValueError("关系名称不能为空")
        if source_id == target_id:
            raise ValueError("不能把知识点连接到它自己")
        with self._lock, self._conn() as conn:
            if not self._node_row(conn, source_id) or not self._node_row(conn, target_id):
                raise KeyError("关系两端的知识点不存在")
            dup = conn.execute(
                "SELECT id FROM edges WHERE source_id = ? AND target_id = ? AND relation = ?",
                (source_id, target_id, relation),
            ).fetchone()
            if dup:
                raise ValueError("该关系已存在")
            edge_id = "e_" + uuid.uuid4().hex[:8]
            conn.execute(
                "INSERT INTO edges (id, source_id, target_id, relation, created_at) VALUES (?,?,?,?,?)",
                (edge_id, source_id, target_id, relation, _now()),
            )
            return dict(self._edge_row(conn, edge_id))

    def ensure_edge(self, source_id: str, target_id: str, relation: str) -> tuple[dict | None, bool]:
        relation = (relation or "").strip()
        if not relation or not source_id or not target_id or source_id == target_id:
            return None, False
        with self._lock, self._conn() as conn:
            if not self._node_row(conn, source_id) or not self._node_row(conn, target_id):
                return None, False
            row = conn.execute(
                "SELECT id, source_id, target_id, relation, created_at FROM edges "
                "WHERE source_id = ? AND target_id = ? AND relation = ?",
                (source_id, target_id, relation),
            ).fetchone()
            if row:
                return dict(row), False
            edge_id = "e_" + uuid.uuid4().hex[:8]
            conn.execute(
                "INSERT INTO edges (id, source_id, target_id, relation, created_at) VALUES (?,?,?,?,?)",
                (edge_id, source_id, target_id, relation, _now()),
            )
            return dict(self._edge_row(conn, edge_id)), True

    def update_edge(
        self,
        edge_id: str,
        source_id: str | None = None,
        target_id: str | None = None,
        relation: str | None = None,
    ) -> dict:
        with self._lock, self._conn() as conn:
            row = self._edge_row(conn, edge_id)
            if not row:
                raise KeyError("关系不存在")
            new_source = row["source_id"] if source_id is None else source_id
            new_target = row["target_id"] if target_id is None else target_id
            new_relation = row["relation"] if relation is None else relation.strip()
            if not new_relation:
                raise ValueError("关系名称不能为空")
            if new_source == new_target:
                raise ValueError("不能把知识点连接到它自己")
            if not self._node_row(conn, new_source) or not self._node_row(conn, new_target):
                raise KeyError("关系两端的知识点不存在")
            dup = conn.execute(
                "SELECT id FROM edges WHERE source_id = ? AND target_id = ? AND relation = ? AND id <> ?",
                (new_source, new_target, new_relation, edge_id),
            ).fetchone()
            if dup:
                raise ValueError("该关系已存在")
            conn.execute(
                "UPDATE edges SET source_id = ?, target_id = ?, relation = ? WHERE id = ?",
                (new_source, new_target, new_relation, edge_id),
            )
            return dict(self._edge_row(conn, edge_id))

    def delete_edge(self, edge_id: str) -> dict:
        with self._lock, self._conn() as conn:
            if not self._edge_row(conn, edge_id):
                raise KeyError("关系不存在")
            conn.execute("DELETE FROM edges WHERE id = ?", (edge_id,))
            return {"deleted_edge": edge_id}

    # ------------------------------------------------------------------ 清空
    def clear(self) -> dict:
        with self._lock, self._conn() as conn:
            removed_edges = conn.execute("DELETE FROM edges").rowcount
            removed_nodes = conn.execute("DELETE FROM nodes").rowcount
        return {"removed_nodes": removed_nodes, "removed_edges": removed_edges}


@lru_cache
def get_graph_store() -> GraphStore:
    return GraphStore(get_settings().store_dir)
