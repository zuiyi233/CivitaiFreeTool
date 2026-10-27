# -*- coding: utf-8 -*-
"""媒体库近重复图片检测：dHash、缓存、分桶分组、keeper、只读 API。

所有图片都写到临时目录，无网络；API 用临时 APP_DIR 与临时资源根。
"""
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
    elif kind == "checker":
        for y in range(0, size[1], 16):
            for x in range(0, size[0], 16):
                if (x // 16 + y // 16) % 2 == 0:
                    draw.rectangle([x, y, x + 15, y + 15], fill="black")
    else:
        raise ValueError(kind)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(str(path))


def row_for(path, item_id=0, starred=False):
    stat = os.stat(str(path))
    return {"id": item_id, "path": str(path), "filename": os.path.basename(str(path)),
            "relpath": os.path.basename(str(path)), "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns, "mtime": int(stat.st_mtime),
            "width": 0, "height": 0, "starred": starred}


def item(dhash, path, size=100, width=64, height=64, mtime_ns=1, starred=False):
    return {"id": 0, "path": path, "key": path, "name": os.path.basename(path),
            "relpath": os.path.basename(path), "size": size, "mtime_ns": mtime_ns,
            "mtime": mtime_ns // 10 ** 9, "width": width, "height": height,
            "starred": starred, "dhash": dhash}


def partitions(items, threshold):
    components, _truncated, _checks = media_duplicates._pair_components(items, threshold)
    return {frozenset(c) for c in components if len(c) > 1}


def naive_partitions(items, threshold):
    parent = list(range(len(items)))

    def find(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            distance = bin(int(items[i]["dhash"], 16) ^ int(items[j]["dhash"], 16)).count("1")
            if distance <= threshold:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[rj] = ri
    groups = {}
    for index in range(len(items)):
        groups.setdefault(find(index), []).append(index)
    return {frozenset(c) for c in groups.values() if len(c) > 1}


class DHashTests(unittest.TestCase):
    def test_resize_and_reencode_close_but_different_images_far(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            make_image(base / "diag.png")
            from PIL import Image
            source = Image.open(str(base / "diag.png"))
            source.resize((32, 32)).save(str(base / "diag_small.png"))
            source.resize((48, 48)).save(str(base / "diag_48.png"))
            Image.open(str(base / "diag.png")).save(str(base / "diag.jpg"), quality=85)
            make_image(base / "circle.png", "circle")
            make_image(base / "checker.png", "checker")
            hashes = {}
            for name in ("diag.png", "diag_small.png", "diag_48.png", "diag.jpg",
                         "circle.png", "checker.png"):
                result = media_duplicates.dhash_file(str(base / name))
                self.assertTrue(result["ok"], name)
                hashes[name] = result["hash"]
            base_hash = int(hashes["diag.png"], 16)
            for name in ("diag_small.png", "diag_48.png", "diag.jpg"):
                distance = (base_hash ^ int(hashes[name], 16)).bit_count()
                self.assertLessEqual(distance, 8, name)
            for name in ("circle.png", "checker.png"):
                distance = (base_hash ^ int(hashes[name], 16)).bit_count()
                self.assertGreater(distance, 8, name)

    def test_small_image_and_unreadable_are_reported(self):
        with TemporaryDirectory() as td:
            small = Path(td) / "small.png"
            make_image(small, size=(10, 10))
            bad = Path(td) / "bad.png"
            bad.write_bytes(b"not an image")
            small_result = media_duplicates.dhash_file(str(small))
            bad_result = media_duplicates.dhash_file(str(bad))
            self.assertFalse(small_result["ok"])
            self.assertEqual(small_result["reason"], "small")
            self.assertFalse(bad_result["ok"])
            self.assertEqual(bad_result["reason"], "unreadable")


class CacheTests(unittest.TestCase):
    def test_roundtrip_corrupt_and_prune(self):
        with TemporaryDirectory() as td:
            path = Path(td) / "cache.json"
            entries = {
                "a": {"path": "A", "size": 1, "mtime_ns": 2, "dhash": "0123456789abcdef",
                      "algo": media_duplicates.ALGO, "at": 3},
                "b": {"path": "B", "size": 1, "mtime_ns": 2, "dhash": "fedcba9876543210",
                      "algo": media_duplicates.ALGO, "at": 4},
            }
            self.assertEqual(media_duplicates.save_cache(str(path), entries), [])
            loaded, warnings = media_duplicates.load_cache(str(path))
            self.assertEqual(warnings, [])
            self.assertEqual(set(loaded["entries"]), {"a", "b"})
            media_duplicates.save_cache(str(path), entries, {"a"})
            loaded, _ = media_duplicates.load_cache(str(path))
            self.assertEqual(set(loaded["entries"]), {"a"})

            path.write_text("{broken", encoding="utf-8")
            loaded, warnings = media_duplicates.load_cache(str(path))
            self.assertEqual(loaded["entries"], {})
            self.assertTrue(warnings)

            path.write_text(json.dumps({"version": 99, "entries": {}}), encoding="utf-8")
            loaded, warnings = media_duplicates.load_cache(str(path))
            self.assertEqual(loaded["entries"], {})
            self.assertTrue(warnings)

            path.write_text(json.dumps({"version": 1, "entries": {
                "x": {"path": "X", "size": 1, "mtime_ns": 1, "dhash": "zzzz",
                      "algo": media_duplicates.ALGO}}}), encoding="utf-8")
            loaded, _ = media_duplicates.load_cache(str(path))
            self.assertEqual(loaded["entries"], {})
            self.assertEqual([p for p in os.listdir(td) if p.endswith(".tmp")], [])


class PlanTests(unittest.TestCase):
    def test_groups_resized_variants_and_keeps_largest(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            make_image(base / "diag.png")
            from PIL import Image
            Image.open(str(base / "diag.png")).resize((32, 32)).save(
                str(base / "diag_small.png"))
            Image.open(str(base / "diag.png")).save(str(base / "diag.jpg"), quality=85)
            make_image(base / "circle.png", "circle")
            rows = [row_for(base / name) for name in
                    ("diag.png", "diag_small.png", "diag.jpg", "circle.png")]
            cache_before = {}
            result = media_duplicates.plan(rows, cache_before)
            self.assertTrue(result["ok"])
            self.assertEqual(len(result["groups"]), 1)
            group = result["groups"][0]
            self.assertEqual(group["count"], 3)
            self.assertEqual(group["keeper"]["width"], 64)
            self.assertEqual(group["keeper"]["height"], 64)
            self.assertIn(group["keeper"]["name"], ("diag.png", "diag.jpg"))
            self.assertEqual(group["keeper"]["keeper_reason"], "体积最大")
            self.assertGreater(group["wasted"], 0)
            self.assertEqual(result["totals"]["computed"], 4)
            self.assertEqual(result["totals"]["hashed"], 4)
            self.assertEqual(cache_before, {})
            self.assertEqual(len(result["cache_updates"]), 4)

    def test_cache_reuse_and_stale_size(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            make_image(base / "a.png")
            make_image(base / "b.png", "circle")
            rows = [row_for(base / "a.png"), row_for(base / "b.png")]
            first = media_duplicates.plan(rows, {})
            cache = first["cache_updates"]
            second = media_duplicates.plan(rows, cache)
            self.assertEqual(second["totals"]["computed"], 0)
            self.assertEqual(second["totals"]["reused"], 2)
            stale_rows = [dict(rows[0]), dict(rows[1])]
            stale_rows[0]["mtime_ns"] += 1
            third = media_duplicates.plan(stale_rows, cache)
            self.assertEqual(third["totals"]["computed"], 1)
            self.assertEqual(third["totals"]["reused"], 1)

    def test_refresh_budget_falls_back_to_old_cache(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            make_image(base / "a.png")
            make_image(base / "b.png", "circle")
            rows = [row_for(base / "a.png"), row_for(base / "b.png")]
            cache = media_duplicates.plan(rows, {})["cache_updates"]
            result = media_duplicates.plan(rows, cache, refresh=True, max_files=1,
                                           max_seconds=0)
            self.assertEqual(result["totals"]["computed"], 0)
            self.assertEqual(result["totals"]["reused"], 2)
            self.assertEqual(result["totals"]["unhashed"], 0)
            self.assertTrue(any("旧指纹" in w for w in result["warnings"]))

    def test_skips_missing_small_and_unreadable(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            make_image(base / "ok.png")
            make_image(base / "small.png", size=(10, 10))
            (base / "bad.png").write_bytes(b"broken")
            rows = [row_for(base / "ok.png"), row_for(base / "small.png"),
                    row_for(base / "bad.png"),
                    {"id": 99, "path": str(base / "gone.png"), "size": 10,
                     "mtime_ns": 1, "filename": "gone.png"}]
            result = media_duplicates.plan(rows, {})
            totals = result["totals"]
            self.assertEqual(totals["images"], 3)
            self.assertEqual(totals["skipped_missing"], 1)
            self.assertEqual(totals["skipped_small"], 1)
            self.assertEqual(totals["skipped_unreadable"], 1)
            self.assertEqual(totals["hashed"], 1)
            self.assertEqual(totals["unhashed"], 2)
            self.assertEqual(result["groups"], [])
            self.assertTrue(any("小于" in w for w in result["warnings"]))
            self.assertTrue(any("无法解码" in w for w in result["warnings"]))

    def test_max_files_and_budget_flags(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            rows = []
            for index in range(3):
                make_image(base / ("img%d.png" % index), "diag")
                rows.append(row_for(base / ("img%d.png" % index)))
            result = media_duplicates.plan(rows, {}, max_files=1)
            self.assertEqual(result["totals"]["computed"], 1)
            self.assertEqual(result["totals"]["unhashed"], 2)
            self.assertTrue(result["truncated"]["max_files"])
            result = media_duplicates.plan(rows, {}, max_seconds=0)
            self.assertEqual(result["totals"]["computed"], 0)
            self.assertTrue(result["truncated"]["hash_budget"])

    def test_banding_matches_bruteforce(self):
        import random
        rng = random.Random(20261027)
        items = [item("%016x" % rng.getrandbits(64), "p%02d" % i) for i in range(40)]
        for threshold in (0, 2, 5, 8, 12, 16):
            self.assertEqual(partitions(items, threshold), naive_partitions(items, threshold),
                             "threshold=%d" % threshold)

    def test_keeper_prefers_star_then_resolution_size_mtime(self):
        groups = media_duplicates._build_groups([
            item("0" * 16, "small.png", size=10, width=32, height=32),
            item("0" * 16, "star.png", size=1, width=16, height=16, starred=True),
        ], 0)
        self.assertEqual(groups["groups"][0]["keeper"]["name"], "star.png")
        self.assertEqual(groups["groups"][0]["keeper"]["keeper_reason"], "已收藏")

        groups = media_duplicates._build_groups([
            item("0" * 16, "big.png", size=100, width=128, height=128),
            item("0" * 16, "small.png", size=200, width=64, height=64),
        ], 0)
        self.assertEqual(groups["groups"][0]["keeper"]["name"], "big.png")
        self.assertEqual(groups["groups"][0]["keeper"]["keeper_reason"], "分辨率最高")

        groups = media_duplicates._build_groups([
            item("0" * 16, "fat.png", size=200, width=64, height=64),
            item("0" * 16, "thin.png", size=100, width=64, height=64),
        ], 0)
        self.assertEqual(groups["groups"][0]["keeper"]["name"], "fat.png")
        self.assertEqual(groups["groups"][0]["keeper"]["keeper_reason"], "体积最大")

        groups = media_duplicates._build_groups([
            item("0" * 16, "new.png", size=100, width=64, height=64, mtime_ns=20),
            item("0" * 16, "old.png", size=100, width=64, height=64, mtime_ns=10),
        ], 0)
        self.assertEqual(groups["groups"][0]["keeper"]["name"], "new.png")
        self.assertEqual(groups["groups"][0]["keeper"]["keeper_reason"], "修改时间最新")

    def test_group_and_member_caps(self):
        many = [item("0" * 16, "p%02d.png" % i) for i in range(31)]
        groups = media_duplicates._build_groups(many, 0)
        self.assertEqual(groups["groups"][0]["count"], 31)
        self.assertEqual(len(groups["groups"][0]["members"]), media_duplicates.MAX_MEMBERS)
        self.assertTrue(groups["truncated"]["members"])

        import random
        rng = random.Random(20261027)
        bases = set()
        while len(bases) < media_duplicates.MAX_GROUPS + 1:
            bases.add(rng.getrandbits(64))
        bases = sorted(bases)
        items = []
        for group_index, value in enumerate(bases):
            items.append(item("%016x" % value, "a%03d.png" % group_index))
            items.append(item("%016x" % (value ^ 0xFF), "b%03d.png" % group_index))
        groups = media_duplicates._build_groups(items, 8)
        self.assertEqual(groups["totals"]["groups"], media_duplicates.MAX_GROUPS + 1)
        self.assertEqual(len(groups["groups"]), media_duplicates.MAX_GROUPS)
        self.assertTrue(groups["truncated"]["groups"])

    def test_pair_cap_flags_truncated(self):
        items = [item("0" * 16, "p%02d.png" % i) for i in range(6)]
        _groups, truncated, checks = media_duplicates._pair_components(items, 0, max_pairs=2)
        self.assertTrue(truncated)
        self.assertGreater(checks, 2)

    def test_plan_does_not_write_media(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            make_image(base / "a.png")
            target = base / "a.png"
            before = (target.read_bytes(), os.stat(str(target)).st_mtime_ns)
            media_duplicates.plan([row_for(target)], {})
            after = (target.read_bytes(), os.stat(str(target)).st_mtime_ns)
            self.assertEqual(before, after)
            self.assertEqual(sorted(os.listdir(td)), ["a.png"])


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

    def add(self, path, starred=False):
        stat = os.stat(str(path))
        rel = os.path.basename(str(path))
        payload = {
            "path": str(path), "root_id": "r1", "relpath": rel, "dir_path": "",
            "filename": rel, "ext": os.path.splitext(rel)[1].lower(), "kind": "image",
            "size": stat.st_size, "mtime": stat.st_mtime, "meta_mtime": stat.st_mtime,
            "added_at": stat.st_mtime, "missing_since": None,
            "checkpoint": "", "loras_json": "[]", "models_json": "[]",
            "width": 64, "height": 64, "duration": None, "seed": None, "steps": None,
            "cfg": None, "sampler": "", "scheduler": "", "fps": None, "prompt": "",
            "negative": "", "search_text": "", "has_meta": 0, "meta_source": "",
            "starred": 1 if starred else 0, "has_poster": 0, "extra_json": "{}",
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

    def test_api_groups_only_within_roots_and_reuses_cache(self):
        make_image(self.root / "diag.png")
        from PIL import Image
        Image.open(str(self.root / "diag.png")).resize((32, 32)).save(
            str(self.root / "diag_small.png"))
        make_image(self.outside / "secret.png")
        self.add(self.root / "diag.png")
        self.add(self.root / "diag_small.png")
        self.add(self.outside / "secret.png")
        before = (self.root / "diag.png").read_bytes()
        result = self.api().lib_dup_plan(8)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["groups"]), 1)
        self.assertEqual(result["groups"][0]["count"], 2)
        self.assertEqual(result["totals"]["images"], 2)
        self.assertTrue(any("不在当前资源目录" in w for w in result["warnings"]))
        self.assertTrue((self.app_dir / "media_dup_index.json").is_file())
        self.assertEqual(before, (self.root / "diag.png").read_bytes())
        cache_mtime = os.stat(str(self.app_dir / "media_dup_index.json")).st_mtime_ns
        second = self.api().lib_dup_plan(8)
        self.assertEqual(second["totals"]["computed"], 0)
        self.assertEqual(second["totals"]["reused"], 2)
        self.assertEqual(cache_mtime, os.stat(str(self.app_dir / "media_dup_index.json")).st_mtime_ns)

    def test_api_threshold_validation_and_empty(self):
        api = self.api()
        result = api.lib_dup_plan("bad")
        self.assertTrue(result["ok"])
        self.assertEqual(result["threshold"], 8)
        self.assertEqual(result["groups"], [])
        self.assertTrue(any("不足 2 张" in w for w in result["warnings"]))


if __name__ == "__main__":
    unittest.main()
