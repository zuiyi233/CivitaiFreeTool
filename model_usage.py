# -*- coding: utf-8 -*-
"""模型使用画像：把模型库、资源库与 ComfyUI 工作流引用汇总成只读报告。

只读：不移动/删除任何文件，不执行工作流或自定义节点代码。
匹配按 model_deps 的既有口径；文件名命中多份时视为“可能被使用”，不把任一
本地副本标成未使用。
"""
import json
import os
import time

import comfy_metadata
import comfy_runtime
import model_deps
import model_manager

MAX_WORKFLOWS = 2000
MAX_WORKFLOW_BYTES = 5 * 1024 * 1024
MAX_ERRORS = 30
MAX_UNRESOLVED = 50
MAX_REPORT_SAMPLES = 3
MAX_PROFILE_SAMPLES = 50
MAX_NODE_TYPES = 500
SAMPLE_NAME_LIMIT = 300


def _text(value, limit=4096):
    return str(value or "").replace("\x00", "").strip()[:limit]


def _norm(path):
    return os.path.normcase(os.path.normpath(os.path.abspath(str(path)))) if path else ""


def _mtime(path):
    try:
        return int(os.path.getmtime(path))
    except OSError:
        return 0


def workflow_files(cfg, history=()):
    """标准 ComfyUI 工作流目录 + CFT 分析历史；只返回存在的 .json。"""
    dirs = comfy_runtime.workflow_dirs(cfg or {})
    warnings = []
    items = []
    seen = set()
    truncated = False

    def add(path, source):
        nonlocal truncated
        if len(items) >= MAX_WORKFLOWS:
            truncated = True
            return
        path = _text(path, 4096)
        if not path or not path.lower().endswith(".json"):
            return
        key = _norm(path)
        if not key or key in seen or not os.path.isfile(path):
            return
        try:
            size = os.path.getsize(path)
        except OSError:
            return
        if size > MAX_WORKFLOW_BYTES:
            if len(warnings) < MAX_ERRORS:
                warnings.append("跳过超过 5MB 的工作流：%s" % os.path.basename(path))
            return
        seen.add(key)
        items.append({"path": os.path.abspath(path), "source": source})

    for root in dirs:
        for current, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(
                name for name in dirnames
                if not name.startswith(".") and name.casefold() not in ("__pycache__", "node_modules")
            )
            for name in sorted(filenames):
                add(os.path.join(current, name), "directory")
                if truncated:
                    break
            if truncated:
                break
        if truncated:
            break
    for path in history or []:
        add(path, "history")
        if truncated:
            break
    return {
        "items": items,
        "dirs": dirs,
        "truncated": truncated,
        "warnings": warnings,
        "history_count": len(history or []),
    }


def _workflow_node_types(graph=None, workflow=None):
    """轻量收集 class_type，供工作流库做节点就绪度；不解析参数、不读图片。"""
    out, seen = [], set()

    def add(value):
        text = _text(value, 300)
        if text and text not in seen and len(out) < MAX_NODE_TYPES:
            seen.add(text)
            out.append(text)

    if isinstance(graph, dict):
        source = graph.get("prompt") if isinstance(graph.get("prompt"), dict) else graph
        if isinstance(source, dict):
            for value in list(source.values())[:10000]:
                if isinstance(value, dict):
                    add(value.get("class_type"))
    if isinstance(workflow, dict):
        for node in (workflow.get("nodes") or [])[:10000]:
            if isinstance(node, dict):
                add(node.get("type"))
    return out


def parse_workflow_file(path):
    """解析单个 JSON 工作流；与工作流分析共用 comfy_metadata 的引用口径。"""
    try:
        if os.path.getsize(path) > MAX_WORKFLOW_BYTES:
            return {"ok": False, "msg": "文件超过 5MB", "node_types": []}
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except Exception as e:
        return {"ok": False, "msg": "JSON 解析失败: %s" % str(e)[:160],
                "node_types": []}
    if not isinstance(data, dict):
        return {"ok": False, "msg": "不是 ComfyUI 工作流对象", "node_types": []}
    graph = None
    workflow = None
    if isinstance(data.get("prompt"), dict):
        graph = data["prompt"]
    if isinstance(data.get("workflow"), dict):
        workflow = data["workflow"]
    elif isinstance(data.get("nodes"), list):
        workflow = data
    elif any(isinstance(v, dict) and v.get("class_type") for v in data.values()):
        graph = data
    if graph is None and workflow is None:
        return {"ok": False, "msg": "未找到工作流节点", "node_types": []}
    refs = comfy_metadata.extract_model_references(graph, workflow)
    node_count = 0
    if isinstance(workflow, dict) and isinstance(workflow.get("nodes"), list):
        node_count = len(workflow["nodes"])
    elif isinstance(graph, dict):
        node_count = len([v for v in graph.values() if isinstance(v, dict) and v.get("class_type")])
    return {
        "ok": True,
        "models": list(refs.get("models") or []),
        "disabled_models": list(refs.get("disabled_models") or []),
        "node_count": node_count,
        "node_types": _workflow_node_types(graph, workflow),
    }


def scan_workflows(cfg, history=(), cache=None):
    """扫描工作流引用；cache 按 路径→(mtime_ns,size) 复用已解析结果。"""
    listing = workflow_files(cfg, history)
    cache = cache if isinstance(cache, dict) else {}
    rows = []
    new_cache = {}
    errors = []
    for entry in listing["items"]:
        path = entry["path"]
        try:
            stat = os.stat(path)
            key = "%s:%s" % (stat.st_mtime_ns, stat.st_size)
        except OSError:
            continue
        old = cache.get(path)
        if (old and old.get("key") == key and isinstance(old.get("parsed"), dict)
                and "node_types" in old["parsed"]):
            parsed = old["parsed"]
        else:
            parsed = parse_workflow_file(path)
        new_cache[path] = {"key": key, "parsed": parsed}
        row = {
            "path": path,
            "title": os.path.basename(path),
            "mtime": int(stat.st_mtime),
            "source": entry["source"],
            "node_count": parsed.get("node_count") or 0,
            "node_types": list(parsed.get("node_types") or []),
            "models": list(parsed.get("models") or []),
            "disabled_models": list(parsed.get("disabled_models") or []),
            "error": "" if parsed.get("ok") else (parsed.get("msg") or "解析失败"),
        }
        if row["error"] and len(errors) < MAX_ERRORS:
            errors.append({"path": path, "error": row["error"]})
        rows.append(row)
    return {
        "items": rows,
        "files": len(rows),
        "dirs": listing["dirs"],
        "truncated": listing["truncated"],
        "warnings": listing["warnings"],
        "errors": errors,
        "history_count": listing["history_count"],
        "cache": new_cache,
        "scanned_at": int(time.time()),
    }


def _sample_text(value):
    return _text(value, SAMPLE_NAME_LIMIT)


def _resolve_paths(match):
    if not isinstance(match, dict):
        return [], False
    if match.get("ambiguous"):
        return [p for p in (match.get("paths") or []) if p], True
    if match.get("local") and match.get("path"):
        return [match["path"]], False
    return [], False


def _under(path, roots):
    if not roots:
        return True
    key = _norm(path)
    for root in roots:
        base = _norm(root)
        if not base:
            continue
        if key == base or key.startswith(base + os.sep):
            return True
    return False


def _row_meta(rows):
    meta = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        key = _norm(row.get("path"))
        if key and key not in meta:
            meta[key] = row
    return meta


def build_report(model_rows, media_rows=None, workflow_rows=None, coverage=None, roots=None,
                 sample_limit=MAX_REPORT_SAMPLES):
    """合成使用画像；报告与样本都是只读数据。"""
    index = model_deps.build_index(model_rows or [])
    meta = _row_meta(model_rows)
    roots = [r for r in (roots or []) if r]
    items = {}
    order = []
    for entry in index.get("entries") or []:
        path = entry.get("path") or ""
        key = _norm(path)
        if not key or key in items:
            continue
        row = meta.get(key) or {}
        try:
            size = int(row.get("size") or (os.path.getsize(path) if os.path.isfile(path) else 0))
        except (OSError, TypeError, ValueError):
            size = 0
        mtime = int(row.get("mtime") or _mtime(path) or 0)
        try:
            sidecar = bool(model_manager.find_info_file(path))
        except Exception:
            sidecar = False
        issue = ""
        if not os.path.isfile(path):
            issue = "missing"
        elif not _under(path, roots):
            issue = "outside_roots"
        items[key] = {
            "path": path, "name": entry.get("name") or os.path.basename(path),
            "stem": entry.get("stem") or "", "type": entry.get("type") or "",
            "base": entry.get("base") or "", "size": size, "mtime": mtime,
            "model_id": entry.get("model_id") or "", "version_id": entry.get("version_id") or "",
            "has_sidecar": sidecar, "path_issue": issue,
            "_media": {}, "_workflows": {}, "_media_samples": [], "_workflow_samples": [],
            "_last": 0,
        }
        order.append(key)

    unresolved = {}

    def hit(paths, ambiguous, kind, sample, stamp):
        for path in paths:
            key = _norm(path)
            item = items.get(key)
            if not item:
                continue
            if kind == "media":
                item["_media"][sample["key"]] = True
                if len(item["_media_samples"]) < sample_limit:
                    item["_media_samples"].append({**sample, "ambiguous": ambiguous})
            else:
                item["_workflows"][sample["key"]] = True
                if len(item["_workflow_samples"]) < sample_limit:
                    item["_workflow_samples"].append({**sample, "ambiguous": ambiguous})
            if stamp and stamp > item["_last"]:
                item["_last"] = int(stamp)

    for row in media_rows or []:
        if not isinstance(row, dict):
            continue
        row_id = row.get("id")
        media_path = _text(row.get("path"))
        media_name = _text(row.get("filename") or os.path.basename(media_path))
        stamp = int(row.get("mtime") or 0)
        seen_hits = set()
        for ref in model_deps.media_refs(row):
            match = model_deps.match_ref(index, ref)
            paths, ambiguous = _resolve_paths(match)
            if not paths:
                name = _text(ref, 200)
                if name and name.casefold() not in unresolved:
                    unresolved[name.casefold()] = name
                continue
            for path in paths:
                key = _norm(path)
                if key in seen_hits:
                    continue
                seen_hits.add(key)
                hit([path], ambiguous, "media", {
                    "key": str(row_id if row_id is not None else media_path),
                    "id": row_id, "path": media_path, "filename": media_name,
                    "mtime": stamp, "kind": "media",
                }, stamp)

    for row in workflow_rows or []:
        if not isinstance(row, dict):
            continue
        workflow_path = _text(row.get("path"))
        stamp = int(row.get("mtime") or 0)
        title = _text(row.get("title") or os.path.basename(workflow_path), SAMPLE_NAME_LIMIT)
        seen_hits = set()
        for ref in row.get("models") or []:
            match = model_deps.match_ref(index, ref)
            paths, ambiguous = _resolve_paths(match)
            if not paths:
                name = _text(ref, 200)
                if name and name.casefold() not in unresolved:
                    unresolved[name.casefold()] = name
                continue
            for path in paths:
                key = _norm(path)
                if key in seen_hits:
                    continue
                seen_hits.add(key)
                hit([path], ambiguous, "workflow", {
                    "key": workflow_path, "path": workflow_path, "title": title,
                    "mtime": stamp, "kind": "workflow",
                }, stamp)

    by_model = {}
    for key in order:
        item = items[key]
        if item["model_id"]:
            by_model.setdefault("id:" + item["model_id"], []).append(key)
    by_identity = {}
    for key in order:
        item = items[key]
        if item["model_id"] and item["version_id"]:
            ident = "v:%s:%s" % (item["model_id"], item["version_id"])
        elif item["name"]:
            ident = "name:" + item["name"].casefold()
        else:
            ident = "path:" + key
        by_identity.setdefault(ident, []).append(key)

    duplicate_group = {}
    for ident, keys in by_identity.items():
        if len(keys) > 1:
            for key in keys:
                duplicate_group[key] = ident

    version_ids = {}
    for group, keys in by_model.items():
        versions = sorted({items[k]["version_id"] for k in keys if items[k]["version_id"]})
        for key in keys:
            version_ids[key] = versions or ([items[key]["version_id"]] if items[key]["version_id"] else [])

    out_items = []
    for key in order:
        item = items[key]
        usage = len(item["_media"]) + len(item["_workflows"])
        sample = {
            "path": item["path"], "name": item["name"], "type": item["type"],
            "base": item["base"], "size": item["size"], "mtime": item["mtime"],
            "usage_count": usage,
            "media_count": len(item["_media"]),
            "workflow_count": len(item["_workflows"]),
            "last_used": item["_last"],
            "model_id": item["model_id"], "version_id": item["version_id"],
            "version_ids": version_ids.get(key, [item["version_id"]] if item["version_id"] else []),
            "duplicate_group": duplicate_group.get(key, ""),
            "path_issue": item["path_issue"],
            "has_sidecar": item["has_sidecar"],
            "media_samples": item["_media_samples"],
            "workflow_samples": item["_workflow_samples"],
        }
        out_items.append(sample)

    coverage = dict(coverage or {})
    media_ready = bool(coverage.get("media_ready"))
    media_no_meta = int(coverage.get("media_no_meta") or 0)
    workflow_scanned = int(coverage.get("workflows_scanned") or 0)
    workflow_dirs = list(coverage.get("workflow_sources") or [])
    workflow_truncated = bool(coverage.get("workflows_truncated"))
    unused_reliable = bool(media_ready and not coverage.get("media_truncated")
                           and media_no_meta == 0 and (workflow_dirs or workflow_scanned)
                           and not workflow_truncated)
    coverage["unused_reliable"] = unused_reliable
    notes = list(coverage.get("notes") or [])
    if not media_ready:
        notes.append("资源库没有可用的已解析条目，未引用结论不完整；请先扫描资源库。")
    elif coverage.get("media_truncated"):
        notes.append("资源库条目超过本次扫描上限，未引用结论不完整。")
    if media_no_meta:
        notes.append("资源库有 %d 个文件没有生成元数据，可能含有未计入的模型引用。" % media_no_meta)
    if not workflow_dirs and not workflow_scanned:
        notes.append("未找到 ComfyUI 工作流目录，也没有分析过的 JSON 工作流；工作流引用未覆盖。")
    if workflow_truncated:
        notes.append("工作流文件超过本次扫描上限，工作流引用未覆盖全部文件。")
    if unresolved:
        notes.append("有 %d 个资源/工作流引用未匹配本地模型。" % len(unresolved))
    coverage["notes"] = notes

    unused = [item for item in out_items
              if item["usage_count"] == 0 and not item["path_issue"]]
    path_issues = [item for item in out_items if item["path_issue"]]
    missing_sidecar = [item for item in out_items
                       if item["path_issue"] != "missing" and not item["has_sidecar"]]
    multi_version = []
    for group, keys in by_model.items():
        versions = sorted({items[k]["version_id"] for k in keys if items[k]["version_id"]})
        if len(versions) > 1:
            first = items[keys[0]]
            multi_version.append({
                "model_id": first["model_id"],
                "name": first["name"],
                "versions": versions,
                "count": len(keys),
                "size": sum(items[k]["size"] for k in keys),
                "paths": [items[k]["path"] for k in keys],
            })
    return {
        "coverage": coverage,
        "items": out_items,
        "unused": unused,
        "multi_version": multi_version,
        "path_issues": path_issues,
        "missing_sidecar": missing_sidecar,
        "unresolved_refs": sorted(unresolved.values())[:MAX_UNRESOLVED],
    }
