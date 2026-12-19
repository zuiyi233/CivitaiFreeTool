# -*- coding: utf-8 -*-
"""共享试跑标记（model_trials + 桌面 API + 桥 POST）离线测试。"""
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import browser_bridge
import config
import model_trials
import webui


class ModelTrialsModuleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Path(self.temp.name) / "app"
        self.app.mkdir()
        self.patches = [patch.object(config, "APP_DIR", str(self.app))]
        for p in self.patches:
            p.start()
        model_trials.reset_cache()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        model_trials.reset_cache()
        self.temp.cleanup()

    def test_set_lookup_unset_and_persist(self):
        r = model_trials.set_mark("L:\\Models\\Alpha.safetensors", True)
        self.assertTrue(r["ok"])
        self.assertTrue(r["done"])
        self.assertGreater(r["marked_at"], 0)
        self.assertGreater(model_trials.lookup("l:/models/alpha.safetensors"), 0)
        self.assertEqual(model_trials.lookup("L:\\Other.safetensors"), 0)
        self.assertTrue((self.app / "model_trial_marks.json").exists())
        model_trials.reset_cache()
        self.assertGreater(model_trials.lookup("L:\\Models\\Alpha.safetensors"), 0)
        r2 = model_trials.set_mark("L:\\Models\\Alpha.safetensors", False)
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["marked_at"], 0)
        self.assertEqual(model_trials.lookup("L:\\Models\\Alpha.safetensors"), 0)
        self.assertFalse(model_trials.set_mark("", True)["ok"])

    def test_import_merges_newest_timestamp(self):
        old = int((time.time() - 3600) * 1000)
        new = int(time.time() * 1000)
        model_trials.set_mark("L:\\Models\\A.safetensors", True, at=old)
        r = model_trials.import_marks({"L:\\Models\\A.safetensors": new, "L:\\Models\\B.safetensors": new, "bad": 0})
        self.assertTrue(r["ok"])
        self.assertEqual(r["imported"], 2)
        self.assertEqual(model_trials.lookup("L:\\Models\\A.safetensors"), new)
        self.assertEqual(model_trials.lookup("L:\\Models\\B.safetensors"), new)
        # 较旧的时间戳不覆盖新标记
        model_trials.import_marks({"L:\\Models\\A.safetensors": old})
        self.assertEqual(model_trials.lookup("L:\\Models\\A.safetensors"), new)
        self.assertFalse(model_trials.import_marks([])["ok"])
        self.assertEqual(model_trials.import_marks("x")["ok"], False)

    def test_save_failure_rolls_back_memory_state(self):
        with patch.object(model_trials, "_save_locked", side_effect=OSError("disk full")):
            r = model_trials.set_mark("L:\\Models\\Fail.safetensors", True)
        self.assertFalse(r["ok"])
        self.assertIn("保存试跑标记失败", r["msg"])
        self.assertEqual(model_trials.lookup("L:\\Models\\Fail.safetensors"), 0)

    def test_trial_view_pending_window_and_done(self):
        now = time.time()
        p = "L:\\Models\\T.safetensors"
        view = model_trials.trial_view(p, now - 60, exists=True, downloaded_state=True, now=now)
        self.assertTrue(view["pending"] and view["recent"] and not view["done"])
        old = model_trials.trial_view(p, now - 15 * 86400, exists=True, downloaded_state=True, now=now)
        self.assertFalse(old["pending"])
        missing = model_trials.trial_view(p, now - 60, exists=False, downloaded_state=True, now=now)
        self.assertFalse(missing["pending"])
        not_dl = model_trials.trial_view(p, now - 60, exists=True, downloaded_state=False, now=now)
        self.assertFalse(not_dl["pending"])
        model_trials.set_mark(p, True)
        done = model_trials.trial_view(p, now - 60, exists=True, downloaded_state=True, now=now)
        self.assertTrue(done["done"])
        self.assertFalse(done["pending"])
        self.assertIsNone(model_trials.trial_view("", now))


class ModelTrialApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.app = root / "app"
        self.app.mkdir()
        self.model = root / "demo.safetensors"
        self.model.write_bytes(b"weights")
        self.patches = [patch.object(config, "APP_DIR", str(self.app))]
        for p in self.patches:
            p.start()
        model_trials.reset_cache()
        self.api = webui.Api.__new__(webui.Api)
        self.api.cfg = {"models_dirs": [str(root)], "site_domain": "civitai.red"}
        self.api.model_rows = [{"path": str(self.model)}]
        self.api.mm_scan_state = {"rows": []}
        self.api.dl = None

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        model_trials.reset_cache()
        self.temp.cleanup()

    def test_api_set_only_known_paths_and_status_exposes_trial(self):
        res = self.api.set_model_trial_mark(str(self.model), True)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["done"])
        self.assertEqual(self.api.get_model_trial_marks()["marks"].get(model_trials.normalize_path(str(self.model))) // 1000, res["marked_at"])

        # 不在模型库/历史里的任意路径不能写
        bad = self.api.set_model_trial_mark(str(self.app / "secret.txt"), True)
        self.assertFalse(bad["ok"])
        self.assertEqual(model_trials.lookup(str(self.app / "secret.txt")), 0)

        # 已存在的标记允许取消（即使模型已从库里移出）
        self.api.model_rows = []
        off = self.api.set_model_trial_mark(str(self.model), False)
        self.assertTrue(off["ok"], off)
        self.assertFalse(off["done"])

    def test_status_report_carries_downloaded_at_and_trial(self):
        now = time.time()
        self.api.model_rows = [{"path": str(self.model), "size": 7, "modelId": "101", "verId": "1001",
                                "ver": "v1", "civitai_name": "Demo", "base": "SDXL", "info": {},
                                "mtime": now, "type": "Checkpoint", "trainedWords": ["demo_word"]}]
        self.api.mm_scan_state = {"running": False, "rows": [], "msg": ""}
        self.api._updates = {"checked_at": 0, "items": {}}
        self.api._status_hist_meta = {}
        self.api._status_scan_started_at = now
        self.api.dl = type("D", (), {"get_history": lambda self: [], "tasks": []})()
        self.api.set_model_trial_mark(str(self.model), False)
        item = self.api.model_status([{"model_id": "101", "version_id": "1001"}])["items"][0]
        self.assertEqual(item["state"], "downloaded")
        self.assertGreater(item["downloaded_at"], 0)
        self.assertEqual(item["downloaded_src"], "mtime")
        self.assertEqual(item["local"].get("trained_words"), ["demo_word"])
        self.assertEqual(item["local"].get("model_type"), "Checkpoint")
        self.assertIsNotNone(item["trial"])
        self.assertFalse(item["trial"]["done"])
        self.assertTrue(item["trial"]["pending"])
        self.api.set_model_trial_mark(str(self.model), True)
        item2 = self.api.model_status([{"model_id": "101", "version_id": "1001"}])["items"][0]
        self.assertTrue(item2["trial"]["done"])
        self.assertFalse(item2["trial"]["pending"])


class ModelTrialBridgeTests(unittest.TestCase):
    def _handler(self, body, origin):
        h = browser_bridge._Handler.__new__(browser_bridge._Handler)
        raw = json.dumps(body).encode("utf-8")
        h.headers = {"Content-Length": str(len(raw))}
        h.rfile = io.BytesIO(raw)
        h.responses = []
        h._json = lambda code, obj, org: h.responses.append((code, obj, org)) or h.responses[-1]
        return h

    def test_origin_body_and_handler_result(self):
        old = browser_bridge._model_trial_fn
        seen = []
        try:
            browser_bridge.set_model_trial_handler(lambda p, done: seen.append((p, done)) or {"ok": True, "done": done, "marked_at": 123})
            h = self._handler({"path": "C:\\m.safetensors", "done": False}, "https://evil.example")
            code, obj, _ = h._handle_model_trial("https://evil.example")
            self.assertEqual(code, 403)
            self.assertFalse(obj["ok"])
            self.assertEqual(seen, [])

            h = self._handler({}, "chrome-extension://abc")
            code, obj, _ = h._handle_model_trial("chrome-extension://abc")
            self.assertEqual(code, 400)

            h = self._handler({"path": "C:\\m.safetensors", "done": False}, "chrome-extension://abc")
            code, obj, _ = h._handle_model_trial("chrome-extension://abc")
            self.assertEqual(code, 200)
            self.assertTrue(obj["ok"])
            self.assertEqual(seen[-1], ("C:\\m.safetensors", False))

            browser_bridge.set_model_trial_handler(None)
            h = self._handler({"path": "C:\\m.safetensors"}, "chrome-extension://abc")
            code, obj, _ = h._handle_model_trial("chrome-extension://abc")
            self.assertEqual(code, 503)
        finally:
            browser_bridge.set_model_trial_handler(old)


if __name__ == "__main__":
    unittest.main()