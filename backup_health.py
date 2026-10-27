# -*- coding: utf-8 -*-
"""备份与恢复点健康检查：结构校验默认只读；深度哈希需显式请求，超限跳过。

复用 app_state 的 ZIP 结构检查与状态文件 .bak 评审；不修改任何备份、不写状态目录。
"""
import hashlib
import json
import os
import re
import time
import zipfile

import app_state

STATE_BACKUP_RE = re.compile(r"^CFT-state-backup-\d{8}-\d{6}\.zip$")
MAX_DEEP_BYTES = 128 * 1024 * 1024
MAX_ITEMS = 200
MAX_ISSUES = 50
_CHUNK = 1024 * 1024


def _text(value, limit=2000):
    return str(value or "").replace("\x00", "")[:limit]


def _is_reparse(path):
    return app_state._is_reparse(path)


def _entry_key(entries, name):
    for key in ("data/" + name, name):
        if key in entries:
            return key
    return ""


def _structure(inspected):
    manifest = inspected.get("manifest") or {}
    entries = inspected.get("entries") or {}
    listed = manifest.get("files") if isinstance(manifest.get("files"), list) else []
    issues, files = [], []
    for item in listed:
        if not isinstance(item, dict):
            continue
        name = _text(item.get("name"), 200)
        if not name:
            continue
        kind = _text(item.get("kind"), 40)
        size = int(item.get("size") or 0)
        row = {"name": name, "label": _text(item.get("label"), 200), "kind": kind,
               "size": size, "sha256": _text(item.get("sha256"), 64)}
        files.append(row)
        if name == "media_posters":
            count = int(item.get("count") or 0)
            if count and not any(key.startswith("data/media_posters/") for key in entries):
                issues.append("清单中的海报缓存条目缺失")
            continue
        key = _entry_key(entries, name)
        if not key:
            issues.append("清单条目缺失：%s" % name)
            continue
        if size and int(entries[key].file_size) != size:
            issues.append("条目大小与清单不一致：%s" % name)
    for warning in inspected.get("warnings") or []:
        if str(warning).startswith("清单中的文件缺失"):
            issues.append(_text(warning, 200))
    issues = list(dict.fromkeys(issues))
    return {
        "ok": not issues,
        "msg": "；".join(issues[:MAX_ISSUES]) if issues else "",
        "files": files,
        "issues": issues[:MAX_ISSUES],
        "manifest": {
            "format": _text(manifest.get("format"), 40),
            "version": manifest.get("version"),
            "created_at": _text(manifest.get("created_at"), 60),
            "redacted_keys": list(manifest.get("redacted_keys") or []),
        },
        "warnings": [_text(w, 200) for w in (inspected.get("warnings") or [])[:MAX_ISSUES]],
    }


def _deep_hashes(path, structure, max_deep_bytes):
    out = {"requested": True, "status": "skipped", "checked": 0, "matched": 0,
           "mismatched": [], "skipped_too_large": [], "bytes": 0}
    budget = max(0, int(max_deep_bytes))
    if budget <= 0:
        out["skipped_too_large"] = [item["name"] for item in structure["files"]
                                    if item.get("sha256")]
        return out
    entries = {}
    try:
        with zipfile.ZipFile(path, "r") as zf:
            entries = {info.filename.replace("\\", "/"): info for info in zf.infolist()
                       if not info.is_dir()}
            for item in structure["files"]:
                sha = str(item.get("sha256") or "").lower()
                if not item.get("sha256") or len(sha) != 64:
                    continue
                key = _entry_key(entries, item["name"])
                if not key:
                    continue
                info = entries[key]
                if int(info.file_size) > budget:
                    out["skipped_too_large"].append(item["name"])
                    continue
                digest = hashlib.sha256()
                read = 0
                with zf.open(info, "r") as src:
                    while True:
                        chunk = src.read(_CHUNK)
                        if not chunk:
                            break
                        read += len(chunk)
                        if read > int(info.file_size):
                            break
                        digest.update(chunk)
                budget -= max(read, int(info.file_size))
                out["bytes"] += read
                out["checked"] += 1
                if digest.hexdigest() == sha:
                    out["matched"] += 1
                else:
                    out["mismatched"].append(item["name"])
    except (zipfile.BadZipFile, OSError, RuntimeError) as e:
        out["status"] = "failed"
        out["mismatched"].append("读取失败：%s" % _text(e, 160))
        return out
    if out["mismatched"]:
        out["status"] = "failed"
    elif out["skipped_too_large"]:
        out["status"] = "partial"
    elif out["checked"]:
        out["status"] = "ok"
    return out


def inspect_backup(path, kind="state-backup", deep=False, max_deep_bytes=MAX_DEEP_BYTES):
    """检查单个备份；结构失败即不可恢复，深度跳过时 restorable=unknown。"""
    target = os.path.abspath(str(path or ""))
    row = {
        "name": os.path.basename(target), "path": target, "kind": kind,
        "size": 0, "mtime": 0,
        "structure": {"ok": False, "msg": "备份文件不存在", "files": [], "issues": [],
                      "manifest": {}, "warnings": []},
        "deep": {"requested": bool(deep), "status": "skipped", "checked": 0,
                 "matched": 0, "mismatched": [], "skipped_too_large": [], "bytes": 0},
        "restorable": False, "warnings": [],
    }
    try:
        st = os.stat(target)
        row["size"] = int(st.st_size)
        row["mtime"] = int(st.st_mtime)
    except OSError:
        return row
    if _is_reparse(target):
        row["structure"]["msg"] = "备份是符号链接或 junction"
        return row
    inspected = app_state._inspect_zip(target)
    if not inspected.get("ok"):
        row["structure"]["msg"] = _text(inspected.get("msg"), 200) or "备份结构校验失败"
        row["warnings"].append(row["structure"]["msg"])
        return row
    row["structure"] = _structure(inspected)
    row["warnings"] = list(row["structure"]["warnings"])
    if not row["structure"]["ok"]:
        row["warnings"].extend(row["structure"]["issues"][:MAX_ISSUES])
        return row
    if not deep:
        row["restorable"] = True
        return row
    row["deep"] = _deep_hashes(target, row["structure"], max_deep_bytes)
    status = row["deep"]["status"]
    if status == "ok":
        row["restorable"] = True
    elif status == "failed":
        row["restorable"] = False
        row["warnings"].extend("哈希不一致：%s" % name for name in row["deep"]["mismatched"])
    else:
        row["restorable"] = None
        if row["deep"]["skipped_too_large"]:
            row["warnings"].append("部分条目超过深度校验上限，已跳过")
    return row


def _candidates(state_dir, recovery_dir):
    out, seen = [], set()
    state_dir = os.path.abspath(str(state_dir or ""))
    if state_dir and os.path.isdir(state_dir):
        try:
            names = sorted(os.listdir(state_dir), reverse=True)
        except OSError:
            names = []
        for name in names[:MAX_ITEMS * 4]:
            if not STATE_BACKUP_RE.match(name):
                continue
            path = os.path.join(state_dir, name)
            try:
                if _is_reparse(path) or not os.path.isfile(path):
                    continue
            except OSError:
                continue
            key = os.path.normcase(path)
            if key not in seen:
                seen.add(key)
                out.append((path, "state-backup"))
    if recovery_dir:
        points = app_state.recovery_points(recovery_dir)
        for item in points.get("items") or []:
            path = str(item.get("path") or "")
            if not path:
                continue
            key = os.path.normcase(os.path.abspath(path))
            if key in seen:
                continue
            seen.add(key)
            out.append((path, "recovery"))
    return out[:MAX_ITEMS]


def health_report(state_dir, recovery_dir=None, deep=False, audit_rows=None,
                  max_deep_bytes=MAX_DEEP_BYTES):
    """生成备份健康报告；只读，不修改 ZIP、不写状态目录。"""
    warnings = []
    items = []
    for path, kind in _candidates(state_dir, recovery_dir):
        row = inspect_backup(path, kind=kind, deep=deep, max_deep_bytes=max_deep_bytes)
        items.append(row)
        warnings.extend("%s：%s" % (row["name"], warning) for warning in row["warnings"])
    if recovery_dir:
        points = app_state.recovery_points(recovery_dir)
        if not points.get("valid"):
            warnings.append("恢复点目录不可用：%s" % (points.get("reason") or "未知原因"))
    rows = audit_rows
    if rows is None:
        try:
            rows = app_state.audit().get("files") or []
        except Exception as e:
            rows = []
            warnings.append("状态文件自检失败：%s" % _text(e, 160))
    state_files = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        state_files.append({
            "name": row.get("name") or "",
            "label": row.get("label") or "",
            "exists": bool(row.get("exists")),
            "valid": row.get("valid"),
            "backup_available": bool(row.get("backup_available")),
            "backup_valid": row.get("backup_valid"),
            "recoverable": bool(row.get("recoverable")),
            "warnings": [_text(w, 200) for w in (row.get("warnings") or [])[:5]],
        })
        for warning in row.get("warnings") or []:
            warnings.append("%s：%s" % (row.get("name") or "状态文件", _text(warning, 200)))
    summary = {
        "total": len(items),
        "restorable": sum(1 for item in items if item["restorable"] is True),
        "unrestorable": sum(1 for item in items if item["restorable"] is False),
        "unknown": sum(1 for item in items if item["restorable"] is None),
        "deep_checked": sum(1 for item in items if item["deep"].get("status") == "ok"),
        "deep_failed": sum(1 for item in items if item["deep"].get("status") == "failed"),
        "state_files": len(state_files),
        "recoverable": sum(1 for item in state_files if item["recoverable"]),
    }
    return {
        "ok": True,
        "generated_at": int(time.time()),
        "deep": bool(deep),
        "dirs": {"state": os.path.abspath(str(state_dir or "")),
                 "recovery": str(recovery_dir or "")},
        "items": items,
        "state_files": state_files,
        "summary": summary,
        "warnings": list(dict.fromkeys(warnings)),
    }
