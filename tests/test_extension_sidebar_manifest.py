# -*- coding: utf-8 -*-
"""扩展侧栏 2.0：两侧 manifest 契约、侧栏页存在、窄宽样式与“未知不说成未下载”。"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class SidebarManifestTests(unittest.TestCase):
    def load(self, folder):
        return json.loads((ROOT / folder / "manifest.json").read_text(encoding="utf-8"))

    def test_chrome_side_panel_contract(self):
        manifest = self.load("chrome-extension")
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertEqual(manifest["side_panel"]["default_path"], "sidepanel.html")
        self.assertEqual(manifest["version"], "2.10.1")
        self.assertIn("key", manifest)
        self.assertIn("sidePanel", manifest["permissions"])
        self.assertTrue((ROOT / "chrome-extension" / "sidepanel.html").is_file())
        self.assertTrue((ROOT / "chrome-extension" / "sidepanel.js").is_file())

    def test_firefox_sidebar_action_contract(self):
        manifest = self.load("firefox-extension")
        self.assertEqual(manifest["manifest_version"], 3)
        sidebar = manifest["sidebar_action"]
        self.assertEqual(sidebar["default_panel"], "sidepanel.html")
        self.assertEqual(sidebar["default_title"], "CivitaiFreeTool 侧栏")
        self.assertFalse(sidebar["open_at_install"])
        self.assertEqual(manifest["version"], "1.9.3")
        self.assertEqual(manifest["browser_specific_settings"]["gecko"]["id"],
                         "civitai-free-tool@advicesama.github.io")
        self.assertTrue((ROOT / "firefox-extension" / "sidepanel.html").is_file())
        self.assertTrue((ROOT / "firefox-extension" / "sidepanel.js").is_file())

    def test_sidepanel_reuses_popup_and_sets_flag(self):
        for folder in ("chrome-extension", "firefox-extension"):
            html = (ROOT / folder / "sidepanel.html").read_text(encoding="utf-8")
            self.assertIn('src="sidepanel.js"', html)
            self.assertIn('src="popup.js"', html)
            self.assertIn('id="sideLocal"', html)
            self.assertNotRegex(html, r"<script(?![^>]*\bsrc=)", "侧栏不允许内联脚本")
            js = (ROOT / folder / "sidepanel.js").read_text(encoding="utf-8")
            self.assertIn("__CFT_SIDE_PANEL__", js)

    def test_sidebar_local_state_and_narrow_css(self):
        for folder in ("chrome-extension", "firefox-extension"):
            popup = (ROOT / folder / "popup.js").read_text(encoding="utf-8")
            self.assertIn("function renderSideLocal", popup)
            self.assertIn("本机状态：未知", popup)
            self.assertIn("检查于 ", popup)
            self.assertIn("SIDE", popup)
            css = (ROOT / folder / "popup.css").read_text(encoding="utf-8")
            self.assertIn("body.side-panel{max-width:100%", css)
            self.assertIn("@media (max-width:360px)", css)
            self.assertIn("#sideLocal", css)
        for folder in ("chrome-extension", "firefox-extension"):
            html = (ROOT / folder / "popup.html").read_text(encoding="utf-8")
            self.assertIn('id="sideLocal"', html)

    def test_page_chip_opens_sidebar_and_narrow_width(self):
        background = (ROOT / "chrome-extension" / "background.js").read_text(encoding="utf-8")
        self.assertIn("async function openExtensionSidePanel", background)
        self.assertIn("case 'openSidePanel'", background)
        self.assertIn("sidePanel.open({ windowId })", background)
        self.assertIn("sidebarAction.open()", background)
        page = (ROOT / "chrome-extension" / "content" / "model-page.js").read_text(encoding="utf-8")
        self.assertIn("type: 'openSidePanel'", page)
        self.assertIn("侧栏打开失败：", page)
        for folder in ("chrome-extension", "firefox-extension"):
            css = (ROOT / folder / "popup.css").read_text(encoding="utf-8")
            self.assertIn("@media (max-width:320px)", css)
            self.assertIn("body.side-panel .tab-row img.thumb{display:none}", css)
            popup = (ROOT / folder / "popup.js").read_text(encoding="utf-8")
            self.assertIn("MS.labelOf(dl, { offline })", popup)

    def test_no_unknown_reported_as_not_downloaded(self):
        chrome = (ROOT / "chrome-extension" / "popup.js").read_text(encoding="utf-8")
        block = chrome.split("function renderSideLocal", 1)[1].split("// 连接指示", 1)[0]
        self.assertIn("MS.labelOf(dl", block)
        self.assertIn("这次没有查到", block)
        self.assertNotIn("not_downloaded: '未知'", block)


if __name__ == "__main__":
    unittest.main()
