# -*- coding: utf-8 -*-
"""可选 Redis 缓存专项测试（纯标准库模拟 RESP 服务，不依赖本机 Redis 安装）。

覆盖：Redis 不可用回退 / 冷却后热启动 / JSON 缓存 / AI 讲解缓存命中与删除 /
题库列表-详情-统计缓存 / 普通用户脱敏缓存不泄露答案 / 写操作触发器自动失效。
"""
import os
import shutil
import socket
import socketserver
import sqlite3
import sys
import threading
import time
import uuid
from collections import defaultdict
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


class FakeRedisServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr, handler):
        super().__init__(addr, handler)
        self.store: dict[str, str] = {}
        self.expiry: dict[str, float] = {}
        self.get_hits: defaultdict[str, int] = defaultdict(int)
        self.set_calls: list[tuple[str, str]] = []
        self.lock = threading.Lock()


class FakeRedisHandler(socketserver.StreamRequestHandler):
    def handle(self):
        while True:
            line = self.rfile.readline()
            if not line:
                break
            if not line.startswith(b"*"):
                continue
            n = int(line[1:].strip())
            args: list[str] = []
            for _ in range(n):
                ln_line = self.rfile.readline()
                ln = int(ln_line[1:].strip())
                data = self.rfile.read(ln)
                self.rfile.read(2)
                args.append(data.decode("utf-8"))
            if not args:
                continue
            cmd = args[0].upper()
            srv: FakeRedisServer = self.server  # type: ignore[assignment]
            with srv.lock:
                now = time.time()
                if cmd == "PING":
                    self.wfile.write(b"+PONG\r\n")
                elif cmd == "SET":
                    key, value = args[1], args[2]
                    ttl = 300
                    if len(args) >= 5 and args[3].upper() == "EX":
                        ttl = int(args[4])
                    srv.store[key] = value
                    srv.expiry[key] = now + ttl
                    srv.set_calls.append((key, value))
                    self.wfile.write(b"+OK\r\n")
                elif cmd == "GET":
                    key = args[1]
                    srv.get_hits[key] += 1
                    if key in srv.expiry and srv.expiry[key] < now:
                        srv.store.pop(key, None)
                        srv.expiry.pop(key, None)
                    value = srv.store.get(key)
                    if value is None:
                        self.wfile.write(b"$-1\r\n")
                    else:
                        b = value.encode("utf-8")
                        self.wfile.write(b"$" + str(len(b)).encode() + b"\r\n" + b + b"\r\n")
                elif cmd == "DEL":
                    removed = 0
                    for key in args[1:]:
                        if key in srv.store:
                            removed += 1
                        srv.store.pop(key, None)
                        srv.expiry.pop(key, None)
                    self.wfile.write(b":" + str(removed).encode() + b"\r\n")
                else:
                    self.wfile.write(b"-ERR unknown command\r\n")
                self.wfile.flush()


def start_fake_server(port: int = 0):
    srv = FakeRedisServer(("127.0.0.1", port), FakeRedisHandler)
    th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    th.start()
    return srv, srv.server_address[1]


# 先启动一个模拟 Redis 作为测试用 Redis
fake_srv, fake_port = start_fake_server(0)

_tmp = Path(__file__).resolve().parent / "_test_tmp" / ("redis_" + uuid.uuid4().hex[:8])
os.environ["DATA_DIR"] = str(_tmp)
os.environ["STORE_DIR"] = str(_tmp / "store")
os.environ["LLM_MOCK"] = "true"
os.environ["EMBEDDING_MOCK"] = "true"
os.environ["AUTH_REQUIRED"] = "true"
os.environ["REDIS_ENABLED"] = "true"
os.environ["REDIS_URL"] = f"redis://127.0.0.1:{fake_port}/0"
os.environ["REDIS_CONNECT_TIMEOUT_SECONDS"] = "0.35"
os.environ["REDIS_RETRY_COOLDOWN_SECONDS"] = "0.3"
os.environ["REDIS_CACHE_TTL_SECONDS"] = "120"
os.environ["REDIS_EXPLAIN_TTL_SECONDS"] = "600"
os.environ["REDIS_KEY_NAMESPACE"] = "redis-test"

from fastapi.testclient import TestClient

from app.main import app
from app.redis_cache import RedisCache, cache_namespace, get_redis_cache, reset_redis_cache
from app.explain_store import ExplainStore
from app.config import get_settings

c = TestClient(app)


def login(username, password):
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"], r.json()["user"]


def H(token):
    return {"Authorization": f"Bearer {token}"}


try:
    # 1) Redis 不可用 → 全部缓存方法安静回退；冷却后 Redis 启动 → 自动接入（热启动）
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    hot_port = probe.getsockname()[1]
    probe.close()
    hot_cache = RedisCache(url=f"redis://127.0.0.1:{hot_port}/0", timeout=0.25, retry_cooldown_seconds=0.3)
    assert hot_cache.get_json("hot-key") is None
    assert hot_cache.set_json("hot-key", {"a": 1}, 30) is False
    st = hot_cache.status()
    assert st["enabled"] is True and st["available"] is False
    hot_srv, _ = start_fake_server(hot_port)
    try:
        time.sleep(0.35)  # 冷却期后再次探测
        assert hot_cache.set_json("hot-key", {"a": 1}, 30) is True
        assert hot_cache.get_json("hot-key") == {"a": 1}
        assert hot_cache.status()["available"] is True
        assert hot_cache.ping() is True
        assert hot_cache.get_json("missing-key") is None
        assert hot_cache.delete("hot-key") is True
        assert hot_cache.get_json("hot-key") is None
        print("hot-start Redis cache OK")
    finally:
        hot_srv.shutdown(); hot_srv.server_close()
    # 禁用模式：不发网络请求、不报错
    disabled = RedisCache(url="redis://127.0.0.1:1/0", enabled=False)
    assert disabled.get_json("x") is None and disabled.set_json("x", 1, 5) is False
    print("redis disabled fallback OK")

    # 2) 健康检查报告 Redis 可用
    h = c.get("/health").json()
    assert h["redis_cache"]["enabled"] is True and h["redis_cache"]["available"] is True
    print("health redis_cache:", h["redis_cache"])

    # 3) ExplainStore：save 写 Redis；SQL 被直接删后仍可从 Redis 命中；delete 清除 Redis
    es = ExplainStore(_tmp / "explain_cache")
    explanation = {"mode": "llm", "char_count": 10, "generated_at": "2026-12-22 10:00:00", "title": "缓存讲解", "sections": []}
    es.save("node_hot", "sig1", explanation)
    cache = get_redis_cache()
    ns = cache_namespace()
    ek = f"{ns}:explain:v1:node_hot"
    assert any(k.endswith(":explain:v1:node_hot") for k in fake_srv.store)
    got = es.get("node_hot")
    assert got and got["explanation"]["title"] == "缓存讲解" and got["signature"] == "sig1"
    # 绕过 store 删除 SQL（不改 Redis key）：仍应从 Redis 返回缓存，证明 L2 命中
    with sqlite3.connect(str(es.db_path)) as con:
        con.execute("DELETE FROM explanations WHERE node_id = 'node_hot'")
        con.commit()
    cached = es.get("node_hot")
    assert cached and cached["explanation"]["title"] == "缓存讲解"
    es.delete("node_hot")  # 清 Redis key
    assert not any(k == ek for k in fake_srv.store)
    assert es.get("node_hot") is None
    assert get_settings().redis_explain_ttl_seconds == 600
    exp = next((e for k, e in fake_srv.expiry.items() if k == ek), 0)
    assert exp == 0 or exp >= time.time() - 1  # 已删除
    print("explain Redis cache OK")

    # 4) 题库 API：缓存命中；普通用户缓存脱敏；写操作触发器自动失效
    admin_t, _ = login("admin", "admin123456")
    r = c.post("/api/auth/users", headers=H(admin_t), json={"username": "alice", "password": "alice123", "display_name": "Alice"})
    assert r.status_code == 200, r.text
    alice_t, _ = login("alice", "alice123")
    ah, uh = H(admin_t), H(alice_t)

    r = c.get("/api/question-bank/stats", headers=ah)
    assert r.status_code == 200 and r.json()["stats"]["total_questions"] == 0
    assert any(":qb:v1:" in k and k.endswith(":stats") for k in fake_srv.store)
    before_keys = set(fake_srv.store)

    payload = {
        "part_code": "ds", "chapter_key": "1", "chapter_title": "缓存测试章", "stem": "缓存测试题目一",
        "options": ["选项甲", "选项乙", "选项丙", "选项丁"], "answer": "B", "explanation": "秘密解析内容-不应出现在普通用户缓存",
    }
    r = c.post("/api/question-bank/questions", headers=ah, json=payload)
    assert r.status_code == 200, r.text
    qid = r.json()["question"]["id"]
    # 写操作后版本变化：之前的 stats 缓存 key 不再命中，重新查询得到 1 题
    r = c.get("/api/question-bank/stats", headers=ah)
    assert r.status_code == 200 and r.json()["stats"]["total_questions"] == 1
    new_keys = set(fake_srv.store) - before_keys
    assert any(":qb:v1:" in k and k.endswith(":stats") for k in new_keys)

    # 管理员列表：第一次回源并写入缓存；第二次命中 Redis
    r1 = c.get("/api/question-bank/questions", params={"search": "缓存测试"}, headers=ah)
    assert r1.status_code == 200 and r1.json()["total"] == 1
    admin_list_keys = [k for k in fake_srv.store if ":qb:v1:" in k and ":list:admin:" in k]
    assert admin_list_keys, "admin list cache key missing"
    ak = admin_list_keys[-1]
    hits0 = fake_srv.get_hits[ak]
    r2 = c.get("/api/question-bank/questions", params={"search": "缓存测试"}, headers=ah)
    assert r2.status_code == 200 and r2.json()["total"] == 1
    assert fake_srv.get_hits[ak] > hits0, "second list request did not hit Redis"
    assert r2.json()["items"][0]["answer"] == "B" and r2.json()["items"][0]["answer_hidden"] is False
    print("admin list Redis hit OK, hits:", fake_srv.get_hits[ak])

    # 普通用户列表：缓存结果必须已脱敏（无答案/解析/解析图片），不能泄露秘密解析
    ru1 = c.get("/api/question-bank/questions", params={"search": "缓存测试"}, headers=uh)
    assert ru1.status_code == 200 and ru1.json()["total"] == 1
    item = ru1.json()["items"][0]
    assert item["answer"] is None and item["explanation"] == "" and item["answer_hidden"] is True
    user_list_keys = [k for k in fake_srv.store if ":qb:v1:" in k and ":list:user:" in k]
    assert user_list_keys
    uv = fake_srv.store[user_list_keys[-1]]
    assert "秘密解析内容" not in uv and '"answer": "B"' not in uv and '"answer": null' in uv
    h0 = fake_srv.get_hits[user_list_keys[-1]]
    ru2 = c.get("/api/question-bank/questions", params={"search": "缓存测试"}, headers=uh)
    assert ru2.status_code == 200 and fake_srv.get_hits[user_list_keys[-1]] > h0
    print("user list cached/redacted OK")

    # 详情缓存：第一次写入，第二次命中
    d1 = c.get(f"/api/question-bank/questions/{qid}", headers=uh)
    assert d1.status_code == 200 and d1.json()["question"]["answer"] == "B"
    detail_keys = [k for k in fake_srv.store if ":qb:v1:" in k and k.endswith(f":detail:{qid}")]
    assert detail_keys
    dk = detail_keys[-1]
    dh0 = fake_srv.get_hits[dk]
    d2 = c.get(f"/api/question-bank/questions/{qid}", headers=uh)
    assert d2.status_code == 200 and fake_srv.get_hits[dk] > dh0
    print("detail Redis hit OK")

    # 管理员编辑题目 → 触发器版本自增 → 列表/详情不会命中旧缓存
    r = c.put(f"/api/question-bank/questions/{qid}", headers=ah, json={
        "stem": "缓存测试题目一（已编辑）", "options": payload["options"], "answer": "C", "explanation": "更新后的解析内容",
    })
    assert r.status_code == 200, r.text
    after_list = c.get("/api/question-bank/questions", params={"search": "缓存测试"}, headers=ah).json()
    assert after_list["items"][0]["answer"] == "C" and "已编辑" in after_list["items"][0]["stem"]
    after_detail = c.get(f"/api/question-bank/questions/{qid}", headers=uh).json()["question"]
    assert after_detail["answer"] == "C" and after_detail["explanation"] == "更新后的解析内容"
    new_detail_keys = [k for k in fake_srv.store if ":qb:v1:" in k and k.endswith(f":detail:{qid}") and k != dk]
    assert new_detail_keys, "version did not change after editing question"
    print("question cache invalidation via DB trigger OK")

    # 5) Redis 宕机 → 题库接口仍正常回退 SQLite（脱敏不变），健康检查报告不可用
    fake_srv.shutdown(); fake_srv.server_close()
    time.sleep(0.35)  # 让连接失败冷却，避免首次请求等待过长
    fallback_list = c.get("/api/question-bank/questions", params={"search": "缓存测试"}, headers=uh)
    assert fallback_list.status_code == 200 and fallback_list.json()["items"][0]["answer"] is None
    fallback_stats = c.get("/api/question-bank/stats", headers=ah)
    assert fallback_stats.status_code == 200 and fallback_stats.json()["stats"]["total_questions"] == 1
    health_down = c.get("/health").json()
    assert health_down["status"] == "ok" and health_down["redis_cache"]["available"] is False
    print("Redis down → SQLite fallback OK")

    print("ALL REDIS CACHE TESTS PASSED")
finally:
    try:
        fake_srv.shutdown(); fake_srv.server_close()
    except Exception:
        pass
    shutil.rmtree(_tmp, ignore_errors=True)
