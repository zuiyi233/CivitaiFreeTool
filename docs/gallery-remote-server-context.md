# 对接上下文：CivitaiFreeTool 社区 Gallery 项目基础信息与接口契约

配套文档：`docs/gallery-remote-server-plan.md`（远端采集服务器方案）· `docs/gallery-remote-artifact-contract.md`（产物契约 v1：bundle/manifest/来源字段/适配器映射）· 仓库：`zuiyi233/CivitaiFreeTool`（fork）· 分支 `feat/related-models-catalog` / `main` · 当前提交 `d9e2a4ee`（2027-01-02；Phase 1 `7150ed57`/`7f0a1f06`/`2187bfe1`，Phase 2 `d9e2a4ee`）

本文给「服务器端采集节点」的开发方（含 AI 助手）提供本项目的必要上下文：项目是什么、现有 Gallery 功能怎么跑、数据格式、关键模块 API、依赖闭包、不可破坏的契约、踩过的坑与测试方法。读完应能独立实现 `cft-gallery-agent` 而不需要先读整个桌面端仓库。

---

## 1. 项目一句话

**CivitaiFreeTool（CFT）** 是一个 Windows 本地桌面工具（Python 3.12 + pywebview + PyInstaller，以标准库为主），用于下载/管理 Civitai 模型、查看与归档示例图、社区 Gallery 等；本 fork 的桌面版本轨为 2.17.0。仓库里的 Gallery 相关模块是**纯 Python 标准库、无桌面依赖**，可直接在 Linux 服务器上复用。

- 仓库地址：`https://github.com/zuiyi233/CivitaiFreeTool`（fork；`origin` 即此仓库）
- 拉代码：`git clone -b feat/related-models-catalog https://github.com/zuiyi233/CivitaiFreeTool.git`（或直接取提交 `d9e2a4ee` 的这几个文件，见 §6 依赖闭包）
- 运行环境：桌面端 Windows + Python 3.12；服务器端建议 Linux + Python 3.10+，**零第三方依赖**（`sqlite3`、`urllib`、`http.server`、`threading`、`concurrent.futures`、`hashlib`、`json` 等标准库即可）
- 与 Gallery 相关的提交（按时间）：
  - `b8230e4e` 社区 Gallery 并发下载 + 跨模型去重
  - `c8220fce` 高并发分段下载（IDM 风格，64 连接预算）
  - `7b45793d` 图片也走分段（≥2MB 分段，单文件最多 16 段）
  - `54a9cb88` 取消即时生效（0.5s 轮询读 + 回退单连接可取消）
  - `34a467cf` 元数据按作者并发查询（默认 4 路）+ 无体积媒体先 HEAD 探测再分段
  - `c73ff4d1` 远端采集服务器方案文档
  - `dbdf299e` 对接上下文文档
  - `7150ed57` Phase 1：`gallery_pipeline.py` + `gallery_agent.py` + `gallery_agent_store.py` + `cft-gallery-agent` + `deploy/gallery-remote/`（TasksMax=1024、SIGTERM/SIGINT 优雅停止）
  - `7f0a1f06` 打包显式包含 `gallery_pipeline`
  - `2187bfe1` 下载轮询超时后重连续传（修复大文件/视频约半数失败）
  - `d9e2a4ee` Phase 2：产物契约 v1（`contract_version=1`、来源字段、`media_uuid`）+ `gallery_remote.py`（SSH 派发/拉取交接）+ `gallery_remote_*` RPC + `retry_failed` + 重构

---

## 2. 现有 Gallery 功能（桌面端）怎么跑

桌面端本地 HTTP 桥：`POST http://127.0.0.1:47531/api/rpc`，body `{"method": "<名字>", "args": [...]}`，响应 `{"result": "<JSON 字符串>"}`。

| RPC 方法 | 作用 |
|---|---|
| `gallery_backfill_scan(include_failed=False)` | 只读扫描本地缺归档的模型。返回 `{ok, total, missing, retryable, with_ids, items:[{path, name, model_id, version_id, has_manifest, gallery_files, failed_items, retryable, has_ids}]}`（items 截断 2000 条）；`include_failed=True` 时把已有清单但含未落盘条目的模型也列入 |
| `gallery_backfill_start(paths=[], limit=0, retry_failed=False)` | 后台线程批量补抓；`paths=[]` 表示全部缺失模型，`limit>0` 限制前 N 个；`retry_failed=True` 时含失败条目的模型也重跑（已有文件计 `exists`）。返回 `{ok, started, total, skipped_no_id}` |
| `gallery_backfill_state` | `{ok, running, total, done, succeeded, failed, skipped, current, detail, msg, results, started_at}`；`results[-50:]` 每条 `{path, name, ok, total, downloaded, duplicate, exists, failed, skipped, msg}` |
| `gallery_backfill_cancel` | 置取消事件；当前模型不写清单、清理 `.tmp/.seg`，循环在模型间退出 |
| `gallery_remote_status()` | 远端节点状态 + 交接目录摘要（`gallery_remote.py`） |
| `gallery_remote_dispatch(tasks=None, paths=None, limit=0)` | 派发 `(model_id, version_id)` 到远端队列（未配置 `gallery_remote_servers` 时返回错误） |
| `gallery_remote_pull(servers=None, limit=0)` | 拉取远端已完成产物到交接目录并按 `bundle.json` 校验 |
| `get_config` | 读取当前配置（含 `api_key` 等，服务器侧不要暴露给前端） |

单模型归档流程（`gallery_pipeline.run_archive`；`webui.Api._gallery_archive_run` 已改为薄包装，见 §7）：

1. 读配置 `cfg`，构造 `client = CivitaiAPI(api_key, 20, proxy, verify, site_base=site_domain)`；
2. `gallery_archive.fetch_gallery(client, mid, vid, top_authors, per_author, browsing_level, include_videos, site_base, client_factory=..., author_workers=4)` 拿元数据（每线程独立 `CivitaiAPI` 实例，因为同一 client 的 `_request` 有锁会串行）；
3. 逐条：
   - 若本地已有目标文件且 size>0 → `status="exists"`，记索引；
   - 查去重索引 `index_lookup`，命中其它模型的已落盘文件 → 硬链接（`os.link`，失败回退 `shutil.copy2`）→ `status="duplicate"`，记索引；
   - 视频：`fetcher.fetch(opener, url, dest, headers={UA, Referer}, max_bytes=video_cap, deadline, cancel, size_hint=entry["size"], fallback=lambda: _download_video(..., cancel=cancel))`；
   - 图片：`fetcher.fetch(..., max_bytes=image_cap, deadline, cancel, size_hint=entry["size"], fallback=lambda: _download_image_limited(..., meta=meta, cancel=cancel))`；分段路径返回 ok 且 `segments>1` 时校验图片魔数；`too_large`（`res.reason=="too_large"` 或 `meta["reason"]=="too_large"`）→ 改显示档 URL（`_image_display_fallback`，`image_gallery.display_url(width, quality)`）再走一遍 → `status="downscaled"`；
   - 成功 → `index_record(index, entry, dest, size)`，`status="downloaded"`；
   - 取消 → `status="skipped", error="已取消"`；
4. 写 `<trunk>_gallery.json`（`gallery_archive.build_manifest(...)`，原子写；取消时不写）；
5. 统计 `stats = {total, downloaded, exists, failed, skipped, downscaled, duplicate, authors, msg}`。

其他约束：

- 单模型总时限 `_GALLERY_TOTAL_BUDGET_S = 3600` 秒；`_GALLERY_GATE = threading.Semaphore(2)` 限制桌面端同时最多 2 个归档（补抓是单线程循环）。
- `deadline = time.monotonic() + 3600`，每个条目开始前检查剩余时间，剩余 ≤1s 返回 `status="timeout"`。
- 磁盘不足/目录不可写/落点是符号链接或 junction → `skipped`。
- 目录可写性检查 `_fill_root_writable`：拒绝 reparse point / symlink。
- 图片体积上限 `image_max_mb`（默认 20MB），视频 `video_max_mb`（默认 100MB）；视频超限直接失败（不降级）；图片超限改显示档（`gallery_display_width` 默认 1440、`gallery_display_quality` 默认 80）。

---

## 3. 配置项（`config.py#DEFAULTS` 与 Gallery 相关的部分）

| 键 | 默认 | 范围/说明 |
|---|---|---|
| `api_key` | `""` | Civitai API Key（Bearer）；缺失时 `trpc_query` 返回 `status="no_key"`，不发请求 |
| `site_domain` | `"civitai.red"` | 站点根（可写 `civitai.red` 或 `https://...`）；公开 API 与 tRPC 共用同一根。实测 `.red` 约 1–2s，`.com` 经代理可能 6–15s |
| `proxy_enabled` / `proxy_address` / `ssl_verify` | `False` / `"127.0.0.1:7897"` / `True` | 出站代理（`build_opener(proxy, verify)`） |
| `gallery_top_authors` | 20 | 1–100，点赞最高的不同作者数 |
| `gallery_per_author` | 10 | 1–50，每个作者取前 N 条（图片+视频） |
| `gallery_include_videos` | `True` | 是否包含视频 |
| `gallery_nsfw_all` | `True` | True → `browsing_level=31`；False → `3` |
| `gallery_download_workers` | 24 | 1–64，同时处理的条目数（桌面端/服务器端同口径） |
| `gallery_download_connections` | 64 | 4–128，进程级全局连接预算（分段连接 + 单流回退共享） |
| `gallery_meta_workers` | 4 | 1–8，tRPC 按作者查询并发数 |
| `image_max_mb` | 20 | 1–2000，单张图体积上限 |
| `video_max_mb` | 100 | 1–4096，单个视频体积上限 |
| `gallery_display_width` / `gallery_display_quality` | 1440 / 80 | 256–4096 / 40–100，原图超限时的显示档参数 |

服务器端 `config.json` 建议直接沿用同名键；预算默认值：每台 64 连接 / 24 条目 / 4 元数据并发。

---

## 4. 数据格式（字段级契约，不可破坏）

### 4.1 `<trunk>_gallery.json`（manifest v1）

```json
{
  "v": 1,
  "model_id": "2458426",
  "version_id": "2836417",
  "fetched_at": 1798540612.37,
  "procedure": "image.getInfinite",
  "sort": "Most Reactions",
  "period": "AllTime",
  "browsing_level": 31,
  "top_authors": 20,
  "per_author": 10,
  "include_videos": true,
  "status": "ok",
  "error": "",
  "authors": ["Lostcut", "navimixu"],
  "items": [
    {
      "id": 143076278,
      "type": "image",
      "author": "Lostcut",
      "name": "img_10.png",
      "url": "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/<uuid>/original=true/img_10.png",
      "ext": "png",
      "width": 1024, "height": 1536, "nsfw_level": 8,
      "likes": 110, "hearts": 5, "comments": 1, "views": 50,
      "size": 3487980, "duration": 0,
      "created_at": "2026-10-01T00:00:00.000Z",
      "post_id": 910,
      "page_url": "https://civitai.red/images/143076278",
      "index": 1,
      "file": "m2458426_v2836417_gallery_001.png",
      "status": "downloaded",
      "error": ""
    }
  ]
}
```

- `build_manifest(model_id, version_id="", authors=None, items=None, fetched_at=None, top_authors=20, per_author=10, browsing_level=31, include_videos=True, status="ok", error="")` 生成上述顶层结构（`procedure/sort/period` 固定为 `image.getInfinite` / `Most Reactions` / `AllTime`）。
- `normalize_item(item, author="", site_base="https://civitai.com")` 产出 `items[]` 的前 18 个字段（到 `page_url` 为止，`index` 由 `fetch_gallery` 追加）。
- 归档时每条再追加：`index`（从 1 起的整数，等于 `gallery_filename` 里的序号）、`file`（落盘文件名）、`status`、`error`。
- `items[].status` 枚举：`downloaded`（新下载）、`downscaled`（显示档）、`exists`（目标文件已存在）、`duplicate`（去重命中硬链接）、`failed`、`skipped`（磁盘不足/链接/取消）、`timeout`（超总时限）。统计口径：`downloaded/downscaled/exists/duplicate` 分别计数；`skipped/timeout` 计入 `skipped`；其余计入 `failed`。
- `items[].error`：失败原因（中文短句），成功为空串。
- 桌面端读取时只认 v1 字段；服务器产物目录的 `bundle.json` 不要混进 manifest。

### 4.2 文件命名

- manifest：`<trunk>_gallery.json`（`MANIFEST_SUFFIX = "_gallery.json"`）
- 媒体：`gallery_filename(trunk, index, ext)` → `<trunk>_gallery_NNN.<ext>`（`FILE_TAG = "_gallery_"`，序号 3 位补零，从 1 起）
- `ext` 白名单：图片 `jpg/jpeg/png/webp/gif/avif/bmp`（`jpeg` 归一成 `jpg`），视频 `mp4/webm/mov/mkv/avi`；不在白名单按类型回退 `jpg` / `mp4`。
- 服务器产物用稳定主干 `trunk = "m<mid>_v<vid>"`；桌面端归位时用本地模型真实主干（`os.path.splitext(模型文件名)[0]`）重新生成文件名，并改写 `items[].file`。
- 桌面端判断侧车归属：`gallery_archive.is_gallery_suffix(text)`、`gallery_archive.collect_sidecars(model_path)`。

### 4.3 去重索引 `gallery_archive_index.json`（v1）

```json
{
  "v": 1,
  "items": {
    "id:143076278": {
      "path": "E:\\loras\\[MMH3] Video Age Slider\\MMH3-VideoAgeSlider-V1_gallery_008.mp4",
      "size": 19563881,
      "type": "video",
      "url": "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/<uuid>/original=true/dlss_ups_00008-audio.mp4",
      "at": 1798542966.17
    },
    "uuid:4d78c103-3517-46d4-a071-bbcd76849122": { "…": "同一条目" }
  }
}
```

- 键：`id:<image_id>`（主）+ `uuid:<uuid>`（兜底，从 CDN URL 正则 `image\.civitai\.com/[^/]+/([0-9a-fA-F-]{36})/` 取，小写）。
- API：`media_uuid(url)`、`item_keys(item)`、`new_index()`、`load_index(path)`（缺失/损坏回空索引）、`save_index(path, index)`（同目录 `.tmp` + `os.replace` 原子写）、`index_lookup(index, item)`（命中还要求文件存在且 size>0）、`index_record(index, item, path, size=0)`（写 id+uuid 两键，`path` 用 `os.path.abspath`）、`seed_index_from_manifest(index, manifest_path)`（把已有 manifest 里 `downloaded/downscaled/exists/duplicate` 的条目补进索引）。
- 桌面端索引文件在 `config.APP_DIR/gallery_archive_index.json`（用户机器为 `L:\CivitaiFreeTool-main\dist\gallery_archive_index.json`，当前约 9800 键），已列入 `app_state.py#STATE_FILES` 与 `data_storage.py#JSON_NAMES`。
- 服务器端每台维护自己的 `index.json`（同格式）；命中其它模型已下载文件就硬链接（`os.link`，失败回退 `shutil.copy2`），不重复下载。

### 4.4 服务器产物包（契约 v1，已实现）

```
artifacts/<mid>_<vid>/
  m<mid>_v<vid>_gallery.json      # 同 4.1，trunk = m<mid>_v<vid>
  m<mid>_v<vid>_gallery_001.jpg
  m<mid>_v<vid>_gallery_002.mp4
  bundle.json                     # 服务器附加：不回传到桌面 manifest
```

```json
{
  "contract_version": 1,
  "source": "civitai-community-gallery",
  "server_id": "srv-a",
  "model_id": "2458426",
  "version_id": "2836417",
  "manifest": "m2458426_v2836417_gallery.json",
  "site_base": "https://civitai.com",
  "created_at": 1798540612.37,
  "files": [
    {"name": "m2458426_v2836417_gallery.json", "size": 12345, "sha256": "…"},
    {"name": "m2458426_v2836417_gallery_001.jpg", "size": 3487980, "sha256": "…"}
  ]
}
```

---

## 5. 关键模块 API（签名与返回）

### 5.1 `gallery_archive.py`（纯逻辑，stdlib + `civitai_api`）

```python
PROCEDURE = "image.getInfinite"; SORT = "Most Reactions"; PERIOD = "AllTime"
BROWSING_LEVEL_ALL = 31
CDN_BASE = "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA"
PAGE_LIMIT = 100
DEFAULT_TOP_AUTHORS = 20; DEFAULT_PER_AUTHOR = 10; DEFAULT_MAX_PAGES = 5; DEFAULT_META_WORKERS = 4
MANIFEST_SUFFIX = "_gallery.json"; FILE_TAG = "_gallery_"

collect_top_authors(client, model_id, version_id="", top_authors=20, max_pages=5,
                    browsing_level=31) -> {"status", "error", "authors", "pages", "scanned"}
fetch_author_items(client, model_id, version_id="", author="", limit=10,
                   browsing_level=31) -> {"status", "error", "items"}
fetch_gallery(client, model_id, version_id="", top_authors=20, per_author=10, max_pages=5,
              browsing_level=31, include_videos=True, site_base="https://civitai.com",
              client_factory=None, author_workers=4)
    -> {"status", "error", "authors", "pages", "scanned", "author_status": {author: status}, "items"}
normalize_item(item, author="", site_base="https://civitai.com") -> dict
gallery_filename(trunk, index, ext) -> "<trunk>_gallery_NNN.<ext>"
is_gallery_suffix(text) -> bool
collect_sidecars(model_path) -> [(abs_path, suffix)]
build_manifest(model_id, version_id="", authors=None, items=None, fetched_at=None,
               top_authors=20, per_author=10, browsing_level=31, include_videos=True,
               status="ok", error="") -> dict
media_uuid(url) -> str
item_keys(item) -> ["id:<id>", "uuid:<uuid>"]
new_index() / load_index(path) / save_index(path, index)
index_lookup(index, item) -> entry|None
index_record(index, item, path, size=0) -> entry
seed_index_from_manifest(index, manifest_path) -> int
```

- `fetch_gallery`：先 `collect_top_authors`（最多 `max_pages` 页，每页 `limit=100`；只传 `modelId` 排序不生效，必须带 `modelVersionId` 才按 `Most Reactions` 排序；第一页不足 `top_authors` 个作者才用 `nextCursor` 翻页），再逐作者 `fetch_author_items`（`username` + `limit=per_author`）。
- 并发：`client_factory` 非空且 `author_workers>1` 且作者数>1 时用 `ThreadPoolExecutor` 并发（每个作者新建一个 client，结果顺序保持 `authors` 顺序）；`client_factory=None` 时串行用传入的 `client`（测试路径）。单个作者查询异常 → `{"status": "error", "error": str(exc)[:160], "items": []}`，不抛错。
- `status` 值：`ok | bad_id | unauthorized | rejected | rate_limited | http_error | shape | no_key | error`。
- `normalize_item` 的 CDN 直链：`f"{CDN_BASE}/{uuid}/original=true/{urllib.parse.quote(name, safe='')}"`；`uuid`/`name` 任一为空则 `url=""`；`page_url = f"{site_base}/images/{id}"`；`ext` 来自 `name` 后缀（见 4.2）。
- `collect_top_authors` 只返回作者名；条目内容来自 `fetch_author_items`（按 `username` 过滤并保留 `_author_of(it)` 为空或等于该作者的项）。

### 5.2 `gallery_download.py`（stdlib only，分段下载器）

```python
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) CivitaiFreeTool/1.4"
CHUNK = 256*1024; READ_CHUNK = 64*1024; POLL_TIMEOUT = 0.5
DEFAULT_BUDGET = 64; DEFAULT_SEGMENT_MIN = 2*1024*1024; DEFAULT_MAX_SEGMENTS = 16
DEFAULT_TIMEOUT = 15.0; DEFAULT_RETRIES = 3
RETRY_STATUS = (408, 425, 429, 500, 502, 503, 504)

class SegmentedFetcher:
    def __init__(self, budget=64, timeout=15.0, retries=3,
                 segment_min=2*1024*1024, max_segments=16): ...
    def slot(self): ...   # 返回全局信号量，`with fetcher.slot():` 包单流下载
    def fetch(self, opener, url, dest, headers=None, max_bytes=0, deadline=None,
              cancel=None, size_hint=0, fallback=None)
        -> {"ok": bool, "reason": "" | "too_large" | "canceled" | "failed",
            "bytes": int, "segments": int, "error": str}

def get_fetcher(budget=64) -> SegmentedFetcher   # 进程级单例，按预算值缓存
```

`fetch` 决策顺序：

1. `cancel` 已置位 → `canceled`；
2. `max_bytes>0` 且 `size_hint>max_bytes` → `too_large`（不发请求）；
3. 有 `fallback` 且 `0 < size_hint < segment_min` → 直接走 `fallback()`（在 `_run_fallback` 里占 1 个全局预算槽；`fallback` 返回 False 且 cancel 已置位 → `canceled`，否则 `failed`）；
4. 否则 HEAD 探测（`_probe`）：403/405/501 时退化为 `Range: bytes=0-0` GET；读 `Content-Length` / `Content-Range` / `Accept-Ranges`；
   - 探测失败 → 有 fallback 走 fallback，否则内置单流 `_single_stream`；
   - `size > max_bytes` → `too_large`；
   - 不支持 Range / size≤0 / size<`segment_min` → 有 fallback 走 fallback，否则单流；
   - 否则分段 `_segmented`。
5. `_segmented`：`count = min(max_segments, max(2, ceil(size/segment_min)))`，均分为 `count` 段（末段取余），每段一个 daemon 线程调 `_fetch_segment`：
   - 每段独立 Range 请求 `bytes=<start+have>-<end>`，要求 HTTP 206 且 `Content-Range` 起点 == `start+have`（否则判失败）；
   - 读阶段把 socket timeout 压到 `POLL_TIMEOUT=0.5s`，用 `resp.read1(READ_CHUNK)` 轮询：每 0.5s 检查 cancel/deadline；无数据超过 `timeout`（默认 15s）判该次尝试失败；
   - HTTP 429/5xx/网络错误按 `0.5*2^attempt` 退避重试（`Retry-After` 优先，≤8s/30s），最多 `retries` 次；每次从 `start+have` 续传；
   - 全部段成功后按序合并到 `dest+".tmp"`，校验大小 == size，`os.replace(tmp, dest)`；失败/取消清理 `.tmp` 与 `.tmp.segN`。
   - 成功返回 `{ok: True, bytes: size, segments: count}`。
6. `_single_stream`：同样 0.5s 轮询读 + 空闲超时，写 `dest+".tmp"`，`got<1024` 判失败，`max_bytes` 超限 `too_large`。

调用方需自己构造 `opener = civitai_api.build_opener(proxy, verify)` 并传入。

### 5.3 `civitai_api.py`（stdlib + `http_retry`）

```python
SITE_BASE = "https://civitai.com"; TRPC_BASE = SITE_BASE + "/api/trpc"
BROWSING_LEVEL_ALL = 31

class CivitaiAPI:
    def __init__(self, api_key="", timeout=30, proxy=None, verify=True, site_base=""):
        # site_base 归一化成 https://host（无 path）；空 → SITE_BASE
        # self.api_base = site_base + "/api/v1"; self.trpc_base = site_base + "/api/trpc"
        # self._lock 串行化同一实例的请求
    def trpc_query(self, procedure, payload) -> {"status", "data", "error"}
    # status ∈ ok | no_thread | unauthorized(401/403) | rejected(400) | rate_limited(429) | http_error | shape | no_key
    # 内部 _request(url, retries=2)：429/5xx/网络错误退避重试一次（http_retry.delay，尊重 Retry-After）

def build_trpc_url(procedure, payload, base=TRPC_BASE) -> str
# GET {base}/{procedure}?input=<urlencoded json.dumps({"json": payload}, separators=(",",":"))>
def trpc_envelope_data(body) -> (status, data)
def build_opener(proxy=None, verify=True) -> OpenerDirector
```

- 请求头：`Authorization: Bearer <api_key>`、`User-Agent: Mozilla/5.0 (CivitaiFreeTool; +local)`；`_NoAuthRedirect` 跟随重定向时剥离 Authorization。
- `image.getInfinite` 的 payload（`gallery_archive._base_payload` + 分页/作者字段）：
  - 作者列表页：`{"modelId": int, "modelVersionId": int（有才传）, "sort": "Most Reactions", "period": "AllTime", "browsingLevel": 31, "limit": 100, "cursor": str（仅非首页，第一页不能带 null）}`
  - 作者条目页：同上 + `{"username": "<author>", "limit": per_author}`（去掉 cursor）
- `browsingLevel` 必须显式传 31，否则即使带 Key 也只返回 PG。
- 桌面端 `_new_api()`：`CivitaiAPI(api_key, 20, proxy_address if proxy_enabled else None, ssl_verify, site_base=site_domain)`。

### 5.4 `http_retry.py`（stdlib）

```python
RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}
classify(status=0, error="") -> (kind, retryable, reason)
retry_after(headers, now=None) -> float|None   # 支持秒数与 HTTP 日期，封顶 300s
delay(attempt, wait_after=None, base=1.0, cap=30.0, jitter=0.25) -> float
request_with_retry(request, opener=None, attempts=4, timeout=30, ...) -> (body, headers)
```

### 5.5 单流下载回退助手（已实现于 `gallery_pipeline.py`；`webui.py` 同名函数改为委托它，单一实现）

```python
_download_image_limited(url, dest, timeout=60, proxy=None, verify=True, max_bytes=None,
                        deadline=None, meta=None, cancel=None) -> bool
# 自己 build_opener；写 dest+".tmp"（独占创建，防预置链接/目录）；Content-Length 超限提前返回；
# 流式读取每 256KB 检查 deadline/cancel；<100 字节 too_small；魔数校验非图片 not_image；
# os.replace(tmp, dest)；meta 出参 reason ∈ too_large | too_small | not_image | deadline | error | ""

_download_video(url, dest, timeout=180, proxy=None, verify=True, max_bytes=100*1024*1024,
                deadline=None, progress=None, cancel=None) -> bool
# 写 dest+".tmp"；got<1024 失败；超 max_bytes 抛 ValueError→清理→False；progress(got) 每 256KB 回调

_is_image_bytes(data) -> bool
# b"\x89PNG" / b"\xff\xd8" / b"RIFF" / b"GIF8" / b"II*\x00"（原在 gui.py，服务器端不要 import gui）
```

### 5.6 `image_gallery.py`（stdlib 闭包，可用于服务器）

```python
open_exclusive_tmp(path) -> fd        # O_EXCL；已存在且为普通文件则删掉重来；目录/链接抛错
display_url(url, max_width=None, quality=None, natural_width=None) -> str|None
# 只改 image.civitai.com 的 params 段（original=true ↔ width=/quality=）；视频或非法 URL 返回 None
is_video_source(url) -> bool
static_limit_bytes(cfg) / video_limit_bytes(cfg)   # 读 image_max_mb / video_max_mb
```

`_image_display_fallback(url, cfg)`（桌面端）：`width, quality = _gallery_display_tier(cfg)`（`gallery_display_width`/`gallery_display_quality`，钳制 256–4096 / 40–100）→ `image_gallery.display_url(url, width, quality, None) or ""`。

---

## 6. 依赖闭包（服务器端部署需要携带哪些文件）

**可直接复制到服务器、stdlib-only 的模块：**

- `gallery_archive.py`
- `gallery_download.py`
- `civitai_api.py`
- `http_retry.py`
- `image_gallery.py`（顶层只 import `comfy_metadata`、`example_media`）
- `comfy_metadata.py`（仅 `json`）
- `example_media.py`（仅 `os`、`re`）
- 新增 `gallery_pipeline.py`（从 `webui.py` 抽出的共享归档管线，见 §7）

**不要引入的桌面模块：** `webui.py`（pywebview）、`gui.py`（tkinter）、`main.py`、`downloader.py`、`browser_bridge.py`、`config.py`（桌面配置加载，可选但没必要）。`_is_image_bytes` 从 `gui.py` 复制进 `gallery_pipeline.py`，不要 `from gui import ...`。

**服务器 agent 自身需要：** `sqlite3`、`http.server`/`argparse`、`hashlib`、`concurrent.futures`、`threading`、`json`、`os`、`shutil`、`time`（全部标准库）。

---

## 7. 建议的抽离接口：`gallery_pipeline.py`

```python
def run_archive(cfg, target_dir, trunk, model_id, version_id,
                progress=None, cancel=None, log=None) -> dict
```

- 输入：`cfg`（字典，含 §3 的键；`proxy_enabled/proxy_address/ssl_verify/site_domain/api_key/...`）、`target_dir`（落盘目录）、`trunk`（文件名主干；桌面端用本地模型主干，服务器用 `m<mid>_v<vid>`）、`model_id`、`version_id`。
- 内部：构造 `client = CivitaiAPI(...)`、`fetcher = gallery_download.get_fetcher(_gallery_download_connections(cfg))`、`opener = civitai_api.build_opener(proxy, verify)`、去重索引（桌面端传入已有的索引对象/路径；服务器用 `/var/lib/cft-gallery/index.json`）；调用 `gallery_archive.fetch_gallery(..., client_factory=lambda: CivitaiAPI(...), author_workers=_gallery_meta_workers(cfg))`；按 §2 的逐条流程下载/去重/记索引/写 `<trunk>_gallery.json`。
- 返回 `stats = {"total", "downloaded", "exists", "failed", "skipped", "downscaled", "duplicate", "authors", "msg"}`。
- 进度回调：`progress(done_items, total_items, entry_file)`（用于服务器 `state.json` 的 `detail`：`"<done>/<total> 条"`）。
- 取消：`cancel` 为 `threading.Event`；置位后条目返回 `skipped`、不写 manifest、清理 `.tmp/.seg`。
- 桌面端 `webui.Api._gallery_archive_run` 改为薄包装调用 `run_archive`，现有 `tests/test_gallery_archive.py`、`tests/test_gallery_backfill.py` 必须保持全绿。

---

## 8. 必须遵守的不变量

1. manifest v1 字段与 `items[].status` 枚举（§4.1）不可改名/删字段；桌面端旧库、去重补种依赖它们。
2. 文件名必须是 `<trunk>_gallery_NNN.<ext>`（3 位补零、从 1 起、`ext` 白名单）；`_gallery.json` 为清单。
3. 去重索引 v1 键格式 `id:<image_id>` / `uuid:<uuid>`；`index_record` 同时写两键；`index_lookup` 要求文件存在且 size>0。
4. 只对 `image.civitai.com` 的静态文件发 Range 请求；元数据走 C 站 tRPC + API Key。
5. 合规参数：每出口连接预算 64、条目并发 24、元数据并发 4；429/408/5xx 退避并尊重 `Retry-After`；401/403/404 不重试。
6. 取消不写 manifest（半成品清单会让桌面端误以为已完成）；清理 `.tmp` / `.tmp.segN`。
7. 体积上限：图片默认 20MB（超限改显示档，仍超限失败），视频默认 100MB（超限直接失败）；上限来自 `image_max_mb` / `video_max_mb`。
8. 不把 API Key 写入日志、状态接口、仓库或聊天；服务器 `config.json` 权限 600。
9. 服务器产物 `bundle.json` 是服务器附加文件，不回传到桌面 `<trunk>_gallery.json`；桌面归位时按本地主干重命名并改写 `items[].file`。
10. 服务器数据只增不删；失败/取消的模型不写清单，可重跑。

---

## 9. 示例代码（可直接改用）

```python
import json, os, threading, time
import civitai_api, gallery_archive, gallery_download

cfg = json.load(open("/opt/cft-gallery/config.json", encoding="utf-8"))
proxy = cfg.get("proxy_address") if cfg.get("proxy_enabled") else None
verify = cfg.get("ssl_verify", True)
site = cfg.get("site_domain", "civitai.red")
opener = civitai_api.build_opener(proxy, verify)
fetcher = gallery_download.get_fetcher(int(cfg.get("gallery_download_connections") or 64))

def new_client():
    return civitai_api.CivitaiAPI(cfg.get("api_key", ""), 20, proxy, verify, site_base=site)

# 1) 元数据：20 个作者并发 4 路
gallery = gallery_archive.fetch_gallery(
    new_client(), "2458426", "2836417",
    top_authors=int(cfg.get("gallery_top_authors") or 20),
    per_author=int(cfg.get("gallery_per_author") or 10),
    browsing_level=gallery_archive.BROWSING_LEVEL_ALL if cfg.get("gallery_nsfw_all", True) else 3,
    include_videos=cfg.get("gallery_include_videos", True),
    site_base=("https://" + site) if "://" not in site else site,
    client_factory=new_client,
    author_workers=int(cfg.get("gallery_meta_workers") or 4),
)

# 2) 单条下载（视频/图片同一入口，按 size_hint 决定直落单流或 HEAD 探测+分段）
dest = "/var/lib/cft-gallery/artifacts/2458426_2836417/m2458426_v2836417_gallery_001.jpg"
entry = gallery["items"][0]
res = fetcher.fetch(
    opener, entry["url"], dest,
    headers={"User-Agent": gallery_download.UA, "Referer": "https://civitai.com/"},
    max_bytes=20 * 1024 * 1024, deadline=time.monotonic() + 3600, cancel=None,
    size_hint=int(entry.get("size") or 0),
    fallback=lambda: pipeline_download_image_limited(entry["url"], dest, cfg),
)
print(res)  # {"ok": True, "reason": "", "bytes": 3487980, "segments": 3, "error": ""}

# 3) 去重索引
idx = gallery_archive.load_index("/var/lib/cft-gallery/index.json")
hit = gallery_archive.index_lookup(idx, entry)
if hit:
    src = hit["path"]
    if os.path.normcase(os.path.abspath(src)) != os.path.normcase(os.path.abspath(dest)):
        os.link(src, dest)          # 跨模型去重硬链接
gallery_archive.index_record(idx, entry, dest, os.path.getsize(dest))
gallery_archive.save_index("/var/lib/cft-gallery/index.json", idx)
```

---

## 10. 测试与验证

零外网测试（本地 127.0.0.1 HTTP Range 服务器，可直接参考/复用）：

```bash
python -m pytest tests/test_gallery_download.py tests/test_gallery_archive.py tests/test_gallery_backfill.py -q -p no:warnings
```

- `tests/test_gallery_download.py`：`RangeHandler`（ThreadingHTTPServer，支持 HEAD/206/`Content-Range`/`Accept-Ranges`、`fail_first` 503 重试、`slow` 慢流、`stall` 卡住不发数据）；覆盖分段合并、小/未知 size_hint、`too_large`、非 Range 回退、503 重试、取消（<3s）、停滞超时、预算共享、单例。
- `tests/test_gallery_archive.py`：`FakeClient`（`pages` / `by_author` / `status`）+ `item(id, author, kind, name, **kw)` 生成条目；覆盖抓取/归一化/文件名/manifest/索引/并发作者查询/`_gallery_archive_run` 全流程（下载助手 patch 成写合成字节，本地 Range 服务器验证分段图片与非图片拒绝）。
- `tests/test_gallery_backfill.py`：`gallery_backfill_scan/start/state/cancel`、并发下载与跨模型去重、参数钳制（`_gallery_download_workers` / `_gallery_download_connections` / `_gallery_meta_workers`）。

服务器端建议新增测试：队列状态机（认领/租约/重试/幂等）、`bundle.json` sha256 校验、SSH 分发/拉取脚本、归位合并（本地已有 manifest 按 image id 合并、本机无模型进 `待归位/`）。

---

## 11. 踩过的坑（服务器实现请直接避开）

1. **取消要 0.5s 级**：urllib 阻塞 `read()` 在 Windows 上无法靠 `sock.shutdown()` 唤醒；正确做法是读阶段把 socket 超时压到 0.5s，用 `resp.read1(64KB)` 轮询并在每次循环检查 cancel 与空闲超时（`gallery_download.py` 已实现，直接复用）。
2. **同一 `CivitaiAPI` 实例的请求被 `_lock` 串行化**：元数据并发必须每个作者用独立实例（`client_factory`）；`fetch_gallery` 已封装。
3. **`metadata.size` 可能为 0**（老视频/部分条目）：`fetch` 在 `size_hint==0` 时会先 HEAD 探测再决定分段，不要为了省一个 HEAD 直接落单流——实测 `clip_vision_h` 11 条无体积视频单流拖了 5.5 分钟。
4. **`browsingLevel` 必须显式传 31**，否则只返回 PG；`gallery_nsfw_all=False` 时用 3。
5. **`image.getInfinite` 排序**：只传 `modelId` 时排序不生效（返回最新）；必须带 `modelVersionId` 才按 `Most Reactions`。
6. **第一页不能带 `cursor: null`**（Zod 报 400）；只在有 `nextCursor` 时传字符串。
7. **CDN 文件名必须 URL 编码**（`urllib.parse.quote(name, safe="")`），视频名可能带空格/括号。
8. **分段必须校验 206 + `Content-Range` 起点 == `start+have`**，防止 CDN 忽略 Range 返回 200 全量导致文件错位。
9. **分段图片要校验魔数**（分段路径绕过 `_download_image_limited`）；非图片内容（如错误页）要删掉并记失败。
10. **`site_domain` 可用 `civitai.red`**：实测 `.red` 约 1–2s，`.com` 经代理可能 6–15s；公开 API 与 tRPC 共用同一个站点根（`CivitaiAPI(site_base=...)`）。
11. **图片超限走显示档**（`display_url` 只改 `width=`/`quality=` 参数段，不插段、不改 format）；视频超限直接失败。
12. **原子写**：manifest 与索引都先写同目录 `.tmp` 再 `os.replace`；`.tmp` 用独占创建（`image_gallery.open_exclusive_tmp`）防止预置链接/目录。
13. **桌面端索引懒建并从已有 manifest 补种**（`seed_index_from_manifest`）：服务器同理，首次启动可扫 `artifacts/` 下已有 manifest 补种 `index.json`。
14. **重启后扫描缓存未就绪**：桌面端刚启动几秒内 `gallery_backfill_start` 可能因扫描缓存为空返回「没有需要补抓的模型」，稍等重试即可（服务器端无此问题，但要处理队列持久化与租约恢复）。

---

## 12. 对接清单（服务器端开发方交付物）

> 2027-01-02 状态：以下交付物均已实现并合入 `d9e2a4ee`；真实服务器部署/SSH 冒烟按用户决定暂缓。契约与适配器映射见 `docs/gallery-remote-artifact-contract.md`。

- [x] `gallery_pipeline.py` 抽离；`run_archive(cfg, target_dir, trunk, mid, vid, progress, cancel, log, *, ...) -> stats`（桌面端 `webui.Api._gallery_archive_run` 为薄包装）
- [x] `cft-gallery-agent`：SQLite 队列（`pending/running/done/failed/cancelled`，租约 + 重试 + 幂等）、产物目录 `artifacts/<mid>_<vid>/`（manifest + 媒体 + `bundle.json` 带 sha256）、`index.json` 去重硬链接、磁盘水位暂停、状态快照 `state.json`（`VERSION = "0.2.0"`，`CONTRACT_VERSION = 1`）
- [x] CLI（`submit --json -` / `status --json` / `artifacts --json [--verify]` / `cancel --json` / `run [--once]`），仅通过 SSH 访问，零入站端口（方式 A）
- [x] 部署：`install.sh` + `cft-gallery.service`（systemd，`TasksMax=1024`），Python 3.10+ 标准库，无 pip 依赖；`config.json` 权限 600
- [x] 本机侧（CFT 桌面端）：`gallery_remote.py`（`dispatch` 三台哈希分发 + 失败改投、`status`、`pull` tar 流 + 安全解包 + sha256 校验 + 交接目录 + 游标）；**不**在 CFT 做归位/合并清单/入库（按 2026-12-29 分工归主项目适配器）
- [x] 测试：队列状态机/租约/重试、sha256 校验、取消清理、交接目录拉取/篡改拒绝/幂等、SSH argv/JSON 解析、合规参数检查（`tests/test_gallery_pipeline.py`、`tests/test_gallery_remote_agent.py`、`tests/test_gallery_remote.py`）
