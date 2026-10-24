# 下一批五项功能契约（v1）

> 状态：**已实现**（2026-10-25）。五项功能都复用现有扫描、依赖解析、下载链与回收站，不复制底层逻辑。
> 所有删除/覆盖都必须由用户显式确认；所有“查不到”都要如实说明，不能伪装成“没有”。
>
> 验收：`tests/test_comfy_runtime*.py`、`tests/test_runtime_check_ui.cjs`、`tests/test_recipe.py`、
> `tests/test_recipe_ui.cjs`、`tests/test_model_usage.py`、`tests/test_usage_ui.cjs`、
> `tests/test_page_deps_popup.cjs`、`tests/test_firefox_parity.cjs`、`tests/test_update_safety.py`、
> `tests/test_update_safety_ui.cjs`，以及全量 Python / 扩展 VM / 相关 Playwright 回归。

## 1. 工作流运行前体检

### 1.1 目标

在现有模型依赖结果之上，回答“这个工作流现在能不能跑”。检查：

- 模型引用（复用 `model_deps` / `resolve_model_dependencies`）。
- 自定义节点：工作流节点类型 vs ComfyUI 已安装节点。
- 路径：ComfyUI 根、models 根、核心类型目录、可写性。
- 不执行自定义节点代码，不自动安装节点，不自动运行工作流。

### 1.2 数据源

- `comfyui_root`：配置项；为空时从 `comfyui_models_root` 的父目录推导。
- `comfyui_url`：配置项，默认 `http://127.0.0.1:8188`。
- 在线：`GET {comfyui_url}/object_info`（短超时，只读）。
- 离线：`custom_nodes/ComfyUI-Manager/extension-node-map.json` + 已安装包的
  `.git/config` / `pyproject.toml`。离线只能证明“节点包是否安装”，不能证明所有核心节点；
  无法证明的节点归入 `unknown`，绝不判成缺失。
- 工作流节点来自 `analyze_workflow` 的节点表；前端专用节点（Reroute / Note /
  PrimitiveNode / MarkdownNote 等）不参与缺失判断。

### 1.3 API

`workflow_runtime_check(path, refresh=False)`：

```json
{
  "ok": true,
  "workflow": {"file": "a.png", "path": "...", "node_count": 40},
  "comfyui": {"root": "...", "url": "...", "reachable": false, "source": "manager-map"},
  "models": {"items": ["..."], "missing": 2, "ambiguous": 1},
  "nodes": {
    "mode": "object_info | manager-map | unknown",
    "available": 120,
    "missing": [{"class_type": "X", "count": 1, "packs": [{"title": "...", "url": "...", "installed": false}]}],
    "unknown": ["Y"],
    "ignored": ["Reroute"]
  },
  "paths": {"models_root": "...", "exists": true, "writable": true, "type_dirs": ["checkpoints", "loras"]},
  "warnings": ["..."],
  "checked_at": 0
}
```

`comfy_runtime_status(refresh=False)` 返回同一份 ComfyUI/paths 摘要，供设置页和体检面板使用。

### 1.4 UI

工作流分析结果增加「运行体检」按钮，打开独立面板：

- 三块：模型、节点、路径。
- 模型缺失可转交现有依赖面板。
- 节点缺失列出 class_type、节点包名、仓库 URL；只提供复制/打开仓库，不自动安装。
- 面板登记到 `CftOverlays`，AI 可安全关闭。

## 2. 依赖配方导出 / 导入

### 2.1 配方形状

```json
{
  "schema_version": 1,
  "kind": "workflow | media | refs",
  "title": "水彩工作流",
  "created_at": "2026-10-24T00:00:00Z",
  "source": {"file": "a.png"},
  "models": [
    {"name": "x.safetensors", "type": "LORA", "base_model": "SDXL",
     "model_id": 1, "version_id": 2, "file_ids": [3], "sha256": "...", "required": true}
  ],
  "nodes": [{"class_type": "KSampler", "pack": {"title": "...", "url": "..."}}],
  "notes": []
}
```

- 不含本机绝对路径、API Key、代理凭据、Cookie。
- 模型最多 500 条、节点最多 500 条；ID 只接受正整数，哈希只接受十六进制。
- 导入时忽略未知字段、截断超长文本；不因单条非法而丢弃整份配方，非法项进 `warnings`。

### 2.2 API

- `export_dependency_recipe(refs, title="", source="", kind="refs")`
  返回 `{ok, recipe, json, markdown, filename}`，不写磁盘。
- `import_dependency_recipe(text)` 返回 `{ok, recipe, refs, warnings}`。
  支持纯 JSON，也支持 Markdown 里的 ```json 代码块。
- 导入后只打开依赖面板，不自动下载。

### 2.3 UI

- 工作流分析：「导出配方」。
- 依赖面板：「导出当前配方」。
- 资源库详情：「导出资源配方」。
- 资源库工具栏：「导入配方」（文件选择或粘贴 JSON）。
- 导出同时给「下载 JSON」「下载 Markdown」「复制 JSON」。

## 3. 模型使用画像与安全清理

### 3.1 数据源

- 模型：`Api.model_rows`（路径、名称、类型、底模、model/version ID、侧车）。
- 资源库：`MediaLibrary.dependency_rows()`（checkpoint / loras / models / generation resources）。
- 工作流：标准 ComfyUI 工作流目录（`<root>/user/default/workflows`、`<root>/workflows`）
  以及 CFT 分析过的文件缓存；只解析 `.json`，单文件上限 5MB，最多 2000 个。
- 覆盖范围必须回传：`media_scanned/total`、`workflows_scanned`、`workflow_sources`。
  没有扫描的目录不参与“未使用”结论，报告里写明。

### 3.2 API

- `model_usage_report(refresh=False)`：
  ```json
  {"ok": true, "coverage": {...}, "items": [...],
   "unused": [...], "multi_version": [...], "path_issues": [...], "missing_sidecar": [...]}
  ```
  每个 item：path/name/type/base/size/usage_count/media_count/workflow_count/last_used/
  version_ids/duplicate_group/path_issue/has_sidecar。
- `model_usage_profile(path)`：单个模型的引用样本（资源库条目、工作流路径、时间），
  最多各 50 条。
- `refresh_workflow_usage()`：重新扫描标准工作流目录并返回统计；不做删除。

### 3.3 UI

- 资源库工具栏：「模型使用」打开总览；模型管理详情增加「使用情况」区块。
- 总览按「未使用 / 多版本 / 路径异常 / 缺侧车」分栏；点击条目打开模型详情。
- 清理只调用现有回收站/删除接口，必须二次确认；被引用模型先显示引用数与样本。
- 报告是只读的；不自动删除、不自动移动。

## 4. 扩展端依赖抓取与一键补齐

### 4.1 页面范围

- C 站图片页 `/images/<id>`：通过桌面 `parse_image_models(url)` 读取资源；失败时扩展可
  用公开图片接口兜底。
- C 站模型页 `/models/<id>`：使用 URL 里的 modelId/versionId 和标签标题，不抓正文。

### 4.2 扩展行为

- 弹层/侧栏增加「当前页依赖」区：检查 → 显示本地已有/精确可补/需确认/多份。
- 用户勾选缺失项后点「在桌面端补齐」，只发送 refs，不直接下载。
- 扩展只发送页面 URL、模型/版本 ID、名称/类型；不读 Cookie、API Key、正文。
- 桌面离线/过旧：明确提示，不把“没查到”说成“未下载”。

### 4.3 桌面交接

- `set_pending_dependency_request(refs, source="extension")` 保存最后一次请求并递增
  `dep_req_rev`，不执行下载。
- `get_ui_flags` 增加 `dep_req_rev` / `dep_req_at`；前端发现新 rev 后调用
  `get_pending_dependency_request()`，用现有依赖面板打开。
- 请求最多 200 个引用，超长/非法项丢弃并如实返回。

## 5. 模型更新影响分析与安全回滚

### 5.1 更新影响

`update_impact(paths=None)`：只读，最多 50 个模型。

- 复用第 3 节使用索引：媒体/工作流引用数、样本、最后使用。
- 兼容性：本地/新版底模、模型类型、目标目录、目录可写、剩余空间、新版文件体积。
- 返回 `warnings`（未知版本、换底模、目标目录异常、空间不足、体积未知等）。
- 实现补充：`update_impact(paths=None, version_id="")` 可单选某一具体版本做影响分析
  （仅单路径时生效）；新版体积来自检查更新缓存的 `latest_size`/`ver_list[].size`，
  缓存里没有就如实返回未知，不联网补猜。

UI：检查更新结果行增加「影响」；批量更新确认框先显示影响摘要。

### 5.2 更新日志

`mm_update_models` / `mm_download_version` 入队时记录 `update_journal.json`：

```json
{"id": "...", "task_id": "...", "model_id": "...", "old_path": "...", "old_version": "...",
 "new_version": "...", "new_url": "...", "created_at": 0, "status": "queued|done|failed",
 "new_path": "...", "old_exists": true}
```

下载收尾完成时更新 `status/new_path/old_exists`；不新增下载逻辑。
`update_journal(refresh=True)` 会按任务队列/历史回填未落定的主任务状态，以及
「旧版重新下载」的回滚任务状态；日志最多保留 500 条、界面显示最近 100 条。

### 5.3 回滚

`update_journal(refresh=False)` 与 `rollback_update(entry_id, confirm=False)`：

- 未确认 → 返回 `need_confirm`，不动作。
- 旧版仍在：把新版主文件及附属文件移入回收站；旧版保持原位。
- 旧版已被替换/删除：只重新下载旧版到原目录，不删除新版；完成后再由用户决定。
- 任何情况下都不静默覆盖、不静默删除；回滚结果写回日志。

UI：「更新记录」面板列出最近 100 条，显示旧版/新版、状态、旧版是否还在；
按钮「打开旧版」「回滚（移新版到回收站）」「重新下载旧版」。

## 6. 安全边界（五项共同）

- 不执行工作流、不加载自定义节点代码、不自动安装节点。
- 不自动下载、不覆盖、不删除旧版；删除/回滚必须显式确认并走回收站。
- 不读取或回传 API Key/Cookie；配方、扩展请求、日志都不含密钥与绝对路径。
- 新接口只监听本机回环，沿用 `/api/rpc` 与现有 Key 门禁。
- 所有结论带覆盖范围或来源；无法证明的内容标 `unknown`，不标 `missing`。

## 7. 验收

1. `comfy_runtime`：在线/离线、缺失节点映射、前端节点过滤、路径检查、不执行代码。
2. `recipe`：JSON/Markdown 往返、非法项、超长、去路径/密钥、导入后不下载。
3. `model_usage`：媒体+工作流计数、未使用、多版本、覆盖范围、样本上限。
4. 扩展：图片/模型页分类、refs 形状、桌面交接、离线提示、不发送正文。
5. 更新影响/回滚：影响计数、日志、未确认拒绝、回收站回滚、旧版缺失时只恢复不删除。
6. 全量 Python、相关 Playwright、扩展 VM/Chromium 回归通过。

## 8. English summary

This batch adds a ComfyUI runtime preflight (models, custom nodes, paths), portable
dependency recipes, a model-usage profile with safe cleanup, extension-side page dependency
capture with explicit desktop handoff, and update impact analysis with a rollback journal.
Everything is read-only until the user confirms; no workflow execution, node installation,
silent download, overwrite, or deletion is introduced.
