# -*- coding: utf-8 -*-
"""应用状态自检、脱敏备份与恢复。

只读写软件数据目录里的状态文件；不碰模型、媒体本体与回收站。
备份清单不含绝对路径；恢复默认保留本机当前密钥，写入前先备份当前状态。
"""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import zipfile

import config

FORMAT = "cft-state"
VERSION = 1
MAX_BACKUP_BYTES = 2 * 1024 * 1024 * 1024
MAX_FILES = 100000
SECRET_KEYS = ("api_key", "webhook_secret", "webhook_url", "baidu_key")
RECOVERY_PREFIX = "CFT-recovery-"
RECOVERY_RE = re.compile(r"^CFT-recovery-\d{8}-\d{6}\.zip$")
RECOVERY_KEEP_DEFAULT = 5
RECOVERY_INTERVAL_DEFAULT = 7

STATE_FILES = (
    ("user_config.json", "设置", "dict"),
    ("download_tasks.json", "下载队列", "list"),
    ("download_history.json", "下载历史", "list"),
    ("model_updates.json", "更新检查缓存", "dict"),
    ("update_whitelist.json", "更新白名单", "list"),
    ("update_journal.json", "更新记录", "list"),
    ("analyzed_workflows.json", "分析历史", "list"),
    ("todo_downloads.json", "到期提醒", "list"),
    ("organize_log.json", "整理日志", "list"),
    ("model_archive.json", "模型归档清单", "dict"),
    ("smart_albums.json", "智能相册", "dict"),
    ("ext_archive_history.json", "扩展归档历史", "list"),
    ("tab_cleanup.json", "标签页清理账本", "dict"),
    ("tab_pending.json", "新标签页待确认队列", "dict"),
    ("asset_state.json", "资产真相账本", "dict"),
    ("download_batches.json", "下载批次账本", "dict"),
    ("model_watch.json", "模型更新订阅", "dict"),
    ("extension_logs.json", "扩展诊断日志", "dict"),
    ("model_dispositions.json", "模型处置标记", "dict"),
    ("model_trial_marks.json", "模型试跑标记", "dict"),
    ("jobs.json", "作业中心", "dict"),
    ("repair_sessions.json", "修复会话勾选", "dict"),
    ("storage_move_journal.json", "迁移日志", "dict"),
    ("operation_journal.json", "操作历史", "dict"),
    ("saved_searches.json", "保存的搜索", "dict"),
    ("recent_searches.json", "最近搜索", "dict"),
    ("comfy_install_journal.json", "ComfyUI 安装记录", "dict"),
    ("app_trash.json", "应用回收站索引", "dict"),
    ("state_schema.json", "状态版本", "dict"),
    ("storage_history.json", "存储容量历史", "dict"),
    ("gallery_archive_index.json", "社区 Gallery 去重索引", "dict"),
)
# model_hash_index.json 与 media_posters 不在这里：它们按 include_hash_index / include_posters
# 开关单独打包（体积上限与符号链接检查在 _backup/_restore 里），audit() 不覆盖。


def app_dir():
    return os.path.abspath(config.APP_DIR)


def _text(value, limit=500):
    return str(value or "").replace("\x00", "")[:limit]


def _within(root, path):
    root = os.path.normcase(os.path.abspath(root))
    path = os.path.normcase(os.path.abspath(path))
    return path == root or path.startswith(root + os.sep)


def _is_reparse(path):
    try:
        if os.path.islink(path):
            return True
        st = os.stat(path, follow_symlinks=False)
    except (OSError, ValueError):
        return False
    return bool(getattr(st, "st_file_attributes", 0) & 0x400)


def _has_reparse_component(root, path):
    """路径自身或任一已存在的父级是符号链接/junction 时返回 True。"""
    root = os.path.abspath(str(root or ""))
    target = os.path.abspath(str(path or ""))
    try:
        rel = os.path.relpath(target, root)
    except ValueError:
        return True
    if rel == ".":
        return _is_reparse(root)
    if rel.startswith(".."):
        return True
    current = root
    if _is_reparse(current):
        return True
    for part in rel.split(os.sep):
        current = os.path.join(current, part)
        if _is_reparse(current):
            return True
        if not os.path.exists(current):
            break
    return False


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f), ""
    except FileNotFoundError:
        return None, "文件不存在"
    except Exception as e:
        return None, "JSON 读取失败：%s" % _text(e, 160)


def _type_ok(value, kind):
    if kind == "dict":
        return isinstance(value, dict)
    if kind == "list":
        return isinstance(value, list)
    return True


def _state_path(name):
    return os.path.join(app_dir(), name)


def _audit_json(name, label, kind):
    path = _state_path(name)
    row = {"name": name, "label": label, "kind": kind, "exists": os.path.isfile(path),
           "size": 0, "mtime": 0, "valid": None, "type_ok": None,
           "backup_available": False, "backup_valid": None, "recoverable": False,
           "warnings": []}
    if row["exists"]:
        try:
            st = os.stat(path)
            row["size"] = int(st.st_size)
            row["mtime"] = int(st.st_mtime)
        except OSError:
            row["warnings"].append("无法读取文件状态")
        value, err = _read_json(path)
        if err:
            row["valid"] = False
            row["warnings"].append(err)
        else:
            row["valid"] = True
            row["type_ok"] = _type_ok(value, kind)
            if not row["type_ok"]:
                row["valid"] = False
                row["warnings"].append("JSON 类型不符合预期")
    bak = path + ".bak"
    if os.path.isfile(bak):
        row["backup_available"] = True
        bvalue, berr = _read_json(bak)
        row["backup_valid"] = not berr and _type_ok(bvalue, kind)
        if berr:
            row["warnings"].append("备份：" + berr)
        elif not row["backup_valid"]:
            row["warnings"].append("备份 JSON 类型不符合预期")
    row["recoverable"] = bool(row["backup_valid"] and not row["valid"])
    return row


def _audit_sqlite():
    path = os.path.join(app_dir(), "media_library.db")
    out = {"name": "media_library.db", "exists": os.path.isfile(path), "size": 0,
           "integrity": "missing", "items": 0, "tags": 0, "warnings": []}
    if not out["exists"]:
        return out
    try:
        out["size"] = int(os.path.getsize(path))
    except OSError:
        pass
    try:
        conn = sqlite3.connect(path, timeout=5)
        try:
            conn.execute("PRAGMA query_only=ON")
            row = conn.execute("PRAGMA integrity_check").fetchone()
            out["integrity"] = str(row[0]) if row else "unknown"
            try:
                out["items"] = int(conn.execute("SELECT COUNT(*) FROM items").fetchone()[0])
            except sqlite3.Error:
                pass
            try:
                out["tags"] = int(conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0])
            except sqlite3.Error:
                pass
        finally:
            conn.close()
    except sqlite3.Error as e:
        out["integrity"] = "error"
        out["warnings"].append("资源库读取失败：%s" % _text(e, 160))
    return out


def audit():
    rows = [_audit_json(*item) for item in STATE_FILES]
    sqlite_row = _audit_sqlite()
    warnings = []
    storage_warning = _text(getattr(config, "STORAGE_WARNING", ""), 500)
    if storage_warning:
        warnings.append(storage_warning)
    for row in rows:
        warnings.extend("%s：%s" % (row["name"], w) for w in row["warnings"])
    warnings.extend(sqlite_row.get("warnings") or [])
    summary = {
        "ok": sum(1 for row in rows if row["valid"]),
        "missing": sum(1 for row in rows if not row["exists"]),
        "invalid": sum(1 for row in rows if row["exists"] and row["valid"] is False),
        "recoverable": sum(1 for row in rows if row["recoverable"]),
        "warnings": len(warnings),
    }
    if sqlite_row["exists"] and sqlite_row["integrity"] == "ok":
        summary["ok"] += 1
    return {"ok": True, "dir": app_dir(), "storage_warning": storage_warning,
            "files": rows, "sqlite": sqlite_row, "summary": summary,
            "warnings": list(dict.fromkeys(warnings))}


def _sanitize_config(value):
    cfg = dict(value) if isinstance(value, dict) else {}
    redacted = []
    for key in SECRET_KEYS:
        if key in cfg:
            cfg[key] = ""
            redacted.append(key)
    if "@" in str(cfg.get("proxy_address") or ""):
        cfg["proxy_address"] = ""
        redacted.append("proxy_address")
    return cfg, redacted


def _add_bytes(zf, name, data):
    info = zipfile.ZipInfo(name)
    info.date_time = time.localtime()[:6]
    info.compress_type = zipfile.ZIP_DEFLATED
    zf.writestr(info, data)


def _backup_sqlite(zf, db_path):
    fd, tmp = tempfile.mkstemp(prefix=".cft-state-db-", suffix=".db")
    os.close(fd)
    try:
        src = sqlite3.connect(db_path, timeout=15)
        try:
            dst = sqlite3.connect(tmp)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        zf.write(tmp, "data/media_library.db")
        return int(os.path.getsize(tmp)), _sha256_file(tmp)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _write_backup(dest_path, include_hash_index=False, include_posters=False,
                  allow_any_dir=False):
    dest = os.path.abspath(str(dest_path or ""))
    if not dest:
        return {"ok": False, "msg": "请选择备份文件位置"}
    if not dest.lower().endswith(".zip"):
        dest += ".zip"
    folder = os.path.dirname(dest)
    if not os.path.isdir(folder):
        return {"ok": False, "msg": "备份目录不存在，请先选择有效目录"}
    if not allow_any_dir:
        install_dir = os.path.abspath(str(getattr(config, "INSTALL_DIR", "") or ""))
        if install_dir and _within(install_dir, dest) and not getattr(sys, "frozen", False):
            return {"ok": False, "msg": "备份不能写入源码目录；请选择其它位置"}
    fd, tmp = tempfile.mkstemp(prefix=".cft-state-", suffix=".zip", dir=folder)
    os.close(fd)
    files, redacted, warnings = [], [], []
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, label, kind in STATE_FILES:
                path = _state_path(name)
                if not os.path.isfile(path):
                    warnings.append("%s 不存在，未备份" % name)
                    continue
                value, err = _read_json(path)
                if err:
                    warnings.append("%s 无效，未备份：%s" % (name, err))
                    continue
                if not _type_ok(value, kind):
                    warnings.append("%s 类型不符合预期，未备份" % name)
                    continue
                if name == "user_config.json":
                    value, keys = _sanitize_config(value)
                    redacted.extend(keys)
                data = json.dumps(value, ensure_ascii=False, indent=1).encode("utf-8")
                zf.writestr("data/" + name, data)
                files.append({"name": name, "label": label, "kind": "json",
                              "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
            db_path = os.path.join(app_dir(), "media_library.db")
            if os.path.isfile(db_path):
                db_size, db_sha = _backup_sqlite(zf, db_path)
                files.append({"name": "media_library.db", "label": "资源库索引",
                              "kind": "sqlite", "size": db_size, "sha256": db_sha})
            if include_hash_index:
                hpath = _state_path("model_hash_index.json")
                if os.path.isfile(hpath):
                    if os.path.getsize(hpath) <= MAX_BACKUP_BYTES:
                        zf.write(hpath, "data/model_hash_index.json")
                        files.append({"name": "model_hash_index.json", "label": "内容哈希索引",
                                      "kind": "json", "size": os.path.getsize(hpath),
                                      "sha256": _sha256_file(hpath)})
                    else:
                        warnings.append("内容哈希索引超过备份上限，未备份")
            if include_posters:
                root = _state_path("media_posters")
                added = 0
                total = 0
                if os.path.isdir(root) and not _is_reparse(root):
                    for dirpath, dirnames, filenames in os.walk(root):
                        dirnames[:] = [d for d in dirnames if not d.startswith(".")
                                       and not _is_reparse(os.path.join(dirpath, d))]
                        for filename in filenames:
                            if added >= MAX_FILES or total >= MAX_BACKUP_BYTES:
                                warnings.append("海报缓存超过备份上限，已截断")
                                break
                            full = os.path.join(dirpath, filename)
                            if os.path.islink(full) or _is_reparse(full) or not os.path.isfile(full):
                                continue
                            rel = os.path.relpath(full, root).replace("\\", "/")
                            if rel.startswith("..") or "/../" in ("/" + rel):
                                continue
                            try:
                                with open(full, "rb") as f:
                                    data = f.read()
                            except OSError:
                                continue
                            zf.writestr("data/media_posters/" + rel, data)
                            added += 1
                            total += len(data)
                        if added >= MAX_FILES or total >= MAX_BACKUP_BYTES:
                            break
                files.append({"name": "media_posters", "label": "资源库海报缓存",
                              "kind": "dir", "size": total, "count": added, "sha256": ""})
            manifest = {
                "format": FORMAT, "version": VERSION,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "files": files, "redacted_keys": sorted(set(redacted)),
                "optional": {"hash_index": bool(include_hash_index),
                             "posters": bool(include_posters)},
            }
            _add_bytes(zf, "manifest.json",
                       json.dumps(manifest, ensure_ascii=False, indent=1).encode("utf-8"))
        os.replace(tmp, dest)
        tmp = ""
        return {"ok": True, "path": dest, "size": os.path.getsize(dest),
                "files": files, "redacted_keys": sorted(set(redacted)),
                "warnings": warnings}
    except Exception as e:
        return {"ok": False, "msg": "备份失败：%s" % _text(e, 200), "warnings": warnings}
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def backup(dest_path, include_hash_index=False, include_posters=False,
           confirm_overwrite=False):
    dest = os.path.abspath(str(dest_path or ""))
    if not dest.lower().endswith(".zip"):
        dest += ".zip"
    if os.path.exists(dest) and not confirm_overwrite:
        return {"ok": False, "need_confirm": True,
                "msg": "目标备份已存在，确认后才覆盖", "path": dest}
    return _write_backup(dest, include_hash_index, include_posters)


def clamp_keep(value):
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        number = RECOVERY_KEEP_DEFAULT
    return max(1, min(30, number))


def clamp_interval(value):
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        number = RECOVERY_INTERVAL_DEFAULT
    return max(1, min(30, number))


def _dir_writable(path):
    try:
        fd, tmp = tempfile.mkstemp(prefix=".cft-recovery-", suffix=".tmp", dir=path)
    except OSError:
        return False
    os.close(fd)
    try:
        os.unlink(tmp)
    except OSError:
        pass
    return True


def recovery_dir_state(value, check_write=False):
    """规范化恢复点目录并返回不可用原因；原因为空表示可用（空路径=尚未设置）。"""
    text = str(value or "").strip()
    if not text:
        return "", "尚未设置恢复点目录"
    target = os.path.abspath(os.path.expanduser(text))
    if not os.path.isdir(target):
        return target, "恢复点目录不存在"
    if _is_reparse(target):
        return target, "恢复点目录是符号链接或 junction"
    install = os.path.abspath(str(getattr(config, "INSTALL_DIR", "") or ""))
    if install and _within(install, target) and not getattr(sys, "frozen", False):
        return target, "恢复点目录不能是源码目录"
    if check_write and not _dir_writable(target):
        return target, "恢复点目录不可写"
    return target, ""


def recovery_points(dir_path):
    """只读列出目录顶层的恢复点；不建目录、不写盘，非本应用命名的文件不返回。"""
    target, reason = recovery_dir_state(dir_path)
    out = {"ok": True, "dir": target, "valid": not bool(reason), "reason": reason,
           "items": [], "count": 0, "total_size": 0, "warnings": []}
    if reason:
        return out
    try:
        names = sorted(os.listdir(target), reverse=True)
    except OSError as e:
        out["valid"] = False
        out["reason"] = "恢复点目录读取失败：%s" % _text(e, 160)
        return out
    for name in names:
        if not RECOVERY_RE.match(name):
            continue
        path = os.path.join(target, name)
        try:
            if _is_reparse(path) or not os.path.isfile(path):
                continue
            st = os.stat(path)
        except OSError:
            out["warnings"].append("%s：无法读取文件状态" % name)
            continue
        out["items"].append({"name": name, "path": path,
                             "size": int(st.st_size), "mtime": int(st.st_mtime)})
    out["count"] = len(out["items"])
    out["total_size"] = sum(item["size"] for item in out["items"])
    return out


def recovery_plan(items, keep=RECOVERY_KEEP_DEFAULT):
    """按文件名的创建时间倒序保留最新 keep 个；只匹配本应用命名。"""
    keep = clamp_keep(keep)
    matched = [dict(item) for item in (items or [])
               if isinstance(item, dict) and RECOVERY_RE.match(str(item.get("name") or ""))]
    matched.sort(key=lambda item: str(item.get("name") or ""), reverse=True)
    kept, remove = matched[:keep], matched[keep:]
    return {"ok": True, "keep": keep, "kept": kept, "remove": remove,
            "count": len(matched), "remove_count": len(remove)}


def recovery_due(cfg, now=None):
    cfg = cfg if isinstance(cfg, dict) else {}
    now = int(now if now is not None else time.time())
    interval = clamp_interval(cfg.get("recovery_interval_days"))
    enabled = cfg.get("recovery_enabled") is True
    target, reason = recovery_dir_state(cfg.get("recovery_dir"))
    try:
        last = max(0, int(cfg.get("recovery_last_at") or 0))
    except (TypeError, ValueError, OverflowError):
        last = 0
    out = {"due": False, "enabled": enabled, "dir": target, "reason": "",
           "last_at": last, "interval_days": interval, "next_at": 0}
    if not enabled:
        out["reason"] = "恢复点未开启"
        return out
    if reason:
        out["reason"] = reason
        return out
    if last <= 0:
        out.update(due=True, reason="尚未创建过恢复点")
        return out
    out["next_at"] = last + interval * 86400
    if now >= out["next_at"]:
        out["due"] = True
        out["reason"] = "已到创建间隔"
    else:
        out["reason"] = "未到创建间隔"
    return out


def rotate_recovery_points(dir_path, keep=RECOVERY_KEEP_DEFAULT, trash_fn=None):
    """只把顶层、本应用命名的旧恢复点移入回收站；无可用回收站时一个都不动。"""
    points = recovery_points(dir_path)
    out = {"ok": False, "keep": clamp_keep(keep), "kept": [], "removed": [],
           "failed": [], "msg": ""}
    if not points.get("valid"):
        out["msg"] = points.get("reason") or "恢复点目录不可用"
        return out
    plan = recovery_plan(points.get("items") or [], keep)
    out["ok"] = True
    out["kept"] = [item.get("path") for item in plan["kept"]]
    if not plan["remove"]:
        out["msg"] = "无需轮换"
        return out
    target = os.path.abspath(points.get("dir") or "")
    for item in plan["remove"]:
        path = str(item.get("path") or "")
        name = str(item.get("name") or "")
        try:
            if os.path.dirname(os.path.abspath(path)) != target \
                    or not RECOVERY_RE.match(os.path.basename(path)) \
                    or _is_reparse(path) or not os.path.isfile(path):
                out["failed"].append({"name": name, "msg": "文件已变化，未处理"})
                continue
            ok = bool(trash_fn([path])) if callable(trash_fn) else False
        except Exception:
            ok = False
        if ok:
            out["removed"].append(path)
        elif not os.path.exists(path):
            # 回收站接口返回失败但文件已不在：按实际结果记成功，避免谎报"已保留"
            out["removed"].append(path)
        else:
            out["failed"].append({"name": name, "msg": "移入回收站失败，已保留"})
    out["msg"] = ("已回收 %d 个旧恢复点" % len(out["removed"])) if out["removed"] \
        else "旧恢复点未回收"
    return out


def create_recovery(dir_path, keep=None, now=None, trash_fn=None):
    """创建一次脱敏恢复点；keep 不为 None 时按保留数轮换旧恢复点。"""
    target, reason = recovery_dir_state(dir_path, check_write=True)
    if reason:
        return {"ok": False, "msg": reason, "dir": target}
    timestamp = int(now if now is not None else time.time())
    name = time.strftime(RECOVERY_PREFIX + "%Y%m%d-%H%M%S.zip", time.localtime(timestamp))
    dest = os.path.join(target, name)
    made = backup(dest, include_hash_index=False, include_posters=False)
    if not made.get("ok"):
        made["dir"] = target
        return made
    out = {"ok": True, "path": made.get("path") or dest, "name": name, "dir": target,
           "size": int(made.get("size") or 0),
           "redacted_keys": made.get("redacted_keys") or [],
           "warnings": list(made.get("warnings") or [])}
    if keep is not None:
        rotation = rotate_recovery_points(target, keep, trash_fn=trash_fn)
        out["rotation"] = rotation
        out["warnings"].extend("轮换失败：%s" % item.get("name")
                               for item in rotation.get("failed") or [])
    return out


def _inspect_zip(zip_path):
    path = os.path.abspath(str(zip_path or ""))
    if not os.path.isfile(path):
        return {"ok": False, "msg": "备份文件不存在"}
    entries, warnings = {}, []
    try:
        with zipfile.ZipFile(path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_FILES:
                return {"ok": False, "msg": "备份文件数量超过上限"}
            total = 0
            for info in infos:
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or name.startswith("../") or "/../" in ("/" + name):
                    return {"ok": False, "msg": "备份包含非法路径：%s" % _text(name, 160)}
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    return {"ok": False, "msg": "备份包含符号链接，已拒绝"}
                if info.file_size > MAX_BACKUP_BYTES:
                    return {"ok": False, "msg": "备份单文件超过上限"}
                total += int(info.file_size)
                if total > MAX_BACKUP_BYTES:
                    return {"ok": False, "msg": "备份总大小超过上限"}
                if not info.is_dir():
                    entries[name] = info
            if "manifest.json" not in entries:
                return {"ok": False, "msg": "备份缺少 manifest.json"}
            try:
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            except Exception as e:
                return {"ok": False, "msg": "备份清单无法解析：%s" % _text(e, 160)}
            if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
                return {"ok": False, "msg": "不是 CFT 状态备份"}
            if manifest.get("version") not in (VERSION, str(VERSION)):
                return {"ok": False, "msg": "备份版本不支持"}
            listed = manifest.get("files") if isinstance(manifest.get("files"), list) else []
            for item in listed:
                name = _text((item or {}).get("name"), 200)
                if not name:
                    continue
                if name == "media_posters":
                    if not any(key.startswith("data/media_posters/") for key in entries):
                        warnings.append("清单中的海报缓存缺失")
                    continue
                if ("data/" + name) not in entries and name not in entries:
                    warnings.append("清单中的文件缺失：%s" % name)
            return {"ok": True, "zip": path, "manifest": manifest, "entries": entries,
                    "warnings": warnings}
    except zipfile.BadZipFile:
        return {"ok": False, "msg": "不是有效的 ZIP 文件"}
    except Exception as e:
        return {"ok": False, "msg": "备份读取失败：%s" % _text(e, 200)}


def _preview(inspected):
    manifest = inspected.get("manifest") or {}
    rows = []
    for item in manifest.get("files") or []:
        if not isinstance(item, dict):
            continue
        name = _text(item.get("name"), 200)
        if not name:
            continue
        current = _state_path(name)
        if name == "media_library.db":
            current = os.path.join(app_dir(), "media_library.db")
        rows.append({"name": name, "label": _text(item.get("label"), 200),
                     "kind": _text(item.get("kind"), 40),
                     "size": int(item.get("size") or 0),
                     "current_exists": bool(os.path.exists(current)),
                     "current_size": int(os.path.getsize(current)) if os.path.isfile(current) else 0})
    return {
        "ok": True, "zip": inspected.get("zip"),
        "files": rows,
        "redacted_keys": list(manifest.get("redacted_keys") or []),
        "warnings": list(inspected.get("warnings") or []),
    }


def restore_preview(zip_path):
    inspected = _inspect_zip(zip_path)
    if not inspected.get("ok"):
        return inspected
    return {"ok": True, "need_confirm": True, "preview": _preview(inspected)}


def _write_json_state(name, value):
    return bool(config._save_json_atomic(_state_path(name), value))


def _restore_sqlite(zf, info):
    fd, tmp = tempfile.mkstemp(prefix=".cft-state-restore-", suffix=".db")
    os.close(fd)
    try:
        with zf.open(info, "r") as src, open(tmp, "wb") as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
        check = sqlite3.connect(tmp)
        try:
            row = check.execute("PRAGMA integrity_check").fetchone()
            if not row or row[0] != "ok":
                return False, "备份资源库完整性检查失败"
        finally:
            check.close()
        target = os.path.join(app_dir(), "media_library.db")
        dst = sqlite3.connect(target, timeout=15)
        src = sqlite3.connect(tmp)
        try:
            src.backup(dst)
            dst.commit()
        finally:
            src.close()
            dst.close()
        return True, ""
    except Exception as e:
        return False, _text(e, 200)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def restore(zip_path, confirm=False, keep_current_secrets=True, names=None):
    inspected = _inspect_zip(zip_path)
    if not inspected.get("ok"):
        return inspected
    preview = _preview(inspected)
    selected = None
    if names is not None:
        requested = {_text(name, 200) for name in (names if isinstance(names, (list, tuple, set)) else [names])}
        available = {_text(row.get("name"), 200) for row in preview.get("files") or []}
        unknown = sorted(requested - available)
        if unknown:
            return {"ok": False, "msg": "备份里没有这些文件：%s" % "、".join(unknown[:10]),
                    "preview": preview}
        selected = requested
        if not selected:
            return {"ok": False, "msg": "没有选择要恢复的文件", "preview": preview}
        preview = dict(preview)
        preview["files"] = [row for row in preview.get("files") or []
                            if _text(row.get("name"), 200) in selected]
    if not confirm:
        return {"ok": False, "need_confirm": True, "preview": preview}
    entries = inspected.get("entries") or {}
    manifest = inspected.get("manifest") or {}
    pre = _write_backup(
        os.path.join(app_dir(), "CFT-state-backup-" + time.strftime("%Y%m%d-%H%M%S") + ".zip"),
        allow_any_dir=True)
    if not pre.get("ok"):
        return {"ok": False, "msg": "恢复前备份失败，未修改任何状态：%s" % pre.get("msg", ""),
                "preview": preview}
    restored, warnings = [], []
    current_cfg, _err = _read_json(_state_path("user_config.json"))
    current_cfg = current_cfg if isinstance(current_cfg, dict) else {}
    redacted = set(manifest.get("redacted_keys") or [])
    try:
        for name, label, kind in STATE_FILES:
            if selected is not None and name not in selected:
                continue
            info = entries.get("data/" + name)
            if info is None:
                continue
            raw = inspected["zip"]
            with zipfile.ZipFile(raw, "r") as zf:
                value = json.loads(zf.read(info).decode("utf-8"))
            if not _type_ok(value, kind):
                raise ValueError("%s 类型不符合预期" % name)
            if name == "user_config.json":
                value = dict(value)
                for key in redacted:
                    value[key] = current_cfg.get(key, "") if keep_current_secrets else ""
            if not _write_json_state(name, value):
                raise OSError("写入 %s 失败" % name)
            restored.append(name)
        db_info = entries.get("data/media_library.db")
        if db_info is not None and (selected is None or "media_library.db" in selected):
            with zipfile.ZipFile(inspected["zip"], "r") as zf:
                ok, msg = _restore_sqlite(zf, db_info)
            if not ok:
                raise OSError(msg or "资源库恢复失败")
            restored.append("media_library.db")
        for opt, prefix in (("model_hash_index.json", "data/model_hash_index.json"),
                            ("media_posters", "data/media_posters/")):
            if selected is not None and opt not in selected:
                continue
            matches = [name for name in entries if name == prefix or name.startswith(prefix)]
            if not matches:
                continue
            if opt == "model_hash_index.json":
                with zipfile.ZipFile(inspected["zip"], "r") as zf:
                    data = zf.read(entries[prefix])
                config._save_json_atomic(_state_path(opt), json.loads(data.decode("utf-8")))
                restored.append(opt)
            else:
                root = _state_path("media_posters")
                if _is_reparse(root):
                    warnings.append("海报缓存目录是符号链接，已跳过")
                    matches = []
                if matches:
                    os.makedirs(root, exist_ok=True)
                with zipfile.ZipFile(inspected["zip"], "r") as zf:
                    for name in matches:
                        rel = name[len(prefix):]
                        if not rel or rel.startswith("../") or "/../" in ("/" + rel):
                            continue
                        target = os.path.join(root, *rel.split("/"))
                        if not _within(root, target):
                            continue
                        if _has_reparse_component(root, target):
                            warnings.append("海报缓存路径包含符号链接，已跳过：%s" % rel[:120])
                            continue
                        os.makedirs(os.path.dirname(target), exist_ok=True)
                        with open(target, "wb") as f:
                            f.write(zf.read(entries[name]))
                if matches:
                    restored.append("media_posters")
    except Exception as e:
        rollback = restore(pre.get("path", ""), confirm=True,
                           keep_current_secrets=True) if pre.get("path") else {}
        if rollback.get("ok"):
            warnings.append("恢复失败，已自动回退到恢复前快照")
        else:
            warnings.append("恢复失败，且自动回退未完成；请用恢复前快照手工恢复")
        return {"ok": False, "msg": "恢复失败：%s" % _text(e, 200),
                "pre_backup": pre.get("path", ""), "restored": restored,
                "rollback": {k: rollback.get(k) for k in ("ok", "msg", "restored")},
                "preview": preview, "warnings": warnings}
    if not keep_current_secrets:
        warnings.append("已按选择清空备份中的密钥字段")
    post = audit()
    summary = post.get("summary") or {}
    if int(summary.get("invalid") or 0) or int(summary.get("missing") or 0):
        warnings.append("恢复后自检发现 %s 个无效、%s 个缺失状态文件" % (
            int(summary.get("invalid") or 0), int(summary.get("missing") or 0)))
    return {"ok": True, "restored": restored, "pre_backup": pre.get("path", ""),
            "files": preview.get("files") or [], "warnings": warnings,
            "selected": sorted(selected) if selected is not None else "all",
            "post_check": {"summary": summary, "sqlite": post.get("sqlite") or {}}}
