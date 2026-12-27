# 浏览器标签页索引桥（Open model tabs index）

## 通用桥能力发现

`GET /api/health` 新增独立的 `bridge` 对象（与 `tab_cleanup` 分开）：

```json
{"protocol": 1, "features": ["download_evidence", "asset_audit", "asset_sync", "asset_state"], "app_version": "2.13.7"}
```

扩展可用它判断 `download_evidence` / `asset_audit` 是否可用；旧桌面端没有 `bridge` 对象时按旧版处理（允许尝试，失败后提示升级，不伪装成成功）。

## 目标

让本地 Agent / 脚本在**不模拟键鼠、不打开扩展弹窗**的前提下，查询已打开的 Civitai
模型页与图片/帖子页，并把找到的页面交给下载、归档或统一的关页流程。

一句话链路：

```
扩展 background（已有 tabs 权限）
  → POST /api/ext/tabs（模型页 + 图片/帖子页的标题/URL/ID）
  → 桌面桥内存索引（索引不落盘；下载账本/关闭队列单独持久化）
  → cft_browser_tabs / GET /api/ext/tabs
  → 下载、归档或 POST /api/ext/tabs/close（模型页与图片页共用同一关页指令）
  → 资产真相账本（asset_state.json）为“是否已下载”提供磁盘证明
```

## 非目标

- 不读取网页正文、Cookie、API Key、浏览器历史文件或非 Civitai 页面。
- 不新增下载器；下载仍走 `POST /api/download`（扩展 UI）或 `cft_download_model`（自动化面）。
- 不提供远程访问；索引只在 `127.0.0.1` 回环桥上。
- 不替代扩展已有的「批量标签页」UI；UI 仍然可用，桥只是给 Agent 增加一条只读数据面。

## 资产证明

`require_downloaded:true` 的关页不再只认媒体账本：图片/帖子先读 `tab_cleanup` 账本，
模型页与缺失的媒体记录读 `asset_state.json`（`GET /api/assets`）。只有
`verified / present_unverified / archived` 才算证明；任务表里的 error 不等于文件不存在，
也不会在没有磁盘/账本证明时放行关页。资产接口不向扩展返回本机绝对路径。

## 数据流与新鲜度

1. 扩展在 `tabs.onCreated / onUpdated / onRemoved / onMoved / onActivated` 后去抖 1.2s 汇总一次。
2. 扩展每分钟一次心跳推送（`chrome.alarms`），保证索引不会因为长时间无事件而过期。
3. 桌面桥把最后一次推送保存在内存；`GET /api/ext/tabs` 返回 `at / age_s / stale`。
   下载账本、关闭队列、审计与清理会话保存在数据目录的 `tab_cleanup.json`，跨桌面端重启保留。
4. `stale=true` 表示超过 150s 未收到推送：扩展可能被关闭、重载或桌面端刚启动。
   这不是“没有标签页”，Agent 必须把两种状态分开处理。

## 扩展 → 桥：POST /api/ext/tabs

只允许扩展来源（`chrome-extension://` / `moz-extension://`）或无 Origin 的本机调用；
普通网页来源 403。请求体上限 512KiB。`tabs` 仍是模型页；新增可选的 `media` 表承载
图片/帖子页，旧扩展不传 media 时行为完全不变。

```json
{
  "v": 1,
  "source": "chrome-extension",
  "ext_version": "2.10.0",
  "protocol": 2,
  "features": ["media", "media_ledger", "close", "close_queue", "audit", "sessions", "reopen", "safety"],
  "at": 1792700000000,
  "counts": {"tabs": 678, "civitai": 130, "models": 119, "media": 11,
             "images": 9, "posts": 2, "windows": 3, "discarded": 12},
  "tabs": [
    {
      "tabId": 123,
      "tabIds": [123, 124],
      "windowId": 45,
      "title": "Live Wallpaper Style",
      "url": "https://civitai.red/models/1264662/live-wallpaper-style?modelVersionId=3351608",
      "modelId": "1264662",
      "versionId": "3351608",
      "active": false,
      "pinned": false,
      "audible": false,
      "discarded": false,
      "copies": 2
    }
  ],
  "media": [
    {"tabId": 125, "tabIds": [125, 126], "windowId": 45, "title": "Image posted by A",
     "url": "https://civitai.red/images/150284184", "kind": "image",
     "imageId": "150284184", "postId": "", "audible": false, "discarded": false, "copies": 2},
    {"tabId": 127, "tabIds": [127], "windowId": 45, "title": "Post by B",
     "url": "https://civitai.com/posts/32690483", "kind": "post",
     "imageId": "", "postId": "32690483", "audible": false, "discarded": false, "copies": 1}
  ]
}
```

桥侧校验：

- host 只允许 `civitai.com / civitai.red`（含 `www.`）；
- path 只允许 `/models/<id>` 或 `/api/download/models/<id>`；
- 查询串只保留数字 `modelVersionId` / `fileId`，其余参数丢弃；
- 模型行与 media 行各自最多 2000 行；media 只接受 `/images/<id>`、`/posts/<id>` 两类根路径，
  查询串和锚点丢弃；标题去控制字符、限长 300；非法行丢弃并在响应里计数；
- 不写磁盘、不写日志正文；`ext_version` 只接受 32 字符内的版本形状，用于诊断版本不匹配。

响应：`{"ok":true,"received_at":...,"accepted":N,"media_accepted":N,"rejected":M,"bridge":{...}}`。
`bridge.protocol` / `bridge.features` 是新桌面端能力；旧桌面端没有该对象，扩展应显示升级提示。
开发态若桥被 `POST /api/ext/dev/reload` 置过标记，响应额外带 `dev_reload_at`；
扩展只在新时间戳时 `runtime.reload()`，详见 [extension-dev-mode.md](extension-dev-mode.md)。

### 新标签页待确认与收集模式

- 每次索引上报后，桥把新出现的模型 ID 交给待确认队列（`tab_pending.json`）：首次上报只建立基线，
  之后新出现的模型进入 `pending`，在模型目录页「新标签页待确认」卡片里由用户勾选下载或忽略；
  默认不自动下载。`tab_new_auto_download` 等设置可开启自动下载/自动关闭（默认关闭）。
- 扩展「收集模式」期间索引上报带 `"collecting": true`，桥跳过待确认观察（这些标签页由收集会话整体提交）。
- `POST /api/ext/tabs/collect`（仅扩展来源）：`{"urls": [...], "titles": {"<url 或 modelId>": "标题"}}`，
  最多 500 条；桥按新版本规则评估并入队，同时把这些模型标记为已见，不再进入待确认列表。
  响应含 `added / skipped / failed / items / msg`。

## 桥 → Agent：GET /api/ext/tabs

参数：

- `q`：大小写不敏感，按空白分词，所有词都需命中（标题 / URL / modelId / versionId / imageId / postId）；
- `limit`：1–200，默认 50；
- `include_discarded`：默认 false；
- `window_id`：可选，只看某个浏览器窗口；
- `active`：可选，只看当前激活标签页。

模型行仍在 `items`；图片/帖子行放在 `media`，`media_total` 给出过滤后的数量。`counts` 同时带
`media/images/posts`。关闭接口会把两份索引合并，不要求图片页伪造 modelId。

media 行会按 `tab_cleanup.json` 的下载账本补上：

| 字段 | 含义 |
|---|---|
| `downloaded` | 本机已有成功落盘记录 |
| `archived` | 记录来自归档完成（比单纯下载更强） |
| `cleanable` | `downloaded || archived`，可直接进清理会话 |
| `ledger_status` | `downloaded` / `archived` / `failed` / `missing` |

账本只回状态，不回本地绝对路径；路径与 SHA 留在桌面数据目录，供审计/排障。

响应：

```json
{
  "ok": true,
  "at": 1792700000000,
  "age_s": 3.2,
  "stale": false,
  "source": "chrome-extension",
  "ext_version": "2.10.0",
  "protocol": 2,
  "features": ["media", "media_ledger", "close", "close_queue", "audit", "sessions", "reopen", "safety"],
  "bridge": {"protocol": 2, "features": ["media", "media_ledger", "close", "close_queue", "audit", "sessions", "reopen", "safety"],
             "app_version": "2.13.7"},
  "counts": {"tabs": 678, "civitai": 130, "models": 119, "media": 1, "images": 1, "posts": 0,
             "windows": 3, "discarded": 12},
  "total": 119,
  "matched": 1,
  "media_total": 1,
  "media": [
    {"tabId": 125, "tabIds": [125, 126], "windowId": 45, "title": "Image posted by A",
     "url": "https://civitai.red/images/150284184", "kind": "image", "imageId": "150284184",
     "downloaded": true, "archived": true, "cleanable": true, "ledger_status": "archived"}
  ],
  "items": [
    {"tabId": 123, "windowId": 45, "title": "Live Wallpaper Style",
     "url": "https://civitai.red/models/1264662/live-wallpaper-style?modelVersionId=3351608",
     "modelId": "1264662", "versionId": "3351608",
     "active": false, "pinned": false, "discarded": false, "copies": 1}
  ]
}
```

扩展从未上报时：`ok=true, at=0, stale=true, total=0, items=[]`，并带
`hint` 提示“打开/重载扩展或确认桌面端在运行”，而不是报成“没有标签页”。

## 自动化工具

`cft_browser_tabs` 把 GET 的结果原样交给本机 Agent（只读、只回显索引）。


新增只读工具 `cft_browser_tabs`（core toolset）：

```json
{"name":"cft_browser_tabs","arguments":{"query":"wallpaper","limit":20}}
```

工具返回同样的索引结果，并在有命中时给出 `next_actions`：
`cft_download_model {url, wait:true, verify:true}`。

典型 Agent 流程：

1. `cft_browser_tabs {"query":"wallpaper"}` → 得到目标 URL/versionId；
2. `cft_download_model {"url":"...","wait":true,"verify":true}`；
3. `cft_list_tasks` / `cft_verify_model` 核对落盘与校验；
4. 需要清理时，用索引里的 tabId 调 `POST /api/ext/tabs/close`（先 dry-run，再 `confirm:true`），
   模型页与图片/帖子页同一套流程；只关已核对下载成功的页面。

## 媒体下载账本（POST /api/ext/media/ledger）

关闭页面的前提是“它真的已经落盘”。扩展在单图保存成功后把结果上报给桥；桥同时接受本机
Agent / 自动化调用，不读页面正文。

```json
{
  "items": [
    {"kind": "image", "id": "150284184", "url": "https://civitai.red/images/150284184",
     "title": "Image posted by A", "status": "downloaded",
     "path": "C:/CFT/archive/Images/civitai_image_150284184.jpg", "bytes": 123456,
     "sha256": "…", "source": "chrome-extension"}
  ]
}
```

- 只接受 `/images/<id>`、`/posts/<id>`；ID 必须与 URL 一致，查询串/锚点丢弃。
- `status` ∈ `downloaded / archived / failed / unknown`；重复记录合并，保留最强状态（archived 不被 downloaded 覆盖）。
- 一次最多 200 条；账本上限 5000 条，按 `at` LRU。
- 响应 `{ok, accepted, rejected, items:[{kind,id,status,downloaded,archived}], auto_close?}`。
- `POST /api/ext/media/status` 接受 `{items:[{kind,id}]}`（≤500），返回同样的只读状态，不联网。

## 关闭标签页（持久队列 + 清理会话）

下完一批模型或图片/视频后清理打开的页面是常态。桥提供一条**只按显式 tabId 关闭**的指令通道；
模型页与图片/帖子页共用同一条指令，媒体行带 `kind/imageId/postId`，不需要伪造 modelId。

扩展只能主动连桥（回环），桥没有反向通道，因此指令搭在索引上报的响应里：Agent 排指令 →
扩展下一次上报（≤1 分钟）时取走并执行 → 结果随下一次上报回传。

### POST /api/ext/tabs/close

```json
{ "tab_ids": [1144131501, 1144131502], "confirm": false,
  "require_downloaded": true, "include_copies": true,
  "idempotency_key": "batch-20261209", "label": "下载完成清理" }
```

| 规则 | 说明 |
|---|---|
| 名单 | `tab_ids` 必须是非空整数数组，上限 500；重复 id 去重 |
| 索引 | 只认**当前索引里确实存在**的 tabId；对不上的进 `refused`，绝不按标题/模型名猜 |
| 域名 | 该行 URL 必须仍是 `civitai.com` / `civitai.red`（含 `www`）；CDN 子域不算 |
| 下载证明 | `require_downloaded:true` 时，图片/帖子必须有账本 `downloaded/archived`；没有进 `not_downloaded` |
| 副本 | `include_copies:true` 时，同一页面上报的 `tabIds` 会一起进关闭名单 |
| 新鲜度 | 索引超过 150s 未上报 → `409`，先等扩展心跳，不允许拿旧快照关当前页面 |
| confirm | 必须是 JSON `true` 才入队；缺省/其他值一律 dry-run |
| 幂等 | 相同 `idempotency_key` 的 pending/sent/done 指令不会重复入队 |
| 体积 | 请求体上限 64 KiB，超出 `413` |

dry-run 响应：`{ok, dry_run:true, count, will_close:[{tabId,windowId,kind,modelId,imageId,postId,downloaded,archived,cleanable,title,url}], refused:[{tabId,reason}]}`。
入队响应：`{ok,dry_run:false,queued,command_id,queued_at,will_close,refused}`。
`refused.reason`：`bad_tab_id` / `not_in_index` / `not_civitai` / `not_downloaded`。

### 持久队列与审计

队列不再单槽：最多 50 条指令，按入队顺序逐条发送；桌面端重启后仍保留。
`state` ∈ `pending` / `sent` / `done` / `expired`：

- pending 600s 未被取走、sent 120s 未回执 → `expired`，进历史，不再迟到执行；
- 同一指令只发一次；`expired` 不会自动重试，调用方重新 dry-run 后再发；
- 结果回执 `{id, closed, skipped, failed, opened}`；`opened` 只用于重新打开指令；
- 最近 200 条历史与最近 200 个已关闭页面保留在 `tab_cleanup.json`。

`GET /api/ext/tabs/close?command_id=N` 返回指令状态；`GET /api/ext/tabs/history?limit=20`
返回关闭/重开审计列表。历史只保留 tabId、原因与时间，不保存页面正文。

### 清理会话（按窗口/类型/批次）

```json
{ "window_id": 45, "kinds": ["image", "post"], "confirm": false,
  "require_downloaded": true, "include_copies": true, "label": "窗口 45 清理" }
```

- 不传 `tab_ids` 时按 `window_id` / `kinds` 从当前索引选页面；默认只选图片/帖子。
- dry-run 返回同一张 `will_close/refused`；`confirm:true` 时创建持久会话，按 500 条分片入队。
- `GET /api/ext/tabs/cleanup?session_id=s1` 返回会话进度（total/closed/skipped/failed/state）；
  不传 session_id 返回最近会话列表。
- 会话与逐条 `close` 共用同一队列，所以扩展一次心跳仍只取一条分片。

### 关闭/重开策略与安全阀

`GET /api/ext/tabs/policy` 读策略；`POST /api/ext/tabs/policy` 只改白名单策略（走桌面 `save_config`）：

```json
{"auto_close": false, "grace_s": 30, "require_downloaded": true,
 "skip_pinned": true, "skip_active": true, "skip_audible": true, "keep_last_tab": true}
```

- `auto_close:true` 时，媒体账本记录成功后按 `grace_s` 延迟入队；默认关闭，不静默替用户关页。
- 扩展执行前逐个 `tabs.get` 复核 URL；再按策略跳过 pinned/active/audible/窗口最后一页。
- `force:true` 只跳过扩展侧安全阀，**不绕过** `require_downloaded` 账本闸。
- 对应 `user_config.json` 键：`tab_cleanup_auto_close`、`tab_cleanup_auto_close_grace_s`、
  `tab_cleanup_require_ledger`、`tab_cleanup_skip_pinned`、`tab_cleanup_skip_active`、
  `tab_cleanup_skip_audible`、`tab_cleanup_keep_last_tab`；默认自动关页关闭。
- 撤销：关闭成功会写入 `recent_closed`；`POST /api/ext/tabs/reopen` 可带
  `{"latest":true}` 或 `{"tab_ids":[...]}` 排入重开指令，扩展下一次心跳创建标签页。

### 扩展侧执行

`lib/tab-index.js` 只做纯解析（`parseCloseCommand` / `sanitizeCommandResult` / `isCivitaiSite`），
真正执行在 `background.js` 的 `maybeCloseTabs`：

1. 逐 tab 调 `chrome.tabs.get` 复核 URL 仍是 C 站站点；
2. 安全阀通过才 `tabs.remove`；已关闭/非 C 站/置顶/激活/发声/最后一页/取消失败分别记原因；
3. 回执只带 tabId 与原因常量，不回传标题/URL。

## 能力协商与版本矩阵

| 扩展 / 桌面端 | 行为 |
|---|---|
| Chrome 2.8.7 / Firefox 1.9.3 + 桌面 2.13.7+ | 媒体页、账本、持久队列、会话、审计、安全阀、重开全部可用 |
| 新扩展 + 旧桌面（无 `bridge` 能力对象） | 索引仍可上报；弹层明确提示“桌面端过旧，缺少清理能力”，不把静默少字段当成成功 |
| 旧扩展 + 新桌面 | 旧载荷没有 `media/protocol`，桥按 v1 兼容处理；新端点仍可被本机 Agent 使用 |

`protocol` 当前为 2；新增能力只追加到 `features`，不复用旧名字。发版时若改变载荷形状，
必须同时 bump 扩展/桌面 patch 版本并把本表写进发布说明。

## 开发态重载

- `POST /api/ext/dev/reload`：只把 `reload_at` 置新；无 Origin 的本机工具或扩展来源可用。
- `GET /api/ext/dev/state`：返回 `reload_at / pushed_at / pending / extension`，不包含任何 URL。
- 扩展在下一次索引上报的响应里看到 `dev_reload_at` 后 `runtime.reload()`；已见时间戳存
  `storage.local`，不会因心跳循环重载。
- 完整用法与限制见 [extension-dev-mode.md](extension-dev-mode.md)（Chrome 2.7.0 起，扩展重载后由后台 `ping`
  探测再把自家内容脚本注回已匹配页面，不再必须手动刷新；Firefox 侧没有内容脚本）。

## 扩展状态上收（/api/ext/config 与 /api/ext/history）

桌面端是扩展状态的权威，浏览器侧 storage/IndexedDB 降级为缓存（起因与判据见
[ext-state-contract.md](ext-state-contract.md)）。CFT 2.10.2 / Chrome 扩展 2.8.2 起：

| 端点 | 谁能用 | 语义 |
|---|---|---|
| `GET /api/ext/config` | 来源白名单内均可读 | 回十个开关的钳制值 + `app_version`；扩展 SW 醒来拉一次，限流 10 分钟 |
| `POST /api/ext/config` | 仅浏览器扩展来源，≤8 KiB | `{patch:{…}}` 按键合并；非法值只废自己那一项并回 `warnings` |
| `POST /api/ext/history/append` | 仅浏览器扩展来源，≤16 KiB | 一条或一小批归档记录，`modelId@modelVersionId` 幂等、新 `archiveTime` 胜 |
| `GET /api/ext/history?limit=` | 来源白名单内均可读 | `limit` 默认 500、上限 2000；本地 IndexedDB 为空时扩展用它回填 |

- 权威落点：开关在 `user_config.json` 的 `ext_config`，历史在数据目录的 `ext_archive_history.json`，
  两者都进备份、恢复点自检与数据目录迁移清单。
- 扩展上报的字段先做形状收口：`modelId`/`modelVersionId` 缺一整条丢弃，字符串逐个截断并剥 NUL，
  未知字段不进历史文件——**不读也不收 Cookie、API Key、页面正文**。
- `fallbackDirPrefix` 由服务端校验（它会被拼进 `chrome.downloads` 的文件名）：禁路径分隔符、禁 `..`、
  禁以 `.` 开头、禁 Windows 保留设备名，非法回落默认值。
- 老桌面端（<2.10.2）这两个端点回 404：扩展整体退回上收前的行为（开关只用本地值、历史写归档根镜像），
  并写退避标记，不会每次探活重复打桥。

## 安全边界

- 数据最小化：只读 `tabs` 的 `title / url / id`；模型页与图片/帖子页分开索引；不读 DOM、Cookie、storage。
- 来源最小化：POST 只接受扩展来源；GET 只在本机回环，CORS 白名单沿用现有桥。
- 生命周期：索引只在内存，桌面端退出即清空；下载账本、关闭队列、审计与会话在
  `tab_cleanup.json`，随备份/数据目录迁移保留。
- 不改变现有权限模型：扩展已有的 `tabs` 权限是唯一新增数据来源；不需要 `<all_urls>` 或远程主机权限。
- 关闭图片页与模型页共用同一条白名单指令：tabId 必须在当前索引里，执行前还会复核仍是 C 站站点；
  图片/帖子还必须在下载账本里有成功记录（调用方可显式关闭该闸，但默认清理会话开启）。
- 不把 URL 写进日志；诊断只暴露数量与时间戳。
- 下载仍由桌面端校验 URL 并走现有 API Key / 代理 / 分流逻辑。

## 分阶段（P0 → P3）

- **P0 契约与桥**：`docs/browser-tabs-bridge.md`、`POST/GET /api/ext/tabs`、内存索引、来源/大小/URL 校验、桥测试。
- **P1 扩展上报**：Chrome/Firefox 共用 `lib/tab-index.js`，background 去抖 + 每分钟心跳推送，Node 纯逻辑测试；不改变现有批处理 UI。
- **P2 Agent 面与交付**：`cft_browser_tabs` 契约/执行器、OpenAPI/文档/CHANGELOG、完整回归、打包 EXE 与扩展原地重载说明、HTTP-only 真机验收。
- **P3 开发态**：索引带 `ext_version`；桥 dev 重载标记；扩展按新时间戳自重载；`scripts/dev_extension.py`
- **P4 清理可靠性**：媒体下载账本、持久幂等关闭队列、按窗口清理会话、审计、安全阀与重开；真扩展 E2E 覆盖协议/索引/关闭回执。
  提供 link/watch/reload/restore（详见 [extension-dev-mode.md](extension-dev-mode.md)）。

## English summary

The browser extension already enumerates Civitai model tabs for its batch UI. This
feature adds a read-only, loopback-only tab index: the extension pushes sanitized
model-tab metadata to the desktop bridge, and a new `cft_browser_tabs` automation
tool exposes search results to local agents. Downloads continue through the existing
`cft_download_model` / `POST /api/download` path. No page content, cookies, API keys,
non-Civitai tabs, or remote access are involved; the index lives in memory only.

Roadmap: P0 bridge contract and validation → P1 extension push + heartbeat + tests →
P2 automation tool, docs, full regression, packaged EXE and in-place extension reload →
P3 extension version diagnostics and a bridge-driven dev reload loop.


## 扩展日志（v15 批次 B）

`POST /api/ext/logs` 只接受浏览器扩展 Origin，body `{entries:[...]}`（最多 500 条）；
`GET /api/ext/logs?limit=200` 供支持包读取。两端都会脱敏 URL 查询串、Cookie/Authorization/Key、
用户目录；服务端按 `(t,lvl,mod,msg,err)` 去重并保留最近 500 条。日志不包含页面正文。
