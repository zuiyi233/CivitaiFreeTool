# CFT LoRA Picker

CivitaiFreeTool 出品的 ComfyUI 自定义节点：给几百个 LoRA 的库一个「看得见图、搜得到、能多选」的加载器。

当前版本：0.13.1。

## 功能

- **CFT LoRA 堆栈（选择器）节点**：一个节点按顺序应用多个 LoRA（MODEL + CLIP 直通）。
  节点上每个已选 LoRA 一行 chips（名称 + 强度 + 启停 + 删除），点名称可重新打开选择器，
  **悬停名称显示浮动预览卡**（封面缩略图 + 显示名/base/作者/下载量/目录 + 触发词，桌面端同款）。
  ⏸/▶ 停用条目保留在列表但执行时跳过。
  v0.7.0 起 chips 带序号，支持拖拽排序与 Alt+↑/↓ 重排；键盘 ↑/↓ 移动焦点、Space 停用/启用、Delete 移除、Enter 打开选择器。
- **从库中选择**：弹窗选择器，支持
  - **按当前底模预筛**：打开时沿节点的 MODEL 连线上溯找底模文件名（跳过 LoraLoader 透传链），
    与库内 baseModel 名模糊匹配（`moss_image_*`→MOSS Image、`minimax_h3*`→MiniMax H3…），
    命中才预选对应 chip（副标题标明，可点 chip 取消）；猜不到就显示全库，绝不误筛；
  - **弹窗可调大小**：右下角斜纹把手拖拽宽高（最小 620×480，上限 96vw/92vh），拖完的记忆存
    localStorage（`cftpk_size`）下次打开恢复；双击把手回默认档（780×640）。网格列数与详情侧栏
    （≥1080px 展开）随宽度自适应；
  - **详情侧栏（信息 / 提示词 / 评论 三 tab）**：点卡片迷你 ℹ（或双击卡片 / 右键菜单「打开详情侧栏」）
    展开右侧 380px 侧栏（滑入动画 180ms，当前卡片蓝描边；✕ 或再点 ℹ 滑出收回）——
    **信息**：大图 + 缩略图条（本地+远程补图）、作者/下载量/大小/添加日期/所在目录/C 站链接、
    触发词（点复制）、标签、模型说明（`<主干>.json` 的 description，缺失时整块隐藏）、强度滑条与选中联动；
    **提示词**：触发词（点复制）、激活词 activation_text（有才显示）、提示词草稿（触发词 + 输入的主体，
    textarea 按条目记忆）——「📋 复制草稿」一键复制整段，「✚ 插入正向 CLIPTextEncode」把整段草稿
    追加进已有内容的正向文本节点（已存在不重复插入，toast 告知写入节点）；**评论**：打开该 tab 才按需调
    `GET /cft/detail`（按条目缓存，失败只报错不阻塞其它 tab）——解析 `<主干>_评论.txt` 归档：
    【用户名】评分转 ★、推荐徽章、年份、正文，头部抓取时间与 Comments 段结论行一并透明展示；
    归档结构解析不出时回退展示 txt 原文；无归档时提示桌面端「重新下载 / 修复评论」可更新；
  - 搜索：名称 / 显示名 / 触发词 / 标签 / 作者 / 所在目录；
  - 筛选：baseModel chips（自动统计数量）、🔞 NSFW、⭐ 收藏（需桌面端在运行）；
  - 排序：名称 / 下载量 / 大小 / 最近添加；卡片密度切换；
  - 卡片：预览图、base 徽章（NSFW 条目带 🔞 前缀）、标签 / 触发词、下载量、大小、所在目录；
    **v0.6 卡片零按钮**：操作收进三个入口——① hover 显现 15px 迷你 ℹ（贴 base 徽章左缘），
    悬停 300ms 弹出 **660×500 大预览面板**（左栏主图+缩略条切图+「1/N」计数，右栏元信息+触发词
    点复制+模型说明全文滚动区，说明按需调 `GET /cft/detail` 且模块级缓存 promise 去重、同一模型
    第二次秒开，缺失显「无模型说明」；底部「打开详情侧栏 / 📂 文件夹 / 📋 复制触发词」；面板可移入、
    Esc 关、视口右缘翻左侧下缘上收、滚轮不透传）；②右键卡片自绘菜单（详情 / 📂 打开所在文件夹 /
    🎯 复制触发词 / 📝 复制文件名，点外部关闭）；③双击卡片直接开详情侧栏（单击延时 250ms 选中，
    与双击不冲突）；📂 成败都有 toast（「已在资源管理器打开」/「桌面端未运行」）；
  - 多选 + 逐卡强度滑条；「应用到节点」或「展开为标准 LoraLoader 链」。
- **NSFW 分级过滤**：侧车里的 C 站模型级 `nsfw` 标记（bool，透传不审查）驱动一个显示开关——
  默认**关**（NSFW 条目隐藏，副标题会明示隐藏了多少个），点 🔞 NSFW chip 显示它们再选择；
  开关选择存在 localStorage，下次打开保持。baseModel chips 的计数只数当前开关下可见的条目。
- **触发词支持**：选择器卡片显示触发词（🎯）；「应用到节点 / 展开为标准链」时——
  ①每个条目的触发词随 `words` 字段写进 `loras_json`（数据自描述，AI 读工作流即得）；
  ②勾选「🎯 触发词」（默认开）会把已选 LoRA 的触发词合并去重后追加到图里**已有内容的正向 CLIPTextEncode**
  （已存在的不重复插入，toast 告知写入的节点；找不到文本节点会提示手动补）。开关选择存 localStorage。
- **展开为标准链**：把已选 LoRA 铺成 ComfyUI 自带 LoraLoader 串联节点（工作流不再依赖本插件，可分享给没装插件的人）；
  链上每个节点带 `cft_expanded` 标记（随工作流保存），**右键链上任一 LoRA 节点 →「↩ 收回为 CFT LoRA 堆栈」**
  可把连续串联段合并回一个堆栈节点并重接两端连线。
- **数据源**：模型旁的侧车文件（`.civitai.info` / `.preview.png` / `_image_NN.*`，即 CivitaiFreeTool 桌面端下载时写的全套），
  **不依赖桌面端运行**；桌面端开着时自动增强（收藏星标、更新标记、📂 打开所在文件夹、远程抓图走桌面端代理配置）。
- 本地没有预览图的 LoRA 自动从 C 站 CDN 补图（改写缩略档宽度，440px JPEG 落盘缓存）。

## 体检 · 快照 · 下载队列（v0.10）

- **一键修复并落盘**：修复前先存一份工作流快照（`<ComfyUI 用户目录>/cft-lora-picker/snapshots/`，
  保留份数由设置 `snapshots_max` 决定）；有保存路径的工作流修完会调 `Comfy.SaveWorkflow` 自动保存，
  没路径时明确提示 Ctrl+S；面板里的「↩ 撤销修复」可直接载回快照。修复本身仍然只改控件值，
  不碰模型文件。
- **提交前自动体检**：服务端包装 `execution.validate_prompt`，三档 `off / warn / strict`
  （面板右上角切换，写进 `config.json`）。`strict` 只拦 `missing / ambiguous`
  （`alias` 在节点执行时会按对照名自动对上，不拦），返回的是 ComfyUI 原生 400 错误结构，
  不是另造一层提示。
- **体检报告 + CLI**：面板「导出报告」出 Markdown；命令行
  `python scripts/cft_health_cli.py 工作流.json --url http://127.0.0.1:8188 --out 报告.md`，
  `--strict` 在有问题时退出码 1（可进 CI）。报告只写引用与版本，不含绝对路径与凭据。
- **缺失依赖下载队列**：搜索到的候选点「排队」进入本机队列（`queue.json`），后台逐条交给桌面端；
  支持停止 / 重试 / 移除 / 清理已结束，ComfyUI 重启后队列还在，下载完成后体检自动重跑。
  队列只透传 `{model_id, version_id, file_ids}`，分流、去重、版本校验仍在桌面端。
- **预设与触发词冲突**：选择器底部可把当前组合存成预设（名称 + 强度，跨工作流套用、可改名/删除）；
  应用时若同一个触发词来自多个 LoRA，会明确提示是哪几个——只提示，不改你的选择。
- **诊断与握手**：面板「诊断」或画布右键「CFT：诊断信息」读取 `/cft/diag`
  （插件 / 桌面端版本、契约自检、队列计数、最近错误），可复制或下载 JSON。
- **索引与缓存硬化**：LoRA 解析结果按 mtime + 侧车签名落盘缓存（冷启动不必重读全部侧车）；
  缩略图缓存按设置 `thumb_cache_mb` 上限做 LRU 清理。

## v0.11 更新

- **社区 Gallery 精选进预览条**：桌面端 2.16 起下载完成会自动归档社区 Gallery 精选
  （`<主干>_gallery_NNN.jpg` + 清单 `<主干>_gallery.json`）。选择器把归档里的图片按清单顺序
  接进预览条（排在本地封面 / 示例帧 / `.images/` 之后，视频跳过），信息 tab 显示「社区精选 N 张」。
- **参考图库用例（提示词 tab）**：`GET /cft/refcases` 经桌面端 `reference_items` 按该 LoRA 的
  名称 / 别名筛出参考图库里参与生成的收藏图与当时的 prompt；卡片缩略图走 `/cft/refthumb` 代理，
  点卡片复制提示词、「✚ 插入草稿」追加进提示词草稿。桌面端离线 / 无匹配都显式说明。
- **付费 / 限时解锁提示**：缺失模型加入下载时，桌面端回 `paid:true, kind, deadline` 的条目
  不再只显示笼统失败——限时解锁显示「限时解锁 · 约 N 天后免费（日期）」，永久付费显示
  「付费（永久买断，未解锁）」，不可下载显示「模型当前不可下载」；下载队列里的同类条目同样落这句说明。
- **翻译部分失败与快照排序**（0.10.0 之后的修复）：翻译接受桌面端部分失败结果（`failed` /
  `failed_indexes`），长文本按 4000 字分块（≤20 块）；快照新增 `at_ns` 单调递增排序键，
  避免同一时刻连建两份快照时列表顺序抖动。

## v0.12 更新：批量试跑（每个 LoRA 两张：真实版 + 卡通版）

- **批量试跑面板**：选择器标题栏「⚡ 批量试跑」或堆栈节点底部「⚡ 批量试跑」打开。
  每个 LoRA 出 2 张图（`real` 真实版 + `cartoon` 卡通版），同 seed / 同强度 / 同底模 / 同模板版本；
  自动加 2 张无 LoRA 基线（网格置顶）。结果网格一行一个 LoRA、两列（真实 | 卡通），
  支持保留 / 淘汰 / 待定标记、点图放大看参数、复制提示词、把该 LoRA 插入堆栈。
- **家族模板**（`testrun_templates.py`）：按侧车 baseModel 自动匹配——checkpoint（SDXL / Pony / Illustrious）、
  Qwen-Image 2.1、MOSS Image、Krea 2、Z-Image Turbo / Base、Anima、Flux.2 Klein；
  MiniMax H3（视频 / 带音频）明确标为不支持批量出图。模板按本机 ComfyUI 0.50 的
  `/object_info` 与官方 blueprints 核对节点名与字段；底模 / 文本编码器 / VAE 按偏好自动挑，
  也可在面板里手选。提示词与参数（seed / 强度 / 步数 / CFG / 采样器 / 尺寸）按家族给默认值，可改。
- **任务队列与续跑**（`testrun.py`）：run → 每个 LoRA × 2 prompt = 2 个 job；
  `pending → leased → running → done / failed / skipped`；Worker 拉取 + 租约 TTL + 心跳续租，
  Worker 崩溃租约过期自动回收；失败重试上限 2 次；支持暂停 / 继续 / 取消 / 重试失败。
  本地 ComfyUI 队列非空时默认让路给手动任务（可关）。
- **多节点 / 中转**：单机模式 = 插件内嵌 SQLite（`<用户目录>/cft-lora-picker/test_runs.db`），
  结果图落 `output/cft_test/<run_id>/<file>.png`。中转模式 = 各节点在「同步设置」里填同一个中转地址
  与口令（`X-CFT-Token`），Worker 主动出站拉任务、上报能力（可用家族 / 底模来自 `/object_info`）、
  回传结果图；调度只派给有对应底模的节点。中转可直接跑在某个插件的 `/cft/testrun/relay/*` 上，
  也可独立运行 `python relay.py --port 47800 --data <目录> --token <口令>`（不依赖 ComfyUI）。
  按需拉取的 LoRA 落 `models/loras/cft_test_cache/`（自动注册为 loras 文件夹），由有文件的节点经中转提供。
- **结果同步与导出**：`GET /cft/testrun/image|thumb` 按需从本机或中转取图并缓存到本地；
  标记按 `(run_id, lora_key)` 做 LWW 合并（`updated_at + node_id`）；「导出 gallery.html」把结果图
  同步到本地 `output/cft_test/<run_id>/` 并生成单文件画廊（相对路径引用同目录图片）。
- **接口**：`GET /cft/testrun/state`、`POST /cft/testrun/settings`、`GET /cft/testrun/templates`、
  `GET|POST /cft/testrun/runs`、`GET /cft/testrun/run?id=`、`POST /cft/testrun/run/action`、
  `GET /cft/testrun/image|thumb|gallery|export|lora|nodes`、`POST /cft/testrun/mark`、
  `GET|POST /cft/testrun/relay/{tail:.*}`（嵌入式中转）。

## v0.13 更新：LoRA 测试档案（触发词 / 提示词规范 / 强度）

- **自动提取**（`testrun_profiles.py`）：从扫描索引的侧车元数据提取每个 LoRA 的测试档案——
  触发词按 `words`（trainedWords）→ `activation_text` → 描述里的 `Trigger word(s)/prompt(s):` 行
  （自动截断后面的强度 / 推荐 / 说明等注记）→ 中文 `触发词：` / `触发词为` / `触发词 @xxx` 行
  → `words（Head）：` 分块 → 描述声明无触发词（`No trigger word` / `None` / `无触发词` / `无需触发词` /
  `零触发词` 等）的顺序取值，并记录来源（`words / activation / description / none`）；
  建议强度取描述里的 `Recommended weight/strength`（区间取中值，0–5 之外忽略）；
  示例提示词取 `Trigger prompts` / `Example prompt` 供一键填入。
  本机 1442 条索引实测：298 条 `words`、5 条 `activation_text`、37 条从描述提取、78 条声明无触发词、
  36 条有建议强度、92 条有示例提示词。
- **自动档案缓存**：提取结果按条目签名（权重 mtime/size + 侧车 mtime/size）缓存在
  `user/cft-lora-picker/profile_cache.json`（与 `scan_index.json` 同目录），同一条目第二次打开面板 /
  建批次不再重复提取；侧车或权重变化、提取规则版本（`CACHE_VERSION`）或模板版本变化时自动失效重算。
  侧车元数据本身仍由 `scan_index.json` 缓存，只重读变化的文件。
- **提示词书写规范**：每个家族模板带 `prompt_style`（`tags` 标签式：checkpoint / SDXL / Pony / Illustrious；
  其余 `natural` 自然语言）。档案可覆盖为 `family`（跟随家族）/ `tags` / `natural` / `custom`（自定义真实版 /
  卡通版提示词，支持 `{trigger}` 占位符）；触发词位置可选前置 / 后置 / 不注入。
- **手动覆盖与同步**：面板每个 LoRA 行有「档案」按钮，可改触发词（留空=自动、填 `-`=明确不用）、
  触发词位置、提示词模式、自定义真实版/卡通版提示词、强度、CLIP 强度、追加负面词、备注，或「恢复自动」。
  覆盖存 Store 的 `profiles` 表（按 `lora_key`，LWW 按 `updated_at` 合并），本地与中转模式共用，
  多节点共享同一份档案。表单顶部「按 LoRA 档案（触发词 / 强度 / 提示词规范）」开关可一键退回统一提示词与强度。
- **任务落盘**：`create_run` 把解析后的最终提示词、负面词、强度、CLIP 强度写进每个 job
  （`prompt / negative / strength / strength_clip`），Worker 直接用 job 的提示词与强度构图；
  基线任务仍用模板提示词与统一强度。老库自动 `ALTER TABLE` 迁移，无需删库。
- **接口**：`POST /cft/testrun/profiles {loras}` → `{ok, profiles, keys}`（按 lora_key 返回合并后的有效档案）；
  `POST /cft/testrun/profile {lora_name, profile}` 或 `{lora_name, reset:true}` → `{ok, profile}`。

## v0.13.1 更新：自动档案进中转共享

- **共享自动层**：Store 新增 `auto_profiles` 表（`lora_key / lora_name / data_json / sig_key / cache_v / updated_at / node_id`），
  中转新增 `GET|POST /auto_profiles`（`RelayClient.list_auto_profiles / set_auto_profile`）。
  节点在本地提取自动档案后按 LWW（`updated_at`）发布到中转；没有该 LoRA 侧车的节点（或打开别的节点创建的批次时）
  直接读共享自动层，不再得到空档案。
- **合并规则**：本机侧车优先用于本机；本机自动层为空而共享层有内容时用共享层，且不用空档案覆盖更丰富的共享档案；
  共享层更新（`updated_at` 更大）时不回写，避免多节点来回覆盖；`cache_v` 与 `CACHE_VERSION` 不一致时重新发布。
- **面板**：进入批次视图 / 切换批次 / 轮询刷新时，按批次里的 LoRA 补拉档案（`loadProfiles`），
  别的节点创建的批次也能显示触发词/强度摘要并打开档案编辑器。

## v0.14.0 更新：加速模板 + 试跑结果入库

- **加速路径**（`testrun_templates.py#resolve_accel`）：批量试跑默认走加速——按模板与底模自动解析
  `accel`（`kind: base | lora | none`），并把生效的步数 / CFG / 采样器 / 调度器 / 提示词写进 `defaults`：
  - MOSS Image：SFT 底模 + `MOSS-Image-SFT Mini Turbo LoRAs (4 Step)`（强度 1.0，4 步 CFG 1 `er_sde/simple`）；
    Turbo 底模 8 步 CFG 1；4step 蒸馏底模 4 步。
  - Anima：`anima-turbo-lora-v0.1`（强度 1.0，8 步 CFG 1 `euler/simple`），提示词去掉质量标签、卡通版加 `anime coloring`。
  - Qwen-Image 2.1：Turbo 底模 8 步 CFG 1；普通底模 + viggle turbo 4 步 LoRA。
  - Krea 2：Turbo 底模 8 步 CFG 1；RAW 52 步 CFG 3.5；`fp8` 底模的 `UNETLoader` 自动用 `weight_dtype=fp8_e4m3fn`
    （默认 dtype 在 13GB fp8 权重上会卡 4 分钟以上）。
  - Z-Image：Turbo 底模 8 步 CFG 1；Base 25 步 CFG 4（无加速）。
  - Flux.2 Klein：优先蒸馏底模 4 步 CFG 1；Base 20 步 CFG 5。
  - checkpoint（SDXL / Pony / Illustrious）：检测到 Lightning / Hyper / LCM LoRA 时 8 步 CFG 1.5。
  加速 LoRA 挂在被测 LoRA 之前（基线也挂）；被测 LoRA 本身就是加速 LoRA 时不重复挂载。
  `GET /cft/testrun/templates` 返回 `defaults / slow_defaults / accelerated / accel_kind / accel_label /
  accel_note / accel_lora / accel_lora_strength / base_modes`；面板显示「⚡ 加速」徽章与说明，切底模自动套用对应步数/CFG。
- **试跑结果入库**：`POST /cft/testrun/import_library {run}` 让桌面端把 `output/cft_test/<run_id>/` 纳入资源库：
  优先调桌面端 `lib_import_testrun`（增量扫描 + 打「试跑 / 试跑·真实版 / 试跑·卡通版 / 试跑·保留·淘汰·待定」标签）；
  旧桌面端没有该 RPC 时退回 `get_config → save_config → lib_scan → lib_scan_state`（把 `output/cft_test` 加进 `media_roots` 并触发扫描）。
  面板运行头有「导入到资源库」按钮，批次从运行中变为完成时自动调用一次。
- **元数据**：`comfy_metadata.py` 支持 `TextEncodeQwenImage21` 正/负面提示词与 `loras_json` 模型引用；
  `image_gallery.py` 支持 `SamplerCustomAdvanced` + `Flux2Scheduler` 工作流（Krea 2 / Flux.2 Klein）的 seed / cfg / steps / 尺寸与 LoRA 链解析。

## 安装

把整个 `cft-lora-picker` 目录复制到 `<ComfyUI>/custom_nodes/`，重启 ComfyUI。无第三方依赖（Pillow 随 ComfyUI 自带）。

开发热更新（本机）：仓库里 `comfyui_plugins/cft-lora-picker` 是源码，部署用 junction 或复制：

```bash
cp -r comfyui_plugins/cft-lora-picker D:/ComfyUI_Mie_2026_V8.0/ComfyUI/custom_nodes/
```

## 接口契约（前端 ↔ 后端，全部同源）

| 路由 | 说明 |
|---|---|
| `GET /cft/loras` | 全量条目：`{ok, desktop, items:[{name, file, display, name_zh, display_zh, aliases, nest, base, tags, words, creator, dl, size_mb, mtime, has_info, description, description_zh, activation_text, has_comments, n_imgs, preview, fav, upd, nsfw}]}`。`name` 是执行用的 lora_name；`display` 是侧车英文名；`name_zh`/`display_zh` 是中文显示名；`aliases` 是工作流里可能出现的旧文件名 / C 站名 / 原始下载名；`name` 即 LoraLoader 的 `lora_name`；`nsfw` 来自侧车顶层的 C 站标记，缺侧车视为 false；`description`（截 2000 字）/`activation_text`（截 500 字）读 `<主干>.json` 伴生侧车（字段名空格/下划线两种写法都认），`has_comments` 为是否存在 `<主干>_评论.txt`。NSFW 的显示/隐藏由前端开关决定，后端恒返回全量 |
| `GET /cft/preview?p=<b64url(name)>&k=<n>` | 第 n 张预览，恒定 440px JPEG；本地不够 k 时落去远程补图 |
| `POST /cft/translate {texts:[1-20 条]}` | 经桌面端 `translate_texts` RPC 批量翻译为简体中文，**只返回译文、不写盘**；桌面端离线/未配置翻译服务回 `{ok:false, desktop:false, msg}`，前端明确提示并保留原文 |
| `GET /cft/detail?p=<b64url(name)>` | 单模型详情（选择器打开详情时按需调用）：`{ok, description, activation_text, comments, info:{…与 /cft/loras 条目同形}}`。`comments` 为 `<主干>_评论.txt` 全文（utf-8/replace 容错，读不到回空串）；5s 内存缓存（key=name+评论 mtime），评论/侧车改盘后最多 5s 或 mtime 变化即刷新 |
| `GET /cft/refcases?p=<b64url(name)>&limit=12` | 参考图库用例：经桌面端 `reference_items` 按该 LoRA 的名称 / 别名筛出参与生成的收藏图，回 `{ok, desktop, items:[{image_id, filename, collection, base_model, prompt, negative, saved_at, loras}], total}`；桌面端离线回 `{ok:false, desktop:false, msg}` |
| `GET /cft/refthumb?p=<b64url(name)>&id=<image_id>` | 参考图缩略图代理（桌面端 `/api/reference/thumbnail`，440px JPEG；离线 / 缺失回 404） |
| `POST /cft/reveal {p: <b64url(name)>}` | 经桌面端 47531 `/api/reveal` 打开所在文件夹 |
| `POST /cft/check {refs:[{type,name}]}` | 只读体检：`ok / alias（唯一对照名） / ambiguous（多候选） / missing / unsupported`；单次 ≤300 条，索引按类型缓存 60s |
| `GET /cft/thumb?u=<url>` | C 站样图缓存代理（只认 https + `image.civitai.com`，7 天 TTL，按 `thumb_cache_mb` 淘汰） |
| `POST /cft/deps/search·download·status·local` | 经桌面端搜 C 站候选 / 单条加入桌面端下载 / 取任务进度 / 查本地是否已有 |
| `GET /cft/hello` | 版本握手：`{protocol, plugin:{name,version}, comfyui, desktop:{ok,version}}` |
| `GET/POST /cft/settings` | 插件设置：`preflight`（off\|warn\|strict）、`snapshots_max`、`thumb_cache_mb`、`queue_auto_recheck`、`preflight_types` |
| `GET /cft/diag` | 诊断：版本、模型目录类型、队列计数、最近错误（不含路径与凭据） |
| `GET /cft/preflight` | 最近一次提交前体检的结果与当前档位 |
| `POST /cft/report {refs\|workflow\|prompt, meta}` | 体检报告：`{json, markdown, counts, problems}`；工作流按节点定义把 `widgets_values` 对回控件名，对不齐的节点列入 `skipped_nodes` |
| `GET/POST /cft/snapshots`、`GET /cft/snapshots/get?id=`、`POST /cft/snapshots/delete` | 工作流快照（修复前留档、撤销载回） |
| `GET/POST /cft/presets`、`POST /cft/presets/delete\|rename` | LoRA 堆叠预设（名称 + 强度，跨工作流复用） |
| `GET/POST /cft/deps/queue`、`POST /cft/deps/queue/action {id, action}` | 落盘下载队列（`cancel / retry / remove / clear_done`） |
| `GET/POST /cft/cache` | 缩略图缓存统计 / 按 `mb` 上限清理 |

节点 JSON（`loras_json`，即工作流里保存的 widget 值）：

```json
[{"name": "窝目录/文件名.safetensors", "sm": 0.8, "sc": 1.0, "on": true, "words": ["触发词"]}]
```

`sm`/`sc` = 模型侧 / CLIP 侧强度；`on:false` 的条目保留在列表但跳过；`words` 是选择器写入的
触发词快照（节点执行时忽略，供人和 AI 读取；不在库里的条目可无此字段）。
缺文件或 JSON 损坏时节点显式报错（不静默跳过），错误信息列出缺失的名称。

## AI 调用指南

AI（或自动化脚本）操作本加载器的完整链路，全部走 HTTP 同源接口：

1. **读库**：`GET /cft/loras` → `items[]`，每项含 `name`（即 lora_name）、`display`（英文侧车名）、
   `name_zh`/`display_zh`（中文显示名）、`aliases`（旧名/C站名/原始下载名）、`base`、
   `words`（触发词）、`nsfw`、`fav`、`dl` 等。按 `base` 匹配工作流的底模，按 `nsfw` 遵守显示偏好；
   工作流里的英文引用先在 `name` 里找，再在 `aliases` 里找（唯一命中才用）。
2. **构造列表**：`loras_json = [{"name": <name>, "sm": 1.0, "sc": 1.0, "on": true, "words": [...]}]`。
   多个 LoRA 按数组顺序依次应用；`sm/sc` 逐条独立。
3. **写工作流**：把该 JSON 字符串写进 `CftLoraStack` 节点的 `loras_json` 输入，
   并把触发词拼进正向 CLIPTextEncode 的 `text`（缺失才插）。
4. **提交**：`POST /prompt {prompt: {<节点id>: {class_type: "CftLoraStack", inputs: {model, clip, loras_json}}}}`。

实测结论（2026-11-13，MOSS Image 4-step 流程 + 2 LoRA 串联）：`name` 用正斜杠或反斜杠
**都能执行**（`folder_paths.get_full_path` 容忍混合分隔符）——比原生 LoraLoader 的 combo
校验宽容，AI 写哪一种都行；但同工作流里 UNETLoader/CLIPLoader 等原生节点的模型名必须
与 `/object_info` 列出的写法完全一致（Windows 整合包是反斜杠）。

## 译名对照（导入别人的英文工作流）

同一个 LoRA 在不同地方有不同名字：工作流里是作者机器上的英文文件名，本地磁盘可能已经用
「文件名翻译为中文」改成中文，侧车里还有 C 站英文名。只按当前文件名匹配时，导入工作流就会
报「找不到 LoRA」。

插件现在维护一张**可逆对照表**（模型旁的 `<主干>.cft.json`，桌面端改名/翻译时写入）：

- **节点执行**：`CftLoraStack` 先按精确 `lora_name` 找；找不到时按对照名（旧文件名 /
  C 站名 / 原始下载名 / 中文译名）兜底。唯一命中就用它并打印一行
  `[cft-lora-picker] 按对照名匹配 …`；多个文件同名会显式报错让你重选，**绝不替你猜**；
  仍然找不到才报缺失。工作流里保存的 `loras_json` 不被改写，分享出去仍是原作者的英文名。
- **选择器显示**：卡片/详情/悬停面板优先显示中文名，英文原名或本地文件名始终作为第二行保留；
  搜索同时匹配中文名、英文侧车名、旧文件名与原始下载名。节点 chips 也显示中文名，
  悬停提示里给出工作流实际保存的英文 `name`。
- **原生 LoraLoader**：别人的工作流常用原生节点，ComfyUI 不认对照名。画布右键提供
  「CFT：按旧名 / 译名修复 LoRA 引用」——只检查当前值不在本地列表里的 `lora_name`，
  唯一命中才改写，并在 toast 里列出每一处改动；不自动保存工作流。
- **全类型工作流体检**（v0.8.0）：画布加载工作流后检查 **checkpoint / LoRA / VAE / UNet / CLIP /
  CLIP Vision / ControlNet / 放大模型 / Style / GLIGEN / 超网络 / PhotoMaker** 的全部引用，
  左下角横幅报「缺失 / 多义 / 可修复」，点开面板逐条看类型与节点号；唯一对照名命中可一键采用
  （只改控件值，不自动保存）。缺失项可直接**搜 C 站候选**（样图 + 版本 + 文件 + 体积）并加入
  桌面端下载队列——搜索与下载都走桌面端同一套清洗/限流/防重复口径；桌面端离线时明确报错。
  候选样图按所选版本显示，NSFW 等级 ≥ R 且未勾选 NSFW 时模糊；「更多结果」按 C 站 cursor 翻页，
  旧桌面端自动退回第一页（不报错、不假装有更多）。
  多义项列出每个本地候选让你选，不替用户猜；面板可「复制名单」或先关掉（工作流再变会重新提示），
  全程不静默改节点、不自动保存。新旧 ComfyUI 目录名互通（`text_encoders ↔ clip`、
  `diffusion_models ↔ unet`），旧整合包的工作流同样能判定；ComfyUI-GGUF 的 CLIP 加载器
  也按 text_encoders 检查。画布右键可随时主动体检——全部在位时面板照样给出结果，空工作流
  会提示没有可检查的引用，不静默。原 LoRA 横幅（v0.7.0）由这套全类型体检取代。
- **体检面板操作**（v0.9.1）：点节点号在画布居中选中该节点；「忽略」存本地忽略名单（可恢复），
  类型筛选条按 folder 类型分组；面板里 ↑↓ 移动、Esc 关闭；颜色跟宿主主题变量，浅色主题不糊。
  常见自定义包也纳入检查：IPAdapter、AnimateDiff、Impact 的 ONNX / SAM / YOLO；
  本机没注册的目录类型标「未纳入体检」，不冒充缺失。
- **下载闭环**（v0.9.1）：候选卡片显示所选版本样图（`/cft/thumb` 本地缓存代理，NSFW ≥ R 且未勾选时模糊），
  可按相关 / 最多下载 / 最新 / 最高评分排序、按 Base 过滤、复用搜索历史；每页 12 条，
  「更多结果」按 C 站 cursor 翻页（旧桌面端自动退回第一页）。「本地已有」按名字 + 版本号查桌面端索引，
  命中就「用本地名」直接修引用，不重复下载；提交后显示桌面端下载进度（排队 / 下载中 / 完成 / 失败），
  完成后自动重检。修复与替换都只改控件值，不自动保存工作流。
- **节点 chips**（v0.7.0）：显示应用顺序序号，支持**拖拽排序**与 **Alt+↑/↓ 重排**；
  键盘 ↑/↓ 移动焦点、Space 停用/启用、Delete 移除、Enter 打开选择器——列表顺序就是执行顺序。
- **选择器键盘导航**（v0.7.0）：方向键在网格里移动高亮（按列跳）、Home/End 到首尾、
  Enter/Space 选中、`/` 聚焦搜索；新增「按最近使用」排序（只记在本机 localStorage）。
- **模型说明**：详情页「模型说明」旁的「译」按需经桌面端翻译服务显示中文，**不写盘、不改原文**；
  桌面端「翻译简介」写入的 `description_zh` 会直接显示为「中文翻译」块。
- **不翻译的东西**：触发词、`loras_json` 里的 name、本地文件名。这些是执行与分享的身份，
  翻了就真的对不上了。

## 已知边界

- 节点本体在 Litegraph 画布上，节点内只渲染文字 chips；预览图只出现在选择器弹窗。
- `.civitai.info` 缺失的条目只显示文件名与窝目录（约占库的 26%），其余字段为空（含 `nsfw`，按非 NSFW 处理）。
- 提交前体检挂在 `execution.validate_prompt` 上，ComfyUI 若改了这个函数的签名，`strict` 会失效并打印
  「提交前体检未挂载」；手动体检与面板不受影响。
- 下载队列依赖桌面端在线；离线时条目停在「排队」并显式报原因，不会假装在下载。
- 展开为标准链后，原堆栈节点会被移除（输出连线已重接到链尾）；这不是不可撤销操作——右键链上任一
  LoRA 节点选「↩ 收回为 CFT LoRA 堆栈」即可收回。收回只合并**连续串联段**（沿 MODEL 连线扩展，
  遇断线 / 非展开节点 / 分叉即停）；展开后被手动改动过连线或强度的，收回时按当前实际链序与现值合并。
  Ctrl+Z 不覆盖建/删节点，收回前建议自行保存工作流快照。
