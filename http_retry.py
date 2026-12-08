# -*- coding: utf-8 -*-
"""HTTP 失败分类与退避：把认证、限流、服务端和网络错误分开处理。

不代替具体下载器；只提供可测试的判定、Retry-After 解析与带抖动的延迟，
避免 401/404 被无限重试，也避免 429 时把所有请求一起打满。
"""
import email.utils
import random
import time
import urllib.error
import urllib.request

RETRYABLE_STATUS = frozenset((408, 425, 429, 500, 502, 503, 504))
AUTH_STATUS = frozenset((401, 403))
MISSING_STATUS = frozenset((404, 410))
MAX_RETRY_AFTER = 300.0


def classify(status=0, error=""):
    """返回 (kind, retryable, reason)。kind 是稳定的英文短名，reason 可直接展示。"""
    try:
        code = int(status or 0)
    except (TypeError, ValueError, OverflowError):
        code = 0
    if 200 <= code < 300:
        return "ok", False, ""
    if code in AUTH_STATUS:
        return "auth", False, "认证失败或没有访问权限（HTTP %d）" % code
    if code in MISSING_STATUS:
        return "missing", False, "资源不存在（HTTP %d）" % code
    if code == 429:
        return "rate_limit", True, "请求被限流（HTTP 429）"
    if code in RETRYABLE_STATUS or 500 <= code < 600:
        return "server", True, "服务端暂时不可用（HTTP %d）" % code
    if code:
        return "http", False, "HTTP %d" % code
    text = str(error or "").lower()
    if any(token in text for token in ("timed out", "timeout", "connection", "network",
                                       "temporary failure", "name or service not known",
                                       "remote end closed", "reset by peer")):
        return "network", True, "网络连接失败"
    if "certificate" in text or "ssl" in text:
        return "tls", False, "证书或 TLS 校验失败"
    return "unknown", False, str(error or "未知错误")[:200]


def retryable(status=0, error=""):
    return classify(status, error)[1]


def retry_after(headers, now=None):
    """解析 Retry-After（秒数或 HTTP 日期）；无有效值返回 None。"""
    value = ""
    if headers is not None:
        try:
            value = headers.get("Retry-After") or headers.get("retry-after") or ""
        except AttributeError:
            value = ""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        seconds = float(text)
    except (TypeError, ValueError):
        try:
            stamp = email.utils.parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError):
            return None
        if stamp is None:
            return None
        current = now if now is not None else time.time()
        seconds = stamp.timestamp() - float(current)
    if seconds < 0:
        return 0.0
    return min(MAX_RETRY_AFTER, seconds)


def delay(attempt, wait_after=None, base=1.0, cap=30.0, jitter=0.25,
          random_fn=None):
    """第 attempt 次（从 0 开始）失败后的等待秒数；Retry-After 优先。"""
    try:
        attempt = max(0, int(attempt))
    except (TypeError, ValueError, OverflowError):
        attempt = 0
    if wait_after is not None:
        try:
            value = max(0.0, float(wait_after))
        except (TypeError, ValueError, OverflowError):
            value = 0.0
        return min(MAX_RETRY_AFTER, value)
    try:
        base = max(0.05, float(base))
        cap = max(base, float(cap))
    except (TypeError, ValueError, OverflowError):
        base, cap = 1.0, 30.0
    raw = min(cap, base * (2 ** attempt))
    roll = (random_fn or random.random)()
    try:
        roll = max(0.0, min(1.0, float(roll)))
    except (TypeError, ValueError, OverflowError):
        roll = 0.5
    return min(cap, raw + raw * jitter * roll)


def request_with_retry(request, opener=None, attempts=4, timeout=30,
                       sleep=None, random_fn=None):
    """执行 urllib Request；仅对可重试错误退避。返回 (body, headers)。

    不可重试的 HTTPError 原样抛出，调用方可按 e.code 分类；网络错误耗尽后抛最后一个异常。
    """
    opener = opener or urllib.request.urlopen
    sleep = sleep or time.sleep
    attempts = max(1, int(attempts or 1))
    last = None
    for attempt in range(attempts):
        try:
            with opener(request, timeout=timeout) as response:
                return response.read(), response.headers
        except urllib.error.HTTPError as exc:
            last = exc
            wait = retry_after(getattr(exc, "headers", None))
            if not retryable(exc.code) or attempt >= attempts - 1:
                raise
            sleep(delay(attempt, wait, random_fn=random_fn))
        except Exception as exc:
            last = exc
            if not retryable(error=str(exc)) or attempt >= attempts - 1:
                raise
            sleep(delay(attempt, random_fn=random_fn))
    if last is not None:
        raise last
    raise RuntimeError("request_with_retry: empty attempts")
