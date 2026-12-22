# -*- coding: utf-8 -*-
"""题库图片附件与手动题目测试：多图上传（题干/选项/解析）、图片读取删除、手动新增编辑、带图题目组卷判分。

在 backend 目录下运行：  ..\\.venv\\Scripts\\python.exe question_images_smoke_test.py
"""
import base64
import os
import shutil
import sys
import uuid
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_tmp = Path(__file__).resolve().parent / "_test_tmp" / ("qimg_" + uuid.uuid4().hex[:8])
os.environ["DATA_DIR"] = str(_tmp)
os.environ["STORE_DIR"] = str(_tmp / "store")
os.environ["LLM_MOCK"] = "true"
os.environ["AUTH_REQUIRED"] = "false"
os.environ["EMBEDDING_MOCK"] = "true"

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
# 1x1 透明 PNG（足够验证魔数识别、存储与读取）
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ZKpQAAAAASUVORK5CYII=")


def upload_images(qid, target, names):
    files = [("files", (name, PNG, "image/png")) for name in names]
    return client.post(f"/api/question-bank/questions/{qid}/images", data={"target": target}, files=files)


try:
    # 1) 手动新增一道图片型题目：文字先留空，保存后应标记「需人工核对」
    payload = {
        "part_code": "ds", "chapter_key": "7", "chapter_title": "查找",
        "stem": "下图是一棵红黑树，下列对该图的判断正确的是（ ）。",
        "options": ["", "", "", ""], "answer": "B", "explanation": "",
    }
    r = client.post("/api/question-bank/questions", json=payload)
    assert r.status_code == 200, r.text
    data = r.json()
    q1 = data["question"]
    qid = q1["id"]
    print("created manual question:", qid, "origin", q1["origin"], "needs_review", q1["needs_review"])
    assert q1["origin"] == "manual" and q1["needs_review"] is True and q1["images"] == {}
    assert q1["options"] == ["", "", "", ""] and len(q1["options"]) == 4
    assert data["stats"]["total_questions"] == 1 and data["stats"]["local_count"] == 1 and data["stats"]["needs_review"] == 1
    assert len(data["sources"]) == 1 and data["sources"][0]["title"] == "手动添加的题目"
    # 新题尚未完整，不能进入考试题池
    opts = client.get("/api/exams/options").json()
    assert opts["bank"]["total"] == 0

    # 2) 一次上传多张图片到 选项 A
    r = upload_images(qid, "option:A", ["红黑树-A.png", "红黑树-A-局部.png"])
    assert r.status_code == 200, r.text
    up = r.json()
    print("uploaded to option:A:", len(up["uploaded"]), "images keys:", list(up["images"].keys()))
    assert len(up["uploaded"]) == 2 and len(up["question"]["images"]["option:A"]) == 2
    assert up["question"]["needs_review"] is True  # 其它选项与解析仍为空
    img0 = up["question"]["images"]["option:A"][0]
    assert img0["url"] == f"/api/question-bank/images/{img0['id']}"
    # 读取图片附件：返回真实字节与 image/png
    rr = client.get(img0["url"])
    assert rr.status_code == 200 and rr.content == PNG and rr.headers["content-type"].startswith("image/png")
    # 两张分别按顺序保存
    assert up["question"]["images"]["option:A"][0]["position"] == 0 and up["question"]["images"]["option:A"][1]["position"] == 1

    # 3) 上传题干图、B/C/D 图、解析图（解析也支持多张）
    for target, names in [("stem", ["题干图.png"]), ("option:B", ["选项B.png"]), ("option:C", ["选项C.png"]), ("option:D", ["选项D.png"]), ("explanation", ["解析图1.png", "解析图2.png"])]:
        r = upload_images(qid, target, names)
        assert r.status_code == 200, r.text
    r = client.get(f"/api/question-bank/questions/{qid}")
    q1 = r.json()["question"]
    print("image counts:", {k: len(v) for k, v in q1["images"].items()}, "needs_review:", q1["needs_review"])
    assert {k: len(v) for k, v in q1["images"].items()} == {"stem": 1, "option:A": 2, "option:B": 1, "option:C": 1, "option:D": 1, "explanation": 2}
    assert q1["needs_review"] is False  # 题干/解析有图，A-D 都有图片 → 完整，不再需人工核对
    stats = client.get("/api/question-bank/stats").json()["stats"]
    assert stats["needs_review"] == 0

    # 4) 校验：非法位置 / 非图片 / 空文件
    assert upload_images(qid, "option:E", ["bad.png"]).status_code == 400
    r = client.post(f"/api/question-bank/questions/{qid}/images", data={"target": "stem"}, files=[("files", ("note.txt", b"hello", "text/plain"))])
    assert r.status_code == 400 and "不是支持的图片格式" in r.json()["detail"]
    assert client.get("/api/question-bank/images/img_notexist").status_code == 404

    # 5) 编辑题目文字内容（图片保留）
    r = client.put(f"/api/question-bank/questions/{qid}", json={"stem": "下图是一棵红黑树，下列说法正确的是（ ）。", "options": ["", "", "", ""], "answer": "B", "explanation": "根据红黑树性质……"})
    assert r.status_code == 200, r.text
    q1 = r.json()["question"]
    assert q1["stem"].startswith("下图是一棵红黑树，下列说法正确的是") and q1["explanation"].startswith("根据红黑树性质")
    assert len(q1["images"]["option:A"]) == 2 and len(q1["images"]["explanation"]) == 2 and q1["origin"] == "manual"
    assert client.put(f"/api/question-bank/questions/{qid}", json={"answer": "Z"}).status_code == 400
    assert client.put("/api/question-bank/questions/qb_notexist", json={"answer": "A"}).status_code == 404

    # 6) 删除一张 A 图（仍保留一张），题目仍完整；删到没有时会重新变为待核对
    extra = q1["images"]["option:A"][1]
    r = client.delete(f"/api/question-bank/images/{extra['id']}")
    assert r.status_code == 200
    q_after = r.json()["question"]
    assert len(q_after["images"]["option:A"]) == 1 and q_after["needs_review"] is False
    assert client.get(extra["url"]).status_code == 404
    last_a = q_after["images"]["option:A"][0]
    r = client.delete(f"/api/question-bank/images/{last_a['id']}")
    assert r.status_code == 200 and r.json()["question"]["needs_review"] is True
    # 再补一张 A 图，恢复完整
    r = upload_images(qid, "option:A", ["选项A-补充.png"])
    assert r.status_code == 200 and r.json()["question"]["needs_review"] is False

    # 7) 再新增 5 道文字完整的题目，凑够半小时卷 6 道题库选择题
    text_qids = [qid]
    for i in range(2, 7):
        r = client.post("/api/question-bank/questions", json={
            "part_code": "ds", "chapter_key": "7", "chapter_title": "查找",
            "stem": f"文字题 {i}：关于查找算法，下列说法正确的是（ ）。",
            "options": ["选项甲", "选项乙", "选项丙", "选项丁"], "answer": "A",
            "explanation": f"文字题 {i} 的详细解析。",
        })
        assert r.status_code == 200, r.text
        tq = r.json()["question"]
        assert tq["needs_review"] is False and tq["origin"] == "manual"
        text_qids.append(tq["id"])
    opts = client.get("/api/exams/options").json()
    bank = opts["bank"]
    print("exam pool after manual questions:", bank["total"], [(p["part_code"], p["count"], [(c["chapter_uid"], c["count"]) for c in p["chapters"]]) for p in bank["parts"]])
    assert bank["total"] == 6 and bank["parts"][0]["chapters"][0]["chapter_uid"] == "ds:7" and bank["parts"][0]["chapters"][0]["count"] == 6

    # 8) 题库组卷：6 道全抽中（含 1 道图片型题目），验证图片透传到试卷与成绩
    r = client.post("/api/exams", json={"scope": "bank_category", "bank_part_code": "ds", "bank_chapter": "ds:7", "difficulty": "easy", "duration_minutes": 30})
    assert r.status_code == 200, r.text
    exam = r.json()
    qs = exam["questions"]
    assert exam["choice_count"] == 6 and len([q for q in qs if q["type"] == "choice"]) == 6
    img_q = next(q for q in qs if q["id"] in [x["id"] for x in qs] and q.get("images"))
    print("exam image question:", img_q["index"], "stem:", img_q["stem"][:30], "option images:", {k: len(v) for k, v in img_q["images"].items()}, "options:", img_q["options"])
    assert img_q["knowledge_point_name"].startswith("数据结构") and "第 7 章" in img_q["knowledge_point_name"]
    assert img_q["images"]["stem"] and len(img_q["images"]["option:A"]) == 1 and len(img_q["images"]["explanation"]) == 2
    assert img_q["options"] == ["", "", "", ""]  # 图片选项文字可为空
    assert "answer" not in img_q and "explanation" not in img_q

    # 开始并交卷：图片型题选 B（正确），其余文字题选 A
    r = client.post(f"/api/exams/{exam['id']}/start")
    assert r.status_code == 200
    answers = {}
    for q in qs:
        if q["type"] == "choice":
            answers[q["id"]] = "B" if q.get("images") else "A"
    r = client.post(f"/api/exams/{exam['id']}/submit", json={"answers": answers})
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    print("graded with image question:", {k: res[k] for k in ("total_score", "max_score", "choice_correct", "choice_score")})
    # 本题测试仅作答 6 道选择题，未作答的 4 道主观题得 0 分，因此总分为 12
    assert res["choice_correct"] == 6 and res["choice_score"] == 12 and res["subjective_score"] == 0 and res["total_score"] == 12
    assert len(res["questions"]) == 10
    rq = next(q for q in res["questions"] if q["id"] == img_q["id"])
    assert rq["is_correct"] is True and rq["answer"] == "B" and rq["images"]["option:A"] and rq["images"]["explanation"]
    assert rq["explanation"].startswith("根据红黑树性质")

    # 9) 删除来源清理题目及图片记录；图片接口返回 404
    src_id = next(s["id"] for s in client.get("/api/question-bank/sources").json()["sources"] if s["title"] == "手动添加的题目")
    r = client.delete(f"/api/question-bank/sources/{src_id}")
    assert r.status_code == 200 and r.json()["stats"]["total_questions"] == 0
    assert client.get(img_q["images"]["stem"][0]["url"]).status_code == 404

    print("ALL QUESTION IMAGE TESTS PASSED")
finally:
    shutil.rmtree(_tmp, ignore_errors=True)
