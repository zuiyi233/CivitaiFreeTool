# -*- coding: utf-8 -*-
"""模型档案：把模型行、版本谱系、使用画像、风险与模型包条目合成一份只读档案。"""
import json
import os

import model_toolbox
import modelspec_meta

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


def build(path, rows, usage=None, risk="", hashes=None, annotations=None):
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
    hashes = hashes if isinstance(hashes, dict) else {}
    entry = hashes.get(target) if isinstance(hashes.get(target), dict) else {}
    sha256 = str(entry.get("sha256") or "").strip().lower()
    verified_at = int(entry.get("at") or 0)
    if annotations is not None:
        annotation = annotations if isinstance(annotations, dict) else {}
    else:
        try:
            annotation = modelspec_meta.annotation_of(row.get("path"))
        except Exception:
            annotation = {}
    original_sha256 = str((annotation or {}).get("original_sha256") or "").strip().lower()
    duplicate_paths = []
    if sha256:
        duplicate_paths = sorted({
            str(item.get("path") or "")
            for item in hashes.values()
            if isinstance(item, dict) and str(item.get("sha256") or "").lower() == sha256
            and str(item.get("path") or "")
        })
    model["sha256"] = sha256
    model["original_sha256"] = original_sha256
    model["verified_at"] = verified_at
    model["hash_state"] = "verified" if sha256 else "unverified"
    total_size = sum(int(item.get("size") or 0) for item in lineage) if lineage else int(model["size"] or 0)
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
        "hash": {
            "sha256": sha256, "original_sha256": original_sha256,
            "verified_at": verified_at,
            "duplicate_paths": duplicate_paths,
            "duplicate_bytes": int(model["size"] or 0) * max(0, len(duplicate_paths) - 1),
        },
        "totals": {"model_bytes": int(model["size"] or 0), "lineage_bytes": total_size,
                   "versions": len(lineage)},
        "pack": pack[0] if pack else {},
        "missing": missing,
        "warnings": [] if item else ["没有使用画像：先扫描资源库/工作流，或该模型尚未被引用。"],
    }


def _markdown(data):
    model = data.get("model") or {}
    hash_info = data.get("hash") or {}
    totals = data.get("totals") or {}
    lines = ["# " + str(model.get("name") or "模型档案"), ""]
    lines.extend(["| 字段 | 值 |", "| --- | --- |"])
    for label, key in [("路径", "path"), ("类型", "type"), ("基础模型", "base"),
                       ("大小", "size"), ("Model ID", "model_id"), ("Version ID", "version_id"),
                       ("作者", "author"), ("链接", "url")]:
        lines.append("| %s | %s |" % (label, str(model.get(key) or "").replace("|", "\\|")))
    lines.extend(["", "## 哈希与校验", ""])
    if hash_info.get("sha256"):
        lines.append("- sha256: `%s`" % hash_info["sha256"])
        lines.append("- 最后校验: %s" % (hash_info.get("verified_at") or "—"))
    else:
        lines.append("- 未校验：还没有内容哈希")
    if hash_info.get("original_sha256"):
        lines.append("- original_sha256: `%s`" % hash_info["original_sha256"])
    duplicates = hash_info.get("duplicate_paths") or []
    if duplicates:
        lines.append("- 重复组（%d 个）：" % len(duplicates))
        lines.extend("  - `%s`" % item for item in duplicates)
    lines.extend(["", "## 谱系", ""])
    for item in data.get("lineage") or []:
        lines.append("- %s · version %s · %s" % (item.get("name") or item.get("path"),
                                                 item.get("version_id") or "—",
                                                 item.get("size") or 0))
    if not data.get("lineage"):
        lines.append("- 无同模型多版本记录")
    lines.append("- 同模型总占用: %s 字节（%s 个版本）" % (
        totals.get("lineage_bytes", 0), totals.get("versions", 0)))
    usage = data.get("usage") or {}
    lines.extend(["", "## 使用", "",
                  "- 引用 %s 次 · 媒体 %s · 工作流 %s" % (
                      usage.get("usage_count", 0), usage.get("media_count", 0),
                      usage.get("workflow_count", 0))])
    if data.get("missing"):
        lines.extend(["", "## 缺件", ""])
        lines.extend("- " + str(item) for item in data["missing"])
    if data.get("warnings"):
        lines.extend(["", "## 提示", ""])
        lines.extend("- " + str(item) for item in data["warnings"])
    return "\n".join(lines) + "\n"


def export(path, rows, usage=None, format="json", risk="", hashes=None, annotations=None):
    data = build(path, rows, usage=usage, risk=risk, hashes=hashes, annotations=annotations)
    if not data.get("ok"):
        return data
    fmt = str(format or "json").strip().lower()
    if fmt == "markdown":
        text = _markdown(data)
        name = os.path.splitext(os.path.basename(str(path or "dossier")))[0] + ".md"
        return {"ok": True, "format": "markdown", "filename": name, "text": text}
    text = json.dumps(data, ensure_ascii=False, indent=2)
    name = os.path.splitext(os.path.basename(str(path or "dossier")))[0] + ".json"
    return {"ok": True, "format": "json", "filename": name, "text": text}
