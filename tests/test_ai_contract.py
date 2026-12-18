# -*- coding: utf-8 -*-
"""ai_contract：工具表、profiles、schema、错误码的离线契约测试。"""
import json
import unittest

import ai_contract


class ContractTest(unittest.TestCase):
    def test_public_counts_are_pinned(self):
        # 传输层只能投影契约，不能顺手加工具/事件；数字变化必须显式改这里。
        # 2026-11-13：35 → 37（用户批准扩容 cft_comfy_lora_catalog / cft_comfy_lora_run）。
        # 2026-12-08：37 → 41（模型工具箱只读/确认执行、存储中心只读、模型档案）。
        # 2026-12-10：41 → 44（下载证据、资产体检、显式资产账本同步）。
        # 2026-12-12：44 → 45（只读显示翻译 cft_translate_text）。
        self.assertEqual(len(ai_contract.TOOLS), 45)
        self.assertEqual(len(ai_contract.EVENTS), 21)
        self.assertEqual(len(ai_contract.DOMAIN_EVENT_TYPES), 20)

    def test_transport_constants_are_well_formed(self):
        codes = ai_contract.CLI_EXIT_CODES
        self.assertEqual(codes["ok"], 0)
        self.assertEqual(len(codes), len(set(codes.values())) + 1)  # unsupported 与 version_mismatch 同码
        self.assertTrue(all(isinstance(v, int) and 0 <= v <= 9 for v in codes.values()))
        limits = ai_contract.WEBHOOK_LIMITS
        self.assertGreaterEqual(limits["max_attempts"], 1)
        self.assertEqual(len(limits["backoff_s"]), limits["max_attempts"] - 1)
        self.assertGreaterEqual(limits["min_secret_length"], 16)
        self.assertGreater(limits["queue_size"], 0)
        # 默认组必须是真实存在的事件组，且刻意排除 api.call。
        groups = {item["group"] for item in ai_contract.EVENTS}
        self.assertEqual(set(ai_contract.WEBHOOK_DEFAULT_EVENT_GROUPS),
                         groups - {"api", "stream"})
        self.assertNotIn("api", ai_contract.WEBHOOK_DEFAULT_EVENT_GROUPS)

    def test_tool_names_unique_and_toolsets_cover_all(self):
        names = list(ai_contract.TOOLS)
        self.assertEqual(len(names), len(set(names)))
        covered = []
        for names_in_set in ai_contract.TOOLSETS.values():
            covered.extend(names_in_set)
        self.assertEqual(sorted(covered), sorted(names))

    def test_every_tool_has_schema_and_annotations(self):
        for name, tool in ai_contract.TOOLS.items():
            self.assertTrue(name.startswith("cft_"), name)
            self.assertEqual(tool["inputSchema"].get("type"), "object", name)
            self.assertFalse(tool["inputSchema"].get("additionalProperties", True), name)
            for key in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
                self.assertIsInstance(tool["annotations"].get(key), bool, (name, key))
            json.dumps(tool["inputSchema"])

    def test_profiles_are_ordered_and_expected_sizes(self):
        self.assertEqual(len(ai_contract.tools_for_profile("text")), 33)
        self.assertEqual(len(ai_contract.tools_for_profile("vision")), 38)
        self.assertEqual(len(ai_contract.tools_for_profile("admin")), 40)
        self.assertEqual(len(ai_contract.tools_for_profile("all")), 45)
        self.assertEqual(ai_contract.tools_for_profile("nope")[0]["toolset"], "core")

    def test_destructive_tools_are_marked(self):
        for name in ("cft_migrate_storage", "cft_delete_gallery", "cft_control_tasks",
                     "cft_manage_library"):
            self.assertTrue(ai_contract.TOOLS[name]["annotations"]["destructiveHint"], name)
        self.assertFalse(ai_contract.TOOLS["cft_get_state"]["annotations"]["destructiveHint"])
        self.assertTrue(ai_contract.TOOLS["cft_download_evidence"]["annotations"]["readOnlyHint"])
        self.assertTrue(ai_contract.TOOLS["cft_asset_audit"]["annotations"]["readOnlyHint"])
        self.assertFalse(ai_contract.TOOLS["cft_asset_sync"]["annotations"]["readOnlyHint"])
        self.assertFalse(ai_contract.TOOLS["cft_asset_sync"]["annotations"]["destructiveHint"])
        self.assertEqual(ai_contract.TOOLS["cft_asset_sync"]["toolset"], "admin")

    def test_local_capability_tools_are_pinned(self):
        core = [name for name in ("cft_workflow_library", "cft_download_preflight",
                                  "cft_global_search")
                if ai_contract.TOOLS[name]["toolset"] == "core"]
        self.assertEqual(len(core), 3)
        self.assertEqual(ai_contract.TOOLS["cft_app_state"]["toolset"], "admin")
        self.assertFalse(ai_contract.TOOLS["cft_app_state"]["annotations"]["readOnlyHint"])

        preflight = ai_contract.TOOLS["cft_download_preflight"]["inputSchema"]
        self.assertEqual(preflight["required"], ["items"])
        self.assertEqual(preflight["properties"]["items"]["minItems"], 1)
        self.assertEqual(preflight["properties"]["items"]["maxItems"], 50)
        self.assertEqual(preflight["properties"]["items"]["items"]["required"], ["version_id"])

        search = ai_contract.TOOLS["cft_global_search"]["inputSchema"]
        self.assertEqual(search["required"], ["query"])
        self.assertEqual(search["properties"]["query"]["maxLength"], 100)
        self.assertEqual(search["properties"]["kinds"]["items"]["enum"],
                         ["models", "media", "workflows", "downloads", "tags"])

        state = ai_contract.TOOLS["cft_app_state"]["inputSchema"]
        self.assertEqual(state["required"], ["action"])
        self.assertEqual(state["properties"]["action"]["enum"],
                         ["audit", "backup", "restore", "recovery-list",
                          "storage-report", "health"])
        self.assertTrue(state["properties"]["keep_current_secrets"]["default"])
        self.assertFalse(state["properties"]["deep"]["default"])

        library = ai_contract.TOOLS["cft_workflow_library"]["inputSchema"]
        self.assertEqual(library["properties"]["status"]["enum"],
                         ["ready", "blocked", "unknown", "error"])

    def test_reference_tools_are_pinned(self):
        save = ai_contract.TOOLS["cft_save_reference_image"]
        self.assertEqual(save["toolset"], "core")
        self.assertEqual(save["handler"], "reference_save")
        # 网络写（下载原图进参考库）：非只读、非破坏、可网、走大下载管线所以不进 LARGE_BODY_TOOLS。
        self.assertFalse(save["annotations"]["readOnlyHint"])
        self.assertFalse(save["annotations"]["destructiveHint"])
        self.assertTrue(save["annotations"]["openWorldHint"])
        self.assertNotIn("cft_save_reference_image", ai_contract.LARGE_BODY_TOOLS)
        self.assertEqual(save["inputSchema"]["required"], ["image_ref"])
        self.assertNotIn("required", save["inputSchema"]["properties"]["collection"])

        search = ai_contract.TOOLS["cft_search_reference"]
        self.assertEqual(search["toolset"], "core")
        self.assertEqual(search["handler"], "reference_search")
        self.assertTrue(search["annotations"]["readOnlyHint"])
        self.assertFalse(search["annotations"]["openWorldHint"])
        self.assertEqual(search["inputSchema"]["properties"]["limit"]["maximum"], 100)
        self.assertEqual(search["inputSchema"]["properties"]["limit"]["default"], 20)
        self.assertEqual(search["inputSchema"]["properties"]["collection"]["default"], "all")

    def test_translation_tool_is_read_only_display_service(self):
        tool = ai_contract.TOOLS["cft_translate_text"]
        self.assertEqual(tool["toolset"], "core")
        self.assertEqual(tool["handler"], "translate_text")
        self.assertTrue(tool["annotations"]["readOnlyHint"])
        self.assertTrue(tool["annotations"]["openWorldHint"])
        texts = tool["inputSchema"]["properties"]["texts"]
        self.assertEqual(texts["minItems"], 1)
        self.assertEqual(texts["maxItems"], 20)
        self.assertEqual(texts["items"]["maxLength"], 4000)

    def test_public_projection_shapes(self):
        tool = ai_contract.TOOLS["cft_get_state"]
        mcp = ai_contract.public_tool(tool, format="mcp")
        self.assertIn("inputSchema", mcp)
        self.assertNotIn("type", mcp)
        openai = ai_contract.public_tool(tool, format="openai")
        self.assertEqual(openai["type"], "function")
        self.assertIn("parameters", openai["function"])
        anthropic = ai_contract.public_tool(tool, format="anthropic")
        self.assertIn("input_schema", anthropic)

    def test_error_normalization_is_stable(self):
        out = ai_contract.normalize_error(404, {"msg": "x"})
        self.assertEqual(out["code"], "not_found")
        self.assertFalse(out["retryable"])
        out = ai_contract.normalize_error(500, {"msg": "x"})
        self.assertEqual(out["code"], "internal_error")
        self.assertTrue(out["retryable"])
        out = ai_contract.normalize_error(400, {"code": "destructive_requires_confirm", "msg": "x"})
        self.assertEqual(out["code"], "destructive_requires_confirm")
        self.assertFalse(out["retryable"])

    def test_resources_and_prompts_are_well_formed(self):
        uris = [r["uri"] for r in ai_contract.RESOURCES]
        self.assertEqual(len(uris), len(set(uris)))
        for r in ai_contract.RESOURCES:
            self.assertTrue(r["uri"].startswith("cft://"))
            self.assertTrue(r["name"] and r["description"])
        names = [p["name"] for p in ai_contract.PROMPTS]
        self.assertEqual(len(names), len(set(names)))
        for p in ai_contract.PROMPTS:
            if p.get("arguments"):
                self.assertIn("{", p["template"])
            self.assertTrue(p["title"] and p["description"])


if __name__ == "__main__":
    unittest.main()
