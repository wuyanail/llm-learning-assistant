"""后台任务中心：上传/解析任务异步执行，状态持久化到 SQLite。

- 提交接口只做文件落盘与参数校验，立即返回 202 + job；耗时的文本抽取、向量化、
  AI 整理、知识图谱抽取在后台线程池执行。
- 任务按用户隔离；GET /api/jobs 只返回当前用户自己的任务与最近状态。
- 不依赖 Redis/Celery；后端重启时把中断的 queued/running 任务标记为失败并提示重新上传。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import get_settings

KIND_LABELS = {
    "documents_upload": "课程资料解析",
    "graph_upload": "上传资料并抽取图谱",
    "graph_extract": "从资料抽取图谱",
    "question_import": "题目 PDF 解析入库",
}
ACTIVE_STATUSES = ("queued", "running")
STATUS_LABELS = {"queued": "排队中", "running": "处理中", "succeeded": "已完成", "failed": "失败"}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class JobStore:
    def __init__(self, store_dir: Path, filename: str = "jobs.sqlite3") -> None:
        store_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = store_dir / filename
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=20)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS jobs ("
                "id TEXT PRIMARY KEY,"
                "user_id TEXT NOT NULL,"
                "username TEXT NOT NULL DEFAULT '',"
                "kind TEXT NOT NULL,"
                "title TEXT NOT NULL DEFAULT '',"
                "status TEXT NOT NULL DEFAULT 'queued',"
                "progress INTEGER NOT NULL DEFAULT 0,"
                "message TEXT NOT NULL DEFAULT '',"
                "payload_json TEXT NOT NULL DEFAULT '{}',"
                "result_json TEXT NOT NULL DEFAULT '',"
                "error TEXT NOT NULL DEFAULT '',"
                "created_at TEXT NOT NULL,"
                "started_at TEXT NOT NULL DEFAULT '',"
                "finished_at TEXT NOT NULL DEFAULT '',"
                "updated_at TEXT NOT NULL DEFAULT ''"
                ")"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_user ON jobs(user_id, created_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, created_at)")
            # 单进程本地服务重启：之前仍在排队的任务已失去执行线程，标记失败让用户可重试
            conn.execute(
                "UPDATE jobs SET status='failed', error=?, message=?, finished_at=?, updated_at=? "
                "WHERE status IN ('queued','running')",
                (
                    "服务重启，后台任务已中断，请重新上传文件",
                    "服务重启，任务中断，请重新上传文件",
                    _now(), _now(),
                ),
            )

    @staticmethod
    def _row_public(row: sqlite3.Row) -> dict:
        result: Any = None
        try:
            result = json.loads(row["result_json"]) if row["result_json"] else None
        except (TypeError, json.JSONDecodeError):
            result = None
        return {
            "id": row["id"],
            "kind": row["kind"],
            "kind_label": KIND_LABELS.get(row["kind"], row["kind"]),
            "title": row["title"],
            "status": row["status"],
            "status_label": STATUS_LABELS.get(row["status"], row["status"]),
            "progress": int(row["progress"] or 0),
            "message": row["message"],
            "result": result,
            "error": row["error"],
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "updated_at": row["updated_at"],
        }

    def create(
        self, *, user_id: str, username: str, kind: str, title: str, payload: dict,
        message: str = "已进入后台队列，等待处理…",
    ) -> dict:
        job_id = "job_" + uuid.uuid4().hex[:16]
        now = _now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO jobs (id, user_id, username, kind, title, status, progress, message, payload_json, "
                "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (job_id, user_id, username[:80], kind, title[:200], "queued", 0, message,
                 json.dumps(payload, ensure_ascii=False), now, now),
            )
            # 顺手清理 30 天前的已结束任务，避免任务表无限增长
            conn.execute("DELETE FROM jobs WHERE status NOT IN ('queued','running') AND created_at < ?",
                         ((datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S"),))
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return self._row_public(row)

    def update(
        self, job_id: str, *, status: str | None = None, progress: int | None = None,
        message: str | None = None, error: str | None = None,
        result: Any = None, set_result: bool = False,
        started: bool = False, finished: bool = False,
    ) -> dict | None:
        fields: list[str] = ["updated_at=?"]
        values: list[Any] = [_now()]
        if status is not None:
            fields.append("status=?"); values.append(status)
        if progress is not None:
            fields.append("progress=?"); values.append(max(0, min(100, int(progress))))
        if message is not None:
            fields.append("message=?"); values.append(message[:500])
        if error is not None:
            fields.append("error=?"); values.append(error[:800])
        if set_result:
            fields.append("result_json=?"); values.append(json.dumps(result, ensure_ascii=False))
        if started:
            fields.append("started_at=?"); values.append(_now())
        if finished:
            fields.append("finished_at=?"); values.append(_now())
        values.append(job_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE jobs SET {', '.join(fields)} WHERE id=?", values)
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return self._row_public(row) if row else None

    def get(self, job_id: str, user_id: str | None = None) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        if user_id is not None and row["user_id"] != user_id:
            return None
        return self._row_public(row)

    def get_full(self, job_id: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        data = self._row_public(row)
        try:
            data["payload"] = json.loads(row["payload_json"] or "{}")
        except json.JSONDecodeError:
            data["payload"] = {}
        return data

    def list_jobs(self, user_id: str, *, kind: str | None = None, limit: int = 50) -> list[dict]:
        sql = "SELECT * FROM jobs WHERE user_id=?"
        args: list[Any] = [user_id]
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        args.append(max(1, min(100, int(limit))))
        with self._connect() as conn:
            rows = conn.execute(sql, args).fetchall()
        return [self._row_public(r) for r in rows]


@lru_cache
def get_job_store() -> JobStore:
    return JobStore(get_settings().store_dir)


_executor: ThreadPoolExecutor | None = None
_executor_lock = threading.Lock()


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    with _executor_lock:
        if _executor is None:
            s = get_settings()
            workers = max(1, min(4, int(getattr(s, "job_max_workers", 2) or 2)))
            _executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="llm-job")
        return _executor


def snapshot_user(user: dict) -> dict:
    return {
        "id": user.get("id") or "",
        "username": user.get("username") or "",
        "display_name": user.get("display_name") or user.get("username") or "",
        "role": user.get("role") or "user",
        "is_super_admin": bool(user.get("is_super_admin")),
    }


def enqueue_job(*, user: dict, kind: str, title: str, payload: dict, initial_message: str = "") -> dict:
    """创建并提交后台任务；立即返回 queued 状态任务（不等待处理）。"""
    if kind not in KIND_LABELS:
        raise ValueError(f"不支持的任务类型：{kind}")
    snap = snapshot_user(user)
    full_payload = dict(payload or {})
    full_payload["_user"] = snap
    store = get_job_store()
    job = store.create(
        user_id=snap["id"], username=snap["username"], kind=kind, title=title or KIND_LABELS.get(kind, kind),
        payload=full_payload,
        message=initial_message or "已进入后台队列，等待处理…",
    )
    _get_executor().submit(_run_job, job["id"])
    return job


def _run_job(job_id: str) -> None:
    from app.usage_store import usage_user_scope

    store = get_job_store()
    full = store.get_full(job_id)
    if not full:
        return
    payload = full.get("payload") or {}
    user = payload.get("_user") or {}
    kind = full["kind"]
    store.update(job_id, status="running", started=True, progress=max(1, int(full.get("progress") or 0)),
                 message="正在处理…")

    def progress(value: int, message: str = "") -> None:
        store.update(job_id, progress=value, message=message or None)

    try:
        from app.job_handlers import HANDLERS
        handler: Callable[..., dict] = HANDLERS[kind]
        with usage_user_scope(user.get("id") or "", user.get("username") or ""):
            result = handler(payload, user, progress)
        if not isinstance(result, dict):
            result = {"result": result}
        store.update(job_id, status="succeeded", progress=100, message="处理完成", result=result,
                     set_result=True, finished=True, error="")
    except Exception as e:
        # 优先取 FastAPI HTTPException 的业务 detail，便于前端展示清晰失败原因
        detail = getattr(e, "detail", None)
        err = str(detail) if detail else f"{type(e).__name__}: {e}"
        store.update(job_id, status="failed", message="处理失败", error=err[:800], finished=True)


def shutdown_jobs(wait: bool = False) -> None:
    """测试/进程退出时可选关闭线程池。"""
    global _executor
    with _executor_lock:
        ex, _executor = _executor, None
    if ex is not None:
        ex.shutdown(wait=wait, cancel_futures=False)
