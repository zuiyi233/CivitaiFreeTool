# -*- coding: utf-8 -*-
"""工作流库：解析缓存、就绪度口径、筛选分页与只读边界。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import comfy_runtime
import model_deps
import model_usage
import webui


def status_fixture(reachable=True):
    return {
        "root": "D:/ComfyUI", "url": "http://127.0.0.1:8188", "reachable": reachable,
        "mode": "object_info" if reachable else "manager-map",
        "available": set() if not reachable else {"KSampler"},
        "manager": {"class_map": {}}, "packs": {"installed": [], "disabled": []},
        "models_root": "D:/ComfyUI/models", "models_root_exists": True,
        "models_root_writable": True, "type_dirs": ["loras"], "type_dirs_missing": [],
        "warnings": [] if reachable else ["ComfyUI 未连接"],
    }


def make_api():
    a = webui.Api.__new__(webui.Api)
    a.cfg = {"models_dirs": [], "models_dir": ""}
    a.model_rows = [{"path": "D:/models/local.safetensors", "name": "local.safetensors",
                     "info": {}}]
    return a


def scan_fixture():
    return {
        "items": [
            {"path": "D:/wf/blocked.json", "title": "blocked.json", "source": "directory",
             "mtime": 4, "node_count": 2, "node_types": ["MissingNode", "KSampler"],
             "models": [{"name": "exact.safetensors", "modelVersionId": 42}], "error": ""},
            {"path": "D:/wf/ready.json", "title": "ready.json", "source": "history",
             "mtime": 3, "node_count": 1, "node_types": ["KSampler"],
             "models": ["local.safetensors"], "error": ""},
            {"path": "D:/wf/unknown.json", "title": "unknown.json", "source": "directory",
             "mtime": 2, "node_count": 1, "node_types": ["UnknownNode"],
             "models": [], "error": ""},
            {"path": "D:/wf/broken.json", "title": "broken.json", "source": "directory",
             "mtime": 1, "node_count": 0, "node_types": [],
             "models": [], "error": "JSON 解析失败"},
        ],
        "files": 4, "dirs": ["D:/ComfyUI/user/default/workflows"],
        "truncated": False, "warnings": ["扫描提示"], "errors": [
            {"path": "D:/wf/broken.json", "error": "JSON 解析失败"}],
        "history_count": 1, "scanned_at": 123, "cache": {},
    }


class WorkflowLibraryBackendTests(unittest.TestCase):
    def test_parse_collects_node_types_and_old_cache_is_refreshed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"nodes": [{"id": 1, "type": "KSampler"},
                                     {"id": 2, "type": "KSampler"},
                                     {"id": 3, "type": "LoraLoader"}]}, f)
            parsed = model_usage.parse_workflow_file(path)
            self.assertTrue(parsed["ok"], parsed)
            self.assertEqual(parsed["node_types"], ["KSampler", "LoraLoader"])
            stat = os.stat(path)
            key = "%s:%s" % (stat.st_mtime_ns, stat.st_size)
            cache = {path: {"key": key, "parsed": {"ok": True, "models": [],
                                                    "node_count": 1}}}
            scan = model_usage.scan_workflows({}, [path], cache)
            self.assertEqual(scan["items"][0]["node_types"], ["KSampler", "LoraLoader"])
            self.assertEqual(scan["items"][0]["node_count"], 3)

    def test_library_readiness_filters_and_pagination(self):
        a = make_api()
        index = model_deps.build_index(a.model_rows)
        node_check = {
            "mode": "object_info", "required": 2, "available": 1,
            "missing": [{"class_type": "MissingNode", "count": 1, "packs": []}],
            "unknown": [{"class_type": "UnknownNode", "count": 1, "reason": "无法证明"}],
            "unknown_total": 1, "ignored": [],
        }
        with patch.object(a, "_workflow_usage_scan", return_value=scan_fixture()) as scan_mock, \
                patch.object(a, "_comfy_runtime_status", return_value=status_fixture(True)), \
                patch.object(a, "_model_index", return_value=index), \
                patch.object(comfy_runtime, "check_workflow", return_value=node_check):
            raw = json.loads(a.workflow_library(refresh=True))
            self.assertTrue(raw["ok"], raw)
            self.assertEqual(raw["summary"]["files"], 4)
            self.assertEqual(raw["summary"]["blocked"], 1)
            self.assertEqual(raw["summary"]["ready"], 1)
            self.assertEqual(raw["summary"]["unknown"], 1)
            self.assertEqual(raw["summary"]["error"], 1)
            self.assertEqual(raw["summary"]["dirs"], ["D:/ComfyUI/user/default/workflows"])
            self.assertEqual(raw["comfyui"]["reachable"], True)
            self.assertEqual(raw["items"][0]["status"], "blocked")
            self.assertIn("exact_models", [b["code"] for b in raw["items"][0]["blockers"]])
            self.assertEqual(raw["items"][0]["models"]["exact"], 1)
            self.assertEqual(raw["items"][0]["nodes"]["missing"][0]["class_type"], "MissingNode")
            self.assertNotIn("_search", raw["items"][0])

            blocked = json.loads(a.workflow_library(status="blocked"))
            self.assertEqual(blocked["total"], 1)
            self.assertEqual(blocked["items"][0]["title"], "blocked.json")

            history = json.loads(a.workflow_library(source="history"))
            self.assertEqual(history["total"], 1)
            self.assertEqual(history["items"][0]["title"], "ready.json")

            query = json.loads(a.workflow_library(query="local"))
            self.assertEqual(query["total"], 1)
            self.assertEqual(query["items"][0]["title"], "ready.json")

            page = json.loads(a.workflow_library(limit=2, offset=1))
            self.assertEqual(page["total"], 4)
            self.assertEqual(len(page["items"]), 2)
            self.assertEqual(scan_mock.call_count, 1)  # 第二次命中 5 分钟缓存
            self.assertEqual(raw["summary"]["warnings"], ["扫描提示"])

    def test_offline_never_marks_ready(self):
        a = make_api()
        with patch.object(a, "_workflow_usage_scan", return_value=scan_fixture()), \
                patch.object(a, "_comfy_runtime_status", return_value=status_fixture(False)), \
                patch.object(a, "_model_index", return_value=model_deps.build_index([])), \
                patch.object(comfy_runtime, "check_workflow", return_value={
                    "mode": "manager-map", "required": 1, "available": 0,
                    "missing": [], "unknown": [{"class_type": "KSampler", "count": 1,
                                                "reason": "离线无法证明"}],
                    "unknown_total": 1, "ignored": []}):
            raw = json.loads(a.workflow_library(refresh=True))
        ready = [item for item in raw["items"] if item["status"] == "ready"]
        self.assertEqual(ready, [])
        blocked = [item for item in raw["items"] if item["status"] == "blocked"]
        self.assertTrue(blocked)
        self.assertTrue(any(b["code"] == "comfyui_offline" for b in blocked[0]["blockers"]))

    def test_error_row_and_invalid_params_do_not_break(self):
        a = make_api()
        with patch.object(a, "_workflow_usage_scan", return_value=scan_fixture()), \
                patch.object(a, "_comfy_runtime_status", return_value=status_fixture(True)), \
                patch.object(a, "_model_index", return_value=model_deps.build_index([])), \
                patch.object(comfy_runtime, "check_workflow", return_value={
                    "mode": "object_info", "required": 0, "available": 0,
                    "missing": [], "unknown": [], "unknown_total": 0, "ignored": []}):
            raw = json.loads(a.workflow_library(limit="bad", offset="bad",
                                                query="x" * 200))
            page = json.loads(a.workflow_library(limit=9999))
        self.assertTrue(raw["ok"], raw)
        self.assertLessEqual(len(raw["items"]), 200)
        self.assertEqual(page["total"], 4)
        self.assertLessEqual(len(page["items"]), 500)
        self.assertEqual(raw["query"] if "query" in raw else "", "")


if __name__ == "__main__":
    unittest.main()
