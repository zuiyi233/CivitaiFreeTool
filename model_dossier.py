# -*- coding: utf-8 -*-
"""模型档案：把模型行、版本谱系、使用画像、风险与模型包条目合成一份只读档案。"""
import os

import model_toolbox

MAX_SAMPLES = 20


def _norm(path):
    try:
        return os.path.normcase(os.path.abspath(str(path or "")))
    except (OSError, ValueError):
        return str(path or "")


def _row_name(row):
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    return str(row.get("civitai_name") or info.get("name") or row.get("name")
               or os.path.basename(str(row.get("path") or "")))


def build(path, rows, usage=None, risk=""):
    """path 对应行的档案；缺失字段一律留空，不抛错、不读媒体正文。"""
    target = _norm(path)
    row = next((item for item in rows or []
                if isinstance(item, dict) and _norm(item.get("path")) == target), None)
    if row is None:
        return {"ok": False, "msg": "模型不在当前扫描结果中，请先扫描模型库"}
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    usage = usage if isinstance(usage, dict) else {}
    item = next((entry for entry in usage.get("items") or []
                 if _norm(entry.get("path")) == target), {})
    model = {
        "path": row.get("path"), "name": _row_name(row),
        "base": model_toolbox._row_base(row), "type": model_toolbox._row_type(row),
        "size": model_toolbox._row_size(row),
        "model_id": str(row.get("modelId") or ""), "version_id": str(row.get("verId") or ""),
        "version_name": str(row.get("ver") or ""), "author": str(row.get("author") or ""),
        "url": str(row.get("url") or info.get("url") or ""),
        "trained_words": model_toolbox._row_triggers(row),
        "tags": model_toolbox._row_tags(row),
        "has_cover": bool(row.get("has_cover")),
        "sidecar": bool(row.get("modelId") or info),
    }
    lineage = []
    model_id = model["model_id"]
    if model_id:
        for other in rows or []:
            if not isinstance(other, dict):
                continue
            if str(other.get("modelId") or "") != model_id:
                continue
            lineage.append({
                "path": other.get("path"), "name": _row_name(other),
                "version_id": str(other.get("verId") or ""),
                "version_name": str(other.get("ver") or ""),
                "size": model_toolbox._row_size(other),
                "mtime": model_toolbox._row_mtime(other),
            })
        lineage.sort(key=lambda entry: (entry["version_id"], entry["mtime"]), reverse=True)
    pack = model_toolbox.export_pack([row]).get("pack", {}).get("models", [])
    missing = []
    if not model["sidecar"]:
        missing.append("缺少 .civitai.info / 元数据侧车")
    if not model["has_cover"]:
        missing.append("缺少封面或示例帧")
    if item.get("path_issue"):
        missing.append("路径问题：%s" % item.get("path_issue"))
    return {
        "ok": True,
        "path": row.get("path"),
        "model": model,
        "lineage": lineage[:MAX_SAMPLES],
        "usage": {
            "usage_count": int(item.get("usage_count") or 0),
            "media_count": int(item.get("media_count") or 0),
            "workflow_count": int(item.get("workflow_count") or 0),
            "last_used": int(item.get("last_used") or 0),
            "media": (item.get("media_samples") or [])[:MAX_SAMPLES],
            "workflows": (item.get("workflow_samples") or [])[:MAX_SAMPLES],
        },
        "risk": risk or str(row.get("risk") or ""),
        "pack": pack[0] if pack else {},
        "missing": missing,
        "warnings": [] if item else ["没有使用画像：先扫描资源库/工作流，或该模型尚未被引用。"],
    }
