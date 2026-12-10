# 资产真相账本（v1）

> 目标：回答“这个模型/图片/帖子到底有没有下载成功”，而不是让任务表、历史、模型索引和标签页账本各说各话。
> 状态文件：`asset_state.json`（进 `STATE_FILES` / `JSON_NAMES`，备份与迁移跟随）。

## 状态

| 状态 | 含义 | 可关闭标签页 |
| --- | --- | --- |
| `verified` | 文件存在，且 SHA256 已核对 | 是 |
| `present_unverified` | 文件存在，但未核对/核对未完成；足以阻止重复下载 | 是 |
| `archived` | 已归档且账本记录存在 | 是 |
| `downloading` / `queued` | 正在下载/排队 | 否 |
| `skipped_paid` | 付费/EA/无权重等主动跳过 | 否 |
| `failed` | 没有可证明的文件 | 否 |
| `missing` | 曾经有记录，磁盘上已找不到 | 否 |
| `unknown` | 信息不足 | 否 |

`present_unverified` 不能被 UI 写成“已校验”；关闭标签页只把它当作“有文件、可清理”的证据。

## 归并来源

1. 下载任务（含 `info.model_id/version_id/fileId`）——任务 error 但文件存在时仍归为 `present_unverified`。
2. 下载历史（`file_path` + `verification_status`）。
3. 模型库行（存在路径即磁盘证明）。
4. 媒体下载账本（图片/帖子；`downloaded`/`archived`）。
5. 同一模型/版本有多个文件时，按“任一文件有证明即可关闭”聚合；失败文件不能覆盖已验证文件。

## API

- `GET /api/assets?kind=model|image|post&q=&status=&limit=50`
  只读查询。桥响应会去掉 `path` / `sha256` / `expected_sha256`，避免把本机绝对路径交给扩展或网页。
- `POST /api/assets/reconcile` body `{"preview": true}`
  从当前任务/历史/模型行/媒体账本重新归并。`preview=true` 只返回结果，不写盘；扩展来源 403。
- `POST /api/rpc` `asset_audit(limit)`：库级只读体检；返回缺失/失败/存在未校验/未知分组、同 SHA256 多路径副本。不写盘。
- `POST /api/rpc` `asset_sync(limit)`：显式把当前归并结果写入派生 `asset_state.json`；只写账本，不删除/移动用户文件。
- 桌面端内部对应 `Api.asset_reconcile()` / `Api.asset_states()` / `Api.asset_status_map()` / `Api.asset_audit()` / `Api.asset_sync()`。
- AI 契约对应 `cft_asset_audit`（只读）、`cft_asset_sync`（admin，需 `confirm=true`）；单条作业证据用 `cft_download_evidence`。

## 与标签页清理的关系

`POST /api/ext/tabs/close` 和 `POST /api/ext/tabs/cleanup` 在 `require_downloaded=true` 时，
图片/帖子优先读 `tab_cleanup` 账本，模型页和缺失的媒体证明读 `asset_status_map`。
没有 `verified` / `present_unverified` / `archived` 的页面一律 `not_downloaded`。

## 边界

- 不按标题/模型名猜文件；不自动删除；不每次全库重算 SHA256。
- 网络盘不可达、文件被占用、大小写/符号链接等情况应保留原状态并在 `note` 里说明，不能静默当作已下载。
- 任务表仍是运行态来源；资产账本是“可核验结果”的来源，两者不一致时以磁盘证明为准并记录冲突。
