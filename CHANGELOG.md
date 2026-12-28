# CivitaiFreeTool 更新日志（v1.5.1 → v2.17.0）

> **上游同步说明（2026-11-29）**：已吸收官方 v3.0.10–v3.0.29 的兼容改进，包括查重页异步生命周期、独立模型详情与分享、翻译协议扩展、提示词解析修复、响应式瀑布流与渲染缓存、封面磁盘缓存、后台降占用、官网与更新检测降级等；本地参考图库、资源库、ComfyUI 工作流/运行状态、模型处置标记、扩展状态与归档能力均保留。
>
> 本次版本轨：桌面 2 系列（当前 2.17.0），Chrome 2.11.1 / Firefox 1.9.3，固定扩展 ID/key 不变；继续由六附件脚本生成资产，扩展 ZIP 不带版本号，只发布到 `zuiyi233/CivitaiFreeTool`。不采用上游 3.0.29 版本号，也不把上游三形态清单设为默认；`CivitaiFreeToolWeb-onedir.spec` 仅保留为可选启动速度实验。上游逐版说明见 `docs/releases/v3.0.10.md` 至 `docs/releases/v3.0.29.md`。

## v2.17.0：按作者批量导入参考图（2026-12-28）

> 桌面端 2.16.3 → 2.17.0；Chrome 扩展保持 2.11.1、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。升级前请退出旧版桌面程序并替换 EXE；不改变模型文件、配置、任务与历史。

- **按作者批量导入参考图**：参考图导入弹层新增「按作者批量导入」区块，支持 C 站作者主页链接（`civitai.com` / `civitai.red` 的 `/user/<name>`）、`@用户名` 或裸用户名；分页调用 `/api/v1/images`（`limit=200`、`sort=Newest`、`period=AllTime`、`type=image`、`withMeta=true`、`nsfw=X`、`browsingLevel=31`、cursor 翻页），只导入图片、不导入视频；NSFW 过滤提供「包含 NSFW（全部）/ 仅安全（隐藏 R+）」；`max_count` 只计新保存张数（0 = 全部），已入库图片跳过；每张图复用参考图库三级目录、sidecar 与 sqlite 登记，`extra_json` 记 `pageUrl` 与 `import:"author"`；下载/登记失败清理半成品并记入 `failures`（最多 20 条）与 `last_error`；参考图目录不可写或磁盘剩余 < 200MB 拒绝启动，弹层显示参考图目录所在磁盘剩余空间。
- **后台作业与恢复**：导入作为作业中心长任务（kind `reference_import`，资源 `reference_import` 串行排队），同一时间只允许一个导入任务；支持停止（当前下载完成后停）与取消；重启后 `job_restart` 按上次 `username/collection/nsfw/max_count` 重放，已入库图片跳过；`job_store.resume_info` 返回 replay 说明。
- **NSFW 位值修正**：`reference_library.nsfw_bits` 优先 `browsingLevel` 整数，其次 `nsfwLevel` 整数或字符串（None/PG=1、Soft/PG13=2、Mature/R=4、X=8、XX/XXX=16）；修复旧实现把字符串 `nsfwLevel` 吞成 0 导致 `nsfw=hide` 挡不住的问题；单图保存与批量导入共用同一口径；`has_generation_meta` 统一判定 `meta` 是否有可用生成参数。
- **HTTP 端点**：新增 `POST /api/reference/import-user`、`GET /api/reference/import-user/state?jobId=`、`POST /api/reference/import-user/cancel`（桥 `_REFERENCE_ENDPOINTS` 分发）；契约 `docs/reference-library-contract.md` 更新为 11 个端点并新增 5.2 节。
- **界面与本地化**：导入弹层标题改为「导入参考图」，新增作者导入区块（输入框、NSFW 下拉、最多张数、磁盘剩余提示、开始/停止按钮、状态行）；新增 `reference.importDialog.title`、`reference.importAuthor.*` 与 `jobs.kind.referenceImport` 共 35 个 key，10 语言词条与占位符一致；`web/jobs-center.js` 增加 `reference_import` 标签；本地化门禁 0 新增。
- **测试与发布**：新增 `tests/test_reference_import.py`（17 例：作者链接解析、NSFW 位值/过滤、生成参数判定、分页/跳过/上限/失败清理/取消/API 错误映射）；`tests/test_reference_bridge.py` 新增 1 个桥分发用例与 4 个真实链路用例（共 35 例）；`tests/test_reference_page.cjs` 新增作者导入全链路用例（36 例）；`tests/test_job_recovery_api.py` 新增 `reference_import` 重放与 `resume_info` 用例；i18n 10 语言 × 1204 key；本地化门禁与符号地图通过；全量 pytest（排除当时缺少 `test_templates` 的 `tests/test_plugin_testrun.py`）3072 passed / 4 skipped；该文件为既有问题，随后插件 v0.13.0 已补交 `testrun_templates.py`，合并后的 main 在 GitHub Actions `python (windows, full)` 3132 passed；真实 API 小样本（6vidit9，3 张）导入临时目录验证通过；桌面端版本同步 2.17.0，重新构建并替换本机桌面 EXE，六个附件由 `scripts/build_release_assets.py` 从干净提交生成。

## 插件 0.11.0 / 0.6.0：Gallery 预览 · 参考图库用例 · 付费提示 · output 元数据（2026-12-28）

> 桌面端仍为 2.16.3；本批只改 ComfyUI 插件（`comfyui_plugins/`），替换 `custom_nodes` 后重启 ComfyUI 生效。
> 插件不走桌面 EXE 内置，六附件与 2.16.3 Release 不需要重发。

- **cft-lora-picker 0.11.0**
  - 社区 Gallery 精选进预览条：`<主干>_gallery_NNN.jpg` 按 `<主干>_gallery.json` 清单顺序接进预览条（排在本地封面 / 示例帧 / `.images/` 之后，视频跳过），信息 tab 显示「社区精选 N 张」；清单缺失时退回 glob。
  - 参考图库用例（提示词 tab，原「二期联动」占位落地）：新增 `GET /cft/refcases`（经桌面端 `reference_items` 按该 LoRA 名称 / 别名筛出参与生成的收藏图与当时的 prompt）与 `GET /cft/refthumb`（参考图缩略图代理）；卡片点一下复制提示词、「✚ 插入草稿」追加进提示词草稿；桌面端离线 / 无匹配都显式说明。
  - 付费 / 限时解锁提示：缺失模型加入下载时，桌面端回 `paid:true, kind, deadline` 的条目显示「限时解锁 · 约 N 天后免费（日期）」/「付费（永久买断，未解锁）」/「模型当前不可下载」；下载队列里的同类条目同样落这句说明。
  - 并入 0.10.0 之后的修复：翻译接受桌面端部分失败结果（`failed` / `failed_indexes`）、长文本按 4000 字分块（≤20 块）；快照新增 `at_ns` 单调递增排序键。
- **cft-image-picker 0.6.0**
  - output 生成图元数据：新增 `GET /cftimg/output_meta`，读 PNG 文本块 `prompt` 图（ComfyUI API 格式）——详情侧栏展示提示词 / 负面提示词（点复制、可译）、生成参数（sampler / 步数 / CFG / seed）与生成用 LoRA 列表，支持「⇩ 把 LoRA 塞进工作流堆栈」；尺寸取图片实际宽高；非 PNG / 无文本块只显示基础信息。
  - 来源标签修正：output 源详情侧栏显示「output 生成图」（此前误显示为 input 目录）。
  - 并入 0.5.0 之后的修复：翻译接受部分失败结果、长文本分块。
- **测试**：`tests/test_plugin_routes.py` 新增 `/cft/refcases`、`/cft/refthumb`、`/cftimg/output_meta` 用例；`tests/test_plugin_lora_alias.py` 新增 Gallery 预览（清单顺序 / 跳过视频 / 无清单 glob）用例；`tests/test_plugin_extras.py` 新增队列付费提示用例；`tests/test_plugin_image_output.py` 新增 `read_meta`（SamplerCustom + `prompt` 字段 + 无文本块）用例；`tests/test_plugin_health_logic.cjs` 新增 `paidNote` 断言；`tests/plugin_harness` 补 `/cft/refcases`、`/cft/refthumb`、`/cftimg/output_meta` 桩并跑通。

## v2.16.3：待确认卡片区分限时解锁与永久付费（2026-12-28）

> 桌面端 2.16.2 → 2.16.3；Chrome 扩展保持 2.11.1、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。升级前请退出旧版桌面程序并替换 EXE；不改变模型文件、配置、任务与历史。

- **待确认卡片区分付费类型**：`tab_pending_list` 的评估摘要新增 `paid_kind`（`paid_permanent` / `early_access` / `unavailable`）与 `paid_deadline`（epoch 秒，来自 `earlyAccessDeadline` / `earlyAccessEndsAt` / `paidAccess.endsAt`）；待确认卡片对限时解锁的模型显示「限时解锁 · 约 N 天后免费」，永久付费显示「付费（永久）」，不可下载显示「不可下载」。
- **测试与发布**：`tests/test_related_api.py` 新增待确认摘要携带付费类型与截止时间用例；`tests/test_related_models_ui.cjs` 断言限时解锁徽章；i18n 10 语言 × 1169 key；全量 pytest 通过；桌面端版本同步 2.16.3，重新构建并替换本机桌面 EXE，六个附件由 `scripts/build_release_assets.py` 从干净提交生成。

## v2.16.2：续传再均衡补齐（2026-12-28）

> 桌面端 2.16.1 → 2.16.2；Chrome 扩展保持 2.11.1、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。升级前请退出旧版桌面程序并替换 EXE；不改变模型文件、配置、任务与历史。

- **续传再均衡补齐**：2.16.1 的再均衡把已完成分段计入连接上限，尾部只剩少量分段时不会继续切分；2.16.2 改为按未完成分段数计算（上限 `download_connections_per_file`，总分段数上限 64），续传时即使只剩 1–4 个分段也会把剩余字节重新均分到满连接。
- **测试**：`tests/test_download_segmented.py` 新增「尾部只剩 4 个分段时再均衡到 16 个连接」用例；全量 pytest 通过；桌面端版本同步 2.16.2，重新构建并替换本机桌面 EXE，六个附件由 `scripts/build_release_assets.py` 从干净提交生成。

## v2.16.1：续传分段再均衡 · 下载完整性（2026-12-28）

> 桌面端 2.16.0 → 2.16.1；Chrome 扩展保持 2.11.1、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。升级前请退出旧版桌面程序并替换 EXE；不改变模型文件、配置、任务与历史。

- **续传分段再均衡**：分段下载进入尾部（只剩 1–2 个分段连接）时速度会掉到单连接水平。现在每次进入分段下载（含暂停后继续、失败重试、重启后续传）都会把未完成分段的剩余字节按比例重新均分成更多段，直到用满 `download_connections_per_file`（每段至少 8 MB）；已下载的字节留在原分段文件里成为新分段的第一段，不重下、不丢字节；重排或写 `.part.meta` 失败时回滚到原分段布局，保持原计划不动。
- **完整性**：合并后的文件仍按期望 SHA256 校验（C 站元数据提供），校验不通过绝不改名为最终文件；分段重排只改分段边界，不改字节，校验口径不变。
- **测试与发布**：`tests/test_download_segmented.py` 新增 4 项（续传再均衡到更多连接、只切未完成分段且保留已下字节、剩余不足 8 MB 不切、meta 写失败回滚）；全量 pytest 通过；桌面端版本同步 2.16.1，重新构建并替换本机桌面 EXE，六个附件由 `scripts/build_release_assets.py` 从干净提交生成。

## v2.16.0：社区 Gallery 精选归档 · 按类型覆盖落点目录（2026-12-28）

> 桌面端 2.15.0 → 2.16.0；Chrome 扩展保持 2.11.1、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。升级前请退出旧版桌面程序并替换 EXE；不改变模型文件、配置、任务与历史。

- **社区 Gallery 精选归档**：下载完成后自动抓取该模型的社区 Gallery（tRPC `image.getInfinite`，按点赞排序 `Most Reactions` / `AllTime`，`browsingLevel=31` 全部 NSFW 放行）：按点赞顺序取前 20 个不同作者，每个作者在该模型/版本下取前 10 条，图片 + 视频都取；落盘到模型同窝 `<主干>_gallery_001.jpg` / `<主干>_gallery_001.mp4` …，并写 `<主干>_gallery.json` 清单（作者顺序、每条的作者 / 点赞 / 页面链接 / 类型 / 尺寸 / NSFW / 落盘文件 / 状态 / 失败原因）。无 Key、无模型 ID、接口失败、单条下载失败只写 `error.log` 与清单状态，绝不影响下载任务；已存在文件跳过（幂等）；原图超过 `image_max_mb` 回退显示档；视频受 `video_max_mb` 与磁盘余量闸约束；`repair` 重跑收尾时同步执行。新增设置 `archive_gallery`（默认开）、`gallery_top_authors`（20）、`gallery_per_author`（10）、`gallery_include_videos`（是）、`gallery_nsfw_all`（是）；下载收尾阶段表新增 `gallery`。
- **按类型覆盖落点目录（`route_type_dirs`）**：新增配置 `route_type_dirs`（JSON 对象，如 `{"loras": "E:\\loras"}`）：开启「按类型自动分流」后，列出的类型直接落进指定目录（仍按模型分组 / 一文件一目录），其余类型继续用 ComfyUI 模型根目录；覆盖目录并入模型管理扫描范围；指定目录必须已存在且可写，否则该类型不分流（绝不悄悄落回旧目录）；归属守卫、多文件空间预算探测与自动化落点预测同步使用覆盖目录。设置页新增「按类型覆盖落点目录（JSON）」字段（10 语言 i18n），自动化配置白名单与 schema 同步。
- **测试与发布**：新增 `tests/test_gallery_archive.py`（21 项）；`tests/test_download_routing.py` 新增 5 项 `route_type_dirs` 用例；`tests/test_postprocess_visibility.py` 阶段表更新；i18n 10 语言 × 1166 key；本地化门禁与符号地图通过；全量 pytest 通过；桌面端版本同步 2.16.0，重新构建并替换本机桌面 EXE，六个附件由 `scripts/build_release_assets.py` 从干净提交生成。

## v2.15.0：新标签页待确认 · 扩展收集模式（2026-12-27）

> 桌面端 2.14.3 → 2.15.0；Chrome 扩展 2.11.0 → 2.11.1（合并 2.11.0 列表工作台并新增收集模式）、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。升级前请退出旧版桌面程序并替换 EXE；不改变模型文件、配置、任务与历史。

- **新标签页待确认**：扩展上报的新模型标签页只进入模型目录页顶部的「新标签页待确认」卡片（模型名、类型、底模、版本、大小、是否已下载/可下载），默认不自动下载；勾选后「下载选中」按新版本规则入队，「忽略选中」/「全部忽略」不再提示；付费/未解锁与无法读取的条目不可勾选。首次索引只建立基线；队列持久化到 `tab_pending.json`（已加入状态文件清单与迁移白名单）。
- **自动下载开关（默认关闭）**：设置里新增「自动下载新开的模型标签页」，可叠加底模白名单、仅关注作者、停留秒数、未下载过滤；另有「自动关闭已下载模型的新标签页」（默认关闭），只关闭有资产证明的标签页并沿用置顶/当前/发声/最后一页安全阀。
- **扩展收集模式**：批量页新增「开始收集 → 浏览 → 完成收集并提交」；开始时已打开与收集期间新开的模型标签页都进入会话（只记录 URL/标题/模型 ID，不含 token），完成时整体 POST `/api/ext/tabs/collect` 按新版本规则评估并入队并标记已见；收集期间索引带 `collecting: true`，桌面端跳过待确认观察；取消收集清空会话且不提交，离线提交失败保留会话。
- **测试与发布**：新增 `tests/test_tab_pending.py`（7 项）与 `tests/test_extension_collect.cjs`（9 项）；`tests/test_related_api.py` 新增 9 项待确认/收集用例，`test_browser_bridge.py` 新增 4 项桥用例，`tests/test_related_models_ui.cjs` 新增待确认卡片与设置项用例（24 项通过）；i18n 10 语言 × 1164 key；全量 pytest、本地化门禁与符号地图通过；桌面端版本同步 2.15.0，重新构建并替换本机桌面 EXE，六个附件由 `scripts/build_release_assets.py` 从干净提交生成。

## v2.14.3：付费闸最新版判定与版本规则对齐（2026-12-27）

> 桌面端 2.14.2 → 2.14.3；Chrome 扩展 2.11.0 → 2.11.1（合并 2.11.0 列表工作台并新增收集模式）、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。升级前请退出旧版桌面程序并替换 EXE；不改变模型文件、配置、任务与历史。

- **付费闸最新版判定**：`_paid_access_info` 的模型级 `hasActivePaidAccess` 判定改为按发布时间取最新版（与 `related_models._is_paid` 一致），不再依赖接口返回顺序；接口把免费版排在付费新版前面时，免费版不再被误拦（实测 2 个模型因此可正常入队）。
- **测试与发布**：`tests/test_download_paid_gate.py` 新增「免费版排在付费新版前仍放行」与「时间最新版受模型级付费信号拦截」用例；相关测试与全量 pytest 通过；桌面端版本同步 2.14.3，重新构建并替换本机桌面 EXE，六个附件由 `scripts/build_release_assets.py` 从干净提交生成。

## v2.14.2：模型级下载证明与批量评估缓存（2026-12-27）

> 桌面端 2.14.1 → 2.14.2；Chrome 扩展 2.11.0 → 2.11.1（合并 2.11.0 列表工作台并新增收集模式）、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。升级前请退出旧版桌面程序并替换 EXE；不改变模型文件、配置、任务与历史。

- **模型级下载证明**：资产账本 `status_map` 新增 `model:<modelId>:*` 通配键（桥侧 `_asset_proof_for_row` 本就按它查询）；只要该模型的任一版本已下载，打开的其他版本页或未带版本参数的模型页在 `require_downloaded` 关页闸下也能被判定为已下载。
- **批量评估缓存**：`related_evaluate` 与 `related_enqueue` 共用 120 秒模型详情缓存，批量评估后入队同一模型不再重复请求接口。
- **测试与发布**：`tests/test_asset_state.py` 新增通配证明与跨版本关页用例，`tests/test_related_api.py` 新增评估后入队只请求一次模型的用例；全量 pytest、i18n 与本地化门禁通过；桌面端版本同步 2.14.2，重新构建并替换本机桌面 EXE，六个附件由 `scripts/build_release_assets.py` 从干净提交生成。

## v2.14.1：关联发现界面细节修复（2026-12-27）

> 桌面端 2.14.0 → 2.14.1；Chrome 扩展 2.11.0 → 2.11.1（合并 2.11.0 列表工作台并新增收集模式）、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。升级前请退出旧版桌面程序并替换 EXE；不改变模型文件、配置、任务与历史。

- **取消发现按钮**：未在发现过程中时隐藏「取消发现」按钮（此前 `.btn` 的 `display` 覆盖了 `hidden` 属性，按钮一直显示）。
- **本地同大小提示**：把「本地有同大小文件」提示的容差从 1% 收紧到 0.2%（最小 0.5 KB），减少无关条目的误提示；哈希匹配与同名提示不变。
- **测试与发布**：`tests/test_related_models.py` 66 项、`tests/test_related_api.py` 15 项、`tests/test_related_models_ui.cjs` 22 项、i18n 10 语言 × 1134 key 与全量 pytest 通过；桌面端版本同步 2.14.1，重新构建并替换本机桌面 EXE，六个附件由 `scripts/build_release_assets.py` 从干净提交生成。

## v2.14.0：关联发现十项完善 · 版本选择新规则（只下最新版，付费/未解锁回退倒数第二新版）（2026-12-27）

> 桌面端 2.13.17 → 2.14.0；Chrome 扩展 2.11.0 → 2.11.1（合并 2.11.0 列表工作台并新增收集模式）、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。升级前请退出旧版桌面程序并替换 EXE；不改变模型文件、配置、任务与历史，目录数据库 `catalog.sqlite3` 自动迁移到 v2（新增新条目标记、任务 ID、关注同步状态与作者缓存表）。

- **版本选择新规则**：同一模型有大量更新时只看最新版；最新版付费/未解锁（`paidAccess`、`earlyAccessDeadline`、`hasActivePaidAccess` 按时间最新版本判断）时回退到倒数第二个最新版；不再因底模白名单、时间或下载量继续向更老版本回退——最新可下载版本不满足条件就跳过该模型；`latest_only_if_allowed` 不回退。
- **推荐资源统一评估**：推荐资源走同一套评估（本地已有 / 哈希匹配 / 付费 / 工作流落点），默认勾选只对可下载项生效。
- **合集分页与差异提示**：公开 API 与站内 tRPC 合集条目都按游标分页（最多 10 页 × 100）；合集页面显示数量与实际获取数量不一致时提示差异（可能为未发布/受限条目）。
- **异步发现进度与取消**：新增 `related_discover_start / state / cancel`，前端轮询显示阶段进度并可取消；作者作品缓存持久化到目录 `author_cache` 表（24 小时）。
- **计划逐项版本切换**：计划条目带版本下拉（标注付费 / 底模不在白名单），切换时调用 `related_evaluate` 重新评估并保留勾选状态。
- **入队选项与状态回写**：单次体积上限（`max_plan_gb`，超出先确认）、仅入队不开始（`start=false`，任务保持暂停）、任务 ID 写入决策并在任务完成/取消时回写目录状态（已下载 / 可重新入队）。
- **决策口径统一与孤立决策清理**：用户决策优先（最新版 → 模型级 → 最近一条），策略评估每个模型只保留一条；清理无主模型/版本的决策；目录统计按模型有效状态计数。
- **关注同步增量 / 未读 / 失败可见 / 自动同步**：同步只把新出现的模型标为新条目（`is_new`），关注记录保存 `last_error / last_new_count / last_checked_at`，失败在关注列表可见；「标为已读」清除新标记；可选「打开目录时自动同步关注」。
- **本地哈希匹配兜底**：内容哈希索引 `{sha256: path}` 命中即判定本地已有（`local_hash`）；未命中时按同名 / 同大小给出本地提示（不直接判定为本地已有）。
- **目录删除 / 清理 / 分页与性能**：目录检索改为一次性批量读取（消除逐模型 N+1 查询），支持服务端分页（`page / page_size`）、单条删除、清理孤立决策与 180 天未再出现的非关注条目、清空目录。
- **文案 i18n code 化 + 策略增强 + RPC 拆分**：后端提示/备注返回 `msg_code / msg_params` 与 `notes[{code, params, text}]`，前端按 10 语言词条渲染（新增 101 个 key，10 语言 × 1134 key）；策略支持 `*` 通配、模型/作者覆盖规则（`overrides`）、导入 / 导出、恢复默认；关联/目录 RPC 拆分到 `related_api.py`（`RelatedApiMixin`）。
- **测试**：`tests/test_related_models.py` 66 项、新增 `tests/test_related_api.py` 15 项、`tests/test_related_models_ui.cjs` 22 项、i18n 10 语言 × 1134 key；全量 pytest 通过。
- **发布**：桌面端版本同步 2.14.0；重新构建并替换本机桌面 EXE，六个附件由 `scripts/build_release_assets.py` 从干净提交生成，扩展 ZIP 文件名不带版本号。

## 扩展 2.11.0：模型搜索页 · 个人主页模型列表工作台（2026-12-27）

> Chrome 扩展 2.10.2 → 2.11.0；桌面端保持 2.13.17、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。解压覆盖后回到 `chrome://extensions` 点一次「重新加载」即可；不改变模型文件、配置、任务与历史。

- **模型搜索页 `/search/models` 接入列表工作台**：manifest content_scripts 新增 `search/models*`；`list-status.js` / `guard.js` / `popup.js` 识别搜索页路径。卡片状态徽章、底部筛选条、勾选篮子与弹层聚合卡全部生效；搜索词/筛选只改查询串时重扫；卡片无 `/user/` 作者链接时徽章走绝对定位兜底，模型标题取链接 `aria-label`。
- **个人主页模型列表接入**：manifest 首组注入新增 `/user/*`；`/user/<名字>/models` 与裸主页 `/user/<名字>` 同样生效，`/user/<名字>/images` 等其他标签页与 `/user/account`、`/user/settings` 等保留路径不激活；SPA 切页撤销徽章、切回恢复；共享 `lib/enrich.js` 的页面提示同步（Firefox 扩展不升版本，仅同步共享文件）。
- **「其他版本」单独计数与筛选**：搜索页按 `?modelVersionId=` 版本键查询返回 `other_version`（本机已有同模型其他版本）时不再误计为“状态未知”；弹层聚合卡与底栏新增「其他版本」计数/筛选，`unknown` 只在真未查到；下载中、付费未解锁、EA 未解锁只在提示里报数。
- **修复**：卡片 DOM 节点被站点复用给另一模型时清理旧模型徽章（`hostHasModel`），并在每次 `applyEntries` 开头清扫无主旧徽章，避免一卡两枚或张冠李戴。
- **测试与文档**：`list-status.test.cjs`、`test_content_guard.cjs`、`test_extension_batch.cjs`、`test_extension_list_workspace.cjs`、`test_model_status_ui.cjs`、`test_extension_sources.cjs`、`test_extension_sidebar_manifest.py`、`test_release_preflight.py` 同步更新；README、`docs/extension-phase2.md`、`docs/extension-model-status.md`、`docs/extension-popup-ia.md` 记录新覆盖范围与取舍。

## v2.13.17：关联发现合集加载提速与作者列表失败容错（2026-12-26）

> 桌面端 2.13.16 → 2.13.17；Chrome 扩展保持 2.10.2、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。升级前请退出旧版桌面程序并替换 EXE；不改变模型文件、配置、任务与历史。

- **合集分组加载提速**：站内 tRPC `model.getAll` 返回的合集条目不含版本与文件信息，改为优先复用已缓存的作者模型（含全部版本与文件），只对缓存里没有的条目单独请求模型详情；实测样板合集「Ars Goetia」（53 项）首次展开从约 150 秒降到约 7 秒。
- **作者列表失败容错**：作者作品列表分页请求失败时返回已取到的部分并提示「作者作品列表读取失败（网络或接口限流）」，不再让整个关联发现报错；前缀 / 标签 / 作者分组在完全取不到时给出明确错误提示。
- **测试**：`tests/test_related_models.py` 增至 46 项（新增合集条目复用作者缓存、未知条目回退单查、作者列表失败容错）；全量 pytest 与前端回归通过。
- **发布**：桌面端版本同步 2.13.17；重新构建并替换本机桌面 EXE，六个附件由 `scripts/build_release_assets.py` 从干净提交生成，扩展 ZIP 文件名不带版本号。

## v2.13.16：关联模型发现 · 底模白名单 · 推荐资源/工作流 · 本地模型目录（稍后找回）（2026-12-26）

> 桌面端 2.13.15 → 2.13.16；Chrome 扩展保持 2.10.2、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。升级前请退出旧版桌面程序并替换 EXE；不改变模型文件、配置、任务与历史，新增本地目录数据库 `catalog.sqlite3`（只存元数据与决策）。

- **关联发现面板**：下载页新增「关联发现」按钮，支持模型 / 合集 / 作者 / 图片页链接；模型页读取作者全部作品（游标分页 + 24 小时内存缓存）、合集归属与推荐资源；作者作品按名称前缀、共享标签与「作者全部作品」分组并标注置信度，分组按需懒加载。
- **合集条目回退**：公开 API `collectionId` → 站内 tRPC `model.getAll`（带 API Key）→ 同作者 + 标签/前缀启发式回退；回退时明确标注来源与置信度。
- **推荐资源默认勾选**：解析模型页 `Optional Files` / `Required Resources`，识别 VAE / 必需 / 可选；VAE 默认自动勾选，必需资源默认勾选，其他可选资源默认不勾选，可在策略设置中调整。
- **底模白名单**：默认 `Krea 2`、`Krea 2 Turbo`、`Anima`、`Anima Turbo`、`MOSS Image`、`MOSS Image Turbo`、`Qwen 2.1`、`Qwen 2.1 Turbo`、`MiniMax H3`、`MiniMax H3 Image`；支持允许 / 排除 / 不限制三种模式，可在「策略设置」编辑或从 Civitai `/enums` 拉取底模列表点选。
- **版本选择与计划**：默认选「最新且底模在白名单内」的版本，可选「仅最新版在白名单内才选」；支持最长时间、最低下载量、排除付费/抢先体验；计划面板显示逐项状态（白名单外 / 本地已有 / 付费 / 已忽略等）、已选数量与合计大小，一键按显式版本与文件加入下载队列。
- **工作流模型下载**：Workflows 类型模型（Archive zip / Workflow / Other 或 zip/json 附件）放行下载，统一落到 `<下载目标文件夹或默认下载目录>/Workflows` 子目录，不参与按类型分流。
- **本地模型目录页**：新增「模型目录」导航页，展示发现过的模型、底模、来源、本地状态与决策；支持搜索与状态/底模/来源筛选、「加入队列」「稍后找回」「忽略」「恢复」「找替代」「打开模型页」；可关注合集/前缀系列/标签系列/作者，「同步关注」拉取新条目，「重新评估」按当前白名单与本地模型离线重算（不覆盖用户决策）。
- **多语言与验证**：10 语言新增 154 个 `related.*` / `catalog.*` / `nav.catalog` 文案并通过 i18n 目录/占位符/台湾用语校验；新增 `tests/test_related_models.py`（41 项）与 `tests/test_related_models_ui.cjs`（15 项），亮/暗两主题、125% 缩放与 760px 窄窗截图验收；全量 pytest 与前端回归通过。
- **发布**：桌面端版本同步 2.13.16；重新构建并替换本机桌面 EXE，六个附件由 `scripts/build_release_assets.py` 从干净提交生成，扩展 ZIP 文件名不带版本号。

## v2.13.15：通用直链下载 · 新建下载/抓取链接/剪贴板监控 · 完成后动作与扩展接管浏览器下载（Chrome 2.10.2）（2026-12-23）

> 桌面端 2.13.14 → 2.13.15；Chrome 扩展 2.10.1 → 2.10.2、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。升级前请退出旧版桌面程序并替换 EXE，Chrome 扩展覆盖解压后点一次「重新加载」；不改变模型文件、配置、任务与历史。

- **通用 HTTP(S) 直链下载**：批量下载页不再只认 Civitai/HuggingFace，任意 HTTP(S) 直链自动按直链下载，不要求 Civitai API Key。入队前探测文件名/大小/是否支持 Range；默认按扩展名分类到 `Video/Audio/Images/Documents/Programs/Archives/Models/Other` 子目录（可在设置关闭），显式指定保存目录时不分类；同名文件自动改名 `name (1).ext`，不覆盖已有文件。
- **新建下载对话框**：下载页新增「新建下载」，支持多行链接、保存目录（可调用原生目录选择）、单文件重命名、Referer、Cookie、User-Agent 与单任务限速；提交后逐条显示成功/失败原因。
- **批量页直链识别与导入导出**：批量下载页自动把任意 HTTP(S) 链接分流到直链下载；新增拖放链接到窗口、从文本文件导入链接、把当前任务链接导出为文本文件。
- **抓取页面链接**：新增「抓取页面链接」对话框，抓取页面 `<a>/<video>/<audio>/<source>` 链接并按视频/音频/图片/文档/压缩包/程序/模型/其它筛选，勾选后批量加入下载队列。
- **剪贴板监控（默认关闭）**：开启后监控剪贴板中的 HTTP(S) 链接，在右下角弹出下载提示，可一键加入队列或忽略；忽略的链接不会重复提示。
- **完成后动作**：下载管理页新增「完成后」下拉，可设置队列排空后关机/睡眠/休眠；队列结束后 30 秒倒计时，可随时取消；会话级设置，不写入配置。
- **下载管理增强**：任务行显示来源标签（直链/HuggingFace/Civitai）、迷你速度曲线与单任务限速标记；右键菜单新增「单任务限速…」，直链任务显示「打开下载链接」；直链 403 不再误显示为 C 站付费提示。
- **API Key 门禁调整**：下载页与下载管理页不再被 API Key 遮罩锁死；直链任务无 Key 也可开始/重试，C 站模型任务仍要求 API Key；检查更新与反向解析保持原门禁。
- **Chrome 扩展 2.10.2**：弹层/侧栏新增「接管浏览器下载」开关（默认关闭），开启后浏览器 HTTP(S) 下载暂停并交给桌面端直链下载，桌面端未连接/拒绝时自动恢复浏览器下载；链接右键菜单新增「用 CivitaiFreeTool 下载此链接」；`interceptDownloads` 纳入扩展配置并与桌面端 `ext_config` 同步。
- **安全边界**：直链下载只对 Civitai 主机附带 API Key，不向任意站点泄露；跨主机重定向剥离 Authorization/Cookie/Referer/Proxy-Authorization；扩展直链入口不携带 API Key。
- **多语言与验证**：10 语言新增 81 个 `downloads.*` 文案并通过 i18n 目录/占位符/台湾用语校验；新增 `tests/test_direct_downloads.py`（14 项）、`tests/test_download_direct_ui.cjs`（10 项）、`tests/test_extension_download_intercept.cjs`（6 项），更新 `test_api_access_ui.cjs` 与 `test_ext_state.py`；全量 pytest 与前端回归通过。
- **发布**：桌面端版本同步 2.13.15、Chrome 扩展同步 2.10.2；重新构建并替换本机桌面 EXE，六个附件由 `scripts/build_release_assets.py` 从干净提交生成，扩展 ZIP 文件名不带版本号。

## v2.13.14：图片归档页 / 扩展 SAVE 落点提示与参考图导航文案修复（2026-12-21）

> 桌面端 2.13.13 → 2.13.14；Chrome 扩展 2.10.0 → 2.10.1、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。升级前请退出旧版桌面程序并替换 EXE，Chrome 扩展覆盖解压后点一次「重新加载」；不改变模型文件、配置、任务与历史。

- **图片归档页**：桌面端导航新增「图片归档」页，扫描 `<归档根目录或下载目录>/Images` 中扩展 SAVE 保存的原图/视频，读取同名 JSON 的提示词、底模、模型/版本 ID 与页面标题，展示真实保存路径，支持搜索、刷新、打开图片、在文件夹中显示与打开归档目录。
- **扩展 SAVE 落点提示**：单图保存成功回传真实落盘路径，并写入 `savedImages` 状态；图片页徽章与提示会显示「已保存到：<路径>」，点击提示可直接在资源管理器中定位文件；标题随单图归档账本一起记录，供桌面端展示。
- **单图归档旧文件兼容**：没有媒体账本记录的旧 `Images` 文件（如历史 `civitai_image_<id>`）也会被扫描并按文件名/同名 JSON 展示；缺少生成数据时显示明确的空元数据占位。
- **参考图导航修复**：补齐 10 语言 `nav.reference` 文案，避免扩展语言切换后侧栏显示原始 key。
- **多语言与验证**：10 语言新增图片归档文案（20 个 key × 10）并通过本地化硬编码门禁；新增 `tests/test_image_archive.py`（8 项）、`tests/test_image_archive_page.cjs`（9 项）与 `test_page_transport.cjs` 的保存路径/标题断言，覆盖亮暗主题与 420px 窄窗口截图验证。
- **发布**：桌面端版本同步 2.13.14、Chrome 扩展同步 2.10.1；重新构建并替换本机桌面 EXE，六个附件由 `scripts/build_release_assets.py` 从干净提交生成。

## v2.13.13：下载管理分类筛选 / 批量操作 / 429 错峰重试与历史跨页选择（2026-12-21）

> 桌面端 2.13.12 → 2.13.13；Chrome 扩展保持 2.10.0、Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。仅桌面端下载管理与下载历史前端/后端升级，扩展无需重新加载，不改变模型文件、配置、任务与历史。

- **队列筛选与错误分类**：新增搜索、状态、失败原因与提交批次筛选；任务/历史行统一返回 `error_category` / `error_label` / `retryable`，`需付费/未解锁/Early Access` 归入「下载受限」且不可自动重试。筛选隐藏的行会从选择集合剔除，全选只作用于可见行。
- **按类批量操作**：保留开始/继续、暂停、重试、移除并新增「移入历史」；严格校验可操作状态，所有批量操作返回逐项统计与回执，可先筛选「付费 / 下载受限」再仅移除对应任务。终末地主题保留行复选框并新增全选/反选/取消/选可重试工具，小屏改为自然页面滚动避免遮挡。
- **429 批量重试错峰**：一次重试超过 3 项时，前 2 项立即放行，其余每 2 项间隔 2 秒延迟入队；暂停/移除/重启会取消或恢复等待定时器；`retry_all` 纳入 API Key 门禁。
- **下载历史跨页选择**：历史接口支持状态、错误类别、关键词筛选；历史页新增筛选条、行与表头复选框、全选本页/选可重试/全选筛选结果、批量重试与批量删除（只删记录与缩略图缓存，不删模型文件）；新增 `get_download_history_ids` 跨页收集当前筛选 ID（最多 200 条并提示截断）。
- **多语言与验证**：10 语言新增下载管理文案并通过 i18n 目录/台湾用语校验；新增 `tests/test_download_manager_batch.py`（17 项）与 `tests/test_download_manager_ui.cjs`（8 项），相关桌面端 pytest 共 104 项通过，Endfield 与下载安全/动作/列表回归通过；`test_download_extras.cjs` 末尾旧工作流断言与 `test_ui_preferences.cjs` 右键动作数量断言为既有基线不匹配，本轮未修改相关行为。
- **发布**：桌面端版本同步 2.13.13，重新构建并替换本机 EXE，六个附件由 `scripts/build_release_assets.py` 从干净提交生成，扩展 ZIP 文件名不带版本号。

## v2.13.12：扩展第二批 · 队列 HUD / 自动收尾 / 版本矩阵与离线徽章修复（Chrome 2.10.0）（2026-12-19）

> 桌面端 2.13.11 → 2.13.12；Chrome 扩展 2.9.0 → 2.10.0；Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。桌面端本批只做版本同步与重新打包，新增能力集中在 Chrome 扩展。

- **常驻下载队列 HUD（Chrome 2.10.0）**：C 站页面底部新增可折叠 `#cft-queue-hud`，显示桌面端在线/离线、活动数、平均进度、前 6 个任务的速度/大小/更新时间及统计，可「打开 CFT」「刷新」；隐藏标签页不创建 DOM、不轮询，可见后补查。后台 `get_tasks` 查询 1.5 秒合并缓存并最多返回 20 个非终态任务；`handleOpenCft` 优先聚焦已有 CFT 页面（含 `/index.html` 与 hash），否则新开 `http://127.0.0.1:47531/`。不新增扩展权限。
- **下载完成后自动收尾（默认关闭）**：弹层/侧栏「下载任务」面板新增开关。下载进入 done/library 且过宽限期后，后台只关闭同模型同版本详情页（无版本号页面不动），并依次跳过置顶、正在发声、当前激活、窗口最后一页；绝不操作 `/api/download/...`。按 `key+phase+task_id` 去重避免重复关闭用户新开页。媒体页通过 `POST /api/ext/tabs/policy {auto_close:true}` 同步开启，先记录原策略，关闭或失败恢复；离线失败保留原值并在弹层在线重开时补恢复。通知失败不影响收尾排程，弹层显示最近结果与同步/恢复错误。
- **详情页版本矩阵（Chrome 2.10.0）**：`model-page.js` 在模型详情页挂载 `#cft-version-matrix`，读取 `/api/v1/models/<id>`（10s 超时、30 分钟内存缓存、最多 50 版本），列出各版本状态徽章（今日/待测）、底模、大小与版本 ID，当前版本高亮；支持下载/下载新版、打开目录、切换版本与强制重查。接口失败时回退到页面 DOM 版本链接；API 与状态查询错误分开提示。
- **列表徽章离线修复**：修复桌面端离线时把缓存条目写成 `unknown` 占位、导致截图里部分卡片显示「未下载」而其余卡片无徽章的问题。离线失败不再覆盖上次真实状态，改为保留真实状态并标记 `offline`（虚线徽章），桌面恢复后立即自动重查；未缓存卡片不贴假徽章；列表底栏增加离线提示与 10s→60s 指数退避重试，离线期间所有已显示缓存统一标离线；离线 TTL 30s 仅作保留。
- **关联修复**：版本矩阵「重查」把 force 传入状态查询；`guard.js` 健康字段补充 `queueHud`；自动收尾保存失败回滚勾选；popup/后台通知载荷补齐 `modelId/versionId/url`；`lib/model-status.js` 同步到 Firefox 1.9.3 轨并更新共享清单哈希。
- **验证**：`tests/test_model_status_background.cjs`（22 项）、`tests/test_extension_second_batch_ui.cjs`（真 Chromium 5 组：HUD、版本矩阵、自动收尾、列表离线恢复）、`tests/test_model_status_ui.cjs`（11 项）、`tests/test_extension_list_workspace.cjs`、`test_content_list_perf.cjs`、`test_extension_idle_cost.cjs`、`test_content_viewport_gate.cjs`、`test_extension_batch.cjs`、`test_extension_sources.cjs`、`test_firefox_parity.cjs` 及全量 pytest；真实 civitai.com 无头访问受 Cloudflare 验证页限制，卡片 DOM 与徽章以 fixture 回归和用户浏览器目视验收为准。
- **发布**：桌面 2.13.12 EXE 与 Chrome 2.10.0 扩展重新构建并部署本机；六个附件由 `scripts/build_release_assets.py` 从干净提交生成，扩展 ZIP 文件名不带版本号。

## v2.13.11：扩展列表工作台 · 今日下载/待测 · 快捷操作与多选提交（Chrome 2.9.0）（2026-12-19）

> 桌面端 2.13.10 → 2.13.11；Chrome 扩展 2.8.8 → 2.9.0；Firefox 扩展保持 1.9.3，固定扩展 ID/key 不变。

- **共享试跑状态（桌面 + 扩展）**：新增 `model_trials.py` / `model_trial_marks.json` 与 `POST /api/model/trial`；桌面资源库旧 `localStorage` 标记首次启动合并导入，窗口切回时 4 秒节流回读；保存进行中不拉旧快照，失败显式回滚并提示。`/api/model/status` 增加 `downloaded_at`、`downloaded_src`、`trial`、`local.model_type` 与 `local.trained_words`，扩展缓存与徽章同步这些字段。
- **今日下载 / 待测进入列表与弹层（Chrome 2.9.0）**：列表底部筛选条新增「今日下载」「待测」计数与过滤；卡片徽章追加「今日 / 待测 / 已测」小标签（可组合「今日·待测」）；popup 与侧栏顶部汇总、列表页卡片同步显示。隐藏标签页的 `storage.onChanged` 始终更新内存缓存，切回前台直接使用最新值；同时修复 `#cft-selection-bar button[hidden]` 被作者样式覆盖的问题。
- **卡片徽章快捷操作面板（Chrome 2.9.0）**：点击徽章（或 Enter/Space）打开单例面板，展示状态、本地版本/类型/底模、大小、路径、下载时间与试跑状态；可打开目录、复制触发词、下载新版、标记已测/改回待测（写回桌面共享状态并即时刷新本页徽章、计数与筛选）。
- **列表页多选提交篮子与预检（Chrome 2.9.0）**：卡片左上角勾选框（`sessionStorage` 按页面保存，最多 500）；底栏「提交所选 (N)」/「清空」，提交前确认预检汇总状态分布、已知大小、类型与前 8 项标题；确认后一次提交 `cft-batch-start`；保留原「发送未下载」无确认行为。
- **站点改版自检与扩展诊断（Chrome 2.9.0）**：列表脚本记录链接/卡片/徽章/近视口已知数；识别失败（`drift`）或有已知状态却 0 徽章（`no-badges`）时底栏显示「适配异常 · 复制诊断」；`pageHealth` 附带 `site`；popup/侧栏新增「扩展诊断」折叠区，可复制版本、脚本就绪、站点自检、缓存与最近心跳摘要（不含 Cookie / API Key / 页面正文）；后台新增只读 `extDiagnostics` 消息。
- **审计与关联修复**：试跑标记落盘失败回滚内存状态；快捷面板关闭时复位 `aria-expanded`；侧栏补齐列表摘要/状态条/诊断区；共享 `lib/model-status.js` 已同步到 Firefox 1.9.3 轨并更新哈希清单。
- **验证**：新增 `tests/test_extension_list_workspace.cjs`（今日/待测筛选、快捷面板、选择篮预检、320px 窄屏、站点自检）与 `tests/test_model_trials.py`（持久化/导入/失败回滚/API 白名单/桥 Origin）；相关既有回归与全量测试通过。真实 C 站无头访问仍受 Cloudflare 验证页限制，卡片 DOM 以 fixture 回归为准，待浏览器重载扩展后目视验收。
- **发布**：桌面 2.13.11 EXE 重新构建并替换本机；Chrome 2.9.0 扩展同步到本机长期目录；六个附件由 `scripts/build_release_assets.py` 从干净提交生成，扩展 ZIP 文件名不带版本号，固定 ID `cljlgpakghbofcdjbimchcmefdfnfdii` 与 key 不变。

## v2.13.10：模型列表卡片状态徽章与多标签页降耗（2026-12-19）

> 桌面端 2.13.9 → 2.13.10；Chrome 扩展 2.8.7 → 2.8.8；Firefox 扩展 1.9.3 版本轨不变，固定扩展 ID/key 不变。

- **列表卡片状态徽章（Chrome 2.8.8）**：适配当前 Civitai 卡片 DOM，识别 `[data-card-hover]` 的圆角外框而不是内层内容区；作者行可见时贴作者名右侧，作者行隐藏/裁剪/放不下时自动退回卡片顶部居中绝对定位（避开右上角站点按钮），每张可见卡片只留一枚徽章。
- **视口闸门兜底**：滚动停下后若 IntersectionObserver 超过 400ms 没回报（内滚动容器/虚拟列表/浏览器节流），按实际几何位置审计补挂/清理徽章；正常 IO 工作时仍保持零额外布局读取。
- **多标签页降耗（Chrome 2.8.8）**：隐藏模型页不再注册/保留 5s/15s/1s 定时器与 body 观察者，隐藏期间的缓存变更不触发 DOM 扫描；列表脚本在非目标页不响应缓存变更，路径探测降为 3s 慢速兜底。
- **后台心跳**：2 分钟心跳按 TTL 只查过期/缺失模型，同模型多标签去重后一次查询；结果合并写回状态缓存，只给被更新状态的标签页设徽章和推送，不再每轮遍历全部标签页。
- **桌面端 2.13.10**：重新打包桌面 EXE，纳入 2.13.9 之后的模型页时间筛选/状态原地更新、下载历史可信时间与替换检测、翻译总超时/输入契约/partial 协议等审计修复。
- **验证**：新增 `tests/test_extension_idle_cost.cjs`；`test_content_list_perf.cjs`、`test_content_viewport_gate.cjs`、`test_model_status_background.cjs`、`test_model_status_ui.cjs`、`test_extension_batch.cjs` 全绿。无头浏览器访问真实 C 站本轮被 Cloudflare 验证页拦截，卡片 DOM 以先前抓取结构 fixture 验证，待浏览器刷新扩展后目视复核。
- **发布**：六个附件由 `scripts/build_release_assets.py` 从干净提交生成；Chrome 扩展 ZIP 文件名不带版本号，固定 ID `cljlgpakghbofcdjbimchcmefdfnfdii` 与 key 不变。

## v2.13.9：运行日志、诊断面板与扩展 2.8.7 收口（2026-12-12）

> 桌面端 2.13.8 → 2.13.9；Chrome 2.8.7 / Firefox 1.9.3 版本轨不变，固定扩展 ID/key 不变。
> 本版合并运行日志、诊断面板、任务/历史查询降延迟，以及 2.13.8 之后提交的扩展 2.8.7 改动；
> 不改变下载、归档或模型文件，配置文件、任务与历史原样保留。

- **新增 `ops_log.jsonl`**：记录 AI/自动化/RPC/翻译调用的 `kind/name/ms/ok/status/note`，
  512KB 轮转；`note` 只写错误码或异常类型，不写消息、路径、模型名、原文、Cookie 或 Key。
- **诊断面板**：“数据与备份 → 诊断与支持包”新增「刷新调用统计」，按 kind 显示次数、错误数、
  p50/p95/max 与最近调用；支持包同步包含该摘要与最近 80 条。
- **日志入口**：`GET /api/automation/logs?source=ops` 返回机器可读摘要；
  `source=both` 仍兼容原来的错误日志与自动化事件。
- **任务查询**：`get_tasks()` 的资产落账改为首次同步、后续后台线程，避免每 10 秒把磁盘检查
  塞进 AI/UI 请求线程（审计中首次 897ms、后续 77ms；2.13.9 实机首次 1188ms、后续 0–15ms，HTTP 总耗时 48–64ms）。
- **历史查询**：`get_download_history()` 支持 `limit/status/enrich` 投影，只对返回行做文件与
  缩略图检查；历史清理预览不再扫全部文件。自动化 `/history` 优先走投影，旧桌面端自动回退。
- **翻译耗时**：`translator._timed_ai_batch` 记录 provider、耗时与成败；扩展的 AI 摘要/选型
  状态显示实际用时，长等待有明确反馈。
- **验证**：新增 `tests/test_ops_log.py`；`test_diagnostics`、`test_download_actions`、
  `test_download_history`、`test_structured_translation`、`test_app_backup_ui.cjs` 全部通过。
  详细契约见 `docs/ops-log.md`。
- **配套扩展 2.8.7**：弹层信息架构、列表页聚合/批量、页面自检、长列表性能与资源库服务端分页
  一并进入本版；细节见下节。
- **回归与 CI**：本地全量 `pytest tests test_browser_bridge.py` 通过（2803 passed / 3 skipped / 485 subtests）；GitHub Actions 运行 `48855076170` 在 `f429ba78` 全绿。

### 扩展 2.8.7：弹层聚合、列表页批量与页面自检（2026-12-12）

> 本批改 Chrome 扩展（版本仍为 2.8.7）与 `webui.py` 的资源库分页接口；桌面端随 2.13.9 发布，Firefox 1.9.3 版本轨不变。
> 重点不是再加功能，而是把“打开弹层先看一屏控件”改成“先选页，再发送”。

- **弹层信息架构**：导航改为「当前 / 批量 / 任务 / 资源库」四个短标签；新增 `#statusStrip` 汇总 C 站标签页与下载数；
  模式记忆 `cftExtViewMode`，`Alt+1..4` 切换；筛选、资产体检、页面历史、队列操作、下载历史默认折叠；
  批量操作条吸底；去掉导航与主按钮里的 emoji。
- **列表页聚合卡**：当前页是 C 站模型列表时，不再显示“不是模型页”，改为“N 个模型 / 未下载 N / 已下载 N”，
  可一键“发送本页未下载”，并可按需刷新统计。
- **列表页批量**：内容脚本按 `modelId` 归并同一模型的多版本链接，一张可视卡片只留一枚徽章；
  底部状态条新增「重查」与「发送未下载 (N)」；多版本合成一行，可展开“其他版本”。
- **页面脚本自检**：`content/guard.js` 捕获内容脚本错误与未处理 Promise 拒绝，节流上报 `contentError` 写入
  CFT 日志；各脚本 init 成功设置就绪标记，弹层据此提示“刷新页面 / 重载扩展”，不再把扩展失效当成站点问题。
- **长列表性能**：列表扫描只对新插入的潜在模型链接排队，忽略懒加载图片；IntersectionObserver 过后的视口外卡片
  不再读几何；扫描最小间隔 700ms。图片页徽章在 540 张懒加载图片下整页查询 0 次、布局读取 0 次。
- **资源库分页**：`webui.py` 新增 `get_scan_library_page(offset, limit, query, type_filter, sort)`，返回
  `{ok,total,offset,limit,rows,types}`；弹层按 80 条增量加载，搜索/类型/排序走服务端；旧桌面端不支持时自动回退全量
  `get_scan_rows`，旧调用契约不变。
- **验证**：扩展测试矩阵全绿（批量 34、Firefox 33、资源库分页 4、页面自检 4、列表性能 12、图片页性能 1），
  真实 Edge 420/320 亮暗截图与无横向溢出测量通过；详见 `docs/extension-popup-ia.md`。
- **发布**：Chrome 2.8.7 扩展 ZIP 从当前提交重建，固定 ID `cljlgpakghbofcdjbimchcmefdfnfdii` 与 key 不变；
  桌面端同版重打 2.13.9，扩展与桌面一起进入六附件。

## 扩展热修：模型列表长列表不再越滚越卡（Chrome 2.8.6 → 2.8.7）

> 只改 Chrome 扩展内容脚本、后台补注逻辑与 manifest 的加载列表；Chrome 版本推进到 2.8.7，
> 让这次内容改动能和旧构建区分开。桌面端与 Firefox 1.9.3 轨不受影响。

- **根因**：`content/list-status.js` 对 body 的每次 DOM 插入（含懒加载 `<img>`）都排一次扫描，
  每次扫描 `querySelectorAll` 全页模型链接并对每张卡片读 `getBoundingClientRect()`（强制布局）。
  页数越多扫描越贵，滚动时图片持续插入 → 扫描接连触发，主线程被布局拖住。
- **修复**：只有可能带出模型链接的新增节点才排扫描（`<img>` 等叶子节点直接忽略）；IntersectionObserver
  回调过之后视口外卡片不再读几何；扫描最小间隔 700ms；`closest()` 结果按锚点缓存；筛选只在状态变化时写 class。
- **实测**（12 秒滚动 + 懒加载 + 追加卡片）：强制布局读取 8,609 → **0**，扫描 41 → 18 次。
- **徽章位置**：模型卡片的状态徽章从右上角绝对定位改为贴在卡片底部作者行（`a[href^="/user/"]`，
  取最靠下的一条，避开顶部悬停遮罩）右侧，不再盖住站点自己的收藏/分享/菜单按钮；
  卡片没有作者链接时才退回右上角兜底。
- **一卡一徽章**：同一张卡片里封面链接带 `modelVersionId`、标题链接不带时，key 会分成
  `version:`/`model:` 两种，旧实现各贴一枚（以前都叠在右上角看不出来）；现在按 `modelId`
  归并并取能容下两个链接的外层卡片，一张可视卡片只留一枚。
- **可观测性**：慢扫描（同步段 >120ms）写一条 `warn` 诊断日志（30 秒最多一条，含 `ms/anchors/near`）；
  `lib/log.js` 加入内容脚本加载列表。
- **修复重载误报**：扩展重载后 background 会把内容脚本补注回已打开的页面，`lib/log.js` 的顶层 `const`
  被二次求值时抛 `Identifier 'LOG_STORAGE_KEY' has already been declared`。`log.js` 改为 IIFE + `CFT.log`
  哨兵（重复注入即空操作），background 的并发补注也合并为一次执行。
- **回归**：新增 `tests/test_content_list_perf.cjs`（只插图片不扫描、IO 后不读几何、新卡片滚到视口仍补贴徽章、
  一卡两链接只贴一枚、多个作者链接取底部那行、同一批脚本重复注入不报错），已进 CI。

## 插件 0.10.0 / 0.5.0：体检闭环、下载队列与选择器增强

> 桌面端仍为 2.13.8；本批只改 ComfyUI 插件（`comfyui_plugins/`），替换 `custom_nodes` 后重启 ComfyUI 生效。
> 插件不走桌面 EXE 内置，六附件与 2.13.8 Release 不需要重发。

- **cft-lora-picker 0.10.0**
  - 修复前自动留工作流快照（`snapshots/`，按 `snapshots_max` 淘汰），有路径的工作流修完自动保存，
    面板「↩ 撤销修复」可载回；修复仍只改控件值。
  - 提交前自动体检：包装 `execution.validate_prompt`，三档 `off / warn / strict`；
    strict 只拦 `missing / ambiguous`，回 ComfyUI 原生 400 结构。
  - 体检报告：面板导出 Markdown；`scripts/cft_health_cli.py` 支持 `--strict` 退出码，报告不含路径与凭据。
  - 落盘下载队列：排队 / 停止 / 重试 / 移除 / 清理已结束，重启 ComfyUI 保留；完成后自动重检。
  - LoRA 堆栈预设（跨工作流套用、改名/删除）与触发词重复提示。
  - 诊断面板与 `/cft/hello` 版本握手；扫描索引按签名落盘、缩略图缓存按上限 LRU 清理。
- **cft-image-picker 0.5.0**
  - 新增 output 生成图源（服务端枚举 + 路径校验 + 分页/排序）。
  - 批量「收藏到参考图库」（逐条独立成败，桌面端离线明确报错）。
  - 2-4 张并排对比视图（大图 + 尺寸/底模/目录/提示词摘要）。
- **验证**：新增 4 个 Python 测试文件（状态/快照/预设、引用与规则镜像、队列、预检、路由、
  CLI、output 源），`tests/plugin_harness` 扩到五组（新增 picker 预设与 output/对比/收藏）。

## v2.13.8：ComfyUI 插件（体检 / 下载闭环 / 图片选择器）与桌面端候选样图

> 桌面端 2.13.7 → 2.13.8；Chrome 2.8.6 / Firefox 1.9.3 版本轨不变。
> 只替换 `CivitaiFreeToolWeb.exe`；配置、下载任务、历史与模型数据都不动。

- **全类型模型体检**（cft-lora-picker 0.9.1）：加载工作流即检查 checkpoint / LoRA / VAE / UNet / CLIP /
  CLIP Vision / ControlNet / 放大 / Style / GLIGEN / 超网络 / PhotoMaker，以及 IPAdapter、AnimateDiff、
  Impact 的 ONNX / SAM / YOLO；唯一对照名命中给「采用」，多义不猜；未知目录类型标「未纳入体检」。
- **缺失 → 下载闭环**：候选搜索带样图（本地缓存代理，NSFW ≥ R 且未勾选时模糊）、排序（相关 / 最多下载 /
  最新 / 最高评分）、Base 过滤、搜索历史、cursor「更多结果」；「本地已有」直接改用本地名；
  提交后显示桌面端下载进度，完成自动重检。
- **图片选择器**（cft-image-picker 0.4.1）：方向键网格导航、`/` 聚焦搜索、按最近使用排序（前 500 张）、
  Ctrl/⌘/Shift 或「＋」批量选择、「插入 N 个节点」。
- **桌面端**：`search_model_candidates` 返回每版本样图与 `next_cursor`，新增 `cursor` / `sort` 形参与
  `_candidate_thumb` 缩略图改写；旧调用方参数与字段不变。
- **面板体验**：节点号点击在画布居中、忽略名单（可恢复）、类型筛选、↑↓ 与 Esc 键盘操作、
  主题色跟随宿主 CSS 变量。
- **验证**：新增 `tests/plugin_harness/`（mock 桥 + 四组 Playwright 无头验收，已进 CI）；
  扩展共享文件哈希改为按 LF 归一化，修掉 Windows CRLF 检出下的假报错。

## v2.13.7：主分支合并与发布整理（2026-12-11）

> 桌面端 2.13.6 → 2.13.7；Chrome 2.8.5 → 2.8.6；Firefox 1.9.2 → 1.9.3。固定扩展 ID/key 不变。

- **主分支**：质量闸门分支已合入 `main`，并合并最新 `origin/main` 的模型名对照提交；此前分支上的扩展、下载引擎、文档与测试一起进入主分支。
- **桌面端**：保留 2.13.6 的模型库/资源库/ComfyUI 能力，新增下载引擎参数审计（默认 8 连接、60 秒超时、0–10 重试）与测试隔离修复。
- **扩展**：保留 2.8.5/1.9.2 的模型列表筛选、资源库 v2、下载中心 v2、本机选型；本批只推进 Chrome `2.8.6` / Firefox `1.9.3` 版本与发布清单。
- **发布**：源码版本、扩展清单、更新日志、首页和发布说明已对齐；最终 ZIP/EXE 必须从合并后的提交重建，不能复用旧 `发布/` 目录资产。

### 扩展 2.8.5 / 1.9.2：模型初选、资源库 v2、下载中心 v2、本机选型

- **C 站模型列表筛选条**：全部/未下载/已下载/有更新，计数只读缓存；只给卡片加隐藏类，不改站点数据；远离视口不查询，滚动再补；320px 换行不撑横向滚动。
- **资源库 v2**：封面批量读取、排序与筛选记忆、100 条分页、超过 150 条窗口化渲染（约 56 个模型节点+上下占位）、详情抽屉、复制触发词。
- **下载中心 v2**：全部暂停/继续、失败项逐项确认重试；只读下载历史搜索/分页/加载更多/打开目录/证据/C 站；任务行「历史」与历史行「查看任务」互跳，不触发重试。
- **本机 AI 选型助手**：按用途/风格/底模/类型本地排序，最多 5 个候选，前 3 个按需调用本机 `cft_describe_model` 补元数据；无外部 LLM、无 API Key 费用、不上传模型文件。
- **验证**：`test_content_selection_filter`、`test_extension_library`、`test_extension_library_paging`、`test_extension_library_virtual`、`test_extension_advisor`、`test_extension_history` 通过；真扩展（有头 Chromium）读取 939 个模型、前 100 条封面与本机选型真实调用通过。

### 下载引擎参数审计

- **默认连接数**：每文件 4 → 8（上限仍 1–16，全局硬顶 320）；自动扩缩容基线仍是 5 文件 × 8 连接，默认 8 连接与文档/UI 的既有说法对齐。8 连接只在**新建或未覆盖默认值**的配置生效；已有 `user_config.json` 不自动改写。
- **超时**：默认 300 → 60 秒（范围 10–600），对齐 aria2 的 connect-timeout；`download_retry` 限定 0–10（默认 5），防止非法配置把请求停住或无限重试。
- **429**：分段 Range 请求现在也读取 `Retry-After` 并交给外层退避；官方 Civitai 文档说明 429 用 Retry-After、5xx/429 指数退避 1–30 秒，不把 401/403/404 当网络错误重试。
- **连接预算等待**：分段线程从 50ms 轮询改为 `Condition` 唤醒，连接释放时立即让出预算，避免高并发空转。
- **基准**：新增 `scripts/download_throughput_benchmark.py`（本机 Range 服务器，不联网）；64MB/20ms 模拟下 2/4/8/16 连接为约 5.70/10.93/18.56/18.87 MB/s，8→16 已接近平台期，默认取 8。该数字只证明回环下趋势，不代表 Civitai 线路承诺。

### 模型译名对照（导入英文工作流不再对不上节点）

> 已包含在 v2.13.7；桌面端与扩展版本按本批版本轨更新。

- 新增 `name_alias.py` 与模型旁 `<主干>.cft.json` 对照侧车：记录改名旧名、C 站英文名、
  原始下载名与中文译名。中文名只是显示层，英文原文、本地文件名、工作流引用值全部保留。
  侧车随 `rename_model_bundle` 一起改名，重启/移动后映射不丢。
- 工作流模型匹配（`model_deps` / 工作流分析 / 工作流库）在精确文件名未命中时按对照名兜底，
  返回 `match:"alias"` 与命中原因（C 站名 / 原始名 / 旧文件名 / 译名）；唯一命中才算本地，
  多个候选仍报「本地多份」，不猜、不静默替换。改名后自动失效模型索引缓存。
- 修复「文件名翻译成中文后哈希丢失」：侧车 `files[].name` 与当前文件名不一致时，
  按旧名/C 站名比对哈希；只有一个文件条目时直接采用它的 SHA256。
- 桌面端新增「中文显示名（不改文件名）」动作：翻译模型名并写入 `name_zh`，文件仍是英文名，
  触发词不参与翻译；「翻译简介」保持原语义（只写 `description_zh`）。
- cft-lora-picker v0.6.0：`/cft/loras` 新增 `name_zh` / `display_zh` / `aliases` 与
  `description_zh`；卡片与 chips 中文优先、英文原名第二行；搜索覆盖中文名与全部对照名；
  `CftLoraStack` 执行时按对照名兜底（唯一命中才用，多候选显式报错）；画布右键新增
  「按旧名 / 译名修复 LoRA 引用」，只改当前不在本地列表的原生 LoraLoader 值；
  新增 `/cft/translate`，详情页「译」按需显示机器翻译（不写盘）。
- cft-image-picker v0.3.0：详情侧栏提示词/负面提示词旁新增「译」，经 `/cftimg/translate`
  显示机器翻译，提示词原文与工作流不变。
- cft-lora-picker v0.9.0：缺失项候选搜索带**样图**——桌面端 `search_model_candidates`
  新增每个版本的 `images`（Civitai 原图 + 160px 缩略图，实测 4.2 MB 原图 / 27 KB 缩略图），
  插件按所选版本展示，NSFW 等级 ≥ R 且未勾选 NSFW 时打码；「更多结果」按 Civitai `cursor`
  翻页（`/cft/deps/search` 支持 `cursor`，旧桌面端自动退回第一页且不报错）。桌面端
  `search_model_candidates` 相应新增 `cursor` 形参与 `images` / `next_cursor` 字段，旧参数不变。
- cft-image-picker v0.4.1：「按最近使用」改为一次取 500 张再排序（原来只在当前 100 张内排序），
  选项文案标明样本上限。
- cft-lora-picker v0.8.0：工作流体检扩到全类型（checkpoint / LoRA / VAE / UNet / CLIP / CLIP Vision /
  ControlNet / 放大 / Style / GLIGEN / 超网络 / PhotoMaker），面板逐条给类型与节点号；缺失项可搜
  C 站候选（版本 + 文件 + 体积）并加入桌面端下载队列（新路由 `/cft/check`、`/cft/deps/search`、
  `/cft/deps/download`；服务端 `model_health.py` 复用 `.cft.json` 对照名与 LoRA 富索引）。
- cft-image-picker v0.4.0：选择器方向键网格导航、`/` 聚焦搜索、「按最近使用」排序、
  卡片「＋」批量选择与「插入 N 个节点」（每张图一个 CftLoadImage，右侧排布）。
- cft-lora-picker v0.7.0：工作流体检横幅（加载即检查 `lora_name`，分开报可修复 / 多义 / 缺失，
  一键复用对照名修复，不静默改节点）；节点 chips 加序号、拖拽排序、Alt+↑/↓ 重排与
  键盘操作（↑↓ 移动 / Space 停用 / Delete 移除 / Enter 打开选择器）；选择器支持方向键
  网格导航、`/` 聚焦搜索与「按最近使用」排序。别名键、引用体检、重排与网格导航抽进
  `cft_picker_logic.js` 纯逻辑，新增 Node 单测。

## 2.13.7 开发批次：标签页清理可靠性

> 桌面端 2.13.7；扩展本批次为 Chrome 2.8.6 / Firefox 1.9.3。以下为同批开发改动，
> 发布前必须重打 ZIP，未重打/未发布前不能宣称已安装或已发布。

- 桥新增 `tab_cleanup.json`：媒体下载账本、持久幂等关闭队列、最近 200 条审计、清理会话与最近关闭页面。
- 媒体行补 `tabIds` / `audible`；`GET /api/ext/tabs` 回 `downloaded / archived / cleanable / ledger_status`。
- 新增 `POST /api/ext/media/ledger`、`POST /api/ext/media/status`；单图保存成功后扩展上报路径、字节与 SHA-256。
- `POST /api/ext/tabs/close` 支持 `require_downloaded`、`include_copies`、`idempotency_key`；
  `POST /api/ext/tabs/cleanup` 按窗口/类型建会话；`GET /api/ext/tabs/history` 审计；
  `POST /api/ext/tabs/reopen` 重开刚关闭页面。
- 扩展加安全阀（pinned/active/audible/最后一页）、重开指令、协议 2 能力字段与弹层媒体清理状态；
  `POST/GET /api/ext/tabs/policy` 控制自动清理（默认关）。
- 真扩展 Playwright E2E 覆盖协议/媒体索引/关闭回执/弹层；全量 pytest 通过。

### 资产真相与批量调度（批次 A）

- 新增 `asset_state.json` 资产真相账本：合并任务、历史、模型行与媒体账本，
  区分 `verified / present_unverified / archived / failed / missing`；任务 error 但文件存在时
  归为 `present_unverified`，不再被当成“没下载”。新增 `GET /api/assets` 与
  `POST /api/assets/reconcile`（默认 dry-run，扩展只能读）。
- 关闭标签页的 `require_downloaded` 扩展为模型页也能读资产证明；没有证明的页面继续拒绝，
  不按标题/任务状态猜。
- 新增 `download_batches.json` 批次账本与 `POST/GET /api/download/batch`：一次最多 500 条、
  URL 去重、服务端解析限速（默认 2 条/秒）、429 等待、逐条终局；扩展批量勾选优先走一次批次请求，
  老桌面端 404/405 才回退逐条提交。
- 配置中的 `api_key / translation_api_key / baidu_key / webhook_secret / proxy_address`
  在 Windows 上改用 DPAPI 加密落盘（`dpapi:v1:`），启动时自动迁移旧明文；健康检查暴露
  `secrets.protected`，不返回密钥内容。
- `state_schema` 清单增加逐文件 `file_versions` 与目标版本，为后续逐文件迁移提供落点。
- 新增契约：[资产真相](docs/asset-state-contract.md)、[下载批次](docs/download-batch-contract.md)。

### 资产运营（批次 B）

- 新增 `reclaim.py` 与存储中心「空间回收」：按内容 SHA256 跨模型目录合并重复副本，
  默认保留最浅路径，展示可回收字节与 `unknown` 哈希项；执行只需当前计划中的非保留项，
  逐项移入系统回收站，失败尽力整批回滚，成功后可按 `reclaim-*` 批次撤销。
- 新增 `local_search.py` 统一 FTS5 索引：模型触发词/描述、媒体提示词/标签、工作流文本、
  下载失败原因进入一份离线索引；结果返回 `matched_fields` 与命中片段，索引未建/过期明确标记，
  全局搜索优先使用统一索引并在过期时退回逐项扫描。新增 `search_index_status/rebuild/query`。
- 工作流环境锁补强：模型条目增加完整 SHA256、模型/版本 ID；导入对比新增
  `hash_state=match|mismatch|unknown|not_locked`，哈希不符不会静默替换。
- 新增 `model_watch.py` 与更新页订阅条带：订阅模型/作者，按间隔检查新版本，记录底模变化、
  版本名、发布时间、主文件大小与变更摘要；忽略版本、标记已读、取消订阅；默认不自动下载，
  EA 默认跳过，失败保留上次结果并标 `stale`。
- 扩展共享源码由 `extensions.json` + `scripts/sync_extensions.py` 约束，新增
  `tests/test_extension_sources.cjs` 字节校验全部 7 个共享文件；新增
  `docs/extension-permissions.md` 权限矩阵与 `POST/GET /api/ext/logs`（脱敏、限长、去重）。
- 新增契约：[空间回收](docs/reclaim-contract.md)、[统一本地检索](docs/local-search-contract.md)、
  [模型更新订阅](docs/model-watch-contract.md)。

## v2.13.6：吸收上游 v3.0.29 + 质量闸门 / 上游同步体检 / 模型库体检（2026-12-08）

> 桌面端 2.13.5 → 2.13.6；Chrome 扩展 2.8.4、Firefox 扩展 1.9.1 不变。

- **上游 v3.0.29**：窗口 `WS_THICKFRAME` 常驻、拖边缩放与贴边吸附恢复；封面改写成 `<模型>.png`，
  写入成功后才清理遗留 `.cover.*`；下载页整页滚动未采纳，保留 2.13.2 的单屏布局。
- **质量闸门**：修复 `BundleCapsTest` 与 `SyncEnqueueTest` 的用例间污染（原有两条「已知失败」）；
  确认框退场节点先清再建，消除重复 `#cfOk`；工作流视图切换补回激活态；CI 扩到 windows 全量
  pytest 与下载页 CJS；新增发布前门禁 `scripts/release_preflight.py`。
- **上游同步体检**：新增 `scripts/upstream_sync.py` 与 `docs/upstream-sync.md`，输出上游新提交、
  与我们重叠的文件和相关测试。
- **模型库体检**：模型管理 → 检查 → 库体检，只读报告缺封面/孤儿附属/孤儿封面/断链目录/失效索引，
  清理只删失效索引项。
- 详见 [发布说明](docs/releases/v2.13.6.md)。

## v2.13.5：模型处置标记（¥ 永久买断 / EA 未解锁）（2026-11-14）

> 桌面端 2.13.4 → 2.13.5；Chrome 扩展 2.8.3 → 2.8.4，Firefox 同步 lib（版本保持 1.9.1）。

### 背景

批量下载运维发现「任务 error ≠ 文件不存在」（429 只限元数据 API）；同时用户明确：永久买断的模型
不会购买，希望浏览器里再见到时**一眼认出、不再点进去**。「已下载 ✓」标识已有，缺的是付费处置留痕。

### 桌面端

- 新增状态文件 `model_dispositions.json`（进 `STATE_FILES`/`JSON_NAMES` 白名单，备份/迁移跟随）：
  付费闸（`_note_paid_skipped`）触发时按 kind 持久化——`paid_permanent` 双写 v:/m: 两键（C 站按模型
  购买）、`early_access` 只写版本键并带 `deadline`；上限 500 条 LRU。
- `_paid_access_info` 返回值增加 `kind`/`name`（模型名优先），入队流程不变。
- `/api/model/status` 每条目并入 `disposition`（kind/name/deadline/at/expired）；仅当本地无命中
  （not_downloaded/unknown）时覆盖状态——文件后来真下下来了，✓ 已下载永远优先。
- 种子数据：本轮 6 个永久买断 + 1 个 EA（True First-Person POV，2026-11-20 01:58 北京时间解锁）。

### 扩展（lib/model-status.js v2.8.4）

- 新增 `paid_permanent`（¥ 红）与 `early_access`（E 橙）两状态：列表胶囊、标签徽章、弹层行徽章
  自动生效；处置缓存 TTL 30 天。
- EA 到了解锁时间双侧降级为未下载（缓存旧条目也会被纠正）；永久买断归入「未下载」筛选桶，
  popup 筛选与汇总零改动。
- 顺手修复 README 标题与 manifest 版本漂移（2.8.2/2.8.3 → 2.8.4 对齐）。

### 测试

- `tests/test_model_status.py` +6 处置用例（落盘双键/kind 缺省/覆盖与让位/模型键覆盖/EA 过期回落）；
  扩展自测 +1 组（¥/EA 文案、TTL、到期降级）。M7 镜像（Firefox 同名文件）同步后 --verify 通过。

## v2.13.4：参考图体验修复与扩展错误页降噪（2026-11-12）

> 桌面端 2.13.3 → 2.13.4；Chrome 扩展 2.8.2 → 2.8.3，Firefox 扩展保持 1.9.1。

### 参考图库修复（真机验收前排查出的 P0/P1 全清）

- **窗口模式断链修复**：参考图页原先用相对路径 fetch，双击 exe 打开的主窗口（file:// 加载）里
  整页失效；现非 http(s) 协议自动拼桥绝对地址（桥 CORS 已放行 file:// 来源），浏览器模式行为不变。
- items 响应补详情字段（负面词/采样参数/步数/CFG/种子/LoRA/作者/落点路径）与 facets 底模家族分面，
  详情面板从半空壳恢复完整；「打开目录」白名单放行参考目录并启用按钮。
- 设置页新增「参考图目录」入口；缩略图补 onload/onerror（修复 metro 主题缩略图永不显示）。
- 导入弹层：3 路并发 + 停止按钮 + 成功行回显落点文件名 + 受限图失败指路「请用扩展徽章保存」；
  空态与加载失败分离（失败卡片带重试）；★过滤下取消星标就地移除；移动集合下拉恒驻「未分类」。
- 后端：.thumbs 缩略图缓存 300MB 上限+删除顺手清；同 imageId 并发保存加进程内锁消除双下载与孤儿文件；
  并发建同名集合不再撞 UNIQUE 整次失败；下载超时文案按调用方区分（补帧=可续传，参考图=请重试）。

### 扩展修复与体验（错误页噪音预计降 80%）

- 归档结果分级：用户取消/预期失败（接口 4xx、媒体下载可重试失败）不再以 error 级输出——
  不再进 chrome://extensions 错误页；offscreen 日志改单通道（bg 一份），scheduler 重复 error 删除。
- 重复归档确认与文件选择对话框超时 15s→120s，用户思考不再被当取消丢弃。
- 批量归档进度行修复 [object Object]（改「第 x/y 页」）；重复点击立即收到「归档任务进行中」
  （原先假忙 45 秒）；失败行与批级错误在弹窗内逐行可见；取消的页不再计入失败。
- 参考图徽章：桌面端版本过旧（404）文案分流「请升级桌面端」；桌面端上线后徽章自动点亮（预检失败回滚重排）；
  同图多徽章状态一致；tooltip 区分「此前已存/站点未返回参数」。
- 取消归档 toast 中性灰（不再红错）；预期失败琥珀警示；归档完成 toast 增「打开目录」按钮。
- manifest 钉 minimum_chrome_version=116；徽章清除色改全透明（Chromium 才会回落主题默认色）。

### 回归

- 新增参考图后端 17 例（items 字段/facets/reveal 白名单/缩略图上限/并发竞态）、前端 12 例
  （窗口模式 URL 拼接/facets 消费/详情新字段/导入停止等），test_reference_page 34 例全绿。
- 扩展五套套件（page_transport 13 / extension_batch 32 / ext_state_sync 13 / model_status_background 13 /
  firefox_parity 31）全绿；node --check 全过；全量 pytest 除 2 项 BundleCapsTest 基线既有失败外通过。
- 已知边界：offscreen 文档空闲自动关闭经核实不可行（offscreen 上下文无 chrome.offscreen API，
  bg 代关有归档消息丢失竞态），按「不为省内存引入中断风险」跳过。

## v2.13.3：参考图库与示例图补帧降档（2026-11-12）

> 桌面端 2.13.2 → 2.13.3；Chrome 扩展保持 2.8.2，Firefox 扩展保持 1.9.1。
> 本版含两个未随 2.13.2 发布的源码提交：a1f5863（示例图补帧降档）与 9afdb5d（参考图库）。

### 参考图库（新功能）

- 新增「参考图」页：把 civitai.red 上选中的单张图连同生成元数据（提示词/负面/底模/LoRA/采样参数/作者/统计）
  存为参考图，落独立目录 + sqlite 索引，契约见 docs/reference-library-contract.md。
- 落盘三级目录 `<reference_dir>/<集合>/<底模家族>/<年-月>/`（单目录不堆大），同 imageId 幂等跳过；
  原图超 image_max_mb 自动改用显示档直链重试；sidecar JSON 与图同名同目录。
- 扩展图片页 SAVE 徽章旁新增「📚 存为参考图」：保存中/已入集合/失败原因三态，加载时预点亮已存状态。
- 桌面参考图页：两级集合侧栏、搜索/比例/底模/星标/NSFW 筛选、详情面板（提示词复制、模型跳转、
  移动集合、打开目录、删除）、粘贴链接批量导入（50 行上限逐行回显成功/重复/失败）。
- AI 自动化面新增 cft_save_reference_image / cft_search_reference（33→35），CLI/HTTP/webhook/MCP 四传输同源；
  新配置键 reference_dir（自动化白名单内），契约与符号地图镜像全部同步。

### 示例图补帧与封面

- 补帧失败原因细化（原图超限/网络/非图片/过小）并报到界面；原图超单张上限时自动改用 CDN 显示档重试
  （实测 22MB PNG 原图对同一张几百 KB 显示档），降档也失败时如实报真实原因。
- 本地原图查看统一按显示档重编码（默认 1440/q80），原图字节一个不改；旧 4096/q94 大预览读取时按当前档重编码。
- 瀑布流卡片无本地封面时用多图预取第 0 帧立即点亮主位，重排后从缓存回填；轮播主位空白时从第 0 帧起播；
  hover 接管不再被自动清扫误杀。

### 回归

- 新增 tests/test_reference_library.py（37 例）、tests/test_reference_bridge.py（27 例，桥→webui→sqlite 全链路）、
  tests/test_reference_page.cjs（22 例真实 Chromium）；test_ui_preferences 导航断言随新页签更新。
- 独立复核修复：starred=0 误过滤、缩略图并发写坏改原子落盘、GET 分发 TypeError 误报 400、
  移动集合守卫错位、导入遮罩不再静态复用 .rd-mask（曾致全应用快捷键失效）、详情占位类名歧义。
- 全量 pytest 通过、符号地图校验通过、扩展受影响 cjs 套件全绿（test_page_transport 13 / batch 32 / parity 31 等）。

## v2.13.2：下载页单屏布局、窗口拖拽性能与详情图磁盘优先（2026-11-08）

> 桌面端 2.13.1 → 2.13.2；Chrome 扩展保持 2.8.2，Firefox 扩展保持 1.9.1。

- 下载管理页锁成单屏：队列/历史面板内部滚动，344 行时页面高度 26,564px → 768px；
  修复 `html body #dlTable th` 的 relative 覆盖 sticky 导致表头滚走；默认列宽按窗口等比压缩。
- 普通主题不再串入 Endfield 装饰（TRANSFER QUEUE、重复添加下载、选择提示）；HUD 归位，
  「移除已完成」保留；Endfield 四按钮/无复选框/自动归档行为不变。
- 任务表刷新改签名比较，字段不变不重铺 DOM；列宽拖拽 rAF 合并、ResizeObserver 限 8 次/秒；
  窗口移动期间着色器停 resize 且限 30fps，松手补最终尺寸；瀑布流加 content-visibility。
- 详情页远端静态封面命中磁盘 512px 缩略图时直接内联，第一屏不再回源；未命中仍按原链路补图落盘。
- 回归：新增 2 项详情缩略图缓存用例；Endfield 5 组 CJS 与下载页布局/排序用例通过；
  全量 pytest 2211 通过 / 3 跳过 / 3 失败（3 项均为基线既有）。

## v2.13.1：付费/未解锁模型不再入队，403 不再占任务表（2026-11-08）

> 桌面端 2.13.0 → 2.13.1；Chrome 扩展保持 2.8.2，Firefox 扩展保持 1.9.1。

- 入队前付费闸：`availability`、版本级 `paidAccess`、模型级 `hasActivePaidAccess` 任一命中即不建任务，
  返回 `paid:true` + 截止时间；判据覆盖「网页 Public、文件付费」这一类。
- 被拦记录只进 `download_queue_stats.paid_skipped`，不占任务表；手动「仍要下载」与
  `cft_download_model` 的 `allow_paid=true` 才放行。
- 403 文案改成「需付费/未解锁」并保持不重试；历史 `HTTP 403` 任务在列表里按同一文案显示。
- 关页监控仍只关闭「对应 versionId 确认 downloaded」的页面；付费/未下载/其他版本页面保留。
- 回归：新增 5 项付费闸用例；下载/自动化/桥 395 项通过，两项既有 BundleCaps 失败与本次无关。

## v2.13.0：自适应并发上限 10 文件 × 16 连接、全局硬顶 320（2026-11-08）

> 桌面端 2.12.1 → 2.13.0；Chrome 扩展保持 2.8.2，Firefox 扩展保持 1.9.1。
> 2.12.2 只有源码修复未出 EXE，本版一并打包。

- 新增 `download_auto_tune`（默认开）：45 秒窗口实测吞吐，升档须相对提升 ≥8% 且绝对 ≥0.08 MB/s，
  否则回滚并冷却 300 秒；HTTP 429 立即降档，超时/断流累计 3 次降档，HTTP 403 视为付费/地区限制不参与降档。
- 上限放宽：`max_concurrent_downloads` 1–32（默认 5）、`download_connections_per_file` 1–16（默认 4）；
  全局硬顶 `CONNECTION_HARD_LIMIT=320`。自动模式从 5×8 基线逐档升到 10×8、10×16，升档后 3 个窗口无任务使用则撤销探针。
- `download_queue_stats` 增加 `auto_tune` 快照（档位/基线/原因/冷却/失败计数/窗口吞吐）。
- 自动化配置白名单新增 `download_auto_tune`，两个上限同步放宽到 32 / 16。
- 包含 2.12.1 任务列表修复（活跃优先、状态列排序、全选、移除已完成）与 2.12.2 回执限长
  （`cft_control_tasks all:true` 只带前 40 个 id + `ids_truncated`）。
- 回归：新增 7 项自动扩缩容用例、16 并发分段用例、60 任务回执用例与 7 项任务列表浏览器断言。

## v2.12.2：AI 批量任务回执限长，避免大列表 JSON 被截断（并入 2.13.0 EXE）

- `cft_control_tasks` 的 `all:true` 回执只带前 40 个 id，并标记 `ids_truncated`；`affected` 仍是完整数量。
- 起因：110 个任务时回执约 8KB，AI 文本预算截断后整段 JSON 无法解析；动作本身已执行，但调用方会误判失败。
- 新增离线断言：60 个任务时 `affected=60`、`ids` 长度 40、`ids_truncated=true`。

## v2.12.1：下载任务列表默认活跃优先，状态列可排序（2026-11-08）

> 桌面端 2.12.0 → 2.12.1；Chrome 扩展保持 2.8.2，Firefox 扩展保持 1.9.1。

- 任务列表默认按状态分层：下载中/等待重试/等待中/已暂停/失败/已取消在前，已完成沉底；同状态保持原队列顺序，不改变真实排队优先级。
- 「状态」表头可点击切换升/降序并显示箭头；默认活跃优先，再点切换为已完成优先。
- 表头新增全选框，支持全选、取消全选和半选状态，行复选框与选中行同步。
- 接通「移除已完成」：确认后只从任务列表移除已完成项，下载历史与模型文件保留；保存失败会明确提示。
- 回归：新增 7 项浏览器断言覆盖排序/全选/移除；下载后端 64 项通过；两项旧 UI 用例的失败已在基线 618d17b 复现，与本次改动无关。

## v2.12.0：批量入队不再拖死界面，下载改成 5 文件 × 4 连接（2026-11-08）

> 桌面端 2.11.0 → 2.12.0；Chrome 扩展保持 2.8.2，Firefox 扩展保持 1.9.1。

- 批量提交不再每条 URL 起一个线程：入队固定为单工作线程、上限 2000 条，满了明确回报「队列已满」。
- 任务落盘改成 0.8 秒合并写；`meta`/`postprocess` 等大块元数据移到 `history_assets/*.task.json` 侧车，
  任务表从实测 3.8MB 降到百 KB 级，启动时自动补回内存，老任务不需要手工迁移。
- 单文件分段下载：默认 5 个文件同时下、每个文件 4 条 Range 连接（可设 1–8），全局最多 64 条连接；
  小于 8MB 或服务器不支持 Range 时自动回退单连接。断点、暂停/继续、取消清理、SHA256 校验和合并全部沿用原有安全语义。
- `cft_control_tasks` 增加 `affected` 与实际 id 列表；`start_all` 会主动补足下载 worker。
- 新增 `download_queue_stats`（RPC 可调）与 `cft_diagnostics` 的 `download_queue`：线程数、入队深度、连接预算、任务表大小一眼可见。

## v2.11.0：合并上游 v3.0.0–v3.0.9，本地能力与版本轨不变（2026-11-08，基线 b96ed1e）

> 桌面端 2.10.2 → 2.11.0；Chrome 扩展保持 2.8.2，Firefox 扩展保持 1.9.1。

- 并入上游的界面性能档位与前后台降帧、原生异步窗口拖动、工作流 Atlas、模型卡片外观与翻页、下载批次/历史分组、更新选择与白名单等改进。
- 保留本地能力：14 套本地主题（另加两套终末地主题）、扩展的归档/依赖/下载状态链路、媒体资源库、下载警告与类型分流、AI 契约与安全关闭语义。
- 修复跨模块交叉问题：Endfield 图标装饰回退、经典主题模型筛选栏布局、模态关闭残留节点、快捷键被关闭中遮罩吞掉、图片查看器胶片条样式。
- 回归：pytest 2103 通过（1 项基线既有失败）、CJS 套件全绿（`test_ui_preferences` 357 项）、扩展真加载通过、符号地图校验通过。
- 上游各版本原始说明保留在 `docs/releases/v3.0.x.md`；本文件继续记录本地版本轨。

## v2.10.2：扩展的开关与归档历史改由桌面端持有，浏览器重置不再清空

> 状态：已实现，全量回归与真机端点验证见 §4；三个 EXE 已重打并完成冻结包真机验收。
> 桌面端 2.10.1 → 2.10.2，Chrome 扩展 2.8.1 → 2.8.2（`key` 保留，扩展 ID 不变，原地重载）；
> Firefox 扩展保持 1.9.1——它没有配置模块、没有归档链路，parity 门禁也不允许它出现归档能力。

1. **为什么动**：用户的默认浏览器反复被重置。实测（2026-11-01）重置后 Chrome 与 Edge 的
   `Secure Preferences` 里扩展 ID 命中数为 0，而扩展的九个开关与「归档历史」只存在
   `chrome.storage.local` / IndexedDB 里。下载本身由本机桥执行，文件与下载历史都在磁盘上不受影响，
   **丢的是扩展自己的状态**：`sendModelToSoftware` 这类一旦回落到默认值会静默改变行为的开关、
   以及那份「哪些版本已经归档过」的记录。
   更糟的是这条历史此前是**只写不读的死端**：`importJson` 全仓零调用方，桌面 Python 与 `web/*.js`
   对 `_civitai_archive_history.json` 0 命中——磁盘上写了镜像，但没有任何东西读它，实测那份镜像只有 1 条记录。

2. **所有权上收**（契约 `docs/ext-state-contract.md`，唯一事实源）：
   - 九个开关进 `user_config.json` 的嵌套键 `ext_config`，校验表在 `config.EXT_CONFIG_DEFAULTS` /
     `sanitize_ext_config()`。选它而不是另起文件：备份、恢复点、审计、数据目录迁移四条既有链路已经覆盖这个文件。
   - 归档历史进 `ext_archive_history.json`，同时登记进 `app_state.STATE_FILES`（纳入备份/恢复点/自检）
     与 `data_storage.JSON_NAMES`（纳入数据目录迁移）。
   - 新端点：`GET/POST /api/ext/config`、`POST /api/ext/history/append`、`GET /api/ext/history`。
     写侧沿用扩展来源二次校验 + 逐路由体积上限（8 KiB / 16 KiB）+ 413 前排空；读侧沿用全局来源白名单。
     合并语义与扩展侧 `importJson(merge=true)` 逐字对齐：`modelId@modelVersionId` 为键，新 `archiveTime` 胜，
     上限 2000 条淘汰最旧。
   - **新加的闸门**：`fallbackDirPrefix` 会被拼进 `chrome.downloads.download({filename})`，含 `../` 或盘符
     就能把文件写到下载目录之外。此前这个值只由扩展自己的 storage 挡着，现在由服务端校验：
     只允许字母数字与 `._-` 与内部空格，禁路径分隔符、禁以 `.` 开头、禁 Windows 保留设备名，非法即回落默认值并回 `warnings`。

3. **扩展侧降级为缓存**（Chrome 2.8.2）：SW 醒来同步一次（限流 10 分钟，时间戳存 storage 而非内存——
   MV3 的 SW 几十秒就可能重起一次），把桌面值写回 `cft_config_v1` 并记快照；content script 与 offscreen
   的读取路径一行没改。本机被外部改过的键按快照差集识别，**先推后读**，避免离线编辑被在线拉取静默覆盖。
   归档记录改走 `POST /api/ext/history/append`；IndexedDB 为空时才 `GET /api/ext/history` 回填
   （这条让 `importJson` 第一次有了调用方，死端接活）。桥不通或桌面端 <2.10.2 回 404 时，
   整体退回上收前的行为：开关只用本地值，历史继续写归档根镜像，不报错也不静默改值。

4. **回归与真机**：
   - 新增 `tests/test_ext_state.py`（42 项）、`tests/test_browser_ext_state.py`（31 项，真起桥打 HTTP）、
     `tests/test_ext_state_sync.cjs`（13 项，含「老桌面端退回镜像」「两条通道都没落成要留痕」）。
   - 全量 Python：`python -m pytest -q --ignore=.test_tmp` → **2100 passed / 3 skipped / 457 subtests**（105.91s）；
     仅 `test_browser_bridge.py::BundleCapsTest` 两条失败，已按同参数在 HEAD `0f34812` 复跑对表——
     **同两条用例、同两处行号（:1326 / :1341）同样失败**，是这批改动之前就存在的顺序依赖 flaky，不是本次引入。
   - 扩展 `.cjs`：`tests/` 下 **47 个文件全绿**（`PLAYWRIGHT_PATH`/`PLAYWRIGHT_BROWSERS_PATH` 指向 `.tools/`；
     未开 `CFT_EXT_REAL=1` 的 headed 真扩展加载段，那部分按既有约定 SKIP）。
   - 真机（源码模式起桥，version 回 `2.10.2`）：`GET /api/ext/config` 回九个键；PATCH 把 `maxPics:5000` 钳到 1000、
     `fallbackDirPrefix:"../outside"` 回落默认并出告警、`api_key` 作为未知键被忽略；改完再 GET 与新值一致；
     追加一条归档记录后 `total=1`，重放同键旧时间戳 `changed=0`；记录里的 `cookie` 字段没落盘；
     网页来源 POST 403、超 8 KiB 413（带 `limit_bytes`）、`limit=3000` 400。
   - 存量救回（真实数据，只读）：用临时数据目录跑一次性导入，从 `D:\C站\_civitai_archive_history.json`
     成功救回那 1 条（`Re-Zero Anime Style - Character Lora - H3`，`imported=1`）。
   - 冻结包真机（三个 spec 已重打，`dist/CivitaiFreeToolWeb.exe` 内嵌 `FileVersion=2.10.2`；
     副本放 `.tools\smoke_all`，`preflight` 判定写入点就在隔离目录，正式 `dist/user_config.json`
     全程未被写、也没有 `ext_config` 键）：`/api/health` 回 `version=2.10.2`；
     `GET /api/ext/config` 回九个键 + `source=desktop`，证明 `ext_state` 随 `webui` 的顶层 import 进了包
     （静态分析没漏，不需要补 `hiddenimports`）；PATCH 里 `maxPics:5000`→1000（范围钳制属归一化，不出告警，
     只有类型/枚举/不安全前缀才出告警）、`"../outside"`→默认值并出告警、`api_key` 作未知键被忽略、
     `globalConcurrency:7` 原样收下；网页来源 403、超 8 KiB → 413 带 `limit_bytes=8192`、`limit=3000` → 400；
     归档记录重放旧 `archiveTime` 得 `changed=0` 且 `imgCount` 仍是 3，记录里的 `cookie` 没落盘。
   - 同批既有门禁：5 个前端资源与源码 SHA-256 逐字节一致；MCP `--selftest` 回 `app: ok version=2.10.2`
     （core 22 工具）；`limits` 三件（普通端点 413 / 大体积工具过闸后报 `invalid_argument` /
     SSE 8 条接入 + 第 9 条 429 带 hint）；`config-roundtrip save_raw_json` 翻转与恢复都确认。
   - 收尾只动归属可证的进程：先 `--dry-run` 核对 `image_path` 在隔离目录内且 `health.pid` 一致才杀；
     冒烟自启的 MCP 侧车仍占 47532，按同样路径判据单独停掉后两个端口都释放——
     不清就会把下一次「正式版自启是否正常」的判断带偏。
     副作用如实记录：冒烟实例把 MCP HTTP 令牌刷新到了共享的
     `%LOCALAPPDATA%\CivitaiFreeToolWeb\mcp_http_token.txt`（数据目录没越界，但令牌文件是公用的；
     客户端按文件读令牌，正式版启动会重写它）。
   - 未覆盖（如实记录）：「浏览器里删掉扩展 → 重新加载 → 状态自己回来」这条主判据需要用户重新加载扩展
     后才能真机走一遍（截至本批完成，用户浏览器里的扩展仍处于被重置状态）。
     桌面端设置界面没有这九个开关的编辑入口（今天也没有），本批不加 UI。
     `ai_flow_audit.py` 在隔离目录下有 1 个阻塞项「文件操作（预览/移动/浏览）——模型库为空」，
     是空库的环境前置，不是本批缺陷。

5. **升级方式**：替换 `CivitaiFreeToolWeb.exe`（同批重打 MCP/CLI）；扩展原地重载即可，
   不需要移除或重新选目录。数据目录、下载历史与既有模型库都不动，本批不迁移任何已落盘文件形状。

## v2.10.1：点名的文件按扩展名放行，异步入队失败不再静默

> 状态：本地已实现、全量回归通过，并已重打 EXE 用真模型补齐；尚未提交、未推远端。
> 桌面端从 2.10.0 升到这里——同一批评测里改过工作树就不能再复用旧版本号重打（v2.6.32 静默发旧包的坑）。

1. **`type=Other` 的真权重此前一律下不动**：Civitai 的 `files[].type` 由作者手填，实测有模型把
   284 MB 的 `.safetensors` 标成 `Other` 且同时打 `primary`（模型 2986532 / 版本 v8.0，同版本还挂一个
   `Config` 的 json）。`model_files()` 先命中 `ATTACHMENT_FILE_TYPES` 才轮到扩展名兜底，而 `other`
   就在附件表里 → 那句「未知类型按扩展名放行」是死代码，整只版本被判
   「该版本没有可下载的模型权重文件，未自动下载附件」，显式带 `fileId` 也一样。
   **只在调用方已经点名一个文件时放宽**：`model_files(version, explicit_file_id=…)` 改按扩展名
   （`WEIGHT_FILE_SUFFIXES`）判定，点名的 `.zip` / `.json` 仍一律拒绝并给明确文案；不带 fileId 的
   路径（文件选择弹窗、`multi_file_download`、`pick_file` 主模型判定）判据逐字不变。
   命名链路上两处 `model_files()` 调用（`_variant_suffix` / `_download_filename`）只关心「有没有并列变体」，
   改走容错的 `_downloadable_variants()`，否则放行之后仍会在命名处炸回原报错。

2. **异步提交失败必须留痕**：`dl_submit_url` / `dl_enqueue_url` 先回 `started:true`，后台线程里
   `_enqueue_one` 返回的 `ok:false` 只落进没人再读的 `_parse_state`——上面那只模型提交后
   任务行、下载历史、error.log 三处零痕迹，只能靠把 76 只逐只对账磁盘才发现。
   现在非「用户取消文件选择」的入队失败一律 `log_error("download_submit", …)`，带上原因与 URL。

3. **下完一批模型后按名单关闭 C 站标签页**（`POST /api/ext/tabs/close`，扩展侧执行）：
   桥只有回环端口、没有反向通道，所以指令搭在索引上报的响应里（与 `dev_reload_at` 同一套路），
   扩展下一次心跳取走、`chrome.tabs.remove` 执行、结果随下一次上报回传。
   安全边界写死在两侧：只认**显式 tabId 白名单**（整数、≤500、去重），逐条对照当前索引，
   对不上的进 `refused` 而不猜；URL 必须仍是 `civitai.com` / `civitai.red`（CDN 子域不认）；
   索引超过 150 s 未上报直接 `409`；`confirm` 必须是 JSON `true` 才入队，否则只做 dry-run；
   单槽指令 120 s 未取走即作废。扩展执行前再 `tabs.get` 复核一次 URL，回执只带 tabId 与原因常量。
   实测：569 个标签页的浏览器，白名单关闭 119 个 C 站模型页，**0 跳过 0 失败**，
   保留的 6 只与 439 个非 C 站标签页一个没动（剩余 5 个非模型 C 站页面不在索引里，需另行处理）。

## v2.10.0：示例媒体摊进窝根、视频不再静默截断、底模认得出

> 状态：**本地已实现、全量回归通过，并已重打 EXE 做真机验收；尚未提交、未推远端**。
> 桌面端从 2.9.0 升到这里，是因为工作树含本批未发布改动——同版本号重打会产出不同字节的包
> （v2.6.32 静默发旧包的同款坑）。
> 契约见 `docs/example-media-flatten-contract.md`；AI 契约保持 33 工具 / 21 事件不变。

1. **示例媒体摊平进窝根**：帧文件不再住 `<主干>.images/` 子目录，改成与权重同窝同级的
   `<主干>_image_NN.jpg` / `<主干>_video_NN.mp4`。主干前缀是归属判据（`_SIDE_EXTS` 把全部图片
   扩展名算附属扩展名，裸名 `image_01.jpg` 在一窝多版本时无法归到某个权重）。序号语义一字未改：
   同序号的 `image_NN` ↔ `video_NN` 仍是「这张静图就是那条视频的首帧」的唯一依据。
   命名、归属、新旧形状并读只有一处实现（`example_media.py`），30 多个消费方（详情、瀑布流、
   封面、补帧、抓帧回传、改名、移动、归档、回收、清理计划、内容索引、资源库、视觉层、AI 投影）
   全部改为调它，不再各自拼正则。
   **存量 `.images/` 目录不搬家**（用户 2026-10-29 决定：那些也能用）——读侧两种形状一起认、
   同序号新形状优先；写侧绝不再建那层目录；重解析点一律不跟随。

2. **摊平是契约变更，不只是改路径**：归档把帧当同一 bundle 一起搬（清单沿用「主干之后的尾巴」，
   旧清单仍可读）；资源库不再把归得到权重的帧收成员；清理计划与内容索引继续剪掉 `.images/`；
   回收授权只发给 `.images` **目录**，散在窝里的帧不许被孤儿清单端走。唯一性守卫把帧也算占位
   ——帧没有 versionId 可判「是不是同一版」，同主干两版本互覆盖只能另开一层。

   顺带改掉一条老的不安全默认：设置页的「清理示例图」以前对历史目录用 `shutil.rmtree`、
   对新落进窝里的帧用 `os.remove`——**永久删除**。现在两种形状一起走回收站
   （`_recycle_to_trash` / `posix_compat.trash`），回收失败的项原样保留并如实报
   `failed`/`failed_names`，界面文案列出「目录 N 个 + 帧 M 张」再要确认。

3. **视频全下 + 截断必须上报**：`video_limit_per_model`（默认 0=不限）取代写死的 3 条上限，
   磁盘余量闸与单条体积闸不受它影响。被任何一道闸挡掉的条数写进任务行 `postprocess.media`、
   补帧进度与设置的说明文字，不再出现「9/9 全是视频的示例只落 3 条，界面照样写补帧完成」。
   跳过与失败分成两本账：落点是链接、余量不足只算跳过，不再同时计一次失败。

4. **底模认得出来**：`baseModel` 进下载历史列（快速路径以前不读快照，导致库里 `base_model` 全空），
   `model_routing.base_model_family()` 把 C 站 33 种写法归一成家族键（认不出的保留原文+CJK 安全
   slug，不硬塞一个错的），状态、详情、模型行、AI 投影都带 `base_model_family`；
   `cft_describe_model` 的 data 与文本投影同时给出原文与家族（判「这只 LoRA 能不能装进某条工作流」
   不该靠调用方对原文做字符串包含）。真机实测侧车原文「Wan Video 14B i2v 480p」→ `wan2.1`，
   与「Wan 2.1 i2v」落进同一个家族，能一起筛、一起判可装性，而原文仍保留（i2v/t2v 的差异只有原文分得出）。

5. **modelspec 头部元数据（默认关）**：`modelspec_inject` 打开后收尾往 safetensors 头写
   `modelspec.*` / `ss_*`（认不出底座就不写 architecture——编一个错的比不写更坏）。
   **改头 = 改字节**，所以改写前那份哈希同时登记在文件头 `modelspec.original_sha256` 与
   `<名>.json` 里；体检与 verify 认这枚锚，把「我们自己的改写」报成
   `sha256_modelspec_annotated`（info）而不是「文件可能损坏」，伪造的锚仍然判 mismatch。
   第二次改写绝不覆盖已登记的锚。数据段起点保持 8 字节对齐，长度前缀只算头 JSON 自己。

**回归数字**：全量 Python **1923 passed / 8 skipped / 452 subtests**（127.47s；收集 1928 项，
HEAD `96a7951` 是 1831 passed / 7 skipped、收集 1835 项）。新增 `tests/test_example_media.py`、
`tests/test_modelspec_meta.py` 两个契约测试文件。浏览器 `.cjs`：`ui_preferences` 356、
`masonry_carousel` 23、`download_extras` 27、`download_safety` 9、`download_binding` 9、
`download_failure_ui` 7、`media_similar_ui` 8、`media_duplicates_ui` 7、`page_deps_popup` 12、
`model_status_ui` 11、`tab_index` 6、`firefox_parity` 31、`extension_batch` 32 全通过；
`masonry_appearance` 22 项在**干净 HEAD 工作树**里同样约 1/3 概率红（既有 flaky，不是本批引入）。
`firefox_parity`/`extension_batch` 起先是真红：两个扩展 README 标题还停在 2.7.0 / 1.8.0，
manifest 已经升到 2.8.0 / 1.9.0 —— 按 manifest 对齐后转绿。

**打包与真机（2026-10-29）**：Web + MCP 两个 spec 重打为 **2.10.0**（CLI 是纯 stdlib 客户端，本批没碰它的代码，
不重打）。隔离副本六阶段全绿：`preflight isolated=true`、`wait-health version=2.10.0`、
5 个前端资源与源文件 **SHA-256 逐字节一致**（`app.js` 508020 B / `bc7630552cf6b68c`）、
MCP `--selftest` 退出 0（core 22 工具、`app: ok version=2.10.0`）、`limits` 1.2MB→413
`limit_bytes=1048576` + 大体积工具过闸 + SSE 8 接受/第 9 个 429、`config-roundtrip` 翻转后恢复原值。
`spec` 里补了 `example_media` / `modelspec_meta` 两个 hiddenimport——`modelspec_meta` 只在收尾与体检里
懒加载，历史上 `vision_api`/`ai_content` 就是这么在打包后才炸 `ImportError` 的。

然后用正式包真下一只模型（`models/2985458` 的 `motion_speed_slider_mmh3_v1.safetensors`，4.1MB）：
8 条帧全落窝根、没建 `.images`，同窝里 10-28 那批存量的 `..._v1.1.images\` 原样未读未写，
两版本的帧靠主干前缀各自认领不互抢；`video.added=4 / skipped_cap=0`、
`history.baseModel="MiniMax H3"`、状态与 `cft_describe_model` 都带 `base_model_family="minimax-h3"`、
SHA256 校验 `verified`、`modelspec` 那一档没跑（默认关得到证实）。
明细见 `docs/example-media-flatten-contract.md` §7.2。

## v9 批次（未发布）：下载与落点基础修复

> 状态：**本地已实现并回归，尚未提交、未推远端、未重打便携包**。
> 本批不加新面板，回到下载工具最基础的两件事：文件最终落在哪、下完能不能安全用。
> 契约见 `docs/next-five-features-v9-contract.md`；AI 契约保持 33 工具 / 21 事件不变。

1. **落点统一，显式目标优先**：优先级改为「单任务显式（更新/归档/保存到列）> 有效全局下载目标 >
   类型分流 > 默认下载目录」。设置页/下载页选了「下载目标文件夹」后，桌面下载、扩展提交、图片页
   都直接放进该目录，不再被自动分流静默改到 ComfyUI 类型目录；清空目标即恢复分流。
   目标目录被删/不可达时入队直接失败并说明原因，队列里的任务在开始时报「保存目录不可用」，
   **绝不静默回落到别的目录**。`comfyui_models_root` 只要有效就并入模型根（不再要求分流开启），
   文件夹选择器、模型扫描与可见性判断口径一致。初始化引导在模型目录步骤只读识别 ComfyUI 根
   （至少 2 个类型标记目录），用应用内确认框询问是否开启按类型分流，取消保持原样。

2. **全入口查重与不覆盖落盘**：`_enqueue_one`、`parse_urls`、图片页批量下载、依赖补齐四条入口
   统一查重：计划落点已有同名文件、队列中同版本/同文件、下载历史已完成且文件仍在、模型库
   同版本同文件名、内容哈希索引命中，任一命中都跳过并给出已有路径；不建任务、不写 `.part`。
   下载完成改名改用「不覆盖」语义：Windows `os.rename`（目标存在即失败）、POSIX `os.link`
   （不存在才创建）；目标已存在且内容相同则丢弃临时文件，内容不同则报冲突并保留完整 `.part`。
   SHA256 校验失败不再改名、不再覆盖旧文件，错误信息明确写出完整内容留在哪个 `.part`。

3. **`.part` 续传身份校验**：每个临时文件旁写 `.part.meta`（URL 指纹、期望 SHA256、总大小、
   ETag/Last-Modified、更新时间），不落完整签名 URL。续传前校验 URL、期望哈希、大小与
   响应 `Content-Range`/`ETag`/`Last-Modified`；旧版无身份信息的 `.part`、超过总大小的
   `.part`、HTTP 416、服务器忽略 Range 或续传后哈希不符，一律保留旧文件为 `.part.stale-时间戳`
   并自动干净重启一次（仅一次），绝不把未知内容拼进新文件。重启后仍失败才报错，失败诊断
   仍按原分类展示。

4. **下载前预检**：入队/依赖预检共用同一套落点检查——最近存在祖先可写、按卷剩余空间
   （10% / 64MB 余量）、含侧车（`.civitai.info`/`.json`/封面/评论/`.images/`）的最长路径
   （UTF-16 单元 >259 阻断）、落点是否在模型管理/ComfyUI 目录内（不在则警告但不阻止）。
   多文件版本在父级先按总大小做一次空间预算，空间不足整批不入队，避免逐个下到一半才失败。
   预检只读：不建目录、不建任务、不联网。

5. **下载完成自动入库与可见性**：下载收尾（元数据/封面等）完成或 `move_file_to` 成功后置
   「模型列表脏位」；进入模型页时若脏位为真自动触发现有 `scan_models()`，扫描开始即清脏位，
   扫描失败保留脏位下次重试；资源库扫描进行中时只置脏位、不并发全量 walk。分流开启时
   `comfyui_models_root` 并入模型管理扫描（互相嵌套的根去重，条数不翻倍），分流落点不再
   「下完却看不见」。收尾后检查落点：
   在模型管理目录内不提示；在 ComfyUI 根但不在模型目录提示「ComfyUI 可能可见，模型列表看不到」；
   两者都不在提示「模型列表和 ComfyUI 可能都看不到」。警告写入任务 `visibility_warning`
   并在下载行显示「位置不可见」徽章；**只警告，不自动移动、不自动加根**。

**回归数字**：全量 Python **1831 passed / 7 skipped / 452 subtests**（177.72s）；浏览器假桥
`test_ui_preferences.cjs` 356、`test_download_extras.cjs` 27、`test_download_safety.cjs` 9、
`test_download_binding.cjs` 9、`test_download_failure_ui.cjs` 7 全通过。`test_ui_preferences.cjs`
重写的 5 张截图已还原，未混入本批改动。

## v2.9.0：运行状态、以图找相似、失败诊断、静态体检、手动合集、按模型分组落点、示例图随下载

> 状态：**本机已重打 EXE 与扩展，尚未提交、未推远端、未发 Release**。

1. **ComfyUI 队列与设备状态**：资源库「运行状态…」浮层只读读取 `/queue` 与
   `/system_stats`：运行中/排队中任务、模型、节点数，以及 ComfyUI/Python 版本、
   设备显存与系统内存占用。两个端点各自 3 秒超时、独立容错，一个失败不影响另一个；
   队列畸形条目只计数，单段最多 50 条、模型最多 10 个、设备最多 8 个，缺失值一律
   `unknown`。刷新只重发只读请求；不提供取消、清队列、重跑或提交。
2. **媒体库以图找相似**：资源库详情新增「找相似…」，复用 v7 的 dHash 指纹缓存，
   从当前图片出发按汉明距离找最接近的已入库图片。目标优先复用指纹，候选按修改时间
   倒序补算（单次 500 张 / 8 秒），排除自身，最多返回 50 张；距离 ≤8 标「很接近」、
   9–16 标「接近」，>16 不进入默认结果。面板明确说明这是感知哈希（缩放/重编码/轻微
   调整），不是语义相似；点击匹配项打开既有详情，不提供删除；唯一写盘是指纹缓存。
3. **下载失败诊断**：下载历史新增「失败诊断」浮层，把失败任务按 SHA256 不一致、
   下载受限、磁盘空间不足、改名失败、401/403/404/429/5xx/其他 HTTP、网络中断与未知
   共 12 类归类，给出原因、建议与「可否重试」。错误文本先移除 URL 凭据/查询串/片段、
   本机绝对路径、token/API Key/Bearer 再截断；结果不含落点路径与 URL。最多分析 500 条、
   返回 200 条；只读，不自动重试、不修改下载任务。
4. **工作流静态体检**：工作流库新增「静态体检」视图，支持 UI（`nodes`+`links`）与 API
   （`class_type`）两种格式，检查重复节点 id、悬空连线、非法 slot、绝对路径（排除 URL）、
   空提示词、孤立节点与注释节点接线；只报告节点 class/id，不回显原值。单文件 5MB、
   单次 800 文件、每文件 100 条问题、最多列出 200 个问题文件，按修改时间+大小做进程内
   缓存；只读，不自动修复、不执行、不联网。
5. **手动合集**：资源库 schema 升到 v3，新增 `collections` 与 `collection_items`
   （名称 1–40 字符、大小写不敏感唯一，上限 100 个）；迁移只建表/索引并置
   `user_version=3`，不改既有条目与标签。资源库「合集…」浮层支持新建/重命名/查看/
   加入已选/移出已选/删除，写操作均先预览或确认，取消零写入；筛选栏显示可清除的合集
   徽章。合集计数与筛选只统计在场条目；清理缺失索引行同步删除关联，缺失行重连时复制
   合集关联。智能相册筛选白名单同步接受 `collection_ids`。只写资源库索引，不复制、
   不移动、不删除文件；合集随资源库数据库进入既有备份/恢复。
6. **分流按模型分组（`route_model_group`，默认开）**：起因是实战调演——C 站一个模型挂多个底座
   与多套风格（模型 2947136「鲸鱼娘-DeepSeek Whalegirl」：MOSS Image / Anima / Krea 2 / Qwen 2.1
   共 7 个版本，每版一个权重文件），旧形状把同模型的版本散成 `loras\` 下互不相干的平行目录。
   现在落点是 `<comfyui_models_root>\<类型key>\<模型名>\<文件名>`：同模型聚进一个窝，
   权重与它的 `.civitai.info`/`.json`/封面/`_评论.txt`/`<名>.images` 全部**同窝同级**，
   点一次模型就能看到图（落点形状本身被用户推翻过一次，见第 11 条）。判定语义一个字没动（safetensors 头 > C 站类型 > 文件类型 > 底座兜底，
   判不出照样不分流，`<类型key>` 不存在照样绝不新建）。新增两条守卫：窝名归属（窝里侧车登记的
   `modelId` 是别人时自动另开带模型 ID 的窝，不合流）与总路径长度（先收缩目录名预算、
   收到下限仍超长就判不分流并写明原因，**绝不为凑长度改文件名**）。关掉 `route_model_group`
   逐字退回旧形状。设置页、自动化配置白名单、`cft_diagnostics` 的 `routing.model_group` 都能看见它。
   契约见 `docs/route-model-group-contract.md`；阶段二「一条链接提交整模型全部版本」尚未开工。
   新增用例 29 个（16 个测试函数，脏名参数化 14 条），改写 12 处旧形状断言；
   全量 Python **1852 passed / 7 skipped / 438 subtests**（121.03s）。前端真跑
   `test_ui_preferences.cjs` 356、`test_download_binding` 9、`test_download_extras` 27、
   `test_download_safety` 9、`test_page_deps_popup` 12、`test_firefox_parity` 31、
   `test_extension_batch` 32 全通过。本批未提交、未推送、未重打便携包；
   真机验过之后落点形状又被用户改成两层（第 11 条），那一条的复验数据写在第 8/9 条与
   `docs/releases/v2.9.0.md` 的验收段。
7. **整模型全部版本（扩展「展开其他版本」）**：一个 C 站模型可以挂几十个版本（不同底模、不同风格），
   但扩展的行只按打开的标签页生成，想整模型一起下就得一个个开标签页。现在模型行上有「展开其他版本（N）」：
   展开把该模型其余版本补成**同一种可勾选行**（同一个 key 口径、同一套选择/发送/本机状态徽章，
   URL 仍是 `models/<id>?modelVersionId=<v>`），勾选后照旧走「发送选中到 CFT」逐版本提交；桌面端按
   第 6 条的分组落点把它们聚进同一个模型窝。**零新增后端工具/事件/传输层**（契约仍是 33 工具），
   零自动下载：展开不请求、不勾选不提交，提交仍要用户点按钮。详情没缓存到的版本如实显示
   「另有 X 个版本详情未缓存」，体积缺失显示未知，绝不写 0 冒充免费。Chrome 与 Firefox 同一份逻辑
   （`lib/enrich.js` 两份文件保持逐字节一致，`projectSiblings`/`siblingHiddenCount` 有纯逻辑用例）。
   **未验**：这条 UI 路径只在假桥 + 真 Chromium 的既有用例里跑过（page_deps 12 / firefox_parity 31 /
   model_status 11 / extension_batch 32 全绿），没有真机加载扩展点过一遍，也没真下过任何版本。
8. **示例图随下载补齐（`max_images_per_model` 从死开关变成真开关）**：实战调演第二次踩到——模型
   2947136 每个版本的 `.civitai.info` 里有 10 张示例图，盘上却只有 1 张 `.preview.png` 封面，连
   `<名>.images` 目录都不存在。根因两条，都不是"循环写坏"：① 下载收尾只有 `cover` 阶段，示例图
   过去只有**打开详情**（`images_dir_autofill` 后台补帧）或手点**「下载全部示例图」**才会落盘，
   而扩展/桥发起的下载永远不会打开详情；② 设置项 `max_images_per_model`（默认 5）**全仓没有任何
   实现读取它**，也不在设置面板里，是个纯摆设。现在：收尾新增 `examples` 阶段，下载完成就把该模型
   的示例图排进补帧链路（同步只 1 个任务、串行 1 张、已存在即跳过、目录守卫照旧）；闸门被占时后来的
   模型**排进队尾**（上限 32）而不是被一句"稍后再说"丢掉——否则批量下载只有第一个模型补得到；
   `max_images_per_model` 真正限住两条自动路径（0=两处都不补，只留封面），手动「下载全部示例图」
   按字面意思不受限；`config.py` 补上 0–200 钳位；设置面板加回这一行。`cft_repair_model` 的 stages
   同步接受 `examples`，重跑时**同步**落完再写完成标记（异步排队会让 AI 误判已补完，与视频那段同理）。
   mp4 仍由 `video` 阶段独占：那条链在跑时补齐链路只补静帧与视频首帧（`want_videos=False`），
   否则同一条 8.8~19MB 的视频会被两条链路各拉一遍——这是加了 `examples` 之后新冒出来的浪费，实测抓到的。
   真机复验：`cft_repair_model {stages:["examples"]}` 落 5 张、把上限改 2 后只落 2 张（验完恢复 5，
   盘上配置复核无 null 残留）；连续打开 3 个详情，补帧任务一个跑完自动接手下一个。两个视频模型
   （`Impact Flow v2` 1 静帧 + 1 视频；`Motion-Speed-MMH3-SLIDER` 5 条示例全是视频）自动按上限落
   3 条 mp4 + 配对首帧，手点「下载全部示例图」补到 5 条（23.1MB，`failed=0`）；逐文件按字节头判定，
   没有 mp4 存成 jpg，也没有纯色空帧。
9. **预测口与落盘口同源（plan/resolve 不再另算落点）**：第 6 条只改了下载侧的落点函数，
   `automation_api._plan_payload` 还自己调 `resolve_dest_dir` 按旧平铺形状算，于是同一个文件
   `in_library=true` 却 `exists=false`、`routed_dir` 指向根本不会用的 `loras\<文件名主干>`：
   AI 照这个答案会重复下载一遍，`placement` 判定也在骗人。现在预测口直接调用桌面端那唯一的
   `_route_dest_dir(create=False, decision=…, allow_sniff=False)`：判定由调用方算好传入，
   不嗅第二次 safetensors 头，也绝不建目录。新增 3 条同源性用例（落点一致 / `exists` 认得出窝里的
   文件 / probe 只嗅一次）与预检口一致性断言，防止两条链路再次分家。
10. **测试与边界**：新增 Python 用例 54 个（运行状态 13、以图找相似 8、失败诊断 10、
   静态体检 10、手动合集 13）；全量 Python **1741 passed / 7 skipped / 409 subtests**
   （117.51s）。浏览器假桥：运行状态 5、以图找相似 8、失败诊断 7、静态体检 7、手动合集
   11、工作流库 12、近重复 7、智能相册 6、数据与备份 29、完整性 14、界面偏好 356、
   下载扩展 27，全部通过。AI 契约仍为 **33 工具 / 21 事件**，`gen_skill_refs.py --check`
   通过；本批未提交、未推送、未重打便携包与发布附件。
11. **落点压平成两层 + 唯一性守卫**：三层形状（`loras\<模型名>\<文件名主干>\<文件>`）在真机调演后
    被用户否掉——「双重包装的一个格式，它就非常的麻烦……图片我甚至得再点击一次，它并不和模型放在
    一起」。现在模型窝就是落点：`<类型key>\<模型名>\<文件名>`，`.civitai.info`/`.json`/封面/
    `_评论.txt`/`<名>.images` 与权重**同窝同级**。少一层目录带来的新风险是「两个版本恰好用了同一个
    文件名」，所以加了唯一性守卫（`_nest_slot_free`）：窝里同主干的侧车登记的是**别的** `versionId`
    （或读不出版本、字节数也对不上 `sizeKB`）才给这一份单独开一层 `<主干>_<版本名>\`；同一版本照旧
    平铺，「已存在就跳过、不重下」不受影响；**绝不因为撞名去改文件名**。
    守卫自己第一版写错了一次，是真机复验抓到的：字节数兜底排在侧车之后，于是模型 1333749
    「Add Detail - Slider」的 SDXL 与 Pony 两个版本（同名 `Add_Details_v1.2.safetensors`、同为
    5448608 字节）里，第二版被判成「已经在窝里」→ `skipped=exists`、一个字节都不下，用户以为拿到
    的是 Pony，手里其实只有 SDXL。现在**侧车的判决是终局的**，字节数只在「一个版本都读不出来」时
    才比（关了「生成元数据」的用户仍然靠它跳过重下）。三层时每个文件都有自己的
    目录，扩展归档写进令牌目录的 `评论.txt` / `example.json` / `<模型名>.txt`（这三份**不带主干**，
    评论与提示词样例是按版本抓的）从没撞过；压平后同模型的第二个版本平铺进去就会覆盖第一版那三份，
    所以守卫也把这三个名字算进「撞名」——窝里已经有别的版本写的它们时，新版本自动拿到
    `<窝>\<主干>_<版本名>\` 那一层，扩展一行代码都不用改。校验口收敛成
    `model_routing._child_dir_under_type` 一个（`resolve_dest_dir` / `resolve_nest_dir` /
    `resolve_grouped_dest_dir` 共用同一套段名与 containment 判据），少一层后同样深的根多出约
    40 字符余量。归属守卫（`_model_folder_owner`）第一次真正工作：侧车现在真的落在窝内一层，
    三层时它一个都读不到。新增 11 个用例（窝里撞名退回一层、模型级共享名、同版本照旧平铺、
    字节数不许翻侧车的判决、`resolve_nest_dir` 的形状与原因），改写 12 处三层断言与预检深度断言，
    桥里那条「桌面自身入口照常分流」的用例现在自己压一遍「平铺 → 撞名」；
    全量 Python **1875 passed / 7 skipped / 452 subtests**。存量三层窝的一次性搬家按
    `docs/route-model-group-contract.md` §7 先出预览、用户确认后才移动文件。

## 未发布（第七批）：近重复图片、标签层级、智能相册、生成历史、结构变体

1. **媒体库近重复图片检测**：资源库工具行新增只读「近重复…」浮层，用 dHash 8×8
   （EXIF 方向纠正、`dhash8-v1`）把「同图微调/缩放/重编码」分到一组；指纹缓存
   `media_dup_index.json` 按大小 + `mtime_ns` + 算法版本复用，文件在册才保留，原子写入；
   单次最多算 2000 张 / 12 秒，未覆盖数量如实回报。分组用位段分桶 + 并查集，阈值 4/8/12，
   建议保留顺序为收藏 → 像素 → 体积 → 修改时间 → 路径，并显示理由；建议项默认不勾。
   清理必须先弹应用内确认框，再复用既有 `lib_delete_batch` 移入系统回收站；取消零调用，
   不自动勾选、不自动提交，不碰媒体与资源库数据库（缓存除外）。
2. **标签层级编辑**：标签治理浮层新增「标签树」页签，可改名、改色、调整父级。保存前必须
   先「预览影响」：只读返回全部/可见用量、子标签数、同名合并目标与将迁移/去重关联数、
   父级成环时的回落提示、同父级大小写/空白近似提示。父级下拉排除自己与子孙；保存复用
   `lib_tag_save` 的合并/环回落语义，删除复用 `lib_tag_delete`（子标签上提、关联清理），
   均二次确认。动作后刷新标签、筛选下拉并广播 `cft-tags-changed`；AI 可安全关闭。
   `tag_health()` 增加只读标签树（上限 2000，超出标 `truncated`）。
3. **智能相册**：把常用筛选组合存为命名相册（`smart_albums.json`，名称 1–40 字符、
   大小写不敏感唯一），只保存白名单筛选键，拒绝绝对路径/盘符/`..`；底模/LoRA/标签只留
   第一个并告警。资源库工具行新增相册下拉与「套用 / 存为相册… / 删除相册」：套用只改
   前端筛选并重查列表，不写后端；保存先填名称、预览、确认（同名覆盖明确提示）；删除只删
   配置。损坏文件只读降级为空并标 `corrupt`，保存/删除拒绝覆盖；写入临时文件 + 原子替换。
   相册配置已纳入数据与备份的应用状态备份/恢复。
4. **ComfyUI 运行历史**：资源库工具行「生成历史」浮层只读 GET `/history?max_items=N`
   （3 秒超时、16MB 上限、拒绝带凭据的 URL 与非法端口），显示最近运行的状态、时间、耗时、
   模型与输出；输出只按 `<ComfyUI 根>/output/` 解析，拒绝绝对路径/盘符/`..`/含分隔符名，
   `isfile` 才标存在，并按真实路径映射资源库 `#id`。失败运行显示错误摘要；不可达返回
   `reachable=false` 与原因，不自动重试；只读，无重跑/取消队列按钮。
5. **工作流同结构变体检测**：工作流库新增「列表 / 结构变体」视图，按忽略坐标、标题、节点 id、
   slot 序号与参数值的图结构签名（节点类多重集合 + 上游类名→下游类名边多重集合，SHA1）
   分组；支持 UI（`nodes`+`links`）与 API（`class_type`）两种格式，Note/MarkdownNote
   及其连线不参与。组内标注模型相同/不同与类名摘要，不判断优劣、不建议删除；单文件 5MB、
   单次 800 文件、组上限 100、成员上限 20，解析失败逐个记录不中断；只读、不执行、不联网。
6. **测试与边界**：新增 Python 用例 58 个（近重复 15、标签层级 8、智能相册 13、生成历史
   10、结构变体 12）；全量 Python **1687 passed / 7 skipped / 409 subtests**（119.23s）。
   浏览器假桥：媒体近重复 7、标签治理 10、智能相册 6、生成历史 5、工作流库 12、数据与备份
   29、完整性 14、界面偏好 356、应用状态 6（含相册备份/恢复）、模型归档 7、全局检索 13、
   环境锁 9，全部通过。AI 契约仍为 **33 工具 / 21 事件**，`gen_skill_refs.py --check` 通过；
   本批未提交、未推送、未重打便携包与发布附件。

## 未发布（第六批）：资源库缺失修复、标签治理、存储位置、数据库维护、同名冲突

1. **资源库缺失条目修复**：数据与备份页新增只读「资源库缺失」清单；按 `relpath+size+ext`
   全等匹配在场行，只有严格 1:1 才标「可重连」；一对多、多对一以及被清单截断的旧行争同一
   新行都标「歧义」，没有候选标「无匹配」。重连整批校验，只把收藏与标签复制到新行并删除旧
   索引行；清理只接受缺失行，删除 `items` 与 `item_tags`，**不碰文件与海报**。两个动作默认
   不勾选、均二次确认，取消零调用。
2. **标签治理**：资源库「打标签」浮层新增「标签治理…」面板：同父级下仅大小写/空白不同的
   重复标签逐组给合并目标下拉，未使用标签可勾选清理；显示影响条目数、父级缺失/环告警。
   合并拒绝目标为来源子孙，复制条目关联时去重并把来源子标签上提到目标；清理整批拒绝仍有
   引用或有子标签的标签。只改标签表与关联表，不碰媒体文件。
3. **存储位置巡检**：数据与备份页新增只读「存储位置」，按模型、ComfyUI、媒体、备份与恢复、
   应用数据分组列出卷、剩余/总量、可写与链接状态；重复 realpath 与同一卷多位置单独提示。
   可写用 `os.access`、空间用 `shutil.disk_usage`，不建目录、不写探针文件；读不到空间标
   `unknown`，不当成够用。
4. **媒体库数据库维护**：新增「资源库数据库」区块：页数、空闲页、可回收估算、
   `quick_check`、可选限时 `integrity_check` 与最新快照。压缩必须二次确认，先在同目录用
   sqlite backup API 生成一致性快照并原子改名，再执行 `VACUUM` 与 `quick_check`；扫描进行中、
   剩余空间 unknown/不足时拒绝，失败保留原库，快照不自动删除。
5. **模型同名冲突检测**：完整性面板新增「同名冲突」页签：跨目录同名、同一相对路径跨模型根、
   同 model/version 多份文件三种视角；只有内容索引里 size/mtime 与当前文件一致的新鲜 SHA256
   全部相同才判「完全重复」，哈希不同/部分缺失/未知一律「冲突」，同一路径重复判「数据异常」。
   只读，不重新 walk、不重算哈希、不移动文件，可跳到使用画像、清理计划或归档。
6. **测试与边界**：新增 Python 用例 53 个（缺失 12、标签 12、存储位置 8、数据库 12、同名冲突
   9）；全量 Python **1629 passed / 7 skipped / 409 subtests**（111.47s）。浏览器检查：数据
   与备份 29 项、完整性 14 项、标签治理 6 项、UI 偏好 356 项；另跑应用状态 6、模型归档 7、
   全局检索 13、工作流库 8 项，均无失败。UI 偏好首次运行在「浏览器打开」断言处遇到一次后台
   轮询抢占的时序抖动，原样重跑 356 项通过。AI 契约仍为 **33 工具 / 21 事件**，
   `gen_skill_refs.py --check` 通过；真扩展代码未改，未重跑。本批未提交、未推送、未重打
   便携包与发布附件。

## 未发布（第五批）：存储报告、媒体缓存回收、模型归档、环境锁、备份健康

1. **存储占用报告**：数据与备份页新增只读「存储占用」，按模型、媒体、缓存、应用状态与备份
   分组统计总占用，列出最大文件与未使用模型（仅在引用覆盖完整时给结论）。缓存目录使用有界
   walk（最多 20 万文件 / 5 秒，跳过符号链接与 junction），媒体只读聚合 SQL，不做全盘扫描；
   报告按需生成，不建目录、不删文件。
2. **媒体缓存与失效条目回收**：只读生成「媒体缓存」计划：`media_posters` 中没有对应媒体行的
   孤儿海报、媒体根下没有同名媒体的 `<名>.images/` 目录；缺失行的海报暂保留并说明原因。
   计划默认不勾选，确认后只把勾选项移入回收站（25 秒超时即保留），越界/链接/已恢复同名媒体的
   路径整批拒绝；不碰缩略图共享缓存与 `gallery_cache`。
3. **模型归档与恢复**：模型管理「归档未使用模型…」把长期未用的权重与已知侧车（info/预览/示例图/
   `.images`）移到独立归档根，保留 `model_archive.json` 清单（原路径、归档路径、体积、可选
   SHA256、侧车后缀、归档时间）。归档目录拒绝模型根内部、源码/数据目录与链接；目标冲突或
   附属文件异常整批拒绝，移动失败回滚；恢复要求原位置与附属位置均为空，冲突整批拒绝。
   归档不删除、不改名、不覆盖；清单纳入既有脱敏备份/恢复。AI 不新增工具。
4. **工作流环境锁**：工作流库每个条目新增「环境锁」：导出 `format=cft-env-lock` 的只读清单，
   记录工作流文件名、模型名/类型、节点 class、节点包 repo/commit/版本/依赖声明与可用性；
   不含本机绝对路径、用户名、密钥或 Cookie。导入支持粘贴 JSON 预览差异，按节点包/模型/节点
   分组显示缺失、禁用、commit/版本/依赖变化；离线时节点状态一律 `unknown`，不猜、不安装、
   不下载、不执行。上限 1MB / 100 包 / 200 模型 / 500 class，超出标 `truncated`。
5. **备份与恢复点健康检查**：数据与备份页新增「备份健康」，复用 `_inspect_zip` 做结构校验
   （manifest、非法路径、符号链接、清单条目存在性与大小），并汇总状态文件 `.bak` 可恢复性。
   「深度校验哈希」为显式按钮：逐条重算清单 SHA256，单份备份读取上限 128MB，超限条目
   `skipped_too_large` 且结论为 `unknown`；结构失败或哈希不符为不可恢复。只读，不修改 ZIP、
   不移动文件、不写状态目录；恢复点严格匹配 `CFT-recovery-*.zip`。
6. **AI 契约**：`cft_app_state` 新增只读 `storage-report` 与 `health`（可选 `deep`），工具数
   仍为 33、事件仍为 21；MCP / OpenAPI / CLI / Skill 参考文档由契约重新生成。

回归：Python 全量 1658 通过 / 7 跳过 / 409 子测试（114 秒）；受影响浏览器面板 49 项
（数据与备份 19、模型归档 7、环境锁 9、工作流库 8、应用状态 6）+ UI 偏好 356 项检查；
真扩展加载本批未重跑（扩展代码未改动）。

## 未发布（第四批）：清理计划、下载收尾、节点漂移、恢复点、产出关联

1. **模型库清理计划**：完整性面板新增只读「清理计划」，只用内容索引里 size/mtime 一致的
   **新鲜 SHA256** 判定完全重复；同名同体积但内容不同只提示人工核对；孤儿附属（`.civitai.info`/
   `.preview.*`/`.images/` 等）与 `.part` 单独列出。没有哈希的文件不参与判定，覆盖率与过期数
   单独显示。默认不勾选任何文件，确认后只把勾选项移入回收站；`mm_dedupe_delete` 现在拒绝模型
   目录外、符号链接/junction 与未知类型的路径，且整批拒绝、绝不部分执行。AI 侧
   `cft_manage_library` 新增只读 `cleanup-plan`，工具数仍为 33。
2. **下载完整性收尾**：SHA256 校验通过的下载完成后，把 `actual_sha256/size/mtime` 回填内容索引，
   下一次体检无需再全量重算；mismatch 绝不回填，索引正在跑时不抢写。完整性面板的孤儿 `.part`
   改走专用 `recycle_orphan_parts`：只接受模型根内、不在途的 `.part`，整批拒绝越界/非临时文件；
   清理 `.part` 时不再顺带回收成品模型的同名侧车。
3. **节点包漂移基线**：运行体检可把当前已装节点包、commit、版本、禁用与依赖声明保存为本地基线
   （原子写、不含包目录路径）；之后体检显示新增/移除/commit/版本/禁用/依赖状态变化。离线时仍可
   保存磁盘读到的包，只比较本地字段，不联网、不调 git、不执行节点代码；清除基线只删基线文件。
4. **恢复点计划与轮换**：数据与备份页新增「恢复点」，选择目录、保留数（1–30）与间隔天数（1–30）
   后可手动创建或按间隔在启动后台创建一次脱敏状态备份，文件名严格为
   `CFT-recovery-YYYYmmdd-HHMMSS.zip`。轮换按时间倒序只保留最新 N 个，其余移入回收站（25 秒
   超时即保留并报告）；非本应用命名的文件、子目录与链接一律不碰。目录拒绝源码目录、符号链接/
   junction 与不可写路径；创建需确认，恢复仍走既有预览 + 二次确认并自动先备份当前状态。AI 的
   `cft_app_state` 新增只读 `recovery-list`，工具数仍为 33。
5. **产出关联工作流**：资源详情的「分析」组新增「来源工作流」，用单条产出内嵌图的节点
   `class_type` 集合与工作流库扫描缓存（5 分钟）做只读匹配：节点覆盖 = 共享节点 / 工作流节点，
   阈值 60%；模型引用名重合只作参考。最高分并列时全部列出并标「不确定」；无元数据、无工作流、
   低于阈值分别给出明确原因，不猜来源。可跳到既有工作流分析，或在工作流库中按标题定位。
   不写媒体库/标签/侧车、不执行工作流、不联网。

回归：Python 全量 1599 通过 / 7 跳过 / 409 子测试（120 秒）；受影响浏览器面板 44 项
（数据与备份 9、来源工作流 9、完整性 11、运行体检 7、工作流库 8）+ UI 偏好 356 项检查；
真扩展加载 6 项通过（`CFT_EXT_REAL=1`）。

## 未发布（第三批）：工作流库、下载预检、状态备份、全局检索、AI 契约 33

1. **工作流库与批量准备**：工作流页新增「工作流库」，汇总标准目录与分析历史里的 JSON 工作流，
   显示 `ready/blocked/unknown/error`、缺失模型与缺失节点；节点检查按全部工作流的 class_type
   并集一次完成，结果缓存 5 分钟。可把选中工作流的模型依赖合并到既有依赖面板，或交给一键准备、
   工作流分析；只读，不执行工作流、不加载/安装自定义节点。`unknown` 永远不会显示成 `ready`。
2. **下载批次预检**：依赖面板补齐前先取只读账本：每个文件的体积、落点、已存在跳过、按卷剩余
   空间与整批是否放得下。预检不建任务、不建目录、不登记落点令牌；体积只认版本元数据，未知不按
   0 字节。磁盘不足阻止确认，确认后只提交未跳过项，仍走现有下载链。
3. **应用状态自检与备份/恢复**：设置页「数据与备份」可检查 JSON/SQLite 状态、`.bak` 可恢复性，
   导出默认脱敏（`api_key`/`webhook_secret`/`webhook_url`/`baidu_key`，以及含凭据的
   `proxy_address`）的 ZIP；恢复先预览、再二次确认，
   自动生成恢复前备份，默认保留本机当前密钥，只写应用状态，不碰模型、媒体与回收站。拒绝绝对
   路径、`..`、符号链接、超大清单与非 ZIP 内容。
4. **全局检索与命令面板**：`Ctrl+K` 跨模型、资源库、工作流、下载队列/历史与标签检索，按类型
   分组，支持键盘上下/回车与鼠标点击跳到现有页面；只读，不打开文件正文、不联网，不新增索引。
5. **AI 契约扩展到 33 工具**：新增只读 `cft_workflow_library`、`cft_download_preflight`、
   `cft_global_search`，以及 admin 工具 `cft_app_state`（`audit|backup|restore`，恢复必须
   `confirm=true`，预览未确认时报 `destructive_requires_confirm`）。MCP / OpenAPI / CLI /
   Skill 参考文档全部由契约生成，不新增事件、端口或传输层；响应不回显任何密钥值。
6. **测试与边界**：新增工作流库、下载预检、应用状态、全局检索的 Python 与 Playwright 用例；
   四个专用 Python 测试文件共 27 个用例，AI 契约/执行层另增 10 个用例；
   全量 Python 回归 1556 passed / 7 skipped / 409 subtests，关键 Playwright 面板 47 项检查通过；
   另跑全量 31 个浏览器面板与真扩展 6 项加载检查，均无失败。本批未提交、未推送、
   未重打便携包与发布附件。
7. **边界复核**：预检读不到剩余空间时显示「空间未知」而不是「够用」，落点不可写或指向文件时
   逐项报错；依赖提交只提交预检成功且未跳过的显式文件，保证与预检结果一一对应；恢复前先校验
   备份内容，缺失或损坏在要求确认之前就报错；海报缓存的备份与恢复都拒绝 junction/符号链接
   越界，内容哈希索引改为流式写入备份；备份脱敏补上可能内嵌 token 的 `webhook_url`
   与含 `user:pass@` 的 `proxy_address`，恢复时按 `redacted_keys` 统一保留或清空。

## 未发布（第二批）：节点环境、迁移包、批量依赖、内容索引、一键准备

1. **自定义节点环境诊断**：运行体检从「缺哪个 class_type」推进到「缺哪个节点包、声明了
   哪些依赖、日志里为什么加载失败」；只读 `custom_nodes` 的 git/requirements/pyproject 与
   ComfyUI-Manager 映射，生成可复制的安装/更新清单。不执行节点代码、不运行 pip、不自动安装。
2. **工作流迁移包**：工作流分析可导出 `.cftbundle`（工作流本体 + 模型配方 + 节点计划），
   去除本机绝对路径、密钥与签名链接。导入先预览本机缺什么；补齐模型与写入工作流文件都要
   二次确认，同名文件绝不覆盖，不自动运行工作流。
3. **扩展批量依赖收集**：Chrome/Firefox 弹层可一次收集全部 C 站模型页/图片页的依赖，
   跨页去重并只把 URL/标题/模型与版本 ID 交给桌面端；单页路径保持兼容，旧桌面端自动降级。
   桌面端只接收经过主机/路径/查询参数清洗的 C 站页面来源。
4. **内容索引与完整性体检**：模型管理/资源库新增「内容索引」，后台单线程分块计算 SHA256，
   按 `路径 + 大小 + 修改时间` 增量、可暂停/继续、跳过在途下载；索引文件原子写入。完整性
   体检检查 safetensors 头/偏移/截断、0 字节、孤儿 `.part`、侧车 SHA256 对账，旧格式
   `.ckpt/.pt/.pth/.bin` 只做有界 `pickletools` 前缀静态扫描（不 unpickle、不执行）。
   结论分 `ok/warn/bad/unknown`，未计算哈希或仅前缀扫描不会冒充 `ok`；重新下载/回收站均需确认。
5. **一键准备编排**：`workflow_prepare(path, refresh=False)` 把分析、模型匹配、节点计划、
   路径检查、配方与阻塞项合成一份只读计划；`ready` 仅在模型/节点/路径均无阻塞时为 true，
   ComfyUI 离线计为阻塞。UI 的动作按钮只打开既有依赖面板/节点环境/运行体检/迁移包，或走
   现有需确认的下载链；计划阶段零下载、零写盘、零执行。
6. **测试与文档**：新增节点环境、迁移包、批量依赖、内容索引、一键准备的 Python/扩展 VM/
   Playwright 用例；修正两个既有浏览器回归夹具（假桥返回形状与下载表轮询抢 DOM）。
   本批不新增 AI 工具，契约仍是 29 工具 / 21 事件。便携包与发布附件未在本次变更中重打。

## 未发布（第一批）：工作流体检、依赖配方、使用画像、扩展依赖交接、更新影响与回滚

1. **工作流运行前体检**：分析结果新增「运行体检」，对照 ComfyUI `/object_info` 或
   Manager 离线映射检查模型、自定义节点与路径；只读，不执行节点代码、不自动安装。
2. **依赖配方导出/导入**：工作流、资源库条目和依赖面板可导出 JSON/Markdown 配方，
   去除本机绝对路径与密钥；导入只打开依赖面板，不自动下载。
3. **模型使用画像与安全清理**：从资源库与 ComfyUI 工作流反查模型引用，按
   「未引用/多版本/路径异常/缺侧车」分栏；覆盖不完整时禁用清理结论，清理只走回收站并二次确认。
4. **扩展端当前页依赖**：Chrome/Firefox 弹层可对 C 站模型页/图片页做只读依赖检查，
   勾选后把 refs 交给桌面端依赖面板；扩展不直接下载、不读页面正文或 Cookie。
5. **更新影响与安全回滚**：更新行与批量确认框显示引用数、底模变化、目标目录与空间；
   新增 `update_journal.json` 记录旧版/新版与结果。「更新记录」支持二次确认回滚：
   旧版还在时只回收新版，旧版缺失时只重新下载旧版，绝不静默覆盖或删除。
6. **测试**：新增运行体检、配方、使用画像、页面依赖、更新影响/回滚的 Python 与
   Playwright/扩展 VM 用例；全量回归通过。便携包与发布附件未在本次变更中重打。

## v2.8.0：AI 调用面 CLI / webhook 传输层

契约仍是 `ai_contract.py` 的 29 工具 / 21 事件；这一版只补最后两个传输方向，不新增工具、
不改执行链、不改下载器。

1. **CLI `CivitaiFreeToolCLI.exe`**（源码 `cft_cli.py`，stdlib-only）：`health` / `capabilities` /
   `tools` / `guide` / `openapi` / `call` / `batch` / `events` / `doctor`。工具调用统一走
   `POST /api/automation/tool/{name}`；`--args` JSON、`--arg key=value` 类型解析、
   `--save-content DIR` 把图片内容块落盘并在输出里用 `<saved>` 代替 base64。事件流支持
   `Last-Event-ID` 断线重连、`--max` / `--idle-timeout` 收口；退出码由
   `ai_contract.CLI_EXIT_CODES` 映射（0 成功 / 3 桌面端未运行 / 4 参数 / 5 未找到 /
   6 需确认 / 8 超时）。只连接回环地址，不自动启动桌面端。
2. **出站 webhook**（`webhook_dispatch.py`）：默认关闭，配置键 `webhook_*` 走现有白名单；
   启用时必须有 URL 与至少 16 字符 secret。投递带 HMAC-SHA256 签名、事件/seq/instance/delivery
   头；有界队列 256、4 次重试（1s/5s/15s）、不跟随重定向、不使用系统代理；默认只允许解析到
   非公网地址的目标，`webhook_allow_remote=true` 才放行公网。`GET/POST
   /api/automation/webhooks` 提供脱敏状态、投递日志、`test` 合成探针、清空日志与重载。
   `webhook_url`/`webhook_secret` 在任何响应与日志里都不回显；webhook 不持久化、不跨重启重放。
3. **事件总线 sink**：`EventHub` 新增非阻塞 `add_sink/remove_sink`，webhook 作为旁路消费者，
   不占 SSE 的 8 个连接名额，但同样能维持 1 秒采样线程；sink 异常被隔离，不影响 SSE/下载。
4. **发现面**：`cft_capabilities` 增加 `caps.webhook`（启用/配置/事件/目标 host）与
   `caps.cli`（命令/退出码），`caps.transports` 增加 webhook/CLI；OpenAPI 增加
   `x-cft-transports`；`/api/automation` 清单与 `/schema` 增加 webhook 端点/配置键说明。
5. **打包与文档**：便携 ZIP 增加 `CivitaiFreeToolCLI.exe` 与 `CivitaiFreeToolMCP.exe`
   （两者都不新增顶层发布资产；冻结版只拉起「同目录」的 MCP 侧车，便携包此前从未带它，
   按 ZIP 安装的用户因此拿不到 MCP 自启动，本版修复）；
   `docs/ai-cli-webhook.md` 记录完整契约；新增 `tests/test_webhook.py`、`tests/test_ai_cli.py`，
   `tests/test_automation_sse.py` 增加 sink 生命周期用例。`scripts/verify_webhook_delivery.py`
   用一次真实下载证明 `task.created/updated/finished` 确实推到接收端并逐条校验 HMAC
   （判据与结果见 `docs/ai-cli-webhook.md` §5.2、recipes §9.3）。第三方平台（Dify/n8n 等）仍不做
   虚假导入验收，按文档步骤由有环境的用户验证。
6. **CLI 输出编码**：非 TTY（管道/重定向）时 stdout/stderr 强制 UTF-8。Windows 默认按 ANSI 代码页
   写出，脚本与 Agent 捕获到的中文错误会变成乱码；交互式控制台行为不变。

## v2.7.0：MCP 接入层 + 文本/多模态双通道

这一版把 AI 接入从「能调 HTTP」推进到 **MCP 是一等公民**：外部 AI 通过 `CivitaiFreeToolMCP.exe`
（stdio / Streamable HTTP）拿到 29 个契约工具，文本模型与多模态模型各走自己的最优路径，HTTP 面
只是同一份契约的投影，三者不会漂移。

### 新增
1. **契约单一事实源**：`ai_contract.py` 定义 29 个工具（core 19 / vision 5 / admin 5）、JSON Schema、
   工具集、错误码、resources、prompts 与两份使用指南；MCP、HTTP、Skill 参考文档都从它生成。
2. **MCP 侧车**：`CivitaiFreeToolMCP.exe` 支持 `--stdio`（默认）与 `--http --port 47532`（Bearer token，
   默认写 `%LOCALAPPDATA%\CivitaiFreeToolWeb\mcp_http_token.txt`）、`--toolsets`、`--launch-app`、
   `--selftest`；HTTP 只监听 127.0.0.1。
3. **文本模型优化**：`cft_describe_model` 一次返回模型信息 + 示例图生成参数 + 附属文件清单；
   `cft_browse_gallery` / `cft_analyze_workflow` 只回元数据（`mode=text` 递归剥掉内联图片字节），
   省 token 且不会把 base64 塞进上下文。
4. **多模态模型**：5 个 vision 工具返回 MCP image content（封面、示例图、视频首帧、contact sheet、
   单图检查），支持本地优先、8MB 总量 / 8 张 / 单边 1536 的硬上限；同一结果可投影为 OpenAI
   `image_url`、Anthropic base64 image 或文件路径。
5. **HTTP 投影**：新增 `/api/automation/ai`、`/tools`、`/tool`、`/guide`、`/state?compact=1` 与
   `/vision/*`，错误统一 `{ok:false,code,retryable,msg,hint,next_actions}`。
6. **Skill**：`skills/civitai-free-tool/` 提供安装配置、recipes、视觉用法、安全边界与排障脚本
   （`cft_doctor.py`、`gen_skill_refs.py`），并附 Qoder / Claude / Cursor 的 MCP 配置样例。
7. **AI 专用弹层关闭**：新增 `cft_dismiss_ui`（HTTP `POST /api/automation/ui/dismiss`），不只关
   新手引导，而是统一关闭确认框、下载文件选择、下载完成移动询问、设置未保存、受限提示、结果窗、
   详情抽屉、图片查看器。**确认框关闭=取消，不会误确认危险操作**；下载文件选择关闭=取消本次下载；
   设置未保存关闭=继续编辑。`permanent=true` 只对引导写入 `onboarding_done` / `auto_guides=false`，
   设置页手动入口仍可用。`cft_get_state` 的 `blockers` 会按前端上报的可见弹层直接给出修复动作。
   原生对话框清零：`web/` 里已无任何 `alert` / `confirm` / `prompt` 调用点（0 处），仅剩的两处
   「应用内确认框不可用」兜底改成直接按取消处理——原生对话框会卡死整条 JS，`cft_dismiss_ui` 够不到。
8. **安全门**：`cft_manage_library` 的 dedupe-delete / cleanup、`cft_migrate_storage`、
   `cft_delete_gallery` 标记 `destructiveHint` 且必须 `confirm:true`；所有服务仅限本机回环。
9. **MCP 之外的本地接入面**：新增 `GET /api/automation/openapi.json`（OpenAPI 3.1，默认 text
   19 个操作）和真实执行别名 `POST /api/automation/tool/{name}`，供 Dify / n8n / LangChain /
   Open WebUI 等不支持 MCP 的本地 Agent 导入；新增 `GET /api/automation/events/stream`，用 SSE
   推送任务、文件选择、扫描、弹层与配置变化，支持 `Last-Event-ID` 重放、心跳、reset、overflow
   与 429 上限。事件目录进入 `ai_contract.EVENTS`（21 类），与 `cft_capabilities` / OpenAPI 共用；
   事件源只在有订阅者时做 1 秒快照差分，不侵入下载器——下载文件选择读变更日志而非电平比较，
   一闪而过的待选弹窗不会漏；`state` 与事件里的代理地址若带凭据一律脱敏，`types` 过滤对重放同样生效。
10. **打开的模型标签页索引 + `cft_browser_tabs`**：扩展后台在标签页事件后去抖、每分钟心跳，把打开的
    C 站模型页标题、URL、模型/版本 ID 推到本机桥 `POST /api/ext/tabs`；桌面端新增只读
    `GET /api/ext/tabs` 与契约工具 `cft_browser_tabs`。Agent 可先搜索已打开页面，再用
    `cft_download_model` 下载，不再需要模拟键鼠操作浏览器。索引只存内存、只收模型页；
    普通网页来源 403，最大 512KiB / 2000 行，超过 150s 未推送标 `stale` 而不是“没有标签页”。
    契约见 `docs/browser-tabs-bridge.md`。
11. **MCP 常驻与一键接入**：冻结版桌面端启动后自动拉起同目录 `CivitaiFreeToolMCP.exe --http
    --port 47532 --toolsets core,vision,admin --exit-with-bridge`（47532 被占则跳过；桥连续不可达
    约 30s 自动退出，避免孤儿进程）；源码运行/测试不启动。新增 `scripts/mcp_setup.py`，按
    Cursor/Claude 生成或合并 `mcpServers`（先备份、保留其它 server、token 不回显）。
    `cft_capabilities` 增加 `extension`（在线/版本/索引新鲜度）与 `mcp.running/token_file`。
12. **下载落点可判定**：`plan`/`resolve`/`download` 的每个文件与单条结果新增只读 `placement`
    （`routed / under_root / outside_root / pending` + `hint`）；分流关闭时也会按
    `download_target_dir`/`download_dir` 预判已存在文件，避免重复下载。`storage` 增加
    `candidates`/`suggested_root`，只从已配置目录自身/直接上级识别 ComfyUI 模型根。
    **不自动搬文件、不自动改配置、不新建未注册类型目录。**
13. **扩展开发态免打包**：新增 `scripts/dev_extension.py link/watch/reload/restore`。`link` 把
    `.tools/` 下已加载副本换成指向源码的 junction（先备份；`manifest.key` 不变，扩展 ID 与存储
    不变）；改动后桥置 `dev_reload_at`，扩展在下一次索引上报时 `runtime.reload()`，已见时间戳
    存 storage 防循环。内容脚本改动当时仍需刷新页面（第 17 条已把它补上）。见 `docs/extension-dev-mode.md`。
14. **端到端真机验证后修掉的三处**（都是"测试全绿但真机用不了"那类，见 `docs/releases/v2.7.0.md`）：
    - `plan`/`resolve` 里每个文件的 `download_url` 恒为空：`_plan_payload` 引用了不存在的局部名 `civ`，
      `NameError` 被 `try` 吞成 `download_url_error: "name 'civ' is not defined"`，AI 只看到空 URL。
      现在从 `api.api` 取客户端；桌面端没就绪时如实写「桌面端未提供 C 站客户端」。
    - 完整性校验结论此前**只存在于下载器内部**：任务行没有 `expected_sha256 / actual_sha256 /
      verification_status`，`verify` 于是永远报 `sha256_ok: null`，"没校验"和"校验通过"长得一样。
      现在三个字段进任务投影，`verify?task_id=` 原样带出下载结论，`hash=1` 而缺期望值时附 `sha256_hint`。
    - 扩展索引的 `source` 用 `typeof browser` 猜宿主浏览器，在 Edge/Chrome 里被误报成
      `firefox-extension`。两棵树改为各自硬编码来源（版本仍由 `ext_version` 说明是哪一份构建）。
15. **MCP 文本结果不再返残串**：工具结果超过 4000 字符时，旧实现直接切字符串补 `...[truncated]`，
    `cft_list_tasks` 这类列表工具一超限就返回无法 `json.loads` 的半截 JSON。现在按结构收缩：先夹逼超长
    字符串，再整行丢弃列表尾部，并如实标 `truncated / dropped_rows / hint`（指引改用 `fields`/`limit`）；
    只有连外壳都放不下的极小 limit 才退回切片标记。见 `docs/ai-integration.md` §4。
16. **`cft_list_tasks` 默认紧凑投影 + 保最新**：任务行 26 个字段全发时 6 行就撑爆文本预算，收缩器只能整行丢弃，
    丢的恰好是**最新的任务**。现在 MCP 侧默认只发判断所需的字段（状态、落点、期望/实算 SHA256、
    `verification_status`、收尾错误清单等），并且超预算时按时间序从**最旧**开始丢，附
    `oldest_dropped_ids`、`count` 仍是总数；`fields=["*"]` 或自选 `fields=["id","status"]` 仍可要全量
    （`fields` 是数组，写字符串会被 schema 直接拒掉）。
17. **扩展状态免点击自动显示**（Chrome 2.7.0 / Firefox 1.8.0）：以前"页面没胶囊、图标没徽章，必须点开
    弹层才看得见"。根因三条——徽章只从缓存补而没人去查、MV3 重载把已开标签页的内容脚本一起杀掉、
    心跳只推标签页索引。现在后台自己按启动 / 安装更新 / 2 分钟心跳批量查一轮已打开的模型页
    （一轮 ≤60 个标签，跳过休眠与站外页，同一批 1.5 秒内不重复请求），点亮逐标签徽章并把状态推给页面；
    Chrome 侧先 `ping` 探测、确认接收者没了才用 `scripting` 把 manifest 自己声明的文件注回去（只允许
    `files`，不执行任意代码、不注到站外），重载后不必再刷新页面。Firefox 不申请 `scripting`，只镜像
    不需要注入的那一半：同一套批量查询 + 逐标签徽章，新开的页先按缓存点亮（零网络请求）。
    口径同时收紧：状态请求发**清洗过的 URL**（原始标签页地址可能带 `token=`），桥没连上时徽章留住
    上次已知状态并标「离线」，不塌成 `?`/`↓`；「没有徽章＝还没判定过」与 `?`（问过没结论）分开。
    真机又挖出两条只有真 Chrome 才暴露的问题：① `runtime.reload()` 之后浏览器不保证把 `onInstalled`
    交给新的 service worker，唤醒因此也挂到模块级 `bootWake()`（状态心跳闹钟缺失、或 90 秒内没补过才补
    一轮；空闲重启安静跳过）；② `executeScript({files})` 注进的是**同一个隔离世界**，被注入文件顶层的
    `const` 第二次声明直接抛 `SyntaxError`、整批脚本静默失效（`lib/util.js` 的 `_utf8Len`），已改成顶层
    `var`，并加上"manifest 注入清单里不许有顶层 const/let/class"的静态不变量与真加载重复注入回归。
    设计见 `docs/extension-status-autoshow.md`。
18. **发布资产重建与门禁**（`scripts/build_release_assets.py`）：审计 v2.6.32 的 Release 附件时发现
    两份扩展 ZIP 其实还是 **Chrome 2.3.0 / Firefox 1.4.0** 时代的包（ZIP 里没有 `lib/model-status.js`、
    `sidepanel.html`、`lib/tab-index.js`），而 `release_verified.py` 的哈希校验全绿——它只比"上传的文件
    == 清单里的文件"，从不问"这个 ZIP 是不是当前源码树打的"。手工流程漏一步就是静默发旧包。
    现在六个附件（EXE、便携 ZIP、两份扩展 ZIP、源码 ZIP、SHA256SUMS）一条命令生成，并把这些判定变成硬门禁：
    ZIP 内 manifest 版本 == 源码 manifest 版本、关键文件在场、每个条目都能在源码树里逐字节对上、
    不许目录项/嵌套 ZIP、便携 ZIP 里的扩展与独立 ZIP 同源、`APP_VERSION` 与 `--version` 必须一致、
    清单绑定 `git rev-parse HEAD`。`更新说明.md` 改为直接取 `docs/releases/v<版本>.md` 全文（不再手抄），
    `使用说明.txt` 文案进脚本、只随版本换行。回归见 `tests/test_build_release_assets.py`（10 项），
    流程写进 `docs/RELEASING.md` 第 7 步。

## 🧩 浏览器扩展：模型下载状态与工作台（Chrome 2.7.0 / Firefox 1.8.0，本 fork 新增）

扩展不再只“把链接交给软件”，而是能回答当前打开的模型页**本机到底有没有**：

1. **桌面端唯一事实源**：新增 `POST /api/model/status`，合并模型库扫描、下载历史（含旧记录从 `history_assets` 快照回填 `model_id/version_id`）、活动任务队列与 `model_updates.json`，批量返回 `downloaded / update_available / downloading / other_version / not_downloaded / unknown` 六态；模型库未扫描完时缺席不判“未下载”。
2. **三处一致提示**：Chrome 模型页右下角状态胶囊、逐标签工具栏徽章、弹层行徽章 + 下载状态筛选 + 汇总；Firefox 弹层同文案（与 Chrome 共用逐字节相同的 `lib/model-status.js`）。
3. **闭合动作**：「只选未下载」只勾确认未下载的行；「下载选中项的新版」只发更新记录里的 `latest_url`，普通发送命中已下载/有更新时先确认，绝不静默改 URL。
4. **诚实口径**：扩展只发模型/版本 ID 与清洗过的页面 URL，不读 Cookie/API Key/正文；缓存 2/5 分钟，CFT 离线或旧版桌面端（无该路由）显示“上次缓存/需升级”，不把没查到说成未下载。

### 第二阶段：浏览时就能看见、点完能收尾（Chrome 2.5.0 / Firefox 1.6.0；后续版本沿用）

1. **列表页 / 图片页卡片徽章**：在 C 站 `/models`、`/images/<id>`、`/posts/<id>` 的模型卡片右上角贴 `✓ 已下载 / ↑ 有更新 / … 下载中 / ◐ 其他版本 / ↓ 未下载`；数据只读扩展缓存与本机桥，unknown 不贴，站外/下载链接/图片链接不贴。列表页查询带 `badge:false`，不会把某个模型的状态写到工具栏徽章上。
2. **侧边栏常驻工作台（Chrome）**：`chrome.sidePanel` 打开 `sidepanel.html`，与弹层共用同一套脚本与样式；侧栏里不显示“打开侧栏”入口，归档/提交后也不会自动关自己。Firefox 明确不做侧栏。
3. **一键检查更新**：弹层把当前列表里**模型库命中**的本地路径（去重、最多 50 个）交给桌面端既有 `mm_check_updates`，每 2 秒查 `get_mm_update_state`，最多 5 分钟；只更新 `model_updates.json` 并刷新徽章，不自动下载。缺 API Key / 正在跑 / 超时各有独立文案，不误报“已是最新”。
4. **完成通知 + 打开所在目录**：Chrome 在普通提交批次后启动 `chrome.alarms` 守望（1 分钟一次、上限 2 小时），任务落地时发一次通知（按 `key:phase` 持久化去重，通知按钮带登记的落点）；桌面端新增 `POST /api/reveal`，**只接受模型库、下载历史、活动任务里已登记的路径**，未登记一律 403，不提供任意路径浏览。Firefox 无通知权限，但任务行的「打开目录」直连同一端点。批量归档有独立的进度面板与徽章，暂不逐模型发系统通知。
5. **哈希级身份回退**：C 站 `files[].hashes.SHA256` 经富化保留为 `meta.files[].sha256 / meta.sha256s`，随状态请求发送（每项最多 8 个、规范小写）；桌面端用模型库侧车与下载历史里的已有哈希做回退索引，版本 ID 丢失或文件改名时仍能认出“同一份文件”，文件已不存在则不猜。
6. **页面级历史**：Chrome/Firefox 后台记录看过的 C 站模型页（30 秒同标签去重、最多 500 条、只存清洗后的 URL/标题/时间），弹层列出「看过但未下载」，已下载/有更新/下载中的自动过滤，可一键清除；与下载历史、模型文件完全独立。

**边界**：`/api/reveal` 只认桌面已登记的落点；扩展仍不读 Cookie/API Key/正文，只连硬编码 `http://127.0.0.1:47531`。Firefox 不伪造侧栏、通知或页面注入能力。

### 第三阶段：标签页索引桥 + 开发态（Chrome 2.6.1 / Firefox 1.7.1）

1. **后台只读上报**：Chrome/Firefox 共用逐字节相同的 `lib/tab-index.js`，在标签页创建/更新/关闭/移动/切换后去抖 1.2s，并每分钟心跳一次，把打开的 C 站模型页标题、URL、模型/版本 ID 推到 `POST /api/ext/tabs`；不读网页正文、Cookie、API Key 或非 C 站页面。
2. **桌面只读索引**：`GET /api/ext/tabs?q=...` 返回索引与 `stale/age_s/counts`；只存内存、不落盘。桥侧再次校验 host/path/查询串/标题/行数，普通网页来源 403，最大 512KiB / 2000 行。
3. **Agent 工具**：新增只读 `cft_browser_tabs`；命中后可直接 `cft_download_model`。扩展弹层的「批量标签页」UI 保持不变，桥只是给 Agent 多一条只读数据面。
4. **开发态**：索引载荷带 `ext_version`；桥新增 `/api/ext/dev/reload` 与 `/api/ext/dev/state`，扩展只认新的 `dev_reload_at` 并自重载；`scripts/dev_extension.py` 用 junction 把已加载目录指向源码，改完不再打包导入。

### 第四阶段：不用点图标也看得见（Chrome 2.7.0 / Firefox 1.8.0）

用户报的是同一件事：C 站页面上看不到"这个模型本机有没有"，图标也没徽章，**必须点开弹层才看得见**。三条根因逐条对着代码确认：徽章只从缓存补而没人去查；MV3 重载把已开标签页的内容脚本一起杀掉；心跳只推标签页索引。

1. **后台自己查**：`refreshOpenTabsStatus()` 按启动 / 安装更新 / 新增 `cft-status-heartbeat`（2 分钟）批量查已打开的模型页，一轮最多 60 个标签，跳过休眠与站外页，同一批 1.5 秒内合并成一次请求；结果点亮逐标签徽章并推给页面里已有的胶囊。
2. **重载后免刷新（Chrome）**：先 `ping` 探测页面里还有没有接收者，确认没有才用 `scripting` 把 **manifest 自己声明的那几个文件**注回去（只允许 `files`，禁 `func`/`code`，不注站外，不碰休眠标签），脚本侧再加幂等守卫，注两次也只有一个胶囊。这是本次唯一新增的权限，用途写进扩展 README 的隐私一节。
3. **Firefox 只镜像不需要注入的那一半**：不申请 `scripting`（它没有 `content_scripts`，要了也换不到功能），同一套批量查询 + 逐标签徽章，另外新开的标签页先按缓存点亮、零网络请求。页面胶囊在 Firefox 做不到就如实写"没有"，不伪造平价。
4. **口径同时收紧**：状态请求发清洗过的 URL（原始标签页地址可能带 `token=`）；桥没连上时徽章留住上次已知状态并标「离线」，不塌成 `?`/`↓`；「没有徽章＝还没判定过」与 `?`（问过没结论）分开。设计见 `docs/extension-status-autoshow.md`。
5. **只在全新 Chrome 才暴露的两条**：`runtime.reload()` 之后浏览器不保证把 `onInstalled` 交给新的 service worker（只等事件把它叫醒），所以唤醒也挂到模块级 `bootWake()`——状态心跳闹钟缺失或 90 秒内没补过才补一轮，空闲重启安静跳过；`executeScript({files})` 注进同一个隔离世界，被注入文件顶层的 `const` 第二次声明会抛 `SyntaxError` 让整批脚本静默失效（真凶是 `lib/util.js` 顶层的 `const _utf8Len`），改成顶层 `var` 并用两道闸钉住：manifest 注入清单不许有顶层 `const/let/class`，真加载回归里重复注入后必须仍是 1 个胶囊 + 0 条页面脚本错误。

## 🌐 局域网无头服务器资产接入（本 fork 新增）

### 背景
局域网无头 Linux 模型资产无法被 Windows 端稳定管理——模型堆在服务器上，只能 SSH 手工搬运，路径对不上、缩略图反复拉取卡顿、目录断连时扫描误报"0 个模型"。

### 新增功能
1. **Samba 桥接一键接入**：Linux 服务器上 `sudo bash linux-server-setup/install-samba.sh /data/models --share models --user civitai-smb` 开共享，Windows 端 `net use Z: \\192.168.1.10\models` 映射后加入模型目录，服务器模型与本地统一扫描管理（UNC 路径也可直接用）
2. **网络路径健壮性**：每个模型根独立上报 ok/unreachable 状态，不可达目录明确提示且不中断其他根；缩略图本地缓存（`%LOCALAPPDATA%\CivitaiFreeToolWeb\thumb_cache`），二次打开直接读缓存
3. **设置页连接测试**：模型目录与归档目录输入框旁新增「测试」按钮，当场校验路径可达性与可写性，网络路径自动标注

### 🛠️ 运维提示
- 部署脚本需 root、445 端口放行、SMB3 默认加密
- 仅限局域网使用，不要把 445 端口暴露到公网；建议账号密码登录而非免密 guest

---

## v2.6.32：AI 自动化面 + 已下载不再白传 + 资源库自动化

这一版把「AI / 脚本驱动这个工具」从只能点界面变成一套可自描述的 HTTP 面：先落 **28 个自动化端点**（发现 `/schema`、干跑 `/plan`、执行 `/download`、观测 `/state` `/tasks` `/events` `/history` `/logs`、运维 `/library/op` `/images/*` `/workflow/analyze`、排障 `/connectivity` `/prompts` `/verify` 等），随后沿真实调用卡点继续扩面，并修掉几个会让「下载成功」变成假象的链路缺陷。

### AI 自动化接口
1. **一次 HTTP 跑一组调用**：`POST /api/automation/batch` 最多 50 条本层调用，逐条带 `http_status`，batch 本身恒 200，`stop_on_error` 可控——AI 不必为一组查询开多次往返。
2. **字段投影**：列表/详情端点支持 `fields=`（含 `info.routed_dir` 这类点号路径），实测 `/library?limit=200` 载荷 56.6KB → 38.3KB（-32%）。
3. **文件与目录**：`POST /move` 移动模型 / 任务落点 / 历史记录（只接受已存在的绝对目录，不代建）；`POST /rename` 单文件与批量改名（preview 只算不改）；`GET /fs` 只读目录浏览（列盘符与一层目录，不读文件内容），补上「AI 拿不到 pick_dir 结果、无法选择任意落点」的缺口。
4. **运维与修复**：`POST /storage/migrate`（必须 `confirm:true`）、`POST /tasks/repair`（按 stage 重跑收尾，带完成信号）、`POST /history` 清理指定记录（`remove` / `clear` / `preview`，只删记录与历史缓存，**绝不删模型文件**；预览不落盘，未知 id 进 `missing` 不报错）。`library/op` 扩到 organize / rename-c / rename-preview / translate-descs / cleanup（cleanup 与 dedupe-delete 要求 `confirm:true`）。
5. **错误统一 `{ok:false,msg,hint}`**：hint 直接给下一步动作（例如 400 时提示先 `POST /resolve` 看有哪些 `file_id`），AI 不用猜该重试还是改参数。

### 可靠性与修复（用户能直接感觉到）
1. **已存在的模型不再白传**：`POST /download` 发现目标文件已在时返回 `{skipped:"exists", task:null}` 并给 `force:true` 的 hint，实测 5.8s 返回、0 传输、不建任务；此前对已下载模型会老实再传一遍（实测 284MB），覆盖同名文件、拖慢队列，界面上还看不出来。
2. **收尾未完成不再假失败**：`status=done` 只代表传输结束，收尾线程还在写 sidecar。任务行新增 `postprocess{done,stages,finished_at}`，`download(wait=1,verify=1)` 在 verify 前等它（30s 预算），9.1MB 模型的「下载成功却判失败」不再复现；收尾失败也不再 `except: pass`，元数据/封面/视频/旧版清理的失败写 error.log 并挂到 `postprocess_errors`，下载页状态列显示「收尾未完成」。
3. **verify 不再把「配置不要求写的文件」算成缺失**：`ok` 只看文件本身是否可用，`bundle_ok` 看配置要求的附属文件是否齐全，`sidecars.expected_missing` 列出缺哪些；没配 API Key 时评论文件本就不会写、`metadata_format=civitai` 不写 `.json`，不再因此判失败。
4. **外部改配置 1s 内生效**：`save_config` 递增 `cfg_rev`，前端每 2 个周期轮询 `get_ui_flags` 并应用门禁字段（实测 1.0s，此前永不生效）。
5. **视频扩展名跟随源**：不再一律写成 `.mp4`，`.avi` / `.webm` / `.mkv` 存真扩展名；同时修 `_images_fill_targets` 的 `have_video` 分支可能指向不存在文件。
6. **`.part` 清理漏判**：`_cleanup_removed_part` 的引用判断只看还可能写的任务（pending / downloading / paused）。此前一个已完成任务占着同一目标路径也算「仍被引用」，对已存在模型重复下载后移除任务，实测 191MB 的 `.part` 被永久保留。`.part` 改名失败也不再假报 DONE：退避重试 4 次，仍失败转 ERROR 并说明完整内容在 `.part`。
7. **镜像站与扩展链路**：公开 API、下载链接、历史记录与图片页链接跟随 `site_domain`（此前硬编码 `civitai.com`，只有镜像站可达时整条超时）；扩展离屏文档只有 `chrome.runtime`，content 消息改由 background 代发并加 ping/ready 握手，归档不再卡在「准备归档」；`plan` 不再无条件多拉一次 `/v1/models`（实测 2.3s），版本响应自带 `model{name,type}`。

### 本版新增（并行交付）
- **`_评论.txt` 跟随 `rename_to_civitai` 改名**：v2.6.31 的已知边界（按 C 站名改名后评论文件留在旧名前缀下）已修，sidecar 名单补上该后缀，改名与回退一并处理。
- **资源库自动化面**：`GET /api/automation/gallery`、`GET /api/automation/gallery/item`、`GET /api/automation/gallery/tags`、`POST /api/automation/gallery/op`（收藏 / 加摘标签 / 删除）、`GET/POST /api/automation/gallery/scan`。删除走系统回收站，且只回收媒体本体、不连带 sidecar（与界面「删除只回收媒体本体」同口径）。

### 升级注意
- 只替换 EXE，配置 / 任务 / 历史 / 模型 / 缓存都保留。浏览器扩展本版无功能改动，但 2.6.31 之后已从 2.2.0 升到 **2.3.0**（固定扩展 ID）：2.2.0 及更早的用户需一次性「移除旧条目 → 加载新目录」，之后每次只需「重新加载」；已在 2.3.0 的用户无需重装。

### 测试基线与已知边界
- 发布前实测（隔离目录直接运行打包后的 v2.6.32 EXE）：pytest **1168 passed / 7 skipped / 401 subtests**；`smoke_automation` **42/42**（含 gallery 五项）；`ai_flow_audit` **12 步、阻塞项 0**（1.6s）；`ai_ui_audit` **6/6**（外部改配置后前端 1.03s 生效）。
- **评论正文仍需已登录标签页**：API Key 对评论计数一律返回 0，纯桌面端只保证评价；「登录会话能拿到非空评论正文」仍未实测证实。
- **评价最多 250 条**（5 页 × 50），超出时文件里写明「站点共 N 条，本次只保存前 250 条」。
- **不做历史回填**：只有新完成的下载才生成评论文件；`/history` 清理也只删记录与历史缓存，不动模型。
- **自动化端点仅本机信任**：面向本机 AI / 脚本，不额外做鉴权，不要暴露到公网。
- `/download` 的 `skipped=exists` 预判只看单条 `url` / `model_id`；`urls` / `file_ids` 批量与关闭分流时不预判（算不出落点），行为同旧版。

## v2.6.31：扩展↔桌面端这条链路修通，评价/评论回到归档里

这一版全部围绕一件事：**"油猴脚本能下评论、详情图和提示词，做成桌面端+扩展之后就不行了"**。逐条实测之后，原因是四个不同的洞，不是一个。

### 修复（用户能直接感觉到）
1. **扩展"发送当前页到 CFT"自 5ba4e53 起全量 HTTP 500**：桥固定按 `fn(url, dest_subdir)` 两参调用处理函数，注册方 `dl_submit_url` 却只收一参。注册函数换过一次，注释没跟上，所以看起来"接口挂了"其实是 arity 崩了。现在两参契约写回注释并加了回归用例（用 `inspect.signature` 钉住）。
2. **非 PG 分级的示例图连图带提示词静默丢失**：官方 `/api/v1/images` 的过滤是 `browsingLevel ?? nsfw ?? publicBrowsingLevelsFlag`，**带 API Key 也默认只放行 PG**。实测同一张 Soft 图：`browsingLevel=1 → items=0`、`=31 → items=1`。桌面端此前从不传这个参数。
3. **归档状态面板把"拿不到状态"渲染成"共 undefined 页 · 完成 0 · 跳过(已归档) 0"**，一次通信故障被说成用户的归档结果。
4. **镜像站上的单图归档会把跨站匿名请求记成"带你的登录状态"**：请求链路里没人带发起页 URL，站点判定退化成默认 `civitai.com`，于是 civitai.red 的图页真的向 civitai.com 发了请求（跨站时 `credentials:'same-origin'` 等于不带 Cookie），却被记成页面通道成功。现在单图必带发起页 URL、**host 判不出就绝不借道**、单图与批量共用同一把防重入锁。

### 新增
- **下载完成后自动抓评价/评论**，落成 `<模型名>_评论.txt`，随模型一起移动/回收站/更新替换。走桌面端自己的路径：`Authorization: Bearer <已保存的 Key>` 打 C 站 tRPC，**不依赖浏览器扩展**。实测某模型版本拿到 67 条评价、接口报 `totalItems=67 / totalPages=2`、翻页 2 页拿全。
- **扩展的评论/评价/样图提示词改借你已登录的 C 站标签页同源代发**。此前把它判成"站点关闭了内部 tRPC"是错的：401 拒绝的是**没有请求上下文的裸探测**，丢的是登录上下文，不是功能。同时把 tRPC 入参按站点当前 schema 重写（`entityType` 小写、第一页不能带 `cursor:null`、不给 `repliesDepth` 就永远没有回复、评价按 `page` 翻页且 `modelId`+`modelVersionId` 必须同传、评论节点早已没有 `children`），401 熔断改成按 `procedure + 通道` 分别记录。
- **扩展弹层补齐筛选与联动**：列表只列 C 站模型页，汇总行把筛掉了多少说成事实（`共 4 个标签页 · C 站 3 · 可提交模型页 3 · 重复合并 1 · 非 C 站已忽略 1 · 跨 2 个窗口`）；每行显示类型/底模/版本/大小/缩略图，`需登录态`、`限流退避`、`本站 404`、`取数失败`、`旧缓存值` 各自成徽章，一律不塌成"没有数据"；新增任务区显示"发送到 CFT 之后"的解析/下载进度（排队·百分比·速度·落盘目录·已完成/失败），快照存扩展 storage，关掉小窗再打开还在。
- 浏览器扩展版本 Chrome 侧 2.1.0 → 2.2.0；Firefox 侧同步筛选/富化/任务区（Firefox 没有 offscreen，归档类能力仍只在 Chrome，差异写进其 README）。

### 已知边界（不粉饰）
- **评论正文需要真登录会话，API Key 也不行**：带 Key 对 `model/image/post/article/review` 各种 `entityType` 的 `commentv2.getCount` 一律返回 0，v1 的 `comment.getInfinite` 线上 404；未登录时模型页 DOM 连 Comments 标签都不渲染。所以纯桌面端流程只保证评价，评论要走扩展+已登录标签页。**"登录会话能拿到非空评论正文"这一跳至今没有被任何路径实测证实**，产物文案也不承诺"已拿到全部评论"。
- 评价翻页上限固定 5 页 × 50 条 = 250 条（热门版本实测有 18481 条），超出时文件里如实写"站点共 N 条，本次只保存前 250 条"。
- `model_manager.rename_to_civitai` 的 sidecar 名单未含 `_评论.txt`：按 C 站名改名后评论文件会留在旧名前缀下。
- 不做历史模型回填，只有新下载完成才生成。

### 测试基座
`tests/test_extension_batch.cjs` 自 2.1.0 起就没跑过（`background.js` 加了 `import` 之后 `vm` 直接 SyntaxError），"pytest 全绿"一直掩盖着扩展侧零回归。修好之后新增 `test_page_transport.cjs`(13) / `test_extension_trpc.cjs`(8) / `test_popup_integration.cjs`(10) / `lib/enrich.test.cjs`(37) / `tests/test_trpc_comments.py`(29)，Python 侧 808 passed。

## v2.6.30：示例图本地永久缓存 + 视频首帧不再空白

两条直接反馈：「示例图每次都要重新从网上下载」，以及「模型播的是视频时首帧直接空白，详情页不显示，鼠标移过去才播，体验很割裂」。

**远程帧在软件侧留一份**。此前 `get_covers_multi` 只把 CDN 直链交给浏览器，软件侧零持久化——浏览器自己的 HTTP 缓存一失效就从头再拉，重启即归零。现在同一条帧的字节永久落 `APP_DIR/detail_thumb_cache`，命中就直接出 `data:`，**第二次打开零网络**；未命中时首屏 RPC 依然只回一个 URL（不"顺手补一张"，首屏延迟不变），另排一次后台入盘（单线程串行、同一 `档位:URL` 只排一次、上界 256 键）。代价如实写明：首次打开会多一份我们自己用的字节，换的是第二次以及以后每次。**档位只有一个数**：瀑布流 460、详情 512，且详情的 512 必须与前端随后那次 `get_cover_b64`（默认 512）同档——两处一旦分叉，同一帧被取两次、落两份，第二次打开详情还多跑一趟网络；缓存键同时归一到「源图 URL + 档位」，因为前端拿到的是后端改写过的 `width=` 串，与各算各的键永远不命中。缩略图的字节闸改成独立的 `_THUMB_FETCH_CAP=8MB`，不再跟 `config.image_max_mb`——那个键管的是原图归档预算、能设到 1MB，此前设置一低就 `len(data) > cap → return ""`，瀑布流与详情的缩略图**整片空白且毫不提示**。

**视频首帧由程序自己出像素**。真实库 479 条 `images[]` 里 107 条（22.3%）是 `.mp4`，而这 107 条的 `imageUrl` 实测 **100% 为空**；纯 stdlib + PIL 又解不了 H.264，所以浏览器抓帧不能当主路径（窗口模式 `file://` 页面加载 `file://` 视频会污染画布，`toDataURL` 抛 SecurityError；远程 mp4 没有 ACAO 同样污染）。新模块 `video_thumb.py` 向 Windows 外壳要首帧（`native/CftChrome.cs` 里 `SHCreateItemFromParsingName` + `IShellItemImageFactory::GetImage`，`IIGBF_RESIZETOFIT|IIGBF_THUMBNAILONLY`），长边 ≤640 的 JPEG，原子独占落盘、已有首帧绝不覆盖、目标或目录是重解析点就拒。落点复用既有补帧管线的新 kind：`<模型名>.images/image_XX.jpg`，与 `video_XX.mp4` **同序号**（本地优先取用全靠这个约定，info 里没有字段可查）。消费侧三处一起接上：`<video poster>`（详情主图 + 轮播叠帧）、自动轮播把带首帧静图的视频帧当静帧参与换帧（否则视频多的卡片在自动模式下整帧被跳过，看着就是呆的）、详情缩略条。前端抓帧回传降级为兜底，只服务非 Windows（外壳不可用）与原片尚未落盘的远程视频。

独立复核（第二轮）报出的 P0 是这一版自己引入的：**补帧刚落盘就把视频从详情页挤掉**。`get_model_detail` 按「本地图片张数」倒推占位序号，视频项的 `image_01.jpg` 也被算成一个静帧槽位，于是远程循环正好 `continue` 掉那条视频——而触发它的正是默认开启的首次打开补帧，等于改动自己删掉了自己要修的画面。三处 `image_XX` 判定（占位 / 跳过 / 首帧认领）此前各写一份且口径不一（`fn[6:8].isdigit()` 遇三位数序号静默落空），统一收进 `_frame_slot` 一份：视频项的首帧静图归它自己，既不占静帧槽位、不选成封面，也不在轮播里以独立静帧身份出第二次（那是同一份字节挂两遍、还把视频伪装成照片）。P1 是门禁在任何带 `build/native/CftChrome.dll` 的 Windows 机器上恒红——那条用例默认跟随 `video_thumb.available()`，现在显式给定。其余七条 P2：详情 460/512 同帧取两次、读侧缓存键没夹取、入盘队列 `put` 在锁外导致"worker 刚收工这一单才挂上"的孤儿（键永久留在 `pending`，攒满 256 后整条链路哑掉且不自愈）、原片没落成时首帧被记成第二次失败（一次下载故障说成两个坏消息，文案还把根因写成"本机取不到首帧"）、`poster_local` 前端从不消费。

在冻结产物上实测到第三条回归并一并修掉：浏览器兜底模式（`--browser`）的页面是 http origin，Chromium 一律拒绝 `file:///` 子资源（控制台 `Not allowed to load local resource`），而 v2.6.29 的「本地优先」把本地 mp4 写成 `src="file:///…"`——**这条模式下本地视频根本不播**（`_local_video_uri` 的注释当年写着"由前端降级远程 URL"，但那条降级从未实现）。本地媒体现在统一过 `_playableMediaUri`：窗口模式原样，浏览器模式换成同源 `/api/media?p=<绝对路径>`（只放行模型根目录内、支持 Range）；路径解析用 `new URL()` 并 `decodeURIComponent`（真实库里就有带空格与中文的模型名），UNC 补回 `//host`。

第四条是界面上报的「纯视频模型一直显示正在补齐示例图」。实测根因不在外壳取帧（那是毫秒级），在**首帧排在它自己的原片后面**：真实库 108 个有 info 的模型里 **19 个示例图全是 `.mp4`**，一条原片 8.9~19MB（本地已落盘的那个模型 3 条就 55MB），补帧清单是 `[video,poster]×3`、总时限 120s×6=720s，而 `done` 只在整片落盘后才加一——慢流下行里一动不动几分钟，看起来就是卡死。CDN 帮不上忙：`width=460`、`width=460,format=jpeg`、`resize=thumbnail` 三种写法实测全部返回 `content-type: video/mp4`（8,921,366 / 2,314,133 / 8,515,285 字节），首帧只能自己解。改法不新增配置键：首帧**自带源**——本地已有原片就零网络取，没有就另取一条 `width=460` 的小视频档（2.3MB 而非 19MB）当参考片，出帧后即删，且参考片只落 `APP_DIR/video_probe`，**模型目录里只会出现 `image_XX.jpg`**，不会留下半个视频或临时文件；字节封 12MB、单条封 90s，取不到记「跳过（这一帧留到下次）」而不是失败。补帧清单顺序统一成 **静帧 → 首帧 → 原片**（画面先出现、整片最后补），`_download_video` 每 256KB 把「正在下什么、已收多少 MB」写进任务状态，那行从此一直在动。

第五条是实机验收自己撞出来的：**首帧被写成了一块纯黑**。验收换了一个纯视频目标后报「疑似占位图」——`image_01.jpg` 357×640、4307 字节、**整张只有一个颜色（标准差 0/0/0）**，而同一条帧由外壳取出来是 32045 字节、60829 个颜色。字节指纹对上了 `save_model_video_poster` 的 PIL `quality=82`（同尺寸同参数的纯色帧逐字节 4307），也就是浏览器在 `readyState>=2` 那一刻 `drawImage` 时**画布还没解出画面**，Chromium 不报错、直接端出一张黑图回传。危害有两层：用户看到的「首帧空白」换成「首帧一块黑」，而「本地已有首帧不覆盖」随后把后端外壳这条真出路永久挡死（同一轮任务状态里因此是 `done:1, failed:1`）。改法把「这张图有没有画面」当成边界校验：`image_gallery.is_flat_image` 按 64px 缩略统计颜色数与三通道标准差（≤4 色或标准差 <3 判纯色），后端在写盘前拒收、前端在发 RPC 前用同一判据自查并退回「未试过」；盘上已有的纯色旧图按「还没补齐」重取一次（每进程每帧只重取一次，否则首帧本就是黑场的淡入视频每次打开详情都要重下参考片），排队与执行之间若已被写好一张真图就跳过不覆盖。`/api/media` 那条也一并补齐：独立复核指出桥侧白名单只有 `cfg["media_roots"]`，而真实配置是 `media_roots` 为空、`models_dirs` 四个根——本地模型视频换了同源地址却照样 403，症状与没修一致，只是错误从「被拒载」挪到「服务端无权访问」，原先只断言「没有 file:/// 被拒载」的验收看不见。白名单现在并入模型库根，验收改成直接对模型目录里的 `video_XX.mp4` 要一次 200/206。另收复核的三条小修：`imageUrl` 指向 `.mp4` 的条目不再被当静帧排队（那种下载必败，还会让取帧分支永远进不去）、`image_(\d+)` 序号判定收成模块级一份、`get_cover_b64` 补上墙钟截止点（只有 socket 超时时，一条慢流能钉死唯一的入盘 worker，`pending` 攒满 256 后整条缓存链路哑掉）。回归 766→**777 项通过、7 项跳过、68 组子用例**，轮播用例 22→**23 项检查点**，界面用例 356 项。详见 [多图契约 §1c](docs/media-gallery-contract.md) 与 [版本说明](docs/releases/v2.6.30.md)。

## v2.6.29：模型示例图加载性能（视频误判修复 + 显示档降级 + 缓存扩容 + 按需落盘）

「有些模型的图要 1 分钟甚至 5 分钟」排查到的主因不是网络，是**视频被当图片处理**：真实库 114 个模型 / 479 个 `info.json` 图片条目里 `type` 字段 **100% 缺失**（条目只有 `url/width/height/nsfw`），而判定只认 `type=='video'`，于是 **107 条（22.3%）`.mp4` 被当静帧**——瀑布流拿到 `.../width=460/x.mp4`，CDN 回 `content-type: video/mp4` 的 1,283,945~2,314,133 字节，`<img>` 永远解不出来但带宽已花掉；查看器更糟，视频 `original` 档实测均值 **19,429KB**，下完交给 PIL 必然报错，个别还撞「超过 25 MB」。判定改成「`type` 或 URL 尾缀」并收敛成 `reverse_parse.is_video_image_entry` 一份（`gui` 的封面下载链路此前也在用只认 type 的那份，会把 mp4 直链当封面）。实测同一张 1920px 图：原图档 1,450,825 字节 / 2.75s，显示档 `width=1440,quality=80` **94,168 字节 / 3.74s**——单轮计时没赢（链路吞吐实测在 8.2KB/s~1760KB/s 之间抖），但字节少 15.4 倍，收益在尾部延迟、缓存容量与重复查看上，不在「这一次更快」。视频帧现在 **0.016s、0 字节**返回明确文案，不再先下 19.4MB 再失败。

显示档降级有个必须防的坑：全库 479 条 `width` 都在（median 1080），**328 条（68%）本来就 ≤1440px**，无脑请求 `width=1440` 会上采样——实测一张 682KB 的窄图被顶成 1,218,800 字节，比不降级还大。规则改为按实际宽度收口，且 CDN 实测**忽略** `format=` 与 `resize=`（返回体字节数与不带时一致），只用 `width=`/`quality=`。`width=/quality=` 转码会剥掉 EXIF 与 UserComment，所以显示档字节绝不用于提取生成参数，取不到就退回 info 的 meta 并在查看器如实标注「生成参数未从原图读取」；**保存图片与复制图片仍走原图档**。

缓存：`gallery_cache_mb` 默认 **1024→8192**、可配上限 **8192→65536**（全库原图约 3.3GB = 静帧 1.19GB + 视频 2.08GB，1GB 预算必然把「看过一次」的档淘汰掉，这才是「加载一次之后很久都不会变」不成立的原因）；新增分档上限 `image_max_mb=20` / `video_max_mb=100`，并让 `webui` 与 `image_gallery` 共用同一实现（此前同一配置键两处各钳一套：负值一处回默认、另一处钳 1MB；`normalize` 允许 2000/4096 而运行时钳到 1024，用户调大被静默截断）；`fetch_deadline_s=120` 补上 wall-clock 总时限（原 `timeout=25` 是 socket 级，慢流能挂几分钟）。**已知代价**：静帧上限从旧的 25MB 收到 20MB，本地 20–25MB 的原图会改判「图片超过 20 MB」，可调 `image_max_mb` 恢复。

按你要求把图拉进模型目录：打开详情后按需把缺的帧补到 `<名>.images/`（同时只 1 个任务、任务内串行 1 张、已存在即跳过、可取消、磁盘余量不足就跳过并写明原因），轮播与详情的帧来源由「远程优先」改为**本地优先**；此前 161 个模型 0 个有该目录，读盘通道一直空转。落盘守卫必须查 `FILE_ATTRIBUTE_REPARSE_POINT`——实测 `os.path.islink()` 对 Windows junction 返回 False 且 `mklink /J` 无需管理员权限，只查 islink + realpath 同层会被同层 junction 绕过。自动补帧每个模型最多落 3 个 mp4（与既有 `_ensure_local_videos` 同口径），要全量视频用详情里的「下载全部图片」。独立复核提出的「covers 没带 width、防上采样是死代码」经实测**驳回**：`width` 由 `image_gallery.generation()` 提供，删掉重复赋值后接线照旧成立；但据此补了一条从 `get_model_detail` 一路打到真实请求 URL 的守卫，并修掉它报的三条真问题（`get_gallery_cached` 读缓存不带档位导致快路径永不命中、复制图片被降级成显示档、视频判定两份实现分叉）。

落盘链路另补四条 P2：`gui._download_image`（设为封面 / 封面下载的落点）此前整段 `r.read()`，既不计量也无墙钟截止，一条伪装成 `.jpg` 的慢流就能吃满内存并挂住后台线程，现与查看器共用同一份 `image_max_mb` / `fetch_deadline_s` 档位；`set_model_cover` 补上补帧那套重解析点 / 同层守卫（`os.path.islink()` 认不出 junction）；写盘的 `.tmp` 改独占创建，但**只拒目录与链接**——上次中断留下的普通 `.tmp` 必须清掉重来，一律拒绝会让那一张图永远补不进去（补帧每次打开详情都会重试同一批目标），而失败路径原先那句无条件 `exists + unlink` 的兜底清理会把守卫刚拒掉的别人的文件直接删掉；`download_all_images` 不再把「已存在」计进「新下载」，前端文案改成「新下载 X 张，已存在 Y 张」。回归 714→722 项通过。

把轮播用例真正跑起来之后又抓到两处**只在实机才会现形**的缺陷（`tests/test_masonry_carousel.cjs` 因 `index.html` 默认标签是「批量下载」而 `#page-models` 处于 `display:none`，从写下那天起就没跑到后半段，`532915c` 上以同样方式失败，已逐项与基线对拍确认）：一是**关掉「瀑布流自动轮播」后卡片停在最后一帧不动**——`_mmAutoSetInterval(false)` 只 `clearInterval`，而 `_mmAutoTick` 在开关关闭时提前 return，负责回收的 `_mmAutoSweep` 再也轮不到，实测关掉后 2 张非悬停卡片各剩 1 层叠帧；现在关闭时把 `_autoPlayers` 逐个 `_stopCarousel` 收干净，设置项即时生效分支也接上同一个函数。二是**v2.6.28 的「真淡入」其实没有淡**——刚 `append` 的元素在这一帧之前没被算过样式，浏览器没有「变化前样式」可比，rAF 里改 `opacity` 被当成初始值直接落到 1（实测 computed opacity 从 `1` 起步），现在 `append` 后先读一次 `getComputedStyle(el).opacity` 强制那次样式计算，并在用例里同时盯住「起始值 <0.9」与「过程中出现 intermediate 值」，防止退化成延迟硬切。用例侧另修了四处口径（采样要取 DOM 最后一张叠帧、慢网帧必须是远程 URL、清零类断言要先关自动节拍、淡入窗口要跨过 0.35s），`tests/test_ui_preferences.cjs` 里写死的「7 个导航页签」也改成核对页签集合（本仓库多一页「资源库」实际 8 个，同样在基线就失败）。轮播用例现 **15 项检查点全绿**。全量回归 651→**714 项通过**（新增 `tests/test_gallery_display_tier.py`、`tests/test_images_autofill.py`，真实库只读对拍用 env 开关默认跳过）。详见 [多图契约 §1b、§3e](docs/media-gallery-contract.md) 与 [版本说明](docs/releases/v2.6.29.md)。

## v2.6.28：模型库多图轮播修复 + 淡入与自动轮播

模型库瀑布流的「一张模型多张图、约 3 秒轮一张」此前**整体哑火**。根因不是取不到帧，是没人去取：页面真正滚动的是 `main.content`，而多图帧的预取监听挂在 window（冒泡阶段）与 `#mmMasonry`（它自身 `scrollHeight == clientHeight`，根本不滚）上，元素上的 `scroll` 事件又不冒泡——两处一次都没触发过。首屏渲染时瀑布流还在折线以下，视口内卡片实测 0 张，于是 `get_covers_multi` 一帧都没请求，之后无论怎么滚都不补，hover 自然无帧可轮；预取失败又被静默 catch，界面上连报错都没有，只剩「就是不播」。现在改成 window 捕获阶段监听（任意滚动容器都能收到），并在 hover 命中未预取的卡片时就地补一次请求（会话内按模型去重，确实没有多图帧的模型不会被反复问；请求失败的路径放回待请求，下次还能补）。同一处还修了第二个坑：轮播心跳原来只在首帧挂载成功后才排下一拍，首帧预载一失败就永久停摆，现在进 `_startCarousel` 就挂上。真实 Chromium 对你机器上的 4 图模型实测：滚动后预取请求发出，hover 挂出第 2 帧、3.6 秒后换成第 3 帧且始终只有一层叠帧、移开鼠标清零，未预取的卡片 hover 当场补请求。同一轮还在打包产物上实测到第二个缺陷：**鼠标移开后晚到的预载帧会挂成一张永久孤儿图**（`_stopCarousel` 只清当前叠层、不取消在途预载），表现是卡片上叠了两层、移开后还剩一张要等重渲染才消失；现在停播后回来的帧会被归属检查丢弃，收摊改成按 DOM 清掉全部叠层，`rearm` 也不再给已停播的本轮排下一拍。同轮把观感和"自动轮播"补齐。**换帧改成真淡入**：CSS 本来就有 0.35 秒的 opacity 过渡，但代码在插入之前就把 `style.opacity` 写成 1，等于自己把过渡废掉了，所以看着生硬——现在新帧以透明插入、下一帧才抬起，旧帧压在下头等新帧淡到位再摘（两张同时半透明会透出底下的主封面，反而闪一下）。**不悬停也会自动轮播**：每 3 秒只推进一张卡片，在"视口内 + 没被悬停 + 确实有多图帧"的卡片间按游标轮转，所以整屏是"隔几秒动一处"而不是同时闪；悬停立刻接管这张卡按自己的节拍走，移出鼠标回到主封面，卡片滚出视口就停播回收。自动模式不播视频帧（一屏多路解码不划算，悬停时才播），并且在后台标签页、`prefers-reduced-motion` 减少动效、以及不在模型页时全部不跑，不会在背后偷偷拉流量。新增设置「界面 → 瀑布流自动轮播」，默认开，关掉后只在悬停时轮播。实测：新帧插入瞬间计算值 opacity 为 0、抬到 1 后仍处在过渡中间值（淡入确实在跑），交叉期单张卡片最多两层；鼠标完全不碰网格时也会自动挂帧并继续换到新帧，关掉设置项后 4 秒内不再挂帧。资源库页不受影响（`#libViewport` 本来就是自滚容器）。全量回归 694 项通过，`tests/test_masonry_carousel.cjs` 扩到 14 项检查点。详见 [多图契约 §3b–§3d](docs/media-gallery-contract.md)。

## v2.6.27：资源库（ComfyUI 生成图 / 视频）

新增与模型库并列的「资源库」页：索引 ComfyUI output 里的图片和视频，按类型 / 底模 / LoRA / 文件夹 / 标签 / 采样器 / 调度器 / 尺寸 / 时长区间筛选，可搜提示词（FTS5 全文）、可收藏、可播放视频。纯 stdlib sqlite 索引 + 纯 Python mp4 atom 解析，不引入 ffmpeg / PyAV；增量扫描（真实库 2792 条目首扫约 7 秒、无变化重扫 0.2–2 秒）；视频卡片进视口才挂载，250 张卡的并发流从 ~200 路降到 1 路。现代自定义节点工作流不走 KSampler 顺链，补一层纯字段名兜底并按实标注来源：提示词覆盖 29%→65%、底模分类 46%→68%，生成参数 seed 19%→68%、步数 37%→59%、采样器 37%→62%、调度器 37%→59%，视频帧率 0/532→532/532（按 `mdhd`+`stts` 算，拿不到就留空，不默认 30）；同名字段出现互相冲突的取值时不选边，留空并写明「工作流里有 N 个不同的 X，未按字段名猜测」。索引 schema 升 v2 后老库打开即迁移（0.36 秒，逐列核对老数据一列未变，不用删库重扫），并用 `extract_version` 自愈「文件没改就永远补不到新字段」的缺口（真实库补解析 2035 行 / 31 秒，第二轮 182 毫秒空转）。多选支持跨页与跨筛选，「选中筛选结果全部」由服务端分页取全 id、前端按 500 一片批量执行（收藏 / 加摘标签 / 送逆向解析 / 送工作流分析 / 删除，单次上限 2000）；收藏与标签可导出成 JSON 再导入（先试算报出匹配 / 收藏 / 标签关联 / 新建 / 认不出 / 有歧义六项计数，**只新增不删除已有标注**）；库目录改名换盘符后按「相对路径 + 大小 + 扩展名」把收藏与标签重连到新条目，策展不丢。列表与分面只覆盖当前配置的媒体根，把目录移出设置后不再残留打不开的卡片（记录保留，加回即恢复）。详情支持页内 `←`/`→` 逐件翻页，长提示词折叠成约 3 行、真的没露全才挂「展开全文（共 N 字）」（模型库共用的 `.detail-desc` 行为不动）。`.webm` / `.mkv` 补上纯 stdlib 的 EBML 解析：时长、帧率（`DefaultDuration` 是纳秒）、宽高与 `Tags→comment` 里的提示词 / 工作流走和 mp4 同一个后处理入口，来源标成 `ebml_tag`；用户库里这类文件是 0 个，验收用 ffmpeg 现造样本与 ffprobe 对账。续拉分页跳过分面聚合，整页 190ms→45ms；只影响某些扩展名的版本不再拖着整库重扫。删除只回收媒体本体，不连带共用的 `.json` 工作流边文件。模型库只新增 3 行扫描互斥守卫，功能零改动。详见 [版本说明](docs/releases/v2.6.27.md)。

同期并入：模型库 C 站视频预览与多图轮播（详情/瀑布流支持 mp4 + 首帧海报、封面有无筛选）、浏览器插件批量归档（多标签页三阶段状态机）。

## v2.6.26

文件夹父目录点击同步切换所有子目录、覆盖旧子目录选择；支持先排除父目录再单独显示子目录。只筛选，不移动文件，立即保存。详见 [版本说明](docs/releases/v2.6.26.md)。

## v2.6.25

标签页批量发送（扩展 1.3.0）、空 API Key 页面遮罩与后端新任务保护、反查五步教程 / 勾选与仅失败操作、自适应反查和历史表格、LoRA Manager 嵌套引用解析与多目录匹配。详见 [版本说明](docs/releases/v2.6.25.md)。

## v2.6.24：多文件选择与移除临时文件安全修复（2026-10-10）

- 修复 C站把权重文件标为 Diffusion Model 时漏列全部候选、直接退回主文件的问题。Diffusion Model、VAE、Text Encoder 等权重及已知权重后缀均可选择；仅有训练/配置附件时明确失败，不默认下载附件。
- 多文件询问的 10 秒倒计时从可见弹窗确认显示后开始。界面未打开或隐藏时不会隐形自动下载第一项；重复轮询不重置计时，勾选后停止自动选择，原有“第一个/全部”明确设置仍有效。
- 下载链接显式指定 fileId 时严格使用该文件；无效/不存在的 ID 不退回主文件。更新下载同样经过多文件选择。
- 下载列表右键新增“移除此任务”，按实际右键行的任务 ID 操作，同名文件或上次选中其它行不再导致操作错对象。右键与批量移除均明确提示清理未完成 .part，完成模型和历史保留。
- 移除活动任务保留取消信号和占用路径，等写入/重试线程停止后再清理拥有归属记录的 .part，避免删文件时仍写入、移除后重试复活或另一任务同时写同一路径。共有、链接、路径变化或权限失败的临时文件保留并说明，不删除目录/模型。
- 未完成清理意图持久化，退出后下次启动继续该明确请求；不扫除旧取消历史或归档时保留的断点。移入历史不是移除操作，不主动清理其断点。

验证：341 项后端、503 项前端、17 项桥服务、10 项来源检查，共 871 项。测试仅使用合成文件与 mock API；覆盖非主权重选择、隐藏窗口倒计时、同名右键定位、取消读写、退避重试、退出恢复清理和共享断点保护。未下载真实大模型。

发行附件：EXE、Windows 便携 ZIP、源码 ZIP、Chrome / Firefox 独立 ZIP、SHA256。扩展 v1.2.0，Firefox ZIP 未签名。源码和附件不含配置、Key、真实下载记录或私人诊断资料。

## v2.6.23：校验不一致文件手动关联（2026-10-10）

- 下载任务中 SHA256 不一致但已完整落盘的文件，新增“关联模型信息”入口：先读取本地实际哈希，显示官方哈希与来源模型/版本，明确确认后才保存关联。
- 关联只写同名 .civitai.info，复用已有历史缩略图；不修改模型字节、名字或位置，不重新下载，不调用正常下载完成回调，不删除更新旧版模型。
- 保留真实 SHA256 与官方声明哈希，明确记录手动关联及校验不一致。任务、下载历史和模型详情均保留警告，不把手动关联改成校验成功。
- 文件不完整、仍在下载、缺少明确来源、确认后文件变化、已有模型元数据时拒绝自动关联/覆盖。写入失败不会记录关联成功。
- SHA256 校验过程保存实际哈希与验证状态，任务重启及独立历史保留；新文件哈希改变后不会误显示旧关联仍然有效。

验证：319 项后端、494 项前端、17 项桥服务、10 项来源检查，共 840 项。仅使用合成文件、虚构模型和 mock API 测试，示例截图不含真实配置、任务、Key 或私有模型。原生窗口实现未改动。

发行附件：EXE、Windows 便携 ZIP、源码 ZIP、Chrome / Firefox 独立 ZIP、SHA256。扩展 v1.2.0，Firefox ZIP 未签名。更新仅替换 EXE，保留配置、下载、模型与缓存。

## v2.6.22：WeiLin 提示词解析修复（2026-10-10）

- 工作流分析与大图生成数据共用提示词解析器，支持 WeiLinPromptUIWithoutLora 的 STRING / CONDITIONING 输出，读取字符串或 JSON prompt 字段，以及已知文字节点的外接输入。
- 优先读取 PNG 中实际执行的 API prompt 图，沿采样器正负条件连接提取；不再按节点排列顺序猜正负、不再误读未使用或禁用的旧 CLIP 节点。仅有 UI 工作流时排除禁用/绕过节点并按真实连接读取。
- ConditioningZeroOut 不再被误解析成上游正向提示词；页面明确显示条件已清零说明，不提供错误的负向文本。兼容标准 CLIP、SDXL 文字输入、Conditioning 组合和已知 Guider 连接。
- 不执行自定义节点或随机模板，不使用 ShowText 的旧缓存当作当次输出。未知外接触发词和随机结果无法还原时显示说明，保留已保存输入，不声称恢复缺失数据。
- 旧版生成数据/预览缓存自动失效并重新解析，已缓存原图继续保留、复用，不需要清空缓存或重新下载原图。
- 私有样本回测 34 / 34 可读取已保存正向提示词，两处结果一致，全部原图字节不变。回归测试仅提交合成 PNG / 图结构，不提交真实图片或提示词。

验证：301 项后端、485 项前端、17 项桥服务、10 项来源检查，共 813 项；另有 34 张私有样本只读回测。原生窗口实现未改动。

发行附件：EXE、Windows 便携 ZIP、源码 ZIP、Chrome / Firefox 独立 ZIP、SHA256。扩展 v1.2.0，Firefox ZIP 未签名。配置、API Key、任务、缓存及私人诊断数据不进入源码或发行包。更新仅替换 EXE，不移动模型。

## v2.6.21：整卡双名称自适应（2026-10-10）

- 修复 C站名称被强行撑满整个名称区、本地文件名被挤入底部资料，导致两种名称之间出现大块固定空隙。两种名称现在紧接排布，作为一个组在底部资料上方的剩余区域内垂直居中；作者、分类、版本与大小仍置底。
- 整卡剩余空间足够时，本地文件名也完整换行显示，不播放滚动动画；放不下时才恢复单行滚动。卡片缩小/放大、全局字号及缩放改变后重新判断，不需要用户额外开关。
- C站名称优先使用可用行数，能显示全就显示全，放不下才省略；为本地名至少保留一行。没有 C站信息的模型，本地名称同样按实际空间决定换行或滚动。
- 部分覆盖及常驻样式不变；名称滚动设置保留 v2.6.20 的 70px/秒、350/250 毫秒默认值及用户自定义值。
- 按真实字体和宽度测量文本，缓存测量结果；屏幕外动画仍暂停，临时测量元素不参与卡片布局，不移动模型文件。

验证：280 项后端、484 项前端、17 项桥服务、10 项来源检查，共 791 项。整卡名称检查覆盖大卡片完整显示、小卡片恢复滚动、放大取消动画、缺失 C站名称、底部资料与设置持久化。原生窗口启动逻辑未改动；安装后另行核实原生窗口可见、队列和配置保留。

发行附件：EXE、Windows 便携 ZIP、源码 ZIP、Chrome / Firefox 独立 ZIP、SHA256。扩展 v1.2.0，Firefox ZIP 未签名。配置、API Key、任务、缓存及私人备份不进入源码或发行包。

## v2.6.20：整卡名称空间分配与可调滚动（2026-10-10）

- 整卡悬浮覆盖时，C站模型名从顶部使用全部剩余空间自动换行，能完整显示就完整显示，放不下才按可用行数省略。保留完整名称供悬停查看，不滚动这块多行名称。
- 本地 LoRA 文件名仍是单行循环滚动；作者、基础模型/类型、版本与大小统一置底。不再把名称居中而留下额外上下留白。部分覆盖与常驻卡片保持原来的单行规则。
- 卡片大小、全局字号及窗口缩放改变时，自动重新计算主名称能显示的行数；极短横图仍可滚动查看底部资料，勾选按钮独立置于上层。
- 设置 → 外观与布局新增名称滚动速度、开头停顿、末尾停顿三个选项，立即应用并自动保存。默认 70px/秒（原为 28），开头 350 毫秒（原为 1200），末尾 250 毫秒（原为 800）。速度可调 10–240，首尾停顿均可调 0–5000 毫秒；0 表示不等待。
- 非整卡多行主名称继续使用单行循环：短名称不动，屏幕外暂停，减少动态效果时取消滚动。调整速度只更新文本动画，不改卡片/列宽；下载轮询重建行继续保留滚动进度。
- README 和整卡名称演示截图同步更新。截图均使用合成模型与虚构文件，不包含用户配置、真实任务或私有模型。

验证：280 项后端、481 项前端、17 项桥服务、10 项来源检查，共 788 项。13 项新增界面检查覆盖主名称换行/省略、本地文件名单行滚动、底部资料、尺寸变化、整卡/部分切换、设置即时保存和重开持久化；隔离 WebView2 启动及隐藏窗口恢复通过，原生异常为 0。

发行附件：EXE、Windows 便携 ZIP、源码 ZIP、Chrome / Firefox 独立 ZIP、SHA256。扩展 v1.2.0，Firefox ZIP 未签名。配置、API Key、任务、缓存及私人备份不进入源码或发行包。更新只替换程序，不移动用户模型或重启已完成下载。

## v2.6.19：启动窗口恢复、名称滚动与悬浮滚轮（2026-10-10）

- 修复后台已启动但主窗口被启动器隐藏，健康接口却误报窗口已经显示：首次页面加载后核实原生可见状态，必要时显式显示；刷新页面不反复强制抢回已最小化的窗口。
- 重复打开按已核验的真实实例 PID 查找并恢复原生主窗口，不再仅凭“CivitaiFreeTool”标题误激活同名文件管理器。补齐 64 位窗口/互斥句柄声明。原生实例仍启动中时不擅自跳浏览器；浏览器模式再次打开仍展示浏览器。
- 被截断的模型名称保留完整文本并自动循环滚动：开头停顿 1.2 秒，再以约 28px/秒向末尾滚动，末尾停顿 0.8 秒后重新开始。覆盖模型列表/瀑布流、下载任务/历史、更新和反向解析中的名称；短名字不动，屏幕外和隐藏页面暂停，减少动态效果时保留静态省略及完整悬浮名称。
- 下载列表轮询更换行时延续名称动画位置，不每秒重置到起点；只动画文字，不改动卡片、行高或列宽。
- 修复鼠标停在悬浮介绍上时列表滚轮被拦住；长介绍仍可滚动查看，到边缘后继续滚动模型列表。二级菜单/右键菜单能滚动时优先滚动自身，否则继续滚动当前模型列表。Ctrl/Alt 的既有调整用途不变。
- 整卡覆盖改为文字居中分组，不再全部挤在底部而留下大块空白；内容放不下时靠上并可滚动，不裁掉末尾。下方部分覆盖保持原样。
- README 更新说明与深浅色整卡悬浮示例。

验证：276 项后端、468 项前端、17 项桥服务、10 项来源检查，共 771 项。隔离 WebView2 验证隐藏窗口恢复和既有操作安全，原生异常为 0。实际安装后核实窗口可见，而不是仅凭页面 loaded 判定启动成功。全部文件操作测试只用临时模型。

发行附件：EXE、Windows 便携 ZIP、源码 ZIP、Chrome / Firefox 独立 ZIP、SHA256。扩展 v1.2.0，Firefox ZIP 未签名。配置、API Key、任务、缓存及私人备份不进入源码或发行包。

## v2.6.18：瀑布流悬浮介绍、透明表格与菜单提示（2026-10-10）

- 设置 → 外观与布局新增“瀑布流卡片介绍”：常驻介绍、只看封面并悬停滑出、只看封面并悬停淡入。默认保持现有常驻样式；可选择下方部分或整个卡片覆盖，立即保存。
- 悬浮介绍使用半透明深底与亮字，浅色主题使用亮底与深色字；主名称 15px、辅助信息 13px，仍随全局字号变化，不放大整个界面。短横图卡片的介绍可滚动查看，独立勾选按钮保持在最上层。键盘聚焦也展示介绍，减少动态效果时取消过渡。
- 修复瀑布流本地文件名未受样式约束而换成两行：统一单行省略；完整文件名和路径仍可悬停查看。
- 修复模型管理二级菜单的用途说明被菜单遮挡：提升独立提示层级并按窗口及缩放限制位置，不拦截鼠标点击。
- 原生窗口已启用 Mica / Mica Alt 客户区材质时，下载管理等表格的容器、表头、斑马纹、选中及悬停行使用半透明色，不再用整块实色盖住材质；普通窗口和浏览器仍保留清晰背景。此项不保证透明显示后面的其它窗口，Mica 本身不是实时毛玻璃。
- 更新管理表格宽屏吸收剩余宽度，不留右侧空白；窄窗仅在确实溢出时横向滚动。继续支持拖动列宽与本地保存。
- 更新管理“共多少模型”统一按实际显示的本地模型和有效缓存合并计算，修复列表有内容但总数为 0 的显示。

验证：266 项后端、454 项前端（含 21 项新增外观检查）、17 项桥服务、10 项来源检查，共 747 项。隔离原生 WebView2 验证悬浮布局、提示层级及既有操作安全，原生异常为 0。测试使用合成模型和临时文件，不移动用户模型。

发行附件：EXE、Windows 便携 ZIP、源码 ZIP、Chrome / Firefox 独立 ZIP、SHA256。扩展仍 v1.2.0，Firefox ZIP 未签名。配置、API Key、下载任务、缓存及私人备份不包含在源码与发行包中。

## v2.6.17：批量选择安全、改名移动与下载历史修复（2026-10-09）

- 修复筛选外隐藏模型仍被勾选并参与批量移动：底模、类型、作者、状态、目录、关键词改变时，清除不可见选择；所有批量入口再次限制在当前显示行。不会恢复或重新整理用户已经移回的模型。
- 后端明确传入空列表 / 未匹配路径时，不再退回“全部模型”；拒绝重叠的后台改名操作。
- 修复批量改名还在后台执行时就提前扫描，导致列表缓存旧文件名、反向解析 WinError 2。改名完成后才刷新；已知改名/移动立即同步模型行、反向解析队列、下载历史、收藏与更新缓存；仅跟随已记录的真实改名，不按相似名称猜文件。
- 内部扫描和反向解析路径规范化；报错中的两个反斜杠是转义显示，不是根因。文件确实被外部改名/删除时，显示明确提示，不继续对失效路径做哈希或联网查询。
- C站名、中文名和自定义改名统一处理全部已识别附属文件及 .images 图片文件夹。同名模型 / 侧车 / 图片目录冲突时不执行；途中失败尽量整体回退，回退失败明确报告。后续移动携带同名图片目录，不恢复用户已删除的旧目录。
- 右键一级菜单增加“移动到…文件夹”，仅操作右键当前模型，不夹带其它勾选；统一使用文件夹选择器、确认和带冲突检查的移动流程。
- 搜索框尾部内嵌 ×，只清搜索；“清除勾选”独立保留。整理、移动、扫描、选择等按钮和菜单补充用途悬浮说明。“整理模型”是按规则移动，不是刷新。
- 更新管理自动过滤文件已不存在的旧缓存路径，改名/移动同步更新缓存键，防止旧 284 条加新 252 条显示成 536；手动“同步本地模型”仍保留。不删除模型文件。
- 下载管理新增“移除已完成”：只收起完成项，下载历史和模型文件保留，不影响失败、取消、暂停、排队或下载中的任务。
- 下载表格大窗吸收剩余宽度，消除右侧大片空白和不必要的横向滚动条；窄窗仍可横向滚动，列宽可拖动保存。勾选框与点阵排序手柄放大并垂直居中。
- 下载封面悬浮窗不再只放大小图：单独读取 1024px 高质量在线预览、已缓存原图或本地高清封面；请求去重，内存缓存上限约 32 MB，不在悬停时自动下载完整原图。不存在高清来源时不能凭空增加细节。
- 正在下载 / 排队 / 重试 / 暂停的同一任务不作为失败历史展示；真实终态仍记录。历史轮询只在内容变化时重建列表，复用封面数据；封面实际变化按修订号更新，避免持续读取与闪烁。

验证：264 项后端；355 项既有前端、18 项工作流、27 项下载、15 项目录类型筛选、18 项操作安全界面检查（前端共 433 项）；17 项桥服务、10 项来源检查。隔离 WebView2 验证隐藏选择清除、图片目录改名、反查路径同步及旧更新过滤，原生异常为 0。全部自动测试使用临时文件和模拟桥接，不搬动用户模型、不重跑用户真实反查。

发行附件：EXE、Windows 便携 ZIP、源码 ZIP、Chrome / Firefox 独立 ZIP、SHA256。扩展仍 v1.2.0，Firefox ZIP 未签名。配置、API Key、任务、缓存与私人恢复备份不包含在源码/发布包中。

## v2.6.16：独立文件夹选择与模型类型筛选（2026-10-09）

- 文件夹显隐使用显式目录选择，子目录选择优先：隐藏 A 时仍可勾选 A/B；勾选 A、取消 B 则排除 B 及其子树，B 下更深的目录也可另行勾选。不移动、改名或删除模型。
- 设置 → 外观与布局增加“勾选文件夹包含子目录”，默认开启；关闭后只显示被勾选文件夹直属的模型，不自动包含未选子目录。保存后刷新模型列表，无需重启。
- 旧版隐藏目录设置保留并迁移，无需重新选一次。根目录直属模型单独控制；全部显示/隐藏覆盖所有层级。选择状态保存并在重开后恢复，保存失败不改变选择；支持键盘空格/Enter。
- 显隐菜单采用勾选框并显示当前状态、规则说明。同步前端配置，避免之后保存其它设置把刚选的显隐状态覆盖。
- 模型管理新增“全部类型”筛选：大模型（Checkpoint / UNet）、LoRA / LyCORIS、VAE、ControlNet、Embedding、Hypernetwork、放大模型、文本编码器、Motion Module、其它、未识别。与底模、作者、状态、关键词叠加，列表/瀑布流共用。
- 类型优先读取已有模型元数据；缺失时仅根据标准目录名称判断，不按文件大小、文件名或扩展名猜测。无法判断时保留“未识别类型”，不写回或篡改模型元数据。
- README 补充两项功能与虚构数据演示截图。

验证：249 项后端；355 项既有前端、18 项工作流、27 项下载、15 项新筛选界面检查（前端共 415 项）；17 项桥服务、10 项来源检查。隔离 WebView2 验证父目录隐藏/子目录显示和类型筛选，原生异常为 0。测试只使用临时文件与虚构数据，不操作用户模型，不发起真实大文件下载。

发行附件：EXE、Windows 便携 ZIP、源码 ZIP、Chrome / Firefox 独立 ZIP、SHA256。扩展保持 v1.2.0，Firefox ZIP 未签名。配置、任务、运行缓存、API Key 和恢复备份不包含在源码及发布包中。

## v2.6.15：下载操作、命名、列宽与工作流完整模式（2026-10-09）

- 手柄拖动队列排序；同时下载数量 1–32 个。重试等待与真实下载状态分开，修复重试恢复后显示等待中。
- 下载管理新增“开始 / 继续选中”：只处理勾选任务，不把空选择当全部；保留全部开始、全部暂停和单项暂停。新任务 ID 增加随机唯一标记，避免短时间同名任务撞 ID 后误操作其它任务。
- 任务入队前优先取得 512px 封面缩略图，等待最多 3 秒，失败不阻塞模型下载；缓存写在软件数据目录，不提前在模型分类目录创建封面。旧未完成任务通过最多两个后台封面线程补缓存，避免反复请求。队列缩略图按任务 ID，不按同名文件串图。
- 下载管理 / 历史、模型更新管理、反向解析、工作流图片和引用模型支持鼠标旁的悬浮大封面；有本地路径时读取更清晰的 512px 缩略图，不加载原图。浮窗不截获鼠标，避免越界；离开、滚动、点击时收起。
- 下载任务、历史、更新管理和反向解析表格均可拖动表头右缘调整列宽，双击恢复该列默认，并独立记住宽度；窄窗横向滚动。模型列表既有拖动修正 CSS 缩放下的宽度跳变。勾选 / 小封面列仍保持窄列。
- 模型更新管理新增“同步本地模型”：重新扫描本地模型，清理已删除或不在当前模型库的旧更新缓存，刷新两页列表；不访问 C站，不移动 / 删除模型。目录离线、扫描失败或缓存保存失败时保留旧更新记录；同步和在线更新检查互斥。
- 设置 → 下载行为提供原文件名 / C站模型名 / 中文模型名；中文仅翻译名称，不翻译版本号，服务不可用时保留 C站名。旧中文命名设置迁移为新选项，多文件变体保留文件身份避免覆盖。
- “命名附加模型版本号”默认关闭。开启后使用“模型名字-原始版本号.后缀”，C站名 / 中文名改名、预览和手动编辑共用该策略；编辑框沿用下载命名默认设置。缺少版本信息不编造；原文件名自身带的版本文字不会被自动删除。
- 工作流分析新增 Forge / A1111 PNG parameters 读取：提示词、负面提示词、生成参数、明确记录的模型与 LoRA 引用。仅本地唯一名称匹配，不把未匹配名称猜成 C站模型链接；压缩的 ComfyUI PNG 元数据也可读取。
- 右上角“精简 / 完整”切换并记住视图：完整增加只读节点画布，使用实际节点 ID / 保存位置 / 输入连接画线，支持拖动平移、滚轮缩放、适合窗口和点击查看参数。没有连接数据时不造连线；Forge 没有节点图时明确说明，仅展示其已有参数。
- 工作流引用模型展示现有本地封面；不存在封面不会伪造或猜测在线模型。画布最多绘制前 300 个节点以保护性能，并明确提示；节点目录和解析数据仍保留全部。
- 延续 v2.6.14 的分类保护：全局目标不移动已完成模型，恢复的完成任务不重复触发元数据 / 移动回调。

验证：355 项既有前端、18 项工作流/多文件、27 项新增界面检查，240 项后端、17 项桥服务及 10 项来源检查；隔离 WebView2 验证自适配、真实节点连线与各页列宽入口。测试使用临时模型、虚构元数据和模拟桥接，不下载真实大文件、不操作用户模型目录。

Forge 元数据格式参考官方源码：[images.py](https://github.com/lllyasviel/stable-diffusion-webui-forge/blob/main/modules/images.py) 与 [infotext_utils.py](https://github.com/lllyasviel/stable-diffusion-webui-forge/blob/main/modules/infotext_utils.py)。

发行附件：EXE、Windows 便携 ZIP、源码 ZIP、Chrome / Firefox 独立 ZIP、SHA256。扩展保持 v1.2.0，Firefox ZIP 未签名。配置、下载任务、运行缓存与恢复备份不包含在源码及发布包里。

## v2.6.14：工作流自适配与多文件版本下载（2026-10-09）

- 修复已分类模型被意外移走：全局下载落点只影响后续下载，不移动已完成文件；旧完成任务不再重放完成回调。已有模型移动必须由用户明确执行。
- 工作流分析采用“报告式总结 + 自适配工作区”：内容区足够宽时为节点目录 / 只读节点详情 / 引用模型三栏；小窗口直接采用纵向报告，依次为模型依赖、正负提示词、节点目录和详情，不硬挤三栏、不缩小字体。
- 基于内容区逻辑宽度与字号判断，兼容界面缩放和侧栏折叠。窗口调整不重建结果，保留当前节点、搜索和展开状态。上传后收起大拖拽区，结果区域仍可拖入新文件；文件栏可重新选择 / 重新分析。
- 引用模型区显示本地匹配/缺失，路径与 SHA256 前缀默认折叠。提供打开模型和搜索下载；匹配失败独立提示，不误报全部缺失。正负提示词独立阅读/复制，提示词换行和行距优化，保持本地字体及主题。
- 去掉旧版仅显示前 40 个节点、前 20 个模型与提示词截断；保留实际节点 ID、输入关联和输出。API 格式显示真实参数名，UI 格式缺少参数名时按原始顺序显示、不猜测；PNG 同时带 UI / API 数据时按 ID 合并，避免重复。旧匹配响应不会覆盖新结果。
- C站同版本多个模型文件提供多选弹窗：文件名、格式/精度、大小、主文件标记、确认/取消；默认勾选第一个，无人操作 10 秒后默认下载第一个。勾选后停止倒计时；取消不入队。设置 → 下载行为 → 多文件版本下载方式可选择弹窗 / 直接第一个 / 直接全部，仅针对模型变体、不含训练附件。
- 文件选择按独立 downloadUrl 或 fileId 精确入队，保持每个文件的 SHA256 与元数据；同名变体加文件 ID 避免落地冲突。无法明确定位的变体不会冒充主文件下载。
- Chrome / Firefox 扩展 v1.2.0：桥接先确认提交，解析和多选继续在 CFT，避免 6 秒扩展超时与 10 秒选择等待冲突；弹窗及徽标不再把提交误称为已经开始下载。兼容旧同步入队方法，更新模型入口维持原有单文件行为。

验证：355 项既有前端、18 项新增浏览器检查、210 项后端、17 项桥服务；原生 WebView2 隔离验证大窗三栏、小窗报告与指定两个文件入队。使用临时模型 / 虚构 API 数据，无真实大文件下载。已通过登录页面核对示例版本的四个选项及独立 fileId，未点击站点下载、未提取登录信息。

发行附件：EXE、Windows 便携 ZIP、源码 ZIP、Chrome / Firefox 独立 ZIP、SHA256；Firefox ZIP 未签名。用户配置、下载记录和运行缓存不包含在源码 / 发布附件内。

## v2.6.13：失效目录记录清理与批量移动（2026-10-09）

- 下载落地文件夹的收藏胶囊不再因为目录失效而完全禁用。失效项仍能右键清理或中键取消收藏；不自动清空收藏，避免临时断开的磁盘造成收藏丢失。
- 目录/收藏胶囊右键增加“打开文件夹所在位置”和“删除收藏 / 失效记录”。失效路径打开最近仍存在的上级目录；删除仅清理配置记录，不删除磁盘目录和模型，保存失败保留原记录。
- 胶囊中键取消收藏并持久保存，保留实际目录。删除失效父目录记录同时清理其失效子目录收藏、折叠记录；失效的全局下载目标恢复默认，不改任务或下载历史。
- 原配置模型根目录不存在时，选择器回退到其它有效模型目录或默认下载目录；不把不存在的根目录伪装为可选目录。确认选择时再次检查，避免窗口打开后目录才被移除。
- 模型管理“整理”菜单新增“批量移动到…文件夹”：只处理勾选模型，一次选择目标并确认；可选择其它文件夹，不改全局下载位置。JSON、info、封面、示例图随模型移动，任务/历史/收藏路径沿用原有同步逻辑；同名冲突跳过、不覆盖，逐项显示进度和失败结果。
- 正在下载/写入的模型禁止移动；模型与附属文件移动失败时尝试回退，回退失败明确提示检查原目录和目标目录。不新增磁盘目录删除功能。

验证：355 项模拟界面、182 项后端、17 项桥服务及 10 项来源检查；隔离 WebView2 验证了右键记录清理、中键取消收藏及两个临时模型批量移动。仅使用测试配置/临时模型，无用户 Key 在线请求。

发行附件：EXE、Windows 便携 ZIP、源码 ZIP、Chrome / Firefox 独立 ZIP、SHA256；Firefox ZIP 未签名。

## v2.6.12：快捷键对齐、极简列表信息与状态胶囊（2026-10-08）

- 快捷键改为功能名称 + 绑定按钮；删除“使用”按钮和多预设选择。只有一套常规初始值，用户可自由修改，改动后绑定按钮左侧出现单项“重置”。按钮按列对齐，验证了标准/大字号、窄窗和全局缩放。
- 点击绑定按钮或聚焦后按 Enter 开始；录入一次后立即退出。Esc 或退格键清除绑定，Tab / 失焦取消录入；重置只恢复当前项，初始值为空的项重置为未绑定。旧 W/S、J/K 导航键迁移为自定义值，不自动开启。仅聚焦不持续拦截按键。
- 图片大图的左右切换也遵循快捷键总开关；关闭时不拦截应用命令。按钮、文字输入以及 Escape/Tab 等对话框基础操作仍保留。
- 列宽改为勾选小列、名称按档位定宽、路径弹性，修复勾选和名称各占半行的问题。单元格横向间距收紧；忽略旧版异常勾选列宽，保留其余列手动宽度，文字悬停查看全文。
- 极简列表只精简模型信息单元格中的封面、作者、本地文件名。类型、基础模型、版本、更新、大小、下载时间、路径等信息列仍保留，沿用用户的列显隐与宽度设置；窄窗可横向滚动。
- 左下角状态保持不变，同时在画面底部中心显示主题适配圆胶囊，约 2.6 秒后淡出，不挡鼠标，不遮住设置页底部按钮。重复轮询不续提示寿命，新提示不会被旧淡出计时器误隐藏。

验证：模拟 API 界面回归、后端回归及隔离 WebView2 原生窗口检查，不使用用户 Key 发起联网模型请求。

关于 STranslate 的 Shift+Alt+S：已验证 CFT 总开关关闭时自身页面监听不阻止该组合键；未操作或改写 STranslate 配置，尚未确认用户实际全局热键恢复。STranslate 官方代码包含“全屏时忽略快捷键”判断，无边框最大化可能触发此条件，可用还原窗口与其对应设置进一步区分原因，不把推测当成已修复。

发行附件：EXE、Windows 便携包、源码 ZIP、Chrome / Firefox 独立 ZIP、SHA256；Firefox ZIP 未签名。

## v2.6.11：三档列表、全功能快捷键与设置防呆（2026-10-08）

- 模型列表提供三档独立大小：完整（当前最大样式）、紧凑（同时去封面/作者，保留本地名）、极简（仅 C站名称与勾选格）。悬停“列表”按钮调节，也可在外观设置中选择；档位保存，缩放/字体/瀑布流大小互不影响。
- 详情“识别模型信息”单击即开始，只处理当前文件，不启动队列中其它待反查模型，不跳页；左下角显示哈希/查询进度，成功更新列表与当前详情。
- 使用资源根据模型 ID、版本 ID、原始模型 URL、AIR 或明确的本地匹配直达页面。仅有版本 ID 使用站点自己的 `/model-versions/{id}` 重定向，不依赖软件先查 API，不再拿 ID 去搜索。打开 C站链接遵循站点设置，默认 `civitai.red`。
- 独立快捷键设置页：默认总开关关闭，方向键 / W-S / J-K 三预设；可搜索应用功能，每项都有“使用”与“点击设键”入口，支持自定义组合键、清除及冲突提示。上下切换模型、F 收藏、R 当前模型反查、空格勾选、Delete 回收站确认、Enter 大图为常用预设。
- 快捷键只作用于本软件和对应页面；文本输入、组合输入、确认弹窗与选择菜单中不触发。无全局键盘钩子；删除沿用回收站确认，不做永久删除。
- 新手教程先引导到 `civitai.red/user/account` 申请并填写 API Key，空值不能继续/跳过，先保存 Key 再进入原有页面介绍。已配置 Key 可直接继续；此步骤检查填写和保存，不假装验证远端 Key 权限。
- 下载任务增加勾选框/表头全选，单击选中，刷新保留选择；按任务 ID 操作，避免同名任务互相影响。新增全部暂停、全部移除确认，明确全部移入下载历史仅处理已结束任务，不删除模型文件。
- 设置未保存离页/关窗时提供保存并离开、放弃修改、继续编辑；保存失败保留输入并留在设置页，已即时保存的选项不重复提示。原生关闭事件也拦截未保存修改；浏览器刷新/关页提供未保存提醒。

更新说明和 README 新增三档列表的虚构示例截图。所有自动回归使用模拟 API/临时模型；未用用户 Key 做在线反查，也不上传用户配置、模型和缓存。

发行附件：软件 EXE、Windows 便携包、源码包、Chrome 与 Firefox 独立 ZIP、SHA256。Firefox ZIP 未签名。

## v2.6.10：恢复模型文件夹显隐菜单（2026-10-08）

- 修复“文件夹显隐”点击无反应：弹层移到独立页面层，不再被锁定工具栏的滚动区域裁切；直接按钮和“更多”入口均可打开。
- 菜单随窗口尺寸和全局缩放定位，窄窗可滚动；外部点击、Escape 和页面切换可关闭，迟到的读取响应不会重新打开。
- 明确“按文件夹显示/隐藏模型”：点击切换并保存，隐藏父文件夹同时隐藏子目录模型；不移动、不删除模型文件。
- “全部显示 / 全部隐藏”同时作用于根目录和分类目录；读取或保存失败提供提示，保存失败保留原状态。
- 新增 16 项前端回归与 7 项后端测试，覆盖锁定工具栏、代理入口、窄窗缩放、保存恢复和失败处理。

包含 EXE、便携 ZIP、源码、Chrome / Firefox 独立扩展 ZIP 与 SHA256。Firefox 扩展未签名；配置、Key、模型和运行缓存不进入发行包。

## v2.6.9：高清图直接复用、页面式教程与明确的启动模式（2026-10-07）

- 保存本地图片/信息不等于已经解码。增加同一会话的已解码图片缓存（最多 6 张、约 96 MB），重复查看直接复用图片元素与生成信息，不再闪缩略图、重走高清图和元数据接口。
- 已缓存的其他在线示例图也会在模型详情中串行、空闲准备高清与生成信息；切换后直接使用高清缓存，避免迟到的缩略图覆盖当前高清图或其他图片。不下载未查看的在线图。
- 新会话仍需读磁盘与解码一次；状态明确区分内存缓存、本地缓存、首次加载和仅有预览。来源图片/模型信息修订变化会失效；关闭/清理缓存会释放内存图片。
- 图片接口复用已经打开的模型来源描述，避免每次高清查看与生成信息查询都重新生成整组缩略图；来源与账号变化会重新解析，索引校验仍严格。
- 教程恢复“页面介绍、主题、下载目录、API Key、模型目录、反向解析”的六步结构。七个页面都有说明，点击可直接进入并把引导缩到右下角；保留圆形 Logo 与常驻跳过按钮。
- 左侧导航滚轮向上/向下切换前后页面，保留 Ctrl + 滚轮全局缩放；触控板小幅抖动过滤，不在首尾循环。
- 启动界面选择即保存：默认软件窗口，失败才按默认开启的兜底开关打开浏览器；选“浏览器启动”后，以后直接启动浏览器，不尝试软件窗口。临时打开浏览器按钮明确为仅本次，不改变长期选择。
- 更新后的常规启动不再附加 --window 覆盖用户偏好；显式命令行 --window / --browser 仍用于用户主动强制模式。

包含 EXE、便携 ZIP、源码、Chrome / Firefox 扩展与 SHA256；Firefox 扩展未签名。配置、Key、真实模型和运行缓存不进入发行包。

## v2.6.8：单击选中并更新详情、跟手缩放与有用的入门引导（2026-10-07）

- 列表和瀑布流保持单击模型选中/勾选，同时更新右侧为当前模型；角标/勾选格仍只做批量选择，Ctrl/Shift 原有批量逻辑保持。双击不再重复获取详情或抵消第一次选中。
- 滚轮连续缩放直接跟随实际滚动增量，不再不断追赶累计目标尺寸；放大/缩小按钮改为 80 ms 的单调减速 ease-out，从快到慢结束，去掉长缓动尾巴。
- 引导右上角增加原有圆形、无方形底的 Logo；“管理本地模型”和“下载新模型”点击立即进入不同准备流程，优先配置各自需要的目录。
- 仍保持三步，但最后一步提供三项真实操作说明：本地路线介绍扫描、单击详情、收藏/批量操作及缺少信息时的识别入口；下载路线介绍链接解析、文件/位置选择、进度和历史。
- 引导完成进入对应工作页并聚焦开始位置；跳过按钮常驻底部，不会被正文滚动藏住。不会自动扫描、下载或发出账号查询。
- README 更新单击行为、跟手缩放和两条引导路线，补充两张虚构数据操作说明示例；保留 v2.6.7 的缓存、收藏、固定菜单和帧率设置。

Windows 默认仍为软件窗口，保留浏览器兜底。包含 EXE、便携包、源码、Chrome / Firefox 扩展及 SHA256；Firefox 扩展未签名。运行配置、Key、真实模型和原图缓存不进入发行包。

## v2.6.7：连续缩放、本地原图缓存与收藏工作台（2026-10-07）

- 大图滚轮根据实际滚动增量连续缩放，使用时间插值平滑过渡，缩放范围 5%–3200%（相对适合窗口）；保留鼠标附近缩放中心及按住图片拖动。
- 默认缓存已查看的原图、预览和来源生成数据，重新打开优先本地读取；不预下载未查看图片，不伪造缺失参数。独立开关、64–8192 MB 容量和清理入口，默认 1024 MB；软件数据迁移包含缓存。
- 拖尾/点击与背景动画帧率独立设置：15–360，0 跟随屏幕刷新。性能档只控制粒子与像素预算，实际帧率仍取决于硬件、屏幕及 WebView。
- 特效改为覆盖存活粒子的局部画布，缓存主题色；大图保留半透明遮罩但移除整屏背景模糊，打开时暂停背后的氛围动画，降低软件渲染负担。
- 图片使用资源支持打开 C站：模型 ID 直达、版本 ID 查询模型 ID、本地文件名精确匹配；无法确认 ID 时明确打开名称搜索，不猜测模型链接。
- 模型右键与详情右上角提供收藏置顶星标，收藏始终排在普通模型前；改名与移动跟随文件路径更新。
- 模型管理标题右侧可固定顶部菜单，瀑布流与列表仅滚动下方模型区；保存状态。
- 新手引导压缩为三步，主题化视觉欢迎、目录和可选 Key；跳过后不因未填 Key 每次启动重开。

Windows 默认仍为软件窗口、保留浏览器兜底。发行包含 EXE、便携 ZIP、源码、Chrome / Firefox 扩展与 SHA256；Firefox 扩展未签名。运行配置、Key、真实模型与原图缓存不进入发行包。

## v2.6.6：详情 JSON 兼容、原图生成数据刷新与文档示例（2026-10-07）

- 修复元数据含 NaN/Infinity 导致网页 JSON.parse 失败、详情显示获取失败的问题，异常数值按未知/null 展示，不改用户原始文件；兼容异常 images/meta 字段及历史信息回退。
- 原图转预览之前读取 PNG parameters、ComfyUI 和 EXIF/Comment 元数据，并在原图加载后刷新右侧面板。
- 按缓存中已知图片 ID 调用官方图片接口 withMeta=true，短时缓存且严格校验返回 ID；失败不清空已经读取的原图参数。缓存没有图片 ID/来源未保存参数时说明原因，不伪造。
- 只读提取标准 ComfyUI 实际连接的文本编码、采样参数及模型加载器记录；不执行工作流，不把无关节点当成使用资源。
- 大图留白改为半透明遮罩，露出模型管理页面，图片/工具栏/参数区仍保持可读。
- README 全文更新到当前工作台、十四套配色、独立字号、下载历史、扩展与真实 Spec 构建流程，附五张当前前端的虚构演示截图；不含用户模型/路径/Key。
- 增加按日期记录的公开 Fork 检查范围和结论，不自动运行或合并外来代码。

包含 Windows EXE/便携 ZIP、源码包、Chrome 和 Firefox 扩展及 SHA256。Firefox 扩展仍未签名。

## v2.6.5：图片拖动、竖向图片尺寸菜单与最大化残留框修复（2026-10-07）

- 图片大图改为固定滚动视口与独立画布，超大图片两方向均可滚动，滚动条不跟着图片底部移动。按住图片拖动显示位置，支持指针捕获、取消与手势状态，拖完不误触空白关闭。
- 缩放保留查看中心，适合窗口恢复完整图片；滚轮仍缩放图片，Ctrl + 滚轮仍属于全局界面缩放。
- 瀑布流尺寸横向滑条收进瀑布流按钮的竖向二级菜单，悬停/点击/键盘可展开，支持滑条、滚轮、持久化以及 Escape / 点外部收起，高缩放时菜单定位到可见区域。
- 无框窗口常态不再额外添加 Windows THICKFRAME；仅在显式原生调整尺寸时临时启用，结束后撤销。避免无框 WinForms 与非客户区样式混用造成旧窗口尺寸的白色残留矩形。
- 最大化范围在 GETMINMAXINFO 按当前显示器工作区计算，不再覆盖 NCCALCSIZE 的坐标；尺寸改变时更新真实客户端并使旧绘制失效。
- 原有 Mica / Mica Alt 保留，它是不透明的桌面壁纸色调材质，不是透出背后窗口的 Acrylic 毛玻璃。

包含 Windows EXE/便携 ZIP、源码包、Chrome 和 Firefox 扩展及 SHA256。Firefox 扩展仍未签名。

## v2.6.4：无色边框、贴角窗口按钮与图片右键（2026-10-07）

- WebView 按真实 GetClientRect 铺满，不再留 4px 原生底色边；内置窗口模式关闭 Windows 默认色边框，保留原生圆角与缩放。
- 窗口三个按钮贴齐右上角顶部；增加横向透明拖动区域，页面标题、侧栏名称、图片工具栏空白也可拖动，输入控件不参与拖窗。双击拖动区可最大化/还原。
- 不靠可见边框调整大小：八个透明边缘操作通过固定方向 API 交给系统缩放，最大化时隐藏。
- 图片两侧黑色空白可退出大图；点击图片/翻页/缩放/生成数据区不误关。右键提供复制图片、保存、原图页和提示词/全部生成数据复制，Escape 优先关闭右键菜单。
- 复制图片使用真正的 Windows CF_DIB，并保留网页 PNG ClipboardItem 兜底；不把 JPEG blob 错标为 PNG。复制当前加载预览，保存来源图片仍使用原来的保存对话框。
- 删除举报入口；修正更多图片操作图标水平和垂直居中。
- 模型列表/瀑布流共用右键菜单：默认四个常用动作，复制、改名与整理、元数据与更新三个折叠分组；原有十三项保留，新增查看模型信息。分组支持键盘操作和高缩放边缘限制，回收站操作仍确认。

包含 Windows EXE/便携 ZIP、源码包、Chrome 和 Firefox 扩展及 SHA256。Firefox 扩展仍未签名。

## v2.6.3：菜单拖窗修复与无底色窗口按钮（2026-10-07）

- 关闭 pywebview 无框窗口默认的整窗 easy_drag；只允许页面标题/侧栏名称直接拖动，避免设置的下拉菜单、字体菜单和其他输入控件被拖窗监听抢走。
- 移除覆盖 WebView 的 WinForms 角落面板；右上角三个窗口按钮改为网页主题渲染，默认透明无底色，颜色、圆角、悬停和焦点跟随现有 UI，不添加顶栏或重复 Logo。
- 最小化、最大化/还原、关闭通过受限 API 排队到原生 UI 线程；关闭仍遵循保存/最小化设置，边缘仍支持缩放。
- 降低 Mica 模式下面板和列表行的底色遮盖，隐藏不透明氛围画布；材质来自原生 DWM，而不是网页渐变假冒。
- 外观状态增加系统透明开关、高对比度和激活状态诊断。Mica 是桌面壁纸色调，不是透视背后窗口的实时毛玻璃；失焦、系统关闭透明等情况下 Windows 会回退纯色，不强改系统设置。

包含 Windows EXE/便携 ZIP、源码包、Chrome 和 Firefox 扩展及 SHA256。Firefox 扩展仍未签名。

## v2.6.2：单一窗口框架与内置 Mica 适配（2026-10-07）

- 在 pywebview 建窗阶段选择真正的无框/系统框模式，避免仍按 Sizable 处理的窗口出现系统框与自绘栏重叠、裁切和按钮重复。窗口框架切换明确提示重启生效。
- 内置 Mica / Mica Alt 渲染整个内容背景；外部工具控制需另装并配置 Mica For Everyone，不等于内置材质，启动时采用系统窗口框。
- 按用户要求完全移除顶栏，只在软件右上角保留最小化、最大化/还原、关闭按钮；侧栏只保留一个圆形 logo。侧栏品牌区和页面标题区可拖动窗口。
- 保留字体资源热修复、异常回退、图片大图及生成数据、单模型 C站名称改名、历史瀑布流/列表定位。
- 修复设置页隐藏时字体菜单定位关闭后继续访问空对象的边界情况。

## v2.6.1：原生顶栏启动绘制热修复（2026-10-07）

- 修复重复刷新时用 Python 代理身份判断托管字体对象的问题，避免释放 WinForms 控件仍在使用的字体；同一字体设置复用现有资源。
- 原生 UI 线程异常记录本机日志，并移除故障窗口栏、恢复系统标题栏；后台下载保留，避免启动异常弹窗和顶部红叉反复出现。
- 回退窗口框架时保留当前最大化/最小化状态。
- 保留 v2.6.0 的全窗口 Mica、图片生成数据查看、单模型 C站名称改名、下载历史瀑布流定位与浏览器扩展配套。
- v2.6.0 因启动异常报告未公开 Release，本版通过回归和原生反复绘制检查后再发布。

## v2.6.0：原生窗口壳、全窗口 Mica 与图片生成数据（2026-10-07）

- 原生自绘窗口栏替代仅改颜色的系统标题栏，支持拖动、双击最大化、边缘缩放及原生窗口按钮，可在外观设置关闭。
- Mica / Mica Alt 扩展到窗口内容背景；WebView2 在 shown 后透明化，不启用会影响启动时序的提前 Show/Hide 分支。仅支持系统确认成功后启用半透明页面，失败回退不透明底色。
- 模型图片点击放大；保存来源图片、分享链接、到 C站原图页举报入口、复制图片、导出生成数据；完整显示来源提供的正负提示词、资源、参数、本地 PNG / ComfyUI 元数据。缺失数据明确提示，不猜测、不执行节点。
- 详情新增单模型“文件名 → C站名称”预览与改名，不走空筛选时的全库批量逻辑，关联更新历史位置。
- 下载历史信息和双击操作同时定位、滚动并高亮瀑布流/列表中的模型；前端筛选阻挡时自动解除，文件已删除或未扫描时给出原因。
- Release 发布流程改为完整附件校验后才公开，包含 Windows EXE/便携包、Chrome 与 Firefox 扩展、源码包及 SHA256。

## v2.5.0：字体名称预览与独立字号（2026-10-07）

- 字体菜单改为可搜索、可键盘操作的自绘列表；每个字体名字以该字体显示，可见行虚拟化避免一次渲染数百种字体。
- 瀑布流图片改用 Alt + 滚轮；Ctrl + 滚轮在任何页面始终调整全局缩放。
- 全局字号提供 90/100/110/120/130% 五档，同步缩放图标，不修改界面缩放或模型图片宽度。
- 原生标题栏可跟随软件主题、使用 Windows 系统外观、启用 Mica / Mica Alt，或交给 Mica For Everyone。保留系统拖动、缩放、Snap 和窗口按钮，不采用易丢失边缘缩放的无框实现。
- Mica 材质作用于原生标题栏，网页内容区保持不透明；不支持的系统显示提示并保留标准窗口。外部模式不持续覆盖外部工具的 DWM 设置。

## v2.4.0：收藏分类、本地字体与数据位置（2026-10-07）

- 设置页底部四个操作固定置底居中，短分类、长分类与界面缩放均保持可见。
- 新增“绯夜（暗 · 浓郁玫红）”，深紫黑底与鲜明玫红，区别于石墨和夜樱。
- 下载保存位置改为目录图标胶囊按钮；终态操作完整占用状态列，窄窗口允许横向翻阅；无错误时隐藏空错误列。
- 瀑布流图片/卡片宽度支持 140–420 px 滑杆、Ctrl + 滚轮与重启记忆，普通滚轮仍浏览模型。
- 外观可枚举/搜索本机已安装字体、预览中英文并即时保存；不下载网络字体。
- 默认仍使用软件原生窗口；自动浏览器兜底默认开启，可手动关闭。另增主动“用浏览器打开软件页面”入口，不改变默认启动方式。
- 下载历史模型双击直接在模型管理右栏打开信息；原有目录/C站/保存到等按钮继续保留。
- 软件数据目录可选择个人目录：复制校验配置、队列、历史、缓存等应用数据；不移动模型主文件。保留源副本，目标已有数据需确认并先备份；迁移失败回滚。定位记录可在 EXE 旁记录丢失时从个人目录恢复。
- 分类选择器默认只显示名字，有独立详细路径开关；尾部星标收藏、顶部横向角色名字胶囊，原目录不移除。
- 分类展开/收起、收藏及路径显示偏好跨窗口/重启保存，搜索可以找到折叠目录中的目标。


## v2.3.2：原生窗口优先、常驻详情与独立历史（2026-10-07）

- 原生窗口明确使用 EdgeChromium；窗口图标和 Mica 延后到 shown 事件，避免初始化阶段跨线程访问 WinForms。
- 自动浏览器兜底默认关闭，浏览器仍可通过“界面模式”主动选择；窗口等待最少 30 秒，初始化期间宽限。看门狗校验 PID 与程序路径，响应中的下载后台不因兜底重启。
- Windows 构建补齐托盘依赖。原生/浏览器模式共用同一下载后台。
- 模型页右侧信息栏常驻；关闭详情只恢复占位，不重排瀑布流。统一菜单与工具按钮图标。
- 修正所有主题的主按钮强调色及文字对比度，斑马纹默认开启且与设置状态一致。
- 结束任务可逐条或批量移入历史，模型文件不删除；历史独立保存缩略图和元数据缓存，可打开 C 站、在模型管理查看信息、保存到其他分类目录。
- 文件移动/改名/整理时同步历史实际路径；旧记录按唯一同名文件或模型 ID / 版本 ID / 文件大小身份修复路径，不猜测多个候选；优先补存旧队列已有的完整元数据。
- 分类文件夹支持折叠，搜索可直接找到折叠目录中的目标。
- 在线详情图默认缓存缩略版本而非原图，可在设置关闭；独立下载历史图文缓存不随队列收起或模型文件删除而丢失。
- 可选软件内点击波纹和几何拖尾，默认关闭；轻量档 30 FPS、最多 40 粒子，静止或切后台停止绘制。


## v2.3.1：圆形透明 Logo（2026-10-07）

- 左上角沿用原始圆形透明 PNG；移除主题附加的方形底色、边框与阴影，使用圆形容器与完整图像缩放。
- 所有预设、Metro 和自定义强调色都保持 Logo 背景透明，不受控件圆角设置影响。

---

## v2.3.0：左右工作台、设置重构与下载历史（2026-10-07）

- 顶部导航改为可收起、可记忆的左侧导航；模型详情改为右侧抽屉。窗口和界面缩放较小时自动采用紧凑布局。
- 补齐统一线性 SVG 图标，并修复经典配色下原有图标被隐藏的问题；常用动作不再依赖 emoji。
- 设置拆为目录与账号、下载行为、外观与布局、网络与代理、翻译服务、分类规则、高级与启动、维护与帮助八个分类；支持跨分类搜索和未保存提示，说明直接展示。
- 分类规则旁新增四步使用介绍、三种模式说明、匹配顺序和示例；插入示例不覆盖已有内容。支持中文逗号，格式错误明确提示，不再静默丢弃。
- 下载管理分为任务列表与独立历史：入队、暂停、完成、失败、取消自动保存，进度最多每五秒落盘；收起或移除任务不删除历史和模型主文件。
- Web 启动恢复已存任务；未完成任务暂停，需手动开始，避免重启后擅自下载。旧任务稳定迁移，缺失的历史时间显示“未记录”，不伪造时间。
- JSON 使用同目录临时文件、原子替换和有效副本备份，损坏时尝试读取备份；保存失败会明确报告。下载历史及运行配置的备份不纳入 Git。
- 无法恢复旧版从未写入磁盘的记录。隔离测试不连接正在运行的应用、不访问真实下载目标。

---

## v2.2.8：分类窗口与可组合外观（2026-10-07）

- 分类选择窗口默认占视口 72% × 78%，支持拖动右下角调整、尺寸记忆与重置；窗口变化和 60%～200% 界面缩放下自动约束在可见区域。
- 新增分类名称/路径搜索、目录计数、底部常驻完整目标路径及键盘选择；取消、Esc、点击遮罩均正常结束选择，不再遗留等待中的 Promise。
- 设置 → 界面新增“名称下显示完整路径”，即时保存；作用于下载列表、分类选择、反向解析及更新列表的路径副标题，独立路径列和复制/打开位置功能不受影响。
- 保留所有原有主题，新增石墨灰蓝与暗色夜樱；支持任意强调色、紧凑/标准/宽松密度、直角/轻圆角/柔和圆角及恢复默认。强调色按钮自动选择黑/白字。
- 氛围背景开关即时生效，动态背景随自选强调色更新；外观即时保存仅提交本次改动，不连带提交其他未保存设置。
- 新增隔离前端回归与配置兼容测试；测试仅使用虚构目录和任务，不会触发真实下载或模型移动。

---

> 免费 · 全功能 · 无付费墙

---

## 🔥 v2.2.7：Firefox 扩展「来源被拒绝」（403）修复

### 修复
- **Firefox 装扩展后一键下载报「下载失败 / 来源被拒绝」**：桥接层的 CORS 来源白名单只认 `chrome-extension://`（Chrome/Edge），不认 Firefox 的 `moz-extension://<uuid>` → 请求被 403 挡掉。
  - 现在 **Chrome 与 Firefox 的扩展来源都放行**（`^(chrome|moz)-extension://`）。
- 新增 `tests/test_bridge_origin.py` 来源白名单回归测试（10 项：Chrome / Firefox / 本机 / 各类伪造来源必须被拒）。

### 说明
- 扩展在 Firefox 需 **121+ 版本**（MV3 支持）。安装方式见扩展目录的 `README.md`。

---

> 免费 · 全功能 · 无付费墙

---

## 🛠️ v2.2.6：下载完成后完整元数据缺失（重要修复）

### 修复
- **用软件下载的模型不再缺 C 站信息**：下载完成回调里原本**只写 WebUI 用的扁平 `.json`**（默认元数据格式为 `sd`），没有写完整结构的 `.civitai.info` → 详情页所以拿不到图片/作者/类型，会报 `no images in info`，必须再反查一次才正常。
  - 现在 **`.civitai.info` 始终生成**（详情页 / 图片画廊 / 名字·类型·底模·触发词都依赖它），`.json` 仍按设置里选的格式生成。
- 设置页「metadata 格式」的说明同步澄清。

### 对已有模型的处理
- 之前下载、只有 `.json` 的模型：选中 → 「批量从 C 站同步」（或「识别模型信息」/反向解析）即可补齐完整元数据。

---

> 免费 · 全功能 · 无付费墙

---

## 🌐 v2.2.5：中文翻译排版对齐简介

### 修复
- **中文翻译不再显示裸 HTML 标签**：旧数据里的译文带 &lt;p&gt; 标签且被当纯文本转义显示。现在带标签的译文按**富文本渲染**（段落结构与英文简介一致），纯文本译文保留换行；两处都不再出现裸标签。
- 中文翻译块补齐样式：浅色卡片（背景 / 边框 / 圆角）+ 左上「中文翻译」胶囊标签，与简介区视觉对齐。

### 优化
- 「翻译成中文」的翻译输入改为**先转纯文本（保留段落换行）再交给翻译接口** —— 之后新翻译的简介不会再混入 HTML 标签。

---

> 免费 · 全功能 · 无付费墙

---

## 🔍 v2.2.4：简介翻译显示修复 + 缩略图清晰度

### 修复
- **「翻译成中文」后纯文本简介不显示中文**：显示条件误加了"仅富文本简介"的限制 → 纯文本简介的模型翻译其实早就写好了但界面不展示。现在纯文本与富文本一致：英文原文保留 + 下方显示「中文翻译」块。

### 优化
- **瀑布流缩略图按显示器缩放动态取图**：此前统一 320px，在 125%/150% 显示缩放下被放大发糊 → 现在按 devicePixelRatio 自适应（最高 960px），大图 JPEG 质量也提到 88。高分屏不再糊。
- 「设为模型缩略图」本身存的是原图，不存在降质；此前的"糊"是瀑布流显示侧的统一压缩所致，本次一并解决。

---

> 免费 · 全功能 · 无付费墙

---

## 📁 v2.2.3：移动文件 + 缩略图在线获取

### 新功能
- **模型管理右键 → 「移动文件…」**（瀑布流卡片 / 列表行都有）：弹出对话框选择目标文件夹（已列出现有文件夹树 + 「浏览…」按钮），模型文件连同全部附属文件（info / json / 预览图 / 示例图 / images 整目录）一起移动；仅允许目标位于模型管理目录内，同名冲突会拒绝并提示。

### 优化
- **「设为模型缩略图」不再挑图**：详情页里"只在 C 站有、本地还没下载"的图现在会**自动下载到本地**后设为缩略图（顺带留存到 images 目录），不再提示"先等下载"。

---

> 免费 · 全功能 · 无付费墙

---

## 🧩 v2.2.2：缩略图自定义 + 作者筛选 + 流畅度修复

### 新功能
- **详情页图片右键 → 「设为模型缩略图」**：把 C 站示例图右键设为该模型在列表/瀑布流显示的封面（覆盖当前封面文件；仅允许模型目录内的图片，安全校验）。
- **模型管理新增「作者筛选」下拉 + 「排序：作者」**：作者来自模型元数据（C 站 creator）。

### 优化
- **删除/刷新不再闪屏**：新增前端封面缓存 + 后端缩略图缓存（按文件 mtime 失效）→ 重绘时封面同步填充、秒级完成，不再等全部缓存完才能操作。
- 刷新后保留列表滚动位置。
- 卡片与列表刷新后保留用户的排序与筛选（勾选也会保留仍存在的项）。
- 卡片不再显示「已最新」文字（无更新即无标记）；有更新 = 右上角 ❗（点击去 C 站）。

### 修复
- 修复一处注释吞掉代码的 bug：刷新后缓存的更新检测结果没有应用 → 卡片上 ❗ 偶尔不显示。
- 修复删除模型后排序重置为文件名、筛选被清空的问题。

---

> 免费 · 全功能 · 无付费墙

---

## 🎨 v2.2.1：工作流分析页 + 反向解析页 双主题重构

### 工作流分析页（同结构 · 两种视觉语言）
- **公共布局**：全宽（无 max-width）、双栏 minmax(0,1fr) 等高、内部滚动、上传区固定 190px（不再挤压结果区）、1280↔1440↔1920 自适应（宽屏 50/50、中屏 45/55、窄屏堆叠）、长名/长路径/SHA 截断与等宽处理；
- **Modern 圆角风**：卡片 18px 圆角 + 轻阴影、上传区 18px 圆角虚线、彩色实心节点图标 + 「›」箭头、模型卡「未在本地找到」红描边徽章 /「本地匹配」绿徽章、状态 pill「✓ 分析完成」；
- **Metro 方正风**：直角卡片 + 细边框、上传图标=蓝底白图标方块、「节点列表/引用的模型/提示词」= 蓝色实心标题条白字、节点表=三列表格（节点/类型/文件，列对齐 1px 内）+ 行左彩色条、文件条图标蓝底白图标、方角按钮；
- **新增交互（复用既有逻辑）**：文件条「重新选择 / 重新分析」按钮；节点名搜索框（客户端过滤）；提示词卡片「复制」；状态指示（分析中/完成/失败）；
- 参考设计例图对齐；移除重复的旧样式块。

### 反向解析页（任务工作台化）
- **删除**「添加文件 / 添加文件夹」（入口由模型管理页统一发起；后端 RPC 保留但无 UI 调用）；
- 标题行 22px + 辅助说明 + 右侧**真实任务进度**（读取 rp_state：正在反查 11 / 290 / 已暂停 / 本轮完成，呼吸点动画）；
- 任务控制分两组：文件队列（移除选中/清空全部）｜任务控制（开始反查/暂停/停止，停止=危险色）；
- 紧凑搜索工具栏（放大镜 + 输入 + 清除筛选）；
- 结果表格：colgroup 列宽 38/19/11/22/10%、文件列=文件名(主)+路径(次)、SHA256 等宽截断+hover 完整、状态徽章（✓成功/◌反查中/×失败/等待）、版本小徽章；空状态「暂无待反查任务 / 没有符合筛选的项目」；
- 选中行=浅背景+左侧强调条（Modern 浅灰 / Metro 浅蓝）；两主题半径体系（Modern 18/14/10/8px ↔ Metro 0/4px）。

---

> 免费 · 全功能 · 无付费墙

---

## 🎉 v2.2.0 汇总版（"可用性大修"批次）

本版本把 v2.1.63 ~ v2.1.74 的一连串改动合并为一个大版本。按重要程度从大到小：

### 一、主题体系统一（结构级）
- 分组分类工具栏 / 筛选行 / 表格布局改为**对所有主题生效**（此前只有 Metro 主题有分类，经典主题是旧平铺）；
- 经典主题完整适配：白线白框、主按钮"深底深字"、裸表格、详情页错乱、分裂按钮裂成两个、分段控件双层框 —— 全部修复；
- 按钮 Emoji **跟随主题自动切换**（经典 = 带 Emoji，Metro = 纯线性图标）；
- 修复主题色污染：Metro 主题色不再写入全局 `--primary`，切回经典主题主按钮颜色正常。

### 二、列表排版重排（按"更新页行"的层级标准）
- 模型信息三段式：**名称 / 本地文件名 / 作者**（层级弱化，不再是两个平级名字）；
- 路径列只保留所在文件夹（如 `\Lora\细节\`），完整路径进悬停提示；
- 行高不变（信息密度优先）、数字等宽对齐；
- 列表表格样式全局化（列宽、状态徽章、省略号此前锁在 Metro → 经典主题不再是野生表格）。

### 三、表头列宽拖拽重做
- 旧实现宽度写在 `<th>` 上，`table-layout: fixed` 下**只有弹性列生效** → 表现是"拖右边不动、左边乱动"；
- 新实现：写 `<col>` + `<th>` 双份、分隔线归属正确（拖某列右缘 = 调该列；左邻是弹性列时归到右侧下一个可见列）、按列名持久化、**双击分隔线重置该列**、宽度的增减由弹性列吸收 → 表格永远铺满。

### 四、新功能
- **批量从 C 站同步**：「信息处理 ▾ → 批量从 C 站同步」，勾选 → 自动跑，带实时进度与完成汇总；
- **白名单入口全行显示**：更新页行右键 / `···`、模型管理瀑布流卡片右键、列表行右键均有「不再提醒更新（加入白名单）」；
- 更新页操作列「C 站」文字链 → **模型缩略图**（点击打开 C 站页）。

### 五、真 Bug 修复
- 浏览器模式 `ERR_EMPTY_RESPONSE`：桥接层一处缩进事故（500 分支写在 try/except 外，导致读取成功也抛 NameError），自 v2.1.21 起潜伏；
- Metro 主题下按钮仍带 Emoji：启动顺序问题（主题确定前已走完经典分支），设置主题后立即重刷一次界面外观；
- 更新页右键缺白名单：功能写好但被"仅有更新时才显示"的条件藏住。

### 六、清理与小修
- 删除多余按钮：「去更新」（顶部标签页已可达）、「全部文件夹」下拉（与文件夹显隐重复）；
- 斑马纹在 Metro 下自动关闭并隐藏选项（切回经典自动恢复）；
- 「缩略图」开关真正生效（此前是伪列）；右键"显示列"面板支持点外面 / Esc 关闭；
- 「浅色」主题独立配色（与「现代」区分）；暗色模式滚动条跟随（`color-scheme`）。

---



## 🔧 改名 Split Button 合并 + 文件夹筛选 + 更新页列宽/Sticky（v2.1.49）

- **改名按钮合并为一体控件**：外层唯一边框 + 内部细分隔线，整体 hover/整体打开态；
  下拉箭头改为 SVG（打开时 CSS 旋转 180°，不再改文字节点）。
- **文件夹筛选（新）**：「全部文件夹 ▼」下拉，按模型所在文件夹过滤（数据复用现成 `get_folders`，只拉平做下拉）；
  原「文件夹显示」正名为**「文件夹显隐」**（功能不变，避免与筛选混淆）。
- **排序控件更明确**：下拉选项统一「排序：xxx」；方向按钮改为 SVG 图标 + 「升序/降序」文字（不再是孤立的 ↑）。
- **更新页**：列宽改比例（模型信息 32% / 当前版本 10% / 可用版本 23% / 发布时间 11% / 状态 10% / 操作 14%），
  宽屏自然扩展；**表头 Sticky**（滚动时列名常驻）；长文本一律省略号。
- **状态徽章带图标**：有更新/仅换底模/无法判定/未检查/已是最新 全部换成统一 SVG 图标 + 文字。
- 详情面板「自定义封面」按需求改名 **「设置封面」**。

测试：Split Button 结构 / 文件夹筛选 / 箭头 SVG+CSS 旋转 / 状态图标 / 列宽与 Sticky 共 47 项，全过。

---

## 🚑 紧急修复：v2.1.47 详情/文件夹面板被补丁误伤（v2.1.48）

**问题**：v2.1.47 我重做"模型详情"面板时，替换锚点写得太宽（`panel.innerHTML =` 在文件里先出现在
"文件夹面板"函数里），结果把两块代码整段切坏：

- `showModelDetail()` 函数丢失 → **双击模型卡片没有任何反应**（控制台报未定义函数）；
- `fmRender()`（文件夹面板）被塞进了详情面板的 HTML → **点"文件夹显示"也没反应**。

**修复**：从 v2.1.46 的干净版本精确恢复这两段代码（恢复原文件夹面板 + 复原详情函数的取数逻辑），
**同时保留 v2.1.47 的新详情 UI 与全部图标**；重建后逐项验证 9 个关键函数齐全、调用点 8 处完好。

**教训**：替换锚点必须带函数名等唯一上下文，替换后必须验证"函数存在 + 能跑"，
不能只看语法检查通过（`node --check` 对"整段错位"是查不出来的）。

---

## 🎨 三页统一 Metro + SVG 图标系统 + 详情页 Inspector + 更新页修复（v2.1.47）

### ① Dropdown 彻底加固（实体不透明 + portal）
- 菜单打开时**移动到 body（portal）+ fixed 定位**：任何祖先的 overflow / transform / stacking context 都裁不到它；
- 菜单**背景强制 #fff 实体不透明**（opacity/backdrop 一律 none），叠在内容之上，不再透出下层文字；
- 新增全局层级令牌 `--z-content/toolbar/dropdown/popover/modal/toast`，不再各处随手写 z-index；
- 点击菜单内部不再误关；窗口 resize 时已打开菜单自动重新定位。

### ② 全站 SVG 图标系统（去 Emoji）
- 新增内联 SVG sprite（25 个线性单色图标：search/refresh/scan/check/layers/download/upload/pencil/folder/shield/info/settings/more/external/image/file/tag/trash/x/list/grid/globe/copy/sort/ruler），
  统一 1.7 描边、currentColor、随主题着色；
- **模型管理 / 模型详情 / 更新** 三页的按钮、菜单、区块标题全部换图标；顶部导航同时去 Emoji；
- 代理按钮同步标签时**保留图标**，并自动剥掉动态文案里的 Emoji（如「⏹ 停止检查」）。

### ③ 模型详情 = 桌面工具 Inspector（重做）
- 结构：顶部标题栏（名称 + 作者 + × 关闭）｜左：大图（限高 44vh）+ 方形缩略图（选中蓝框）｜右：结构化信息；
- 右侧改为一屏 Inspector：标题 + **轻量 Meta 行**（类型/底模/版本/文件，不再一排彩色胶囊）+
  **触发词区**（点击复制，带复制图标，去掉长说明）+ 简介 + **分组操作**（主要操作 / 文件 / 信息处理 / 图片）；
- 11 个功能按钮 id 全部保留，业务逻辑零改动。

### ④ 更新页表格修复
- 日期列 nowrap + 固定宽（不再断行）；操作列 nowrap + 固定宽，按钮超长省略号 + tooltip；
- 可用版本列最小宽度（不再挤压）；行高统一 56px；当前版本加粗、可用版本保持下拉；
- 顶部筛选栏：搜索框加宽、按钮统一 34px、检查更新仍是主按钮。

测试：Dropdown portal / 不透明 / 内部点击 / z 令牌 / 图标交叉引用 / 详情结构与 id / 更新页列规则 共 45 项，全过。

---

## 🐞 修复「下拉菜单点不开」+ Metro 二期精修（v2.1.46）

### 严重 Bug：改名/整理/检查/信息处理 的菜单无法展开
根因（两个叠加）：JS 把 `.open` 类加在**外层容器**上，而 CSS 的显示规则写的是 `.mm-menu.open`
（要求类加在菜单自身）——两边对不上，菜单永远不显示；另外 `.card { overflow:hidden }` 还会**裁切**菜单。
修复：CSS 改为 `.btn-group.open .mm-menu { display:block }` 与 JS 对齐；工具栏解除裁切（overflow:visible）
并提升层级（工具栏 z-index 40 / 菜单 120，内容层 1）。完整交互链路（按钮→容器→菜单→菜单项）已用桩 DOM 实测。

### 精修
- **按钮三级权重**：`扫描模型` 唯一蓝色主按钮；`刷新/检查更新/更新选中/去更新` 白底细边框（常用级）；
  `改名/整理/检查/信息处理/更多` 低权重点击才显色；统一高度 36px、统一字号与内边距。
- **菜单打开态反馈**：按钮持续浅蓝高亮 + 箭头翻转（▾ → ▴），关闭即复原。
- **留白压缩**：标题/工具栏/筛选栏内边距各减 4~6px，瀑布流更早进入视野。
- **空封面优雅处理**：新增占位状态机 —— 载入中 / 暂无封面 / 封面加载失败（统一 `◇` 占位图，高度稳定 190px），
  图片加载成功才显示，不再出现白块或"像程序坏了"的观感。
- **瀑布流响应式列宽**：column-width 280px → 1366≈4 列 / 1920≈6 列 / 2560≈8 列（超宽屏加列而不是放大卡片）。
- **卡片信息两行**：`底模 · 类型` + `版本 · 大小`，与你的示意图一致。
- **视图切换改成分段控件** `[☰ 列表][▦ 瀑布流]`，激活态蓝底白字，默认仍是瀑布流。
- **关于按钮**：固定右下角留 18px 边距，Metro 化（白底细边框，去阴影去放大），内容区底部预留空间不压卡片。

测试：Dropdown 链路 9 项 + 精修项 12 项 + 主题防回归 26 项，全过。

---

## 🟦 Metro 主题 v2：从「传统 Win10 控件」改为「现代扁平 Metro」（v2.1.45）

v2.1.44 的 Metro 用的是"正版 Win10 控件"配色（灰底 + 深描边实心按钮），观感偏"传统 Windows 管理软件"。
这一版按"现代 Metro 应用"重做组件层（旧主题/其它 10 套主题完全不受影响）：

- **按钮**：去掉灰底与深描边 → **纯色块 + 简洁文字 + 轻微 hover**
  （次要操作 = 透明底，悬停出现**非常浅的蓝**；`扫描模型` 是唯一高饱和 Windows 蓝主按钮）
- **Checkbox**：不再用浏览器默认 → **自绘方框**（白底浅灰描边，选中 = 蓝底白勾，完全直角）
- **Select**：去掉浏览器默认外观 → 自绘下拉箭头 + 浅描边 + 聚焦时底部 2px 蓝色条
- **输入框**：浅描边 + 聚焦蓝色底边（不再深灰粗框）
- **瀑布流卡片**：大图为主体，底栏**只留 3 行文字**（模型名 / 底模·类型·版本 / 大小），
  状态只在图上留一个徽章（有更新 = ❗ 可点去 C 站；已最新 = 绿色小标）；文件名放到悬停提示里
- **卡片 hover**：只换 1px 边框为蓝（无阴影、无放大、无渐变）
- **下拉菜单**：白底 + 极浅描边 + 直角 + 浅蓝 hover + 选中项蓝色小标记
- **列表视图**：去掉重描边，行分隔线极浅（#f4f4f4），hover 浅蓝、选中浅蓝 + 左侧 2px 蓝条
- **筛选栏/标题**：扁平化（计数变成素文字，不再药丸）

测试：作用域零泄漏 / 自绘控件 / 扁平化断言 / 卡片克制 / 默认瀑布流 共 26 项，全过。

---

## 🟦 全新独立主题：Metro（Win10 磁贴风）+ 模型管理顶部重构（v2.1.44）

### 新主题 Metro（独立于现有 10 套主题，随时可切回）
- 直角化：按钮/输入框/表格/卡片/弹窗全部 0~2px 圆角（原来 8~14px 大圆角 + 胶囊按钮）
- Win10 蓝 #0078D4 主色 + 白底 + 浅灰工具栏 + 深灰文字；Segoe UI 字体
- 去掉大阴影/渐变：扁平、明快、工具软件感（不是网页 Dashboard 感）
- 独立 CSS（`web/metro.css`），全部规则限定在 `[data-theme="metro"]` 作用域，**不污染其它主题**
- WebGL 背景在 Metro 下静音（保持纯色背景，省 GPU）

### 模型管理页顶部重构（22 个按钮 → 分组）
- 第一层：`[扫描模型] [刷新] [检查更新]`
- 第二层：`[改名 ▾] [整理 ▾] [检查 ▾] [信息处理 ▾] [⋯ 更多]`，右侧 `[更新选中] [去更新]`
- 新增筛选行：搜索 + 底模 + 状态 + 排序 + 升降序
- 改名＝"主按钮 + 小角 ▾"（点主按钮走默认动作，点小角选方式：自定义 / 改C站名 / 翻中文 / 改名设置）
- 视图切换保持原来的单按钮翻转（默认仍是瀑布流）
- 新增底模/状态/排序筛选与瀑布流卡片信息（C站名 · 类型 · 底模 · 版本 · 大小 · 有更新/已最新徽章）

### 实现方式（零业务逻辑改动）
- Metro 工具区的按钮全部是**代理**：点击转交给隐藏的老按钮 `click()`，
  标签/禁用/显隐用 MutationObserver 跟随（如「⏹ 停止检查（N/M）」）。
- 老按钮区在 Metro 下隐藏、在其它主题下**原样保留**（两个主题互不干扰）。

测试：34 个 id 全保留 / 代理交叉引用 / 菜单与改名项 / CSS 作用域零泄漏 / 卡片徽章 共 16 项，全过。

---

## ✨ 更新页表头可点击排序（v2.1.43）

你说得对，之前那几列只是"显示"，点上去没反应。现在：

- **模型信息 / 当前版本 / 同底模可用版本 / 发布时间 / 状态** 五列全部可点表头排序，
  点一下按该列排、再点一下切换升/降序，表头会显示 ▲/▼ 箭头（当前排序列高亮）。
- 各列默认方向按"最有用"来：**发布时间**默认新的在前、**可用版本数**默认多的在前，
  其余（名称/当前版本/状态）默认升序。
- **当前版本**用语义化比较：v1 < v1.1 < v1.2 < v1.10 < v2（不是字符串序，v1.10 不会跑到 v1.2 前面）。
- **状态**按 有更新 → 仅换底模 → 无法判定 → 未检查 → 已最新 排序，一屏内先看最要紧的。
- 顶部原有的"排序"下拉与表头**联动**（改一个另一个跟着变），点击排序后自动回到第 1 页。
- 每列悬停有说明（例如"点击按可选版本数量排序"）。

测试：5 列排序结果 + 升降序切换 + 默认方向 + 状态含未知/仅换底模的情形 + HTML 结构 共 24 项，全过。

---

## 🐛 修：更新报错 skipped 未定义 + 关不掉的弹窗 + 新增错误日志（v2.1.42）

- **修 `cannot access local variable 'skipped'`**：更新下载统计"跳过"的计数变量忘了初始化（我上一版打补丁时静默失败了）。
  影响：凡是走到"跳过"分支的更新，都会被误报成失败（下载其实成功了）。现在跳过的正常计入"跳过 N 个"。
- **修"关不掉的弹窗"**：提示类弹窗（"这些没能加入下载队列 / 没能清理"）以前用的是**确认框且没等它返回**，
  于是点"确定"只关了遮罩、内容框永远留在屏幕上。现在改用专门的**提示框（只有一个「知道了」，点它就关，点遮罩也关）**。
- **新增错误日志系统（你问的）**：
  - 路径：`%LOCALAPPDATA%\CivitaiFreeToolWeb\error.log`（超过 2MB 自动滚成 error.log.1）
  - 覆盖：主线程未捕获异常、子线程异常、**RPC 调用异常**（带完整 traceback）、**前端 JS 错误**（window.onerror / 未处理的 Promise）
  - 入口：**设置页新增「📂 打开日志文件夹」按钮**（同目录还有 startup.log / watchdog.log）
  - 以后遇到问题：点这个按钮，把 error.log 发出来即可定位。

测试：跳过不再报错且计入跳过 / 错误日志写入与滚动 / 前端与桥接上报 / 两个弹窗可关闭 共 13 项，全过。

---

## 🐛 严重修复：勾选检查会把其他模型的更新记录清空（v2.1.41）

**现象**：点「检查更新（只查勾选）」后，其他模型的更新信息全没了，只能重新全局扫。

**原因**：检查结束写缓存时用的是**整体替换**（`self._updates = {...}`）。全量检查时没问题，
但"只查勾选"只产出一部分记录，替换就把其余模型全冲掉了。

**修复**：
- 结束写回改为**合并**（勾选检查只覆盖它查的那几条，其余原样保留）；
- 「上次全量检查时间」只在**全量**检查时更新，勾选检查不再动它（不会再误导 24 小时缓存判断）；
- 顺手：写回时**剔除文件已不存在的记录**（删掉的模型不再在更新页留幽灵行）。
- 中断保存（「⏹ 停止」）本来就是合并逻辑，保持不变。

测试：勾选 2 个不影响其他 8 条 / 勾选 1 个不影响其他 9 条 / 全量时间戳不被改动 /
已删文件的记录被剔除 / 源码层面不存在整体替换写法 共 13 项，全过。

---

## ✅ 勾选后「检查更新」= 只检查勾选的（v2.1.40）

- 更新页/模型管理页里**勾选了条目**时，点「⏫ 检查更新」**只检查勾选的这几个**（几十秒就完），
  不再每次都全量跑一遍（288 个模型视网络要 5~40 分钟）。
- 勾选检查会**忽略 24 小时缓存**（显式选择 = 立即重查）和**更新白名单**（你点名要查的，就查）。
- 没勾选时行为不变：全量检查（受 24 小时缓存保护，会提示"要重查请点强制刷新"）。
- 勾选的条目缺少 C 站信息时会明确提示（先跑一次「🔍 反向解析」即可）。

测试：只查勾选 / 跳过 24h 缓存 / 全量仍受缓存与白名单约束 / 无信息时的提示 / 前端两处传参 共 17 项，全过。

---

## ⏹ 检查更新可以中断了（v2.1.39）

- 检查更新跑起来后，**「⏫ 检查更新」按钮会变成「⏹ 停止检查（N/M）」**（更新页和模型管理页都是），
  再点一次即停：当前这一条跑完就收尾，**已经检查出来的结果会保存**，不用从头再来。
- 停止后可以随时重新点「检查更新」继续（会从第一组重新过一遍，但已有结果不会丢）。
- **查重（哈希计算）同样支持中断**（排队中的任务直接取消，不占 CPU）。
- 以后长任务不再"只能等它跑完"。

测试：中途停止 / 保存部分结果 / 标志重置后可重启 / 前端按钮切换 共 15 项，全过。

---

## ⏫ 去更新入口 + 降级支持 + 未检查状态（v2.1.38）

### 模型管理页 →「⏫ 去更新」
工具栏新增按钮：**点一下直接跳到「⏫ 更新」页，并默认只看有更新的（❗）模型** —— 不用再自己去筛。
（普通点导航栏进更新页时，保持你上次的筛选不变。）

### 新增「降级」：不只想升，还可以回到你想用的那一版
- 「同底模可用版本」下拉里本来就有**所有**版本（包括比你现在旧的），现在**选中比当前旧的版本时**：
  - 按钮自动变成 **「降级到 vX」**，并用**暖色**样式和「更新到」区分开；
  - 提示语也改成"回退到这一版（比你当前用的旧）"。
- 选回当前版本 → 按钮自动消失（没事可做）。
- **本地版本已从 C 站下架**（显示"无法判定"）的条目：以前完全没有下拉；现在会列出 C 站**现存的全部版本**，
  方便你挑一版换过去 —— 这类情况恰恰最需要降级。
- 降级下载同样走：新版下到旧版所在文件夹、入队防重复、跳过已存在、旧版按设置保留或回收。

### 新下载的模型显示为「◻ 未检查」（不再误标"已是最新"）
- 只有**真正检查过**（记录里带检查时间）且没新版的条目才显示「✅ 已是最新」；
  扫到但没检查过的显示「◻ 未检查」——状态筛选里也能单独筛「未检查」。
- 更新页现在把**扫描到的模型也纳入列表**：刚下载完的模型会立刻出现（状态"未检查"），
  点「⏫ 检查更新」即可补齐版本信息，不用等缓存刷新。

测试：前端 15 项（未检查状态 / 扫描并入 / 更新与降级文案切换 / 选回当前版本隐藏按钮 / 去更新入口）
+ 回归 89 项，全过。

---
