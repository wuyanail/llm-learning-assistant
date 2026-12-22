# -*- coding: utf-8 -*-
"""知识图谱后端端到端测试：抽取（规则回退）+ 节点/关系人工增删改。

在 backend 目录下运行：  ..\\.venv\\Scripts\\python.exe graph_smoke_test.py
测试使用项目内独立临时数据目录，不会读写真实的 backend/data 知识库与图谱。
"""
import os
import shutil
import sys
import uuid
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

# 使用项目内独立临时数据目录，避免污染真实知识库与图谱（测完自动清理 _test_tmp）
_tmp = Path(__file__).resolve().parent / "_test_tmp" / uuid.uuid4().hex[:8]
os.environ["DATA_DIR"] = str(_tmp)
os.environ["STORE_DIR"] = str(_tmp / "store")
# 测试固定走离线规则抽取与确定性模拟向量，避免受真实 backend/.env 的大模型配置影响
os.environ["LLM_MOCK"] = "true"
os.environ["AUTH_REQUIRED"] = "false"
os.environ["EMBEDDING_MOCK"] = "true"

from fastapi.testclient import TestClient

from app.main import app

c = TestClient(app)

SAMPLE = """第一章 机器学习基础
机器学习是让计算机从数据中学习规律的方法。监督学习是一种使用带标签数据训练模型的范式。
深度学习是机器学习的一个分支，它使用多层神经网络。神经网络由神经元、权重和激活函数组成。
卷积神经网络是一种专门处理图像的神经网络。卷积神经网络包含卷积层、池化层和全连接层。
循环神经网络用于处理序列数据，它基于隐藏状态传递信息。
监督学习包含分类和回归两类任务。梯度下降是一种优化算法，它用于训练神经网络。
损失函数是衡量预测值与真实值差距的函数，梯度下降依赖损失函数计算梯度。
"""

# 1) 初始为空
r = c.get("/api/graph")
print("GET graph", r.status_code, len(r.json()["nodes"]), len(r.json()["edges"]), r.json()["documents"])
assert r.status_code == 200 and r.json()["nodes"] == []

# 2) 空库抽取应报 400
r = c.post("/api/graph/extract", json={"source": None})
print("extract empty", r.status_code, r.json().get("detail"))
assert r.status_code == 400

# 3) 上传资料
r = c.post("/api/documents/upload", files={"file": ("ml_course.txt", SAMPLE.encode("utf-8"), "text/plain")})
print("upload", r.status_code, r.json())
assert r.status_code == 200

# 4) 抽取图谱
r = c.post("/api/graph/extract", json={"source": None})
assert r.status_code == 200, r.text
g = r.json()
print("extract mode:", g["mode"], "created nodes:", g["created_nodes"], "created edges:", g["created_edges"])
print("--- nodes ---")
for n in g["nodes"]:
    print(f'  [{n["category"]}] {n["name"]} — {n["description"][:40]}')
print("--- edges ---")
names = {n["id"]: n["name"] for n in g["nodes"]}
for e in g["edges"]:
    print(f'  {names[e["source_id"]]} --{e["relation"]}--> {names[e["target_id"]]}')
assert g["created_nodes"] >= 6 and g["created_edges"] >= 3
assert any(n["name"] == "机器学习" for n in g["nodes"])
default_id = g["directory_id"]
assert default_id and len(g["directories"]) == 1 and g["directories"][0]["name"] == "默认目录"
assert all(n["directory_id"] == default_id for n in g["nodes"])
_triples = {(names[e["source_id"]], names[e["target_id"]], e["relation"]) for e in g["edges"]}
assert ("深度学习", "机器学习", "属于") in _triples, _triples
assert ("机器学习", "神经网络", "属于") not in _triples, _triples
assert ("卷积神经网络", "卷积层", "包含") in _triples, _triples
assert ("神经网络", "权重", "组成") in _triples, _triples
assert ("深度學习", "神经网络", "使用") not in _triples
assert ("深度学习", "神经网络", "使用") in _triples, _triples

# 5) 再次抽取：不应重复创建
r = c.post("/api/graph/extract", json={"source": "ml_course.txt"})
g2 = r.json()
print("re-extract created nodes/edges:", g2["created_nodes"], g2["created_edges"])
assert g2["created_nodes"] == 0 and g2["created_edges"] == 0
assert len(g2["nodes"]) == len(g["nodes"]) and len(g2["edges"]) == len(g["edges"])

# 6) 人工新增节点
r = c.post("/api/graph/nodes", json={"name": "强化学习", "description": "通过与环境交互学习策略", "category": "方法"})
assert r.status_code == 200, r.text
new_node = r.json()["node"]
print("created node", new_node)
# 重名 400
r = c.post("/api/graph/nodes", json={"name": "强化学习"})
assert r.status_code == 400, r.text
# 空名 400
r = c.post("/api/graph/nodes", json={"name": "  "})
assert r.status_code == 400

# 7) 修改节点
r = c.put(f"/api/graph/nodes/{new_node['id']}", json={"category": "技术", "description": "更新后的描述"})
assert r.status_code == 200, r.text
assert r.json()["node"]["category"] == "技术" and r.json()["node"]["description"] == "更新后的描述"
# 改名为已存在的名字 -> 400
r = c.put(f"/api/graph/nodes/{new_node['id']}", json={"name": "机器学习"})
assert r.status_code == 400
# 不存在的节点 -> 404
r = c.put("/api/graph/nodes/n_notexist", json={"name": "x"})
assert r.status_code == 404

# 8) 人工新增关系
ml = next(n for n in g2["nodes"] if n["name"] == "机器学习")
r = c.post("/api/graph/edges", json={"source_id": new_node["id"], "target_id": ml["id"], "relation": "相关"})
assert r.status_code == 200, r.text
edge = r.json()["edge"]
print("created edge", edge)
# 重复关系 400
r = c.post("/api/graph/edges", json={"source_id": new_node["id"], "target_id": ml["id"], "relation": "相关"})
assert r.status_code == 400
# 自环 400
r = c.post("/api/graph/edges", json={"source_id": new_node["id"], "target_id": new_node["id"], "relation": "相关"})
assert r.status_code == 400
# 不存在的节点 404
r = c.post("/api/graph/edges", json={"source_id": "n_x", "target_id": ml["id"], "relation": "相关"})
assert r.status_code == 404

# 9) 修改关系
r = c.put(f"/api/graph/edges/{edge['id']}", json={"relation": "包含"})
assert r.status_code == 200 and r.json()["edge"]["relation"] == "包含"

# 10) 删除节点：级联删除关系
r = c.delete(f"/api/graph/nodes/{new_node['id']}")
assert r.status_code == 200 and r.json()["removed_edges"] == 1, r.text
assert all(e["id"] != edge["id"] for e in r.json()["edges"])

# 11) 删除关系
an_edge = g2["edges"][0]
r = c.delete(f"/api/graph/edges/{an_edge['id']}")
assert r.status_code == 200
assert all(e["id"] != an_edge["id"] for e in r.json()["edges"])
r = c.delete(f"/api/graph/edges/{an_edge['id']}")
assert r.status_code == 404

# 12) 关键词搜索：默认仅当前目录 / 指定目录 / 多关键词 AND
r = c.get("/api/graph/search", params={"q": "神经网络", "directory_id": default_id})
res = r.json()
print("search 神经网络 (current default):", res["total"], "scope", res["scope"])
assert r.status_code == 200 and res["scope"] == "directory" and res["directory_id"] == default_id
assert res["total"] >= 4 and all(x["directory_id"] == default_id for x in res["results"])
assert res["results"][0]["name"] in ("神经网络", "卷积神经网络", "循环神经网络")
assert any(x["name"] == "卷积神经网络" for x in res["results"])
# 多关键词（空格分隔 AND）
r = c.get("/api/graph/search", params={"q": "神经网络 图像", "directory_id": default_id})
assert r.status_code == 200 and any(x["name"] == "卷积神经网络" for x in r.json()["results"])
r = c.get("/api/graph/search", params={"q": "不存在的关键词xyz"})
assert r.status_code == 200 and r.json()["total"] == 0
r = c.get("/api/graph/search", params={"q": "   "})
assert r.status_code == 200 and r.json()["total"] == 0

# 13) 自定义分类目录：新建 / 重名校验 / 重命名
r = c.post("/api/graph/directories", json={"name": " 目标检测 "})
assert r.status_code == 200, r.text
d2 = r.json()["directory"]
assert d2["name"] == "目标检测" and d2["node_count"] == 0 and d2["edge_count"] == 0
assert r.json()["directory_id"] == d2["id"] and r.json()["nodes"] == [] and len(r.json()["directories"]) == 2
r = c.post("/api/graph/directories", json={"name": "目标检测"})
assert r.status_code == 400
r = c.post("/api/graph/directories", json={"name": "   "})
assert r.status_code == 400
r = c.get("/api/graph/directories")
assert r.status_code == 200 and len(r.json()["directories"]) == 2

# 14) 不同目录独立：新目录中可创建与默认目录同名的知识点，且图谱互相隔离
r = c.post("/api/graph/nodes", json={"name": "目标检测", "description": "在图像中定位并识别物体", "category": "技术", "directory_id": d2["id"]})
assert r.status_code == 200, r.text
node_target = r.json()["node"]
assert r.json()["directory_id"] == d2["id"] and len(r.json()["nodes"]) == 1
r = c.post("/api/graph/nodes", json={"name": "机器学习", "description": "另一目录里的独立知识点", "category": "概念", "directory_id": d2["id"]})
assert r.status_code == 200, r.text
node_ml2 = r.json()["node"]
assert len(r.json()["nodes"]) == 2
r = c.post("/api/graph/nodes", json={"name": "机器学习", "directory_id": d2["id"]})
assert r.status_code == 400  # 同目录内仍禁止同名
r = c.get("/api/graph", params={"directory_id": default_id})
assert r.status_code == 200 and all(n["directory_id"] == default_id for n in r.json()["nodes"])
assert all(n["id"] != node_ml2["id"] for n in r.json()["nodes"])
r = c.get("/api/graph", params={"directory_id": "d_not_exist"})
assert r.status_code == 404

# 15) 不同目录之间禁止建立关系
r = c.post("/api/graph/edges", json={"source_id": node_target["id"], "target_id": ml["id"], "relation": "相关"})
assert r.status_code == 400, r.text
# 同目录内可以建立关系
r = c.post("/api/graph/edges", json={"source_id": node_target["id"], "target_id": node_ml2["id"], "relation": "相关"})
assert r.status_code == 200, r.text
e2 = r.json()["edge"]
assert r.json()["directory_id"] == d2["id"] and r.json()["directories"][1]["edge_count"] == 1

# 16) 搜索：当前目录 vs 全局
r = c.get("/api/graph/search", params={"q": "机器学习", "directory_id": default_id})
res_cur = r.json()
assert res_cur["scope"] == "directory" and res_cur["total"] >= 1
assert all(x["directory_id"] == default_id for x in res_cur["results"])
r = c.get("/api/graph/search", params={"q": "机器学习", "directory_id": d2["id"]})
res_d2 = r.json()
assert res_d2["scope"] == "directory" and res_d2["total"] >= 1
assert all(x["directory_id"] == d2["id"] for x in res_d2["results"])
assert any(x["name"] == "机器学习" and x["directory_name"] == "目标检测" for x in res_d2["results"])
r = c.get("/api/graph/search", params={"q": "机器学习"})
res_global = r.json()
print("global search 机器学习:", res_global["total"], [(x["name"], x["directory_name"]) for x in res_global["results"]])
assert res_global["scope"] == "global" and res_global["directory_id"] is None
assert {x["directory_id"] for x in res_global["results"]} == {default_id, d2["id"]}
assert sum(1 for x in res_global["results"] if x["name"] == "机器学习") == 2
# 全局搜索可按关键词找到另一目录的专有知识点
r = c.get("/api/graph/search", params={"q": "定位"})
assert any(x["name"] == "目标检测" and x["directory_id"] == d2["id"] for x in r.json()["results"])

# 17) 重命名目录
r = c.put(f"/api/graph/directories/{d2['id']}", json={"name": "计算机视觉"})
assert r.status_code == 200 and r.json()["directory"]["name"] == "计算机视觉"
r = c.get("/api/graph/search", params={"q": "机器学习"})
assert any(x["directory_id"] == d2["id"] and x["directory_name"] == "计算机视觉" for x in r.json()["results"])

# 18) 移动知识点到其它目录：原有关联关系被移除（目录相互独立）
r = c.put(f"/api/graph/nodes/{node_target['id']}", json={"directory_id": default_id})
assert r.status_code == 200, r.text
moved = r.json()
assert moved["removed_edges"] == 1 and moved["node"]["directory_id"] == default_id and moved["directory_id"] == default_id
assert any(n["id"] == node_target["id"] for n in moved["nodes"])
assert all(e["id"] != e2["id"] for e in moved["edges"])
r = c.get("/api/graph", params={"directory_id": d2["id"]})
assert [n["id"] for n in r.json()["nodes"]] == [node_ml2["id"]] and r.json()["edges"] == []

# 19) 删除目录：非空目录需确认级联（cascade=true），且至少保留最后一个目录
r = c.delete(f"/api/graph/directories/{d2['id']}")
assert r.status_code == 400
r = c.delete(f"/api/graph/directories/{d2['id']}", params={"cascade": "true"})
assert r.status_code == 200, r.text
removed = r.json()["removed"]
assert removed["removed_nodes"] == 1 and removed["removed_edges"] == 0
assert len(r.json()["directories"]) == 1 and r.json()["fallback_directory_id"] == default_id
r = c.get("/api/graph/search", params={"q": "机器学习", "directory_id": d2["id"]})
assert r.status_code == 404
r = c.delete(f"/api/graph/directories/{default_id}")
assert r.status_code == 400  # 至少保留一个目录

# 20) 清空指定目录不影响其它目录
r = c.post("/api/graph/directories", json={"name": "临时目录"})
d3 = r.json()["directory"]
r = c.post("/api/graph/nodes", json={"name": "临时知识点", "directory_id": d3["id"]})
assert r.status_code == 200
r = c.delete("/api/graph", params={"directory_id": d3["id"]})
assert r.status_code == 200 and r.json()["nodes"] == [] and r.json()["removed_nodes"] == 1
assert any(n["id"] == node_target["id"] for n in c.get("/api/graph", params={"directory_id": default_id}).json()["nodes"])
r = c.delete(f"/api/graph/directories/{d3['id']}")
assert r.status_code == 200 and len(r.json()["directories"]) == 1

# 21) 清空全部图谱内容（保留目录）
r = c.delete("/api/graph")
assert r.status_code == 200 and r.json()["nodes"] == [] and r.json()["edges"] == []
assert len(r.json()["directories"]) == 1
print("ALL GRAPH TESTS PASSED")
shutil.rmtree(_tmp, ignore_errors=True)
