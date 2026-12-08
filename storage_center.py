# -*- coding: utf-8 -*-
"""存储中心：多根目录占用、Top 文件、重复浪费、低盘预警与跨根迁移计划。

统计有界（文件数/秒数），不读文件内容、不跟随符号链接；迁移只产出计划，
真正移动由 webui 复用 model_manager.rename_model_bundle，并写 storage_move_log.json。
"""
import heapq
import json
import os
import shutil
import time

MAX_TOP = 20
MAX_WALK_FILES = 200000
MAX_WALK_SECONDS = 5.0
DEFAULT_LOW_FREE_GB = 10.0


def _norm(path):
    try:
        return os.path.normcase(os.path.abspath(str(path or "")))
    except (OSError, ValueError):
        return str(path or "")


def _is_reparse(path):
    try:
        if os.path.islink(path):
            return True
        st = os.stat(path, follow_symlinks=False)
    except (OSError, ValueError):
        return False
    return bool(getattr(st, "st_file_attributes", 0) & 0x400)


def _inside(child, parent):
    try:
        return os.path.commonpath([_norm(child), _norm(parent)]) == _norm(parent)
    except ValueError:
        return False


def walk_root(root, max_files=MAX_WALK_FILES, max_seconds=MAX_WALK_SECONDS,
              top_limit=MAX_TOP):
    """有界遍历：返回文件数/字节/是否截断/Top 大文件；不读内容。"""
    out = {"path": str(root or ""), "exists": False, "files": 0, "bytes": 0,
           "truncated": False, "top": [], "warnings": []}
    target = os.path.abspath(os.path.expanduser(str(root or "")))
    out["path"] = target
    if not os.path.isdir(target):
        out["warnings"].append("目录不存在")
        return out
    out["exists"] = True
    if _is_reparse(target):
        out["warnings"].append("目录是符号链接或 junction，已跳过")
        return out
    try:
        limit = max(1, int(max_files))
    except (TypeError, ValueError, OverflowError):
        limit = MAX_WALK_FILES
    try:
        seconds = max(0.0, float(max_seconds))
    except (TypeError, ValueError, OverflowError):
        seconds = MAX_WALK_SECONDS
    import time
    started = time.monotonic()
    heap = []
    try:
        for dirpath, dirnames, filenames in os.walk(target):
            dirnames[:] = [name for name in dirnames
                           if not _is_reparse(os.path.join(dirpath, name))]
            for name in filenames:
                if out["files"] >= limit or time.monotonic() - started >= seconds:
                    out["truncated"] = True
                    break
                full = os.path.join(dirpath, name)
                try:
                    if _is_reparse(full) or not os.path.isfile(full):
                        continue
                    size = int(os.path.getsize(full))
                except OSError:
                    continue
                out["files"] += 1
                out["bytes"] += size
                if size > 0:
                    heapq.heappush(heap, (size, _norm(full), full))
                    if len(heap) > max(1, int(top_limit)):
                        heapq.heappop(heap)
            if out["truncated"]:
                break
    except OSError as exc:
        out["warnings"].append("目录读取失败：%s" % type(exc).__name__)
    if out["truncated"]:
        out["warnings"].append("达到统计上限，结果已截断")
    out["top"] = [{"path": full, "size": size}
                  for size, _key, full in sorted(heap, reverse=True)]
    return out


def _free_bytes(path):
    try:
        return int(shutil.disk_usage(path).free)
    except (OSError, ValueError):
        return 0


def _duplicates(entries, roots, limit=MAX_TOP):
    groups = {}
    for entry in (entries or {}).values():
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path") or "")
        sha = str(entry.get("sha256") or "").strip().lower()
        if len(sha) != 64 or not path or not os.path.isfile(path):
            continue
        if roots and not any(_inside(path, root) for root in roots):
            continue
        try:
            size = int(entry.get("size") or os.path.getsize(path))
        except (OSError, TypeError, ValueError):
            size = 0
        groups.setdefault(sha, []).append({"path": path, "size": size})
    picked, waste = [], 0
    for sha, items in groups.items():
        if len(items) < 2:
            continue
        items.sort(key=lambda item: item["path"].casefold())
        extra = sum(item["size"] for item in items[1:])
        waste += extra
        picked.append({"sha256": sha, "count": len(items), "bytes": extra,
                       "paths": [item["path"] for item in items[:6]]})
    picked.sort(key=lambda item: (-item["bytes"], item["sha256"]))
    return {"groups": picked[:limit], "group_count": len(picked), "bytes": waste}


class ScanCancelled(Exception):
    pass


def scan(roots, rows=None, hash_entries=None, archive_dir="",
         low_free_gb=DEFAULT_LOW_FREE_GB, should_stop=None):
    """多根目录只读统计；返回给存储中心弹窗直接渲染的结构。"""
    roots = [str(root) for root in (roots or []) if str(root or "").strip()]
    seen, unique = set(), []
    for root in roots:
        key = _norm(root)
        if key not in seen:
            seen.add(key)
            unique.append(root)
    warnings = []
    try:
        low_bytes = max(0.0, float(low_free_gb)) * 1024 ** 3
    except (TypeError, ValueError):
        low_bytes = DEFAULT_LOW_FREE_GB * 1024 ** 3
    items = []
    for root in unique:
        if should_stop is not None and should_stop():
            raise ScanCancelled()
        usage = walk_root(root)
        free = _free_bytes(usage["path"]) if usage.get("exists") else 0
        item = {**usage, "free_bytes": free, "low_free": bool(
            usage.get("exists") and free and free < low_bytes)}
        items.append(item)
        warnings.extend("%s：%s" % (os.path.basename(usage["path"]) or usage["path"], w)
                        for w in usage.get("warnings") or [])
        if item["low_free"]:
            warnings.append("%s 可用空间不足 %.1f GB" % (
                usage["path"], low_bytes / 1024 ** 3))
    top = []
    for row in rows or []:
        if should_stop is not None and should_stop():
            raise ScanCancelled()
        if not isinstance(row, dict):
            continue
        path = str(row.get("path") or "")
        if not path or not any(_inside(path, root) for root in unique):
            continue
        try:
            size = int(row.get("size") or os.path.getsize(path))
        except (OSError, TypeError, ValueError):
            size = 0
        if size > 0:
            top.append({"path": path, "name": os.path.basename(path), "size": size})
    top.sort(key=lambda item: (-item["size"], item["path"].casefold()))
    top = top[:MAX_TOP]
    duplicates = _duplicates(hash_entries, unique)
    archive = walk_root(archive_dir) if str(archive_dir or "").strip() else None
    return {
        "ok": True,
        "roots": items,
        "top": top,
        "duplicates": duplicates,
        "archive": archive,
        "totals": {
            "roots": len(items),
            "files": sum(item["files"] for item in items),
            "bytes": sum(item["bytes"] for item in items),
            "free_bytes": sum(item["free_bytes"] for item in items),
            "duplicate_bytes": duplicates["bytes"],
            "truncated": any(item["truncated"] for item in items),
            "low_free": [item["path"] for item in items if item["low_free"]],
        },
        "warnings": list(dict.fromkeys(warnings))[:30],
    }


def move_plan(rows, src_root, dst_root):
    """跨根迁移计划：只列目标与冲突；同根/嵌套/目录不存在整单拒绝。"""
    src = os.path.abspath(os.path.expanduser(str(src_root or "").strip()))
    dst = os.path.abspath(os.path.expanduser(str(dst_root or "").strip()))
    if not src or not dst:
        return {"ok": False, "msg": "需要源目录和目标目录", "items": []}
    if _norm(src) == _norm(dst):
        return {"ok": False, "msg": "源目录与目标目录相同", "items": []}
    if not os.path.isdir(src):
        return {"ok": False, "msg": "源目录不存在", "items": []}
    if not os.path.isdir(dst):
        return {"ok": False, "msg": "目标目录不存在（请先创建）", "items": []}
    if _inside(dst, src) or _inside(src, dst):
        return {"ok": False, "msg": "源目录与目标目录不能互相嵌套", "items": []}
    items, blocked, total = [], [], 0
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        path = str(row.get("path") or "")
        if not path or not _inside(path, src) or not os.path.isfile(path):
            continue
        try:
            rel = os.path.relpath(path, src)
            size = int(row.get("size") or os.path.getsize(path))
        except (OSError, ValueError, TypeError):
            blocked.append({"path": path, "reason": "无法计算相对路径或大小"})
            continue
        target = os.path.join(dst, rel)
        reason = ""
        if os.path.lexists(target):
            reason = "目标已存在"
        elif _is_reparse(path):
            reason = "源文件是符号链接或 junction"
        item = {"path": path, "target": target, "size": max(0, size),
                "ok": not reason, "reason": reason}
        items.append(item)
        total += item["size"]
        if reason:
            blocked.append({"path": path, "reason": reason})
    if not items:
        return {"ok": False, "msg": "源目录下没有可迁移的模型文件",
                "items": [], "blocked": []}
    return {
        "ok": True, "src": src, "dst": dst, "items": items,
        "blocked": blocked[:50], "total": len(items),
        "ready": sum(1 for item in items if item["ok"]),
        "bytes": total,
        "warnings": ["跨盘移动会复制后删除，速度取决于磁盘；中断后需按日志复核。"]
        if _norm(src)[:2].casefold() != _norm(dst)[:2].casefold() else [],
    }

JOURNAL_NAME = "storage_move_journal.json"
MAX_JOURNAL_BATCHES = 10
MOVE_MARGIN = 0.05
MOVE_MIN_MARGIN = 50 * 1024 * 1024


def move_preflight(items, dst_root):
    """迁移前预检：目标存在、源消失、目标盘余量（5% + 50MB 冗余）。"""
    dst = os.path.abspath(os.path.expanduser(str(dst_root or "").strip()))
    problems = []
    required = 0
    if not os.path.isdir(dst):
        return {"ok": False, "msg": "目标目录不存在", "blocked": [], "required": 0,
                "free": 0}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        src = str(item.get("path") or "")
        target = str(item.get("target") or "")
        try:
            size = int(item.get("size") or os.path.getsize(src))
        except (OSError, TypeError, ValueError):
            size = 0
        if not src or not os.path.isfile(src):
            problems.append({"path": src, "reason": "源文件不存在"})
            continue
        if target and os.path.lexists(target):
            problems.append({"path": src, "reason": "目标已存在"})
            continue
        required += max(0, size)
    free = _free_bytes(dst)
    margin = max(int(required * MOVE_MARGIN), MOVE_MIN_MARGIN if required else 0)
    if free and required and free < required + margin:
        problems.append({"path": dst, "reason": "目标盘可用空间不足（需要 %.1f GB，余量 %.1f GB）" % (
            (required + margin) / 1024 ** 3, free / 1024 ** 3)})
    return {"ok": not problems, "blocked": problems[:50], "required": required,
            "free": free, "margin": margin, "msg": "" if not problems else "迁移预检未通过"}


def journal_load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {"batches": []}
    if not isinstance(data, dict) or not isinstance(data.get("batches"), list):
        return {"batches": []}
    return data


def journal_save(path, data):
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    batches = list((data or {}).get("batches") or [])[-MAX_JOURNAL_BATCHES:]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump({"batches": batches}, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def journal_new(batch_id, src, dst, items):
    now = int(time.time())
    return {
        "id": str(batch_id), "src": str(src or ""), "dst": str(dst or ""),
        "created_at": now, "updated_at": now, "status": "planned",
        "items": [{
            "src": str(item.get("path") or ""),
            "target": str(item.get("target") or ""),
            "size": max(0, int(item.get("size") or 0)),
            "status": "planned", "attempts": 0, "msg": "",
        } for item in (items or []) if isinstance(item, dict)],
    }


def journal_batch(data, batch_id=""):
    batches = (data or {}).get("batches") or []
    if batch_id:
        return next((b for b in batches if str(b.get("id")) == str(batch_id)), None)
    return batches[-1] if batches else None


def journal_mark(batch, src, status, msg="", size=None):
    if not isinstance(batch, dict):
        return
    for item in batch.get("items") or []:
        if _norm(item.get("src")) != _norm(src):
            continue
        item["status"] = status
        item["msg"] = str(msg or "")[:300]
        if size is not None:
            item["size"] = max(0, int(size))
        if status == "moving":
            item["attempts"] = int(item.get("attempts") or 0) + 1
        batch["updated_at"] = int(time.time())
        return item
    return None


def journal_summary(batch):
    items = (batch or {}).get("items") or []
    counts = {}
    for item in items:
        counts[item.get("status") or "planned"] = counts.get(item.get("status") or "planned", 0) + 1
    return {"id": (batch or {}).get("id", ""), "status": (batch or {}).get("status", ""),
            "src": (batch or {}).get("src", ""), "dst": (batch or {}).get("dst", ""),
            "updated_at": (batch or {}).get("updated_at", 0),
            "total": len(items), "counts": counts,
            "pending": sum(1 for item in items
                           if item.get("status") not in ("verified", "rolled_back")),
            "verified": sum(1 for item in items if item.get("status") == "verified"),
            "failed": sum(1 for item in items if item.get("status") == "failed")}


HISTORY_FILE = "storage_history.json"
HISTORY_LIMIT = 60
TIER_MIN_BYTES = 512 * 1024 ** 2
TIER_AGE_DAYS = 180


def _history_path(app_dir):
    return os.path.join(str(app_dir or ""), HISTORY_FILE)


def load_history(app_dir):
    try:
        with open(_history_path(app_dir), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, TypeError):
        data = {}
    return data if isinstance(data, dict) else {}


def record_history(app_dir, roots, now=None):
    """保存每次扫描的根目录总量；只保留有限样本，供容量预测使用。"""
    samples = list(load_history(app_dir).get("samples") or [])
    stamp = int(now or time.time())
    rows = [{"path": str(item.get("path") or ""),
             "bytes": max(0, int(item.get("bytes") or 0)),
             "free_bytes": max(0, int(item.get("free_bytes") or 0)),
             "files": max(0, int(item.get("files") or 0))}
            for item in (roots or []) if isinstance(item, dict)]
    if not rows:
        return {"ok": True, "samples": len(samples)}
    samples = [row for row in samples if isinstance(row, dict)
               and not any(row.get("path") == item["path"] for item in rows)]
    samples.append({"at": stamp, "roots": rows})
    samples = samples[-HISTORY_LIMIT:]
    path = _history_path(app_dir)
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            json.dump({"samples": samples}, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except OSError:
        return {"ok": False, "msg": "容量历史写入失败", "samples": len(samples)}
    return {"ok": True, "samples": len(samples)}


def capacity_forecast(app_dir, roots=None, now=None):
    """按最近样本的净增长估算剩余天数；样本不足时明确返回 unknown。"""
    samples = [row for row in (load_history(app_dir).get("samples") or [])
               if isinstance(row, dict) and row.get("roots")]
    if len(samples) < 2:
        return {"ok": True, "available": False, "reason": "样本不足",
                "samples": len(samples), "roots": []}
    first, last = samples[0], samples[-1]
    try:
        elapsed = max(1.0, (float(last.get("at") or 0) - float(first.get("at") or 0)) / 86400.0)
    except (TypeError, ValueError, OverflowError):
        elapsed = 1.0
    before = {str(item.get("path") or ""): item for item in first.get("roots") or []}
    out = []
    for item in last.get("roots") or []:
        path = str(item.get("path") or "")
        prev = before.get(path) or {}
        grown = max(0, int(item.get("bytes") or 0) - int(prev.get("bytes") or 0))
        rate = grown / elapsed
        free = max(0, int(item.get("free_bytes") or 0))
        days = (free / rate) if rate > 0 else None
        out.append({"path": path, "bytes": int(item.get("bytes") or 0),
                    "free_bytes": free, "growth_bytes_per_day": int(rate),
                    "days_left": round(days, 1) if days is not None else None})
    return {"ok": True, "available": True, "samples": len(samples),
            "basis_days": round(elapsed, 2), "roots": out}


def tier_plan(rows, usage=None, min_bytes=TIER_MIN_BYTES, age_days=TIER_AGE_DAYS,
              now=None, limit=200):
    """冷模型建议：大、长期未改、没有媒体/工作流引用的模型；只读建议。"""
    usage = usage if isinstance(usage, dict) else {}
    used = {_norm(item.get("path")): item for item in usage.get("items") or []
            if isinstance(item, dict)}
    cutoff = float(now or time.time()) - max(1, int(age_days or TIER_AGE_DAYS)) * 86400
    out = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        path = str(row.get("path") or "")
        if not path:
            continue
        try:
            size = int(row.get("size") or 0)
            mtime = float(row.get("mtime") or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        profile = used.get(_norm(path)) or {}
        if size < max(0, int(min_bytes or 0)) or not mtime or mtime >= cutoff:
            continue
        if int(profile.get("media_count") or 0) or int(profile.get("workflow_count") or 0):
            continue
        out.append({"path": path, "name": row.get("name") or os.path.basename(path),
                    "size": size, "mtime": int(mtime),
                    "reason": "超过 %d 天未修改，且没有资源库/工作流引用" % age_days})
    out.sort(key=lambda item: (-item["size"], item["path"].casefold()))
    return {"ok": True, "items": out[:max(1, min(1000, int(limit or 200)))],
            "total": len(out), "bytes": sum(item["size"] for item in out),
            "hint": "只给建议，不移动、不删除；执行仍走存储中心的迁移计划"}
