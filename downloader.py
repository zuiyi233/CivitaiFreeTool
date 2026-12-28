# -*- coding: utf-8 -*-
"""并发下载器：队列、断点续传、进度、SHA256 校验、任务持久化"""
import hashlib
import json
import mimetypes
import os
import posixpath
import queue
import re
import tempfile
import threading
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
import weakref
from collections import OrderedDict

import asset_state
import civitai_api
import config
import download_schedule
import http_retry

CHUNK = 256 * 1024
SEGMENT_MIN_BYTES = 8 * 1024 * 1024
SEGMENT_MAX_CONNECTIONS = 16
CONNECTION_HARD_LIMIT = 320

# 有界自适应：30–60 秒窗口实测总吞吐；升档只在确实变快时保留，遇限速/断流降档。
TUNE_WINDOW_S = 45.0
TUNE_MIN_GAIN = 1.08
TUNE_MIN_ABS_GAIN = 0.08          # MB/s；慢线路下 8% 相对增益太容易被噪声吞掉
TUNE_COOLDOWN_S = 300.0
TUNE_NETWORK_FAILURES = 3
TUNE_PROBE_MAX_WINDOWS = 3

# 任务表只留恢复/展示必需字段；这些大块元数据放 history_assets/<id>.task.json 侧车。
# 实测 309 条任务里 meta 一项占 2.5/3.8 MB，每次全量重写会把 UI 线程拖死。
_TASK_INFO_SIDECAR_KEYS = ("meta", "postprocess", "comments_archive",
                           "postprocess_errors", "postprocess_repair")

ST_PENDING = "pending"
ST_DOWNLOADING = "downloading"
ST_RETRYING = "retrying"
ST_DONE = "done"
ST_PAUSED = "paused"
ST_ERROR = "error"
ST_CANCELED = "canceled"

# 通用直链下载：浏览器 UA、按扩展名分类、Content-Disposition 文件名解析。
DIRECT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
DIRECT_CATEGORY_EXTS = (
    ("Video", {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v",
               ".ts", ".m2ts", ".3gp", ".rmvb", ".mpg", ".mpeg", ".vob"}),
    ("Audio", {".mp3", ".flac", ".wav", ".aac", ".ogg", ".m4a", ".wma", ".opus",
               ".ape", ".alac", ".aiff", ".mid"}),
    ("Images", {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff",
                ".svg", ".ico", ".avif", ".heic", ".psd"}),
    ("Documents", {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt",
                   ".md", ".epub", ".mobi", ".csv", ".rtf", ".odt", ".ods", ".odp",
                   ".json", ".xml", ".yaml", ".yml"}),
    ("Programs", {".exe", ".msi", ".dmg", ".pkg", ".deb", ".rpm", ".apk", ".appimage",
                  ".bat", ".cmd", ".ps1", ".jar", ".iso", ".img", ".msix", ".appx"}),
    ("Archives", {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".tgz",
                  ".zst", ".lz4", ".cab", ".lz", ".lzma"}),
    ("Models", {".safetensors", ".ckpt", ".pt", ".pth", ".gguf", ".ggml", ".onnx",
                ".sft", ".tflite", ".pb"}),
)
DIRECT_CATEGORY_NAMES = tuple(name for name, _ in DIRECT_CATEGORY_EXTS) + ("Other",)
_WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL",
                            *("COM%d" % i for i in range(1, 10)),
                            *("LPT%d" % i for i in range(1, 10))}
_CONTENT_TYPE_EXT = {
    "application/zip": ".zip", "application/x-zip-compressed": ".zip",
    "application/pdf": ".pdf", "application/json": ".json",
    "text/html": ".html", "text/plain": ".txt", "text/csv": ".csv",
    "video/mp4": ".mp4", "video/webm": ".webm", "video/x-matroska": ".mkv",
    "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/flac": ".flac",
    "audio/wav": ".wav", "image/jpeg": ".jpg", "image/png": ".png",
    "image/webp": ".webp", "image/gif": ".gif",
    "application/x-msdownload": ".exe", "application/x-msdos-program": ".exe",
    "application/vnd.android.package-archive": ".apk",
    "application/x-7z-compressed": ".7z", "application/x-rar-compressed": ".rar",
    "application/gzip": ".gz", "application/x-tar": ".tar",
    "application/octet-stream": "",
}


def direct_category_for(filename):
    ext = os.path.splitext(str(filename or ""))[1].lower()
    for name, exts in DIRECT_CATEGORY_EXTS:
        if ext in exts:
            return name
    return "Other"


def extension_for_content_type(content_type):
    ct = str(content_type or "").split(";", 1)[0].strip().lower()
    if not ct:
        return ""
    if ct in _CONTENT_TYPE_EXT:
        return _CONTENT_TYPE_EXT[ct]
    try:
        ext = mimetypes.guess_extension(ct) or ""
    except Exception:
        ext = ""
    return ".jpg" if ext == ".jpe" else ext


def filename_from_content_disposition(value):
    """解析 Content-Disposition：优先 RFC 5987 filename*，其次引号/裸 filename。"""
    text = str(value or "")
    if not text:
        return ""
    match = re.search(r"filename\*\s*=\s*([^;]+)", text, re.I)
    if match:
        raw = match.group(1).strip().strip('"')
        parts = raw.split("'", 2)
        if len(parts) == 3:
            charset, _lang, encoded = parts
            try:
                return urllib.parse.unquote(encoded, encoding=charset or "utf-8", errors="replace")
            except Exception:
                pass
        try:
            return urllib.parse.unquote(raw)
        except Exception:
            pass
    match = re.search(r'filename\s*=\s*"((?:[^"\\]|\\.)*)"', text, re.I)
    if match:
        return match.group(1).replace('\\"', '"').replace("\\\\", "\\")
    match = re.search(r"filename\s*=\s*([^;]+)", text, re.I)
    if match:
        return match.group(1).strip().strip('"')
    return ""


def filename_from_url(url):
    try:
        path = urllib.parse.urlsplit(str(url or "")).path
    except Exception:
        return ""
    if not path or path.endswith("/"):
        return ""
    return urllib.parse.unquote(posixpath.basename(path)).strip()


def sanitize_direct_filename(name, default="download.bin"):
    raw = str(name or "").replace("\\", "/")
    raw = posixpath.basename(raw)
    raw = re.sub(r"[\x00-\x1f\x7f]", "", raw)
    raw = re.sub(r'[\\/:*?"<>|]', "_", raw)
    raw = raw.strip().strip(".").strip()
    if not raw:
        return default
    stem, ext = os.path.splitext(raw)
    if stem.upper() in _WINDOWS_RESERVED_NAMES:
        stem = "_" + stem
        raw = stem + ext
    if len(raw) > 180:
        keep = max(1, 180 - len(ext))
        raw = stem[:keep].rstrip(" .") + ext
    return raw or default


def probe_direct_url(url, cfg=None, headers=None, timeout=15):
    """探测直链：HEAD（失败回退 Range GET）拿文件名/大小/最终地址；不下载正文。"""
    cfg = cfg if isinstance(cfg, dict) else {}
    info = {"ok": False, "final_url": str(url or ""), "filename": "",
            "size": 0, "content_type": "", "accept_ranges": False, "error": ""}
    fallback_name = filename_from_url(url)
    info["filename"] = sanitize_direct_filename(fallback_name) if fallback_name else "download.bin"
    proxy = cfg.get("proxy_address") if cfg.get("proxy_enabled") else None
    opener = civitai_api.build_opener(proxy, cfg.get("ssl_verify", True))
    base_headers = {"User-Agent": DIRECT_UA}
    for key, value in (headers or {}).items():
        if value:
            base_headers[str(key)] = str(value)
    if cfg.get("api_key") and civitai_api.is_civitai_url(url, cfg.get("site_domain")):
        base_headers.setdefault("Authorization", "Bearer " + str(cfg["api_key"]))

    def read_headers(resp):
        data = {
            "final_url": resp.geturl() or url,
            "content_type": str(resp.headers.get("Content-Type") or ""),
            "accept_ranges": ("bytes" in str(resp.headers.get("Accept-Ranges") or "").lower()
                              or resp.status == 206),
            "disposition": str(resp.headers.get("Content-Disposition") or ""),
            "size": 0,
        }
        if resp.status == 206:
            match = re.match(r"bytes\s+\d+-\d+/(\d+)",
                             str(resp.headers.get("Content-Range") or ""))
            if match:
                data["size"] = int(match.group(1))
        if not data["size"]:
            try:
                data["size"] = int(resp.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                data["size"] = 0
        return data

    try:
        try:
            req = urllib.request.Request(url, headers=base_headers, method="HEAD")
            resp = opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code not in (403, 405, 501):
                raise
            req = urllib.request.Request(url, headers={**base_headers, "Range": "bytes=0-0"})
            resp = opener.open(req, timeout=timeout)
        with resp:
            data = read_headers(resp)
        # HEAD 跟随重定向后可能丢掉最终 GET 才带的 Content-Disposition：补一次 Range GET 读头。
        if not data["disposition"] and data["final_url"] != url:
            req = urllib.request.Request(url, headers={**base_headers, "Range": "bytes=0-0"})
            with opener.open(req, timeout=timeout) as resp2:
                data = read_headers(resp2)
        info["final_url"] = data["final_url"]
        info["content_type"] = data["content_type"]
        info["accept_ranges"] = data["accept_ranges"]
        name = (filename_from_content_disposition(data["disposition"])
                or filename_from_url(info["final_url"]) or fallback_name)
        ct = info["content_type"]
        if name and "." not in name:
            ext = extension_for_content_type(ct)
            if ext:
                name += ext
        if not name:
            name = "download" + (extension_for_content_type(ct) or ".bin")
        info["filename"] = sanitize_direct_filename(name)
        info["size"] = max(0, int(data["size"] or 0))
        info["ok"] = True
    except urllib.error.HTTPError as e:
        info["error"] = "HTTP %d: %s" % (e.code, e.reason)
    except Exception as e:
        info["error"] = str(e)[:160]
    return info


class DownloadTask:
    def __init__(self, url, dest_dir, filename, expected_sha256="", info=None):
        self._info_sidecar_saved = False
        self._info_sidecar_hash = ""
        self.url = url
        self.dest_dir = dest_dir
        self.filename = filename
        self.expected_sha256 = expected_sha256 or ""
        self.actual_sha256 = ""
        self.verification_status = "unverified"
        self.info = info if isinstance(info, dict) else {}
        self.status = ST_PENDING
        self.progress = 0.0          # 0-100
        self.downloaded = 0
        self.total = 0
        self.speed = 0.0
        self.error = ""
        self.id = "%d_%s" % (time.time_ns(), uuid.uuid4().hex[:12])
        self.created_at = time.time()
        self.batch_id = str(self.info.get("batch_id") or self.id)
        self.batch_started_at = self.info.get("batch_started_at") or self.created_at
        self.updated_at = self.created_at
        self.finished_at = None
        self._last_notified_status = self.status
        self._partial_path = None
        self._removed = False
        self.partial_cleanup_error = ''

    def to_dict(self):
        return {
            "id": self.id, "created_at": self.created_at, "updated_at": self.updated_at,
            "batch_id": self.batch_id, "batch_started_at": self.batch_started_at,
            "finished_at": self.finished_at, "error": self.error, "progress": self.progress,
            "url": self.url, "dest_dir": self.dest_dir, "filename": self.filename,
            "expected_sha256": self.expected_sha256, "actual_sha256": self.actual_sha256,
            "verification_status": self.verification_status, "info": self.info,
            "status": self.status, "downloaded": self.downloaded, "total": self.total,
        }

    def to_storage_dict(self):
        """任务表只留恢复/展示必需字段；大元数据在 history_assets/<sha>.task.json 侧车。"""
        d = self.to_dict()
        if self._info_sidecar_saved:
            info = dict(d.get("info") or {})
            for key in _TASK_INFO_SIDECAR_KEYS:
                info.pop(key, None)
            d["info"] = info
        return d

    @classmethod
    def from_dict(cls, d):
        t = cls(d.get("url", ""), d.get("dest_dir", ""), d.get("filename", ""),
                d.get("expected_sha256", ""), d.get("info", {}))
        t.status = d.get("status", ST_PENDING)
        t.actual_sha256 = str(d.get("actual_sha256") or "")
        t.verification_status = str(d.get("verification_status") or "unverified")
        # 旧版没有保存 id：稳定生成一次，重启不再产生多份相同历史。
        t.id = str(d.get("id") or "legacy_" + hashlib.sha256(
            json.dumps([t.url, t.dest_dir, t.filename], ensure_ascii=False).encode("utf-8")).hexdigest()[:24])
        t.batch_id = str(d.get("batch_id") or t.info.get("batch_id") or "")
        t.batch_started_at = d.get("batch_started_at") or t.info.get("batch_started_at") or None
        t.created_at = d.get("created_at") or None
        t.updated_at = d.get("updated_at") or t.created_at
        t.finished_at = d.get("finished_at") or None
        t.error = str(d.get("error") or "")
        t.downloaded = d.get("downloaded", 0)
        t.total = d.get("total", 0)
        t.progress = 100.0 if t.status == ST_DONE else float(d.get("progress") or (
            t.downloaded / t.total * 100 if t.total else 0))
        t._last_notified_status = t.status
        # Restored terminal records are not fresh completion events.
        t._metadata_started = t.status == ST_DONE
        if t.downloaded and t.dest_dir:
            t._partial_path = os.path.abspath(os.path.join(t.dest_dir, t.filename)) + '.part'
        return t


class Downloader:
    _instances = weakref.WeakSet()

    def __init__(self, cfg, on_update=None, job_engine=None):
        Downloader._instances.add(self)
        self.cfg = cfg
        self.on_update = on_update          # callable(task)
        self.job_engine = job_engine        # optional durable ledger; never required for IO
        self.job_engine_error = ""
        self._job_seen = {}                 # task id -> (status, monotonic time)
        self.tasks = []                     # list[DownloadTask]
        self._lock = threading.Lock()
        self._queue = queue.Queue()
        self._pause_events = {}             # task.id -> threading.Event
        self._cancel_events = {}            # task.id -> threading.Event
        self._workers = []
        self._stop = False
        self._active = 0
        self._active_ids = set()        # 正在下载的任务 id（防止 resume/retry 双写）
        self._active_paths = {}         # Keep occupied paths even after an active task is removed.
        self._persist_lock = threading.Lock()
        self._last_persist = 0.0
        # 分段下载的全局连接预算：所有任务共用，避免并发连接数超过代理承受能力。
        self._conn_lock = threading.Lock()
        self._conn_cond = threading.Condition(self._conn_lock)
        self._conn_active = 0
        # 合并落盘：入队/状态变化只置脏，由单个后台线程每 0.8s 合并写一次。
        # 批量入队时绝不能每条任务都全量重写任务文件，否则写锁会把 UI 线程拖死。
        self._persist_event = threading.Event()
        self._persist_stop = threading.Event()
        self._persist_thread = threading.Thread(target=self._persist_loop, daemon=True,
                                                name="cft-persist")
        self._persist_thread.start()
        # 限速：全局限速器按当前配置延迟重建；schedule 线程负责在时段窗口打开后唤醒队列。
        self._rate_lock = threading.Lock()
        self._rate_limiter = None
        self._rate_kbps = None
        self._schedule_stop = threading.Event()
        self._schedule_thread = threading.Thread(target=self._schedule_loop, daemon=True,
                                                 name="cft-schedule")
        self._schedule_thread.start()
        # 自适应并发状态：所有任务共用；_tune_lock 只保护这些标量，不在持锁时拿 _lock。
        self._tune_lock = threading.Lock()
        self._tune_bytes = 0
        self._tune_window_bytes = 0
        self._tune_window_start = time.monotonic()
        self._tune_last_rate = 0.0
        self._tune_tiers = []
        self._tune_base_index = 0
        self._tune_index = 0
        self._tune_probe = None
        self._tune_block_until = 0.0
        self._tune_failures = {"throttle": 0, "network": 0}
        self._tune_task_seq = 0
        self._tune_last_reason = "init"
        with self._tune_lock:
            self._reset_tuning_locked()
        self._tune_stop = threading.Event()
        self._tune_thread = threading.Thread(target=self._tune_loop, daemon=True,
                                             name="cft-tune")
        self._tune_thread.start()
        self._loaded = False
        self.history = {str(row["id"]): row for row in config.load_history()
                        if isinstance(row, dict) and row.get("id")}
        self.history_revision = 0
        # 已删除历史记录的墓碑：拦住 in-flight 的 _notify 在 pop 之后把同一行写回来。
        # OrderedDict 当有界有序集合用（只留最近 2000 个 id）。
        self._dropped_history = OrderedDict()
        # 任务增量同步：每次可见变化只递增 revision；前端按 revision 拉差量，不再每秒搬全表。
        # 从 1 开始：恢复的旧任务自身 revision=0，首屏拿到 1 后下一次 since=1 不会又触发全表。
        # _removed_tasks 是给已从队列消失的任务留的墓碑（只留最近 2000 个 id）。
        self._revision = 1
        self._removed_tasks = OrderedDict()
        self.persistence_error = ""

    # ---------- 任务管理 ----------
    def add_task(self, task, start=True):
        with self._lock:
            self.tasks.append(task)
            self._pause_events[task.id] = threading.Event()
            self._cancel_events[task.id] = threading.Event()
            if start:
                self._queue.put(task)
            else:
                task.status = ST_PAUSED
                self._pause_events[task.id].set()
        self._notify(task)
        if start:
            self._ensure_workers()

    def reorder_tasks(self, identities):
        if not isinstance(identities,list) or any(not isinstance(i,str) for i in identities) or len(set(identities))!=len(identities):return False
        with self._lock:
            by_id={t.id:t for t in self.tasks}
            if any(identity not in by_id for identity in identities):return False
            order=[by_id[i] for i in identities];picked=set(identities)
            self.tasks=order+[t for t in self.tasks if t.id not in picked]
            while True:
                try:self._queue.get_nowait()
                except queue.Empty:break
            for task in self.tasks:
                if task.status==ST_PENDING and task.id not in self._active_ids:self._queue.put(task)
        self.save_tasks();self._ensure_workers();return True

    @staticmethod
    def _cancel_retry_timer(task):
        timer = getattr(task, "_retry_timer", None)
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass
            try:
                task._retry_timer = None
            except Exception:
                pass

    def remove_task(self, task, cleanup_partial=True):
        self._cancel_retry_timer(task)
        with self._lock:
            if task not in self.tasks:
                return {'ok': False, 'msg': '任务已不存在'}
            self._cancel_events.setdefault(task.id, threading.Event()).set()
            task._removed = True
            task._cleanup_partial = cleanup_partial
            if task.status not in (ST_DONE, ST_ERROR, ST_CANCELED):
                task.status = ST_CANCELED
            self.tasks.remove(task)
            active = task.id in self._active_ids
            # Never drop cancellation tokens while a writer or retry wait still uses them.
            if not active:
                if cleanup_partial: self._cleanup_removed_part(task)
                self._pause_events.pop(task.id, None)
                self._cancel_events.pop(task.id, None)
            self._next_revision_locked()
            self._tombstone_locked(task.id)
        self._notify(task)
        return {'ok': True, 'msg': '任务已移除；写入停止后清理未完成 .part，模型及历史保留' if active else
                ('任务已移除；' + task.partial_cleanup_error if task.partial_cleanup_error else '任务已移除，未完成 .part 已清理或不存在；模型及历史保留')}

    def drop_history(self, ids):
        """删除指定历史记录行（只删记录，绝不动物理文件）。

        为什么不能只 pop 历史字典：`save_tasks()` 每次都从队列里的终态任务重写历史
        （`_record_history`），同 id 的任务还在队列里，删掉的行下一次保存就会复活。
        所以对仍留在队列里的同 id 终态任务，一并把它从队列摘掉——「删掉这条记录」在界面上
        必须是一次真的删除。

        仍在下载/等待中的任务不算历史记录（`get_download_history` 本来就把它过滤掉），
        遇到就跳过并给原因，不做半截删除。

        返回 {ok, removed:[id], missing:[id], skipped:[{id,reason}], tasks_removed:[id]}
        """
        wanted, seen = [], set()
        for raw in (ids or []):
            key = str(raw or "").strip()
            if key and key not in seen:
                seen.add(key)
                wanted.append(key)
        if not wanted:
            return {"ok": False, "msg": "没有有效的历史记录 ID",
                    "removed": [], "missing": [], "skipped": [], "tasks_removed": []}
        removed, missing, skipped, dropped_tasks = [], [], [], []
        parts_cleaned = 0
        with self._lock:
            by_id = {t.id: t for t in self.tasks}
            for key in wanted:
                task = by_id.get(key)
                if task is not None and task.status not in (ST_DONE, ST_ERROR, ST_CANCELED):
                    skipped.append({"id": key, "reason": "任务仍在队列中（%s），先移除任务再清理记录"
                                                       % task.status})
                    continue
                row = self.history.get(key)
                if row is None and task is None:
                    missing.append(key)
                    continue
                # 删除记录 = 放弃续传上下文：owned .part 一并清理（同样的归属校验，别误删别人的）。
                # 不清理的话，一条失败记录的 .part 会变成没人引用、也无法续传的孤儿文件。
                if key not in self._active_ids:
                    if task is not None and getattr(task, "_partial_path", None):
                        if self._cleanup_removed_part(task):
                            parts_cleaned += 1
                    elif isinstance(row, dict) and row.get("removed_partial_path"):
                        ghost = DownloadTask.from_dict(row)
                        ghost._partial_path = row["removed_partial_path"]
                        if self._cleanup_removed_part(ghost):
                            parts_cleaned += 1
                if task is not None:
                    # 只摘队列行，不触发 _notify（它会立刻把历史写回来）
                    self.tasks.remove(task)
                    self._pause_events.pop(key, None)
                    self._cancel_events.pop(key, None)
                    dropped_tasks.append(key)
                if self.history.pop(key, None) is not None:
                    self.history_revision = int(getattr(self, "history_revision", 0)) + 1
                self._dropped_history[key] = None   # 拦住 in-flight 的 _notify 把记录写回
                self._dropped_history.move_to_end(key)
                removed.append(key)
            if dropped_tasks:
                self._next_revision_locked()
                for key in dropped_tasks:
                    self._tombstone_locked(key)
            self._trim_dropped_history()
        # save_tasks 会自己取 _lock（普通 Lock，不可重入），必须在锁外调用
        if removed:
            self.save_tasks()
        return {"ok": bool(removed), "removed": removed, "missing": missing,
                "skipped": skipped, "tasks_removed": dropped_tasks,
                "parts_cleaned": parts_cleaned,
                "persistence_error": self.persistence_error}

    def _trim_dropped_history(self):
        """墓碑集合只防在途 _notify，留最近 2000 个足够，不随使用无限增长。"""
        while len(self._dropped_history) > 2000:
            self._dropped_history.popitem(last=False)

    def _next_revision_locked(self):
        """调用方须持有 _lock。revision 只增不减，客户端用它判断「有没有新变化」。"""
        self._revision = int(getattr(self, "_revision", 0)) + 1
        return self._revision

    def _tombstone_locked(self, task_id):
        """调用方须持有 _lock；记录已移除任务，增量同步才能通知客户端删行。"""
        key = str(task_id or "")
        if not key:
            return
        if not hasattr(self, "_removed_tasks"):
            self._removed_tasks = OrderedDict()
        self._removed_tasks[key] = self._revision
        self._removed_tasks.move_to_end(key)
        while len(self._removed_tasks) > 2000:
            self._removed_tasks.popitem(last=False)

    def task_updates_since(self, since=0):
        """返回 revision 之后的变更任务与删除墓碑；调用方负责把任务转成展示行。

        `since<=0` 或客户端 revision 比服务端还新（桌面端重启过）时 reset=True，返回全表。
        这里只读内存，不碰磁盘；活动任务的进度变化也会在 `_notify` 时推进 revision。
        """
        try:
            since = int(since or 0)
        except (TypeError, ValueError, OverflowError):
            since = 0
        with self._lock:
            revision = int(getattr(self, "_revision", 0))
            reset = since <= 0 or since > revision
            if reset:
                updated = list(self.tasks)
                removed = []
            else:
                updated = [t for t in self.tasks
                           if int(getattr(t, "_revision", 0) or 0) > since]
                removed = [key for key, rev in self._removed_tasks.items() if rev > since]
            return {"revision": revision, "reset": reset,
                    "updated": updated, "removed": removed,
                    "total": len(self.tasks)}

    def _cleanup_removed_part(self, task):
        """Called under _lock after the writer closes. Only unlink this task's owned .part.

        返回 True 表示确实删掉了一个文件；False 表示没删（无归属/仍被引用/链接/失败）。
        调用方据此计数——多条历史行可能指向同一个 .part，按「调用次数」计会虚报。
        """
        path = getattr(task, '_partial_path', None)
        if not task.dest_dir:
            return False
        expected = os.path.abspath(os.path.join(task.dest_dir, task.filename)) + '.part'
        if os.path.basename(task.filename) != task.filename:
            task.partial_cleanup_error = '临时文件路径已变化，未删除'
            return
        if not path:
            # 没登记归属的孤儿 .part：只清理「0 字节」这一种。任务刚被认领、写入端还没赋 _partial_path
            # 就被移除时，会留下一个 0 字节壳体（实测「批量提交后立刻取消」必现）。
            # 非空的一律保留 —— 那是别人的续传数据，宁可留垃圾也不误删。
            try:
                if not os.path.isfile(expected) or os.path.islink(expected) or os.path.getsize(expected) != 0:
                    if os.path.isfile(expected) and not os.path.islink(expected):
                        task.partial_cleanup_error = '临时文件无此任务的归属记录，已保留'
                    return False
            except OSError:
                return False
            path = expected
        if os.path.normcase(path) != os.path.normcase(expected):
            task.partial_cleanup_error = '临时文件路径已变化，未删除'
            return False
        norm = os.path.normcase(os.path.abspath(path[:-5]))
        for other in self.tasks:
            # 只有「还可能在写」的任务才算引用：已完成任务占的是最终文件，不碰 .part。
            # 不筛状态的话，重复下载一个已存在的模型再移除任务，191MB 的 .part 会永远留下（实测）。
            if other.status not in (ST_PENDING, ST_DOWNLOADING, ST_PAUSED, ST_RETRYING):
                continue
            other_path = os.path.abspath(os.path.join(other.dest_dir or self._resolve_dest(other), other.filename))
            if os.path.normcase(other_path) == norm:
                task.partial_cleanup_error = '临时文件仍被其他任务引用，已保留'
                return False
        if any(identity != task.id and value == norm for identity,value in self._active_paths.items()):
            task.partial_cleanup_error = '临时文件仍有其他写入，已保留'
            return False
        try:
            if os.path.islink(path):
                task.partial_cleanup_error = '临时文件是链接，未删除'
                return False
            removed = False
            if os.path.isfile(path):
                os.unlink(path)
                removed = True
            for segment in self._segment_paths(path):
                try:
                    os.unlink(segment)
                    removed = True
                except OSError:
                    pass
            if removed:
                try:
                    if os.path.isfile(path + ".meta"):
                        os.unlink(path + ".meta")
                except OSError:
                    pass
                return True
        except OSError:
            task.partial_cleanup_error = '临时文件清理失败（占用或权限），请在所在目录核对'
        return False

    @staticmethod
    def _same_content(a, b):
        """逐块比较两个文件；用于目标已存在时的「同内容不覆盖、不同内容报冲突」。"""
        try:
            if os.path.getsize(a) != os.path.getsize(b):
                return False
            with open(a, "rb") as fa, open(b, "rb") as fb:
                while True:
                    ba = fa.read(CHUNK)
                    bb = fb.read(CHUNK)
                    if ba != bb:
                        return False
                    if not ba:
                        return True
        except OSError:
            return False

    @staticmethod
    def _settle_existing_part(tmp, dest):
        """目标已存在：同内容删临时文件，不同内容保留临时文件并报冲突。"""
        if Downloader._same_content(tmp, dest):
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return True, None, "same"
        return False, "目标已存在同名文件且内容不同，未覆盖；完整内容在 %s" % os.path.basename(tmp), "conflict"

    @staticmethod
    def _promote_part(tmp, dest, attempts=4):
        """把 .part 改名成最终文件，**绝不覆盖已有文件**；Windows 短占会退避重试。

        返回 (是否成功, 最后一次错误, 结果)。结果：
        - `moved`：正常改名完成；
        - `same`：目标已有完全相同的内容，临时文件已删除；
        - `conflict`：目标已有不同内容，临时文件保留；
        - `error`：改名失败（占用/权限），临时文件保留。
        **调用方必须据此决定状态**：没成功就不能报 DONE。
        """
        if os.path.exists(dest):
            return Downloader._settle_existing_part(tmp, dest)
        delay = 0.4
        last = None
        for _ in range(max(1, int(attempts))):
            try:
                if os.name == "nt":
                    # Windows 的 os.rename 在目标已存在时直接失败，既有原子性又不会覆盖；
                    # os.replace 会覆盖，不能用于最终落盘。
                    os.rename(tmp, dest)
                    return True, None, "moved"
                # POSIX：rename 会覆盖，用硬链接做「不存在才创建」的原子落盘。
                os.link(tmp, dest)
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                return True, None, "moved"
            except FileExistsError:
                return Downloader._settle_existing_part(tmp, dest)
            except OSError as e:
                last = e
                time.sleep(delay)
                delay *= 2
        return False, last, "error"

    def _finish_promote(self, task, tmp, dest):
        """收尾改名并按结果置任务状态；绝不把冲突/失败报成完成。"""
        ok, err, kind = self._promote_part(tmp, dest)
        if ok:
            try:
                os.unlink(tmp + ".meta")
            except OSError:
                pass
            task.status = ST_DONE
            task.progress = 100.0
            task.speed = 0.0
            self._notify(task)
            return True
        task.status = ST_ERROR
        if kind == "conflict":
            task.error = ("目标已存在同名文件，未覆盖；本次下载的完整内容保留在 %s。"
                          "请删除或改名目标文件后重试，或改选保存位置。" % os.path.basename(tmp))
        else:
            task.error = ("文件已下载完但改名失败（目标被占用或只读）：%s。完整内容在 %s；"
                          "关闭占用该文件的程序后点「重试」即可，无需重新下载。"
                          % (err, os.path.basename(tmp)))
        self._notify(task)
        return False

    @staticmethod
    def _url_fingerprint(url):
        """下载 URL 的短指纹：meta 不落完整签名 URL。"""
        return hashlib.sha256(str(url or "").encode("utf-8")).hexdigest()[:32]

    @staticmethod
    def _read_part_meta(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _write_part_meta(meta_path, payload):
        """原子写 .part.meta；写失败不影响下载（只是下次少一层身份校验）。"""
        try:
            folder = os.path.dirname(os.path.abspath(meta_path))
            os.makedirs(folder, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=folder, prefix=".cft-part-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                    json.dump(payload, f, ensure_ascii=False)
                os.replace(tmp, meta_path)
            finally:
                if os.path.exists(tmp):
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
            return True
        except OSError:
            return False

    def _retire_partial(self, tmp, reason):
        """把不能安全续传的 .part（以及分段文件）改名留档（不删除），并清掉 meta。"""
        stale = ""
        self._retire_segments(tmp)
        try:
            if os.path.exists(tmp):
                stale = tmp + ".stale-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
                os.replace(tmp, stale)
        except OSError as e:
            return "", str(e)
        try:
            if os.path.exists(tmp + ".meta"):
                os.unlink(tmp + ".meta")
        except OSError:
            pass
        return stale, ""

    def _resume_problem(self, task, meta, size, url_fp):
        """返回不能续传的原因；空串表示可以继续用这个 .part。"""
        if not size:
            return ""
        if not meta:
            # 老版本留下的 .part 没有身份信息：有期望 SHA 就先续，最终哈希失败会自动重来；
            # 没有 SHA 就没有任何证据证明它属于本次文件，直接留档重下。
            return "" if str(task.expected_sha256 or "").strip() else "临时文件缺少校验信息"
        if not meta.get("url_sha"):
            return "临时文件校验信息不完整"
        if str(meta.get("url_sha")) != url_fp:
            return "下载地址已变化"
        want = str(task.expected_sha256 or "").strip().lower()
        got = str(meta.get("expected_sha256") or "").strip().lower()
        if want and got and want != got:
            return "期望 SHA256 已变化"
        try:
            total = int(task.total or meta.get("total") or 0)
        except (TypeError, ValueError):
            total = 0
        if total and size > total:
            return "临时文件比远端总大小更大"
        return ""

    def _resume_restart(self, task, tmp, reason):
        """清断点并让 _download_impl 自动从 0 重下一次。"""
        stale, err = self._retire_partial(tmp, reason)
        task._partial_path = None
        task.downloaded = 0
        task.total = 0
        task.progress = 0.0
        task.status = ST_ERROR
        if err:
            task.error = "断点文件与远端不一致（%s），且无法保留旧临时文件：%s" % (reason, err)
        elif stale:
            task.error = ("RESUME_RESTART: %s；旧临时文件保留为 %s，本次从 0 重新下载"
                          % (reason, os.path.basename(stale)))
        else:
            task.error = "RESUME_RESTART: %s；本次从 0 重新下载" % reason
        self._notify(task)

    def pause_task(self, task):
        self._cancel_retry_timer(task)
        ev = self._pause_events.get(task.id)
        if ev:
            ev.set()
        if task.status in (ST_PENDING, ST_DOWNLOADING, ST_RETRYING):
            task.status = ST_PAUSED
            task.speed = 0.0
            self._notify(task)

    def resume_task(self, task):
        # 仅当没有 worker 正在写该文件时恢复，避免双写 .part
        if task.id in self._active_ids:
            return
        self._cancel_retry_timer(task)
        ev = self._pause_events.get(task.id)
        if ev:
            ev.clear()
        if task.status == ST_PAUSED:
            task.status = ST_PENDING
            self._queue.put(task)
            self._ensure_workers()
            self._notify(task)

    def _wake_delayed_retry(self, task):
        """批量重试的分批唤醒：只有仍处于等待重试的任务才重新入队。"""
        if getattr(task, "_removed", False):
            return
        with self._lock:
            if task not in self.tasks or task.status != ST_RETRYING or task.id in self._active_ids:
                try:
                    task._retry_timer = None
                except Exception:
                    pass
                return
            try:
                task._retry_timer = None
            except Exception:
                pass
            task.status = ST_PENDING
            self._queue.put(task)
        self._notify(task)
        self._ensure_workers()

    def retry_task(self, task, delay=0):
        if task.id in self._active_ids:
            return
        self._cancel_retry_timer(task)
        task.status = ST_PENDING
        task.error = ""
        task.progress = 0.0
        task.downloaded = 0
        task.finished_at = None
        task._metadata_started = False
        task._resume_restarted = False
        ev = self._cancel_events.get(task.id)
        if ev:
            ev.clear()
        ev = self._pause_events.get(task.id)
        if ev:
            ev.clear()
        try:
            delay = max(0.0, min(3600.0, float(delay or 0)))
        except (TypeError, ValueError):
            delay = 0.0
        if delay > 0:
            # 批量重试先进入「等待重试」，由定时器按队列顺序放行，避免 131 条 429 同时冲击站点。
            task.status = ST_RETRYING
            timer = threading.Timer(delay, self._wake_delayed_retry, args=(task,))
            timer.daemon = True
            try:
                task._retry_timer = timer
            except Exception:
                pass
            timer.start()
            self._notify(task)
            return
        self._queue.put(task)
        self._ensure_workers()
        self._notify(task)

    def clear_finished(self):
        # 收起终态任务只清队列，历史独立保留。
        self.save_tasks()
        with self._lock:
            keep = [t for t in self.tasks if t.status in (ST_PENDING, ST_DOWNLOADING, ST_RETRYING, ST_PAUSED)]
            removed = []
            for t in self.tasks:
                if t not in keep:
                    removed.append(t.id)
                    self._pause_events.pop(t.id, None)
                    self._cancel_events.pop(t.id, None)
            self.tasks = keep
            self._next_revision_locked()
            for identity in removed:
                self._tombstone_locked(identity)
        self.save_tasks()

    def clear_completed(self):
        # Queue-only operation; completed files and independent history remain.
        if not self.save_tasks():return False
        with self._lock:
            done={t.id for t in self.tasks if t.status==ST_DONE}
            self.tasks=[t for t in self.tasks if t.id not in done]
            for identity in done:
                self._pause_events.pop(identity,None)
                self._cancel_events.pop(identity,None)
            self._next_revision_locked()
            for identity in done:
                self._tombstone_locked(identity)
        return self.save_tasks()

    def _request_persist(self):
        self._persist_event.set()

    def close(self):
        """停止合并落盘与自适应线程（测试/切换数据目录时调用；下载线程不受影响）。"""
        self._persist_stop.set()
        self._persist_event.set()
        thread = getattr(self, "_persist_thread", None)
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2)
        tune_stop = getattr(self, "_tune_stop", None)
        if tune_stop is not None:
            tune_stop.set()
        tune_thread = getattr(self, "_tune_thread", None)
        if (tune_thread is not None and tune_thread.is_alive()
                and tune_thread is not threading.current_thread()):
            tune_thread.join(timeout=2)
        schedule_stop = getattr(self, "_schedule_stop", None)
        if schedule_stop is not None:
            schedule_stop.set()
        schedule_thread = getattr(self, "_schedule_thread", None)
        if (schedule_thread is not None and schedule_thread.is_alive()
                and schedule_thread is not threading.current_thread()):
            schedule_thread.join(timeout=2)

    @classmethod
    def close_all(cls):
        for instance in list(cls._instances):
            try:
                instance.close()
            except Exception:
                pass

    @staticmethod
    def _task_info_sidecar_path(task_id):
        # 放在任务表同目录的 history_assets 下：数据目录迁移/备份已经覆盖这个目录。
        base = os.path.dirname(os.path.abspath(config.TASKS_PATH))
        return os.path.join(base, "history_assets",
                            hashlib.sha256(str(task_id).encode("utf-8")).hexdigest() + ".task.json")

    def _sync_task_info_sidecars(self, tasks):
        """先把大元数据落侧车，成功后才允许任务表瘦身；失败时该任务保留完整 info。"""
        for task in tasks:
            info = task.info if isinstance(task.info, dict) else {}
            payload = {key: info[key] for key in _TASK_INFO_SIDECAR_KEYS if key in info}
            if not payload:
                task._info_sidecar_saved = False
                continue
            try:
                encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
            except Exception:
                # 元数据可能正被下载线程补写；这次不瘦身，下次落盘再试。
                task._info_sidecar_saved = False
                continue
            digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
            if task._info_sidecar_saved and task._info_sidecar_hash == digest:
                continue
            path = self._task_info_sidecar_path(task.id)
            temp = None
            try:
                folder = os.path.dirname(path)
                os.makedirs(folder, exist_ok=True)
                fd, temp = tempfile.mkstemp(dir=folder, prefix=".cft-task-info-", suffix=".tmp")
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                    f.write(encoded)
                os.replace(temp, path)
                temp = None
            except OSError:
                task._info_sidecar_saved = False
                continue
            finally:
                if temp and os.path.exists(temp):
                    try:
                        os.unlink(temp)
                    except OSError:
                        pass
            task._info_sidecar_saved = True
            task._info_sidecar_hash = digest

    def _hydrate_task_info(self, task):
        """升级后第一次加载：把瘦身任务表缺的元数据从侧车补回内存。"""
        info = task.info if isinstance(task.info, dict) else {}
        if any(key in info for key in _TASK_INFO_SIDECAR_KEYS):
            return
        try:
            with open(self._task_info_sidecar_path(task.id), "r", encoding="utf-8") as f:
                payload = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(payload, dict):
            return
        for key in _TASK_INFO_SIDECAR_KEYS:
            if key in payload:
                info[key] = payload[key]
        task.info = info
        task._info_sidecar_saved = True

    def _persist_loop(self):
        while not self._persist_stop.is_set():
            if not self._persist_event.wait(0.8):
                continue
            self._persist_event.clear()
            if self._persist_stop.is_set():
                return
            try:
                self.save_tasks()
            except Exception:
                pass

    def save_tasks(self):
        # 先取得写锁再快照，防止较旧的快照晚写覆盖较新任务状态。
        with self._persist_lock:
            with self._lock:
                for task in self.tasks:
                    self._record_history(task)
                tasks = list(self.tasks)
            self._sync_task_info_sidecars(tasks)
            with self._lock:
                data = [t.to_storage_dict() for t in self.tasks]
                history = list(self.history.values())
            ok_tasks = config.save_tasks(data)
            ok_history = config.save_history(history)
            self._last_persist = time.monotonic()
            self.persistence_error = "" if ok_tasks and ok_history else "下载记录保存失败，请检查程序目录写入权限"
            return ok_tasks and ok_history

    def load_tasks(self, resume=True):
        if self._loaded:
            return
        self._loaded = True
        seen = {t.id for t in self.tasks}
        active = []
        dirty = False
        for d in config.load_tasks():
            if not isinstance(d, dict) or not d.get("filename"):
                continue
            try:
                t = DownloadTask.from_dict(d)
            except (ValueError, TypeError):
                continue
            if t.id in seen:
                continue
            seen.add(t.id)
            self._hydrate_task_info(t)
            if t.status in (ST_DOWNLOADING, ST_RETRYING):
                # 上次进程在下载/退避中退出：恢复为可续传任务，而不是悄悄停成暂停。
                # 用户主动暂停的任务仍是 paused，不会被这里唤醒。
                if resume:
                    t.status = ST_PENDING
                    t.error = ""
                else:
                    t.status = ST_PAUSED
                dirty = True
            elif not resume and t.status == ST_PENDING:
                t.status = ST_PAUSED
                dirty = True
            with self._lock:
                self.tasks.append(t)
                self._pause_events[t.id] = threading.Event()
                self._cancel_events[t.id] = threading.Event()
                if t.status in (ST_DONE, ST_ERROR, ST_CANCELED) and t.id not in self.history:
                    self._record_history(t)
                    dirty = True
            # 只同步活跃任务：700 条历史如果逐条开 SQLite 事务，会把启动拖到几十秒。
            # 已完成任务在结束当时已经记过账；旧历史不需要在启动路径上补写。
            if t.status in (ST_PENDING, ST_DOWNLOADING, ST_RETRYING, ST_PAUSED):
                active.append(t)
            if t.status == ST_PENDING:
                self._queue.put(t)
        self._import_active_jobs(active)
        if self._finish_pending_partial_cleanup():
            dirty = True
        self._reconcile_jobs()
        if dirty:
            # 首次迁移很大任务表时，同步重写 10k 任务+历史会把首屏拖慢；
            # 小表立即落盘保证重启语义，大表交给合并落盘线程。
            if len(self.tasks) <= 2000:
                self.save_tasks()
            else:
                self._request_persist()
        if resume:
            self._ensure_workers()

    def _finish_pending_partial_cleanup(self):
        """Resume only explicitly recorded removals, never sweep old canceled/history files."""
        changed = 0
        with self._lock:
            for row in self.history.values():
                if row.get('partial_cleanup_pending') is not True or not row.get('removed_partial_path'):
                    continue
                task = DownloadTask.from_dict(row)
                task._partial_path = row['removed_partial_path']
                self._cleanup_removed_part(task)
                row['partial_cleanup_pending'] = False
                row['partial_cleanup_error'] = task.partial_cleanup_error
                changed += 1
        return changed

    def _record_history(self, task):
        """调用时必须持有 _lock；不保存签名下载 URL 或大型元数据。"""
        if task.status not in (ST_DONE, ST_ERROR, ST_CANCELED):
            return
        if task.id in self._dropped_history:
            # 记录刚被用户删除，而这条任务的 _notify 还在路上：不能再写回来
            return
        previous = self.history.get(task.id, {})
        row = {
            **previous,
            "id": task.id, "filename": task.filename, "dest_dir": task.dest_dir,
            "file_path": os.path.join(task.dest_dir, task.filename),
            "status": task.status, "downloaded": task.downloaded, "total": task.total,
            "error": task.error, "created_at": task.created_at, "updated_at": task.updated_at,
            "finished_at": task.finished_at,
            "batch_id": task.batch_id, "batch_started_at": task.batch_started_at,
            "actual_sha256": task.actual_sha256, "expected_sha256": task.expected_sha256,
            "verification_status": task.verification_status,
            "partial_cleanup_error": task.partial_cleanup_error,
            "partial_cleanup_pending": bool(getattr(task,'_removed',False) and getattr(task,'_cleanup_partial',False) and task.id in self._active_ids),
            "removed_partial_path": task._partial_path if getattr(task,'_removed',False) and getattr(task,'_cleanup_partial',False) else None,
            "manual_binding": (task.info or {}).get("manual_binding") if
                ((task.info or {}).get("manual_binding") or {}).get('actual_sha256') == task.actual_sha256 and task.actual_sha256 else None,
            "model_id": (task.info or {}).get("model_id"),
            "version_id": (task.info or {}).get("version_id"),
            "file_id": (task.info or {}).get("fileId"),
            "modelName": (task.info or {}).get("modelName", ""),
            "versionName": (task.info or {}).get("versionName", ""),
            # 底模：状态查询在 model_id/version_id 齐全时走快路径、不读 history_assets 快照，
            # 所以它必须是历史行的一列，不能只指望快照回填（否则新记录 base_model 恒为空）
            "baseModel": (task.info or {}).get("baseModel") or previous.get("baseModel") or "",
            # C 站身份：模型库扫描未必覆盖历史落点（文件被移出模型根/改名），扩展的下载状态
            # 需要靠这两列把「历史里下过」与「页面上这个版本」对上。老历史缺列时由
            # webui._status_history_meta 从 history_assets 快照回填。
            "model_id": str((task.info or {}).get("model_id") or ""),
            "version_id": str((task.info or {}).get("version_id") or ""),
            "model_url": str((task.info or {}).get("url") or previous.get("model_url") or ""),
            # 分流落点与「为什么分流/为什么没分流」：历史列表要能如实显示（dest_dir 已是最终落点）
            "routed_dir": (task.info or {}).get("routed_dir", ""),
            "route_reason": (task.info or {}).get("route_reason", ""),
        }
        if row != previous:
            self.history[task.id] = row
            self.history_revision = int(getattr(self, "history_revision", 0)) + 1

    def get_history(self):
        with self._lock:
            return sorted((dict(row) for row in self.history.values()),
                          key=lambda row: row.get("finished_at") or row.get("updated_at") or 0, reverse=True)

    def relocate(self, old_path, new_path):
        """移动/重命名后同步独立历史，即使任务早已移出队列。"""
        old = os.path.normcase(os.path.abspath(old_path))
        with self._lock:
            for task in self.tasks:
                if os.path.normcase(os.path.abspath(os.path.join(task.dest_dir, task.filename))) == old:
                    task.dest_dir, task.filename = os.path.dirname(new_path), os.path.basename(new_path)
            changed = False
            for row in self.history.values():
                current = row.get("file_path") or os.path.join(row.get("dest_dir", ""), row.get("filename", ""))
                if os.path.normcase(os.path.abspath(current)) == old:
                    row.update(file_path=new_path, dest_dir=os.path.dirname(new_path), filename=os.path.basename(new_path))
                    changed = True
            if changed:
                self.history_revision = int(getattr(self, "history_revision", 0)) + 1
        self.save_tasks()

    # ---------- 内部 ----------
    def _schedule_open(self):
        try:
            return download_schedule.window_allows(
                self.cfg.get("download_schedule"),
                enabled=self.cfg.get("download_schedule_enabled") is True)
        except Exception:
            return True

    def _schedule_loop(self):
        """时段打开后唤醒队列；关闭时段只影响“开始新任务”，在途任务继续。"""
        stop = getattr(self, "_schedule_stop", None)
        while stop is None or not stop.wait(5.0):
            try:
                if not self._schedule_open():
                    continue
                with self._lock:
                    pending = [task for task in self.tasks
                               if task.status == ST_PENDING
                               and task.id not in self._active_ids]
                if not pending:
                    continue
                for task in pending[:100]:
                    self._queue.put(task)
                self._ensure_workers()
            except Exception:
                continue

    def _throttle(self, nbytes, task=None):
        try:
            kbps = max(0, int(self.cfg.get("download_rate_limit_kb") or 0))
        except (TypeError, ValueError, OverflowError):
            kbps = 0
        if kbps > 0:
            with self._rate_lock:
                if self._rate_limiter is None or self._rate_kbps != kbps:
                    self._rate_limiter = download_schedule.RateLimiter(kbps)
                    self._rate_kbps = kbps
                limiter = self._rate_limiter
            limiter.consume(nbytes, should_stop=lambda: self._stop)
        if task is None:
            return
        try:
            task_kbps = max(0, int((task.info or {}).get("speed_limit_kb") or 0))
        except (TypeError, ValueError, OverflowError):
            task_kbps = 0
        if task_kbps <= 0:
            return
        limiter = getattr(task, "_rate_limiter", None)
        if limiter is None or getattr(task, "_rate_kbps", 0) != task_kbps:
            limiter = download_schedule.RateLimiter(task_kbps)
            task._rate_limiter = limiter
            task._rate_kbps = task_kbps
        limiter.consume(nbytes, should_stop=lambda: self._stop or getattr(task, "_removed", False))

    def _configured_max_active_downloads(self):
        try:
            return max(1, min(32, int(self.cfg.get("max_concurrent_downloads", 5))))
        except (TypeError, ValueError, OverflowError):
            return 5

    def _configured_download_timeout(self):
        try:
            return max(10, min(600, int(self.cfg.get("download_timeout", 60))))
        except (TypeError, ValueError, OverflowError):
            return 60

    def _configured_connections_per_file(self):
        try:
            return max(1, min(16, int(self.cfg.get("download_connections_per_file", 8))))
        except (TypeError, ValueError, OverflowError):
            return 8

    def _auto_tune_enabled(self):
        return self.cfg.get("download_auto_tune", True) is not False

    @staticmethod
    def _tuning_tiers(max_files, max_conns):
        """从保守下限逐档升到用户上限。

        下限 (2,4) 允许限速/断流时继续降档；基线 (5,8) 是 2.12 系列验证过的拓扑，
        默认配置已在基线，通常只保留降档空间；用户把连接数调高时才继续探升。
        """
        max_files = max(1, min(32, int(max_files)))
        max_conns = max(1, min(16, int(max_conns)))
        floor = (min(max_files, 2), min(max_conns, 4))
        base = (min(max_files, 5), min(max_conns, 8))
        tiers = [floor]

        def add(pair):
            if pair not in tiers:
                tiers.append(pair)

        f = floor[0]
        while f < base[0]:
            f = min(base[0], f * 2)
            add((f, floor[1]))
        add(base)
        c = floor[1]
        while c < base[1]:
            c = min(base[1], c * 2)
            add((base[0], c))
        f = base[0]
        while f < max_files:
            f = min(max_files, f * 2)
            add((f, base[1]))
        c = base[1]
        while c < max_conns:
            c = min(max_conns, c * 2)
            add((max_files, c))
        return tiers, tiers.index(base)

    def _reset_tuning_locked(self):
        self._tune_tiers, self._tune_base_index = self._tuning_tiers(
            self._configured_max_active_downloads(),
            self._configured_connections_per_file())
        self._tune_index = self._tune_base_index
        self._tune_probe = None
        self._tune_block_until = 0.0
        self._tune_failures = {"throttle": 0, "network": 0}
        self._tune_last_rate = 0.0
        self._tune_window_bytes = 0
        self._tune_window_start = time.monotonic()
        self._tune_last_reason = "reset"

    def reconfigure_tuning(self):
        """配置变更后重算档位；只有有效文件并发变大时才补 worker。"""
        with self._tune_lock:
            old = self._effective_files_locked()
            self._reset_tuning_locked()
            new = self._effective_files_locked()
        if new > old:
            self._ensure_workers()

    def _effective_files_locked(self):
        if not self._auto_tune_enabled() or not self._tune_tiers:
            return self._configured_max_active_downloads()
        return self._tune_tiers[self._tune_index][0]

    def _effective_connections_locked(self):
        if not self._auto_tune_enabled() or not self._tune_tiers:
            return self._configured_connections_per_file()
        return self._tune_tiers[self._tune_index][1]

    def _max_active_downloads(self):
        if not self._auto_tune_enabled():
            return self._configured_max_active_downloads()
        with self._tune_lock:
            return self._effective_files_locked()

    def _connections_per_file(self):
        if not self._auto_tune_enabled():
            return self._configured_connections_per_file()
        with self._tune_lock:
            return self._effective_connections_locked()

    def _connection_limit(self):
        # 全局连接预算：有效文件数 × 每文件连接数；硬顶 320，避免 200 条任务时打爆代理。
        return max(4, min(CONNECTION_HARD_LIMIT,
                          self._max_active_downloads() * self._connections_per_file()))

    def tuning_snapshot(self):
        with self._tune_lock:
            tiers = list(self._tune_tiers)
            index = max(0, min(self._tune_index, len(tiers) - 1)) if tiers else 0
            if self._auto_tune_enabled() and tiers:
                files, conns = tiers[index]
            else:
                files, conns = (self._configured_max_active_downloads(),
                                self._configured_connections_per_file())
            return {
                "enabled": self._auto_tune_enabled(),
                "files": files, "connections": conns,
                "ceiling_files": self._configured_max_active_downloads(),
                "ceiling_connections": self._configured_connections_per_file(),
                "tiers": [{"files": f, "connections": c} for f, c in tiers],
                "last_rate_mbps": round(self._tune_last_rate, 3),
                "probing": bool(self._tune_probe),
                "blocked_s": max(0.0, round(self._tune_block_until - time.monotonic(), 1)),
                "reason": self._tune_last_reason,
            }

    def _note_tune_bytes(self, count):
        if count <= 0:
            return
        with self._tune_lock:
            self._tune_bytes += int(count)
            self._tune_window_bytes += int(count)

    def _note_task_started(self):
        with self._tune_lock:
            self._tune_task_seq += 1

    def _note_download_error(self, err):
        """把限速/断流翻译成控制信号；403 付费/受限不是限速信号。"""
        if not err:
            return
        low = err.lower()
        if "http 429" in low or "too many requests" in low:
            self._note_tune_failure("throttle")
            return
        if "http 403" in low:
            return
        network = ("timed out" in low or "timeout" in low
                   or "connection reset" in low or "connection aborted" in low
                   or "remote end closed" in low or "remote disconnected" in low
                   or "urlopen error" in low or "http 502" in low
                   or "http 503" in low or "http 504" in low
                   or "网络中断" in err or "连接提前结束" in err
                   or "连接被" in err)
        if network and "certificate" not in low:
            self._note_tune_failure("network")

    def _note_tune_failure(self, kind):
        if not self._auto_tune_enabled():
            return
        now = time.monotonic()
        with self._tune_lock:
            if kind == "throttle":
                self._tune_failures["throttle"] += 1
                self._tune_probe = None
                self._tune_index = max(0, self._tune_index - 1)
                self._tune_block_until = now + TUNE_COOLDOWN_S
                self._tune_last_reason = "HTTP 429 限速，降档"
            else:
                self._tune_failures["network"] += 1
                if self._tune_failures["network"] >= TUNE_NETWORK_FAILURES:
                    self._tune_probe = None
                    self._tune_index = max(0, self._tune_index - 1)
                    self._tune_block_until = now + 180.0
                    self._tune_failures["network"] = 0
                    self._tune_last_reason = "连续网络失败，降档"

    def _tune_loop(self):
        while not self._tune_stop.wait(2.0):
            try:
                self._tune_tick(time.monotonic())
            except Exception:
                pass

    def _tune_tick(self, now):
        """一个窗口的控制决策；测试用固定 now 直接调用，不依赖真实时间。"""
        has_active = bool(self._active_ids)
        has_backlog = self._queue.qsize() > 0
        need_workers = False
        with self._tune_lock:
            if not self._auto_tune_enabled():
                self._tune_window_bytes = 0
                self._tune_window_start = now
                self._tune_probe = None
                self._tune_failures = {"throttle": 0, "network": 0}
                return
            elapsed = now - self._tune_window_start
            if elapsed < TUNE_WINDOW_S:
                return
            bytes_seen = self._tune_window_bytes
            rate = (bytes_seen / elapsed) / (1024.0 * 1024.0) if elapsed > 0 else 0.0
            self._tune_window_bytes = 0
            self._tune_window_start = now
            self._tune_last_rate = rate

            probe = self._tune_probe
            if probe is not None:
                probe["windows"] += 1
                if self._tune_task_seq == probe["start_seq"]:
                    if probe["windows"] < TUNE_PROBE_MAX_WINDOWS:
                        return
                    self._tune_index = probe["base_index"]
                    self._tune_probe = None
                    self._tune_last_reason = "新档位未被任务使用，取消探针"
                    return
                if bytes_seen < 1024 * 1024:
                    if probe["windows"] < TUNE_PROBE_MAX_WINDOWS:
                        return
                    self._tune_index = probe["base_index"]
                    self._tune_probe = None
                    self._tune_last_reason = "探针数据不足，回退"
                    return
                required = max(probe["base_rate"] * TUNE_MIN_GAIN,
                               probe["base_rate"] + TUNE_MIN_ABS_GAIN)
                if self._tune_failures["throttle"] == 0 and rate >= required:
                    self._tune_index = probe["index"]
                    self._tune_last_reason = "升档保留 %.2f MB/s" % rate
                else:
                    self._tune_index = probe["base_index"]
                    self._tune_block_until = now + TUNE_COOLDOWN_S
                    self._tune_last_reason = "升档未变快，回退"
                self._tune_probe = None
                self._tune_failures = {"throttle": 0, "network": 0}
                return

            if bytes_seen <= 0:
                self._tune_failures = {"throttle": 0, "network": 0}
                return
            if (self._tune_failures["throttle"] > 0
                    or self._tune_failures["network"] >= TUNE_NETWORK_FAILURES):
                self._tune_index = max(0, self._tune_index - 1)
                self._tune_block_until = now + TUNE_COOLDOWN_S
                self._tune_failures = {"throttle": 0, "network": 0}
                self._tune_last_reason = "错误信号，降档"
                return
            self._tune_failures["network"] = 0
            if (self._tune_index + 1 < len(self._tune_tiers)
                    and now >= self._tune_block_until
                    and has_active and has_backlog):
                next_index = self._tune_index + 1
                self._tune_probe = {
                    "index": next_index,
                    "base_index": self._tune_index,
                    "base_rate": rate,
                    "windows": 0,
                    "start_seq": self._tune_task_seq,
                }
                self._tune_index = next_index
                self._tune_last_reason = "试探 %d 文件 × %d 连接" % self._tune_tiers[next_index]
                need_workers = True
        if need_workers:
            self._ensure_workers()

    def _acquire_connection(self, pause_ev, cancel_ev):
        while True:
            if cancel_ev.is_set() or pause_ev.is_set():
                return False
            with self._conn_cond:
                if self._conn_active < self._connection_limit():
                    self._conn_active += 1
                    return True
                self._conn_cond.wait(0.5)

    def _release_connection(self):
        with self._conn_cond:
            self._conn_active = max(0, self._conn_active - 1)
            self._conn_cond.notify_all()

    def _ensure_workers(self):
        n = self._max_active_downloads()
        with self._lock:
            need = n - len([w for w in self._workers if w.is_alive()])
        for _ in range(max(0, need)):
            w = threading.Thread(target=self._worker, daemon=True)
            w.start()
            self._workers.append(w)

    def _notify(self, task):
        task.updated_at = time.time()
        if task.status in (ST_DONE, ST_ERROR, ST_CANCELED) and task._last_notified_status != task.status:
            task.finished_at = task.updated_at
        task._last_notified_status = task.status
        with self._lock:
            task._revision = self._next_revision_locked()
            self._record_history(task)
        if task.status != ST_DOWNLOADING or time.monotonic() - self._last_persist >= 5:
            self._request_persist()
        self._sync_job(task)
        if self.on_update:
            try:
                self.on_update(task)
            except Exception:
                pass

    @staticmethod
    def _job_url(url):
        """账本不保存签名查询串；只留可审计的资源地址。"""
        return str(url or "").split("#", 1)[0].split("?", 1)[0][:2000]

    def _job_payload(self, task):
        info = task.info if isinstance(task.info, dict) else {}
        return {
            "url": self._job_url(task.url),
            "filename": str(task.filename or ""),
            "dest_dir": str(task.dest_dir or ""),
            "expected_sha256": str(task.expected_sha256 or ""),
            "batch_id": str(task.batch_id or ""),
            "model_id": str(info.get("model_id") or ""),
            "version_id": str(info.get("version_id") or ""),
            "file_id": str(info.get("fileId") or ""),
        }

    def _job_result(self, task):
        path = os.path.join(task.dest_dir, task.filename)
        size = 0
        try:
            size = os.path.getsize(path)
        except OSError:
            pass
        return {"path": path, "size": size,
                "sha256": str(task.actual_sha256 or ""),
                "verification": str(task.verification_status or "unverified")}

    @staticmethod
    def _job_status(status):
        return {
            ST_PENDING: "queued",
            ST_DOWNLOADING: "running",
            ST_RETRYING: "waiting_retry",
            ST_PAUSED: "paused",
            ST_DONE: "done",
            ST_ERROR: "failed",
            ST_CANCELED: "cancelled",
        }.get(status, "queued")

    def _sync_job(self, task, force=False):
        """把下载任务的最新状态投影到持久账本；账本故障不能中断下载。"""
        if self.job_engine is None:
            return
        status = self._job_status(task.status)
        now = time.monotonic()
        seen = self._job_seen.get(task.id)
        changed = seen is None or seen[0] != status
        if not force and not changed and now - (seen[1] if seen else 0.0) < 2.0:
            return
        try:
            current = self.job_engine.get(task.id)
            if current is None:
                current = self.job_engine.create(
                    "download", task.filename, total=task.total, done=task.downloaded,
                    payload=self._job_payload(task), idempotency_key="download:" + task.id,
                    status=status, job_id=task.id,
                    error=task.error if status == "failed" else "",
                    result=self._job_result(task) if status == "done" else None)
            elif current.get("status") != status:
                current = self.job_engine.transition(
                    task.id, status, event="download_" + status,
                    expected_status=current.get("status"),
                    error=task.error if status == "failed" else "",
                    result=self._job_result(task) if status == "done" else None,
                    total=task.total, done=task.downloaded)
            self.job_engine.update_progress(task.id, task.downloaded, task.total)
            self.job_engine_error = ""
            self._job_seen[task.id] = (status, now)
        except Exception as exc:
            # 账本是证据层，不是下载锁；写失败时保留可读错误，下载继续。
            self.job_engine_error = str(exc)[:300]

    def _import_active_jobs(self, tasks):
        if self.job_engine is None or not tasks:
            return
        items = []
        for task in tasks:
            status = self._job_status(task.status)
            items.append({
                "id": task.id, "kind": "download", "label": task.filename,
                "status": status, "total": task.total, "done": task.downloaded,
                "payload": self._job_payload(task),
                "error": task.error if status == "failed" else "",
                "result": self._job_result(task) if status == "done" else {},
            })
        try:
            self.job_engine.import_snapshots(items)
            self.job_engine_error = ""
        except Exception as exc:
            self.job_engine_error = str(exc)[:300]
        now = time.monotonic()
        for task in tasks:
            self._job_seen[task.id] = (self._job_status(task.status), now)

    def job_evidence(self, task_id, limit=100):
        """返回单个下载的账本快照与时间线；旧历史首次查看时补录一次。"""
        task_id = str(task_id or "").strip()
        if self.job_engine is None:
            return {"ok": False, "code": "unavailable", "task_id": task_id,
                    "msg": "作业账本未就绪"}
        if not task_id:
            return {"ok": False, "code": "invalid", "task_id": "", "msg": "缺少任务 ID"}
        try:
            job = self.job_engine.get(task_id)
        except Exception as exc:
            return {"ok": False, "code": "error", "task_id": task_id,
                    "msg": str(exc)[:200]}
        task = next((item for item in self.tasks if str(item.id) == task_id), None)
        row = self.history.get(task_id)
        imported = False
        if job is None:
            candidate = task
            if candidate is None and isinstance(row, dict):
                try:
                    candidate = DownloadTask.from_dict(row)
                    candidate.id = task_id
                except (TypeError, ValueError):
                    candidate = None
            if candidate is not None:
                self._sync_job(candidate, force=True)
                job = self.job_engine.get(task_id)
                imported = job is not None
        if job is None:
            return {"ok": False, "code": "not_found", "task_id": task_id,
                    "msg": "没有找到这条下载证据"}
        if imported:
            try:
                self.job_engine.note(task_id, "history_import", {"source": "history"})
            except Exception:
                pass
        try:
            events = self.job_engine.events(task_id, limit)
        except Exception as exc:
            return {"ok": False, "code": "error", "task_id": task_id,
                    "msg": str(exc)[:200]}
        asset = None
        try:
            if task is not None:
                asset = asset_state.from_task(task.to_dict())
            elif isinstance(row, dict):
                asset = asset_state.from_history(row)
        except Exception:
            asset = None
        return {"ok": True, "task_id": task_id, "job": job, "events": events,
                "asset": asset}

    def _reconcile_jobs(self):
        if self.job_engine is None:
            return 0
        try:
            return self.job_engine.mark_orphans(
                [task.id for task in self.tasks], kind="download")
        except Exception as exc:
            self.job_engine_error = str(exc)[:300]
            return 0

    def _resolve_dest(self, task):
        """决定任务落地目录，优先级从高到低：

        1. `dest_explicit` + `task.dest_dir`：用户单独指定过的落点（更新下载、归档桥子目录、
           下载管理「保存到」列）。
        2. `info["routed_dir"]`：按类型分流的嵌套落点（开「按模型分组」时权重与附属同窝，
           关分组时一文件一目录）。**已分流的在途任务保持原落点**：扩展的封面/评论令牌
           还指向那里，中途改到全局目标会让本体与附属文件分家。新任务在目标存在时根本
           不会算分流（见 webui._route_dest_dir），所以「目标优先」由入队时保证。
        3. 「当前」全局目标 `download_target_dir`（含 HF 相对子目录）。目标失效时返回空串，
           由 `_dest_problem` 报错——绝不静默换目录。
        4. 任务自带目录 → 默认下载目录。

        注意：老任务（v2.1.18 及以前）的 dest_dir 是入队时烤进去的旧全局目标，
        没有 dest_explicit 标记，所以按「当前全局目标」走 —— 用户改了目标就跟着改。
        分流任务的 dest_dir 入队时留空（同老任务），靠 routed_dir 落到类型目录。"""
        info = task.info or {}
        if info.get("dest_explicit") and task.dest_dir:
            return task.dest_dir
        routed = str(info.get("routed_dir") or "").strip()
        if routed and os.path.isdir(routed) and os.access(routed, os.W_OK):
            return routed
        t = (self.cfg.get("download_target_dir") or "").strip()
        if t:
            base = t if os.path.isdir(t) else ""
        else:
            base = (task.dest_dir or "").strip() or (self.cfg.get("download_dir") or "").strip()
        rel = (info.get("hf_rel") or "").strip().strip("/\\")
        if rel and base:
            return os.path.join(base, rel.replace("/", os.sep))
        return base or ""

    def _dest_problem(self, task):
        """返回「这个任务现在不能开始」的原因；空串表示落点可用。

        全局目标失效属于显式选择失效：报错并向用户说明，绝不回落到默认目录。"""
        info = task.info or {}
        if info.get("dest_explicit"):
            return "" if str(task.dest_dir or "").strip() else "指定保存目录为空，无法开始下载"
        routed = str(info.get("routed_dir") or "").strip()
        t = (self.cfg.get("download_target_dir") or "").strip()
        if t and not os.path.isdir(t) and not (routed and os.path.isdir(routed)):
            return ("下载目标文件夹不可用：%s（不存在或不是文件夹）；"
                    "请重新选择或清空目标文件夹后重试" % t)
        if not t and not routed and not str(task.dest_dir or "").strip() \
                and not str(self.cfg.get("download_dir") or "").strip():
            return "没有可用的下载目录，请先在设置里选择下载目录"
        return ""

    def _worker(self):
        while not self._stop:
            try:
                task = self._queue.get(timeout=1)
            except queue.Empty:
                return
            if not self._schedule_open():
                self._queue.put(task)
                time.sleep(0.5)
                continue
            # Claim the next ordered task atomically; queue items only wake workers.
            limited=False
            with self._lock:
                limit=self._max_active_downloads()
                if len(self._active_ids)>=limit:
                    self._queue.put(task);limited=True
                else:
                    wake=task
                    destination=lambda t:os.path.normcase(os.path.abspath(os.path.join(t.dest_dir if t.id in self._active_ids and t.dest_dir else self._resolve_dest(t),t.filename)))
                    occupied=set(self._active_paths.values()) | {destination(t) for t in self.tasks if t.id in self._active_ids}
                    task=next((t for t in self.tasks if t.status==ST_PENDING and t.id not in self._active_ids and not self._cancel_events.get(t.id,threading.Event()).is_set() and destination(t) not in occupied),None)
                    if task is None:
                        if any(t.status==ST_PENDING for t in self.tasks) and self._active_ids:self._queue.put(wake);limited=True
                        else:continue
                    else:
                        task._claimed_dest=self._resolve_dest(task)
                        task.dest_dir=task._claimed_dest
                        task.status=ST_DOWNLOADING
                        self._active_ids.add(task.id)
                        self._active_paths[task.id]=destination(task)
            if limited:
                time.sleep(.1);continue
            try:
                self._download_impl(task)
            finally:
                with self._lock:
                    if getattr(task,'_removed',False):
                        if getattr(task,'_cleanup_partial',False): self._cleanup_removed_part(task)
                        self._pause_events.pop(task.id,None)
                        self._cancel_events.pop(task.id,None)
                    self._active_paths.pop(task.id,None)
                    self._active_ids.discard(task.id)
                if getattr(task,'_removed',False):self._notify(task)

    def _recover_existing_final(self, task):
        """重启后先认领已落盘的完整文件，避免把已经下完的文件重下一遍。

        只在有期望 SHA256 时执行；校验失败就明确报冲突，绝不覆盖用户文件。
        """
        expected = str(task.expected_sha256 or "").strip().lower()
        dest = os.path.join(task.dest_dir, task.filename)
        if not expected or not os.path.isfile(dest):
            return False
        try:
            size = os.path.getsize(dest)
        except OSError:
            return False
        digest = hashlib.sha256()
        try:
            with open(dest, "rb") as fh:
                for block in iter(lambda: fh.read(CHUNK), b""):
                    digest.update(block)
        except OSError:
            return False
        task.actual_sha256 = digest.hexdigest()
        if task.actual_sha256 == expected:
            task.downloaded = task.total = size
            task.progress = 100.0
            task.speed = 0.0
            task.verification_status = "verified"
            task.error = ""
            task.status = ST_DONE
            self._notify(task)
            return True
        task.verification_status = "mismatch"
        task.status = ST_ERROR
        task.speed = 0.0
        task.error = ("目标已存在同名文件，但 SHA256 与预期不一致；未覆盖。"
                      "请删除/改名目标文件，或更换保存位置后重试。")
        self._notify(task)
        return True

    def _download_impl(self, task):
        """带退避自动重试的下载包装。

        为什么需要：C 站文件要经代理节点下载，节点/线路抽风会随时掐断 TLS 连接
        （SSL EOF / 连接超时），单次失败就报错会白扔掉已经下好的几百 MB。
        每次重试都由 _download_once 从 .part 现有大小续传（Range），不重下。
        """
        if task.dest_dir and self._recover_existing_final(task):
            return
        problem = self._dest_problem(task)
        if problem:
            task.status = ST_ERROR
            task.speed = 0.0
            task.error = problem
            self._notify(task)
            return
        # 落地目录在「下载开始这一刻」决定：任务没显式指定时用当前全局目标，
        # 而不是入队时的旧值 —— 否则用户入队后再选文件夹就不生效（实测踩过）。
        task.dest_dir = getattr(task,"_claimed_dest",None) or self._resolve_dest(task)
        if not task.dest_dir:
            task.status = ST_ERROR
            task.speed = 0.0
            task.error = "没有可用的下载目录，请先在设置里选择下载目录"
            self._notify(task)
            return
        try:
            raw_retry = self.cfg.get("download_retry", 5)
            attempts = 5 if raw_retry in (None, "") else max(0, min(10, int(raw_retry)))
        except Exception:
            attempts = 5
        resume_restarts = 0
        task._resume_restarted = False
        # 额外一轮只留给 RESUME_RESTART（本地断点与远端不一致的一次纠正），
        # 不是网络重试；download_retry=0 时仍允许这一轮，否则坏 .part 会卡死。
        for attempt in range(attempts + 2):
            if getattr(task,'_removed',False):task.status=ST_CANCELED;task.speed=0;self._notify(task);return
            if self._cancel_events.get(task.id,threading.Event()).is_set():task.status=ST_CANCELED;task.speed=0;self._notify(task);return
            if self._pause_events.get(task.id,threading.Event()).is_set():task.status=ST_PAUSED;task.speed=0;self._notify(task);return
            task.status=ST_DOWNLOADING
            task.speed=0.0
            task.error=""
            self._notify(task)
            self._note_task_started()
            self._download_once(task)
            if task.status in (ST_DONE, ST_CANCELED, ST_PAUSED):
                return
            err = task.error or ""
            self._note_download_error(err)
            if err.startswith("HTTP 403"):
                # 403 是权限问题（付费/未解锁/账号无权限），不是网络抖动；重试只会再 403。
                task.status = ST_ERROR
                if not self._is_direct(task) and str((task.info or {}).get("source") or "") != "hf":
                    task.error = ("需付费/未解锁（HTTP 403）：C 站拒绝下载。"
                                  "确认已购买/解锁后点「重试/开始」；重复提交不会成功。")
                self._notify(task)
                return
            if err.startswith("RESUME_RESTART:"):
                if resume_restarts < 1:
                    resume_restarts += 1
                    task._resume_restarted = True
                    task.status = ST_RETRYING
                    task.speed = 0.0
                    task.total = 0
                    task.downloaded = 0
                    task.progress = 0.0
                    task.error = "断点与远端不一致，正在从 0 重新下载…"
                    self._notify(task)
                    continue
                task.status = ST_ERROR
                task.error = ("断点文件与远端不一致，重启后仍失败："
                              + err.split(":", 1)[1][:160])
                self._notify(task)
                return
            # 4xx/认证/证书/哈希错误不重试；5xx 与 429 走统一退避。
            code = 0
            match = re.match(r"HTTP (\d{3})", err or "")
            if match:
                code = int(match.group(1))
            if code and not http_retry.retryable(code):
                return
            if ("暂不可下载" in err or "SHA256 校验失败" in err
                    or "CERTIFICATE" in err.upper() or "certificate" in err):
                return
            if attempt >= attempts:
                break
            delay = http_retry.delay(attempt, getattr(task, "_retry_after", None))
            task.status = ST_RETRYING
            task.speed = 0.0
            task.error = "网络或服务暂时不可用，%d 秒后自动重试(%d/%d)。原始错误：%s" % (
                delay, attempt + 1, attempts, err[:100])
            self._notify(task)
            waited = 0.0
            while waited < delay:
                if self._cancel_events.get(task.id, threading.Event()).is_set():
                    task.status = ST_CANCELED
                    self._notify(task)
                    return
                if self._pause_events.get(task.id, threading.Event()).is_set():
                    task.status = ST_PAUSED
                    self._notify(task)
                    return
                time.sleep(0.25)
                waited += 0.25
        # 重试耗尽
        task.status = ST_ERROR
        if self._is_direct(task):
            task.error = ("网络中断（连接被掐断/超时）：已自动重试 %d 次仍失败。"
                          "已下载部分保留，点「重试/开始」可从断点续传。原始错误：%s"
                          % (attempts, (task.error or "")[:120]))
        else:
            task.error = ("网络中断（连接被掐断/超时，常见于代理节点不稳定）：已自动重试 %d 次仍失败。"
                          "已下载部分保留，点「重试/开始」可从断点续传。原始错误：%s"
                          % (attempts, (task.error or "")[:120]))
        self._notify(task)

    # ---------- 分段下载（一个文件多连接） ----------
    @staticmethod
    def _segment_path(tmp, index):
        return "%s.seg%d" % (tmp, index)

    @staticmethod
    def _segment_paths(tmp):
        """只认 <tmp>.seg<数字>，绝不误删同目录的其他文件。"""
        folder, base = os.path.split(tmp)
        prefix = base + ".seg"
        try:
            names = os.listdir(folder or ".")
        except OSError:
            return []
        out = []
        for name in names:
            if name.startswith(prefix) and name[len(prefix):].isdigit():
                out.append(os.path.join(folder, name))
        out.sort(key=lambda path: int(path.rsplit(".seg", 1)[1]))
        return out

    @staticmethod
    def _segment_plan(meta):
        """校验分段清单必须从 0 连续覆盖到 total-1；不合法就整单重来。"""
        try:
            total = int(meta.get("total") or 0)
        except (TypeError, ValueError):
            return None
        if total <= 0:
            return None
        ranges = meta.get("ranges")
        if not isinstance(ranges, list) or len(ranges) < 2:
            return None
        out, cursor = [], 0
        for item in ranges:
            try:
                start, end = int(item[0]), int(item[1])
            except (TypeError, ValueError, IndexError):
                return None
            if start != cursor or end < start or end >= total:
                return None
            out.append((start, end))
            cursor = end + 1
        return (total, out) if cursor == total else None

    @staticmethod
    def _is_direct(task):
        info = getattr(task, "info", None) or {}
        return bool(info.get("direct")) or str(info.get("source") or "") == "direct"

    def _headers_for(self, task, extra=None):
        info = (getattr(task, "info", None) or {}) if task is not None else {}
        direct = self._is_direct(task) if task is not None else False
        headers = {"User-Agent": str(info.get("user_agent") or (DIRECT_UA if direct else "Mozilla/5.0 (CivitaiFreeTool)"))}
        if self.cfg.get("api_key"):
            url = getattr(task, "url", "") if task is not None else ""
            if task is None or civitai_api.is_civitai_url(url, self.cfg.get("site_domain")):
                headers["Authorization"] = "Bearer " + self.cfg["api_key"]
        if direct:
            if info.get("referer"):
                headers["Referer"] = str(info["referer"])
            if info.get("cookie"):
                headers["Cookie"] = str(info["cookie"])
        if extra:
            headers.update(extra)
        return headers

    def _download_headers(self, extra=None):
        return self._headers_for(None, extra)

    def _http_error_message(self, task, code, reason):
        if self._is_direct(task):
            hints = {401: "需要登录，可在新建下载的高级选项填写 Cookie",
                     403: "服务器拒绝访问，可能需要 Referer 或 Cookie",
                     404: "资源不存在", 410: "资源已失效"}
            hint = hints.get(code)
            return "HTTP %d: %s%s" % (code, reason, ("（%s）" % hint) if hint else "")
        if str((task.info or {}).get("source") or "") == "hf" and code == 403:
            return "HTTP 403: %s（HuggingFace 拒绝下载：可能需要登录、同意协议或使用 Token）" % reason
        return "HTTP %d: %s" % (code, reason)

    @staticmethod
    def _unique_direct_dest(dest):
        folder, name = os.path.split(dest)
        stem, ext = os.path.splitext(name)
        for index in range(1, 10000):
            candidate = os.path.join(folder, "%s (%d)%s" % (stem, index, ext))
            if not os.path.exists(candidate) and not os.path.exists(candidate + ".part"):
                return candidate
        return dest

    def _move_partial_family(self, old_base, new_base):
        for suffix in ("", ".meta"):
            src, dst = old_base + ".part" + suffix, new_base + ".part" + suffix
            if os.path.exists(src):
                try:
                    os.replace(src, dst)
                except OSError:
                    pass
        for path in self._segment_paths(old_base + ".part"):
            suffix = path[len(old_base + ".part"):]
            try:
                os.replace(path, new_base + ".part" + suffix)
            except OSError:
                pass

    def _direct_dest(self, task):
        """直链任务遇到同名文件时自动改名（IDM 风格），不覆盖已有文件。"""
        dest = os.path.join(task.dest_dir, task.filename)
        if not os.path.exists(dest):
            return dest
        unique = self._unique_direct_dest(dest)
        if os.path.exists(dest + ".part"):
            self._move_partial_family(dest, unique)
        task.filename = os.path.basename(unique)
        return unique

    def _open_download(self, task, headers):
        req = urllib.request.Request(task.url, headers=headers)
        opener = civitai_api.build_opener(
            self.cfg.get("proxy_address") if self.cfg.get("proxy_enabled") else None,
            self.cfg.get("ssl_verify", True),
        )
        return opener.open(req, timeout=self._configured_download_timeout())

    def _retire_segments(self, tmp):
        """不能安全续传的分段改名留档，绝不直接删用户可能想排查的内容。"""
        stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        for path in self._segment_paths(tmp):
            try:
                os.replace(path, path + ".stale-" + stamp)
            except OSError:
                pass

    def _rebalance_segments(self, tmp, meta_path, total, ranges, existing):
        """续传时把剩余分段重新均分到更多连接。

        分段下载的尾部只剩 1–2 个连接时，速度会掉到单连接水平（慢代理下尤其明显）。
        每次进入分段下载（含暂停后继续）时，把未完成分段的剩余字节按比例切成更多段，
        直到用满 connections_per_file（每段至少 SEGMENT_MIN_BYTES）。已下载的字节留在
        原分段文件里成为新分段的第一段；重排或写 meta 失败则保持原计划不动。
        """
        want = min(SEGMENT_MAX_CONNECTIONS, self._connections_per_file())
        if want < 2 or len(ranges) >= want:
            return ranges, existing
        incomplete = [i for i, (start, end) in enumerate(ranges)
                      if existing[i] < end - start + 1]
        if not incomplete or len(incomplete) >= want:
            return ranges, existing
        remaining = sum((ranges[i][1] - ranges[i][0] + 1) - existing[i] for i in incomplete)
        complete = len(ranges) - len(incomplete)
        target = min(want - complete, remaining // SEGMENT_MIN_BYTES)
        if target <= len(incomplete):
            return ranges, existing
        shares = self._rebalance_shares(ranges, existing, incomplete, remaining, target)
        new_ranges, sources = [], []
        for i, (start, end) in enumerate(ranges):
            expected = end - start + 1
            have = existing[i]
            k = shares.get(i, 1)
            if k <= 1:
                new_ranges.append((start, end))
                sources.append(i)
                continue
            base, extra = divmod(expected - have, k)
            cursor = start
            for j in range(k):
                part = base + (1 if j < extra else 0)
                if j == 0:
                    new_ranges.append((start, start + have + part - 1))
                    sources.append(i)
                    cursor = start + have + part
                else:
                    new_ranges.append((cursor, cursor + part - 1))
                    sources.append(None)
                    cursor += part
        if not self._apply_segment_layout(tmp, len(ranges), sources):
            return ranges, existing
        meta = self._read_part_meta(meta_path)
        meta.update({"v": 2, "mode": "seg", "total": total,
                     "ranges": [list(r) for r in new_ranges], "updated_at": int(time.time())})
        if not self._write_part_meta(meta_path, meta):
            back = [None] * len(ranges)
            for j, src in enumerate(sources):
                if src is not None:
                    back[src] = j
            self._apply_segment_layout(tmp, len(new_ranges), back)
            return ranges, existing
        new_existing = [existing[src] if src is not None else 0 for src in sources]
        return new_ranges, new_existing

    @staticmethod
    def _rebalance_shares(ranges, existing, incomplete, remaining, target):
        """按剩余字节比例把 target 个分段分给未完成分段（每段至少 1 个）。"""
        shares = {}
        for i in incomplete:
            rem = (ranges[i][1] - ranges[i][0] + 1) - existing[i]
            shares[i] = max(1, int(round(target * rem / float(remaining))))
        while sum(shares.values()) > target:
            i = max(shares, key=lambda k: shares[k])
            if shares[i] <= 1:
                break
            shares[i] -= 1
        while sum(shares.values()) < target:
            i = max(shares, key=lambda k: ((ranges[k][1] - ranges[k][0] + 1) - existing[k])
                                           / float(shares[k]))
            shares[i] += 1
        return shares

    def _apply_segment_layout(self, tmp, old_count, sources):
        """把旧分段文件按 sources（新下标 → 旧下标或 None）重排；失败回滚并返回 False。"""
        temps = {}
        try:
            for i in range(old_count):
                path = self._segment_path(tmp, i)
                if os.path.isfile(path):
                    temp = path + ".rebal"
                    os.replace(path, temp)
                    temps[i] = temp
        except OSError:
            for i, temp in temps.items():
                try:
                    os.replace(temp, self._segment_path(tmp, i))
                except OSError:
                    pass
            return False
        placed = {}
        try:
            for j, src in enumerate(sources):
                dst = self._segment_path(tmp, j)
                if src is not None and src in temps:
                    os.replace(temps[src], dst)
                    placed[j] = src
                    temps.pop(src, None)
                elif os.path.isfile(dst):
                    os.unlink(dst)
        except OSError:
            for j, src in placed.items():
                try:
                    os.replace(self._segment_path(tmp, j), self._segment_path(tmp, src) + ".rebal")
                    temps[src] = self._segment_path(tmp, src) + ".rebal"
                except OSError:
                    pass
            for i, temp in temps.items():
                try:
                    os.replace(temp, self._segment_path(tmp, i))
                except OSError:
                    pass
            return False
        for temp in temps.values():
            try:
                os.unlink(temp)
            except OSError:
                pass
        return True

    def _download_segmented(self, task, tmp, meta_path, plan, pause_ev, cancel_ev):
        """一个文件 N 个 Range 连接并发下载；断点、暂停、取消、哈希与合并都在这里闭环。"""
        total, ranges = plan
        task.total = total
        task._partial_path = os.path.abspath(tmp)
        existing = []
        for index, (start, end) in enumerate(ranges):
            expected = end - start + 1
            path = self._segment_path(tmp, index)
            try:
                size = os.path.getsize(path) if os.path.isfile(path) else 0
            except OSError:
                size = 0
            if size > expected:
                self._retire_segments(tmp)
                self._resume_restart(task, tmp, "分段临时文件比计划更大")
                return
            existing.append(size)
        ranges, existing = self._rebalance_segments(tmp, meta_path, total, ranges, existing)
        task.downloaded = sum(existing)
        task.progress = min(100.0, task.downloaded * 100.0 / total) if total else 0.0
        self._notify(task)

        stats_lock = threading.Lock()
        stats = {"at": time.time(), "bytes": task.downloaded}
        failures, flags = [], {"restart": False, "unsupported": False}

        def account(delta):
            now = time.time()
            self._note_tune_bytes(delta)
            with stats_lock:
                task.downloaded += delta
                should_notify = now - stats["at"] >= 0.5
                if should_notify:
                    task.speed = (task.downloaded - stats["bytes"]) / max(0.001, now - stats["at"])
                    stats["at"], stats["bytes"] = now, task.downloaded
                    if total:
                        task.progress = min(100.0, task.downloaded * 100.0 / total)
            if should_notify:
                self._notify(task)

        def run(index):
            start, end = ranges[index]
            expected = end - start + 1
            path = self._segment_path(tmp, index)
            have = existing[index]
            if have >= expected:
                return
            if not self._acquire_connection(pause_ev, cancel_ev):
                return
            try:
                try:
                    resp = self._open_download(task, self._headers_for(
                        task, {"Range": "bytes=%d-%d" % (start + have, end)}))
                except urllib.error.HTTPError as e:
                    wait_after = http_retry.retry_after(getattr(e, "headers", None))
                    if wait_after is not None:
                        task._retry_after = wait_after
                    if e.code == 416:
                        flags["restart"] = True
                        failures.append("HTTP 416：分段范围已失效")
                    else:
                        failures.append(self._http_error_message(task, e.code, e.reason))
                    return
                with resp:
                    if resp.status == 200:
                        flags["unsupported"] = True
                        failures.append("服务器未按分段范围返回（HTTP 200）")
                        return
                    if resp.status != 206:
                        failures.append("分段请求返回 HTTP %d" % resp.status)
                        return
                    match = re.match(r"bytes\s+(\d+)-(\d+)/(\d+)\s*$",
                                     str(resp.headers.get("Content-Range") or "").strip())
                    if not match or int(match.group(1)) != start + have:
                        flags["restart"] = True
                        failures.append("Content-Range 与分段起点不一致")
                        return
                    with open(path, "ab" if have else "wb") as f:
                        while have < expected:
                            if cancel_ev.is_set() or getattr(task, "_removed", False):
                                return
                            if pause_ev.is_set():
                                return
                            chunk = resp.read(min(CHUNK, expected - have))
                            if not chunk:
                                break
                            self._throttle(len(chunk), task)
                            f.write(chunk)
                            have += len(chunk)
                            account(len(chunk))
                if have < expected:
                    failures.append("分段连接提前结束（%d/%d 字节）" % (have, expected))
            except Exception as e:
                failures.append(str(e)[:160])
            finally:
                self._release_connection()

        threads = [threading.Thread(target=run, args=(index,), daemon=True)
                   for index in range(len(ranges))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        if cancel_ev.is_set() or getattr(task, "_removed", False):
            task.status = ST_CANCELED
            task.speed = 0.0
            self._notify(task)
            return
        if pause_ev.is_set():
            task.status = ST_PAUSED
            task.speed = 0.0
            self._notify(task)
            return
        if flags["unsupported"]:
            task._segment_disabled = True
            self._retire_segments(tmp)
            try:
                os.unlink(meta_path)
            except OSError:
                pass
            task.downloaded = 0
            task.total = 0
            task.progress = 0.0
            task.status = ST_ERROR
            task.error = (failures[0] if failures else "Range 无效") + "；改用单连接重试"
            self._notify(task)
            return
        if flags["restart"]:
            self._retire_segments(tmp)
            self._resume_restart(task, tmp, failures[0] if failures else "分段范围失效")
            return
        if failures:
            task.status = ST_ERROR
            task.speed = 0.0
            task.error = failures[0][:200]
            self._notify(task)
            return

        if task.expected_sha256:
            digest = hashlib.sha256()
            for index in range(len(ranges)):
                with open(self._segment_path(tmp, index), "rb") as f:
                    while True:
                        if cancel_ev.is_set() or getattr(task, "_removed", False):
                            task.status = ST_CANCELED
                            task.speed = 0.0
                            self._notify(task)
                            return
                        if pause_ev.is_set():
                            task.status = ST_PAUSED
                            task.speed = 0.0
                            self._notify(task)
                            return
                        block = f.read(CHUNK)
                        if not block:
                            break
                        digest.update(block)
            task.actual_sha256 = digest.hexdigest()
            task.verification_status = ("verified"
                                        if task.actual_sha256 == task.expected_sha256.strip().lower()
                                        else "mismatch")
            if task.verification_status == "mismatch":
                if not getattr(task, "_resume_restarted", False):
                    self._retire_segments(tmp)
                    self._resume_restart(task, tmp, "分段内容与期望 SHA256 不一致")
                else:
                    task.status = ST_ERROR
                    task.error = "SHA256 校验失败（分段临时文件已保留，未改名为最终文件）。"
                    self._notify(task)
                return

        try:
            with open(tmp, "wb") as out:
                for index in range(len(ranges)):
                    with open(self._segment_path(tmp, index), "rb") as f:
                        while True:
                            if cancel_ev.is_set() or getattr(task, "_removed", False):
                                task.status = ST_CANCELED
                                task.speed = 0.0
                                self._notify(task)
                                return
                            if pause_ev.is_set():
                                task.status = ST_PAUSED
                                task.speed = 0.0
                                self._notify(task)
                                return
                            block = f.read(CHUNK)
                            if not block:
                                break
                            out.write(block)
        except OSError as e:
            task.status = ST_ERROR
            task.error = "分段合并失败：%s" % str(e)[:160]
            self._notify(task)
            return
        try:
            merged_size = os.path.getsize(tmp)
        except OSError:
            merged_size = -1
        if merged_size != total:
            self._retire_segments(tmp)
            self._resume_restart(task, tmp, "分段合并后大小与远端不一致")
            return
        for path in self._segment_paths(tmp):
            try:
                os.unlink(path)
            except OSError:
                pass
        task.downloaded = total
        self._finish_promote(task, tmp, os.path.join(task.dest_dir, task.filename))

    def _download_once(self, task):
        """单次下载尝试（从 .part 断点续传；失败交给 _download_impl 的重试包装）。"""
        task.error = ""
        task._retry_after = None
        self._notify(task)
        dest = os.path.join(task.dest_dir, task.filename)
        if self._is_direct(task):
            dest = self._direct_dest(task)
        tmp = dest + ".part"
        os.makedirs(task.dest_dir, exist_ok=True)
        pause_ev = self._pause_events.get(task.id, threading.Event())
        cancel_ev = self._cancel_events.get(task.id, threading.Event())

        if cancel_ev.is_set() or getattr(task,'_removed',False):
            task.status=ST_CANCELED;task.speed=0;self._notify(task);return

        start_byte = 0
        meta_path = tmp + ".meta"
        url_fp = self._url_fingerprint(task.url)
        part_meta = self._read_part_meta(meta_path)
        if str(part_meta.get("mode") or "") == "seg":
            segments = self._segment_paths(tmp)
            plan = self._segment_plan(part_meta)
            if segments:
                try:
                    seg_size = sum(os.path.getsize(path) for path in segments)
                except OSError:
                    seg_size = 0
                problem = self._resume_problem(task, part_meta, seg_size, url_fp)
                if problem or plan is None:
                    self._retire_segments(tmp)
                    self._resume_restart(task, tmp, problem or "分段断点信息不完整")
                    return
                self._download_segmented(task, tmp, meta_path, plan, pause_ev, cancel_ev)
                return
            if not os.path.exists(tmp):
                try:
                    os.unlink(meta_path)
                except OSError:
                    pass
                part_meta = {}
        try:
            if not task.total and part_meta.get("total"):
                task.total = int(part_meta["total"])
        except (TypeError, ValueError):
            pass
        if os.path.exists(tmp):
            start_byte = os.path.getsize(tmp)
            problem = self._resume_problem(task, part_meta, start_byte, url_fp)
            if problem:
                self._resume_restart(task, tmp, problem)
                return
            task._partial_path = os.path.abspath(tmp)
        elif os.path.exists(meta_path):
            try:
                os.unlink(meta_path)       # 没有 .part 的孤儿 meta：清掉
            except OSError:
                pass
        task.downloaded = start_byte
        if start_byte and task.total and start_byte > task.total:
            self._resume_restart(task, tmp, "临时文件比远端总大小更大")
            return
        # 收尾被掐断（数据其实已收全：字节数 == Content-Length）→ 不发 416 请求，直接收尾。
        # 只有「完全相等」才算收全；偏大必须先重启，不能把未知内容当成品。
        if start_byte and task.total and start_byte == task.total:
            if task.expected_sha256:
                try:
                    h = hashlib.sha256()
                    with open(tmp, "rb") as f:
                        for b in iter(lambda: f.read(CHUNK), b""):
                            if cancel_ev.is_set():
                                task.status=ST_CANCELED;self._notify(task);return
                            if pause_ev.is_set():
                                task.status=ST_PAUSED;self._notify(task);return
                            h.update(b)
                    task.actual_sha256 = h.hexdigest()
                    task.verification_status = "verified" if task.actual_sha256 == task.expected_sha256.strip().lower() else "mismatch"
                    if task.verification_status == "mismatch":
                        if not getattr(task, "_resume_restarted", False):
                            self._resume_restart(task, tmp, "续传内容与期望 SHA256 不一致")
                        else:
                            task.status = ST_ERROR
                            task.error = ("SHA256 校验失败（文件完整保留在 %s；未改名为最终文件，未覆盖已有文件）。"
                                          % os.path.basename(tmp))
                            self._notify(task)
                        return
                except OSError:
                    pass
            else:
                # 没有期望 SHA：只有 meta 证明这份 .part 就是本次任务、大小也完全相等时才敢收尾。
                try:
                    meta_total = int(part_meta.get("total") or 0)
                except (TypeError, ValueError):
                    meta_total = 0
                if (not part_meta or str(part_meta.get("url_sha") or "") != url_fp
                        or meta_total != start_byte):
                    self._resume_restart(task, tmp, "临时文件缺少可验证的完成信息")
                    return
            if cancel_ev.is_set() or pause_ev.is_set():
                task.status=ST_CANCELED if cancel_ev.is_set() else ST_PAUSED;self._notify(task);return
            self._finish_promote(task, tmp, dest)
            return

        try:
            total_hint = int(task.total or 0)
        except (TypeError, ValueError):
            total_hint = 0
        seg_probe = (not start_byte and not getattr(task, "_segment_disabled", False)
                     and self._connections_per_file() >= 2
                     and (not total_hint or total_hint >= SEGMENT_MIN_BYTES))

        headers = self._headers_for(task)
        if start_byte:
            headers["Range"] = "bytes=%d-" % start_byte
        elif seg_probe:
            # 首个请求顺便探测分段能力：支持 Range 的服务器回 206 + 总大小，
            # 不支持的回 200，照常单连接下载——不额外多发一次探针请求。
            headers["Range"] = "bytes=0-"

        t0 = time.time()
        try:
            req = urllib.request.Request(task.url, headers=headers)
            opener = civitai_api.build_opener(
                self.cfg.get("proxy_address") if self.cfg.get("proxy_enabled") else None,
                self.cfg.get("ssl_verify", True),
            )
            with opener.open(req, timeout=self._configured_download_timeout()) as resp:
                # C 站限制（Early Access/付费/需登录）会把下载重定向到模型网页 → 提前失败；
                # 直链下载允许 HTML/JSON 文件本身，不做这项拦截。
                _ct = (resp.headers.get("Content-Type") or "").lower()
                if not self._is_direct(task) and ("text/html" in _ct or "application/json" in _ct):
                    task.status = ST_ERROR
                    if str((task.info or {}).get("source") or "") == "hf":
                        task.error = "暂不可下载（HuggingFace 返回了网页/JSON 而不是文件，可能需要登录或同意协议）"
                    else:
                        task.error = "暂不可下载（C 站限制 / Early Access，可能需购买或等待免费，可加入待办）"
                    self._notify(task)
                    return
                etag = str(resp.headers.get("ETag") or "")
                last_modified = str(resp.headers.get("Last-Modified") or "")
                if start_byte and part_meta:
                    bad = ""
                    if part_meta.get("etag") and etag and str(part_meta["etag"]) != etag:
                        bad = "远端 ETag 已变化"
                    elif (part_meta.get("last_modified") and last_modified
                          and str(part_meta["last_modified"]) != last_modified):
                        bad = "远端 Last-Modified 已变化"
                    elif resp.status == 206:
                        cr = str(resp.headers.get("Content-Range") or "")
                        try:
                            start_at = int(cr.split(" ", 1)[1].split("-", 1)[0])
                            if start_at != start_byte:
                                bad = "Content-Range 起点与本地断点不一致"
                        except (IndexError, ValueError):
                            pass
                    if bad:
                        try:
                            resp.close()
                        except Exception:
                            pass
                        self._resume_restart(task, tmp, bad)
                        return
                total = task.total or 0
                try:
                    total = int(resp.headers.get("Content-Length", 0)) + (start_byte if resp.status == 206 else 0)
                except Exception:
                    pass
                if resp.status == 206:
                    match = re.match(r"bytes\s+(\d+)-(\d+)/(\d+)\s*$",
                                     str(resp.headers.get("Content-Range") or "").strip())
                    if match and match.group(3) != "*":
                        total = int(match.group(3))
                # 服务器忽略 Range 返回 200：从头下载
                if resp.status != 206 and start_byte:
                    start_byte = 0
                    task.downloaded = 0
                task.total = total
                if seg_probe and resp.status == 206 and total >= SEGMENT_MIN_BYTES:
                    count = min(SEGMENT_MAX_CONNECTIONS, self._connections_per_file(),
                                max(1, total // SEGMENT_MIN_BYTES))
                    if count >= 2:
                        base = total // count
                        ranges, cursor = [], 0
                        for index in range(count):
                            end = total - 1 if index == count - 1 else cursor + base - 1
                            ranges.append([cursor, end])
                            cursor = end + 1
                        self._write_part_meta(meta_path, {
                            "v": 2, "mode": "seg", "url_sha": url_fp,
                            "expected_sha256": str(task.expected_sha256 or "").strip().lower(),
                            "total": total, "ranges": ranges, "etag": etag,
                            "last_modified": last_modified, "updated_at": int(time.time()),
                        })
                        try:
                            resp.close()
                        except Exception:
                            pass
                        self._download_segmented(task, tmp, meta_path, (total, ranges),
                                                 pause_ev, cancel_ev)
                        return
                # 身份信息随 .part 落盘：下次续传前先比对 URL 指纹/期望 SHA/总大小/ETag。
                self._write_part_meta(meta_path, {
                    "v": 1, "url_sha": url_fp,
                    "expected_sha256": str(task.expected_sha256 or "").strip().lower(),
                    "total": total, "etag": etag, "last_modified": last_modified,
                    "updated_at": int(time.time()),
                })
                mode = "ab" if (resp.status == 206 and start_byte) else "wb"
                with open(tmp, mode) as f:
                    task._partial_path = os.path.abspath(tmp)
                    last = time.time()
                    last_bytes = start_byte
                    while True:
                        if cancel_ev.is_set():
                            task.status = ST_CANCELED
                            self._notify(task)
                            return
                        if pause_ev.is_set():
                            task.status = ST_PAUSED
                            self._notify(task)
                            return
                        chunk = resp.read(CHUNK)
                        if not chunk:
                            break
                        self._throttle(len(chunk), task)
                        f.write(chunk)
                        task.downloaded += len(chunk)
                        self._note_tune_bytes(len(chunk))
                        now = time.time()
                        if now - last >= 0.5:
                            task.speed = (task.downloaded - last_bytes) / (now - last)
                            last, last_bytes = now, task.downloaded
                        if total:
                            task.progress = min(100.0, task.downloaded * 100.0 / total)
                        self._notify(task)
                # 静默断流检测：有 Content-Length 但实际字节数不足 = 连接被掐断（不是下载完成）
                # ——不补这一刀的话，截断文件会被当作「下载完成」直接去校验，报「SHA256 校验失败」且不重试
                if total and task.downloaded < total:
                    raise IOError("连接提前结束（%d / %d 字节），网络中断"
                                  % (task.downloaded, total))
            # 下载完成：校验哈希（期间响应暂停/取消）
            if task.expected_sha256:
                h = hashlib.sha256()
                with open(tmp, "rb") as f:
                    while True:
                        if cancel_ev.is_set():
                            task.status = ST_CANCELED
                            self._notify(task)
                            return
                        if pause_ev.is_set():
                            task.status = ST_PAUSED
                            self._notify(task)
                            return
                        b = f.read(CHUNK)
                        if not b:
                            break
                        h.update(b)
                task.actual_sha256 = h.hexdigest()
                task.verification_status = "verified" if task.actual_sha256 == task.expected_sha256.strip().lower() else "mismatch"
                if task.verification_status == "mismatch":
                    if start_byte and not getattr(task, "_resume_restarted", False):
                        # 续传拼出来的内容不对：保留旧 .part 留档，整单自动从 0 再来一次。
                        self._resume_restart(task, tmp, "续传内容与期望 SHA256 不一致")
                    else:
                        # 全新下载或已经重启过：保留 .part 供排查，但绝不改名为最终文件、绝不覆盖旧文件。
                        task.status = ST_ERROR
                        task.error = ("SHA256 校验失败（文件完整保留在 %s；未改名为最终文件，未覆盖已有文件）。"
                                      "可能为 C 站哈希不匹配或下载不完整。" % os.path.basename(tmp))
                        self._notify(task)
                    return
            self._finish_promote(task, tmp, dest)
        except urllib.error.HTTPError as e:
            task._retry_after = http_retry.retry_after(getattr(e, "headers", None))
            if e.code == 416 and os.path.exists(tmp) and not getattr(task, "_resume_restarted", False):
                self._resume_restart(task, tmp, "服务端拒绝断点范围（HTTP 416）")
            else:
                task.status = ST_ERROR
                task.error = self._http_error_message(task, e.code, e.reason)
        except Exception as e:
            task.status = ST_ERROR
            task.error = str(e)[:200]
        finally:
            self._notify(task)
