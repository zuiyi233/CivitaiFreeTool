# -*- coding: utf-8 -*-
"""社区 Gallery 共享归档管线（桌面端与远端采集节点共用）。

职责：抓取元数据 → 逐条去重/下载/降级/魔数校验 → 记录去重索引 → 原子写 manifest。
本模块只依赖标准库和 Gallery 纯逻辑模块，不引入 webui/gui/config；桌面端通过
`webui.Api._gallery_archive_run` 注入索引与下载助手，保持既有行为与测试兼容。
"""
import concurrent.futures
import json
import os
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.request

import civitai_api
import gallery_archive
import gallery_download
import http_retry
import image_gallery

TOTAL_BUDGET_S = 3600
DEFAULT_DOWNLOAD_WORKERS = 24
DEFAULT_DOWNLOAD_CONNECTIONS = 64
DEFAULT_META_WORKERS = 4
DEFAULT_DISPLAY_WIDTH = 1440
DEFAULT_DISPLAY_QUALITY = 80


# ---------------------------------------------------------------- 配置与路径守卫

def _clamped_int(cfg, key, default, low, high):
    raw = (cfg or {}).get(key, default)
    if raw in (None, ""):
        raw = default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError, OverflowError):
        value = default
    return max(low, min(high, value))


def download_workers(cfg):
    return _clamped_int(cfg, "gallery_download_workers", DEFAULT_DOWNLOAD_WORKERS, 1, 64)


def download_connections(cfg):
    return _clamped_int(cfg, "gallery_download_connections", DEFAULT_DOWNLOAD_CONNECTIONS, 4, 128)


def meta_workers(cfg):
    return _clamped_int(cfg, "gallery_meta_workers", DEFAULT_META_WORKERS, 1, 8)


def display_tier(cfg):
    width = _clamped_int(cfg, "gallery_display_width", DEFAULT_DISPLAY_WIDTH, 256, 4096)
    quality = _clamped_int(cfg, "gallery_display_quality", DEFAULT_DISPLAY_QUALITY, 40, 100)
    return width, quality


def site_base(cfg):
    raw = str((cfg or {}).get("site_domain") or "civitai.red").strip().strip("/")
    return raw if "://" in raw else "https://" + raw


def image_cap_bytes(cfg):
    return image_gallery.static_limit_bytes(cfg or {})


def video_cap_bytes(cfg):
    return image_gallery.video_limit_bytes(cfg or {})


def _is_reparse_path(path):
    return image_gallery.is_reparse_path(path)


def _fill_root_writable(folder):
    """目录必须存在可写，且自身不能是链接/Windows 重解析点。"""
    try:
        raw = str(folder or "").strip()
        if not raw:
            return False
        path = os.path.abspath(raw)
        if _is_reparse_path(path) or os.path.islink(path):
            return False
        return os.path.isdir(path) and os.access(path, os.W_OK)
    except (OSError, ValueError):
        return False


def _fill_free_space_ok(probe_dir, cfg, kind):
    cap = video_cap_bytes(cfg) if kind == "video" else image_cap_bytes(cfg)
    reserve = min(cap, 128 * 1024 * 1024) + 32 * 1024 * 1024
    try:
        free = shutil.disk_usage(probe_dir).free
    except (OSError, ValueError):
        return False, "无法确认磁盘剩余空间，已跳过补帧"
    if free < reserve:
        return False, "磁盘剩余约 %dMB，低于本次补帧需要的 %dMB，已跳过" % (
            free // (1024 * 1024), reserve // (1024 * 1024))
    return True, ""


def _save_json_atomic(path, value):
    """同目录唯一临时文件 + fsync + os.replace，避免半个 JSON 落盘。"""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=directory,
                prefix=os.path.basename(path) + ".", suffix=".tmp", delete=False) as fh:
            tmp = fh.name
            json.dump(value, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        tmp = None
        return True
    except OSError:
        return False
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _cleanup_entry_temps(target_dir, entries):
    """取消/收尾时清理本轮条目的 .tmp 与 .tmp.segN（不碰模型权重与已完成媒体）。"""
    for entry in entries or []:
        name = str(entry.get("file") or "")
        if not name:
            continue
        dest = os.path.join(target_dir, name)
        candidates = [dest + ".tmp"]
        try:
            prefix = name + ".tmp.seg"
            for fn in os.listdir(target_dir):
                if fn.startswith(prefix):
                    candidates.append(os.path.join(target_dir, fn))
        except OSError:
            pass
        for path in candidates:
            try:
                if os.path.lexists(path) and not os.path.isdir(path):
                    os.unlink(path)
            except OSError:
                pass


# ---------------------------------------------------------------- 单流下载助手（从 webui 抽离）

def _is_image_bytes(data):
    """PNG/JPEG/WebP/GIF/BMP 及 TIFF 头，挡住把 HTML/MP4 当图片落盘。"""
    return (data.startswith(b"\x89PNG") or data.startswith(b"\xff\xd8")
            or data.startswith(b"RIFF") or data.startswith(b"GIF8")
            or data.startswith(b"II*\x00"))


def _sleep_cancelable(seconds, cancel):
    end = time.monotonic() + max(0.0, float(seconds or 0))
    while time.monotonic() < end:
        if cancel is not None and cancel.is_set():
            return False
        time.sleep(min(0.1, max(0.01, end - time.monotonic())))
    return True


def _open_with_retry(opener, request, timeout, deadline=None, cancel=None, attempts=3):
    """流式下载的开头请求：429/408/5xx/网络错误指数退避，尊重 Retry-After；401/403/404 不重试。"""
    attempts = max(1, int(attempts or 1))
    last = None
    for attempt in range(attempts):
        if cancel is not None and cancel.is_set():
            raise InterruptedError("canceled")
        if deadline is not None and time.monotonic() > deadline:
            raise TimeoutError("deadline exceeded")
        try:
            return opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            last = exc
            if not http_retry.retryable(exc.code) or attempt >= attempts - 1:
                raise
            wait = http_retry.retry_after(getattr(exc, "headers", None))
            if not _sleep_cancelable(http_retry.delay(attempt, wait, base=0.5, cap=30.0), cancel):
                raise InterruptedError("canceled")
        except Exception as exc:
            last = exc
            if not http_retry.retryable(error=str(exc)) or attempt >= attempts - 1:
                raise
            if not _sleep_cancelable(http_retry.delay(attempt, None, base=0.5, cap=30.0), cancel):
                raise InterruptedError("canceled")
    if last is not None:
        raise last
    raise RuntimeError("open_with_retry: empty attempts")


def download_image_limited(url, dest, timeout=60, proxy=None, verify=True, max_bytes=None,
                           deadline=None, meta=None, cancel=None):
    """单流下载图片：.tmp 独占创建 + 体积/魔数校验 + 原子替换；meta 回写失败原因。"""
    if max_bytes is None:
        max_bytes = image_cap_bytes(None)

    def note(reason, **kw):
        if meta is not None:
            meta.clear()
            meta.update({"reason": reason})
            meta.update(kw)

    tmp = dest + ".tmp"
    created = False
    try:
        request = urllib.request.Request(url, headers={
            "User-Agent": gallery_download.UA,
            "Referer": "https://civitai.com/",
        })
        opener = civitai_api.build_opener(proxy, verify)
        got = 0
        resp = _open_with_retry(opener, request, timeout, deadline=deadline, cancel=cancel)
        with resp:
            try:
                length = int(resp.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                length = 0
            if length > max_bytes:
                note("too_large", size=length, limit=max_bytes, retryable=False)
                return False
            fd = image_gallery.open_exclusive_tmp(tmp)
            created = True
            with os.fdopen(fd, "wb") as fh:
                while True:
                    if deadline is not None and time.monotonic() > deadline:
                        raise TimeoutError("image download deadline exceeded")
                    if cancel is not None and cancel.is_set():
                        raise InterruptedError("image download canceled")
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    got += len(chunk)
                    if got > max_bytes:
                        note("too_large", size=got, limit=max_bytes, retryable=False)
                        raise ValueError("image too large")
                    fh.write(chunk)
        if got < 100:
            os.unlink(tmp)
            note("too_small", size=got, retryable=False)
            return False
        with open(tmp, "rb") as fh:
            head = fh.read(32)
        if not _is_image_bytes(head):
            os.unlink(tmp)
            note("not_image", retryable=False)
            return False
        os.replace(tmp, dest)
        note("")
        return True
    except Exception as exc:
        if created:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        if meta is None or not meta.get("reason"):
            if isinstance(exc, TimeoutError):
                note("deadline", error=type(exc).__name__, retryable=False)
            elif isinstance(exc, urllib.error.HTTPError):
                note("error", status=exc.code, error=type(exc).__name__, retryable=False)
            else:
                note("error", error=type(exc).__name__, retryable=False)
        return False


def download_video_limited(url, dest, timeout=180, proxy=None, verify=True,
                           max_bytes=100 * 1024 * 1024, deadline=None, progress=None, cancel=None):
    """单流回退视频下载：.tmp 独占创建 + 上限/下限 + 原子替换。"""
    tmp = dest + ".tmp"
    created = False
    try:
        request = urllib.request.Request(url, headers={
            "User-Agent": gallery_download.UA,
            "Referer": "https://civitai.com/",
        })
        opener = civitai_api.build_opener(proxy, verify)
        got = 0
        resp = _open_with_retry(opener, request, timeout, deadline=deadline, cancel=cancel)
        with resp:
            try:
                length = int(resp.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                length = 0
            if length > max_bytes:
                raise ValueError("video too large")
            fd = image_gallery.open_exclusive_tmp(tmp)
            created = True
            with os.fdopen(fd, "wb") as fh:
                while True:
                    if deadline is not None and time.monotonic() > deadline:
                        raise TimeoutError("video download deadline exceeded")
                    if cancel is not None and cancel.is_set():
                        raise InterruptedError("video download canceled")
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    got += len(chunk)
                    if got > max_bytes:
                        raise ValueError("video too large")
                    fh.write(chunk)
                    if progress is not None:
                        try:
                            progress(got)
                        except Exception:
                            pass
        if got < 1024:
            os.unlink(tmp)
            return False
        os.replace(tmp, dest)
        return True
    except Exception:
        if created:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return False


def _image_display_fallback(url, cfg):
    try:
        width, quality = display_tier(cfg)
        return image_gallery.display_url(url, width, quality, None) or ""
    except Exception:
        return ""


def _image_download_note(meta, cfg, deadline_note="超出单帧时限，下次打开继续"):
    reason = (meta or {}).get("reason")
    if reason == "too_large":
        try:
            limit = int((meta or {}).get("limit") or image_cap_bytes(cfg))
        except (TypeError, ValueError):
            limit = image_cap_bytes(cfg)
        return "原图超过单张上限 %dMB" % max(1, limit // (1024 * 1024))
    if reason == "deadline":
        return deadline_note
    if reason == "not_image":
        return "返回内容不是图片"
    if reason == "too_small":
        return "返回内容过小，未落盘"
    return "网络或读取失败"


# ---------------------------------------------------------------- 主流程

def _build_entries(items, target_dir, trunk):
    entries = []
    for item in items or []:
        try:
            idx = int(item.get("index") or (len(entries) + 1))
        except (TypeError, ValueError):
            idx = len(entries) + 1
        dest = os.path.join(target_dir,
                            gallery_archive.gallery_filename(trunk, idx, item.get("ext")))
        entry = dict(item)
        entry["file"] = os.path.basename(dest)
        entry["status"] = "pending"
        entry["error"] = ""
        entries.append(entry)
    return entries


def _write_archive_manifest(target_dir, manifest_path, manifest, entries, cancel):
    """写 manifest；取消时不写并清理本轮临时文件。返回 (wrote, cancelled)。"""
    if cancel is not None and cancel.is_set():
        _cleanup_entry_temps(target_dir, entries)
        return False, True
    wrote = _save_json_atomic(manifest_path, manifest)
    if cancel is not None and cancel.is_set():
        if wrote:
            try:
                os.unlink(manifest_path)
            except OSError:
                pass
        _cleanup_entry_temps(target_dir, entries)
        return wrote, True
    return wrote, False


class _ArchiveJob:
    """单模型归档的条目下载执行器（run_archive 内部使用）。"""

    def __init__(self, cfg, target_dir, trunk, *, index, index_lock, dirty, fetcher, opener,
                 proxy, verify, cancel, deadline, budget, helper_download_image,
                 helper_download_video, safe_text):
        self.cfg = cfg
        self.target_dir = target_dir
        self.trunk = trunk
        self.index = index
        self.index_lock = index_lock
        self.dirty = dirty
        self.fetcher = fetcher
        self.opener = opener
        self.proxy = proxy
        self.verify = verify
        self.cancel = cancel
        self.deadline = deadline
        self.budget = budget
        self.helper_download_image = helper_download_image
        self.helper_download_video = helper_download_video
        self.safe_text = safe_text

    def record(self, entry, dest):
        try:
            size = os.path.getsize(dest)
        except OSError:
            size = 0
        if size <= 0:
            return
        with self.index_lock:
            gallery_archive.index_record(self.index, entry, dest, size)
        self.dirty[0] = True

    @staticmethod
    def link_existing(src, dst):
        try:
            os.link(src, dst)
            return True
        except OSError:
            pass
        try:
            shutil.copy2(src, dst)
            return True
        except OSError:
            return False

    @staticmethod
    def drop_tmp(dest):
        try:
            if os.path.lexists(dest + ".tmp") and not os.path.isdir(dest + ".tmp"):
                os.unlink(dest + ".tmp")
        except OSError:
            pass

    @staticmethod
    def drop_file(path):
        try:
            os.unlink(path)
        except OSError:
            pass

    @staticmethod
    def image_file_ok(path):
        try:
            with open(path, "rb") as fh:
                return _is_image_bytes(fh.read(32))
        except OSError:
            return False

    def _download_video(self, entry, dest, left):
        cap = video_cap_bytes(self.cfg)
        res = self.fetcher.fetch(
            self.opener, entry["url"], dest,
            headers={"User-Agent": gallery_download.UA, "Referer": "https://civitai.com/"},
            max_bytes=cap, deadline=self.deadline, cancel=self.cancel,
            size_hint=int(entry.get("size") or 0),
            fallback=lambda: self.helper_download_video(
                entry["url"], dest, timeout=min(30, max(5, int(left))),
                proxy=self.proxy, verify=self.verify, max_bytes=cap,
                deadline=self.deadline, cancel=self.cancel))
        if res.get("ok"):
            self.record(entry, dest)
            return "downloaded", ""
        if res.get("reason") == "canceled":
            return "skipped", "已取消"
        if res.get("reason") == "too_large":
            return "failed", ("视频超过单条上限 %dMB" % max(1, cap // (1024 * 1024)))
        detail = str(res.get("error") or "").strip()[:80]
        return "failed", ("视频下载失败：%s" % detail) if detail else "视频下载失败"

    def _fetch_image_single(self, url, dest, timeout, meta, img_cap):
        ok = self.helper_download_image(
            url, dest, timeout=timeout, proxy=self.proxy, verify=self.verify,
            max_bytes=img_cap, deadline=self.deadline, meta=meta, cancel=self.cancel)
        if ok or (self.cancel is not None and self.cancel.is_set()):
            return ok
        if (meta.get("reason") or "error") != "error":
            return ok
        if meta.get("retryable") is False:
            return ok
        if self.deadline is not None and time.monotonic() > self.deadline - 3:
            return ok
        if not _sleep_cancelable(0.6, self.cancel):
            return False
        if self.cancel is not None and self.cancel.is_set():
            return False
        return self.helper_download_image(
            url, dest, timeout=timeout, proxy=self.proxy, verify=self.verify,
            max_bytes=img_cap, deadline=self.deadline, meta=meta, cancel=self.cancel)

    def _fetch_image(self, url, dest, size_hint, left):
        meta = {}
        img_cap = image_cap_bytes(self.cfg)
        timeout = min(20, max(5, int(left)))
        res = self.fetcher.fetch(
            self.opener, url, dest,
            headers={"User-Agent": gallery_download.UA, "Referer": "https://civitai.com/"},
            max_bytes=img_cap, deadline=self.deadline, cancel=self.cancel, size_hint=size_hint,
            fallback=lambda: self._fetch_image_single(url, dest, timeout, meta, img_cap))
        return res, meta

    def _download_image(self, entry, dest, left):
        res, meta = self._fetch_image(entry["url"], dest, int(entry.get("size") or 0), left)
        if res.get("ok"):
            if int(res.get("segments") or 1) > 1 and not self.image_file_ok(dest):
                self.drop_file(dest)
                return "failed", "分段下载内容不是图片（已丢弃）"
            self.record(entry, dest)
            return "downloaded", ""
        if res.get("reason") == "canceled":
            return "skipped", "已取消"
        if res.get("reason") == "too_large" or meta.get("reason") == "too_large":
            tier_url = _image_display_fallback(entry["url"], self.cfg)
            if tier_url and tier_url != entry["url"]:
                res2, _meta2 = self._fetch_image(tier_url, dest, 0, left)
                if res2.get("ok"):
                    if int(res2.get("segments") or 1) > 1 and not self.image_file_ok(dest):
                        self.drop_file(dest)
                        return "failed", "显示档内容不是图片（已丢弃）"
                    self.record(entry, dest)
                    return "downscaled", ""
                if res2.get("reason") == "canceled":
                    return "skipped", "已取消"
                return "failed", "原图超过体积上限，显示档也没取到"
            return "failed", "原图超过体积上限，且无法改用显示档"
        return "failed", _image_download_note(meta, self.cfg)

    def process(self, entry, dest):
        if self.cancel is not None and self.cancel.is_set():
            return "skipped", "已取消"
        if os.path.isfile(dest) and os.path.getsize(dest) > 0:
            self.record(entry, dest)
            self.drop_tmp(dest)
            return "exists", ""
        if _is_reparse_path(dest) or os.path.islink(dest):
            return "skipped", "落点是指向别处的链接，未跟随"
        left = self.deadline - time.monotonic()
        if left <= 1:
            return "timeout", "超出总时限 %ds，未下载" % int(self.budget)
        kind = entry.get("type") or "image"
        enough, note = _fill_free_space_ok(self.target_dir, self.cfg,
                                           "video" if kind == "video" else "image")
        if not enough:
            return "skipped", note
        with self.index_lock:
            hit = gallery_archive.index_lookup(self.index, entry)
        if hit:
            src = str(hit.get("path") or "")
            if src and os.path.normcase(os.path.abspath(src)) != os.path.normcase(os.path.abspath(dest)):
                if self.link_existing(src, dest):
                    self.record(entry, dest)
                    self.drop_tmp(dest)
                    return "duplicate", ""
        if kind == "video":
            return self._download_video(entry, dest, left)
        return self._download_image(entry, dest, left)

    def run(self, entries, progress=None):
        workers = download_workers(self.cfg)
        total_items = len(entries)
        done_items = 0

        def report(entry):
            nonlocal done_items
            done_items += 1
            if progress is not None:
                try:
                    progress(done_items, total_items, entry.get("file") or "")
                except Exception:
                    pass

        if total_items and workers > 1:
            with concurrent.futures.ThreadPoolExecutor(
                    max_workers=min(workers, total_items),
                    thread_name_prefix="cft-gallery") as pool:
                pending = {pool.submit(self.process, entry,
                                       os.path.join(self.target_dir, entry["file"])): entry
                           for entry in entries}
                for fut in concurrent.futures.as_completed(pending):
                    entry = pending[fut]
                    try:
                        entry["status"], entry["error"] = fut.result()
                    except Exception as exc:
                        entry["status"], entry["error"] = "failed", self.safe_text(exc)[:120]
                    report(entry)
        else:
            for entry in entries:
                try:
                    entry["status"], entry["error"] = self.process(
                        entry, os.path.join(self.target_dir, entry["file"]))
                except Exception as exc:
                    entry["status"], entry["error"] = "failed", self.safe_text(exc)[:120]
                report(entry)


def run_archive(cfg, target_dir, trunk, model_id, version_id,
                progress=None, cancel=None, log=None, *,
                index=None, index_lock=None, index_path=None,
                client_factory=None, download_image=None, download_video=None,
                fetcher=None, total_budget_s=None):
    """归档单个模型的社区 Gallery，返回统计字典。

    额外 keyword-only 参数供桌面端/服务器注入共享索引、客户端工厂与测试钩子；
    未提供时使用模块内默认实现。取消时不写 manifest，并清理本轮 .tmp/.tmp.segN。
    """
    cfg = cfg if isinstance(cfg, dict) else {}
    api_key = str(cfg.get("api_key") or "").strip()
    stats = {"total": 0, "downloaded": 0, "exists": 0, "failed": 0, "skipped": 0,
             "downscaled": 0, "duplicate": 0, "authors": 0, "msg": ""}

    def safe_text(message):
        text = str(message or "")
        if api_key and api_key in text:
            text = text.replace(api_key, "***")
        return text

    def emit(message):
        text = safe_text(message)
        if log is not None:
            try:
                log(text)
            except Exception:
                pass

    target_dir = os.path.abspath(str(target_dir or ""))
    if not _fill_root_writable(target_dir):
        stats["msg"] = "模型目录不可写，或是指向别处的链接，已跳过社区 Gallery"
        emit("%s: %s" % (stats["msg"], target_dir))
        return stats
    trunk = str(trunk or "")
    if not trunk or os.path.basename(trunk) != trunk or trunk in (".", ".."):
        stats["msg"] = "Gallery 主干名无效，已跳过"
        emit("%s: %r" % (stats["msg"], trunk))
        return stats
    manifest_path = os.path.join(target_dir, trunk + gallery_archive.MANIFEST_SUFFIX)
    if _is_reparse_path(manifest_path) or os.path.islink(manifest_path):
        stats["msg"] = "Gallery 清单目标是符号链接/junction，已拒绝写入"
        emit("%s: %s" % (stats["msg"], manifest_path))
        return stats
    if cancel is not None and cancel.is_set():
        stats["msg"] = "已取消（本轮未写清单，下次补抓从缺失条目继续）"
        return stats

    top_authors = _clamped_int(cfg, "gallery_top_authors", 20, 1, 100)
    per_author = _clamped_int(cfg, "gallery_per_author", 10, 1, 50)
    include_videos = cfg.get("gallery_include_videos", True) is not False
    browsing_level = (gallery_archive.BROWSING_LEVEL_ALL
                      if cfg.get("gallery_nsfw_all", True) is not False else 3)
    proxy = cfg.get("proxy_address") if cfg.get("proxy_enabled") else None
    verify = cfg.get("ssl_verify", True)
    site = site_base(cfg)

    def new_client():
        if client_factory is not None:
            return client_factory()
        return civitai_api.CivitaiAPI(api_key, 20, proxy, verify, site_base=site)

    try:
        client = new_client()
        gallery = gallery_archive.fetch_gallery(
            client, model_id, version_id, top_authors=top_authors, per_author=per_author,
            browsing_level=browsing_level, include_videos=include_videos, site_base=site,
            client_factory=new_client, author_workers=meta_workers(cfg))
    except Exception as exc:
        emit("抓取社区 Gallery 失败（已跳过，不影响下载）: %s" % exc)
        stats["msg"] = safe_text("抓取社区 Gallery 失败：%s" % str(exc)[:120])
        return stats
    stats["authors"] = len(gallery.get("authors") or [])
    stats["total"] = len(gallery.get("items") or [])
    if gallery.get("status") != "ok":
        emit("社区 Gallery 接口（%s，模型ID %s）：status=%s，原因: %s"
             % (gallery_archive.PROCEDURE, model_id, gallery.get("status"),
                gallery.get("error") or "接口无错误详情"))
        stats["msg"] = safe_text("社区 Gallery 接口未返回数据（%s）" % (gallery.get("status") or "error"))
        return stats

    started = time.monotonic()
    budget = float(total_budget_s if total_budget_s is not None else TOTAL_BUDGET_S)
    deadline = started + max(1.0, budget)
    entries = _build_entries(gallery.get("items") or [], target_dir, trunk)

    lock = index_lock if index_lock is not None else threading.RLock()
    idx_path = index_path if index_path is not None else cfg.get("gallery_index_path")
    if index is None:
        index = gallery_archive.load_index(idx_path) if idx_path else gallery_archive.new_index()
    dirty = [False]
    job = _ArchiveJob(
        cfg, target_dir, trunk,
        index=index, index_lock=lock, dirty=dirty,
        fetcher=fetcher or gallery_download.get_fetcher(download_connections(cfg)),
        opener=civitai_api.build_opener(proxy, verify),
        proxy=proxy, verify=verify, cancel=cancel, deadline=deadline, budget=budget,
        helper_download_image=download_image or download_image_limited,
        helper_download_video=download_video or download_video_limited,
        safe_text=safe_text)
    job.run(entries, progress)

    for entry in entries:
        status = entry.get("status")
        if status in ("downloaded", "downscaled", "exists", "duplicate"):
            stats[status] += 1
        elif status in ("skipped", "timeout"):
            stats["skipped"] += 1
        else:
            stats["failed"] += 1

    if dirty[0] and idx_path:
        with lock:
            gallery_archive.save_index(idx_path, index)
    if cancel is not None and cancel.is_set():
        _cleanup_entry_temps(target_dir, entries)
        stats["msg"] = "已取消（本轮未写清单，下次补抓从缺失条目继续）"
        return stats

    manifest = gallery_archive.build_manifest(
        model_id, version_id, authors=gallery.get("authors") or [], items=entries,
        top_authors=top_authors, per_author=per_author, browsing_level=browsing_level,
        include_videos=include_videos, status="ok", error=gallery.get("error") or "",
        source="civitai", site_base=site)
    wrote, cancelled = _write_archive_manifest(target_dir, manifest_path, manifest, entries, cancel)
    if not wrote and not cancelled:
        emit("Gallery 清单写入失败（不影响下载）: %s" % manifest_path)
    if cancelled:
        stats["msg"] = "已取消（本轮未写清单，下次补抓从缺失条目继续）"
        return stats
    if stats["failed"]:
        emit("社区 Gallery 归档（模型ID %s）：%d 条失败 / %d 条成功 / "
             "%d 条去重 / %d 条已存在 / %d 条跳过"
             % (model_id, stats["failed"], stats["downloaded"], stats["duplicate"],
                stats["exists"], stats["skipped"]))
    stats["msg"] = safe_text(
        "社区 Gallery：%d 位作者，%d 条（新落 %d，去重 %d，显示档 %d，已有 %d，跳过 %d，失败 %d）"
        % (stats["authors"], stats["total"], stats["downloaded"], stats["duplicate"],
           stats["downscaled"], stats["exists"], stats["skipped"], stats["failed"]))
    return stats
