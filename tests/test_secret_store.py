# -*- coding: utf-8 -*-
"""本机密钥保护：DPAPI 往返与配置落盘不出现明文。"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import config
import secret_store


class SecretStoreTest(unittest.TestCase):
    def test_protect_roundtrip_when_dpapi_available(self):
        if not secret_store.available():
            self.skipTest("本机没有 DPAPI")
        value = "sk-test-密钥"
        wrapped = secret_store.protect(value)
        self.assertTrue(secret_store.is_protected(wrapped))
        self.assertNotIn(value, wrapped)
        self.assertEqual(secret_store.unprotect(wrapped), value)

    def test_config_save_does_not_write_plaintext_key(self):
        if not secret_store.available():
            self.skipTest("本机没有 DPAPI")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "user_config.json")
            with patch.object(config, "CONFIG_PATH", path):
                self.assertTrue(config.save({"api_key": "sk-live-secret", "theme": "light"}))
                raw = json.loads(Path(path).read_text(encoding="utf-8"))
                self.assertNotEqual(raw.get("api_key"), "sk-live-secret")
                self.assertTrue(secret_store.is_protected(raw.get("api_key")))
                self.assertEqual(config.load()["api_key"], "sk-live-secret")

    def test_migrate_secrets_encrypts_existing_file(self):
        if not secret_store.available():
            self.skipTest("本机没有 DPAPI")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "user_config.json")
            Path(path).write_text(json.dumps({"api_key": "legacy-secret", "theme": "light"}),
                                  encoding="utf-8")
            with patch.object(config, "CONFIG_PATH", path):
                self.assertTrue(config.migrate_secrets())
                raw = json.loads(Path(path).read_text(encoding="utf-8"))
                self.assertTrue(secret_store.is_protected(raw["api_key"]))
                self.assertEqual(config.load()["api_key"], "legacy-secret")

    def test_plain_fields_do_not_change(self):
        value = "not-a-secret"
        self.assertEqual(secret_store.unprotect(value), value)


if __name__ == "__main__":
    unittest.main()
