# -*- coding: utf-8 -*-
"""ai_tools：工具映射、危险操作闸门、next_actions。全部用假 dispatch，离线。"""
import json
import unittest
import urllib.error
from unittest.mock import patch

import ai_tools


class FakeDispatch:
    def __init__(self, responses=None):
        self.responses = responses or {}
        self.calls = []

    def __call__(self, path, method, query, body, api, ctx):
        self.calls.append((method, path, query, body))
        return self.responses.get((method, path), (200, {"ok": True, "echo": path}))


class AiToolsTest(unittest.TestCase):
    def test_capabilities_has_mcp_and_limits(self):
        st, out = ai_tools.execute_tool("cft_capabilities", {}, None, {"version": "2.7.0"}, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertTrue(out["data"]["mcp"]["stdio"])
        self.assertEqual(out["data"]["toolsets"]["core"]["count"], 33)

    def test_capabilities_reports_extension_and_mcp_http(self):
        def ext():
            return {"download_requests": 2, "tab_index": {
                "at": 1.0, "source": "chrome-extension", "ext_version": "2.6.1",
                "accepted": 3, "counts": {"models": 3}, "age_s": 2.0, "stale": False}}

        runtime = {"autostart": True, "running": True, "port": 47532,
                   "token_file": "C:/t.txt", "token_present": True}
        with patch.object(ai_tools, "_mcp_runtime", return_value=runtime):
            st, out = ai_tools.execute_tool(
                "cft_capabilities", {}, None,
                {"version": "2.7.0", "extension": ext}, FakeDispatch())
        self.assertEqual(st, 200)
        data = out["data"]
        self.assertTrue(data["extension"]["online"])
        self.assertEqual(data["extension"]["version"], "2.6.1")
        self.assertEqual(data["extension"]["tabs_indexed"], 3)
        self.assertEqual(data["mcp"]["http_endpoint"], "http://127.0.0.1:47532/mcp")
        self.assertTrue(data["mcp"]["running"])
        self.assertEqual(data["mcp"]["token_file"], "C:/t.txt")

    def test_browser_tabs_reads_bridge_and_suggests_download(self):
        calls = []

        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n=-1):
                return json.dumps({
                    "ok": True, "at": 123.0, "age_s": 1.2, "stale": False,
                    "source": "chrome-extension", "counts": {"models": 1},
                    "total": 1, "matched": 1,
                    "items": [{
                        "title": "Live Wallpaper Style",
                        "url": "https://civitai.red/models/1264662/live-wallpaper-style"
                               "?modelVersionId=3351608",
                        "modelId": "1264662", "versionId": "3351608",
                    }],
                }).encode("utf-8")

        def fake_urlopen(url, timeout=None):
            calls.append(url)
            return Resp()

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            st, out = ai_tools.execute_tool(
                "cft_browser_tabs", {"query": "wallpaper", "limit": 5},
                None, {"bridge_port": 49999}, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertEqual(out["data"]["items"][0]["versionId"], "3351608")
        self.assertEqual(out["next_actions"][0]["tool"], "cft_download_model")
        self.assertIn("127.0.0.1:49999/api/ext/tabs?", calls[0])
        self.assertIn("q=wallpaper", calls[0])
        self.assertIn("limit=5", calls[0])

    def test_browser_tabs_reports_bridge_offline(self):
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("refused")):
            st, out = ai_tools.execute_tool("cft_browser_tabs", {}, None, {}, FakeDispatch())
        self.assertEqual(st, 503)
        self.assertTrue(out["hint"])
        self.assertIn("扩展", out["hint"])

    def test_translate_text_forwards_display_text(self):
        calls = []

        class Api:
            def translate_texts(self, texts):
                calls.append(texts)
                return json.dumps({"ok": True, "items": ["你好"]})

        st, out = ai_tools.execute_tool(
            "cft_translate_text", {"texts": ["Hello"]}, Api(), {}, FakeDispatch())
        self.assertEqual(st, 200, out)
        self.assertEqual(calls, [["Hello"]])
        self.assertEqual(out["data"]["items"], ["你好"])

    def test_translate_text_failure_never_returns_original_as_success(self):
        class Api:
            def translate_texts(self, texts):
                return json.dumps({"ok": False, "msg": "translation.failed", "desktop": True})

        st, out = ai_tools.execute_tool(
            "cft_translate_text", {"texts": ["Hello"]}, Api(), {}, FakeDispatch())
        self.assertEqual(st, 502)
        self.assertEqual(out["code"], "network_error")
        self.assertTrue(out["retryable"])
        self.assertTrue(out["desktop"])
        self.assertNotIn("data", out)

    def test_translate_text_returns_validated_partial(self):
        class Api:
            def translate_texts(self, texts):
                return json.dumps({"ok": False, "desktop": True, "msg": "translation.partial",
                                   "items": ["你好", "World"], "failed": 1, "failed_indexes": [1]})

        st, out = ai_tools.execute_tool(
            "cft_translate_text", {"texts": ["Hello", "World"]}, Api(), {}, FakeDispatch())
        self.assertEqual(st, 200, out)
        self.assertEqual(out["data"], {"items": ["你好", "World"], "partial": True,
                                       "failed": 1, "failed_indexes": [1]})

    def test_translate_text_rejects_malformed_partial(self):
        cases = [
            {"ok": False, "items": ["你好", "World"], "failed": 1, "failed_indexes": [0, 0]},
            {"ok": False, "items": ["你好", "World"], "failed": 1, "failed_indexes": [2]},
            {"ok": False, "items": ["你好", "World"], "failed": True, "failed_indexes": [1]},
            {"ok": False, "items": ["你好", "World"], "failed": 0, "failed_indexes": []},
            {"ok": False, "items": ["你好", "World"], "failed": 2, "failed_indexes": [0, 1]},
            {"ok": False, "items": ["你好"], "failed": 1, "failed_indexes": [1]},
            {"ok": False, "items": ["你好", None], "failed": 1, "failed_indexes": [1]},
            {"ok": False, "msg": "translation.failed"},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                class Api:
                    def translate_texts(self, texts):
                        return json.dumps(payload)

                st, out = ai_tools.execute_tool(
                    "cft_translate_text", {"texts": ["Hello", "World"]}, Api(), {}, FakeDispatch())
                self.assertEqual(st, 502, out)
                self.assertEqual(out["code"], "network_error")
                self.assertNotIn("data", out)

    def test_translate_text_rejects_desktop_invalid_input(self):
        class Api:
            def translate_texts(self, texts):
                return json.dumps({"ok": False, "desktop": True, "msg": "translation.invalid_input"})

        st, out = ai_tools.execute_tool(
            "cft_translate_text", {"texts": ["Hello"]}, Api(), {}, FakeDispatch())
        self.assertEqual(st, 502)
        self.assertEqual(out["code"], "network_error")

    def test_translate_text_rejects_empty_and_non_string_inputs(self):
        for texts in ([], [""], [1], ["a"] * 21, ["a" * 4001]):
            with self.subTest(texts=texts):
                st, out = ai_tools.execute_tool(
                    "cft_translate_text", {"texts": texts}, None, {}, FakeDispatch())
                self.assertEqual(st, 400)
                self.assertEqual(out["code"], "invalid_argument")

    def test_unknown_tool(self):
        st, out = ai_tools.execute_tool("nope", {}, None, {}, FakeDispatch())
        self.assertEqual(st, 404)
        self.assertEqual(out["code"], "not_found")
        self.assertTrue(out["hint"])

    def test_dismiss_ui_maps_to_endpoint(self):
        fake = FakeDispatch({
            ("POST", "/api/automation/ui/dismiss"): (200, {
                "ok": True, "dismissed": ["onboarding"], "permanent": True}),
        })
        st, out = ai_tools.execute_tool("cft_dismiss_ui", {"permanent": True},
                                        None, {}, fake)
        self.assertEqual(st, 200)
        self.assertEqual(fake.calls[-1][1], "/api/automation/ui/dismiss")
        self.assertEqual(fake.calls[-1][3], {"permanent": True})
        self.assertEqual(out["data"]["dismissed"], ["onboarding"])

    def test_state_points_to_dismiss_ui(self):
        ctx = {"state": lambda: {
            "ok": True, "version": "2.7.0", "config": {}, "tasks": [],
            "pending_file_choice": None,
            "ui": {"guides": {"onboarding_pending": True}},
        }}
        st, out = ai_tools.execute_tool("cft_get_state", {}, None, ctx, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertEqual(out["next_actions"][0]["tool"], "cft_dismiss_ui")
        self.assertEqual(out["data"]["blockers"][0]["code"], "onboarding_guide")

    def test_state_reports_blocking_overlay(self):
        ctx = {"state": lambda: {
            "ok": True, "version": "2.7.0", "config": {}, "tasks": [],
            "pending_file_choice": None,
            "ui": {"guides": {"onboarding_pending": False, "overlays": [
                {"name": "confirm", "group": "confirm", "kind": "confirmation",
                 "title": "确认操作", "blocking": True},
            ]}},
        }}
        st, out = ai_tools.execute_tool("cft_get_state", {}, None, ctx, FakeDispatch())
        self.assertEqual(st, 200)
        codes = [b["code"] for b in out["data"]["blockers"]]
        self.assertIn("ui_overlay", codes)
        self.assertEqual(out["next_actions"][0]["tool"], "cft_dismiss_ui")
        self.assertIn("取消", out["data"]["blockers"][0]["msg"])

    def test_library_destructive_gate(self):
        st, out = ai_tools.execute_tool("cft_manage_library",
                                        {"op": "cleanup", "paths": ["D:/m/a.safetensors"]},
                                        None, {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertEqual(out["code"], "destructive_requires_confirm")
        st, out = ai_tools.execute_tool("cft_manage_library",
                                        {"op": "cleanup", "paths": ["D:/m/a.safetensors"],
                                         "confirm": True},
                                        None, {}, FakeDispatch())
        self.assertEqual(st, 200)

    def test_download_skipped_returns_verify_next(self):
        fake = FakeDispatch({
            ("POST", "/api/automation/download"): (200, {
                "ok": True, "skipped": "exists", "task": None,
                "files": [{"routed_dir": "D:/m/loras/demo", "name": "demo.safetensors"}]}),
        })
        st, out = ai_tools.execute_tool("cft_download_model", {"url": "https://x/models/1"},
                                        None, {}, fake)
        self.assertEqual(st, 200)
        self.assertEqual(out["next_actions"][0]["tool"], "cft_verify_model")
        self.assertIn("demo.safetensors", out["next_actions"][0]["arguments"]["path"])

    def test_download_timed_out_returns_task_wait(self):
        fake = FakeDispatch({
            ("POST", "/api/automation/download"): (200, {
                "ok": True, "timed_out": True, "task": {"id": "t1"},
                "items": [{"task": {"id": "t2"}}]}),
        })
        st, out = ai_tools.execute_tool("cft_download_model", {"url": "https://x/models/1"},
                                        None, {}, fake)
        self.assertEqual(st, 200)
        self.assertEqual(out["next_actions"][0]["tool"], "cft_list_tasks")
        self.assertEqual(out["next_actions"][0]["arguments"]["ids"], ["t2", "t1"])

    def test_task_wait_true_is_waited(self):
        fake = FakeDispatch()
        st, _out = ai_tools.execute_tool("cft_list_tasks", {"ids": ["a", "b"], "wait": True,
                                                            "timeout_s": 5}, None, {}, fake)
        self.assertEqual(st, 200)
        method, path, query, _body = fake.calls[-1]
        self.assertEqual((method, path), ("GET", "/api/automation/tasks"))
        self.assertEqual(query["ids"], ["a,b"])
        self.assertEqual(query["wait"], ["1"])
        self.assertEqual(query["timeout"], ["5"])

    def test_tasks_default_to_compact_projection(self):
        """不传 fields 时也必须能装进 4000 字符预算：默认投影，别把最新任务整行丢到。"""
        fake = FakeDispatch()
        st, _out = ai_tools.execute_tool("cft_list_tasks", {"limit": 50}, None, {}, fake)
        self.assertEqual(st, 200)
        _m, _p, query, _b = fake.calls[-1]
        fields = query["fields"][0]
        self.assertIn("verification_status", fields)
        self.assertIn("expected_sha256", fields)
        self.assertIn("routed_dir", fields)
        for heavy in ("postprocess", "postprocess_repair", "url", "speed"):
            self.assertNotIn(heavy, fields.split(","), "%s 不该进默认投影" % heavy)

    def test_tasks_fields_array_passes_through(self):
        fake = FakeDispatch()
        ai_tools.execute_tool("cft_list_tasks", {"fields": ["*"]}, None, {}, fake)
        self.assertEqual(fake.calls[-1][2]["fields"], ["*"])

    def test_tasks_over_budget_keeps_newest_rows(self):
        """有序数组超预算要丢最旧的：丢尾部会把 Agent 刚下的那条任务抹掉。"""
        rows = [{"id": "t%d" % i, "filename": "m%d.safetensors" % i, "status": "done",
                 "route_reason": "按 C 站模型类型 LORA 落 loras" * 6,
                 "expected_sha256": "AB" * 32, "actual_sha256": "ab" * 32,
                 "verification_status": "verified"} for i in range(12)]
        fake = FakeDispatch({("GET", "/api/automation/tasks"): (200, {
            "ok": True, "tasks": rows, "count": len(rows)})})
        st, out = ai_tools.execute_tool("cft_list_tasks", {"limit": 50}, None, {}, fake)
        self.assertEqual(st, 200)
        text = out["content"][0]["text"]
        self.assertLessEqual(len(text), 4000)
        data = json.loads(text)
        kept = data["tasks"]
        self.assertLess(len(kept), 12, "该触发的收缩没触发")
        self.assertEqual(kept[-1]["id"], "t11", "必须保住最新那条")
        self.assertTrue(data["truncated"])
        self.assertEqual(data["dropped_rows"]["$.tasks"], 12 - len(kept))
        self.assertIn("t0", data["oldest_dropped_ids"])
        self.assertEqual(data["count"], 12, "count 仍是总数，不能谎报只剩这些")

    def test_workflow_include_image_maps(self):
        fake = FakeDispatch({
            ("POST", "/api/automation/workflow/analyze"): (200, {
                "ok": True, "node_count": 1, "preview_available": True}),
        })
        st, out = ai_tools.execute_tool("cft_analyze_workflow",
                                        {"path": "D:/w.json", "include_image": True},
                                        None, {}, fake)
        self.assertEqual(st, 200)
        body = fake.calls[-1][3]
        self.assertTrue(body["include_image"])
        self.assertEqual(body["max_side"], 1024)

    def test_migrate_storage_gate(self):
        st, out = ai_tools.execute_tool("cft_migrate_storage", {"directory": "D:/data"},
                                        None, {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertEqual(out["code"], "destructive_requires_confirm")

    def test_delete_gallery_gate(self):
        st, out = ai_tools.execute_tool("cft_delete_gallery", {"ids": [1]}, None, {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertEqual(out["code"], "destructive_requires_confirm")

    def test_workflow_library_forwards_filters_and_suggests_analyze(self):
        calls = []

        class Api:
            def workflow_library(self, *args):
                calls.append(args)
                return json.dumps({
                    "ok": True,
                    "items": [{"path": "D:/wf/b.json", "status": "blocked",
                               "models": {"exact": 1}, "nodes": {"missing": []}}],
                    "total": 1, "summary": {"files": 1, "blocked": 1},
                })

        st, out = ai_tools.execute_tool(
            "cft_workflow_library",
            {"refresh": True, "query": "beta", "status": "blocked", "source": "directory",
             "offset": 5, "limit": 10}, Api(), {}, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertEqual(calls, [(True, "beta", "blocked", "directory", 5, 10)])
        self.assertEqual(out["data"]["summary"]["blocked"], 1)
        self.assertEqual(out["next_actions"][0]["tool"], "cft_analyze_workflow")
        self.assertEqual(out["next_actions"][0]["arguments"]["path"], "D:/wf/b.json")

    def test_workflow_library_error_passthrough(self):
        class Api:
            def workflow_library(self, *args):
                return json.dumps({"ok": False, "msg": "扫描失败"})

        st, out = ai_tools.execute_tool("cft_workflow_library", {}, Api(), {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertIn("扫描失败", out["msg"])

    def test_download_preflight_forwards_items_and_blocks_on_disk(self):
        calls = []

        class Api:
            def download_preflight(self, items, dest_subdir=""):
                calls.append((items, dest_subdir))
                return json.dumps({
                    "ok": True,
                    "items": [{"model_id": "1", "version_id": "2", "file_id": "3",
                               "skip": False, "size": 10, "size_known": True}],
                    "totals": {"need_bytes": 10},
                    "blockers": [{"code": "disk_space", "volume": "D:", "need": 10, "free": 1}],
                })

        st, out = ai_tools.execute_tool(
            "cft_download_preflight",
            {"items": [{"model_id": 1, "version_id": 2, "file_ids": [3]}],
             "dest_subdir": "loras"}, Api(), {}, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertEqual(calls[0], ([{"model_id": 1, "version_id": 2, "file_ids": [3]}], "loras"))
        self.assertEqual(out["next_actions"][0]["tool"], "cft_diagnostics")
        self.assertEqual(out["next_actions"][0]["arguments"]["source"], "storage")

        ok_api = type("Api", (), {"download_preflight": lambda self, items, dest="":
                      json.dumps({"ok": True, "items": [{"model_id": "1", "version_id": "2",
                                                          "file_id": "3", "skip": False}],
                                  "blockers": [], "totals": {}})})
        st, out = ai_tools.execute_tool(
            "cft_download_preflight", {"items": [{"version_id": 2}]}, ok_api(), {}, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertEqual(out["next_actions"][0]["tool"], "cft_download_model")
        self.assertEqual(out["next_actions"][0]["arguments"],
                         {"model_id": 1, "version_id": 2, "file_ids": [3]})

    def test_download_preflight_rejects_empty_and_oversized_batches(self):
        st, out = ai_tools.execute_tool("cft_download_preflight", {"items": []},
                                        None, {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertEqual(out["code"], "invalid_argument")
        st, out = ai_tools.execute_tool(
            "cft_download_preflight",
            {"items": [{"version_id": 1}] * 51}, None, {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertIn("50", out["msg"])

    def test_global_search_forwards_groups_and_maps_first_hit(self):
        calls = []

        class Api:
            def global_search(self, query, kinds=None, limit=20):
                calls.append((query, kinds, limit))
                return json.dumps({
                    "ok": True, "query": query,
                    "groups": [{"kind": "models", "total": 1, "items": [{
                        "id": "D:/models/a.safetensors", "title": "a.safetensors",
                        "path": "D:/models/a.safetensors", "match": "name", "action": "model"}]}],
                    "total": 1, "truncated": False, "warnings": [],
                })

        st, out = ai_tools.execute_tool("cft_global_search",
                                        {"query": " alpha ", "kinds": ["models"], "limit": 5},
                                        Api(), {}, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertEqual(calls, [("alpha", ["models"], 5)])
        self.assertEqual(out["next_actions"][0]["tool"], "cft_describe_model")
        self.assertEqual(out["next_actions"][0]["arguments"]["path"], "D:/models/a.safetensors")

    def test_global_search_rejects_empty_query(self):
        st, out = ai_tools.execute_tool("cft_global_search", {"query": "  "},
                                        None, {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertEqual(out["code"], "invalid_argument")

    def test_reference_save_forwards_ref_and_passes_no_meta_through(self):
        calls = []

        class Api:
            def reference_save(self, body):
                calls.append(body)
                if len(calls) == 1:
                    return json.dumps({"ok": True, "path": "D:/refs/未分类/SDXL 1.0/2026-11/1_a.jpg",
                                       "collection": "未分类", "hasMeta": True})
                return json.dumps({"ok": True, "path": "D:/refs/x.jpg", "collection": "未分类",
                                   "hasMeta": False, "reason": "no_meta"})

        st, out = ai_tools.execute_tool(
            "cft_save_reference_image",
            {"image_ref": "https://civitai.red/images/123", "collection": "我的收藏"},
            Api(), {}, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertEqual(calls, [{"imageId": "https://civitai.red/images/123",
                                  "collection": "我的收藏"}])
        self.assertEqual(out["data"]["collection"], "未分类")

        st, out = ai_tools.execute_tool("cft_save_reference_image", {"image_ref": "123"},
                                        Api(), {}, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertEqual(out["data"]["reason"], "no_meta")

    def test_reference_save_rejects_empty_ref_and_bad_ref(self):
        st, out = ai_tools.execute_tool("cft_save_reference_image", {}, None, {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertEqual(out["code"], "invalid_argument")

        class Api:
            def reference_save(self, body):
                return json.dumps({"ok": False, "reason": "bad_ref"})

        st, out = ai_tools.execute_tool("cft_save_reference_image", {"image_ref": "abc"},
                                        Api(), {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertEqual(out["reason"], "bad_ref")

    def test_reference_save_failure_passes_through(self):
        class Api:
            def reference_save(self, body):
                return json.dumps({"ok": False, "msg": "原图下载失败"})

        st, out = ai_tools.execute_tool("cft_save_reference_image", {"image_ref": "9"},
                                        Api(), {}, FakeDispatch())
        self.assertEqual(st, 500)
        self.assertIn("原图下载失败", out["msg"])

    def test_reference_search_forwards_filters_and_resolves_collection_name(self):
        item_calls = []

        class Api:
            def reference_collections(self):
                return json.dumps({"ok": True,
                                   "collections": [{"id": 3, "name": "我的收藏", "count": 2}]})

            def reference_items(self, *args):
                item_calls.append(args)
                return json.dumps({"ok": True, "total": 1, "page": 1, "page_size": 5,
                                   "items": [{"image_id": 1, "collection": "我的收藏",
                                              "base_model": "SDXL 1.0", "ratio": "2:3",
                                              "prompt": "a cat"}]})

        st, out = ai_tools.execute_tool(
            "cft_search_reference",
            {"q": "cat", "collection": "我的收藏", "base_model": "SDXL 1.0",
             "starred": True, "limit": 5},
            Api(), {}, FakeDispatch())
        self.assertEqual(st, 200)
        # 位置参对应 reference_items(collection, q, base, ratio, starred, nsfw, sort, page, page_size)
        self.assertEqual(item_calls, [("3", "cat", "SDXL 1.0", "", "1", "show", "saved", 1, 5)])
        self.assertEqual(out["data"]["items"][0]["image_id"], 1)

        st, out = ai_tools.execute_tool("cft_search_reference", {"limit": 500},
                                        Api(), {}, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertEqual(item_calls[-1], ("all", "", "", "", "", "show", "saved", 1, 100))

    def test_reference_search_unknown_collection_is_400(self):
        class Api:
            def reference_collections(self):
                return json.dumps({"ok": True,
                                   "collections": [{"id": 1, "name": "A", "count": 0}]})

        st, out = ai_tools.execute_tool("cft_search_reference", {"collection": "nope"},
                                        Api(), {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertIn("集合不存在", out["msg"])

    def test_reference_search_error_passthrough(self):
        class Api:
            def reference_items(self, *args):
                return json.dumps({"ok": False, "msg": "collection 参数应为集合 id 或 all"})

        st, out = ai_tools.execute_tool("cft_search_reference", {"collection": "all"},
                                        Api(), {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertIn("collection", out["msg"])

    def test_app_state_audit_and_backup_confirmation(self):
        calls = []

        class Api:
            def app_state_audit(self):
                return json.dumps({"ok": True, "summary": {"ok": 3, "errors": 0},
                                   "files": [], "sqlite": {"integrity": "ok"}})

            def app_state_backup(self, dest, include_hash=False, include_posters=False,
                                 overwrite=False):
                calls.append((dest, include_hash, include_posters, overwrite))
                if not overwrite:
                    return json.dumps({"ok": False, "need_confirm": True,
                                       "path": dest, "msg": "已存在"})
                return json.dumps({"ok": True, "path": dest, "size": 10,
                                   "redacted_keys": ["api_key"]})

        api = Api()
        st, out = ai_tools.execute_tool("cft_app_state", {"action": "audit"},
                                        api, {}, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertEqual(out["data"]["summary"]["ok"], 3)

        st, out = ai_tools.execute_tool(
            "cft_app_state", {"action": "backup", "dest_path": "D:/out/state.zip"}, api, {}, FakeDispatch())
        self.assertEqual(st, 409)
        self.assertEqual(out["code"], "conflict")
        self.assertTrue(out["need_confirm"])
        self.assertEqual(len(calls), 1)

        st, out = ai_tools.execute_tool(
            "cft_app_state", {"action": "backup", "dest_path": "D:/out/state.zip",
                              "confirm_overwrite": True}, api, {}, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertEqual(calls[-1], ("D:/out/state.zip", False, False, True))
        self.assertNotIn("SECRET", json.dumps(out))
        self.assertNotIn("HOOK", json.dumps(out))

    def test_app_state_recovery_list_is_read_only(self):
        calls = []

        class Api:
            def app_state_recovery_points(self):
                calls.append("list")
                return json.dumps({
                    "ok": True,
                    "settings": {"enabled": True, "dir": "D:/rec", "keep": 3,
                                 "interval_days": 7, "last_at": 0},
                    "points": {"valid": True, "count": 1, "items": [
                        {"name": "CFT-recovery-20260101-010101.zip", "size": 10}]},
                    "plan": {"keep": 3, "remove_count": 0},
                    "due": {"due": False, "reason": "未到创建间隔"},
                })

        st, out = ai_tools.execute_tool("cft_app_state", {"action": "recovery-list"},
                                        Api(), {}, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertEqual(out["data"]["settings"]["keep"], 3)
        self.assertEqual(out["data"]["points"]["count"], 1)
        self.assertEqual(calls, ["list"])

    def test_app_state_storage_report_and_health_are_read_only(self):
        calls = []

        class Api:
            def storage_report(self, include_usage=True):
                calls.append(("storage", include_usage))
                return json.dumps({"ok": True, "totals": {"bytes": 100},
                                   "sections": {"models": {"bytes": 100}}})

            def app_state_health(self, deep=False):
                calls.append(("health", bool(deep)))
                return json.dumps({"ok": True, "deep": bool(deep),
                                   "summary": {"total": 1, "restorable": 1},
                                   "items": [{"name": "CFT-recovery-20260101-010101.zip",
                                              "restorable": True}]})

        st, out = ai_tools.execute_tool("cft_app_state", {"action": "storage-report"},
                                        Api(), {}, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertEqual(out["data"]["totals"]["bytes"], 100)

        st, out = ai_tools.execute_tool("cft_app_state", {"action": "health", "deep": True},
                                        Api(), {}, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertTrue(out["data"]["deep"])
        self.assertEqual(out["data"]["summary"]["restorable"], 1)
        self.assertEqual(calls, [("storage", True), ("health", True)])

    def test_app_state_restore_requires_confirm_and_previews(self):
        calls = []
        secret_value = "sk-never-echo"

        class Api:
            def app_state_restore_preview(self, path):
                calls.append(("preview", path))
                return json.dumps({"ok": True, "need_confirm": True, "preview": {
                    "zip": path, "redacted_keys": ["api_key"],
                    "files": [{"name": "user_config.json"}]}})

            def app_state_restore(self, path, confirm=False, keep_current_secrets=True):
                calls.append(("restore", path, confirm, keep_current_secrets))
                return json.dumps({"ok": True, "restored": ["user_config.json"],
                                   "pre_backup": "D:/data/pre.zip"})

        api = Api()
        st, out = ai_tools.execute_tool("cft_app_state",
                                        {"action": "restore", "zip_path": "D:/b/state.zip"},
                                        api, {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertEqual(out["code"], "destructive_requires_confirm")
        self.assertEqual(out["preview"]["redacted_keys"], ["api_key"])
        self.assertNotIn(secret_value, json.dumps(out))
        self.assertEqual(calls, [("preview", "D:/b/state.zip")])

        st, out = ai_tools.execute_tool(
            "cft_app_state",
            {"action": "restore", "zip_path": "D:/b/state.zip", "confirm": True},
            api, {}, FakeDispatch())
        self.assertEqual(st, 200)
        self.assertEqual(calls[-1], ("restore", "D:/b/state.zip", True, True))
        self.assertNotIn("sk-never-echo", json.dumps(out))

    def test_app_state_restore_preview_error_precedes_confirm(self):
        calls = []

        class Api:
            def app_state_restore_preview(self, path):
                calls.append(path)
                return json.dumps({"ok": False, "msg": "备份文件不存在"})

            def app_state_restore(self, path, confirm=False, keep_current_secrets=True):
                calls.append(("restore", path))
                return json.dumps({"ok": True})

        st, out = ai_tools.execute_tool(
            "cft_app_state", {"action": "restore", "zip_path": "D:/missing.zip"},
            Api(), {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertIn("备份文件不存在", out["msg"])
        self.assertEqual(calls, ["D:/missing.zip"])

    def test_app_state_rejects_unknown_action_and_missing_paths(self):
        st, out = ai_tools.execute_tool("cft_app_state", {"action": "wipe"},
                                        None, {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertEqual(out["code"], "invalid_argument")
        st, out = ai_tools.execute_tool("cft_app_state", {"action": "backup"},
                                        None, {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertIn("dest_path", out["msg"])
        st, out = ai_tools.execute_tool("cft_app_state", {"action": "restore"},
                                        None, {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertIn("zip_path", out["msg"])


    def test_model_toolbox_read_only_and_confirm_gate(self):
        class FakeApi:
            def __init__(self):
                self.calls = []

            def mm_toolbox(self, action, payload=None):
                self.calls.append((action, payload))
                return json.dumps({"ok": True, "action": action})

        api = FakeApi()
        st, out = ai_tools.execute_tool(
            "cft_model_toolbox", {"action": "pack_export", "payload": {"paths": ["a"]}},
            api, {}, FakeDispatch())
        self.assertEqual(st, 200, out)
        self.assertEqual(api.calls, [("pack_export", {"paths": ["a"]})])
        st, out = ai_tools.execute_tool(
            "cft_model_toolbox", {"action": "rules_apply"}, api, {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertEqual(len(api.calls), 1)
        st, out = ai_tools.execute_tool(
            "cft_model_toolbox_apply", {"action": "rules_apply"}, api, {}, FakeDispatch())
        self.assertEqual(st, 409)
        self.assertTrue(out["need_confirm"])
        self.assertEqual(len(api.calls), 1)
        st, out = ai_tools.execute_tool(
            "cft_model_toolbox_apply", {"action": "rules_apply", "confirm": True},
            api, {}, FakeDispatch())
        self.assertEqual(st, 200, out)
        self.assertEqual(api.calls[-1][0], "rules_apply")
        st, out = ai_tools.execute_tool(
            "cft_model_toolbox_apply", {"action": "move_apply", "confirm": True},
            api, {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertEqual(len(api.calls), 2)

    def test_storage_center_is_read_only(self):
        class FakeApi:
            def __init__(self):
                self.calls = []

            def mm_storage(self, action, payload=None):
                self.calls.append((action, payload))
                return json.dumps({"ok": True, "action": action})

        api = FakeApi()
        st, out = ai_tools.execute_tool(
            "cft_storage_center", {"action": "move_plan", "payload": {"src": "D:/a", "dst": "D:/b"}},
            api, {}, FakeDispatch())
        self.assertEqual(st, 200, out)
        self.assertEqual(api.calls[0][0], "move_plan")
        for action in ("move_apply", "index_rebuild", "scan"):
            st, out = ai_tools.execute_tool(
                "cft_storage_center", {"action": action}, api, {}, FakeDispatch())
            self.assertEqual(st, 400, action)
        self.assertEqual(len(api.calls), 1)

    def test_model_dossier_requires_path_and_returns_data(self):
        class FakeApi:
            def __init__(self):
                self.paths = []

            def model_dossier(self, path):
                self.paths.append(path)
                return json.dumps({"ok": True, "model": {"path": path}})

        api = FakeApi()
        st, out = ai_tools.execute_tool("cft_model_dossier", {}, api, {}, FakeDispatch())
        self.assertEqual(st, 400)
        self.assertEqual(api.paths, [])
        st, out = ai_tools.execute_tool(
            "cft_model_dossier", {"path": "D:/m/a.safetensors"}, api, {}, FakeDispatch())
        self.assertEqual(st, 200, out)
        self.assertEqual(out["data"]["model"]["path"], "D:/m/a.safetensors")

    def test_download_evidence_and_asset_ledger_tools(self):
        class FakeApi:
            def __init__(self):
                self.evidence = []
                self.audits = []
                self.syncs = []

            def download_evidence(self, task_id, limit=100):
                self.evidence.append((task_id, limit))
                return {"ok": True, "task_id": task_id, "job": {"status": "downloading"},
                        "events": [], "asset": {"status": "present_unverified"}}

            def asset_audit(self, limit=20):
                self.audits.append(limit)
                return {"ok": True, "total": 2, "problem_total": 0}

            def asset_sync(self, limit=50):
                self.syncs.append(limit)
                return {"ok": True, "persisted": True, "total": 2}

        api = FakeApi()
        st, out = ai_tools.execute_tool(
            "cft_download_evidence", {"task_id": "t1", "limit": 7}, api, {}, FakeDispatch())
        self.assertEqual(st, 200, out)
        self.assertEqual(api.evidence, [("t1", 7)])
        self.assertEqual(out["next_actions"][0]["tool"], "cft_list_tasks")
        st, out = ai_tools.execute_tool("cft_download_evidence", {}, api, {}, FakeDispatch())
        self.assertEqual(st, 400)
        st, out = ai_tools.execute_tool("cft_asset_audit", {"limit": 9}, api, {}, FakeDispatch())
        self.assertEqual(st, 200, out)
        self.assertEqual(api.audits, [9])
        st, out = ai_tools.execute_tool("cft_asset_sync", {}, api, {}, FakeDispatch())
        self.assertEqual(st, 409)
        self.assertTrue(out["need_confirm"])
        self.assertEqual(api.syncs, [])
        st, out = ai_tools.execute_tool(
            "cft_asset_sync", {"limit": 6, "confirm": True}, api, {}, FakeDispatch())
        self.assertEqual(st, 200, out)
        self.assertEqual(api.syncs, [6])


if __name__ == "__main__":
    unittest.main()
