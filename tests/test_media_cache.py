# -*- coding: utf-8 -*-
"""媒体缓存计划：孤儿海报、无主 .images、计划内回收与越界拒绝。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import media_cache
import media_library
import webui


class CachePlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        self.media = os.path.join(self.tmp.name, "media")
        os.makedirs(os.path.join(self.data, "media_posters"))
        os.makedirs(self.media)
        self.patches = [patch.object(config, "APP_DIR", self.data)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def poster(self, path, content=b"x"):
        name = os.path.basename(media_library.poster_path(path))
        with open(os.path.join(self.data, "media_posters", name), "wb") as f:
            f.write(content)
        return name

    def write(self, rel, content=b"x"):
        path = os.path.join(self.media, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)
        return path

    def make_junction(self, link, target):
        if os.name != "nt":
            self.skipTest("仅 Windows 支持 junction 语义")
        proc = subprocess.run(["cmd", "/c", "mklink", "/J", link, target],
                              capture_output=True, text=True)
        if proc.returncode != 0 or not os.path.exists(link):
            self.skipTest("当前环境不允许创建 junction")

    def test_orphan_posters_distinguish_missing_rows(self):
        valid = "D:/out/a.mp4"
        missing = "D:/out/gone.mp4"
        keep_name = self.poster(valid)
        missing_name = self.poster(missing)
        with open(os.path.join(self.data, "media_posters", "deadbeef.jpg"), "wb") as f:
            f.write(b"orphan")
        with open(os.path.join(self.data, "media_posters", "notes.txt"), "w") as f:
            f.write("x")
        raw = media_cache.orphan_posters(os.path.join(self.data, "media_posters"),
                                         [valid], [missing])
        names = [item["name"] for item in raw["posters"]]
        self.assertEqual(names, ["deadbeef.jpg"])
        self.assertEqual(raw["posters"][0]["size"], 6)
        self.assertEqual([item["name"] for item in raw["retained_missing"]], [missing_name])
        self.assertNotIn(keep_name, names)
        self.assertTrue(any("非海报文件" in warning for warning in raw["warnings"]))

    def test_orphan_images_dirs_require_no_base_media(self):
        self.write("out/a.png")
        self.write("out/a.images/x.jpg")
        self.write("out/b.images/y.jpg")
        self.write("out/sub/c.images/z.jpg")
        os.makedirs(os.path.join(self.media, "out", "d.images"))
        outside = os.path.join(self.tmp.name, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "x.jpg"), "wb") as f:
            f.write(b"x")
        self.make_junction(os.path.join(self.media, "out", "e.images"), outside)
        raw = media_cache.orphan_images_dirs([self.media], [".png", ".mp4"])
        names = sorted(item["name"] for item in raw["dirs"])
        self.assertEqual(names, ["b.images", "c.images", "d.images"])
        sizes = {item["name"]: item["size"] for item in raw["dirs"]}
        self.assertEqual(sizes["b.images"], 1)
        self.assertEqual(sizes["d.images"], 0)
        self.assertNotIn("a.images", names)
        self.assertNotIn("e.images", names)

    def test_orphan_images_dirs_never_reports_flat_frames(self):
        """摊平后的帧是散在模型目录里的文件：一条都不进孤儿清单（回收授权按这份结果发）。

        历史 `<名>.images/` 目录继续照找；但「有主」的判据要认新形状给的两点证据——同名权重本体
        还在（模型根被加进媒体根时，只按图片/视频扩展名找同名的话，活模型的示例目录会被判成孤儿，
        用户一键回收就等于删掉自己的首帧与原片），以及同主干的摊平帧还在（只搬走一半会劈断
        `image_NN ↔ video_NN` 的序号对应）。"""
        self.write("nest/demo.safetensors", b"w")
        self.write("nest/demo_image_01.jpg")
        self.write("nest/demo_video_01.mp4")
        self.write("nest/demo.images/legacy.jpg")           # 有权重本体 → 有主
        self.write("half/ghost_image_02.jpg")               # 归不到权重，但也不算孤儿
        self.write("half/ghost.images/legacy.jpg")           # 同主干的摊平帧还在 → 同一个 bundle
        self.write("gone/trash.images/legacy.jpg")           # 什么都不剩 → 真孤儿
        os.makedirs(os.path.join(self.media, "gone", "emptydir"))
        raw = media_cache.orphan_images_dirs([self.media], [".png", ".mp4", ".jpg"])
        names = sorted(item["name"] for item in raw["dirs"])
        self.assertEqual(names, ["trash.images"])
        paths = [item["path"] for item in raw["dirs"]]
        self.assertFalse([p for p in paths if not p.casefold().endswith(".images")])

    def test_allowed_items_maps_plan_paths(self):
        plan = {"orphans": {
            "posters": [{"path": os.path.join(self.data, "media_posters", "x.jpg")}],
            "images": [{"path": os.path.join(self.media, "x.images")}],
        }}
        allowed = media_cache.allowed_items(plan)
        kinds = sorted(allowed.values())
        self.assertEqual(kinds, ["images", "poster"])
        shown = media_cache.plan_paths(plan)
        self.assertEqual(sorted(os.path.normcase(p) for p in shown.values()),
                         sorted(allowed))

    def test_plan_index_refuses_frames_in_the_images_group(self):
        """回收授权只发给历史 `.images` **目录**：清单里混进摊平帧也一律不放行。"""
        plan = {"orphans": {
            "images": [{"path": os.path.join(self.media, "out", "a_image_01.jpg")},
                       {"path": os.path.join(self.media, "out", "a_video_01.mp4")},
                       {"path": os.path.join(self.media, "out", "a.images")},
                       {"path": os.path.join(self.media, "out", "sub")}],
        }}
        allowed = media_cache.allowed_items(plan)
        self.assertEqual(list(allowed.values()), ["images"])
        self.assertEqual(list(allowed), [os.path.normcase(os.path.join(self.media, "out", "a.images"))])


class MediaCacheApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        self.media = os.path.join(self.tmp.name, "media")
        os.makedirs(os.path.join(self.data, "media_posters"))
        os.makedirs(os.path.join(self.media, "out", "b.images"))
        with open(os.path.join(self.media, "out", "b.images", "y.jpg"), "wb") as f:
            f.write(b"y")
        self.poster = os.path.join(self.data, "media_posters", "deadbeef.jpg")
        with open(self.poster, "wb") as f:
            f.write(b"poster")
        self.images = os.path.join(self.media, "out", "b.images")
        self.db = os.path.join(self.data, "media.db")
        with open(self.db, "wb") as f:
            f.write(b"db")
        self.patches = [patch.object(config, "APP_DIR", self.data)]
        for item in self.patches:
            item.start()
        self.api = webui.Api.__new__(webui.Api)
        self.api.cfg = {"media_roots": [self.media]}
        fake = type("Lib", (), {
            "paths_for_cache": lambda _self: {"valid": ["D:/out/a.png"], "missing": []},
        })()
        self.api._media_lib = lambda: fake
        self.trashed = []

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def plan(self):
        with patch.object(media_library, "db_path", return_value=self.db):
            return json.loads(self.api.media_cache_plan())

    def recycle(self, paths, confirm=False):
        with patch.object(media_library, "db_path", return_value=self.db), \
                patch.object(self.api, "_trash_paths_timed",
                             side_effect=self.fake_trash):
            return json.loads(self.api.media_cache_recycle(paths, confirm))

    def fake_trash(self, paths):
        self.trashed.append(list(paths))
        import shutil
        for path in paths:
            if os.path.isdir(path):
                shutil.rmtree(path)
            else:
                os.unlink(path)
        return True

    def test_plan_lists_both_groups_and_is_read_only(self):
        before = sorted(os.listdir(self.data))
        raw = self.plan()
        self.assertTrue(raw["ok"], raw)
        self.assertEqual([item["name"] for item in raw["orphans"]["posters"]], ["deadbeef.jpg"])
        self.assertEqual([item["name"] for item in raw["orphans"]["images"]], ["b.images"])
        self.assertEqual(raw["totals"]["count"], 2)
        self.assertEqual(raw["totals"]["bytes"], 7)
        self.assertTrue(raw["coverage"]["poster_scanned"] >= 1)
        self.assertEqual(sorted(os.listdir(self.data)), before)

    def test_recycle_requires_confirm_and_only_plan_items(self):
        gate = self.recycle([self.poster], confirm=False)
        self.assertFalse(gate["ok"])
        self.assertTrue(gate["need_confirm"])
        self.assertEqual(self.trashed, [])
        self.assertTrue(os.path.isfile(self.poster))

        rejected = self.recycle([os.path.join(self.data, "user_config.json")])
        self.assertFalse(rejected["ok"])
        self.assertIn("不在当前回收计划中", rejected["rejected"][0]["reason"])

        made = self.recycle([self.poster], confirm=True)
        self.assertTrue(made["ok"], made)
        self.assertEqual(made["removed"], [self.poster])
        self.assertFalse(os.path.exists(self.poster))
        self.assertEqual(len(self.trashed), 1)

    def test_images_dir_becomes_non_orphan_after_base_appears(self):
        base = os.path.join(self.media, "out", "b.png")
        with open(base, "wb") as f:
            f.write(b"base")
        rejected = self.recycle([self.images], confirm=True)
        self.assertFalse(rejected["ok"])
        self.assertIn("不再符合回收条件", rejected["msg"])
        self.assertTrue(os.path.isdir(self.images))

    def test_without_library_posters_are_not_judged(self):
        with patch.object(media_library, "db_path",
                          return_value=os.path.join(self.data, "missing.db")):
            raw = json.loads(self.api.media_cache_plan())
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(raw["orphans"]["posters"], [])
        self.assertIn("暂不判定海报孤儿", " ".join(raw["warnings"]))


if __name__ == "__main__":
    unittest.main()
