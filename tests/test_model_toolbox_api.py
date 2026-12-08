# -*- coding: utf-8 -*-
"""模型工具箱 RPC：计划只读、批准前不写盘；补全/风险/冲突的接线正确。"""
import json
import os
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import model_integrity
import webui

SHA_A = "a" * 64


def safetensors(path):
    header = json.dumps({"w": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}},
                        separators=(",", ":")).encode()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(struct.pack("<Q", len(header)) + header + b"\0\0")
    return str(path)


class ToolboxApiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.app = base / "app"
        self.app.mkdir()
        self.root = base / "models"
        self.root.mkdir()
        self.addCleanup(self._tmp.cleanup)

    def api(self, rows, hashes=None):
        a = webui.Api.__new__(webui.Api)
        a.cfg = {"models_dirs": [str(self.root)], "models_dir": "",
                 "route_by_type": False, "archive_dir": ""}
        a.model_rows = rows
        data = model_integrity.empty_index()
        for path, sha in (hashes or {}).items():
            st = os.stat(path)
            data["entries"][model_integrity.norm_path(path)] = {
                "path": path, "size": int(st.st_size), "mtime": int(st.st_mtime_ns),
                "sha256": sha, "at": 0,
            }
        model_integrity.save_index(str(self.app / "model_hash_index.json"), data)
        return a

    def call(self, api, action, payload=None):
        return json.loads(api.mm_toolbox(action, payload))

    def test_status_and_enrich_targets_skip_existing_sidecar(self):
        first = safetensors(self.root / "a.safetensors")
        second = safetensors(self.root / "b.safetensors")
        Path(self.root / "b.civitai.info").write_text("{}")
        api = self.api([{"path": first, "name": "a.safetensors"},
                        {"path": second, "name": "b.safetensors"}])
        with patch.object(config, "APP_DIR", str(self.app)):
            status = self.call(api, "status")
            targets = self.call(api, "enrich_targets", {"only_missing": True})
        self.assertEqual(status["weights"], 2)
        self.assertEqual(targets["total"], 1)
        self.assertEqual(targets["skipped"], 1)
        self.assertEqual(targets["targets"], [first])

    def test_conflicts_plan_uses_fresh_hashes_and_keeps_shallow(self):
        deep = safetensors(self.root / "sub" / "same.safetensors")
        shallow = safetensors(self.root / "same.safetensors")
        rows = [{"path": deep, "name": "same.safetensors"},
                {"path": shallow, "name": "same.safetensors"}]
        api = self.api(rows, {deep: SHA_A, shallow: SHA_A})
        with patch.object(config, "APP_DIR", str(self.app)):
            plan = self.call(api, "conflicts_plan", {"strategy": "keep_shallow"})
        self.assertTrue(plan["ok"], plan)
        self.assertEqual(plan["groups"][0]["keep"]["path"], shallow)
        self.assertEqual(plan["totals"]["files"], 1)

    def test_risk_scan_runs_in_background_and_reports(self):
        good = safetensors(self.root / "good.safetensors")
        bad = self.root / "bad.safetensors"
        Path(bad).write_bytes(struct.pack("<Q", 4096) + b"{}")
        api = self.api([{"path": good, "name": "good.safetensors"},
                        {"path": str(bad), "name": "bad.safetensors"}])
        started = self.call(api, "risk_scan")
        self.assertTrue(started["ok"], started)
        deadline = time.time() + 5
        while api.mm_progress.get("running") and time.time() < deadline:
            time.sleep(0.01)
        result = api.mm_progress["result"]
        self.assertFalse(api.mm_progress["running"])
        self.assertEqual(result["counts"]["good"], 1)
        self.assertEqual(result["counts"]["bad"], 1)
        self.assertEqual(api.mm_progress["operation"], "risk")

    def test_compare_and_compat(self):
        first = safetensors(self.root / "SDXL" / "a.safetensors")
        second = safetensors(self.root / "SD15" / "b.safetensors")
        rows = [
            {"path": first, "name": "a", "size": 10, "modelId": "1", "verId": "10",
             "info": {"baseModel": "SDXL 1.0", "trainedWords": ["a"]}},
            {"path": second, "name": "b", "size": 10, "modelId": "2", "verId": "20",
             "info": {"baseModel": "SD 1.5"}},
        ]
        api = self.api(rows)
        compared = self.call(api, "compare", {"paths": [first, second]})
        self.assertTrue(compared["ok"], compared)
        self.assertGreater(compared["diff"], 0)
        compat = self.call(api, "compat")
        families = {item["family"] for item in compat["families"]}
        self.assertEqual(families, {"SDXL", "SD1.5"})

    def test_pack_export_has_no_absolute_path_and_import_matches(self):
        path = safetensors(self.root / "a.safetensors")
        api = self.api([{"path": path, "name": "a", "modelId": "7", "verId": "8",
                         "info": {"baseModel": "SDXL 1.0"}}], {path: SHA_A})
        with patch.object(config, "APP_DIR", str(self.app)):
            exported = self.call(api, "pack_export", {"paths": [path]})
        self.assertTrue(exported["ok"], exported)
        self.assertNotIn(str(self.root), exported["json_text"])
        local = [{"path": str(self.root / "other.safetensors"), "name": "other",
                  "modelId": "7", "verId": "8"}]
        api2 = self.api(local)
        plan = self.call(api2, "pack_import", {"text": exported["json_text"]})
        self.assertEqual(plan["matched"][0]["match"], "model+version")

    def test_rules_save_rejects_bad_and_writes_good(self):
        api = self.api([])
        target = self.app / "model_rules.json"
        with patch.object(config, "APP_DIR", str(self.app)):
            bad = self.call(api, "rules_save", {"rules": {
                "version": 1, "rules": [{"name": "x", "when": {"nope": 1},
                                         "then": {"archive": True}}]}})
            self.assertFalse(bad["ok"])
            self.assertFalse(target.exists())
            good = self.call(api, "rules_save", {"rules": {
                "version": 1, "rules": [{"name": "x", "when": {"tag": "anime"},
                                         "then": {"archive": True}}]}})
        self.assertTrue(good["ok"], good)
        self.assertTrue(target.exists())
        self.assertEqual(json.loads(target.read_text())["rules"][0]["name"], "x")

    def test_rules_apply_moves_bundle_and_logs(self):
        src = safetensors(self.root / "Lora" / "anime.safetensors")
        api = self.api([{"path": src, "name": "anime.safetensors", "size": 10,
                         "info": {"tags": ["anime"]}}])
        api.mm_scan_state = {"running": False, "msg": "", "rows": []}
        rules = {"version": 1, "rules": [
            {"name": "anime", "when": {"tag": "anime"}, "then": {"move_to": "SDXL"}}]}
        with patch.object(config, "APP_DIR", str(self.app)):
            dry = self.call(api, "rules_apply", {"rules": rules, "dry_run": True})
            self.assertTrue(dry["ok"], dry)
            self.assertTrue(os.path.isfile(src))
            applied = self.call(api, "rules_apply", {"rules": rules, "dry_run": False})
        target = self.root / "SDXL" / "anime.safetensors"
        self.assertTrue(applied["ok"], applied)
        self.assertEqual(applied["moved"], 1)
        self.assertTrue(target.is_file())
        self.assertFalse(os.path.exists(src))
        log = json.loads((self.app / "organize_log.json").read_text(encoding="utf-8"))
        self.assertEqual(log[-1]["mode"], "rules")
        self.assertEqual(os.path.normcase(log[-1]["dest"]), os.path.normcase(str(target)))

    def test_unknown_action(self):
        api = self.api([])
        self.assertFalse(self.call(api, "nope")["ok"])


if __name__ == "__main__":
    unittest.main()
