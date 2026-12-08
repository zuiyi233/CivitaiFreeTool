# -*- coding: utf-8 -*-
"""ComfyUI 环境修复计划：把工作流准备结果变成可读、可复制的步骤。

只读：不安装节点包、不下载模型、不执行命令。节点包命令只含公开 repo 地址；
模型步骤复用依赖面板的下载参数，真正下载仍由用户确认。
"""
import hashlib
import json
import os
import re
import time

MAX_STEPS = 100
SESSION_FILE = "repair_sessions.json"
MAX_SESSIONS = 200
SESSION_STATUSES = ("done", "skipped")


def _repo(value):
    text = str(value or "").strip()
    if re.match(r"^https://[^\s\"']+$", text):
        return text
    return ""


def _title(value):
    return str(value or "").strip()[:200]


def plan(prepare):
    """prepare = workflow_prepare() 的返回值；生成 steps/blockers。"""
    if not isinstance(prepare, dict) or not prepare.get("ok"):
        return {"ok": False, "msg": (prepare or {}).get("msg") or "准备计划不可用",
                "steps": [], "blockers": []}
    environment = prepare.get("environment") if isinstance(prepare.get("environment"), dict) else {}
    nodes = prepare.get("nodes") if isinstance(prepare.get("nodes"), dict) else {}
    models = prepare.get("models") if isinstance(prepare.get("models"), dict) else {}
    steps, blockers = [], []

    for pack in environment.get("missing_packs") or []:
        if not isinstance(pack, dict):
            continue
        title = _title(pack.get("title") or pack.get("name"))
        repo = _repo(pack.get("repo") or pack.get("url"))
        classes = [str(item) for item in (pack.get("classes") or [])][:20]
        if not title and not repo:
            continue
        steps.append({
            "kind": "node_pack", "title": title or repo, "repo": repo,
            "classes": classes,
            "command": ("git clone %s" % repo) if repo else "",
            "hint": "在 ComfyUI Manager 里搜索安装，或把仓库克隆到 custom_nodes 后重启。",
        })
    missing_nodes = [str(item) for item in (nodes.get("missing") or [])][:50]
    if missing_nodes and not steps:
        steps.append({"kind": "node_classes", "title": "%d 类节点缺失" % len(missing_nodes),
                      "classes": missing_nodes, "command": "",
                      "hint": "先确认节点包来源，再安装；不要盲目装未知仓库。"})

    for item in models.get("items") or []:
        if not isinstance(item, dict) or item.get("local") or not item.get("can_download"):
            continue
        download = item.get("download") if isinstance(item.get("download"), dict) else {}
        if not download.get("version_id"):
            continue
        steps.append({
            "kind": "model", "title": _title(item.get("name") or download.get("name")),
            "model_id": str(download.get("model_id") or ""),
            "version_id": str(download.get("version_id") or ""),
            "file_ids": [str(x) for x in (download.get("file_ids") or [])],
            "command": "",
            "hint": "用依赖面板下载到对应类型目录；不会自动开始。",
        })

    paths = prepare.get("paths") if isinstance(prepare.get("paths"), dict) else {}
    if not paths.get("ok"):
        blockers.append({"kind": "paths",
                         "msg": "models 根目录不可用：%s" % (
                             "；".join(str(w) for w in (paths.get("warnings") or [])) or "未找到"),
                         "hint": "先在设置里选择 ComfyUI models 根目录，并确认可写。"})
    for blocker in prepare.get("blockers") or []:
        if not isinstance(blocker, dict):
            continue
        if blocker.get("code") in ("models_root_missing", "models_root_unwritable"):
            continue
        blockers.append({"kind": str(blocker.get("code") or ""),
                         "msg": str(blocker.get("label") or "")[:300],
                         "hint": "修复后重新生成准备计划。"})

    steps = steps[:MAX_STEPS]
    unique, seen = [], set()
    for step in steps:
        step["id"] = _step_id(step)
        if step["id"] in seen:
            continue
        seen.add(step["id"])
        unique.append(step)
    steps = unique
    return {"ok": True, "ready": not steps and not blockers,
            "steps": steps, "blockers": blockers[:50],
            "warnings": list(prepare.get("warnings") or [])[:30]}


def _step_id(step):
    seed = "|".join([str(step.get("kind") or ""), str(step.get("title") or ""),
                     str(step.get("repo") or ""), str(step.get("model_id") or ""),
                     str(step.get("version_id") or ""),
                     ",".join(str(item) for item in (step.get("classes") or [])[:20]),
                     ",".join(str(item) for item in (step.get("file_ids") or [])[:20])])
    return "step-" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]


def _session_key(path):
    return os.path.normcase(os.path.abspath(str(path or "")))


def load_sessions(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, TypeError):
        data = {}
    sessions = data.get("sessions") if isinstance(data, dict) else {}
    return {"sessions": sessions if isinstance(sessions, dict) else {}}


def save_sessions(path, data):
    sessions = (data or {}).get("sessions") or {}
    if len(sessions) > MAX_SESSIONS:
        keep = sorted(sessions.items(), key=lambda item: int(
            (item[1] or {}).get("updated_at") or 0), reverse=True)[:MAX_SESSIONS]
        sessions = dict(keep)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump({"sessions": sessions}, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def session_get(data, workflow):
    entry = ((data or {}).get("sessions") or {}).get(_session_key(workflow)) or {}
    steps = entry.get("steps") if isinstance(entry.get("steps"), dict) else {}
    return {str(key): status for key, status in steps.items()
            if status in SESSION_STATUSES}


def session_set(data, workflow, step_id, status):
    step_id = str(step_id or "").strip()[:80]
    status = str(status or "").strip().lower()
    if not step_id:
        raise ValueError("步骤 id 不能为空")
    if status not in SESSION_STATUSES:
        raise ValueError("状态只能是 done 或 skipped")
    data = data if isinstance(data, dict) else {}
    sessions = data.setdefault("sessions", {})
    key = _session_key(workflow)
    entry = sessions.setdefault(key, {"workflow": str(workflow or ""),
                                      "steps": {}, "updated_at": 0})
    entry.setdefault("steps", {})[step_id] = status
    entry["updated_at"] = int(time.time())
    return entry


def session_clear(data, workflow):
    sessions = (data or {}).get("sessions") or {}
    return sessions.pop(_session_key(workflow), None)
