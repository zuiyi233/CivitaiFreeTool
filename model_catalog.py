# -*- coding: utf-8 -*-
"""本地模型目录：记录发现过的模型/版本/来源/决策，支持稍后找回与重新评估。

只存元数据（模型 JSON 的紧凑子集）与来源/决策，不存模型字节。
"""
import json
import os
import sqlite3
import threading
import time
from contextlib import closing

import related_models

SCHEMA_VERSION = 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS models (
  model_id TEXT PRIMARY KEY,
  name TEXT NOT NULL DEFAULT '',
  type TEXT NOT NULL DEFAULT '',
  creator TEXT NOT NULL DEFAULT '',
  tags_json TEXT NOT NULL DEFAULT '[]',
  stats_json TEXT NOT NULL DEFAULT '{}',
  nsfw INTEGER NOT NULL DEFAULT 0,
  url TEXT NOT NULL DEFAULT '',
  cover_url TEXT NOT NULL DEFAULT '',
  recommended_json TEXT NOT NULL DEFAULT '[]',
  raw_json TEXT NOT NULL DEFAULT '{}',
  first_seen REAL NOT NULL DEFAULT 0,
  last_seen REAL NOT NULL DEFAULT 0,
  is_new INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS versions (
  version_id TEXT PRIMARY KEY,
  model_id TEXT NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  base_model TEXT NOT NULL DEFAULT '',
  published_at TEXT NOT NULL DEFAULT '',
  size_kb REAL NOT NULL DEFAULT 0,
  file_id TEXT NOT NULL DEFAULT '',
  file_name TEXT NOT NULL DEFAULT '',
  sha256 TEXT NOT NULL DEFAULT '',
  format TEXT NOT NULL DEFAULT '',
  fp TEXT NOT NULL DEFAULT '',
  availability TEXT NOT NULL DEFAULT '',
  updated_at REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS discoveries (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  model_id TEXT NOT NULL,
  version_id TEXT NOT NULL DEFAULT '',
  source_kind TEXT NOT NULL DEFAULT '',
  source_ref TEXT NOT NULL DEFAULT '',
  source_name TEXT NOT NULL DEFAULT '',
  reason TEXT NOT NULL DEFAULT '',
  confidence TEXT NOT NULL DEFAULT 'exact',
  discovered_at REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS decisions (
  model_id TEXT NOT NULL,
  version_id TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT '',
  reason TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  decided_at REAL NOT NULL DEFAULT 0,
  local_path TEXT NOT NULL DEFAULT '',
  task_id TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (model_id, version_id)
);
CREATE TABLE IF NOT EXISTS follows (
  kind TEXT NOT NULL,
  ref_id TEXT NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  meta_json TEXT NOT NULL DEFAULT '{}',
  last_synced_at REAL NOT NULL DEFAULT 0,
  last_seen_item_id TEXT NOT NULL DEFAULT '',
  last_error TEXT NOT NULL DEFAULT '',
  last_error_at REAL NOT NULL DEFAULT 0,
  last_new_count INTEGER NOT NULL DEFAULT 0,
  last_checked_at REAL NOT NULL DEFAULT 0,
  PRIMARY KEY (kind, ref_id)
);
CREATE TABLE IF NOT EXISTS author_cache (
  username TEXT PRIMARY KEY,
  models_json TEXT NOT NULL DEFAULT '[]',
  fetched_at REAL NOT NULL DEFAULT 0,
  complete INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_versions_model ON versions(model_id);
CREATE INDEX IF NOT EXISTS idx_discoveries_model ON discoveries(model_id);
CREATE INDEX IF NOT EXISTS idx_discoveries_source ON discoveries(source_kind, source_ref);
CREATE INDEX IF NOT EXISTS idx_decisions_status ON decisions(status);
"""

_MIGRATIONS = (
    ("models", "is_new", "INTEGER NOT NULL DEFAULT 0"),
    ("decisions", "task_id", "TEXT NOT NULL DEFAULT ''"),
    ("follows", "last_error", "TEXT NOT NULL DEFAULT ''"),
    ("follows", "last_error_at", "REAL NOT NULL DEFAULT 0"),
    ("follows", "last_new_count", "INTEGER NOT NULL DEFAULT 0"),
    ("follows", "last_checked_at", "REAL NOT NULL DEFAULT 0"),
)

USER_STATUSES = ("wanted_later", "ignored", "queued", "downloaded", "skipped_user")
POLICY_STATUSES = ("new", "eligible", "skipped_policy", "local", "update_available")


def _compact_model(model):
    """只保留评估/重下需要的字段，去掉图片、简介等大块内容。"""
    normalized = related_models.normalize_model(model)
    if not normalized:
        return None
    versions = []
    for version in normalized.get("modelVersions") or []:
        files = []
        for file in version.get("files") or []:
            files.append({
                "id": file.get("id"), "name": file.get("name") or "",
                "type": file.get("type") or "", "sizeKB": file.get("sizeKB") or 0,
                "primary": bool(file.get("primary")),
                "metadata": file.get("metadata") if isinstance(file.get("metadata"), dict) else {},
                "hashes": file.get("hashes") if isinstance(file.get("hashes"), dict) else {},
                "downloadUrl": file.get("downloadUrl") or "",
            })
        versions.append({
            "id": version.get("id"), "name": version.get("name") or "",
            "baseModel": version.get("baseModel") or "",
            "publishedAt": version.get("publishedAt") or "",
            "createdAt": version.get("createdAt") or "",
            "availability": version.get("availability") or "",
            "paidAccess": version.get("paidAccess") or None,
            "earlyAccessDeadline": version.get("earlyAccessDeadline") or "",
            "stats": version.get("stats") or {},
            "files": files,
        })
    return {
        "id": normalized["id"], "name": normalized["name"], "type": normalized["type"],
        "creator": normalized["creator"], "tags": normalized["tags"],
        "stats": normalized["stats"], "nsfw": normalized["nsfw"],
        "hasActivePaidAccess": normalized["hasActivePaidAccess"],
        "modelVersions": versions,
    }


def _version_row(version, model_type):
    file = related_models.primary_file(version, model_type)
    metadata = (file or {}).get("metadata") if isinstance((file or {}).get("metadata"), dict) else {}
    hashes = (file or {}).get("hashes") if isinstance((file or {}).get("hashes"), dict) else {}
    return {
        "version_id": str(version.get("id") or ""),
        "name": str(version.get("name") or ""),
        "base_model": str(version.get("baseModel") or ""),
        "published_at": str(version.get("publishedAt") or version.get("createdAt") or ""),
        "size_kb": float((file or {}).get("sizeKB") or 0),
        "file_id": str(file.get("id")) if file and file.get("id") is not None else "",
        "file_name": str((file or {}).get("name") or ""),
        "sha256": str(hashes.get("SHA256") or ""),
        "format": str(metadata.get("format") or ""),
        "fp": str(metadata.get("fp") or ""),
        "availability": str(version.get("availability") or ""),
    }


def _pick_effective(decisions, latest_version_id):
    """统一决策口径：用户决策优先（最新版 → 模型级 '' → 最近一条），其次策略评估（最新版 → ''）。"""
    if not decisions:
        return None
    latest_version_id = str(latest_version_id or "")
    user_rows = [row for row in decisions if row.get("status") in USER_STATUSES]
    if user_rows:
        if latest_version_id:
            for row in user_rows:
                if str(row.get("version_id") or "") == latest_version_id:
                    return row
        for row in user_rows:
            if str(row.get("version_id") or "") == "":
                return row
        return user_rows[0]
    if latest_version_id:
        for row in decisions:
            if str(row.get("version_id") or "") == latest_version_id:
                return row
    for row in decisions:
        if str(row.get("version_id") or "") == "":
            return row
    return decisions[0]


class Catalog:
    def __init__(self, path):
        self.path = path
        self._lock = threading.RLock()
        directory = os.path.dirname(os.path.abspath(path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._ensure()

    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure(self):
        with self._lock, closing(self._connect()) as conn, conn:
            conn.executescript(_SCHEMA)
            for table, column, ddl in _MIGRATIONS:
                columns = {row["name"] for row in conn.execute("PRAGMA table_info(%s)" % table)}
                if column not in columns:
                    conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, column, ddl))
            if conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                conn.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)

    # ---------------- 写入 ----------------

    def _upsert(self, conn, model, source, recommended, site_base, now, mark_new=False):
        compact = _compact_model(model)
        if not compact:
            return None
        model_id = str(compact["id"])
        base = site_base or related_models.DEFAULT_SITE_BASE
        url = related_models.model_url(model_id, base)
        existing = conn.execute(
            "SELECT first_seen, recommended_json, is_new FROM models WHERE model_id=?",
            (model_id,)).fetchone()
        recommended_json = json.dumps(recommended, ensure_ascii=False) \
            if recommended is not None else (existing["recommended_json"] if existing else "[]")
        is_new = int(existing["is_new"]) if existing else (1 if mark_new else 0)
        conn.execute(
            """INSERT INTO models (model_id, name, type, creator, tags_json, stats_json,
                   nsfw, url, cover_url, recommended_json, raw_json, first_seen, last_seen, is_new)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(model_id) DO UPDATE SET
                   name=excluded.name, type=excluded.type, creator=excluded.creator,
                   tags_json=excluded.tags_json, stats_json=excluded.stats_json,
                   nsfw=excluded.nsfw, url=excluded.url, recommended_json=excluded.recommended_json,
                   raw_json=excluded.raw_json, last_seen=excluded.last_seen, is_new=excluded.is_new""",
            (model_id, compact["name"], compact["type"],
             compact["creator"].get("username", ""),
             json.dumps(compact["tags"], ensure_ascii=False),
             json.dumps(compact["stats"], ensure_ascii=False),
             1 if compact["nsfw"] else 0, url, "",
             recommended_json, json.dumps(compact, ensure_ascii=False),
             existing["first_seen"] if existing else now, now, is_new))
        for version in compact["modelVersions"][:50]:
            row = _version_row(version, compact["type"])
            if not row["version_id"]:
                continue
            conn.execute(
                """INSERT INTO versions (version_id, model_id, name, base_model, published_at,
                       size_kb, file_id, file_name, sha256, format, fp, availability, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(version_id) DO UPDATE SET
                       model_id=excluded.model_id, name=excluded.name,
                       base_model=excluded.base_model, published_at=excluded.published_at,
                       size_kb=excluded.size_kb, file_id=excluded.file_id,
                       file_name=excluded.file_name, sha256=excluded.sha256,
                       format=excluded.format, fp=excluded.fp,
                       availability=excluded.availability, updated_at=excluded.updated_at""",
                (row["version_id"], model_id, row["name"], row["base_model"],
                 row["published_at"], row["size_kb"], row["file_id"], row["file_name"],
                 row["sha256"], row["format"], row["fp"], row["availability"], now))
        if isinstance(source, dict):
            self._record_discovery(conn, model_id, source.get("version_id", ""),
                                   source.get("kind", ""), source.get("ref", ""),
                                   source.get("name", ""), source.get("reason", ""),
                                   source.get("confidence", "exact"), now)
        return model_id

    def upsert_model(self, model, source=None, recommended=None, site_base=None, mark_new=False):
        now = time.time()
        with self._lock, closing(self._connect()) as conn, conn:
            return self._upsert(conn, model, source, recommended, site_base, now, mark_new)

    def upsert_models(self, models, source=None, site_base=None, mark_new=False):
        """批量入库（一次连接/事务）；返回写入的 model_id 列表。"""
        now = time.time()
        written = []
        with self._lock, closing(self._connect()) as conn, conn:
            for model in models or []:
                model_id = self._upsert(conn, model, source, None, site_base, now, mark_new)
                if model_id:
                    written.append(model_id)
        return written

    def known_model_ids(self):
        with closing(self._connect()) as conn:
            return {row["model_id"] for row in conn.execute("SELECT model_id FROM models")}

    def get_model(self, model_id):
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT raw_json FROM models WHERE model_id=?",
                               (str(model_id),)).fetchone()
        if not row:
            return None
        try:
            model = json.loads(row["raw_json"] or "{}")
        except ValueError:
            return None
        return model if isinstance(model, dict) and model.get("id") is not None else None

    def _record_discovery(self, conn, model_id, version_id, kind, ref, name, reason,
                          confidence, now):
        exists = conn.execute(
            """SELECT 1 FROM discoveries WHERE model_id=? AND version_id=? AND
                   source_kind=? AND source_ref=? LIMIT 1""",
            (str(model_id), str(version_id or ""), str(kind or ""), str(ref or ""))).fetchone()
        if exists:
            return
        conn.execute(
            """INSERT INTO discoveries (model_id, version_id, source_kind, source_ref,
                   source_name, reason, confidence, discovered_at) VALUES (?,?,?,?,?,?,?,?)""",
            (str(model_id), str(version_id or ""), str(kind or ""), str(ref or ""),
             str(name or ""), str(reason or ""), str(confidence or "exact"), now))

    def record_discovery(self, model_id, version_id="", kind="", ref="", name="",
                         reason="", confidence="exact"):
        with self._lock, closing(self._connect()) as conn, conn:
            self._record_discovery(conn, model_id, version_id, kind, ref, name, reason,
                                   confidence, time.time())

    def set_decision(self, model_id, version_id, status, reason="", note="", local_path="",
                     task_id=""):
        """写入用户决策；status='new' 表示撤销用户决策（回到策略评估结果）。"""
        model_id = str(model_id or "").strip()
        version_id = str(version_id or "").strip()
        status = str(status or "").strip()
        if not model_id:
            return False
        with self._lock, closing(self._connect()) as conn, conn:
            if status in ("new", ""):
                if version_id:
                    conn.execute(
                        "DELETE FROM decisions WHERE model_id=? AND version_id=? AND status IN (%s)"
                        % ",".join("?" * len(USER_STATUSES)),
                        (model_id, version_id) + USER_STATUSES)
                else:
                    conn.execute(
                        "DELETE FROM decisions WHERE model_id=? AND status IN (%s)"
                        % ",".join("?" * len(USER_STATUSES)),
                        (model_id,) + USER_STATUSES)
                return True
            conn.execute(
                """INSERT INTO decisions (model_id, version_id, status, reason, note,
                       decided_at, local_path, task_id) VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(model_id, version_id) DO UPDATE SET
                       status=excluded.status, reason=excluded.reason, note=excluded.note,
                       decided_at=excluded.decided_at, local_path=excluded.local_path,
                       task_id=excluded.task_id""",
                (model_id, version_id, status, str(reason or ""), str(note or ""),
                 time.time(), str(local_path or ""), str(task_id or "")))
        return True

    def record_evaluation(self, items):
        """把计划评估结果写进目录：跳过项记原因，可选项标 eligible（不覆盖用户决定）。"""
        now = time.time()
        changed = 0
        with self._lock, closing(self._connect()) as conn, conn:
            for item in items or []:
                if not isinstance(item, dict) or not item.get("model_id"):
                    continue
                model_id = str(item["model_id"])
                version_id = str(item.get("version_id") or "")
                rows = self._decisions_for(conn, model_id)
                latest = self._latest_version(conn, model_id)
                current = _pick_effective(rows, (latest or {}).get("version_id", ""))
                if current and current.get("status") in USER_STATUSES:
                    continue
                status = item.get("status") or ""
                if status == "eligible":
                    target, reason = "eligible", item.get("reason") or "ok"
                elif status == "local":
                    target, reason = "local", "local"
                elif status == "update_available":
                    target, reason = "update_available", "update"
                else:
                    target, reason = "skipped_policy", item.get("reason") or ""
                if current and current.get("status") == target and \
                        current.get("version_id") == version_id and \
                        (target != "skipped_policy" or current.get("reason") == reason):
                    continue
                conn.execute(
                    "DELETE FROM decisions WHERE model_id=? AND status IN (%s)"
                    % ",".join("?" * len(POLICY_STATUSES)),
                    (model_id,) + POLICY_STATUSES)
                conn.execute(
                    """INSERT INTO decisions (model_id, version_id, status, reason, note,
                           decided_at, local_path, task_id) VALUES (?,?,?,?,?,?,?,?)
                       ON CONFLICT(model_id, version_id) DO UPDATE SET
                           status=excluded.status, reason=excluded.reason,
                           decided_at=excluded.decided_at, local_path=excluded.local_path""",
                    (model_id, version_id, target, reason, "", now,
                     str(item.get("local_path") or ""), ""))
                changed += 1
        return changed

    # ---------------- 读取 ----------------

    def _decisions_for(self, conn, model_id):
        rows = conn.execute(
            "SELECT * FROM decisions WHERE model_id=? ORDER BY decided_at DESC",
            (str(model_id),)).fetchall()
        return [dict(row) for row in rows]

    def _decision_for(self, conn, model_id, version_id):
        return _pick_effective(self._decisions_for(conn, model_id), version_id)

    def _sources_for(self, conn, model_id):
        rows = conn.execute(
            """SELECT source_kind, source_ref, source_name, reason, confidence, discovered_at
               FROM discoveries WHERE model_id=? ORDER BY discovered_at DESC LIMIT 20""",
            (model_id,)).fetchall()
        return [dict(row) for row in rows]

    def _latest_version(self, conn, model_id):
        row = conn.execute(
            """SELECT * FROM versions WHERE model_id=?
               ORDER BY published_at DESC, version_id DESC LIMIT 1""",
            (model_id,)).fetchone()
        return dict(row) if row else None

    def latest_version_id(self, model_id):
        with closing(self._connect()) as conn:
            version = self._latest_version(conn, str(model_id or ""))
        return str((version or {}).get("version_id") or "")

    def _all_rows(self, conn):
        """一次性读出模型/版本/决策/来源，避免逐模型 N+1 查询。"""
        models = [dict(row) for row in conn.execute("SELECT * FROM models ORDER BY last_seen DESC")]
        versions = {}
        for row in conn.execute("SELECT * FROM versions"):
            item = dict(row)
            versions.setdefault(item["model_id"], []).append(item)
        decisions = {}
        for row in conn.execute("SELECT * FROM decisions ORDER BY decided_at DESC"):
            item = dict(row)
            decisions.setdefault(item["model_id"], []).append(item)
        sources = {}
        for row in conn.execute(
                "SELECT * FROM discoveries ORDER BY discovered_at DESC"):
            item = dict(row)
            bucket = sources.setdefault(item["model_id"], [])
            if len(bucket) < 20:
                bucket.append(item)
        return models, versions, decisions, sources

    @staticmethod
    def _row_for(model, versions, decisions, sources):
        model_id = model["model_id"]
        model_versions = versions.get(model_id) or []
        latest = max(model_versions, key=lambda v: (str(v.get("published_at") or ""),
                                                    str(v.get("version_id") or "")),
                      default=None)
        decision = _pick_effective(decisions.get(model_id) or [],
                                   (latest or {}).get("version_id", ""))
        version = latest
        if decision and decision.get("version_id"):
            picked = next((v for v in model_versions
                           if str(v.get("version_id")) == str(decision["version_id"])), None)
            if picked:
                version = picked
        tags = json.loads(model["tags_json"] or "[]")
        return {
            "model_id": model_id, "name": model["name"], "type": model["type"],
            "creator": model["creator"], "tags": tags,
            "stats": json.loads(model["stats_json"] or "{}"),
            "url": model["url"], "nsfw": bool(model["nsfw"]),
            "version": version or {}, "decision": decision or {},
            "status": (decision or {}).get("status") or "new",
            "task_id": (decision or {}).get("task_id") or "",
            "sources": sources.get(model_id) or [],
            "recommended": json.loads(model["recommended_json"] or "[]"),
            "first_seen": model["first_seen"], "last_seen": model["last_seen"],
            "is_new": bool(model.get("is_new")),
        }

    @staticmethod
    def _matches(row, query, status, base_model, model_type, source):
        if query:
            haystack = " ".join([row["name"], row["creator"], " ".join(row["tags"])]).casefold()
            if query not in haystack:
                return False
        if status and row["status"] != status:
            return False
        if base_model and str((row["version"] or {}).get("base_model") or "").casefold() != base_model:
            return False
        if model_type and str(row["type"] or "").casefold() != model_type:
            return False
        if source:
            names = " ".join([str(s.get("source_name") or "") + " " +
                              str(s.get("source_kind") or "") for s in row["sources"]]).casefold()
            if source not in names:
                return False
        return True

    def search_page(self, query="", status="", base_model="", model_type="", source="",
                    page=1, page_size=50):
        query = str(query or "").strip().casefold()
        status = str(status or "").strip()
        base_model = str(base_model or "").strip().casefold()
        model_type = str(model_type or "").strip().casefold()
        source = str(source or "").strip().casefold()
        page = max(1, int(page or 1))
        page_size = max(1, min(500, int(page_size or 50)))
        with closing(self._connect()) as conn:
            models, versions, decisions, sources = self._all_rows(conn)
        rows = []
        for model in models:
            row = self._row_for(model, versions, decisions, sources)
            if self._matches(row, query, status, base_model, model_type, source):
                rows.append(row)
        total = len(rows)
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        start = (page - 1) * page_size
        return {"items": rows[start:start + page_size], "total": total,
                "page": page, "page_size": page_size, "pages": pages}

    def search(self, query="", status="", base_model="", model_type="", source="", limit=200):
        query = str(query or "").strip().casefold()
        status = str(status or "").strip()
        base_model = str(base_model or "").strip().casefold()
        model_type = str(model_type or "").strip().casefold()
        source = str(source or "").strip().casefold()
        rows = []
        with closing(self._connect()) as conn:
            models, versions, decisions, sources = self._all_rows(conn)
        for model in models:
            row = self._row_for(model, versions, decisions, sources)
            if self._matches(row, query, status, base_model, model_type, source):
                rows.append(row)
                if len(rows) >= max(1, int(limit)):
                    break
        return rows

    def stats(self):
        with closing(self._connect()) as conn:
            models, versions, decisions, _sources = self._all_rows(conn)
            follows = conn.execute("SELECT COUNT(*) FROM follows").fetchone()[0]
            failed = conn.execute(
                "SELECT COUNT(*) FROM follows WHERE last_error != ''").fetchone()[0]
        counts = {}
        for model in models:
            model_versions = versions.get(model["model_id"]) or []
            latest = max(model_versions, key=lambda v: (str(v.get("published_at") or ""),
                                                        str(v.get("version_id") or "")),
                          default=None)
            decision = _pick_effective(decisions.get(model["model_id"]) or [],
                                       (latest or {}).get("version_id", ""))
            status = (decision or {}).get("status") or "new"
            counts[status] = counts.get(status, 0) + 1
        return {"total": len(models), "by_status": counts, "follows": follows,
                "follows_failed": failed,
                "new_count": sum(1 for m in models if m.get("is_new"))}

    def all_models(self):
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT raw_json FROM models").fetchall()
        out = []
        for row in rows:
            try:
                model = json.loads(row["raw_json"] or "{}")
            except ValueError:
                continue
            if isinstance(model, dict) and model.get("id") is not None:
                out.append(model)
        return out

    def reevaluate(self, policy, local_index=None, site_base=None, hash_index=None,
                   workflow_enabled=True):
        """按当前策略重跑目录里的模型（不联网），只改非用户决定的状态。"""
        models = self.all_models()
        items = [related_models.evaluate_model(
            model, policy, local_index, site_base=site_base or related_models.DEFAULT_SITE_BASE,
            hash_index=hash_index, workflow_enabled=workflow_enabled)
            for model in models]
        changed = self.record_evaluation(items)
        summary = {"total": len(items), "changed": changed,
                   "eligible": sum(1 for i in items if i["status"] == "eligible"),
                   "local": sum(1 for i in items if i["status"] == "local"),
                   "update": sum(1 for i in items if i["status"] == "update_available"),
                   "skipped": sum(1 for i in items if i["status"].startswith("skipped_"))}
        return summary

    # ---------------- 清理 / 同步 ----------------

    def cleanup_orphan_decisions(self):
        with self._lock, closing(self._connect()) as conn, conn:
            first = conn.execute(
                "DELETE FROM decisions WHERE model_id NOT IN (SELECT model_id FROM models)")
            second = conn.execute(
                """DELETE FROM decisions WHERE version_id != '' AND NOT EXISTS (
                       SELECT 1 FROM versions v WHERE v.version_id = decisions.version_id
                       AND v.model_id = decisions.model_id)""")
        return int(first.rowcount or 0) + int(second.rowcount or 0)

    def delete_models(self, model_ids):
        ids = [str(mid) for mid in model_ids or [] if str(mid or "").strip()]
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM decisions WHERE model_id IN (%s)" % marks, ids)
            conn.execute("DELETE FROM discoveries WHERE model_id IN (%s)" % marks, ids)
            conn.execute("DELETE FROM versions WHERE model_id IN (%s)" % marks, ids)
            cur = conn.execute("DELETE FROM models WHERE model_id IN (%s)" % marks, ids)
        return int(cur.rowcount or 0)

    def clear(self, keep_follows=True):
        with self._lock, closing(self._connect()) as conn, conn:
            counts = {}
            for table in ("decisions", "discoveries", "versions", "models"):
                counts[table] = int(conn.execute("DELETE FROM %s" % table).rowcount or 0)
            if not keep_follows:
                counts["follows"] = int(conn.execute("DELETE FROM follows").rowcount or 0)
                counts["author_cache"] = int(
                    conn.execute("DELETE FROM author_cache").rowcount or 0)
        return counts

    def prune(self, days=180, now=None):
        """清理 N 天未再出现、且没有用户决策的目录条目。"""
        days = max(1, int(days or 0))
        cutoff = (time.time() if now is None else now) - days * 86400
        with self._lock, closing(self._connect()) as conn, conn:
            models, versions, decisions, _sources = self._all_rows(conn)
            victims = []
            for model in models:
                if float(model.get("last_seen") or 0) >= cutoff:
                    continue
                model_versions = versions.get(model["model_id"]) or []
                latest = max(model_versions, key=lambda v: (str(v.get("published_at") or ""),
                                                            str(v.get("version_id") or "")),
                              default=None)
                decision = _pick_effective(decisions.get(model["model_id"]) or [],
                                           (latest or {}).get("version_id", ""))
                if decision and decision.get("status") in USER_STATUSES:
                    continue
                victims.append(model["model_id"])
            for model_id in victims:
                conn.execute("DELETE FROM decisions WHERE model_id=?", (model_id,))
                conn.execute("DELETE FROM discoveries WHERE model_id=?", (model_id,))
                conn.execute("DELETE FROM versions WHERE model_id=?", (model_id,))
                conn.execute("DELETE FROM models WHERE model_id=?", (model_id,))
        return len(victims)

    def mark_seen(self, model_ids=None):
        with self._lock, closing(self._connect()) as conn, conn:
            if model_ids is None:
                cur = conn.execute("UPDATE models SET is_new=0 WHERE is_new != 0")
            else:
                ids = [str(mid) for mid in model_ids or [] if str(mid or "").strip()]
                if not ids:
                    return 0
                marks = ",".join("?" * len(ids))
                cur = conn.execute(
                    "UPDATE models SET is_new=0 WHERE is_new != 0 AND model_id IN (%s)" % marks,
                    ids)
        return int(cur.rowcount or 0)

    def reconcile_tasks(self, tasks):
        """把队列里任务的最终状态回写到 queued 决策：完成→downloaded，取消/失败→eligible。"""
        statuses = {}
        for task in tasks or []:
            if isinstance(task, dict):
                tid = str(task.get("id") or task.get("task_id") or "")
                status = str(task.get("status") or "")
            else:
                tid = str(getattr(task, "id", "") or "")
                status = str(getattr(task, "status", "") or "")
            if tid:
                statuses[tid] = status
        if not statuses:
            return 0
        changed = 0
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                "SELECT model_id, version_id, task_id FROM decisions WHERE status='queued'"
            ).fetchall()
            for row in rows:
                task_id = str(row["task_id"] or "")
                if not task_id or task_id not in statuses:
                    continue
                status = statuses[task_id]
                if status == "done":
                    conn.execute(
                        """UPDATE decisions SET status='downloaded', reason='downloaded'
                           WHERE model_id=? AND version_id=?""",
                        (row["model_id"], row["version_id"]))
                    changed += 1
                elif status in ("canceled", "cancelled", "error", "failed"):
                    conn.execute(
                        """UPDATE decisions SET status='eligible', reason='ok', task_id=''
                           WHERE model_id=? AND version_id=?""",
                        (row["model_id"], row["version_id"]))
                    changed += 1
        return changed

    # ---------------- 关注系列 ----------------

    def follow(self, kind, ref_id, name="", meta=None):
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """INSERT INTO follows (kind, ref_id, name, meta_json, last_synced_at)
                   VALUES (?,?,?,?,0)
                   ON CONFLICT(kind, ref_id) DO UPDATE SET
                       name=excluded.name, meta_json=excluded.meta_json""",
                (str(kind), str(ref_id), str(name or ""),
                 json.dumps(meta or {}, ensure_ascii=False)))

    def unfollow(self, kind, ref_id):
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM follows WHERE kind=? AND ref_id=?",
                         (str(kind), str(ref_id)))

    def follows(self):
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """SELECT * FROM follows
                   ORDER BY (last_error != '') DESC, last_synced_at DESC""").fetchall()
        out = []
        for row in rows:
            item = dict(row)
            try:
                item["meta"] = json.loads(item.get("meta_json") or "{}")
            except ValueError:
                item["meta"] = {}
            out.append(item)
        return out

    def mark_synced(self, kind, ref_id, last_seen_item_id="", new_count=0):
        now = time.time()
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """UPDATE follows SET last_synced_at=?, last_seen_item_id=?,
                       last_new_count=?, last_error='', last_error_at=0, last_checked_at=?
                   WHERE kind=? AND ref_id=?""",
                (now, str(last_seen_item_id or ""), int(new_count or 0), now,
                 str(kind), str(ref_id)))

    def mark_sync_failed(self, kind, ref_id, error=""):
        now = time.time()
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """UPDATE follows SET last_error=?, last_error_at=?, last_checked_at=?
                   WHERE kind=? AND ref_id=?""",
                (str(error or "")[:300], now, now, str(kind), str(ref_id)))

    # ---------------- 作者缓存 ----------------

    def author_cache_get(self, username, max_age=86400):
        username = str(username or "").strip()
        if not username:
            return None
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT models_json, fetched_at, complete FROM author_cache WHERE username=?",
                (username,)).fetchone()
        if not row or not row["complete"]:
            return None
        if max_age and time.time() - float(row["fetched_at"] or 0) > max_age:
            return None
        try:
            models = json.loads(row["models_json"] or "[]")
        except ValueError:
            return None
        return models if isinstance(models, list) else None

    def author_cache_put(self, username, models, complete=True):
        username = str(username or "").strip()
        if not username:
            return False
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """INSERT INTO author_cache (username, models_json, fetched_at, complete)
                   VALUES (?,?,?,?)
                   ON CONFLICT(username) DO UPDATE SET
                       models_json=excluded.models_json, fetched_at=excluded.fetched_at,
                       complete=excluded.complete""",
                (username, json.dumps(models or [], ensure_ascii=False), time.time(),
                 1 if complete else 0))
        return True

    def author_cache_clear(self):
        with self._lock, closing(self._connect()) as conn, conn:
            return int(conn.execute("DELETE FROM author_cache").rowcount or 0)
