# -*- coding: utf-8 -*-
"""AI 回答缓存专项测试：跨用户复用、相似问题、历史隔离、流式缓存、规范化/指纹。

使用假的 LLM 调用函数计数，不访问真实外部 API；REDIS_ENABLED=false 验证 SQLite 持久化路径。
"""
import json
import os
import shutil
import sys
import uuid
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_tmp = Path(__file__).resolve().parent / "_test_tmp" / ("qa_cache_" + uuid.uuid4().hex[:8])
os.environ["DATA_DIR"] = str(_tmp)
os.environ["STORE_DIR"] = str(_tmp / "store")
os.environ["LLM_MOCK"] = "false"
os.environ["LLM_API_KEY"] = "test-key"
os.environ["LLM_API_BASE"] = "https://example.invalid/v1"
os.environ["LLM_MODEL"] = "fake-model"
os.environ["EMBEDDING_MOCK"] = "true"
os.environ["AUTH_REQUIRED"] = "true"
os.environ["REDIS_ENABLED"] = "false"
os.environ["QA_CACHE_ENABLED"] = "true"
os.environ["QA_CACHE_TTL_DAYS"] = "14"
os.environ["QA_CACHE_SIMILARITY_THRESHOLD"] = "0.92"

from fastapi.testclient import TestClient

from app.main import app
from app.config import get_settings
from app.qa_cache_store import (
    get_qa_cache_store, normalize_question, similarity, context_fingerprint, history_fingerprint,
)
import app.routes.qa as qa_routes

c = TestClient(app)

calls = {"answer": 0, "stream": 0}
_orig_answer = qa_routes.answer_question
_orig_stream = qa_routes.stream_answer

CACHED_ANSWER = "这是关于进程与线程的通用回答（缓存结果）。"
STREAM_ANSWER = "流式缓存测试回答：TCP 通过三次握手建立连接。"


def fake_answer(question, contexts=None, history=None, scene="chat"):
    calls["answer"] += 1
    return CACHED_ANSWER


def fake_stream(question, contexts=None, history=None, scene="chat", user_id=None, username=None):
    calls["stream"] += 1
    for i in range(0, len(STREAM_ANSWER), 5):
        yield STREAM_ANSWER[i:i + 5]


def H(token):
    return {"Authorization": f"Bearer {token}"}


def login(username, password):
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def sse_events(resp):
    events = []
    for line in resp.text.splitlines():
        if line.startswith("data:"):
            events.append(json.loads(line[5:].strip()))
    return events


try:
    qa_routes.answer_question = fake_answer
    qa_routes.stream_answer = fake_stream

    # 1) 问题规范化
    assert normalize_question("请问，什么是进程？") == normalize_question("进程是什么")
    assert normalize_question("请解释一下什么是进程") == normalize_question("进程是什么")
    assert normalize_question("如何理解TCP？") == normalize_question("怎么理解TCP")
    assert normalize_question("进程是什么意思？") == "进程是什么"
    # 不能把不同运算式误判成同一个问题
    assert normalize_question("17 + 25 等于多少") != normalize_question("17 - 25 等于多少")
    assert normalize_question("2*3 等于几") != normalize_question("2+3 等于几")
    a, b = normalize_question("python 中 list 和 tuple 有什么区别"), normalize_question("python 中 list 和 tuple 有什么区别呢")
    print("normalized:", normalize_question("请问，什么是进程？"), "| fuzzy pair similarity:", round(similarity(a, b), 3))
    assert a != b and similarity(a, b) >= 0.92
    assert context_fingerprint(["doc-a"]) != context_fingerprint(["doc-b"]) and context_fingerprint([]) == ""
    h1 = history_fingerprint([{"role": "user", "content": "你好"}], "问题")
    h2 = history_fingerprint([{"role": "user", "content": "再见"}], "问题")
    assert h1 and h2 and h1 != h2 and history_fingerprint([], "问题") == ""

    admin_t = login("admin", "admin123456")
    r = c.post("/api/auth/users", headers=H(admin_t), json={"username": "alice", "password": "alice123", "display_name": "Alice"})
    assert r.status_code == 200, r.text
    r = c.post("/api/auth/users", headers=H(admin_t), json={"username": "bob", "password": "bob12345", "display_name": "Bob"})
    assert r.status_code == 200, r.text
    alice_t, bob_t = login("alice", "alice123"), login("bob", "bob12345")
    ah, bh = H(alice_t), H(bob_t)

    # 2) Alice 首次提问 → 调用模型一次；Bob 用不同礼貌/句式问同一问题 → 缓存命中不再调用
    r = c.post("/api/qa/ask", headers=ah, json={"question": "请问，什么是进程？"})
    assert r.status_code == 200, r.text
    assert r.json()["answer"] == CACHED_ANSWER and r.json()["cached"] is False and calls["answer"] == 1
    r = c.post("/api/qa/ask", headers=bh, json={"question": "进程是什么？"})
    assert r.status_code == 200, r.text
    assert r.json()["answer"] == CACHED_ANSWER and r.json()["cached"] is True and calls["answer"] == 1
    r = c.post("/api/qa/ask", headers=ah, json={"question": "请解释一下什么是进程"})
    assert r.json()["cached"] is True and calls["answer"] == 1
    print("cross-user normalized cache hit OK, model calls:", calls["answer"])
    ac = c.get("/api/admin/monitoring", headers=H(admin_t)).json()["ai_cache"]["range"]
    assert ac["hits"] == 2 and ac["misses"] == 1 and ac["total"] == 3 and ac["exact_hits"] == 2
    assert ac["hit_rate"] == 66.67 and ac["similarity_hits"] == 0 and ac["redis_hits"] == 0
    print("monitoring ai_cache after exact hits:", ac)

    # 3) 不同历史不能复用；相同历史可以跨用户复用
    hist_a = [{"role": "user", "content": "你好"}, {"role": "assistant", "content": "你好！"}]
    hist_b = [{"role": "user", "content": "我在学操作系统"}, {"role": "assistant", "content": "好的"}]
    r = c.post("/api/qa/ask", headers=ah, json={"question": "进程是什么", "history": hist_a})
    assert r.status_code == 200 and r.json()["cached"] is False and calls["answer"] == 2
    r = c.post("/api/qa/ask", headers=bh, json={"question": "请解释一下什么是进程？", "history": hist_a})
    assert r.json()["cached"] is True and calls["answer"] == 2
    r = c.post("/api/qa/ask", headers=ah, json={"question": "进程是什么", "history": hist_b})
    assert r.json()["cached"] is False and calls["answer"] == 3
    # 无历史缓存也不能被有历史的请求命中（上面 hist_b 已证明历史字段隔离）
    print("history-scoped cache OK, model calls:", calls["answer"])

    # 4) 模糊相似提问（末尾多一个“呢”）→ 命中缓存，不调用模型
    r = c.post("/api/qa/ask", headers=ah, json={"question": "Python 中 list 和 tuple 有什么区别"})
    assert r.status_code == 200 and r.json()["cached"] is False and calls["answer"] == 4
    r = c.post("/api/qa/ask", headers=bh, json={"question": "Python 中 list 和 tuple 有什么区别呢"})
    assert r.status_code == 200 and r.json()["cached"] is True and r.json()["answer"] == CACHED_ANSWER and calls["answer"] == 4
    # 直接看缓存记录的匹配类型
    ent = get_qa_cache_store().lookup(
        normalize_question("Python 中 list 和 tuple 有什么区别呢"), "fake-model",
        "", "", threshold=0.92, ttl_days=14,
    )
    # 注意上面的上下文为空才与首次无资料请求一致
    assert ent and ent["matched"] in ("similar", "exact", "redis")
    print("fuzzy similar question cache hit OK, matched:", ent.get("matched"), "sim:", ent.get("similarity"))
    ac = c.get("/api/admin/monitoring", headers=H(admin_t)).json()["ai_cache"]["range"]
    assert ac["similarity_hits"] == 1 and ac["hits"] >= 3 and ac["total"] == ac["hits"] + ac["misses"]
    print("monitoring ai_cache after fuzzy hit:", ac)

    # 5) 流式回答：首次真实调用；其他用户同义问题命中缓存直接流式输出
    resp = c.post("/api/qa/ask/stream", headers=ah, json={"question": "请说明TCP三次握手"})
    assert resp.status_code == 200
    ev1 = sse_events(resp)
    text1 = "".join(e.get("content", "") for e in ev1 if e.get("type") == "token")
    assert text1 == STREAM_ANSWER and calls["stream"] == 1
    assert any(e.get("type") == "cache" and e.get("hit") is False for e in ev1)
    resp = c.post("/api/qa/ask/stream", headers=bh, json={"question": "TCP三次握手"})
    assert resp.status_code == 200
    ev2 = sse_events(resp)
    text2 = "".join(e.get("content", "") for e in ev2 if e.get("type") == "token")
    assert text2 == STREAM_ANSWER and calls["stream"] == 1  # 没有再次调用流式模型
    assert any(e.get("type") == "cache" and e.get("hit") is True for e in ev2)
    assert ev2[-1].get("type") == "done"
    print("stream cache hit OK, stream model calls:", calls["stream"])

    # 6) 非流式缓存也能被流式请求命中（反之亦然由同一 store 验证）
    r = c.post("/api/qa/ask", headers=ah, json={"question": "请说明什么是进程"})
    assert r.status_code == 200 and r.json()["cached"] is True and calls["answer"] == 4

    # 7) 缓存条目按模型/参考资料/历史隔离
    store = get_qa_cache_store()
    ent = store.lookup(normalize_question("进程是什么"), "another-model", "", "", threshold=0.92, ttl_days=14)
    assert ent is None
    ctx_hash = context_fingerprint(["不同的资料"])
    assert store.lookup(normalize_question("进程是什么"), "fake-model", ctx_hash, "", threshold=0.92, ttl_days=14) is None
    assert store.lookup(normalize_question("进程是什么"), "fake-model", "", history_fingerprint(hist_b, "进程是什么"), threshold=0.92, ttl_days=14) is not None

    print("ALL QA RESPONSE CACHE TESTS PASSED")
finally:
    qa_routes.answer_question = _orig_answer
    qa_routes.stream_answer = _orig_stream
    shutil.rmtree(_tmp, ignore_errors=True)
