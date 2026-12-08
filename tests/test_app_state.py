# -*- coding: utf-8 -*-
"""应用状态自检/备份/恢复：脱敏、预览门禁、恢复前备份与只碰状态。"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app_state
import webui


class AppStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        self.install = os.path.join(self.tmp.name, "install")
        self.out = os.path.join(self.tmp.name, "out")
        os.makedirs(self.data)
        os.makedirs(self.install)
        os.makedirs(self.out)
        self.patches = [
            patch.object(app_state.config, "APP_DIR", self.data),
            patch.object(app_state.config, "INSTALL_DIR", self.install),
            patch.object(app_state.config, "STORAGE_WARNING", ""),
        ]
        for p in self.patches:
            p.start()
        self.write_json("user_config.json", {
            "api_key": "SECRET-KEY", "webhook_secret": "HOOK",
            "webhook_url": "https://hooks.example/services/T0KEN",
            "proxy_address": "http://user:pass@127.0.0.1:7897",
            "baidu_key": "BAIDU", "theme": "dark", "download_dir": "D:/models",
        })
        self.write_json("download_tasks.json", [{"id": "old-task"}])
        self.write_json("download_history.json", [{"id": "old-history"}])
        self.write_json("analyzed_workflows.json", ["D:/wf/a.json"])
        self.write_json("smart_albums.json", {
            "version": 1,
            "albums": [{"name": "夜景", "filters": {"kind": "image"},
                        "created_at": 1, "updated_at": 1}],
        })
        self.db_path = os.path.join(self.data, "media_library.db")
        conn = sqlite3.connect(self.db_path)
        conn.executescript(
            "CREATE TABLE items(id INTEGER PRIMARY KEY, path TEXT);"
            "CREATE TABLE tags(id INTEGER PRIMARY KEY, name TEXT);")
        conn.execute("INSERT INTO items(path) VALUES ('a.png')")
        conn.execute("INSERT INTO tags(name) VALUES ('fav')")
        conn.commit()
        conn.close()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def write_json(self, name, value):
        with open(os.path.join(self.data, name), "w", encoding="utf-8") as f:
            json.dump(value, f)

    def read_json(self, name):
        with open(os.path.join(self.data, name), encoding="utf-8") as f:
            return json.load(f)

    def make_backup(self, name="state.zip", **kwargs):
        return app_state.backup(os.path.join(self.out, name), **kwargs)

    def make_junction(self, link, target):
        if os.name != "nt":
            self.skipTest("仅 Windows 支持 junction 语义")
        proc = subprocess.run(["cmd", "/c", "mklink", "/J", link, target],
                              capture_output=True, text=True)
        if proc.returncode != 0 or not os.path.exists(link):
            self.skipTest("当前环境不允许创建 junction")

    def test_audit_reports_valid_corrupt_and_recoverable(self):
        with open(os.path.join(self.data, "download_tasks.json"), "w", encoding="utf-8") as f:
            f.write("{broken")
        with open(os.path.join(self.data, "download_tasks.json.bak"), "w", encoding="utf-8") as f:
            json.dump([{"id": "from-bak"}], f)
        before = sorted(os.listdir(self.data))
        raw = app_state.audit()
        self.assertTrue(raw["ok"], raw)
        rows = {row["name"]: row for row in raw["files"]}
        self.assertTrue(rows["user_config.json"]["valid"])
        self.assertFalse(rows["download_tasks.json"]["valid"])
        self.assertTrue(rows["download_tasks.json"]["backup_valid"])
        self.assertTrue(rows["download_tasks.json"]["recoverable"])
        self.assertEqual(raw["sqlite"]["integrity"], "ok")
        self.assertEqual(raw["sqlite"]["items"], 1)
        self.assertEqual(raw["sqlite"]["tags"], 1)
        self.assertEqual(sorted(os.listdir(self.data)), before)

    def test_backup_redacts_secrets_and_omits_manifest_paths(self):
        raw = self.make_backup()
        self.assertTrue(raw["ok"], raw)
        self.assertEqual(sorted(raw["redacted_keys"]),
                         ["api_key", "baidu_key", "proxy_address", "webhook_secret",
                          "webhook_url"])
        with zipfile.ZipFile(raw["path"], "r") as zf:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            cfg = json.loads(zf.read("data/user_config.json").decode("utf-8"))
            self.assertEqual(manifest["format"], "cft-state")
            self.assertEqual(cfg["api_key"], "")
            self.assertEqual(cfg["webhook_secret"], "")
            self.assertEqual(cfg["webhook_url"], "")
            self.assertEqual(cfg["proxy_address"], "")
            self.assertEqual(cfg["baidu_key"], "")
            self.assertEqual(cfg["theme"], "dark")
            self.assertIn("data/download_tasks.json", zf.namelist())
            self.assertIn("data/smart_albums.json", zf.namelist())
            self.assertIn("data/media_library.db", zf.namelist())
        manifest_text = json.dumps(manifest, ensure_ascii=False)
        self.assertNotIn(self.data, manifest_text)
        self.assertNotIn("D:/models", manifest_text)
        self.assertNotIn("SECRET-KEY", manifest_text)
        self.assertNotIn("hooks.example", manifest_text)

    def test_backup_optional_hash_index_is_streamed_and_hashed(self):
        self.write_json("model_hash_index.json", {
            "version": 1, "entries": {"D:/models/x.safetensors": {"sha256": "a" * 64}},
        })
        raw = self.make_backup("with-index.zip", include_hash_index=True)
        self.assertTrue(raw["ok"], raw)
        entry = next(item for item in raw["files"] if item["name"] == "model_hash_index.json")
        self.assertGreater(entry["size"], 0)
        self.assertEqual(len(entry["sha256"]), 64)
        with zipfile.ZipFile(raw["path"], "r") as zf:
            self.assertIn("data/model_hash_index.json", zf.namelist())
        plain = self.make_backup("no-index.zip")
        with zipfile.ZipFile(plain["path"], "r") as zf:
            self.assertNotIn("data/model_hash_index.json", zf.namelist())

    def test_backup_refuses_existing_target_without_confirm(self):
        dest = os.path.join(self.out, "exists.zip")
        with open(dest, "wb") as f:
            f.write(b"old")
        first = app_state.backup(dest)
        self.assertFalse(first["ok"])
        self.assertTrue(first["need_confirm"])
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), b"old")
        second = app_state.backup(dest, confirm_overwrite=True)
        self.assertTrue(second["ok"], second)
        with zipfile.ZipFile(dest, "r") as zf:
            self.assertIn("manifest.json", zf.namelist())

    def test_restore_requires_confirmation_and_keeps_current_secrets(self):
        made = self.make_backup()
        self.assertTrue(made["ok"], made)
        self.write_json("user_config.json", {
            "api_key": "NEW-KEY", "webhook_secret": "NEW-HOOK",
            "webhook_url": "https://hooks.example/NEW-T0KEN",
            "proxy_address": "http://new:secret@127.0.0.1:7897",
            "baidu_key": "NEW-BAIDU", "theme": "light",
        })
        self.write_json("download_tasks.json", [{"id": "changed"}])
        self.write_json("smart_albums.json", {"version": 1, "albums": []})
        conn = sqlite3.connect(self.db_path)
        conn.execute("DELETE FROM items")
        conn.commit()
        conn.close()

        preview = app_state.restore_preview(made["path"])
        self.assertTrue(preview["ok"], preview)
        self.assertTrue(preview["need_confirm"])
        self.assertEqual(preview["preview"]["redacted_keys"],
                         ["api_key", "baidu_key", "proxy_address", "webhook_secret",
                          "webhook_url"])
        rejected = app_state.restore(made["path"], confirm=False)
        self.assertFalse(rejected["ok"])
        self.assertTrue(rejected["need_confirm"])
        self.assertEqual(self.read_json("user_config.json")["api_key"], "NEW-KEY")

        raw = app_state.restore(made["path"], confirm=True)
        self.assertTrue(raw["ok"], raw)
        cfg = self.read_json("user_config.json")
        self.assertEqual(cfg["api_key"], "NEW-KEY")
        self.assertEqual(cfg["webhook_secret"], "NEW-HOOK")
        self.assertEqual(cfg["webhook_url"], "https://hooks.example/NEW-T0KEN")
        self.assertEqual(cfg["proxy_address"], "http://new:secret@127.0.0.1:7897")
        self.assertEqual(cfg["baidu_key"], "NEW-BAIDU")
        self.assertEqual(cfg["theme"], "dark")
        self.assertEqual(self.read_json("download_tasks.json")[0]["id"], "old-task")
        self.assertEqual(self.read_json("smart_albums.json")["albums"][0]["name"], "夜景")
        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM items").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0], 1)
        finally:
            conn.close()
        self.assertTrue(os.path.isfile(raw["pre_backup"]))
        self.assertIn("media_library.db", raw["restored"])

    def test_selective_restore_only_writes_selected_files(self):
        made = self.make_backup("selective.zip")
        self.assertTrue(made.get("ok"), made)
        self.write_json("user_config.json", {"theme": "light", "api_key": "CURRENT"})
        self.write_json("analyzed_workflows.json", [])
        self.write_json("smart_albums.json", {"version": 1, "albums": []})
        out = app_state.restore(made["path"], confirm=True,
                                names=["analyzed_workflows.json"])
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out.get("restored"), ["analyzed_workflows.json"])
        with open(os.path.join(self.data, "user_config.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["api_key"], "CURRENT")
        with open(os.path.join(self.data, "analyzed_workflows.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), ["D:/wf/a.json"])
        self.assertIn("post_check", out)
        self.assertIn("summary", out["post_check"])

    def test_webui_restore_mentions_jobs_restart(self):
        api = webui.Api.__new__(webui.Api)
        api.cfg = {}
        api.dl = type("Dl", (), {"tasks": []})()
        api.mm_scan_state = {}
        api._lib_scan_st = {}
        with patch.object(app_state, "restore", return_value={
                "ok": True, "restored": ["jobs.json"]}),                 patch.object(webui.config, "load", return_value={}),                 patch.object(webui.Api, "_load_updates", return_value={}):
            out = json.loads(api.app_state_restore("state.zip", True))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["restart_required"], ["jobs.json"])
        self.assertIn("作业记录", out["msg"])
        self.assertIn("下次启动", out["msg"])

    def test_failed_restore_rolls_back_to_pre_snapshot(self):
        made = self.make_backup("bad-types.zip")
        bad = os.path.join(self.out, "bad-types-2.zip")
        with zipfile.ZipFile(made["path"]) as src, zipfile.ZipFile(bad, "w") as dst:
            for info in src.infolist():
                data = src.read(info.filename)
                if info.filename == "data/download_tasks.json":
                    data = b"{}"
                dst.writestr(info, data)
        out = app_state.restore(bad, confirm=True)
        self.assertFalse(out.get("ok"), out)
        self.assertTrue(out.get("rollback", {}).get("ok"), out)
        with open(os.path.join(self.data, "download_tasks.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), [{"id": "old-task"}])

    def test_selective_restore_rejects_unknown_file(self):
        made = self.make_backup("selective-bad.zip")
        out = app_state.restore(made["path"], confirm=True, names=["nope.json"])
        self.assertFalse(out.get("ok"))
        self.assertIn("备份里没有", out.get("msg", ""))

    def test_restore_can_clear_secrets_by_choice(self):
        made = self.make_backup()
        self.assertTrue(made["ok"], made)
        raw = app_state.restore(made["path"], confirm=True, keep_current_secrets=False)
        self.assertTrue(raw["ok"], raw)
        cfg = self.read_json("user_config.json")
        self.assertEqual(cfg["api_key"], "")
        self.assertEqual(cfg["webhook_secret"], "")
        self.assertEqual(cfg["webhook_url"], "")
        self.assertEqual(cfg["proxy_address"], "")
        self.assertEqual(cfg["baidu_key"], "")

    def test_backup_and_restore_do_not_follow_poster_junctions(self):
        posters = os.path.join(self.data, "media_posters")
        os.makedirs(posters)
        with open(os.path.join(posters, "local.png"), "wb") as f:
            f.write(b"poster")
        outside = os.path.join(self.tmp.name, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "secret.png"), "wb") as f:
            f.write(b"outside-secret")
        self.make_junction(os.path.join(posters, "evil"), outside)

        made = self.make_backup("posters.zip", include_posters=True)
        self.assertTrue(made["ok"], made)
        with zipfile.ZipFile(made["path"], "r") as zf:
            names = zf.namelist()
        self.assertIn("data/media_posters/local.png", names)
        self.assertFalse(any("secret.png" in name or "/evil/" in name for name in names))

        crafted = os.path.join(self.out, "crafted.zip")
        with zipfile.ZipFile(made["path"], "r") as src, \
                zipfile.ZipFile(crafted, "w") as dst:
            for info in src.infolist():
                dst.writestr(info, src.read(info.filename))
            dst.writestr("data/media_posters/evil/pwn.txt", b"pwn")
        raw = app_state.restore(crafted, confirm=True)
        self.assertTrue(raw["ok"], raw)
        self.assertFalse(os.path.exists(os.path.join(outside, "pwn.txt")))
        self.assertIn("海报缓存路径包含符号链接", " ".join(raw["warnings"]))

    def test_restore_rejects_path_traversal_and_symlink(self):
        bad = os.path.join(self.out, "bad.zip")
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("manifest.json", json.dumps({
                "format": "cft-state", "version": 1, "files": []}))
            zf.writestr("../evil.txt", "x")
        raw = app_state.restore_preview(bad)
        self.assertFalse(raw["ok"])
        self.assertIn("非法路径", raw["msg"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "evil.txt")))


if __name__ == "__main__":
    unittest.main()
