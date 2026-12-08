# 上游同步体检

本 fork 与官方 `ADVICEsama/CivitaiFreeTool` 长期分叉：我们保留了 2.x 版本轨、AI/自动化层、
ComfyUI 与资源库等能力，官方继续走 3.x。每次吸收上游，真正费时间的不是合代码，而是先回答
「这次该看哪里」——哪些文件两边都改过、哪些改动只是文档、哪些测试必须重跑。

`scripts/upstream_sync.py` 把这一步固化成一条命令。它只读 git，不写仓库、不联网（除非 `--fetch`）。

## 用法

```bash
python scripts/upstream_sync.py --fetch            # 拉取上游 tag，打印报告
python scripts/upstream_sync.py --write            # 报告落盘 docs/upstream-sync/<日期>.md
python scripts/upstream_sync.py --json             # 给脚本/CI 用的结构化输出
python scripts/upstream_sync.py --strict           # 有重叠文件时退出码 1
python scripts/upstream_sync.py --base b96ed1e     # 以指定提交为基准（复盘历史同步）
```

默认基准是 `merge-base(HEAD, upstream/main)`，目标分支 `upstream/main`；`--upstream` 可换引用。

## 报告怎么读

- **上游新提交**：`git log --reverse` 的完整列表，带短 SHA 与日期。
- **重叠文件**：上游改过、我们也改过的文件。分三档：
  - 高风险：`native/`、`web/`、`webui.py`、`main_web.py`、扩展目录——这些地方两边语义最容易打架；
  - 其余重叠：逐个看上游意图；
  - 文档/站点类：通常直接采上游。
- **仅本地改过的文件**：不必逐条看，只用来判断「上游有没有把我们的东西删掉」。
- **建议动作**：先跑 `symbol-map.py --verify`，再按重叠文件看上游提交，最后按匹配到的测试重跑。

## 判据的边界

- 只看 git 的文件级差异与文件名匹配（模块名及其 `-er/-or/-ing/-s` 词形，如 `downloader.py` 对
  `test_download_*.py`），不解析 C#/JS/Python 语法。所以「重叠」等于「要看」，不等于「会冲突」。
- 不做三方合并，也不改任何文件；合并仍由人决定。
- 结论受 `--base` 影响：从更早的提交起算，重叠会更多。

## 与发布流程的关系

同步、验证、发布是三步，这份报告只负责第一步的入口：

1. `upstream_sync.py --write` → 看重叠与测试建议；
2. 按重叠逐条吸收（语义冲突要写进提交说明，如「下载页保留单屏」）；
3. `python -m pytest tests test_browser_bridge.py -q` + 相关 CJS；
4. 发版按 [`docs/RELEASING.md`](RELEASING.md)，六个附件由 `scripts/build_release_assets.py` 生成。
