"""题目仓库接口：上传题目 PDF + 对应解析 PDF 导入、检索浏览、来源管理与统计。"""
from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile

from app.config import get_settings
from app.question_bank_store import get_question_bank_store
from app.question_importer import import_question_pair

router = APIRouter()


def _uploads_dir() -> Path:
    return get_settings().data_dir / "uploads" / "question_bank"


def _safe_filename(name: str) -> str:
    base = Path(name or "upload.pdf").name
    base = re.sub(r'[\\\\/:*?"<>|\x00-\x1f]', "_", base).strip() or "upload.pdf"
    return base[:160]


def _read_pdf(file: UploadFile, label: str) -> bytes:
    data = file.file.read()
    if not data:
        raise HTTPException(status_code=400, detail=f"{label}为空，请重新选择 PDF 文件")
    if b"%PDF" not in data[:2048]:
        raise HTTPException(status_code=400, detail=f"{label}不是有效的 PDF 文件")
    if len(data) > 120 * 1024 * 1024:
        raise HTTPException(status_code=400, detail=f"{label}超过 120MB 限制")
    return data


@router.get("/question-bank/stats")
def question_bank_stats() -> dict:
    store = get_question_bank_store()
    return {"stats": store.get_stats(), "sources": store.list_sources()}


@router.get("/question-bank/sources")
def question_bank_sources() -> dict:
    return {"sources": get_question_bank_store().list_sources()}


@router.get("/question-bank/questions")
def question_bank_questions(
    part_code: str | None = None,
    chapter: str | None = None,
    search: str | None = None,
    source_id: str | None = None,
    needs_review: bool | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> dict:
    return get_question_bank_store().list_questions(
        part_code=part_code or None,
        chapter_uid=chapter or None,
        search=search or None,
        source_id=source_id or None,
        needs_review=needs_review,
        page=page,
        page_size=page_size,
    )


@router.get("/question-bank/questions/{question_id}")
def question_bank_question_detail(question_id: str) -> dict:
    q = get_question_bank_store().get_question(question_id)
    if not q:
        raise HTTPException(status_code=404, detail="题目不存在")
    return {"question": q}


@router.post("/question-bank/import")
def question_bank_import(
    question_pdf: UploadFile = File(...),
    solution_pdf: UploadFile = File(...),
    title: str | None = Form(None),
    use_ai: bool = Form(True),
) -> dict:
    """上传题目 PDF 与对应解析 PDF，本地规则优先解析；AI 仅批量整理本地无法确定的异常题。"""
    store = get_question_bank_store()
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

    existing = store.find_source_by_fingerprint(fingerprint)
    if existing:
        return {
            "duplicate": True,
            "message": "同一对题目/解析 PDF 已经导入过，已直接复用题库中的记录，未重复解析、未调用 AI。",
            "source": existing,
            "report": existing.get("stats") or {},
            "stats": store.get_stats(),
        }

    uploads = _uploads_dir()
    uploads.mkdir(parents=True, exist_ok=True)
    prefix = uuid.uuid4().hex[:8]
    q_path = uploads / f"{prefix}_{q_name}"
    s_path = uploads / f"{prefix}_{s_name}"
    q_path.write_bytes(q_bytes)
    s_path.write_bytes(s_bytes)
    try:
        result = import_question_pair(
            q_path,
            s_path,
            question_filename=q_name,
            solution_filename=s_name,
            title=title,
            use_ai=bool(use_ai),
            store=store,
            settings=get_settings(),
            question_hash=q_hash,
            solution_hash=s_hash,
            fingerprint=fingerprint,
            question_path=str(q_path),
            solution_path=str(s_path),
        )
    except ValueError as e:
        q_path.unlink(missing_ok=True)
        s_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        q_path.unlink(missing_ok=True)
        s_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"识别或入库失败：{e}") from e

    return {
        "duplicate": False,
        "message": "题目 PDF 与解析 PDF 已完成识别整理并入库",
        "source": result["source"],
        "report": result["report"],
        "stats": store.get_stats(),
    }


@router.delete("/question-bank/sources/{source_id}")
def question_bank_delete_source(source_id: str) -> dict:
    store = get_question_bank_store()
    source = store.delete_source(source_id)
    if not source:
        raise HTTPException(status_code=404, detail="来源试卷不存在")
    # 清理本项目上传目录内的副本（不影响用户原始 PDF）
    uploads = _uploads_dir().resolve()
    for field in ("question_path", "solution_path"):
        raw = source.get(field)
        if not raw:
            continue
        try:
            p = Path(raw).resolve()
            if uploads in p.parents and p.is_file():
                p.unlink()
        except Exception:
            pass
    return {"deleted": source_id, "stats": store.get_stats(), "sources": store.list_sources()}
