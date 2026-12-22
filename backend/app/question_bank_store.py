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

PART_NAMES = {"ds": "数据结构", "co": "计算机组成原理", "os": "操作系统", "cn": "计算机网络"}
PART_ORDER = {"ds": 1, "co": 2, "os": 3, "cn": 4}
IMAGE_TARGETS = ("stem", "option:A", "option:B", "option:C", "option:D", "explanation")
MANUAL_FINGERPRINT = "manual-entry-v1"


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
            # 排序/连接所需的临时 B-Tree 放内存，避免后台进程临时目录不可用时无法打开数据库
            conn.execute("PRAGMA temp_store = MEMORY")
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
            conn.execute(
                "CREATE TABLE IF NOT EXISTS question_images ("
                "id TEXT PRIMARY KEY,"
                "question_id TEXT NOT NULL,"
                "target TEXT NOT NULL,"
                "stored_name TEXT NOT NULL,"
                "original_name TEXT NOT NULL DEFAULT '',"
                "mime_type TEXT NOT NULL DEFAULT '',"
                "size INTEGER NOT NULL DEFAULT 0,"
                "position INTEGER NOT NULL DEFAULT 0,"
                "created_at TEXT NOT NULL"
                ")"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS question_submissions ("
                "id TEXT PRIMARY KEY,"
                "user_id TEXT NOT NULL,"
                "username TEXT NOT NULL DEFAULT '',"
                "display_name TEXT NOT NULL DEFAULT '',"
                "status TEXT NOT NULL DEFAULT 'pending',"
                "payload_json TEXT NOT NULL,"
                "review_note TEXT NOT NULL DEFAULT '',"
                "reviewed_by TEXT NOT NULL DEFAULT '',"
                "submitted_at TEXT NOT NULL,"
                "reviewed_at TEXT NOT NULL DEFAULT '',"
                "question_id TEXT NOT NULL DEFAULT ''"
                ")"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_qsub_user ON question_submissions(user_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_qsub_status ON question_submissions(status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_qb_source ON questions(source_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_qb_chapter ON questions(chapter_uid)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_qb_unique ON questions(source_id, chapter_uid, number)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_qimg_question ON question_images(question_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_qimg_target ON question_images(question_id, target)")
            # Redis 缓存版本：任意题库数据写入都会通过触发器自增版本，
            # 读接口缓存 key 含版本号，因此管理员新增/编辑/审核/图片变更后自动失效，无需手工清理。
            conn.execute(
                "CREATE TABLE IF NOT EXISTS cache_state (id INTEGER PRIMARY KEY CHECK (id = 1), version INTEGER NOT NULL DEFAULT 0)"
            )
            conn.execute("INSERT OR IGNORE INTO cache_state (id, version) VALUES (1, 0)")
            for table in ("questions", "sources", "question_images", "question_submissions"):
                for op in ("INSERT", "UPDATE", "DELETE"):
                    conn.execute(
                        f"CREATE TRIGGER IF NOT EXISTS trg_qbcache_{table}_{op.lower()} "
                        f"AFTER {op} ON {table} BEGIN UPDATE cache_state SET version = version + 1 WHERE id = 1; END"
                    )

    def cache_version(self) -> int:
        """题库缓存版本（SQLite 触发器在任意写操作后自增）。"""
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT version FROM cache_state WHERE id = 1").fetchone()
            return int(row["version"]) if row else 0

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

    def _refresh_source_stats(self, source_id: str) -> None:
        """按题目表重新汇总某来源的数量统计（手动新增/编辑/图片变化后调用）。"""
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS total, "
                "COALESCE(SUM(CASE WHEN origin IN ('local','manual') THEN 1 ELSE 0 END),0) AS local_count, "
                "COALESCE(SUM(CASE WHEN origin = 'ai' THEN 1 ELSE 0 END),0) AS ai_count, "
                "COALESCE(SUM(CASE WHEN needs_review = 1 THEN 1 ELSE 0 END),0) AS needs_review_count "
                "FROM questions WHERE source_id = ?",
                (source_id,),
            ).fetchone()
            conn.execute(
                "UPDATE sources SET total_questions=?, local_count=?, ai_count=?, needs_review_count=? WHERE id=?",
                (row["total"], row["local_count"], row["ai_count"], row["needs_review_count"], source_id),
            )

    def list_source_image_files(self, source_id: str) -> list[str]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                "SELECT qi.stored_name FROM question_images qi JOIN questions q ON q.id = qi.question_id WHERE q.source_id = ?",
                (source_id,),
            ).fetchall()
            return [r["stored_name"] for r in rows]

    def delete_source(self, source_id: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
            if not row:
                return None
            conn.execute("DELETE FROM question_images WHERE question_id IN (SELECT id FROM questions WHERE source_id = ?)", (source_id,))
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
            conn.execute("DELETE FROM question_images WHERE question_id IN (SELECT id FROM questions WHERE source_id = ?)", (source_id,))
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

    # ------------------------------------------------------------------ 图片附件
    @staticmethod
    def _image_public(row: sqlite3.Row | dict) -> dict:
        d = dict(row)
        image_id = d["id"]
        return {
            "id": image_id,
            "question_id": d["question_id"],
            "target": d["target"],
            "url": f"/api/question-bank/images/{image_id}",
            "original_name": d.get("original_name") or "",
            "mime_type": d.get("mime_type") or "",
            "size": int(d.get("size") or 0),
            "position": int(d.get("position") or 0),
        }

    @staticmethod
    def _images_map(conn: sqlite3.Connection, qids: list[str]) -> dict[str, dict[str, list[dict]]]:
        result: dict[str, dict[str, list[dict]]] = {qid: {} for qid in qids}
        if not qids:
            return result
        placeholders = ",".join("?" for _ in qids)
        rows = conn.execute(
            f"SELECT * FROM question_images WHERE question_id IN ({placeholders}) "
            "ORDER BY target, position, rowid",
            qids,
        ).fetchall()
        for r in rows:
            qmap = result.setdefault(r["question_id"], {})
            qmap.setdefault(r["target"], []).append(
                {
                    "id": r["id"],
                    "target": r["target"],
                    "url": f"/api/question-bank/images/{r['id']}",
                    "original_name": r["original_name"] or "",
                    "mime_type": r["mime_type"] or "",
                    "size": int(r["size"] or 0),
                    "position": int(r["position"] or 0),
                }
            )
        return result

    def get_image(self, image_id: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM question_images WHERE id = ?", (image_id,)).fetchone()
            return dict(row) if row else None

    def get_question_images_grouped(self, qid: str) -> dict[str, list[dict]]:
        with self._lock, self._conn() as conn:
            return self._images_map(conn, [qid]).get(qid, {})

    def add_image(
        self, question_id: str, target: str, stored_name: str, original_name: str, mime_type: str, size: int
    ) -> dict | None:
        q = self.get_question(question_id)
        if not q:
            return None
        image_id = "img_" + uuid.uuid4().hex[:12]
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 AS next_pos FROM question_images WHERE question_id=? AND target=?",
                (question_id, target),
            ).fetchone()
            position = int(row["next_pos"] or 0)
            conn.execute(
                "INSERT INTO question_images (id, question_id, target, stored_name, original_name, mime_type, size, position, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (image_id, question_id, target, stored_name, original_name, mime_type, size, position, _now_iso()),
            )
        self._recalc_needs_review(question_id)
        self._refresh_source_stats(q["source_id"])
        with self._lock, self._conn() as conn:
            r = conn.execute("SELECT * FROM question_images WHERE id = ?", (image_id,)).fetchone()
            return self._image_public(r) if r else None

    def delete_image(self, image_id: str) -> dict | None:
        raw = self.get_image(image_id)
        if not raw:
            return None
        q = self.get_question(raw["question_id"])
        with self._lock, self._conn() as conn:
            conn.execute("DELETE FROM question_images WHERE id = ?", (image_id,))
        if q:
            self._recalc_needs_review(q["id"])
            self._refresh_source_stats(q["source_id"])
        return raw

    @staticmethod
    def _question_needs_review(stem: str, options: list[str], answer: str, explanation: str, images: dict[str, list[dict]]) -> bool:
        if not str(stem or "").strip() and not images.get("stem"):
            return True
        if str(answer or "").strip().upper() not in ("A", "B", "C", "D"):
            return True
        for i, letter in enumerate("ABCD"):
            opt = str(options[i]).strip() if i < len(options) else ""
            if not opt and not images.get(f"option:{letter}"):
                return True
        if not str(explanation or "").strip() and not images.get("explanation"):
            return True
        return False

    def _recalc_needs_review(self, question_id: str) -> None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
            if not row:
                return
            q = self._row_question(row)
            images = self._images_map(conn, [question_id]).get(question_id, {})
            needs = self._question_needs_review(q.get("stem") or "", q.get("options") or [], q.get("answer") or "", q.get("explanation") or "", images)
            conn.execute("UPDATE questions SET needs_review = ? WHERE id = ?", (1 if needs else 0, question_id))

    # ------------------------------------------------------------------ 手动新增 / 编辑题目
    def create_manual_question(self, payload: dict) -> dict:
        part_code = str(payload.get("part_code") or "").strip().lower()
        if part_code not in PART_NAMES:
            raise ValueError("请选择有效的科目分类（数据结构 / 计算机组成原理 / 操作系统 / 计算机网络）")
        chapter_key = str(payload.get("chapter_key") or "").strip()[:16] or "1"
        chapter_title = str(payload.get("chapter_title") or "").strip()[:60]
        stem = str(payload.get("stem") or "").strip()
        raw_options = payload.get("options") or []
        options = [str(raw_options[i]).strip() if i < len(raw_options) else "" for i in range(4)]
        answer = str(payload.get("answer") or "").strip().upper()
        if answer not in ("A", "B", "C", "D"):
            raise ValueError("答案必须为 A / B / C / D 之一")
        explanation = str(payload.get("explanation") or "").strip()
        part_name = PART_NAMES[part_code]
        part_order = PART_ORDER[part_code]
        chapter_uid = f"{part_code}:{chapter_key}"
        now = _now_iso()
        qid = "qb_" + uuid.uuid4().hex[:12]
        with self._lock, self._conn() as conn:
            src = conn.execute("SELECT * FROM sources WHERE fingerprint = ?", (MANUAL_FINGERPRINT,)).fetchone()
            if src:
                source_id = src["id"]
            else:
                source_id = "src_" + uuid.uuid4().hex[:10]
                conn.execute(
                    "INSERT INTO sources (id, title, question_filename, solution_filename, question_hash, solution_hash, "
                    "fingerprint, question_path, solution_path, created_at, created_ts) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        source_id,
                        "手动添加的题目",
                        "手动录入",
                        "手动录入",
                        "",
                        "",
                        MANUAL_FINGERPRINT,
                        "",
                        "",
                        now,
                        time.time(),
                    ),
                )
            existing = conn.execute(
                "SELECT chapter_title, chapter_seq FROM questions WHERE source_id=? AND chapter_uid=? ORDER BY number LIMIT 1",
                (source_id, chapter_uid),
            ).fetchone()
            if existing:
                chapter_seq = int(existing["chapter_seq"])
                if not chapter_title:
                    chapter_title = existing["chapter_title"] or ""
            else:
                seq_row = conn.execute(
                    "SELECT COALESCE(MAX(chapter_seq),0)+1 AS next_seq FROM questions WHERE source_id=? AND part_code=?",
                    (source_id, part_code),
                ).fetchone()
                chapter_seq = int(seq_row["next_seq"] or 1)
            if not chapter_title:
                chapter_title = "未分类章节"
            num_row = conn.execute(
                "SELECT COALESCE(MAX(number),0)+1 AS next_num FROM questions WHERE source_id=? AND chapter_uid=?",
                (source_id, chapter_uid),
            ).fetchone()
            number = int(num_row["next_num"] or 1)
            needs = self._question_needs_review(stem, options, answer, explanation, {})
            conn.execute(
                "INSERT INTO questions (id, source_id, part_code, part_name, part_order, chapter_key, chapter_title, "
                "chapter_seq, chapter_uid, number, stem, options_json, answer, explanation, question_raw, solution_raw, "
                "origin, needs_review, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    qid,
                    source_id,
                    part_code,
                    part_name,
                    part_order,
                    chapter_key,
                    chapter_title,
                    chapter_seq,
                    chapter_uid,
                    number,
                    stem,
                    json.dumps(options, ensure_ascii=False),
                    answer,
                    explanation,
                    "",
                    "",
                    "manual",
                    1 if needs else 0,
                    now,
                ),
            )
        self._refresh_source_stats(source_id)
        return self.get_question(qid)

    def set_question_needs_review(self, qid: str, needs_review: bool) -> dict | None:
        existing = self.get_question(qid)
        if not existing:
            return None
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE questions SET needs_review = ? WHERE id = ?",
                (1 if needs_review else 0, qid),
            )
        self._refresh_source_stats(existing["source_id"])
        return self.get_question(qid)

    def clear_all_needs_review(self) -> int:
        with self._lock, self._conn() as conn:
            source_rows = conn.execute("SELECT DISTINCT source_id FROM questions WHERE needs_review = 1").fetchall()
            cur = conn.execute("UPDATE questions SET needs_review = 0 WHERE needs_review = 1")
            cleared = cur.rowcount or 0
        for row in source_rows:
            self._refresh_source_stats(row["source_id"])
        return cleared

    def update_question_content(self, qid: str, payload: dict) -> dict | None:
        existing = self.get_question(qid)
        if not existing:
            return None
        stem = str(payload.get("stem", existing.get("stem") or "")).strip()
        raw_options = payload.get("options", existing.get("options") or [])
        if not isinstance(raw_options, list):
            raise ValueError("options 必须为 4 个选项文本组成的数组")
        options = [str(raw_options[i]).strip() if i < len(raw_options) else "" for i in range(4)]
        answer = str(payload.get("answer", existing.get("answer") or "")).strip().upper()
        if answer not in ("A", "B", "C", "D"):
            raise ValueError("答案必须为 A / B / C / D 之一")
        explanation = str(payload.get("explanation", existing.get("explanation") or "")).strip()
        images = self.get_question_images_grouped(qid)
        needs = self._question_needs_review(stem, options, answer, explanation, images)
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE questions SET stem=?, options_json=?, answer=?, explanation=?, needs_review=? WHERE id=?",
                (stem, json.dumps(options, ensure_ascii=False), answer, explanation, 1 if needs else 0, qid),
            )
        self._refresh_source_stats(existing["source_id"])
        return self.get_question(qid)

    def get_question(self, qid: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT q.*, s.title AS source_title FROM questions q LEFT JOIN sources s ON s.id = q.source_id WHERE q.id = ?",
                (qid,),
            ).fetchone()
            if not row:
                return None
            q = self._row_question(row)
            q["images"] = self._images_map(conn, [qid]).get(qid, {})
            return q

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
            items = [self._row_question(r) for r in rows]
            img_map = self._images_map(conn, [x["id"] for x in items])
        for item in items:
            item["images"] = img_map.get(item["id"], {})
        total_pages = max(1, (total + page_size - 1) // page_size)
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
        }

    # ------------------------------------------------------------------ 考试组卷可用题库
    @staticmethod
    def _exam_pool_conditions(part_code: str | None = None, chapter_uid: str | None = None) -> tuple[str, list[Any]]:
        """模拟考试可自动判分的选择题初筛：非待核对、答案为单个 A-D；选项/解析允许为文字或图片。"""
        conds = ["q.needs_review = 0", "q.answer GLOB '[A-D]'"]
        params: list[Any] = []
        if part_code:
            conds.append("q.part_code = ?")
            params.append(part_code)
        if chapter_uid:
            conds.append("q.chapter_uid = ?")
            params.append(chapter_uid)
        return " AND ".join(conds), params

    def get_exam_eligible_questions(self, part_code: str | None = None, chapter_uid: str | None = None) -> list[dict]:
        where_sql, params = self._exam_pool_conditions(part_code, chapter_uid)
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                f"SELECT q.*, s.title AS source_title FROM questions q LEFT JOIN sources s ON s.id = q.source_id "
                f"WHERE {where_sql} ORDER BY q.part_order, q.chapter_seq, q.number",
                params,
            ).fetchall()
            items = [self._row_question(r) for r in rows]
            img_map = self._images_map(conn, [x["id"] for x in items])
        eligible: list[dict] = []
        for q in items:
            images = img_map.get(q["id"], {})
            q["images"] = images
            opts = q.get("options") or []
            if len(opts) != 4:
                continue
            for i, letter in enumerate("ABCD"):
                if not str(opts[i]).strip() and not images.get(f"option:{letter}"):
                    break
            else:
                if not str(q.get("stem") or "").strip() and not images.get("stem"):
                    continue
                if not str(q.get("explanation") or "").strip() and not images.get("explanation"):
                    continue
                # AI 整理的图片题只有在人工补充了图片后才允许进入自动判分题库
                if q.get("origin") == "ai" and not any(images.get(k) for k in ("stem", "option:A", "option:B", "option:C", "option:D", "explanation")):
                    continue
                if str(q.get("answer") or "").strip().upper() in ("A", "B", "C", "D"):
                    eligible.append(q)
        return eligible

    def bank_exam_pool_stats(self) -> dict:
        """返回可用于模拟考试组卷的题库统计：总数 + 按部分/章节的可选题量。"""
        items = self.get_exam_eligible_questions()
        parts_map: dict[str, dict] = {}
        chapters_map: dict[str, dict] = {}
        for q in items:
            code = q["part_code"]
            if code not in parts_map:
                parts_map[code] = {"part_code": code, "part_name": q["part_name"], "count": 0, "chapters": []}
            parts_map[code]["count"] += 1
            uid = q["chapter_uid"]
            if uid not in chapters_map:
                chapters_map[uid] = {
                    "chapter_uid": uid,
                    "chapter_key": q["chapter_key"],
                    "chapter_title": q["chapter_title"],
                    "count": 0,
                }
                parts_map[code]["chapters"].append(chapters_map[uid])
            chapters_map[uid]["count"] += 1
        # get_exam_eligible_questions 已按 part_order, chapter_seq, number 排序，这里保持该顺序
        ordered_parts = sorted(parts_map.values(), key=lambda p: PART_ORDER.get(p["part_code"], 99))
        return {"total": len(items), "parts": ordered_parts}

    # ------------------------------------------------------------------ 统计
    def get_stats(self) -> dict:
        with self._lock, self._conn() as conn:
            total = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
            needs_review = conn.execute("SELECT COUNT(*) FROM questions WHERE needs_review = 1").fetchone()[0]
            local_count = conn.execute("SELECT COUNT(*) FROM questions WHERE origin IN ('local','manual')").fetchone()[0]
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

    # ------------------------------------------------------------------ 用户题目提交 / 管理员审核
    @staticmethod
    def _row_submission(row: sqlite3.Row) -> dict:
        d = dict(row)
        try:
            payload = json.loads(d.pop("payload_json", "{}") or "{}")
        except json.JSONDecodeError:
            payload = {}
        out = dict(payload)
        out.update(d)
        return out

    def create_submission(self, user: dict, payload: dict) -> dict:
        part_code = str(payload.get("part_code") or "").strip().lower()
        if part_code not in PART_NAMES:
            raise ValueError("请选择有效的科目分类（数据结构 / 计算机组成原理 / 操作系统 / 计算机网络）")
        stem = str(payload.get("stem") or "").strip()
        if not stem:
            raise ValueError("题干不能为空")
        raw_options = payload.get("options") or []
        options = [str(raw_options[i]).strip() if i < len(raw_options) else "" for i in range(4)]
        if any(not o for o in options):
            raise ValueError("请完整填写 A、B、C、D 四个选项")
        answer = str(payload.get("answer") or "").strip().upper()
        if answer not in ("A", "B", "C", "D"):
            raise ValueError("答案必须为 A / B / C / D 之一")
        explanation = str(payload.get("explanation") or "").strip()
        if not explanation:
            raise ValueError("请填写答案解析，方便管理员审核")
        clean = {
            "part_code": part_code,
            "part_name": PART_NAMES[part_code],
            "chapter_key": str(payload.get("chapter_key") or "").strip()[:16] or "1",
            "chapter_title": str(payload.get("chapter_title") or "").strip()[:60],
            "stem": stem,
            "options": options,
            "answer": answer,
            "explanation": explanation,
        }
        sid = "sub_" + uuid.uuid4().hex[:12]
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO question_submissions (id, user_id, username, display_name, status, payload_json, submitted_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    sid,
                    user.get("id") or "",
                    user.get("username") or "",
                    user.get("display_name") or user.get("username") or "",
                    "pending",
                    json.dumps(clean, ensure_ascii=False),
                    _now_iso(),
                ),
            )
            row = conn.execute("SELECT * FROM question_submissions WHERE id=?", (sid,)).fetchone()
            return self._row_submission(row)

    def list_submissions(self, user_id: str | None = None, status: str | None = None) -> list[dict]:
        where = []
        params: list[Any] = []
        if user_id:
            where.append("user_id = ?")
            params.append(user_id)
        if status:
            where.append("status = ?")
            params.append(status)
        where_sql = ("WHERE " + " AND ".join(where)) if where else ""
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM question_submissions {where_sql} ORDER BY submitted_at DESC, rowid DESC",
                params,
            ).fetchall()
            return [self._row_submission(r) for r in rows]

    def get_submission(self, submission_id: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM question_submissions WHERE id=?", (submission_id,)).fetchone()
            return self._row_submission(row) if row else None

    def delete_user_submissions(self, user_id: str) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("DELETE FROM question_submissions WHERE user_id=?", (user_id,))

    def review_submission(self, submission_id: str, action: str, note: str, reviewer: str) -> dict:
        sub = self.get_submission(submission_id)
        if not sub:
            raise KeyError("题目申请不存在")
        if sub.get("status") != "pending":
            raise ValueError("该题目申请已处理，不能重复审核")
        if action not in ("approve", "reject"):
            raise ValueError("审核动作无效")
        question = None
        question_id = ""
        if action == "approve":
            question = self.create_manual_question(
                {
                    "part_code": sub["part_code"],
                    "chapter_key": sub.get("chapter_key") or "1",
                    "chapter_title": sub.get("chapter_title") or "",
                    "stem": sub["stem"],
                    "options": sub["options"],
                    "answer": sub["answer"],
                    "explanation": sub["explanation"],
                }
            )
            question_id = question["id"]
            status = "approved"
        else:
            status = "rejected"
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE question_submissions SET status=?, review_note=?, reviewed_by=?, reviewed_at=?, question_id=? WHERE id=?",
                (status, (note or "").strip()[:300], reviewer, _now_iso(), question_id, submission_id),
            )
        return {"submission": self.get_submission(submission_id), "question": question}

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
