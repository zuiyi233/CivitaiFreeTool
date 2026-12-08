# -*- coding: utf-8 -*-
"""下载时段与限速：纯函数 + 可注入时钟的令牌桶。

只描述“能不能开始新任务”和“每秒最多读多少字节”，不碰网络、不碰配置。
下载器在 worker 领取任务与分块读取时调用；解析失败一律视为不限，避免配置笔误把下载全锁死。
"""
import re
import threading
import time

_WINDOW_RE = re.compile(
    r"^\s*(\d{1,2}):(\d{2})\s*[-–—~]\s*(\d{1,2}):(\d{2})\s*$")
MINUTE = 60


def parse_window(text):
    """'00:00-08:00' → (start_minute, end_minute)；空/非法/零长度返回 None。"""
    match = _WINDOW_RE.match(str(text or ""))
    if not match:
        return None
    hour1, minute1, hour2, minute2 = (int(part) for part in match.groups())
    if hour1 > 23 or hour2 > 23 or minute1 > 59 or minute2 > 59:
        return None
    start = hour1 * MINUTE + minute1
    end = hour2 * MINUTE + minute2
    if start == end:
        return None
    return start, end


def window_allows(text, now=None, enabled=True):
    """当前本地时间是否落在允许窗口内；跨午夜窗口（22:00-06:00）按两段算。"""
    if not enabled:
        return True
    span = parse_window(text)
    if span is None:
        return True
    stamp = time.localtime() if now is None else now
    minute = stamp.tm_hour * MINUTE + stamp.tm_min
    start, end = span
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end


def next_open_at(text, now=None, enabled=True):
    """下一次窗口开始的本地 epoch 秒；已在窗口内、禁用或格式非法时返回 None。"""
    if not enabled:
        return None
    span = parse_window(text)
    if span is None:
        return None
    stamp = time.localtime() if now is None else now
    minute = stamp.tm_hour * MINUTE + stamp.tm_min
    start, end = span
    if start < end:
        if start <= minute < end:
            return None
        target = stamp.tm_yday if minute < start else stamp.tm_yday + 1
    else:
        if minute >= start or minute < end:
            return None
        target = stamp.tm_yday if minute < start else stamp.tm_yday + 1
    return int(time.mktime((stamp.tm_year, stamp.tm_mon, stamp.tm_mday, 0, 0, 0,
                            0, 0, -1))) + (target - stamp.tm_yday) * 86400 + start * MINUTE


def schedule_state(text, now=None, enabled=True):
    """一次返回窗口判定与下一次开启倒计时，供存储中心与下载页共用。"""
    stamp = time.localtime() if now is None else now
    allowed = window_allows(text, now=stamp, enabled=enabled)
    target = next_open_at(text, now=stamp, enabled=enabled)
    if allowed or target is None:
        return {"allowed": True, "next_open_at": None, "seconds_until_open": 0}
    current = int(time.mktime((stamp.tm_year, stamp.tm_mon, stamp.tm_mday, stamp.tm_hour,
                               stamp.tm_min, stamp.tm_sec, 0, 0, -1)))
    return {"allowed": False, "next_open_at": target,
            "seconds_until_open": max(0, target - current)}


def describe_window(text, enabled=True):
    """给界面/诊断用的稳定描述；非法输入明确说不限。"""
    if not enabled:
        return "不限时段"
    span = parse_window(text)
    if span is None:
        return "不限时段" if not str(text or "").strip() else "时段格式无效，按不限处理"
    return "%02d:%02d–%02d:%02d" % (
        span[0] // MINUTE, span[0] % MINUTE, span[1] // MINUTE, span[1] % MINUTE)


class RateLimiter:
    """令牌桶：容量=1 秒的额度，按字节数消耗；sleep 可注入便于测试。"""

    def __init__(self, kb_per_s, clock=None, sleep=None):
        try:
            rate = max(0.0, float(kb_per_s)) * 1024.0
        except (TypeError, ValueError, OverflowError):
            rate = 0.0
        self.rate = rate
        self.capacity = max(1.0, rate)
        self._tokens = self.capacity
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._last = self._clock()
        self._lock = threading.Lock()

    def consume(self, nbytes, should_stop=None):
        """阻塞到额度可用；should_stop 返回 True 时提前退出并返回 False。"""
        try:
            remaining = max(0.0, float(nbytes))
        except (TypeError, ValueError, OverflowError):
            return True
        if self.rate <= 0 or remaining <= 0:
            return True
        while remaining > 0:
            if should_stop is not None and should_stop():
                return False
            with self._lock:
                now = self._clock()
                elapsed = max(0.0, now - self._last)
                self._last = now
                self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
                take = min(remaining, self._tokens)
                if take > 0:
                    self._tokens -= take
                    remaining -= take
                    wait = 0.0
                else:
                    wait = min(0.25, max(0.001, 1.0 / self.rate))
            if wait:
                self._sleep(wait)
        return True

    def snapshot(self):
        with self._lock:
            return {"rate_kb": round(self.rate / 1024.0, 3),
                    "tokens": round(self._tokens, 1)}
