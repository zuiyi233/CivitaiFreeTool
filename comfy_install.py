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


def _payloads(repo):
    """Manager 的两种真实入参：CNR/注册表 id 优先，Git URL 作为显式降级。

    Manager 的 unknown 路径用 files[0] 的 basename 作为 node id；带 .git 的 URL
    会和注册表条目/已安装目录名不一致，所以降级 URL 去掉末尾 .git。
    """
    raw = str(repo or "").rstrip("/")
    name = os.path.basename(raw).removesuffix(".git")
    fallback = raw[:-4] if raw.lower().endswith(".git") else raw
    common = {"id": name, "channel": "default", "mode": "cache",
              "skip_post_install": False}
    return [
        {**common, "version": "latest", "selected_version": "latest"},
        {**common, "version": "unknown", "selected_version": "unknown",
         "files": [fallback]},
    ]


def _manager_start(url, timeout=20):
    """启动 Manager 队列；只入队不启动时任务不会真正执行。"""
    last = ""
    for endpoint in ("/manager/queue/start", "/api/manager/queue/start"):
        target = str(url or "").rstrip("/") + endpoint
        request = urllib.request.Request(
            target, data=b"{}", method="POST",
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                if int(resp.status) in (200, 201):
                    return {"ok": True, "status": int(resp.status), "endpoint": endpoint}
                last = "HTTP %s" % resp.status
        except Exception as exc:
            last = str(exc)[:200]
    return {"ok": False, "error": last}


def _manager_post(url, repo, timeout=20):
    """提交 Manager 安装并启动队列；不把 HTTP 200 当成安装完成。"""
    endpoints = ("/manager/queue/install", "/api/manager/queue/install")
    last = ""
    for payload in _payloads(repo):
        for endpoint in endpoints:
            target = str(url or "").rstrip("/") + endpoint
            body = json.dumps(payload).encode("utf-8")
            request = urllib.request.Request(
                target, data=body, method="POST",
                headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request, timeout=timeout) as resp:
                    if 200 <= int(resp.status) < 300:
                        started = _manager_start(url, timeout=timeout)
                        return {"ok": bool(started.get("ok")),
                                "status": int(resp.status), "endpoint": endpoint,
                                "mode": "cnr" if payload.get("version") == "latest" else "git",
                                "started": started,
                                "error": started.get("error") if not started.get("ok") else ""}
            except Exception as exc:
                last = str(exc)[:200]
                if "403" in last:
                    return {"ok": False, "status": 403, "error": last,
                            "msg": "Manager 的安全级别拒绝了安装；请在 ComfyUI-Manager 中检查允许级别"}
    return {"ok": False, "error": last}


def manager_status(url, timeout=5.0, urlopen=None):
    """读取 Manager 队列计数；只作为进度信号，不推断某个仓库一定装好。"""
    opener = urlopen or urllib.request.urlopen
    last = ""
    for endpoint in ("/manager/queue/status", "/api/manager/queue/status"):
        try:
            with opener(str(url or "").rstrip("/") + endpoint, timeout=timeout) as resp:
                body = resp.read()
            data = json.loads(body.decode("utf-8"))
            if not isinstance(data, dict):
                continue
            return {"ok": True, "endpoint": endpoint,
                    "total": int(data.get("total_count") or 0),
                    "done": int(data.get("done_count") or 0),
                    "in_progress": int(data.get("in_progress_count") or 0),
                    "processing": bool(data.get("is_processing"))}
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
            download_fn=None, status_fn=None):
    if not confirm:
        return {"ok": False, "need_confirm": True, "preview": preview(prepare),
                "msg": "受控安装会调用 ComfyUI-Manager；确认后才执行"}
    cfg = cfg or {}
    found = comfy_runtime.discover_root(cfg)
    root = found.get("root") or ""
    if not root or not os.path.isfile(os.path.join(root, "main.py")):
        return {"ok": False, "msg": "未找到 ComfyUI 根目录，不能执行安装"}
    manager_url = str(found.get("url") or cfg.get("comfyui_url")
                      or "http://127.0.0.1:8188").rstrip("/")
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
    has_node_steps = any(step.get("kind") == "node_pack" for step in steps)
    probe = (status_fn or (manager_status if urlopen is None else None)) if has_node_steps else None
    entry = {"id": uuid.uuid4().hex[:12], "at": int(time.time()), "root": root,
             "url": manager_url, "before": before, "results": [], "status": "running",
             "manager_before": probe(manager_url) if probe else {}}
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
            result = poster(manager_url, step.get("repo"))
        except Exception as exc:
            result = {"ok": False, "error": str(exc)[:200]}
        entry["results"].append({"id": step.get("id"), "title": step.get("title"),
                                 "kind": "node_pack", "repo": step.get("repo"),
                                 "ok": bool(result.get("ok")),
                                 "status": result.get("status"),
                                 "mode": result.get("mode"),
                                 "classes": list(step.get("classes") or []),
                                 "error": result.get("error")})
    after = snapshot(root)
    entry["after"] = after
    entry["new_dirs"] = sorted(set(after) - set(before))
    failed = [row for row in entry["results"] if not row.get("ok")]
    node_submitted = [row for row in entry["results"]
                      if row.get("kind") == "node_pack" and row.get("ok")]
    manager_after = probe(manager_url) if probe else {}
    entry["manager_after"] = manager_after
    if failed:
        entry["status"] = "failed"
    elif node_submitted:
        running = bool(manager_after.get("ok") and
                       (manager_after.get("processing") or
                        manager_after.get("total", 0) > manager_after.get("done", 0)))
        entry["status"] = "installing" if running or not manager_after.get("ok") else "submitted"
    else:
        entry["status"] = "done"
    entry["finished_at"] = int(time.time())
    _save_journal(journal)
    return {"ok": not failed, "id": entry["id"], "results": entry["results"],
            "new_dirs": entry["new_dirs"], "status": entry["status"],
            "manager": manager_after,
            "restart_required": bool(node_submitted) and entry["status"] != "failed",
            "msg": ("受控安装已提交，等待 Manager 完成" if entry["status"] in ("installing", "submitted")
                    else ("受控安装已完成" if not failed else
                          "%d 个步骤提交失败；可回滚本次新增目录" % len(failed)))}


def _entry(entry_id):
    journal = load_journal()
    return journal, next((row for row in journal.get("entries") or []
                          if str(row.get("id")) == str(entry_id)), None)


def refresh(entry_id, url="", status_fn=None):
    """刷新 Manager 队列快照；确认完成后把状态推进到 done，但不删除日志。"""
    journal, entry = _entry(entry_id)
    if not entry:
        return {"ok": False, "msg": "安装记录不存在"}
    target = str(url or entry.get("url") or "").strip()
    if not target:
        found = comfy_runtime.discover_root({})
        target = found.get("url") or "http://127.0.0.1:8188"
    probe = status_fn or manager_status
    manager = probe(target)
    entry["manager_last"] = manager
    entry["checked_at"] = int(time.time())
    root = str(entry.get("root") or "")
    if root:
        after = snapshot(root)
        entry["after"] = after
        entry["new_dirs"] = sorted(set(after) - set(entry.get("before") or []))
    node_rows = [row for row in entry.get("results") or []
                 if row.get("kind") == "node_pack" and row.get("ok")]
    if node_rows and manager.get("ok") and not manager.get("processing") \
            and int(manager.get("total") or 0) <= int(manager.get("done") or 0):
        entry["status"] = "done"
        entry["restart_required"] = True
    _save_journal(journal)
    return {"ok": True, "id": entry["id"], "status": entry.get("status"),
            "manager": manager,
            "restart_required": bool(entry.get("restart_required")),
            "new_dirs": list(entry.get("new_dirs") or []),
            "msg": "Manager 队列已空闲；如节点未出现，重启 ComfyUI 后再验证"
            if entry.get("status") == "done" else "Manager 仍在处理或状态未知"}


def verify(entry_id, url="", urlopen=None):
    """安装后验证：只读 /object_info，检查计划里的 class 是否已经加载。"""
    _journal, entry = _entry(entry_id)
    if not entry:
        return {"ok": False, "msg": "安装记录不存在"}
    target = str(url or entry.get("url") or "").strip()
    if not target:
        found = comfy_runtime.discover_root({})
        target = found.get("url") or "http://127.0.0.1:8188"
    wanted = sorted({str(cls) for row in entry.get("results") or []
                     if row.get("kind") == "node_pack"
                     for cls in (row.get("classes") or []) if str(cls)})
    if not wanted:
        return {"ok": True, "verified": True, "missing": [], "wanted": 0,
                "msg": "这次安装没有可核对的节点 class；请在工作流里重新检查"}
    opener = urlopen or urllib.request.urlopen
    try:
        with opener(target.rstrip("/") + "/object_info", timeout=8) as resp:
            body = resp.read(32 * 1024 * 1024)
        data = json.loads(body.decode("utf-8"))
    except Exception as exc:
        return {"ok": False, "msg": "读取 ComfyUI 节点列表失败：%s" % str(exc)[:180],
                "missing": wanted, "wanted": len(wanted)}
    loaded = set(data.keys()) if isinstance(data, dict) else set()
    missing = [cls for cls in wanted if cls not in loaded]
    return {"ok": not missing, "verified": not missing,
            "missing": missing, "wanted": len(wanted),
            "msg": "节点已加载" if not missing else
                   "仍有 %d 个节点未加载；请重启 ComfyUI 后再验证" % len(missing)}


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
