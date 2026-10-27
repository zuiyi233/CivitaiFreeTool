# -*- coding: utf-8 -*-
"""标签治理：重复/未使用/层级异常检测、合并去重、未使用清理与 RPC 确认门。"""
import contextlib
import json
import os
import sqlite3
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import media_library
import webui


class TagCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self.app_dir = base / "app"
        self.app_dir.mkdir()
        self.root = base / "out"
        self.root.mkdir()
        self.patches = [
            patch.object(config, "APP_DIR", str(self.app_dir)),
            patch.object(media_library, "_extract",
                         side_effect=lambda path, ext=None: {
                             "has_meta": False, "source": "", "prompt": "", "negative": "",
                             "note": "", "checkpoint": "", "loras": [], "models": [],
                             "sampler": "", "scheduler": "", "seed": None, "steps": None,
                             "cfg": None, "width": None, "height": None, "duration": None,
                             "fps": None, "extra": {}}),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)
        self.lib = media_library.MediaLibrary()
        self.lib.stats()

    def connect(self):
        return contextlib.closing(sqlite3.connect(self.lib.path))

    def add_item(self, rel, missing=False, root="r1"):
        path = Path(self.root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"payload")
        item = {
            "path": str(path) if root == "r1" else str(path) + "." + root,
            "root_id": root, "relpath": rel, "dir_path": "", "filename": os.path.basename(rel),
            "ext": os.path.splitext(rel)[1].lower(), "kind": "image", "size": 7,
            "mtime": 100.0, "meta_mtime": 100.0, "added_at": 100.0,
            "missing_since": 1000.0 if missing else None,
            "checkpoint": "", "loras_json": "[]", "models_json": "[]",
            "width": None, "height": None, "duration": None, "seed": None, "steps": None,
            "cfg": None, "sampler": "", "scheduler": "", "fps": None, "prompt": "",
            "negative": "", "search_text": "", "has_meta": 0, "meta_source": "",
            "starred": 0, "has_poster": 0, "extra_json": "{}",
        }
        with self.connect() as conn:
            cur = conn.execute(media_library._INSERT_ITEM_SQL, item)
            conn.commit()
            return int(cur.lastrowid)

    def add_tag(self, name, parent=None, color="", raw=False):
        with self.connect() as conn:
            cur = conn.execute("INSERT INTO tags(name, color, parent_id) VALUES(?,?,?)",
                               (name, color, parent))
            conn.commit()
            return int(cur.lastrowid)

    def link(self, item_id, tag_id):
        with self.connect() as conn:
            conn.execute("INSERT OR IGNORE INTO item_tags(item_id, tag_id) VALUES(?,?)",
                         (item_id, tag_id))
            conn.commit()

    def tag_row(self, tag_id):
        with self.connect() as conn:
            conn.row_factory = sqlite3.Row
            r = conn.execute("SELECT * FROM tags WHERE id = ?", (tag_id,)).fetchone()
            return dict(r) if r is not None else None

    def tag_links(self):
        with self.connect() as conn:
            return sorted(tuple(r) for r in conn.execute(
                "SELECT item_id, tag_id FROM item_tags ORDER BY item_id, tag_id"))

    def snapshot(self):
        with self.connect() as conn:
            tags = [tuple(r) for r in conn.execute(
                "SELECT id, name, color, parent_id FROM tags ORDER BY id")]
            links = self.tag_links()
        return tags, links


class HealthTests(TagCase):
    def test_duplicate_groups_ignore_case_and_whitespace(self):
        i1, i2 = self.add_item("a.png"), self.add_item("b.png")
        night1 = self.add_tag(" 夜景 ")
        night2 = self.add_tag("夜景")
        night3 = self.add_tag("NIGHT")
        night4 = self.add_tag("night ")
        other = self.add_tag("Other")
        self.link(i1, night1)
        self.link(i2, night1)
        self.link(i1, night2)
        self.link(i2, other)

        before = self.snapshot()
        health = self.lib.tag_health()
        self.assertTrue(health["ok"])
        self.assertEqual(before, self.snapshot())
        self.assertEqual(health["totals"]["duplicate_groups"], 2)
        self.assertEqual(health["totals"]["duplicate_tags"], 4)
        groups = {g["name"]: g for g in health["groups"]}
        cn = groups["夜景"]
        self.assertEqual([t["id"] for t in cn["tags"]], [night1, night2])
        self.assertEqual(cn["suggested"], night1)            # usage 高者优先
        self.assertEqual(cn["affected"], 1)
        self.assertEqual([t["id"] for t in groups["night"]["tags"]], [night3, night4])
        self.assertEqual(groups["night"]["suggested"], night3)

    def test_unused_counts_missing_rows_and_children(self):
        parent = self.add_tag("父级")
        child = self.add_tag("子级", parent=parent)
        used_missing = self.add_tag("缺失行仍在用")
        missing_item = self.add_item("gone.png", missing=True)
        self.link(missing_item, used_missing)
        health = self.lib.tag_health()
        unused = {t["id"]: t for t in health["unused"]}
        self.assertIn(parent, unused)
        self.assertIn(child, unused)
        self.assertNotIn(used_missing, unused)
        self.assertEqual(unused[parent]["children"], 1)
        self.assertEqual(health["totals"]["unused"], 2)
        self.assertEqual(health["totals"]["unused_cleanable"], 1)

    def test_broken_parent_and_cycle_are_reported(self):
        broken = self.add_tag("孤儿", parent=99999)
        a = self.add_tag("A")
        b = self.add_tag("B", parent=a)
        with self.connect() as conn:                     # 直接写脏数据：A 的父级指回 B
            conn.execute("UPDATE tags SET parent_id = ? WHERE id = ?", (b, a))
            conn.commit()
        health = self.lib.tag_health()
        self.assertIn(broken, [row["id"] for row in health["broken"]])
        self.assertEqual(health["totals"]["broken_parents"], 1)
        self.assertEqual(health["totals"]["cycles"], 1)
        self.assertEqual(sorted(health["cycles"][0]["ids"]), sorted([a, b]))

    def test_orphan_links_are_counted_but_not_cleanup_targets(self):
        orphan = self.add_tag("孤儿关联")
        self.link(999999, orphan)
        health = self.lib.tag_health()
        self.assertEqual(health["totals"]["orphan_links"], 1)
        self.assertNotIn(orphan, [t["id"] for t in health["unused"]])   # usage 已计入
        self.assertTrue(any("不存在" in w for w in health["warnings"]))


class MergeTests(TagCase):
    def test_merge_moves_links_dedupes_and_reparents_children(self):
        i1, i2, i3 = self.add_item("a.png"), self.add_item("b.png"), self.add_item("c.png")
        src = self.add_tag("来源", color="#111111")
        dst = self.add_tag("目标", color="#222222")
        child = self.add_tag("子级", parent=src)
        self.link(i1, src)
        self.link(i2, src)
        self.link(i2, dst)
        before = self.snapshot()
        preview = self.lib.tag_merge(src, dst, dry_run=True)
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(preview["affected"], 2)
        self.assertEqual(before, self.snapshot())
        result = self.lib.tag_merge(src, dst)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["merged"], 1)
        self.assertIsNone(self.tag_row(src))
        self.assertEqual(self.tag_row(dst)["color"], "#222222")
        self.assertEqual(self.tag_row(child)["parent_id"], dst)
        self.assertEqual(self.tag_links(), sorted([(i1, dst), (i2, dst)]))

    def test_merge_rejects_same_missing_and_descendant_target(self):
        src = self.add_tag("来源")
        child = self.add_tag("子级", parent=src)
        self.assertFalse(self.lib.tag_merge(src, src)["ok"])
        self.assertFalse(self.lib.tag_merge(src, 99999)["ok"])
        result = self.lib.tag_merge(src, child)
        self.assertFalse(result["ok"])
        self.assertIn("环", result["msg"])
        self.assertIsNotNone(self.tag_row(src))
        self.assertEqual(self.tag_row(child)["parent_id"], src)

    def test_missing_tag_ids_are_rejected(self):
        src = self.add_tag("来源")
        self.assertFalse(self.lib.tag_merge(0, src)["ok"])
        self.assertFalse(self.lib.tag_merge("x", src)["ok"])


class CleanupTests(TagCase):
    def test_cleanup_rejects_used_or_parent_whole_batch(self):
        item = self.add_item("a.png")
        used = self.add_tag("在用")
        free = self.add_tag("未用")
        parent = self.add_tag("父级")
        self.add_tag("子级", parent=parent)
        self.link(item, used)
        for batch in ([free, used], [free, parent]):
            result = self.lib.tag_cleanup(batch)
            self.assertFalse(result["ok"], batch)
            self.assertIsNotNone(self.tag_row(free), batch)
        self.assertIsNotNone(self.tag_row(used))
        self.assertIsNotNone(self.tag_row(parent))

    def test_cleanup_dry_run_and_delete(self):
        free = self.add_tag("未用")
        before = self.snapshot()
        preview = self.lib.tag_cleanup([free], dry_run=True)
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(preview["purged"], 1)
        self.assertEqual(before, self.snapshot())
        result = self.lib.tag_cleanup([free])
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["purged"], 1)
        self.assertIsNone(self.tag_row(free))

    def test_cleanup_ignores_orphan_links(self):
        orphan = self.add_tag("孤儿关联")
        self.link(999999, orphan)
        result = self.lib.tag_cleanup([orphan])
        self.assertFalse(result["ok"])                   # usage>0，保守拒绝
        self.assertIsNotNone(self.tag_row(orphan))


class ApiGateTests(TagCase):
    def api(self):
        a = webui.Api.__new__(webui.Api)
        a.media_lib = None
        p = patch.object(webui.Api, "_media_lib", return_value=self.lib)
        p.start()
        self.addCleanup(p.stop)
        return a

    def test_health_merge_preview_confirm_and_cleanup(self):
        item = self.add_item("a.png")
        src = self.add_tag("来源")
        dst = self.add_tag("目标")
        free = self.add_tag("未用")
        self.link(item, src)
        api = self.api()
        self.assertTrue(api.lib_tag_health()["ok"])

        preview = api.lib_tag_merge(src, dst, False)
        self.assertTrue(preview["ok"], preview)
        self.assertTrue(preview["need_confirm"])
        self.assertIsNotNone(self.tag_row(src))
        done = api.lib_tag_merge(src, dst, True)
        self.assertTrue(done["ok"], done)
        self.assertIsNone(self.tag_row(src))
        self.assertIn((item, dst), self.tag_links())

        preview = api.lib_tag_cleanup(json.dumps([free]), False)
        self.assertTrue(preview["need_confirm"])
        self.assertIsNotNone(self.tag_row(free))
        done = api.lib_tag_cleanup(json.dumps([free]), True)
        self.assertTrue(done["ok"], done)
        self.assertIsNone(self.tag_row(free))

    def test_bad_ids_are_rejected(self):
        api = self.api()
        for payload in ("not-json", "{}", "[]", "[0]", '["x"]'):
            self.assertFalse(api.lib_tag_cleanup(payload, True)["ok"], payload)
        self.assertFalse(api.lib_tag_merge("x", 1, True)["ok"])


if __name__ == "__main__":
    unittest.main()
