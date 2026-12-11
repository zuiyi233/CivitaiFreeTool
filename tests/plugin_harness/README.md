# CFT 插件无头验收（mock 桥）

不启动 ComfyUI、不需要桌面端：`server.py` 只回答插件真正调用的那几个路由，
`checks.mjs` 用 Playwright 驱动真实浏览器断言行为。

```bash
node tests/plugin_harness/run.cjs
```

覆盖：

- **health**：横幅 → 面板 → 提交前体检档位写回 → 诊断面板 → 修复前快照 → 一键修复 →
  类型筛选 → 节点定位 → ↑↓ 键盘 → 忽略/恢复 → 搜索（排序透传、`/cft/thumb` 样图、更多结果）→
  下载进度 → 入队 → 体检报告请求 → 本地已有「用本地名」→ 空态
- **health-ok**：全部在位时点菜单仍给面板与 toast；空工作流给出提示
- **stack**：`CftLoraStack` 芯片序号、Alt+↓ 重排、Space 停用、拖拽
- **picker**：无预览图占位、预设保存（POST `/cft/presets`）与套用回选择
- **image picker**：方向键/Home/End、Enter 单选、Space 批量、批量插入回调、最近排序、`/` 聚焦、
  output 源、2 张对比视图、批量收藏（POST `/cftimg/collect`）

依赖：Node 20+、PyInstaller 不用，Playwright（`npm install --no-save playwright@1.64.0`）
与系统 `python`（`PYTHON=python3` 可覆盖）。CI 见 `.github/workflows/test.yml` 的 `plugin_harness`。
