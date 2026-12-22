"""AI 图文讲解接口：为知识点生成 ≤1000 字的简约图文讲解卡（支持缓存与重新生成）。"""
from __future__ import annotations

import hashlib
import json

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.auth import current_user
from app.config import get_settings
from app.explain_store import get_explain_store
from app.explainer import EXPLAIN_CHAR_LIMIT, EXPLAIN_SKILL_PROMPT, generate_explanation
from app.graph_store import get_graph_store

router = APIRouter()


class ExplainRequest(BaseModel):
    regenerate: bool = False


def _node_context(node_id: str, user: dict | None = None) -> tuple[dict, str]:
    """收集知识点自身、所属目录及当前目录内的关联关系，并计算内容签名。"""
    gs = get_graph_store()
    node = gs.get_node(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="知识点不存在")
    directory = gs.get_directory(node["directory_id"]) or {}
    if user is not None:
        owner = directory.get("owner_id") or ""
        shared_ok = (not owner) or owner == user.get("id") or directory.get("share_status") == "approved"
        admin_pending = user.get("role") == "admin" and directory.get("share_status") == "pending"
        if not shared_ok and not admin_pending:
            raise HTTPException(status_code=403, detail="无权查看该私有图谱的知识点讲解")
    directory_name = directory.get("name") or "默认目录"
    snapshot = gs.snapshot(node["directory_id"])
    name_map = {n["id"]: n["name"] for n in snapshot["nodes"]}
    neighbors = []
    for e in snapshot["edges"]:
        if e["source_id"] == node_id:
            other = name_map.get(e["target_id"])
            if other:
                neighbors.append({"name": other, "relation": e["relation"], "outgoing": True})
        elif e["target_id"] == node_id:
            other = name_map.get(e["source_id"])
            if other:
                neighbors.append({"name": other, "relation": e["relation"], "outgoing": False})
    ctx = {"node": node, "directory_name": directory_name, "neighbors": neighbors}

    # 知识点本身、所属目录或当前目录内关联关系发生变化时，旧讲解视为过期需重新生成
    signature_payload = {
        "name": node["name"],
        "description": node.get("description") or "",
        "category": node.get("category") or "",
        "directory": directory_name,
        "neighbors": sorted(
            [[bool(nb["outgoing"]), nb["relation"], nb["name"]] for nb in neighbors],
            key=lambda x: (x[0], x[1], x[2]),
        ),
    }
    signature = hashlib.sha256(
        json.dumps(signature_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:32]
    return ctx, signature


def _ready_payload(explanation: dict) -> dict:
    return {
        "status": "ready",
        "limit": EXPLAIN_CHAR_LIMIT,
        "char_count": explanation.get("char_count", 0),
        "mode": explanation.get("mode", "template"),
        "generated_at": explanation.get("generated_at", ""),
        "explanation": explanation,
    }


@router.get("/graph/nodes/{node_id}/explain")
def get_node_explanation(node_id: str, request: Request) -> dict:
    """查询知识点当前的 AI 图文讲解：ready（可直接展示）/ stale（内容已变需重生成）/ none。"""
    _ctx, signature = _node_context(node_id, current_user(request))
    cached = get_explain_store().get(node_id)
    if cached and cached.get("signature") == signature and cached.get("explanation"):
        return _ready_payload(cached["explanation"])
    return {
        "status": "stale" if cached else "none",
        "limit": EXPLAIN_CHAR_LIMIT,
        "explanation": None,
    }


@router.post("/graph/nodes/{node_id}/explain")
def create_node_explanation(node_id: str, request: Request, req: ExplainRequest | None = None) -> dict:
    """生成（或重新生成）知识点的 AI 简约图文讲解，全部可见文字保证不超过 1000 字符。"""
    body = req or ExplainRequest()
    ctx, signature = _node_context(node_id, current_user(request))
    store = get_explain_store()

    cached = store.get(node_id)
    if not body.regenerate and cached and cached.get("signature") == signature and cached.get("explanation"):
        return _ready_payload(cached["explanation"])

    try:
        explanation = generate_explanation(ctx, get_settings())
    except Exception as e:  # 理论上内部已回退模板；预留兜底提示
        raise HTTPException(status_code=500, detail=f"生成讲解失败：{e}") from e

    saved = store.save(node_id, signature, explanation)
    return _ready_payload(saved["explanation"])


@router.get("/explain/skill")
def get_explain_skill() -> dict:
    """返回当前「AI 知识讲解图文生成规范（简约版）」模型技能提示词与字数上限，便于查看/审计。"""
    return {
        "limit": EXPLAIN_CHAR_LIMIT,
        "target_chars": "350~700",
        "max_sections": 4,
        "skill_prompt": EXPLAIN_SKILL_PROMPT,
    }
