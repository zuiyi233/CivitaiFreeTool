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

SCHEMA_VERSION = 1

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
  last_seen REAL NOT NULL DEFAULT 0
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
  PRIMARY KEY (model_id, version_id)
);
CREATE TABLE IF NOT EXISTS follows (
  kind TEXT NOT NULL,
  ref_id TEXT NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  meta_json TEXT NOT NULL DEFAULT '{}',
  last_synced_at REAL NOT NULL DEFAULT 0,
  last_seen_item_id TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (kind, ref_id)
);
CREATE INDEX IF NOT EXISTS idx_versions_model ON versions(model_id);
CREATE INDEX IF NOT EXISTS idx_discoveries_model ON discoveries(model_id);
CREATE INDEX IF NOT EXISTS idx_discoveries_source ON discoveries(source_kind, source_ref);
CREATE INDEX IF NOT EXISTS idx_decisions_status ON decisions(status);
"""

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
            if conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                conn.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)

    # ---------------- 写入 ----------------

    def _upsert(self, conn, model, source, recommended, site_base, now):
        compact = _compact_model(model)
        if not compact:
            return None
        model_id = str(compact["id"])
        base = site_base or related_models.DEFAULT_SITE_BASE
        url = related_models.model_url(model_id, base)
        existing = conn.execute(
            "SELECT first_seen, recommended_json FROM models WHERE model_id=?",
            (model_id,)).fetchone()
        recommended_json = json.dumps(recommended, ensure_ascii=False) \
            if recommended is not None else (existing["recommended_json"] if existing else "[]")
        conn.execute(
            """INSERT INTO models (model_id, name, type, creator, tags_json, stats_json,
                   nsfw, url, cover_url, recommended_json, raw_json, first_seen, last_seen)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(model_id) DO UPDATE SET
                   name=excluded.name, type=excluded.type, creator=excluded.creator,
                   tags_json=excluded.tags_json, stats_json=excluded.stats_json,
                   nsfw=excluded.nsfw, url=excluded.url, recommended_json=excluded.recommended_json,
                   raw_json=excluded.raw_json, last_seen=excluded.last_seen""",
            (model_id, compact["name"], compact["type"],
             compact["creator"].get("username", ""),
             json.dumps(compact["tags"], ensure_ascii=False),
             json.dumps(compact["stats"], ensure_ascii=False),
             1 if compact["nsfw"] else 0, url, "",
             recommended_json, json.dumps(compact, ensure_ascii=False),
             existing["first_seen"] if existing else now, now))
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

    def upsert_model(self, model, source=None, recommended=None, site_base=None):
        now = time.time()
        with self._lock, closing(self._connect()) as conn, conn:
            return self._upsert(conn, model, source, recommended, site_base, now)

    def upsert_models(self, models, source=None, site_base=None):
        """批量入库（一次连接/事务）；返回写入的 model_id 列表。"""
        now = time.time()
        written = []
        with self._lock, closing(self._connect()) as conn, conn:
            for model in models or []:
                model_id = self._upsert(conn, model, source, None, site_base, now)
                if model_id:
                    written.append(model_id)
        return written

    def known_model_ids(self):
        with closing(self._connect()) as conn:
            return {row["model_id"] for row in conn.execute("SELECT model_id FROM models")}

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

    def set_decision(self, model_id, version_id, status, reason="", note="", local_path=""):
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """INSERT INTO decisions (model_id, version_id, status, reason, note,
                       decided_at, local_path) VALUES (?,?,?,?,?,?,?)
                   ON CONFLICT(model_id, version_id) DO UPDATE SET
                       status=excluded.status, reason=excluded.reason, note=excluded.note,
                       decided_at=excluded.decided_at, local_path=excluded.local_path""",
                (str(model_id), str(version_id or ""), str(status or ""), str(reason or ""),
                 str(note or ""), time.time(), str(local_path or "")))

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
                current = conn.execute(
                    """SELECT status FROM decisions WHERE model_id=? AND version_id IN (?, '')
                       ORDER BY CASE WHEN version_id=? THEN 0 ELSE 1 END, decided_at DESC LIMIT 1""",
                    (model_id, version_id, version_id)).fetchone()
                if current and current["status"] in USER_STATUSES:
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
                if current and current["status"] == target and current["status"] == "skipped_policy":
                    continue
                conn.execute(
                    """INSERT INTO decisions (model_id, version_id, status, reason, note,
                           decided_at, local_path) VALUES (?,?,?,?,?,?,?)
                       ON CONFLICT(model_id, version_id) DO UPDATE SET
                           status=excluded.status, reason=excluded.reason,
                           decided_at=excluded.decided_at, local_path=excluded.local_path""",
                    (model_id, version_id, target, reason, "", now,
                     str(item.get("local_path") or "")))
                changed += 1
        return changed

    # ---------------- 读取 ----------------

    def _decision_for(self, conn, model_id, version_id):
        row = conn.execute(
            """SELECT * FROM decisions WHERE model_id=? AND version_id IN (?, '')
               ORDER BY CASE WHEN version_id=? THEN 0 ELSE 1 END, decided_at DESC LIMIT 1""",
            (model_id, version_id, version_id)).fetchone()
        return dict(row) if row else None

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

    def search(self, query="", status="", base_model="", model_type="", source="", limit=200):
        query = str(query or "").strip().casefold()
        status = str(status or "").strip()
        base_model = str(base_model or "").strip().casefold()
        model_type = str(model_type or "").strip().casefold()
        source = str(source or "").strip().casefold()
        rows = []
        with closing(self._connect()) as conn:
            models = conn.execute("SELECT * FROM models ORDER BY last_seen DESC").fetchall()
            for model in models:
                model_id = model["model_id"]
                version = self._latest_version(conn, model_id)
                decision = self._decision_for(conn, model_id, (version or {}).get("version_id", ""))
                sources = self._sources_for(conn, model_id)
                tags = json.loads(model["tags_json"] or "[]")
                current_status = (decision or {}).get("status") or "new"
                if query:
                    haystack = " ".join([model["name"], model["creator"], " ".join(tags)]).casefold()
                    if query not in haystack:
                        continue
                if status and current_status != status:
                    continue
                if base_model and str((version or {}).get("base_model") or "").casefold() != base_model:
                    continue
                if model_type and str(model["type"] or "").casefold() != model_type:
                    continue
                if source:
                    names = " ".join([str(s.get("source_name") or "") + " " +
                                      str(s.get("source_kind") or "") for s in sources]).casefold()
                    if source not in names:
                        continue
                rows.append({
                    "model_id": model_id, "name": model["name"], "type": model["type"],
                    "creator": model["creator"], "tags": tags,
                    "stats": json.loads(model["stats_json"] or "{}"),
                    "url": model["url"], "nsfw": bool(model["nsfw"]),
                    "version": version or {}, "decision": decision or {},
                    "status": current_status, "sources": sources,
                    "recommended": json.loads(model["recommended_json"] or "[]"),
                    "first_seen": model["first_seen"], "last_seen": model["last_seen"],
                })
                if len(rows) >= max(1, int(limit)):
                    break
        return rows

    def stats(self):
        with closing(self._connect()) as conn:
            total = conn.execute("SELECT COUNT(*) FROM models").fetchone()[0]
            counts = {row["status"]: row["n"] for row in conn.execute(
                "SELECT status, COUNT(*) AS n FROM decisions GROUP BY status").fetchall()}
            follows = conn.execute("SELECT COUNT(*) FROM follows").fetchone()[0]
        return {"total": total, "by_status": counts, "follows": follows}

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

    def reevaluate(self, policy, local_index=None, site_base=None):
        """按当前策略重跑目录里的模型（不联网），只改非用户决定的状态。"""
        models = self.all_models()
        items = [related_models.evaluate_model(model, policy, local_index,
                                               site_base=site_base or related_models.DEFAULT_SITE_BASE)
                 for model in models]
        changed = self.record_evaluation(items)
        summary = {"total": len(items), "changed": changed,
                   "eligible": sum(1 for i in items if i["status"] == "eligible"),
                   "local": sum(1 for i in items if i["status"] == "local"),
                   "update": sum(1 for i in items if i["status"] == "update_available"),
                   "skipped": sum(1 for i in items if i["status"].startswith("skipped_"))}
        return summary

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
            rows = conn.execute("SELECT * FROM follows ORDER BY last_synced_at DESC").fetchall()
        return [dict(row) for row in rows]

    def mark_synced(self, kind, ref_id, last_seen_item_id=""):
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """UPDATE follows SET last_synced_at=?, last_seen_item_id=?
                   WHERE kind=? AND ref_id=?""",
                (time.time(), str(last_seen_item_id or ""), str(kind), str(ref_id)))
