"""上游同步体检：把「这次要手工看哪些文件」变成一条命令。

背景：本 fork 每次吸收上游都要做同一套判断——上游改了什么、哪些文件我们也改过、
哪些测试要重跑。手工做过两次之后，规则已经稳定，没必要再靠人记。

跑法：
    python scripts/upstream_sync.py                 # 只看报告，不改仓库
    python scripts/upstream_sync.py --fetch         # 先 git fetch upstream --tags
    python scripts/upstream_sync.py --write         # 落盘 docs/upstream-sync/<日期>.md
    python scripts/upstream_sync.py --strict        # 有重叠文件就退出码 1（给 CI 用）

判定只用 git 与文件名，不解析 C#/JS/Python 语法，因此结论是「要看哪里」，不是「一定冲突」。
"""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 上游碰一下就值得多看一眼的路径：原生壳、窗口、前端入口、扩展
HIGH_RISK = ("native/", "web/", "webui.py", "main_web.py", "main.py",
             "chrome-extension/", "firefox-extension/", "native_chrome.py")
# 这些目录里的变更几乎不会与我们冲突，报告里合并成一行
LOW_RISK = ("docs/", "README", "CHANGELOG", ".github/")


def git(*args, check=True):
    proc = subprocess.run(["git", "-C", ROOT, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if check and proc.returncode != 0:
        raise RuntimeError("git %s 失败：%s" % (" ".join(args), (proc.stderr or "").strip()[:400]))
    return proc.stdout


def merge_base(ref):
    return git("merge-base", "HEAD", ref).strip()


def name_status(base, ref):
    """{path: 状态字母}；rename/copy 只取新路径。"""
    out = {}
    for line in git("diff", "--name-status", "-M", base, ref).splitlines():
        parts = line.strip().split("\t")
        if len(parts) < 2:
            continue
        status = parts[0][:1]
        out[parts[-1]] = status
    return out


def classify(upstream_changes, our_changes):
    """按「谁改过」分三桶。返回 {path: 状态} 的三个 dict。"""
    overlap, upstream_only, ours_only = {}, {}, {}
    for path, status in upstream_changes.items():
        if path in our_changes:
            overlap[path] = status
        else:
            upstream_only[path] = status
    for path in our_changes:
        if path not in upstream_changes:
            ours_only[path] = "M"
    return overlap, upstream_only, ours_only


def is_high_risk(path):
    return any(path.startswith(prefix) or path == prefix.rstrip("/") for prefix in HIGH_RISK)


def is_low_risk(path):
    return any(path.startswith(prefix) for prefix in LOW_RISK)


def _module_stems(overlap_paths):
    """模块名及其常见词形：downloader.py 也要能对上 test_download_*.py。"""
    stems = set()
    for path in overlap_paths:
        stem = os.path.splitext(os.path.basename(path))[0].lower()
        if not stem:
            continue
        stems.add(stem)
        for suffix in ("er", "or", "ing", "s"):
            if stem.endswith(suffix) and len(stem) > len(suffix) + 3:
                stems.add(stem[:-len(suffix)])
    return stems


def related_tests(overlap_paths, test_names):
    """按模块名匹配测试文件：webui.py → tests/test_webui*.py，downloader.py → test_download_*。"""
    stems = _module_stems(overlap_paths)
    hits = []
    for name in test_names:
        low = name.lower()
        if any(stem in low for stem in stems):
            hits.append(name)
    return sorted(hits)


def list_tests():
    tests_dir = os.path.join(ROOT, "tests")
    if not os.path.isdir(tests_dir):
        return []
    return [name for name in os.listdir(tests_dir) if name.endswith((".py", ".cjs"))]


def commits(base, ref):
    raw = git("log", "--reverse", "--format=%h\t%ad\t%s", "--date=short", "%s..%s" % (base, ref))
    return [line.split("\t", 2) for line in raw.splitlines() if line.strip()]


def summarize(upstream_changes, our_changes, test_names):
    overlap, upstream_only, ours_only = classify(upstream_changes, our_changes)
    high = sorted(path for path in overlap if is_high_risk(path))
    low = sorted(path for path in overlap if is_low_risk(path))
    rest = sorted(set(overlap) - set(high) - set(low))
    return {
        "overlap": overlap,
        "upstream_only": upstream_only,
        "ours_only": ours_only,
        "high_risk": high,
        "low_risk": low,
        "other_overlap": rest,
        "tests": related_tests(list(overlap), test_names),
    }


def render_markdown(base, ref, commit_rows, summary, counts):
    lines = ["# 上游同步体检（%s）" % date.today().isoformat(), ""]
    lines.append("- 基准提交：`%s`" % base[:12])
    lines.append("- 目标分支：`%s`" % ref)
    lines.append("- 上游新提交：**%d**；上游改动文件 **%d**；我们也改过 **%d**"
                 % (len(commit_rows), counts["upstream"], counts["ours"]))
    lines.append("")
    if commit_rows:
        lines.append("## 上游新提交")
        for sha, day, subject in commit_rows:
            lines.append("- `%s` %s %s" % (sha, day, subject))
        lines.append("")
    lines.append("## 需要手工判断的重叠文件（%d）" % (len(summary["high_risk"]) + len(summary["other_overlap"])))
    if summary["high_risk"]:
        lines.append("")
        lines.append("高风险（原生壳 / 前端入口 / 扩展）：")
        for path in summary["high_risk"]:
            lines.append("- `%s`（上游 %s）" % (path, summary["overlap"][path]))
    if summary["other_overlap"]:
        lines.append("")
        lines.append("其余重叠：")
        for path in summary["other_overlap"]:
            lines.append("- `%s`（上游 %s）" % (path, summary["overlap"][path]))
    if not summary["high_risk"] and not summary["other_overlap"]:
        lines.append("无：上游改的文件我们一处都没碰过，可以直接合。")
    if summary["low_risk"]:
        lines.append("")
        lines.append("文档/站点类重叠（通常直接采上游即可）：")
        lines.extend("- `%s`" % path for path in summary["low_risk"])
    if summary["ours_only"]:
        lines.append("")
        lines.append("## 仅本地改过的文件（%d，不必逐条看）" % len(summary["ours_only"]))
        preview = sorted(summary["ours_only"])[:12]
        lines.extend("- `%s`" % path for path in preview)
        if len(summary["ours_only"]) > len(preview):
            lines.append("- ……共 %d 个" % len(summary["ours_only"]))
    lines.append("")
    lines.append("## 建议动作")
    lines.append("1. 先跑 `python scripts/symbol-map.py --verify`，确认接口契约没漂。")
    lines.append("2. 重叠文件逐个看上游意图（`git show <sha> -- <path>`），决定采纳/保留/改写。")
    if summary["tests"]:
        lines.append("3. 至少重跑这些测试：%s" % "、".join("`tests/%s`" % name for name in summary["tests"][:12]))
    else:
        lines.append("3. 没有按文件名匹配到测试，直接跑全量：`python -m pytest tests test_browser_bridge.py -q`。")
    lines.append("")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="上游同步体检：列出新提交、重叠文件与相关测试")
    parser.add_argument("--upstream", default="upstream/main", help="上游引用（默认 upstream/main）")
    parser.add_argument("--base", default="", help="基准提交（默认 merge-base）")
    parser.add_argument("--fetch", action="store_true", help="先 git fetch upstream --tags")
    parser.add_argument("--write", nargs="?", const="", default=None,
                        help="落盘报告；不带路径时写 docs/upstream-sync/<日期>.md")
    parser.add_argument("--json", action="store_true", help="输出 JSON 而不是 Markdown")
    parser.add_argument("--strict", action="store_true", help="有重叠文件时退出码 1")
    args = parser.parse_args(argv)

    if args.fetch:
        git("fetch", "upstream", "--tags")
    base = args.base or merge_base(args.upstream)
    if not base:
        raise RuntimeError("取不到 merge-base，先确认 %s 存在" % args.upstream)
    upstream_changes = name_status(base, args.upstream)
    our_changes = name_status(base, "HEAD")
    commit_rows = commits(base, args.upstream)
    summary = summarize(upstream_changes, our_changes, list_tests())
    counts = {"upstream": len(upstream_changes), "ours": len(our_changes)}
    overlap_total = len(summary["high_risk"]) + len(summary["other_overlap"]) + len(summary["low_risk"])

    if args.json:
        payload = {
            "base": base,
            "upstream": args.upstream,
            "commits": [{"sha": sha, "date": day, "subject": subject} for sha, day, subject in commit_rows],
            "counts": counts,
            "overlap": sorted(summary["overlap"]),
            "high_risk": summary["high_risk"],
            "tests": summary["tests"],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        report = render_markdown(base, args.upstream, commit_rows, summary, counts)
        print(report)
        if args.write is not None:
            target = args.write or os.path.join(ROOT, "docs", "upstream-sync", date.today().isoformat() + ".md")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(report)
            print("\n已写入 %s" % target, file=sys.stderr)

    if args.strict and overlap_total:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
