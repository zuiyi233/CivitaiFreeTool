# -*- coding: utf-8 -*-
"""恢复点：严格命名、只读列表、保留数轮换、目录校验与创建门禁。"""
import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app_state
import config
import webui

NAME_RE = r"^CFT-recovery-\d{8}-\d{6}\.zip$"


def name_at(ts):
    return time.strftime("CFT-recovery-%Y%m%d-%H%M%S.zip", time.localtime(ts))


class RecoveryPointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        self.install = os.path.join(self.tmp.name, "install")
        self.out = os.path.join(self.tmp.name, "recovery")
        for path in (self.data, self.install, self.out):
            os.makedirs(path)
        self.patches = [
            patch.object(config, "APP_DIR", self.data),
            patch.object(config, "INSTALL_DIR", self.install),
            patch.object(config, "CONFIG_PATH", os.path.join(self.data, "user_config.json")),
            patch.object(config, "STORAGE_WARNING", ""),
        ]
        for item in self.patches:
            item.start()
        with open(os.path.join(self.data, "user_config.json"), "w", encoding="utf-8") as f:
            json.dump({"api_key": "SECRET-KEY", "webhook_secret": "HOOK",
                       "theme": "dark"}, f)
        with open(os.path.join(self.data, "download_tasks.json"), "w", encoding="utf-8") as f:
            json.dump([{"id": "t1"}], f)

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def touch(self, name, folder=None):
        path = os.path.join(folder or self.out, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"fixture")
        return path

    def make_junction(self, link, target):
        if os.name != "nt":
            self.skipTest("仅 Windows 支持 junction 语义")
        proc = subprocess.run(["cmd", "/c", "mklink", "/J", link, target],
                              capture_output=True, text=True)
        if proc.returncode != 0 or not os.path.exists(link):
            self.skipTest("当前环境不允许创建 junction")

    def test_listing_matches_only_strict_top_level_names(self):
        for i in range(1, 8):
            self.touch(name_at(1760000000 + i * 60))
        self.touch("CFT-state-backup-20260101-010101.zip")
        self.touch("cft-recovery-20260101-010101.zip")
        self.touch("CFT-recovery-2026-01-01.zip")
        self.touch("notes.txt")
        os.makedirs(os.path.join(self.out, name_at(1700000000)))
        self.touch(name_at(1600000000), os.path.join(self.out, "nested"))

        raw = app_state.recovery_points(self.out)
        self.assertTrue(raw["ok"], raw)
        self.assertTrue(raw["valid"], raw)
        names = [item["name"] for item in raw["items"]]
        self.assertEqual(len(names), 7)
        self.assertEqual(names, sorted(names, reverse=True))
        self.assertTrue(all(re.match(NAME_RE, name) for name in names))
        self.assertEqual(raw["count"], 7)
        self.assertGreater(raw["total_size"], 0)
        self.assertNotIn("cft-recovery-20260101-010101.zip", names)
        self.assertNotIn("CFT-state-backup-20260101-010101.zip", names)
        self.assertEqual(raw["warnings"], [])

    def test_plan_keeps_newest_and_clamps_keep(self):
        items = [{"name": name_at(1760000000 + i * 60)} for i in range(1, 8)]
        plan = app_state.recovery_plan(items, 3)
        self.assertEqual(plan["keep"], 3)
        self.assertEqual([item["name"] for item in plan["kept"]],
                         [item["name"] for item in items[::-1][:3]])
        self.assertEqual(plan["remove_count"], 4)
        self.assertEqual(app_state.recovery_plan(items, 0)["keep"], 1)
        self.assertEqual(app_state.recovery_plan(items, 99)["keep"], 30)
        self.assertEqual(app_state.recovery_plan(items, "bad")["keep"], 5)

    def test_listing_is_read_only(self):
        self.touch(name_at(1760000000))
        before = sorted(os.listdir(self.out))
        app_state.recovery_points(self.out)
        app_state.recovery_plan(app_state.recovery_points(self.out)["items"], 1)
        self.assertEqual(sorted(os.listdir(self.out)), before)

    def test_rotation_moves_only_old_matching_top_level_files(self):
        matched = [self.touch(name_at(1760000000 + i * 60), self.out) for i in range(1, 8)]
        keep_names = {os.path.basename(path) for path in matched[-3:]}
        other = self.touch("CFT-state-backup-20260101-010101.zip")
        nested = self.touch(name_at(1600000000), os.path.join(self.out, "nested"))
        calls = []

        def trash(paths):
            calls.append(list(paths))
            for path in paths:
                os.unlink(path)
            return True

        raw = app_state.rotate_recovery_points(self.out, 3, trash_fn=trash)
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(len(raw["removed"]), 4)
        self.assertEqual(raw["failed"], [])
        self.assertEqual([os.path.basename(p) for p in raw["kept"]],
                         sorted(keep_names, reverse=True))
        remaining = {name for name in os.listdir(self.out)
                     if name.startswith("CFT-recovery-")}
        self.assertEqual(remaining, keep_names)
        self.assertTrue(os.path.isfile(other))
        self.assertTrue(os.path.isfile(nested))
        moved = [os.path.basename(p) for batch in calls for p in batch]
        self.assertEqual(len(moved), 4)
        self.assertTrue(all(re.match(NAME_RE, name) for name in moved))
        self.assertFalse(any(name in keep_names for name in moved))

    def test_rotation_without_trash_never_deletes(self):
        for i in range(1, 5):
            self.touch(name_at(1760000000 + i * 60))
        raw = app_state.rotate_recovery_points(self.out, 1)
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(raw["removed"], [])
        self.assertEqual(len(raw["failed"]), 3)
        self.assertEqual(len(os.listdir(self.out)), 4)

    def test_dir_validation_rejects_missing_source_and_links(self):
        _, reason = app_state.recovery_dir_state("")
        self.assertIn("尚未设置", reason)
        _, reason = app_state.recovery_dir_state(os.path.join(self.tmp.name, "nope"))
        self.assertIn("不存在", reason)
        _, reason = app_state.recovery_dir_state(self.install, check_write=True)
        self.assertIn("源码目录", reason)
        _, reason = app_state.recovery_dir_state(self.out, check_write=True)
        self.assertEqual(reason, "")
        link = os.path.join(self.tmp.name, "recovery-link")
        self.make_junction(link, self.out)
        _, reason = app_state.recovery_dir_state(link)
        self.assertIn("符号链接", reason)

    def test_create_recovery_writes_strict_sanitized_zip(self):
        raw = app_state.create_recovery(self.out, now=1760000000)
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(raw["name"], name_at(1760000000))
        self.assertRegex(raw["name"], NAME_RE)
        self.assertTrue(os.path.isfile(raw["path"]))
        self.assertGreater(raw["size"], 0)
        self.assertIn("api_key", raw["redacted_keys"])
        with zipfile.ZipFile(raw["path"], "r") as zf:
            cfg = json.loads(zf.read("data/user_config.json").decode("utf-8"))
            self.assertIn("manifest.json", zf.namelist())
        self.assertEqual(cfg["api_key"], "")
        self.assertEqual(cfg["webhook_secret"], "")
        same_second = app_state.create_recovery(self.out, now=1760000000)
        self.assertFalse(same_second["ok"])
        self.assertTrue(same_second.get("need_confirm"))

    def test_create_rejects_unusable_dir(self):
        raw = app_state.create_recovery(os.path.join(self.tmp.name, "missing"))
        self.assertFalse(raw["ok"])
        self.assertIn("不存在", raw["msg"])

    def test_create_rotates_by_keep(self):
        marker = self.touch("CFT-state-backup-20260101-010101.zip")
        moved = []

        def trash(paths):
            moved.extend(os.path.basename(p) for p in paths)
            for path in paths:
                os.unlink(path)
            return True

        for i in range(1, 5):
            raw = app_state.create_recovery(self.out, keep=2, now=1760000000 + i * 60,
                                            trash_fn=trash)
            self.assertTrue(raw["ok"], raw)
        remaining = sorted(name for name in os.listdir(self.out)
                           if re.match(NAME_RE, name))
        self.assertEqual(remaining, [name_at(1760000000 + 3 * 60),
                                     name_at(1760000000 + 4 * 60)])
        self.assertEqual(moved, [name_at(1760000000 + 60), name_at(1760000000 + 2 * 60)])
        self.assertTrue(os.path.isfile(marker))

    def test_recovery_due_follows_enabled_dir_and_interval(self):
        base = {"recovery_enabled": False, "recovery_dir": self.out,
                "recovery_interval_days": 7, "recovery_last_at": 0}
        self.assertFalse(app_state.recovery_due(base, now=1760000000)["due"])
        disabled_reason = app_state.recovery_due(base, now=1760000000)["reason"]
        self.assertIn("未开启", disabled_reason)
        enabled = dict(base, recovery_enabled=True)
        first = app_state.recovery_due(enabled, now=1760000000)
        self.assertTrue(first["due"])
        self.assertIn("尚未创建", first["reason"])
        recent = dict(enabled, recovery_last_at=1760000000 - 60)
        self.assertFalse(app_state.recovery_due(recent, now=1760000000)["due"])
        overdue = dict(enabled, recovery_last_at=1760000000 - 8 * 86400)
        raw = app_state.recovery_due(overdue, now=1760000000)
        self.assertTrue(raw["due"])
        self.assertEqual(raw["next_at"], overdue["recovery_last_at"] + 7 * 86400)
        nodir = dict(enabled, recovery_dir="")
        self.assertFalse(app_state.recovery_due(nodir, now=1760000000)["due"])


class RecoveryApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        self.install = os.path.join(self.tmp.name, "install")
        self.out = os.path.join(self.tmp.name, "recovery")
        for path in (self.data, self.install, self.out):
            os.makedirs(path)
        self.patches = [
            patch.object(config, "APP_DIR", self.data),
            patch.object(config, "INSTALL_DIR", self.install),
            patch.object(config, "CONFIG_PATH", os.path.join(self.data, "user_config.json")),
        ]
        for item in self.patches:
            item.start()
        self.api = webui.Api.__new__(webui.Api)
        self.api.cfg = copy.deepcopy(config.DEFAULTS)

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def read_cfg(self):
        with open(os.path.join(self.data, "user_config.json"), encoding="utf-8") as f:
            return json.load(f)

    def test_settings_validate_and_persist(self):
        bad = json.loads(self.api.app_state_recovery_settings(
            True, os.path.join(self.tmp.name, "missing"), 3, 2))
        self.assertFalse(bad["ok"])
        self.assertFalse(os.path.exists(os.path.join(self.data, "user_config.json")))

        raw = json.loads(self.api.app_state_recovery_settings(True, self.out, 99, 0))
        self.assertTrue(raw["ok"], raw)
        self.assertTrue(raw["settings"]["enabled"])
        self.assertEqual(raw["settings"]["dir"], self.out)
        self.assertEqual(raw["settings"]["keep"], 30)
        self.assertEqual(raw["settings"]["interval_days"], 1)
        self.assertTrue(raw["points"]["valid"])
        disk = self.read_cfg()
        self.assertTrue(disk["recovery_enabled"])
        self.assertEqual(disk["recovery_dir"], self.out)
        self.assertEqual(disk["recovery_keep"], 30)
        self.assertEqual(disk["recovery_interval_days"], 1)

    def test_create_requires_confirm_and_updates_last_at(self):
        self.assertTrue(json.loads(self.api.app_state_recovery_settings(
            True, self.out, 3, 7))["ok"])
        gate = json.loads(self.api.app_state_recovery_create())
        self.assertFalse(gate["ok"])
        self.assertTrue(gate["need_confirm"])
        self.assertEqual(os.listdir(self.out), [])

        made = json.loads(self.api.app_state_recovery_create(True))
        self.assertTrue(made["ok"], made)
        self.assertRegex(made["name"], NAME_RE)
        self.assertTrue(os.path.isfile(made["path"]))
        self.assertEqual(made["points"]["count"], 1)
        self.assertGreater(self.read_cfg()["recovery_last_at"], 0)
        self.assertEqual(self.api.cfg["recovery_last_at"],
                         self.read_cfg()["recovery_last_at"])

        listing = json.loads(self.api.app_state_recovery_points())
        self.assertTrue(listing["ok"], listing)
        self.assertEqual(listing["points"]["count"], 1)
        self.assertFalse(listing["due"]["due"])


if __name__ == "__main__":
    unittest.main()
