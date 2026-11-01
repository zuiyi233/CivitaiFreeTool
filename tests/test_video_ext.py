# -*- coding: utf-8 -*-
"""视频落盘扩展名：跟源一致，不再一律假造 .mp4。

背景：`_local_video_file` 早期固定 `video_XX.mp4`。C 站示例项里确实存在 .avi（
`reverse_parse.VIDEO_URL_EXTS` 认它），把 .avi 存成 .mp4 会让浏览器按 mp4 解码失败，
而前端反查序号的正则 `video_(\\d+)\\.[a-z0-9]+` 本来就认任意扩展名 —— 保留真扩展名是安全的。

2.9.x 摊平（docs/example-media-flatten-contract.md §1）改的是**目录与前缀**，不改扩展名口径：
原片现在是 `<窝>/<主干>_video_NN.<ext>`，历史 `<主干>.images/video_NN.<ext>` 只读不再产出。
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import webui


class VideoExtTest(unittest.TestCase):
    def test_ext_follows_source_and_falls_back_to_mp4(self):
        self.assertEqual(webui._video_ext_for("https://x/a/b.avi?token=1"), ".avi")
        self.assertEqual(webui._video_ext_for("https://x/a/b.WEBM"), ".webm")
        self.assertEqual(webui._video_ext_for("https://x/a/b.mp4"), ".mp4")
        self.assertEqual(webui._video_ext_for("https://x/a/b"), ".mp4")
        self.assertEqual(webui._video_ext_for(""), ".mp4")
        self.assertEqual(webui._video_ext_for("https://x/a/b.png"), ".mp4")

    def test_local_video_file_keeps_extension(self):
        # 摊平后（2.9.x）原片与权重同窝：落点就是 <窝>/<主干>_video_NN.<源扩展名>，不再有 `.images` 那一层。
        # 用绝对路径做夹具：`_local_video_file` 走 os.path.abspath，驱动器相对路径（"D:models\\demo"）
        # 会跟着当前目录变，断言就成了看时序吃饭。
        folder = os.path.abspath(os.path.join("models"))
        base = os.path.join(folder, "demo")
        self.assertEqual(webui._local_video_file(base, 3), os.path.join(folder, "demo_video_03.mp4"))
        self.assertEqual(webui._local_video_file(base, 3, ".avi"), os.path.join(folder, "demo_video_03.avi"))
        self.assertEqual(os.path.dirname(webui._local_video_file(base, 3, ".avi")), folder)

    def test_legacy_video_file_stays_readable(self):
        """历史形状仍由 `_legacy_video_file` 给出（只读，写入侧不得再产出）——新形状算错时这条会先红。"""
        folder = os.path.abspath(os.path.join("models"))
        base = os.path.join(folder, "demo")
        self.assertEqual(webui._legacy_video_file(base, 3),
                         os.path.join(base + ".images", "video_03.mp4"))

    def test_find_local_video_accepts_any_known_ext(self):
        with tempfile.TemporaryDirectory() as d:
            base = os.path.join(d, "demo")
            self.assertEqual(webui._find_local_video(base, 1), "")
            # 新形状：窝里的 `<主干>_video_NN.<ext>`
            flat = os.path.join(d, "demo_video_01.avi")
            with open(flat, "wb") as f:
                f.write(b"x" * 2048)
            self.assertEqual(webui._find_local_video(base, 1), flat)
            os.unlink(flat)
            # 历史形状：`<主干>.images/video_NN.<ext>`（存量不搬家，读侧必须继续认）
            os.makedirs(base + ".images")
            legacy = os.path.join(base + ".images", "video_01.avi")
            with open(legacy, "wb") as f:
                f.write(b"x" * 2048)
            self.assertTrue(webui._find_local_video(base, 1).endswith("video_01.avi"))
            # 两边同序号并存 → 新形状赢（同一帧不许在详情里出两次）
            new = os.path.join(d, "demo_video_01.mp4")
            with open(new, "wb") as f:
                f.write(b"x" * 2048)
            self.assertEqual(webui._find_local_video(base, 1), new)

    def test_fill_targets_uses_source_extension(self):
        with tempfile.TemporaryDirectory() as d:
            base = os.path.join(d, "demo")
            images = [{"type": "video", "url": "https://image.civitai.com/a/b.avi"}]
            targets = webui._images_fill_targets(base, images, want_posters=False)
            video = [t for t in targets if t[0] == "video"]
            self.assertEqual(len(video), 1)
            # 摊平后的完整落点：就在权重同窝、名字带主干前缀（只断言尾缀会把裸名 video_01.avi 也放过）
            self.assertEqual(video[0][2], os.path.join(d, "demo_video_01.avi"))


if __name__ == "__main__":
    unittest.main()
