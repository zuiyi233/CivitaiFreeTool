# -*- coding: utf-8 -*-
"""统一作业中心：jobs.json 原子写、最近 200 条、启动时把遗留 running 标 interrupted。

只存进度与结果摘要，不存大对象；路径等元信息由调用方决定，失败任务不自动重试。
"""
import json
import os
import threading
import time
import uuid

STATUSES = ("queued", "running", "paused", "done", "failed", "cancelled", "interrupted")
FINISHED = ("done", "failed", "cancelled", "interrupted")
MAX_JOBS = 200


def resume_info(kind, meta=None):
    """返回 (可恢复, 模式, 说明)；模式用于 UI 选择恢复适配器，不执行任务。"""
    meta = meta if isinstance(meta, dict) else {}
    kind = str(kind or "")
    if kind in ("scan_models", "storage_scan"):
        return True, "replay", "重新执行同类扫描；不会复用旧结果"
    if kind == "enrich":
        return True, "replay", "按上次目标重新补全；已完成的模型会跳过"
    if kind == "trial":
        if isinstance(meta.get("payload"), dict):
            return True, "replay", "按上次参数重新提交试跑"
        return False, "discard", "缺少试跑参数，只能放弃后重新发起"
    if kind in ("storage_move", "storage_rollback"):
        if str(meta.get("journal_id") or "").strip():
            return True, "journal", "从迁移日志续跑；已完成的文件不会重复移动"
        return False, "discard", "缺少迁移批次，只能放弃后重新发起"
    if kind == "reference_import":
        if str(meta.get("username") or "").strip():
            return True, "replay", "按上次作者重新扫描；已入库的图片会跳过"
        return False, "discard", "缺少作者信息，只能放弃后重新发起"
    return False, "discard", "这类作业没有可重放的检查点，只能放弃后重新发起"


class JobStore:
    def __init__(self, path, limit=MAX_JOBS):
        self.path = str(path)
        self.limit = max(1, int(limit or MAX_JOBS))
        self._lock = threading.RLock()
        self._jobs = []
        self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            jobs = data.get("jobs") if isinstance(data, dict) else data
            self._jobs = [item for item in (jobs or []) if isinstance(item, dict) and item.get("id")]
        except (OSError, ValueError, TypeError):
            self._jobs = []

    def _write(self):
        parent = os.path.dirname(os.path.abspath(self.path))
        try:
            os.makedirs(parent, exist_ok=True)
        except OSError:
            pass
        tmp = self.path + ".tmp"
        payload = json.dumps({"jobs": self._jobs[-self.limit:]}, ensure_ascii=False, indent=1)
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            fh.write(payload)
        os.replace(tmp, self.path)

    def _trim(self):
        if len(self._jobs) > self.limit:
            self._jobs = self._jobs[-self.limit:]

    def create(self, kind, label, total=0, meta=None, status="running"):
        if status not in STATUSES:
            status = "running"
        job = {"id": time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6],
               "kind": str(kind or "task"), "label": str(label or ""),
               "status": status, "total": max(0, int(total or 0)), "done": 0,
               "message": "", "error": "", "created_at": int(time.time()),
               "finished_at": 0, "meta": dict(meta or {})}
        with self._lock:
            self._jobs.append(job)
            self._trim()
            self._write()
        return dict(job)

    def get(self, job_id):
        with self._lock:
            return next((dict(job) for job in self._jobs
                         if str(job.get("id")) == str(job_id)), None)

    def update(self, job_id, **fields):
        with self._lock:
            job = next((item for item in self._jobs
                        if str(item.get("id")) == str(job_id)), None)
            if job is None:
                return None
            for key in ("total", "done", "message", "error", "meta", "queue_position"):
                if key in fields:
                    job[key] = fields[key]
            if fields.get("status") in STATUSES:
                job["status"] = fields["status"]
                if fields["status"] in FINISHED and not job.get("finished_at"):
                    job["finished_at"] = int(time.time())
            self._write()
            return dict(job)

    def finish(self, job_id, status="done", message=None, error=""):
        if status not in FINISHED:
            status = "done"
        fields = {"status": status, "error": str(error or "")}
        if message is not None:
            fields["message"] = str(message or "")
        return self.update(job_id, **fields)

    def list(self, limit=50, status=""):
        with self._lock:
            rows = list(self._jobs)
            if status:
                rows = [job for job in rows if job.get("status") == status]
            return [dict(job) for job in rows[::-1][:max(1, int(limit or 50))]]

    def clear_finished(self):
        with self._lock:
            self._jobs = [job for job in self._jobs if job.get("status") not in FINISHED]
            self._write()
            return len(self._jobs)

    def mark_interrupted(self):
        changed = 0
        with self._lock:
            for job in self._jobs:
                status = job.get("status")
                if status not in ("running", "queued", "paused"):
                    continue
                job["status"] = "interrupted"
                job["finished_at"] = int(time.time())
                job["message"] = ("上次%s时程序退出" %
                                  {"running": "运行", "queued": "排队", "paused": "暂停"}[status])
                meta = dict(job.get("meta") or {})
                meta["was_status"] = status
                resumable, mode, hint = resume_info(job.get("kind"), meta)
                meta["resumable"] = resumable
                meta["resume_mode"] = mode
                meta["resume_hint"] = hint
                job["meta"] = meta
                changed += 1
            if changed:
                self._write()
        return changed
