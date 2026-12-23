"""异步上传/解析提交接口：立即返回 202 任务，耗时处理在后台线程池执行。"""
from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile

from app.auth import current_user
from app.config import get_settings
from app.job_store import enqueue_job
from app.loader import LEGACY_EXTS, SUPPORTED_EXTS
from app.routes.graph import ExtractRequest, _writable_directory_id
from app.routes.question_bank import _read_pdf, _safe_filename, _uploads_dir
from app.store import get_store

router = APIRouter()


@router.post("/graph/upload-async", status_code=202)
async def graph_upload_async(
    request: Request,
    file: UploadFile = File(...),
    directory_id: str | None = Form(None),
    use_ai: bool = Form(True),
    add_to_kb: bool = Form(True),
) -> dict:
    user = current_user(request)
    dir_id = _writable_directory_id(directory_id, user)
    filename = Path(file.filename or "上传资料").name
    ext = Path(filename).suffix.lower()
    if ext in LEGACY_EXTS:
        tip = ".docx" if ext == ".doc" else ".pptx"
        raise HTTPException(status_code=400, detail=f"暂不支持旧版 {ext} 二进制格式，请先在 Office / WPS 中另存为 {tip} 后再上传")
    if ext not in SUPPORTED_EXTS:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型 {ext or '（无扩展名）'}；支持 PDF、Word(.docx)、PPT(.pptx)、TXT、Markdown(.md)")
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="上传的文件内容为空")
    if len(content) > 60 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="文件超过 60MB 限制")
    s = get_settings()
    raw_dir = s.ensure_dirs() / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    fpath = raw_dir / f"{uuid.uuid4().hex}{ext}"
    fpath.write_bytes(content)
    try:
        job = enqueue_job(
            user=user, kind="graph_upload", title=filename,
            payload={
                "filepath": str(fpath), "filename": filename, "ext": ext,
                "directory_id": dir_id, "use_ai": bool(use_ai), "add_to_kb": bool(add_to_kb),
            },
            initial_message="已提交，等待后台解析并抽取知识点…",
        )
    except Exception as e:
        fpath.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"创建后台任务失败：{e}") from e
    return {"job": job, "job_id": job["id"], "status": job["status"], "message": "已提交后台任务，可继续操作或上传下一批文件"}


@router.post("/graph/extract-async", status_code=202)
def graph_extract_async(request: Request, req: ExtractRequest | None = None) -> dict:
    user = current_user(request)
    body = req or ExtractRequest()
    dir_id = _writable_directory_id(body.directory_id, user)
    chunks = get_store().list_chunks(body.source)
    if not chunks:
        detail = "知识库为空，请先在对话页上传课程资料" if not body.source else f"未找到资料「{body.source}」的文本片段"
        raise HTTPException(status_code=400, detail=detail)
    title = f"抽取：{body.source}" if body.source else "抽取：全部资料"
    job = enqueue_job(
        user=user, kind="graph_extract", title=title,
        payload={"source": body.source or None, "directory_id": dir_id},
        initial_message="已提交，等待后台抽取知识点与关系…",
    )
    return {"job": job, "job_id": job["id"], "status": job["status"], "message": "已提交后台任务，可继续操作"}


@router.post("/question-bank/import-async", status_code=202)
def question_bank_import_async(
    request: Request,
    question_pdf: UploadFile = File(...),
    solution_pdf: UploadFile = File(...),
    title: str | None = Form(None),
    use_ai: bool = Form(True),
) -> dict:
    user = current_user(request)
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    q_name = _safe_filename(question_pdf.filename or "题目.pdf")
    s_name = _safe_filename(solution_pdf.filename or "解析.pdf")
    for label, name in (("题目文件", q_name), ("解析文件", s_name)):
        if not name.lower().endswith(".pdf"):
            raise HTTPException(status_code=400, detail=f"{label}需为 .pdf 格式：{name}")
    q_bytes = _read_pdf(question_pdf, "题目 PDF")
    s_bytes = _read_pdf(solution_pdf, "解析 PDF")
    q_hash = hashlib.sha256(q_bytes).hexdigest()
    s_hash = hashlib.sha256(s_bytes).hexdigest()
    fingerprint = hashlib.sha256(f"{q_hash}:{s_hash}".encode()).hexdigest()
    uploads = _uploads_dir()
    uploads.mkdir(parents=True, exist_ok=True)
    prefix = uuid.uuid4().hex[:8]
    q_path = uploads / f"{prefix}_{q_name}"
    s_path = uploads / f"{prefix}_{s_name}"
    q_path.write_bytes(q_bytes)
    s_path.write_bytes(s_bytes)
    try:
        job = enqueue_job(
            user=user, kind="question_import", title=q_name,
            payload={
                "question_path": str(q_path), "solution_path": str(s_path),
                "question_filename": q_name, "solution_filename": s_name,
                "title": title, "use_ai": bool(use_ai),
                "question_hash": q_hash, "solution_hash": s_hash, "fingerprint": fingerprint,
            },
            initial_message="已提交，等待后台解析题目与解析 PDF…",
        )
    except Exception as e:
        q_path.unlink(missing_ok=True)
        s_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"创建后台任务失败：{e}") from e
    return {"job": job, "job_id": job["id"], "status": job["status"], "message": "已提交后台任务，可继续操作或选择下一批文件"}
