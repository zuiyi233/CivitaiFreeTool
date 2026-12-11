# -*- coding: utf-8 -*-
"""跨目录空间回收：按内容哈希归组、给出可回收预览，并支持可逆的回收站操作。

只读建立计划；不移动、不删除任何文件。执行由 webui 注入系统回收站回调，
撤销继续复用 app_trash/系统回收站，不另造删除通道。
"""
import os
import time

VERSION = 1
MAX_GROUPS = 100
MAX_MEMBERS = 50
MAX_UNKNOWN = 200


def _text(value, limit=4096):
    return str(value or "").replace("\x00", "").strip()[:limit]


def norm_path(path):
    return os.path.normcase(os.path.realpath(os.path.abspath(str(path or ""))))


def _roots(roots):
    out, seen = [], set()
    for root in roots if isinstance(roots, (list, tuple)) else []:
        if not str(root or "").strip():
            continue
        real = norm_path(root)
        if real in seen or not os.path.isdir(real):
            continue
        seen.add(real)
        out.append(real)
    return out


def _within(path, roots):
    for root in roots:
        if path == root or path.startswith(root + os.sep):
            return True
    return False


def _root_index(path, roots):
    for index, root in enumerate(roots):
        if path == root or path.startswith(root + os.sep):
            return index
    return len(roots)


def _sidecars(path):
    base = os.path.splitext(path)[0]
    out = []
    for suffix in (".civitai.info", ".info.json", ".cft.json", ".json", ".preview.png",
                   ".preview.jpg", ".preview.webp", "_评论.txt"):
        candidate = base + suffix
        try:
            if os.path.isfile(candidate):
                out.append({"path": candidate, "bytes": os.path.getsize(candidate)})
        except OSError:
            continue
    return out


def _model_index(rows):
    out = {}
    for row in rows if isinstance(rows, (list, tuple)) else []:
        if not isinstance(row, dict):
            continue
        path = _text(row.get("path"))
        if not path:
            continue
        out.setdefault(norm_path(path), []).append({
            "path": path,
            "name": _text(row.get("name") or row.get("civitai_name"), 300),
            "model_id": _text(row.get("modelId") or row.get("model_id"), 80),
            "version_id": _text(row.get("verId") or row.get("version_id"), 80),
            "type": _text(row.get("type"), 80),
            "base": _text(row.get("base"), 80),
        })
    return out


def _keeper_key(member, roots):
    return (_root_index(norm_path(member.get("path")), roots),
            int(member.get("depth") or 0),
            -int(member.get("mtime") or 0),
            str(member.get("path") or "").casefold())


def build_plan(rows=None, entries=None, roots=None, keeper="shallow",
               max_groups=MAX_GROUPS, max_members=MAX_MEMBERS, keep_paths=None):
    """从模型行与新鲜哈希索引生成只读回收计划。

    entries 为 model_integrity 的 {norm_path: {path,size,mtime,sha256}}。
    只有“索引大小/修改时间与磁盘一致”的文件参与分组；其余进入 unknown，绝不猜重复。
    """
    roots = _roots(roots)
    keep_norms = {norm_path(path) for path in (keep_paths or []) if str(path or "").strip()}
    entries = entries if isinstance(entries, dict) else {}
    models = _model_index(rows)
    by_sha = {}
    unknown = []
    seen = set()
    warnings = []
    candidate_count = 0

    for record in entries.values():
        if not isinstance(record, dict):
            continue
        path = _text(record.get("path"))
        sha = str(record.get("sha256") or "").lower()
        if not path or not sha or len(sha) != 64:
            continue
        real = norm_path(path)
        if real in seen or not _within(real, roots):
            continue
        seen.add(real)
        try:
            stat = os.stat(real)
        except OSError:
            continue
        if not os.path.isfile(real):
            continue
        try:
            indexed_size = int(record.get("size") or 0)
            indexed_mtime = int(record.get("mtime") or 0)
        except (TypeError, ValueError, OverflowError):
            indexed_size, indexed_mtime = 0, 0
        # 索引可能存纳秒或秒；两种都按 2 秒误差比较，避免备份工具截断造成误判。
        actual_mtime = int(stat.st_mtime_ns) if indexed_mtime > 10**12 else int(stat.st_mtime)
        tolerance = 2_000_000_000 if indexed_mtime > 10**12 else 2
        if indexed_size != int(stat.st_size) or abs(indexed_mtime - actual_mtime) > tolerance:
            unknown.append({"path": path, "size": int(stat.st_size),
                            "reason": "索引已过期（大小或修改时间变化）"})
            continue
        candidate_count += 1
        by_sha.setdefault(sha, []).append({
            "path": path, "size": int(stat.st_size), "mtime": int(stat.st_mtime),
            "sha256": sha, "depth": path.count(os.sep),
            "nlink": int(getattr(stat, "st_nlink", 1) or 1),
        })

    # 模型行里完全没有索引的权重文件：明确显示 unknown，不按名称/大小推断。
    indexed_norms = {norm_path(item.get("path")) for values in by_sha.values() for item in values}
    indexed_norms.update(norm_path(item.get("path")) for item in unknown if item.get("path"))
    for real, refs in models.items():
        if real in indexed_norms or not _within(real, roots):
            continue
        try:
            if not os.path.isfile(real):
                continue
            size = os.path.getsize(real)
        except OSError:
            continue
        unknown.append({"path": refs[0].get("path") or real, "size": int(size),
                        "reason": "尚未计算内容哈希"})

    groups = []
    for sha, members in by_sha.items():
        if len(members) < 2:
            continue
        unique = {}
        for member in members:
            unique.setdefault(norm_path(member["path"]), member)
        members = list(unique.values())
        if len(members) < 2:
            continue
        for member in members:
            refs = models.get(norm_path(member["path"])) or []
            member["models"] = refs
            member["sidecars"] = _sidecars(member["path"])
            member["hardlink_hint"] = member.get("nlink", 1) > 1
        manual = [item for item in members if norm_path(item["path"]) in keep_norms]
        if manual:
            members.remove(manual[0])
            members.insert(0, manual[0])
            keeper_reason = "manual"
        else:
            keeper_reason = "least_depth" if keeper == "shallow" else keeper
        members.sort(key=lambda item: _keeper_key(item, roots)) if not manual else None
        if keeper == "newest" and not manual:
            members.sort(key=lambda item: (-int(item.get("mtime") or 0),) + _keeper_key(item, roots))
        elif keeper == "oldest" and not manual:
            members.sort(key=lambda item: (int(item.get("mtime") or 0),) + _keeper_key(item, roots))
        kept = members[0]
        dups = members[1:]
        if len(dups) > max_members:
            warnings.append("哈希组 %s 超过成员上限，已截断" % sha[:12])
            dups = dups[:max_members]
        groups.append({
            "sha256": sha,
            "keep": kept,
            "duplicates": dups,
            "bytes": sum(int(item.get("size") or 0) for item in dups),
            "count": len(dups),
            "keeper_reason": keeper_reason,
            "hardlink": any(item.get("hardlink_hint") for item in members),
        })
    groups.sort(key=lambda group: (-int(group.get("bytes") or 0), group["sha256"]))
    truncated = len(groups) > max_groups
    if truncated:
        warnings.append("重复组超过 %d 组，已按可回收体积截断" % max_groups)
        groups = groups[:max_groups]
    unknown_total = len(unknown)
    unknown_bytes = sum(int(item.get("size") or 0) for item in unknown)
    unknown = unknown[:MAX_UNKNOWN]
    total_bytes = sum(int(group.get("bytes") or 0) for group in groups)
    return {
        "ok": True,
        "format": "cft-reclaim-plan",
        "version": VERSION,
        "generated_at": int(time.time()),
        "roots": roots,
        "keeper": keeper,
        "groups": groups,
        "totals": {
            "groups": len(groups),
            "files": sum(int(group.get("count") or 0) for group in groups),
            "bytes": total_bytes,
            "candidates": candidate_count,
            "unknown": unknown_total,
            "unknown_bytes": unknown_bytes,
            "unknown_truncated": unknown_total > len(unknown),
            "truncated": truncated,
        },
        "unknown": unknown,
        "warnings": warnings,
    }


def validate_selection(plan, paths):
    """只允许回收计划中非保留项；返回 (selected, rejected)。"""
    allowed, keepers = {}, set()
    for group in (plan or {}).get("groups") or []:
        keeper = (group.get("keep") or {}).get("path")
        if keeper:
            keepers.add(norm_path(keeper))
        for item in group.get("duplicates") or []:
            path = item.get("path")
            if path:
                allowed[norm_path(path)] = item
    picked, rejected, seen = [], [], set()
    for raw in paths if isinstance(paths, (list, tuple)) else []:
        path = _text(raw)
        if not path:
            continue
        real = norm_path(path)
        if real in seen:
            continue
        seen.add(real)
        if real in keepers:
            rejected.append({"path": path, "reason": "这是该组建议保留的副本"})
        elif real in allowed:
            picked.append(allowed[real])
        else:
            rejected.append({"path": path, "reason": "不在当前可回收计划中"})
    return picked, rejected


def apply_selection(plan, paths, trash_one, restore_one=None):
    """逐项移入回收站；任一失败时尽力还原已移动项，返回可核对结果。"""
    picked, rejected = validate_selection(plan, paths)
    if rejected:
        return {"ok": False, "msg": "有 %d 个路径不在当前计划中；未执行任何操作" % len(rejected),
                "rejected": rejected, "trashed": [], "bytes": 0, "rolled_back": []}
    if not picked:
        return {"ok": False, "msg": "没有选择可回收的副本", "trashed": [], "bytes": 0,
                "rejected": []}
    trashed, bytes_moved = [], 0
    for item in picked:
        path = item.get("path")
        try:
            ok = bool(trash_one([path]))
        except Exception:
            ok = False
        if not ok:
            rolled = []
            if restore_one and trashed:
                try:
                    restored = restore_one(trashed) or {}
                    rolled = restored.get("restored") or trashed
                except Exception:
                    rolled = []
            return {"ok": False, "msg": "回收失败，已尽力还原本批；请检查文件是否被占用",
                    "trashed": trashed, "bytes": bytes_moved, "rolled_back": rolled,
                    "rejected": []}
        trashed.append(path)
        bytes_moved += int(item.get("size") or 0)
    return {"ok": True, "trashed": trashed, "bytes": bytes_moved, "rejected": [],
            "count": len(trashed)}
