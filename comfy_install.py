# -*- coding: utf-8 -*-
"""受控安装：只把 ComfyUI-Manager 能识别的节点包交给 Manager；其余保持命令。

每次执行写 comfy_install_journal.json，记录执行前 custom_nodes 快照、结果与新增目录；
失败可把本次新增目录移入回收站。不执行任意 shell，不自动安装模型。
"""
import json
import os
import time
import urllib.request
import uuid

import comfy_repair
import comfy_runtime
import config

JOURNAL_FILE = "comfy_install_journal.json"
MAX_ENTRIES = 50


def _path():
    return os.path.join(config.APP_DIR, JOURNAL_FILE)


def load_journal():
    try:
        with open(_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {"entries": []}
    except (OSError, ValueError, TypeError):
        return {"entries": []}


def _save_journal(data):
    path = _path()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def snapshot(root):
    base = os.path.join(root or "", "custom_nodes")
    if not root or not os.path.isdir(base):
        return []
    try:
        return sorted(name for name in os.listdir(base)
                      if os.path.isdir(os.path.join(base, name)))
    except OSError:
        return []


def _manager_post(url, repo, timeout=20):
    endpoints = ("/api/manager/queue/install", "/manager/queue/install")
    last = ""
    for endpoint in endpoints:
        target = str(url or "").rstrip("/") + endpoint
        body = json.dumps({"repository": repo, "version": "latest"}).encode("utf-8")
        request = urllib.request.Request(
            target, data=body, method="POST",
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                return {"ok": 200 <= int(resp.status) < 300, "status": int(resp.status),
                        "endpoint": endpoint}
        except Exception as exc:
            last = str(exc)[:200]
    return {"ok": False, "error": last}


def preview(prepare):
    plan = comfy_repair.plan(prepare)
    if not plan.get("ok"):
        return plan
    executable = [step for step in plan.get("steps") or []
                  if (step.get("kind") == "node_pack" and step.get("repo"))
                  or (step.get("kind") == "model" and step.get("version_id"))]
    manual = [step for step in plan.get("steps") or [] if step not in executable]
    return {"ok": True, "plan": plan, "executable": executable, "manual": manual,
            "ready": not plan.get("blockers")}


def execute(cfg, prepare, step_ids=None, confirm=False, urlopen=None, trash_fn=None,
            download_fn=None):
    if not confirm:
        return {"ok": False, "need_confirm": True, "preview": preview(prepare),
                "msg": "受控安装会调用 ComfyUI-Manager；确认后才执行"}
    cfg = cfg or {}
    found = comfy_runtime.discover_root(cfg)
    root = found.get("root") or ""
    if not root or not os.path.isfile(os.path.join(root, "main.py")):
        return {"ok": False, "msg": "未找到 ComfyUI 根目录，不能执行安装"}
    plan = comfy_repair.plan(prepare)
    steps = [step for step in plan.get("steps") or []
             if (step.get("kind") == "node_pack" and step.get("repo"))
             or (step.get("kind") == "model" and step.get("version_id"))]
    if step_ids:
        wanted = {str(item) for item in step_ids}
        steps = [step for step in steps if step.get("id") in wanted]
    if not steps:
        return {"ok": False, "msg": "没有可通过 Manager 执行的节点包步骤",
                "manual": [step for step in plan.get("steps") or [] if step not in steps]}
    before = snapshot(root)
    entry = {"id": uuid.uuid4().hex[:12], "at": int(time.time()), "root": root,
             "before": before, "results": [], "status": "running"}
    journal = load_journal()
    journal.setdefault("entries", []).append(entry)
    journal["entries"] = journal["entries"][-MAX_ENTRIES:]
    _save_journal(journal)
    poster = urlopen or _manager_post
    for step in steps:
        if step.get("kind") == "model":
            if download_fn is None:
                result = {"ok": False, "error": "没有可用的模型下载入口"}
            else:
                try:
                    result = download_fn(step) or {}
                except Exception as exc:
                    result = {"ok": False, "error": str(exc)[:200]}
            entry["results"].append({"id": step.get("id"), "title": step.get("title"),
                                     "kind": "model", "ok": bool(result.get("ok")),
                                     "task_ids": list(result.get("task_ids") or []),
                                     "error": result.get("error") or result.get("msg")})
            continue
        try:
            result = poster(found.get("url") or "", step.get("repo"))
        except Exception as exc:
            result = {"ok": False, "error": str(exc)[:200]}
        entry["results"].append({"id": step.get("id"), "title": step.get("title"),
                                 "kind": "node_pack", "repo": step.get("repo"),
                                 "ok": bool(result.get("ok")),
                                 "status": result.get("status"),
                                 "error": result.get("error")})
    after = snapshot(root)
    entry["after"] = after
    entry["new_dirs"] = sorted(set(after) - set(before))
    failed = [row for row in entry["results"] if not row.get("ok")]
    entry["status"] = "failed" if failed else "done"
    entry["finished_at"] = int(time.time())
    _save_journal(journal)
    return {"ok": not failed, "id": entry["id"], "results": entry["results"],
            "new_dirs": entry["new_dirs"],
            "restart_required": any(row.get("kind") == "node_pack" and row.get("ok")
                                    for row in entry["results"]),
            "msg": ("受控安装已提交" if not failed else
                    "%d 个步骤提交失败；可回滚本次新增目录" % len(failed))}


def rollback(entry_id="", confirm=False, trash_fn=None):
    if not confirm:
        return {"ok": False, "need_confirm": True,
                "msg": "回滚只把本次新增的 custom_nodes 目录移入回收站；确认后才执行"}
    journal = load_journal()
    entry = next((row for row in journal.get("entries") or []
                  if str(row.get("id")) == str(entry_id)), None)
    if not entry:
        return {"ok": False, "msg": "安装记录不存在"}
    root = str(entry.get("root") or "")
    base = os.path.join(root, "custom_nodes")
    targets = []
    for name in entry.get("new_dirs") or []:
        candidate = os.path.abspath(os.path.join(base, name))
        if not os.path.normcase(candidate).startswith(
                os.path.normcase(os.path.abspath(base)) + os.sep):
            continue
        if name in (entry.get("before") or []):
            continue
        if os.path.isdir(candidate):
            targets.append(candidate)
    if not targets:
        return {"ok": True, "moved": 0, "msg": "没有需要回滚的新增目录"}
    if trash_fn is None:
        from gui import _recycle_to_trash
        trash_fn = _recycle_to_trash
    if not trash_fn(targets):
        return {"ok": False, "msg": "移入回收站失败，未做任何删除", "targets": targets}
    entry["status"] = "rolled_back"
    entry["rolled_back_at"] = int(time.time())
    entry["rolled_back"] = targets
    _save_journal(journal)
    return {"ok": True, "moved": len(targets), "targets": targets}
