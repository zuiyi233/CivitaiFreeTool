# -*- coding: utf-8 -*-
"""清理计划：只认新鲜哈希，重复/冲突/孤儿分开报，越界与过期不猜。"""
import hashlib
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import model_integrity
import webui


class CleanupPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "models")
        os.makedirs(os.path.join(self.root, "a"))
        os.makedirs(os.path.join(self.root, "b"))
        self.rows, self.entries = [], {}

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, data, index=True):
        path = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        if index:
            st = os.stat(path)
            self.entries[model_integrity.norm_path(path)] = {
                "path": path, "size": st.st_size, "mtime": st.st_mtime_ns,
                "sha256": hashlib.sha256(data).hexdigest(), "at": 1,
            }
        self.rows.append({"path": path, "modelId": "1", "verId": rel})
        return path

    def plan(self, **kwargs):
        return model_integrity.cleanup_plan(
            self.rows, self.entries, [self.root], **kwargs)

    def test_duplicates_conflicts_and_orphans(self):
        self.write("a/modelA.safetensors", b"A")
        self.write("b/modelA_copy.safetensors", b"A")
        self.write("a/modelB.safetensors", b"B1")
        self.write("b/modelB.safetensors", b"B2")
        with open(os.path.join(self.root, "a", "modelA.preview.png"), "wb") as f:
            f.write(b"preview")
        with open(os.path.join(self.root, "a", "orphan.civitai.info"), "wb") as f:
            f.write(b"{}")
        os.makedirs(os.path.join(self.root, "a", "gone.images"))
        with open(os.path.join(self.root, "a", "gone.images", "x.png"), "wb") as f:
            f.write(b"x")
        with open(os.path.join(self.root, "a", "notes.txt"), "wb") as f:
            f.write(b"keep")

        raw = self.plan()
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(raw["coverage"]["indexed"], 4)
        self.assertEqual(len(raw["duplicates"]), 1)
        group = raw["duplicates"][0]
        self.assertEqual(group["size"], 1)
        self.assertEqual(len(group["dups"]), 1)
        self.assertNotEqual(group["dups"][0]["name"], group["keep_name"])
        self.assertIn(group["keep_name"], ("modelA.safetensors", "modelA_copy.safetensors"))
        self.assertEqual(group["waste"], 1)
        self.assertEqual(len(raw["conflicts"]), 1)
        self.assertEqual(raw["conflicts"][0]["name"], "modelB.safetensors")
        self.assertEqual(len({item["sha256"] for item in raw["conflicts"][0]["items"]}), 2)
        names = {row["name"] for row in raw["orphans"]}
        self.assertIn("orphan.civitai.info", names)
        self.assertIn("gone.images", names)
        self.assertNotIn("modelA.preview.png", names)
        self.assertNotIn("notes.txt", names)

    def test_part_files_are_validated_and_listed(self):
        self.write("a/modelA.safetensors", b"A")
        part = os.path.join(self.root, "b", "missing.safetensors.part")
        with open(part, "wb") as f:
            f.write(b"partial")
        outside = os.path.join(self.tmp.name, "outside.part")
        with open(outside, "wb") as f:
            f.write(b"outside")
        raw = self.plan(part_files=[part, outside,
                                    os.path.join(self.root, "a", "modelA.safetensors")])
        self.assertTrue(raw["ok"], raw)
        parts = [row for row in raw["orphans"] if row["kind"] == "part"]
        self.assertEqual([row["name"] for row in parts], ["missing.safetensors.part"])
        self.assertFalse(parts[0]["base_exists"])
        self.assertEqual(raw["totals"]["parts"], 1)

    def test_stale_and_missing_hashes_are_not_judged(self):
        a = self.write("a/modelA.safetensors", b"A")
        b = self.write("b/modelA_copy.safetensors", b"A")
        for path in (a, b):
            entry = self.entries[model_integrity.norm_path(path)]
            entry["mtime"] = 1
        raw = self.plan()
        self.assertEqual(raw["duplicates"], [])
        self.assertEqual(raw["coverage"]["stale"], 2)
        self.assertEqual(raw["coverage"]["percent"], 0.0)
        self.assertTrue(any("过期" in warning for warning in raw["warnings"]))

        raw = model_integrity.cleanup_plan(self.rows, {}, [self.root])
        self.assertEqual(raw["coverage"]["missing"], 2)
        self.assertTrue(any("新鲜 SHA256" in warning for warning in raw["warnings"]))

    def test_outside_root_and_truncation(self):
        inside = self.write("a/modelA.safetensors", b"A")
        outside = os.path.join(self.tmp.name, "outside.safetensors")
        with open(outside, "wb") as f:
            f.write(b"A")
        self.rows.append({"path": outside, "modelId": "2"})
        raw = self.plan(max_rows=1)
        self.assertEqual(raw["coverage"]["models"], 1)
        self.assertTrue(any("超过" in warning for warning in raw["warnings"]))
        self.assertEqual(raw["duplicates"], [])
        self.assertTrue(os.path.isfile(inside))

    def test_no_roots_is_an_error(self):
        raw = model_integrity.cleanup_plan(self.rows, self.entries, [])
        self.assertFalse(raw["ok"])
        self.assertEqual(raw["duplicates"], [])


class CleanupApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "models")
        self.data = os.path.join(self.tmp.name, "data")
        os.makedirs(self.root)
        os.makedirs(self.data)
        self.a = webui.Api.__new__(webui.Api)
        self.a.cfg = {"models_dirs": [self.root], "models_dir": self.root}
        self.a.dl = types.SimpleNamespace(tasks=[])
        self.a.model_rows = []
        self.a._models_roots = lambda: [self.root]

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, data):
        path = os.path.join(self.root, name)
        with open(path, "wb") as f:
            f.write(data)
        st = os.stat(path)
        return path, {"path": path, "size": st.st_size, "mtime": st.st_mtime_ns,
                      "sha256": hashlib.sha256(data).hexdigest(), "at": 1}

    def test_plan_uses_index_without_hashing(self):
        a, entry_a = self.write("a.safetensors", b"A")
        b, entry_b = self.write("b.safetensors", b"A")
        self.a.model_rows = [{"path": a}, {"path": b}]
        model_integrity.save_index(os.path.join(self.data, "model_hash_index.json"),
                                   {"entries": {
                                       model_integrity.norm_path(a): entry_a,
                                       model_integrity.norm_path(b): entry_b,
                                   }})
        with patch.object(config, "APP_DIR", self.data):
            raw = self.a.library_cleanup_plan()
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(len(raw["duplicates"]), 1)
        self.assertEqual(raw["coverage"]["indexed"], 2)
        self.assertTrue(raw["roots"])

    def test_cleanup_guard_allows_only_model_artifacts(self):
        weight, _ = self.write("a.safetensors", b"A")
        sidecar, _ = self.write("a.civitai.info", b"{}")
        part, _ = self.write("a.safetensors.part", b"x")
        images = os.path.join(self.root, "a.images")
        os.makedirs(images)
        notes, _ = self.write("notes.txt", b"keep")
        outside = os.path.join(self.tmp.name, "outside.bin")
        with open(outside, "wb") as f:
            f.write(b"x")
        for path in (weight, sidecar, part, images):
            self.assertEqual(self.a._cleanup_path_reason(path, [self.root]), "", path)
        for path in (notes, outside):
            self.assertNotEqual(self.a._cleanup_path_reason(path, [self.root]), "", path)
        raw = self.a.mm_dedupe_delete([outside])
        self.assertFalse(raw["ok"])
        self.assertIn("未执行任何清理", raw["msg"])
        raw = self.a.mm_dedupe_delete([notes])
        self.assertFalse(raw["ok"])


if __name__ == "__main__":
    unittest.main()
