"""AI 回答缓存：相似提问复用成功回答，命中时不调用外部模型。

匹配范围（必须全部一致）：
- 模型名 + 缓存版本
- 规范化后的提问（大小写/全半角/标点/礼貌词/常见同义表达）
- 检索到的参考资料指纹（同一问题在同一知识库内 → 相同；资料变化 → 失效）
- 对话历史指纹（无历史时为 ""，可跨用户共享；有历史时仅相同上下文的提问命中，避免串答案）

存储：SQLite 持久化（默认即可用），Redis 可用时作为 L2 精确 key 加速；Redis 不可用自动走 SQLite。
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from app.config import get_settings
from app.llm import _clean_history
from app.redis_cache import cache_namespace, get_redis_cache

CACHE_VERSION = "v1"


def _hash16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


_COURTESY_PREFIXES = [
    "请解释一下", "请介绍一下", "请告诉我", "请帮我一下", "请帮我", "请帮忙", "请问", "请解释", "请介绍",
    "请说明", "请讲一下", "请讲讲", "请讲", "请告诉我", "请告诉", "请给出", "请列举", "请计算", "请回答",
    "请看看", "请分析", "请比较", "麻烦你", "麻烦", "帮我", "帮忙", "能不能", "能否", "可不可以", "可以",
    "我想问", "想问", "请教一下", "请教", "解释一下", "给我讲讲", "讲一下", "告诉我", "介绍一下",
]
_COURTESY_SUFFIXES = ["谢谢你", "谢谢", "感谢你", "感谢", "多谢", "thank you", "thanks", "please"]
_SYNONYMS = {
    "如何": "怎么",
    "怎样": "怎么",
    "为何": "为什么",
    "啥": "什么",
}
_TRIM_PUNCT = r"[\s,，。.!！?？;；:：、\"'“”‘’()（）\[\]【】{}《》…]+"


def normalize_question(text: str) -> str:
    """规范化提问用于相似匹配；保留数学/运算符号，避免不同算式被误判为同一问题。"""
    raw = unicodedata.normalize("NFKC", str(text or "")).lower()
    raw = re.sub(_TRIM_PUNCT, " ", raw)
    s = re.sub(r"\s+", " ", raw).strip()
    changed = True
    while changed:
        changed = False
        for prefix in _COURTESY_PREFIXES:  # 已按大致长度排序，先匹配长词
            if s.startswith(prefix):
                s = s[len(prefix):].strip()
                changed = True
                break
    changed = True
    while changed:
        changed = False
        for suffix in _COURTESY_SUFFIXES:
            if s.endswith(suffix):
                s = s[: -len(suffix)].strip()
                changed = True
                break
    for src, dst in _SYNONYMS.items():
        s = s.replace(src, dst)
    # 常见中文疑问句式归一：什么是 X / X 是什么意思 / 什么叫 X → X 是什么
    s = re.sub(r"^什么是\s*(.+)$", r"\1是什么", s)
    s = re.sub(r"^什么叫\s*(.+)$", r"\1是什么", s)
    s = re.sub(r"^(.+?)\s*是什么意思$", r"\1是什么", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s or raw.strip()


def similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def context_fingerprint(contexts: list[str] | None) -> str:
    cleaned = [str(c) for c in (contexts or []) if str(c).strip()]
    if not cleaned:
        return ""
    return _hash16(json.dumps(cleaned, ensure_ascii=False))


def history_fingerprint(history: list[dict] | None, question: str) -> str:
    """只把实际会提供给模型的 user/assistant 历史纳入指纹；无历史返回空串（可跨用户共享）。"""
    turns = _clean_history(history, question)
    if not turns:
        return ""
    return _hash16(json.dumps(turns, ensure_ascii=False, sort_keys=True))


def _redis_key(normalized: str, model: str, context_hash: str, history_hash: str) -> str:
    raw = f"{CACHE_VERSION}|{model}|{normalized}|{context_hash}|{history_hash}"
    return f"{cache_namespace()}:qa:v1:{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:24]}"


class QACacheStore:
    def __init__(self, store_dir: Path, filename: str = "qa_cache.sqlite3") -> None:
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
                "CREATE TABLE IF NOT EXISTS qa_cache ("
                "id TEXT PRIMARY KEY,"
                "cache_version TEXT NOT NULL,"
                "normalized_question TEXT NOT NULL,"
                "original_question TEXT NOT NULL DEFAULT '',"
                "model TEXT NOT NULL DEFAULT '',"
                "context_hash TEXT NOT NULL DEFAULT '',"
                "history_hash TEXT NOT NULL DEFAULT '',"
                "answer TEXT NOT NULL,"
                "sources_json TEXT NOT NULL DEFAULT '[]',"
                "created_at TEXT NOT NULL,"
                "created_ts REAL NOT NULL,"
                "last_used_at TEXT NOT NULL,"
                "last_used_ts REAL NOT NULL,"
                "hit_count INTEGER NOT NULL DEFAULT 0"
                ")"
            )
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_qa_cache_scope ON qa_cache("
                "cache_version, normalized_question, model, context_hash, history_hash)"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_qa_cache_lookup ON qa_cache(model, context_hash, history_hash, last_used_ts)")

    @staticmethod
    def _row_entry(row: sqlite3.Row | dict, matched: str = "sqlite", score: float = 1.0) -> dict:
        d = dict(row)
        try:
            sources = json.loads(d.get("sources_json") or "[]")
        except json.JSONDecodeError:
            sources = []
        return {
            "id": d.get("id") or "",
            "answer": d.get("answer") or "",
            "sources": sources if isinstance(sources, list) else [],
            "normalized_question": d.get("normalized_question") or "",
            "original_question": d.get("original_question") or "",
            "model": d.get("model") or "",
            "created_at": d.get("created_at") or "",
            "hit_count": int(d.get("hit_count") or 0),
            "matched": matched,
            "similarity": round(float(score), 4),
        }

    def lookup(
        self,
        normalized: str,
        model: str,
        context_hash: str,
        history_hash: str,
        threshold: float = 0.92,
        ttl_days: int = 14,
    ) -> dict | None:
        if not normalized:
            return None
        ttl_seconds = max(1, int(ttl_days)) * 86400
        now = time.time()
        redis = get_redis_cache()
        rkey = _redis_key(normalized, model, context_hash, history_hash)
        cached = redis.get_json(rkey)
        if isinstance(cached, dict) and cached.get("answer"):
            created_ts = float(cached.get("created_ts") or 0)
            if created_ts <= 0 or now - created_ts <= ttl_seconds:
                entry = {
                    "id": cached.get("id") or "",
                    "answer": cached.get("answer") or "",
                    "sources": cached.get("sources") or [],
                    "normalized_question": cached.get("normalized_question") or normalized,
                    "original_question": cached.get("original_question") or "",
                    "model": model,
                    "created_at": cached.get("created_at") or "",
                    "hit_count": int(cached.get("hit_count") or 0),
                    "matched": "redis",
                    "similarity": 1.0,
                }
                return entry
            redis.delete(rkey)

        cutoff = now - ttl_seconds
        row = None
        matched = "exact"
        score = 1.0
        with self._lock, self._connect() as conn:
            exact = conn.execute(
                "SELECT * FROM qa_cache WHERE cache_version=? AND normalized_question=? AND model=? "
                "AND context_hash=? AND history_hash=? AND created_ts>=? LIMIT 1",
                (CACHE_VERSION, normalized, model, context_hash, history_hash, cutoff),
            ).fetchone()
            if exact:
                row = exact
            elif threshold > 0:
                candidates = conn.execute(
                    "SELECT * FROM qa_cache WHERE cache_version=? AND model=? AND context_hash=? AND history_hash=? "
                    "AND created_ts>=? ORDER BY last_used_ts DESC LIMIT 300",
                    (CACHE_VERSION, model, context_hash, history_hash, cutoff),
                ).fetchall()
                best = None
                best_score = 0.0
                for cand in candidates:
                    sc = similarity(normalized, cand["normalized_question"])
                    if sc >= threshold and sc > best_score:
                        best = cand
                        best_score = sc
                if best is not None:
                    row = best
                    matched = "similar"
                    score = best_score
            if not row:
                return None
            rowdict = dict(row)
            conn.execute(
                "UPDATE qa_cache SET hit_count = hit_count + 1, last_used_at = ?, last_used_ts = ? WHERE id = ?",
                (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), now, rowdict["id"]),
            )
            rowdict["hit_count"] = int(rowdict.get("hit_count") or 0) + 1
        entry = self._row_entry(rowdict, matched=matched, score=score)
        # 把匹配结果（包括模糊匹配）以当前规范问句的精确 key 写入 Redis，后续同样提问走内存级 L2
        redis.set_json(
            rkey,
            {
                "id": entry["id"], "answer": entry["answer"], "sources": entry["sources"],
                "normalized_question": entry["normalized_question"], "original_question": entry["original_question"],
                "model": model, "created_at": entry["created_at"], "created_ts": now, "hit_count": entry["hit_count"],
            },
            ttl_seconds,
        )
        return entry

    def save(
        self,
        normalized: str,
        original: str,
        model: str,
        context_hash: str,
        history_hash: str,
        answer: str,
        sources: list[dict] | None,
        ttl_days: int = 14,
    ) -> dict | None:
        if not normalized or not (answer or "").strip() or len(answer) > 200_000:
            return None
        now = time.time()
        iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        eid = "qac_" + hashlib.sha1(f"{CACHE_VERSION}|{normalized}|{model}|{context_hash}|{history_hash}".encode("utf-8")).hexdigest()[:20]
        sources_json = json.dumps(sources or [], ensure_ascii=False)
        ttl_seconds = max(1, int(ttl_days)) * 86400
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO qa_cache (id, cache_version, normalized_question, original_question, model, "
                "context_hash, history_hash, answer, sources_json, created_at, created_ts, last_used_at, last_used_ts, hit_count) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (eid, CACHE_VERSION, normalized, original[:2000], model[:100], context_hash, history_hash,
                 answer, sources_json, iso, now, iso, now, 0),
            )
            # 轻量清理过期条目，防止 SQLite 无限增长
            conn.execute("DELETE FROM qa_cache WHERE created_ts < ?", (now - 365 * 86400,))
        get_redis_cache().set_json(
            _redis_key(normalized, model, context_hash, history_hash),
            {
                "id": eid, "answer": answer, "sources": sources or [], "normalized_question": normalized,
                "original_question": original[:2000], "model": model, "created_at": iso, "created_ts": now, "hit_count": 0,
            },
            ttl_seconds,
        )
        return {"id": eid, "answer": answer, "sources": sources or [], "normalized_question": normalized,
                "original_question": original, "model": model, "created_at": iso, "hit_count": 0}

    def clear(self) -> int:
        """清空 SQLite 回答缓存（测试/运维用；Redis 条目会按 TTL 过期）。"""
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM qa_cache")
            return cur.rowcount or 0


@lru_cache
def get_qa_cache_store() -> QACacheStore:
    return QACacheStore(get_settings().store_dir)
