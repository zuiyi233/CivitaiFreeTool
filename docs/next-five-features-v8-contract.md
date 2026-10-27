# 下一批五项功能契约（v8）

> 状态：**已实现（2026-10-27）**。推荐顺序：
> **ComfyUI 队列与设备状态 → 媒体库以图找相似 → 下载失败诊断 → 工作流静态体检 → 手动合集**。
> 继续只做本地资产、工作流、下载与数据安全；不新增传输层；AI 工具数保持 **33**、事件保持 **21**。
> 本批只有「手动合集」写资源库索引，且必须显式确认；其余四项全部只读。

## 0. 共同边界

- 只读报告不写盘、不建目录、不改配置、不触发下载、不执行工作流；除本机 ComfyUI 的
  只读 GET 外不联网。
- 「手动合集」只写资源库 SQLite 的合集表与关联表；不移动、不删除任何媒体或模型文件。
- 文件回收仍只走系统回收站，本批不新增删除通路。
- 结论必须带覆盖范围；地址不可达、响应缺失、查询截断、解析失败时标 `unknown`，
  绝不当成安全/正常。
- 输出、日志与面板不展示 URL 查询串、API Key、Cookie、用户名或本机绝对路径。
- 所有新面板可被 AI 安全关闭；关闭/取消零调用；不使用原生 confirm/alert。

## 1. ComfyUI 队列与设备状态（只读）

### 1.1 目标

生成历史回答「刚跑完什么」，本功能回答「现在在跑什么、为什么没动」。只读 ComfyUI 的
`/queue` 与 `/system_stats`，展示运行中/排队中的任务、模型、节点数与设备显存/内存，
**不提供取消、清队列、重跑或提交**。

### 1.2 规则

- 地址取 `comfyui_url`（默认 `http://127.0.0.1:8188`），校验与 `comfy_history` 同一口径：
  仅 http/https、拒绝凭据、拒绝非法端口。
- `GET /queue`（3 秒超时、4MB 上限）与 `GET /system_stats`（3 秒超时、1MB 上限），
  各自独立容错：一个失败不影响另一个；两个都失败才 `reachable=false`。
- 队列解析：`queue_running` / `queue_pending` 为数组，元素形如
  `[number, prompt_id, prompt, extra_data, outputs_to_execute]`；只接受长度 ≥3 的条目。
  - 提取 prompt_id、队列序号、节点数、输出节点数；模型名复用
    `ckpt_name/lora_name/vae_name/unet_name/...` 已知字段，去重上限 10。
  - 单个条目畸形只计 `invalid`，不中断；每段最多 50 条，超出标 `truncated`。
- 设备解析只保留白名单字段：`system.comfyui_version`、`system.python_version`、
  `system.ram_total/ram_free`；`devices[]` 的 `name/type/index/vram_total/vram_free`，
  最多 8 个设备；缺失或非法数字一律 `null`，不当成 0。
- 超时/连接失败/JSON 错误返回分节错误与原因，不重试、不轮询、不写盘。

### 1.3 接口与 UI

- 新增 `comfy_status.py`：`parse_queue(payload)`、`parse_stats(payload)`、
  `fetch(url, timeout)` 纯函数/只读请求。
- `Api.comfy_status()` 只读：返回 `{reachable, queue, stats, errors, warnings}`。
- 资源库工具行「生成历史」旁新增「运行状态…」浮层：
  - 顶部连接状态、运行中/排队中数量、ComfyUI/Python 版本；
  - 每个设备一条显存占用条（总量/空闲/已用），内存同理；
  - 运行中/排队卡片：短 id、节点数、模型 chip；
  - 明确写「本面板不提供取消/清队列，请到 ComfyUI 界面操作」；
  - 只有「刷新」一个动作；AI 可安全关闭。
- 不新增写 RPC。

### 1.4 验收

- 后端：正常/空队列/畸形条目/超长/缺字段/单节失败/双节失败/地址非法/超时；
  模型与节点统计、上限、只读零写盘。
- UI：加载/空态/不可达态、显存条、刷新只读、AI 关闭。

## 2. 媒体库以图找相似（只读）

### 2.1 目标

从一张已入库图片出发，用与 v7 相同的 dHash 指纹找出库里最接近的图片，
用于定位同图的不同尺寸/重编码/轻微调整产物。不是语义相似搜索，界面必须如实说明。

### 2.2 规则

- 只支持 `kind='image'` 且在场、且位于当前资源根内的目标条目；视频/缺失/越界直接拒绝。
- 目标指纹优先复用 `media_dup_index.json` 缓存；缺失时只计算这一张。
- 候选为当前根内在场图片；只比较缓存中新鲜（size+mtime_ns+算法）指纹；
  未缓存文件按修改时间倒序补算，单次最多 500 张 / 8 秒，未覆盖数量如实回报。
- 汉明距离升序排序，排除自身；返回前 N（默认 20，上限 50）；距离 ≤8 标「很接近」，
  9–16 标「接近」，>16 只作为参考且不进入默认结果。
- 缓存更新沿用 `media_duplicates.save_cache`（原子替换、只留在册条目）；
  媒体、海报、缩略图、资源库数据库零写入。
- 不提供批量删除/自动清理；本面板纯只读。

### 2.3 接口与 UI

- `media_duplicates.similar(rows, cache, target, limit=20, budget=...)` 纯函数；
  `Api.lib_similar(item_id, limit=20, refresh=False)` 只读（缓存除外）。
- 资源库详情新增「找相似…」按钮（仅图片可用）：
  - 浮层顶部显示目标图与其指纹状态；
  - 匹配网格：缩略图、文件名、尺寸/体积、汉明距离与档位；
  - 点击匹配项打开既有详情；提供「重新检测」；
  - 顶部提示「按感知哈希比较，找的是缩放/重编码/轻微调整，不是语义相似」；
  - AI 可安全关闭。
- 不新增写 RPC。

### 2.4 验收

- 后端：目标校验、排序/排除自身、阈值分档、缓存复用/失效、补算预算、上限、
  只写缓存，不写库。
- UI：加载/空态/不可用提示、点击打开详情、刷新、AI 关闭。

## 3. 下载失败诊断（只读）

### 3.1 目标

把下载历史里的失败任务按原因归类，给出「为什么会失败、建议怎么处理」，
不再让用户对着 `HTTP 403` 或一长串异常自行判断。只读，不自动重试、不改任务。

### 3.2 规则

- 输入为下载历史行（`status='error'`）；`canceled/paused` 不算失败。
- 分类（优先级从高到低）：
  - `sha_mismatch`：SHA256 校验失败 / `verification_status=mismatch`；
  - `restricted`：Early Access / 暂不可下载 / 需要购买；
  - `disk`：磁盘空间不足 / No space left；
  - `rename_failed`：文件已下完但改名失败（占用/只读）；
  - `http_401` / `http_403` / `http_404` / `http_429` / `http_5xx` / `http_other`；
  - `network`：断流、连接重置、超时、SSL、DNS；
  - `unknown`：无法归类。
- 每类给出中文原因与建议；`retryable` 只允许 `true/false/unknown`：
  - 429/5xx/network 为 `true`（稍后重试）；
  - 401/403/404/restricted 为 `false`（先检查 Key/权限/链接）；
  - sha_mismatch/rename_failed/disk 为 `false`（先人工核对/清理空间）；
  - unknown 为 `unknown`。
- 错误文本先脱敏再截断（300 字符）：移除 URL 的查询串与片段、把 Windows/UNC/POSIX
  绝对路径替换为 `<本地路径>`；不返回 `dest_dir/file_path`、URL 或任何凭据。
- 上限：最多分析 500 条失败记录，返回最近 100 条；汇总给出各分类计数与 `truncated`。

### 3.3 接口与 UI

- 新增 `download_diagnosis.py`：`classify(error, verification_status)`、
  `sanitize_error(text)`、`analyze(rows, limit=100)` 纯函数。
- `Api.dl_failure_report(limit=100)` 只读，数据来自既有下载历史，不触发网络。
- 下载历史区块新增「失败诊断…」按钮：
  - 汇总分类 chips（数量为 0 的不显示）；
  - 失败卡片：文件名、模型 id/版本（若有）、时间、类别徽章、脱敏错误摘要、
    建议与「可否重试」；
  - 明确写「本面板不会自动重试，也不会修改下载任务」；
  - AI 可安全关闭。
- 不新增写 RPC。

### 3.4 验收

- 后端：各类错误分类、优先级、脱敏（URL 查询串/绝对路径）、截断、上限、
  非失败行忽略、未知归档。
- UI：有/无失败、分类汇总、建议渲染、AI 关闭。

## 4. 工作流静态体检（只读）

### 4.1 目标

在运行前发现工作流文件自身的结构问题：重复节点 id、悬空连线、非法引用、绝对路径、
空提示词、孤立节点。只读，不自动修复、不改写工作流、不执行、不联网。

### 4.2 规则

- 支持 UI（`nodes` + `links`）与 API（`class_type` + inputs 引用）两种格式；
  Note/MarkdownNote 注释节点不参与结构问题，但「注释节点接了线」单独提示。
- 检查项与严重度：
  - `duplicate_node_id`（error，UI）：同一 id 出现多次；
  - `dangling_link`（error）：UI 连线长度 <5、端点 id 缺失或类型非法；API inputs
    引用不存在的节点；
  - `invalid_link_slot`（warning）：连线 slot 为负值或非整数（不做范围推断，避免误报）；
  - `absolute_path`（warning）：控件字符串命中盘符、UNC 或 POSIX 绝对路径，且不是 URL；
    只报告节点 class 与字段名，不回显原值；
  - `empty_prompt`（info）：`CLIPTextEncode` 一类节点的文本字段为空/纯空白；
  - `isolated_node`（info）：既无入边也无出边的非注释节点；
  - `note_linked`（info）：注释节点出现在连线端点上。
- 单文件 5MB、单次最多 800 个文件；每个文件最多 100 条问题；解析失败只记录该文件，
  不中断整批；按 `mtime_ns+size` 进程内缓存。
- 汇总 `errors/warnings/infos` 与文件数；`ok` 仅表示完成扫描，不表示无问题。

### 4.3 接口与 UI

- 新增 `workflow_lint.py`：`lint_data(data)`、`lint_file(path)`、`analyze(rows, cache=None)`
  纯函数。
- `Api.workflow_lint(refresh=False)` 只读，复用工作流库的文件清单，不写文件。
- 工作流库浮层新增第三个视图「静态体检」：
  - 顶部总数与三档计数；
  - 文件卡片按 error → warning → info 排序，显示标题、来源、问题计数；
  - 展开后逐条显示严重度、代码、节点 class/id、简短说明；
  - 空态/解析失败/截断如实显示；AI 可安全关闭。
- 不新增写 RPC。

### 4.4 验收

- 后端：两种格式等价、重复 id、悬空端点、非法 slot、绝对路径（含 URL 排除）、
  空提示词、孤立节点、注释节点、解析失败、上限与缓存、只读。
- UI：视图切换、计数、展开、空态、AI 关闭。

## 5. 手动合集

### 5.1 目标

把用户明确挑选的条目放进命名合集（静态），与「智能相册」（动态筛选）互补。
只写资源库索引，不复制、不移动、不删除文件。

### 5.2 数据与规则

- SQLite schema v3，新增：
  - `collections(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at REAL NOT NULL, updated_at REAL NOT NULL)`；
  - `collection_items(collection_id INTEGER NOT NULL, item_id INTEGER NOT NULL,
    added_at REAL NOT NULL, PRIMARY KEY(collection_id, item_id))`；
  - 索引 `ix_collection_items_item(item_id)`。
- 迁移只新建表/索引并把 `PRAGMA user_version` 置 3；不重建、不改写既有条目、标签与关联。
- 名称去首尾空白后 1–40 字符、大小写不敏感唯一；最多 100 个合集。
- 加/删条目单次最多 500 个；只接受在册且 `missing_since IS NULL` 的条目，重复添加幂等。
- 合集计数与筛选只统计在场条目；删除合集只删合集与关联，不碰条目/文件。
- 清理缺失索引行时同步删除 `collection_items`；缺失行重连到新行时把合集关联一并复制，
  与标签/收藏的重连语义一致。

### 5.3 接口与 UI

- `MediaLibrary.collections()`（名称、计数、时间）、`collection_save(name, id=None)`、
  `collection_delete(id)`、`collection_add(id, item_ids)`、`collection_remove(id, item_ids)`；
  `list_items` 新增 `collection_ids` 维度（同维度 OR、跨维度 AND）。
- `Api.lib_collections()` 只读；`lib_collection_save(name, collection_id=0)`；
  `lib_collection_delete(id, confirm=False)`；`lib_collection_add(id, ids_json, confirm=False)`；
  `lib_collection_remove(id, ids_json, confirm=False)`；全部先预览后确认，取消零调用。
- 资源库工具行新增「合集…」浮层：
  - 列表显示名称、在场条目数、最近更新时间；
  - 新建/重命名（同一输入框）、删除（二次确认）；
  - 「查看」把 `collection_ids` 加入当前筛选并重查；
  - 多选态下「把已选的 N 项加入本合集」（确认后写入）；
  - 当前筛选栏显示合集徽章，可一键移除；
  - AI 可安全关闭。
- 智能相册的筛选白名单同步接受 `collection_ids`（只保存 id，不保存名称）。
- 不新增 AI 工具。

### 5.4 验收

- 后端：v2→v3 迁移幂等且保留数据、名称校验/大小写唯一、上限、加删幂等、
  非在场条目拒绝、计数与筛选、清理/重连同步、只写库。
- UI：列表/新建/重命名/删除确认、应用筛选、加入已选、徽章清除、取消零调用、
  AI 关闭。

## 6. 全批收尾

- 每个功能独立测试文件；补 UI 假桥测试；跑全量 `pytest` 与目标浏览器回归。
- 更新 `CHANGELOG.md` 与本契约状态；确认 AI 契约仍为 33 工具 / 21 事件，
  `gen_skill_refs.py --check` 通过。
- 不提交、不推送、不打包，除非用户明确要求。

## 7. 实施结果（2026-10-27）

### 7.1 ComfyUI 队列与设备状态

- 新增 `comfy_status.py`：只读 GET `/queue` 与 `/system_stats`，各自 3 秒超时、4MB/1MB 上限，
  一个端点失败不影响另一个；队列条目畸形只计数，单段最多 50 条、模型最多 10 个；
  设备最多 8 个，版本/内存/显存只保留白名单字段，缺失一律 `null`。
- `Api.comfy_status()` 只读；资源库「运行状态…」浮层展示运行中/排队中、模型 chip、
  设备显存条与版本，刷新只重发只读请求，不提供取消/清队列。
- 测试：`tests/test_comfy_status.py`（13）+ `tests/test_comfy_status_ui.cjs`（5）。

### 7.2 媒体库以图找相似

- `media_duplicates.similar()` 复用 `dhash8-v1` 缓存：目标优先复用指纹，候选按修改时间倒序
  补算（单次 500 张 / 8 秒），按汉明距离排序并排除自身；≤8 标「很接近」、9–16 标「接近」，
  最多返回 50 张；只回写 `media_dup_index.json`，不写库、不碰媒体。
- `Api.lib_similar(item_id, limit=20, refresh=False)`；详情「找相似…」浮层显示目标图、
  距离档位与只读说明，点击匹配项打开既有详情；AI 可安全关闭。
- 测试：`tests/test_media_similar.py`（8）+ `tests/test_media_similar_ui.cjs`（8）。

### 7.3 下载失败诊断

- 新增 `download_diagnosis.py`：按 SHA 不一致、下载受限、磁盘不足、改名失败、401/403/404/
  429/5xx/其他 HTTP、网络与未知共 12 类归类，给出原因、建议与 `retryable`；
  错误文本先移除 URL 凭据/查询串/片段、本机绝对路径、token/API Key/Bearer 再截断 300 字符；
  最多分析 500 条、返回 200 条，结果不含 `dest_dir/file_path/model_url`。
- `Api.dl_failure_report(limit=100)` 只读；下载历史「失败诊断」浮层展示分类汇总与卡片，
  明确不自动重试、不修改任务。
- 测试：`tests/test_download_diagnosis.py`（10）+ `tests/test_download_failure_ui.cjs`（7）。

### 7.4 工作流静态体检

- 新增 `workflow_lint.py`：支持 UI（`nodes`+`links`）与 API（`class_type`+inputs 引用）格式，
  检查重复节点 id、悬空连线、非法 slot、绝对路径（排除 URL）、空提示词、孤立节点与
  注释节点接线；只报告节点 class/id，不回显原值；单文件 5MB、单次 800 文件、
  每文件 100 条问题、最多列出 200 个问题文件；按 `mtime_ns+size` 进程内缓存。
- `Api.workflow_lint(refresh=False)` 只读；工作流库新增「静态体检」视图，
  展示三档计数、文件卡片、可展开的问题与解析失败列表。
- 测试：`tests/test_workflow_lint.py`（10）+ `tests/test_workflow_lint_ui.cjs`（7）。

### 7.5 手动合集

- 资源库 schema v2 → v3：新增 `collections` 与 `collection_items`（名称 NOCASE 唯一），
  迁移只建表/索引并置 `user_version=3`；合集上限 100、名称 1–40 字符、单次加/删 500 项；
  计数与筛选只统计在场条目；清理缺失行同步删除关联，缺失行重连时复制合集关联。
- `list_items` 新增 `collection_ids`（同维度 OR、跨维度 AND）；智能相册白名单同步接受
  `collection_ids`（多值只保留第一个并告警）。资源库「合集…」浮层支持新建/重命名/
  查看/加入已选/移出已选/删除；写操作均先预览或确认，取消零写入；筛选栏显示合集徽章可清除。
- 测试：`tests/test_collections.py`（13）+ `tests/test_collections_ui.cjs`（11）；
  `tests/test_media_library.py` 的 schema 断言同步更新为 v3。

### 7.6 全批回归

- Python 全量：**1741 passed / 7 skipped / 409 subtests passed**（117.51s）；
  本批新增 **54** 个 Python 用例。
- 浏览器假桥：运行状态 5、以图找相似 8、失败诊断 7、静态体检 7、手动合集 11、
  工作流库 12、近重复 7、智能相册 6、数据与备份 29、完整性 14、界面偏好 356、
  下载扩展 27，全部通过。
- AI 契约仍为 **33 工具 / 21 事件**，`gen_skill_refs.py --check` 通过。
- 未提交、未推送、未打包。

## 8. English summary

This batch adds five local-first features: a read-only ComfyUI queue/device panel,
single-image perceptual similarity search reusing the dHash cache, classified download
failure diagnosis with sanitized errors, static workflow linting for structural and
path problems, and manual collections stored in library schema v3. All read-only panels
avoid writes and network access; collections only write the library index after explicit
preview/confirmation and are covered by the existing media-library database backup.
The AI contract remains 33 tools / 21 events, and the full Python and browser suites pass.
