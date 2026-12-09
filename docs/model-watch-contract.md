# 模型更新订阅契约（v15 / 批次 B）

> 目标：订阅模型/作者后按间隔检查新版本，只写本地通知清单；**绝不自动下载、购买或绕过
> 付费/EA/浏览等级**。接口失败保留上次结果并标 `stale`。

## 1. 状态文件

`APP_DIR/model_watch.json`（纳入 `STATE_FILES` / `JSON_NAMES` / 文件版本清单）：

```json
{
  "version": 1, "updated_at": 0,
  "subscriptions": [{
    "id": "…", "kind": "model", "model_id": "123", "author": "",
    "name": "…", "local_version_id": "456",
    "local_versions": {"123": "456"},
    "include_early_access": false, "interval_hours": 24,
    "created_at": 0, "last_checked_at": 0, "last_success_at": 0,
    "stale": false, "last_error": "", "baseline_pending": false,
    "ignored_versions": ["789"],
    "updates": [{
      "version_id": "…", "model_id": "123", "model_name": "…",
      "version_name": "v2", "published_at": "2026-…", "base_model": "SDXL",
      "base_changed": true, "size_bytes": 0, "change_summary": "…",
      "early_access": false, "first_seen_at": 0, "read": false, "read_at": 0,
      "url": "https://civitai.com/models/…"
    }]
  }]
}
```

- 上限：200 个订阅，每订阅最多 50 条更新、500 个忽略版本。
- `baseline_pending`：首次检查只记录当前最新版为基线，不把整段历史当新版本。
- `ignore_version` 永久跳过该版本，后续检查不再生成同一条。
- `acknowledge` 标记已读，未读数随之减少；通知只在 `updates` 新增时出现一次。

## 2. 检查

`Api.model_watch_check(watch_id="", force=False, wait=False)`：

- 无 `watch_id` 时只检查到期订阅；`force=true` 立即检查全部。
- 模型订阅：`GET /api/v1/models/{id}`，按本地版本在版本表中的位置，只取更新的版本；
  同底模/换底模都记录 `base_changed` 与 `change_summary`，不自动下载。
- 作者订阅：只核对本地已有该作者的模型，逐模型按 `local_versions` 比较；不扫描全站作者页。
- EA：默认跳过；订阅显式 `include_early_access=true` 才进入通知。
- 失败：`check_failed` 写 `stale=true` 与 `last_error`，保留上次 `updates`。
- 后台：配置 `model_watch_enabled`（默认开）、`model_watch_interval_hours`（默认 24）；
  已有订阅时启动 5 分钟轮询，实际请求按每订阅间隔节流。

## 3. 接口

- `Api.model_watch_list()`：`{ok, subscriptions, total, unread, stale, enabled, state}`。
- `Api.model_watch_add(model_id="", author="", name="", path="", local_version_id="",
  include_early_access=None, interval_hours=None)`：`path` 指向本地模型行时自动补 ID/版本。
- `Api.model_watch_remove(watch_id)` / `model_watch_ignore(watch_id, version_id)` /
  `model_watch_ack(watch_id, version_ids=None)`。
- 检查入口：更新页订阅条带「检查 / 检查全部」；每条更新可「加入下载队列」或「忽略此版本」。

## 4. 边界

- 不做账号登录/自动购买；不绕过付费/EA/区域/浏览等级。
- 不把缓存结果说成实时成功；`stale` 必须显示。
- 不自动下载；「加入下载队列」仍需走既有入队闸与用户确认。
