# 下载可靠性基线（v17 Wave 0）

日期：2026-12-10　机器：DESKTOP-52C700N　代码：`work/20261208-quality-gate` + Wave 0/1 工作区

## 结论

本机故障服务器下 5 个场景全部通过。这里的“通过”只代表下载器在受控故障下能续传/重试/拒绝坏文件/进程重启后继续，
不代表真实 Civitai、真实代理、真实 10 万任务或磁盘满场景已经验收。

| 场景 | 注入的故障 | 结果 | 证据 |
| --- | --- | --- | --- |
| normal | 无 | 6 MB 下载并 SHA256 校验通过 | 最终文件存在，账本 `done` |
| drop_then_resume | 首次响应只发 1/3 后掐断 | 自动重试，从 2 MB 断点续传完成 | 账本事件含 `download_failed → download_waiting_retry → download_running → download_done` |
| 429_then_retry | 首次 429 + `Retry-After: 0` | 自动退避后完成 | 账本含 `download_waiting_retry`，最终 `done` |
| hash_mismatch_not_done | 服务端内容与期望 SHA256 不符 | 明确失败，未改名为最终文件 | `.part` 保留，最终文件不存在，账本 `failed` |
| kill_then_restart | 下载 6 MB 中途强制杀死子进程 | 第二次启动从 `.part` 自动续传完成 | 最终文件 6 MB、SHA256 通过、账本 `done` |

命令：

```bash
python scripts/reliability_benchmark.py --json
```

当前实现下整数秒数包含“连续 2 秒不再变化才算终态”的判定窗口，不代表纯下载耗时。

## Wave 0/1 本次落地

- `job_engine.py`：SQLite WAL 作业账本，作业状态迁移校验、幂等创建、追加事件、进度、租约/心跳、失联恢复、孤儿对账。
- `downloader.py`：账本是可选证据层，不阻塞下载 IO；任务状态变化写入账本；启动时自动恢复上次在下载/退避中的任务；
  启动时把账本里没有对应任务的活跃作业标为 `interrupted`；最终文件已存在时先做 SHA256 认领，避免重下或覆盖冲突文件。
- `webui.py` / `gui.py`：创建 `job_engine.sqlite3` 并注入下载器；创建失败只记录错误，不阻断程序启动。
- `data_storage.py`：数据目录迁移白名单加入作业账本及 WAL/SHM。
- `tests/test_job_engine.py`、`tests/test_download_job_engine.py`：16 个新回归。
- 全量 Python：2696 passed / 3 skipped / 485 subtests（本次引擎回归后）。

## 下载引擎参数审计（2026-12-11）

- **官方依据**：Civitai Site API 文档说明没有公开的 per-endpoint 限额；429 使用 `Retry-After`，5xx/429 从约 1 秒开始指数退避、上限约 30 秒；401/403/404 不应重试（<https://developer.civitai.com/site/guide/errors>）。
- **社区经验**：aria2 的 `--connect-timeout` 默认 60 秒，`--max-connection-per-server` 默认 1；常见 HTTP 下载配置把并发连接调到 8–16，Civitai 用户用 aria2 多连接提速的案例存在但线路差异很大（<https://aria2.github.io/manual/en/html/aria2c.html>、<https://gist.github.com/ifyour/2be0055adbaea83881aacaab905afd43>、<https://jyblog.com/1026/>）。
- **本机基准**：`python scripts/download_throughput_benchmark.py --connections 2,4,8,16 --payload-mb 64` 在回环、20ms/64KiB 节拍下约为 5.70 / 10.93 / 18.56 / 18.87 MB/s；2→8 收益明显，8→16 已接近平台期，因此默认取 8 而非 16。该数字**不代表真实 Civitai 线路**。
- **参数决策**：新建配置的 `download_connections_per_file` 默认 8，`download_timeout` 默认 60 秒；`download_timeout` 限 10–600、`download_retry` 限 0–10。已有用户配置不会被自动覆盖，仍按用户保存值运行。
- **代码修正**：分段请求的 429 现在也携带 `Retry-After` 给外层；分段连接预算的等待从 50ms 轮询改为条件变量唤醒，释放连接时立即通知。

## 队列启动基线

```bash
python scripts/queue_benchmark.py --tasks 10000 --active 50 --check --json
```

结果：10,000 条任务（50 条活跃）`load_tasks` 约 **1.29 s**，账本只写 50 条活跃任务。
初次接入时逐条给 700 条历史补账本需要约 22 s；已改为只同步活跃任务、批量事务写入，
10k 表的历史合成交给合并落盘线程，避免启动时同步重写全量 JSON。该数字是后端加载，
不是 UI 首屏；10k 真实队列仍未验收。

## 真机安装冒烟

- 新 EXE：`L:\CivitaiFreeTool-main\dist\CivitaiFreeToolWeb.exe`，2.13.6，
  SHA256 `e6e3c14386cb9c353f113393e9ca34a73b79c782750889e796615928d2ecf9d7`。
- `/api/health` 返回 `ok=true`、`mode=window`、`window=true`、`loaded=true`、`pid=28620`。
- 旧任务/历史内容未丢：`download_tasks.json` 714 条、`download_history.json` 718 条，主文件与 `.bak` 的 SHA256 完全一致（`8a94fdf9…` / `5de41328…`）。应用每次启动/退出会写回同样的内容，mtime 随最近一次启动变化（本次为 `2026-12-10 17:13:33`）；不再宣称 mtime 不变。
- 新作业账本 `job_engine.sqlite3` 已创建；启动时无活跃任务行数为 0；随后用一条旧历史验证 RPC 补录，现为 1 条 job / 2 条事件。
- 旧 EXE 已备份为 `CivitaiFreeToolWeb.exe.bak-pre-asset-audit-20261210`（SHA256 `469310bf…`）与 `CivitaiFreeToolWeb.exe.bak-pre-ai-tools-20261210`（`29cab530…`），可回滚。资产账本同步前的 575 条投影备份为 `asset_state.json.bak-pre-sync-20261210`。
- 同步侧车：`CivitaiFreeToolMCP.exe` SHA256 `9e942e47…`（`--selftest` 显示 core 32 tools）、`CivitaiFreeToolCLI.exe` SHA256 `df8b4bad…`（44 tools / 21 events）；旧的 MCP/CLI 均备份为 `.bak-pre-ai-tools-20261210`。
- `download_evidence` RPC 已在打包 EXE 上返回 `ok=true`、`status=done`、`events=[created, history_import]`，并返回 `asset.status=verified`。

## 证据面板验收

- 队列与历史都能打开同一份作业证据；旧历史首次查看时补录 `history_import` 事件；面板同时显示资产账本的合并状态。
- 浏览器实测：`tests/test_download_evidence.cjs` 在 dark_endfield / light_endfield 两主题、1280px 与 900px+125% 窄窗下通过，无 page error、无横向溢出。
- 新增 48 个证据面板 i18n key × 10 语言；`test_i18n_catalog.cjs` 当时报告 10 locales × 641 keys。

## 资产体检验收

- 下载历史工具栏新增“资产体检”只读入口；打开时按任务/历史/模型行/媒体账本做一次内存归并，报告缺失、失败、存在未校验、未知和同 SHA256 多路径副本。
- 已安装 EXE 上的真实 `asset_audit` RPC：`total=2020`、`verified=1109`、`present=1996`、`failed=12`、`missing=12`、`present_unverified=887`、`problem_total=914`；发现 2 组同 SHA256 副本，共 3 个额外路径。同步前 `asset_state.json` 只有 575 条（555 verified / 12 failed / 8 present_unverified），证明只看落盘投影会漏掉模型索引里的 12 个缺失和大量未校验文件；显式点“同步账本”后写入 2020 条（文件 1,374,967 bytes），`asset_states` RPC 也读回 2020 条。
- 安装版 UI 实测：资产体检弹窗显示总数 2020、已校验 1109、有文件 1996、待处理 914；四个分组共渲染 76 条样本，1280px 下弹窗宽 760、无横向溢出。提示语明确“存在未校验只表示缺少 SHA256 证明，不等同下载失败”。点“同步账本”后弹窗显示“已同步 2020 条资产记录”，按钮进入禁用态，`asset_state.json` 从 575 条变为 2020 条。
- 弹窗复用证据面板样式；`tests/test_download_evidence.cjs` 增加资产体检入口、计数、失败原因、SHA256 副本、两主题与 900px+125% 无横向溢出断言。
- 新增 11 个资产体检 i18n key × 10 语言；目录当时为 10 locales × 652 keys。
- 资产体检弹窗提供显式“同步账本”动作：调用 `asset_sync` 把当前归并结果写入派生 `asset_state.json`，仍不删除、不移动、不重命名用户文件；成功后弹窗内显示已同步记录数。新增 5 个同步文案 × 10 语言，目录现为 10 locales × 657 keys。

## 未验收 / 限制

- 没有真实 Civitai 大文件、真实代理抖动、磁盘满、权限拒绝、文件被占用；
- 没有 10,000 任务队列、100,000 历史、100,000 媒体真实数据；
- 证据面板已接入下载队列/历史；账本备份快照、MCP/CLI 查询尚未接入；
- 自动续传只恢复 `downloading/retrying`；用户主动 `paused` 不会被唤醒，这是有意行为；
- 账本写入失败只记录 `job_engine_error`，下载继续；目前没有用户可见告警；
- 证据面板只读；资产体检默认只读，只有用户显式点“同步账本”才写派生资产账本。同步不做修复、去重、移动或归档，也不替代失败诊断；
- 进程被杀测试用的是子进程 `.kill()`，不是 Windows 关机/蓝屏/断电。

## 下一步门禁

- 把真实故障服务器扩展为可重复的代理/限速/磁盘满/文件占用；
- 10k 队列 + 100k 历史 + 100k 媒体基准进入 CI 或发布前检查；
- 账本查询接入 UI/扩展，让用户能看到“为什么是 done/failed、证据在哪、怎么恢复”。
