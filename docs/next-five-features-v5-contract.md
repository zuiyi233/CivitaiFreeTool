# 下一批五项功能契约（v5）

> 状态：**已实现（2026-10-27）**，按用户确认顺序推进：
> **存储报告 → 媒体缓存回收 → 模型归档 → 环境锁文件 → 备份健康检查**。
> 本批继续只做本地资产、存储与数据安全；不新增传输层；AI 工具数保持 **33**、事件保持 **21**，
> 仅给现有工具增加只读操作/字段（`cft_app_state` 新增只读 `storage-report` 与 `health`）。
> 所有移动、回收、恢复仍须用户显式确认。

## 0. 共同边界

- 只读报告不写盘、不建目录、不改配置、不触发下载。
- 文件回收只走回收站（可还原）；绝不直接删除。符号链接/junction、越界路径、在途文件一律拒绝。
- 移动（归档/恢复）只移动应用状态引用到的模型权重与已知侧车；不重命名内容、不覆盖冲突文件。
- 不联网、不执行工作流、不加载自定义节点、不运行 pip、不调用 git、不读取模型/媒体内容做推断
  （哈希只复用既有索引，不现场重算大文件）。
- 结论必须带覆盖范围；目录不可读、索引未建立、扫描截断时标 `unknown`，不当作安全或可回收。
- 所有新面板可被 AI 安全关闭；关闭确认=取消，绝不代确认。

## 1. 存储占用报告

### 1.1 目标

用一个只读视图回答「空间去哪了」：模型、媒体、缓存、应用状态与备份各占多少，最大文件有哪些，
哪些模型长期未被引用（仅给出可信度标记），可回收空间大致多少。报告不负责删除或移动。

### 1.2 数据源与规则

- 模型：`Api.model_rows` 的 `path/size/type` 聚合；模型库未扫描时明确标注，不自行全盘 walk。
- 媒体：`media_library` 新增只读 `storage_summary()`（按类型 `COUNT/SUM(size)` + 缺失行统计），
  不修改数据库。
- 缓存：`APP_DIR/gallery_cache`、`APP_DIR/media_posters`、`posix_compat.thumb_cache_dir()`；
  有界 walk（默认最多 200000 个文件/条目，跳过 reparse，异常只记 warning）。
- 应用状态：`STATE_FILES`、`media_library.db`、`model_hash_index.json`、`node_packs_baseline.json`。
- 备份：`APP_DIR/CFT-state-backup-*.zip` 与当前恢复点目录（`app_state.recovery_points`）。
- 最大文件：模型行前 15 + 媒体库按 `size DESC` 前 15；不做全盘扫描。
- 未使用模型：复用 `_model_usage_data(refresh=False)`；只报告 `unused` 数量/体积与
  `usage_reliable`，不可靠时明确写「不完整」，不据此自动归档。

### 1.3 接口与 UI

- `Api.storage_report(include_usage=True)` → JSON：
  `{ok, generated_at, totals, sections:{models,media,caches,state,backups}, largest, unused, warnings}`。
- 纯函数 `storage_report.walk_usage(root, max_files, max_bytes)` 与 `top_items(rows, limit)` 便于离线测试。
- 数据与备份页新增「存储占用」区块：按需生成、分组展示、可复制 JSON；不自动生成、不自动清理。

### 1.4 验收

- `tests/test_storage_report.py`：有界 walk、跳过链接、截断标记、缺失目录、媒体聚合、只读零写盘。
- `tests/test_storage_report_ui.cjs`：按钮、分组、最大文件、未使用提示、取消/关闭零调用。

## 2. 媒体缓存与失效条目回收

### 2.1 目标

回收媒体库的附属缓存与无主目录，不碰媒体原文件：
- `APP_DIR/media_posters` 中没有对应媒体行的孤儿海报；
- 媒体根下 `<名>.images/` 目录存在，但同目录没有任何同名媒体文件；
- 缺失行（`missing_since` 非空）对应的海报暂保留并单列：此时数据库行仍引用它，不是严格孤儿；
  等既有 30 天策略清理该行后，海报会在下一次计划中自然成为孤儿。

### 2.2 规则

- 只读计划：遍历 `media_posters` 顶层文件，按 `media_library.poster_path` 的键规则比对数据库内全部
  路径（含缺失行）；不读海报内容。
- `.images` 目录只扫描配置的媒体根，跳过 reparse，最多 20000 个目录项；同名媒体按图片/视频扩展名判断。
- 计划项只包含：绝对路径、类型、大小、原因；不包含 DB 行删除（缺失行由既有 30 天策略处理）。
- 执行：`media_cache_recycle(paths, confirm=False)`；仅接受计划中列出的路径、位于允许目录内、
  非 reparse；整批校验，任一非法整批拒绝；移入回收站（25 秒超时即保留并报告）。
- 不清理共享缩略图缓存（无法可靠归属），不清理 `gallery_cache`（由既有 LRU 管理）。

### 2.3 接口与 UI

- `Api.media_cache_plan()` 只读；`Api.media_cache_recycle(paths, confirm=False)`。
- 数据与备份页新增「媒体缓存」区块：按需生成计划、分组展示，确认后回收，取消零操作。

### 2.4 验收

- `tests/test_media_cache.py`：孤儿海报、无主 `.images`、缺失行海报、越界/链接拒绝、默认不选。
- UI：`tests/test_app_backup_ui.cjs` 覆盖计划展示、取消零调用、确认后路径列表正确、AI 关闭。

## 3. 模型归档与恢复

### 3.1 目标

把长期未使用的大模型移到独立的归档根，保留可核对清单与原路径，可随时恢复；归档不是删除。

### 3.2 规则

- 配置：`archive_dir`（默认空=未启用）。目录必须存在、可写、非源码目录、非 reparse，
  且**不得位于任何模型根之内**（避免被扫描/误清理）。
- 归档清单：`APP_DIR/model_archive.json`，原子写；条目含 `path`（原路径）、`archived_path`、
  `size`、`sha256`（仅复用新鲜哈希索引，缺失时为空并标 `unknown`）、`archived_at`、侧车列表。
- 计划：`model_archive_plan(paths=None)` 只读；默认取使用画像中的 `unused`（仅当
  `usage_reliable`），也可由用户勾选；逐项给出目标路径、体积、侧车、冲突与拒绝原因。
- 执行：`model_archive_apply(paths, confirm=False)`；只接受模型根内、非 reparse、非在途下载、
  类型为权重、目标不存在冲突的路径；主文件 + 已知侧车一起移动，失败回滚；成功后写清单并失效缓存。
- 恢复：`model_archive_restore(paths, confirm=False)`；只接受清单条目、归档文件仍存在、
  原路径为空位；移回后再删清单条目；冲突/缺失/链接一律拒绝。
- 不调用 `move_file_to`（它会改任务路径与使用记录）；归档/恢复不改变文件内容与文件名。

### 3.3 接口与 UI

- `Api.model_archive_state()` 只读、`model_archive_settings(dir)`、`model_archive_plan(paths=None)` 只读、
  `model_archive_apply(paths, confirm=False)`、`model_archive_restore(paths, confirm=False)`。
- 清单 `model_archive.json` 纳入 `STATE_FILES`，随既有脱敏备份/恢复一起保存；原子写。
- 模型管理工具栏/多选操作新增「归档未使用模型…」；归档计划弹窗支持勾选（默认不选）与冲突提示。
- 数据与备份页新增「模型归档」区块：设置归档根、列出已归档模型（原路径/大小/时间/哈希状态）、
  逐个或批量恢复；恢复前确认。
- 所有操作可被 AI 安全关闭；不新增 AI 工具。

### 3.4 验收

- `tests/test_model_archive.py`：计划默认不选、在途/越界/链接/冲突拒绝、主文件+侧车移动回滚、
  清单原子写、恢复冲突、恢复后清单清理、不删除文件。
- UI：归档确认/取消、归档列表、恢复确认、AI 关闭。

## 4. 工作流环境锁文件

### 4.1 目标

为一个工作流导出一份「可复现环境锁」：所需模型名、节点 class、已装节点包 repo/commit/版本/
依赖状态；在另一台机器导入时只显示差异，不自动安装或下载。

### 4.2 规则

- 导出只读：`workflow_environment_lock(workflow_path)`；工作流来自现有工作流库扫描/分析入口。
- 内容不含本机绝对路径、用户名、API Key、Cookie、代理凭据；工作流只记文件名，模型只记名称/
  类型/匹配状态，节点包记 repo URL 与 commit（仓库地址不是本机路径）。
- 版本 `format="cft-env-lock"`, `version=1`；节点 class 与模型列表设上限并标 `truncated`。
- 导入预览：`workflow_environment_diff(lock_json)`；上限 1MB；只比较：
  节点包新增/缺失/commit/版本/禁用/requirements 状态变化；模型本地已有/缺失/同名多份；
  class 在当前 ComfyUI `/object_info` 或 Manager 映射中的状态。离线时标 `unknown`，不猜。
- 只返回差异与建议，不安装、不下载、不调用 git、不执行工作流。

### 4.3 接口与 UI

- 工作流库条目新增「环境锁」动作：导出（复制 JSON / 保存到所选目录）与导入（粘贴 JSON 预览差异）。
- 差异按包/模型/节点分组；无差异时明确说明；所有写入仅限用户选择的导出文件。

### 4.4 验收

- `tests/test_workflow_env_lock.py`：导出无绝对路径/密钥、字段上限、格式/版本校验、差异计数、
  离线 unknown、超限拒绝、只读零写盘。
- UI：导出复制、导入预览、空差异、AI 关闭。

## 5. 备份与恢复点健康检查

### 5.1 目标

在恢复之前先证明备份可用：校验 `.bak` 与恢复点 ZIP 的 manifest、条目存在性与清单哈希，
标出损坏/截断/可恢复；只读，不自动恢复。

### 5.2 规则

- 复用 `app_state._inspect_zip`（manifest/路径/大小/符号链接校验）与 `audit()` 的 `.bak` 结果。
- 深度校验可选：逐个读取清单中的 JSON/DB 条目，重算 SHA256 与 manifest 对比；默认只做结构校验，
  「深度校验」需用户点击；单文件/总读取上限（默认 128MB）超出即标 `skipped_too_large`。
- 恢复点按 `CFT-recovery-*.zip` 严格匹配；非匹配文件不碰。
- 报告字段：`{name, path, size, mtime, structure, deep, warnings, restorable}`；
  `restorable` 只在结构与（深度时）哈希都通过时为 true；无法判断时 `unknown`，不写安全。
- 不修改 ZIP、不移动文件、不写入状态目录。

### 5.3 接口与 UI

- `Api.backup_health(deep=False)`（契约别名 `app_state_health`）只读；`cft_app_state` 新增只读
  `storage-report` 与 `health` 两个 action（工具数仍 33）。
- 数据与备份页新增「备份健康」区块：可恢复/不可恢复/unknown 汇总、逐项结构/深度徽章、
  `.bak` 可恢复列表与「检查备份结构」「深度校验哈希」按钮。
- 所有操作可被 AI 安全关闭。

### 5.4 验收

- `tests/test_backup_health.py`：结构损坏、清单缺文件、哈希不符、深度校验通过/超限、只读零写。
- UI：徽章、深度校验确认、损坏提示、AI 关闭。

## 6. 验收顺序

1. 先写本契约与测试夹具；每项先 Python 行为测试，再 UI/投影测试。
2. 按 1 → 2 → 3 → 4 → 5 实施；每步跑目标测试，最后跑全量 Python、相关 Playwright 与真扩展。
3. 文档收尾：`CHANGELOG.md`、本契约状态；AI 工具数保持 33、事件保持 21。
4. 不自动提交、不推送；便携包与发布附件等用户明确指令。

## 7. 实施结果（2026-10-27）

- 新增模块：`storage_report.py`、`media_cache.py`、`model_archive.py`、`workflow_env_lock.py`、
  `backup_health.py`；新增前端 `web/model-archive.js`、`web/workflow-env-lock.js`。
- Python 行为测试：存储 9、媒体缓存 7、模型归档 18、环境锁 13、备份健康 11，共 58 个用例；
  另补 AI 契约/执行层 2 个用例。
- 浏览器检查：数据与备份 19（含存储/缓存/归档/健康）、模型归档计划 7、环境锁 9、
  工作流库 8、应用状态 6；UI 偏好 356 通过；真扩展本批未重跑（扩展代码未改）。
- 全量 Python：1658 通过 / 7 跳过 / 409 子测试（114 秒）。
- 边界复核：媒体缓存只回收计划内路径并整批校验；归档移动失败回滚且清单写入失败即回滚；
  环境锁导出前清洗路径形态字段并在导入侧限幅；健康检查的 `unknown` 不显示为可恢复；
  所有新面板都能被 `CftOverlays.dismiss` 安全关闭，关闭确认等同取消。

## 8. English summary

v5 adds a read-only storage report; confirmed recycling of orphan media posters and `.images` dirs;
a model archive/restore flow with a path-and-hash manifest; a workflow environment lockfile that
exports model names, node classes and node-pack commits without local absolute paths and only
previews differences on import; and a read-only health check for `.bak` files and recovery-point
ZIPs. Everything stays local, read-only until an explicit confirmation, and reuses the existing
recycle-bin and backup/restore chains. The AI contract remains at 33 tools / 21 events.
