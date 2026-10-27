# -*- coding: utf-8 -*-
"""媒体库 SQLite 维护：只读体检与「快照优先」的 VACUUM。

压缩前用 sqlite backup API 生成一致性快照（同目录、原子改名），不删快照；
扫描/写入进行中、空间不足或库被占用时拒绝。只动数据库文件，不碰条目内容与媒体。
"""
import glob
import os
import shutil
import sqlite3
import time

QUICK_CHECK_SECONDS = 20.0
DEEP_CHECK_SECONDS = 30.0
VACUUM_SECONDS = 120.0
SNAPSHOT_TAG = ".pre-vacuum-"
SNAPSHOT_SUFFIX = ".bak"


def _connect(path):
    conn = sqlite3.connect(path, timeout=10)
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def _check_rows(conn, sql, seconds):
    """带 VM 指令级超时的 PRAGMA；超时按 unknown 返回，不冒充 ok。"""
    deadline = time.monotonic() + seconds
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
    try:
        return [str(row[0]) for row in conn.execute(sql).fetchall()], False
    except sqlite3.OperationalError as e:
        if "interrupt" in str(e).lower():
            return [], True
        raise
    finally:
        conn.set_progress_handler(None, 0)


def _snapshot_info(db_path):
    rows = []
    for path in glob.glob(db_path + ".pre-vacuum-*" + SNAPSHOT_SUFFIX):
        try:
            st = os.stat(path)
        except OSError:
            continue
        rows.append({"path": path, "size": int(st.st_size), "mtime": float(st.st_mtime)})
    rows.sort(key=lambda r: (r["mtime"], r["path"]), reverse=True)
    return rows[0] if rows else None


def health(db_path, deep=False):
    """只读体检；数据库不存在时明确「尚未建立」，不创建空库。"""
    db_path = os.path.abspath(db_path)
    if not os.path.isfile(db_path):
        return {"ok": True, "exists": False, "path": db_path, "deep": bool(deep),
                "integrity": "unknown", "msg": "资源库数据库尚未建立", "snapshot": None}
    try:
        size = int(os.path.getsize(db_path))
        wal_size = 0
        wal = db_path + "-wal"
        if os.path.isfile(wal):
            wal_size = int(os.path.getsize(wal))
        conn = _connect(db_path)
        try:
            page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
            page_count = int(conn.execute("PRAGMA page_count").fetchone()[0])
            freelist = int(conn.execute("PRAGMA freelist_count").fetchone()[0])
            journal = str(conn.execute("PRAGMA journal_mode").fetchone()[0])
            quick, quick_timeout = _check_rows(conn, "PRAGMA quick_check", QUICK_CHECK_SECONDS)
            integrity, integrity_timeout = "unknown", False
            if deep:
                rows, integrity_timeout = _check_rows(conn, "PRAGMA integrity_check",
                                                      DEEP_CHECK_SECONDS)
                integrity = "unknown" if integrity_timeout else (
                    "ok" if rows == ["ok"] else "failed")
        finally:
            conn.close()
    except Exception as e:
        return {"ok": False, "exists": True, "path": db_path, "deep": bool(deep),
                "integrity": "unknown", "msg": "读取数据库失败: %s" % e, "snapshot": None}
    quick_ok = (not quick_timeout) and quick == ["ok"]
    return {
        "ok": True, "exists": True, "path": db_path, "deep": bool(deep),
        "size_bytes": size, "wal_bytes": wal_size, "total_bytes": size + wal_size,
        "page_size": page_size, "page_count": page_count, "freelist_count": freelist,
        "reclaimable_bytes": freelist * page_size, "journal_mode": journal,
        "quick_check": "unknown" if quick_timeout else ("ok" if quick_ok else "failed"),
        "quick_messages": [] if quick_ok else quick[:20],
        "integrity": integrity,
        "deep_timed_out": bool(integrity_timeout),
        "snapshot": _snapshot_info(db_path), "checked_at": time.time(),
    }


def _new_snapshot_path(db_path):
    now = time.time()
    for offset in range(100):
        candidate = (db_path + SNAPSHOT_TAG +
                     time.strftime("%Y%m%d-%H%M%S", time.localtime(now + offset)) + SNAPSHOT_SUFFIX)
        if not os.path.exists(candidate):
            return candidate
    return ""


def vacuum(db_path, confirm=False, snapshot=True, busy_reason=""):
    """确认后压缩：一致性快照 → VACUUM → quick_check；失败保留原库并如实报告。"""
    db_path = os.path.abspath(db_path)
    if not os.path.isfile(db_path):
        return {"ok": False, "vacuumed": False, "msg": "资源库数据库尚未建立"}
    size = int(os.path.getsize(db_path))
    try:
        free = int(shutil.disk_usage(os.path.dirname(db_path) or ".").free)
    except OSError:
        free = None
    if not confirm:
        return {"ok": True, "need_confirm": True, "path": db_path, "size_bytes": size,
                "free_bytes": free, "snapshot": None, "vacuumed": False,
                "msg": "预览：压缩前会先在同目录创建快照，确认后才执行"}
    if busy_reason:
        return {"ok": False, "vacuumed": False, "msg": busy_reason, "snapshot": None}
    if free is None:
        return {"ok": False, "vacuumed": False, "snapshot": None,
                "msg": "无法确认磁盘剩余空间（unknown），拒绝压缩"}
    if free < size * 2:
        return {"ok": False, "vacuumed": False, "snapshot": None,
                "msg": "磁盘剩余空间不足（需要至少 %d 字节，当前 %d）" % (size * 2, free)}
    snapshot_path = ""
    snapshot_done = False
    vacuum_done = False
    conn = None
    try:
        if snapshot:
            snapshot_path = _new_snapshot_path(db_path)
            if not snapshot_path:
                return {"ok": False, "vacuumed": False, "snapshot": None,
                        "msg": "无法生成快照文件名"}
            part = snapshot_path + ".part"
            if os.path.exists(part):
                try:
                    os.remove(part)             # 上次中断留下的临时文件，不能拿它当可写库打开
                except OSError:
                    pass
            src = _connect(db_path)
            dst = sqlite3.connect(part, timeout=10)
            try:
                src.backup(dst)                 # 一致性快照，不依赖 WAL 文件
            finally:
                dst.close()
                src.close()
            os.replace(part, snapshot_path)
            snapshot_done = True
        conn = _connect(db_path)
        deadline = time.monotonic() + VACUUM_SECONDS
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
        try:
            conn.execute("VACUUM")
            vacuum_done = True
        except sqlite3.OperationalError as e:
            if "interrupt" in str(e).lower():
                raise RuntimeError("压缩超时（%d 秒）" % int(VACUUM_SECONDS))
            raise
        finally:
            conn.set_progress_handler(None, 0)
        rows, timeout = _check_rows(conn, "PRAGMA quick_check", QUICK_CHECK_SECONDS)
        conn.close()
        conn = None
        after = int(os.path.getsize(db_path))
        quick_ok = (not timeout) and rows == ["ok"]
        return {"ok": quick_ok, "vacuumed": True, "path": db_path,
                "before_bytes": size, "after_bytes": after, "snapshot": snapshot_path,
                "quick_check": "unknown" if timeout else ("ok" if quick_ok else "failed"),
                "quick_messages": [] if quick_ok else rows[:20],
                "msg": "压缩完成，quick_check %s；快照：%s" % (
                    "通过" if quick_ok else ("超时" if timeout else "失败"), snapshot_path)}
    except Exception as e:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        part = (snapshot_path + ".part") if snapshot_path else ""
        if part and os.path.isfile(part):
            try:
                os.remove(part)
            except OSError:
                pass
        return {"ok": False, "vacuumed": vacuum_done,
                "snapshot": snapshot_path if snapshot_done else "",
                "msg": "压缩失败，原库保留：%s" % e}
