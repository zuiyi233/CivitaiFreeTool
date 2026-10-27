# -*- coding: utf-8 -*-
"""标签层级编辑：只读影响预览、同名合并、环回落、层级树数据与 API。"""
import contextlib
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


class HierarchyCase(unittest.TestCase):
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
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        self.addCleanup(self._tmp.cleanup)
        self.lib = media_library.MediaLibrary()
        self.lib.stats()

    def connect(self):
        return contextlib.closing(sqlite3.connect(self.lib.path))

    def add_item(self, rel):
        path = Path(self.root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"payload")
        item = {
            "path": str(path), "root_id": "r1", "relpath": rel, "dir_path": "",
            "filename": os.path.basename(rel), "ext": os.path.splitext(rel)[1].lower(),
            "kind": "image", "size": 7, "mtime": 100.0, "meta_mtime": 100.0,
            "added_at": 100.0, "missing_since": None,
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

    def add_tag(self, name, parent=None, color=""):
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

    def snapshot(self):
        with self.connect() as conn:
            tags = [tuple(r) for r in conn.execute(
                "SELECT id, name, color, parent_id FROM tags ORDER BY id")]
            links = [tuple(r) for r in conn.execute(
                "SELECT item_id, tag_id FROM item_tags ORDER BY item_id, tag_id")]
        return tags, links

    def tag(self, tag_id):
        with self.connect() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM tags WHERE id = ?", (tag_id,)).fetchone()
            return dict(row) if row is not None else None


class PreviewTests(HierarchyCase):
    def test_preview_is_read_only_and_reports_changes(self):
        one = self.add_item("a.png")
        tag = self.add_tag("夜景", color="#123456")
        self.link(one, tag)
        before = self.snapshot()
        preview = self.lib.tag_edit_preview(tag, "夜景 2026", "#abcdef", -1)
        self.assertTrue(preview["ok"])
        self.assertTrue(preview["changes"]["name"])
        self.assertTrue(preview["changes"]["color"])
        self.assertFalse(preview["changes"]["parent"])
        self.assertEqual(preview["usage"], 1)
        self.assertEqual(preview["visible_count"], 1)
        self.assertFalse(preview["would_merge"])
        self.assertEqual(before, self.snapshot())

    def test_merge_preview_counts_moved_and_deduped_links(self):
        i1 = self.add_item("a.png")
        i2 = self.add_item("b.png")
        i3 = self.add_item("c.png")
        target = self.add_tag("夜景")
        source = self.add_tag("night")
        child = self.add_tag("子级", parent=source)
        self.link(i1, source)
        self.link(i2, source)
        self.link(i2, target)
        self.link(i3, target)
        before = self.snapshot()
        preview = self.lib.tag_edit_preview(source, "夜景", "", -1)
        self.assertTrue(preview["would_merge"])
        self.assertEqual(preview["merge_target"]["id"], target)
        self.assertEqual(preview["usage"], 2)
        self.assertEqual(preview["links_moved"], 1)
        self.assertEqual(preview["deduped"], 1)
        self.assertEqual(preview["children"], 1)
        self.assertEqual(preview["children_moved"], 1)
        self.assertTrue(any("合并" in w for w in preview["warnings"]))
        self.assertEqual(before, self.snapshot())
        self.assertIsNotNone(self.tag(child))

    def test_cycle_resets_to_root_and_parent_missing_rejected(self):
        parent = self.add_tag("父")
        child = self.add_tag("子", parent=parent)
        preview = self.lib.tag_edit_preview(parent, "父", "", child)
        self.assertTrue(preview["ok"])
        self.assertTrue(preview["cycle_reset"])
        self.assertIsNone(preview["parent_id"])
        self.assertTrue(any("环" in w for w in preview["warnings"]))
        bad = self.lib.tag_edit_preview(parent, "父", "", 999999)
        self.assertFalse(bad["ok"])
        empty = self.lib.tag_edit_preview(parent, "   ", "", -1)
        self.assertFalse(empty["ok"])

    def test_duplicate_hint_is_casefold_sibling_only(self):
        a = self.add_tag("Night")
        b = self.add_tag("night")
        other = self.add_tag("NIGHT ", parent=b)
        preview = self.lib.tag_edit_preview(b, "NIGHT", "", -1)
        self.assertTrue(preview["ok"])
        self.assertEqual([h["id"] for h in preview["duplicate_hints"]], [a])
        preview2 = self.lib.tag_edit_preview(other, "NIGHT", "", b)
        self.assertEqual(preview2["duplicate_hints"], [])

    def test_preview_matches_actual_save_merge(self):
        i1 = self.add_item("a.png")
        i2 = self.add_item("b.png")
        target = self.add_tag("夜景")
        source = self.add_tag("night")
        child = self.add_tag("子级", parent=source)
        self.link(i1, source)
        self.link(i2, source)
        self.link(i2, target)
        preview = self.lib.tag_edit_preview(source, "夜景", "", -1)
        saved = self.lib.save_tag(source, "夜景", "", -1)
        self.assertEqual(saved, target)
        self.assertEqual(preview["merge_target"]["id"], saved)
        self.assertIsNone(self.tag(source))
        self.assertEqual(self.tag(child)["parent_id"], target)
        with self.connect() as conn:
            moved = conn.execute("SELECT COUNT(*) FROM item_tags WHERE tag_id = ?",
                                 (target,)).fetchone()[0]
        self.assertEqual(moved, 2)

    def test_delete_tag_reparents_children_to_root(self):
        parent = self.add_tag("父")
        child = self.add_tag("子", parent=parent)
        self.assertTrue(self.lib.delete_tag(parent))
        self.assertIsNone(self.tag(child)["parent_id"])


class HealthTreeTests(HierarchyCase):
    def test_tag_health_includes_flat_tree_with_counts(self):
        one = self.add_item("a.png")
        parent = self.add_tag("父")
        child = self.add_tag("子", parent=parent)
        self.link(one, child)
        report = self.lib.tag_health()
        tags = {item["id"]: item for item in report["tags"]}
        self.assertEqual(set(tags), {parent, child})
        self.assertEqual(tags[parent]["children"], 1)
        self.assertEqual(tags[child]["count"], 1)
        self.assertEqual(tags[child]["visible_count"], 1)
        self.assertFalse(report["truncated"]["tags"])

    def test_api_preview_is_read_only(self):
        one = self.add_item("a.png")
        tag = self.add_tag("夜景")
        self.link(one, tag)
        before = self.snapshot()
        api = webui.Api.__new__(webui.Api)
        patcher = patch.object(webui.Api, "_media_lib", return_value=self.lib)
        patcher.start()
        self.addCleanup(patcher.stop)
        preview = api.lib_tag_edit_preview(tag, "夜景 2026", "", -1)
        self.assertTrue(preview["ok"])
        self.assertEqual(before, self.snapshot())
        missing = api.lib_tag_edit_preview(999999, "x", "", -1)
        self.assertFalse(missing["ok"])


if __name__ == "__main__":
    unittest.main()
