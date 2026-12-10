# 扩展与 AI 接口同步（2026-12-10）

> 目标：桌面端新增的作业证据、资产账本与资产体检，不再只存在于 Web UI；扩展用户和外部 AI 都能读到同一份事实。
> 版本轨不变：桌面 `2.13.6`、Chrome 扩展 `2.8.4`、Firefox 扩展 `1.9.1`、固定扩展 ID/key。

## 本次已同步

### 扩展任务行「证据」

- 任务行新增只读「证据」按钮，调用本机 `download_evidence(task_id)`。
- 面板展示作业状态、尝试次数、更新时间、最终路径、SHA256（短显示、悬停全量）、校验状态、资产状态与最近 6 条事件。
- 旧桌面端、桥断开、任务不存在都在面板内如实说明；不自动重试、不删除、不移动文件。
- Chrome / Firefox 共用 `lib/evidence.js`（逐字节相同），弹层与侧栏都加载；共享清单从 7 个文件增至 8 个。
- 只读证据不进入扩展存储，不改变桥的隐私边界。

### AI 契约

- 工具数 41 → 44，事件仍为 21；API 版本仍为 1.0，新增工具描述明确要求 CFT `2.13.6+`。
- 新增：
  - `cft_download_evidence`（core/read）：单条任务/历史 ID 的作业账本、状态迁移、校验、路径与资产状态。
  - `cft_asset_audit`（core/read）：库级缺失/失败/存在未校验/未知分组和同 SHA256 多路径副本，不写盘。
  - `cft_asset_sync`（admin/write/idempotent）：显式 `confirm=true` 后把归并结果写入派生 `asset_state.json`；只写账本，不移动/删除用户文件。
- 同步修改：`ai_tools.py` 执行映射、`tests/test_ai_contract.py` / `test_ai_tools.py` / `test_ai_http.py` / `test_ai_openapi.py` / `test_ai_cli.py` 数量与行为断言、`skills/…/references/tools.md`（重新生成）、`SKILL.md`、`docs/ai-integration.md`、`docs/ai-cli-webhook.md`、`docs/ai-mcp-native.md`、`docs/ai-openapi-sse.md`。
- 工具集：core 32 / vision 5 / admin 7；profile：text 32 / vision 37 / admin 39 / all 44。

## 真实安装版验证

- 新 EXE SHA256 `e6e3c14386cb9c353f113393e9ca34a73b79c782750889e796615928d2ecf9d7`，`/api/health` 返回 `ok=true`、`window=true`、`loaded=true`，PID 28620。
- `GET /api/automation/tools?profile=all` 返回 44 个工具，包含上述 3 个新工具。
- `cft_asset_audit` 真实返回 `total=2020`、`problem_total=914`、`health=attention`。
- `cft_download_evidence` 用真实历史 ID 返回 `job.status=done`、`asset.status=verified`。
- `asset_state.json` 已由显式同步写入 2020 条；同步前 575 条备份为 `asset_state.json.bak-pre-sync-20261210`。

## 扩展侧已接上

1. **扩展内资产体检摘要**：批量标签页面板新增只读「资产体检」按钮，调用 `asset_audit(limit=1)`，只显示总数、已校验、存在未校验、缺失、失败、重复六项；不拉 900 条明细，不删除/移动文件。`/api/health.bridge.features` 不含 `asset_audit` 时按钮禁用并提示升级；旧桌面端没有 `bridge` 对象时允许尝试、失败如实提示。
2. **失败诊断建议**：共享证据渲染器新增 `diagnose`，按限流 / 鉴权 / 磁盘 / 权限 / 网络代理 / 校验不一致 / 文件缺失分类给出只读建议；任务行证据面板新增「建议」行，原始错误仍保留。
3. **协议能力发现**：`GET /api/health` 新增独立 `bridge` 对象（`protocol=1`，features `download_evidence` / `asset_audit` / `asset_sync` / `asset_state`），与 `tab_cleanup` 分开；扩展读取 feature 决定资产体检是否可用。
4. **真实失败诊断**：任务页新增第三个「下载任务」导航页与「失败诊断」按钮；调用桌面 `dl_failure_report`，直接使用下载历史里的真实错误分类（429/403/磁盘/网络/哈希等），展示计数、脱敏错误和建议，只读、不重试、不删除记录。筛选/排序持久化，搜索词不持久化。
5. **真实扩展加载回归**：已用 `CFT_EXT_REAL=1` 在临时有头 Chromium 跑通 7 项 CSP/侧栏/离线队列/徽章验收；证据渲染器与任务行按钮、资产体检按钮在文件原点 + 假桥集成测试中通过。安装版 2.13.6 + 真扩展（有头 Chromium）已实际点开真实任务证据，并读取资产体检：2020 条 / 1109 已校验 / 887 存在未校验 / 12 缺失 / 12 失败 / 3 重复。

### 资源库与 AI 摘要（第四页）

- Chrome 弹层/侧栏与 Firefox 弹层/侧栏新增「资源库」第四导航页；打开时只读调用本机 `get_scan_rows`，按最近更新时间排序，默认渲染前 100 条，搜索名称/类型/底模/触发词/路径，类型下拉过滤；显示真实数量、空态和读取失败态。
- 每行「AI 摘要」按需调用本机 `POST /api/automation/tool` 的 `cft_describe_model`（`limit_images:2`、`include_prompts:true`）；摘要过滤掉 `#N D:\...` 示例媒体路径，只展示模型名、类型、底模、触发词等元数据。请求只在本机回环桥内发生，不调用外部 LLM、不使用 Civitai API Key、不上传模型文件。
- 「打开目录」复用既有 `/api/reveal` 已登记路径校验；「C 站」只对新标签页打开 `https://` 链接。资源库不扫描、不移动、不删除文件。
- 任务页新增只读 `download_queue_stats` 摘要：活动下载、下载线程、活跃连接、自动调优文件×连接与上限；只展示，不控制队列。

## 仍未完成

6. **发布包**：本次没有改扩展版本号，也没有重打 `发布/v2.13.6/CivitaiFreeTool-ChromeExtension.zip` / Firefox ZIP；需要发布批次统一升 patch 与重建清单。
7. **Firefox 能力差异**：仍无归档、页面胶囊、`sidePanel`；证据按钮与共享 renderer 已有，但不能把 Chrome 专属能力写进 Firefox 承诺。
8. **AI 事件**：作业账本和资产账本尚未新增 SSE/webhook 事件类型（当前仍 21 事件）。如果要让 Agent 订阅“资产状态变化”，需要先定义生产者与去重/重放语义，不能只加契约条目。
9. **真实 CFT 证据深链**：已在临时有头 Chromium + 安装版 2.13.6 里点开真实任务证据，并读取真实失败诊断（154 条：131 请求过多 / 20 无权限 / 3 需登录或 Key）；发布前仍建议用正式扩展包再点一次。
10. **扩展本地化**：资源库和队列统计文案仍为简体中文，与扩展现状一致；尚未引入十语言词条目录，正式发布前需按 `docs/UI-LANGUAGE-SPEC.md` 补齐，或明确只承诺 zh-CN。
11. **资源库规模**：当前只读全量 `get_scan_rows` 后在前端筛选、最多渲染 100 条；939 条实测可用，10k 级需要服务端分页/虚拟滚动，不能把本次实现当成 100k 资源库验收。

## 验证记录

- 全量 Python：2693 passed / 3 skipped / 485 subtests。
- `node tests/test_extension_sources.cjs`：8 个共享文件字节一致。
- `node tests/test_extension_batch.cjs`：33 项通过（含权限/注入面/批量提交）。
- `node tests/test_extension_evidence.cjs`：共享 renderer、成功/失败/关闭、popup 任务行集成通过。
- `CFT_EXT_REAL=1 node tests/test_extension_real_load.cjs`：7 项通过（真 `chrome-extension://` 原点、CSP、侧栏标记、离线队列、徽章、重复注入）。
- 安装版 `/api/automation/tools?profile=all` 返回 44；`cft_asset_audit` 返回 2020/914；`cft_download_evidence` 真实历史返回 `done/verified`；`cft_asset_sync` 未确认返回 409 `need_confirm`。
- `tests/test_extension_layout.cjs`：420px 首屏、筛选抽屉/清空、筛选持久化、第三导航页、320px 侧栏通过；`tests/test_extension_evidence.cjs` 增加任务页/真实失败诊断假桥用例。
- `node tests/test_extension_library.cjs`：四个 HTML 的资源库标记、3 条假数据、搜索/类型筛选、AI 摘要请求与本地示例路径过滤、读取失败恢复、任务队列统计、320px 无横向滚动、亮/暗主题通过。
- 安装版 2.13.6 + 真扩展（有头 Chromium）资源库实读 939 个模型，默认渲染前 100；真实第一行 `cft_describe_model` 返回模型元数据，320px 无横向滚动。
- `node tests/test_content_viewport_gate.cjs`：新增「IntersectionObserver 不回告」回归；模型列表首屏与滚动后都由卡片几何位置兜底，仍只贴视口附近、远处零徽章零查询。
- 2026-12-10 修复 C 站列表状态徽章视口闸门：IntersectionObserver 不再是唯一判据，按 `getBoundingClientRect` 兜底并监听滚动/窗口缩放；解决内滚动容器或虚拟列表里可视卡片被误判为视口外、徽章不显示或被提前移除的问题。
- 安装版真实失败诊断：154 条失败（131 请求过多、20 无权限、3 需登录/Key）；仅展示前 5 条，不重试、不删除记录。
- 同步重建并安装 `CivitaiFreeToolMCP.exe`（SHA256 `9e942e47…`，`--selftest` core 32 tools）与 `CivitaiFreeToolCLI.exe`（SHA256 `df8b4bad…`，44 tools / 21 events）；旧版备份为 `.bak-pre-ai-tools-20261210`。

## 边界

- 不把路径、SHA256、Cookie、API Key 或网页正文发给扩展的无关页面；证据读取走本机回环桥，扩展只保存提交任务快照。
- 不因“有一条历史记录”就宣称文件已存在；资产状态仍以磁盘证明为准。
- 不自动重试、不自动删除、不自动移动；`asset_sync` 只更新派生账本。
