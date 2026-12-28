# CFT Image Picker

CivitaiFreeTool 出品的 ComfyUI 自定义节点：把桌面端参考图库 / 媒体资源库（和 input 目录）变成
ComfyUI 里「看得见图、搜得到、带生成参数」的图像加载器，并把生成图一键存回参考图库。
方案真源：`docs/comfyui-image-picker-plan.md`。

当前版本：0.6.0。

## 功能

- **CFT 图像选择器（参考图库）节点（CftLoadImage）**：替代原生 LoadImage 的选图入口。
  节点上显示当前图缩略（读失败显示占位），「🖼 从库中选择」打开选择器弹窗；
  输出 IMAGE / MASK / 宽 / 高。执行时**直读快照绝对路径**——不依赖桌面端运行，
  不需要把图拷进 `input/`。
- **选择器弹窗**：
  - 三源切换：📚 参考图库（桌面端 RPC，服务端筛选+分页）/ 🗂 媒体库（桌面端媒体资源库
    `lib_list` 经 /api/rpc，kind 图/视频、⭐、搜索在服务端筛）/ 📁 input 目录（本地兜底，
    桌面端离线也可用）；
  - 搜索（文件名 / 提示词 / 作者 / 集合，走桌面端 search_text）、集合 chips、底模 facets chips（单选切换）、
    比例下拉（选项按当前页结果聚合——桌面端 items 接口无 ratio facets，翻页后选项可能变化）、
    ⭐ 收藏、🔞 NSFW 开关（默认隐藏，`nsfw=hide` 挡 R 及以上，localStorage 记忆）、紧凑密度、排序
    （saved=按保存时间 / created=按创建时间，键对齐桌面端 reference_library.SORT_SQL 白名单）；
  - 卡片：预览图 + 集合徽章 + 底模徽章 + 比例/尺寸 + ⭐（媒体库源显示
    图/视频徽章与尺寸/时长，视频用 🎬 占位）；
    **v0.2.1 卡片零按钮**：操作收进三个入口——① hover 显现 15px 迷你 ℹ（贴徽章左缘），
    悬停 300ms 弹出 **660×500 大预览面板**（左图右信息，右栏元信息按源适配：
    reference=集合/底模/比例/尺寸/⭐/作者，media=类型/尺寸/时长/目录/标签，input=文件名/尺寸；
    reference 另有 prompt/negative 滚动区（点复制）与 loras 列表；底部「打开详情侧栏 / 📂 文件夹
    （有真实本地路径时）/ 📋 复制提示词（reference）」；面板可移入、Esc 关、视口翻转、滚轮不透传）；
    ②右键卡片自绘菜单（详情 / 📂（有真实路径） / 📋 复制提示词（prompt 截 200，reference） /
    📝 复制文件名，点外部关闭）；③双击卡片直接开详情侧栏（单击延时 250ms 选中，与双击不冲突）；
    📂 成败都有 toast（「已在资源管理器打开」/「桌面端未运行」）；
  - 详情侧栏：大图 + 元信息（集合/底模/尺寸/作者/保存时间/image_id；媒体库源为
    目录/checkpoint/时长/标签/提示词摘要）+
    **prompt / negative（点复制）+ sampler / steps / cfg / seed 展示**；
    入口 = 点卡片迷你 ℹ / 双击卡片 / 右键菜单，滑入动画 180ms，当前卡片蓝描边；
  - **LoRA 联动杀手锏**：侧栏列出该参考图的生成用 LoRA（C 站 meta.resources 的 lora 资源），
    「⇩ 把 LoRA 塞进工作流堆栈」按钮把 `{"name","sm","sc","on":true}` 合并进图上
    **CftLoraStack** 节点的 `loras_json`（多个堆栈取第一个；已存在的跳过；C 站资源名会先尽力
    匹配本地 lora 文件名 `/object_info/LoraLoader`，匹配不上的按原名写入并在 toast 里明示——
    执行时会显式报错，可停用或改名）；图上没有堆栈节点时 toast 提示。
- **output 生成图源（v0.5）**：选择器第四档 🖼 output 生成图，直接列 ComfyUI `output/` 里的图片
  （服务端枚举、路径校验、分页、按修改时间/文件名/大小排序），挑「这次跑的图」不用先去文件夹里翻。
- **收藏到参考图库（v0.5）**：选一张或多张（＋ 多选）→「收藏 N 张」直接进桌面端参考图库，
  带 PNG 里的 prompt / seed / LoRA 元数据；逐条独立成败，桌面端离线会明确说「桌面端未运行」。
- **对比视图（v0.5）**：选 2-4 张点「对比」并排看大图与元信息（尺寸/底模/目录/提示词摘要），
  挑参考图时不用来回开详情侧栏。
- **应用前校验**：选择器应用时先 `POST /cftimg/resolve` 拿最新绝对路径 + 存在性——
  参考图被搬去别的集合（物理移动）会自动拿到新路径（有界扫描最多 2×500 条），
  已从库删除 / 文件丢失则明确拒绝应用。
- **快照语义**：写进节点的只是 `{src, id, path, label}` JSON 快照；之后执行不依赖桌面端，
  文件被移动/删除时节点**显式报错**（含 image_id 与旧路径），提示重选。
- **CFT 存入参考图库（CftSaveToReference，P3）**：串在 VAEDecode 与 SaveImage 之间的直通节点
  （RETURN_TYPES 只有 IMAGE 原样输出）。`save=true` 时把 IMAGE 张量编码 PNG 落到
  `output/`（`filename_prefix` 命名，SaveImage 同款），经 `/cftimg/save_to_reference` 转调
  桌面端 `/api/reference/save` 的 **localPath 分支**（v1.2 契约）入库，不重新下载；
  桌面端离线只打印警告**不报错**，节点照常执行；PNG 写盘失败显式 RuntimeError。
  节点内小字显示上次保存结果（已入库/已存在/失败原因），状态随工作流持久化；
  `save=false` 用于 A/B 直通。

## v0.6 更新

- **output 生成图元数据**：详情侧栏打开 output 源图片时按需调 `GET /cftimg/output_meta`，
  读 PNG 文本块里的 `prompt` 图（ComfyUI API 格式）——展示提示词 / 负面提示词（点复制、可译）、
  生成参数（sampler / 步数 / CFG / seed）与生成用 LoRA 列表（`LoraLoader` / `LoraLoaderModelOnly`），
  并支持「⇩ 把 LoRA 塞进工作流堆栈」（与参考图库源同款本地匹配）；尺寸取图片实际宽高。
  非 PNG / 无文本块时只显示基础信息，不报错。
- **来源标签修正**：output 源详情侧栏的「来源」显示「output 生成图」（此前误显示为 input 目录）。
- **翻译部分失败与快照排序**（0.5.0 之后的修复）：翻译接受桌面端部分失败结果（`failed` /
  `failed_indexes`），长文本按 4000 字分块（≤20 块）。

## 安装

把整个 `cft-image-picker` 目录复制到 `<ComfyUI>/custom_nodes/`，重启 ComfyUI。
无第三方依赖（Pillow 随 ComfyUI 自带）。与 `cft-lora-picker` 同装时 LoRA 联动才可用。

开发热更新（本机）：

```bash
cp -r comfyui_plugins/cft-image-picker D:/ComfyUI_Mie_2026_V8.0/ComfyUI/custom_nodes/
```

## 接口契约（前端 ↔ 后端，全部同源）

| 路由 | 说明 |
|---|---|
| `GET /cftimg/library` | 参数 `src`（reference\|media\|input\|output）、`q`、`collection`、`base`、`ratio`、`starred`（1=只看星标）、`nsfw`（hide/show，默认 hide）、`sort`（saved\|created；media 源为 time_desc\|time_asc\|name_asc\|size_desc\|added_desc）、`kind`（media 源：image\|video）、`page`、`page_size`（≤500）。`src=reference` → 桌面端 RPC 透传 `reference_items`（60s TTL 缓存），每项补 `src/label/preview`，顶层带 `total/page/page_size/facets.base/collections`；**桌面端离线回 `{ok:false, desktop:false, msg:"桌面端未运行，仅 input 目录可选"}`**。`src=media` → 桌面端 RPC 透传 `lib_list`（flt JSON 单位置参；`kind/starred/q/sort` 服务端筛），行内补 `src/image_id/label/preview` 并回填 id→path 服务端缓存；`src=input` → 扫 `folder_paths.get_filename_list("input")`（只留图片），`q` 子串过滤 + 本地分页，每项 `path` 是 **input 相对名** |
| `GET /cftimg/preview` | `src=reference` → 桌面端 `/api/reference/thumbnail?imageId=&w=` 字节代理（Content-Type image/jpeg；`w` 夹在 64..1024；离线/图缺失 404）。`src=media&id=<item id>` → 本地直读绝对路径缩 440px JPEG（id→path 只认列表页回填的服务端缓存 / 桌面端 `lib_detail`，**不收客户端任意路径**；视频/非图 404 占位）。`src=input&id=<input 相对名>` → 本地读图缩 440px JPEG（落盘缓存，lora-picker 同款）。`src=output&id=<output 相对名>` → 只认 output 根内、经 `..` 穿越校验的绝对路径，缩 440px JPEG |
| `POST /cftimg/resolve` | body `{src, id, path?}` → `{ok:true, path:<最新绝对路径>, exists:bool, desktop:bool[, moved][, reason]}`。`src=input` 用 `folder_paths.get_full_path` 解析相对名；`src=reference` 本地 isfile 快照 + 桌面端在线时 `reference_check` 核对（已从库删除 → `reason:"not_in_library"`），快照失效时有界扫描找搬移后的新路径（`moved:true`）；`src=media` 桌面端在线以 `lib_detail` 的登记路径为准（条目不在库 → `reason:"not_in_library"`），离线只验快照 |
| `GET /cftimg/output_meta?id=<output 相对名>` | output 图片的 PNG 文本块元数据：`{ok, width, height, prompt, negative, loras:[{name, weight}], seed, steps, cfg, sampler}`；非 PNG / 无文本块回空字段，路径越界 / 不存在 404 |
| `POST /cftimg/reveal` | body `{path}` → 经桌面端 `/api/reveal` 打开所在文件夹；白名单在桌面端侧（参考图 `path` 在 reference_dir 内即放行），未登记路径回 `ok:false` |
| `POST /cftimg/translate` | body `{texts:[1-20 条]}` → 经桌面端 `translate_texts` RPC 批量翻译为简体中文，**只返回译文、不写盘**；桌面端离线/未配置翻译服务回 `{ok:false, desktop:false, msg}` |
| `POST /cftimg/collect` | body `{items:[{src,id,path?}], collection?}` → 批量收藏进参考图库：逐条解析本地路径（output 走 output 根内校验、input 走相对名、reference/media 走 resolve），再转调桌面端 localPath 分支；回 `{ok, saved, results:[{ok, id, src, reason?, desktop?}]}`，单条失败不拖累其它条 |
| `GET /cftimg/hello` / `GET /cftimg/diag` / `GET/POST /cftimg/settings` | 版本握手 / 诊断（版本、桌面端状态、最近错误）/ 设置（`output_page_size`、`compare`、`collect_collection`） |
| `POST /cftimg/save_to_reference` | body `{localPath, collection?}` → 本地先验存在，再转调桌面端 `/api/reference/save` 的 localPath 分支（超时 10s），透传 `{ok, path?, collection?, hasMeta, already?, reason?}`；桌面端离线回 `{ok:false, desktop:false, reason:"desktop_offline"}`。CftSaveToReference 节点走同一实现 `save_to_reference_impl`（进程内直调，免自环 HTTP） |

节点 JSON（`img_ref`，即工作流里保存的 widget 值）：

```json
{"src": "reference", "id": 123, "path": "D:/CFT/references/收藏集/xxx.png", "label": "xxx.png"}
```

`src=reference` 时 `id` 是参考图库 `image_id`（int），`path` 是**快照绝对路径**；
`src=media` 时 `id` 是媒体资源库 item id（int），`path` 是 apply 时 resolve 出的绝对路径；
`src=input` 时 `id` 是 input 相对名，`path` 是 apply 时 resolve 出的绝对路径。
输出：`IMAGE [1,H,W,3] float32`（RGB，EXIF 转正）；`MASK` 有 alpha 时 `1.0 - alpha`（LoadImage
同语义），无 alpha 给全 1（不遮，占位尺寸 64×64 同 LoadImage）；`INT` 宽、`INT` 高。
JSON 损坏 / 缺 path / 文件不存在 → 节点显式 RuntimeError（信息含 image_id 与旧路径），不静默。

## 提示词中文化（只读）

详情侧栏的「提示词 / 负面提示词」旁有「译」：按需调用 `/cftimg/translate` 经桌面端翻译服务
显示一段**机器翻译（仅供参考）**。它不改写提示词、不写侧车、不进入工作流——
提示词本身始终保留作者原文，避免把中文译名混进生成参数。

## 离线边界

- 桌面端没开：**已选的图照常执行**（快照路径直读）；选新图/浏览参考图库与媒体库不可用——
  选择器副标题明示「桌面端未运行，仅 input 目录可选」，input 源完全可用；
  CftSaveToReference 只打印警告不入库，节点照常直通；
- 桌面端开着但图被移动/删除：resolve / 执行时显式报错，绝不静默换图；
- 媒体库预览：图走插件本地直读缩略（`path` 为桌面端登记的绝对路径，同机假设）；视频无本地
  缩略设施，卡片/侧栏用 🎬 占位；
- 跨机部署（桌面端与 ComfyUI 不同机）：P1 不支持（快照路径直读假设同机），属 v2 范围。

## AI 调用指南

AI（或自动化脚本）操作本选择器的完整链路，全部走 HTTP 同源接口：

1. **浏览图库**：`GET /cftimg/library?src=reference&nsfw=hide&page=1&page_size=100`
   → `{items:[{image_id, filename, collection, base_model, ratio, width, height, starred,
   has_meta, prompt, saved_at[, negative, sampler, steps, cfg, seed, username, path, loras]}], total, facets}`。
   按 `facets.base` 或 `collection` 收窄；`nsfw=show` 需用户明确偏好。
2. **确认文件在盘上**：`POST /cftimg/resolve {"src":"reference","id":<image_id>,"path":<items 里的 path>}`
   → `exists:true` 才值得继续（`path` 是最新绝对路径）。
3. **写工作流**：把 `{"src":"reference","id":<id>,"path":<resolve 返回的 path>,"label":<filename>}`
   作为字符串写进 `CftLoadImage` 节点的 `img_ref` 输入。
4. **提交**：`POST /prompt {prompt: {<节点id>: {class_type: "CftLoadImage", inputs: {img_ref: <该 JSON 字符串>}}}}`。
5. **复现同款风格**：items 行的 `loras`（`[{name, hash, weight}]`，name 是 C 站资源名）+
   `prompt/negative/seed/steps/cfg/sampler` 可直接回填工作流；LoRA 名与本地库的匹配可借
   `/object_info/LoraLoader` 的 `lora_name` 列表做归一化对照（选择器侧栏的「塞进堆栈」按钮同逻辑）。
6. **媒体库源**：`GET /cftimg/library?src=media&kind=image&starred=1&q=<词>&sort=time_desc`
   → 行内 `{image_id, filename, dir_path, kind, width, height, checkpoint, snippet, starred, path,…}`
   （形状即 webui `_item_dict` + enrichment）；之后 resolve / 写 img_ref 同 reference 源
   （`id` 用 item id）。
7. **生成图入库**：先经 `/prompt` 用 `CftSaveToReference` 跑一次（或手工对已有文件）
   `POST /cftimg/save_to_reference {"localPath": "<ComfyUI output 下的绝对路径>", "collection": "ComfyUI 出图"}`
   → `{ok:true, path, collection, hasMeta:false[, already][, reason]}`；桌面端离线
   `reason:"desktop_offline"`。localPath 幂等键与错误 reason 集合见
   `docs/reference-library-contract.md` §5.1。

实测结论（2026-11-13）：桌面端回环 RPC `POST /api/rpc {"method":"reference_items","args":[...]}`
按位置参对齐 `webui.Api.reference_items(collection, q, base, ratio, starred, nsfw, sort, page, page_size)`，
返回形状 `{"result": {ok, total, page, page_size, items, facets}}`；缩略图端点参数名为
`imageId`（camelCase），图存在时回裸 JPEG 字节、缺失时回 JSON（插件按 Content-Type 区分）。
`lib_list` 同通道实测：`{"method":"lib_list","args":["<flt JSON 串>"]}` →
`{"result":"<内层 JSON 字符串>"}`，内层 `{ok, items, total, offset, limit, facets, facets_skipped}`
（`kind`/`with_facets` 键实测生效；行内 `path` 为本地绝对路径，enrichment `thumb` 是 bool 不是 URL）。

- **键盘与批量**（v0.4.0）：选择器支持方向键网格导航、Home/End、Enter 选中、Space 加入批量、
  `/` 聚焦搜索、「按最近使用（前 500 张）」排序；卡片右下角「＋」（或 Ctrl/⌘/Shift+点击）批量选，
  底部「插入 N 个节点」为每张图新建一个 CftLoadImage 节点（右侧排布，单张失败不影响其它张）。

## 已知边界

- output 源卡片只显示文件名、大小与修改时间；宽高要等预览图解码，列表阶段不算（大目录不为此加一次全量解码）。
- 收藏入库依赖桌面端；桌面端离线时按钮可用但逐条返回 `desktop_offline`，不会排队重试。
- input 目录卡片没有尺寸/元数据（P1 兜底源只给文件名与缩略）。
- 参考图 `loras.name` 是 C 站资源名，未必等于本地文件名；匹配不上时塞入的是原名，执行时
  CftLoraStack 会显式报缺失（这是 Debug-First 行为，不是 bug）。
- `src=reference` 的列表/缩略图经桌面端 RPC/HTTP 同步拉取（超时 2-8s 封顶），大库首翻页
  期间事件循环短暂阻塞，与 cft-lora-picker 的磁盘扫描同款取舍。
