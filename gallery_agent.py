# -*- coding: utf-8 -*-
"""CFT 社区 Gallery 远端采集节点 agent（Python 3.10+，仅标准库）。

职责：单进程串行调度任务认领 → gallery_pipeline → bundle.json → 队列状态，
并暴露经 SSH 调用的 CLI（submit/status/artifacts/cancel/run）与 state.json。
数据层（SQLite 队列、bundle 校验、产物枚举）在 gallery_agent_store.py。
本模块不依赖桌面端 config/webui/gui。
"""
import argparse
import json
import logging
import os
import signal
import sys
import threading
import time

import gallery_archive
import gallery_pipeline
from gallery_agent_store import (
    BUNDLE_NAME,
    DEFAULTS,
    LANDED_STATUSES,
    STATES,
    VERSION,
    BundleError,
    ConfigError,
    TaskError,
    TaskQueue,
    _as_float,
    _clean_artifact_temps,
    _now,
    _pid_alive,
    _remove_manifest_bundle,
    artifact_names,
    atomic_write_json,
    build_bundle,
    disk_free_bytes,
    disk_free_gb,
    list_artifacts,
    load_config,
    normalize_id,
    normalize_task,
    read_json_file,
    redact,
    sha256_file,
    verify_bundle,
)


# ---------------------------------------------------------------- Agent

class Agent:
    """单进程串行调度：认领任务 → 运行 gallery_pipeline → 写 bundle → 更新队列。"""

    def __init__(self, cfg, logger=None):
        self.cfg = dict(DEFAULTS)
        self.cfg.update(cfg or {})
        self.logger = logger or logging.getLogger("cft-gallery-agent")
        self.data_dir = os.path.abspath(str(self.cfg.get("data_dir") or DEFAULTS["data_dir"]))
        self.artifacts_dir = os.path.join(self.data_dir, "artifacts")
        os.makedirs(self.artifacts_dir, exist_ok=True)
        self.state_path = os.path.join(self.data_dir, "state.json")
        self.index_path = os.path.join(self.data_dir, "index.json")
        self.queue = TaskQueue(
            os.path.join(self.data_dir, "queue.sqlite3"),
            max_attempts=self.cfg.get("max_attempts", 3),
            retry_backoff_seconds=self.cfg.get("retry_backoff_seconds", 30),
            lease_seconds=self.cfg.get("lease_seconds", 180),
        )
        self._state_lock = threading.RLock()
        self._active_cancel_event = None
        self._current = None
        self._last_error = ""
        self._daemon_running = False
        self._stop = threading.Event()
        self.index_lock = threading.RLock()
        self.index = self._load_or_seed_index()

    def _load_or_seed_index(self):
        index = gallery_archive.load_index(self.index_path)
        if not index.get("items"):
            seeded = self._seed_index_from_artifacts(index)
            if seeded:
                gallery_archive.save_index(self.index_path, index)
        return index

    def _seed_index_from_artifacts(self, index):
        seeded = 0
        try:
            names = sorted(os.listdir(self.artifacts_dir))
        except OSError:
            return 0
        for dname in names:
            adir = os.path.join(self.artifacts_dir, dname)
            if os.path.islink(adir) or not os.path.isdir(adir):
                continue
            try:
                files = sorted(os.listdir(adir))
            except OSError:
                continue
            for name in files:
                if not name.endswith(gallery_archive.MANIFEST_SUFFIX):
                    continue
                manifest = os.path.join(adir, name)
                if os.path.isfile(manifest):
                    seeded += gallery_archive.seed_index_from_manifest(index, manifest)
        return seeded

    # ---- logging / state

    def _log(self, level, message):
        text = redact(message, self.cfg)
        try:
            self.logger.log(level, text)
        except Exception:
            pass

    def disk_paused(self):
        try:
            min_free = float(self.cfg.get("min_free_gb", 200))
        except (TypeError, ValueError, OverflowError):
            min_free = 200.0
        return disk_free_bytes(self.data_dir) < min_free * 1024 ** 3

    def _write_state(self, force=True):
        with self._state_lock:
            counts = self.queue.counts()
            current = dict(self._current) if isinstance(self._current, dict) else None
            payload = {
                "server_id": self.cfg.get("server_id") or "",
                "version": VERSION,
                "pid": os.getpid(),
                "running": bool(self._daemon_running or current),
                "daemon_running": bool(self._daemon_running),
                "current": current,
                "detail": current.get("detail", "") if current else "",
                "rate": float(current.get("rate", 0.0)) if current else 0.0,
                "pending": counts["pending"],
                "running_tasks": counts["running"],
                "done": counts["done"],
                "failed": counts["failed"],
                "cancelled": counts["cancelled"],
                "disk_free_gb": disk_free_gb(self.data_dir),
                "paused_disk": self.disk_paused(),
                "last_error": redact(self._last_error, self.cfg),
                "updated_at": time.time(),
            }
            try:
                atomic_write_json(self.state_path, payload)
            except OSError as exc:
                self._log(logging.WARNING, "state.json 写入失败：%s" % exc)
            return payload

    def _set_current(self, current_or_none):
        with self._state_lock:
            self._current = dict(current_or_none) if current_or_none else None

    # ---- task lifecycle

    def submit(self, raw_tasks):
        return self.queue.submit(raw_tasks)

    def cancel(self):
        result = self.queue.cancel_all()
        evt = self._active_cancel_event
        if evt is not None:
            evt.set()
        self.queue.recover_expired()
        return result

    def run_task_once(self):
        self.queue.recover_expired()
        if self.disk_paused():
            self._log(logging.WARNING, "磁盘剩余低于 min_free_gb，暂停认领任务")
            self._write_state()
            return None
        task = self.queue.claim_next()
        if task is None:
            self._write_state()
            return None
        return self._execute_task(task)

    def _execute_task(self, task):
        model_id = task["model_id"]
        version_id = task["version_id"]
        key, trunk, manifest_name = artifact_names(model_id, version_id)
        adir = os.path.join(self.artifacts_dir, key)
        os.makedirs(adir, exist_ok=True)
        _remove_manifest_bundle(adir, trunk)
        cancel_evt = threading.Event()
        stop_monitor = threading.Event()
        self._active_cancel_event = cancel_evt
        started_at = time.time()
        progress_box = {"done": 0, "total": 0, "last_write": 0.0}
        last_log = [""]
        self._set_current({
            "model_id": model_id, "version_id": version_id, "attempts": task.get("attempts", 1),
            "detail": "0/0 条", "done": 0, "total": 0, "rate": 0.0, "started_at": started_at,
        })
        self._write_state()
        self._log(logging.INFO, "开始任务 %s_%s（第 %s 次尝试）"
                  % (model_id, version_id, task.get("attempts", 1)))

        poll = _as_float(self.cfg.get("cancel_poll_seconds"), 0.5, 0.02, 5.0)
        heartbeat = _as_float(self.cfg.get("heartbeat_seconds"), 30.0, 0.05)
        lease = _as_float(self.cfg.get("lease_seconds"), 180.0, 0.1)

        def monitor():
            last_renew = time.monotonic()
            while not stop_monitor.wait(poll):
                try:
                    if self.queue.is_cancel_requested(model_id, version_id):
                        cancel_evt.set()
                    now_mono = time.monotonic()
                    if now_mono - last_renew >= heartbeat:
                        self.queue.renew_lease(model_id, version_id, lease)
                        last_renew = now_mono
                except Exception as exc:
                    self._log(logging.WARNING, "租约心跳失败：%s" % redact(exc, self.cfg))

        monitor_thread = threading.Thread(target=monitor, name="cft-agent-monitor", daemon=True)
        monitor_thread.start()

        def progress(done, total, filename=""):
            done = int(done or 0)
            total = int(total or 0)
            now = time.time()
            elapsed = max(0.001, now - started_at)
            current = {
                "model_id": model_id, "version_id": version_id,
                "attempts": task.get("attempts", 1),
                "detail": "%d/%d 条" % (done, total),
                "done": done, "total": total,
                "rate": round(done / elapsed, 3),
                "started_at": started_at,
                "file": str(filename or ""),
            }
            progress_box.update({"done": done, "total": total})
            self._set_current(current)
            if done >= total or time.monotonic() - progress_box["last_write"] >= 0.5:
                progress_box["last_write"] = time.monotonic()
                self._write_state()

        def log_cb(message):
            text = redact(str(message or ""), self.cfg)
            last_log[0] = text[:500]
            self._log(logging.WARNING, "%s_%s: %s" % (model_id, version_id, text))

        final_state = "failed"
        error_text = ""
        stats = {}
        try:
            stats = gallery_pipeline.run_archive(
                self.cfg, adir, trunk, model_id, version_id,
                progress=progress, cancel=cancel_evt, log=log_cb,
                index=self.index, index_lock=self.index_lock,
                index_path=self.index_path)
            stop_monitor.set()
            monitor_thread.join(timeout=2.0)
            cancelled = cancel_evt.is_set() or self.queue.is_cancel_requested(model_id, version_id)
            manifest_path = os.path.join(adir, manifest_name)
            if cancelled:
                _remove_manifest_bundle(adir, trunk)
                final_state = self.queue.mark_cancelled(model_id, version_id)
                error_text = "已取消"
                self._log(logging.INFO, "任务已取消 %s_%s" % (model_id, version_id))
            elif not os.path.isfile(manifest_path):
                raise TaskError((stats.get("msg") if isinstance(stats, dict) else "")
                                or last_log[0] or "未生成 manifest")
            else:
                landed = sum(int(stats.get(name) or 0) for name in LANDED_STATUSES)
                total = int(stats.get("total") or 0)
                if total > 0 and landed == 0:
                    raise TaskError("所有条目均未成功：%s" % (stats.get("msg") or "下载失败"))
                build_bundle(adir, self.cfg.get("server_id"), model_id, version_id)
                ok, errors = verify_bundle(adir)
                if not ok:
                    raise TaskError("bundle 校验失败：%s" % "; ".join(errors[:3]))
                final_state = self.queue.mark_done(model_id, version_id, stats)
                if final_state == "cancelled":
                    _remove_manifest_bundle(adir, trunk)
                    error_text = "已取消"
                    self._log(logging.INFO, "任务在完成前被取消 %s_%s" % (model_id, version_id))
                elif final_state != "done":
                    raise TaskError("任务状态迁移异常：%s" % final_state)
                else:
                    self._last_error = ""
                    self._log(logging.INFO, "任务完成 %s_%s：%s"
                              % (model_id, version_id, stats.get("msg") or ""))
        except Exception as exc:
            stop_monitor.set()
            monitor_thread.join(timeout=2.0)
            if self.queue.is_cancel_requested(model_id, version_id):
                _remove_manifest_bundle(adir, trunk)
                final_state = self.queue.mark_cancelled(model_id, version_id)
                error_text = "已取消"
                self._log(logging.INFO, "任务已取消 %s_%s" % (model_id, version_id))
            else:
                error_text = redact(str(exc) or type(exc).__name__, self.cfg)[:500]
                _remove_manifest_bundle(adir, trunk)
                final_state = self.queue.mark_failure(model_id, version_id, error_text)
                if final_state == "cancelled":
                    error_text = "已取消"
                else:
                    self._last_error = error_text
                    self._log(logging.ERROR, "任务失败 %s_%s（%s）：%s"
                              % (model_id, version_id, final_state, error_text))
        finally:
            stop_monitor.set()
            monitor_thread.join(timeout=2.0)
            self._active_cancel_event = None
            self._set_current(None)
            self._write_state()
        return {"model_id": model_id, "version_id": version_id,
                "state": final_state, "error": error_text, "stats": stats}

    def run_forever(self, max_tasks=None):
        self._daemon_running = True
        self._stop.clear()
        self._write_state()
        processed = 0
        try:
            while not self._stop.is_set():
                try:
                    result = self.run_task_once()
                except Exception as exc:
                    self._last_error = redact(str(exc)[:500], self.cfg)
                    self._log(logging.ERROR, "调度异常：%s" % self._last_error)
                    self._write_state()
                    result = None
                if result is not None:
                    processed += 1
                    if max_tasks is not None and processed >= int(max_tasks):
                        break
                    continue
                if self._stop.wait(_as_float(self.cfg.get("poll_interval_seconds"), 2.0, 0.05)):
                    break
        finally:
            self._daemon_running = False
            self._set_current(None)
            self._write_state()

    def request_stop(self):
        self._stop.set()


# ---------------------------------------------------------------- 状态与 CLI 输出

def build_status(cfg):
    data_dir = os.path.abspath(str(cfg.get("data_dir") or DEFAULTS["data_dir"]))
    os.makedirs(data_dir, exist_ok=True)
    queue = TaskQueue(
        os.path.join(data_dir, "queue.sqlite3"),
        max_attempts=cfg.get("max_attempts", 3),
        retry_backoff_seconds=cfg.get("retry_backoff_seconds", 30),
        lease_seconds=cfg.get("lease_seconds", 180),
    )
    counts = queue.counts()
    state = read_json_file(os.path.join(data_dir, "state.json"))
    state = state if isinstance(state, dict) else {}
    daemon_alive = bool(state.get("daemon_running") or state.get("running")) and _pid_alive(state.get("pid"))
    row = queue.current_running()
    current = None
    if row is not None:
        detail = ""
        state_current = state.get("current")
        if isinstance(state_current, dict) and (
                str(state_current.get("model_id")) == str(row["model_id"])
                and str(state_current.get("version_id")) == str(row["version_id"])):
            detail = str(state_current.get("detail") or "")
        current = {
            "model_id": str(row["model_id"]),
            "version_id": str(row["version_id"]),
            "detail": detail,
            "attempts": int(row.get("attempts") or 0),
            "started_at": row.get("started_at"),
        }
    min_free = _as_float(cfg.get("min_free_gb"), 200.0, 0.0)
    free_bytes = disk_free_bytes(data_dir)
    paused = free_bytes < min_free * 1024 ** 3
    last_error = redact(state.get("last_error") or "", cfg)
    return {
        "ok": True,
        "server_id": cfg.get("server_id") or "",
        "version": VERSION,
        "running": bool(current is not None or daemon_alive),
        "daemon_running": bool(daemon_alive),
        "current": current,
        "detail": str(state.get("detail") or ""),
        "rate": float(state.get("rate") or 0.0),
        "pending": counts["pending"],
        "done": counts["done"],
        "failed": counts["failed"],
        "cancelled": counts["cancelled"],
        "disk_free_gb": round(free_bytes / float(1024 ** 3), 2),
        "paused_disk": paused,
        "last_error": last_error,
        "updated_at": state.get("updated_at") or 0,
    }


def _emit_json(value):
    sys.stdout.write(json.dumps(value, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _parse_submit_payload(raw):
    if isinstance(raw, dict):
        if "tasks" in raw:
            tasks = raw.get("tasks")
            if not isinstance(tasks, list):
                raise ValueError("tasks 必须是数组")
            return tasks
        if "model_id" in raw and "version_id" in raw:
            return [raw]
        raise ValueError("提交内容需要 tasks 数组或单条 model_id/version_id")
    if isinstance(raw, list):
        return raw
    raise ValueError("提交内容必须是 JSON 对象或数组")


def _read_submit_source(spec):
    if spec == "-":
        data = sys.stdin.buffer.read()
    else:
        with open(spec, "rb") as fh:
            data = fh.read()
    text = data.decode("utf-8-sig")
    return json.loads(text)


def _make_queue(cfg):
    data_dir = os.path.abspath(str(cfg.get("data_dir") or DEFAULTS["data_dir"]))
    os.makedirs(data_dir, exist_ok=True)
    return TaskQueue(
        os.path.join(data_dir, "queue.sqlite3"),
        max_attempts=cfg.get("max_attempts", 3),
        retry_backoff_seconds=cfg.get("retry_backoff_seconds", 30),
        lease_seconds=cfg.get("lease_seconds", 180),
    )


def cmd_submit(args, cfg):
    raw = _read_submit_source(args.json)
    tasks = _parse_submit_payload(raw)
    queue = _make_queue(cfg)
    result = queue.submit(tasks)
    result["server_id"] = cfg.get("server_id") or ""
    _emit_json(result)
    return 0


def cmd_status(args, cfg):
    status = build_status(cfg)
    if args.json:
        _emit_json(status)
    else:
        current = status.get("current")
        line = ("server=%s version=%s running=%s pending=%s done=%s failed=%s cancelled=%s "
                "disk_free_gb=%s paused_disk=%s"
                % (status["server_id"], status["version"], status["running"],
                   status["pending"], status["done"], status["failed"], status["cancelled"],
                   status["disk_free_gb"], status["paused_disk"]))
        print(line)
        if current:
            print("current: %s_%s %s" % (current["model_id"], current["version_id"],
                                           current.get("detail") or ""))
        if status.get("last_error"):
            print("last_error: %s" % status["last_error"])
    return 0


def cmd_artifacts(args, cfg):
    data_dir = os.path.abspath(str(cfg.get("data_dir") or DEFAULTS["data_dir"]))
    artifacts = list_artifacts(data_dir, verify=bool(getattr(args, "verify", False)))
    payload = {"ok": True, "server_id": cfg.get("server_id") or "",
               "artifacts": artifacts}
    if args.json:
        _emit_json(payload)
    else:
        for item in artifacts:
            print("%s_%s %s files=%d size=%d"
                  % (item["model_id"], item["version_id"], item["artifact_dir"],
                     item["file_count"], item["total_size"]))
    return 0


def cmd_cancel(args, cfg):
    queue = _make_queue(cfg)
    result = queue.cancel_all()
    expired = queue.recover_expired()
    result["server_id"] = cfg.get("server_id") or ""
    result["expired_cancelled"] = expired.get("cancelled", 0)
    if getattr(args, "json", False):
        _emit_json(result)
    else:
        print("cancelled_pending=%d running_flagged=%d"
              % (result["cancelled_pending"], result["running_flagged"]))
    return 0


def _install_stop_signals(agent):
    def _handler(_signum, _frame):
        agent.request_stop()

    for name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, _handler)
        except (ValueError, OSError):
            pass


def cmd_run(args, cfg):
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    agent = Agent(cfg, logger=logging.getLogger("cft-gallery-agent"))
    if args.once:
        result = agent.run_task_once()
        _emit_json({"ok": True, "result": result, "status": build_status(cfg)})
        return 0
    _install_stop_signals(agent)
    agent.run_forever()
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="cft-gallery-agent",
                                     description="CFT 社区 Gallery 远端采集节点 agent")
    parser.add_argument("--config", default=os.environ.get("CFT_GALLERY_CONFIG",
                                                           "/opt/cft-gallery/config.json"),
                        help="配置文件路径（默认 /opt/cft-gallery/config.json）")
    sub = parser.add_subparsers(dest="command", required=True)
    p_submit = sub.add_parser("submit", help="提交任务（JSON 数组或 {tasks:[...]}）")
    p_submit.add_argument("--json", default=None, metavar="FILE|-",
                          help="任务 JSON 文件，- 表示 stdin")
    p_submit.set_defaults(func=cmd_submit)
    p_status = sub.add_parser("status", help="查看队列与当前任务状态")
    p_status.add_argument("--json", action="store_true")
    p_status.set_defaults(func=cmd_status)
    p_art = sub.add_parser("artifacts", help="列出已完成产物摘要")
    p_art.add_argument("--json", action="store_true")
    p_art.add_argument("--verify", action="store_true", help="额外逐文件校验 sha256")
    p_art.set_defaults(func=cmd_artifacts)
    p_cancel = sub.add_parser("cancel", help="取消当前任务并清空 pending 队列")
    p_cancel.add_argument("--json", action="store_true")
    p_cancel.set_defaults(func=cmd_cancel)
    p_run = sub.add_parser("run", help="前台运行常驻 agent（systemd 使用）")
    p_run.add_argument("--once", action="store_true", help="只处理一个任务后退出（调试）")
    p_run.set_defaults(func=cmd_run)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = None
    try:
        if getattr(args, "command", None) == "submit" and not args.json:
            raise ValueError("submit 需要 --json - 或 --json <file>")
        cfg = load_config(args.config)
        return int(args.func(args, cfg) or 0)
    except (ConfigError, ValueError, OSError, json.JSONDecodeError) as exc:
        message = redact("%s: %s" % (type(exc).__name__, exc), cfg or {})
        _emit_json({"ok": False, "error": message})
        return 2
    except Exception as exc:
        message = redact("%s: %s" % (type(exc).__name__, exc), cfg or {})
        _emit_json({"ok": False, "error": message})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
