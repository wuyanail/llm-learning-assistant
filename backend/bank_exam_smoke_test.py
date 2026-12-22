# -*- coding: utf-8 -*-
"""题库接入模拟考试测试：随机/按分类抽题、可用题过滤、6:4 配比、自动判分。

在 backend 目录下运行：  ..\\.venv\\Scripts\\python.exe bank_exam_smoke_test.py
"""
import os
import random
import shutil
import sys
import uuid
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_tmp = Path(__file__).resolve().parent / "_test_tmp" / ("bankexam_" + uuid.uuid4().hex[:8])
os.environ["DATA_DIR"] = str(_tmp)
os.environ["STORE_DIR"] = str(_tmp / "store")
os.environ["LLM_MOCK"] = "true"
os.environ["AUTH_REQUIRED"] = "false"
os.environ["EMBEDDING_MOCK"] = "true"

from fastapi.testclient import TestClient

from app.exam_generator import generate_bank_exam_questions
from app.exam_store import get_exam_store
from app.main import app
from app.question_bank_store import get_question_bank_store

client = TestClient(app)


def make_bank_q(part_code, part_name, part_order, chapter_key, chapter_title, chapter_seq, number, origin="local", needs_review=False, answer="A"):
    return {
        "part_code": part_code, "part_name": part_name, "part_order": part_order,
        "chapter_key": chapter_key, "chapter_title": chapter_title, "chapter_seq": chapter_seq,
        "chapter_uid": f"{part_code}:{chapter_key}", "number": number,
        "stem": f"{part_name} 第{chapter_key}章 第{number}题：以下说法正确的是？",
        "options": ["正确选项内容", "错误选项一", "错误选项二", "错误选项三"],
        "answer": answer, "explanation": f"这是{part_name}第{chapter_key}章第{number}题的详细解析，包含关键知识点推理解释。",
        "question_raw": "raw question", "solution_raw": "raw solution",
        "origin": origin, "needs_review": needs_review,
    }


try:
    store = get_question_bank_store()
    src = store.create_source("测试题目仓库", "q.pdf", "s.pdf", "qh", "sh", "fp_bank_exam_test")
    rows = []
    # 数据结构 第1章：12 道可用 + 3 道不可用（多选、待核对、AI 图片题）
    for n in range(1, 13):
        rows.append(make_bank_q("ds", "数据结构", 1, "1", "绪论", 1, n, answer="ABCD"[n % 4]))
    rows.append(make_bank_q("ds", "数据结构", 1, "1", "绪论", 1, 13, answer="C、D"))
    rows.append(make_bank_q("ds", "数据结构", 1, "1", "绪论", 1, 14, origin="local", needs_review=True))
    rows.append(make_bank_q("ds", "数据结构", 1, "1", "绪论", 1, 15, origin="ai"))
    # 数据结构 第7章：8 道可用
    for n in range(1, 9):
        rows.append(make_bank_q("ds", "数据结构", 1, "7", "查找", 7, n))
    # 计算机组成原理 第1章：6 道可用
    for n in range(1, 7):
        rows.append(make_bank_q("co", "计算机组成原理", 2, "1", "计算机系统概述", 1, n))
    store.add_questions(src["id"], rows)

    # 0) 可用题库池：只保留四选一、有解析、本地完整、非待核对；共 26 题
    stats = client.get("/api/exams/options").json()["bank"]
    print("bank stats:", stats["total"], [(p["part_code"], p["count"], [(c["chapter_uid"], c["count"]) for c in p["chapters"]]) for p in stats["parts"]])
    assert stats["total"] == 26
    parts = {p["part_code"]: p for p in stats["parts"]}
    assert parts["ds"]["count"] == 20 and [(c["chapter_uid"], c["count"]) for c in parts["ds"]["chapters"]] == [("ds:1", 12), ("ds:7", 8)]
    assert parts["co"]["count"] == 6
    pool = store.get_exam_eligible_questions()
    assert len(pool) == 26 and all(q["answer"] in ("A", "B", "C", "D") and not q["needs_review"] and q["origin"] == "local" for q in pool)
    assert len(store.get_exam_eligible_questions(part_code="ds", chapter_uid="ds:7")) == 8

    # 随机性：不同随机种子抽出的题组不同且无重复
    rng_a = generate_bank_exam_questions(pool, "medium", 30, rng=random.Random(1))
    rng_b = generate_bank_exam_questions(pool, "medium", 30, rng=random.Random(2))
    ids_a = [q["bank_question_id"] for q in rng_a["questions"] if q["type"] == "choice"]
    ids_b = [q["bank_question_id"] for q in rng_b["questions"] if q["type"] == "choice"]
    assert len(ids_a) == len(set(ids_a)) == 6 and len(ids_b) == len(set(ids_b)) == 6 and set(ids_a) != set(ids_b)
    assert [q["type"] for q in rng_a["questions"]] == ["choice"] * 6 + ["subjective"] * 4
    assert rng_a["mode"] == "bank_template" and rng_a["total_score"] == 52
    assert all(q["origin"] == "bank" for q in rng_a["questions"][:6])

    # 1) 题库随机组卷（30 分钟：6 选择 + 4 主观；离线时主观题模板兜底）
    r = client.post("/api/exams", json={"scope": "bank_random", "difficulty": "medium", "duration_minutes": 30})
    assert r.status_code == 200, r.text
    exam = r.json()
    print("bank_random exam:", exam["title"], "mode", exam["mode"], "questions", exam["total_questions"], "score", exam["total_score"])
    assert exam["scope"] == "bank_random" and "题库随机抽题" in exam["scope_label"] and exam["mode"] == "bank_template"
    assert exam["choice_count"] == 6 and exam["subjective_count"] == 4 and exam["total_questions"] == 10 and exam["total_score"] == 52
    pub_qs = exam["questions"]
    assert [q["type"] for q in pub_qs] == ["choice"] * 6 + ["subjective"] * 4
    for q in pub_qs:
        assert "answer" not in q and "explanation" not in q and "reference_answer" not in q and "key_points" not in q
        assert q["knowledge_point_name"]
    # 服务端内部：选择题确实来自题库且不重复
    full = get_exam_store().get_exam(exam["id"])
    bank_ids = [q.get("bank_question_id") for q in full["questions"][:6]]
    assert all(bank_ids) and len(set(bank_ids)) == 6
    assert all(q["origin"] == "bank" and q["answer"] in ("A", "B", "C", "D") and len(q["options"]) == 4 for q in full["questions"][:6])
    assert all(q["reference_answer"] and q["key_points"] and q["explanation"] for q in full["questions"][6:])

    # 2) 题库随机卷：开始 → 全答对 → 自动判分
    r = client.post(f"/api/exams/{exam['id']}/start")
    assert r.status_code == 200 and r.json()["status"] == "active" and r.json()["remaining_seconds"] > 1700
    answers = {}
    for q in full["questions"]:
        if q["type"] == "choice":
            answers[q["id"]] = q["answer"]
        else:
            answers[q["id"]] = q["reference_answer"]
    r = client.post(f"/api/exams/{exam['id']}/submit", json={"answers": answers, "auto": False})
    assert r.status_code == 200, r.text
    done = r.json()
    res = done["result"]
    print("bank exam graded:", {k: res[k] for k in ("total_score", "max_score", "choice_correct", "choice_score", "subjective_score", "grading_mode")})
    assert res["choice_correct"] == 6 and res["choice_score"] == 12 and res["subjective_score"] == 40 and res["total_score"] == 52
    assert res["grading_mode"] == "template" and len(res["questions"]) == 10
    for q in res["questions"][:6]:
        assert q["bank_question_id"] and q["explanation"] and q["answer"] == q["user_answer"] and q["score_awarded"] == 2 and q["grading_method"] == "exact"
    for q in res["questions"][6:]:
        assert q["type"] == "subjective" and q["reference_answer"] and q["score_awarded"] == 10

    # 3) 按分类（科目）抽题：数据结构整科；60 分钟 → 12 选择 + 8 主观
    r = client.post("/api/exams", json={"scope": "bank_category", "bank_part_code": "ds", "difficulty": "hard", "duration_minutes": 60})
    assert r.status_code == 200, r.text
    exam_ds = r.json()
    full_ds = get_exam_store().get_exam(exam_ds["id"])
    print("bank_category ds:", exam_ds["title"], "mode", exam_ds["mode"], "choice", len([q for q in full_ds["questions"] if q["type"] == "choice"]))
    assert "题库分类：数据结构" in exam_ds["scope_label"] and exam_ds["choice_count"] == 12 and exam_ds["subjective_count"] == 8 and exam_ds["total_score"] == 104
    assert [q["type"] for q in exam_ds["questions"]] == ["choice"] * 12 + ["subjective"] * 8
    ds_choice = [q for q in full_ds["questions"] if q["type"] == "choice"]
    assert len({q["bank_question_id"] for q in ds_choice}) == 12 and all("数据结构" in q["knowledge_point_name"] for q in ds_choice)
    assert all(q["origin"] in ("llm", "template") for q in full_ds["questions"][12:])

    # 4) 按分类 + 章节抽题：数据结构 第1章（12 题可用），30 分钟取 6 题
    r = client.post("/api/exams", json={"scope": "bank_category", "bank_part_code": "ds", "bank_chapter": "ds:1", "difficulty": "easy", "duration_minutes": 30})
    assert r.status_code == 200, r.text
    exam_ch = r.json()
    full_ch = get_exam_store().get_exam(exam_ch["id"])
    ch_choice = [q for q in full_ch["questions"] if q["type"] == "choice"]
    print("bank_category ds:1:", exam_ch["title"], "choice count", len(ch_choice))
    assert "数据结构 · 第1章 绪论" in exam_ch["scope_label"] and len(ch_choice) == 6
    assert all("绪论" in q["knowledge_point_name"] and q["bank_question_id"] for q in ch_choice)
    assert len({q["bank_question_id"] for q in ch_choice}) == 6

    # 5) 参数校验与题量不足提示
    r = client.post("/api/exams", json={"scope": "bank_category", "difficulty": "easy", "duration_minutes": 30})
    assert r.status_code == 400 and "请选择题库分类" in r.json()["detail"]
    r = client.post("/api/exams", json={"scope": "bank_category", "bank_part_code": "zz", "difficulty": "easy", "duration_minutes": 30})
    assert r.status_code == 400
    r = client.post("/api/exams", json={"scope": "bank_category", "bank_part_code": "co", "bank_chapter": "ds:1", "difficulty": "easy", "duration_minutes": 30})
    assert r.status_code == 400
    # 计组只有 6 道可用，1 小时需要 12 道选择题 → 友好提示不足
    r = client.post("/api/exams", json={"scope": "bank_category", "bank_part_code": "co", "difficulty": "easy", "duration_minutes": 60})
    print("insufficient detail:", r.json().get("detail"))
    assert r.status_code == 400 and "只有 6 道" in r.json()["detail"] and "12 道" in r.json()["detail"]
    # 计组 6 道足够半小时卷（6 道选择题）
    r = client.post("/api/exams", json={"scope": "bank_category", "bank_part_code": "co", "difficulty": "easy", "duration_minutes": 30})
    assert r.status_code == 200 and r.json()["choice_count"] == 6

    # 6) 历史列表仍正常
    hist = client.get("/api/exams").json()["exams"]
    print("history count:", len(hist), "modes:", sorted({h["mode"] for h in hist}))
    assert len(hist) == 4 and "bank_template" in {h["mode"] for h in hist}

    print("ALL BANK EXAM TESTS PASSED")
finally:
    shutil.rmtree(_tmp, ignore_errors=True)
