# -*- coding: utf-8 -*-
"""多聊天会话持久化专项测试（新建/列表/详情/追加消息/来源保存/用户隔离/删除）。"""
import os
import shutil
import sys
import uuid
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_tmp = Path(__file__).resolve().parent / "_test_tmp" / ("chat_" + uuid.uuid4().hex[:8])
os.environ["DATA_DIR"] = str(_tmp)
os.environ["STORE_DIR"] = str(_tmp / "store")
os.environ["LLM_MOCK"] = "true"
os.environ["EMBEDDING_MOCK"] = "true"
os.environ["AUTH_REQUIRED"] = "true"

from fastapi.testclient import TestClient

from app.main import app

c = TestClient(app)


def login(username, password):
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def H(token):
    return {"Authorization": f"Bearer {token}"}


try:
    assert c.get("/api/chats").status_code == 401
    admin_t = login("admin", "admin123456")
    r = c.post("/api/auth/users", headers=H(admin_t), json={"username": "alice", "password": "alice123", "display_name": "Alice"})
    assert r.status_code == 200, r.text
    r = c.post("/api/auth/users", headers=H(admin_t), json={"username": "bob", "password": "bob12345", "display_name": "Bob"})
    assert r.status_code == 200, r.text
    alice_t = login("alice", "alice123")
    bob_t = login("bob", "bob12345")

    # 初始为空；未登录不可访问
    assert c.get("/api/chats", headers=H(alice_t)).json()["chats"] == []
    assert c.get("/api/chats", headers=H(bob_t)).json()["chats"] == []

    # 新建会话（空标题 → 发送首条消息后自动取标题）
    r = c.post("/api/chats", headers=H(alice_t), json={})
    assert r.status_code == 200, r.text
    chat1 = r.json()["chat"]
    assert chat1["title"] == "新对话" and chat1["messages"] == [] and chat1["message_count"] == 0
    cid1 = chat1["id"]

    # 追加用户消息 → 标题自动生成
    r = c.post(f"/api/chats/{cid1}/messages", headers=H(alice_t), json={"role": "user", "content": "请解释 TCP 三次握手，详细一点。"})
    assert r.status_code == 200, r.text
    chat1 = r.json()["chat"]
    assert chat1["title"].startswith("请解释 TCP 三次握手") and chat1["message_count"] == 1
    assert chat1["messages"][0]["role"] == "user" and chat1["messages"][0]["content"].startswith("请解释 TCP")
    assert chat1["messages"][0]["sources"] == []

    # 追加助手消息 + 引用来源
    sources = [{"source": "计算机网络.pdf", "chunk": 3, "score": 0.932}, {"source": "复习笔记.md", "chunk": 1, "score": 0.87}]
    r = c.post(f"/api/chats/{cid1}/messages", headers=H(alice_t), json={"role": "assistant", "content": "TCP 通过三次握手建立连接……", "sources": sources})
    assert r.status_code == 200, r.text
    chat1 = r.json()["chat"]
    assert chat1["message_count"] == 2 and chat1["messages"][1]["role"] == "assistant"
    assert chat1["messages"][1]["sources"][0]["source"] == "计算机网络.pdf" and chat1["messages"][1]["sources"][0]["chunk"] == 3
    assert chat1["preview"].startswith("TCP 通过三次握手")

    # 第二个不同聊天（带自定义标题）
    r = c.post("/api/chats", headers=H(alice_t), json={"title": "数据库复习"})
    assert r.status_code == 200, r.text
    cid2 = r.json()["chat"]["id"]
    r = c.post(f"/api/chats/{cid2}/messages", headers=H(alice_t), json={"role": "user", "content": "事务的 ACID 是什么？"})
    assert r.status_code == 200 and r.json()["chat"]["title"] == "数据库复习"
    c.post(f"/api/chats/{cid2}/messages", headers=H(alice_t), json={"role": "assistant", "content": "原子性、一致性、隔离性、持久性。"})

    # 列表包含两个聊天，最新的在前，且只返回摘要不返回完整消息
    listed = c.get("/api/chats", headers=H(alice_t)).json()["chats"]
    assert len(listed) == 2 and {x["id"] for x in listed} == {cid1, cid2}
    assert listed[0]["id"] == cid2 and listed[1]["id"] == cid1
    assert listed[0]["message_count"] == 2 and "messages" not in listed[0]
    assert "原子性" in listed[0]["preview"] and listed[0]["title"] == "数据库复习"

    # 分别读取两个聊天，消息互不混淆
    g1 = c.get(f"/api/chats/{cid1}", headers=H(alice_t)).json()["chat"]
    g2 = c.get(f"/api/chats/{cid2}", headers=H(alice_t)).json()["chat"]
    assert len(g1["messages"]) == 2 and len(g2["messages"]) == 2
    assert g1["messages"][0]["content"].startswith("请解释 TCP") and g2["messages"][0]["content"].startswith("事务")
    assert g1["title"].startswith("请解释 TCP") and g2["title"] == "数据库复习"

    # 用户隔离：Bob 看不到/打不开/不能往/不能删 Alice 的聊天
    assert c.get("/api/chats", headers=H(bob_t)).json()["chats"] == []
    assert c.get(f"/api/chats/{cid1}", headers=H(bob_t)).status_code == 404
    assert c.post(f"/api/chats/{cid1}/messages", headers=H(bob_t), json={"role": "user", "content": "偷看"}).status_code == 404
    assert c.delete(f"/api/chats/{cid1}", headers=H(bob_t)).status_code == 404
    assert len(c.get(f"/api/chats/{cid1}", headers=H(alice_t)).json()["chat"]["messages"]) == 2

    # 校验：空内容/非法角色 → 400；不存在会话 → 404
    assert c.post(f"/api/chats/{cid1}/messages", headers=H(alice_t), json={"role": "user", "content": "   "}).status_code == 400
    assert c.post(f"/api/chats/{cid1}/messages", headers=H(alice_t), json={"role": "system", "content": "非法"}).status_code == 400
    assert c.get("/api/chats/chat_no_such", headers=H(alice_t)).status_code == 404

    # 删除其中一个，只影响该聊天
    r = c.delete(f"/api/chats/{cid1}", headers=H(alice_t))
    assert r.status_code == 200 and r.json()["ok"] is True
    assert c.get(f"/api/chats/{cid1}", headers=H(alice_t)).status_code == 404
    listed = c.get("/api/chats", headers=H(alice_t)).json()["chats"]
    assert len(listed) == 1 and listed[0]["id"] == cid2
    assert len(c.get(f"/api/chats/{cid2}", headers=H(alice_t)).json()["chat"]["messages"]) == 2
    assert c.delete(f"/api/chats/{cid1}", headers=H(alice_t)).status_code == 404

    # 管理员自己的聊天列表与 Alice 隔离
    assert c.get("/api/chats", headers=H(admin_t)).json()["chats"] == []

    print("ALL CHAT STORAGE TESTS PASSED")
finally:
    shutil.rmtree(_tmp, ignore_errors=True)
