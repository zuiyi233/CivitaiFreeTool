# 下一批五项功能契约（v6）

> 状态：**已实现（2026-10-27）**。推荐顺序：
> **资源库缺失修复 → 标签治理 → 存储位置巡检 → 媒体库数据库维护 → 模型同名冲突检测**。
> 继续只做本地资产与数据安全；不新增传输层；AI 工具数保持 **33**、事件保持 **21**，
> 仅允许给现有工具增加只读操作/字段。所有写操作必须用户显式确认，文件回收只走回收站。

## 0. 共同边界

- 只读报告不写盘、不建目录、不改配置、不触发下载。
- 数据库写操作只针对资源库索引/标签关联；不移动、不删除任何媒体或模型文件。
- 行删除不可撤销：必须二次确认，并在界面说明「只删索引行，不删文件」。
- 文件回收仍只走回收站；不覆盖、不跟随链接/junction、不处理越界路径。
- 结论必须带覆盖范围；索引未建立、查询截断或无法判断时标 `unknown`，不当成安全/可删除。
- 所有新面板可被 AI 安全关闭；关闭确认=取消，绝不代确认。

## 1. 资源库缺失条目修复

### 1.1 目标

媒体文件被移动/改名后，资源库旧行会被标记 `missing_since` 并从浏览中隐藏。给出只读清单，
并允许两种仅改索引的安全动作：

- **重连**：当旧行与新行按 `relpath + size + ext` 全等且严格 1:1 对应时，把收藏与标签复制到
  新行，并删除旧行；
- **清理缺失行**：删除用户勾选的缺失行（只删数据库行，不碰文件与海报）。

### 1.2 规则

- 只读计划 `missing_plan(limit=500)`：缺失行按 `missing_since` 倒序；含 id/path/relpath/kind/
  size/missing_since/starred/tags；候选只按 `relpath+size+ext` 全等匹配**未缺失**行。
- 一对多、多对一、同批两旧行争同一新行一律标 `ambiguous`，不自动重连；没有候选标 `none`。
- 重连：整批校验，任一非法整批拒绝；只 `INSERT OR IGNORE` 标签、仅在旧行 starred 时置位；
  删除旧行前同时清理其 `item_tags`。不覆盖新行已有标签，不跟随海报。
- 清理：只接受 `missing_since` 非空的 id；整批校验；删除行与其标签关联，不删文件。
- 不做全盘扫描；计划只读当前索引，截断时明确标注。

### 1.3 接口与 UI

- `MediaLibrary.missing_plan(limit=500)`、`missing_relink(ids, dry_run=False)`、
  `missing_purge(ids, dry_run=False)`。
- `Api.lib_missing_plan()` 只读；`lib_missing_relink(ids_json, confirm=False)`；
  `lib_missing_purge(ids_json, confirm=False)`。
- 数据与备份页新增「资源库缺失」区块：按需生成清单、默认不勾选、显示可重连/歧义/无匹配；
  两个动作均二次确认，取消零调用。

### 1.4 验收

- `tests/test_library_missing.py`：计划只读、1:1 重连复制标签/收藏并删旧行、歧义/在册行整批拒绝、
  清理只删缺失行与其标签关联、API 确认门。
- UI：清单、默认不选、取消零调用、确认后只提交勾选 id、AI 关闭。

## 2. 标签治理

### 2.1 目标

找出可合并的重复标签（同父级下名称仅大小写/空白不同）与未被任何条目使用的标签，
提供合并/清理预览，减少筛选噪音。

### 2.2 规则

- 只读 `tag_health()`：重复组（按 `parent_id + casefold(name.strip())`）、未使用标签（usage=0）、
  父级缺失/环、总标签数；不做改名。
- 合并 `tag_merge(from_id, to_id, dry_run)`：拒绝同 id、缺失 id、目标是从属的子孙（形成环）；
  合并 `item_tags`（忽略重复）后删除来源标签；不碰媒体文件与标签颜色以外的条目字段。
- 清理 `tag_cleanup(ids, dry_run)`：只删除 usage=0 的标签；有子标签或仍被引用的整批拒绝。
- 所有写操作需确认；合并/删除都只改标签表与关联表。

### 2.3 接口与 UI

- `Api.lib_tag_health()` 只读；`lib_tag_merge(from_id, to_id, confirm=False)`；
  `lib_tag_cleanup(ids_json, confirm=False)`。
- 标签管理弹层新增「治理」区：重复组逐组给合并目标下拉，未使用标签可勾选清理；
  执行前显示影响条目数并二次确认。

### 2.4 验收

- `tests/test_tag_health.py`：重复判定、忽略大小写/空白、合并复制关联、拒绝环/缺失、
  未使用清理、确认门；UI 取消/确认零调用与 AI 关闭。

## 3. 存储位置巡检

### 3.1 目标

回答「我的模型/媒体/归档/恢复点/应用数据放在哪些卷，是否可写、是否快满、是否有链接或重复
配置」。只读，不探测写权限时也不落临时文件。

### 3.2 规则

- 检查项：模型根（`models_dirs` + ComfyUI models 根）、媒体根、归档目录、恢复点目录、
  `APP_DIR`、ComfyUI 根。
- 每项：`exists/writable/reparse/free_bytes/total_bytes/used_ratio/volume`；`writable` 用
  `os.access`，不创建探针文件；`free` 用 `shutil.disk_usage`，失败标 `unknown`。
- 重复路径（normcase+realpath）与同一卷重复出现给出提示；目录不存在/只读/链接/空间低于
  5% 分别给 warning。
- 不建目录、不改 ACL、不清文件、不联网。

### 3.3 接口与 UI

- `Api.storage_locations()` 只读 JSON。
- 数据与备份页新增「存储位置」区块：按类型分组列出卷、剩余/总量、可写与告警；
  「重新巡检」按钮；不自动清理。

### 3.4 验收

- `tests/test_storage_locations.py`：缺失/只读/链接/空间不足/重复根、未知空间不冒充可用、
  只读零写盘；UI 分组与告警、AI 关闭。

## 4. 媒体库数据库维护

### 4.1 目标

资源库 SQLite 长期增删后出现空闲页；提供只读体检与「备份后压缩」：
`quick_check`、页数、空闲页、可回收估算；压缩前自动复制一份数据库快照。

### 4.2 规则

- 只读 `db_health(deep=False)`：文件大小、`page_count`、`freelist_count`、`page_size`、
  `journal_mode`、`quick_check`（deep 时 `integrity_check`，限时）、可回收估算；
  数据库不存在时明确「尚未建立」。
- `vacuum(confirm=False, snapshot=True)`：确认后先复制 `<db>.pre-vacuum-YYYYmmdd-HHMMSS.bak`
  （同目录、原子完成），再执行 `VACUUM`，最后 `quick_check`；任一步失败保留原库并报告。
- 扫描/写入进行中、磁盘剩余小于「库大小 × 2」或库被占用时拒绝压缩；不删除快照（用户自行清理）。
- 不修改条目、不改 schema、不联网。

### 4.3 接口与 UI

- `Api.lib_db_health(deep=False)`、`Api.lib_db_vacuum(confirm=False)`。
- 数据与备份页「资源库数据库」区块：大小/空闲页/可回收/完整性/最新快照；
  「压缩数据库」按钮需二次确认并显示快照路径。

### 4.4 验收

- `tests/test_library_db_maintenance.py`：空闲页统计、只读、确认门、快照生成、压缩后
  `quick_check=ok`、空间不足/在扫描时拒绝；UI 取消零写、确认后显示快照、AI 关闭。

## 5. 模型同名冲突检测

### 5.1 目标

找出「ComfyUI 可能按文件名解析到错误模型」的情况：不同目录同名权重、同一相对路径出现在
多个模型根、同一 model/version 下多份文件。只读，给处理入口，不自动移动。

### 5.2 规则

- 输入仅 `model_rows` 与既有哈希索引/使用画像，不重新 walk、不重算哈希。
- 分组键：
  - `basename.casefold()` 跨目录同名（严重度取决于 size/哈希是否相同）；
  - `relpath.casefold()` 跨根重复（扫描/加载歧义）；
  - `model_id+version_id` 多份文件（与使用画像 `multi_version` 一致，但这里列出路径）。
- 判定：哈希都已知且相同 → `duplicate`（内容重复，可进清理计划）；哈希不同或未知 →
  `conflict`（不能自动处理）；同路径重复只在数据异常时出现，标 `invalid`。
- 不修改索引、不移动文件、不删除；只给「查看使用画像 / 清理计划 / 归档」跳转。

### 5.3 接口与 UI

- `Api.model_conflicts()` 只读 JSON。
- 完整性面板新增「同名冲突」页签：分组、严重度、路径、体积、哈希状态与跳转按钮。

### 5.4 验收

- `tests/test_model_conflicts.py`：跨目录同名、跨根 relpath、同版本多份、哈希相同/不同/未知、
  零写盘；UI 分组与跳转、AI 关闭。

## 6. 验收顺序

1. 先写契约与测试夹具；每项先 Python 行为测试，再 UI 测试。
2. 按 1 → 2 → 3 → 4 → 5 实施；每步跑目标测试，最后跑全量 Python、相关 Playwright。
3. 文档收尾：`CHANGELOG.md`、本契约状态；AI 工具数保持 33、事件保持 21。
4. 不自动提交、不推送；便携包与发布附件等用户明确指令。

## 7. 实施结果

1. **资源库缺失修复**：`media_library.missing_plan/missing_relink/missing_purge` 落地，
   `Api.lib_missing_plan/lib_missing_relink/lib_missing_purge` 带确认门。候选只认
   `relpath+size+ext` 全等；竞争计数查全库缺失行，被 `limit` 截断的旧行仍参与歧义判定；
   重连整批校验、只复制标签/收藏并删旧行，清理只删 `items` 与 `item_tags`，文件与海报不动。
2. **标签治理**：`tag_health/tag_merge/tag_cleanup` + `lib_tag_*`。重复组按
   `parent_id + strip().casefold()`；usage 统计全部 `item_tags`（含缺失行与孤立关联），
   `visible_count` 单列在场条目；有子标签的未使用标签可显示但不可清理；合并拒绝目标为来源
   子孙，并复用既有 `_merge_tag` 去重与子标签上提。
3. **存储位置巡检**：新增 `storage_locations.py` 与 `Api.storage_locations`。巡检模型根、
   ComfyUI models/根、媒体根、归档、恢复点与应用数据；`os.access` 判可写、不建探针文件；
   空间用 `shutil.disk_usage`，读不到标 unknown；重复 realpath 与同卷多位置单列提示。
4. **媒体库数据库维护**：新增 `library_db.py` 与 `Api.lib_db_health/lib_db_vacuum`。
   体检报告页数/空闲页/可回收/quick_check（deep 走限时 integrity_check，超时 unknown）；
   压缩先确认，再用 sqlite backup API 生成一致性快照并原子改名，然后 VACUUM + quick_check；
   扫描进行中、空间 unknown/不足或压缩失败时拒绝/保留原库，快照不自动删除。
5. **模型同名冲突检测**：新增 `model_conflicts.py` 与 `Api.model_conflicts`，完整性面板新增
   「同名冲突」页签。按 basename / relpath / model+version 三视角分组；哈希只认内容索引中
   size+mtime 与当前文件一致的新鲜 SHA256，全部已知且相同才判 `duplicate`，不同/部分/未知
   判 `conflict`，同一路径重复判 `invalid`；只读，提供使用画像、清理计划与归档跳转。
6. **回归**：新增 Python 用例 53 个（缺失 12、标签 12、存储位置 8、数据库 12、同名冲突 9），
   全量 Python **1629 passed / 7 skipped / 409 subtests**（111.47s）；浏览器检查：数据与备份
   29 项、完整性 14 项、标签治理 6 项、UI 偏好 356 项，另跑应用状态 6、模型归档 7、全局检索
   13、工作流库 8 项，均无失败。UI 偏好首次运行在「浏览器打开」断言处遇到一次后台轮询抢占的
   时序抖动，原样重跑 356 项通过。AI 契约仍为 **33 工具 / 21 事件**，
   `gen_skill_refs.py --check` 通过；真扩展代码未改，未重跑。

## 8. English summary

v6 focuses on local library data safety: a read-only missing-item plan with 1:1 annotation relink and
confirmed row-only purge; tag governance (duplicate/unused detection, merge and cleanup with
confirmations); a read-only storage-location inspection (exists/writable/reparse/free space per
root); media-library SQLite maintenance with a snapshot-first VACUUM; and a read-only model
same-name conflict report. Everything stays local; file recycling still uses the recycle bin, and
the AI contract stays at 33 tools / 21 events.
