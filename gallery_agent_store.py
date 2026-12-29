# -*- coding: utf-8 -*-
"""CFT 社区 Gallery 远端采集节点数据层（Python 3.10+，仅标准库）。

职责：SQLite 任务队列（租约/重试/幂等/取消）、产物 bundle.json 校验与构建、
跨模型去重索引读取、产物清单、磁盘水位与配置加载。不依赖桌面端与网络。
"""
import contextlib
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import tempfile
import threading
import time

import gallery_archive

VERSION = "0.2.0"
CONTRACT_VERSION = 1
SOURCE_NAME = "civitai-community-gallery"
STATES = ("pending", "running", "done", "failed", "cancelled")
BUNDLE_NAME = "bundle.json"
LANDED_STATUSES = ("downloaded", "downscaled", "exists", "duplicate")

DEFAULTS = {
    "server_id": "",
    "api_key": "",
    "site_domain": "civitai.red",
    "proxy_enabled": False,
    "proxy_address": "",
    "ssl_verify": True,
    "gallery_top_authors": 20,
    "gallery_per_author": 10,
    "gallery_include_videos": True,
    "gallery_nsfw_all": True,
    "gallery_download_workers": 24,
    "gallery_download_connections": 64,
    "gallery_meta_workers": 4,
    "image_max_mb": 20,
    "video_max_mb": 100,
    "gallery_display_width": 1440,
    "gallery_display_quality": 80,
    "data_dir": "/var/lib/cft-gallery",
    "min_free_gb": 200,
    "max_attempts": 3,
    "retry_backoff_seconds": 30,
    "lease_seconds": 180,
    "heartbeat_seconds": 30,
    "poll_interval_seconds": 2,
    "cancel_poll_seconds": 0.5,
}


class ConfigError(Exception):
    pass


class BundleError(Exception):
    pass


class TaskError(Exception):
    pass


# ---------------------------------------------------------------- 通用工具

def _now(now=None):
    return float(time.time() if now is None else now)


def _as_float(value, default, low=0.0, high=None):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        number = float(default)
    if number < low:
        number = low
    if high is not None and number > high:
        number = high
    return number


def _as_int(value, default, low=0, high=None):
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        number = int(default)
    if number < low:
        number = low
    if high is not None and number > high:
        number = high
    return number


def redact(text, cfg):
    value = str(text if text is not None else "")
    secret = str((cfg or {}).get("api_key") or "").strip()
    if secret and secret in value:
        value = value.replace(secret, "***")
    return value


def load_config(path):
    cfg = dict(DEFAULTS)
    if path:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except FileNotFoundError:
            raise ConfigError("配置文件不存在：%s" % path)
        except (OSError, ValueError) as exc:
            raise ConfigError("配置文件读取失败：%s" % type(exc).__name__)
        if not isinstance(raw, dict):
            raise ConfigError("配置文件必须是 JSON 对象")
        cfg.update(raw)
    cfg["api_key"] = str(cfg.get("api_key") or "").strip()
    cfg["data_dir"] = str(cfg.get("data_dir") or DEFAULTS["data_dir"]).strip()
    if not cfg["data_dir"]:
        raise ConfigError("data_dir 不能为空")
    if not cfg.get("server_id"):
        cfg["server_id"] = socket.gethostname() or "cft-gallery"
    return cfg


def read_json_file(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def atomic_write_json(path, value):
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".",
                               suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(value, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def normalize_id(value, label):
    if isinstance(value, bool) or value is None:
        raise ValueError("%s 必须是正整数" % label)
    text = str(value).strip()
    if not re.fullmatch(r"[0-9]{1,32}", text):
        raise ValueError("%s 必须是正整数" % label)
    number = int(text)
    if number <= 0:
        raise ValueError("%s 必须是正整数" % label)
    return str(number)


def normalize_task(raw):
    if not isinstance(raw, dict):
        raise ValueError("任务必须是 JSON 对象")
    model_id = normalize_id(raw.get("model_id"), "model_id")
    version_id = normalize_id(raw.get("version_id"), "version_id")
    return model_id, version_id


def artifact_names(model_id, version_id):
    key = "%s_%s" % (model_id, version_id)
    trunk = "m%s_v%s" % (model_id, version_id)
    return key, trunk, trunk + gallery_archive.MANIFEST_SUFFIX


def disk_free_bytes(path):
    try:
        return shutil.disk_usage(path).free
    except (OSError, ValueError):
        return 0


def disk_free_gb(path):
    return round(disk_free_bytes(path) / float(1024 ** 3), 2)


def _pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError, OverflowError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _clean_artifact_temps(artifact_dir):
    """删除产物目录里的临时残留（.tmp / .tmp.segN / .seg），不碰已完成媒体与 manifest。"""
    try:
        names = os.listdir(artifact_dir)
    except OSError:
        return
    for name in names:
        if not (".tmp" in name or name.endswith(".seg")):
            continue
        path = os.path.join(artifact_dir, name)
        try:
            if not os.path.isdir(path):
                os.unlink(path)
        except OSError:
            pass


def _remove_manifest_bundle(artifact_dir, trunk):
    for name in (trunk + gallery_archive.MANIFEST_SUFFIX, BUNDLE_NAME):
        path = os.path.join(artifact_dir, name)
        try:
            if os.path.lexists(path) and not os.path.isdir(path):
                os.unlink(path)
        except OSError:
            pass
    _clean_artifact_temps(artifact_dir)


# ---------------------------------------------------------------- 队列

class TaskQueue:
    """SQLite 任务队列：五态 + 租约 + 指数退避重试 + 幂等提交 + 取消标记。"""

    def __init__(self, db_path, max_attempts=3, retry_backoff_seconds=30.0,
                 lease_seconds=180.0):
        self.db_path = os.path.abspath(str(db_path))
        self.max_attempts = _as_int(max_attempts, 3, 1)
        self.retry_backoff_seconds = _as_float(retry_backoff_seconds, 30.0, 0.0)
        self.lease_seconds = _as_float(lease_seconds, 180.0, 0.1)
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        self._init_schema()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    def _init_schema(self):
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    model_id TEXT NOT NULL,
                    version_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    lease_until REAL NOT NULL DEFAULT 0,
                    not_before REAL NOT NULL DEFAULT 0,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    error TEXT NOT NULL DEFAULT '',
                    stats_json TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    started_at REAL NOT NULL DEFAULT 0,
                    finished_at REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (model_id, version_id)
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_claim "
                         "ON tasks(state, not_before, created_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_state ON tasks(state)")
        finally:
            conn.close()

    @contextlib.contextmanager
    def _tx(self):
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    @staticmethod
    def _row(row):
        if row is None:
            return None
        task = dict(row)
        task["cancel_requested"] = bool(task.get("cancel_requested"))
        try:
            task["stats"] = json.loads(task.get("stats_json") or "{}")
        except ValueError:
            task["stats"] = {}
        task.pop("stats_json", None)
        return task

    def submit(self, raw_tasks):
        if not isinstance(raw_tasks, list):
            raise ValueError("tasks 必须是数组")
        now = time.time()
        queued = skipped = 0
        invalid = []
        details = []
        with self._tx() as conn:
            for raw in raw_tasks:
                try:
                    model_id, version_id = normalize_task(raw)
                except ValueError as exc:
                    invalid.append({
                        "model_id": str(raw.get("model_id"))[:40] if isinstance(raw, dict) else "",
                        "version_id": str(raw.get("version_id"))[:40] if isinstance(raw, dict) else "",
                        "error": str(exc),
                    })
                    continue
                row = conn.execute(
                    "SELECT state FROM tasks WHERE model_id=? AND version_id=?",
                    (model_id, version_id)).fetchone()
                if row is None:
                    conn.execute(
                        "INSERT INTO tasks (model_id, version_id, state, attempts, max_attempts, "
                        "lease_until, not_before, cancel_requested, error, stats_json, "
                        "created_at, updated_at, started_at, finished_at) "
                        "VALUES (?, ?, 'pending', 0, ?, 0, 0, 0, '', '', ?, ?, 0, 0)",
                        (model_id, version_id, self.max_attempts, now, now))
                    queued += 1
                    details.append({"model_id": model_id, "version_id": version_id,
                                    "result": "queued", "state": "pending"})
                    continue
                state = str(row["state"] or "")
                if state in ("pending", "running"):
                    skipped += 1
                    details.append({"model_id": model_id, "version_id": version_id,
                                    "result": "already_" + state, "state": state})
                elif state == "done":
                    skipped += 1
                    details.append({"model_id": model_id, "version_id": version_id,
                                    "result": "already_done", "state": "done"})
                else:
                    conn.execute(
                        "UPDATE tasks SET state='pending', attempts=0, lease_until=0, "
                        "not_before=0, cancel_requested=0, error='', stats_json='', "
                        "started_at=0, finished_at=0, updated_at=? "
                        "WHERE model_id=? AND version_id=? AND state IN ('failed','cancelled')",
                        (now, model_id, version_id))
                    queued += 1
                    details.append({"model_id": model_id, "version_id": version_id,
                                    "result": "requeued", "state": "pending"})
        return {"ok": True, "queued": queued, "skipped": skipped,
                "invalid": invalid, "details": details}

    def recover_expired(self, now=None):
        now = _now(now)
        requeued = failed = cancelled = 0
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE state='running' AND lease_until <= ?",
                (now,)).fetchall()
            for row in rows:
                model_id, version_id = row["model_id"], row["version_id"]
                if row["cancel_requested"]:
                    conn.execute(
                        "UPDATE tasks SET state='cancelled', cancel_requested=0, "
                        "lease_until=0, error='已取消', finished_at=?, updated_at=? "
                        "WHERE model_id=? AND version_id=? AND state='running'",
                        (now, now, model_id, version_id))
                    cancelled += 1
                elif int(row["attempts"] or 0) >= int(row["max_attempts"] or 1):
                    conn.execute(
                        "UPDATE tasks SET state='failed', lease_until=0, "
                        "error='租约过期且重试次数耗尽', finished_at=?, updated_at=? "
                        "WHERE model_id=? AND version_id=? AND state='running'",
                        (now, now, model_id, version_id))
                    failed += 1
                else:
                    conn.execute(
                        "UPDATE tasks SET state='pending', lease_until=0, not_before=?, "
                        "error='租约过期，重新排队', updated_at=? "
                        "WHERE model_id=? AND version_id=? AND state='running'",
                        (now, now, model_id, version_id))
                    requeued += 1
        return {"requeued": requeued, "failed": failed, "cancelled": cancelled}

    def claim_next(self, now=None, lease_seconds=None):
        now = _now(now)
        self.recover_expired(now)
        lease = _as_float(lease_seconds, self.lease_seconds, 0.1)
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE state='pending' AND not_before <= ? "
                "AND attempts < max_attempts "
                "ORDER BY created_at ASC, rowid ASC LIMIT 1", (now,)).fetchone()
            if row is None:
                return None
            model_id, version_id = row["model_id"], row["version_id"]
            attempts = int(row["attempts"] or 0) + 1
            conn.execute(
                "UPDATE tasks SET state='running', attempts=?, lease_until=?, "
                "cancel_requested=0, error='', updated_at=?, started_at=?, finished_at=0 "
                "WHERE model_id=? AND version_id=? AND state='pending'",
                (attempts, now + lease, now, now, model_id, version_id))
            updated = conn.execute(
                "SELECT * FROM tasks WHERE model_id=? AND version_id=?",
                (model_id, version_id)).fetchone()
            return self._row(updated)

    def renew_lease(self, model_id, version_id, lease_seconds=None, now=None):
        now = _now(now)
        lease = _as_float(lease_seconds, self.lease_seconds, 0.1)
        with self._tx() as conn:
            cur = conn.execute(
                "UPDATE tasks SET lease_until=?, updated_at=? "
                "WHERE model_id=? AND version_id=? AND state='running'",
                (now + lease, now, str(model_id), str(version_id)))
            return cur.rowcount > 0

    def is_cancel_requested(self, model_id, version_id):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT state, cancel_requested FROM tasks WHERE model_id=? AND version_id=?",
                (str(model_id), str(version_id))).fetchone()
        finally:
            conn.close()
        if row is None:
            return True
        return bool(row["cancel_requested"]) or str(row["state"]) == "cancelled"

    def mark_done(self, model_id, version_id, stats=None, now=None):
        now = _now(now)
        stats_json = json.dumps(stats or {}, ensure_ascii=False)
        with self._tx() as conn:
            row = conn.execute(
                "SELECT state, cancel_requested FROM tasks WHERE model_id=? AND version_id=?",
                (str(model_id), str(version_id))).fetchone()
            if row is None:
                return "missing"
            if str(row["state"]) != "running":
                return str(row["state"])
            if row["cancel_requested"]:
                conn.execute(
                    "UPDATE tasks SET state='cancelled', cancel_requested=0, lease_until=0, "
                    "error='已取消', stats_json=?, finished_at=?, updated_at=? "
                    "WHERE model_id=? AND version_id=? AND state='running'",
                    (stats_json, now, now, str(model_id), str(version_id)))
                return "cancelled"
            conn.execute(
                "UPDATE tasks SET state='done', cancel_requested=0, lease_until=0, error='', "
                "stats_json=?, finished_at=?, updated_at=? "
                "WHERE model_id=? AND version_id=? AND state='running'",
                (stats_json, now, now, str(model_id), str(version_id)))
            return "done"

    def mark_failure(self, model_id, version_id, error, now=None):
        now = _now(now)
        error = str(error or "未知错误")[:500]
        with self._tx() as conn:
            row = conn.execute(
                "SELECT state, attempts, max_attempts, cancel_requested FROM tasks "
                "WHERE model_id=? AND version_id=?",
                (str(model_id), str(version_id))).fetchone()
            if row is None:
                return "missing"
            if str(row["state"]) != "running":
                return str(row["state"])
            if row["cancel_requested"]:
                conn.execute(
                    "UPDATE tasks SET state='cancelled', cancel_requested=0, lease_until=0, "
                    "error='已取消', finished_at=?, updated_at=? "
                    "WHERE model_id=? AND version_id=? AND state='running'",
                    (now, now, str(model_id), str(version_id)))
                return "cancelled"
            attempts = int(row["attempts"] or 0)
            max_attempts = int(row["max_attempts"] or 1)
            if attempts >= max_attempts:
                conn.execute(
                    "UPDATE tasks SET state='failed', lease_until=0, error=?, "
                    "finished_at=?, updated_at=? "
                    "WHERE model_id=? AND version_id=? AND state='running'",
                    (error, now, now, str(model_id), str(version_id)))
                return "failed"
            backoff = min(3600.0, self.retry_backoff_seconds * (2 ** max(0, attempts - 1)))
            conn.execute(
                "UPDATE tasks SET state='pending', lease_until=0, not_before=?, error=?, "
                "updated_at=? WHERE model_id=? AND version_id=? AND state='running'",
                (now + backoff, error, now, str(model_id), str(version_id)))
            return "pending"

    def mark_cancelled(self, model_id, version_id, now=None):
        now = _now(now)
        with self._tx() as conn:
            conn.execute(
                "UPDATE tasks SET state='cancelled', cancel_requested=0, lease_until=0, "
                "error='已取消', finished_at=?, updated_at=? "
                "WHERE model_id=? AND version_id=? AND state='running'",
                (now, now, str(model_id), str(version_id)))
            row = conn.execute(
                "SELECT state FROM tasks WHERE model_id=? AND version_id=?",
                (str(model_id), str(version_id))).fetchone()
            return str(row["state"]) if row else "missing"

    def cancel_all(self, now=None):
        now = _now(now)
        with self._tx() as conn:
            pending = conn.execute(
                "UPDATE tasks SET state='cancelled', cancel_requested=0, lease_until=0, "
                "error='已取消', finished_at=?, updated_at=? WHERE state='pending'",
                (now, now)).rowcount
            running = conn.execute(
                "UPDATE tasks SET cancel_requested=1, updated_at=? WHERE state='running'",
                (now,)).rowcount
        return {"ok": True, "cancelled_pending": pending, "running_flagged": running}

    def counts(self):
        result = {state: 0 for state in STATES}
        conn = self._connect()
        try:
            for row in conn.execute("SELECT state, COUNT(*) AS n FROM tasks GROUP BY state"):
                state = str(row["state"])
                if state in result:
                    result[state] = int(row["n"])
        finally:
            conn.close()
        return result

    def current_running(self):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM tasks WHERE state='running' "
                "ORDER BY started_at ASC, rowid ASC LIMIT 1").fetchone()
        finally:
            conn.close()
        return self._row(row)

    def get_task(self, model_id, version_id):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM tasks WHERE model_id=? AND version_id=?",
                (str(model_id), str(version_id))).fetchone()
        finally:
            conn.close()
        return self._row(row)


# ---------------------------------------------------------------- bundle 校验

def verify_bundle(artifact_dir):
    """校验 bundle.json 中每个文件的大小与 sha256；返回 (ok, errors)。"""
    artifact_dir = os.path.abspath(str(artifact_dir or ""))
    errors = []
    bundle_path = os.path.join(artifact_dir, BUNDLE_NAME)
    try:
        with open(bundle_path, "r", encoding="utf-8") as fh:
            bundle = json.load(fh)
    except (OSError, ValueError):
        return False, ["bundle.json 无法读取或不是合法 JSON"]
    if not isinstance(bundle, dict):
        return False, ["bundle.json 顶层必须是对象"]
    try:
        model_id = normalize_id(bundle.get("model_id"), "model_id")
        version_id = normalize_id(bundle.get("version_id"), "version_id")
    except ValueError as exc:
        errors.append(str(exc))
        model_id = version_id = ""
    files = bundle.get("files")
    if not isinstance(files, list) or not files:
        errors.append("bundle.files 必须是非空数组")
        files = []
    names = set()
    for item in files:
        if not isinstance(item, dict):
            errors.append("bundle.files 条目必须是对象")
            continue
        name = str(item.get("name") or "")
        if (not name or os.path.basename(name) != name or "/" in name or "\\" in name
                or name in (".", "..") or "\x00" in name):
            errors.append("非法文件名：%r" % name[:80])
            continue
        if name in names:
            errors.append("重复文件名：%s" % name)
            continue
        names.add(name)
        path = os.path.join(artifact_dir, name)
        if not os.path.isfile(path):
            errors.append("文件缺失：%s" % name)
            continue
        try:
            size = int(item.get("size"))
        except (TypeError, ValueError, OverflowError):
            errors.append("文件大小字段非法：%s" % name)
            continue
        if size != os.path.getsize(path):
            errors.append("文件大小不一致：%s" % name)
            continue
        expected = str(item.get("sha256") or "").lower()
        if not re.fullmatch(r"[0-9a-f]{64}", expected):
            errors.append("sha256 字段非法：%s" % name)
            continue
        if sha256_file(path).lower() != expected:
            errors.append("sha256 不一致：%s" % name)
    if model_id and version_id:
        manifest_name = "m%s_v%s%s" % (model_id, version_id, gallery_archive.MANIFEST_SUFFIX)
        if manifest_name not in names:
            errors.append("bundle 未包含 manifest：%s" % manifest_name)
        manifest_field = bundle.get("manifest")
        if manifest_field is not None and str(manifest_field) != manifest_name:
            errors.append("bundle.manifest 与 model_id/version_id 不一致")
    contract_version = bundle.get("contract_version")
    if contract_version is not None:
        if (isinstance(contract_version, bool) or not isinstance(contract_version, int)
                or contract_version < 1 or contract_version > CONTRACT_VERSION):
            errors.append("不支持的 contract_version：%r" % (contract_version,))
    source = bundle.get("source")
    if source is not None and str(source) != SOURCE_NAME:
        errors.append("bundle.source 不是 %s" % SOURCE_NAME)
    return (not errors), errors


def build_bundle(artifact_dir, server_id, model_id, version_id, now=None):
    """按 manifest 实际落盘文件生成 bundle.json（manifest 排第一，其余按名称排序）。"""
    artifact_dir = os.path.abspath(str(artifact_dir or ""))
    model_id, version_id = normalize_id(model_id, "model_id"), normalize_id(version_id, "version_id")
    key, trunk, manifest_name = artifact_names(model_id, version_id)
    manifest_path = os.path.join(artifact_dir, manifest_name)
    try:
        with open(manifest_path, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
    except (OSError, ValueError):
        raise BundleError("manifest 缺失或无法读取：%s" % manifest_name)
    if not isinstance(manifest, dict):
        raise BundleError("manifest 顶层不是对象")
    if str(manifest.get("model_id")) != model_id or str(manifest.get("version_id")) != version_id:
        raise BundleError("manifest 的 model_id/version_id 与任务不一致")

    names = [manifest_name]
    seen = {manifest_name}
    media_prefix = trunk + gallery_archive.FILE_TAG
    for item in manifest.get("items") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("file") or "")
        if item.get("status") in LANDED_STATUSES:
            if (not name or os.path.basename(name) != name or not name.startswith(media_prefix)
                    or not gallery_archive.is_gallery_suffix(name[len(trunk):])
                    or not os.path.isfile(os.path.join(artifact_dir, name))):
                raise BundleError("manifest 已落盘条目文件缺失或文件名非法：%s" % (name or "<empty>"))
        if (name and name not in seen and name.startswith(media_prefix)
                and gallery_archive.is_gallery_suffix(name[len(trunk):])
                and os.path.isfile(os.path.join(artifact_dir, name))):
            names.append(name)
            seen.add(name)
    try:
        actual = sorted(os.listdir(artifact_dir))
    except OSError:
        actual = []
    for name in actual:
        if (name not in seen and name.startswith(media_prefix)
                and gallery_archive.is_gallery_suffix(name[len(trunk):])
                and os.path.isfile(os.path.join(artifact_dir, name))):
            names.append(name)
            seen.add(name)

    ordered = [manifest_name] + sorted(n for n in names if n != manifest_name)
    files = []
    for name in ordered:
        path = os.path.join(artifact_dir, name)
        if not os.path.isfile(path):
            raise BundleError("产物文件缺失：%s" % name)
        files.append({"name": name, "size": os.path.getsize(path), "sha256": sha256_file(path)})
    bundle = {
        "contract_version": CONTRACT_VERSION,
        "source": SOURCE_NAME,
        "server_id": str(server_id or ""),
        "model_id": model_id,
        "version_id": version_id,
        "manifest": manifest_name,
        "site_base": str(manifest.get("site_base") or ""),
        "created_at": _now(now),
        "files": files,
    }
    atomic_write_json(os.path.join(artifact_dir, BUNDLE_NAME), bundle)
    return bundle


def list_artifacts(data_dir, verify=False):
    artifacts_dir = os.path.join(os.path.abspath(str(data_dir)), "artifacts")
    out = []
    try:
        names = sorted(os.listdir(artifacts_dir))
    except OSError:
        return out
    for dname in names:
        adir = os.path.join(artifacts_dir, dname)
        if os.path.islink(adir) or not os.path.isdir(adir):
            continue
        bundle_path = os.path.join(adir, BUNDLE_NAME)
        bundle = read_json_file(bundle_path)
        if not isinstance(bundle, dict):
            continue
        try:
            mid = normalize_id(bundle.get("model_id"), "model_id")
            vid = normalize_id(bundle.get("version_id"), "version_id")
        except ValueError:
            continue
        key, trunk, manifest_name = artifact_names(mid, vid)
        files = bundle.get("files") if isinstance(bundle.get("files"), list) else []
        manifest_path = os.path.join(adir, manifest_name)
        manifest = read_json_file(manifest_path)
        entry = {
            "model_id": mid,
            "version_id": vid,
            "artifact_dir": "artifacts/%s" % dname,
            "trunk": trunk,
            "manifest": manifest_name,
            "contract_version": bundle.get("contract_version"),
            "source": bundle.get("source") or "",
            "site_base": bundle.get("site_base") or "",
            "created_at": bundle.get("created_at"),
            "files": files,
            "file_count": len(files),
            "total_size": sum(int(f.get("size") or 0) for f in files if isinstance(f, dict)),
            "item_count": len(manifest.get("items") or []) if isinstance(manifest, dict) else 0,
            "bundle_sha256": sha256_file(bundle_path) if os.path.isfile(bundle_path) else "",
            "manifest_sha256": sha256_file(manifest_path) if os.path.isfile(manifest_path) else "",
        }
        if verify:
            ok, errors = verify_bundle(adir)
            entry["verified"] = ok
            entry["errors"] = errors
        out.append(entry)
    return out


