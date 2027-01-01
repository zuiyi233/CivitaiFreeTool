# CFT 社区 Gallery 产物契约（供主项目适配器对接）

状态：v1 定案 · 2026-12-29（2027-01-02 补充本地补抓产物形态）· 产出方：CivitaiFreeTool（CFT）社区 Gallery 采集能力 · 消费方：主项目（统一图库）CFT 来源适配器

> 分工边界（2026-12-29 定案）：**CFT 只负责采集与产物包**——远端 agent、下载管线、`bundle.json` + manifest + sha256 + 来源字段、队列与 CLI、SSH 派发/拉取到交接目录；**统一资产模型、图库存储、索引去重、来源注册、多来源编排、提示词/分类/父系、API、前端与读性能层都在主项目**。CFT 不写统一图库，也不做跨来源去重。

配套文档：`docs/gallery-remote-server-plan.md`（服务器方案）· `docs/gallery-remote-server-context.md`（服务器端开发上下文）

---

## 1. 交接目录（主项目适配器的唯一入口）

CFT 桌面端通过 SSH 把远端节点（或本地管线）产出的产物包拉回本地**交接目录**，校验通过后原样落位：

```
<inbox>/
  <server_id>/<model_id>_<version_id>/
    bundle.json                    # 产物包清单（校验根）
    m<model_id>_v<version_id>_gallery.json
    m<model_id>_v<version_id>_gallery_001.jpg
    m<model_id>_v<version_id>_gallery_002.mp4
    ...
  _failed/<server_id>/<key>/...    # 传输/校验失败暂存（排查用，适配器忽略）
  _staging/...                     # 拉取中间目录（适配器忽略）
```

- 默认 `<inbox>` = `<CFT APP_DIR>/gallery_remote_inbox`；可在 CFT 配置 `gallery_remote_inbox_dir` 覆盖。
- `<server_id>` 由节点配置 `server_id` 决定（如 `srv-a`）；`<key>` = `<model_id>_<version_id>`（均为十进制正整数）。
- 适配器只扫描 `<inbox>/<server_id>/<key>/bundle.json`；**忽略 `_` 和 `.` 开头的目录**。
- 落位是原子的：CFT 先在 `_staging` 解包并校验，通过后才移动到 `<server_id>/<key>/`；校验失败进 `_failed/`，不会出现在正式目录。
- 服务器端数据只增不删；重复拉取幂等（CFT 侧按 `bundle_sha256` 游标跳过已同步包；远端包更新时重新拉取并整体替换目录）。

CFT 侧入口（桌面端 `/api/rpc`，脚本/主项目也可直接调用）：

| RPC | 说明 |
|---|---|
| `gallery_remote_status()` | 各节点状态（`running/current/pending/done/failed/disk_free_gb/paused_disk/last_error`）+ 交接目录摘要 |
| `gallery_remote_dispatch(tasks=None, paths=None, limit=0)` | 把 `(model_id, version_id)` 派发到远端队列（不传 `tasks` 则从本地未完整归档模型取） |
| `gallery_remote_pull(servers=None, limit=0)` | 拉取新产物到交接目录并按 `bundle.json` 逐文件校验 |

服务器端 CLI（SSH，零入站端口）：`cft-gallery submit --json -` / `status --json` / `artifacts --json [--verify]` / `cancel --json`。

### 1.1 本地补抓产物（模型同窝侧车）

桌面端本机「补抓社区 Gallery」/下载完成后归档不走远端包，直接把**同一份 manifest（`v=1`，含 §3 的全部来源字段）** 写到模型权重同窝，文件名用本地模型主干 `<trunk>`（= 模型文件名去掉扩展名）：

```
<模型同窝>/
  <trunk>_gallery.json              # 清单，结构同 §3（source/site_base/model_url/version_url/authors/items）
  <trunk>_gallery_001.jpg
  <trunk>_gallery_002.mp4
  ...
```

- 没有 `bundle.json`（非远端包）；`items[].file` 是本地文件名 `<trunk>_gallery_NNN.<ext>`，`model_id`/`version_id` 以 manifest 为准。
- 适配器消费建议：扫描模型根目录下的 `*_gallery.json`（跳过 `.tmp`/`.seg*`）；只取 `items[].status ∈ {downloaded, downscaled, exists, duplicate}` 且 `file` 实际存在的条目；去重键同样用 `civitai:image:<id>` / `civitai:media:<uuid>`；无 `bundle_sha256`，幂等可用 `(model_id, version_id, manifest.fetched_at, item.id, file size/mtime)`。
- 2027-01-02 本机现状：已落盘 1162 份本地清单、43,544 个媒体文件（约 191 GB），分布在 `D:\C站`、`D:\ComfyUI_Mie_2026_V8.0\ComfyUI\models`、`E:\loras`；剩余 543 个模型补抓中。
- 若主项目适配器只接受 §1 的交接目录包：CFT 需增加一个本地导出步骤，把 `<trunk>_gallery.json` + 媒体重命名为 `m<mid>_v<vid>_gallery_NNN.<ext>` 并生成 `bundle.json`（含 sha256）写入交接目录——待主项目确认最新契约后实现。

---

## 2. `bundle.json`（产物包契约，`contract_version = 1`）

```json
{
  "contract_version": 1,
  "source": "civitai-community-gallery",
  "server_id": "srv-a",
  "model_id": "100",
  "version_id": "200",
  "manifest": "m100_v200_gallery.json",
  "site_base": "https://civitai.com",
  "created_at": 1798549646.0,
  "files": [
    {"name": "m100_v200_gallery.json", "size": 1234, "sha256": "<64 hex>"},
    {"name": "m100_v200_gallery_001.jpg", "size": 56789, "sha256": "<64 hex>"}
  ]
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `contract_version` | int | 产物包契约版本，当前 `1`。缺省视为 0（旧版 0.1.0 产物）；`> 1` 或非整数必须拒收 |
| `source` | str | 固定 `"civitai-community-gallery"`（CFT 采集源标识） |
| `server_id` | str | 采集节点标识；本地直接归档的包为空串 |
| `model_id` / `version_id` | str | Civitai 模型/版本 ID（十进制数字字符串） |
| `manifest` | str | manifest 文件名，必须等于 `m<model_id>_v<version_id>_gallery.json` |
| `site_base` | str | 来源站点根（`https://civitai.com` 或 `https://civitai.red`） |
| `created_at` | float | 产物包构建时间（Unix 秒） |
| `files` | array | 包内全部文件（manifest 排第一，其余按名称排序）：`{name, size, sha256}`；`bundle.json` 自身不在 `files` 里 |

## 3. manifest（`m<mid>_v<vid>_gallery.json`，`v = 1`）

```json
{
  "v": 1,
  "source": "civitai",
  "site_base": "https://civitai.com",
  "model_id": "100",
  "version_id": "200",
  "model_url": "https://civitai.com/models/100",
  "version_url": "https://civitai.com/models/100?modelVersionId=200",
  "fetched_at": 1798549600.0,
  "procedure": "image.getInfinite",
  "sort": "Newest",
  "period": "AllTime",
  "browsing_level": 31,
  "top_authors": 20,
  "per_author": 10,
  "include_videos": true,
  "status": "ok",
  "error": "",
  "authors": ["author-a", "author-b"],
  "items": [
    {
      "id": 123456,
      "index": 1,
      "type": "image",
      "author": "author-a",
      "name": "example.jpg",
      "url": "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/<uuid>/original=true/example.jpg",
      "media_uuid": "<uuid>",
      "ext": "jpg",
      "width": 1024,
      "height": 1536,
      "nsfw_level": 1,
      "likes": 12,
      "hearts": 3,
      "comments": 0,
      "views": 100,
      "size": 56789,
      "duration": 0,
      "created_at": "2026-12-01T00:00:00.000Z",
      "post_id": 999,
      "page_url": "https://civitai.com/images/123456",
      "file": "m100_v200_gallery_001.jpg",
      "status": "downloaded",
      "error": ""
    }
  ]
}
```

### 3.1 顶层字段

| 字段 | 说明 |
|---|---|
| `v` | manifest 格式版本，当前 `1`（≠ 1 必须拒收） |
| `source` / `site_base` | 来源站点标识与站点根 |
| `model_id` / `version_id` | Civitai 模型/版本 ID（与 bundle、目录名一致） |
| `model_url` / `version_url` | 模型页 / 版本页链接（来源字段，便于回链） |
| `fetched_at` | 元数据抓取时间（Unix 秒） |
| `procedure` / `sort` / `period` / `browsing_level` | 抓取口径（`image.getInfinite`、排序、时段、NSFW 级别） |
| `top_authors` / `per_author` / `include_videos` | 本次采集口径（前 N 位作者 × 每人前 M 条，是否含视频） |
| `status` / `error` | `ok` 或错误码；非 `ok` 时通常没有产物包 |
| `authors` | 入选作者列表（顺序即作者优先级） |
| `items` | 条目数组；每条对应一个媒体文件或一个失败/跳过记录 |

### 3.2 `items[]` 条目字段（来源字段）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int/null | **Civitai image id**（主来源 ID，建议适配器去重键 `civitai:image:<id>`） |
| `media_uuid` | str | 媒体文件在 CDN 的 uuid（跨模型重复媒体兜底键 `civitai:media:<uuid>`） |
| `type` | str | `image` / `video` |
| `author` | str | 作者名（C 站用户名） |
| `name` | str | 原始文件名 |
| `url` | str | C 站静态 CDN 直链（`image.civitai.com`，仅作来源记录） |
| `ext` | str | 落盘扩展名 |
| `width` / `height` | int | 原始像素尺寸（未知为 0） |
| `nsfw_level` | int | C 站 NSFW 级别 |
| `likes` / `hearts` / `comments` / `views` | int | 全时段统计 |
| `size` | int | 媒体字节数（元数据声明；未知为 0） |
| `duration` | number | 视频时长（秒；图片为 0） |
| `created_at` | str | C 站发布时间（ISO 字符串） |
| `post_id` | int/null | C 站 post id |
| `page_url` | str | C 站图片/视频页面链接（来源页面） |
| `index` | int | 模型内序号（1 起），与文件名 `_gallery_NNN` 对应 |
| `file` | str | 包内媒体文件名（`m<mid>_v<vid>_gallery_NNN.<ext>`）；未落盘条目可能为空 |
| `status` | str | 见下表 |
| `error` | str | 失败原因（成功为空） |

`status` 枚举：

- 已落盘（`LANDED_STATUSES`，`items[].file` 存在且已计入 `bundle.files`）：`downloaded`（本次下载）、`downscaled`（原图超限改用显示档）、`exists`（本地已有）、`duplicate`（跨模型去重命中，硬链接/复制）。
- 未落盘：`failed`、`skipped`、`timeout`、`pending`。适配器**只为已落盘条目建资产**；未落盘条目可作为「采集不完整」状态记录，不要指向不存在的文件。

---

## 4. 适配器校验与映射步骤（建议实现）

1. **发现**：遍历 `<inbox>/<server_id>/<key>/bundle.json`（跳过 `_`/`.` 目录）。
2. **校验**（与 CFT `gallery_remote.verify_artifact` / `gallery_agent_store.verify_bundle` 同口径）：
   - `bundle.json` 为合法 JSON 对象；`contract_version` 缺省或 `== 1`（未知版本跳过并告警）；
   - `source == "civitai-community-gallery"`；`manifest == m<mid>_v<vid>_gallery.json`；
   - `files` 非空、无重复/非法文件名（仅 basename、无 `/` `\` `..`）；逐文件存在且 `size`、`sha256` 一致；
   - manifest 在 `files` 中；manifest `v == 1`，`model_id/version_id` 与 bundle 一致；
   - 目录里除 `bundle.json` 外不得有未列入 `files` 的文件。
3. **幂等**：以 `(server_id, model_id, version_id, bundle_sha256)` 作为包版本；同一 `bundle_sha256` 不重复入库；`bundle_sha256` 变化视为新版本包（可更新来源记录，已有统一资产按去重键保留）。
4. **映射为统一资产**（每条已落盘 item 一条；跨来源去重由主项目负责）：

   | 统一资产字段（建议） | 来源 |
   |---|---|
   | 来源注册 | `source = "civitai-community-gallery"`（或主项目内既有 Civitai 来源，按 `source` + `site_base` 区分） |
   | 来源条目 ID | `civitai:image:<item.id>`；无 `id` 时回退 `civitai:media:<item.media_uuid>` 或 `url` |
   | 父级 / 上下文 | `model_id`、`version_id`、`model_url`、`version_url`、`author` |
   | 来源页面 | `item.page_url` |
   | 媒体文件 | `<inbox>/<server_id>/<key>/<item.file>`（大小/哈希以 bundle 为准） |
   | 媒体类型/尺寸 | `item.type`、`item.ext`、`width/height`、`duration`、`size` |
   | 标签/分级 | `nsfw_level`、`author`、`likes/hearts/views/comments` |
   | 采集时间/节点 | `manifest.fetched_at`、`bundle.created_at`、`bundle.server_id` |
   | 采集口径 | `top_authors`、`per_author`、`include_videos`、`browsing_level` |
5. **不完整包**：若某包 `items` 中存在未落盘条目，仍可入库已落盘部分，但建议在来源记录上标记 `incomplete` / 失败条目数；重抓由 CFT 侧负责（CFT 重跑后 `bundle_sha256` 会变化，适配器可增量更新）。

---

## 5. 版本演进规则

- **只增字段、不改语义**：新增可选字段不升 `contract_version`；适配器必须忽略未知字段。
- **破坏性变更**（删字段/改含义/改文件名规则）：升 `contract_version`（bundle）与/或 `v`（manifest）；CFT 侧 `CONTRACT_VERSION` 在 `gallery_agent_store.py`，桌面拉取侧 `verify_artifact` 会拒绝未知版本。
- 适配器遇到未知 `contract_version`/`v` 时必须跳过该包并告警，不得部分解析。
- 服务器端 agent 版本见 `cft-gallery status --json` 的 `version`（当前 `0.2.0`）；与产物契约版本相互独立。

## 6. 安全约束

- 产物包内不含 API Key、代理地址或本地路径；日志/状态/错误信息脱敏。
- 文件名由 `gallery_archive.gallery_filename` 生成，只允许 `m<digits>_v<digits>_gallery_NNN.<ext>`；拉取解包拒绝路径穿越、链接与非常规 tar 条目。
- 只对 `image.civitai.com` 静态 CDN 走下载；来源页面链接只用于记录与回链。
- 服务器零公网入站端口；桌面端通过 SSH 密钥调用 CLI 与 `tar` 流拉取。
