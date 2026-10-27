# -*- coding: utf-8 -*-
"""存储位置巡检：只读检查配置的目录是否存在、可写、链接、剩余空间与重复。

不建目录、不写探针文件、不改 ACL、不联网；读不到的空间一律标 unknown，
绝不当成「够用」。
"""
import os
import shutil
import time

import comfy_runtime
import image_gallery

FREE_WARN_RATIO = 0.95

GROUP_LABELS = {
    "models": "模型目录",
    "comfyui": "ComfyUI",
    "media": "媒体目录",
    "backup": "备份与恢复",
    "app": "应用数据",
}


def _abs(path):
    try:
        return os.path.abspath(os.path.expanduser(str(path)))
    except (TypeError, ValueError):
        return ""


def _volume(path):
    absolute = _abs(path)
    drive = os.path.splitdrive(absolute)[0]
    if drive:
        return drive.upper() if len(drive) == 2 and drive[1] == ":" else drive
    try:
        return "dev:%s" % os.stat(absolute).st_dev
    except (OSError, ValueError):
        return ""


def _space(path):
    """读剩余空间；目标不存在时向上找最近的已存在祖先，全失败返回 unknown。"""
    probe = _abs(path)
    seen = set()
    while probe and probe not in seen:
        seen.add(probe)
        try:
            usage = shutil.disk_usage(probe)
            total = int(usage.total)
            free = int(usage.free)
            ratio = float(usage.used) / total if total > 0 else None
            return free, total, ratio
        except (OSError, ValueError):
            parent = os.path.dirname(probe)
            if parent == probe or not parent:
                break
            probe = parent
    return None, None, None


def _check(group, key, label, raw_path):
    path = _abs(raw_path)
    exists = bool(path) and os.path.exists(path)
    is_dir = bool(path) and os.path.isdir(path)
    writable = os.access(path, os.W_OK) if exists else None
    reparse = bool(path) and (image_gallery.is_reparse_path(path) or os.path.islink(path))
    free, total, ratio = _space(path) if path else (None, None, None)
    warnings = []
    if not os.path.isabs(str(raw_path or "")):
        warnings.append("配置的是相对路径，已按当前工作目录解析")
    if not exists:
        warnings.append("目录不存在")
    elif not is_dir:
        warnings.append("路径不是目录")
    if exists and writable is False:
        warnings.append("目录只读或不可写")
    if reparse:
        warnings.append("目录是符号链接 / junction，写入可能落到别处")
    if ratio is not None and ratio >= FREE_WARN_RATIO:
        warnings.append("剩余空间低于 %d%%" % round((1 - FREE_WARN_RATIO) * 100))
    if free is None:
        warnings.append("无法读取剩余空间（unknown）")
    return {"key": key, "group": group, "group_label": GROUP_LABELS.get(group, group),
            "label": label, "path": path, "exists": exists, "is_dir": is_dir,
            "writable": writable, "reparse": reparse, "free_bytes": free,
            "total_bytes": total, "used_ratio": ratio, "volume": _volume(path),
            "warnings": warnings}


def _configured(cfg, key):
    value = cfg.get(key)
    return str(value or "").strip()


def inspect(cfg, app_dir=None):
    """返回只读巡检结果；cfg 只读，任何路径都不会被创建或修改。"""
    cfg = cfg or {}
    items = []
    unconfigured = []

    def add(group, key, label, raw):
        if str(raw or "").strip():
            items.append(_check(group, key, label, raw))

    models = cfg.get("models_dirs")
    models = models if isinstance(models, list) else ([models] if models else [])
    for i, raw in enumerate(models):
        add("models", "models-%d" % i, "模型目录 %d" % (i + 1), raw)
    add("comfyui", "comfyui-models", "ComfyUI models 根", _configured(cfg, "comfyui_models_root"))
    media = cfg.get("media_roots")
    media = media if isinstance(media, list) else ([media] if media else [])
    for i, raw in enumerate(media):
        add("media", "media-%d" % i, "媒体根 %d" % (i + 1), raw)
    if _configured(cfg, "archive_dir"):
        add("backup", "archive", "模型归档目录", _configured(cfg, "archive_dir"))
    else:
        unconfigured.append("模型归档目录")
    if _configured(cfg, "recovery_dir"):
        add("backup", "recovery", "恢复点目录", _configured(cfg, "recovery_dir"))
    else:
        unconfigured.append("恢复点目录")
    try:
        root = comfy_runtime.discover_root(cfg)
        root_path = str(root.get("root") or "").strip()
        root_warnings = list(root.get("warnings") or [])
    except Exception:
        root_path, root_warnings = "", []
    configured_root = _configured(cfg, "comfyui_root")
    if configured_root:
        items.append(_check("comfyui", "comfyui-root", "ComfyUI 根目录", configured_root))
    elif root_path:
        item = _check("comfyui", "comfyui-root", "ComfyUI 根目录", root_path)
        item["warnings"] = root_warnings + item["warnings"]
        items.append(item)
    if app_dir:
        add("app", "app-data", "应用数据目录", app_dir)

    path_groups = {}
    path_labels = {}
    volume_groups = {}
    for item in items:
        if item["path"]:
            key = os.path.normcase(os.path.realpath(item["path"]))
            path_groups.setdefault(key, []).append(item["key"])
            path_labels.setdefault(key, item["path"])
        if item["volume"]:
            volume_groups.setdefault(item["volume"], []).append(item["key"])
    duplicate_paths = [{"path": path_labels.get(key, ""), "path_keys": keys}
                       for key, keys in path_groups.items() if len(keys) > 1]
    same_volume = [{"volume": vol, "path_keys": keys}
                   for vol, keys in sorted(volume_groups.items()) if len(keys) > 1]

    warnings = []
    if duplicate_paths:
        warnings.append("有 %d 组配置指向同一目录（重复路径）" % len(duplicate_paths))
    if any(item["warnings"] for item in items):
        warnings.append("部分目录存在告警，详见逐项列表")
    groups = []
    for group, label in GROUP_LABELS.items():
        rows = [item for item in items if item["group"] == group]
        if rows:
            groups.append({"group": group, "label": label, "count": len(rows)})
    return {"ok": True, "generated_at": time.time(), "items": items, "groups": groups,
            "duplicate_paths": duplicate_paths, "same_volume": same_volume,
            "unconfigured": unconfigured, "warnings": warnings}
