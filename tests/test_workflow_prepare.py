# -*- coding: utf-8 -*-
"""一键准备计划：只读聚合、ready/blocker/action、刷新参数、零写入。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import webui


def status_fixture(reachable=False):
    return {
        "root": "D:/ComfyUI", "url": "http://127.0.0.1:8188", "reachable": reachable,
        "mode": "object_info" if reachable else "manager-map", "available": set(),
        "manager": {"class_map": {"B1": [{"title": "Pack B", "url": "https://github.com/a/b"}]}},
        "packs": {"installed": [], "disabled": []},
        "models_root": "D:/ComfyUI/models", "models_root_exists": True,
        "models_root_writable": True, "type_dirs": ["loras"],
        "type_dirs_missing": [], "warnings": [] if reachable else ["ComfyUI 未连接"],
    }


def env_fixture(missing=True):
    return {
        "coverage": {"mode": "manager-map", "root": "D:/ComfyUI", "log_found": False},
        "summary": {"installed": 0, "disabled": 0, "missing_packs": 1 if missing else 0,
                    "missing_classes": 1 if missing else 0, "conflicts": 0, "load_errors": 0},
        "packs": [],
        "missing_packs": ([{"title": "Pack B", "repo": "https://github.com/a/b",
                            "classes": ["B1"], "required_by": 1, "requirements": [],
                            "install_hint": "git clone https://github.com/a/b <ComfyUI>/custom_nodes/b"}]
                          if missing else []),
        "missing": [{"class_type": "B1", "count": 1, "packs": []}] if missing else [],
        "conflicts": [], "load_errors": [],
        "warnings": ["离线无法确认节点"] if missing else [],
    }


def make_api():
    a = webui.Api.__new__(webui.Api)
    a.cfg = {"models_dirs": []}
    a.model_rows = [{"path": "D:/models/local.safetensors",
                     "name": "local.safetensors", "info": {}}]
    return a


def analysis_fixture(path, models=None, nodes=None):
    return json.dumps({"ok": True, "file": os.path.basename(path),
                       "source_path": path, "node_count": len(nodes or []),
                       "nodes": nodes or [], "models": models or []})


class WorkflowPrepareTests(unittest.TestCase):
    def run_prepare(self, a, path, refresh=False, reachable=False, missing=True):
        with patch.object(webui.Api, "_comfy_runtime_status",
                          return_value=status_fixture(reachable)), \
                patch("comfy_runtime.node_environment",
                      return_value=env_fixture(missing)):
            return json.loads(a.workflow_prepare(path, refresh))

    def test_blockers_actions_and_recipe(self):
        a = make_api()
        a.analyze_workflow = Mock(return_value=analysis_fixture(
            "D:/out/a.json",
            models=[{"name": "D:/secret/exact.safetensors", "modelId": 1,
                     "modelVersionId": 42, "file_ids": [7]},
                    "candidate.safetensors", "local.safetensors"],
            nodes=[{"type": "B1"}, {"type": "CoreNode"}]))
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "a.json")
            with open(p, "w", encoding="utf-8") as f:
                f.write('{"nodes": []}')
            raw = self.run_prepare(a, p)
            self.assertTrue(raw["ok"], raw)
            self.assertFalse(raw["ready"])
            self.assertEqual(raw["workflow"]["file"], "a.json")
            self.assertEqual(raw["workflow"]["node_count"], 2)
            self.assertEqual(raw["models"]["local"], 1)
            self.assertEqual(raw["models"]["exact"], 1)
            self.assertEqual(raw["models"]["candidate"], 1)
            self.assertEqual([x["class_type"] for x in raw["nodes"]["missing"]], ["B1"])
            self.assertEqual(raw["environment"]["missing_packs"][0]["title"], "Pack B")
            self.assertTrue(raw["paths"]["ok"])
            self.assertEqual(raw["paths"]["warnings"], [])
            self.assertEqual(raw["recipe"]["schema_version"], 1)
            self.assertNotIn("D:/", json.dumps(raw["recipe"], ensure_ascii=False))
            codes = [b["code"] for b in raw["blockers"]]
            for code in ("exact_models", "missing_models", "missing_nodes", "comfyui_offline"):
                self.assertIn(code, codes)
            action_ids = [x["id"] for x in raw["actions"]]
            for action in ("download_exact", "open_deps", "open_nodes",
                           "export_bundle", "open_runtime"):
                self.assertIn(action, action_ids)
            self.assertNotIn("save_workflow", action_ids)
            self.assertEqual(len(action_ids), len(set(action_ids)))
            self.assertTrue(any("离线无法确认节点" in w for w in raw["warnings"]))
            self.assertNotIn("bundle", raw)
            self.assertNotIn("json", raw)

    def test_ready_plan_when_everything_is_present(self):
        a = make_api()
        a.model_rows = []
        a._model_index = Mock(return_value={})
        a.analyze_workflow = Mock(return_value=analysis_fixture("D:/out/a.json"))
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "a.json")
            with open(p, "w", encoding="utf-8") as f:
                f.write('{"nodes": []}')
            raw = self.run_prepare(a, p, reachable=True, missing=False)
            self.assertTrue(raw["ok"], raw)
            self.assertTrue(raw["ready"], raw)
            self.assertEqual(raw["blockers"], [])
            self.assertEqual(raw["models"]["total"], 0)
            actions = [x["id"] for x in raw["actions"]]
            self.assertIn("export_bundle", actions)
            self.assertIn("open_runtime", actions)
            self.assertNotIn("download_exact", actions)
            self.assertNotIn("open_deps", actions)
            self.assertNotIn("open_nodes", actions)
            self.assertEqual(raw["paths"]["warnings"], [])

    def test_refresh_is_forwarded_and_plan_is_read_only(self):
        a = make_api()
        a.analyze_workflow = Mock(return_value=analysis_fixture("D:/out/a.json"))
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "a.json")
            with open(p, "w", encoding="utf-8") as f:
                f.write('{"nodes": []}')
            with patch.object(webui.Api, "_comfy_runtime_status",
                              return_value=status_fixture(False)) as status_mock, \
                    patch("comfy_runtime.node_environment", return_value=env_fixture(False)):
                raw = json.loads(a.workflow_prepare(p, True))
            self.assertTrue(raw["ok"], raw)
            self.assertTrue(any(c.args and c.args[0] is True for c in status_mock.call_args_list))
            self.assertEqual(os.listdir(tmp), ["a.json"])

    def test_analysis_error_is_returned_without_actions(self):
        a = make_api()
        a.analyze_workflow = Mock(return_value=json.dumps({"ok": False, "msg": "坏工作流"}))
        raw = json.loads(a.workflow_prepare("D:/out/missing.json"))
        self.assertFalse(raw["ok"])
        self.assertEqual(raw["msg"], "坏工作流")


if __name__ == "__main__":
    unittest.main()
