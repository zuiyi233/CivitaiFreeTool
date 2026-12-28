# -*- coding: utf-8 -*-
"""批量试跑路由 /cft/testrun/*：面板数据、run 管理、结果图/缩略图、标记、导出、嵌入式中转。

所有处理都转给 testrun.manager()；本地模式与中转模式对前端是同一套接口。
"""

import asyncio
import base64
import hashlib
import os
import time

from aiohttp import web

from . import state, testrun


def _manager():
    return testrun.manager()


async def _json_body(request):
    try:
        raw = await request.read()
        if not raw:
            return {}
        data = __import__("json").loads(raw.decode("utf-8", "replace"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _b64d(text):
    s = str(text or "").replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    return base64.b64decode(s).decode("utf-8", "replace")


def _token_ok(request):
    token = _manager().settings().get("testrun_relay_token") or ""
    if not token:
        return True
    got = ""
    try:
        got = request.headers.get("X-CFT-Token", "") or ""
    except Exception:
        got = ""
    return hashlib.sha256(got.encode("utf-8")).digest() == hashlib.sha256(
        token.encode("utf-8")).digest()


async def _handle_state(request):
    loop = asyncio.get_running_loop()
    data = await loop.run_in_executor(None, _manager().state)
    return web.json_response(data)


async def _handle_settings(request):
    body = await _json_body(request)
    if body is None:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    patch = body.get("settings") if isinstance(body.get("settings"), dict) else body
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, _manager().update_settings, patch)
    data = await loop.run_in_executor(None, _manager().state)
    return web.json_response(data)


async def _handle_templates(request):
    loop = asyncio.get_running_loop()
    items = await loop.run_in_executor(None, _manager().templates)
    return web.json_response({"ok": True, "templates": items})


async def _handle_runs(request):
    loop = asyncio.get_running_loop()
    if request.method == "GET":
        try:
            limit = int(request.rel_url.query.get("limit", "30"))
        except (TypeError, ValueError):
            limit = 30
        runs = await loop.run_in_executor(None, _manager().list_runs, limit)
        return web.json_response({"ok": True, "runs": runs})
    body = await _json_body(request)
    if body is None:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    try:
        detail = await loop.run_in_executor(None, _manager().create_run, body)
    except ValueError as exc:
        return web.json_response({"ok": False, "msg": str(exc)[:300]}, status=400)
    except Exception as exc:
        return web.json_response({"ok": False, "msg": "%s: %s" % (
            type(exc).__name__, str(exc)[:300])}, status=502)
    return web.json_response({"ok": True, "run": detail})


async def _handle_run(request):
    run_id = str(request.rel_url.query.get("id", "") or "")
    loop = asyncio.get_running_loop()
    detail = await loop.run_in_executor(None, _manager().run_detail, run_id)
    if not detail:
        return web.json_response({"ok": False, "msg": "run 不存在"}, status=404)
    return web.json_response({"ok": True, "run": detail})


async def _handle_run_action(request):
    body = await _json_body(request)
    if body is None:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    run_id = str(body.get("id") or body.get("run") or "")
    action = str(body.get("action") or "")
    loop = asyncio.get_running_loop()
    try:
        detail = await loop.run_in_executor(None, _manager().run_action, run_id, action)
    except ValueError as exc:
        return web.json_response({"ok": False, "msg": str(exc)[:200]}, status=400)
    if not detail:
        return web.json_response({"ok": False, "msg": "run 不存在"}, status=404)
    return web.json_response({"ok": True, "run": detail})


async def _handle_image(request):
    query = request.rel_url.query
    run_id = str(query.get("run", "") or "")
    filename = str(query.get("file", "") or "")
    loop = asyncio.get_running_loop()
    try:
        data = await loop.run_in_executor(None, _manager().image_bytes, run_id, filename)
    except FileNotFoundError:
        return web.json_response({"ok": False, "msg": "图片不存在"}, status=404)
    except Exception as exc:
        return web.json_response({"ok": False, "msg": str(exc)[:200]}, status=502)
    return web.Response(body=data, content_type="image/png",
                        headers={"Cache-Control": "private, max-age=86400"})


async def _handle_thumb(request):
    query = request.rel_url.query
    run_id = str(query.get("run", "") or "")
    filename = str(query.get("file", "") or "")
    loop = asyncio.get_running_loop()
    try:
        data = await loop.run_in_executor(None, _manager().image_bytes, run_id, filename)
    except FileNotFoundError:
        return web.json_response({"ok": False, "msg": "图片不存在"}, status=404)
    except Exception as exc:
        return web.json_response({"ok": False, "msg": str(exc)[:200]}, status=502)
    from .server_routes import _jpeg_bytes
    key = hashlib.sha1(("%s|%s|%d" % (run_id, filename, len(data))).encode()).hexdigest()[:24]
    try:
        jpeg = await loop.run_in_executor(None, _jpeg_bytes, data, key)
    except Exception as exc:
        return web.json_response({"ok": False, "msg": str(exc)[:200]}, status=502)
    return web.Response(body=jpeg, content_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})


async def _handle_mark(request):
    body = await _json_body(request)
    if body is None:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    run_id = str(body.get("run") or body.get("run_id") or "")
    key = str(body.get("lora_key") or "")
    mark = str(body.get("mark") or "")
    note = str(body.get("note") or "")
    loop = asyncio.get_running_loop()
    try:
        row = await loop.run_in_executor(None, _manager().set_mark, run_id, key, mark, note)
    except ValueError as exc:
        return web.json_response({"ok": False, "msg": str(exc)[:200]}, status=400)
    except Exception as exc:
        return web.json_response({"ok": False, "msg": str(exc)[:200]}, status=502)
    return web.json_response({"ok": True, "mark": row})


async def _handle_profiles(request):
    body = await _json_body(request)
    if body is None:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    loras = body.get("loras") if isinstance(body.get("loras"), list) else []
    loop = asyncio.get_running_loop()
    profiles = await loop.run_in_executor(None, _manager().profiles_for, loras)
    keys = {str(n): testrun.lora_key(str(n)) for n in loras if str(n or "").strip()}
    return web.json_response({"ok": True, "profiles": profiles, "keys": keys})


async def _handle_profile(request):
    body = await _json_body(request)
    if body is None:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    name = str(body.get("lora_name") or "")
    loop = asyncio.get_running_loop()
    try:
        if body.get("reset"):
            profile = await loop.run_in_executor(None, _manager().reset_profile, name)
        else:
            profile = await loop.run_in_executor(
                None, _manager().set_profile, name, body.get("profile") or {})
    except ValueError as exc:
        return web.json_response({"ok": False, "msg": str(exc)[:200]}, status=400)
    except Exception as exc:
        return web.json_response({"ok": False, "msg": "%s: %s" % (
            type(exc).__name__, str(exc)[:200])}, status=502)
    return web.json_response({"ok": True, "profile": profile})


async def _handle_lora(request):
    if not _token_ok(request):
        return web.json_response({"ok": False, "msg": "token 不匹配"}, status=403)
    try:
        rel = _b64d(request.rel_url.query.get("p", ""))
    except Exception:
        return web.json_response({"ok": False, "msg": "bad args"}, status=400)
    try:
        from . import scanner
        full = scanner.resolve(rel)
    except Exception:
        full = None
    if not full:
        return web.json_response({"ok": False, "msg": "unknown lora"}, status=404)
    loop = asyncio.get_running_loop()

    def _read():
        with open(full, "rb") as fh:
            return fh.read()

    try:
        data = await loop.run_in_executor(None, _read)
    except OSError as exc:
        return web.json_response({"ok": False, "msg": str(exc)[:160]}, status=502)
    return web.Response(body=data, content_type="application/octet-stream")


async def _handle_export(request):
    run_id = str(request.rel_url.query.get("run", "") or "")
    loop = asyncio.get_running_loop()
    try:
        result = await loop.run_in_executor(None, _manager().export_gallery, run_id)
    except ValueError as exc:
        return web.json_response({"ok": False, "msg": str(exc)[:200]}, status=404)
    except Exception as exc:
        return web.json_response({"ok": False, "msg": str(exc)[:200]}, status=502)
    return web.json_response({"ok": True, **result})


async def _handle_gallery(request):
    run_id = str(request.rel_url.query.get("run", "") or "")
    path = _manager().gallery_path(run_id)
    if not os.path.isfile(path):
        return web.json_response({"ok": False, "msg": "尚未导出 gallery.html"}, status=404)
    with open(path, "rb") as fh:
        data = fh.read()
    return web.Response(body=data, content_type="text/html")


async def _handle_import_library(request):
    """把本批次试跑结果纳入桌面端资源库（经 desktop_bridge 调桌面端 RPC）。"""
    body = await _json_body(request)
    if body is None:
        return web.json_response({"ok": False, "msg": "bad body"}, status=400)
    run_id = str(body.get("run") or body.get("run_id") or body.get("id") or "")
    loop = asyncio.get_running_loop()

    def _run():
        from . import desktop_bridge
        try:
            output_dir = os.path.dirname(_manager().local_results_dir())
        except Exception:
            output_dir = ""
        return desktop_bridge.import_testrun(run_id, output_dir=output_dir)

    ok, payload = await loop.run_in_executor(None, _run)
    if not ok:
        return web.json_response({"ok": False, "msg": str(payload)[:300]}, status=502)
    data = dict(payload) if isinstance(payload, dict) else {"ok": True, "msg": str(payload)}
    data.setdefault("ok", True)
    return web.json_response(data)


async def _handle_nodes(request):
    loop = asyncio.get_running_loop()
    try:
        nodes = await loop.run_in_executor(None, _manager().store().list_nodes)
    except Exception as exc:
        return web.json_response({"ok": False, "msg": str(exc)[:200]}, status=502)
    return web.json_response({"ok": True, "nodes": nodes})


async def _handle_relay(request):
    """嵌入式中转：/cft/testrun/relay/* → RelayServer.handle()。"""
    tail = ""
    try:
        tail = request.match_info.get("tail", "")
    except Exception:
        tail = ""
    path = "/relay/" + str(tail or "")
    query = dict(request.rel_url.query)
    headers = dict(request.headers)
    try:
        body = await request.read()
    except Exception:
        body = b""
    loop = asyncio.get_running_loop()
    status, ctype, data = await loop.run_in_executor(
        None, _manager().relay_server().handle, request.method, path, query, headers, body)
    return web.Response(body=data, status=status, content_type=str(ctype).split(";")[0].strip())


def register(routes):
    routes.get("/cft/testrun/state")(_handle_state)
    routes.post("/cft/testrun/settings")(_handle_settings)
    routes.get("/cft/testrun/templates")(_handle_templates)
    routes.get("/cft/testrun/runs")(_handle_runs)
    routes.post("/cft/testrun/runs")(_handle_runs)
    routes.get("/cft/testrun/run")(_handle_run)
    routes.post("/cft/testrun/run/action")(_handle_run_action)
    routes.get("/cft/testrun/image")(_handle_image)
    routes.get("/cft/testrun/thumb")(_handle_thumb)
    routes.post("/cft/testrun/mark")(_handle_mark)
    routes.post("/cft/testrun/profiles")(_handle_profiles)
    routes.post("/cft/testrun/profile")(_handle_profile)
    routes.get("/cft/testrun/lora")(_handle_lora)
    routes.get("/cft/testrun/export")(_handle_export)
    routes.get("/cft/testrun/gallery")(_handle_gallery)
    routes.get("/cft/testrun/nodes")(_handle_nodes)
    routes.post("/cft/testrun/import_library")(_handle_import_library)
    routes.get("/cft/testrun/relay/{tail:.*}")(_handle_relay)
    routes.post("/cft/testrun/relay/{tail:.*}")(_handle_relay)
