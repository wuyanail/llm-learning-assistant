# -*- coding: utf-8 -*-
"""题目仓库后端测试：本地规则解析、上传配对、AI 仅整理异常题与缓存、去重、检索、删除。

在 backend 目录下运行：  ..\\.venv\\Scripts\\python.exe question_bank_smoke_test.py
测试使用独立临时目录与模拟的 PDF 解析结果 / 模拟 AI 返回，不访问真实 PDF，也不调用真实大模型。
真实 Relax 1000 题双册的完整识别验证见项目最终交付说明。
"""
import json
import os
import re
import shutil
import sys
import uuid
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_tmp = Path(__file__).resolve().parent / "_test_tmp" / ("qb_" + uuid.uuid4().hex[:8])
os.environ["DATA_DIR"] = str(_tmp)
os.environ["STORE_DIR"] = str(_tmp / "store")
os.environ["LLM_MOCK"] = "true"
os.environ["AUTH_REQUIRED"] = "false"
os.environ["EMBEDDING_MOCK"] = "true"

from fastapi.testclient import TestClient

import app.question_ai as qai
import app.question_importer as qimp
from app.main import app
from app.question_parser import _parse_numbered_blocks, split_question_text, split_solution_text

client = TestClient(app)
_fake_ai_calls = {"n": 0}


# ------------------------------------------------------------------ 规则解析单元测试
def test_local_parsers():
    # 普通顺序选项
    r = split_question_text("下列说法正确的是（ ）。\nA．甲 B．乙 C．丙 D．丁")
    assert r["ok"] and r["stem"].startswith("下列说法") and r["options"] == ["甲", "乙", "丙", "丁"]
    # 选项乱序 A/C/B/D
    r = split_question_text("不能构成折半查找比较序列的是（ ）。\nA．500，200，450，180 C．180，500，200，450\nB．500，450，200，180 D．180，200，500，450")
    assert r["ok"] and r["options"][0].startswith("500") and r["options"][1].startswith("500") and r["options"][2].startswith("180") and r["options"][3].startswith("180")
    # 西里尔形近字母 А / С
    r = split_question_text("有效地址为（ ）。\nА．D159H B．2025H С．4045H D．D134H")
    assert r["ok"] and len(r["options"]) == 4 and all(r["options"])
    # 重复标签 A,B,B,D → 第二项 B 视为 C
    r = split_question_text("关于目录和索引节点，正确的是（ ）。\nA．甲说法 B．乙说法\nB．丙说法 D．丁说法")
    assert r["ok"] and r["options"] == ["甲说法", "乙说法", "丙说法", "丁说法"]
    # 题干中出现 A、B、C、D、E 枚举，不应被误认为选项
    r = split_question_text("有进程A、B、C、D、E依次到达，时间片为（ ）。\nA．92 B．102 C．112 D．122")
    assert r["ok"] and r["options"] == ["92", "102", "112", "122"] and "A、B、C、D、E" in r["stem"]
    # 图片选项：标记存在但内容为空 → 本地失败，交由 AI / 人工
    r = split_question_text("下图删除后调整结果正确的是（ ）。\nA．\nB.\nC．\nD.")
    assert not r["ok"]
    # 答案解析
    assert split_solution_text("A。数据的逻辑结构独立于存储结构。")["answer"] == "A"
    s = split_solution_text("C、【解析】因为……")
    assert s["ok"] and s["answer"] == "C" and s["explanation"].startswith("因为")
    s = split_solution_text("C、D。【解析】多选说明")
    assert s["ok"] and s["answer"] == "C、D"
    s = split_solution_text("①C ②D ③A【解析】多空题说明")
    assert s["ok"] and s["answer"] == "①C ②D ③A" and s["explanation"] == "多空题说明"
    assert not split_solution_text("没有答案前缀的解析文本")["ok"]
    # 解析册跨页丢失题号：在「A。【解析】」处按期望题号自动补块
    blocks = _parse_numbered_blocks(
        ["1．A。第一题解析", "2．B。【解析】第二题", "A。【解析】第三题补回题号", "4．D。【解析】第四题"],
        answer_mode=True,
    )
    assert [b["number"] for b in blocks] == [1, 2, 3, 4]
    assert blocks[2]["raw"].startswith("A。【解析】第三题")
    print("local parser rules OK")


# ------------------------------------------------------------------ 伪造 PDF 解析结果
Q_CHAPTER = {
    "uid": "ds:1", "part_code": "ds", "part_name": "数据结构", "part_order": 1,
    "chapter_key": "1", "chapter_title": "绪论", "chapter_seq": 1, "block_count": 4,
    "blocks": [
        {"number": 1, "raw": "下列关于数据结构的说法，正确的是（ ）。\nA．逻辑结构独立于存储结构 B．存储结构独立于逻辑结构\nC．逻辑结构唯一决定存储结构 D．仅由逻辑和存储决定"},
        {"number": 2, "raw": "不能构成折半查找比较序列的是（ ）。\nA．甲序列 C．丙序列\nB．乙序列 D．丁序列"},
        {"number": 3, "raw": "下图删除27后调整结果正确的是（ ）。\nA．\nB.\nC．\nD."},
        {"number": 4, "raw": "下列物理结构属于线性结构的是（ ）。\nA．树 B．图 C．集合 D．队列"},
    ],
}
S_CHAPTER = {
    "uid": "ds:1", "part_code": "ds", "part_name": "数据结构", "part_order": 1,
    "chapter_key": "1", "chapter_title": "绪论", "chapter_seq": 1, "block_count": 4,
    "blocks": [
        {"number": 1, "raw": "A。逻辑结构是从实际问题抽象出来的，独立于存储结构。"},
        {"number": 2, "raw": "D。折半查找比较序列需满足二叉查找树性质。"},
        {"number": 3, "raw": "C。【解析】B树删除27后需向兄弟借关键字并调整父节点，结果为选项C。"},
        {"number": 4, "raw": "D。队列是操作受限的线性表。"},
    ],
}


def fake_parse_book(path, answer_mode=False):
    chapters = [S_CHAPTER] if answer_mode else [Q_CHAPTER]
    return {"pdf_pages": 1, "chapters": json.loads(json.dumps(chapters))}


def fake_ai_chat(messages, settings=None, temperature=0.1, timeout=90.0, **kwargs):
    _fake_ai_calls["n"] += 1
    req = messages[1]["content"]
    idxs = [int(x) for x in re.findall(r"index=(\d+)", req)]
    out = []
    for i in idxs:
        out.append({
            "index": i,
            "stem": "AI整理：下图删除27后调整结果正确的是（ ）。",
            "options": ["图示选项A", "图示选项B", "图示选项C", "图示选项D"],
            "answer": "A",  # 故意与解析册答案不同，验证解析册答案优先
            "explanation": "AI说明",
        })
    return json.dumps(out, ensure_ascii=False)


try:
    test_local_parsers()

    # 固定使用模拟解析/AI；验证真实规则解析的测试不受影响
    qimp.parse_book = fake_parse_book
    qimp.llm_enabled = lambda settings=None: True
    qai.llm_enabled = lambda settings=None: True
    qai.chat_complete = fake_ai_chat

    # 1) 初始空题库
    r = client.get("/api/question-bank/stats")
    assert r.status_code == 200 and r.json()["stats"]["total_questions"] == 0 and r.json()["sources"] == []
    assert client.get("/api/question-bank/questions").json()["total"] == 0

    # 2) 上传一对 PDF（模拟解析）：4 题中 3 题本地完成，仅第 3 题（图片选项）交 AI → 1 次批量调用
    qbytes = b"%PDF-1.4 fake question book bytes"
    sbytes = b"%PDF-1.4 fake solution book bytes 2"
    files = {"question_pdf": ("数据结构题目册.pdf", qbytes, "application/pdf"), "solution_pdf": ("数据结构解析册.pdf", sbytes, "application/pdf")}
    r = client.post("/api/question-bank/import", files=files, data={"title": "测试数据结构试卷", "use_ai": "true"})
    assert r.status_code == 200, r.text
    data = r.json()
    rep, src = data["report"], data["source"]
    print("import report:", {k: rep[k] for k in ("question_book_questions", "solution_book_entries", "matched_pairs", "ai_organized", "duration_seconds", "warnings")})
    print("import source:", {k: src[k] for k in ("title", "total_questions", "local_count", "ai_count", "ai_calls", "ai_cache_hits", "needs_review_count")})
    assert data["duplicate"] is False and src["title"] == "测试数据结构试卷"
    assert src["total_questions"] == 4 and src["local_count"] == 3 and src["ai_count"] == 1
    assert src["ai_calls"] == 1 and _fake_ai_calls["n"] == 1 and src["ai_cache_hits"] == 0 and src["needs_review_count"] == 0
    assert rep["question_book_questions"] == 4 and rep["solution_book_entries"] == 4 and rep["matched_pairs"] == 4
    assert data["stats"]["total_questions"] == 4 and data["stats"]["ai_calls_total"] == 1

    # 3) 检索与字段
    page = client.get("/api/question-bank/questions", params={"page": 1, "page_size": 2}).json()
    assert page["total"] == 4 and page["total_pages"] == 2 and len(page["items"]) == 2
    assert page["items"][0]["number"] == 1 and page["items"][0]["answer"] == "A" and page["items"][0]["origin"] == "local"
    assert len(page["items"][0]["options"]) == 4 and "逻辑结构" in page["items"][0]["explanation"]
    all_items = client.get("/api/question-bank/questions", params={"page_size": 20}).json()["items"]
    by_num = {q["number"]: q for q in all_items}
    assert by_num[2]["options"] == ["甲序列", "乙序列", "丙序列", "丁序列"] and by_num[2]["answer"] == "D"
    assert by_num[3]["origin"] == "ai" and by_num[3]["stem"].startswith("AI整理") and by_num[3]["options"] == ["图示选项A", "图示选项B", "图示选项C", "图示选项D"]
    assert by_num[3]["answer"] == "C"  # 解析册答案优先于 AI 返回值
    assert by_num[3]["explanation"].startswith("B树删除27") and "AI说明" not in by_num[3]["explanation"]
    assert by_num[4]["answer"] == "D" and by_num[4]["stem"].startswith("下列物理结构")
    # 搜索/章节/部分筛选
    assert client.get("/api/question-bank/questions", params={"search": "折半查找"}).json()["total"] == 1
    assert client.get("/api/question-bank/questions", params={"search": "B树删除"}).json()["total"] == 1
    assert client.get("/api/question-bank/questions", params={"part_code": "ds", "chapter": "ds:1"}).json()["total"] == 4
    assert client.get("/api/question-bank/questions", params={"part_code": "os"}).json()["total"] == 0
    assert client.get("/api/question-bank/questions", params={"needs_review": "true"}).json()["total"] == 0
    qid = by_num[1]["id"]
    r = client.get(f"/api/question-bank/questions/{qid}")
    assert r.status_code == 200 and r.json()["question"]["answer"] == "A"

    # 4) 相同 PDF 对重复上传：直接复用已有来源，不重新解析、不调用 AI
    r = client.post("/api/question-bank/import", files=files, data={"use_ai": "true"})
    assert r.status_code == 200 and r.json()["duplicate"] is True
    assert r.json()["source"]["id"] == src["id"] and _fake_ai_calls["n"] == 1
    assert client.get("/api/question-bank/stats").json()["stats"]["total_questions"] == 4

    # 5) 删除来源后重新导入相同 PDF：重新解析，但 AI 整理命中缓存 → 不再调用大模型
    r = client.delete(f"/api/question-bank/sources/{src['id']}")
    assert r.status_code == 200 and r.json()["stats"]["total_questions"] == 0
    assert client.get("/api/question-bank/questions").json()["total"] == 0
    r = client.post("/api/question-bank/import", files=files, data={"use_ai": "true"})
    assert r.status_code == 200, r.text
    src2 = r.json()["source"]
    print("second import (cache):", {k: src2[k] for k in ("total_questions", "local_count", "ai_count", "ai_calls", "ai_cache_hits")})
    assert src2["total_questions"] == 4 and src2["ai_count"] == 1 and src2["ai_calls"] == 0 and src2["ai_cache_hits"] == 1
    assert _fake_ai_calls["n"] == 1

    # 6) 关闭 AI：异常题保留本地最佳结果并标记需人工核对
    files2 = {"question_pdf": ("数据结构题目册_副本.pdf", qbytes + b"v2", "application/pdf"), "solution_pdf": ("数据结构解析册_副本.pdf", sbytes + b"v2", "application/pdf")}
    r = client.post("/api/question-bank/import", files=files2, data={"title": "关闭AI测试", "use_ai": "false"})
    assert r.status_code == 200, r.text
    src3 = r.json()["source"]
    assert src3["total_questions"] == 4 and src3["ai_count"] == 0 and src3["ai_calls"] == 0 and src3["needs_review_count"] == 1
    review = client.get("/api/question-bank/questions", params={"needs_review": "true"}).json()
    assert review["total"] == 1 and review["items"][0]["number"] == 3 and review["items"][0]["needs_review"] is True
    assert review["items"][0]["answer"] == "C"  # 来自解析册的答案仍保留
    stats = client.get("/api/question-bank/stats").json()["stats"]
    assert stats["total_questions"] == 8 and stats["source_count"] == 2 and stats["needs_review"] == 1 and stats["parts"][0]["part_code"] == "ds"

    # 7) 错误输入校验
    assert client.post("/api/question-bank/import", files={"question_pdf": ("a.txt", b"hello", "text/plain"), "solution_pdf": ("b.pdf", sbytes, "application/pdf")}).status_code == 400
    assert client.post("/api/question-bank/import", files={"question_pdf": ("a.pdf", b"not a pdf", "application/pdf"), "solution_pdf": ("b.pdf", sbytes, "application/pdf")}).status_code == 400
    assert client.delete("/api/question-bank/sources/src_notexist").status_code == 404
    assert client.get("/api/question-bank/questions/qb_notexist").status_code == 404

    print("ALL QUESTION BANK TESTS PASSED")
finally:
    shutil.rmtree(_tmp, ignore_errors=True)
