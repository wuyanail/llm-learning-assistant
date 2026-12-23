"""后台任务处理器：把原本同步执行的耗时逻辑迁移到线程池。"""
from __future__ import annotations

import threading
from pathlib import Path

from fastapi import HTTPException

from app.chunker import chunk_text
from app.config import get_settings
from app.embedding import get_embedder
from app.graph_extract import extract_graph
from app.graph_merge import merge_extracted_graph
from app.graph_store import get_graph_store
from app.loader import extract_text
from app.store import get_store

_question_import_lock = threading.Lock()


def handle_documents_upload(payload: dict, user: dict, progress) -> dict:
    from app.routes.documents import _process_document_file
    fpath = Path(payload["filepath"])
    filename = payload.get("filename") or fpath.name
    try:
        return _process_document_file(fpath, filename, progress)
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"文件解析或入库失败：{e}") from e


def handle_graph_extract(payload: dict, user: dict, progress) -> dict:
    from app.routes.graph import _find_directory
    dir_id = payload["directory_id"]
    _find_directory(dir_id, user, for_write=True)
    source = payload.get("source")
    chunks = get_store().list_chunks(source)
    if not chunks:
        detail = "知识库为空，请先在对话页上传课程资料" if not source else f"未找到资料「{source}」的文本片段"
        raise HTTPException(status_code=400, detail=detail)
    progress(20, "正在准备资料文本…")
    text = "\n".join(c["document"] for c in chunks)
    gs = get_graph_store()
    existing_names = [n["name"] for n in gs.snapshot(dir_id)["nodes"]]
    progress(35, "正在使用 AI 抽取知识点与关系…")
    result = extract_graph(text, get_settings(), existing_names=existing_names)
    if not result["nodes"] and not result["edges"]:
        raise HTTPException(status_code=422, detail="未能从资料中抽取到知识点，请尝试上传更规范的课程资料或手动添加")
    progress(85, "正在去重合并到当前目录…")
    merge_stats = merge_extracted_graph(gs, dir_id, result, source or "课程资料")
    return {
        "directory_id": dir_id,
        "mode": result.get("mode", "rule"),
        "created_nodes": merge_stats.get("created_nodes", 0),
        "created_edges": merge_stats.get("created_edges", 0),
        "duplicate_nodes": merge_stats.get("duplicate_nodes", 0),
        "skipped_edges": merge_stats.get("skipped_edges", 0),
    }


def handle_graph_upload(payload: dict, user: dict, progress) -> dict:
    from app.routes.graph import _find_directory
    dir_id = payload["directory_id"]
    _find_directory(dir_id, user, for_write=True)
    fpath = Path(payload["filepath"])
    filename = payload.get("filename") or fpath.name
    ext = payload.get("ext") or fpath.suffix.lower()
    use_ai = bool(payload.get("use_ai", True))
    add_to_kb = bool(payload.get("add_to_kb", True))
    s = get_settings()
    gs = get_graph_store()

    progress(10, "正在解析上传文件…")
    try:
        text = extract_text(fpath)
    except ValueError as e:
        fpath.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        fpath.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"文件解析失败：{e}") from e
    if not text.strip():
        fpath.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail="未能从文件中抽取到文本，请确认文件不是纯图片扫描件且内容不为空")

    chunks_count = 0
    kb_error: str | None = None
    if add_to_kb:
        progress(25, "正在切分并向量化课程资料…")
        try:
            chunks = chunk_text(text, s.chunk_size, s.chunk_overlap)
            if chunks:
                embeddings = get_embedder().embed(chunks)
                ids = [f"{fpath.stem}-{i}" for i in range(len(chunks))]
                metadatas = [{"source": filename, "chunk": i, "path": str(fpath)} for i in range(len(chunks))]
                get_store().add(ids, embeddings, chunks, metadatas)
                chunks_count = len(chunks)
        except Exception as e:
            kb_error = f"资料已解析，但写入课程资料知识库失败：{e}"

    progress(45, "正在使用 AI 识别主要知识点与关系…")
    existing_names = [n["name"] for n in gs.snapshot(dir_id)["nodes"]]
    result = extract_graph(text, s, existing_names=existing_names, use_ai=use_ai)
    if not result["nodes"] and not result["edges"]:
        raise HTTPException(status_code=422, detail="未能从文件中提取到主要知识点，请尝试内容更丰富的资料或手动添加知识点")
    progress(85, "正在去重合并到当前目录…")
    merge_stats = merge_extracted_graph(gs, dir_id, result, filename)
    payload_dict = {
        "directory_id": dir_id,
        "mode": result.get("mode", "rule"),
        "created_nodes": merge_stats.get("created_nodes", 0),
        "created_edges": merge_stats.get("created_edges", 0),
        "duplicate_nodes": merge_stats.get("duplicate_nodes", 0),
        "skipped_edges": merge_stats.get("skipped_edges", 0),
        "uploaded": {
            "filename": filename, "ext": ext, "characters": len(text),
            "chunks": chunks_count, "kb_stored": chunks_count > 0, "kb_error": kb_error,
        },
    }
    return payload_dict


def handle_question_import(payload: dict, user: dict, progress) -> dict:
    from app.question_bank_store import get_question_bank_store
    from app.question_importer import import_question_pair
    q_path = Path(payload["question_path"])
    s_path = Path(payload["solution_path"])
    q_name = payload.get("question_filename") or q_path.name
    s_name = payload.get("solution_filename") or s_path.name
    store = get_question_bank_store()
    with _question_import_lock:
        existing = store.find_source_by_fingerprint(payload.get("fingerprint") or "") if payload.get("fingerprint") else None
        if existing:
            q_path.unlink(missing_ok=True)
            s_path.unlink(missing_ok=True)
            return {
                "duplicate": True,
                "message": "同一对题目/解析 PDF 已经导入过，已直接复用题库中的记录，未重复解析、未调用 AI。",
                "source": existing, "report": existing.get("stats") or {}, "stats": store.get_stats(),
            }
        progress(20, "正在解析题目册与解析册 PDF（逐页提取文本）…")
        try:
            result = import_question_pair(
                q_path, s_path,
                question_filename=q_name, solution_filename=s_name,
                title=payload.get("title"), use_ai=bool(payload.get("use_ai", True)),
                store=store, settings=get_settings(),
                question_hash=payload.get("question_hash") or "",
                solution_hash=payload.get("solution_hash") or "",
                fingerprint=payload.get("fingerprint") or "",
                question_path=str(q_path), solution_path=str(s_path),
            )
        except ValueError as e:
            q_path.unlink(missing_ok=True)
            s_path.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            q_path.unlink(missing_ok=True)
            s_path.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=f"识别或入库失败：{e}") from e
        progress(95, "正在保存题目与来源信息…")
        return {
            "duplicate": False,
            "message": "题目 PDF 与解析 PDF 已完成识别整理并入库",
            "source": result["source"], "report": result["report"], "stats": store.get_stats(),
        }


HANDLERS = {
    "documents_upload": handle_documents_upload,
    "graph_upload": handle_graph_upload,
    "graph_extract": handle_graph_extract,
    "question_import": handle_question_import,
}
