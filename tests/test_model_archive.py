# -*- coding: utf-8 -*-
"""模型归档：计划只读、整批校验、主文件+侧车移动、清单与恢复、失败回滚。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import model_archive
import webui


def touch(path, content=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(content)
    return path


class ArchivePlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "models")
        self.archive = os.path.join(self.tmp.name, "archive")
        self.other = os.path.join(self.tmp.name, "other")
        os.makedirs(self.root)
        os.makedirs(self.archive)
        os.makedirs(self.other)
        self.model = touch(os.path.join(self.root, "checkpoints", "a.safetensors"), b"model")
        self.info = touch(os.path.join(self.root, "checkpoints", "a.info.json"), b"{}")
        self.preview = touch(os.path.join(self.root, "checkpoints", "a.preview.png"), b"img")
        self.images = os.path.join(self.root, "checkpoints", "a.images")
        touch(os.path.join(self.images, "x.png"), b"img")
        self.manifest = os.path.join(self.tmp.name, "data", "model_archive.json")
        os.makedirs(os.path.dirname(self.manifest))
        self.rows = [{"path": self.model, "name": "a.safetensors", "type": "Checkpoint"}]

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, paths=None, **kwargs):
        return model_archive.plan(
            paths if paths is not None else [self.model], self.rows,
            [self.root], self.archive, manifest=kwargs.pop("manifest", None),
            **kwargs)

    def make_junction(self, link, target):
        if os.name != "nt":
            self.skipTest("仅 Windows 支持 junction 语义")
        proc = subprocess.run(["cmd", "/c", "mklink", "/J", link, target],
                              capture_output=True, text=True)
        if proc.returncode != 0 or not os.path.exists(link):
            self.skipTest("当前环境不允许创建 junction")

    def test_dir_state_rejects_unsafe_locations(self):
        self.assertFalse(model_archive.dir_state("", [self.root])["valid"])
        missing = model_archive.dir_state(os.path.join(self.tmp.name, "nope"), [self.root])
        self.assertIn("不存在", missing["reason"])
        inside_dir = os.path.join(self.root, "store")
        os.makedirs(inside_dir)
        inside = model_archive.dir_state(inside_dir, [self.root])
        self.assertIn("模型根之内", inside["reason"])
        forbidden = model_archive.dir_state(self.archive, [self.root], [self.tmp.name])
        self.assertIn("源码或应用数据目录", forbidden["reason"])
        self.assertTrue(model_archive.dir_state(self.archive, [self.root])["valid"])
        link = os.path.join(self.tmp.name, "link-archive")
        self.make_junction(link, self.archive)
        self.assertIn("链接", model_archive.dir_state(link, [self.root])["reason"])

    def test_plan_is_read_only_and_lists_bundle(self):
        before = sorted(os.listdir(self.root))
        out = self.plan()
        self.assertEqual(len(out["items"]), 1)
        item = out["items"][0]
        self.assertEqual(item["target"],
                         os.path.join(self.archive, "models", "checkpoints", "a.safetensors"))
        self.assertEqual(sorted(side["suffix"] for side in item["sidecars"]),
                         [".images", ".info.json", ".preview.png"])
        self.assertEqual(item["bundle_bytes"], 5 + 2 + 3)
        self.assertEqual(item["sha_state"], "unknown")
        self.assertEqual(out["totals"]["sidecars"], 3)
        self.assertEqual(sorted(os.listdir(self.root)), before)
        self.assertEqual(os.listdir(self.archive), [])

    def test_plan_rejects_outside_missing_non_weight_active_and_conflicts(self):
        other = touch(os.path.join(self.other, "x.safetensors"))
        txt = touch(os.path.join(self.root, "notes.txt"))
        model_b = touch(os.path.join(self.root, "loras", "b.safetensors"), b"bb")
        conflict = os.path.join(self.archive, "models", "loras", "b.safetensors")
        touch(conflict, b"old")
        manifest = {"items": [{"path": self.model, "archived_path": "D:/x.safetensors"}]}
        out = model_archive.plan(
            [other, txt, model_b, self.model,
             os.path.join(self.root, "gone.safetensors")],
            self.rows, [self.root], self.archive, active_paths={os.path.normcase(model_b)},
            manifest=manifest)
        reasons = {os.path.basename(item["path"]): item["reason"] for item in out["rejected"]}
        self.assertIn("不在模型根内", reasons["x.safetensors"])
        self.assertIn("不是模型权重", reasons["notes.txt"])
        self.assertIn("正在下载中", reasons["b.safetensors"])
        self.assertIn("已在归档清单", reasons["a.safetensors"])
        self.assertEqual(out["items"], [])

        conflict_out = model_archive.plan([model_b], [], [self.root], self.archive)
        self.assertEqual(conflict_out["items"], [])
        self.assertIn("归档目标已存在", conflict_out["rejected"][0]["reason"])

    def test_plan_default_rejected_when_archive_unset(self):
        out = model_archive.plan([self.model], self.rows, [self.root], "")
        self.assertFalse(out["archive"]["valid"])
        self.assertIn("尚未设置归档目录", out["rejected"][0]["reason"])

    def test_plan_uses_fresh_hash_only(self):
        sha = "a" * 64
        st = os.stat(self.model)
        hashes = {os.path.normcase(self.model): {"sha256": sha, "size": st.st_size,
                                                 "mtime": int(st.st_mtime_ns)}}
        item = self.plan(hashes=hashes)["items"][0]
        self.assertEqual((item["sha256"], item["sha_state"]), (sha, "known"))
        stale = {os.path.normcase(self.model): {"sha256": sha, "size": st.st_size,
                                                "mtime": int(st.st_mtime_ns) + 1}}
        item = self.plan(hashes=stale)["items"][0]
        self.assertEqual((item["sha256"], item["sha_state"]), ("", "unknown"))

    def test_apply_moves_bundle_and_writes_manifest(self):
        items = self.plan()["items"]
        out = model_archive.apply(items, self.manifest, now=1700000000)
        self.assertTrue(out["ok"], out)
        target = items[0]["target"]
        self.assertTrue(os.path.isfile(target))
        self.assertTrue(os.path.isfile(os.path.join(self.archive, "models", "checkpoints", "a.info.json")))
        self.assertTrue(os.path.isdir(os.path.join(self.archive, "models", "checkpoints", "a.images")))
        self.assertFalse(os.path.exists(self.model))
        self.assertFalse(os.path.exists(self.images))
        data = model_archive.load_manifest(self.manifest)
        self.assertEqual(len(data["items"]), 1)
        entry = data["items"][0]
        self.assertEqual(entry["path"], os.path.abspath(self.model))
        self.assertEqual(entry["archived_path"], target)
        self.assertEqual(entry["size"], 5)
        self.assertEqual(sorted(entry["sidecars"]), [".images", ".info.json", ".preview.png"])
        self.assertEqual(entry["archived_at"], 1700000000)

    def test_apply_rejects_whole_batch_without_moving(self):
        second = touch(os.path.join(self.root, "loras", "b.safetensors"), b"bb")
        items = self.plan([self.model, second])["items"]
        touch(items[1]["target"], b"old")
        out = model_archive.apply(items, self.manifest)
        self.assertFalse(out["ok"])
        self.assertIn("不再符合归档条件", out["msg"])
        self.assertTrue(os.path.isfile(self.model))
        self.assertTrue(os.path.isfile(second))
        self.assertFalse(os.path.exists(items[0]["target"]))

    def test_apply_rolls_back_on_move_failure(self):
        items = self.plan()["items"]
        real_move = model_archive._move
        calls = {"n": 0}

        def flaky(src, dst):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("模拟移动失败")
            return real_move(src, dst)

        with patch.object(model_archive, "_move", side_effect=flaky):
            out = model_archive.apply(items, self.manifest)
        self.assertFalse(out["ok"])
        self.assertIn("模拟移动失败", out["msg"])
        self.assertEqual(out["rolled_back"], 1)
        self.assertTrue(os.path.isfile(self.model))
        self.assertTrue(os.path.isfile(self.info))
        self.assertFalse(os.path.exists(items[0]["target"]))
        self.assertEqual(model_archive.load_manifest(self.manifest)["items"], [])

    def test_restore_round_trip_and_conflict(self):
        items = self.plan()["items"]
        model_archive.apply(items, self.manifest)
        data = model_archive.load_manifest(self.manifest)

        occupied = touch(self.model, b"new")
        blocked = model_archive.restore_candidates(data, [self.model])
        self.assertEqual(blocked["items"], [])
        self.assertIn("原位置已有同名文件", blocked["rejected"][0]["reason"])
        os.unlink(occupied)

        plan = model_archive.restore_candidates(data, [self.model])
        self.assertEqual(len(plan["items"]), 1)
        out = model_archive.apply_restore(plan["items"], self.manifest)
        self.assertTrue(out["ok"], out)
        with open(self.model, "rb") as f:
            self.assertEqual(f.read(), b"model")
        self.assertTrue(os.path.isfile(self.info))
        self.assertTrue(os.path.isdir(self.images))
        self.assertEqual(model_archive.load_manifest(self.manifest)["items"], [])

    def test_restore_missing_archive_and_missing_dir(self):
        items = self.plan()["items"]
        model_archive.apply(items, self.manifest)
        data = model_archive.load_manifest(self.manifest)
        os.unlink(data["items"][0]["archived_path"])
        gone = model_archive.restore_candidates(data, [self.model])
        self.assertIn("归档文件已不存在", gone["rejected"][0]["reason"])

    def test_restore_rolls_back_and_keeps_manifest_on_failure(self):
        items = self.plan()["items"]
        model_archive.apply(items, self.manifest)
        data = model_archive.load_manifest(self.manifest)
        plan = model_archive.restore_candidates(data, [self.model])
        real_move = model_archive._move
        calls = {"n": 0}

        def flaky(src, dst):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("模拟恢复失败")
            return real_move(src, dst)

        with patch.object(model_archive, "_move", side_effect=flaky):
            out = model_archive.apply_restore(plan["items"], self.manifest)
        self.assertFalse(out["ok"])
        self.assertFalse(os.path.exists(self.model))
        self.assertTrue(os.path.isfile(items[0]["target"]))
        self.assertEqual(len(model_archive.load_manifest(self.manifest)["items"]), 1)

    def test_manifest_tolerates_corruption_and_duplicates(self):
        self.assertEqual(model_archive.load_manifest(self.manifest)["items"], [])
        with open(self.manifest, "w", encoding="utf-8") as f:
            f.write("{not json")
        raw = model_archive.load_manifest(self.manifest)
        self.assertTrue(any("读取失败" in warning for warning in raw["warnings"]))
        with open(self.manifest, "w", encoding="utf-8") as f:
            json.dump({"version": 99, "items": []}, f)
        self.assertTrue(model_archive.load_manifest(self.manifest)["unsupported"])
        with open(self.manifest, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "items": [
                {"path": "C:/a.safetensors", "archived_path": "D:/a.safetensors",
                 "size": 1, "sidecars": [".json", ".nope"]},
                {"path": "C:/a.safetensors", "archived_path": "D:/b.safetensors"},
                {"path": "", "archived_path": "D:/c.safetensors"},
            ]}, f)
        data = model_archive.load_manifest(self.manifest)
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["items"][0]["sidecars"], [".json"])


class ArchiveApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        self.root = os.path.join(self.tmp.name, "models")
        self.archive = os.path.join(self.tmp.name, "archive")
        os.makedirs(self.data)
        os.makedirs(self.root)
        os.makedirs(self.archive)
        self.model = touch(os.path.join(self.root, "checkpoints", "a.safetensors"), b"model")
        self.info = touch(os.path.join(self.root, "checkpoints", "a.info.json"), b"{}")
        self.manifest = os.path.join(self.data, "model_archive.json")
        self.row = {"path": self.model, "name": "a.safetensors", "type": "Checkpoint"}
        self.patches = [
            patch.object(config, "APP_DIR", self.data),
            patch.object(config, "save", return_value=True),
            patch.object(config, "normalize_ui_preferences"),
            patch.object(webui.Api, "_models_roots", return_value=[self.root]),
            patch.object(webui.Api, "_archive_forbidden", return_value=[self.data]),
            patch.object(webui.Api, "_hash_index_path",
                         return_value=os.path.join(self.data, "missing-index.json")),
            patch.object(webui.Api, "_hash_active_paths", return_value=(set(), set())),
            patch.object(webui.Api, "_model_usage_data", return_value={
                "coverage": {"unused_reliable": True, "notes": []},
                "unused": [{"path": self.model}],
            }),
        ]
        for item in self.patches:
            item.start()
        self.api = webui.Api.__new__(webui.Api)
        self.api.cfg = {"archive_dir": ""}
        self.api.model_rows = [dict(self.row)]
        self.api.mm_scan_state = {"rows": list(self.api.model_rows)}
        self.api._model_index_cache = None
        self.api._model_index_key = None
        self.api._model_index_rows = None
        self.api._workflow_usage_cache = {}

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def call(self, method, *args):
        return json.loads(getattr(self.api, method)(*args))

    def test_state_is_read_only_and_settings_validate(self):
        before = sorted(os.listdir(self.data))
        state = self.call("model_archive_state")
        self.assertTrue(state["ok"], state)
        self.assertFalse(state["archive"]["valid"])
        self.assertEqual(state["items"], [])
        self.assertEqual(sorted(os.listdir(self.data)), before)

        inside_dir = os.path.join(self.root, "store")
        os.makedirs(inside_dir)
        bad = self.call("model_archive_settings", inside_dir)
        self.assertFalse(bad["ok"])
        self.assertIn("模型根之内", bad["msg"])
        ok = self.call("model_archive_settings", self.archive)
        self.assertTrue(ok["ok"], ok)
        self.assertEqual(self.api.cfg["archive_dir"], self.archive)
        off = self.call("model_archive_settings", "")
        self.assertTrue(off["ok"])
        self.assertEqual(self.api.cfg["archive_dir"], "")

    def test_plan_defaults_to_unused_and_reports_reliability(self):
        self.api.cfg["archive_dir"] = self.archive
        plan = self.call("model_archive_plan")
        self.assertTrue(plan["ok"], plan)
        self.assertFalse(plan["explicit"])
        self.assertEqual([item["path"] for item in plan["items"]], [os.path.abspath(self.model)])
        with patch.object(webui.Api, "_model_usage_data", return_value={
                "coverage": {"unused_reliable": False,
                             "notes": ["资源库没有可用的已解析条目"]},
                "unused": [{"path": self.model}]}):
            auto = self.call("model_archive_plan")
        self.assertFalse(auto["reliable"])
        self.assertEqual(auto["items"], [])
        self.assertTrue(any("未自动列出" in note for note in auto["notes"]))

    def test_apply_confirm_gate_then_moves_and_drops_rows(self):
        self.api.cfg["archive_dir"] = self.archive
        gate = self.call("model_archive_apply", [self.model], False)
        self.assertTrue(gate["need_confirm"])
        self.assertTrue(os.path.isfile(self.model))
        self.assertFalse(os.path.exists(self.manifest))

        made = self.call("model_archive_apply", [self.model], True)
        self.assertTrue(made["ok"], made)
        self.assertFalse(os.path.exists(self.model))
        self.assertTrue(os.path.isfile(os.path.join(
            self.archive, "models", "checkpoints", "a.safetensors")))
        self.assertEqual(self.api.model_rows, [])
        self.assertEqual(made["state"]["totals"]["count"], 1)
        self.assertEqual(made["state"]["items"][0]["restorable"], True)

    def test_apply_without_archive_dir_does_nothing(self):
        out = self.call("model_archive_apply", [self.model], True)
        self.assertFalse(out["ok"])
        self.assertIn("尚未设置归档目录", out["msg"])
        self.assertTrue(os.path.isfile(self.model))

    def test_restore_confirm_gate_and_round_trip(self):
        self.api.cfg["archive_dir"] = self.archive
        self.assertTrue(self.call("model_archive_apply", [self.model], True)["ok"])
        state = self.call("model_archive_state")
        self.assertEqual(state["items"][0]["path"], os.path.abspath(self.model))

        gate = self.call("model_archive_restore", [self.model], False)
        self.assertTrue(gate["need_confirm"])
        self.assertFalse(os.path.exists(self.model))

        made = self.call("model_archive_restore", [self.model], True)
        self.assertTrue(made["ok"], made)
        self.assertTrue(os.path.isfile(self.model))
        self.assertTrue(os.path.isfile(self.info))
        self.assertEqual(made["state"]["totals"]["count"], 0)
        self.assertIn("重新扫描", made["msg"])

    def test_restore_conflict_keeps_manifest(self):
        self.api.cfg["archive_dir"] = self.archive
        self.call("model_archive_apply", [self.model], True)
        touch(self.model, b"new")
        out = self.call("model_archive_restore", [self.model], True)
        self.assertFalse(out["ok"])
        self.assertIn("原位置已有同名文件", out["rejected"][0]["reason"])
        self.assertEqual(self.call("model_archive_state")["totals"]["count"], 1)


if __name__ == "__main__":
    unittest.main()
