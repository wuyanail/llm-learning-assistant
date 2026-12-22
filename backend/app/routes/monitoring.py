"""平台监控与成本统计接口（仅唯一初始超级管理员可访问）。"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from app.auth import require_super_admin
from app.usage_store import get_usage_store

router = APIRouter()


@router.get("/admin/monitoring")
def platform_monitoring(request: Request, days: int = Query(default=30, ge=1, le=365)) -> dict:
    """调用量、Token 用量、估算成本、按场景/用户分布与最近调用记录。

    仅初始超级管理员（is_super_admin=True）可访问；普通管理员和普通用户均返回 403。
    days 控制区间统计、每日趋势和场景/用户分组的时间范围；all_time 始终为全部历史累计。
    """
    require_super_admin(request)
    return get_usage_store().summary(days)
