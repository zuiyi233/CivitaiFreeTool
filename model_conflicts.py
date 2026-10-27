# -*- coding: utf-8 -*-
"""模型同名冲突检测：只读分组，不重新 walk、不重算哈希、不移动文件。

三种视角：
- basename：跨目录同名权重（ComfyUI 按文件名解析时可能拿错）；
- relpath：同一相对路径出现在多个模型根（扫描/加载歧义）；
- model-version：同一 C 站 model/version 对应多份文件。

只有「所有文件都有新鲜 SHA256 且完全一致」才判 duplicate（可进清理计划）；
哈希不同、部分缺失或全部未知一律 conflict；同一路径重复出现判 invalid（数据异常）。
"""
import os
import re

MAX_GROUPS = 200
MAX_PATHS = 50
_SHA_RE = re.compile(r"[0-9a-f]{64}")


def _text(value):
    return str(value or "").strip()


def _path_key(path):
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def _normalize(row):
    path = _text(row.get("path"))
    if not path:
        return None
    sha = _text(row.get("sha256")).lower()
    if not _SHA_RE.fullmatch(sha):
        sha = ""
    try:
        size = int(row.get("size") or 0)
    except (TypeError, ValueError, OverflowError):
        size = 0
    return {
        "path": path, "name": _text(row.get("name")) or os.path.basename(path),
        "rel": _text(row.get("rel")) or os.path.basename(path),
        "root": _text(row.get("root")), "size": max(0, size),
        "exists": row.get("exists", None), "sha256": sha,
        "sha_state": "known" if sha else "unknown",
        "model_id": _text(row.get("model_id") or row.get("modelId")),
        "version_id": _text(row.get("version_id") or row.get("verId")),
    }


def _group(kind, label, members, all_known_key=""):
    paths = {_path_key(m["path"]) for m in members}
    same_path = len(paths) < len(members)
    known = [m for m in members if m["sha256"]]
    unique = {m["sha256"] for m in known}
    if not known:
        hash_state = "unknown"
    elif len(known) == len(members) and len(unique) == 1:
        hash_state = "same"
    elif len(unique) > 1:
        hash_state = "different"
    else:
        hash_state = "partial"
    severity = "invalid" if same_path else ("duplicate" if hash_state == "same" else "conflict")
    entries = sorted(members, key=lambda m: (m["path"], m["sha256"]))
    return {
        "kind": kind, "key": all_known_key or label, "label": label,
        "severity": severity, "hash_state": hash_state, "count": len(entries),
        "paths_truncated": len(entries) > MAX_PATHS,
        "bytes": sum(m["size"] for m in entries),
        "paths": [{k: m[k] for k in ("path", "name", "rel", "root", "size",
                                     "exists", "sha256", "sha_state")}
                  for m in entries[:MAX_PATHS]],
    }


def _collect(files, key_fn, kind, label_fn):
    buckets = {}
    for item in files:
        key = key_fn(item)
        if key:
            buckets.setdefault(key, []).append(item)
    return [_group(kind, label_fn(key, members), members, all_known_key=key)
            for key, members in buckets.items() if len(members) > 1]


def analyze(rows, index_warnings=None):
    files = [f for f in (_normalize(r) for r in (rows or []) if isinstance(r, dict)) if f]
    groups = []
    groups += _collect(files, lambda f: os.path.basename(f["path"]).casefold(),
                       "basename", lambda key, members: members[0]["name"])
    groups += _collect(files, lambda f: f["rel"].casefold(),
                       "relpath", lambda key, members: members[0]["rel"])
    groups += _collect(
        files,
        lambda f: ("%s|%s" % (f["model_id"], f["version_id"])
                   if f["model_id"] and f["version_id"] else ""),
        "model-version",
        lambda key, members: "model %s / version %s" % tuple(key.split("|", 1)))
    rank = {"invalid": 0, "conflict": 1, "duplicate": 2}
    groups.sort(key=lambda g: (rank[g["severity"]], -g["bytes"], g["kind"], g["label"]))
    totals = {"groups": len(groups), "invalid": 0, "conflict": 0, "duplicate": 0,
              "files": len(files), "known_hashes": sum(1 for f in files if f["sha256"]),
              "unknown_hashes": sum(1 for f in files if not f["sha256"])}
    for group in groups:
        totals[group["severity"]] += 1
    warnings = list(index_warnings or [])
    if totals["unknown_hashes"]:
        warnings.append("有 %d 个文件没有新鲜 SHA256；相关分组不会判为完全重复"
                        % totals["unknown_hashes"])
    if len(groups) > MAX_GROUPS:
        warnings.append("冲突组共 %d 组，本次只显示前 %d 组" % (len(groups), MAX_GROUPS))
    return {"ok": True, "groups": groups[:MAX_GROUPS], "totals": totals,
            "truncated": {"groups": len(groups) > MAX_GROUPS,
                          "paths": any(g["paths_truncated"] for g in groups)},
            "warnings": warnings}
