# -*- coding: utf-8 -*-
"""CFT 插件无头验收用的 mock 桥：不碰真实 ComfyUI / 桌面端，只回答插件要的那几个路由。

用法：python tests/plugin_harness/server.py [port]
页面：/（LoRA 选择器）、/health（工作流体检）、/stack（CftLoraStack）、/imgs（图片选择器）。
"""
import base64
import http.server
import json
import os
import socketserver
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
JS_LORA = os.path.join(ROOT, "comfyui_plugins", "cft-lora-picker", "web", "js")
JS_IMG = os.path.join(ROOT, "comfyui_plugins", "cft-image-picker", "web", "js")

TINY_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

OUTPUT_ITEMS = [
    {"src": "output", "image_id": "run/0001.png", "filename": "0001.png", "label": "run/0001.png",
     "collection": "output", "base_model": "", "ratio": "", "width": None, "height": None,
     "starred": 0, "has_meta": 0, "path": "run/0001.png", "size": 2048, "mtime": 1765000100,
     "preview": "/cftimg/preview?src=output&id=run%2F0001.png"},
    {"src": "output", "image_id": "0002.png", "filename": "0002.png", "label": "0002.png",
     "collection": "output", "base_model": "", "ratio": "", "width": None, "height": None,
     "starred": 0, "has_meta": 0, "path": "0002.png", "size": 4096, "mtime": 1765000200,
     "preview": "/cftimg/preview?src=output&id=0002.png"},
]

ITEMS = [
    {"name": "Qwen2.1-白龙娘.safetensors", "file": "Qwen2.1-白龙娘", "display": "White Dragon Girl Chat GPT",
     "name_zh": "白龙娘", "display_zh": "白龙娘",
     "aliases": ["white_dragon_girl.safetensors", "white_dragon_girl_v2.safetensors", "Qwen2.1-白龙娘"],
     "nest": "Chat GPT白龙娘", "base": "MOSS", "tags": ["character", "anime"], "words": ["bailongniang"],
     "creator": "whitecat", "dl": 1234, "size_mb": 88.5, "mtime": 1765000000, "has_info": True,
     "description": "A Chinese dragon girl character LoRA, trained on 60 images.",
     "description_zh": "", "activation_text": "", "has_comments": False, "n_imgs": 0,
     "preview": "", "fav": False, "upd": False, "nsfw": False},
    {"name": "plain_style.safetensors", "file": "plain_style", "display": "Plain Style",
     "name_zh": "", "display_zh": "", "aliases": ["Plain Style LoRA"], "nest": "styles",
     "base": "Illustrious", "tags": ["style"], "words": ["plain style"], "creator": "someone",
     "dl": 42, "size_mb": 12.0, "mtime": 1764000000, "has_info": True,
     "description": "A flat style LoRA.", "description_zh": "平涂风格 LoRA。", "activation_text": "",
     "has_comments": False, "n_imgs": 0, "preview": "", "fav": False, "upd": False, "nsfw": False},
    {"name": "Krea2-moodyKrea2Mix_v20_东方版_fp8.safetensors", "file": "Krea2-moodyKrea2Mix_v20_东方版_fp8",
     "display": "Moody Krea2 Mix", "name_zh": "忧郁 Krea2 混合", "display_zh": "忧郁 Krea2 混合",
     "aliases": ["moodykrea2mix_v20.safetensors"], "nest": "Krea2", "base": "Krea2", "tags": ["style"],
     "words": [], "creator": "zzz", "dl": 9999, "size_mb": 6.1, "mtime": 1763000000, "has_info": True,
     "description": "Eastern aesthetic mix.", "description_zh": "", "activation_text": "",
     "has_comments": False, "n_imgs": 0, "preview": "", "fav": False, "upd": False, "nsfw": False},
]

HTML = """<!doctype html><html><head><meta charset="utf-8"><title>picker</title>
<style>html,body{margin:0;background:#17171a;color:#e8e8ec;font-family:system-ui,"Microsoft YaHei"}</style>
</head><body>
<script type="module">
import { openPicker } from "/web/js/cft_lora_picker.js";
openPicker({ current: [], onApply: (l) => { window.__applied = l; }, onExpand: () => {}, baseHint: "" });
window.__ready = true;
</script></body></html>"""

APP_STUB = """export const app = {
  graph: {
    _nodes: [], setDirtyCanvas() {},
    getNodeById(id) { return (window.__app.graph._nodes || []).find((n) => n.id === Number(id)) || null; },
  },
  canvas: {
    centerOnNode(node) { window.__centered = node && node.id; },
    selectNode(node) { window.__selected = node && node.id; },
  },
  registerExtension(ext) { window.__cftExt = ext; },
  extensionManager: { toast: { add(o) { (window.__toasts = window.__toasts || []).push(o); } } },
  ui: {}
};
window.__app = app;"""

PAGE_HEAD = ('<!doctype html><html><head><meta charset="utf-8">'
             '<style>html,body{margin:0;background:#1b1b1f;color:#e8e8ec;'
             'font-family:system-ui,"Microsoft YaHei"}</style></head><body>')

HEALTH_HTML = PAGE_HEAD + (
    '<script type="module">import "/web/js/cft_workflow_health.js"; window.__ready = true;</script>'
    '</body></html>')
STACK_HTML = PAGE_HEAD + (
    '<script type="module">import "/web/js/cft_lora_stack.js"; window.__ready = true;</script>'
    '</body></html>')
TESTRUN_HTML = PAGE_HEAD + (
    '<script type="module">'
    'import { openTestRun } from "/web/js/cft_testrun.js";'
    'openTestRun({ loras: ["Qwen2.1-白龙娘.safetensors", "plain_style.safetensors"] });'
    'window.__ready = true;'
    '</script></body></html>')
IMGS_HTML = PAGE_HEAD + (
    '<script type="module">'
    'import { openImgPicker } from "/web/js/cft_img_picker.js";'
    'openImgPicker({ current: null, onApply: (s) => { window.__applied = s; },'
    ' onApplyMany: (l) => { window.__many = l; } });'
    'window.__ready = true;'
    '</script></body></html>')


def _lib_items():
    return [
        {"src": "reference", "image_id": 1, "preview": "", "label": "图一",
         "filename": "one.png", "width": 1024, "height": 1024, "ratio": "1:1",
         "base_model": "SDXL", "collection": "测试集合", "starred": False},
        {"src": "reference", "image_id": 2, "preview": "", "label": "图二",
         "filename": "two.png", "width": 832, "height": 1216, "ratio": "2:3",
         "base_model": "SDXL", "collection": "测试集合", "starred": True},
        {"src": "reference", "image_id": 3, "preview": "", "label": "图三",
         "filename": "three.png", "width": 1216, "height": 832, "ratio": "3:2",
         "base_model": "Illustrious", "collection": "其它", "starred": False},
    ]


def _search_items(more):
    if more:
        return [{
            "id": 2222, "name": "SDXL Refiner 1.0", "type": "Checkpoint", "nsfw": False,
            "creator": "stability", "base_models": ["SDXL 1.0"],
            "stats": {"downloads": 99, "thumbs_up": 1},
            "versions": [{
                "id": 3333, "name": "v1.0", "base_model": "SDXL 1.0",
                "files": [{"id": 91, "name": "sd_xl_refiner_1.0.safetensors",
                           "size_kb": 6144, "type": "Model", "primary": True}],
                "images": [],
            }],
        }]
    return [{
        "id": 1234, "name": "SDXL Base 1.0", "type": "Checkpoint", "nsfw": False,
        "creator": "stability", "base_models": ["SDXL 1.0"],
        "stats": {"downloads": 1234567, "thumbs_up": 4200},
        "versions": [{
            "id": 5678, "name": "v1.0", "base_model": "SDXL 1.0",
            "files": [{"id": 90, "name": "sd_xl_base_1.0.safetensors",
                       "size_kb": 6938048, "type": "Model", "primary": True}],
            "images": [{
                "url": "https://image.civitai.com/u/original=true/1.jpeg",
                "thumb": "https://image.civitai.com/u/width=160,optimized=true/1.jpeg",
                "nsfw_level": 1, "width": 800, "height": 600}],
        }],
    }]


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, payload, code=200):
        return self._send(code, json.dumps(payload, ensure_ascii=False))

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        path = self.path.split("?")[0]
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            body = {}
        if path == "/__reset":
            STATUS.clear()
            return self._json({"ok": True})
        if path == "/cft/testrun/runs":
            rid = "run-%d" % (len(TESTRUN["order"]) + 1)
            loras = body.get("loras") or []
            prompts = body.get("prompts") or {}
            jobs = []
            idx = 0
            for name in loras:
                key = "k%d" % (abs(hash(name)) % 100000)
                for pkey in ("real", "cartoon"):
                    jobs.append({"id": "j%d" % idx, "run_id": rid, "idx": idx, "lora_name": name,
                                 "lora_key": key, "prompt_key": pkey, "prompt_idx": idx % 2,
                                 "seed": body.get("seed", 0), "strength": body.get("strength", 0.8),
                                 "status": "done" if idx < 2 else "pending", "error": "",
                                 "filename": "%s__%s.png" % (name.split(".")[0], pkey),
                                 "width": 1024, "height": 1024, "duration_ms": 1200,
                                 "worker_name": "harness"})
                    idx += 1
            for pkey in ("real", "cartoon"):
                jobs.append({"id": "j%d" % idx, "run_id": rid, "idx": idx, "lora_name": "",
                             "lora_key": "__baseline__", "prompt_key": pkey,
                             "prompt_idx": idx % 2, "seed": body.get("seed", 0),
                             "strength": body.get("strength", 0.8), "status": "pending",
                             "error": "", "filename": "_baseline__%s.png" % pkey,
                             "width": 0, "height": 0, "duration_ms": 0, "worker_name": ""})
                idx += 1
            run = {"id": rid, "name": body.get("name") or "批量试跑", "created_at": 1765000000,
                   "updated_at": 1765000000, "status": "running",
                   "template_id": body.get("template_id") or "moss", "template_version": 1,
                   "template_label": "MOSS Image（Flux.2 系）",
                   "params": {"base_model": body.get("base_model") or "m.pt",
                              "prompts": prompts, "seed": body.get("seed", 0),
                              "strength": body.get("strength", 0.8)},
                   "created_by": "harness"}
            TESTRUN["runs"][rid] = {"run": run, "jobs": jobs}
            TESTRUN["order"].append(rid)
            return self._json({"ok": True, "run": _testrun_detail(rid)})
        if path == "/cft/testrun/run/action":
            rid = body.get("id") or ""
            run = TESTRUN["runs"].get(rid)
            if not run:
                return self._json({"ok": False, "msg": "run 不存在"}, 404)
            action = body.get("action")
            if action == "pause":
                run["run"]["status"] = "paused"
            elif action == "resume":
                run["run"]["status"] = "running"
            elif action == "cancel":
                run["run"]["status"] = "cancelled"
            return self._json({"ok": True, "run": _testrun_detail(rid)})
        if path == "/cft/testrun/profiles":
            loras = body.get("loras") or []
            keys = {name: "k%d" % (abs(hash(name)) % 100000) for name in loras}
            profiles = {keys[name]: _harness_profile(keys[name]) for name in loras}
            return self._json({"ok": True, "profiles": profiles, "keys": keys})
        if path == "/cft/testrun/profile":
            name = body.get("lora_name") or ""
            key = "k%d" % (abs(hash(name)) % 100000)
            if body.get("reset"):
                TESTRUN["profiles"].pop(key, None)
            else:
                TESTRUN["profiles"][key] = body.get("profile") or {}
            return self._json({"ok": True, "profile": _harness_profile(key)})
        if path == "/cft/testrun/mark":
            rid = body.get("run") or ""
            key = body.get("lora_key") or ""
            mark = body.get("mark") or ""
            TESTRUN["marks"].setdefault(rid, {})[key] = {
                "run_id": rid, "lora_key": key, "mark": mark, "note": "",
                "updated_at": 1765000000, "node_id": "harness"}
            return self._json({"ok": True, "mark": TESTRUN["marks"][rid][key]})
        if path == "/cft/testrun/settings":
            return self._json({"ok": True, "mode": "local", "relay_url": "", "relay_ok": None,
                               "has_token": False,
                               "node": {"id": "harness", "name": "harness",
                                        "url": "http://127.0.0.1:8188", "gpu": "harness",
                                        "vram_gb": 0, "comfyui": "harness"},
                               "nodes": [], "capabilities": {"families": ["moss"],
                                                             "available": {}, "gpu": "harness",
                                                             "vram_gb": 0, "comfyui": "harness"},
                               "settings": {"testrun_relay_url": "", "testrun_node_name": "",
                                            "testrun_node_url": "", "testrun_worker_enabled": True,
                                            "testrun_yield_to_manual": True,
                                            "testrun_lora_cache_gb": 50}})
        if path == "/cft/translate":
            return self._json({"ok": True, "items": ["这是一个用 60 张图训练的中国龙娘角色 LoRA。"]})
        if path == "/cftimg/resolve":
            return self._json({"ok": True, "exists": True,
                               "path": "C:/fake/library/%s.png" % body.get("id"), "moved": False})
        if path == "/cft/check":
            results = []
            for ref in body.get("refs") or []:
                kind, name = ref.get("type"), ref.get("name")
                if kind == "loras" and name == "White_Dragon_Girl.safetensors":
                    results.append({"type": kind, "name": name, "status": "alias",
                                    "to": "Qwen2.1-白龙娘.safetensors"})
                elif kind == "loras" and name == "Qwen2.1-白龙娘.safetensors":
                    results.append({"type": kind, "name": name, "status": "ok"})
                elif kind == "checkpoints" and name == "SDXL/sd_xl_refiner_1.0.safetensors":
                    results.append({"type": kind, "name": name, "status": "ok"})
                elif kind == "checkpoints":
                    results.append({"type": kind, "name": name, "status": "missing"})
                elif kind == "vae" and name == "vae/kl-f8-v2.safetensors":
                    results.append({"type": kind, "name": name, "status": "ok"})
                elif kind == "vae":
                    results.append({"type": kind, "name": name, "status": "ambiguous",
                                    "hits": ["vae/kl-f8.safetensors", "vae/kl-f8-v2.safetensors"]})
                elif kind == "upscale_models":
                    results.append({"type": kind, "name": name, "status": "unsupported"})
                else:
                    results.append({"type": kind, "name": name, "status": "missing"})
            return self._json({"ok": True, "results": results})
        if path == "/cft/deps/search":
            more = bool(body.get("cursor"))
            return self._json({"ok": True, "query": body.get("query"),
                               "sort": body.get("sort") or "",
                               "next_cursor": "" if more else "cursor-2",
                               "items": _search_items(more)})
        if path == "/cft/deps/download":
            task = "task-%d" % (len(STATUS) + 1)
            STATUS.setdefault(task, 0)
            return self._json({"ok": True,
                               "items": [{"ok": True, "task_id": task, "model_id": 1234,
                                          "version_id": 5678}],
                               "task_ids": [task]})
        if path == "/cft/deps/status":
            tasks = []
            for task_id in body.get("task_ids") or []:
                count = STATUS.get(task_id, 0) + 1
                STATUS[task_id] = count
                if count <= 2:
                    tasks.append({"task_id": task_id, "status": "downloading",
                                  "progress": 40.0 * count, "speed": 5000000,
                                  "filename": "sd_xl_base_1.0.safetensors", "error": ""})
                else:
                    tasks.append({"task_id": task_id, "status": "done", "progress": 100.0,
                                  "filename": "sd_xl_base_1.0.safetensors", "error": "",
                                  "dest_dir": "C:/models/SDXL"})
            return self._json({"ok": True, "tasks": tasks})
        if path == "/cft/settings":
            patch = body.get("settings") if isinstance(body.get("settings"), dict) else body
            settings = {"preflight": "warn"}
            settings.update(patch or {})
            return self._json({"ok": True, "settings": settings})
        if path == "/cft/report":
            return self._json({"ok": True, "problems": 1, "counts": {"missing": 1, "ok": 2},
                               "markdown": "# CFT 体检报告\n\n- 缺失 1\n",
                               "json": {"problems": 1, "counts": {"missing": 1, "ok": 2}}})
        if path == "/cft/presets":
            items = body.get("items") or []
            name = body.get("name") or "未命名预设"
            preset = {"id": "p1", "name": name, "items": items, "count": len(items)}
            return self._json({"ok": True, "preset": preset, "items": [preset]})
        if path in ("/cft/presets/delete", "/cft/presets/rename"):
            return self._json({"ok": True, "items": []})
        if path == "/cft/snapshots":
            return self._json({"ok": True, "snapshot": {"id": "snap1", "label": "修复前",
                                                        "at": 1765000000, "nodes": 4}})
        if path == "/cft/snapshots/delete":
            return self._json({"ok": True})
        if path == "/cft/deps/queue":
            return self._json({"ok": True, "added": 1, "skipped": 0,
                               "items": [{"id": "q1", "name": "m", "status": "queued", "progress": 0,
                                          "msg": "", "key": body.get("items", [{}])[0].get("key", "")}],
                               "counts": {"queued": 1, "running": 0, "done": 0, "failed": 0},
                               "active": 1, "desktop": False})
        if path == "/cft/deps/queue/action":
            return self._json({"ok": True, "msg": "ok", "items": [],
                               "counts": {"queued": 0, "running": 0, "done": 0, "failed": 0},
                               "active": 0, "desktop": False})
        if path == "/cftimg/collect":
            items = body.get("items") or []
            results = [{"ok": True, "saved": True, "id": it.get("id"), "src": it.get("src")}
                       for it in items]
            return self._json({"ok": True, "saved": len(results), "results": results,
                               "total": len(results)})
        if path == "/cft/deps/local":
            items = []
            for ref in body.get("refs") or []:
                name = str(ref.get("name") or "")
                if name == "sd_xl_refiner_1.0.safetensors":
                    items.append({"ref": name, "local": True, "match": "local",
                                  "local_name": "SDXL/sd_xl_refiner_1.0.safetensors",
                                  "path": "C:/models/SDXL/sd_xl_refiner_1.0.safetensors"})
                else:
                    items.append({"ref": name, "local": False, "match": "candidate"})
            return self._json({"ok": True, "count": len(items), "items": items})
        return self._send(404, "{}")

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            return self._send(200, HTML, "text/html; charset=utf-8")
        if path == "/health":
            return self._send(200, HEALTH_HTML, "text/html; charset=utf-8")
        if path == "/stack":
            return self._send(200, STACK_HTML, "text/html; charset=utf-8")
        if path == "/imgs":
            return self._send(200, IMGS_HTML, "text/html; charset=utf-8")
        if path == "/testrun":
            return self._send(200, TESTRUN_HTML, "text/html; charset=utf-8")
        if path == "/cft/testrun/state":
            return self._json({"ok": True, "mode": "local", "relay_url": "", "relay_ok": None,
                               "has_token": False,
                               "node": {"id": "harness", "name": "harness",
                                        "url": "http://127.0.0.1:8188", "gpu": "harness",
                                        "vram_gb": 0, "comfyui": "harness"},
                               "nodes": [], "capabilities": {"families": ["moss", "checkpoint"],
                                                             "available": {}, "gpu": "harness",
                                                             "vram_gb": 0, "comfyui": "harness"},
                               "settings": {"testrun_relay_url": "", "testrun_node_name": "",
                                            "testrun_node_url": "", "testrun_worker_enabled": True,
                                            "testrun_yield_to_manual": True,
                                            "testrun_lora_cache_gb": 50}})
        if path == "/cft/testrun/templates":
            return self._json({"ok": True, "templates": _testrun_templates()})
        if path == "/cft/testrun/runs":
            runs = [TESTRUN["runs"][rid]["run"] for rid in TESTRUN["order"]]
            return self._json({"ok": True, "runs": runs})
        if path == "/cft/testrun/run":
            from urllib.parse import parse_qs, urlsplit
            qs = parse_qs(urlsplit(self.path).query)
            rid = (qs.get("id") or [""])[0]
            detail = _testrun_detail(rid)
            if not detail:
                return self._json({"ok": False, "msg": "run 不存在"}, 404)
            return self._json({"ok": True, "run": detail})
        if path == "/cft/testrun/image":
            return self._send(200, base64.b64decode(TINY_PNG), "image/png")
        if path == "/scripts/app.js":
            return self._send(200, APP_STUB, "application/javascript; charset=utf-8")
        if path == "/cft/thumb":
            return self._send(200, base64.b64decode(TINY_PNG), "image/png")
        if path == "/cftimg/library":
            from urllib.parse import parse_qs, urlsplit
            qs = parse_qs(urlsplit(self.path).query)
            src = (qs.get("src") or ["reference"])[0]
            if src == "output":
                return self._json({"ok": True, "src": "output", "items": OUTPUT_ITEMS,
                                   "total": len(OUTPUT_ITEMS), "page": 1, "page_size": 100,
                                   "facets": {"base": {}}, "collections": []})
            items = _lib_items()
            return self._json({"ok": True, "src": "reference", "items": items, "total": len(items),
                               "page": 1, "page_size": 100,
                               "collections": [{"id": 1, "name": "测试集合", "count": 2},
                                               {"id": 2, "name": "其它", "count": 1}],
                               "facets": {"base": {"SDXL": 2, "Illustrious": 1}}})
        if path == "/cft/hello":
            return self._json({"ok": True, "protocol": 1,
                               "plugin": {"name": "cft-lora-picker", "version": "0.13.0"},
                               "comfyui": "harness", "desktop": {"ok": False, "version": ""}})
        if path == "/cft/settings":
            return self._json({"ok": True, "settings": {"preflight": "warn"}})
        if path == "/cft/diag":
            return self._json({"ok": True, "plugin": {"name": "cft-lora-picker", "version": "0.13.0"},
                               "checks": [{"name": "插件版本", "ok": True, "detail": "0.13.0"}],
                               "errors": []})
        if path == "/cft/presets":
            return self._json({"ok": True, "items": [
                {"id": "p1", "name": "测试预设", "count": 2,
                 "items": [{"name": "Qwen2.1-白龙娘.safetensors", "sm": 0.8, "sc": 0.8, "on": True},
                           {"name": "plain_style.safetensors", "sm": 1, "sc": 1, "on": True}]}]})
        if path == "/cft/snapshots":
            return self._json({"ok": True, "items": []})
        if path == "/cft/deps/queue":
            return self._json({"ok": True, "items": [], "counts": {"queued": 0, "running": 0,
                                                                   "done": 0, "failed": 0},
                               "active": 0, "desktop": False})
        if path == "/cft/cache":
            return self._json({"ok": True, "stats": {"files": 0, "bytes": 0}, "cap_mb": 256})
        if path == "/cftimg/hello":
            return self._json({"ok": True, "protocol": 1,
                               "plugin": {"name": "cft-image-picker", "version": "0.6.0"},
                               "comfyui": "harness", "desktop": {"ok": False}})
        if path == "/cftimg/settings":
            return self._json({"ok": True, "settings": {"output_page_size": 60}})
        if path == "/cftimg/diag":
            return self._json({"ok": True, "plugin": {"name": "cft-image-picker", "version": "0.6.0"},
                               "checks": [], "errors": []})
        if path == "/cft/loras":
            return self._json({"ok": True, "desktop": False, "items": ITEMS})
        if path == "/cft/detail":
            item = ITEMS[0]
            return self._json({"ok": True, "description": item["description"], "description_zh": "",
                               "activation_text": "", "comments": "", "info": item})
        if path == "/cft/refcases":
            return self._json({"ok": True, "desktop": True, "total": 1, "items": [
                {"image_id": 101, "filename": "ref_case.png", "collection": "测试集合",
                 "base_model": "SDXL", "prompt": "white dragon girl, neon city",
                 "negative": "", "saved_at": 1700000000,
                 "loras": [{"name": "White_Dragon_Girl", "weight": 0.8}]}]})
        if path == "/cft/refthumb":
            return self._send(200, base64.b64decode(TINY_PNG), "image/png")
        if path == "/cftimg/output_meta":
            return self._json({"ok": True, "width": 768, "height": 1024, "prompt": "a cat",
                               "negative": "blurry",
                               "loras": [{"name": "style\\a.safetensors", "weight": 0.7}],
                               "seed": 42, "steps": 8, "cfg": 2.5, "sampler": "euler"})
        if path == "/cft/translate":
            return self._json({"ok": True, "items": ["这是一个用 60 张图训练的中国龙娘角色 LoRA。"]})
        if path.startswith("/web/js/"):
            rel = path[len("/web/js/"):]
            for base in (JS_LORA, JS_IMG):
                candidate = os.path.join(base, rel)
                if os.path.isfile(candidate):
                    with open(candidate, "rb") as handle:
                        return self._send(200, handle.read(),
                                          "application/javascript; charset=utf-8")
        return self._send(404, "{}")


STATUS = {}
TESTRUN = {"runs": {}, "order": [], "marks": {}, "profiles": {}}


def _harness_profile(key):
    ov = TESTRUN["profiles"].get(key) or {}
    trigger = ov.get("trigger")
    strength = ov.get("strength")
    auto_trigger = "@harness, pixel art"
    return {
        "trigger": trigger if trigger is not None else auto_trigger,
        "trigger_source": "manual" if trigger is not None else "words",
        "trigger_mode": ov.get("trigger_mode") or "prepend",
        "prompt_mode": ov.get("prompt_mode") or "family",
        "prompt_style": "natural",
        "prompt_real": ov.get("prompt_real") or "",
        "prompt_cartoon": ov.get("prompt_cartoon") or "",
        "strength": strength if strength is not None else None,
        "strength_source": "manual" if strength is not None else "family",
        "strength_clip": ov.get("strength_clip"),
        "negative": ov.get("negative") or "",
        "notes": ov.get("notes") or "",
        "auto": {"trigger": auto_trigger, "trigger_source": "words", "strength": 0.9,
                 "prompt_style": "natural", "example_prompt": "example prompt from description"},
        "overrides": {
            "trigger": trigger, "trigger_mode": ov.get("trigger_mode") or "prepend",
            "prompt_mode": ov.get("prompt_mode") or "family",
            "prompt_real": ov.get("prompt_real") or "",
            "prompt_cartoon": ov.get("prompt_cartoon") or "",
            "strength": strength, "strength_clip": ov.get("strength_clip"),
            "negative": ov.get("negative") or "", "notes": ov.get("notes") or "",
        },
    }


def _testrun_detail(run_id):
    run = TESTRUN["runs"].get(run_id)
    if not run:
        return None
    jobs = run["jobs"]
    counts = {"total": len(jobs), "pending": 0, "leased": 0, "running": 0, "done": 0,
              "failed": 0, "skipped": 0}
    for j in jobs:
        counts[j["status"]] = counts.get(j["status"], 0) + 1
    counts["active"] = counts["pending"] + counts["leased"] + counts["running"]
    r = dict(run["run"])
    r["progress"] = counts
    marks = TESTRUN["marks"].get(run_id, {})
    out_jobs = []
    for j in jobs:
        jj = dict(j)
        jj["mark"] = (marks.get(jj["lora_key"]) or {}).get("mark") or ""
        if jj["status"] == "done":
            jj["image_url"] = "/cft/testrun/image?run=%s&file=%s" % (run_id, jj["filename"])
            jj["thumb_url"] = "/cft/thumb"
        out_jobs.append(jj)
    return {"run": r, "jobs": out_jobs, "marks": list(marks.values()), "marks_map": marks}


def _testrun_templates():
    return [
        {"id": "moss", "label": "MOSS Image（Flux.2 系）", "base_models": ["moss image", "moss"],
         "supported": True, "reason": "", "loader": "unet", "clip_type": "moss_image", "prompt_style": "natural",
         "defaults": {"steps": 4, "cfg": 1.0, "sampler": "euler", "scheduler": "simple",
                      "width": 1024, "height": 1024, "resolution": 1024, "strength": 0.8},
         "prompts": {"real": "A realistic photograph of a young woman by a cafe window.",
                     "cartoon": "An anime illustration of a young woman by a cafe window."},
         "negative": "", "auto_model": "moss_image_sft_int8_convrot.safetensors",
         "auto_clip": "qwen3.5_9b_int8_convrot.safetensors", "auto_vae": "flux2-vae.safetensors",
         "models": ["moss_image_sft_int8_convrot.safetensors"],
         "clips": ["qwen3.5_9b_int8_convrot.safetensors"], "vaes": ["flux2-vae.safetensors"]},
        {"id": "checkpoint", "label": "Checkpoint（SDXL / Pony / Illustrious）",
         "base_models": ["sdxl", "pony", "illustrious"], "supported": True, "reason": "",
         "loader": "checkpoint", "clip_type": "", "prompt_style": "tags",
         "defaults": {"steps": 25, "cfg": 6.0, "sampler": "dpmpp_2m", "scheduler": "karras",
                      "width": 1024, "height": 1024, "resolution": 1024, "strength": 0.8},
         "prompts": {"real": "masterpiece, photorealistic, 1girl, cafe",
                     "cartoon": "masterpiece, anime style, 1girl, cafe"},
         "negative": "lowres, bad anatomy", "auto_model": "SDXL/base.safetensors",
         "auto_clip": "", "auto_vae": "", "models": ["SDXL/base.safetensors"],
         "clips": [], "vaes": []},
        {"id": "h3", "label": "MiniMax H3（视频 / 带音频）",
         "base_models": ["minimax h3"], "supported": False,
         "reason": "视频 / 带音频模型，不参与图像批量试跑", "loader": "unet", "clip_type": "minimax", "prompt_style": "natural",
         "defaults": {}, "prompts": {"real": "", "cartoon": ""}, "negative": "",
         "auto_model": "", "auto_clip": "", "auto_vae": "", "models": [], "clips": [], "vaes": []},
    ]


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8766
    with Server(("127.0.0.1", port), Handler) as httpd:
        print("cft plugin harness mock on http://127.0.0.1:%d" % port, flush=True)
        httpd.serve_forever()
