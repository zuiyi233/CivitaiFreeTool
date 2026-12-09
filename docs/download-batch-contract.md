# 下载批次与配额调度（v1）

> 目标：一次提交几十/几百条 URL 时，服务端按批次限速、逐条记录终局，并在 C 站 429 后等待而不是把每条都标 error。

## API

### `POST /api/download/batch`

```json
{
  "urls": ["https://civitai.red/models/1", "https://civitai.red/models/2"],
  "dest_subdir": "",
  "allow_paid": false,
  "batch_id": "optional-client-id",
  "rate_per_s": 2,
  "label": "扩展批量提交"
}
```

返回立即应答（不代表下载完成）：

```json
{
  "ok": true,
  "batch_id": "9f...",
  "accepted": 2,
  "queued": 2,
  "rejected": [],
  "batch": {"id": "9f...", "total": 2, "items": [{"url": "...", "state": "queued"}]}
}
```

- 单批最多 500 条；重复 URL 自动去重；非 C 站模型链接进 `rejected`。
- 服务端逐条解析仍由现有单 worker 执行，`rate_per_s` 控制两次解析之间的最小间隔（默认 2 条/秒，
  夹在 0.2–10）；`http_retry` 继续负责 429 `Retry-After`/抖动退避。
- 每条 URL 的入队终局写入 `download_batches.json`：`ok` / `skipped`（付费、重复、取消）/
  `failed`（错误）/ `queued`。任务表只记真正建出来的任务，批次账本补“没建任务”的那部分。
- 批次记录最多保留 50 个，按创建时间淘汰。

### `GET /api/download/batch?batch_id=<id>&limit=500`

返回批次与逐条状态；`pending = total - done`，`state` 为 `queued/running/done`。

## 扩展行为

- 多条勾选时优先调用 `/api/download/batch`，一次请求提交全部链接；成功时行状态标 `sent` 并记录
  `job.batchId`。
- 老桌面端没有该端点（404/405）时回退逐条 `/api/download`；其他错误不自动重发，避免重复任务。
- 单条提交仍走原 `/api/download`。

## 边界

- `ok: true` 只表示已进入 CFT 解析队列；真实结果看任务表/磁盘/资产真相账本。
- 不绕过付费/EA/浏览等级；不自动购买；不新增下载器。
