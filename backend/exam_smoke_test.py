# -*- coding: utf-8 -*-
"""模拟考试后端测试：组卷规则（6:4 配比/时长题量）、出题范围、限时、保存、自动判分与解析。

在 backend 目录下运行：  ..\\.venv\\Scripts\\python.exe exam_smoke_test.py
使用独立临时数据目录，并固定离线模式（不调用真实大模型）。
"""
import os
import shutil
import sys
import time
import uuid
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_tmp = Path(__file__).resolve().parent / "_test_tmp" / ("exam_" + uuid.uuid4().hex[:8])
os.environ["DATA_DIR"] = str(_tmp)
os.environ["STORE_DIR"] = str(_tmp / "store")
os.environ["LLM_MOCK"] = "true"
os.environ["AUTH_REQUIRED"] = "false"
os.environ["EMBEDDING_MOCK"] = "true"

from fastapi.testclient import TestClient

from app.exam_generator import (
    CHOICE_SCORE,
    EXAM_DURATIONS,
    SUBJECTIVE_SCORE,
    generate_exam_questions,
)
from app.exam_store import get_exam_store
from app.main import app

client = TestClient(app)


def make_topics():
    topics = []
    data = [
        ("机器学习", "机器学习是让计算机从数据中学习规律的方法。它通过训练数据调整模型参数，使模型能够对未见数据做出预测。常见任务包括分类、回归和聚类。", "方法"),
        ("神经网络", "神经网络由多层神经元组成，通过权重和激活函数处理信息，常用于图像识别与自然语言处理。", "技术"),
        ("梯度下降", "梯度下降是一种优化算法，它沿着损失函数的梯度方向不断更新模型参数，以降低预测误差。", "方法"),
    ]
    for i, (name, desc, cat) in enumerate(data):
        topics.append({"id": f"n_{i+1}", "name": name, "description": desc, "category": cat, "directory_id": "dir_default", "directory_name": "默认目录", "relations": []})
    return topics


try:
    # 0) 组卷规则：时长→题量，比例严格 6:4
    r = client.get("/api/exams/options")
    assert r.status_code == 200
    cfg = r.json()
    print("options durations:", [(d["label"], d["minutes"], d["total"], d["choice"], d["subjective"]) for d in cfg["durations"]])
    durations = {d["minutes"]: d for d in cfg["durations"]}
    assert set(durations) == {30, 60, 120, 180}
    expected = {30: (6, 4), 60: (12, 8), 120: (18, 12), 180: (24, 16)}
    for m, (c, s) in expected.items():
        d = durations[m]
        assert (d["choice"], d["subjective"], d["total"]) == (c, s, c + s)
        assert d["choice"] * 4 == d["subjective"] * 6  # 6:4
        assert d["choice"] > 0 and d["subjective"] > 0
        assert CHOICE_SCORE == cfg["choice_score"] == 2 and SUBJECTIVE_SCORE == cfg["subjective_score"] == 10
    assert cfg["ratio"] == "6:4"
    assert [x["key"] for x in cfg["difficulties"]] == ["easy", "medium", "hard"]

    # 纯离线生成各时长：题量、类型顺序、分值与比例
    topics = make_topics()
    for m, (c, s) in expected.items():
        gen = generate_exam_questions(topics, "medium", m)
        qs = gen["questions"]
        print(f"duration {m}min -> total {len(qs)} = choice {sum(1 for q in qs if q['type']=='choice')} + subjective {sum(1 for q in qs if q['type']=='subjective')}, mode {gen['mode']}, total_score {gen['total_score']}")
        assert len(qs) == c + s == gen["total_questions"]
        assert [q["type"] for q in qs] == ["choice"] * c + ["subjective"] * s
        assert gen["total_score"] == c * 2 + s * 10
        assert [q["index"] for q in qs] == list(range(1, c + s + 1))
        for q in qs[:c]:
            assert q["answer"] in ("A", "B", "C", "D") and len(q["options"]) == 4 and len(set(q["options"])) == 4
            assert q["explanation"] and q["score"] == 2
        for q in qs[c:]:
            assert q["reference_answer"] and len(q["key_points"]) >= 2 and q["explanation"] and q["score"] == 10
    assert generate_exam_questions(topics, "easy", 30)["mode"] == "template"

    # 1) 准备真实图谱（临时库）：目录+知识点
    r = client.get("/api/graph")
    dir_default = r.json()["directory_id"]
    created_nodes = []
    for name, desc, cat in [
        ("机器学习", "机器学习是让计算机从数据中学习规律的方法。它通过训练数据调整模型参数，使模型能够对未见数据做出预测。常见任务包括分类、回归和聚类。", "方法"),
        ("神经网络", "神经网络由多层神经元组成，通过权重和激活函数处理信息，常用于图像识别与自然语言处理。", "技术"),
        ("梯度下降", "梯度下降是一种优化算法，它沿着损失函数的梯度方向不断更新模型参数，以降低预测误差。", "方法"),
    ]:
        rr = client.post("/api/graph/nodes", json={"name": name, "description": desc, "category": cat, "directory_id": dir_default})
        assert rr.status_code == 200, rr.text
        created_nodes.append(rr.json()["node"])
    r = client.post("/api/graph/edges", json={"source_id": created_nodes[0]["id"], "target_id": created_nodes[1]["id"], "relation": "包含"})
    assert r.status_code == 200
    r = client.post("/api/graph/directories", json={"name": "算法专题"})
    dir2 = r.json()["directory"]
    r = client.post("/api/graph/nodes", json={"name": "动态规划", "description": "动态规划是一种通过把原问题分解为重叠子问题并保存子问题结果来求解最优化问题的方法。", "category": "方法", "directory_id": dir2["id"]})
    node_dp = r.json()["node"]

    r = client.get("/api/exams/options")
    opts = r.json()
    assert opts["total_nodes"] == 4 and {d["name"] for d in opts["directories"]} == {"默认目录", "算法专题"}
    assert any(kp["name"] == "动态规划" and kp["directory_name"] == "算法专题" for kp in opts["knowledge_points"])

    # 2) 范围：当前目录 / 全局 / 手动选知识点；难度与时长生效
    r = client.post("/api/exams", json={"scope": "directory", "directory_id": dir_default, "difficulty": "medium", "duration_minutes": 30})
    assert r.status_code == 200, r.text
    exam = r.json()
    print("generated exam:", exam["id"], exam["title"], "mode", exam["mode"], "status", exam["status"], "remaining", exam["remaining_seconds"])
    assert exam["status"] == "ready" and exam["remaining_seconds"] == 1800
    assert exam["directory_id"] == dir_default and exam["difficulty"] == "medium" and exam["duration_minutes"] == 30
    assert exam["choice_count"] == 6 and exam["subjective_count"] == 4 and exam["total_questions"] == 10 and exam["total_score"] == 52
    assert exam["choice_score"] == 2 and exam["subjective_score"] == 10 and exam["mode"] == "template"
    qs = exam["questions"]
    assert len(qs) == 10 and [q["type"] for q in qs] == ["choice"] * 6 + ["subjective"] * 4
    # 作答阶段绝不泄露答案/解析
    for q in qs:
        assert "answer" not in q and "explanation" not in q and "reference_answer" not in q and "key_points" not in q
        assert q["knowledge_point_id"] in {n["id"] for n in created_nodes}
    assert all("options" in q and len(q["options"]) == 4 for q in qs if q["type"] == "choice")

    # 全局范围包含两个目录的知识点
    r = client.post("/api/exams", json={"scope": "global", "difficulty": "hard", "duration_minutes": 60})
    assert r.status_code == 200, r.text
    exam_global = r.json()
    kp_ids = {q["knowledge_point_id"] for q in exam_global["questions"]}
    assert node_dp["id"] in kp_ids and kp_ids & {n["id"] for n in created_nodes}
    assert len(exam_global["questions"]) == 20 and [q["type"] for q in exam_global["questions"]].count("choice") == 12
    assert exam_global["difficulty"] == "hard" and exam_global["duration_minutes"] == 60 and exam_global["remaining_seconds"] == 3600
    assert "全局" in exam_global["scope_label"]

    # 手动选择知识点：只从所选知识点出题
    selected = [created_nodes[0]["id"], node_dp["id"]]
    r = client.post("/api/exams", json={"scope": "manual", "knowledge_point_ids": selected, "difficulty": "easy", "duration_minutes": 30})
    assert r.status_code == 200, r.text
    exam_manual = r.json()
    assert {q["knowledge_point_id"] for q in exam_manual["questions"]} <= set(selected)
    assert set(q["knowledge_point_id"] for q in exam_manual["questions"]) == set(selected)
    assert "自选知识点" in exam_manual["scope_label"]

    # 参数校验
    assert client.post("/api/exams", json={"scope": "manual", "knowledge_point_ids": [], "difficulty": "easy", "duration_minutes": 30}).status_code == 400
    assert client.post("/api/exams", json={"scope": "directory", "directory_id": "dir_not_exist", "difficulty": "easy", "duration_minutes": 30}).status_code == 404
    assert client.post("/api/exams", json={"scope": "global", "difficulty": "easy", "duration_minutes": 45}).status_code == 400
    assert client.post("/api/exams", json={"scope": "global", "difficulty": "insane", "duration_minutes": 30}).status_code == 400

    # 3) 开始考试：进入 active，设置截止时间；重复 start 幂等
    r = client.post(f"/api/exams/{exam['id']}/start")
    assert r.status_code == 200, r.text
    started = r.json()
    assert started["status"] == "active" and started["started_at"] and started["deadline_at"]
    assert 1790 <= started["remaining_seconds"] <= 1800
    r = client.post(f"/api/exams/{exam['id']}/start")
    assert r.json()["status"] == "active" and r.json()["started_at"] == started["started_at"]

    # 4) 保存答题进度（自动保存接口）
    # 测试中直接读取服务端存储获取标准答案（真实考生界面看不到）
    full = get_exam_store().get_exam(exam["id"])
    internal_qs = full["questions"]
    correct_letters = []
    for q in internal_qs[:6]:
        correct = q["answer"]
        wrong = "B" if correct != "B" else "A"
        correct_letters.append((correct, wrong))
    answers = {
        internal_qs[0]["id"]: correct_letters[0][0],  # 正确
        internal_qs[1]["id"]: correct_letters[1][0],  # 正确
        internal_qs[2]["id"]: correct_letters[2][0],  # 正确
        internal_qs[3]["id"]: correct_letters[3][1],  # 错误
        # 第 5、6 题不答
        internal_qs[6]["id"]: internal_qs[6]["reference_answer"],  # 主观题完整作答
        internal_qs[7]["id"]: "神经网络通过权重处理信息。",  # 部分作答
        # 第 9 题不答
        internal_qs[9]["id"]: "完全无关的回答。",  # 无关作答
    }
    r = client.put(f"/api/exams/{exam['id']}/answers", json={"answers": answers})
    assert r.status_code == 200 and r.json()["saved"] is True and r.json()["answered_count"] == len(answers)
    r = client.get(f"/api/exams/{exam['id']}")
    saved = r.json()
    assert saved["status"] == "active" and saved["answers"] == answers
    assert all("answer" not in q for q in saved["questions"])

    # 5) 提交自动判分
    r = client.post(f"/api/exams/{exam['id']}/submit", json={"auto": False})
    assert r.status_code == 200, r.text
    done = r.json()
    res = done["result"]
    print("graded result:", {k: res[k] for k in ("total_score", "max_score", "percentage", "choice_correct", "choice_count", "choice_score", "subjective_score", "subjective_max_score", "grading_mode")})
    print("subjective details:", [(x["index"], x["score_awarded"], x["max_score"], x["grading_method"]) for x in res["questions"] if x["type"] == "subjective"])
    assert done["status"] == "submitted" and done["submitted_at"] and done["auto_submitted"] is False and done["remaining_seconds"] == 0
    assert done["questions"] == [] and done["answers"] == {}  # 已提交时结果在 result 中
    assert res["choice_count"] == 6 and res["subjective_count"] == 4
    assert res["choice_correct"] == 3
    assert res["choice_score"] == 3 * 2 == 6 and res["choice_max_score"] == 12
    assert res["max_score"] == 52
    subj = [q for q in res["questions"] if q["type"] == "subjective"]
    assert subj[0]["score_awarded"] == 10  # 完整参考答案 → 满分
    assert 0 <= subj[1]["score_awarded"] <= 10  # 部分作答得分
    assert subj[2]["score_awarded"] == 0 and subj[2]["grading_method"] == "blank"
    assert subj[3]["score_awarded"] <= 2  # 无关作答应很低
    assert res["subjective_score"] == sum(q["score_awarded"] for q in subj)
    assert res["total_score"] == res["choice_score"] + res["subjective_score"]
    assert res["percentage"] == round(res["total_score"] / res["max_score"] * 100, 1)
    assert res["grading_mode"] == "template"
    # 每题都有解析/反馈；选择题有正确答案，主观题有参考答案与评分要点
    for idx, q in enumerate(res["questions"]):
        assert q["explanation"] and q["user_answer"] is not None and q["max_score"] == q["score"]
        assert q["feedback"]
        if q["type"] == "choice":
            assert q["answer"] in "ABCD" and q["grading_method"] == "exact"
        else:
            assert q["reference_answer"] and len(q["key_points"]) >= 2 and q["grading_method"] in ("keyword", "blank")
    print("sample choice feedback:", [(q["index"], q["user_answer"], q["answer"], q["score_awarded"]) for q in res["questions"][:6]])
    print("sample subjective feedback:", subj[0]["feedback"][:80])
    # 已提交后不能改答案，重复提交幂等
    assert client.put(f"/api/exams/{exam['id']}/answers", json={"answers": answers}).status_code == 400
    r_again = client.post(f"/api/exams/{exam['id']}/submit", json={})
    assert r_again.status_code == 200 and r_again.json()["result"]["total_score"] == res["total_score"]

    # 6) 未开始考试不能保存/提交；404
    assert client.put("/api/exams/exam_notexist/answers", json={"answers": {}}).status_code == 404
    assert client.post("/api/exams/exam_notexist/submit", json={}).status_code == 404
    assert client.get("/api/exams/exam_notexist").status_code == 404
    r = client.post(f"/api/exams/{exam_manual['id']}/submit", json={})
    assert r.status_code == 400
    assert client.put(f"/api/exams/{exam_manual['id']}/answers", json={"answers": {}}).status_code == 400

    # 7) 倒计时到期自动交卷（把截止时间改到过去模拟超时）
    r = client.post("/api/exams", json={"scope": "manual", "knowledge_point_ids": selected, "difficulty": "easy", "duration_minutes": 30})
    exam_expire = r.json()
    r = client.post(f"/api/exams/{exam_expire['id']}/start")
    with get_exam_store()._conn() as conn:
        conn.execute("UPDATE exams SET deadline_ts = ? WHERE id = ?", (time.time() - 2, exam_expire["id"]))
    r = client.get(f"/api/exams/{exam_expire['id']}")
    assert r.json()["remaining_seconds"] == 0
    r = client.post(f"/api/exams/{exam_expire['id']}/submit", json={"auto": True, "answers": {}})
    assert r.status_code == 200
    exp_done = r.json()
    assert exp_done["status"] == "submitted" and exp_done["auto_submitted"] is True and exp_done["time_spent_seconds"] == 1800
    assert exp_done["result"]["total_score"] == 0

    # 8) 历史列表
    r = client.get("/api/exams")
    assert r.status_code == 200
    exams_list = r.json()["exams"]
    print("history:", [(x["title"], x["status"], x["score"], x["percentage"]) for x in exams_list])
    assert len(exams_list) == 4
    by_id = {x["id"]: x for x in exams_list}
    assert by_id[exam["id"]]["status"] == "submitted" and by_id[exam["id"]]["score"] == res["total_score"]
    assert by_id[exam["id"]]["grading_mode"] == "template"
    assert by_id[exam_manual["id"]]["status"] == "ready" and by_id[exam_manual["id"]]["score"] is None
    assert exams_list[0]["id"] == exam_expire["id"]  # 最新在前

    # 9) 删除历史试卷
    r = client.delete(f"/api/exams/{exam_manual['id']}")
    assert r.status_code == 200 and client.get(f"/api/exams/{exam_manual['id']}").status_code == 404

    print("ALL EXAM TESTS PASSED")
finally:
    shutil.rmtree(_tmp, ignore_errors=True)
