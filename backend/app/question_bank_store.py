"""题目仓库存储：来源试卷、结构化题目（题干/选项/答案/解析）与 AI 整理缓存。"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import get_settings


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class QuestionBankStore:
    def __init__(self, store_dir: Path, filename: str = "question_bank.sqlite3") -> None:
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
                "CREATE TABLE IF NOT EXISTS sources ("
                "id TEXT PRIMARY KEY,"
                "title TEXT NOT NULL,"
                "question_filename TEXT NOT NULL,"
                "solution_filename TEXT NOT NULL,"
                "question_hash TEXT NOT NULL,"
                "solution_hash TEXT NOT NULL,"
                "fingerprint TEXT NOT NULL UNIQUE,"
                "question_path TEXT,"
                "solution_path TEXT,"
                "created_at TEXT NOT NULL,"
                "created_ts REAL NOT NULL,"
                "total_questions INTEGER NOT NULL DEFAULT 0,"
                "local_count INTEGER NOT NULL DEFAULT 0,"
                "ai_count INTEGER NOT NULL DEFAULT 0,"
                "ai_calls INTEGER NOT NULL DEFAULT 0,"
                "ai_cache_hits INTEGER NOT NULL DEFAULT 0,"
                "needs_review_count INTEGER NOT NULL DEFAULT 0,"
                "stats_json TEXT NOT NULL DEFAULT '{}'"
                ")"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS questions ("
                "id TEXT PRIMARY KEY,"
                "source_id TEXT NOT NULL,"
                "part_code TEXT NOT NULL,"
                "part_name TEXT NOT NULL,"
                "part_order INTEGER NOT NULL,"
                "chapter_key TEXT NOT NULL,"
                "chapter_title TEXT NOT NULL,"
                "chapter_seq INTEGER NOT NULL,"
                "chapter_uid TEXT NOT NULL,"
                "number INTEGER NOT NULL,"
                "stem TEXT NOT NULL,"
                "options_json TEXT NOT NULL,"
                "answer TEXT NOT NULL,"
                "explanation TEXT NOT NULL,"
                "question_raw TEXT NOT NULL,"
                "solution_raw TEXT NOT NULL,"
                "origin TEXT NOT NULL DEFAULT 'local',"
                "needs_review INTEGER NOT NULL DEFAULT 0,"
                "created_at TEXT NOT NULL"
                ")"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS ai_cache ("
                "cache_key TEXT PRIMARY KEY,"
                "result_json TEXT NOT NULL,"
                "created_at TEXT NOT NULL"
                ")"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_qb_source ON questions(source_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_qb_chapter ON questions(chapter_uid)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_qb_unique ON questions(source_id, chapter_uid, number)")

    # ------------------------------------------------------------------ 来源
    def _row_source(self, row: sqlite3.Row) -> dict:
        d = dict(row)
        try:
            d["stats"] = json.loads(d.pop("stats_json", "{}") or "{}")
        except json.JSONDecodeError:
            d["stats"] = {}
        return d

    def find_source_by_fingerprint(self, fingerprint: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM sources WHERE fingerprint = ?", (fingerprint,)).fetchone()
            return self._row_source(row) if row else None

    def get_source(self, source_id: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
            return self._row_source(row) if row else None

    def create_source(
        self,
        title: str,
        question_filename: str,
        solution_filename: str,
        question_hash: str,
        solution_hash: str,
        fingerprint: str,
        question_path: str = "",
        solution_path: str = "",
    ) -> dict:
        source_id = "src_" + uuid.uuid4().hex[:10]
        now = time.time()
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO sources (id, title, question_filename, solution_filename, question_hash, solution_hash, "
                "fingerprint, question_path, solution_path, created_at, created_ts) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    source_id,
                    title,
                    question_filename,
                    solution_filename,
                    question_hash,
                    solution_hash,
                    fingerprint,
                    question_path,
                    solution_path,
                    _now_iso(),
                    now,
                ),
            )
        return self.get_source(source_id)

    def update_source_stats(self, source_id: str, stats: dict, total: int, local: int, ai: int, ai_calls: int, cache_hits: int, needs_review: int) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE sources SET total_questions=?, local_count=?, ai_count=?, ai_calls=?, ai_cache_hits=?, "
                "needs_review_count=?, stats_json=? WHERE id=?",
                (total, local, ai, ai_calls, cache_hits, needs_review, json.dumps(stats, ensure_ascii=False), source_id),
            )

    def list_sources(self) -> list[dict]:
        with self._lock, self._conn() as conn:
            rows = conn.execute("SELECT * FROM sources ORDER BY created_ts DESC, rowid DESC").fetchall()
        return [self._row_source(r) for r in rows]

    def delete_source(self, source_id: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
            if not row:
                return None
            conn.execute("DELETE FROM questions WHERE source_id = ?", (source_id,))
            conn.execute("DELETE FROM sources WHERE id = ?", (source_id,))
            return self._row_source(row)

    # ------------------------------------------------------------------ 题目
    def add_questions(self, source_id: str, questions: list[dict]) -> None:
        now = _now_iso()
        rows = []
        for q in questions:
            rows.append(
                (
                    "qb_" + uuid.uuid4().hex[:12],
                    source_id,
                    q["part_code"],
                    q["part_name"],
                    int(q.get("part_order", 99)),
                    q["chapter_key"],
                    q.get("chapter_title") or "",
                    int(q.get("chapter_seq", 0)),
                    q["chapter_uid"],
                    int(q["number"]),
                    q["stem"],
                    json.dumps(q.get("options") or [], ensure_ascii=False),
                    q.get("answer") or "",
                    q.get("explanation") or "",
                    q.get("question_raw") or "",
                    q.get("solution_raw") or "",
                    q.get("origin") or "local",
                    1 if q.get("needs_review") else 0,
                    now,
                )
            )
        with self._lock, self._conn() as conn:
            conn.execute("DELETE FROM questions WHERE source_id = ?", (source_id,))
            conn.executemany(
                "INSERT INTO questions (id, source_id, part_code, part_name, part_order, chapter_key, chapter_title, "
                "chapter_seq, chapter_uid, number, stem, options_json, answer, explanation, question_raw, solution_raw, "
                "origin, needs_review, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )

    def _row_question(self, row: sqlite3.Row) -> dict:
        d = dict(row)
        try:
            d["options"] = json.loads(d.pop("options_json", "[]") or "[]")
        except json.JSONDecodeError:
            d["options"] = []
        d["needs_review"] = bool(d.get("needs_review"))
        return d

    def get_question(self, qid: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT q.*, s.title AS source_title FROM questions q LEFT JOIN sources s ON s.id = q.source_id WHERE q.id = ?",
                (qid,),
            ).fetchone()
            return self._row_question(row) if row else None

    def list_questions(
        self,
        part_code: str | None = None,
        chapter_uid: str | None = None,
        search: str | None = None,
        source_id: str | None = None,
        needs_review: bool | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict:
        page = max(1, int(page or 1))
        page_size = max(1, min(100, int(page_size or 20)))
        where: list[str] = []
        params: list[Any] = []
        if part_code:
            where.append("q.part_code = ?")
            params.append(part_code)
        if chapter_uid:
            where.append("q.chapter_uid = ?")
            params.append(chapter_uid)
        if source_id:
            where.append("q.source_id = ?")
            params.append(source_id)
        if needs_review is not None:
            where.append("q.needs_review = ?")
            params.append(1 if needs_review else 0)
        if search and search.strip():
            for term in search.strip().split():
                like = f"%{term}%"
                where.append("(q.stem LIKE ? OR q.explanation LIKE ? OR q.options_json LIKE ? OR q.answer LIKE ? OR q.chapter_title LIKE ?)")
                params.extend([like, like, like, like, like])
        where_sql = ("WHERE " + " AND ".join(where)) if where else ""
        with self._lock, self._conn() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM questions q {where_sql}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT q.*, s.title AS source_title FROM questions q LEFT JOIN sources s ON s.id = q.source_id "
                f"{where_sql} ORDER BY s.created_ts DESC, q.part_order, q.chapter_seq, q.number LIMIT ? OFFSET ?",
                params + [page_size, (page - 1) * page_size],
            ).fetchall()
        total_pages = max(1, (total + page_size - 1) // page_size)
        return {
            "items": [self._row_question(r) for r in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
        }

    # ------------------------------------------------------------------ 统计
    def get_stats(self) -> dict:
        with self._lock, self._conn() as conn:
            total = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
            needs_review = conn.execute("SELECT COUNT(*) FROM questions WHERE needs_review = 1").fetchone()[0]
            local_count = conn.execute("SELECT COUNT(*) FROM questions WHERE origin = 'local'").fetchone()[0]
            ai_count = conn.execute("SELECT COUNT(*) FROM questions WHERE origin = 'ai'").fetchone()[0]
            src_rows = conn.execute(
                "SELECT COUNT(*) AS c, COALESCE(SUM(ai_calls),0) AS calls, COALESCE(SUM(ai_cache_hits),0) AS hits FROM sources"
            ).fetchone()
            parts = [
                dict(r)
                for r in conn.execute(
                    "SELECT part_code, part_name, COUNT(*) AS count FROM questions GROUP BY part_code, part_name "
                    "ORDER BY MIN(part_order)"
                ).fetchall()
            ]
            chapters = [
                dict(r)
                for r in conn.execute(
                    "SELECT chapter_uid, part_code, part_name, part_order, chapter_key, chapter_title, chapter_seq, COUNT(*) AS count "
                    "FROM questions GROUP BY chapter_uid, part_code, part_name, part_order, chapter_key, chapter_title, chapter_seq "
                    "ORDER BY part_order, chapter_seq"
                ).fetchall()
            ]
        return {
            "total_questions": total,
            "needs_review": needs_review,
            "local_count": local_count,
            "ai_count": ai_count,
            "source_count": src_rows["c"],
            "ai_calls_total": src_rows["calls"],
            "ai_cache_hits_total": src_rows["hits"],
            "parts": parts,
            "chapters": chapters,
        }

    # ------------------------------------------------------------------ AI 缓存
    def cache_get(self, key: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT result_json FROM ai_cache WHERE cache_key = ?", (key,)).fetchone()
            if not row:
                return None
            try:
                return json.loads(row["result_json"])
            except json.JSONDecodeError:
                return None

    def cache_set(self, key: str, result: dict) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO ai_cache (cache_key, result_json, created_at) VALUES (?,?,?)",
                (key, json.dumps(result, ensure_ascii=False), _now_iso()),
            )


@lru_cache
def get_question_bank_store() -> QuestionBankStore:
    return QuestionBankStore(get_settings().store_dir)
