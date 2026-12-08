# -*- coding: utf-8 -*-
"""一致性修复：从扫描行已有的 C 站缓存重建缺失侧车，并给出路径建议。

只写缺失的 `<模型名>.civitai.info` / `<模型名>.json`；已有任何侧车一律不覆盖。
不联网、不读模型字节、不删除文件；路径大小写/长路径只报告，不自动改名。
"""
import json
import os
import tempfile

import reverse_parse

SIDECAR_SUFFIXES = (".civitai.info", ".info.json", ".json")
MAX_ITEMS = 500
LONG_PATH = 250


def _text(value):
    return str(value or "").strip()


def _norm(path):
    try:
        return os.path.normcase(os.path.abspath(str(path or "")))
    except (OSError, ValueError):
        return str(path or "")


def _stem(path):
    base = _text(path)
    if base.lower().endswith(".safetensors") or base.lower().endswith(".ckpt") \
            or base.lower().endswith(".pt") or base.lower().endswith(".pth") \
            or base.lower().endswith(".bin") or base.lower().endswith(".gguf"):
        return os.path.splitext(base)[0]
    return os.path.splitext(base)[0]


def _existing(path):
    trunk = _stem(path)
    return [suffix for suffix in SIDECAR_SUFFIXES
            if os.path.isfile(trunk + suffix)]


def _info(row):
    info = (row or {}).get("info")
    return info if isinstance(info, dict) and info else None


def path_issues(rows):
    """只报可操作的问题：大小写冲突与过长路径；不改名、不写盘。"""
    issues = []
    groups = {}
    for row in rows or []:
        path = _text((row or {}).get("path"))
        if not path:
            continue
        key = _norm(path)
        groups.setdefault(key, []).append(path)
        if len(path) >= LONG_PATH:
            issues.append({"kind": "long_path", "path": path, "suggestion":
                           "路径接近 Windows 上限；建议把模型根目录上移到更短的盘符/目录"})
    for paths in groups.values():
        if len(paths) > 1:
            issues.append({"kind": "case_collision", "path": paths[0],
                           "paths": paths[:10],
                           "suggestion": "多个模型只有大小写不同；Windows 上会冲突，请手动改名"})
    return issues[:200]


def plan(rows, limit=MAX_ITEMS):
    rows = [row for row in (rows or []) if isinstance(row, dict)]
    items, skipped = [], 0
    for row in rows:
        path = _text(row.get("path"))
        if not path or not os.path.isfile(path):
            continue
        existing = _existing(path)
        if existing:
            skipped += 1
            continue
        info = _info(row)
        if not info:
            skipped += 1
            continue
        trunk = _stem(path)
        items.append({"path": path, "trunk": trunk,
                      "model_id": str(info.get("modelId") or info.get("id") or ""),
                      "version_id": str(info.get("versionId") or ""),
                      "name": _text(row.get("name") or info.get("name") or
                                    os.path.basename(path)),
                      "candidates": [trunk + ".civitai.info", trunk + ".json"]})
        if len(items) >= max(1, min(MAX_ITEMS, int(limit or MAX_ITEMS))):
            break
    return {"ok": True, "items": items, "issues": path_issues(rows),
            "totals": {"candidates": len(items), "skipped": skipped},
            "msg": "" if items else "没有可从已有缓存重建的缺失侧车"}


def _atomic_create(path, payload):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".cft-sidecar-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temp, path)
            return True
        except FileExistsError:
            return False
        except OSError:
            if os.path.lexists(path):
                return False
            os.replace(temp, path)
            temp = ""
            return True
    finally:
        if temp and os.path.isfile(temp):
            os.unlink(temp)


def apply(rows, paths=None, confirm=False):
    if not confirm:
        preview = plan(rows)
        return {"ok": False, "need_confirm": True, "preview": preview,
                "msg": "会写入缺失的侧车文件；已有侧车绝不覆盖，确认后才执行"}
    allowed = {_norm(item["path"]): item for item in plan(rows).get("items") or []}
    chosen = [str(path) for path in (paths or []) if str(path or "").strip()]
    if not chosen:
        chosen = list(allowed.keys())
    written, conflicts, failed = [], [], []
    for path in chosen:
        item = allowed.get(_norm(path))
        if item is None:
            failed.append({"path": path, "msg": "不在可重建清单内"})
            continue
        row = next((row for row in rows or [] if _norm((row or {}).get("path")) == _norm(path)), {})
        info = _info(row)
        if not info:
            failed.append({"path": path, "msg": "缓存里没有 C 站信息"})
            continue
        trunk = item["trunk"]
        targets = [(trunk + ".civitai.info", info)]
        flat = reverse_parse.info_to_sd_metadata(info)
        if isinstance(flat, dict):
            targets.append((trunk + ".json", flat))
        for target, payload in targets:
            if os.path.lexists(target):
                conflicts.append(target)
                continue
            try:
                if _atomic_create(target, payload):
                    written.append(target)
                else:
                    conflicts.append(target)
            except (OSError, TypeError, ValueError) as exc:
                failed.append({"path": target, "msg": str(exc)[:160]})
    return {"ok": bool(written) and not failed, "written": written,
            "conflicts": conflicts, "failed": failed,
            "msg": ("已重建 %d 个侧车" % len(written)) if written
            else "没有写入新侧车（已有文件或缓存不足）"}
