# -*- coding: utf-8 -*-
"""知识图谱上传资料测试：PDF/DOCX/PPTX/TXT/MD 解析、主要知识点抽取、目录内去重、目录隔离、AI 模式合并。

在 backend 目录下运行：  ..\\.venv\\Scripts\\python.exe graph_upload_smoke_test.py
使用独立临时数据目录，不会读写真实知识图谱与知识库。
"""
import io
import os
import shutil
import sys
import uuid
import zipfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_tmp = Path(__file__).resolve().parent / "_test_tmp" / ("graph_upload_" + uuid.uuid4().hex[:8])
os.environ["DATA_DIR"] = str(_tmp)
os.environ["STORE_DIR"] = str(_tmp / "store")
os.environ["LLM_MOCK"] = "true"
os.environ["AUTH_REQUIRED"] = "false"
os.environ["EMBEDDING_MOCK"] = "true"

from docx import Document
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, DecodedStreamObject, NameObject

from app.loader import SUPPORTED_EXTS, extract_text
from app.main import app

client = TestClient(app)


def make_docx(path: Path):
    doc = Document()
    doc.add_heading("第1章 机器学习基础", level=1)
    doc.add_paragraph("机器学习是让计算机从数据中学习规律的方法。")
    doc.add_paragraph("监督学习是一种使用带标签数据训练模型的范式。")
    doc.add_paragraph("深度学习是机器学习的一个分支，它使用多层神经网络。")
    doc.add_paragraph("神经网络由神经元、权重和激活函数组成。")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "卷积神经网络"
    table.cell(0, 1).text = "一种专门处理图像的神经网络"
    table.cell(1, 0).text = "循环神经网络"
    table.cell(1, 1).text = "用于处理序列数据的神经网络"
    doc.sections[0].header.paragraphs[0].text = "机器学习课程讲义"
    doc.save(path)


def make_pptx(path: Path):
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    p = "http://schemas.openxmlformats.org/presentationml/2006/main"
    slides = [
        ["第2章 数据库基础", "数据库系统是管理数据的系统。", "关系模型是一种用二维表描述数据的方法。"],
        ["SQL 是结构化查询语言。", "数据库系统包含关系模型和SQL。", "索引是加速查询的数据结构。"],
    ]

    def slide_xml(paragraphs):
        body = "".join(f"<p:sp><p:txBody><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:txBody></p:sp>" for t in paragraphs)
        return f'<?xml version="1.0" encoding="UTF-8"?><p:sld xmlns:a="{a}" xmlns:p="{p}"><p:cSld><p:spTree>{body}</p:spTree></p:cSld></p:sld>'

    with zipfile.ZipFile(path, "w") as zf:
        for i, paras in enumerate(slides, 1):
            zf.writestr(f"ppt/slides/slide{i}.xml", slide_xml(paras))
    return slides


def make_pdf(path: Path):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
    font_ref = writer._add_object(font)
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})})
    stream = DecodedStreamObject()
    # 简单英文定义句，便于规则抽取也能识别一个主要知识点
    stream.set_data(b"BT /F1 12 Tf 72 720 Td (Machine Learning is a method for computers to learn patterns from data.) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    with path.open("wb") as f:
        writer.write(f)


def upload(name: str, data: bytes, dir_id: str, mime: str, use_ai: str = "true"):
    return client.post(
        "/api/graph/upload",
        data={"directory_id": dir_id, "use_ai": use_ai, "add_to_kb": "true"},
        files={"file": (name, data, mime)},
    )


try:
    initial = client.get("/api/graph").json()
    assert initial["nodes"] == [] and initial["directory_id"]
    default_id = initial["directory_id"]
    r = client.post("/api/graph/directories", json={"name": "课件导入测试"})
    assert r.status_code == 200, r.text
    dir2 = r.json()["directory_id"]
    print("directories:", [(d["id"], d["name"]) for d in r.json()["directories"]])

    # 0) loader 支持范围 + 空文件/不支持格式提示
    assert {".pdf", ".docx", ".pptx", ".txt", ".md", ".markdown"}.issubset(SUPPORTED_EXTS)
    r = upload("bad.exe", b"hello", default_id, "application/octet-stream")
    assert r.status_code == 400 and "不支持的文件类型" in r.json()["detail"]
    r = upload("old.doc", b"hello", default_id, "application/msword")
    assert r.status_code == 400 and ".docx" in r.json()["detail"]
    r = upload("old.ppt", b"hello", default_id, "application/vnd.ms-powerpoint")
    assert r.status_code == 400 and ".pptx" in r.json()["detail"]
    r = upload("empty.txt", b"", default_id, "text/plain")
    assert r.status_code == 400 and "为空" in r.json()["detail"]

    # 1) 上传 DOCX：解析段落 + 表格 + 页眉，抽取知识点（离线规则），并写入资料知识库
    docx_path = _tmp / "机器学习课件.docx"
    make_docx(docx_path)
    docx_text = extract_text(docx_path)
    print("docx extracted chars:", len(docx_text), "has table:", "卷积神经网络" in docx_text, "has header:", "机器学习课程讲义" in docx_text)
    assert "机器学习是" in docx_text and "卷积神经网络" in docx_text and "循环神经网络" in docx_text and "机器学习课程讲义" in docx_text
    r = upload(docx_path.name, docx_path.read_bytes(), default_id, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    assert r.status_code == 200, r.text
    g = r.json()
    print("DOCX upload:", "mode", g["mode"], "created", g["created_nodes"], g["created_edges"], "duplicates", g["duplicate_nodes"], "uploaded", g["uploaded"])
    assert g["mode"] == "rule" and g["created_nodes"] >= 5 and g["created_edges"] >= 2
    assert g["uploaded"]["filename"] == docx_path.name and g["uploaded"]["ext"] == ".docx" and g["uploaded"]["kb_stored"] is True and g["uploaded"]["chunks"] > 0
    names = {n["name"] for n in g["nodes"]}
    # 段落中的定义句由规则抽取为知识点；表格/页眉文本已在上一步确认进入解析内容（AI 模式下同样可识别）
    for expected in ("机器学习", "监督学习", "深度学习", "神经网络"):
        assert expected in names, f"missing {expected}: {names}"
    assert all(n["directory_id"] == default_id for n in g["nodes"])
    assert any(d["source"] == docx_path.name for d in g["documents"])
    assert any(n["source"] == docx_path.name for n in g["nodes"])
    base_node_count = len(g["nodes"])
    base_edge_count = len(g["edges"])
    print("DOCX nodes:", base_node_count, "edges:", base_edge_count)

    # 2) 同一 DOCX 再上传到当前目录：不新增重复知识点/关系
    r = upload(docx_path.name, docx_path.read_bytes(), default_id, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    assert r.status_code == 200, r.text
    again = r.json()
    print("DOCX re-upload:", "created", again["created_nodes"], again["created_edges"], "duplicates", again["duplicate_nodes"], again["duplicate_node_names"])
    assert again["created_nodes"] == 0 and again["created_edges"] == 0 and again["duplicate_nodes"] >= 5
    assert len(again["nodes"]) == base_node_count and len(again["edges"]) == base_edge_count
    # 目录中规范化名称唯一
    def norm(s):
        return " ".join(s.split()).strip().casefold()
    assert len({norm(n["name"]) for n in again["nodes"]}) == len(again["nodes"])

    # 3) 不同写法别名（全角括号/简称括注）不应在当前目录重复：机器学习（ML）→ 已有「机器学习」
    variant = "机器学习（ML）是让计算机从数据中学习规律的方法。\n模型评估是衡量模型性能的方法。\n模型评估用于检验模型的泛化能力。\n".encode("utf-8")
    r = upload("别名测试.txt", variant, default_id, "text/plain")
    assert r.status_code == 200, r.text
    v = r.json()
    print("alias txt upload:", "created", v["created_nodes"], "duplicates", v["duplicate_nodes"], v["duplicate_node_names"])
    names_after = [n["name"] for n in v["nodes"]]
    assert "机器学习（ML）" not in names_after and "模型评估" in names_after
    assert any("机器学习" == n for n in v["duplicate_node_names"])
    assert len(v["nodes"]) == base_node_count + 1

    # 4) 上传 PPTX：逐页提取文本框（含第 2 页、SQL、索引等），规则抽取主要知识点
    pptx_path = _tmp / "数据库课件.pptx"
    make_pptx(pptx_path)
    pptx_text = extract_text(pptx_path)
    print("pptx extracted:", repr(pptx_text[:160]))
    assert "第 1 页" in pptx_text and "第 2 页" in pptx_text and "SQL 是结构化查询语言" in pptx_text and "索引是加速查询的数据结构" in pptx_text
    r = upload(pptx_path.name, pptx_path.read_bytes(), default_id, "application/vnd.openxmlformats-officedocument.presentationml.presentation")
    assert r.status_code == 200, r.text
    p = r.json()
    print("PPTX upload:", "mode", p["mode"], "created", p["created_nodes"], p["created_edges"], "uploaded", p["uploaded"])
    assert p["uploaded"]["ext"] == ".pptx" and p["uploaded"]["characters"] > 20
    pnames = {n["name"] for n in p["nodes"]}
    assert any("数据库" in n for n in pnames) and any("模型" in n or "SQL" in n for n in pnames) and any("索引" in n for n in pnames), pnames
    assert p["created_nodes"] >= 2

    # 5) 上传 PDF（文本层）与 Markdown
    pdf_path = _tmp / "ml.pdf"
    make_pdf(pdf_path)
    pdf_text = extract_text(pdf_path)
    print("pdf extracted:", repr(pdf_text[:120]))
    assert "Machine Learning" in pdf_text and "learn patterns" in pdf_text
    r = upload(pdf_path.name, pdf_path.read_bytes(), dir2, "application/pdf")
    assert r.status_code == 200, r.text
    pdf_res = r.json()
    print("PDF upload into another directory:", "created", pdf_res["created_nodes"], "nodes", [n["name"] for n in pdf_res["nodes"]])
    assert pdf_res["uploaded"]["ext"] == ".pdf" and pdf_res["created_nodes"] >= 1
    assert any("Machine Learning" in n["name"] for n in pdf_res["nodes"])

    md_text = "# 操作系统\n进程是程序的一次执行过程。\n线程是进程内的执行单元。\n进程包含线程。\n".encode("utf-8")
    r = upload("os.md", md_text, dir2, "text/markdown")
    assert r.status_code == 200, r.text
    md_res = r.json()
    print("MD upload:", "created", md_res["created_nodes"], [n["name"] for n in md_res["nodes"]])
    assert any(n["name"] == "操作系统" for n in md_res["nodes"]) and any(n["name"] == "进程" for n in md_res["nodes"])
    # 目录隔离：默认目录没有「操作系统」，另一个目录可以独立拥有
    default_after = client.get("/api/graph", params={"directory_id": default_id}).json()
    assert all(n["name"] != "操作系统" for n in default_after["nodes"])
    assert any(n["name"] == "操作系统" for n in md_res["nodes"])

    # 6) 模拟大模型识别：AI 返回重复/别名候选，合并阶段在当前目录去重；edges 可引用已有节点
    r = client.post("/api/graph/directories", json={"name": "AI 识别测试"})
    assert r.status_code == 200
    dir3 = r.json()["directory_id"]
    r = client.post("/api/graph/nodes", json={"name": "机器学习", "description": "", "category": "概念", "directory_id": dir3})
    assert r.status_code == 200, r.text
    old_node_id = r.json()["node"]["id"]

    import app.graph_extract as ge
    old_enabled, old_chat = ge.llm_enabled, ge.chat_complete

    def fake_enabled(settings=None):
        return True

    def fake_chat(messages, settings=None, temperature=0, **kwargs):
        # 断言调用方把当前目录已有知识点提示给模型，并聚焦主要知识点
        user_msg = next(m["content"] for m in messages if m["role"] == "user")
        assert "当前目录已有知识点" in user_msg and "机器学习" in user_msg
        system_msg = next(m["content"] for m in messages if m["role"] == "system")
        assert "主要知识点" in system_msg and "重复" in system_msg and "同义词" in system_msg
        import json
        return json.dumps({
            "nodes": [
                {"name": "机器学习（ML）", "description": "已有概念的另一写法", "category": "概念"},
                {"name": "Transformer", "description": "基于自注意力机制的模型架构", "category": "模型"},
                {"name": "Transformer", "description": "重复候选应只保留一个", "category": "模型"},
            ],
            "edges": [
                {"source": "Transformer", "target": "机器学习", "relation": "基于"},
                {"source": "Transformer", "target": "Transformer", "relation": "相关"},
            ],
        }, ensure_ascii=False)

    ge.llm_enabled = fake_enabled
    ge.chat_complete = fake_chat
    try:
        ai_txt = "Transformer 是一种基于注意力机制的模型架构，也是当前大模型的核心结构。".encode("utf-8")
        r = upload("AI主要知识点.txt", ai_txt, dir3, "text/plain")
        assert r.status_code == 200, r.text
        ai = r.json()
        print("AI upload:", "mode", ai["mode"], "created", ai["created_nodes"], ai["created_edges"], "duplicates", ai["duplicate_nodes"], ai["duplicate_node_names"])
        assert ai["mode"] == "llm" and ai["created_nodes"] == 1 and ai["created_edges"] == 1
        assert ai["duplicate_nodes"] >= 1 and "机器学习" in ai["duplicate_node_names"]
        ai_names = [n["name"] for n in ai["nodes"]]
        assert ai_names.count("Transformer") == 1 and "机器学习" in ai_names and "机器学习（ML）" not in ai_names
        assert len({norm(n) for n in ai_names}) == len(ai_names)
        ml_node = next(n for n in ai["nodes"] if n["name"] == "机器学习")
        assert ml_node["id"] == old_node_id  # 复用已有节点，未新建重复节点
        tr_node = next(n for n in ai["nodes"] if n["name"] == "Transformer")
        assert any(e["source_id"] == tr_node["id"] and e["target_id"] == ml_node["id"] and e["relation"] == "基于" for e in ai["edges"])
    finally:
        ge.llm_enabled, ge.chat_complete = old_enabled, old_chat

    print("ALL GRAPH UPLOAD TESTS PASSED")
finally:
    shutil.rmtree(_tmp, ignore_errors=True)
