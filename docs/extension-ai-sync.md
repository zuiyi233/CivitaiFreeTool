# 扩展与 AI 接口同步（2026-12-10）

> 目标：桌面端新增的作业证据、资产账本与资产体检，不再只存在于 Web UI；扩展用户和外部 AI 都能读到同一份事实。
> 版本轨（v2.13.7 批次）：桌面 `2.13.7`、Chrome 扩展 `2.8.6`、Firefox 扩展 `1.9.3`、固定扩展 ID/key 不变。

## 2026-12-11 版本整理（2.13.7 / 2.8.6 / 1.9.3）

- 主分支已合并质量闸门分支与最新 `origin/main`（模型名对照）；本批只做版本号、发布说明与资产整理，不改变扩展 2.8.5/1.9.2 已验收的功能范围。
- Chrome `2.8.5 → 2.8.6`、Firefox `1.9.2 → 1.9.3`、桌面 `2.13.6 → 2.13.7`；固定 Chrome ID/key 与 Firefox ID 未变。
- 扩展源码仍按 `chrome-extension` 为唯一源，经 `scripts/sync_extensions.py` 同步到 Firefox；发布包由 `scripts/build_release_assets.py` 从最终提交生成。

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

### 资源库 v2、下载中心 v2 与本机选型（扩展 2.8.5 / Firefox 1.9.2）

- **C 站模型列表筛选条**：在模型列表底部显示「全部 / 未下载 / 已下载 / 有更新」计数与筛选，只给卡片加 `.cft-filtered-out` 隐藏类，不改站点 DOM 数据；状态计数只读取已有缓存，远离视口的卡片不查询、不贴徽章，滚动到附近再补查。窄屏改为换行，不把页面撑出横向滚动。
- **资源库 v2**：`get_covers` 批量封面、按最近更新/名称/大小排序、类型/排序在 `localStorage.cftExtLibraryFiltersV1` 记忆、100 条分批加载、超过 150 条后窗口化渲染（滚动只保留约 56 个模型节点与上下占位）、详情面板和触发词复制。搜索仍不持久化。
- **下载中心 v2**：任务页新增「全部暂停 / 全部继续 / 重试失败」；暂停/继续一次确认，重试失败逐个任务确认，只调用 `download_task_action`，不删除旧任务或历史。只读下载历史支持搜索、分页、加载更多、打开目录、证据与 C 站链接；任务行「历史」按文件名跳到历史，历史行「查看任务」滚回对应跟踪项，互跳不重试、不改任务。
- **本机 AI 选型助手**：资源库内按用途/风格/底模/类型对当前筛选做可解释的本地排序，最多展示 5 个候选；对前 3 个按需调用本机 `cft_describe_model`（`limit_images:0`、`include_prompts:false`）补底模家族和触发词。只走 `127.0.0.1:47531`，不调用外部 LLM、不使用 API Key、不上传模型文件；工具未应答时明确降级为本地索引排序。
- **发布轨**：Chrome `2.8.4 → 2.8.5`，Firefox `1.9.1 → 1.9.2`；固定扩展 ID/key 不变，桌面仍为 `2.13.6`。

### 资源库与 AI 摘要（第四页，v5 基线）

- Chrome 弹层/侧栏与 Firefox 弹层/侧栏新增「资源库」第四导航页；打开时只读调用本机 `get_scan_rows`，按最近更新时间排序，初始载入前 100 条，搜索名称/类型/底模/触发词/路径，类型下拉过滤；显示真实数量、空态和读取失败态。
- 每行「AI 摘要」按需调用本机 `POST /api/automation/tool` 的 `cft_describe_model`（`limit_images:2`、`include_prompts:true`）；摘要过滤掉 `#N D:\...` 示例媒体路径，只展示模型名、类型、底模、触发词等元数据。请求只在本机回环桥内发生，不调用外部 LLM、不使用 Civitai API Key、不上传模型文件。
- 「打开目录」复用既有 `/api/reveal` 已登记路径校验；「C 站」只对新标签页打开 `https://` 链接。资源库不扫描、不移动、不删除文件。
- 任务页新增只读 `download_queue_stats` 摘要：活动下载、下载线程、活跃连接、自动调优文件×连接与上限；统计只展示，暂停/继续/重试要走任务页显式确认的批量动作。

## 仍未完成

6. **发布包**：Chrome 2.8.5 / Firefox 1.9.2 的扩展 ZIP 已按源码重建并在临时 Chromium / Firefox 中真安装验收（ZIP 内 manifest 版本、固定 ID、资源库实读）；尚未替换正式 `发布/` 目录、未发 GitHub Release，不能宣称已发布。
7. **Firefox 能力差异**：仍无归档、页面胶囊、`sidePanel`；证据按钮与共享 renderer 已有，但不能把 Chrome 专属能力写进 Firefox 承诺。
8. **AI 事件**：作业账本和资产账本尚未新增 SSE/webhook 事件类型（当前仍 21 事件）。如果要让 Agent 订阅“资产状态变化”，需要先定义生产者与去重/重放语义，不能只加契约条目。
9. **真实 CFT 证据深链**：已在临时有头 Chromium + 安装版 2.13.6 里点开真实任务证据，并读取真实失败诊断（154 条：131 请求过多 / 20 无权限 / 3 需登录或 Key）；发布前仍建议用正式扩展包再点一次。
10. **扩展本地化**：资源库和队列统计文案仍为简体中文，与扩展现状一致；尚未引入十语言词条目录，正式发布前需按 `docs/UI-LANGUAGE-SPEC.md` 补齐，或明确只承诺 zh-CN。
11. **资源库规模**：当前只读全量 `get_scan_rows` 后在前端筛选；100 条分批载入，超过 150 条后窗口化渲染，939 条实测可用。10k 级仍需要服务端分页/索引，不能把本次实现当成 100k 资源库验收。

## 验证记录

- 全量 Python：2693 passed / 3 skipped / 485 subtests。
- `node tests/test_extension_sources.cjs`：8 个共享文件字节一致。
- `node tests/test_extension_batch.cjs`：33 项通过（含权限/注入面/批量提交）。
- `node tests/test_extension_evidence.cjs`：共享 renderer、成功/失败/关闭、popup 任务行集成通过。
- `CFT_EXT_REAL=1 node tests/test_extension_real_load.cjs`：7 项通过（真 `chrome-extension://` 原点、CSP、侧栏标记、离线队列、徽章、重复注入）。
- 安装版 `/api/automation/tools?profile=all` 返回 44；`cft_asset_audit` 返回 2020/914；`cft_download_evidence` 真实历史返回 `done/verified`；`cft_asset_sync` 未确认返回 409 `need_confirm`。
- `tests/test_extension_layout.cjs`：420px 首屏、筛选抽屉/清空、筛选持久化、第三导航页、320px 侧栏通过；`tests/test_extension_evidence.cjs` 增加任务页/真实失败诊断假桥用例。
- `node tests/test_extension_library.cjs`：四个 HTML 的资源库标记、3 条假数据、搜索/类型筛选、AI 摘要请求与本地示例路径过滤、读取失败恢复、任务队列统计、320px 无横向滚动、亮/暗主题通过。
- `node tests/test_extension_library_paging.cjs`：100 → 120 条加载更多与封面批读通过；`node tests/test_extension_library_virtual.cjs`：400 条时 200 条后窗口化、滚动到 Model 400、320px 无横向滚动通过。
- `node tests/test_extension_advisor.cjs`：本机选型排序、`cft_describe_model` 参数/底模家族/触发词、空结果和 320px 通过。
- `node tests/test_extension_history.cjs`：批量暂停、逐项重试确认、下载历史搜索、任务↔历史互跳、320px 通过。
- `node tests/test_content_selection_filter.cjs`：计数、只看未下载/已下载、恢复全部、320px 筛选条完整留在视口内通过。
- 安装版 2.13.6 + 真扩展（有头 Chromium）资源库实读 939 个模型，默认渲染前 100；真实第一行 `cft_describe_model` 返回模型元数据，320px 无横向滚动。
- 2026-12-10 真扩展（有头 Chromium）实读 939 个模型，前 100 条封面按 36 个一批查询；本机选型用真实 `cft_describe_model` 对比前 3 个，最终文案为「已用本机…」；320px 无横向滚动。
- 2026-12-10 真 C 站列表页（有头 Chromium + 已安装扩展）：筛选条存在，视口附近 5 个状态徽标，滚动后筛选条与徽标仍在，页面横向溢出 0；未把 Cloudflare 验证页当成功能结果。
- 2026-12-10 ZIP 验收：Chrome `2.8.5`（36 条目、固定 key）、Firefox `1.9.2`（21 条目、固定 ID）均通过真实临时安装；Chrome ZIP 弹层实读 939 个模型并完成真实本机选型；Firefox ZIP 弹层版本/文案/点击通过。
- `node tests/test_content_viewport_gate.cjs`：新增「IntersectionObserver 不回告」回归；模型列表首屏与滚动后都由卡片几何位置兜底，仍只贴视口附近、远处零徽章零查询。
- 2026-12-10 修复 C 站列表状态徽章视口闸门：IntersectionObserver 不再是唯一判据，按 `getBoundingClientRect` 兜底并监听滚动/窗口缩放；解决内滚动容器或虚拟列表里可视卡片被误判为视口外、徽章不显示或被提前移除的问题。
- 安装版真实失败诊断：154 条失败（131 请求过多、20 无权限、3 需登录/Key）；仅展示前 5 条，不重试、不删除记录。
- 同步重建并安装 `CivitaiFreeToolMCP.exe`（SHA256 `9e942e47…`，`--selftest` core 32 tools）与 `CivitaiFreeToolCLI.exe`（SHA256 `df8b4bad…`，44 tools / 21 events）；旧版备份为 `.bak-pre-ai-tools-20261210`。

## 边界

- 不把路径、SHA256、Cookie、API Key 或网页正文发给扩展的无关页面；证据读取走本机回环桥，扩展只保存提交任务快照。
- 不因“有一条历史记录”就宣称文件已存在；资产状态仍以磁盘证明为准。
- 不自动重试、不自动删除、不自动移动；`asset_sync` 只更新派生账本。
