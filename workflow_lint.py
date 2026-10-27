# -*- coding: utf-8 -*-
"""工作流静态体检：重复节点 id、悬空连线、非法 slot、绝对路径、空提示词与孤立节点。

只读 JSON 文件；不修复、不改写、不执行、不联网。结论只描述文件结构，不代表工作流能运行。
"""
import json
import os
import re

MAX_FILES = 800
MAX_BYTES = 5 * 1024 * 1024
MAX_ISSUES = 100
MAX_LISTED_FILES = 200
NOTE_CLASSES = {"Note", "MarkdownNote"}
PROMPT_CLASSES = ("CLIPTextEncode",)
MAX_STRINGS_PER_NODE = 60

_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")


def _text(value, limit=300):
    return str(value or "").replace("\x00", "").strip()[:limit]


def _is_absolute(value):
    text = _text(value, 2000)
    if not text or _SCHEME_RE.match(text):
        return False
    if _DRIVE_RE.match(text) or text.startswith("\\\\"):
        return True
    return text.startswith("/") and not text.startswith("//") and len(text) > 1


def _is_prompt_class(cls):
    return any(name in cls for name in PROMPT_CLASSES)


def _parts(data):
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


def _strings(value, depth=0):
    """收集控件值里的字符串（递归最多 3 层、每节点限量），不返回原值。"""
    out = []
    if depth > 3:
        return out
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, (list, tuple)):
        for item in value:
            out.extend(_strings(item, depth + 1))
            if len(out) >= MAX_STRINGS_PER_NODE:
                break
    elif isinstance(value, dict):
        for item in value.values():
            out.extend(_strings(item, depth + 1))
            if len(out) >= MAX_STRINGS_PER_NODE:
                break
    return out[:MAX_STRINGS_PER_NODE]


def _ref_like(value, ids):
    """API inputs 里的 [node_id, slot] 引用；字符串列表不当作引用。"""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return False
    first, second = value
    if isinstance(first, bool):
        return False
    if isinstance(first, int):
        return True
    if isinstance(first, str):
        return first in ids or first.isdigit()
    return False


def lint_data(data):
    graph, workflow = _parts(data)
    issues = []
    truncated = False

    def add(severity, code, message, node_class="", node_id=""):
        nonlocal truncated
        if len(issues) >= MAX_ISSUES:
            truncated = True
            return
        issues.append({"severity": severity, "code": code, "message": message,
                       "node_class": _text(node_class, 200), "node_id": _text(node_id, 60)})

    edge_count = 0
    node_count = 0
    if isinstance(workflow, dict) and isinstance(workflow.get("nodes"), list):
        id_class = {}
        seen = set()
        for node in workflow.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            node_id = node.get("id")
            if node_id is None:
                add("error", "missing_node_id", "有节点缺少 id，无法检查连线")
                continue
            sid = str(node_id)
            cls = _text(node.get("type"), 200)
            node_count += 1
            if sid in seen:
                add("error", "duplicate_node_id", "节点 id 重复出现：%s" % sid, cls, sid)
                continue
            seen.add(sid)
            id_class[sid] = cls
        incoming = {sid: 0 for sid in id_class}
        outgoing = {sid: 0 for sid in id_class}
        for link in workflow.get("links") or []:
            if not isinstance(link, (list, tuple)) or len(link) < 5:
                add("error", "dangling_link", "有连线格式不完整（至少需要 5 个字段）")
                continue
            origin = str(link[1])
            target = str(link[3])
            origin_slot, target_slot = link[2], link[4]
            if not isinstance(origin_slot, int) or isinstance(origin_slot, bool) or origin_slot < 0:
                add("warning", "invalid_link_slot", "有连线的上游 slot 不是非负整数",
                    id_class.get(origin, ""), origin)
            if not isinstance(target_slot, int) or isinstance(target_slot, bool) or target_slot < 0:
                add("warning", "invalid_link_slot", "有连线的目标 slot 不是非负整数",
                    id_class.get(target, ""), target)
            origin_ok = origin in id_class
            target_ok = target in id_class
            if not origin_ok or not target_ok:
                missing = []
                if not origin_ok:
                    missing.append("上游节点 %s" % origin)
                if not target_ok:
                    missing.append("目标节点 %s" % target)
                add("error", "dangling_link", "连线引用了不存在的%s" % "、".join(missing),
                    id_class.get(target) or id_class.get(origin) or "", target if target_ok else origin)
                continue
            edge_count += 1
            outgoing[origin] += 1
            incoming[target] += 1
            if id_class[origin] in NOTE_CLASSES or id_class[target] in NOTE_CLASSES:
                add("info", "note_linked", "注释节点出现在连线端点上",
                    id_class[origin] if id_class[origin] in NOTE_CLASSES else id_class[target],
                    origin if id_class[origin] in NOTE_CLASSES else target)
        for node in workflow.get("nodes") or []:
            if not isinstance(node, dict) or node.get("id") is None:
                continue
            sid = str(node.get("id"))
            cls = _text(node.get("type"), 200)
            if cls in NOTE_CLASSES:
                continue
            if incoming.get(sid, 0) == 0 and outgoing.get(sid, 0) == 0:
                add("info", "isolated_node", "节点没有任何连线", cls, sid)
            values = _strings(node.get("widgets_values"))
            for value in values:
                if _is_absolute(value):
                    add("warning", "absolute_path", "控件值包含绝对路径", cls, sid)
                    break
            if _is_prompt_class(cls) and values and all(not value.strip() for value in values):
                add("info", "empty_prompt", "提示词节点的文本为空", cls, sid)
    elif isinstance(graph, dict):
        id_class = {}
        for node_id, node in graph.items():
            if not isinstance(node, dict):
                continue
            node_count += 1
            id_class[str(node_id)] = _text(node.get("class_type"), 200)
        incoming = {sid: 0 for sid in id_class}
        outgoing = {sid: 0 for sid in id_class}
        for node_id, node in graph.items():
            if not isinstance(node, dict):
                continue
            sid = str(node_id)
            cls = id_class.get(sid, "")
            inputs = node.get("inputs")
            if not isinstance(inputs, dict):
                continue
            for key, value in inputs.items():
                if _ref_like(value, id_class):
                    ref = str(value[0])
                    slot = value[1]
                    if not isinstance(slot, int) or isinstance(slot, bool) or slot < 0:
                        add("warning", "invalid_link_slot",
                            "输入 %s 的 slot 不是非负整数" % _text(key, 80), cls, sid)
                    if ref not in id_class:
                        add("error", "dangling_link",
                            "输入 %s 引用了不存在的节点 %s" % (_text(key, 80), ref), cls, sid)
                        continue
                    edge_count += 1
                    outgoing[sid] += 1
                    incoming[ref] += 1
                    if id_class[ref] in NOTE_CLASSES or cls in NOTE_CLASSES:
                        add("info", "note_linked", "注释节点出现在引用端点上", cls, sid)
                    continue
                if isinstance(value, str):
                    if _is_absolute(value):
                        add("warning", "absolute_path", "输入 %s 包含绝对路径" % _text(key, 80),
                            cls, sid)
                    elif _is_prompt_class(cls) and key in ("text", "prompt", "positive", "negative") \
                            and not value.strip():
                        add("info", "empty_prompt", "提示词输入 %s 为空" % _text(key, 80),
                            cls, sid)
        for sid, cls in id_class.items():
            if cls in NOTE_CLASSES:
                continue
            if incoming.get(sid, 0) == 0 and outgoing.get(sid, 0) == 0:
                add("info", "isolated_node", "节点没有任何引用", cls, sid)
    else:
        return {"ok": False, "msg": "没有可识别的节点", "issues": [],
                "counts": {"error": 0, "warning": 0, "info": 0},
                "node_count": 0, "edge_count": 0, "truncated": False}
    if node_count == 0:
        return {"ok": False, "msg": "没有可识别的节点", "issues": [],
                "counts": {"error": 0, "warning": 0, "info": 0},
                "node_count": 0, "edge_count": 0, "truncated": False}
    counts = {"error": 0, "warning": 0, "info": 0}
    for issue in issues:
        counts[issue["severity"]] = counts.get(issue["severity"], 0) + 1
    return {"ok": True, "issues": issues, "counts": counts,
            "node_count": node_count, "edge_count": edge_count, "truncated": truncated}


def lint_file(path):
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
    return lint_data(data)


def analyze(rows, cache=None):
    """rows 来自 model_usage.scan_workflows；cache 为 {path: {key, info}}，不修改入参。"""
    cache = cache if isinstance(cache, dict) else {}
    new_cache = {}
    files = []
    errors = []
    processed = 0
    clean = 0
    issue_files = 0
    totals = {"error": 0, "warning": 0, "info": 0}
    truncated_files = False
    truncated_list = False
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
            errors.append({"path": path, "title": _text(row.get("title"), 500),
                           "error": "文件不存在或无法读取"})
            continue
        processed += 1
        key = "%s:%s" % (stat.st_mtime_ns, stat.st_size)
        old = cache.get(path)
        if old and old.get("key") == key and isinstance(old.get("info"), dict):
            info = old["info"]
        else:
            info = lint_file(path)
        new_cache[path] = {"key": key, "info": info}
        if not info.get("ok"):
            errors.append({"path": path, "title": _text(row.get("title"), 500),
                           "error": info.get("msg") or "解析失败"})
            continue
        counts = info.get("counts") or {}
        total_issues = sum(counts.get(name, 0) for name in ("error", "warning", "info"))
        if not total_issues:
            clean += 1
            continue
        issue_files += 1
        for name in totals:
            totals[name] += int(counts.get(name) or 0)
        if len(files) >= MAX_LISTED_FILES:
            truncated_list = True
            continue
        files.append({
            "path": path,
            "title": _text(row.get("title") or os.path.basename(path), 500),
            "source": _text(row.get("source"), 40),
            "mtime": int(row.get("mtime") or stat.st_mtime),
            "node_count": int(info.get("node_count") or 0),
            "edge_count": int(info.get("edge_count") or 0),
            "counts": {"error": int(counts.get("error") or 0),
                       "warning": int(counts.get("warning") or 0),
                       "info": int(counts.get("info") or 0)},
            "issues": info.get("issues") or [],
            "truncated": bool(info.get("truncated")),
        })
    files.sort(key=lambda item: (-item["counts"]["error"], -item["counts"]["warning"],
                                 -item["counts"]["info"], item["title"].casefold()))
    warnings = []
    if truncated_files:
        warnings.append("工作流超过 %d 个，本次只扫描前 %d 个" % (MAX_FILES, MAX_FILES))
    if truncated_list:
        warnings.append("有问题的工作流超过 %d 个，本次只列出前 %d 个" % (
            MAX_LISTED_FILES, MAX_LISTED_FILES))
    if errors:
        warnings.append("有 %d 个工作流无法解析，见下方解析失败列表" % len(errors))
    return {
        "ok": True,
        "files": files,
        "errors": errors,
        "totals": {
            "files": processed,
            "clean": clean,
            "with_issues": issue_files,
            "error": totals["error"],
            "warning": totals["warning"],
            "info": totals["info"],
            "parse_errors": len(errors),
        },
        "truncated": truncated_files or truncated_list,
        "warnings": warnings,
        "cache": new_cache,
    }
