# -*- coding: utf-8 -*-
"""ComfyUI 服务端路由 /cft/*：同源请求，无 CORS 顾虑。

  GET  /cft/loras            全量 LoRA 条目（含收藏/更新/预览 URL）
  GET  /cft/preview?p=&k=    第 k 张预览（本地文件优先，超出走远程补图），统一 440px JPEG
  GET  /cft/detail?p=        单模型详情（description/activation_text/评论全文），选择器打开详情才调
  POST /cft/reveal           让桌面端打开该 LoRA 所在文件夹

路由注册失败绝不能拖垮节点加载：register_routes 自吞异常并打印。
"""

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import time
import urllib.parse
import urllib.request

from aiohttp import web
from server import PromptServer

from . import desktop_bridge, model_health, scanner

_THUMB_W = 440
_WIDTH_RE = re.compile(r"/(?:width|original=true)[^/]*/")
_UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://civitai.com/"}
_REMOTE_HOSTS = {"image.civitai.com"}
_REMOTE_MAX_BYTES = 8 << 20
_THUMB_TTL = 7 * 86400.0   # 候选样图缓存：C 站 CDN 图一天内不会再变，7 天足够
_THUMB_MAX_BYTES = 2 << 20
_DETAIL_TTL = 5.0          # /cft/detail 内存缓存：选择器连点/翻详情时避免反复读评论全文
_cache_dir = None
_detail_cache = {"key": None, "at": 0.0, "data": None}


def _cache_dir_get():
    global _cache_dir
    if _cache_dir is None:
        try:
            import folder_paths
            _cache_dir = os.path.join(folder_paths.get_temp_directory(), "cft-lora-picker")
        except Exception:
            _cache_dir = os.path.join(os.path.dirname(__file__), "cache")
        os.makedirs(_cache_dir, exist_ok=True)
    return _cache_dir


def _b64d(s):
    s = str(s or "").replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    return base64.b64decode(s).decode("utf-8", "replace")


def _b64e(s):
    return base64.urlsafe_b64encode(s.encode("utf-8")).decode("ascii").rstrip("=")


def _jpeg_bytes(src_path_or_bytes, key):
    """读图 → 缩到 440px 宽 → JPEG 字节；结果按 key 落盘缓存。"""
    cache_path = os.path.join(_cache_dir_get(), key + ".jpg")
    if os.path.isfile(cache_path) and os.path.getsize(cache_path) > 0:
        with open(cache_path, "rb") as f:
            return f.read()
    from PIL import Image
    im = Image.open(io.BytesIO(src_path_or_bytes) if isinstance(src_path_or_bytes, bytes)
                    else src_path_or_bytes)
    im = im.convert("RGB")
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


def _remote_url_for(idx, remote):
    """只允许 C 站图片 CDN，并按桌面端同款规则改写缩略档宽度。"""
    u = str(remote[idx] or "")
    try:
        parts = urllib.parse.urlsplit(u)
        if (parts.scheme != "https" or parts.hostname not in _REMOTE_HOSTS
                or parts.username or parts.password):
            return None
    except ValueError:
        return None
    return _WIDTH_RE.sub("/width=%d/" % _THUMB_W, u)


def _fetch_remote(url, proxy):
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.build_opener(*handlers).open(req, timeout=10) as resp:
        data = resp.read(_REMOTE_MAX_BYTES + 1)
    if len(data) > _REMOTE_MAX_BYTES:
        raise ValueError("remote preview exceeds %d bytes" % _REMOTE_MAX_BYTES)
    return data


def _entry_public(e, favs, updates):
    rel = e["name"]
    fav = e.get("_abs") and e["_abs"].lower() in favs
    return {
        "name": rel,
        "file": e["file"],
        "display": e["display"],
        # 中文显示名（桌面端翻译/改名写入 .cft.json）；没有就回退英文侧车名。
        "name_zh": e.get("name_zh") or "",
        "display_zh": e.get("display_zh") or "",
        # 对照名：工作流里可能出现的旧文件名 / C 站名 / 原始下载名 / 译名。
        "aliases": list(e.get("aliases") or []),
        "nest": e["nest"],
        "base": e["base"],
        "tags": e["tags"],
        "words": e["words"],
        "creator": e["creator"],
        "dl": e["dl"],
        "model_id": e["model_id"],
        "url": e["url"],
        "nsfw": bool(e.get("nsfw")),
        "size_mb": e["size_mb"],
        "mtime": e["mtime"],
        "has_info": e["has_info"],
        "description": e.get("description", ""),
        "description_zh": e.get("description_zh", ""),
        "activation_text": e.get("activation_text", ""),
        "has_comments": bool(e.get("has_comments")),
        "n_imgs": e["n_local_imgs"] + e["n_remote_imgs"],
        # k=0 恒可用：本地有图给本地，本地没有会落去远程补图（路由内部处理）
        "preview": "/cft/preview?p=%s&k=0" % _b64e(rel),
        "fav": bool(fav),
        "upd": bool(updates.get(e.get("_abs", "").lower())),
    }


async def _handle_loras(request):
    items = scanner.list_loras()
    en = desktop_bridge.get_enrichment()
    favs = set(en.get("favorites") or [])
    updates = en.get("updates") or {}
    for e in items:
        try:
            e["_abs"] = scanner.resolve(e["name"]) or ""
        except Exception:
            e["_abs"] = ""
    return web.json_response({
        "ok": True,
        "desktop": bool(en.get("ok")),
        "items": [_entry_public(e, favs, updates) for e in items],
    })


async def _handle_preview(request):
    q = request.rel_url.query
    try:
        rel = _b64d(q.get("p", ""))
        k = int(q.get("k", "0"))
    except Exception:
        return web.json_response({"ok": False, "msg": "bad args"}, status=400)
    full = scanner.resolve(rel)
    if not full:
        return web.json_response({"ok": False, "msg": "unknown lora"}, status=404)
    local, remote = scanner.preview_sources(rel)
    try:
        if 0 <= k < len(local):
            trunk = os.path.splitext(full)[0]
            key = hashlib.sha1(("%s|%s|%d" % (local[k], os.path.getmtime(local[k]), _THUMB_W))
                               .encode()).hexdigest()[:24]
            data = _jpeg_bytes(local[k], key)
        else:
            ri = k - len(local)
            if ri < 0 or not remote or ri >= len(remote):
                return web.json_response({"ok": False, "msg": "no preview"}, status=404)
            url = _remote_url_for(ri, remote)
            if not url:
                return web.json_response({"ok": False, "msg": "remote preview not allowed"}, status=404)
            key = hashlib.sha1(url.encode()).hexdigest()[:24]
            data = _jpeg_bytes(_fetch_remote(url, desktop_bridge.get_enrichment().get("proxy", "")), key)
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)[:160]}, status=502)
    return web.Response(body=data, content_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})


def _read_comments(trunk):
    """`<主干>_评论.txt` 全文（utf-8/replace 容错）；读不到回空串。"""
    try:
        with open(trunk + "_评论.txt", "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _read_full_description(trunk):
    """<主干>.json 的 description 全量（items 列表里是 2000 字截断版仅供卡片；
    详情页给全文，200KB 安全上限防异常文件）。"""
    try:
        with open(trunk + ".json", "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return ""
    if not isinstance(d, dict):
        return ""
    return str(d.get("description") or "")[:200000]


def _read_full_description_zh(trunk):
    """<主干>.json 的 description_zh 全量（桌面端「翻译简介」写入；原文始终保留）。"""
    try:
        with open(trunk + ".json", "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return ""
    if not isinstance(d, dict):
        return ""
    return str(d.get("description_zh") or "")[:200000]


async def _handle_detail(request):
    """GET /cft/detail?p=<b64url(name)>：单模型详情，选择器打开详情时才调（按需读盘）。

    返回 {ok, description, activation_text, comments, info:{…/cft/loras 条目同形}}；
    description 全量直读 .json 侧车（设计稿要求说明不截断），comments 按需读
    `<主干>_评论.txt` 全文。5s 内存缓存（key=name+两侧车 mtime），防连点反复读全文。
    """
    rel = _b64d(request.rel_url.query.get("p", ""))
    full = scanner.resolve(rel)
    if not full:
        return web.json_response({"ok": False, "msg": "unknown lora"}, status=404)
    trunk = os.path.splitext(full)[0]
    try:
        cmt_mtime = os.path.getmtime(trunk + "_评论.txt")
    except OSError:
        cmt_mtime = 0.0
    try:
        js_mtime = os.path.getmtime(trunk + ".json")
    except OSError:
        js_mtime = 0.0
    key = (rel, cmt_mtime, js_mtime)
    now = time.monotonic()
    cached = _detail_cache
    if (cached["data"] is not None and cached["key"] == key
            and now - cached["at"] < _DETAIL_TTL):
        return web.json_response(cached["data"])

    e = scanner.entry_for(rel)
    if e is None:
        return web.json_response({"ok": False, "msg": "unknown lora"}, status=404)
    en = desktop_bridge.get_enrichment()
    e["_abs"] = full
    desc_full = _read_full_description(trunk)
    data = {
        "ok": True,
        "description": desc_full or e.get("description", ""),
        "description_zh": _read_full_description_zh(trunk),
        "activation_text": e.get("activation_text", ""),
        "comments": _read_comments(trunk),
        "info": _entry_public(e, set(en.get("favorites") or []),
                              en.get("updates") or {}),
    }
    _detail_cache["key"] = key
    _detail_cache["at"] = now
    _detail_cache["data"] = data
    return web.json_response(data)


async def _handle_translate(request):
    """POST /cft/translate {texts:[...]}：经桌面端翻译为简体中文（显示用，不写盘）。

    翻译是可选增强：桌面端离线或没配翻译服务时回 {ok:false, desktop:false}，
    前端显示原文并提示原因，绝不静默替换。"""
    try:
        body = json.loads((await request.read()).decode("utf-8", "replace") or "{}")
    except Exception:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    texts = body.get("texts")
    if not isinstance(texts, list) or not 1 <= len(texts) <= 20:
        return web.json_response({"ok": False, "msg": "texts 需为 1-20 条字符串"}, status=400)
    texts = [str(t)[:4000] for t in texts if isinstance(t, (str, int, float))]
    if not texts:
        return web.json_response({"ok": False, "msg": "texts 为空"}, status=400)
    loop = asyncio.get_running_loop()
    ok, data = await loop.run_in_executor(None, desktop_bridge.translate, texts)
    if not ok:
        return web.json_response({"ok": False, "desktop": False, "msg": data})
    return web.json_response({"ok": True, "items": data})


_MAX_CHECK_REFS = 300


async def _json_body(request):
    try:
        body = json.loads((await request.read()).decode("utf-8", "replace") or "{}")
    except Exception:
        return None
    return body if isinstance(body, dict) else None


async def _handle_check(request):
    """POST /cft/check {refs:[{type,name}]}：工作流模型引用体检（只读，不写盘）。

    返回每条引用的 status：ok / alias（唯一对照名命中，带 to）/ ambiguous（带 hits）/ missing。
    索引按类型缓存 60s，侧车变更最多延迟一个 TTL。"""
    body = await _json_body(request)
    refs = (body or {}).get("refs")
    if not isinstance(refs, list):
        return web.json_response({"ok": False, "msg": "refs 需为数组"}, status=400)
    if len(refs) > _MAX_CHECK_REFS:
        return web.json_response(
            {"ok": False, "msg": "单次最多 %d 条引用" % _MAX_CHECK_REFS}, status=400)
    cleaned = [{"type": str(r.get("type") or "")[:60], "name": str(r.get("name") or "")[:400]}
               for r in refs if isinstance(r, dict)]
    loop = asyncio.get_running_loop()
    results = await loop.run_in_executor(None, model_health.resolve_many, cleaned)
    return web.json_response({"ok": True, "results": results})


async def _handle_deps_search(request):
    """POST /cft/deps/search {query,limit,nsfw,types}：经桌面端搜 C 站候选（只读，不入队）。"""
    body = await _json_body(request)
    if body is None:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    query = str(body.get("query") or "").strip()[:300]
    if not query:
        return web.json_response({"ok": False, "msg": "搜索词为空"}, status=400)
    try:
        limit = max(1, min(20, int(body.get("limit") or 8)))
    except (TypeError, ValueError):
        limit = 8
    cursor = str(body.get("cursor") or "").strip()[:40]
    sort = str(body.get("sort") or "").strip()[:32]
    loop = asyncio.get_running_loop()
    ok, data = await loop.run_in_executor(
        None, desktop_bridge.search_candidates, query, limit,
        bool(body.get("nsfw")), str(body.get("types") or ""), cursor, sort)
    if not ok:
        return web.json_response({"ok": False, "desktop": False, "msg": data})
    return web.json_response(data)


def _thumb_cache_paths(url):
    key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
    base = os.path.join(_cache_dir_get(), "thumb-" + key)
    return base + ".bin", base + ".json"


def _fetch_thumb_bytes(url):
    """抓一张 C 站样图（只读一次，失败抛异常）。返回 (bytes, content_type)。"""
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.build_opener().open(req, timeout=12) as resp:
        ctype = str(resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        data = resp.read(_THUMB_MAX_BYTES + 1)
    if len(data) > _THUMB_MAX_BYTES:
        raise ValueError("thumbnail too large")
    if not ctype.startswith("image/"):
        raise ValueError("not an image")
    return data, ctype


async def _handle_thumb(request):
    """GET /cft/thumb?u=<Civita or URL>：候选样图的本地缓存代理。

    只认 https + image.civitai.com；命中原样回字节，未命中抓一次落盘。
    这样反复搜索/切换版本不会每次都打 C 站 CDN，离线也能看到上次的图。"""
    url = str(request.rel_url.query.get("u", "") or "")
    try:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in _REMOTE_HOSTS:
            return web.json_response({"ok": False, "msg": "unsupported url"}, status=400)
    except ValueError:
        return web.json_response({"ok": False, "msg": "bad url"}, status=400)
    data_path, meta_path = _thumb_cache_paths(url)
    try:
        if os.path.isfile(data_path) and os.path.isfile(meta_path):
            with open(meta_path, "r", encoding="utf-8") as fh:
                meta = json.load(fh)
            if (os.path.getsize(data_path) > 0
                    and (time.time() - float(meta.get("at") or 0)) < _THUMB_TTL):
                with open(data_path, "rb") as fh:
                    body = fh.read()
                return web.Response(body=body, content_type=meta.get("type") or "image/jpeg",
                                    headers={"Cache-Control": "public, max-age=86400"})
    except (OSError, ValueError):
        pass
    loop = asyncio.get_running_loop()
    try:
        data, ctype = await loop.run_in_executor(None, _fetch_thumb_bytes, url)
    except Exception:
        return web.json_response({"ok": False, "msg": "thumb fetch failed"}, status=502)
    try:
        tmp = data_path + ".%d.tmp" % os.getpid()
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, data_path)
        with open(meta_path, "w", encoding="utf-8") as fh:
            json.dump({"at": time.time(), "type": ctype, "url": url}, fh)
    except OSError:
        pass
    return web.Response(body=data, content_type=ctype,
                        headers={"Cache-Control": "public, max-age=86400"})


async def _handle_deps_status(request):
    """POST /cft/deps/status {task_ids}：按 task_id 取桌面端下载进度（只读）。"""
    body = await _json_body(request)
    ids = [str(x)[:64] for x in ((body or {}).get("task_ids") or []) if str(x or "").strip()]
    loop = asyncio.get_running_loop()
    ok, data = await loop.run_in_executor(None, desktop_bridge.task_status, ids[:40])
    if not ok:
        return web.json_response({"ok": False, "desktop": False, "msg": data})
    return web.json_response(data)


async def _handle_deps_local(request):
    """POST /cft/deps/local {refs:[{name,version_id,type}]}：本地是否已有（只读，不联网）。"""
    body = await _json_body(request)
    refs = (body or {}).get("refs")
    if not isinstance(refs, list):
        return web.json_response({"ok": False, "msg": "refs 需为数组"}, status=400)
    cleaned = []
    for ref in refs[:50]:
        if not isinstance(ref, dict):
            continue
        cleaned.append({
            "name": str(ref.get("name") or "")[:400],
            "version_id": str(ref.get("version_id") or "")[:32],
            "type": str(ref.get("type") or "")[:40],
        })
    loop = asyncio.get_running_loop()
    ok, data = await loop.run_in_executor(None, desktop_bridge.resolve_local, cleaned)
    if not ok:
        return web.json_response({"ok": False, "desktop": False, "msg": data})
    return web.json_response(data)


async def _handle_deps_download(request):
    """POST /cft/deps/download {items:[{model_id,version_id,file_ids}]}：显式加入桌面端下载队列。"""
    body = await _json_body(request)
    items = (body or {}).get("items")
    if not isinstance(items, list) or not items:
        return web.json_response({"ok": False, "msg": "items 需为非空数组"}, status=400)
    loop = asyncio.get_running_loop()
    ok, data = await loop.run_in_executor(
        None, desktop_bridge.download_dependencies, items[:50])
    if not ok:
        return web.json_response({"ok": False, "desktop": False, "msg": data})
    return web.json_response(data)


async def _handle_reveal(request):
    try:
        body = json.loads((await request.read()).decode("utf-8", "replace") or "{}")
        rel = _b64d(body.get("p", ""))
    except Exception:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    full = scanner.resolve(rel)
    if not full:
        return web.json_response({"ok": False, "msg": "unknown lora"}, status=404)
    ok = desktop_bridge.reveal_dir(os.path.dirname(full))
    return web.json_response({"ok": ok})


def register_routes():
    routes = PromptServer.instance.routes
    routes.get("/cft/loras")(_handle_loras)
    routes.get("/cft/preview")(_handle_preview)
    routes.get("/cft/detail")(_handle_detail)
    routes.post("/cft/reveal")(_handle_reveal)
    routes.post("/cft/translate")(_handle_translate)
    routes.post("/cft/check")(_handle_check)
    routes.post("/cft/deps/search")(_handle_deps_search)
    routes.post("/cft/deps/download")(_handle_deps_download)
    routes.post("/cft/deps/status")(_handle_deps_status)
    routes.post("/cft/deps/local")(_handle_deps_local)
    routes.get("/cft/thumb")(_handle_thumb)
    print("[cft-lora-picker] 路由已注册：/cft/loras /cft/preview /cft/detail /cft/reveal "
          "/cft/translate /cft/check /cft/deps/search /cft/deps/download "
          "/cft/deps/status /cft/deps/local /cft/thumb")
