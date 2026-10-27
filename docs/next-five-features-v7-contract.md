# 下一批五项功能契约（v7）

> 状态：**已实现（2026-10-27）**。推荐顺序：
> **媒体库近重复图片检测 → 标签层级编辑 → 智能相册 → ComfyUI 运行历史 → 工作流同结构变体检测**。
> 继续只做本地资产与数据安全；不新增传输层；AI 工具数保持 **33**、事件保持 **21**，
> 仅允许给现有工具增加只读操作/字段。所有写操作必须用户显式确认，文件回收只走回收站。

## 0. 共同边界

- 只读报告不写盘、不建目录、不改配置、不触发下载、不执行工作流。
- 写操作只针对资源库索引/标签/相册配置；不移动、不删除任何媒体或模型文件。
- 文件回收只走系统回收站；不覆盖、不跟随链接/junction、不处理越界路径。
- 结论必须带覆盖范围；索引未建立、查询截断、哈希缺失或无法判断时标 `unknown`，
  绝不当成安全/可删除。
- 导出的清单/锁文件不含本机绝对路径、用户名、密钥或 Cookie。
- 所有新面板可被 AI 安全关闭；关闭确认=取消，绝不代确认；不使用原生 confirm/alert。

## 1. 媒体库近重复图片检测

### 1.1 目标

ComfyUI 反复抽卡会产生大量「同一张图稍微微调/换尺寸/重新编码」的近似重复产物。
给出只读的近似重复分组与建议保留项，勾选后复用既有「批量删除 → 系统回收站」链路清理，
减少磁盘占用而不引入新的删除通路。

### 1.2 指纹与缓存

- 算法：dHash 8×8（64 位）。Pillow 打开首帧，按 EXIF 方向纠正，转灰度、缩放到 9×8，
  比较每行相邻像素亮度，得 16 位十六进制串；算法版本 `dhash8-v1`。
- 跳过宽或高小于 16 的图片、无法解码的文件与视频；跳过数如实回报。
- 缓存 `APP_DIR/media_dup_index.json`（version 1）：键为 `normcase(realpath)`，
  值含 `path/size/mtime_ns/dhash/algo/at`。仅当 size + mtime_ns 与当前文件完全一致且
  算法版本相同才复用；缓存损坏按空缓存处理并告警。
- 保存时只保留当前仍在资源库索引中的图片条目，上限 20000 条；原子替换写入。
  缓存写失败只告警，不影响本次分组结果。
- 单次最多计算 2000 个新指纹、最多 12 秒；已有缓存不占预算。未缓存文件按修改时间倒序
  优先计算，保证多次运行逐步覆盖全库；未覆盖数量明确回报。
- 指纹只读媒体文件；不修改媒体、海报、缩略图或资源库数据库。

### 1.3 分组规则

- 只比较 `kind='image'` 且 `missing_since IS NULL` 的条目。
- 汉明距离 ≤ 阈值视为近似重复；阈值只接受 0–16 的整数，默认 8，UI 提供 4/8/12。
- 先按「阈值+1 个位段」分桶生成候选对（鸽笼原理保证不漏），再做精确汉明比较；
  候选对总数上限 200 万，超限停止扩展并告警。
- 用并查集合并传递关系；组内 ≥2 才输出。组内哈希完全一致时标 `identical_hash=true`，
  否则为近似。组数与组内成员数都设上限并标 `truncated`。
- 建议保留（keeper）顺序：收藏优先 → 像素总数大 → 文件体积大 → 修改时间新 → 路径字典序。
  UI 必须显示建议理由；keep 决策仍由用户勾选决定，不自动删任何文件。
- 可回收体积 = 组内总体积 − keeper 体积；组按可回收体积倒序。

### 1.4 接口与 UI

- `media_duplicates.plan(rows, cache, threshold=8, refresh=False, budget=...)` 纯函数，
  返回 `{groups, totals, truncated, warnings}`。
- `Api.lib_dup_plan(threshold=8, refresh=False)`：只读资源库索引 + 指纹缓存；
  返回图片数、已指纹数、本次新算/复用数、分组数、可回收字节、覆盖告警。
- 资源库工具行新增「近重复…」按钮，打开独立浮层：
  - 阈值下拉、重新检测、分组卡片（建议保留项默认不勾，其余默认勾选）；
  - 每张显示缩略图、文件名、尺寸、体积、修改时间；超过成员上限时说明还有多少张；
  - 底部显示已选数量/体积；「移入回收站…」必须先弹应用内确认框，取消零调用；
  - 删除调用既有 `lib_delete_batch`，成功后刷新分组（用缓存，不重算）并刷新网格统计；
  - 浮层注册 `CftOverlays`，AI 可安全关闭。
- 不新增写 RPC；不自动勾选、不自动提交。

### 1.5 验收

- 后端：相同图片/缩放/重编码可分组；不同图片不误并；阈值边界与分桶不漏对；
  缓存复用/失效/损坏/裁剪；大小图跳过；预算与候选上限；keeper 规则；只读零写盘。
- UI：加载、默认勾选、取消零调用、确认只提交勾选 id、阈值重查、AI 关闭。

## 2. 标签层级编辑

### 2.1 目标

现有标签治理只处理「重复标签合并/未使用清理」，无法在界面里改名、改色、调整父子层级。
补齐标签树的编辑能力，写入仍走既有 `save_tag`（同名自动合并、拒绝成环）语义。

### 2.2 规则

- 只读预览 `tag_edit_preview(tag_id, name, color, parent_id)`：
  - 校验标签存在；`name` 去首尾空白后不得为空；
  - 返回变更项、当前用量（全部关联）、可见用量、子标签数、受影响条目数；
  - 目标名称与既有标签完全同名 → `would_merge=true`，给出目标 id/名称与将迁移的关联数；
  - 父级是自己或自己的子孙 → `cycle_reset=true`（保存时按既有语义落回根级）；
  - 同时提示同父级下仅大小写/空白不同的标签（来自治理口径），但不替用户合并。
- 保存复用 `lib_tag_save`：同名合并、环回落根级、颜色只改目标标签；不碰媒体文件。
- 删除复用 `lib_tag_delete`：关联一并清理，子标签上提到被删标签的父级（既有语义）；
  UI 必须说明这一行为并二次确认。
- 所有写操作只改标签表与关联表；媒体、海报、缩略图、资源库行不变。

### 2.3 接口与 UI

- `MediaLibrary.tag_edit_preview(...)` 只读；`Api.lib_tag_edit_preview(...)`。
- 标签治理浮层增加「标签树」页签：
  - 层级树显示名称、颜色点、可见用量、子标签数；
  - 每行「编辑」展开表单：名称、颜色、父级下拉（排除自己与子孙）；
  - 先「预览影响」再允许保存；合并/环回落/删除都在确认框里说明后果；
  - 保存/删除成功后刷新标签列表、资源库筛选下拉与浮层，并广播 `cft-tags-changed`；
  - 取消零调用；AI 可安全关闭。
- 不新增写 RPC。

### 2.4 验收

- 后端：预览只读、同名合并提示、环检测、用量/子标签计数、缺失标签拒绝；
  保存沿用合并/环回落语义；删除子标签上提；API 只读。
- UI：树渲染、父级下拉排除非法项、预览后确认、取消零调用、动作后刷新、AI 关闭。

## 3. 智能相册

### 3.1 目标

把常用的资源库筛选组合保存为命名相册，一键套用，减少每次手工拼筛选。
只保存筛选条件，不复制、不移动文件。

### 3.2 规则

- 存储 `APP_DIR/smart_albums.json`（version 1）：数组，元素
  `{name, filters, created_at, updated_at}`；名称去空白后 1–40 字符，大小写不敏感唯一。
- 仅接受资源库既有筛选键：`kind/checkpoints/loras/dirs/tag_ids/starred/no_meta/q/sort/
  group_by/samplers/schedulers/sizes/duration_min/duration_max`；值必须可 JSON 序列化，
  非法键丢弃并告警；不保存任何绝对路径、根 id 或选中状态。
- 只读列表 `smart_albums.list()`：每个相册用现有 `list_items(filters + limit=1)` 取总数，
  最多返回 30 个相册；单个相册查询失败不影响其它相册，计数标 `unknown`。
- 保存/删除：`confirm=False` 返回预览与 `need_confirm`，确认后才原子写 JSON；
  同名保存视为覆盖并明确提示；删除只删配置，不碰媒体。
- 文件损坏按空列表处理并告警，不覆盖原文件；写入使用临时文件 + `os.replace`。

### 3.3 接口与 UI

- `smart_albums.list(cfg_dir)`、`smart_albums.save(dir, name, filters, dry_run)`、
  `smart_albums.delete(dir, name, dry_run)`。
- `Api.lib_smart_albums()` 只读；`lib_smart_album_save(name, flt_json, confirm=False)`；
  `lib_smart_album_delete(name, confirm=False)`。
- 资源库工具行新增相册下拉与三个动作：套用、保存当前筛选、删除；
  套用只改前端筛选并走 `libLoad(true)`，不写后端；保存/删除二次确认；
  取消零调用；无相册时下拉显示「暂无相册」。

### 3.4 验收

- 后端：名称/字段校验、覆盖/删除预览、损坏文件降级、原子写、无绝对路径、
  计数超限/失败标 unknown、只读列表零写盘。
- UI：套用正确设置筛选、保存先预览后确认、取消零调用、删除确认、AI 关闭/无阻塞。

## 4. ComfyUI 运行历史

### 4.1 目标

只读读取本机 ComfyUI 的 `/history`，展示最近生成的运行状态、耗时、模型与输出文件，
并把输出映射回资源库条目，回答「这张图是哪次运行产出的、为什么失败」。

### 4.2 规则

- 地址取 `comfyui_url`（默认 `http://127.0.0.1:8188`）；只允许 http/https，
  拒绝带用户名/密码的地址；GET `/history?max_items=N`，超时 3 秒，响应上限 16MB。
- 解析每个 prompt_id：`status.completed/status_str`、`prompt`（API 格式）、`outputs`；
  运行时间取 `execution_start`/`execution_success`/`execution_error` 消息时间戳，
  缺失标 `unknown`；错误信息截断。
- 输出文件只按 `<ComfyUI 根>/output/<subfolder>/<filename>` 解析：
  拒绝绝对路径、`..`、盘符与越界；`os.path.isfile` 才标存在；与资源库行按真实路径匹配，
  给出 `item_id`。只读文件系统，不建目录、不读图片内容。
- 模型名从 prompt 节点的 `ckpt_name/lora_name/vae_name` 等已知字段提取，去重、上限 20；
  不执行任何节点、不提交队列、不修改历史。
- 不可达/超时/JSON 错误返回 `reachable=false` 与原因，不抛异常；输出数量与运行数设上限。

### 4.3 接口与 UI

- `comfy_history.fetch(url, max_items, timeout)` 与 `parse(payload, output_dir, media_rows)`
  纯函数；`Api.comfy_history(max_items=10)` 只读。
- 资源库工具行新增「生成历史…」浮层：
  - 刷新按钮、连接状态、最近 N 次运行卡片：状态、时间、耗时、模型、输出数量；
  - 输出缩略图（`lib_get_thumbs`，只传已确认存在的路径）与资源库命中标记；
  - 失败运行显示错误摘要；不可达时显示明确说明，不自动重试；
  - 只读，无「重跑」「取消队列」按钮；AI 可安全关闭。
- 不新增写 RPC。

### 4.4 验收

- 后端：成功/失败/中断解析、耗时计算、输出越界拒绝、文件缺失、媒体匹配、上限、
  不可达/超时、只读零写盘。
- UI：加载/空态/不可达态、输出缩略图、AI 关闭、无写调用。

## 5. 工作流同结构变体检测

### 5.1 目标

同一套节点拓扑常被复制出多个变体（只改模型、提示词或参数）。按「忽略坐标/标题/参数值」
的图结构签名分组，帮助判断哪些工作流是同一结构的变体，减少重复维护。只读，不删除文件。

### 5.2 规则

- 支持 ComfyUI UI 格式（`nodes` + `links`）与 API 格式（`class_type` + inputs 引用）：
  - 节点类名多重集合（排除 Note/MarkdownNote 注释节点）；
  - 边多重集合按「上游类名 → 下游类名」统计，忽略节点 id、坐标、标题、slot 序号与控件值；
  - 规范化 JSON 后 SHA1 作为签名，附带节点数/边数与可读摘要。
- 单文件上限 5MB；单次最多 800 个文件；解析失败逐个记录，不中断整批；
  按 `mtime_ns+size` 做进程内缓存，重复打开不重读。
- 仅分组签名相同的文件（≥2）；组内给出标题、相对来源、修改时间、模型列表；
  标出「模型不同」与「模型相同」，不判断优劣、不建议删除。
- 只读：不写文件、不改工作流、不执行、不联网。

### 5.3 接口与 UI

- `workflow_variants.analyze(files)` 纯函数；
  `Api.workflow_variants(refresh=False)` 复用工作流库扫描文件清单，只读。
- 工作流库浮层增加「结构变体」视图开关：
  - 分组卡片显示结构摘要、节点数、变体数、模型差异；
  - 每项提供「分析」「依赖」「打开目录」，复用既有只读动作；
  - 空态/截断/解析失败如实显示；AI 可安全关闭。
- 不新增写 RPC。

### 5.4 验收

- 后端：同结构不同参数分组、不同边/节点不误并、两种格式等价、注释节点忽略、
  解析失败与上限、缓存复用、只读。
- UI：视图切换、分组渲染、动作跳转、AI 关闭。

## 6. 全批收尾

- 每个功能独立测试文件；补 UI 假桥测试；跑全量 `pytest` 与目标浏览器回归。
- 更新 `CHANGELOG.md` 与本契约状态；确认 AI 契约仍为 33 工具 / 21 事件，
  `gen_skill_refs.py --check` 通过。
- 不提交、不推送、不打包，除非用户明确要求。

## 7. 实施结果（2026-10-27）

### 7.1 媒体库近重复图片检测

- 新增 `media_duplicates.py`：dHash 8×8（EXIF 方向纠正、9×8 灰度相邻比较、
  `dhash8-v1`）、大小/`mtime_ns`/算法三重新鲜度缓存、原子缓存写、位段分桶 +
  并查集分组；单次最多 2000 张/12 秒、候选对上限 200 万、组上限 80、成员上限 30。
- `MediaLibrary.image_rows_for_duplicates()` 只读在册图片；`Api.lib_dup_plan(threshold=8,
  refresh=False)` 只读分组，唯一写盘是 `APP_DIR/media_dup_index.json`；媒体、海报、
  资源库数据库零写入。阈值接受 0–16（默认 8），越界/非法回落 8。
- 资源库工具行「近重复…」浮层：阈值 4/8/12、建议保留项默认不勾且禁用、其余默认勾选；
  「移入回收站…」二次确认后复用 `lib_delete_batch`，取消零调用；删除后刷新分组与网格。
- 测试：`tests/test_media_duplicates.py`（15）+ `tests/test_media_duplicates_ui.cjs`（7）。

### 7.2 标签层级编辑

- `MediaLibrary.tag_edit_preview()` 只读：变更项、全部/可见用量、子标签数、同名合并目标、
  将迁移/去重关联数、环回落、同父级大小写/空白近似提示；`Api.lib_tag_edit_preview()`
  只读。保存继续走 `lib_tag_save` 的既有合并/环回落语义，删除继续走 `lib_tag_delete`。
- 标签治理浮层新增「标签树」页签：父子层级、颜色点、在场/关联计数；编辑表单排除自己与
  子孙；先「预览影响」才允许保存；保存/删除均二次确认，取消零调用；动作后刷新标签、
  筛选下拉并广播 `cft-tags-changed`。
- `tag_health()` 增加只读 `tags` 扁平树（上限 2000）与 `truncated.tags`。
- 测试：`tests/test_tag_hierarchy.py`（8）+ 扩充 `tests/test_tag_health_ui.cjs`（10）。

### 7.3 智能相册

- 新增 `smart_albums.py`：`APP_DIR/smart_albums.json`（version 1），名称 1–40 字符、
  大小写不敏感唯一；筛选键白名单；底模/LoRA/标签只保留第一个并告警；文件夹只接受相对
  路径（拒绝绝对路径、盘符与 `..`）；损坏文件只读降级为空并标记 `corrupt`，保存/删除拒绝
  覆盖；原子替换写入。
- `Api.lib_smart_albums()` 只读并逐相册用现有 `lib_list` 计数（失败标 `null`）；
  `lib_smart_album_save(name, flt_json, confirm=False)`、`lib_smart_album_delete(name,
  confirm=False)` 均先预览后写入。
- 资源库工具行新增相册下拉与「套用 / 存为相册… / 删除相册」：套用只改前端筛选并走
  `libLoad(true, true)`，不写后端；保存先填名称、预览、确认；删除确认；取消零调用。
- 测试：`tests/test_smart_albums.py`（13）+ `tests/test_smart_albums_ui.cjs`（6）。

### 7.4 ComfyUI 运行历史

- 新增 `comfy_history.py`：`fetch()` 只读 GET `/history?max_items=N`（3 秒超时、16MB 上限、
  拒绝凭据 URL 与非法端口）；`parse()` 解析成功/失败/中断、耗时、模型名、输出；
  `safe_output_path()` 只接受 ComfyUI output 目录内的文件名与相对子目录，拒绝绝对路径、
  盘符、`..` 与含分隔符的文件名；输出按真实路径映射资源库 `id`。
- `MediaLibrary.media_path_rows()` 只读行集；`Api.comfy_history(max_items=10)` 只读，
  不可达返回 `reachable=false` 与原因，不重试、不提交队列。
- 资源库工具行「生成历史」浮层：状态徽章、时间、耗时、模型 chip、输出缩略图与
  「已在资源库 #id」；失败显示错误摘要；刷新只重发只读请求；AI 可安全关闭。
- 测试：`tests/test_comfy_history.py`（10）+ `tests/test_comfy_history_ui.cjs`（5）。

### 7.5 工作流同结构变体检测

- 新增 `workflow_variants.py`：支持 UI（`nodes`+`links`）与 API（`class_type`+inputs 引用）
  两种格式；节点类多重集合 + 「上游类名→下游类名」边多重集合做 SHA1 签名，忽略坐标、
  标题、节点 id、slot 序号与参数值；Note/MarkdownNote 及其连线不参与；单文件 5MB、
  单次 800 文件、组上限 100、成员上限 20；按 `mtime_ns+size` 进程内缓存。
- `Api.workflow_variants(refresh=False)` 复用 `model_usage.scan_workflows` 的只读清单，
  返回分组、模型差异、解析错误与截断告警；不写文件、不执行、不联网。
- 工作流库浮层新增「列表 / 结构变体」页签：组卡片显示节点/连线数、模型相同/不同与
  类名 chip；成员动作复用既有「分析 / 依赖 / 打开目录」；刷新与 AI 关闭均可用。
- 测试：`tests/test_workflow_variants.py`（12）+ 扩充 `tests/test_workflow_library_ui.cjs`
  （12，其中 4 项结构变体）。

### 7.6 全批回归

- Python 全量：**1687 passed / 7 skipped / 409 subtests passed**（119.23s，含智能相册
  纳入应用状态备份后的复跑）；本批新增 **58** 个 Python 用例。
- 浏览器假桥：媒体近重复 7、标签治理 10、智能相册 6、生成历史 5、工作流库 12、
  数据与备份 29、完整性 14、界面偏好 356、应用状态 6、模型归档 7、全局检索 13、
  环境锁 9，全部通过。
- AI 契约仍为 **33 工具 / 21 事件**，`gen_skill_refs.py --check` 通过。
- 未提交、未推送、未打包。

## 8. English summary

This batch adds five local-first read-only/maintenance features: perceptual near-duplicate image
grouping (dHash with an incremental cache and recycle-bin cleanup through the existing batch
delete), hierarchical tag editing with a read-only impact preview, saved smart-album filters,
a read-only ComfyUI `/history` viewer with output-to-library mapping, and workflow structural
variant grouping using class/edge signatures. All write actions are explicitly confirmed,
media/models are never modified by inspection, the AI contract remains 33 tools / 21 events,
and the full Python and browser suites pass.
