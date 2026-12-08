# v11 契约：方向 1–8（N1–N8）

起点 `6f2f30a`（v11 方向文档）。用户明确跳过方向 9（AI/MCP 与远程安全）与 10（本地化/打包），本轮只做 1–8。

## 0. 共同边界

- 只动本机文件与既有本地服务；不联网下载模型、不安装 ComfyUI 节点、不改模型字节。
- 破坏性操作（移动/归档/回滚）必须计划 + 二次确认，并留审计/日志。
- 新界面沿用共享组件/主题/键盘规则；新文案走 `CFTI18n` 语义 key，十语言同步。
- 每个 RPC 返回 `{ok, msg}`；长任务有进度、可取消/可恢复（按能力）。
- 每批完成：全量 `pytest tests test_browser_bridge.py -q`、`symbol-map --verify`、涉及界面时 CJS。

## N1 索引生命周期与检索一致性

- **现状**：`model_index.sync()` 已实现但未接扫描/移动；索引过期时 `global_search` 回退全量；索引分组 total 取本次返回条数。
- **本轮增量**：
  - 新增 `webui._model_index_sync(rows=None, prune=False)`：同步索引、失败只记 warning 不影响主流程。
  - 扫描完成、移动完成、归档/删除后自动同步；移动后同步内存行的新路径。
  - `global_search` 使用索引 `total`；`index_search` 透传 `total/limit/offset`。
  - `mm_storage("index_sync")` 手动同步；`status.index` 增加 `drift`（内存行数 − 索引条数）。
- **验收**：扫描后不点重建即可全局搜到新模型；移动/归档后旧路径不再命中；超过 group limit 时 total 仍为真实总数；索引失败回退且带 warning。
- **边界**：不改索引 schema；不读文件内容；不自动删除用户索引文件。

## N2 存储迁移 2.0（可恢复、可验证）

- **现状**：`move_apply` 失败即停；只按成功数量失效缓存；无预检/校验/续跑/回滚；跨盘分支缺少端到端测试。
- **本轮增量**：
  - `storage_center.move_preflight(items, dst)`：目标盘余量（默认 5% 冗余）、目标冲突、源消失一次性预检。
  - 迁移日志升级为 `storage_move_journal.json`：批次 + 每项 `planned/moving/moved/verified/failed`，每步落盘。
  - `move_apply` 执行全部勾选项（不因单项失败中断）；移动后校验目标大小，失败标记并尝试单项回滚。
  - 新 RPC `move_status` / `move_resume` / `move_rollback`：续跑未完成项、回滚已完成项；都需显式确认。
  - 移动成功后同步内存行路径与模型索引；UI 显示未完成批次与“继续/回滚”。
- **验收**：真实跨卷分支（mock 不同 drive + `shutil.move`）成功并可回滚；中途失败保留已完成项；续跑不重复移动；余量不足整单拒绝；日志可导出。
- **边界**：只动模型主文件与已知侧车；回滚目标冲突时整项拒绝并留原因；不自动删除源文件。

## N3 下载调度闭环

- **现状**：限速与时段有单测，但 UI 只显示配置文本；无下一次窗口时间/倒计时；队列无 ETA。
- **本轮增量**：
  - `download_schedule.next_open_at()` / `schedule_state()`：支持跨午夜，返回 `allowed/next_open_at/seconds_until_open`。
  - `_storage_status` 与下载页使用同一状态；下载页 30s 刷新倒计时。
  - 任务列表返回 `eta_s`（剩余字节/速度），UI 在速度列显示 ETA。
  - 限速令牌桶保持全局限流；新增真实时钟的吞吐测试与跨午夜/边界单测。
- **验收**：22:00–06:00 跨午夜在 05:59/06:00/21:59 判定正确；限速 512KB/s 实测 2 秒误差 ≤ 25%（含启动抖动）；窗口外新任务等待、已开始任务不中断；ETA 在速度为 0 时不显示假数字。
- **边界**：不做代理池；不改变服务端限流；用户可在桌面端手动覆盖时段（本轮不加自动覆盖）。

## N4 统一作业中心

- **现状**：`mm_progress`、扫描状态、试跑状态、自动化审计各一套；页面关闭即丢；失败只能翻日志。
- **本轮增量**：
  - `job_store.py`：`jobs.json`（最近 200 条）+ 原子写；字段 `id/kind/label/status/total/done/message/error/created_at/finished_at/meta`；状态 `running/done/failed/cancelled/interrupted`。
  - 接入扫描、存储统计、迁移、补全、试跑五类长任务；启动时把上次 `running` 标 `interrupted`。
  - RPC `jobs_list/job_get/job_cancel/job_retry`；取消走现有 cancel 事件/停止位；重试仅开放扫描与存储统计。
  - 顶部“作业”按钮 + 弹窗：进度、取消、重试、清空已结束；105% 缩放与窄窗可用。
- **验收**：关闭再开页面任务记录还在；取消后任务不再写结果；重试生成新 job；失败/中断文案明确；不替代下载队列。
- **边界**：不持久化大结果；不自动重试失败任务；不把模型路径以外的敏感信息写入 jobs。

## N5 Comfy 修复会话 + 试跑矩阵

- **现状**：修复只读计划；试跑固定 A/B；无处理状态与历史矩阵。
- **本轮增量**：
  - `comfy_repair` 步骤补稳定 `id`；`repair_sessions.json` 记录每个工作流每步 `done/skipped`；RPC `repair_session_get/set/clear`；UI 勾选并持久化。
  - `workflow_trial` 支持 `variants`（2–6 组，`seed/steps/cfg/lora_strength`），缺省 A/B；记录 `variants` 与每组图片；UI “组数 2–4” 在 A/B 之间插值 LoRA 权重。
  - 新 `trial_runs/<id>/trial.json` 含 `variants`；UI 渲染 N 列对照网格；历史列表可回看。
- **验收**：修复勾选重开保留；矩阵每组参数与图片一一对应；取消在提交前/轮询中都能停；Comfy 不可用立即失败。
- **边界**：不做任意工作流编辑；不自动安装；不伪造真实 Comfy 结果。

## N6 模型档案与库健康 2.0

- **现状**：档案有谱系/画像/风险/缺件，但无哈希、来源校验、重复组、导出。
- **本轮增量**：
  - 档案并入内容索引的 `sha256/original_sha256`、最后校验、重复组、同模型多版本总占用。
  - `model_dossier.export(path, rows, usage, format)` 生成 JSON/Markdown（不含密钥）；RPC `model_dossier_export` 返回文本供复制/保存。
  - UI 档案显示哈希（短）、重复组、总占用；新增“复制 JSON / 复制 Markdown”。
- **验收**：未校验明确显示“未校验”而非空哈希；重复组与查重一致；导出往返可读；不翻译模型原始字段。
- **边界**：不写模型字节；导出只返回文本，不自动落盘覆盖。

## N7 扩展侧栏与页面内状态 3.0

- **现状**：侧栏契约/样式已验，真实 Firefox 未装；页面内已有状态 chip，但与侧栏状态/时间口径未统一。
- **本轮增量**：
  - 页面 chip 与侧栏共用 `lib/model-status` 的最新/离线/时间口径；unknown 不落成未下载。
  - 侧栏在窄宽（≤320px）隐藏非必要列、无横向滚动；`aria-live` 状态。
  - `test_extension_real_load.cjs` 覆盖 sidepanel.html/sidepanel.js（真实加载未打包扩展）；Firefox 侧栏给出可执行的手工 smoke 命令与 manifest 校验。
  - 页面 chip 点击打开侧栏（Chrome/Firefox 各自 API），失败保留弹层提示。
- **验收**：真实 Chrome 未打包扩展加载侧栏无 CSP/JS 错误；Firefox manifest 字段合法且侧栏页可加载；状态四态与后端一致。
- **边界**：不读网页正文/Cookie/Key；不托管登录态；不改 C 站业务 DOM 结构。

## N8 自动化规则 2.0

- **现状**：两个事件、三个动作、无条件排序/导入导出/失败通知。
- **本轮增量**：
  - 事件：`download.completed/download.failed/scan.finished/trial.done/move.done`；条件补 `author/tag/hash/min_free_gb`。
  - 动作：`enrich/archive/notify/move_to`（move_to 需在模型根内且确认链）；规则按数组顺序，命中即停（每事件）。
  - 规则导入/导出 JSON；执行结果写通知中心（复用审计，新增 `notification_store` 轻量视图或 `mm_automation("notifications")`）。
  - 干跑支持传历史事件样本；非法规则整份拒绝。
- **验收**：事件/动作/条件非法拒绝；move_to 越界拒绝；导入导出往返；通知中心只读、不泄漏密钥；幂等键仍生效。
- **边界**：不执行脚本；不开放公网 webhook；notify 只写本地通知。

## 实施批次

- **批次 A（P0）**：N1 索引、N2 迁移、N3 调度。
- **批次 B（P1）**：N4 作业中心、N5 修复/试跑、N6 档案、N7 侧栏。
- **批次 C（P2）**：N8 自动化 2.0。

每批提交前跑全量 pytest、符号地图、相关 CJS；新增按钮/文案同时补语义 key 与十语言。
