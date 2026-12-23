"""平台调用量与成本统计存储：仅记录外部 API 调用元数据，不保存提示词或回答内容。"""
from __future__ import annotations

import contextvars
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import get_settings

SCENES: dict[str, str] = {
    "chat": "AI 对话",
    "llm": "通用补全",
    "exam_generate": "模拟考试组卷",
    "exam_grade": "主观题评阅",
    "explain": "知识点 AI 讲解",
    "graph_extract": "知识图谱抽取",
    "question_ai": "题库 AI 整理",
    "embedding": "向量化",
    "other": "其他",
}
CALL_TYPES: dict[str, str] = {"llm": "大模型", "embedding": "向量化"}

_usage_user_id: contextvars.ContextVar[str] = contextvars.ContextVar("usage_user_id", default="")
_usage_username: contextvars.ContextVar[str] = contextvars.ContextVar("usage_username", default="")


def bind_usage_user(user_id: str, username: str = "") -> None:
    """绑定当前请求的用户（由认证中间件 / current_user 调用）；供用量记录自动归因。"""
    _usage_user_id.set(user_id or "")
    _usage_username.set(username or "")


@contextmanager
def usage_user_scope(user_id: str, username: str = ""):
    """流式生成器等延迟执行场景中显式绑定用户上下文。"""
    prev_id = _usage_user_id.get()
    prev_name = _usage_username.get()
    _usage_user_id.set(user_id or "")
    _usage_username.set(username or "")
    try:
        yield
    finally:
        # 不用 ContextVar Token.reset：生成器可能在线程池的不同 Context 中被恢复
        _usage_user_id.set(prev_id)
        _usage_username.set(prev_name)


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _today() -> date:
    return date.today()


def calculate_cost(call_type: str, prompt_tokens: int, completion_tokens: int) -> float:
    s = get_settings()
    if call_type == "embedding":
        rate = float(getattr(s, "embedding_price_per_million", 0) or 0)
        return round((int(prompt_tokens) + int(completion_tokens)) * rate / 1_000_000, 8)
    return round(
        int(prompt_tokens) * float(getattr(s, "llm_input_price_per_million", 0) or 0) / 1_000_000
        + int(completion_tokens) * float(getattr(s, "llm_output_price_per_million", 0) or 0) / 1_000_000,
        8,
    )


class UsageStore:
    def __init__(self, store_dir: Path, filename: str = "usage.sqlite3") -> None:
        store_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = store_dir / filename
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS usage_events ("
                "id TEXT PRIMARY KEY,"
                "ts TEXT NOT NULL,"
                "date TEXT NOT NULL,"
                "user_id TEXT NOT NULL DEFAULT '',"
                "username TEXT NOT NULL DEFAULT '',"
                "scene TEXT NOT NULL DEFAULT 'other',"
                "call_type TEXT NOT NULL DEFAULT 'llm',"
                "model TEXT NOT NULL DEFAULT '',"
                "prompt_tokens INTEGER NOT NULL DEFAULT 0,"
                "completion_tokens INTEGER NOT NULL DEFAULT 0,"
                "total_tokens INTEGER NOT NULL DEFAULT 0,"
                "estimated INTEGER NOT NULL DEFAULT 0,"
                "success INTEGER NOT NULL DEFAULT 1,"
                "duration_ms INTEGER NOT NULL DEFAULT 0,"
                "cost REAL NOT NULL DEFAULT 0,"
                "currency TEXT NOT NULL DEFAULT '¥',"
                "error TEXT NOT NULL DEFAULT ''"
                ")"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_usage_date ON usage_events(date)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_usage_user ON usage_events(user_id, date)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_usage_scene ON usage_events(scene, date)")
            # AI 回答缓存查询统计（按日期累计；仅统计启用缓存时的真实查询）
            conn.execute(
                "CREATE TABLE IF NOT EXISTS ai_cache_stats ("
                "date TEXT PRIMARY KEY,"
                "hits INTEGER NOT NULL DEFAULT 0,"
                "misses INTEGER NOT NULL DEFAULT 0,"
                "exact_hits INTEGER NOT NULL DEFAULT 0,"
                "similarity_hits INTEGER NOT NULL DEFAULT 0,"
                "redis_hits INTEGER NOT NULL DEFAULT 0"
                ")"
            )

    def record_cache_lookup(self, hit: bool, matched: str = "") -> None:
        """记录一次 AI 回答缓存查询：命中或未命中（未启用缓存/模拟回答时不会记录）。"""
        today = _today().isoformat()
        h = 1 if hit else 0
        exact = 1 if (hit and matched == "exact") else 0
        similar = 1 if (hit and matched == "similar") else 0
        redis_hit = 1 if (hit and matched == "redis") else 0
        try:
            with self._lock, self._connect() as conn:
                conn.execute(
                    "INSERT INTO ai_cache_stats (date, hits, misses, exact_hits, similarity_hits, redis_hits) "
                    "VALUES (?,?,?,?,?,?) "
                    "ON CONFLICT(date) DO UPDATE SET "
                    "hits = hits + excluded.hits, misses = misses + excluded.misses, "
                    "exact_hits = exact_hits + excluded.exact_hits, "
                    "similarity_hits = similarity_hits + excluded.similarity_hits, "
                    "redis_hits = redis_hits + excluded.redis_hits",
                    (today, h, 0 if h else 1, exact, similar, redis_hit),
                )
        except Exception:
            pass

    @staticmethod
    def _cache_agg(rows: list[sqlite3.Row | dict]) -> dict:
        hits = sum(int(r["hits"] or 0) for r in rows)
        misses = sum(int(r["misses"] or 0) for r in rows)
        total = hits + misses
        return {
            "hits": hits,
            "misses": misses,
            "total": total,
            "hit_rate": round(hits / total * 100, 2) if total else 0.0,
            "exact_hits": sum(int(r["exact_hits"] or 0) for r in rows),
            "similarity_hits": sum(int(r["similarity_hits"] or 0) for r in rows),
            "redis_hits": sum(int(r["redis_hits"] or 0) for r in rows),
        }

    def record(
        self,
        *,
        call_type: str = "llm",
        scene: str = "other",
        model: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int | None = None,
        estimated: bool = False,
        success: bool = True,
        duration_ms: int = 0,
        error: str = "",
        user_id: str | None = None,
        username: str | None = None,
    ) -> str | None:
        try:
            s = get_settings()
            uid = _usage_user_id.get() if user_id is None else user_id
            uname = _usage_username.get() if username is None else username
            p = max(0, int(prompt_tokens or 0))
            c = max(0, int(completion_tokens or 0))
            t = max(0, int(total_tokens if total_tokens is not None else p + c))
            if not success:
                # 失败请求仍计入调用次数，但不把估算的 token 当成已消耗成本
                p = c = t = 0
                estimated = False
            cost = calculate_cost(call_type if call_type in CALL_TYPES else "llm", p, c) if success else 0.0
            eid = "use_" + uuid.uuid4().hex[:12]
            now = datetime.now()
            with self._lock, self._connect() as conn:
                conn.execute(
                    "INSERT INTO usage_events (id, ts, date, user_id, username, scene, call_type, model, "
                    "prompt_tokens, completion_tokens, total_tokens, estimated, success, duration_ms, cost, currency, error) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        eid, now.strftime("%Y-%m-%d %H:%M:%S"), now.strftime("%Y-%m-%d"),
                        uid or "", (uname or "")[:80], (scene or "other")[:40], (call_type or "llm")[:20],
                        (model or "")[:100], p, c, t, 1 if estimated else 0, 1 if success else 0,
                        max(0, int(duration_ms or 0)), cost, getattr(s, "cost_currency", "¥") or "¥", (error or "")[:300],
                    ),
                )
            return eid
        except Exception:
            # 监控记录失败绝不影响主业务调用
            return None

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> dict:
        d = dict(row)
        d["success"] = bool(d.get("success"))
        d["estimated"] = bool(d.get("estimated"))
        d["scene_label"] = SCENES.get(d.get("scene") or "other", d.get("scene") or "其他")
        d["type_label"] = CALL_TYPES.get(d.get("call_type") or "llm", d.get("call_type") or "")
        return d

    def _agg(self, rows: list[sqlite3.Row] | list[dict]) -> dict:
        calls = len(rows)
        success = sum(1 for r in rows if bool(r["success"]))
        prompt = sum(int(r["prompt_tokens"]) for r in rows)
        completion = sum(int(r["completion_tokens"]) for r in rows)
        tokens = sum(int(r["total_tokens"]) for r in rows)
        cost = sum(float(r["cost"]) for r in rows)
        dur = sum(int(r["duration_ms"]) for r in rows)
        return {
            "calls_total": calls,
            "success_calls": success,
            "failed_calls": calls - success,
            "success_rate": round(success / calls * 100, 2) if calls else 0.0,
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": tokens,
            "cost": round(cost, 8),
            "avg_duration_ms": round(dur / calls) if calls else 0,
            "estimated_events": sum(1 for r in rows if bool(r["estimated"])),
        }

    def summary(self, days: int = 30) -> dict[str, Any]:
        days = max(1, min(365, int(days or 30)))
        today = _today()
        start = today - timedelta(days=days - 1)
        start_s = start.isoformat()
        end_s = today.isoformat()
        with self._connect() as conn:
            all_rows = conn.execute("SELECT * FROM usage_events ORDER BY ts DESC, rowid DESC").fetchall()
            recent_rows = conn.execute("SELECT * FROM usage_events ORDER BY ts DESC, rowid DESC LIMIT 50").fetchall()
            cache_rows = conn.execute("SELECT * FROM ai_cache_stats ORDER BY date").fetchall()
        all_events = [self._row_to_event(r) for r in all_rows]
        range_events = [e for e in all_events if e["date"] >= start_s]

        all_agg = self._agg(all_events)
        range_agg = self._agg(range_events)

        # 所选区间每日趋势（补零到完整日期范围）
        daily_map: dict[str, dict] = {}
        cur = start
        while cur <= today:
            d = cur.isoformat()
            daily_map[d] = {"date": d, "calls": 0, "success_calls": 0, "failed_calls": 0, "total_tokens": 0, "cost": 0.0}
            cur += timedelta(days=1)
        for e in range_events:
            b = daily_map.get(e["date"])
            if not b:
                continue
            b["calls"] += 1
            b["success_calls"] += 1 if e["success"] else 0
            b["failed_calls"] += 0 if e["success"] else 1
            b["total_tokens"] += int(e["total_tokens"])
            b["cost"] = round(b["cost"] + float(e["cost"]), 8)

        # 场景维度
        scenes: dict[str, dict] = {}
        for e in range_events:
            key = e.get("scene") or "other"
            sc = scenes.setdefault(
                key,
                {"scene": key, "scene_label": SCENES.get(key, key), "calls": 0, "success_calls": 0, "failed_calls": 0,
                 "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "cost": 0.0, "duration_sum": 0},
            )
            sc["calls"] += 1
            sc["success_calls"] += 1 if e["success"] else 0
            sc["failed_calls"] += 0 if e["success"] else 1
            sc["prompt_tokens"] += int(e["prompt_tokens"])
            sc["completion_tokens"] += int(e["completion_tokens"])
            sc["total_tokens"] += int(e["total_tokens"])
            sc["cost"] = round(sc["cost"] + float(e["cost"]), 8)
            sc["duration_sum"] += int(e["duration_ms"])
        scene_list = []
        for sc in scenes.values():
            scene_list.append(
                {
                    "scene": sc["scene"], "scene_label": sc["scene_label"], "calls": sc["calls"],
                    "success_calls": sc["success_calls"], "failed_calls": sc["failed_calls"],
                    "success_rate": round(sc["success_calls"] / sc["calls"] * 100, 2) if sc["calls"] else 0.0,
                    "prompt_tokens": sc["prompt_tokens"], "completion_tokens": sc["completion_tokens"],
                    "total_tokens": sc["total_tokens"], "cost": round(sc["cost"], 8),
                    "avg_duration_ms": round(sc["duration_sum"] / sc["calls"]) if sc["calls"] else 0,
                }
            )
        scene_list.sort(key=lambda x: (-x["calls"], -x["total_tokens"], x["scene"]))

        # 类型维度
        types_map: dict[str, dict] = {}
        for e in range_events:
            key = e.get("call_type") or "llm"
            tt = types_map.setdefault(
                key, {"call_type": key, "type_label": CALL_TYPES.get(key, key), "calls": 0, "total_tokens": 0, "cost": 0.0}
            )
            tt["calls"] += 1
            tt["total_tokens"] += int(e["total_tokens"])
            tt["cost"] = round(tt["cost"] + float(e["cost"]), 8)
        type_list = sorted(types_map.values(), key=lambda x: -x["calls"])

        # 用户维度（区间内按调用量排序）
        users_map: dict[str, dict] = {}
        for e in range_events:
            uid = e.get("user_id") or ""
            u = users_map.setdefault(
                uid, {"user_id": uid, "username": e.get("username") or ("系统/未归因" if not uid else "未知用户"),
                      "calls": 0, "total_tokens": 0, "cost": 0.0}
            )
            if e.get("username"):
                u["username"] = e.get("username")
            u["calls"] += 1
            u["total_tokens"] += int(e["total_tokens"])
            u["cost"] = round(u["cost"] + float(e["cost"]), 8)
        user_list = sorted(users_map.values(), key=lambda x: (-x["calls"], -x["total_tokens"], x["username"]))[:20]

        s = get_settings()
        pricing = {
            "llm_input_price_per_million": float(s.llm_input_price_per_million),
            "llm_output_price_per_million": float(s.llm_output_price_per_million),
            "embedding_price_per_million": float(s.embedding_price_per_million),
            "currency": s.cost_currency or "¥",
        }
        pricing["configured"] = any(
            pricing[k] > 0 for k in ("llm_input_price_per_million", "llm_output_price_per_million", "embedding_price_per_million")
        )
        all_agg["users_count"] = len({e.get("user_id") for e in all_events if e.get("user_id")})

        cache_all = [dict(r) for r in cache_rows]
        cache_range = [r for r in cache_all if r["date"] >= start_s]
        cache_by_date = {r["date"]: r for r in cache_range}
        cache_daily = []
        cur = start
        while cur <= today:
            ds = cur.isoformat()
            cr = cache_by_date.get(ds) or {}
            cache_daily.append({
                "date": ds,
                "hits": int(cr.get("hits") or 0),
                "misses": int(cr.get("misses") or 0),
                "hit_rate": round(int(cr.get("hits") or 0) / (int(cr.get("hits") or 0) + int(cr.get("misses") or 0)) * 100, 2)
                if (int(cr.get("hits") or 0) + int(cr.get("misses") or 0)) else 0.0,
            })
            cur += timedelta(days=1)

        return {
            "generated_at": _now_iso(),
            "period": {"days": days, "start_date": start_s, "end_date": end_s},
            "all_time": all_agg,
            "range": range_agg,
            "daily": list(daily_map.values()),
            "scenes": scene_list,
            "types": type_list,
            "users": user_list,
            "recent": [self._row_to_event(r) for r in recent_rows],
            "pricing": pricing,
            "ai_cache": {
                "all_time": self._cache_agg(cache_all),
                "range": self._cache_agg(cache_range),
                "daily": cache_daily,
            },
        }


@lru_cache
def get_usage_store() -> UsageStore:
    return UsageStore(get_settings().store_dir)


def record_usage_event(**kwargs: Any) -> str | None:
    """业务调用层统一入口；自身异常吞掉，确保不影响主业务。"""
    try:
        return get_usage_store().record(**kwargs)
    except Exception:
        return None


def record_ai_cache_lookup(hit: bool, matched: str = "") -> None:
    """记录 AI 回答缓存命中/未命中（仅启用缓存且真实模型可用时由问答路由调用）。"""
    try:
        get_usage_store().record_cache_lookup(hit, matched)
    except Exception:
        pass
