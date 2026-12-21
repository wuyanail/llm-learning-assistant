"""轻量向量库：SQLite 持久化 + numpy 余弦相似度检索，无外部原生依赖。

选择说明：ChromaDB 1.x 的 Rust SQLite 后端在部分 Windows 环境（含受限沙箱）下无法
打开数据库文件，而 0.x 依赖的 chroma-hnswlib 需要本机编译。为保证环境开箱即用，
这里用 SQLite 存文本与向量、numpy 做暴力余弦检索；数据量大时可替换为 Chroma/FAISS。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

from app.config import get_settings


class VectorStore:
    def __init__(self, store_dir: Path, collection: str = "knowledge") -> None:
        store_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = store_dir / f"{collection}.sqlite3"
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS chunks ("
                "id TEXT PRIMARY KEY,"
                "document TEXT NOT NULL,"
                "metadata TEXT NOT NULL,"
                "embedding BLOB NOT NULL"
                ")"
            )

    def add(
        self,
        ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[dict],
    ) -> None:
        rows = []
        for i in range(len(ids)):
            blob = np.asarray(embeddings[i], dtype=np.float32).tobytes()
            rows.append((ids[i], documents[i], json.dumps(metadatas[i], ensure_ascii=False), blob))
        with self._lock, self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO chunks(id, document, metadata, embedding) VALUES(?,?,?,?)",
                rows,
            )

    def query(self, query_embedding: list[float], top_k: int) -> dict:
        q = np.asarray(query_embedding, dtype=np.float32)
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT id, document, metadata, embedding FROM chunks").fetchall()
        if not rows:
            return {"documents": [[]], "metadatas": [[]], "distances": [[]]}

        embs = np.vstack([np.frombuffer(r[3], dtype=np.float32) for r in rows])
        sims = embs @ q  # 向量已归一化，点积即余弦相似度
        order = np.argsort(-sims)[:top_k]

        documents = [rows[i][1] for i in order]
        metadatas = [json.loads(rows[i][2]) for i in order]
        distances = [1.0 - float(sims[i]) for i in order]
        return {"documents": [documents], "metadatas": [metadatas], "distances": [distances]}


    def list_chunks(self, source: str | None = None) -> list[dict]:
        """返回已入库的文本片段（可按资料来源文件名过滤），供知识图谱抽取使用。"""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT id, document, metadata FROM chunks ORDER BY rowid").fetchall()
            finally:
                conn.close()
        result: list[dict] = []
        for cid, document, metadata in rows:
            meta = json.loads(metadata)
            if source is not None and meta.get("source") != source:
                continue
            result.append({"id": cid, "document": document, "metadata": meta})
        return result

    def list_sources(self) -> list[dict]:
        """返回各资料来源及其片段数量。"""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT metadata FROM chunks").fetchall()
            finally:
                conn.close()
        counts: dict[str, int] = {}
        for (metadata,) in rows:
            src = json.loads(metadata).get("source") or "未知资料"
            counts[src] = counts.get(src, 0) + 1
        return [{"source": name, "chunks": count} for name, count in counts.items()]


@lru_cache
def get_store() -> VectorStore:
    return VectorStore(get_settings().store_dir)
