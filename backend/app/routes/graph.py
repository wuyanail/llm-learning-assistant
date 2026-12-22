"""知识图谱接口：分类目录管理、知识点/关系人工增删改查、资料抽取、关键词搜索。"""
from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel

from app.auth import current_user, require_admin
from app.auth_store import get_auth_store
from app.chunker import chunk_text
from app.config import get_settings
from app.embedding import get_embedder
from app.explain_store import get_explain_store
from app.graph_extract import extract_graph
from app.graph_merge import merge_extracted_graph
from app.graph_store import get_graph_store
from app.loader import LEGACY_EXTS, SUPPORTED_EXTS, extract_text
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


class ShareReviewRequest(BaseModel):
    action: str  # approve | reject
    note: str = ""


# ------------------------------------------------------------------ 辅助
def _bad_request(e: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


def _not_found(e: Exception) -> HTTPException:
    return HTTPException(status_code=404, detail=str(e))


def _dir_kind(d: dict) -> str:
    if not d.get("owner_id"):
        return "system"
    status = d.get("share_status") or "private"
    if status == "approved":
        return "shared"
    if status == "pending":
        return "pending"
    if status == "rejected":
        return "rejected"
    return "private"


def _decorate_dir(d: dict, user: dict | None) -> dict:
    d = dict(d)
    d["kind"] = _dir_kind(d)
    d["kind_label"] = {
        "system": "系统图谱", "shared": "共享图谱", "pending": "共享审核中",
        "rejected": "共享已驳回", "private": "私有图谱",
    }.get(d["kind"], "私有图谱")
    d["is_owner"] = bool(user and d.get("owner_id") and d.get("owner_id") == user.get("id"))
    d["can_edit"] = bool(
        user and ((user.get("role") == "admin" and not d.get("owner_id")) or (d.get("owner_id") and d.get("owner_id") == user.get("id")))
    )
    d["is_system"] = not d.get("owner_id")
    d["is_shared"] = d["kind"] == "shared"
    return d


def _visible_in_selector(d: dict, user: dict) -> bool:
    """图谱目录选择器/列表可见范围：系统 + 自己拥有的 + 已审核通过共享的。"""
    if not d.get("owner_id"):
        return True
    if d.get("owner_id") == user.get("id"):
        return True
    return d.get("share_status") == "approved"


def _can_read_dir(d: dict, user: dict, admin_review: bool = False) -> bool:
    if not d.get("owner_id"):
        return True
    if d.get("owner_id") == user.get("id"):
        return True
    if d.get("share_status") == "approved":
        return True
    if admin_review and user.get("role") == "admin" and d.get("share_status") == "pending":
        return True
    return False


def _can_write_dir(d: dict, user: dict) -> bool:
    if not d.get("owner_id"):
        return user.get("role") == "admin"
    return bool(d.get("owner_id")) and d.get("owner_id") == user.get("id")


def _find_directory(directory_id: str, user: dict | None = None, *, for_write: bool = False, admin_review: bool = False) -> dict:
    d = get_graph_store().get_directory(directory_id)
    if not d:
        raise HTTPException(status_code=404, detail="分类目录不存在")
    if user is not None:
        if for_write:
            if not _can_write_dir(d, user):
                if not d.get("owner_id"):
                    raise HTTPException(status_code=403, detail="系统知识图谱仅管理员可修改")
                raise HTTPException(status_code=403, detail="只有该图谱的创建者或管理员可修改")
        elif not _can_read_dir(d, user, admin_review=admin_review):
            raise HTTPException(status_code=403, detail="无权查看该私有图谱")
    return d


def _default_directory_id(user: dict) -> str:
    dirs = get_graph_store().list_directories()
    for d in dirs:
        if _visible_in_selector(d, user):
            return d["id"]
    raise HTTPException(status_code=500, detail="系统缺少默认分类目录")


def _primary_directory_id(user: dict | None = None) -> str:
    if user is not None:
        return _default_directory_id(user)
    dirs = get_graph_store().list_directories()
    if not dirs:
        raise HTTPException(status_code=500, detail="系统缺少默认分类目录")
    return dirs[0]["id"]


def _graph_payload(directory_id: str | None = None, user: dict | None = None) -> dict:
    """返回当前目录的图谱内容 + 当前用户可见目录列表 + 可用资料列表。"""
    gs = get_graph_store()
    all_dirs = gs.list_directories()
    if user is not None:
        dirs = [_decorate_dir(d, user) for d in all_dirs if _visible_in_selector(d, user)]
    else:
        dirs = [_decorate_dir(d, None) for d in all_dirs]
    if directory_id is None:
        directory_id = dirs[0]["id"] if dirs else (all_dirs[0]["id"] if all_dirs else None)
    elif user is not None and directory_id not in [d["id"] for d in dirs]:
        # 允许访问的目录包括：系统/自己的/已通过共享；其他目录一律拒绝
        _find_directory(directory_id, user)
    payload = gs.snapshot(directory_id)
    payload["directories"] = dirs
    payload["directory_id"] = directory_id
    current = next((d for d in dirs if d["id"] == directory_id), None)
    if current is None:
        d = gs.get_directory(directory_id) if directory_id else None
        current = _decorate_dir(d, user) if d else None
    payload["directory"] = current
    payload["documents"] = get_store().list_sources()
    return payload


# ------------------------------------------------------------------ 查询 / 搜索
@router.get("/graph")
def get_graph(request: Request, directory_id: str | None = Query(default=None)) -> dict:
    """获取某个分类目录的知识图谱（不传 directory_id 时默认返回当前用户可见的首个目录）。"""
    user = current_user(request)
    return _graph_payload(directory_id, user)


@router.get("/graph/search")
def search_graph(
    request: Request,
    q: str = Query(default=""),
    directory_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    """关键词搜索知识点：传 directory_id 仅搜索当前目录；不传则全局搜索当前用户可见的目录。"""
    user = current_user(request)
    query = q.strip()
    scope = "global" if directory_id is None else "directory"
    if not query:
        return {"query": "", "scope": scope, "directory_id": directory_id, "total": 0, "results": []}
    if directory_id is not None:
        _find_directory(directory_id, user)
        results = get_graph_store().search_nodes(query, directory_id, limit)
    else:
        allowed = [d["id"] for d in get_graph_store().list_directories() if _can_read_dir(d, user)]
        results = get_graph_store().search_nodes(query, None, limit, directory_ids=allowed)
    return {
        "query": query,
        "scope": scope,
        "directory_id": directory_id,
        "total": len(results),
        "results": results,
    }


@router.get("/graph/directories")
def list_directories(request: Request) -> dict:
    user = current_user(request)
    return {
        "directories": [
            _decorate_dir(d, user) for d in get_graph_store().list_directories() if _visible_in_selector(d, user)
        ]
    }


# ------------------------------------------------------------------ 分类目录管理
@router.post("/graph/directories")
def create_directory(req: DirectoryCreate, request: Request) -> dict:
    user = current_user(request)
    gs = get_graph_store()
    try:
        if user.get("role") == "admin":
            directory = gs.create_directory(req.name, owner_id="", share_status="approved")
        else:
            directory = gs.create_directory(req.name, owner_id=user["id"], share_status="private")
    except ValueError as e:
        raise _bad_request(e) from e
    payload = _graph_payload(directory["id"], user)
    payload["directory"] = _decorate_dir(directory, user)
    return payload


@router.put("/graph/directories/{directory_id}")
def rename_directory(directory_id: str, req: DirectoryUpdate, request: Request) -> dict:
    user = current_user(request)
    _find_directory(directory_id, user, for_write=True)
    gs = get_graph_store()
    try:
        directory = gs.rename_directory(directory_id, req.name)
    except KeyError as e:
        raise _not_found(e) from e
    except ValueError as e:
        raise _bad_request(e) from e
    return {
        "directory": _decorate_dir(directory, user),
        "directories": [_decorate_dir(d, user) for d in gs.list_directories() if _visible_in_selector(d, user)],
    }


@router.delete("/graph/directories/{directory_id}")
def delete_directory(directory_id: str, request: Request, cascade: bool = Query(default=False)) -> dict:
    user = current_user(request)
    target = _find_directory(directory_id, user, for_write=True)
    gs = get_graph_store()
    if not target.get("owner_id"):
        system_count = sum(1 for d in gs.list_directories() if not d.get("owner_id"))
        if system_count <= 1:
            raise HTTPException(status_code=400, detail="至少需要保留一个系统知识图谱目录")
    try:
        removed = gs.delete_directory(directory_id, cascade)
    except KeyError as e:
        raise _not_found(e) from e
    except ValueError as e:
        raise _bad_request(e) from e
    dirs = [_decorate_dir(d, user) for d in gs.list_directories() if _visible_in_selector(d, user)]
    return {
        "removed": removed,
        "directories": dirs,
        "fallback_directory_id": dirs[0]["id"] if dirs else None,
    }


@router.post("/graph/directories/{directory_id}/share")
def submit_directory_share(directory_id: str, request: Request) -> dict:
    """图谱创建者申请共享自己的图谱（提交管理员审核）。"""
    user = current_user(request)
    d = _find_directory(directory_id, user)
    if not d.get("owner_id"):
        raise HTTPException(status_code=400, detail="系统知识图谱无需申请共享")
    if d.get("owner_id") != user["id"]:
        raise HTTPException(status_code=403, detail="只有图谱创建者可以申请共享")
    if d.get("share_status") == "approved":
        raise HTTPException(status_code=400, detail="该图谱已通过共享审核")
    if d.get("node_count", 0) <= 0:
        raise HTTPException(status_code=400, detail="图谱还没有知识点，无法申请共享")
    gs = get_graph_store()
    updated = gs.set_directory_share(directory_id, "pending")
    payload = _graph_payload(directory_id, user)
    payload["directory"] = _decorate_dir(updated, user)
    return payload


@router.post("/graph/directories/{directory_id}/unshare")
def withdraw_directory_share(directory_id: str, request: Request) -> dict:
    """创建者撤回待审核申请 / 取消共享 / 撤回驳回状态为私有。"""
    user = current_user(request)
    d = _find_directory(directory_id, user)
    if not d.get("owner_id"):
        raise HTTPException(status_code=400, detail="系统知识图谱无需操作共享")
    if d.get("owner_id") != user["id"]:
        raise HTTPException(status_code=403, detail="只有图谱创建者可以操作共享")
    gs = get_graph_store()
    updated = gs.set_directory_share(directory_id, "private")
    payload = _graph_payload(directory_id, user)
    payload["directory"] = _decorate_dir(updated, user)
    return payload


# ------------------------------------------------------------------ 管理员：共享图谱审核
@router.get("/admin/graph-shares")
def admin_graph_shares(request: Request, status: str = Query(default="pending")) -> dict:
    require_admin(request)
    gs = get_graph_store()
    users = {u["id"]: u for u in get_auth_store().list_users()}
    items = []
    for d in gs.list_directories():
        if not d.get("owner_id"):
            continue
        if status != "all" and d.get("share_status") != status:
            continue
        owner = users.get(d["owner_id"], {})
        item = dict(d)
        item["owner_username"] = owner.get("username", "")
        item["owner_display_name"] = owner.get("display_name", "")
        snap = gs.snapshot(d["id"])
        item["node_names"] = [n["name"] for n in snap["nodes"][:30]]
        items.append(item)
    items.sort(key=lambda x: x.get("share_submitted_at") or x.get("created_at") or "", reverse=True)
    return {"shares": items}


@router.post("/admin/graph-shares/{directory_id}/review")
def admin_review_graph_share(directory_id: str, req: ShareReviewRequest, request: Request) -> dict:
    admin = require_admin(request)
    gs = get_graph_store()
    d = gs.get_directory(directory_id)
    if not d:
        raise HTTPException(status_code=404, detail="共享图谱不存在")
    if not d.get("owner_id"):
        raise HTTPException(status_code=400, detail="系统知识图谱无需审核")
    if d.get("share_status") != "pending":
        raise HTTPException(status_code=400, detail="该共享申请已处理")
    if req.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="审核动作必须为 approve 或 reject")
    status = "approved" if req.action == "approve" else "rejected"
    updated = gs.set_directory_share(directory_id, status, note=req.note, reviewed_by=admin.get("username", ""))
    return {"ok": True, "directory": updated}


# ------------------------------------------------------------------ 抽取
def _writable_directory_id(directory_id: str | None, user: dict) -> str:
    if directory_id is not None:
        _find_directory(directory_id, user, for_write=True)
        return directory_id
    dir_id = _primary_directory_id(user)
    _find_directory(dir_id, user, for_write=True)
    return dir_id


@router.post("/graph/extract")
def graph_extract(request: Request, req: ExtractRequest | None = None) -> dict:
    """从已上传的课程资料抽取知识点及关系，合并进指定分类目录（默认当前用户可写的首个目录）。"""
    body = req or ExtractRequest()
    user = current_user(request)
    dir_id = _writable_directory_id(body.directory_id, user)
    gs = get_graph_store()

    chunks = get_store().list_chunks(body.source)
    if not chunks:
        detail = "知识库为空，请先在对话页上传课程资料" if not body.source else f"未找到资料「{body.source}」的文本片段"
        raise HTTPException(status_code=400, detail=detail)

    text = "\n".join(c["document"] for c in chunks)
    existing_names = [n["name"] for n in gs.snapshot(dir_id)["nodes"]]
    result = extract_graph(text, get_settings(), existing_names=existing_names)
    if not result["nodes"] and not result["edges"]:
        raise HTTPException(status_code=422, detail="未能从资料中抽取到知识点，请尝试上传更规范的课程资料或手动添加")

    source_label = body.source or "课程资料"
    # 在当前目录内稳健去重（同名/标点、全半角差异/括号别名），并合并关系
    merge_stats = merge_extracted_graph(gs, dir_id, result, source_label)

    payload = _graph_payload(dir_id, user)
    payload.update(merge_stats)
    payload["mode"] = result.get("mode", "rule")
    return payload


@router.post("/graph/upload")
async def graph_upload(
    request: Request,
    file: UploadFile = File(...),
    directory_id: str | None = Form(None),
    use_ai: bool = Form(True),
    add_to_kb: bool = Form(True),
) -> dict:
    """直接上传 PDF / DOCX / PPTX / TXT / MD：
    抽取文本 → 可选写入资料知识库 → AI（或规则）识别主要知识点 → 在当前目录去重合并。
    """
    user = current_user(request)
    dir_id = _writable_directory_id(directory_id, user)
    gs = get_graph_store()

    filename = Path(file.filename or "上传资料").name
    ext = Path(filename).suffix.lower()
    if ext in LEGACY_EXTS:
        tip = ".docx" if ext == ".doc" else ".pptx"
        raise HTTPException(status_code=400, detail=f"暂不支持旧版 {ext} 二进制格式，请先在 Office / WPS 中另存为 {tip} 后再上传")
    if ext not in SUPPORTED_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型 {ext or '（无扩展名）'}；支持 PDF、Word(.docx)、PPT(.pptx)、TXT、Markdown(.md)",
        )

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
        text = extract_text(fpath)
    except ValueError as e:
        fpath.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        fpath.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"文件解析失败：{e}") from e
    if not text.strip():
        fpath.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail="未能从文件中抽取到文本，请确认文件不是纯图片扫描件且内容不为空")

    # 同步写入课程资料知识库，供问答与「从资料抽取」使用；失败不影响本次图谱抽取
    chunks_count = 0
    kb_error: str | None = None
    if add_to_kb:
        try:
            chunks = chunk_text(text, s.chunk_size, s.chunk_overlap)
            if chunks:
                embeddings = get_embedder().embed(chunks)
                ids = [f"{fpath.stem}-{i}" for i in range(len(chunks))]
                metadatas = [{"source": filename, "chunk": i, "path": str(fpath)} for i in range(len(chunks))]
                get_store().add(ids, embeddings, chunks, metadatas)
                chunks_count = len(chunks)
        except Exception as e:
            kb_error = f"资料已解析，但写入课程资料知识库失败：{e}"

    existing_names = [n["name"] for n in gs.snapshot(dir_id)["nodes"]]
    result = extract_graph(text, s, existing_names=existing_names, use_ai=use_ai)
    if not result["nodes"] and not result["edges"]:
        raise HTTPException(status_code=422, detail="未能从文件中提取到主要知识点，请尝试内容更丰富的资料或手动添加知识点")

    source_label = filename
    merge_stats = merge_extracted_graph(gs, dir_id, result, source_label)

    payload = _graph_payload(dir_id, user)
    payload.update(merge_stats)
    payload.update(
        {
            "mode": result.get("mode", "rule"),
            "uploaded": {
                "filename": filename,
                "ext": ext,
                "characters": len(text),
                "chunks": chunks_count,
                "kb_stored": chunks_count > 0,
                "kb_error": kb_error,
            },
        }
    )
    return payload


@router.delete("/graph")
def clear_graph(request: Request, directory_id: str | None = Query(default=None)) -> dict:
    """清空指定分类目录的知识点与关系（需要该目录写权限）。不传 directory_id 仅管理员可清空全部。"""
    user = current_user(request)
    if directory_id is not None:
        _find_directory(directory_id, user, for_write=True)
    elif user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="普通用户请仅在指定自己的图谱目录内清空")
    removed = get_graph_store().clear(directory_id)
    payload = _graph_payload(directory_id, user)
    payload.update(removed)
    return payload


# ------------------------------------------------------------------ 知识点（节点）增删改
@router.post("/graph/nodes")
def create_node(req: NodeCreate, request: Request) -> dict:
    user = current_user(request)
    directory_id = req.directory_id or _primary_directory_id(user)
    _find_directory(directory_id, user, for_write=True)
    gs = get_graph_store()
    try:
        node = gs.create_node(
            req.name, req.description, req.category, req.source or "手动添加", directory_id=directory_id
        )
    except KeyError as e:
        raise _not_found(e) from e
    except ValueError as e:
        raise _bad_request(e) from e
    payload = _graph_payload(node["directory_id"], user)
    payload["node"] = node
    return payload


@router.put("/graph/nodes/{node_id}")
def update_node(node_id: str, req: NodeUpdate, request: Request) -> dict:
    user = current_user(request)
    gs = get_graph_store()
    existing = gs.get_node(node_id)
    if not existing:
        raise HTTPException(status_code=404, detail="知识点不存在")
    _find_directory(existing["directory_id"], user, for_write=True)
    if req.directory_id is not None and req.directory_id != existing["directory_id"]:
        _find_directory(req.directory_id, user, for_write=True)
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    try:
        node = gs.update_node(node_id, **fields)
    except KeyError as e:
        raise _not_found(e) from e
    except ValueError as e:
        raise _bad_request(e) from e
    removed_edges = node.pop("removed_edges", 0)
    payload = _graph_payload(node["directory_id"], user)
    payload["node"] = node
    payload["removed_edges"] = removed_edges
    return payload


@router.delete("/graph/nodes/{node_id}")
def delete_node(node_id: str, request: Request) -> dict:
    user = current_user(request)
    gs = get_graph_store()
    existing = gs.get_node(node_id)
    if not existing:
        raise HTTPException(status_code=404, detail="知识点不存在")
    _find_directory(existing["directory_id"], user, for_write=True)
    try:
        removed = gs.delete_node(node_id)
    except KeyError as e:
        raise _not_found(e) from e
    # 同步清理该知识点的 AI 图文讲解缓存，避免残留孤儿记录
    get_explain_store().delete(node_id)
    directory_id = removed.get("directory_id")
    payload = _graph_payload(directory_id, user)
    payload.update(removed)
    return payload


# ------------------------------------------------------------------ 关系（边）增删改
@router.post("/graph/edges")
def create_edge(req: EdgeCreate, request: Request) -> dict:
    user = current_user(request)
    gs = get_graph_store()
    source = gs.get_node(req.source_id)
    target = gs.get_node(req.target_id)
    if not source or not target:
        raise HTTPException(status_code=404, detail="知识点不存在")
    _find_directory(source["directory_id"], user, for_write=True)
    try:
        edge = gs.create_edge(req.source_id, req.target_id, req.relation)
    except KeyError as e:
        raise _not_found(e) from e
    except ValueError as e:
        raise _bad_request(e) from e
    payload = _graph_payload(source["directory_id"], user)
    payload["edge"] = edge
    return payload


@router.put("/graph/edges/{edge_id}")
def update_edge(edge_id: str, req: EdgeUpdate, request: Request) -> dict:
    user = current_user(request)
    gs = get_graph_store()
    existing = gs.get_edge(edge_id)
    if not existing:
        raise HTTPException(status_code=404, detail="关系不存在")
    old_node = gs.get_node(existing["source_id"])
    if old_node:
        _find_directory(old_node["directory_id"], user, for_write=True)
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    for key in ("source_id", "target_id"):
        if key in fields:
            n = gs.get_node(fields[key])
            if not n:
                raise HTTPException(status_code=404, detail="知识点不存在")
            _find_directory(n["directory_id"], user, for_write=True)
    try:
        edge = gs.update_edge(edge_id, **fields)
    except KeyError as e:
        raise _not_found(e) from e
    except ValueError as e:
        raise _bad_request(e) from e
    node = gs.get_node(edge["source_id"])
    payload = _graph_payload(node["directory_id"] if node else None, user)
    payload["edge"] = edge
    return payload


@router.delete("/graph/edges/{edge_id}")
def delete_edge(edge_id: str, request: Request) -> dict:
    user = current_user(request)
    gs = get_graph_store()
    existing = gs.get_edge(edge_id)
    if not existing:
        raise HTTPException(status_code=404, detail="关系不存在")
    node = gs.get_node(existing["source_id"])
    if node:
        _find_directory(node["directory_id"], user, for_write=True)
    try:
        removed = gs.delete_edge(edge_id)
    except KeyError as e:
        raise _not_found(e) from e
    directory_id = removed.get("directory_id")
    payload = _graph_payload(directory_id, user)
    payload.update(removed)
    return payload
