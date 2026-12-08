# -*- coding: utf-8 -*-
"""模型工具箱：只读分析与「计划」。计划本身不写盘，执行统一走既有链路。

契约见 docs/model-features-v10-contract.md。本模块只做纯函数式整理：
- 输入是模型行（webui 扫描结果）或 model_conflicts 的分组；
- 输出是候选清单、目标路径与原因，绝不移动/删除文件；
- 真正执行由 webui 复用 `mm_dedupe_delete`（回收站）与 `model_archive_apply`（归档、可恢复）。
"""
import json
import os
import re
import time

import model_integrity

MAX_ITEMS = 500
MAX_RISK_FILES = 5000
MAX_PACK_MODELS = 500
PACK_SCHEMA = "cft.model-pack/1"
RULES_SCHEMA = 1
UNKNOWN_FAMILY = "未标注"

WEIGHT_EXTS = frozenset({".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".sft"})

# 顺序有意义：先匹配更具体的家族，再落到 SD1.5/SDXL 这类宽口径。
_FAMILY_RULES = (
    (("noobai", "noob-ai", "noob_ai"), "Illustrious"),
    (("illustrious",), "Illustrious"),
    (("pony", "pony diffusion", "pdv6"), "Pony"),
    (("flux",), "Flux"),
    (("sd3.5", "sd 3.5", "sd3_5", "sd3", "sd 3"), "SD3.x"),
    (("sdxl", "sd xl", "sd-xl", "xl 1.0", "xl1.0"), "SDXL"),
    (("sd2", "sd 2.1", "sd 2.0", "2.1 768"), "SD2.x"),
    (("sd1.5", "sd 1.5", "sd1_5", "sd 1.4", "sd1.4", "1.5"), "SD1.5"),
    (("hunyuan", "混元"), "Hunyuan"),
    (("wan video", "wan2", "wan 2", "wan-", "wanvideo"), "Wan"),
    (("qwen",), "Qwen-Image"),
    (("kolors", "可图"), "Kolors"),
)
# 同一采样/加载口径的家族：SDXL 系三者可互换底模参数。
_SDXL_CLASS = frozenset({"SDXL", "Illustrious", "Pony"})
_DIR_TOKENS = (
    (("noob",), "Illustrious"), (("illustrious",), "Illustrious"), (("pony",), "Pony"),
    (("sdxl", "sd_xl", "sd-xl"), "SDXL"), (("sd15", "sd_1_5", "sd1.5", "sd 1.5"), "SD1.5"),
    (("flux",), "Flux"), (("sd35", "sd3.5", "sd_3_5"), "SD3.x"), (("sd2",), "SD2.x"),
)
_RULE_WHEN_KEYS = frozenset({"name_contains", "name_regex", "base", "type", "tag",
                             "min_size_gb", "unused_days"})
_RULE_THEN_KEYS = frozenset({"move_to", "archive"})


def _text(value, limit=4000):
    return str(value or "").strip()[:limit]


def _norm(path):
    try:
        return os.path.normcase(os.path.abspath(str(path or "")))
    except (OSError, ValueError):
        return str(path or "")


def _row_path(row):
    return _text(row.get("path")) if isinstance(row, dict) else ""


def _row_size(row):
    try:
        return max(0, int(row.get("size") or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _row_mtime(row):
    """行内 mtime 兼容秒与纳秒（扫描与索引两条来源）。"""
    if not isinstance(row, dict):
        return 0.0
    for key in ("mtime", "mtime_ns"):
        try:
            value = float(row.get(key) or 0)
        except (TypeError, ValueError, OverflowError):
            value = 0.0
        if value > 1e12:          # 纳秒
            value /= 1e9
        if value > 0:
            return value
    try:
        return os.path.getmtime(_row_path(row))
    except (OSError, ValueError):
        return 0.0


def _is_weight(path):
    return os.path.splitext(str(path or ""))[1].lower() in WEIGHT_EXTS


def _row_tags(row):
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    raw = info.get("tags") or row.get("tags") or []
    out = []
    for item in raw if isinstance(raw, (list, tuple)) else []:
        text = item.get("name") if isinstance(item, dict) else item
        text = _text(text, 120)
        if text and text not in out:
            out.append(text)
    return out


def _row_triggers(row):
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    raw = (row.get("trainedWords") or row.get("trained_words")
           or info.get("trainedWords") or info.get("trained_words") or [])
    out = []
    for item in raw if isinstance(raw, (list, tuple)) else []:
        text = _text(item, 120)
        if text and text not in out:
            out.append(text)
    return out


def _row_type(row):
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    value = row.get("type") or info.get("type") or ""
    model = info.get("model")
    if not value and isinstance(model, dict):
        value = model.get("type") or ""
    return _text(value, 80)


def _row_base(row):
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    return _text(row.get("base") or info.get("baseModel") or info.get("base_model"), 120)


def _row_name(row):
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    return _text(row.get("civitai_name") or info.get("name") or row.get("name")
                 or os.path.basename(_row_path(row)), 300)


def _root_of(path, roots):
    for root in roots or []:
        if root and _norm(path).startswith(_norm(root).rstrip(os.sep) + os.sep):
            return root
    return ""


def _rel_dir(path, root):
    if not root:
        return ""
    try:
        rel = os.path.relpath(path, root)
    except (OSError, ValueError):
        return ""
    if rel.startswith(".."):
        return ""
    return os.path.dirname(rel).replace("\\", "/")


# ---------------------------------------------------------------- 10. 对比与解释

def base_family(value):
    """底模字符串 → 家族名；无法识别一律「未标注」（不做猜测）。"""
    text = _text(value, 200).lower()
    if not text:
        return UNKNOWN_FAMILY
    for keys, family in _FAMILY_RULES:
        if any(key in text for key in keys):
            return family
    return UNKNOWN_FAMILY


def _family_class(family):
    return "SDXL 系" if family in _SDXL_CLASS else family


def _size_text(value):
    try:
        n = float(value or 0)
    except (TypeError, ValueError, OverflowError):
        n = 0.0
    units = ("B", "KB", "MB", "GB", "TB")
    i = 0
    while n >= 1024 and i < len(units) - 1:
        n /= 1024.0
        i += 1
    return ("%.1f %s" if i else "%d %s") % (n, units[i])


def _hash_of(row):
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    for key in ("sha256", "hash"):
        value = _text(info.get(key) or row.get(key), 128)
        if re.fullmatch(r"[0-9a-fA-F]{64}", value):
            return value.lower()
    files = info.get("files")
    if isinstance(files, list):
        for item in files:
            hashes = item.get("hashes") if isinstance(item, dict) else None
            value = _text((hashes or {}).get("SHA256"), 64)
            if re.fullmatch(r"[0-9a-fA-F]{64}", value):
                return value.lower()
    return ""


def compare(row_a, row_b):
    """两模型字段差异 + 确定性解释；不联网、不翻译。"""
    if not isinstance(row_a, dict) or not isinstance(row_b, dict):
        return {"ok": False, "msg": "需要两个模型才能对比"}

    def pair(getter):
        return getter(row_a), getter(row_b)

    a_trig, b_trig = pair(_row_triggers)
    a_tags, b_tags = pair(_row_tags)
    a_family, b_family = pair(lambda r: base_family(_row_base(r)))
    fields = []
    for key, label, getter in (
        ("name", "名称", _row_name),
        ("base", "底模", _row_base),
        ("family", "底模家族", lambda r: base_family(_row_base(r))),
        ("type", "类型", _row_type),
        ("size", "体积", lambda r: _size_text(_row_size(r))),
        ("model", "模型 ID", lambda r: _text(r.get("modelId"), 40)),
        ("version", "版本 ID", lambda r: _text(r.get("verId"), 40)),
        ("sha", "SHA256", _hash_of),
        ("triggers", "触发词", lambda r: "、".join(_row_triggers(r))),
        ("tags", "标签", lambda r: "、".join(_row_tags(r))),
    ):
        a, b = pair(getter)
        fields.append({"key": key, "label": label, "a": a, "b": b, "same": a == b})
    notes = []
    if a_family != UNKNOWN_FAMILY and a_family == b_family:
        notes.append("同属 %s 家族，采样器/CFG 习惯通常可共用。" % a_family)
    elif a_family != b_family:
        notes.append("底模家族不同（%s vs %s），采样参数与提示词权重不能直接照搬。"
                     % (a_family, b_family))
    a_size, b_size = _row_size(row_a), _row_size(row_b)
    if a_size and b_size:
        ratio = max(a_size, b_size) / float(min(a_size, b_size))
        if ratio >= 1.2:
            notes.append("体积相差 %d%%，可能是精度（fp16/fp32）或版本不同。"
                         % round((ratio - 1) * 100))
    if a_trig != b_trig:
        if not b_trig:
            notes.append("A 有 %d 个触发词，B 没有触发词。" % len(a_trig))
        elif not a_trig:
            notes.append("B 有 %d 个触发词，A 没有触发词。" % len(b_trig))
        else:
            notes.append("触发词不同（A %d 个 / B %d 个），换模型时要同步改提示词。"
                         % (len(a_trig), len(b_trig)))
    a_model, b_model = _text(row_a.get("modelId"), 40), _text(row_b.get("modelId"), 40)
    a_ver, b_ver = _text(row_a.get("verId"), 40), _text(row_b.get("verId"), 40)
    if a_model and a_model == b_model and a_ver != b_ver:
        notes.append("同一模型的不同版本（version %s vs %s），可先对比再决定是否都保留。"
                     % (a_ver or "—", b_ver or "—"))
    if _row_type(row_a) and _row_type(row_b) and _row_type(row_a) != _row_type(row_b):
        notes.append("类型不同（%s vs %s），用途不可互换。"
                     % (_row_type(row_a), _row_type(row_b)))
    if not notes:
        notes.append("两项元数据没有可解释的显著差异。")
    return {"ok": True, "fields": fields, "notes": notes, "diff": sum(
        1 for item in fields if not item["same"])}


# ---------------------------------------------------------------- 3. 安全闸前置

def quick_risk(path):
    """廉价风险：只读 safetensors 头或 pickle 前缀，不算哈希、不联网。"""
    out = {"path": path, "name": os.path.basename(str(path or "")),
           "level": "unknown", "checks": {}, "issues": []}
    if not _is_weight(path):
        out["level"] = "skip"
        out["issues"].append("不是权重文件")
        return out
    try:
        size = os.path.getsize(path)
    except (OSError, ValueError):
        out["level"] = "unknown"
        out["issues"].append("文件不存在或无法访问")
        return out
    if size <= 0:
        out["level"] = "bad"
        out["issues"].append("文件为 0 字节")
        return out
    ext = os.path.splitext(path)[1].lower()
    if ext == ".safetensors":
        result = model_integrity.safetensors_check(path)
        out["checks"]["header"] = result
        if result.get("status") == "ok":
            out["level"] = "good"
        else:
            out["level"] = "bad"
            out["issues"].extend(result.get("issues") or ["safetensors 头无效"])
        return out
    result = model_integrity.pickle_scan(path)
    out["checks"]["pickle"] = result
    status = result.get("status")
    if status == "ok":
        out["level"] = "good"
    elif status == "warn":
        out["level"] = "warn"
        out["issues"].extend(result.get("issues") or [])
    elif status == "unknown":
        out["level"] = "unknown"
        out["issues"].extend(result.get("issues") or [])
    else:
        out["level"] = "bad"
        out["issues"].extend(result.get("issues") or [])
    return out


def risk_scan(rows, max_files=MAX_RISK_FILES):
    """当前列表的廉价风险汇总；超限只报告前 N 个。"""
    files = []
    for row in rows or []:
        path = _row_path(row)
        if path and _is_weight(path):
            files.append(path)
    files = list(dict.fromkeys(files))
    truncated = len(files) > max_files
    results = [quick_risk(path) for path in files[:max_files]]
    counts = {"good": 0, "warn": 0, "bad": 0, "unknown": 0, "skip": 0}
    for item in results:
        counts[item["level"]] = counts.get(item["level"], 0) + 1
    warnings = []
    if truncated:
        warnings.append("共 %d 个权重，只检查了前 %d 个。" % (len(files), max_files))
    if counts["warn"] or counts["bad"]:
        warnings.append("风险只报告、不自动删除；清理仍走回收站与二次确认。")
    if any(item["level"] == "unknown" for item in results):
        warnings.append("unknown 表示前缀不足或容器格式，不能据此判定安全。")
    return {"ok": True, "files": results, "counts": counts,
            "checked": len(results), "total": len(files),
            "truncated": truncated, "warnings": warnings}


# ---------------------------------------------------------------- 5. 冲突归一

CONFLICT_STRATEGIES = ("keep_shallow", "keep_largest", "keep_newest")


def _depth(path):
    return _norm(path).count(os.sep)


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except (OSError, ValueError):
        return 0.0


def _conflict_keep(valid, strategy):
    if strategy == "keep_largest":
        return sorted(valid, key=lambda p: (-int(p.get("size") or 0), _depth(p["path"]),
                                            p["path"].casefold()))[0]
    if strategy == "keep_newest":
        return sorted(valid, key=lambda p: (-_mtime(p["path"]), _depth(p["path"]),
                                            p["path"].casefold()))[0]
    return sorted(valid, key=lambda p: (_depth(p["path"]), len(p["path"]),
                                        p["path"].casefold()))[0]


def conflict_plan(groups, strategy="keep_shallow"):
    """把 model_conflicts 的分组变成「保留 / 移入回收站」候选；不勾选、不执行。"""
    if strategy not in CONFLICT_STRATEGIES:
        strategy = "keep_shallow"
    plans, totals = [], {"groups": 0, "files": 0, "bytes": 0, "need_review": 0}
    for group in groups or []:
        if not isinstance(group, dict):
            continue
        paths = [p for p in (group.get("paths") or []) if isinstance(p, dict) and p.get("path")]
        valid = [p for p in paths if p.get("exists") is not False]
        if len(valid) < 2:
            continue
        keep = _conflict_keep(valid, strategy)
        remove = [p for p in valid if p is not keep]
        need_review = group.get("hash_state") != "same"
        plans.append({
            "label": _text(group.get("label"), 300), "kind": _text(group.get("kind"), 40),
            "severity": _text(group.get("severity"), 20),
            "hash_state": _text(group.get("hash_state"), 20),
            "need_review": need_review,
            "keep": keep,
            "remove": remove,
            "bytes": sum(int(p.get("size") or 0) for p in remove),
        })
        totals["groups"] += 1
        totals["files"] += len(remove)
        totals["bytes"] += sum(int(p.get("size") or 0) for p in remove)
        if need_review:
            totals["need_review"] += 1
        if len(plans) >= MAX_ITEMS:
            break
    warnings = []
    if totals["need_review"]:
        warnings.append("%d 组哈希未知或不同：移动前请逐组确认。" % totals["need_review"])
    return {"ok": True, "strategy": strategy, "groups": plans,
            "totals": totals, "warnings": warnings}


# ---------------------------------------------------------------- 6. 版本谱系

def _version_key(row):
    vid = _text(row.get("verId") or row.get("version_id"), 40)
    if vid.isdigit():
        return (1, int(vid))
    return (0, int(_row_mtime(row)))


def lineage_groups(rows):
    """按 modelId 聚合版本；无 modelId 的模型不进谱系（不猜归属）。"""
    buckets = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        path = _row_path(row)
        if not path or not _is_weight(path):
            continue
        mid = _text(row.get("modelId") or row.get("model_id"), 40)
        if not mid:
            continue
        buckets.setdefault(mid, []).append(row)
    groups = []
    for mid, items in buckets.items():
        versions = {}
        for row in items:
            vid = _text(row.get("verId") or row.get("version_id"), 40)
            key = vid or ("mtime", int(_row_mtime(row)))
            entry = versions.setdefault(key, {
                "version_id": vid, "version_name": _text(row.get("ver"), 200),
                "files": [], "size": 0, "mtime": 0.0,
            })
            entry["files"].append({
                "path": _row_path(row), "name": os.path.basename(_row_path(row)),
                "size": _row_size(row)})
            entry["size"] += _row_size(row)
            entry["mtime"] = max(entry["mtime"], _row_mtime(row))
        ordered = sorted(versions.values(), key=lambda v: (
            1 if str(v["version_id"]).isdigit() else 0,
            int(v["version_id"]) if str(v["version_id"]).isdigit() else 0,
            v["mtime"]), reverse=True)
        if len(ordered) < 2:
            continue
        groups.append({
            "model_id": mid, "name": _row_name(items[0]),
            "versions": ordered,
            "size": sum(v["size"] for v in ordered),
        })
    groups.sort(key=lambda g: (-g["size"], g["model_id"]))
    return groups


def retention_plan(rows, keep=2, action="archive"):
    """保留最新 keep 个版本；其余列为候选（归档或回收站，二选一）。"""
    try:
        keep = max(0, int(keep))
    except (TypeError, ValueError):
        keep = 2
    if action not in ("archive", "trash"):
        action = "archive"
    groups, totals = [], {"models": 0, "files": 0, "bytes": 0}
    for group in lineage_groups(rows):
        kept = group["versions"][:keep]
        drop = group["versions"][keep:]
        candidates = []
        for version in drop:
            for item in version["files"]:
                candidates.append({**item, "version_id": version["version_id"],
                                   "version_name": version["version_name"]})
        if not candidates:
            continue
        groups.append({
            "model_id": group["model_id"], "name": group["name"],
            "versions": [{"version_id": v["version_id"], "version_name": v["version_name"],
                          "size": v["size"], "keep": i < keep}
                         for i, v in enumerate(group["versions"])],
            "candidates": candidates,
            "bytes": sum(item["size"] for item in candidates),
        })
        totals["models"] += 1
        totals["files"] += len(candidates)
        totals["bytes"] += groups[-1]["bytes"]
        if len(groups) >= MAX_ITEMS:
            break
    return {"ok": True, "keep": keep, "action": action, "groups": groups,
            "totals": totals,
            "warnings": [] if groups else ["没有可整理的版本谱系（需要模型带 modelId 且至少两个版本）。"]}


# ---------------------------------------------------------------- 7. 冷热分层

def cold_plan(rows, days=180, min_size_gb=1.0, now=None, last_used=None, referenced=None):
    """长期未用且体积达标的模型；有引用但无时间的一律视为热模型。"""
    try:
        days = max(0.0, float(days))
    except (TypeError, ValueError):
        days = 180.0
    try:
        min_bytes = max(0.0, float(min_size_gb)) * 1024 ** 3
    except (TypeError, ValueError):
        min_bytes = 1024 ** 3
    now = float(now if now is not None else time.time())
    last_used = last_used or {}
    referenced = set(referenced or ())
    ref_keys = {_norm(path) for path in referenced}
    cutoff = now - days * 86400.0
    items, seen = [], set()
    for row in rows or []:
        path = _row_path(row)
        if not path or path in seen or not _is_weight(path):
            continue
        seen.add(path)
        size = _row_size(row)
        if size < min_bytes:
            continue
        used = last_used.get(_norm(path)) or last_used.get(path)
        if used is None and _norm(path) in ref_keys:
            continue
        used = float(used or _row_mtime(row) or 0)
        if used <= 0 or used > cutoff:
            continue
        items.append({
            "path": path, "name": _row_name(row) or os.path.basename(path),
            "size": size, "last_used": int(used),
            "days": int((now - used) // 86400),
        })
    items.sort(key=lambda item: (-item["size"], item["path"].casefold()))
    truncated = len(items) > MAX_ITEMS
    items = items[:MAX_ITEMS]
    return {"ok": True, "days": days, "min_size_gb": min_size_gb,
            "items": items, "count": len(items),
            "bytes": sum(item["size"] for item in items),
            "truncated": truncated,
            "warnings": [] if items else ["没有满足条件的冷模型。"]}


# ---------------------------------------------------------------- 2. 以图 / 文件反查

def identify_row(row, rows=None, sha="", index_fresh=False):
    """单个模型的识别依据：侧车 → 新鲜内容哈希 → 文件名；只读。"""
    path = _row_path(row)
    if not path:
        return {"ok": False, "msg": "没有文件路径"}
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    mid = _text(row.get("modelId") or info.get("modelId"), 40)
    vid = _text(row.get("verId") or info.get("versionId"), 40)
    if mid:
        return {"ok": True, "path": path, "source": "sidecar", "confidence": "high",
                "model_id": mid, "version_id": vid,
                "name": _row_name(row)}
    if sha and index_fresh:
        matches = [r for r in rows or [] if _hash_of(r) == sha.lower()]
        return {"ok": True, "path": path, "source": "hash", "confidence": "medium",
                "sha256": sha.lower(), "matches": [
                    {"path": _row_path(m), "name": _row_name(m),
                     "model_id": _text(m.get("modelId"), 40),
                     "version_id": _text(m.get("verId"), 40)} for m in matches]}
    stem = os.path.splitext(os.path.basename(path))[0].casefold()
    matches = []
    for other in rows or []:
        other_path = _row_path(other)
        if not other_path or _norm(other_path) == _norm(path):
            continue
        other_stem = os.path.splitext(os.path.basename(other_path))[0].casefold()
        if other_stem == stem:
            matches.append({"path": other_path, "name": _row_name(other),
                            "model_id": _text(other.get("modelId"), 40),
                            "version_id": _text(other.get("verId"), 40)})
    return {"ok": True, "path": path, "source": "name",
            "confidence": "low" if matches else "unknown", "matches": matches}


def image_refs(path):
    """图片/视频内嵌的模型引用（Comfy 元数据）；失败返回空列表，不抛错。"""
    try:
        import media_meta
        data = media_meta.extract(path) or {}
        out, seen = [], set()

        def add(name, kind):
            name = _text(name, 300)
            if name and (name, kind) not in seen:
                seen.add((name, kind))
                out.append({"name": name, "kind": kind})

        add(data.get("checkpoint"), "checkpoint")
        for name in data.get("loras") or []:
            add(name, "lora")
        for name in data.get("models") or []:
            add(name, "")
        return out
    except Exception:
        return []


def match_refs(refs, rows):
    """把图片里的模型引用对到本地库：文件名主干/去扩展名/包含关系三级。"""
    out = []
    for ref in refs or []:
        name = _text(ref.get("name") if isinstance(ref, dict) else ref, 300)
        if not name:
            continue
        stem = os.path.splitext(os.path.basename(name.replace("\\", "/")))[0].casefold()
        matches = []
        for row in rows or []:
            path = _row_path(row)
            if not path or not _is_weight(path):
                continue
            local = os.path.splitext(os.path.basename(path))[0].casefold()
            if not stem or not local:
                continue
            if local == stem:
                score = "exact"
            elif stem in local or local in stem:
                score = "partial"
            else:
                continue
            matches.append({"path": path, "name": _row_name(row), "score": score,
                            "model_id": _text(row.get("modelId"), 40),
                            "version_id": _text(row.get("verId"), 40)})
        matches.sort(key=lambda m: (m["score"] != "exact", m["path"].casefold()))
        out.append({"ref": name, "kind": _text(ref.get("kind") if isinstance(ref, dict) else "", 40),
                    "matches": matches})
    return out


# ---------------------------------------------------------------- 9. 兼容性矩阵

def _dir_family(rel_dir):
    text = str(rel_dir or "").lower()
    for keys, family in _DIR_TOKENS:
        if any(key in text for key in keys):
            return family
    return ""


def compat_report(rows, roots=None):
    """库 × 底模家族矩阵；目录名显式写了别的家族才提示（不移动）。"""
    families, mismatches = {}, []
    for row in rows or []:
        path = _row_path(row)
        if not path or not _is_weight(path):
            continue
        family = base_family(_row_base(row))
        item = families.setdefault(family, {"family": family, "count": 0, "bytes": 0,
                                            "dirs": {}})
        item["count"] += 1
        item["bytes"] += _row_size(row)
        root = _root_of(path, roots) or _text(row.get("root"))
        rel_dir = _rel_dir(path, root)
        if rel_dir:
            item["dirs"][rel_dir] = item["dirs"].get(rel_dir, 0) + 1
        expected = _dir_family(rel_dir)
        if expected and family != UNKNOWN_FAMILY \
                and _family_class(expected) != _family_class(family):
            mismatches.append({
                "path": path, "name": _row_name(row), "family": family,
                "dir_family": expected, "rel_dir": rel_dir,
                "reason": "目录标为 %s，模型底模是 %s" % (expected, family),
            })
    ordered = []
    for family, item in families.items():
        ordered.append({
            "family": family, "count": item["count"], "bytes": item["bytes"],
            "dirs": sorted(({"dir": k, "count": v} for k, v in item["dirs"].items()),
                           key=lambda d: (-d["count"], d["dir"]))[:20],
        })
    ordered.sort(key=lambda item: (item["family"] == UNKNOWN_FAMILY, -item["count"],
                                   item["family"]))
    warnings = []
    if mismatches:
        warnings.append("有 %d 个模型的目录家族与底模不一致；只提示，不自动移动。"
                        % len(mismatches))
    if any(item["family"] == UNKNOWN_FAMILY for item in ordered):
        warnings.append("未标注项没有底模元数据，先补全信息再判断兼容性。")
    return {"ok": True, "families": ordered, "mismatches": mismatches[:MAX_ITEMS],
            "mismatch_count": len(mismatches), "warnings": warnings}


# ---------------------------------------------------------------- 8. 模型包

def _pack_entry(row, sha=""):
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    path = _row_path(row)
    return {
        "name": _row_name(row),
        "file_name": os.path.basename(path),
        "sha256": _text(sha or _hash_of(row), 64).lower(),
        "model_id": _text(row.get("modelId") or info.get("modelId"), 40),
        "version_id": _text(row.get("verId") or info.get("versionId"), 40),
        "base": _row_base(row),
        "type": _row_type(row),
        "url": _text(row.get("url") or info.get("url"), 500),
        "trained_words": _row_triggers(row),
    }


def export_pack(rows, sha_by_path=None):
    """选中模型 → 可分享清单；不含本机绝对路径/密钥。"""
    sha_by_path = sha_by_path or {}
    models, seen = [], set()
    for row in rows or []:
        path = _row_path(row)
        if not path or not _is_weight(path):
            continue
        key = _norm(path)
        if key in seen:
            continue
        seen.add(key)
        models.append(_pack_entry(row, sha_by_path.get(key, "")))
        if len(models) >= MAX_PACK_MODELS:
            break
    pack = {"schema": PACK_SCHEMA, "app": "CivitaiFreeTool",
            "generated_at": int(time.time()), "count": len(models), "models": models}
    warnings = []
    if any(not m["sha256"] for m in models):
        warnings.append("有模型缺少 SHA256（内容索引未覆盖该文件），导入时只能按 ID/文件名匹配。")
    return {"ok": True, "pack": pack, "warnings": warnings}


def import_pack(pack, rows):
    """清单 → 本地匹配计划：SHA → model+version → 文件名；不下载、不写盘。"""
    if not isinstance(pack, dict) or pack.get("schema") != PACK_SCHEMA:
        return {"ok": False, "msg": "不是可识别的模型包（schema 应为 %s）" % PACK_SCHEMA}
    entries = pack.get("models")
    if not isinstance(entries, list):
        return {"ok": False, "msg": "模型包缺少 models 列表"}
    by_sha, by_ids, by_name = {}, {}, {}
    for row in rows or []:
        path = _row_path(row)
        if not path or not _is_weight(path):
            continue
        sha = _hash_of(row)
        if sha:
            by_sha.setdefault(sha, []).append(row)
        mid = _text(row.get("modelId"), 40)
        vid = _text(row.get("verId"), 40)
        if mid and vid:
            by_ids.setdefault((mid, vid), []).append(row)
        by_name.setdefault(os.path.basename(path).casefold(), []).append(row)
    matched, missing, conflicts = [], [], []
    for entry in entries[:MAX_PACK_MODELS]:
        if not isinstance(entry, dict):
            continue
        name = _text(entry.get("name") or entry.get("file_name"), 300)
        sha = _text(entry.get("sha256"), 64).lower()
        key = (_text(entry.get("model_id"), 40), _text(entry.get("version_id"), 40))
        local, how = [], ""
        if sha and sha in by_sha:
            local, how = by_sha[sha], "sha256"
        elif all(key) and key in by_ids:
            local, how = by_ids[key], "model+version"
        else:
            file_name = _text(entry.get("file_name") or name, 300).casefold()
            if file_name in by_name:
                local, how = by_name[file_name], "file_name"
        item = {"name": name, "file_name": _text(entry.get("file_name"), 300),
                "sha256": sha, "model_id": key[0], "version_id": key[1],
                "url": _text(entry.get("url"), 500), "match": how}
        if not local:
            missing.append(item)
        elif len(local) > 1:
            conflicts.append({**item, "matches": [{"path": _row_path(r), "name": _row_name(r)}
                                                  for r in local]})
        else:
            matched.append({**item, "path": _row_path(local[0]), "local_name": _row_name(local[0])})
    return {"ok": True, "count": len(entries), "matched": matched, "missing": missing,
            "conflicts": conflicts,
            "warnings": ["有 %d 项未在本机找到；不会自动下载。" % len(missing)] if missing else []}


# ---------------------------------------------------------------- 4. 可编程整理规则

def validate_rules(data):
    """校验规则文件；返回 (rules, errors)。未知键一律拒收，避免静默无效规则。"""
    if not isinstance(data, dict):
        return [], ["规则文件必须是 JSON 对象"]
    if data.get("version") != RULES_SCHEMA:
        return [], ["规则文件 version 应为 %d" % RULES_SCHEMA]
    raw = data.get("rules")
    if not isinstance(raw, list):
        return [], ["rules 必须是数组"]
    rules, errors = [], []
    for index, item in enumerate(raw):
        where = "第 %d 条规则" % (index + 1)
        if not isinstance(item, dict):
            errors.append(where + "不是对象")
            continue
        extra = set(item) - {"name", "when", "then"}
        if extra:
            errors.append(where + "有未知键: " + ", ".join(sorted(extra)))
            continue
        when = item.get("when")
        then = item.get("then")
        if not isinstance(when, dict) or not when:
            errors.append(where + "缺少 when 条件")
            continue
        if not isinstance(then, dict) or not then:
            errors.append(where + "缺少 then 动作")
            continue
        if set(when) - _RULE_WHEN_KEYS:
            errors.append(where + "有未知条件: " + ", ".join(sorted(set(when) - _RULE_WHEN_KEYS)))
            continue
        if set(then) - _RULE_THEN_KEYS:
            errors.append(where + "有未知动作: " + ", ".join(sorted(set(then) - _RULE_THEN_KEYS)))
            continue
        if not then.get("move_to") and not then.get("archive"):
            errors.append(where + "需要 move_to 或 archive 之一")
            continue
        if then.get("move_to") and then.get("archive"):
            errors.append(where + "的 move_to 与 archive 只能二选一")
            continue
        regex = when.get("name_regex")
        if regex:
            try:
                re.compile(str(regex))
            except re.error as exc:
                errors.append(where + "正则无效: %s" % str(exc)[:80])
                continue
        for numeric in ("min_size_gb", "unused_days"):
            if numeric in when:
                try:
                    when[numeric] = max(0.0, float(when[numeric]))
                except (TypeError, ValueError):
                    errors.append(where + "的 %s 不是数字" % numeric)
                    break
        rules.append(item)
    return rules, errors


def _rule_matches(row, when, now, last_used, ref_keys):
    name = os.path.basename(_row_path(row)).casefold()
    title = _row_name(row).casefold()
    if when.get("name_contains") and _text(when["name_contains"]).casefold() not in (name + " " + title):
        return False
    if when.get("name_regex") and not re.search(str(when["name_regex"]), name, re.I):
        return False
    if when.get("base"):
        wanted = _text(when["base"]).casefold()
        if wanted not in _row_base(row).casefold():
            return False
    if when.get("type"):
        wanted = _text(when["type"]).casefold()
        if wanted not in _row_type(row).casefold():
            return False
    if when.get("tag"):
        wanted = _text(when["tag"]).casefold()
        if not any(wanted in tag.casefold() for tag in _row_tags(row)):
            return False
    if when.get("min_size_gb") is not None:
        if _row_size(row) < float(when["min_size_gb"]) * 1024 ** 3:
            return False
    if when.get("unused_days") is not None:
        path = _row_path(row)
        used = last_used.get(_norm(path)) or last_used.get(path)
        if used is None and _norm(path) in ref_keys:
            return False
        used = float(used or _row_mtime(row) or 0)
        if not used or now - used < float(when["unused_days"]) * 86400:
            return False
    return True


def rules_plan(rows, data, roots=None, now=None, last_used=None, referenced=None):
    """规则干跑：命中即给出目标目录；越界路径整条拒绝，不执行任何动作。"""
    rules, errors = validate_rules(data)
    if errors:
        return {"ok": False, "errors": errors, "actions": []}
    now = float(now if now is not None else time.time())
    last_used = last_used or {}
    referenced = set(referenced or ())
    ref_keys = {_norm(path) for path in referenced}
    roots = [r for r in (roots or []) if r]
    actions, unmatched = [], 0
    for row in rows or []:
        path = _row_path(row)
        if not path or not _is_weight(path):
            continue
        hit = None
        for rule in rules:
            if _rule_matches(row, rule.get("when") or {}, now, last_used, ref_keys):
                hit = rule
                break
        if not hit:
            unmatched += 1
            continue
        then = hit.get("then") or {}
        target, action = "", "archive" if then.get("archive") else "move"
        if then.get("move_to") and action == "move":
            wanted = _text(then["move_to"], 1000)
            root = _root_of(path, roots) or _text(row.get("root"))
            if not root:
                actions.append({"path": path, "name": _row_name(row), "action": "",
                                "rule": _text(hit.get("name"), 120),
                                "reason": "找不到所属模型根，跳过"})
                continue
            folder = wanted if os.path.isabs(wanted) else os.path.join(root, wanted)
            if not _norm(folder).startswith(_norm(root).rstrip(os.sep) + os.sep) \
                    and _norm(folder) != _norm(root):
                actions.append({"path": path, "name": _row_name(row), "action": "",
                                "rule": _text(hit.get("name"), 120),
                                "reason": "目标目录不在所属模型根内，跳过"})
                continue
            target = os.path.join(folder, os.path.basename(path))
        actions.append({
            "path": path, "name": _row_name(row), "action": action, "target": target,
            "rule": _text(hit.get("name"), 120), "size": _row_size(row),
            "reason": "命中规则：%s" % (_text(hit.get("name"), 120) or "未命名"),
        })
        if len(actions) >= MAX_ITEMS:
            break
    return {"ok": True, "actions": actions, "errors": [], "unmatched": unmatched,
            "matched": len(actions)}