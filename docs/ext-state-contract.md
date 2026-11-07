# 扩展状态所有权上收桌面端 — 契约（v1，已实施）

> 状态：**已实施**（2026-11-01，桌面端 2.10.2 / Chrome 扩展 2.8.2）。起因是 2026-11-01 用户的
> 「默认浏览器被重置」复发事件：扩展被从浏览器注册表里摘掉，而它的九个用户开关与归档历史只活在浏览器侧，
> 重置一次就可能静默归零。
> 本文是这批改动的唯一事实源；`docs/ext-archive-contract.md` §历史镜像（:246 :311 :318）与本文冲突处，以本文为准。
> 尚未验的部分见 §7 末（冻结版 EXE 未重打；「删掉扩展→重新加载→状态自动回来」要等用户重新加载扩展后在真机走一遍）。
>
> 一句话方向：**桌面端是权威，浏览器存储降级为缓存**。下载动作本来就由本机桥执行，状态没有理由反过来
> 存在更脆弱的那一侧。

## 0. 实测证据（先立判据，再动代码）

| 观测 | 事实 | 出处 |
|---|---|---|
| 扩展 ID 由 manifest `key` 固定 | `cljlgpakghbofcdjbimchcmefdfnfdii`，换加载路径不变 | `chrome-extension/manifest.json`（`key` 保留） |
| 重置后注册确实没了 | Chrome 与 Edge 的 `Secure Preferences` 里该 ID 命中数均为 **0**；Edge `Preferences` 只剩 `extensions/pinned_extensions[9]` 残留 | 本次实测（`%LOCALAPPDATA%\{Google\Chrome,Microsoft\Edge}\User Data\Default`） |
| 数据目录没跟着没 | Edge 的 `Local Extension Settings/<id>` 仍在，1.5 MB，最后写入当天 08:17；Chrome 侧该目录不存在 | 同上 |
| 九个开关无服务端副本 | 桌面 `/api/archive/config` 只回 `archive_root` 与 `download_dir` | `webui.py:4975` `archive_config()` |
| 九个开关**没有任何 UI 能改** | popup/sidepanel 的控件逐个核对无对应项；两份 manifest 都没有 `options_page`/`options_ui`；`CFT.config.save()` 全仓零调用点 | `popup.html:4-47`、`sidepanel.html:4-45`、`manifest.json:75-80` |
| 历史镜像是只写不读的死端 | `importJson` 定义并导出但零调用方；`idbClear` 只被这条死路径引用；桌面 Python 与 `web/*.js` 对 `_civitai_archive_history` / `civitai_archive_assistant` **0 命中** | `lib/history.js:99-129`、`:133`、`lib/idb.js:151` |
| 磁盘上那份镜像几乎是空的 | `D:\C站\_civitai_archive_history.json` 实测 **1 条**记录，而同期磁盘上已有多个归档窝 | 同上 |
| Firefox 侧根本没有这套东西 | `firefox-extension/lib/` 只有 5 个文件，无 `config.js`/`history.js`/`idb.js`；`grep CFT.config` = 0；parity 门禁反向断言这个目录「恰好等于那五个」并把归档/`getArchiveConfig`/`offscreen`/`downloads.` 全部列为禁词 | `tests/test_firefox_parity.cjs:275-284`、`:329-330` |
| `badgeEnabled` 是死键 | 全仓唯一命中就是它的默认值定义，无任何消费者 | `lib/config.js:14` |
| `autoConfirmDuplicate` 绕过配置模块 | content script 直接 `chrome.storage.local.get('cft_config_v1')`，且 `lib/config.js` 未注入 content_scripts | `content/model-page.js:80-84`、`manifest.json:41-44` |

判据：改动做完后，**把扩展从浏览器里彻底删掉再重新加载，九个开关与归档历史必须自动回来，且不需要用户做任何导入动作**。

## 1. 所有权划分

| 状态 | 权威（改动后） | 缓存（改动后） | 备注 |
|---|---|---|---|
| 九个开关 | 桌面 `user_config.json` 的嵌套键 `ext_config` | `chrome.storage.local` 的 `cft_config_v1` | 进 `user_config.json` 而不是新文件：备份、恢复点、审计、数据目录迁移四条既有链路**已经**覆盖它（`app_state.py:30-42`、`data_storage.py:12-13`），另起文件要重新接一遍 |
| 归档历史 | 桌面 `APP_DIR/ext_archive_history.json`（列表） | IndexedDB `civitai_archive_assistant/history` | 与 `model_archive.json`（桌面「模型归档移动」清单，`webui.py:12146`）是两件事，命名上明确区分，不合并 |
| 归档落点路径 | 桌面（不变） | 无 | `/api/archive/config` 保持原样，不动语义 |
| `savedImages` 去重图、`cftModelStatusV1`、`cftEnrichV1`、`cft_dl_logs`、任务守望记账键 | **不上收** | 浏览器侧 | 是缓存/日志，丢了会自愈；上收只增加写放大，不解决任何丢失风险 |

## 2. 落点与校验白名单

`ext_config` 进 `config.DEFAULTS`，`load()` 走既有 `_merge`（`config.py:201-208` 递归合并嵌套 dict，磁盘未知键保留），
新值一律经 `config.normalize_ext_config(cfg)` 钳制（在 `load()` 末尾随 `normalize_ui_preferences` 一起调）。
桥侧写入同样只认这张表——**校验发生在桌面，不在扩展**：

| 键 | 类型 | 允许值 / 范围 | 默认 | 消费方 |
|---|---|---|---|---|
| `coverSaveMode` | str | `image` \| `video` | `video` | `archive-worker.js:393` |
| `downloadImages` | bool | — | `true` | `:396` |
| `downloadVideos` | bool | — | `true` | `:397` |
| `sendModelToSoftware` | bool | — | `true` | `:798 :895 :1085 :1320` |
| `maxPics` | int | 0..1000 | `100` | `:398 :407` |
| `badgeEnabled` | bool | — | `true` | **无消费者（死键，本期只登记不删）** |
| `globalConcurrency` | int | 1..16 | `4` | `:816` → `lib/scheduler.js:33 :54` |
| `fallbackDirPrefix` | str | 1..64 字符，**只允许 `[A-Za-z0-9._-]`，不得含分隔符或以 `.` 开头** | `CivitaiArchive` | `background.js:1205-1216` |
| `autoConfirmDuplicate` | bool | — | `false` | `content/model-page.js:80-84` |

`fallbackDirPrefix` 的严格校验是这次新加的一道闸，不是顺手清理：它被拼进
`chrome.downloads.download({filename: prefix + '/' + relPath})`，值一旦含 `../` 或绝对路径就能把文件写到下载目录之外。
桌面端此前从不接触这个值，所以这个洞此前只由「扩展自己的 storage」这一层挡着；所有权上收后，闸门落在服务端。
命中非法值一律按默认值替换并回 `warnings`，不整批拒绝（一次写入不该因为一个字符串废掉）。

## 3. 桥端点

沿用既有写法：`do_POST` 扁平 if 链（`browser_bridge.py:1903`）、逐路由自带体积上限、413 前必须先
`_drain_rejected_body`（`:1475-1488`，Windows RST 坑）、写侧端点二次校验 `_EXT_ORIGIN_RE`
（`:1737-1738`、`:1776-1777` 是同族先例）。注册方式与 `set_archive_handlers` 同风格注入解耦，
webui 侧用 `getattr` 防御式注册（`webui.py:972-975` 是既有模板），旧桥/测试替身缺 setter 只关闭端点不影响构造。

| 端点 | 方向 | 请求 | 返回 | 失败码 |
|---|---|---|---|---|
| `GET /api/ext/config` | 读 | — | `{ok, source:"desktop", config:{九个键（已钳制）}, app_version}` | 未就绪 500 |
| `POST /api/ext/config` | 写 | `{patch:{k:v,…}}`，≤8 KiB | `{ok, config:{合并后的全量}, warnings:[…]}` | 400 格式错 / 403 非扩展来源 / 413 超限 |
| `POST /api/ext/history/append` | 写 | 单条记录，≤16 KiB | `{ok, total, changed:bool}` | 同上 |
| `GET /api/ext/history?limit=` | 读 | `limit` 默认 500、上限 2000 | `{ok, records:[…], total}` | 400 非法 limit |

写入侧的安全边界逐字继承现有契约：只收模型/版本 ID 与这几个开关字段，**不读也不收 Cookie、API Key、页面正文**；
`records` 字段与 IndexedDB 记录同构（`modelId` `modelVersionId` `modelName` `modelVer` `dirName` `destDir`
`archiveTime` `modelFile` `commentCount` `imgCount` `picCount` `videoCount` `hasModelFile`），
字符串逐个截断（`dirName`/`destDir` ≤1000，名称 ≤300），`archiveTime` 必须是可解析 ISO 串，
未知字段丢弃不报错（扩展可能比桌面新）。

**历史幂等**：以 `modelId@modelVersionId` 为键，新 `archiveTime` 胜；同一键的旧记录只更新时间与计数，
列表上限 2000 条按 `archiveTime` 淘汰最旧。这套语义直接照搬 `importJson` 的 merge 分支（`lib/history.js:99-129`），
两端不会跑出第二套判据。

## 4. 扩展侧行为

1. **拉取时机**：SW 醒来（`background.js` 模块顶层）同步一次；桌面端比扩展晚启动时，
   `handleGetArchiveConfig` 探活成功会顺带补做一次；用户刚重新加载扩展后打开小窗/侧栏时，
   `popup.js` 的 `DOMContentLoaded` 发一次 `syncExtState {force:true}`（不等回包，不拖首屏）。
   成功后把桌面值写回 `cft_config_v1` 并记快照。content script 与 worker 的读取路径**一行不改**——
   它们继续读 storage，只是那份 storage 现在是桌面权威的镜像。
   限流 10 分钟，**时间戳写在 storage 而不是内存**：MV3 的 SW 每隔几十秒就可能重起一次，
   内存标记等于没有限流；而浏览器重置会把这份时间戳一起抹掉，正好让重新加载后的第一次同步放行。
2. **离线回退**：桥不通（`bridgeFetch` 抛错或 health 不认，`background.js:144-160`、`tabs-common.js:34-41`）时
   按现有 `cft_config_v1` 继续跑，行为与今天完全一致；不弹层、不阻塞归档。
3. **本地改动要能持久**：若 storage 被外部（AI 调试、手工）改过，本地记一份 `cftConfigPendingV1`
   （`{k:{value,at}}`）；下一次 GET 成功后**先 POST pending 再读回**，避免「离线改的值被在线拉取静默覆盖」。
4. **历史写入换通道**：`archive-worker.js:1088` 的 `history.put` 之后，改调 `POST /api/ext/history/append`
   （尽力而为，失败只进 `bag.errors`，不影响归档结论——与今天 `mirrorFile` 的容错口径一致）。
5. **恢复路径（补死端）**：`history.all()` 为空且桥在线时 GET `/api/ext/history` 并喂给 `importJson(merge=true)`。
   这一步让 `importJson` 第一次有了调用方，也是「删掉扩展再重新加载」能自动回血的那条路。
6. **对老桌面端（<2.10.2）逐字节保持今天的行为**：新端点回 404 时，回落到既有 `mirrorFile` 写
   `_civitai_archive_history.json` 的旧通道，不报错、不静默丢。能力探测用 404，不用版本号
   （`MIN_CFT_BRIDGE_VERSION` 保持 `2.6.25`，动它会把下载链路一起卡到新版本上；
   桌面 AI 接口的门槛是另一份 `ai_contract.MIN_APP_VERSION`，两者语义不同，别一起改）。
7. **一次性救回存量**：桌面首次创建 `ext_archive_history.json` 且为空时，扫归档根（`archive_root` 回落
   `download_dir`）里已存在的 `_civitai_archive_history.json`，按第 3 节的幂等规则导入一次并记日志。
   磁盘上那份镜像实测只有 1 条，但它是今天唯一的存档副本，不能继续当只写不读的垃圾。

## 5. 冲突规则与多浏览器

桌面权威、单份状态：Edge 与 Chrome 同时加载同一扩展时**共享同一份桌面状态**（此前是两份互不相干的
storage，改后一边改了另一边下次拉取就跟着变）。这是所有权上收的必然结果，不是 bug，文档要写明。
并发写入按服务端 merge + `archiveTime` 新胜，不加锁、不做版本号乐观并发——状态体量小（历史 2000 条上限）、
写频率低（一次归档一条），加锁只换来新的失败模式。

## 6. 明确不做

- 不给九个开关加扩展内 UI（今天没有 UI，加 UI 是另一件事；本期只解决「存哪儿」）。
- 不删 `badgeEnabled` 死键：它进白名单登记为「无消费者」，删键属于另一个决定。
- 不动 Firefox 扩展，也不给它 bump 版本：FF 侧无 `config.js`/`history.js`/`idb.js`，且 parity 门禁
  （`tests/test_firefox_parity.cjs:283-284`、`:329-330`）会直接把「FF 有归档能力」这件事判成失败。
  版本轨道：桌面 2.10.2 / Chrome 2.8.2 / **Firefox 保持 1.9.1**。
- 不上收缓存类键（第 1 节表末行）。
- 不迁移任何已落盘文件形状，不碰模型与媒体本体。

## 7. 验收判据

- `tests/test_ext_state.py`：白名单逐项钳制（含 `fallbackDirPrefix` 的 `../`、绝对路径、`.` 开头、超长）、
  未知键丢弃、`warnings` 带出、历史幂等（新 `archiveTime` 胜 / 未知键丢弃 / 2000 条淘汰最旧）、
  存量镜像一次性导入只发生一次、`_save_json_atomic` 坏写入保旧文件。
- `tests/test_browser_ext_state.py`：四个端点的 Origin 二次校验（非扩展来源 403）、413 前排空、
  400 格式错、`GET /api/ext/history` 的 limit 边界、未注入 handler 时 500。
- `tests/test_ext_state_sync.cjs`：离线时不写 pending 也不覆盖；GET 成功后先推 pending 再读回；
  `history.all()` 为空才恢复；新端点 404 时回落旧镜像通道（断言 `writeFile` 仍被调用一次）；
  FF parity 门禁与既有 .cjs 全绿。
- **真机（这是本契约的主判据）**：跑一次归档攒出 ≥1 条历史 → 把扩展从 Edge 删除 → 按
  `L:\CivitaiFreeTool-main\.tools\release2632\CivitaiFreeTool-ChromeExtension` 重新加载 →
  打开弹层确认九个开关与「已归档」状态自动回来，桌面 `ext_archive_history.json` 记录数不减。

## 8. 实测结果（2026-11-01）

- 全量 Python **2100 passed / 3 skipped / 457 subtests**；`test_browser_bridge.py::BundleCapsTest`
  那 2 条按同参数在 HEAD `0f34812` 复跑后同名同线号同样失败——既有顺序依赖 flaky，不是本批引入，
  已单独立项待修（不在本批范围内顺手改）。
- 扩展 `.cjs` 47 个文件全绿；未开 `CFT_EXT_REAL=1` 的 headed 真扩展加载段按既有约定 SKIP。
- 源码模式起桥真机核对：钳制、告警、幂等、403/413/400、字段白名单逐项符合 §2 §3；
  真实旧镜像（`D:\C站\_civitai_archive_history.json`，1 条）经一次性导入被救回。
- **冻结包真机**（`.tools\smoke_all` 隔离副本，`preflight` 断言写入点、正式数据目录未被触碰）：
  `GET /api/ext/config` 回九个键与 `source=desktop`（证明 `ext_state` 进了包）、钳制与告警与源码模式一致、
  网页来源 403、超 8 KiB 413 带 `limit_bytes`、重放旧 `archiveTime` 得 `changed=0`、`cookie` 不落盘；
  同批 5 个前端资源字节一致、MCP `--selftest` 与 `limits`/`config-roundtrip` 门禁通过。
- **未验**：§7 那条主判据「删掉扩展 → 重新加载 → 状态自动回来」要等用户重新加载扩展后走真机
  （本批完成时用户浏览器里的扩展仍处于被重置状态）。`ai_flow_audit.py` 在隔离目录下有 1 个
  环境性阻塞项（模型库为空 → 跳过文件搬家），与本批无关。
- 未覆盖要如实写：浏览器「清除浏览数据 + 勾选站点数据」会连缓存一起抹掉，本契约只保证「注册被重置」这一类
  不丢数据；缓存被抹时靠第 4 节第 5 条的恢复路径回血，需要桥在线才做得到。
