# -*- coding: utf-8 -*-
"""发布门禁的判据：版本三处对齐、说明与日志在位、工作树干净、测试结果。"""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("release_preflight", ROOT / "scripts" / "release_preflight.py")
preflight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preflight)


def make_root(version="2.13.7", app=None, changelog=True, note=True, chrome="2.10.0", firefox="1.9.3"):
    d = tempfile.mkdtemp(prefix="cft_preflight_")
    Path(d, "webui.py").write_text('APP_VERSION = "%s"\n' % (app or version), encoding="utf-8")
    major, minor, patch = version.split(".")
    Path(d, "version_info.txt").write_text(
        "VSVersionInfo(ffi=FixedFileInfo(filevers=(%s, %s, %s, 0)))\n" % (major, minor, patch),
        encoding="utf-8")
    (Path(d, "docs") / "releases").mkdir(parents=True)
    if note:
        Path(d, "docs", "releases", "v%s.md" % version).write_text("# %s\n" % version, encoding="utf-8")
    if changelog:
        Path(d, "CHANGELOG.md").write_text("## v%s — demo\n" % version, encoding="utf-8")
    real_key = preflight.read_manifest(str(ROOT), "chrome-extension").get("key") or ""
    Path(d, "chrome-extension").mkdir()
    Path(d, "chrome-extension", "manifest.json").write_text(
        json.dumps({"version": chrome, "key": real_key}), encoding="utf-8")
    Path(d, "firefox-extension").mkdir()
    Path(d, "firefox-extension", "manifest.json").write_text(
        '{"version": "%s", "browser_specific_settings": {"gecko": {"id": "%s"}}}'
        % (firefox, preflight.FIREFOX_ID), encoding="utf-8")
    return d


def fake_tests(_root):
    return True, "1 passed"


class PreflightTests(unittest.TestCase):
    def test_clean_release_passes(self):
        root = make_root()
        results = preflight.check("2.13.7", root, allow_dirty=True, skip_tests=False, run=fake_tests)
        hard = [row for row in results if row[3]]
        self.assertTrue(all(ok for _, ok, _, _ in hard), results)

    def test_app_version_mismatch_fails(self):
        root = make_root(app="2.13.5")
        results = preflight.check("2.13.7", root, allow_dirty=True, skip_tests=True)
        failed = [name for name, ok, _, hard in results if hard and not ok]
        self.assertIn("webui.APP_VERSION", failed)

    def test_missing_note_and_changelog_fail(self):
        root = make_root(note=False, changelog=False)
        results = preflight.check("2.13.7", root, allow_dirty=True, skip_tests=True)
        failed = [name for name, ok, _, hard in results if hard and not ok]
        self.assertTrue(any("发布说明" in name for name in failed), failed)
        self.assertTrue(any("CHANGELOG" in name for name in failed), failed)

    def test_wrong_chrome_key_changes_id_and_fails(self):
        import base64
        root = make_root()
        path = Path(root, "chrome-extension", "manifest.json")
        data = json.loads(path.read_text(encoding="utf-8"))
        data["key"] = base64.b64encode(b"not-the-fixed-key").decode("ascii")
        path.write_text(json.dumps(data), encoding="utf-8")
        results = preflight.check("2.13.7", root, allow_dirty=True, skip_tests=True)
        failed = [name for name, ok, _, hard in results if hard and not ok]
        self.assertTrue(any("Chrome 固定扩展" in name for name in failed), failed)

    def test_bad_version_is_rejected(self):
        with self.assertRaises(ValueError):
            preflight.check("2.13", ROOT, allow_dirty=True, skip_tests=True)

    def test_test_failure_blocks(self):
        root = make_root()
        results = preflight.check("2.13.7", root, allow_dirty=True, skip_tests=False,
                                  run=lambda _r: (False, "1 failed, 2 passed"))
        failed = [name for name, ok, _, hard in results if hard and not ok]
        self.assertIn("全量测试", failed)


if __name__ == "__main__":
    unittest.main()
