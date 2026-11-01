# -*- coding: utf-8 -*-
"""扩展状态端点（GET/POST /api/ext/config、/api/ext/history*）的真桥回归。

复用 test_browser_bridge 的桥实例与 req()，handler 用真的 webui.Api 方法
（只挂 __new__ 出来的最小实例，不建窗口），落盘全在临时数据目录。
判据来自 docs/ext-state-contract.md §3：谁能写、写坏了怎么办、幂等与恢复。
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app_state
import browser_bridge
import config
import data_storage
import ext_state
import webui
import test_browser_bridge as tbb

EXT_ORIGIN = "chrome-extension://cljlgpakghbofcdjbimchcmefdfnfdii"


def record(**extra):
    base = {"modelId": "123", "modelVersionId": "456", "modelName": "M",
            "modelVer": "v1", "archiveTime": "2026-01-01T00:00:00.000Z", "imgCount": 3}
    base.update(extra)
    return base


def register(app):
    browser_bridge.set_ext_state_handlers(
        config_get_fn=app.ext_config_get,
        config_patch_fn=app.ext_config_patch,
        history_append_fn=app.ext_history_append,
        history_get_fn=app.ext_history_get)


class _StateMixin(unittest.TestCase):
    """临时数据目录 + 最小 Api 实例；每个用例前重置「一次性导入」标记。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="cft-ext-state-bridge-")
        cls.original_app_dir = os.path.abspath(config.APP_DIR)
        config.use_data_directory(cls.tmp)
        cls.dl = os.path.join(cls.tmp, "dl")
        os.makedirs(cls.dl, exist_ok=True)
        cls.app = webui.Api.__new__(webui.Api)
        # 归档根/下载目录钉在临时目录里：DEFAULTS 里那两个值是仓库真实路径，
        # 不覆盖的话「旧镜像救回」那条会往仓库 downloads/ 里写文件。
        cls.app.cfg = dict(config.load(), archive_root=cls.dl, download_dir=cls.dl)
        register(cls.app)
        tbb.boot_bridge()

    @classmethod
    def tearDownClass(cls):
        browser_bridge.set_ext_state_handlers()
        config.use_data_directory(cls.original_app_dir)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        # 同类共用一个临时数据目录：每条用例从空历史起步，总数才可按预期断言
        ext_state.reset_state_for_tests()
        ext_state.save_history([])

    def req(self, path, method="GET", body=None, origin=EXT_ORIGIN):
        return tbb.req(path, method, body, origin=origin)


class ConfigEndpointTests(_StateMixin):
    def test_get_returns_the_nine_switches(self):
        st, d = self.req("/api/ext/config")
        self.assertEqual(st, 200, d)
        self.assertTrue(d["ok"])
        self.assertEqual(d["source"], "desktop")
        self.assertEqual(sorted(d["config"]), sorted(config.EXT_CONFIG_DEFAULTS))
        self.assertEqual(d["app_version"], webui.APP_VERSION)

    def test_patch_persists_into_user_config(self):
        """落点必须是 user_config.json：备份、恢复点、数据目录迁移都只认它。"""
        st, d = self.req("/api/ext/config", "POST", {"patch": {"maxPics": 9, "downloadVideos": False}})
        self.assertEqual(st, 200, d)
        self.assertEqual(d["config"]["maxPics"], 9)
        self.assertIs(d["config"]["downloadVideos"], False)
        disk = json.load(open(config.CONFIG_PATH, encoding="utf-8"))
        self.assertEqual(disk["ext_config"]["maxPics"], 9)
        # 没提的键保持桌面原值，不能被默认值顶掉
        self.assertEqual(disk["ext_config"]["coverSaveMode"], "video")

    def test_patch_clamps_each_bad_value_and_keeps_the_rest(self):
        st, d = self.req("/api/ext/config", "POST", {"patch": {
            "coverSaveMode": "pdf", "maxPics": "abc", "downloadImages": "yes",
            "globalConcurrency": 2}})
        self.assertEqual(st, 200, d)
        self.assertTrue(d["ok"])
        cfg = d["config"]
        self.assertEqual(cfg["coverSaveMode"], "video")
        self.assertEqual(cfg["maxPics"], 100)
        self.assertIs(cfg["downloadImages"], True)
        self.assertEqual(cfg["globalConcurrency"], 2)
        self.assertEqual(len(d["warnings"]), 3, d["warnings"])

    def test_escaping_dir_prefix_is_replaced_not_written(self):
        st, d = self.req("/api/ext/config", "POST", {"patch": {"fallbackDirPrefix": "../../outside"}})
        self.assertEqual(st, 200, d)
        self.assertEqual(d["config"]["fallbackDirPrefix"], config.EXT_CONFIG_PREFIX_DEFAULT)
        self.assertTrue(any("fallbackDirPrefix" in w for w in d["warnings"]))
        self.assertNotIn("outside", json.load(open(config.CONFIG_PATH, encoding="utf-8")))

    def test_unknown_keys_are_dropped_with_warning(self):
        st, d = self.req("/api/ext/config", "POST", {"patch": {"api_key": "nope", "maxPics": 8}})
        self.assertEqual(st, 200, d)
        self.assertNotIn("api_key", d["config"])
        self.assertIn("已忽略未知配置项 api_key", " ".join(d["warnings"]))

    def test_empty_patch_is_a_read(self):
        st, d = self.req("/api/ext/config", "POST", {"patch": {}})
        self.assertEqual(st, 200, d)
        self.assertEqual(d["config"], config.EXT_CONFIG_DEFAULTS)

    def test_missing_patch_field_still_writes_defaults(self):
        st, d = self.req("/api/ext/config", "POST", {})
        self.assertEqual(st, 200, d)
        self.assertEqual(sorted(d["config"]), sorted(config.EXT_CONFIG_DEFAULTS))

    def test_oversize_body_is_413(self):
        pad = "x" * (browser_bridge.EXT_CONFIG_MAX_BYTES + 1)
        st, d = self.req("/api/ext/config", "POST", {"patch": {"maxPics": 1, "pad": pad}})
        self.assertEqual(st, 413, d)
        self.assertEqual(d["limit_bytes"], browser_bridge.EXT_CONFIG_MAX_BYTES)

    def test_non_object_body_is_400(self):
        st, d = self.req("/api/ext/config", "POST", [1, 2])
        self.assertEqual(st, 400, d)

    def test_malformed_json_is_400(self):
        st, d = self._raw_post("/api/ext/config", b"{not json", EXT_ORIGIN)
        self.assertEqual(st, 400, d)

    def test_web_origin_cannot_write_switches(self):
        """写侧只认扩展来源：普通网页（哪怕打得到回环端口）不能改桌面里的扩展开关。"""
        st, d = self.req("/api/ext/config", "POST", {"patch": {"maxPics": 3}},
                         origin="https://civitai.red")
        self.assertEqual(st, 403, d)
        st, d = self.req("/api/ext/config", "POST", {"patch": {"maxPics": 3}},
                         origin="http://localhost:9999")
        self.assertEqual(st, 403, d)

    def test_firefox_extension_origin_can_write(self):
        st, d = self.req("/api/ext/config", "POST", {"patch": {"maxPics": 11}},
                         origin="moz-extension://11111111111111111111111111111111")
        self.assertEqual(st, 200, d)
        self.assertEqual(d["config"]["maxPics"], 11)

    def _raw_post(self, path, payload, origin):
        url = "http://127.0.0.1:%d%s" % (tbb.PORT, path)
        r = urllib.request.Request(url, data=payload, method="POST")
        r.add_header("Origin", origin)
        r.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))


class HistoryEndpointTests(_StateMixin):
    def test_append_single_and_report_totals(self):
        st, d = self.req("/api/ext/history/append", "POST", record())
        self.assertEqual(st, 200, d)
        self.assertTrue(d["ok"])
        self.assertEqual((d["changed"], d["total"]), (1, 1))

    def test_append_is_idempotent_per_model_version(self):
        self.req("/api/ext/history/append", "POST", record())
        st, d = self.req("/api/ext/history/append", "POST", record())
        self.assertEqual((d["changed"], d["total"]), (0, 1))
        older = record(archiveTime="2025-01-01T00:00:00.000Z", imgCount=99)
        st, d = self.req("/api/ext/history/append", "POST", older)
        self.assertEqual(d["changed"], 0)
        st, d = self.req("/api/ext/history")
        self.assertEqual(d["records"][0]["imgCount"], 3, "旧 archiveTime 不能覆盖新值")

    def test_newer_time_replaces(self):
        self.req("/api/ext/history/append", "POST", record())
        st, d = self.req("/api/ext/history/append", "POST",
                         record(archiveTime="2026-06-01T00:00:00.000Z", imgCount=8))
        self.assertEqual(d["changed"], 1)
        st, d = self.req("/api/ext/history")
        self.assertEqual(d["records"][0]["imgCount"], 8)

    def test_records_wrapper_batch(self):
        st, d = self.req("/api/ext/history/append", "POST",
                         {"records": [record(), record(modelVersionId="789")]})
        self.assertEqual(st, 200, d)
        self.assertEqual(d["total"], 2)

    def test_unknown_and_sensitive_fields_never_reach_disk(self):
        st, d = self.req("/api/ext/history/append", "POST",
                         record(cookie="session", apiKey="k", html="<script>", extra={"a": 1}))
        self.assertEqual(st, 200, d)
        saved = ext_state.load_history()[0]
        self.assertEqual(sorted(saved), sorted([
            "modelId", "modelVersionId", "modelName", "modelVer", "dirName", "destDir",
            "archiveTime", "modelFile", "commentCount", "imgCount", "picCount",
            "videoCount", "hasModelFile"]))
        self.assertNotIn("cookie", json.dumps(saved))

    def test_record_without_ids_is_dropped_without_writing(self):
        before = self.req("/api/ext/history")
        st, d = self.req("/api/ext/history/append", "POST", {"modelName": "no ids"})
        self.assertEqual(st, 200, d)
        self.assertEqual((d["ok"], d["changed"]), (True, 0))
        self.assertEqual(d["total"], before[1]["total"], "整条丢掉后总数不该变")
        self.assertEqual(ext_state.load_history(), before[1]["records"])

    def test_get_history_default_and_explicit_limit(self):
        self.req("/api/ext/history/append", "POST",
                 {"records": [record(modelVersionId=str(i)) for i in range(4)]})
        st, d = self.req("/api/ext/history")
        self.assertEqual(st, 200, d)
        self.assertEqual((d["total"], len(d["records"])), (4, 4))
        st, d = self.req("/api/ext/history?limit=2")
        self.assertEqual(len(d["records"]), 2)
        st, d = self.req("/api/ext/history?limit=0")
        self.assertEqual((d["total"], d["records"]), (4, []))

    def test_get_history_rejects_bad_limit(self):
        st, d = self.req("/api/ext/history?limit=%d" % (ext_state.HISTORY_LIMIT + 1))
        self.assertEqual(st, 400, d)
        st, d = self.req("/api/ext/history?limit=-1")
        self.assertEqual(st, 400, d)
        st, d = self.req("/api/ext/history?limit=abc")
        self.assertEqual(st, 400, d)

    def test_oversize_batch_is_413(self):
        pad = "x" * (browser_bridge.EXT_HISTORY_MAX_BYTES + 1)
        st, d = self.req("/api/ext/history/append", "POST", record(modelName=pad))
        self.assertEqual(st, 413, d)
        self.assertEqual(d["limit_bytes"], browser_bridge.EXT_HISTORY_MAX_BYTES)

    def test_web_origin_cannot_write_history(self):
        st, d = self.req("/api/ext/history/append", "POST", record(), origin="https://civitai.red")
        self.assertEqual(st, 403, d)

    def test_read_is_open_to_local_pages(self):
        """读侧沿用全局来源白名单：本机页面与无来源工具都要能查历史。"""
        for origin in ("", "null", "http://127.0.0.1:%d" % tbb.PORT):
            st, d = self.req("/api/ext/history", origin=origin or None)
            self.assertEqual(st, 200, (origin, d))

    def test_legacy_mirror_is_rescued_through_the_endpoint(self):
        """只写不读的死端就此接上：桌面历史还没建立时，从归档根的旧镜像救回存量。"""
        root = self.app.cfg["download_dir"]
        os.makedirs(root, exist_ok=True)
        with open(os.path.join(root, ext_state.LEGACY_MIRROR_NAME), "w", encoding="utf-8") as f:
            json.dump([record(modelId="900", modelVersionId="901")], f)
        if os.path.isfile(ext_state.history_path()):
            os.remove(ext_state.history_path())
        st, d = self.req("/api/ext/history")
        self.assertEqual(st, 200, d)
        self.assertEqual(d["imported"], 1)
        self.assertEqual(d["records"][0]["modelId"], "900")


class NotReadyTests(unittest.TestCase):
    """没注册 handler 时端点回 500，不影响桥的其他路由。"""

    def setUp(self):
        browser_bridge.set_ext_state_handlers()

    def tearDown(self):
        # 别的用例类可能已经跑完，不能假设它们的注册还在；拿得到就复原，拿不到说明本轮已无人使用
        if getattr(_StateMixin, "app", None) is not None:
            register(_StateMixin.app)

    def _get(self, path):
        return tbb.req(path, origin=EXT_ORIGIN)

    def test_get_config_not_ready(self):
        st, d = self._get("/api/ext/config")
        self.assertEqual(st, 500, d)
        self.assertIn("未就绪", d["msg"])

    def test_history_get_not_ready(self):
        self.assertEqual(self._get("/api/ext/history")[0], 500)

    def test_post_config_not_ready(self):
        st, d = tbb.req("/api/ext/config", "POST", {"patch": {}}, origin=EXT_ORIGIN)
        self.assertEqual(st, 500, d)

    def test_post_history_not_ready(self):
        st, d = tbb.req("/api/ext/history/append", "POST", record(), origin=EXT_ORIGIN)
        self.assertEqual(st, 500, d)


class WiringTests(unittest.TestCase):
    """备份/恢复/迁移三条既有链路都要认这两份新状态，否则「上收」只是换了个会丢的地方。"""

    def test_history_file_is_in_backup_and_migration_lists(self):
        labels = {name: (label, kind) for name, label, kind in app_state.STATE_FILES}
        self.assertIn(ext_state.HISTORY_NAME, labels)
        self.assertEqual(labels[ext_state.HISTORY_NAME], ("扩展归档历史", "list"))
        self.assertIn(ext_state.HISTORY_NAME, data_storage.JSON_NAMES)

    def test_switches_live_in_user_config_not_a_new_file(self):
        self.assertIn("ext_config", config.DEFAULTS)

    def test_webui_registers_the_handlers_defensively(self):
        source = Path(webui.__file__).read_text(encoding="utf-8")
        self.assertIn("set_ext_state_handlers", source)
        self.assertIn('getattr(browser_bridge, "set_ext_state_handlers", None)', source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
