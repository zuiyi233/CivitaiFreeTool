# -*- coding: utf-8 -*-
"""本地化硬编码门禁：按文件统计中文字面量，新增量不得超过基线。

基线记录的是「尚未迁移的旧界面」现状，不代表这些文案已经本地化。新组件必须用
CFTI18n 语义 key；确实需要保留的后端原始提示要单独说明，而不是把基线调高。
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")
BASELINE = os.path.join(ROOT, "docs", "localization-hardcoded.json")
CJK = re.compile(r"[\u3400-\u9fff]")
COMMENT_BLOCK = re.compile(r"/\*.*?\*/", re.S)
COMMENT_LINE = re.compile(r"(?m)//[^\n]*")
IGNORE = {"i18n-catalog.js"}


def strip_comments(text):
    return COMMENT_LINE.sub("", COMMENT_BLOCK.sub("", text))


def scan():
    counts = {}
    for name in sorted(os.listdir(WEB)):
        if not name.endswith(".js") or name in IGNORE:
            continue
        try:
            with open(os.path.join(WEB, name), encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            continue
        value = len(CJK.findall(strip_comments(text)))
        if value:
            counts[name] = value
    return counts


def load_baseline(path=BASELINE):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, TypeError):
        return {}
    return {str(k): int(v) for k, v in (data.get("counts") or {}).items()}


def check(counts, baseline):
    made_worse = {name: value for name, value in counts.items()
                  if value > int(baseline.get(name, 0))}
    return {"ok": not made_worse, "counts": counts, "baseline": baseline,
            "made_worse": made_worse,
            "total": sum(counts.values())}


def main(argv=None):
    parser = argparse.ArgumentParser(description="中文字面量基线门禁")
    parser.add_argument("--write", action="store_true", help="把当前计数写成新基线")
    parser.add_argument("--check", action="store_true", help="超过基线时退出 1")
    parser.add_argument("--baseline", default=BASELINE)
    args = parser.parse_args(argv)
    counts = scan()
    if args.write:
        os.makedirs(os.path.dirname(args.baseline), exist_ok=True)
        with open(args.baseline, "w", encoding="utf-8", newline="") as fh:
            json.dump({"note": "尚未迁移的旧界面；新组件不得增加计数", "counts": counts},
                      fh, ensure_ascii=False, indent=1)
        print("已写入 %s（%d 个文件 / %d 处）" % (args.baseline, len(counts), sum(counts.values())))
        return 0
    report = check(counts, load_baseline(args.baseline))
    for name, value in sorted(report["made_worse"].items()):
        print("FAIL %s：%d（基线 %d）" % (name, value, report["baseline"].get(name, 0)))
    print("中文字面量 %d 处；较基线新增 %d 个文件" % (report["total"], len(report["made_worse"])))
    return 0 if report["ok"] or not args.check else 1


if __name__ == "__main__":
    sys.exit(main())
