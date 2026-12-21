"""知识图谱接口：分类目录管理、知识点/关系人工增删改查、资料抽取、关键词搜索。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.config import get_settings
from app.explain_store import get_explain_store
from app.graph_extract import extract_graph
from app.graph_store import get_graph_store
from app.store import get_store

router = APIRouter()


# ------------------------------------------------------------------ 请求模型
class ExtractRequest(BaseModel):
    source: str | None = None
    directory_id: str | None = None


class DirectoryCreate(BaseModel):
    name: str


class DirectoryUpdate(BaseModel):
    name: str


class NodeCreate(BaseModel):
    name: str
    description: str = ""
    category: str = "概念"
    source: str = ""
    directory_id: str | None = None


class NodeUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    category: str | None = None
    directory_id: str | None = None


class EdgeCreate(BaseModel):
    source_id: str
    target_id: str
    relation: str


class EdgeUpdate(BaseModel):
    source_id: str | None = None
    target_id: str | None = None
    relation: str | None = None


# ------------------------------------------------------------------ 辅助
def _bad_request(e: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


def _not_found(e: Exception) -> HTTPException:
    return HTTPException(status_code=404, detail=str(e))


def _find_directory(directory_id: str) -> dict:
    for d in get_graph_store().list_directories():
        if d["id"] == directory_id:
            return d
    raise HTTPException(status_code=404, detail="分类目录不存在")


def _primary_directory_id() -> str:
    dirs = get_graph_store().list_directories()
    if not dirs:
        raise HTTPException(status_code=500, detail="系统缺少默认分类目录")
    return dirs[0]["id"]


def _graph_payload(directory_id: str | None = None) -> dict:
    """返回当前目录的图谱内容 + 全部目录列表 + 可用资料列表。"""
    gs = get_graph_store()
    dirs = gs.list_directories()
    if directory_id is None:
        directory_id = dirs[0]["id"] if dirs else None
    payload = gs.snapshot(directory_id)
    payload["directories"] = dirs
    payload["directory_id"] = directory_id
    payload["documents"] = get_store().list_sources()
    return payload


# ------------------------------------------------------------------ 查询 / 搜索
@router.get("/graph")
def get_graph(directory_id: str | None = Query(default=None)) -> dict:
    """获取某个分类目录的知识图谱（不传 directory_id 时默认返回首个目录）。"""
    if directory_id is not None:
        _find_directory(directory_id)
    return _graph_payload(directory_id)


@router.get("/graph/search")
def search_graph(
    q: str = Query(default=""),
    directory_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    """关键词搜索知识点：传 directory_id 仅搜索当前目录；不传则全局搜索所有目录。"""
    query = q.strip()
    scope = "global" if directory_id is None else "directory"
    if not query:
        return {"query": "", "scope": scope, "directory_id": directory_id, "total": 0, "results": []}
    if directory_id is not None:
        _find_directory(directory_id)
    results = get_graph_store().search_nodes(query, directory_id, limit)
    return {
        "query": query,
        "scope": scope,
        "directory_id": directory_id,
        "total": len(results),
        "results": results,
    }


@router.get("/graph/directories")
def list_directories() -> dict:
    return {"directories": get_graph_store().list_directories()}


# ------------------------------------------------------------------ 分类目录管理
@router.post("/graph/directories")
def create_directory(req: DirectoryCreate) -> dict:
    gs = get_graph_store()
    try:
        directory = gs.create_directory(req.name)
    except ValueError as e:
        raise _bad_request(e) from e
    payload = _graph_payload(directory["id"])
    payload["directory"] = directory
    return payload


@router.put("/graph/directories/{directory_id}")
def rename_directory(directory_id: str, req: DirectoryUpdate) -> dict:
    gs = get_graph_store()
    try:
        directory = gs.rename_directory(directory_id, req.name)
    except KeyError as e:
        raise _not_found(e) from e
    except ValueError as e:
        raise _bad_request(e) from e
    return {"directory": directory, "directories": gs.list_directories()}


@router.delete("/graph/directories/{directory_id}")
def delete_directory(directory_id: str, cascade: bool = Query(default=False)) -> dict:
    gs = get_graph_store()
    try:
        removed = gs.delete_directory(directory_id, cascade)
    except KeyError as e:
        raise _not_found(e) from e
    except ValueError as e:
        raise _bad_request(e) from e
    dirs = gs.list_directories()
    return {
        "removed": removed,
        "directories": dirs,
        "fallback_directory_id": dirs[0]["id"] if dirs else None,
    }


# ------------------------------------------------------------------ 抽取
@router.post("/graph/extract")
def graph_extract(req: ExtractRequest | None = None) -> dict:
    """从已上传的课程资料抽取知识点及关系，合并进指定分类目录（默认当前首个目录）。"""
    body = req or ExtractRequest()
    gs = get_graph_store()
    if body.directory_id is not None:
        _find_directory(body.directory_id)
        dir_id = body.directory_id
    else:
        dir_id = _primary_directory_id()

    chunks = get_store().list_chunks(body.source)
    if not chunks:
        detail = "知识库为空，请先在对话页上传课程资料" if not body.source else f"未找到资料「{body.source}」的文本片段"
        raise HTTPException(status_code=400, detail=detail)

    text = "\n".join(c["document"] for c in chunks)
    result = extract_graph(text, get_settings())
    if not result["nodes"]:
        raise HTTPException(status_code=422, detail="未能从资料中抽取到知识点，请尝试上传更规范的课程资料或手动添加")

    source_label = body.source or "课程资料"

    # 名称映射仅限当前目录：不同目录相互独立，可在各自目录中出现同名知识点
    name_to_id: dict[str, str] = {}
    for n in gs.snapshot(dir_id)["nodes"]:
        name_to_id[n["name"].strip().casefold()] = n["id"]

    created_nodes = 0
    for n in result["nodes"]:
        node, created = gs.ensure_node(
            n["name"],
            n.get("description", ""),
            n.get("category", "概念"),
            source_label,
            directory_id=dir_id,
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

    payload = _graph_payload(dir_id)
    payload.update(
        {
            "created_nodes": created_nodes,
            "created_edges": created_edges,
            "mode": result.get("mode", "rule"),
        }
    )
    return payload


@router.delete("/graph")
def clear_graph(directory_id: str | None = Query(default=None)) -> dict:
    """清空指定分类目录的知识点与关系；不传 directory_id 时清空所有目录的图谱内容（保留目录）。"""
    if directory_id is not None:
        _find_directory(directory_id)
    removed = get_graph_store().clear(directory_id)
    payload = _graph_payload(directory_id)
    payload.update(removed)
    return payload


# ------------------------------------------------------------------ 知识点（节点）增删改
@router.post("/graph/nodes")
def create_node(req: NodeCreate) -> dict:
    gs = get_graph_store()
    try:
        node = gs.create_node(
            req.name, req.description, req.category, req.source or "手动添加", directory_id=req.directory_id
        )
    except KeyError as e:
        raise _not_found(e) from e
    except ValueError as e:
        raise _bad_request(e) from e
    payload = _graph_payload(node["directory_id"])
    payload["node"] = node
    return payload


@router.put("/graph/nodes/{node_id}")
def update_node(node_id: str, req: NodeUpdate) -> dict:
    gs = get_graph_store()
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    try:
        node = gs.update_node(node_id, **fields)
    except KeyError as e:
        raise _not_found(e) from e
    except ValueError as e:
        raise _bad_request(e) from e
    removed_edges = node.pop("removed_edges", 0)
    payload = _graph_payload(node["directory_id"])
    payload["node"] = node
    payload["removed_edges"] = removed_edges
    return payload


@router.delete("/graph/nodes/{node_id}")
def delete_node(node_id: str) -> dict:
    gs = get_graph_store()
    try:
        removed = gs.delete_node(node_id)
    except KeyError as e:
        raise _not_found(e) from e
    # 同步清理该知识点的 AI 图文讲解缓存，避免残留孤儿记录
    get_explain_store().delete(node_id)
    directory_id = removed.get("directory_id")
    payload = _graph_payload(directory_id)
    payload.update(removed)
    return payload


# ------------------------------------------------------------------ 关系（边）增删改
@router.post("/graph/edges")
def create_edge(req: EdgeCreate) -> dict:
    gs = get_graph_store()
    try:
        edge = gs.create_edge(req.source_id, req.target_id, req.relation)
    except KeyError as e:
        raise _not_found(e) from e
    except ValueError as e:
        raise _bad_request(e) from e
    node = gs.get_node(edge["source_id"])
    payload = _graph_payload(node["directory_id"] if node else None)
    payload["edge"] = edge
    return payload


@router.put("/graph/edges/{edge_id}")
def update_edge(edge_id: str, req: EdgeUpdate) -> dict:
    gs = get_graph_store()
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    try:
        edge = gs.update_edge(edge_id, **fields)
    except KeyError as e:
        raise _not_found(e) from e
    except ValueError as e:
        raise _bad_request(e) from e
    node = gs.get_node(edge["source_id"])
    payload = _graph_payload(node["directory_id"] if node else None)
    payload["edge"] = edge
    return payload


@router.delete("/graph/edges/{edge_id}")
def delete_edge(edge_id: str) -> dict:
    gs = get_graph_store()
    try:
        removed = gs.delete_edge(edge_id)
    except KeyError as e:
        raise _not_found(e) from e
    directory_id = removed.get("directory_id")
    payload = _graph_payload(directory_id)
    payload.update(removed)
    return payload
