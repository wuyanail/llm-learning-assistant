# -*- coding: utf-8 -*-
"""个人信息学习热力图统计测试（刷题量、打卡天数、连续打卡、管理员遗留记录、用户隔离）。"""
import os
import shutil
import sys
import uuid
from datetime import date, timedelta
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_tmp = Path(__file__).resolve().parent / "_test_tmp" / ("profile_" + uuid.uuid4().hex[:8])
os.environ["DATA_DIR"] = str(_tmp)
os.environ["STORE_DIR"] = str(_tmp / "store")
os.environ["LLM_MOCK"] = "true"
os.environ["EMBEDDING_MOCK"] = "true"
os.environ["AUTH_REQUIRED"] = "true"

from fastapi.testclient import TestClient

from app.main import app
from app.exam_store import get_exam_store

c = TestClient(app)


def login(username, password):
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"], r.json()["user"]


def H(token):
    return {"Authorization": f"Bearer {token}"}


def add_submitted_exam(user_id: str, dt: date, answered: int, title: str):
    qs = [
        {"id": f"q_{i + 1}", "type": "choice", "question": f"题目 {i + 1}", "options": ["A", "B", "C", "D"], "answer": "A", "explanation": ""}
        for i in range(max(answered, 1))
    ]
    store = get_exam_store()
    exam = store.create_exam({
        "user_id": user_id,
        "title": title,
        "scope": "global",
        "scope_label": "测试",
        "difficulty": "easy",
        "duration_minutes": 30,
        "choice_count": len(qs),
        "subjective_count": 0,
        "total_questions": len(qs),
        "total_score": 100,
        "choice_score": 100,
        "subjective_score": 0,
        "mode": "template",
        "questions": qs,
    })
    answers = {qs[i]["id"]: "A" for i in range(answered)}
    submitted_at = dt.strftime("%Y-%m-%d 10:00:00")
    store.mark_submitted(
        exam_id=exam["id"], submitted_at=submitted_at, time_spent_seconds=120, answers=answers,
        result={"total_score": 100, "max_score": 100, "percentage": 100, "grading_mode": "test"}, auto_submitted=False,
    )
    return exam["id"]


try:
    # 未登录需 401
    assert c.get("/api/profile/activity").status_code == 401

    admin_t, admin = login("admin", "admin123456")
    r = c.post("/api/auth/users", headers=H(admin_t), json={"username": "alice", "password": "alice123", "display_name": "Alice"})
    assert r.status_code == 200, r.text
    alice = r.json()["user"]
    r = c.post("/api/auth/users", headers=H(admin_t), json={"username": "bob", "password": "bob12345", "display_name": "Bob"})
    assert r.status_code == 200, r.text
    bob = r.json()["user"]
    alice_t, _ = login("alice", "alice123")
    bob_t, _ = login("bob", "bob12345")

    today = date.today()
    yest = today - timedelta(days=1)
    d2 = today - timedelta(days=2)
    d3 = today - timedelta(days=3)
    d6 = today - timedelta(days=6)
    # Alice：今天两张试卷（2+1=3 题），昨天 1 题，3 天前 2 题，6 天前提交但作答 0 题
    add_submitted_exam(alice["id"], today, 2, "Alice 今天第一张")
    add_submitted_exam(alice["id"], today, 1, "Alice 今天第二张")
    add_submitted_exam(alice["id"], yest, 1, "Alice 昨天")
    add_submitted_exam(alice["id"], d3, 2, "Alice 三天前")
    add_submitted_exam(alice["id"], d6, 0, "Alice 六天前空卷")
    # 未提交的试卷不计入
    store = get_exam_store()
    store.create_exam({
        "user_id": alice["id"], "title": "未提交", "scope": "global", "difficulty": "easy", "duration_minutes": 30,
        "choice_count": 1, "subjective_count": 0, "total_questions": 1, "total_score": 100, "choice_score": 100,
        "subjective_score": 0, "mode": "template", "questions": [{"id": "q1", "type": "choice", "question": "x", "options": ["A", "B", "C", "D"], "answer": "A"}],
    })
    # 管理员遗留考试（user_id 为空）只应计入管理员，不计入 Alice / Bob
    add_submitted_exam("", yest, 1, "升级前遗留考试")

    a = c.get("/api/profile/activity", headers=H(alice_t)).json()
    assert c.get("/api/profile/activity", headers=H(alice_t)).status_code == 200
    assert a["total_questions"] == 6 and a["range_questions"] == 6
    assert a["checkin_days"] == 4 and a["range_checkin_days"] == 4
    assert a["current_streak"] == 2 and a["longest_streak"] == 2
    assert a["today"] == today.isoformat() and a["end_date"] == today.isoformat()
    assert a["days"][0]["weekday"] == 0 and a["days"][-1]["date"] == today.isoformat()
    assert 365 <= len(a["days"]) <= 371
    by_date = {x["date"]: x for x in a["days"]}
    assert by_date[today.isoformat()]["questions"] == 3 and by_date[today.isoformat()]["checked_in"] is True
    assert by_date[yest.isoformat()]["questions"] == 1 and by_date[yest.isoformat()]["checked_in"] is True
    assert by_date[d2.isoformat()]["questions"] == 0 and by_date[d2.isoformat()]["checked_in"] is False
    assert by_date[d3.isoformat()]["questions"] == 2 and by_date[d3.isoformat()]["checked_in"] is True
    assert by_date[d6.isoformat()]["questions"] == 0 and by_date[d6.isoformat()]["checked_in"] is True
    assert a["source"] == "exam_submissions"
    print("alice activity:", a["total_questions"], "questions,", a["checkin_days"], "days, streak", a["current_streak"], "/", a["longest_streak"])

    ad = c.get("/api/profile/activity", headers=H(admin_t)).json()
    assert ad["total_questions"] == 1 and ad["checkin_days"] == 1 and ad["current_streak"] == 1
    adb = {x["date"]: x for x in ad["days"]}
    assert adb[yest.isoformat()]["questions"] == 1 and adb[yest.isoformat()]["checked_in"] is True
    assert adb[today.isoformat()]["questions"] == 0 and adb[today.isoformat()]["checked_in"] is False
    print("admin legacy activity:", ad["total_questions"], "questions,", ad["checkin_days"], "days")

    b = c.get("/api/profile/activity", headers=H(bob_t)).json()
    assert b["total_questions"] == 0 and b["checkin_days"] == 0 and b["current_streak"] == 0 and b["longest_streak"] == 0
    assert b["range_questions"] == 0 and b["range_checkin_days"] == 0
    assert len(b["days"]) == len(a["days"]) and all(x["questions"] == 0 and not x["checked_in"] for x in b["days"])
    print("bob empty activity OK")

    print("ALL PROFILE ACTIVITY TESTS PASSED")
finally:
    shutil.rmtree(_tmp, ignore_errors=True)
