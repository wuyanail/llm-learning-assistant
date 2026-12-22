"""图谱抽取结果合并：在当前分类目录内做稳健去重（同名 / 标点差异 / 全半角 / 括号别名）。"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

_CLEAN_PUNCT_RE = re.compile(r"[\s\-_—–·•/\\、，,。.;；:：'\"“”‘’!?！？【】\[\]{}（）()]+")
_PAREN_RE = re.compile(r"[（(]([^（）()]{2,30})[）)]")


def graph_name_keys(name: str) -> list[str]:
    """为一个知识点名称生成用于去重的规范化键（全称 + 去括号基础名 + 括号内别名）。"""
    raw = unicodedata.normalize("NFKC", str(name or "")).strip()
    if not raw:
        return []
    keys: list[str] = []

    def add(text: str) -> None:
        k = _CLEAN_PUNCT_RE.sub("", text.casefold())
        if k and k not in keys:
            keys.append(k)

    add(raw)
    # 去掉末尾括号括注后的基础名称，如「反向传播（BP）」→「反向传播」
    add(re.sub(r"[（(][^（）()]*[）)]", "", raw))
    for m in _PAREN_RE.finditer(raw):
        add(m.group(1))
    return keys


def merge_extracted_graph(gs: Any, directory_id: str, result: dict, source_label: str) -> dict:
    """把抽取出的 nodes/edges 合并进指定目录，保证该目录内不出现重复知识点。"""
    snapshot = gs.snapshot(directory_id)
    id_to_node: dict[str, dict] = {n["id"]: dict(n) for n in snapshot["nodes"]}
    key_to_node: dict[str, dict] = {}

    def register(node: dict) -> None:
        id_to_node[node["id"]] = node
        for k in graph_name_keys(node["name"]):
            key_to_node.setdefault(k, node)

    for node in list(id_to_node.values()):
        register(node)

    name_to_id: dict[str, str] = {}
    duplicate_names: list[str] = []
    created_nodes = 0

    for item in result.get("nodes") or []:
        raw_name = " ".join(str(item.get("name") or "").split()).strip()
        if not raw_name:
            continue
        keys = graph_name_keys(raw_name)
        hit: dict | None = None
        for k in keys:
            if k in key_to_node:
                hit = key_to_node[k]
                break
        if hit is not None:
            # 当前目录已有该知识点（同名、标点/全半角差异或别名命中）：不新建节点
            duplicate_names.append(hit["name"])
            name_to_id[raw_name] = hit["id"]
            name_to_id[hit["name"]] = hit["id"]
            for k in keys:
                key_to_node.setdefault(k, hit)
            # 已有节点缺描述时，用本次抽取的描述补齐，不覆盖原描述
            desc = str(item.get("description") or "").strip()
            if not (hit.get("description") or "").strip() and desc:
                try:
                    updated = gs.update_node(hit["id"], description=desc[:400], source=source_label)
                    hit = updated
                    register(hit)
                except Exception:
                    pass
            continue

        try:
            node, created = gs.ensure_node(
                raw_name,
                str(item.get("description") or "").strip(),
                str(item.get("category") or "概念").strip() or "概念",
                source_label,
                directory_id=directory_id,
            )
        except Exception:
            continue
        node = dict(node)
        register(node)
        name_to_id[raw_name] = node["id"]
        name_to_id[node["name"]] = node["id"]
        if created:
            created_nodes += 1

    def resolve_id(name: str) -> str | None:
        raw = " ".join(str(name or "").split()).strip()
        if not raw:
            return None
        if raw in name_to_id:
            return name_to_id[raw]
        for k in graph_name_keys(raw):
            if k in key_to_node:
                return key_to_node[k]["id"]
        return None

    created_edges = 0
    skipped_edges = 0
    for edge in result.get("edges") or []:
        src = resolve_id(edge.get("source") or "")
        tgt = resolve_id(edge.get("target") or "")
        relation = str(edge.get("relation") or "").strip()[:20]
        if not src or not tgt or src == tgt or not relation:
            skipped_edges += 1
            continue
        _, created = gs.ensure_edge(src, tgt, relation)
        if created:
            created_edges += 1
        else:
            skipped_edges += 1

    # 去重后的唯一重复名称（用于界面提示）
    dedup_names: list[str] = []
    seen_names: set[str] = set()
    for n in duplicate_names:
        if n not in seen_names:
            seen_names.add(n)
            dedup_names.append(n)

    return {
        "created_nodes": created_nodes,
        "created_edges": created_edges,
        "extracted_nodes": len(result.get("nodes") or []),
        "extracted_edges": len(result.get("edges") or []),
        "duplicate_nodes": len(duplicate_names),
        "duplicate_node_names": dedup_names[:30],
        "skipped_edges": skipped_edges,
    }
