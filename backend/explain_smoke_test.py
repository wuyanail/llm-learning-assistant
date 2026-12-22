# -*- coding: utf-8 -*-
"""AI 图文讲解后端测试：生成、缓存、失效、删除清理、1000 字硬上限与离线回退。

在 backend 目录下运行：  ..\\.venv\\Scripts\\python.exe explain_smoke_test.py
使用独立临时数据目录，不会影响真实图谱与讲解缓存。
"""
import json
import os
import shutil
import sys
import uuid
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_tmp = Path(__file__).resolve().parent / "_test_tmp" / ("explain_" + uuid.uuid4().hex[:8])
os.environ["DATA_DIR"] = str(_tmp)
os.environ["STORE_DIR"] = str(_tmp / "store")
os.environ["AUTH_REQUIRED"] = "false"

from fastapi.testclient import TestClient

import app.explainer as explainer
from app.explainer import (
    EXPLAIN_CHAR_LIMIT,
    EXPLAIN_SKILL_PROMPT,
    explanation_char_count,
    normalize_explanation,
)
from app.main import app

client = TestClient(app)
FAILED = False

# 测试时显式固定在离线模板分支（真实运行环境可能已配置大模型接口）
_orig_llm_enabled = explainer.llm_enabled
_orig_chat_complete = explainer.chat_complete
explainer.llm_enabled = lambda settings=None: False


def visible_count(exp: dict) -> int:
    total = len(exp["title"]) + len(exp["subtitle"])
    total += sum(len(k) for k in exp["keywords"])
    for s in exp["sections"]:
        total += len(s["heading"]) + len(s["text"])
    total += len(exp["takeaway"])
    return total


try:
    # 0) 技能规范接口
    r = client.get("/api/explain/skill")
    assert r.status_code == 200 and r.json()["limit"] == EXPLAIN_CHAR_LIMIT == 1000
    assert "1000" in r.json()["skill_prompt"] and "最多 4 个小节" in EXPLAIN_SKILL_PROMPT
    print("skill prompt limit ok")

    # 1) 准备图谱：两个知识点 + 一条关系
    r = client.get("/api/graph")
    dir_id = r.json()["directory_id"]
    desc = (
        "机器学习是让计算机从数据中学习规律的方法。它通过训练数据调整模型参数，使模型能够对未见过的数据做出预测。"
        "常见任务包括分类、回归和聚类，评价时通常关注准确率、泛化能力与过拟合风险。"
    )
    r = client.post("/api/graph/nodes", json={"name": "机器学习", "description": desc, "category": "方法", "directory_id": dir_id})
    assert r.status_code == 200, r.text
    node = r.json()["node"]
    r = client.post("/api/graph/nodes", json={"name": "神经网络", "description": "神经网络是由多层神经元组成的模型，常用于深度学习和图像识别。", "category": "技术", "directory_id": dir_id})
    neighbor = r.json()["node"]
    r = client.post("/api/graph/edges", json={"source_id": node["id"], "target_id": neighbor["id"], "relation": "包含"})
    assert r.status_code == 200, r.text

    # 2) 初始状态 none，生成模板讲解
    r = client.get(f"/api/graph/nodes/{node['id']}/explain")
    assert r.status_code == 200 and r.json()["status"] == "none" and r.json()["explanation"] is None

    r = client.post(f"/api/graph/nodes/{node['id']}/explain", json={"regenerate": False})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "ready" and data["limit"] == 1000 and data["mode"] == "template"
    exp = data["explanation"]
    print("template explanation:", json.dumps(exp, ensure_ascii=False, indent=1))
    assert exp["title"] == "机器学习" and exp["subtitle"] and 2 <= len(exp["keywords"]) <= 4
    assert 2 <= len(exp["sections"]) <= 4
    assert any(s["icon"] == "definition" for s in exp["sections"])
    assert any(s["icon"] == "link" and "神经网络" in s["text"] for s in exp["sections"])
    # 字数统计必须与实际可见文字一致，且 <=1000、尽量简约
    cnt = visible_count(exp)
    assert cnt == explanation_char_count(exp) == exp["char_count"] == data["char_count"]
    assert cnt <= 1000, cnt
    print("template char_count:", cnt)
    assert cnt <= 700, "模板讲解应保持简约（目标 350~700 字）"

    # 3) 缓存命中：GET 返回 ready 且不重复生成；POST regenerate=false 也命中缓存
    r = client.get(f"/api/graph/nodes/{node['id']}/explain")
    got = r.json()
    assert got["status"] == "ready" and got["generated_at"] == data["generated_at"]
    assert got["explanation"] == exp
    r = client.post(f"/api/graph/nodes/{node['id']}/explain", json={})
    assert r.status_code == 200 and r.json()["explanation"] == exp

    # 4) 修改知识点描述 -> 旧讲解失效为 stale，重新生成后内容更新
    r = client.put(f"/api/graph/nodes/{node['id']}", json={"description": "更新后的描述：机器学习通过数据自动改进模型表现，是人工智能的核心分支。"})
    assert r.status_code == 200
    r = client.get(f"/api/graph/nodes/{node['id']}/explain")
    assert r.json()["status"] == "stale" and r.json()["explanation"] is None
    r = client.post(f"/api/graph/nodes/{node['id']}/explain", json={"regenerate": False})
    exp2 = r.json()["explanation"]
    assert r.json()["status"] == "ready" and "人工智能" in exp2["sections"][0]["text"]
    assert exp2["char_count"] <= 1000 and visible_count(exp2) == exp2["char_count"]

    # 5) 强制重新生成
    r = client.post(f"/api/graph/nodes/{node['id']}/explain", json={"regenerate": True})
    assert r.status_code == 200 and r.json()["status"] == "ready" and r.json()["char_count"] == exp2["char_count"]

    # 6) 空描述知识点也能生成简约讲解
    r = client.post("/api/graph/nodes", json={"name": "未描述概念", "description": "", "category": "概念", "directory_id": dir_id})
    empty_node = r.json()["node"]
    r = client.get(f"/api/graph/nodes/{empty_node['id']}/explain")
    assert r.json()["status"] == "none"
    r = client.post(f"/api/graph/nodes/{empty_node['id']}/explain", json={})
    e_empty = r.json()["explanation"]
    print("empty-desc explanation:", e_empty["subtitle"], "| chars:", e_empty["char_count"], "| sections:", [s["heading"] for s in e_empty["sections"]])
    assert r.status_code == 200 and e_empty["char_count"] <= 1000 and visible_count(e_empty) == e_empty["char_count"]
    assert any(s["heading"] == "资料提示" for s in e_empty["sections"])

    # 7) 节点不存在 -> 404
    assert client.get("/api/graph/nodes/n_notexist/explain").status_code == 404
    assert client.post("/api/graph/nodes/n_notexist/explain", json={}).status_code == 404

    # 8) 删除知识点同时清理讲解缓存
    r = client.delete(f"/api/graph/nodes/{empty_node['id']}")
    assert r.status_code == 200
    assert client.get(f"/api/graph/nodes/{empty_node['id']}/explain").status_code == 404
    from app.explain_store import get_explain_store
    assert get_explain_store().get(empty_node["id"]) is None

    # 9) 规范化器强制 1000 字硬上限：超大模型输出被压缩
    huge = {
        "title": "超长讲解" * 10,
        "subtitle": "很长的副标题" * 30,
        "keywords": ["关键词" + str(i) * 20 for i in range(12)],
        "sections": [
            {"heading": f"第{i}节很长的小标题", "icon": "weird-icon" if i == 0 else "idea", "text": "这是一段非常长的讲解文字，用来测试硬上限。" * 30}
            for i in range(8)
        ],
        "takeaway": "记忆点" * 80,
    }
    norm = normalize_explanation(huge, "超长讲解", mode="llm")
    cnt_norm = explanation_char_count(norm)
    print("normalized huge -> chars:", cnt_norm, "sections:", len(norm["sections"]), "keywords:", len(norm["keywords"]))
    assert norm["mode"] == "llm" and len(norm["sections"]) <= 4 and len(norm["keywords"]) <= 4
    assert cnt_norm == norm["char_count"] <= 1000 and visible_count(norm) == cnt_norm
    assert norm["sections"][0]["icon"] == "idea"  # 非法 icon 归一为 idea

    # 10) 模拟真实大模型返回（带 markdown 代码块 + 超长内容） → 走 LLM 分支并被限制到 1000 字内
    fake = json.dumps(huge, ensure_ascii=False)
    captured = {}

    def fake_chat(messages, settings=None, temperature=0.2, **kwargs):
        captured["messages"] = messages
        return "```json\n" + fake + "\n```"

    explainer.llm_enabled = lambda settings=None: True
    explainer.chat_complete = fake_chat
    try:
        ctx = {"node": {"id": node["id"], "name": "机器学习", "category": "方法", "description": "描述", "directory_id": dir_id}, "directory_name": "默认目录", "neighbors": []}
        llm_exp = explainer.generate_explanation(ctx, None)
        assert llm_exp["mode"] == "llm"
        assert llm_exp["char_count"] == explanation_char_count(llm_exp) <= 1000
        assert len(llm_exp["sections"]) <= 4
        assert captured["messages"][0]["content"] == EXPLAIN_SKILL_PROMPT
        print("llm-mode normalized chars:", llm_exp["char_count"], "sections:", len(llm_exp["sections"]))
    finally:
        explainer.llm_enabled, explainer.chat_complete = _orig_llm_enabled, _orig_chat_complete

    print("ALL EXPLAIN TESTS PASSED")
except AssertionError:
    FAILED = True
    raise
finally:
    shutil.rmtree(_tmp, ignore_errors=True)
