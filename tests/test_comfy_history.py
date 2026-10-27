# -*- coding: utf-8 -*-
"""ComfyUI 运行历史：只读 /history 解析、输出越界拒绝、资源库映射与不可达降级。"""
import contextlib
import json
import os
import sqlite3
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import comfy_history
import config
import media_library
import webui


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, limit=-1):
        return self.data if limit is None or limit < 0 else self.data[:limit]


def payload():
    prompt = {
        "1": {"class_type": "CheckpointLoaderSimple",
              "inputs": {"ckpt_name": "model.safetensors"}},
        "2": {"class_type": "LoraLoader",
              "inputs": {"lora_name": "style.safetensors"}},
        "3": {"class_type": "SaveImage", "inputs": {"images": ["x"]}},
    }
    return {
        "p1": {
            "prompt": [0, "p1", prompt, {}, ["3"]],
            "outputs": {"3": {"images": [
                {"filename": "a.png", "subfolder": "", "type": "output"},
                {"filename": "temp.png", "subfolder": "", "type": "temp"},
                {"filename": "nested.png", "subfolder": "sub", "type": "output"},
            ]}},
            "status": {"status_str": "success", "completed": True, "messages": [
                ["execution_start", {"timestamp": 1000000}],
                ["execution_success", {"timestamp": 1002500}],
            ]},
        },
        "p2": {
            "prompt": [0, "p2", prompt, {}, ["3"]],
            "outputs": {"3": {"images": [
                {"filename": "missing.png", "subfolder": "", "type": "output"},
                {"filename": "escape.png", "subfolder": "../outside", "type": "output"},
            ]}},
            "status": {"status_str": "error", "completed": False, "messages": [
                ["execution_start", {"timestamp": 2000000}],
                ["execution_error", {"timestamp": 1999000,
                                     "exception_message": "CUDA out of memory"}],
            ]},
        },
        "p3": {
            "prompt": [0, "p3", prompt, {}, ["3"]],
            "outputs": {},
            "status": {"status_str": "interrupted", "completed": False, "messages": [
                ["execution_start", {"timestamp": 3000000}],
                ["execution_interrupted", {"timestamp": 3000500}],
            ]},
        },
    }


class ParseTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.output = Path(self._tmp.name) / "output"
        (self.output / "sub").mkdir(parents=True)
        (self.output / "a.png").write_bytes(b"a")
        (self.output / "sub" / "nested.png").write_bytes(b"n")

    def tearDown(self):
        self._tmp.cleanup()

    def test_parse_status_duration_models_outputs_and_match(self):
        media_rows = [{"id": 7, "path": str(self.output / "a.png")}]
        result = comfy_history.parse(payload(), str(self.output), media_rows, max_items=10)
        self.assertTrue(result["ok"])
        runs = {run["id"]: run for run in result["runs"]}
        self.assertEqual([run["id"] for run in result["runs"]], ["p3", "p2", "p1"])
        self.assertEqual(runs["p1"]["status"], "success")
        self.assertEqual(runs["p1"]["started_at"], 1000)
        self.assertEqual(runs["p1"]["duration_ms"], 2500)
        self.assertEqual(runs["p1"]["models"], ["model.safetensors", "style.safetensors"])
        self.assertEqual(runs["p1"]["output_count"], 2)
        self.assertEqual(runs["p1"]["outputs"][0]["media_id"], 7)
        self.assertTrue(runs["p1"]["outputs"][0]["exists"])
        self.assertTrue(runs["p1"]["outputs"][1]["exists"])
        self.assertEqual(runs["p2"]["status"], "error")
        self.assertEqual(runs["p2"]["duration_ms"], 0)
        self.assertIn("CUDA", runs["p2"]["error"])
        self.assertEqual(runs["p2"]["missing_outputs"], 1)
        paths = [item["path"] for item in runs["p2"]["outputs"]]
        self.assertTrue(any(p.endswith("missing.png") for p in paths))
        self.assertFalse(any("outside" in p for p in paths))
        self.assertEqual(runs["p3"]["status"], "interrupted")
        self.assertEqual(result["totals"]["runs"], 3)
        self.assertEqual(result["totals"]["success"], 1)
        self.assertEqual(result["totals"]["error"], 1)
        self.assertEqual(result["totals"]["interrupted"], 1)
        self.assertEqual(result["totals"]["missing_outputs"], 1)
        self.assertEqual(result["totals"]["unmatched_outputs"], 3)

    def test_limit_and_output_dir_missing(self):
        result = comfy_history.parse(payload(), "", [], max_items=2)
        self.assertEqual(len(result["runs"]), 2)
        self.assertTrue(result["truncated"]["runs"])
        self.assertTrue(any("output 目录" in w for w in result["warnings"]))
        self.assertEqual(result["runs"][0]["outputs"], [])

    def test_safe_output_path_rejects_traversal(self):
        base = str(self.output)
        self.assertTrue(comfy_history.safe_output_path(base, "sub", "nested.png"))
        for sub, name in (("../x", "a.png"), ("/abs", "a.png"), ("C:\\out", "a.png"),
                          ("", "../a.png"), ("", "a/b.png"), ("", "C:\\a.png"),
                          ("a/../../b", "a.png")):
            self.assertEqual(comfy_history.safe_output_path(base, sub, name), "", (sub, name))

    def test_non_dict_payload(self):
        result = comfy_history.parse([], "", [])
        self.assertFalse(result["ok"])


class FetchTests(unittest.TestCase):
    def test_fetch_builds_url_and_parses_json(self):
        fake = FakeResponse(json.dumps({"x": 1}).encode())
        with patch("urllib.request.urlopen", return_value=fake) as mocked:
            result = comfy_history.fetch("127.0.0.1:8188/", 5)
        self.assertTrue(result["ok"])
        self.assertEqual(result["url"], "http://127.0.0.1:8188")
        request = mocked.call_args[0][0]
        self.assertEqual(request.full_url, "http://127.0.0.1:8188/history?max_items=5")

    def test_fetch_rejects_invalid_urls_without_calling(self):
        for url in ("", "ftp://x", "http://user:pass@host", "javascript:alert(1)"):
            with patch("urllib.request.urlopen") as mocked:
                result = comfy_history.fetch(url)
            self.assertFalse(result["ok"])
            mocked.assert_not_called()

    def test_fetch_oversize_and_bad_json(self):
        fake = FakeResponse(b"x" * (comfy_history.MAX_RESPONSE_BYTES + 1))
        with patch("urllib.request.urlopen", return_value=fake):
            self.assertFalse(comfy_history.fetch("http://127.0.0.1:8188")["ok"])
        fake = FakeResponse(b"{bad")
        with patch("urllib.request.urlopen", return_value=fake):
            self.assertFalse(comfy_history.fetch("http://127.0.0.1:8188")["ok"])

    def test_fetch_connection_error(self):
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            result = comfy_history.fetch("http://127.0.0.1:8188")
        self.assertFalse(result["ok"])
        self.assertIn("refused", result["error"])


class ApiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.app_dir = self.base / "app"
        self.app_dir.mkdir()
        self.root = self.base / "ComfyUI"
        self.output = self.root / "output"
        self.output.mkdir(parents=True)
        (self.output / "a.png").write_bytes(b"a")
        (self.root / "custom_nodes").mkdir()
        self.patch = patch.object(config, "APP_DIR", str(self.app_dir))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self._tmp.cleanup)
        self.lib = media_library.MediaLibrary()
        self.lib.stats()
        self.add_row()

    def add_row(self):
        path = self.output / "a.png"
        item = {
            "path": str(path), "root_id": "r1", "relpath": "a.png", "dir_path": "",
            "filename": "a.png", "ext": ".png", "kind": "image",
            "size": path.stat().st_size, "mtime": 100.0, "meta_mtime": 100.0,
            "added_at": 100.0, "missing_since": None,
            "checkpoint": "", "loras_json": "[]", "models_json": "[]",
            "width": None, "height": None, "duration": None, "seed": None, "steps": None,
            "cfg": None, "sampler": "", "scheduler": "", "fps": None, "prompt": "",
            "negative": "", "search_text": "", "has_meta": 0, "meta_source": "",
            "starred": 0, "has_poster": 0, "extra_json": "{}",
        }
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            conn.execute(media_library._INSERT_ITEM_SQL, item)
            conn.commit()

    def api(self):
        api = webui.Api.__new__(webui.Api)
        api.cfg = {"comfyui_root": str(self.root),
                   "comfyui_url": "http://127.0.0.1:8188"}
        patcher = patch.object(webui.Api, "_media_lib", return_value=self.lib)
        patcher.start()
        self.addCleanup(patcher.stop)
        return api

    def test_api_maps_outputs_to_media(self):
        fake = {"ok": True, "url": "http://127.0.0.1:8188",
                "data": payload(), "error": ""}
        with patch.object(comfy_history, "fetch", return_value=fake):
            result = self.api().comfy_history(5)
        self.assertTrue(result["ok"])
        self.assertTrue(result["reachable"])
        self.assertEqual(result["output_dir"], str(self.output.resolve()))
        run = next(item for item in result["runs"] if item["id"] == "p1")
        self.assertEqual(run["outputs"][0]["media_id"], 1)
        self.assertTrue((self.output / "a.png").is_file())

    def test_api_unreachable(self):
        fake = {"ok": False, "url": "http://127.0.0.1:8188", "data": None,
                "error": "connection refused"}
        with patch.object(comfy_history, "fetch", return_value=fake):
            result = self.api().comfy_history(5)
        self.assertFalse(result["ok"])
        self.assertFalse(result["reachable"])
        self.assertIn("connection refused", result["msg"])
        self.assertEqual(result["runs"], [])


if __name__ == "__main__":
    unittest.main()
