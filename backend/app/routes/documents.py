"""资料知识库：上传、抽取、分段、向量化、入库（支持同步兼容接口与异步后台任务）。"""
from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Request, UploadFile

from app.auth import current_user
from app.chunker import chunk_text
from app.config import get_settings
from app.embedding import get_embedder
from app.job_store import enqueue_job
from app.loader import SUPPORTED_EXTS, extract_text
from app.store import get_store

router = APIRouter()


def _process_document_file(fpath: Path, filename: str, progress: Callable[[int, str], None] | None = None) -> dict:
    """同步或后台任务共用的资料处理核心：解析文本 → 分段 → 向量化 → 写入向量库。"""
    def tick(value: int, message: str) -> None:
        if progress:
            progress(value, message)

    s = get_settings()
    tick(15, "正在解析文件文本…")
    text = extract_text(fpath)
    tick(35, "正在切分文本片段…")
    chunks = chunk_text(text, s.chunk_size, s.chunk_overlap)
    if not chunks:
        raise ValueError("未能从文件中抽取到文本")
    tick(50, f"正在向量化 {len(chunks)} 个文本片段…")
    embeddings = get_embedder().embed(chunks)
    ids = [f"{fpath.stem}-{i}" for i in range(len(chunks))]
    metadatas = [{"source": filename, "chunk": i, "path": str(fpath)} for i in range(len(chunks))]
    tick(92, "正在写入课程资料知识库…")
    get_store().add(ids, embeddings, chunks, metadatas)
    return {"filename": filename, "chunks": len(chunks)}


@router.post("/documents/upload")
async def upload_document(request: Request, file: UploadFile = File(...)) -> dict:
    """同步上传（保留旧接口兼容测试/脚本）；页面使用 /documents/upload-async。"""
    current_user(request)
    s = get_settings()
    filename = file.filename or "未命名文件"
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTS:
        raise HTTPException(status_code=400, detail=f"仅支持 {sorted(SUPPORTED_EXTS)} 文件")
    content = await file.read()
    raw_dir = s.ensure_dirs() / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    fpath = raw_dir / f"{uuid.uuid4().hex}{ext}"
    fpath.write_bytes(content)
    try:
        return _process_document_file(fpath, filename)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"文件解析或入库失败：{e}") from e


@router.post("/documents/upload-async", status_code=202)
async def upload_document_async(request: Request, file: UploadFile = File(...)) -> dict:
    """异步上传资料：只校验并保存文件，立即返回任务；解析/向量化在后台进行，可继续操作或上传下一批。"""
    user = current_user(request)
    s = get_settings()
    filename = file.filename or "未命名文件"
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTS:
        raise HTTPException(status_code=400, detail=f"仅支持 {sorted(SUPPORTED_EXTS)} 文件")
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="上传的文件内容为空")
    raw_dir = s.ensure_dirs() / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    fpath = raw_dir / f"{uuid.uuid4().hex}{ext}"
    fpath.write_bytes(content)
    try:
        job = enqueue_job(
            user=user, kind="documents_upload", title=filename,
            payload={"filepath": str(fpath), "filename": filename},
            initial_message="已提交，等待后台解析与向量化…",
        )
    except Exception as e:
        fpath.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"创建后台任务失败：{e}") from e
    return {"job": job, "job_id": job["id"], "status": job["status"], "message": "已提交后台任务，可继续操作或上传下一批文件"}
