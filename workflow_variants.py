# -*- coding: utf-8 -*-
"""工作流同结构变体检测：忽略坐标/标题/参数值的图结构签名。

只读 JSON 工作流；不执行、不写盘、不联网。支持 ComfyUI UI 格式（nodes + links）与
API 格式（class_type + inputs 引用）；注释节点（Note/MarkdownNote）不参与结构签名。
"""
import collections
import hashlib
import json
import os

MAX_FILES = 800
MAX_BYTES = 5 * 1024 * 1024
MAX_GROUPS = 100
MAX_MEMBERS = 20
MAX_CLASSES = 8
MAX_MODELS = 20
NOTE_CLASSES = {"Note", "MarkdownNote"}


def _text(value, limit=4096):
    return str(value or "").replace("\x00", "").strip()[:limit]


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _canonical(nodes, edges):
    payload = {
        "nodes": sorted((str(name), int(count)) for name, count in nodes.items()),
        "edges": sorted((str(origin), str(target), int(count))
                        for (origin, target), count in edges.items()),
    }
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _graph_parts(data):
    """返回 (graph, workflow)；与 model_usage.parse_workflow_file 同一识别口径。"""
    if not isinstance(data, dict):
        return None, None
    graph = data.get("prompt") if isinstance(data.get("prompt"), dict) else None
    workflow = None
    if isinstance(data.get("workflow"), dict):
        workflow = data["workflow"]
    elif isinstance(data.get("nodes"), list):
        workflow = data
    elif graph is None and any(isinstance(value, dict) and value.get("class_type")
                               for value in data.values()):
        graph = data
    return graph, workflow


def structure(data):
    """返回 {ok, signature, node_count, edge_count, classes}；无法识别时 ok=False。"""
    graph, workflow = _graph_parts(data)
    nodes = collections.Counter()
    edges = collections.Counter()
    classes = collections.Counter()
    if isinstance(graph, dict):
        id_class = {}
        for node_id, node in graph.items():
            if not isinstance(node, dict):
                continue
            cls = _text(node.get("class_type"), 300)
            if not cls or cls in NOTE_CLASSES:
                continue
            id_class[str(node_id)] = cls
            nodes[cls] += 1
            classes[cls] += 1
        for node_id, node in graph.items():
            if not isinstance(node, dict):
                continue
            target = id_class.get(str(node_id))
            if not target:
                continue
            inputs = node.get("inputs")
            if not isinstance(inputs, dict):
                continue
            for value in inputs.values():
                if not isinstance(value, (list, tuple)) or len(value) < 2:
                    continue
                origin = id_class.get(str(value[0]))
                if origin:
                    edges[(origin, target)] += 1
    elif isinstance(workflow, dict) and isinstance(workflow.get("nodes"), list):
        id_class = {}
        for node in workflow.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            cls = _text(node.get("type"), 300)
            if not cls or cls in NOTE_CLASSES:
                continue
            node_id = node.get("id")
            if node_id is None:
                continue
            id_class[str(node_id)] = cls
            nodes[cls] += 1
            classes[cls] += 1
        for link in workflow.get("links") or []:
            if not isinstance(link, (list, tuple)) or len(link) < 5:
                continue
            origin = id_class.get(str(link[1]))
            target = id_class.get(str(link[3]))
            if origin and target:
                edges[(origin, target)] += 1
    if not nodes:
        return {"ok": False, "msg": "没有可识别的节点", "signature": "",
                "node_count": 0, "edge_count": 0, "classes": []}
    return {
        "ok": True, "signature": _canonical(nodes, edges),
        "node_count": sum(nodes.values()), "edge_count": sum(edges.values()),
        "classes": [name for name, _count in classes.most_common(MAX_CLASSES)],
        "nodes": dict(nodes), "edges": {("%s→%s" % key): count for key, count in edges.items()},
    }


def signature_file(path):
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return {"ok": False, "msg": "无法读取文件：%s" % str(e)[:160]}
    if size > MAX_BYTES:
        return {"ok": False, "msg": "文件超过 5MB"}
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except Exception as e:
        return {"ok": False, "msg": "JSON 解析失败：%s" % str(e)[:160]}
    return structure(data)


def _models(row):
    out = []
    for item in row.get("models") or []:
        text = _text(item, 500)
        if text and text not in out:
            out.append(text)
        if len(out) >= MAX_MODELS:
            break
    return out


def analyze(rows, cache=None):
    """rows 来自 model_usage.scan_workflows；cache 为 {path: {key, info}}，不修改入参。

    返回 {ok, groups, totals, truncated, warnings, cache}。
    """
    cache = cache if isinstance(cache, dict) else {}
    new_cache = {}
    files = []
    errors = []
    processed = 0
    truncated_files = False
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        path = _text(row.get("path"), 4096)
        if not path:
            continue
        if processed >= MAX_FILES:
            truncated_files = True
            break
        try:
            stat = os.stat(path)
        except OSError:
            errors.append({"path": path, "error": "文件不存在或无法读取"})
            continue
        processed += 1
        key = "%s:%s" % (stat.st_mtime_ns, stat.st_size)
        old = cache.get(path)
        if old and old.get("key") == key and isinstance(old.get("info"), dict):
            info = old["info"]
        else:
            info = signature_file(path)
        new_cache[path] = {"key": key, "info": info}
        if not info.get("ok"):
            errors.append({"path": path, "error": info.get("msg") or "解析失败"})
            continue
        files.append({
            "path": path,
            "title": _text(row.get("title") or os.path.basename(path), 500),
            "source": _text(row.get("source"), 40),
            "mtime": _int(row.get("mtime") or stat.st_mtime),
            "signature": info["signature"],
            "node_count": _int(info.get("node_count")),
            "edge_count": _int(info.get("edge_count")),
            "classes": list(info.get("classes") or []),
            "models": _models(row),
        })
    by_signature = {}
    for item in files:
        by_signature.setdefault(item["signature"], []).append(item)
    groups = []
    for signature, members in by_signature.items():
        if len(members) < 2:
            continue
        members.sort(key=lambda item: (-_int(item.get("mtime")), item["title"].casefold()))
        model_sets = [set(item["models"]) for item in members]
        common = set.intersection(*model_sets) if model_sets else set()
        union = set().union(*model_sets) if model_sets else set()
        groups.append({
            "signature": signature,
            "count": len(members),
            "node_count": max(item["node_count"] for item in members),
            "edge_count": max(item["edge_count"] for item in members),
            "classes": list(members[0]["classes"]),
            "same_models": all(models == model_sets[0] for models in model_sets),
            "models": sorted(union)[:MAX_MODELS],
            "model_diff": sorted(union - common)[:MAX_MODELS],
            "members": [{key: item[key] for key in
                         ("path", "title", "source", "mtime", "node_count", "edge_count", "models")}
                        for item in members[:MAX_MEMBERS]],
            "truncated": len(members) > MAX_MEMBERS,
        })
    groups.sort(key=lambda group: (-group["count"], group["members"][0]["title"].casefold()))
    total_groups = len(groups)
    kept = groups[:MAX_GROUPS]
    totals = {"files": len(files), "scanned": processed,
              "groups": total_groups, "grouped_files": sum(g["count"] for g in groups),
              "errors": len(errors)}
    warnings = []
    if truncated_files:
        warnings.append("工作流超过 %d 个，本次只分析前 %d 个" % (MAX_FILES, MAX_FILES))
    if total_groups > MAX_GROUPS:
        warnings.append("结构变体组共 %d 组，本次只显示前 %d 组" % (total_groups, MAX_GROUPS))
    if errors:
        warnings.append("有 %d 个工作流无法解析或读取，未参与分组" % len(errors))
    if not total_groups:
        warnings.append("没有发现同结构的多个工作流")
    return {
        "ok": True, "groups": kept, "totals": totals,
        "truncated": {"files": truncated_files, "groups": total_groups > MAX_GROUPS,
                      "members": any(g["truncated"] for g in groups)},
        "errors": errors[:20],
        "warnings": warnings,
        "cache": new_cache,
    }
