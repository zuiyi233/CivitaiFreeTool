# -*- coding: utf-8 -*-
"""脱敏支持包、慢操作归因与运行摘要；只读应用状态，不碰模型/媒体内容。"""
import json
import os
import platform
import re
import sqlite3
import sys
import time
import zipfile

import app_state
import config
import state_schema

FORMAT = "cft-support"
VERSION = 1
MAX_LOG_BYTES = 256 * 1024
MAX_ERRORS = 200
SLOW_MS = 500
SLOW_KEEP = 200

_SECRET_RE = re.compile(
    r"(api[_-]?key|token|secret|password|passwd|authorization|cookie|webhook|proxy|baidu_key)",
    re.IGNORECASE)


def redact(value, key=""):
    if _SECRET_RE.search(str(key or "")):
        return "***"
    if isinstance(value, dict):
        return {str(k): redact(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(item, key) for item in value]
    return value


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            value = json.load(fh)
        return value if isinstance(value, type(default)) else default
    except (OSError, ValueError, TypeError):
        return default


def _tail(path, limit=MAX_LOG_BYTES):
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            if size > limit:
                fh.seek(size - limit)
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


def _sqlite_health(path):
    if not os.path.isfile(path):
        return {"exists": False}
    try:
        conn = sqlite3.connect(path, timeout=5)
        try:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            tables = {}
            for name in ("items", "tags", "collections", "collection_items"):
                try:
                    tables[name] = conn.execute("SELECT COUNT(*) FROM %s" % name).fetchone()[0]
                except sqlite3.Error:
                    tables[name] = None
        finally:
            conn.close()
        return {"exists": True, "bytes": os.path.getsize(path),
                "integrity": str(integrity), "tables": tables}
    except Exception as exc:
        return {"exists": True, "bytes": os.path.getsize(path), "error": str(exc)[:200]}


def _extension_version():
    for base in (os.path.dirname(os.path.abspath(__file__)), config.APP_DIR):
        path = os.path.join(base, "chrome-extension", "manifest.json")
        data = _read_json(path, {})
        if data.get("version"):
            return {"version": str(data.get("version")), "manifest_version": data.get("manifest_version")}
    return {}


def _app_version():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "version_info.txt"), encoding="utf-8") as fh:
            match = re.search(r"FileVersion', u'([^']+)'", fh.read())
        if match:
            return match.group(1)
    except OSError:
        pass
    return "unknown"


def _ops_snapshot():
    try:
        import ops_log
        return {"summary": ops_log.summary(), "recent": ops_log.recent(80)}
    except Exception as exc:
        return {"ok": False, "msg": str(exc)[:120]}


def _config_digest(cfg=None):
    cfg = cfg if isinstance(cfg, dict) else (config.load() if hasattr(config, "load") else {})
    cfg = cfg if isinstance(cfg, dict) else {}
    keys = sorted(cfg.keys())
    return {"keys": len(keys), "values": redact({key: cfg[key] for key in keys})}


def _redact_log(text, cfg):
    for key, value in (cfg or {}).items():
        if _SECRET_RE.search(str(key)) and isinstance(value, str) and len(value) >= 3:
            text = text.replace(value, "***")
    return text


def build_support_package(dest_path=None):
    """生成支持包；返回路径、体积、包含项与脱敏结果。"""
    now = time.time()
    if not dest_path:
        dest_path = os.path.join(config.APP_DIR, "CFT-support-%s.zip" % time.strftime("%Y%m%d-%H%M%S"))
    dest_path = os.path.abspath(dest_path)
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    audit = app_state.audit()
    jobs_path = os.path.join(config.APP_DIR, "jobs.json")
    jobs = _read_json(jobs_path, {})
    journal = _read_json(os.path.join(config.APP_DIR, "operation_journal.json"), {})
    slow = _read_json(os.path.join(config.APP_DIR, "slow_operations.json"), {})
    cfg = config.load() if hasattr(config, "load") else {}
    cfg = cfg if isinstance(cfg, dict) else {}
    payload = {
        "format": FORMAT, "version": VERSION, "generated_at": int(now),
        "app": {"version": _app_version(),
                "python": sys.version.split()[0], "platform": platform.platform(),
                "frozen": bool(getattr(sys, "frozen", False))},
        "config": _config_digest(cfg),
        "state": {"summary": audit.get("summary"), "sqlite": audit.get("sqlite"),
                  "warnings": list(audit.get("warnings") or [])[:20],
                  "schema": state_schema.manifest(config.APP_DIR),
                  "schema_target": state_schema.CURRENT},
        "media": _sqlite_health(os.path.join(config.APP_DIR, "media_library.db")),
        "jobs": jobs if isinstance(jobs, dict) else {"raw": jobs},
        "operations": {"entries": list((journal or {}).get("entries") or [])[-50:]},
        "slow_operations": slow if isinstance(slow, dict) else {},
        "ops_log": _ops_snapshot(),
        "extension": _extension_version(),
        "errors": _redact_log(_tail(os.path.join(config.APP_DIR, "error.log"), MAX_LOG_BYTES), cfg),
        "logs": {"error_tail_bytes": os.path.getsize(os.path.join(config.APP_DIR, "error.log"))
                 if os.path.isfile(os.path.join(config.APP_DIR, "error.log")) else 0},
    }
    text = json.dumps(payload, ensure_ascii=False, indent=1)
    tmp = dest_path + ".tmp"
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("support.json", text)
            zf.writestr("README.txt",
                        "CFT 诊断支持包：应用状态、脱敏配置摘要、最近错误与作业摘要。\n"
                        "不含 API Key、Token、Cookie 与模型/媒体文件内容。\n")
        os.replace(tmp, dest_path)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return {"ok": True, "path": dest_path, "bytes": os.path.getsize(dest_path),
            "contains": ["support.json", "README.txt"], "slow_count": len(
                (slow or {}).get("items") or [])}


def support_files(limit=10):
    try:
        names = [name for name in os.listdir(config.APP_DIR)
                 if name.startswith("CFT-support-") and name.endswith(".zip")]
    except OSError:
        names = []
    rows = []
    for name in sorted(names, reverse=True)[:max(1, min(50, int(limit or 10)))]:
        path = os.path.join(config.APP_DIR, name)
        try:
            rows.append({"name": name, "path": path, "bytes": os.path.getsize(path),
                         "at": int(os.path.getmtime(path))})
        except OSError:
            continue
    return {"ok": True, "items": rows}


def record_slow(name, ms, threshold=SLOW_MS):
    """只聚合慢操作；不记录参数，避免把用户查询/路径写进诊断面。"""
    if float(ms) < float(threshold):
        return None
    path = os.path.join(config.APP_DIR, "slow_operations.json")
    data = _read_json(path, {"items": []})
    rows = list(data.get("items") or [])
    rows.append({"name": str(name)[:80], "ms": int(round(float(ms))), "at": int(time.time())})
    data["items"] = rows[-SLOW_KEEP:]
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except OSError:
        return None
    return data["items"][-1]


def slow_report():
    data = _read_json(os.path.join(config.APP_DIR, "slow_operations.json"), {"items": []})
    rows = list(data.get("items") or [])
    return {"ok": True, "threshold_ms": SLOW_MS,
            "items": rows[::-1][:50], "total": len(rows)}
