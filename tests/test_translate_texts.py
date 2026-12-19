import json
import unittest
from unittest.mock import patch

import webui


class TranslateTextsTest(unittest.TestCase):
    def api(self):
        api = webui.Api.__new__(webui.Api)
        api.cfg = {}
        return api

    def test_success_returns_strict_translation(self):
        with patch.object(webui.translator, "translate", return_value="你好") as translate:
            out = json.loads(self.api().translate_texts(["Hello"]))
        self.assertEqual(out, {"ok": True, "items": ["你好"]})
        translate.assert_called_once_with("Hello", cfg={}, strict=True)

    def test_failure_is_explicit_and_never_uses_original_as_translation(self):
        with patch.object(webui.translator, "translate", side_effect=RuntimeError("provider down")):
            out = json.loads(self.api().translate_texts(["Hello"]))
        self.assertFalse(out["ok"])
        self.assertEqual(out["items"], ["Hello"])
        self.assertTrue(out["desktop"])
        self.assertEqual(out["msg"], "translation.failed")
        self.assertEqual(out["failed"], 1)

    def test_partial_failure_marks_whole_response_failed(self):
        with patch.object(webui.translator, "translate", side_effect=["你好", RuntimeError("offline")]):
            out = json.loads(self.api().translate_texts(["Hello", "World"]))
        self.assertFalse(out["ok"])
        self.assertEqual(out["items"], ["你好", "World"])
        self.assertEqual(out["failed"], 1)
        self.assertEqual(out["failed_indexes"], [1])
        self.assertEqual(out["msg"], "translation.partial")
        self.assertTrue(out["desktop"])

    def test_total_budget_fails_remaining_items_without_calling_provider(self):
        with patch.object(webui.time, "monotonic", side_effect=[0.0, 100.0]), \
                patch.object(webui.translator, "translate") as translate:
            out = json.loads(self.api().translate_texts(["Hello"]))
        self.assertFalse(out["ok"])
        self.assertEqual(out["items"], ["Hello"])
        self.assertEqual(out["failed_indexes"], [0])
        self.assertEqual(out["msg"], "translation.failed")
        translate.assert_not_called()

    def test_empty_model_output_is_a_failure(self):
        with patch.object(webui.translator, "translate", return_value=""):
            out = json.loads(self.api().translate_texts(["Hello"]))
        self.assertFalse(out["ok"])
        self.assertEqual(out["failed"], 1)

    def test_invalid_inputs_are_rejected_before_translator(self):
        cases = [
            ("not-a-list", None),
            ([], None),
            (["a"] * 21, None),
            (["hello", 1], None),
            (["x" * 4001], None),
            (["hello", None], None),
            ([("a", "b")], None),
        ]
        for texts, _ in cases:
            with self.subTest(texts=str(texts)[:30]):
                with patch.object(webui.translator, "translate") as translate:
                    out = json.loads(self.api().translate_texts(texts))
                self.assertFalse(out["ok"])
                self.assertTrue(out["desktop"])
                self.assertEqual(out["msg"], "translation.invalid_input")
                self.assertNotIn("items", out)
                translate.assert_not_called()

    def test_input_bounds_allow_twenty_items_and_4000_chars(self):
        texts = ["Hello"] + ["x" * 4000] * 19
        with patch.object(webui.translator, "translate", side_effect=lambda text, **kw: "译") as translate:
            out = json.loads(self.api().translate_texts(texts))
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["items"]), 20)
        self.assertEqual(translate.call_count, 20)

    def test_chinese_and_blank_texts_are_not_sent_to_provider(self):
        with patch.object(webui.translator, "translate") as translate:
            out = json.loads(self.api().translate_texts(["你好", "", "   "]))
        self.assertTrue(out["ok"])
        self.assertEqual(out["items"], ["你好", "", "   "])
        translate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
