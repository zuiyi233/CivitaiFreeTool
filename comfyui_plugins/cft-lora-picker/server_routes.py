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

from . import (desktop_bridge, diag, model_health, presets, queue, report, scanner,
               snapshots, state, workflow_refs)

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
        "n_gallery": int(e.get("n_gallery") or 0),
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
    _maybe_prune()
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


def _cache_files():
    root = _cache_dir_get()
    rows = []
    for name in os.listdir(root):
        path = os.path.join(root, name)
        if not os.path.isfile(path):
            continue
        try:
            rows.append((os.path.getmtime(path), path, os.path.getsize(path)))
        except OSError:
            continue
    return rows


def _cache_prune(mb=None):
    """缩略图/预览缓存按上限淘汰（最久未访问先删）。返回删了多少、释放多少。"""
    try:
        cap = max(16, min(4096, int(mb or state.config().get("thumb_cache_mb") or 256))) * 1024 * 1024
    except (TypeError, ValueError):
        cap = 256 * 1024 * 1024
    rows = _cache_files()
    total = sum(size for _mtime, _path, size in rows)
    removed = freed = 0
    for mtime, path, size in sorted(rows):
        if total <= cap:
            break
        try:
            os.remove(path)
        except OSError:
            continue
        total -= size
        removed += 1
        freed += size
    return {"removed": removed, "freed": freed, "bytes": total, "cap": cap}


_last_prune = {"at": 0.0}


def _maybe_prune():
    now = time.time()
    if now - _last_prune["at"] < 300:
        return
    _last_prune["at"] = now
    try:
        _cache_prune()
    except Exception as exc:
        state.record_error("thumb-cache", exc)


async def _handle_hello(request):
    loop = asyncio.get_running_loop()
    desktop = await loop.run_in_executor(None, diag._desktop)
    return web.json_response({
        "ok": True,
        "protocol": diag.PROTOCOL,
        "plugin": {"name": "cft-lora-picker", "version": diag.VERSION},
        "comfyui": diag._comfyui_version(),
        "desktop": desktop,
    })


def _public_settings(cfg):
    """设置回给前端时脱敏中转口令（只暴露是否已设置，见 /cft/testrun/state 的 has_token）。"""
    out = dict(cfg)
    if out.get("testrun_relay_token"):
        out["testrun_relay_token"] = ""
    return out


async def _handle_settings_get(request):
    return web.json_response({"ok": True, "settings": _public_settings(state.config())})


async def _handle_settings_post(request):
    body = await _json_body(request)
    if body is None:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    patch = body.get("settings") if isinstance(body.get("settings"), dict) else body
    allowed = {k: patch[k] for k in state.CONFIG_DEFAULTS if k in patch}
    if "preflight" in allowed and allowed["preflight"] not in state.PREFLIGHT_MODES:
        return web.json_response({"ok": False, "msg": "preflight 只能是 off / warn / strict"}, status=400)
    saved = state.update_config(allowed)
    if any(str(k).startswith("testrun_") for k in allowed):
        try:
            from . import testrun
            testrun.manager().restart_worker()
        except Exception as exc:
            state.record_error("testrun-settings", exc)
    return web.json_response({"ok": True, "settings": _public_settings(saved)})


async def _handle_diag(request):
    loop = asyncio.get_running_loop()
    data = await loop.run_in_executor(None, diag.collect)
    return web.json_response(data)


async def _handle_preflight_state(request):
    from . import preflight
    return web.json_response({"ok": True, "mode": state.config().get("preflight"),
                              "last": preflight.last_result()})


async def _handle_report(request):
    """POST /cft/report {refs|workflow, meta} → JSON + Markdown 体检报告（只读）。"""
    body = await _json_body(request)
    if body is None:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    refs = body.get("refs")
    skipped = []
    meta = body.get("meta") if isinstance(body.get("meta"), dict) else {}
    if not isinstance(refs, list):
        workflow = body.get("workflow")
        prompt = body.get("prompt")
        if isinstance(prompt, dict):
            refs = workflow_refs.refs_from_prompt(prompt)
        elif not isinstance(workflow, dict):
            return web.json_response({"ok": False, "msg": "需要 refs / workflow / prompt"}, status=400)
        else:
            try:
                refs, skipped = workflow_refs.refs_from_workflow(workflow)
            except Exception as exc:
                return web.json_response(
                    {"ok": False, "msg": "workflow 解析失败：%s" % str(exc)[:160]}, status=400)
    cleaned = [{"type": str(r.get("type") or "")[:60], "name": str(r.get("name") or "")[:400]}
               for r in refs if isinstance(r, dict)]
    cleaned = [r for r in cleaned if r["type"] and r["name"]][:400]
    loop = asyncio.get_running_loop()
    results = await loop.run_in_executor(None, model_health.resolve_many, cleaned)
    desktop = await loop.run_in_executor(None, diag._desktop)
    meta.setdefault("plugin", diag.VERSION)
    meta.setdefault("comfyui", diag._comfyui_version())
    meta.setdefault("desktop", (desktop or {}).get("version") or "")
    meta.setdefault("mode", state.config().get("preflight"))
    return web.json_response(report.build(meta, results, skipped))


async def _handle_snapshots(request):
    if request.method == "GET":
        return web.json_response({"ok": True, "items": snapshots.list_all()})
    body = await _json_body(request)
    if body is None:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    try:
        snap = snapshots.create(body.get("workflow"),
                                str(body.get("label") or ""), str(body.get("kind") or "manual"))
    except (ValueError, OSError) as exc:
        return web.json_response({"ok": False, "msg": str(exc)[:200]}, status=400)
    return web.json_response({"ok": True, "snapshot": snap})


async def _handle_snapshot_get(request):
    sid = str(request.rel_url.query.get("id", "") or "")
    snap = snapshots.get(sid)
    if snap is None:
        return web.json_response({"ok": False, "msg": "快照不存在"}, status=404)
    return web.json_response({"ok": True, "snapshot": snap})


async def _handle_snapshot_delete(request):
    body = await _json_body(request)
    sid = str((body or {}).get("id") or "")
    return web.json_response({"ok": snapshots.delete(sid)})


async def _handle_presets(request):
    if request.method == "GET":
        return web.json_response({"ok": True, "items": presets.list_all()})
    body = await _json_body(request)
    if body is None:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    payload = body.get("preset") if isinstance(body.get("preset"), dict) else body
    try:
        preset = presets.save(payload)
    except ValueError as exc:
        return web.json_response({"ok": False, "msg": str(exc)}, status=400)
    return web.json_response({"ok": True, "preset": preset, "items": presets.list_all()})


async def _handle_preset_delete(request):
    body = await _json_body(request)
    ok = presets.delete(str((body or {}).get("id") or ""))
    if not ok:
        return web.json_response({"ok": False, "msg": "预设不存在"}, status=404)
    return web.json_response({"ok": True, "items": presets.list_all()})


async def _handle_preset_rename(request):
    body = await _json_body(request)
    try:
        ok = presets.rename(str((body or {}).get("id") or ""), str((body or {}).get("name") or ""))
    except ValueError as exc:
        return web.json_response({"ok": False, "msg": str(exc)}, status=400)
    if not ok:
        return web.json_response({"ok": False, "msg": "预设不存在"}, status=404)
    return web.json_response({"ok": True, "items": presets.list_all()})


async def _handle_queue(request):
    if request.method == "GET":
        return web.json_response({"ok": True, **queue.summary()})
    body = await _json_body(request)
    items = (body or {}).get("items")
    if not isinstance(items, list) or not items:
        return web.json_response({"ok": False, "msg": "items 需为非空数组"}, status=400)
    added, skipped, rows = queue.enqueue(items[:50])
    return web.json_response({"ok": True, "added": added, "skipped": skipped,
                              "items": rows, "counts": queue.summary().get("counts")})


async def _handle_queue_action(request):
    body = await _json_body(request)
    ok, msg = queue.action(str((body or {}).get("id") or ""),
                           str((body or {}).get("action") or ""))
    return web.json_response({"ok": ok, "msg": msg, "items": queue.list_items(),
                              **queue.summary()})


async def _handle_cache(request):
    if request.method == "GET":
        stats = {"files": 0, "bytes": 0}
        for _mtime, _path, size in _cache_files():
            stats["files"] += 1
            stats["bytes"] += size
        return web.json_response({"ok": True, "stats": stats,
                                  "cap_mb": state.config().get("thumb_cache_mb")})
    body = await _json_body(request)
    result = _cache_prune((body or {}).get("mb"))
    return web.json_response({"ok": True, **result})


def _norm_lora_name(text):
    """LoRA 名归一化：去目录、去权重扩展名、小写、只留字母数字与 CJK。"""
    s = str(text or "").strip().lower().replace("\\", "/")
    s = s.rsplit("/", 1)[-1]
    s = re.sub(r"\.(safetensors|ckpt|pt|pth|bin|gguf|sft)$", "", s)
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", s)


def _ref_names(entry):
    names = [entry.get("name"), entry.get("file"), entry.get("display"),
             entry.get("name_zh"), entry.get("display_zh")]
    names += list(entry.get("aliases") or [])
    out = set()
    for n in names:
        k = _norm_lora_name(n)
        if k:
            out.add(k)
    return out


def _ref_case_match(item, names):
    """参考图条目的 loras 里有没有和该 LoRA 对得上的名字（归一化相等，或 ≥6 字互相包含）。"""
    loras = item.get("loras") if isinstance(item, dict) else None
    for l in loras if isinstance(loras, list) else []:
        if not isinstance(l, dict):
            continue
        k = _norm_lora_name(l.get("name"))
        if not k:
            continue
        if k in names:
            return True
        for n in names:
            if min(len(k), len(n)) >= 6 and (k in n or n in k):
                return True
    return False


async def _handle_refcases(request):
    """GET /cft/refcases?p=<b64>&limit=12：参考图库里用过这个 LoRA 的收藏图（只读）。"""
    q = request.rel_url.query
    try:
        rel = _b64d(q.get("p", ""))
        limit = max(1, min(24, int(q.get("limit", "12"))))
    except Exception:
        return web.json_response({"ok": False, "msg": "bad args"}, status=400)
    full = scanner.resolve(rel)
    if not full:
        return web.json_response({"ok": False, "msg": "unknown lora"}, status=404)
    entry = scanner.entry_for(rel) or {}
    names = _ref_names(entry)
    queries = []
    for cand in (entry.get("display"), entry.get("file"), entry.get("name_zh")):
        text = str(cand or "").strip()
        if text and text not in queries:
            queries.append(text)
    loop = asyncio.get_running_loop()
    matched, seen_ids, desktop_ok = [], set(), False
    for text in queries[:2]:
        data = await loop.run_in_executor(None, desktop_bridge.reference_items, text, 60)
        if data is None:
            continue
        desktop_ok = True
        for item in data.get("items") or []:
            if not isinstance(item, dict) or not _ref_case_match(item, names):
                continue
            iid = item.get("image_id")
            if iid in seen_ids:
                continue
            seen_ids.add(iid)
            matched.append({
                "image_id": iid,
                "filename": str(item.get("filename") or "")[:200],
                "collection": str(item.get("collection") or "")[:120],
                "base_model": str(item.get("base_model") or "")[:120],
                "prompt": str(item.get("prompt") or "")[:600],
                "negative": str(item.get("negative") or "")[:300],
                "saved_at": item.get("saved_at") or 0,
                "loras": [{"name": str(l.get("name") or "")[:200], "weight": l.get("weight")}
                          for l in (item.get("loras") or []) if isinstance(l, dict)][:8],
            })
        if len(matched) >= limit:
            break
    if not desktop_ok:
        return web.json_response({"ok": False, "desktop": False,
                                  "msg": "桌面端未运行，无法读取参考图库", "items": []})
    matched.sort(key=lambda r: float(r.get("saved_at") or 0), reverse=True)
    return web.json_response({"ok": True, "desktop": True, "items": matched[:limit],
                              "total": len(matched)})


async def _handle_refthumb(request):
    """GET /cft/refthumb?p=<b64>&id=<image_id>：参考图缩略图代理（桌面端离线回 404）。"""
    q = request.rel_url.query
    try:
        rel = _b64d(q.get("p", ""))
        image_id = int(q.get("id", "0"))
    except Exception:
        return web.json_response({"ok": False, "msg": "bad args"}, status=400)
    if not scanner.resolve(rel):
        return web.json_response({"ok": False, "msg": "unknown lora"}, status=404)
    if image_id <= 0:
        return web.json_response({"ok": False, "msg": "bad id"}, status=400)
    loop = asyncio.get_running_loop()
    data = await loop.run_in_executor(None, desktop_bridge.reference_thumbnail, image_id, _THUMB_W)
    if not data:
        return web.json_response({"ok": False, "msg": "no thumb"}, status=404)
    return web.Response(body=data, content_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=3600"})


def register_routes():
    routes = PromptServer.instance.routes
    routes.get("/cft/loras")(_handle_loras)
    routes.get("/cft/preview")(_handle_preview)
    routes.get("/cft/detail")(_handle_detail)
    routes.get("/cft/refcases")(_handle_refcases)
    routes.get("/cft/refthumb")(_handle_refthumb)
    routes.post("/cft/reveal")(_handle_reveal)
    routes.post("/cft/translate")(_handle_translate)
    routes.post("/cft/check")(_handle_check)
    routes.post("/cft/deps/search")(_handle_deps_search)
    routes.post("/cft/deps/download")(_handle_deps_download)
    routes.post("/cft/deps/status")(_handle_deps_status)
    routes.post("/cft/deps/local")(_handle_deps_local)
    routes.get("/cft/thumb")(_handle_thumb)
    routes.get("/cft/hello")(_handle_hello)
    routes.get("/cft/settings")(_handle_settings_get)
    routes.post("/cft/settings")(_handle_settings_post)
    routes.get("/cft/diag")(_handle_diag)
    routes.get("/cft/preflight")(_handle_preflight_state)
    routes.post("/cft/report")(_handle_report)
    routes.get("/cft/snapshots")(_handle_snapshots)
    routes.post("/cft/snapshots")(_handle_snapshots)
    routes.get("/cft/snapshots/get")(_handle_snapshot_get)
    routes.post("/cft/snapshots/delete")(_handle_snapshot_delete)
    routes.get("/cft/presets")(_handle_presets)
    routes.post("/cft/presets")(_handle_presets)
    routes.post("/cft/presets/delete")(_handle_preset_delete)
    routes.post("/cft/presets/rename")(_handle_preset_rename)
    routes.get("/cft/deps/queue")(_handle_queue)
    routes.post("/cft/deps/queue")(_handle_queue)
    routes.post("/cft/deps/queue/action")(_handle_queue_action)
    routes.get("/cft/cache")(_handle_cache)
    routes.post("/cft/cache")(_handle_cache)
    try:
        from . import testrun_routes
        testrun_routes.register(routes)
    except Exception as exc:
        state.record_error("testrun-routes", exc)
        print("[cft-lora-picker] 批量试跑路由注册失败：%s" % exc)
    print("[cft-lora-picker] 路由已注册：/cft/loras /cft/preview /cft/detail /cft/refcases "
          "/cft/refthumb /cft/reveal /cft/translate /cft/check /cft/deps/* /cft/thumb "
          "/cft/hello /cft/settings /cft/diag /cft/preflight /cft/report /cft/snapshots* "
          "/cft/presets* /cft/cache /cft/testrun/*")

