# -*- coding: utf-8 -*-
"""LoRA 堆栈预设：把常用组合（名字 + 强度 + 启停）存下来，换工作流一键套用。

存储是插件状态目录里的 `presets.json`，不写进工作流文件，也不改模型文件。
预设只保存引用名与强度；名字对应的文件是否存在由节点执行时照常校验（Debug-First）。
"""

import re
import time
import uuid

from . import state

_FILE = "presets.json"
_MAX_PRESETS = 60
_MAX_ITEMS = 40


def _load():
    data = state.load(_FILE, {})
    items = data.get("items") if isinstance(data, dict) else None
    return list(items or []) if isinstance(items, list) else []


def _save(items):
    state.save(_FILE, {"items": items[:_MAX_PRESETS], "updated": time.time()})


def _clean_items(raw):
    out = []
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()[:400]
        if not name:
            continue
        try:
            sm = round(float(entry.get("sm", 1.0)), 3)
        except (TypeError, ValueError):
            sm = 1.0
        try:
            sc = round(float(entry.get("sc", sm)), 3)
        except (TypeError, ValueError):
            sc = sm
        out.append({"name": name, "sm": max(0.0, min(4.0, sm)),
                    "sc": max(0.0, min(4.0, sc)), "on": entry.get("on") is not False})
        if len(out) >= _MAX_ITEMS:
            break
    return out


def list_all():
    rows = []
    for item in _load():
        if isinstance(item, dict) and item.get("id"):
            rows.append({
                "id": item["id"],
                "name": item.get("name") or "未命名预设",
                "items": item.get("items") or [],
                "count": len(item.get("items") or []),
                "created": item.get("created"),
                "updated": item.get("updated"),
            })
    rows.sort(key=lambda r: r.get("updated") or 0, reverse=True)
    return rows


def save(preset):
    """新建或按 id 覆盖；名字重复时自动加序号，不静默覆盖别人的预设。"""
    preset = preset if isinstance(preset, dict) else {}
    items = _clean_items(preset.get("items"))
    if not items:
        raise ValueError("预设里没有可保存的 LoRA")
    name = str(preset.get("name") or "").strip()[:60] or "未命名预设"
    with_id = str(preset.get("id") or "").strip()
    presets = _load()
    now = time.time()
    if with_id:
        for existing in presets:
            if existing.get("id") == with_id:
                existing.update(name=name, items=items, updated=now)
                _save(presets)
                return {"id": with_id, "name": name, "items": items, "updated": now, "created": existing.get("created")}
    taken = {str(p.get("name") or "") for p in presets}
    final = name
    index = 2
    while final in taken:
        final = "%s (%d)" % (name, index)
        index += 1
    row = {"id": uuid.uuid4().hex[:10], "name": final, "items": items, "created": now, "updated": now}
    presets.append(row)
    _save(presets)
    return {"id": row["id"], "name": final, "items": items, "created": now, "updated": now}


def delete(preset_id):
    preset_id = str(preset_id or "")
    presets = _load()
    keep = [p for p in presets if p.get("id") != preset_id]
    if len(keep) == len(presets):
        return False
    _save(keep)
    return True


def rename(preset_id, name):
    preset_id = str(preset_id or "")
    name = str(name or "").strip()[:60]
    if not name:
        raise ValueError("名字不能为空")
    presets = _load()
    for preset in presets:
        if preset.get("id") == preset_id:
            preset["name"] = name
            preset["updated"] = time.time()
            _save(presets)
            return True
    return False


def conflicts(items, local_names=None):
    """预设与本地库的差异：缺失文件 / 重名。只报告，不替用户改。"""
    local = set(local_names or [])
    missing = [i["name"] for i in items or [] if local and i["name"] not in local]
    return {"missing": missing[:20], "missing_count": len(missing)}


def slug(value):
    return re.sub(r"[^\w\u4e00-\u9fff-]+", "-", str(value or ""))[:40].strip("-") or "preset"
