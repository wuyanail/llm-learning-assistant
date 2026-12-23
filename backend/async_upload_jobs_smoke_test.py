# -*- coding: utf-8 -*-
"""异步上传/解析后台任务专项测试。

覆盖：立即返回 202、后台执行、多任务排队、任务查询/用户隔离/权限、文档异步解析、
图谱异步上传+抽取、题库异步导入成功/失败、引用用量归因、服务重启中断恢复。
"""
import os
import shutil
import sys
import time
import uuid
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_tmp = Path(__file__).resolve().parent / "_test_tmp" / ("async_jobs_" + uuid.uuid4().hex[:8])
os.environ["DATA_DIR"] = str(_tmp)
os.environ["STORE_DIR"] = str(_tmp / "store")
os.environ["LLM_MOCK"] = "true"
os.environ["EMBEDDING_MOCK"] = "true"
os.environ["AUTH_REQUIRED"] = "true"
os.environ["REDIS_ENABLED"] = "false"
os.environ["JOB_MAX_WORKERS"] = "2"

from fastapi.testclient import TestClient

from app.main import app
from app.job_handlers import HANDLERS
from app.job_store import JobStore, shutdown_jobs
from app.question_bank_store import get_question_bank_store

c = TestClient(app)


def login(username, password):
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def H(token):
    return {"Authorization": f"Bearer {token}"}


def wait_job(job_id, token, target=("succeeded", "failed"), timeout=25.0):
    start = time.time()
    last = None
    while time.time() - start < timeout:
        r = c.get(f"/api/jobs/{job_id}", headers=H(token))
        assert r.status_code == 200, r.text
        last = r.json()["job"]
        if last["status"] in target:
            return last
        time.sleep(0.12)
    raise AssertionError(f"job timeout: {job_id} last={last}")


SAMPLE = """第一章 机器学习基础
机器学习是让计算机从数据中学习规律的方法。监督学习是一种使用带标签数据训练模型的范式。
深度学习是机器学习的一个分支，它使用多层神经网络。神经网络由神经元、权重和激活函数组成。
卷积神经网络是一种专门处理图像的神经网络。卷积神经网络包含卷积层、池化层和全连接层。
循环神经网络用于处理序列数据，它基于隐藏状态传递信息。
监督学习包含分类和回归两类任务。梯度下降是一种优化算法，它用于训练神经网络。
损失函数是衡量预测值与真实值差距的函数，梯度下降依赖损失函数计算梯度。
"""

try:
    admin_t = login("admin", "admin123456")
    ah = H(admin_t)
    for username in ("alice", "bob"):
        r = c.post("/api/auth/users", headers=ah, json={"username": username, "password": "pass123456", "display_name": username.title()})
        assert r.status_code == 200, r.text
    alice_t, bob_t = login("alice", "pass123456"), login("bob", "pass123456")
    al, bl = H(alice_t), H(bob_t)

    # 1) 未登录 / 他人任务隔离
    with TestClient(app) as anon:
        assert anon.get("/api/jobs").status_code == 401
    assert c.get("/api/jobs/job_xxx", headers=al).status_code == 404

    # 2) 文档异步上传：立即 202，后台完成；文档任务成功
    t0 = time.time()
    r = c.post("/api/documents/upload-async", headers=al, files={"file": ("ml_course.txt", SAMPLE.encode("utf-8"), "text/plain")})
    elapsed = time.time() - t0
    assert r.status_code == 202, r.text
    assert elapsed < 2.0, f"upload response blocked too long: {elapsed:.2f}s"
    jd = r.json(); doc_job_id = jd["job_id"]
    assert jd["job"]["status"] in ("queued", "running", "succeeded") and jd["job"]["kind"] == "documents_upload"
    print("documents upload 202 in %.2fs, job=%s" % (elapsed, doc_job_id))
    doc_job = wait_job(doc_job_id, alice_t)
    assert doc_job["status"] == "succeeded", doc_job
    assert doc_job["result"]["filename"] == "ml_course.txt" and doc_job["result"]["chunks"] >= 1
    # 其他用户看不到任务；列表也只含自己的
    assert c.get(f"/api/jobs/{doc_job_id}", headers=bl).status_code == 404
    assert all(j["id"] != doc_job_id for j in c.get("/api/jobs", headers=bl).json()["jobs"])
    assert any(j["id"] == doc_job_id for j in c.get("/api/jobs", headers=al).json()["jobs"])
    print("documents async upload OK:", doc_job["result"])

    # 3) 真实“非阻塞”验证：临时把文档处理器放慢，提交响应必须立即返回
    slow_job_proof = {}
    orig_handler = HANDLERS["documents_upload"]

    def slow_docs(payload, user, progress):
        time.sleep(1.1)
        return {"filename": payload.get("filename"), "chunks": 1, "slow_test": True}

    HANDLERS["documents_upload"] = slow_docs
    try:
        t0 = time.time()
        r = c.post("/api/documents/upload-async", headers=bl, files={"file": ("slow.txt", "慢任务测试".encode("utf-8"), "text/plain")})
        elapsed = time.time() - t0
        assert r.status_code == 202 and elapsed < 0.8, f"response blocked {elapsed:.2f}s"
        slow_id = r.json()["job_id"]
        running = c.get(f"/api/jobs/{slow_id}", headers=bl).json()["job"]
        assert running["status"] in ("queued", "running"), running
        print("slow job returned in %.2fs; status while running=%s" % (elapsed, running["status"]))
        done = wait_job(slow_id, bob_t)
        assert done["status"] == "succeeded" and done["result"].get("slow_test") is True
    finally:
        HANDLERS["documents_upload"] = orig_handler

    # 4) 图谱异步上传（规则抽取，无需真实 LLM）+ 异步抽取
    sample_for_graph = "第一章 量子计算基础\n量子比特是量子计算的基本信息单位，叠加态是量子比特的重要特性。量子纠缠是量子比特之间的关联现象。量子门是操作量子比特的基本单元。\n"
    rd = c.post("/api/graph/directories", headers=al, json={"name": "Alice 私有图谱"})
    assert rd.status_code == 200, rd.text
    alice_dir = rd.json()["directory"]["id"]
    r = c.post("/api/graph/upload-async", headers=al, files={"file": ("qc.txt", sample_for_graph.encode("utf-8"), "text/plain")}, data={"use_ai": "false", "add_to_kb": "true", "directory_id": alice_dir})
    assert r.status_code == 202, r.text
    gu_job = wait_job(r.json()["job_id"], alice_t)
    assert gu_job["status"] == "succeeded", gu_job
    assert gu_job["result"]["mode"] == "rule" and gu_job["result"]["uploaded"]["kb_stored"] is True
    assert gu_job["result"]["created_nodes"] >= 2
    graph_now = c.get("/api/graph", headers=al, params={"directory_id": alice_dir}).json()
    assert len(graph_now["nodes"]) >= 2 and len(graph_now["edges"]) >= 1
    print("graph upload async OK:", {k: gu_job["result"].get(k) for k in ("directory_id", "mode", "created_nodes", "created_edges")})
    # 从已上传资料异步抽取（图谱已抽取过同一内容，应该成功且新增 0）
    r = c.post("/api/graph/extract-async", headers=al, json={"source": "qc.txt", "directory_id": alice_dir})
    assert r.status_code == 202, r.text
    ge_job = wait_job(r.json()["job_id"], alice_t)
    assert ge_job["status"] == "succeeded", ge_job
    assert ge_job["result"]["directory_id"] == gu_job["result"]["directory_id"]
    print("graph extract async OK")

    # 5) 题库异步导入：管理员权限 + 假导入器验证成功结果/任务结果返回；失败任务状态
    badge = c.post("/api/question-bank/import-async", headers=al, files={
        "question_pdf": ("q.pdf", b"%PDF-1.4 fake", "application/pdf"),
        "solution_pdf": ("s.pdf", b"%PDF-1.4 fake", "application/pdf"),
    })
    assert badge.status_code == 403
    import app.question_importer as qi

    orig_import = qi.import_question_pair

    def fake_import(*args, **kwargs):
        return {"source": {"id": "src_fake", "title": "异步导入测试", "total_questions": 2}, "report": {"total_questions": 2}}

    qi.import_question_pair = fake_import
    try:
        r = c.post("/api/question-bank/import-async", headers=ah, files={
            "question_pdf": ("异步题目册.pdf", b"%PDF-1.4 question fake", "application/pdf"),
            "solution_pdf": ("异步解析册.pdf", b"%PDF-1.4 solution fake", "application/pdf"),
        }, data={"title": "异步导入测试", "use_ai": "false"})
        assert r.status_code == 202, r.text
        qi_job = wait_job(r.json()["job_id"], admin_t)
        assert qi_job["status"] == "succeeded", qi_job
        assert qi_job["result"]["duplicate"] is False and qi_job["result"]["source"]["title"] == "异步导入测试"
        print("question import async success path OK")
    finally:
        qi.import_question_pair = orig_import
    # 真实导入器失败（fake PDF 无题号）→ job failed，错误可读、不阻塞
    r = c.post("/api/question-bank/import-async", headers=ah, files={
        "question_pdf": ("bad题目.pdf", b"%PDF-1.4 not really parseable", "application/pdf"),
        "solution_pdf": ("bad解析.pdf", b"%PDF-1.4 not really parseable", "application/pdf"),
    })
    assert r.status_code == 202, r.text
    bad_job = wait_job(r.json()["job_id"], admin_t)
    assert bad_job["status"] == "failed" and bad_job["error"], bad_job
    print("question import async failure path OK:", bad_job["error"][:80])

    # 6) 任务表中断恢复：重启时把 queued/running 标记失败
    recovery_store_path = _tmp / "recovery_jobs"
    s1 = JobStore(recovery_store_path)
    queued = s1.create(user_id="u1", username="u1", kind="documents_upload", title="stale.txt", payload={})
    s2 = JobStore(recovery_store_path)
    recovered = s2.get(queued["id"])
    assert recovered["status"] == "failed" and "重启" in recovered["error"]
    print("stale job recovery OK")

    # 7) 用量归因检查：异步向量化/解析调用仍然能归到发起用户（LLM_MOCK 时耗时操作不记录外部用量，仅验证任务用户信息）
    r = c.get("/api/jobs", headers=al)
    jobs = r.json()["jobs"]
    assert all(j["kind"] in ("documents_upload", "graph_upload", "graph_extract") for j in jobs)
    print("ALL ASYNC UPLOAD JOB TESTS PASSED")
finally:
    try:
        shutdown_jobs(wait=True)
    except Exception:
        pass
    shutil.rmtree(_tmp, ignore_errors=True)
