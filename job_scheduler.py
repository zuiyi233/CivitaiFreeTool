# -*- coding: utf-8 -*-
"""长任务资源门：同一资源只允许一个任务写盘，其余排队等待，不直接报错。

与 job_store 配合：排队任务保持 status=queued；获得资源时改 running；取消排队任务
只需设置事件并移出队列，工作线程醒来后直接退出。
"""
import threading
import time
from collections import defaultdict, deque


class TaskScheduler:
    def __init__(self, store=None):
        self.store = store
        self._lock = threading.RLock()
        self._holders = {}
        self._queues = defaultdict(deque)
        self._events = {}
        self._kinds = {}
        self._paused = {}

    def acquire(self, resource, job_id, kind=""):
        job_id = str(job_id or "")
        with self._lock:
            self._events.setdefault(job_id, threading.Event())
            self._kinds[job_id] = kind
            if not self._holders.get(resource):
                self._holders[resource] = job_id
                return True
            if job_id not in self._queues[resource]:
                self._queues[resource].append(job_id)
            return False

    def wait(self, resource, job_id, timeout=None):
        job_id = str(job_id or "")
        event = self._events.setdefault(job_id, threading.Event())
        deadline = time.monotonic() + timeout if timeout else None
        while True:
            with self._lock:
                if self._holders.get(resource) == job_id:
                    return True
                if job_id not in self._queues[resource]:
                    return False
            if deadline is not None and time.monotonic() >= deadline:
                return False
            event.wait(0.2)
            event.clear()

    def release(self, resource, job_id=""):
        nxt = ""
        with self._lock:
            holder = self._holders.get(resource)
            if job_id:
                self._paused.pop(str(job_id), None)
            if job_id and holder and holder != str(job_id):
                return ""
            self._holders.pop(resource, None)
            queue = self._queues.get(resource)
            while queue:
                candidate = queue.popleft()
                if candidate in self._events and candidate not in self._paused:
                    nxt = candidate
                    break
            if nxt:
                self._holders[resource] = nxt
                self._events[nxt].set()
                self._mark_running(nxt)
            return nxt

    def pause(self, job_id):
        """暂停排队或运行中的任务；运行中的任务在下一个检查点停住。"""
        job_id = str(job_id or "")
        with self._lock:
            event = self._events.setdefault(job_id, threading.Event())
            for resource, queue in list(self._queues.items()):
                if job_id in queue:
                    queue.remove(job_id)
                    self._paused[job_id] = (resource, False)
                    self._mark_paused(job_id)
                    return resource
            for resource, holder in list(self._holders.items()):
                if holder == job_id:
                    self._paused[job_id] = (resource, True)
                    self._mark_paused(job_id)
                    return resource
            return ""

    def resume(self, job_id):
        job_id = str(job_id or "")
        with self._lock:
            if job_id not in self._paused:
                return False
            resource, was_holder = self._paused.pop(job_id)
            event = self._events.setdefault(job_id, threading.Event())
            if was_holder:
                self._mark_running(job_id)
                event.set()
                return True
            queue = self._queues[resource]
            if not self._holders.get(resource):
                self._holders[resource] = job_id
                self._mark_running(job_id)
                event.set()
            else:
                queue.appendleft(job_id)
                self._mark_queued(job_id, resource)
            return True

    def checkpoint(self, job_id):
        """任务循环里调用：暂停时阻塞，取消/恢复后返回；恢复返回 True。"""
        job_id = str(job_id or "")
        while True:
            with self._lock:
                if job_id not in self._paused:
                    return True
                event = self._events.setdefault(job_id, threading.Event())
            event.wait(0.2)
            event.clear()

    def is_paused(self, job_id):
        with self._lock:
            return str(job_id or "") in self._paused

    def _mark_paused(self, job_id):
        if self.store is None:
            return
        try:
            self.store.update(job_id, status="paused", message="已暂停")
        except OSError:
            pass

    def _mark_queued(self, job_id, resource):
        if self.store is None:
            return
        try:
            queue = self._queues.get(resource) or ()
            position = list(queue).index(job_id) + 1 if job_id in queue else None
            self.store.update(job_id, status="queued", queue_position=position)
        except (OSError, ValueError):
            pass

    def cancel(self, job_id):
        job_id = str(job_id or "")
        with self._lock:
            paused = self._paused.pop(job_id, None)
            if paused:
                resource, was_holder = paused
                self._events.setdefault(job_id, threading.Event()).set()
                self._unmark(job_id)
                if was_holder:
                    self.release(resource, job_id)
                return resource
            for resource, queue in self._queues.items():
                if job_id in queue:
                    queue.remove(job_id)
                    self._events[job_id].set()
                    self._unmark(job_id)
                    return resource
            event = self._events.get(job_id)
            if event is not None:
                event.set()
            return ""

    def queued_count(self, resource=None):
        with self._lock:
            if resource:
                return len(self._queues.get(resource) or ())
            return sum(len(queue) for queue in self._queues.values())

    def _mark_running(self, job_id):
        if self.store is None:
            return
        try:
            self.store.update(job_id, status="running")
        except OSError:
            pass

    def _unmark(self, job_id):
        if self.store is None:
            return
        try:
            self.store.update(job_id, status="cancelled", message="已取消排队")
            job = self.store.get(job_id) or {}
            self.store.finish(job_id, "cancelled", job.get("message") or "已取消排队")
        except OSError:
            pass

    def forget(self, job_id):
        with self._lock:
            self._events.pop(str(job_id or ""), None)
            self._kinds.pop(str(job_id or ""), None)
