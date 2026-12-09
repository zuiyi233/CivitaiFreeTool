# -*- coding: utf-8 -*-
"""空间回收计划：哈希归组、unknown 不误判、保留项、撤销选择与失败回滚。"""
import hashlib
import os
import tempfile
import time
import unittest

import reclaim


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        h.update(handle.read())
    return h.hexdigest()


class ReclaimPlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root_a = os.path.join(self.tmp.name, "a")
        self.root_b = os.path.join(self.tmp.name, "b")
        os.makedirs(os.path.join(self.root_a, "deep", "nested"))
        os.makedirs(self.root_b)
        self.one = os.path.join(self.root_a, "same.safetensors")
        self.two = os.path.join(self.root_a, "deep", "renamed.safetensors")
        self.three = os.path.join(self.root_b, "copy.safetensors")
        for path in (self.one, self.two, self.three):
            with open(path, "wb") as handle:
                handle.write(b"same model bytes")
        self.other = os.path.join(self.root_b, "other.safetensors")
        with open(self.other, "wb") as handle:
            handle.write(b"different")

    def tearDown(self):
        self.tmp.cleanup()

    def _entries(self, paths):
        now = int(time.time())
        entries = {}
        for path in paths:
            stat = os.stat(path)
            entries[reclaim.norm_path(path)] = {
                "path": path, "size": int(stat.st_size),
                "mtime": int(stat.st_mtime_ns), "sha256": _sha(path), "at": now,
            }
        return entries

    def test_groups_renamed_copies_and_keeps_shallowest(self):
        plan = reclaim.build_plan([], self._entries([self.one, self.two, self.three]),
                                  [self.root_a, self.root_b])
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["totals"]["groups"], 1)
        group = plan["groups"][0]
        self.assertEqual(plan["totals"]["files"], 2)
        self.assertEqual(group["keep"]["path"], self.one)
        self.assertEqual(plan["totals"]["bytes"], 2 * len(b"same model bytes"))
        self.assertFalse(plan["totals"]["truncated"])

    def test_manual_keeper_wins(self):
        plan = reclaim.build_plan([], self._entries([self.one, self.two, self.three]),
                                  [self.root_a, self.root_b], keep_paths=[self.three])
        group = plan["groups"][0]
        self.assertEqual(group["keep"]["path"], self.three)
        self.assertEqual(group["keeper_reason"], "manual")

    def test_stale_index_is_unknown_not_duplicate(self):
        entries = self._entries([self.one, self.two])
        entries[reclaim.norm_path(self.one)]["size"] += 1
        plan = reclaim.build_plan([], entries, [self.root_a])
        self.assertEqual(plan["totals"]["groups"], 0)
        self.assertTrue(any(item["path"] == self.one for item in plan["unknown"]))

    def test_model_row_without_hash_is_unknown(self):
        rows = [{"path": self.other, "name": "No hash", "modelId": 7}]
        plan = reclaim.build_plan(rows, {}, [self.root_b])
        self.assertEqual(plan["totals"]["groups"], 0)
        self.assertEqual(plan["totals"]["unknown"], 1)
        self.assertIn("尚未计算", plan["unknown"][0]["reason"])

    def test_validation_rejects_keeper_and_foreign_path(self):
        plan = reclaim.build_plan([], self._entries([self.one, self.two, self.three]),
                                  [self.root_a, self.root_b])
        picked, rejected = reclaim.validate_selection(plan, [self.one, self.other])
        self.assertEqual(picked, [])
        self.assertEqual(len(rejected), 2)
        self.assertIn("保留", rejected[0]["reason"])

    def test_apply_all_or_nothing_rolls_back(self):
        plan = reclaim.build_plan([], self._entries([self.one, self.two, self.three]),
                                  [self.root_a, self.root_b])
        removed = []

        def trash(paths):
            src = paths[0]
            if os.path.basename(src) == "copy.safetensors":
                return False
            os.unlink(src)
            removed.append(src)
            return True

        def restore(paths):
            # 计划失败时只报告还原结果，不重新创建真实文件
            return {"restored": list(paths)}

        out = reclaim.apply_selection(plan, [self.two, self.three], trash, restore)
        self.assertFalse(out["ok"])
        self.assertEqual(len(out["trashed"]), 1)
        self.assertEqual(out["rolled_back"], [self.two])
        self.assertTrue(os.path.exists(self.one))

    def test_apply_ignores_duplicate_paths(self):
        plan = reclaim.build_plan([], self._entries([self.one, self.two]), [self.root_a])
        calls = []

        def trash(paths):
            calls.append(paths)
            return True

        out = reclaim.apply_selection(plan, [self.two, self.two], trash)
        self.assertTrue(out["ok"])
        self.assertEqual(calls, [[self.two]])
        self.assertEqual(out["bytes"], len(b"same model bytes"))


if __name__ == "__main__":
    unittest.main()
