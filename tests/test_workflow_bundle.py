# -*- coding: utf-8 -*-
"""工作流迁移包：往返、去路径、超限、确认前零动作。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import recipe
import webui
import workflow_bundle


def status_fixture():
    return {
        "root": "D:/ComfyUI", "url": "http://127.0.0.1:8188", "reachable": False,
        "mode": "manager-map", "available": set(),
        "manager": {"class_map": {"B1": [{"title": "Pack B", "url": "https://github.com/a/b"}]}},
        "packs": {"installed": [], "disabled": []},
        "models_root": "D:/ComfyUI/models", "models_root_exists": True,
        "models_root_writable": True, "type_dirs": ["loras"],
        "type_dirs_missing": ["vae"], "warnings": ["ComfyUI 未连接"],
    }


def env_fixture():
    return {
        "coverage": {"mode": "manager-map", "root": "D:/ComfyUI", "log_found": False},
        "summary": {"installed": 0, "disabled": 0, "missing_packs": 1,
                    "missing_classes": 1, "conflicts": 0, "load_errors": 0},
        "packs": [{"name": "pack-a", "title": "Pack A", "path": "D:/ComfyUI/custom_nodes/pack-a",
                   "requirements": ["torch"]}],
        "missing_packs": [{"title": "Pack B", "repo": "https://github.com/a/b",
                           "classes": ["B1"], "required_by": 1, "requirements": [],
                           "install_hint": "git clone https://github.com/a/b <ComfyUI>/custom_nodes/b"}],
        "missing": [{"class_type": "B1", "count": 1, "packs": []}],
        "conflicts": [], "load_errors": [], "warnings": ["离线无法确认节点"],
    }


def make_bundle_text(workflow_file=None):
    rec, _ = recipe.build_recipe([
        {"name": "D:/secret/exact.safetensors", "modelId": 1, "modelVersionId": 42, "file_ids": [7]},
        {"name": "candidate.safetensors"},
        {"name": "local.safetensors"},
    ], title="迁移测试", source={"file": "D:/out/a.json"},
        nodes=[{"class_type": "B1"}, {"class_type": "CoreNode"}])
    plan = workflow_bundle.node_plan_from_environment({
        "missing_packs": env_fixture()["missing_packs"],
        "packs": env_fixture()["packs"],
    })
    bundle, _ = workflow_bundle.build_bundle(
        {"file": "D:/out/a.json", "node_count": 2}, rec, plan,
        workflow_file=workflow_file or {"name": "a.json", "text": '{"nodes": []}'})
    return workflow_bundle.to_json(bundle)


class BundleUnitTests(unittest.TestCase):
    def test_roundtrip_strips_paths_and_keeps_workflow(self):
        text = make_bundle_text()
        parsed = workflow_bundle.parse_bundle(text)
        self.assertTrue(parsed["ok"], parsed)
        bundle = parsed["bundle"]
        self.assertEqual(bundle["source"]["file"], "a.json")
        self.assertEqual(bundle["workflow_file"]["name"], "a.json")
        self.assertEqual(bundle["recipe"]["models"][0]["file_ids"], ["7"])
        raw = workflow_bundle.to_json(bundle)
        self.assertNotIn("D:/", raw)
        self.assertNotIn("secret", raw)
        self.assertNotIn("D:/ComfyUI/custom_nodes", raw)
        self.assertTrue(workflow_bundle.filename_for(bundle).endswith(".cftbundle"))

    def test_json_and_png_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            j = os.path.join(tmp, "wf.json")
            with open(j, "w", encoding="utf-8") as f:
                f.write('{"nodes": []}')
            payload, warning = workflow_bundle.read_workflow_file(j)
            self.assertEqual(payload["text"], '{"nodes": []}')
            self.assertEqual(warning, "")
            p = os.path.join(tmp, "wf.png")
            with open(p, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\nhello")
            payload, warning = workflow_bundle.read_workflow_file(p)
            self.assertEqual(payload["encoding"], "base64")
            bundle, _ = workflow_bundle.build_bundle(
                {"file": "wf.png"}, {}, {"missing": [], "packs": []}, workflow_file=payload)
            self.assertEqual(workflow_bundle.workflow_bytes(bundle), b"\x89PNG\r\n\x1a\nhello")

    def test_oversize_and_bad_workflow_are_warned_not_fatal(self):
        with patch.object(workflow_bundle, "MAX_WORKFLOW_BYTES", 8):
            warnings = []
            item = workflow_bundle._workflow_file(
                {"name": "a.json", "text": '{"nodes": []}'}, warnings)
            self.assertIsNone(item)
            self.assertTrue(any("16MB" in w for w in warnings))
            warnings = []
            item = workflow_bundle._workflow_file(
                {"name": "a.png", "data": "not-base64!"}, warnings)
            self.assertIsNone(item)
            self.assertTrue(any("base64" in w for w in warnings))
        bundle = workflow_bundle.parse_bundle(make_bundle_text(
            {"name": "a.json", "text": "not json"}))
        self.assertTrue(bundle["ok"])
        self.assertTrue(any("无法解析" in w for w in bundle["warnings"]))

    def test_invalid_packages_rejected(self):
        self.assertFalse(workflow_bundle.parse_bundle("")["ok"])
        self.assertFalse(workflow_bundle.parse_bundle("no json")["ok"])
        self.assertFalse(workflow_bundle.parse_bundle(
            '{"schema_version": 9, "kind": "cft-workflow-bundle"}')["ok"])
        self.assertFalse(workflow_bundle.parse_bundle(
            '{"schema_version": 1, "kind": "other"}')["ok"])
        self.assertFalse(workflow_bundle.parse_bundle(
            '{"schema_version": 1, "kind": "cft-workflow-bundle"}')["ok"])


class BundleApiTests(unittest.TestCase):
    def make_api(self):
        a = webui.Api.__new__(webui.Api)
        a.cfg = {"models_dirs": []}
        a.model_rows = [{"path": "D:/models/local.safetensors",
                         "name": "local.safetensors", "info": {}}]
        return a

    def test_export_reads_analysis_and_drops_local_pack_path(self):
        a = self.make_api()
        a.analyze_workflow = Mock(return_value=json.dumps({
            "ok": True, "file": "a.png", "source_path": "D:/out/a.png", "node_count": 3,
            "nodes": [{"type": "B1"}, {"type": "CoreNode"}],
            "models": ["D:/secret/exact.safetensors", "candidate.safetensors"],
        }))
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "a.json")
            with open(p, "w", encoding="utf-8") as f:
                f.write('{"nodes": []}')
            with patch.object(webui.Api, "_comfy_runtime_status", return_value=status_fixture()), \
                    patch("comfy_runtime.node_environment", return_value=env_fixture()):
                raw = json.loads(a.export_workflow_bundle(p))
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(raw["bundle"]["source"]["file"], "a.json")
        self.assertEqual(raw["bundle"]["workflow_file"]["name"], "a.json")
        self.assertEqual(raw["bundle"]["workflow"]["node_count"], 3)
        self.assertEqual(raw["filename"].endswith(".cftbundle"), True)
        text = raw["json"]
        self.assertNotIn("D:/", text)
        self.assertNotIn("secret", text)
        self.assertNotIn("D:/ComfyUI/custom_nodes", text)

    def test_inspect_matches_models_and_nodes_without_actions(self):
        a = self.make_api()
        with patch.object(webui.Api, "_comfy_runtime_status", return_value=status_fixture()), \
                patch("comfy_runtime.node_environment", return_value=env_fixture()):
            raw = json.loads(a.inspect_workflow_bundle(make_bundle_text()))
        self.assertTrue(raw["ok"], raw)
        plan = raw["plan"]
        self.assertEqual(plan["models"]["local"], 1)
        self.assertEqual(plan["models"]["exact"], 1)
        self.assertEqual(plan["models"]["candidate"], 1)
        self.assertEqual([x["class_type"] for x in plan["nodes"]["missing"]], ["B1"])
        self.assertEqual(plan["models"]["items"][0]["download"],
                         {"model_id": "1", "version_id": "42", "file_ids": ["7"],
                          "name": "exact.safetensors"})
        codes = [b["code"] for b in plan["blockers"]]
        self.assertIn("exact_models", codes)
        self.assertIn("missing_models", codes)
        self.assertIn("missing_nodes", codes)
        self.assertIn("comfyui_offline", codes)
        self.assertFalse(plan["ready"])

    def test_restore_requires_confirmation_and_does_not_touch_disk(self):
        a = self.make_api()
        a.download_model_dependencies = Mock()
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(webui.Api, "_comfy_runtime_status", return_value=status_fixture()), \
                    patch("comfy_runtime.node_environment", return_value=env_fixture()):
                raw = json.loads(a.restore_workflow_bundle(make_bundle_text(), tmp, False))
            self.assertTrue(raw["need_confirm"])
            self.assertEqual(os.listdir(tmp), [])
        a.download_model_dependencies.assert_not_called()

    def test_confirmed_restore_downloads_only_exact_and_never_overwrites(self):
        a = self.make_api()
        a.download_model_dependencies = Mock(return_value=json.dumps({
            "ok": True, "items": [{"ok": True, "task_id": "t1"}], "task_ids": ["t1"], "count": 1}))
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(webui.Api, "_comfy_runtime_status", return_value=status_fixture()), \
                    patch("comfy_runtime.node_environment", return_value=env_fixture()):
                raw = json.loads(a.restore_workflow_bundle(
                    make_bundle_text(), tmp, True, download_models=True, save_workflow=True))
                self.assertTrue(raw["ok"], raw)
                args = a.download_model_dependencies.call_args.args[0]
                self.assertEqual(len(args), 1)
                self.assertEqual(args[0]["version_id"], "42")
                self.assertEqual(args[0]["file_ids"], ["7"])
                target = os.path.join(tmp, "a.json")
                self.assertTrue(raw["workflow_file"]["saved"])
                with open(target, encoding="utf-8") as f:
                    self.assertEqual(f.read(), '{"nodes": []}')
                again = json.loads(a.restore_workflow_bundle(
                    make_bundle_text(), tmp, True, download_models=False, save_workflow=True))
                self.assertTrue(again["workflow_file"]["skipped"])
                with open(target, encoding="utf-8") as f:
                    self.assertEqual(f.read(), '{"nodes": []}')

    def test_restore_missing_dest_and_bad_confirm(self):
        a = self.make_api()
        a.download_model_dependencies = Mock()
        with patch.object(webui.Api, "_comfy_runtime_status", return_value=status_fixture()), \
                patch("comfy_runtime.node_environment", return_value=env_fixture()):
            raw = json.loads(a.restore_workflow_bundle(
                make_bundle_text(), "", True, download_models=False, save_workflow=True))
            self.assertTrue(raw["workflow_file"]["skipped"])
            plain = json.loads(a.restore_workflow_bundle(
                make_bundle_text(), "", "no", download_models=True, save_workflow=True))
        self.assertTrue(plain["need_confirm"])
        a.download_model_dependencies.assert_not_called()

    def test_save_bundle_file_uses_cftbundle_extension(self):
        a = self.make_api()
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "b.cftbundle")
            win = Mock()
            win.create_file_dialog.return_value = target
            with patch.object(webui.webview, "windows", [win]):
                raw = a.save_recipe_file('{"kind":1}', "b.cftbundle", "bundle")
            self.assertTrue(raw["ok"], raw)
            with open(target, encoding="utf-8") as f:
                self.assertEqual(f.read(), '{"kind":1}')
            self.assertIn("cftbundle", win.create_file_dialog.call_args.kwargs["file_types"][0])


if __name__ == "__main__":
    unittest.main()
