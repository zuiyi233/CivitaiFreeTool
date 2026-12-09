# -*- coding: utf-8 -*-
"""状态 schema：dry-run 不写盘、迁移前备份、旧 job 元数据补齐。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app_state
import state_schema


class SchemaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.jobs = os.path.join(self.tmp.name, "jobs.json")
        with open(self.jobs, "w", encoding="utf-8") as fh:
            json.dump({"jobs": [{"id": "j1", "kind": "scan_models"}]}, fh)

    def tearDown(self):
        self.tmp.cleanup()

    def test_dry_run_does_not_write(self):
        before = open(self.jobs, encoding="utf-8").read()
        out = state_schema.migrate(self.tmp.name, dry_run=True)
        self.assertTrue(out["ok"])
        self.assertTrue(out["dry_run"])
        self.assertEqual(open(self.jobs, encoding="utf-8").read(), before)
        self.assertFalse(os.path.exists(state_schema._path(self.tmp.name)))

    def test_manifest_covers_all_non_secret_state_files(self):
        tracked = set(state_schema.FILES)
        expected = {name for name, _label, _kind in app_state.STATE_FILES
                    if name not in state_schema.SECRET_FILES}
        self.assertEqual(tracked, expected)
        self.assertNotIn("user_config.json", tracked)
        out = state_schema.preview(self.tmp.name)
        self.assertEqual(set(out["tracked"]), expected)
        self.assertEqual(out["uncovered"], [])

    def test_migrate_backs_up_and_normalizes_jobs(self):
        out = state_schema.migrate(self.tmp.name, dry_run=False, now=1700000000)
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["backup"])
        self.assertTrue(os.path.isdir(out["backup"]))
        self.assertTrue(os.path.isfile(os.path.join(out["backup"], "jobs.json")))
        data = json.load(open(self.jobs, encoding="utf-8"))
        self.assertEqual(data["jobs"][0]["meta"], {})
        self.assertEqual(data["jobs"][0]["schema_version"], state_schema.CURRENT)
        self.assertEqual(state_schema.manifest(self.tmp.name)["version"], state_schema.CURRENT)

    def test_future_schema_is_refused_not_downgraded(self):
        state_schema._write_json(state_schema._path(self.tmp.name),
                                 {"version": state_schema.CURRENT + 1})
        before = open(self.jobs, encoding="utf-8").read()
        out = state_schema.ensure(self.tmp.name)
        self.assertFalse(out["ok"])
        self.assertIn("高于", out["msg"])
        self.assertEqual(open(self.jobs, encoding="utf-8").read(), before)
        self.assertEqual(state_schema.manifest(self.tmp.name)["version"],
                         state_schema.CURRENT + 1)

    def test_file_versions_registry_covers_new_state_files(self):
        Path(self.tmp.name, "asset_state.json").write_text("{}", encoding="utf-8")
        out = state_schema.preview(self.tmp.name)
        self.assertEqual(out["target_file_versions"]["asset_state.json"], 1)
        state_schema.migrate(self.tmp.name, dry_run=False)
        versions = state_schema.manifest(self.tmp.name)["file_versions"]
        self.assertEqual(versions["asset_state.json"], 1)
        self.assertIn("jobs.json", versions)

    def test_ensure_is_idempotent(self):
        state_schema.migrate(self.tmp.name, dry_run=False)
        again = state_schema.ensure(self.tmp.name)
        self.assertTrue(again["ok"])
        self.assertEqual(again["changed"], [])


if __name__ == "__main__":
    unittest.main()
