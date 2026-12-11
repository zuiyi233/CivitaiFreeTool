# -*- coding: utf-8 -*-
"""output 目录图片源：把「本次生成的图」也变成选择器可挑的一档。

为什么不让前端直接传绝对路径：output 目录里可能有别的东西，路径必须由服务端
自己拼并在 root 内校验（`..`、绝对路径、符号链接穿越一律拒绝）。

只读：列目录、算尺寸/时间；收藏入库仍走 `save_to_reference_impl` → 桌面端。
"""

import os

import folder_paths

_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")
_MAX_FILES = 4000
_MAX_DEPTH = 4


def root():
    try:
        return folder_paths.get_output_directory()
    except Exception:
        return ""


def _is_image(name):
    return str(name).lower().endswith(_EXTS)


def _walk(root_dir):
    rows = []
    if not root_dir or not os.path.isdir(root_dir):
        return rows
    base_depth = root_dir.rstrip(os.sep).count(os.sep)
    for dirpath, dirnames, filenames in os.walk(root_dir):
        depth = dirpath.rstrip(os.sep).count(os.sep) - base_depth
        if depth >= _MAX_DEPTH:
            dirnames[:] = []
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if name.startswith(".") or not _is_image(name):
                continue
            full = os.path.join(dirpath, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            rel = os.path.relpath(full, root_dir).replace("\\", "/")
            rows.append({"rel": rel, "name": name, "size": st.st_size, "mtime": st.st_mtime})
            if len(rows) >= _MAX_FILES:
                return rows
    return rows


def list_images(q="", page=1, page_size=60, sort="time_desc"):
    """output 目录图片 → (总数, 当前页行, 是否被 _MAX_FILES 截断)。"""
    root_dir = root()
    rows = _walk(root_dir)
    capped = len(rows) >= _MAX_FILES
    needle = str(q or "").strip().lower()
    if needle:
        rows = [r for r in rows if needle in r["rel"].lower()]
    if sort == "time_asc":
        rows.sort(key=lambda r: r["mtime"])
    elif sort == "name_asc":
        rows.sort(key=lambda r: r["rel"].lower())
    elif sort == "size_desc":
        rows.sort(key=lambda r: r["size"], reverse=True)
    else:
        rows.sort(key=lambda r: r["mtime"], reverse=True)
    total = len(rows)
    page = max(1, int(page or 1))
    page_size = max(1, min(500, int(page_size or 60)))
    return total, rows[(page - 1) * page_size: page * page_size], capped


def resolve(rel):
    """相对名 → output 内的绝对路径；越界 / 不存在 / 非图片一律 None。"""
    rel = str(rel or "").strip().replace("\\", "/")
    if not rel or rel.startswith("/") or ".." in rel.split("/"):
        return None
    if not _is_image(rel):
        return None
    root_dir = root()
    if not root_dir:
        return None
    full = os.path.realpath(os.path.join(root_dir, rel))
    root_real = os.path.realpath(root_dir)
    if full != root_real and not full.startswith(root_real + os.sep):
        return None
    return full if os.path.isfile(full) else None


def public_row(row):
    rel = row["rel"]
    return {
        "src": "output",
        "image_id": rel,
        "filename": row["name"],
        "label": rel,
        "collection": "output",
        "base_model": "",
        "ratio": "",
        "width": None,
        "height": None,
        "starred": 0,
        "has_meta": 0,
        "path": rel,          # 快照里存相对名，执行前由 resolve 换绝对路径
        "size": row["size"],
        "mtime": row["mtime"],
        "preview": "/cftimg/preview?src=output&id=" + _quote(rel),
    }


def _quote(value):
    from urllib.parse import quote
    return quote(str(value), safe="")
