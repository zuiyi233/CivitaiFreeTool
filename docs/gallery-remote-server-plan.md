# 社区 Gallery 远端采集服务器方案（预案）

状态：已实施 Phase 1 + Phase 2（CFT 侧）；2027-01-02 更新实施进展 · 适用：CivitaiFreeTool（CFT）社区 Gallery 补抓

> 配套文档：**`docs/gallery-remote-server-context.md`**（给对接方 AI 的项目基础信息与接口契约：模块 API、数据格式、配置项、依赖闭包、不变量、示例代码、踩坑与测试方法）· **`docs/gallery-remote-artifact-contract.md`**（产物契约 v1：交接目录、bundle/manifest 字段、来源字段、适配器校验与映射指引）。

## 0. 职责边界与实施状态（2026-12-29 定案）

| 项目 | 负责什么 |
|---|---|
| **主项目（统一图库）** | 统一资产模型、图库存储与冷热分层、索引去重、来源注册、多来源采集编排、各来源适配器（含 CFT 来源适配器）、提示词/分类/父系关系、API、前端浏览与检索、读取性能层 |
| **CFT（本项目）** | Civitai 社区 Gallery 的采集能力：远端 agent、下载管线、产物包（`bundle.json` + manifest + sha256 + 来源字段）、队列与 CLI、SSH 派发/拉取到交接目录；保持自己的模型/版本视角 |

- **图库唯一事实源在主项目**：CFT 不做统一资产库、跨来源去重、提示词分类/父系、搜索浏览前端、媒体存储/缩略图/缓存/读取优化、多来源总调度；也不在 CFT 内做「归位到模型目录 / 合并本地 `_gallery.json` / 入库」（原 §6.2 第 4 步归主项目适配器）。
- **CFT 交付给主项目的入口**：`docs/gallery-remote-artifact-contract.md` 定义的产物契约与交接目录 `<APP_DIR>/gallery_remote_inbox/<server_id>/<mid>_<vid>/`（校验通过才落位）。主项目加一个「CFT 来源适配器」，校验 bundle 后映射为统一资产即可，不需要依赖 CFT 代码。
- **三台服务器仍部署 CFT 这套 agent 包**，采集回来的包由 CFT 桌面端拉到交接目录，再由主项目适配器消费。
- **实施状态**：
  - Phase 1（已实现，提交 `7150ed57` / `7f0a1f06` / `2187bfe1`）：`gallery_pipeline.py`、`gallery_agent.py`、`gallery_agent_store.py`、`cft-gallery-agent`、`deploy/gallery-remote/`；下载轮询超时重连续传修复。
  - Phase 2 CFT 侧（已实现，提交 `d9e2a4ee`）：`gallery_remote.py`（SSH 派发/状态/拉取 + tar 安全解包 + bundle 校验 + 同步游标）、桌面 RPC `gallery_remote_status / gallery_remote_dispatch / gallery_remote_pull`、产物契约 v1（bundle `contract_version=1`、manifest `source/site_base/model_url/version_url`、条目 `media_uuid`）；`gallery_backfill_scan(include_failed)` / `gallery_backfill_start(retry_failed)` 支持重跑失败条目；桌面端 `run_archive` 拆分与单流下载助手合并为 `gallery_pipeline` 单一实现。
  - 本机桌面补抓进展（2027-01-02）：12-29 23:24 → 12-30 06:36 连续运行约 7 小时后因机器关机中断；已落盘 **1162 个模型**的 `_gallery.json`、**43,544 个媒体文件**（约 **191 GB**，分布在 `D:\C站`、`D:\ComfyUI_Mie_2026_V8.0\ComfyUI\models`、`E:\loras`）。2027-01-02 03:15 恢复补抓：剩余 **543 个模型**（338 个缺归档 + 205 个旧清单含失败条目重试；另有 239 个模型缺模型 ID 无法补抓）。
  - 已知衔接缺口：本机补抓产物直接落**模型同窝侧车**（`<本地主干>_gallery.json` + 媒体文件），不写交接目录；交接目录 `<APP_DIR>/gallery_remote_inbox` 只用于远端节点拉取（当前未配置 `gallery_remote_servers`，目录为空）。主项目适配器可先按契约文档 §1.1 扫描模型同窝清单；若只接受交接目录包，需在 CFT 增加「本地导出为 bundle 包」步骤（待主项目最新契约确认）。
  - 主项目已迭代多个版本，其最新导入契约/路径/接口尚未同步到本仓库（CFT 侧仍按契约 v1 输出）；对齐前不要假设主项目已消费这些产物。
  - 未做/待办：真实 Linux 服务器上执行 `install.sh` 与 SSH 冒烟（用户决定先不做）；桌面端「远端补抓」可视化面板（当前经 RPC/脚本使用）；主项目侧 CFT 来源适配器（主项目范围）；本地产物导出到交接目录（如需）。

## 1. 背景与目标

CFT 的「社区 Gallery 补抓」会为每个本地模型抓取 C 站社区 Gallery（前 20 个不同作者 × 每人前 10 条图片/视频），落盘到模型同窝并写 `<主干>_gallery.json`。桌面端现已具备：

- 高并发分段下载（IDM 风格：≥2MB 文件按 Range 分段，单文件最多 16 段；进程级全局连接预算 64，可配 4–128）；
- 元数据按作者并发查询（默认 4 路，可配 1–8）；
- 跨模型去重索引（按 C 站 image id / 媒体 uuid 命中已有文件时硬链接，不重复下载）；
- 取消即时生效（约 3 秒内停止并清理 `.tmp/.seg`）。

但补抓队列规模大（本机实测 1380 个待补模型），本机还要下模型、做别的事，长时间挂着不划算。目标：

1. 把「采集」搬到 3 台 24 小时开机的小型服务器上跑，利用 **3 条独立出口 IP** 并行（每台一个出口，各 64 连接预算，互不叠加到同一 IP）；
2. 本机（Windows 桌面端）只在开机时做「汇总归位」：把服务器已抓好的产物拉回本地、去重、合并清单、入库；
3. **服务器上的数据不删除**，本机可随时幂等重拉；
4. 全程符合 C 站抓取规范，不因并发提高而触发限流或封禁。

### 非目标（本方案不做）

- 不在服务器上运行桌面端 GUI / WebView；
- 不让服务器直接写本机磁盘或访问本机模型目录；
- 不替代本机现有的下载器、模型下载、媒体库逻辑；
- 不在服务器上保存用户的 C 站 API Key 明文到仓库或日志（仅服务器本地受限文件/环境变量）。

## 2. 服务器条件（已确认）

| 项 | 值 |
|---|---|
| 服务器数量 | 3 台，独立公网 IP（三条独立出口） |
| 存储 | 每台机械硬盘，数 TB 可用 |
| 常驻 | 24 小时开机 |
| 互通 | 支持 SSH（本机可 SSH 到三台） |
| 建议运行环境 | Linux + Python 3.10+（仅标准库，无第三方依赖） |
| 服务器间网络 | 未假设互通（默认按「三台互不依赖、由本机 SSH 控制」设计；如互通可升级为中心调度，见 §11） |

## 3. 总体架构

```
┌──────────────────────── 本机 Windows（桌面端 CFT）────────────────────────┐
│  gallery_backfill_scan（已有）：解析本地模型的 model_id / version_id        │
│  gallery_dispatch（新）：把待补 (mid, vid) 清单分发到 3 台服务器             │
│  gallery_pull（新）：开机/手动拉取产物 → 校验 → 归位 → 合并清单 → 更新索引   │
│  SSH 客户端（本机主动出站；服务器零公网入站端口）                             │
└───────────────┬──────────────────────┬──────────────────────┬─────────────┘
                │ SSH                  │ SSH                  │ SSH
      ┌─────────▼─────────┐  ┌─────────▼─────────┐  ┌─────────▼─────────┐
      │ 服务器 A（出口 1）  │  │ 服务器 B（出口 2）  │  │ 服务器 C（出口 3）  │
      │ cft-gallery-agent │  │ cft-gallery-agent │  │ cft-gallery-agent │
      │ 队列/状态/产物仓库  │  │ 队列/状态/产物仓库  │  │ 队列/状态/产物仓库  │
      │ 本地去重索引+硬链接 │  │ 本地去重索引+硬链接 │  │ 本地去重索引+硬链接 │
      └───────────────────┘  └───────────────────┘  └───────────────────┘
```

- **每台服务器跑一个「采集节点」**（`cft-gallery-agent`）：常驻 Python 进程（或 systemd 服务），独占本机队列、产物目录、去重索引；不依赖其他服务器。
- **本机是唯一控制端**：通过 SSH 分发任务、查询状态、拉取产物。三台服务器不需要开放任何公网入站端口，也不需要互相能连通。
- 任务粒度是**模型**（`model_id + version_id`）：同一个模型只进入一台服务器的队列，不会三台重复抓。
- 本机不传本地路径；服务器只认 C 站 `model_id / version_id`，产物文件名用稳定主干 `m<mid>_v<vid>`，归位时由本机按本地真实主干重命名。

## 4. 复用与代码边界

> 字段级的数据格式、函数签名、依赖闭包与示例代码见配套文档 `docs/gallery-remote-server-context.md` §4–§9；本节只列边界。

### 4.1 直接复用（已是纯逻辑、无桌面依赖）

| 模块 | 作用 |
|---|---|
| `gallery_archive.py` | tRPC `image.getInfinite` 抓取（`collect_top_authors` / `fetch_author_items` / `fetch_gallery`）、条目归一化（`normalize_item`）、文件名（`gallery_filename`）、清单（`build_manifest`）、去重索引（`load_index` / `save_index` / `index_lookup` / `index_record` / `seed_index_from_manifest` / `media_uuid` / `item_keys`）、侧车枚举（`collect_sidecars`） |
| `gallery_download.py` | 分段下载器 `SegmentedFetcher`（HEAD 探测 → Range 分段 → 校验 `Content-Range` → 合并 → 原子替换；429/5xx 退避 + `Retry-After`；取消 0.5s 内生效）、`get_fetcher(budget)` 进程级预算单例 |
| `civitai_api.py` | `CivitaiAPI`（tRPC 查询、`trpc_query` 2 次尝试退避）、`build_opener(proxy, verify)` |
| `http_retry.py` | 失败分类（429/5xx/网络可重试，401/403/404 不重试）、`Retry-After` 解析、指数退避 |
| `config.py` 默认值 | `gallery_top_authors=20`、`gallery_per_author=10`、`gallery_include_videos=True`、`gallery_nsfw_all=True`、`gallery_download_workers=24`、`gallery_download_connections=64`、`gallery_meta_workers=4` |

### 4.2 需要抽离（桌面端与服务器共用一份）

现在单模型归档流程写在 `webui.Api._gallery_archive_run` 里（依赖 `self.cfg`、`self._gallery_archive_index()`、`_download_image_limited` 等）。需要抽成独立模块 `gallery_pipeline.py`：

```
run_archive(cfg, fetcher, target_dir, trunk, model_id, version_id, progress=None, cancel=None) -> stats
```

职责：抓取元数据（`fetch_gallery`，带 `client_factory` 并发 4 路）→ 逐条去重（`index_lookup`）→ 视频/图片下载（分段/单流回退，均占全局预算）→ 魔数校验 → 记录索引 → 写 `<trunk>_gallery.json`。桌面端 `_gallery_archive_run` 改为薄包装，行为与测试保持不变；服务器 agent 直接调用同一函数。

### 4.3 需要新增

- 服务器端：`cft-gallery-agent`（队列、租约/重试、状态、产物目录、HTTP/CLI 接口）、部署脚本与 systemd 单元；
- 本机端：`gallery_dispatch`（切分/分发任务）、`gallery_pull`（拉取、校验、归位、合并、同步游标）、桌面端「远端补抓」面板（提交、状态、同步按钮、开机自动同步）。

## 5. 服务器端设计

### 5.1 目录布局（每台）

```
/opt/cft-gallery/                 # 程序目录（随包携带仓库模块的固定版本，见 §10）
  agent.py                        # 采集节点入口
  config.json                     # 本机私有：api_key、site_domain、连接预算、目录、磁盘阈值（chmod 600）
/var/lib/cft-gallery/
  queue.sqlite3                   # 任务队列：tasks(mid, vid, state, attempts, lease_until, error, updated_at)
  index.json                      # 去重索引（与桌面端 gallery_archive_index.json 同格式）
  artifacts/<mid>_<vid>/          # 产物：<trunk>_gallery.json + <trunk>_gallery_NNN.<ext> + bundle.json
  state.json                      # 运行状态快照（当前任务、进度、速率、最近错误）
```

- `trunk = m<mid>_v<vid>`（稳定、与本地模型文件名无关）。
- `bundle.json`（服务器附加，不回传到桌面 `_gallery.json`）：`{server_id, model_id, version_id, created_at, files: [{name, size, sha256}]}`，供本机拉取时逐文件校验。
- 产物目录只增不删；失败/取消的模型不写 `<trunk>_gallery.json`（与本机现行为一致：取消不写清单，下次重跑从缺失条目继续）。

### 5.2 任务状态机

```
pending ──认领──> running ──成功──> done
   ▲                │
   │                ├─失败（可重试，attempts < N，退避）──> pending
   │                ├─失败（耗尽）──> failed
   │                └─取消──> cancelled
   └── 本机重新分发（failed / 未完成且服务器离线）
```

- 队列持久化在 `queue.sqlite3`；agent 重启后恢复 `running`（超过租约时间未心跳的任务回到 `pending`）。
- 重复提交同 `(mid, vid)`：`done` 直接返回已完成；`running`/`pending` 幂等忽略。
- 磁盘保护：可用空间低于 `min_free_gb`（建议 200GB）时停止认领新任务，状态 `paused_disk`，本机可看到。

### 5.3 采集节点接口（两种访问方式，任选其一）

方式 A（推荐，零入站端口）：本机通过 SSH 执行 agent 子命令，输出 JSON：

```
ssh server-a cft-gallery submit --json -     # stdin: {"tasks":[{"model_id":"...","version_id":"..."}]}
ssh server-a cft-gallery status --json
ssh server-a cft-gallery artifacts --json
ssh server-a cft-gallery cancel
```

方式 B：agent 在本机回环监听 HTTP（`127.0.0.1:PORT`），本机通过 `ssh -L` 隧道访问：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | `{ok, version, server_id}` |
| POST | `/tasks` | `{tasks:[{model_id, version_id}]}` → `{queued, skipped}` |
| GET | `/tasks?state=done|pending|running|failed` | 任务列表 |
| GET | `/state` | `{running, current, detail, done, failed, pending, disk_free, rate, last_error}` |
| POST | `/cancel` | 取消当前任务并清空队列（清理 `.tmp/.seg`） |
| GET | `/artifacts` | 已完成 `(mid, vid)` 列表 + `bundle.json` 摘要 |

产物文件传输直接用 `rsync -az --partial`（或 `ssh ... tar -C ... -cf -` 管道），不经过 HTTP 层，避免大文件经隧道内存转发。

### 5.4 并发与合规参数（每台独立执行）

| 参数 | 默认 | 说明 |
|---|---|---|
| `gallery_download_connections` | 64 | 每台全局连接预算（4–128）；三台独立 IP 各 64，不叠加到同一 IP |
| `gallery_download_workers` | 24 | 同时处理的条目数 |
| `gallery_meta_workers` | 4 | tRPC 按作者查询并发（约 2 req/s） |
| `gallery_top_authors` / `gallery_per_author` | 20 / 10 | 与桌面端同口径 |
| `gallery_include_videos` / `gallery_nsfw_all` | True / True | 与桌面端同口径 |

- 只对 `image.civitai.com` 的静态文件发 Range 请求；元数据走 C 站 tRPC + API Key；
- 429/408/5xx 指数退避并尊重 `Retry-After`（`http_retry`）；401/403/404 不重试；
- 元数据无体积（`size=0`）的媒体先 HEAD 探测，≥2MB 走分段，避免单流慢拖；
- 取消后不写清单、清理 `.tmp/.seg`；单模型总时限沿用桌面端 3600s。

### 5.5 服务器端去重

- 每台维护自己的 `index.json`（`id:<image_id>` 与 `uuid:<uuid>` → `{path, size, type, url, at}`，与桌面端同格式）；
- 命中其它模型已下载的媒体 → 硬链接（同盘，`os.link`，失败回退复制），不重复下载；
- 三台之间默认不共享索引（避免服务器间依赖）；跨台重复由本机归位时二次去重，且服务器数据不删，可接受少量重复存储；如三台互通可在阶段 3 同步索引（见 §11）。

## 6. 本机端设计

### 6.1 任务清单与分发（gallery_dispatch）

1. 读取本机扫描结果（`gallery_backfill_scan` 的 `with_ids`：`(path, model_id, version_id)`），排除本机已有完整 `_gallery.json` + 文件的模型；
2. 只把 `(mid, vid)` 发给服务器（不含本地路径）；按 `hash(mid)` 或轮转切成 3 份，经 SSH 提交到三台队列（单模型只进一台）；
3. 记录分发账 `gallery_dispatch_state.json`：`{mid_vid: {server, submitted_at}}`；
4. 某台离线/失败：本机把该台 `pending/failed` 任务重新分配给其他在线服务器（幂等，服务器按 `(mid, vid)` 去重）。

### 6.2 拉取到交接目录（gallery_pull）

> 分工定案（§0）后，CFT 侧只做到「校验通过的交接目录」；原第 4 步「归位到模型目录 / 合并本地清单 / 更新本地索引 / 入库」归主项目 CFT 来源适配器，CFT 不做。

触发：桌面端 RPC `gallery_remote_pull(servers=None, limit=0)`（可脚本/主项目调用；当前无 UI 面板）。

流程（已实现于 `gallery_remote.py`）：

1. 逐台 `ssh ... cft-gallery artifacts --json`，与本地同步游标 `gallery_remote_sync.json` 比对（按 `bundle_sha256`），得到未同步/已更新的 `(server, mid, vid)`；
2. `ssh ... tar -C /var/lib/cft-gallery/artifacts -cf - <mid>_<vid>` 流式拉取到 `_staging/` 并安全解包（只接受 `<key>/<文件名>` 普通文件，拒绝路径穿越/链接/非常规条目）；
3. 按 `bundle.json` 校验每个文件大小 + sha256、manifest 一致、无多余文件、`contract_version` 受支持；不一致则进 `_failed/` 并记录失败；
4. 校验通过后原子移动到交接目录 `<inbox>/<server_id>/<mid>_<vid>/`（`<inbox>` 默认 `<APP_DIR>/gallery_remote_inbox`，可配置 `gallery_remote_inbox_dir`），供主项目适配器读取（契约见 `docs/gallery-remote-artifact-contract.md`）；
5. 记录同步游标 `{server_id: {artifacts: {mid_vid: {synced_at, bundle_sha256, files, bytes, item_count}}}}`；
6. 服务器数据不删：可重复拉取（幂等）；本机误删也能从服务器恢复；远端包更新（`bundle_sha256` 变化）时重新拉取并整体替换交接目录对应包。

### 6.3 本机与服务器的 SSH 约定

- 本机使用系统 `ssh`/`rsync`（Windows 10+ 自带 OpenSSH），密钥登录、`BatchMode=yes`，不在命令行传密码；
- 桌面端保存服务器清单（别名/host/port/user/identity_file），不保存明文密码；私钥留在 `~/.ssh` 或系统凭据库；
- 服务器端只需要一个受限用户（如 `cft`）对 `/opt/cft-gallery` 与 `/var/lib/cft-gallery` 有权限；SSH 仅允许该用户 + 密钥登录。

## 7. 端到端数据流

1. 本机 `gallery_backfill_scan` 得到 1400 个 `(mid, vid)` → 切 3 份 → SSH 提交到 A/B/C；
2. 每台 agent 串行处理队列：元数据（4 路并发，约 10–15s/模型）→ 下载（分段并发，10–15MB/s 爆发 10–40s）→ 写 `artifacts/<mid>_<vid>/` 与 `bundle.json` → 下一个；
3. 本机开机 → `gallery_pull` → 逐台 rsync 已完成产物 → 校验 → 按 mid 归位到模型同窝 → 合并 `_gallery.json` → 更新 `gallery_archive_index.json` → 记录游标；
4. 下次开机只拉新增；服务器上保留全部历史。

## 8. 去重、幂等与冲突处理

| 场景 | 处理 |
|---|---|
| 同一媒体出现在多个模型的 Gallery | 服务器：本机索引命中 → 硬链接；本机：归位时再查本地索引 → 硬链接/跳过 |
| 本机已有同一模型的 `_gallery.json` | 按 image id 合并 items，保留已有文件与状态；新条目追加，索引去重 |
| 两台服务器都抓了同一模型（重派/重复提交） | 服务器按 `(mid, vid)` 幂等；本机归位按 image id 去重，先到先得，不覆盖已有文件 |
| 本机没有对应模型 | 放 `待归位/<mid>_<vid>/`，模型出现后自动归位 |
| 拉取中断/校验失败 | `rsync --partial` 续传；sha256 不符重拉；不写半成品 manifest（原子替换） |
| 重复拉取 | 游标 + 幂等归位，不重复落盘 |

## 9. 安全与合规清单

- 服务器零公网入站端口（只用 SSH 出站/隧道）；SSH 密钥登录、禁密码；
- API Key 只在服务器本地 `config.json`（600）或环境变量，不进日志、不进仓库、不进状态接口；
- 服务器只接受数字 `model_id/version_id`，文件名由 `gallery_filename` 生成，拒绝任意路径；
- 本机拉取逐文件校验 sha256；manifest 原子写入；
- 合规参数见 §5.4：每出口 64 连接、元数据 4 并发、429/5xx 退避 + `Retry-After`、只对 `image.civitai.com` 发 Range；
- 服务器数据只增不删（磁盘水位到阈值自动暂停认领）。

## 10. 部署与版本绑定

- 服务器端程序随仓库携带固定提交的 `gallery_archive.py`、`gallery_download.py`、`civitai_api.py`、`http_retry.py`（或从 fork 拉取固定 tag），避免桌面端/服务器逻辑漂移；
- 提供 `deploy/` 脚本：`install.sh`（创建用户/目录、复制程序、写 systemd 单元、生成 config 模板）、`cft-gallery.service`；
- 升级：本机 `ssh server ... update` 替换程序目录（保留 `/var/lib/cft-gallery` 数据），重启服务；
- 依赖：Python 3.10+ 标准库（`sqlite3`、`urllib`、`http.server`、`threading`、`concurrent.futures`、`hashlib`、`json`）；无需 pip 安装。

## 11. 分阶段实施

| 阶段 | 内容 | 验收 | 状态 |
|---|---|---|---|
| Phase 1（MVP） | 抽 `gallery_pipeline.py`（桌面端回归不变）；服务器 `agent.py`（SQLite 队列、单机运行、产物 `mid_vid`、bundle.json）；本机 `gallery_remote.py`（SSH 提交/状态/tar 拉取到交接目录/校验） | 单台服务器跑模型 → 本机 pull 到交接目录并校验通过；重复 pull 幂等；取消无残留 | 已实现（`7150ed57` / `7f0a1f06` / `2187bfe1`；真实服务器部署待安排） |
| Phase 2（三台 + 契约） | 三台并行分发、失败重派、磁盘水位；交接目录 + 产物契约 v1（bundle `contract_version`/来源字段）；桌面 RPC `gallery_remote_*`；主项目 CFT 来源适配器（主项目侧） | 三台同时跑，单机状态可见；关掉一台其任务可重派；主项目适配器能校验并映射交接目录产物 | CFT 侧已实现；真实服务器冒烟与主项目适配器待做；桌面 UI 面板未做 |
| Phase 3（增强） | 三台互通时的中心调度/共享索引（可选）、按 429 自适应降并发、统计报表、失败模型补跑 | 吞吐与稳定性达标，429 退避日志可查 | 待做（`gallery_backfill_start(retry_failed=True)` 已支持桌面侧重跑失败条目） |

## 12. 接口草案（供对接项目参考）

### 12.1 产物包

```
artifacts/<mid>_<vid>/
  m<mid>_v<vid>_gallery.json        # 与桌面端 _gallery.json 同结构（v/model_id/version_id/fetched_at/items/...）
  m<mid>_v<vid>_gallery_001.jpg     # 媒体文件（编号与 manifest items[].index 对应）
  m<mid>_v<vid>_gallery_002.mp4
  bundle.json                       # {contract_version, source, server_id, model_id, version_id, manifest, site_base, created_at, files:[{name,size,sha256}]}
```

完整字段表、来源字段与适配器映射步骤见 `docs/gallery-remote-artifact-contract.md`（产物契约 v1）。`bundle.json` 不回传到桌面 `<主干>_gallery.json`；CFT 拉取只做校验并落到交接目录，映射为统一资产由主项目适配器负责。

### 12.2 任务条目

```json
{"model_id": "2458426", "version_id": "2836417"}
```

### 12.3 状态快照（`status --json` / `GET /state`）

```json
{
  "ok": true, "server_id": "srv-a", "version": "0.1.0",
  "running": true, "current": {"model_id": "2458426", "version_id": "2836417", "detail": "34/178 条"},
  "pending": 1200, "done": 12, "failed": 1, "cancelled": 0,
  "disk_free_gb": 3200, "paused_disk": false,
  "last_error": ""
}
```

## 13. 默认值与待确认项

已按建议确定（如无异议按此实施）：

- 三台服务器互不依赖，本机 SSH 控制（零入站端口）；SSH 用密钥登录；
- 每台：下载连接预算 64、条目并发 24、元数据并发 4、磁盘阈值 200GB；
- 归位规则：只归位到本机已存在的模型（按 mid 匹配），本机没有的先放 `待归位/`；
- 回传产物不自动进媒体库（`media_library`），由用户现有「扫描入库」流程处理；如需自动入库可加开关。

需要对接方/运维确认：

- 三台服务器的 Linux 发行版与 Python 版本（建议 3.10+）、是否有 systemd；
- SSH 用户名/端口/密钥（本机侧配置，不进仓库）；
- 是否希望服务器端 `config.json` 的 API Key 由本机 SSH 写入（推荐）还是手工放置；
- 是否有现成的任务队列/对象存储/调度服务需要对接（如有，按 §12 接口替换传输层即可）。
