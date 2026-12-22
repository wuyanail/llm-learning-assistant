"""模拟考试持久化：试卷题目、限时状态、答题进度、自动判分结果与解析。"""
from __future__ import annotations

import json
import sqlite3
import threading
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


class ExamStore:
    def __init__(self, store_dir: Path, filename: str = "exams.sqlite3") -> None:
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
                "CREATE TABLE IF NOT EXISTS exams ("
                "id TEXT PRIMARY KEY,"
                "user_id TEXT NOT NULL DEFAULT '',"
                "title TEXT NOT NULL,"
                "scope TEXT NOT NULL,"
                "scope_label TEXT NOT NULL DEFAULT '',"
                "directory_id TEXT,"
                "difficulty TEXT NOT NULL,"
                "duration_minutes INTEGER NOT NULL,"
                "choice_count INTEGER NOT NULL,"
                "subjective_count INTEGER NOT NULL,"
                "total_questions INTEGER NOT NULL,"
                "total_score INTEGER NOT NULL,"
                "choice_score INTEGER NOT NULL,"
                "subjective_score INTEGER NOT NULL,"
                "mode TEXT NOT NULL DEFAULT 'template',"
                "status TEXT NOT NULL DEFAULT 'ready',"
                "created_at TEXT NOT NULL,"
                "started_at TEXT,"
                "deadline_at TEXT,"
                "submitted_at TEXT,"
                "started_ts REAL,"
                "deadline_ts REAL,"
                "time_spent_seconds INTEGER,"
                "auto_submitted INTEGER NOT NULL DEFAULT 0,"
                "questions_json TEXT NOT NULL,"
                "answers_json TEXT NOT NULL DEFAULT '{}',"
                "result_json TEXT,"
                "score REAL,"
                "max_score REAL,"
                "percentage REAL,"
                "grading_mode TEXT"
                ")"
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(exams)").fetchall()}
            if "user_id" not in cols:
                conn.execute("ALTER TABLE exams ADD COLUMN user_id TEXT NOT NULL DEFAULT ''")

    @staticmethod
    def _row_to_exam(row: sqlite3.Row) -> dict:
        data = dict(row)
        try:
            data["questions"] = json.loads(data.pop("questions_json") or "[]")
        except json.JSONDecodeError:
            data["questions"] = []
        try:
            data["answers"] = json.loads(data.pop("answers_json") or "{}")
        except json.JSONDecodeError:
            data["answers"] = {}
        raw_result = data.pop("result_json", None)
        if raw_result:
            try:
                data["result"] = json.loads(raw_result)
            except json.JSONDecodeError:
                data["result"] = None
        else:
            data["result"] = None
        data["auto_submitted"] = bool(data.get("auto_submitted"))
        return data

    def create_exam(self, paper: dict[str, Any]) -> dict:
        exam_id = "exam_" + uuid.uuid4().hex[:10]
        created_at = _now_iso()
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO exams (id, user_id, title, scope, scope_label, directory_id, difficulty, duration_minutes, "
                "choice_count, subjective_count, total_questions, total_score, choice_score, subjective_score, "
                "mode, status, created_at, questions_json, answers_json) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    exam_id,
                    paper.get("user_id") or "",
                    paper["title"],
                    paper.get("scope") or "global",
                    paper.get("scope_label") or "",
                    paper.get("directory_id"),
                    paper["difficulty"],
                    paper["duration_minutes"],
                    paper["choice_count"],
                    paper["subjective_count"],
                    paper["total_questions"],
                    paper["total_score"],
                    paper["choice_score"],
                    paper["subjective_score"],
                    paper.get("mode") or "template",
                    "ready",
                    created_at,
                    json.dumps(paper["questions"], ensure_ascii=False),
                    "{}",
                ),
            )
        return self.get_exam(exam_id)

    def get_exam(self, exam_id: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM exams WHERE id = ?", (exam_id,)).fetchone()
            return self._row_to_exam(row) if row else None

    def list_exams(self, limit: int = 40, user_id: str | None = None, include_legacy: bool = False) -> list[dict]:
        with self._lock, self._conn() as conn:
            if user_id is None:
                where_sql = ""
                params: tuple = (limit,)
            elif include_legacy:
                where_sql = "WHERE (user_id = ? OR user_id = '') "
                params = (user_id, limit)
            else:
                where_sql = "WHERE user_id = ? "
                params = (user_id, limit)
            rows = conn.execute(
                "SELECT id, user_id, title, scope, scope_label, directory_id, difficulty, duration_minutes, "
                "choice_count, subjective_count, total_questions, total_score, choice_score, subjective_score, "
                "mode, status, created_at, started_at, deadline_at, submitted_at, time_spent_seconds, "
                "auto_submitted, score, max_score, percentage, grading_mode "
                f"FROM exams {where_sql} ORDER BY rowid DESC LIMIT ?",
                params,
            ).fetchall()
        return [dict(r) | {"auto_submitted": bool(r["auto_submitted"])} for r in rows]

    def start_exam(self, exam_id: str, started_at: str, deadline_at: str, started_ts: float, deadline_ts: float) -> dict | None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE exams SET status = 'active', started_at = ?, deadline_at = ?, started_ts = ?, deadline_ts = ? "
                "WHERE id = ? AND status = 'ready'",
                (started_at, deadline_at, started_ts, deadline_ts, exam_id),
            )
        return self.get_exam(exam_id)

    def save_answers(self, exam_id: str, answers: dict[str, Any]) -> bool:
        payload = json.dumps(answers or {}, ensure_ascii=False)
        with self._lock, self._conn() as conn:
            cur = conn.execute(
                "UPDATE exams SET answers_json = ? WHERE id = ? AND status = 'active'",
                (payload, exam_id),
            )
            return cur.rowcount > 0

    def mark_submitted(
        self,
        exam_id: str,
        submitted_at: str,
        time_spent_seconds: int,
        answers: dict[str, Any],
        result: dict,
        auto_submitted: bool,
    ) -> dict | None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE exams SET status = 'submitted', submitted_at = ?, time_spent_seconds = ?, "
                "answers_json = ?, result_json = ?, auto_submitted = ?, score = ?, max_score = ?, "
                "percentage = ?, grading_mode = ? WHERE id = ?",
                (
                    submitted_at,
                    int(time_spent_seconds),
                    json.dumps(answers or {}, ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False),
                    1 if auto_submitted else 0,
                    result.get("total_score"),
                    result.get("max_score"),
                    result.get("percentage"),
                    result.get("grading_mode"),
                    exam_id,
                ),
            )
        return self.get_exam(exam_id)

    def submitted_practice(self, user_id: str, include_legacy: bool = False) -> list[dict]:
        """已提交模拟考试的刷题记录：日期、实际作答题数（未作答不计入刷题量，提交日期计为打卡）。"""
        with self._lock, self._conn() as conn:
            if include_legacy:
                rows = conn.execute(
                    "SELECT submitted_at, answers_json FROM exams "
                    "WHERE status = 'submitted' AND (user_id = ? OR user_id = '')",
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT submitted_at, answers_json FROM exams WHERE status = 'submitted' AND user_id = ?",
                    (user_id,),
                ).fetchall()
        records = []
        for row in rows:
            date_str = (row["submitted_at"] or "")[:10]
            if len(date_str) != 10:
                continue
            try:
                answers = json.loads(row["answers_json"] or "{}")
            except json.JSONDecodeError:
                answers = {}
            answered = 0
            if isinstance(answers, dict):
                answered = sum(1 for v in answers.values() if str(v).strip())
            records.append({"date": date_str, "answered": answered})
        return records

    def delete_exam(self, exam_id: str) -> bool:
        with self._lock, self._conn() as conn:
            cur = conn.execute("DELETE FROM exams WHERE id = ?", (exam_id,))
            return cur.rowcount > 0


@lru_cache
def get_exam_store() -> ExamStore:
    return ExamStore(get_settings().store_dir)
