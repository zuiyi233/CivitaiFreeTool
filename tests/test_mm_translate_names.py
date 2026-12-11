# -*- coding: utf-8 -*-
"""mm_translate_names：生成中文显示名但绝不改文件名、不碰 .civitai.info 原文。"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import name_alias
import webui


class TranslateNamesTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "white_dragon_girl.safetensors")
        Path(self.path).write_bytes(b"synthetic-weights")
        info = {"name": "White Dragon Girl", "modelId": 7,
                "files": [{"name": "white_dragon_girl.safetensors"}]}
        Path(os.path.splitext(self.path)[0] + ".civitai.info").write_text(
            json.dumps(info, ensure_ascii=False), encoding="utf-8")
        self.api = webui.Api.__new__(webui.Api)
        self.api.cfg = {"baidu_appid": "", "baidu_key": ""}
        self.api.model_rows = [{"path": self.path, "name": os.path.basename(self.path),
                                "info": info}]
        self.api.mm_progress = {"running": False}

    def tearDown(self):
        for name in os.listdir(self.dir):
            os.unlink(os.path.join(self.dir, name))
        os.rmdir(self.dir)

    def test_writes_chinese_display_name_without_renaming(self):
        with patch("translator.translate", return_value="白龙娘") as translate:
            out = self.api.mm_translate_names(None)
        self.assertTrue(out["started"], out)
        deadline = time.time() + 5
        while time.time() < deadline and self.api.mm_progress["running"]:
            time.sleep(0.02)
        side = name_alias.read_sidecar(self.path)
        self.assertEqual(side["name_zh"], "白龙娘")
        self.assertEqual(side["source_name"], "White Dragon Girl")
        self.assertEqual(translate.call_args.args[0], "White Dragon Girl")
        self.assertTrue(os.path.isfile(self.path), "不得改文件名")
        info_path = os.path.splitext(self.path)[0] + ".civitai.info"
        self.assertEqual(json.loads(Path(info_path).read_text(encoding="utf-8"))["name"],
                         "White Dragon Girl", ".civitai.info 原文不得被改写")

    def test_already_chinese_is_skipped(self):
        info = self.api.model_rows[0]["info"]
        info["name"] = "白龙娘"
        with patch("translator.translate") as translate:
            self.api.mm_translate_names(None)
            deadline = time.time() + 5
            while time.time() < deadline and self.api.mm_progress["running"]:
                time.sleep(0.02)
        translate.assert_not_called()
        self.assertFalse(os.path.exists(name_alias.sidecar_path(self.path)))

    def test_scan_rows_expose_name_zh_for_the_model_list(self):
        row = {"path": self.path, "name": os.path.basename(self.path), "name_zh": "白龙娘"}
        api = webui.Api.__new__(webui.Api)
        api.mm_scan_state = {"rows": [row]}
        api.model_rows = [row]
        rows = json.loads(api.get_scan_rows())
        self.assertEqual(rows[0]["name_zh"], "白龙娘")
        self.assertEqual(rows[0]["name"], os.path.basename(self.path))

    def test_translation_failure_leaves_no_fake_name(self):
        with patch("translator.translate", return_value=""):
            self.api.mm_translate_names(None)
            deadline = time.time() + 5
            while time.time() < deadline and self.api.mm_progress["running"]:
                time.sleep(0.02)
        self.assertFalse(os.path.exists(name_alias.sidecar_path(self.path)))


if __name__ == "__main__":
    unittest.main()
