# -*- coding: utf-8 -*-
"""CFT 工作流体检 CLI：把保存的工作流/API prompt 交给运行中的 ComfyUI 出报告。

为什么走 HTTP：体检的判定真源在插件（folder_paths 本地目录 + 对照名侧车），
离开 ComfyUI 进程就没有可信的目录清单。所以 CLI 只做「读文件 → 请求 → 落盘/打印」，
判定口径与面板完全一致，不另写一套。

用法：
    python scripts/cft_health_cli.py 工作流.json
    python scripts/cft_health_cli.py 工作流.json --url http://127.0.0.1:8188 --out 报告.md
    python scripts/cft_health_cli.py 工作流.json --strict      # 有问题时退出码 1（可进 CI）

退出码：0 正常；1 --strict 且有需要处理的引用；2 连接/解析失败。
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def _load(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _classify(data):
    """保存的工作流 → workflow；API prompt → prompt。"""
    if isinstance(data, dict) and isinstance(data.get("nodes"), list):
        return {"workflow": data}
    if isinstance(data, dict) and data and all(
            isinstance(v, dict) and "class_type" in v for v in data.values()):
        return {"prompt": data}
    if isinstance(data, dict) and isinstance(data.get("prompt"), dict):
        return {"prompt": data["prompt"]}
    raise ValueError("认不出这是工作流还是 API prompt（既没有 nodes 数组，也不是 class_type 映射）")


def request_report(base, payload, timeout=60.0):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        base.rstrip("/") + "/cft/report", data=body,
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    if not isinstance(data, dict) or not data.get("ok"):
        raise ValueError(str((data or {}).get("msg") or "报告接口返回异常")[:300])
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description="CFT 工作流体检（只读，调运行中的 ComfyUI 插件）")
    parser.add_argument("workflow", help="工作流 JSON 或 API prompt JSON")
    parser.add_argument("--url", default="http://127.0.0.1:8188", help="ComfyUI 地址")
    parser.add_argument("--out", default="", help="把 Markdown 报告写到这个文件")
    parser.add_argument("--json", dest="json_out", default="", help="把 JSON 报告写到这个文件")
    parser.add_argument("--strict", action="store_true", help="有问题时退出码 1")
    parser.add_argument("--quiet", action="store_true", help="不打印 Markdown 正文")
    parser.add_argument("--timeout", type=float, default=60.0)
    args = parser.parse_args(argv)

    try:
        payload = _classify(_load(args.workflow))
    except (OSError, ValueError) as exc:
        print("读取失败：%s" % exc, file=sys.stderr)
        return 2
    payload["meta"] = {"workflow": os.path.basename(args.workflow)}
    try:
        data = request_report(args.url, payload, args.timeout)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        print("体检接口 %s：%s %s" % (exc.code, exc.reason, detail), file=sys.stderr)
        print("（插件未安装或版本过旧时没有 /cft/report；确认 ComfyUI 已加载 cft-lora-picker）", file=sys.stderr)
        return 2
    except (urllib.error.URLError, OSError) as exc:
        print("连不上 ComfyUI（%s）：%s" % (args.url, exc), file=sys.stderr)
        return 2
    except ValueError as exc:
        print("报告解析失败：%s" % exc, file=sys.stderr)
        return 2

    markdown = str(data.get("markdown") or "")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(markdown)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(data.get("json") or {}, fh, ensure_ascii=False, indent=1)
    if not args.quiet:
        print(markdown)
    counts = data.get("counts") or {}
    print("结论：可修复 %d · 多义 %d · 缺失 %d · 正常 %d"
          % (counts.get("alias", 0), counts.get("ambiguous", 0),
             counts.get("missing", 0), counts.get("ok", 0)),
          file=sys.stderr if args.quiet else sys.stdout)
    problems = int(data.get("problems") or 0)
    if problems and args.strict:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
