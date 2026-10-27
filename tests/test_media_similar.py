# -*- coding: utf-8 -*-
"""媒体库以图找相似：dHash 排序、阈值分档、缓存复用与只读 API。"""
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
import media_duplicates
import media_library
import webui


def make_image(path, kind="diag", size=(64, 64)):
    from PIL import Image, ImageDraw
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    if kind == "diag":
        for i in range(0, size[0], 8):
            draw.line([(i, 0), (0, i)], fill="black", width=3)
    elif kind == "circle":
        draw.ellipse([8, 8, size[0] - 8, size[1] - 8], fill="black")
    else:
        raise ValueError(kind)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(str(path))


def row_for(path, item_id=0):
    stat = os.stat(str(path))
    return {"id": item_id, "path": str(path), "filename": os.path.basename(str(path)),
            "relpath": os.path.basename(str(path)), "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns, "mtime": int(stat.st_mtime),
            "width": 0, "height": 0, "starred": False}


def cache_entry(path, dhash):
    stat = os.stat(str(path))
    return {"path": str(path), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            "width": 64, "height": 64, "dhash": dhash, "algo": media_duplicates.ALGO,
            "at": 1}


class SimilarTests(unittest.TestCase):
    def test_real_images_rank_near_variants_and_exclude_self(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            make_image(base / "diag.png")
            from PIL import Image
            source = Image.open(str(base / "diag.png"))
            source.resize((32, 32)).save(str(base / "small.png"))
            Image.open(str(base / "diag.png")).save(str(base / "recode.jpg"), quality=85)
            make_image(base / "circle.png", "circle")
            rows = [row_for(base / name, index + 1) for index, name in enumerate(
                ("diag.png", "small.png", "recode.jpg", "circle.png"))]
            out = media_duplicates.similar(rows, {}, target_id=1, limit=20)
            self.assertTrue(out["ok"], out)
            self.assertEqual(out["target"]["id"], 1)
            ids = [item["id"] for item in out["matches"]]
            self.assertNotIn(1, ids)
            self.assertIn(2, ids)
            self.assertIn(3, ids)
            self.assertNotIn(4, ids)
            distances = [item["distance"] for item in out["matches"]]
            self.assertEqual(distances, sorted(distances))
            self.assertTrue(all(item["level"] in ("very_close", "close")
                                for item in out["matches"]))
            self.assertEqual(out["totals"]["computed"], 4)
            self.assertEqual(set(out["cache_updates"]), {
                media_duplicates.norm_path(str(base / name))
                for name in ("diag.png", "small.png", "recode.jpg", "circle.png")})

    def test_cache_is_reused_and_not_mutated(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            files = []
            for index in range(3):
                path = base / ("p%d.png" % index)
                path.write_bytes(b"x%d" % index)
                files.append(path)
            rows = [row_for(path, index + 1) for index, path in enumerate(files)]
            cache = {media_duplicates.norm_path(str(path)): cache_entry(path, "0" * 16)
                     for path in files}
            snapshot = json.dumps(cache, sort_keys=True)
            with patch.object(media_duplicates, "dhash_file",
                              side_effect=AssertionError("不应重算")):
                out = media_duplicates.similar(rows, cache, target_id=1)
            self.assertTrue(out["ok"])
            self.assertEqual(out["totals"]["computed"], 0)
            self.assertEqual(out["totals"]["reused"], 3)
            self.assertEqual(out["cache_updates"], {})
            self.assertEqual(json.dumps(cache, sort_keys=True), snapshot)

    def test_distance_levels_and_far_exclusion(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            target = base / "target.png"
            target.write_bytes(b"t")
            rows = [row_for(target, 1)]
            cache = {media_duplicates.norm_path(str(target)): cache_entry(target, "0" * 16)}
            for index, digest in enumerate(("0" * 15 + "1", "0" * 13 + "1ff",
                                            "0" * 11 + "1ffff"), 2):
                path = base / ("p%d.png" % index)
                path.write_bytes(b"p%d" % index)
                rows.append(row_for(path, index))
                cache[media_duplicates.norm_path(str(path))] = cache_entry(path, digest)
            out = media_duplicates.similar(rows, cache, target_id=1)
            levels = {item["id"]: (item["distance"], item["level"]) for item in out["matches"]}
            self.assertEqual(levels[2], (1, "very_close"))
            self.assertEqual(levels[3], (9, "close"))
            self.assertNotIn(4, levels)                      # 17 位 > 16，排除

    def test_limit_is_capped(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            target = base / "target.png"
            target.write_bytes(b"t")
            rows = [row_for(target, 1)]
            cache = {media_duplicates.norm_path(str(target)): cache_entry(target, "0" * 16)}
            many = []
            for index in range(60):
                path = base / ("m%02d.png" % index)
                path.write_bytes(b"m%d" % index)
                many.append(row_for(path, 10 + index))
                cache[media_duplicates.norm_path(str(path))] = cache_entry(path, "0" * 15 + "1")
            out = media_duplicates.similar([rows[0]] + many, cache, target_id=1, limit=99)
            self.assertEqual(out["totals"]["matches"], 60)
            self.assertEqual(len(out["matches"]), media_duplicates.MAX_SIMILAR_LIMIT)
            self.assertTrue(out["truncated"]["matches"])

    def test_budget_stops_hashing_and_reports_coverage(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            files = []
            for index in range(3):
                path = base / ("p%d.png" % index)
                path.write_bytes(b"x")
                files.append(path)
            rows = [row_for(path, index + 1) for index, path in enumerate(files)]
            cache = {media_duplicates.norm_path(str(files[0])): cache_entry(files[0], "0" * 16)}
            out = media_duplicates.similar(rows, cache, target_id=1, max_seconds=0)
            self.assertTrue(out["ok"])
            self.assertEqual(out["totals"]["computed"], 0)
            self.assertEqual(out["totals"]["unhashed"], 2)
            self.assertTrue(out["truncated"]["budget"])
            self.assertTrue(any("未生成指纹" in warning for warning in out["warnings"]))

    def test_target_errors(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            ok = base / "ok.png"
            make_image(ok)
            bad = base / "bad.png"
            bad.write_bytes(b"not an image")
            out = media_duplicates.similar([row_for(ok, 1)], {}, target_id=2)
            self.assertFalse(out["ok"])
            self.assertIn("不在当前资源范围内", out["msg"])
            out = media_duplicates.similar([row_for(bad, 1)], {}, target_id=1)
            self.assertFalse(out["ok"])
            self.assertIn("无法生成指纹", out["msg"])


class ApiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.app_dir = self.base / "app"
        self.app_dir.mkdir()
        self.root = self.base / "media"
        self.root.mkdir()
        self.outside = self.base / "outside"
        self.outside.mkdir()
        self.patch = patch.object(config, "APP_DIR", str(self.app_dir))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self._tmp.cleanup)
        self.lib = media_library.MediaLibrary()
        self.lib.stats()

    def add(self, path, kind="image"):
        stat = os.stat(str(path))
        rel = os.path.basename(str(path))
        payload = {
            "path": str(path), "root_id": "r1", "relpath": rel, "dir_path": "",
            "filename": rel, "ext": os.path.splitext(rel)[1].lower(), "kind": kind,
            "size": stat.st_size, "mtime": stat.st_mtime, "meta_mtime": stat.st_mtime,
            "added_at": stat.st_mtime, "missing_since": None,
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

    def api(self):
        api = webui.Api.__new__(webui.Api)
        api.cfg = {"media_roots": [str(self.root)]}
        patcher = patch.object(webui.Api, "_media_lib", return_value=self.lib)
        patcher.start()
        self.addCleanup(patcher.stop)
        return api

    def test_api_matches_only_within_roots_and_writes_only_cache(self):
        from PIL import Image
        make_image(self.root / "diag.png")
        Image.open(str(self.root / "diag.png")).resize((32, 32)).save(
            str(self.root / "small.png"))
        make_image(self.outside / "copy.png")
        target_id = self.add(self.root / "diag.png")
        small_id = self.add(self.root / "small.png")
        outside_id = self.add(self.outside / "copy.png")
        before = {path: (path.read_bytes(), os.stat(str(path)).st_mtime_ns)
                  for path in (self.root / "diag.png", self.root / "small.png",
                               self.outside / "copy.png")}
        out = self.api().lib_similar(target_id, 20)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["target"]["id"], target_id)
        ids = [item["id"] for item in out["matches"]]
        self.assertIn(small_id, ids)
        self.assertNotIn(outside_id, ids)
        self.assertTrue((self.app_dir / "media_dup_index.json").is_file())
        after = {path: (path.read_bytes(), os.stat(str(path)).st_mtime_ns) for path in before}
        self.assertEqual(before, after)
        self.assertEqual(json.loads((self.app_dir / "media_dup_index.json").read_text(
            encoding="utf-8"))["algo"], media_duplicates.ALGO)

    def test_api_rejects_non_image_and_unknown(self):
        out = self.api().lib_similar(999)
        self.assertFalse(out["ok"])
        path = self.root / "v.mp4"
        path.write_bytes(b"v")
        video_id = self.add(path, kind="video")
        out = self.api().lib_similar(video_id)
        self.assertFalse(out["ok"])
        self.assertIn("只能对资源库里的图片", out["msg"])


if __name__ == "__main__":
    unittest.main()
