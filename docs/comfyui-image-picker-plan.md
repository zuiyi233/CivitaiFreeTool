# ComfyUI 图像选择器插件方案（cft-image-picker 立项稿）

> 2026-11-13 · 状态：**待确认立项**（本文档只出方案不落码，确认 P1 后开工）
> 前置：cft-lora-picker v0.4.0 已验证「ComfyUI 同源路由 + 桌面端回环增强」全套模式。

## 一、痛点还原

当前在 ComfyUI 工作流里使用「资产图 / 参考图」的路径：

1. 图在桌面端库里（参考图库 sqlite `reference_library`、媒体资源库 `media_library`）；
2. 原生 `LoadImage` 只认 `ComfyUI/input/` 目录的**扁平文件名** combo——没有缩略图、没有筛选、没有元数据；
3. 想用库里某张图，得先在桌面端找到它 → 手动复制到 `input/` → 在 LoadImage 的长列表里凭文件名认图；
4. 更大的损失：参考图的**生成参数**（prompt / seed / LoRA 组合 / 底模）就存在参考图库里，
   选图后还要手动把 LoRA 一个个加回工作流——信息链路断了。

「选择资产图、参考图麻烦」的根因 = **桌面端库与 ComfyUI 图源之间没有桥**。

## 二、桌面端已具备（插件直接复用，零新增后端工作）

| 能力 | 位置 | 说明 |
|---|---|---|
| 参考图列表+筛选 | `/api/reference/items`（`browser_bridge.py:2036`） | collection/q/base/ratio/starred/nsfw、分页、facets；每项含 `path`（本地绝对路径）、`prompt`、`negative`、`sampler/steps/cfg/seed`、`loras` |
| 参考图缩略图 | `/api/reference/thumbnail` + `reference_library.thumbnail(image_id, w)`（`.thumbs/` 缓存，300MB 上限） | 等比 JPEG，直接代理给前端 |
| 集合 | `/api/reference/collections` | 收藏集/参考目录两级 |
| 媒体资源库 | `media_library.list_items(flt)`（FTS + LIKE 降级、tags、`path/relpath/dir_path/kind`） | 资产图（模型示例图等）；HTTP 端点名待桥层确认，二期接入 |
| 插件增强通道模式 | `comfyui_plugins/cft-lora-picker/desktop_bridge.py` | 回环 47531 RPC + TTL 缓存 + 桌面端离线静默降级，可直接平移 |

**关键洞察**：桌面端与 ComfyUI 同机，图文件就在本地磁盘——节点执行时**直读绝对路径**，
不需要把图拷进 `input/`，也不需要桌面端在跑。

## 三、新插件：cft-image-picker（CFT 图像选择器）

目录 `comfyui_plugins/cft-image-picker/`，结构与 lora-picker 同款（`__init__/nodes/server_routes/bridge/web`）。

### 3.1 节点

**CftLoadImage（CFT 图像选择器）**——替代原生 LoadImage：

```
inputs:  (无输入，起始节点；可选 MASK 输出口)
widget:  img_ref  = JSON 字符串 {"src": "reference", "id": 123, "path": "<快照绝对路径>", "label": "显示名"}
outputs: IMAGE、MASK（alpha 全透明时给 None 语义一致的全白 mask）、INT 宽、INT 高
```

执行逻辑（Debug-First，不静默降级）：
1. 快照 `path` 存在 → PIL 读 → torch tensor（复用 LoadImage 的转换写法）；
2. 快照路径失效（图被移动/删除）→ **显式报错**，错误信息含 image_id 与旧路径，
   提示「去桌面端重选或点节点重新打开选择器」；
3. 不依赖桌面端运行——桌面端只在「选新图 / 刷新列表 / 缩略图」时需要。

**前端节点 UI**：DOM widget 显示当前图缩略 + 「🖼 从库中选择」按钮（悬停放大图）。

### 3.2 ComfyUI 服务端路由（全部同源、回环安全模型同 lora-picker）

| 路由 | 说明 |
|---|---|
| `GET /cftimg/library` | 聚合列表：`src=reference|input`（P1）→ 经桌面端 RPC 透传 `/api/reference/items` 的筛选参数（collection/q/starred/nsfw/分页），逐项补 `preview`（指向本插件缩略代理）；`src=input` 时扫 `input/` 目录（桌面端离线兜底） |
| `GET /cftimg/preview?src=&id=&w=` | 桌面端 `/api/reference/thumbnail` 代理（47531 回环）；离线返回 404 让前端显示占位 |
| `POST /cftimg/resolve` | body `{src,id}` → 返回最新绝对路径 + 存在性（选择器应用前校验一次，快照写入节点） |

### 3.3 选择器弹窗（复用 lora-picker v0.4 全套 UI 资产）

- 网格（瀑布卡）+ 搜索 + 筛选 chips（集合 / 底模 facets / 比例 / ⭐ / 🔞）+ 排序 + 详情侧栏；
- **侧栏杀手锏**：显示该参考图的 prompt / negative / seed / sampler / **LoRA 组合**，
  并放一个「把 LoRA 塞进工作流的 CftLoraStack」按钮（图上找到堆栈节点即填 `loras_json`）——
  参考图的生成参数直接回流进当前工作流，闭环「选参考图 → 复现同款风格」；
- NSFW 开关沿用独立偏好（默认隐藏，与 lora-picker 同款交互）。

### 3.4 风险与边界

- 桌面端离线：已选图照常执行（快照路径）；选新图/浏览不可用（UI 明示「桌面端未运行，仅 input 目录可选」）；
- 盘符/路径假设：桌面端与 ComfyUI 同机（本机现状成立）；跨机部署属 v2 范围（届时经 47531 取图字节流）；
- 媒体库端点：`list_items` 已有，但桥层 HTTP 路由名需立项后确认（P2）；
- 大库性能：参考图库分页已有；缩略图走 `.thumbs` 缓存，首次冷缓存逐张生成（与桌面端体验一致）。

### 3.5 媒体库桥层契约调研（P2 输入）

> 2026-11-13 代码核实（只调研不改码；字段名与代码逐字一致）。行号为当前工作区快照。

#### 3.5.1 媒体资源库：HTTP 端点现状

**结论：`browser_bridge.py` 没有媒体库「列表/标签/缩略图」专用 HTTP 端点。** 桥层媒体相关的只有两条：

| 端点 | 位置 | 形态 |
|---|---|---|
| `GET /api/media?p=<urlencode(绝对路径)>` | `browser_bridge.py:1198` → `_media_stream`（:1271） | 资源库**原图/视频字节流**（支持 Range/206），可读根由 `webui.Api` 注入（`set_media_roots`），越界一律 403；不是列表端点 |
| `POST /api/rpc` `{method, args:[...]}` | `browser_bridge.py:1627` `_rpc` | 通用方法通道：暴露**所有 `webui.Api` 公开方法**（`_` 开头与 `pick_dir/pick_file/pick_files` 除外，白名单逻辑 `_rpc_method_list` :422），`{result}` / `{error}` 包装 |

媒体库列表经 `/api/rpc` 的可用方法（均在 `webui.py`）：

| method（rpc） | 位置 | 说明 |
|---|---|---|
| `lib_list(flt_json)` | `webui.py:12534` | 筛选+分页列表。**`flt["root_ids"]` 会被服务端用配置的媒体根强制覆盖**（前端不能自行放宽范围）；返回 `{ok, items, total, offset, limit, facets, facets_skipped}`（JSON 字符串），items 已过 `_lib_enrich`（:12402，补 `thumb` bool、`url_local`、`url_http`）；`with_facets=0` 跳过分面 |
| `lib_detail(item_id)` | `webui.py:12566` | 详情 + 800 边长 `preview`（base64 dataURL）+ `exists` |
| `lib_get_thumbs(paths_json, size=320)` | `webui.py:12972` | 批量缩略图 `{path: dataURL\|""}`，**单次 40 路径上限** |
| `lib_scan` / `lib_scan_state` / `lib_set_star` / `lib_set_tags` 等 | `webui.py:12430+` | 写操作面（P2 不需要） |

**P2 决策输入**：插件走 `POST /api/rpc {"method":"lib_list","args":["<flt JSON 串>"]}` 即可拿到列表，不必新增桥层路由；若要 <img> 直连缩略图 URL（体验对齐参考图库），需要桌面端新增二进制缩略端点（新工作量，二期再议）。

#### 3.5.2 `media_library.list_items(flt)` 参数形态（代码核实）

- `list_items` 层键（`media_library.py:851`）：`limit`（默认 200 / 硬上限 500，`PAGE_SIZE_DEFAULT`/`PAGE_SIZE_MAX`）、`offset`、`sort`（白名单 `SORT_SQL`：`time_desc`/`time_asc`/`name_asc`/`size_desc`/`added_desc`，默认 `time_desc`）、`group_by`（`GROUP_KEYS`：`""`/`date`/`checkpoint`/`dir`）。
- `_build_where` 支持的键（`media_library.py:880`，逐字）：`root_ids`、`kind`（仅 `"image"`/`"video"`）、`checkpoints`、`loras`（`loras_json` LIKE）、`samplers`、`schedulers`、`sizes`（`"宽x高"`，正则 `\d+x\d+`）、`duration_min`、`duration_max`、`dirs`（posix 相对目录，`""`=根目录）、`tag_ids`、`collection_ids`、`starred`、`no_meta`、`q`（FTS MATCH，多词 AND；异常降级 LIKE）。跨维度 AND、同维度 OR。
- **命名注意**：没有 `type`/`root`/`tag` 键——类型维度叫 `kind`，根维度叫 `root_ids`（且会被 `lib_list` 覆盖），标签维度叫 `tag_ids`（数值 id，不是标签名）。
- 返回行字段（`_item_dict`，`media_library.py:975`）：`id, path, relpath, dir_path, filename, kind, ext, size, mtime, added_at, checkpoint, loras`（由 `loras_json` 解析）`, width, height, duration, seed, steps, cfg, sampler, scheduler, fps, has_meta, meta_source, starred, missing_since, tags`（`[{id,name,color}]`）`, snippet`（prompt 前 120 字，`SNIPPET_LEN`）；带 `group_by` 时多一个 `group`。
- 库表全列 `_ITEM_COLUMNS`（`media_library.py:204`）另含 `root_id, models_json, negative, search_text, has_poster, extra_json`（不出现在 `_item_dict` 输出里）。

#### 3.5.3 缩略图能力

- **`media_library.py` / `path_util.py` 里没有缩略函数**。`path_util.py` 是局域网路径工具（`norm_root`/`is_within`/`is_remote_path`/`check_reachable`）——「path_util 缩略双缓存」的记忆在本仓库不成立，实际缩略设施全在 webui 侧：
  - `posix_compat.thumb_cache_dir()`（`posix_compat.py:99`）：Windows = `%LOCALAPPDATA%\CivitaiFreeToolWeb\thumb_cache`，非 Windows = `~/.local/share/CivitaiFreeToolWeb/thumb_cache`；
  - `webui.Api._cover_thumb(p, cover, size, seq, thumb_dir)`（`webui.py:9013`）：内存 `_cover_cache`（4000 条）+ 磁盘 `sha1(abspath)_<mtime>_<size>.jpg` **双缓存**，JPEG 质量按尺寸 82/88/96；
  - 批量入口就是 `lib_get_thumbs`（经 rpc，base64 回传）；视频无缩略，只有海报缓存（`media_library.poster_path`，`media_library.py:234`；`lib_save_poster` 由前端 canvas 抓帧回写）。
- 有 HTTP 缩略端点的是**参考图库**（不同库）：`GET /api/reference/thumbnail?imageId=&w=`（`webui.py:5550` → `reference_library.thumbnail`，`reference_library.py:703`）：`.thumbs/<imageId>_<w>.jpg` 原子落盘，`w` 默认 512、上下限 64–1024（`THUMB_SIZE_MIN/MAX/DEFAULT`，:38），缓存总量上限 300MB（`THUMB_CACHE_MAX_BYTES`），桥层按 `{"body": bytes}` 直写二进制（`browser_bridge.py:2096`）。参数名是 camelCase `imageId`（cft-image-picker 已实测可用）。

#### 3.5.4 reference_save 契约（P3 输入）

- HTTP 形态：`POST /api/reference/save`（`browser_bridge.py:2039` 分发表 → `_reference` 分发 :2058）。**JSON body，不是 multipart**；body 上限 65536 字节（`browser_bridge.py:2086`），整个 `/api/reference/*` 家族共用这一条分发链。
- 必填/可选字段（`webui.Api.reference_save(self, body)`，`webui.py:5414`）：
  - `imageId`：**必填**，`reference_library.parse_image_ref` 接受数字 / 裸 id / `?imageId=` 链接（`reference_library.py:151`）。**不是图片字节，也不是 url**——它以 C 站 imageId 为中心：`_reference_fetch_meta(image_id)` 拉元数据 → `originalUrl`（可选，缺省用元数据 url）下载原图；
  - `collection`（可选，缺省落「未分类」，`sanitize_name` 清洗）、`pageUrl`（可选，进 `extra_json`）。
- 幂等：同 imageId 已入库直接 `{ok:true, already:true, path, collection, hasMeta}`，不重复下载；进程内按 imageId 加锁（`_reference_save_guard`）。
- 返回形状：成功 `{ok:true, path:<绝对路径>, collection:<名>, hasMeta:bool}`，无元数据时追加 `reason:"no_meta"`（只存图，`has_meta=0`）；失败 `{ok:false, reason:"bad_ref"}` 或 `{ok:false, msg:<中文原因>}`。
- 桌面端前端调用示例（`web/app.js:9239` `refImportOne`）：
  `refApi("/api/reference/save", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({imageId: id, collection: colName})})`，成功后读 `r.already / r.path / r.has_meta`；批量入口「导入弹层」每行一个 id/链接。
- **P3 结论：CftSaveToReference 要把本地生成图（ComfyUI `output/` 落盘文件）直接入库，当前实现做不到——`reference_save` 没有 localPath 分支，唯一入口是 C 站 imageId（拉元数据+下载原图）。需要桌面端新增 `localPath` 分支**：校验路径可读 → 按 `rel_path_for` 目标形状复制进参考图库 → 手工构造 sidecar（`build_sidecar` 的生成参数来源要换成本地元数据）→ `register` 入库（`has_meta` 取本地工作流元数据）。这一步是 P3 的桌面端前置工作。
- 已实测补充（cft-image-picker 代理确认）：`/api/reference/items` 经 `/api/rpc` 位置参 `"reference_items"` 可用；缩略图端点参数名 `imageId`（camelCase）。
- 2026-11-13 P2 实测复核（运行中的桌面端 47531）：`POST /api/rpc {"method":"lib_list","args":["<flt JSON 串>"]}` 返回 `{"result":"<内层 JSON 字符串>"}`，内层 `{ok, items, total, offset, limit, facets, facets_skipped}` 与 3.5.1 一致；`kind`/`with_facets` 键实测生效。媒体库 enrichment 字段以代码为准（`_item_dict` + `_lib_enrich`）：`path` 是**本地绝对路径**、`thumb` 是 **bool**（不是 URL）、`url_local`=file:///、`url_http`=/api/media；本机此刻未配置媒体根（roots 空、total 0），故选型 **preview 走插件本地直读 path 缩略**（id→path 由列表页回填服务端缓存、miss 时 lib_detail 补），不经 `/api/media` 字节流。localPath 分支契约见 `docs/reference-library-contract.md` §5.1（v1.2）。

## 四、cft-lora-picker 还能完善什么（评估后收敛）

| 项 | 价值 | 判定 |
|---|---|---|
| CftSaveToReference：生成图一键入桌面端参考图库（SaveImage 后挂后置节点或前端按钮，走 `/api/reference/save`） | 打通「生成 → 收藏参考」闭环，与 image-picker 呼应 | **P3（image-picker 落地后做）** |
| AI 契约打通：桌面端 ai_tools 增「设置 CftLoraStack 的 loras_json」工具（桌面端→8188 写工作流） | AI 助手可直接配 LoRA | P2，需桌面端侧动工（契约 35 工具冻结中，需用户点头扩容） |
| 权重组合命名预设（loras_json 快照存 localStorage/桌面端） | 常用组合一键换 | 低优先，工作流保存已覆盖大半 |
| chips 悬停卡加 📂、搜索词高亮、apply 后自动摆位 | 打磨 | 顺手做，不单独立项 |

## 五、实施分期（确认后开工）

- **P1（核心）**：`cft-image-picker` 骨架 + CftLoadImage（快照直读）+ `/cftimg/*` 三路由 +
  参考图库接入 + 选择器（复用 v0.4 UI）+ 侧栏参数回流；验收 = MOSS 工作流用参考图库的图当 img2img 输入跑通一张。
- **P2**：媒体库接入（`src=media`）+ 侧栏「LoRA 塞进堆栈」联动 + AI 契约扩容讨论。
- **P3**：CftSaveToReference 生成入库闭环。
