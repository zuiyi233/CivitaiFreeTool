# -*- coding: utf-8 -*-
"""备份健康检查：结构/条目/大小校验、深度哈希、超限跳过、恢复点严格匹配、只读。"""
import hashlib
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app_state
import backup_health
import webui


def sha(data):
    return hashlib.sha256(data).hexdigest()


def make_zip(path, files, manifest=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if manifest is None:
        manifest = {
            "format": app_state.FORMAT, "version": app_state.VERSION,
            "created_at": "2026-10-27T00:00:00Z",
            "files": [{"name": name, "label": name, "kind": "json",
                       "size": len(data), "sha256": sha(data)}
                      for name, data in files.items()],
            "redacted_keys": ["api_key"], "optional": {},
        }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr("data/" + name, data)
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    return path


class InspectBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "backups")
        os.makedirs(self.dir)
        self.files = {"user_config.json": b'{"a": 1}', "todo_downloads.json": b"[]"}
        self.zip = make_zip(os.path.join(
            self.dir, "CFT-state-backup-20261027-120000.zip"), self.files)

    def tearDown(self):
        self.tmp.cleanup()

    def test_structure_only_is_restorable(self):
        row = backup_health.inspect_backup(self.zip)
        self.assertTrue(row["structure"]["ok"], row)
        self.assertEqual(len(row["structure"]["files"]), 2)
        self.assertTrue(row["restorable"])
        self.assertEqual(row["deep"]["status"], "skipped")
        self.assertEqual(row["deep"]["requested"], False)

    def test_deep_hash_pass_and_fail(self):
        row = backup_health.inspect_backup(self.zip, deep=True)
        self.assertEqual(row["deep"]["status"], "ok")
        self.assertEqual(row["deep"]["checked"], 2)
        self.assertEqual(row["deep"]["matched"], 2)
        self.assertTrue(row["restorable"])

        bad_manifest = {
            "format": app_state.FORMAT, "version": app_state.VERSION,
            "created_at": "2026-10-27T00:00:00Z",
            "files": [{"name": "user_config.json", "kind": "json", "size": 8,
                       "sha256": sha(b"other")}],
            "redacted_keys": [], "optional": {},
        }
        bad = make_zip(os.path.join(
            self.dir, "CFT-state-backup-20261027-130000.zip"),
            {"user_config.json": b'{"a": 1}'}, manifest=bad_manifest)
        row = backup_health.inspect_backup(bad, deep=True)
        self.assertEqual(row["deep"]["status"], "failed")
        self.assertFalse(row["restorable"])
        self.assertIn("哈希不一致", " ".join(row["warnings"]))

    def test_missing_entry_and_size_mismatch_fail_structure(self):
        manifest = {
            "format": app_state.FORMAT, "version": app_state.VERSION,
            "files": [{"name": "gone.json", "kind": "json", "size": 2,
                       "sha256": sha(b"{}")}],
            "redacted_keys": [], "optional": {},
        }
        missing = make_zip(os.path.join(
            self.dir, "CFT-state-backup-20261027-140000.zip"),
            {"user_config.json": b"{}"}, manifest=manifest)
        row = backup_health.inspect_backup(missing)
        self.assertFalse(row["structure"]["ok"])
        self.assertIn("清单条目缺失", row["structure"]["msg"])
        self.assertFalse(row["restorable"])

        wrong_size = make_zip(os.path.join(
            self.dir, "CFT-state-backup-20261027-150000.zip"),
            self.files, manifest={
                "format": app_state.FORMAT, "version": app_state.VERSION,
                "files": [{"name": "user_config.json", "kind": "json", "size": 999,
                           "sha256": sha(self.files["user_config.json"])}],
                "redacted_keys": [], "optional": {},
            })
        row = backup_health.inspect_backup(wrong_size)
        self.assertFalse(row["structure"]["ok"])
        self.assertIn("大小与清单不一致", row["structure"]["msg"])

    def test_not_a_zip_and_manifest_rejections(self):
        junk = os.path.join(self.dir, "CFT-state-backup-20261027-160000.zip")
        with open(junk, "wb") as f:
            f.write(b"not a zip")
        row = backup_health.inspect_backup(junk)
        self.assertFalse(row["structure"]["ok"])
        self.assertFalse(row["restorable"])

        plain = make_zip(os.path.join(self.dir, "random.zip"), self.files)
        row = backup_health.inspect_backup(plain)
        self.assertTrue(row["restorable"])

        manifest = {"format": "other", "version": 1, "files": []}
        other = make_zip(os.path.join(
            self.dir, "CFT-state-backup-20261027-170000.zip"),
            self.files, manifest=manifest)
        row = backup_health.inspect_backup(other)
        self.assertFalse(row["structure"]["ok"])
        self.assertIn("不是 CFT 状态备份", row["structure"]["msg"])

    def test_deep_budget_marks_unknown(self):
        row = backup_health.inspect_backup(self.zip, deep=True, max_deep_bytes=1)
        self.assertEqual(row["deep"]["status"], "partial")
        self.assertIsNone(row["restorable"])
        self.assertTrue(row["deep"]["skipped_too_large"])
        self.assertIn("深度校验上限", " ".join(row["warnings"]))

    def test_media_posters_zero_is_not_missing(self):
        manifest = {
            "format": app_state.FORMAT, "version": app_state.VERSION,
            "files": [{"name": "user_config.json", "kind": "json", "size": 8,
                       "sha256": sha(self.files["user_config.json"])},
                      {"name": "media_posters", "kind": "dir", "size": 0,
                       "count": 0, "sha256": ""}],
            "redacted_keys": [], "optional": {},
        }
        path = make_zip(os.path.join(
            self.dir, "CFT-state-backup-20261027-180000.zip"),
            {"user_config.json": self.files["user_config.json"]}, manifest=manifest)
        row = backup_health.inspect_backup(path)
        self.assertTrue(row["structure"]["ok"], row)


class HealthReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.tmp.name, "state")
        self.recovery = os.path.join(self.tmp.name, "recovery")
        os.makedirs(self.state)
        os.makedirs(self.recovery)
        make_zip(os.path.join(self.state, "CFT-state-backup-20261027-120000.zip"),
                 {"user_config.json": b"{}"})
        make_zip(os.path.join(self.state, "random.zip"), {"user_config.json": b"{}"})
        make_zip(os.path.join(self.recovery, "CFT-recovery-20261027-120000.zip"),
                 {"user_config.json": b"{}"})
        make_zip(os.path.join(self.recovery, "manual.zip"), {"user_config.json": b"{}"})

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_matching_names_are_listed(self):
        out = backup_health.health_report(self.state, self.recovery, audit_rows=[])
        names = sorted(item["name"] for item in out["items"])
        self.assertEqual(names, ["CFT-recovery-20261027-120000.zip",
                                 "CFT-state-backup-20261027-120000.zip"])
        kinds = {item["name"]: item["kind"] for item in out["items"]}
        self.assertEqual(kinds["CFT-recovery-20261027-120000.zip"], "recovery")
        self.assertEqual(out["summary"]["total"], 2)
        self.assertEqual(out["summary"]["restorable"], 2)
        self.assertEqual(out["summary"]["unrestorable"], 0)

    def test_state_file_bak_reporting(self):
        rows = [
            {"name": "user_config.json", "label": "设置", "exists": False, "valid": None,
             "backup_available": True, "backup_valid": True, "recoverable": True,
             "warnings": ["备份可用"]},
            {"name": "todo_downloads.json", "label": "到期提醒", "exists": True, "valid": True,
             "backup_available": False, "backup_valid": None, "recoverable": False,
             "warnings": []},
        ]
        out = backup_health.health_report(self.state, "", audit_rows=rows)
        self.assertEqual(out["summary"]["state_files"], 2)
        self.assertEqual(out["summary"]["recoverable"], 1)
        self.assertTrue(any("user_config.json" in warning for warning in out["warnings"]))

    def test_invalid_recovery_dir_reports_warning(self):
        out = backup_health.health_report(
            self.state, os.path.join(self.tmp.name, "nope"), audit_rows=[])
        self.assertEqual(len(out["items"]), 1)
        self.assertTrue(any("恢复点目录不可用" in w for w in out["warnings"]))

    def test_deep_mode_and_read_only(self):
        before = {}
        for root in (self.state, self.recovery):
            for name in os.listdir(root):
                path = os.path.join(root, name)
                before[path] = (os.path.getsize(path), os.path.getmtime(path))
        out = backup_health.health_report(self.state, self.recovery, audit_rows=[], deep=True)
        self.assertEqual(out["summary"]["deep_checked"], 2)
        self.assertTrue(all(item["restorable"] for item in out["items"]))
        for path, stat in before.items():
            self.assertEqual((os.path.getsize(path), os.path.getmtime(path)), stat)
        self.assertEqual(sorted(os.listdir(self.state)),
                         ["CFT-state-backup-20261027-120000.zip", "random.zip"])

    def test_health_api_is_read_only(self):
        api = webui.Api.__new__(webui.Api)
        api.cfg = {"recovery_dir": self.recovery}
        with patch.object(webui.config, "APP_DIR", self.state):
            raw = api.backup_health(False)
            deep = api.backup_health(True)
        out = json.loads(raw)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["summary"]["total"], 2)
        self.assertEqual(json.loads(deep)["summary"]["deep_checked"], 2)
        self.assertEqual(sorted(os.listdir(self.state)),
                         ["CFT-state-backup-20261027-120000.zip", "random.zip"])


if __name__ == "__main__":
    unittest.main()
