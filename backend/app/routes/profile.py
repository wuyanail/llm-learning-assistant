"""个人信息页：刷题量与打卡天数热力图统计数据。"""
from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Request

from app.auth import current_user
from app.exam_store import get_exam_store

router = APIRouter()


@router.get("/profile/activity")
def profile_activity(request: Request) -> dict:
    """当前用户的刷题量/打卡热力图。

    数据来源：已提交的模拟考试。
    - 刷题量 = 每次已提交试卷中实际填写了答案的题目数量（同一天多次提交累加）；
    - 打卡天数 = 有提交记录的日期数（即使当天作答 0 题，提交试卷也计为打卡日）。
    管理员沿用考试历史权限，额外包含升级前 user_id 为空的遗留记录；普通用户仅统计自己的。
    """
    user = current_user(request)
    include_legacy = user.get("role") == "admin"
    records = get_exam_store().submitted_practice(user["id"], include_legacy=include_legacy)

    daily_questions: dict[date, int] = {}
    checkin_dates: set[date] = set()
    for rec in records:
        try:
            d = date.fromisoformat(rec["date"])
        except (TypeError, ValueError):
            continue
        checkin_dates.add(d)
        daily_questions[d] = daily_questions.get(d, 0) + int(rec.get("answered") or 0)

    today = date.today()
    range_start = today - timedelta(days=364)
    # 热力图列以周日为第一行，第一列从包含 range_start 的那一周的周日开始
    grid_start = range_start - timedelta(days=(range_start.weekday() + 1) % 7)

    days: list[dict] = []
    cur = grid_start
    while cur <= today:
        days.append(
            {
                "date": cur.isoformat(),
                "weekday": (cur.weekday() + 1) % 7,  # 0=周日 ... 6=周六（与 GitHub/日历列一致）
                "questions": daily_questions.get(cur, 0),
                "checked_in": cur in checkin_dates,
            }
        )
        cur += timedelta(days=1)

    def streak(anchor: date) -> int:
        n = 0
        d = anchor
        while d in checkin_dates:
            n += 1
            d -= timedelta(days=1)
        return n

    current_streak = streak(today)
    if current_streak == 0:
        current_streak = streak(today - timedelta(days=1))

    longest_streak = 0
    run = 0
    prev: date | None = None
    for d in sorted(checkin_dates):
        if prev is not None and d == prev + timedelta(days=1):
            run += 1
        else:
            run = 1
        longest_streak = max(longest_streak, run)
        prev = d

    return {
        "today": today.isoformat(),
        "start_date": grid_start.isoformat(),
        "end_date": today.isoformat(),
        "total_questions": sum(daily_questions.values()),
        "checkin_days": len(checkin_dates),
        "current_streak": current_streak,
        "longest_streak": longest_streak,
        "range_questions": sum(d["questions"] for d in days),
        "range_checkin_days": sum(1 for d in days if d["checked_in"]),
        "record_count": len(records),
        "source": "exam_submissions",
        "days": days,
    }
