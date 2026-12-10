# -*- coding: utf-8 -*-
"""持久化作业账本：SQLite WAL + 状态迁移校验 + 追加事件。

下载器仍负责网络与文件 IO；本模块只做三件事：
1. 以作业 id 幂等地记录生命周期，进程重启后能从账本对账；
2. 每次状态变化追加一条事件，保留错误、结果和证据；
3. 用租约/心跳标记“谁正在运行”，启动时可识别失联作业。

它不替代 `job_store`（旧的长任务 JSON）；新接入的长任务按需使用。
"""
import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager

STATUSES = ("queued", "running", "waiting_retry", "paused",
            "done", "failed", "cancelled", "interrupted")
ACTIVE_STATUSES = ("queued", "running", "waiting_retry", "paused")
FINISHED = ("done", "failed", "cancelled", "interrupted")
TERMINAL = frozenset(FINISHED)

ALLOWED = {
    "queued": {"queued", "running", "waiting_retry", "paused", "done", "failed", "cancelled", "interrupted"},
    "running": {"queued", "running", "waiting_retry", "paused", "done", "failed", "cancelled", "interrupted"},
    "waiting_retry": {"queued", "waiting_retry", "running", "paused", "done", "failed", "cancelled", "interrupted"},
    "paused": {"paused", "queued", "running", "waiting_retry", "failed", "cancelled", "interrupted"},
    # 终态可以被用户显式重试/续传；账本保留原事件，不抹掉失败历史。
    "done": {"queued", "running", "waiting_retry", "paused"},
    "failed": {"queued", "running", "waiting_retry", "paused"},
    "cancelled": {"queued", "running", "waiting_retry", "paused"},
    "interrupted": {"queued", "running", "waiting_retry", "paused"},
}

SCHEMA_VERSION = 1


class JobConflict(RuntimeError):
    """调用方拿到的状态已经过期。"""


def _now():
    return time.time()


def _json(value, default):
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return json.dumps(default, ensure_ascii=False, sort_keys=True)


def _loads(value, default):
    try:
        data = json.loads(value)
        return data if isinstance(data, type(default)) else default
    except (TypeError, ValueError):
        return default


class JobEngine:
    def __init__(self, path, busy_timeout=30):
        self.path = str(path)
        self.busy_timeout = max(1, int(busy_timeout or 30))
        self._lock = threading.RLock()
        self._init()

    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=self.busy_timeout)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=%d" % (self.busy_timeout * 1000))
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def _connection(self):
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init(self):
        parent = os.path.dirname(os.path.abspath(self.path))
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        with self._lock, self._connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    label TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    priority INTEGER NOT NULL DEFAULT 0,
                    total INTEGER NOT NULL DEFAULT 0,
                    done INTEGER NOT NULL DEFAULT 0,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    payload TEXT NOT NULL DEFAULT '{}',
                    result TEXT NOT NULL DEFAULT '{}',
                    error TEXT NOT NULL DEFAULT '',
                    idempotency_key TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    started_at REAL NOT NULL DEFAULT 0,
                    finished_at REAL NOT NULL DEFAULT 0,
                    lease_owner TEXT NOT NULL DEFAULT '',
                    lease_until REAL NOT NULL DEFAULT 0,
                    heartbeat_at REAL NOT NULL DEFAULT 0,
                    revision INTEGER NOT NULL DEFAULT 0
                );
                CREATE UNIQUE INDEX IF NOT EXISTS jobs_idempotency
                    ON jobs(idempotency_key) WHERE idempotency_key <> '';
                CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, updated_at);
                CREATE INDEX IF NOT EXISTS jobs_kind ON jobs(kind, updated_at);
                CREATE TABLE IF NOT EXISTS job_events(
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    at REAL NOT NULL,
                    event TEXT NOT NULL,
                    from_status TEXT NOT NULL DEFAULT '',
                    to_status TEXT NOT NULL DEFAULT '',
                    data TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS job_events_job ON job_events(job_id, seq);
                PRAGMA user_version=1;
            """)
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if int(version or 0) > SCHEMA_VERSION:
                raise RuntimeError("作业账本版本过新：%s" % version)

    def _row(self, row):
        if row is None:
            return None
        data = dict(row)
        data["payload"] = _loads(data.get("payload"), {})
        data["result"] = _loads(data.get("result"), {})
        return data

    def _event(self, conn, job_id, event, from_status, to_status, data=None):
        conn.execute(
            "INSERT INTO job_events(job_id, at, event, from_status, to_status, data)"
            " VALUES(?,?,?,?,?,?)",
            (str(job_id), _now(), str(event or "update"), str(from_status or ""),
             str(to_status or ""), _json(data or {}, {})),
        )

    def create(self, kind, label="", total=0, payload=None, priority=0,
               idempotency_key="", status="queued", job_id="", done=0,
               error="", result=None):
        if status not in STATUSES:
            raise ValueError("未知作业状态：%s" % status)
        key = str(idempotency_key or "")
        job_id = str(job_id or "") or ("job-" + uuid.uuid4().hex)
        with self._lock, self._connection() as conn:
            if key:
                found = conn.execute(
                    "SELECT * FROM jobs WHERE idempotency_key=?", (key,)).fetchone()
                if found is not None:
                    return self._row(found)
            found = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if found is not None:
                return self._row(found)
            now = _now()
            finished = now if status in TERMINAL else 0
            started = now if status in ("running", "waiting_retry") else 0
            conn.execute(
                "INSERT INTO jobs(id, kind, label, status, priority, total, done, attempts,"
                " payload, result, error, idempotency_key, created_at, updated_at,"
                " started_at, finished_at, lease_owner, lease_until, heartbeat_at, revision)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (job_id, str(kind or "task"), str(label or ""), status,
                 int(priority or 0), max(0, int(total or 0)),
                 max(0, int(done or 0)), 0,
                 _json(payload or {}, {}), _json(result or {}, {}),
                 str(error or "")[:2000], key, now, now, started,
                 finished, "", 0, 0, 1),
            )
            self._event(conn, job_id, "created", "", status,
                        {"label": str(label or ""), "total": max(0, int(total or 0))})
            return self._row(conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())

    def get(self, job_id):
        with self._lock, self._connection() as conn:
            return self._row(conn.execute(
                "SELECT * FROM jobs WHERE id=?", (str(job_id or ""),)).fetchone())

    def import_snapshots(self, items):
        """把一批任务快照写进账本；启动恢复用，一个事务避免逐条 fsync。"""
        rows = [dict(item) for item in (items or [])
                if isinstance(item, dict) and item.get("id")]
        if not rows:
            return 0
        count = 0
        with self._lock, self._connection() as conn:
            for start in range(0, len(rows), 400):
                chunk = rows[start:start + 400]
                ids = [str(item["id"]) for item in chunk]
                marks = ",".join("?" * len(ids))
                existing = {str(row["id"]): row for row in conn.execute(
                    "SELECT * FROM jobs WHERE id IN (%s)" % marks, ids).fetchall()}
                now = _now()
                for item in chunk:
                    job_id = str(item["id"])
                    status = str(item.get("status") or "queued")
                    if status not in STATUSES:
                        continue
                    row = existing.get(job_id)
                    total = max(0, int(item.get("total") or 0))
                    done = max(0, int(item.get("done") or 0))
                    error = str(item.get("error") or "")[:2000]
                    result = item.get("result") if isinstance(item.get("result"), dict) else {}
                    payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
                    if row is None:
                        finished = now if status in TERMINAL else 0
                        started = now if status in ("running", "waiting_retry") else 0
                        conn.execute(
                            "INSERT INTO jobs(id, kind, label, status, priority, total, done,"
                            " attempts, payload, result, error, idempotency_key, created_at,"
                            " updated_at, started_at, finished_at, lease_owner, lease_until,"
                            " heartbeat_at, revision)"
                            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (job_id, str(item.get("kind") or "task"),
                             str(item.get("label") or ""), status, 0, total, done, 0,
                             _json(payload, {}), _json(result, {}), error,
                             str(item.get("idempotency_key") or ("download:" + job_id)),
                             now, now, started, finished, "", 0, 0, 1))
                        self._event(conn, job_id, "created", "", status,
                                    {"label": str(item.get("label") or ""), "total": total})
                    else:
                        current = str(row["status"])
                        if current != status:
                            if status not in ALLOWED.get(current, set()):
                                continue
                            fields = {
                                "status": status, "updated_at": now,
                                "total": total, "done": done,
                                "revision": int(row["revision"] or 0) + 1,
                            }
                            if error:
                                fields["error"] = error
                            if result:
                                fields["result"] = _json(result, {})
                            if status in TERMINAL:
                                fields["finished_at"] = now
                            elif current in TERMINAL:
                                fields["finished_at"] = 0
                            if status == "running" and not row["started_at"]:
                                fields["started_at"] = now
                            clause = ",".join("%s=?" % key for key in fields)
                            conn.execute("UPDATE jobs SET %s WHERE id=?" % clause,
                                         list(fields.values()) + [job_id])
                            self._event(conn, job_id, "import_" + status, current, status,
                                        {"total": total, "done": done})
                        else:
                            conn.execute(
                                "UPDATE jobs SET total=?, done=?, updated_at=?,"
                                " revision=revision+1 WHERE id=?",
                                (total, done, now, job_id))
                    count += 1
        return count

    def find(self, idempotency_key):
        key = str(idempotency_key or "")
        if not key:
            return None
        with self._lock, self._connection() as conn:
            return self._row(conn.execute(
                "SELECT * FROM jobs WHERE idempotency_key=?", (key,)).fetchone())

    def transition(self, job_id, status, event="update", error=None, result=None,
                   payload=None, total=None, attempts=None, expected_status=None,
                   lease_owner=None, lease_until=None, priority=None, done=None):
        if status not in STATUSES:
            raise ValueError("未知作业状态：%s" % status)
        job_id = str(job_id or "")
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError("作业不存在：%s" % job_id)
            current = str(row["status"])
            if expected_status is not None and current != str(expected_status):
                raise JobConflict("作业 %s 已是 %s，不是 %s" % (job_id, current, expected_status))
            if status not in ALLOWED.get(current, set()):
                raise ValueError("不允许的状态迁移：%s -> %s" % (current, status))
            now = _now()
            fields = {
                "status": status,
                "updated_at": now,
                "revision": int(row["revision"] or 0) + 1,
            }
            if error is not None:
                fields["error"] = str(error or "")[:2000]
            if result is not None:
                fields["result"] = _json(result or {}, {})
            if payload is not None:
                fields["payload"] = _json(payload or {}, {})
            if total is not None:
                fields["total"] = max(0, int(total or 0))
            if done is not None:
                fields["done"] = max(0, int(done or 0))
            if attempts is not None:
                fields["attempts"] = max(0, int(attempts or 0))
            if priority is not None:
                fields["priority"] = int(priority or 0)
            if status == "running" and not row["started_at"]:
                fields["started_at"] = now
            if status in TERMINAL:
                fields["finished_at"] = now
                fields["lease_owner"] = ""
                fields["lease_until"] = 0
            elif current in TERMINAL:
                fields["finished_at"] = 0
            if lease_owner is not None:
                fields["lease_owner"] = str(lease_owner or "")
            if lease_until is not None:
                fields["lease_until"] = float(lease_until or 0)
            clause = ",".join("%s=?" % key for key in fields)
            conn.execute("UPDATE jobs SET %s WHERE id=?" % clause,
                         list(fields.values()) + [job_id])
            if current != status:
                self._event(conn, job_id, event, current, status,
                            {"error": str(error or "")[:300],
                             "attempts": fields.get("attempts", row["attempts"]),
                             "total": fields.get("total", row["total"]),
                             "done": fields.get("done", row["done"])})
            else:
                self._event(conn, job_id, event, current, current,
                            {"error": str(error or "")[:300]})
            return self._row(conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())

    def note(self, job_id, event, data=None):
        """只追加一条证据事件，不改变作业状态。"""
        job_id = str(job_id or "")
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                return None
            self._event(conn, job_id, event, row["status"], row["status"], data or {})
            conn.execute("UPDATE jobs SET updated_at=?, revision=revision+1 WHERE id=?",
                         (_now(), job_id))
            return self._row(conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())

    def update_progress(self, job_id, done=0, total=None, message=None):
        job_id = str(job_id or "")
        with self._lock, self._connection() as conn:
            row = conn.execute(
                "SELECT status, total, done FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                return None
            now = _now()
            new_total = max(0, int(total if total is not None else row["total"] or 0))
            new_done = max(0, int(done or 0))
            conn.execute(
                "UPDATE jobs SET done=?, total=?, updated_at=?, revision=revision+1"
                " WHERE id=?", (new_done, new_total, now, job_id))
            if message:
                self._event(conn, job_id, "progress", row["status"], row["status"],
                            {"done": new_done, "total": new_total, "message": str(message)[:300]})
            return self._row(conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())

    def claim(self, job_id, owner, ttl=30):
        job_id, owner = str(job_id or ""), str(owner or "")
        until = _now() + max(1.0, float(ttl or 30))
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError("作业不存在：%s" % job_id)
            if row["status"] not in ("queued", "waiting_retry", "paused"):
                return self._row(row)
            now = _now()
            conn.execute(
                "UPDATE jobs SET status='running', lease_owner=?, lease_until=?,"
                " heartbeat_at=?, started_at=CASE WHEN started_at=0 THEN ? ELSE started_at END,"
                " updated_at=?, revision=revision+1 WHERE id=?",
                (owner, until, now, now, now, job_id))
            self._event(conn, job_id, "claimed", row["status"], "running",
                        {"owner": owner, "ttl": float(ttl or 30)})
            return self._row(conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())

    def heartbeat(self, job_id, owner, ttl=30):
        job_id, owner = str(job_id or ""), str(owner or "")
        until = _now() + max(1.0, float(ttl or 30))
        with self._lock, self._connection() as conn:
            row = conn.execute(
                "SELECT status, lease_owner FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None or row["status"] not in ("running", "waiting_retry"):
                return False
            if row["lease_owner"] and row["lease_owner"] != owner:
                return False
            conn.execute(
                "UPDATE jobs SET lease_owner=?, lease_until=?, heartbeat_at=?, updated_at=?"
                " WHERE id=?", (owner, until, _now(), _now(), job_id))
            return True

    def release(self, job_id, status="queued", event="released", error=None):
        job = self.get(job_id)
        if job is None:
            return None
        return self.transition(job_id, status, event=event, error=error,
                               expected_status=job.get("status"))

    def recover_expired(self, now=None):
        now = _now() if now is None else float(now)
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT id, status, lease_owner FROM jobs WHERE status IN ('running','waiting_retry')"
                " AND lease_until > 0 AND lease_until < ?", (now,)).fetchall()
        count = 0
        for row in rows:
            try:
                self.transition(row["id"], "interrupted", event="lease_expired",
                                error="运行进程失联，租约已过期")
                count += 1
            except (JobConflict, ValueError, KeyError):
                pass
        return count

    def mark_orphans(self, known_ids, kind="download", status="interrupted",
                     error="任务表中没有对应记录，已标记中断"):
        known = {str(item) for item in (known_ids or ())}
        rows = self.list(kind=kind, active_only=True, limit=100000)
        count = 0
        for row in rows:
            if str(row["id"]) in known:
                continue
            try:
                self.transition(row["id"], status, event="orphaned", error=error,
                                expected_status=row["status"])
                count += 1
            except (JobConflict, ValueError, KeyError):
                pass
        return count

    def list(self, limit=50, status="", kind="", active_only=False):
        clauses, params = [], []
        if status:
            clauses.append("status=?")
            params.append(str(status))
        if kind:
            clauses.append("kind=?")
            params.append(str(kind))
        if active_only:
            clauses.append("status IN (%s)" % ",".join("?" * len(ACTIVE_STATUSES)))
            params.extend(ACTIVE_STATUSES)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(max(1, int(limit or 50)))
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs%s ORDER BY updated_at DESC, rowid DESC LIMIT ?" % where,
                params).fetchall()
            return [self._row(row) for row in rows]

    def events(self, job_id, limit=100):
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT seq, job_id, at, event, from_status, to_status, data"
                " FROM job_events WHERE job_id=? ORDER BY seq ASC LIMIT ?",
                (str(job_id or ""), max(1, int(limit or 100)))).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["data"] = _loads(item.get("data"), {})
            out.append(item)
        return out

    def summary(self):
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status").fetchall()
        counts = {str(row["status"]): int(row["n"]) for row in rows}
        return {"total": sum(counts.values()), "counts": counts,
                "active": sum(counts.get(status, 0) for status in ACTIVE_STATUSES)}

    def close(self):
        pass
