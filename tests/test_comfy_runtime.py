# -*- coding: utf-8 -*-
"""ComfyUI 运行体检单测：临时目录 + 假 object_info，不执行任何节点代码。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import comfy_runtime


def make_root(base):
    root = os.path.join(base, "ComfyUI")
    os.makedirs(os.path.join(root, "models", "checkpoints"), exist_ok=True)
    os.makedirs(os.path.join(root, "models", "loras"), exist_ok=True)
    os.makedirs(os.path.join(root, "user", "default", "workflows"), exist_ok=True)
    os.makedirs(os.path.join(root, "custom_nodes", "ComfyUI-Manager"), exist_ok=True)
    manager = {
        "https://github.com/acme/pack-a": [["A1", "A2"], {"title_aux": "Pack A"}],
        "https://github.com/acme/pack-b": [["B1"], {"title_aux": "Pack B"}],
        "https://github.com/acme/pack-c": [["A1", "C1"], {"title_aux": "Pack C"}],
    }
    with open(os.path.join(root, "custom_nodes", "ComfyUI-Manager",
                           "extension-node-map.json"), "w", encoding="utf-8") as f:
        json.dump(manager, f)
    pack = os.path.join(root, "custom_nodes", "pack-a")
    os.makedirs(os.path.join(pack, ".git", "refs", "heads"), exist_ok=True)
    with open(os.path.join(pack, ".git", "config"), "w", encoding="utf-8") as f:
        f.write('[remote "origin"]\n    url = https://github.com/acme/pack-a.git\n')
    with open(os.path.join(pack, ".git", "HEAD"), "w", encoding="utf-8") as f:
        f.write("ref: refs/heads/main\n")
    with open(os.path.join(pack, ".git", "refs", "heads", "main"), "w", encoding="utf-8") as f:
        f.write("abcdef1234567890abcdef1234567890abcdef12\n")
    with open(os.path.join(pack, "requirements.txt"), "w", encoding="utf-8") as f:
        f.write("# node deps\ntorch>=2.0\nnumpy\n")
    return root


class RuntimeTests(unittest.TestCase):
    def cfg(self, root):
        return {"comfyui_root": root, "comfyui_url": ""}

    def test_offline_inventory_maps_missing_pack_and_marks_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_root(d)
            manager = comfy_runtime.load_manager_map(root)
            self.assertTrue(manager["found"])
            packs = comfy_runtime.installed_packs(root, manager)
            names = [p["name"] for p in packs["installed"]]
            self.assertIn("pack-a", names)
            self.assertNotIn("pack-b", names)
            pack_a = next(p for p in packs["installed"] if p["name"] == "pack-a")
            self.assertEqual(pack_a["nodes"], ["A1", "A2"])
            with patch.object(comfy_runtime, "fetch_object_info",
                              return_value={"ok": False, "classes": set(), "url": "", "error": "offline"}):
                status = comfy_runtime.runtime_status(self.cfg(root))
            self.assertEqual(status["mode"], "manager-map")
            self.assertFalse(status["reachable"])
            check = comfy_runtime.check_workflow(
                [{"type": "A1"}, {"type": "A2"}, {"type": "B1"}, {"type": "CoreNode"}, {"type": "Reroute"}],
                status)
            self.assertEqual([x["class_type"] for x in check["missing"]], ["B1"])
            self.assertEqual(check["missing"][0]["packs"][0]["title"], "Pack B")
            self.assertIn("CoreNode", [x["class_type"] for x in check["unknown"]])
            self.assertEqual(check["ignored"], ["Reroute"])
            self.assertIn("loras", status["type_dirs"])

    def test_node_environment_reports_missing_disabled_conflicts_and_logs(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_root(d)
            disabled = os.path.join(root, "custom_nodes", "pack-b.disabled")
            os.makedirs(os.path.join(disabled, ".git"), exist_ok=True)
            with open(os.path.join(disabled, ".git", "config"), "w", encoding="utf-8") as f:
                f.write('[remote "origin"]\n    url = https://github.com/acme/pack-b.git\n')
            with open(os.path.join(disabled, "requirements.txt"), "w", encoding="utf-8") as f:
                f.write("insightface\n")
            with open(os.path.join(root, "comfyui.log"), "w", encoding="utf-8") as f:
                f.write("IMPORT FAILED: custom_nodes\\\\pack-a\nModuleNotFoundError: No module named 'torch'\n")
            with patch.object(comfy_runtime, "fetch_object_info",
                              return_value={"ok": False, "classes": set(), "url": "", "error": "offline"}):
                status = comfy_runtime.runtime_status(self.cfg(root))
            env = comfy_runtime.node_environment(
                self.cfg(root),
                [{"type": "A1"}, {"type": "B1"}, {"type": "C1"}, {"type": "Reroute"}],
                status=status)
            self.assertEqual(env["summary"]["installed"], 1)
            self.assertEqual(env["summary"]["disabled"], 1)
            self.assertEqual(env["summary"]["missing_packs"], 1)
            self.assertEqual(env["summary"]["missing_classes"], 1)
            self.assertEqual(env["summary"]["disabled_classes"], 1)
            self.assertEqual(env["summary"]["conflicts"], 1)
            self.assertEqual(env["summary"]["load_errors"], 1)
            self.assertEqual([x["class_type"] for x in env["missing"]], ["C1"])
            self.assertEqual([x["class_type"] for x in env["disabled_classes"]], ["B1"])
            self.assertEqual(env["conflicts"][0]["class_type"], "A1")
            self.assertEqual(env["missing_packs"][0]["title"], "Pack C")
            self.assertEqual(env["missing_packs"][0]["requirements_status"], "unknown")
            self.assertIn("git clone", env["missing_packs"][0]["install_hint"])
            pack_a = next(p for p in env["packs"] if p["name"] == "pack-a")
            self.assertEqual(pack_a["commit"], "abcdef123456")
            self.assertIn("torch>=2.0", pack_a["requirements"])
            self.assertEqual(pack_a["requirements_status"], "declared")
            self.assertEqual(env["load_errors"][0]["pack"], "pack-a")
            self.assertTrue(env["coverage"]["log_found"])
            self.assertTrue(env["coverage"]["log"].endswith("comfyui.log"))

    def test_object_info_is_authoritative_when_available(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_root(d)
            with patch.object(comfy_runtime, "fetch_object_info",
                              return_value={"ok": True, "classes": {"A1", "A2", "B1", "CoreNode"},
                                            "url": "http://127.0.0.1:8188", "error": ""}):
                status = comfy_runtime.runtime_status(self.cfg(root))
            self.assertEqual(status["mode"], "object_info")
            check = comfy_runtime.check_workflow(
                [{"type": "A1"}, {"type": "MissingNode"}, {"type": "Reroute"}], status)
            self.assertEqual([x["class_type"] for x in check["missing"]], ["MissingNode"])
            self.assertEqual(check["unknown"], [])

    def test_root_is_derived_from_models_root_and_workflow_dirs(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_root(d)
            cfg = {"comfyui_root": "", "comfyui_models_root": os.path.join(root, "models"),
                   "comfyui_url": ""}
            found = comfy_runtime.discover_root(cfg)
            self.assertEqual(os.path.normcase(found["root"]), os.path.normcase(root))
            dirs = comfy_runtime.workflow_dirs(cfg)
            self.assertTrue(any(p.endswith(os.path.join("default", "workflows")) for p in dirs))

    def test_object_info_rejects_non_json_and_large_body(self):
        class Resp:
            def __init__(self, body=b"{}"):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n=-1):
                return self.body

        with patch("urllib.request.urlopen", return_value=Resp(b'{"KSampler":{}}')):
            got = comfy_runtime.fetch_object_info("127.0.0.1:8188")
        self.assertTrue(got["ok"])
        self.assertIn("KSampler", got["classes"])
        with patch("urllib.request.urlopen", return_value=Resp(b"x" * (comfy_runtime.MAX_OBJECT_INFO_BYTES + 1))):
            got = comfy_runtime.fetch_object_info("http://127.0.0.1:8188")
        self.assertFalse(got["ok"])
        self.assertIn("过大", got["error"])


if __name__ == "__main__":
    unittest.main()
