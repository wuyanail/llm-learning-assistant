# -*- coding: utf-8 -*-
"""账号登录、角色权限、私有/共享图谱审核、题目提交审核与题库答案隐藏专项测试。

在 backend 目录下运行：  ..\\.venv\\Scripts\\python.exe auth_permission_smoke_test.py
使用独立临时数据目录，不会读写真实账号/图谱/题库。
"""
import os
import shutil
import sys
import uuid
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_tmp = Path(__file__).resolve().parent / "_test_tmp" / ("auth_" + uuid.uuid4().hex[:8])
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
    return r.json()["token"], r.json()["user"]


def H(token):
    return {"Authorization": f"Bearer {token}"}


try:
    # 1) 未登录保护
    assert c.get("/health").status_code == 200
    assert c.get("/api/auth/me").status_code == 200 and c.get("/api/auth/me").json()["authenticated"] is False
    for path in ("/api/graph", "/api/question-bank/questions", "/api/exams", "/api/auth/users"):
        r = c.get(path)
        assert r.status_code == 401, (path, r.status_code, r.text)
    r = c.post("/api/graph/directories", json={"name": "未登录目录"})
    assert r.status_code == 401

    # 2) 初始管理员自动成为唯一超级管理员；普通用户不能访问管理员接口
    admin_token, admin = login("admin", "admin123456")
    assert admin["role"] == "admin" and admin["username"] == "admin"
    assert admin["is_super_admin"] is True and admin["role_label"] == "超级管理员"
    print("admin bootstrapped:", admin["id"], admin["display_name"])
    # TestClient 自动保存登录 Cookie，无 Bearer 也能读取受保护接口
    assert c.get("/api/auth/me").json()["authenticated"] is True
    assert c.get("/api/graph").status_code == 200
    r = c.get("/api/auth/users", headers=H(admin_token))
    assert r.status_code == 200
    initial_users = r.json()["users"]
    assert any(u["username"] == "admin" for u in initial_users)
    assert sum(1 for u in initial_users if u["is_super_admin"]) == 1
    # 错误密码
    assert c.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401

    # 3) 公开注册已关闭：账号统一由管理员创建；仅超级管理员可创建新的管理员账号
    r = c.post("/api/auth/register", json={"username": "publicuser", "password": "public123", "display_name": "公开注册"})
    assert r.status_code == 403 and "管理员" in r.json()["detail"]
    r = c.post("/api/auth/users", headers=H(admin_token), json={"username": "alice", "password": "alice123", "display_name": "Alice", "role": "user"})
    assert r.status_code == 200, r.text
    alice = r.json()["user"]
    alice_token, alice_login = login("alice", "alice123")
    assert alice["role"] == "user" and alice_login["id"] == alice["id"]
    r = c.post("/api/auth/users", headers=H(admin_token), json={"username": "bob", "password": "bob12345", "display_name": "Bob", "role": "user"})
    assert r.status_code == 200, r.text
    bob = r.json()["user"]
    bob_token, _ = login("bob", "bob12345")
    # 初始管理员创建新的管理员账号，新管理员可登录并访问管理员接口
    r = c.post("/api/auth/users", headers=H(admin_token), json={"username": "manager", "password": "manager123", "display_name": "新管理员", "role": "admin"})
    assert r.status_code == 200, r.text
    manager = r.json()["user"]
    assert manager["role"] == "admin" and manager["is_super_admin"] is False and manager["role_label"] == "管理员"
    manager_token, manager_login = login("manager", "manager123")
    assert manager_login["role"] == "admin" and c.get("/api/auth/users", headers=H(manager_token)).status_code == 200
    # 只有一个超级管理员，普通管理员不能创建新的管理员
    r = c.post("/api/auth/users", headers=H(manager_token), json={"username": "manager_blocked", "password": "manager123", "role": "admin"})
    assert r.status_code == 403 and "超级管理员" in r.json()["detail"]
    # 超级管理员创建第二个普通管理员，用于验证删除保护
    r = c.post("/api/auth/users", headers=H(admin_token), json={"username": "manager2", "password": "manager123", "display_name": "第二管理员", "role": "admin"})
    assert r.status_code == 200, r.text
    manager2 = r.json()["user"]
    assert manager2["is_super_admin"] is False
    # 普通用户不可访问管理员接口
    assert c.get("/api/auth/users", headers=H(alice_token)).status_code == 403
    assert c.post("/api/auth/users", headers=H(alice_token), json={"username": "hacker", "password": "123456"}).status_code == 403

    # 4) 管理员不可转为普通用户/不可停用：自身、其他管理员、超级管理员均不可
    for target in (admin, manager, manager2):
        r = c.patch(f"/api/auth/users/{target['id']}", headers=H(admin_token), json={"role": "user"})
        assert r.status_code == 400 and "不可转为普通用户" in r.json()["detail"]
    r = c.patch(f"/api/auth/users/{manager['id']}", headers=H(manager_token), json={"role": "user"})
    assert r.status_code == 400 and "不可转为普通用户" in r.json()["detail"]
    r = c.patch(f"/api/auth/users/{manager['id']}", headers=H(manager_token), json={"active": False})
    assert r.status_code == 400 and "不可停用" in r.json()["detail"]
    r = c.patch(f"/api/auth/users/{manager2['id']}", headers=H(manager_token), json={"active": False})
    assert r.status_code == 403
    r = c.patch(f"/api/auth/users/{manager2['id']}", headers=H(manager_token), json={"password": "hacked123"})
    assert r.status_code == 403
    r = c.patch(f"/api/auth/users/{admin['id']}", headers=H(manager_token), json={"active": False})
    assert r.status_code == 400 and "超级管理员" in r.json()["detail"]
    # 超级管理员本人不可降级/停用/注销/删除
    r = c.patch(f"/api/auth/users/{admin['id']}", headers=H(admin_token), json={"role": "user"})
    assert r.status_code == 400
    r = c.patch(f"/api/auth/users/{admin['id']}", headers=H(admin_token), json={"active": False})
    assert r.status_code == 400
    r = c.delete(f"/api/auth/users/{admin['id']}", headers=H(admin_token))
    assert r.status_code == 400
    r = c.post("/api/auth/cancel-account", headers=H(admin_token), json={"password": "admin123456"})
    assert r.status_code == 400 and "不可注销" in r.json()["detail"]
    # 普通管理员不能删除其他管理员；超级管理员可以删除管理员
    r = c.delete(f"/api/auth/users/{manager2['id']}", headers=H(manager_token))
    assert r.status_code == 403 and "超级管理员" in r.json()["detail"]
    r = c.delete(f"/api/auth/users/{manager2['id']}", headers=H(admin_token))
    assert r.status_code == 200 and r.json()["user"]["username"] == "manager2"
    assert sum(1 for u in r.json()["users"] if u["is_super_admin"]) == 1
    # 普通管理员可自行注销：密码错误失败，密码正确后账号停用、会话失效且不能再次登录
    assert c.post("/api/auth/cancel-account", headers=H(manager_token), json={"password": "wrong-pass"}).status_code == 400
    r = c.post("/api/auth/cancel-account", headers=H(manager_token), json={"password": "manager123"})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert c.get("/api/auth/users", headers=H(manager_token)).status_code == 401
    assert c.post("/api/auth/login", json={"username": "manager", "password": "manager123"}).status_code == 401
    # 被注销的普通管理员可由超级管理员删除
    r = c.delete(f"/api/auth/users/{manager['id']}", headers=H(admin_token))
    assert r.status_code == 200 and r.json()["user"]["username"] == "manager"
    r = c.get("/api/auth/users", headers=H(admin_token))
    assert sum(1 for u in r.json()["users"] if u["is_super_admin"]) == 1

    # 4.1) 普通用户管理：新建用户/禁用/启用/重置密码；管理员账号本身不再允许降级
    r = c.post("/api/auth/users", headers=H(admin_token), json={"username": "charlie", "password": "charlie123", "display_name": "Charlie"})
    assert r.status_code == 200, r.text
    charlie = r.json()["user"]
    assert charlie["role"] == "user"
    r = c.patch(f"/api/auth/users/{charlie['id']}", headers=H(admin_token), json={"active": False})
    assert r.status_code == 200 and r.json()["user"]["active"] is False
    assert c.post("/api/auth/login", json={"username": "charlie", "password": "charlie123"}).status_code == 401
    r = c.patch(f"/api/auth/users/{charlie['id']}", headers=H(admin_token), json={"active": True, "password": "newcharlie123", "display_name": "Charlie2"})
    assert r.status_code == 200
    assert login("charlie", "newcharlie123")[1]["display_name"] == "Charlie2"
    # 修改自己的密码
    assert c.post("/api/auth/change-password", headers=H(bob_token), json={"old_password": "bob12345", "new_password": "bobnew123"}).status_code == 200
    assert c.post("/api/auth/change-password", headers=H(bob_token), json={"old_password": "bad", "new_password": "whatever"}).status_code == 400
    bob_token, bob = login("bob", "bobnew123")

    # 5) 系统知识图谱：所有人可见，仅管理员可修改
    rg = c.get("/api/auth/me", headers=H(alice_token))
    r = c.get("/api/graph", headers=H(alice_token))
    assert r.status_code == 200
    default_dirs = r.json()["directories"]
    assert default_dirs and default_dirs[0]["kind"] == "system" and default_dirs[0]["can_edit"] is False
    default_id = default_dirs[0]["id"]
    print("system dirs visible to user:", [(d["name"], d["kind"]) for d in default_dirs])
    # 管理员创建系统图谱节点
    r = c.post("/api/graph/nodes", headers=H(admin_token), json={"name": "系统知识点一", "description": "系统图谱内容", "category": "概念", "directory_id": default_id})
    assert r.status_code == 200, r.text
    sys_node_id = r.json()["node"]["id"]
    # 普通用户可读
    r = c.get("/api/graph", params={"directory_id": default_id}, headers=H(bob_token))
    assert r.status_code == 200 and any(n["name"] == "系统知识点一" for n in r.json()["nodes"])
    # 普通用户不可写系统图谱
    assert c.post("/api/graph/nodes", headers=H(alice_token), json={"name": "用户写入系统", "directory_id": default_id}).status_code == 403
    assert c.put(f"/api/graph/nodes/{sys_node_id}", headers=H(alice_token), json={"description": "篡改"}).status_code == 403
    assert c.delete(f"/api/graph/nodes/{sys_node_id}", headers=H(alice_token)).status_code == 403
    assert c.put(f"/api/graph/directories/{default_id}", headers=H(alice_token), json={"name": "篡改目录"}).status_code == 403
    assert c.post("/api/graph/directories", headers=H(alice_token), json={"name": "系统目录？"}).json()["directory"]["kind"] == "private"

    # 6) 用户私有图谱：每个用户独立，别人看不到也改不了
    r = c.post("/api/graph/directories", headers=H(alice_token), json={"name": "Alice私有图谱"})
    assert r.status_code == 200, r.text
    priv = r.json()["directory"]
    assert priv["kind"] == "private" and priv["is_owner"] is True and priv["owner_id"] == alice["id"]
    priv_id = priv["id"]
    r = c.post("/api/graph/nodes", headers=H(alice_token), json={"name": "Alice私有知识点", "description": "私有", "directory_id": priv_id})
    assert r.status_code == 200, r.text
    priv_node_id = r.json()["node"]["id"]
    r = c.post("/api/graph/nodes", headers=H(alice_token), json={"name": "Alice私有知识点二", "description": "私有2", "directory_id": priv_id})
    assert r.status_code == 200
    # bob 的目录列表与默认图谱不含 alice 私有目录/节点
    bob_dirs = c.get("/api/graph/directories", headers=H(bob_token)).json()["directories"]
    assert all(d["id"] != priv_id for d in bob_dirs)
    assert c.get("/api/graph", params={"directory_id": priv_id}, headers=H(bob_token)).status_code == 403
    assert c.get("/api/auth/me", headers=H(alice_token)).json()["user"]["id"] == alice["id"]
    assert c.post("/api/graph/nodes", headers=H(bob_token), json={"name": "Bob偷写", "directory_id": priv_id}).status_code == 403
    assert c.put(f"/api/graph/nodes/{priv_node_id}", headers=H(bob_token), json={"description": "改"}).status_code == 403
    # 全局搜索不泄露私有节点
    assert not any(n["name"] == "Alice私有知识点" for n in c.get("/api/graph/search", params={"q": "Alice私有"}, headers=H(bob_token)).json()["results"])
    # 管理员在普通接口也不应读到别人私有图谱
    assert c.get("/api/graph", params={"directory_id": priv_id}, headers=H(admin_token)).status_code == 403

    # 7) 共享申请 → 管理员审核通过 → 其他用户只读可见
    r = c.post(f"/api/graph/directories/{priv_id}/share", headers=H(alice_token))
    assert r.status_code == 200, r.text
    assert r.json()["directory"]["share_status"] == "pending" and r.json()["directory"]["kind"] == "pending"
    # 待审核期间 bob 仍看不到
    assert c.get("/api/graph", params={"directory_id": priv_id}, headers=H(bob_token)).status_code == 403
    # 普通用户不能查看审核列表/审核
    assert c.get("/api/admin/graph-shares", headers=H(alice_token)).status_code == 403
    assert c.post(f"/api/admin/graph-shares/{priv_id}/review", headers=H(alice_token), json={"action": "approve"}).status_code == 403
    # 管理员看到待审核申请及节点预览
    shares = c.get("/api/admin/graph-shares", params={"status": "pending"}, headers=H(admin_token)).json()["shares"]
    item = next(s for s in shares if s["id"] == priv_id)
    print("pending share:", item["name"], "owner:", item["owner_username"], "nodes:", item["node_count"], item["node_names"])
    assert item["owner_username"] == "alice" and item["node_names"] == ["Alice私有知识点", "Alice私有知识点二"]
    # 审核通过
    r = c.post(f"/api/admin/graph-shares/{priv_id}/review", headers=H(admin_token), json={"action": "approve", "note": "内容完整，通过"})
    assert r.status_code == 200, r.text
    assert r.json()["directory"]["share_status"] == "approved"
    # bob 现在可见（目录列表 + 图谱），但不能编辑/删除
    bob_dirs = c.get("/api/graph/directories", headers=H(bob_token)).json()["directories"]
    sd = next((d for d in bob_dirs if d["id"] == priv_id), None)
    assert sd and sd["kind"] == "shared" and sd["can_edit"] is False and sd["is_owner"] is False
    r = c.get("/api/graph", params={"directory_id": priv_id}, headers=H(bob_token))
    assert r.status_code == 200 and any(n["name"] == "Alice私有知识点" for n in r.json()["nodes"])
    assert not any(d["id"] == priv_id for d in c.get("/api/graph", headers=H(bob_token)).json()["directories"] if d["id"] == priv_id and d["can_edit"])
    assert c.post("/api/graph/nodes", headers=H(bob_token), json={"name": "Bob写入共享", "directory_id": priv_id}).status_code == 403
    assert c.put(f"/api/graph/nodes/{priv_node_id}", headers=H(bob_token), json={"description": "改"}).status_code == 403
    assert c.delete(f"/api/graph/directories/{priv_id}", headers=H(bob_token)).status_code == 403
    # 全局搜索现在可搜到共享节点
    assert any(n["name"] == "Alice私有知识点" for n in c.get("/api/graph/search", params={"q": "Alice私有"}, headers=H(bob_token)).json()["results"])
    # 创建者仍可编辑共享图谱
    r = c.post("/api/graph/nodes", headers=H(alice_token), json={"name": "Alice共享后补充", "directory_id": priv_id})
    assert r.status_code == 200

    # 8) 驳回流程：第二个图谱申请被驳回，其他人依旧不可见
    r = c.post("/api/graph/directories", headers=H(alice_token), json={"name": "Alice待驳回图谱"})
    rej_id = r.json()["directory"]["id"]
    c.post("/api/graph/nodes", headers=H(alice_token), json={"name": "不完整知识点", "directory_id": rej_id})
    assert c.post(f"/api/graph/directories/{rej_id}/share", headers=H(alice_token)).status_code == 200
    r = c.post(f"/api/admin/graph-shares/{rej_id}/review", headers=H(admin_token), json={"action": "reject", "note": "内容太少"})
    assert r.status_code == 200 and r.json()["directory"]["share_status"] == "rejected"
    assert c.get("/api/graph", params={"directory_id": rej_id}, headers=H(bob_token)).status_code == 403
    # 创建者能看到驳回状态，并可撤回/重新申请
    alice_dirs = c.get("/api/graph/directories", headers=H(alice_token)).json()["directories"]
    assert next(d for d in alice_dirs if d["id"] == rej_id)["kind"] == "rejected"
    assert c.post(f"/api/graph/directories/{rej_id}/share", headers=H(alice_token)).status_code == 200

    # 9) 题库：管理员可创建/查看答案并编辑；普通用户只能浏览，答案在列表隐藏，展开详情可见
    q_payload = {
        "part_code": "ds", "chapter_key": "1", "chapter_title": "绪论",
        "stem": "测试题库题目：下列关于数据结构的说法正确的是（ ）。",
        "options": ["选项甲", "选项乙", "选项丙", "选项丁"], "answer": "B", "explanation": "这是管理端可见的详细解析。",
    }
    r = c.post("/api/question-bank/questions", headers=H(admin_token), json=q_payload)
    assert r.status_code == 200, r.text
    qid = r.json()["question"]["id"]
    admin_list = c.get("/api/question-bank/questions", headers=H(admin_token)).json()
    admin_item = next(q for q in admin_list["items"] if q["id"] == qid)
    assert admin_item["answer"] == "B" and "详细解析" in admin_item["explanation"] and admin_item["answer_hidden"] is False
    # 普通用户列表：答案/解析已隐藏
    user_list = c.get("/api/question-bank/questions", headers=H(alice_token)).json()
    user_item = next(q for q in user_list["items"] if q["id"] == qid)
    assert user_item["answer"] is None and user_item["explanation"] == "" and user_item["answer_hidden"] is True
    # 展开答案解析（调用详情接口）后可见
    detail = c.get(f"/api/question-bank/questions/{qid}", headers=H(alice_token)).json()["question"]
    assert detail["answer"] == "B" and "详细解析" in detail["explanation"]
    # 普通用户不可创建/修改题库/上传图片/删除来源/导入
    assert c.post("/api/question-bank/questions", headers=H(alice_token), json=q_payload).status_code == 403
    assert c.put(f"/api/question-bank/questions/{qid}", headers=H(alice_token), json={"answer": "A"}).status_code == 403
    assert c.post(f"/api/question-bank/questions/{qid}/images", headers=H(alice_token), data={"target": "stem"}, files={"files": ("x.png", b"\x89PNG\r\n\x1a\nabc", "image/png")}).status_code == 403
    assert c.delete("/api/question-bank/sources/src_notexist", headers=H(alice_token)).status_code == 403
    assert c.post("/api/question-bank/import", headers=H(alice_token), files={"question_pdf": ("q.pdf", b"%PDF", "application/pdf"), "solution_pdf": ("s.pdf", b"%PDF", "application/pdf")}).status_code == 403
    # 管理员可编辑答案
    r = c.put(f"/api/question-bank/questions/{qid}", headers=H(admin_token), json={"stem": q_payload["stem"], "options": q_payload["options"], "answer": "C", "explanation": "管理员修订后的解析。"})
    assert r.status_code == 200 and r.json()["question"]["answer"] == "C"

    # 9.5) 管理员可清除「需人工核对」：逐题已核对 + 一键清除全部
    incomplete = {
        "part_code": "ds", "chapter_key": "9", "chapter_title": "核对测试",
        "stem": "待人工核对的图片题", "options": ["", "", "", ""], "answer": "A", "explanation": "",
    }
    r = c.post("/api/question-bank/questions", headers=H(admin_token), json=incomplete)
    assert r.status_code == 200, r.text
    review_qid = r.json()["question"]["id"]
    assert r.json()["question"]["needs_review"] is True
    assert r.json()["stats"]["needs_review"] >= 1
    assert c.post(f"/api/question-bank/questions/{review_qid}/review", headers=H(alice_token), json={"needs_review": False}).status_code == 403
    assert c.post("/api/question-bank/reviews/clear", headers=H(alice_token)).status_code == 403
    r = c.post(f"/api/question-bank/questions/{review_qid}/review", headers=H(admin_token), json={"needs_review": False})
    assert r.status_code == 200, r.text
    assert r.json()["question"]["needs_review"] is False
    assert r.json()["stats"]["needs_review"] == 0
    assert all(s["needs_review_count"] == 0 for s in r.json()["sources"])
    # 再建两道待核对题，测试一键清除
    for i in range(2):
        r = c.post("/api/question-bank/questions", headers=H(admin_token), json={**incomplete, "stem": f"待人工核对题 {i + 1}"})
        assert r.status_code == 200 and r.json()["question"]["needs_review"] is True
    assert c.get("/api/question-bank/stats", headers=H(admin_token)).json()["stats"]["needs_review"] == 2
    r = c.post("/api/question-bank/reviews/clear", headers=H(admin_token))
    assert r.status_code == 200 and r.json()["cleared_count"] == 2
    assert r.json()["stats"]["needs_review"] == 0
    all_items = c.get("/api/question-bank/questions", params={"page_size": 100}, headers=H(admin_token)).json()["items"]
    assert all(not x["needs_review"] for x in all_items)

    # 10) 题目提交申请：用户可提交；管理员审核；通过后进入题库可见
    sub_payload = {
        "part_code": "os", "chapter_key": "2", "chapter_title": "进程管理",
        "stem": "用户提交题目：进程和线程的主要区别是（ ）。",
        "options": ["A选项", "B选项", "C选项", "D选项"], "answer": "A",
        "explanation": "用户提交的答案解析：进程是资源分配单位，线程是调度单位。",
    }
    assert c.post("/api/question-bank/submissions", headers=H(alice_token), json=sub_payload).status_code == 200
    sub1 = c.get("/api/question-bank/submissions/mine", headers=H(alice_token)).json()["submissions"][0]
    assert sub1["status"] == "pending" and sub1["username"] == "alice"
    assert len(c.get("/api/question-bank/submissions/mine", headers=H(bob_token)).json()["submissions"]) == 0
    assert c.get("/api/question-bank/submissions", headers=H(alice_token)).status_code == 403
    assert c.post(f"/api/question-bank/submissions/{sub1['id']}/review", headers=H(alice_token), json={"action": "approve"}).status_code == 403
    admin_subs = c.get("/api/question-bank/submissions", params={"status": "pending"}, headers=H(admin_token)).json()["submissions"]
    assert any(s["id"] == sub1["id"] for s in admin_subs)
    # 驳回第一份申请
    r = c.post(f"/api/question-bank/submissions/{sub1['id']}/review", headers=H(admin_token), json={"action": "reject", "note": "选项表述不清"})
    assert r.status_code == 200, r.text
    assert r.json()["submission"]["status"] == "rejected" and r.json()["submission"]["review_note"] == "选项表述不清"
    assert r.json()["question"] is None
    total_before_approve = c.get("/api/question-bank/stats", headers=H(alice_token)).json()["stats"]["total_questions"]
    # 重复审核拒绝
    assert c.post(f"/api/question-bank/submissions/{sub1['id']}/review", headers=H(admin_token), json={"action": "approve"}).status_code == 400
    # 再提交一份并审核通过
    r = c.post("/api/question-bank/submissions", headers=H(alice_token), json=sub_payload)
    assert r.status_code == 200
    sub2 = r.json()["submission"]
    r = c.post(f"/api/question-bank/submissions/{sub2['id']}/review", headers=H(admin_token), json={"action": "approve", "note": "通过"})
    assert r.status_code == 200, r.text
    approved = r.json()["submission"]
    assert approved["status"] == "approved" and approved["question_id"]
    new_qid = approved["question_id"]
    stats = c.get("/api/question-bank/stats", headers=H(alice_token)).json()["stats"]
    assert stats["total_questions"] == total_before_approve + 1
    bob_bank = c.get("/api/question-bank/questions", headers=H(bob_token)).json()
    bob_approved = next(q for q in bob_bank["items"] if q["id"] == new_qid)
    assert bob_approved["answer"] is None and bob_approved["answer_hidden"] is True
    bob_detail = c.get(f"/api/question-bank/questions/{new_qid}", headers=H(bob_token)).json()["question"]
    assert bob_detail["answer"] == "A" and "进程是资源分配单位" in bob_detail["explanation"]

    # 11) 私有图谱不通过考试配置/出题泄露
    r = c.get("/api/exams/options", headers=H(bob_token))
    assert r.status_code == 200
    dir_ids_bob = {d["id"] for d in r.json()["directories"]}
    assert priv_id in dir_ids_bob  # 已通过共享 → 可见
    assert rej_id not in dir_ids_bob  # 被驳回私有 → 不可见
    assert all(kp["directory_id"] != rej_id for kp in r.json()["knowledge_points"])
    # bob 不能使用 alice 被驳回的私有目录出题
    r = c.post("/api/exams", headers=H(bob_token), json={"scope": "directory", "directory_id": rej_id, "difficulty": "easy", "duration_minutes": 30})
    assert r.status_code == 403
    # alice 可以读取自己私有目录，且可正常组卷（template 离线）
    r = c.post("/api/exams", headers=H(alice_token), json={"scope": "manual", "knowledge_point_ids": [priv_node_id], "difficulty": "easy", "duration_minutes": 30})
    assert r.status_code == 200, r.text
    exam_id = r.json()["id"]
    # bob 不能访问/开始/删除 alice 的试卷，也不在 bob 历史中
    assert c.get(f"/api/exams/{exam_id}", headers=H(bob_token)).status_code == 404
    assert c.post(f"/api/exams/{exam_id}/start", headers=H(bob_token)).status_code == 404
    assert c.delete(f"/api/exams/{exam_id}", headers=H(bob_token)).status_code == 404
    assert all(e["id"] != exam_id for e in c.get("/api/exams", headers=H(bob_token)).json()["exams"])
    assert any(e["id"] == exam_id for e in c.get("/api/exams", headers=H(alice_token)).json()["exams"])
    # 管理员也不应在普通历史列表看到 alice 的卷（旧记录除外）
    assert all(e["id"] != exam_id for e in c.get("/api/exams", headers=H(admin_token)).json()["exams"])

    # 12) 退出登录后 token 失效
    assert c.post("/api/auth/logout", headers=H(bob_token)).status_code == 200
    assert c.get("/api/graph", headers=H(bob_token)).status_code == 401

    print("ALL AUTH AND PERMISSION TESTS PASSED")
finally:
    shutil.rmtree(_tmp, ignore_errors=True)
