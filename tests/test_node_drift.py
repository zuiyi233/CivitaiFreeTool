# -*- coding: utf-8 -*-
"""节点包基线：只比较本地字段；save 才写盘，diff 只读。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import comfy_runtime
import config
import webui


def pack(name="pack-a", commit="abc1234", disabled=False, req="declared", version="1.0"):
    return {"name": name, "title": name.replace("-", " ").title(),
            "repo": "https://github.com/a/%s" % name, "version": version,
            "commit": commit, "disabled": disabled, "requirements_status": req}


class PackDriftTests(unittest.TestCase):
    def test_added_removed_and_field_changes(self):
        current = [pack(), pack("new-pack"), pack("other", req="unknown")]
        baseline = [pack(commit="def5678", disabled=True, req="unknown", version="0.9"),
                    pack("gone")]
        raw = comfy_runtime.pack_drift(current, baseline, baseline_at=123)
        self.assertEqual(raw["baseline_at"], 123)
        self.assertEqual({x["key"] for x in raw["added"]},
                         {"github.com/a/new-pack", "github.com/a/other"})
        self.assertEqual([x["key"] for x in raw["removed"]], ["github.com/a/gone"])
        self.assertEqual(raw["commit_changed"][0]["from"], "def5678")
        self.assertEqual(raw["commit_changed"][0]["to"], "abc1234")
        self.assertEqual(raw["version_changed"][0]["from"], "0.9")
        self.assertEqual(raw["disabled_changed"][0]["from"], True)
        self.assertEqual(raw["requirements_changed"][0]["from"], "unknown")
        self.assertEqual(raw["requirements_changed"][0]["to"], "declared")
        self.assertEqual(raw["changed"], 7)

    def test_empty_commit_is_not_reported_as_changed(self):
        raw = comfy_runtime.pack_drift([pack(commit="")], [pack(commit="")])
        self.assertEqual(raw["commit_changed"], [])
        self.assertEqual(raw["changed"], 0)


class BaselineApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        os.makedirs(self.data)
        self.api = webui.Api.__new__(webui.Api)
        self.api.cfg = {}
        self.env = {
            "packs": [pack()],
            "coverage": {"root": "D:/ComfyUI", "mode": "manager-map"},
            "summary": {"installed": 1},
        }

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, action):
        with patch.object(config, "APP_DIR", self.data), \
                patch.object(comfy_runtime, "node_environment", return_value=self.env), \
                patch.object(self.api, "_comfy_runtime_status", return_value={}):
            return self.api.node_environment_baseline(action)

    def test_save_diff_clear_round_trip(self):
        saved = self.call("save")
        self.assertTrue(saved["ok"], saved)
        path = os.path.join(self.data, "node_packs_baseline.json")
        with open(path, encoding="utf-8") as f:
            payload = json.load(f)
        self.assertEqual(payload["packs"][0]["commit"], "abc1234")
        self.assertNotIn("path", payload["packs"][0])

        self.env = {"packs": [pack(commit="zzz9999")], "coverage": {"root": "D:/ComfyUI"}}
        diff = self.call("diff")
        self.assertTrue(diff["ok"], diff)
        self.assertEqual(diff["baseline"]["drift"]["commit_changed"][0]["to"], "zzz9999")

        cleared = self.call("clear")
        self.assertTrue(cleared["ok"])
        self.assertTrue(cleared["cleared"])
        self.assertFalse(os.path.exists(path))
        self.assertFalse(self.call("diff")["baseline"]["configured"])

    def test_save_without_packs_does_not_write(self):
        self.env = {"packs": [], "coverage": {"root": ""}}
        raw = self.call("save")
        self.assertFalse(raw["ok"])
        self.assertFalse(os.path.exists(os.path.join(self.data,
                                                    "node_packs_baseline.json")))


if __name__ == "__main__":
    unittest.main()
