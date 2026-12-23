# -*- coding: utf-8 -*-
"""平台监控与成本统计专项测试：超级管理员权限、调用量、token、成本、聚合、真实调用层记录。"""
import json
import os
import shutil
import sys
import sqlite3
import uuid
from datetime import date, timedelta
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_tmp = Path(__file__).resolve().parent / "_test_tmp" / ("monitor_" + uuid.uuid4().hex[:8])
os.environ["DATA_DIR"] = str(_tmp)
os.environ["STORE_DIR"] = str(_tmp / "store")
os.environ["LLM_MOCK"] = "true"
os.environ["EMBEDDING_MOCK"] = "true"
os.environ["AUTH_REQUIRED"] = "true"
os.environ["LLM_INPUT_PRICE_PER_MILLION"] = "2"
os.environ["LLM_OUTPUT_PRICE_PER_MILLION"] = "8"
os.environ["EMBEDDING_PRICE_PER_MILLION"] = "0.5"
os.environ["COST_CURRENCY"] = "¥"

from fastapi.testclient import TestClient

from app.main import app
from app.config import Settings
from app.usage_store import get_usage_store, record_usage_event, usage_user_scope
import app.llm as llm_mod
import app.embedding as embedding_mod

c = TestClient(app)


def login(username, password):
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"], r.json()["user"]


def H(token):
    return {"Authorization": f"Bearer {token}"}


def db_rows():
    con = sqlite3.connect(str(get_usage_store().db_path))
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute("SELECT * FROM usage_events ORDER BY rowid").fetchall()]
    con.close()
    return rows


class FakeResp:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.payload


class FakeStream:
    def __init__(self, lines):
        self.lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def raise_for_status(self):
        return None

    def iter_lines(self):
        return iter(self.lines)


try:
    # 1) 未登录 401；普通管理员与普通用户 403；仅超级管理员可访问
    assert c.get("/api/admin/monitoring").status_code == 401
    admin_t, admin = login("admin", "admin123456")
    assert admin["is_super_admin"] is True
    assert c.get("/api/admin/monitoring").status_code == 200
    r = c.post("/api/auth/users", headers=H(admin_t), json={"username": "manager", "password": "manager123", "role": "admin"})
    assert r.status_code == 200, r.text
    r = c.post("/api/auth/users", headers=H(admin_t), json={"username": "alice", "password": "alice123", "role": "user"})
    assert r.status_code == 200, r.text
    manager_t, _ = login("manager", "manager123")
    alice_t, _ = login("alice", "alice123")
    for tok in (manager_t, alice_t):
        rr = c.get("/api/admin/monitoring", headers=H(tok))
        assert rr.status_code == 403 and "超级管理员" in rr.json()["detail"]
    # 参数越界校验
    assert c.get("/api/admin/monitoring", params={"days": 0}, headers=H(admin_t)).status_code == 422
    assert c.get("/api/admin/monitoring", params={"days": 366}, headers=H(admin_t)).status_code == 422

    # 2) 空数据时结构完整、全部为 0
    empty = c.get("/api/admin/monitoring", headers=H(admin_t)).json()
    assert empty["all_time"]["calls_total"] == 0 and empty["range"]["calls_total"] == 0
    assert len(empty["daily"]) == 30 and empty["scenes"] == [] and empty["recent"] == []
    assert empty["pricing"]["configured"] is True and empty["pricing"]["currency"] == "¥"

    # 3) 直接写入事件，验证成本与聚合
    today = date.today()
    yest = today - timedelta(days=1)
    with usage_user_scope("u_alice", "alice"):
        record_usage_event(call_type="llm", scene="chat", model="m1", prompt_tokens=1000, completion_tokens=500, total_tokens=1500, estimated=False, success=True, duration_ms=200)
        record_usage_event(call_type="llm", scene="exam_generate", model="m1", prompt_tokens=0, completion_tokens=0, total_tokens=0, estimated=False, success=False, duration_ms=5000, error="timeout")
        record_usage_event(call_type="llm", scene="explain", model="m1", prompt_tokens=300, completion_tokens=200, total_tokens=500, estimated=True, success=True, duration_ms=100)
    with usage_user_scope("u_manager", "manager"):
        record_usage_event(call_type="llm", scene="chat", model="m1", prompt_tokens=1000, completion_tokens=1000, total_tokens=2000, success=True, duration_ms=100)
    with usage_user_scope("u_admin", "admin"):
        record_usage_event(call_type="embedding", scene="embedding", model="emb1", prompt_tokens=2_000_000, completion_tokens=0, total_tokens=2_000_000, success=True, duration_ms=50)
    # 昨天的数据用于区间过滤
    with sqlite3.connect(str(get_usage_store().db_path)) as con:
        con.execute(
            "INSERT INTO usage_events (id,ts,date,user_id,username,scene,call_type,model,prompt_tokens,completion_tokens,total_tokens,estimated,success,duration_ms,cost,currency,error) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("use_old", yest.isoformat() + " 09:00:00", yest.isoformat(), "u_alice", "alice", "chat", "llm", "m1",
             100, 100, 200, 0, 1, 20, 0.001, "¥", ""),
        )
    # AI 回答缓存命中统计：今天 4 命中 + 1 未命中；昨天 1 命中 + 1 未命中
    usage_store = get_usage_store()
    usage_store.record_cache_lookup(True, "exact")
    usage_store.record_cache_lookup(True, "exact")
    usage_store.record_cache_lookup(True, "similar")
    usage_store.record_cache_lookup(True, "redis")
    usage_store.record_cache_lookup(False, "")
    with sqlite3.connect(str(usage_store.db_path)) as con:
        con.execute(
            "INSERT INTO ai_cache_stats (date, hits, misses, exact_hits, similarity_hits, redis_hits) VALUES (?,?,?,?,?,?)",
            (yest.isoformat(), 1, 1, 1, 0, 0),
        )

    # 成本：chat 1000*2/1M + 500*8/1M = 0.006；explain 300*2/1M + 200*8/1M = 0.0022；manager chat=0.01；embedding 2M*0.5/1M=1.0
    rows = db_rows()
    assert len(rows) == 6, rows
    costs = {r["id"]: r["cost"] for r in rows}
    assert round(sum(r["cost"] for r in rows if r["user_id"] == "u_alice" and r["date"] == today.isoformat()), 8) == 0.0082
    assert round(sum(r["cost"] for r in rows), 8) == 1.0192
    print("recorded rows:", len(rows), "total cost:", round(sum(r["cost"] for r in rows), 8))

    data = c.get("/api/admin/monitoring", params={"days": 30}, headers=H(admin_t)).json()
    at = data["all_time"]
    assert at["calls_total"] == 6 and at["failed_calls"] == 1 and at["success_calls"] == 5
    assert at["prompt_tokens"] == 2_002_400 and at["completion_tokens"] == 1_800 and at["total_tokens"] == 2_004_200
    assert round(at["cost"], 4) == 1.0192 and at["users_count"] == 3 and at["estimated_events"] == 1
    print("all_time:", {k: at[k] for k in ("calls_total", "success_calls", "failed_calls", "total_tokens", "cost", "users_count")})
    ac_all = data["ai_cache"]["all_time"]
    ac_range = data["ai_cache"]["range"]
    assert ac_range["hits"] == 5 and ac_range["misses"] == 2 and ac_range["total"] == 7
    assert ac_range["hit_rate"] == 71.43 and ac_range["exact_hits"] == 3
    assert ac_range["similarity_hits"] == 1 and ac_range["redis_hits"] == 1
    assert ac_all == ac_range
    assert len(data["ai_cache"]["daily"]) == 30
    cache_days = {d["date"]: d for d in data["ai_cache"]["daily"]}
    assert cache_days[today.isoformat()]["hits"] == 4 and cache_days[today.isoformat()]["misses"] == 1
    assert cache_days[today.isoformat()]["hit_rate"] == 80.0
    print("ai_cache all/range:", ac_all)

    days = {d["date"]: d for d in data["daily"]}
    assert days[today.isoformat()]["calls"] == 5 and days[today.isoformat()]["failed_calls"] == 1
    assert days[today.isoformat()]["total_tokens"] == 2_004_000 and round(days[today.isoformat()]["cost"], 4) == 1.0182
    assert days[yest.isoformat()]["calls"] == 1 and days[yest.isoformat()]["total_tokens"] == 200
    assert data["range"]["calls_total"] == 6
    scenes = {s["scene"]: s for s in data["scenes"]}
    assert scenes["chat"]["calls"] == 3 and scenes["chat"]["failed_calls"] == 0 and scenes["chat"]["total_tokens"] == 3700
    assert round(scenes["chat"]["cost"], 4) == 0.017
    assert scenes["embedding"]["total_tokens"] == 2_000_000 and scenes["embedding"]["cost"] == 1.0
    assert scenes["exam_generate"]["failed_calls"] == 1 and scenes["exam_generate"]["total_tokens"] == 0 and scenes["exam_generate"]["cost"] == 0.0
    users = {u["username"]: u for u in data["users"]}
    assert users["alice"]["calls"] == 4 and users["manager"]["calls"] == 1 and users["admin"]["calls"] == 1
    assert len(data["recent"]) == 6 and data["recent"][0]["scene"] in ("embedding", "chat", "explain")
    assert "prompt" not in data["recent"][0] and "content" not in data["recent"][0]
    # 近 1 天只包含今天，近 7 天包含昨天
    d1 = c.get("/api/admin/monitoring", params={"days": 1}, headers=H(admin_t)).json()
    assert d1["range"]["calls_total"] == 5 and len(d1["daily"]) == 1
    assert d1["ai_cache"]["range"]["hits"] == 4 and d1["ai_cache"]["range"]["misses"] == 1 and d1["ai_cache"]["range"]["hit_rate"] == 80.0
    assert d1["ai_cache"]["range"]["exact_hits"] == 2 and d1["ai_cache"]["range"]["similarity_hits"] == 1 and d1["ai_cache"]["range"]["redis_hits"] == 1
    assert d1["ai_cache"]["all_time"]["total"] == 7  # 全部历史不随区间过滤
    d7 = c.get("/api/admin/monitoring", params={"days": 7}, headers=H(admin_t)).json()
    assert d7["range"]["calls_total"] == 6 and len(d7["daily"]) == 7
    assert d7["ai_cache"]["range"]["total"] == 7
    print("aggregations OK")

    # 4) 真实调用层记录：非流式 chat_complete（usage 来自响应）
    before = len(db_rows())
    original_post = llm_mod.httpx.post
    llm_mod.httpx.post = lambda *a, **k: FakeResp({"choices": [{"message": {"content": "mock-answer"}}], "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150}})
    try:
        s = Settings(llm_mock=False, llm_api_key="test-key", llm_api_base="https://example.test/v1", llm_model="fake-model")
        with usage_user_scope("u_admin", "admin"):
            out = llm_mod.chat_complete([{"role": "user", "content": "hello"}], settings=s, scene="exam_generate")
        assert out == "mock-answer"
    finally:
        llm_mod.httpx.post = original_post
    rows = db_rows()
    assert len(rows) == before + 1
    ev = rows[-1]
    assert ev["scene"] == "exam_generate" and ev["call_type"] == "llm" and ev["success"] == 1
    assert ev["prompt_tokens"] == 120 and ev["completion_tokens"] == 30 and ev["total_tokens"] == 150
    assert ev["estimated"] == 0 and ev["username"] == "admin" and ev["model"] == "fake-model"
    assert round(ev["cost"], 8) == round(120 * 2 / 1e6 + 30 * 8 / 1e6, 8)
    print("non-stream instrumentation OK")

    # 5) 真实调用层记录：流式回答读取最终 usage 分片
    before = len(db_rows())
    original_stream = llm_mod.httpx.stream
    lines = [
        "data: " + json.dumps({"choices": [{"delta": {"content": "你好"}}]}),
        "data: " + json.dumps({"choices": [{"delta": {"content": "世界"}}]}),
        "data: " + json.dumps({"choices": [], "usage": {"prompt_tokens": 50, "completion_tokens": 5, "total_tokens": 55}}),
        "data: [DONE]",
    ]
    llm_mod.httpx.stream = lambda *a, **k: FakeStream(lines)
    try:
        s = Settings(llm_mock=False, llm_api_key="test-key", llm_api_base="https://example.test/v1", llm_model="fake-model")
        with usage_user_scope("u_manager", "manager"):
            chunks = list(llm_mod.stream_answer("你好", [], settings=s, scene="chat"))
        assert "".join(chunks) == "你好世界"
    finally:
        llm_mod.httpx.stream = original_stream
    ev = db_rows()[-1]
    assert len(db_rows()) == before + 1
    assert ev["scene"] == "chat" and ev["prompt_tokens"] == 50 and ev["completion_tokens"] == 5 and ev["total_tokens"] == 55
    assert ev["success"] == 1 and ev["estimated"] == 0 and ev["username"] == "manager"
    print("stream instrumentation OK")

    # 6) 调用失败也会记录（不计 token/成本）
    before = len(db_rows())
    def boom(*a, **k):
        raise RuntimeError("network down")
    original_post = llm_mod.httpx.post
    llm_mod.httpx.post = boom
    try:
        try:
            llm_mod.chat_complete([{"role": "user", "content": "hi"}], settings=Settings(llm_mock=False, llm_api_key="k", llm_api_base="https://example.test/v1"), scene="explain")
            raise AssertionError("should have raised")
        except RuntimeError:
            pass
    finally:
        llm_mod.httpx.post = original_post
    ev = db_rows()[-1]
    assert len(db_rows()) == before + 1
    assert ev["success"] == 0 and ev["total_tokens"] == 0 and ev["cost"] == 0 and "network down" in ev["error"]
    print("failed call instrumentation OK")

    # 7) 向量化 API 调用记录（usage 分片）
    before = len(db_rows())
    original_embed_post = embedding_mod.httpx.post
    embedding_mod.httpx.post = lambda *a, **k: FakeResp({"data": [{"index": 0, "embedding": [0.1, 0.2]}], "usage": {"prompt_tokens": 300, "total_tokens": 300}})
    try:
        with usage_user_scope("u_alice", "alice"):
            vec = embedding_mod.api_embed(["hello"], "https://example.test/v1", "k", "embed-model")
        assert vec == [[0.1, 0.2]]
    finally:
        embedding_mod.httpx.post = original_embed_post
    ev = db_rows()[-1]
    assert len(db_rows()) == before + 1
    assert ev["call_type"] == "embedding" and ev["scene"] == "embedding" and ev["prompt_tokens"] == 300
    assert ev["completion_tokens"] == 0 and ev["total_tokens"] == 300 and ev["estimated"] == 0
    assert round(ev["cost"], 8) == round(300 * 0.5 / 1e6, 8)
    print("embedding instrumentation OK")

    # 8) 普通管理员仍无法看到新增数据
    final = c.get("/api/admin/monitoring", headers=H(admin_t)).json()
    assert final["all_time"]["calls_total"] >= 9 and final["all_time"]["total_tokens"] > 2_000_000
    assert c.get("/api/admin/monitoring", headers=H(manager_t)).status_code == 403
    print("ALL MONITORING & COST TESTS PASSED")
finally:
    shutil.rmtree(_tmp, ignore_errors=True)
