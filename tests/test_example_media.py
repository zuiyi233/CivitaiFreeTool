"""示例媒体摊平进窝根 — 契约的可执行版本。

契约文档：docs/example-media-flatten-contract.md §1。本文件锁四件事：
1. 写入侧只往窝里落 `<主干>_image_NN.*` / `<主干>_video_NN.*`，**绝不**再建 `.images` 目录；
2. 读取侧新旧两种形状一起认（用户决定不搬家，只认新形状会让老模型的详情整片空白）；
3. 主干前缀就是归属判据：同窝里别的权重的帧不许被认领；
4. 改名/移动/回滚三条链路把帧一起带走。
"""

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import example_media as em
import webui

VID = "https://image.civitai.com/a/h1/original=true/clip1.mp4"
IMG = "https://image.civitai.com/a/h2/original=true/p2.jpg"


def touch(path, size=4096):
    with open(path, "wb") as f:
        f.write(b"z" * size)
    return path


class NamingTests(unittest.TestCase):
    def test_frame_name_keeps_two_digit_index_tail(self):
        """序号尾部语义一字不改：`image_NN` ↔ `video_NN` 同序号 = 这条视频的首帧。"""
        self.assertEqual(em.frame_name("birdman", "image", 1, ".jpg"), "birdman_image_01.jpg")
        self.assertEqual(em.frame_name("birdman", "video", 12, ".mp4"), "birdman_video_12.mp4")
        self.assertEqual(em.frame_index("birdman_image_03.jpg", "birdman"), 2)
        self.assertEqual(em.frame_index("birdman_video_03.mp4", "birdman"), 2)

    def test_prefix_is_the_attribution_key(self):
        """裸名不再等于「这张归我」：前缀不同就不许认领，否则一窝多版本会互抢首帧。"""
        self.assertFalse(em.is_frame_of("other_image_01.jpg", "birdman"))
        self.assertEqual(em.frame_index("other_image_01.jpg", "birdman"), -1)
        self.assertTrue(em.is_frame_of("birdman_image_01.jpg", "birdman"))

    def test_greedy_stem_does_not_misparse(self):
        """主干自己长得像帧名时，归属取最后一段序号，不能把别人的帧认成自己的。"""
        self.assertEqual(em.parse("foo_image_01_image_02.jpg"), ("foo_image_01", "image", 2))

    def test_rejects_unknown_kind(self):
        with self.assertRaises(ValueError):
            em.frame_name("m", "thumbnail", 1, ".jpg")


class CollectTests(unittest.TestCase):
    def test_both_shapes_and_precedence(self):
        with tempfile.TemporaryDirectory() as d:
            w = touch(os.path.join(d, "m.safetensors"))
            touch(os.path.join(d, "m_image_01.jpg"))          # 新形状，序号 0
            legacy = os.path.join(d, "m.images")
            os.makedirs(legacy)
            touch(os.path.join(legacy, "image_01.jpg"))       # 老形状，同一序号
            touch(os.path.join(legacy, "image_02.jpg"))       # 只有老形状有
            touch(os.path.join(d, "other_image_05.jpg"))      # 别的权重的帧
            got = em.collect(w, kinds=(em.IMAGE,))
            self.assertEqual([i for _p, _k, i in got], [0, 1], "按序号排，缺号不补空位")
            self.assertTrue(got[0][0].endswith("m_image_01.jpg"), "同序号新形状优先")
            self.assertTrue(got[1][0].endswith(os.path.join("m.images", "image_02.jpg")))
            self.assertNotIn("other_image_05.jpg", [os.path.basename(p) for p, _k, _i in got])

    def test_unindexed_legacy_and_prefixed_files_still_visible(self):
        """老目录里手工丢的非序号图、以及在线取封面落的 `<主干>_image_cover.png` 都不能凭空消失。"""
        with tempfile.TemporaryDirectory() as d:
            w = touch(os.path.join(d, "m.safetensors"))
            touch(os.path.join(d, "m_image_cover.png"))
            legacy = os.path.join(d, "m.images")
            os.makedirs(legacy)
            touch(os.path.join(legacy, "poster.png"))
            names = sorted(os.path.basename(p) for p, _k, _i in em.collect(w, kinds=(em.IMAGE,)))
            self.assertEqual(names, ["m_image_cover.png", "poster.png"])
            self.assertTrue(all(i == -1 for _p, _k, i in em.collect(w, kinds=(em.IMAGE,))),
                            "没有序号就排最后，不参与配对")

    def test_include_legacy_off_for_move_semantics(self):
        """改名/移动只搬新形状：老目录是整目录当 sidecar 搬的，重复处理会二次改名。"""
        with tempfile.TemporaryDirectory() as d:
            w = touch(os.path.join(d, "m.safetensors"))
            touch(os.path.join(d, "m_image_01.jpg"))
            os.makedirs(os.path.join(d, "m.images"))
            touch(os.path.join(d, "m.images", "image_02.jpg"))
            flat = em.collect(w, include_legacy=False)
            self.assertEqual([os.path.basename(p) for p, _k, _i in flat], ["m_image_01.jpg"])


class LegacyShapesSatisfyTheFillGateTests(unittest.TestCase):
    """「不搬家」承诺的另一半：旧目录那份要让**写入侧**也认成已有。

    只把新旧两种形状喂给读取侧是不够的 —— 补帧按窝根找文件的话，每次打开详情都把同一批示例图
    重下一份成新形状：白烧 CDN，窝里还留下新旧两份重复文件（用户报的就是"图没和模型放一起"，
    修完变成"同一张图躺两份"更糟）。"""

    def _legacy(self, d, name, size=4096):
        os.makedirs(os.path.join(d, "m.images"), exist_ok=True)
        return touch(os.path.join(d, "m.images", name), size=size)

    def test_legacy_still_is_not_requeued(self):
        with tempfile.TemporaryDirectory() as d:
            w = touch(os.path.join(d, "m.safetensors"))
            self._legacy(d, "image_01.jpg")
            q = {}
            t = webui._images_fill_targets(os.path.splitext(w)[0], [{"url": IMG}],
                                           want_videos=False, want_posters=False, quota=q)
            self.assertEqual(t, [], "旧目录里那张就是这个序号的货，不该再排一次")
            self.assertEqual((q["ready_stills"], q["kept_stills"], q["dropped_stills"]),
                             (1, 0, 0), q)

    def test_legacy_video_is_not_requeued(self):
        with tempfile.TemporaryDirectory() as d:
            w = touch(os.path.join(d, "m.safetensors"))
            self._legacy(d, "video_01.mp4", size=9000)
            q = {}
            t = webui._images_fill_targets(os.path.splitext(w)[0],
                                           [{"type": "video", "url": VID}],
                                           want_posters=False, quota=q)
            self.assertEqual([k for k, _u, _p in t], [])
            self.assertEqual((q["videos"], q["kept_videos"], q["ready_videos"]), (1, 0, 1), q)

    def test_truncated_legacy_video_is_still_fetched(self):
        """认旧形状不能连半条 mp4 都认成成品，否则截断的原片永远修不好。"""
        with tempfile.TemporaryDirectory() as d:
            w = touch(os.path.join(d, "m.safetensors"))
            self._legacy(d, "video_01.mp4", size=500)
            t = webui._images_fill_targets(os.path.splitext(w)[0],
                                           [{"type": "video", "url": VID}], want_posters=False)
            self.assertEqual([k for k, _u, _p in t], ["video"])

    def test_zero_byte_legacy_still_is_refetched(self):
        with tempfile.TemporaryDirectory() as d:
            w = touch(os.path.join(d, "m.safetensors"))
            self._legacy(d, "image_01.jpg", size=0)
            t = webui._images_fill_targets(os.path.splitext(w)[0], [{"url": IMG}],
                                           want_videos=False, want_posters=False)
            self.assertEqual([k for k, _u, _p in t], ["image"])

    def test_present_frames_do_not_eat_the_quota(self):
        """配额只欠"还缺的"：3 张额度里盘上已有 2 张（旧形状）时还能补 1 张，不是 0 张。"""
        with tempfile.TemporaryDirectory() as d:
            w = touch(os.path.join(d, "m.safetensors"))
            self._legacy(d, "image_01.jpg")
            self._legacy(d, "image_02.jpg")
            images = [{"url": "https://image.civitai.com/a/p%d.jpg" % i} for i in (1, 2, 3, 4)]
            q = {}
            t = webui._images_fill_targets(os.path.splitext(w)[0], images, image_limit=3,
                                           want_videos=False, want_posters=False, quota=q)
            self.assertEqual(len(t), 2, "第 3、4 序号还能补，1、2 已在盘上不占额度")
            self.assertEqual((q["ready_stills"], q["kept_stills"], q["dropped_stills"]),
                             (2, 2, 0), q)

    def test_flat_frame_with_other_extension_counts_as_present(self):
        """同一序号只按名字不认扩展名：URL 从 .webp 换成 .jpg 时不许再落第二份。"""
        with tempfile.TemporaryDirectory() as d:
            w = touch(os.path.join(d, "m.safetensors"))
            touch(os.path.join(d, "m_image_01.webp"))
            t = webui._images_fill_targets(os.path.splitext(w)[0],
                                           [{"url": "https://image.civitai.com/a/p1.jpg"}],
                                           want_videos=False, want_posters=False)
            self.assertEqual(t, [])

    def test_other_weights_frames_are_not_counted(self):
        """同窝里别的权重的帧不算我的槽位，否则一窝多版本会互相挡死补齐。"""
        with tempfile.TemporaryDirectory() as d:
            w = touch(os.path.join(d, "m.safetensors"))
            touch(os.path.join(d, "other_image_01.jpg"))
            t = webui._images_fill_targets(os.path.splitext(w)[0], [{"url": IMG}],
                                           want_videos=False, want_posters=False)
            self.assertEqual([k for k, _u, _p in t], ["image"])


class WriteSideTests(unittest.TestCase):
    def test_targets_land_in_nest_and_create_no_subdir(self):
        with tempfile.TemporaryDirectory() as d:
            w = touch(os.path.join(d, "m.safetensors"))
            base = os.path.splitext(w)[0]
            q = {}
            targets = webui._images_fill_targets(
                base, [{"url": IMG}, {"type": "video", "url": VID}],
                want_posters=True, quota=q)
            for _kind, _url, dest in targets:
                self.assertEqual(os.path.dirname(os.path.abspath(dest)), os.path.abspath(d),
                                 "帧必须与权重同窝")
                self.assertNotIn(".images", dest, "写入侧不得再建 .images 那层")
            names = sorted(os.path.basename(dest) for _k, _u, dest in targets)
            self.assertEqual(names, ["m_image_01.jpg", "m_image_02.jpg", "m_video_02.mp4"])
            self.assertEqual((q["total"], q["videos"], q["kept_videos"]), (2, 1, 1))

    def test_local_video_resolves_both_shapes(self):
        """老库里的 `<主干>.images/video_01.mp4` 必须仍然被认成本地已落盘，否则详情会重复拉远程 mp4。"""
        with tempfile.TemporaryDirectory() as d:
            w = touch(os.path.join(d, "m.safetensors"))
            base = os.path.splitext(w)[0]
            legacy = webui._legacy_video_file(base, 1, ".mp4")
            os.makedirs(os.path.dirname(legacy))
            touch(legacy)
            self.assertEqual(webui._find_local_video(base, 1), legacy)
            self.assertEqual(webui._frame_slot(legacy), 0)
            new = webui._local_video_file(base, 2, ".mp4")
            touch(new)
            self.assertEqual(webui._find_local_video(base, 2), new)
            self.assertEqual(webui._frame_slot(new), 1)

    def test_root_guard_rejects_reparse_and_missing(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(webui._fill_root_writable(d))
            self.assertFalse(webui._fill_root_writable(os.path.join(d, "nope")))
            self.assertFalse(webui._fill_root_writable(""))


class BundleMoveTests(unittest.TestCase):
    def test_rename_takes_flat_frames_and_leaves_other_models_alone(self):
        import model_manager
        with tempfile.TemporaryDirectory() as d:
            w = touch(os.path.join(d, "birdman.safetensors"))
            touch(os.path.join(d, "birdman_image_01.jpg"))
            touch(os.path.join(d, "birdman_video_01.mp4"))
            touch(os.path.join(d, "birdman.json"))
            touch(os.path.join(d, "other_image_01.jpg"))
            ok, _msgs = model_manager.rename_model_bundle(w, os.path.join(d, "newname.safetensors"))
            self.assertTrue(ok)
            names = sorted(os.listdir(d))
            self.assertIn("newname_image_01.jpg", names)
            self.assertIn("newname_video_01.mp4", names)
            self.assertIn("newname.json", names)
            self.assertIn("other_image_01.jpg", names, "别的权重的帧不许被改名")
            self.assertNotIn("birdman_image_01.jpg", names)


if __name__ == "__main__":
    unittest.main()
