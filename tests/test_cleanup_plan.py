# -*- coding: utf-8 -*-
"""清理计划：只认新鲜哈希，重复/冲突/孤儿分开报，越界与过期不猜。"""
import hashlib
import json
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

    def test_flat_example_frames_are_never_orphans(self):
        """摊平后的示例帧（`<主干>_image_NN.jpg` / `<主干>_video_NN.mp4`）一条都不进孤儿清单。

        归得到本目录权重的帧是那个模型的附属媒体，本来就不是孤儿；归不到的（改名/归档/搬家中途
        帧与权重短暂分家）**也**不许报——孤儿行是「可直接回收」的入口，误删示例媒体不可恢复。
        历史 `<主干>.images/` 的两条判据照旧：有主不动，无主照旧报出来。"""
        a = self.write("a/modelA.safetensors", b"A")
        nest = os.path.dirname(a)
        for name in ("modelA_image_01.jpg", "modelA_video_01.mp4",      # 归得到 modelA
                     "ghost_image_02.jpg", "ghost_video_02.mp4"):        # 本目录没有对应权重
            with open(os.path.join(nest, name), "wb") as f:
                f.write(b"frame")
        owned = os.path.join(nest, "modelA.images")
        os.makedirs(owned)
        with open(os.path.join(owned, "image_01.jpg"), "wb") as f:
            f.write(b"x")
        half = os.path.join(nest, "ghost.images")     # 权重没了，但同主干的摊平帧还在 = 同一个 bundle
        os.makedirs(half)
        with open(os.path.join(half, "image_01.jpg"), "wb") as f:
            f.write(b"x")
        truly = os.path.join(nest, "trash.images")
        os.makedirs(truly)
        with open(os.path.join(truly, "image_01.jpg"), "wb") as f:
            f.write(b"x")

        raw = self.plan()
        names = {row["name"] for row in raw["orphans"]}
        for name in ("modelA_image_01.jpg", "modelA_video_01.mp4", "ghost_image_02.jpg",
                     "ghost_video_02.mp4"):
            self.assertNotIn(name, names)
        self.assertNotIn("modelA.images", names)
        self.assertNotIn("ghost.images", names)
        self.assertIn("trash.images", names)
        # 帧不算进孤儿数：契约 §7「摊平后孤儿数不得上升」的硬判据
        self.assertEqual([row["name"] for row in raw["orphans"] if row.get("kind") == "images"],
                         ["trash.images"])

    def test_weight_named_like_a_frame_is_still_a_weight(self):
        """`modelA_image_01.safetensors` 是真权重：名字撞帧格式也不能被当成帧剔掉。"""
        a = self.write("a/modelA.safetensors", b"A")
        nest = os.path.dirname(a)
        sibling = os.path.join(nest, "modelA_image_01.safetensors")
        with open(sibling, "wb") as f:
            f.write(b"B")
        self.rows.append({"path": sibling, "modelId": "2"})
        raw = self.plan()
        self.assertEqual([row["name"] for row in raw["orphans"]], [])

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


class ImgCacheRecycleTests(unittest.TestCase):
    """清理示例媒体必须走回收站：`os.remove` 一次就再也拿不回来，而这个入口在设置页上是一键。

    摊平之后帧是散在模型目录里的**文件**，硬删等于直接删用户库里的东西，比删一个缓存目录严重得多。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "models")
        os.makedirs(self.root)
        self.a = webui.Api.__new__(webui.Api)
        self.a.cfg = {"models_dirs": [self.root], "models_dir": self.root}
        self.a._models_roots = lambda: [self.root]

    def tearDown(self):
        self.tmp.cleanup()

    def _fixture(self):
        open(os.path.join(self.root, "m.safetensors"), "wb").write(b"w")
        frame_a = os.path.join(self.root, "m_image_01.jpg")
        frame_b = os.path.join(self.root, "m_video_01.mp4")
        legacy = os.path.join(self.root, "m.images")
        os.makedirs(legacy)
        for p, blob in ((frame_a, b"a" * 2048), (frame_b, b"v" * 4096),
                        (os.path.join(legacy, "image_01.jpg"), b"o" * 1024),
                        # 同目录里用户自己的图：没有同名权重主干对得上，不许当成缓存
                        (os.path.join(self.root, "参考图.jpg"), b"x" * 1024)):
            open(p, "wb").write(blob)
        return [frame_a, frame_b, legacy]

    def test_preview_counts_frames_and_legacy_dir(self):
        self._fixture()
        r = json.loads(self.a.cleanup_img_cache(True))
        self.assertEqual(r["count"], 3, r)
        self.assertEqual(sorted(os.path.basename(f["path"]) for f in r["files"]),
                         ["m_image_01.jpg", "m_video_01.mp4"], r["files"])
        self.assertEqual([os.path.basename(d["path"]) for d in r["dirs"]], ["m.images"], r["dirs"])

    def test_execute_recycles_instead_of_deleting(self):
        paths = self._fixture()
        with patch.object(webui, "_recycle_to_trash", return_value=True) as rec, \
                patch.object(webui.posix_compat, "IS_WINDOWS", True):
            r = json.loads(self.a.cleanup_img_cache(False))
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["removed"], 3, r)
        self.assertEqual(rec.call_count, 3, "每一项都要单独交给回收站")
        for p in paths:
            self.assertTrue(os.path.exists(p),
                            "fake 回收站不动盘；这里文件没了就是代码走了硬删")

    def test_untouched_user_image_stays(self):
        self._fixture()
        mine = os.path.join(self.root, "参考图.jpg")
        with patch.object(webui, "_recycle_to_trash", return_value=True), \
                patch.object(webui.posix_compat, "IS_WINDOWS", True):
            self.a.cleanup_img_cache(False)
        self.assertTrue(os.path.exists(mine), "归不到权重的图片不是缓存，不许进清单")

    def test_partial_failure_is_reported(self):
        """回收失败不能静默吞：报成「清理成功 1 项」等于让用户以为剩下两项也没了。"""
        self._fixture()
        with patch.object(webui, "_recycle_to_trash", side_effect=[True, False, False]), \
                patch.object(webui.posix_compat, "IS_WINDOWS", True):
            r = json.loads(self.a.cleanup_img_cache(False))
        self.assertFalse(r["ok"], r)
        self.assertEqual((r["removed"], r["failed"]), (1, 2), r)
        self.assertTrue(r["msg"] and "原样保留" in r["msg"], r)


if __name__ == "__main__":
    unittest.main()
