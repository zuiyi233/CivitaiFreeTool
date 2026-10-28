# -*- coding: utf-8 -*-
"""下载完成自动入库：脏位、自动扫描与落点可见性警告（不自动搬文件）。"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import downloader
import webui


def make_api(cfg=None):
    a = webui.Api.__new__(webui.Api)
    a.cfg = {**(cfg or {})}
    a.log_error = Mock()
    a.dl = Mock()
    a.dl.tasks = []
    a.dl._lock = __import__("threading").RLock()
    a.dl.save_tasks = Mock()
    a.model_rows = []
    a.mm_scan_state = {"running": False, "rows": [], "msg": "", "roots": []}
    a._mm_dirty = False
    return a


class VisibilityWarningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.models = self.root / "models"
        self.comfy = self.models / "comfy"
        self.outside = self.root / "outside"
        for d in (self.models, self.comfy, self.outside):
            d.mkdir(parents=True)

    def api(self, **cfg):
        base = {"models_dir": str(self.models), "models_dirs": [str(self.models)],
                "comfyui_models_root": str(self.comfy)}
        base.update(cfg)
        return make_api(base)

    def touch(self, folder, name="a.safetensors"):
        p = Path(folder) / name
        p.write_bytes(b"w")
        return str(p)

    def test_inside_models_root_has_no_warning(self):
        a = self.api()
        self.assertEqual(a._task_visibility_warning(self.touch(self.models)), "")

    def test_inside_comfy_root_but_not_models_root_warns(self):
        a = self.api(models_dir=str(self.root / "other"), models_dirs=[str(self.root / "other")])
        warning = a._task_visibility_warning(self.touch(self.comfy))
        self.assertIn("ComfyUI 模型根", warning)
        self.assertIn("模型列表看不到", warning)

    def test_outside_both_warns_and_does_not_move(self):
        a = self.api()
        path = self.touch(self.outside)
        warning = a._task_visibility_warning(path)
        self.assertIn("不在模型管理/ComfyUI", warning)
        self.assertTrue(os.path.isfile(path))

    def test_missing_file_is_silent(self):
        a = self.api()
        self.assertEqual(a._task_visibility_warning(str(self.outside / "nope.safetensors")), "")


class DirtyFlagTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.models = self.root / "models"
        self.models.mkdir()
        (self.models / "demo.safetensors").write_bytes(b"w")

    def api(self):
        a = make_api({"models_dir": str(self.models), "models_dirs": [str(self.models)],
                      "hidden_model_folders": [], "show_root_models": True})
        a.mm_scan_state = {"running": False, "rows": [], "msg": "", "roots": []}
        return a

    def wait_scan(self, a, timeout=8.0):
        t0 = time.time()
        while time.time() - t0 < timeout:
            state = a.get_scan_state()
            if not state["running"]:
                return state
            time.sleep(0.02)
        return a.get_scan_state()

    def test_state_exposes_dirty_and_scan_clears_it(self):
        a = self.api()
        a._mark_models_dirty("download")
        self.assertTrue(a.get_scan_state()["dirty"])
        self.assertEqual(a.scan_models().get("started"), True)
        state = self.wait_scan(a)
        self.assertFalse(state["dirty"])
        self.assertGreaterEqual(state["total"], 1)

    def test_scan_failure_keeps_dirty(self):
        a = self.api()
        a._mark_models_dirty("download")
        with patch.object(webui.Api, "_model_roots_with_status",
                          side_effect=RuntimeError("boom")):
            self.assertTrue(a.scan_models().get("started"))
            state = self.wait_scan(a)
        self.assertIn("扫描失败", state["msg"])
        self.assertTrue(state["dirty"])

    def test_get_tasks_exposes_visibility_warning(self):
        a = self.api()
        task = downloader.DownloadTask("https://example.invalid/f", str(self.root), "a.safetensors")
        task.info["visibility_warning"] = "模型列表看不到"
        a.dl.tasks = [task]
        self.assertEqual(a.get_tasks()[0]["visibility_warning"], "模型列表看不到")
        task.info.pop("visibility_warning")
        self.assertEqual(a.get_tasks()[0]["visibility_warning"], "")

    def test_routing_scan_includes_comfy_root(self):
        comfy = self.root / "comfy"
        (comfy / "loras").mkdir(parents=True)
        (comfy / "loras" / "routed.safetensors").write_bytes(b"w")
        a = make_api({"models_dir": str(self.models), "models_dirs": [str(self.models)],
                      "comfyui_models_root": str(comfy), "route_by_type": True,
                      "hidden_model_folders": [], "show_root_models": True})
        a.mm_scan_state = {"running": False, "rows": [], "msg": "", "roots": []}
        self.assertTrue(a.scan_models().get("started"))
        state = self.wait_scan(a)
        paths = {row["path"] for row in a.model_rows}
        self.assertTrue(any(p.startswith(str(comfy)) for p in paths), paths)
        self.assertEqual(state["total"], 2)

    def test_routing_off_does_not_scan_comfy_root(self):
        comfy = self.root / "comfy"
        (comfy / "loras").mkdir(parents=True)
        (comfy / "loras" / "manual.safetensors").write_bytes(b"w")
        a = make_api({"models_dir": str(self.models), "models_dirs": [str(self.models)],
                      "comfyui_models_root": str(comfy), "route_by_type": False,
                      "hidden_model_folders": [], "show_root_models": True})
        a.mm_scan_state = {"running": False, "rows": [], "msg": "", "roots": []}
        self.assertTrue(a.scan_models().get("started"))
        state = self.wait_scan(a)
        self.assertEqual(state["total"], 1)
        self.assertFalse(any(str(comfy) in row["path"] for row in a.model_rows))

    def test_nested_scan_roots_do_not_duplicate_rows(self):
        comfy = self.root / "comfy"
        loras = comfy / "loras"
        loras.mkdir(parents=True)
        (loras / "nested.safetensors").write_bytes(b"w")
        a = make_api({"models_dir": str(loras), "models_dirs": [str(loras)],
                      "comfyui_models_root": str(comfy), "route_by_type": True,
                      "hidden_model_folders": [], "show_root_models": True})
        a.mm_scan_state = {"running": False, "rows": [], "msg": "", "roots": []}
        self.assertTrue(a.scan_models().get("started"))
        state = self.wait_scan(a)
        self.assertEqual(state["total"], 1, a.model_rows)


class FinishMarksDirtyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.models = self.root / "models"
        self.models.mkdir()
        self.file = self.models / "a.safetensors"
        self.file.write_bytes(b"weights")
        self.api = make_api({
            "gen_metadata": False, "download_cover": False,
            "archive_comments": False, "update_keep_old": "keep",
            "models_dir": str(self.models), "models_dirs": [str(self.models)],
            "comfyui_models_root": "",
        })
        self.api._cache_history_task = Mock()
        self.api._journal_update_status = Mock()
        self.task = downloader.DownloadTask("https://example.invalid/f", str(self.models),
                                            "a.safetensors", info={"meta": {"info": {"id": 1}}})
        self.task.status = downloader.ST_DONE
        self.api.dl.tasks = [self.task]

    def test_done_marks_dirty_and_sets_visibility(self):
        self.api._handle_dl_done(self.task)
        self.assertTrue(self.api._mm_dirty)
        self.assertEqual(self.task.info["visibility_warning"], "")

    def test_done_outside_roots_sets_warning(self):
        outside = self.root / "outside"
        outside.mkdir()
        target = outside / "a.safetensors"
        target.write_bytes(b"w")
        task = downloader.DownloadTask("https://example.invalid/f", str(outside),
                                       "a.safetensors", info={"meta": {"info": {"id": 1}}})
        task.status = downloader.ST_DONE
        self.api._handle_dl_done(task)
        self.assertIn("不在模型管理/ComfyUI", task.info["visibility_warning"])
        self.assertTrue(target.exists())          # 只警告，绝不自动搬

    def test_move_file_to_marks_dirty(self):
        dest = self.root / "dest"
        dest.mkdir()
        out = self.api.move_file_to(str(self.file), str(dest))
        self.assertTrue(out["ok"], out)
        self.assertTrue(self.api._mm_dirty)
        self.assertTrue((dest / "a.safetensors").exists())


if __name__ == "__main__":
    unittest.main()
