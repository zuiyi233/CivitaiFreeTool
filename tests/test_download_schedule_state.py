# -*- coding: utf-8 -*-
"""N3 下载调度闭环：跨午夜/边界判定 + 真实时钟限速吞吐。"""
import time
import unittest

import download_schedule


def stamp(hour, minute):
    return time.struct_time((2026, 12, 8, hour, minute, 0, 1, 342, -1))


class ScheduleStateTests(unittest.TestCase):
    def test_cross_midnight_boundaries(self):
        cases = [((21, 59), False, 60), ((22, 0), True, 0), ((23, 30), True, 0),
                 ((5, 59), True, 0), ((6, 0), False, 57600)]
        for (hour, minute), allowed, seconds in cases:
            state = download_schedule.schedule_state("22:00-06:00", stamp(hour, minute))
            self.assertEqual(state["allowed"], allowed, (hour, minute, state))
            self.assertEqual(state["seconds_until_open"], seconds, (hour, minute, state))
            if allowed:
                self.assertIsNone(state["next_open_at"])
            else:
                self.assertIsNotNone(state["next_open_at"])

    def test_normal_window_boundaries(self):
        cases = [((8, 59), False, 60), ((9, 0), True, 0), ((16, 59), True, 0),
                 ((17, 0), False, 57600)]
        for (hour, minute), allowed, seconds in cases:
            state = download_schedule.schedule_state("09:00-17:00", stamp(hour, minute))
            self.assertEqual(state["allowed"], allowed, (hour, minute, state))
            self.assertEqual(state["seconds_until_open"], seconds, (hour, minute, state))

    def test_invalid_or_disabled_is_unlimited(self):
        for text, enabled in [("", True), ("bad", True), ("00:00-00:00", True),
                              ("22:00-06:00", False)]:
            state = download_schedule.schedule_state(text, stamp(12, 0), enabled=enabled)
            self.assertTrue(state["allowed"], (text, enabled, state))
            self.assertIsNone(state["next_open_at"])
            self.assertEqual(state["seconds_until_open"], 0)

    def test_limiter_real_clock_throughput(self):
        limiter = download_schedule.RateLimiter(512)
        started = time.monotonic()
        self.assertTrue(limiter.consume(1536 * 1024))
        elapsed = time.monotonic() - started
        self.assertLess(abs(elapsed - 2.0), 0.5, "512KB/s 读 1.5MB 应约 2 秒，实测 %.3f" % elapsed)

    def test_limiter_stop_is_honored(self):
        limiter = download_schedule.RateLimiter(1)
        self.assertFalse(limiter.consume(1024 * 1024, should_stop=lambda: True))


if __name__ == "__main__":
    unittest.main()
