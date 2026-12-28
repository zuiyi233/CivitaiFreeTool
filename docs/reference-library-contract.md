# 参考图库契约（reference library）

> 单一事实源。桌面参考图页、浏览器扩展徽章、AI 工具三端共用同一组 HTTP 端点与目录/索引口径；改任一侧先改这里。
> 落地提交：参考图库 v1（2026-11-12）。

## 一、目标与三端

用户在 civitai.red 选中的单张图片 → 连同生成元数据（prompt/负面/底模/LoRA/采样参数/作者/统计）存为「参考图」。

- 桌面端：`web/`「参考图」页（`#page-reference`，导航位在「资源库」之后）浏览/筛选/导入；
- 扩展：`chrome-extension/content/image-badge.js` 图片页「📚 存为参考图」徽章（SAVE 徽章旁，独立状态机）；
- AI：`cft_save_reference_image` / `cft_search_reference`（`ai_contract.py#TOOLS`，33→35）。

三端都只走 HTTP 端点（`browser_bridge.py` if 分发链，与 web 页面同一服务器）；保存/下载/落盘逻辑唯一实现于 `webui.py#reference_save` + `reference_library.py`，任何端不得自建下载链路。

## 二、目录与命名（三级，防单目录过大）

```
<reference_dir>/<集合名>/<底模家族>/<YYYY-MM>/<imageId>_<短标题>.<ext>   （原图）
同名 .json sidecar
.thumbs/<imageId>_<w>.jpg                                               （缩略图缓存）
```

- `reference_dir`：`config.py#DEFAULTS` 键，默认 `""` → `<APP_DIR>/references`（回落写法同 `archive_root`）；在 `browser_bridge#AUTOMATION_CONFIG_KEYS` 白名单内。
- 集合名：用户定义；未提供落「未分类」。目录/文件名 `sanitize_name`：Windows 非法字符与控制字符→`_`、结尾点/空格剥离、≤80 字符、保留设备名加 `_` 前缀、整段全非法回退 fallback。
- 底模家族：API item 的 `baseModel` sanitize；缺失/空 → 「未标注」。
- `YYYY-MM`：保存时刻本地时间（分桶依据，控制单目录规模）。
- 短标题：prompt 前 40 字符词边界截断 sanitize；无 meta → `"image"`。
- **幂等**：同 `imageId` 已存在 → 跳过下载，响应 `already:true`，绝不重复落盘。
- 集合 rename = 物理搬目录 + 索引 path 同步 + sidecar `collection` 字段重写；move_to_collection 只替换路径第一段（保住底模/年月段）。

## 三、sidecar JSON（UTF-8，2 空格缩进，缺字段写 null）

`{version:1, imageId, url, postId, modelVersionIds, baseModel, username, nsfwLevel, width, height, hash, stats, tags, meta:<API原始meta>, collection, savedAt}`

API 返回空 items（NSFW/受限图匿名拉不到）＝「拿不到」不是「没有」：只存图、`has_meta=0`、响应 `reason:"no_meta"`，绝不编造参数。

## 四、sqlite（`reference_images.db`，APP_DIR；建表风格同 `media_library.py`）

表：`items`（image_id 主键、path UNIQUE、collection_id、base_model、checkpoint、loras_json、prompt、negative、search_text、width/height、ratio、seed、steps、cfg、sampler、username、post_id、source_url、nsfw、created_at/saved_at、starred、has_meta、extra_json）、`collections`（name UNIQUE，精确匹配未用 NOCASE）、`meta`（schema_version=1）。`user_version=1`。

派生列口径（两处实现必须算出同一个值）：

- `checkpoint = meta["Model"]`；`loras_json` = `meta.resources` 中 `type=="lora"` 的 `[{name,hash,weight}]`；
- `ratio`：gcd 约分精确命中常见表（2:3/3:2/1:1/4:3/3:4/16:9/9:16/21:9/4:5/5:4）→ ≤3% 偏差贴近 → 否则 `"WxH"`；
- `search_text` = prompt+negative+checkpoint+LoRA名+username+集合名 转小写空格连接；
- **「算 NSFW」的门槛**：`NSFW_LEVEL_MIN = 4`（civitai nsfwLevel 位值：PG=1/PG13=2/R=4/X=8/XX=16），`nsfw=hide` 挡 R 及以上，PG/PG13 不算；
- **starred 过滤语义**：请求参数 `starred=1` 才筛星标；`starred=0` 与缺省＝不过滤（页面 ★复选框未勾选发 `"0"`，与 `test_reference_page.cjs` mock 同语义——若把 `"0"` 也当过滤条件，默认视图会静默丢掉全部星标项）。

## 五、HTTP 端点（11 个，路径即契约）

| 端点 | 形状 |
|---|---|
| POST `/api/reference/save` | body `{imageId, pageUrl?, originalUrl?, collection?}` → `{ok, already?, path, collection, hasMeta, reason?}`；**v1.2 增补 localPath 分支**：body 改为 `{imageId \| localPath, collection?, ...}`（见下） |
| GET `/api/reference/check?imageId=` | → `{ok, saved, collection?}` |
| GET `/api/reference/items` | `collection=<id\|all>&q=&base=&ratio=&starred=&nsfw=show\|hide&sort=saved\|created&page=&page_size=`（默认 100，上限 500；prompt 截 200 字） |
| GET `/api/reference/collections` | → `{ok, collections:[{id,name,count}]}` |
| POST `/api/reference/collections` | `{action:"create"\|"rename"\|"delete", name?, new_name?, id?}`；delete 仅空集合 |
| POST `/api/reference/update` | `{imageId, collection_id?, starred?}`；换集合=物理移动 |
| POST `/api/reference/delete` | `{imageId}`；索引+文件一并删除，界面上先确认 |
| GET `/api/reference/thumbnail?imageId=&w=` | 图片字节（`{"body": bytes}` 走桥的二进制通道；w 钳 64..1024；缓存写入必须 tmp + `os.replace` 原子落盘——ThreadingHTTPServer 下并发请求同键会直写冲突） |
| POST `/api/reference/import-user` | body `{author, collection?, nsfw?("all"\|"safe"), max_count?}` → `{ok, started, job_id, queued, root, free_bytes, username, collection, max_count, nsfw}`；失败 `{ok:false, reason:"bad_author"\|"busy"\|"low_disk"\|"root_unwritable", msg}`（见 5.2） |
| GET `/api/reference/import-user/state?jobId=` | → `{ok, state, job?}`；`state` 为当前导入进度快照（`running/saved/skipped/failed/no_meta/pages/scanned/processed/total/done/msg/error/error_code/cancelled/failures/last_error/result/root/free_bytes`），`job` 为作业中心快照 |
| POST `/api/reference/import-user/cancel` | body `{jobId?}` → `{ok, msg}`；请求停止当前导入（当前下载完成后停） |

### 5.1 save 的 localPath 分支（v1.2 增补，ComfyUI CftSaveToReference 用）

- body 二选一：`localPath`（本地绝对路径）**或** `imageId`；**都缺 → `{"ok":false,"reason":"bad_ref"}`**（原语义不变）；**都给 → localPath 优先**，成功响应带 `reason:"local_path_priority"` 提示语义（imageId 仅作提示，不拉元数据不下载）。
- localPath 分支**跳过 fetch_meta 与下载**：要求文件存在且 PIL 可开；复用 rel_path_for / sidecar / register 链路复制（**只复制不移动**）落库；`base_family` 固定「未标注」、`has_meta=0`、prompt/生成参数留空；集合语义同 imageId 分支（未填落「未分类」）。来源路径记 sidecar `localPath` 键 + sqlite `extra_json.localPath`。
- **幂等键**：`reference_library.local_id_for_path = 9e15 + sha1(normcase(绝对路径)+mtime+size)[:64bit] mod 1e15` → 16 位正整数、9 开头。**9e15 起段与真实 C 站 imageId 空间（现量级 ≤11 位且只增）不相交**——localPath 的行永远不会顶掉 imageId 分支的登记。同路径+mtime+size 必得同 id：重复保存 → `{ok:true, already:true, path, collection, hasMeta:false}`（不重复复制）；文件被重新生成（mtime/size 变化）视为新图。同键换集合再存同样 already:true（返回首次入库的集合），与 imageId 分支的 id 键幂等语义一致。
- 错误 reason 集合增补：`bad_local_path`（路径为空/文件不存在/stat 失败）、`not_an_image`（PIL 打不开）；目录不可写/sidecar/复制失败沿用 `{ok:false, msg:<中文>}` 形状。
- 并发同键在进程内锁（`_reference_save_guard`）里串行，与 imageId 分支同一把锁机制。
- imageId 分支的任何行为（解析规则、下载、sidecar 形状、already 语义、错误 reason）**不受本分支影响**。

### 5.2 按作者批量导入（v1.3 增补，`reference_import.py`）

- `POST /api/reference/import-user` 启动后台作业（作业中心 kind `reference_import`，资源 `reference_import` 串行排队）；同一时间只允许一个导入任务，运行中再启动返回 `reason:"busy"`；参考图目录不可写返回 `root_unwritable`，磁盘剩余 < 200MB 返回 `low_disk`。
- `author` 支持 `https://civitai.com/user/<name>`、`https://civitai.red/user/<name>/...`、无 scheme 的 `civitai.com/user/<name>`、`@name`、裸用户名；拒绝其他站点、非 `/user/<name>` 路径、`.`/`..` 段、保留路径与非法字符，失败返回 `reason:"bad_author"`。
- 分页调用 `CivitaiAPI.get_user_images`（`/api/v1/images?username=...&limit=200&sort=Newest&period=AllTime&type=image&withMeta=true&nsfw=X&browsingLevel=31`，cursor 翻页）；`type=image` 排除视频；`sort=Oldest` 实测 403，固定 Newest。
- `nsfw:"all"` 收全部图片；`nsfw:"safe"` 只收 `nsfw_bits(item) < NSFW_LEVEL_MIN`（隐藏 R 及以上，与 `items?nsfw=hide` 同一门槛）。`nsfw_bits` 优先 `browsingLevel` 整数，其次 `nsfwLevel` 整数或字符串（None/PG=1、Soft/PG13=2、Mature/R=4、X=8、XX/XXX=16）。
- 已入库的 `imageId` 跳过并计入 `skipped`；`max_count` 只计新保存张数（0 = 全部），每页提交前按剩余额度截断待下载列表；`no_meta` 统计 `meta` 无可用生成参数的已保存图（新图 `meta` 常为 null，旧图带参数）。
- 每张图复用 `reference_save` 的落盘/登记口径：`rel_path_for` 三级目录、`build_sidecar` + `write_sidecar`、`lib.register`；`extra_json` 记 `{"pageUrl": "https://civitai.com/images/<id>", "import": "author"}`；下载失败/登记失败/写 sidecar 失败清理半成品并记入 `failures`（最多 20 条）与 `last_error`。
- 取消：`cancel` 事件在页间与每张图开始前检查，当前下载完成后停止；`state.cancelled=true`，`result.cancelled=true`。API 错误映射 `error_code`：`api_forbidden`（401/403）、`api_rate_limit`（429）、`api_error`。
- 作业中心：`job_store.resume_info("reference_import", meta)` 在 `meta.username` 存在时返回 `(True, "replay", "按上次作者重新扫描；已入库的图片会跳过")`；`job_restart` 按 `meta` 的 `username/collection/nsfw/max_count` 重新调用 `reference_import_user_start`。
- 前端：参考图导入弹层新增「按作者批量导入」区块（`#refAuthorInput/#refAuthorNsfw/#refAuthorMax/#refAuthorSpace/#refAuthorRun/#refAuthorStop/#refAuthorStat`），全部文案走 `CFTI18n` 的 `reference.importAuthor.*` 与 `jobs.kind.referenceImport`（10 语言）；轮询 `import-user/state`，关闭弹层后任务继续在后台运行并可在作业中心查看。

- **items 行与 facets（v1.1）**：每行新增可选字段 `negative / sampler / steps / cfg / seed / loras（JSON 数组）/ username / path`，**有值才输出**（无 meta 行没有这些键，前端按「字段存在」条件渲染）；顶层新增 `facets: {"base": {"<baseModel名>": 计数}}`，只随 collection 参数收窄（`all`=全库），q/base/ratio/starred/nsfw/sort/page 一概不影响；base_model 缺失/空的行计进 `"未标注"`。
- **「打开所在目录」白名单（v1.1）**：`POST /api/reveal` → `webui#reveal_registered_path` 在原有「已登记落点」白名单之外，放行 **realpath 落在 reference_dir 内**且路径存在的请求（文件或目录均可；根内链接 realpath 指向根外的不放行）；其余白名单不动。参考图 items 行的 `path` 字段即用于此。
- **`.thumbs` 容量上限（v1.1）**：300MB，每次写入缩略图后检查，超限按 mtime 从最旧开始清（刚写入的那张受保护）；删除单图时顺手清它的 `<imageId>_*.jpg` 缓存。

- `imageId` 解析（三端同规则，`?imageId=` 优先）：纯数字 / `https://civitai.red|civitai.com` 的 `/images/<id>`（含 www·查询串·尾斜杠·大写域名）/ 任意站点的 `?imageId=<id>` 链接；失败 `reason:"bad_ref"`。
- 业务结果一律 HTTP 200 + body 内 `ok/reason`（与 `/api/rpc` 风格一致）；4xx/5xx 只留给结构性错误（坏 JSON/未知路径/未就绪/异常）。
- **扩展 save 请求允许带 `ext` 字段**（原图扩展名透传备用）：服务端只读契约键、多余键忽略，此偏差为已知且合法，勿在服务端"顺手"消费它。

## 六、镜像与守卫（改这些会被 symbol-map/测试拦）

- M6：`ai_contract.py#TOOLS` 35 ↔ `skills/civitai-free-tool/references/tools.md`（`skills/civitai-free-tool/scripts/gen_skill_refs.py --check`）；
- M11：`AUTOMATION_CONFIG_KEYS ⊆ DEFAULTS`（`reference_dir` 两侧都在）；
- M10：`web/app.js#SETTING_FIELDS[default_page]` 选项含 `reference`；`tests/test_ui_preferences.cjs:120` 导航页签集合含 `'reference'`（library 之后）；
- **快捷键守卫教训**：`commands.js` 的 keydown 分发器按 `.rd-mask/.df-mask/.mm-menu.open/.folders-panel.open` 的**存在**判断「有弹窗开着」，不看可见性。弹窗遮罩不得静态写进 index.html 复用这些类——参考图导入遮罩用专属 `.ref-mask`（样式与 `.rd-mask` 并列共享，metro 主题覆盖同步）。
- 查看器/详情占位类名同理：参考图详情占位用 `.ref-inspector-placeholder`，不与模型页 `.inspector-placeholder` 共用类名（样式并列共享），避免全局 querySelector/测试定位歧义。

## 七、验证

- Python：`tests/test_reference_library.py`（56 例）+ `tests/test_reference_bridge.py`（35 例，桥→webui→sqlite 全链路）+ `tests/test_reference_import.py`（17 例，作者链接解析/NSFW 过滤/分页编排/取消/错误映射）；
- 浏览器：`node tests/test_reference_page.cjs`（36 例，真实 Chromium；仓库根 `node_modules/playwright` 为指向本机 Python playwright driver 包的 junction，裸 `node` 可跑，若 junction 失效用 `PLAYWRIGHT_PATH=<driver包路径>` 兜底）；`tests/test_ui_preferences.cjs` 全绿；
- 真机未覆盖：扩展真加载、桌面端真实网络端到端保存（需浏览器装包与 C 站可达）。
- 窗口模式（file://）：`refApi`/缩略图由 `refBridgeBase` 拼桥绝对地址（`browser_bridge#origin_allowed` 放行 file:///null origin；桥生产恒绑 47531）。
