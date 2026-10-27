# -*- coding: utf-8 -*-
"""智能相册：把资源库筛选组合保存成命名 JSON。

只保存筛选条件，不保存路径/根 id/选中状态；不复制、不移动、不删除任何文件。
写入使用临时文件 + os.replace；文件损坏时列表降级为空并告警，保存/删除拒绝覆盖原文件。
"""
import json
import os
import re
import tempfile
import time

FILE_VERSION = 1
MAX_ALBUMS = 100
LIST_LIMIT = 30
MAX_NAME = 40
MAX_FILTER_BYTES = 64 * 1024
MAX_LIST_VALUES = 20
SORT_KEYS = {"time_desc", "time_asc", "name_asc", "size_desc", "added_desc"}
GROUP_KEYS = {"", "date", "checkpoint", "dir"}
SIZE_RE = re.compile(r"\d+x\d+")


def _text(value, limit=4096):
    return str(value or "").replace("\x00", "").strip()[:limit]


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _float(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _truth(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _values(value):
    if isinstance(value, (list, tuple)):
        return list(value)
    if value is None:
        return []
    return [value]


def _dir_value(value):
    raw = _text(value, 1000).replace("\\", "/")
    if raw == "":
        return ""
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        return None
    text = raw.strip("/")
    if not text:
        return None
    if any(part == ".." for part in text.split("/")):
        return None
    return text


def normalize_filters(filters):
    """返回 (clean, warnings)；不写盘。未知键/越界值丢弃并在 warnings 说明。"""
    warnings = []
    if not isinstance(filters, dict):
        return {}, ["筛选条件不是对象，已按空条件保存"]
    unknown = sorted(set(filters) - {
        "kind", "checkpoints", "loras", "dirs", "tag_ids", "collection_ids",
        "starred", "no_meta", "q",
        "sort", "group_by", "samplers", "schedulers", "sizes", "duration_min", "duration_max",
    })
    if unknown:
        warnings.append("已忽略不支持的筛选键：%s" % "、".join(unknown))
    clean = {}

    kind = _text(filters.get("kind"), 20).lower()
    if kind in ("image", "video"):
        clean["kind"] = kind

    for key in ("checkpoints", "loras", "samplers", "schedulers"):
        out = []
        for item in _values(filters.get(key))[:MAX_LIST_VALUES]:
            text = _text(item, 500)
            if text and text not in out:
                out.append(text)
        if len(_values(filters.get(key))) > 1 and key in ("checkpoints", "loras"):
            out = out[:1]
            if len(_values(filters.get(key))) > 1:
                warnings.append("当前筛选控件一次只能表达一个%s，相册已保存第一个值"
                                % ("底模" if key == "checkpoints" else "LoRA"))
        if out:
            clean[key] = out

    dirs = []
    for item in _values(filters.get("dirs"))[:MAX_LIST_VALUES]:
        text = _dir_value(item)
        if text is None:
            warnings.append("已忽略不安全的文件夹筛选值：%s" % _text(item, 200))
            continue
        if text not in dirs:
            dirs.append(text)
    if dirs:
        clean["dirs"] = dirs

    tag_ids = []
    for item in _values(filters.get("tag_ids"))[:MAX_LIST_VALUES]:
        value = _int(item)
        if value > 0 and value not in tag_ids:
            tag_ids.append(value)
    if len(_values(filters.get("tag_ids"))) > 1:
        tag_ids = tag_ids[:1]
        warnings.append("当前筛选控件一次只能表达一个标签，相册已保存第一个值")
    if tag_ids:
        clean["tag_ids"] = tag_ids

    collection_ids = []
    for item in _values(filters.get("collection_ids"))[:MAX_LIST_VALUES]:
        value = _int(item)
        if value > 0 and value not in collection_ids:
            collection_ids.append(value)
    if len(_values(filters.get("collection_ids"))) > 1:
        collection_ids = collection_ids[:1]
        warnings.append("当前筛选控件一次只能表达一个合集，相册已保存第一个值")
    if collection_ids:
        clean["collection_ids"] = collection_ids

    sizes = []
    for item in _values(filters.get("sizes"))[:MAX_LIST_VALUES]:
        text = _text(item, 40)
        if SIZE_RE.fullmatch(text) and text not in sizes:
            sizes.append(text)
        elif text:
            warnings.append("已忽略不合法的尺寸：%s" % text[:40])
    if sizes:
        clean["sizes"] = sizes

    if _truth(filters.get("starred")):
        clean["starred"] = True
    if _truth(filters.get("no_meta")):
        clean["no_meta"] = True
    q = _text(filters.get("q"), 200)
    if q:
        clean["q"] = q
    sort = _text(filters.get("sort"), 30)
    if sort in SORT_KEYS:
        clean["sort"] = sort
    group_by = _text(filters.get("group_by"), 30)
    if group_by in GROUP_KEYS:
        clean["group_by"] = group_by

    low = _float(filters.get("duration_min"))
    high = _float(filters.get("duration_max"))
    if low is not None and low < 0:
        warnings.append("已忽略负的时长下限")
        low = None
    if high is not None and high < 0:
        warnings.append("已忽略负的时长上限")
        high = None
    if low is not None and high is not None and low > high:
        warnings.append("时长下限大于上限，已同时忽略")
        low = high = None
    if low is not None:
        clean["duration_min"] = low
    if high is not None:
        clean["duration_max"] = high

    if len(json.dumps(clean, ensure_ascii=False)) > MAX_FILTER_BYTES:
        return {}, ["筛选条件过大，未保存"]
    return clean, warnings


def empty_data():
    return {"version": FILE_VERSION, "albums": []}


def load(path):
    """只读加载；返回 {albums, warnings, fatal}。损坏时 albums 为空且 fatal=True。"""
    result = {"albums": [], "warnings": [], "fatal": False}
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
    except FileNotFoundError:
        return result
    except Exception as e:
        result["warnings"].append("相册文件读取失败，已按空列表处理：%s" % str(e)[:160])
        result["fatal"] = True
        return result
    if not isinstance(raw, dict) or _int(raw.get("version")) != FILE_VERSION:
        result["warnings"].append("相册文件版本不支持，已按空列表处理")
        result["fatal"] = True
        return result
    items = raw.get("albums")
    if not isinstance(items, list):
        result["warnings"].append("相册文件 albums 无效，已按空列表处理")
        result["fatal"] = True
        return result
    seen = set()
    for item in items[:MAX_ALBUMS]:
        if not isinstance(item, dict):
            continue
        name = _text(item.get("name"), MAX_NAME)
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            result["warnings"].append("相册名重复，已忽略：%s" % name)
            continue
        clean, warnings = normalize_filters(item.get("filters"))
        if warnings:
            result["warnings"].extend(warnings[:3])
        seen.add(key)
        result["albums"].append({
            "name": name,
            "filters": clean,
            "created_at": max(0, _int(item.get("created_at"))),
            "updated_at": max(0, _int(item.get("updated_at"))),
        })
    if len(items) > MAX_ALBUMS:
        result["warnings"].append("相册超过 %d 个，已截断" % MAX_ALBUMS)
    return result


def _write(path, albums):
    payload = {"version": FILE_VERSION, "albums": list(albums)[:MAX_ALBUMS]}
    folder = os.path.dirname(os.path.abspath(path))
    try:
        if folder:
            os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder or None, prefix=".cft-album-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        return ""
    except Exception as e:
        return "相册写入失败：%s" % str(e)[:160]


def list_albums(path, count_fn=None, limit=LIST_LIMIT):
    loaded = load(path)
    albums = sorted(loaded["albums"], key=lambda a: (-_int(a.get("updated_at")),
                                                     str(a.get("name") or "").casefold()))
    limit = max(1, min(LIST_LIMIT, _int(limit, LIST_LIMIT)))
    out = []
    for album in albums[:limit]:
        item = dict(album)
        item["count"] = None
        if callable(count_fn):
            try:
                item["count"] = int(count_fn(dict(album["filters"])))
            except Exception:
                item["count"] = None
        out.append(item)
    return {"ok": True, "albums": out, "total": len(albums),
            "truncated": len(albums) > limit, "warnings": loaded["warnings"],
            "corrupt": loaded["fatal"]}


def save_album(path, name, filters, dry_run=False, now=None):
    raw_name = str(name or "").strip()
    if not raw_name:
        return {"ok": False, "msg": "相册名不能为空", "action": "", "album": None}
    if len(raw_name) > MAX_NAME:
        return {"ok": False, "msg": "相册名不能超过 %d 个字符" % MAX_NAME,
                "action": "", "album": None}
    name = _text(raw_name, MAX_NAME)
    loaded = load(path)
    if loaded["fatal"]:
        return {"ok": False, "action": "", "album": None,
                "msg": "相册文件损坏，未覆盖原文件；请先备份或修复 smart_albums.json",
                "warnings": loaded["warnings"]}
    clean, warnings = normalize_filters(filters)
    albums = loaded["albums"]
    index = next((i for i, album in enumerate(albums)
                  if album["name"].casefold() == name.casefold()), None)
    action = "overwrite" if index is not None else "create"
    if action == "create" and len(albums) >= MAX_ALBUMS:
        return {"ok": False, "msg": "相册数量已达上限 %d" % MAX_ALBUMS,
                "action": action, "album": None, "warnings": warnings}
    stamp = int(now if now is not None else time.time())
    album = {"name": name, "filters": clean, "created_at": stamp, "updated_at": stamp}
    if index is not None:
        album["created_at"] = _int(albums[index].get("created_at"), stamp) or stamp
        albums[index] = album
    else:
        albums.append(album)
    result = {"ok": True, "dry_run": bool(dry_run), "action": action,
              "album": album, "warnings": loaded["warnings"] + warnings}
    if dry_run:
        result["need_confirm"] = True
        result["msg"] = "预览：将%s相册「%s」；确认后才写入" % (
            "覆盖" if action == "overwrite" else "新建", name)
        return result
    error = _write(path, albums)
    if error:
        return {"ok": False, "action": action, "album": None, "msg": error,
                "warnings": result["warnings"]}
    result["saved"] = True
    result["msg"] = "已%s相册「%s」" % ("覆盖" if action == "overwrite" else "新建", name)
    return result


def delete_album(path, name, dry_run=False):
    name = _text(name, MAX_NAME)
    if not name:
        return {"ok": False, "msg": "相册名不能为空", "deleted": 0}
    loaded = load(path)
    if loaded["fatal"]:
        return {"ok": False, "deleted": 0,
                "msg": "相册文件损坏，未改动原文件；请先备份或修复 smart_albums.json",
                "warnings": loaded["warnings"]}
    albums = loaded["albums"]
    index = next((i for i, album in enumerate(albums)
                  if album["name"].casefold() == name.casefold()), None)
    if index is None:
        return {"ok": False, "deleted": 0, "msg": "相册不存在：%s" % name}
    album = albums[index]
    if dry_run:
        return {"ok": True, "dry_run": True, "deleted": 0, "need_confirm": True,
                "album": album, "msg": "预览：将删除相册「%s」；确认后才写入" % album["name"],
                "warnings": loaded["warnings"]}
    albums.pop(index)
    error = _write(path, albums)
    if error:
        return {"ok": False, "deleted": 0, "msg": error, "warnings": loaded["warnings"]}
    return {"ok": True, "dry_run": False, "deleted": 1, "album": album,
            "msg": "已删除相册「%s」" % album["name"], "warnings": loaded["warnings"]}
