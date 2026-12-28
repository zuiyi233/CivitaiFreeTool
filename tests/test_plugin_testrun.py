# -*- coding: utf-8 -*-
"""批量试跑回归：家族模板 / SQLite 任务库 / 中转 HTTP / Worker / 插件路由。

不启动真实 ComfyUI：Worker 用本地假 ComfyUI HTTP 服务；中转用真实 ThreadingHTTPServer
（随机端口）验证 RelayClient ↔ RelayServer；路由用 stub aiohttp 直接调 handler。
"""
import asyncio
import base64
import importlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
LORA = ROOT / "comfyui_plugins" / "cft-lora-picker"
if str(LORA) not in sys.path:
    sys.path.insert(0, str(LORA))

import testrun_templates  # noqa: E402
import testrun  # noqa: E402
import testrun_profiles  # noqa: E402
import testrun_store  # noqa: E402
import testrun_worker  # noqa: E402

TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")

FAKE_CAPS = {
    "families": ["checkpoint", "qwen21", "moss", "krea2", "zimage_turbo", "zimage_base",
                 "anima", "flux2klein"],
    "models": {
        "checkpoint": ["SDXL\\base.safetensors"],
        "moss": ["moss加速\\moss_image_sft_int8_convrot.safetensors"],
        "qwen21": ["qwen_image_2.1_turbo_int8_convrot.safetensors"],
        "krea2": ["Krea2\\krea2_turbo_fp8_scaled.safetensors"],
        "zimage_turbo": ["Z-Image-Turbo\\z_image_turbo_bf16.safetensors"],
        "zimage_base": ["Z-Image-Turbo\\z_image_bf16.safetensors"],
        "anima": ["anima_baseV10.safetensors"],
        "flux2klein": ["Flux.2-Klein\\flux-2-klein-4b-fp8.safetensors"],
    },
    "available": {
        "unet": ["moss加速\\moss_image_sft_int8_convrot.safetensors",
                 "qwen_image_2.1_turbo_int8_convrot.safetensors",
                 "Krea2\\krea2_turbo_fp8_scaled.safetensors",
                 "Z-Image-Turbo\\z_image_turbo_bf16.safetensors",
                 "Z-Image-Turbo\\z_image_bf16.safetensors",
                 "anima_baseV10.safetensors",
                 "Flux.2-Klein\\flux-2-klein-4b-distilled.safetensors",
                 "Flux.2-Klein\\flux-2-klein-4b-fp8.safetensors"],
        "loras": ["Anima\\anima-turbo-lora-v0.1(1).safetensors",
                  "MOSS-Image-SFT Mini Turbo LoRAs (4 Step)\\moss_image_sft_4step_v2.0_rank1_bf16.safetensors",
                  "[ Accelerator LoRAs ] Applicable to QW21 _ Minimax H3 _ HYVideo TURBO_L_554e873c\\Qwen-Image-2.1-viggle-turbo-4step-lora-r64.safetensors"],
        "ckpt": ["SDXL\\base.safetensors"],
        "clip": ["qwen3.5_9b_int8_convrot.safetensors", "qwen3vl_8b_int8_convrot.safetensors",
                 "qwen3vl_4b_fp8_scaled.safetensors", "qwen_3_4b.safetensors",
                 "qwen_3_06b_base.safetensors"],
        "vae": ["flux2-vae.safetensors", "qwen_image_2.1_vae_bf16.safetensors",
                "qwen_image_vae.safetensors", "ae.sft", "krea2RealVae_v10.safetensors"],
    },
    "has_stack": True, "gpu": "RTX 3090", "vram_gb": 25.8, "comfyui": "0.50.0",
}


def _run_payload(loras=("a.safetensors",), template="moss", base="m.pt", baseline=True):
    jobs = []
    for name in loras:
        key = testrun.lora_key(name)
        for idx, pkey in enumerate(testrun.PROMPT_KEYS):
            jobs.append({"lora_name": name, "lora_key": key, "prompt_key": pkey,
                         "prompt_idx": idx, "seed": 42, "strength": 0.8,
                         "filename": testrun.job_filename(name, pkey, 42)})
    if baseline:
        for idx, pkey in enumerate(testrun.PROMPT_KEYS):
            jobs.append({"lora_name": "", "lora_key": "__baseline__", "prompt_key": pkey,
                         "prompt_idx": idx, "seed": 42, "strength": 0.8,
                         "filename": testrun.job_filename("", pkey, 42)})
    return {
        "id": "run-" + template, "name": "测试批次", "template_id": template,
        "template_version": 1,
        "params": {"base_model": base, "clip_name": "c.pt", "vae_name": "v.pt",
                   "prompts": {"real": "REAL", "cartoon": "CARTOON"}, "negative": "NEG",
                   "seed": 42, "strength": 0.8, "steps": 4, "cfg": 1.0, "sampler": "euler",
                   "scheduler": "simple", "width": 1024, "height": 1024, "resolution": 1024},
        "jobs": jobs,
    }


# ---------------------------------------------------------------- 假 ComfyUI

class FakeComfy:
    def __init__(self, output_dir, busy=False, fail=None, delay=0.0):
        self.output_dir = output_dir
        self.busy = busy
        self.fail = fail
        self.delay = delay
        self.submitted = []
        self.interrupted = []
        self.history = {}
        self.ready_at = {}
        self.lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, code, obj):
                data = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/queue":
                    return self._json(200, {
                        "queue_running": [1] if fake.busy else [], "queue_pending": []})
                if self.path.startswith("/history/"):
                    pid = self.path.split("/history/", 1)[1]
                    with fake.lock:
                        entry = fake.history.get(pid)
                        ready = fake.ready_at.get(pid, 0)
                    if entry is None or time.time() < ready:
                        return self._json(200, {})
                    return self._json(200, {pid: entry})
                if self.path.startswith("/view"):
                    from urllib.parse import parse_qs, urlparse
                    q = parse_qs(urlparse(self.path).query)
                    fn = (q.get("filename") or [""])[0]
                    sub = (q.get("subfolder") or [""])[0]
                    path = os.path.join(fake.output_dir, sub, fn)
                    if not os.path.isfile(path):
                        return self._json(404, {"error": "not found"})
                    with open(path, "rb") as fh:
                        data = fh.read()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self._json(404, {})

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b"{}"
                data = json.loads(body.decode("utf-8", "replace") or "{}")
                if self.path == "/prompt":
                    with fake.lock:
                        fake.submitted.append(data)
                        pid = "p%d" % len(fake.submitted)
                    if fake.fail == "node_errors":
                        return self._json(200, {"prompt_id": "", "node_errors": {
                            "1": {"errors": ["bad model"]}}})
                    prefix = ""
                    for node in (data.get("prompt") or {}).values():
                        if node.get("class_type") == "SaveImage":
                            prefix = node["inputs"]["filename_prefix"]
                    sub = os.path.dirname(prefix)
                    fn = os.path.basename(prefix) + "_00001_.png"
                    os.makedirs(os.path.join(fake.output_dir, sub), exist_ok=True)
                    with open(os.path.join(fake.output_dir, sub, fn), "wb") as fh:
                        fh.write(TINY_PNG)
                    if fake.fail == "exec_error":
                        entry = {"status": {"status_str": "error", "completed": False,
                                            "messages": [["execution_error", {
                                                "node_id": "1", "node_type": "UNETLoader",
                                                "exception_type": "FileNotFoundError",
                                                "exception_message": "missing model"}]]},
                                 "outputs": {}}
                    else:
                        entry = {"status": {"status_str": "success", "completed": True},
                                 "outputs": {"11": {"images": [{
                                     "filename": fn, "subfolder": sub, "type": "output"}]}}}
                    with fake.lock:
                        fake.history[pid] = entry
                        fake.ready_at[pid] = time.time() + fake.delay
                    return self._json(200, {"prompt_id": pid, "number": 1, "node_errors": {}})
                if self.path == "/interrupt":
                    with fake.lock:
                        fake.interrupted.append(data)
                    return self._json(200, {})
                self._json(404, {})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def _stop_httpd(httpd):
    try:
        httpd.shutdown()
    except Exception:
        pass
    try:
        httpd.server_close()
    except Exception:
        pass


def _start_relay(store, token="", lora_source=None):
    server = testrun.RelayServer(store, token=token, lora_source=lora_source)
    sys.path.insert(0, str(LORA))
    import relay as relay_mod
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), relay_mod.make_handler(server))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, "http://127.0.0.1:%d" % httpd.server_address[1], server


# ---------------------------------------------------------------- 模板

class TemplateTests(unittest.TestCase):
    def test_family_matching(self):
        cases = {
            "MOSS Image": "moss", "Krea 2": "krea2", "Krea 2 Turbo": "krea2",
            "Qwen 2.1": "qwen21", "Anima": "anima", "ZImageTurbo": "zimage_turbo",
            "ZImageBase": "zimage_base", "Flux.2 Klein 9B": "flux2klein",
            "Illustrious": "checkpoint", "Pony": "checkpoint", "SDXL 1.0": "checkpoint",
            "MiniMax H3": "h3", "MiniMax H3 Image": "h3", "": "", "未知家族": "",
        }
        for base, want in cases.items():
            with self.subTest(base=base):
                self.assertEqual(testrun_templates.match_family(base), want)

    def test_graphs_per_family(self):
        params = _run_payload()["params"]
        params.update({"base_model": "m.pt", "clip_name": "c.pt", "vae_name": "v.pt"})
        expected = {
            "checkpoint": {"CheckpointLoaderSimple", "CftLoraStack", "CLIPTextEncode",
                           "EmptyLatentImage", "KSampler", "VAEDecode", "SaveImage"},
            "qwen21": {"UNETLoader", "CLIPLoader", "CftLoraStack", "QwenImage21Cache",
                       "TextEncodeQwenImage21", "VAELoader", "KSampler", "VAEDecode", "SaveImage"},
            "moss": {"UNETLoader", "CLIPLoader", "CftLoraStack", "ModelSamplingAuraFlow",
                     "CLIPTextEncode", "EmptyFlux2LatentImage", "KSampler", "VAELoader",
                     "VAEDecode", "SaveImage"},
            "krea2": {"UNETLoader", "CLIPLoader", "CftLoraStack", "CLIPTextEncode",
                      "EmptyLatentImage", "KSampler", "VAELoader", "VAEDecode", "SaveImage"},
            "zimage_turbo": {"UNETLoader", "CLIPLoader", "CftLoraStack", "ModelSamplingAuraFlow",
                             "CLIPTextEncode", "EmptySD3LatentImage", "KSampler", "VAELoader",
                             "VAEDecode", "SaveImage"},
            "zimage_base": {"UNETLoader", "CLIPLoader", "CftLoraStack", "ModelSamplingAuraFlow",
                            "CLIPTextEncode", "EmptySD3LatentImage", "KSampler", "VAELoader",
                            "VAEDecode", "SaveImage"},
            "anima": {"UNETLoader", "CLIPLoader", "CftLoraStack", "CLIPTextEncode",
                      "EmptyLatentImage", "KSampler", "VAELoader", "VAEDecode", "SaveImage"},
            "flux2klein": {"UNETLoader", "CLIPLoader", "CftLoraStack", "CLIPTextEncode",
                           "EmptyFlux2LatentImage", "RandomNoise", "CFGGuider", "KSamplerSelect",
                           "Flux2Scheduler", "SamplerCustomAdvanced", "VAELoader", "VAEDecode",
                           "SaveImage"},
        }
        for tid, classes in expected.items():
            with self.subTest(template=tid):
                graph = testrun_templates.build_graph(tid, params, {
                    "lora_name": "a.safetensors", "prompt": "REAL", "seed": 42,
                    "strength": 0.8, "filename_prefix": "cft_test/r/a__real__s42"})
                got = {node["class_type"] for node in graph.values()}
                self.assertEqual(got, classes)
                stack = next(n for n in graph.values() if n["class_type"] == "CftLoraStack")
                entries = json.loads(stack["inputs"]["loras_json"])
                self.assertEqual(entries, [{"name": "a.safetensors", "sm": 0.8, "sc": 0.8}])
                save = next(n for n in graph.values() if n["class_type"] == "SaveImage")
                self.assertEqual(save["inputs"]["filename_prefix"], "cft_test/r/a__real__s42")

    def test_baseline_has_empty_lora_list(self):
        params = _run_payload()["params"]
        graph = testrun_templates.build_graph("moss", params, {
            "lora_name": "", "prompt": "REAL", "seed": 1, "strength": 0.8,
            "filename_prefix": "x"})
        stack = next(n for n in graph.values() if n["class_type"] == "CftLoraStack")
        self.assertEqual(stack["inputs"]["loras_json"], "[]")

    def test_qwen_uses_text_encode_outputs(self):
        params = _run_payload()["params"]
        graph = testrun_templates.build_graph("qwen21", params, {
            "lora_name": "a.safetensors", "prompt": "REAL", "seed": 7, "strength": 0.6,
            "filename_prefix": "x"})
        enc = next(n for n in graph.values() if n["class_type"] == "TextEncodeQwenImage21")
        self.assertEqual(enc["inputs"]["prompt"], "REAL")
        self.assertEqual(enc["inputs"]["negative_prompt"], "NEG")
        self.assertEqual(enc["inputs"]["resolution"], 1024)
        sampler = next(n for n in graph.values() if n["class_type"] == "KSampler")
        self.assertEqual(sampler["inputs"]["positive"][1], 0)
        self.assertEqual(sampler["inputs"]["negative"][1], 1)
        self.assertEqual(sampler["inputs"]["latent_image"][1], 2)
        self.assertEqual(sampler["inputs"]["seed"], 7)
        clip = next(n for n in graph.values() if n["class_type"] == "CLIPLoader")
        self.assertEqual(clip["inputs"]["type"], "qwen_image")

    def test_flux2klein_sampler_custom(self):
        params = _run_payload()["params"]
        graph = testrun_templates.build_graph("flux2klein", params, {
            "lora_name": "", "prompt": "REAL", "seed": 9, "strength": 0.8,
            "filename_prefix": "x"})
        sched = next(n for n in graph.values() if n["class_type"] == "Flux2Scheduler")
        self.assertEqual(sched["inputs"]["steps"], 4)
        self.assertEqual(sched["inputs"]["width"], 1024)
        guider = next(n for n in graph.values() if n["class_type"] == "CFGGuider")
        self.assertEqual(guider["inputs"]["cfg"], 1.0)
        noise = next(n for n in graph.values() if n["class_type"] == "RandomNoise")
        self.assertEqual(noise["inputs"]["noise_seed"], 9)

    def test_unsupported_and_missing_model(self):
        params = _run_payload()["params"]
        with self.assertRaises(ValueError):
            testrun_templates.build_graph("h3", params, {"lora_name": "", "prompt": "x",
                                                      "seed": 1, "strength": 1,
                                                      "filename_prefix": "x"})
        bad = dict(params)
        bad["base_model"] = ""
        with self.assertRaises(ValueError):
            testrun_templates.build_graph("moss", bad, {"lora_name": "", "prompt": "x",
                                                     "seed": 1, "strength": 1,
                                                     "filename_prefix": "x"})

    def test_pick_assets_and_public_templates(self):
        avail = FAKE_CAPS["available"]
        self.assertEqual(testrun_templates.pick_model("moss", avail),
                         "moss加速\\moss_image_sft_int8_convrot.safetensors")
        self.assertEqual(testrun_templates.pick_clip("moss", avail),
                         "qwen3.5_9b_int8_convrot.safetensors")
        self.assertEqual(testrun_templates.pick_vae("moss", avail), "flux2-vae.safetensors")
        self.assertEqual(testrun_templates.pick_model("moss", avail, "other.pt"), "")
        self.assertEqual(testrun_templates.pick_model("moss", avail, avail["unet"][0]),
                         avail["unet"][0])
        pub = {t["id"]: t for t in testrun_templates.public_templates(avail)}
        self.assertTrue(pub["moss"]["auto_model"])
        self.assertTrue(pub["moss"]["prompts"]["real"])
        self.assertTrue(pub["moss"]["prompts"]["cartoon"])
        self.assertFalse(pub["h3"]["supported"])
        self.assertNotEqual(pub["moss"]["prompts"]["real"], pub["checkpoint"]["prompts"]["real"])


class AccelTests(unittest.TestCase):
    def test_resolve_accel_per_family(self):
        avail = FAKE_CAPS["available"]
        moss = testrun_templates.resolve_accel(
            "moss", "moss加速\\moss_image_sft_int8_convrot.safetensors", avail)
        self.assertTrue(moss["accelerated"])
        self.assertEqual(moss["kind"], "lora")
        self.assertEqual(moss["lora"],
                         "MOSS-Image-SFT Mini Turbo LoRAs (4 Step)\\moss_image_sft_4step_v2.0_rank1_bf16.safetensors")
        self.assertEqual(moss["strength"], 1.0)
        self.assertEqual((moss["defaults"]["steps"], moss["defaults"]["cfg"],
                          moss["defaults"]["sampler"]), (4, 1.0, "er_sde"))
        anima = testrun_templates.resolve_accel("anima", "anima_baseV10.safetensors", avail)
        self.assertTrue(anima["accelerated"])
        self.assertEqual(anima["kind"], "lora")
        self.assertEqual(anima["lora"], "Anima\\anima-turbo-lora-v0.1(1).safetensors")
        self.assertEqual((anima["defaults"]["steps"], anima["defaults"]["cfg"],
                          anima["defaults"]["sampler"]), (8, 1.0, "euler"))
        self.assertNotIn("score_9", anima["prompts"]["real"])
        self.assertIn("anime coloring", anima["prompts"]["cartoon"])
        qwen = testrun_templates.resolve_accel(
            "qwen21", "qwen_image_2.1_turbo_int8_convrot.safetensors", avail)
        self.assertEqual((qwen["kind"], qwen["accelerated"]), ("base", True))
        self.assertEqual((qwen["defaults"]["steps"], qwen["defaults"]["cfg"]), (8, 1.0))
        qwen_base = testrun_templates.resolve_accel(
            "qwen21", "qwen_image_2.1_int8_convrot.safetensors", avail)
        self.assertEqual(qwen_base["kind"], "lora")
        self.assertIn("viggle", qwen_base["lora"])
        self.assertEqual(qwen_base["defaults"]["steps"], 4)
        krea = testrun_templates.resolve_accel(
            "krea2", "Krea2\\krea2_turbo_fp8_scaled.safetensors", avail)
        self.assertEqual((krea["kind"], krea["defaults"]["steps"]), ("base", 8))
        krea_raw = testrun_templates.resolve_accel(
            "krea2", "Krea2\\Krea2-kreamania_v3_int8.safetensors", avail)
        self.assertFalse(krea_raw["accelerated"])
        self.assertEqual(krea_raw["defaults"]["steps"], 52)
        zt = testrun_templates.resolve_accel(
            "zimage_turbo", "Z-Image-Turbo\\z_image_turbo_bf16.safetensors", avail)
        self.assertEqual((zt["kind"], zt["defaults"]["steps"]), ("base", 8))
        ck = testrun_templates.resolve_accel("checkpoint", "SDXL\\base.safetensors", avail)
        self.assertFalse(ck["accelerated"])
        self.assertEqual(ck["defaults"]["steps"], 25)
        klein = testrun_templates.resolve_accel(
            "flux2klein", "Flux.2-Klein\\flux-2-klein-4b-distilled.safetensors", avail)
        self.assertEqual((klein["kind"], klein["defaults"]["steps"],
                          klein["defaults"]["cfg"]), ("base", 4, 1.0))
        klein_base = testrun_templates.resolve_accel(
            "flux2klein", "Flux.2-Klein\\flux-2-klein-4b-fp8.safetensors", avail)
        self.assertFalse(klein_base["accelerated"])
        self.assertEqual(klein_base["defaults"]["steps"], 20)

    def test_public_templates_expose_accel(self):
        pub = {t["id"]: t for t in testrun_templates.public_templates(FAKE_CAPS["available"])}
        self.assertTrue(pub["moss"]["accelerated"])
        self.assertEqual(pub["moss"]["defaults"]["steps"], 4)
        self.assertTrue(pub["moss"]["accel_lora"])
        self.assertEqual(pub["moss"]["accel_lora_strength"], 1.0)
        self.assertTrue(pub["anima"]["accelerated"])
        self.assertNotIn("score_9", pub["anima"]["prompts"]["real"])
        self.assertTrue(pub["qwen21"]["accelerated"])
        self.assertTrue(pub["krea2"]["accelerated"])
        self.assertTrue(pub["zimage_turbo"]["accelerated"])
        self.assertTrue(pub["flux2klein"]["accelerated"])
        self.assertEqual(pub["flux2klein"]["auto_model"],
                         "Flux.2-Klein\\flux-2-klein-4b-distilled.safetensors")
        self.assertEqual(pub["flux2klein"]["defaults"]["steps"], 4)
        self.assertFalse(pub["checkpoint"]["accelerated"])
        self.assertFalse(pub["zimage_base"]["accelerated"])

    def test_build_graph_accel_lora_and_fp8(self):
        params = _run_payload()["params"]
        params.update({"base_model": "Krea2\\krea2_turbo_fp8_scaled.safetensors",
                       "clip_name": "c.pt", "vae_name": "v.pt",
                       "accel_lora": {"name": "accel.safetensors", "strength": 1.0}})
        graph = testrun_templates.build_graph("krea2", params, {
            "lora_name": "a.safetensors", "prompt": "REAL", "seed": 1, "strength": 0.8,
            "filename_prefix": "x"})
        stack = next(n for n in graph.values() if n["class_type"] == "CftLoraStack")
        self.assertEqual(json.loads(stack["inputs"]["loras_json"]), [
            {"name": "accel.safetensors", "sm": 1.0, "sc": 1.0},
            {"name": "a.safetensors", "sm": 0.8, "sc": 0.8}])
        unet = next(n for n in graph.values() if n["class_type"] == "UNETLoader")
        self.assertEqual(unet["inputs"]["weight_dtype"], "fp8_e4m3fn")
        base = testrun_templates.build_graph("krea2", params, {
            "lora_name": "", "prompt": "REAL", "seed": 1, "strength": 0.8,
            "filename_prefix": "x"})
        stack = next(n for n in base.values() if n["class_type"] == "CftLoraStack")
        self.assertEqual(json.loads(stack["inputs"]["loras_json"]),
                         [{"name": "accel.safetensors", "sm": 1.0, "sc": 1.0}])
        params2 = dict(params)
        params2["base_model"] = "moss加速\\moss_image_sft_int8_convrot.safetensors"
        g2 = testrun_templates.build_graph("moss", params2, {
            "lora_name": "", "prompt": "x", "seed": 1, "strength": 1,
            "filename_prefix": "x"})
        unet2 = next(n for n in g2.values() if n["class_type"] == "UNETLoader")
        self.assertEqual(unet2["inputs"]["weight_dtype"], "default")


# ---------------------------------------------------------------- Store

class StoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.store = testrun.LocalStore(data_dir=str(self.tmp / "data"),
                                        output_dir=str(self.tmp / "out"),
                                        lora_cache_dir=str(self.tmp / "cache"))
        self.addCleanup(self.store.close)

    def test_create_run_jobs_and_progress(self):
        detail = self.store.create_run(_run_payload(loras=("a.safetensors", "b.safetensors")))
        self.assertEqual(len(detail["jobs"]), 6)
        self.assertEqual(detail["run"]["progress"]["total"], 6)
        self.assertEqual(detail["run"]["progress"]["pending"], 6)
        names = [j["filename"] for j in detail["jobs"]]
        self.assertIn("a__real__s42.png", names)
        self.assertIn("a__cartoon__s42.png", names)
        self.assertIn("_baseline__real__s42.png", names)
        self.assertEqual(detail["jobs"][0]["lora_key"], testrun.lora_key("a.safetensors"))
        self.assertEqual(detail["jobs"][-1]["lora_key"], "__baseline__")

    def test_claim_heartbeat_complete(self):
        self.store.create_run(_run_payload())
        jobs = self.store.claim_jobs("n1", 1, ["moss"], {"moss": ["m.pt"]})
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job["status"], "leased")
        self.assertEqual(job["attempt"], 1)
        self.assertEqual(job["params"]["base_model"], "m.pt")
        self.assertEqual(self.store.heartbeat(job["id"], "n1")["run_status"], "running")
        self.assertTrue(self.store.complete_job(job["id"], "n1", {
            "filename": job["filename"], "image_sha256": "abc", "width": 512, "height": 512,
            "duration_ms": 12, "prompt_id": "p1"}))
        detail = self.store.get_run("run-moss")
        self.assertEqual(detail["jobs"][0]["status"], "done")
        self.assertEqual(detail["run"]["progress"]["done"], 1)

    def test_capability_routing(self):
        self.store.create_run(_run_payload())
        self.assertEqual(self.store.claim_jobs("n1", 1, ["qwen21"], {"qwen21": ["m.pt"]}), [])
        self.assertEqual(self.store.claim_jobs("n1", 1, ["moss"], {"moss": ["other.pt"]}), [])
        self.assertEqual(len(self.store.claim_jobs("n1", 1, ["moss"], {"moss": ["m.pt"]})), 1)

    def test_fail_retry_then_failed_and_retry_action(self):
        self.store.create_run(_run_payload(loras=("a.safetensors",), baseline=False))
        job = self.store.claim_jobs("n1", 1, ["moss"], {"moss": ["m.pt"]})[0]
        self.store.fail_job(job["id"], "n1", "boom")
        detail = self.store.get_run("run-moss")
        self.assertEqual(detail["jobs"][0]["status"], "pending")
        self.assertEqual(detail["jobs"][0]["error"], "boom")
        job2 = self.store.claim_jobs("n1", 1, ["moss"], {"moss": ["m.pt"]})[0]
        self.assertEqual(job2["attempt"], 2)
        self.store.fail_job(job2["id"], "n1", "boom2")
        detail = self.store.get_run("run-moss")
        self.assertEqual(detail["jobs"][0]["status"], "failed")
        self.assertEqual(detail["run"]["status"], "running")
        detail = self.store.run_action("run-moss", "retry_failed")
        self.assertEqual(detail["jobs"][0]["status"], "pending")
        self.assertEqual(detail["run"]["status"], "running")
        other = self.store.claim_jobs("n1", 1, ["moss"], {"moss": ["m.pt"]})[0]
        self.store.complete_job(other["id"], "n1", {"filename": other["filename"]})
        self.store.run_action("run-moss", "cancel")
        self.assertEqual(self.store.get_run("run-moss")["run"]["status"], "cancelled")

    def test_lease_expiry_reclaim(self):
        self.store.create_run(_run_payload(loras=("a.safetensors",), baseline=False))
        job = self.store.claim_jobs("n1", 1, ["moss"], {"moss": ["m.pt"]})[0]
        self.assertEqual(self.store.reclaim_expired(time.time() + testrun.LEASE_TTL + 5), 1)
        detail = self.store.get_run("run-moss")
        self.assertEqual(detail["jobs"][0]["status"], "pending")
        job2 = self.store.claim_jobs("n2", 1, ["moss"], {"moss": ["m.pt"]})[0]
        self.assertEqual(job2["attempt"], 2)
        self.assertEqual(job2["node_id"], "n2")

    def test_pause_resume_cancel(self):
        self.store.create_run(_run_payload())
        self.store.run_action("run-moss", "pause")
        self.assertEqual(self.store.claim_jobs("n1", 1, ["moss"], {"moss": ["m.pt"]}), [])
        self.store.run_action("run-moss", "resume")
        job = self.store.claim_jobs("n1", 1, ["moss"], {"moss": ["m.pt"]})[0]
        self.store.run_action("run-moss", "cancel")
        detail = self.store.get_run("run-moss")
        self.assertEqual(detail["run"]["status"], "cancelled")
        self.assertTrue(all(j["status"] == "skipped" for j in detail["jobs"]))
        self.assertEqual(self.store.heartbeat(job["id"], "n1")["run_status"], "cancelled")
        self.store.fail_job(job["id"], "n1", "已取消")
        self.assertEqual(self.store.get_run("run-moss")["jobs"][0]["status"], "skipped")

    def test_marks_lww(self):
        key = testrun.lora_key("a.safetensors")
        self.store.set_mark("run-moss", key, "keep", "好", 100, "n1")
        old = self.store.set_mark("run-moss", key, "drop", "", 50, "n2")
        self.assertEqual(old["mark"], "keep")
        new = self.store.set_mark("run-moss", key, "drop", "", 200, "n2")
        self.assertEqual(new["mark"], "drop")
        self.assertEqual(self.store.marks("run-moss")[0]["node_id"], "n2")
        with self.assertRaises(ValueError):
            self.store.set_mark("run-moss", key, "nope")

    def test_nodes_register_and_online(self):
        nodes = self.store.register_node({"node_id": "n1", "name": "桌面", "url": "http://x:8188",
                                          "families": ["moss"], "models": {"moss": ["m.pt"]},
                                          "gpu": "RTX 3090", "vram_gb": 24, "has_loras": True})
        self.assertEqual(len(nodes), 1)
        self.assertTrue(nodes[0]["online"])
        self.assertEqual(nodes[0]["families"], ["moss"])
        self.assertEqual(self.store.list_nodes(online_within=-1)[0]["online"], False)

    def test_has_active_run(self):
        self.assertFalse(self.store.has_active_run())
        self.store.create_run(_run_payload())
        self.assertTrue(self.store.has_active_run())

    def test_heartbeat_keeps_busy_node_online(self):
        self.store.register_node({"node_id": "n1", "name": "桌面", "url": "http://x:8188",
                                  "families": ["moss"], "models": {"moss": ["m.pt"]},
                                  "has_loras": True})
        self.store.create_run(_run_payload())
        job = self.store.claim_jobs("n1", 1, ["moss"], {"moss": ["m.pt"]})[0]
        with self.store._lock:
            with self.store._conn:
                self.store._conn.execute("UPDATE nodes SET last_seen=? WHERE node_id='n1'",
                                         (testrun_store._now() - 300,))
        self.assertFalse(self.store.list_nodes()[0]["online"])
        self.store.heartbeat(job["id"], "n1")
        self.assertTrue(self.store.list_nodes()[0]["online"])


class LanIpTests(unittest.TestCase):
    def test_ip_kind_ranks_lan_and_skips_tun(self):
        self.assertEqual(testrun_store._ip_kind("192.168.1.20"), 0)
        self.assertEqual(testrun_store._ip_kind("172.22.22.6"), 1)
        self.assertEqual(testrun_store._ip_kind("10.0.0.5"), 2)
        self.assertEqual(testrun_store._ip_kind("100.126.185.66"), 3)
        self.assertIsNone(testrun_store._ip_kind("127.0.0.1"))
        self.assertIsNone(testrun_store._ip_kind("169.254.84.28"))
        self.assertIsNone(testrun_store._ip_kind("198.18.0.1"))
        self.assertIsNone(testrun_store._ip_kind("not-an-ip"))

    def test_lan_ip_prefers_private_over_proxy_tun(self):
        fake = {"以太网 2": ["172.22.22.6"], "Mihomo": ["198.18.0.1"],
                "Tailscale": ["100.126.185.66"], "vEthernet (Default Switch)": ["172.26.144.1"]}

        class _Addr:
            def __init__(self, address):
                self.family = testrun_store.socket.AF_INET
                self.address = address

        class _Psutil:
            @staticmethod
            def net_if_addrs():
                return {name: [_Addr(ip)] for name, ips in fake.items() for ip in ips}

        with patch.dict(sys.modules, {"psutil": _Psutil}):
            self.assertEqual(testrun_store._lan_ip(), "172.22.22.6")

    def test_lan_ip_falls_back_to_hostname_resolution(self):
        infos = [(None, None, None, None, ("198.18.0.1", 0)),
                 (None, None, None, None, ("172.22.22.6", 0)),
                 (None, None, None, None, ("169.254.1.2", 0))]
        with patch.dict(sys.modules, {"psutil": None}), \
                patch.object(testrun_store.socket, "getaddrinfo", return_value=infos):
            self.assertEqual(testrun_store._lan_ip(), "172.22.22.6")


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_extract_trigger_from_words_and_activation(self):
        trig, src = testrun_profiles.extract_trigger(
            {"words": ["@1041uuu, pixel art", "pixel art"]})
        self.assertEqual(trig, "@1041uuu, pixel art")
        self.assertEqual(src, "words")
        trig, src = testrun_profiles.extract_trigger(
            {"words": [], "activation_text": "armlock"})
        self.assertEqual((trig, src), ("armlock", "activation"))

    def test_extract_trigger_from_description(self):
        entry = {"description": "Recommended weight： 1 Trigger prompts ： armlock "
                                "Optional prompts ： spread arms"}
        trig, src = testrun_profiles.extract_trigger(entry)
        self.assertEqual(trig, "armlock")
        self.assertEqual(src, "description")
        trig, src = testrun_profiles.extract_trigger({"description": "No trigger word, enjoy it!"})
        self.assertEqual((trig, src), ("", "none"))

    def test_extract_trigger_from_chinese_words_block(self):
        desc = ("💖💖💖💖words（Head）： yul蓝梦015. 彩色眼影. 💖💖💖💖words（Clothes）： 古风衣裳. "
                "💖💖💖💖ps:huge breast")
        trig, src = testrun_profiles.extract_trigger({"description": desc})
        self.assertEqual(src, "description")
        self.assertIn("yul蓝梦015", trig)
        self.assertIn("古风衣裳", trig)
        self.assertNotIn("💖", trig)
        self.assertNotIn("huge breast", trig)

    def test_extract_strength_and_example(self):
        entry = {"description": "Recommended weight: 0.6. Trigger prompts: armlock, solo"}
        self.assertEqual(testrun_profiles.extract_strength(entry), 0.6)
        self.assertIsNone(testrun_profiles.extract_strength({"description": "nothing"}))
        self.assertEqual(testrun_profiles.extract_example_prompt(entry), "armlock, solo")

    def test_extract_strength_range_midpoint(self):
        self.assertEqual(testrun_profiles.extract_strength(
            {"description": "Recommended weight: 0.8 ~ 1.2"}), 1.0)
        self.assertEqual(testrun_profiles.extract_strength(
            {"description": "Recommended Strength: 0.6-0.8"}), 0.7)
        self.assertEqual(testrun_profiles.extract_strength(
            {"description": "Recommended Weight: 3 (Range: -4 ~ +4)"}), 3.0)

    def test_extract_trigger_cuts_notes(self):
        cases = [
            ("Trigger word: mx_labia Works without trigger word too.", "mx_labia"),
            ("Trigger word: hairu_r64 Suggestion: Use fewest quality prompts.", "hairu_r64"),
            ("Trigger word: DY. Online Workflow Experience: try it", "DY"),
            ("Trigger word: cbltcrm style (supports English & Chinese prompts)", "cbltcrm style"),
            ("Trigger word: @timeless - Weight : 0.94 for original outfit", "@timeless"),
            ("Trigger word: OnlyZankou Character: OnlyZankou, 1girl, solo", "OnlyZankou"),
            ("触发词： @dream craft, 辅助提示词： detailed fabric folds", "@dream craft"),
            ("触发词 @sy4 （放在提示词最前面）", "@sy4"),
            ("触发词： xiaoyue （中文提示词用 xiaoyue画风 ），放在提示词最前面", "xiaoyue"),
            ("触发词为 jpflim This LoRA was trained on 270 images", "jpflim"),
            ("触发词：在正向提示词第一行输入 <|visual|>luminous<|/visual|>，换行后写画面",
             "<|visual|>luminous<|/visual|>"),
            ("已更新moss版本....(moss版触发词为wangzhe) 也许你仍然需要一个饱和度工具", "wangzhe"),
        ]
        for desc, want in cases:
            trig, src = testrun_profiles.extract_trigger({"description": desc})
            self.assertEqual((trig, src), (want, "description"), desc)

    def test_extract_trigger_none_variants(self):
        for desc in (
            "Trigger Words: None (Plug and Play) ================",
            "Trigger Word: None required (Plug-and-play environmental weather slider)",
            "Trigger word: No specific trigger word",
            "Zero Trigger Word / 零触发词 ：Works out of the box—no activation tags required.",
            "触发词：无需触发词（纯滑块）",
            "这个模型不需要触发词 This model doesn't need a trigger word",
        ):
            self.assertEqual(testrun_profiles.extract_trigger({"description": desc}),
                             ("", "none"), desc)

    def test_assemble_prompt_modes(self):
        self.assertEqual(testrun_profiles.assemble_prompt("BASE", "trig"), "trig, BASE")
        self.assertEqual(testrun_profiles.assemble_prompt("BASE", "trig", "append"), "BASE, trig")
        self.assertEqual(testrun_profiles.assemble_prompt("BASE", "trig", "off"), "BASE")
        self.assertEqual(testrun_profiles.assemble_prompt("BASE", "trig", "prepend",
                                                          "CUSTOM {trigger}"), "CUSTOM trig")
        self.assertEqual(testrun_profiles.assemble_prompt("BASE", "", "prepend", "CUSTOM"), "CUSTOM")

    def test_resolve_merges_auto_and_override(self):
        entry = {"words": ["@artist"], "description": "Recommended weight: 0.6"}
        auto = testrun_profiles.resolve(entry, {}, "moss")
        self.assertEqual(auto["trigger"], "@artist")
        self.assertEqual(auto["trigger_source"], "words")
        self.assertEqual(auto["strength"], 0.6)
        self.assertEqual(auto["strength_source"], "description")
        self.assertEqual(auto["prompt_style"], "natural")
        manual = testrun_profiles.resolve(
            entry, {"trigger": "my trigger", "strength": 1.0, "prompt_mode": "tags",
                    "prompt_real": "R {trigger}"}, "moss")
        self.assertEqual(manual["trigger"], "my trigger")
        self.assertEqual(manual["trigger_source"], "manual")
        self.assertEqual(manual["strength"], 1.0)
        self.assertEqual(manual["strength_source"], "manual")
        self.assertEqual(manual["prompt_style"], "tags")
        self.assertEqual(manual["auto"]["trigger"], "@artist")
        self.assertTrue(testrun_profiles.has_override({"strength": 1.0}))
        self.assertFalse(testrun_profiles.has_override({}))

    def test_extract_auto_and_resolve_with_auto(self):
        entry = {"words": ["@artist"], "description": "Recommended weight: 0.6. "
                                                        "Trigger prompts: armlock, solo"}
        auto = testrun_profiles.extract_auto(entry, "moss")
        self.assertEqual(auto["trigger"], "@artist")
        self.assertEqual(auto["trigger_source"], "words")
        self.assertEqual(auto["strength"], 0.6)
        self.assertEqual(auto["prompt_style"], "natural")
        self.assertEqual(auto["example_prompt"], "armlock, solo")
        self.assertEqual(testrun_profiles.resolve(entry, {"strength": 1.0}, "moss", auto=auto),
                         testrun_profiles.resolve(entry, {"strength": 1.0}, "moss"))
        self.assertEqual(testrun_profiles.resolve(entry, {}, "checkpoint",
                                                  auto=testrun_profiles.extract_auto(entry, "checkpoint"))
                         ["prompt_style"], "tags")

    def test_normalize_auto(self):
        auto = testrun_profiles.normalize_auto({
            "trigger": "  @artist,  pixel art ", "trigger_source": "bogus",
            "strength": "0.65", "prompt_style": "weird", "example_prompt": "a, b"})
        self.assertEqual(auto["trigger"], "@artist, pixel art")
        self.assertEqual(auto["trigger_source"], "")
        self.assertEqual(auto["strength"], 0.65)
        self.assertEqual(auto["prompt_style"], "natural")
        self.assertEqual(auto["example_prompt"], "a, b")
        self.assertIsNone(testrun_profiles.normalize_auto({"strength": "nan"})["strength"])

    def test_store_profiles_lww(self):
        store = testrun.Store(str(self.tmp / "p.db"), results_dir=str(self.tmp / "r"),
                              lora_cache_dir=str(self.tmp / "c"))
        self.addCleanup(store.close)
        row = store.set_profile("k1", "a.safetensors", {"strength": 0.6}, 100, "n1")
        self.assertEqual(row["profile"]["strength"], 0.6)
        older = store.set_profile("k1", "a.safetensors", {"strength": 0.9}, 50, "n2")
        self.assertEqual(older["profile"]["strength"], 0.6)
        newer = store.set_profile("k1", "a.safetensors", {"strength": 0.9}, 200, "n2")
        self.assertEqual(newer["profile"]["strength"], 0.9)
        self.assertEqual(newer["node_id"], "n2")
        self.assertEqual(len(store.list_profiles()), 1)
        self.assertEqual(store.get_profile("k1")["profile"]["strength"], 0.9)
        self.assertIsNone(store.get_profile("nope"))

    def test_store_auto_profiles_lww(self):
        store = testrun.Store(str(self.tmp / "a.db"), results_dir=str(self.tmp / "r"),
                              lora_cache_dir=str(self.tmp / "c"))
        self.addCleanup(store.close)
        row = store.set_auto_profile("k1", "a.safetensors", {"trigger": "@a", "strength": 0.6},
                                     "sig1", 1, 100, "n1")
        self.assertEqual(row["auto"]["trigger"], "@a")
        self.assertEqual(row["sig_key"], "sig1")
        self.assertEqual(row["cache_v"], 1)
        older = store.set_auto_profile("k1", "a.safetensors", {"trigger": "@old"}, "sig0", 1, 50, "n2")
        self.assertEqual(older["auto"]["trigger"], "@a")
        newer = store.set_auto_profile("k1", "a.safetensors", {"trigger": "@b"}, "sig2", 2, 200, "n2")
        self.assertEqual(newer["auto"]["trigger"], "@b")
        self.assertEqual(newer["node_id"], "n2")
        self.assertEqual(len(store.list_auto_profiles()), 1)
        self.assertEqual(store.get_auto_profile("k1")["auto"]["trigger"], "@b")
        self.assertIsNone(store.get_auto_profile("nope"))

    def test_relay_profiles_roundtrip(self):
        store = testrun.Store(str(self.tmp / "relay.db"), results_dir=str(self.tmp / "rr"),
                              lora_cache_dir=str(self.tmp / "rc"))
        self.addCleanup(store.close)
        httpd, base, _server = _start_relay(store, token="tok")
        self.addCleanup(_stop_httpd, httpd)
        client = testrun.RelayClient(base, token="tok")
        row = client.set_profile("k1", "a.safetensors", {"trigger": "trig", "strength": 0.7},
                                 100, "n1")
        self.assertEqual(row["profile"]["trigger"], "trig")
        rows = client.list_profiles()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["lora_key"], "k1")
        auto_row = client.set_auto_profile("k1", "a.safetensors",
                                           {"trigger": "@auto", "strength": 0.8}, "sig1", 1,
                                           100, "n1")
        self.assertEqual(auto_row["auto"]["trigger"], "@auto")
        self.assertEqual(auto_row["sig_key"], "sig1")
        autos = client.list_auto_profiles()
        self.assertEqual(len(autos), 1)
        self.assertEqual(autos[0]["auto"]["strength"], 0.8)

    def test_build_graph_strength_clip(self):
        params = {"base_model": "m.pt", "clip_name": "c.pt", "vae_name": "v.pt",
                  "prompts": {"real": "R", "cartoon": "C"}, "negative": "", "seed": 1,
                  "strength": 0.8, "steps": 4, "cfg": 1.0, "sampler": "euler",
                  "scheduler": "simple", "width": 1024, "height": 1024, "resolution": 1024}
        graph = testrun_templates.build_graph("moss", params, {
            "lora_name": "a.safetensors", "prompt": "P", "seed": 1, "strength": 0.8,
            "strength_clip": 0.5, "filename_prefix": "x"})
        stack = next(n for n in graph.values() if n["class_type"] == "CftLoraStack")
        loras = json.loads(stack["inputs"]["loras_json"])
        self.assertEqual(loras[0]["sm"], 0.8)
        self.assertEqual(loras[0]["sc"], 0.5)


# ---------------------------------------------------------------- 中转

class RelayTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.store = testrun.Store(str(self.tmp / "relay.db"),
                                   results_dir=str(self.tmp / "results"),
                                   lora_cache_dir=str(self.tmp / "loras"))
        self.addCleanup(self.store.close)

    def test_auth_and_hello(self):
        server = testrun.RelayServer(self.store, token="tok")
        status, _ctype, body = server.handle("GET", "/relay/hello")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["auth_required"])
        status, _ctype, _body = server.handle("GET", "/relay/runs")
        self.assertEqual(status, 401)
        status, _ctype, body = server.handle("GET", "/relay/runs",
                                             headers={"X-CFT-Token": "tok"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["runs"], [])

    def test_http_roundtrip_with_client(self):
        httpd, base, _server = _start_relay(self.store, token="tok")
        self.addCleanup(_stop_httpd, httpd)
        client = testrun.RelayClient(base, "tok")
        self.assertTrue(client.ping()["ok"])
        nodes = client.register_node({"node_id": "n1", "name": "桌面", "url": "http://x:8188",
                                      "families": ["moss"], "models": {"moss": ["m.pt"]},
                                      "has_loras": True})
        self.assertEqual(nodes[0]["node_id"], "n1")
        detail = client.create_run(_run_payload())
        self.assertEqual(detail["run"]["id"], "run-moss")
        self.assertEqual(len(client.list_runs()), 1)
        self.assertEqual(client.get_run("run-moss")["run"]["progress"]["total"], 4)
        self.assertIsNone(client.get_run("missing"))
        jobs = client.claim_jobs("n1", 1, ["moss"], {"moss": ["m.pt"]})
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(client.heartbeat(job["id"], "n1")["run_status"], "running")
        uploaded = client.upload_result("run-moss", job["filename"], TINY_PNG)
        self.assertEqual(uploaded["size"], len(TINY_PNG))
        self.assertEqual(client.fetch_result("run-moss", job["filename"]), TINY_PNG)
        client.complete_job(job["id"], "n1", {"filename": job["filename"],
                                              "image_sha256": uploaded["sha256"],
                                              "width": 1, "height": 1, "duration_ms": 3,
                                              "prompt_id": "p1"})
        mark = client.set_mark("run-moss", job["lora_key"], "keep", "好", 100, "n1")
        self.assertEqual(mark["mark"], "keep")
        self.assertEqual(client.marks("run-moss")[0]["mark"], "keep")
        html = client.export_gallery("run-moss")
        self.assertIn(job["filename"], html)
        self.assertIn("基线（无 LoRA）", html)
        self.assertTrue(client.has_active_run())

    def test_lora_cache_from_source(self):
        calls = []

        def source(name_b64):
            calls.append(name_b64)
            return b"LORA-BYTES"

        httpd, base, _server = _start_relay(self.store, lora_source=source)
        self.addCleanup(_stop_httpd, httpd)
        client = testrun.RelayClient(base)
        name = "folder/a.safetensors"
        data = client.fetch_lora(testrun.lora_key(name), name, "n1")
        self.assertEqual(data, b"LORA-BYTES")
        data2 = client.fetch_lora(testrun.lora_key(name), name, "n1")
        self.assertEqual(data2, b"LORA-BYTES")
        self.assertEqual(len(calls), 1)

    def test_lora_pull_from_source_node(self):
        received = {}

        class NodeHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                received["path"] = self.path
                received["token"] = self.headers.get("X-CFT-Token")
                self.send_response(200)
                self.send_header("Content-Length", "5")
                self.end_headers()
                self.wfile.write(b"LORA!")

        node_httpd = ThreadingHTTPServer(("127.0.0.1", 0), NodeHandler)
        threading.Thread(target=node_httpd.serve_forever, daemon=True).start()
        self.addCleanup(_stop_httpd, node_httpd)
        node_url = "http://127.0.0.1:%d" % node_httpd.server_address[1]
        self.store.register_node({"node_id": "desk", "name": "桌面", "url": node_url,
                                  "has_loras": True})
        httpd, base, _server = _start_relay(self.store, token="tok")
        self.addCleanup(_stop_httpd, httpd)
        client = testrun.RelayClient(base, "tok")
        name = "x.safetensors"
        data = client.fetch_lora(testrun.lora_key(name), name, "worker")
        self.assertEqual(data, b"LORA!")
        self.assertEqual(received["token"], "tok")
        self.assertIn("/cft/testrun/lora?p=", received["path"])

    def test_relay_worker_end_to_end(self):
        comfy = FakeComfy(str(self.tmp / "comfy_out"))
        self.addCleanup(comfy.close)
        lora_bytes = b"LORA-FILE"
        httpd, base, _server = _start_relay(self.store, lora_source=lambda n: lora_bytes)
        self.addCleanup(_stop_httpd, httpd)
        client = testrun.RelayClient(base)
        client.create_run(_run_payload(loras=("a.safetensors",), baseline=False))
        cache_dir = str(self.tmp / "worker_cache")
        worker = testrun.Worker(
            client, comfy.base, "w1", output_dir=str(self.tmp / "comfy_out"),
            results_dir=str(self.tmp / "worker_out"), lora_cache_dir=cache_dir,
            lora_lookup=lambda name: None,
            capabilities_fn=lambda: {"families": ["moss"], "models": {"moss": ["m.pt"]}},
            yield_to_manual=False, sleep=lambda s: None)
        self.assertTrue(worker.tick())
        detail = client.get_run("run-moss")
        self.assertEqual(detail["jobs"][0]["status"], "done")
        self.assertEqual(detail["jobs"][0]["error"], "")
        graph = comfy.submitted[0]["prompt"]
        stack = next(n for n in graph.values() if n["class_type"] == "CftLoraStack")
        entries = json.loads(stack["inputs"]["loras_json"])
        self.assertTrue(entries[0]["name"].startswith("cfttest_"))
        self.assertTrue(os.path.isfile(os.path.join(cache_dir, entries[0]["name"])))
        self.assertEqual(client.fetch_result("run-moss", detail["jobs"][0]["filename"]), TINY_PNG)


# ---------------------------------------------------------------- Worker

class WorkerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.out = self.tmp / "out"
        self.store = testrun.LocalStore(data_dir=str(self.tmp / "data"),
                                        output_dir=str(self.out),
                                        lora_cache_dir=str(self.tmp / "cache"))
        self.addCleanup(self.store.close)
        self.comfy = FakeComfy(str(self.out))
        self.addCleanup(self.comfy.close)

    def _worker(self, **kw):
        opts = dict(output_dir=str(self.out), results_dir=str(self.out / "cft_test"),
                    lora_lookup=lambda name: "C:/fake/" + name,
                    capabilities_fn=lambda: {"families": ["moss"], "models": {"moss": ["m.pt"]}},
                    yield_to_manual=True, sleep=lambda s: None)
        opts.update(kw)
        return testrun.Worker(self.store, self.comfy.base, "n1", **opts)

    def test_tick_completes_and_renames_output(self):
        self.store.create_run(_run_payload(loras=("a.safetensors",), baseline=False))
        worker = self._worker()
        self.assertTrue(worker.tick())
        job = self.store.get_run("run-moss")["jobs"][0]
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["filename"], "a__real__s42.png")
        target = self.out / "cft_test" / "run-moss" / "a__real__s42.png"
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_bytes(), TINY_PNG)
        self.assertEqual(job["width"], 1)
        self.assertEqual(job["height"], 1)
        self.assertEqual(job["image_sha256"], __import__("hashlib").sha256(TINY_PNG).hexdigest())
        graph = self.comfy.submitted[0]["prompt"]
        save = next(n for n in graph.values() if n["class_type"] == "SaveImage")
        self.assertEqual(save["inputs"]["filename_prefix"], "cft_test/run-moss/a__real__s42")

    def test_yield_to_manual_when_queue_busy(self):
        self.store.create_run(_run_payload(loras=("a.safetensors",), baseline=False))
        self.comfy.busy = True
        self.assertFalse(self._worker().tick())
        self.assertEqual(self.store.get_run("run-moss")["jobs"][0]["status"], "pending")
        self.comfy.busy = False
        self.assertTrue(self._worker(yield_to_manual=False).tick())

    def test_node_errors_retry_then_failed(self):
        self.store.create_run(_run_payload(loras=("a.safetensors",), baseline=False))
        self.comfy.fail = "node_errors"
        worker = self._worker()
        worker.tick()
        job = self.store.get_run("run-moss")["jobs"][0]
        self.assertEqual(job["status"], "pending")
        self.assertIn("ComfyUI 拒绝工作流", job["error"])
        worker.tick()
        job = self.store.get_run("run-moss")["jobs"][0]
        self.assertEqual(job["status"], "failed")
        self.assertIn("bad model", job["error"])

    def test_exec_error_message(self):
        self.store.create_run(_run_payload(loras=("a.safetensors",), baseline=False))
        self.comfy.fail = "exec_error"
        self._worker().tick()
        job = self.store.get_run("run-moss")["jobs"][0]
        self.assertEqual(job["status"], "pending")
        self.assertIn("UNETLoader", job["error"])
        self.assertIn("missing model", job["error"])

    def test_cancel_interrupts_own_prompt(self):
        self.store.create_run(_run_payload(loras=("a.safetensors",), baseline=False))
        self.comfy.delay = 5.0
        worker = self._worker()
        with patch.object(testrun_worker, "HEARTBEAT_EVERY", 0.01):
            thread = threading.Thread(target=worker.tick)
            thread.start()
            deadline = time.time() + 5
            while not self.comfy.submitted and time.time() < deadline:
                time.sleep(0.02)
            self.store.run_action("run-moss", "cancel")
            thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertTrue(self.comfy.interrupted)
        self.assertEqual(self.comfy.interrupted[0]["prompt_id"], "p1")
        self.assertEqual(self.store.get_run("run-moss")["jobs"][0]["status"], "skipped")

    def test_timeout_interrupts(self):
        self.store.create_run(_run_payload(loras=("a.safetensors",), baseline=False))
        self.comfy.delay = 5.0
        worker = self._worker(timeout=0.05, sleep=lambda s: time.sleep(0.01))
        worker.tick()
        job = self.store.get_run("run-moss")["jobs"][0]
        self.assertEqual(job["status"], "pending")
        self.assertIn("超时", job["error"])
        self.assertEqual(self.comfy.interrupted[0]["prompt_id"], "p1")

    def test_store_image_reuses_existing_target_when_source_missing(self):
        worker = self._worker()
        target = self.out / "cft_test" / "run-moss" / "a__real__s42.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(TINY_PNG)
        saved = worker._store_image("run-moss", "a__real__s42.png", {
            "filename": "a__real__s42_00001_.png", "subfolder": "cft_test/run-moss",
            "type": "output"})
        self.assertEqual(saved["filename"], "a__real__s42.png")
        self.assertEqual(saved["width"], 1)
        self.assertEqual(saved["height"], 1)
        self.assertEqual(target.read_bytes(), TINY_PNG)


# ---------------------------------------------------------------- Manager

class ManagerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.patches = [
            patch.object(testrun.state, "data_dir", return_value=str(self.tmp / "data")),
            patch.object(testrun_store, "_default_output_dir", return_value=str(self.tmp / "out")),
            patch.object(testrun_store, "_default_lora_cache_dir", return_value=str(self.tmp / "cache")),
            patch.object(testrun.Manager, "capabilities", return_value=FAKE_CAPS),
            patch.object(testrun.Manager, "_infer_template", return_value="moss"),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        (self.tmp / "data").mkdir(parents=True, exist_ok=True)
        os.environ["CFT_TESTRUN_DISABLE_WORKER"] = "1"
        self.addCleanup(os.environ.pop, "CFT_TESTRUN_DISABLE_WORKER", None)
        self.mgr = testrun.Manager()
        self.addCleanup(self._close_mgr)

    def _close_mgr(self):
        self.mgr.stop_worker()
        local = getattr(self.mgr, "_local", None)
        if local is not None:
            local.close()
            self.mgr._local = None

    def test_create_run_and_detail(self):
        detail = self.mgr.create_run({
            "loras": ["a.safetensors", "b.safetensors"], "template_id": "moss",
            "prompts": {"real": "R", "cartoon": "C"}, "seed": 7, "strength": 0.7,
            "steps": 4, "cfg": 1.0, "width": 1024, "height": 1024})
        run = detail["run"]
        self.assertEqual(run["template_id"], "moss")
        self.assertEqual(run["params"]["base_model"],
                         "moss加速\\moss_image_sft_int8_convrot.safetensors")
        self.assertEqual(run["params"]["clip_name"], "qwen3.5_9b_int8_convrot.safetensors")
        self.assertEqual(run["params"]["vae_name"], "flux2-vae.safetensors")
        self.assertEqual(len(detail["jobs"]), 6)
        self.assertEqual(run["progress"]["total"], 6)
        listed = self.mgr.list_runs()
        self.assertEqual(listed[0]["id"], run["id"])
        self.assertEqual(self.mgr.run_detail(run["id"])["run"]["template_label"],
                         "MOSS Image（Flux.2 系）")

    def test_create_run_accel_defaults(self):
        detail = self.mgr.create_run({
            "loras": ["a.safetensors"], "template_id": "moss",
            "prompts": {"real": "R", "cartoon": "C"}, "seed": 7, "strength": 0.8})
        run = detail["run"]
        self.assertTrue(run["accelerated"])
        self.assertIn("4 步", run["accel_label"])
        self.assertEqual(run["params"]["accel_lora"]["name"],
                         "MOSS-Image-SFT Mini Turbo LoRAs (4 Step)\\moss_image_sft_4step_v2.0_rank1_bf16.safetensors")
        self.assertEqual(run["params"]["accel_lora"]["strength"], 1.0)
        self.assertEqual((run["params"]["steps"], run["params"]["cfg"],
                          run["params"]["sampler"]), (4, 1.0, "er_sde"))
        self.assertTrue(run["params"]["accel"]["accelerated"])
        anima = self.mgr.create_run({
            "loras": ["b.safetensors"], "template_id": "anima", "seed": 7})
        arun = anima["run"]
        self.assertEqual(arun["params"]["accel_lora"]["name"],
                         "Anima\\anima-turbo-lora-v0.1(1).safetensors")
        self.assertEqual((arun["params"]["steps"], arun["params"]["cfg"],
                          arun["params"]["sampler"]), (8, 1.0, "euler"))
        real = next(j for j in anima["jobs"]
                    if j["prompt_key"] == "real" and j["lora_key"] != "__baseline__")
        self.assertNotIn("score_9", real["prompt"])
        self.assertIn("anime coloring", next(
            j for j in anima["jobs"]
            if j["prompt_key"] == "cartoon" and j["lora_key"] != "__baseline__")["prompt"])
        testing_accel = self.mgr.create_run({
            "loras": ["Anima\\anima-turbo-lora-v0.1(1).safetensors"],
            "template_id": "anima", "seed": 7})
        self.assertNotIn("accel_lora", testing_accel["run"]["params"])
        self.assertTrue(testing_accel["run"]["accelerated"])

    def test_create_run_validation(self):
        with self.assertRaises(ValueError):
            self.mgr.create_run({"loras": []})
        with self.assertRaises(ValueError):
            self.mgr.create_run({"loras": ["a.safetensors"], "template_id": "nope"})
        with self.assertRaises(ValueError):
            self.mgr.create_run({"loras": ["a.safetensors"], "template_id": "h3"})
        with self.assertRaises(ValueError):
            self.mgr.create_run({"loras": ["a.safetensors"], "template_id": "moss",
                                 "base_model": "not-in-list.pt"})
        with self.assertRaises(ValueError):
            self.mgr.create_run({"loras": ["a.safetensors"], "template_id": "moss",
                                 "prompts": {"real": "", "cartoon": "C"}})

    def test_export_gallery_and_marks(self):
        detail = self.mgr.create_run({"loras": ["a.safetensors"], "template_id": "moss",
                                      "prompts": {"real": "R", "cartoon": "C"}})
        run_id = detail["run"]["id"]
        store = self.mgr.local_store()
        jobs = store.claim_jobs("n1", 1, ["moss"], FAKE_CAPS["models"])
        job = jobs[0]
        target = self.tmp / "out" / "cft_test" / run_id / job["filename"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(TINY_PNG)
        store.complete_job(job["id"], "n1", {"filename": job["filename"], "image_sha256": "x",
                                             "width": 1, "height": 1, "duration_ms": 1,
                                             "prompt_id": "p1"})
        self.mgr.set_mark(run_id, job["lora_key"], "keep", "好")
        detail = self.mgr.run_detail(run_id)
        done = next(j for j in detail["jobs"] if j["status"] == "done")
        self.assertIn("/cft/testrun/image?", done["image_url"])
        self.assertIn("/cft/testrun/thumb?", done["thumb_url"])
        self.assertEqual(done["mark"], "keep")
        exported = self.mgr.export_gallery(run_id)
        self.assertTrue(os.path.isfile(exported["path"]))
        html = Path(exported["path"]).read_text(encoding="utf-8")
        self.assertIn(job["filename"], html)
        self.assertIn("基线（无 LoRA）", html)
        self.assertIn("keep", html)
        self.assertEqual(self.mgr.image_bytes(run_id, job["filename"]), TINY_PNG)

    def test_sync_run_from_relay(self):
        relay_store = testrun.Store(str(self.tmp / "relay.db"),
                                    results_dir=str(self.tmp / "relay_results"),
                                    lora_cache_dir=str(self.tmp / "relay_loras"))
        self.addCleanup(relay_store.close)
        httpd, base, _server = _start_relay(relay_store)
        self.addCleanup(_stop_httpd, httpd)
        client = testrun.RelayClient(base)
        detail = client.create_run(_run_payload(loras=("a.safetensors",), baseline=False))
        run_id = detail["run"]["id"]
        job = client.claim_jobs("n1", 1, ["moss"], {"moss": ["m.pt"]})[0]
        client.upload_result(run_id, job["filename"], TINY_PNG)
        client.complete_job(job["id"], "n1", {"filename": job["filename"],
                                              "image_sha256": "x", "width": 1, "height": 1,
                                              "duration_ms": 1, "prompt_id": "p1"})
        with patch.object(self.mgr, "store", return_value=client):
            self.assertEqual(self.mgr.sync_run(run_id), 1)
            local = self.tmp / "out" / "cft_test" / run_id / job["filename"]
            self.assertTrue(local.is_file())
            self.assertEqual(self.mgr.image_bytes(run_id, job["filename"]), TINY_PNG)
            self.assertEqual(self.mgr.sync_run(run_id), 0)

    def test_node_id_is_per_port_and_keeps_legacy_for_8188(self):
        (self.tmp / "data" / "testrun_node.json").write_text(
            json.dumps({"id": "legacy-id"}), encoding="utf-8")
        with patch.object(testrun, "_comfy_port", return_value=8188):
            self.mgr._node = None
            self.assertEqual(self.mgr.node_id(), "legacy-id")
        with patch.object(testrun, "_comfy_port", return_value=8189):
            self.mgr._node = None
            other = self.mgr.node_id()
        self.assertNotEqual(other, "legacy-id")
        with patch.object(testrun, "_comfy_port", return_value=8188):
            self.mgr._node = None
            self.assertEqual(self.mgr.node_id(), "legacy-id")
        with patch.object(testrun, "_comfy_port", return_value=8189):
            self.mgr._node = None
            self.assertEqual(self.mgr.node_id(), other)

    def test_node_name_appends_port_for_secondary_instance(self):
        host = testrun.socket.gethostname().split(".")[0]
        with patch.object(testrun, "_comfy_port", return_value=8188):
            self.assertEqual(self.mgr.node_name(), host)
        with patch.object(testrun, "_comfy_port", return_value=8189):
            self.assertEqual(self.mgr.node_name(), "%s-8189" % host)

    def test_profiles_for_and_set_profile(self):
        entry = {"words": ["@artist"], "description": "Recommended weight: 0.6",
                 "base": "MOSS Image"}
        key = testrun.lora_key("a.safetensors")
        with patch.object(self.mgr, "_entry_for", return_value=entry):
            profs = self.mgr.profiles_for(["a.safetensors"])
            self.assertEqual(profs[key]["trigger"], "@artist")
            self.assertEqual(profs[key]["strength"], 0.6)
            saved = self.mgr.set_profile("a.safetensors", {"trigger": "manual", "strength": 1.0})
            self.assertEqual(saved["trigger"], "manual")
            self.assertEqual(saved["trigger_source"], "manual")
            self.assertEqual(saved["strength"], 1.0)
            profs = self.mgr.profiles_for(["a.safetensors"])
            self.assertEqual(profs[key]["trigger"], "manual")
            reset = self.mgr.reset_profile("a.safetensors")
            self.assertEqual(reset["trigger"], "@artist")
            self.assertEqual(reset["strength"], 0.6)

    def test_profiles_for_caches_auto_by_sig(self):
        entry = {"words": ["@artist"], "description": "Recommended weight: 0.6",
                 "base": "MOSS Image"}
        key = testrun.lora_key("a.safetensors")
        calls = []
        real = testrun_profiles.extract_auto

        def counting(e, tid=""):
            calls.append(1)
            return real(e, tid)

        self.addCleanup(testrun._PROFILE_CACHE.update,
                        {"loaded": False, "path": "", "entries": {}})
        with patch.object(self.mgr, "_entry_for", return_value=entry), \
                patch.object(self.mgr, "_entry_sig", return_value="sig1"), \
                patch.object(testrun_profiles, "extract_auto", side_effect=counting):
            profs = self.mgr.profiles_for(["a.safetensors"])
            self.assertEqual(profs[key]["trigger"], "@artist")
            self.assertEqual(len(calls), 1)
            self.mgr.profiles_for(["a.safetensors"])
            self.assertEqual(len(calls), 1, "同签名命中缓存")
            cache_file = self.tmp / "data" / "profile_cache.json"
            self.assertTrue(cache_file.is_file())
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            self.assertEqual(data["entries"][key]["sig_key"], "sig1")
            testrun._PROFILE_CACHE.update({"loaded": False, "path": "", "entries": {}})
            self.mgr.profiles_for(["a.safetensors"])
            self.assertEqual(len(calls), 1, "重启后从 profile_cache.json 恢复")
            with patch.object(self.mgr, "_entry_sig", return_value="sig2"):
                self.mgr.profiles_for(["a.safetensors"])
            self.assertEqual(len(calls), 2, "签名变化后重新提取")
            # 提取规则版本变化 → 旧缓存失效
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            data["v"] = 0
            cache_file.write_text(json.dumps(data), encoding="utf-8")
            testrun._PROFILE_CACHE.update({"loaded": False, "path": "", "entries": {}})
            with patch.object(self.mgr, "_entry_sig", return_value="sig2"):
                self.mgr.profiles_for(["a.safetensors"])
            self.assertEqual(len(calls), 3, "缓存版本不符时重新提取")

    def test_profiles_for_publishes_auto_and_reads_shared(self):
        entry = {"words": ["@artist"], "description": "Recommended weight: 0.6",
                 "base": "MOSS Image"}
        key = testrun.lora_key("a.safetensors")
        self.addCleanup(testrun._PROFILE_CACHE.update,
                        {"loaded": False, "path": "", "entries": {}})
        with patch.object(self.mgr, "_entry_for", return_value=entry), \
                patch.object(self.mgr, "_entry_sig", return_value="sig1"):
            profs = self.mgr.profiles_for(["a.safetensors"])
            self.assertEqual(profs[key]["trigger"], "@artist")
        rows = self.mgr.local_store().list_auto_profiles()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["lora_key"], key)
        self.assertEqual(rows[0]["auto"]["trigger"], "@artist")
        self.assertEqual(rows[0]["auto"]["strength"], 0.6)
        self.assertEqual(rows[0]["sig_key"], "sig1")
        self.assertEqual(rows[0]["cache_v"], testrun_profiles.CACHE_VERSION)
        with patch.object(self.mgr, "_entry_for", return_value={}), \
                patch.object(self.mgr, "_entry_sig", return_value=None):
            profs = self.mgr.profiles_for(["a.safetensors"])
        self.assertEqual(profs[key]["trigger"], "@artist")
        self.assertEqual(profs[key]["trigger_source"], "words")
        self.assertEqual(profs[key]["strength"], 0.6)
        self.assertEqual(profs[key]["auto"]["trigger"], "@artist")
        self.assertEqual(len(self.mgr.local_store().list_auto_profiles()), 1)

    def test_profiles_for_keeps_richer_shared_auto(self):
        key = testrun.lora_key("a.safetensors")
        self.addCleanup(testrun._PROFILE_CACHE.update,
                        {"loaded": False, "path": "", "entries": {}})
        self.mgr.local_store().set_auto_profile(
            key, "a.safetensors", {"trigger": "@shared", "trigger_source": "words",
                                   "strength": 0.7, "prompt_style": "natural",
                                   "example_prompt": ""},
            "sigOther", testrun_profiles.CACHE_VERSION, 100, "other")
        entry = {"base": "MOSS Image"}
        with patch.object(self.mgr, "_entry_for", return_value=entry), \
                patch.object(self.mgr, "_entry_sig", return_value="sigLocal"):
            profs = self.mgr.profiles_for(["a.safetensors"])
        self.assertEqual(profs[key]["trigger"], "@shared")
        self.assertEqual(profs[key]["strength"], 0.7)
        row = self.mgr.local_store().get_auto_profile(key)
        self.assertEqual(row["auto"]["trigger"], "@shared", "空自动层不覆盖更丰富的共享档案")
        self.assertEqual(row["node_id"], "other")

    def test_profiles_for_skips_publish_when_shared_newer(self):
        key = testrun.lora_key("a.safetensors")
        self.addCleanup(testrun._PROFILE_CACHE.update,
                        {"loaded": False, "path": "", "entries": {}})
        future = time.time() + 1000
        self.mgr.local_store().set_auto_profile(
            key, "a.safetensors", {"trigger": "@newer", "trigger_source": "words",
                                   "strength": 0.9, "prompt_style": "natural",
                                   "example_prompt": ""},
            "sigOther", testrun_profiles.CACHE_VERSION, future, "other")
        entry = {"words": ["@local"], "description": "Recommended weight: 0.6",
                 "base": "MOSS Image"}
        with patch.object(self.mgr, "_entry_for", return_value=entry), \
                patch.object(self.mgr, "_entry_sig", return_value="sigLocal"):
            profs = self.mgr.profiles_for(["a.safetensors"])
        self.assertEqual(profs[key]["trigger"], "@local", "本机侧车优先用于本机")
        row = self.mgr.local_store().get_auto_profile(key)
        self.assertEqual(row["auto"]["trigger"], "@newer", "共享更新时不回写，避免多节点来回覆盖")

    def test_create_run_uses_profiles(self):
        entry = {"words": ["@artist"], "description": "Recommended weight: 0.6",
                 "base": "MOSS Image"}
        with patch.object(self.mgr, "_entry_for", return_value=entry):
            self.mgr.set_profile("a.safetensors", {"prompt_real": "CUSTOM {trigger} photo",
                                                   "strength_clip": 0.5})
            detail = self.mgr.create_run({
                "loras": ["a.safetensors"], "template_id": "moss",
                "prompts": {"real": "R", "cartoon": "C"}, "seed": 7, "strength": 0.8})
        jobs = detail["jobs"]
        lora_jobs = [j for j in jobs if j["lora_key"] != "__baseline__"]
        base_jobs = [j for j in jobs if j["lora_key"] == "__baseline__"]
        real = next(j for j in lora_jobs if j["prompt_key"] == "real")
        cartoon = next(j for j in lora_jobs if j["prompt_key"] == "cartoon")
        self.assertEqual(real["prompt"], "CUSTOM @artist photo")
        self.assertEqual(cartoon["prompt"], "@artist, C")
        self.assertEqual(real["strength"], 0.6)
        self.assertEqual(real["strength_clip"], 0.5)
        self.assertEqual(cartoon["strength"], 0.6)
        self.assertEqual(cartoon["strength_clip"], 0.5)
        self.assertEqual(base_jobs[0]["prompt"], "R")
        self.assertEqual(base_jobs[0]["strength"], 0.8)
        self.assertTrue(detail["run"]["params"]["use_profiles"])

    def test_create_run_uniform_ignores_profiles(self):
        entry = {"words": ["@artist"], "description": "Recommended weight: 0.6",
                 "base": "MOSS Image"}
        with patch.object(self.mgr, "_entry_for", return_value=entry):
            self.mgr.set_profile("a.safetensors", {"trigger": "manual", "strength": 1.0})
            detail = self.mgr.create_run({
                "loras": ["a.safetensors"], "template_id": "moss",
                "prompts": {"real": "R", "cartoon": "C"}, "seed": 7, "strength": 0.8,
                "use_profiles": False})
        real = next(j for j in detail["jobs"]
                    if j["prompt_key"] == "real" and j["lora_key"] != "__baseline__")
        self.assertEqual(real["prompt"], "R")
        self.assertEqual(real["strength"], 0.8)
        self.assertFalse(detail["run"]["params"]["use_profiles"])


# ---------------------------------------------------------------- 路由

class _Resp(dict):
    def __init__(self, data, status=200, body=None, content_type=None, headers=None):
        super().__init__(data=data, status=status, body=body,
                         content_type=content_type, headers=headers or {})


class _Web(types.ModuleType):
    def json_response(self, data=None, status=200, **kw):
        return _Resp(data, status, **kw)

    def Response(self, body=b"", content_type="", headers=None, status=200):  # noqa: N802
        return _Resp({}, status, body=body, content_type=content_type, headers=headers or {})


class _Routes:
    def __init__(self):
        self.registered = {}

    def _decorator(self, method):
        def deco(path):
            def wrap(fn):
                self.registered[(method, path)] = fn
                return fn
            return wrap
        return deco

    def get(self, path):
        return self._decorator("GET")(path)

    def post(self, path):
        return self._decorator("POST")(path)


class _FolderPaths(types.ModuleType):
    def __init__(self, root):
        super().__init__("folder_paths")
        self.root = Path(root)
        for sub in ("user", "temp", "output", "loras"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        self.files = {"loras": {}}
        self.folder_names_and_paths = {"loras": ([str(self.root / "loras")], set())}

    def get_user_directory(self):
        return str(self.root / "user")

    def get_temp_directory(self):
        return str(self.root / "temp")

    def get_output_directory(self):
        return str(self.root / "output")

    def get_filename_list(self, kind):
        return list(self.files.get(kind) or {})

    def get_full_path(self, kind, rel):
        return (self.files.get(kind) or {}).get(rel)

    def get_folder_paths(self, kind):
        return [str(self.root / kind)] if (self.root / kind).is_dir() else []


class _Req:
    def __init__(self, body=None, query=None, method="POST", headers=None, match_info=None):
        self._body = json.dumps(body).encode("utf-8") if body is not None else b""
        self.rel_url = types.SimpleNamespace(query=query or {})
        self.method = method
        self.headers = headers or {}
        self.match_info = match_info or {}

    async def read(self):
        return self._body


class _Nodes(types.ModuleType):
    def __init__(self):
        super().__init__("nodes")

        class _LoraLoader:
            def load_lora(self, model, clip, name, sm, sc):
                return (model, clip)

        self.LoraLoader = _LoraLoader


class RouteTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        saved = {}
        for name in ("folder_paths", "nodes", "aiohttp", "aiohttp.web", "server",
                     "cft_lora_picker", "cft_image_picker", "testrun", "testrun_templates", "state"):
            saved[name] = sys.modules.get(name)
        self._saved = saved
        self.addCleanup(self._restore)
        os.environ["CFT_TESTRUN_DISABLE_WORKER"] = "1"
        self.addCleanup(os.environ.pop, "CFT_TESTRUN_DISABLE_WORKER", None)
        sys.modules["folder_paths"] = _FolderPaths(self.root)
        sys.modules["nodes"] = _Nodes()
        web = _Web("aiohttp.web")
        aiohttp = types.ModuleType("aiohttp")
        aiohttp.web = web
        sys.modules["aiohttp"] = aiohttp
        sys.modules["aiohttp.web"] = web
        self.routes = _Routes()
        server = types.ModuleType("server")
        server.PromptServer = types.SimpleNamespace(instance=types.SimpleNamespace(routes=self.routes))
        sys.modules["server"] = server
        self.pkg = self.root / "cft_lora_picker"
        shutil.copytree(LORA, self.pkg, ignore=shutil.ignore_patterns("__pycache__", "data"))
        sys.path.insert(0, str(self.root))
        self.addCleanup(sys.path.remove, str(self.root))
        for name in [k for k in list(sys.modules) if k.startswith("cft_")]:
            sys.modules.pop(name, None)
        self.pkg_mod = importlib.import_module("cft_lora_picker")
        self.testrun = self.pkg_mod.testrun
        self.patch = patch.object(self.testrun.Manager, "capabilities", return_value=FAKE_CAPS)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.testrun.manager().stop_worker()
        self.addCleanup(self._close_manager)

    def _close_manager(self):
        mgr = self.testrun.manager()
        mgr.stop_worker()
        local = getattr(mgr, "_local", None)
        if local is not None:
            local.close()
            mgr._local = None

    def _restore(self):
        for name, mod in self._saved.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod

    def call(self, method, path, body=None, query=None, headers=None, match_info=None):
        handler = self.routes.registered.get((method, path))
        self.assertIsNotNone(handler, "路由未注册：%s %s" % (method, path))
        return asyncio.run(handler(_Req(body, query, method, headers, match_info)))

    def _add_lora(self, name="a.safetensors"):
        path = self.root / "loras" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"LORA")
        sys.modules["folder_paths"].files["loras"][name] = str(path)
        return name

    def test_state_and_templates(self):
        state = self.call("GET", "/cft/testrun/state")
        self.assertTrue(state["data"]["ok"])
        self.assertEqual(state["data"]["mode"], "local")
        self.assertTrue(state["data"]["node"]["id"])
        tpl = self.call("GET", "/cft/testrun/templates")
        items = {t["id"]: t for t in tpl["data"]["templates"]}
        self.assertTrue(items["moss"]["auto_model"])
        self.assertEqual(items["moss"]["models"], FAKE_CAPS["available"]["unet"])
        self.assertFalse(items["h3"]["supported"])

    def test_runs_create_list_get_action_mark(self):
        name = self._add_lora()
        created = self.call("POST", "/cft/testrun/runs", {
            "loras": [name], "template_id": "moss",
            "prompts": {"real": "R", "cartoon": "C"}, "seed": 42})
        self.assertTrue(created["data"]["ok"], created["data"])
        detail = created["data"]["run"]
        run_id = detail["run"]["id"]
        self.assertEqual(len(detail["jobs"]), 4)
        listed = self.call("GET", "/cft/testrun/runs")
        self.assertEqual(listed["data"]["runs"][0]["id"], run_id)
        got = self.call("GET", "/cft/testrun/run", query={"id": run_id})
        self.assertEqual(got["data"]["run"]["run"]["id"], run_id)
        self.assertEqual(self.call("GET", "/cft/testrun/run", query={"id": "nope"})["status"], 404)
        paused = self.call("POST", "/cft/testrun/run/action", {"id": run_id, "action": "pause"})
        self.assertEqual(paused["data"]["run"]["run"]["status"], "paused")
        bad = self.call("POST", "/cft/testrun/run/action", {"id": run_id, "action": "nope"})
        self.assertEqual(bad["status"], 400)
        key = detail["jobs"][0]["lora_key"]
        marked = self.call("POST", "/cft/testrun/mark", {"run": run_id, "lora_key": key,
                                                         "mark": "keep"})
        self.assertEqual(marked["data"]["mark"]["mark"], "keep")
        bad_mark = self.call("POST", "/cft/testrun/mark", {"run": run_id, "lora_key": key,
                                                           "mark": "nope"})
        self.assertEqual(bad_mark["status"], 400)
        got = self.call("GET", "/cft/testrun/run", query={"id": run_id})
        self.assertEqual(got["data"]["run"]["marks_map"][key]["mark"], "keep")
        invalid = self.call("POST", "/cft/testrun/runs", {"loras": []})
        self.assertEqual(invalid["status"], 400)

    def test_profiles_routes(self):
        name = self._add_lora()
        key = self.testrun.lora_key(name)
        profs = self.call("POST", "/cft/testrun/profiles", {"loras": [name]})
        self.assertTrue(profs["data"]["ok"])
        self.assertIn(key, profs["data"]["profiles"])
        saved = self.call("POST", "/cft/testrun/profile", {
            "lora_name": name, "profile": {"trigger": "trig", "strength": 0.7}})
        self.assertTrue(saved["data"]["ok"])
        self.assertEqual(saved["data"]["profile"]["trigger"], "trig")
        self.assertEqual(saved["data"]["profile"]["strength"], 0.7)
        again = self.call("POST", "/cft/testrun/profiles", {"loras": [name]})
        self.assertEqual(again["data"]["profiles"][key]["trigger"], "trig")
        reset = self.call("POST", "/cft/testrun/profile", {"lora_name": name, "reset": True})
        self.assertIsNone(reset["data"]["profile"]["overrides"]["trigger"])
        bad = self.call("POST", "/cft/testrun/profile", {"lora_name": ""})
        self.assertEqual(bad["status"], 400)

    def test_image_thumb_export_gallery(self):
        name = self._add_lora()
        detail = self.call("POST", "/cft/testrun/runs", {
            "loras": [name], "template_id": "moss",
            "prompts": {"real": "R", "cartoon": "C"}})["data"]["run"]
        run_id = detail["run"]["id"]
        store = self.testrun.manager().local_store()
        job = store.claim_jobs("n1", 1, ["moss"], FAKE_CAPS["models"])[0]
        target = self.root / "output" / "cft_test" / run_id / job["filename"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(TINY_PNG)
        store.complete_job(job["id"], "n1", {"filename": job["filename"], "image_sha256": "x",
                                             "width": 1, "height": 1, "duration_ms": 1,
                                             "prompt_id": "p1"})
        img = self.call("GET", "/cft/testrun/image", query={"run": run_id, "file": job["filename"]})
        self.assertEqual(img["body"], TINY_PNG)
        self.assertEqual(img["content_type"], "image/png")
        missing = self.call("GET", "/cft/testrun/image", query={"run": run_id, "file": "no.png"})
        self.assertEqual(missing["status"], 404)
        thumb = self.call("GET", "/cft/testrun/thumb", query={"run": run_id, "file": job["filename"]})
        self.assertEqual(thumb["content_type"], "image/jpeg")
        self.assertTrue(thumb["body"])
        exported = self.call("GET", "/cft/testrun/export", query={"run": run_id})
        self.assertTrue(exported["data"]["ok"])
        self.assertTrue(os.path.isfile(exported["data"]["path"]))
        gallery = self.call("GET", "/cft/testrun/gallery", query={"run": run_id})
        self.assertEqual(gallery["content_type"], "text/html")
        self.assertIn(job["filename"], gallery["body"].decode("utf-8"))

    def test_lora_route_and_token(self):
        name = self._add_lora("folder/a.safetensors")
        p = base64.urlsafe_b64encode(name.encode()).decode().rstrip("=")
        got = self.call("GET", "/cft/testrun/lora", query={"p": p})
        self.assertEqual(got["body"], b"LORA")
        saved = self.call("POST", "/cft/testrun/settings",
                          {"settings": {"testrun_relay_token": "tok", "testrun_node_name": "桌面"}})
        self.assertEqual(saved["data"]["settings"]["testrun_node_name"], "桌面")
        denied = self.call("GET", "/cft/testrun/lora", query={"p": p})
        self.assertEqual(denied["status"], 403)
        ok = self.call("GET", "/cft/testrun/lora", query={"p": p}, headers={"X-CFT-Token": "tok"})
        self.assertEqual(ok["body"], b"LORA")

    def test_loras_hides_testrun_cache(self):
        self._add_lora("real.safetensors")
        cache = self.root / "loras" / "cfttest_abc123_x.safetensors"
        cache.write_bytes(b"LORA")
        sys.modules["folder_paths"].files["loras"]["cfttest_abc123_x.safetensors"] = str(cache)
        data = self.call("GET", "/cft/loras")
        names = [it["name"] for it in data["data"]["items"]]
        self.assertIn("real.safetensors", names)
        self.assertNotIn("cfttest_abc123_x.safetensors", names)

    def test_import_library_route(self):
        name = self._add_lora()
        detail = self.call("POST", "/cft/testrun/runs", {
            "loras": [name], "template_id": "moss",
            "prompts": {"real": "R", "cartoon": "C"}})["data"]["run"]
        run_id = detail["run"]["id"]
        bridge = importlib.import_module("cft_lora_picker.desktop_bridge")
        with patch.object(bridge, "import_testrun",
                          return_value=(True, {"ok": True, "msg": "已入库", "imported": 2})) as fn:
            res = self.call("POST", "/cft/testrun/import_library", {"run": run_id})
        self.assertEqual(res["status"], 200)
        self.assertTrue(res["data"]["ok"])
        self.assertEqual(res["data"]["imported"], 2)
        self.assertEqual(fn.call_args[0][0], run_id)
        with patch.object(bridge, "import_testrun", return_value=(False, "桌面端未运行")):
            bad = self.call("POST", "/cft/testrun/import_library", {"run": run_id})
        self.assertEqual(bad["status"], 502)
        self.assertFalse(bad["data"]["ok"])

    def test_relay_wildcard(self):
        hello = self.call("GET", "/cft/testrun/relay/{tail:.*}", query={},
                          match_info={"tail": "hello"})
        self.assertEqual(hello["status"], 200)
        self.assertTrue(json.loads(hello["body"])["ok"])
        reg = self.call("POST", "/cft/testrun/relay/{tail:.*}",
                        {"node_id": "n1", "name": "桌面", "families": ["moss"]},
                        match_info={"tail": "nodes/register"})
        self.assertEqual(reg["status"], 200)
        self.assertEqual(json.loads(reg["body"])["nodes"][0]["node_id"], "n1")
        nodes = self.call("GET", "/cft/testrun/nodes")
        self.assertEqual(nodes["data"]["nodes"][0]["node_id"], "n1")


if __name__ == "__main__":
    unittest.main()
