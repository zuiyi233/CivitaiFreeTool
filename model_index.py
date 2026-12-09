# -*- coding: utf-8 -*-
"""模型库 SQLite 索引：大库检索与增量同步。

FTS5 可用时用 trigram（支持中文子串），否则退回 LIKE；两套路径返回结构一致。
索引只存展示/筛选字段，不存文件内容，不含密钥；数据库放应用数据目录。
"""
import os
import re
import sqlite3
import time

SCHEMA_VERSION = 1
DB_NAME = "model_index.sqlite3"
MAX_LIMIT = 200
MAX_QUERY = 120
MAX_TOKENS = 8

_SCHEMA = """
CREATE TABLE IF NOT EXISTS models(
  path TEXT PRIMARY KEY,
  name TEXT, civitai_name TEXT, base TEXT, type TEXT, author TEXT,
  folder TEXT, tags TEXT, model_id TEXT, version_id TEXT,
  size INTEGER, mtime INTEGER, risk TEXT
);
CREATE INDEX IF NOT EXISTS idx_models_type ON models(type);
CREATE INDEX IF NOT EXISTS idx_models_base ON models(base);
CREATE INDEX IF NOT EXISTS idx_models_author ON models(author);
CREATE INDEX IF NOT EXISTS idx_models_mtime ON models(mtime);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""


def db_path(app_dir):
    return os.path.join(str(app_dir or ""), DB_NAME)


def _connect(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    # 索引是派生数据：WAL + NORMAL 让批量重建少等 fsync；损坏时可直接重建。
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
    except sqlite3.Error:
        pass
    return conn


def _fts_tokenizer(conn):
    """trigram 优先（中文子串）；不可用时返回空串表示走 LIKE。"""
    for tokenizer in ("trigram", "unicode61"):
        try:
            conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS _fts_probe USING fts5(x, tokenize='%s')"
                         % tokenizer)
            conn.execute("DROP TABLE _fts_probe")
            return tokenizer
        except sqlite3.Error:
            continue
    return ""


def _ensure(conn):
    conn.executescript(_SCHEMA)
    tokenizer = _fts_tokenizer(conn)
    if tokenizer:
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS model_fts USING fts5("
                     "path UNINDEXED, text, tokenize='%s')" % tokenizer)
    row = conn.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
    if row is None:
        conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('schema',?)",
                     (str(SCHEMA_VERSION),))
    return tokenizer


def _tags(row):
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    out = []
    for source in (info.get("tags"), row.get("tags"), row.get("trainedWords"),
                   info.get("trainedWords")):
        for item in source if isinstance(source, (list, tuple)) else []:
            text = item.get("name") if isinstance(item, dict) else item
            text = str(text or "").strip()
            if text and text not in out:
                out.append(text[:120])
    return " ".join(out[:80])


def _folder(row):
    rel = str(row.get("_folder_rel") or "").replace("\\", "/")
    if rel:
        return rel.rsplit("/", 1)[0] if "/" in rel else ""
    path = str(row.get("path") or "").replace("\\", "/")
    return path.rsplit("/", 1)[0] if "/" in path else ""


def _record(row):
    path = str(row.get("path") or "")
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    try:
        size = max(0, int(row.get("size") or 0))
    except (TypeError, ValueError, OverflowError):
        size = 0
    try:
        mtime = int(row.get("mtime") or 0)
    except (TypeError, ValueError, OverflowError):
        mtime = 0
    return {
        "path": path,
        "name": str(row.get("name") or os.path.basename(path))[:500],
        "civitai_name": str(row.get("civitai_name") or info.get("name") or "")[:500],
        "base": str(row.get("base") or info.get("baseModel") or "")[:200],
        "type": str(row.get("type_filter") or row.get("type") or info.get("type") or "")[:120],
        "author": str(row.get("author") or "")[:200],
        "folder": _folder(row)[:800],
        "tags": _tags(row),
        "model_id": str(row.get("modelId") or "")[:40],
        "version_id": str(row.get("verId") or "")[:40],
        "size": size,
        "mtime": mtime,
        "risk": str(row.get("risk") or "")[:16],
    }


def _text_of(record):
    return " ".join((record["path"], record["name"], record["civitai_name"],
                     record["base"], record["type"], record["author"],
                     record["folder"], record["tags"]))


def _upsert(conn, record, has_fts, replace=False):
    conn.execute(
        "INSERT OR REPLACE INTO models(path,name,civitai_name,base,type,author,folder,"
        "tags,model_id,version_id,size,mtime,risk) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (record["path"], record["name"], record["civitai_name"], record["base"],
         record["type"], record["author"], record["folder"], record["tags"],
         record["model_id"], record["version_id"], record["size"], record["mtime"],
         record["risk"]))
    if has_fts:
        if replace:
            conn.execute("DELETE FROM model_fts WHERE path=?", (record["path"],))
        conn.execute("INSERT INTO model_fts(path,text) VALUES(?,?)",
                     (record["path"], _text_of(record)))


def rebuild(path, rows):
    """全量重建；rows 与扫描结果同源，不读文件。"""
    records = [_record(row) for row in (rows or [])
               if isinstance(row, dict) and str(row.get("path") or "").strip()]
    conn = _connect(path)
    try:
        tokenizer = _ensure(conn)
        has_fts = bool(tokenizer)
        with conn:
            conn.execute("DELETE FROM models")
            if has_fts:
                conn.execute("DELETE FROM model_fts")
            for record in records:
                _upsert(conn, record, has_fts, replace=False)
            conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('built_at',?)",
                         (str(int(time.time())),))
            conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('tokenizer',?)",
                         (tokenizer,))
        return {"ok": True, "count": len(records), "fts": has_fts,
                "tokenizer": tokenizer}
    finally:
        conn.close()


def sync(path, rows):
    """增量同步：mtime/size/name/risk 未变则跳过；返回新增/更新/删除计数。"""
    records = [_record(row) for row in (rows or [])
               if isinstance(row, dict) and str(row.get("path") or "").strip()]
    conn = _connect(path)
    try:
        tokenizer = _ensure(conn)
        has_fts = bool(tokenizer)
        existing = {row["path"]: row for row in conn.execute("SELECT * FROM models")}
        added = updated = removed = 0
        with conn:
            wanted = set()
            for record in records:
                wanted.add(record["path"])
                old = existing.get(record["path"])
                if (old is not None and old["mtime"] == record["mtime"]
                        and old["size"] == record["size"]
                        and old["name"] == record["name"]
                        and (old["risk"] or "") == record["risk"]):
                    continue
                _upsert(conn, record, has_fts, replace=old is not None)
                if old is None:
                    added += 1
                else:
                    updated += 1
            for stale in set(existing) - wanted:
                conn.execute("DELETE FROM models WHERE path=?", (stale,))
                if has_fts:
                    conn.execute("DELETE FROM model_fts WHERE path=?", (stale,))
                removed += 1
            conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('built_at',?)",
                         (str(int(time.time())),))
        return {"ok": True, "added": added, "updated": updated, "removed": removed,
                "count": len(wanted), "fts": has_fts}
    finally:
        conn.close()


def _fts_query(text, tokenizer=""):
    tokens = re.findall(r"[^\s\"'()*:]+", str(text or ""))[:MAX_TOKENS]
    if tokenizer == "trigram":
        return " AND ".join('"%s"' % token.replace('"', '""') for token in tokens)
    return " AND ".join('"%s"*' % token.replace('"', '""') for token in tokens)


def search(path, query="", filters=None, limit=50, offset=0):
    """关键词 + 类型/底模/作者/文件夹过滤；返回 rows/total/engine。"""
    text = str(query or "").replace("\x00", " ").strip()[:MAX_QUERY]
    filters = filters if isinstance(filters, dict) else {}
    try:
        limit = max(1, min(MAX_LIMIT, int(limit or 50)))
    except (TypeError, ValueError):
        limit = 50
    try:
        offset = max(0, int(offset or 0))
    except (TypeError, ValueError):
        offset = 0
    if not os.path.isfile(path):
        return {"ok": False, "msg": "索引尚未建立", "rows": [], "total": 0}
    conn = _connect(path)
    try:
        tokenizer = _ensure(conn)
        where, args = [], []
        for key in ("type", "base", "author", "folder"):
            value = str(filters.get(key) or "").strip()
            if value:
                where.append("%s = ?" % key)
                args.append(value)
        use_fts = bool(text) and len(text) >= 3 and bool(tokenizer)
        if use_fts:
            base_sql = ("SELECT m.* FROM model_fts f JOIN models m ON m.path=f.path "
                        "WHERE model_fts MATCH ?")
            fargs = [_fts_query(text, tokenizer)]
            engine = "fts"
        else:
            base_sql = "SELECT m.* FROM models m WHERE 1=1"
            fargs = []
            engine = "like"
            if text:
                base_sql += " AND (m.name LIKE ? OR m.civitai_name LIKE ? OR m.base LIKE ?" \
                            " OR m.tags LIKE ? OR m.author LIKE ? OR m.folder LIKE ?)"
                pattern = "%" + text.replace("%", "\\%").replace("_", "\\_") + "%"
                fargs.extend([pattern] * 6)
        clause = (" AND " + " AND ".join(where)) if where else ""
        try:
            total = len(list(conn.execute(base_sql + clause, fargs + args)))
        except sqlite3.Error:
            base_sql = "SELECT m.* FROM models m WHERE 1=1"
            fargs = []
            engine = "like"
            if text:
                pattern = "%" + text + "%"
                base_sql += (" AND (m.path LIKE ? OR m.name LIKE ? OR m.civitai_name LIKE ?"
                             " OR m.base LIKE ? OR m.tags LIKE ? OR m.author LIKE ?"
                             " OR m.folder LIKE ?)")
                fargs.extend([pattern] * 7)
            total = len(list(conn.execute(base_sql + clause, fargs + args)))
        order = " ORDER BY m.mtime DESC, m.path" if engine == "like" else ""
        if engine == "fts":
            order = " ORDER BY rank, m.mtime DESC"
        rows = [dict(row) for row in conn.execute(
            base_sql + clause + order + " LIMIT ? OFFSET ?", fargs + args + [limit, offset])]
        return {"ok": True, "rows": rows, "total": total, "engine": engine,
                "limit": limit, "offset": offset}
    except sqlite3.Error as exc:
        return {"ok": False, "msg": "索引查询失败：%s" % str(exc)[:120],
                "rows": [], "total": 0}
    finally:
        conn.close()


def documents(path, limit=200000):
    """只读导出索引内的模型展示字段，供统一检索在未扫描时复用。"""
    if not os.path.isfile(path):
        return []
    try:
        conn = _connect(path)
        try:
            _ensure(conn)
            rows = conn.execute(
                "SELECT path,name,civitai_name,base,type,author,folder,tags,model_id,"
                "version_id,size,mtime FROM models ORDER BY mtime DESC LIMIT ?",
                [max(1, min(200000, int(limit or 200000)))]).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()
    except (sqlite3.Error, OSError):
        return []


def stats(path):
    if not os.path.isfile(path):
        return {"ok": True, "exists": False, "count": 0, "bytes": 0}
    conn = _connect(path)
    try:
        _ensure(conn)
        count = conn.execute("SELECT COUNT(*) AS n FROM models").fetchone()["n"]
        built = conn.execute("SELECT value FROM meta WHERE key='built_at'").fetchone()
        tokenizer = conn.execute("SELECT value FROM meta WHERE key='tokenizer'").fetchone()
        return {"ok": True, "exists": True, "count": int(count),
                "bytes": os.path.getsize(path),
                "built_at": int((built["value"] if built else 0) or 0),
                "tokenizer": (tokenizer["value"] if tokenizer else "")}
    except sqlite3.Error as exc:
        return {"ok": False, "exists": True, "msg": str(exc)[:120]}
    finally:
        conn.close()
