# -*- coding: utf-8 -*-
"""扩展状态上收桌面端的纯函数回归（契约 docs/ext-state-contract.md §2 §4）。

不起 HTTP、不碰浏览器：桥端点的行为在 tests/test_browser_ext_state.py 里验。
所有落盘都在临时数据目录，绝不写用户真实的 user_config.json。
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import ext_state


def record(**extra):
    base = {"modelId": "123", "modelVersionId": "456", "modelName": "M",
            "modelVer": "v1", "archiveTime": "2026-01-01T00:00:00.000Z"}
    base.update(extra)
    return base


class SanitizeConfigTests(unittest.TestCase):
    def test_defaults_are_complete(self):
        clean, warnings = config.sanitize_ext_config({})
        self.assertEqual(sorted(clean), sorted(config.EXT_CONFIG_DEFAULTS))
        self.assertEqual(warnings, [])

    def test_valid_values_pass_through(self):
        clean, warnings = config.sanitize_ext_config(
            {"coverSaveMode": "image", "maxPics": 7, "globalConcurrency": 16,
             "downloadVideos": False, "autoConfirmDuplicate": True,
             "fallbackDirPrefix": "My Archive"})
        self.assertEqual(clean["coverSaveMode"], "image")
        self.assertEqual(clean["maxPics"], 7)
        self.assertEqual(clean["globalConcurrency"], 16)
        self.assertIs(clean["downloadVideos"], False)
        self.assertIs(clean["autoConfirmDuplicate"], True)
        self.assertEqual(warnings, [])

    def test_bad_enum_int_and_bool_each_warn_and_keep_others(self):
        """非法值只废自己那一项：一次写入不该因为一个字符串丢掉其余开关。"""
        clean, warnings = config.sanitize_ext_config(
            {"coverSaveMode": "pdf", "maxPics": "abc", "downloadImages": "yes",
             "downloadVideos": True})
        self.assertEqual(clean["coverSaveMode"], "video")
        self.assertEqual(clean["maxPics"], 100)
        self.assertIs(clean["downloadImages"], True)
        self.assertIs(clean["downloadVideos"], True)
        self.assertEqual(len(warnings), 3, warnings)

    def test_int_bounds_are_clamped(self):
        self.assertEqual(config.sanitize_ext_config({"maxPics": 99999})[0]["maxPics"], 1000)
        self.assertEqual(config.sanitize_ext_config({"maxPics": -5})[0]["maxPics"], 0)
        self.assertEqual(config.sanitize_ext_config({"globalConcurrency": 0})[0]["globalConcurrency"], 1)
        self.assertEqual(config.sanitize_ext_config({"globalConcurrency": 99})[0]["globalConcurrency"], 16)

    def test_unknown_key_is_dropped_and_warned(self):
        clean, warnings = config.sanitize_ext_config({"shell": "rm -rf"})
        self.assertNotIn("shell", clean)
        self.assertIn("已忽略未知配置项 shell", warnings[0])

    def test_non_dict_input_is_treated_as_empty(self):
        for bad in (None, "x", 7, ["a"]):
            clean, warnings = config.sanitize_ext_config(bad)
            self.assertEqual(clean, config.EXT_CONFIG_DEFAULTS)
            self.assertEqual(warnings, [])

    def test_prefix_matrix(self):
        good = ["CivitaiArchive", "My_Archive-2.0", "My Archive", "Archive.2", "A" * 64]
        bad = ["", " ", "../evil", "..evil", "a/../../b", "a\\b", "C:\\archive", "a:b", "a|b",
               ".hidden", "tail.", " lead", "trail ", "归档", "A" * 65, "nul", "NUL.txt",
               "COM1", "aux", "con.x"]
        for value in good:
            self.assertTrue(config.is_safe_dir_prefix(value), value)
        for value in bad:
            self.assertFalse(config.is_safe_dir_prefix(value), repr(value))

    def test_prefix_that_escapes_dir_is_replaced_by_default_with_warning(self):
        clean, warnings = config.sanitize_ext_config({"fallbackDirPrefix": "../outside"})
        self.assertEqual(clean["fallbackDirPrefix"], config.EXT_CONFIG_PREFIX_DEFAULT)
        self.assertTrue(any("fallbackDirPrefix" in w for w in warnings))

    def test_bool_like_int_is_not_accepted_as_int(self):
        """maxPics=True 不能悄悄变成 1 张图：布尔走布尔那条判据，整数表里拒掉并告警。"""
        clean, warnings = config.sanitize_ext_config({"maxPics": True})
        self.assertEqual(clean["maxPics"], 100)
        self.assertTrue(any("maxPics" in w for w in warnings))

    def test_intercept_downloads_switch(self):
        clean, warnings = config.sanitize_ext_config({"interceptDownloads": True})
        self.assertIs(clean["interceptDownloads"], True)
        self.assertEqual(warnings, [])
        clean, warnings = config.sanitize_ext_config({"interceptDownloads": "yes"})
        self.assertIs(clean["interceptDownloads"], False)
        self.assertTrue(any("interceptDownloads" in w for w in warnings))


class NormalizeInConfigTests(unittest.TestCase):
    def test_empty_ext_config_is_filled(self):
        cfg = {"ext_config": {}}
        config.normalize_ext_config(cfg)
        self.assertEqual(cfg["ext_config"], config.EXT_CONFIG_DEFAULTS)

    def test_missing_key_is_filled(self):
        cfg = {}
        config.normalize_ext_config(cfg)
        self.assertEqual(cfg["ext_config"], config.EXT_CONFIG_DEFAULTS)

    def test_ext_config_is_a_declared_default(self):
        self.assertIn("ext_config", config.DEFAULTS)


class ConfigAccessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cft-ext-state-")
        self.original = os.path.abspath(config.APP_DIR)
        config.use_data_directory(self.tmp)
        ext_state.reset_state_for_tests()

    def tearDown(self):
        config.use_data_directory(self.original)
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_get_config_clamps_dirty_disk_value(self):
        cfg = {"ext_config": {"maxPics": 10 ** 9, "extra": 1}}
        self.assertEqual(ext_state.get_config(cfg)["maxPics"], 1000)

    def test_patch_only_touches_keys_present_in_patch(self):
        cfg = {"ext_config": {"coverSaveMode": "image", "maxPics": 5}}
        saved, clean, warnings = ext_state.patch_config(cfg, {"coverSaveMode": "video"})
        self.assertTrue(saved)
        self.assertEqual(warnings, [])
        self.assertEqual(clean["coverSaveMode"], "video")
        self.assertEqual(clean["maxPics"], 5, "缺席的键不能被默认值顶掉")

    def test_patch_persists_to_user_config(self):
        cfg = config.load()
        ext_state.patch_config(cfg, {"autoConfirmDuplicate": True})
        disk = json.load(open(config.CONFIG_PATH, encoding="utf-8"))
        self.assertIs(disk["ext_config"]["autoConfirmDuplicate"], True)

    def test_patch_survives_reload(self):
        cfg = config.load()
        ext_state.patch_config(cfg, {"globalConcurrency": 9})
        self.assertEqual(config.load()["ext_config"]["globalConcurrency"], 9)

    def test_broken_patch_is_rejected_but_write_still_ok(self):
        cfg = config.load()
        saved, clean, warnings = ext_state.patch_config(cfg, {"fallbackDirPrefix": "../x"})
        self.assertTrue(saved)
        self.assertEqual(clean["fallbackDirPrefix"], config.EXT_CONFIG_PREFIX_DEFAULT)
        self.assertTrue(warnings)


class RecordShapeTests(unittest.TestCase):
    def test_ids_are_mandatory(self):
        self.assertIsNone(ext_state.sanitize_record({"modelVersionId": "1"}))
        self.assertIsNone(ext_state.sanitize_record({"modelId": "1"}))
        self.assertIsNone(ext_state.sanitize_record("not a dict"))
        self.assertIsNone(ext_state.sanitize_record(None))

    def test_unknown_fields_are_dropped(self):
        rec = ext_state.sanitize_record(record(cookie="session-secret", nested={"a": 1}))
        self.assertNotIn("cookie", rec)
        self.assertNotIn("nested", rec)
        self.assertEqual(sorted(rec), sorted([
            "modelId", "modelVersionId", "modelName", "modelVer", "dirName", "destDir",
            "archiveTime", "modelFile", "commentCount", "imgCount", "picCount",
            "videoCount", "hasModelFile"]))

    def test_text_fields_are_stripped_truncated_and_nul_free(self):
        rec = ext_state.sanitize_record(record(modelName="  " + "x" * 400,
                                               dirName="a\x00b" * 300,
                                               destDir="  /dev/null  "))
        self.assertEqual(len(rec["modelName"]), 300)
        self.assertNotIn("\x00", rec["dirName"])
        self.assertEqual(rec["destDir"], "/dev/null")

    def test_counts_clamp_and_reject_bools(self):
        rec = ext_state.sanitize_record(record(imgCount="12", commentCount=True,
                                               picCount=-3, videoCount=10 ** 9))
        self.assertEqual(rec["imgCount"], 12)
        self.assertEqual(rec["commentCount"], 0)
        self.assertEqual(rec["picCount"], 0)
        self.assertEqual(rec["videoCount"], ext_state._COUNT_MAX)

    def test_missing_or_broken_time_uses_server_time(self):
        rec = ext_state.sanitize_record(record(archiveTime="昨天"))
        self.assertRegex(rec["archiveTime"], r"^\d{4}-\d{2}-\d{2}T")
        self.assertEqual(ext_state.sanitize_record({"modelId": "1", "modelVersionId": "2"})
                         ["hasModelFile"], False)

    def test_key_is_model_and_version(self):
        self.assertEqual(ext_state.record_key(record()), "123@456")


class MergeHistoryTests(unittest.TestCase):
    def test_newer_archive_time_wins(self):
        rows, changed = ext_state.merge_records([record(archiveTime="2026-01-01T00:00:00.000Z", imgCount=1)],
                                                [record(archiveTime="2026-02-01T00:00:00.000Z", imgCount=9)])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["imgCount"], 9)
        self.assertEqual(changed, 1)

    def test_older_and_identical_are_noops(self):
        current = [record(archiveTime="2026-05-01T00:00:00.000Z")]
        rows, changed = ext_state.merge_records(current, [record(archiveTime="2026-04-01T00:00:00.000Z")])
        self.assertEqual(rows[0]["archiveTime"], "2026-05-01T00:00:00.000Z")
        self.assertEqual(changed, 0)
        rows, changed = ext_state.merge_records(current, current)
        self.assertEqual(changed, 0)

    def test_equal_time_still_replaces(self):
        """同 archiveTime 以下一次的为准：批量重跑同一条不该因为「不比新的」而留旧形状。"""
        rows, changed = ext_state.merge_records([record(imgCount=1)], [record(imgCount=2)])
        self.assertEqual(rows[0]["imgCount"], 2)
        self.assertEqual(changed, 1)

    def test_different_versions_coexist(self):
        rows, _ = ext_state.merge_records([record()], [record(modelVersionId="789")])
        self.assertEqual(len(rows), 2)

    def test_sorted_newest_first_and_capped(self):
        rows, _ = ext_state.merge_records([], [record(modelVersionId=str(i),
                                                       archiveTime="2026-01-%02dT00:00:00.000Z" % i)
                                                for i in range(1, 26)], limit=10)
        self.assertEqual(len(rows), 10)
        self.assertEqual(rows[0]["archiveTime"], "2026-01-25T00:00:00.000Z")
        self.assertEqual(rows[-1]["archiveTime"], "2026-01-16T00:00:00.000Z")

    def test_bad_rows_in_a_batch_are_skipped_not_fatal(self):
        rows, changed = ext_state.merge_records([], [record(), {"modelId": "x"}, "junk"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(changed, 1)

    def test_limit_falls_back_when_nonsense(self):
        rows, _ = ext_state.merge_records([record()], [], limit=0)
        self.assertEqual(len(rows), 1)
        rows, _ = ext_state.merge_records([record()], [], limit="abc")
        self.assertEqual(len(rows), 1)


class HistoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cft-ext-hist-")
        self.original = os.path.abspath(config.APP_DIR)
        config.use_data_directory(self.tmp)
        ext_state.reset_state_for_tests()
        self.archive = os.path.join(self.tmp, "archive")
        os.makedirs(self.archive, exist_ok=True)

    def tearDown(self):
        config.use_data_directory(self.original)
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_mirror(self, rows):
        with open(os.path.join(self.archive, ext_state.LEGACY_MIRROR_NAME), "w", encoding="utf-8") as f:
            json.dump(rows, f)

    def test_append_persists_and_counts(self):
        out = ext_state.append_records(record(), roots=[self.archive])
        self.assertTrue(out["ok"])
        self.assertEqual((out["changed"], out["total"]), (1, 1))
        self.assertEqual(len(ext_state.load_history()), 1)

    def test_append_batch_is_capped(self):
        rows = [record(modelVersionId=str(i)) for i in range(ext_state.HISTORY_APPEND_MAX_ROWS + 20)]
        out = ext_state.append_records(rows, roots=[self.archive])
        self.assertEqual(out["total"], ext_state.HISTORY_APPEND_MAX_ROWS)

    def test_append_of_only_bad_records_is_a_silent_no_write(self):
        out = ext_state.append_records({"modelId": "only"}, roots=[self.archive])
        self.assertTrue(out["ok"])
        self.assertEqual(out["changed"], 0)
        self.assertFalse(os.path.isfile(ext_state.history_path()))

    def test_get_history_slices_and_validates_limit(self):
        ext_state.append_records([record(modelVersionId=str(i)) for i in range(3)], roots=[self.archive])
        out = ext_state.get_history(2, roots=[self.archive])
        self.assertEqual(out["total"], 3)
        self.assertEqual(len(out["records"]), 2)
        zero = ext_state.get_history(0, roots=[self.archive])
        self.assertEqual(zero["records"], [])
        self.assertEqual(zero["total"], 3)
        for bad in (ext_state.HISTORY_LIMIT + 1, -1, "x", None, True):
            self.assertRaises(ValueError, ext_state.get_history, bad, self.archive)

    def test_legacy_mirror_is_imported_once_when_desktop_file_absent(self):
        self._write_mirror([record(modelId="9", modelVersionId="9", archiveTime="2025-01-01T00:00:00.000Z")])
        out = ext_state.ensure_history([self.archive])
        self.assertEqual(out["imported"], 1)
        self.assertEqual(out["source"], os.path.join(self.archive, ext_state.LEGACY_MIRROR_NAME))
        self.assertEqual(len(ext_state.load_history()), 1)

    def test_import_runs_at_most_once_per_process(self):
        """第二次调用不能再扫一遍盘：救完之后镜像里的旧内容不该盖回用户刚清的历史。"""
        self._write_mirror([record(modelId="9", modelVersionId="9")])
        ext_state.ensure_history([self.archive])
        self._write_mirror([record(modelId="10", modelVersionId="10")])
        ext_state.ensure_history([self.archive])
        self.assertEqual([ext_state.record_key(r) for r in ext_state.load_history()], ["9@9"])

    def test_existing_desktop_history_is_never_overwritten_by_mirror(self):
        ext_state.append_records(record(modelId="1", modelVersionId="1"), roots=[self.archive])
        ext_state.reset_state_for_tests()
        self._write_mirror([record(modelId="2", modelVersionId="2")])
        out = ext_state.ensure_history([self.archive])
        self.assertEqual(out["imported"], 0)
        self.assertEqual(ext_state.record_key(ext_state.load_history()[0]), "1@1")

    def test_cleared_history_does_not_come_back(self):
        """文件在但内容为空 = 用户清空过，镜像不能把它复活。"""
        ext_state.save_history([])
        ext_state.reset_state_for_tests()
        self._write_mirror([record()])
        self.assertEqual(ext_state.ensure_history([self.archive])["imported"], 0)
        self.assertEqual(ext_state.load_history(), [])

    def test_mirror_scan_tolerates_missing_broken_and_foreign_roots(self):
        self.assertEqual(ext_state.ensure_history([""] )["imported"], 0)
        self.assertEqual(ext_state.ensure_history([os.path.join(self.tmp, "nope")])["imported"], 0)
        with open(os.path.join(self.archive, ext_state.LEGACY_MIRROR_NAME), "w", encoding="utf-8") as f:
            f.write('{"not": "a list"}')
        ext_state.reset_state_for_tests()
        self.assertEqual(ext_state.ensure_history([self.archive])["imported"], 0)
        with open(os.path.join(self.archive, ext_state.LEGACY_MIRROR_NAME), "wb") as f:
            f.write(b"\xff\xfe broken")
        ext_state.reset_state_for_tests()
        self.assertEqual(ext_state.ensure_history([self.archive])["imported"], 0)

    def test_first_root_with_a_list_wins(self):
        other = os.path.join(self.tmp, "other")
        os.makedirs(other, exist_ok=True)
        self._write_mirror([record(modelId="1", modelVersionId="1")])
        with open(os.path.join(other, ext_state.LEGACY_MIRROR_NAME), "w", encoding="utf-8") as f:
            json.dump([record(modelId="2", modelVersionId="2")], f)
        out = ext_state.ensure_history([self.archive, other])
        self.assertEqual(out["source"], os.path.join(self.archive, ext_state.LEGACY_MIRROR_NAME))
        self.assertEqual(out["imported"], 1)

    def test_corrupt_history_file_falls_back_to_backup(self):
        ext_state.append_records(record(), roots=[self.archive])
        ext_state.append_records(record(modelVersionId="2"), roots=[self.archive])
        with open(ext_state.history_path(), "w", encoding="utf-8") as f:
            f.write("{ half written")
        rows = ext_state.load_history()
        self.assertEqual(len(rows), 1, "写坏时要读回 .bak，而不是把历史当成空")

    def test_history_path_follows_data_directory_move(self):
        moved = os.path.join(self.tmp, "moved")
        os.makedirs(moved, exist_ok=True)
        config.use_data_directory(moved)
        self.assertEqual(ext_state.history_path(), os.path.join(moved, ext_state.HISTORY_NAME))


if __name__ == "__main__":
    unittest.main(verbosity=2)
