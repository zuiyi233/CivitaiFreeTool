# -*- coding: utf-8 -*-
"""一致性修复：只重建缺失侧车、已有文件不覆盖、路径问题只报告。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sidecar_repair


class SidecarRepairTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "model.safetensors")
        with open(self.path, "wb") as fh:
            fh.write(b"not-a-real-model")
        self.info = {"id": 11, "modelId": 11, "versionId": 22, "name": "Demo",
                     "type": "LORA", "files": [{"name": "model.safetensors",
                                                "hashes": {"SHA256": "A" * 64}}]}
        self.row = {"path": self.path, "name": "Demo", "size": 16, "info": self.info}

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_only_missing_and_apply_both_sidecars(self):
        plan = sidecar_repair.plan([self.row])
        self.assertEqual(len(plan["items"]), 1)
        out = sidecar_repair.apply([self.row], confirm=True)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(out["written"]), 2)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp.name, "model.civitai.info")))
        self.assertTrue(os.path.isfile(os.path.join(self.tmp.name, "model.json")))
        with open(os.path.join(self.tmp.name, "model.civitai.info"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["modelId"], 11)

    def test_existing_sidecar_is_never_overwritten(self):
        target = os.path.join(self.tmp.name, "model.civitai.info")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write('{"mine": true}')
        plan = sidecar_repair.plan([self.row])
        self.assertEqual(plan["items"], [])
        out = sidecar_repair.apply([self.row], confirm=True)
        self.assertFalse(out["ok"])
        self.assertEqual(out["written"], [])
        with open(target, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"mine": True})

    def test_apply_requires_confirmation(self):
        out = sidecar_repair.apply([self.row], confirm=False)
        self.assertTrue(out["need_confirm"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "model.civitai.info")))

    def test_long_path_is_reported_not_renamed(self):
        row = {"path": os.path.join(self.tmp.name, "a" * 260 + ".safetensors")}
        plan = sidecar_repair.plan([row])
        self.assertEqual(plan["items"], [])
        self.assertTrue(any(item["kind"] == "long_path" for item in plan["issues"]))


if __name__ == "__main__":
    unittest.main()
