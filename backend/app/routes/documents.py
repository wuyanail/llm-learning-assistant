"""资料知识库：上传、抽取、分段、向量化、入库。"""
from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Request, UploadFile

from app.auth import current_user
from app.chunker import chunk_text
from app.config import get_settings
from app.embedding import get_embedder
from app.loader import SUPPORTED_EXTS, extract_text
from app.store import get_store

router = APIRouter()


@router.post("/documents/upload")
async def upload_document(request: Request, file: UploadFile = File(...)) -> dict:
    current_user(request)
    s = get_settings()
    ext = Path(file.filename or "").suffix.lower()
    if ext not in SUPPORTED_EXTS:
        raise HTTPException(status_code=400, detail=f"仅支持 {sorted(SUPPORTED_EXTS)} 文件")

    content = await file.read()
    raw_dir = s.ensure_dirs() / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    fpath = raw_dir / f"{uuid.uuid4().hex}{ext}"
    fpath.write_bytes(content)

    text = extract_text(fpath)
    chunks = chunk_text(text, s.chunk_size, s.chunk_overlap)
    if not chunks:
        raise HTTPException(status_code=422, detail="未能从文件中抽取到文本")

    embeddings = get_embedder().embed(chunks)
    ids = [f"{fpath.stem}-{i}" for i in range(len(chunks))]
    metadatas = [{"source": file.filename, "chunk": i, "path": str(fpath)} for i in range(len(chunks))]
    get_store().add(ids, embeddings, chunks, metadatas)

    return {"filename": file.filename, "chunks": len(chunks)}
