# -*- coding: utf-8 -*-
"""资源库手动合集：schema v3、CRUD、筛选、清理/重连同步与只读 API。"""
import contextlib
import os
import sqlite3
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import media_library
import smart_albums
import webui


def make_file(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.app_dir = self.base / "app"
        self.app_dir.mkdir()
        self.root = self.base / "media"
        self.root.mkdir()
        patcher = patch.object(media_library.config, "APP_DIR", str(self.app_dir))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._tmp.cleanup)
        self.lib = media_library.MediaLibrary()
        self.lib.stats()

    def add(self, name="a.png", missing=False, size=None, relpath=None):
        path = self.root / name
        if not missing:
            make_file(path, b"x" * (size if size is not None else 10))
        stat_size = size if size is not None else 10
        payload = {
            "path": str(path), "root_id": "r1",
            "relpath": relpath or name, "dir_path": "",
            "filename": os.path.basename(str(path)), "ext": os.path.splitext(name)[1].lower(),
            "kind": "image", "size": stat_size, "mtime": 100.0, "meta_mtime": 100.0,
            "added_at": 100.0, "missing_since": 100.0 if missing else None,
            "checkpoint": "", "loras_json": "[]", "models_json": "[]",
            "width": 64, "height": 64, "duration": None, "seed": None, "steps": None,
            "cfg": None, "sampler": "", "scheduler": "", "fps": None, "prompt": "",
            "negative": "", "search_text": "", "has_meta": 0, "meta_source": "",
            "starred": 0, "has_poster": 0, "extra_json": "{}",
        }
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            cur = conn.execute(media_library._INSERT_ITEM_SQL, payload)
            conn.commit()
            return int(cur.lastrowid)


class SchemaTests(Base):
    def test_v2_database_gets_collection_tables_without_losing_items(self):
        item_id = self.add("keep.png")
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            conn.execute("DROP TABLE collection_items")
            conn.execute("DROP TABLE collections")
            conn.execute("PRAGMA user_version = 2")
            conn.commit()
        fresh = media_library.MediaLibrary()
        stats = fresh.stats()
        self.assertEqual(stats["total"], 1)
        with contextlib.closing(sqlite3.connect(fresh.path)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 3)
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            self.assertIn("collections", tables)
            self.assertIn("collection_items", tables)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM items").fetchone()[0], 1)
        self.assertIsNotNone(fresh.get_item(item_id))


class CrudTests(Base):
    def test_create_rename_unique_and_validation(self):
        out = self.lib.collection_save("夜景")
        self.assertTrue(out["ok"])
        first = out["id"]
        self.assertEqual(out["name"], "夜景")
        self.assertEqual(self.lib.collection_save("NIGHT")["ok"], True)
        dup = self.lib.collection_save("night")
        self.assertFalse(dup["ok"])
        self.assertIn("同名", dup["msg"])
        renamed = self.lib.collection_save("  城市  ", first)
        self.assertTrue(renamed["ok"])
        self.assertEqual(renamed["name"], "城市")
        self.assertFalse(self.lib.collection_save("", first)["ok"])
        self.assertFalse(self.lib.collection_save("x" * 41, first)["ok"])
        listing = self.lib.collections()
        self.assertEqual(len(listing["items"]), 2)

    def test_collection_cap(self):
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            for index in range(media_library.MAX_COLLECTIONS):
                conn.execute("INSERT INTO collections(name, created_at, updated_at) "
                             "VALUES(?, 1, 1)", ("c%d" % index,))
            conn.commit()
        out = self.lib.collection_save("第 101 个")
        self.assertFalse(out["ok"])
        self.assertIn("上限", out["msg"])

    def test_add_remove_idempotent_and_missing_rejected(self):
        cid = self.lib.collection_save("合集")["id"]
        first = self.add("a.png")
        second = self.add("b.png")
        missing = self.add("gone.png", missing=True)
        out = self.lib.collection_add(cid, [first, second, missing, first])
        self.assertTrue(out["ok"])
        self.assertEqual(out["added"], 2)
        self.assertEqual(len(out["rejected"]), 1)
        self.assertEqual(out["rejected"][0]["id"], missing)
        again = self.lib.collection_add(cid, [first, second])
        self.assertEqual(again["added"], 0)
        self.assertEqual(again["existing"], 2)
        removed = self.lib.collection_remove(cid, [first])
        self.assertEqual(removed["removed"], 1)
        self.assertEqual(self.lib.collections()["items"][0]["count"], 1)
        # 缺失条目即使被绕过 API 写入关联，也不计入合集计数
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            conn.execute("INSERT INTO collection_items(collection_id, item_id, added_at) "
                         "VALUES(?, ?, 1)", (cid, missing))
            conn.commit()
        self.assertEqual(self.lib.collections()["items"][0]["count"], 1)

    def test_add_batch_limit(self):
        cid = self.lib.collection_save("合集")["id"]
        out = self.lib.collection_add(cid, list(range(1, media_library.COLLECTION_BATCH_MAX + 2)))
        self.assertFalse(out["ok"])
        self.assertIn("单次最多", out["msg"])

    def test_delete_removes_links_only(self):
        cid = self.lib.collection_save("合集")["id"]
        item_id = self.add("a.png")
        self.lib.collection_add(cid, [item_id])
        out = self.lib.collection_delete(cid)
        self.assertTrue(out["ok"])
        self.assertEqual(out["items_removed"], 1)
        self.assertIsNotNone(self.lib.get_item(item_id))
        self.assertEqual(self.lib.collections()["items"], [])
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM collection_items").fetchone()[0], 0)


class FilterTests(Base):
    def test_collection_filter_and_cross_dimension_and(self):
        one = self.add("one.png")
        two = self.add("two.png")
        three = self.add("three.png")
        cid = self.lib.collection_save("合集")["id"]
        self.lib.collection_add(cid, [one, three])
        out = self.lib.list_items({"collection_ids": [cid], "limit": 10})
        self.assertEqual(sorted(item["id"] for item in out["items"]), [one, three])
        out = self.lib.list_items({"collection_ids": [cid], "kind": "image", "limit": 10})
        self.assertEqual(out["total"], 2)
        out = self.lib.list_items({"collection_ids": [cid], "starred": True, "limit": 10})
        self.assertEqual(out["total"], 0)
        self.lib.set_star(two, True)
        other = self.lib.collection_save("另一组")["id"]
        self.lib.collection_add(other, [two])
        union = self.lib.list_items({"collection_ids": [cid, other], "limit": 10})
        self.assertEqual(sorted(item["id"] for item in union["items"]), sorted([one, two, three]))

    def test_missing_rows_are_excluded_by_filter(self):
        live = self.add("live.png")
        gone = self.add("gone.png", missing=True)
        cid = self.lib.collection_save("合集")["id"]
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            conn.executemany("INSERT INTO collection_items(collection_id, item_id, added_at) "
                             "VALUES(?, ?, 1)", [(cid, live), (cid, gone)])
            conn.commit()
        out = self.lib.list_items({"collection_ids": [cid], "limit": 10})
        self.assertEqual([item["id"] for item in out["items"]], [live])


class CleanupTests(Base):
    def test_purge_removes_collection_links(self):
        gone = self.add("gone.png", missing=True)
        cid = self.lib.collection_save("合集")["id"]
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            conn.execute("INSERT INTO collection_items(collection_id, item_id, added_at) "
                         "VALUES(?, ?, 1)", (cid, gone))
            conn.commit()
        out = self.lib.missing_purge([gone])
        self.assertTrue(out["ok"])
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM collection_items").fetchone()[0], 0)

    def test_relink_copies_collection_links(self):
        old = self.add("old.png", missing=True, size=10, relpath="x.png")
        new = self.add("new.png", size=10, relpath="x.png")
        cid = self.lib.collection_save("合集")["id"]
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            conn.execute("INSERT INTO collection_items(collection_id, item_id, added_at) "
                         "VALUES(?, ?, 1)", (cid, old))
            conn.commit()
        out = self.lib.missing_relink([old], dry_run=False)
        self.assertTrue(out["ok"], out)
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            rows = conn.execute("SELECT item_id FROM collection_items WHERE collection_id = ?",
                                (cid,)).fetchall()
        self.assertEqual([row[0] for row in rows], [new])
        self.assertEqual(self.lib.collections()["items"][0]["count"], 1)


class SmartAlbumTests(unittest.TestCase):
    def test_collection_ids_are_whitelisted_and_first_kept(self):
        clean, warnings = smart_albums.normalize_filters({
            "collection_ids": [3, 0, "x", 5], "kind": "image"})
        self.assertEqual(clean["collection_ids"], [3])
        self.assertEqual(clean["kind"], "image")
        self.assertTrue(any("合集" in warning for warning in warnings))
        clean, _ = smart_albums.normalize_filters({"collection_ids": ["bad"]})
        self.assertNotIn("collection_ids", clean)


class ApiTests(Base):
    def api(self):
        api = webui.Api.__new__(webui.Api)
        api.cfg = {}
        patcher = patch.object(webui.Api, "_media_lib", return_value=self.lib)
        patcher.start()
        self.addCleanup(patcher.stop)
        return api

    def test_api_previews_then_writes(self):
        api = self.api()
        item_id = self.add("a.png")
        created = api.lib_collection_save("合集")
        self.assertTrue(created["ok"])
        cid = created["id"]
        preview = api.lib_collection_add(cid, "[%d]" % item_id, False)
        self.assertTrue(preview["ok"])
        self.assertTrue(preview["need_confirm"])
        self.assertEqual(self.lib.collections()["items"][0]["count"], 0)
        added = api.lib_collection_add(cid, "[%d]" % item_id, True)
        self.assertEqual(added["added"], 1)
        listing = api.lib_collections()
        self.assertTrue(listing["ok"])
        self.assertEqual(listing["items"][0]["count"], 1)
        deleted = api.lib_collection_delete(cid, False)
        self.assertTrue(deleted["need_confirm"])
        self.assertEqual(len(api.lib_collections()["items"]), 1)
        done = api.lib_collection_delete(cid, True)
        self.assertTrue(done["ok"])
        self.assertEqual(api.lib_collections()["items"], [])

    def test_api_rejects_bad_inputs(self):
        api = self.api()
        self.assertFalse(api.lib_collection_save("")["ok"])
        self.assertFalse(api.lib_collection_add(999, "[1]", True)["ok"])
        self.assertFalse(api.lib_collection_add(1, "[]", True)["ok"])
        self.assertFalse(api.lib_collection_delete(999, True)["ok"])


if __name__ == "__main__":
    unittest.main()
