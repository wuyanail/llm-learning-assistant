"""题目仓库接口：上传题目 PDF + 对应解析 PDF 导入、检索浏览、来源管理与统计。"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.auth import current_user, require_admin
from app.config import get_settings
from app.question_bank_store import IMAGE_TARGETS, get_question_bank_store
from app.question_importer import import_question_pair
from app.redis_cache import cache_namespace, get_redis_cache

router = APIRouter()

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGES_PER_TARGET = 10
MAX_IMAGES_PER_QUESTION = 30


class QuestionContentRequest(BaseModel):
    stem: str = ""
    options: list[str] = []
    answer: str = "A"
    explanation: str = ""


class CreateQuestionRequest(QuestionContentRequest):
    part_code: str
    chapter_key: str = "1"
    chapter_title: str = ""


class SubmissionRequest(BaseModel):
    part_code: str
    chapter_key: str = "1"
    chapter_title: str = ""
    stem: str
    options: list[str] = []
    answer: str = "A"
    explanation: str = ""


class SubmissionReviewRequest(BaseModel):
    action: str  # approve | reject
    note: str = ""


class QuestionReviewRequest(BaseModel):
    needs_review: bool = False


def _uploads_dir() -> Path:
    return get_settings().data_dir / "uploads" / "question_bank"


def _images_dir() -> Path:
    return _uploads_dir() / "images"


def _detect_image(data: bytes) -> tuple[str, str] | None:
    """按文件魔数识别图片类型，返回 (扩展名, MIME)。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return ".gif", "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp", "image/webp"
    if data.startswith(b"BM"):
        return ".bmp", "image/bmp"
    return None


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
    cache = get_redis_cache()
    cache_key = f"{cache_namespace()}:qb:v1:{store.cache_version()}:stats"
    cached = cache.get_json(cache_key)
    if isinstance(cached, dict) and "stats" in cached and "sources" in cached:
        return cached
    data = {"stats": store.get_stats(), "sources": store.list_sources()}
    cache.set_json(cache_key, data, get_settings().redis_cache_ttl_seconds)
    return data


@router.get("/question-bank/sources")
def question_bank_sources() -> dict:
    store = get_question_bank_store()
    cache = get_redis_cache()
    cache_key = f"{cache_namespace()}:qb:v1:{store.cache_version()}:sources"
    cached = cache.get_json(cache_key)
    if isinstance(cached, dict) and "sources" in cached:
        return cached
    data = {"sources": store.list_sources()}
    cache.set_json(cache_key, data, get_settings().redis_cache_ttl_seconds)
    return data


@router.get("/question-bank/questions")
def question_bank_questions(
    request: Request,
    part_code: str | None = None,
    chapter: str | None = None,
    search: str | None = None,
    source_id: str | None = None,
    needs_review: bool | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> dict:
    user = current_user(request)
    store = get_question_bank_store()
    cache = get_redis_cache()
    role = "admin" if user.get("role") == "admin" else "user"
    params = {
        "part_code": part_code or None, "chapter": chapter or None, "search": search or None,
        "source_id": source_id or None, "needs_review": needs_review, "page": page, "page_size": page_size,
    }
    params_hash = hashlib.sha1(json.dumps(params, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    cache_key = f"{cache_namespace()}:qb:v1:{store.cache_version()}:list:{role}:{params_hash}"
    cached = cache.get_json(cache_key)
    if isinstance(cached, dict) and "items" in cached and "total" in cached:
        return cached
    result = store.list_questions(
        part_code=part_code or None,
        chapter_uid=chapter or None,
        search=search or None,
        source_id=source_id or None,
        needs_review=needs_review,
        page=page,
        page_size=page_size,
    )
    if user.get("role") != "admin":
        # 普通用户列表不直接返回答案/解析，需点击“展开答案及解析”后调用详情接口查看
        for item in result.get("items", []):
            item["answer"] = None
            item["explanation"] = ""
            item["answer_hidden"] = True
            images = item.get("images") or {}
            item["images"] = {k: v for k, v in images.items() if k != "explanation"}
    else:
        for item in result.get("items", []):
            item["answer_hidden"] = False
    cache.set_json(cache_key, result, get_settings().redis_cache_ttl_seconds)
    return result


@router.get("/question-bank/questions/{question_id}")
def question_bank_question_detail(question_id: str) -> dict:
    store = get_question_bank_store()
    cache = get_redis_cache()
    cache_key = f"{cache_namespace()}:qb:v1:{store.cache_version()}:detail:{question_id}"
    cached = cache.get_json(cache_key)
    if isinstance(cached, dict) and "question" in cached:
        return cached
    q = store.get_question(question_id)
    if not q:
        raise HTTPException(status_code=404, detail="题目不存在")
    data = {"question": q}
    cache.set_json(cache_key, data, get_settings().redis_cache_ttl_seconds)
    return data


@router.post("/question-bank/questions")
def question_bank_create_question(req: CreateQuestionRequest, request: Request) -> dict:
    """手动新增一道题目（仅管理员）。"""
    require_admin(request)
    store = get_question_bank_store()
    try:
        q = store.create_manual_question(req.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"question": q, "stats": store.get_stats(), "sources": store.list_sources()}


@router.put("/question-bank/questions/{question_id}")
def question_bank_update_question(question_id: str, req: QuestionContentRequest, request: Request) -> dict:
    """编辑已有题目内容（仅管理员）；图片通过独立附件接口管理。"""
    require_admin(request)
    store = get_question_bank_store()
    try:
        q = store.update_question_content(question_id, req.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not q:
        raise HTTPException(status_code=404, detail="题目不存在")
    return {"question": q, "stats": store.get_stats(), "sources": store.list_sources()}


@router.post("/question-bank/questions/{question_id}/review")
def question_bank_set_review(question_id: str, req: QuestionReviewRequest, request: Request) -> dict:
    """管理员：手动标记题目为已核对（清除需人工核对）或重新标记待核对。"""
    require_admin(request)
    store = get_question_bank_store()
    q = store.set_question_needs_review(question_id, req.needs_review)
    if not q:
        raise HTTPException(status_code=404, detail="题目不存在")
    return {"question": q, "stats": store.get_stats(), "sources": store.list_sources()}


@router.post("/question-bank/reviews/clear")
def question_bank_clear_reviews(request: Request) -> dict:
    """管理员：一键清除全部题目的「需人工核对」标记。"""
    require_admin(request)
    store = get_question_bank_store()
    cleared = store.clear_all_needs_review()
    return {"cleared_count": cleared, "stats": store.get_stats(), "sources": store.list_sources()}


@router.post("/question-bank/questions/{question_id}/images")
def question_bank_upload_images(
    question_id: str,
    request: Request,
    target: str = Form("stem"),
    files: list[UploadFile] = File(...),
) -> dict:
    """给题目的题干 / 选项 A-D / 解析上传图片附件（仅管理员，支持一次多张）。"""
    require_admin(request)
    store = get_question_bank_store()
    q = store.get_question(question_id)
    if not q:
        raise HTTPException(status_code=404, detail="题目不存在")
    if target not in IMAGE_TARGETS:
        raise HTTPException(status_code=400, detail="图片归属位置无效（仅支持 stem / option:A-D / explanation）")
    if not files:
        raise HTTPException(status_code=400, detail="请选择至少一张图片")
    existing = store.get_question_images_grouped(question_id)
    total_existing = sum(len(v) for v in existing.values())
    target_existing = len(existing.get(target, []))
    if total_existing + len(files) > MAX_IMAGES_PER_QUESTION:
        raise HTTPException(status_code=400, detail=f"单题图片总数不能超过 {MAX_IMAGES_PER_QUESTION} 张")
    if target_existing + len(files) > MAX_IMAGES_PER_TARGET:
        raise HTTPException(status_code=400, detail=f"同一位置最多上传 {MAX_IMAGES_PER_TARGET} 张图片")

    prepared = []
    for f in files:
        data = f.file.read()
        if not data:
            raise HTTPException(status_code=400, detail=f"图片 {f.filename or ''} 为空")
        if len(data) > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=400, detail=f"图片 {f.filename or ''} 超过 8MB 限制")
        detected = _detect_image(data)
        if not detected:
            raise HTTPException(status_code=400, detail=f"文件 {f.filename or ''} 不是支持的图片格式（PNG/JPG/WEBP/GIF/BMP）")
        ext, mime = detected
        original = _safe_filename(f.filename or f"image{ext}")
        prepared.append((original, data, ext, mime))

    images_dir = _images_dir()
    images_dir.mkdir(parents=True, exist_ok=True)
    saved_paths: list[Path] = []
    uploaded: list[dict] = []
    try:
        for original, data, ext, mime in prepared:
            stored_name = f"{uuid.uuid4().hex}{ext}"
            path = images_dir / stored_name
            path.write_bytes(data)
            saved_paths.append(path)
            img = store.add_image(question_id, target, stored_name, original, mime, len(data))
            if img:
                uploaded.append(img)
    except Exception as e:
        for p in saved_paths:
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass
        raise HTTPException(status_code=500, detail=f"保存图片失败：{e}") from e
    updated = store.get_question(question_id)
    return {"uploaded": uploaded, "question": updated, "images": updated.get("images", {}) if updated else {}, "stats": store.get_stats(), "sources": store.list_sources()}


@router.get("/question-bank/images/{image_id}")
def question_bank_get_image(image_id: str):
    store = get_question_bank_store()
    row = store.get_image(image_id)
    if not row:
        raise HTTPException(status_code=404, detail="图片不存在")
    images_dir = _images_dir().resolve()
    path = (images_dir / row["stored_name"]).resolve()
    if images_dir not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="图片文件不存在")
    return FileResponse(str(path), media_type=row.get("mime_type") or "application/octet-stream")


@router.delete("/question-bank/images/{image_id}")
def question_bank_delete_image(image_id: str, request: Request) -> dict:
    require_admin(request)
    store = get_question_bank_store()
    row = store.get_image(image_id)
    if not row:
        raise HTTPException(status_code=404, detail="图片不存在")
    question_id = row["question_id"]
    store.delete_image(image_id)
    try:
        images_dir = _images_dir().resolve()
        path = (images_dir / row["stored_name"]).resolve()
        if images_dir in path.parents and path.is_file():
            path.unlink(missing_ok=True)
    except Exception:
        pass
    return {"deleted": image_id, "question": store.get_question(question_id), "stats": store.get_stats(), "sources": store.list_sources()}


@router.post("/question-bank/import")
def question_bank_import(
    request: Request,
    question_pdf: UploadFile = File(...),
    solution_pdf: UploadFile = File(...),
    title: str | None = Form(None),
    use_ai: bool = Form(True),
) -> dict:
    """上传题目 PDF 与对应解析 PDF（仅管理员）；AI 仅批量整理本地无法确定的异常题。"""
    require_admin(request)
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
def question_bank_delete_source(source_id: str, request: Request) -> dict:
    require_admin(request)
    store = get_question_bank_store()
    image_files = store.list_source_image_files(source_id)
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
    images_dir = _images_dir().resolve()
    for name in image_files:
        try:
            p = (images_dir / name).resolve()
            if images_dir in p.parents and p.is_file():
                p.unlink()
        except Exception:
            pass
    return {"deleted": source_id, "stats": store.get_stats(), "sources": store.list_sources()}


# ------------------------------------------------------------------ 用户题目提交 / 管理员审核
@router.post("/question-bank/submissions")
def question_bank_submit(req: SubmissionRequest, request: Request) -> dict:
    """普通用户申请提交题目，进入待管理员审核队列；不可直接创建题库题目。"""
    user = current_user(request)
    store = get_question_bank_store()
    try:
        sub = store.create_submission(user, req.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"submission": sub, "message": "题目已提交，等待管理员审核"}


@router.get("/question-bank/submissions/mine")
def question_bank_my_submissions(request: Request) -> dict:
    user = current_user(request)
    return {"submissions": get_question_bank_store().list_submissions(user_id=user["id"])}


@router.get("/question-bank/submissions")
def question_bank_admin_submissions(request: Request, status: str | None = Query(default=None)) -> dict:
    require_admin(request)
    return {"submissions": get_question_bank_store().list_submissions(status=(status or None))}


@router.post("/question-bank/submissions/{submission_id}/review")
def question_bank_review_submission(submission_id: str, req: SubmissionReviewRequest, request: Request) -> dict:
    admin = require_admin(request)
    store = get_question_bank_store()
    try:
        result = store.review_submission(submission_id, req.action, req.note, admin.get("username") or "admin")
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {
        "submission": result["submission"],
        "question": result["question"],
        "stats": store.get_stats(),
        "sources": store.list_sources(),
    }
