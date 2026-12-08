# -*- coding: utf-8 -*-
"""存储中心 / 模型索引 RPC：扫描只读、迁移需显式路径、索引用新鲜数据。"""
import json
import os
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import model_integrity
import webui

SHA = "a" * 64


class NextIterationApiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self.app = base / "app"
        self.app.mkdir()
        self.root = base / "models"
        self.root.mkdir()
        self.dst = base / "models2"
        self.dst.mkdir()
        self.addCleanup(self._tmp.cleanup)

    def api(self, rows, hashes=None):
        a = webui.Api.__new__(webui.Api)
        a.cfg = {"models_dirs": [str(self.root)], "models_dir": "",
                 "route_by_type": False, "archive_dir": ""}
        a.model_rows = rows
        a.mm_scan_state = {"running": False, "msg": "", "rows": []}
        data = model_integrity.empty_index()
        for path, sha in (hashes or {}).items():
            st = os.stat(path)
            data["entries"][model_integrity.norm_path(path)] = {
                "path": path, "size": int(st.st_size), "mtime": int(st.st_mtime_ns),
                "sha256": sha, "at": 0,
            }
        model_integrity.save_index(str(self.app / "model_hash_index.json"), data)
        return a

    def wait(self, api, timeout=5):
        deadline = time.time() + timeout
        while api.mm_progress.get("running") and time.time() < deadline:
            time.sleep(0.01)
        return api.mm_progress

    def make(self, name, content=b"x" * 8):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return str(path)

    def test_scan_status_and_duplicates(self):
        first = self.make("a.safetensors")
        second = self.make("sub/a.safetensors")
        rows = [{"path": first, "name": "a.safetensors", "size": 8},
                {"path": second, "name": "a.safetensors", "size": 8}]
        api = self.api(rows, {first: SHA, second: SHA})
        with patch.object(config, "APP_DIR", str(self.app)):
            status = json.loads(api.mm_storage("status"))
            started = json.loads(api.mm_storage("scan"))
            self.assertTrue(started["ok"], started)
            progress = self.wait(api)
        self.assertTrue(progress["result"]["ok"], progress)
        self.assertEqual(progress["result"]["duplicates"]["group_count"], 1)
        self.assertEqual(progress["result"]["totals"]["duplicate_bytes"], 8)
        self.assertTrue(status["ok"])
        self.assertIn("schedule", status)

    def test_move_plan_and_apply(self):
        path = self.make("a.safetensors")
        sidecar = Path(path).with_suffix(".civitai.info")
        sidecar.write_text("{}")
        rows = [{"path": path, "name": "a.safetensors", "size": 8}]
        api = self.api(rows)
        with patch.object(config, "APP_DIR", str(self.app)):
            plan = json.loads(api.mm_storage("move_plan", {"src": str(self.root),
                                                           "dst": str(self.dst)}))
            self.assertTrue(plan["ok"], plan)
            self.assertTrue(plan["items"][0]["ok"])
            started = json.loads(api.mm_storage("move_apply", {
                "src": str(self.root), "dst": str(self.dst), "paths": [path]}))
            self.assertTrue(started["ok"], started)
            progress = self.wait(api)
        result = progress["result"]
        self.assertEqual(result["moved"], 1, result)
        target = self.dst / "a.safetensors"
        self.assertTrue(target.is_file())
        self.assertTrue((target.parent / "a.civitai.info").is_file())
        self.assertFalse(os.path.exists(path))
        log = json.loads((self.app / "storage_move_log.json").read_text(encoding="utf-8"))
        self.assertEqual(log[-1]["dest"], str(target))
        self.assertTrue(log[-1]["ok"])

    def test_index_rebuild_search_and_global_search(self):
        first = self.make("猫娘.safetensors")
        second = self.make("real.safetensors", b"y" * 9)
        rows = [{"path": first, "name": "猫娘.safetensors", "civitai_name": "Cat",
                 "base": "SDXL 1.0", "type": "LORA", "size": 8, "mtime": 1,
                 "info": {"tags": ["anime"]}},
                {"path": second, "name": "real.safetensors", "civitai_name": "Real",
                 "base": "SD 1.5", "type": "Checkpoint", "size": 9, "mtime": 2}]
        api = self.api(rows)
        with patch.object(config, "APP_DIR", str(self.app)):
            built = json.loads(api.mm_storage("index_rebuild"))
            self.assertTrue(built["ok"], built)
            self.assertEqual(built["count"], 2)
            found = json.loads(api.mm_storage(
                "index_search", {"query": "猫娘", "filters": {}}))
            self.assertEqual(found["total"], 1)
            filtered = json.loads(api.mm_storage(
                "index_search", {"query": "", "filters": {"base": "SD 1.5"}}))
            self.assertEqual(filtered["total"], 1)
            global_result = json.loads(api.global_search("real", kinds="models"))
        group = [g for g in global_result["groups"] if g.get("kind") == "models"][0]
        self.assertEqual(group["total"], 1)
        self.assertEqual(group["items"][0]["path"], second)


    def test_scan_auto_syncs_index(self):
        path = self.make("fresh.safetensors")
        rows = [{"path": path, "name": "fresh.safetensors", "base": "SDXL 1.0",
                 "type": "LORA", "size": 8}]
        api = self.api(rows)
        with patch.object(config, "APP_DIR", str(self.app)):
            started = api.scan_models()
            self.assertTrue(started.get("started"), started)
            deadline = time.time() + 10
            while api.mm_scan_state.get("running") and time.time() < deadline:
                time.sleep(0.01)
            self.assertIn("扫描完成", api.mm_scan_state.get("msg") or "")
            stats = json.loads(api.mm_storage("index_stats"))
            self.assertEqual(stats["count"], 1, stats)
            self.assertEqual(stats["drift"], 0, stats)
            result = json.loads(api.global_search("fresh", kinds="models"))
        group = [g for g in result["groups"] if g.get("kind") == "models"][0]
        self.assertEqual(group["total"], 1)
        self.assertEqual(group["items"][0]["path"], path)

    def test_index_total_and_prune(self):
        rows = []
        for index in range(30):
            path = self.make("lora_%02d.safetensors" % index)
            rows.append({"path": path, "name": "lora_%02d.safetensors" % index,
                         "type": "LORA", "base": "SDXL 1.0", "size": 8, "mtime": index})
        api = self.api(rows)
        with patch.object(config, "APP_DIR", str(self.app)):
            synced = json.loads(api.mm_storage("index_sync"))
            self.assertTrue(synced["ok"], synced)
            self.assertEqual(synced["count"], 30)
            found = json.loads(api.global_search("lora", kinds="models", limit=5))
            group = [g for g in found["groups"] if g.get("kind") == "models"][0]
            self.assertEqual(group["total"], 30, group)
            self.assertEqual(len(group["items"]), 5)
            os.remove(rows[0]["path"])
            pruned = json.loads(api.mm_storage("index_sync", {"prune": True}))
            self.assertTrue(pruned["ok"], pruned)
            self.assertEqual(pruned["count"], 29)
            # 内存行仍保留已删除文件，drift 如实反映“内存 30 / 索引 29”
            self.assertEqual(pruned["drift"], 1)


    def test_download_schedule_state_shared_by_storage_and_page(self):
        import download_schedule
        api = self.api([])
        api.cfg.update({"download_schedule": "22:00-06:00",
                        "download_schedule_enabled": True})
        closed = time.struct_time((2026, 12, 8, 6, 0, 0, 1, 342, -1))
        with patch.object(config, "APP_DIR", str(self.app)),                 patch.object(download_schedule.time, "localtime", return_value=closed):
            page = api.download_schedule_state()
            storage = json.loads(api.mm_storage("status"))
        self.assertFalse(page["allowed"])
        self.assertEqual(page["seconds_until_open"], 57600)
        self.assertFalse(storage["schedule"]["allowed"])
        self.assertEqual(storage["schedule"]["next_open_at"], page["next_open_at"])

    def _move_batch(self, api, progress):
        journal = json.loads((self.app / "storage_move_journal.json").read_text(encoding="utf-8"))
        return journal["batches"][-1], progress

    def test_move_resume_and_rollback(self):
        path = self.make("a.safetensors")
        rows = [{"path": path, "name": "a.safetensors", "size": 8}]
        api = self.api(rows)
        import model_manager
        with patch.object(config, "APP_DIR", str(self.app)):
            real = model_manager.rename_model_bundle

            def fail_once(src, dst):
                return False, ["模拟跨盘失败"]

            with patch.object(model_manager, "rename_model_bundle", side_effect=fail_once):
                started = json.loads(api.mm_storage("move_apply", {
                    "src": str(self.root), "dst": str(self.dst), "paths": [path]}))
                self.assertTrue(started["ok"], started)
                progress = self.wait(api)
            self.assertEqual(progress["result"]["pending"], 1, progress)
            batch = json.loads((self.app / "storage_move_journal.json").read_text(encoding="utf-8"))["batches"][-1]
            self.assertEqual(batch["status"], "partial")
            self.assertEqual(batch["items"][0]["attempts"], 1)
            self.assertTrue(os.path.isfile(path))
            # 续跑未确认：只返回 need_confirm，不动文件
            need = json.loads(api.mm_storage("move_resume", {"batch_id": batch["id"]}))
            self.assertTrue(need["need_confirm"], need)
            self.assertTrue(os.path.isfile(path))
            resumed = json.loads(api.mm_storage("move_resume", {
                "batch_id": batch["id"], "confirm": True}))
            self.assertTrue(resumed["ok"], resumed)
            progress = self.wait(api)
            self.assertEqual(progress["result"]["moved"], 1, progress)
            self.assertTrue((self.dst / "a.safetensors").is_file())
            self.assertFalse(os.path.exists(path))
            # 回滚
            need_rb = json.loads(api.mm_storage("move_rollback", {"batch_id": batch["id"]}))
            self.assertTrue(need_rb["need_confirm"], need_rb)
            rolled = json.loads(api.mm_storage("move_rollback", {
                "batch_id": batch["id"], "confirm": True}))
            self.assertTrue(rolled["ok"], rolled)
            progress = self.wait(api)
            self.assertEqual(progress["result"]["restored"], 1, progress)
            self.assertTrue(os.path.isfile(path))
            self.assertFalse((self.dst / "a.safetensors").exists())
            journal = json.loads((self.app / "storage_move_journal.json").read_text(encoding="utf-8"))
        self.assertEqual(journal["batches"][-1]["status"], "rolled_back")

    def test_move_preflight_rejects_low_space(self):
        path = self.make("a.safetensors")
        rows = [{"path": path, "name": "a.safetensors", "size": 8}]
        api = self.api(rows)
        with patch.object(config, "APP_DIR", str(self.app)),                 patch("storage_center._free_bytes", return_value=1):
            out = json.loads(api.mm_storage("move_apply", {
                "src": str(self.root), "dst": str(self.dst), "paths": [path]}))
        self.assertFalse(out["ok"])
        self.assertIn("空间不足", out["msg"] + json.dumps(out.get("blocked"), ensure_ascii=False))
        self.assertTrue(os.path.isfile(path))
        self.assertFalse((self.app / "storage_move_journal.json").exists())

    def test_cross_volume_branch_rolls_back(self):
        import model_manager
        src = self.root / "cross.safetensors"
        src.write_bytes(b"cross")
        side = self.root / "cross.civitai.info"
        side.write_text("{}", encoding="utf-8")
        dst = self.dst / "cross.safetensors"
        real_split = os.path.splitdrive
        real_move = model_manager.shutil.move
        calls = []

        def fake_split(path):
            drive, rest = real_split(path)
            calls.append((drive, rest))
            return ("D:", rest) if str(path).endswith("cross.safetensors") else ("E:", rest)

        def fake_move(a, b):
            return os.rename(a, b)

        with patch.object(model_manager.os.path, "splitdrive", side_effect=fake_split),                 patch.object(model_manager.shutil, "move", side_effect=fake_move):
            ok, messages = model_manager.rename_model_bundle(str(src), str(dst))
        self.assertTrue(ok, messages)
        self.assertTrue(dst.is_file())
        self.assertTrue((self.dst / "cross.civitai.info").is_file())
        self.assertFalse(src.exists())
        self.assertTrue(calls)


if __name__ == "__main__":
    unittest.main()
