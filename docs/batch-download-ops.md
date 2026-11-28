# 批量下载运维流程与优化清单（2026-11-13 真机轮次）

本轮任务：浏览器已开的 127 个 C 站模型页全部下载 → 关已下载页；9 个参考图页收藏入库；
顺带验收桌面端 v2.13.4 + 扩展 2.8.3。本文记录验证过的全链路、对账数据与发现的优化点。

## 一、全链路（现状，均已真机验证）

```
Edge（扩展 2.8.3 unpacked = 仓库 chrome-extension/）
  content/model-page.js（模型页）· content/image-badge.js（images/posts 页收藏徽章）
  background.js SW：
    · 每 1min alarm → pushTabIndex → POST /api/ext/tabs（只上报模型页索引，含休眠标签页）
    · 每 1min alarm → watchTasks → RPC get_tasks/get_parse_state → 每条任务完成弹一条系统通知
    · 上报响应里接收 tab_close 指令 → chrome.tabs.remove（执行前再复核 URL）→ 下次上报带回执
桌面端 dist\CivitaiFreeToolWeb.exe v2.13.4（桥 127.0.0.1:47531）
    · RPC dl_submit_url：resolve_url → 付费闸（paidAccess/EarlyAccess 跳过，内存 _paid_skipped[-20:]）
      → 解析队列（并发 1，深度 2000）→ 下载（3 workers × 8 连接自动调优）→ sha256 校验
    · 分流落盘：LoRA → D:\ComfyUI_Mie_2026_V8.0\ComfyUI\models\loras\<模型名>\
    · 每条入队成功 → _notify_ext_download_started → evaluate_js → 前端弹「已在下载队列中」对话框
    · POST /api/reference/save：imageId → 元数据 → 下载原图 → sidecar → sqlite（幂等 already:true）
AI 自动化面：
    · GET /api/ext/tabs?limit=200&include_discarded=1 —— 拿模型页索引（tabId/URL/版本 ID）
    · RPC dl_submit_url —— 逐条提交（立即应答，真实结果在任务表）
    · POST /api/ext/tabs/close —— dry-run 核对 → confirm:true → 扩展执行（回执窗口见 §三.4）
    · 结果对账：get_tasks（version_id/status/error）+ dist/error.log（download_submit 入队失败留痕）
      + download_queue_stats（paid_skipped / enqueue_depth / active_downloads）
```

## 二、本轮对账数据

| 阶段 | 数量 | 说明 |
|---|---|---|
| 提交 | 127 | dl_submit_url 全部立即应答成功（注意：回执 ok ≠ 下载成功） |
| 任务表 done | 52 | 磁盘实查 74 个文件全部在位（含「已有同名文件」24 条） |
| 入队失败·文件已存在 | 24 | 上轮已下载落盘，视为成功（可关页） |
| 任务表 error | 42 | 41 条 HTTP 429 + 1 条 401（重试仍 429，见 §三.2） |
| 延迟重试（+40min，12s 间隔） | 0/44 | 仍全 429——配额窗口 ≥ 小时级，疑似日配额；补跑脚本见 §四 |
| **终局（11-14 补跑轮）** | 40/40 已在盘上 | 午夜配额重置后解析恢复；重提交全部命中「目标文件夹已有同名文件」闸——**这批"没下载"的模型文件其实早已在盘上**（更早轮次落盘），假象来自①任务表的 429 error 记录②对应页面一直没关。40 页已补关（127→12）；剩 12 页=真下不了（8 付费未解锁、2 无权重、1 404、1 401），按规则保留 |

**经验教训（11-14 定案）**：C 站 429 打的是**元数据 API 层**（model-versions 接口），文件 CDN 不受限——
"任务 error"≠"文件不存在"。判定一个模型是否已下载，唯一可信标准是**磁盘实查**（文件名 + 落点存在），
不要信任务表状态，也不要信"页面还开着"。配额在午夜重置（太平洋时间？），跨天后解析即恢复。
（实测追加：连"HTTP 403 拒绝下载"的任务也可能是假象——Waist Slider/Rear Pussy 两个 403 的文件后来实查也在盘上。）

**付费模型解锁时间查询（11-14）**：版本载荷 `paidAccess.permanent/endsAt` + `availability/earlyAccessDeadline`
可判定：限时 EA 有 endsAt（如 True First-Person POV=2026-11-19T17:58Z 解锁）；`permanent:true`=永久买断无解锁时间。
查询脚本 `Temp/cft_batch_20261113/paid_probe.py`（API key 从 dist/user_config.json 读、经代理 7897，key 不落日志）。
终态：12 页中 5 个假付费已关（2 个 403 假象+2 无权重+1 404），剩 7 页=1 限时 EA+6 永久买断。
| 入队失败·真失败 | 3 | 2 条版本无权重文件 + 1 条 404 |
| 付费跳过 | 7 | paidAccess/EarlyAccess，只留内存 |
| 关页 | 74/74 | 扩展全部执行成功（索引 127→53） |
| 参考图 | 9/9 | imageId 分支全成功，has_meta 全 true，落 dist\references\未分类\<底模>\2026-11\ |

## 三、优化点（按影响排序）

1. **通知风暴（用户报的"一直弹"）——两个来源**
   - 桌面端 `webui._notify_ext_download_started()`：每条 URL 入队成功都 evaluate_js →
     前端 `showDlNotice()` 每次新建一个模态对话框（mask+dlg，4s 自动关）。批量 127 条 =
     127 层对话框堆叠；pywebview 形态真弹，Web 形态 import webview 失败静默。
     **修法**：入队通知 500ms 去抖合并；前端 showDlNotice 已在显示则不重弹（复用 toast 的
     toastLastStatus 去重模式）。
   - 扩展 `notifyTaskDone`：每条任务完成弹一条系统通知（NOTIFIED_KEY 按 key+phase+task_id
     去重，但 127 条任务各一个 key）。批量场景 Windows 通知逐分钟分批弹十几分钟。
     **修法**：watchTasks 单轮 >N 条完成时聚合为一条「N/M 完成」摘要通知。
2. **C 站 API 429 无退避**：127 条连发把 API 配额打爆后，解析器对 429 直接标 error 落任务表，
   不读 Retry-After、不退避；10 分钟后 12s 间隔重试仍 429（配额窗口比分钟长）。
   **修法**：解析入队加 429 指数退避 + 尊重 Retry-After；批量提交端点做服务端限速
   （如 1-2 条/秒 + 每分钟配额闸）；`dl_failure_report` 汇总 429 数量提示稍后重试。
3. **静默跳过不留痕**：付费跳过只在内存 `_paid_skipped[-20:]`（重启丢、轮次间混淆），
   任务表无记录。**修法**：跳过/失败原因持久化（任务表加 skipped 状态或下载历史 note 字段）。
4. **关闭指令回执窗口 120s 太短且误导**：`take_tab_close_command` 的 TTL 清空无条件排在
   sent_at 检查之前——done 状态的指令也会在 120s 后被清掉，之后查询返回「没有待执行的关闭
   指令」，看起来像没执行（本次误判数分钟，实际 74 页早已关完）。**修法**：done 指令保留
   ≥10min 供查询；expired 与"从未下发"分开提示；或把回执推到 /api/automation/events/stream。
5. **无批量提交端点**：AI/扩展只能逐条 RPC（127 条 = 127 次 HTTP + 127 次前端通知）。
   **修法**：加 `dl_submit_urls(urls[])`（一次回执 + 服务端限速 + 批次 id 便于对账）。
6. **images 页不可见**：扩展索引只含模型页，AI 拿不到当前打开的参考图页（本轮靠浏览器
   History + SNSS 会话快照绕过）。**修法**：tab-index.js buildPayload 增加 image_tabs
   （tabId/imageId/url），桥 GET /api/ext/tabs 透传；进而可做「批量收藏打开的参考图页」。
7. **扩展日志 SW 重启即丢**：log.js 环形缓冲只在内存，MV3 SW 今日重启 26 次，每次清零
   （storage 里旧快照 read() 不回读），AI 取证只能拷 LevelDB。**修法**：启动时从
   storage 回读合并（≤500 条）；再加一条 /api/ext/logs 上报通道，AI 就能远程读扩展日志。
8. **get_tasks 全量**：458 条 × 20 字段全量返回，watchTasks 每分钟拉 2 次（~500KB/次）。
   **修法**：加 since/incremental 参数或 status 过滤。

## 四、自动化操作原则

- **「提交成功」≠「下载完成」**：dl_submit_url 的 ok/started 只表示进了解析队列；结论必须
  对账任务终态（status=done + 磁盘文件存在 + hash verification=verified）。
- 批量提交后务必等 `download_queue_stats` 的 enqueue_depth 与 active_downloads 归零再对账。
- error.log 的 [download_submit] 段是"入队失败"（不进任务表）的唯一持久留痕，对账时别漏。
- 关页只关「任务 done + 磁盘在位」的；付费/429/无文件的页面保留给用户。
- **429 补跑**：配额恢复后一键补跑剩余条目（提交→对账→自动关页）：
  `python -I C:/Users/11317/AppData/Local/Temp/cft_batch_20261113/retry_remaining.py`（`--interval 30` 控制间隔）；
  名单在 `retry2_final.json`（status≠done 的 44 条）。若仍 429 说明日配额未重置，勿反复触发（会延长惩罚）。
