# -*- coding: utf-8 -*-
"""应用状态 schema 迁移：版本清单、迁移前备份、dry-run 与失败不切换。

只处理本应用自己的 JSON 状态；数据目录迁移（复制整个目录）仍由 data_storage 负责。
当前注册的 v1 只做结构归一化，不删除字段，不读写模型/媒体文件。
"""
import json
import os
import shutil
import time

CURRENT = 1
MANIFEST = "state_schema.json"
FILE_TARGETS = {"asset_state.json": 1, "download_batches.json": 1, "tab_cleanup.json": 1,
                "model_watch.json": 1, "extension_logs.json": 1}
BACKUP_DIR = "state_migrations"
SECRET_FILES = ("user_config.json",)
# 迁移前备份覆盖 app_state.STATE_FILES 的全部非密钥状态文件；密钥文件单独由
# app_state 的显式导出/恢复流程处理，不进入迁移备份。
try:
    import app_state as _app_state
    FILES = tuple(name for name, _label, _kind in _app_state.STATE_FILES
                  if name not in SECRET_FILES)
except Exception:  # 独立运行时保留最小清单，避免状态迁移因导入失败整体不可用
    FILES = ("jobs.json", "saved_searches.json", "operation_journal.json",
             "app_trash.json", "recent_searches.json", "comfy_install_journal.json")


def _path(app_dir):
    return os.path.join(str(app_dir or ""), MANIFEST)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError, TypeError):
        return None


def _write_json(path, data):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def manifest(app_dir):
    data = _read_json(_path(app_dir))
    if not isinstance(data, dict):
        return {"version": 0, "migrated_at": 0, "files": [], "file_versions": {}}
    try:
        version = int(data.get("version") or 0)
    except (TypeError, ValueError, OverflowError):
        version = 0
    versions = data.get("file_versions") if isinstance(data.get("file_versions"), dict) else {}
    return {"version": max(0, version),
            "migrated_at": int(data.get("migrated_at") or 0),
            "files": list(data.get("files") or []),
            "file_versions": {str(k): int(v) for k, v in versions.items()
                              if isinstance(v, int) or str(v).isdigit()}}


def _normalize_jobs(data):
    jobs = data.get("jobs") if isinstance(data, dict) else data
    if not isinstance(jobs, list):
        return data, False
    changed = False
    for job in jobs:
        if not isinstance(job, dict):
            continue
        if not isinstance(job.get("meta"), dict):
            job["meta"] = {}
            changed = True
        if "schema_version" not in job:
            job["schema_version"] = CURRENT
            changed = True
    return ({"jobs": jobs} if isinstance(data, dict) else jobs), changed


def _normalize_saved(data):
    if not isinstance(data, dict):
        return data, False
    entries = data.get("entries")
    if not isinstance(entries, list):
        return data, False
    changed = False
    for entry in entries:
        if isinstance(entry, dict) and not entry.get("id"):
            entry["id"] = "legacy-%d" % (entries.index(entry) + 1)
            changed = True
    return data, changed


def _migrate_v1(app_dir):
    changed = []
    for name, normalizer in (("jobs.json", _normalize_jobs),
                             ("saved_searches.json", _normalize_saved)):
        path = os.path.join(app_dir, name)
        data = _read_json(path)
        if data is None:
            continue
        data, dirty = normalizer(data)
        if dirty:
            _write_json(path, data)
            changed.append(name)
    return changed


MIGRATIONS = {1: _migrate_v1}


def preview(app_dir):
    current = manifest(app_dir)["version"]
    pending = [version for version in sorted(MIGRATIONS) if version > current]
    files = [name for name in FILES if os.path.isfile(os.path.join(app_dir, name))]
    versions = manifest(app_dir)["file_versions"]
    return {"ok": True, "current": current, "target": CURRENT,
            "future": current > CURRENT, "pending": pending, "files": files,
            "tracked": list(FILES), "uncovered": [name for name in SECRET_FILES
                                                  if os.path.isfile(os.path.join(app_dir, name))],
            "file_versions": versions,
            "target_file_versions": {name: FILE_TARGETS.get(name, 1) for name in files},
            "backup": os.path.join(app_dir, BACKUP_DIR)}


def migrate(app_dir, dry_run=True, now=None):
    app_dir = str(app_dir or "")
    info = preview(app_dir)
    if info.get("future"):
        return {**info, "ok": False, "changed": [], "dry_run": bool(dry_run),
                "msg": "状态版本 %d 高于当前应用支持的 v%d；拒绝降级覆盖，请使用新版本应用"
                % (info["current"], CURRENT)}
    if not info["pending"]:
        return {**info, "ok": True, "changed": [], "dry_run": bool(dry_run),
                "msg": "状态已是最新版本"}
    if dry_run:
        return {**info, "ok": True, "changed": [], "dry_run": True,
                "msg": "将迁移 %d 个版本；dry-run 未写盘" % len(info["pending"])}
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now or time.time()))
    backup = os.path.join(app_dir, BACKUP_DIR, "pre-v%d-%s" % (CURRENT, stamp))
    changed = []
    try:
        os.makedirs(backup, exist_ok=True)
        for name in info["files"]:
            source = os.path.join(app_dir, name)
            if os.path.isfile(source):
                shutil.copy2(source, os.path.join(backup, name))
        for version in info["pending"]:
            changed.extend(MIGRATIONS[version](app_dir))
        versions = dict(manifest(app_dir).get("file_versions") or {})
        for name in info["files"]:
            versions[name] = FILE_TARGETS.get(name, 1)
        _write_json(_path(app_dir), {"version": CURRENT, "migrated_at": int(now or time.time()),
                                     "files": changed, "file_versions": versions, "backup": backup})
    except Exception as exc:
        return {**info, "ok": False, "changed": changed, "dry_run": False,
                "backup": backup, "msg": "状态迁移失败，清单未切换；原文件仍可用：%s"
                % str(exc)[:180]}
    return {**info, "ok": True, "changed": changed, "dry_run": False,
            "backup": backup, "msg": "状态已迁移到 v%d" % CURRENT}


def ensure(app_dir):
    """启动时调用：未迁移则执行；已有清单则只读返回，不阻塞应用启动。"""
    try:
        current = manifest(app_dir)["version"]
        if current > CURRENT:
            return {"ok": False, "changed": [],
                    "msg": "状态版本 %d 高于当前应用支持的 v%d；未做任何写入"
                    % (current, CURRENT)}
        if current == CURRENT:
            return {"ok": True, "changed": [], "msg": "状态已是最新版本"}
        return migrate(app_dir, dry_run=False)
    except Exception as exc:
        return {"ok": False, "msg": "状态迁移检查失败：%s" % str(exc)[:180]}
