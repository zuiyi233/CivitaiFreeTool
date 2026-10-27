# -*- coding: utf-8 -*-
"""ComfyUI 队列与设备状态：只读解析、分节容错、上限与不可达降级。"""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import comfy_status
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


def prompt():
    return {
        "1": {"class_type": "CheckpointLoaderSimple",
              "inputs": {"ckpt_name": "base.safetensors"}},
        "2": {"class_type": "LoraLoader", "inputs": {"lora_name": "style.safetensors"}},
        "3": {"class_type": "KSampler", "inputs": {"seed": 1}},
    }


class QueueTests(unittest.TestCase):
    def test_parse_queue_running_pending_models_and_invalid(self):
        payload = {
            "queue_running": [[1, "p1", prompt(), {}, ["9"]]],
            "queue_pending": [[2, "p2", {}, {}], [3, "", {}, {}], "bad"],
        }
        out = comfy_status.parse_queue(payload)
        self.assertTrue(out["ok"])
        self.assertEqual(out["counts"], {"running": 1, "pending": 3})
        self.assertEqual(out["invalid"], 2)
        self.assertEqual(len(out["running"]), 1)
        self.assertEqual(len(out["pending"]), 1)
        item = out["running"][0]
        self.assertEqual(item["id"], "p1")
        self.assertEqual(item["number"], 1)
        self.assertEqual(item["nodes"], 3)
        self.assertEqual(item["models"], ["base.safetensors", "style.safetensors"])
        self.assertEqual(item["outputs"], 1)
        self.assertTrue(any("无法解析" in warning for warning in out["warnings"]))

    def test_parse_queue_non_object_and_missing_sections(self):
        self.assertFalse(comfy_status.parse_queue(None)["ok"])
        out = comfy_status.parse_queue({"queue_running": "nope"})
        self.assertTrue(out["ok"])
        self.assertEqual(out["running"], [])
        self.assertEqual(out["counts"], {"running": 0, "pending": 0})

    def test_parse_queue_caps_each_section(self):
        raw = [[index, "p%d" % index, {}, {}] for index in range(55)]
        out = comfy_status.parse_queue({"queue_running": raw, "queue_pending": []})
        self.assertEqual(out["counts"]["running"], 55)
        self.assertEqual(len(out["running"]), comfy_status.MAX_QUEUE_EACH)
        self.assertTrue(out["truncated"]["running"])
        self.assertTrue(any("只显示前" in warning for warning in out["warnings"]))

    def test_models_are_capped(self):
        big = {}
        for index in range(30):
            big[str(index)] = {"inputs": {"ckpt_name": "m%d.safetensors" % index}}
        out = comfy_status.parse_queue({"queue_running": [[1, "p", big, {}]]})
        self.assertEqual(len(out["running"][0]["models"]), comfy_status.MAX_MODELS)


class StatsTests(unittest.TestCase):
    def test_parse_stats_whitelist_and_device_cap(self):
        devices = [{"name": "GPU %d" % i, "type": "cuda", "index": i,
                    "vram_total": 24 * 1024 ** 3, "vram_free": 8 * 1024 ** 3}
                   for i in range(9)]
        payload = {"system": {"comfyui_version": "0.3.40", "python_version": "3.12.0",
                              "ram_total": 64 * 1024 ** 3, "ram_free": 16 * 1024 ** 3,
                              "argv": ["--secret"]},
                   "devices": devices}
        out = comfy_status.parse_stats(payload)
        self.assertTrue(out["ok"])
        self.assertEqual(out["system"]["comfyui_version"], "0.3.40")
        self.assertNotIn("argv", out["system"])
        self.assertEqual(len(out["devices"]), comfy_status.MAX_DEVICES)
        self.assertTrue(out["truncated"])
        self.assertEqual(out["devices"][0]["vram_free"], 8 * 1024 ** 3)

    def test_parse_stats_nulls_and_warnings(self):
        out = comfy_status.parse_stats({"system": {}, "devices": [
            {"name": "CPU", "vram_total": "bad", "vram_free": True}, "bad"]})
        self.assertTrue(out["ok"])
        self.assertIsNone(out["devices"][0]["vram_total"])
        self.assertIsNone(out["devices"][0]["vram_free"])
        self.assertTrue(any("设备" in warning for warning in out["warnings"]))
        self.assertFalse(comfy_status.parse_stats([])["ok"])

    def test_get_json_rejects_oversize(self):
        with patch.object(comfy_status.urllib.request, "urlopen",
                          return_value=FakeResponse(b"{}")):
            with self.assertRaises(ValueError):
                comfy_status._get_json("http://127.0.0.1:8188", "/queue", 1, 1)


class FetchTests(unittest.TestCase):
    def test_invalid_url_never_requests(self):
        with patch.object(comfy_status.urllib.request, "urlopen") as opener:
            out = comfy_status.fetch("javascript:alert(1)")
        self.assertFalse(out["reachable"])
        self.assertIn("url", out["errors"])
        opener.assert_not_called()

    def test_partial_failure_keeps_other_section(self):
        def fake(base, path, cap, timeout):
            if path == "/queue":
                return {"queue_running": [[1, "p1", prompt(), {}]], "queue_pending": []}
            raise OSError("connection refused")
        with patch.object(comfy_status, "_get_json", side_effect=fake):
            out = comfy_status.fetch("127.0.0.1:8188")
        self.assertTrue(out["reachable"])
        self.assertEqual(out["queue"]["running"][0]["id"], "p1")
        self.assertFalse(out["stats"]["ok"])
        self.assertIn("connection refused", out["errors"]["stats"])

    def test_both_fail_is_unreachable(self):
        with patch.object(comfy_status, "_get_json", side_effect=OSError("timeout")):
            out = comfy_status.fetch("http://127.0.0.1:8188")
        self.assertFalse(out["ok"])
        self.assertFalse(out["reachable"])
        self.assertIn("queue", out["errors"])
        self.assertIn("stats", out["errors"])

    def test_invalid_payload_is_reported(self):
        def fake(base, path, cap, timeout):
            return ["not", "an", "object"]
        with patch.object(comfy_status, "_get_json", side_effect=fake):
            out = comfy_status.fetch("http://127.0.0.1:8188")
        self.assertFalse(out["reachable"])
        self.assertIn("queue", out["errors"])
        self.assertIn("stats", out["errors"])


class ApiTests(unittest.TestCase):
    def api(self):
        api = webui.Api.__new__(webui.Api)
        api.cfg = {"comfyui_url": "http://127.0.0.1:8188"}
        return api

    def test_api_unreachable_message(self):
        fake = {"ok": False, "reachable": False, "url": "http://127.0.0.1:8188",
                "queue": {}, "stats": {}, "errors": {"queue": "connection refused"},
                "warnings": []}
        with patch.object(comfy_status, "fetch", return_value=fake):
            out = self.api().comfy_status()
        self.assertFalse(out["reachable"])
        self.assertIn("connection refused", out["msg"])

    def test_api_passthrough(self):
        fake = {"ok": True, "reachable": True, "url": "http://127.0.0.1:8188",
                "queue": {"ok": True, "counts": {"running": 1, "pending": 0}},
                "stats": {"ok": True, "devices": []}, "errors": {}, "warnings": []}
        with patch.object(comfy_status, "fetch", return_value=fake):
            out = self.api().comfy_status()
        self.assertTrue(out["reachable"])
        self.assertEqual(out["msg"], "")
        self.assertEqual(out["queue"]["counts"]["running"], 1)
        json.dumps(out)                         # 结果必须可被桥程序列化


if __name__ == "__main__":
    unittest.main()
