# 扩展「模型下载状态」设计与契约（v1）

**English summary.** The desktop app becomes the single source of truth for “do I already have this
model version, is it downloading, and is there a newer same-base version?”. The Chrome/Firefox
extension queries a new local endpoint `POST /api/model/status` in batch, caches the answer in
`chrome.storage.local`, and uses it in four places: a page-level status chip on Civitai model pages,
per-tab toolbar badges, download-state badges/filters in the popup, and an explicit “download the
newer version” action. The desktop remains the only component that touches the library, update
cache and download queue; the extension never guesses local state, never reads cookies/API keys,
and never talks to any host other than the hard-coded `127.0.0.1:47531`.

## 1. 目标与非目标

### 目标

1. **记录已下载**：以桌面端为准，回答「这个模型/版本在本机有没有、在哪、是哪个版本」。
   来源合并模型库扫描、下载历史、活动任务队列，而不是只看扩展自己发过什么。
2. **读取页面状态**：插件读取当前浏览器实例里打开的 C 站模型页，给每一页标出
   已下载 / 有更新 / 下载中 / 未下载 / 已下载其他版本 / 状态未知。
3. **明显提示**：页面内胶囊、每标签工具栏徽章、弹层行徽章+筛选+汇总，三处一致。
4. **闭合动作**：已下载的行发送前明确提示；有更新的行可以一键把**新版**（而不是页面里的旧版）
   发给 CFT。

### 非目标（本版不做）

- 不把扩展变成第二个模型库：不写模型文件、不扫描硬盘、不缓存模型元数据之外的状态。
- 不在扩展里重新实现「更新判定」规则。更新只看桌面端 `model_updates.json` 的结果；
  没检查过就如实显示「更新状态未检查」，不猜「无更新」。
- 不做跨设备/账号同步；状态只存在本机扩展 storage 与桌面端进程。
- 不因为「已下载」静默阻止用户重下；只提示并让用户确认。

## 2. 状态词表

| state | 弹层/页面文案 | 工具栏徽章 | 含义 | 可信来源 |
|---|---|---|---|---|
| `downloaded` | ✓ 已下载 | `✓` 绿 | 请求的**这个版本**已在本机，且没有同底模新版 | 模型库扫描 或 已完成下载历史（文件仍在） |
| `update_available` | ⬆ 有更新 | `↑` 橙 | 请求的这个版本已在本机，桌面端更新缓存判定有同底模新版 | 模型库/历史 + `model_updates.json` |
| `downloading` | ⏳ 下载中 42% | `…` 蓝 | 队列里有这个版本（或该模型其他版本，`version_matched=false`）的活动任务 | `Downloader.tasks` |
| `other_version` | ✓ 已下载其他版本 | `◐` 灰 | 本机有这个模型的其他版本，但没有页面正在看的版本 | 模型库/历史 |
| `not_downloaded` | ↓ 未下载 | `↓` 灰 | 模型库已扫描完成，且库/历史/任务都没有命中 | 三者全空 + `library.ready=true` |
| `paid_permanent` | ¥ 永久买断 | `¥` 红 | 曾尝试下载，被付费闸拦下且判定为**永久买断**（不会自动解锁）——别再点进去了 | `model_dispositions.json`（付费闸留痕） |
| `early_access` | EA 未解锁 | `E` 橙 | 同上，但为 **Early Access 限时**：详情给解锁时间，过期后自动回落为未下载 | `model_dispositions.json` + `deadline` |
| `unknown` | ? 状态未知 | `?` 灰 | 无法判定：桌面端离线、库未扫描、缺模型/版本 ID、扫描根不可达 | 扩展层/接口 `reason` |

**诚实口径**

- 桌面端离线 ≠ 未下载。扩展保留最后一次缓存状态并标「离线缓存 · 检查于 HH:MM」。
- 模型库未扫描完成 ≠ 未下载。此时没有正面命中返回 `unknown`，有历史/任务命中照常返回正面状态。
- `update` 为 `null` 只表示「没有这条更新记录」，不等于「已是最新」。只有
  `updates.checked_at > 0` 且该模型有记录时才能显示「已是最新」。
- `other_base`（最新版换了底模）不算更新，和桌面端既有规则一致；只在详情里说明。
- 处置标记只在「本机没有」时说话：文件后来真下载下来了，`downloaded` 等正面状态优先；条目仍带 `disposition` 字段供详情展示。EA 到了解锁时间（桌面与扩展双侧判定）自动降级为未下载。标记键先精确版本后模型：永久买断按 C 站规则是模型级购买，桌面端双写两个键。

## 3. 桌面端数据源与优先级

| 来源 | 字段 | 用途 | 备注 |
|---|---|---|---|
| `Api.model_rows`（模型库扫描） | `path/modelId/verId/ver/base/info` | 精确版本命中、其他版本、本地路径 | 只在配置的模型根内；`verId` 缺失时读 `info.versionId` / `info.version.id` |
| `Downloader.tasks` | `info.model_id/version_id/status/progress` | 下载中 | 仅 pending/downloading/retrying/paused |
| `Downloader.history` | `status=done`、`file_path` | 文件已移出模型库根、或改过名时的历史命中 | 本版给历史行补 `model_id/version_id/model_url`；旧行从 `history_assets/<id>.json` 快照回填 |
| `model_updates.json` | `items[path].has_update/latest_version/...` | 有更新 | 按 `(model_id, local_version)` 建索引；不重新联网判定 |
| `mm_scan_state` / `_models_roots` | `running/msg/roots` | `library.ready/scanning` | 未就绪时缺席不判“未下载” |
| `model_dispositions.json` | `kind/deadline/name/at` | `paid_permanent/early_access` 状态覆盖与详情 | 付费闸（`_note_paid_skipped`）写入；文件只在「未下载/未知」时覆盖状态 |

**状态优先级**（从高到低）

1. 该版本有活动任务 → `downloading`（`version_matched=true`）。
2. 该版本在模型库/历史中且文件存在：
   - 更新记录 `has_update=true` → `update_available`
   - 否则 → `downloaded`
3. 该模型有其他活动任务 → `downloading`（`version_matched=false`）。
4. 该模型有其他本地版本 → `other_version`。
5. 缺失且 `library.ready=false` → `unknown`。
6. → `not_downloaded`。

> 历史状态为 `done` 但 `file_path` 已不存在：不算已下载，附 `history.file_exists=false` 与
> `reason`，让界面能说「有下载历史，但文件已不在」。

> **与 modelspec 注入的关系（`modelspec_inject`，默认关）**：往 safetensors 头写元数据会改变文件
> SHA256。历史行的 `expected_sha256` 仍是 C 站那份（校验发生在注入之前，`actual_sha256` 也是注入前的
> 实算值），所以本接口的身份判定与扩展端 `example.json` 里的 `fileInfo.hashes` 一样**不受影响**；
> 受影响的是**事后重算**的内容哈希索引——`model_integrity` 认头部的 `modelspec.original_sha256` 锚，
> 报 `sha256_modelspec_annotated`（info）而不是「文件损坏」。扩展侧不需要为此改任何逻辑，
> 但如果将来要把「盘上实算哈希」回传给状态接口做内容命中，必须带上这枚锚，否则已注入的模型会集体
> 掉成 `not_downloaded`。见 `docs/example-media-flatten-contract.md` §5。

## 4. 桥接口 `POST /api/model/status`

随 CFT **v2.7.0** 提供。更旧的桌面端没有这个路由，扩展会显示「桌面端版本过旧」并继续允许普通发送，不会把 404 当成“未下载”。

- 只注册给本机扩展/本机页面；CORS 与现有 `/api/*` 相同（`chrome-extension://`、`moz-extension://`、
  `127.0.0.1/localhost`、`file://`/`null`）。不新增鉴权，也不暴露到公网。
- 请求体上限 64KB；`items` 最多 500 项，超出 400。
- 不联网、不触发 Civitai API；只读进程内缓存与本地文件存在性。模型库未扫描时最多触发一次
  后台 `scan_models()`（60 秒节流），并如实返回 `library.scanning=true`。

请求：

```json
{
  "items": [
    {"model_id": "101", "version_id": "1001", "url": "https://civitai.red/models/101"},
    {"model_id": "202"}
  ],
  "include_updates": true
}
```

- `model_id` / `version_id` 接受数字或数字字符串；`url` 可选，服务端按
  `/models/<mid>`、`?modelVersionId=<vid>`、`/api/download/models/<vid>` 回退解析。
- 两项 ID 都缺 → 该条 `state=unknown, reason="缺少模型 ID"`，不影响其他条目。

响应（节选）：

```json
{
  "ok": true,
  "generated_at": 1760000000,
  "library": {
    "ready": true, "scanning": false, "count": 42,
    "roots": [{"path": "D:\\C站", "status": "ok", "error": ""}]
  },
  "updates": {"checked_at": 1760000000, "available": true, "records": 12},
  "items": [
    {
      "model_id": "101", "version_id": "1001",
      "state": "update_available", "version_matched": true,
      "local": {
        "source": "library", "version_id": "1001", "version_name": "v1.0",
        "model_name": "Alpha LoRA", "base_model": "SDXL",
        "path": "D:\\C站\\loras\\alpha\\alpha.safetensors",
        "paths": ["D:\\C站\\loras\\alpha\\alpha.safetensors"],
        "file_count": 1, "size": 153600000, "exists": true
      },
      "local_versions": [
        {"version_id": "1001", "version_name": "v1.0", "source": "library",
         "path": "D:\\C站\\loras\\alpha\\alpha.safetensors", "exists": true}
      ],
      "download": null,
      "history": null,
      "update": {
        "known": true, "has_update": true, "other_base": false, "unknown_local": false,
        "local_version": "1001", "local_name": "v1.0",
        "latest_version": "1002", "latest_name": "v1.2",
        "latest_url": "https://civitai.red/models/101?modelVersionId=1002",
        "behind": 1, "checked_at": 1760000000,
        "newer": [{"id": "1002", "name": "v1.2", "date": "2026-10-01",
                   "url": "https://civitai.red/models/101?modelVersionId=1002"}]
      },
      "reason": ""
    }
  ]
}
```

补充字段：

- `download`: `{status, progress, task_id, filename, dest_dir, version_matched, task_count}`。
- `history`: `{task_id, finished_at, file_path, file_exists}`。
- `update` 为 `null` 时：该条没有更新记录；界面用 `updates.checked_at` 决定说
  「还没在 CFT 里检查更新」还是「已检查，但没有这个模型的记录」。
- `library.ready=false` 且没有正面命中：`state=unknown`，`reason` 说明是扫描中/未配置根/根不可达。

错误：400（JSON/参数非法、超 500 项）、500（`状态服务未就绪`）、200 + 逐条 `unknown`（可预期缺数据）。

## 5. 扩展架构

```
chrome-extension/
  lib/model-status.js        # 纯逻辑：归一化/标签/徽章/汇总/缓存合并/请求项构造（新增）
  background.js              # 查询桥、缓存、提交即标下载中、每标签徽章（改）
  content/model-page.js      # 页面状态胶囊 + 刷新（改）
  content/content.css        # 胶囊样式（改）
  popup.html/.js/.css        # 行徽章、筛选、汇总、只选未下载、下载新版（改）
```

### 5.1 storage

`chrome.storage.local` key：`cftModelStatusV1`

```json
{
  "version": 1, "savedAt": 1760000000,
  "entries": {
    "version:1001": {
      "key": "version:1001", "modelId": "101", "versionId": "1001",
      "state": "downloaded", "checkedAt": 1760000000, "seenAt": 1760000000,
      "seenUrls": ["https://civitai.red/models/101?modelVersionId=1001"],
      "local": {}, "local_versions": [], "download": null, "history": null, "update": null,
      "reason": "", "offline": false
    }
  }
}
```

- 同一模型/版本只有一个 key；有版本用 `version:<vid>`，没有版本用 `model:<mid>`。
- 最多 1000 条，按 `seenAt` LRU；`seenUrls` 最多 5 条（记录“哪些页面看过这个模型”，仅本地）。
- `state=downloading` 的缓存 2 分钟内有效，其余 5 分钟；超时仍显示，但加「状态可能过期」。
- 离线失败**不清空**缓存，只把 `offline=true` 写回本次返回。

### 5.2 消息

| from → to | type | payload → 响应 |
|---|---|---|
| popup/content → bg | `modelStatusQuery` | `{items:[{modelId,versionId,url,tabId?,key?}], refresh:true\|false\|'auto'}` → `{ok, items, cacheAt, offline, library, updates, error}` |
| popup/content → bg | `modelStatusCache` | `{keys?}` → `{ok, at, entries}`（只读，不发网络） |
| bg → content | `modelStatusPush` | `{entry}`（后台刷新后即时更新页面胶囊） |

- `refresh=true` 强制打桥；`false` 只读缓存；`'auto'`（默认）在缓存缺失/过期时打桥。
- bg 对同一批请求做 1.5 秒内的合并，避免 popup 与多个页面同时刷新打爆本机桥。
- `items` 里的 `tabId` 用于设置该标签徽章；content 消息缺省用 `sender.tab.id`。

### 5.3 工具栏徽章

- `chrome.action.setBadgeText({tabId, text})`：`✓`（绿）/`↑`（橙）/`…`（蓝）/`◐`、`↓`（灰）/`?`（灰）。
- `setTitle({tabId})` 写完整解释（本地版本、最新版本、路径、检查时间）。
- **不覆盖批量归档进度**：`archiveBatchStart` 成功后清空各标签状态徽章并挂起状态徽章；
  批量状态变为非 running 后从缓存重新挂。
- `tabs.onUpdated`：URL 变成/离开 C 站模型页时，从缓存补/清徽章（不发网络）。
- `runtime.onStartup`：枚举所有模型标签，从缓存补徽章。
- **免点击（2.7.0 起，2.8.8 降耗）**：`runtime.onStartup` / `runtime.onInstalled` / `cft-status-heartbeat`（2 分钟）
  三处触发 `refreshOpenTabsStatus()`，后台自己把已打开的模型页按需批量查一轮（一轮 ≤60 个未休眠标签，
  同一批 1.5 秒内合并成一次请求）。2.8.8 起按 TTL 只查过期/缺失模型、同模型多标签去重后一次请求，
  结果合并写回 `cftModelStatusV1`（storage 变更通知各页面），只给状态被更新的标签页重设徽章和推送；
  缓存全部新鲜时心跳零请求、零广播。Firefox 1.8.0 同一套逻辑，只有徽章这一层。
  设计见 [extension-status-autoshow.md](extension-status-autoshow.md)。
- **降级不覆盖已知状态**：桥没连着（或桌面端太旧）时，徽章继续用缓存里那一版结论并打 `offline` 标记，
  不塌成 `?`；只有"从来没查过"才是空徽章。状态请求发的是清洗过的 URL，不是标签页原始地址。
- 提交成功（popup 批量发送、归档 `sendModelToSoftware`）立即写一条
  `state=downloading, download.status=pending`，让用户在 CFT 解析前就看到反馈。

### 5.4 页面胶囊（`/models/*`）

位置：右下角归档按钮正上方（`bottom:68px; right:16px`），与按钮同宽视觉体系，不遮挡站点内容。

| 状态 | 文案 | 点击 |
|---|---|---|
| downloaded | `✓ 已下载 · v1.0` | 强制刷新 |
| update_available | `⬆ 有更新 · v1.0 → v1.2` | 强制刷新；title 提示去弹层「下载新版」 |
| downloading | `⏳ 下载中 42%` | 强制刷新 |
| other_version | `✓ 已下载其他版本 · 2 个` | 强制刷新 |
| not_downloaded | `↓ 未下载` | 强制刷新 |
| unknown 离线 | `? 离线 · 上次 ✓ 已下载` | 强制刷新 |
| unknown 无 ID | `? 未识别模型 ID` | 无 |

- 页面加载时先读缓存立即渲染；缓存过期才联网。
- SPA 路由切换后重挂并重新查询；版本 ID 先从 URL，再从下载链接/评价链接/代码块提取，
  仍取不到就按模型级查询。
- `archiveDone` 成功后 1 秒强制刷新。
- `chrome.storage.onChanged` 监听到 `cftModelStatusV1` 变化时，用缓存更新胶囊（不联网）；
  2.8.8 起 80ms 合并写入，隐藏标签页跳过 DOM 读取，切回前台由 `visibilitychange` 补查。
- 2.8.8 起隐藏模型页停止 5s/15s 定时器与 body 观察者，后台补注/推送在隐藏页不写 DOM。

### 5.4.1 列表页 / 图片页状态徽章（Chrome 2.8.8）

- `/models` 与 `/search/models` 列表卡片、个人主页模型列表（`/user/<名字>` 与 `/user/<名字>/models`，排除 `/user/account` 等保留路径）及 `/images/*`、`/posts/*` 的模型链接贴 `✓/↑/…/◐/↓`；状态未知不贴，
  查询带 `badge:false` 不覆盖工具栏徽章；底部居中状态条汇总并支持「重查」「发送未下载」。`/search/models`
  搜索页与 `/models` 共用同一套列表工作台（弹层也把它当成列表页显示聚合卡）；实测两类列表卡片目前都没有
  作者链接，徽章走卡片内绝对定位兜底（内联分支保留给带可读作者链接的卡片）；搜索词/筛选只改查询串时路由签名
  （pathname + search）变化会补一轮重扫。搜索页链接带 `modelVersionId`（版本键），本机装的是同模型其他版本时
  返回 `other_version`：底栏单列「其他版本」计数与筛选，`downloading` / `paid_permanent` / `early_access` 只在提示里
  报数，都不再算作“状态未知”；卡片节点被复用给另一模型时按“卡里是否还有该模型链接”清掉陈旧徽章。个人主页模型列表
  （作者链接落点是裸 `/user/<名字>`，默认就展示模型卡片；`/user/<名字>/models` 是同一列表）卡片链接不带 `modelVersionId`
  （按 `model:` 键查状态），同样无作者链接、只有 `aria-label`；SPA 切到 `/user/<名字>/images` 等其他标签页会撤掉筛选条与徽章，切回恢复。
- 卡片识别：优先取 `[data-card-hover]` 的圆角卡片外框，并限制为单卡链接数；一张卡只留一枚。
- 徽章位置：作者行可见时贴作者名右侧；作者行隐藏/被裁切/放不下时退回卡片顶部居中绝对定位。
- 视口闸门：IntersectionObserver 正常时视口外不读几何；IO 超过 400ms 未回报（内滚动/虚拟列表/节流）时
  在滚动停下后做一次几何审计兜底；隐藏标签页停止路径定时器与扫描。

### 5.4.2 列表工作台与共享试跑状态（Chrome 2.9.0）

- **共享试跑标记**：桌面端新增 `model_trial_marks.json`（`model_trials.py`）与
  `POST /api/model/trial`（仅扩展 Origin 可写，路径只允许模型库/已完成下载历史，已标记路径允许取消）。
  `/api/model/status` 条目新增 `downloaded_at`、`downloaded_src`、`trial{done,marked_at,pending,recent}`、
  `local.model_type`、`local.trained_words`。桌面资源库首次启动会把旧 `localStorage` 镜像合并导入后端，
  窗口重新聚焦/可见时 4 秒节流回读共享标记；保存进行中不拉取旧快照，保存失败仍显式回滚并提示。
- **今日下载 / 待测**：列表底部筛选条新增「今日下载」「待测」计数与过滤；卡片徽章追加小标签
  （今日 / 待测 / 已测，可组合「今日·待测」）；popup 与侧栏顶部汇总、弹层列表页卡片同步显示。
  隐藏标签页的 `storage.onChanged` 始终刷新内存缓存，仅跳过 DOM 扫描。
- **徽章快捷面板**：点击卡片徽章（或键盘 Enter/Space）弹出单例面板，展示状态、本地版本/类型/底模、
  大小、路径、下载时间、试跑状态；动作含打开目录（`revealPath`）、复制触发词（`local.trained_words`）、
  下载新版（`update.latest_url`）、标记已测/改回待测（`modelTrialSet` 写回共享状态并同步本页徽章/筛选）。
- **多选提交篮子**：列表页卡片左上角提供勾选框，选择保存在 `sessionStorage`（按 pathname 区分），
  底部状态条显示「提交所选 (N)」「清空」；提交前展示确认预检（总数、状态分布、已知大小、类型与前 8 项标题），
  确认后经 `cft-batch-start` 一次提交（上限 500）。原有「发送未下载」保持无确认行为。
- **站点自检与诊断**：列表脚本记录链接/卡片/徽章/近视口已知数；当链接≥4 但只识别出 ≤1 张卡片（`drift`）
  或附近有已知状态却 0 枚徽章（`no-badges`）时，底栏显示「适配异常 · 复制诊断」按钮（仅异常时显示）。
  `pageHealth` 附带 `site` 字段；popup/sidepanel 新增「扩展诊断」折叠区，可一键复制版本、页面脚本就绪、
  站点自检、状态缓存、最近心跳与错误摘要（不含 Cookie / API Key / 页面正文）。后台新增 `extDiagnostics` 只读消息。
- 修正：`#cft-selection-bar button[hidden]` 此前会被作者样式 `display:inline-flex` 覆盖，现已显式隐藏。

### 5.4.3 第二批：HUD / 自动收尾 / 版本矩阵与离线徽章修复（Chrome 2.10.0）

- **离线徽章修复**：`lib/model-status.js` 的 `mergeCache` 在后台离线/失败时不再写入 `unknown` 占位，保留上次真实状态并标记 `offline`；`isStale` 对离线条目恒为 `true`，桌面恢复后自动重查；离线 TTL 30 秒仅用于保留缓存。`list-status.js` 在离线扫描时把页面已有缓存条目统一标 `offline` 并以虚线显示，未缓存卡片不贴徽章；底栏增加离线提示 chip 与 10s→60s 指数退避重试，恢复在线后自动重查。
- **常驻队列 HUD**：新增 `content/queue-hud.js`（manifest 两处 content_scripts 均注入，无新增权限）。在 C 站页面底部显示可折叠 `#cft-queue-hud`：在线/离线、活动数、平均进度、前 6 个任务的速度/大小/更新时间、统计信息及「打开 CFT」「刷新」按钮。后台新增 `handleQueueHudQuery`（1.5 秒合并缓存 `get_tasks`，最多 20 个非终态任务）与 `handleOpenCft`（优先聚焦已有 CFT 页面含 `/index.html` 与 hash，否则新开 47531 根地址）。隐藏页初始化时直接 return（零 DOM 零轮询），可见后注入、隐藏时停表、切回前台补查；单次请求 6 秒超时兜底。折叠状态记忆在 `cftQueueHudCollapsedV1`。
- **下载完成后自动收尾（默认关闭）**：后台新增本地偏好 `cftAutoFinalizeV1`（默认 `{enabled:false, model:true, media:true, graceMs:3000}`）、待执行 `cftFinalizePendingV1`、最近结果 `cftLastFinalizeV1`、触发键 `cftFinalizeTriggersV1`（`key+phase+task_id` 去重，最多 100）与媒体原策略 `cftFinalizeMediaPrevV1`。`notifyTaskDone` 在通知之前排程模型收尾，仅 `done/library` 触发；到期 `finalizeModelTabs` 只匹配 `/models/<id>` 且已知版本时必须同 `modelVersionId`（无版本号页面不动），安全阀依次跳过 pinned/audible/active/窗口最后一页，关页后写最近记录并延迟推送标签页索引；绝不操作 `/api/download/...`。媒体页通过 `POST /api/ext/tabs/policy {auto_close:true}` 开启，先 GET 记录原策略，关闭或出错时恢复/重试；离线失败保留原值并由弹层在线重开时补恢复。`popup/sidepanel` 任务面板新增自动收尾开关与状态行（显示已开启/已关闭/等待收尾/最近收尾/媒体同步失败/待恢复/恢复失败）。
- **详情页版本矩阵**：`content/model-page.js` 新增 `#cft-version-matrix`，读取 `location.origin + '/api/v1/models/<id>'`（10 秒超时、内存缓存 30 分钟、最多 50 版本），解析底模/大小/训练词并显示各版本状态徽章（含今日/待测）、底模、大小、版本 ID，当前版本高亮；支持下载/下载新版（`cft-batch-start`）、打开目录（`revealPath`）、切换当前版本链接与重查（清 API 缓存并强制刷新状态）。接口失败时回退页面 DOM 中的版本链接；状态查询与 API 错误分开显示，背景存储变更同步重绘但不重复请求。
- **关联修复**：`guard.js` 健康字段新增 `queueHud`；`popup.js` 自动收尾保存失败时回滚勾选，在线重新打开时补恢复媒体策略；弹层/后台通知载荷补齐 `modelId/versionId/url`。
- **测试**：`tests/test_model_status_background.cjs`（22 项：HUD 缓存/离线恢复/force、打开 CFT、finalize 默认关闭/开启/媒体先记后恢复/离线重试、模型安全阀、通知失败解耦与触发去重、离线缓存不写 unknown）、`tests/test_extension_second_batch_ui.cjs`（真 Chromium 5 组：HUD 隐藏零 DOM/折叠/离线恢复、版本矩阵 API 与回退、自动收尾开关与回滚、列表页离线徽章/恢复）、`tests/test_model_status_ui.cjs`（11 项，版本矩阵查询期望更新）。

### 5.5 弹层

- 行徽章：`✓ 已下载` / `⬆ 有更新` / `⏳ 下载中 42%` / `◐ 其他版本` / `↓ 未下载` / `? 未知`；
  small 行补充 `本地 v1.0` / `最新 v1.2`。
- 新筛选项「下载状态」：全部 / 已下载 / 有更新 / 下载中 / 已下载其他版本 / 未下载 / 未知。
- 汇总行：`下载状态：已下载 3 · 有更新 1 · 下载中 1 · 未下载 4 · 未知 2 · 检查于 12:34`
  或「未连接 CFT，显示上次缓存（不是“没有下载”）」。
- 操作：
  - 「只选未下载」：只选 `not_downloaded` 的行（`unknown` 不动）。
  - 「⬆ 下载选中项的新版（N）」：仅对选中有 `update.latest_url` 的行发送**新版 URL**。
  - 普通发送前若选中项含 `downloaded`（无更新）或 `update_available`，弹确认说明：
    前者会重下同一版本；后者普通发送仍会发页面里的旧版本，建议用「下载新版」。
    确认后照常发送，不静默改 URL、不静默跳过。
- 打开弹层：先渲染缓存，再对可见模型行批量 `modelStatusQuery`（auto），有 `library.scanning`
  或过期时最多重试 3 次（2.5s 间隔）。
- 「发送到 CFT 之后」轮询到终态（done/library/failed）后，触发一次状态刷新。

## 6. 隐私与安全

- 发往桌面端的只有：模型 ID、版本 ID、可选的页面 URL（已是扩展清洗过的无 token 形态）。
- **不发送** Cookie、API Key、浏览历史；不读取页面正文；C 站接口请求仍由现有归档通道按需发起。
- 扩展只连接硬编码 `http://127.0.0.1:47531`；桥仍只绑定 127.0.0.1，CORS 白名单不变。
- 状态缓存只存模型 ID/版本 ID/状态/本地路径展示文本/见过的页面 URL（最多 5 条），可在
  `chrome://extensions` 清除扩展存储时一并删除。
- 桌面端接口不返回 API Key、任务签名下载 URL；`latest_url` 是公开模型页 URL。

## 7. Firefox 范围

Firefox 版没有 content script / offscreen，本版只做弹层状态：
`lib/model-status.js` 与 Chrome 逐字节相同；popup 直接 `POST /api/model/status`，缓存同一 key，
提供行徽章、下载状态筛选、汇总、「只选未下载」与「下载新版」。不提供页面胶囊与工具栏徽章，
README 明确这条能力边界。

## 8. 验收与测试

- Python：`tests/test_model_status.py`（状态优先级/历史/更新/未扫描/URL 解析）、
  `test_browser_bridge.py`（端点/CORS/参数）、`test_download_history.py`（历史字段持久化）。
- JS：`chrome-extension/lib/model-status.test.cjs`（标签/汇总/缓存/过期）、
  `tests/test_model_status_background.cjs`（bg 在线/离线/旧桌面端/缓存消息/提交即标下载中）、
  `tests/test_model_status_ui.cjs`（真 Chromium：弹层徽章/筛选/只选未下载/新版发送 + content 胶囊/点击刷新/storage 推送/路由移除）、
  `tests/test_firefox_parity.cjs`（共享模块逐字节 + Firefox 弹层状态/离线缓存）、
  `tests/test_extension_list_workspace.cjs`（Chrome 2.9.0：今日/待测筛选、快捷面板、选择篮预检、站点自检与窄屏）、
  `tests/test_extension_second_batch_ui.cjs`（Chrome 2.10.0：队列 HUD、版本矩阵、自动收尾开关、列表离线徽章与恢复）、
  `tests/test_model_trials.py`（共享试跑持久化/导入/失败回滚/API 权限/桥 Origin 校验）、
  `tests/test_popup_integration.cjs` 与 `tests/test_extension_batch.cjs`（原有列表/发送/任务区不退化）。
- 手工/真浏览器：模型页胶囊可见不遮挡；popup 打开后 3 秒内出现状态；关闭 CFT 后显示离线缓存
  而不是“未下载”；有更新的行能发出 `modelVersionId=<新版本>`。

## 9. 后续方向（本版不做）

按价值/成本排序，供下一阶段选择：

1. **C 站列表页/图片页覆盖**：已在 2.8.7/2.8.8 实现（`/models` 列表卡片与 `/images/*`、`/posts/*` 直接标状态徽章，并支持状态条筛选/重查/发送未下载；详见 5.4.1）。
2. **Side Panel 常驻工作台**：已实现（`chrome.sidePanel` 复用弹层脚本）。
3. **一键检查这些模型的更新**：对打开页面涉及的本地模型批量触发桌面端 `mm_check_updates`
   （需要 API Key），完成后自动刷新状态；比用户去 CFT 更新页逐个点更顺。
4. **下载/归档完成通知 + 打开所在目录**：`chrome.notifications` + 桌面桥新增只读的
   “打开已登记路径”入口（仅扩展来源、仅限已登记落点），完成后直接跳到文件夹。
5. **哈希级去重**：模型库按 SHA256 识别“改名/换目录后的同一个文件”，状态从版本 ID 命中
   升级为内容命中，减少“版本 ID 丢失但文件其实在”的未知。
6. **页面级历史**：记录访问过的模型页（仅本地、可一键清除），提供“看过但没下载”清单；
   与下载历史相互独立，清理一边不影响另一边。
