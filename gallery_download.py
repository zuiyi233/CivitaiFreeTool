# -*- coding: utf-8 -*-
"""社区 Gallery 的高并发分段下载（IDM 风格：单文件多 Range 连接 + 全局连接预算）。

与 downloader.py 的分段下载同一套思路（探测大小 → 按段 Range 并发 → 合并 → 原子替换），
但不绑下载任务对象，供 webui.Api._gallery_archive_run 复用。

C 站抓取规范：
- 只对 image.civitai.com 的静态文件发 Range 请求；元数据（tRPC）仍单线程 + 模型间隔；
- 全局连接预算由 config.gallery_download_connections（默认 64，4–128）控制，
  进程内所有 Gallery 归档共享同一个信号量；
- 429/503/SSL 断流按指数退避重试（尊重 Retry-After），单段失败不拖垮其它段；
- 每个文件结束即清理分段临时文件；取消事件触发时尽快停止。
"""
import math
import os
import re
import threading
import time
import urllib.error
import urllib.request

import http_retry

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) CivitaiFreeTool/1.4"
CHUNK = 256 * 1024
READ_CHUNK = 64 * 1024
POLL_TIMEOUT = 0.5
DEFAULT_BUDGET = 64
DEFAULT_SEGMENT_MIN = 2 * 1024 * 1024
DEFAULT_MAX_SEGMENTS = 16
DEFAULT_TIMEOUT = 15.0
DEFAULT_RETRIES = 3
MAX_STALL_RECONNECTS = 20
STALL_RECONNECT_DELAY = 0.05
RETRY_STATUS = (408, 425, 429, 500, 502, 503, 504)


def _retry_after(headers):
    wait = http_retry.retry_after(headers)
    if wait is None:
        return None
    return max(0.0, min(30.0, wait))


def _is_stall_error(exc):
    """轮询超时会让 socket 读对象失效（后续读抛 OSError / SSLWantReadError），统一当作可续传断流。"""
    if isinstance(exc, TimeoutError):
        return True
    if isinstance(exc, OSError):
        text = str(exc).lower()
        return "timed out" in text or "did not complete" in text
    return False


def _content_range_start(value):
    m = re.match(r"bytes\s+(\d+)-(\d+)/(\d+)\s*$", str(value or "").strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


class SegmentedFetcher(object):
    """共享连接预算的分段下载器。所有 Gallery 归档共用一个实例（按预算值缓存）。"""

    def __init__(self, budget=DEFAULT_BUDGET, timeout=DEFAULT_TIMEOUT,
                 retries=DEFAULT_RETRIES, segment_min=DEFAULT_SEGMENT_MIN,
                 max_segments=DEFAULT_MAX_SEGMENTS):
        self.budget = max(1, int(budget or DEFAULT_BUDGET))
        self.timeout = float(timeout)
        self.retries = max(0, int(retries))
        self.segment_min = max(1024 * 1024, int(segment_min))
        self.max_segments = max(1, int(max_segments))
        self._sem = threading.BoundedSemaphore(self.budget)

    def slot(self):
        """单连接下载（图片/回退路径）也占用全局预算。"""
        return self._sem

    @staticmethod
    def _sleep(seconds, cancel):
        end = time.monotonic() + max(0.0, seconds)
        while time.monotonic() < end:
            if cancel is not None and cancel.is_set():
                return
            time.sleep(min(0.1, max(0.01, end - time.monotonic())))

    def _acquire(self, cancel):
        while True:
            if cancel is not None and cancel.is_set():
                return False
            if self._sem.acquire(timeout=0.2):
                return True

    @staticmethod
    def _set_poll_timeout(resp):
        """把读阶段的 socket 超时压到 POLL_TIMEOUT，让取消/超时每 0.5s 可感知。"""
        sock = getattr(getattr(resp, "fp", None), "raw", None)
        sock = getattr(sock, "_sock", None)
        if sock is not None:
            try:
                sock.settimeout(POLL_TIMEOUT)
            except OSError:
                pass

    def _probe(self, opener, url, headers, cancel):
        info = {"ok": False, "size": 0, "accept_ranges": False}
        if not self._acquire(cancel):
            return info
        try:
            req = urllib.request.Request(url, headers=headers, method="HEAD")
            try:
                resp = opener.open(req, timeout=self.timeout)
            except urllib.error.HTTPError as exc:
                if exc.code not in (403, 405, 501):
                    raise
                req = urllib.request.Request(url, headers={**headers, "Range": "bytes=0-0"})
                resp = opener.open(req, timeout=self.timeout)
            with resp:
                size = 0
                try:
                    size = int(resp.headers.get("Content-Length") or 0)
                except (TypeError, ValueError):
                    size = 0
                if resp.status == 206:
                    parsed = _content_range_start(resp.headers.get("Content-Range"))
                    if parsed:
                        size = parsed[2]
                accept = ("bytes" in str(resp.headers.get("Accept-Ranges") or "").lower()
                          or resp.status == 206)
            info.update(ok=True, size=max(0, size), accept_ranges=accept)
        except Exception:
            pass
        finally:
            self._sem.release()
        return info

    def _fetch_segment(self, opener, url, path, start, end, headers, deadline, cancel, errors):
        expected = end - start + 1
        try:
            have = os.path.getsize(path) if os.path.isfile(path) else 0
        except OSError:
            have = 0
        if have > expected:
            try:
                os.unlink(path)
            except OSError:
                pass
            have = 0
        attempt = 0
        stalls = 0
        last_progress = time.monotonic()
        while have < expected:
            if cancel is not None and cancel.is_set():
                return False
            if deadline is not None and time.monotonic() > deadline:
                errors.append("超时")
                return False
            if not self._acquire(cancel):
                return False
            retry_wait = None
            try:
                req = urllib.request.Request(
                    url, headers={**headers, "Range": "bytes=%d-%d" % (start + have, end)})
                try:
                    resp = opener.open(req, timeout=self.timeout)
                except urllib.error.HTTPError as exc:
                    errors.append("HTTP %d" % exc.code)
                    if (exc.code in RETRY_STATUS or 500 <= exc.code < 600) and attempt < self.retries:
                        attempt += 1
                        retry_wait = _retry_after(exc.headers)
                        if retry_wait is None:
                            retry_wait = min(8.0, 0.5 * (2 ** attempt))
                    else:
                        return False
                else:
                    with resp:
                        if resp.status != 206:
                            errors.append("HTTP %d" % resp.status)
                            if attempt < self.retries:
                                attempt += 1
                                retry_wait = _retry_after(resp.headers)
                                if retry_wait is None:
                                    retry_wait = min(8.0, 0.5 * (2 ** attempt))
                            else:
                                return False
                        else:
                            parsed = _content_range_start(resp.headers.get("Content-Range"))
                            if not parsed or parsed[0] != start + have:
                                errors.append("Content-Range 与分段起点不一致")
                                return False
                            self._set_poll_timeout(resp)
                            stalled = False
                            with open(path, "ab" if have else "wb") as fh:
                                while have < expected:
                                    if cancel is not None and cancel.is_set():
                                        return False
                                    if deadline is not None and time.monotonic() > deadline:
                                        errors.append("超时")
                                        return False
                                    try:
                                        chunk = resp.read1(min(READ_CHUNK, expected - have))
                                    except Exception as exc:
                                        if not _is_stall_error(exc):
                                            raise
                                        if time.monotonic() - last_progress > self.timeout:
                                            raise TimeoutError("读取超时")
                                        stalled = True
                                        break
                                    if not chunk:
                                        break
                                    last_progress = time.monotonic()
                                    fh.write(chunk)
                                    have += len(chunk)
                            if stalled and have < expected:
                                stalls += 1
                                if stalls > MAX_STALL_RECONNECTS:
                                    errors.append("连接多次超时")
                                    return False
                                retry_wait = STALL_RECONNECT_DELAY
                            elif have < expected:
                                errors.append("分段提前结束（%d/%d 字节）" % (have, expected))
                                attempt += 1
                                if attempt > self.retries:
                                    return False
                                retry_wait = min(8.0, 0.5 * (2 ** attempt))
            except Exception as exc:
                errors.append(str(exc)[:80])
                attempt += 1
                if attempt > self.retries:
                    return False
                retry_wait = min(8.0, 0.5 * (2 ** attempt))
            finally:
                self._sem.release()
            if retry_wait:
                self._sleep(retry_wait, cancel)
        return True

    def _segmented(self, opener, url, dest, headers, size, deadline, cancel):
        count = min(self.max_segments, max(2, int(math.ceil(size / float(self.segment_min)))))
        base = size // count
        ranges, cursor = [], 0
        for i in range(count):
            end = size - 1 if i == count - 1 else cursor + base - 1
            ranges.append((cursor, end))
            cursor = end + 1
        tmp = dest + ".tmp"
        seg_paths = [tmp + ".seg%d" % i for i in range(count)]
        errors = []
        flags = [False] * count
        threads = []
        for i, (start, end) in enumerate(ranges):
            def run(idx=i, seg_start=start, seg_end=end):
                flags[idx] = self._fetch_segment(
                    opener, url, seg_paths[idx], seg_start, seg_end, headers, deadline, cancel, errors)
            t = threading.Thread(target=run, daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join()

        def cleanup():
            for p in seg_paths + [tmp]:
                try:
                    os.unlink(p)
                except OSError:
                    pass

        if cancel is not None and cancel.is_set():
            cleanup()
            return {"ok": False, "reason": "canceled", "bytes": 0, "segments": count, "error": "已取消"}
        if not all(flags):
            cleanup()
            return {"ok": False, "reason": "failed", "bytes": 0, "segments": count,
                    "error": (errors[-1] if errors else "分段下载失败")[:160]}
        try:
            with open(tmp, "wb") as out:
                for p in seg_paths:
                    with open(p, "rb") as fh:
                        while True:
                            if cancel is not None and cancel.is_set():
                                raise InterruptedError("canceled")
                            block = fh.read(1024 * 1024)
                            if not block:
                                break
                            out.write(block)
            if os.path.getsize(tmp) != size:
                raise IOError("分段合并后大小与远端不一致")
            os.replace(tmp, dest)
        except InterruptedError:
            cleanup()
            return {"ok": False, "reason": "canceled", "bytes": 0, "segments": count, "error": "已取消"}
        except Exception as exc:
            cleanup()
            return {"ok": False, "reason": "failed", "bytes": 0, "segments": count,
                    "error": str(exc)[:160]}
        cleanup()
        return {"ok": True, "reason": "", "bytes": size, "segments": count, "error": ""}

    def _single_stream(self, opener, url, dest, headers, max_bytes, deadline, cancel):
        tmp = dest + ".tmp"
        if not self._acquire(cancel):
            return {"ok": False, "reason": "canceled", "bytes": 0, "segments": 1, "error": "已取消"}
        try:
            got = 0
            attempt = 0
            stalls = 0
            last_progress = time.monotonic()
            while True:
                if cancel is not None and cancel.is_set():
                    raise InterruptedError("canceled")
                if deadline is not None and time.monotonic() > deadline:
                    raise TimeoutError("超时")
                req_headers = dict(headers)
                if got > 0:
                    req_headers["Range"] = "bytes=%d-" % got
                req = urllib.request.Request(url, headers=req_headers)
                stalled = False
                expected_total = 0
                retry_wait = None
                try:
                    resp = opener.open(req, timeout=self.timeout)
                    with resp:
                        status = int(getattr(resp, "status", 200) or 200)
                        try:
                            clen = int(resp.headers.get("Content-Length") or 0)
                        except (TypeError, ValueError):
                            clen = 0
                        if status == 206:
                            parsed = _content_range_start(resp.headers.get("Content-Range"))
                            if not parsed:
                                raise IOError("Content-Range 缺失")
                            if got > 0 and parsed[0] != got:
                                raise IOError("Content-Range 与续传起点不一致")
                            expected_total = parsed[2]
                        elif status == 200:
                            if got > 0:
                                got = 0
                            expected_total = clen if clen > 0 else 0
                        else:
                            raise IOError("HTTP %d" % status)
                        self._set_poll_timeout(resp)
                        with open(tmp, "ab" if got else "wb") as fh:
                            while True:
                                if cancel is not None and cancel.is_set():
                                    raise InterruptedError("canceled")
                                if deadline is not None and time.monotonic() > deadline:
                                    raise TimeoutError("超时")
                                try:
                                    chunk = resp.read1(READ_CHUNK)
                                except Exception as exc:
                                    if not _is_stall_error(exc):
                                        raise
                                    if time.monotonic() - last_progress > self.timeout:
                                        raise TimeoutError("超时")
                                    stalled = True
                                    break
                                if not chunk:
                                    break
                                last_progress = time.monotonic()
                                got += len(chunk)
                                if max_bytes and got > max_bytes:
                                    raise ValueError("too_large")
                                fh.write(chunk)
                except (ValueError, InterruptedError):
                    raise
                except urllib.error.HTTPError as exc:
                    if exc.code not in RETRY_STATUS and not (500 <= exc.code < 600):
                        raise
                    attempt += 1
                    if attempt > self.retries:
                        raise
                    retry_wait = _retry_after(exc.headers)
                    if retry_wait is None:
                        retry_wait = min(8.0, 0.5 * (2 ** attempt))
                except Exception as exc:
                    attempt += 1
                    if attempt > self.retries:
                        raise
                    retry_wait = min(8.0, 0.5 * (2 ** attempt))
                if retry_wait is not None:
                    self._sleep(retry_wait, cancel)
                    continue
                if not stalled and (expected_total == 0 or got >= expected_total):
                    break
                stalls += 1
                if stalls > MAX_STALL_RECONNECTS:
                    raise TimeoutError("连接多次超时")
                self._sleep(STALL_RECONNECT_DELAY, cancel)
            if got < 1024:
                raise IOError("内容过小")
            os.replace(tmp, dest)
            return {"ok": True, "reason": "", "bytes": got, "segments": 1, "error": ""}
        except ValueError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return {"ok": False, "reason": "too_large", "bytes": 0, "segments": 1, "error": "超过体积上限"}
        except InterruptedError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return {"ok": False, "reason": "canceled", "bytes": 0, "segments": 1, "error": "已取消"}
        except Exception as exc:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return {"ok": False, "reason": "failed", "bytes": 0, "segments": 1, "error": str(exc)[:160]}
        finally:
            self._sem.release()

    def _run_fallback(self, fallback, cancel=None):
        if not self._acquire(cancel):
            return {"ok": False, "reason": "canceled", "bytes": 0, "segments": 1, "error": "已取消"}
        try:
            ok = bool(fallback())
        except Exception as exc:
            return {"ok": False, "reason": "failed", "bytes": 0, "segments": 1, "error": str(exc)[:160]}
        finally:
            self._sem.release()
        if not ok and cancel is not None and cancel.is_set():
            return {"ok": False, "reason": "canceled", "bytes": 0, "segments": 1, "error": "已取消"}
        return {"ok": ok, "reason": "" if ok else "failed", "bytes": 0, "segments": 1,
                "error": "" if ok else "下载失败"}

    def fetch(self, opener, url, dest, headers=None, max_bytes=0, deadline=None,
              cancel=None, size_hint=0, fallback=None):
        """下载 url 到 dest（原子替换）。返回 {ok, reason, bytes, segments, error}。

        reason: "" | "too_large" | "canceled" | "failed"。已知体积小于分段阈值且提供了 fallback
        时直接走 fallback（单连接下载，同样占全局预算）；体积未知或 ≥ segment_min 时 HEAD 探测，
        支持 Range 且 ≥ segment_min 走分段并发，其余走 fallback 或内置单连接下载。"""
        headers = {"User-Agent": UA, "Referer": "https://civitai.com/", **(headers or {})}
        if cancel is not None and cancel.is_set():
            return {"ok": False, "reason": "canceled", "bytes": 0, "segments": 0, "error": "已取消"}
        hint = max(0, int(size_hint or 0))
        if max_bytes and hint > max_bytes:
            return {"ok": False, "reason": "too_large", "bytes": 0, "segments": 0, "error": "超过体积上限"}
        if fallback is not None and 0 < hint < self.segment_min:
            return self._run_fallback(fallback, cancel)
        probe = self._probe(opener, url, headers, cancel)
        if not probe["ok"]:
            if fallback is not None:
                return self._run_fallback(fallback, cancel)
            return self._single_stream(opener, url, dest, headers, max_bytes, deadline, cancel)
        size = probe["size"]
        if max_bytes and size > max_bytes:
            return {"ok": False, "reason": "too_large", "bytes": 0, "segments": 0, "error": "超过体积上限"}
        if not probe["accept_ranges"] or size <= 0 or size < self.segment_min:
            if fallback is not None:
                return self._run_fallback(fallback, cancel)
            return self._single_stream(opener, url, dest, headers, max_bytes, deadline, cancel)
        return self._segmented(opener, url, dest, headers, size, deadline, cancel)


_fetchers = {}
_fetchers_lock = threading.Lock()


def get_fetcher(budget=DEFAULT_BUDGET):
    """按预算值取进程级单例：所有 Gallery 归档共享同一份连接预算。"""
    key = max(1, int(budget or DEFAULT_BUDGET))
    with _fetchers_lock:
        fetcher = _fetchers.get(key)
        if fetcher is None:
            fetcher = SegmentedFetcher(budget=key)
            _fetchers[key] = fetcher
        return fetcher
