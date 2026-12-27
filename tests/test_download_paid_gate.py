"""付费/未解锁模型必须在入队前被拦住：公开页不等于文件可下。"""
import copy
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import civitai_api, config, webui

FILE = {"id": 1, "name": "demo.safetensors", "type": "Model", "sizeKB": 200000,
        "downloadUrl": "https://civitai.com/api/download/models/123?fileId=1",
        "hashes": {"SHA256": "a" * 64}}
URL = "https://civitai.red/models/456?modelVersionId=123"


def version(**over):
    v = {"id": 123, "name": "v1", "baseModel": "PonyXL", "availability": "Public",
         "files": [copy.deepcopy(FILE)]}
    v.update(over)
    return v


def model(**over):
    m = {"id": 456, "name": "Demo", "type": "Checkpoint", "modelVersions": [{"id": 123}]}
    m.update(over)
    return m


class PaidGateTests(unittest.TestCase):
    def api(self, version_payload, model_payload):
        a = webui.Api.__new__(webui.Api)
        tmp = tempfile.mkdtemp(prefix="cft_paid_")
        a.cfg = {**config.DEFAULTS, "api_key": "synthetic-test-key",
                 "download_dir": tmp, "download_target_dir": "",
                 "models_dir": tmp, "models_dirs": [tmp],
                 "translate_filename": False, "multi_file_download": "first",
                 "download_cover": False, "gen_metadata": False, "archive_comments": False}
        a.log_error = Mock()
        a.api = civitai_api.CivitaiAPI()
        a.api.resolve_url = Mock(return_value=(456, 123))
        a.api.get_model_version = Mock(return_value=version_payload)
        a.api.get_model = Mock(return_value=model_payload)
        a.dl = Mock()
        a.dl.tasks = []
        a.model_rows = []
        return a

    def test_paid_model_is_not_enqueued(self):
        a = self.api(version(paidAccess={"permanent": True}),
                     model(hasActivePaidAccess=True))
        r = a._enqueue_one(URL)
        self.assertTrue(r["paid"])
        self.assertFalse(r["ok"])
        self.assertIn("永久", r["msg"])
        a.dl.add_task.assert_not_called()

    def test_early_access_deadline_is_parsed(self):
        a = self.api(version(paidAccess={"permanent": False,
                                         "endsAt": "2026-11-11T21:10:36.217Z"}),
                     model())
        r = a._enqueue_one(URL)
        self.assertTrue(r["paid"])
        self.assertGreater(r["deadline"], 0)
        self.assertIn("Early Access", r["msg"])
        a.dl.add_task.assert_not_called()

    def test_manual_override_enqueues(self):
        a = self.api(version(paidAccess={"permanent": True}),
                     model(hasActivePaidAccess=True))
        r = a._enqueue_one(URL, allow_paid=True)
        self.assertTrue(r["ok"], r)
        a.dl.add_task.assert_called_once()

    def test_free_model_still_enqueues(self):
        a = self.api(version(), model())
        r = a._enqueue_one(URL)
        self.assertTrue(r["ok"], r)
        a.dl.add_task.assert_called_once()

    def test_exact_version_retry_still_enforces_paid_gate(self):
        a = self.api(version(paidAccess={"permanent": True}),
                     model(hasActivePaidAccess=True))
        r = a._enqueue_one(URL, _version=version(paidAccess={"permanent": True}),
                           _file=copy.deepcopy(FILE), _model_id=456)
        self.assertTrue(r["paid"])
        self.assertFalse(r["ok"])
        a.dl.add_task.assert_not_called()

    def test_older_free_version_under_paid_latest_is_allowed(self):
        # 模型最新版有付费访问，但本次要的是更早的免费版本：不能拿模型级信号一刀切
        a = self.api(version(id=123),
                     model(hasActivePaidAccess=True,
                           modelVersions=[{"id": 999}, {"id": 123}]))
        r = a._enqueue_one(URL)
        self.assertTrue(r["ok"], r)
        a.dl.add_task.assert_called_once()

    def test_free_version_listed_first_before_newer_paid_version_is_allowed(self):
        # 接口顺序把免费版排在前面，但按发布时间最新的是付费版：免费版仍应放行
        a = self.api(version(id=123, publishedAt="2026-10-01T07:45:02.965Z"),
                     model(hasActivePaidAccess=True,
                           modelVersions=[
                               {"id": 123, "publishedAt": "2026-10-01T07:45:02.965Z"},
                               {"id": 999, "publishedAt": "2026-10-01T07:45:04.627Z"},
                           ]))
        r = a._enqueue_one(URL)
        self.assertTrue(r["ok"], r)
        a.dl.add_task.assert_called_once()

    def test_time_latest_version_under_paid_model_is_blocked(self):
        a = self.api(version(id=999, publishedAt="2026-10-01T07:45:04.627Z"),
                     model(hasActivePaidAccess=True,
                           modelVersions=[
                               {"id": 123, "publishedAt": "2026-10-01T07:45:02.965Z"},
                               {"id": 999, "publishedAt": "2026-10-01T07:45:04.627Z"},
                           ]))
        r = a._enqueue_one(URL)
        self.assertTrue(r["paid"])
        self.assertFalse(r["ok"])
        a.dl.add_task.assert_not_called()

    def test_parse_urls_marks_paid_without_task(self):
        a = self.api(version(paidAccess={"permanent": True}),
                     model(hasActivePaidAccess=True))
        out = a.parse_urls([URL])
        self.assertTrue(out["started"])
        for _ in range(200):
            state = a._parse_state
            if state.get("finished") or not state.get("running"):
                break
            time.sleep(0.01)
        item = a._parse_state["items"][0]
        self.assertTrue(item["paid"])
        self.assertIn("永久", item["msg"])
        a.dl.add_task.assert_not_called()


if __name__ == "__main__":
    unittest.main()
