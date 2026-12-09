# -*- coding: utf-8 -*-
"""统一本地检索索引：模型、资源库、工作流与下载记录共用一份 FTS5 文档表。

索引只存展示文本与路径，不存文件内容/密钥；数据库是派生缓存，可随时重建。
FTS5 优先使用 trigram（中文子串），不可用时退回 LIKE；两种情况返回结构一致。
"""
import json
import os
import sqlite3
import time

import search_tools

DB_NAME = "local_search.sqlite3"
SCHEMA_VERSION = 1
MAX_DOCS = 200000
MAX_LIMIT = 100
MAX_QUERY = 120
MAX_TOKENS = 8

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents(
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,
  key TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  path TEXT NOT NULL DEFAULT '',
  type TEXT NOT NULL DEFAULT '',
  base TEXT NOT NULL DEFAULT '',
  author TEXT NOT NULL DEFAULT '',
  tags TEXT NOT NULL DEFAULT '',
  prompt TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',
  workflow TEXT NOT NULL DEFAULT '',
  error TEXT NOT NULL DEFAULT '',
  model_id TEXT NOT NULL DEFAULT '',
  version_id TEXT NOT NULL DEFAULT '',
  size INTEGER NOT NULL DEFAULT 0,
  mtime INTEGER NOT NULL DEFAULT 0,
  UNIQUE(kind, key)
);
CREATE INDEX IF NOT EXISTS ix_documents_kind ON documents(kind);
CREATE INDEX IF NOT EXISTS ix_documents_type ON documents(type);
CREATE INDEX IF NOT EXISTS ix_documents_base ON documents(base);
CREATE INDEX IF NOT EXISTS ix_documents_author ON documents(author);
CREATE INDEX IF NOT EXISTS ix_documents_mtime ON documents(mtime DESC);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""


def db_path(app_dir):
    return os.path.join(str(app_dir or ""), DB_NAME)


def _connect(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
    except sqlite3.Error:
        pass
    return conn


def _fts_tokenizer(conn):
    for tokenizer in ("trigram", "unicode61"):
        try:
            conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS _fts_probe USING fts5(x, tokenize='%s')"
                         % tokenizer)
            conn.execute("DROP TABLE _fts_probe")
            return tokenizer
        except sqlite3.Error:
            continue
    return ""


def _text(value, limit=20000):
    return str(value or "").replace("\x00", "")[:limit]


def normalize_doc(raw, kind="", key=""):
    raw = raw if isinstance(raw, dict) else {}
    return {
        "kind": _text(raw.get("kind") or kind, 40).lower(),
        "key": _text(raw.get("key") or raw.get("path") or key, 4096),
        "title": _text(raw.get("title") or raw.get("name"), 500),
        "path": _text(raw.get("path"), 4096),
        "type": _text(raw.get("type"), 120),
        "base": _text(raw.get("base"), 120),
        "author": _text(raw.get("author"), 200),
        "tags": _text(raw.get("tags"), 4000),
        "prompt": _text(raw.get("prompt"), 20000),
        "notes": _text(raw.get("notes"), 8000),
        "workflow": _text(raw.get("workflow"), 8000),
        "error": _text(raw.get("error"), 4000),
        "model_id": _text(raw.get("model_id") or raw.get("modelId"), 80),
        "version_id": _text(raw.get("version_id") or raw.get("versionId"), 80),
        "size": max(0, _int(raw.get("size"))),
        "mtime": max(0, _int(raw.get("mtime"))),
    }


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return 0


def rebuild(path, documents, signature="", now=None):
    """原子重建整份索引；documents 为 dict 列表，重复 (kind,key) 以后者为准。"""
    rows, seen = [], set()
    for raw in documents if isinstance(documents, (list, tuple)) else []:
        doc = normalize_doc(raw)
        if not doc["kind"] or not doc["key"] or not doc["title"] and not doc["path"]:
            continue
        token = (doc["kind"], doc["key"])
        if token in seen:
            continue
        seen.add(token)
        rows.append(doc)
        if len(rows) >= MAX_DOCS:
            break
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".building"
    for suffix in ("", "-wal", "-shm"):
        try:
            os.unlink(tmp + suffix)
        except OSError:
            pass
    conn = _connect(tmp)
    try:
        conn.executescript(_SCHEMA)
        tokenizer = _fts_tokenizer(conn)
        if tokenizer:
            conn.execute("CREATE VIRTUAL TABLE documents_fts USING fts5("
                         "title,tags,prompt,notes,workflow,error,path,"
                         "content='documents',content_rowid='id',tokenize='%s')" % tokenizer)
            conn.execute("CREATE TRIGGER documents_ai AFTER INSERT ON documents BEGIN "
                         "INSERT INTO documents_fts(rowid,title,tags,prompt,notes,workflow,error,path) "
                         "VALUES(new.id,new.title,new.tags,new.prompt,new.notes,new.workflow,new.error,new.path); END")
            conn.execute("CREATE TRIGGER documents_ad AFTER DELETE ON documents BEGIN "
                         "INSERT INTO documents_fts(documents_fts,rowid,title,tags,prompt,notes,workflow,error,path) "
                         "VALUES('delete',old.id,old.title,old.tags,old.prompt,old.notes,old.workflow,old.error,old.path); END")
            conn.execute("CREATE TRIGGER documents_au AFTER UPDATE ON documents BEGIN "
                         "INSERT INTO documents_fts(documents_fts,rowid,title,tags,prompt,notes,workflow,error,path) "
                         "VALUES('delete',old.id,old.title,old.tags,old.prompt,old.notes,old.workflow,old.error,old.path); "
                         "INSERT INTO documents_fts(rowid,title,tags,prompt,notes,workflow,error,path) "
                         "VALUES(new.id,new.title,new.tags,new.prompt,new.notes,new.workflow,new.error,new.path); END")
        columns = ("kind", "key", "title", "path", "type", "base", "author", "tags",
                   "prompt", "notes", "workflow", "error", "model_id", "version_id",
                   "size", "mtime")
        conn.executemany("INSERT OR REPLACE INTO documents(" + ",".join(columns) + ") VALUES("
                         + ",".join("?" for _ in columns) + ")",
                         [tuple(doc[column] for column in columns) for doc in rows])
        if tokenizer:
            conn.execute("INSERT INTO documents_fts(documents_fts) VALUES('rebuild')")
        conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('schema',?)",
                     (str(SCHEMA_VERSION),))
        conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('built_at',?)",
                     (str(int(now or time.time())),))
        conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('signature',?)",
                     (_text(signature, 1000),))
        conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('count',?)",
                     (str(len(rows)),))
        conn.commit()
    finally:
        conn.close()
    for suffix in ("-wal", "-shm"):
        try:
            os.unlink(path + suffix)
        except OSError:
            pass
    os.replace(tmp, path)
    return status(path, signature=signature)


def status(path, signature=None):
    if not os.path.isfile(path):
        return {"ok": True, "exists": False, "stale": True, "count": 0,
                "built_at": 0, "signature": "", "tokenizer": "", "msg": "本地检索索引尚未建立"}
    try:
        count = os.path.getsize(path)
        conn = _connect(path)
        try:
            meta = {row["key"]: row["value"] for row in conn.execute("SELECT key,value FROM meta")}
            total = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        finally:
            conn.close()
        saved = str(meta.get("signature") or "")
        stale = bool(signature is not None and saved != str(signature or ""))
        return {"ok": True, "exists": True, "stale": stale, "count": int(total),
                "built_at": _int(meta.get("built_at")), "signature": saved,
                "schema": _int(meta.get("schema")), "bytes": count,
                "msg": "索引已过期，请重建" if stale else ""}
    except (sqlite3.Error, OSError) as exc:
        return {"ok": False, "exists": True, "stale": True, "count": 0,
                "built_at": 0, "signature": "", "msg": "索引读取失败：%s" % str(exc)[:160]}


def _fts_query(text):
    tokens = [token for token in str(text or "").casefold().split() if token][:MAX_TOKENS]
    return " ".join('"%s"' % token.replace('"', '""') for token in tokens)


def _like_clause(text):
    tokens = [token for token in str(text or "").casefold().split() if token][:MAX_TOKENS]
    return tokens


def _row_dict(conn, row, tokens):
    fields = {
        "title": row["title"], "path": row["path"], "tags": row["tags"],
        "prompt": row["prompt"], "notes": row["notes"],
        "workflow": row["workflow"], "error": row["error"],
    }
    matched, snippets = [], []
    for name, value in fields.items():
        low = str(value or "").casefold()
        if not low:
            continue
        hits = [token for token in tokens if token.casefold() in low]
        if not hits:
            continue
        matched.append(name)
        start = max(0, low.find(hits[0]) - 50)
        snippets.append("%s：%s" % (name, str(value or "")[start:start + 140].replace("\n", " ")))
    if not matched:
        matched.append("fts")
    tags = row["tags"]
    return {
        "kind": row["kind"], "key": row["key"], "title": row["title"],
        "path": row["path"], "type": row["type"], "base": row["base"],
        "author": row["author"], "tags": [part for part in str(tags or "").split("\x1f") if part],
        "prompt": row["prompt"][:500], "notes": row["notes"][:500],
        "workflow": row["workflow"][:500], "error": row["error"][:500],
        "model_id": row["model_id"], "version_id": row["version_id"],
        "size": int(row["size"] or 0), "mtime": int(row["mtime"] or 0),
        "matched_fields": matched,
        "snippet": " ｜ ".join(snippets[:3]),
    }


_COLUMNS = ("kind,key,title,path,type,base,author,tags,prompt,notes,workflow,error,"
            "model_id,version_id,size,mtime")


def search(path, query="", kinds=None, limit=20, offset=0, signature=None):
    """查询统一索引；返回 groups 风格的扁平 results 与 stale 标记。"""
    if not os.path.isfile(path):
        return {"ok": True, "exists": False, "stale": True, "results": [],
                "total": 0, "warnings": ["本地检索索引尚未建立"]}
    parsed = search_tools.parse(str(query or "")[:MAX_QUERY])
    text = parsed.get("text") or ""
    filters = parsed.get("filters") or {}
    tokens = [token for token in text.casefold().split() if token]
    where, params = [], []
    wanted = [str(kind).strip().lower() for kind in
              (kinds if isinstance(kinds, (list, tuple, set)) else [kinds] if kinds else [])]
    if wanted:
        where.append("kind IN (%s)" % ",".join("?" for _ in wanted))
        params.extend(wanted)
    if filters.get("kind"):
        where.append("kind = ?")
        params.append(filters["kind"].strip().lower())
    for key in ("type", "base", "author"):
        if filters.get(key):
            where.append(key + " LIKE ?")
            params.append("%" + filters[key] + "%")
    if filters.get("tag"):
        where.append("tags LIKE ?")
        params.append("%" + filters["tag"] + "%")
    try:
        limit = max(1, min(MAX_LIMIT, int(limit or 20)))
        offset = max(0, int(offset or 0))
    except (TypeError, ValueError, OverflowError):
        limit, offset = 20, 0
    conn = _connect(path)
    try:
        meta = {row["key"]: row["value"] for row in conn.execute("SELECT key,value FROM meta")}
        saved = str(meta.get("signature") or "")
        stale = bool(signature is not None and saved != str(signature or ""))
        fts_ok = bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                   "AND name='documents_fts'").fetchone())
        rows = []
        total = 0
        if text:
            if fts_ok and len("".join(tokens)) >= 3:
                try:
                    match = _fts_query(text)
                    sql_where = list(where) + ["documents_fts MATCH ?"]
                    sql_params = list(params) + [match]
                    total = conn.execute(
                        "SELECT COUNT(*) FROM documents d JOIN documents_fts f ON f.rowid=d.id WHERE "
                        + " AND ".join(sql_where), sql_params).fetchone()[0]
                    rows = conn.execute(
                        "SELECT d.* FROM documents d JOIN documents_fts f ON f.rowid=d.id WHERE "
                        + " AND ".join(sql_where) + " ORDER BY rank LIMIT ? OFFSET ?",
                        sql_params + [limit, offset]).fetchall()
                except sqlite3.Error:
                    rows, total = [], 0
            if not rows:
                likes = _like_clause(text)
                like_where = list(where)
                like_params = list(params)
                haystack = "(title || ' ' || path || ' ' || tags || ' ' || prompt || ' ' || notes || ' ' || workflow || ' ' || error)"
                for token in likes:
                    like_where.append(haystack + " LIKE ?")
                    like_params.append("%" + token + "%")
                clause = (" WHERE " + " AND ".join(like_where)) if like_where else ""
                total = conn.execute("SELECT COUNT(*) FROM documents" + clause, like_params).fetchone()[0]
                rows = conn.execute("SELECT * FROM documents" + clause +
                                    " ORDER BY mtime DESC, id LIMIT ? OFFSET ?",
                                    like_params + [limit, offset]).fetchall()
        else:
            clause = (" WHERE " + " AND ".join(where)) if where else ""
            total = conn.execute("SELECT COUNT(*) FROM documents" + clause, params).fetchone()[0]
            rows = conn.execute("SELECT * FROM documents" + clause +
                                " ORDER BY mtime DESC, id LIMIT ? OFFSET ?",
                                params + [limit, offset]).fetchall()
        return {"ok": True, "exists": True, "stale": stale, "query": text,
                "filters": filters, "results": [_row_dict(conn, row, tokens) for row in rows],
                "total": int(total), "warnings": ["索引已过期，结果可能不是最新" ] if stale else []}
    finally:
        conn.close()


def to_json(data):
    return json.dumps(data, ensure_ascii=False)
