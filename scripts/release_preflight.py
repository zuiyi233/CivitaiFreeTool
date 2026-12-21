"""发布前门禁：把「版本号有没有对齐、说明写没写、树干不干净、测试过没过」一次查完。

为什么要它：附件脚本（build_release_assets.py）只保证「上传的文件 == 清单里的文件」，
它不知道 CHANGELOG 里有没有这一版、EXE 的 FileVersion 是不是当前版本、工作树是不是还有
没提交的改动。缺一项就会发布一个「看起来对、实际对不上」的版本。

跑法：
    python scripts/release_preflight.py --version 2.13.7
    python scripts/release_preflight.py --version 2.13.7 --skip-tests --allow-dirty
    python scripts/release_preflight.py --version 2.13.7 --json

退出码 0 = 可以进入打包；1 = 有硬性项没过。
"""
import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def version_tuple(value):
    match = VERSION_RE.match(str(value or "").strip())
    if not match:
        raise ValueError("版本号要写成 x.y.z：%r" % value)
    return tuple(int(part) for part in match.groups())


def read_app_version(root):
    text = open(os.path.join(root, "webui.py"), encoding="utf-8").read()
    match = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.M)
    return match.group(1) if match else ""


def read_version_info(root):
    path = os.path.join(root, "version_info.txt")
    if not os.path.isfile(path):
        return ""
    text = open(path, encoding="utf-8").read()
    match = re.search(r"filevers\s*=\s*\((\d+),\s*(\d+),\s*(\d+)", text)
    return ".".join(match.groups()) if match else ""


def read_manifest_version(root, folder):
    path = os.path.join(root, folder, "manifest.json")
    if not os.path.isfile(path):
        return ""
    try:
        return str(json.load(open(path, encoding="utf-8")).get("version") or "")
    except ValueError:
        return ""


def read_manifest(root, folder):
    path = os.path.join(root, folder, "manifest.json")
    if not os.path.isfile(path):
        return {}
    try:
        data = json.load(open(path, encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


CHROME_ID = "cljlgpakghbofcdjbimchcmefdfnfdii"
FIREFOX_ID = "civitai-free-tool@advicesama.github.io"
CHROME_TRACK = "2.10.1"
FIREFOX_TRACK = "1.9.3"


def chrome_extension_id(key):
    """Chrome 扩展 ID = SHA256(DER 公钥) 前 16 字节，每个半字节映射 a-p。"""
    try:
        raw = base64.b64decode(str(key or ""), validate=True)
        digest = hashlib.sha256(raw).hexdigest()[:32]
        return "".join(chr(ord("a") + int(ch, 16)) for ch in digest)
    except (ValueError, TypeError):
        return ""


def extension_identity(root):
    chrome = read_manifest(root, "chrome-extension")
    firefox = read_manifest(root, "firefox-extension")
    gecko = ((firefox.get("browser_specific_settings") or {}).get("gecko") or {})
    key = str(chrome.get("key") or "")
    return {
        "chrome_key": bool(key.strip()),
        "chrome_id": chrome_extension_id(key),
        "firefox_id": str(gecko.get("id") or ""),
    }


def release_note(root, version):
    return os.path.isfile(os.path.join(root, "docs", "releases", "v%s.md" % version))


def changelog_mentions(root, version):
    path = os.path.join(root, "CHANGELOG.md")
    if not os.path.isfile(path):
        return False
    text = open(path, encoding="utf-8").read()
    return ("v%s" % version) in text


def git_clean(root):
    proc = subprocess.run(["git", "-C", root, "status", "--porcelain"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.returncode == 0 and not proc.stdout.strip()


def exe_versions(root, names=("CivitaiFreeToolWeb.exe", "CivitaiFreeToolCLI.exe", "CivitaiFreeToolMCP.exe")):
    """Windows 上读 dist/*.exe 的 FileVersion；其他平台返回 None 表示跳过。"""
    if sys.platform != "win32":
        return None
    found = {}
    for name in names:
        path = os.path.join(root, "dist", name)
        if not os.path.isfile(path):
            found[name] = ""
            continue
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-Item '%s').VersionInfo.FileVersion" % path.replace("'", "''")],
                capture_output=True, text=True, timeout=30)
            found[name] = (proc.stdout or "").strip()
        except (OSError, subprocess.SubprocessError):
            found[name] = ""
    return found


def run_tests(root):
    proc = subprocess.run([sys.executable, "-m", "pytest", "tests", "test_browser_bridge.py", "-q"],
                          cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
    tail = (proc.stdout or "").strip().splitlines()[-1:] or [""]
    return proc.returncode == 0, tail[0]


def check(version, root=ROOT, allow_dirty=False, skip_tests=False, run=run_tests):
    """返回 [(名称, 是否通过, 说明, 是否硬性)]。"""
    results = []
    version_tuple(version)
    app = read_app_version(root)
    results.append(("webui.APP_VERSION", app == version, app or "缺失", True))
    info = read_version_info(root)
    results.append(("version_info.txt", info == version, info or "缺失", True))
    results.append(("发布说明 docs/releases/v%s.md" % version,
                    release_note(root, version), "存在" if release_note(root, version) else "缺失", True))
    results.append(("CHANGELOG 提到 v%s" % version,
                    changelog_mentions(root, version), "已写" if changelog_mentions(root, version) else "未写", True))
    chrome = read_manifest_version(root, "chrome-extension")
    firefox = read_manifest_version(root, "firefox-extension")
    results.append(("扩展版本（独立版本轨）", bool(chrome and firefox),
                    "Chrome %s / Firefox %s" % (chrome or "?", firefox or "?"), False))
    ids = extension_identity(root)
    results.append(("Chrome 固定扩展 key/ID",
                    ids["chrome_key"] and ids["chrome_id"] == CHROME_ID,
                    ("key 在位，ID=%s" % ids["chrome_id"]) if ids["chrome_key"]
                    else "manifest 缺少 key", True))
    results.append(("Firefox 固定扩展 ID", ids["firefox_id"] == FIREFOX_ID,
                    ids["firefox_id"] or "缺少 gecko.id", True))
    results.append(("Chrome 版本轨", chrome == CHROME_TRACK,
                    "Chrome %s（期望 %s）" % (chrome or "?", CHROME_TRACK), True))
    results.append(("Firefox 版本轨", firefox == FIREFOX_TRACK,
                    "Firefox %s（期望 %s）" % (firefox or "?", FIREFOX_TRACK), True))
    results.append(("工作树干净", git_clean(root), "" if git_clean(root) else "有未提交改动", not allow_dirty))
    versions = exe_versions(root)
    if versions is None:
        results.append(("dist EXE 版本", True, "非 Windows，跳过", False))
    else:
        wrong = {name: value for name, value in versions.items() if value != version}
        results.append(("dist EXE 版本", not wrong,
                        "一致" if not wrong else "对不上：%s" % wrong, False))
    if skip_tests:
        results.append(("全量测试", True, "已跳过（--skip-tests）", False))
    else:
        ok, tail = run(root)
        results.append(("全量测试", ok, tail, True))
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description="发布前门禁")
    parser.add_argument("--version", required=True, help="目标版本，如 2.13.7")
    parser.add_argument("--root", default=ROOT)
    parser.add_argument("--allow-dirty", action="store_true", help="允许工作树有未提交改动")
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    try:
        results = check(args.version, args.root, args.allow_dirty, args.skip_tests)
    except (ValueError, OSError) as error:
        print("门禁无法执行：%s" % error, file=sys.stderr)
        return 2
    failed = [row for row in results if row[3] and not row[1]]
    if args.json:
        print(json.dumps({"version": args.version,
                          "ok": not failed,
                          "checks": [{"name": name, "ok": ok, "detail": detail, "hard": hard}
                                     for name, ok, detail, hard in results]},
                         ensure_ascii=False, indent=2))
    else:
        for name, ok, detail, hard in results:
            mark = "OK  " if ok else ("FAIL" if hard else "WARN")
            print("%s %-34s %s" % (mark, name, detail))
        print("\n%s" % ("可以打包" if not failed else "还有 %d 项硬性检查没过" % len(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
