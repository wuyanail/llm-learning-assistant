"""端到端冒烟测试：健康检查 + 上传资料 + RAG 问答（模拟向量 + 模拟回答）。

注意：测试会写入 backend/data（已 gitignore）；在项目根目录下运行：
    .venv\\Scripts\\python.exe backend\\smoke_test.py
"""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

# 1) 健康检查
r = client.get("/health")
print("HEALTH", r.status_code, r.json())
assert r.status_code == 200 and r.json()["status"] == "ok"

# 2) 上传资料（TXT）
content = (
    "FastAPI 是一个用于构建 API 的现代 Python Web 框架，基于标准 Python 类型注解。\n"
    "检索增强生成（RAG）将检索到的资料作为上下文提供给大语言模型，以减少事实错误。\n"
    "个性化学习计划根据学习目标、截止日期和剩余时间分阶段安排任务。"
)
r = client.post(
    "/api/documents/upload",
    files={"file": ("course.txt", content.encode("utf-8"), "text/plain")},
)
print("UPLOAD", r.status_code, r.json())
assert r.status_code == 200 and r.json()["chunks"] >= 1

# 3) 提问（RAG + 模拟回答）
r = client.post("/api/qa/ask", json={"question": "什么是 FastAPI？"})
print("ASK", r.status_code)
data = r.json()
print("ANSWER:", data["answer"])
print("SOURCES:", data["sources"])
assert r.status_code == 200 and data["answer"]

print("SMOKE_OK")
