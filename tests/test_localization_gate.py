# -*- coding: utf-8 -*-
"""本地化门禁：中文字面量不得超过已记录的旧界面基线。"""
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("localization_gate", ROOT / "scripts" / "localization_gate.py")
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


class LocalizationGateTests(unittest.TestCase):
    def test_no_new_hardcoded_chinese(self):
        report = gate.check(gate.scan(), gate.load_baseline())
        self.assertTrue(report["ok"], report["made_worse"])

    def test_new_file_with_chinese_is_rejected(self):
        report = gate.check({"new-panel.js": 1}, {})
        self.assertFalse(report["ok"])
        self.assertIn("new-panel.js", report["made_worse"])


if __name__ == "__main__":
    unittest.main()
