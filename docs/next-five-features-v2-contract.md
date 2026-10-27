# 下一批五项功能契约 v2（工作流可迁移、可复现、可信任）

> 状态：**已实现（2026-10-25）**。上一批已交付运行体检、依赖配方、使用画像、
> 扩展当前页依赖、更新影响与安全回滚；本批不重复实现这些能力，只在其上闭环。
>
> 实施顺序：**1 节点环境诊断 → 2 工作流迁移包 → 4 批量依赖收集 → 3 内容索引与完整性 → 5 一键准备编排**。
> 所有结论必须带来源/覆盖范围；无法证明的状态标 `unknown`，不标 `missing`。

## 0. 实施状态

| # | 功能 | 主要落点 | 验证 |
|---|---|---|---|
| 1 | 节点环境诊断 | `comfy_runtime.node_environment`、`workflow_runtime_check` / `node_environment` API、运行体检「节点环境」 | `test_comfy_runtime.py`、`test_comfy_runtime_api.py`、`test_runtime_check_ui.cjs` |
| 2 | 工作流迁移包 | `workflow_bundle.py`、`export/inspect/restore_workflow_bundle`、`web/workflow-bundle.js` | `test_workflow_bundle.py`、`test_workflow_bundle_ui.cjs` |
| 3 | 扩展批量依赖 | `lib/page-deps.js`、双浏览器 `background.js`/弹层、`_dependency_pages` 清洗 | `test_extension_batch.cjs`、`test_firefox_parity.cjs`、`test_page_deps_popup.cjs`、`test_dependency_handoff.py` |
| 4 | 内容索引与完整性 | `model_integrity.py`、`hash_index_*` / `model_integrity_report`、`web/integrity.js` | `test_model_integrity.py`、`test_integrity_ui.cjs` |
| 5 | 一键准备编排 | `workflow_prepare`、`web/workflow-prepare.js`、工作流结果「一键准备」 | `test_workflow_prepare.py`、`test_workflow_prepare_ui.cjs` |

执行面仍复用既有确认链：迁移包下载/写盘、依赖下载、回收站删除都需要二次确认；本批没有新增
AI 工具，`ai_contract.py` 仍为 29 工具 / 21 事件。全量 Python 回归 1436 passed / 7 skipped；
浏览器与扩展 VM 用例全绿（含上述新增用例）。

## 1. 自定义节点环境诊断与安装计划

### 1.1 目标

把“缺哪个 `class_type`”推进到“缺哪个节点包、声明了哪些依赖、日志里为什么加载失败”，
生成可复制、可核对的安装/更新清单。仍然**不执行节点代码、不运行 pip、不自动安装**。

### 1.2 数据源

- `custom_nodes/*` 只读：目录名、`.git/config` 远端、`.git/HEAD` 短提交、`pyproject.toml`
  名称/版本/仓库、`requirements.txt` / `pyproject` 依赖声明、是否 `.disabled`。
- ComfyUI-Manager `extension-node-map.json`：`class_type → 节点包` 映射（离线也可用）。
- 运行中的 `/object_info`：节点类可用性；不读取节点实现。
- ComfyUI 日志（若存在）：只读尾部有限字节，提取 `IMPORT FAILED` / `ModuleNotFoundError` /
  相关 traceback，最多 20 条。日志位置按根目录常见候选查找；找不到就如实说明。

### 1.3 API

`node_environment(path="", refresh=False)`：

```json
{
  "ok": true,
  "coverage": {"mode": "object_info | manager-map | unknown", "root": "...", "log": "..."},
  "summary": {"installed": 12, "disabled": 1, "missing_packs": 2,
               "missing_classes": 5, "unknown_classes": 3, "conflicts": 1, "load_errors": 1},
  "packs": [
    {"name": "...", "title": "...", "repo": "...", "version": "...", "commit": "abc1234",
     "disabled": false, "nodes_count": 12, "requirements": ["torch", "..."],
     "requirements_status": "declared | unknown"}
  ],
  "missing": [
    {"title": "...", "repo": "...", "classes": ["X"], "required_by": 2,
     "requirements": ["..."], "install_hint": "git clone ... ; pip install -r ..."}
  ],
  "conflicts": [{"class_type": "X", "packs": [{"title": "...", "repo": "..."}]}],
  "load_errors": [{"pack": "...", "line": "IMPORT FAILED ...", "reason": "..."}],
  "unknown": [{"class_type": "Y", "reason": "..."}],
  "warnings": ["..."]
}
```

- 传 `path` 时只分析该工作流需要的节点；不传时给出全量节点包诊断（可用于设置页）。
- `install_hint` 只是文本，不执行；不得把本机绝对路径写进可分享的配方/迁移包。
- 依赖声明只代表“包声明了什么”，未读取 ComfyUI 的 Python 环境时一律标 `requirements_status=unknown`，
  不假装知道 pip 已安装状态。

### 1.4 UI

工作流「运行体检」增加“节点环境”区块：

- 已装/禁用/缺失节点包、重复类冲突、日志加载失败。
- 缺失包列出 class、仓库、声明依赖、可复制的安装/更新命令。
- “安装后复检”重新读取环境；不自动安装、不自动重启 ComfyUI。
- 面板登记 `CftOverlays`，AI 可安全关闭。

### 1.5 验收

- 在线/离线节点映射、禁用包、重复类、requirements 声明、日志片段解析。
- 不执行任何 `custom_nodes` 代码；不调用 pip；不写 ComfyUI 目录。
- 现有 `workflow_runtime_check` 的模型/节点/路径结论不回归。

## 2. 工作流迁移包

### 2.1 目标

把“配方”升级成可跨机/分享复原的迁移包：工作流本体（可选）+ 模型配方 + 节点安装计划 +
来源/备注。默认**不打包模型权重**，模型仍从官方来源下载。

### 2.2 包格式

```json
{
  "schema_version": 1,
  "kind": "cft-workflow-bundle",
  "title": "...",
  "created_at": "...",
  "source": {"file": "a.json", "url": ""},
  "workflow": {"file": "...", "node_count": 32},
  "workflow_file": {"name": "a.json", "text": "..."},
  "recipe": {"schema_version": 1, "kind": "workflow", "models": [], "nodes": []},
  "node_plan": {"missing": [], "packs": []},
  "notes": []
}
```

- `workflow_file` 支持 JSON 文本；PNG/WebP 可用 base64，单文件上限 16MB；超限跳过并写 warning。
- 不含本机绝对路径、API Key、Cookie、签名下载链；模型条目只保留 ID/名称/类型/哈希。
- 导入忽略未知字段、截断超长文本；非法包整体拒绝。

### 2.3 API

- `export_workflow_bundle(path)`：返回 `{ok, bundle, json, filename, warnings}`，不写盘。
- `inspect_workflow_bundle(text)`：返回 `{ok, bundle, plan, warnings}`；`plan` 含
  `models`（本地/精确可补/需确认/多份）、`nodes`（缺失/未知）、`paths`、`blockers`。
  只读，不下载。
- `restore_workflow_bundle(text, dest_dir="", confirm=False)`：
  - 未确认 → `{ok:true, need_confirm:true, plan}`，不动作。
  - 确认后只对“精确可补齐”的模型调用现有 `download_model_dependencies`；候选/多份不猜，
    转交依赖面板。工作流文件仅在 `dest_dir` 明确且已存在时写入，不覆盖同名文件。
  - 完成后不自动运行工作流；结果写回返回体，失败项不阻塞其它项。
- 迁移包中的节点安装计划只展示/复制，不自动安装。

### 2.4 UI

- 工作流分析：「导出迁移包」。
- 资源库工具栏/工作流页：「导入迁移包」。
- 导入预览显示模型、节点、路径与 blocker；按钮「补齐可确定项」「交给依赖面板」「保存工作流文件」。
- 任何下载/写文件前显式确认；关闭确认框 = 取消。

### 2.5 验收

- JSON/PNG 两种来源导出导入往返；路径/密钥剥离；超限文件 warning。
- 未确认不下载、不写盘；同名工作流不覆盖；候选模型不自动选择。
- 复用现有依赖解析、下载链、运行体检，不新增下载实现。

## 3. 模型内容索引与完整性体检

### 3.1 目标

让“没有侧车、改过名、移动过”的模型也能被依赖匹配、查重和使用画像识别；同时发现截断/
损坏/可疑文件。索引是**可选的后台只读任务**，不是启动必做项。

### 3.2 索引

- 存储：`model_hash_index.json`（APP_DIR），版本 1；键为规范化绝对路径，值为
  `{path, size, mtime, sha256, at}`；最多保留当前模型根内的条目。
- 增量：`path + size + mtime` 未变则跳过；`refresh=True` 强制重算。
- 线程：单线程、分块读取（默认 1MB），可暂停/继续；正在下载/等待中的文件跳过。
- 覆盖：只扫配置的模型根，不扫系统盘；不联网、不写模型文件、不删除。

### 3.3 完整性体检

- safetensors：头长度、JSON 可解析、`data_offsets` 不越界、文件非 0 字节/非截断。
- 孤儿 `.part`、0 字节文件、缺失侧车、哈希与侧车/C 站声明不一致。
- 旧格式 `.ckpt/.pt/.pth/.bin`：使用 `pickletools` 做有界前缀静态 opcode 扫描（不 unpickle、
  不执行代码）；扫描范围与 partial 状态如实返回。
- 结论分级 `ok / warn / bad / unknown`；`unknown` 不冒充安全。

### 3.4 API

- `hash_index_status()`：`{running, paused, done, total, hashed, skipped, errors, coverage, at}`
- `hash_index_start(paths=None, refresh=False)` / `hash_index_pause()`
- `model_integrity_report(paths=None)`：最多 200 个路径；返回每个文件的索引状态、头校验、
  哈希对账、pickle 扫描、问题与建议动作（只读，不执行）。
- `model_integrity_report` 不自动重下/删除；UI 只提供「重新下载」「打开目录」「移入回收站」
  （最后一项仍二次确认）。

### 3.5 UI

- 模型管理/资源库工具栏「内容索引」：覆盖率、开始/暂停、进度、错误。
- 模型详情「完整性」区块：safetensors/哈希/侧车结论；旧格式显示“仅前缀扫描”。
- 批量体检结果按严重度分组；不给未扫描文件伪造 `ok`。

### 3.6 验收

- 索引增量/暂停/跳过在途文件；路径越界拒绝；索引文件原子写入。
- safetensors 正常/截断/坏头；pickle 正常/可疑 opcode；unknown 不被当成安全。
- 不联网、不执行代码、不删除、不修改模型文件。

## 4. 扩展批量依赖收集与桌面依赖批次

### 4.1 目标

当前页依赖只能处理一个页面；一次打开多个模型/图片页时，用户仍要逐页点。本功能把
“多个 C 站标签页 → 一个依赖批次”交给桌面端，仍由用户确认下载。

### 4.2 扩展行为

- 弹层/侧栏新增「收集全部 C 站标签页」：只处理 `civitai.com/.red` 的模型页与图片页。
- 每个页面只发送 URL、标题、模型/版本 ID；图片页仍优先桌面 `parse_image_models`，失败再走
  公开图片接口（`credentials:'omit'`）。
- 结果按页面分组、跨页去重；最多 50 页 / 200 个引用；显示本地已有/精确可补/需确认。
- 用户勾选后一次性交给桌面端；扩展不直接下载、不读正文/Cookie/API Key。

### 4.3 桌面交接

- `set_pending_dependency_request(refs, source="extension", pages=None)` 扩展第三个参数；
  `pages` 只保留 `{url,title}`，最多 50 条；refs 走现有 `recipe.build_recipe` 清洗。
- `get_ui_flags` 的 `dep_req_rev` 机制不变；前端发现新请求后打开依赖面板，并显示“来自 N 个页面”。
- 旧桌面端不认第三个参数：扩展仍按两参数降级，或明确提示升级；不伪装成功。

### 4.4 UI

- 扩展弹层：批量收集按钮、来源页面列表、汇总勾选、交接按钮。
- 桌面依赖面板：标题/副标题显示来源页数；refs 仍走现有候选确认与下载链。
- 可一键把该批次导出为迁移包草稿（复用第 2 节），但不自动下载。

### 4.5 验收

- Chrome/Firefox 双浏览器：多页收集、分类白名单、去重、上限、离线/旧版提示。
- 不读页面正文/Cookie/Key；不在扩展内下载；桌面确认前零下载。
- 原有单页依赖与批量下载不回归。

## 5. 一键准备编排

### 5.1 目标

把分析、依赖匹配、节点计划、运行体检、配方/迁移包串成一个只读计划；用户或 AI 不需要
记调用顺序。**计划只读，执行仍需确认。**

### 5.2 API

`workflow_prepare(path, refresh=False)`：

```json
{
  "ok": true,
  "ready": false,
  "workflow": {"file": "a.json", "node_count": 32},
  "models": {"local": 2, "exact": 1, "candidate": 1, "ambiguous": 0, "items": []},
  "nodes": {"missing": [], "unknown": [], "mode": "object_info"},
  "environment": {"missing_packs": [], "conflicts": [], "load_errors": []},
  "paths": {"ok": true, "warnings": []},
  "recipe": {"schema_version": 1, "models": [], "nodes": []},
  "blockers": [{"code": "missing_models", "count": 1, "action": "open_dependency_panel"}],
  "actions": [
    {"id": "download_exact", "label": "补齐可确定模型", "api": "download_model_dependencies"},
    {"id": "open_deps", "label": "检查候选模型", "api": "resolve_model_dependencies"},
    {"id": "export_bundle", "label": "导出迁移包", "api": "export_workflow_bundle"},
    {"id": "open_nodes", "label": "查看节点安装计划", "api": "node_environment"}
  ],
  "warnings": []
}
```

- `ready` 只在模型/节点/路径均无 blocker 时为 true；ComfyUI 离线属于 blocker（不能确认节点）。
- 不返回模型文件内容、不执行下载、不写盘。
- AI 侧把同一结果投影为只读工具（若新增工具，必须同步 `ai_contract.py`、OpenAPI/MCP/CLI
  文档与工具计数）；下载仍走现有需确认工具。

### 5.3 UI

- 工作流分析结果增加「一键准备」：展示 ready/blockers，按动作打开现有依赖面板、节点环境、
  迁移包或运行体检；不新增第二套下载/安装实现。
- 重新分析后刷新计划；关闭面板不执行任何动作。

### 5.4 验收

- 模型缺失/候选、节点缺失、路径异常、ComfyUI 离线分别生成正确 blocker/action。
- 计划阶段零写入、零下载、零执行；动作按钮仍走既有确认链。
- AI 工具（若新增）与 UI 返回同一份计划，字段一致。

## 6. 共同安全边界

- 不执行工作流、不加载/执行自定义节点代码、不运行 pip、不自动安装。
- 不自动下载、不覆盖、不静默删除；下载/回滚/清理必须显式确认，删除只走回收站。
- 不读取或回传 API Key/Cookie/页面正文；迁移包/配方/安装清单不含本机路径与密钥。
- 新接口只监听本机回环，沿用 `/api/rpc` 与现有 Key 门禁。
- 无法证明的内容标 `unknown`；覆盖范围、日志缺失、旧格式扫描 partial 都要写出来。

## 7. 实施顺序

1. 节点环境诊断（第 1 节）——直接补“节点不齐”。
2. 工作流迁移包（第 2 节）——把配方变成可复原流程。
3. 批量依赖收集（第 4 节）——低成本快赢，扩展侧多页收集。
4. 内容索引与完整性（第 3 节）——后台长跑，提升真实库准确性与安全性。
5. 一键准备编排（第 5 节）——最后收口，人和 Agent 共用同一计划。

## 8. 验收与回归

- 单元：`comfy_runtime` 节点环境、`bundle` 编解码、`model_integrity` 头/哈希/pickle、批次上限。
- API：未确认零动作、路径/密钥剥离、旧桌面端降级、候选不猜。
- UI：运行体检节点环境、迁移包导入预览、扩展双浏览器批量收集、索引/体检面板、一键准备计划。
- 回归：全量 Python、扩展 VM、Chrome/Firefox 弹层、相关 Playwright；工作区保持干净。

## 9. English summary

This batch extends the previous five features into a complete workflow portability and trust
pipeline: custom-node environment diagnosis and install plans, portable workflow bundles,
batch dependency capture from multiple browser tabs, an optional content-hash/integrity index,
and a read-only one-click readiness plan. Nothing is installed, executed, overwritten or deleted
automatically; every download, write and cleanup remains explicitly confirmed.
