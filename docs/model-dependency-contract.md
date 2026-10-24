# 模型依赖补齐契约（v1）

> 状态：实施中。目标不是“再做一个下载按钮”，而是把「这个工作流 / 图片 / 示例图缺哪些模型」
> 变成「就地确认、精确下载、落到正确目录」。所有在线动作都必须由用户显式发起。

## 1. 目标与非目标

### 1.1 目标

1. 统一解析工作流、资源库条目、C 站示例图里的模型引用。
2. 有 `modelVersionId`（含 AIR / 带版本号的 C 站 URL）时精确解析；只有 `modelId` 或文件名时
   给出候选，**必须人工确认版本/文件**后才能下载。
3. 复用现有下载链：类型分流、`placement`、防重复、SHA256 校验、多文件选择、收尾。
4. 提供三个入口：工作流分析、资源库详情、模型示例图；另提供全库「依赖缺失」总览。
5. 给 AI 侧只扩字段与 recipe，不新增工具、事件或传输层。

### 1.2 非目标

- 不凭文件名静默下载；不猜测“最像”的模型。
- 不覆盖已有文件、不删除旧版本、不自动移动模型。
- 不执行 ComfyUI 工作流，不生成/伪造节点图。
- 不做全库 SHA256 扫描或新的哈希索引（已有下载校验与查重链路不变）。
- 不做模型订阅追更（更新频率低，单独立项）。
- 不新增 MCP 工具、OpenAPI 操作、SSE/webhook 事件。

## 2. 术语与输入形状

### 2.1 ref

一个模型引用可以是字符串或对象：

```json
"watercolor_style.safetensors"
```

```json
{
  "name": "watercolor_style.safetensors",
  "type": "LORA",
  "modelId": 123,
  "modelVersionId": 456
}
```

对象还接受 `model_id` / `version_id` / `modelVersion` / `air` / `url` / `modelUrl` /
`modelPage` 等 C 站常见字段；解析规则与 `image_gallery.resource_ids` 一致。

### 2.2 引用状态

| 状态 | 含义 | 是否允许自动下载 |
| --- | --- | --- |
| `local` | 本地模型库命中；`path` 可直接打开 | 不需要下载 |
| `exact` | 有明确 `modelVersionId`，但本地没有 | 允许用户点一次下载 |
| `candidate` | 只有 `modelId` 或文件名/名称，本地没有 | **禁止**；必须先选中一个版本/文件 |

本地命中但同名文件有多个时返回 `ambiguous: true` 与 `paths`；不替用户选边。
工作流分析里的旧字段 `local/path/sha256` 继续保留，新增字段只增不改。

## 3. 解析与索引

### 3.1 单一索引

`model_deps.py` 从 `Api.model_rows` 建内存索引：

- `by_name`：完整文件名（小写）
- `by_stem`：去掉扩展名的主干（小写，允许多个）
- `by_model_id` / `by_version_id`

侧车 `files[].hashes.SHA256` 只用于展示哈希前缀，不建哈希索引、不重算磁盘哈希。

`model_rows` 为空时退回一次目录 walk，并把结果缓存一小段时间；正常路径不再每次解析都全盘
`os.walk`。扫描完成、模型目录配置变化时使缓存失效。

### 3.2 匹配顺序

1. 对象里的 `modelVersionId` → `by_version_id`
2. 只有 `modelId`（没有版本号）时 → `by_model_id`；命中本地即 `local`，未命中算 `candidate`
3. 完整文件名 → `by_name`
4. 去扩展名主干 → `by_stem`
5. 都未命中 → `candidate`

带 `modelVersionId` 但本地没有这个版本时，**不会**拿同一 model 的其他版本来冒充命中；
仍会按文件名/主干再试一次（工作流最终认文件名），都不中则保持 `exact` 等用户补齐。
不按“相似度”自动选模型；不把普通数字名字当模型 ID。

### 3.3 哈希口径

解析阶段默认**不计算**本地文件 SHA256。需要展示时只读侧车里的 C 站哈希前缀；
下载校验仍由下载器在完成后按既有链路计算。这样打开一个引用十几个模型的工作流
不会被几 GB 的哈希读盘拖死。

## 4. 候选搜索

### 4.1 查询

候选查询默认取引用的文件名主干；用户可以在面板里改。搜索走 C 站公开 `/api/v1/models`，
站点根跟随 `site_domain`。

### 4.2 返回形状（裁剪）

```json
{
  "ok": true,
  "query": "watercolor_style",
  "items": [
    {
      "id": 123,
      "name": "Watercolor Style",
      "type": "LORA",
      "base_models": ["Illustrious"],
      "creator": "author",
      "stats": {"downloadCount": 1234},
      "versions": [
        {
          "id": 456,
          "name": "v1.0",
          "base_model": "Illustrious",
          "published_at": "2026-01-01T00:00:00Z",
          "files": [
            {"id": 789, "name": "watercolor_style.safetensors", "size_kb": 12345,
             "type": "Model", "primary": true, "sha256": "..."}
          ]
        }
      ]
    }
  ]
}
```

- 面板每次请求 8 个模型、每个 5 个版本、每个版本 6 个文件；后端硬上限 20 个模型。
- 不返回描述、图片、下载 URL 之外的冗余字段。
- `nsfw` 默认不传（C 站默认 SFW）；面板提供“包含 NSFW”开关时才传 `nsfw=true`。
- 候选结果只用于选择，不写库、不入队。

## 5. 下载语义

### 5.1 触发

只有用户在候选面板里选中「模型 → 版本 → 文件」并点下载，或对 `exact` 状态点「补齐」，
才允许调用下载。

### 5.2 参数

```json
{
  "items": [
    {"model_id": 123, "version_id": 456, "file_ids": [789]}
  ]
}
```

- `version_id` 必填（候选面板总有）；`model_id` 用于补全元数据与分流。
- `file_ids` 来自用户选中的文件；为空时沿用现有 `multi_file_download` 策略。
- 单次最多 50 项；重复项按 `(model_id, version_id, file_id)` 去重。
- 下载一律 `skip_if_exists=true`：目标已存在或同版本已在队列中时返回 `skipped`，不重复下载。
- 分流、`placement`、SHA256 校验、封面/附属文件收尾全部走既有 `_enqueue_one` 链路，
  不复制下载器逻辑。

### 5.3 结果

```json
{
  "ok": true,
  "items": [
    {"model_id": 123, "version_id": 456, "file_id": 789, "ok": true,
     "task_id": "...", "msg": "已加入队列", "skipped": false, "dest_dir": "..."}
  ],
  "task_ids": ["..."]
}
```

失败项不阻断其它项；`ok` 只在全部项都已入队或按 `skip_if_exists` 跳过时为真
（取消下载也算未完成）。返回里不包含 API Key、代理凭据或 C 站下载 URL 的敏感查询串。

## 6. 全库依赖缺失总览

### 6.1 数据源

资源库 SQLite 里 `missing_since IS NULL AND has_meta = 1` 的条目。每条取：

- `checkpoint`
- `loras_json`
- `models_json`
- `extra_json.extra.generation.resources[].name`

只读索引，不重新解析文件，不联网。最多扫描 10000 条，超出时如实返回 `truncated: true`。

### 6.2 聚合

按引用名聚合：

```json
{
  "ok": true,
  "scanned_items": 2792,
  "truncated": false,
  "refs": [
    {
      "ref": "watercolor_style.safetensors",
      "local": false,
      "count": 12,
      "items": [{"id": 1, "filename": "00001.png", "path": "..."}],
      "search_query": "watercolor_style"
    }
  ]
}
```

- `local` 仍按第 3 节索引判定。
- 每个 ref 最多带 20 个样本条目；`count` 是全量计数。
- 总览只给“缺什么、在哪些条目里缺”，不自动下载；点击某个 ref 才进入候选/补齐面板。

## 7. UI 入口

| 入口 | 触发 | 行为 |
| --- | --- | --- |
| 工作流分析 | 引用模型行「搜索候选」 | 打开依赖面板；缺失项就地搜索，选中版本/文件后下载 |
| 资源库详情 | 「检查模型依赖」 | 把 checkpoint + LoRAs + models 交给统一面板 |
| 模型示例图 | 右键「检查示例图依赖」 | 把 `cover.resources` 交给统一面板；有 ID 的可直接补齐 |
| 资源库工具栏 | 「依赖缺失」 | 全库聚合总览，按 ref 展开样本与搜索/补齐 |

面板必须：

- 用 `CftOverlays.register("dependencies", close, {group: "dialogs", ...})` 登记，
  AI 的 `cft_dismiss_ui` 用 `dialogs`/`all` 能安全关闭（关闭=收起，不确认任何下载）。
- 所有 C 站文本经 `esc()` 转义；候选面板不拼 HTML 进属性以外的位置。
- 下载后显示 task id / 落点摘要；不自动跳页、不自动关闭。

## 8. AI 侧

不新增工具、事件或传输层。`cft_analyze_workflow` 返回的 `local_matches` 增加：

| 字段 | 说明 |
| --- | --- |
| `match` | `local` / `exact` / `candidate` / `ambiguous` |
| `model_id` / `version_id` | 引用对象里解析出的 ID（没有则省略） |
| `search_query` | 候选搜索建议词（文件名主干） |
| `paths` | 同名多命中时的全部路径（`ambiguous=true`） |

AI 的合法链路：

1. `cft_analyze_workflow` 拿到 `local_matches`；
2. 对 `candidate` 调 `cft_search_models` 拿候选；
3. 展示候选让用户确认；
4. 用 `cft_download_model` 带 `model_id/version_id/file_ids` 下载。

**禁止**：根据文件名直接调用 `cft_download_model`；把候选第一个当成确定结果；跳过
用户确认批量补齐全库缺失项。Skill recipe 见
`skills/civitai-free-tool/references/recipes.md`。

## 9. 错误与空状态

| 场景 | 行为 |
| --- | --- |
| 没有模型库/未扫描 | 解析仍可用（walk 回退）；总览提示先扫描模型库，不返回假缺失 |
| 没有 C 站 Key | 本地解析、总览与公开候选搜索可用；下载由前端 Key 门禁提示，后端返回 `requires_api_key` |
| 搜索 0 结果 | 明确“没有找到候选”，给可编辑查询词，不自动换词 |
| 候选版本没有权重文件 | 该版本禁用下载并说明原因 |
| 文件已存在/已在队列 | `skipped` + 原因，不重复下载 |
| 多文件版本 | 候选面板显示文件列表与大小；按选中 `file_ids` 下载 |
| 同名多命中 | `ambiguous=true` + `paths`；不自动选第一个 |

## 10. 验收

1. `model_deps` 单测：ID/AIR/URL、文件名、主干、歧义、无扩展名、侧车哈希读取。
2. `webui.Api` 单测：解析不联网；候选搜索裁剪结果；下载只接受显式 items；
   `skip_if_exists` 生效；批量失败互不阻断。
3. 媒体库单测：`dependency_rows` 只读、计数正确、`extra` 资源被收进 refs。
4. Playwright：工作流缺失行点「搜索候选」→ 候选面板出现 → 选版本/文件 → 调用下载；
   资源库详情与示例图右键能打开同一面板；总览按缺失/本地分组。
5. 全量 `python -m pytest tests test_browser_bridge.py -q` 与相关 `.cjs` 回归通过。
6. 真机网络验证只做只读搜索（不制造真实大文件下载）；下载链由既有 mock/单测覆盖，
   若跑真实下载必须用隔离数据目录并在汇报中写明。

## 11. English summary

This contract adds a dependency resolver around the existing model library and Civitai
download chain. It resolves exact model/version IDs when available, matches local files by
name/stem against a cached index, and returns candidate-only results for filename-only refs.
Nothing is downloaded without an explicit user selection. The UI exposes the resolver in
workflow analysis, media-library detail, model sample images and a library-wide missing-refs
overview. AI uses the existing `cft_analyze_workflow` / `cft_search_models` /
`cft_download_model` tools; no new tool, event or transport is introduced.
