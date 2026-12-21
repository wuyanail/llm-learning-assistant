"""知识图谱接口：从课程资料抽取知识点与关系，以及知识点/关系的人工增删改查。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.config import get_settings
from app.graph_extract import extract_graph
from app.graph_store import get_graph_store
from app.store import get_store

router = APIRouter()


# ------------------------------------------------------------------ 请求模型
class ExtractRequest(BaseModel):
    source: str | None = None


class NodeCreate(BaseModel):
    name: str
    description: str = ""
    category: str = "概念"
    source: str = ""


class NodeUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    category: str | None = None


class EdgeCreate(BaseModel):
    source_id: str
    target_id: str
    relation: str


class EdgeUpdate(BaseModel):
    source_id: str | None = None
    target_id: str | None = None
    relation: str | None = None


# ------------------------------------------------------------------ 辅助
def _graph_payload() -> dict:
    payload = get_graph_store().snapshot()
    payload["documents"] = get_store().list_sources()
    return payload


def _bad_request(e: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


def _not_found(e: Exception) -> HTTPException:
    return HTTPException(status_code=404, detail=str(e))


# ------------------------------------------------------------------ 查询 / 抽取
@router.get("/graph")
def get_graph() -> dict:
    """获取完整知识图谱（节点 + 关系）以及可用于抽取的资料来源。"""
    return _graph_payload()


@router.post("/graph/extract")
def graph_extract(req: ExtractRequest | None = None) -> dict:
    """从已上传的课程资料中抽取知识点及关系，并合并进现有图谱（已存在的不会重复添加）。"""
    body = req or ExtractRequest()
    chunks = get_store().list_chunks(body.source)
    if not chunks:
        detail = "知识库为空，请先在对话页上传课程资料" if not body.source else f"未找到资料「{body.source}」的文本片段"
        raise HTTPException(status_code=400, detail=detail)

    text = "\n".join(c["document"] for c in chunks)
    result = extract_graph(text, get_settings())
    if not result["nodes"]:
        raise HTTPException(status_code=422, detail="未能从资料中抽取到知识点，请尝试上传更规范的课程资料或手动添加")

    gs = get_graph_store()
    source_label = body.source or "课程资料"

    name_to_id: dict[str, str] = {}
    for n in gs.snapshot()["nodes"]:
        name_to_id[n["name"].strip().casefold()] = n["id"]

    created_nodes = 0
    for n in result["nodes"]:
        node, created = gs.ensure_node(
            n["name"], n.get("description", ""), n.get("category", "概念"), source_label
        )
        name_to_id[node["name"].strip().casefold()] = node["id"]
        if created:
            created_nodes += 1

    created_edges = 0
    for e in result["edges"]:
        a = name_to_id.get((e["source"] or "").strip().casefold())
        b = name_to_id.get((e["target"] or "").strip().casefold())
        if not a or not b or a == b:
            continue
        _, created = gs.ensure_edge(a, b, e["relation"])
        if created:
            created_edges += 1

    payload = _graph_payload()
    payload.update(
        {
            "created_nodes": created_nodes,
            "created_edges": created_edges,
            "mode": result.get("mode", "rule"),
        }
    )
    return payload


@router.delete("/graph")
def clear_graph() -> dict:
    """清空知识图谱（节点与关系）。"""
    removed = get_graph_store().clear()
    payload = _graph_payload()
    payload.update(removed)
    return payload


# ------------------------------------------------------------------ 知识点（节点）增删改
@router.post("/graph/nodes")
def create_node(req: NodeCreate) -> dict:
    try:
        node = get_graph_store().create_node(
            req.name, req.description, req.category, req.source or "手动添加"
        )
    except ValueError as e:
        raise _bad_request(e) from e
    payload = _graph_payload()
    payload["node"] = node
    return payload


@router.put("/graph/nodes/{node_id}")
def update_node(node_id: str, req: NodeUpdate) -> dict:
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    try:
        node = get_graph_store().update_node(node_id, **fields)
    except KeyError as e:
        raise _not_found(e) from e
    except ValueError as e:
        raise _bad_request(e) from e
    payload = _graph_payload()
    payload["node"] = node
    return payload


@router.delete("/graph/nodes/{node_id}")
def delete_node(node_id: str) -> dict:
    try:
        removed = get_graph_store().delete_node(node_id)
    except KeyError as e:
        raise _not_found(e) from e
    payload = _graph_payload()
    payload.update(removed)
    return payload


# ------------------------------------------------------------------ 关系（边）增删改
@router.post("/graph/edges")
def create_edge(req: EdgeCreate) -> dict:
    try:
        edge = get_graph_store().create_edge(req.source_id, req.target_id, req.relation)
    except KeyError as e:
        raise _not_found(e) from e
    except ValueError as e:
        raise _bad_request(e) from e
    payload = _graph_payload()
    payload["edge"] = edge
    return payload


@router.put("/graph/edges/{edge_id}")
def update_edge(edge_id: str, req: EdgeUpdate) -> dict:
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    try:
        edge = get_graph_store().update_edge(edge_id, **fields)
    except KeyError as e:
        raise _not_found(e) from e
    except ValueError as e:
        raise _bad_request(e) from e
    payload = _graph_payload()
    payload["edge"] = edge
    return payload


@router.delete("/graph/edges/{edge_id}")
def delete_edge(edge_id: str) -> dict:
    try:
        removed = get_graph_store().delete_edge(edge_id)
    except KeyError as e:
        raise _not_found(e) from e
    payload = _graph_payload()
    payload.update(removed)
    return payload
