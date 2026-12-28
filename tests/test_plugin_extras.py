# -*- coding: utf-8 -*-
"""CFT LoRA Picker 新增能力回归：状态/快照/预设/引用抽取/报告/队列/提交前体检。

全部用 stub 的 folder_paths + nodes + execution 隔离真实 ComfyUI，不联网、不启动服务。
"""
import asyncio
import importlib
import json
import re
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "comfyui_plugins" / "cft-lora-picker"


class _FolderPaths(types.ModuleType):
    def __init__(self):
        super().__init__("folder_paths")
        self.roots = {}
        self.files = {}
        self.folder_names_and_paths = {}
        self.user_dir = ""

    def add_type(self, kind, root):
        self.roots[kind] = str(root)
        self.files.setdefault(kind, {})
        self.folder_names_and_paths[kind] = ([str(root)], set())

    def add(self, kind, rel, path):
        self.files[kind][rel] = str(path)

    def get_filename_list(self, kind):
        return list(self.files.get(kind) or {})

    def get_full_path(self, kind, rel):
        return (self.files.get(kind) or {}).get(rel)

    def get_folder_paths(self, kind):
        root = self.roots.get(kind)
        return [root] if root else []

    def get_user_directory(self):
        return self.user_dir


def _comfy_nodes():
    core = types.ModuleType("nodes")

    class _Loader:
        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {"ckpt_name": (["a.safetensors"], {})}}

    class _Lora:
        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {"model": ("MODEL",), "clip": ("CLIP",),
                                 "lora_name": (["x"], {}), "strength_model": ("FLOAT", {}),
                                 "strength_clip": ("FLOAT", {})}}

    core.NODE_CLASS_MAPPINGS = {"CheckpointLoaderSimple": _Loader, "LoraLoader": _Lora}

    class _LoraLoader:
        def load_lora(self, model, clip, name, sm, sc):
            return (model, clip)

    core.LoraLoader = _LoraLoader
    return core


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.folder_paths = _FolderPaths()
        self.folder_paths.user_dir = str(self.root / "user")
        (self.root / "user").mkdir()
        self._saved = {k: sys.modules.get(k) for k in
                       ("folder_paths", "nodes", "execution", "cft_lora_picker",
                        "cft_lora_picker.scanner", "cft_lora_picker.model_health",
                        "cft_lora_picker.desktop_bridge", "cft_lora_picker.state",
                        "cft_lora_picker.snapshots", "cft_lora_picker.presets",
                        "cft_lora_picker.queue", "cft_lora_picker.workflow_refs",
                        "cft_lora_picker.report", "cft_lora_picker.preflight")}
        sys.modules["folder_paths"] = self.folder_paths
        sys.modules["nodes"] = _comfy_nodes()
        pkg = self.root / "cft_lora_picker"
        shutil.copytree(PLUGIN, pkg, ignore=shutil.ignore_patterns("__pycache__", "data"))
        sys.path.insert(0, str(self.root))
        self.addCleanup(sys.path.remove, str(self.root))
        for name in list(self._saved):
            if name.startswith("cft_lora_picker"):
                sys.modules.pop(name, None)
        self.pkg = importlib.import_module("cft_lora_picker")
        self.state = importlib.import_module("cft_lora_picker.state")
        self.snapshots = importlib.import_module("cft_lora_picker.snapshots")
        self.presets = importlib.import_module("cft_lora_picker.presets")
        self.refs = importlib.import_module("cft_lora_picker.workflow_refs")
        self.report = importlib.import_module("cft_lora_picker.report")
        self.queue = importlib.import_module("cft_lora_picker.queue")
        self.health = importlib.import_module("cft_lora_picker.model_health")
        self.loras = self.root / "loras"
        self.loras.mkdir()
        self.folder_paths.add_type("loras", self.loras)
        self.folder_paths.add_type("checkpoints", self.root / "checkpoints")

    def tearDown(self):
        for name, mod in self._saved.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod


class StateTests(_Base):
    def test_defaults_and_validation(self):
        cfg = self.state.config()
        self.assertEqual(cfg["preflight"], "warn")
        self.assertEqual(cfg["snapshots_max"], 20)
        cfg = self.state.update_config({"preflight": "strict", "snapshots_max": 9999,
                                        "thumb_cache_mb": 8, "unknown": 1})
        self.assertEqual(cfg["preflight"], "strict")
        self.assertEqual(cfg["snapshots_max"], 100)
        self.assertEqual(cfg["thumb_cache_mb"], 16)
        self.assertNotIn("unknown", cfg)
        cfg = self.state.update_config({"preflight": "bogus"})
        self.assertEqual(cfg["preflight"], "warn")

    def test_state_dir_under_user_directory(self):
        self.assertIn("cft-lora-picker", self.state.data_dir())
        self.assertTrue(Path(self.state.data_dir()).is_dir())


class SnapshotTests(_Base):
    def _wf(self, n=3):
        return {"nodes": [{"id": i, "type": "LoraLoader"} for i in range(n)]}

    def test_create_list_get_delete(self):
        a = self.snapshots.create(self._wf(2), "修复前", "prefix")
        b = self.snapshots.create(self._wf(4), "手动", "manual")
        rows = self.snapshots.list_all()
        self.assertEqual({r["id"] for r in rows}, {a["id"], b["id"]})
        self.assertEqual(rows[0]["nodes"], 4)          # 新的在前
        detail = self.snapshots.get(a["id"])
        self.assertEqual(detail["workflow"], self._wf(2))
        self.assertTrue(self.snapshots.delete(b["id"]))
        self.assertIsNone(self.snapshots.get(b["id"]))
        self.assertFalse(self.snapshots.delete("../../etc/passwd"))
        self.assertIsNone(self.snapshots.get("../../etc/passwd"))

    def test_prune_keeps_limit(self):
        self.state.update_config({"snapshots_max": 2})
        for i in range(4):
            self.snapshots.create(self._wf(i + 1), "s%d" % i)
        self.assertEqual(len(self.snapshots.list_all()), 2)

    def test_rejects_non_object(self):
        with self.assertRaises(ValueError):
            self.snapshots.create("not-a-workflow")


class PresetTests(_Base):
    def test_save_duplicate_name_and_rename(self):
        first = self.presets.save({"name": "人像", "items": [{"name": "a.safetensors", "sm": 0.8}]})
        self.assertEqual(first["name"], "人像")
        second = self.presets.save({"name": "人像", "items": [{"name": "b.safetensors"}]})
        self.assertEqual(second["name"], "人像 (2)")
        self.assertTrue(self.presets.rename(second["id"], "风景"))
        names = [p["name"] for p in self.presets.list_all()]
        self.assertIn("风景", names)
        self.assertTrue(self.presets.delete(first["id"]))
        self.assertEqual(len(self.presets.list_all()), 1)

    def test_items_are_sanitized(self):
        preset = self.presets.save({"name": "x", "items": [
            {"name": "  a.safetensors ", "sm": 9, "sc": "bad", "on": False},
            {"name": ""},
            "junk",
        ]})
        self.assertEqual(preset["items"], [{"name": "a.safetensors", "sm": 4.0, "sc": 4.0, "on": False}])
        with self.assertRaises(ValueError):
            self.presets.save({"name": "empty", "items": []})

    def test_update_by_id_keeps_identity(self):
        preset = self.presets.save({"name": "p", "items": [{"name": "a.safetensors"}]})
        updated = self.presets.save({"id": preset["id"], "name": "p2",
                                     "items": [{"name": "b.safetensors", "sm": 0.5}]})
        self.assertEqual(updated["id"], preset["id"])
        self.assertEqual(updated["name"], "p2")
        self.assertEqual(len(self.presets.list_all()), 1)


class RefsTests(_Base):
    def test_prompt_refs_collects_models_and_stack(self):
        prompt = {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "base.safetensors"}},
            "2": {"class_type": "LoraLoader",
                  "inputs": {"model": ["1", 0], "clip": ["1", 1], "lora_name": "style.safetensors"}},
            "3": {"class_type": "CftLoraStack",
                  "inputs": {"model": ["2", 0], "clip": ["2", 1],
                             "loras_json": '[{"name":"a.safetensors","on":true},'
                                           '{"name":"b.safetensors","on":false}]'}},
            "4": {"class_type": "EmptyLatentImage", "inputs": {"width": 512}},
        }
        refs = {r["name"]: r["type"] for r in self.refs.refs_from_prompt(prompt)}
        self.assertEqual(refs["base.safetensors"], "checkpoints")
        self.assertEqual(refs["style.safetensors"], "loras")
        self.assertEqual(refs["a.safetensors"], "loras")
        self.assertNotIn("b.safetensors", refs)     # on=false 不检查
        self.assertEqual(len(refs), 3)

    def test_workflow_refs_use_widget_order(self):
        workflow = {"nodes": [
            {"id": 1, "type": "LoraLoader",
             "widgets_values": ["my.safetensors", 0.8, 1.0]},
            {"id": 2, "type": "UnknownNode", "widgets_values": ["whatever"]},
        ]}
        refs, skipped = self.refs.refs_from_workflow(workflow)
        self.assertEqual([(r["type"], r["name"]) for r in refs], [("loras", "my.safetensors")])
        self.assertEqual(skipped[0]["type"], "UnknownNode")

    def test_rules_parity_with_frontend(self):
        js_path = (ROOT / "comfyui_plugins" / "cft-lora-picker" / "web" / "js"
                   / "cft_health_logic.js")
        js = js_path.read_text(encoding="utf-8")
        js_block = js.split("export const NODE_RULES = [")[1].split("];")[0]
        js_rules = re.findall(r"\[/\^(.*?)\$/,\s*/\^(.*?)\$/,\s*\"([a-z_]+)\"\]", js_block)
        self.assertGreaterEqual(len(js_rules), 15)
        py_src = (PLUGIN / "workflow_refs.py").read_text(encoding="utf-8")
        py_block = py_src.split("NODE_RULES = [")[1].split("WIDGET_FALLBACK")[0]
        py_rules = re.findall(
            r'\(re\.compile\(r"(.*?)"\),\s*re\.compile\(r"(.*?)"\),\s*"([a-z_]+)"\)',
            py_block, re.S)
        self.assertEqual(len(py_rules), len(js_rules), "规则条数不一致")
        py_set = set(py_rules)
        for pattern, widget, folder in js_rules:
            key = ("^" + pattern + "$", "^" + widget + "$", folder)
            self.assertIn(key, py_set,
                          "前端规则在 Python 侧缺失：%s" % (key,))
        labels = re.findall(r"\s*([a-z_]+): \"([^\"]+)\"",
                            js.split("TYPE_LABELS = {")[1].split("};")[0])
        self.assertGreaterEqual(len(labels), 15)
        for key, label in labels:
            self.assertEqual(self.refs.TYPE_LABELS.get(key), label, key)


class ReportTests(_Base):
    def test_report_counts_and_no_absolute_paths(self):
        (self.loras / "a.safetensors").write_bytes(b"x")
        self.folder_paths.add("loras", "a.safetensors", self.loras / "a.safetensors")
        self.health._CACHE.clear() if hasattr(self.health, "_CACHE") else None
        results = [
            {"type": "loras", "name": "a.safetensors", "status": "ok"},
            {"type": "loras", "name": "gone.safetensors", "status": "missing"},
            {"type": "loras", "name": "alias.safetensors", "status": "alias", "to": "a.safetensors"},
            {"type": "custom", "name": "x", "status": "unsupported"},
        ]
        out = self.report.build({"workflow": "demo.json", "plugin": "0.10.0", "desktop": "2.13.8"},
                                results, [{"node_id": "9", "type": "Mystery"}])
        self.assertEqual(out["problems"], 2)
        self.assertEqual(out["counts"]["ok"], 1)
        md = out["markdown"]
        self.assertIn("gone.safetensors", md)
        self.assertIn("a.safetensors", md)
        self.assertIn("未纳入体检", md)
        self.assertIn("Mystery", md)
        self.assertNotIn(str(self.root), md)
        self.assertEqual(out["json"]["meta"]["plugin"], "0.10.0")

    def test_all_ok_report(self):
        out = self.report.build({}, [{"type": "loras", "name": "a", "status": "ok"}])
        self.assertEqual(out["problems"], 0)
        self.assertIn("全部模型引用都能对到本地", out["markdown"])


class QueueTests(_Base):
    def setUp(self):
        super().setUp()
        self.queue = importlib.import_module("cft_lora_picker.queue")
        self.queue._POLL_MS = 10.0
        self.queue.AUTOSTART = False
        self.addCleanup(self.queue.stop)

    def _item(self, name="a", version="1"):
        return {"model_id": "10", "version_id": version, "file_ids": ["100"],
                "name": name, "key": "k-" + name}

    def test_normalize_and_dedupe(self):
        added, skipped, items = self.queue.enqueue([self._item("a"), self._item("a"),
                                                    {"model_id": "", "version_id": "1"}])
        self.assertEqual((added, skipped), (1, 2))
        self.assertEqual(items[0]["status"], "queued")
        added, skipped, _ = self.queue.enqueue([self._item("a")])
        self.assertEqual((added, skipped), (0, 1))

    def test_actions(self):
        _a, _s, items = self.queue.enqueue([self._item("a")])
        item_id = items[0]["id"]
        ok, _msg = self.queue.action(item_id, "cancel")
        self.assertTrue(ok)
        self.assertEqual(self.queue.list_items()[0]["status"], "canceled")
        ok, _msg = self.queue.action(item_id, "retry")
        self.assertTrue(ok)
        self.assertEqual(self.queue.list_items()[0]["status"], "queued")
        ok, msg = self.queue.action(item_id, "remove")
        self.assertTrue(ok)
        self.assertEqual(self.queue.list_items(), [])
        self.assertFalse(self.queue.action("nope", "cancel")[0])

    def test_worker_completes_task(self):
        calls = {"download": 0, "status": 0}

        def fake_download(_items):
            calls["download"] += 1
            return True, {"task_ids": ["t1"]}

        def fake_status(_ids):
            calls["status"] += 1
            done = calls["status"] >= 1
            return True, {"tasks": [{"task_id": "t1",
                                     "status": "done" if done else "downloading",
                                     "downloaded": 100 if done else 50, "total": 100,
                                     "speed": 2 * 1048576}]}

        self.queue.desktop_bridge.download_dependencies = fake_download
        self.queue.desktop_bridge.task_status = fake_status
        self.queue._POLL_MS = 10.0
        self.queue.AUTOSTART = True
        self.queue.enqueue([self._item("a")])
        self.addCleanup(setattr, self.queue, "AUTOSTART", False)
        for _ in range(200):
            rows = self.queue.list_items()
            if rows and rows[0]["status"] in ("done", "failed"):
                break
            import time
            time.sleep(0.01)
        rows = self.queue.list_items()
        self.assertEqual(rows[0]["status"], "done")
        self.assertEqual(calls["download"], 1)
        self.assertGreaterEqual(calls["status"], 1)

    def test_worker_reports_desktop_offline(self):
        self.queue.desktop_bridge.download_dependencies = lambda _items: (False, "桌面端未运行")
        self.queue.AUTOSTART = True
        self.queue.enqueue([self._item("a")])
        self.addCleanup(setattr, self.queue, "AUTOSTART", False)
        import time
        for _ in range(100):
            rows = self.queue.list_items()
            if rows and rows[0].get("status") == "queued" and "桌面端未运行" in rows[0].get("msg", ""):
                break
            time.sleep(0.01)
        rows = self.queue.list_items()
        self.assertEqual(rows[0]["status"], "queued")
        self.assertIn("桌面端未运行", rows[0]["msg"])

    def test_paid_items_fail_with_clear_note(self):
        import time as _time
        future = int(_time.time()) + 3 * 86400
        self.assertEqual(self.queue._paid_note({"items": [{"paid": True, "kind": "paid_permanent"}]}),
                         "付费（永久买断，未解锁）")
        self.assertEqual(self.queue._paid_note({"items": [{"paid": True, "kind": "unavailable"}]}),
                         "模型当前不可下载")
        note = self.queue._paid_note({"items": [{"paid": True, "kind": "early_access",
                                                 "deadline": future}]})
        self.assertIn("限时解锁", note)
        self.assertIn("天后免费", note)
        self.assertEqual(self.queue._paid_note({"items": [{"paid": True, "kind": "early_access",
                                                           "deadline": int(_time.time()) - 10}]}),
                         "限时解锁已到期（重新搜索后再试）")
        self.assertEqual(self.queue._paid_note({"items": [{"ok": False, "msg": "x"}]}), "")
        self.queue.desktop_bridge.download_dependencies = lambda _items: (
            True, {"ok": False, "items": [{"paid": True, "kind": "paid_permanent",
                                           "msg": "需付费（永久买断，未解锁）"}], "task_ids": []})
        self.queue.AUTOSTART = True
        self.queue.enqueue([self._item("paid")])
        self.addCleanup(setattr, self.queue, "AUTOSTART", False)
        for _ in range(100):
            rows = self.queue.list_items()
            if rows and rows[0].get("status") == "failed":
                break
            _time.sleep(0.01)
        rows = self.queue.list_items()
        self.assertEqual(rows[0]["status"], "failed")
        self.assertEqual(rows[0]["msg"], "付费（永久买断，未解锁）")


class PreflightTests(_Base):
    def setUp(self):
        super().setUp()
        self.preflight = importlib.import_module("cft_lora_picker.preflight")
        self.execution = types.ModuleType("execution")

        async def _orig(prompt_id, prompt, partial):
            return (True, None, [], {})

        self.execution.validate_prompt = _orig
        sys.modules["execution"] = self.execution
        self.prompt = {"1": {"class_type": "LoraLoader",
                             "inputs": {"lora_name": "missing.safetensors"}}}

    def test_check_prompt_reports_blocking(self):
        payload = self.preflight.check_prompt(self.prompt)
        self.assertEqual(payload["blocking"][0]["name"], "missing.safetensors")

    def test_strict_blocks_and_warn_allows(self):
        self.state.update_config({"preflight": "strict"})
        self.assertTrue(self.preflight.install())
        result = asyncio.run(self.execution.validate_prompt("pid", self.prompt, None))
        self.assertFalse(result[0])
        self.assertEqual(result[1]["type"], "cft_missing_models")
        self.assertIn("missing.safetensors", result[1]["details"])

    def test_off_mode_skips(self):
        self.state.update_config({"preflight": "off"})
        self.preflight._INSTALLED = False
        self.preflight.install()
        result = asyncio.run(self.execution.validate_prompt("pid", self.prompt, None))
        self.assertTrue(result[0])

    def test_no_models_passes(self):
        self.state.update_config({"preflight": "strict"})
        self.preflight._INSTALLED = False
        self.preflight.install()
        prompt = {"1": {"class_type": "EmptyLatentImage", "inputs": {"width": 512}}}
        result = asyncio.run(self.execution.validate_prompt("pid", prompt, None))
        self.assertTrue(result[0])


class VersionTests(_Base):
    def test_plugin_version_matches_readme(self):
        readme = (PLUGIN / "README.md").read_text(encoding="utf-8")
        self.assertIn(self.pkg.VERSION, readme)


if __name__ == "__main__":
    unittest.main()
