# 统一本地检索契约（v15 / 批次 B）

> 目标：模型名、触发词、提示词、备注、工作流文本、下载失败原因进入同一份离线 FTS5 索引；
> 结果能说明“为什么命中”，索引未建/过期时不伪装成实时结果。不联网、不上传用户数据。

## 1. 索引

- 文件：`APP_DIR/local_search.sqlite3`（派生缓存，可随时重建，不纳入状态备份）。
- 表 `documents`：`kind/key/title/path/type/base/author/tags/prompt/notes/workflow/error/
  model_id/version_id/size/mtime`；`documents_fts` 为外部内容 FTS5，优先 `trigram`（中文子串），
  不可用时退回 `LIKE`。
- 文档来源：
  - `models`：`Api.model_rows` 的名称/C 站名、类型、底模、作者、标签、触发词、描述/备注；
  - `media`：媒体库行（文件名、提示词、负面词、搜索文本、标签、收藏、底模）；
  - `workflows`：工作流扫描条目的标题、节点 class、模型引用；
  - `downloads`：只收失败/取消的历史记录，含失败原因与目标目录；
  - `tags`：模型/媒体标签，保留可用 tag id 以复用资源库筛选。
- 单次最多 200000 条；文档文本有上限，不存文件内容、Cookie、API Key。

## 2. 构建

`Api.search_index_rebuild(wait=False)`：

- 默认后台构建，返回 `started: true`；`wait=true` 供测试/AI 同步等待。
- 源数据指纹 = 模型行数量/修改时间摘要 + 媒体统计/最近扫描 + 工作流扫描时间 + 下载历史数量/最新时间。
- 原子替换数据库；失败保留旧索引并返回错误，不阻塞桥。

`Api.search_index_status()`：

```json
{"ok": true, "exists": true, "stale": false, "count": 1234, "built_at": 0,
 "signature": "...", "building": false, "path": "..."}
```

`exists=false` 或 `stale=true` 时前端显示“索引未建立/已过期”，并提供「重建本地索引」按钮。

## 3. 查询

`Api.search_index_query(query, kinds=None, limit=20, offset=0)`：

- 复用 `search_tools.parse`：`type:` `base:` `author:` `tag:` `kind:`；引号内可含空格。
- 返回 `{ok, exists, stale, results:[{kind,key,title,path,type,base,author,tags,prompt,
  notes,workflow,error,model_id,version_id,size,mtime,matched_fields,snippet}], total, warnings}`。
- `matched_fields` 取 `title/path/tags/prompt/notes/workflow/error` 中实际含查询词的字段；
  `snippet` 只截取命中附近文本，用于解释命中来源。
- 1–2 个字符查询、FTS 语法异常自动走 LIKE；两种路径结果结构一致。

## 4. 接入全局检索

`Api.global_search` 在索引存在且指纹一致时，按类型分别查询统一索引并映射为既有
`groups/items` 结构；`item.matched_fields` 与 `snippet` 一并返回，`match` 为第一个命中字段。
索引缺失/过期时退回原逐项扫描，并在 `warnings` 明确说明；不会把旧索引结果说成实时。

## 5. 边界

- 不联网、不上传提示词/模型名；不做云端 embedding。
- 相似度/命中字段只解释结果，不把相似当同一模型。
- 索引是派生数据：删除数据库后下一次重建即可恢复。
