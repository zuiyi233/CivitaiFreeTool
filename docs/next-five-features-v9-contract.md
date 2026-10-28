# 下载与落点基础修复契约（v9）

> 状态：**已实现（2026-10-28）**。全量 Python **1831 passed / 7 skipped / 452 subtests**（177.72s）；
> 浏览器回归 `test_ui_preferences.cjs` 356、`test_download_extras.cjs` 27、`test_download_safety.cjs` 9、
> `test_download_binding.cjs` 9、`test_download_failure_ui.cjs` 7 全通过。本批未提交、未推送、未重打便携包。
> 本批不新增外围面板，只修「下载工具最基础的两件事」：文件最终落在哪、下完能不能安全用。
> 不改两层级模型窝形状，不改 `model_naming` 的命名规则，不新增 AI 工具/事件/传输层。

## 0. 共同边界

- 不新增删除、自动下载、自动执行工作流或自动移动文件的通路。
- 任何「发现已存在」都以**跳过并给出路径**为默认；需要重新下载时由用户先删除/改名，绝不静默覆盖。
- 旧 `.part` 缺少身份信息时，不盲续传；保留为 `.stale-*` 或走一次干净重启，绝不把未知内容拼进新文件。
- 预检只读：不建目录、不建任务、不联网；分流所需的类型目录存在性仍由现有 `_route_dest_dir` 负责。
- 所有新面板/确认框遵守既有 AI 可关闭约定：关闭=取消，零写入。
- 输出与日志不新增本机绝对路径、URL 查询串、API Key、Cookie；已有展示路径的 UI 不变。
- AI 契约保持 **33 工具 / 21 事件**；只允许在既有只读返回里增加字段。
- 本批只在本地工作区修改与测试；不提交、不推送、不重打便携包。

## 1. 落点统一与用户选择优先

### 1.1 现状与问题

- 当前优先级是「单任务显式 > 分流 > 全局目标」，所以设置页/下载页选的「下载目标文件夹」会被自动分流静默压过（`downloader._resolve_dest`）。
- 分流默认关（`route_by_type=False`），初始化引导只写 `download_dir`/`models_dirs`，不写 `comfyui_models_root`；新装用户下载后文件可能落在 ComfyUI 扫不到的目录。
- `_models_roots()` 只有在分流开启时才并入 `comfyui_models_root`，导致关闭分流时文件夹选择器拒绝 ComfyUI 类型目录。
- 目标目录失效时 `_resolve_dest` 静默回落到默认目录，用户不知道文件换了地方。

### 1.2 新口径

1. 统一优先级：
   **单任务显式（更新/归档/保存到列） > 有效全局下载目标 > 类型分流 > 默认下载目录**。
2. 设置了有效 `download_target_dir` 时，**不再计算/创建模型窝**，`route_reason` 明确写
   「已设置下载目标文件夹，按目标落盘（未分流）」。用户清空目标后分流恢复。
3. 文件夹选择器与 `_target_allowed` 始终接受有效的 `comfyui_models_root`，不再以
   `route_by_type` 为门限；分流开启时该根并入模型管理扫描（嵌套根去重），分流关闭时
   手放进该根的文件仍按「模型列表看不到」给出可见性警告。
4. 全局目标失效（被删/不可达）：
   - 入队前直接返回失败原因，不建任务；
   - 已在队列里的任务在开始时报「保存目录不可用」，状态置失败，**不回落到别的目录**。
5. 初始化引导在模型目录步骤检测 ComfyUI 根（含 `loras/checkpoints/vae/controlnet/...`
   至少 2 个标记目录时），完成后用应用内确认框询问「下载后按类型自动放进对应目录？」；
   用户确认才写 `comfyui_models_root` 并开 `route_by_type`，取消则保持原样。
6. 设置页/工作台的「下载目标文件夹」说明补一句：显式目标优先于自动分流。

### 1.3 验收

- 关分流 + 设目标：粘贴链接/扩展/图片页都落在目标目录，`route_reason` 说明未分流。
- 开分流 + 不设目标：仍按现有两层模型窝落点，旧断言保持。
- 开分流 + 设目标：目标胜出，且不创建新的模型窝目录。
- 目标被删除后再入队：失败并说明「下载目标文件夹不可用」，不建任务。
- 关闭分流时也能在文件夹选择器里选择 ComfyUI 根下的类型目录。
- 引导确认框取消时零配置写入；确认时只写两个键。

## 2. 全入口查重与不覆盖落盘

### 2.1 现状与问题

- `_enqueue_one` 只在 `skip_if_exists=True` 时查重，粘贴链接/扩展提交/图片页默认不查；
- `parse_urls` 完全没有查重；
- `_promote_part` 用 `os.replace`，目标已有文件会被直接替换；
- 哈希校验失败分支也会把 `.part` 改名成最终文件，坏文件顶替旧文件。

### 2.2 新口径

1. 所有入队入口（粘贴链接、扩展 `dl_submit_url(_from_bridge)`、图片页、更新/依赖、AI 已有路径）
   共用同一个查重函数，按以下顺序命中即跳过：
   1. 计划落点已有同名文件；
   2. 队列里已有同版本/同文件（等待、下载、暂停、重试）；
   3. 下载历史里有同版本/同 SHA 且文件仍存在；
   4. 模型库/内容哈希索引里有同版本或同 SHA 且文件仍存在。
2. 命中返回 `skipped=True`，`msg` 带上已有路径；不创建任务、不产生 `.part`。
3. 计划落点已有同名但版本未知：默认跳过并说明「同名文件已存在，未校验版本；要重新下载请先删除或改名」。
   只有调用方显式声明 `force`（本轮不新增 UI 开关）才允许继续。
4. 最终改名改为 **no-clobber**：
   - 目标不存在：原子改名；
   - 目标存在且内容相同（大小一致，期望 SHA 可验证则哈希；无 SHA 用文件逐块比较）：删除 `.part`，任务完成；
   - 目标存在且内容不同：保留 `.part`，任务失败并说明「目标已有同名文件，未覆盖；完整内容在 …part」。
5. SHA256 校验失败：保留 `.part`，任务失败；**绝不改名为最终文件**，绝不覆盖已有文件。
   若本次是续传且失败，按 §3 自动重启一次；重启后仍失败则保留 `.part` 并报错。
6. 历史/任务记录增加 `skipped_existing` / `duplicate_of` 字段（只读展示），便于用户知道为什么没下。

### 2.3 验收

- 已存在目标文件：粘贴链接/扩展/图片页都返回 skipped，不建任务，不写 `.part`。
- 队列里重复提交同版本同文件：第二次 skipped。
- 历史/模型库里已有且文件仍在：再次提交 skipped。
- 目标已有不同内容：下载完成后 `.part` 仍在、最终文件字节不变、任务为失败且原因明确。
- 哈希失败：最终文件不被创建/替换，`.part` 保留。
- 目标已有相同内容：`.part` 被清理，任务完成，不新增第二份。

## 3. `.part` 续传身份校验

### 3.1 现状与问题

- `_download_once` 只按 `.part` 字节数续传，不校验远端文件身份；
- `.part` 偏大时 `start_byte >= total` 会直接改名完成；
- 服务器换文件/跨版本残留/URL 复用时会拼出错误内容；
- 416 被当作普通 HTTP 错误，永不恢复。

### 3.2 新口径

1. 每个 `.part` 旁边写 `<文件名>.part.meta`（JSON，小文件）：
   `{v, url_sha, expected_sha256, total, etag, last_modified, updated_at}`。
   `url_sha` 只存下载 URL 的 SHA256 前 32 位，不落完整签名 URL。
2. 续传前校验：
   - meta 的 `url_sha` 或 `expected_sha256` 与本次任务不一致 → 不续传；
   - `.part` 大于已知 `total` → 不续传；
   - meta 缺失且任务有期望 SHA → 允许一次续传，但最终哈希失败时自动从 0 重来一次；
   - meta 缺失且无期望 SHA → 不续传，旧 `.part` 保留为 `.stale-<时间戳>`，从 0 开始。
3. 响应头有 `ETag`/`Last-Modified` 时写入 meta；续传收到 206 后发现与 meta 不一致 → 视为远端文件已变，
   自动清断点并从 0 重下一次（同一次下载内只自动重启一次）。
4. `416 Range Not Satisfiable` → 自动清断点并从 0 重下一次；仍失败则报明确错误。
5. `start_byte == total` 才允许直接收尾；`>` 一律重启。直接收尾有期望 SHA 时必须先校验；
   校验失败且本次是续传 → 自动重启一次，而不是把旧 `.part` 当成品。
6. 只有在 `total` 已知且 `.part` 与本次下载的 meta 一致、或没有期望 SHA 但 meta 是本次写入的情况下，
   才允许「无 SHA 直接完成」；否则标 `unverified` 并保留 `.part` 让用户决定。
7. 任务成功、用户移除并清理 `.part`、历史删除清理 `.part` 时，同时删除 `.part.meta`。
   自动重启留下的 `.stale-*` 不自动删除，留给后续清理入口。

### 3.3 验收

- 本地 HTTP 测试服务模拟：同 URL 换内容/换大小/换 ETag → 第二次下载不从旧 `.part` 拼接，最终内容正确。
- `.part` 大于远端总大小 → 自动重启，最终完成或明确失败，不产生「假完成」。
- 服务器忽略 Range 返回 200 → 从 0 覆盖写 `.part`，不追加。
- 416 → 自动重启一次；服务端恢复后完成。
- 续传后哈希失败 → 自动重启一次；仍失败则 `.part` 保留、最终文件不变。
- `.part.meta` 在成功/清理后不存在；`url_sha` 不含完整 URL。

## 4. 每次下载前预检

### 4.1 现状与问题

- 预检只在依赖面板/AI 批次里；普通粘贴链接、扩展提交、图片页没有空间/可写/路径检查。
- 路径长度守卫只看权重文件，没算 `.civitai.info`、`.preview.png`、`.images\image_01.jpg` 这些更长的侧车路径。
- 目标不在模型根/ComfyUI 根时没有提示。

### 4.2 新口径

1. 所有入队入口在创建任务前调用同一预检：
   - 计划落点绝对路径；
   - 最近存在祖先是否可写；
   - 已知文件大小时检查剩余空间（预留 10% 或至少 64MB，取较大值）；
   - 最长路径按 UTF-16 单元计算，包含权重与已知侧车后缀/示例图文件名，超过 259 拦截；
   - 分流落点必须已有对应 `<类型key>` 目录（沿用现有判定）；
   - 落点不在任何模型根/ComfyUI 根时只警告，不阻断（用户可能有意放别处）。
2. 阻断项返回 `ok=False` + 可执行原因（换短目录/清理空间/先把目录加入模型目录），不入队；
   未知空间/未知大小时给警告，不阻断。
3. 多文件版本在父级按本次选中的文件总大小做一次空间预算；单文件仍逐项检查。
4. 队列/解析结果返回 `dest_dir`、`route_reason`、`warnings`；下载开始后仍是同一落点。
5. `_preflight_dest`（依赖/AI 预检）复用同一套路径长度与可见性判断，避免两套口径。

### 4.3 验收

- 磁盘剩余不足：普通链接/扩展/图片页都在入队前失败，任务队列不新增。
- 路径超 259（含侧车）：入队前失败，不产生半截下载。
- 目标不可写：入队前失败。
- 落点不在模型根：任务可入队，但返回可见性警告。
- 多文件版本：总大小超过剩余空间时父级直接失败，不逐个下到一半才失败。
- 现有依赖预检的空间/落点断言保持通过。

## 5. 下载完成自动入库与可见性

### 5.1 现状与问题

- 下载完成/移动完成后不刷新模型列表；`mmScanIfNeeded` 只在列表为空时扫，用户必须手动点「扫描」。
- 文件落在模型管理目录之外时仍显示成功，用户到模型页/ComfyUI 找不到。

### 5.2 新口径

1. 下载收尾（含元数据/封面）完成或 `move_file_to`/`set_task_target` 完成后，置「模型列表脏位」。
2. 进入模型页时若脏位为真，自动触发一次现有 `scan_models()`（不新增扫描算法），扫描开始即清脏位；
   扫描失败保留脏位，下次重试。
3. 收尾后检查落点可见性：
   - 在任一模型根内 → 不提示；
   - 在 `comfyui_models_root` 内但不在模型根 → 警告「ComfyUI 可能可见，但模型管理看不到」；
   - 都不在 → 警告「文件不在模型管理/ComfyUI 目录内，下载完成但列表和 ComfyUI 可能看不到」。
   警告写入任务 `visibility_warning` 字段，下载行显示提示；不自动移动、不自动加根。
4. `get_scan_state` 增加只读 `dirty` 字段；`get_tasks` 增加 `visibility_warning` 字段。
5. 自动扫描与手动扫描共用同一互斥与状态；资源库扫描进行中时只置脏位，不并发全量 walk。

### 5.3 验收

- 下载完成 → 切到模型页自动扫描一次，新模型出现，无需手点。
- 扫描失败 → 脏位保留，下次进入重试。
- 文件在模型根内 → 无可见性警告。
- 文件在 ComfyUI 根但不在模型根 → 有「模型管理看不到」警告。
- 文件在两者之外 → 有明确警告；不自动移动。
- 自动扫描与资源库扫描互斥，不产生并发 walk。

## 6. 测试与回归

- Python：新增/更新 `tests/test_download_routing.py`、`test_download_preflight.py`、
  `test_download_remove.py`、`test_download_queue_state.py`、`test_download_resume.py`
  （URL 指纹/416/ETag/哈希不符/自动重启）与 `test_download_visibility.py`（脏位/自动扫描/可见性）。
- 浏览器假桥：更新 `test_ui_preferences.cjs` 中落点开关断言；新增/更新
  `test_download_extras.cjs`、`test_download_safety.cjs`，覆盖目标优先、预检失败提示、
  自动扫描脏位、可见性警告。
- 全量：`python -m pytest tests -q`；扩展 .cjs 回归照旧带
  `PLAYWRIGHT_PATH/PLAYWRIGHT_BROWSERS_PATH`。
- AI 契约：`python skills/civitai-free-tool/scripts/gen_skill_refs.py --check`，保持 33/21。
- 文档：CHANGELOG 增加 v9 段；本契约状态改为「已实现」并记录真实数字。

## 7. 非目标

- 不改两层模型窝形状、不改 `model_naming` 命名规则、不重排用户已有库。
- 不自动删除 `.part`/`.stale-*`，只在用户明确移除/删除历史时清理归属明确的 `.part` 与 meta。
- 不新增「强制覆盖」UI；需要重下时用户先删除/改名。
- 不把自动分流默认强开给存量用户；只在新手引导里询问。
- 不新增 AI 工具/事件；只扩只读字段。

## 8. English summary

This batch fixes the download core rather than adding peripheral panels. The destination precedence
becomes task-explicit > user-selected global target > type routing > default; explicit targets are
never silently ignored. Every entry point shares one duplicate check (target file, queue, history,
model hash index) and a no-clobber promotion: existing files are never replaced, and hash-mismatch
partials are never renamed into place.`.part` files carry identity metadata (URL fingerprint,
expected SHA, total, ETag/Last-Modified); stale, oversized, or 416 resumes restart cleanly instead
of appending. All enqueues preflight free space, writability, and the longest path including
sidecars. Completed downloads mark the model list dirty so the model page scans automatically and
surface a visibility warning when the file is outside the model/ComfyUI roots. AI contract stays
at 33 tools / 21 events; no commit or package is produced by this batch.
