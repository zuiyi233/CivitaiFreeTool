# -*- coding: utf-8 -*-
"""workflow_runtime_check API：不启动 ComfyUI，不执行节点代码。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import webui


def status_fixture():
    return {
        "root": "D:/ComfyUI", "root_source": "setting", "url": "http://127.0.0.1:8188",
        "reachable": False, "mode": "manager-map",
        "manager_map": {"found": True, "path": "x", "packs": 2},
        "available": ["A1"],
        "custom_nodes": {"dir": "D:/ComfyUI/custom_nodes", "installed": 1, "disabled": 0,
                         "installed_names": ["pack-a"]},
        "models_root": "D:/ComfyUI/models", "models_root_exists": True,
        "models_root_writable": True, "type_dirs": ["checkpoints", "loras"],
        "type_dirs_missing": ["vae"], "warnings": ["offline"],
        "manager": {"class_map": {"B1": [{"title": "Pack B", "url": "https://github.com/a/b"}]}},
        "packs": {"installed": [], "disabled": []},
    }


class RuntimeApiTests(unittest.TestCase):
    def make_api(self, root=""):
        a = webui.Api.__new__(webui.Api)
        a.cfg = {"comfyui_root": "D:/ComfyUI", "comfyui_url": "http://127.0.0.1:8188",
                 "models_dirs": [root] if root else []}
        a.model_rows = []
        a.api = Mock()
        return a

    @patch("comfy_runtime.runtime_status", return_value=status_fixture())
    def test_check_summarizes_models_nodes_and_paths(self, _status):
        a = self.make_api()
        a.analyze_workflow = Mock(return_value=json.dumps({
            "ok": True, "file": "a.png", "source_path": "D:/out/a.png", "node_count": 3,
            "nodes": [{"type": "A1"}, {"type": "B1"}, {"type": "Reroute"}],
            "models": ["a.safetensors", "gone.safetensors"],
        }))
        out = json.loads(a.workflow_runtime_check("D:/out/a.png"))
        self.assertTrue(out["ok"])
        self.assertNotIn("manager", out["comfyui"])
        self.assertNotIn("packs", out["comfyui"])
        self.assertEqual(out["comfyui"]["available_count"], 1)
        self.assertEqual([x["class_type"] for x in out["nodes"]["missing"]], ["B1"])
        self.assertEqual(out["nodes"]["ignored"], ["Reroute"])
        self.assertEqual(out["models"]["total"], 2)
        self.assertEqual(out["models"]["candidate"], 2)
        self.assertTrue(out["paths"]["writable"])
        self.assertIn("vae", out["paths"]["type_dirs_missing"])
        self.assertEqual(out["environment"]["summary"]["missing_packs"], 1)
        self.assertEqual(out["environment"]["missing_packs"][0]["title"], "Pack B")
        self.assertIn("git clone", out["environment"]["missing_packs"][0]["install_hint"])

    @patch("comfy_runtime.runtime_status", return_value=status_fixture())
    def test_node_environment_api_with_and_without_workflow(self, _status):
        a = self.make_api()
        a.analyze_workflow = Mock(return_value=json.dumps({
            "ok": True, "file": "a.json", "source_path": "D:/out/a.json", "node_count": 2,
            "nodes": [{"type": "A1"}, {"type": "B1"}],
        }))
        out = json.loads(a.node_environment("D:/out/a.json"))
        self.assertTrue(out["ok"])
        self.assertEqual(out["workflow"]["file"], "a.json")
        self.assertEqual(out["summary"]["missing_packs"], 1)
        self.assertEqual(out["missing"][0]["class_type"], "B1")
        self.assertNotIn("manager", out["comfyui"])
        self.assertNotIn("packs", out["comfyui"])

        a.analyze_workflow = Mock(return_value=json.dumps({"ok": False, "msg": "文件不存在"}))
        bad = json.loads(a.node_environment("missing.json"))
        self.assertFalse(bad["ok"])
        self.assertIn("文件不存在", bad["msg"])

    @patch("comfy_runtime.runtime_status", return_value=status_fixture())
    def test_bad_workflow_returns_analysis_error(self, _status):
        a = self.make_api()
        a.analyze_workflow = Mock(return_value=json.dumps({"ok": False, "msg": "文件不存在"}))
        out = json.loads(a.workflow_runtime_check("missing.json"))
        self.assertFalse(out["ok"])
        self.assertIn("文件不存在", out["msg"])

    @patch("comfy_runtime.runtime_status", return_value=status_fixture())
    def test_status_api_strips_internal_maps(self, _status):
        a = self.make_api()
        out = json.loads(a.comfy_runtime_status(refresh=True))
        self.assertTrue(out["ok"])
        self.assertEqual(out["available_count"], 1)
        self.assertNotIn("manager", out)
        self.assertNotIn("packs", out)


if __name__ == "__main__":
    unittest.main()
