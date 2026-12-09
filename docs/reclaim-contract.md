# 空间回收契约（v15 / 批次 B）

> 目标：在没有“全盘重算”的前提下，把跨模型根目录的**同内容副本**归到一组，给出可回收字节、
> 保留项与未知项；执行只走系统回收站，按批次可撤销。**不自动删除、不按名称/大小猜重复。**

## 1. 数据来源

- 模型行：`Api.model_rows`（提供名称、model/version、归属）。
- 内容索引：`model_hash_index.json`（`model_integrity` 的增量 SHA256 索引）。
- 只接受：路径位于配置的模型根内、是权重文件、索引大小与 `mtime_ns` 和磁盘一致。
- 索引缺失/过期、未算哈希、文件被占用或大小变化 → 进入 `unknown`，不参与分组。

## 2. 计划（只读）

`Api.reclaim_preview(keeper="shallow", keep_paths=None)`：

```json
{
  "ok": true, "format": "cft-reclaim-plan", "version": 1,
  "roots": ["D:/models"],
  "groups": [{
    "sha256": "...", "keep": {"path": "...", "models": [...]},
    "duplicates": [{"path": "...", "size": 0, "models": [...]}],
    "count": 1, "bytes": 123, "keeper_reason": "least_depth",
    "hardlink": false
  }],
  "totals": {"groups": 1, "files": 1, "bytes": 123, "candidates": 2,
             "unknown": 0, "unknown_bytes": 0, "truncated": false},
  "unknown": [{"path": "...", "size": 0, "reason": "尚未计算内容哈希"}],
  "warnings": []
}
```

- 默认保留路径层级最浅的一份；可选 `newest` / `oldest`，或由 `keep_paths` 显式指定保留项（`keeper_reason=manual`）。
  组内按根目录优先级、深度、修改时间稳定排序。
- `hardlink: true` 只作为建议，不自动把硬链接当普通副本删除。
- 最多 100 组、每组最多 50 个候选；超限明确 `truncated`，不静默截断。

## 3. 执行与撤销

`Api.reclaim_apply(paths, confirm=False)`：

- 未确认 → `need_confirm: true`，不移动任何文件。
- 只接受**当前计划中的非保留项**；保留项、计划外路径、越界路径整批拒绝。
- 逐项移入系统回收站，并写入 `app_trash.json` 的 `reclaim-…` 批次。
- 任一项失败：尽力把已移动项从回收站还原，返回 `rolled_back`；不留下“半套成功”。
- 成功后写入 `operation_journal`（`action=delete, undoable=true`），并从内容索引移除这些路径。

`Api.reclaim_undo(batch_id)`：

- 只接受本应用记录过的 `reclaim-*` 批次；从系统回收站还原，返回 `restored`。
- 不接管系统回收站的自动清理，不删除回收站记录。

## 4. 前端

存储中心 → 「空间回收」：生成预览，按组展示保留项和可勾选副本；执行按钮需二次点击确认；
完成后显示本批「撤销本批」。窄窗单列，复选框有可见标签，结果区 `aria-live`。

## 5. 边界

- 不自动删除；不做硬链接/reflink 改文件；不压缩/转码。
- 不把哈希未算完的文件标成重复；`unknown` 只提示先重建内容索引。
- 不跨卷移动或接管系统回收站清理。
