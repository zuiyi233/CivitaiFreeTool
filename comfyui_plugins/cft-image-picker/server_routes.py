# -*- coding: utf-8 -*-
"""ComfyUI 服务端路由 /cftimg/*：同源请求，无 CORS 顾虑（安全模型同 cft-lora-picker）。

  GET  /cftimg/library   聚合列表：src=reference（桌面端 RPC 透传）| media（媒体资源库，
                         经 /api/rpc lib_list 透传）| input（本地兜底扫描）
  GET  /cftimg/preview   src=reference → 桌面端缩略代理（字节直回）；src=media → 本地直读
                         缩 440px JPEG（id → path 只认服务端缓存/桌面端 lib_detail，不收任意路径）；
                         src=input → 本地缩 440px JPEG
  POST /cftimg/resolve   body {src, id, path?} → 最新绝对路径 + 存在性（选择器应用前校验）
  POST /cftimg/reveal    body {path} → 经桌面端 /api/reveal 打开所在文件夹（白名单在桌面端侧）
  POST /cftimg/save_to_reference  body {localPath, collection} → 转调桌面端
                         /api/reference/save 的 localPath 分支（P3 入库闭环；节点与路由共用
                         save_to_reference_impl，节点走进程内调用免自环 HTTP）

路由注册失败绝不能拖垮节点加载：register_routes 由 __init__ 的 try/except 兜底并打印。
"""

import asyncio
import hashlib
import io
import json
import os
import time

import folder_paths
from aiohttp import web
from server import PromptServer

from . import desktop_bridge, diag, output_source, state

_THUMB_W = 440
_HERO_W = 720
_PAGE_SIZE_DEFAULT = 100
_PAGE_SIZE_MAX = 500
_RESOLVE_SCAN_PAGES = 2          # resolve 换路径扫描的页数上限（2 × 500 条）
_MEDIA_SORTS = ("time_desc", "time_asc", "name_asc", "size_desc", "added_desc")
_REF_SORTS = ("saved", "created")  # reference 源排序白名单，对齐桌面端 reference_library.SORT_SQL 键
_MEDIA_PATH_CACHE_TTL = 120.0    # id → path 缓存：列表页顺手回填，preview/resolve 直接命中
_MEDIA_PATH_CACHE_MAX = 4096
_cache_dir = None
_media_paths = {}                # media item id -> {"path": str, "at": monotonic}（本进程缓存）


def _cache_dir_get():
    global _cache_dir
    if _cache_dir is None:
        try:
            _cache_dir = os.path.join(folder_paths.get_temp_directory(), "cft-image-picker")
        except Exception:
            _cache_dir = os.path.join(os.path.dirname(__file__), "cache")
        os.makedirs(_cache_dir, exist_ok=True)
    return _cache_dir


def _jpeg_bytes(src_path, key):
    """读图 → 缩到 440px 宽 → JPEG 字节；结果按 key 落盘缓存（lora-picker 同款）。"""
    cache_path = os.path.join(_cache_dir_get(), key + ".jpg")
    if os.path.isfile(cache_path) and os.path.getsize(cache_path) > 0:
        with open(cache_path, "rb") as f:
            return f.read()
    from PIL import Image
    im = Image.open(src_path).convert("RGB")
    if im.width > _THUMB_W:
        im = im.resize((_THUMB_W, max(1, int(im.height * _THUMB_W / im.width))))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    data = buf.getvalue()
    tmp = cache_path + ".%d.tmp" % os.getpid()
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, cache_path)
    return data


def _int(v, default):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _input_root():
    """input 目录根；魔改包可能没注册 "input" 落点（folder_names_and_paths 无此键）。"""
    try:
        return folder_paths.get_input_directory()
    except Exception:
        return ""


def _input_image_names():
    """input 目录的图片相对名列表（folder_paths 真源优先，未注册落点时递归扫盘兜底，绝不抛）。"""
    names = []
    try:
        names = list(folder_paths.get_filename_list("input"))
    except KeyError:
        root = _input_root()
        if root and os.path.isdir(root):
            exts = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")
            for dirpath, _dirs, files in os.walk(root):
                for fn in files:
                    if str(fn).lower().endswith(exts):
                        names.append(os.path.relpath(os.path.join(dirpath, fn), root).replace("\\", "/"))
    except Exception:
        names = []
    try:
        return list(folder_paths.filter_files_content_types(names, ["image"]))
    except Exception:
        exts = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")
        return [n for n in names if str(n).lower().endswith(exts)]


def _input_full_path(rel):
    """input 相对名 → 绝对路径；"input" 落点未注册时按根目录拼路径并校验存在。"""
    try:
        full = folder_paths.get_full_path("input", rel)
        if full and os.path.isfile(full):
            return full
    except KeyError:
        pass
    except Exception:
        pass
    root = _input_root()
    if root:
        cand = os.path.join(root, str(rel).replace("/", os.sep))
        if os.path.isfile(cand):
            return cand
    return None


def _library_input(qs):
    names = _input_image_names()
    needle = str(qs.get("q", "") or "").strip().lower()
    if needle:
        names = [n for n in names if needle in n.lower()]
    total = len(names)
    page = max(1, _int(qs.get("page"), 1))
    page_size = _clamp(_int(qs.get("page_size"), _PAGE_SIZE_DEFAULT), 1, _PAGE_SIZE_MAX)
    rows = []
    for rel in names[(page - 1) * page_size: page * page_size]:
        rows.append({
            "src": "input", "image_id": rel, "filename": os.path.basename(rel),
            "label": rel, "collection": "input", "base_model": "", "ratio": "",
            "width": None, "height": None, "starred": 0, "has_meta": 0,
            "path": rel,     # input 项的 path = input 相对名（节点执行前经 resolve 换绝对路径）
            "preview": "/cftimg/preview?src=input&id=" + _qesc(rel),
        })
    return web.json_response({
        "ok": True, "desktop": False, "src": "input",
        "total": total, "page": page, "page_size": page_size,
        "items": rows, "facets": {"base": {}}, "collections": [],
    })


def _library_output(qs):
    """output 源：本地 output 目录里的图片（生成结果），服务端枚举 + 分页。"""
    cfg = state.config()
    page = max(1, _int(qs.get("page"), 1))
    page_size = _clamp(_int(qs.get("page_size"), cfg.get("output_page_size") or 60),
                       1, _PAGE_SIZE_MAX)
    total, rows, capped = output_source.list_images(
        q=str(qs.get("q", "") or ""),
        page=page, page_size=page_size,
        sort=str(qs.get("sort", "") or "time_desc"))
    return web.json_response({
        "ok": True, "desktop": False, "src": "output",
        "total": total, "page": page, "page_size": page_size, "capped": capped,
        "items": [output_source.public_row(r) for r in rows],
        "facets": {"base": {}}, "collections": [],
    })


def _qesc(s):
    from urllib.parse import quote
    return quote(str(s), safe="")


def _media_path_remember(item_id, path):
    """列表响应顺手回填 id→path 缓存（preview/resolve 不收客户端任意路径的安全前提）。"""
    try:
        iid = int(item_id)
    except (TypeError, ValueError):
        return
    if iid > 0 and path:
        if len(_media_paths) >= _MEDIA_PATH_CACHE_MAX:
            oldest = min(_media_paths, key=lambda k: _media_paths[k]["at"])
            _media_paths.pop(oldest, None)
        _media_paths[iid] = {"path": str(path), "at": time.monotonic()}


def _media_path_lookup(item_id):
    """media item id → 本地绝对路径（缓存优先，miss 时经桌面端 lib_detail 补）；拿不到回 ""。"""
    hit = _media_paths.get(item_id)
    now = time.monotonic()
    if hit and now - hit["at"] < _MEDIA_PATH_CACHE_TTL:
        return str(hit["path"])
    detail = desktop_bridge.media_detail(item_id)
    if isinstance(detail, dict) and detail.get("path"):
        _media_path_remember(item_id, detail.get("path"))
        return str(detail["path"])
    if hit:
        _media_paths.pop(item_id, None)
    return ""


def _library_media(qs):
    """src=media：桌面端媒体资源库（lib_list 经 /api/rpc）。筛选键用 media_library 真名：
    kind（image|video）/starred/q/sort（time_desc|time_asc|name_asc|size_desc|added_desc）。"""
    page = max(1, _int(qs.get("page"), 1))
    page_size = _clamp(_int(qs.get("page_size"), _PAGE_SIZE_DEFAULT), 1, _PAGE_SIZE_MAX)
    sort = str(qs.get("sort", "") or "").strip()
    flt = {
        "limit": page_size,
        "offset": (page - 1) * page_size,
        "sort": sort if sort in _MEDIA_SORTS else "time_desc",
        "with_facets": 1,
    }
    kind = str(qs.get("kind", "") or "").strip().lower()
    if kind in ("image", "video"):
        flt["kind"] = kind
    if str(qs.get("starred", "") or "") == "1":
        flt["starred"] = 1
    q = str(qs.get("q", "") or "").strip()
    if q:
        flt["q"] = q

    data = desktop_bridge.media_list(flt)
    if not data.get("ok"):
        return web.json_response({
            "ok": False, "desktop": False, "src": "media",
            "msg": "桌面端未运行，仅 input 目录可选",
            "total": 0, "page": page, "page_size": page_size,
            "items": [], "facets": {}, "collections": [],
        })
    items = []
    for it in data.get("items") or []:
        if not isinstance(it, dict):
            continue
        row = dict(it)
        row["src"] = "media"
        row["image_id"] = it.get("id")
        row["label"] = it.get("filename") or it.get("relpath") or ("媒体 %s" % it.get("id"))
        row["preview"] = "/cftimg/preview?src=media&id=%s&w=%d" % (it.get("id"), _THUMB_W)
        _media_path_remember(it.get("id"), it.get("path"))
        items.append(row)
    return web.json_response({
        "ok": True, "desktop": True, "src": "media",
        "total": int(data.get("total") or 0), "page": page, "page_size": page_size,
        "items": items, "facets": data.get("facets") or {}, "collections": [],
    })


async def _handle_library(request):
    qs = request.rel_url.query
    src = str(qs.get("src", "reference") or "reference")
    if src == "input":
        return _library_input(qs)
    if src == "media":
        return _library_media(qs)
    if src == "output":
        return _library_output(qs)

    collection = str(qs.get("collection", "all") or "all")
    page = _clamp(_int(qs.get("page"), 1), 1, 100000)
    page_size = _clamp(_int(qs.get("page_size"), _PAGE_SIZE_DEFAULT), 1, _PAGE_SIZE_MAX)
    sort = str(qs.get("sort", "") or "").strip()
    data = desktop_bridge.reference_items(
        collection=collection,
        q=str(qs.get("q", "") or ""),
        base=str(qs.get("base", "") or ""),
        ratio=str(qs.get("ratio", "") or ""),
        starred="1" if str(qs.get("starred", "") or "") == "1" else "",
        nsfw="hide" if str(qs.get("nsfw", "hide") or "hide") == "hide" else "show",
        sort=sort if sort in _REF_SORTS else "saved", page=page, page_size=page_size)
    if not data.get("ok"):
        return web.json_response({
            "ok": False, "desktop": False, "src": "reference",
            "msg": "桌面端未运行，仅 input 目录可选",
            "total": 0, "page": page, "page_size": page_size,
            "items": [], "facets": {"base": {}}, "collections": [],
        })
    items = []
    for it in data.get("items") or []:
        if not isinstance(it, dict):
            continue
        row = dict(it)
        row["src"] = "reference"
        row["label"] = row.get("filename") or ("参考图 %s" % row.get("image_id"))
        row["preview"] = "/cftimg/preview?src=reference&id=%s&w=%d" % (row.get("image_id"), _THUMB_W)
        items.append(row)
    cols, _ = desktop_bridge.reference_collections()
    return web.json_response({
        "ok": True, "desktop": True, "src": "reference",
        "total": int(data.get("total") or 0), "page": int(data.get("page") or page),
        "page_size": int(data.get("page_size") or page_size),
        "items": items, "facets": data.get("facets") or {"base": {}},
        "collections": cols.get("collections") or [],
    })


async def _handle_preview(request):
    qs = request.rel_url.query
    src = str(qs.get("src", "reference") or "reference")
    if src == "input":
        rel = str(qs.get("id", "") or "")
        if rel not in set(_input_image_names()):
            return web.json_response({"ok": False, "msg": "unknown input file"}, status=404)
        full = _input_full_path(rel)
        if not full or not os.path.isfile(full):
            return web.json_response({"ok": False, "msg": "input 文件不存在"}, status=404)
        try:
            key = hashlib.sha1(("input|%s|%s|%d" % (rel, os.path.getmtime(full), _THUMB_W))
                               .encode()).hexdigest()[:24]
            data = _jpeg_bytes(full, key)
        except Exception as e:
            return web.json_response({"ok": False, "msg": str(e)[:160]}, status=502)
        return web.Response(body=data, content_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=86400"})

    if src == "output":
        rel = str(qs.get("id", "") or "")
        full = output_source.resolve(rel)
        if not full:
            return web.json_response({"ok": False, "msg": "output 文件不存在"}, status=404)
        try:
            key = hashlib.sha1(("output|%s|%s|%d" % (rel, os.path.getmtime(full), _THUMB_W))
                               .encode()).hexdigest()[:24]
            data = _jpeg_bytes(full, key)
        except Exception as e:
            return web.json_response({"ok": False, "msg": str(e)[:160]}, status=502)
        return web.Response(body=data, content_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=86400"})

    if src == "media":
        # 只认服务端缓存的 id→path（列表页回填 / lib_detail 补），不收客户端传的任意路径
        full = _media_path_lookup(_int(qs.get("id"), 0))
        if not full or not os.path.isfile(full):
            return web.json_response({"ok": False, "msg": "桌面端离线或媒体文件不存在"},
                                     status=404)
        try:
            key = hashlib.sha1(("media|%s|%s|%d" % (full, os.path.getmtime(full), _THUMB_W))
                               .encode()).hexdigest()[:24]
            data = _jpeg_bytes(full, key)
        except Exception:
            # 视频等非图文件 PIL 打不开 → 404，前端显示占位（媒体库视频没有本地缩略设施）
            return web.json_response({"ok": False, "msg": "非图片或无法解码"}, status=404)
        return web.Response(body=data, content_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=86400"})

    image_id = _int(qs.get("id"), 0)
    w = _clamp(_int(qs.get("w"), _THUMB_W), 64, 1024)
    if image_id <= 0:
        return web.json_response({"ok": False, "msg": "bad id"}, status=400)
    data = desktop_bridge.thumbnail_bytes(image_id, w)
    if not data:
        return web.json_response({"ok": False, "msg": "桌面端离线或图不存在"}, status=404)
    return web.Response(body=data, content_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=3600"})


def _resolve_reference(body):
    """src=reference：本地 isfile 快照 + 桌面端在线时核对库状态 / 找搬移后的新路径。"""
    image_id = _int(body.get("id"), 0)
    hint = str(body.get("path") or "").strip()
    if image_id <= 0:
        return {"ok": False, "msg": "bad id"}
    exists = bool(hint) and os.path.isfile(hint)
    final_path, desktop_online, moved, not_in_lib = hint, False, False, False

    try:
        chk = desktop_bridge.rpc("reference_check", [image_id], timeout=2.0)
        desktop_online = isinstance(chk, dict) and chk.get("ok") is True
        if desktop_online and chk.get("saved") is False:
            not_in_lib = True          # 已从参考图库删除（文件多半也没了）
    except Exception:
        desktop_online = False

    # 快照缺失/失效且桌面端在线 → 有界扫描找最新登记路径（换集合会物理搬文件）
    if desktop_online and not not_in_lib and (not exists or not hint):
        for pg in range(1, _RESOLVE_SCAN_PAGES + 1):
            data = desktop_bridge.reference_items("all", page=pg, page_size=_PAGE_SIZE_MAX)
            rows = data.get("items") or []
            for it in rows:
                if isinstance(it, dict) and it.get("image_id") == image_id and it.get("path"):
                    p = str(it["path"])
                    if os.path.isfile(p):
                        final_path, exists, moved = p, True, p != hint
                    break
            else:
                if len(rows) < _PAGE_SIZE_MAX:
                    break
                continue
            break

    out = {"ok": True, "src": "reference", "id": image_id, "path": final_path,
           "exists": bool(exists), "desktop": desktop_online}
    if not_in_lib:
        out["reason"] = "not_in_library"
    if moved:
        out["moved"] = True
    return out


def _resolve_input(body):
    rel = str(body.get("id") or "").strip()
    if not rel or rel not in set(_input_image_names()):
        return {"ok": True, "src": "input", "id": rel, "path": "", "exists": False,
                "msg": "input 目录中不存在该文件"}
    full = _input_full_path(rel)
    exists = bool(full) and os.path.isfile(full)
    return {"ok": True, "src": "input", "id": rel, "path": full or "", "exists": bool(exists)}


def _resolve_media(body):
    """src=media：桌面端在线以 lib_detail 的登记路径为准（文件可能被扫描移库），离线只验快照。"""
    item_id = _int(body.get("id"), 0)
    hint = str(body.get("path") or "").strip()
    final_path, desktop_online, not_in_lib = hint, False, False
    if item_id > 0:
        detail = desktop_bridge.media_detail(item_id)   # None=离线；ok:false=条目不在库
        desktop_online = detail is not None
        if desktop_online:
            if detail.get("ok") is True:
                fresh = str(detail.get("path") or "")
                if fresh:
                    _media_path_remember(item_id, fresh)
                    if fresh != hint:
                        final_path = fresh
                if not detail.get("exists"):
                    not_in_lib = True   # 已不在媒体库（扫描发现文件消失/被移出根）
            else:
                not_in_lib = True       # lib_detail 明确回条目不存在
    exists = bool(final_path) and os.path.isfile(final_path)
    out = {"ok": True, "src": "media", "id": item_id, "path": final_path,
           "exists": bool(exists), "desktop": desktop_online}
    if not_in_lib:
        out["reason"] = "not_in_library"
    if desktop_online and not not_in_lib and hint and final_path != hint and exists:
        out["moved"] = True
    return out


async def _handle_resolve(request):
    try:
        body = json.loads((await request.read()).decode("utf-8", "replace") or "{}")
    except Exception:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    src = str(body.get("src") or "reference")
    if src == "input":
        out = _resolve_input(body)
    elif src == "output":
        rel = str(body.get("id") or body.get("path") or "").strip()
        full = output_source.resolve(rel)
        out = {"ok": True, "src": "output", "id": rel, "path": full or "",
               "exists": bool(full)}
    elif src == "media":
        out = _resolve_media(body)
    else:
        out = _resolve_reference(body)
    return web.json_response(out)


async def _handle_reveal(request):
    try:
        body = json.loads((await request.read()).decode("utf-8", "replace") or "{}")
    except Exception:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    path = str(body.get("path") or "").strip() if isinstance(body, dict) else ""
    if not path:
        return web.json_response({"ok": False, "msg": "path 必填"}, status=400)
    ok = desktop_bridge.reveal_dir(os.path.dirname(path) if os.path.isfile(path) else path)
    return web.json_response({"ok": bool(ok)})


def save_to_reference_impl(body):
    """save_to_reference 共用实现（HTTP 路由与 CftSaveToReference 节点同走这里）：
    本地文件先验存在（写盘失败在节点侧显式报错；桌面端侧的 PIL/复制校验以其响应为准），
    再经桌面端 /api/reference/save 的 localPath 分支入库，透传
    {ok, path?, collection?, hasMeta, already?, reason?}。桌面端离线回
    {ok:false, desktop:false, reason:"desktop_offline"}——节点只警告不报错。"""
    body = body if isinstance(body, dict) else {}
    local_path = str(body.get("localPath") or "").strip()
    if not local_path or not os.path.isfile(local_path):
        return {"ok": False, "reason": "bad_local_path",
                "msg": "本地图片不存在：%s" % (local_path or "<空>")}
    return desktop_bridge.save_to_reference(local_path, str(body.get("collection") or ""))


async def _handle_save_to_reference(request):
    try:
        body = json.loads((await request.read()).decode("utf-8", "replace") or "{}")
    except Exception:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    return web.json_response(save_to_reference_impl(body))


async def _handle_translate(request):
    """POST /cftimg/translate {texts:[...]}：经桌面端翻译为简体中文（显示用，不写盘）。"""
    try:
        body = json.loads((await request.read()).decode("utf-8", "replace") or "{}")
    except Exception:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    texts = body.get("texts")
    if (not isinstance(texts, list) or not 1 <= len(texts) <= 20
            or any(not isinstance(t, str) or len(t) > 4000 for t in texts)):
        return web.json_response({"ok": False, "msg": "texts 需为 1-20 条字符串（每条不超过 4000 字）"}, status=400)
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(None, desktop_bridge.translate, texts)
    ok, data = result[0], result[1]
    meta = result[2] if len(result) > 2 and isinstance(result[2], dict) else {}
    if not ok:
        return web.json_response({"ok": False, "desktop": False, "msg": data})
    payload = {"ok": True, "items": data}
    failed = meta.get("failed")
    indexes = meta.get("failed_indexes")
    if (meta.get("partial") and type(failed) is int and 0 < failed < len(data)
            and isinstance(indexes, list) and len(indexes) == failed
            and len(set(indexes)) == failed
            and all(type(i) is int and 0 <= i < len(data) for i in indexes)):
        payload.update({"partial": True, "failed": failed, "failed_indexes": indexes})
    return web.json_response(payload)


async def _handle_hello(request):
    loop = asyncio.get_running_loop()
    desktop = await loop.run_in_executor(None, diag._desktop)
    return web.json_response({
        "ok": True, "protocol": diag.PROTOCOL,
        "plugin": {"name": "cft-image-picker", "version": diag.VERSION},
        "comfyui": diag._comfyui_version(), "desktop": desktop,
    })


async def _handle_diag(request):
    loop = asyncio.get_running_loop()
    return web.json_response(await loop.run_in_executor(None, diag.collect))


async def _handle_settings_get(request):
    return web.json_response({"ok": True, "settings": state.config()})


async def _handle_settings_post(request):
    try:
        body = json.loads((await request.read()).decode("utf-8", "replace") or "{}")
    except Exception:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    patch = body.get("settings") if isinstance(body.get("settings"), dict) else body
    allowed = {k: patch[k] for k in state.CONFIG_DEFAULTS if k in patch}
    return web.json_response({"ok": True, "settings": state.update_config(allowed)})


def _collect_one(item, collection):
    """单条收藏：按来源解析出本地绝对路径，再交给桌面端入库。"""
    src = str(item.get("src") or "output")
    if src == "output":
        full = output_source.resolve(item.get("id") or item.get("path"))
    elif src == "input":
        rel = str(item.get("id") or item.get("path") or "")
        full = _input_full_path(rel)
    elif src == "media":
        full = str(_resolve_media(item).get("path") or "")
    else:
        full = str(_resolve_reference(item).get("path") or "")
    if not full or not os.path.isfile(full):
        return {"ok": False, "reason": "missing", "id": str(item.get("id") or "")[:200],
                "src": src, "msg": "文件不存在或已移动，重新选一次"}
    result = save_to_reference_impl({"localPath": full, "collection": collection})
    result["id"] = str(item.get("id") or os.path.basename(full))[:200]
    result["src"] = src
    return result


async def _handle_collect(request):
    """POST /cftimg/collect {items:[{src,id,path}], collection}：批量收藏进参考图库。

    逐条独立成败：一条失败不拖累其它条（前端按 id 标状态）。桌面端离线时
    每条都会回 {ok:false, desktop:false, reason:desktop_offline}，不假装成功。"""
    try:
        body = json.loads((await request.read()).decode("utf-8", "replace") or "{}")
    except Exception:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    items = body.get("items") if isinstance(body, dict) else None
    if not isinstance(items, list) or not items:
        return web.json_response({"ok": False, "msg": "items 需为非空数组"}, status=400)
    collection = str(body.get("collection") or "")[:120]
    loop = asyncio.get_running_loop()
    results = []
    for item in items[:50]:
        if not isinstance(item, dict):
            continue
        results.append(await loop.run_in_executor(None, _collect_one, item, collection))
    saved = sum(1 for r in results if r.get("ok") and not r.get("already"))
    return web.json_response({"ok": True, "results": results, "saved": saved,
                              "total": len(results)})


async def _handle_output_meta(request):
    """GET /cftimg/output_meta?id=<rel>：output 图片的 PNG 元数据（prompt/LoRA/生成参数）。"""
    rel = str(request.rel_url.query.get("id", "") or "")
    full = output_source.resolve(rel)
    if not full:
        return web.json_response({"ok": False, "msg": "output 文件不存在"}, status=404)
    loop = asyncio.get_running_loop()
    data = await loop.run_in_executor(None, output_source.read_meta, rel)
    return web.json_response(data)


def register_routes():
    routes = PromptServer.instance.routes
    routes.get("/cftimg/library")(_handle_library)
    routes.get("/cftimg/preview")(_handle_preview)
    routes.get("/cftimg/output_meta")(_handle_output_meta)
    routes.post("/cftimg/resolve")(_handle_resolve)
    routes.post("/cftimg/reveal")(_handle_reveal)
    routes.post("/cftimg/save_to_reference")(_handle_save_to_reference)
    routes.post("/cftimg/translate")(_handle_translate)
    routes.get("/cftimg/hello")(_handle_hello)
    routes.get("/cftimg/diag")(_handle_diag)
    routes.get("/cftimg/settings")(_handle_settings_get)
    routes.post("/cftimg/settings")(_handle_settings_post)
    routes.post("/cftimg/collect")(_handle_collect)
    print("[cft-image-picker] 路由已注册：/cftimg/library /cftimg/preview /cftimg/output_meta "
          "/cftimg/resolve /cftimg/reveal /cftimg/save_to_reference /cftimg/hello "
          "/cftimg/diag /cftimg/settings /cftimg/collect")
