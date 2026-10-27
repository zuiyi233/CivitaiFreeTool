# 下一批五项功能契约（v3）

> 状态：**已定稿（2026-10-25）**，按 1 → 2 → 3 → 4 → 5 实施。
> **实施状态（2026-10-26）：五项功能全部完成**；AI 契约已扩展到 33 工具（core 22 / vision 5 / admin 6），
> 新增 Python 与 Playwright 用例见各节验收。本批未提交、未推送、未重打便携包与发布附件。
> 本批只做本地资产、下载与数据安全，不把 C 站模型更新当作主线，不新增传输层。
> 所有下载、覆盖、恢复、删除仍必须由用户显式确认；只读报告不能把 `unknown` 说成安全。

## 0. 实施顺序与共同边界

| # | 功能 | 主要复用 | 新增 |
|---|---|---|---|
| 1 | 工作流库与批量准备 | `model_usage` 扫描缓存、`workflow_prepare`、`comfy_runtime` | `workflow_library` |
| 2 | 下载批次预检与磁盘预算 | `_enqueue_one` 落点决策、`download_model_dependencies` | `download_preflight` |
| 3 | 应用状态自检与备份/恢复 | `config._save_json_atomic`、`media_library` SQLite 备份 | `app_state_*` |
| 4 | 全局检索与命令面板 | 模型行、资源库 FTS/LIKE、工作流缓存、下载历史 | `global_search` |
| 5 | AI 契约覆盖新能力 | `ai_contract.py`、`ai_tools.py`、MCP/OpenAPI/CLI 投影 | 4 个只读/确认式工具 |

共同边界：

- 工作流只读：不执行工作流、不加载自定义节点代码、不自动安装节点。
- 下载只读预检：不建任务、不写文件；确认后才进入现有下载链。
- 备份默认剔除密钥；恢复只写应用状态，不碰模型、媒体与回收站。
- 全局检索只读：不扫描文件正文、不联网。
- 新能力只监听回环地址，沿用 `/api/rpc` 与现有 Key 门禁；AI 契约不新增事件类型。

---

## 1. 工作流库与批量准备

### 1.1 目标

把「工作流分析」从单文件操作扩展为可浏览的库：列出一个或多个 ComfyUI 工作流目录与分析历史里的全部工作流，显示每个工作流当前缺什么、能否直接准备，并把多个工作流的缺失依赖合并交给现有依赖面板。只读。

### 1.2 数据源与复用

- 文件发现：`model_usage.workflow_files(cfg, history)`，已覆盖
  `user/default/workflows`、`workflows` 与 `analyzed_workflows.json`，上限 2000 个、单文件 5MB。
- 解析缓存：`model_usage.scan_workflows` 的 `path -> (mtime_ns,size)` 缓存。
  `parse_workflow_file` 新增 `node_types`（去重、最多 500 个 class_type），
  旧缓存缺 `node_types` 时按过期处理，不能把整库节点误判成缺失。
- 模型匹配：`Api._model_index()` + `model_deps.match_refs`，口径与 `workflow_prepare` 一致。
- 节点检查：一次 `comfy_runtime.check_workflow`，输入所有工作流的 class_type 并集；
  按 class_type 回填每个工作流的缺失/未知，不逐个工作流重扫 `custom_nodes`。
- ComfyUI 状态：一次 `Api._comfy_runtime_status(refresh)`；30 秒内复用，不重复探测。
- 路径：沿用 `comfy_runtime.runtime_status` 的 models 根、类型目录与可写性。

### 1.3 API

`workflow_library(refresh=False, query="", status="", source="", offset=0, limit=200)`

```json
{
  "ok": true,
  "items": [
    {
      "path": "D:/ComfyUI/user/default/workflows/a.json",
      "title": "a.json",
      "source": "directory | history",
      "mtime": 0,
      "node_count": 40,
      "models": {
        "total": 3, "local": 2, "exact": 1, "candidate": 0, "ambiguous": 0,
        "missing": [{"name": "x.safetensors", "match": "exact", "version_id": "1"}]
      },
      "nodes": {
        "missing": [{"class_type": "X", "count": 1, "packs": [{"title": "...", "url": "..."}]}],
        "unknown": [{"class_type": "Y", "count": 1, "reason": "..."}],
        "unknown_total": 1
      },
      "status": "ready | blocked | unknown | error",
      "blockers": [{"code": "exact_models | missing_nodes | comfyui_offline | models_root_missing | models_root_unwritable", "count": 1, "label": "..."}],
      "error": ""
    }
  ],
  "total": 1,
  "summary": {
    "files": 1, "ready": 0, "blocked": 1, "unknown": 0, "error": 0,
    "truncated": false, "dirs": ["..."], "warnings": [], "errors": [],
    "scanned_at": 0, "checked_at": 0
  },
  "comfyui": {"root": "...", "url": "...", "reachable": false, "mode": "manager-map | object_info | unknown"},
  "warnings": []
}
```

规则：

- `error`：JSON 解析失败或不是工作流；不参与 ready 统计。
- `blocked`：存在 `exact`/`candidate` 模型、缺失节点、ComfyUI 离线、
  models 根缺失或不可写。与 `workflow_prepare` 的 blocker 口径一致。
- `unknown`：没有阻塞，但有无法证明的节点/路径；不能显示为 `ready`。
- `ready`：无阻塞且无未知项；数量单独统计。
- 分页仅影响 `items`，`summary` 始终按全量计算；`query` 匹配标题、路径与模型名，
  `status`/`source` 为精确过滤。
- 结果缓存 5 分钟；`refresh=True` 清空缓存并重新扫描。
- 不返回节点参数、提示词或文件正文；不读取 PNG/WebP，只读 JSON 工作流目录。

### 1.4 UI

工作流页增加「工作流库」按钮，打开独立面板（`CftOverlays` 键 `workflow_library`）：

- 顶部：文件总数、ready/blocked/unknown/error 汇总、扫描目录、刷新。
- 筛选：搜索框、状态、来源（目录/分析历史）。
- 列表行：标题、路径、模型缺失数、节点缺失数、状态徽章。
- 单行动作：
  - 「分析」→ 关闭库面板，调用现有 `analyze_workflow` 并展示结果。
  - 「准备」→ 关闭库面板，调用 `CftPrepare.open(path)`。
  - 「查看依赖」→ 关闭库面板，用该工作流模型引用打开 `CftModelDeps`。
  - 「打开所在目录」→ 走现有 `open_folder_location`（已登记路径才放行）。
- 批量动作：「把选中工作流的模型依赖合并到依赖面板」，只传 refs，不下载；
  超过 200 个引用截断并如实提示。
- 空状态、离线状态、解析错误都要有明确文案；AI 可安全关闭，关闭不触发任何动作。

### 1.5 验收

- `tests/test_workflow_library.py`：目录+历史发现、`node_types` 缓存失效、ready/blocked/unknown 口径、
  离线不判缺失、分页与过滤、只读（不改文件、不执行）。
- `tests/test_workflow_library_ui.cjs`：打开/汇总/筛选、单行准备与分析、合并依赖、
  AI 关闭、离线与空状态。
- 回归：`tests/test_model_usage.py`、`tests/test_workflow_prepare.py`、
  `tests/test_workflow_prepare_ui.cjs`、全量 Python。

---

## 2. 下载批次预检与磁盘预算

### 2.1 目标

在依赖补齐、批量更新或迁移包补齐真正入队前，先给出一份只读账本：每个文件多大、会落到哪、
是否已存在可跳过、目标盘还剩多少空间、整批是否放得下。用户确认后才调用现有下载链。

### 2.2 API

`download_preflight(items, dest_subdir="")`：

- `items` 与 `download_model_dependencies` 同形，最多 50 项：
  `{model_id, version_id, file_ids?: [int]}`；`version_id` 必填。
- 只读取版本元数据与现有配置；不调用 `_enqueue_one`，不建任务、不建目录、不登记落点令牌。
- 落点决策必须复用同一份规则：从 `_enqueue_one` 抽出无副作用的
  `_plan_download_destination(...)`，生产入队与预检共用，禁止复制第二套分流/命名规则。
- 体积只认版本文件里的 `sizeKB` / `size`；缺失就标 `size_known=false`，不猜、不用本地同名文件冒充。

```json
{
  "ok": true,
  "items": [
    {
      "model_id": "1", "version_id": "2", "file_id": "3",
      "name": "x.safetensors", "size": 123, "size_known": true,
      "dest_dir": "D:/ComfyUI/models/loras", "dest_path": "D:/ComfyUI/models/loras/x.safetensors",
      "skip": false, "skip_reason": "",
      "volume": "D:", "free": 0, "enough": true, "reason": ""
    }
  ],
  "totals": {
    "items": 1, "known_size": 123, "unknown_size": 0,
    "skip": 0, "need_bytes": 123,
    "volumes": [{"volume": "D:", "free": 0, "need": 123, "enough": true}]
  },
  "blockers": [{"code": "disk_space", "volume": "D:", "need": 123, "free": 0}],
  "warnings": [],
  "checked_at": 0
}
```

- 已存在目标文件或同版本已在队列：`skip=true`，不计入 `need_bytes`；确认时仍只提交未跳过项。
- 目标目录不存在时，向上找最近存在的祖先取所在卷；找不到可写祖先则 `reason` 说明，不创建目录。
- 停用/不可达路径、无版本、无可用文件、文件不属于版本都要逐项返回失败原因，不整批丢弃。
- 预检本身可联网读取版本元数据；网络失败按项报错，不自动重试、不静默使用缓存冒充最新。

### 2.3 UI

依赖面板的「补齐」先请求预检，确认框展示：

- 每项：文件名、体积（未知就写未知）、落点、已存在跳过标记。
- 汇总：需下载总量、跳过数、按卷的剩余空间与是否足够。
- 磁盘不足/路径不可写：阻止确认，只提供「打开设置」/「换目录」，不自动改配置。
- 确认后才调用现有 `download_model_dependencies`，提交的 items 必须与预检通过的项一一对应；
  关闭确认框 = 取消，不下载。
- 预检失败/未知体积不会阻止用户继续，但必须显示为警告；不会把未知当成 0 字节。

### 2.4 验收

- `tests/test_download_preflight.py`：不建任务/不建目录/不登记令牌、跳过已存在、未知体积、
  按卷汇总、空间不足、路径不可写、落点与 `_enqueue_one` 一致。
- `tests/test_download_preflight_ui.cjs`：预检展示、确认后精确载荷、取消不下载、磁盘不足阻止。
- 回归：`tests/test_model_deps_ui.cjs`、`tests/test_download_extras.cjs`、全量 Python。

---

## 3. 应用状态自检与备份/恢复

### 3.1 目标

把散落在软件数据目录的 JSON 状态与资源库标注做成可检查、可导出、可恢复的一体化能力。
解决两个现实问题：配置损坏时 `config.load` 静默忽略且不回退 `.bak`；换机/重装没有可见的恢复入口。

### 3.2 覆盖范围

应用状态（`config.APP_DIR`）：

| 文件 | 说明 | 默认备份 |
|---|---|---|
| `user_config.json` | 设置（密钥值脱敏） | 是 |
| `download_tasks.json` | 下载队列 | 是 |
| `download_history.json` | 下载历史 | 是 |
| `model_updates.json` | 更新检查缓存 | 是 |
| `update_whitelist.json` | 更新白名单 | 是 |
| `update_journal.json` | 更新/回滚日志 | 是 |
| `analyzed_workflows.json` | 分析历史（仅路径列表） | 是 |
| `todo_downloads.json` | 到期提醒 | 是 |
| `organize_log.json` | 整理移动日志 | 是 |
| `media_library.db` | 资源库索引/收藏/标签 | 是（SQLite 备份接口） |
| `model_hash_index.json` | 内容哈希索引 | 否（可选，体积大） |
| `media_posters/` | 资源库海报缓存 | 否（可选，体积大） |

不备份：`user_config.json.bak`、下载任务/历史 `.bak`、`data_location.json`（机器相关）、
模型文件、媒体本体、日志、缓存目录、扩展目录。

### 3.3 密钥脱敏

- `user_config.json` 脱敏 `api_key`、`webhook_secret`、`webhook_url`（可能内嵌 token）、
  `baidu_key`，以及含 `user:pass@` 的 `proxy_address`；`baidu_appid` 保留。
- 备份清单记录 `redacted_keys`，不记录任何密钥值。
- 恢复时脱敏键不覆盖本机当前值；当前值为空则保持为空，并在预览里列出。
- ZIP 清单只含文件名、大小、SHA256、时间与脱敏键，不含本机绝对路径。

### 3.4 API

- `app_state_audit()`：
  ```json
  {"ok": true, "dir": "...", "storage_warning": "",
   "files": [{"name": "user_config.json", "exists": true, "size": 0, "mtime": 0,
              "valid": true, "backup_available": true, "backup_valid": true,
              "recoverable": true, "warnings": []}],
   "sqlite": {"name": "media_library.db", "exists": true, "integrity": "ok", "items": 0, "tags": 0},
   "summary": {"ok": 1, "warnings": 0, "errors": 0}, "warnings": []}
  ```
  只读；JSON 解析失败只报告，不自动修复、不覆盖。
- `app_state_backup(dest_path="", include_hash_index=False, include_posters=False)`：
  生成 ZIP 到用户选择的位置（默认文件名 `CFT-state-YYYYMMDD-HHMM.zip`），返回
  `{ok, path, size, files, redacted_keys, warnings}`。写入使用临时文件 + 原子替换；
  已存在目标不覆盖，返回 `need_confirm` 与冲突信息。备份不进入源码目录/发行包。
- `app_state_restore(zip_path, confirm=False, keep_current_secrets=True)`：
  - 未确认 → `{ok:false, need_confirm:true, preview:{...}}`，不写任何文件。
  - 先校验 ZIP 清单、路径逃逸、大小上限、JSON 可解析、SQLite `integrity_check`；
  - 恢复前自动生成当前状态备份（目录或 ZIP），失败则不继续；
  - 写入前再次确认；`user_config.json` 的脱敏键保持本机当前值；
  - 恢复后重载 `config.load()`、重置 `Api.media_lib`，不重启下载器、不删除模型/媒体；
  - 任一步失败保留恢复前备份与原文件，如实返回。
- 备份/恢复都拒绝符号链接逃逸、绝对路径条目、超过 2GB 的清单与超过 10 万文件。

### 3.5 UI

设置页增加「数据与备份」区块：

- 「状态自检」打开只读列表：文件、大小、是否有效、`.bak` 是否可恢复；
- 「导出备份」选择目录/文件名；可勾选内容哈希索引、海报缓存；导出前显示脱敏键清单；
- 「从备份恢复」选择 ZIP → 预览文件/大小/脱敏键/冲突 → 二次确认 → 显示恢复前备份路径；
- 恢复期间禁用按钮，结束刷新设置与资源库；失败给出具体文件与原因。
- 登记到 `CftOverlays`；AI 关闭 = 取消，不执行恢复。

### 3.6 验收

- `tests/test_app_state.py`：audit 不写盘、损坏 JSON/`.bak` 报告、ZIP 脱敏、路径逃逸拒绝、
  未确认恢复拒绝、恢复前备份、SQLite 备份/恢复、配置重载、媒体库不丢标注。
- `tests/test_app_state_ui.cjs`：自检、导出、恢复预览/确认/取消、AI 关闭、错误展示。
- 回归：`tests/test_config.py`、`tests/test_data_storage.py`、`tests/test_media_library.py`、全量 Python。

---

## 4. 全局检索与命令面板

### 4.1 目标

一个入口跨模型库、资源库、工作流、下载任务/历史与标签检索，结果按类型分组并可跳转到现有页面。
只读，不新增索引文件。

### 4.2 API

`global_search(query, kinds=None, limit=20)`：

- `query` 去除首尾空白、最长 100 字符；空查询返回空结果与提示。
- `kinds` 可选 `models|media|workflows|downloads|tags`，默认全部。
- 每组最多 `limit` 条，总数最多 100；超出标记 `truncated`。
- 匹配：文件名/标题/路径/模型名/底模/版本/提示词片段/标签名；大小写不敏感；
  不把 `query` 拼进 SQL，统一走参数绑定。
- 返回：
  ```json
  {"ok": true, "query": "...", "groups": [
    {"kind": "models", "items": [{"id": "path", "title": "...", "subtitle": "...",
      "path": "...", "match": "name | path | model | tag", "action": "model"}]}
  ], "total": 0, "truncated": false, "warnings": []}
  ```
- 资源库复用 `MediaLibrary.list_items({"q": query, "limit": limit})` 的 FTS/LIKE 降级；
  模型/工作流/历史走内存过滤；不打开文件、不读正文、不联网。
- 工作流首次检索可能触发一次缓存的目录扫描；扫描结果与 `workflow_library` 共用缓存。

### 4.3 UI

- 全局 `Ctrl+K` 打开命令面板（输入框聚焦）；`Esc`/遮罩/AI 关闭退出。
- 结果分组、键盘上下选择、Enter 执行；鼠标点击同样可用。
- 动作：
  - 模型 → 模型管理页并打开详情/定位路径；
  - 媒体 → 资源库页并打开对应条目；
  - 工作流 → 工作流分析页并分析该文件；
  - 下载 → 下载管理对应的任务/历史行；
  - 标签 → 资源库按该标签过滤。
- 不做“打开文件所在目录”之外的文件操作；不提供删除/移动。

### 4.4 验收

- `tests/test_global_search.py`：参数清洗、类型过滤、结果上限、SQL 注入样式输入、
  空查询、资源库 FTS 降级、只读。
- `tests/test_global_search_ui.cjs`：Ctrl+K、分组、键盘/点击跳转、Esc/AI 关闭、空状态。
- 回归：`tests/test_media_library.py`、`tests/test_model_usage.py`、全量 Python。

---

## 5. AI 契约覆盖新能力

### 5.1 目标

上一批新增了工作流准备、内容索引等能力，但 AI 契约仍是 29 工具。本批把稳定的只读/确认式能力
纳入同一份 `ai_contract.py`，MCP、OpenAPI、CLI、Skill 文档全部从契约生成，不新增传输层。

### 5.2 新增工具

| 工具 | toolset | 类型 | 说明 |
|---|---|---|---|
| `cft_workflow_library` | core | 只读 | 扫描/筛选工作流库，返回 readiness、缺失模型/节点 |
| `cft_download_preflight` | core | 只读 | 依赖批次体积、落点、跳过与磁盘预算 |
| `cft_global_search` | core | 只读 | 跨模型/媒体/工作流/下载/标签检索 |
| `cft_app_state` | admin | 读 + 确认 | `action=audit|backup|restore`；restore 必须 `confirm=true` |

- 错误码沿用 `ai_contract.ERRORS`；恢复/备份路径必须是用户可写目录，拒绝源码目录与符号链接逃逸。
- `cft_app_state` 的响应不回显任何密钥；`backup` 默认排除密钥，`restore` 默认保留本机当前密钥。
- CLI 自动获得新工具（统一走 `/api/automation/tool/{name}`）；OpenAPI、MCP、Skill 参考文档同步，
  不新增事件、不新增端口、不新增服务。
- 契约数量从 29 变为 33；`caps.tools`、schema 与测试断言同步更新。

### 5.3 验收

- `tests/test_ai_contract.py`：33 工具、schema 必填/枚举、toolset、危险操作标记。
- `tests/test_ai_tools.py`：四个工具的成功/参数错误/确认门禁/密钥不回显。
- `tests/test_openapi_projection.py`、`tests/test_mcp_server.py`、`tests/test_ai_cli.py` 投影同步。
- Skill 文档生成脚本输出与契约一致；不出现硬编码的第二份工具清单。

---

## 6. 共同安全边界

- 不执行工作流、不加载自定义节点、不自动安装节点、不运行 pip。
- 不自动下载、不覆盖、不删除；下载/恢复/回滚均需显式确认并走现有链。
- 不读取或回传 API Key、Cookie、代理凭据、webhook secret；备份清单不含绝对路径。
- 所有新接口只监听本机回环，沿用 `/api/rpc` 与现有 Key 门禁。
- 所有结论带覆盖范围；无法证明的内容标 `unknown`，不标 `missing`/`safe`。
- 只读接口不写文件、不建目录、不改配置；缓存只放内存或现有已登记的缓存文件。

## 7. 验收顺序

1. 契约与测试夹具先行；每个功能先写 Python 行为测试，再写 UI/投影测试。
2. 1 → 2 → 3 → 4 → 5 顺序实施；每步跑目标测试，最后跑全量 Python 与相关 Playwright/扩展 VM。
3. 文档收尾：`CHANGELOG.md`、本契约状态表、必要的使用说明；便携包与发布附件不在本批重打。
4. 不自动提交、不推送；提交与发布等用户明确指令。

## 8. English summary

This batch turns one-off workflow preparation into a browsable workflow library, adds a read-only
download preflight with per-volume disk budgeting, introduces app-state audit plus secret-redacted
backup/restore, adds a cross-asset global search command palette, and exposes the stable new
capabilities through four additional AI contract tools. Everything remains local-only and
confirmation-gated; no workflow/node execution, automatic installation, download, overwrite, or
deletion is introduced.
