# -*- coding: utf-8 -*-
"""把 Chrome 扩展里的共享纯逻辑同步到 Firefox 包，并核验字节一致。

只同步 extensions.json 的 shared 清单；background/popup/manifest 是浏览器适配层，
保持各自维护。用法：
  python scripts/sync_extensions.py          # 写入 Firefox
  python scripts/sync_extensions.py --check  # 只检查，不一致退出码 1
"""
import argparse
import hashlib
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = os.path.join(ROOT, "extensions.json")


def load():
    with open(MANIFEST, encoding="utf-8") as handle:
        data = json.load(handle)
    shared = data.get("shared")
    if not isinstance(shared, list) or not shared:
        raise SystemExit("extensions.json 缺少 shared 清单")
    return data


def digest(path):
    """共享文件的哈希按 LF 归一化后再算：checkout 的 core.autocrlf 不该改变这份契约。"""
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        h.update(handle.read().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    data = load()
    source = os.path.join(ROOT, data["source"])
    target = os.path.join(ROOT, data["target"])
    mismatches, missing = [], []
    for rel in data["shared"]:
        src = os.path.join(source, rel)
        dst = os.path.join(target, rel)
        if not os.path.isfile(src):
            missing.append("源文件不存在：" + rel)
            continue
        if not os.path.isfile(dst):
            missing.append("目标文件不存在：" + rel)
            continue
        if digest(src) != digest(dst):
            mismatches.append(rel)
            if not args.check:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(src, dst)
    if args.check:
        if missing or mismatches:
            for line in missing:
                print("MISSING " + line)
            for rel in mismatches:
                print("DIFF " + rel)
            return 1
        print("extension shared files OK: %d" % len(data["shared"]))
        return 0
    if missing:
        for line in missing:
            print("MISSING " + line)
        return 1
    report = {"source": data["source"], "target": data["target"],
              "files": {rel: digest(os.path.join(source, rel)) for rel in data["shared"]}}
    with open(os.path.join(target, "shared-files.json"), "w", encoding="utf-8",
              newline="") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=1)
        handle.write("\n")
    print("extension shared files synced: %d" % len(data["shared"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
