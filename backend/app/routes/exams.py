"""模拟考试接口：配置选项、AI 组卷、限时开始、答题进度、自动判分与历史。"""
from __future__ import annotations

import math
import time
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.auth import current_user
from app.config import get_settings
from app.exam_grader import grade_exam
from app.exam_generator import (
    EXAM_DIFFICULTIES,
    duration_config,
    exam_options_config,
    generate_bank_exam_questions,
    generate_exam_questions,
)
from app.exam_store import get_exam_store
from app.graph_store import get_graph_store
from app.question_bank_store import get_question_bank_store

router = APIRouter()


# ------------------------------------------------------------------ 请求模型
class GenerateExamRequest(BaseModel):
    scope: str = "directory"  # manual | directory | global | bank_random | bank_category
    difficulty: str = "medium"  # easy | medium | hard
    duration_minutes: int = 60
    directory_id: str | None = None
    knowledge_point_ids: list[str] | None = None
    # 题目仓库组卷（scope 为 bank_random / bank_category 时使用）
    bank_part_code: str | None = None  # 科目分类：ds / co / os / cn
    bank_chapter: str | None = None  # 可选：具体章节，如 ds:7；留空表示整个科目分类


class AnswersRequest(BaseModel):
    answers: dict[str, str] = {}


class SubmitExamRequest(BaseModel):
    answers: dict[str, str] | None = None
    auto: bool = False


# ------------------------------------------------------------------ 辅助
def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def _remaining_seconds(exam: dict) -> int:
    if exam["status"] == "ready":
        return int(exam["duration_minutes"]) * 60
    if exam["status"] == "active" and exam.get("deadline_ts"):
        return max(0, int(math.ceil(float(exam["deadline_ts"]) - time.time())))
    return 0


def _sanitize_question(q: dict) -> dict:
    """作答阶段下发给前端的题目：隐藏答案、解析与评分参考。"""
    base = {
        "id": q["id"],
        "index": q["index"],
        "type": q["type"],
        "stem": q["stem"],
        "score": q["score"],
        "knowledge_point_id": q.get("knowledge_point_id"),
        "knowledge_point_name": q.get("knowledge_point_name"),
    }
    if q["type"] == "choice":
        base["options"] = q["options"]
    if q.get("images"):
        base["images"] = q["images"]
    return base


def _present_exam(exam: dict) -> dict:
    base = {
        "id": exam["id"],
        "title": exam["title"],
        "scope": exam["scope"],
        "scope_label": exam["scope_label"],
        "directory_id": exam.get("directory_id"),
        "difficulty": exam["difficulty"],
        "duration_minutes": exam["duration_minutes"],
        "choice_count": exam["choice_count"],
        "subjective_count": exam["subjective_count"],
        "total_questions": exam["total_questions"],
        "total_score": exam["total_score"],
        "choice_score": exam["choice_score"],
        "subjective_score": exam["subjective_score"],
        "mode": exam["mode"],
        "status": exam["status"],
        "created_at": exam["created_at"],
        "started_at": exam.get("started_at"),
        "deadline_at": exam.get("deadline_at"),
        "submitted_at": exam.get("submitted_at"),
        "time_spent_seconds": exam.get("time_spent_seconds"),
        "auto_submitted": bool(exam.get("auto_submitted")),
        "remaining_seconds": _remaining_seconds(exam),
    }
    if exam["status"] == "submitted":
        base["result"] = exam.get("result")
        base["questions"] = []
        base["answers"] = {}
    else:
        base["result"] = None
        base["questions"] = [_sanitize_question(q) for q in exam["questions"]]
        base["answers"] = exam.get("answers") or {} if exam["status"] == "active" else {}
    return base


def _topic_from(node: dict, directory: dict, snapshot: dict) -> dict:
    name_map = {n["id"]: n["name"] for n in snapshot["nodes"]}
    relations = []
    for e in snapshot["edges"]:
        if e["source_id"] == node["id"]:
            other = name_map.get(e["target_id"])
            if other:
                relations.append({"name": other, "relation": e["relation"], "outgoing": True})
        elif e["target_id"] == node["id"]:
            other = name_map.get(e["source_id"])
            if other:
                relations.append({"name": other, "relation": e["relation"], "outgoing": False})
    return {
        "id": node["id"],
        "name": node["name"],
        "description": node.get("description") or "",
        "category": node.get("category") or "概念",
        "directory_id": directory["id"],
        "directory_name": directory["name"],
        "relations": relations,
    }


def _accessible_dirs(user: dict) -> list[dict]:
    """出题可使用的图谱：系统图谱 + 自己的图谱 + 已审核通过的共享图谱。"""
    return [
        d for d in get_graph_store().list_directories()
        if (not d.get("owner_id")) or d.get("owner_id") == user.get("id") or d.get("share_status") == "approved"
    ]


def _get_owned_exam(store, exam_id: str, user: dict) -> dict:
    exam = store.get_exam(exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="试卷不存在")
    owner = exam.get("user_id") or ""
    if owner != user.get("id") and not (owner == "" and user.get("role") == "admin"):
        raise HTTPException(status_code=404, detail="试卷不存在")
    return exam


def _build_topics(req: GenerateExamRequest, user: dict) -> tuple[list[dict], str, str | None]:
    gs = get_graph_store()
    dirs = _accessible_dirs(user)
    dir_by_id = {d["id"]: d for d in dirs}
    scope = req.scope

    if scope == "manual":
        ids = req.knowledge_point_ids or []
        if not ids:
            raise HTTPException(status_code=400, detail="请至少选择一个知识点")
        seen: set[str] = set()
        topics: list[dict] = []
        for nid in ids:
            if nid in seen:
                continue
            seen.add(nid)
            node = gs.get_node(nid)
            if not node or node["directory_id"] not in dir_by_id:
                continue
            directory = dir_by_id[node["directory_id"]]
            snapshot = gs.snapshot(node["directory_id"])
            topics.append(_topic_from(node, directory, snapshot))
        if not topics:
            raise HTTPException(status_code=400, detail="所选知识点不存在或已被删除")
        return topics, f"自选知识点（{len(topics)}个）", None

    if scope == "directory":
        if not req.directory_id:
            raise HTTPException(status_code=400, detail="请选择用于出题的分类目录")
        directory = dir_by_id.get(req.directory_id)
        if not directory:
            if gs.get_directory(req.directory_id):
                raise HTTPException(status_code=403, detail="无权使用该私有图谱出题")
            raise HTTPException(status_code=404, detail="分类目录不存在")
        snapshot = gs.snapshot(directory["id"])
        if not snapshot["nodes"]:
            raise HTTPException(status_code=400, detail=f"目录「{directory['name']}」中还没有知识点，请先上传资料抽取或手动添加")
        topics = [_topic_from(n, directory, snapshot) for n in snapshot["nodes"]]
        return topics, f"当前目录：{directory['name']}", directory["id"]

    if scope == "global":
        topics = []
        for directory in dirs:
            snapshot = gs.snapshot(directory["id"])
            for n in snapshot["nodes"]:
                topics.append(_topic_from(n, directory, snapshot))
        if not topics:
            raise HTTPException(status_code=400, detail="知识图谱为空，请先在「知识图谱」页生成知识点")
        return topics, f"全局知识点（{len(dirs)}个目录）", None

    raise HTTPException(status_code=400, detail="不支持的出题范围（仅支持 manual / directory / global / bank_random / bank_category）")


# ------------------------------------------------------------------ 配置与历史
@router.get("/exams/options")
def get_exam_options(request: Request) -> dict:
    """考试配置：时长→题量、难度、分值、当前用户可见的目录与知识点列表。"""
    user = current_user(request)
    gs = get_graph_store()
    dirs = _accessible_dirs(user)
    knowledge_points = []
    for d in dirs:
        snapshot = gs.snapshot(d["id"])
        for n in snapshot["nodes"]:
            knowledge_points.append(
                {
                    "id": n["id"],
                    "name": n["name"],
                    "category": n.get("category") or "概念",
                    "description": n.get("description") or "",
                    "directory_id": d["id"],
                    "directory_name": d["name"],
                }
            )
    cfg = exam_options_config()
    cfg["directories"] = [
        {"id": d["id"], "name": d["name"], "node_count": d["node_count"]} for d in dirs
    ]
    cfg["knowledge_points"] = knowledge_points
    cfg["total_nodes"] = len(knowledge_points)
    # 题目仓库中可用于自动判分选择题组卷的题量统计（按科目/章节）
    cfg["bank"] = get_question_bank_store().bank_exam_pool_stats()
    return cfg


@router.get("/exams")
def list_exams(request: Request) -> dict:
    user = current_user(request)
    return {"exams": get_exam_store().list_exams(user_id=user["id"], include_legacy=(user.get("role") == "admin"))}


# ------------------------------------------------------------------ 生成试卷
@router.post("/exams")
def generate_exam(req: GenerateExamRequest, request: Request) -> dict:
    user = current_user(request)
    conf = duration_config(req.duration_minutes)
    if not conf:
        raise HTTPException(status_code=400, detail="不支持的考试时长（仅支持 30 / 60 / 120 / 180 分钟）")
    if req.difficulty not in EXAM_DIFFICULTIES:
        raise HTTPException(status_code=400, detail="不支持的难度（仅支持 easy / medium / hard）")

    difficulty_label = EXAM_DIFFICULTIES[req.difficulty]["label"]

    if req.scope in ("bank_random", "bank_category"):
        # 题目仓库组卷：随机/按分类抽取选择题；主观题按相同范围与难度生成，保持 6:4 配比
        bank_store = get_question_bank_store()
        bank_stats = bank_store.bank_exam_pool_stats()
        part_code: str | None = None
        chapter_uid: str | None = None
        if req.scope == "bank_random":
            scope_label = f"题库随机抽题（{bank_stats['total']}题可抽）"
            if bank_stats["total"] == 0:
                raise HTTPException(status_code=400, detail="题目仓库中还没有可用于组卷的选择题，请先在「题库」页上传导入")
        else:
            if not req.bank_part_code:
                raise HTTPException(status_code=400, detail="请选择题库分类（科目）")
            part = next((p for p in bank_stats["parts"] if p["part_code"] == req.bank_part_code), None)
            if not part:
                raise HTTPException(status_code=400, detail="所选题库分类不存在或暂无可用于组卷的选择题")
            part_code = part["part_code"]
            label = part["part_name"]
            if req.bank_chapter:
                ch = next((c for c in part["chapters"] if c["chapter_uid"] == req.bank_chapter), None)
                if not ch:
                    raise HTTPException(status_code=400, detail="所选章节不存在或不属于该题库分类")
                chapter_uid = ch["chapter_uid"]
                label = f"{part['part_name']} · 第{ch['chapter_key']}章 {ch['chapter_title']}"
            scope_label = f"题库分类：{label}"
        pool = bank_store.get_exam_eligible_questions(part_code=part_code, chapter_uid=chapter_uid)
        try:
            generated = generate_bank_exam_questions(pool, req.difficulty, req.duration_minutes, get_settings())
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        directory_id = None
    else:
        topics, scope_label, directory_id = _build_topics(req, user)
        try:
            generated = generate_exam_questions(topics, req.difficulty, req.duration_minutes, get_settings())
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    title = f"{scope_label} · {difficulty_label} · {conf['label']}模拟卷"
    paper = {
        "user_id": user["id"],
        "title": title,
        "scope": req.scope,
        "scope_label": scope_label,
        "directory_id": directory_id,
        "difficulty": req.difficulty,
        "duration_minutes": req.duration_minutes,
        "choice_count": generated["choice_count"],
        "subjective_count": generated["subjective_count"],
        "total_questions": generated["total_questions"],
        "total_score": generated["total_score"],
        "choice_score": generated["choice_score"],
        "subjective_score": generated["subjective_score"],
        "mode": generated["mode"],
        "questions": generated["questions"],
    }
    exam = get_exam_store().create_exam(paper)
    return _present_exam(exam)


# ------------------------------------------------------------------ 查询 / 开始 / 保存 / 提交 / 删除
@router.get("/exams/{exam_id}")
def get_exam(exam_id: str, request: Request) -> dict:
    user = current_user(request)
    exam = _get_owned_exam(get_exam_store(), exam_id, user)
    return _present_exam(exam)


@router.post("/exams/{exam_id}/start")
def start_exam(exam_id: str, request: Request) -> dict:
    user = current_user(request)
    store = get_exam_store()
    exam = _get_owned_exam(store, exam_id, user)
    if exam["status"] == "ready":
        now = time.time()
        deadline_ts = now + exam["duration_minutes"] * 60
        exam = store.start_exam(exam_id, _iso(now), _iso(deadline_ts), now, deadline_ts)
    return _present_exam(exam)


@router.put("/exams/{exam_id}/answers")
def save_exam_answers(exam_id: str, req: AnswersRequest, request: Request) -> dict:
    user = current_user(request)
    store = get_exam_store()
    exam = _get_owned_exam(store, exam_id, user)
    if exam["status"] == "submitted":
        raise HTTPException(status_code=400, detail="试卷已提交，不能再修改答案")
    if exam["status"] == "ready":
        raise HTTPException(status_code=400, detail="考试尚未开始，请先点击「开始考试」")
    valid_ids = {q["id"] for q in exam["questions"]}
    cleaned = {qid: str(val)[:5000] for qid, val in (req.answers or {}).items() if qid in valid_ids}
    store.save_answers(exam_id, cleaned)
    return {"saved": True, "answered_count": len(cleaned), "remaining_seconds": _remaining_seconds(exam)}


@router.post("/exams/{exam_id}/submit")
def submit_exam(exam_id: str, request: Request, req: SubmitExamRequest | None = None) -> dict:
    user = current_user(request)
    store = get_exam_store()
    exam = _get_owned_exam(store, exam_id, user)
    if exam["status"] == "submitted":
        return _present_exam(exam)
    if exam["status"] == "ready":
        raise HTTPException(status_code=400, detail="考试尚未开始，请先点击「开始考试」")

    body = req or SubmitExamRequest()
    valid_ids = {q["id"] for q in exam["questions"]}
    merged: dict[str, str] = {k: str(v) for k, v in (exam.get("answers") or {}).items() if k in valid_ids}
    if body.answers is not None:
        for qid, val in body.answers.items():
            if qid in valid_ids:
                merged[qid] = str(val)[:5000]

    now = time.time()
    deadline_ts = float(exam.get("deadline_ts") or 0)
    expired = now >= deadline_ts
    auto = bool(body.auto or expired)
    try:
        result = grade_exam(exam["questions"], merged, get_settings())
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"自动判分失败：{e}") from e

    started_ts = float(exam.get("started_ts") or now)
    limit_seconds = exam["duration_minutes"] * 60
    elapsed = max(0, int(round(now - started_ts)))
    time_spent = limit_seconds if expired else min(elapsed, limit_seconds)
    exam = store.mark_submitted(
        exam_id=exam_id,
        submitted_at=_iso(now),
        time_spent_seconds=time_spent,
        answers=merged,
        result=result,
        auto_submitted=auto,
    )
    return _present_exam(exam)


@router.delete("/exams/{exam_id}")
def delete_exam(exam_id: str, request: Request) -> dict:
    user = current_user(request)
    store = get_exam_store()
    _get_owned_exam(store, exam_id, user)
    if not store.delete_exam(exam_id):
        raise HTTPException(status_code=404, detail="试卷不存在")
    return {"deleted_exam": exam_id}
