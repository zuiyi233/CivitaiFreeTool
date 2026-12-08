# 下一轮十项契约（v1）

> 维护日期：2026-12-08。承接 `docs/model-features-v10-contract.md`；编号 N1–N10 固定。
> 本轮主题：规模化、可恢复、闭环。先记录「现状 / 本轮增量 / 验收 / 边界」，再实施；未完成项不得在发布说明中宣称完成。

## 0. 共同边界

- 不写模型字节；所有校验以大小 + 新鲜 SHA256 为准。
- 删除只走回收站；跨根移动写 `storage_move_log.json`，支持按日志复核；移动前必须 dry-run。
- 网络与 ComfyUI 执行只发生在显式动作后；任何“安装/下载/提交”都要确认。
- 长任务沿用 `mm_progress` / 任务轮询结构，关闭弹窗不产生新计时器；可停则提供停止。
- 新增界面文案先有语义 key；本轮至少覆盖新界面与模型工具箱，旧七页工具栏的整体收尾仍按 `docs/LOCALIZATION-PLAN.md` 记录。
- 不覆盖用户配置、下载队列或正在运行的程序。

## N1 存储中心 2.0

- **现状**：`storage_report.walk_usage` 只被备份页调用；没有多根目录视图、Top 文件、重复浪费与低盘预警；模型跨盘迁移没有用户入口。
- **本轮增量**：
  - `storage_center.scan(roots, rows, hash_entries)`：每根目录文件数/字节/可用空间/低盘阈值、库内 Top 文件、同 SHA 重复占用、归档目录占用；有界 walk，截断如实标注。
  - `storage_center.move_plan(rows, src_root, dst_root)`：目标路径、冲突、跨盘标记；dry-run 只读。
  - `mm_storage` RPC：`scan` / `move_plan` / `move_apply`（确认后逐个大文件移动，失败即停并写日志）。
  - 模型页「存储中心」弹窗：根目录表、Top 文件、重复浪费、低盘提示、迁移计划与执行。
- **验收**：单元覆盖低盘边界、重复统计、越界/同根/目标已存在拒绝；移动后大小一致、侧车成组、日志可查；1000 文件扫描不读内容。
- **边界**：不做后台常驻监控；不做压缩/转码。

## N2 下载调度中心

- **现状**：有并发上限与自动重试；没有限速、下载时段、队列模板。
- **本轮增量**：
  - `download_schedule.py`：`parse_window("00:00-08:00")`、跨午夜窗口、`RateLimiter`（令牌桶，可注入时钟/睡眠）。
  - 下载器接入：分块读取与分段连接共用限速；`_worker` 在时段外不领取新任务（在途任务继续）。
  - 配置：`download_rate_limit_kb`（0=不限）、`download_schedule`（空=不限）、`download_schedule_enabled`；设置页字段与帮助文案。
  - 下载页状态行显示“限速 / 时段 / 当前是否可启动”。
- **验收**：窗口解析与限速单测（假时钟）；下载循环按配置限速；时段外队列保持 pending、不误报错误；恢复窗口后自动继续。
- **边界**：不做按任务单独限速；不做定时关机。

## N3 大库规模化

- **现状**：模型搜索在前端对 `state.models` 过滤；万级库首屏与搜索都靠 JSON 缓存。
- **本轮增量**：
  - `model_index.py`：SQLite（FTS5 可用则启用）模型索引，字段 path/name/civitai_name/base/type/author/folder/tags/model_id/version_id/size/mtime/risk；增量 upsert + 删除缺失。
  - RPC `model_index_rebuild` / `model_index_search` / `model_index_stats`；搜索支持关键词 + 类型/底模/作者/文件夹过滤与分页。
  - 全局检索的模型组在索引可用时改走索引（失败回退现有路径）。
  - 工具箱「索引」页：状态、重建、搜索预览。
- **验收**：2 万条合成数据重建 + 查询在宽松预算内；增量更新只改变化行；FTS 不可用时降级 LIKE 且行为一致。
- **边界**：本轮不做前端虚拟列表；分页仍沿用既有分页设置。

## N4 模型档案（provenance）

- **现状**：`model_usage` 有引用样本，但模型↔媒体↔工作流没有一条可跳转的档案。
- **本轮增量**：
  - `model_dossier.build(path, rows, usage, workflows, index)`：模型信息、风险、谱系版本、最近使用、媒体样本、工作流样本、缺失依赖、模型包条目。
  - RPC `model_dossier(path)`；模型右键「查看模型档案」+ 弹窗；媒体/工作流样本可跳到对应页面。
- **验收**：缺字段不抛错；无引用时明确说明；样本上限 20；不读图片正文。
- **边界**：不做跨设备档案；不做图数据库。

## N5 Comfy 环境修复向导

- **现状**：环境锁只读对比；依赖面板只给链接。
- **本轮增量**：
  - `comfy_repair.plan(prepare)`：从准备计划生成修复步骤——缺节点包（repo/版本 + 可复制安装命令）、缺模型（现有下载依赖条目）、路径/权限问题；只读。
  - RPC `comfy_repair_plan(path)`；工作流页「修复计划」按钮 + 弹窗，支持复制命令、打开依赖面板。
- **验收**：无缺失时返回“已就绪”；命令不含密钥/本机用户名；不自动执行安装。
- **边界**：不代跑 pip/git；不修改 ComfyUI 安装。

## N6 工作流试跑对照台

- **现状**：工作流只分析不执行；`cft_comfy_lora_run` 是 MOSS 专用 AI 工具。
- **本轮增量**：
  - `workflow_trial.build_graph()`：标准 checkpoint txt2img 图（CheckpointLoaderSimple/LoraLoader/CLIPTextEncode/KSampler/EmptyLatentImage/VAEDecode/SaveImage）。
  - `workflow_trial` 提交两组参数（seed/steps/LoRA 权重）到本机 ComfyUI，轮询 `/history`，把输出图取回保存到应用数据 `trial_runs/<id>/`，记录参数 JSON。
  - RPC `trial_start` / `trial_status` / `trial_cancel`；模型页「对照试跑」弹窗。
- **验收**：Comfy 不可用时返回明确错误且不排队；A/B 参数写入记录；轮询可取消；单元测试覆盖图构造与错误分支（网络用假 HTTP）。
- **边界**：不支持任意工作流图编辑；不自动安装节点。

## N7 扩展侧栏 2.0

- **现状**：Chrome 已有 side_panel 并复用 popup；Firefox 没有侧栏；侧栏不显示“本地版本差异”。
- **本轮增量**：
  - Firefox `sidebar_action`（复用 popup.html，窄宽度适配）。
  - 侧栏当前页增加“本地版本 / 更新 / 未下载”三态与最近检查时间（复用 `/api/model/status`）。
  - 两浏览器 manifest 契约测试。
- **验收**：manifest 字段合法；侧栏窄宽无横向滚动；状态文案不把未知说成未下载。
- **边界**：不读取网页正文；不做登录态托管。

## N8 自动化规则 UI

- **现状**：有外部 automation API/webhook，没有用户可配规则。
- **本轮增量**：
  - `automation_rules.py`：`{"version":1,"rules":[{name,on,when,then,enabled}]}`；事件 `download.completed` / `scan.finished`；动作 `enrich` / `archive` / `notify`；校验、干跑、审计日志。
  - 下载完成事件接入；规则命中后异步执行，失败写审计，绝不阻塞下载回调。
  - 工具箱「自动化」页：编辑/保存/干跑/启停/审计。
- **验收**：非法规则整份拒绝；干跑不执行；归档仍走归档清单；事件重复触发有幂等键。
- **边界**：不执行任意脚本；不开放外网 webhook 模板。

## N9 AI/MCP 工具面 2.0

- **现状**：37 个工具；模型工具箱、存储中心、档案没有暴露。
- **本轮增量**：
  - 新工具：`cft_model_toolbox`（只读计划，支持 enrich-targets/risk/conflicts/lineage/cold/compat/pack/compare/rules-plan）、`cft_model_toolbox_apply`（confirm 后执行允许的动作）、`cft_storage_center`（只读）、`cft_model_dossier`（只读）。
  - 工具描述与输入 schema 写入契约，同步技能文档；写操作必须 `confirm=true`。
- **验收**：`ai_contract` 契约测试；只读工具无写盘；apply 未确认返回 need_confirm；不在返回里泄露本机路径以外的敏感信息。
- **边界**：不新增后台代理；不把 UI 专用状态塞进工具返回。

## N10 本地化与无障碍收尾

- **现状**：10 locale 基建在；新工具箱/存储/档案/自动化/试跑仍为中文；键盘焦点与高缩放仍有缺口。
- **本轮增量**：
  - 新增界面统一走 `CFTI18n` 语义 key，补齐 10 locale 词条（台湾独立用词）。
  - 工具箱与新增弹窗：方向键切换标签、Escape 关闭、焦点返回、`aria-selected`；验证 125%/150% 缩放与窄窗。
  - 旧七页工具栏仍未全量覆盖的部分继续记录在 `docs/LOCALIZATION-PLAN.md`，不冒充完成。
- **验收**：`test_i18n_catalog` 十语言 key 一致；CJS 键盘/窄窗测试；不翻译模型名、标签、路径。
- **边界**：本轮不声称“全量多语言版”；旧工具栏按计划后续迁移。

## 11. 实施批次

- **批次 A（P0）**：N1 存储中心、N2 下载调度、N3 模型索引；后端 + RPC + 测试 + 最小 UI。
- **批次 B**：N4 档案、N5 修复向导、N8 自动化规则。
- **批次 C**：N6 试跑、N7 扩展侧栏、N9 AI 工具、N10 本地化收尾。

每批完成条件：全量 `pytest tests test_browser_bridge.py -q`、`symbol-map --verify`、涉及界面时 CJS 冒烟。起点工作区 `67b2a08`（干净）。

## 12. 实施状态（2026-12-08）

- 批次 A：已完成。`download_schedule` / `storage_center` / `model_index`，下载限速与时段、跨盘迁移、索引进 `global_search`，RPC 与存储中心 UI；测试见 `tests/test_next_iteration_foundation.py`、`test_next_iteration_api.py`、`test_storage_center_ui.cjs`。
- 批次 B：已完成。`model_dossier` / `comfy_repair` / `automation_rules` 已接 RPC 与界面；下载完成与扫描完成事件触发规则，事件幂等键为 `(event, path, mtime)`，执行结果写 `automation_audit.json`；归档仍走可恢复清单。
- 批次 C：N6 `workflow_trial` + `trial_start/status/cancel/runs/image` + 模型页弹窗；N7 Chrome `side_panel` 与 Firefox `sidebar_action` 共用侧栏页，当前页显示本地版本/更新/未下载与检查时间，未知不落成未下载；N9 新增 `cft_model_toolbox`、`cft_model_toolbox_apply`（confirm 闸门）、`cft_storage_center`（只读）、`cft_model_dossier`，工具表 37 → 41，技能文档同步；N10 新界面 179 个词条 × 10 语言、方向键/Escape/焦点返回、窄窗与 125%/150% 缩放。
- 验证：全量 `pytest tests test_browser_bridge.py -q`、`python scripts/symbol-map.py --verify`、新增 CJS（存储中心、档案/修复/自动化、试跑、侧栏契约、键盘/缩放）均通过。
- 未覆盖：跨盘 `shutil.move` 仅单测同盘路径；限速/时段未做真实下载端到端；旧七页工具栏仍按 `docs/LOCALIZATION-PLAN.md` 后续迁移，不宣称全量多语言。
