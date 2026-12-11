# -*- coding: utf-8 -*-
"""体检报告：把一次体检结果整理成 JSON + Markdown，供面板导出、贴 issue、进 CI。

报告只写「引用 → 本地状态」和版本信息，不含模型路径、用户名或任何凭据；
路径只在本地存在时以「文件名」形式出现，不展开绝对路径。
"""

import time

from . import workflow_refs


def _type_label(type_name):
    return workflow_refs.LABELS.get(type_name, type_name)


def build(meta, results, skipped=None):
    """meta: {workflow, plugin, comfyui, desktop, mode}；results: /cft/check 同形结果。"""
    meta = meta if isinstance(meta, dict) else {}
    summary = workflow_refs.summarize(results)
    counts = summary["counts"]
    generated = time.strftime("%Y-%m-%d %H:%M:%S")
    rows = []
    for item in results or []:
        if not isinstance(item, dict):
            continue
        row = {
            "type": item.get("type") or "",
            "type_label": _type_label(item.get("type") or ""),
            "name": item.get("name") or "",
            "status": item.get("status") or "",
        }
        if item.get("to"):
            row["to"] = item["to"]
        if item.get("hits"):
            row["hits"] = item["hits"][:8]
        rows.append(row)

    payload = {
        "ok": True,
        "generated_at": generated,
        "meta": {
            "workflow": str(meta.get("workflow") or "")[:200],
            "plugin": str(meta.get("plugin") or "")[:20],
            "comfyui": str(meta.get("comfyui") or "")[:40],
            "desktop": str(meta.get("desktop") or "")[:40],
            "mode": str(meta.get("mode") or "")[:20],
        },
        "counts": counts,
        "problems": summary["problems"],
        "refs": rows,
        "skipped_nodes": (skipped or [])[:50],
    }
    return {"json": payload, "markdown": markdown(payload), "counts": counts,
            "problems": summary["problems"]}


def markdown(payload):
    meta = payload.get("meta") or {}
    counts = payload.get("counts") or {}
    lines = ["# CFT 工作流体检报告", ""]
    lines.append("- 生成时间：%s" % payload.get("generated_at", ""))
    if meta.get("workflow"):
        lines.append("- 工作流：%s" % meta["workflow"])
    lines.append("- CFT LoRA Picker：%s" % (meta.get("plugin") or "-"))
    lines.append("- ComfyUI：%s" % (meta.get("comfyui") or "-"))
    lines.append("- CivitaiFreeTool 桌面端：%s" % (meta.get("desktop") or "未连接"))
    lines.append("")
    lines.append("## 结论")
    lines.append("")
    if payload.get("problems"):
        lines.append("**%d 个模型引用需要处理**：可修复 %d · 多义 %d · 缺失 %d。"
                     % (payload["problems"], counts.get("alias", 0),
                        counts.get("ambiguous", 0), counts.get("missing", 0)))
    else:
        lines.append("全部模型引用都能对到本地；未纳入体检的类型见下方说明。")
    lines.append("")
    for key, title in (("alias", "可按对照名修复"), ("ambiguous", "多义（不替你选）"), ("missing", "缺失")):
        rows = [r for r in payload.get("refs") or [] if r.get("status") == key]
        if not rows:
            continue
        lines.append("### %s（%d）" % (title, len(rows)))
        lines.append("")
        for row in rows:
            tail = ""
            if row.get("to"):
                tail = " → `%s`" % row["to"]
            elif row.get("hits"):
                tail = " → 候选：%s" % " / ".join("`%s`" % h for h in row["hits"])
            lines.append("- **%s**（%s）`%s`%s" % (row.get("name"), row.get("type_label"), row.get("type"), tail))
        lines.append("")
    unsupported = [r for r in payload.get("refs") or [] if r.get("status") == "unsupported"]
    if unsupported:
        lines.append("### 未纳入体检（本机没注册该模型目录）")
        lines.append("")
        for row in unsupported:
            lines.append("- %s · `%s`" % (row.get("type_label"), row.get("name")))
        lines.append("")
    if payload.get("skipped_nodes"):
        lines.append("### 未能识别的节点（未计入结论）")
        lines.append("")
        for row in payload["skipped_nodes"]:
            lines.append("- #%s %s" % (row.get("node_id"), row.get("type")))
        lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("由 CFT LoRA Picker 的只读体检生成；报告不含绝对路径与凭据。")
    return "\n".join(lines) + "\n"
