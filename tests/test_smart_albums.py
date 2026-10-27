# -*- coding: utf-8 -*-
"""智能相册：筛选规范化、预览/确认、同名覆盖、损坏降级与只读计数。"""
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
import smart_albums
import webui


class NormalizeTests(unittest.TestCase):
    def test_keeps_known_filters_and_drops_unknown(self):
        clean, warnings = smart_albums.normalize_filters({
            "kind": "image", "q": "  夜景  ", "starred": "true", "no_meta": 1,
            "sort": "size_desc", "group_by": "date", "unknown": 1,
            "sizes": ["512x768", "bad", "512x768"],
            "duration_min": "1.5", "duration_max": 9,
            "samplers": ["euler"], "schedulers": ["normal"],
        })
        self.assertEqual(clean["kind"], "image")
        self.assertEqual(clean["q"], "夜景")
        self.assertTrue(clean["starred"])
        self.assertTrue(clean["no_meta"])
        self.assertEqual(clean["sort"], "size_desc")
        self.assertEqual(clean["group_by"], "date")
        self.assertEqual(clean["sizes"], ["512x768"])
        self.assertEqual(clean["duration_min"], 1.5)
        self.assertEqual(clean["duration_max"], 9.0)
        self.assertNotIn("unknown", clean)
        self.assertTrue(any("不支持的筛选键" in w for w in warnings))
        self.assertTrue(any("尺寸" in w for w in warnings))

    def test_dirs_must_be_relative_and_single_value_filters_truncated(self):
        clean, warnings = smart_albums.normalize_filters({
            "dirs": ["sub\\2026", "/abs", "C:\\out", "../up", "ok"],
            "checkpoints": ["a", "b"], "loras": ["l1", "l2"], "tag_ids": [1, 2],
        })
        self.assertEqual(clean["dirs"], ["sub/2026", "ok"])
        self.assertEqual(clean["checkpoints"], ["a"])
        self.assertEqual(clean["loras"], ["l1"])
        self.assertEqual(clean["tag_ids"], [1])
        self.assertEqual(sum("不安全的文件夹" in w for w in warnings), 3)
        self.assertTrue(any("底模" in w for w in warnings))
        self.assertTrue(any("标签" in w for w in warnings))

    def test_invalid_sort_and_durations_ignored(self):
        clean, warnings = smart_albums.normalize_filters({
            "sort": "raw sql", "group_by": "nope",
            "duration_min": -1, "duration_max": -2,
        })
        self.assertNotIn("sort", clean)
        self.assertNotIn("group_by", clean)
        self.assertNotIn("duration_min", clean)
        self.assertNotIn("duration_max", clean)
        self.assertTrue(any("时长下限" in w for w in warnings))
        clean, warnings = smart_albums.normalize_filters(
            {"duration_min": 10, "duration_max": 2})
        self.assertNotIn("duration_min", clean)
        self.assertNotIn("duration_max", clean)
        self.assertTrue(any("大于上限" in w for w in warnings))

    def test_non_object_filters_degrade(self):
        clean, warnings = smart_albums.normalize_filters(["x"])
        self.assertEqual(clean, {})
        self.assertTrue(warnings)


class FileTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.path = str(Path(self._tmp.name) / "smart_albums.json")

    def tearDown(self):
        self._tmp.cleanup()

    def test_save_preview_then_create_and_overwrite(self):
        preview = smart_albums.save_album(
            self.path, "夜景", {"kind": "image", "q": "夜景"}, dry_run=True)
        self.assertTrue(preview["ok"])
        self.assertTrue(preview["need_confirm"])
        self.assertEqual(preview["action"], "create")
        self.assertFalse(os.path.exists(self.path))

        created = smart_albums.save_album(
            self.path, "夜景", {"kind": "image", "q": "夜景"}, now=100)
        self.assertTrue(created["ok"])
        self.assertTrue(created["saved"])
        with open(self.path, encoding="utf-8") as handle:
            raw = json.load(handle)
        self.assertEqual(raw["version"], 1)
        self.assertEqual(raw["albums"][0]["created_at"], 100)

        overwrite = smart_albums.save_album(
            self.path, "夜景", {"kind": "video"}, dry_run=True, now=200)
        self.assertEqual(overwrite["action"], "overwrite")
        saved = smart_albums.save_album(
            self.path, "夜景", {"kind": "video"}, now=200)
        self.assertTrue(saved["ok"])
        with open(self.path, encoding="utf-8") as handle:
            raw = json.load(handle)
        self.assertEqual(len(raw["albums"]), 1)
        self.assertEqual(raw["albums"][0]["created_at"], 100)
        self.assertEqual(raw["albums"][0]["updated_at"], 200)
        self.assertEqual(raw["albums"][0]["filters"]["kind"], "video")

    def test_name_validation_and_casefold_uniqueness(self):
        self.assertFalse(smart_albums.save_album(self.path, " ", {})["ok"])
        self.assertFalse(smart_albums.save_album(self.path, "x" * 41, {})["ok"])
        first = smart_albums.save_album(self.path, "Night", {"kind": "image"}, now=1)
        second = smart_albums.save_album(self.path, "night", {"kind": "video"}, now=2)
        self.assertEqual(first["action"], "create")
        self.assertEqual(second["action"], "overwrite")
        listing = smart_albums.list_albums(self.path)
        self.assertEqual(len(listing["albums"]), 1)
        self.assertEqual(listing["albums"][0]["name"], "night")

    def test_list_counts_and_limit(self):
        for index in range(smart_albums.LIST_LIMIT + 2):
            smart_albums.save_album(self.path, "a%02d" % index,
                                    {"kind": "image"}, now=index)
        listing = smart_albums.list_albums(self.path, lambda filters: 7)
        self.assertEqual(len(listing["albums"]), smart_albums.LIST_LIMIT)
        self.assertTrue(listing["truncated"])
        self.assertEqual(listing["albums"][0]["count"], 7)
        listing = smart_albums.list_albums(self.path, lambda filters: 1 / 0)
        self.assertIsNone(listing["albums"][0]["count"])

    def test_delete_preview_and_missing(self):
        smart_albums.save_album(self.path, "夜景", {"kind": "image"}, now=1)
        preview = smart_albums.delete_album(self.path, "夜景", dry_run=True)
        self.assertTrue(preview["need_confirm"])
        self.assertTrue(os.path.exists(self.path))
        missing = smart_albums.delete_album(self.path, "不存在", dry_run=True)
        self.assertFalse(missing["ok"])
        done = smart_albums.delete_album(self.path, "夜景", dry_run=False)
        self.assertTrue(done["ok"])
        self.assertEqual(smart_albums.list_albums(self.path)["albums"], [])

    def test_corrupt_file_degrades_but_is_never_overwritten(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("{broken")
        listing = smart_albums.list_albums(self.path)
        self.assertEqual(listing["albums"], [])
        self.assertTrue(listing["corrupt"])
        self.assertTrue(listing["warnings"])
        before = open(self.path, "rb").read()
        save = smart_albums.save_album(self.path, "x", {"kind": "image"})
        delete = smart_albums.delete_album(self.path, "x")
        self.assertFalse(save["ok"])
        self.assertFalse(delete["ok"])
        self.assertEqual(before, open(self.path, "rb").read())

    def test_saved_file_has_no_absolute_paths_and_no_temp_leftovers(self):
        smart_albums.save_album(
            self.path, "夜景", {"dirs": ["sub/2026", "/abs", "C:\\out"]}, now=1)
        text = open(self.path, encoding="utf-8").read()
        self.assertNotIn("/abs", text)
        self.assertNotIn("C:\\\\out", text)
        self.assertIn("sub/2026", text)
        self.assertEqual([p for p in os.listdir(os.path.dirname(self.path))
                          if p.endswith(".tmp")], [])

    def test_album_limit(self):
        for index in range(smart_albums.MAX_ALBUMS):
            smart_albums.save_album(self.path, "a%03d" % index, {}, now=index)
        result = smart_albums.save_album(self.path, "overflow", {})
        self.assertFalse(result["ok"])
        self.assertTrue(any("上限" in w for w in [result["msg"]]))


class ApiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self.app_dir = base / "app"
        self.app_dir.mkdir()
        self.root = base / "out"
        self.root.mkdir()
        self.patch = patch.object(config, "APP_DIR", str(self.app_dir))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self._tmp.cleanup)
        self.lib = media_library.MediaLibrary()
        self.lib.stats()

    def add_item(self, rel, kind="image"):
        path = Path(self.root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"payload")
        item = {
            "path": str(path), "root_id": "r1", "relpath": rel, "dir_path": "",
            "filename": os.path.basename(rel), "ext": os.path.splitext(rel)[1].lower(),
            "kind": kind, "size": 7, "mtime": 100.0, "meta_mtime": 100.0,
            "added_at": 100.0, "missing_since": None,
            "checkpoint": "", "loras_json": "[]", "models_json": "[]",
            "width": None, "height": None, "duration": None, "seed": None, "steps": None,
            "cfg": None, "sampler": "", "scheduler": "", "fps": None, "prompt": "",
            "negative": "", "search_text": "", "has_meta": 0, "meta_source": "",
            "starred": 0, "has_poster": 0, "extra_json": "{}",
        }
        with contextlib.closing(sqlite3.connect(self.lib.path)) as conn:
            conn.execute(media_library._INSERT_ITEM_SQL, item)
            conn.commit()

    def api(self):
        api = webui.Api.__new__(webui.Api)
        patcher = patch.object(webui.Api, "_media_lib", return_value=self.lib)
        patcher.start()
        self.addCleanup(patcher.stop)
        return api

    def test_api_save_preview_confirm_list_delete(self):
        self.add_item("a.png")
        self.add_item("b.mp4", kind="video")
        api = self.api()
        preview = api.lib_smart_album_save("全部图片", json.dumps({"kind": "image"}), False)
        self.assertTrue(preview["ok"])
        self.assertTrue(preview["need_confirm"])
        self.assertFalse((self.app_dir / "smart_albums.json").exists())
        saved = api.lib_smart_album_save("全部图片", json.dumps({"kind": "image"}), True)
        self.assertTrue(saved["ok"])
        self.assertTrue((self.app_dir / "smart_albums.json").is_file())
        listing = api.lib_smart_albums()
        self.assertTrue(listing["ok"])
        self.assertEqual(listing["albums"][0]["count"], 1)
        bad = api.lib_smart_album_save("x", "{bad", True)
        self.assertFalse(bad["ok"])
        deleted = api.lib_smart_album_delete("全部图片", True)
        self.assertTrue(deleted["ok"])
        self.assertEqual(api.lib_smart_albums()["albums"], [])

    def test_api_corrupt_file_reports_warning(self):
        (self.app_dir / "smart_albums.json").write_text("{bad", encoding="utf-8")
        listing = self.api().lib_smart_albums()
        self.assertTrue(listing["ok"])
        self.assertEqual(listing["albums"], [])
        self.assertTrue(listing["corrupt"])


if __name__ == "__main__":
    unittest.main()
