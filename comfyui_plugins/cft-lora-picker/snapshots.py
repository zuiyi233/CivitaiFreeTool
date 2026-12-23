# -*- coding: utf-8 -*-
"""工作流快照：修复前一键留档、事后可回滚（本地 JSON，按份数上限淘汰）。

快照只存「前端序列化的工作流 JSON」，不存模型文件、不含凭据；
份数上限来自设置 `snapshots_max`，超出按时间顺序删最旧的。
"""

import json
import os
import re
import threading
import time
import uuid

from . import state

_ID_RE = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")
_SNAP_DIR = "snapshots"
_AT_LOCK = threading.Lock()
_LAST_AT_NS = 0


def _dir():
    path = os.path.join(state.data_dir(), _SNAP_DIR)
    os.makedirs(path, exist_ok=True)
    return path


def _path(sid):
    return os.path.join(_dir(), sid + ".json")


def create(workflow, label="", kind="manual"):
    """存一份快照；workflow 必须是可 JSON 序列化的对象，否则抛 ValueError。"""
    if not isinstance(workflow, (dict, list)):
        raise ValueError("workflow 必须是对象")
    global _LAST_AT_NS
    sid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    with _AT_LOCK:
        at_ns = time.time_ns()
        if at_ns <= _LAST_AT_NS:
            at_ns = _LAST_AT_NS + 1
        _LAST_AT_NS = at_ns
    meta = {
        "id": sid,
        "at": time.time(),
        # Windows 的 time.time() 分辨率可能只有一个系统时钟刻度；同一刻连续创建
        # 两份快照时 at 相同，列表顺序会退化成目录枚举顺序。用单调递增的 ns 排序键。
        "at_ns": at_ns,
        "label": str(label or "")[:120],
        "kind": str(kind or "manual")[:20],
        "workflow": workflow,
    }
    text = json.dumps(meta, ensure_ascii=False)
    target = _path(sid)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, target)
    prune()
    return public(meta)


def public(meta):
    workflow = meta.get("workflow")
    nodes = workflow.get("nodes") if isinstance(workflow, dict) else None
    return {
        "id": meta["id"],
        "at": meta.get("at"),
        "at_ns": meta.get("at_ns") or int(float(meta.get("at") or 0) * 1e9),
        "label": meta.get("label") or "",
        "kind": meta.get("kind") or "manual",
        "nodes": len(nodes or []) if isinstance(nodes, list) else None,
        "bytes": len(json.dumps(workflow, ensure_ascii=False)) if workflow is not None else 0,
    }


def list_all():
    rows = []
    for name in os.listdir(_dir()):
        if not name.endswith(".json"):
            continue
        sid = name[:-5]
        if not _ID_RE.match(sid):
            continue
        try:
            with open(os.path.join(_dir(), name), "r", encoding="utf-8") as fh:
                meta = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(meta, dict) and meta.get("id"):
            rows.append(public(meta))
    rows.sort(key=lambda r: (r.get("at_ns") or 0, r.get("id") or ""), reverse=True)
    return rows


def get(sid):
    sid = str(sid or "")
    if not _ID_RE.match(sid):
        return None
    try:
        with open(_path(sid), "r", encoding="utf-8") as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) else None


def delete(sid):
    sid = str(sid or "")
    if not _ID_RE.match(sid):
        return False
    try:
        os.remove(_path(sid))
        return True
    except OSError:
        return False


def prune(limit=None):
    max_keep = int(limit or state.config().get("snapshots_max") or 20)
    rows = list_all()
    removed = 0
    for row in rows[max_keep:]:
        if delete(row["id"]):
            removed += 1
    return removed
