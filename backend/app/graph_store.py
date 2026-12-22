"""知识图谱存储：SQLite 持久化分类目录、知识点（节点）与关系（边）。

设计要点：
- 每个知识点属于且仅属于一个分类目录（directories 表），目录可由用户自定义增删改名；
- 不同目录相互独立：节点名称唯一性按目录判断，关系只允许连接同一目录内的节点；
- 兼容旧版数据库：自动补充 directories 表与 nodes.directory_id 列，并把旧节点归入首个默认目录。
"""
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
    """directories（分类目录）+ nodes（知识点）+ edges（有向关系）。"""

    def __init__(self, store_dir: Path, filename: str = "graph.sqlite3") -> None:
        store_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = store_dir / filename
        self._lock = threading.Lock()
        self._init_db()
        self._migrate()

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
                "CREATE TABLE IF NOT EXISTS directories ("
                "id TEXT PRIMARY KEY,"
                "name TEXT NOT NULL,"
                "created_at TEXT NOT NULL,"
                "owner_id TEXT NOT NULL DEFAULT '',"
                "share_status TEXT NOT NULL DEFAULT 'approved',"
                "share_note TEXT NOT NULL DEFAULT '',"
                "share_submitted_at TEXT NOT NULL DEFAULT '',"
                "share_reviewed_at TEXT NOT NULL DEFAULT '',"
                "share_reviewed_by TEXT NOT NULL DEFAULT ''"
                ")"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS nodes ("
                "id TEXT PRIMARY KEY,"
                "name TEXT NOT NULL,"
                "description TEXT NOT NULL DEFAULT '',"
                "category TEXT NOT NULL DEFAULT '概念',"
                "source TEXT NOT NULL DEFAULT '',"
                "created_at TEXT NOT NULL,"
                "directory_id TEXT NOT NULL DEFAULT ''"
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

    def _migrate(self) -> None:
        """兼容旧版图谱：补列、建默认目录、把旧节点归入默认目录。"""
        with self._conn() as conn:
            # 旧目录默认 owner_id='' + share_status='approved' → 自动归为“系统知识图谱”，所有用户可见
            dcols = {r["name"] for r in conn.execute("PRAGMA table_info(directories)").fetchall()}
            for col, ddl in (
                ("owner_id", "TEXT NOT NULL DEFAULT ''"),
                ("share_status", "TEXT NOT NULL DEFAULT 'approved'"),
                ("share_note", "TEXT NOT NULL DEFAULT ''"),
                ("share_submitted_at", "TEXT NOT NULL DEFAULT ''"),
                ("share_reviewed_at", "TEXT NOT NULL DEFAULT ''"),
                ("share_reviewed_by", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col not in dcols:
                    conn.execute(f"ALTER TABLE directories ADD COLUMN {col} {ddl}")
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(nodes)").fetchall()}
            if "directory_id" not in cols:
                conn.execute("ALTER TABLE nodes ADD COLUMN directory_id TEXT NOT NULL DEFAULT ''")
            dirs = conn.execute("SELECT id FROM directories ORDER BY created_at, rowid").fetchall()
            if not dirs:
                first_id = "dir_default"
                conn.execute(
                    "INSERT INTO directories (id, name, created_at) VALUES (?,?,?)",
                    (first_id, "默认目录", _now()),
                )
            else:
                first_id = dirs[0]["id"]
            conn.execute(
                "UPDATE nodes SET directory_id = ? WHERE directory_id IS NULL OR directory_id = ''",
                (first_id,),
            )

    # ------------------------------------------------------------------ 分类目录
    _DIR_COLS = (
        "d.id, d.name, d.created_at, d.owner_id, d.share_status, d.share_note, "
        "d.share_submitted_at, d.share_reviewed_at, d.share_reviewed_by, "
        "(SELECT COUNT(*) FROM nodes n WHERE n.directory_id = d.id) AS node_count, "
        "(SELECT COUNT(*) FROM edges e JOIN nodes s ON s.id = e.source_id "
        " WHERE s.directory_id = d.id) AS edge_count "
    )

    @staticmethod
    def _dir_row(conn: sqlite3.Connection, dir_id: str) -> sqlite3.Row | None:
        return conn.execute(
            f"SELECT {GraphStore._DIR_COLS} FROM directories d WHERE d.id = ?",
            (dir_id,),
        ).fetchone()

    def list_directories(self) -> list[dict]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                f"SELECT {self._DIR_COLS} FROM directories d ORDER BY d.created_at, d.rowid"
            ).fetchall()
            return [dict(r) for r in rows]

    def get_directory(self, dir_id: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = self._dir_row(conn, dir_id)
            return dict(row) if row else None

    def primary_directory_id(self) -> str | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT id FROM directories ORDER BY created_at, rowid LIMIT 1").fetchone()
            return row["id"] if row else None

    @staticmethod
    def _dir_exists(conn: sqlite3.Connection, dir_id: str) -> bool:
        return conn.execute("SELECT 1 FROM directories WHERE id = ?", (dir_id,)).fetchone() is not None

    def create_directory(self, name: str, owner_id: str = "", share_status: str = "approved") -> dict:
        name = _clean_name(name)
        if not name:
            raise ValueError("目录名称不能为空")
        if len(name) > 24:
            raise ValueError("目录名称不能超过 24 个字符")
        if share_status not in ("private", "pending", "approved", "rejected"):
            raise ValueError("共享状态无效")
        with self._lock, self._conn() as conn:
            # 系统目录在系统范围内唯一；每个用户的私有/共享目录在同用户名下唯一
            for r in conn.execute("SELECT name, owner_id FROM directories WHERE owner_id = ?", (owner_id,)).fetchall():
                if _norm(r["name"]) == _norm(name):
                    raise ValueError(f"当前范围内已存在目录「{name}」")
            dir_id = "d_" + uuid.uuid4().hex[:8]
            conn.execute(
                "INSERT INTO directories (id, name, created_at, owner_id, share_status) VALUES (?,?,?,?,?)",
                (dir_id, name, _now(), owner_id, share_status),
            )
            return dict(self._dir_row(conn, dir_id))

    def rename_directory(self, dir_id: str, name: str) -> dict:
        name = _clean_name(name)
        if not name:
            raise ValueError("目录名称不能为空")
        if len(name) > 24:
            raise ValueError("目录名称不能超过 24 个字符")
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT owner_id FROM directories WHERE id = ?", (dir_id,)).fetchone()
            if not row:
                raise KeyError("分类目录不存在")
            for r in conn.execute("SELECT id, name FROM directories WHERE owner_id = ?", (row["owner_id"],)).fetchall():
                if r["id"] != dir_id and _norm(r["name"]) == _norm(name):
                    raise ValueError(f"当前范围内已存在目录「{name}」")
            conn.execute("UPDATE directories SET name = ? WHERE id = ?", (name, dir_id))
            return dict(self._dir_row(conn, dir_id))

    def set_directory_share(
        self,
        dir_id: str,
        status: str,
        note: str = "",
        reviewed_by: str = "",
    ) -> dict:
        """设置目录共享状态：private/pending/approved/rejected。"""
        if status not in ("private", "pending", "approved", "rejected"):
            raise ValueError("共享状态无效")
        with self._lock, self._conn() as conn:
            if not self._dir_exists(conn, dir_id):
                raise KeyError("分类目录不存在")
            now = _now()
            if status == "pending":
                conn.execute(
                    "UPDATE directories SET share_status='pending', share_note='', share_submitted_at=?, "
                    "share_reviewed_at='', share_reviewed_by='' WHERE id=?",
                    (now, dir_id),
                )
            elif status in ("approved", "rejected"):
                conn.execute(
                    "UPDATE directories SET share_status=?, share_note=?, share_reviewed_at=?, share_reviewed_by=? WHERE id=?",
                    (status, (note or "").strip()[:300], now, reviewed_by, dir_id),
                )
            else:
                conn.execute(
                    "UPDATE directories SET share_status='private', share_note='', share_submitted_at='', "
                    "share_reviewed_at='', share_reviewed_by='' WHERE id=?",
                    (dir_id,),
                )
            return dict(self._dir_row(conn, dir_id))

    def delete_directory(self, dir_id: str, cascade: bool = False) -> dict:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT id, name FROM directories WHERE id = ?", (dir_id,)).fetchone()
            if not row:
                raise KeyError("分类目录不存在")
            total = conn.execute("SELECT COUNT(*) FROM directories").fetchone()[0]
            if total <= 1:
                raise ValueError("至少需要保留一个分类目录")
            node_ids = [
                r["id"] for r in conn.execute("SELECT id FROM nodes WHERE directory_id = ?", (dir_id,)).fetchall()
            ]
            removed_edges = 0
            if node_ids and not cascade:
                raise ValueError(f"目录「{row['name']}」下还有 {len(node_ids)} 个知识点，请先移动或删除它们")
            if node_ids:
                marks = ",".join("?" * len(node_ids))
                params = tuple(node_ids)
                removed_edges = conn.execute(
                    f"DELETE FROM edges WHERE source_id IN ({marks}) OR target_id IN ({marks})",
                    params + params,
                ).rowcount
                conn.execute("DELETE FROM nodes WHERE directory_id = ?", (dir_id,))
            conn.execute("DELETE FROM directories WHERE id = ?", (dir_id,))
            return {"deleted_directory": dir_id, "removed_nodes": len(node_ids), "removed_edges": removed_edges}

    # ------------------------------------------------------------------ 查询
    def snapshot(self, directory_id: str | None = None) -> dict:
        """返回某个目录的图谱；directory_id 为 None 时返回全部（含 directory_id 字段）。"""
        with self._lock, self._conn() as conn:
            if directory_id is None:
                nodes = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id, name, description, category, source, created_at, directory_id "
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
            else:
                nodes = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id, name, description, category, source, created_at, directory_id "
                        "FROM nodes WHERE directory_id = ? ORDER BY created_at, rowid",
                        (directory_id,),
                    ).fetchall()
                ]
                edges = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT e.id, e.source_id, e.target_id, e.relation, e.created_at "
                        "FROM edges e JOIN nodes s ON s.id = e.source_id "
                        "WHERE s.directory_id = ? ORDER BY e.created_at, e.rowid",
                        (directory_id,),
                    ).fetchall()
                ]
        return {"nodes": nodes, "edges": edges}

    def get_node(self, node_id: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = self._node_row(conn, node_id)
            return dict(row) if row else None

    def get_edge(self, edge_id: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT id, source_id, target_id, relation, created_at FROM edges WHERE id = ?",
                (edge_id,),
            ).fetchone()
            return dict(row) if row else None

    def search_nodes(
        self,
        query: str,
        directory_id: str | None = None,
        limit: int = 100,
        directory_ids: list[str] | None = None,
    ) -> list[dict]:
        """知识点关键词搜索：多关键词为 AND 语义，匹配名称/描述/类型/目录名；按相关度排序。"""
        q = (query or "").strip()
        if not q:
            return []
        tokens = [t.casefold() for t in q.split() if t.strip()]
        qcf = q.casefold()
        with self._lock, self._conn() as conn:
            sql = (
                "SELECT n.id, n.name, n.description, n.category, n.source, n.created_at, "
                "n.directory_id, d.name AS directory_name "
                "FROM nodes n JOIN directories d ON d.id = n.directory_id "
            )
            params: tuple = ()
            if directory_id is not None:
                sql += "WHERE n.directory_id = ? "
                params = (directory_id,)
            elif directory_ids is not None:
                if not directory_ids:
                    return []
                marks = ",".join("?" for _ in directory_ids)
                sql += f"WHERE n.directory_id IN ({marks}) "
                params = tuple(directory_ids)
            sql += "ORDER BY n.created_at, n.rowid"
            rows = conn.execute(sql, params).fetchall()

        scored: list[tuple[float, dict]] = []
        for r in rows:
            node = dict(r)
            name_cf = node["name"].casefold()
            desc_cf = (node["description"] or "").casefold()
            haystack = "\n".join(
                [node["name"], node["description"] or "", node["category"] or "", node["directory_name"] or ""]
            ).casefold()
            if not all(t in haystack for t in tokens):
                continue
            if name_cf == qcf:
                score = 100.0
            elif name_cf.startswith(qcf):
                score = 80.0
            elif all(t in name_cf for t in tokens):
                score = 60.0
            elif qcf in name_cf:
                score = 55.0
            else:
                score = 20.0
            score += sum(2 for t in tokens if t in desc_cf)
            scored.append((score, node))

        scored.sort(key=lambda item: (-item[0], item[1]["name"].casefold(), item[1]["id"]))
        return [node for _, node in scored[:limit]]

    # ------------------------------------------------------------------ 节点
    @staticmethod
    def _node_row(conn: sqlite3.Connection, node_id: str) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT id, name, description, category, source, created_at, directory_id FROM nodes WHERE id = ?",
            (node_id,),
        ).fetchone()

    @staticmethod
    def _edge_row(conn: sqlite3.Connection, edge_id: str) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT id, source_id, target_id, relation, created_at FROM edges WHERE id = ?",
            (edge_id,),
        ).fetchone()

    def _find_node_id(self, conn: sqlite3.Connection, name: str, directory_id: str) -> str | None:
        target = _norm(name)
        for row in conn.execute("SELECT id, name FROM nodes WHERE directory_id = ?", (directory_id,)).fetchall():
            if _norm(row["name"]) == target:
                return row["id"]
        return None

    def create_node(
        self,
        name: str,
        description: str = "",
        category: str = "概念",
        source: str = "",
        directory_id: str | None = None,
    ) -> dict:
        name = _clean_name(name)
        if not name:
            raise ValueError("知识点名称不能为空")
        if len(name) > 24:
            raise ValueError("知识点名称不能超过 24 个字符")
        description = (description or "").strip()[:400]
        category = (category or "概念").strip() or "概念"
        if directory_id is None:
            directory_id = self.primary_directory_id()
        with self._lock, self._conn() as conn:
            if not directory_id or not self._dir_exists(conn, directory_id):
                raise KeyError("分类目录不存在")
            if self._find_node_id(conn, name, directory_id):
                raise ValueError(f"当前目录中已存在知识点「{name}」")
            node_id = "n_" + uuid.uuid4().hex[:8]
            conn.execute(
                "INSERT INTO nodes (id, name, description, category, source, created_at, directory_id) "
                "VALUES (?,?,?,?,?,?,?)",
                (node_id, name, description, category, source or "手动添加", _now(), directory_id),
            )
            return dict(self._node_row(conn, node_id))

    def ensure_node(
        self,
        name: str,
        description: str = "",
        category: str = "概念",
        source: str = "",
        directory_id: str | None = None,
    ) -> tuple[dict, bool]:
        """抽取合并用：在指定目录内不存在则新建，存在则补齐空描述后返回 (node, created)。"""
        name = _clean_name(name)
        if not name:
            raise ValueError("知识点名称不能为空")
        description = (description or "").strip()
        category = (category or "概念").strip() or "概念"
        if directory_id is None:
            directory_id = self.primary_directory_id()
        with self._lock, self._conn() as conn:
            if not directory_id or not self._dir_exists(conn, directory_id):
                raise KeyError("分类目录不存在")
            existing_id = self._find_node_id(conn, name, directory_id)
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
                "INSERT INTO nodes (id, name, description, category, source, created_at, directory_id) "
                "VALUES (?,?,?,?,?,?,?)",
                (node_id, name, description[:400], category, source or "课程资料", _now(), directory_id),
            )
            return dict(self._node_row(conn, node_id)), True

    def update_node(
        self,
        node_id: str,
        name: str | None = None,
        description: str | None = None,
        category: str | None = None,
        source: str | None = None,
        directory_id: str | None = None,
    ) -> dict:
        """更新知识点；若移动了所属目录，会删除其原有关系（不同目录相互独立）并返回 removed_edges。"""
        with self._lock, self._conn() as conn:
            row = self._node_row(conn, node_id)
            if not row:
                raise KeyError("知识点不存在")
            target_dir = row["directory_id"] if directory_id is None else directory_id
            if directory_id is not None and directory_id != row["directory_id"]:
                if not self._dir_exists(conn, target_dir):
                    raise KeyError("目标分类目录不存在")
            sets: dict[str, str] = {}
            if name is not None:
                new_name = _clean_name(name)
                if not new_name:
                    raise ValueError("知识点名称不能为空")
                if len(new_name) > 24:
                    raise ValueError("知识点名称不能超过 24 个字符")
                other = self._find_node_id(conn, new_name, target_dir)
                if other and other != node_id:
                    raise ValueError(f"目标目录中已存在知识点「{new_name}」")
                sets["name"] = new_name
            if description is not None:
                sets["description"] = description.strip()[:400]
            if category is not None:
                sets["category"] = category.strip() or "概念"
            if source is not None:
                sets["source"] = source.strip()
            removed_edges = 0
            if target_dir != row["directory_id"]:
                sets["directory_id"] = target_dir
                removed_edges = conn.execute(
                    "DELETE FROM edges WHERE source_id = ? OR target_id = ?", (node_id, node_id)
                ).rowcount
            if sets:
                clause = ", ".join(f"{k} = ?" for k in sets)
                conn.execute(f"UPDATE nodes SET {clause} WHERE id = ?", (*sets.values(), node_id))
            node = dict(self._node_row(conn, node_id))
            if removed_edges:
                node["removed_edges"] = removed_edges
            return node

    def delete_node(self, node_id: str) -> dict:
        with self._lock, self._conn() as conn:
            row = self._node_row(conn, node_id)
            if not row:
                raise KeyError("知识点不存在")
            removed_edges = conn.execute(
                "DELETE FROM edges WHERE source_id = ? OR target_id = ?", (node_id, node_id)
            ).rowcount
            conn.execute("DELETE FROM nodes WHERE id = ?", (node_id,))
            return {"deleted_node": node_id, "removed_edges": removed_edges, "directory_id": row["directory_id"]}

    # ------------------------------------------------------------------ 关系
    def create_edge(self, source_id: str, target_id: str, relation: str) -> dict:
        relation = (relation or "").strip()
        if not relation:
            raise ValueError("关系名称不能为空")
        if len(relation) > 20:
            raise ValueError("关系名称不能超过 20 个字符")
        if source_id == target_id:
            raise ValueError("不能把知识点连接到它自己")
        with self._lock, self._conn() as conn:
            source = self._node_row(conn, source_id)
            target = self._node_row(conn, target_id)
            if not source or not target:
                raise KeyError("关系两端的知识点不存在")
            if source["directory_id"] != target["directory_id"]:
                raise ValueError("不同分类目录的知识点之间不能建立关系")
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
            source = self._node_row(conn, source_id)
            target = self._node_row(conn, target_id)
            if not source or not target or source["directory_id"] != target["directory_id"]:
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
            if len(new_relation) > 20:
                raise ValueError("关系名称不能超过 20 个字符")
            if new_source == new_target:
                raise ValueError("不能把知识点连接到它自己")
            source = self._node_row(conn, new_source)
            target = self._node_row(conn, new_target)
            if not source or not target:
                raise KeyError("关系两端的知识点不存在")
            if source["directory_id"] != target["directory_id"]:
                raise ValueError("不同分类目录的知识点之间不能建立关系")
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
            row = self._edge_row(conn, edge_id)
            if not row:
                raise KeyError("关系不存在")
            source = self._node_row(conn, row["source_id"])
            directory_id = source["directory_id"] if source else None
            conn.execute("DELETE FROM edges WHERE id = ?", (edge_id,))
            return {"deleted_edge": edge_id, "directory_id": directory_id}

    # ------------------------------------------------------------------ 清空
    def clear(self, directory_id: str | None = None) -> dict:
        """清空某个分类目录的节点与关系；directory_id 为 None 时清空所有目录内的图谱内容（保留目录）。"""
        with self._lock, self._conn() as conn:
            if directory_id is None:
                removed_edges = conn.execute("DELETE FROM edges").rowcount
                removed_nodes = conn.execute("DELETE FROM nodes").rowcount
            else:
                ids = [
                    r["id"] for r in conn.execute("SELECT id FROM nodes WHERE directory_id = ?", (directory_id,)).fetchall()
                ]
                removed_edges = 0
                if ids:
                    marks = ",".join("?" * len(ids))
                    params = tuple(ids)
                    removed_edges = conn.execute(
                        f"DELETE FROM edges WHERE source_id IN ({marks}) OR target_id IN ({marks})",
                        params + params,
                    ).rowcount
                removed_nodes = conn.execute("DELETE FROM nodes WHERE directory_id = ?", (directory_id,)).rowcount
        return {"removed_nodes": removed_nodes, "removed_edges": removed_edges}


@lru_cache
def get_graph_store() -> GraphStore:
    return GraphStore(get_settings().store_dir)
