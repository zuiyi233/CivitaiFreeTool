# -*- coding: utf-8 -*-
"""扩展日志环：脱敏、上限、来源标记，不返回 Cookie/Key/正文。"""
import os
import tempfile
import unittest

import ext_logs


class ExtLogsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_redacts_secrets_urls_and_user_paths(self):
        out = ext_logs.append(self.tmp.name, [{
            "lvl": "error", "mod": "bg",
            "msg": "GET https://civitai.com/api/x?token=abc&q=1 Authorization: Bearer abc.def",
            "err": "cookie=session123 at C:\\Users\\alice\\AppData\\file.js",
        }], source="chrome-extension")
        self.assertEqual(out["added"], 1)
        row = ext_logs.read(self.tmp.name)["entries"][0]
        self.assertNotIn("abc&q", row["msg"])
        self.assertNotIn("session123", row["err"])
        self.assertNotIn("alice", row["err"])
        self.assertIn("<user>", row["err"])
        self.assertIn("***", row["msg"])
        self.assertEqual(row["source"], "chrome-extension")

    def test_ring_limit_and_clear(self):
        # 扩展上报顺序为最新在前；服务端反转为时间正序保存。
        entries = [{"msg": "m%d" % i, "lvl": "info"} for i in range(599, -1, -1)]
        ext_logs.append(self.tmp.name, entries)
        out = ext_logs.read(self.tmp.name, 1000)
        self.assertEqual(out["total"], ext_logs.MAX_ENTRIES)
        self.assertEqual(out["entries"][-1]["msg"], "m599")
        ext_logs.clear(self.tmp.name)
        self.assertEqual(ext_logs.read(self.tmp.name)["total"], 0)


if __name__ == "__main__":
    unittest.main()
