# -*- coding: utf-8 -*-
"""媒体缓存只读计划：孤儿海报与无主 `.images` 目录。

只读：不创建目录、不移动或删除文件；海报只按既有键规则比对，不读图片内容。
"""
import os

import media_library
import storage_report

MAX_IMAGES_DIRS = 20000
MAX_SIZED_DIRS = 200
MAX_PLAN_ITEMS = 500


def _is_reparse(path):
    return storage_report._is_reparse(path)


def _poster_key(path):
    return os.path.splitext(os.path.basename(media_library.poster_path(path)))[0].casefold()


def orphan_posters(poster_dir, valid_paths, missing_paths):
    """对比媒体行键：无对应行的海报可回收；缺失行的海报先保留并单列。"""
    out = {"posters": [], "retained_missing": [], "warnings": [], "scanned": 0,
           "truncated": False}
    if not poster_dir:
        return out
    target = os.path.abspath(poster_dir)
    if not os.path.isdir(target):
        out["warnings"].append("海报缓存目录不存在")
        return out
    if _is_reparse(target):
        out["warnings"].append("海报缓存目录是符号链接或 junction，已跳过")
        return out
    known_valid = {_poster_key(path) for path in valid_paths or [] if str(path or "").strip()}
    known_missing = {_poster_key(path) for path in missing_paths or [] if str(path or "").strip()}
    try:
        names = sorted(os.listdir(target))
    except OSError as e:
        out["warnings"].append("海报缓存目录读取失败：%s" % type(e).__name__)
        return out
    for name in names:
        if out["scanned"] >= 200000:
            out["truncated"] = True
            out["warnings"].append("海报缓存达到扫描上限，结果已截断")
            break
        full = os.path.join(target, name)
        try:
            if _is_reparse(full) or not os.path.isfile(full):
                continue
        except OSError:
            continue
        if not name.casefold().endswith(".jpg"):
            out["warnings"].append("忽略非海报文件：%s" % name[:120])
            continue
        out["scanned"] += 1
        key = os.path.splitext(name)[0].casefold()
        if key in known_valid or key in known_missing:
            if key in known_missing:
                out["retained_missing"].append({"name": name, "path": full})
            continue
        try:
            size = int(os.path.getsize(full))
        except OSError:
            size = 0
        out["posters"].append({"name": name, "path": full, "size": size})
    return out


def orphan_images_dirs(roots, exts, max_dirs=MAX_IMAGES_DIRS, max_sized=MAX_SIZED_DIRS):
    """在媒体根下找 `<名>.images/`，同目录没有任何同名媒体文件时列为孤儿。"""
    out = {"dirs": [], "warnings": [], "scanned": 0, "truncated": False}
    wanted = {str(ext).casefold() for ext in exts or [] if str(ext).strip()}
    if not wanted:
        return out
    try:
        max_dirs = max(1, int(max_dirs))
        max_sized = max(0, int(max_sized))
    except (TypeError, ValueError, OverflowError):
        max_dirs, max_sized = MAX_IMAGES_DIRS, MAX_SIZED_DIRS
    for root in roots or []:
        text = str(root or "").strip()
        if not text:
            continue
        target = os.path.abspath(text)
        if not os.path.isdir(target):
            out["warnings"].append("媒体目录不存在：%s" % target)
            continue
        if _is_reparse(target):
            out["warnings"].append("媒体目录是符号链接或 junction，已跳过：%s" % target)
            continue
        try:
            for dirpath, dirnames, _filenames in os.walk(target):
                if out["scanned"] >= max_dirs:
                    out["truncated"] = True
                    break
                keep = []
                for name in dirnames:
                    full = os.path.join(dirpath, name)
                    if _is_reparse(full):
                        continue
                    if not name.casefold().endswith(".images"):
                        keep.append(name)
                        continue
                    base = full[:-len(".images")]
                    if any(os.path.isfile(base + ext) for ext in wanted):
                        continue          # 有同名媒体，目录有主；也不进入它内部继续扫
                    usage = {"bytes": 0, "files": 0, "truncated": False}
                    if len(out["dirs"]) < max_sized:
                        usage = storage_report.walk_usage(full, max_seconds=1.0)
                    out["dirs"].append({
                        "name": name, "path": full, "size": int(usage.get("bytes") or 0),
                        "files": int(usage.get("files") or 0),
                        "truncated": bool(usage.get("truncated")),
                    })
                dirnames[:] = keep
                out["scanned"] += 1
                if out["truncated"]:
                    break
        except OSError as e:
            out["warnings"].append("媒体目录读取失败：%s" % type(e).__name__)
        if out["truncated"]:
            out["warnings"].append("媒体目录达到扫描上限，结果已截断")
            break
    return out


def allowed_items(plan):
    """计划 → {normcase abspath: kind}，供回收接口整批校验。"""
    return {key: kind for key, (kind, _path) in _index_plan(plan).items()}


def plan_paths(plan):
    """计划 → {normcase abspath: 计划里展示的原始路径}，用于回传结果。"""
    return {key: path for key, (_kind, path) in _index_plan(plan).items()}


def _index_plan(plan):
    items = {}
    for item in (plan.get("orphans", {}) or {}).get("posters", []) or []:
        path = str(item.get("path") or "").strip()
        if path:
            items[os.path.normcase(os.path.abspath(path))] = ("poster", path)
    for item in (plan.get("orphans", {}) or {}).get("images", []) or []:
        path = str(item.get("path") or "").strip()
        if path:
            items[os.path.normcase(os.path.abspath(path))] = ("images", path)
    return items
