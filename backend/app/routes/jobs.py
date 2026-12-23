"""后台任务查询接口（当前用户隔离）。"""
from fastapi import APIRouter, HTTPException, Query, Request

from app.auth import current_user
from app.job_store import get_job_store

router = APIRouter()


@router.get("/jobs")
def list_jobs(
    request: Request,
    kind: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
) -> dict:
    user = current_user(request)
    return {"jobs": get_job_store().list_jobs(user.get("id") or "", kind=kind, limit=limit)}


@router.get("/jobs/{job_id}")
def get_job(job_id: str, request: Request) -> dict:
    user = current_user(request)
    job = get_job_store().get(job_id, user_id=user.get("id") or "")
    if not job:
        raise HTTPException(status_code=404, detail="后台任务不存在")
    return {"job": job}
