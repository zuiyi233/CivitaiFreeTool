# 运行日志与调用延迟（2.13.15 / Chrome 2.10.2）

> 目标：AI/自动化调用变慢时，能直接看到“哪一类、哪个端点、多少次、p50/p95、最近失败”；同时不把用户路径、模型名、请求体或密钥写进日志。

## 1. 现有日志面

| 日志 | 位置 | 用途 |
|---|---|---|
| `error.log` | `%LOCALAPPDATA%\CivitaiFreeToolWeb\` | 未捕获异常、桥/媒体/历史清理失败；超过 2MB 轮转为 `.1` |
| `startup.log` | 同上 | 启动里程碑、看门狗事件，定位“有后台无前台” |
| `extension_logs.json` | 同上 | 扩展上报的脱敏诊断环（最多 500 条）；页面脚本自检的 `contentError` 也进这里 |
| `slow_operations.json` | 同上 | ≥500ms 的慢操作，最多 200 条；RPC 方法名与耗时 |
| `ops_log.jsonl` | 同上 | **本轮新增**：所有 AI/自动化/RPC/翻译调用的耗时、状态、错误码；512KB 轮转一份 `.1` |

## 2. `ops_log` 字段契约

每行一个 JSON 对象：

```json
{"at":"2026-12-12 02:30:00","ts":1797013800.0,"kind":"automation","name":"tool:cft_describe_model","ms":42.1,"ok":true,"status":200,"note":"ok"}
```

- `kind`：`automation` / `rpc` / `ai` / 后续扩展类型。
- `name`：端点路径、`tool:<name>`、RPC 方法名或 `translate:<provider>`；**不写参数**。
- `note`：只写错误码/`ok`/异常类型；**不写 `msg`、路径、模型名、原文、URL 查询串、Cookie、Key**。
- 内存保留最近 600 条；文件只追加，超过 512KB 覆盖旧 `.1`。

## 3. 读取入口

- `GET /api/automation/logs?source=ops&tail=50`：返回 `ops.summary`（按 kind 的 count/errors/p50/p95/max）与 `ops.recent`（倒序）。
- `GET /api/automation/logs?source=both`：同时返回 `error.log` 尾部、自动化事件与 `ops`。
- RPC `diagnostics_ops_summary(limit)`：桌面端“数据与备份 → 诊断与支持包 → 刷新调用统计”。
- 支持包（`diagnostics_support_package`）包含 `ops_log.summary` 与最近 80 条，仍只含脱敏字段。

## 4. 本轮延迟修复

- `get_tasks()` 触发的资产落账改为**首次同步、后续后台线程**。审计里首次 `GET /api/automation/tasks` 约 **897ms**，第二次 **77ms**；落账不再每 10 秒阻塞请求线程。
- `get_download_history()` 新增 `limit` / `status` / `enrich`：
  - 只对返回的行做 `file_exists` 与缩略图 stat；`limit=50` 从“扫全部历史”降为 **最多 50 行**。
  - `remove_download_history(preview/all)` 用 `enrich=False` 只取 id，不再为预览做文件系统检查。
  - 自动化 `/history` 直接传 `limit/status`，旧桌面端遇到 `TypeError` 自动回退全量接口。
- `translator._timed_ai_batch` 记录每次批量翻译的 provider、耗时与成败；不记录原文、模型名或凭据。
- 扩展资源库的 `cft_describe_model` 摘要与“AI 选型”状态显示实际用时（例如 `· 用时 0.8s`），长等待不再是无反馈的转圈。

## 5. 验收

- `tests/test_ops_log.py`：p50/p95、倒序、脱敏、轮转、`/logs?source=ops`、清理。
- `tests/test_diagnostics.py`：支持包包含 `ops_log` 且不含 `api_key` 测试值。
- `tests/test_download_actions.py`：`limit/status/enrich` 投影；200 行历史只对 10 行做文件检查。
- `tests/test_download_history.py`：后台落账不破坏临时目录清理。
- `tests/test_structured_translation.py`：AI 翻译成功/失败都落一条 `ai` 日志，且不含原文。
- `tests/test_app_backup_ui.cjs`：诊断面板显示 p50/p95 与最近失败。
- 扩展：`tests/test_extension_advisor.cjs`、`tests/test_extension_library.cjs` 覆盖 AI 用时文案与 320px 无溢出。
