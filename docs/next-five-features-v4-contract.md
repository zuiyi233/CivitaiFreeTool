# 下一批五项功能契约（v4）

> 状态：**已完成（2026-10-27）**，按 1 → 2 → 3 → 4 → 5 顺序落地；五项均通过对应 Python/UI 回归。
> 用户选择「按推荐顺序」：清理计划 → 下载完整性收尾 → 节点漂移基线 → 恢复点轮换 → 产出关联工作流。
> 本批继续只做本地资产、下载与数据安全，不新增传输层、不新增 AI 工具（保持 33 工具 / 21 事件）；
> 只扩展现有工具的只读操作或字段。所有下载、覆盖、恢复、移动、回收仍须用户显式确认。

## 0. 实施顺序与共同边界

| # | 功能 | 主要复用 | 新增 |
|---|---|---|---|
| 1 | 模型库清理计划 | `model_hash_index.json`、`model_integrity`、`mm_dedupe_delete` | `cleanup_plan` 只读 API 与 UI |
| 2 | 下载完整性收尾 | `downloader` 的 expected/actual SHA、`find_part_files` | 哈希索引回填、孤儿 `.part` 回收 |
| 3 | 节点包漂移基线 | `comfy_runtime.node_environment`、`.git/HEAD` | 基线快照与漂移对比 |
| 4 | 恢复点计划与轮换 | `app_state` 备份/恢复/预览 | 恢复点列表、保留策略、可选定时 |
| 5 | 产出关联工作流 | `media_meta` 的 prompt/workflow、工作流库扫描 | 单条产出的来源工作流匹配 |

共同边界：

- 不执行工作流、不加载自定义节点、不运行 pip、不联网补数据。
- 清理、回收、轮换、恢复都必须显式确认；只读报告不写盘、不建目录、不改配置。
- 文件清理只走回收站（可还原），绝不直接删除；非模型目录、`..`、junction/符号链接一律拒绝。
- 不读取或回传 API Key、Cookie、代理凭据、webhook secret；备份仍脱敏。
- 结论必须带覆盖范围；没有哈希/元数据时标 `unknown`，不说成安全或重复。
- AI 仍为 33 工具：`cft_manage_library` 增加只读 `cleanup-plan`；破坏性操作继续要求 `confirm=true`。

---

## 1. 模型库清理计划

### 1.1 目标

把现有「查重」从一次性全量重算哈希，升级为基于内容索引的**只读清理计划**：列出可证明的重复文件、
同名同体积但内容不同（潜在错版）的文件、以及孤儿附属文件 / `.part`，并给出可核对的回收建议。
没有新鲜哈希的文件只显示「待索引」，不参与重复判定。

### 1.2 数据源与规则

- 模型行：`Api.model_rows`；哈希：`model_hash_index.json` 中 `size`、`mtime_ns` 与当前文件一致的
  新鲜条目；无哈希或已过期 → `unindexed/stale`，只计入覆盖率。
- 重复组：同一 SHA256 且 ≥2 个权重文件。保留建议仅作展示（层级最浅 → 修改时间较新 → 路径短），
  **默认不勾选任何文件**。
- 冲突组：同名（casefold）、同字节数、不同 SHA256 的文件。只提示「需要人工核对」，不给清理建议。
- 孤儿附属：在模型文件所在目录内，`<名>.civitai.info` / `<名>.info.json` / `<名>.preview.*` /
  `<名>_评论.txt` / `<名>.images/` 存在，但同目录没有任何同名权重文件；仅列具体后缀，不猜普通 `.json`。
- 孤儿 `.part`：复用 `model_integrity.find_part_files`，排除在途下载的最终路径与临时路径。
- 覆盖率：模型总数、已索引、过期、未索引、索引条目数；上限与体检一致（最多 20000 行参与计划）。

### 1.3 接口

- `Api.library_cleanup_plan(paths=None, include_parts=True)` → JSON：
  `{ok, checked_at, coverage, duplicates, conflicts, orphans, warnings, roots}`。
- 纯函数 `model_integrity.cleanup_plan(rows, entries, roots, part_files)` 负责判定，便于离线测试。
- 应用清理仍调用既有 `mm_dedupe_delete(paths)`：逐个移入回收站、单文件超时保护、同时回收同名附属文件。

### 1.4 UI

- 「完整性体检」对话框新增「清理计划」按钮，结果分组展示：重复 / 同名冲突 / 孤儿文件。
- 重复组可勾选多余副本；冲突组只展示、不默认选择；孤儿文件可勾选。底部显示预计释放空间。
- 确认文案必须写明「移入回收站，可还原」，取消即零操作；AI 可安全关闭该对话框。
- 计划可复制为 JSON 文本；不自动保存文件。

### 1.5 验收

- `tests/test_cleanup_plan.py`：重复组、同名冲突、孤儿后缀、过期索引、越界路径、默认不选择。
- `tests/test_integrity_ui.cjs`：按钮、分组、取消零调用、确认后的路径列表与 AI 关闭。
- `tests/test_ai_tools.py`：`cleanup-plan` 只读、无 `confirm` 也允许；`dedupe-delete` 仍拒绝无确认。

---

## 2. 下载完整性收尾

### 2.1 目标

下载链已有 `expected_sha256`/`actual_sha256`/`verification_status`。本项把成功校验的结果写回内容索引，
并在完整性面板提供**孤儿 `.part` 的显式回收**，避免重复哈希与半成品长期占空间。

### 2.2 规则

- 仅当任务 `verification_status == "verified"` 且文件仍存在、size/mtime 未变时，回填
  `model_hash_index.json`（`path/size/mtime/sha256/at`）；`mismatch` 绝不回填。
- 回填是索引维护，不碰模型文件；写索引失败只记警告，不影响下载任务结果。
- 孤儿 `.part` 回收：仅接受当前计划中列出、位于模型根内、文件名以 `.part` 结尾、且不在
  `_hash_active_paths` 的路径；移入回收站前二次确认。
- 同名附属文件（预览/元数据）随主模型回收的既有行为不变。

### 2.3 接口与 UI

- `Api.model_hash_index_ingest(path, sha256)` 内部方法；由下载收尾线程调用，或由
  `library_cleanup_plan` 的孤儿操作前回填。
- `Api.recycle_orphan_parts(paths)`：只接受 `.part`，逐个回收并返回失败清单。
- 下载历史/详情显示 `verified|mismatch|unverified`；完整性面板的孤儿 `.part` 行增加「移入回收站」。

### 2.4 验收

- `tests/test_download_integrity_ingest.py`：verified 回填、mismatch/过期不写、索引失败不报任务失败。
- `tests/test_orphan_part_recycle.py`：越界/非 `.part`/在途路径拒绝，确认后仅回收列出的文件。
- UI 用例扩展完整性面板的 `.part` 回收确认与取消。

---

## 3. 节点包漂移基线

### 3.1 目标

节点环境诊断现在能列出已装包、commit、禁用与依赖声明。本项增加「基线」：用户点一次「设为基线」后，
后续体检可看出哪些包新增/移除、commit 变化、被禁用、requirements 状态变化，便于解释「昨天还能跑」。

### 3.2 规则

- 基线只读 `comfy_runtime.node_environment()` 的输出；存 `APP_DIR/node_packs_baseline.json`，
  原子写入，字段：时间、ComfyUI 根、每个包的 `name/title/repo/commit/disabled/requirements_status`。
- 无 ComfyUI 根或读不到节点包目录时不写基线；离线时仍可保存磁盘读到的包，但连接状态不参与
  漂移结论。只在用户显式点击时写。
- 漂移比较纯函数：`added/removed/commit_changed/disabled_changed/requirements_changed`；
  没有基线的包标 `unknown`，不推断原因。
- 不联网、不调用 git、不执行节点代码；commit 仍取 `.git/HEAD` 的只读值。

### 3.3 接口与 UI

- `comfy_runtime.pack_drift(current, baseline)` 纯函数。
- `Api.node_environment_baseline(action="save|clear|diff")`；`diff` 只读。
- 节点环境面板显示基线时间、漂移计数与明细；「设为基线」「清除基线」都需二次确认（清除只删基线文件）。

### 3.4 验收

- `tests/test_node_drift.py`：新增/移除/commit/禁用/依赖状态、无基线、空根、原子写。
- Playwright 节点环境面板：保存/清除确认、漂移展示、取消零写盘。

---

## 4. 恢复点计划与轮换

### 4.1 目标

在手动备份之外增加「恢复点」：用户选择目录与保留数量，手动或按间隔创建脱敏状态备份；列表可预览/恢复。
默认关闭，不自动写任何文件；轮换只处理本应用命名规则的备份。

### 4.2 规则

- 配置：`recovery_enabled`（默认 false）、`recovery_dir`、`recovery_keep`（1–30，默认 5）、
  `recovery_interval_days`（1–30，默认 7）、`recovery_last_at`。
- 文件名严格为 `CFT-recovery-YYYYmmdd-HHMMSS.zip`；只在 `recovery_dir` 顶层操作。
- 创建走 `app_state.backup(..., confirm_overwrite=False)`，默认脱敏；恢复走现有 `restore_preview` +
  `restore(confirm=True)`，恢复前仍自动生成当前状态备份。
- 轮换：按时间倒序保留最新 N 个匹配文件，其余移入回收站；非匹配文件永不触碰；失败只报告。
- 定时：应用启动后检查 `recovery_last_at`；到期且开启时在后台创建一次，失败静默记日志，不阻断启动。
- 目录不得是源码目录、符号链接/junction 或不可写路径；备份 ZIP 不写模型/媒体本体。

### 4.3 接口与 UI

- `Api.app_state_recovery_points()`、`app_state_recovery_create()`、`app_state_recovery_settings(...)`。
- 数据与备份页：开关、目录、保留数、间隔、最近一次、恢复点列表（时间/大小/预览/恢复）。
- 所有创建/轮换/恢复都有明确确认；AI 可安全关闭。

### 4.4 验收

- `tests/test_recovery_points.py`：命名匹配、保留数、非匹配文件不动、越界/链接目录拒绝、脱敏、
  预览/恢复门禁。
- Playwright：设置保存、创建确认、轮换列表、取消零写盘。

---

## 5. 产出关联工作流

### 5.1 目标

资源库里的 ComfyUI 产出图片/视频常带 workflow/prompt 元数据。本项为单条产出匹配工作流库中的来源工作流，
只读展示相似度与依据，帮助回答「这张图是哪个工作流跑的」。

### 5.2 规则

- 只处理用户选中的单个媒体条目；`media_meta` 读取 workflow/prompt，限制元数据体积与节点数。
- 用节点 class_type 集合做包含度评分：`覆盖节点数 / 工作流节点数`，辅以模型引用名重合；
  低于阈值不展示，最高分并列时全部列出并标「不确定」。
- 工作流来源只用现有工作流库扫描缓存（5 分钟），不重新执行工作流、不联网、不读模型。
- 不写媒体库、不改标签、不写 sidecar；结论带 `unknown` 提示。

### 5.3 接口与 UI

- `Api.media_workflow_match(item_id, limit=5)` → `{ok, matches:[{path,title,score,shared,missing}], warnings}`。
- 资源详情增加「来源工作流」按钮，结果列表可跳到现有工作流分析/工作流库；无匹配时明确说明原因
  （无元数据 / 无工作流 / 低于阈值）。

### 5.4 验收

- `tests/test_media_workflow_match.py`：完全匹配、部分匹配、并列、无元数据、超限与越界、只读。
- Playwright 资源详情：按钮、空状态、跳转、AI 关闭。

---

## 6. 验收顺序

1. 先写本契约与测试夹具；每个功能先 Python 行为测试，再 UI/投影测试。
2. 按 1 → 2 → 3 → 4 → 5 实施；每步跑目标测试，最后跑全量 Python、相关 Playwright 与真扩展检查。
3. 文档收尾：`CHANGELOG.md`、本契约状态表、必要使用说明；AI 工具数保持 33。
4. 不自动提交、不推送；便携包与发布附件等用户明确指令。

## 7. English summary

v4 upgrades model-library maintenance from full rehash dedupe to an index-backed, read-only cleanup
plan; feeds verified download hashes back into the content index and adds confirmed orphan-`.part`
recycling; adds a node-pack drift baseline; adds user-controlled recovery points with retention and
an optional background interval; and links individual media outputs to source workflows using their
embedded metadata. Everything stays local, read-only until an explicit confirmation, and reuses the
existing recycle-bin and backup/restore chains. The AI contract remains at 33 tools / 21 events.
