# -*- coding: utf-8 -*-
"""工作流环境锁：导出一份可复现的模型/节点/节点包清单，并只读对比本机差异。

锁文件只记文件名、模型名、节点 class、节点包 repo/commit/版本/依赖声明；
不含本机绝对路径、用户名、密钥或 Cookie。导入只做差异预览，不安装、不下载、不执行。
"""
import json
import os
import re
import time

import comfy_runtime
import model_deps

FORMAT = "cft-env-lock"
VERSION = 1
MAX_LOCK_BYTES = 1024 * 1024
MAX_PACKS = 100
MAX_MODELS = 200
MAX_CLASSES = 500
MAX_REQUIREMENTS = 50
MAX_NODES_PER_PACK = 50
MAX_REPORT_ROWS = 200
_WIN_ABS = re.compile(r"^[A-Za-z]:[\\/]")


def _text(value, limit=4000):
    return str(value or "").replace("\x00", "").strip()[:limit]


def _name(value, limit=300):
    """名称字段兜底：看起来像本机绝对路径时只保留文件名，锁文件不携带路径。"""
    text = _text(value, limit)
    if not text:
        return ""
    if _WIN_ABS.match(text) or text.startswith(("\\\\", "//", "/")):
        text = os.path.basename(text.replace("\\", "/"))
    return text[:limit]


def _repo(value):
    return _text(value, 2000)


def _pack_key(pack):
    pack = pack or {}
    repo = comfy_runtime._norm_repo(_repo(pack.get("repo") or pack.get("url")))
    if repo:
        return repo
    return _name(pack.get("title") or pack.get("name") or "").casefold()


def _requirements(values):
    out, seen = [], set()
    for value in values or []:
        text = _text(value, 200)
        if _WIN_ABS.match(text) or text.startswith(("/", "./", "../")):
            continue           # 本地路径不是可复现依赖，也不该进锁文件
        key = text.casefold()
        if text and key not in seen:
            seen.add(key)
            out.append(text)
        if len(out) >= MAX_REQUIREMENTS:
            break
    return out


def _lock_pack(pack, nodes, installed, disabled):
    return {
        "title": _name(pack.get("title") or pack.get("name") or ""),
        "repo": _repo(pack.get("repo") or pack.get("url") or ""),
        "version": _text(pack.get("version"), 100),
        "commit": _text(pack.get("commit"), 40),
        "installed": bool(installed),
        "disabled": bool(disabled),
        "requirements": _requirements(pack.get("requirements") or []),
        "requirements_status": _text(pack.get("requirements_status"), 20) or "unknown",
        "nodes": sorted({_text(n, 200) for n in nodes or [] if _text(n, 200)})[:MAX_NODES_PER_PACK],
    }


def build_lock(workflow_row, status, matches, now=None):
    """生成锁 dict；workflow_row 来自工作流库扫描（含 node_types/models/title/path）。"""
    row = workflow_row or {}
    status = status or {}
    all_classes = sorted({_text(cls, 200) for cls in (row.get("node_types") or [])
                          if _text(cls, 200)})
    classes = all_classes[:MAX_CLASSES]
    check = comfy_runtime.check_workflow([{"type": cls} for cls in classes], status)
    missing = {str(item.get("class_type") or ""): item
               for item in check.get("missing") or []}
    unknown = {str(item.get("class_type") or ""): item
               for item in check.get("unknown") or []}
    class_rows = []
    for cls in classes:
        if cls in comfy_runtime.FRONTEND_ONLY:
            class_rows.append({"class_type": cls, "status": "frontend"})
        elif cls in missing:
            entry = missing[cls]
            class_rows.append({
                "class_type": cls, "status": "missing",
                "packs": [{"title": _name(p.get("title")), "repo": _repo(p.get("url") or p.get("repo"))}
                          for p in (entry.get("packs") or [])[:5]],
            })
        elif cls in unknown:
            class_rows.append({"class_type": cls, "status": "unknown"})
        else:
            class_rows.append({"class_type": cls, "status": "available"})

    packs = status.get("packs") or {}
    installed = list(packs.get("installed") or [])
    disabled = list(packs.get("disabled") or [])
    owners = (status.get("manager") or {}).get("class_map") or {}
    required = set(classes)
    missing_classes = [item["class_type"] for item in class_rows if item["status"] == "missing"]
    owner_keys = {}
    for cls in classes:
        for owner in owners.get(cls) or []:
            key = _pack_key(owner)
            if key:
                owner_keys.setdefault(key, set()).add(cls)

    pack_rows, seen, truncated_packs = [], set(), False
    for pack, is_installed in [(p, True) for p in installed] + [(p, False) for p in disabled]:
        key = _pack_key(pack)
        nodes = set(pack.get("nodes") or []) & required
        if not nodes:
            nodes = owner_keys.get(key) or set()
        if not nodes or key in seen:
            continue
        seen.add(key)
        if len(pack_rows) >= MAX_PACKS:
            truncated_packs = True
            break
        pack_rows.append(_lock_pack(pack, nodes, is_installed, not is_installed))
    for cls in missing_classes:
        for owner in owners.get(cls) or []:
            key = _pack_key(owner)
            if not key or key in seen:
                continue
            seen.add(key)
            if len(pack_rows) >= MAX_PACKS:
                truncated_packs = True
                break
            pack_rows.append(_lock_pack(owner, [cls], False, False))
        if truncated_packs:
            break

    model_rows, truncated_models = [], False
    for match in matches or []:
        if len(model_rows) >= MAX_MODELS:
            truncated_models = True
            break
        if not isinstance(match, dict):
            continue
        model_rows.append({
            "name": _name(match.get("name") or match.get("ref")),
            "type": _text(match.get("type"), 80),
            "base": _text(match.get("base"), 80),
            "match": _text(match.get("match"), 20) or "unknown",
            "model_id": _text(match.get("model_id"), 40),
            "version_id": _text(match.get("version_id"), 40),
            "sha256": _text(match.get("sha256_full"), 64).lower(),
        })

    notes = []
    if not status.get("reachable"):
        notes.append("导出时 ComfyUI 未连接：节点可用性来自已安装节点包映射，无法证明核心节点。")
    if not (status.get("manager") or {}).get("found"):
        notes.append("未找到 ComfyUI-Manager 节点映射：无法把节点归到具体节点包。")
    if truncated_packs or truncated_models or len(all_classes) > len(classes):
        notes.append("部分列表达到上限，锁文件只覆盖前 %d 个节点包 / %d 个模型 / %d 个节点。"
                     % (MAX_PACKS, MAX_MODELS, MAX_CLASSES))
    return {
        "format": FORMAT,
        "version": VERSION,
        "created_at": int(now if now is not None else time.time()),
        "workflow": {
            "name": _name(row.get("title") or os.path.basename(str(row.get("path") or ""))),
            "node_count": int(row.get("node_count") or 0),
            "models": len(model_rows),
        },
        "comfyui": {"reachable": bool(status.get("reachable")),
                    "mode": _text(status.get("mode"), 20) or "unknown"},
        "packs": pack_rows,
        "models": model_rows,
        "classes": class_rows,
        "truncated": {"packs": truncated_packs, "models": truncated_models,
                      "classes": len(all_classes) > len(classes)},
        "notes": notes,
    }


def validate_lock(raw):
    """导入前校验并规整锁 JSON；超限或格式不符时拒绝。"""
    if isinstance(raw, str):
        if len(raw.encode("utf-8", "replace")) > MAX_LOCK_BYTES:
            return {"ok": False, "msg": "环境锁超过 1MB，已拒绝"}
        try:
            raw = json.loads(raw)
        except Exception as e:
            return {"ok": False, "msg": "环境锁不是有效 JSON：%s" % _text(e, 160)}
    if not isinstance(raw, dict):
        return {"ok": False, "msg": "环境锁必须是 JSON 对象"}
    if raw.get("format") != FORMAT:
        return {"ok": False, "msg": "不是 CivitaiFreeTool 环境锁（format 不匹配）"}
    if raw.get("version") not in (VERSION, str(VERSION)):
        return {"ok": False, "msg": "环境锁版本不支持：%s" % _text(raw.get("version"), 40)}
    workflow = raw.get("workflow") if isinstance(raw.get("workflow"), dict) else {}
    packs, models, classes, warnings = [], [], [], []
    for item in (raw.get("packs") or [])[:MAX_PACKS]:
        if not isinstance(item, dict):
            continue
        packs.append({
            "title": _name(item.get("title")),
            "repo": _repo(item.get("repo")),
            "version": _text(item.get("version"), 100),
            "commit": _text(item.get("commit"), 40),
            "installed": bool(item.get("installed")),
            "disabled": bool(item.get("disabled")),
            "requirements": _requirements(item.get("requirements") or []),
            "requirements_status": _text(item.get("requirements_status"), 20) or "unknown",
            "nodes": [_text(n, 200) for n in (item.get("nodes") or [])[:MAX_NODES_PER_PACK]
                      if _text(n, 200)],
        })
    for item in (raw.get("models") or [])[:MAX_MODELS]:
        if not isinstance(item, dict):
            continue
        models.append({
            "name": _name(item.get("name")),
            "type": _text(item.get("type"), 80),
            "base": _text(item.get("base"), 80),
            "match": _text(item.get("match"), 20) or "unknown",
            "model_id": _text(item.get("model_id"), 40),
            "version_id": _text(item.get("version_id"), 40),
            "sha256": _text(item.get("sha256"), 64).lower()
                      if len(_text(item.get("sha256"), 64)) == 64 else "",
        })
    for item in (raw.get("classes") or [])[:MAX_CLASSES]:
        cls = _text(item.get("class_type") if isinstance(item, dict) else item, 200)
        if cls and cls not in classes:
            classes.append(cls)
    if len(raw.get("packs") or []) > MAX_PACKS:
        warnings.append("节点包超过 %d 条，已截断" % MAX_PACKS)
    if len(raw.get("models") or []) > MAX_MODELS:
        warnings.append("模型超过 %d 条，已截断" % MAX_MODELS)
    if len(raw.get("classes") or []) > MAX_CLASSES:
        warnings.append("节点 class 超过 %d 条，已截断" % MAX_CLASSES)
    created = raw.get("created_at")
    try:
        created = max(0, int(created or 0))
    except (TypeError, ValueError, OverflowError):
        created = 0
    return {
        "ok": True,
        "lock": {
            "format": FORMAT, "version": VERSION, "created_at": created,
            "workflow": {"name": _name(workflow.get("name")),
                         "node_count": int(workflow.get("node_count") or 0),
                         "models": int(workflow.get("models") or len(models))},
            "comfyui": raw.get("comfyui") if isinstance(raw.get("comfyui"), dict) else {},
            "packs": packs, "models": models, "classes": classes,
            "truncated": raw.get("truncated") if isinstance(raw.get("truncated"), dict) else {},
            "notes": [_text(n, 300) for n in (raw.get("notes") or [])[:20] if _text(n, 300)],
        },
        "warnings": warnings,
    }


def diff_lock(lock, status, index):
    """对比锁与本机：节点包/模型/节点 class 三组差异；只读，不给安装动作。"""
    status = status or {}
    packs = status.get("packs") or {}
    local_by_key = {}
    for pack in packs.get("installed") or []:
        local_by_key[_pack_key(pack)] = {"pack": pack, "disabled": False}
    for pack in packs.get("disabled") or []:
        local_by_key[_pack_key(pack)] = {"pack": pack, "disabled": True}

    pack_rows = []
    pack_counts = {"same": 0, "changed": 0, "missing": 0, "disabled": 0}
    for item in lock.get("packs") or []:
        key = _pack_key(item)
        local = local_by_key.get(key) or {}
        local_pack = local.get("pack") or {}
        problems = []
        if not local_pack:
            state = "missing"
        else:
            state = "disabled" if local.get("disabled") else "same"
            if item.get("commit") and local_pack.get("commit") \
                    and item["commit"] != local_pack["commit"]:
                problems.append("commit 变了")
            if item.get("version") and local_pack.get("version") \
                    and item["version"] != local_pack["version"]:
                problems.append("版本变了")
            lock_reqs = {r.casefold() for r in _requirements(item.get("requirements") or [])}
            local_reqs = {r.casefold() for r in _requirements(local_pack.get("requirements") or [])}
            if lock_reqs and local_reqs and lock_reqs != local_reqs:
                problems.append("依赖声明变了")
            elif lock_reqs and not local_reqs:
                problems.append("本机未声明依赖（unknown）")
            if problems and state == "same":
                state = "changed"
        pack_counts[state] = pack_counts.get(state, 0) + 1
        pack_rows.append({
            "title": item.get("title") or "",
            "repo": item.get("repo") or "",
            "state": state,
            "installed": bool(local_pack),
            "problems": problems,
            "version": {"lock": item.get("version") or "", "local": local_pack.get("version") or ""},
            "commit": {"lock": item.get("commit") or "", "local": local_pack.get("commit") or ""},
            "requirements": {
                "lock": len(item.get("requirements") or []),
                "local": len(local_pack.get("requirements") or []),
            },
            "nodes": item.get("nodes") or [],
        })

    model_rows = []
    model_counts = {"local": 0, "duplicate": 0, "exact": 0, "candidate": 0}
    for item in lock.get("models") or []:
        ref = {"name": item.get("name") or ""}
        if item.get("model_id"):
            ref["modelId"] = item["model_id"]
        if item.get("version_id"):
            ref["modelVersionId"] = item["version_id"]
        match = model_deps.match_ref(index, ref) if ref.get("name") or ref.get("modelId") else {}
        if match.get("ambiguous"):
            state = "duplicate"
        elif match.get("local"):
            state = "local"
        elif match.get("match") == "exact":
            state = "exact"
        else:
            state = "candidate"
        lock_hash = str(item.get("sha256") or "").lower()
        local_hash = str(match.get("sha256_full") or "").lower()
        hash_state = ("not_locked" if not lock_hash else
                      "unknown" if not local_hash else
                      "match" if lock_hash == local_hash else "mismatch")
        if hash_state == "mismatch":
            state = "hash_mismatch" if state == "local" else state
        model_counts[state] = model_counts.get(state, 0) + 1
        model_rows.append({
            "name": item.get("name") or "",
            "type": item.get("type") or "",
            "base": item.get("base") or "",
            "lock_match": item.get("match") or "",
            "state": state,
            "model_id": item.get("model_id") or "",
            "version_id": item.get("version_id") or "",
            "sha256": lock_hash,
            "local_sha256": local_hash,
            "hash_state": hash_state,
            "local_count": len(match.get("paths") or []) if match.get("ambiguous") else int(bool(match.get("local"))),
        })

    class_list = []
    for item in lock.get("classes") or []:
        cls = _text(item.get("class_type") if isinstance(item, dict) else item, 200)
        if cls:
            class_list.append(cls)
    check = comfy_runtime.check_workflow([{"type": cls} for cls in class_list], status)
    missing = {str(item.get("class_type") or "") for item in check.get("missing") or []}
    unknown = {str(item.get("class_type") or "") for item in check.get("unknown") or []}
    class_rows = []
    class_counts = {"available": 0, "missing": 0, "unknown": 0, "frontend": 0}
    for cls in class_list:
        if cls in comfy_runtime.FRONTEND_ONLY:
            state = "frontend"
        elif cls in missing:
            state = "missing"
        elif cls in unknown:
            state = "unknown"
        else:
            state = "available"
        class_counts[state] = class_counts.get(state, 0) + 1
        class_rows.append({"class_type": cls, "state": state})

    suggestions = []
    for row in pack_rows[:MAX_REPORT_ROWS]:
        if row["state"] == "missing":
            suggestions.append("缺少节点包：%s%s" % (row["title"] or row["repo"] or "未命名",
                                                    "（%s）" % row["repo"] if row["repo"] else ""))
        elif row["state"] == "disabled":
            suggestions.append("节点包已存在但被禁用：%s" % (row["title"] or row["repo"]))
    for row in model_rows[:MAX_REPORT_ROWS]:
        if row["state"] in ("exact", "candidate"):
            suggestions.append("缺少模型：%s（%s）" % (
                row["name"] or "未命名",
                "可按版本精确补齐" if row["state"] == "exact" else "需要选择版本或候选"))
        elif row["state"] == "duplicate":
            suggestions.append("本机同名模型有多份：%s" % (row["name"] or "未命名"))
        elif row["state"] == "hash_mismatch":
            suggestions.append("模型 SHA256 与锁文件不一致，未自动替换：%s" % (row["name"] or "未命名"))
    if class_counts["missing"]:
        suggestions.append("有 %d 类节点在本机不可用" % class_counts["missing"])

    notes = []
    if not status.get("reachable"):
        notes.append("ComfyUI 未连接：节点是否可用只能标 unknown，不能据此认定缺失。")
    if not (status.get("manager") or {}).get("found"):
        notes.append("未找到节点映射：未装节点包的归属无法自动判断。")
    differences = (pack_counts["missing"] + pack_counts["changed"] + pack_counts["disabled"]
                   + model_counts["exact"] + model_counts["candidate"]
                   + model_counts["duplicate"] + model_counts.get("hash_mismatch", 0)
                   + class_counts["missing"])
    return {
        "ok": True,
        "workflow": lock.get("workflow") or {},
        "created_at": int(lock.get("created_at") or 0),
        "comfyui": {"reachable": bool(status.get("reachable")),
                    "mode": _text(status.get("mode"), 20) or "unknown"},
        "summary": {"packs": pack_counts, "models": model_counts, "classes": class_counts,
                    "differences": differences},
        "packs": pack_rows[:MAX_REPORT_ROWS],
        "models": model_rows[:MAX_REPORT_ROWS],
        "classes": class_rows[:MAX_CLASSES],
        "suggestions": suggestions[:30],
        "notes": notes,
        "warnings": [],
    }
